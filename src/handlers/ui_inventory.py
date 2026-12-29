# cspell:ignore reswap retarget
from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

if TYPE_CHECKING:  # pragma: no cover
    from src.utils import ids, unit_auth
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.ui_helpers import (
        child_request,
        format_iso_date,
        parse_int_field,
        parse_json_response,
        parse_request_data,
        render_ui,
        with_toast,
    )
else:  # pragma: no cover
    try:
        from utils import ids, unit_auth
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.ui_helpers import (
            child_request,
            format_iso_date,
            parse_int_field,
            parse_json_response,
            parse_request_data,
            render_ui,
            with_toast,
        )
    except ModuleNotFoundError:
        from ..utils import ids, unit_auth
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.ui_helpers import (
            child_request,
            format_iso_date,
            parse_int_field,
            parse_json_response,
            parse_request_data,
            render_ui,
            with_toast,
        )

_NO_STORE = "no-store"
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DEFAULT_MOVEMENTS_LIMIT = 25
_VERSION_MISMATCH_HEADERS: dict[str, str] = {"HX-Retarget": "#kw-uc-tab-panel", "HX-Reswap": "innerHTML"}
_STALE_INVENTORY_WARNING = "Inventory was updated elsewhere. The view has been refreshed — please try again."
_STALE_FULFILLMENT_WARNING = "Order fulfillment was updated elsewhere. The view has been refreshed — please try again."
_MOVEMENT_LABELS: dict[str, str] = {
    "RECEIPT": "Receipt",
    "ADJUSTMENT": "Adjustment",
    "COUNCIL_ON_ORDER_UPDATED": "Council On Order",
    "CUSTODY_ISSUE": "Custody Issued",
    "CUSTODY_RETURN": "Custody Returned",
    "SCOUT_CUSTODY_ORDER_FULFILLMENT": "Scout Custody Sale",
    "ORDER_FULFILLMENT_KERNEL_STOCK": "Order Fulfilled (Kernel Stock)",
    "ORDER_FULFILLMENT_SCOUT_CUSTODY": "Order Fulfilled (Scout Custody)",
    "ORDER_FULFILLMENT_EXTERNAL_COUNCIL": "Order Fulfilled (External Council)",
    "ORDER_FULFILLMENT_REVERSAL": "Fulfillment Reversed",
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


def _is_version_mismatch(exc: AppError) -> bool:
    return exc.error_code == ErrorCode.CONFLICT and exc.details.get("subcode") == "VERSION_MISMATCH"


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


def _decorate_single_fulfillment(
    entry: Mapping[str, Any],
    by_line: Mapping[str, str],
    by_product: Mapping[str, str],
    catalog_names: Mapping[str, str],
) -> dict[str, Any]:
    item = dict(entry)
    line_id = str(item.get("lineItemId") or "")
    product_id = str(item.get("productId") or "")
    item["productName"] = (
        by_line.get(line_id) or by_product.get(product_id) or _lookup_catalog_name(product_id, catalog_names)
    )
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
    return [_decorate_order(order, product_names) for order in orders]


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
        "councilOnOrderQty": parse_int_field(data, "councilOnOrderQty", "councilOnOrderQty"),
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


def _custody_return_payload(data: Mapping[str, Any]) -> dict[str, Any]:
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


def _panel_html(
    req: HttpRequest,
    *,
    verified_uc: VerifiedUc,
    warning_banner: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    from . import rest_inventory as ops

    inventory = parse_json_response(ops.get_unit_campaign_inventory(child_request(req), verified_uc=verified_uc))
    movements_data = parse_json_response(
        ops.list_movements(
            child_request(req, query_params={"limit": str(_DEFAULT_MOVEMENTS_LIMIT)}),
            verified_uc=verified_uc,
        )
    )
    products = inventory["products"]
    members = inventory["members"]
    unit_campaign = inventory["unitCampaign"]
    return render_ui(
        "inventory/panel.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit=inventory["unit"],
        unit_campaign=unit_campaign,
        uc_encoded=quote(str(unit_campaign["unitCampaignId"]), safe=""),
        council_need_basis=str(inventory["councilNeedBasis"]),
        products=products,
        product_names={str(p["productId"]): str(p["productName"]) for p in products},
        product_versions={str(p["productId"]): int(p["version"]) for p in products},
        custody_balances=inventory["custodyBalances"],
        members=members,
        active_members=[member for member in members if member.get("status") == "ACTIVE"],
        movements=movements_data["movements"],
        next_token=movements_data["nextToken"],
        append_mode=False,
        movement_labels=_MOVEMENT_LABELS,
        warning_banner=warning_banner,
        format_date=_format_short_date,
        new_idempotency_key=_new_idempotency_key,
    )


def _movements_html(req: HttpRequest, *, verified_uc: VerifiedUc) -> HttpResponse:
    from . import rest_inventory as ops

    _, unit_campaign = verified_uc
    query: dict[str, str] = {"limit": req.query_params.get("limit", str(_DEFAULT_MOVEMENTS_LIMIT))}
    if req.query_params.get("nextToken"):
        query["nextToken"] = req.query_params["nextToken"]
    movements_data = parse_json_response(
        ops.list_movements(child_request(req, query_params=query), verified_uc=verified_uc)
    )
    product_names = _product_name_map_from_uc(unit_campaign)
    return render_ui(
        "inventory/_movements.html",
        cache_control=_NO_STORE,
        uc_encoded=quote(str(ids.ensure_unit_campaign_id(req.path_params["unitCampaignId"])), safe=""),
        movements=movements_data["movements"],
        next_token=movements_data["nextToken"],
        append_mode=req.query_params.get("append") == "1",
        product_names=product_names,
        movement_labels=_MOVEMENT_LABELS,
        format_date=_format_short_date,
    )


def _fulfillment_html(
    req: HttpRequest,
    *,
    verified_uc: VerifiedUc,
    override_order: Mapping[str, Any] | None = None,
    warning_banner: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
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
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit_campaign_id=unit_campaign_id,
        uc_encoded=quote(unit_campaign_id, safe=""),
        orders=_decorate_orders(merged_orders, product_names=product_names),
        next_token=next_token,
        append_mode=append_mode,
        movement_labels=_MOVEMENT_LABELS,
        warning_banner=warning_banner,
        format_date=_format_short_date,
        new_idempotency_key=_new_idempotency_key,
    )


def _run_panel_mutation(
    req: HttpRequest,
    verified_uc: VerifiedUc,
    action: Any,
    toast_message: str,
) -> HttpResponse:
    try:
        action()
    except AppError as exc:
        if _is_version_mismatch(exc):
            return _panel_html(
                req,
                verified_uc=verified_uc,
                warning_banner=_STALE_INVENTORY_WARNING,
                status_code=409,
                extra_headers=_VERSION_MISMATCH_HEADERS,
            )
        raise
    return with_toast(_panel_html(req, verified_uc=verified_uc), toast_message)


def _run_fulfillment_mutation(
    req: HttpRequest,
    verified_uc: VerifiedUc,
    action: Any,
    toast_message: str,
) -> HttpResponse:
    from . import inventory_fulfillment_ops as fulfill_ops

    _, unit_campaign = verified_uc
    try:
        mutated = parse_json_response(action())
    except AppError as exc:
        if _is_version_mismatch(exc):
            fresh_order = fulfill_ops.load_redacted_unit_order(
                str(unit_campaign["unitCampaignId"]), req.path_params["orderId"]
            )
            return _fulfillment_html(
                req,
                verified_uc=verified_uc,
                override_order=fresh_order,
                warning_banner=_STALE_FULFILLMENT_WARNING,
                status_code=409,
                extra_headers=_VERSION_MISMATCH_HEADERS,
                full_panel=True,
            )
        raise
    return with_toast(
        _fulfillment_html(req, verified_uc=verified_uc, override_order=mutated.get("order"), full_panel=True),
        toast_message,
    )


def _ui_panel(req: HttpRequest) -> HttpResponse:
    verified = _verify_ui_admin(req)
    return _panel_html(req, verified_uc=verified)


def _ui_receipt(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    data = parse_request_data(req)
    return _run_panel_mutation(
        req,
        verified,
        lambda: ops.record_receipt(child_request(req, body=_receipt_payload(data)), verified_uc=verified),
        "Receipt recorded",
    )


def _ui_adjustment(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    data = parse_request_data(req)
    return _run_panel_mutation(
        req,
        verified,
        lambda: ops.record_adjustment(child_request(req, body=_adjustment_payload(data)), verified_uc=verified),
        "Inventory adjustment recorded",
    )


def _ui_council_on_order(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    data = parse_request_data(req)
    return _run_panel_mutation(
        req,
        verified,
        lambda: ops.update_council_on_order(
            child_request(req, body=_council_on_order_payload(data)), verified_uc=verified
        ),
        "Council on order updated",
    )


def _ui_custody_issue(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    data = parse_request_data(req)
    return _run_panel_mutation(
        req,
        verified,
        lambda: ops.issue_custody(child_request(req, body=_custody_issue_payload(data)), verified_uc=verified),
        "Scout custody issued",
    )


def _ui_custody_return(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    data = parse_request_data(req)
    return _run_panel_mutation(
        req,
        verified,
        lambda: ops.return_custody(child_request(req, body=_custody_return_payload(data)), verified_uc=verified),
        "Scout custody returned",
    )


def _ui_movements(req: HttpRequest) -> HttpResponse:
    verified = _verify_ui_admin(req)
    return _movements_html(req, verified_uc=verified)


def _ui_fulfillment(req: HttpRequest) -> HttpResponse:
    verified = _verify_ui_admin(req)
    return _fulfillment_html(req, verified_uc=verified)


def _ui_fulfill_order(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    data = parse_request_data(req)
    return _run_fulfillment_mutation(
        req,
        verified,
        lambda: ops.fulfill_unit_order(child_request(req, body=_fulfill_payload(data)), verified_uc=verified),
        "Order line fulfilled",
    )


def _ui_reverse_fulfillment(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    verified = _verify_ui_admin(req)
    data = parse_request_data(req)
    return _run_fulfillment_mutation(
        req,
        verified,
        lambda: ops.reverse_unit_order_fulfillment(
            child_request(req, body=_reverse_payload(data)), verified_uc=verified
        ),
        "Fulfillment reversed",
    )


_UI_ROUTE_TABLE = (
    ("GET", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/panel", _ui_panel),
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
