"""Unit tests for the unit-authorization helpers (``src.utils.unit_auth``).

These tests ride moto's in-memory DynamoDB: the units table is created from
the canonical test schema, rows are seeded through the resource API, and the
grant-revocation transactions commit through an injected plain boto3 client.
(moto's resource-wrapped client double-wraps TransactWriteItems payloads, so
commits must ride a standalone ``boto3.client`` -- the same injection pattern
``tests/unit/test_uow.py`` uses.)
"""

from types import SimpleNamespace
from typing import Any, Generator
from unittest.mock import patch

import boto3
import pytest
from moto import mock_aws

from src.utils import unit_auth
from src.utils.errors import AppError, ErrorCode
from tests.unit.table_schemas import create_units_table_schema

UNIT = "u1"
ACCOUNT = "ACCOUNT#acct-1"
RAW_ACCOUNT = "acct-1"
DB_PROFILE = "PROFILE#p1"
SOLE_ADMIN_MESSAGE = "Cannot delete account while you are the sole Unit Admin of a Unit. Add another Unit Admin first."


def _expect_app_error(error_code: str, call: Any) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``error_code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == error_code
    return raised.value


@pytest.fixture
def units_stack(aws_credentials: None) -> Generator[SimpleNamespace, None, None]:
    """The mocked units table plus a plain client for transaction commits."""
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="us-east-1")
        table = resource.create_table(**create_units_table_schema())
        yield SimpleNamespace(
            table=table,
            client=boto3.client("dynamodb", region_name="us-east-1"),
        )


def _seed_grant(stack: SimpleNamespace, unit_id: str, account_id: str = ACCOUNT) -> None:
    """Seed one account's GRANT row for one unit (GSI keys included)."""
    stack.table.put_item(
        Item={
            "pk": f"UNIT#{unit_id}",
            "sk": f"GRANT#{account_id}",
            "accountId": account_id,
            "unitId": unit_id,
        }
    )


def _seed_metadata(stack: SimpleNamespace, unit_id: str, admin_count: int = 2, version: int = 1) -> None:
    """Seed one unit's METADATA row with its admin counter and version."""
    stack.table.put_item(
        Item={
            "pk": f"UNIT#{unit_id}",
            "sk": "METADATA",
            "adminCount": admin_count,
            "version": version,
        }
    )


def _get(stack: SimpleNamespace, unit_id: str, sort_key: str) -> dict[str, Any] | None:
    """Read one base-table row; None when it is gone."""
    response = stack.table.get_item(Key={"pk": f"UNIT#{unit_id}", "sk": sort_key})
    item: dict[str, Any] | None = response.get("Item")
    return item


class TestRequireUnitAdmin:
    def test_happy_path_returns_metadata(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT, admin_count=3, version=7)
        result = unit_auth.require_unit_admin(UNIT, ACCOUNT, units_table=units_stack.table)
        assert result["adminCount"] == 3
        assert result["version"] == 7

    def test_raw_caller_id_is_normalized(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT)
        result = unit_auth.require_unit_admin(UNIT, RAW_ACCOUNT, units_table=units_stack.table)
        assert result["sk"] == "METADATA"

    def test_prefixed_caller_id_is_normalized(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT)
        result = unit_auth.require_unit_admin(UNIT, ACCOUNT, units_table=units_stack.table)
        assert result["sk"] == "METADATA"

    def test_missing_grant_is_not_found(self, units_stack: SimpleNamespace) -> None:
        _seed_metadata(units_stack, UNIT)
        raised = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: unit_auth.require_unit_admin(UNIT, ACCOUNT, units_table=units_stack.table)
        )
        assert raised.message == "Unit not found"

    def test_missing_metadata_is_not_found(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        raised = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: unit_auth.require_unit_admin(UNIT, ACCOUNT, units_table=units_stack.table)
        )
        assert raised.message == "Unit not found"

    def test_blank_unit_id_is_rejected(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT)
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: unit_auth.require_unit_admin("", ACCOUNT, units_table=units_stack.table)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: unit_auth.require_unit_admin("   ", ACCOUNT, units_table=units_stack.table),
        )

    def test_blank_caller_is_rejected(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT)
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: unit_auth.require_unit_admin(UNIT, "", units_table=units_stack.table)
        )

    def test_unit_id_is_stripped(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT)
        result = unit_auth.require_unit_admin(f" {UNIT} ", ACCOUNT, units_table=units_stack.table)
        assert result["sk"] == "METADATA"

    def test_default_table_path(self, units_stack: SimpleNamespace) -> None:
        # No units_table injected: the shared accessor's units table resolves
        # to the same mocked table (UNITS_TABLE_NAME matches the schema).
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT, admin_count=4)
        result = unit_auth.require_unit_admin(UNIT, ACCOUNT)
        assert result["adminCount"] == 4


class TestPreflightAndRevokeUnitGrants:
    def test_no_index_rows_is_a_noop(self, units_stack: SimpleNamespace) -> None:
        # Another account's grant exists; this account has none.
        _seed_grant(units_stack, UNIT, account_id="ACCOUNT#other")
        revoked = unit_auth.preflight_and_revoke_unit_grants(
            RAW_ACCOUNT, units_table=units_stack.table, client=units_stack.client
        )
        assert revoked == 0
        assert _get(units_stack, UNIT, "GRANT#ACCOUNT#other") is not None

    def test_sole_admin_blocks_the_whole_sweep(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT, admin_count=1, version=4)
        raised = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: unit_auth.preflight_and_revoke_unit_grants(
                ACCOUNT, units_table=units_stack.table, client=units_stack.client
            ),
        )
        assert raised.message == SOLE_ADMIN_MESSAGE
        # Nothing mutated: the grant and the metadata are untouched.
        assert _get(units_stack, UNIT, f"GRANT#{ACCOUNT}") is not None
        meta = _get(units_stack, UNIT, "METADATA")
        assert meta is not None
        assert int(meta["adminCount"]) == 1
        assert int(meta["version"]) == 4

    def test_admin_count_zero_blocks(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT, admin_count=0)
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: unit_auth.preflight_and_revoke_unit_grants(
                ACCOUNT, units_table=units_stack.table, client=units_stack.client
            ),
        )

    def test_orphaned_grant_without_metadata_blocks(self, units_stack: SimpleNamespace) -> None:
        # A grant whose METADATA row is gone reads as zero admins: the
        # deletion must refuse, never pass an unverifiable grant.
        _seed_grant(units_stack, UNIT)
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: unit_auth.preflight_and_revoke_unit_grants(
                ACCOUNT, units_table=units_stack.table, client=units_stack.client
            ),
        )

    def test_happy_path_revokes_every_grant(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, "u1")
        _seed_metadata(units_stack, "u1", admin_count=2, version=1)
        _seed_grant(units_stack, "u2")
        _seed_metadata(units_stack, "u2", admin_count=2, version=1)
        revoked = unit_auth.preflight_and_revoke_unit_grants(
            ACCOUNT, units_table=units_stack.table, client=units_stack.client
        )
        assert revoked == 2
        for unit_id in ("u1", "u2"):
            assert _get(units_stack, unit_id, f"GRANT#{ACCOUNT}") is None
            meta = _get(units_stack, unit_id, "METADATA")
            assert meta is not None
            assert int(meta["adminCount"]) == 1
            assert int(meta["version"]) == 2

    def test_fifty_one_units_split_into_two_transactions(self, units_stack: SimpleNamespace) -> None:
        # 51 units = 102 operations: TransactWriteItems caps a batch at 100,
        # so the sweep must split into a 50-unit chunk and a 1-unit chunk.
        for i in range(51):
            unit_id = f"unit-{i}"
            _seed_grant(units_stack, unit_id)
            _seed_metadata(units_stack, unit_id, admin_count=2, version=1)
        revoked = unit_auth.preflight_and_revoke_unit_grants(
            ACCOUNT, units_table=units_stack.table, client=units_stack.client
        )
        assert revoked == 51
        for i in range(51):
            unit_id = f"unit-{i}"
            assert _get(units_stack, unit_id, f"GRANT#{ACCOUNT}") is None
            meta = _get(units_stack, unit_id, "METADATA")
            assert meta is not None
            assert int(meta["adminCount"]) == 1
            assert int(meta["version"]) == 2

    def test_non_grant_index_rows_are_skipped(self, units_stack: SimpleNamespace) -> None:
        # The GSI also indexes this account's METADATA row; only rows whose
        # sk starts with GRANT# are grants.
        stack = units_stack
        stack.table.put_item(
            Item={
                "pk": "UNIT#u2",
                "sk": "METADATA",
                "accountId": ACCOUNT,
                "unitId": "u2",
                "adminCount": 5,
                "version": 9,
            }
        )
        _seed_grant(stack, "u1")
        _seed_metadata(stack, "u1", admin_count=2, version=1)
        revoked = unit_auth.preflight_and_revoke_unit_grants(ACCOUNT, units_table=stack.table, client=stack.client)
        assert revoked == 1
        assert _get(stack, "u1", f"GRANT#{ACCOUNT}") is None
        # u2's row is untouched -- it was never a grant.
        meta = _get(stack, "u2", "METADATA")
        assert meta is not None
        assert int(meta["adminCount"]) == 5
        assert int(meta["version"]) == 9

    def test_raw_account_id_is_normalized(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT, admin_count=2, version=1)
        revoked = unit_auth.preflight_and_revoke_unit_grants(
            RAW_ACCOUNT, units_table=units_stack.table, client=units_stack.client
        )
        assert revoked == 1

    def test_blank_account_is_rejected(self, units_stack: SimpleNamespace) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: unit_auth.preflight_and_revoke_unit_grants(
                "", units_table=units_stack.table, client=units_stack.client
            ),
        )

    def test_default_table_path(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT, admin_count=2, version=1)
        revoked = unit_auth.preflight_and_revoke_unit_grants(ACCOUNT, client=units_stack.client)
        assert revoked == 1
        assert _get(units_stack, UNIT, f"GRANT#{ACCOUNT}") is None

    def test_stale_gsi_grant_is_a_noop(self, units_stack: SimpleNamespace) -> None:
        # The GSI still projects a grant that was already revoked; the strong
        # base-table re-read proves it gone, so the sweep revokes nothing.
        with patch(
            "src.utils.unit_auth.query_all_items",
            return_value=[{"accountId": ACCOUNT, "unitId": "u-gone", "sk": f"GRANT#{ACCOUNT}"}],
        ):
            revoked = unit_auth.preflight_and_revoke_unit_grants(
                ACCOUNT, units_table=units_stack.table, client=units_stack.client
            )
        assert revoked == 0


class TestAssertNotSoleUnitAdmin:
    def test_no_grants_returns_empty(self, units_stack: SimpleNamespace) -> None:
        # Another account's grant exists; this account has none: a no-op.
        _seed_grant(units_stack, UNIT, account_id="ACCOUNT#other")
        assert unit_auth.assert_not_sole_unit_admin(ACCOUNT, units_table=units_stack.table) == []

    def test_co_admins_return_verified_unit_ids(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, "u1")
        _seed_metadata(units_stack, "u1", admin_count=2, version=1)
        _seed_grant(units_stack, "u2")
        _seed_metadata(units_stack, "u2", admin_count=3, version=1)
        assert unit_auth.assert_not_sole_unit_admin(ACCOUNT, units_table=units_stack.table) == ["u1", "u2"]

    def test_sole_admin_is_conflict(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT, admin_count=1, version=4)
        raised = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: unit_auth.assert_not_sole_unit_admin(ACCOUNT, units_table=units_stack.table),
        )
        assert raised.message == SOLE_ADMIN_MESSAGE

    def test_orphaned_grant_is_conflict(self, units_stack: SimpleNamespace) -> None:
        # A grant whose METADATA row is gone reads as zero admins: an
        # unverifiable grant must block, never pass the preflight.
        _seed_grant(units_stack, UNIT)
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: unit_auth.assert_not_sole_unit_admin(ACCOUNT, units_table=units_stack.table),
        )

    def test_stale_gsi_grant_is_treated_as_revoked(self, units_stack: SimpleNamespace) -> None:
        # The GSI still projects a revoked grant; the strong base-table read
        # proves it gone, so the preflight sees no grants at all.
        with patch(
            "src.utils.unit_auth.query_all_items",
            return_value=[{"accountId": ACCOUNT, "unitId": "u-gone", "sk": f"GRANT#{ACCOUNT}"}],
        ):
            assert unit_auth.assert_not_sole_unit_admin(ACCOUNT, units_table=units_stack.table) == []

    def test_mixed_stale_and_live_keeps_only_live(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, "u-live")
        _seed_metadata(units_stack, "u-live", admin_count=2, version=1)
        with patch(
            "src.utils.unit_auth.query_all_items",
            return_value=[
                {"accountId": ACCOUNT, "unitId": "u-live", "sk": f"GRANT#{ACCOUNT}"},
                {"accountId": ACCOUNT, "unitId": "u-gone", "sk": f"GRANT#{ACCOUNT}"},
            ],
        ):
            assert unit_auth.assert_not_sole_unit_admin(ACCOUNT, units_table=units_stack.table) == ["u-live"]

    def test_blank_account_is_rejected(self, units_stack: SimpleNamespace) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: unit_auth.assert_not_sole_unit_admin("", units_table=units_stack.table),
        )

    def test_default_table_path(self, units_stack: SimpleNamespace) -> None:
        _seed_grant(units_stack, UNIT)
        _seed_metadata(units_stack, UNIT, admin_count=2, version=1)
        assert unit_auth.assert_not_sole_unit_admin(ACCOUNT) == [UNIT]


def _seed_campaign(
    stack: SimpleNamespace,
    campaign_id: str = "camp-1",
    status: str = "ACTIVE",
    profile_id: str = DB_PROFILE,
    *,
    with_status: bool = True,
) -> None:
    """Seed one unit-campaign ledger row on the profileId GSI."""
    item: dict[str, Any] = {
        "pk": f"UNIT#{profile_id}#{campaign_id}",
        "sk": f"CAMPAIGN#{campaign_id}",
        "profileId": profile_id,
        "unitCampaignId": campaign_id,
    }
    if with_status:
        item["status"] = status
    stack.table.put_item(Item=item)


class TestHasActiveUnitCampaignMembership:
    def test_no_rows_is_false(self, units_stack: SimpleNamespace) -> None:
        assert unit_auth.has_active_unit_campaign_membership(DB_PROFILE, units_table=units_stack.table) is False

    def test_active_campaign_is_true(self, units_stack: SimpleNamespace) -> None:
        _seed_campaign(units_stack, status="ACTIVE")
        assert unit_auth.has_active_unit_campaign_membership(DB_PROFILE, units_table=units_stack.table) is True

    def test_inactive_campaign_is_false(self, units_stack: SimpleNamespace) -> None:
        _seed_campaign(units_stack, status="INACTIVE")
        assert unit_auth.has_active_unit_campaign_membership(DB_PROFILE, units_table=units_stack.table) is False

    def test_completed_campaign_is_false(self, units_stack: SimpleNamespace) -> None:
        _seed_campaign(units_stack, status="COMPLETED")
        assert unit_auth.has_active_unit_campaign_membership(DB_PROFILE, units_table=units_stack.table) is False

    def test_missing_status_is_false(self, units_stack: SimpleNamespace) -> None:
        _seed_campaign(units_stack, with_status=False)
        assert unit_auth.has_active_unit_campaign_membership(DB_PROFILE, units_table=units_stack.table) is False

    def test_mixed_statuses_are_true(self, units_stack: SimpleNamespace) -> None:
        _seed_campaign(units_stack, campaign_id="camp-1", status="INACTIVE")
        _seed_campaign(units_stack, campaign_id="camp-2", status="ACTIVE")
        assert unit_auth.has_active_unit_campaign_membership(DB_PROFILE, units_table=units_stack.table) is True

    def test_raw_profile_id_is_normalized(self, units_stack: SimpleNamespace) -> None:
        _seed_campaign(units_stack, status="ACTIVE")
        assert unit_auth.has_active_unit_campaign_membership("p1", units_table=units_stack.table) is True

    def test_prefixed_profile_id_is_normalized(self, units_stack: SimpleNamespace) -> None:
        _seed_campaign(units_stack, status="ACTIVE")
        assert unit_auth.has_active_unit_campaign_membership(DB_PROFILE, units_table=units_stack.table) is True

    def test_blank_profile_is_rejected(self, units_stack: SimpleNamespace) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: unit_auth.has_active_unit_campaign_membership("", units_table=units_stack.table),
        )

    def test_default_table_path(self, units_stack: SimpleNamespace) -> None:
        _seed_campaign(units_stack, status="ACTIVE")
        assert unit_auth.has_active_unit_campaign_membership(DB_PROFILE) is True
