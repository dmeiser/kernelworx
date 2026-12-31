# cspell:ignore reswap retarget
from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.utils import ids, unit_auth
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.ui_helpers import (
        child_request,
        format_iso_date,
        format_iso_datetime_in_tz,
        parse_int_field,
        parse_json_response,
        parse_request_data,
        render_ui,
        with_toast,
    )
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from utils import ids, unit_auth
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.ui_helpers import (
            child_request,
            format_iso_date,
            format_iso_datetime_in_tz,
            parse_int_field,
            parse_json_response,
            parse_request_data,
            render_ui,
            with_toast,
        )
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..utils import ids, unit_auth
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.ui_helpers import (
            child_request,
            format_iso_date,
            format_iso_datetime_in_tz,
            parse_int_field,
            parse_json_response,
            parse_request_data,
            render_ui,
            with_toast,
        )

_NO_STORE = "no-store"
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DEFAULT_MOVEMENTS_LIMIT = 25
_MOVEMENT_LABELS: dict[str, str] = {
    "RECEIPT": "Receipt",
    "ADJUSTMENT": "Adjustment",
    "COUNCIL_ON_ORDER_UPDATED": "Council On Order",
    "COUNCIL_ON_ORDER_ADJUSTMENT": "Council On Order Adjustment",
    "CUSTODY_ISSUE": "Custody Issued",
    "CUSTODY_RETURN": "Custody Returned",
    "SCOUT_CUSTODY_ORDER_FULFILLMENT": "Scout Custody Sale",
    "ORDER_FULFILLMENT_KERNEL_STOCK": "Order Fulfilled (Kernel Stock)",
    "ORDER_FULFILLMENT_SCOUT_CUSTODY": "Order Fulfilled (Scout Custody)",
    "ORDER_FULFILLMENT_COUNCIL_DIRECT": "Order Fulfilled (Council Direct)",
    "ORDER_FULFILLMENT_EXTERNAL_COUNCIL": "Order Fulfilled (External Council)",
    "ORDER_FULFILLMENT_REVERSAL": "Fulfillment Reversed",
    "EVENT_ASSIGN": "Event Stock Assigned",
    "EVENT_RELEASE": "Event Stock Released",
    "EVENT_RETURN_VARIANCE": "Event Return Variance",
    "EVENT_ALLOCATION_RELEASE": "Event Allocation Released",
    "EVENT_AUTO_REDUCE": "Event Allocation Auto-Reduced",
    "SHOW_AND_SELL_FINALIZATION_VARIANCE": "Show & Sell Finalization Variance",
    "SHOW_AND_SELL_SALE": "Show & Sell Sale",
    "SHOW_AND_SELL_SALE_CORRECTION": "Show & Sell Sale Corrected",
    "SHOW_AND_SELL_SALE_VOID": "Show & Sell Sale Voided",
    "WE_OWE_RESERVE": "We Owe Reserved",
    "WE_OWE_RELEASE": "We Owe Released",
    "WE_OWE_FULFILLMENT": "We Owe Fulfilled (Kernel Stock)",
    "WE_OWE_EXTERNAL_FULFILLMENT": "We Owe Fulfilled (External Council)",
    "WE_OWE_CANCEL": "We Owe Cancelled",
}
_SOURCE_LABELS: dict[str, str] = {
    "KERNEL_STOCK": "Kernel Stock",
    "RESERVED_KERNEL": "Reserved Kernel Stock",
    "COUNCIL_DIRECT": "Council Direct",
    "EXTERNAL_COUNCIL": "Council Direct",
    "SCOUT_CUSTODY": "Scout Custody",
}
_MOVEMENT_FORWARD_PARAMS = ("productId", "movementType", "profileId", "startAt", "endAt")
_SALE_MOVEMENT_NOTES: dict[str, str] = {
    "SHOW_AND_SELL_SALE": "Booth sale recorded",
    "SHOW_AND_SELL_SALE_CORRECTION": "Booth sale corrected",
    "SHOW_AND_SELL_SALE_VOID": "Booth sale voided",
}
_RAW_MOVEMENT_ID_RE = re.compile(r"\s*(?:SALE|WE_OWE|EVENT|FULFILLMENT)#\S*")

VerifiedUc = tuple[dict[str, Any], dict[str, Any]]


def _verify_ui_admin(req: HttpRequest) -> VerifiedUc:
    assert req.caller_account_id is not None
    return unit_auth.verify_unit_campaign_admin(req.caller_account_id, req.path_params["unitCampaignId"])


def _format_short_date(raw: Any) -> str:
    return format_iso_date(raw, style="short") if isinstance(raw, str) else ""


def _order_error_id(order_id: str) -> str:
    return f"kw-order-error-{order_id.encode('utf-8').hex()}"


def _sum_line_progress(line_items: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    total_qty = 0
    total_fulfilled = 0
    for line in line_items:
        total_qty += int(line.get("quantity") or 0)
        total_fulfilled += int(line.get("fulfilledQuantity") or 0)
    return total_qty, total_fulfilled


def _fulfillment_progress_status(line_items: Sequence[Mapping[str, Any]]) -> tuple[str, str]:
    total_qty, total_fulfilled = _sum_line_progress(line_items)
    if total_fulfilled <= 0:
        return "Unfulfilled", "default"
    if total_fulfilled >= total_qty:
        return "Fulfilled", "success"
    return "Partially Fulfilled", "primary"


def _copy_optional_int(payload: dict[str, Any], data: Mapping[str, Any], key: str) -> None:
    raw = data.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return
    payload[key] = parse_int_field(data, key, key)


def _copy_optional_text(payload: dict[str, Any], data: Mapping[str, Any], key: str) -> None:
    raw = data.get(key)
    if isinstance(raw, str) and raw.strip():
        payload[key] = raw.strip()


def _new_idempotency_key() -> str:
    return str(uuid.uuid4())


def _product_name_map_from_uc(unit_campaign: Mapping[str, Any]) -> dict[str, str]:
    from . import rest_inventory as ops

    catalog = ops._load_catalog(str(unit_campaign["catalogId"]))
    return {
        product_id: str(product.get("productName") or product_id)
        for product_id, product in ops._catalog_products_map(catalog).items()
    }


def _reversal_target_id(entry: Any) -> str | None:
    if not isinstance(entry, Mapping) or entry.get("recordType") != "REVERSAL":
        return None
    target = entry.get("reversalOfFulfillmentId")
    return str(target) if target else None


def _reversed_fulfillment_ids(order: Mapping[str, Any]) -> set[str]:
    targets = (_reversal_target_id(entry) for entry in order.get("fulfillments") or [])
    return {target for target in targets if target is not None}


def _lookup_catalog_name(product_id: str, catalog_names: Mapping[str, str]) -> str:
    return catalog_names.get(product_id, product_id)


def _decorate_line_items(order: Mapping[str, Any], catalog_names: Mapping[str, str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in order.get("lineItems") or []:
        item = dict(line)
        if not item.get("productName"):
            item["productName"] = _lookup_catalog_name(str(item.get("productId") or ""), catalog_names)
        items.append(item)
    return items


def _fulfillment_product_names(
    line_items: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, str], dict[str, str]]:
    by_line: dict[str, str] = {}
    by_product: dict[str, str] = {}
    for line in line_items:
        product_id = str(line.get("productId") or "")
        product_name = str(line.get("productName") or product_id)
        by_line[str(line["lineItemId"])] = product_name
        by_product[product_id] = product_name
    return by_line, by_product


def _resolve_fulfillment_product_name(
    line_id: str,
    product_id: str,
    by_line: Mapping[str, str],
    by_product: Mapping[str, str],
    catalog_names: Mapping[str, str],
) -> str:
    name = by_line.get(line_id)
    if not name:
        name = by_product.get(product_id)
    if not name:
        name = _lookup_catalog_name(product_id, catalog_names)
    return name


def _fulfillment_history_labels(is_reversal: bool, qty: int) -> tuple[str, str]:
    label = "Reversal" if is_reversal else "Fulfillment"
    signed = f"-{qty}" if is_reversal else str(qty)
    return label, signed


def _decorate_single_fulfillment(
    entry: Mapping[str, Any],
    by_line: Mapping[str, str],
    by_product: Mapping[str, str],
    catalog_names: Mapping[str, str],
) -> dict[str, Any]:
    item = dict(entry)
    line_id = str(item.get("lineItemId") or "")
    product_id = str(item.get("productId") or "")
    item["productName"] = _resolve_fulfillment_product_name(line_id, product_id, by_line, by_product, catalog_names)
    source = str(item.get("source", ""))
    qty = int(item.get("quantity") or 0)
    record_label, signed_qty = _fulfillment_history_labels(item.get("recordType") == "REVERSAL", qty)
    item["sourceLabel"] = _SOURCE_LABELS.get(source, source)
    item["recordTypeLabel"] = record_label
    item["signedQuantity"] = signed_qty
    return item


def _decorate_order(order: Mapping[str, Any], catalog_names: Mapping[str, str]) -> dict[str, Any]:
    line_items = _decorate_line_items(order, catalog_names)
    by_line, by_product = _fulfillment_product_names(line_items)
    fulfillments = [
        _decorate_single_fulfillment(entry, by_line, by_product, catalog_names)
        for entry in order.get("fulfillments") or []
    ]
    status_label, status_variant = _fulfillment_progress_status(line_items)
    return {
        **dict(order),
        "sellerDisplay": str(order.get("sellerName") or "Scout"),
        "lineItems": line_items,
        "fulfillments": fulfillments,
        "reversedFulfillmentIds": _reversed_fulfillment_ids(order),
        "orderErrorId": _order_error_id(str(order.get("orderId") or "")),
        "fulfillmentStatus": status_label,
        "fulfillmentStatusVariant": status_variant,
    }


def _decorate_orders(
    orders: Sequence[Mapping[str, Any]],
    *,
    product_names: Mapping[str, str],
) -> list[dict[str, Any]]:
    decorated: list[dict[str, Any]] = []
    for idx, order in enumerate(orders, start=1):
        item = _decorate_order(order, product_names)
        item["orderNumberLabel"] = f"Order #{idx}"
        decorated.append(item)
    return decorated


def _normalize_order_sort_date(raw_date: str) -> str:
    if _ISO_DATE_RE.fullmatch(raw_date):
        return f"{raw_date}T00:00:00.000000Z"
    try:
        return datetime.fromisoformat(raw_date.replace("Z", "+00:00")).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        return raw_date


def _order_sort_tuple(order: Mapping[str, Any]) -> tuple[str, str]:
    sort_key = order.get("orderSortKey")
    order_id = str(order.get("orderId") or "")
    if isinstance(sort_key, str) and sort_key.strip():
        return sort_key, order_id
    return _normalize_order_sort_date(str(order.get("orderDate") or "")), order_id


def _is_older_than_page_tail(
    orders: Sequence[Mapping[str, Any]],
    override_order: Mapping[str, Any],
    next_token: str | None,
) -> bool:
    if not next_token or not orders:
        return False
    return _order_sort_tuple(override_order) < _order_sort_tuple(orders[-1])


def _replace_in_place(
    orders: Sequence[Mapping[str, Any]],
    target_id: str,
    override_order: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], bool]:
    replaced = False
    rows: list[dict[str, Any]] = []
    for order in orders:
        if str(order.get("orderId", "")) == target_id:
            rows.append(dict(override_order))
            replaced = True
        else:
            rows.append(dict(order))
    return rows, replaced


def _replace_matching_order(
    orders: Sequence[Mapping[str, Any]],
    target_id: str,
    override_order: Mapping[str, Any],
    *,
    next_token: str | None = None,
) -> list[dict[str, Any]]:
    rows, replaced = _replace_in_place(orders, target_id, override_order)
    if replaced or _is_older_than_page_tail(rows, override_order, next_token):
        return rows
    return [dict(override_order), *rows]


def _overlay_order(
    orders: Sequence[Mapping[str, Any]],
    override_order: Mapping[str, Any] | None,
    *,
    next_token: str | None = None,
) -> list[dict[str, Any]]:
    if not isinstance(override_order, Mapping) or not override_order.get("orderId"):
        return [dict(order) for order in orders]
    return _replace_matching_order(orders, str(override_order["orderId"]), override_order, next_token=next_token)


def _receipt_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "productId": data.get("productId"),
        "quantity": parse_int_field(data, "quantity", "quantity"),
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", default=0),
    }
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _adjustment_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "productId": data.get("productId"),
        "quantityDelta": parse_int_field(data, "quantityDelta", "quantityDelta"),
        "reason": data.get("reason"),
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", default=0),
    }
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _council_on_order_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "productId": data.get("productId"),
        "quantityDelta": parse_int_field(data, "quantityDelta", "quantityDelta"),
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", default=0),
    }
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _custody_issue_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "profileId": data.get("profileId"),
        "productId": data.get("productId"),
        "quantity": parse_int_field(data, "quantity", "quantity"),
        "expectedBalanceVersion": parse_int_field(data, "expectedBalanceVersion", "expectedBalanceVersion", default=0),
    }
    _copy_optional_int(payload, data, "expectedCustodyVersion")
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _blank_value(raw: Any) -> bool:
    return raw is None or (isinstance(raw, str) and not raw.strip())


def _as_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    return [raw] if raw is not None else []


def _at_index(values: Sequence[Any], index: int) -> Any:
    return values[index] if index < len(values) else None


def _optional_int_value(raw: Any) -> int | None:
    if _blank_value(raw):
        return None
    return parse_int_field({"value": raw}, "value", "quantity")


def _attach_return_versions(item: dict[str, Any], bal_raw: Any, custody_version_raw: Any) -> None:
    bal_ver = _optional_int_value(bal_raw)
    if bal_ver is not None:
        item["expectedBalanceVersion"] = bal_ver
    custody_ver = _optional_int_value(custody_version_raw)
    if custody_ver is not None:
        item["expectedCustodyVersion"] = custody_ver


def _custody_return_item(
    product_id: Any,
    qty_raw: Any,
    bal_raw: Any,
    custody_version_raw: Any,
) -> dict[str, Any] | None:
    if _blank_value(qty_raw):
        return None
    qty = parse_int_field({"quantity": qty_raw}, "quantity", "quantity")
    if qty == 0:
        return None
    item: dict[str, Any] = {"productId": product_id, "quantity": qty}
    _attach_return_versions(item, bal_raw, custody_version_raw)
    return item


def _custody_return_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    product_ids = _as_list(data.get("productId"))
    quantities = _as_list(data.get("quantity"))
    bal_versions = _as_list(data.get("expectedBalanceVersion"))
    custody_vers = _as_list(data.get("expectedCustodyVersion"))
    items: list[dict[str, Any]] = []
    for index, product_id in enumerate(product_ids):
        parsed = _custody_return_item(
            product_id,
            _at_index(quantities, index),
            _at_index(bal_versions, index),
            _at_index(custody_vers, index),
        )
        if parsed is not None:
            items.append(parsed)
    if not items:
        raise AppError(ErrorCode.INVALID_INPUT, "Enter at least one return quantity")
    payload: dict[str, Any] = {"profileId": data.get("profileId"), "items": items}
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _custody_return_request_body(req: HttpRequest) -> dict[str, Any]:
    if isinstance(req.json_body, dict):
        return dict(req.json_body)
    return _custody_return_payload(parse_request_data(req))


def _fulfill_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "lineItemId": data.get("lineItemId"),
        "source": data.get("source"),
        "quantity": parse_int_field(data, "quantity", "quantity"),
        "expectedFulfillmentVersion": parse_int_field(data, "expectedFulfillmentVersion", "expectedFulfillmentVersion"),
    }
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _reverse_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "expectedFulfillmentVersion": parse_int_field(data, "expectedFulfillmentVersion", "expectedFulfillmentVersion"),
    }
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _uc_path_id(unit_campaign_id: Any) -> str:
    return quote(ids.strip_prefix(str(unit_campaign_id)), safe="")


def _decorate_stock_product(product: Mapping[str, Any], after_basis: bool) -> dict[str, Any]:
    physical_need = int(product["physicalStockCouncilNeed"])
    assignment_need = int(product["afterAssignmentsCouncilNeed"])
    return {
        **dict(product),
        "primaryNeed": assignment_need if after_basis else physical_need,
        "secondaryNeed": physical_need if after_basis else assignment_need,
    }


def _stock_html(req: HttpRequest, *, verified_uc: VerifiedUc) -> HttpResponse:
    from . import rest_inventory as ops

    inventory = parse_json_response(ops.get_unit_campaign_inventory(child_request(req), verified_uc=verified_uc))
    basis = str(inventory["councilNeedBasis"])
    after_basis = basis == "AFTER_ASSIGNMENTS"
    unit_campaign = inventory["unitCampaign"]
    return render_ui(
        "inventory/stock.html",
        cache_control=_NO_STORE,
        unit=inventory["unit"],
        unit_campaign=unit_campaign,
        uc_encoded=_uc_path_id(unit_campaign["unitCampaignId"]),
        council_need_basis=basis,
        primary_label="After Assignments" if after_basis else "Physical Stock",
        secondary_label="Physical Stock" if after_basis else "After Assignments",
        products=[_decorate_stock_product(p, after_basis) for p in inventory["products"]],
        new_idempotency_key=_new_idempotency_key,
    )


def _ensure_custody_card(cards_by_pid: dict[str, dict[str, Any]], row: Mapping[str, Any]) -> dict[str, Any]:
    pid = str(row["profileId"])
    card = cards_by_pid.get(pid)
    if card is not None:
        return card
    created: dict[str, Any] = {
        "profileId": pid,
        "sellerName": str(row["sellerName"]),
        "memberStatus": str(row.get("memberStatus", "REMOVED")),
        "totalQty": 0,
        "custodyItems": [],
    }
    cards_by_pid[pid] = created
    return created


def _custody_group_sort_key(card: Mapping[str, Any]) -> tuple[int, str]:
    rank = 0 if card["memberStatus"] == "ACTIVE" else 1
    return rank, str(card["sellerName"]).casefold()


def _build_custody_groups(
    custody_balances: Sequence[Mapping[str, Any]],
    product_versions: Mapping[str, int],
) -> list[dict[str, Any]]:
    cards_by_pid: dict[str, dict[str, Any]] = {}
    for row in custody_balances:
        card = _ensure_custody_card(cards_by_pid, row)
        card["totalQty"] += int(row["withScoutQty"])
        item = dict(row)
        item["expectedBalanceVersion"] = product_versions.get(str(row["productId"]), 0)
        card["custodyItems"].append(item)
    cards = list(cards_by_pid.values())
    cards.sort(key=_custody_group_sort_key)
    return cards


def _is_removed_custody_holder(card: Mapping[str, Any]) -> bool:
    return str(card["memberStatus"]) == "REMOVED" and int(card["totalQty"]) > 0


def _removed_custody_holders(groups: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(g) for g in groups if _is_removed_custody_holder(g)]


def _in_catalog_products(products: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [p for p in products if p["inCatalog"]]


def _custody_html(req: HttpRequest, *, verified_uc: VerifiedUc) -> HttpResponse:
    from . import rest_inventory as ops

    inventory = parse_json_response(ops.get_unit_campaign_inventory(child_request(req), verified_uc=verified_uc))
    products = inventory["products"]
    product_versions = {str(p["productId"]): int(p["version"]) for p in products}
    groups = _build_custody_groups(inventory["custodyBalances"], product_versions)
    removed_holders = _removed_custody_holders(groups)
    in_catalog_products = _in_catalog_products(products)
    unit_campaign = inventory["unitCampaign"]
    return render_ui(
        "inventory/custody.html",
        cache_control=_NO_STORE,
        unit=inventory["unit"],
        unit_campaign=unit_campaign,
        uc_encoded=_uc_path_id(unit_campaign["unitCampaignId"]),
        products=in_catalog_products,
        custody_groups=groups,
        removed_holders=removed_holders,
        active_members=[m for m in inventory["members"] if m.get("status") == "ACTIVE"],
        new_idempotency_key=_new_idempotency_key,
    )


def _movement_delta_class(quantity_delta: int) -> str:
    if quantity_delta > 0:
        return "kw-movement-delta--pos"
    if quantity_delta < 0:
        return "kw-movement-delta--neg"
    return "kw-movement-delta--zero"


def _movement_display_timestamp(occurred_raw: str, unit_tz: str) -> str:
    formatted = format_iso_datetime_in_tz(occurred_raw, unit_tz)
    if not formatted:
        return occurred_raw
    return formatted


def _format_movement_note(raw_reason: Any, movement_type: str) -> str:
    text = raw_reason.strip() if isinstance(raw_reason, str) else ""
    if not text:
        return ""
    preset = _SALE_MOVEMENT_NOTES.get(text.split(maxsplit=1)[0], "")
    if preset:
        return preset
    if not _RAW_MOVEMENT_ID_RE.search(text):
        return str(raw_reason)
    cleaned = _RAW_MOVEMENT_ID_RE.sub("", text)
    return re.sub(r"\s{2,}", " ", cleaned).strip(" -·:")


def _decorate_movement(movement: Mapping[str, Any], unit_tz: str) -> dict[str, Any]:
    occurred_raw = str(movement.get("occurredAt", ""))
    qty_delta = int(movement["quantityDelta"])
    return {
        **dict(movement),
        "occurredAtDisplay": _movement_display_timestamp(occurred_raw, unit_tz),
        "displayReason": _format_movement_note(movement.get("reason"), str(movement.get("movementType", ""))),
        "deltaText": inv_d.format_movement_deltas(
            int(movement["physicalDelta"]),
            int(movement["soldInPossessionDelta"]),
            int(movement["councilOnOrderDelta"]),
            int(movement["custodyDelta"]),
        ),
        "deltaClass": _movement_delta_class(qty_delta),
    }


def _non_blank_params(params: Mapping[str, str], keys: Sequence[str]) -> dict[str, str]:
    picked: dict[str, str] = {}
    for key in keys:
        value = params.get(key)
        if value:
            picked[key] = value
    return picked


def _movement_query_params(params: Mapping[str, str]) -> dict[str, str]:
    query = _non_blank_params(params, _MOVEMENT_FORWARD_PARAMS)
    limit = params.get("limit")
    query["limit"] = limit if limit else str(_DEFAULT_MOVEMENTS_LIMIT)
    return query


def _movements_load_more_url(uc_encoded: str, query: Mapping[str, str], next_token: Any) -> str:
    if not next_token:
        return ""
    load_params = dict(query)
    load_params["append"] = "1"
    load_params["nextToken"] = str(next_token)
    return f"/api/ui/inventory/unit-campaigns/{uc_encoded}/movements?{urlencode(load_params)}"


def _movements_template_context(req: HttpRequest, verified_uc: VerifiedUc) -> dict[str, Any]:
    from . import rest_inventory as ops

    _, unit_campaign = verified_uc
    query = _movement_query_params(req.query_params)
    next_token_param = req.query_params.get("nextToken")
    if next_token_param:
        query["nextToken"] = next_token_param
    movements_data = parse_json_response(
        ops.list_movements(child_request(req, query_params=query), verified_uc=verified_uc)
    )
    uc_encoded = _uc_path_id(ids.ensure_unit_campaign_id(req.path_params["unitCampaignId"]))
    unit_tz = str(verified_uc[0].get("timezone", "America/Denver"))
    next_token = movements_data["nextToken"]
    return {
        "cache_control": _NO_STORE,
        "uc_encoded": uc_encoded,
        "movements": [_decorate_movement(m, unit_tz) for m in movements_data["movements"]],
        "next_token": next_token,
        "append_mode": req.query_params.get("append") == "1",
        "product_names": _product_name_map_from_uc(unit_campaign),
        "movement_labels": _MOVEMENT_LABELS,
        "load_more_url": _movements_load_more_url(uc_encoded, query, next_token),
        "active_product_id": req.query_params.get("productId", ""),
        "active_movement_type": req.query_params.get("movementType", ""),
    }


def _movements_table_html(req: HttpRequest, *, verified_uc: VerifiedUc) -> HttpResponse:
    return render_ui("inventory/_movements.html", **_movements_template_context(req, verified_uc))


def _movements_tab_html(req: HttpRequest, *, verified_uc: VerifiedUc) -> HttpResponse:
    return render_ui("inventory/movements.html", **_movements_template_context(req, verified_uc))


def _fulfillment_html(
    req: HttpRequest,
    *,
    verified_uc: VerifiedUc,
    override_order: Mapping[str, Any] | None = None,
    full_panel: bool = False,
) -> HttpResponse:
    from . import rest_inventory as ops

    _, unit_campaign = verified_uc
    query_params: Mapping[str, str] = {} if full_panel else req.query_params
    append_mode = False if full_panel else req.query_params.get("append") == "1"
    orders_data = parse_json_response(
        ops.list_unit_orders(child_request(req, query_params=query_params), verified_uc=verified_uc)
    )
    product_names = _product_name_map_from_uc(unit_campaign)
    next_token = orders_data["nextToken"]
    merged_orders = _overlay_order(orders_data["orders"], override_order, next_token=next_token)
    unit_campaign_id = str(unit_campaign["unitCampaignId"])
    return render_ui(
        "inventory/fulfillment.html",
        cache_control=_NO_STORE,
        unit_campaign_id=unit_campaign_id,
        uc_encoded=_uc_path_id(unit_campaign_id),
        orders=_decorate_orders(merged_orders, product_names=product_names),
        next_token=next_token,
        append_mode=append_mode,
        new_idempotency_key=_new_idempotency_key,
        format_date=_format_short_date,
    )


def _validation_alert_response(exc: AppError) -> HttpResponse:
    status = 409 if exc.error_code == ErrorCode.CONFLICT else 422
    return render_ui(
        "partials/validation_alert.html",
        message=exc.message,
        status_code=status,
        cache_control=_NO_STORE,
    )


def _run_inline_mutation(
    action: Callable[[], HttpResponse],
    render_success: Callable[[dict[str, Any]], HttpResponse],
    toast_message: str,
) -> HttpResponse:
    try:
        result = parse_json_response(action())
    except AppError as exc:
        if exc.error_code in {ErrorCode.CONFLICT, ErrorCode.INVALID_INPUT}:
            return _validation_alert_response(exc)
        raise
    return with_toast(render_success(result), toast_message)


def _ui_stock(req: HttpRequest) -> HttpResponse:
    return _stock_html(req, verified_uc=_verify_ui_admin(req))


def _ui_custody(req: HttpRequest) -> HttpResponse:
    return _custody_html(req, verified_uc=_verify_ui_admin(req))


def _ui_receipt(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    return _run_inline_mutation(
        lambda: ops.record_receipt(
            child_request(req, body=_receipt_payload(parse_request_data(req))), verified_uc=verified
        ),
        lambda _result: _stock_html(req, verified_uc=verified),
        "Receipt recorded",
    )


def _ui_adjustment(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    return _run_inline_mutation(
        lambda: ops.record_adjustment(
            child_request(req, body=_adjustment_payload(parse_request_data(req))), verified_uc=verified
        ),
        lambda _result: _stock_html(req, verified_uc=verified),
        "Inventory adjustment recorded",
    )


def _ui_council_on_order(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    return _run_inline_mutation(
        lambda: ops.update_council_on_order(
            child_request(req, body=_council_on_order_payload(parse_request_data(req))), verified_uc=verified
        ),
        lambda _result: _stock_html(req, verified_uc=verified),
        "Council on order updated",
    )


def _ui_custody_issue(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    return _run_inline_mutation(
        lambda: ops.issue_custody(
            child_request(req, body=_custody_issue_payload(parse_request_data(req))), verified_uc=verified
        ),
        lambda _result: _custody_html(req, verified_uc=verified),
        "Scout custody issued",
    )


def _ui_custody_return(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    return _run_inline_mutation(
        lambda: ops.return_custody(child_request(req, body=_custody_return_request_body(req)), verified_uc=verified),
        lambda _result: _custody_html(req, verified_uc=verified),
        "Scout custody returned",
    )


def _ui_movements(req: HttpRequest) -> HttpResponse:
    verified = _verify_ui_admin(req)
    if req.query_params.get("partial") == "table" or req.query_params.get("append") == "1":
        return _movements_table_html(req, verified_uc=verified)
    return _movements_tab_html(req, verified_uc=verified)


def _ui_fulfillment(req: HttpRequest) -> HttpResponse:
    return _fulfillment_html(req, verified_uc=_verify_ui_admin(req))


def _ui_fulfill_order(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    return _run_inline_mutation(
        lambda: ops.fulfill_unit_order(
            child_request(req, body=_fulfill_payload(parse_request_data(req))), verified_uc=verified
        ),
        lambda result: _fulfillment_html(
            req, verified_uc=verified, override_order=result.get("order"), full_panel=True
        ),
        "Order line fulfilled",
    )


def _ui_reverse_fulfillment(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    return _run_inline_mutation(
        lambda: ops.reverse_unit_order_fulfillment(
            child_request(req, body=_reverse_payload(parse_request_data(req))), verified_uc=verified
        ),
        lambda result: _fulfillment_html(
            req, verified_uc=verified, override_order=result.get("order"), full_panel=True
        ),
        "Fulfillment reversed",
    )


_UI_ROUTE_TABLE = (
    ("GET", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/stock", _ui_stock),
    ("GET", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/custody", _ui_custody),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/receipts", _ui_receipt),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/adjustments", _ui_adjustment),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/council-on-order", _ui_council_on_order),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/custody/issue", _ui_custody_issue),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/custody/return", _ui_custody_return),
    ("GET", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/movements", _ui_movements),
    ("GET", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/fulfillment", _ui_fulfillment),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfill", _ui_fulfill_order),
    (
        "POST",
        "/api/ui/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfillments/{fulfillmentId}/reverse",
        _ui_reverse_fulfillment,
    ),
)


def register_ui_routes(router: Router) -> None:
    for method, pattern, handler in _UI_ROUTE_TABLE:
        router.route(method, pattern, auth="cognito", require_mfa=False, cache_control=_NO_STORE)(handler)
