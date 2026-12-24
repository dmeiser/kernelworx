from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence, Tuple, cast

from . import unit_common as _uc
from .show_and_sell_common import (
    active_event_sales,
    campaign_product_names,
    event_allocation_row,
    require_event_finalization_feasible,
    require_read_version,
    sale_sections,
    section_balance,
)

if TYPE_CHECKING:  # pragma: no cover
    from ..utils.show_and_sell_sale_models import SaleStockChange, WeOweTarget

AppError = _uc.AppError
show_and_sell_sale_models = _uc.show_and_sell_sale_models
ErrorCode = _uc.ErrorCode
IdempotentMutationRunner = _uc.IdempotentMutationRunner
SHOW_AND_SELL_ID_ARGUMENT = _uc.SHOW_AND_SELL_ID_ARGUMENT
WritePlan = _uc.WritePlan
catalog_or_not_found = _uc.catalog_or_not_found
catalog_products = _uc.catalog_products
idempotency_key = _uc.idempotency_key
number = _uc.number
once = _uc.once
read_expected_version = _uc.read_expected_version
replay = _uc.replay
require_input = _uc.require_input
require_unit_admin_or_not_found = _uc.require_unit_admin_or_not_found
resource_id = _uc.resource_id
allocation_models = _uc.allocation_models
get_logger = _uc.get_logger
inventory_models = _uc.inventory_models
position_payload = _uc.position_payload
sale_payment_models = _uc.sale_payment_models
show_and_sell_finalization_models = _uc.show_and_sell_finalization_models
show_and_sell_marker = _uc.show_and_sell_marker
show_and_sell_models = _uc.show_and_sell_models
unit_campaign_models = _uc.unit_campaign_models
utc_now_iso = _uc.utc_now_iso

CREATE_SALE_FIELD = "createShowAndSellSale"


CORRECT_SALE_FIELD = "correctShowAndSellSale"


VOID_SALE_FIELD = "voidShowAndSellSale"


def _sale_entry_window(event_row: Mapping[str, Any], expected_version: int, sale_at: str) -> bool:
    state: str = show_and_sell_sale_models.require_sale_state(event_row)
    live: bool = state == show_and_sell_sale_models.SALE_STATE_LIVE
    require_read_version(event_row, expected_version)
    show_and_sell_sale_models.require_sale_at_in_event(sale_at, event_row)
    return live


def _sale_payment_snapshot(
    payload: Mapping[str, Any], unit_id: str, *, require_active: bool
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    decision = sale_payment_models.sale_payment_decision(
        unit_id=unit_id,
        method_code=payload.get("paymentMethodCode"),
        other_details=payload.get("otherDetails"),
        require_active=require_active,
    )
    return cast(Dict[str, Any], decision["snapshot"]), decision["condition"]


def _kept_payment_details(payload: Mapping[str, Any], stored_code: str, stored_details: Optional[str]) -> Optional[str]:
    supplied = payload.get("otherDetails")
    if supplied is None:
        return stored_details
    return cast(Optional[str], sale_payment_models.normalize_other_details(stored_code, supplied))


def _restated_payment_result(
    stored_snapshot: Mapping[str, Any], details: Optional[str]
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    return {
        "methodCode": str(stored_snapshot["methodCode"]),
        "displayName": str(stored_snapshot["displayName"]),
        "otherDetails": details,
    }, None


def _correction_payment(
    payload: Mapping[str, Any], unit_id: str, stored_snapshot: Mapping[str, Any]
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    stored_code = str(stored_snapshot["methodCode"])
    stored_details = cast(Optional[str], stored_snapshot.get("otherDetails"))
    raw_code = payload.get("paymentMethodCode")
    if raw_code is None or sale_payment_models.normalize_method_code(raw_code) == stored_code:
        details = _kept_payment_details(payload, stored_code, stored_details)
        if details == stored_details:
            return dict(stored_snapshot), None
        return _restated_payment_result(stored_snapshot, details)
    return _sale_payment_snapshot(payload, unit_id, require_active=True)


def _require_sale_buyer(buyer: Optional[str], line_items: Sequence[Mapping[str, Any]]) -> Optional[str]:
    if show_and_sell_sale_models.buyer_name_required(line_items) and buyer is None:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "buyerName is required because at least one line creates We Owe; a We Owe obligation has no Account, only a buyer name",
        )
    return buyer


def _correction_buyer_fields(
    payload: Mapping[str, Any], sale_row: Mapping[str, Any], line_items: Sequence[Mapping[str, Any]]
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    name_raw = payload.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE)
    stored_name = cast(Optional[str], sale_row.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE))
    buyer = stored_name if name_raw is None else show_and_sell_sale_models.normalize_buyer_name(name_raw)
    _require_sale_buyer(buyer, line_items)
    phone_raw = payload.get(show_and_sell_sale_models.BUYER_PHONE_ATTRIBUTE)
    email_raw = payload.get(show_and_sell_sale_models.BUYER_EMAIL_ATTRIBUTE)
    return (
        buyer,
        cast(Optional[str], sale_row.get(show_and_sell_sale_models.BUYER_PHONE_ATTRIBUTE))
        if phone_raw is None
        else show_and_sell_sale_models.normalize_buyer_phone(phone_raw),
        cast(Optional[str], sale_row.get(show_and_sell_sale_models.BUYER_EMAIL_ATTRIBUTE))
        if email_raw is None
        else show_and_sell_sale_models.normalize_buyer_email(email_raw),
    )


def _sale_line_snapshot(campaign: Mapping[str, Any], lines: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    prices: Dict[str, Dict[str, Any]] = show_and_sell_sale_models.catalog_price_table(
        catalog_products(catalog_or_not_found(campaign))
    )
    items: List[Dict[str, Any]] = show_and_sell_sale_models.snapshot_line_items(lines, prices)
    return items


def _correction_line_items(
    sale_row: Mapping[str, Any], payload_lines: Sequence[Mapping[str, Any]], campaign: Mapping[str, Any]
) -> List[Dict[str, Any]]:
    original = {
        str(line[show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE]): line
        for line in cast(Sequence[Mapping[str, Any]], sale_row[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE])
    }
    items: List[Dict[str, Any]] = []
    for line in payload_lines:
        raw_id = line.get(show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE)
        if raw_id is None:
            items.extend(_sale_line_snapshot(campaign, [line]))
            continue
        line_item_id = show_and_sell_sale_models.normalize_line_item_id(raw_id)
        existing = original.get(line_item_id)
        if existing is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                "Show & Sell sale line not found: a lineItemId belongs to the sale that minted it",
            )
        requested_product = str(line[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
        if requested_product != str(existing[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]):
            raise AppError(
                ErrorCode.INVALID_INPUT,
                "a corrected line keeps the product it sold; move the quantity by omitting this "
                "line and adding a supplemental line for the other product",
            )
        items.append(
            show_and_sell_sale_models.reprice_line_item(
                existing,
                int(line[show_and_sell_sale_models.IMMEDIATE_QTY_ATTRIBUTE]),
                int(line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]),
            )
        )
    return items


def correction_obligation_plan(
    sale_row: Mapping[str, Any],
    line_items: Sequence[Mapping[str, Any]],
    *,
    obligations: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Tuple[List[Tuple[Dict[str, Any], WeOweTarget]], Dict[str, int]]:
    sale_id = str(sale_row[show_and_sell_sale_models.SALE_ID_ATTRIBUTE])
    event_id = str(sale_row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    corrected_by_line = {
        str(line[show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE]): int(
            line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]
        )
        for line in line_items
    }
    updates: List[Tuple[Dict[str, Any], WeOweTarget]] = []
    releases: Dict[str, int] = {}
    rows = obligations if obligations is not None else show_and_sell_sale_models.sale_obligations(event_id, sale_id)
    for row in rows:
        target = show_and_sell_sale_models.we_owe_correction_targets(
            row, corrected_by_line.get(str(row[show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE]), 0)
        )
        updates.append((dict(row), target))
        if target.release_qty:
            product = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
            releases[product] = releases.get(product, 0) + target.release_qty
    return updates, releases


def supplemental_obligations(
    sale_row: Mapping[str, Any],
    line_items: Sequence[Mapping[str, Any]],
    buyer: Optional[str],
    updates: Sequence[Tuple[Dict[str, Any], WeOweTarget]],
    now_iso: str,
) -> List[Dict[str, Any]]:
    owed_lines = {str(row[show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE]) for row, _target in updates}
    created: List[Dict[str, Any]] = []
    for line in line_items:
        if int(line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]) < 1:
            continue
        if str(line[show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE]) in owed_lines:
            continue
        if buyer is None:  # pragma: no cover - _require_sale_buyer ran before this plan was built
            raise AppError(ErrorCode.INTERNAL_ERROR, "a supplemental We Owe line requires a buyer name")
        created.append(
            show_and_sell_sale_models.build_we_owe_item(
                show_and_sell_id=str(sale_row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
                unit_campaign_id=str(sale_row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
                sale_id=str(sale_row[show_and_sell_sale_models.SALE_ID_ATTRIBUTE]),
                line_item=line,
                buyer_name=buyer,
                now_iso=now_iso,
            )
        )
    return created


def _create_stock_changes(
    event_row: Mapping[str, Any],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    totals: Mapping[str, int],
) -> List[Optional[SaleStockChange]]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    changes: List[Optional[SaleStockChange]] = []
    for product_id, immediate in totals.items():
        section = sections[product_id]
        changes.append(
            show_and_sell_sale_models.plan_sale_stock(
                show_and_sell_id=event_id,
                product_id=product_id,
                immediate_qty=immediate,
                allocation=event_allocation_row(section["allocations"], event_id),
                balance=section_balance(section),
            )
        )
    return changes


def _reversal_stock_changes(
    event_row: Mapping[str, Any],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    original_totals: Mapping[str, int],
    corrected_totals: Mapping[str, int],
) -> List[Optional[SaleStockChange]]:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    changes: List[Optional[SaleStockChange]] = []
    for product_id in sorted(set(original_totals) | set(corrected_totals)):
        delta = corrected_totals.get(product_id, 0) - original_totals.get(product_id, 0)
        if delta == 0:
            changes.append(None)
            continue
        section = sections[product_id]
        changes.append(
            show_and_sell_sale_models.corrected_sale_stock_change(
                show_and_sell_id=event_id,
                product_id=product_id,
                immediate_delta=delta,
                allocation=event_allocation_row(section["allocations"], event_id),
                balance=section_balance(section),
            )
        )
    return changes


def _stage_sale_balance_writes(
    plan: Any,
    campaign_id: str,
    changes: Sequence[Optional[SaleStockChange]],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    releases: Mapping[str, int],
    now_iso: str,
) -> Dict[str, int]:
    by_product = {change.product_id: change for change in changes if change is not None}
    produced: Dict[str, int] = {}
    for product_id in sorted(set(by_product) | set(releases)):
        change = by_product.get(product_id)
        section = sections[product_id]
        balance = section_balance(section)
        expected = number(balance[inventory_models.VERSION_ATTRIBUTE]) if balance is not None else 0
        plan.add(
            *inventory_models.inventory_balance_delta_action(
                unit_campaign_id=campaign_id,
                product_id=product_id,
                existing=balance,
                expected_version=expected,
                kernel_physical_delta=change.physical_delta if change is not None else 0,
                sold_possession_delta=-releases.get(product_id, 0),
                now_iso=now_iso,
            )
        )
        produced[product_id] = expected + 1
    return produced


def _stage_sale_stock_writes(
    plan: Any,
    event_row: Mapping[str, Any],
    changes: Sequence[Optional[SaleStockChange]],
    sections: Mapping[str, Mapping[str, List[Dict[str, Any]]]],
    produced_versions: Mapping[str, int],
    *,
    sale_id: str,
    caller_id: str,
    idempotency_key: str,
    now_iso: str,
) -> None:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    for change in changes:
        if change is None:
            continue
        plan.add(
            *show_and_sell_sale_models.sale_allocation_action(
                change, event_allocation_row(sections[change.product_id]["allocations"], event_id), now_iso
            )
        )
        plan.add(
            *show_and_sell_sale_models.sale_immediate_movement_action(
                event_row=event_row,
                sale_id=sale_id,
                change=change,
                actor_account_id=caller_id,
                occurred_at=now_iso,
                idempotency_key=idempotency_key,
                inventory_version=produced_versions.get(change.product_id),
            )
        )


def stage_sale_release_writes(
    plan: Any,
    updates: Sequence[Tuple[Dict[str, Any], WeOweTarget]],
    produced_versions: Mapping[str, int],
    caller_id: str,
    now_iso: str,
    idempotency_key: str,
) -> None:
    for row, target in updates:
        if not target.release_qty:
            continue
        product_id = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
        plan.add(
            *show_and_sell_sale_models.we_owe_release_movement_action(
                unit_campaign_id=str(row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
                product_id=product_id,
                we_owe_id=target.we_owe_id,
                release_qty=target.release_qty,
                inventory_version=produced_versions[product_id],
                actor_account_id=caller_id,
                occurred_at=now_iso,
                idempotency_key=idempotency_key,
            )
        )


def stage_obligation_writes(
    plan: Any,
    updates: Sequence[Tuple[Dict[str, Any], WeOweTarget]],
    created: Sequence[Mapping[str, Any]],
    now_iso: str,
) -> None:
    for row, target in updates:
        if target.changed:
            plan.add(*show_and_sell_sale_models.we_owe_update_action(row=row, target=target, updated_at=now_iso))
    for obligation in created:
        plan.add(*show_and_sell_sale_models.put_we_owe_action(obligation))


def _sale_product_ids(event_row: Mapping[str, Any], sale_products: Sequence[str]) -> List[str]:
    return list(
        show_and_sell_models.merge_product_ids(event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE), sale_products)
    )


def _stage_sale_event_write(
    plan: Any,
    event_row: Mapping[str, Any],
    *,
    expected_version: int,
    product_ids: Sequence[str],
    live: bool,
    caller_id: str,
    now_iso: str,
) -> None:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    if live:
        plan.add(
            *show_and_sell_sale_models.sale_event_action(
                show_and_sell_id=event_id,
                expected_version=expected_version,
                product_ids=product_ids,
                updated_by_account_id=caller_id,
                updated_at=now_iso,
            )
        )
        return
    stored = event_row.get(show_and_sell_models.ALLOCATION_DRAFT_ATTRIBUTE)
    draft: Dict[str, int] = (
        {str(name): int(value) for name, value in stored.items()} if isinstance(stored, Mapping) else {}
    )
    existing_products = {
        str(product_id) for product_id in event_row.get(show_and_sell_models.PRODUCT_IDS_ATTRIBUTE) or []
    }
    for product_id in product_ids:
        if product_id not in existing_products:
            draft.setdefault(product_id, 0)
    plan.add(
        *show_and_sell_models.assignment_draft_action(
            show_and_sell_id=event_id,
            expected_version=expected_version,
            product_ids=product_ids,
            draft=draft,
            updated_by_account_id=caller_id,
            updated_at=now_iso,
        )
    )


def obligations_by_sale(obligations: Sequence[Mapping[str, Any]]) -> Dict[str, List[Mapping[str, Any]]]:
    grouped: Dict[str, List[Mapping[str, Any]]] = {}
    for row in obligations:
        sale_id = str(row.get(show_and_sell_sale_models.SALE_ID_ATTRIBUTE) or "")
        grouped.setdefault(sale_id, []).append(row)
    for sale_rows in grouped.values():
        sale_rows.sort(key=lambda row: str(row.get(show_and_sell_sale_models.LINE_ITEM_ID_ATTRIBUTE) or ""))
    return grouped


def re_finalization_obligations(
    event_id: str,
    active_sales: Sequence[Mapping[str, Any]],
    obligations: Sequence[Mapping[str, Any]],
    now_iso: str,
) -> Tuple[List[Tuple[Dict[str, Any], WeOweTarget]], List[Dict[str, Any]], Dict[str, int]]:
    corrected_lines = {
        str(sale[show_and_sell_sale_models.SALE_ID_ATTRIBUTE]): cast(
            Sequence[Mapping[str, Any]], sale[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE]
        )
        for sale in active_sales
    }
    corrected_buyers = {
        str(sale[show_and_sell_sale_models.SALE_ID_ATTRIBUTE]): sale.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE)
        for sale in active_sales
    }
    grouped_obligations = obligations_by_sale(obligations)
    updates: List[Tuple[Dict[str, Any], WeOweTarget]] = []
    created: List[Dict[str, Any]] = []
    releases: Dict[str, int] = {}
    for sale_row in show_and_sell_sale_models.event_sale_rows(event_id):
        sale_id = str(sale_row[show_and_sell_sale_models.SALE_ID_ATTRIBUTE])
        line_items = corrected_lines.get(sale_id, [])
        sale_updates, sale_releases = correction_obligation_plan(
            sale_row, line_items, obligations=grouped_obligations.get(sale_id, ())
        )
        updates.extend((row, target) for row, target in sale_updates if target.changed or target.release_qty)
        for product_id, qty in sale_releases.items():
            releases[product_id] = releases.get(product_id, 0) + qty
        if sale_id not in corrected_lines:
            continue
        created.extend(
            supplemental_obligations(
                sale_row,
                line_items,
                corrected_buyers.get(sale_id, sale_row.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE)),
                sale_updates,
                now_iso,
            )
        )
    return updates, created, releases


def re_finalization_obligation_extra_actions(
    event_row: Mapping[str, Any], active_sales: Optional[Sequence[Mapping[str, Any]]] = None
) -> int:
    if show_and_sell_models.derive_event_status(event_row) != show_and_sell_models.STATUS_REOPENED:
        return 0
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    sales = active_event_sales(event_id) if active_sales is None else active_sales
    obligations = [
        row
        for row in show_and_sell_models.event_we_owe_rows(event_id)
        if str(row.get("entityType")) == show_and_sell_sale_models.WE_OWE_ENTITY_TYPE
    ]
    updates, created, _releases = re_finalization_obligations(event_id, sales, obligations, utc_now_iso())
    return sum(1 for _row, target in updates if target.release_qty) + len(created)


def _sale_feasible(
    event_row: Mapping[str, Any],
    product_ids: Sequence[str],
    *,
    sale_delta: int,
    pool_delta_cents: int,
    obligation_delta: int = 0,
    corrected_sale: Optional[Tuple[str, Sequence[Mapping[str, Any]], Optional[str]]] = None,
) -> None:
    event_id = str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    active_sales = active_event_sales(event_id)
    projected_pool = show_and_sell_finalization_models.whole_pool_cents(active_sales) + pool_delta_cents
    if projected_pool > show_and_sell_sale_models.MAX_MONEY_CENTS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"event sale pool cannot exceed {show_and_sell_sale_models.MAX_MONEY_CENTS} cents",
            details={
                "field": show_and_sell_finalization_models.WHOLE_POOL_CENTS_ATTRIBUTE,
                "maxCents": show_and_sell_sale_models.MAX_MONEY_CENTS,
                "projectedTotalCents": projected_pool,
            },
        )
    candidate_sales: Sequence[Mapping[str, Any]] = active_sales
    if corrected_sale is not None:
        corrected_id, corrected_lines, corrected_buyer = corrected_sale
        candidate_sales = [
            {
                **row,
                show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE: [dict(line) for line in corrected_lines],
                show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE: corrected_buyer,
            }
            if str(row[show_and_sell_sale_models.SALE_ID_ATTRIBUTE]) == corrected_id
            else row
            for row in active_sales
        ]
    extra_obligations = re_finalization_obligation_extra_actions(event_row, candidate_sales)
    require_event_finalization_feasible(
        event_row,
        len(product_ids),
        product_ids=product_ids,
        sale_delta=sale_delta,
        obligation_delta=obligation_delta,
        sale_count=len(active_sales),
        re_finalization_obligation_actions=extra_obligations,
    )


def _line_product_ids(row: Mapping[str, Any]) -> set[str]:
    return {
        str(line[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
        for line in cast(Sequence[Mapping[str, Any]], row[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE])
    }


def _sale_touched_products(
    sale_row: Mapping[str, Any], prior_row: Optional[Mapping[str, Any]], obligations: Sequence[Mapping[str, Any]]
) -> List[str]:
    products = _line_product_ids(sale_row)
    products |= {str(obligation[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]) for obligation in obligations}
    if prior_row is not None:
        products |= _line_product_ids(prior_row)
    return sorted(products)


def _sale_stock_answer(answer: Dict[str, Any], campaign_id: str, event_id: str, product_ids: Sequence[str]) -> None:
    sections = sale_sections(campaign_id, product_ids)
    product_names = campaign_product_names(campaign_id)
    for product_id in product_ids:
        section = sections[product_id]
        answer["allocations"].extend(
            show_and_sell_models.allocation_payload(row)
            for row in section["allocations"]
            if str(row.get(show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE) or "") == event_id
        )
        answer["inventoryPositions"].append(position_payload(campaign_id, product_id, section))
        warning = allocation_models.sequential_warning(
            product_id=product_id,
            sellable_qty=inventory_models.sellable_kernel_qty(section_balance(section)),
            allocations=section["allocations"],
            product_name=product_names.get(product_id),
        )
        if warning is not None:
            answer["warnings"].append(warning)


def _sale_answer(sale_row: Mapping[str, Any]) -> Dict[str, Any]:
    sale_id = str(sale_row[show_and_sell_sale_models.SALE_ID_ATTRIBUTE])
    event_id = str(sale_row[show_and_sell_sale_models.SHOW_AND_SELL_ID_ATTRIBUTE])
    campaign_id = str(sale_row[show_and_sell_sale_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    live = str(event_row[show_and_sell_models.STATUS_ATTRIBUTE]) != show_and_sell_models.STATUS_REOPENED
    revision = int(sale_row[show_and_sell_sale_models.REVISION_ATTRIBUTE])
    prior_row = show_and_sell_sale_models.read_sale_revision(event_id, sale_id, revision - 1) if revision > 1 else None
    obligations = [
        show_and_sell_sale_models.we_owe_payload(row)
        for row in show_and_sell_sale_models.sale_obligations(event_id, sale_id)
    ]
    product_ids = _sale_touched_products(sale_row, prior_row, obligations)
    answer: Dict[str, Any] = {
        "sale": show_and_sell_sale_models.sale_payload(sale_row),
        "priorRevision": (
            show_and_sell_sale_models.sale_revision_payload(prior_row) if prior_row is not None else None
        ),
        "obligations": obligations,
        "allocations": [],
        "inventoryPositions": [],
        "warnings": [],
        "eventVersion": number(event_row[show_and_sell_models.VERSION_ATTRIBUTE]),
        "draftOnly": not live,
    }
    if live and product_ids:
        _sale_stock_answer(answer, campaign_id, event_id, product_ids)
    return answer


def _load_sale_answer(stored: str) -> Dict[str, Any]:
    event_id, _, sale_id = stored.partition(":")
    return _sale_answer(show_and_sell_sale_models.load_sale_or_not_found(event_id, sale_id))


def _expected_revision(payload: Mapping[str, Any]) -> int:
    value = read_expected_version(payload, "saleVersion")
    if value is None:
        raise AppError(ErrorCode.INVALID_INPUT, "saleVersion.expectedVersion is required")
    return value


def _load_live_sale(event_id: str, sale_id: str, expected_revision: int) -> Dict[str, Any]:
    sale_row = dict(show_and_sell_sale_models.load_sale_or_not_found(event_id, sale_id))
    show_and_sell_sale_models.require_sale_active(sale_row)
    show_and_sell_sale_models.require_sale_revision(sale_row, expected_revision)
    return sale_row


def create_show_and_sell_sale(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    event_id = resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    expected_version = _uc.expected_version(payload)
    sale_at = show_and_sell_sale_models.normalize_sale_at(payload.get(show_and_sell_sale_models.SALE_AT_ATTRIBUTE))
    lines = show_and_sell_sale_models.normalize_sale_lines(payload.get(show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE))

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    unit_id = str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE])
    require_unit_admin_or_not_found(caller_id, unit_id, "Show & Sell not found")

    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(caller_id=caller_id, operation=CREATE_SALE_FIELD, scope=event_id, idempotency_key=key)
    replayed = replay(runner, keys, fingerprint, CREATE_SALE_FIELD, _load_sale_answer)
    if replayed is not None:
        return replayed

    live = _sale_entry_window(event_row, expected_version, sale_at)
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(campaign_id)
    line_items = _sale_line_snapshot(campaign, lines)
    show_and_sell_sale_models.require_we_owe_available(event_row, line_items)
    buyer = _require_sale_buyer(
        show_and_sell_sale_models.normalize_buyer_name(payload.get(show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE)),
        line_items,
    )
    snapshot, condition = _sale_payment_snapshot(payload, unit_id, require_active=True)

    now_iso = utc_now_iso()
    sale_id = show_and_sell_sale_models.new_sale_id()
    sale_row = show_and_sell_sale_models.build_show_and_sell_sale_item(
        show_and_sell_id=event_id,
        unit_id=unit_id,
        unit_campaign_id=campaign_id,
        sale_at=sale_at,
        entered_by_account_id=caller_id,
        line_items=line_items,
        payment_method_snapshot=snapshot,
        idempotency_key=key,
        now_iso=now_iso,
        sale_id=sale_id,
        buyer_name=buyer,
        buyer_phone=payload.get(show_and_sell_sale_models.BUYER_PHONE_ATTRIBUTE),
        buyer_email=payload.get(show_and_sell_sale_models.BUYER_EMAIL_ATTRIBUTE),
    )
    product_ids = _sale_product_ids(
        event_row, sorted({str(line[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]) for line in line_items})
    )
    _sale_feasible(
        event_row,
        product_ids,
        sale_delta=1,
        pool_delta_cents=int(sale_row[show_and_sell_sale_models.TOTAL_CENTS_ATTRIBUTE]),
        obligation_delta=_obligation_line_count(line_items),
    )

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=f"{event_id}:{sale_id}")
    plan.add(*show_and_sell_sale_models.put_sale_action(sale_row))
    if condition is not None:
        plan.add("ConditionCheck", condition)
    if live:
        totals = show_and_sell_sale_models.sale_line_quantities(line_items)
        sections = sale_sections(campaign_id, sorted(totals))
        changes = _create_stock_changes(event_row, sections, totals)
        produced = _stage_sale_balance_writes(plan, campaign_id, changes, sections, {}, now_iso)
        _stage_sale_stock_writes(
            plan,
            event_row,
            changes,
            sections,
            produced,
            sale_id=sale_id,
            caller_id=caller_id,
            idempotency_key=key,
            now_iso=now_iso,
        )
        for line in line_items:
            if int(line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]) < 1:
                continue
            if buyer is None:  # pragma: no cover - _require_sale_buyer ran before this plan was built
                raise AppError(ErrorCode.INTERNAL_ERROR, "a We Owe line requires a buyer name")
            plan.add(
                *show_and_sell_sale_models.put_we_owe_action(
                    show_and_sell_sale_models.build_we_owe_item(
                        show_and_sell_id=event_id,
                        unit_campaign_id=campaign_id,
                        sale_id=sale_id,
                        line_item=line,
                        buyer_name=buyer,
                        now_iso=now_iso,
                    )
                )
            )
    _stage_sale_event_write(
        plan,
        event_row,
        expected_version=expected_version,
        product_ids=product_ids,
        live=live,
        caller_id=caller_id,
        now_iso=now_iso,
    )

    build_result = once(lambda: _load_sale_answer(f"{event_id}:{sale_id}"))
    outcome = runner.execute(
        keys,
        plan,
        operation=CREATE_SALE_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{sale_id}",
        load_result=_load_sale_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    get_logger(__name__).info(
        "Show & Sell sale created",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        sale_id=sale_id,
        draft_only=answer["draftOnly"],
        obligations=len(answer["obligations"]),
    )
    return answer


def _obligation_line_count(line_items: Sequence[Mapping[str, Any]]) -> int:
    return sum(1 for line in line_items if int(line[show_and_sell_sale_models.WE_OWE_QTY_ATTRIBUTE]) > 0)


def correct_show_and_sell_sale(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    event_id = resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    sale_id = show_and_sell_sale_models.normalize_sale_id(resource_id(payload, "saleId"))
    expected_version = _uc.expected_version(payload)
    expected_revision = _expected_revision(payload)
    reason = show_and_sell_sale_models.normalize_sale_reason(payload.get(show_and_sell_sale_models.REASON_ATTRIBUTE))
    payload_lines = show_and_sell_sale_models.normalize_correction_lines(
        payload.get(show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE)
    )

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )
    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(caller_id=caller_id, operation=CORRECT_SALE_FIELD, scope=event_id, idempotency_key=key)
    replayed = replay(runner, keys, fingerprint, CORRECT_SALE_FIELD, _load_sale_answer)
    if replayed is not None:
        return replayed

    sale_row = _load_live_sale(event_id, sale_id, expected_revision)
    live = _sale_entry_window(event_row, expected_version, str(sale_row[show_and_sell_sale_models.SALE_AT_ATTRIBUTE]))
    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    campaign = unit_campaign_models.load_unit_campaign_or_not_found(campaign_id)
    line_items = _correction_line_items(sale_row, payload_lines, campaign)
    show_and_sell_sale_models.require_we_owe_available(event_row, line_items)
    buyer, buyer_phone, buyer_email = _correction_buyer_fields(payload, sale_row, line_items)
    snapshot, condition = _correction_payment(
        payload,
        str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]),
        sale_row[show_and_sell_sale_models.PAYMENT_SNAPSHOT_ATTRIBUTE],
    )

    now_iso = utc_now_iso()
    updates, releases = correction_obligation_plan(sale_row, line_items)
    created = supplemental_obligations(sale_row, line_items, buyer, updates, now_iso)
    original_totals = show_and_sell_sale_models.sale_line_quantities(
        cast(Sequence[Mapping[str, Any]], sale_row[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE])
    )
    corrected_totals = show_and_sell_sale_models.sale_line_quantities(line_items)
    product_ids = _sale_product_ids(
        event_row, sorted({str(line[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE]) for line in line_items})
    )
    corrected_total_cents = show_and_sell_sale_models.sale_total_cents(line_items)
    prior_total_cents = int(sale_row[show_and_sell_sale_models.TOTAL_CENTS_ATTRIBUTE])
    _sale_feasible(
        event_row,
        product_ids,
        sale_delta=0,
        pool_delta_cents=corrected_total_cents - prior_total_cents,
        obligation_delta=len(created) if live else 0,
        corrected_sale=(sale_id, line_items, buyer) if not live else None,
    )

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=f"{event_id}:{sale_id}")
    plan.add(
        *show_and_sell_sale_models.put_sale_revision_action(
            show_and_sell_sale_models.build_sale_revision_item(
                sale_row, corrected_by_account_id=caller_id, reason=reason, corrected_at=now_iso
            )
        )
    )
    plan.add(
        *show_and_sell_sale_models.sale_revision_update_action(
            show_and_sell_id=event_id,
            sale_id=sale_id,
            expected_revision=expected_revision,
            sets={
                show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE: [dict(line) for line in line_items],
                show_and_sell_sale_models.TOTAL_CENTS_ATTRIBUTE: corrected_total_cents,
                show_and_sell_sale_models.PAYMENT_SNAPSHOT_ATTRIBUTE: snapshot,
                show_and_sell_sale_models.BUYER_NAME_ATTRIBUTE: buyer,
                show_and_sell_sale_models.BUYER_PHONE_ATTRIBUTE: buyer_phone,
                show_and_sell_sale_models.BUYER_EMAIL_ATTRIBUTE: buyer_email,
                show_and_sell_sale_models.REVISION_ATTRIBUTE: expected_revision + 1,
            },
            updated_at=now_iso,
        )
    )
    if condition is not None:
        plan.add("ConditionCheck", condition)
    if live:
        sections = sale_sections(campaign_id, sorted(set(original_totals) | set(corrected_totals)))
        changes = _reversal_stock_changes(event_row, sections, original_totals, corrected_totals)
        produced = _stage_sale_balance_writes(plan, campaign_id, changes, sections, releases, now_iso)
        _stage_sale_stock_writes(
            plan,
            event_row,
            changes,
            sections,
            produced,
            sale_id=sale_id,
            caller_id=caller_id,
            idempotency_key=key,
            now_iso=now_iso,
        )
        stage_obligation_writes(plan, updates, created, now_iso)
        stage_sale_release_writes(plan, updates, produced, caller_id, now_iso, key)
    _stage_sale_event_write(
        plan,
        event_row,
        expected_version=expected_version,
        product_ids=product_ids,
        live=live,
        caller_id=caller_id,
        now_iso=now_iso,
    )

    build_result = once(lambda: _load_sale_answer(f"{event_id}:{sale_id}"))
    outcome = runner.execute(
        keys,
        plan,
        operation=CORRECT_SALE_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{sale_id}",
        load_result=_load_sale_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    get_logger(__name__).info(
        "Show & Sell sale corrected",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        sale_id=sale_id,
        revision=expected_revision + 1,
        draft_only=answer["draftOnly"],
    )
    return answer


def void_show_and_sell_sale(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    payload = require_input(event)
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    event_id = resource_id(payload, SHOW_AND_SELL_ID_ARGUMENT)
    sale_id = show_and_sell_sale_models.normalize_sale_id(resource_id(payload, "saleId"))
    expected_version = _uc.expected_version(payload)
    expected_revision = _expected_revision(payload)
    reason = show_and_sell_sale_models.normalize_sale_reason(payload.get(show_and_sell_sale_models.REASON_ATTRIBUTE))

    event_row = show_and_sell_models.load_show_and_sell_or_not_found(event_id)
    require_unit_admin_or_not_found(
        caller_id, str(event_row[show_and_sell_models.UNIT_ID_ATTRIBUTE]), "Show & Sell not found"
    )
    runner = IdempotentMutationRunner()
    keys = show_and_sell_marker(caller_id=caller_id, operation=VOID_SALE_FIELD, scope=event_id, idempotency_key=key)
    replayed = replay(runner, keys, fingerprint, VOID_SALE_FIELD, _load_sale_answer)
    if replayed is not None:
        return replayed

    sale_row = _load_live_sale(event_id, sale_id, expected_revision)
    live = _sale_entry_window(event_row, expected_version, str(sale_row[show_and_sell_sale_models.SALE_AT_ATTRIBUTE]))

    campaign_id = str(event_row[show_and_sell_models.UNIT_CAMPAIGN_ID_ATTRIBUTE])
    original_items = cast(Sequence[Mapping[str, Any]], sale_row[show_and_sell_sale_models.LINE_ITEMS_ATTRIBUTE])
    original_totals = show_and_sell_sale_models.sale_line_quantities(original_items)
    empty_totals = {product_id: 0 for product_id in original_totals}
    updates: List[Tuple[Dict[str, Any], WeOweTarget]] = []
    releases: Dict[str, int] = {}
    for row in show_and_sell_sale_models.sale_obligations(event_id, sale_id):
        target = show_and_sell_sale_models.we_owe_correction_targets(row, 0)
        updates.append((dict(row), target))
        if target.release_qty:
            product = str(row[show_and_sell_sale_models.PRODUCT_ID_ATTRIBUTE])
            releases[product] = releases.get(product, 0) + target.release_qty

    now_iso = utc_now_iso()
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=f"{event_id}:{sale_id}")
    plan.add(
        *show_and_sell_sale_models.put_sale_revision_action(
            show_and_sell_sale_models.build_sale_revision_item(
                sale_row, corrected_by_account_id=caller_id, reason=reason, corrected_at=now_iso
            )
        )
    )
    plan.add(
        *show_and_sell_sale_models.sale_revision_update_action(
            show_and_sell_id=event_id,
            sale_id=sale_id,
            expected_revision=expected_revision,
            sets={
                show_and_sell_sale_models.STATUS_ATTRIBUTE: show_and_sell_sale_models.SALE_STATUS_VOIDED,
                show_and_sell_sale_models.VOIDED_BY_ATTRIBUTE: caller_id,
                show_and_sell_sale_models.VOIDED_AT_ATTRIBUTE: now_iso,
                show_and_sell_sale_models.REVISION_ATTRIBUTE: expected_revision + 1,
            },
            updated_at=now_iso,
        )
    )
    if live:
        sections = sale_sections(campaign_id, sorted(original_totals))
        changes = _reversal_stock_changes(event_row, sections, original_totals, empty_totals)
        produced = _stage_sale_balance_writes(plan, campaign_id, changes, sections, releases, now_iso)
        _stage_sale_stock_writes(
            plan,
            event_row,
            changes,
            sections,
            produced,
            sale_id=sale_id,
            caller_id=caller_id,
            idempotency_key=key,
            now_iso=now_iso,
        )
        stage_obligation_writes(plan, updates, [], now_iso)
        stage_sale_release_writes(plan, updates, produced, caller_id, now_iso, key)
    _stage_sale_event_write(
        plan,
        event_row,
        expected_version=expected_version,
        product_ids=_sale_product_ids(event_row, list(original_totals)),
        live=live,
        caller_id=caller_id,
        now_iso=now_iso,
    )

    build_result = once(lambda: _load_sale_answer(f"{event_id}:{sale_id}"))
    outcome = runner.execute(
        keys,
        plan,
        operation=VOID_SALE_FIELD,
        fingerprint=fingerprint,
        result_id=f"{event_id}:{sale_id}",
        load_result=_load_sale_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    answer = build_result()
    get_logger(__name__).info(
        "Show & Sell sale voided",
        show_and_sell_id=event_id,
        caller_id=caller_id,
        sale_id=sale_id,
        draft_only=answer["draftOnly"],
    )
    return answer
