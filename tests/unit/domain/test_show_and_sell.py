"""Exhaustive unit tests for the pure Show & Sell domain rules (``src.domain.show_and_sell``).

No boto3 and no moto here on purpose: the module under test is pure Python,
so every rule is exercised directly -- happy paths, refusals, boundary
values, and the exact error codes and messages the handlers surface. Branch
coverage is pinned to 100% by construction: every refuse/accept arc of every
rule has a test here.
"""

from datetime import datetime, timezone
from typing import Any, Callable

import pytest

from src.domain import show_and_sell as sas
from src.utils.errors import AppError, ErrorCode

EVENT_ID = "EVT#event-1"
OTHER_EVENT_ID = "EVT#event-2"
SLOT_ID = "SLOT#slot-1"
OTHER_SLOT_ID = "SLOT#slot-2"
PROFILE_ID = "PROFILE#p1"
PRODUCT_ID = "PRODUCT#p1"
CATALOG = frozenset({PRODUCT_ID, "PRODUCT#p2"})

EVENT_START = "2026-01-15T09:00:00Z"
EVENT_END = "2026-01-15T12:00:00Z"
NOW_IN_WINDOW = "2026-01-15T10:00:00Z"


def _expect_app_error(error_code: str, call: Callable[[], Any]) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``error_code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == error_code
    return raised.value


def _allocation_row(**overrides: Any) -> dict[str, Any]:
    """A baseline allocation row; ``overrides`` replace individual fields."""
    row: dict[str, Any] = {
        "allocatedQty": 10,
        "soldQty": 2,
        "releasedQty": 1,
        "remainingQty": 7,
        "status": "OPEN",
    }
    row.update(overrides)
    return row


def _open_allocation(event_id: str, start_at: str, end_at: str, qty: int) -> dict[str, Any]:
    """One open allocation entry as the window evaluator receives it."""
    return {"showAndSellId": event_id, "startAt": start_at, "endAt": end_at, "remainingQty": qty}


def _slot(
    slot_id: str,
    *,
    version: int = 1,
    active_count: int = 0,
    start_at: str = EVENT_START,
    end_at: str = EVENT_END,
) -> dict[str, Any]:
    """One stored slot record."""
    return {
        "slotId": slot_id,
        "version": version,
        "activeCount": active_count,
        "startAt": start_at,
        "endAt": end_at,
    }


def test_contract_constants():
    """The guard-rail constants are part of the domain contract."""
    assert sas.MAX_LOCATION_NAME_LEN == 120
    assert sas.MAX_ADDRESS_LEN == 300
    assert sas.MAX_SLOT_LABEL_LEN == 100
    assert sas.MAX_SLOTS == 20
    assert sas.MIN_SLOT_CAPACITY == 1
    assert sas.MAX_SLOT_CAPACITY == 100
    assert sas.MAX_ALLOCATION_QTY == 1_000_000
    assert sas.MAX_ALLOCATION_BATCH == 28
    assert sas.MAX_WORK_BATCH == 98
    assert sas.VALID_SPLIT_METHODS == frozenset({"EQUAL", "TIME_WORKED"})
    assert sas.LOCKED_STATUSES == frozenset({"FINALIZED", "CANCELLED"})
    assert sas.WORK_CONFIRMABLE_STATUSES == frozenset({"ACTIVE", "ENDED", "REOPENED"})


class TestEventFields:
    def test_location_name_trims_and_accepts(self):
        assert sas.validate_location_name("  Market Hall  ") == "Market Hall"
        assert sas.validate_location_name("x" * 120) == "x" * 120

    def test_location_name_refusals(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_location_name(""))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_location_name("   "))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_location_name(None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_location_name(120))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_location_name("x" * 121))

    def test_optional_address_blank_resolves_to_none(self):
        assert sas.validate_optional_address(None) is None
        assert sas.validate_optional_address("") is None
        assert sas.validate_optional_address("   ") is None

    def test_optional_address_trims_and_bounds(self):
        assert sas.validate_optional_address(" 12 Main St ") == "12 Main St"
        assert sas.validate_optional_address("a" * 300) == "a" * 300
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_optional_address("a" * 301))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_optional_address(5))


class TestSplitMethod:
    def test_none_falls_back_to_default(self):
        assert sas.validate_split_method(None, "EQUAL") == "EQUAL"

    def test_known_methods_pass_through(self):
        assert sas.validate_split_method("EQUAL", "TIME_WORKED") == "EQUAL"
        assert sas.validate_split_method("TIME_WORKED", "EQUAL") == "TIME_WORKED"

    def test_unknown_method_is_refused(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_split_method("PROPORTIONAL", "EQUAL"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_split_method(5, "EQUAL"))


class TestEventWindow:
    def test_canonicalizes_a_forward_window(self):
        start, end = sas.validate_event_window("2026-01-15T09:00:00Z", "2026-01-15T12:00:00Z")
        assert start == "2026-01-15T09:00:00.000000Z"
        assert end == "2026-01-15T12:00:00.000000Z"

    def test_converts_timezones_to_canonical_utc(self):
        start, end = sas.validate_event_window("2026-01-15T04:00:00-05:00", "2026-01-15T07:00:00-05:00")
        assert start == "2026-01-15T09:00:00.000000Z"
        assert end == "2026-01-15T12:00:00.000000Z"

    def test_refuses_backward_and_degenerate_windows(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_event_window(EVENT_END, EVENT_START))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_event_window(EVENT_START, EVENT_START))

    def test_refuses_non_timestamp_values(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_event_window(None, EVENT_END))


class TestEffectiveStatus:
    def test_explicit_statuses_return_verbatim(self):
        assert sas.derive_effective_status("CANCELLED", EVENT_START, EVENT_END, NOW_IN_WINDOW) == "CANCELLED"
        assert sas.derive_effective_status("FINALIZED", EVENT_START, EVENT_END, NOW_IN_WINDOW) == "FINALIZED"
        assert sas.derive_effective_status("REOPENED", EVENT_START, EVENT_END, NOW_IN_WINDOW) == "REOPENED"

    def test_window_boundaries_derive_status(self):
        assert sas.derive_effective_status("DRAFT", "2026-01-15T11:00:00Z", EVENT_END, NOW_IN_WINDOW) == "SCHEDULED"
        assert sas.derive_effective_status("DRAFT", EVENT_START, EVENT_END, EVENT_START) == "ACTIVE"
        assert sas.derive_effective_status("DRAFT", EVENT_START, EVENT_END, NOW_IN_WINDOW) == "ACTIVE"
        assert sas.derive_effective_status("DRAFT", EVENT_START, EVENT_END, EVENT_END) == "ENDED"
        assert sas.derive_effective_status("DRAFT", EVENT_START, EVENT_END, "2026-01-16T00:00:00Z") == "ENDED"

    def test_half_open_window_start_is_active_not_scheduled(self):
        assert (
            sas.derive_effective_status("OPEN", "2026-01-15T09:00:00Z", "2026-01-15T09:00:01Z", "2026-01-15T09:00:00Z")
            == "ACTIVE"
        )


class TestStatusGuards:
    def test_require_not_locked_blocks_finalized_and_cancelled(self):
        for status in ("FINALIZED", "CANCELLED"):
            raised = _expect_app_error(ErrorCode.CONFLICT, lambda: sas.require_not_locked(status, "cancel"))
            assert "cancel" in raised.message

    def test_require_not_locked_allows_the_rest(self):
        assert sas.require_not_locked("SCHEDULED", "cancel") is None
        assert sas.require_not_locked("ACTIVE", "finalize") is None
        assert sas.require_not_locked("ENDED", "finalize") is None
        assert sas.require_not_locked("REOPENED", "finalize") is None

    def test_require_work_confirmable_blocks_scheduled_and_locked(self):
        for status in ("SCHEDULED", "FINALIZED", "CANCELLED"):
            _expect_app_error(ErrorCode.CONFLICT, lambda: sas.require_work_confirmable(status))

    def test_require_work_confirmable_allows_active_ended_reopened(self):
        for status in ("ACTIVE", "ENDED", "REOPENED"):
            assert sas.require_work_confirmable(status) is None


class TestCancelEvent:
    """The cancellation state contract: every unlocked status cancels; the locked pair refuses."""

    @pytest.mark.parametrize("status", ["SCHEDULED", "ACTIVE", "ENDED", "REOPENED"])
    def test_every_unlocked_status_can_cancel(self, status):
        reason = sas.validate_cancel_event(status, "  Plans changed  ")
        assert reason == "Plans changed"

    @pytest.mark.parametrize("status", ["FINALIZED", "CANCELLED"])
    def test_refuses_the_locked_statuses(self, status):
        raised = _expect_app_error(ErrorCode.CONFLICT, lambda: sas.validate_cancel_event(status, "why"))
        assert raised.message == f"Cannot cancel a {status} Show & Sell event"

    @pytest.mark.parametrize("status", ["SCHEDULED", "ACTIVE", "ENDED", "REOPENED"])
    def test_the_reason_is_optional(self, status):
        """None and blank text both record no reason; a non-string is still refused."""
        assert sas.validate_cancel_event(status, None) is None
        assert sas.validate_cancel_event(status, "") is None
        assert sas.validate_cancel_event(status, "   \t ") is None
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_cancel_event(status, 5))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_cancel_event(status, True))

    def test_reason_is_trimmed_and_bounded(self):
        assert sas.validate_cancel_event("SCHEDULED", "  Plans changed  ") == "Plans changed"
        assert sas.validate_cancel_event("SCHEDULED", "r" * 300) == "r" * 300
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_cancel_event("SCHEDULED", "r" * 301))


class TestOptionalEventWindow:
    """The reschedule window gate: both ends together, or neither."""

    def test_both_ends_omitted_means_no_reschedule(self):
        assert sas.validate_optional_event_window(None, None) is None

    def test_one_end_alone_is_refused(self):
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sas.validate_optional_event_window(EVENT_START, None)
        )
        assert raised.message == "Event startAt and endAt must be provided together"
        raised = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_optional_event_window(None, EVENT_END))
        assert raised.message == "Event startAt and endAt must be provided together"

    def test_a_complete_pair_is_canonicalized(self):
        assert sas.validate_optional_event_window("2026-01-15T09:00:00Z", "2026-01-15T12:00:00Z") == (
            "2026-01-15T09:00:00.000000Z",
            "2026-01-15T12:00:00.000000Z",
        )

    def test_a_backward_pair_is_refused(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_optional_event_window(EVENT_END, EVENT_START))

    def test_non_timestamp_values_are_refused(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_optional_event_window(5, EVENT_END))


class TestPlanRescheduledSlots:
    """The reschedule planner: same-day keeps, cross-day shifts, the DST edges, and the window bound."""

    def _plan(self, slots, old_start, new_start, new_end, tz="UTC"):
        return sas.plan_rescheduled_slots(slots, old_start, new_start, new_end, tz)

    def test_an_empty_slot_list_plans_empty(self):
        assert self._plan([], EVENT_START, "2026-01-16T09:00:00Z", "2026-01-16T12:00:00Z") == []

    def test_a_same_day_reschedule_leaves_slots_untouched(self):
        slots = [_slot(SLOT_ID, start_at="2026-01-15T09:30:00Z", end_at="2026-01-15T10:30:00Z")]
        planned = self._plan(slots, EVENT_START, "2026-01-15T09:00:00Z", "2026-01-15T11:00:00Z")
        assert planned == slots  # same contents, versions preserved

    def test_a_same_day_reschedule_on_dst_fall_back_preserves_fold_one_and_spanning_slots(self):
        # America/Chicago falls back 2026-11-01 at 02:00: 06:00Z..07:00Z is
        # 01:00-02:00 CDT (fold=0) and 07:00Z..08:00Z is 01:00-02:00 CST (fold=1).
        # A same-date window edit (date_shift == 0) must keep both a fold=1 slot
        # and a fold=0..fold=1 spanning slot verbatim with no version bump and no
        # false DST collapse.
        fold_one = _slot("slot-fold1", start_at="2026-11-01T07:00:00.000000Z", end_at="2026-11-01T07:45:00.000000Z")
        spanning = _slot("slot-span", start_at="2026-11-01T06:45:00.000000Z", end_at="2026-11-01T07:15:00.000000Z")
        planned = self._plan(
            [fold_one, spanning],
            "2026-11-01T05:00:00Z",
            "2026-11-01T05:30:00Z",
            "2026-11-01T18:00:00Z",
            "America/Chicago",
        )
        assert planned == [fold_one, spanning]

    def test_a_tightened_window_excluding_a_slot_is_a_conflict(self):
        slots = [_slot(SLOT_ID, start_at="2026-01-15T11:00:00Z", end_at="2026-01-15T12:30:00Z")]
        raised = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: self._plan(slots, EVENT_START, "2026-01-15T09:00:00Z", "2026-01-15T12:00:00Z"),
        )
        assert raised.message == "Every slot must fall within the updated Show & Sell window"

    def test_a_cross_day_shift_preserves_local_wall_clock_times(self):
        # America/Chicago in January runs CST (UTC-6): the slot's local
        # 10:00-11:00 window lands on the new date at the same wall time.
        slots = [_slot(SLOT_ID, start_at="2026-01-15T16:00:00Z", end_at="2026-01-15T17:00:00Z")]
        planned = self._plan(
            slots, "2026-01-15T15:00:00Z", "2026-01-16T15:00:00Z", "2026-01-16T21:00:00Z", "America/Chicago"
        )
        assert planned[0]["startAt"] == "2026-01-16T16:00:00.000000Z"
        assert planned[0]["endAt"] == "2026-01-16T17:00:00.000000Z"
        assert planned[0]["version"] == 2
        assert planned[0]["slotId"] == SLOT_ID and planned[0]["activeCount"] == 0

    def test_a_cross_day_shift_carries_a_midnight_spanning_day_delta(self):
        # The slot spans local midnight (23:00 -> 01:00 next day, CST -6);
        # the shift carries the day-delta onto the new date.
        slots = [_slot(SLOT_ID, start_at="2026-01-16T05:00:00Z", end_at="2026-01-16T07:00:00Z")]
        planned = self._plan(
            slots, "2026-01-15T06:00:00Z", "2026-01-16T06:00:00Z", "2026-01-17T08:00:00Z", "America/Chicago"
        )
        assert planned[0]["startAt"] == "2026-01-17T05:00:00.000000Z"
        assert planned[0]["endAt"] == "2026-01-17T07:00:00.000000Z"

    def test_a_dst_spring_forward_gap_on_the_slot_start_is_refused(self):
        # America/Chicago springs forward 2026-03-08 at 02:00: the slot's wall
        # time 02:30 does not exist on the new date.
        slots = [_slot(SLOT_ID, start_at="2026-03-07T08:30:00Z", end_at="2026-03-07T09:30:00Z")]
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: self._plan(
                slots, "2026-03-07T06:00:00Z", "2026-03-08T06:00:00Z", "2026-03-08T20:00:00Z", "America/Chicago"
            ),
        )
        assert "nonexistent local time" in raised.message

    def test_a_dst_spring_forward_gap_on_the_slot_end_is_refused(self):
        # The start (01:30) exists on the new date; the 02:30 end lands in the gap.
        slots = [_slot(SLOT_ID, start_at="2026-03-07T07:30:00Z", end_at="2026-03-07T08:30:00Z")]
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: self._plan(
                slots, "2026-03-07T06:00:00Z", "2026-03-08T06:00:00Z", "2026-03-08T20:00:00Z", "America/Chicago"
            ),
        )

    def test_a_dst_fall_back_ambiguous_time_resolves_to_the_first_occurrence(self):
        # America/Chicago falls back 2026-11-01 at 02:00: local 01:30 occurs
        # twice; the shifted slot resolves to fold=0 (the first, CDT, -5) pass,
        # and the 02:30 end runs CST (-6).
        slots = [_slot(SLOT_ID, start_at="2026-10-31T06:30:00Z", end_at="2026-10-31T07:30:00Z")]
        planned = self._plan(
            slots, "2026-10-31T05:00:00Z", "2026-11-01T06:00:00Z", "2026-11-01T18:00:00Z", "America/Chicago"
        )
        assert planned[0]["startAt"] == "2026-11-01T06:30:00.000000Z"
        assert planned[0]["endAt"] == "2026-11-01T08:30:00.000000Z"

    def test_a_day_two_slot_stays_day_two_across_the_shift(self):
        # The old event starts Jan 15 (local, CST -6) and the new one Jan 17,
        # so date_shift = +2 days: a slot on the OLD start's Day 2 (Jan 16)
        # shifts from its OWN date and lands on Jan 18 -- its offset from the
        # old start, not onto the new start date.
        slots = [_slot(SLOT_ID, start_at="2026-01-16T16:00:00Z", end_at="2026-01-16T17:00:00Z")]
        planned = self._plan(
            slots, "2026-01-15T15:00:00Z", "2026-01-17T15:00:00Z", "2026-01-18T21:00:00Z", "America/Chicago"
        )
        assert planned[0]["startAt"] == "2026-01-18T16:00:00.000000Z"
        assert planned[0]["endAt"] == "2026-01-18T17:00:00.000000Z"
        assert planned[0]["version"] == 2

    def test_a_shifted_slot_whose_window_collapses_is_a_conflict(self, monkeypatch: pytest.MonkeyPatch):
        # No real zone produces a fall-back collapse (a 2020-2030 sweep across
        # six DST zones found none), so the guard is forced with a stub: both
        # shifted instants land on one instant, making end == start.
        slots = [_slot(SLOT_ID, start_at="2026-01-15T09:30:00Z", end_at="2026-01-15T10:30:00Z")]
        collapsed = datetime(2026, 1, 16, 9, 30, tzinfo=timezone.utc)
        monkeypatch.setattr(sas, "_wall_instant_on_date", lambda wall, target_date, zone: collapsed)
        raised = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: self._plan(slots, EVENT_START, "2026-01-16T09:00:00Z", "2026-01-16T12:00:00Z"),
        )
        assert raised.message == "The rescheduled slot window collapsed: the shifted slot's end is not after its start"

    def test_a_blank_timezone_falls_back_to_utc(self):
        slots = [_slot(SLOT_ID, start_at="2026-01-15T10:00:00Z", end_at="2026-01-15T11:00:00Z")]
        planned = self._plan(slots, EVENT_START, "2026-01-16T09:00:00Z", "2026-01-16T12:00:00Z", "")
        assert planned[0]["startAt"] == "2026-01-16T10:00:00.000000Z"
        assert planned[0]["version"] == 2

    def test_an_unknown_timezone_falls_back_to_utc(self):
        slots = [_slot(SLOT_ID, start_at="2026-01-15T10:00:00Z", end_at="2026-01-15T11:00:00Z")]
        planned = self._plan(slots, EVENT_START, "2026-01-16T09:00:00Z", "2026-01-16T12:00:00Z", "Not/AZone")
        assert planned[0]["startAt"] == "2026-01-16T10:00:00.000000Z"


class TestAllocationBatch:
    def test_accepts_a_valid_batch(self):
        items = [{"productId": PRODUCT_ID, "quantity": 5}, {"productId": "PRODUCT#p2", "quantity": 0}]
        assert sas.validate_allocation_batch(items, CATALOG) == [(PRODUCT_ID, 5), ("PRODUCT#p2", 0)]

    def test_accepts_the_batch_size_cap(self):
        items = [{"productId": f"ALLOC#p{i}", "quantity": 1} for i in range(28)]
        catalog = frozenset(f"ALLOC#p{i}" for i in range(28))
        validated = sas.validate_allocation_batch(items, catalog)
        assert len(validated) == 28

    def test_refuses_empty_and_non_list_batches(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_allocation_batch([], CATALOG))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_allocation_batch(None, CATALOG))
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sas.validate_allocation_batch({"productId": PRODUCT_ID}, CATALOG)
        )

    def test_refuses_oversized_batches(self):
        items = [{"productId": f"ALLOC#p{i}", "quantity": 1} for i in range(29)]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_allocation_batch(items, CATALOG))

    def test_refuses_duplicate_products(self):
        items = [{"productId": PRODUCT_ID, "quantity": 1}, {"productId": PRODUCT_ID, "quantity": 2}]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_allocation_batch(items, CATALOG))

    def test_refuses_products_outside_the_catalog(self):
        items = [{"productId": "PRODUCT#unknown", "quantity": 1}]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_allocation_batch(items, CATALOG))

    def test_refuses_malformed_items(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_allocation_batch(["nope"], CATALOG))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_allocation_batch([{}], CATALOG))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sas.validate_allocation_batch([{"productId": "  ", "quantity": 1}], CATALOG),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sas.validate_allocation_batch([{"productId": 5, "quantity": 1}], CATALOG)
        )

    def test_quantity_must_be_a_bounded_true_int(self):
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sas.validate_allocation_batch([{"productId": PRODUCT_ID, "quantity": True}], CATALOG),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sas.validate_allocation_batch([{"productId": PRODUCT_ID, "quantity": 1.5}], CATALOG),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sas.validate_allocation_batch([{"productId": PRODUCT_ID, "quantity": -1}], CATALOG),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sas.validate_allocation_batch([{"productId": PRODUCT_ID}], CATALOG)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sas.validate_allocation_batch([{"productId": PRODUCT_ID, "quantity": 1_000_001}], CATALOG),
        )
        assert sas.validate_allocation_batch([{"productId": PRODUCT_ID, "quantity": 1_000_000}], CATALOG) == [
            (PRODUCT_ID, 1_000_000)
        ]


class TestPlanAllocationUpdate:
    def test_new_row_allocation_is_an_assign_movement(self):
        plan = sas.plan_allocation_update({}, 5)
        assert plan == {
            "allocatedQty": 5,
            "soldQty": 0,
            "releasedQty": 0,
            "remainingQty": 5,
            "status": "OPEN",
            "movementType": "EVENT_ASSIGN",
        }

    def test_raising_the_target_assigns_the_delta(self):
        plan = sas.plan_allocation_update(_allocation_row(remainingQty=3), 5)
        assert plan["allocatedQty"] == 12  # 10 + (5 - 3)
        assert plan["remainingQty"] == 5
        assert plan["soldQty"] == 2  # sold carries through untouched
        assert plan["status"] == "OPEN"
        assert plan["movementType"] == "EVENT_ASSIGN"

    def test_matching_target_is_a_no_op(self):
        plan = sas.plan_allocation_update(_allocation_row(remainingQty=7, status="RELEASED"), 7)
        assert plan["movementType"] is None
        assert plan["status"] == "RELEASED"
        assert plan["allocatedQty"] == 10
        assert plan["releasedQty"] == 1
        assert plan["remainingQty"] == 7

    def test_partial_release_releases_the_drop(self):
        plan = sas.plan_allocation_update(_allocation_row(remainingQty=5, releasedQty=1), 2)
        assert plan["releasedQty"] == 4  # 1 + (5 - 2)
        assert plan["remainingQty"] == 2
        assert plan["status"] == "OPEN"
        assert plan["movementType"] == "EVENT_RELEASE"

    def test_release_to_zero_releases_everything(self):
        plan = sas.plan_allocation_update(_allocation_row(remainingQty=5, releasedQty=1), 0)
        assert plan["releasedQty"] == 6
        assert plan["remainingQty"] == 0
        assert plan["status"] == "RELEASED"
        assert plan["movementType"] == "EVENT_RELEASE"

    def test_refuses_negative_and_non_int_targets(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.plan_allocation_update({}, -1))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.plan_allocation_update({}, True))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.plan_allocation_update({}, 1.5))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.plan_allocation_update({}, "5"))


class TestAllocationWindow:
    def _evaluate(self, **overrides: Any):
        kwargs: dict[str, Any] = {
            "product_id": PRODUCT_ID,
            "product_name": "Kernels",
            "sellable_kernel_qty": 10,
            "open_allocations": [],
            "target_event_id": EVENT_ID,
            "target_start_at": "2026-01-15T09:00:00Z",
            "target_end_at": "2026-01-15T12:00:00Z",
            "target_remaining_qty": 4,
        }
        kwargs.update(overrides)
        return sas.evaluate_product_allocation_window(**kwargs)

    def test_a_lone_candidate_within_stock_is_clean(self):
        assert self._evaluate() is None

    def test_the_candidate_replaces_its_own_existing_entry(self):
        # Keeping the old E1 window [09:00,12:00) qty 6 alongside E2 [11:00,14:00)
        # qty 6 AND a new E1 window would overlap at 16 units -- but the candidate
        # REPLACES E1's entry, so the merged view is E1' [13:00,16:00) qty 4 plus
        # E2 [11:00,14:00) qty 6: peak 10 at [13:00,14:00), total 10. Clean.
        open_allocations = [
            _open_allocation(EVENT_ID, "2026-01-15T09:00:00Z", "2026-01-15T12:00:00Z", 6),
            _open_allocation(OTHER_EVENT_ID, "2026-01-15T11:00:00Z", "2026-01-15T14:00:00Z", 6),
        ]
        result = self._evaluate(
            open_allocations=open_allocations,
            target_start_at="2026-01-15T13:00:00Z",
            target_end_at="2026-01-15T16:00:00Z",
            target_remaining_qty=4,
        )
        assert result is None

    def test_a_zero_remaining_candidate_removes_its_existing_entry(self):
        # With E1's entry removed the total is 6 (E2 only) -- within stock, clean.
        # Had the entry survived, the total would be 12 and warn.
        open_allocations = [
            _open_allocation(EVENT_ID, "2026-01-15T09:00:00Z", "2026-01-15T12:00:00Z", 6),
            _open_allocation(OTHER_EVENT_ID, "2026-01-15T11:00:00Z", "2026-01-15T14:00:00Z", 6),
        ]
        result = self._evaluate(open_allocations=open_allocations, target_remaining_qty=0)
        assert result is None

    def test_adjacent_windows_never_overlap(self):
        # [09:00,12:00) qty 5 plus [12:00,15:00) qty 5: END before START at 12:00,
        # so the peak stays 5 -- but the TOTAL (10) exceeds stock (5) and warns.
        open_allocations = [_open_allocation(OTHER_EVENT_ID, "2026-01-15T09:00:00Z", "2026-01-15T12:00:00Z", 5)]
        result = self._evaluate(
            sellable_kernel_qty=5,
            open_allocations=open_allocations,
            target_start_at="2026-01-15T12:00:00Z",
            target_end_at="2026-01-15T15:00:00Z",
            target_remaining_qty=5,
        )
        assert result is not None
        assert result["code"] == "SEQUENTIAL_OVER_ASSIGNMENT"
        assert result["productId"] == PRODUCT_ID
        assert result["productName"] == "Kernels"
        assert result["sellableKernelQty"] == 5
        assert result["totalAssignedQty"] == 10
        assert result["overageQty"] == 5
        assert "Kernels" in result["message"]

    def test_true_overlap_beyond_stock_is_a_conflict(self):
        open_allocations = [_open_allocation(OTHER_EVENT_ID, "2026-01-15T11:00:00Z", "2026-01-15T14:00:00Z", 8)]
        raised = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: self._evaluate(open_allocations=open_allocations, target_remaining_qty=4),
        )
        assert PRODUCT_ID in raised.message
        assert "10" in raised.message

    def test_negative_sellable_stock_clamps_to_zero(self):
        # sellable -3 clamps to 0; a candidate of 1 unit conflicts immediately.
        raised = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: self._evaluate(sellable_kernel_qty=-3, target_remaining_qty=1),
        )
        assert "0 sellable kernel stock" in raised.message

    def test_zero_candidate_skips_the_concurrency_check_but_still_totals(self):
        # Target qty 0 removes its own entry; the surviving E1 qty 5 total
        # exceeds the clamped zero stock -> warning, no conflict check.
        open_allocations = [_open_allocation(OTHER_EVENT_ID, "2026-01-15T09:00:00Z", "2026-01-15T12:00:00Z", 5)]
        result = self._evaluate(sellable_kernel_qty=-3, open_allocations=open_allocations, target_remaining_qty=0)
        assert result is not None
        assert result["code"] == "SEQUENTIAL_OVER_ASSIGNMENT"
        assert result["sellableKernelQty"] == 0
        assert result["totalAssignedQty"] == 5
        assert result["overageQty"] == 5

    def test_timezones_are_canonicalized_before_the_sweep(self):
        # 04:00-05:00 == 09:00Z, so the candidate [09:00Z,11:00Z) overlaps E2
        # [10:00Z,13:00Z) at 9 units > 5 stock -> conflict.
        open_allocations = [
            _open_allocation(OTHER_EVENT_ID, "2026-01-15T05:00:00-05:00", "2026-01-15T08:00:00-05:00", 5)
        ]
        raised = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: self._evaluate(
                sellable_kernel_qty=5,
                open_allocations=open_allocations,
                target_start_at="2026-01-15T09:00:00Z",
                target_end_at="2026-01-15T11:00:00Z",
                target_remaining_qty=6,
            ),
        )
        assert PRODUCT_ID in raised.message


class TestSlotDuration:
    def test_whole_hour_span(self):
        assert sas.slot_duration_minutes(EVENT_START, EVENT_END) == 180

    def test_one_minute_span_is_the_floor(self):
        assert sas.slot_duration_minutes(EVENT_START, "2026-01-15T09:01:00Z") == 1

    def test_refuses_sub_minute_and_non_whole_minute_spans(self):
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sas.slot_duration_minutes(EVENT_START, "2026-01-15T09:00:30Z")
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sas.slot_duration_minutes(EVENT_START, "2026-01-15T09:01:00.500000Z")
        )
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.slot_duration_minutes(EVENT_START, EVENT_START))

    def test_refuses_backward_spans(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.slot_duration_minutes(EVENT_END, EVENT_START))

    def test_canonicalizes_datetime_and_offset_inputs(self):
        assert sas.slot_duration_minutes(datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc), "2026-01-15T10:00:00Z") == 60
        assert sas.slot_duration_minutes("2026-01-15T04:00:00-05:00", "2026-01-15T07:30:00-05:00") == 210


class TestSlotUpsert:
    def _upsert(self, **overrides: Any):
        kwargs: dict[str, Any] = {
            "event_start_at": EVENT_START,
            "event_end_at": EVENT_END,
            "existing_slots": [],
            "slot_id": None,
            "label": None,
            "start_at": "2026-01-15T09:00:00Z",
            "end_at": "2026-01-15T10:00:00Z",
            "capacity": 5,
            "expected_slot_version": None,
        }
        kwargs.update(overrides)
        return sas.validate_slot_upsert(**kwargs)

    def test_create_returns_the_normalized_write_shape(self):
        write = self._upsert(label="  Morning shift  ")
        assert write == {
            "startAt": "2026-01-15T09:00:00.000000Z",
            "endAt": "2026-01-15T10:00:00.000000Z",
            "capacity": 5,
            "label": "Morning shift",
        }

    def test_blank_label_resolves_to_none(self):
        assert self._upsert(label="   ")["label"] is None

    def test_refuses_labels_out_of_shape(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._upsert(label=5))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._upsert(label="l" * 101))

    def test_capacity_bounds_and_true_int(self):
        assert self._upsert(capacity=1)["capacity"] == 1
        assert self._upsert(capacity=100)["capacity"] == 100
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._upsert(capacity=0))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._upsert(capacity=101))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._upsert(capacity=True))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._upsert(capacity=5.5))

    def test_window_must_run_forward_and_stay_inside_the_event(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._upsert(end_at="2026-01-15T09:00:00Z"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._upsert(start_at="2026-01-15T08:30:00Z"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._upsert(end_at="2026-01-15T12:30:00Z"))

    def test_window_must_span_whole_minutes(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._upsert(end_at="2026-01-15T09:00:30Z"))

    def test_create_needs_room_under_the_slot_cap(self):
        full = [_slot(f"SLOT#s{i}") for i in range(20)]
        raised = _expect_app_error(ErrorCode.CONFLICT, lambda: self._upsert(existing_slots=full))
        assert "20" in raised.message

    def test_update_locates_the_slot_and_checks_the_version(self):
        slots = [_slot(SLOT_ID, version=3), _slot(OTHER_SLOT_ID)]
        write = self._upsert(
            existing_slots=slots,
            slot_id=SLOT_ID,
            capacity=4,
            expected_slot_version=3,
        )
        assert write["capacity"] == 4

    def test_update_scans_past_other_slots(self):
        slots = [_slot(OTHER_SLOT_ID, version=9), _slot(SLOT_ID, version=2)]
        write = self._upsert(existing_slots=slots, slot_id=SLOT_ID, expected_slot_version=2)
        assert write["capacity"] == 5

    def test_update_of_an_unknown_slot_is_not_found(self):
        _expect_app_error(ErrorCode.NOT_FOUND, lambda: self._upsert(slot_id="SLOT#ghost", expected_slot_version=1))

    def test_update_requires_a_true_int_version(self):
        slots = [_slot(SLOT_ID, version=3)]
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: self._upsert(existing_slots=slots, slot_id=SLOT_ID, expected_slot_version=None),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: self._upsert(existing_slots=slots, slot_id=SLOT_ID, expected_slot_version=True),
        )

    def test_update_with_a_stale_version_is_a_conflict(self):
        slots = [_slot(SLOT_ID, version=3)]
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: self._upsert(existing_slots=slots, slot_id=SLOT_ID, expected_slot_version=2),
        )

    def test_update_cannot_shrink_below_active_signups(self):
        slots = [_slot(SLOT_ID, version=1, active_count=4)]
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: self._upsert(existing_slots=slots, slot_id=SLOT_ID, capacity=3, expected_slot_version=1),
        )

    def test_update_capacity_at_the_active_floor_passes(self):
        slots = [_slot(SLOT_ID, version=1, active_count=4)]
        assert self._upsert(existing_slots=slots, slot_id=SLOT_ID, capacity=4, expected_slot_version=1)["capacity"] == 4


class TestBulkSlotCreate:
    def _bulk(self, **overrides: Any) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {
            "event_start_at": EVENT_START,
            "event_end_at": EVENT_END,
            "existing_slots": [],
            "items": [
                {"startAt": "2026-01-15T09:00:00Z", "endAt": "2026-01-15T10:00:00Z", "capacity": 5},
                {
                    "label": "  Midday  ",
                    "startAt": "2026-01-15T10:00:00Z",
                    "endAt": "2026-01-15T11:00:00Z",
                    "capacity": 3,
                },
            ],
        }
        kwargs.update(overrides)
        return sas.validate_bulk_slot_create(**kwargs)

    def _item(self, **overrides: Any) -> dict[str, Any]:
        """One bulk slot item in its wire shape; overrides replace individual camelCase keys."""
        item: dict[str, Any] = {"startAt": "2026-01-15T09:00:00Z", "endAt": "2026-01-15T10:00:00Z", "capacity": 5}
        item.update(overrides)
        return item

    def test_batch_returns_one_write_per_item_in_order(self):
        writes = self._bulk()
        assert writes == [
            {
                "startAt": "2026-01-15T09:00:00.000000Z",
                "endAt": "2026-01-15T10:00:00.000000Z",
                "capacity": 5,
                "label": None,
            },
            {
                "startAt": "2026-01-15T10:00:00.000000Z",
                "endAt": "2026-01-15T11:00:00.000000Z",
                "capacity": 3,
                "label": "Midday",
            },
        ]

    def test_a_single_item_batch_is_valid(self):
        writes = self._bulk(items=[self._item()])
        assert len(writes) == 1
        assert writes[0]["capacity"] == 5

    def test_refuses_empty_and_non_list_batches(self):
        raised = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[]))
        assert raised.message == "At least one slot is required"
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items="09:00-10:00"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items={"startAt": EVENT_START}))

    def test_refuses_a_batch_that_would_breach_the_slot_cap(self):
        full = [_slot(f"SLOT#s{i}") for i in range(20)]
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: self._bulk(existing_slots=full, items=[self._item()])
        )
        assert raised.message == "Show & Sell events support at most 20 slots"
        # The cap counts existing + new together: 19 existing + 2 new also refuses.
        almost = [_slot(f"SLOT#s{i}") for i in range(19)]
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: self._bulk(existing_slots=almost, items=[self._item(), self._item()]),
        )

    def test_a_batch_landing_exactly_on_the_cap_passes(self):
        almost = [_slot(f"SLOT#s{i}") for i in range(18)]
        writes = self._bulk(existing_slots=almost, items=[self._item(), self._item()])
        assert len(writes) == 2

    def test_refuses_non_object_items(self):
        raised = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=["09:00-10:00"]))
        assert raised.message == "Each slot item must be an object"
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[None]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[42]))

    def test_every_item_shares_the_upsert_field_validation(self):
        # Window outside the event window (both ends), backward span, non-whole-minute span.
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[self._item(startAt="2026-01-15T08:30:00Z")])
        )
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[self._item(endAt="2026-01-15T12:30:00Z")]))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: self._bulk(items=[self._item(startAt="2026-01-15T10:00:00Z", endAt="2026-01-15T09:00:00Z")]),
        )
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[self._item(endAt="2026-01-15T09:00:30Z")]))

    def test_capacity_and_label_bounds_are_enforced_per_item(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[self._item(capacity=0)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[self._item(capacity=101)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[self._item(capacity=True)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[self._item(label=5)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: self._bulk(items=[self._item(label="l" * 101)]))
        # A blank label resolves to None, exactly like the single-slot path.
        assert self._bulk(items=[self._item(label="   ")])[0]["label"] is None

    def test_one_bad_item_refuses_the_whole_batch(self):
        # The second item is invalid: the batch refuses even though the first is valid.
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: self._bulk(items=[self._item(), self._item(capacity=0)]),
        )


class TestSlotDelete:
    def test_deletes_an_empty_slot(self):
        assert sas.validate_slot_delete([_slot(SLOT_ID)], SLOT_ID) is None

    def test_treats_a_missing_active_count_as_zero(self):
        slots = [{"slotId": SLOT_ID, "version": 1, "startAt": EVENT_START, "endAt": EVENT_END}]
        assert sas.validate_slot_delete(slots, SLOT_ID) is None

    def test_refuses_to_delete_a_slot_with_active_signups(self):
        raised = _expect_app_error(
            ErrorCode.CONFLICT, lambda: sas.validate_slot_delete([_slot(SLOT_ID, active_count=2)], SLOT_ID)
        )
        assert raised.message == "Cannot delete a slot with active signups"

    def test_refuses_an_unknown_slot(self):
        _expect_app_error(ErrorCode.NOT_FOUND, lambda: sas.validate_slot_delete([], SLOT_ID))


class TestIntervalsOverlap:
    def test_overlapping_windows_overlap(self):
        assert sas.intervals_overlap(EVENT_START, EVENT_END, "2026-01-15T10:00:00Z", "2026-01-15T13:00:00Z")

    def test_adjacent_windows_do_not_overlap(self):
        assert not sas.intervals_overlap(
            EVENT_START, "2026-01-15T12:00:00Z", "2026-01-15T12:00:00Z", "2026-01-15T15:00:00Z"
        )
        assert not sas.intervals_overlap(
            "2026-01-15T12:00:00Z", "2026-01-15T15:00:00Z", EVENT_START, "2026-01-15T12:00:00Z"
        )

    def test_disjoint_and_contained_windows(self):
        assert not sas.intervals_overlap(EVENT_START, "2026-01-15T10:00:00Z", "2026-01-15T13:00:00Z", EVENT_END)
        assert sas.intervals_overlap("2026-01-15T10:00:00Z", "2026-01-15T11:00:00Z", EVENT_START, EVENT_END)

    def test_identical_windows_overlap(self):
        assert sas.intervals_overlap(EVENT_START, EVENT_END, EVENT_START, EVENT_END)

    def test_offsets_are_canonicalized_first(self):
        assert sas.intervals_overlap(
            "2026-01-15T04:00:00-05:00", "2026-01-15T07:00:00-05:00", "2026-01-15T10:00:00Z", "2026-01-15T11:00:00Z"
        )


class TestConflictingCommitment:
    def _commitment(
        self, event_id: str, start_at: str, end_at: str, *, status: str = "ACTIVE", slot_id: str | None = None
    ) -> dict[str, Any]:
        return {"showAndSellId": event_id, "slotId": slot_id, "startAt": start_at, "endAt": end_at, "status": status}

    def test_returns_the_first_active_overlap(self):
        commitments = [
            self._commitment(OTHER_EVENT_ID, "2026-01-15T11:00:00Z", "2026-01-15T13:00:00Z"),
            self._commitment(EVENT_ID, "2026-01-15T10:30:00Z", "2026-01-15T11:30:00Z"),
        ]
        found = sas.find_conflicting_commitment(commitments, EVENT_START, EVENT_END)
        assert found == commitments[0]

    def test_no_commitments_and_no_overlaps(self):
        assert sas.find_conflicting_commitment([], EVENT_START, EVENT_END) is None
        commitments = [self._commitment(OTHER_EVENT_ID, "2026-01-15T12:00:00Z", "2026-01-15T15:00:00Z")]
        assert sas.find_conflicting_commitment(commitments, EVENT_START, EVENT_END) is None

    def test_inactive_commitments_never_conflict(self):
        commitments = [
            self._commitment(OTHER_EVENT_ID, "2026-01-15T10:00:00Z", "2026-01-15T13:00:00Z", status="CANCELLED")
        ]
        assert sas.find_conflicting_commitment(commitments, EVENT_START, EVENT_END) is None

    def test_excluding_the_event_being_edited_skips_it(self):
        commitments = [self._commitment(EVENT_ID, "2026-01-15T10:00:00Z", "2026-01-15T13:00:00Z")]
        assert sas.find_conflicting_commitment(commitments, EVENT_START, EVENT_END, exclude_event_id=EVENT_ID) is None

    def test_excluding_the_slot_being_edited_skips_it(self):
        commitments = [self._commitment(EVENT_ID, "2026-01-15T10:00:00Z", "2026-01-15T13:00:00Z", slot_id=SLOT_ID)]
        assert (
            sas.find_conflicting_commitment(
                commitments, EVENT_START, EVENT_END, exclude_event_id=EVENT_ID, exclude_slot_id=SLOT_ID
            )
            is None
        )

    def test_a_different_slot_on_the_same_event_still_conflicts(self):
        commitments = [
            self._commitment(EVENT_ID, "2026-01-15T10:00:00Z", "2026-01-15T13:00:00Z", slot_id=OTHER_SLOT_ID)
        ]
        found = sas.find_conflicting_commitment(
            commitments, EVENT_START, EVENT_END, exclude_event_id=EVENT_ID, exclude_slot_id=SLOT_ID
        )
        assert found == commitments[0]

    def test_adjacent_commitment_windows_do_not_conflict(self):
        commitments = [self._commitment(OTHER_EVENT_ID, "2026-01-15T12:00:00Z", "2026-01-15T15:00:00Z")]
        assert sas.find_conflicting_commitment(commitments, EVENT_START, "2026-01-15T12:00:00Z") is None


class TestWorkEntries:
    def _slots_by_id(self, *slots: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {slot["slotId"]: slot for slot in slots}

    def test_accepts_a_valid_batch(self):
        slots = self._slots_by_id(_slot(SLOT_ID), _slot(OTHER_SLOT_ID))
        work = [
            {"slotId": SLOT_ID, "profileId": PROFILE_ID, "actualMinutes": 90},
            {"slotId": OTHER_SLOT_ID, "profileId": "PROFILE#p2", "actualMinutes": 0},
        ]
        assert sas.validate_work_entries(work, slots) == [(SLOT_ID, PROFILE_ID, 90), (OTHER_SLOT_ID, "PROFILE#p2", 0)]

    def test_minutes_at_the_slot_duration_boundary_pass(self):
        slots = self._slots_by_id(_slot(SLOT_ID))
        assert sas.validate_work_entries(
            [{"slotId": SLOT_ID, "profileId": PROFILE_ID, "actualMinutes": 180}], slots
        ) == [(SLOT_ID, PROFILE_ID, 180)]

    def test_refuses_empty_and_non_list_batches(self):
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries([], {}))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries(None, {}))

    def test_refuses_oversized_batches(self):
        slots = self._slots_by_id(_slot(SLOT_ID))
        work = [{"slotId": SLOT_ID, "profileId": f"PROFILE#p{i}", "actualMinutes": 10} for i in range(99)]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries(work, slots))

    def test_batch_at_the_work_cap_passes(self):
        # 98 entries is the exact cap: 98 puts + 1 event update + 1 marker = the 100-item tx limit.
        slots = self._slots_by_id(_slot(SLOT_ID))
        work = [{"slotId": SLOT_ID, "profileId": f"PROFILE#p{i}", "actualMinutes": 10} for i in range(98)]
        assert len(sas.validate_work_entries(work, slots)) == 98

    def test_normalizes_bare_profile_ids(self):
        slots = self._slots_by_id(_slot(SLOT_ID))
        work = [{"slotId": SLOT_ID, "profileId": "p1", "actualMinutes": 10}]
        assert sas.validate_work_entries(work, slots) == [(SLOT_ID, PROFILE_ID, 10)]

    def test_bare_and_prefixed_ids_of_one_profile_are_duplicates(self):
        # Normalization happens BEFORE the duplicate check: "p1" and "PROFILE#p1"
        # are the same scout and may not sign the same slot twice.
        slots = self._slots_by_id(_slot(SLOT_ID))
        work = [
            {"slotId": SLOT_ID, "profileId": "p1", "actualMinutes": 10},
            {"slotId": SLOT_ID, "profileId": PROFILE_ID, "actualMinutes": 20},
        ]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries(work, slots))

    def test_refuses_duplicate_slot_profile_pairs(self):
        slots = self._slots_by_id(_slot(SLOT_ID))
        work = [
            {"slotId": SLOT_ID, "profileId": PROFILE_ID, "actualMinutes": 10},
            {"slotId": SLOT_ID, "profileId": PROFILE_ID, "actualMinutes": 20},
        ]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries(work, slots))

    def test_the_same_profile_in_two_slots_is_fine(self):
        slots = self._slots_by_id(_slot(SLOT_ID), _slot(OTHER_SLOT_ID))
        work = [
            {"slotId": SLOT_ID, "profileId": PROFILE_ID, "actualMinutes": 10},
            {"slotId": OTHER_SLOT_ID, "profileId": PROFILE_ID, "actualMinutes": 10},
        ]
        assert len(sas.validate_work_entries(work, slots)) == 2

    def test_refuses_malformed_entries(self):
        slots = self._slots_by_id(_slot(SLOT_ID))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries(["nope"], slots))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries([{}], slots))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sas.validate_work_entries([{"slotId": "  ", "profileId": PROFILE_ID, "actualMinutes": 1}], slots),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: sas.validate_work_entries([{"slotId": SLOT_ID, "profileId": "", "actualMinutes": 1}], slots),
        )

    def test_unknown_slots_are_not_found(self):
        _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: sas.validate_work_entries(
                [{"slotId": "SLOT#ghost", "profileId": PROFILE_ID, "actualMinutes": 1}], {}
            ),
        )

    def test_minutes_must_be_a_bounded_true_int(self):
        slots = self._slots_by_id(_slot(SLOT_ID))
        base = {"slotId": SLOT_ID, "profileId": PROFILE_ID}
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries([{**base, "actualMinutes": -1}], slots)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries([{**base, "actualMinutes": 181}], slots)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries([{**base, "actualMinutes": True}], slots)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries([{**base, "actualMinutes": 10.5}], slots)
        )
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: sas.validate_work_entries([base], slots))


class TestParticipantSignupProjection:
    FORBIDDEN = ("confirmedByAccountId", "confirmedAt", "actorAccountId", "createdAt", "updatedAt")

    def test_projects_exactly_the_eight_allowed_keys(self):
        row = {
            "showAndSellId": EVENT_ID,
            "slotId": SLOT_ID,
            "unitCampaignId": "UC#1",
            "profileId": PROFILE_ID,
            "campaignId": "CAMP#1",
            "status": "CONFIRMED",
            "actualMinutes": 90,
            "version": 3,
            "confirmedByAccountId": "ACCOUNT#scout",
            "confirmedAt": "2026-01-15T10:00:00Z",
            "actorAccountId": "ACCOUNT#scout",
            "createdAt": "2026-01-15T09:00:00Z",
            "updatedAt": "2026-01-15T10:00:00Z",
        }
        projected = sas.project_participant_signup(row)
        assert projected == {
            "showAndSellId": EVENT_ID,
            "slotId": SLOT_ID,
            "unitCampaignId": "UC#1",
            "profileId": PROFILE_ID,
            "campaignId": "CAMP#1",
            "status": "CONFIRMED",
            "actualMinutes": 90,
            "version": 3,
        }
        for field in self.FORBIDDEN:
            assert field not in projected

    def test_missing_fields_project_as_none_keys(self):
        projected = sas.project_participant_signup({})
        assert len(projected) == 8
        assert all(value is None for value in projected.values())


class TestOpportunityProjection:
    FORBIDDEN = (
        "stock",
        "allocations",
        "sales",
        "buyerAccountId",
        "cash",
        "actorAccountId",
        "otherScoutSignups",
        "confirmedByAccountId",
    )

    def test_projects_exactly_the_sixteen_opportunity_keys(self):
        event = {
            "showAndSellId": EVENT_ID,
            "unitId": "UNIT#1",
            "unitCampaignId": "UC#1",
            "locationName": "Market Hall",
            "address": "12 Main St",
            "startAt": EVENT_START,
            "endAt": EVENT_END,
            "slots": [{"slotId": SLOT_ID}],
            "weOweEnabled": True,
            "stock": 5,
            "allocations": [{"productId": PRODUCT_ID}],
            "sales": 3,
            "buyerAccountId": "ACCOUNT#buyer",
            "cash": 100,
            "actorAccountId": "ACCOUNT#admin",
            "otherScoutSignups": [{"profileId": "PROFILE#other"}],
            "confirmedByAccountId": "ACCOUNT#admin",
        }
        projected = sas.project_show_and_sell_opportunity(
            event,
            unit_display_name="Downtown Kitchen",
            unit_timezone="America/New_York",
            campaign_name="January Campaign",
            effective_status="ACTIVE",
            my_signups=[{"slotId": SLOT_ID, "status": "CONFIRMED"}],
            catalog_products=[{"productId": PRODUCT_ID, "productName": "Widget", "priceCents": 1500}],
            unit_payment_methods=[{"paymentMethodId": "BUILTIN#CASH", "displayName": "Cash", "isActive": True}],
        )
        assert set(projected) == {
            "showAndSellId",
            "unitId",
            "unitDisplayName",
            "unitTimezone",
            "unitCampaignId",
            "campaignName",
            "locationName",
            "address",
            "startAt",
            "endAt",
            "effectiveStatus",
            "slots",
            "mySignups",
            "weOweEnabled",
            "catalogProducts",
            "unitPaymentMethods",
        }
        assert projected["showAndSellId"] == EVENT_ID
        assert projected["unitDisplayName"] == "Downtown Kitchen"
        assert projected["unitTimezone"] == "America/New_York"
        assert projected["campaignName"] == "January Campaign"
        assert projected["effectiveStatus"] == "ACTIVE"
        assert projected["mySignups"] == [{"slotId": SLOT_ID, "status": "CONFIRMED"}]
        assert projected["weOweEnabled"] is True
        assert projected["catalogProducts"] == [{"productId": PRODUCT_ID, "productName": "Widget", "priceCents": 1500}]
        assert projected["unitPaymentMethods"] == [
            {"paymentMethodId": "BUILTIN#CASH", "displayName": "Cash", "isActive": True}
        ]
        for field in self.FORBIDDEN:
            assert field not in projected

    def test_booth_sheet_extras_default_to_empty_and_copy_the_loaded_rows(self):
        bare = sas.project_show_and_sell_opportunity(
            {"weOweEnabled": True},
            unit_display_name="Downtown Kitchen",
            unit_timezone="America/New_York",
            campaign_name="January Campaign",
            effective_status="SCHEDULED",
            my_signups=[],
        )
        assert bare["weOweEnabled"] is True
        assert bare["catalogProducts"] == []
        assert bare["unitPaymentMethods"] == []
        products = [{"productId": PRODUCT_ID, "productName": "Widget", "priceCents": 1500}]
        methods = [{"paymentMethodId": "PM#1", "displayName": "Venmo", "isActive": True}]
        loaded = sas.project_show_and_sell_opportunity(
            {},
            unit_display_name="Downtown Kitchen",
            unit_timezone="America/New_York",
            campaign_name="January Campaign",
            effective_status="SCHEDULED",
            my_signups=[],
            catalog_products=products,
            unit_payment_methods=methods,
        )
        assert loaded["weOweEnabled"] is False  # the event row lacks the flag
        assert loaded["catalogProducts"] == products
        assert loaded["unitPaymentMethods"] == methods
        # The projection copies the lists: the caller's rows are never aliased.
        assert loaded["catalogProducts"] is not products
        assert loaded["unitPaymentMethods"] is not methods

    def test_missing_event_fields_project_as_none_keys(self):
        projected = sas.project_show_and_sell_opportunity(
            {},
            unit_display_name="Downtown Kitchen",
            unit_timezone="America/New_York",
            campaign_name="January Campaign",
            effective_status="SCHEDULED",
            my_signups=[],
        )
        assert len(projected) == 16
        assert projected["effectiveStatus"] == "SCHEDULED"
        assert projected["locationName"] is None
        assert projected["weOweEnabled"] is False
        assert projected["catalogProducts"] == []
        assert projected["unitPaymentMethods"] == []
