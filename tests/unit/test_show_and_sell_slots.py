from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence

import pytest

from src.handlers.show_and_sell_operations import (
    DELETE_SLOT_FIELD,
    SHOW_AND_SELL_FIELD,
    UPSERT_SLOT_FIELD,
)
from src.utils import show_and_sell_models as ssm
from src.utils.mutations import MAX_TRANSACTION_ACTIONS
from tests.unit.show_sell_fixtures import (
    PACK_3149,
    PACK_3149_FALL,
    PROFILES,
    assert_is_error,
    dispatch_unit_event,
    seed_show_sell_fixtures,
    unit_operation_event,
)

CAMPAIGN = PACK_3149_FALL
OTHER_UNIT = "unit-crew-529-denver"
OTHER_CAMPAIGN = "uc-crew-529-spring-2027"
EVENT = "SSE#slot-board"
OTHER_EVENT = "SSE#other-board"
LOCATION = "Aurora armory lot"
SLOT_FIELDS = {
    "showAndSellId",
    "slotId",
    "label",
    "startAt",
    "endAt",
    "capacity",
    "activeSignupCount",
    "version",
    "createdAt",
    "updatedAt",
}


def _shift(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


EVENT_START, EVENT_END = _shift(72), _shift(84)


def _at(offset: float) -> str:
    return (datetime.fromisoformat(EVENT_START) + timedelta(hours=offset)).isoformat()


FIRST_START, FIRST_END = _at(1), _at(3)

OUTSIDE_BEFORE, OUTSIDE_AFTER = _at(-2), _at(14)


def _profile(persona: str) -> str:
    return str(PROFILES[persona]["profileId"])


def _scout_campaign(persona: str) -> str:
    return str(PROFILES[persona]["campaignId"])


def _call(
    field: str,
    caller: Optional[str],
    *,
    mutation: Optional[Dict[str, Any]] = None,
    arguments: Optional[Dict[str, Any]] = None,
) -> Any:
    return dispatch_unit_event(unit_operation_event(field, caller, input=mutation, arguments=arguments), None)


def _ok(payload: Any) -> Dict[str, Any]:
    failed = isinstance(payload, dict) and payload.get("__isError")
    assert not failed, f"expected a success payload, got {payload!r}"
    return payload


def _idem(key: Optional[str]) -> Dict[str, Any]:
    return {"idempotency": {"idempotencyKey": key}}


def _version(expected: int) -> Dict[str, Any]:
    return {"version": {"expectedVersion": expected}}


def _refusal(payload: Any, code: str) -> str:
    return str(assert_is_error(payload, code).get("message") or "")


def _upsert(
    caller: Optional[str] = "Avery",
    *,
    event_id: str = EVENT,
    slot_id: Optional[str] = None,
    slot_version: Optional[Any] = None,
    start_at: Any = FIRST_START,
    end_at: Any = FIRST_END,
    capacity: Any = 4,
    label: Optional[str] = "Morning door",
    version: int = 1,
    key: Optional[str] = "slot-1",
    **extras: Any,
) -> Any:
    payload: Dict[str, Any] = {
        "showAndSellId": event_id,
        "startAt": start_at,
        "endAt": end_at,
        "capacity": capacity,
        **_version(version),
        **_idem(key),
    }
    if slot_id is not None:
        payload["slotId"] = slot_id
    if slot_version is not None:
        payload["slotVersion"] = {"expectedVersion": slot_version}
    if label is not None:
        payload["label"] = label
    payload.update(extras)
    return _call(UPSERT_SLOT_FIELD, caller, mutation=payload)


def _delete(
    caller: Optional[str] = "Avery",
    *,
    event_id: str = EVENT,
    slot_id: Any = "slot-1",
    version: int = 1,
    key: Optional[str] = "delete-1",
) -> Any:
    payload: Dict[str, Any] = {
        "showAndSellId": event_id,
        "slotId": slot_id,
        **_version(version),
        **_idem(key),
    }
    return _call(DELETE_SLOT_FIELD, caller, mutation=payload)


def _admin_answer(event_id: str = EVENT) -> Dict[str, Any]:
    return _ok(_call(SHOW_AND_SELL_FIELD, "Avery", arguments={"showAndSellId": event_id}))


def _event_item(
    event_id: str = EVENT,
    *,
    unit_id: str = PACK_3149,
    unit_campaign_id: str = CAMPAIGN,
    start_at: str = EVENT_START,
    end_at: str = EVENT_END,
    status: str = ssm.STATUS_SCHEDULED,
    version: int = 1,
) -> Dict[str, Any]:
    fields: Dict[str, Any] = {
        "show_and_sell_id": event_id,
        "unit_id": unit_id,
        "unit_campaign_id": unit_campaign_id,
        "location_name": LOCATION,
        "start_at": start_at,
        "end_at": end_at,
        "created_by_account_id": "ACCOUNT#avery-fixture",
        "now_iso": start_at,
        "version": version,
    }
    item = ssm.build_show_and_sell_item(**fields)
    item[ssm.STATUS_ATTRIBUTE] = status
    if status == ssm.STATUS_FINALIZED:
        item[ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE] = f"FIN#{event_id}"
    return item


def _seed_event(show_and_sells_table: Any, event_id: str = EVENT, **overrides: Any) -> str:
    show_and_sells_table.put_item(Item=_event_item(event_id, **overrides))
    return event_id


def _seed_slot(
    show_and_sells_table: Any,
    event_id: str = EVENT,
    slot_id: str = "slot-1",
    *,
    start_at: str = FIRST_START,
    end_at: str = FIRST_END,
    capacity: int = 4,
    active: int = 0,
    version: int = 1,
    label: Optional[str] = "Morning door",
    **stored_overrides: Any,
) -> Dict[str, Any]:
    item = ssm.build_show_and_sell_slot_item(
        event=_event_item(event_id),
        slot_id=slot_id,
        start_at=start_at,
        end_at=end_at,
        capacity=capacity,
        active_signup_count=active,
        version=version,
        label=label,
        now_iso=EVENT_START,
    )
    item.update(stored_overrides)
    show_and_sells_table.put_item(Item=item)
    return item


def _seed_signup(
    show_and_sells_table: Any,
    event_id: str = EVENT,
    slot_id: str = "slot-1",
    *,
    persona: str = "Devon",
    profile_id: Optional[str] = None,
    campaign_id: Optional[str] = None,
    status: str = ssm.SIGNUP_ACTIVE,
    version: int = 1,
) -> Dict[str, Any]:
    item = ssm.build_show_and_sell_signup_item(
        event=_event_item(event_id),
        slot_id=slot_id,
        profile_id=profile_id or _profile(persona),
        campaign_id=campaign_id or _scout_campaign(persona),
        signed_up_by_account_id=f"ACCOUNT#{persona.lower()}-fixture",
        now_iso=EVENT_START,
        status=status,
        version=version,
    )
    show_and_sells_table.put_item(Item=item)
    return item


def _seed_commitment(
    unit_campaigns_table: Any,
    event_id: str = EVENT,
    slot_id: str = "slot-1",
    *,
    persona: str = "Devon",
    profile_id: Optional[str] = None,
    start_at: str = FIRST_START,
    end_at: str = FIRST_END,
    unit_campaign_id: str = CAMPAIGN,
    status: str = ssm.SIGNUP_ACTIVE,
    version: int = 1,
) -> Dict[str, Any]:
    item = ssm.build_scout_commitment_item(
        profile_id=profile_id or _profile(persona),
        unit_campaign_id=unit_campaign_id,
        show_and_sell_id=event_id,
        slot_id=slot_id,
        start_at=start_at,
        end_at=end_at,
        now_iso=EVENT_START,
        version=version,
        status=status,
    )
    unit_campaigns_table.put_item(Item=item)
    return item


def _seed_guard(
    unit_campaigns_table: Any,
    *,
    persona: str = "Devon",
    profile_id: Optional[str] = None,
    version: int = 3,
) -> Dict[str, Any]:
    item = ssm.build_commitment_guard_item(
        profile_id=profile_id or _profile(persona), commitment_version=version, now_iso=EVENT_START
    )
    unit_campaigns_table.put_item(Item=item)
    return item


def _signed_up_board(
    world: Dict[str, Any],
    *slots: tuple[str, str, str],
    personas: Sequence[str] = ("Devon",),
    commitments: bool = True,
) -> None:
    unit_campaigns = world["unit_campaigns"]
    for slot_id, start_at, end_at in slots:
        _seed_slot(world["show_and_sells"], slot_id=slot_id, start_at=start_at, end_at=end_at, active=len(personas))
        for persona in personas:
            _seed_signup(world["show_and_sells"], slot_id=slot_id, persona=persona)
            if commitments:
                _seed_commitment(unit_campaigns, slot_id=slot_id, persona=persona, start_at=start_at, end_at=end_at)
                _seed_guard(unit_campaigns, persona=persona)


def _partition(show_and_sells_table: Any, event_id: str) -> List[Dict[str, Any]]:
    return list(
        show_and_sells_table.query(
            KeyConditionExpression="#pk = :pk",
            ExpressionAttributeNames={"#pk": "pk"},
            ExpressionAttributeValues={":pk": ssm.show_and_sell_pk(event_id)},
        )["Items"]
    )


def _slot_rows(show_and_sells_table: Any, event_id: str = EVENT) -> List[Dict[str, Any]]:
    return [row for row in _partition(show_and_sells_table, event_id) if row.get("entityType") == ssm.ENTITY_TYPE_SLOT]


def _stored_slot(show_and_sells_table: Any, event_id: str = EVENT, slot_id: str = "slot-1") -> Optional[Dict[str, Any]]:
    found = show_and_sells_table.get_item(Key=ssm.slot_key(event_id, slot_id))
    item = found.get("Item")
    return dict(item) if item else None


def _stored(show_and_sells_table: Any, event_id: str = EVENT) -> Dict[str, Any]:
    return dict(show_and_sells_table.get_item(Key=ssm.event_metadata_key(event_id))["Item"])


def _marker_rows(show_and_sells_table: Any) -> List[Dict[str, Any]]:
    return [row for row in show_and_sells_table.scan()["Items"] if str(row.get("sk", "")).startswith("IDEM#")]


def _commitment_rows(unit_campaigns_table: Any, *, persona: str = "Devon") -> List[Dict[str, Any]]:
    return [
        dict(row)
        for row in unit_campaigns_table.query(
            KeyConditionExpression="#pk = :pk AND begins_with(#sk, :prefix)",
            ExpressionAttributeNames={"#pk": "pk", "#sk": "sk"},
            ExpressionAttributeValues={":pk": ssm.commitment_pk(_profile(persona)), ":prefix": "COMMITMENT#"},
        )["Items"]
        if str(row.get("sk", "")) != ssm.COMMITMENT_GUARD_SK
    ]


def _guard_version(unit_campaigns_table: Any, *, persona: str = "Devon") -> Optional[int]:
    found = unit_campaigns_table.get_item(Key=ssm.commitment_guard_key(_profile(persona)))
    item = found.get("Item")
    return None if not item else int(item[ssm.COMMITMENT_VERSION_ATTRIBUTE])


def _guard_row(unit_campaigns_table: Any, *, persona: str = "Devon") -> Dict[str, Any]:
    found = unit_campaigns_table.get_item(Key=ssm.commitment_guard_key(_profile(persona)))
    return dict(found["Item"])


def _overlapping_pairs(rows: Sequence[Mapping[str, Any]]) -> List[tuple[str, str]]:
    return [
        (str(left[ssm.START_AT_ATTRIBUTE]), str(right[ssm.START_AT_ATTRIBUTE]))
        for left in rows
        for right in rows
        if str(left["sk"]) < str(right["sk"])
        and ssm.intervals_overlap(
            str(left[ssm.START_AT_ATTRIBUTE]),
            str(left[ssm.END_AT_ATTRIBUTE]),
            str(right[ssm.START_AT_ATTRIBUTE]),
            str(right[ssm.END_AT_ATTRIBUTE]),
        )
    ]


def _frozen_scout_board(
    monkeypatch: pytest.MonkeyPatch,
    *,
    persona: str = "Devon",
    commitments: Sequence[Mapping[str, Any]],
    guard: Optional[Mapping[str, Any]],
) -> None:
    rows = [dict(row) for row in commitments]
    guard_snapshot = None if guard is None else dict(guard)
    profile_id = _profile(persona)

    def _commitment_rows(read_profile: str, show_and_sell_id: Optional[str] = None) -> List[Dict[str, Any]]:
        assert read_profile == profile_id, "only the frozen Scout's partition is stubbed"
        if show_and_sell_id is None:
            return [dict(row) for row in rows]
        return [
            row
            for row in (dict(row) for row in rows)
            if str(row.get(ssm.SHOW_AND_SELL_ID_ATTRIBUTE)) == show_and_sell_id
        ]

    def _guard(read_profile: str) -> Optional[Dict[str, Any]]:
        assert read_profile == profile_id, "only the frozen Scout's guard is stubbed"
        return None if guard_snapshot is None else dict(guard_snapshot)

    monkeypatch.setattr(ssm, "commitment_rows", _commitment_rows)
    monkeypatch.setattr(ssm, "read_commitment_guard", _guard)


@pytest.fixture
def world(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    show_and_sells_table: Any,
) -> Dict[str, Any]:
    seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    _seed_event(show_and_sells_table)
    _seed_event(show_and_sells_table, OTHER_EVENT, unit_id=OTHER_UNIT, unit_campaign_id=OTHER_CAMPAIGN)
    return {
        "show_and_sells": show_and_sells_table,
        "unit_campaigns": unit_campaigns_table,
    }


@pytest.mark.parametrize(
    ("minutes", "capacity"),
    [(90, 1), (120, 7), (180, 100)],
)
def test_slot_m_01_01_a_90_120_or_180_minute_slot_is_created_with_the_capacity_offered(
    world: Dict[str, Any], minutes: int, capacity: int
) -> None:
    start = _at(1)
    end = (datetime.fromisoformat(start) + timedelta(minutes=minutes)).isoformat()

    answer = _ok(_upsert(start_at=start, end_at=end, capacity=capacity, key=f"slot-{minutes}"))
    assert set(answer) == SLOT_FIELDS, f"the answer is the SDL ``ShowAndSellSlot``: {sorted(answer)}"
    assert answer["startAt"] == start and answer["endAt"] == end
    assert answer["capacity"] == capacity
    assert answer[ssm.ACTIVE_SIGNUP_COUNT_ATTRIBUTE] == 0, "a created slot counts nobody yet"
    assert answer["version"] == 1

    stored = _stored_slot(world["show_and_sells"], slot_id=answer["slotId"])
    assert stored is not None
    assert (
        datetime.fromisoformat(stored[ssm.END_AT_ATTRIBUTE]) - datetime.fromisoformat(stored[ssm.START_AT_ATTRIBUTE])
    ).seconds == minutes * 60
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 2
    assert len(_marker_rows(world["show_and_sells"])) == 1, "the marker rides the same transaction"


def test_slot_m_01_01_a_slot_may_take_the_whole_event_or_touch_either_end(world: Dict[str, Any]) -> None:
    whole = _ok(_upsert(start_at=EVENT_START, end_at=EVENT_END, capacity=1, key="whole"))
    assert whole["startAt"] == EVENT_START and whole["endAt"] == EVENT_END

    edge = _ok(_upsert(start_at=_at(11.5), end_at=EVENT_END, key="edge", version=2))
    assert edge["endAt"] == EVENT_END


def test_the_server_mints_the_slot_id_and_two_creates_are_two_slots(world: Dict[str, Any]) -> None:
    first = _ok(_upsert(key="create-a"))
    second = _ok(_upsert(start_at=_at(2), end_at=_at(4), key="create-b", version=2))
    assert first["slotId"] != second["slotId"]
    assert len({first["slotId"], second["slotId"]}) == 2
    assert [row["slotId"] for row in _slot_rows(world["show_and_sells"])] == sorted([first["slotId"], second["slotId"]])
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 3


def test_a_label_is_written_as_offered_and_an_omitted_label_stores_none(world: Dict[str, Any]) -> None:
    answer = _ok(_upsert(label="Ring 3 drive", key="labelled"))
    assert answer["label"] == "Ring 3 drive"

    unlabelled = _ok(_upsert(slot_id=answer["slotId"], slot_version=1, label=None, version=2, key="unlabelled"))
    assert unlabelled["label"] is None
    assert (
        ssm.LABEL_ATTRIBUTE not in _stored_slot(world["show_and_sells"], slot_id=answer["slotId"])
        or _stored_slot(world["show_and_sells"], slot_id=answer["slotId"])[ssm.LABEL_ATTRIBUTE] is None
    )


def test_slot_m_01_01_an_edit_moves_the_interval_capacity_and_label_and_both_versions(
    world: Dict[str, Any],
) -> None:
    created = _ok(_upsert(key="create-1"))
    slot_id = created["slotId"]

    edited = _ok(
        _upsert(
            slot_id=slot_id,
            slot_version=1,
            start_at=_at(4),
            end_at=_at(6),
            capacity=6,
            label="Afternoon door",
            version=2,
            key="edit-1",
        )
    )
    assert edited["version"] == 2
    assert edited["capacity"] == 6
    assert edited["label"] == "Afternoon door"
    assert edited["startAt"] == _at(4)
    assert edited["createdAt"] == created["createdAt"], "an edit re-dates nothing but ``updatedAt``"

    stored = _stored_slot(world["show_and_sells"], slot_id=slot_id)
    assert stored is not None
    assert stored[ssm.VERSION_ATTRIBUTE] == 2
    assert stored[ssm.CREATED_AT_ATTRIBUTE] == created["createdAt"]
    assert len(_slot_rows(world["show_and_sells"])) == 1, "an edit writes the one row it addressed"
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 3


@pytest.mark.parametrize(
    ("start_at", "end_at", "phrase"),
    [
        (OUTSIDE_BEFORE, _at(2), "starts before the event starts"),
        (_at(2), OUTSIDE_AFTER, "ends after the event ends"),
    ],
)
def test_slot_m_01_02_a_slot_outside_the_event_interval_is_refused_and_writes_nothing(
    world: Dict[str, Any], start_at: str, end_at: str, phrase: str
) -> None:
    refused = assert_is_error(_upsert(start_at=start_at, end_at=end_at), "INVALID_INPUT")
    assert phrase in str(refused.get("message") or ""), refused

    assert _slot_rows(world["show_and_sells"]) == [], "a refused slot write writes no row"
    assert _marker_rows(world["show_and_sells"]) == [], "and leaves no marker behind"
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1


def test_a_slot_interval_that_does_not_run_forward_is_refused(world: Dict[str, Any]) -> None:
    assert_is_error(_upsert(start_at=_at(5), end_at=_at(5)), "INVALID_INPUT")
    assert_is_error(_upsert(start_at=_at(6), end_at=_at(4)), "INVALID_INPUT")
    assert _slot_rows(world["show_and_sells"]) == []


@pytest.mark.parametrize("capacity", [0, 101, "4"])
def test_capacity_outside_one_to_one_hundred_is_refused(world: Dict[str, Any], capacity: Any) -> None:
    assert_is_error(_upsert(capacity=capacity), "INVALID_INPUT")
    assert _slot_rows(world["show_and_sells"]) == []


def test_slot_m_01_02_the_twentieth_slot_is_written_and_the_twenty_first_is_not(
    world: Dict[str, Any],
) -> None:
    for index in range(ssm.MAX_SLOTS_PER_EVENT):
        offset = 0.5 + index * 0.25
        _ok(_upsert(start_at=_at(offset), end_at=_at(offset + 0.25), key=f"fill-{index}", version=index + 1))
    assert len(_slot_rows(world["show_and_sells"])) == ssm.MAX_SLOTS_PER_EVENT

    message = _refusal(
        _upsert(start_at=_at(11), end_at=EVENT_END, key="one-too-many", version=ssm.MAX_SLOTS_PER_EVENT + 1),
        "CONFLICT",
    )
    assert "already has 20 slots" in message and "at most 20" in message, message
    assert len(_slot_rows(world["show_and_sells"])) == ssm.MAX_SLOTS_PER_EVENT


def test_slot_m_01_02_capacity_cannot_drop_below_the_active_signups_a_slot_holds(
    world: Dict[str, Any],
) -> None:
    _signed_up_board(world, ("slot-1", FIRST_START, FIRST_END), personas=("Devon", "Emery"))

    message = _refusal(_upsert(slot_id="slot-1", slot_version=1, capacity=1, version=1), "CONFLICT")
    assert "holds 2 active signup(s)" in message and "capacity cannot drop below" in message, message

    stored = _stored_slot(world["show_and_sells"])
    assert stored is not None
    assert stored[ssm.CAPACITY_ATTRIBUTE] == 4 and stored[ssm.VERSION_ATTRIBUTE] == 1
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1
    assert _marker_rows(world["show_and_sells"]) == []
    signups = [
        row for row in _partition(world["show_and_sells"], EVENT) if row.get("entityType") == ssm.ENTITY_TYPE_SIGNUP
    ]
    assert len(signups) == 2 and all(row[ssm.STATUS_ATTRIBUTE] == ssm.SIGNUP_ACTIVE for row in signups)


def test_a_capacity_shrink_that_a_signup_raced_is_refused_by_the_write_condition(
    world: Dict[str, Any],
) -> None:
    _seed_slot(world["show_and_sells"], capacity=5, active=4)

    refused = assert_is_error(_upsert(slot_id="slot-1", slot_version=1, capacity=3), "CONFLICT")
    assert "changed underneath this request" in str(refused.get("message") or "")

    stored = _stored_slot(world["show_and_sells"])
    assert stored is not None
    assert stored[ssm.CAPACITY_ATTRIBUTE] == 5
    assert stored[ssm.VERSION_ATTRIBUTE] == 1
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1
    assert _marker_rows(world["show_and_sells"]) == []


def test_slot_m_01_02_a_time_move_onto_a_sibling_slot_of_the_same_scout_is_refused(
    world: Dict[str, Any],
) -> None:
    _signed_up_board(
        world,
        ("slot-1", _at(1), _at(3)),
        ("slot-2", _at(5), _at(7)),
    )

    message = _refusal(
        _upsert(slot_id="slot-1", slot_version=1, start_at=_at(5), end_at=_at(7), version=1),
        "CONFLICT",
    )
    assert "overlap slot slot-2" in message, message
    assert _profile("Devon") in message, "the refusal names the Scout who is already there"

    for slot_id in ("slot-1", "slot-2"):
        stored = _stored_slot(world["show_and_sells"], slot_id=slot_id)
        assert stored is not None and stored[ssm.VERSION_ATTRIBUTE] == 1
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1
    assert len(_commitment_rows(world["unit_campaigns"])) == 2, "the signups keep the interval they were made for"


def test_slot_m_01_02_a_time_move_onto_another_show_and_sell_s_commitment_is_refused(
    world: Dict[str, Any],
) -> None:
    _seed_slot(world["show_and_sells"], start_at=_at(1), end_at=_at(3))
    _seed_signup(world["show_and_sells"], slot_id="slot-1")
    _seed_commitment(world["unit_campaigns"], slot_id="slot-1", start_at=_at(1), end_at=_at(3))
    _seed_commitment(
        world["unit_campaigns"],
        OTHER_EVENT,
        "slot-elsewhere",
        start_at=_at(5),
        end_at=_at(7),
        unit_campaign_id=OTHER_CAMPAIGN,
    )
    _seed_guard(world["unit_campaigns"])

    refused = assert_is_error(
        _upsert(slot_id="slot-1", slot_version=1, start_at=_at(5), end_at=_at(7), version=1),
        "CONFLICT",
    )
    assert OTHER_EVENT in str(refused.get("message") or ""), refused
    assert len(_commitment_rows(world["unit_campaigns"])) == 2, "the refusal moves no projection"
    assert _guard_version(world["unit_campaigns"]) == 3


def test_a_time_move_next_to_a_sibling_slot_stays_legal(world: Dict[str, Any]) -> None:
    _signed_up_board(
        world,
        ("slot-1", _at(1), _at(3)),
        ("slot-2", _at(3), _at(5)),
    )

    answer = _ok(_upsert(slot_id="slot-1", slot_version=1, start_at=_at(5), end_at=_at(7), version=1))
    assert answer["startAt"] == _at(5)

    projections = _commitment_rows(world["unit_campaigns"])
    assert len(projections) == 2, "the sibling's projection is not this slot's to move"
    assert [row[ssm.START_AT_ATTRIBUTE] for row in projections] == [_at(3), _at(5)], "only slot-1's projection moved"
    assert projections[1]["sk"] == ssm.commitment_sk(_at(5), CAMPAIGN, "slot-1")
    assert _guard_version(world["unit_campaigns"]) == 4, "the Scout whose commitment moved has a new guard"


def test_a_move_re_commits_only_this_event_s_projection_and_leaves_the_scout_s_other_one(
    world: Dict[str, Any],
) -> None:
    _seed_slot(world["show_and_sells"], start_at=_at(1), end_at=_at(3))
    _seed_signup(world["show_and_sells"], slot_id="slot-1")
    _seed_commitment(world["unit_campaigns"], slot_id="slot-1", start_at=_at(1), end_at=_at(3))
    _seed_commitment(
        world["unit_campaigns"],
        OTHER_EVENT,
        "slot-elsewhere",
        start_at=_at(-4),
        end_at=_at(-2),
        unit_campaign_id=OTHER_CAMPAIGN,
    )
    _seed_guard(world["unit_campaigns"])

    _ok(_upsert(slot_id="slot-1", slot_version=1, start_at=_at(5), end_at=_at(7)))

    projections = _commitment_rows(world["unit_campaigns"])
    assert len(projections) == 2
    assert projections[0]["sk"] == ssm.commitment_sk(_at(-4), OTHER_CAMPAIGN, "slot-elsewhere")
    assert projections[0][ssm.SHOW_AND_SELL_ID_ATTRIBUTE] == OTHER_EVENT
    assert projections[1]["sk"] == ssm.commitment_sk(_at(5), CAMPAIGN, "slot-1"), "this event's projection moved"
    assert _guard_version(world["unit_campaigns"]) == 4


def test_a_moved_slot_carries_its_signups_commitment_to_the_new_interval(
    world: Dict[str, Any],
) -> None:
    _signed_up_board(world, ("slot-1", _at(1), _at(3)), personas=("Devon", "Emery"))

    _ok(_upsert(slot_id="slot-1", slot_version=1, start_at=_at(5), end_at=_at(7), version=1))

    unit_campaigns = world["unit_campaigns"]
    for persona in ("Devon", "Emery"):
        projections = _commitment_rows(unit_campaigns, persona=persona)
        assert len(projections) == 1, "the old interval is gone, not left beside the new one"
        moved = projections[0]
        assert moved[ssm.START_AT_ATTRIBUTE] == _at(5) and moved[ssm.END_AT_ATTRIBUTE] == _at(7)
        assert moved["sk"] == ssm.commitment_sk(_at(5), CAMPAIGN, "slot-1")
        assert moved[ssm.VERSION_ATTRIBUTE] == 1, (
            "the projection's version is its source signup's, and the signup did not move"
        )
        assert _guard_version(unit_campaigns, persona=persona) == 4, "a moved commitment is a commitment change"
    signup = world["show_and_sells"].get_item(
        Key={"pk": ssm.show_and_sell_pk(EVENT), "sk": ssm.signup_sk("slot-1", _profile("Devon"))}
    )["Item"]
    assert signup[ssm.VERSION_ATTRIBUTE] == 1, "the signup row itself is untouched by its slot moving"


def test_a_slot_edit_that_moves_no_time_writes_no_commitment_and_bumps_no_guard(
    world: Dict[str, Any],
) -> None:
    _signed_up_board(world, ("slot-1", _at(1), _at(3)))

    _ok(_upsert(slot_id="slot-1", slot_version=1, start_at=_at(1), end_at=_at(3), capacity=9, key="cap-only"))

    projections = _commitment_rows(world["unit_campaigns"])
    assert [row[ssm.START_AT_ATTRIBUTE] for row in projections] == [_at(1)]
    assert projections[0]["sk"] == ssm.commitment_sk(_at(1), CAMPAIGN, "slot-1")
    assert _guard_version(world["unit_campaigns"]) == 3


def test_a_signup_with_no_projection_refuses_the_move_and_writes_nothing(world: Dict[str, Any]) -> None:
    _signed_up_board(world, ("slot-1", _at(1), _at(3)), commitments=False)

    refusal = _refusal(_upsert(slot_id="slot-1", slot_version=1, start_at=_at(5), end_at=_at(7), version=1), "CONFLICT")
    assert "no ACTIVE commitment row" in refusal, refusal

    slot = _stored_slot(world["show_and_sells"])
    assert slot is not None, "the slot row survives a refused move"
    assert slot[ssm.START_AT_ATTRIBUTE] == _at(1) and slot[ssm.END_AT_ATTRIBUTE] == _at(3)
    assert slot[ssm.VERSION_ATTRIBUTE] == 1, "a refused edit does not touch the slot's version"
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1, "nor the event's"
    assert _commitment_rows(world["unit_campaigns"]) == []
    assert _guard_version(world["unit_campaigns"]) is None
    assert _marker_rows(world["show_and_sells"]) == [], "a refusal leaves no receipt"


def test_a_move_for_a_scout_with_no_guard_row_is_refused_before_anything_is_staged(
    world: Dict[str, Any],
) -> None:
    _signed_up_board(world, ("slot-1", _at(1), _at(3)))
    world["unit_campaigns"].delete_item(Key=ssm.commitment_guard_key(_profile("Devon")))

    refusal = _refusal(_upsert(slot_id="slot-1", slot_version=1, start_at=_at(5), end_at=_at(7), version=1), "CONFLICT")
    assert "no commitment guard row" in refusal, refusal

    slot = _stored_slot(world["show_and_sells"])
    assert slot is not None and slot[ssm.VERSION_ATTRIBUTE] == 1
    assert slot[ssm.START_AT_ATTRIBUTE] == _at(1)
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1
    projections = _commitment_rows(world["unit_campaigns"])
    assert len(projections) == 1 and projections[0][ssm.START_AT_ATTRIBUTE] == _at(1)
    assert _guard_version(world["unit_campaigns"]) is None
    assert _marker_rows(world["show_and_sells"]) == []


def test_two_slot_moves_on_two_events_for_one_scout_commit_one_at_a_time(
    world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    shows, unit_campaigns = world["show_and_sells"], world["unit_campaigns"]
    _seed_slot(shows, EVENT, "slot-1", start_at=_at(1), end_at=_at(3), active=1)
    _seed_signup(shows, EVENT, "slot-1")
    _seed_commitment(unit_campaigns, EVENT, "slot-1", start_at=_at(1), end_at=_at(3))
    _seed_slot(shows, OTHER_EVENT, "slot-9", start_at=_at(8), end_at=_at(10), capacity=1, active=1)
    _seed_signup(shows, OTHER_EVENT, "slot-9")
    _seed_commitment(
        unit_campaigns,
        OTHER_EVENT,
        "slot-9",
        start_at=_at(8),
        end_at=_at(10),
        unit_campaign_id=OTHER_CAMPAIGN,
    )
    _seed_guard(unit_campaigns)

    read_commitments = [dict(row) for row in _commitment_rows(unit_campaigns)]
    read_guard = _guard_row(unit_campaigns)

    first = _ok(_upsert(slot_id="slot-1", slot_version=1, start_at=_at(5), end_at=_at(7), key="move-a"))
    assert first["startAt"] == _at(5)

    _frozen_scout_board(monkeypatch, commitments=read_commitments, guard=read_guard)
    refusal = _refusal(
        _upsert(
            "Avery",
            event_id=OTHER_EVENT,
            slot_id="slot-9",
            slot_version=1,
            start_at=_at(6),
            end_at=_at(7.5),
            capacity=1,
            version=1,
            key="move-b",
        ),
        "CONFLICT",
    )
    assert "changed underneath this request" in refusal, refusal

    stale_board = _stored_slot(shows, OTHER_EVENT, "slot-9")
    assert stale_board is not None
    assert stale_board[ssm.START_AT_ATTRIBUTE] == _at(8) and stale_board[ssm.END_AT_ATTRIBUTE] == _at(10)
    assert stale_board[ssm.VERSION_ATTRIBUTE] == 1, "the loser moved no slot row"
    assert _stored(shows, OTHER_EVENT)[ssm.VERSION_ATTRIBUTE] == 1, "nor the other event's version"
    assert _stored_slot(shows, EVENT, "slot-1")[ssm.START_AT_ATTRIBUTE] == _at(5), "the winner stands"
    projections = _commitment_rows(unit_campaigns)
    assert sorted(str(row[ssm.START_AT_ATTRIBUTE]) for row in projections) == sorted([_at(5), _at(8)])
    assert _overlapping_pairs(projections) == [], "the loser's overlap never landed"
    assert _guard_version(unit_campaigns) == 4, "only the winning move advanced the guard"
    assert len(_marker_rows(shows)) == 1, "the loser wrote no receipt"


def test_a_slot_move_does_not_commit_over_a_signup_written_after_it_read(
    world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    shows, unit_campaigns = world["show_and_sells"], world["unit_campaigns"]
    _seed_slot(shows, EVENT, "slot-1", start_at=_at(1), end_at=_at(3), active=1)
    _seed_signup(shows, EVENT, "slot-1")
    _seed_commitment(unit_campaigns, EVENT, "slot-1", start_at=_at(1), end_at=_at(3))
    _seed_guard(unit_campaigns)

    read_commitments = [dict(row) for row in _commitment_rows(unit_campaigns)]
    read_guard = _guard_row(unit_campaigns)

    _seed_slot(shows, OTHER_EVENT, "slot-9", start_at=_at(5), end_at=_at(7), capacity=1, active=1)
    _seed_signup(shows, OTHER_EVENT, "slot-9")
    _seed_commitment(
        unit_campaigns,
        OTHER_EVENT,
        "slot-9",
        start_at=_at(5),
        end_at=_at(7),
        unit_campaign_id=OTHER_CAMPAIGN,
    )
    _seed_guard(unit_campaigns, version=4)

    _frozen_scout_board(monkeypatch, commitments=read_commitments, guard=read_guard)
    refusal = _refusal(
        _upsert(slot_id="slot-1", slot_version=1, start_at=_at(5), end_at=_at(7), key="move-a"), "CONFLICT"
    )
    assert "changed underneath this request" in refusal, refusal

    moved = _stored_slot(shows, EVENT, "slot-1")
    assert moved is not None
    assert moved[ssm.START_AT_ATTRIBUTE] == _at(1) and moved[ssm.VERSION_ATTRIBUTE] == 1
    assert _stored(shows, EVENT)[ssm.VERSION_ATTRIBUTE] == 1
    projections = _commitment_rows(unit_campaigns)
    assert sorted(str(row[ssm.START_AT_ATTRIBUTE]) for row in projections) == sorted([_at(1), _at(5)])
    assert _overlapping_pairs(projections) == [], "the Scout the signup just placed keeps her one booth"
    assert _guard_version(unit_campaigns) == 4, "the signup's bump is the version the move failed against"
    assert _marker_rows(shows) == [], "a refused move leaves no receipt"


def test_a_time_move_with_more_signups_than_one_transaction_can_hold_is_refused_first(
    world: Dict[str, Any],
) -> None:
    scouts = [f"PROFILE#prof-move-{index:02d}-fixture" for index in range(30)]
    _seed_slot(world["show_and_sells"], capacity=len(scouts), active=len(scouts))
    for scout in scouts:
        _seed_signup(world["show_and_sells"], profile_id=scout)
        _seed_commitment(world["unit_campaigns"], profile_id=scout)
        _seed_guard(world["unit_campaigns"], profile_id=scout)

    message = _refusal(
        _upsert(slot_id="slot-1", slot_version=1, start_at=_at(5), end_at=_at(7), capacity=len(scouts)), "CONFLICT"
    )
    assert f"has {len(scouts)} active signup(s)" in message, message
    assert f"({MAX_TRANSACTION_ACTIONS} writes)" in message, message

    stored = _stored_slot(world["show_and_sells"])
    assert stored is not None and stored[ssm.START_AT_ATTRIBUTE] == FIRST_START
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1
    assert _marker_rows(world["show_and_sells"]) == []


def test_slot_m_01_03_only_an_admin_of_the_event_s_own_unit_may_write_its_slots(
    world: Dict[str, Any],
) -> None:
    for persona in ("Blake", "Riley", "Devon", "Taylor"):
        assert_is_error(_upsert(caller=persona), "NOT_FOUND")
    assert_is_error(_upsert(caller=None), "UNAUTHORIZED")
    assert_is_error(_delete(caller="Taylor"), "NOT_FOUND")
    assert_is_error(_delete(caller=None), "UNAUTHORIZED")

    assert _slot_rows(world["show_and_sells"]) == []
    assert _marker_rows(world["show_and_sells"]) == []


def test_slot_m_01_03_only_a_slot_of_the_named_event_is_reachable(world: Dict[str, Any]) -> None:
    _seed_slot(world["show_and_sells"], OTHER_EVENT)

    assert_is_error(_upsert(slot_id="slot-1", slot_version=1), "NOT_FOUND")
    assert _stored_slot(world["show_and_sells"], OTHER_EVENT) is not None, "the other event's row is untouched"

    assert_is_error(_delete(slot_id="slot-1"), "NOT_FOUND")
    assert _stored_slot(world["show_and_sells"], OTHER_EVENT) is not None
    assert _admin_answer()["slots"] == [], "this event's board is still empty"


def test_ver_01_a_slot_write_holding_a_stale_event_version_writes_nothing(
    world: Dict[str, Any],
) -> None:
    message = _refusal(_upsert(version=2), "CONFLICT")
    assert message == "This event was updated elsewhere. Refresh and try again.", message
    assert _refusal(_upsert(slot_id="slot-1", slot_version=1), "NOT_FOUND"), (
        "the event's guard is checked before the slot row is read, so a matching event "
        "version and an unknown slot answer the same thing an unknown event does"
    )

    assert _slot_rows(world["show_and_sells"]) == []
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1


def test_ver_01_a_slot_edit_holding_a_stale_slot_version_writes_nothing(
    world: Dict[str, Any],
) -> None:
    created = _ok(_upsert(key="create-1"))
    slot_id = created["slotId"]

    message = _refusal(_upsert(slot_id=slot_id, slot_version=0, version=2), "CONFLICT")
    assert message == "This slot was updated elsewhere. Refresh and try again.", message

    stored = _stored_slot(world["show_and_sells"], slot_id=slot_id)
    assert stored is not None and stored[ssm.VERSION_ATTRIBUTE] == 1
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 2, "the create's bump is all the event moved"


def test_two_slot_edits_planned_from_one_read_commit_one_at_a_time(world: Dict[str, Any]) -> None:
    first = _ok(_upsert(key="admin-a"))
    second = assert_is_error(_upsert(slot_id=first["slotId"], slot_version=1, capacity=9, key="admin-b"), "CONFLICT")
    assert str(second.get("message") or "") == "This event was updated elsewhere. Refresh and try again."

    assert len(_slot_rows(world["show_and_sells"])) == 1
    assert _stored_slot(world["show_and_sells"], slot_id=first["slotId"]) is not None


def test_an_update_must_name_the_slot_version_it_read(world: Dict[str, Any]) -> None:
    _seed_slot(world["show_and_sells"])

    missing = assert_is_error(_upsert(slot_id="slot-1"), "INVALID_INPUT")
    assert "slotVersion" in str(missing.get("message") or "")
    assert_is_error(_upsert(slot_version=1), "INVALID_INPUT")
    assert_is_error(_upsert(slot_version={"expectedVersion": "two"}), "INVALID_INPUT")
    assert _stored_slot(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1


def test_a_slot_write_requires_its_idempotency_and_version_envelopes(world: Dict[str, Any]) -> None:
    assert_is_error(_upsert(key=None), "INVALID_INPUT")
    payload = {"showAndSellId": EVENT, "startAt": FIRST_START, "endAt": FIRST_END, "capacity": 4, **_idem("k")}
    assert_is_error(_call(UPSERT_SLOT_FIELD, "Avery", mutation=payload), "INVALID_INPUT")
    assert _slot_rows(world["show_and_sells"]) == []


def test_slot_m_01_03_a_retry_replays_the_slot_and_writes_nothing_more(world: Dict[str, Any]) -> None:
    first = _ok(_upsert(key="create-1"))
    again = _ok(_upsert(key="create-1"))
    assert again == first, "a replay answers the original slot, not a fresh read of a moved board"

    assert len(_slot_rows(world["show_and_sells"])) == 1
    assert len(_marker_rows(world["show_and_sells"])) == 1, "the retry wrote no second marker"
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 2

    mismatch = assert_is_error(_upsert(key="create-1", capacity=9), "INVALID_INPUT")
    assert "idempotencyKey" in str(mismatch.get("message") or "")
    assert len(_slot_rows(world["show_and_sells"])) == 1


def test_a_retry_of_an_edited_slot_replays_the_edited_row(world: Dict[str, Any]) -> None:
    created = _ok(_upsert(key="create-1"))
    edited = _ok(_upsert(slot_id=created["slotId"], slot_version=1, capacity=6, version=2, key="edit-1"))
    again = _ok(_upsert(slot_id=created["slotId"], slot_version=1, capacity=6, version=2, key="edit-1"))
    assert again == edited
    assert again["capacity"] == 6
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 3


def test_slots_stop_being_writable_when_the_event_stops_being_scheduled(world: Dict[str, Any]) -> None:
    _seed_slot(world["show_and_sells"])

    _ok(_upsert(slot_id="slot-1", slot_version=1, capacity=9, key="scheduled"))

    for state in (ssm.STATUS_CANCELLED, ssm.STATUS_FINALIZED, ssm.STATUS_REOPENED):
        event_id = _seed_event(world["show_and_sells"], event_id=f"SSE#{state.lower()}", status=state)
        message = _refusal(_upsert(event_id=event_id, key=f"state-{state}"), "CONFLICT")
        assert "only be changed while the event is scheduled" in message, message
        assert _slot_rows(world["show_and_sells"], event_id) == [], f"a {state} event gains no slot"

    started = _seed_event(world["show_and_sells"], event_id="SSE#running", start_at=_shift(-2), end_at=_shift(2))
    assert _refusal(_upsert(event_id=started, key="state-running"), "CONFLICT"), (
        "ACTIVE is a clock state, not a stored one"
    )
    ended = _seed_event(world["show_and_sells"], event_id="SSE#over", start_at=_shift(-4), end_at=_shift(-1))
    assert_is_error(_delete(event_id=ended, key="state-over-delete"), "CONFLICT")

    assert len(_slot_rows(world["show_and_sells"])) == 1, "the board on the SCHEDULED event is the only one written"


def test_slot_m_02_01_an_admin_deletes_an_unused_slot_by_parent_and_id(world: Dict[str, Any]) -> None:
    created = _ok(_upsert(key="create-1"))
    slot_id = created["slotId"]

    assert _delete(slot_id=slot_id, version=2) is True

    assert _stored_slot(world["show_and_sells"], slot_id=slot_id) is None
    assert _slot_rows(world["show_and_sells"]) == []
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 3, "the board's version moved with the delete"
    assert len(_marker_rows(world["show_and_sells"])) == 2, "each mutation carries its own marker"
    assert _admin_answer()["slots"] == [], "the administrative read answers the board that exists"


def test_a_deleted_slot_frees_a_place_on_a_full_board(world: Dict[str, Any]) -> None:
    for index in range(ssm.MAX_SLOTS_PER_EVENT):
        offset = 0.5 + index * 0.25
        answer = _ok(_upsert(start_at=_at(offset), end_at=_at(offset + 0.25), key=f"fill-{index}", version=index + 1))
        if index == 0:
            spare = answer["slotId"]
    assert len(_slot_rows(world["show_and_sells"])) == ssm.MAX_SLOTS_PER_EVENT

    _delete(slot_id=spare, version=ssm.MAX_SLOTS_PER_EVENT + 1)
    assert len(_slot_rows(world["show_and_sells"])) == ssm.MAX_SLOTS_PER_EVENT - 1

    _ok(_upsert(start_at=_at(11.5), end_at=EVENT_END, key="refilled", version=ssm.MAX_SLOTS_PER_EVENT + 2))
    assert len(_slot_rows(world["show_and_sells"])) == ssm.MAX_SLOTS_PER_EVENT


def test_a_delete_needs_no_slot_version_and_moves_no_other_row(world: Dict[str, Any]) -> None:
    created = _ok(_upsert(key="create-1"))
    _seed_slot(world["show_and_sells"], slot_id="slot-2", start_at=_at(4), end_at=_at(6), version=4)

    assert _delete(slot_id=created["slotId"], version=2) is True
    kept = _stored_slot(world["show_and_sells"], slot_id="slot-2")
    assert kept is not None and kept[ssm.VERSION_ATTRIBUTE] == 4, "the other slot row is not this delete's to move"
    assert [row[ssm.SLOT_ID_ATTRIBUTE] for row in _slot_rows(world["show_and_sells"])] == ["slot-2"]


def test_slot_m_02_02_a_slot_holding_an_active_signup_is_not_deleted(world: Dict[str, Any]) -> None:
    _signed_up_board(world, ("slot-1", _at(1), _at(3)), personas=("Devon", "Emery"))

    message = _refusal(_delete(), "CONFLICT")
    assert "This slot has 2 active signup(s)" in message, message

    stored = _stored_slot(world["show_and_sells"])
    assert stored is not None
    assert stored[ssm.ACTIVE_SIGNUP_COUNT_ATTRIBUTE] == 2 and stored[ssm.VERSION_ATTRIBUTE] == 1
    signups = [
        row for row in _partition(world["show_and_sells"], EVENT) if row.get("entityType") == ssm.ENTITY_TYPE_SIGNUP
    ]
    assert len(signups) == 2 and all(row[ssm.STATUS_ATTRIBUTE] == ssm.SIGNUP_ACTIVE for row in signups)
    for persona in ("Devon", "Emery"):
        assert len(_commitment_rows(world["unit_campaigns"], persona=persona)) == 1, "nobody's commitment was released"
        assert _guard_version(world["unit_campaigns"], persona=persona) == 3, "and no guard moved"
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1
    assert _marker_rows(world["show_and_sells"]) == []


def test_a_cancelled_signup_is_history_and_does_not_hold_the_slot(world: Dict[str, Any]) -> None:
    _seed_slot(world["show_and_sells"], active=0)
    _seed_signup(world["show_and_sells"], status=ssm.SIGNUP_CANCELLED)

    assert _delete() is True
    assert _stored_slot(world["show_and_sells"]) is None
    history = [
        row for row in _partition(world["show_and_sells"], EVENT) if row.get("entityType") == ssm.ENTITY_TYPE_SIGNUP
    ]
    assert len(history) == 1, "the signup history is not this delete's to remove"


def test_the_zero_counter_condition_rides_the_delete_when_the_counter_moved_after_the_read(
    world: Dict[str, Any],
) -> None:
    _seed_slot(world["show_and_sells"], active=1)

    message = _refusal(_delete(), "CONFLICT")
    assert "changed underneath this request" in message, message

    stored = _stored_slot(world["show_and_sells"])
    assert stored is not None and stored[ssm.ACTIVE_SIGNUP_COUNT_ATTRIBUTE] == 1, "the slot was not deleted"
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 1, "and the event version did not move"
    assert _marker_rows(world["show_and_sells"]) == []


def test_ver_01_a_stale_event_version_deletes_nothing(world: Dict[str, Any]) -> None:
    created = _ok(_upsert(key="create-1"))

    message = _refusal(_delete(slot_id=created["slotId"], version=1), "CONFLICT")
    assert message == "This event was updated elsewhere. Refresh and try again.", message

    assert _stored_slot(world["show_and_sells"], slot_id=created["slotId"]) is not None
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 2


def test_idem_a_delete_retry_replays_true_and_deletes_nothing_more(world: Dict[str, Any]) -> None:
    _ok(_upsert(key="create-1"))
    _seed_slot(world["show_and_sells"], slot_id="slot-2", start_at=_at(4), end_at=_at(6))

    assert _delete(slot_id="slot-2", key="delete-1", version=2) is True
    assert _delete(slot_id="slot-2", key="delete-1", version=2) is True, (
        "the retry replays, it does not re-check the version"
    )

    assert len(_marker_rows(world["show_and_sells"])) == 2, "the retry wrote no second marker"
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 3

    mismatch = assert_is_error(_delete(slot_id="slot-2", key="delete-1", version=9), "INVALID_INPUT")
    assert "idempotencyKey" in str(mismatch.get("message") or "")


def test_a_delete_names_the_parent_the_slot_and_its_envelopes(world: Dict[str, Any]) -> None:
    created = _ok(_upsert(key="create-1"))

    assert_is_error(_delete(slot_id=None), "INVALID_INPUT")
    assert_is_error(_delete(key=None), "INVALID_INPUT")
    payload = {"showAndSellId": EVENT, "slotId": "slot-1", **_idem("k")}
    assert_is_error(_call(DELETE_SLOT_FIELD, "Avery", mutation=payload), "INVALID_INPUT")

    assert _stored_slot(world["show_and_sells"], slot_id=created["slotId"]) is not None
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 2


def test_a_board_read_after_a_write_answers_the_slots_that_exist(world: Dict[str, Any]) -> None:
    morning = _ok(_upsert(start_at=_at(1), end_at=_at(3), key="morning"))
    afternoon = _ok(_upsert(start_at=_at(5), end_at=_at(7), capacity=2, key="afternoon", version=2))

    board = _admin_answer()["slots"]
    assert [row["slotId"] for row in board] == [morning["slotId"], afternoon["slotId"]]
    assert [row["startAt"] for row in board] == [_at(1), _at(5)]
    assert {row["capacity"] for row in board} == {4, 2}
    assert all(row["version"] == 1 and row[ssm.ACTIVE_SIGNUP_COUNT_ATTRIBUTE] == 0 for row in board)

    _delete(slot_id=afternoon["slotId"], version=3)
    assert [row["slotId"] for row in _admin_answer()["slots"]] == [morning["slotId"]]


def test_a_version_number_that_is_not_a_number_is_refused_as_input(world: Dict[str, Any]) -> None:
    for value in (True, {"x": 1}, [], "two", Decimal("NaN")):
        assert_is_error(_upsert(version=value), "INVALID_INPUT")
    assert _ok(_upsert(version="1", key="numeric-string"))["version"] == 1
    assert _stored(world["show_and_sells"])[ssm.VERSION_ATTRIBUTE] == 2


def test_replayed_slot_execute_returns_committed_result(world: Dict[str, Any], monkeypatch: Any) -> None:
    from src.utils.mutations import IdempotentMutationRunner, MutationOutcome

    slot = _ok(_upsert(start_at=_at(1), end_at=_at(3), key="slot-seed"))
    sentinel = {"slotId": "slot-committed"}
    monkeypatch.setattr(
        IdempotentMutationRunner,
        "execute",
        lambda *args, **kwargs: MutationOutcome(replayed=True, result=sentinel),
    )
    assert _ok(_upsert(start_at=_at(5), end_at=_at(7), version=2, key="slot-u-replay")) == sentinel
    monkeypatch.setattr(
        IdempotentMutationRunner,
        "execute",
        lambda *args, **kwargs: MutationOutcome(replayed=True, result=True),
    )
    assert _delete(slot_id=slot["slotId"], version=2) is True
