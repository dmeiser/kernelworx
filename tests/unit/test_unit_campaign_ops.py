"""Unit tests for the unit-campaign Lambda handlers (Show & Sell slice 2).

Direct op-function calls (the #329 decorator lives on the router), riding moto
DynamoDB through the conftest ``dynamodb_table`` fixture. The cancellation
mapping hooks are exercised both naturally (moto's real per-reason list) and
with synthetic TransactionCanceledException errors.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import pytest
from botocore.exceptions import ClientError

from src.domain import units as rules
from src.handlers import unit_campaign_ops as ops
from src.storage import uow
from src.utils import unit_auth
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UNIT = "unit-camp-1"
SUB = "camp-sub-1"
DB_CALLER = f"ACCOUNT#{SUB}"
OTHER_CALLER = "ACCOUNT#other-sub-9"
CREATED_AT = "2026-01-01T00:00:00+00:00"
UC_ID = f"UC#{UNIT}#row-1"
UC_SK = "UC#row-1"
JOIN_CODE = "ABCD1234"
PROFILE_ID = "PROFILE#p1"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
CATALOG_ID = "CATALOG#cat-1"


def _expect_app_error(code: str, call: Any) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == code
    return raised.value


def _canceled(reason_codes: List[str]) -> ClientError:
    """A TransactionCanceledException carrying the given per-operation reasons."""
    response = {
        "Error": {"Code": "TransactionCanceledException", "Message": "Transaction cancelled"},
        "CancellationReasons": [{"Code": code, "Message": ""} for code in reason_codes],
        "ResponseMetadata": {"HTTPStatusCode": 400, "RequestId": "test", "RetryAttempts": 0},
    }
    return ClientError(response, "TransactWriteItems")


def _seed_unit(*, version: int = 1) -> None:
    """Seed the caller's unit: METADATA plus their GRANT row."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": "METADATA",
            "unitType": "Pack",
            "unitNumber": 158,
            "city": "Springfield",
            "state": "IL",
            "displayName": "Pack 158",
            "adminCount": 2,
            "activeInviteCount": 0,
            "version": version,
            "createdAt": CREATED_AT,
            "updatedAt": CREATED_AT,
        }
    )
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"GRANT#{DB_CALLER}",
            "accountId": DB_CALLER,
            "unitId": UNIT,
            "role": rules.UNIT_ROLE_ADMIN,
            "createdAt": CREATED_AT,
        }
    )


def _seed_uc_row(*, active: bool = True, version: int = 1, name: str = "Spring", year: int = 2026) -> None:
    """Seed one stored unit-campaign row under the unit's partition."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": UC_SK,
            "unitCampaignId": UC_ID,
            "unitId": UNIT,
            "campaignName": name,
            "campaignYear": year,
            "catalogId": CATALOG_ID,
            "joinCode": JOIN_CODE,
            "isActive": active,
            "version": version,
            "createdAt": CREATED_AT,
            "updatedAt": CREATED_AT,
        }
    )


def _seed_join_pointer(unit_campaign_id: str = UC_ID, code: str = JOIN_CODE) -> None:
    """Seed the JOIN pointer row a join code resolves through."""
    tables.units.put_item(Item={"pk": f"JOIN#{code}", "sk": "POINTER", "unitCampaignId": unit_campaign_id})


def _seed_catalog(
    *,
    public: bool = True,
    deleted: bool = False,
    owner: str = OTHER_CALLER,
    catalog_type: str = "USER",
    name: str = "Spring Catalog",
) -> None:
    """Seed one catalogs row for the campaign/catalog checks."""
    item: Dict[str, Any] = {
        "catalogId": CATALOG_ID,
        "isPublic": public,
        "isDeleted": deleted,
        "ownerAccountId": owner,
        "catalogType": catalog_type,
    }
    if name is not None:
        item["catalogName"] = name
    tables.catalogs.put_item(Item=item)


def _seed_profile_owner(owner: str = DB_CALLER, seller_name: Any = "Sam Seller") -> None:
    """Seed the profiles owner row (PK=ownerAccountId, SK=profileId)."""
    item: Dict[str, Any] = {"ownerAccountId": owner, "profileId": PROFILE_ID}
    if seller_name is not None:
        item["sellerName"] = seller_name
    tables.profiles.put_item(Item=item)


def _seed_campaign_row(name: str = "Fall Campaign", catalog_id: Any = CATALOG_ID) -> None:
    """Seed the campaigns-table row a seller membership points at; catalog_id None omits it."""
    item: Dict[str, Any] = {"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID, "campaignName": name}
    if catalog_id is not None:
        item["catalogId"] = catalog_id
    tables.campaigns.put_item(Item=item)


def _seed_member_row(*, status: str = "ACTIVE", version: int = 1, campaign_id: str = CAMPAIGN_ID) -> None:
    """Seed one MEMBER row under the unit's partition."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
            "profileId": PROFILE_ID,
            "unitCampaignId": UC_ID,
            "unitId": UNIT,
            "campaignId": campaign_id,
            "status": status,
            "joinedByAccountId": DB_CALLER,
            "joinedAt": CREATED_AT,
            "version": version,
        }
    )


def _seed_guard(active_uc: str = UC_ID, campaign_id: str = CAMPAIGN_ID) -> None:
    """Seed the seller campaign's single-membership guard row."""
    tables.units.put_item(Item={"pk": f"CAMPAIGN_JOIN#{campaign_id}", "sk": "GUARD", "activeUnitCampaignId": active_uc})


def _row(pk: str, sk: str) -> Optional[Dict[str, Any]]:
    """Read one base-table units row; None when missing."""
    response = tables.units.get_item(Key={"pk": pk, "sk": sk})
    item: Optional[Dict[str, Any]] = response.get("Item")
    return item


# The guard compares ISO timestamps as strings, so both forms carry the Z
# suffix and microsecond precision ``assert_no_active_unit_campaign_signups``
# stamps its "now" with. Two hours either side of the run keeps the
# comparison unambiguous.
FUTURE_ISO = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
PAST_ISO = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _seed_commit(*, status: str = "ACTIVE", end_at: str = FUTURE_ISO, show_and_sell_id: str = "ev-1") -> None:
    """Seed one SCOUT_COMMIT row under the profile's ledger partition."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{PROFILE_ID}",
            "sk": f"COMMIT#{PAST_ISO}#ev-1#slot-1",
            "status": status,
            "startAt": PAST_ISO,
            "endAt": end_at,
            "showAndSellId": show_and_sell_id,
            "slotId": "slot-1",
        }
    )


def _seed_event(status: str, *, event_id: str = "ev-1", uc_pk: str = UC_ID) -> None:
    """Seed one Show & Sell event row under a ledger partition."""
    tables.unit_campaign_ledger.put_item(Item={"pk": uc_pk, "sk": f"EVENT#{event_id}", "status": status})


def _seed_removable() -> None:
    """Seed everything a remove needs except the ledger: unit, UC row, member, guard."""
    _seed_unit()
    _seed_uc_row()
    _seed_member_row(version=1)
    _seed_guard()


class TestRequireVersion:
    """_require_version: a true non-negative int, nothing else."""

    def test_valid(self) -> None:
        assert ops._require_version({"expectedVersion": 2}) == 2

    @pytest.mark.parametrize("value", [True, None, -1, "1"])
    def test_rejected(self, value: Any) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._require_version({"expectedVersion": value}))
        assert "expectedVersion" in error.message


class TestRequireCampaignName:
    """_require_campaign_name: non-blank and bounded."""

    def test_trims(self) -> None:
        assert ops._require_campaign_name({"campaignName": "  Spring Camp "}) == "Spring Camp"

    def test_blank(self) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._require_campaign_name({"campaignName": "  "}))
        assert "must not be blank" in error.message

    def test_too_long(self) -> None:
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ops._require_campaign_name({"campaignName": "x" * 121})
        )
        assert "at most 120" in error.message


class TestRequireCampaignYear:
    """_require_campaign_year: a true int inside 2000-2100."""

    def test_valid(self) -> None:
        assert ops._require_campaign_year({"campaignYear": 2026}) == 2026

    @pytest.mark.parametrize("value", [True, "2026", 1999, 2101])
    def test_rejected(self, value: Any) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._require_campaign_year({"campaignYear": value}))
        assert "campaignYear must be 2000-2100" in error.message


class TestSplitUnitCampaignId:
    """_split_unit_campaign_id: the three shapes of the encoded id."""

    def test_valid(self) -> None:
        assert ops._split_unit_campaign_id("UC#u1#abc") == ("u1", "UC#abc")

    @pytest.mark.parametrize("value", ["UC#u", "XX#u#abc", "UC#u#a#b"])
    def test_invalid(self, value: str) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._split_unit_campaign_id(value))
        assert error.message == "Invalid unit campaign id"


class TestLoadHelpers:
    """_load_unit_campaign / _load_join_target: the missing-row and bad-id arcs."""

    def test_load_campaign_present(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        row = ops._load_unit_campaign(UNIT, UC_SK)
        assert row["unitCampaignId"] == UC_ID

    def test_load_campaign_missing(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops._load_unit_campaign(UNIT, UC_SK))
        assert error.message == "Unit campaign not found"

    def test_load_join_target_missing_pointer(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops._load_join_target(JOIN_CODE))
        assert error.message == "Join code not found"

    def test_load_join_target_bad_encoded_id(self, dynamodb_table: Any) -> None:
        _seed_join_pointer(unit_campaign_id="not-valid")
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._load_join_target(JOIN_CODE))
        assert error.message == "Invalid unit campaign id"

    def test_load_join_target_campaign_missing(self, dynamodb_table: Any) -> None:
        _seed_join_pointer()  # pointer points at a UC row that was never written
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops._load_join_target(JOIN_CODE))
        assert error.message == "Unit campaign not found"


class TestCatalogHelpers:
    """_catalog_is_shared / _assert_catalog_usable / _catalog_name arcs."""

    def test_is_shared_public(self, dynamodb_table: Any) -> None:
        _seed_catalog(public=True)
        catalog = ops._catalog_row(CATALOG_ID)
        assert catalog is not None
        assert ops._catalog_is_shared(catalog, DB_CALLER) is True

    def test_is_shared_owner(self, dynamodb_table: Any) -> None:
        _seed_catalog(public=False, owner=DB_CALLER)
        catalog = ops._catalog_row(CATALOG_ID)
        assert catalog is not None
        assert ops._catalog_is_shared(catalog, DB_CALLER) is True

    def test_is_shared_admin_managed(self, dynamodb_table: Any) -> None:
        _seed_catalog(public=False, owner=OTHER_CALLER, catalog_type="ADMIN_MANAGED")
        catalog = ops._catalog_row(CATALOG_ID)
        assert catalog is not None
        assert ops._catalog_is_shared(catalog, DB_CALLER) is True

    def test_not_shared(self, dynamodb_table: Any) -> None:
        _seed_catalog(public=False, owner=OTHER_CALLER)
        catalog = ops._catalog_row(CATALOG_ID)
        assert catalog is not None
        assert ops._catalog_is_shared(catalog, DB_CALLER) is False

    def test_usable_missing(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops._assert_catalog_usable({"catalogId": "cat-1"}, DB_CALLER)
        )
        assert error.message == "Catalog not found"

    def test_usable_deleted(self, dynamodb_table: Any) -> None:
        _seed_catalog(deleted=True)
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops._assert_catalog_usable({"catalogId": "cat-1"}, DB_CALLER)
        )
        assert error.message == "Catalog not found"

    def test_usable_forbidden(self, dynamodb_table: Any) -> None:
        _seed_catalog(public=False, owner=OTHER_CALLER)
        error = _expect_app_error(
            ErrorCode.FORBIDDEN, lambda: ops._assert_catalog_usable({"catalogId": "cat-1"}, DB_CALLER)
        )
        assert error.message == "You do not have access to this catalog"

    def test_usable_ok_normalizes(self, dynamodb_table: Any) -> None:
        _seed_catalog()
        assert ops._assert_catalog_usable({"catalogId": "cat-1"}, DB_CALLER) == CATALOG_ID

    def test_usable_blank(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ops._assert_catalog_usable({"catalogId": " "}, DB_CALLER)
        )
        assert "must not be blank" in error.message

    def test_catalog_name_missing_row(self, dynamodb_table: Any) -> None:
        assert ops._catalog_name("CATALOG#absent") is None

    def test_catalog_name_not_text(self, dynamodb_table: Any) -> None:
        tables.catalogs.put_item(Item={"catalogId": "CATALOG#weird", "catalogName": 42})
        assert ops._catalog_name("CATALOG#weird") is None

    def test_catalog_name_ok(self, dynamodb_table: Any) -> None:
        _seed_catalog()
        assert ops._catalog_name(CATALOG_ID) == "Spring Catalog"


def _fake_client_raising(reason_codes: List[str]) -> Any:
    """A stub client whose transact_write_items cancels with the given reasons."""

    class FakeClient:
        def transact_write_items(self, TransactItems: List[Dict[str, Any]]) -> None:  # noqa: N803
            raise _canceled(reason_codes)

    return FakeClient()


def _spy_queries(monkeypatch: pytest.MonkeyPatch) -> List[Tuple[str, Dict[str, Any]]]:
    """Record every ``query_all_items`` call as (table name, query kwargs); the real query still runs."""
    recorded: List[Tuple[str, Dict[str, Any]]] = []
    real = ops.query_all_items

    def spy(table: Any, query_kwargs: Dict[str, Any], **kw: Any) -> Any:
        recorded.append((table.name, query_kwargs))
        return real(table, query_kwargs, **kw)

    monkeypatch.setattr(ops, "query_all_items", spy)
    return recorded


def _spy_guard_reads(monkeypatch: pytest.MonkeyPatch) -> List[str]:
    """Record every ``_get_item`` partition key; the real read still runs."""
    keys: List[str] = []
    real = ops._get_item

    def spy(table: Any, pk: str, sk: str) -> Any:
        keys.append(pk)
        return real(table, pk, sk)

    monkeypatch.setattr(ops, "_get_item", spy)
    return keys


class TestJoinCancellation:
    """_join_cancellation: the per-reason membership conflicts and the fall-through."""

    def test_guard_reason(self) -> None:
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops._join_cancellation([{"Code": "ConditionalCheckFailed"}, {"Code": "None"}], _canceled([])),
        )
        assert error.message == "This seller campaign already has an active unit campaign membership"

    def test_member_reason(self) -> None:
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops._join_cancellation([{"Code": "None"}, {"Code": "ConditionalCheckFailed"}], _canceled([])),
        )
        assert error.message == "This profile is already a member of this unit campaign"

    def test_all_none_falls_through(self) -> None:
        assert ops._join_cancellation([{"Code": "None"}, {"Code": "None"}], _canceled([])) is None

    def test_campaign_availability_reason(self) -> None:
        # Queue slot 3 is the campaigns-table existence/isActive check the
        # bind-existing path queues after the unit campaign's own check.
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops._join_cancellation(
                [{"Code": "None"}, {"Code": "None"}, {"Code": "None"}, {"Code": "ConditionalCheckFailed"}],
                _canceled([]),
            ),
        )
        assert error.message == "This seller campaign is no longer available for this unit campaign"


class TestRedeemCancellation:
    """_redeem_cancellation: the invite-conflict and existing-grant mappings."""

    def test_invite_delete_raced(self) -> None:
        error = _expect_app_error(
            ErrorCode.INVITE_ALREADY_USED,
            lambda: ops._redeem_cancellation(
                [{"Code": "ConditionalCheckFailed"}, {"Code": "None"}, {"Code": "None"}], _canceled([])
            ),
        )
        assert error.message == "This invite has already been redeemed"

    def test_invite_row_raced(self) -> None:
        error = _expect_app_error(
            ErrorCode.INVITE_ALREADY_USED,
            lambda: ops._redeem_cancellation(
                [{"Code": "None"}, {"Code": "ConditionalCheckFailed"}, {"Code": "None"}], _canceled([])
            ),
        )
        assert error.message == "This invite has already been redeemed"

    def test_grant_exists(self) -> None:
        error = _expect_app_error(
            ErrorCode.ALREADY_EXISTS,
            lambda: ops._redeem_cancellation(
                [{"Code": "None"}, {"Code": "None"}, {"Code": "ConditionalCheckFailed"}], _canceled([])
            ),
        )
        assert error.message == "This account already has access to this unit"

    def test_all_none_falls_through(self) -> None:
        assert ops._redeem_cancellation([{"Code": "None"}, {"Code": "None"}, {"Code": "None"}], _canceled([])) is None


class TestCreateUnitCampaign:
    """createUnitCampaign: the campaign row, its join pointer, and the guards."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_catalog()
        view = ops.create_unit_campaign(
            {
                "unitId": UNIT,
                "campaignName": "Spring",
                "campaignYear": 2026,
                "catalogId": "cat-1",
                "idempotencyKey": "c1",
            },
            SUB,
        )
        assert view["unitCampaignId"].startswith(f"UC#{UNIT}#")
        assert len(view["joinCode"]) == 8
        assert view["isActive"] is True
        assert view["version"] == 1
        assert view["campaignName"] == "Spring"
        assert view["catalogId"] == CATALOG_ID
        row = _row(f"UNIT#{UNIT}", view["sk"])
        assert row is not None
        assert row["joinCode"] == view["joinCode"]
        pointer = _row(f"JOIN#{view['joinCode']}", "POINTER")
        assert pointer is not None
        assert pointer["unitCampaignId"] == view["unitCampaignId"]

    def test_replay(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_catalog()
        args = {
            "unitId": UNIT,
            "campaignName": "Spring",
            "campaignYear": 2026,
            "catalogId": "cat-1",
            "idempotencyKey": "c1",
        }
        first = ops.create_unit_campaign(args, SUB)
        second = ops.create_unit_campaign(args, SUB)
        assert second["joinCode"] == first["joinCode"]

    def test_replay_conflict(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_catalog()
        ops.create_unit_campaign(
            {
                "unitId": UNIT,
                "campaignName": "Spring",
                "campaignYear": 2026,
                "catalogId": "cat-1",
                "idempotencyKey": "c1",
            },
            SUB,
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.create_unit_campaign(
                {
                    "unitId": UNIT,
                    "campaignName": "Fall",
                    "campaignYear": 2026,
                    "catalogId": "cat-1",
                    "idempotencyKey": "c1",
                },
                SUB,
            ),
        )
        assert "different parameters" in error.message

    def test_not_admin(self, dynamodb_table: Any) -> None:
        tables.units.put_item(Item={"pk": f"UNIT#{UNIT}", "sk": "METADATA", "version": 1})
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.create_unit_campaign(
                {
                    "unitId": UNIT,
                    "campaignName": "Spring",
                    "campaignYear": 2026,
                    "catalogId": "cat-1",
                    "idempotencyKey": "c1",
                },
                SUB,
            ),
        )
        assert error.message == "Unit not found"

    def test_blank_name(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_catalog()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.create_unit_campaign(
                {
                    "unitId": UNIT,
                    "campaignName": "  ",
                    "campaignYear": 2026,
                    "catalogId": "cat-1",
                    "idempotencyKey": "c1",
                },
                SUB,
            ),
        )
        assert "must not be blank" in error.message

    def test_bad_year(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_catalog()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.create_unit_campaign(
                {
                    "unitId": UNIT,
                    "campaignName": "Spring",
                    "campaignYear": 1999,
                    "catalogId": "cat-1",
                    "idempotencyKey": "c1",
                },
                SUB,
            ),
        )
        assert "campaignYear" in error.message

    def test_catalog_missing(self, dynamodb_table: Any) -> None:
        _seed_unit()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.create_unit_campaign(
                {
                    "unitId": UNIT,
                    "campaignName": "Spring",
                    "campaignYear": 2026,
                    "catalogId": "cat-1",
                    "idempotencyKey": "c1",
                },
                SUB,
            ),
        )
        assert error.message == "Catalog not found"

    def test_catalog_private(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_catalog(public=False, owner=OTHER_CALLER)
        error = _expect_app_error(
            ErrorCode.FORBIDDEN,
            lambda: ops.create_unit_campaign(
                {
                    "unitId": UNIT,
                    "campaignName": "Spring",
                    "campaignYear": 2026,
                    "catalogId": "cat-1",
                    "idempotencyKey": "c1",
                },
                SUB,
            ),
        )
        assert "do not have access" in error.message

    def test_missing_idempotency_key(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_catalog()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.create_unit_campaign(
                {"unitId": UNIT, "campaignName": "Spring", "campaignYear": 2026, "catalogId": "cat-1"}, SUB
            ),
        )
        assert "Idempotency key" in error.message


class TestUpdateUnitCampaign:
    """updateUnitCampaign: the version-guarded field merge."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row(version=1)
        view = ops.update_unit_campaign(
            {
                "unitCampaignId": UC_ID,
                "campaignName": "Fall",
                "campaignYear": 2027,
                "isActive": False,
                "expectedVersion": 1,
                "idempotencyKey": "u1",
            },
            SUB,
        )
        assert view["version"] == 2
        assert view["campaignName"] == "Fall"
        assert view["campaignYear"] == 2027
        assert view["isActive"] is False
        row = _row(f"UNIT#{UNIT}", UC_SK)
        assert row is not None
        assert row["version"] == 2
        assert row["campaignName"] == "Fall"

    def test_partial_update_keeps_stored_fields(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row(name="Spring", year=2026)
        view = ops.update_unit_campaign({"unitCampaignId": UC_ID, "expectedVersion": 1, "idempotencyKey": "u1"}, SUB)
        assert view["campaignName"] == "Spring"
        assert view["campaignYear"] == 2026
        assert view["isActive"] is True
        assert view["version"] == 2

    def test_version_conflict(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row(version=3)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.update_unit_campaign(
                {"unitCampaignId": UC_ID, "campaignName": "Fall", "expectedVersion": 1, "idempotencyKey": "u1"}, SUB
            ),
        )
        assert error.message == "Concurrent modification conflict"

    def test_not_admin(self, dynamodb_table: Any) -> None:
        tables.units.put_item(Item={"pk": f"UNIT#{UNIT}", "sk": "METADATA", "version": 1})
        _seed_uc_row()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.update_unit_campaign(
                {"unitCampaignId": UC_ID, "campaignName": "Fall", "expectedVersion": 1, "idempotencyKey": "u1"}, SUB
            ),
        )
        assert error.message == "Unit not found"

    def test_bad_id(self, dynamodb_table: Any) -> None:
        _seed_unit()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.update_unit_campaign(
                {"unitCampaignId": "nope", "campaignName": "Fall", "expectedVersion": 1, "idempotencyKey": "u1"}, SUB
            ),
        )
        assert error.message == "Invalid unit campaign id"

    def test_missing_expected_version(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.update_unit_campaign(
                {"unitCampaignId": UC_ID, "campaignName": "Fall", "idempotencyKey": "u1"}, SUB
            ),
        )
        assert "expectedVersion" in error.message

    def test_replay(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row(version=1)
        args = {"unitCampaignId": UC_ID, "campaignName": "Fall", "expectedVersion": 1, "idempotencyKey": "u1"}
        first = ops.update_unit_campaign(args, SUB)
        second = ops.update_unit_campaign(args, SUB)
        assert second["version"] == first["version"] == 2
        row = _row(f"UNIT#{UNIT}", UC_SK)
        assert row is not None
        assert row["version"] == 2


class TestUnitCampaignJoinInfo:
    """joinInfo: the join page's data for one code, active or not."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row()
        _seed_join_pointer()
        _seed_catalog()
        info = ops.unit_campaign_join_info({"joinCode": JOIN_CODE.lower()})
        assert info["unitCampaignId"] == UC_ID
        assert info["unitId"] == UNIT
        assert info["unitDisplayName"] == "Pack 158"
        assert info["unitType"] == "Pack"
        assert info["unitNumber"] == 158
        assert info["city"] == "Springfield"
        assert info["state"] == "IL"
        assert info["campaignName"] == "Spring"
        assert info["campaignYear"] == 2026
        assert info["catalogId"] == CATALOG_ID
        assert info["catalogName"] == "Spring Catalog"
        assert info["isActive"] is True

    def test_pointer_missing(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.unit_campaign_join_info({"joinCode": JOIN_CODE}))
        assert error.message == "Join code not found"

    def test_unit_metadata_missing(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.unit_campaign_join_info({"joinCode": JOIN_CODE}))
        assert error.message == "Unit not found"

    def test_catalog_missing(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row()
        _seed_join_pointer()
        info = ops.unit_campaign_join_info({"joinCode": JOIN_CODE})
        assert info["catalogName"] is None

    def test_inactive_campaign(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row(active=False)
        _seed_join_pointer()
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.unit_campaign_join_info({"joinCode": JOIN_CODE}))
        assert error.message == "Unit campaign not found"

    def test_blank_code(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops.unit_campaign_join_info({"joinCode": " "}))
        assert "must not be blank" in error.message


class TestJoinUnitCampaign:
    """joinUnitCampaign: profile access, the guard, the membership row, and the cancels."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()
        view = ops.join_unit_campaign(
            {"profileId": "p1", "joinCode": JOIN_CODE.lower(), "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
        )
        assert view["status"] == "ACTIVE"
        assert view["profileId"] == PROFILE_ID
        assert view["campaignId"] == CAMPAIGN_ID
        assert view["joinedByAccountId"] == DB_CALLER
        assert view["version"] == 1
        member = _row(f"UNIT#{UNIT}", view["sk"])
        assert member is not None
        assert member["status"] == "ACTIVE"
        guard = _row(f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "GUARD")
        assert guard is not None
        assert guard["activeUnitCampaignId"] == UC_ID

    def test_not_profile_owner(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner(owner=OTHER_CALLER)
        _seed_campaign_row()
        error = _expect_app_error(
            ErrorCode.FORBIDDEN,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert "WRITE access" in error.message

    def test_profile_missing(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_campaign_row()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Profile PROFILE#p1 not found"

    def test_seller_campaign_missing(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Campaign not found"

    def test_inactive_seller_campaign(self, dynamodb_table: Any) -> None:
        _seed_uc_row(active=False)
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "This unit campaign is not accepting new sellers"

    def test_explicit_join_to_deactivated_campaign_conflicts(self, dynamodb_table: Any) -> None:
        # The in-transaction campaigns check refuses a campaign that was
        # deactivated (or deleted) since it was read: an explicit campaignId
        # never silently binds a membership to an inactive seller campaign.
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID, active=False)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "This seller campaign is no longer available for this unit campaign"

    def test_campaign_vanishing_before_commit_conflicts(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The campaign row read fine at resolution time and is gone by commit:
        # the in-transaction check cancels the join instead of writing a
        # membership that points at a deleted campaign.
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID)
        monkeypatch.setattr(
            uow, "_default_client", lambda: _fake_client_raising(["None", "None", "None", "ConditionalCheckFailed"])
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "This seller campaign is no longer available for this unit campaign"

    def test_seller_campaign_catalog_missing(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row(catalog_id=None)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Seller campaign catalog must match the unit campaign catalog"

    def test_seller_campaign_catalog_mismatch(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row(catalog_id="CATALOG#other-catalog")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Seller campaign catalog must match the unit campaign catalog"

    def test_guard_conflict(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()
        _seed_guard(active_uc="CAMPAIGN#other-unit-campaign")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "This seller campaign already has an active unit campaign membership"

    def test_member_conflict(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()
        _seed_member_row(status="ACTIVE")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "This profile is already a member of this unit campaign"

    def test_rejoin_after_removed(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()
        _seed_member_row(status="REMOVED")
        view = ops.join_unit_campaign(
            {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
        )
        assert view["status"] == "ACTIVE"

    def test_membership_bound_to_different_campaign(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()
        _seed_member_row(status="REMOVED", campaign_id="CAMPAIGN#other-camp")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Scout membership is already bound to a different seller campaign"

    def test_replay(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()
        args = {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}
        first = ops.join_unit_campaign(args, SUB)
        second = ops.join_unit_campaign(args, SUB)
        assert second["unitCampaignId"] == first["unitCampaignId"]
        member = _row(f"UNIT#{UNIT}", first["sk"])
        assert member is not None
        assert member["version"] == 1

    def test_unrecognized_cancellation(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()
        monkeypatch.setattr(uow, "_default_client", lambda: _fake_client_raising(["None", "None", "None"]))
        error = _expect_app_error(
            ErrorCode.DATABASE_ERROR,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Database operation failed"

    def test_missing_idempotency_key(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.join_unit_campaign({"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1"}, SUB),
        )
        assert "Idempotency key" in error.message

    def test_blank_join_code(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": " ", "campaignId": "camp-1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert "must not be blank" in error.message

    def test_blank_campaign_id_is_invalid(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.join_unit_campaign(
                {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": " ", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert "must not be blank" in error.message


def _seed_active_campaign(
    campaign_id: str,
    *,
    catalog_id: Any = CATALOG_ID,
    created_at: str = CREATED_AT,
    name: str = "Camp",
    active: bool = True,
) -> None:
    """Seed a campaigns-table row the way createCampaign writes it (isActive set)."""
    item: Dict[str, Any] = {
        "profileId": PROFILE_ID,
        "campaignId": campaign_id,
        "campaignName": name,
        "campaignYear": 2026,
        "catalogId": catalog_id,
        "isActive": active,
        "createdAt": created_at,
        "updatedAt": CREATED_AT,
    }
    tables.campaigns.put_item(Item=item)


def _auto_join(idempotency_key: str = "auto-1", join_code: str = JOIN_CODE) -> Any:
    """The one-click join: a join code and a profile, no campaignId."""
    return ops.join_unit_campaign({"profileId": "p1", "joinCode": join_code, "idempotencyKey": idempotency_key}, SUB)


def _profile_campaign_count() -> int:
    """How many campaigns rows the profile carries (the duplicate-provisioning check)."""
    response = tables.campaigns.query(
        KeyConditionExpression="profileId = :pid", ExpressionAttributeValues={":pid": PROFILE_ID}
    )
    return len(response.get("Items", []))


class TestJoinUnitCampaignAutoProvision:
    """joinUnitCampaign without a campaignId: the deterministic provision-or-select.

    The one-click flow's server half: the profile's oldest active campaign on
    the unit campaign's catalog whose guard is free or bound to this same unit
    campaign wins, a removed membership rejoins its own campaign while that
    campaign is still joinable (otherwise the conflict names why it cannot),
    and a profile with nothing joinable gets a fresh campaign (unit campaign's
    name/year/catalog) with its latestCampaignId stamped in the same
    transaction (#331). A campaign ACTIVE-bound elsewhere or on a mismatched
    catalog is never reused, and repeats never duplicate.
    """

    def test_provisions_when_profile_has_no_campaigns(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        view = _auto_join()
        campaign_id = str(view["campaignId"])
        assert view["status"] == "ACTIVE"
        assert campaign_id != CAMPAIGN_ID and campaign_id.startswith("CAMPAIGN#")
        # The provisioned campaign carries the unit campaign's identity.
        camp = tables.campaigns.get_item(Key={"profileId": PROFILE_ID, "campaignId": campaign_id}).get("Item")
        assert camp is not None
        assert camp["campaignName"] == "Spring"
        assert camp["campaignYear"] == 2026
        assert camp["catalogId"] == CATALOG_ID
        assert camp["isActive"] is True
        # The canonical campaigns-table stamps and the #746 zero counters.
        assert camp["createdAt"].endswith("Z") and camp["updatedAt"].endswith("Z")
        assert camp["totalOrders"] == 0 and camp["totalRevenueCents"] == 0
        # The guard and the membership bind the provisioned campaign.
        guard = _row(f"CAMPAIGN_JOIN#{campaign_id}", "GUARD")
        assert guard is not None and guard["activeUnitCampaignId"] == UC_ID
        member = _row(f"UNIT#{UNIT}", view["sk"])
        assert member is not None and member["campaignId"] == campaign_id
        # The profile's latestCampaignId pointer is stamped in the same write (#331).
        profile = tables.profiles.get_item(Key={"ownerAccountId": DB_CALLER, "profileId": PROFILE_ID}).get("Item")
        assert profile is not None and profile["latestCampaignId"] == campaign_id

    def test_reuses_existing_matching_unbound_campaign(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID)
        view = _auto_join()
        assert view["campaignId"] == CAMPAIGN_ID
        # No second campaign was provisioned.
        assert _profile_campaign_count() == 1

    def test_selects_oldest_candidate_deterministically(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign("CAMPAIGN#camp-new", created_at="2026-06-01T00:00:00+00:00")
        _seed_active_campaign("CAMPAIGN#camp-old", created_at="2026-01-01T00:00:00+00:00")
        assert _auto_join()["campaignId"] == "CAMPAIGN#camp-old"

    def test_tie_breaks_equal_created_at_by_campaign_id(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign("CAMPAIGN#camp-b")
        _seed_active_campaign("CAMPAIGN#camp-a")
        assert _auto_join()["campaignId"] == "CAMPAIGN#camp-a"

    def test_never_reuses_campaign_bound_elsewhere(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID)
        _seed_guard(active_uc="CAMPAIGN#other-unit-campaign", campaign_id=CAMPAIGN_ID)
        view = _auto_join()
        # The bound campaign is skipped; a fresh one is provisioned instead.
        assert view["campaignId"] != CAMPAIGN_ID
        assert _row(f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "GUARD")["activeUnitCampaignId"] == "CAMPAIGN#other-unit-campaign"

    def test_prefers_unbound_candidate_over_bound_one(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign("CAMPAIGN#camp-bound", created_at="2026-01-01T00:00:00+00:00")
        _seed_guard(active_uc="CAMPAIGN#other-unit-campaign", campaign_id="CAMPAIGN#camp-bound")
        _seed_active_campaign("CAMPAIGN#camp-free", created_at="2026-02-01T00:00:00+00:00")
        assert _auto_join()["campaignId"] == "CAMPAIGN#camp-free"

    def test_skips_mismatched_catalog_and_inactive_campaigns(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign("CAMPAIGN#camp-other-catalog", catalog_id="CATALOG#other")
        _seed_active_campaign("CAMPAIGN#camp-inactive", active=False)
        view = _auto_join()
        assert view["campaignId"] not in ("CAMPAIGN#camp-other-catalog", "CAMPAIGN#camp-inactive")

    def test_same_uc_bound_guard_campaign_is_a_candidate(self, dynamodb_table: Any) -> None:
        # A stale guard bound to THIS unit campaign keeps the campaign joinable
        # (the guard put then fails loudly instead of double-binding).
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID)
        _seed_guard(active_uc=UC_ID, campaign_id=CAMPAIGN_ID)
        error = _expect_app_error(ErrorCode.CONFLICT, _auto_join)
        assert error.message == "This seller campaign already has an active unit campaign membership"

    def test_removed_membership_reuses_its_own_campaign(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID)
        _seed_member_row(status="REMOVED", campaign_id=CAMPAIGN_ID)
        view = _auto_join()
        assert view["campaignId"] == CAMPAIGN_ID
        assert _profile_campaign_count() == 1

    def test_removed_membership_bound_to_deleted_campaign_conflicts(self, dynamodb_table: Any) -> None:
        # The membership row stays bound to its campaign forever: when the
        # stored campaign is gone, the rejoin short-circuits with the reason
        # instead of falling through to a campaign the binding check would
        # refuse — and nothing new is provisioned.
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID)
        _seed_member_row(status="REMOVED", campaign_id="CAMPAIGN#gone-camp")
        error = _expect_app_error(ErrorCode.CONFLICT, _auto_join)
        assert error.message == (
            "This membership can only rejoin its original seller campaign, but it no longer exists"
        )
        assert _profile_campaign_count() == 1

    def test_removed_membership_whose_campaign_was_deactivated_conflicts(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID, active=False)
        _seed_member_row(status="REMOVED", campaign_id=CAMPAIGN_ID)
        error = _expect_app_error(ErrorCode.CONFLICT, _auto_join)
        assert error.message == (
            "This membership can only rejoin its original seller campaign, but it is no longer active"
        )

    def test_removed_membership_whose_campaign_changed_catalog_conflicts(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID, catalog_id="CATALOG#other")
        _seed_member_row(status="REMOVED", campaign_id=CAMPAIGN_ID)
        error = _expect_app_error(ErrorCode.CONFLICT, _auto_join)
        assert error.message == (
            "This membership can only rejoin its original seller campaign, "
            "but its catalog no longer matches the unit campaign's catalog"
        )

    def test_removed_membership_whose_campaign_was_rebound_elsewhere_conflicts(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID)
        _seed_guard(active_uc="CAMPAIGN#other-unit-campaign", campaign_id=CAMPAIGN_ID)
        _seed_member_row(status="REMOVED", campaign_id=CAMPAIGN_ID)
        error = _expect_app_error(ErrorCode.CONFLICT, _auto_join)
        assert error.message == (
            "This membership can only rejoin its original seller campaign, "
            "but it is already bound to a different unit campaign"
        )

    def test_omitted_isActive_campaign_is_a_candidate(self, dynamodb_table: Any) -> None:
        # A campaigns row that carries no isActive attribute reads as active —
        # the same default every other campaign path applies — so the
        # one-click join reuses it instead of provisioning a duplicate.
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_campaign_row()  # no isActive attribute
        view = _auto_join()
        assert view["campaignId"] == CAMPAIGN_ID
        assert _profile_campaign_count() == 1

    def test_unit_campaign_row_without_isActive_is_joinable(self, dynamodb_table: Any) -> None:
        # An omitted isActive on the unit campaign row reads as active on both
        # the read-side screen and the in-transaction check.
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": UC_SK,
                "unitCampaignId": UC_ID,
                "unitId": UNIT,
                "campaignName": "Spring",
                "campaignYear": 2026,
                "catalogId": CATALOG_ID,
                "joinCode": JOIN_CODE,
                "version": 1,
                "createdAt": CREATED_AT,
                "updatedAt": CREATED_AT,
            }
        )
        _seed_join_pointer()
        _seed_profile_owner()
        view = _auto_join()
        assert view["status"] == "ACTIVE"
        assert view["campaignId"].startswith("CAMPAIGN#")

    def test_active_member_conflicts_before_any_provisioning(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_member_row(status="ACTIVE")
        error = _expect_app_error(ErrorCode.CONFLICT, _auto_join)
        assert error.message == "This profile is already a member of this unit campaign"
        # No campaign was provisioned for the refused repeat join.
        assert _profile_campaign_count() == 0

    def test_shared_profile_resolves_owner_through_the_share(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The profile belongs to someone else; the caller holds a WRITE share.
        # The share row itself — a strongly consistent read — names the owner,
        # so the eventually-consistent GSI is never consulted.
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner(owner=OTHER_CALLER)
        tables.shares.put_item(
            Item={
                "profileId": PROFILE_ID,
                "targetAccountId": DB_CALLER,
                "ownerAccountId": OTHER_CALLER,
                "permissions": ["WRITE"],
            }
        )
        recorded = _spy_queries(monkeypatch)
        view = _auto_join()
        campaign_id = str(view["campaignId"])
        # The latestCampaignId stamp lands on the OWNER's row, not the caller's.
        profile = tables.profiles.get_item(Key={"ownerAccountId": OTHER_CALLER, "profileId": PROFILE_ID}).get("Item")
        assert profile is not None and profile["latestCampaignId"] == campaign_id
        assert not [name for name, kwargs in recorded if kwargs.get("IndexName") == "profileId-index"]

    def test_share_without_owner_falls_back_to_the_gsi(self, dynamodb_table: Any) -> None:
        # A share row that carries no ownerAccountId leaves the GSI as the
        # locator of last resort — the same fallback the access check uses.
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner(owner=OTHER_CALLER)
        tables.shares.put_item(Item={"profileId": PROFILE_ID, "targetAccountId": DB_CALLER, "permissions": ["WRITE"]})
        view = _auto_join()
        profile = tables.profiles.get_item(Key={"ownerAccountId": OTHER_CALLER, "profileId": PROFILE_ID}).get("Item")
        assert profile is not None and profile["latestCampaignId"] == str(view["campaignId"])

    def test_candidates_query_is_strongly_consistent(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # FUNC-3: the profile's campaigns are queried strongly consistently —
        # a campaign written moments before the join must be a candidate.
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID)
        recorded = _spy_queries(monkeypatch)
        assert _auto_join()["campaignId"] == CAMPAIGN_ID
        campaign_queries = [kwargs for name, kwargs in recorded if name == tables.campaigns.name]
        assert campaign_queries and all(q.get("ConsistentRead") is True for q in campaign_queries)

    def test_guard_short_circuit_reads_one_guard(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        # PERF-2: the oldest candidate's guard is free, so the selection stops
        # after ONE guard read even though another candidate follows.
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign("CAMPAIGN#camp-old", created_at="2026-01-01T00:00:00+00:00")
        _seed_active_campaign("CAMPAIGN#camp-new", created_at="2026-06-01T00:00:00+00:00")
        keys = _spy_guard_reads(monkeypatch)
        assert _auto_join()["campaignId"] == "CAMPAIGN#camp-old"
        assert [k for k in keys if k.startswith("CAMPAIGN_JOIN#")] == ["CAMPAIGN_JOIN#CAMPAIGN#camp-old"]

    def test_guard_short_circuit_stops_at_first_free_candidate(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The oldest candidate is bound elsewhere: its guard is read, the next
        # free candidate wins, and the third candidate's guard is never read.
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign("CAMPAIGN#camp-bound", created_at="2026-01-01T00:00:00+00:00")
        _seed_guard(active_uc="CAMPAIGN#other-unit-campaign", campaign_id="CAMPAIGN#camp-bound")
        _seed_active_campaign("CAMPAIGN#camp-free", created_at="2026-02-01T00:00:00+00:00")
        _seed_active_campaign("CAMPAIGN#camp-later", created_at="2026-03-01T00:00:00+00:00")
        keys = _spy_guard_reads(monkeypatch)
        assert _auto_join()["campaignId"] == "CAMPAIGN#camp-free"
        guard_reads = [k for k in keys if k.startswith("CAMPAIGN_JOIN#")]
        assert guard_reads == ["CAMPAIGN_JOIN#CAMPAIGN#camp-bound", "CAMPAIGN_JOIN#CAMPAIGN#camp-free"]

    def test_unit_campaign_without_catalog_is_internal_error(self, dynamodb_table: Any) -> None:
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": UC_SK,
                "unitCampaignId": UC_ID,
                "unitId": UNIT,
                "campaignName": "Spring",
                "campaignYear": 2026,
                "joinCode": JOIN_CODE,
                "isActive": True,
                "version": 1,
                "createdAt": CREATED_AT,
                "updatedAt": CREATED_AT,
            }
        )
        _seed_join_pointer()
        _seed_profile_owner()
        error = _expect_app_error(ErrorCode.INTERNAL_ERROR, _auto_join)
        assert error.message == "Unit campaign has no catalog to sell from"

    def test_inactive_unit_campaign(self, dynamodb_table: Any) -> None:
        _seed_uc_row(active=False)
        _seed_join_pointer()
        _seed_profile_owner()
        error = _expect_app_error(ErrorCode.NOT_FOUND, _auto_join)
        assert error.message == "This unit campaign is not accepting new sellers"

    def test_replay_returns_the_original_without_duplicating(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        first = _auto_join("auto-1")
        second = _auto_join("auto-1")
        assert second["campaignId"] == first["campaignId"]
        assert second["sk"] == first["sk"]
        assert _profile_campaign_count() == 1

    def test_fresh_key_after_success_conflicts_without_duplicating(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        first = _auto_join("auto-1")
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: _auto_join("auto-2"))
        assert error.message == "This profile is already a member of this unit campaign"
        assert _profile_campaign_count() == 1
        assert _row(f"UNIT#{UNIT}", first["sk"])["status"] == "ACTIVE"

    def test_idempotency_key_shared_with_an_explicit_join_conflicts(self, dynamodb_table: Any) -> None:
        _seed_uc_row()
        _seed_join_pointer()
        _seed_profile_owner()
        _seed_active_campaign(CAMPAIGN_ID)
        ops.join_unit_campaign(
            {"profileId": "p1", "joinCode": JOIN_CODE, "campaignId": "camp-1", "idempotencyKey": "shared-1"}, SUB
        )
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: _auto_join("shared-1"))
        assert error.message == "Idempotency key reused with different parameters"


class TestProfileOwnerId:
    """_profile_owner_id directly: the own partition, then the share row, then the GSI."""

    def test_own_partition_short_circuits(self, dynamodb_table: Any) -> None:
        _seed_profile_owner()
        assert ops._profile_owner_id(PROFILE_ID, DB_CALLER) == DB_CALLER

    def test_no_share_row_still_falls_back_to_the_gsi(self, dynamodb_table: Any) -> None:
        # The caller reaches _profile_owner_id without any share row: the
        # owner is located through the eventually-consistent GSI.
        _seed_profile_owner(owner=OTHER_CALLER)
        assert ops._profile_owner_id(PROFILE_ID, DB_CALLER) == OTHER_CALLER


class TestRemoveUnitCampaignMembership:
    """removeUnitCampaignMembership: the member goes REMOVED and the guard frees."""

    def test_happy_path(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row()
        _seed_member_row(version=1)
        _seed_guard()
        view = ops.remove_unit_campaign_membership(
            {"unitCampaignId": UC_ID, "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "j1"}, SUB
        )
        assert view["status"] == "REMOVED"
        assert view["removedByAccountId"] == DB_CALLER
        assert view["version"] == 2
        member = _row(f"UNIT#{UNIT}", f"{UC_SK}#MEMBER#{PROFILE_ID}")
        assert member is not None
        assert member["status"] == "REMOVED"
        assert member["version"] == 2
        guard = _row(f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "GUARD")
        assert guard is not None
        assert guard["activeUnitCampaignId"] == ""

    def test_member_missing(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.remove_unit_campaign_membership(
                {"unitCampaignId": UC_ID, "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Membership not found"

    def test_not_admin(self, dynamodb_table: Any) -> None:
        tables.units.put_item(Item={"pk": f"UNIT#{UNIT}", "sk": "METADATA", "version": 1})
        _seed_uc_row()
        _seed_member_row()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.remove_unit_campaign_membership(
                {"unitCampaignId": UC_ID, "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Unit not found"

    def test_version_conflict(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row()
        _seed_member_row(version=2)
        _seed_guard()
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.remove_unit_campaign_membership(
                {"unitCampaignId": UC_ID, "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Concurrent modification conflict"

    def test_already_removed(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row()
        _seed_member_row(status="REMOVED")
        _seed_guard()
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.remove_unit_campaign_membership(
                {"unitCampaignId": UC_ID, "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Concurrent modification conflict"

    def test_replay(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row()
        _seed_member_row(version=1)
        _seed_guard()
        args = {"unitCampaignId": UC_ID, "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "j1"}
        first = ops.remove_unit_campaign_membership(args, SUB)
        second = ops.remove_unit_campaign_membership(args, SUB)
        assert second["status"] == first["status"] == "REMOVED"
        member = _row(f"UNIT#{UNIT}", f"{UC_SK}#MEMBER#{PROFILE_ID}")
        assert member is not None
        assert member["version"] == 2

    def test_replay_conflict_prefixed_profile(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row()
        _seed_member_row(version=1)
        _seed_guard()
        ops.remove_unit_campaign_membership(
            {"unitCampaignId": UC_ID, "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "j1"}, SUB
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.remove_unit_campaign_membership(
                {"unitCampaignId": UC_ID, "profileId": PROFILE_ID, "expectedVersion": 1, "idempotencyKey": "j1"}, SUB
            ),
        )
        assert "different parameters" in error.message

    def test_bad_id(self, dynamodb_table: Any) -> None:
        _seed_unit()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.remove_unit_campaign_membership(
                {"unitCampaignId": "nope", "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "j1"}, SUB
            ),
        )
        assert error.message == "Invalid unit campaign id"

    def test_missing_expected_version(self, dynamodb_table: Any) -> None:
        _seed_unit()
        _seed_uc_row()
        _seed_member_row()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.remove_unit_campaign_membership(
                {"unitCampaignId": UC_ID, "profileId": "p1", "idempotencyKey": "j1"}, SUB
            ),
        )
        assert "expectedVersion" in error.message


class TestRemoveActiveSignupGuard:
    """remove's queue refuses while the Scout holds a live Show & Sell signup (SHOULD-5).

    The guard reads the ledger's ``SCOUT_COMMIT#<profileId>`` partition and
    the ``EVENT#`` row each live commitment references under this Unit
    Campaign's own ``UC#...`` partition: a commitment whose shift has not
    ended yet, pointing at an event that is neither CANCELLED nor FINALIZED,
    blocks the removal with CONFLICT. The refusal happens inside the queued
    transaction body before anything is written, so the member and guard
    rows stay untouched.
    """

    ARGS = {"unitCampaignId": UC_ID, "profileId": "p1", "expectedVersion": 1, "idempotencyKey": "j1"}

    def _assert_refused_untouched(self) -> None:
        """The removal refuses with CONFLICT and mutates neither the member nor the guard."""
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.remove_unit_campaign_membership(self.ARGS, SUB),
        )
        assert "active Show & Sell shift signups" in error.message
        member = _row(f"UNIT#{UNIT}", f"{UC_SK}#MEMBER#{PROFILE_ID}")
        assert member is not None
        assert member["status"] == "ACTIVE"
        guard = _row(f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "GUARD")
        assert guard is not None
        assert guard["activeUnitCampaignId"] == UC_ID

    def _assert_removed(self) -> None:
        """The removal succeeds: the member goes REMOVED."""
        view = ops.remove_unit_campaign_membership(self.ARGS, SUB)
        assert view["status"] == "REMOVED"

    def test_scheduled_event_with_live_shift_refuses(self, dynamodb_table: Any) -> None:
        """An upcoming shift on a SCHEDULED event blocks the removal."""
        _seed_removable()
        _seed_commit()
        _seed_event("SCHEDULED")
        self._assert_refused_untouched()

    def test_active_event_with_live_shift_refuses(self, dynamodb_table: Any) -> None:
        """A shift on an already-ACTIVE event blocks the removal."""
        _seed_removable()
        _seed_commit()
        _seed_event("ACTIVE")
        self._assert_refused_untouched()

    def test_ended_shift_allows_removal(self, dynamodb_table: Any) -> None:
        """A commitment whose shift has already ended never blocks."""
        _seed_removable()
        _seed_commit(end_at=PAST_ISO)
        _seed_event("SCHEDULED")
        self._assert_removed()

    def test_cancelled_event_allows_removal(self, dynamodb_table: Any) -> None:
        """A cancelled event's signup is not a live shift."""
        _seed_removable()
        _seed_commit()
        _seed_event("CANCELLED")
        self._assert_removed()

    def test_finalized_event_allows_removal(self, dynamodb_table: Any) -> None:
        """A finalized event's signup is not a live shift."""
        _seed_removable()
        _seed_commit()
        _seed_event("FINALIZED")
        self._assert_removed()

    def test_event_under_another_campaign_allows_removal(self, dynamodb_table: Any) -> None:
        """A commitment to another campaign's event does not block this removal."""
        _seed_removable()
        _seed_commit()
        _seed_event("SCHEDULED", uc_pk="UC#other-unit#other-row")
        self._assert_removed()

    def test_non_active_commit_allows_removal(self, dynamodb_table: Any) -> None:
        """A commitment that is not ACTIVE (already cancelled) never blocks."""
        _seed_removable()
        _seed_commit(status="CANCELLED")
        _seed_event("SCHEDULED")
        self._assert_removed()

    def test_commit_without_event_id_allows_removal(self, dynamodb_table: Any) -> None:
        """A live commitment with no showAndSellId references no event and never blocks."""
        _seed_removable()
        _seed_commit(show_and_sell_id="")
        self._assert_removed()

    def test_empty_ledger_allows_removal(self, dynamodb_table: Any) -> None:
        """A Scout with no commitments at all removes without anything blocking."""
        _seed_removable()
        self._assert_removed()


class TestUnitAuthSignupHelpers:
    """assert_no_active_unit_campaign_signups directly, plus the guard's validation edges."""

    def test_injected_ledger_table(self, dynamodb_table: Any) -> None:
        """An explicitly injected ledger table is used instead of the shared accessor."""
        _seed_commit()
        _seed_event("SCHEDULED")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: unit_auth.assert_no_active_unit_campaign_signups(
                UC_ID, "p1", ledger_table=tables.unit_campaign_ledger
            ),
        )
        assert "active Show & Sell shift signups" in error.message

    def test_injected_ledger_table_clean(self, dynamodb_table: Any) -> None:
        """The injected-table path returns None when nothing blocks."""
        unit_auth.assert_no_active_unit_campaign_signups(UC_ID, "p1", ledger_table=tables.unit_campaign_ledger)

    def test_raw_unit_campaign_id_gets_the_uc_prefix(self, dynamodb_table: Any) -> None:
        """An id without the UC# prefix resolves to the same ledger partition."""
        _seed_commit()
        _seed_event("SCHEDULED")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: unit_auth.assert_no_active_unit_campaign_signups(f"{UNIT}#row-1", "p1"),
        )
        assert "active Show & Sell shift signups" in error.message

    def test_blank_profile_refused(self, dynamodb_table: Any) -> None:
        """A blank profile id is INVALID_INPUT before any ledger read."""
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: unit_auth.assert_no_active_unit_campaign_signups(UC_ID, ""),
        )
        assert error.message == "Profile id must not be blank"

    def test_blank_unit_id_refused(self) -> None:
        """require_unit_admin refuses a blank unit id before any table read."""
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: unit_auth.require_unit_admin("", SUB))
        assert error.message == "Unit id must not be blank"

    def test_blank_account_refused(self) -> None:
        """The sole-admin check refuses a blank account id before any table read."""
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: unit_auth.assert_not_sole_unit_admin(""))
        assert error.message == "Account id must not be blank"

    def test_stale_gsi_grant_treated_as_gone(self, dynamodb_table: Any) -> None:
        """A GSI row whose base GRANT no longer exists is not a surviving grant."""
        tables.units.put_item(Item={"pk": "STALE", "sk": f"GRANT#{DB_CALLER}", "accountId": DB_CALLER, "unitId": UNIT})
        assert unit_auth.assert_not_sole_unit_admin(SUB) == []


class TestCampaignFieldHandlers:
    """The dispatch map the router merges: exactly the five campaign fields."""

    def test_map_contents(self) -> None:
        assert set(ops.CAMPAIGN_FIELD_HANDLERS) == {
            "createUnitCampaign",
            "updateUnitCampaign",
            "unitCampaignJoinInfo",
            "joinUnitCampaign",
            "removeUnitCampaignMembership",
        }
        assert ops.CAMPAIGN_FIELD_HANDLERS["createUnitCampaign"] is ops.create_unit_campaign
        assert ops.CAMPAIGN_FIELD_HANDLERS["joinUnitCampaign"] is ops.join_unit_campaign
