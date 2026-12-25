"""§9.2.2 test-only Unit cascade: absence, final-grant CONFLICT, survival, scope.

The four test families the work order names — target-absence, product-final-grant-
CONFLICT, non-target-survival, and scope-mismatch — plus the two safety refusals
the contract carries: an oversized cascade is refused rather than split, and a
failed transaction leaves the Unit intact with its grants. The last test proves
the cascade's action fits the §9.2.1 scenario-cleanup step contract, so a lane
can register it as one cleanup step. Everything runs against the fake DynamoDB
the unit suite already stands up; no AWS credentials are needed.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from src.handlers.unit_operations import REVOKE_GRANT_FIELD, handle_unit_operation
from src.utils import unit_auth
from src.utils.errors import ErrorCode
from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils.show_sell_cleanup import ScenarioCleanup
from tests.e2e.utils.show_sell_lane_ids import build_data_id
from tests.e2e.utils.show_sell_unit_cascade import (
    STATUS_ABSENT,
    STATUS_DELETED,
    UnitCascadeError,
    cascade_action,
    cascade_fixture_unit,
)
from tests.unit.show_sell_fixtures import (
    account_id,
    assert_is_error,
    grant_item,
    unit_item,
    unit_operation_event,
)

AVERY = account_id("Avery")
BLAKE = account_id("Blake")
RILEY = account_id("Riley")
TAYLOR = account_id("Taylor")
DEVON = account_id("Devon")
FOREIGN = "99999999-9999-4999-8999-999999999999"
FIXTURE_SUBS = (AVERY, BLAKE, RILEY, TAYLOR, DEVON)

UNIT_A = "unit-cascade-922-aurora"
UNIT_B = "unit-cascade-922-denver"
UNIT_X = "unit-cascade-922-final"
UNIT_Y = "unit-cascade-922-final2"
# The token shape a lane's typed token must carry: a uuid, like the sweep's.
UNIT_UUID = "77777777-7777-4777-8777-777777777777"

FINAL_ADMIN_MESSAGE = "This is the last Unit Admin; grant another Unit Admin before revoking one."


def _rows(units_table: Any) -> list[dict[str, Any]]:
    return list(units_table.scan()["Items"])


def _keys(units_table: Any, unit_id: str) -> set[tuple[str, str]]:
    return {(str(row["pk"]), str(row["sk"])) for row in _rows(units_table) if row["pk"] == f"UNIT#{unit_id}"}


def _seed(units_table: Any, unit_id: str, *, creator: str, admins: tuple[str, ...], city: str = "Aurora") -> None:
    units_table.put_item(Item=unit_item(unit_id, "Pack", 3149, city, "CO", created_by=creator, admin_count=len(admins)))
    for admin in admins:
        units_table.put_item(Item=grant_item(unit_id, admin, created_by=creator))


def _revoke(
    units_table: Any, caller: str, unit_id: str, target: str, expected_version: int, key: str = "revoke-1"
) -> Any:
    payload = {
        "unitId": unit_id,
        "accountId": target,
        "version": {"expectedVersion": expected_version},
        "idempotency": {"idempotencyKey": key},
    }
    return handle_unit_operation(unit_operation_event(REVOKE_GRANT_FIELD, caller, input=payload), None)


def test_cascade_deletes_the_unit_and_all_its_grants_together(units_table: Any) -> None:
    _seed(units_table, UNIT_A, creator=AVERY, admins=(AVERY, BLAKE, RILEY))
    _seed(units_table, UNIT_B, creator=DEVON, admins=(DEVON,))

    outcome = cascade_fixture_unit(UNIT_A, fixture_subs=FIXTURE_SUBS)

    assert outcome.status == STATUS_DELETED
    assert outcome.deleted == ("METADATA", f"GRANT#{AVERY}", f"GRANT#{BLAKE}", f"GRANT#{RILEY}")
    assert f"deleted Unit {UNIT_A} metadata and 3 grant row(s) together" in outcome.note
    assert _keys(units_table, UNIT_A) == set()
    assert _keys(units_table, UNIT_B) == {(f"UNIT#{UNIT_B}", "METADATA"), (f"UNIT#{UNIT_B}", f"GRANT#{DEVON}")}


def test_target_absence_is_observed_and_idempotent(units_table: Any) -> None:
    _seed(units_table, UNIT_A, creator=AVERY, admins=(AVERY,))

    first = cascade_fixture_unit(UNIT_A, fixture_subs=FIXTURE_SUBS)
    assert first.status == STATUS_DELETED

    again = cascade_fixture_unit(UNIT_A, fixture_subs=FIXTURE_SUBS)
    assert again.status == STATUS_ABSENT
    assert again.deleted == ()
    assert "already absent" in again.note
    assert _keys(units_table, UNIT_A) == set()

    never = cascade_fixture_unit("unit-never-cascade-922", fixture_subs=FIXTURE_SUBS)
    assert never.status == STATUS_ABSENT
    assert never.deleted == ()


def test_product_final_grant_conflict_still_fires(units_table: Any) -> None:
    # The product's own protection, before any cascade: revoking a Unit's last grant conflicts.
    _seed(units_table, UNIT_X, creator=AVERY, admins=(AVERY,))
    denied = _revoke(units_table, AVERY, UNIT_X, AVERY, 1)
    error = assert_is_error(denied, ErrorCode.CONFLICT)
    assert error["message"] == FINAL_ADMIN_MESSAGE
    assert (f"UNIT#{UNIT_X}", f"GRANT#{AVERY}") in _keys(units_table, UNIT_X)

    # The cascade removes the Unit and its final grant together — safe because the
    # Unit itself is going away, not because the protection was widened.
    outcome = cascade_fixture_unit(UNIT_X, fixture_subs=FIXTURE_SUBS)
    assert outcome.status == STATUS_DELETED
    assert outcome.deleted == ("METADATA", f"GRANT#{AVERY}")
    assert _keys(units_table, UNIT_X) == set()

    # The guard is the product's and survives the cascade untouched: another
    # Unit's last grant still conflicts.
    _seed(units_table, UNIT_Y, creator=RILEY, admins=(RILEY,))
    denied_again = _revoke(units_table, RILEY, UNIT_Y, RILEY, 1, key="revoke-2")
    error_again = assert_is_error(denied_again, ErrorCode.CONFLICT)
    assert error_again["message"] == FINAL_ADMIN_MESSAGE
    assert (f"UNIT#{UNIT_Y}", f"GRANT#{RILEY}") in _keys(units_table, UNIT_Y)


def test_non_target_survives(units_table: Any) -> None:
    _seed(units_table, UNIT_A, creator=AVERY, admins=(AVERY, BLAKE))
    _seed(units_table, UNIT_B, creator=RILEY, admins=(RILEY, TAYLOR))

    cascade_fixture_unit(UNIT_A, fixture_subs=FIXTURE_SUBS)

    assert _keys(units_table, UNIT_A) == set()
    assert _keys(units_table, UNIT_B) == {
        (f"UNIT#{UNIT_B}", "METADATA"),
        (f"UNIT#{UNIT_B}", f"GRANT#{RILEY}"),
        (f"UNIT#{UNIT_B}", f"GRANT#{TAYLOR}"),
    }


def test_scope_mismatch_rows_survive_and_foreign_units_are_refused(units_table: Any) -> None:
    _seed(units_table, UNIT_A, creator=AVERY, admins=(AVERY,))
    _seed(units_table, UNIT_B, creator=BLAKE, admins=(BLAKE,))
    # Rows under the target's pk that the cascade's scope does not name.
    units_table.put_item(
        Item={"pk": f"UNIT#{UNIT_A}", "sk": "PAYMENT#cash", "unitId": UNIT_A, "createdByAccountId": AVERY}
    )
    units_table.put_item(Item={"pk": f"UNIT#{UNIT_A}", "sk": "INVITE-SLOT#0", "unitId": UNIT_A})
    # An invite keyed under its own pk but naming the target Unit.
    units_table.put_item(
        Item={
            "pk": "INVITE#ABCD1234EFGH5678",
            "sk": f"UNIT#{UNIT_A}",
            "unitId": UNIT_A,
            "createdByAccountId": AVERY,
        }
    )
    # A grant keyed under another Unit's pk.
    units_table.put_item(Item=grant_item(UNIT_B, AVERY, created_by=BLAKE))

    outcome = cascade_fixture_unit(UNIT_A, fixture_subs=FIXTURE_SUBS)
    assert outcome.status == STATUS_DELETED
    assert _keys(units_table, UNIT_A) == {(f"UNIT#{UNIT_A}", "PAYMENT#cash"), (f"UNIT#{UNIT_A}", "INVITE-SLOT#0")}
    assert (f"UNIT#{UNIT_B}", f"GRANT#{AVERY}") in _keys(units_table, UNIT_B)
    assert ("INVITE#ABCD1234EFGH5678", f"UNIT#{UNIT_A}") in {
        (str(row["pk"]), str(row["sk"])) for row in _rows(units_table)
    }

    # A Unit the run cannot attribute to a fixture identity is refused, nothing deleted.
    _seed(units_table, UNIT_X, creator=FOREIGN, admins=(AVERY,))
    before = _keys(units_table, UNIT_X)
    with pytest.raises(stage2.CleanupBlocked, match="fixture identity"):
        cascade_fixture_unit(UNIT_X, fixture_subs=FIXTURE_SUBS)
    assert _keys(units_table, UNIT_X) == before


def test_an_oversized_cascade_is_refused_not_split(units_table: Any) -> None:
    extra = tuple(f"{index:08d}-0000-4000-8000-{'0' * 12}" for index in range(1, 92))
    _seed(units_table, UNIT_B, creator=AVERY, admins=(AVERY, *extra))
    # metadata + 91 grants = 92 items, over the 90-action write budget.
    before = _keys(units_table, UNIT_B)
    with pytest.raises(stage2.CleanupBlocked, match="write budget"):
        cascade_fixture_unit(UNIT_B, fixture_subs=FIXTURE_SUBS)
    assert _keys(units_table, UNIT_B) == before


def test_a_failed_transaction_leaves_the_unit_intact(units_table: Any) -> None:
    _seed(units_table, UNIT_A, creator=AVERY, admins=(AVERY, BLAKE))
    before = _keys(units_table, UNIT_A)

    denied_client = MagicMock()
    # transact_write_items reports a failed condition as a top-level
    # TransactionCanceledException with per-item CancellationReasons — the
    # shape real DynamoDB returns, not the single-item
    # ConditionalCheckFailedException.
    denied_client.transact_write_items.side_effect = ClientError(
        {
            "Error": {
                "Code": "TransactionCanceledException",
                "Message": "Transaction cancelled, please refer cancellation reasons for specific reasons",
            },
            "CancellationReasons": [{"Code": "ConditionalCheckFailed", "ItemIndex": 0}],
        },
        "TransactWriteItems",
    )
    with patch("tests.e2e.utils.show_sell_unit_cascade.get_dynamodb_client", return_value=denied_client):
        with pytest.raises(UnitCascadeError, match="retry the cascade"):
            cascade_fixture_unit(UNIT_A, fixture_subs=FIXTURE_SUBS)
    assert _keys(units_table, UNIT_A) == before

    # Canceled without a condition failure (contention on another item, an
    # internal fault): still nothing was deleted, and the message says so.
    canceled_client = MagicMock()
    canceled_client.transact_write_items.side_effect = ClientError(
        {
            "Error": {"Code": "TransactionCanceledException", "Message": "Transaction cancelled"},
            "CancellationReasons": [{"Code": "InternalError", "ItemIndex": 0}],
        },
        "TransactWriteItems",
    )
    with patch("tests.e2e.utils.show_sell_unit_cascade.get_dynamodb_client", return_value=canceled_client):
        with pytest.raises(UnitCascadeError, match="canceled without a condition failure"):
            cascade_fixture_unit(UNIT_A, fixture_subs=FIXTURE_SUBS)
    assert _keys(units_table, UNIT_A) == before

    weather_client = MagicMock()
    # An OSError stands in for a runner/weather failure: any non-conditional
    # error is wrapped the same way.
    weather_client.transact_write_items.side_effect = OSError("connection reset")
    with patch("tests.e2e.utils.show_sell_unit_cascade.get_dynamodb_client", return_value=weather_client):
        with pytest.raises(UnitCascadeError, match="failed"):
            cascade_fixture_unit(UNIT_A, fixture_subs=FIXTURE_SUBS)
    assert _keys(units_table, UNIT_A) == before


def test_a_concurrent_grant_aborts_the_cascade_instead_of_orphaning_it(units_table: Any) -> None:
    # A grant committed between the list and the transaction was invisible to
    # an existence-only condition — the cascade would delete the metadata and
    # the listed grants and orphan the new grant row under a deleted Unit.
    # Grant creation bumps the metadata version in the same transaction, and
    # the metadata delete is pinned to the version the cascade read, so the
    # race aborts the whole cascade.
    _seed(units_table, UNIT_A, creator=AVERY, admins=(AVERY,))
    before = _keys(units_table, UNIT_A)
    new_grant_key = (f"UNIT#{UNIT_A}", f"GRANT#{DEVON}")

    real_list = unit_auth.list_unit_grants

    def racing_list(unit_id: str) -> list[dict[str, Any]]:
        grants = real_list(unit_id)
        # An invite redemption commits a new grant and bumps the metadata
        # version in one transaction — after our list, before our cascade.
        units_table.put_item(Item=grant_item(UNIT_A, DEVON, created_by=AVERY))
        units_table.update_item(
            Key={"pk": f"UNIT#{UNIT_A}", "sk": "METADATA"},
            UpdateExpression="SET #version = :two",
            ExpressionAttributeNames={"#version": "version"},
            ExpressionAttributeValues={":two": 2},
        )
        return grants

    with patch("src.utils.unit_auth.list_unit_grants", side_effect=racing_list):
        with pytest.raises(UnitCascadeError, match="retry the cascade"):
            cascade_fixture_unit(UNIT_A, fixture_subs=FIXTURE_SUBS)

    # Nothing was deleted: the metadata, the listed grant, and the racing
    # grant are all still there.
    assert _keys(units_table, UNIT_A) == before | {new_grant_key}


def test_the_cascade_fits_the_scenario_cleanup_step_contract(units_table: Any) -> None:
    _seed(units_table, UNIT_UUID, creator=AVERY, admins=(AVERY,))
    cleanup = ScenarioCleanup(
        data_id=build_data_id("1700000000-a1b2c3", "SS-SM-02", "L01", "deadbeef"),
        lane_id="L01",
        bound_tokens={"unit": [UNIT_UUID]},
    )
    cleanup.register(
        domain="units", token=f"unit={UNIT_UUID}", action=cascade_action(UNIT_UUID, fixture_subs=FIXTURE_SUBS)
    )
    outcome = cleanup.run()
    assert outcome.verdict == stage2.CLEANUP_OBSERVED
    assert _keys(units_table, UNIT_UUID) == set()
