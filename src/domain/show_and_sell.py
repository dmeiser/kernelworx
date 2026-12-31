"""Pure validation and derivation rules for the Show & Sell domain.

This module is deliberately dependency-free: no boto3, no botocore, and no
AWS service clients -- only the Python standard library plus the shared
timestamp vocabulary (``domain.inventory``) and the error vocabulary
(``utils.errors``), reached through the repo's dual-import fallback so the
module resolves under both the Lambda zip layout (top-level ``utils``
package) and the unit-test layout (``src`` package).

A Show & Sell event reserves unit stock for a time window, hosts
capacity-limited signup slots, and lets scouts confirm the work they put in.
Every rule here is pure: validate inputs, derive an effective status, plan
an allocation movement, or project a participant-safe view of a stored row.
Nothing in this module touches the network or a database.
"""

from collections.abc import Collection
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from .inventory import canonical_utc_iso

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from utils.errors import AppError, ErrorCode
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.errors import AppError, ErrorCode

# Guard rails shared by every Show & Sell write.
MAX_LOCATION_NAME_LEN = 120
MAX_ADDRESS_LEN = 300
MAX_SLOT_LABEL_LEN = 100
MAX_SLOTS = 20
MIN_SLOT_CAPACITY = 1
MAX_SLOT_CAPACITY = 100
MAX_ALLOCATION_QTY = 1_000_000
# One slot is reserved for the event row itself when the allocation write
# is batched with it, keeping the batch under DynamoDB's 25-item cap.
MAX_ALLOCATION_BATCH = 28
# 98 puts + 1 event update + 1 idempotency marker = 100, the exact DynamoDB tx cap.
MAX_WORK_BATCH = 98

# How a finalized event's stock movement is split between participants.
VALID_SPLIT_METHODS = frozenset({"EQUAL", "TIME_WORKED"})

# Stored statuses that are returned verbatim and never derived from a window.
LOCKED_STATUSES = frozenset({"FINALIZED", "CANCELLED"})

# Stored statuses whose events may still accept work confirmations.
WORK_CONFIRMABLE_STATUSES = frozenset({"ACTIVE", "ENDED", "REOPENED"})

# The explicit stored statuses that override any window-derived status.
_EXPLICIT_STATUSES = frozenset({"CANCELLED", "FINALIZED", "REOPENED"})

# The derived window statuses.
STATUS_SCHEDULED = "SCHEDULED"
STATUS_ACTIVE = "ACTIVE"
STATUS_ENDED = "ENDED"

# The only stock-movement types the allocation planner emits.
MOVEMENT_EVENT_ASSIGN = "EVENT_ASSIGN"
MOVEMENT_EVENT_RELEASE = "EVENT_RELEASE"

# Allocation-row statuses.
STATUS_OPEN = "OPEN"
STATUS_RELEASED = "RELEASED"

# The one commitment status that participates in overlap scans.
_ACTIVE_COMMITMENT_STATUS = "ACTIVE"

# Whole minutes and seconds in microseconds -- duration math never touches floats.
_MINUTE_MICROSECONDS = 60_000_000
_SECOND_MICROSECONDS = 1_000_000
_DAY_MICROSECONDS = 86_400_000_000


def _parse_canonical(value: str) -> datetime:
    """Parse a canonical UTC instant as produced by ``canonical_utc_iso``."""
    return datetime.fromisoformat(value)


def _require_text(value: Any, field: str) -> str:
    """Require non-blank text and return it trimmed."""
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a non-empty string")
    return value.strip()


def _require_bounded_text(value: Any, field: str, limit: int) -> str:
    """Require trimmed non-blank text no longer than ``limit`` characters."""
    cleaned = _require_text(value, field)
    if len(cleaned) > limit:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be at most {limit} characters")
    return cleaned


def _require_true_int(value: Any, field: str) -> int:
    """Require a true int -- bool is NOT an int here -- and return it."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be an integer")
    return value


def _require_int_in_range(value: Any, low: int, high: int, field: str) -> int:
    """Require a true int inside [low, high]; return it."""
    number = _require_true_int(value, field)
    if not low <= number <= high:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be between {low} and {high}")
    return number


def validate_location_name(raw: Any) -> str:
    """A location name: trimmed, non-blank, and at most MAX_LOCATION_NAME_LEN."""
    return _require_bounded_text(raw, "Location name", MAX_LOCATION_NAME_LEN)


def validate_optional_address(raw: Any) -> str | None:
    """An optional address: None or blank resolve to None, else trimmed text."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Address must be a string")
    cleaned = raw.strip()
    if not cleaned:
        return None
    return _require_bounded_text(cleaned, "Address", MAX_ADDRESS_LEN)


def validate_split_method(raw: Any, default: str) -> str:
    """Resolve the split method: None means the default, else a known method."""
    if raw is None:
        return default
    if not isinstance(raw, str) or raw not in VALID_SPLIT_METHODS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Split method must be one of: {', '.join(sorted(VALID_SPLIT_METHODS))}",
        )
    return raw


def validate_event_window(start_at: Any, end_at: Any) -> tuple[str, str]:
    """Canonicalize one event window and require it to run forward."""
    start = canonical_utc_iso(start_at)
    end = canonical_utc_iso(end_at)
    if _parse_canonical(start) >= _parse_canonical(end):
        raise AppError(ErrorCode.INVALID_INPUT, "Event end must be after event start")
    return start, end


def derive_effective_status(stored_status: str, start_at: str, end_at: str, now_iso: str) -> str:
    """Derive the status a caller sees for one event.

    Explicit statuses (CANCELLED, FINALIZED, REOPENED) are returned
    verbatim. Otherwise the canonical ``now_iso`` is compared against the
    half-open window ``[start_at, end_at)``: before it the event is
    SCHEDULED, inside it ACTIVE, and at or past its end ENDED.
    """
    if stored_status in _EXPLICIT_STATUSES:
        return stored_status
    start = _parse_canonical(start_at)
    end = _parse_canonical(end_at)
    now = _parse_canonical(now_iso)
    if now < start:
        return STATUS_SCHEDULED
    if now < end:
        return STATUS_ACTIVE
    return STATUS_ENDED


def require_not_locked(effective_status: str, action: str) -> None:
    """Refuse an action against a FINALIZED or CANCELLED event."""
    if effective_status in LOCKED_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Cannot {action} a {effective_status} Show & Sell event",
        )


def require_work_confirmable(effective_status: str) -> None:
    """Refuse work confirmation unless the event's status allows it."""
    if effective_status not in WORK_CONFIRMABLE_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Work cannot be confirmed while the Show & Sell event is {effective_status}",
        )


def validate_cancel_event(effective_status: str, reason: Any) -> str | None:
    """Validate one cancellation against the event's effective status.

    Cancellation is available on every event that is neither FINALIZED nor
    CANCELLED (``LOCKED_STATUSES``): SCHEDULED (window not open), ACTIVE
    (window open), ENDED (window closed, not yet finalized), and REOPENED
    (a finalized event whose approval was suspended and whose credits were
    rolled back). A FINALIZED event is financially settled -- reopen it
    before cancelling; a CANCELLED event is terminal, so a second
    cancellation is refused instead of repeated. The reason is OPTIONAL:
    None or blank text resolves to None (no reason recorded), and any other
    value is trimmed bounded text.

    Status is only the first precondition. Cancellation unwinds the event's
    own stock and commitment state (allocations, signups, commitments) and
    never touches the financial ledger, so the handler layer additionally
    refuses to cancel an event that still carries live (non-voided) sales,
    open We Owe obligations, or net stock return variance recorded by a prior
    (suspended) finalization: a reopen rolls the credits back but leaves the
    finalization's ``BAL#`` return-variance adjustments in place, so such an
    event must have its sales voided or finalized, its obligations fulfilled
    or voided, or be re-finalized first. See
    ``handlers.show_and_sell_operations._require_cancellable_ledger``.
    """
    require_not_locked(effective_status, "cancel")
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Cancellation reason must be a string")
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_ADDRESS_LEN:
        raise AppError(ErrorCode.INVALID_INPUT, f"Cancellation reason must be at most {MAX_ADDRESS_LEN} characters")
    return cleaned


def validate_optional_event_window(start_at: Any, end_at: Any) -> tuple[str, str] | None:
    """Validate an optional reschedule window: both ends together, or neither.

    ``None`` for both ends means "not rescheduling"; providing exactly one
    end is INVALID_INPUT -- the window moves as a pair or not at all. A
    complete pair is canonicalized and required to run forward exactly like
    ``validate_event_window``.
    """
    if start_at is None and end_at is None:
        return None
    if start_at is None or end_at is None:
        raise AppError(ErrorCode.INVALID_INPUT, "Event startAt and endAt must be provided together")
    return validate_event_window(start_at, end_at)


def _validate_allocation_item(item: Any, catalog_product_ids: Collection[str]) -> tuple[str, int]:
    """Validate one allocation-batch entry against the unit catalog."""
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each allocation item must be an object")
    product_id = _require_text(item.get("productId"), "Allocation item productId")
    if product_id not in catalog_product_ids:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Allocation item product {product_id} is not in the unit catalog",
        )
    quantity = _require_int_in_range(item.get("quantity"), 0, MAX_ALLOCATION_QTY, "Allocation item quantity")
    return product_id, quantity


def _require_allocation_batch_shape(items: Any) -> None:
    """The batch must be a non-empty list no larger than MAX_ALLOCATION_BATCH."""
    if not isinstance(items, list) or not items:
        raise AppError(ErrorCode.INVALID_INPUT, "Allocation items must be a non-empty list")
    if len(items) > MAX_ALLOCATION_BATCH:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"An allocation batch is limited to {MAX_ALLOCATION_BATCH} items",
        )


def _reject_duplicate_allocation_products(validated: list[tuple[str, int]]) -> None:
    """Refuse a batch that lists the same product twice; ids are unique per batch."""
    product_ids = [product_id for product_id, _ in validated]
    if len(set(product_ids)) != len(product_ids):
        raise AppError(ErrorCode.INVALID_INPUT, "Allocation batch contains duplicate product ids")


def validate_allocation_batch(items: Any, catalog_product_ids: Collection[str]) -> list[tuple[str, int]]:
    """Validate one atomic allocation batch (ALLOC-01..03).

    The batch is a non-empty list of at most MAX_ALLOCATION_BATCH entries,
    each naming a unique catalog product with a true-int quantity in
    0..MAX_ALLOCATION_QTY -- zero is a legitimate release-to-zero request.
    """
    _require_allocation_batch_shape(items)
    validated = [_validate_allocation_item(item, catalog_product_ids) for item in items]
    _reject_duplicate_allocation_products(validated)
    return validated


def plan_allocation_update(existing: dict[str, Any], target_qty: Any) -> dict[str, Any]:
    """Plan the allocation-row update that moves ``remainingQty`` to ``target_qty``.

    ``existing`` is the current row (or ``{}`` for a new row). The plan
    reports the new quantities, the new row status, and the stock-movement
    type the ledger must record -- or a ``None`` movement when the target
    equals the current remaining quantity (a no-op). Raising above the
    remaining quantity is an EVENT_ASSIGN; lowering it (to zero or not)
    is an EVENT_RELEASE, and hitting zero releases the whole remainder.
    """
    target = _require_true_int(target_qty, "Target quantity")
    if target < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "Target quantity must not be negative")
    old_allocated = existing.get("allocatedQty", 0)
    old_sold = existing.get("soldQty", 0)
    old_released = existing.get("releasedQty", 0)
    old_remaining = existing.get("remainingQty", 0)
    old_status = existing.get("status", STATUS_OPEN)
    return _plan_row(target, old_allocated, old_sold, old_released, old_remaining, old_status)


def _plan_row(
    target: int,
    old_allocated: int,
    old_sold: int,
    old_released: int,
    old_remaining: int,
    old_status: str,
) -> dict[str, Any]:
    """The three-way rule: assign up, release down, or no-op."""
    if target == old_remaining:
        return {
            "allocatedQty": old_allocated,
            "soldQty": old_sold,
            "releasedQty": old_released,
            "remainingQty": old_remaining,
            "status": old_status,
            "movementType": None,
        }
    if target > old_remaining:
        delta = target - old_remaining
        return {
            "allocatedQty": old_allocated + delta,
            "soldQty": old_sold,
            "releasedQty": old_released,
            "remainingQty": target,
            "status": STATUS_OPEN,
            "movementType": MOVEMENT_EVENT_ASSIGN,
        }
    drop = old_remaining - target
    return {
        "allocatedQty": old_allocated,
        "soldQty": old_sold,
        "releasedQty": old_released + drop,
        "remainingQty": target,
        "status": STATUS_RELEASED if target == 0 else STATUS_OPEN,
        "movementType": MOVEMENT_EVENT_RELEASE,
    }


def _effective_allocations(
    open_allocations: list[dict[str, Any]],
    target_event_id: str,
    target_start_at: str,
    target_end_at: str,
    target_remaining_qty: int,
) -> list[tuple[Any, Any, Any, Any]]:
    """The merged (event, start, end, qty) view the sweep line runs on.

    The target event's existing entry is replaced by the candidate window
    when the candidate carries quantity, and removed entirely when it does
    not (a zero-remaining candidate releases the event's allocation).
    """
    kept: list[tuple[Any, Any, Any, Any]] = [
        (item.get("showAndSellId"), item.get("startAt"), item.get("endAt"), item.get("remainingQty"))
        for item in open_allocations
        if item.get("showAndSellId") != target_event_id
    ]
    if target_remaining_qty > 0:
        kept.append((target_event_id, target_start_at, target_end_at, target_remaining_qty))
    return kept


def _max_concurrent(assignments: list[tuple[Any, Any, Any, Any]]) -> int:
    """Peak concurrent quantity across half-open windows, via a sweep line.

    Each window contributes an END event ``(end, 0, -qty)`` and a START
    event ``(start, 1, +qty)``; the order tag makes END (0) strictly
    precede START (1) at equal instants, so adjacent windows like
    ``[09:00, 12:00)`` and ``[12:00, 15:00)`` never count as overlapping.
    """
    events: list[tuple[str, int, int]] = []
    for _event_id, start_at, end_at, qty in assignments:
        events.append((canonical_utc_iso(end_at), 0, -qty))
        events.append((canonical_utc_iso(start_at), 1, qty))
    events.sort()
    peak = 0
    running = 0
    for _time, _order, delta in events:
        running += delta
        peak = max(peak, running)
    return peak


def _require_concurrent_capacity(product_id: str, available: int, assignments: list[tuple[Any, Any, Any, Any]]) -> None:
    """Refuse a candidate whose windows would overlap beyond the sellable stock."""
    peak = _max_concurrent(assignments)
    if peak > available:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Product {product_id} cannot take this allocation: {peak} units would be "
            f"concurrently assigned but only {available} sellable kernel stock exists",
        )


def _sequential_over_assignment(
    product_id: str,
    product_name: str,
    available: int,
    assignments: list[tuple[Any, Any, Any, Any]],
) -> dict[str, Any] | None:
    """Warn (never refuse) when sequential windows together over-assign stock."""
    total_assigned = sum(qty for _event_id, _start_at, _end_at, qty in assignments)
    if total_assigned <= available:
        return None
    return {
        "code": "SEQUENTIAL_OVER_ASSIGNMENT",
        "productId": product_id,
        "productName": product_name,
        "sellableKernelQty": available,
        "totalAssignedQty": total_assigned,
        "overageQty": total_assigned - available,
        "message": f"Product {product_name} has {total_assigned} units assigned across its "
        f"open windows but only {available} sellable kernel stock",
    }


def evaluate_product_allocation_window(
    *,
    product_id: str,
    product_name: str,
    sellable_kernel_qty: int,
    open_allocations: list[dict[str, Any]],
    target_event_id: str,
    target_start_at: str,
    target_end_at: str,
    target_remaining_qty: int,
) -> dict[str, Any] | None:
    """Evaluate one candidate allocation against the product's open windows.

    A candidate that would push CONCURRENT assignments above the sellable
    kernel stock is a CONFLICT -- the windows overlap, so the stock truly
    cannot cover them. A candidate whose TOTAL assigned quantity exceeds
    the stock -- legitimately so, because the windows are sequential --
    comes back as a SEQUENTIAL_OVER_ASSIGNMENT warning instead.
    """
    available = max(0, sellable_kernel_qty)
    assignments = _effective_allocations(
        open_allocations,
        target_event_id,
        target_start_at,
        target_end_at,
        target_remaining_qty,
    )
    if target_remaining_qty > 0:
        _require_concurrent_capacity(product_id, available, assignments)
    return _sequential_over_assignment(product_id, product_name, available, assignments)


def _resolve_unit_timezone(unit_timezone: str) -> tzinfo:
    """The unit's IANA zone; a blank or unknown name falls back to UTC."""
    name = str(unit_timezone or "").strip()
    if not name:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except ValueError, KeyError:
        return timezone.utc


def _wall_instant_on_date(wall: datetime, target_date: date, zone: tzinfo) -> datetime:
    """The aware instant of ``wall``'s local time on ``target_date``.

    A wall time the zone does not carry on that date -- a DST spring-forward
    gap -- is INVALID_INPUT; an ambiguous fall-back time resolves to its
    first occurrence (``fold=0``).
    """
    shifted = wall.replace(year=target_date.year, month=target_date.month, day=target_date.day, fold=0)
    round_trip = shifted.astimezone(timezone.utc).astimezone(zone)
    if round_trip.replace(tzinfo=None) != shifted.replace(tzinfo=None):
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "The rescheduled slot window lands on a nonexistent local time (DST spring-forward)",
        )
    return shifted


def _slot_instant(slot: dict[str, Any], field: str) -> datetime:
    """The stored slot's canonical instant for one window field."""
    value: Any = slot.get(field)
    return _parse_canonical(canonical_utc_iso(value))


def _shift_slot_to_date(slot: dict[str, Any], zone: tzinfo, date_shift: timedelta) -> dict[str, Any]:
    """One slot shifted by ``date_shift`` local days, preserving its local wall-clock times.

    A zero-day shift (a same-date window edit) returns the stored slot
    untouched -- no version bump, and ``fold=1`` or ``fold=0..fold=1`` slots
    on a DST fall-back day stay verbatim instead of re-resolving through
    ``fold=0``. When ``date_shift`` is non-zero, the slot shifts from ITS OWN
    local date (a Day-2+ slot on a legacy multi-day event stays Day-2+ onto
    the new window) and carries its day-delta onto the new dates. A shift
    landing the slot's end at or before its start (a DST fall-back collapse)
    is a CONFLICT, and the shifted window must still span whole minutes.
    """
    if not date_shift:
        return slot
    orig_start = _slot_instant(slot, "startAt")
    orig_end = _slot_instant(slot, "endAt")
    start_local = orig_start.astimezone(zone)
    end_local = orig_end.astimezone(zone)
    day_delta = (end_local.date() - start_local.date()).days
    start_date = start_local.date() + date_shift
    end_date = start_date + timedelta(days=day_delta)
    start = _wall_instant_on_date(start_local, start_date, zone)
    end = _wall_instant_on_date(end_local, end_date, zone)
    if end <= start:
        raise AppError(
            ErrorCode.CONFLICT,
            "The rescheduled slot window collapsed: the shifted slot's end is not after its start",
        )
    _require_whole_minute_span(start, end)
    return {
        **slot,
        "startAt": canonical_utc_iso(start),
        "endAt": canonical_utc_iso(end),
        "version": int(slot.get("version", 0)) + 1,
    }


def _require_slot_within_window(slot: dict[str, Any], new_start: datetime, new_end: datetime) -> None:
    """Every slot must sit inside the updated event window, half-open at both ends."""
    start = _slot_instant(slot, "startAt")
    end = _slot_instant(slot, "endAt")
    if start < new_start or end > new_end:
        raise AppError(ErrorCode.CONFLICT, "Every slot must fall within the updated Show & Sell window")


def plan_rescheduled_slots(
    slots: list[dict[str, Any]],
    old_start_at: str,
    new_start_at: str,
    new_end_at: str,
    unit_timezone: str,
) -> list[dict[str, Any]]:
    """Plan the event's slot list after its window moves to ``[new_start_at, new_end_at]``.

    Every slot shifts by the unit timezone's local-date delta between the
    old and new window starts (``new_date - old_date``), preserving its local
    wall-clock times, its own date offset from the old start (a Day-2+ slot
    on a legacy multi-day event stays Day-2+), and its day-delta. A shifted
    slot whose window collapses to zero or negative duration (a DST fall-back
    edge) is a CONFLICT, a wall time the zone does not carry on the new date
    (a DST spring-forward gap) is INVALID_INPUT, and every slot's window must
    still sit inside the updated event window or the plan is refused with a
    CONFLICT. Slots whose canonical instants do not change keep their stored
    shape and versions.
    """
    zone = _resolve_unit_timezone(unit_timezone)
    new_start = _parse_canonical(canonical_utc_iso(new_start_at))
    new_end = _parse_canonical(canonical_utc_iso(new_end_at))
    old_date = _parse_canonical(canonical_utc_iso(old_start_at)).astimezone(zone).date()
    new_date = new_start.astimezone(zone).date()
    date_shift = new_date - old_date
    planned: list[dict[str, Any]] = []
    for slot in slots:
        moved = _shift_slot_to_date(slot, zone, date_shift)
        _require_slot_within_window(moved, new_start, new_end)
        planned.append(moved)
    return planned


def _span_microseconds(start: datetime, end: datetime) -> int:
    """Exact integer microseconds between two instants -- never floats."""
    delta = end - start
    return delta.days * _DAY_MICROSECONDS + delta.seconds * _SECOND_MICROSECONDS + delta.microseconds


def _require_whole_minute_span(start: datetime, end: datetime) -> int:
    """Require a whole-minute span of at least one minute; return the minutes."""
    microseconds = _span_microseconds(start, end)
    if microseconds < _MINUTE_MICROSECONDS or microseconds % _MINUTE_MICROSECONDS != 0:
        raise AppError(ErrorCode.INVALID_INPUT, "Slot window must span at least one whole minute")
    return microseconds // _MINUTE_MICROSECONDS


def slot_duration_minutes(start_at: Any, end_at: Any) -> int:
    """Whole minutes between two canonical UTC instants, at least one minute.

    Sub-minute spans and non-whole-minute spans are INVALID_INPUT: a slot
    is a whole number of minutes by contract.
    """
    start = _parse_canonical(canonical_utc_iso(start_at))
    end = _parse_canonical(canonical_utc_iso(end_at))
    return _require_whole_minute_span(start, end)


def _find_slot(existing_slots: list[dict[str, Any]], slot_id: str) -> dict[str, Any]:
    """Locate the stored slot; an absent id is NOT_FOUND."""
    for slot in existing_slots:
        if slot.get("slotId") == slot_id:
            return slot
    raise AppError(ErrorCode.NOT_FOUND, f"Slot {slot_id} does not exist on this event")


def _require_slot_room(slot_count: int) -> None:
    """A create needs room under the MAX_SLOTS cap."""
    if slot_count >= MAX_SLOTS:
        raise AppError(ErrorCode.CONFLICT, f"A Show & Sell event is limited to {MAX_SLOTS} slots")


def _require_version_match(expected_slot_version: Any, slot: dict[str, Any]) -> None:
    """The update must carry the true int version the slot currently holds."""
    expected = _require_true_int(expected_slot_version, "Expected slot version")
    if expected != slot.get("version"):
        raise AppError(ErrorCode.CONFLICT, "Slot version has changed; reload the slot and retry")


def _require_capacity_floor(capacity: int, slot: dict[str, Any]) -> None:
    """An update may never shrink a slot below its already-active signups."""
    if capacity < slot.get("activeCount", 0):
        raise AppError(ErrorCode.CONFLICT, "Slot capacity cannot drop below its active signups")


def _clean_optional_label(label: Any) -> str | None:
    """Optional slot label: None or blank resolve to None, else trimmed text."""
    if label is None:
        return None
    if not isinstance(label, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Slot label must be a string")
    cleaned = label.strip()
    if not cleaned:
        return None
    return _require_bounded_text(cleaned, "Slot label", MAX_SLOT_LABEL_LEN)


def _validate_slot_fields(
    *,
    event_start: datetime,
    event_end: datetime,
    start_at: Any,
    end_at: Any,
    capacity: Any,
    label: Any,
) -> dict[str, Any]:
    """The per-slot field validation shared by the single and bulk write paths.

    The window must run forward, sit inside the event window (half-open at
    both ends), and span whole minutes; the capacity is a true int in
    MIN_SLOT_CAPACITY..MAX_SLOT_CAPACITY; the label is optional bounded text.
    Returns the canonical write shape (``startAt``/``endAt``/``capacity``/``label``).
    """
    slot_start = _parse_canonical(canonical_utc_iso(start_at))
    slot_end = _parse_canonical(canonical_utc_iso(end_at))
    if slot_start >= slot_end or slot_start < event_start or slot_end > event_end:
        raise AppError(ErrorCode.INVALID_INPUT, "Slot window must run forward and sit inside the event window")
    _require_whole_minute_span(slot_start, slot_end)
    clean_capacity = _require_int_in_range(capacity, MIN_SLOT_CAPACITY, MAX_SLOT_CAPACITY, "Slot capacity")
    clean_label = _clean_optional_label(label)
    return {
        "startAt": canonical_utc_iso(start_at),
        "endAt": canonical_utc_iso(end_at),
        "capacity": clean_capacity,
        "label": clean_label,
    }


def validate_slot_upsert(
    *,
    event_start_at: Any,
    event_end_at: Any,
    existing_slots: list[dict[str, Any]],
    slot_id: str | None,
    label: Any,
    start_at: Any,
    end_at: Any,
    capacity: Any,
    expected_slot_version: Any,
) -> dict[str, Any]:
    """Validate one slot create-or-update (SLOT-01..04) and return its write shape.

    The window must sit inside the event window, span whole minutes, and
    carry a true-int capacity in MIN_SLOT_CAPACITY..MAX_SLOT_CAPACITY. A
    create needs room under MAX_SLOTS; an update must match the stored
    ``version`` (optimistic lock) and never shrink below ``activeCount``.
    """
    event_start = _parse_canonical(canonical_utc_iso(event_start_at))
    event_end = _parse_canonical(canonical_utc_iso(event_end_at))
    write = _validate_slot_fields(
        event_start=event_start,
        event_end=event_end,
        start_at=start_at,
        end_at=end_at,
        capacity=capacity,
        label=label,
    )
    if slot_id is None:
        _require_slot_room(len(existing_slots))
        return write
    slot = _find_slot(existing_slots, slot_id)
    _require_version_match(expected_slot_version, slot)
    _require_capacity_floor(write["capacity"], slot)
    return write


def validate_bulk_slot_create(
    *,
    event_start_at: Any,
    event_end_at: Any,
    existing_slots: list[dict[str, Any]],
    items: Any,
) -> list[dict[str, Any]]:
    """Validate one atomic bulk slot-creation batch and return the write shapes.

    The batch is a non-empty list of slot items that, together with the
    event's existing slots, fits under the MAX_SLOTS cap; every item must be
    an object passing the same per-slot field validation as
    ``validate_slot_upsert`` (window inside the event window, whole-minute
    span, bounded true-int capacity, optional label). The whole batch is
    validated before any write is queued, so a single malformed item refuses
    the entire creation atomically.
    """
    if not isinstance(items, list) or not items:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one slot is required")
    if len(existing_slots) + len(items) > MAX_SLOTS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Show & Sell events support at most {MAX_SLOTS} slots",
        )
    event_start = _parse_canonical(canonical_utc_iso(event_start_at))
    event_end = _parse_canonical(canonical_utc_iso(event_end_at))
    writes: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            raise AppError(ErrorCode.INVALID_INPUT, "Each slot item must be an object")
        writes.append(
            _validate_slot_fields(
                event_start=event_start,
                event_end=event_end,
                start_at=item.get("startAt"),
                end_at=item.get("endAt"),
                capacity=item.get("capacity"),
                label=item.get("label"),
            )
        )
    return writes


def validate_slot_delete(existing_slots: list[dict[str, Any]], slot_id: str) -> None:
    """A slot may only be deleted while nobody is signed up to it (SLOT-05)."""
    slot = _find_slot(existing_slots, slot_id)
    if slot.get("activeCount", 0) != 0:
        raise AppError(ErrorCode.CONFLICT, "Cannot delete a slot with active signups")


def intervals_overlap(start_a: Any, end_a: Any, start_b: Any, end_b: Any) -> bool:
    """Half-open overlap: canonical ``start_a < end_b and start_b < end_a``.

    Adjacent windows like ``[09:00, 12:00)`` and ``[12:00, 15:00)`` do NOT
    overlap -- an instant belongs to exactly one of them.
    """
    a_start = _parse_canonical(canonical_utc_iso(start_a))
    a_end = _parse_canonical(canonical_utc_iso(end_a))
    b_start = _parse_canonical(canonical_utc_iso(start_b))
    b_end = _parse_canonical(canonical_utc_iso(end_b))
    return a_start < b_end and b_start < a_end


def _commitment_skipped(
    commitment: dict[str, Any],
    exclude_event_id: str | None,
    exclude_slot_id: str | None,
) -> bool:
    """True when the commitment is the one being edited (self-conflict skip)."""
    if commitment.get("showAndSellId") != exclude_event_id:
        return False
    return exclude_slot_id is None or commitment.get("slotId") == exclude_slot_id


def _overlapping_active(commitment: dict[str, Any], window_start: datetime, window_end: datetime) -> bool:
    """True when an ACTIVE commitment's window overlaps the candidate window."""
    if commitment.get("status") != _ACTIVE_COMMITMENT_STATUS:
        return False
    commitment_start: Any = commitment.get("startAt")
    commitment_end: Any = commitment.get("endAt")
    start = _parse_canonical(canonical_utc_iso(commitment_start))
    end = _parse_canonical(canonical_utc_iso(commitment_end))
    return window_start < end and start < window_end


def find_conflicting_commitment(
    commitments: list[dict[str, Any]],
    new_start: Any,
    new_end: Any,
    *,
    exclude_event_id: str | None = None,
    exclude_slot_id: str | None = None,
) -> dict[str, Any] | None:
    """Find the first ACTIVE commitment that overlaps the new window.

    The commitment being edited is skipped via ``exclude_event_id`` /
    ``exclude_slot_id`` so an update never conflicts with itself. Only
    ACTIVE commitments participate; the first overlap wins.
    """
    window_start = _parse_canonical(canonical_utc_iso(new_start))
    window_end = _parse_canonical(canonical_utc_iso(new_end))
    for commitment in commitments:
        if _commitment_skipped(commitment, exclude_event_id, exclude_slot_id):
            continue
        if _overlapping_active(commitment, window_start, window_end):
            return commitment
    return None


_PROFILE_ID_PREFIX = "PROFILE#"


def _normalize_profile_id(profile_id: str) -> str:
    """The stored-shape profile id: ``PROFILE#``-prefixed, and idempotent."""
    return profile_id if profile_id.startswith(_PROFILE_ID_PREFIX) else f"{_PROFILE_ID_PREFIX}{profile_id}"


def _require_work_ids(entry: dict[str, Any]) -> tuple[str, str]:
    """The slot and profile ids of one work entry must be non-blank text."""
    return (
        _require_text(entry.get("slotId"), "Work entry slotId"),
        _require_text(entry.get("profileId"), "Work entry profileId"),
    )


def _slot_minutes(slot: dict[str, Any]) -> int:
    """The whole-minute duration of one stored slot."""
    return slot_duration_minutes(slot.get("startAt"), slot.get("endAt"))


def _require_minutes_within_slot(value: Any, slot: dict[str, Any]) -> int:
    """actualMinutes must be a true int in 0..the slot's whole-minute duration."""
    minutes = _require_true_int(value, "Work entry actualMinutes")
    duration = _slot_minutes(slot)
    if minutes < 0 or minutes > duration:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Work entry actualMinutes must be between 0 and {duration} for this slot",
        )
    return minutes


def _validate_work_entry(entry: Any, slots_by_id: dict[str, dict[str, Any]]) -> tuple[str, str, int]:
    """Validate one work-confirmation entry against the event's slots."""
    if not isinstance(entry, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each work entry must be an object")
    slot_id, profile_id = _require_work_ids(entry)
    slot = slots_by_id.get(slot_id)
    if slot is None:
        raise AppError(ErrorCode.NOT_FOUND, f"Slot {slot_id} does not exist on this event")
    minutes = _require_minutes_within_slot(entry.get("actualMinutes"), slot)
    return slot_id, _normalize_profile_id(profile_id), minutes


def _reject_duplicate_work_pairs(validated: list[tuple[str, str, int]]) -> None:
    """Refuse a batch that signs the same profile into the same slot twice."""
    seen: set[tuple[str, str]] = set()
    for slot_id, profile_id, _minutes in validated:
        pair = (slot_id, profile_id)
        if pair in seen:
            raise AppError(ErrorCode.INVALID_INPUT, f"Work batch contains duplicate entry for slot {slot_id}")
        seen.add(pair)


def validate_work_entries(work: Any, slots_by_id: dict[str, dict[str, Any]]) -> list[tuple[str, str, int]]:
    """Validate one work-confirmation batch and return normalized rows.

    Every entry names a known slot, a non-blank profile id, and a true-int
    ``actualMinutes`` in 0..the slot's whole-minute duration; (slotId,
    profileId) pairs are unique within the batch after profile ids are
    normalized to their stored ``PROFILE#`` shape. The batch is a non-empty
    list of at most MAX_WORK_BATCH entries.
    """
    if not isinstance(work, list) or not work:
        raise AppError(ErrorCode.INVALID_INPUT, "Work entries must be a non-empty list")
    if len(work) > MAX_WORK_BATCH:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"A work batch is limited to {MAX_WORK_BATCH} entries",
        )
    validated = [_validate_work_entry(entry, slots_by_id) for entry in work]
    _reject_duplicate_work_pairs(validated)
    return validated


_PARTICIPANT_SIGNUP_FIELDS = (
    "showAndSellId",
    "slotId",
    "unitCampaignId",
    "profileId",
    "campaignId",
    "status",
    "actualMinutes",
    "version",
)

_EVENT_OPPORTUNITY_FIELDS = (
    "showAndSellId",
    "unitId",
    "unitCampaignId",
    "locationName",
    "address",
    "startAt",
    "endAt",
    "slots",
)


def project_participant_signup(row: dict[str, Any]) -> dict[str, Any]:
    """The participant-safe projection of one signup row: exactly eight keys.

    The projection whitelists the fields a participant may see and never
    carries ``confirmedByAccountId``, ``confirmedAt``, ``actorAccountId``,
    ``createdAt``, or ``updatedAt`` -- actor and audit fields stay
    server-side.
    """
    return {field: row.get(field) for field in _PARTICIPANT_SIGNUP_FIELDS}


def project_show_and_sell_opportunity(
    event: dict[str, Any],
    *,
    unit_display_name: str,
    unit_timezone: str,
    campaign_name: str,
    effective_status: str,
    my_signups: list[dict[str, Any]],
    catalog_products: list[dict[str, Any]] | None = None,
    unit_payment_methods: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The exact 16-key ``ShowAndSellOpportunity`` shape and nothing more.

    Stock, allocations, sales, buyer identity, cash, actor fields, and
    other-scout data are never part of this projection -- the whitelist
    below is the entire contract. The booth-sheet extras (``weOweEnabled``,
    ``catalogProducts``, ``unitPaymentMethods``) are always present: the
    first derives from the event row, and the two list extras default to
    empty arrays so a caller that has not loaded them stays schema-valid.
    """
    projected: dict[str, Any] = {field: event.get(field) for field in _EVENT_OPPORTUNITY_FIELDS}
    projected["unitDisplayName"] = unit_display_name
    projected["unitTimezone"] = unit_timezone
    projected["campaignName"] = campaign_name
    projected["effectiveStatus"] = effective_status
    projected["mySignups"] = my_signups
    projected["weOweEnabled"] = bool(event.get("weOweEnabled", False))
    projected["catalogProducts"] = list(catalog_products or [])
    projected["unitPaymentMethods"] = list(unit_payment_methods or [])
    return projected
