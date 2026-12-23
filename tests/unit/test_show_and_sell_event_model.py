from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List

import pytest

from src.utils import inventory_models as inv
from src.utils import show_and_sell_models as ssm
from src.utils.errors import AppError
from src.utils.mutations import wire_item, wire_value

EVENT_ID = "SSE#model-event"
OTHER_EVENT_ID = "SSE#model-other"
UNIT = "unit-pack-3149-aurora"
CAMPAIGN = "uc-pack-3149-fall-2026"
PROFILE = "PROFILE#prof-devon-fixture"
CAMPAIGN_SCOUT = "CAMPAIGN#camp-devon-fixture"
PRODUCT = "CATALOG#fixture-default#prod-1"
OTHER_PRODUCT = "CATALOG#fixture-default#prod-2"
ACTOR = "ACCOUNT#admin-fixture"

START = "2026-11-07T08:00:00+00:00"
END = "2026-11-07T13:00:00+00:00"
BEFORE = "2026-11-07T07:00:00+00:00"
DURING = "2026-11-07T10:00:00+00:00"
AFTER = "2026-11-07T14:00:00+00:00"


def _event_row(event_id: str = EVENT_ID, **overrides: Any) -> Dict[str, Any]:
    fields: Dict[str, Any] = {
        "show_and_sell_id": event_id,
        "unit_id": UNIT,
        "unit_campaign_id": CAMPAIGN,
        "location_name": "Aurora fire station lot",
        "start_at": START,
        "end_at": END,
        "created_by_account_id": ACTOR,
        "now_iso": BEFORE,
    }
    fields.update(overrides)
    return ssm.build_show_and_sell_item(**fields)


def _stored_row(status: str, **overrides: Any) -> Dict[str, Any]:
    row = dict(_event_row())
    row[ssm.STATUS_ATTRIBUTE] = status
    row.update(overrides)
    return row


def _slot_row(
    slot_id: str = "slot-1",
    *,
    event_id: str = EVENT_ID,
    status: str = ssm.SIGNUP_ACTIVE,
    active: int = 1,
    capacity: int = 4,
    version: int = 1,
) -> Dict[str, Any]:
    return {
        "pk": ssm.show_and_sell_pk(event_id),
        "sk": ssm.slot_sk(slot_id),
        "entityType": ssm.ENTITY_TYPE_SLOT,
        ssm.SHOW_AND_SELL_ID_ATTRIBUTE: event_id,
        ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE: CAMPAIGN,
        ssm.SLOT_ID_ATTRIBUTE: slot_id,
        ssm.LABEL_ATTRIBUTE: f"Slot {slot_id}",
        ssm.START_AT_ATTRIBUTE: START,
        ssm.END_AT_ATTRIBUTE: END,
        ssm.STATUS_ATTRIBUTE: status,
        ssm.CAPACITY_ATTRIBUTE: capacity,
        ssm.ACTIVE_SIGNUP_COUNT_ATTRIBUTE: active,
        ssm.VERSION_ATTRIBUTE: version,
        ssm.CREATED_AT_ATTRIBUTE: BEFORE,
        ssm.UPDATED_AT_ATTRIBUTE: BEFORE,
    }


def _signup_row(
    slot_id: str = "slot-1",
    *,
    profile_id: str = PROFILE,
    event_id: str = EVENT_ID,
    status: str = ssm.SIGNUP_ACTIVE,
    actual_minutes: int = 0,
    version: int = 1,
) -> Dict[str, Any]:
    return {
        "pk": ssm.show_and_sell_pk(event_id),
        "sk": ssm.signup_sk(slot_id, profile_id),
        "entityType": ssm.ENTITY_TYPE_SIGNUP,
        ssm.SHOW_AND_SELL_ID_ATTRIBUTE: event_id,
        ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE: CAMPAIGN,
        ssm.CAMPAIGN_ID_ATTRIBUTE: CAMPAIGN_SCOUT,
        ssm.PROFILE_ID_ATTRIBUTE: profile_id,
        ssm.SLOT_ID_ATTRIBUTE: slot_id,
        ssm.STATUS_ATTRIBUTE: status,
        ssm.ACTUAL_MINUTES_ATTRIBUTE: actual_minutes,
        ssm.SIGNED_UP_BY_ATTRIBUTE: ACTOR,
        ssm.CONFIRMED_BY_ATTRIBUTE: None,
        ssm.CONFIRMED_AT_ATTRIBUTE: None,
        ssm.VERSION_ATTRIBUTE: version,
        ssm.CREATED_AT_ATTRIBUTE: BEFORE,
        ssm.UPDATED_AT_ATTRIBUTE: BEFORE,
    }


def _commitment_row(
    slot_id: str = "slot-1",
    *,
    profile_id: str = PROFILE,
    event_id: str = EVENT_ID,
    status: str = ssm.SIGNUP_ACTIVE,
    version: int = 1,
) -> Dict[str, Any]:
    return {
        "pk": ssm.commitment_pk(profile_id),
        "sk": ssm.commitment_sk(START, CAMPAIGN, slot_id),
        "entityType": "ShowAndSellCommitment",
        ssm.SHOW_AND_SELL_ID_ATTRIBUTE: event_id,
        ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE: CAMPAIGN,
        ssm.SLOT_ID_ATTRIBUTE: slot_id,
        ssm.STATUS_ATTRIBUTE: status,
        ssm.START_AT_ATTRIBUTE: START,
        ssm.END_AT_ATTRIBUTE: END,
        ssm.VERSION_ATTRIBUTE: version,
        ssm.UPDATED_AT_ATTRIBUTE: BEFORE,
    }


def _allocation_row(
    product_id: str = PRODUCT,
    *,
    event_id: str = EVENT_ID,
    status: str = inv.ALLOCATION_OPEN,
    allocated: int = 10,
    sold: int = 0,
    released: int = 0,
    remaining: int = 10,
    version: int = 1,
) -> Dict[str, Any]:
    return {
        **ssm.event_allocation_key(CAMPAIGN, product_id, event_id),
        "entityType": inv.ALLOCATION_ENTITY_TYPE,
        ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE: CAMPAIGN,
        inv.PRODUCT_ID_ATTRIBUTE: product_id,
        ssm.SHOW_AND_SELL_ID_ATTRIBUTE: event_id,
        ssm.START_AT_ATTRIBUTE: START,
        ssm.END_AT_ATTRIBUTE: END,
        ssm.STATUS_ATTRIBUTE: status,
        inv.ALLOCATED_QTY: allocated,
        inv.SOLD_QTY: sold,
        inv.RELEASED_QTY: released,
        inv.REMAINING_QTY: remaining,
        ssm.VERSION_ATTRIBUTE: version,
        ssm.CREATED_AT_ATTRIBUTE: BEFORE,
        ssm.UPDATED_AT_ATTRIBUTE: BEFORE,
    }


def _iso(days: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def test_event_keys_are_the_documented_partition_and_sort_key() -> None:
    assert ssm.show_and_sell_pk(EVENT_ID) == f"SHOW_AND_SELL#{EVENT_ID}"
    assert ssm.event_metadata_key(EVENT_ID) == {"pk": f"SHOW_AND_SELL#{EVENT_ID}", "sk": "METADATA"}
    assert ssm.slot_sk("slot-1") == "SLOT#slot-1"
    assert ssm.slot_key(EVENT_ID, "slot-1") == {
        "pk": f"SHOW_AND_SELL#{EVENT_ID}",
        "sk": "SLOT#slot-1",
    }
    assert ssm.signup_sk("slot-1", PROFILE) == f"SIGNUP#slot-1#{PROFILE}"
    assert ssm.commitment_sk(START, CAMPAIGN, "slot-1").startswith("COMMITMENT#")
    assert ssm.commitment_key(PROFILE, START, CAMPAIGN, "slot-1") == {
        "pk": ssm.commitment_pk(PROFILE),
        "sk": ssm.commitment_sk(START, CAMPAIGN, "slot-1"),
    }
    assert ssm.commitment_guard_key(PROFILE)["sk"] == ssm.COMMITMENT_GUARD_SK


def test_allocation_key_sits_in_the_same_partition_as_the_balance_it_competes_with() -> None:
    key = ssm.event_allocation_key(CAMPAIGN, PRODUCT, EVENT_ID)
    assert key["pk"] == inv.inventory_pk(CAMPAIGN)
    assert key["sk"] == inv.allocation_sk(PRODUCT, EVENT_ID)


def test_new_ids_are_unique_and_uuid_shaped() -> None:
    first, second = ssm.new_show_and_sell_id(), ssm.new_show_and_sell_id()
    assert first != second
    assert len(first.split("-")) == 5


@pytest.mark.parametrize("value", ["SSE#fixture-morning", "plain-id", "a#b##c".replace("##", "#-")])
def test_event_ids_are_accepted_in_the_shapes_this_application_spells_them(value: str) -> None:
    assert ssm.normalize_event_id(value) == value


@pytest.mark.parametrize("value", ["", "   ", None, 7])
def test_an_empty_event_id_is_refused(value: Any) -> None:
    with pytest.raises(AppError) as raised:
        ssm.normalize_event_id(value)
    assert raised.value.error_code is ssm.ErrorCode.INVALID_INPUT


@pytest.mark.parametrize("value", ["#lead", "trail#", "a##b"])
def test_an_empty_key_segment_is_refused_because_two_rows_would_share_one_key(value: str) -> None:
    with pytest.raises(AppError):
        ssm.normalize_event_id(value)


def test_location_and_address_carry_the_api_contract_limits() -> None:
    assert ssm.normalize_location_name("  Aurora lot  ") == "Aurora lot"
    assert ssm.normalize_address(None) is None
    assert ssm.normalize_address("12 Main St") == "12 Main St"
    with pytest.raises(AppError):
        ssm.normalize_location_name("   ")
    with pytest.raises(AppError):
        ssm.normalize_location_name("x" * (ssm.MAX_LOCATION_NAME_LENGTH + 1))
    with pytest.raises(AppError):
        ssm.normalize_address("x" * (ssm.MAX_ADDRESS_LENGTH + 1))


def test_cancellation_reason_is_required_and_capped_like_every_other_reason() -> None:
    assert ssm.normalize_cancellation_reason("  storm warning  ") == "storm warning"
    assert len(ssm.normalize_cancellation_reason("x" * ssm.MAX_REASON_LENGTH)) == ssm.MAX_REASON_LENGTH
    for rejected in (None, "", "   ", 5, "x" * (ssm.MAX_REASON_LENGTH + 1)):
        with pytest.raises(AppError):
            ssm.normalize_cancellation_reason(rejected)


def test_moments_are_canonicalized_to_one_utc_spelling_so_sort_keys_compare_as_instants() -> None:
    assert ssm.normalize_moment is inv.normalize_moment
    for raw, expected in (
        ("2026-11-07T01:00:00Z", "2026-11-07T01:00:00+00:00"),
        ("2026-11-07T01:00:00+00:00", "2026-11-07T01:00:00+00:00"),
        ("2026-11-07T01:00:00.123456Z", "2026-11-07T01:00:00.123456+00:00"),
        ("2026-11-07T01:00:00.5+00:00", "2026-11-07T01:00:00.500000+00:00"),
        ("2026-11-07T01:00:00-07:00", "2026-11-07T08:00:00+00:00"),
    ):
        assert ssm.normalize_moment(raw, "startAt") == expected
        assert inv.normalize_moment(raw, "startAt") == expected
    for rejected in (
        None,
        "",
        "  ",
        "2026-11-07T08:00:00",
        "2026-11-07 08:00:00+00:00",
        "2026-11-07T08:00:00z",
        "2026-11-07T08:00+00:00",
        "2026-11-07T08:00:00+05",
        "2026-02-30T08:00:00Z",
        "yesterday",
        1_700_000_000,
    ):
        with pytest.raises(AppError):
            ssm.normalize_moment(rejected, "startAt")
        with pytest.raises(AppError):
            inv.normalize_moment(rejected, "startAt")


def test_the_interval_is_validated_once_and_only_order_is_enforced() -> None:
    assert ssm.normalize_interval(START, END) == (START, END)
    assert ssm.normalize_interval(START, "2026-11-07T08:41:00+00:00") == (START, "2026-11-07T08:41:00+00:00")
    for start_at, end_at in ((START, START), (END, START), (None, END), (START, None)):
        with pytest.raises(AppError):
            ssm.normalize_interval(start_at, end_at)


def test_split_and_we_owe_defaults_are_the_product_defaults() -> None:
    assert ssm.normalize_split_method(None) == ssm.DEFAULT_SPLIT_METHOD
    assert ssm.normalize_split_method("TIME_WORKED") == "TIME_WORKED"
    assert ssm.normalize_we_owe_enabled(None) is False
    assert ssm.normalize_we_owe_enabled(True) is True
    with pytest.raises(AppError):
        ssm.normalize_split_method("SPLIT_BY_ALLOCATION")
    with pytest.raises(AppError):
        ssm.normalize_we_owe_enabled("yes")


def test_status_names_are_the_six_states_of_section_9_1_and_nothing_else() -> None:
    assert ssm.normalize_event_status("cancelled") == "CANCELLED"
    assert ssm.EVENT_STATUSES == {
        "SCHEDULED",
        "ACTIVE",
        "ENDED",
        "REOPENED",
        "FINALIZED",
        "CANCELLED",
    }
    assert ssm.DERIVED_STATUSES == {"SCHEDULED", "ACTIVE", "ENDED"}
    with pytest.raises(AppError):
        ssm.normalize_event_status("ABANDONED")


def test_product_ids_are_cumulative_and_never_capped_but_never_repeated() -> None:
    many = [f"CATALOG#c#prod-{index}" for index in range(500)]
    assert len(ssm.normalize_product_ids(many)) == 500
    assert ssm.normalize_product_ids(None) == []
    assert ssm.normalize_product_ids([PRODUCT, PRODUCT, OTHER_PRODUCT]) == [PRODUCT, OTHER_PRODUCT]
    with pytest.raises(AppError):
        ssm.normalize_product_ids(PRODUCT)
    with pytest.raises(AppError):
        ssm.normalize_product_ids([PRODUCT, ""])


def test_merging_products_keeps_older_entries_first_and_never_drops_one() -> None:
    merged = ssm.merge_product_ids([PRODUCT], [OTHER_PRODUCT, PRODUCT])
    assert merged == [PRODUCT, OTHER_PRODUCT]
    assert ssm.merge_product_ids(None, [PRODUCT]) == [PRODUCT]
    assert ssm.merge_product_ids([PRODUCT], []) == [PRODUCT]


def test_versions_are_positive_integers_and_a_bool_is_never_a_version() -> None:
    assert ssm.normalize_required_version(3) == 3
    assert ssm.normalize_required_version(Decimal("4")) == 4
    for rejected in (None, 0, -1, True, "3", Decimal("0")):
        with pytest.raises(AppError):
            ssm.normalize_required_version(rejected)


def test_the_created_row_carries_every_section_5_10_field_and_nothing_else() -> None:
    item = _event_row(address="12 Main St")
    assert item["pk"] == f"SHOW_AND_SELL#{EVENT_ID}"
    assert item["sk"] == "METADATA"
    assert item["entityType"] == ssm.ENTITY_TYPE_EVENT
    assert item[ssm.UNIT_ID_ATTRIBUTE] == UNIT
    assert item[ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE] == CAMPAIGN
    assert item[ssm.STATUS_ATTRIBUTE] == "SCHEDULED"
    assert item[ssm.SPLIT_METHOD_ATTRIBUTE] == ssm.DEFAULT_SPLIT_METHOD
    assert item[ssm.WE_OWE_ENABLED_ATTRIBUTE] is False
    assert item[ssm.PRODUCT_IDS_ATTRIBUTE] == []
    assert item[ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE] is None
    assert item[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE] is None
    assert item[ssm.VERSION_ATTRIBUTE] == 1
    assert item[ssm.CREATED_AT_ATTRIBUTE] == item[ssm.UPDATED_AT_ATTRIBUTE] == BEFORE
    assert item[ssm.CREATED_BY_ATTRIBUTE] == ACTOR
    assert item[ssm.CANCELLED_BY_ATTRIBUTE] is None
    assert item[ssm.CANCELLED_AT_ATTRIBUTE] is None
    assert item[ssm.CANCELLATION_REASON_ATTRIBUTE] is None
    assert set(item) <= set(ssm.EVENT_ROW_ATTRIBUTES)
    assert set(ssm.EVENT_ROW_ATTRIBUTES) - set(item) == {
        ssm.ROUNDING_DRAFT_ATTRIBUTE,
        ssm.ALLOCATION_DRAFT_ATTRIBUTE,
    }, (
        "the two draft maps are admin inputs a later write supplies — the cents-rounding draft is "
        "Wave 5's, the stock-assignment draft is §3.2.3's reopened path — and every other §5.10 "
        "field lands at create"
    )


def test_an_omitted_address_stays_off_the_row_rather_than_becoming_an_empty_one() -> None:
    assert ssm.ADDRESS_ATTRIBUTE not in _event_row()
    assert _event_row(address="12 Main St")[ssm.ADDRESS_ATTRIBUTE] == "12 Main St"


def test_overlap_is_never_a_reason_to_refuse_an_event_interval() -> None:
    first = _event_row()
    second = _event_row(OTHER_EVENT_ID)
    assert first[ssm.START_AT_ATTRIBUTE] == second[ssm.START_AT_ATTRIBUTE]
    assert ssm.intervals_overlap(first[ssm.START_AT_ATTRIBUTE], first[ssm.END_AT_ATTRIBUTE], START, END) is True
    assert ssm.intervals_overlap(START, END, END, "2026-11-07T15:00:00+00:00") is False
    assert ssm.intervals_overlap(START, END, "2026-11-07T07:00:00+00:00", START) is False
    assert ssm.intervals_overlap(START, END, "2026-11-07T09:00:00+00:00", "2026-11-07T09:30:00+00:00") is True


def test_an_empty_product_list_is_a_legal_event_not_a_placeholder() -> None:
    item = _event_row()
    assert item[ssm.PRODUCT_IDS_ATTRIBUTE] == []
    assert ssm.event_invariant_violations(item) == []


def test_the_interval_and_state_and_shape_invariants_are_each_named() -> None:
    broken = dict(_event_row())
    broken[ssm.END_AT_ATTRIBUTE] = START
    assert "endAt must be after startAt" in ssm._interval_violations(broken)
    missing = dict(_event_row())
    missing.pop(ssm.START_AT_ATTRIBUTE)
    assert "both startAt and endAt are required" in ssm._interval_violations(missing)

    assert "a FINALIZED event requires approvedFinalizationId" in ssm._state_violations(
        _stored_row(ssm.STATUS_FINALIZED)
    )
    reopened = _stored_row(ssm.STATUS_REOPENED, **{ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE: "FIN#1"})
    assert "a REOPENED event must have approvedFinalizationId cleared" in ssm._state_violations(reopened)
    assert "a CANCELLED event requires cancellationReason and its audit" in ssm._state_violations(
        _stored_row(ssm.STATUS_CANCELLED)
    )
    unknown = dict(_event_row())
    unknown[ssm.STATUS_ATTRIBUTE] = "ABANDONED"
    assert ssm._state_violations(unknown) != []

    for stored in (ssm.STATUS_ACTIVE, ssm.STATUS_ENDED):
        problems = ssm._state_violations(_stored_row(stored))
        assert any(stored in problem for problem in problems), f"{stored} must never be stored"
    assert ssm.NEVER_STORED_STATUSES == frozenset({ssm.STATUS_ACTIVE, ssm.STATUS_ENDED})

    repeated = dict(_event_row())
    repeated[ssm.PRODUCT_IDS_ATTRIBUTE] = [PRODUCT, PRODUCT]
    assert "productIds must not repeat a product" in ssm._row_shape_violations(repeated)
    not_a_list = dict(_event_row())
    not_a_list[ssm.PRODUCT_IDS_ATTRIBUTE] = PRODUCT
    assert "productIds must be a list" in ssm._row_shape_violations(not_a_list)
    extra = dict(_event_row())
    extra["surprise"] = "not in the model"
    assert "attributes the model leaves out: surprise" in ssm._row_shape_violations(extra)


def test_the_state_invariants_are_enforced_where_the_row_is_built() -> None:
    for status in (ssm.STATUS_FINALIZED, ssm.STATUS_CANCELLED, ssm.STATUS_ACTIVE, ssm.STATUS_ENDED):
        with pytest.raises(AppError):
            _event_row(status=status)
    finalized = _stored_row(ssm.STATUS_FINALIZED)
    assert ssm.event_invariant_violations(finalized) == ["a FINALIZED event requires approvedFinalizationId"]
    finalized[ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE] = "FIN#1"
    assert ssm.event_invariant_violations(finalized) == []
    assert ssm.event_invariant_violations(_stored_row(ssm.STATUS_REOPENED)) == []


def test_only_the_four_settings_are_writable_and_a_smuggled_time_is_refused() -> None:
    changes = ssm.writable_changes({"locationName": "New lot", "address": None})
    assert changes == {"locationName": "New lot", "address": None}
    assert ssm.WRITABLE_FIELDS == {"locationName", "address", "splitMethod", "weOweEnabled"}
    for smuggled in ("startAt", "endAt", "status", "version", "productIds", "unitId"):
        with pytest.raises(AppError) as raised:
            ssm.writable_changes({smuggled: "x"})
        assert smuggled in str(raised.value)


def test_the_clock_states_are_derived_from_the_immutable_interval() -> None:
    row = _event_row()
    assert ssm.derive_event_status(row, BEFORE) == "SCHEDULED"
    assert ssm.derive_event_status(row, DURING) == "ACTIVE"
    assert ssm.derive_event_status(row, AFTER) == "ENDED"
    assert ssm.derive_event_status(row, START) == "ACTIVE"
    assert ssm.derive_event_status(row, END) == "ENDED"
    assert ssm.derive_event_status(row) in ssm.DERIVED_STATUSES


def test_a_workflow_state_is_reported_as_written_and_never_derived_away() -> None:
    for stored in (ssm.STATUS_CANCELLED, ssm.STATUS_FINALIZED, ssm.STATUS_REOPENED):
        assert ssm.derive_event_status(_stored_row(stored), AFTER) == stored


def test_the_editable_matrix_matches_api_contract_section_3_5() -> None:
    assert ssm.EDITABLE_STATUSES == {"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"}
    assert ssm.event_is_editable(_event_row(), BEFORE) is True
    assert ssm.require_editable(_event_row(), DURING) == "ACTIVE"
    assert ssm.require_editable(_event_row(), AFTER) == "ENDED"
    assert ssm.require_editable(_stored_row(ssm.STATUS_REOPENED), AFTER) == "REOPENED"
    for stored in (ssm.STATUS_FINALIZED, ssm.STATUS_CANCELLED):
        row = _stored_row(stored)
        with pytest.raises(AppError) as raised:
            ssm.require_editable(row, AFTER)
        assert raised.value.error_code is ssm.ErrorCode.CONFLICT
        assert raised.value.details["status"] == stored


def test_cancellation_needs_both_the_scheduled_state_and_the_clock_before_start() -> None:
    assert ssm.require_cancellable(_event_row(), BEFORE) == "SCHEDULED"
    at_start = dict(_event_row())
    at_start[ssm.STATUS_ATTRIBUTE] = "SCHEDULED"
    for moment, expected in ((START, "ACTIVE"), (DURING, "ACTIVE"), (AFTER, "ENDED")):
        with pytest.raises(AppError) as raised:
            ssm.require_cancellable(at_start, moment)
        assert raised.value.error_code is ssm.ErrorCode.CONFLICT
        assert raised.value.details["status"] == expected
    for stored in (ssm.STATUS_CANCELLED, ssm.STATUS_FINALIZED, ssm.STATUS_REOPENED):
        with pytest.raises(AppError):
            ssm.require_cancellable(_stored_row(stored), BEFORE)
    with pytest.raises(AppError):
        ssm.require_cancellable(_event_row(), AFTER)


def test_an_open_we_owe_obligation_blocks_turning_we_owe_off_and_a_closed_one_does_not() -> None:
    assert ssm.we_owe_disable_blocked([]) is False
    assert ssm.we_owe_disable_blocked([{"status": ssm.WE_OWE_STATUS_CLOSED}]) is False
    assert (
        ssm.we_owe_disable_blocked([{"status": ssm.WE_OWE_STATUS_CLOSED}, {"status": ssm.WE_OWE_STATUS_OPEN}]) is True
    )


@pytest.fixture
def tables_are_ready(show_and_sells_table: Any, inventory_table: Any, unit_campaigns_table: Any) -> Dict[str, Any]:
    return {
        "show_and_sells": show_and_sells_table,
        "inventory": inventory_table,
        "unit_campaigns": unit_campaigns_table,
    }


def test_a_missing_event_reads_as_none_and_as_not_found(tables_are_ready: Dict[str, Any]) -> None:
    assert ssm.read_show_and_sell(EVENT_ID) is None
    with pytest.raises(AppError) as raised:
        ssm.load_show_and_sell_or_not_found(EVENT_ID)
    assert raised.value.error_code is ssm.ErrorCode.NOT_FOUND


def test_an_event_written_by_the_model_reads_back_consistently(tables_are_ready: Dict[str, Any]) -> None:
    tables_are_ready["show_and_sells"].put_item(Item=_event_row())
    assert ssm.load_show_and_sell_or_not_found(EVENT_ID)[ssm.LOCATION_NAME_ATTRIBUTE] == "Aurora fire station lot"


def test_the_campaign_read_finds_events_through_the_index_and_ignores_other_row_kinds(
    tables_are_ready: Dict[str, Any],
) -> None:
    tables_are_ready["show_and_sells"].put_item(
        Item=_event_row(OTHER_EVENT_ID, start_at=END, end_at="2026-11-08T20:00:00+00:00")
    )
    tables_are_ready["show_and_sells"].put_item(Item=_event_row())
    tables_are_ready["show_and_sells"].put_item(Item=_slot_row())
    tables_are_ready["show_and_sells"].put_item(
        Item={"pk": "GARBAGE#orphan", "sk": "METADATA", "unitCampaignId": CAMPAIGN, "startAt": START}
    )
    events = ssm.list_campaign_events(CAMPAIGN)
    assert len(events) == 2, "the slot row and the key-only row are not events"
    starts = [str(row[ssm.START_AT_ATTRIBUTE]) for row in events]
    assert starts == sorted(starts), "a schedule is answered soonest first"
    assert ssm.list_campaign_events("uc-none") == []


def test_allocations_are_found_through_product_ids_not_through_an_index(tables_are_ready: Dict[str, Any]) -> None:
    tables_are_ready["inventory"].put_item(Item=_allocation_row())
    tables_are_ready["inventory"].put_item(Item=_allocation_row(product_id=OTHER_PRODUCT))
    assert ssm.event_allocations(_event_row()) == []
    with_products = _event_row(product_ids=[PRODUCT, OTHER_PRODUCT, "CATALOG#fixture-default#prod-404"])
    found = ssm.event_allocations(with_products)
    assert len(found) == 2, "a product with no allocation row simply contributes nothing"
    assert all(row["entityType"] == inv.ALLOCATION_ENTITY_TYPE for row in found)
    assert len(ssm.open_allocations(with_products)) == 2


def test_closed_allocations_are_not_released_twice(tables_are_ready: Dict[str, Any]) -> None:
    tables_are_ready["inventory"].put_item(Item=_allocation_row(status=inv.ALLOCATION_CANCELLED))
    with_products = _event_row(product_ids=[PRODUCT])
    assert len(ssm.event_allocations(with_products)) == 1
    assert ssm.open_allocations(with_products) == []


def test_slot_and_signup_and_we_owe_rows_come_from_the_event_partition(tables_are_ready: Dict[str, Any]) -> None:
    tables_are_ready["show_and_sells"].put_item(Item=_slot_row())
    tables_are_ready["show_and_sells"].put_item(Item=_slot_row("slot-2", active=0))
    tables_are_ready["show_and_sells"].put_item(Item=_signup_row())
    tables_are_ready["show_and_sells"].put_item(Item=_signup_row("slot-2", status=ssm.SIGNUP_CANCELLED))
    tables_are_ready["show_and_sells"].put_item(
        Item={"pk": ssm.show_and_sell_pk(EVENT_ID), "sk": "WE_OWE#we-1", ssm.STATUS_ATTRIBUTE: ssm.WE_OWE_STATUS_OPEN}
    )
    assert len(ssm.event_slot_rows(EVENT_ID)) == 2
    assert len(ssm.event_signup_rows(EVENT_ID)) == 2
    assert len(ssm.event_we_owe_rows(EVENT_ID)) == 1
    assert [str(row[ssm.SLOT_ID_ATTRIBUTE]) for row in ssm.active_signups(EVENT_ID)] == ["slot-1"]
    assert [str(row[ssm.SLOT_ID_ATTRIBUTE]) for row in ssm.slots_holding_signups(EVENT_ID)] == ["slot-1"]


def test_commitments_are_read_from_the_scout_partition_and_filterable_by_event(
    tables_are_ready: Dict[str, Any],
) -> None:
    tables_are_ready["unit_campaigns"].put_item(Item=_commitment_row())
    tables_are_ready["unit_campaigns"].put_item(Item=_commitment_row("slot-2", event_id=OTHER_EVENT_ID))
    assert len(ssm.commitment_rows(PROFILE)) == 2
    assert [str(row[ssm.SLOT_ID_ATTRIBUTE]) for row in ssm.commitment_rows(PROFILE, EVENT_ID)] == ["slot-1"]
    assert ssm.commitment_rows("PROFILE#prof-none") == []


def test_a_scout_without_a_guard_has_none_and_a_scout_with_one_has_it(tables_are_ready: Dict[str, Any]) -> None:
    assert ssm.read_commitment_guard(PROFILE) is None
    tables_are_ready["unit_campaigns"].put_item(
        Item={"pk": ssm.commitment_pk(PROFILE), "sk": ssm.COMMITMENT_GUARD_SK, "commitmentVersion": 3}
    )
    assert ssm.read_commitment_guard(PROFILE)["commitmentVersion"] == 3


def test_create_is_a_conditional_insert_so_two_creates_of_one_id_cannot_both_land() -> None:
    kind, payload = ssm.put_show_and_sell_action(_event_row())
    assert kind == "Put"
    assert payload["ConditionExpression"] == "attribute_not_exists(#pk) AND attribute_not_exists(#sk)"
    assert payload["Item"]["pk"] == {"S": f"SHOW_AND_SELL#{EVENT_ID}"}
    assert payload["Item"][ssm.WE_OWE_ENABLED_ATTRIBUTE] == {"BOOL": False}
    assert payload["Item"][ssm.PRODUCT_IDS_ATTRIBUTE] == {"L": []}, (
        "a list attribute must stay a list: the shared scalar encoder would store the text '[]'"
    )


def test_an_update_carries_the_read_version_and_the_cleared_address_is_removed_not_emptied() -> None:
    kind, payload = ssm.update_event_settings_action(
        show_and_sell_id=EVENT_ID,
        expected_version=4,
        changes={ssm.ADDRESS_ATTRIBUTE: None, ssm.LOCATION_NAME_ATTRIBUTE: "New lot"},
        updated_by_account_id=ACTOR,
        updated_at=AFTER,
    )
    assert kind == "Update"
    assert "#version = :expectedVersion" in payload["ConditionExpression"]
    assert "#address = :address" in payload["UpdateExpression"]
    assert "#locationName = :locationName" in payload["UpdateExpression"]
    assert payload["ExpressionAttributeValues"][":address"] == {"NULL": True}
    assert payload["ExpressionAttributeValues"][":version"] == {"N": "5"}


def test_cancellation_conditions_on_version_and_on_the_state_it_read() -> None:
    kind, payload = ssm.cancel_event_action(
        show_and_sell_id=EVENT_ID,
        expected_version=2,
        cancelled_by_account_id=ACTOR,
        cancelled_at=AFTER,
        reason="storm warning",
    )
    assert kind == "Update"
    assert "#version = :expectedVersion" in payload["ConditionExpression"]
    assert "#status = :stateCondition" in payload["ConditionExpression"]
    assert payload["ExpressionAttributeValues"][":stateCondition"] == {"S": ssm.STATUS_SCHEDULED}
    assert payload["ExpressionAttributeValues"][f":{ssm.CANCELLATION_REASON_ATTRIBUTE}"] == {"S": "storm warning"}


def test_releasing_an_allocation_moves_its_whole_remainder_and_refuses_a_terminal_state() -> None:
    kind, payload = ssm.cancel_allocation_action(
        allocation=_allocation_row(released=2, remaining=8), released_total=10, updated_at=AFTER
    )
    assert kind == "Update"
    values = payload["ExpressionAttributeValues"]
    assert values[f":{inv.RELEASED_QTY}"] == {"N": "10"}
    assert values[f":{inv.REMAINING_QTY}"] == {"N": "0"}
    assert "#status <> :closedCondition" in payload["ConditionExpression"]
    with pytest.raises(AppError):
        ssm.cancel_allocation_action(
            allocation=_allocation_row(status=inv.ALLOCATION_CANCELLED), released_total=1, updated_at=AFTER
        )


def test_the_release_movement_is_the_only_delta_a_cancellation_moves() -> None:
    kind, payload = ssm.event_release_movement_action(
        event=_event_row(),
        allocation=_allocation_row(),
        released_qty=7,
        actor_account_id=ACTOR,
        occurred_at=AFTER,
        idempotency_key="cancel-1",
    )
    assert kind == "Put"
    item = payload["Item"]
    assert item["movementType"] == {"S": inv.EVENT_RELEASE}
    assert item["assignedDelta"] == {"N": "-7"}
    for unchanged in (
        inv.KERNEL_PHYSICAL_DELTA,
        inv.WITH_SCOUT_DELTA,
        inv.SOLD_POSSESSION_DELTA,
        inv.COUNCIL_ON_ORDER_DELTA,
    ):
        assert item[unchanged] == {"N": "0"}, f"a cancellation must not move {unchanged}"
    assert inv.INVENTORY_VERSION_ATTRIBUTE not in item, "a movement with no balance write names no balance version"


def test_a_release_reports_the_quantity_this_request_moved_not_the_new_total() -> None:
    allocation = _allocation_row(released=1, remaining=7, allocated=10, sold=2)
    _, update = ssm.cancel_allocation_action(allocation=allocation, released_total=8, updated_at=AFTER)
    values = update["ExpressionAttributeValues"]
    assert values[f":{inv.RELEASED_QTY}"] == {"N": "8"}
    assert values[f":{inv.REMAINING_QTY}"] == {"N": "0"}

    _, movement = ssm.event_release_movement_action(
        event=_event_row(),
        allocation=allocation,
        released_qty=7,
        actor_account_id=ACTOR,
        occurred_at=AFTER,
        idempotency_key="cancel-2",
    )
    assert movement["Item"]["assignedDelta"] == {"N": "-7"}


def test_zeroing_a_slot_and_cancelling_a_signup_and_a_commitment_all_condition_on_the_read_version(
    tables_are_ready: Dict[str, Any],
) -> None:
    slot = ssm.zero_slot_counter_action(
        show_and_sell_id=EVENT_ID, slot_id="slot-1", expected_version=3, updated_at=AFTER
    )
    signup = ssm.cancel_signup_action(
        show_and_sell_id=EVENT_ID,
        slot_id="slot-1",
        profile_id=PROFILE,
        expected_version=2,
        new_version=3,
        updated_at=AFTER,
    )
    commitment = ssm.cancel_commitment_action(commitment=_commitment_row(version=2), new_version=3, updated_at=AFTER)
    for kind, payload in (slot, signup, commitment):
        assert kind == "Update"
        assert "#version = :expectedVersion" in payload["ConditionExpression"]
    assert slot[1]["ExpressionAttributeValues"][f":{ssm.ACTIVE_SIGNUP_COUNT_ATTRIBUTE}"] == {"N": "0"}
    assert signup[1]["ExpressionAttributeValues"][f":{ssm.STATUS_ATTRIBUTE}"] == {"S": ssm.SIGNUP_CANCELLED}
    assert commitment[1]["TableName"] == tables_are_ready["unit_campaigns"].table_name
    assert signup[1]["ExpressionAttributeValues"][f":{ssm.VERSION_ATTRIBUTE}"] == {"N": "3"}
    assert commitment[1]["ExpressionAttributeValues"][f":{ssm.VERSION_ATTRIBUTE}"] == {"N": "3"}
    assert "#status <> :cancelledCondition" in commitment[1]["ConditionExpression"]
    assert "#status <> :cancelledCondition" in signup[1]["ConditionExpression"]
    cancelled_commitment = _commitment_row(status=ssm.SIGNUP_CANCELLED)
    with pytest.raises(AppError):
        ssm.cancel_commitment_action(commitment=cancelled_commitment, new_version=3, updated_at=AFTER)
    assert ssm.SIGNUP_TRANSITIONS[ssm.SIGNUP_CANCELLED] == frozenset()
    assert ssm.active_commitments(PROFILE, EVENT_ID) == []


def test_the_commitment_guard_increments_in_the_write_itself() -> None:
    kind, payload = ssm.bump_commitment_guard_action(profile_id=PROFILE, updated_at=AFTER)
    assert kind == "Update"
    assert "#commitmentVersion = #commitmentVersion + :one" in payload["UpdateExpression"]
    assert "attribute_exists(#commitmentVersion)" in payload["ConditionExpression"]
    assert payload["ExpressionAttributeValues"][":one"] == {"N": "1"}


def test_expression_values_stay_scalar_and_row_values_get_the_total_encoder() -> None:
    encoded = wire_item({":a": "text", ":b": 3, ":c": True, ":d": None})
    assert encoded == {":a": {"S": "text"}, ":b": {"N": "3"}, ":c": {"BOOL": True}, ":d": {"NULL": True}}
    assert wire_value(Decimal("3.50")) == {"N": "3.50"}
    assert wire_value([PRODUCT, OTHER_PRODUCT]) == {"L": [{"S": PRODUCT}, {"S": OTHER_PRODUCT}]}
    assert wire_value(("a",)) == {"L": [{"S": "a"}]}
    row = wire_item(_event_row(product_ids=[PRODUCT]))
    assert row[ssm.PRODUCT_IDS_ATTRIBUTE] == {"L": [{"S": PRODUCT}]}
    assert row[ssm.VERSION_ATTRIBUTE] == {"N": "1"}
    assert row[ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE] == {"NULL": True}


def test_the_admin_projection_reports_the_derived_state_and_the_full_audit() -> None:
    row = dict(_event_row(address="12 Main St"))
    row[ssm.STATUS_ATTRIBUTE] = ssm.STATUS_CANCELLED
    row[ssm.CANCELLED_BY_ATTRIBUTE] = ACTOR
    row[ssm.CANCELLED_AT_ATTRIBUTE] = AFTER
    row[ssm.CANCELLATION_REASON_ATTRIBUTE] = "storm warning"
    payload = ssm.event_admin_payload(row, AFTER)
    assert payload[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_CANCELLED
    assert payload[ssm.CANCELLATION_REASON_ATTRIBUTE] == "storm warning"
    assert payload[ssm.VERSION_ATTRIBUTE] == 1
    assert payload[ssm.UNIT_ID_ATTRIBUTE] == UNIT
    assert payload[ssm.ADDRESS_ATTRIBUTE] == "12 Main St"
    assert set(payload) == set(ssm.EVENT_ROW_ATTRIBUTES) - {
        "pk",
        "sk",
        "entityType",
        ssm.SLOT_COUNT_ATTRIBUTE,
        ssm.ROUNDING_DRAFT_ATTRIBUTE,
        ssm.ALLOCATION_DRAFT_ATTRIBUTE,
    }


def test_the_participant_projection_is_the_allowlist_and_carries_no_administrative_field() -> None:
    opportunity = ssm.opportunity_payload(
        _event_row(we_owe_enabled=True),
        timezone_name="America/Denver",
        slots=[_slot_row()],
        signups=[_signup_row()],
        now_iso=BEFORE,
    )
    assert set(opportunity) == {
        ssm.SHOW_AND_SELL_ID_ATTRIBUTE,
        ssm.LOCATION_NAME_ATTRIBUTE,
        ssm.ADDRESS_ATTRIBUTE,
        ssm.START_AT_ATTRIBUTE,
        ssm.END_AT_ATTRIBUTE,
        ssm.STATUS_ATTRIBUTE,
        ssm.SPLIT_METHOD_ATTRIBUTE,
        ssm.WE_OWE_ENABLED_ATTRIBUTE,
        "timezone",
        "eventVersion",
        "slots",
        "mySignups",
    }
    assert opportunity[ssm.STATUS_ATTRIBUTE] == "SCHEDULED"
    assert opportunity["eventVersion"] == 1
    assert opportunity["slots"][0]["openCapacity"] == 3
    assert opportunity["slots"][0]["capacity"] == 4
    assert opportunity["mySignups"][0]["signupVersion"] == 1

    forbidden = {
        ssm.UNIT_ID_ATTRIBUTE,
        ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE,
        ssm.PRODUCT_IDS_ATTRIBUTE,
        ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE,
        ssm.LATEST_FINALIZATION_ID_ATTRIBUTE,
        ssm.VERSION_ATTRIBUTE,
        ssm.CREATED_AT_ATTRIBUTE,
        ssm.UPDATED_AT_ATTRIBUTE,
        ssm.CREATED_BY_ATTRIBUTE,
        ssm.UPDATED_BY_ATTRIBUTE,
        ssm.CANCELLED_BY_ATTRIBUTE,
        ssm.CANCELLED_AT_ATTRIBUTE,
        ssm.CANCELLATION_REASON_ATTRIBUTE,
        "allocations",
        "openCapacity" + "s",
        ssm.SIGNED_UP_BY_ATTRIBUTE,
        ssm.CONFIRMED_BY_ATTRIBUTE,
        ssm.CONFIRMED_AT_ATTRIBUTE,
        inv.ALLOCATED_QTY,
        inv.SOLD_QTY,
        inv.REMAINING_QTY,
        inv.KERNEL_PHYSICAL_QTY,
    }
    surfaces: List[Any] = [
        opportunity,
        *opportunity["slots"],
        *opportunity["mySignups"],
    ]
    assert len(surfaces) == 3, "every nested participant surface has to be checked as a mapping"
    for surface in surfaces:
        for name in forbidden:
            assert name not in surface, f"{name} must never reach a participant surface"
    assert set(opportunity["slots"][0]) == {"slotId", "label", "startAt", "endAt", "capacity", "openCapacity"}
    assert set(opportunity["mySignups"][0]) == {
        "showAndSellId",
        "slotId",
        "status",
        "startAt",
        "endAt",
        "actualMinutes",
        "signupVersion",
    }


def test_the_admin_side_projections_carry_the_counters_and_audit_a_kernel_needs() -> None:
    allocation = ssm.allocation_payload(_allocation_row(sold=3, released=1, remaining=6))
    assert allocation["allocatedQty"] == 10
    assert allocation["soldQty"] == 3
    assert allocation["releasedQty"] == 1
    assert allocation["remainingQty"] == 6
    assert allocation[ssm.STATUS_ATTRIBUTE] == inv.ALLOCATION_OPEN

    slot = ssm.slot_admin_payload(_slot_row(capacity=5, active=2, version=4))
    assert slot[ssm.CAPACITY_ATTRIBUTE] == 5
    assert slot[ssm.ACTIVE_SIGNUP_COUNT_ATTRIBUTE] == 2
    assert slot[ssm.VERSION_ATTRIBUTE] == 4

    signup = ssm.signup_admin_payload(_signup_row(actual_minutes=45, version=2))
    assert signup["actualMinutes"] == 45
    assert signup[ssm.SIGNED_UP_BY_ATTRIBUTE] == ACTOR
    assert signup[ssm.VERSION_ATTRIBUTE] == 2

    with pytest.raises(KeyError):
        ssm._slot_for([_slot_row()], _signup_row(slot_id="slot-nowhere"))

    summary = ssm.signup_summary_payload(_signup_row(actual_minutes=45, version=2), _slot_row())
    assert summary["actualMinutes"] == 45
    assert summary["signupVersion"] == 2
    assert summary[ssm.START_AT_ATTRIBUTE] == START
    assert summary[ssm.END_AT_ATTRIBUTE] == END
    assert ssm.SIGNED_UP_BY_ATTRIBUTE not in summary
    assert ssm.CONFIRMED_BY_ATTRIBUTE not in summary


def test_projections_default_a_missing_counter_to_zero_rather_than_raising() -> None:
    thin = {
        "pk": "x",
        "sk": "y",
        ssm.SHOW_AND_SELL_ID_ATTRIBUTE: EVENT_ID,
        ssm.SLOT_ID_ATTRIBUTE: "slot-9",
        ssm.START_AT_ATTRIBUTE: START,
        ssm.END_AT_ATTRIBUTE: END,
    }
    assert ssm.slot_opportunity_payload(thin)["capacity"] == 0
    assert ssm.slot_opportunity_payload(thin)["openCapacity"] == 0
    assert ssm.ACTIVE_SIGNUP_COUNT_ATTRIBUTE not in ssm.slot_opportunity_payload(thin), (
        "the participant slot view is the SDL allowlist, not the maintained counter"
    )
    assert ssm.signup_summary_payload(thin, thin)["actualMinutes"] == 0
    assert ssm.signup_summary_payload(thin, thin)["signupVersion"] == 1


def test_query_partition_prefix_rows_uses_consistent_read_and_optional_entity_type_filter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: List[tuple[Any, Dict[str, Any]]] = []
    source_rows: List[Dict[str, Any]] = [
        {"pk": "P#1", "sk": "X#1", "entityType": "Want"},
        {"pk": "P#1", "sk": "X#2", "entityType": "Other"},
        {"pk": "P#1", "sk": "X#3"},
    ]

    def fake_query_all_items(table: Any, query_kwargs: Dict[str, Any]) -> List[Dict[str, Any]]:
        calls.append((table, query_kwargs))
        return source_rows

    monkeypatch.setattr(ssm, "query_all_items", fake_query_all_items)
    fake_table = object()

    unfiltered = ssm.query_partition_prefix_rows(fake_table, "P#1", "X#")
    assert unfiltered == source_rows

    filtered = ssm.query_partition_prefix_rows(fake_table, "P#1", "X#", entity_type="Want")
    assert filtered == [{"pk": "P#1", "sk": "X#1", "entityType": "Want"}]
    assert filtered[0] is not source_rows[0]

    assert len(calls) == 2
    for table, query_kwargs in calls:
        assert table is fake_table
        assert query_kwargs == {
            "KeyConditionExpression": "#pk = :pk AND begins_with(#sk, :prefix)",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ExpressionAttributeValues": {":pk": "P#1", ":prefix": "X#"},
            "ConsistentRead": True,
        }


def test_event_sale_and_finalization_prefix_queries_preserve_filtering_and_ordering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.utils import show_and_sell_finalization_models as finalization_models
    from src.utils import show_and_sell_sale_models as sale_models

    seen: List[tuple[str, str, str | None]] = []

    def fake_helper(
        table: Any,
        pk: str,
        sk_prefix: str,
        *,
        entity_type: str | None = None,
    ) -> List[Dict[str, Any]]:
        seen.append((pk, sk_prefix, entity_type))
        if entity_type == sale_models.SALE_ENTITY_TYPE:
            return [{"sk": "SALE#1", "entityType": sale_models.SALE_ENTITY_TYPE}]
        if sk_prefix.startswith(f"{sale_models.sale_sk('sale-1')}#"):
            return [{"revision": 3}, {"revision": 1}, {"revision": 2}]
        if sk_prefix == f"{ssm.WE_OWE_SK_PREFIX}#":
            return [
                {"sk": f"{ssm.WE_OWE_SK_PREFIX}#w1"},
                {"sk": f"{ssm.WE_OWE_SK_PREFIX}#w1{ssm.WE_OWE_FULFILLMENT_SK_MARKER}f1"},
            ]
        if sk_prefix == f"{ssm.COMMITMENT_SK_PREFIX}#":
            return [
                {ssm.SHOW_AND_SELL_ID_ATTRIBUTE: EVENT_ID, "id": "keep"},
                {ssm.SHOW_AND_SELL_ID_ATTRIBUTE: OTHER_EVENT_ID, "id": "drop"},
            ]
        if entity_type == finalization_models.FINALIZATION_ENTITY_TYPE:
            return [
                {"sk": f"{ssm.FINALIZATION_SK_PREFIX}#f1", "entityType": finalization_models.FINALIZATION_ENTITY_TYPE}
            ]
        return []

    monkeypatch.setattr(ssm, "query_partition_prefix_rows", fake_helper)
    monkeypatch.setattr(sale_models, "query_partition_prefix_rows", fake_helper)
    monkeypatch.setattr(finalization_models, "query_partition_prefix_rows", fake_helper)

    assert [row["sk"] for row in ssm.event_we_owe_rows(EVENT_ID)] == [f"{ssm.WE_OWE_SK_PREFIX}#w1"]
    assert [row["id"] for row in ssm.commitment_rows(PROFILE, EVENT_ID)] == ["keep"]
    assert [row["revision"] for row in sale_models.sale_revision_rows(EVENT_ID, "sale-1")] == [1, 2, 3]
    assert sale_models.event_sale_rows(EVENT_ID) == [{"sk": "SALE#1", "entityType": sale_models.SALE_ENTITY_TYPE}]
    assert finalization_models.finalization_rows(EVENT_ID) == [
        {"sk": f"{ssm.FINALIZATION_SK_PREFIX}#f1", "entityType": finalization_models.FINALIZATION_ENTITY_TYPE}
    ]
    assert (
        ssm.show_and_sell_pk(EVENT_ID),
        f"{ssm.FINALIZATION_SK_PREFIX}#",
        finalization_models.FINALIZATION_ENTITY_TYPE,
    ) in seen
    assert (ssm.show_and_sell_pk(EVENT_ID), f"{ssm.SALE_SK_PREFIX}#", sale_models.SALE_ENTITY_TYPE) in seen


def test_signup_and_commitment_normalize_bare_profile_and_campaign_ids() -> None:
    bare_profile = PROFILE.removeprefix("PROFILE#")
    bare_campaign = CAMPAIGN_SCOUT.removeprefix("CAMPAIGN#")
    assert ssm.signup_sk("slot-1", bare_profile) == ssm.signup_sk("slot-1", PROFILE)

    signup = ssm.build_show_and_sell_signup_item(
        event=_event_row(),
        slot_id="slot-1",
        profile_id=bare_profile,
        campaign_id=bare_campaign,
        signed_up_by_account_id=ACTOR,
        now_iso=BEFORE,
    )
    assert signup["sk"] == ssm.signup_sk("slot-1", PROFILE)
    assert signup["profileId"] == PROFILE
    assert signup["campaignId"] == CAMPAIGN_SCOUT

    commitment = ssm.build_scout_commitment_item(
        profile_id=bare_profile,
        unit_campaign_id=CAMPAIGN,
        show_and_sell_id=EVENT_ID,
        slot_id="slot-1",
        start_at=START,
        end_at=END,
        now_iso=BEFORE,
        version=1,
    )
    assert commitment["pk"] == PROFILE
    assert commitment["profileId"] == PROFILE
    assert commitment[ssm.COMMITMENT_ID_ATTRIBUTE] == ssm.signup_sk("slot-1", PROFILE)
