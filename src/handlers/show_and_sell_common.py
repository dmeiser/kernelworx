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
unit_campaign_models = _uc.unit_campaign_models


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


def count_open_allocations(rows: Sequence[Mapping[str, Any]]) -> int:
    return sum(
        1
        for row in rows
        if str(row.get(show_and_sell_models.STATUS_ATTRIBUTE) or "") == show_and_sell_models.ALLOCATION_OPEN
    )


def stored_slot_count(event_row: Mapping[str, Any]) -> Optional[int]:
    raw = event_row.get(show_and_sell_models.SLOT_COUNT_ATTRIBUTE)
    if isinstance(raw, bool) or raw is None:
        return None
    return max(0, int(raw))


def resolved_slot_count(event_row: Mapping[str, Any], event_id: str) -> int:
    stored = stored_slot_count(event_row)
    if stored is not None:
        return stored
    computed = int(show_and_sell_models.count_event_slots(event_id))
    expected_version = show_and_sell_models.normalize_required_version(
        event_row.get(show_and_sell_models.VERSION_ATTRIBUTE, 1)
    )
    show_and_sell_models.backfill_event_slot_count(event_id, computed, expected_version)
    return computed


def _missing_open_allocation_count(event_payload: Mapping[str, Any]) -> int:
    if isinstance(event_payload.get("allocations"), list):
        return count_open_allocations(event_payload["allocations"])
    event_id = event_payload.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    if isinstance(event_id, str) and event_id:
        event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
        return count_open_allocations(show_and_sell_models.event_allocations(event_row))
    return 0


def _missing_slot_count(event_payload: Mapping[str, Any]) -> int:
    if isinstance(event_payload.get("slots"), list):
        return len(event_payload["slots"])
    event_id = event_payload.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)
    if isinstance(event_id, str) and event_id:
        return int(show_and_sell_models.count_event_slots(event_id))
    return 0


def backfill_event_counts(event_payload: Dict[str, Any]) -> Dict[str, Any]:
    if "openAllocationCount" in event_payload and "slotCount" in event_payload:
        return event_payload
    patched = dict(event_payload)
    if "openAllocationCount" not in patched:
        patched["openAllocationCount"] = _missing_open_allocation_count(patched)
    if "slotCount" not in patched:
        patched["slotCount"] = _missing_slot_count(patched)
    return patched


def backfill_event_payload_counts(answer: Dict[str, Any]) -> Dict[str, Any]:
    event = answer.get("event")
    if not isinstance(event, dict):
        return answer
    return {**answer, "event": backfill_event_counts(event)}


def event_detail(
    event_row: Mapping[str, Any],
    *,
    include_allocations: bool = True,
    include_slots: bool = True,
    include_open_allocation_count: bool = True,
    include_slot_count: bool = True,
    allocation_rows: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    payload: Dict[str, Any] = dict(show_and_sell_models.event_admin_payload(event_row))
    if include_allocations:
        raw_allocations = (
            show_and_sell_models.event_allocations(event_row) if allocation_rows is None else allocation_rows
        )
        payload["allocations"] = [show_and_sell_models.allocation_payload(row) for row in raw_allocations]
        payload["openAllocationCount"] = count_open_allocations(raw_allocations)
    else:
        payload["allocations"] = []
        if include_open_allocation_count:
            source_rows = (
                show_and_sell_models.event_allocations(event_row) if allocation_rows is None else allocation_rows
            )
            payload["openAllocationCount"] = count_open_allocations(source_rows)
        else:
            payload["openAllocationCount"] = 0
    if include_slots:
        payload["slots"] = event_slots_payload(event_id)
        payload["slotCount"] = len(payload["slots"])
    else:
        payload["slots"] = []
        payload["slotCount"] = resolved_slot_count(event_row, event_id) if include_slot_count else 0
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


def campaign_product_names(unit_campaign_id: str) -> Dict[str, str]:
    campaign = unit_campaign_models.read_unit_campaign(unit_campaign_id)
    catalog_id = campaign.get("catalogId") if campaign else None
    catalog = unit_campaign_models.read_catalog(str(catalog_id)) if catalog_id else None
    if not catalog:
        return {}
    return {
        str(product["productId"]): str(product["productName"]).strip()
        for product in catalog.get("products") or ()
        if isinstance(product, Mapping) and product.get("productId") and str(product.get("productName") or "").strip()
    }


def re_finalization_product_label(product_id: str, product_name: Optional[str]) -> str:
    return (product_name or "").strip() or product_id


def re_finalization_targets(
    product_id: str,
    event_id: str,
    allocation: Optional[Mapping[str, Any]],
    draft_targets: Mapping[str, Any],
    sold: int,
    product_name: Optional[str] = None,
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
        label = re_finalization_product_label(product_id, product_name)
        raise AppError(
            ErrorCode.CONFLICT,
            f"{label}: the corrected sales sell {sold} of a product this event holds {allocated} for",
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


def competing_allocations(
    event_row: Mapping[str, Any],
    balances: Mapping[str, Tuple[Optional[Dict[str, Any]], int]],
    sections: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, int]]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    own_start = str(event_row[show_and_sell_models.START_AT_ATTRIBUTE])
    later: List[Dict[str, Any]] = []
    event_rows: Dict[str, Dict[str, Any]] = {}
    earlier: Dict[str, int] = {}
    for product_id, (_, version) in balances.items():
        for row in sections[product_id]["allocations"]:
            if (
                str(row.get("status")) != inventory_models.ALLOCATION_OPEN
                or str(row.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE)) == event_id
            ):
                continue
            other_id = str(row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
            if other_id not in event_rows:
                event_rows[other_id] = dict(show_and_sell_models.load_show_and_sell_or_not_found(other_id))
            other = event_rows[other_id]
            if str(show_and_sell_models.derive_event_status(other)) in (
                show_and_sell_models.STATUS_FINALIZED,
                show_and_sell_models.STATUS_CANCELLED,
            ):
                continue
            if str(other[show_and_sell_models.START_AT_ATTRIBUTE]) < own_start:
                earlier[product_id] = earlier.get(product_id, 0) + int(row[inventory_models.REMAINING_QTY])
            else:
                later.append({"allocation": row, "productId": product_id, "eventRow": other, "version": version})
    return later, event_rows, earlier


def _planned_reduction_count(
    later: Sequence[Mapping[str, Any]],
    earlier: Mapping[str, int],
    sections: Mapping[str, Mapping[str, Any]],
) -> int:
    remaining = {
        product_id: max(0, inventory_models.sellable_kernel_qty(section_balance(section)) - earlier.get(product_id, 0))
        for product_id, section in sections.items()
    }
    later_sorted = sorted(
        later,
        key=lambda entry: (
            str(entry["eventRow"][show_and_sell_models.START_AT_ATTRIBUTE]),
            str(entry["eventRow"][show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
            str(entry["productId"]),
        ),
    )
    count = 0
    for entry in later_sorted:
        product_id = str(entry["productId"])
        requested = int(entry["allocation"][inventory_models.REMAINING_QTY])
        target = min(requested, remaining[product_id])
        remaining[product_id] -= target
        if requested > target:
            count += 1
    return count


def _active_competing_products(
    event_row: Mapping[str, Any],
    products: Sequence[str],
    sections: Mapping[str, Mapping[str, Any]],
    extra_open_product_ids: Sequence[str] = (),
) -> List[str]:
    if show_and_sell_models.derive_event_status(event_row) == show_and_sell_models.STATUS_REOPENED:
        return list(products)
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    planned_open = set(extra_open_product_ids)
    return [
        product_id
        for product_id in products
        if product_id in planned_open
        or (
            (allocation := event_allocation_row(sections[product_id]["allocations"], event_id)) is not None
            and str(allocation.get("status")) == inventory_models.ALLOCATION_OPEN
        )
    ]


def competing_action_counts(
    event_row: Mapping[str, Any],
    product_ids: Optional[Sequence[str]] = None,
    *,
    extra_open_product_ids: Sequence[str] = (),
) -> Tuple[int, int]:
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    products = (
        show_and_sell_models.normalize_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE))
        if product_ids is None
        else list(dict.fromkeys(str(product_id) for product_id in product_ids))
    )
    if not products:
        return 0, 0
    sections = inventory_models.campaign_product_sections(campaign_id, products)
    active_products = _active_competing_products(event_row, products, sections, extra_open_product_ids)
    if not active_products:
        return 0, 0
    balances: Dict[str, Tuple[Optional[Dict[str, Any]], int]] = {
        product_id: (None, 1) for product_id in active_products
    }
    later, event_rows, earlier = competing_allocations(event_row, balances, sections)
    reducible = _planned_reduction_count(later, earlier, sections)
    return reducible, len(event_rows)


def require_event_finalization_feasible(
    event_row: Mapping[str, Any],
    product_count: int,
    *,
    product_ids: Optional[Sequence[str]] = None,
    extra_open_product_ids: Sequence[str] = (),
    sale_delta: int = 0,
    obligation_delta: int = 0,
    confirmed_work_rows: Optional[int] = None,
    participating_scouts: Optional[int] = None,
    sale_count: Optional[int] = None,
    competing_counts: Optional[Tuple[int, int]] = None,
    re_finalization_obligation_actions: int = 0,
) -> None:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    default_work_rows, default_scouts = event_work_counts(event_id)
    base_sale_count = event_sale_count(event_id) if sale_count is None else sale_count
    later_reductions, competing_events = (
        competing_action_counts(event_row, product_ids, extra_open_product_ids=extra_open_product_ids)
        if competing_counts is None
        else competing_counts
    )
    allocation_models.require_finalization_feasible(
        product_count,
        MAX_TRANSACTION_ACTIONS,
        confirmed_work_rows=default_work_rows if confirmed_work_rows is None else confirmed_work_rows,
        participating_scouts=default_scouts if participating_scouts is None else participating_scouts,
        sale_count=base_sale_count + sale_delta,
        we_owe_count=event_obligation_count(event_id) + obligation_delta,
        later_reduction_count=later_reductions,
        competing_event_count=competing_events,
        re_finalization_obligation_actions=re_finalization_obligation_actions,
        re_approval_credit_count=re_approval_credit_count(event_row),
    )
