"""Unit tests for the Show & Sell schedule mutations (slot upsert/delete, scout
signup/cancel, work confirmation).

Direct op-function calls riding moto DynamoDB through the conftest
``dynamodb_table`` fixture, with ``uow._default_client`` patched to a plain
``boto3.client("dynamodb")`` so ``TransactUnitOfWork.commit`` lands in the mock,
mirroring the inventory-fulfillment suite. Every write is asserted at three
layers: the returned view, the stored rows, and the idempotency marker.
"""

import re
from typing import Any, Dict, List, Optional, Tuple

import boto3
import pytest

from src.handlers import inventory_ledger_ops as ledger
from src.handlers import show_and_sell_schedule_ops as ops
from src.handlers import show_and_sell_store as store
from src.storage import uow
from src.storage.uow import TransactUnitOfWork
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UNIT = "unit-1"
ADMIN_SUB = "admin-sub-1"
DB_CALLER = f"ACCOUNT#{ADMIN_SUB}"
SCOUT_SUB = "scout-sub-1"
SCOUT_DB = f"ACCOUNT#{SCOUT_SUB}"
READER_SUB = "reader-sub-1"
OUTSIDER_SUB = "outsider-sub-9"
PROFILE_ID = "PROFILE#p1"
PROFILE2_ID = "PROFILE#p2"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
OTHER_CAMPAIGN_ID = "CAMPAIGN#camp-2"
CATALOG_ID = "CATALOG#cat-1"
UC_SK = "UC#row-1"
UC_ID = "UC#unit-1#row-1"
LEDGER_PK = "UC#unit-1#row-1"  # ledger_pk keeps the UC# prefix as-is
EVENT_ID = "ss-event-1"
OTHER_EVENT_ID = "ss-event-2"
SLOT1 = "slot-1"
SLOT2 = "slot-2"
SLOT3 = "slot-3"
GHOST_SLOT = "slot-ghost"
# A far-future window keeps the event SCHEDULED no matter when the suite runs.
SCHEDULED_START = "2099-06-01T09:00:00.000000Z"
SCHEDULED_END = "2099-06-01T18:00:00.000000Z"
SLOT1_START, SLOT1_END = "2099-06-01T09:00:00.000000Z", "2099-06-01T10:30:00.000000Z"
SLOT2_START, SLOT2_END = "2099-06-01T10:30:00.000000Z", "2099-06-01T12:00:00.000000Z"
SLOT3_START, SLOT3_END = "2099-06-01T12:00:00.000000Z", "2099-06-01T13:30:00.000000Z"
MOVED_START, MOVED_END = "2099-06-01T13:00:00.000000Z", "2099-06-01T14:30:00.000000Z"
# SLOT1's end extended while its start stays put: an endAt-only edit keeps the commitment key.
SLOT1_END_EXT = "2099-06-01T11:00:00.000000Z"
# A 120-minute slot window for the confirmed-minutes floor tests: the 60-minute
# shrink target, an equal-width move target (MOVED_START + 2h), and a
# lengthened 180-minute end.
SLOT120_START, SLOT120_END = "2099-06-01T09:00:00.000000Z", "2099-06-01T11:00:00.000000Z"
SHRUNK_END = "2099-06-01T10:00:00.000000Z"
EQUAL_WIDTH_MOVE_END = "2099-06-01T15:00:00.000000Z"
LENGTHENED_END = "2099-06-01T12:00:00.000000Z"
# A past-to-far-future window derives ACTIVE; a fully past window derives ENDED.
ACTIVE_START = "2000-01-01T00:00:00.000000Z"
ACTIVE_END = "2099-12-31T23:59:59.000000Z"
ENDED_START = "2000-01-01T00:00:00.000000Z"
ENDED_END = "2001-01-01T00:00:00.000000Z"
# A slot window sitting inside the ENDED window, for slot writes on past events.
PAST_SLOT_START, PAST_SLOT_END = "2000-06-01T09:00:00.000000Z", "2000-06-01T10:30:00.000000Z"
SEED_TS = "2026-01-15T10:00:00.000000Z"
SELLER_NAME = "Sam Seller"
_CANONICAL_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
_UUID_SHAPE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# The eight participant-safe keys a signup projection may carry and nothing else.
PARTICIPANT_KEYS = {
    "showAndSellId",
    "slotId",
    "unitCampaignId",
    "profileId",
    "campaignId",
    "status",
    "actualMinutes",
    "version",
}

# The thirteen admin-visible keys of one signup view.
SIGNUP_VIEW_KEYS = {
    "showAndSellId",
    "slotId",
    "unitCampaignId",
    "profileId",
    "sellerName",
    "campaignId",
    "status",
    "actualMinutes",
    "confirmedByAccountId",
    "confirmedAt",
    "version",
    "createdAt",
    "updatedAt",
}


@pytest.fixture(autouse=True)
def _moto_default_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Point TransactUnitOfWork's low-level client at moto's in-memory DynamoDB."""
    monkeypatch.setattr(uow, "_default_client", lambda: boto3.client("dynamodb"))


def _expect_app_error(code: str, call: Any) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == code
    return raised.value


def _assert_canonical_ts(ts: Any) -> None:
    """The handlers stamp canonical UTC instants; assert the shape, not the value."""
    assert isinstance(ts, str)
    assert _CANONICAL_TS.match(ts), f"not a canonical UTC instant: {ts!r}"


def _seed_unit_stack(member: bool = True) -> None:
    """Seed METADATA, the admin's GRANT, and the unit-campaign row; optionally the ACTIVE membership."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": "METADATA",
            "unitType": "Pack",
            "unitNumber": 158,
            "displayName": "Pack 158",
            "adminCount": 1,
            "version": 1,
        }
    )
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"GRANT#{DB_CALLER}",
            "accountId": DB_CALLER,
            "unitId": UNIT,
            "role": "ADMIN",
            "version": 1,
        }
    )
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": UC_SK,
            "unitCampaignId": UC_ID,
            "catalogId": CATALOG_ID,
            "isActive": True,
            "version": 1,
        }
    )
    if member:
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                "profileId": PROFILE_ID,
                "campaignId": CAMPAIGN_ID,
                "status": "ACTIVE",
                "version": 1,
            }
        )


def _seed_membership(profile: str = PROFILE_ID, *, status: str = "ACTIVE", campaign: str = CAMPAIGN_ID) -> None:
    """One membership row under the unit partition, in the requested state."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"{UC_SK}#MEMBER#{profile}",
            "profileId": profile,
            "campaignId": campaign,
            "status": status,
            "version": 1,
        }
    )


def _seed_profile(owner: str = SCOUT_DB, profile: str = PROFILE_ID, name: str = SELLER_NAME) -> None:
    """Seed the seller profile row the sellerName GSI lookup resolves."""
    tables.profiles.put_item(Item={"ownerAccountId": owner, "profileId": profile, "sellerName": name})


def _seed_read_share() -> None:
    """A READ-only share for the reader account, valid against the profile's owner."""
    tables.shares.put_item(
        Item={
            "profileId": PROFILE_ID,
            "targetAccountId": f"ACCOUNT#{READER_SUB}",
            "ownerAccountId": SCOUT_DB,
            "permissions": ["READ"],
        }
    )


def _slot(
    slot_id: str,
    start_at: str,
    end_at: str,
    *,
    capacity: int = 3,
    active_count: int = 0,
    version: int = 1,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    """One stored slot row for the event's slots list."""
    slot: Dict[str, Any] = {
        "slotId": slot_id,
        "startAt": start_at,
        "endAt": end_at,
        "capacity": capacity,
        "activeCount": active_count,
        "version": version,
    }
    if label is not None:
        slot["label"] = label
    return slot


def _seed_event(
    *,
    status: str = "SCHEDULED",
    start_at: str = SCHEDULED_START,
    end_at: str = SCHEDULED_END,
    slots: Optional[List[Dict[str, Any]]] = None,
    version: int = 1,
    event_id: str = EVENT_ID,
) -> None:
    """Seed one event row plus its lookup pointer; ``slots=None`` omits the attribute entirely."""
    event: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"EVENT#{event_id}",
        "showAndSellId": event_id,
        "unitId": UNIT,
        "unitCampaignId": UC_ID,
        "locationName": "Community Center",
        "startAt": start_at,
        "endAt": end_at,
        "status": status,
        "splitMethod": "EQUAL",
        "weOweEnabled": False,
        "productIds": [],
        "version": version,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if slots is not None:
        event["slots"] = slots
    tables.unit_campaign_ledger.put_item(Item=event)
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": f"EVENT_LOOKUP#{event_id}",
            "sk": "POINTER",
            "unitId": UNIT,
            "unitCampaignId": UC_ID,
            "createdAt": SEED_TS,
            "updatedAt": SEED_TS,
        }
    )


def _seed_signup(
    profile: str = PROFILE_ID,
    slot_id: str = SLOT1,
    *,
    status: str = "ACTIVE",
    version: int = 1,
    minutes: int = 0,
    event_id: str = EVENT_ID,
) -> None:
    """Seed one ledger signup row in the requested state."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"SIGNUP#{event_id}#{slot_id}#{profile}",
            "status": status,
            "actualMinutes": minutes,
            "version": version,
            "campaignId": CAMPAIGN_ID,
            "profileId": profile,
            "showAndSellId": event_id,
            "slotId": slot_id,
            "unitCampaignId": UC_ID,
            "createdAt": SEED_TS,
            "updatedAt": SEED_TS,
        }
    )


def _seed_commit(
    profile: str = PROFILE_ID,
    start_at: str = SLOT1_START,
    end_at: str = SLOT1_END,
    *,
    event_id: str = EVENT_ID,
    slot_id: str = SLOT1,
    status: str = "ACTIVE",
) -> None:
    """Seed one scout commitment row for the overlap scan."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{profile}",
            "sk": f"COMMIT#{start_at}#{event_id}#{slot_id}",
            "status": status,
            "startAt": start_at,
            "endAt": end_at,
            "showAndSellId": event_id,
            "slotId": slot_id,
        }
    )


def _row(table: Any, key: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Read one base-table row; None when missing."""
    item: Optional[Dict[str, Any]] = table.get_item(Key=key).get("Item")
    return item


def _ledger_row(sort_key: str) -> Optional[Dict[str, Any]]:
    """Read one ledger row under the unit campaign's partition."""
    return _row(tables.unit_campaign_ledger, {"pk": LEDGER_PK, "sk": sort_key})


def _event_row(event_id: str = EVENT_ID) -> Optional[Dict[str, Any]]:
    """Read the stored event row."""
    return _ledger_row(f"EVENT#{event_id}")


def _signup_row(profile: str = PROFILE_ID, slot_id: str = SLOT1, event_id: str = EVENT_ID) -> Optional[Dict[str, Any]]:
    """Read one stored signup row."""
    return _ledger_row(f"SIGNUP#{event_id}#{slot_id}#{profile}")


def _commit_rows(profile: str) -> List[Dict[str, Any]]:
    """Every COMMIT# row of one scout's partition."""
    response = tables.unit_campaign_ledger.query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
        ExpressionAttributeValues={":pk": f"SCOUT_COMMIT#{profile}", ":p": "COMMIT#"},
    )
    rows: List[Dict[str, Any]] = response.get("Items", [])
    return rows


def _guard_row(profile: str) -> Optional[Dict[str, Any]]:
    """Read the scout's GUARD version row."""
    return _row(tables.unit_campaign_ledger, {"pk": f"SCOUT_COMMIT#{profile}", "sk": "GUARD"})


def _marker(operation: str, scope: str, caller: str = DB_CALLER) -> Optional[Dict[str, Any]]:
    """Read one idempotency marker row; None when the write never committed."""
    return _row(tables.unit_campaign_ledger, {"pk": f"IDEM#{caller}#{operation}#{scope}", "sk": "IDEM"})


def _upsert_args(**overrides: Any) -> Dict[str, Any]:
    """A valid slot-create payload: no slotId, event version 1."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "label": "Morning session",
        "startAt": SLOT1_START,
        "endAt": SLOT1_END,
        "capacity": 3,
        "expectedEventVersion": 1,
        "idempotencyKey": "upsert-1",
    }
    args.update(overrides)
    return args


def _edit_args(**overrides: Any) -> Dict[str, Any]:
    """A valid slot-edit payload for SLOT1 at its stored versions."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "slotId": SLOT1,
        "label": "Morning session",
        "startAt": SLOT1_START,
        "endAt": SLOT1_END,
        "capacity": 3,
        "expectedSlotVersion": 1,
        "expectedEventVersion": 1,
        "idempotencyKey": "edit-1",
    }
    args.update(overrides)
    return args


def _delete_args(**overrides: Any) -> Dict[str, Any]:
    """A valid slot-delete payload for SLOT1."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "slotId": SLOT1,
        "expectedVersion": 1,
        "idempotencyKey": "delete-1",
    }
    args.update(overrides)
    return args


def _signup_args(**overrides: Any) -> Dict[str, Any]:
    """A valid signup payload for the scout's first profile into SLOT1."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "profileId": "p1",
        "campaignId": "camp-1",
        "slotId": SLOT1,
        "idempotencyKey": "signup-1",
    }
    args.update(overrides)
    return args


def _cancel_args(**overrides: Any) -> Dict[str, Any]:
    """A valid cancel payload for the scout's first profile out of SLOT1."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "profileId": "p1",
        "slotId": SLOT1,
        "expectedVersion": 1,
        "idempotencyKey": "cancel-1",
    }
    args.update(overrides)
    return args


def _confirm_args(**overrides: Any) -> Dict[str, Any]:
    """A valid work-confirmation payload for one entry."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "work": [{"slotId": SLOT1, "profileId": "p1", "actualMinutes": 45}],
        "expectedVersion": 1,
        "idempotencyKey": "confirm-1",
    }
    args.update(overrides)
    return args


def _record_read_order(monkeypatch: pytest.MonkeyPatch) -> List[str]:
    """Spy ``store._guard_version`` and ``store._commit_rows``; return the order they fired in."""
    order: List[str] = []
    real_guard, real_rows = store._guard_version, store._commit_rows

    def guard(profile_id: str) -> int:
        order.append("guard")
        return real_guard(profile_id)

    def rows(profile_id: str) -> List[Dict[str, Any]]:
        order.append("rows")
        return real_rows(profile_id)

    monkeypatch.setattr(store, "_guard_version", guard)
    monkeypatch.setattr(store, "_commit_rows", rows)
    return order


def _record_commit_ops(monkeypatch: pytest.MonkeyPatch) -> List[Tuple[str, str, Dict[str, Any]]]:
    """Spy ``TransactUnitOfWork.put``/``delete``; return every queued (kind, table, item/key) triple."""
    recorded: List[Tuple[str, str, Dict[str, Any]]] = []
    real_put, real_delete = TransactUnitOfWork.put, TransactUnitOfWork.delete

    def put(self: TransactUnitOfWork, table_name: str, item: Dict[str, Any], **kwargs: Any) -> None:
        recorded.append(("put", table_name, item))
        real_put(self, table_name, item, **kwargs)

    def delete(self: TransactUnitOfWork, table_name: str, key: Dict[str, Any], **kwargs: Any) -> None:
        recorded.append(("delete", table_name, key))
        real_delete(self, table_name, key, **kwargs)

    monkeypatch.setattr(TransactUnitOfWork, "put", put)
    monkeypatch.setattr(TransactUnitOfWork, "delete", delete)
    return recorded


class TestUpsertShowAndSellSlot:
    """upsertShowAndSellSlot: creation, in-place edits, window moves, and the guards."""

    def test_create_new_slot_mints_uuid_version_one(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[])
        result = ops.upsert_show_and_sell_slot(_upsert_args(), ADMIN_SUB)
        # The minted slot is empty, version 1, with a server-minted UUID id.
        new_slot = result["slots"][-1]
        assert _UUID_SHAPE.match(new_slot["slotId"])
        assert new_slot["label"] == "Morning session"
        assert new_slot["startAt"] == SLOT1_START
        assert new_slot["endAt"] == SLOT1_END
        assert new_slot["capacity"] == 3
        assert new_slot["activeCount"] == 0
        assert new_slot["version"] == 1
        assert result["version"] == 2
        assert result["effectiveStatus"] == "SCHEDULED"
        _assert_canonical_ts(result["updatedAt"])
        # The stored event carries the same slot and the bumped version.
        row = _event_row()
        assert row is not None
        assert len(row["slots"]) == 1
        assert row["slots"][0]["slotId"] == new_slot["slotId"]
        assert row["slots"][0]["activeCount"] == 0
        assert row["version"] == 2
        marker = _marker("upsertShowAndSellSlot", "upsert-1")
        assert marker is not None
        assert marker["resultId"] == f"{EVENT_ID}#new"

    def test_edit_without_moving_window_bumps_slot_and_event_versions(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(
            slots=[
                _slot(SLOT1, SLOT1_START, SLOT1_END, label="Morning session"),
                _slot(SLOT2, SLOT2_START, SLOT2_END, label="Afternoon session", capacity=2, version=1),
            ]
        )
        result = ops.upsert_show_and_sell_slot(_edit_args(label="Relabeled morning"), ADMIN_SUB)
        edited, untouched = result["slots"][0], result["slots"][1]
        assert edited["version"] == 2
        assert edited["label"] == "Relabeled morning"
        assert edited["startAt"] == SLOT1_START
        assert edited["endAt"] == SLOT1_END
        assert untouched["slotId"] == SLOT2
        assert untouched["version"] == 1
        assert untouched["label"] == "Afternoon session"
        assert untouched["capacity"] == 2
        assert result["version"] == 2
        # The stored slots moved the same way: the edited row bumped, the other stayed put.
        row = _event_row()
        assert row is not None
        assert row["slots"][0]["version"] == 2
        assert row["slots"][0]["label"] == "Relabeled morning"
        assert row["slots"][1]["version"] == 1
        assert row["version"] == 2

    def test_edit_moving_window_relocates_commitments_and_bumps_guards(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END), _slot(SLOT2, SLOT2_START, SLOT2_END)])
        _seed_signup()  # p1 ACTIVE on SLOT1
        _seed_signup(profile=PROFILE2_ID)  # p2 CANCELLED on the same slot: not revalidated
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": LEDGER_PK,
                "sk": f"SIGNUP#{EVENT_ID}#{SLOT1}#{PROFILE2_ID}",
                "status": "CANCELLED",
                "actualMinutes": 0,
                "version": 1,
                "campaignId": CAMPAIGN_ID,
                "profileId": PROFILE2_ID,
                "showAndSellId": EVENT_ID,
                "slotId": SLOT1,
                "unitCampaignId": UC_ID,
                "createdAt": SEED_TS,
                "updatedAt": SEED_TS,
            }
        )
        _seed_commit()
        result = ops.upsert_show_and_sell_slot(
            _edit_args(startAt=MOVED_START, endAt=MOVED_END, idempotencyKey="edit-move"), ADMIN_SUB
        )
        assert result["slots"][0]["startAt"] == MOVED_START
        assert result["slots"][0]["endAt"] == MOVED_END
        assert result["slots"][0]["version"] == 2
        assert result["slots"][1]["slotId"] == SLOT2
        assert result["version"] == 2
        # The signup row itself is untouched; only its commitment moved.
        signup = _signup_row()
        assert signup is not None
        assert signup["status"] == "ACTIVE"
        assert signup["version"] == 1
        assert signup["slotId"] == SLOT1  # the signup's slot binding is unchanged
        # The old commitment is gone; one sits at the new start.
        commits = _commit_rows(PROFILE_ID)
        assert len(commits) == 1
        assert commits[0]["startAt"] == MOVED_START
        assert commits[0]["endAt"] == MOVED_END
        assert commits[0]["slotId"] == SLOT1
        assert commits[0]["showAndSellId"] == EVENT_ID
        # The scout's GUARD bumped to linearize the move.
        guard = _guard_row(PROFILE_ID)
        assert guard is not None
        assert guard["version"] == 1
        # The untouched CANCELLED signup stayed put.
        other = _signup_row(profile=PROFILE2_ID)
        assert other is not None
        assert other["status"] == "CANCELLED"

    def test_edit_moving_window_overlapping_another_commitment_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_signup()
        # The scout holds an ACTIVE commitment on a DIFFERENT event that overlaps the new window.
        _seed_commit(
            event_id=OTHER_EVENT_ID,
            slot_id="slot-b",
            start_at="2099-06-01T13:30:00.000000Z",
            end_at="2099-06-01T15:00:00.000000Z",
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.upsert_show_and_sell_slot(_edit_args(startAt=MOVED_START, endAt=MOVED_END), ADMIN_SUB),
        )
        assert f"Scout {PROFILE_ID} already has a commitment overlapping this window" == error.message
        # Nothing moved: the slot keeps its old window and the event version.
        row = _event_row()
        assert row is not None
        assert row["slots"][0]["startAt"] == SLOT1_START
        assert row["version"] == 1
        assert len(_commit_rows(PROFILE_ID)) == 1

    def test_moving_a_window_reads_guard_versions_before_the_commit_scan(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The moved window's guard versions are read BEFORE the commitment conflict scans."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_signup()
        order = _record_read_order(monkeypatch)
        ops.upsert_show_and_sell_slot(
            _edit_args(startAt=MOVED_START, endAt=MOVED_END, idempotencyKey="edit-move-order"), ADMIN_SUB
        )
        assert order == ["guard", "rows"]

    def test_editing_only_end_at_rewrites_the_commitment_under_the_same_key(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Same startAt, longer endAt: Put + guard bump only -- no Delete of the same (pk, sk) key."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_signup()
        _seed_commit()
        recorded = _record_commit_ops(monkeypatch)
        result = ops.upsert_show_and_sell_slot(
            _edit_args(endAt=SLOT1_END_EXT, idempotencyKey="edit-end-only"), ADMIN_SUB
        )
        assert result["slots"][0]["startAt"] == SLOT1_START
        assert result["slots"][0]["endAt"] == SLOT1_END_EXT
        assert not any(kind == "delete" for kind, _, _ in recorded)
        commit_puts = [item for kind, _, item in recorded if kind == "put" and str(item["sk"]).startswith("COMMIT#")]
        assert len(commit_puts) == 1
        assert commit_puts[0]["pk"] == f"SCOUT_COMMIT#{PROFILE_ID}"
        assert commit_puts[0]["sk"] == f"COMMIT#{SLOT1_START}#{EVENT_ID}#{SLOT1}"
        assert commit_puts[0]["endAt"] == SLOT1_END_EXT
        # The stored commitment rewrote its window under the same key, and the GUARD bumped.
        commits = _commit_rows(PROFILE_ID)
        assert len(commits) == 1
        assert commits[0]["endAt"] == SLOT1_END_EXT
        assert _guard_row(PROFILE_ID)["version"] == 1

    def test_moving_the_start_queues_a_delete_of_the_old_key_and_a_put_of_the_new(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A moved startAt replaces the commitment: Delete(old key) + Put(new key) for the same scout."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_signup()
        _seed_commit()
        recorded = _record_commit_ops(monkeypatch)
        ops.upsert_show_and_sell_slot(
            _edit_args(startAt=MOVED_START, endAt=MOVED_END, idempotencyKey="edit-move-key"), ADMIN_SUB
        )
        deletes = [key for kind, _, key in recorded if kind == "delete"]
        assert len(deletes) == 1
        assert deletes[0] == {"pk": f"SCOUT_COMMIT#{PROFILE_ID}", "sk": f"COMMIT#{SLOT1_START}#{EVENT_ID}#{SLOT1}"}
        commit_puts = [item for kind, _, item in recorded if kind == "put" and str(item["sk"]).startswith("COMMIT#")]
        assert len(commit_puts) == 1
        assert commit_puts[0]["pk"] == f"SCOUT_COMMIT#{PROFILE_ID}"
        assert commit_puts[0]["sk"] == f"COMMIT#{MOVED_START}#{EVENT_ID}#{SLOT1}"
        assert commit_puts[0]["startAt"] == MOVED_START
        assert commit_puts[0]["endAt"] == MOVED_END

    def test_edit_with_stale_slot_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, version=1)])
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.upsert_show_and_sell_slot(_edit_args(expectedSlotVersion=0), ADMIN_SUB),
        )
        assert error.message == "Slot version has changed; reload the slot and retry"
        row = _event_row()
        assert row is not None
        assert row["version"] == 1

    def test_edit_with_stale_event_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, version=1)], version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.upsert_show_and_sell_slot(_edit_args(expectedEventVersion=0), ADMIN_SUB),
        )
        assert error.message == "Concurrent modification conflict"
        # The transaction cancelled: the slot list is untouched.
        row = _event_row()
        assert row is not None
        assert len(row["slots"]) == 1
        assert "label" not in row["slots"][0]
        assert row["version"] == 1

    def test_active_event_accepts_slot_creates(self, dynamodb_table: Any) -> None:
        """§4.3: only FINALIZED/CANCELLED lock operational edits — an ACTIVE event takes slots."""
        _seed_unit_stack()
        _seed_event(status="SCHEDULED", start_at=ACTIVE_START, end_at=ACTIVE_END, slots=[])
        result = ops.upsert_show_and_sell_slot(_upsert_args(), ADMIN_SUB)
        assert result["effectiveStatus"] == "ACTIVE"
        assert len(result["slots"]) == 1
        row = _event_row()
        assert row is not None
        assert len(row["slots"]) == 1
        assert row["version"] == 2

    @pytest.mark.parametrize(
        "stored_status,start_at,end_at,slot_start,slot_end",
        [
            ("SCHEDULED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END),
            ("REOPENED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END),
        ],
    )
    def test_ended_and_reopened_events_accept_slot_creates(
        self,
        dynamodb_table: Any,
        stored_status: str,
        start_at: str,
        end_at: str,
        slot_start: str,
        slot_end: str,
    ) -> None:
        """§4.3 locks only FINALIZED/CANCELLED: ENDED and REOPENED stay editable too."""
        _seed_unit_stack()
        _seed_event(status=stored_status, start_at=start_at, end_at=end_at, slots=[])
        result = ops.upsert_show_and_sell_slot(_upsert_args(startAt=slot_start, endAt=slot_end), ADMIN_SUB)
        assert len(result["slots"]) == 1
        row = _event_row()
        assert row is not None
        assert row["version"] == 2

    @pytest.mark.parametrize("status", ["FINALIZED", "CANCELLED"])
    def test_locked_events_refuse_slot_creates(self, dynamodb_table: Any, status: str) -> None:
        _seed_unit_stack()
        _seed_event(status=status, slots=[])
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.upsert_show_and_sell_slot(_upsert_args(), ADMIN_SUB),
        )
        assert error.message == f"Cannot upsert slots on a {status} Show & Sell event"

    def test_missing_slot_id_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.upsert_show_and_sell_slot(_edit_args(slotId=GHOST_SLOT, expectedSlotVersion=1), ADMIN_SUB),
        )
        assert error.message == f"Slot {GHOST_SLOT} does not exist on this event"

    def test_idempotency_replay_returns_identical_payload(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[])
        args = _upsert_args(idempotencyKey="upsert-replay")
        first = ops.upsert_show_and_sell_slot(args, ADMIN_SUB)
        second = ops.upsert_show_and_sell_slot(args, ADMIN_SUB)
        assert second == first
        # The replay wrote nothing: still one slot, version still 2.
        row = _event_row()
        assert row is not None
        assert len(row["slots"]) == 1
        assert row["version"] == 2


class TestDeleteShowAndSellSlot:
    """deleteShowAndSellSlot: the empty-slot rule, the version guard, and the replay."""

    def test_deletes_an_empty_slot(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END), _slot(SLOT2, SLOT2_START, SLOT2_END)])
        result = ops.delete_show_and_sell_slot(_delete_args(), ADMIN_SUB)
        assert len(result["slots"]) == 1
        assert result["slots"][0]["slotId"] == SLOT2
        assert result["version"] == 2
        _assert_canonical_ts(result["updatedAt"])
        # The stored event dropped exactly the deleted slot.
        row = _event_row()
        assert row is not None
        assert len(row["slots"]) == 1
        assert row["slots"][0]["slotId"] == SLOT2
        assert row["version"] == 2
        marker = _marker("deleteShowAndSellSlot", "delete-1")
        assert marker is not None
        assert marker["resultId"] == f"{EVENT_ID}#{SLOT1}"

    def test_slot_with_active_signups_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1)])
        _seed_signup()
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.delete_show_and_sell_slot(_delete_args(), ADMIN_SUB))
        assert error.message == "Cannot delete a slot with active signups"
        row = _event_row()
        assert row is not None
        assert len(row["slots"]) == 1
        assert row["version"] == 1

    def test_missing_slot_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.delete_show_and_sell_slot(_delete_args(slotId=GHOST_SLOT), ADMIN_SUB),
        )
        assert error.message == f"Slot {GHOST_SLOT} does not exist on this event"

    def test_stale_expected_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)], version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.delete_show_and_sell_slot(_delete_args(expectedVersion=0), ADMIN_SUB),
        )
        assert error.message == "Concurrent modification conflict"
        row = _event_row()
        assert row is not None
        assert len(row["slots"]) == 1
        assert row["version"] == 1

    def test_active_event_accepts_slot_deletes(self, dynamodb_table: Any) -> None:
        """§4.3: an ACTIVE event may still delete its (empty) slots."""
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED", start_at=ACTIVE_START, end_at=ACTIVE_END, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)]
        )
        result = ops.delete_show_and_sell_slot(_delete_args(), ADMIN_SUB)
        assert result["effectiveStatus"] == "ACTIVE"
        assert result["slots"] == []
        row = _event_row()
        assert row is not None
        assert row["slots"] == []
        assert row["version"] == 2

    @pytest.mark.parametrize(
        "stored_status,start_at,end_at,slot_start,slot_end",
        [
            ("SCHEDULED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END),
            ("REOPENED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END),
        ],
    )
    def test_ended_and_reopened_events_accept_slot_deletes(
        self,
        dynamodb_table: Any,
        stored_status: str,
        start_at: str,
        end_at: str,
        slot_start: str,
        slot_end: str,
    ) -> None:
        """§4.3 locks only FINALIZED/CANCELLED: ENDED and REOPENED stay editable too."""
        _seed_unit_stack()
        _seed_event(
            status=stored_status,
            start_at=start_at,
            end_at=end_at,
            slots=[_slot(SLOT1, slot_start, slot_end)],
        )
        result = ops.delete_show_and_sell_slot(_delete_args(), ADMIN_SUB)
        assert result["slots"] == []

    @pytest.mark.parametrize("status", ["FINALIZED", "CANCELLED"])
    def test_locked_events_refuse_slot_deletes(self, dynamodb_table: Any, status: str) -> None:
        _seed_unit_stack()
        _seed_event(status=status, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.delete_show_and_sell_slot(_delete_args(), ADMIN_SUB))
        assert error.message == f"Cannot delete slots from a {status} Show & Sell event"

    def test_idempotency_replay_returns_identical_payload(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END), _slot(SLOT2, SLOT2_START, SLOT2_END)])
        args = _delete_args(idempotencyKey="delete-replay")
        first = ops.delete_show_and_sell_slot(args, ADMIN_SUB)
        second = ops.delete_show_and_sell_slot(args, ADMIN_SUB)
        assert second == first
        # The replay wrote nothing more: the first delete already removed slot-1.
        row = _event_row()
        assert row is not None
        assert len(row["slots"]) == 1
        assert row["slots"][0]["slotId"] == SLOT2
        assert row["version"] == 2


def _effective_status_for(stored_status: str, start_at: str, end_at: str) -> str:
    """The status the handler's gates see for one seeded event row at now."""
    return store._effective_status(
        {"status": stored_status, "startAt": start_at, "endAt": end_at}, store._now_canonical()
    )


class TestEditWindowConfirmedMinutesFloor:
    """FUNC-1: a moved slot may not shrink below its ACTIVE signups' confirmed work.

    ``_revalidate_edit_window`` computes the new whole-minute duration and
    refuses with CONFLICT when any ACTIVE signup's ``actualMinutes`` exceeds
    it: the work-confirmation validation and the finalization credit math both
    assume confirmed minutes never outgrow the slot's window, so a 120 -> 60
    minute shrink over a confirmed 120 would corrupt the TIME_WORKED credit.
    """

    def test_shrinking_below_confirmed_minutes_conflicts_and_moves_nothing(self, dynamodb_table: Any) -> None:
        """120 confirmed minutes over a 60-minute target: refused, slot and commitment intact."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT120_START, SLOT120_END)])
        _seed_signup(minutes=120)
        _seed_commit(start_at=SLOT120_START, end_at=SLOT120_END)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.upsert_show_and_sell_slot(_edit_args(endAt=SHRUNK_END, idempotencyKey="edit-floor"), ADMIN_SUB),
        )
        assert (
            error.message == "Slot window cannot drop below 120 confirmed work minutes: the new window spans 60 minutes"
        )
        # Nothing moved: the slot keeps its 120-minute window, the signup and commitment with it.
        row = _event_row()
        assert row is not None
        assert row["slots"][0]["endAt"] == SLOT120_END
        assert row["version"] == 1
        assert _signup_row()["actualMinutes"] == 120
        commits = _commit_rows(PROFILE_ID)
        assert len(commits) == 1
        assert commits[0]["startAt"] == SLOT120_START
        assert commits[0]["endAt"] == SLOT120_END

    def test_shrinking_below_partial_confirmation_conflicts(self, dynamodb_table: Any) -> None:
        """The floor is the confirmed minutes, not the old duration: 90 > the 60-minute target."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT120_START, SLOT120_END)])
        _seed_signup(minutes=90)
        _seed_commit(start_at=SLOT120_START, end_at=SLOT120_END)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.upsert_show_and_sell_slot(
                _edit_args(endAt=SHRUNK_END, idempotencyKey="edit-partial"), ADMIN_SUB
            ),
        )
        assert (
            error.message == "Slot window cannot drop below 90 confirmed work minutes: the new window spans 60 minutes"
        )
        assert _event_row()["version"] == 1
        assert _signup_row()["actualMinutes"] == 90

    def test_one_over_the_floor_signup_refuses_the_whole_edit(self, dynamodb_table: Any) -> None:
        """Every ACTIVE signup is checked: one confirmed signup over the floor blocks the edit."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT120_START, SLOT120_END)])
        _seed_signup()  # p1: no confirmed minutes
        _seed_signup(profile=PROFILE2_ID, minutes=90)  # p2: over the 60-minute target
        _seed_commit(profile=PROFILE2_ID, start_at=SLOT120_START, end_at=SLOT120_END)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.upsert_show_and_sell_slot(_edit_args(endAt=SHRUNK_END, idempotencyKey="edit-mixed"), ADMIN_SUB),
        )
        assert (
            error.message == "Slot window cannot drop below 90 confirmed work minutes: the new window spans 60 minutes"
        )
        assert _event_row()["version"] == 1
        assert _signup_row(profile=PROFILE2_ID)["actualMinutes"] == 90

    def test_moving_an_equal_width_window_keeps_confirmed_minutes(self, dynamodb_table: Any) -> None:
        """A 120-minute move over a confirmed 120 passes: the floor is the duration, not the window."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT120_START, SLOT120_END)])
        _seed_signup(minutes=120)
        _seed_commit(start_at=SLOT120_START, end_at=SLOT120_END)
        result = ops.upsert_show_and_sell_slot(
            _edit_args(startAt=MOVED_START, endAt=EQUAL_WIDTH_MOVE_END, idempotencyKey="edit-equal"), ADMIN_SUB
        )
        assert result["slots"][0]["startAt"] == MOVED_START
        assert result["slots"][0]["endAt"] == EQUAL_WIDTH_MOVE_END
        commits = _commit_rows(PROFILE_ID)
        assert len(commits) == 1
        assert commits[0]["startAt"] == MOVED_START
        assert commits[0]["endAt"] == EQUAL_WIDTH_MOVE_END
        assert _signup_row()["actualMinutes"] == 120

    def test_shrinking_with_unconfirmed_signups_succeeds(self, dynamodb_table: Any) -> None:
        """No confirmed minutes: the window may shrink freely and the commitment follows."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT120_START, SLOT120_END)])
        _seed_signup()  # minutes=0
        _seed_commit(start_at=SLOT120_START, end_at=SLOT120_END)
        result = ops.upsert_show_and_sell_slot(
            _edit_args(endAt=SHRUNK_END, idempotencyKey="edit-unconfirmed"), ADMIN_SUB
        )
        assert result["slots"][0]["endAt"] == SHRUNK_END
        commits = _commit_rows(PROFILE_ID)
        assert len(commits) == 1
        assert commits[0]["endAt"] == SHRUNK_END
        assert _signup_row()["actualMinutes"] == 0

    def test_lengthening_with_confirmed_minutes_succeeds(self, dynamodb_table: Any) -> None:
        """Widening never breaches the floor; the confirmed minutes stay untouched."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT120_START, SLOT120_END)])
        _seed_signup(minutes=120)
        _seed_commit(start_at=SLOT120_START, end_at=SLOT120_END)
        result = ops.upsert_show_and_sell_slot(
            _edit_args(endAt=LENGTHENED_END, idempotencyKey="edit-lengthen"), ADMIN_SUB
        )
        assert result["slots"][0]["endAt"] == LENGTHENED_END
        assert _signup_row()["actualMinutes"] == 120
        assert _commit_rows(PROFILE_ID)[0]["endAt"] == LENGTHENED_END


class TestSignupScoutForShowAndSellSlot:
    """signupScoutForShowAndSellSlot: both authz paths, the membership guards, and the conflicts."""

    def test_signup_by_profile_write_owner(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_profile()  # SCOUT_SUB owns PROFILE_ID, so it holds WRITE access
        result = ops.signup_scout_for_show_and_sell_slot(_signup_args(), SCOUT_SUB)
        # The strict participant-safe projection: exactly the eight whitelisted keys.
        assert set(result) == PARTICIPANT_KEYS
        assert result["status"] == "ACTIVE"
        assert result["actualMinutes"] == 0
        assert result["version"] == 1
        assert result["profileId"] == PROFILE_ID
        assert result["campaignId"] == CAMPAIGN_ID
        assert result["unitCampaignId"] == UC_ID
        assert result["showAndSellId"] == EVENT_ID
        assert result["slotId"] == SLOT1
        # The stored rows moved exactly once.
        signup = _signup_row()
        assert signup is not None
        assert signup["status"] == "ACTIVE"
        assert signup["version"] == 1
        assert signup["unitCampaignId"] == UC_ID
        _assert_canonical_ts(signup["createdAt"])
        assert _event_row()["slots"][0]["activeCount"] == 1
        assert _event_row()["version"] == 2
        commits = _commit_rows(PROFILE_ID)
        assert len(commits) == 1
        assert commits[0]["startAt"] == SLOT1_START
        assert commits[0]["endAt"] == SLOT1_END
        assert commits[0]["slotId"] == SLOT1
        assert _guard_row(PROFILE_ID)["version"] == 1
        # The marker rides the caller's own account id.
        marker = _marker("signupScoutForShowAndSellSlot", "signup-1", SCOUT_DB)
        assert marker is not None
        assert marker["resultId"] == f"{EVENT_ID}#{SLOT1}#{PROFILE_ID}"

    def test_signup_by_unit_admin(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        # No profile row: the admin path never needs profile access.
        result = ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        assert set(result) == PARTICIPANT_KEYS
        assert result["status"] == "ACTIVE"
        assert result["version"] == 1
        assert result["profileId"] == PROFILE_ID
        assert _signup_row()["status"] == "ACTIVE"
        assert _event_row()["slots"][0]["activeCount"] == 1
        assert len(_commit_rows(PROFILE_ID)) == 1
        marker = _marker("signupScoutForShowAndSellSlot", "signup-1", DB_CALLER)
        assert marker is not None
        assert marker["resultId"] == f"{EVENT_ID}#{SLOT1}#{PROFILE_ID}"

    def test_signup_probes_membership_guard_in_transaction(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The transaction's linearizing guard re-proves the ACTIVE membership on the units table."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_profile()
        recorded: List[Any] = []
        original = TransactUnitOfWork.condition_check

        def spy(
            self: TransactUnitOfWork,
            table_name: str,
            key: Dict[str, Any],
            condition: str,
            *,
            expr_names: Optional[Dict[str, Any]] = None,
            expr_values: Optional[Dict[str, Any]] = None,
        ) -> None:
            recorded.append((table_name, key, condition, expr_names, expr_values))
            original(self, table_name, key, condition, expr_names=expr_names, expr_values=expr_values)

        monkeypatch.setattr(TransactUnitOfWork, "condition_check", spy)
        ops.signup_scout_for_show_and_sell_slot(_signup_args(), SCOUT_SUB)
        assert len(recorded) == 1
        table_name, key, condition, names, vals = recorded[0]
        assert table_name == tables.units.table_name
        assert key == {"pk": f"UNIT#{UNIT}", "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}"}
        assert condition == "#st = :active AND campaignId = :cid"
        assert names == {"#st": "status"}
        assert vals == {":active": "ACTIVE", ":cid": CAMPAIGN_ID}

    def test_guard_version_is_read_before_the_commit_scan(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The guard version is read BEFORE the conflict scan: a concurrent commitment write
        between the two fails the transaction's CAS instead of ordering behind it."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_profile()
        order = _record_read_order(monkeypatch)
        ops.signup_scout_for_show_and_sell_slot(_signup_args(), SCOUT_SUB)
        assert order == ["guard", "rows"]

    @pytest.mark.parametrize("caller", [READER_SUB, OUTSIDER_SUB])
    def test_unauthorized_caller_is_refused(self, dynamodb_table: Any, caller: str) -> None:
        """A READ-only share or an unrelated account holds no WRITE on the scout's profile."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_profile()
        if caller == READER_SUB:
            _seed_read_share()  # READ is not WRITE
        error = _expect_app_error(
            ErrorCode.FORBIDDEN,
            lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(), caller),
        )
        assert error.message == "You do not have WRITE access to this profile"
        assert _signup_row() is None
        assert _event_row()["slots"][0]["activeCount"] == 0

    def test_active_event_accepts_signups(self, dynamodb_table: Any) -> None:
        """§4.3: signups are operational edits — an ACTIVE event still takes them."""
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED", start_at=ACTIVE_START, end_at=ACTIVE_END, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)]
        )
        result = ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        assert result["status"] == "ACTIVE"
        assert _signup_row()["status"] == "ACTIVE"
        assert _event_row()["slots"][0]["activeCount"] == 1

    @pytest.mark.parametrize(
        "stored_status,start_at,end_at,slot_start,slot_end",
        [
            ("SCHEDULED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END),
            ("REOPENED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END),
        ],
    )
    def test_ended_and_reopened_events_accept_signups(
        self,
        dynamodb_table: Any,
        stored_status: str,
        start_at: str,
        end_at: str,
        slot_start: str,
        slot_end: str,
    ) -> None:
        """§4.3 locks only FINALIZED/CANCELLED: the unit admin may still sign up on ENDED/REOPENED.

        The scout's own writes are narrower — see TestSignupRoleStateSlotContract.
        """
        _seed_unit_stack()
        _seed_event(
            status=stored_status,
            start_at=start_at,
            end_at=end_at,
            slots=[_slot(SLOT1, slot_start, slot_end)],
        )
        result = ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        assert result["status"] == "ACTIVE"
        assert _signup_row()["status"] == "ACTIVE"

    @pytest.mark.parametrize("status", ["FINALIZED", "CANCELLED"])
    def test_locked_events_refuse_signups(self, dynamodb_table: Any, status: str) -> None:
        _seed_unit_stack()
        _seed_event(status=status, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        )
        assert error.message == f"Cannot sign up for a {status} Show & Sell event"

    def test_missing_membership_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack(member=False)
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        )
        assert error.message == "Scout is not an active member of this unit campaign"

    def test_removed_membership_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_membership(status="REMOVED")
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        )
        assert error.message == "Scout is not an active member of this unit campaign"

    def test_membership_tied_to_different_campaign_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_membership(campaign=OTHER_CAMPAIGN_ID)
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        )
        assert error.message == "The scout's membership is tied to a different seller campaign"

    def test_missing_slot_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(slotId=GHOST_SLOT), ADMIN_SUB),
        )
        assert error.message == "The slot does not exist or is already full"

    def test_event_without_slots_attribute_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event()  # the event row carries no slots attribute at all
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        )
        assert error.message == "The slot does not exist or is already full"

    def test_full_slot_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, capacity=1, active_count=1)])
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        )
        assert error.message == "The slot does not exist or is already full"

    def test_duplicate_active_signup_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_signup()  # already ACTIVE for this slot
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        )
        assert error.message == "The scout is already signed up for this slot"

    def test_signup_again_after_cancellation_succeeds(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_signup(status="CANCELLED", version=1)
        result = ops.signup_scout_for_show_and_sell_slot(_signup_args(idempotencyKey="signup-resign"), ADMIN_SUB)
        # The rewrite of the cancelled row bumps its version.
        assert result["status"] == "ACTIVE"
        assert result["version"] == 2
        signup = _signup_row()
        assert signup["status"] == "ACTIVE"
        assert signup["version"] == 2
        assert signup["actualMinutes"] == 0
        _assert_canonical_ts(signup["createdAt"])
        assert _event_row()["slots"][0]["activeCount"] == 1
        assert len(_commit_rows(PROFILE_ID)) == 1

    def test_overlapping_commitment_on_another_event_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        # An ACTIVE commitment on another event overlaps SLOT1's window.
        _seed_commit(
            event_id=OTHER_EVENT_ID,
            slot_id="slot-b",
            start_at="2099-06-01T09:30:00.000000Z",
            end_at="2099-06-01T11:00:00.000000Z",
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        )
        assert error.message == f"Scout {PROFILE_ID} already has a commitment overlapping this window"
        assert _signup_row() is None

    def test_adjacent_windows_do_not_conflict(self, dynamodb_table: Any) -> None:
        """[09:00,10:30) and [10:30,12:00) are adjacent, not overlapping: both signups land."""
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END), _slot(SLOT2, SLOT2_START, SLOT2_END)])
        first = ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        assert first["slotId"] == SLOT1
        second = ops.signup_scout_for_show_and_sell_slot(
            _signup_args(slotId=SLOT2, idempotencyKey="signup-adjacent"), ADMIN_SUB
        )
        assert second["slotId"] == SLOT2
        assert second["version"] == 1
        row = _event_row()
        assert row["slots"][0]["activeCount"] == 1
        assert row["slots"][1]["activeCount"] == 1
        assert len(_commit_rows(PROFILE_ID)) == 2

    def test_idempotency_replay_returns_identical_payload(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        args = _signup_args(idempotencyKey="signup-replay")
        first = ops.signup_scout_for_show_and_sell_slot(args, ADMIN_SUB)
        second = ops.signup_scout_for_show_and_sell_slot(args, ADMIN_SUB)
        assert second == first
        # The replay applied once: one signup, one commitment, one count.
        assert _signup_row()["version"] == 1
        assert _event_row()["slots"][0]["activeCount"] == 1
        assert len(_commit_rows(PROFILE_ID)) == 1
        assert _guard_row(PROFILE_ID)["version"] == 1


class TestCancelShowAndSellSignup:
    """cancelShowAndSellSignup: the status gates, the version lock, and the replay."""

    def test_participant_cancels_while_scheduled(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(
            slots=[
                _slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1),
                _slot(SLOT2, SLOT2_START, SLOT2_END, active_count=2),
            ]
        )
        _seed_signup()
        _seed_commit()
        _seed_profile()
        result = ops.cancel_show_and_sell_signup(_cancel_args(), SCOUT_SUB)
        # The participant-safe projection of the CANCELLED rewrite.
        assert set(result) == PARTICIPANT_KEYS
        assert result["status"] == "CANCELLED"
        assert result["actualMinutes"] == 0
        assert result["version"] == 2
        assert result["profileId"] == PROFILE_ID
        # The stored signup was rewritten under the version lock.
        signup = _signup_row()
        assert signup["status"] == "CANCELLED"
        assert signup["actualMinutes"] == 0
        assert signup["version"] == 2
        assert "confirmedByAccountId" not in signup
        _assert_canonical_ts(signup["updatedAt"])
        # The slot's count dropped; the OTHER slot stayed untouched.
        row = _event_row()
        assert row["slots"][0]["activeCount"] == 0
        assert row["slots"][1] == _slot(SLOT2, SLOT2_START, SLOT2_END, active_count=2)
        assert row["version"] == 2
        # The commitment was released and the GUARD bumped.
        assert _commit_rows(PROFILE_ID) == []
        assert _guard_row(PROFILE_ID)["version"] == 1
        marker = _marker("cancelShowAndSellSignup", "cancel-1", SCOUT_DB)
        assert marker is not None
        assert marker["resultId"] == f"{EVENT_ID}#{SLOT1}#{PROFILE_ID}"

    def test_participant_cancels_a_future_slot_once_the_event_is_active(self, dynamodb_table: Any) -> None:
        """The self-cancel window mirrors signup: an ACTIVE event's upcoming slot stays cancellable.

        The old contract refused every non-SCHEDULED event, which trapped a
        scout who signed up before the start; the contract now shares one
        gate with signup (SCHEDULED/ACTIVE event, slot still ahead), so the
        write lands here and the started-slot refusal lives in the
        TestCancelRoleStateSlotContract matrix below.
        """
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED",
            start_at=ACTIVE_START,
            end_at=ACTIVE_END,
            slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1)],
        )
        _seed_signup()
        _seed_commit()
        _seed_profile()
        result = ops.cancel_show_and_sell_signup(_cancel_args(), SCOUT_SUB)
        assert result["status"] == "CANCELLED"
        assert _signup_row()["status"] == "CANCELLED"
        assert _commit_rows(PROFILE_ID) == []

    @pytest.mark.parametrize(
        "stored_status,start_at,end_at",
        [
            ("SCHEDULED", ACTIVE_START, ACTIVE_END),
            ("SCHEDULED", ENDED_START, ENDED_END),
            ("REOPENED", SCHEDULED_START, SCHEDULED_END),
        ],
    )
    def test_admin_can_cancel_after_the_event_started(
        self, dynamodb_table: Any, stored_status: str, start_at: str, end_at: str
    ) -> None:
        """ACTIVE, ENDED, and REOPENED all stay cancellable for the unit admin."""
        _seed_unit_stack()
        _seed_event(
            status=stored_status,
            start_at=start_at,
            end_at=end_at,
            slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1)],
        )
        _seed_signup()
        _seed_commit()
        result = ops.cancel_show_and_sell_signup(_cancel_args(), ADMIN_SUB)
        assert result["status"] == "CANCELLED"
        assert result["version"] == 2
        signup = _signup_row()
        assert signup["status"] == "CANCELLED"
        assert signup["version"] == 2
        assert _event_row()["slots"][0]["activeCount"] == 0
        assert _commit_rows(PROFILE_ID) == []
        assert _guard_row(PROFILE_ID)["version"] == 1

    def test_admin_can_cancel_even_after_membership_removal(self, dynamodb_table: Any) -> None:
        """The cancel path never consults membership: a removed scout still cancels under admin authority."""
        _seed_unit_stack()
        _seed_membership(status="REMOVED")
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1)])
        _seed_signup()
        result = ops.cancel_show_and_sell_signup(_cancel_args(), ADMIN_SUB)
        assert result["status"] == "CANCELLED"
        assert _signup_row()["status"] == "CANCELLED"

    @pytest.mark.parametrize("status", ["FINALIZED", "CANCELLED"])
    @pytest.mark.parametrize("caller", [ADMIN_SUB, SCOUT_SUB])
    def test_locked_events_refuse_cancel_for_admin_and_participant(
        self, dynamodb_table: Any, status: str, caller: str
    ) -> None:
        _seed_unit_stack()
        _seed_event(status=status, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1)])
        _seed_signup()
        _seed_profile()
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell_signup(_cancel_args(), caller))
        assert error.message == f"Cannot cancel a signup for a {status} Show & Sell event"
        assert _signup_row()["status"] == "ACTIVE"

    def test_missing_signup_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1)])
        _seed_profile()
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell_signup(_cancel_args(), SCOUT_SUB)
        )
        assert error.message == "The signup is missing, already cancelled, or its version has changed"

    def test_already_cancelled_signup_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1)])
        _seed_signup(status="CANCELLED")
        _seed_profile()
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell_signup(_cancel_args(), SCOUT_SUB)
        )
        assert error.message == "The signup is missing, already cancelled, or its version has changed"

    def test_stale_expected_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1)])
        _seed_signup(version=2)
        _seed_profile()
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.cancel_show_and_sell_signup(_cancel_args(expectedVersion=1), SCOUT_SUB),
        )
        assert error.message == "The signup is missing, already cancelled, or its version has changed"

    @pytest.mark.parametrize("raw", [None, "1", True, -1])
    def test_invalid_expected_version_is_invalid_input(self, dynamodb_table: Any, raw: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1)])
        _seed_signup()
        _seed_profile()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.cancel_show_and_sell_signup(_cancel_args(expectedVersion=raw), SCOUT_SUB),
        )
        assert error.message == "expectedVersion must be a non-negative integer"

    def test_cancel_without_slot_in_event_still_completes(self, dynamodb_table: Any) -> None:
        """The commitment delete locates the slot in the event row; with no slot, nothing is deleted."""
        _seed_unit_stack()
        _seed_event()  # no slots attribute at all
        _seed_signup()
        _seed_commit()
        _seed_profile()
        result = ops.cancel_show_and_sell_signup(_cancel_args(), SCOUT_SUB)
        assert result["status"] == "CANCELLED"
        assert _signup_row()["status"] == "CANCELLED"
        # The commitment could not be located, so it survives untouched.
        assert len(_commit_rows(PROFILE_ID)) == 1
        # The event row now carries an empty slot list.
        assert _event_row()["slots"] == []

    def test_cancel_floors_at_zero_and_preserves_other_slots(self, dynamodb_table: Any) -> None:
        """A drifted count of 0 stays 0 (never negative); every other slot passes through whole."""
        _seed_unit_stack()
        _seed_event(
            slots=[
                _slot(SLOT1, SLOT1_START, SLOT1_END, active_count=0),
                _slot(SLOT2, SLOT2_START, SLOT2_END, active_count=5, capacity=5),
            ]
        )
        _seed_signup()  # the signup exists even though the stored count drifted to 0
        _seed_profile()
        ops.cancel_show_and_sell_signup(_cancel_args(), SCOUT_SUB)
        row = _event_row()
        assert row["slots"][0]["activeCount"] == 0
        assert row["slots"][1]["activeCount"] == 5
        assert row["slots"][1]["capacity"] == 5

    def test_idempotency_replay_returns_identical_payload(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END, active_count=1)])
        _seed_signup()
        _seed_commit()
        _seed_profile()
        args = _cancel_args(idempotencyKey="cancel-replay")
        first = ops.cancel_show_and_sell_signup(args, SCOUT_SUB)
        second = ops.cancel_show_and_sell_signup(args, SCOUT_SUB)
        assert second == first
        # The replay applied once: version 2, count 0, commitment gone, guard bumped once.
        assert _signup_row()["version"] == 2
        assert _event_row()["slots"][0]["activeCount"] == 0
        assert _commit_rows(PROFILE_ID) == []
        assert _guard_row(PROFILE_ID)["version"] == 1


class TestSignupRoleStateSlotContract:
    """SEC-1: the role x state x slot-time contract for signups.

    A unit admin signs up for any unlocked event and any slot (the locked
    statuses are already covered by ``test_locked_events_refuse_signups``
    above). A scout's own signup needs a SCHEDULED or ACTIVE event AND a slot
    whose start is still ahead of now: ENDED/REOPENED events and slots under
    way refuse the write with CONFLICT and store nothing.
    """

    @pytest.mark.parametrize(
        "stored_status,start_at,end_at,slot_start,slot_end,allowed",
        [
            # Upcoming event, upcoming slot: the scout's own signup lands.
            ("SCHEDULED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END, True),
            # Live event, later slot today: still the scout's to take.
            ("SCHEDULED", ACTIVE_START, ACTIVE_END, SLOT1_START, SLOT1_END, True),
            # Live event, slot already under way: the scout is locked out.
            ("SCHEDULED", ACTIVE_START, ACTIVE_END, PAST_SLOT_START, PAST_SLOT_END, False),
            # Explicit REOPENED: refused for the scout whatever the slot time.
            ("REOPENED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END, False),
            ("REOPENED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END, False),
            # ENDED: refused whatever the slot time.
            ("ENDED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END, False),
            # Locked events: require_not_locked fires before the contract gate.
            ("FINALIZED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END, False),
            ("CANCELLED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END, False),
        ],
    )
    def test_scout_signup_matrix(
        self,
        dynamodb_table: Any,
        stored_status: str,
        start_at: str,
        end_at: str,
        slot_start: str,
        slot_end: str,
        allowed: bool,
    ) -> None:
        _seed_unit_stack()
        _seed_profile()  # SCOUT_SUB owns the profile: the WRITE access the self path needs
        _seed_event(
            status=stored_status,
            start_at=start_at,
            end_at=end_at,
            slots=[_slot(SLOT1, slot_start, slot_end)],
        )
        if allowed:
            result = ops.signup_scout_for_show_and_sell_slot(_signup_args(), SCOUT_SUB)
            assert result["status"] == "ACTIVE"
            assert _signup_row()["status"] == "ACTIVE"
            assert _event_row()["slots"][0]["activeCount"] == 1
            assert len(_commit_rows(PROFILE_ID)) == 1
            return
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.signup_scout_for_show_and_sell_slot(_signup_args(), SCOUT_SUB)
        )
        assert _signup_row() is None
        assert _event_row()["slots"][0]["activeCount"] == 0
        effective = _effective_status_for(stored_status, start_at, end_at)
        if effective in ("FINALIZED", "CANCELLED"):
            assert error.message == f"Cannot sign up for a {effective} Show & Sell event"
        elif effective not in ("SCHEDULED", "ACTIVE"):
            assert error.message == (
                f"Scouts can only sign up on a SCHEDULED or ACTIVE Show & Sell event, not {effective}"
            )
        else:
            assert error.message == "Scouts can only sign up for a slot that has not started yet"

    @pytest.mark.parametrize(
        "stored_status,start_at,end_at,slot_start,slot_end",
        [
            ("SCHEDULED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END),
            ("SCHEDULED", ACTIVE_START, ACTIVE_END, SLOT1_START, SLOT1_END),
            # The admin is not bound by the slot-time gate: a started slot still signs up.
            ("SCHEDULED", ACTIVE_START, ACTIVE_END, PAST_SLOT_START, PAST_SLOT_END),
            ("REOPENED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END),
            ("ENDED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END),
        ],
    )
    def test_admin_signup_ignores_the_state_and_slot_time_gates(
        self,
        dynamodb_table: Any,
        stored_status: str,
        start_at: str,
        end_at: str,
        slot_start: str,
        slot_end: str,
    ) -> None:
        _seed_unit_stack()
        _seed_event(
            status=stored_status,
            start_at=start_at,
            end_at=end_at,
            slots=[_slot(SLOT1, slot_start, slot_end)],
        )
        # No profile row: the admin path never needs profile access.
        result = ops.signup_scout_for_show_and_sell_slot(_signup_args(), ADMIN_SUB)
        assert result["status"] == "ACTIVE"
        assert _signup_row()["status"] == "ACTIVE"
        assert _event_row()["slots"][0]["activeCount"] == 1


class TestCancelRoleStateSlotContract:
    """SEC-1: the self-cancel window mirrors the signup window exactly.

    Same gate, same inputs: a unit admin cancels on any unlocked event (the
    locked statuses are covered by
    ``test_locked_events_refuse_cancel_for_admin_and_participant`` above);
    a scout's own cancel needs a SCHEDULED or ACTIVE event and a slot whose
    start is still ahead, so nobody who could sign up is trapped past it.
    """

    @pytest.mark.parametrize(
        "stored_status,start_at,end_at,slot_start,slot_end,allowed",
        [
            ("SCHEDULED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END, True),
            ("SCHEDULED", ACTIVE_START, ACTIVE_END, SLOT1_START, SLOT1_END, True),
            ("SCHEDULED", ACTIVE_START, ACTIVE_END, PAST_SLOT_START, PAST_SLOT_END, False),
            ("REOPENED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END, False),
            ("REOPENED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END, False),
            ("ENDED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END, False),
            ("FINALIZED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END, False),
            ("CANCELLED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END, False),
        ],
    )
    def test_scout_cancel_matrix(
        self,
        dynamodb_table: Any,
        stored_status: str,
        start_at: str,
        end_at: str,
        slot_start: str,
        slot_end: str,
        allowed: bool,
    ) -> None:
        _seed_unit_stack()
        _seed_profile()
        _seed_event(
            status=stored_status,
            start_at=start_at,
            end_at=end_at,
            slots=[_slot(SLOT1, slot_start, slot_end, active_count=1)],
        )
        _seed_signup()
        _seed_commit(start_at=slot_start, end_at=slot_end)
        if allowed:
            result = ops.cancel_show_and_sell_signup(_cancel_args(), SCOUT_SUB)
            assert result["status"] == "CANCELLED"
            assert _signup_row()["status"] == "CANCELLED"
            assert _event_row()["slots"][0]["activeCount"] == 0
            assert _commit_rows(PROFILE_ID) == []
            return
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.cancel_show_and_sell_signup(_cancel_args(), SCOUT_SUB)
        )
        # The refused write stored nothing: the signup and its commitment stand.
        assert _signup_row()["status"] == "ACTIVE"
        assert _event_row()["slots"][0]["activeCount"] == 1
        assert len(_commit_rows(PROFILE_ID)) == 1
        effective = _effective_status_for(stored_status, start_at, end_at)
        if effective in ("FINALIZED", "CANCELLED"):
            assert error.message == f"Cannot cancel a signup for a {effective} Show & Sell event"
        elif effective not in ("SCHEDULED", "ACTIVE"):
            assert error.message == (
                f"Scouts can only cancel a signup on a SCHEDULED or ACTIVE Show & Sell event, not {effective}"
            )
        else:
            assert error.message == "Scouts can only cancel a signup for a slot that has not started yet"

    @pytest.mark.parametrize(
        "stored_status,start_at,end_at,slot_start,slot_end",
        [
            ("SCHEDULED", SCHEDULED_START, SCHEDULED_END, SLOT1_START, SLOT1_END),
            ("SCHEDULED", ACTIVE_START, ACTIVE_END, SLOT1_START, SLOT1_END),
            ("SCHEDULED", ACTIVE_START, ACTIVE_END, PAST_SLOT_START, PAST_SLOT_END),
            ("REOPENED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END),
            ("ENDED", ENDED_START, ENDED_END, PAST_SLOT_START, PAST_SLOT_END),
        ],
    )
    def test_admin_cancel_ignores_the_state_and_slot_time_gates(
        self,
        dynamodb_table: Any,
        stored_status: str,
        start_at: str,
        end_at: str,
        slot_start: str,
        slot_end: str,
    ) -> None:
        _seed_unit_stack()
        _seed_event(
            status=stored_status,
            start_at=start_at,
            end_at=end_at,
            slots=[_slot(SLOT1, slot_start, slot_end, active_count=1)],
        )
        _seed_signup()
        _seed_commit(start_at=slot_start, end_at=slot_end)
        result = ops.cancel_show_and_sell_signup(_cancel_args(), ADMIN_SUB)
        assert result["status"] == "CANCELLED"
        assert _signup_row()["status"] == "CANCELLED"
        assert _commit_rows(PROFILE_ID) == []


class TestConfirmShowAndSellWork:
    """confirmShowAndSellWork: the confirmable window, entry validation, and the overlay view."""

    def test_confirm_work_during_active_event(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED",
            start_at=ACTIVE_START,
            end_at=ACTIVE_END,
            slots=[
                _slot(SLOT1, SLOT1_START, SLOT1_END),
                _slot(SLOT2, SLOT2_START, SLOT2_END),
                _slot(SLOT3, SLOT3_START, SLOT3_END),
            ],
        )
        _seed_signup()  # p1 on slot-1
        _seed_signup(profile=PROFILE2_ID, slot_id=SLOT2)  # p2 on slot-2
        _seed_signup(profile="PROFILE#p3", slot_id=SLOT3)  # p3 on slot-3
        _seed_signup(profile="PROFILE#p4", slot_id=SLOT3, status="CANCELLED", version=3)  # excluded from the view
        _seed_profile(profile=PROFILE_ID)
        _seed_profile(profile=PROFILE2_ID)
        # The batch arrives unsorted; the view comes back sorted by (slotId, profileId).
        result = ops.confirm_show_and_sell_work(
            _confirm_args(
                work=[
                    {"slotId": SLOT3, "profileId": "p3", "actualMinutes": 90},
                    {"slotId": SLOT1, "profileId": "p1", "actualMinutes": 45},
                    {"slotId": SLOT2, "profileId": "p2", "actualMinutes": 0},
                ]
            ),
            ADMIN_SUB,
        )
        assert len(result) == 3
        assert [(view["slotId"], view["profileId"]) for view in result] == [
            (SLOT1, PROFILE_ID),
            (SLOT2, PROFILE2_ID),
            (SLOT3, "PROFILE#p3"),
        ]
        first, second, third = result
        assert set(first) == SIGNUP_VIEW_KEYS
        assert first["actualMinutes"] == 45
        assert first["confirmedByAccountId"] == DB_CALLER
        assert first["confirmedAt"] is not None
        assert _CANONICAL_TS.match(str(first["confirmedAt"]))
        assert first["version"] == 2
        assert first["sellerName"] == SELLER_NAME
        # Zero is a legitimate confirmation: the minutes stand as logged.
        assert second["actualMinutes"] == 0
        assert second["confirmedByAccountId"] == DB_CALLER
        assert second["version"] == 2
        assert third["actualMinutes"] == 90
        assert third["version"] == 2
        assert third["sellerName"] is None  # p3 has no profile row to name
        # The CANCELLED signup never enters the admin view and is never rewritten.
        p4 = _signup_row(profile="PROFILE#p4", slot_id=SLOT3)
        assert p4["status"] == "CANCELLED"
        assert p4["version"] == 3
        assert "confirmedByAccountId" not in p4
        # The stored rows carry the confirmations.
        p1 = _signup_row()
        assert p1["actualMinutes"] == 45
        assert p1["version"] == 2
        assert p1["confirmedByAccountId"] == DB_CALLER
        _assert_canonical_ts(str(p1["confirmedAt"]))
        # The event version bumped; its slots are untouched.
        row = _event_row()
        assert row["version"] == 2
        assert len(row["slots"]) == 3
        marker = _marker("confirmShowAndSellWork", "confirm-1")
        assert marker is not None
        assert marker["resultId"] == EVENT_ID
        assert len(marker["resultPayload"]["signups"]) == 3

    def test_confirm_memoizes_the_seller_name_per_profile(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One scout confirmed in two slots still costs one seller-name lookup per distinct profile."""
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED",
            start_at=ACTIVE_START,
            end_at=ACTIVE_END,
            slots=[_slot(SLOT1, SLOT1_START, SLOT1_END), _slot(SLOT2, SLOT2_START, SLOT2_END)],
        )
        _seed_signup()  # p1 on slot-1
        _seed_signup(profile=PROFILE_ID, slot_id=SLOT2)  # p1 on slot-2: the same scout, a second slot
        _seed_signup(profile=PROFILE2_ID, slot_id=SLOT1)  # p2 on slot-1
        _seed_profile(profile=PROFILE_ID)
        _seed_profile(profile=PROFILE2_ID, name="Zeta Seller")
        real = ledger._seller_name
        calls: List[str] = []

        def counting(profile_id: str) -> Optional[str]:
            calls.append(profile_id)
            return real(profile_id)

        monkeypatch.setattr(ledger, "_seller_name", counting)
        result = ops.confirm_show_and_sell_work(
            _confirm_args(
                work=[
                    {"slotId": SLOT1, "profileId": "p1", "actualMinutes": 45},
                    {"slotId": SLOT2, "profileId": "p1", "actualMinutes": 30},
                    {"slotId": SLOT1, "profileId": "p2", "actualMinutes": 20},
                ]
            ),
            ADMIN_SUB,
        )
        assert len(result) == 3
        # Three signup views across two distinct profiles: the third view rides the cache.
        assert calls == [PROFILE_ID, PROFILE2_ID]
        assert result[0]["sellerName"] == SELLER_NAME
        assert result[1]["sellerName"] == "Zeta Seller"
        assert result[2]["sellerName"] == SELLER_NAME
        assert ledger._seller_name is counting

    def test_confirm_restores_the_seller_name_after_a_view_error(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failure inside the memoized block still restores ledger._seller_name (the finally arc)."""
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED", start_at=ACTIVE_START, end_at=ACTIVE_END, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)]
        )
        _seed_signup()
        real = ledger._seller_name

        def boom(row: Dict[str, Any]) -> Dict[str, Any]:
            raise RuntimeError("signup view exploded")

        monkeypatch.setattr(store, "_signup_view", boom)
        with pytest.raises(RuntimeError):
            ops.confirm_show_and_sell_work(_confirm_args(), ADMIN_SUB)
        assert ledger._seller_name is real

    def test_confirm_at_and_beyond_slot_duration(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED", start_at=ACTIVE_START, end_at=ACTIVE_END, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)]
        )
        _seed_signup()
        # 90 minutes is the slot's whole-minute duration: accepted.
        result = ops.confirm_show_and_sell_work(
            _confirm_args(work=[{"slotId": SLOT1, "profileId": "p1", "actualMinutes": 90}]), ADMIN_SUB
        )
        assert result[0]["actualMinutes"] == 90
        assert _signup_row()["actualMinutes"] == 90
        # One minute past the duration: refused before anything is written.
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.confirm_show_and_sell_work(
                _confirm_args(
                    work=[{"slotId": SLOT1, "profileId": "p1", "actualMinutes": 91}], idempotencyKey="confirm-over"
                ),
                ADMIN_SUB,
            ),
        )
        assert error.message == "Work entry actualMinutes must be between 0 and 90 for this slot"
        assert _signup_row()["version"] == 2  # the over-duration call wrote nothing

    def test_confirm_during_ended_event(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED", start_at=ENDED_START, end_at=ENDED_END, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)]
        )
        _seed_signup()
        result = ops.confirm_show_and_sell_work(_confirm_args(), ADMIN_SUB)
        assert result[0]["actualMinutes"] == 45
        assert result[0]["version"] == 2

    def test_confirm_during_reopened_event(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(status="REOPENED", slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_signup()
        result = ops.confirm_show_and_sell_work(_confirm_args(), ADMIN_SUB)
        assert result[0]["actualMinutes"] == 45
        assert result[0]["version"] == 2

    def test_confirm_is_refused_while_scheduled(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_signup()
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.confirm_show_and_sell_work(_confirm_args(), ADMIN_SUB)
        )
        assert error.message == "Work cannot be confirmed while the Show & Sell event is SCHEDULED"

    @pytest.mark.parametrize("status", ["FINALIZED", "CANCELLED"])
    def test_confirm_is_refused_when_locked(self, dynamodb_table: Any, status: str) -> None:
        _seed_unit_stack()
        _seed_event(status=status, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)])
        _seed_signup()
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.confirm_show_and_sell_work(_confirm_args(), ADMIN_SUB)
        )
        assert error.message == f"Work cannot be confirmed while the Show & Sell event is {status}"

    def test_confirm_missing_signup_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED", start_at=ACTIVE_START, end_at=ACTIVE_END, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)]
        )
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.confirm_show_and_sell_work(_confirm_args(), ADMIN_SUB)
        )
        assert error.message == f"No active signup for slot {SLOT1}"

    def test_confirm_cancelled_signup_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED", start_at=ACTIVE_START, end_at=ACTIVE_END, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)]
        )
        _seed_signup(status="CANCELLED")
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.confirm_show_and_sell_work(_confirm_args(), ADMIN_SUB)
        )
        assert error.message == f"No active signup for slot {SLOT1}"

    def test_confirm_stale_event_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED",
            start_at=ACTIVE_START,
            end_at=ACTIVE_END,
            slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)],
            version=1,
        )
        _seed_signup()
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.confirm_show_and_sell_work(_confirm_args(expectedVersion=0), ADMIN_SUB),
        )
        assert error.message == "Concurrent modification conflict"
        # The transaction cancelled: the signup row was not rewritten.
        assert _signup_row()["actualMinutes"] == 0
        assert _signup_row()["version"] == 1

    def test_idempotency_replay_returns_stored_signups(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_event(
            status="SCHEDULED", start_at=ACTIVE_START, end_at=ACTIVE_END, slots=[_slot(SLOT1, SLOT1_START, SLOT1_END)]
        )
        _seed_signup()
        args = _confirm_args(idempotencyKey="confirm-replay")
        first = ops.confirm_show_and_sell_work(args, ADMIN_SUB)
        second = ops.confirm_show_and_sell_work(args, ADMIN_SUB)
        assert second == first
        # The replay applied once: one stored confirmation, one event bump.
        assert _signup_row()["version"] == 2
        assert _event_row()["version"] == 2
