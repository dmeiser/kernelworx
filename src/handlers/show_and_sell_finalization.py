from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, cast

from . import unit_common as _uc
from .show_and_sell_common import (
    backfill_event_counts,
    campaign_product_names,
    competing_allocations,
    event_allocation_row,
    event_allocations_payload,
    event_detail,
    event_slots_payload,
    re_finalization_product_label,
    re_finalization_targets,
    require_read_version,
    section_balance,
    signup_profile_id,
    sold_qty_by_product,
)
from .show_and_sell_preview import eligible_work_from_signups, finalization_preview_for_row
from .show_and_sell_sales import (
    re_finalization_obligations,
    stage_obligation_writes,
    stage_sale_release_writes,
)

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.show_and_sell_sale_models import WeOweTarget

AbstractSet = _uc.AbstractSet
AppError = _uc.AppError
BotoCoreError = _uc.BotoCoreError
ClientError = _uc.ClientError
show_and_sell_sale_models = _uc.show_and_sell_sale_models
ErrorCode = _uc.ErrorCode
IdempotentMutationRunner = _uc.IdempotentMutationRunner
MAX_TRANSACTION_ACTIONS = _uc.MAX_TRANSACTION_ACTIONS
SHOW_AND_SELL_ID_ARGUMENT = _uc.SHOW_AND_SELL_ID_ARGUMENT
WritePlan = _uc.WritePlan
classify_transaction_error = _uc.classify_transaction_error
idempotency_key = _uc.idempotency_key
json = _uc.json
once = _uc.once
replay = _uc.replay
require_input = _uc.require_input
require_unit_admin_or_not_found = _uc.require_unit_admin_or_not_found
resource_id = _uc.resource_id
update_fingerprint = _uc.update_fingerprint
get_dynamodb_client = _uc.get_dynamodb_client
get_logger = _uc.get_logger
inventory_models = _uc.inventory_models
put_new_item_action = _uc.put_new_item_action
position_payload = _uc.position_payload
sale_payment_models = _uc.sale_payment_models
show_and_sell_finalization_models = _uc.show_and_sell_finalization_models
show_and_sell_marker = _uc.show_and_sell_marker
show_and_sell_models = _uc.show_and_sell_models
tables = _uc.tables
utc_now_iso = _uc.utc_now_iso
wire_key = _uc.wire_key
wire_value = _uc.wire_value

UPDATE_ROUNDING_DRAFT_FIELD = "updateShowAndSellRoundingDraft"


FINALIZE_SHOW_AND_SELL_FIELD = "finalizeShowAndSell"


def update_rounding_draft(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = update_fingerprint(payload)
    event_id = resource_id(payload, show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    expected_version = _uc.expected_version(payload)
    raw_assignments = payload.get("assignments")
    if not isinstance(raw_assignments, list) or not all(isinstance(entry, Mapping) for entry in raw_assignments):
        raise AppError(
            ErrorCode.INVALID_INPUT, "assignments is required and must be a list of {profileId, cents} entries"
        )
    normalized_entries = [
        {**entry, show_and_sell_models.PROFILE_ID_ATTRIBUTE: signup_profile_id(entry)} for entry in raw_assignments
    ]
    draft = show_and_sell_finalization_models.normalize_rounding_assignments(normalized_entries)

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(
        caller_id=caller_id, operation=UPDATE_ROUNDING_DRAFT_FIELD, scope=event_id, idempotency_key=key
    )
    replayed = replay(runner, keys, fingerprint, UPDATE_ROUNDING_DRAFT_FIELD, _rounding_draft_answer)
    if replayed is not None:
        return replayed

    require_read_version(event_row, expected_version)
    show_and_sell_models.require_editable(event_row)

    preview = finalization_preview_for_row(event_row)
    show_and_sell_finalization_models.validate_rounding_draft(
        draft,
        eligible_profile_ids=[str(row["profileId"]) for row in preview["baseAllocations"]],
        unassigned=int(preview["unassignedCents"]),
    )

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=event_id)
    plan.add(
        *show_and_sell_models.update_rounding_draft_action(
            show_and_sell_id=event_id,
            expected_version=expected_version,
            draft=draft,
            updated_by_account_id=caller_id,
            updated_at=utc_now_iso(),
        )
    )
    build_result = once(lambda: _rounding_draft_answer(event_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=UPDATE_ROUNDING_DRAFT_FIELD,
        fingerprint=fingerprint,
        result_id=event_id,
        load_result=_rounding_draft_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    updated = build_result()
    log.info(
        "Show & Sell rounding draft updated",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        version=updated["eventVersion"],
        participants=len(draft),
        assigned_cents=sum(draft.values()),
    )
    return updated


def _rounding_draft_answer(event_id: str) -> Dict[str, Any]:
    return finalization_preview_for_row(dict(show_and_sell_models.load_show_and_sell_or_not_found(event_id)))


def _parse_return_answers(raw_returns: Any) -> Dict[str, Tuple[int, Optional[str]]]:
    if not isinstance(raw_returns, list) or not all(isinstance(entry, Mapping) for entry in raw_returns):
        raise AppError(ErrorCode.INVALID_INPUT, "returns is required and must be a list of product returns")
    returns: Dict[str, Tuple[int, Optional[str]]] = {}
    for entry in raw_returns:
        product_id = inventory_models.normalize_inventory_id(entry.get("productId"), "returns.productId")
        if product_id in returns:
            raise AppError(
                ErrorCode.INVALID_INPUT, f"returns names {product_id} twice; one actual count is required per product"
            )
        returns[product_id] = (
            inventory_models.normalize_quantity(entry.get("actualQty"), "returns.actualQty"),
            entry.get("reason"),
        )
    return returns


def _parse_cash_answer(raw_cash: Any, calculated_cash: int) -> Dict[str, Any]:
    if not isinstance(raw_cash, Mapping) or "actualCashCents" not in raw_cash:
        raise AppError(ErrorCode.INVALID_INPUT, "cash.actualCashCents is required")
    return dict(
        show_and_sell_finalization_models.cash_reconciliation(
            calculated_expected_cents=calculated_cash,
            manual_adjustment_cents=raw_cash.get("manualAdjustmentCents", 0),
            manual_adjustment_reason=raw_cash.get("manualAdjustmentReason"),
            actual_cash_cents=raw_cash["actualCashCents"],
            discrepancy_explanation=raw_cash.get("discrepancyExplanation"),
        )
    )


def _parse_rounding_answer(raw_assignments: Any) -> Dict[str, int]:
    if not isinstance(raw_assignments, list) or not all(isinstance(entry, Mapping) for entry in raw_assignments):
        raise AppError(
            ErrorCode.INVALID_INPUT, "roundingAssignments is required and must be a list of {profileId, cents}"
        )
    normalized_entries = [
        {**entry, show_and_sell_models.PROFILE_ID_ATTRIBUTE: signup_profile_id(entry)} for entry in raw_assignments
    ]
    return dict(show_and_sell_finalization_models.normalize_rounding_assignments(normalized_entries))


def _finalization_input(
    payload: Mapping[str, Any], calculated_cash: int
) -> Tuple[Dict[str, Tuple[int, Optional[str]]], Dict[str, Any], Dict[str, int]]:
    return (
        _parse_return_answers(payload.get("returns")),
        _parse_cash_answer(payload.get("cash"), calculated_cash),
        _parse_rounding_answer(payload.get("roundingAssignments")),
    )


def _version_check(
    table_name: str, key: Mapping[str, str], expected_version: int, attribute: str = "version"
) -> Tuple[str, Dict[str, Any]]:
    return (
        "ConditionCheck",
        {
            "TableName": table_name,
            "Key": wire_key(dict(key)),
            "ConditionExpression": "#version = :expectedVersion",
            "ExpressionAttributeNames": {"#version": attribute},
            "ExpressionAttributeValues": {":expectedVersion": wire_value(expected_version)},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _put_new_row(table_name: str, row: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return cast(Tuple[str, Dict[str, Any]], put_new_item_action(table_name, row))


def _finalization_event_action(
    event_id: str, expected_version: int, finalization_id: str, caller_id: str, now_iso: str
) -> Tuple[str, Dict[str, Any]]:
    return (
        "Update",
        {
            "TableName": tables.show_and_sells.table_name,
            "Key": wire_key(show_and_sell_models.event_metadata_key(event_id)),
            "UpdateExpression": (
                "SET #status = :status, #approved = :approved, #latest = :latest, "
                "#version = :nextVersion, #updatedBy = :updatedBy, #updatedAt = :updatedAt "
                "REMOVE #allocationDraft"
            ),
            "ConditionExpression": "#version = :expectedVersion",
            "ExpressionAttributeNames": {
                "#status": show_and_sell_models.STATUS_ATTRIBUTE,
                "#approved": show_and_sell_models.APPROVED_FINALIZATION_ID_ATTRIBUTE,
                "#latest": show_and_sell_models.LATEST_FINALIZATION_ID_ATTRIBUTE,
                "#allocationDraft": show_and_sell_models.ALLOCATION_DRAFT_ATTRIBUTE,
                "#version": show_and_sell_models.VERSION_ATTRIBUTE,
                "#updatedBy": show_and_sell_models.UPDATED_BY_ATTRIBUTE,
                "#updatedAt": show_and_sell_models.UPDATED_AT_ATTRIBUTE,
            },
            "ExpressionAttributeValues": {
                ":status": wire_value(show_and_sell_models.STATUS_FINALIZED),
                ":approved": wire_value(finalization_id),
                ":latest": wire_value(finalization_id),
                ":expectedVersion": wire_value(expected_version),
                ":nextVersion": wire_value(expected_version + 1),
                ":updatedBy": wire_value(caller_id),
                ":updatedAt": wire_value(now_iso),
            },
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _finalized_event_row(
    event_row: Mapping[str, Any], expected_version: int, finalization_id: str, caller_id: str, now_iso: str
) -> Dict[str, Any]:
    row = dict(event_row)
    row[show_and_sell_models.STATUS_ATTRIBUTE] = show_and_sell_models.STATUS_FINALIZED
    row[show_and_sell_models.APPROVED_FINALIZATION_ID_ATTRIBUTE] = finalization_id
    row[show_and_sell_models.LATEST_FINALIZATION_ID_ATTRIBUTE] = finalization_id
    row[show_and_sell_models.VERSION_ATTRIBUTE] = expected_version + 1
    row[show_and_sell_models.UPDATED_BY_ATTRIBUTE] = caller_id
    row[show_and_sell_models.UPDATED_AT_ATTRIBUTE] = now_iso
    return row


def _finalization_credit_rows(
    finalization: Mapping[str, Any],
    shares: Mapping[str, int],
    campaign_by_profile: Mapping[str, str],
    minutes_by_profile: Mapping[str, int],
    rounding: Mapping[str, int],
    now_iso: str,
) -> List[Dict[str, Any]]:
    fm = show_and_sell_finalization_models
    rows = [
        fm.build_credit_row(
            finalization=finalization,
            campaign_id=campaign_by_profile[profile],
            profile_id=profile,
            actual_minutes=minutes_by_profile[profile],
            base_amount_cents=shares[profile],
            rounding_credit_cents=rounding.get(profile, 0),
            created_at=now_iso,
            updated_at=now_iso,
        )
        for profile in sorted(shares)
    ]
    fm.validate_credit_set(finalization, rows)
    return rows


def _return_movement(
    *,
    event_id: str,
    campaign_id: str,
    product_id: str,
    movement_id: str,
    variance: int,
    expected: int,
    reason: Optional[str],
    balance_version: Optional[int],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> Dict[str, Any]:
    return cast(
        Dict[str, Any],
        inventory_models.build_inventory_movement_item(
            movement_id=movement_id,
            unit_campaign_id=campaign_id,
            product_id=product_id,
            movement_type=(inventory_models.EVENT_RETURN_RECONCILE if variance else inventory_models.EVENT_RELEASE),
            actor_account_id=caller_id,
            occurred_at=now_iso,
            idempotency_key=idempotency_key,
            kernel_physical_delta=variance,
            assigned_delta=-expected,
            show_and_sell_id=event_id,
            finalization_id=finalization_id,
            reason=reason if variance else None,
            inventory_version=balance_version,
        ),
    )


def _return_plans(
    event_row: Mapping[str, Any],
    returns: Mapping[str, Tuple[int, Optional[str]]],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
    sections: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[Optional[Dict[str, Any]], int]]]:
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    plans: List[Dict[str, Any]] = []
    balances: Dict[str, Tuple[Optional[Dict[str, Any]], int]] = {}
    for product_id in product_ids:
        section = sections[product_id]
        allocation = event_allocation_row(section["allocations"], event_id)
        if (allocation is None) or str(allocation.get("status")) != inventory_models.ALLOCATION_OPEN:
            continue
        if product_id not in returns:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"returns must name every allocated product; {product_id} has an open allocation",
                details={"subcode": "RETURN_INPUT_INCOMPLETE", "productId": product_id},
            )
        actual, reason = returns[product_id]
        allocated = int(allocation[inventory_models.ALLOCATED_QTY])
        sold = int(allocation[inventory_models.SOLD_QTY])
        expected = fm.expected_return_qty(allocated, sold)
        variance = actual - expected
        balance = section_balance(section)
        balance_version = int(balance["version"]) + 1 if balance is not None else 1
        balances[product_id] = (balance, balance_version)
        movement_id = inventory_models.new_inventory_movement_id()
        line = fm.build_return_line_row(
            show_and_sell_id=event_id,
            finalization_id=finalization_id,
            product_id=product_id,
            allocated_qty=allocated,
            expected_qty=expected,
            actual_qty=actual,
            reconciliation_movement_id=movement_id if variance else None,
            reason=reason if variance else None,
        )
        movement = _return_movement(
            event_id=event_id,
            campaign_id=campaign_id,
            product_id=product_id,
            movement_id=movement_id,
            variance=variance,
            expected=expected,
            reason=reason,
            balance_version=balance_version if balance is not None else None,
            finalization_id=finalization_id,
            caller_id=caller_id,
            idempotency_key=idempotency_key,
            now_iso=now_iso,
        )
        plans.append(
            {
                "productId": product_id,
                "allocation": allocation,
                "releasedQty": int(allocation[inventory_models.RELEASED_QTY]) + expected,
                "remainingQty": 0,
                "line": line,
                "movement": movement,
            }
        )
    return plans, balances


def _reduction_rows(
    later: Sequence[Mapping[str, Any]],
    remaining: Dict[str, int],
    stock_after_return: Mapping[str, int],
    sections: Mapping[str, Mapping[str, Any]],
    campaign_id: str,
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> List[Dict[str, Any]]:
    reductions: List[Dict[str, Any]] = []
    for entry in later:
        allocation = entry["allocation"]
        product_id = str(entry["productId"])
        requested = int(allocation[inventory_models.REMAINING_QTY])
        target = min(requested, remaining[product_id])
        remaining[product_id] -= target
        reduction = requested - target
        if not reduction:
            continue
        movement = inventory_models.build_inventory_movement_item(
            movement_id=inventory_models.new_inventory_movement_id(),
            unit_campaign_id=campaign_id,
            product_id=product_id,
            movement_type=inventory_models.EVENT_AUTO_REDUCE,
            actor_account_id=caller_id,
            occurred_at=now_iso,
            idempotency_key=idempotency_key,
            assigned_delta=-reduction,
            show_and_sell_id=str(allocation[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
            finalization_id=finalization_id,
            inventory_version=entry["version"] if section_balance(sections[product_id]) is not None else None,
        )
        reductions.append(
            {
                "allocation": allocation,
                "movement": movement,
                "productId": product_id,
                "reduction": reduction,
                "assignedQty": int(allocation[inventory_models.ALLOCATED_QTY]) - reduction,
                "currentStockQty": stock_after_return[product_id],
                "eventRow": entry["eventRow"],
            }
        )
    return reductions


def _sellable_stock_deltas(stock_deltas: Mapping[str, int], reservation_releases: Mapping[str, int]) -> Dict[str, int]:
    return {product_id: delta + reservation_releases.get(product_id, 0) for product_id, delta in stock_deltas.items()}


def _later_reduction_plans(
    event_row: Mapping[str, Any],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    sellable_deltas: Mapping[str, int],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
    sections: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    later, event_rows, earlier = competing_allocations(event_row, balances, sections)
    returned_delta = dict(sellable_deltas)
    remaining = {
        product_id: max(
            0,
            inventory_models.sellable_kernel_qty(balance)
            + returned_delta.get(product_id, 0)
            - earlier.get(product_id, 0),
        )
        for product_id, (balance, _) in balances.items()
    }
    later.sort(
        key=lambda entry: (
            str(entry["eventRow"][show_and_sell_models.START_AT_ATTRIBUTE]),
            str(entry["eventRow"][show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
            str(entry["productId"]),
        )
    )
    return (
        _reduction_rows(
            later,
            remaining,
            dict(remaining),
            sections,
            campaign_id,
            finalization_id,
            caller_id,
            idempotency_key,
            now_iso,
        ),
        event_rows,
    )


def _suspended_prior_version(event_row: Mapping[str, Any]) -> Dict[str, Any]:
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    prior_id = event_row.get(show_and_sell_models.LATEST_FINALIZATION_ID_ATTRIBUTE)
    if not prior_id:
        raise AppError(
            ErrorCode.CONFLICT,
            "this reopened event has no approved version to supersede",
            details={"subcode": "FINALIZATION_STATE_INVALID", "showAndSellId": event_id},
        )
    row = fm.read_finalization(event_id, str(prior_id))
    if row is None or str(row.get(fm.STATUS_ATTRIBUTE)) != fm.FINALIZATION_STATUS_SUSPENDED:
        raise AppError(
            ErrorCode.CONFLICT,
            "the version this event was reopened from is no longer suspended",
            details={
                "subcode": "FINALIZATION_STATE_INVALID",
                "showAndSellId": event_id,
                "finalizationId": str(prior_id),
            },
        )
    return dict(row)


def _re_finalization_adjustment(
    *,
    product_id: str,
    product_name: Optional[str] = None,
    event_id: str,
    campaign_id: str,
    balance: Optional[Dict[str, Any]],
    balance_version: Optional[int],
    physical_delta: int,
    assigned_delta: int,
    reservation_released: int,
    earlier_claim: int,
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    movement_id: str,
    now_iso: str,
) -> Optional[Dict[str, Any]]:
    available = max(0, inventory_models.sellable_kernel_qty(balance) + reservation_released - earlier_claim)
    if physical_delta < 0 and -physical_delta > available:
        label = re_finalization_product_label(product_id, product_name)
        raise AppError(
            ErrorCode.CONFLICT,
            f"{label}: re-finalizing needs {int(-physical_delta)} more than this Unit holds",
            details={"subcode": "INSUFFICIENT_STOCK", "productId": product_id, "showAndSellId": event_id},
        )
    if not physical_delta and not assigned_delta:
        return None
    return cast(
        Dict[str, Any],
        inventory_models.build_inventory_movement_item(
            movement_id=movement_id,
            unit_campaign_id=campaign_id,
            product_id=product_id,
            movement_type=inventory_models.EVENT_RE_FINALIZE_ADJUST,
            actor_account_id=caller_id,
            occurred_at=now_iso,
            idempotency_key=idempotency_key,
            kernel_physical_delta=physical_delta,
            assigned_delta=assigned_delta,
            show_and_sell_id=event_id,
            finalization_id=finalization_id,
            inventory_version=balance_version,
        ),
    )


def _re_finalization_classification(
    balance: Optional[Dict[str, Any]],
    physical_delta: int,
    reservation_released: int,
    variance: int,
    previous_variance: int,
) -> Tuple[bool, Optional[int]]:
    linked = physical_delta != 0 and (variance != 0 or previous_variance != 0)
    balance_moves = physical_delta != 0 or reservation_released != 0
    balance_version: Optional[int] = (
        None if not balance_moves else (1 if balance is None else int(balance["version"]) + 1)
    )
    return linked, balance_version


def _re_finalization_plan(
    *,
    event_row: Mapping[str, Any],
    product_id: str,
    section: Mapping[str, List[Dict[str, Any]]],
    previous: Optional[Mapping[str, Any]],
    returns: Mapping[str, Tuple[int, Optional[str]]],
    sold: int,
    draft_targets: Mapping[str, Any],
    reservation_released: int,
    earlier_claim: int,
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
    product_name: Optional[str] = None,
) -> Tuple[Dict[str, Any], Tuple[Optional[Dict[str, Any]], int]]:
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    if product_id not in returns:
        label = re_finalization_product_label(product_id, product_name)
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"returns must name every product of the new version; {label} is missing",
            details={"subcode": "RETURN_INPUT_INCOMPLETE", "productId": product_id},
        )
    allocation = event_allocation_row(section["allocations"], event_id)
    actual, reason = returns[product_id]
    allocated, expected = re_finalization_targets(
        product_id, event_id, allocation, draft_targets, sold, product_name=product_name
    )
    previous_allocated = int(previous[fm.ALLOCATED_QTY_ATTRIBUTE]) if previous else 0
    previous_expected = int(previous[fm.EXPECTED_QTY_ATTRIBUTE]) if previous else 0
    previous_actual = int(previous[fm.ACTUAL_QTY_ATTRIBUTE]) if previous else 0
    physical_delta = (actual - allocated) - (previous_actual - previous_allocated)
    balance = section_balance(section)
    variance = actual - expected
    previous_variance = previous_actual - previous_expected
    linked, balance_version = _re_finalization_classification(
        balance, physical_delta, reservation_released, variance, previous_variance
    )
    movement_id = inventory_models.new_inventory_movement_id()
    plan_entry = {
        "productId": product_id,
        "allocation": allocation,
        "allocatedQty": allocated,
        "soldQty": sold,
        "releasedQty": expected,
        "physicalDelta": physical_delta,
        "movement": _re_finalization_adjustment(
            product_id=product_id,
            product_name=product_name,
            event_id=event_id,
            campaign_id=campaign_id,
            balance=balance,
            balance_version=balance_version,
            physical_delta=physical_delta,
            assigned_delta=0,
            reservation_released=reservation_released,
            earlier_claim=earlier_claim,
            finalization_id=finalization_id,
            caller_id=caller_id,
            idempotency_key=idempotency_key,
            movement_id=movement_id,
            now_iso=now_iso,
        ),
        "allocationRow": (
            None
            if allocation is not None
            else inventory_models.build_event_inventory_allocation_item(
                unit_campaign_id=campaign_id,
                product_id=product_id,
                show_and_sell_id=event_id,
                start_at=event_row["startAt"],
                end_at=event_row["endAt"],
                allocated_qty=allocated,
                status=inventory_models.ALLOCATION_RELEASED,
                sold_qty=sold,
                released_qty=expected,
                now_iso=now_iso,
            )
        ),
        "line": fm.build_return_line_row(
            show_and_sell_id=event_id,
            finalization_id=finalization_id,
            product_id=product_id,
            allocated_qty=allocated,
            expected_qty=expected,
            actual_qty=actual,
            reason=reason if linked else None,
            reconciliation_movement_id=movement_id if linked else None,
            informational_variance=not linked,
            prior_variance_qty=previous_variance,
        ),
    }
    return plan_entry, (balance, int(balance["version"]) + 1 if balance is not None else 1)


def _re_finalization_plans(
    event_row: Mapping[str, Any],
    prior_version: Mapping[str, Any],
    returns: Mapping[str, Tuple[int, Optional[str]]],
    active_sales: Sequence[Mapping[str, Any]],
    reservation_releases: Mapping[str, int],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
    sections: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[Optional[Dict[str, Any]], int]]]:
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    baseline = {
        str(line[fm.PRODUCT_ID_ATTRIBUTE]): line
        for line in fm.finalization_return_line_rows(event_id, str(prior_version[fm.FINALIZATION_ID_ATTRIBUTE]))
    }
    sold_by_product = sold_qty_by_product(active_sales)
    draft_targets = event_row.get(show_and_sell_models.ALLOCATION_DRAFT_ATTRIBUTE) or {}
    releases = dict(reservation_releases)
    balances: Dict[str, Tuple[Optional[Dict[str, Any]], int]] = {}
    for product_id in product_ids:
        balance = section_balance(sections[product_id])
        balances[product_id] = (balance, int(balance["version"]) + 1 if balance is not None else 1)
    _, _, earlier = competing_allocations(event_row, balances, sections)
    product_names = campaign_product_names(str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]))
    plans: List[Dict[str, Any]] = []
    for product_id in product_ids:
        plan_entry, _ = _re_finalization_plan(
            event_row=event_row,
            product_id=product_id,
            product_name=product_names.get(product_id),
            section=sections[product_id],
            previous=baseline.get(product_id),
            returns=returns,
            sold=sold_by_product.get(product_id, 0),
            draft_targets=draft_targets,
            reservation_released=releases.get(product_id, 0),
            earlier_claim=earlier.get(product_id, 0),
            finalization_id=finalization_id,
            caller_id=caller_id,
            idempotency_key=idempotency_key,
            now_iso=now_iso,
        )
        plans.append(plan_entry)
    return plans, balances


def _approval_plans(
    event_row: Mapping[str, Any],
    prior_version: Mapping[str, Any],
    returns: Mapping[str, Tuple[int, Optional[str]]],
    active_sales: Sequence[Mapping[str, Any]],
    reservation_releases: Mapping[str, int],
    finalization_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
    sections: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[Optional[Dict[str, Any]], int]], Dict[str, int], int, Optional[str]]:
    if not prior_version:
        plans, balances = _return_plans(
            event_row, returns, finalization_id, caller_id, idempotency_key, now_iso, sections
        )
        stock_deltas = {
            str(entry["productId"]): int(entry["movement"][inventory_models.KERNEL_PHYSICAL_DELTA])
            if entry["movement"] is not None
            else 0
            for entry in plans
        }
        return plans, balances, stock_deltas, 1, None
    plans, balances = _re_finalization_plans(
        event_row,
        prior_version,
        returns,
        active_sales,
        reservation_releases,
        finalization_id,
        caller_id,
        idempotency_key,
        now_iso,
        sections,
    )
    return (
        plans,
        balances,
        {str(entry["productId"]): int(entry["physicalDelta"]) for entry in plans},
        int(prior_version[show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE]) + 1,
        str(prior_version[show_and_sell_finalization_models.FINALIZATION_ID_ATTRIBUTE]),
    )


def _stage_superseded_version(plan: Any, event_id: str, prior_version: Mapping[str, Any], now_iso: str) -> None:
    fm = show_and_sell_finalization_models
    plan.add(*fm.supersede_finalization_action(prior_version))
    for credit in fm.finalization_credit_rows(event_id, str(prior_version[fm.FINALIZATION_ID_ATTRIBUTE])):
        plan.add(*fm.supersede_credit_action(credit, updated_at=now_iso))


def _obligations_to_pin(
    obligations: Sequence[Mapping[str, Any]],
    updates: Sequence[Tuple[Mapping[str, Any], WeOweTarget]],
) -> List[Mapping[str, Any]]:
    rewritten = {str(target.we_owe_id) for _row, target in updates}
    return [row for row in obligations if str(row[show_and_sell_sale_models.WE_OWE_ID_ATTRIBUTE]) not in rewritten]


def _copy_sections(
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    return {
        product_id: {
            "balance": [dict(row) for row in bucket["balance"]],
            "allocations": [dict(row) for row in bucket["allocations"]],
            "custody": list(bucket["custody"]),
        }
        for product_id, bucket in sections.items()
    }


def _update_section_allocation(
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
    product_id: str,
    allocation: Mapping[str, Any],
    **updates: Any,
) -> None:
    target_key = (str(allocation["pk"]), str(allocation["sk"]))
    row = next(
        entry
        for entry in post_sections[product_id]["allocations"]
        if (str(entry["pk"]), str(entry["sk"])) == target_key
    )
    row.update(updates)


def _update_section_balance(
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
    product_id: str,
    *,
    version: int,
    kernel_physical_delta: int = 0,
    sold_possession_delta: int = 0,
    now_iso: str,
) -> None:
    row = post_sections[product_id]["balance"][0]
    row[inventory_models.VERSION_ATTRIBUTE] = version
    row[show_and_sell_models.UPDATED_AT_ATTRIBUTE] = show_and_sell_models.normalize_moment(
        now_iso, show_and_sell_models.UPDATED_AT_ATTRIBUTE
    )
    row[inventory_models.KERNEL_PHYSICAL_QTY] = int(row[inventory_models.KERNEL_PHYSICAL_QTY]) + kernel_physical_delta
    row[inventory_models.SOLD_IN_POSSESSION_QTY] = (
        int(row[inventory_models.SOLD_IN_POSSESSION_QTY]) + sold_possession_delta
    )


def _re_finalization_balance_writes(
    plan: Any,
    campaign_id: str,
    product_plans: Sequence[Mapping[str, Any]],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    releases: Mapping[str, int],
    reduced_products: AbstractSet[str],
    now_iso: str,
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
) -> Dict[str, int]:
    produced: Dict[str, int] = {}
    for product_id, (balance, _) in balances.items():
        delta = next(
            (int(entry["physicalDelta"]) for entry in product_plans if str(entry["productId"]) == product_id),
            0,
        )
        released = releases.get(product_id, 0)
        if balance is None:
            if released:
                raise AppError(
                    ErrorCode.CONFLICT,
                    f"{product_id}: a We Owe reservation is being released with no Unit stock row to return it to",
                    details={
                        "subcode": "INVENTORY_BALANCE_MISSING",
                        "productId": product_id,
                        "releasedQty": released,
                    },
                )
            if delta <= 0:
                continue
            item = inventory_models.build_inventory_balance_item(
                unit_campaign_id=campaign_id,
                product_id=product_id,
                kernel_physical_qty=delta,
                now_iso=now_iso,
            )
            plan.add(*inventory_models.put_inventory_balance_action(item))
            post_sections[product_id]["balance"] = [item]
            produced[product_id] = 1
            continue
        if delta or released or product_id in reduced_products:
            plan.add(
                *inventory_models.inventory_balance_delta_action(
                    unit_campaign_id=campaign_id,
                    product_id=product_id,
                    existing=balance,
                    expected_version=int(balance["version"]),
                    kernel_physical_delta=delta,
                    sold_possession_delta=-released,
                    now_iso=now_iso,
                )
            )
            _update_section_balance(
                post_sections,
                product_id,
                version=int(balance["version"]) + 1,
                kernel_physical_delta=delta,
                sold_possession_delta=-released,
                now_iso=now_iso,
            )
            produced[product_id] = int(balance["version"]) + 1
        else:
            plan.add(
                *_version_check(
                    tables.inventory.table_name,
                    inventory_models.balance_key(campaign_id, product_id),
                    int(balance["version"]),
                )
            )
    return produced


def _stage_re_finalization_products(
    plan: Any,
    campaign_id: str,
    product_plans: Sequence[Mapping[str, Any]],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    releases: Mapping[str, int],
    reduced_products: AbstractSet[str],
    now_iso: str,
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
) -> Dict[str, int]:
    for entry in product_plans:
        allocation = entry["allocation"]
        product_id = str(entry["productId"])
        if allocation is None:
            plan.add(*_put_new_row(tables.inventory.table_name, entry["allocationRow"]))
            post_sections[product_id]["allocations"].append(dict(entry["allocationRow"]))
        else:
            plan.add(
                *show_and_sell_models.re_finalize_allocation_action(
                    allocation=allocation,
                    allocated_qty=int(entry["allocatedQty"]),
                    sold_qty=int(entry["soldQty"]),
                    released_total=int(entry["releasedQty"]),
                    updated_at=now_iso,
                )
            )
            _update_section_allocation(
                post_sections,
                product_id,
                allocation,
                **{
                    inventory_models.ALLOCATED_QTY: int(entry["allocatedQty"]),
                    inventory_models.SOLD_QTY: int(entry["soldQty"]),
                    inventory_models.RELEASED_QTY: int(entry["releasedQty"]),
                    inventory_models.REMAINING_QTY: 0,
                    inventory_models.VERSION_ATTRIBUTE: int(allocation.get(inventory_models.VERSION_ATTRIBUTE, 1)) + 1,
                    show_and_sell_models.UPDATED_AT_ATTRIBUTE: now_iso,
                },
            )
        plan.add(*_put_new_row(tables.show_and_sells.table_name, entry["line"]))
        if entry["movement"] is not None:
            plan.add(*inventory_models.put_inventory_movement_action(entry["movement"]))
    return _re_finalization_balance_writes(
        plan, campaign_id, product_plans, balances, releases, reduced_products, now_iso, post_sections
    )


def _finalization_warnings(reductions: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "code": "AUTOMATIC_ALLOCATION_REDUCTION",
            "productId": str(entry["productId"]),
            "currentStockQty": int(entry["currentStockQty"]),
            "assignedQty": int(entry["assignedQty"]),
            "overageQty": int(entry["reduction"]),
            "message": (
                f"{entry['productId']}: an earlier event's final return left {int(entry['assignedQty'])} available; "
                f"this event's allocation was reduced by {int(entry['reduction'])}."
            ),
        }
        for entry in reductions
    ]


def _finalization_answer(
    event_id: str, finalization_id: str, *, committed: Optional[Mapping[str, Any]] = None
) -> Dict[str, Any]:
    fm = show_and_sell_finalization_models
    if committed is None:
        event_row = dict(show_and_sell_models.load_show_and_sell_or_not_found(event_id))
        row = fm.read_finalization(event_id, finalization_id)
        if row is None:  # pragma: no cover - the marker only exists after the row committed
            raise AppError(ErrorCode.INTERNAL_ERROR, "the approved finalization is missing after its commit")
        credits = fm.finalization_credit_rows(event_id, finalization_id)
        warnings = [dict(entry) for entry in row.get(fm.WARNINGS_ATTRIBUTE) or []]
        product_ids = show_and_sell_models.normalize_product_ids(
            event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE)
        )
        campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
        sections = inventory_models.campaign_product_sections(campaign_id, product_ids)
    else:
        event_row = dict(committed["eventRow"])
        row = dict(committed["finalization"])
        credits = list(committed["credits"])
        warnings = [dict(entry) for entry in committed["warnings"]]
        product_ids = show_and_sell_models.normalize_product_ids(
            event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE)
        )
        campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
        sections = committed["sections"]
    return {
        "event": event_detail(event_row),
        "finalization": fm.finalization_detail_payload(row),
        "scoutAllocations": [
            fm.finalization_credit_payload(credit, int(row[fm.VERSION_NUMBER_ATTRIBUTE])) for credit in credits
        ],
        "inventoryPositions": [
            position_payload(campaign_id, product_id, sections[product_id]) for product_id in product_ids
        ],
        "warnings": warnings,
    }


def answer_with_version_number(answer: Dict[str, Any]) -> Dict[str, Any]:
    finalization = answer.get("finalization")
    rows = answer.get("scoutAllocations")
    if not isinstance(finalization, dict) or not isinstance(rows, list):
        return answer
    number = finalization.get(show_and_sell_finalization_models.VERSION_NUMBER_ATTRIBUTE)
    if not isinstance(number, int):
        return answer
    enriched = dict(answer)
    enriched["scoutAllocations"] = [
        row if not isinstance(row, dict) or "versionNumber" in row else {**row, "versionNumber": number} for row in rows
    ]
    return enriched


def enrich_replayed_answer(answer: Dict[str, Any]) -> Dict[str, Any]:
    enriched = answer_with_version_number(answer)
    event = enriched.get("event")
    if not isinstance(event, dict):
        return enriched
    event_id = event.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    if not isinstance(event_id, str) or not event_id:
        return enriched
    patched = dict(event)
    if "allocations" not in patched or "slots" not in patched:
        event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
        if "allocations" not in patched:
            patched["allocations"] = event_allocations_payload(event_row)
        if "slots" not in patched:
            patched["slots"] = event_slots_payload(event_id)
    return {**enriched, "event": backfill_event_counts(patched)}


def _load_finalization_answer(stored_id: str) -> Dict[str, Any]:
    event_id, _, finalization_id = stored_id.partition(":")
    return _finalization_answer(event_id, finalization_id)


def _finalization_sources(
    event_id: str, payload: Mapping[str, Any]
) -> Tuple[
    List[Dict[str, Any]],
    Dict[str, Tuple[int, Optional[str]]],
    Dict[str, Any],
    Dict[str, int],
    Dict[str, int],
    Dict[str, str],
    List[Dict[str, Any]],
]:
    active_sales = [
        row
        for row in show_and_sell_sale_models.event_sale_rows(event_id)
        if str(row.get(show_and_sell_sale_models.STATUS_ATTRIBUTE)) == show_and_sell_sale_models.SALE_STATUS_ACTIVE
    ]
    calculated_cash = sum(
        sale_payment_models.expected_cash_cents(
            row[show_and_sell_sale_models.PAYMENT_SNAPSHOT_ATTRIBUTE],
            row[show_and_sell_sale_models.TOTAL_CENTS_ATTRIBUTE],
        )
        for row in active_sales
    )
    returns, cash, rounding = _finalization_input(payload, calculated_cash)
    signup_rows = list(show_and_sell_models.event_signup_rows(event_id))
    minutes_by_profile, campaign_by_profile = eligible_work_from_signups(signup_rows)
    return active_sales, returns, cash, rounding, minutes_by_profile, campaign_by_profile, signup_rows


def _approved_shares(
    event_row: Mapping[str, Any],
    active_sales: Sequence[Mapping[str, Any]],
    minutes_by_profile: Mapping[str, int],
    rounding: Mapping[str, int],
) -> Tuple[int, Dict[str, int]]:
    fm = show_and_sell_finalization_models
    whole_pool = fm.whole_pool_cents(active_sales)
    shares = fm.base_shares(
        whole_pool_cents=whole_pool,
        split_method=str(event_row[show_and_sell_models.SPLIT_METHOD_ATTRIBUTE]),
        eligible_work=list(minutes_by_profile.items()),
    )
    unassigned = fm.unassigned_cents(whole_pool, shares)
    if whole_pool > 0 and not shares:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "a pool with cents needs confirmed work before it can be split",
            details={"subcode": "NO_CONFIRMED_WORK"},
        )
    fm.validate_rounding_draft(rounding, eligible_profile_ids=list(shares), unassigned=unassigned)
    if sum(rounding.values()) != unassigned:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "every unassigned cent must be assigned before approval",
            details={
                "subcode": "ROUNDING_CENTS_UNASSIGNED",
                "assignedCents": sum(rounding.values()),
                "unassignedCents": unassigned,
            },
        )
    return whole_pool, shares


def _finalization_rows(
    *,
    event_row: Mapping[str, Any],
    expected_version: int,
    finalization_id: str,
    caller_id: str,
    now_iso: str,
    cash: Mapping[str, Any],
    whole_pool: int,
    shares: Mapping[str, int],
    campaign_by_profile: Mapping[str, str],
    minutes_by_profile: Mapping[str, int],
    rounding: Mapping[str, int],
    active_sales: Sequence[Mapping[str, Any]],
    signup_rows: Sequence[Mapping[str, Any]],
    warnings: Sequence[Mapping[str, Any]],
    version_number: int = 1,
    previous_finalization_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    fm = show_and_sell_finalization_models
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    finalization = fm.build_finalization_row(
        show_and_sell_id=event_id,
        unit_campaign_id=str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        finalization_id=finalization_id,
        version_number=version_number,
        whole_pool_cents=whole_pool,
        split_method=str(event_row[show_and_sell_models.SPLIT_METHOD_ATTRIBUTE]),
        cash=cash,
        previous_finalization_id=previous_finalization_id,
        approved_by_account_id=caller_id,
        approved_at=now_iso,
        source_event_version=expected_version,
        warnings=warnings,
    )
    credits = _finalization_credit_rows(
        finalization, shares, campaign_by_profile, minutes_by_profile, rounding, now_iso
    )
    sale_snapshots = [
        fm.build_sale_snapshot_row(finalization_id, sale, show_and_sell_id=event_id) for sale in active_sales
    ]
    work_snapshots = [
        fm.build_work_snapshot_row(
            finalization_id=finalization_id,
            show_and_sell_id=event_id,
            slot_id=row[show_and_sell_models.SLOT_ID_ATTRIBUTE],
            profile_id=row[show_and_sell_models.PROFILE_ID_ATTRIBUTE],
            campaign_id=row[show_and_sell_models.CAMPAIGN_ID_ATTRIBUTE],
            actual_minutes=row[show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE],
            source_signup_version=row["version"],
        )
        for row in signup_rows
        if str(row.get(show_and_sell_models.STATUS_ATTRIBUTE)) == show_and_sell_models.SIGNUP_ACTIVE
        and int(row.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0) > 0
    ]
    return finalization, credits, sale_snapshots, work_snapshots


def _scoped_totals(credits: Sequence[Dict[str, Any]], now_iso: str) -> List[Dict[str, Any]]:
    fm = show_and_sell_finalization_models
    by_campaign: Dict[str, List[Dict[str, Any]]] = {}
    for credit in credits:
        by_campaign.setdefault(str(credit[fm.CAMPAIGN_ID_ATTRIBUTE]), []).append(credit)
    totals: List[Dict[str, Any]] = []
    for campaign, group in by_campaign.items():
        existing = fm.load_campaign_total(str(group[0][fm.UNIT_CAMPAIGN_ID_ATTRIBUTE]), campaign)
        total: Optional[Dict[str, Any]] = existing
        for credit in group:
            total = fm.apply_approved_credit(total, credit=credit, updated_at=now_iso)
        totals.append({"existing": existing, "total": total})
    return totals


def _cleanup_finalization_snapshots(snapshots: Sequence[Mapping[str, Any]]) -> None:
    log = get_logger(__name__)
    for snapshot in snapshots:
        try:
            tables.show_and_sells.delete_item(Key={"pk": str(snapshot["pk"]), "sk": str(snapshot["sk"])})
        except (ClientError, BotoCoreError) as exc:
            log.warning(
                "Failed to clean up unapproved finalization snapshot",
                pk=str(snapshot["pk"]),
                sk=str(snapshot["sk"]),
                error=str(exc),
            )


def _cleanup_if_not_committed(
    runner: Any,
    keys: Any,
    result_id: str,
    written_snapshots: Sequence[Mapping[str, Any]],
) -> None:
    log = get_logger(__name__)
    try:
        marker = runner.load_marker(keys)
    except AppError as exc:
        log.warning(
            "Could not verify finalization marker after failure; preserving snapshots",
            result_id=result_id,
            error=str(exc),
        )
        return
    stored_result_id = marker.get("resultId", {}).get("S") if isinstance(marker, Mapping) else None
    if stored_result_id != result_id:
        _cleanup_finalization_snapshots(written_snapshots)


def _complete_finalization_marker(
    runner: Any,
    keys: Any,
    *,
    fingerprint: str,
    result_id: str,
    build_result: Callable[[], Dict[str, Any]],
) -> None:
    log = get_logger(__name__)
    payload: Optional[str] = None
    try:
        payload = json.dumps(build_result())
    except (AppError, TypeError, ValueError) as exc:
        log.warning(
            "Idempotency result payload could not be stored; replay will re-read",
            operation=FINALIZE_SHOW_AND_SELL_FIELD,
            result_id=result_id,
            error=str(exc),
        )
    try:
        runner.complete_marker(keys, fingerprint=fingerprint, result_id=result_id, result_payload=payload)
    except AppError as exc:
        log.warning(
            "Failed to complete finalization idempotency marker after commit",
            operation=FINALIZE_SHOW_AND_SELL_FIELD,
            result_id=result_id,
            error=str(exc),
        )


def _write_finalization_snapshots(
    sale_snapshots: Sequence[Mapping[str, Any]],
    work_snapshots: Sequence[Mapping[str, Any]],
) -> List[Mapping[str, Any]]:
    client = get_dynamodb_client()
    table_name = tables.show_and_sells.table_name
    written: List[Mapping[str, Any]] = []
    for snapshot in (*sale_snapshots, *work_snapshots):
        try:
            client.put_item(
                TableName=table_name,
                Item=show_and_sell_models.wire_item(snapshot),
                ConditionExpression="attribute_not_exists(#pk) AND attribute_not_exists(#sk)",
                ExpressionAttributeNames={"#pk": "pk", "#sk": "sk"},
            )
        except (ClientError, BotoCoreError, TypeError, ValueError) as exc:
            _cleanup_finalization_snapshots(written)
            raise classify_transaction_error(exc, operation=FINALIZE_SHOW_AND_SELL_FIELD) from exc
        written.append(snapshot)
    return written


def _execute_finalization_with_snapshots(
    *,
    runner: Any,
    keys: Any,
    plan: Any,
    fingerprint: str,
    result_id: str,
    build_result: Callable[[], Dict[str, Any]],
    sale_snapshots: Sequence[Mapping[str, Any]],
    work_snapshots: Sequence[Mapping[str, Any]],
    skip_replay: bool = False,
) -> Any:
    written_snapshots = _write_finalization_snapshots(sale_snapshots, work_snapshots)
    try:
        outcome = runner.execute(
            keys,
            plan,
            operation=FINALIZE_SHOW_AND_SELL_FIELD,
            fingerprint=fingerprint,
            result_id=result_id,
            load_result=_load_finalization_answer,
            backfill_marker=False,
            skip_replay=skip_replay,
        )
    except AppError:
        _cleanup_if_not_committed(runner, keys, result_id, written_snapshots)
        raise
    if outcome.replayed:
        _cleanup_finalization_snapshots(written_snapshots)
        return outcome
    _complete_finalization_marker(
        runner,
        keys,
        fingerprint=fingerprint,
        result_id=result_id,
        build_result=build_result,
    )
    return outcome


def _stage_documents(plan: Any, finalization: Mapping[str, Any]) -> None:
    plan.add(*_put_new_row(tables.show_and_sells.table_name, finalization))


def _stage_source_checks(plan: Any, obligations: Sequence[Mapping[str, Any]]) -> None:
    for obligation in obligations:
        plan.add(
            *_version_check(
                tables.show_and_sells.table_name,
                {"pk": str(obligation["pk"]), "sk": str(obligation["sk"])},
                int(obligation["version"]),
            )
        )


def _stage_returns(
    plan: Any,
    campaign_id: str,
    return_plans: Sequence[Mapping[str, Any]],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    now_iso: str,
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
) -> None:
    for plan_line in return_plans:
        allocation = plan_line["allocation"]
        product_id = str(plan_line["productId"])
        plan.add(
            *show_and_sell_models.release_allocation_action(
                allocation=allocation,
                released_total=int(plan_line["releasedQty"]),
                updated_at=now_iso,
            )
        )
        _update_section_allocation(
            post_sections,
            product_id,
            allocation,
            **{
                inventory_models.VERSION_ATTRIBUTE: int(allocation.get(inventory_models.VERSION_ATTRIBUTE, 1)) + 1,
                inventory_models.RELEASED_QTY: int(plan_line["releasedQty"]),
                inventory_models.REMAINING_QTY: 0,
                inventory_models.STATUS_ATTRIBUTE: show_and_sell_models.ALLOCATION_RELEASED,
                show_and_sell_models.UPDATED_AT_ATTRIBUTE: now_iso,
            },
        )
        plan.add(*_put_new_row(tables.show_and_sells.table_name, plan_line["line"]))
        plan.add(*inventory_models.put_inventory_movement_action(plan_line["movement"]))
    physical_delta: Dict[str, int] = {product_id: 0 for product_id in balances}
    for plan_line in return_plans:
        product_id = str(plan_line["productId"])
        physical_delta[product_id] += int(plan_line["movement"][inventory_models.KERNEL_PHYSICAL_DELTA])
    for product_id, (balance, version) in balances.items():
        if balance is not None:
            plan.add(
                *inventory_models.inventory_balance_delta_action(
                    unit_campaign_id=campaign_id,
                    product_id=product_id,
                    existing=balance,
                    expected_version=version - 1,
                    kernel_physical_delta=physical_delta[product_id],
                    now_iso=now_iso,
                )
            )
            _update_section_balance(
                post_sections,
                product_id,
                version=version,
                kernel_physical_delta=physical_delta[product_id],
                now_iso=now_iso,
            )


def _stage_reductions(
    plan: Any,
    reductions: Sequence[Mapping[str, Any]],
    later_events: Mapping[str, Mapping[str, Any]],
    caller_id: str,
    now_iso: str,
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
) -> None:
    for reduction in reductions:
        allocation = reduction["allocation"]
        remaining_qty = int(allocation[inventory_models.REMAINING_QTY]) - int(reduction["reduction"])
        plan.add(
            *show_and_sell_models.assignment_allocation_action(
                allocation=allocation,
                allocated_qty=int(reduction["assignedQty"]),
                remaining_qty=remaining_qty,
                updated_at=now_iso,
            )
        )
        _update_section_allocation(
            post_sections,
            str(reduction["productId"]),
            allocation,
            **{
                inventory_models.ALLOCATED_QTY: int(reduction["assignedQty"]),
                inventory_models.REMAINING_QTY: remaining_qty,
                inventory_models.VERSION_ATTRIBUTE: int(allocation.get(inventory_models.VERSION_ATTRIBUTE, 1)) + 1,
                show_and_sell_models.UPDATED_AT_ATTRIBUTE: now_iso,
            },
        )
        plan.add(*inventory_models.put_inventory_movement_action(reduction["movement"]))
    affected = {str(reduction["eventRow"][show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]) for reduction in reductions}
    for other_id, other in later_events.items():
        if other_id in affected:
            plan.add(
                *show_and_sell_models.update_event_settings_action(
                    show_and_sell_id=other_id,
                    expected_version=int(other[show_and_sell_models.VERSION_ATTRIBUTE]),
                    changes={},
                    updated_by_account_id=caller_id,
                    updated_at=now_iso,
                )
            )
        else:
            plan.add(
                *_version_check(
                    tables.show_and_sells.table_name,
                    show_and_sell_models.event_metadata_key(other_id),
                    int(other[show_and_sell_models.VERSION_ATTRIBUTE]),
                )
            )


def total_update_action(
    total: Mapping[str, Any], existing: Mapping[str, Any], now_iso: str
) -> Tuple[str, Dict[str, Any]]:
    fm = show_and_sell_finalization_models
    return (
        "Update",
        {
            "TableName": tables.unit_campaigns.table_name,
            "Key": wire_key(
                fm.total_key(str(total[fm.UNIT_CAMPAIGN_ID_ATTRIBUTE]), str(total[fm.CAMPAIGN_ID_ATTRIBUTE]))
            ),
            "UpdateExpression": "SET #amount = :amount, #version = :version, #updatedAt = :updatedAt",
            "ConditionExpression": "#version = :expectedVersion",
            "ExpressionAttributeNames": {
                "#amount": fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE,
                "#version": "version",
                "#updatedAt": "updatedAt",
            },
            "ExpressionAttributeValues": {
                ":amount": wire_value(total[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]),
                ":version": wire_value(total["version"]),
                ":updatedAt": wire_value(now_iso),
                ":expectedVersion": wire_value(int(existing["version"])),
            },
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _stage_credits_and_totals(
    plan: Any, credits: Sequence[Mapping[str, Any]], totals: Sequence[Mapping[str, Any]], now_iso: str
) -> None:
    for credit in credits:
        plan.add(*_put_new_row(tables.show_and_sells.table_name, credit))
    for entry in totals:
        existing = entry["existing"]
        total = entry["total"]
        if existing is None:
            plan.add(*_put_new_row(tables.unit_campaigns.table_name, total))
        else:
            plan.add(*total_update_action(total, existing, now_iso))


def _stage_finalization_products(
    *,
    plan: Any,
    re_finalizing: bool,
    event_row: Mapping[str, Any],
    return_plans: Sequence[Any],
    balances: Mapping[str, Any],
    reservation_releases: Mapping[str, int],
    obligation_updates: Sequence[Any],
    new_obligations: Sequence[Any],
    reductions: Sequence[Any],
    later_events: Mapping[str, Any],
    credits: Sequence[Dict[str, Any]],
    totals: Sequence[Dict[str, Any]],
    event_id: str,
    expected_version: int,
    finalization_id: str,
    caller_id: str,
    now_iso: str,
    idempotency_key: str,
    post_sections: Dict[str, Dict[str, List[Dict[str, Any]]]],
) -> None:
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    if re_finalizing:
        reduced_products = {str(reduction["productId"]) for reduction in reductions}
        produced_balances = _stage_re_finalization_products(
            plan,
            campaign_id,
            return_plans,
            balances,
            reservation_releases,
            reduced_products,
            now_iso,
            post_sections,
        )
        stage_obligation_writes(plan, obligation_updates, new_obligations, now_iso)
        stage_sale_release_writes(plan, obligation_updates, produced_balances, caller_id, now_iso, idempotency_key)
    else:
        _stage_returns(plan, campaign_id, return_plans, balances, now_iso, post_sections)
    _stage_reductions(plan, reductions, later_events, caller_id, now_iso, post_sections)
    _stage_credits_and_totals(plan, credits, totals, now_iso)
    plan.add(*_finalization_event_action(event_id, expected_version, finalization_id, caller_id, now_iso))


def finalize_show_and_sell(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = update_fingerprint(payload)
    event_id = resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _uc.expected_version(payload)
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(
        caller_id=caller_id, operation=FINALIZE_SHOW_AND_SELL_FIELD, scope=event_id, idempotency_key=key
    )
    result_id = f"{event_id}:{show_and_sell_finalization_models.new_finalization_id()}"
    replayed = replay(runner, keys, fingerprint, FINALIZE_SHOW_AND_SELL_FIELD, _load_finalization_answer)
    if replayed is not None:
        return enrich_replayed_answer(replayed)

    require_read_version(event_row, expected_version)
    state = show_and_sell_models.derive_event_status(event_row)
    if state not in (show_and_sell_models.STATUS_ENDED, show_and_sell_models.STATUS_REOPENED):
        raise AppError(
            ErrorCode.CONFLICT,
            "only an ended or a reopened event has a finalization to approve",
            details={"subcode": "FINALIZATION_STATE_INVALID", "status": state},
        )
    re_finalizing = state == show_and_sell_models.STATUS_REOPENED
    prior_version: Dict[str, Any] = _suspended_prior_version(event_row) if re_finalizing else {}

    now_iso = utc_now_iso()
    finalization_id = result_id.partition(":")[2]
    active_sales, returns, cash, rounding, minutes, campaigns, signup_rows = _finalization_sources(event_id, payload)
    whole_pool, shares = _approved_shares(event_row, active_sales, minutes, rounding)
    obligations = [
        row
        for row in show_and_sell_models.event_we_owe_rows(event_id)
        if str(row.get("entityType")) == show_and_sell_sale_models.WE_OWE_ENTITY_TYPE
    ]
    obligation_updates, new_obligations, reservation_releases = (
        re_finalization_obligations(event_id, active_sales, obligations, now_iso) if re_finalizing else ([], [], {})
    )
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    product_ids = show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
    sections = inventory_models.campaign_product_sections(campaign_id, product_ids)
    post_sections = _copy_sections(sections)
    return_plans, balances, stock_deltas, version_number, previous_finalization_id = _approval_plans(
        event_row,
        prior_version,
        returns,
        active_sales,
        reservation_releases,
        finalization_id,
        caller_id,
        key,
        now_iso,
        sections,
    )
    reductions, later_events = _later_reduction_plans(
        event_row,
        balances,
        _sellable_stock_deltas(stock_deltas, reservation_releases),
        finalization_id,
        caller_id,
        key,
        now_iso,
        sections,
    )
    warnings = _finalization_warnings(reductions)
    finalization, credits, sale_snapshots, work_snapshots = _finalization_rows(
        event_row=event_row,
        expected_version=expected_version,
        finalization_id=finalization_id,
        caller_id=caller_id,
        now_iso=now_iso,
        cash=cash,
        whole_pool=whole_pool,
        shares=shares,
        campaign_by_profile=campaigns,
        minutes_by_profile=minutes,
        rounding=rounding,
        active_sales=active_sales,
        signup_rows=signup_rows,
        warnings=warnings,
        version_number=version_number,
        previous_finalization_id=previous_finalization_id,
    )
    totals = _scoped_totals(credits, now_iso)

    plan = WritePlan(max_actions=MAX_TRANSACTION_ACTIONS)
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=result_id)
    if re_finalizing:
        _stage_superseded_version(plan, event_id, prior_version, now_iso)
    _stage_documents(plan, finalization)
    _stage_source_checks(plan, _obligations_to_pin(obligations, obligation_updates))
    _stage_finalization_products(
        plan=plan,
        re_finalizing=re_finalizing,
        event_row=event_row,
        return_plans=return_plans,
        balances=balances,
        reservation_releases=reservation_releases,
        obligation_updates=obligation_updates,
        new_obligations=new_obligations,
        reductions=reductions,
        later_events=later_events,
        credits=credits,
        totals=totals,
        event_id=event_id,
        expected_version=expected_version,
        finalization_id=finalization_id,
        caller_id=caller_id,
        now_iso=now_iso,
        idempotency_key=key,
        post_sections=post_sections,
    )
    planned_actions = plan.action_count
    committed = {
        "eventRow": _finalized_event_row(event_row, expected_version, finalization_id, caller_id, now_iso),
        "finalization": finalization,
        "credits": credits,
        "warnings": warnings,
        "sections": post_sections,
    }
    build_result = once(lambda: _finalization_answer(event_id, finalization_id, committed=committed))

    outcome = _execute_finalization_with_snapshots(
        runner=runner,
        keys=keys,
        plan=plan,
        fingerprint=fingerprint,
        result_id=result_id,
        build_result=build_result,
        sale_snapshots=sale_snapshots,
        work_snapshots=work_snapshots,
        skip_replay=True,
    )
    if outcome.replayed:
        return enrich_replayed_answer(dict(outcome.result))
    answer = build_result()
    log.info(
        "Show & Sell finalized",
        show_and_sell_id=event_id,
        finalization_id=finalization_id,
        credits=len(credits),
        reductions=len(reductions),
        planned_actions=planned_actions,
    )
    return answer
