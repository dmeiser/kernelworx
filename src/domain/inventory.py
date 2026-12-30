from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.errors import AppError, ErrorCode
else:  # pragma: no cover
    try:
        from utils.errors import AppError, ErrorCode
    except ModuleNotFoundError:
        from ..utils.errors import AppError, ErrorCode

MAX_REASON_LENGTH = 500
MAX_MOVEMENT_QTY = 1_000_000
MAX_COUNCIL_ON_ORDER_QTY = 1_000_000
MAX_IDEMPOTENCY_KEY_LENGTH = 128
MAX_CUSTODY_RETURN_BATCH_ITEMS = 29

FULFILLMENT_SOURCES: frozenset[str] = frozenset({"KERNEL_STOCK", "SCOUT_CUSTODY", "COUNCIL_DIRECT", "EXTERNAL_COUNCIL"})
MANUAL_FULFILLMENT_SOURCES: frozenset[str] = frozenset({"KERNEL_STOCK", "COUNCIL_DIRECT"})
MOVEMENT_TYPES: frozenset[str] = frozenset(
    {
        "RECEIPT",
        "ADJUSTMENT",
        "COUNCIL_ON_ORDER_UPDATED",
        "COUNCIL_ON_ORDER_ADJUSTMENT",
        "CUSTODY_ISSUE",
        "CUSTODY_RETURN",
        "SCOUT_CUSTODY_ORDER_FULFILLMENT",
        "ORDER_FULFILLMENT_KERNEL_STOCK",
        "ORDER_FULFILLMENT_SCOUT_CUSTODY",
        "ORDER_FULFILLMENT_COUNCIL_DIRECT",
        "ORDER_FULFILLMENT_EXTERNAL_COUNCIL",
        "ORDER_FULFILLMENT_REVERSAL",
        "EVENT_ASSIGN",
        "EVENT_RELEASE",
        "EVENT_RETURN_VARIANCE",
        "EVENT_ALLOCATION_RELEASE",
        "EVENT_AUTO_REDUCE",
        "SHOW_AND_SELL_FINALIZATION_VARIANCE",
        "SHOW_AND_SELL_SALE",
        "SHOW_AND_SELL_SALE_CORRECTION",
        "SHOW_AND_SELL_SALE_VOID",
        "WE_OWE_RESERVE",
        "WE_OWE_RELEASE",
        "WE_OWE_FULFILLMENT",
        "WE_OWE_EXTERNAL_FULFILLMENT",
        "WE_OWE_CANCEL",
    }
)

_BUCKET_DELTA_MULTIPLIERS: dict[str, tuple[int, int, int, int]] = {
    "RECEIPT": (1, 0, 0, 0),
    "ADJUSTMENT": (1, 0, 0, 0),
    "ORDER_FULFILLMENT_KERNEL_STOCK": (1, 0, 0, 0),
    "SHOW_AND_SELL_SALE": (1, 0, 0, 0),
    "SHOW_AND_SELL_SALE_CORRECTION": (1, 0, 0, 0),
    "SHOW_AND_SELL_SALE_VOID": (1, 0, 0, 0),
    "SHOW_AND_SELL_FINALIZATION_VARIANCE": (1, 0, 0, 0),
    "EVENT_RETURN_VARIANCE": (1, 0, 0, 0),
    "WE_OWE_FULFILLMENT": (1, 0, 0, 0),
    "COUNCIL_ON_ORDER_UPDATED": (0, 0, 1, 0),
    "COUNCIL_ON_ORDER_ADJUSTMENT": (0, 0, 1, 0),
    "CUSTODY_ISSUE": (1, 0, 0, -1),
    "CUSTODY_RETURN": (1, 0, 0, -1),
    "SCOUT_CUSTODY_ORDER_FULFILLMENT": (0, 0, 0, 1),
    "ORDER_FULFILLMENT_SCOUT_CUSTODY": (0, 0, 0, 1),
    "WE_OWE_RESERVE": (0, -1, 0, 0),
    "WE_OWE_RELEASE": (0, -1, 0, 0),
}


@dataclass(frozen=True)
class ProductBalance:
    product_id: str
    kernel_physical_qty: int = 0
    sold_in_possession_qty: int = 0
    council_on_order_qty: int = 0
    version: int = 0


@dataclass(frozen=True)
class ProductPosition:
    product_id: str
    product_name: str
    price_cents: int
    kernel_physical_qty: int
    sold_in_possession_qty: int
    council_on_order_qty: int
    version: int
    sellable_kernel_qty: int
    assigned_open_qty: int
    unassigned_kernel_qty: int
    assignment_overage_qty: int
    with_scout_qty: int
    total_unit_owned_undelivered_qty: int
    unfulfilled_individual_order_qty: int
    open_we_owe_remaining_qty: int
    open_we_owe_reserved_qty: int
    actual_council_demand_qty: int
    physical_stock_council_need: int
    after_assignments_council_need: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "productId": self.product_id,
            "productName": self.product_name,
            "priceCents": self.price_cents,
            "kernelPhysicalQty": self.kernel_physical_qty,
            "soldInPossessionQty": self.sold_in_possession_qty,
            "councilOnOrderQty": self.council_on_order_qty,
            "version": self.version,
            "sellableKernelQty": self.sellable_kernel_qty,
            "assignedOpenQty": self.assigned_open_qty,
            "unassignedKernelQty": self.unassigned_kernel_qty,
            "assignmentOverageQty": self.assignment_overage_qty,
            "withScoutQty": self.with_scout_qty,
            "totalUnitOwnedUndeliveredQty": self.total_unit_owned_undelivered_qty,
            "unfulfilledIndividualOrderQty": self.unfulfilled_individual_order_qty,
            "openWeOweRemainingQty": self.open_we_owe_remaining_qty,
            "openWeOweReservedQty": self.open_we_owe_reserved_qty,
            "actualCouncilDemandQty": self.actual_council_demand_qty,
            "physicalStockCouncilNeed": self.physical_stock_council_need,
            "afterAssignmentsCouncilNeed": self.after_assignments_council_need,
        }


@dataclass(frozen=True)
class AllocationWindow:
    show_and_sell_id: str
    product_id: str
    start_at_iso: str
    end_at_iso: str
    remaining_qty: int


@dataclass(frozen=True)
class AllocationCheckResult:
    concurrent_peak_qty: int
    sequential_total_qty: int
    exceeds_concurrent: bool
    sequential_warning_qty: int


@dataclass(frozen=True)
class AutoReductionStep:
    show_and_sell_id: str
    product_id: str
    previous_remaining_qty: int
    new_remaining_qty: int
    reduction_qty: int


def compute_product_position(
    *,
    product_id: str,
    product_name: str,
    price_cents: int,
    balance: ProductBalance | None = None,
    assigned_open_qty: int = 0,
    with_scout_qty: int = 0,
    unfulfilled_individual_order_qty: int = 0,
    open_we_owe_remaining_qty: int = 0,
    open_we_owe_reserved_qty: int = 0,
) -> ProductPosition:
    bal = balance if balance is not None else ProductBalance(product_id=product_id)
    sellable_kernel_qty = bal.kernel_physical_qty - bal.sold_in_possession_qty
    unassigned_kernel_qty = max(0, sellable_kernel_qty - assigned_open_qty)
    assignment_overage_qty = max(0, assigned_open_qty - sellable_kernel_qty)
    total_unit_owned_undelivered_qty = bal.kernel_physical_qty + with_scout_qty
    uncovered_we_owe_qty = max(0, open_we_owe_remaining_qty - open_we_owe_reserved_qty)
    actual_council_demand_qty = unfulfilled_individual_order_qty + uncovered_we_owe_qty
    physical_stock_council_need = max(0, actual_council_demand_qty - sellable_kernel_qty)
    after_assignments_council_need = max(0, actual_council_demand_qty - unassigned_kernel_qty)
    return ProductPosition(
        product_id=product_id,
        product_name=product_name,
        price_cents=price_cents,
        kernel_physical_qty=bal.kernel_physical_qty,
        sold_in_possession_qty=bal.sold_in_possession_qty,
        council_on_order_qty=bal.council_on_order_qty,
        version=bal.version,
        sellable_kernel_qty=sellable_kernel_qty,
        assigned_open_qty=assigned_open_qty,
        unassigned_kernel_qty=unassigned_kernel_qty,
        assignment_overage_qty=assignment_overage_qty,
        with_scout_qty=with_scout_qty,
        total_unit_owned_undelivered_qty=total_unit_owned_undelivered_qty,
        unfulfilled_individual_order_qty=unfulfilled_individual_order_qty,
        open_we_owe_remaining_qty=open_we_owe_remaining_qty,
        open_we_owe_reserved_qty=open_we_owe_reserved_qty,
        actual_council_demand_qty=actual_council_demand_qty,
        physical_stock_council_need=physical_stock_council_need,
        after_assignments_council_need=after_assignments_council_need,
    )


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _require_strict_int(raw: Any, label: str) -> int:
    # bool subclasses int in Python, so reject it explicitly.
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")
    return raw


def _parse_iso_instant(raw: str, label: str) -> datetime:
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a valid ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a valid ISO-8601 timestamp") from None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _parse_window_interval(window: AllocationWindow) -> tuple[datetime, datetime]:
    start_dt = _parse_iso_instant(window.start_at_iso, "startAt")
    end_dt = _parse_iso_instant(window.end_at_iso, "endAt")
    if end_dt <= start_dt:
        raise AppError(ErrorCode.INVALID_INPUT, "endAt must be after startAt")
    qty = _require_strict_int(window.remaining_qty, "remainingQty")
    if qty < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "remainingQty must be non-negative")
    return start_dt, end_dt


def _collect_sweep_events(windows: Sequence[AllocationWindow]) -> tuple[list[tuple[datetime, int, int]], int]:
    events: list[tuple[datetime, int, int]] = []
    sequential_total = 0
    for window in windows:
        start_dt, end_dt = _parse_window_interval(window)
        if window.remaining_qty > 0:
            # Order END (0) before START (1) so adjacent windows (end == start) are sequential.
            events.append((start_dt, 1, window.remaining_qty))
            events.append((end_dt, 0, -window.remaining_qty))
            sequential_total += window.remaining_qty
    return events, sequential_total


def _compute_concurrent_peak(events: list[tuple[datetime, int, int]]) -> int:
    events.sort(key=lambda item: (item[0], item[1]))
    running = 0
    peak = 0
    for _, _, delta in events:
        running += delta
        if running > peak:
            peak = running
    return peak


def evaluate_allocation_windows(
    sellable_kernel_qty: int,
    existing_windows: Sequence[AllocationWindow],
    proposed_window: AllocationWindow,
) -> AllocationCheckResult:
    _parse_window_interval(proposed_window)
    active_windows = [
        window
        for window in existing_windows
        if window.product_id == proposed_window.product_id
        and window.show_and_sell_id != proposed_window.show_and_sell_id
    ]
    active_windows.append(proposed_window)
    events, sequential_total = _collect_sweep_events(active_windows)
    concurrent_peak = _compute_concurrent_peak(events)
    available = max(0, sellable_kernel_qty)
    return AllocationCheckResult(
        concurrent_peak_qty=concurrent_peak,
        sequential_total_qty=sequential_total,
        exceeds_concurrent=concurrent_peak > available,
        sequential_warning_qty=max(0, sequential_total - available),
    )


def _assert_single_product_allocations(open_allocations: Sequence[AllocationWindow]) -> None:
    product_ids = {window.product_id for window in open_allocations}
    if len(product_ids) > 1:
        raise AppError(ErrorCode.INVALID_INPUT, "All allocations must belong to the same productId")


def _validate_positive_allocations(
    open_allocations: Sequence[AllocationWindow],
) -> list[tuple[datetime, datetime, AllocationWindow]]:
    positive: list[tuple[datetime, datetime, AllocationWindow]] = []
    for window in open_allocations:
        start_dt, end_dt = _parse_window_interval(window)
        if window.remaining_qty > 0:
            positive.append((start_dt, end_dt, window))
    return positive


def _clipped_peak_on_window(
    accepted: Sequence[tuple[datetime, datetime, int]],
    w_start: datetime,
    w_end: datetime,
) -> int:
    events: list[tuple[datetime, int, int]] = []
    for a_start, a_end, qty in accepted:
        if a_end > w_start and w_end > a_start:
            events.append((max(a_start, w_start), 1, qty))
            events.append((min(a_end, w_end), 0, -qty))
    return _compute_concurrent_peak(events)


def _overall_peak(positive: Sequence[tuple[datetime, datetime, AllocationWindow]]) -> int:
    events: list[tuple[datetime, int, int]] = []
    for start_dt, end_dt, window in positive:
        events.append((start_dt, 1, window.remaining_qty))
        events.append((end_dt, 0, -window.remaining_qty))
    return _compute_concurrent_peak(events)


def _prune_expired_accepted(
    accepted: Sequence[tuple[datetime, datetime, int]],
    w_start: datetime,
) -> list[tuple[datetime, datetime, int]]:
    return [entry for entry in accepted if entry[1] > w_start]


def _reduce_sorted_allocations(
    available: int,
    positive: Sequence[tuple[datetime, datetime, AllocationWindow]],
) -> tuple[AutoReductionStep, ...]:
    accepted: list[tuple[datetime, datetime, int]] = []
    steps: list[AutoReductionStep] = []
    for w_start, w_end, window in positive:
        accepted = _prune_expired_accepted(accepted, w_start)
        peak_on_w = _clipped_peak_on_window(accepted, w_start, w_end)
        kept = min(window.remaining_qty, max(0, available - peak_on_w))
        if kept < window.remaining_qty:
            steps.append(
                AutoReductionStep(
                    show_and_sell_id=window.show_and_sell_id,
                    product_id=window.product_id,
                    previous_remaining_qty=window.remaining_qty,
                    new_remaining_qty=kept,
                    reduction_qty=window.remaining_qty - kept,
                )
            )
        if kept > 0:
            accepted.append((w_start, w_end, kept))
    return tuple(steps)


def filter_later_open_allocations(
    open_allocations: Sequence[AllocationWindow],
    *,
    finalized_start_at: str,
) -> list[AllocationWindow]:
    threshold = _parse_iso_instant(finalized_start_at, "finalizedStartAt")
    return [window for window in open_allocations if _parse_iso_instant(window.start_at_iso, "startAt") >= threshold]


def plan_allocation_auto_reduction(
    sellable_kernel_qty: int,
    open_allocations: Sequence[AllocationWindow],
) -> tuple[AutoReductionStep, ...]:
    _assert_single_product_allocations(open_allocations)
    positive = _validate_positive_allocations(open_allocations)
    available = max(0, sellable_kernel_qty)
    if _overall_peak(positive) <= available:
        return ()
    positive.sort(key=lambda item: (item[0], item[1], item[2].show_and_sell_id))
    return _reduce_sorted_allocations(available, positive)


def validate_positive_qty(raw: Any, label: str = "quantity", max_value: int = MAX_MOVEMENT_QTY) -> int:
    value = _require_strict_int(raw, label)
    if not 1 <= value <= max_value:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be between 1 and {max_value}")
    return value


def validate_non_zero_delta(raw: Any, label: str = "quantityDelta", max_abs: int = MAX_MOVEMENT_QTY) -> int:
    value = _require_strict_int(raw, label)
    if value == 0 or abs(value) > max_abs:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a non-zero integer within +/-{max_abs}")
    return value


def validate_non_negative_qty(raw: Any, label: str = "quantity", max_value: int = MAX_COUNCIL_ON_ORDER_QTY) -> int:
    value = _require_strict_int(raw, label)
    if not 0 <= value <= max_value:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be between 0 and {max_value}")
    return value


def _normalize_reason_text(raw: Any) -> str:
    if not isinstance(raw, str) or _has_control_chars(raw):
        raise AppError(ErrorCode.INVALID_INPUT, "reason must be a valid string")
    return raw.strip()


def validate_reason(raw: Any, *, required: bool) -> str:
    cleaned = "" if raw is None else _normalize_reason_text(raw)
    if required and not cleaned:
        raise AppError(ErrorCode.INVALID_INPUT, "reason is required")
    if len(cleaned) > MAX_REASON_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, f"reason must be at most {MAX_REASON_LENGTH} characters")
    return cleaned


def validate_fulfillment_source(raw: Any) -> str:
    if not isinstance(raw, str) or raw not in FULFILLMENT_SOURCES:
        raise AppError(ErrorCode.INVALID_INPUT, "source must be KERNEL_STOCK, SCOUT_CUSTODY, or EXTERNAL_COUNCIL")
    return raw


def validate_manual_fulfillment_source(raw: Any) -> str:
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, "source must be KERNEL_STOCK or COUNCIL_DIRECT")
    normalized = "COUNCIL_DIRECT" if raw == "EXTERNAL_COUNCIL" else raw
    if normalized not in MANUAL_FULFILLMENT_SOURCES:
        raise AppError(ErrorCode.INVALID_INPUT, "source must be KERNEL_STOCK or COUNCIL_DIRECT")
    return normalized


def derive_movement_bucket_deltas(
    movement_type: str, quantity_delta: int, *, source: str | None = None
) -> tuple[int, int, int, int]:
    if movement_type == "ORDER_FULFILLMENT_REVERSAL":
        if source == "KERNEL_STOCK":
            return (quantity_delta, 0, 0, 0)
        if source == "SCOUT_CUSTODY":
            return (0, 0, 0, quantity_delta)
        return (0, 0, 0, 0)
    mp, ms, mc, mu = _BUCKET_DELTA_MULTIPLIERS.get(movement_type, (0, 0, 0, 0))
    return (mp * quantity_delta, ms * quantity_delta, mc * quantity_delta, mu * quantity_delta)


def format_movement_deltas(
    physical_delta: int,
    sold_in_possession_delta: int,
    council_on_order_delta: int,
    custody_delta: int,
) -> str:
    parts = [
        f"{label} {delta:+d}"
        for label, delta in (
            ("Physical", physical_delta),
            ("In Possession", sold_in_possession_delta),
            ("On Order", council_on_order_delta),
            ("Custody", custody_delta),
        )
        if delta != 0
    ]
    return ", ".join(parts) if parts else "No stock changes"


_FORBIDDEN_IDEMPOTENCY_CHARS: frozenset[str] = frozenset({"#", "/", "\\"})


def validate_optional_idempotency_key(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or _has_control_chars(raw):
        raise AppError(ErrorCode.INVALID_INPUT, "idempotencyKey must be a valid string")
    cleaned = raw.strip()
    if not 1 <= len(cleaned) <= MAX_IDEMPOTENCY_KEY_LENGTH:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"idempotencyKey must be between 1 and {MAX_IDEMPOTENCY_KEY_LENGTH} characters",
        )
    if not _FORBIDDEN_IDEMPOTENCY_CHARS.isdisjoint(cleaned):
        raise AppError(ErrorCode.INVALID_INPUT, "idempotencyKey contains invalid characters")
    return cleaned


def validate_expected_version(raw: Any, label: str = "expectedVersion", *, default: int | None = None) -> int:
    if raw is None and default is not None:
        return default
    value = _require_strict_int(raw, label)
    if value < 0:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a non-negative integer")
    return value
