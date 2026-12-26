from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, List, Mapping, Optional, Sequence, Tuple

from .errors import AppError, ErrorCode
from .inventory_models import (
    ALLOCATED_QTY,
    ALLOCATION_OPEN,
    ASSIGNED_DELTA,
    EVENT_ASSIGN,
    EVENT_MANUAL_REDUCE,
    RELEASED_QTY,
    REMAINING_QTY,
    SOLD_QTY,
    assigned_open_qty,
    normalize_inventory_id,
    normalize_quantity,
)
from .show_and_sell_models import (
    ALLOCATION_DRAFT_ATTRIBUTE,
    END_AT_ATTRIBUTE,
    START_AT_ATTRIBUTE,
    STATUS_ATTRIBUTE,
    intervals_overlap,
    merge_product_ids,
)
from .unit_models import invalid_input

SEQUENTIAL_OVER_ASSIGNMENT = "SEQUENTIAL_OVER_ASSIGNMENT"

CONCURRENT_OVER_ASSIGNMENT = "CONCURRENT_OVER_ASSIGNMENT"

FINALIZATION_OVERHEAD_ACTIONS = 3
FINALIZATION_ACTIONS_PER_ALLOCATED_PRODUCT = 4

FINALIZATION_ACTIONS_PER_CONFIRMED_SIGNUP = 0
FINALIZATION_ACTIONS_PER_PARTICIPATING_SCOUT = 2
FINALIZATION_ACTIONS_PER_WE_OWE_OBLIGATION = 1
FINALIZATION_ACTIONS_PER_SALE = 0
FINALIZATION_ACTIONS_PER_REDUCTION = 2
FINALIZATION_ACTIONS_PER_COMPETING_EVENT = 1
RE_FINALIZATION_ACTIONS_PER_VERSION = 1
RE_FINALIZATION_ACTIONS_PER_CREDIT = 1

MOVEMENT_TYPE_BY_SIGN: dict[bool, str] = {True: EVENT_ASSIGN, False: EVENT_MANUAL_REDUCE}


@dataclass(frozen=True)
class AllocationTarget:
    product_id: str
    quantity: int


def normalize_allocation_targets(value: Any) -> List[AllocationTarget]:
    if not isinstance(value, (list, tuple)) or not value:
        raise invalid_input("items", "must contain at least one product target")
    targets: List[AllocationTarget] = []
    for entry in value:
        if not isinstance(entry, Mapping):
            raise invalid_input("items", "each item needs a productId and a quantity")
        product_id = normalize_inventory_id(entry.get("productId"), "productId")
        quantity = normalize_quantity(entry.get("quantity"), "quantity", minimum=0)
        targets.append(AllocationTarget(product_id=product_id, quantity=quantity))
    if len({target.product_id for target in targets}) != len(targets):
        raise invalid_input("items", "must not repeat a product")
    return targets


@dataclass(frozen=True)
class AllocationChange:
    product_id: str
    show_and_sell_id: str
    unit_campaign_id: str
    start_at: str
    end_at: str
    status: str
    allocated_qty: int
    sold_qty: int
    released_qty: int
    remaining_qty: int
    assigned_delta: int
    movement_type: str
    creates_row: bool
    expected_version: Optional[int]


def allocation_floor(row: Mapping[str, Any]) -> int:
    return int(row.get(SOLD_QTY) or 0) + int(row.get(RELEASED_QTY) or 0)


def _require_open_row(row: Mapping[str, Any], product_id: str) -> None:
    status = str(row.get(STATUS_ATTRIBUTE) or "")
    if status != ALLOCATION_OPEN:
        raise AppError(
            ErrorCode.CONFLICT,
            f"{product_id} is no longer assigned to this event ({status}); a released or cancelled allocation is not re-opened",
            details={"subcode": "ALLOCATION_CLOSED", "productId": product_id, "status": status},
        )


def _target_against_floor(target: AllocationTarget, existing: Mapping[str, Any]) -> int:
    floor = allocation_floor(existing)
    if target.quantity == 0:
        return floor
    if target.quantity < floor:
        raise invalid_input(
            "quantity",
            (
                f"cannot take {target.product_id} below the {floor} units this event has already "
                f"sold and released (soldQty + releasedQty)"
            ),
        )
    return target.quantity


def plan_allocation_target(
    event: Mapping[str, Any],
    target: AllocationTarget,
    existing: Optional[Mapping[str, Any]],
) -> Optional[AllocationChange]:
    event_id = str(event["showAndSellId"])
    start_at = str(event[START_AT_ATTRIBUTE])
    end_at = str(event[END_AT_ATTRIBUTE])
    if existing is None:
        if target.quantity == 0:
            return None
        return AllocationChange(
            product_id=target.product_id,
            show_and_sell_id=event_id,
            unit_campaign_id=str(event["unitCampaignId"]),
            start_at=start_at,
            end_at=end_at,
            status=ALLOCATION_OPEN,
            allocated_qty=target.quantity,
            sold_qty=0,
            released_qty=0,
            remaining_qty=target.quantity,
            assigned_delta=target.quantity,
            movement_type=EVENT_ASSIGN,
            creates_row=True,
            expected_version=None,
        )

    _require_open_row(existing, target.product_id)
    sold = int(existing.get(SOLD_QTY) or 0)
    released = int(existing.get(RELEASED_QTY) or 0)
    current = int(existing.get(ALLOCATED_QTY) or 0)
    allocated = _target_against_floor(target, existing)
    if allocated == current:
        return None
    delta = allocated - current
    return AllocationChange(
        product_id=target.product_id,
        show_and_sell_id=event_id,
        unit_campaign_id=str(event["unitCampaignId"]),
        start_at=start_at,
        end_at=end_at,
        status=str(existing.get(STATUS_ATTRIBUTE) or ALLOCATION_OPEN),
        allocated_qty=allocated,
        sold_qty=sold,
        released_qty=released,
        remaining_qty=allocated - sold - released,
        assigned_delta=delta,
        movement_type=MOVEMENT_TYPE_BY_SIGN[delta > 0],
        creates_row=False,
        expected_version=int(existing.get("version") or 1),
    )


def plan_allocation_targets(
    event: Mapping[str, Any],
    targets: Iterable[AllocationTarget],
    existing_by_product: Mapping[str, Optional[Mapping[str, Any]]],
) -> List[AllocationChange]:
    changes: List[AllocationChange] = []
    for target in targets:
        change = plan_allocation_target(event, target, existing_by_product.get(target.product_id))
        if change is not None:
            changes.append(change)
    return changes


def planned_product_ids(event: Mapping[str, Any], changes: Iterable[AllocationChange]) -> List[str]:
    additions = [change.product_id for change in changes if change.creates_row]
    return merge_product_ids(event.get("productIds"), additions)


def draft_allocation_targets(event: Mapping[str, Any], targets: Iterable[AllocationTarget]) -> dict[str, int]:
    stored = event.get(ALLOCATION_DRAFT_ATTRIBUTE)
    draft: dict[str, int] = {}
    if stored is not None:
        if not isinstance(stored, Mapping):
            raise invalid_input(ALLOCATION_DRAFT_ATTRIBUTE, "must be a map of product id to quantity")
        draft = {str(name): int(value) for name, value in stored.items()}
    for target in targets:
        draft[target.product_id] = target.quantity
    return draft


def draft_product_ids(event: Mapping[str, Any], targets: Iterable[AllocationTarget]) -> List[str]:
    return merge_product_ids(event.get("productIds"), [target.product_id for target in targets if target.quantity > 0])


@dataclass(frozen=True)
class ConcurrentConflict:
    product_id: str
    current_stock_qty: int
    assigned_qty: int
    overage_qty: int
    at: str


def allocation_interval(row: Mapping[str, Any]) -> Tuple[str, str]:
    return str(row[START_AT_ATTRIBUTE]), str(row[END_AT_ATTRIBUTE])


def overlapping_assigned_qty(at: str, allocations: Iterable[Mapping[str, Any]]) -> int:
    total = 0
    for row in allocations:
        if str(row.get(STATUS_ATTRIBUTE) or "") != ALLOCATION_OPEN:
            continue
        start_at, end_at = allocation_interval(row)
        if intervals_overlap(start_at, end_at, at, at) or start_at <= at < end_at:
            total += int(row.get(REMAINING_QTY) or 0)
    return total


def _committed_rows(allocations: Iterable[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    return [
        row
        for row in allocations
        if str(row.get(STATUS_ATTRIBUTE) or "") == ALLOCATION_OPEN and int(row.get(REMAINING_QTY) or 0) > 0
    ]


def _boundary_instants(allocations: Iterable[Mapping[str, Any]]) -> List[str]:
    instants: set[str] = set()
    for row in allocations:
        start_at, end_at = allocation_interval(row)
        instants.add(start_at)
        instants.add(end_at)
    return sorted(instants)


def peak_concurrent_assignment(allocations: Iterable[Mapping[str, Any]]) -> Tuple[int, str]:
    rows = list(allocations)
    peak, peak_at = 0, ""
    for at in _boundary_instants(rows):
        total = overlapping_assigned_qty(at, rows)
        if total > peak:
            peak, peak_at = total, at
    return peak, peak_at


def _worsened_instant(
    new_rows: Sequence[Mapping[str, Any]],
    old_rows: Sequence[Mapping[str, Any]],
    sellable_qty: int,
) -> Optional[Tuple[int, str]]:
    worst_qty, worst_at = 0, ""
    for at in _boundary_instants([*new_rows, *old_rows]):
        assigned = overlapping_assigned_qty(at, new_rows)
        if assigned <= sellable_qty or assigned <= overlapping_assigned_qty(at, old_rows):
            continue
        if assigned > worst_qty:
            worst_qty, worst_at = assigned, at
    return None if not worst_at else (worst_qty, worst_at)


def conflict_message(conflict: ConcurrentConflict) -> str:
    return (
        f"{conflict.product_id} cannot be assigned this way: {conflict.assigned_qty} units are "
        f"committed to overlapping events at {conflict.at}, against {conflict.current_stock_qty} "
        f"sellable, an overage of {conflict.overage_qty}"
    )


def _candidate_row(start_at: str, end_at: str, remaining_qty: int) -> List[Mapping[str, Any]]:
    if remaining_qty <= 0:
        return []
    return [
        {
            "candidate": True,
            STATUS_ATTRIBUTE: ALLOCATION_OPEN,
            START_AT_ATTRIBUTE: start_at,
            END_AT_ATTRIBUTE: end_at,
            REMAINING_QTY: remaining_qty,
        }
    ]


def concurrent_conflict(
    *,
    product_id: str,
    sellable_qty: int,
    start_at: str,
    end_at: str,
    remaining_qty: int,
    other_allocations: Iterable[Mapping[str, Any]],
    current_allocation: Optional[Mapping[str, Any]] = None,
) -> Optional[ConcurrentConflict]:
    others = _committed_rows(other_allocations)
    old_rows = others + _committed_rows(() if current_allocation is None else (current_allocation,))
    new_rows = others + _candidate_row(start_at, end_at, remaining_qty)
    worst = _worsened_instant(new_rows, old_rows, sellable_qty)
    if worst is None:
        return None
    assigned_qty, at = worst
    return ConcurrentConflict(
        product_id=product_id,
        current_stock_qty=sellable_qty,
        assigned_qty=assigned_qty,
        overage_qty=assigned_qty - sellable_qty,
        at=at,
    )


def sequential_warning(
    *,
    product_id: str,
    sellable_qty: int,
    allocations: Iterable[Mapping[str, Any]],
    product_name: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    assigned = assigned_open_qty(allocations)
    if assigned <= sellable_qty:
        return None
    overage = assigned - sellable_qty
    label = (product_name or "").strip() or product_id
    return {
        "code": SEQUENTIAL_OVER_ASSIGNMENT,
        "productId": product_id,
        "currentStockQty": sellable_qty,
        "assignedQty": assigned,
        "overageQty": overage,
        "message": (
            f"{label}: {assigned} units are assigned to Show & Sells of this campaign, but only "
            f"{sellable_qty} are sellable right now — {overage} more are assigned than the campaign holds."
        ),
    }


def reopen_retirement_actions(participating_scouts: int) -> int:
    return RE_FINALIZATION_ACTIONS_PER_VERSION + RE_FINALIZATION_ACTIONS_PER_CREDIT * participating_scouts


def minimum_finalization_action_count(
    allocated_product_count: int,
    *,
    confirmed_work_rows: int = 0,
    participating_scouts: int = 0,
    sale_count: int = 0,
    we_owe_count: int = 0,
    later_reduction_count: int = 0,
    competing_event_count: int = 0,
    re_finalization_obligation_actions: int = 0,
    re_approval_credit_count: Optional[int] = None,
) -> int:
    credits_to_retire = participating_scouts
    if re_approval_credit_count is not None:
        credits_to_retire = max(credits_to_retire, re_approval_credit_count)
    re_approval = reopen_retirement_actions(credits_to_retire)
    return (
        FINALIZATION_OVERHEAD_ACTIONS
        + FINALIZATION_ACTIONS_PER_ALLOCATED_PRODUCT * allocated_product_count
        + FINALIZATION_ACTIONS_PER_CONFIRMED_SIGNUP * confirmed_work_rows
        + FINALIZATION_ACTIONS_PER_PARTICIPATING_SCOUT * participating_scouts
        + FINALIZATION_ACTIONS_PER_SALE * sale_count
        + FINALIZATION_ACTIONS_PER_WE_OWE_OBLIGATION * we_owe_count
        + FINALIZATION_ACTIONS_PER_REDUCTION * later_reduction_count
        + FINALIZATION_ACTIONS_PER_COMPETING_EVENT * competing_event_count
        + re_finalization_obligation_actions
        + re_approval
    )


def require_finalization_feasible(
    allocated_product_count: int,
    max_actions: int,
    *,
    confirmed_work_rows: int = 0,
    participating_scouts: int = 0,
    sale_count: int = 0,
    we_owe_count: int = 0,
    later_reduction_count: int = 0,
    competing_event_count: int = 0,
    re_finalization_obligation_actions: int = 0,
    re_approval_credit_count: Optional[int] = None,
) -> None:
    planned = minimum_finalization_action_count(
        allocated_product_count,
        confirmed_work_rows=confirmed_work_rows,
        participating_scouts=participating_scouts,
        sale_count=sale_count,
        we_owe_count=we_owe_count,
        later_reduction_count=later_reduction_count,
        competing_event_count=competing_event_count,
        re_finalization_obligation_actions=re_finalization_obligation_actions,
        re_approval_credit_count=re_approval_credit_count,
    )
    if planned <= max_actions:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        (
            f"{allocated_product_count} allocated product(s) and this event's participant set would need "
            f"{planned} actions to finalize, over the {max_actions} a single transaction allows. Reduce this "
            "event's allocations, or clear confirmed work and signups that will not be needed."
        ),
        details={
            "subcode": ErrorCode.OPERATION_TOO_LARGE,
            "plannedActions": planned,
            "maxActions": max_actions,
            "allocatedProductCount": allocated_product_count,
            "confirmedWorkRows": confirmed_work_rows,
            "participatingScouts": participating_scouts,
            "laterReductionCount": later_reduction_count,
            "competingEventCount": competing_event_count,
            "reFinalizationObligationActions": re_finalization_obligation_actions,
            "reduction": "remove allocated products from this event until finalization fits",
        },
    )


def assigned_delta_of(action: Mapping[str, Any]) -> int:
    row: Mapping[str, Any] = action
    staged = action.get("Item")
    if isinstance(staged, Mapping):
        row = staged
    value = row.get(ASSIGNED_DELTA)
    if isinstance(value, Mapping):
        value = value.get("N")
    return int(value or 0)
