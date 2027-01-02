"""Unit tests for the unit-operations Lambda router (Show & Sell slice 2).

The router dispatches all 20 unit fields across the three handler modules,
projects stored rows into their public GraphQL views, and converts AppErrors
into the #329 structured error payload. These tests ride moto's in-memory
DynamoDB through the conftest ``dynamodb_table`` fixture and seed rows via
the same ``tables`` accessor the handlers use.
"""

import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import pytest
from botocore.exceptions import ClientError

from src.domain import units as rules
from src.handlers import unit_operations as router
from src.storage import uow
from src.utils import pagination
from src.utils.dynamodb import tables
from src.utils.errors import ErrorCode

UNIT = "unit-1"
SUB = "caller-sub-1"
DB_CALLER = f"ACCOUNT#{SUB}"
OTHER_SUB = "member-sub-2"
DB_OTHER = f"ACCOUNT#{OTHER_SUB}"
CREATOR_SUB = "creator-sub-3"
CREATED_AT = "2026-01-01T00:00:00+00:00"

# The router unwraps a mutation's payload from ``arguments["input"]``; these
# five query fields take their arguments at the top level instead.
_QUERY_FIELDS = frozenset(
    {"myUnits", "myShowAndSellAccess", "unit", "unitPaymentMethodQrDownloadUrl", "unitCampaignJoinInfo"}
)


def _event(field: str, arguments: Optional[Dict[str, Any]] = None, sub: str = SUB) -> Dict[str, Any]:
    """A minimal AppSync event for one unit field, wrapped the way the router expects."""
    raw = arguments if arguments is not None else {}
    payload: Dict[str, Any] = raw if field in _QUERY_FIELDS else {"input": raw}
    return {
        "arguments": payload,
        "identity": {"sub": sub},
        "info": {"fieldName": field},
    }


def _call(field: str, arguments: Optional[Dict[str, Any]] = None, sub: str = SUB) -> Any:
    """Dispatch one field through the decorated router handler."""
    return router.lambda_handler(_event(field, arguments, sub), None)


def _expect_error(code: str, result: Any) -> str:
    """Assert a structured error payload and return its message."""
    assert isinstance(result, dict)
    assert result["__isError"] is True
    assert result["errorCode"] == code
    return str(result["message"])


def _seed_account(
    account_id: str = DB_CALLER,
    *,
    email: Optional[str] = "caller@example.com",
    given: str = "Callie",
    family: str = "Caller",
) -> None:
    """Seed one accounts row for grant-view projections."""
    item: Dict[str, Any] = {"accountId": account_id}
    if email is not None:
        item["email"] = email
    if given:
        item["givenName"] = given
    if family:
        item["familyName"] = family
    tables.accounts.put_item(Item=item)


def _seed_metadata(
    unit_id: str = UNIT,
    *,
    admin_count: int = 2,
    version: int = 1,
    invites: int = 0,
    methods: Optional[List[Dict[str, Any]]] = None,
    metadata_key: str = "pack#158#springfield#il",
    city: str = "Springfield",
) -> None:
    """Seed one unit's METADATA row (version included: the #v guards need it)."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{unit_id}",
            "sk": "METADATA",
            "unitType": "Pack",
            "unitNumber": 158,
            "city": city,
            "state": "IL",
            "timezone": "America/Chicago",
            "displayName": "Pack 158",
            "splitDefault": "EQUAL",
            "councilNeedBasis": "PHYSICAL_STOCK",
            "metadataKey": metadata_key,
            "adminCount": admin_count,
            "activeInviteCount": invites,
            "version": version,
            "createdAt": CREATED_AT,
            "updatedAt": CREATED_AT,
            "paymentMethods": methods or [],
        }
    )


def _seed_grant(unit_id: str = UNIT, account_id: str = DB_CALLER, role: str = rules.UNIT_ROLE_ADMIN) -> None:
    """Seed one GRANT row (GSI keys included so myUnits sees it)."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{unit_id}",
            "sk": f"GRANT#{account_id}",
            "accountId": account_id,
            "unitId": unit_id,
            "role": role,
            "createdByAccountId": account_id,
            "createdAt": CREATED_AT,
        }
    )


def _seed_unit(**kwargs: Any) -> None:
    """Seed the caller's unit: METADATA plus a GRANT row."""
    _seed_metadata(**kwargs)
    _seed_grant()


def _row(unit_id: str, sk: str) -> Optional[Dict[str, Any]]:
    """Read one base-table units row; None when missing."""
    response = tables.units.get_item(Key={"pk": f"UNIT#{unit_id}", "sk": sk})
    item: Optional[Dict[str, Any]] = response.get("Item")
    return item


def _canceled(reason_codes: List[str]) -> ClientError:
    """A TransactionCanceledException carrying the given per-operation reasons."""
    response = {
        "Error": {"Code": "TransactionCanceledException", "Message": "Transaction cancelled"},
        "CancellationReasons": [{"Code": code, "Message": ""} for code in reason_codes],
        "ResponseMetadata": {"HTTPStatusCode": 400, "RequestId": "test", "RetryAttempts": 0},
    }
    return ClientError(response, "TransactWriteItems")


def _fake_commit_factory(reason_codes: List[str]) -> Any:
    """A stub client whose transact_write_items cancels with the given reasons."""

    class FakeClient:
        def transact_write_items(self, TransactItems: List[Dict[str, Any]]) -> None:  # noqa: N803
            raise _canceled(reason_codes)

    return FakeClient()


class TestDispatch:
    """The router envelope: caller enforcement, field dispatch, projections."""

    def test_missing_identity_is_unauthorized(self) -> None:
        event: Dict[str, Any] = {"arguments": {}, "info": {"fieldName": "myUnits"}}
        message = _expect_error(ErrorCode.UNAUTHORIZED, router.lambda_handler(event, None))
        assert "signed in" in message

    def test_unknown_field_is_invalid_input(self) -> None:
        message = _expect_error(ErrorCode.INVALID_INPUT, _call("bogusField"))
        assert "Unsupported operation: bogusField" in message

    def test_mutation_without_input_is_invalid_input(self) -> None:
        # A mutation must carry its payload under "input"; a bare event is refused.
        event: Dict[str, Any] = {"identity": {"sub": SUB}, "info": {"fieldName": "createUnit"}}
        message = _expect_error(ErrorCode.INVALID_INPUT, router.lambda_handler(event, None))
        assert "Missing input" in message

    def test_mutation_with_non_dict_input_is_invalid_input(self) -> None:
        event: Dict[str, Any] = {
            "arguments": {"input": "not-a-dict"},
            "identity": {"sub": SUB},
            "info": {"fieldName": "createUnit"},
        }
        message = _expect_error(ErrorCode.INVALID_INPUT, router.lambda_handler(event, None))
        assert "Missing input" in message

    def test_my_units_without_arguments_key(self, dynamodb_table: Any) -> None:
        event: Dict[str, Any] = {"identity": {"sub": SUB}, "info": {"fieldName": "myUnits"}}
        assert router.lambda_handler(event, None) == []

    def test_payment_field_passes_through_without_projection(self, dynamodb_table: Any) -> None:
        _seed_unit(methods=[_custom_method_entry()])
        result = _call("unitPaymentMethodQrDownloadUrl", {"unitId": UNIT, "paymentMethodId": PM_ID})
        assert result is None


PM_ID = "PM#custom-1"
CODE = "ABCD1234EFGH5678"
JOIN_CODE = "ABCD1234"
PROFILE_ID = "PROFILE#p1"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
CATALOG_ID = "CATALOG#cat-1"
UC_SK = "UC#row-1"


def _custom_method_entry(*, qr_key: Optional[str] = None) -> Dict[str, Any]:
    """One stored custom payment-method entry (no QR unless asked)."""
    return {
        "paymentMethodId": PM_ID,
        "displayName": "Venmo",
        "isBuiltIn": False,
        "isActive": True,
        "hasQrCode": qr_key is not None,
        "qrCodeS3Key": qr_key,
        "pendingCleanupS3Keys": [],
        "version": 1,
        "createdAt": CREATED_AT,
        "updatedAt": CREATED_AT,
    }


def _seed_invite(unit_id: str = UNIT, code: str = CODE, *, expired: bool = False, creator: str = DB_CALLER) -> None:
    """Seed one INVITE row under the unit (plus nothing else)."""
    epoch = int(time.time()) + (-100 if expired else 86400)
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{unit_id}",
            "sk": f"INVITE#{code}",
            "inviteCode": code,
            "unitId": unit_id,
            "createdByAccountId": creator,
            "createdAt": CREATED_AT,
            "expiresAtEpoch": epoch,
        }
    )


def _seed_invite_pointer(code: str = CODE, unit_id: str = UNIT, *, expired: bool = False) -> None:
    """Seed the invite's POINTER row; ``expired`` stamps a past expiry like a lapsed invite."""
    item: Dict[str, Any] = {"pk": f"INVITE#{code}", "sk": "POINTER", "unitId": unit_id}
    if expired:
        item["expiresAtEpoch"] = int(time.time()) - 100
    tables.units.put_item(Item=item)


def _seed_join_pointer(code: str = JOIN_CODE, unit_campaign_id: str = f"UC#{UNIT}#row-1") -> None:
    """Seed a campaign's JOIN pointer row (what create_unit_campaign writes)."""
    tables.units.put_item(Item={"pk": f"JOIN#{code}", "sk": "POINTER", "unitCampaignId": unit_campaign_id})


def _seed_uc_row(unit_id: str = UNIT, sk: str = UC_SK, *, active: bool = True) -> Dict[str, Any]:
    """Seed one stored unit-campaign row; returns the row for assertions."""
    row: Dict[str, Any] = {
        "pk": f"UNIT#{unit_id}",
        "sk": sk,
        "unitCampaignId": f"UC#{unit_id}#{sk.removeprefix('UC#')}",
        "unitId": unit_id,
        "campaignName": "Spring",
        "campaignYear": 2026,
        "catalogId": CATALOG_ID,
        "joinCode": JOIN_CODE,
        "isActive": active,
        "version": 1,
        "createdAt": CREATED_AT,
        "updatedAt": CREATED_AT,
    }
    tables.units.put_item(Item=row)
    return row


def _seed_member(unit_id: str = UNIT, uc_sk: str = UC_SK, *, status: str = "ACTIVE") -> None:
    """Seed one MEMBER row under the unit's partition."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{unit_id}",
            "sk": f"{uc_sk}#MEMBER#{PROFILE_ID}",
            "profileId": PROFILE_ID,
            "unitCampaignId": f"UC#{unit_id}#{uc_sk.removeprefix('UC#')}",
            "unitId": unit_id,
            "campaignId": CAMPAIGN_ID,
            "status": status,
            "joinedByAccountId": DB_CALLER,
            "joinedAt": CREATED_AT,
            "version": 1,
        }
    )


def _seed_profile(*, seller_name: Any = "Sam Seller", owner: str = DB_CALLER) -> None:
    """Seed the profiles owner row (PK=ownerAccountId, SK=profileId)."""
    item: Dict[str, Any] = {"ownerAccountId": owner, "profileId": PROFILE_ID}
    if seller_name is not None:
        item["sellerName"] = seller_name
    tables.profiles.put_item(Item=item)


def _seed_campaign_row(*, name: Any = "Fall Campaign", catalog_id: str = CATALOG_ID) -> None:
    """Seed the campaigns-table row a membership points at."""
    item: Dict[str, Any] = {"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID, "catalogId": catalog_id}
    if name is not None:
        item["campaignName"] = name
    tables.campaigns.put_item(Item=item)


def _seed_catalog(*, name: Any = "Spring Catalog", public: bool = True) -> None:
    """Seed one catalogs row for the campaign/catalog projection."""
    item: Dict[str, Any] = {"catalogId": CATALOG_ID, "isPublic": public}
    if name is not None:
        item["catalogName"] = name
    tables.catalogs.put_item(Item=item)


def _is_iso(value: Any) -> bool:
    """True when ``value`` parses as an ISO-8601 datetime."""
    datetime.fromisoformat(str(value))
    return True


def _stale_gsi(monkeypatch: pytest.MonkeyPatch, index_name: str, rows: List[Dict[str, Any]]) -> None:
    """Make ``pagination.query_all_items`` return *rows* for *index_name* only.

    Every other query still runs for real. This simulates an eventually
    consistent GSI that keeps projecting a row the base table no longer agrees
    with — deleted, removed, or reduced — so the handler's strongly consistent
    base-table confirmation is what decides the outcome, not the lagging index.
    """
    real_query = pagination.query_all_items

    def stale_query(table: Any, query_kwargs: Dict[str, Any], *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        if query_kwargs.get("IndexName") == index_name:
            return rows
        return real_query(table, query_kwargs, *args, **kwargs)

    monkeypatch.setattr(pagination, "query_all_items", stale_query)


class TestMyUnits:
    """The myUnits listing: grants resolve to unit views, orphans skip."""

    def test_lists_granted_units(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        _seed_metadata("unit-2", metadata_key="pack#159#springfield#il")  # distinct key: no warning
        _seed_grant("unit-2")
        views = _call("myUnits")
        assert isinstance(views, list)
        assert len(views) == 2
        for view in views:
            assert view["duplicateMetadataWarning"] is False
            assert view["invites"] == []
            assert view["campaigns"] == []
            assert len(view["paymentMethods"]) == 3
            assert all(method["isBuiltIn"] for method in view["paymentMethods"])
            assert len(view["grants"]) == 1
            assert view["grants"][0]["email"] == "caller@example.com"
            assert view["grants"][0]["displayName"] == "Callie Caller"

    def test_duplicate_metadata_warning(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        _seed_metadata("unit-2")  # same default metadataKey as UNIT
        _seed_grant("unit-2")
        views = _call("myUnits")
        assert all(view["duplicateMetadataWarning"] is True for view in views)

    def test_skips_grant_without_metadata(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_grant("unit-orphan")  # no METADATA row behind it
        _seed_unit()
        views = _call("myUnits")
        assert [view["unitId"] for view in views] == [UNIT]

    def test_ignores_non_grant_rows(self, dynamodb_table: Any) -> None:
        _seed_account()
        tables.units.put_item(
            Item={
                "accountId": DB_CALLER,
                "unitId": UNIT,
                "pk": f"UNIT#{UNIT}",
                "sk": UC_SK,
                "catalogId": CATALOG_ID,
                "role": "MEMBER",
            }
        )
        _seed_unit()
        views = _call("myUnits")
        assert [view["unitId"] for view in views] == [UNIT]

    def test_empty_when_no_grants(self, dynamodb_table: Any) -> None:
        assert _call("myUnits") == []

    def test_grant_view_without_account_row(self, dynamodb_table: Any) -> None:
        _seed_unit()  # accounts row intentionally absent
        views = _call("myUnits")
        grant = views[0]["grants"][0]
        assert grant["email"] is None
        assert grant["displayName"] is None

    def test_grant_view_with_blank_account_names(self, dynamodb_table: Any) -> None:
        _seed_account(email=None, given="", family="")
        _seed_unit()
        grant = _call("myUnits")[0]["grants"][0]
        assert grant["email"] is None
        assert grant["displayName"] is None


class TestMyShowAndSellAccess:
    """The hub-eligibility read: unit-admin grants and joined-scout campaigns,
    each computed independently and returned as two booleans."""

    def test_solo_user_gets_both_false(self, dynamodb_table: Any) -> None:
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_unit_admin_only(self, dynamodb_table: Any) -> None:
        _seed_unit()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": True, "hasJoinedScoutCampaign": False}

    def test_dangling_grant_does_not_claim_admin(self, dynamodb_table: Any) -> None:
        # The my_units dangling-grant rule: a GRANT row whose unit METADATA is
        # gone does not claim admin access.
        _seed_grant("unit-orphan")
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_non_grant_rows_do_not_claim_admin(self, dynamodb_table: Any) -> None:
        # A non-GRANT row in the accountId GSI (no grant sort key) never claims
        # admin access, even when it carries the caller's accountId.
        tables.units.put_item(
            Item={"accountId": DB_CALLER, "unitId": UNIT, "pk": f"UNIT#{UNIT}", "sk": UC_SK, "role": "MEMBER"}
        )
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_owned_scout_with_active_membership(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_member()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": True}

    def test_shared_scout_with_active_membership(self, dynamodb_table: Any) -> None:
        # The profile belongs to another account; the caller's share row makes
        # it accessible (its stored ownerAccountId matches the profile's
        # current owner, the #432 consistent-read validation), and its ACTIVE
        # membership counts.
        _seed_profile(owner=DB_OTHER)
        tables.shares.put_item(
            Item={
                "profileId": PROFILE_ID,
                "targetAccountId": DB_CALLER,
                "permissions": ["WRITE"],
                "ownerAccountId": DB_OTHER,
            }
        )
        _seed_member()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": True}

    def test_share_with_empty_permissions_list_is_ignored(self, dynamodb_table: Any) -> None:
        # A share carrying no permissions at all grants nothing: even with a
        # matching profile row and an ACTIVE membership it claims no profile.
        _seed_profile(owner=DB_OTHER)
        tables.shares.put_item(
            Item={
                "profileId": PROFILE_ID,
                "targetAccountId": DB_CALLER,
                "permissions": [],
                "ownerAccountId": DB_OTHER,
            }
        )
        _seed_member()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_share_with_unsupported_permissions_is_ignored(self, dynamodb_table: Any) -> None:
        # Permissions outside the READ/WRITE vocabulary (e.g. a stale "NONE")
        # are unsupported: the share never claims the profile.
        _seed_profile(owner=DB_OTHER)
        tables.shares.put_item(
            Item={
                "profileId": PROFILE_ID,
                "targetAccountId": DB_CALLER,
                "permissions": ["NONE"],
                "ownerAccountId": DB_OTHER,
            }
        )
        _seed_member()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_share_with_non_list_permissions_is_ignored(self, dynamodb_table: Any) -> None:
        # A malformed (non-list/set) permissions attribute — a legacy row that
        # stored a bare string — is not a permission list and claims nothing.
        _seed_profile(owner=DB_OTHER)
        tables.shares.put_item(
            Item={
                "profileId": PROFILE_ID,
                "targetAccountId": DB_CALLER,
                "permissions": "READ",
                "ownerAccountId": DB_OTHER,
            }
        )
        _seed_member()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_stale_share_for_transferred_away_profile_is_ignored(self, dynamodb_table: Any) -> None:
        # #432: the share stores the owner it was written against. Once the
        # profile is transferred away, the consistent read keyed on the stale
        # owner misses, and the share must not claim the profile.
        _seed_profile(owner=DB_OTHER)
        tables.shares.put_item(
            Item={
                "profileId": PROFILE_ID,
                "targetAccountId": DB_CALLER,
                "permissions": ["READ"],
                "ownerAccountId": "ACCOUNT#stale-sub-9",
            }
        )
        _seed_member()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_legacy_share_without_owner_is_valid_while_profile_exists(self, dynamodb_table: Any) -> None:
        # #432 legacy rule: a share without ownerAccountId cannot be validated
        # against an owner; it is accepted only while the profile still exists
        # in the eventually consistent profileId GSI.
        _seed_profile(owner=DB_OTHER)
        tables.shares.put_item(Item={"profileId": PROFILE_ID, "targetAccountId": DB_CALLER, "permissions": ["READ"]})
        _seed_member()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": True}

    def test_legacy_share_without_owner_is_ignored_when_profile_is_gone(self, dynamodb_table: Any) -> None:
        # The profileId GSI no longer projects the profile: the legacy share
        # claims nothing even though its permissions are usable.
        tables.shares.put_item(Item={"profileId": PROFILE_ID, "targetAccountId": DB_CALLER, "permissions": ["READ"]})
        _seed_member()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_removed_membership_does_not_count(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_member(status="REMOVED")
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_non_member_rows_do_not_count(self, dynamodb_table: Any) -> None:
        # Only rows inside the units table's #MEMBER# sort-key space carry a
        # membership status. The profile is owned (so it is accessible), but the
        # only profileId-indexed row sits outside the #MEMBER# space, so it never
        # counts even with an ACTIVE-looking status.
        _seed_profile()
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": UC_SK,
                "profileId": PROFILE_ID,
                "unitCampaignId": f"UC#{UNIT}#row-1",
                "status": "ACTIVE",
            }
        )
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_blank_profile_ids_are_ignored(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        # DynamoDB rejects an empty-string key, so a blank profileId can only
        # reach the handler through a malformed row: feed both profile queries
        # one and prove the blank id never claims a profile.
        monkeypatch.setattr(pagination, "query_all_items", lambda _table, _kwargs, *_a, **_kw: [{"profileId": ""}])
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_unit_admin_and_joined_scout(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_profile()
        _seed_member()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": True, "hasJoinedScoutCampaign": True}

    def test_owned_profile_without_membership_does_not_claim_joined(self, dynamodb_table: Any) -> None:
        # An owned profile with no unit-campaign membership rows claims no joined
        # campaign: the profileId GSI query returns nothing to confirm.
        _seed_profile()
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_stale_grant_gsi_row_does_not_claim_admin(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Must-fix 2A: a revoked grant's accountId-unitId-index projection can
        # lag. METADATA still exists, but the base GRANT row is gone, so the
        # strongly consistent base-table confirmation must refuse admin access.
        _seed_metadata()
        _stale_gsi(
            monkeypatch,
            "accountId-unitId-index",
            [{"accountId": DB_CALLER, "unitId": UNIT, "sk": f"GRANT#{DB_CALLER}"}],
        )
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_stale_membership_gsi_row_with_deleted_base_does_not_claim_joined(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Should-fix 1: the profileId-unitCampaignId-index projection can lag.
        # The base #MEMBER# row is deleted while the GSI still reads ACTIVE, so
        # the strongly consistent base-table confirmation must refuse the claim.
        _seed_profile()
        _stale_gsi(
            monkeypatch,
            "profileId-unitCampaignId-index",
            [
                {
                    "pk": f"UNIT#{UNIT}",
                    "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                    "profileId": PROFILE_ID,
                    "unitCampaignId": f"UC#{UNIT}#row-1",
                    "status": "ACTIVE",
                }
            ],
        )
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_stale_membership_gsi_row_with_removed_base_does_not_claim_joined(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The base #MEMBER# row was changed to status=REMOVED while the GSI
        # still projects it as ACTIVE; the consistent base-table read decides.
        _seed_profile()
        _seed_member(status="REMOVED")
        _stale_gsi(
            monkeypatch,
            "profileId-unitCampaignId-index",
            [
                {
                    "pk": f"UNIT#{UNIT}",
                    "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                    "profileId": PROFILE_ID,
                    "unitCampaignId": f"UC#{UNIT}#row-1",
                    "status": "ACTIVE",
                }
            ],
        )
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_stale_share_gsi_row_with_deleted_base_does_not_claim_profile(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Should-fix 1: the targetAccountId-index projection can lag. The base
        # share row is deleted while the GSI still projects it, so the strongly
        # consistent base-table re-read must refuse the share. The ACTIVE
        # membership only matters because an invalid share keeps this False.
        _seed_profile(owner=DB_OTHER)
        _seed_member()
        _stale_gsi(monkeypatch, "targetAccountId-index", [{"profileId": PROFILE_ID}])
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_stale_share_gsi_row_with_reduced_permissions_does_not_claim_profile(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The base share row's permissions were reduced to the unsupported
        # ["NONE"] while the GSI still projects the share; the strongly
        # consistent base re-read — not the GSI projection — decides.
        _seed_profile(owner=DB_OTHER)
        _seed_member()
        tables.shares.put_item(
            Item={
                "profileId": PROFILE_ID,
                "targetAccountId": DB_CALLER,
                "permissions": ["NONE"],
                "ownerAccountId": DB_OTHER,
            }
        )
        _stale_gsi(monkeypatch, "targetAccountId-index", [{"profileId": PROFILE_ID}])
        assert _call("myShowAndSellAccess") == {"isUnitAdmin": False, "hasJoinedScoutCampaign": False}

    def test_owned_profiles_query_uses_consistent_read(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Should-fix 1: _accessible_profile_ids must read the caller's owned
        # profiles with a strongly consistent read, so an immediate refetch
        # after transferOwnership never sees stale ownership.
        _seed_profile()
        captured: List[Dict[str, Any]] = []
        real_query = pagination.query_all_items

        def spy(table: Any, query_kwargs: Dict[str, Any], *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
            captured.append(query_kwargs)
            return real_query(table, query_kwargs, *args, **kwargs)

        monkeypatch.setattr(pagination, "query_all_items", spy)
        _call("myShowAndSellAccess")
        owned = [kw for kw in captured if kw.get("KeyConditionExpression") == "ownerAccountId = :owner"]
        assert owned, "expected the owned-profiles query"
        assert all(kw.get("ConsistentRead") is True for kw in owned)


class TestGetUnit:
    """The get_unit projection: full view, duplicate warning, missing pieces."""

    def test_full_view(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        _seed_invite()
        _seed_uc_row()
        _seed_member()
        _seed_profile()
        _seed_campaign_row()
        _seed_catalog()
        view = _call("unit", {"unitId": UNIT})
        assert view["unitId"] == UNIT
        assert view["city"] == "Springfield"
        assert view["version"] == 1
        assert _is_iso(view["invites"][0]["expiresAt"])
        campaign = view["campaigns"][0]
        assert campaign["catalogName"] == "Spring Catalog"
        assert campaign["memberships"][0]["sellerName"] == "Sam Seller"
        assert campaign["memberships"][0]["campaignName"] == "Fall Campaign"
        assert view["duplicateMetadataWarning"] is False

    def test_duplicate_warning_true(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_metadata("unit-2")  # same default metadataKey as UNIT
        _seed_unit()
        view = _call("unit", {"unitId": UNIT})
        assert view["duplicateMetadataWarning"] is True

    def test_missing_grant_returns_none(self, dynamodb_table: Any) -> None:
        _seed_metadata()  # no GRANT row
        assert _call("unit", {"unitId": UNIT}) is None

    def test_missing_metadata_returns_none(self, dynamodb_table: Any) -> None:
        _seed_grant()  # no METADATA row
        assert _call("unit", {"unitId": UNIT}) is None

    def test_expired_invite_hidden(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        _seed_invite(code="AAAA5678BBBB9999", expired=True)
        _seed_invite()
        view = _call("unit", {"unitId": UNIT})
        assert [invite["inviteCode"] for invite in view["invites"]] == [CODE]
        assert view["activeInviteCount"] == 1

    def test_membership_names_when_rows_missing(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        _seed_uc_row()
        _seed_member()  # profiles + campaigns rows intentionally absent
        membership = _call("unit", {"unitId": UNIT})["campaigns"][0]["memberships"][0]
        assert membership["sellerName"] is None
        assert membership["campaignName"] is None

    def test_membership_names_when_not_text(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        _seed_uc_row()
        _seed_member()
        _seed_profile(seller_name=42)
        _seed_campaign_row(name=None)
        membership = _call("unit", {"unitId": UNIT})["campaigns"][0]["memberships"][0]
        assert membership["sellerName"] is None
        assert membership["campaignName"] is None


CREATE_ARGS: Dict[str, Any] = {
    "unitType": "Pack",
    "unitNumber": 158,
    "city": "Springfield",
    "state": "IL",
    "timezone": "America/Chicago",
    "idempotencyKey": "create-1",
}


class TestCreateUnit:
    """createUnit: the caller lands as first admin; replay is guarded."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_account()
        view = _call("createUnit", dict(CREATE_ARGS))
        assert view["unitType"] == "Pack"
        assert view["displayName"] == "Pack 158"
        assert view["splitDefault"] == "EQUAL"
        assert view["councilNeedBasis"] == "PHYSICAL_STOCK"
        assert view["adminCount"] == 1
        assert view["activeInviteCount"] == 0
        assert view["version"] == 1
        assert view["duplicateMetadataWarning"] is False
        assert len(view["grants"]) == 1
        assert view["grants"][0]["role"] == rules.UNIT_ROLE_ADMIN
        metadata = _row(view["unitId"], "METADATA")
        assert metadata is not None
        assert metadata["timezone"] == "America/Chicago"
        assert "timezoneName" not in metadata
        assert metadata["version"] == 1
        assert metadata["adminCount"] == 1
        grant = _row(view["unitId"], f"GRANT#{DB_CALLER}")
        assert grant is not None
        assert grant["role"] == rules.UNIT_ROLE_ADMIN
        assert grant["createdByAccountId"] == DB_CALLER

    def test_duplicate_warning_true(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_metadata("unit-2")  # carries the same metadataKey CREATE_ARGS derives
        view = _call("createUnit", dict(CREATE_ARGS))
        assert view["duplicateMetadataWarning"] is True

    def test_replay_returns_same_view(self, dynamodb_table: Any) -> None:
        _seed_account()
        first = _call("createUnit", dict(CREATE_ARGS))
        second = _call("createUnit", dict(CREATE_ARGS))
        assert second["unitId"] == first["unitId"]
        assert second["version"] == 1
        metadata = _row(first["unitId"], "METADATA")
        assert metadata is not None
        assert metadata["version"] == 1

    def test_replay_conflict(self, dynamodb_table: Any) -> None:
        _seed_account()
        _call("createUnit", dict(CREATE_ARGS))
        # The replay marker is scoped by the idempotency key, so a conflicting replay
        # must reuse it; changing displayName flips the fingerprint the marker compares.
        changed = {**CREATE_ARGS, "displayName": "Pack 158 West"}
        message = _expect_error(ErrorCode.CONFLICT, _call("createUnit", changed))
        assert "different parameters" in message

    def test_invalid_fields(self, dynamodb_table: Any) -> None:
        _seed_account()
        message = _expect_error(ErrorCode.INVALID_INPUT, _call("createUnit", {**CREATE_ARGS, "unitNumber": "abc"}))
        assert "Unit number" in message

    def test_missing_idempotency_key(self, dynamodb_table: Any) -> None:
        _seed_account()
        message = _expect_error(
            ErrorCode.INVALID_INPUT,
            _call("createUnit", {k: v for k, v in CREATE_ARGS.items() if k != "idempotencyKey"}),
        )
        assert "Idempotency key" in message


class TestUpdateUnit:
    """updateUnit: version-guarded field merge over the stored metadata."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(version=1)
        view = _call(
            "updateUnit",
            {
                "unitId": UNIT,
                "city": "Shelbyville",
                "timezone": "America/New_York",
                "expectedVersion": 1,
                "idempotencyKey": "u1",
            },
        )
        assert view["city"] == "Shelbyville"
        assert view["timezone"] == "America/New_York"
        assert view["version"] == 2
        assert view["displayName"] == "Pack 158"  # retained from the stored row
        metadata = _row(UNIT, "METADATA")
        assert metadata is not None
        assert metadata["version"] == 2
        assert metadata["city"] == "Shelbyville"
        assert metadata["timezone"] == "America/New_York"
        assert metadata["displayName"] == "Pack 158"

    def test_version_conflict(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(version=5)
        message = _expect_error(
            ErrorCode.CONFLICT,
            _call("updateUnit", {"unitId": UNIT, "city": "Shelbyville", "expectedVersion": 1, "idempotencyKey": "u1"}),
        )
        assert message == "Concurrent modification conflict"

    def test_not_admin(self, dynamodb_table: Any) -> None:
        _seed_metadata()  # no GRANT row
        message = _expect_error(
            ErrorCode.NOT_FOUND,
            _call("updateUnit", {"unitId": UNIT, "city": "Shelbyville", "expectedVersion": 1, "idempotencyKey": "u1"}),
        )
        assert message == "Unit not found"

    def test_invalid_expected_version(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        message = _expect_error(
            ErrorCode.INVALID_INPUT,
            _call("updateUnit", {"unitId": UNIT, "city": "Shelbyville", "idempotencyKey": "u1"}),
        )
        assert "expectedVersion" in message

    def test_replay_does_not_bump_version_again(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(version=1)
        args = {"unitId": UNIT, "city": "Shelbyville", "expectedVersion": 1, "idempotencyKey": "u1"}
        first = _call("updateUnit", args)
        second = _call("updateUnit", args)
        assert first["version"] == 2
        assert second["version"] == 2
        metadata = _row(UNIT, "METADATA")
        assert metadata is not None
        assert metadata["version"] == 2


class TestCreateUnitInvite:
    """createUnitInvite: the INVITE + POINTER rows and the counter bump."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(version=1)
        view = _call("createUnitInvite", {"unitId": UNIT, "idempotencyKey": "i1"})
        assert len(view["inviteCode"]) == 16
        assert set(view["inviteCode"]) <= set(rules._INVITE_CODE_ALPHABET)
        assert view["unitId"] == UNIT
        assert view["createdByAccountId"] == DB_CALLER
        assert _is_iso(view["expiresAt"])
        invite = _row(UNIT, f"INVITE#{view['inviteCode']}")
        assert invite is not None
        assert invite["expiresAtEpoch"] > int(time.time())
        pointer = tables.units.get_item(Key={"pk": f"INVITE#{view['inviteCode']}", "sk": "POINTER"})
        assert pointer.get("Item", {}).get("unitId") == UNIT
        assert int(pointer.get("Item", {}).get("expiresAtEpoch", 0)) > int(time.time())
        metadata = _row(UNIT, "METADATA")
        assert metadata is not None
        assert metadata["activeInviteCount"] == 1
        assert metadata["version"] == 2

    def test_custom_expiry_days(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(version=1)
        view = _call("createUnitInvite", {"unitId": UNIT, "expiresInDays": 14, "idempotencyKey": "i1"})
        invite = _row(UNIT, f"INVITE#{view['inviteCode']}")
        assert invite is not None
        assert int(invite["expiresAtEpoch"]) - int(time.time()) >= 13 * 86400

    def test_invalid_days(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        message = _expect_error(
            ErrorCode.INVALID_INPUT,
            _call("createUnitInvite", {"unitId": UNIT, "expiresInDays": 0, "idempotencyKey": "i1"}),
        )
        assert "Invite expiry days" in message
        message = _expect_error(
            ErrorCode.INVALID_INPUT,
            _call("createUnitInvite", {"unitId": UNIT, "expiresInDays": "7", "idempotencyKey": "i1"}),
        )
        assert "Invite expiry days" in message

    def test_cap_conflict(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(version=1)
        for i in range(rules.MAX_ACTIVE_UNIT_INVITES):
            _seed_invite(code=f"LIVE#{i}")  # the cap counts LIVE rows, not the metadata counter
        message = _expect_error(ErrorCode.CONFLICT, _call("createUnitInvite", {"unitId": UNIT, "idempotencyKey": "i1"}))
        assert "maximum number of active invites" in message

    def test_cap_ignores_stale_counter_and_expired_rows(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(invites=rules.MAX_ACTIVE_UNIT_INVITES, version=1)  # stale metadata counter
        _seed_invite(code="EXPIRED#1", expired=True)
        _seed_invite(code="EXPIRED#2", expired=True)
        view = _call("createUnitInvite", {"unitId": UNIT, "idempotencyKey": "i1"})
        assert len(view["inviteCode"]) == 16
        metadata = _row(UNIT, "METADATA")
        assert metadata is not None
        assert metadata["activeInviteCount"] == 1  # reconciled to the live rows, not the stale 20
        assert metadata["version"] == 2

    def test_second_invite_bumps_version_again(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(version=1)
        first = _call("createUnitInvite", {"unitId": UNIT, "idempotencyKey": "i1"})
        second = _call("createUnitInvite", {"unitId": UNIT, "idempotencyKey": "i2"})
        assert second["inviteCode"] != first["inviteCode"]
        metadata = _row(UNIT, "METADATA")
        assert metadata is not None
        assert metadata["activeInviteCount"] == 2
        assert metadata["version"] == 3

    def test_replay(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(version=1)
        first = _call("createUnitInvite", {"unitId": UNIT, "idempotencyKey": "i1"})
        second = _call("createUnitInvite", {"unitId": UNIT, "idempotencyKey": "i1"})
        assert second["inviteCode"] == first["inviteCode"]
        metadata = _row(UNIT, "METADATA")
        assert metadata is not None
        assert metadata["activeInviteCount"] == 1

    def test_missing_idempotency_key(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        message = _expect_error(ErrorCode.INVALID_INPUT, _call("createUnitInvite", {"unitId": UNIT}))
        assert "Idempotency key" in message


class TestRevokeUnitInvite:
    """revokeUnitInvite: both rows go, the counter drops, replay is inert."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(invites=1, version=1)
        _seed_invite()
        _seed_invite_pointer()
        assert _call("revokeUnitInvite", {"unitId": UNIT, "inviteCode": CODE.lower(), "idempotencyKey": "r1"}) is True
        assert _row(UNIT, f"INVITE#{CODE}") is None
        pointer = tables.units.get_item(Key={"pk": f"INVITE#{CODE}", "sk": "POINTER"})
        assert "Item" not in pointer
        metadata = _row(UNIT, "METADATA")
        assert metadata is not None
        assert metadata["activeInviteCount"] == 0
        assert metadata["version"] == 2

    def test_missing_invite(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(invites=1)
        message = _expect_error(
            ErrorCode.NOT_FOUND, _call("revokeUnitInvite", {"unitId": UNIT, "inviteCode": CODE, "idempotencyKey": "r1"})
        )
        assert message == "Invite not found"

    def test_replay_returns_true(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(invites=1)
        _seed_invite()
        _seed_invite_pointer()
        args = {"unitId": UNIT, "inviteCode": CODE, "idempotencyKey": "r1"}
        assert _call("revokeUnitInvite", args) is True
        assert _call("revokeUnitInvite", args) is True

    def test_replay_conflict_case_variant(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(invites=1)
        _seed_invite()
        _seed_invite_pointer()
        _call("revokeUnitInvite", {"unitId": UNIT, "inviteCode": CODE.upper(), "idempotencyKey": "r1"})
        message = _expect_error(
            ErrorCode.CONFLICT,
            _call("revokeUnitInvite", {"unitId": UNIT, "inviteCode": CODE.lower(), "idempotencyKey": "r1"}),
        )
        assert "different parameters" in message

    def test_not_admin(self, dynamodb_table: Any) -> None:
        _seed_metadata()  # no GRANT row
        message = _expect_error(
            ErrorCode.NOT_FOUND, _call("revokeUnitInvite", {"unitId": UNIT, "inviteCode": CODE, "idempotencyKey": "r1"})
        )
        assert message == "Unit not found"

    def test_blank_code(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        message = _expect_error(
            ErrorCode.INVALID_INPUT,
            _call("revokeUnitInvite", {"unitId": UNIT, "inviteCode": "   ", "idempotencyKey": "r1"}),
        )
        assert "must not be blank" in message


def _fixed_throttle_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the hourly throttle key so seed and call can never straddle an hour."""
    monkeypatch.setattr(rules, "unit_invite_throttle_key", lambda account_id, now_utc: "FIXED#THROTTLE")


def _throttle_row(attempts: int) -> None:
    """Seed the caller's throttle window row at the given attempt count."""
    tables.public_order_throttles.put_item(Item={"key": "FIXED#THROTTLE", "attempts": attempts})


class TestRedeemUnitInvite:
    """redeemUnitInvite: pointer/invite reads, throttle, grant write, cancel mapping."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_metadata(admin_count=1, invites=1, version=1)  # no GRANT for the caller yet
        _seed_invite(creator=DB_OTHER)
        _seed_invite_pointer()
        view = _call("redeemUnitInvite", {"inviteCode": CODE.lower(), "idempotencyKey": "d1"})
        assert view["accountId"] == DB_CALLER
        assert view["unitId"] == UNIT
        assert view["role"] == rules.UNIT_ROLE_ADMIN
        assert view["email"] == "caller@example.com"
        assert view["displayName"] == "Callie Caller"
        assert view["createdByAccountId"] == DB_OTHER
        grant = _row(UNIT, f"GRANT#{DB_CALLER}")
        assert grant is not None
        assert _row(UNIT, f"INVITE#{CODE}") is None
        assert "Item" not in tables.units.get_item(Key={"pk": f"INVITE#{CODE}", "sk": "POINTER"})
        metadata = _row(UNIT, "METADATA")
        assert metadata is not None
        assert metadata["adminCount"] == 2
        assert metadata["activeInviteCount"] == 0
        assert metadata["version"] == 2
        # A successful redemption is not a failed attempt, so it leaves the throttle window untouched.
        assert "Item" not in tables.public_order_throttles.get_item(
            Key={"key": rules.unit_invite_throttle_key(DB_CALLER, datetime.now(timezone.utc))}
        )

    def test_missing_pointer(self, dynamodb_table: Any) -> None:
        _seed_account()
        message = _expect_error(
            ErrorCode.NOT_FOUND, _call("redeemUnitInvite", {"inviteCode": CODE, "idempotencyKey": "d1"})
        )
        assert message == "Invite not found"

    def test_missing_invite_row(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_invite_pointer()  # pointer survives; the INVITE row is gone
        message = _expect_error(
            ErrorCode.INVITE_ALREADY_USED, _call("redeemUnitInvite", {"inviteCode": CODE, "idempotencyKey": "d1"})
        )
        assert message == "This invite has already been redeemed"

    def test_expired_pointer_no_invite_row(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_invite_pointer(expired=True)  # expired stamp; the INVITE row is gone
        message = _expect_error(
            ErrorCode.INVITE_EXPIRED, _call("redeemUnitInvite", {"inviteCode": CODE, "idempotencyKey": "d1"})
        )
        assert message == "This invite has expired"

    def test_expired_invite(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_invite(expired=True)
        _seed_invite_pointer()
        message = _expect_error(
            ErrorCode.INVITE_EXPIRED, _call("redeemUnitInvite", {"inviteCode": CODE, "idempotencyKey": "d1"})
        )
        assert message == "This invite has expired"

    def test_throttle_cap(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        _fixed_throttle_key(monkeypatch)
        _throttle_row(rules.MAX_UNIT_INVITE_FAILED_ATTEMPTS)
        _seed_account()
        _seed_metadata(admin_count=1, invites=1)
        _seed_invite()
        _seed_invite_pointer()
        message = _expect_error(
            ErrorCode.RATE_LIMIT_EXCEEDED, _call("redeemUnitInvite", {"inviteCode": CODE, "idempotencyKey": "d1"})
        )
        assert message == "Too many redemption attempts; try again later"

    def test_throttle_race(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        _fixed_throttle_key(monkeypatch)
        _throttle_row(rules.MAX_UNIT_INVITE_FAILED_ATTEMPTS)  # a concurrent writer already hit the cap
        # The fast-path check reads a stale empty window and passes, but this redemption misses
        # (its invite row is gone), so the failure's ADD still lands on the real row at the cap.
        monkeypatch.setattr(tables.public_order_throttles, "get_item", lambda **kwargs: {"Item": {"attempts": 0}})
        _seed_account()
        _seed_metadata(admin_count=1, invites=1)
        _seed_invite_pointer()  # the pointer survives; the INVITE row is gone
        message = _expect_error(
            ErrorCode.RATE_LIMIT_EXCEEDED, _call("redeemUnitInvite", {"inviteCode": CODE, "idempotencyKey": "d1"})
        )
        assert message == "Too many redemption attempts; try again later"

    def test_grant_already_exists(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_metadata(admin_count=1, invites=1)
        _seed_invite()
        _seed_invite_pointer()
        _seed_grant()  # the caller already holds access; the put's condition fails naturally
        message = _expect_error(
            ErrorCode.ALREADY_EXISTS, _call("redeemUnitInvite", {"inviteCode": CODE, "idempotencyKey": "d1"})
        )
        assert message == "This account already has access to this unit"

    def test_synthetic_invite_conflict_reasons(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        _seed_account()
        _seed_metadata(admin_count=1, invites=1)
        _seed_invite()
        _seed_invite_pointer()
        args = {"inviteCode": CODE, "idempotencyKey": "d1"}

        def _raise(monkeypatch: pytest.MonkeyPatch, reason_codes: List[str]) -> None:
            class FakeClient:
                def transact_write_items(self, TransactItems: List[Dict[str, Any]]) -> None:  # noqa: N803
                    raise _canceled(reason_codes)

            monkeypatch.setattr(uow, "_default_client", lambda: FakeClient())

        # reasons[0] failed -> the invite delete raced; reasons[1] failed -> same verdict.
        for reason_codes in (["ConditionalCheckFailed", "None", "None"], ["None", "ConditionalCheckFailed", "None"]):
            _raise(monkeypatch, reason_codes)
            message = _expect_error(ErrorCode.INVITE_ALREADY_USED, _call("redeemUnitInvite", args))
            assert message == "This invite has already been redeemed"
        # All reasons "None": the hook declines to map it; the raw cancellation becomes DATABASE_ERROR.
        _raise(monkeypatch, ["None", "None", "None"])
        message = _expect_error(ErrorCode.DATABASE_ERROR, _call("redeemUnitInvite", args))
        assert message == "Database operation failed"

    def test_replay(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_metadata(admin_count=1, invites=1, version=1)
        _seed_invite()
        _seed_invite_pointer()
        args = {"inviteCode": CODE, "idempotencyKey": "d1"}
        first = _call("redeemUnitInvite", args)
        second = _call("redeemUnitInvite", args)
        assert second["accountId"] == first["accountId"] == DB_CALLER
        metadata = _row(UNIT, "METADATA")
        assert metadata is not None
        assert metadata["adminCount"] == 2
        assert metadata["version"] == 2

    def test_replay_conflict_case_variant(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_metadata(admin_count=1, invites=1)
        _seed_invite()
        _seed_invite_pointer()
        _call("redeemUnitInvite", {"inviteCode": CODE.upper(), "idempotencyKey": "d1"})
        message = _expect_error(
            ErrorCode.CONFLICT, _call("redeemUnitInvite", {"inviteCode": CODE.lower(), "idempotencyKey": "d1"})
        )
        assert "different parameters" in message

    def test_missing_idempotency_key(self, dynamodb_table: Any) -> None:
        _seed_account()
        message = _expect_error(ErrorCode.INVALID_INPUT, _call("redeemUnitInvite", {"inviteCode": CODE}))
        assert "Idempotency key" in message

    def test_blank_code(self, dynamodb_table: Any) -> None:
        _seed_account()
        message = _expect_error(
            ErrorCode.INVALID_INPUT, _call("redeemUnitInvite", {"inviteCode": "  ", "idempotencyKey": "d1"})
        )
        assert "must not be blank" in message


class TestRevokeUnitAccessGrant:
    """revokeUnitAccessGrant: the target grant goes, the admin count drops."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(admin_count=2, version=1)
        _seed_grant(account_id=DB_OTHER)
        assert (
            _call("revokeUnitAccessGrant", {"unitId": UNIT, "targetAccountId": OTHER_SUB, "idempotencyKey": "g1"})
            is True
        )
        assert _row(UNIT, f"GRANT#{DB_OTHER}") is None
        metadata = _row(UNIT, "METADATA")
        assert metadata is not None
        assert metadata["adminCount"] == 1
        assert metadata["version"] == 2

    def test_sole_admin_conflict(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(admin_count=1)
        _seed_grant(account_id=DB_OTHER)
        message = _expect_error(
            ErrorCode.CONFLICT,
            _call("revokeUnitAccessGrant", {"unitId": UNIT, "targetAccountId": OTHER_SUB, "idempotencyKey": "g1"}),
        )
        assert message == "A unit must keep at least one Unit Admin"

    def test_grant_missing(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(admin_count=2)
        message = _expect_error(
            ErrorCode.NOT_FOUND,
            _call("revokeUnitAccessGrant", {"unitId": UNIT, "targetAccountId": OTHER_SUB, "idempotencyKey": "g1"}),
        )
        assert message == "Access grant not found"

    def test_not_admin(self, dynamodb_table: Any) -> None:
        _seed_metadata()  # no GRANT row for the caller
        message = _expect_error(
            ErrorCode.NOT_FOUND,
            _call("revokeUnitAccessGrant", {"unitId": UNIT, "targetAccountId": OTHER_SUB, "idempotencyKey": "g1"}),
        )
        assert message == "Unit not found"

    def test_replay(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(admin_count=2, version=1)
        _seed_grant(account_id=DB_OTHER)
        args = {"unitId": UNIT, "targetAccountId": OTHER_SUB, "idempotencyKey": "g1"}
        assert _call("revokeUnitAccessGrant", args) is True
        assert _call("revokeUnitAccessGrant", args) is True

    def test_replay_conflict_prefixed_variant(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(admin_count=2, version=1)
        _seed_grant(account_id=DB_OTHER)
        _call("revokeUnitAccessGrant", {"unitId": UNIT, "targetAccountId": OTHER_SUB, "idempotencyKey": "g1"})
        message = _expect_error(
            ErrorCode.CONFLICT,
            _call("revokeUnitAccessGrant", {"unitId": UNIT, "targetAccountId": DB_OTHER, "idempotencyKey": "g1"}),
        )
        assert "different parameters" in message

    def test_blank_target(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        message = _expect_error(
            ErrorCode.INVALID_INPUT,
            _call("revokeUnitAccessGrant", {"unitId": UNIT, "targetAccountId": " ", "idempotencyKey": "g1"}),
        )
        assert "must not be blank" in message


class TestCampaignAndPaymentDispatch:
    """The campaign/payment fields route through the router with their projections."""

    def test_create_unit_campaign_projection(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        _seed_catalog()
        view = _call(
            "createUnitCampaign",
            {
                "unitId": UNIT,
                "campaignName": "Spring",
                "campaignYear": 2026,
                "catalogId": "cat-1",
                "idempotencyKey": "c1",
            },
        )
        assert view["unitCampaignId"].startswith(f"UC#{UNIT}#")
        assert len(view["joinCode"]) == 8
        assert view["catalogName"] == "Spring Catalog"
        assert view["memberships"] == []
        assert view["isActive"] is True
        assert view["version"] == 1

    def test_update_unit_campaign_projection(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        _seed_uc_row()
        _seed_member()
        _seed_profile()
        _seed_campaign_row()
        _seed_catalog(name=None)  # catalog row exists without a name -> catalogName None
        view = _call(
            "updateUnitCampaign",
            {
                "unitCampaignId": f"UC#{UNIT}#row-1",
                "campaignName": "Fall",
                "expectedVersion": 1,
                "idempotencyKey": "c1",
            },
        )
        assert view["campaignName"] == "Fall"
        assert view["version"] == 2
        assert view["catalogName"] is None
        # The update projection preserves the campaign's existing memberships.
        assert len(view["memberships"]) == 1
        assert view["memberships"][0]["sellerName"] == "Sam Seller"
        assert view["memberships"][0]["campaignName"] == "Fall Campaign"

    def test_join_membership_projection(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile()
        _seed_campaign_row()
        view = _call(
            "joinUnitCampaign",
            {"profileId": "p1", "joinCode": JOIN_CODE.lower(), "campaignId": "camp-1", "idempotencyKey": "j1"},
        )
        assert view["status"] == "ACTIVE"
        assert view["profileId"] == PROFILE_ID
        assert view["campaignId"] == CAMPAIGN_ID
        assert view["sellerName"] == "Sam Seller"
        assert view["campaignName"] == "Fall Campaign"

    def test_remove_membership_projection(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit()
        _seed_uc_row()
        _seed_member()
        _seed_profile()
        tables.units.put_item(
            Item={"pk": f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "sk": "GUARD", "activeUnitCampaignId": f"UC#{UNIT}#row-1"}
        )
        view = _call(
            "removeUnitCampaignMembership",
            {"unitCampaignId": f"UC#{UNIT}#row-1", "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "j1"},
        )
        assert view["status"] == "REMOVED"
        assert view["removedByAccountId"] == DB_CALLER
        assert view["sellerName"] == "Sam Seller"

    def test_join_info_passes_through(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_metadata()
        _seed_catalog()
        info = _call("unitCampaignJoinInfo", {"joinCode": JOIN_CODE.lower()})
        assert info["unitDisplayName"] == "Pack 158"
        assert info["campaignName"] == "Spring"
        assert info["catalogName"] == "Spring Catalog"
        assert info["isActive"] is True

    def test_payment_upsert_returns_method_view(self, dynamodb_table: Any) -> None:
        _seed_account()
        _seed_unit(version=1)
        view = _call(
            "upsertUnitPaymentMethod",
            {"unitId": UNIT, "displayName": "Venmo", "expectedUnitVersion": 1, "idempotencyKey": "p1"},
        )
        assert view["paymentMethodId"].startswith("PM#")
        assert view["displayName"] == "Venmo"
        assert view["hasQrCode"] is False
        assert view["qrCodeUrl"] is None
