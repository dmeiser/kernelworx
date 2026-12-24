from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence, cast

from . import unit_common as _uc
from .show_and_sell_common import (
    campaign_product_names,
    event_allocation_row,
    require_event_finalization_feasible,
    require_read_version,
    section_balance,
)
from .show_and_sell_sales import re_finalization_obligation_extra_actions

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.allocation_models import AllocationChange, AllocationTarget, ConcurrentConflict

AppError = _uc.AppError
allocation_models = _uc.allocation_models
ErrorCode = _uc.ErrorCode
IdempotentMutationRunner = _uc.IdempotentMutationRunner
SHOW_AND_SELL_ID_ARGUMENT = _uc.SHOW_AND_SELL_ID_ARGUMENT
WritePlan = _uc.WritePlan
campaign_admin_guard = _uc.campaign_admin_guard
idempotency_key = _uc.idempotency_key
number = _uc.number
once = _uc.once
optional_argument = _uc.optional_argument
replay = _uc.replay
require_catalog_products = _uc.require_catalog_products
require_input = _uc.require_input
require_unit_admin_or_not_found = _uc.require_unit_admin_or_not_found
resource_id = _uc.resource_id
get_logger = _uc.get_logger
inventory_models = _uc.inventory_models
cursor_scope = _uc.cursor_scope
decode_string_cursor = _uc.decode_string_cursor
keyset_page_response = _uc.keyset_page_response
parse_page_cursor = _uc.parse_page_cursor
parse_page_limit = _uc.parse_page_limit
position_payload = _uc.position_payload
show_and_sell_marker = _uc.show_and_sell_marker
show_and_sell_models = _uc.show_and_sell_models
unit_campaign_models = _uc.unit_campaign_models
utc_now_iso = _uc.utc_now_iso

ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD = "assignShowAndSellInventory"


EVENT_INVENTORY_ALLOCATIONS_FIELD = "eventInventoryAllocations"


_ALLOCATION_FILTER_ORDER: tuple[str, ...] = ("productId", "showAndSellId", "status")


def _assignment_targets(payload: Mapping[str, Any]) -> List[AllocationTarget]:
    return cast(
        "List[AllocationTarget]",
        allocation_models.normalize_allocation_targets(payload.get("items")),
    )


def _assignment_sections(
    unit_campaign_id: str, product_ids: Sequence[str]
) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    return dict(inventory_models.campaign_product_sections(unit_campaign_id, product_ids))


def _refuse_concurrent_over_assignment(conflict: ConcurrentConflict) -> None:
    raise AppError(
        ErrorCode.CONFLICT,
        allocation_models.conflict_message(conflict),
        details={
            "subcode": allocation_models.CONCURRENT_OVER_ASSIGNMENT,
            "productId": conflict.product_id,
            "currentStockQty": conflict.current_stock_qty,
            "assignedQty": conflict.assigned_qty,
            "overageQty": conflict.overage_qty,
            "at": conflict.at,
        },
    )


def _plan_live_assignments(
    event_row: Mapping[str, Any],
    targets: Sequence[AllocationTarget],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    event_id: str,
) -> List[AllocationChange]:
    existing_by_product = {
        target.product_id: event_allocation_row(
            sections[target.product_id]["allocations"],
            event_id,
        )
        for target in targets
    }
    changes: List[AllocationChange] = allocation_models.plan_allocation_targets(event_row, targets, existing_by_product)
    for change in changes:
        section = sections[change.product_id]
        existing = existing_by_product[change.product_id]
        conflict = allocation_models.concurrent_conflict(
            product_id=change.product_id,
            sellable_qty=inventory_models.sellable_kernel_qty(section_balance(section)),
            start_at=change.start_at,
            end_at=change.end_at,
            remaining_qty=change.remaining_qty,
            other_allocations=[row for row in section["allocations"] if row is not existing],
            current_allocation=existing,
        )
        if conflict is not None:
            _refuse_concurrent_over_assignment(conflict)
    return changes


def _stage_assignment_writes(
    plan: Any,
    event_row: Mapping[str, Any],
    changes: Sequence[AllocationChange],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    *,
    event_id: str,
    product_ids: Sequence[str],
    expected_version: int,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> None:
    for change in changes:
        section = sections[change.product_id]
        balance = section_balance(section)
        balance_version: Optional[int] = None
        if balance is not None:
            balance_expected_version = number(balance[inventory_models.VERSION_ATTRIBUTE])
            balance_version = balance_expected_version + 1
            plan.add(
                *inventory_models.inventory_balance_delta_action(
                    unit_campaign_id=change.unit_campaign_id,
                    product_id=change.product_id,
                    existing=balance,
                    expected_version=balance_expected_version,
                    now_iso=now_iso,
                )
            )
        if change.creates_row:
            plan.add(
                *show_and_sell_models.put_allocation_action(
                    inventory_models.build_event_inventory_allocation_item(
                        unit_campaign_id=change.unit_campaign_id,
                        product_id=change.product_id,
                        show_and_sell_id=change.show_and_sell_id,
                        start_at=change.start_at,
                        end_at=change.end_at,
                        allocated_qty=change.allocated_qty,
                        status=change.status,
                        sold_qty=change.sold_qty,
                        released_qty=change.released_qty,
                        now_iso=now_iso,
                    )
                )
            )
        else:
            existing = event_allocation_row(section["allocations"], event_id)
            if existing is None:  # pragma: no cover - the planner only answers "update" for a row it read
                raise AppError(
                    ErrorCode.INTERNAL_ERROR,
                    f"{change.product_id} allocation row disappeared between this request's read and its write",
                )
            plan.add(
                *show_and_sell_models.assignment_allocation_action(
                    allocation=existing,
                    allocated_qty=change.allocated_qty,
                    remaining_qty=change.remaining_qty,
                    updated_at=now_iso,
                )
            )
        plan.add(
            *show_and_sell_models.event_assignment_movement_action(
                event=event_row,
                product_id=change.product_id,
                movement_type=change.movement_type,
                assigned_delta=change.assigned_delta,
                inventory_version=balance_version,
                actor_account_id=caller_id,
                occurred_at=now_iso,
                idempotency_key=idempotency_key,
            )
        )
    plan.add(
        *show_and_sell_models.assignment_event_action(
            show_and_sell_id=event_id,
            expected_version=expected_version,
            product_ids=product_ids,
            updated_by_account_id=caller_id,
            updated_at=now_iso,
        )
    )


def _assignment_answer(event_row: Mapping[str, Any]) -> Dict[str, Any]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    unit_campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    sections = inventory_models.campaign_product_sections(unit_campaign_id, product_ids)
    product_names = campaign_product_names(unit_campaign_id)
    allocations: List[Dict[str, Any]] = []
    positions: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    for product_id in product_ids:
        section = sections[product_id]
        allocations.extend(
            show_and_sell_models.allocation_payload(row)
            for row in section["allocations"]
            if str(row.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE) or "") == event_id
        )
        positions.append(position_payload(unit_campaign_id, product_id, section))
        warning = allocation_models.sequential_warning(
            product_id=product_id,
            sellable_qty=inventory_models.sellable_kernel_qty(section_balance(section)),
            allocations=section["allocations"],
            product_name=product_names.get(product_id),
        )
        if warning is not None:
            warnings.append(warning)
    return {"allocations": allocations, "inventoryPositions": positions, "warnings": warnings}


def _load_assignment_answer(stored_id: str) -> Dict[str, Any]:
    return _assignment_answer(show_and_sell_models.load_show_and_sell_or_not_found(stored_id))


def assign_show_and_sell_inventory(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    event_id = resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _uc.expected_version(payload)
    targets = _assignment_targets(payload)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(
        caller_id=caller_id,
        operation=ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
        scope=event_id,
        idempotency_key=key,
    )
    replayed = replay(runner, keys, fingerprint, ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD, _load_assignment_answer)
    if replayed is not None:
        return replayed

    require_read_version(event_row, expected_version)
    state = show_and_sell_models.require_editable(event_row)
    reopened = state == show_and_sell_models.STATUS_REOPENED
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(campaign_id)
    require_catalog_products(campaign, [target.product_id for target in targets])
    sections = _assignment_sections(campaign_id, [target.product_id for target in targets])
    now_iso = utc_now_iso()

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=event_id)
    if reopened:
        product_ids = allocation_models.draft_product_ids(event_row, targets)
        require_event_finalization_feasible(
            event_row,
            len(product_ids),
            product_ids=product_ids,
            re_finalization_obligation_actions=re_finalization_obligation_extra_actions(event_row),
        )
        plan.add(
            *show_and_sell_models.assignment_draft_action(
                show_and_sell_id=event_id,
                expected_version=expected_version,
                product_ids=product_ids,
                draft=allocation_models.draft_allocation_targets(event_row, targets),
                updated_by_account_id=caller_id,
                updated_at=now_iso,
            )
        )
        changes: List[AllocationChange] = []
    else:
        changes = _plan_live_assignments(event_row, targets, sections, event_id)
        product_ids = allocation_models.planned_product_ids(event_row, changes)
        created_product_ids = [change.product_id for change in changes if change.creates_row]
        require_event_finalization_feasible(
            event_row,
            len(product_ids),
            product_ids=product_ids,
            extra_open_product_ids=created_product_ids,
        )
        _stage_assignment_writes(
            plan,
            event_row,
            changes,
            sections,
            event_id=event_id,
            product_ids=product_ids,
            expected_version=expected_version,
            caller_id=caller_id,
            idempotency_key=key,
            now_iso=now_iso,
        )

    build_result = once(lambda: _load_assignment_answer(event_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_load_assignment_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    log.info(
        "Show & Sell inventory assigned",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        products=len(changes),
        warnings=len(answer["warnings"]),
        draft_only=reopened,
    )
    return answer


def _allocation_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    for name in ("productId", "showAndSellId"):
        raw = optional_argument(event, name)
        values[name] = None if raw is None else inventory_models.normalize_inventory_id(raw, name)
    raw_status = optional_argument(event, "status")
    values["status"] = None if raw_status is None else inventory_models.normalize_allocation_status(raw_status)
    return values


def event_inventory_allocations(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    filters = _allocation_filters(event)
    token = "#".join("" if filters[name] is None else str(filters[name]) for name in _ALLOCATION_FILTER_ORDER)
    scope = cursor_scope(f"{EVENT_INVENTORY_ALLOCATIONS_FIELD}#{unit_campaign_id}#{token}")
    page_arg = _uc.page_argument(event)
    limit = parse_page_limit(page_arg)
    boundary = decode_string_cursor(scope, parse_page_cursor(page_arg), expected_count=1)
    rows, has_more = inventory_models.campaign_allocation_rows_page(
        unit_campaign_id,
        product_id=filters["productId"],
        show_and_sell_id=filters["showAndSellId"],
        status=filters["status"],
        limit=limit,
        start_sk=boundary[0] if boundary else None,
    )
    page = dict(
        keyset_page_response(
            rows,
            has_more=has_more,
            scope=scope,
            boundary_of=lambda row: [str(row["sk"])],
        )
    )
    page["items"] = [show_and_sell_models.allocation_payload(row) for row in page["items"]]
    return page
