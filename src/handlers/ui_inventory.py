# cspell:ignore reswap retarget
from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

if TYPE_CHECKING:  # pragma: no cover
    from src.utils import ids
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.ui_helpers import (
        format_iso_date,
        parse_json_response,
        parse_request_data,
        render_ui,
        toast_oob_html,
    )
else:  # pragma: no cover
    try:
        from utils import ids
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.ui_helpers import (
            format_iso_date,
            parse_json_response,
            parse_request_data,
            render_ui,
            toast_oob_html,
        )
    except ModuleNotFoundError:
        from ..utils import ids
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.ui_helpers import (
            format_iso_date,
            parse_json_response,
            parse_request_data,
            render_ui,
            toast_oob_html,
        )

_NO_STORE = "no-store"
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
}


def _child_request(
    req: HttpRequest,
    *,
    body: Mapping[str, Any] | None = None,
    query: Mapping[str, str] | None = None,
    path_params: Mapping[str, str] | None = None,
) -> HttpRequest:
    return replace(
        req,
        json_body=dict(body) if body is not None else None,
        body_raw="",
        query_params=dict(query) if query is not None else {},
        path_params=dict(path_params) if path_params is not None else req.path_params,
    )


def _with_toast(response: HttpResponse, message: str) -> HttpResponse:
    response.body += toast_oob_html(message)
    return response


def _format_short_date(raw: Any) -> str:
    return format_iso_date(raw, style="short") if isinstance(raw, str) else ""


def _parse_str_int(raw: str, label: str) -> int:
    stripped = raw.strip()
    if stripped:
        try:
            return int(stripped)
        except ValueError:
            pass
    raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")


def _parse_int_field(raw: Any, label: str) -> int:
    if isinstance(raw, bool):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        return _parse_str_int(raw, label)
    raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")


def _parse_optional_int_field(raw: Any, label: str) -> int | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    return _parse_int_field(raw, label)


def _copy_optional_text(payload: dict[str, Any], data: Mapping[str, Any], key: str) -> None:
    raw = data.get(key)
    if isinstance(raw, str) and raw.strip():
        payload[key] = raw.strip()


def _is_version_mismatch(exc: AppError) -> bool:
    return exc.error_code == ErrorCode.CONFLICT and exc.details.get("subcode") == "VERSION_MISMATCH"


def _new_idempotency_key() -> str:
    return str(uuid.uuid4())


def _custody_sk_from_raw(raw_profile_id: Any, raw_product_id: Any) -> str | None:
    if not isinstance(raw_profile_id, str) or not isinstance(raw_product_id, str):
        return None
    profile_id = ids.ensure_profile_id(raw_profile_id.strip())
    product_id = raw_product_id.strip()
    if not profile_id or not product_id:
        return None
    return f"CUSTODY#{profile_id}#{product_id}"


def _resolve_custody_version(unit_campaign_pk: str, raw_profile_id: Any, raw_product_id: Any) -> int:
    from . import rest_inventory as ops

    sk = _custody_sk_from_raw(raw_profile_id, raw_product_id)
    if sk is None:
        return 0
    item = tables.unit_campaign_ledger.get_item(
        Key={"pk": unit_campaign_pk, "sk": sk},
        ConsistentRead=True,
    ).get("Item")
    return ops._as_int(item.get("version")) if isinstance(item, Mapping) else 0


def _product_name_map_for_uc(caller_account_id: str, raw_unit_campaign_id: str) -> dict[str, str]:
    from . import rest_inventory as ops

    _, unit_campaign = ops._require_unit_campaign_admin(caller_account_id, raw_unit_campaign_id)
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


def _fulfillment_product_names(order: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    by_line: dict[str, str] = {}
    by_product: dict[str, str] = {}
    for line in order.get("lineItems") or []:
        product_id = str(line.get("productId") or "")
        product_name = str(line.get("productName") or product_id)
        by_line[str(line["lineItemId"])] = product_name
        by_product[product_id] = product_name
    return by_line, by_product


def _decorate_single_fulfillment(
    entry: Mapping[str, Any],
    by_line: Mapping[str, str],
    by_product: Mapping[str, str],
) -> dict[str, Any]:
    item = dict(entry)
    line_id = str(item.get("lineItemId") or "")
    product_id = str(item.get("productId") or "")
    item["productName"] = by_line.get(line_id) or by_product.get(product_id) or product_id
    return item


def _decorate_fulfillments(order: Mapping[str, Any]) -> list[dict[str, Any]]:
    by_line, by_product = _fulfillment_product_names(order)
    return [_decorate_single_fulfillment(entry, by_line, by_product) for entry in order.get("fulfillments") or []]


def _decorate_orders(orders: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            **dict(order),
            "fulfillments": _decorate_fulfillments(order),
            "reversedFulfillmentIds": _reversed_fulfillment_ids(order),
        }
        for order in orders
    ]


def _receipt_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "productId": data.get("productId"),
        "quantity": _parse_int_field(data.get("quantity"), "quantity"),
        "expectedVersion": _parse_int_field(data.get("expectedVersion", 0), "expectedVersion"),
    }
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _adjustment_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "productId": data.get("productId"),
        "quantityDelta": _parse_int_field(data.get("quantityDelta"), "quantityDelta"),
        "reason": data.get("reason"),
        "expectedVersion": _parse_int_field(data.get("expectedVersion", 0), "expectedVersion"),
    }
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _council_on_order_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "productId": data.get("productId"),
        "councilOnOrderQty": _parse_int_field(data.get("councilOnOrderQty"), "councilOnOrderQty"),
        "expectedVersion": _parse_int_field(data.get("expectedVersion", 0), "expectedVersion"),
    }
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _custody_issue_payload(data: Mapping[str, Any], unit_campaign_pk: str) -> dict[str, Any]:
    explicit_custody_version = _parse_optional_int_field(data.get("expectedCustodyVersion"), "expectedCustodyVersion")
    custody_version = (
        explicit_custody_version
        if explicit_custody_version is not None
        else _resolve_custody_version(unit_campaign_pk, data.get("profileId"), data.get("productId"))
    )
    payload: dict[str, Any] = {
        "profileId": data.get("profileId"),
        "productId": data.get("productId"),
        "quantity": _parse_int_field(data.get("quantity"), "quantity"),
        "expectedBalanceVersion": _parse_int_field(data.get("expectedBalanceVersion", 0), "expectedBalanceVersion"),
        "expectedCustodyVersion": custody_version,
    }
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _custody_return_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "profileId": data.get("profileId"),
        "productId": data.get("productId"),
        "quantity": _parse_int_field(data.get("quantity"), "quantity"),
        "expectedBalanceVersion": _parse_int_field(data.get("expectedBalanceVersion", 0), "expectedBalanceVersion"),
        "expectedCustodyVersion": _parse_int_field(data.get("expectedCustodyVersion", 0), "expectedCustodyVersion"),
    }
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _fulfill_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "lineItemId": data.get("lineItemId"),
        "source": data.get("source"),
        "quantity": _parse_int_field(data.get("quantity"), "quantity"),
        "expectedFulfillmentVersion": _parse_int_field(
            data.get("expectedFulfillmentVersion"), "expectedFulfillmentVersion"
        ),
    }
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _reverse_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "expectedFulfillmentVersion": _parse_int_field(
            data.get("expectedFulfillmentVersion"), "expectedFulfillmentVersion"
        ),
    }
    _copy_optional_text(payload, data, "reason")
    _copy_optional_text(payload, data, "idempotencyKey")
    return payload


def _panel_html(
    req: HttpRequest,
    *,
    warning_banner: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    from . import rest_inventory as ops

    inventory = parse_json_response(ops.get_unit_campaign_inventory(_child_request(req)))
    movements_data = parse_json_response(
        ops.list_movements(_child_request(req, query={"limit": str(_DEFAULT_MOVEMENTS_LIMIT)}))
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


def _movements_html(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    assert req.caller_account_id is not None
    query: dict[str, str] = {"limit": req.query_params.get("limit", str(_DEFAULT_MOVEMENTS_LIMIT))}
    if req.query_params.get("nextToken"):
        query["nextToken"] = req.query_params["nextToken"]
    movements_data = parse_json_response(ops.list_movements(_child_request(req, query=query)))
    product_names = _product_name_map_for_uc(req.caller_account_id, req.path_params["unitCampaignId"])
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
    warning_banner: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    from . import rest_inventory as ops

    orders_data = parse_json_response(ops.list_unit_orders(_child_request(req, query=req.query_params)))
    unit_campaign_id = str(ids.ensure_unit_campaign_id(req.path_params["unitCampaignId"]))
    return render_ui(
        "inventory/fulfillment.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit_campaign_id=unit_campaign_id,
        uc_encoded=quote(unit_campaign_id, safe=""),
        orders=_decorate_orders(orders_data["orders"]),
        next_token=orders_data["nextToken"],
        append_mode=req.query_params.get("append") == "1",
        movement_labels=_MOVEMENT_LABELS,
        warning_banner=warning_banner,
        format_date=_format_short_date,
        new_idempotency_key=_new_idempotency_key,
    )


def _run_panel_mutation(req: HttpRequest, action: Any, toast_message: str) -> HttpResponse:
    try:
        action()
    except AppError as exc:
        if _is_version_mismatch(exc):
            return _panel_html(
                req,
                warning_banner=_STALE_INVENTORY_WARNING,
                status_code=409,
                extra_headers=_VERSION_MISMATCH_HEADERS,
            )
        raise
    return _with_toast(_panel_html(req), toast_message)


def _run_fulfillment_mutation(req: HttpRequest, action: Any, toast_message: str) -> HttpResponse:
    try:
        action()
    except AppError as exc:
        if _is_version_mismatch(exc):
            return _fulfillment_html(
                req,
                warning_banner=_STALE_FULFILLMENT_WARNING,
                status_code=409,
                extra_headers=_VERSION_MISMATCH_HEADERS,
            )
        raise
    return _with_toast(_fulfillment_html(req), toast_message)


def _ui_panel(req: HttpRequest) -> HttpResponse:
    return _panel_html(req)


def _ui_receipt(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    data = parse_request_data(req)
    return _run_panel_mutation(
        req,
        lambda: ops.record_receipt(_child_request(req, body=_receipt_payload(data))),
        "Receipt recorded",
    )


def _ui_adjustment(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    data = parse_request_data(req)
    return _run_panel_mutation(
        req,
        lambda: ops.record_adjustment(_child_request(req, body=_adjustment_payload(data))),
        "Inventory adjustment recorded",
    )


def _ui_council_on_order(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    data = parse_request_data(req)
    return _run_panel_mutation(
        req,
        lambda: ops.update_council_on_order(_child_request(req, body=_council_on_order_payload(data))),
        "Council on order updated",
    )


def _ui_custody_issue(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    data = parse_request_data(req)
    unit_campaign_pk = str(ids.ensure_unit_campaign_id(req.path_params["unitCampaignId"]))
    return _run_panel_mutation(
        req,
        lambda: ops.issue_custody(_child_request(req, body=_custody_issue_payload(data, unit_campaign_pk))),
        "Scout custody issued",
    )


def _ui_custody_return(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    data = parse_request_data(req)
    return _run_panel_mutation(
        req,
        lambda: ops.return_custody(_child_request(req, body=_custody_return_payload(data))),
        "Scout custody returned",
    )


def _ui_movements(req: HttpRequest) -> HttpResponse:
    return _movements_html(req)


def _ui_fulfillment(req: HttpRequest) -> HttpResponse:
    return _fulfillment_html(req)


def _ui_fulfill_order(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    data = parse_request_data(req)
    return _run_fulfillment_mutation(
        req,
        lambda: ops.fulfill_unit_order(_child_request(req, body=_fulfill_payload(data))),
        "Order line fulfilled",
    )


def _ui_reverse_fulfillment(req: HttpRequest) -> HttpResponse:
    from . import rest_inventory as ops

    data = parse_request_data(req)
    return _run_fulfillment_mutation(
        req,
        lambda: ops.reverse_unit_order_fulfillment(_child_request(req, body=_reverse_payload(data))),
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
