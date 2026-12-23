from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, cast

from . import unit_common as _uc

AppError = _uc.AppError
ErrorCode = _uc.ErrorCode
MAX_TRANSACTION_ACTIONS = _uc.MAX_TRANSACTION_ACTIONS
SHOW_AND_SELL_ID_ARGUMENT = _uc.SHOW_AND_SELL_ID_ARGUMENT
ensure_profile_id = _uc.ensure_profile_id
query_argument = _uc.query_argument
require_unit_admin_or_not_found = _uc.require_unit_admin_or_not_found
allocation_models = _uc.allocation_models
inventory_models = _uc.inventory_models
show_and_sell_finalization_models = _uc.show_and_sell_finalization_models
show_and_sell_models = _uc.show_and_sell_models
show_and_sell_sale_models = _uc.show_and_sell_sale_models


FINALIZATION_ID_ARGUMENT = "finalizationId"


def signup_profile_id(payload: Mapping[str, Any]) -> str:
    return str(
        ensure_profile_id(
            show_and_sell_models.normalize_event_id(payload.get("profileId"), show_and_sell_models.PROFILE_ID_ATTRIBUTE)
        )
    )


def event_admin_guard(event: Dict[str, Any], caller_id: str, name: str = SHOW_AND_SELL_ID_ARGUMENT) -> Dict[str, Any]:
    stored: Dict[str, Any] = dict(show_and_sell_models.load_show_and_sell_or_not_found(query_argument(event, name)))
    require_unit_admin_or_not_found(
        caller_id, str(stored[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )
    return stored


def event_detail(event_row: Mapping[str, Any]) -> Dict[str, Any]:
    payload: Dict[str, Any] = dict(show_and_sell_models.event_admin_payload(event_row))
    payload["allocations"] = event_allocations_payload(event_row)
    payload["slots"] = event_slots_payload(str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]))
    return payload


def event_allocations_payload(event_row: Mapping[str, Any]) -> List[Dict[str, Any]]:
    return [show_and_sell_models.allocation_payload(row) for row in show_and_sell_models.event_allocations(event_row)]


def event_slots_payload(event_id: str) -> List[Dict[str, Any]]:
    return [
        show_and_sell_models.slot_admin_payload(row)
        for row in sorted(
            show_and_sell_models.event_slot_rows(event_id),
            key=lambda row: (str(row.get(show_and_sell_models.START_AT_ATTRIBUTE) or ""), str(row.get("slotId") or "")),
        )
    ]


def require_read_version(row: Mapping[str, Any], expected_version: int, noun: str = "event") -> None:
    read_version = show_and_sell_models.normalize_required_version(row.get(show_and_sell_models.VERSION_ATTRIBUTE, 1))
    if expected_version == read_version:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        f"This {noun} was updated elsewhere. Refresh and try again.",
        details={
            "subcode": "VERSION_MISMATCH",
            "expectedVersion": expected_version,
            "currentVersion": read_version,
        },
    )


def event_allocation_row(allocations: Sequence[Mapping[str, Any]], event_id: str) -> Optional[Dict[str, Any]]:
    for row in allocations:
        if str(row.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE) or "") == event_id:
            return cast(Dict[str, Any], row)
    return None


def section_balance(section: Mapping[str, List[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    return section["balance"][0] if section["balance"] else None


def sale_sections(campaign_id: str, product_ids: Sequence[str]) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    return dict(inventory_models.campaign_product_sections(campaign_id, product_ids))


def sold_qty_by_product(active_sales: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    totals: Dict[str, int] = {}
    for sale in active_sales:
        for product_id, qty in show_and_sell_sale_models.sale_line_quantities(
            sale.get(show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE) or []
        ).items():
            totals[product_id] = totals.get(product_id, 0) + int(qty)
    return totals


def re_finalization_targets(
    product_id: str,
    event_id: str,
    allocation: Optional[Mapping[str, Any]],
    draft_targets: Mapping[str, Any],
    sold: int,
) -> Tuple[int, int]:
    draft = draft_targets.get(product_id)
    if allocation is not None:
        row_target = int(allocation[inventory_models.ALLOCATED_QTY])
        if draft is None:
            allocated = row_target
        elif int(draft) == 0:
            allocated = sold
            if sold > row_target:
                allocated = row_target
        else:
            allocated = int(draft)
    elif draft:
        allocated = int(draft)
    else:
        allocated = sold
    if sold > allocated:
        raise AppError(
            ErrorCode.CONFLICT,
            f"{product_id}: the corrected sales sell {sold} of a product this event holds {allocated} for",
            details={
                "subcode": show_and_sell_sale_models.INSUFFICIENT_EVENT_STOCK,
                "productId": product_id,
                "showAndSellId": event_id,
            },
        )
    return allocated, allocated - sold


def event_obligation_count(event_id: str) -> int:
    return sum(
        1
        for row in show_and_sell_models.event_we_owe_rows(event_id)
        if str(row.get("entityType")) == show_and_sell_sale_models.WE_OWE_ENTITY_TYPE
    )


def active_event_sales(event_id: str) -> List[Dict[str, Any]]:
    return [
        dict(row)
        for row in show_and_sell_sale_models.event_sale_rows(event_id)
        if str(row.get(show_and_sell_sale_models.STATUS_ATTRIBUTE) or "")
        == show_and_sell_sale_models.SALE_STATUS_ACTIVE
    ]


def event_sale_count(event_id: str) -> int:
    return len(active_event_sales(event_id))


def event_work_counts(event_id: str) -> Tuple[int, int]:
    confirmed = 0
    scouts: set[str] = set()
    for signup in show_and_sell_models.active_signups(event_id):
        if int(signup.get(show_and_sell_models.ACTUAL_MINUTES_ATTRIBUTE) or 0) > 0:
            confirmed += 1
            scouts.add(str(signup[show_and_sell_models.PROFILE_ID_ATTRIBUTE]))
    return confirmed, len(scouts)


def re_approval_credit_count(event_row: Mapping[str, Any]) -> Optional[int]:
    fm = show_and_sell_finalization_models
    if show_and_sell_models.derive_event_status(event_row) != show_and_sell_models.STATUS_REOPENED:
        return None
    prior_id = event_row.get(show_and_sell_models.LATEST_FINALIZATION_ID_ATTRIBUTE)
    if not prior_id:
        return None
    return len(
        fm.finalization_credit_rows(str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]), str(prior_id))
    )


def require_event_finalization_feasible(
    event_row: Mapping[str, Any],
    product_count: int,
    *,
    sale_delta: int = 0,
    obligation_delta: int = 0,
    confirmed_work_rows: Optional[int] = None,
    participating_scouts: Optional[int] = None,
    sale_count: Optional[int] = None,
) -> None:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    default_work_rows, default_scouts = event_work_counts(event_id)
    base_sale_count = event_sale_count(event_id) if sale_count is None else sale_count
    allocation_models.require_finalization_feasible(
        product_count,
        MAX_TRANSACTION_ACTIONS,
        confirmed_work_rows=default_work_rows if confirmed_work_rows is None else confirmed_work_rows,
        participating_scouts=default_scouts if participating_scouts is None else participating_scouts,
        sale_count=base_sale_count + sale_delta,
        we_owe_count=event_obligation_count(event_id) + obligation_delta,
        re_approval_credit_count=re_approval_credit_count(event_row),
    )
