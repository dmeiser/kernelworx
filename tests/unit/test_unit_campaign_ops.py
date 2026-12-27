"""Unit tests for the unit-campaign Lambda handlers (Show & Sell slice 2).

Direct op-function calls (the #329 decorator lives on the router), riding moto
DynamoDB through the conftest ``dynamodb_table`` fixture. The cancellation
mapping hooks are exercised both naturally (moto's real per-reason list) and
with synthetic TransactionCanceledException errors.
"""

from typing import Any, Dict, List, Optional

import pytest
from botocore.exceptions import ClientError

from src.domain import units as rules
from src.handlers import unit_campaign_ops as ops
from src.storage import uow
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
