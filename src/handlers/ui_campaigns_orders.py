from __future__ import annotations

import os
import re
import uuid
from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlparse

from boto3.dynamodb.conditions import Key

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.money import parse_stored_cents
    from src.domain.units import UNIT_TYPES
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.ids import ensure_account_id, ensure_catalog_id, ensure_profile_id, strip_prefix
    from src.utils.jinja import url_id
    from src.utils.order_keys import build_order_id
    from src.utils.pagination import query_all_items
    from src.utils.payment_methods import generate_presigned_get_url
    from src.utils.ui_helpers import (
        US_STATES,
        format_iso_date,
        format_phone,
        hx_navigate_response,
        parse_checkbox,
        parse_form_values,
        parse_json_response,
        reference_now,
        render_ui,
        toast_oob_html,
    )
    from src.utils.unit_auth import can_view_campaign_calendar as _can_view_campaign_calendar
    from src.utils.unit_auth import resolve_active_unit_origin
    from src.utils.unit_auth import resolve_campaign_uc_pk as _resolve_campaign_uc_pk
else:  # pragma: no cover
    try:
        from domain.money import parse_stored_cents
        from domain.units import UNIT_TYPES
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.ids import ensure_account_id, ensure_catalog_id, ensure_profile_id, strip_prefix
        from utils.jinja import url_id
        from utils.order_keys import build_order_id
        from utils.pagination import query_all_items
        from utils.payment_methods import generate_presigned_get_url
        from utils.ui_helpers import (
            US_STATES,
            format_iso_date,
            format_phone,
            hx_navigate_response,
            parse_checkbox,
            parse_form_values,
            parse_json_response,
            reference_now,
            render_ui,
            toast_oob_html,
        )
        from utils.unit_auth import can_view_campaign_calendar as _can_view_campaign_calendar
        from utils.unit_auth import resolve_active_unit_origin
        from utils.unit_auth import resolve_campaign_uc_pk as _resolve_campaign_uc_pk
    except ModuleNotFoundError:
        from ..domain.money import parse_stored_cents
        from ..domain.units import UNIT_TYPES
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.ids import ensure_account_id, ensure_catalog_id, ensure_profile_id, strip_prefix
        from ..utils.jinja import url_id
        from ..utils.order_keys import build_order_id
        from ..utils.pagination import query_all_items
        from ..utils.payment_methods import generate_presigned_get_url
        from ..utils.ui_helpers import (
            US_STATES,
            format_iso_date,
            format_phone,
            hx_navigate_response,
            parse_checkbox,
            parse_form_values,
            parse_json_response,
            reference_now,
            render_ui,
            toast_oob_html,
        )
        from ..utils.unit_auth import can_view_campaign_calendar as _can_view_campaign_calendar
        from ..utils.unit_auth import resolve_active_unit_origin
        from ..utils.unit_auth import resolve_campaign_uc_pk as _resolve_campaign_uc_pk

NO_STORE = "no-store"
PUBLIC_ORDER_CAP = 500
_LOOPBACK_HOST_RE = re.compile(r"^(?:localhost|127\.0\.0\.1|\[::1\])(?::(\d{1,5}))?$", re.IGNORECASE)
_ADDRESS_FIELDS = ("street", "city", "state", "zipCode")
_ADDRESS_FIELDS_SET = frozenset(_ADDRESS_FIELDS)
_UNIT_TYPES: tuple[dict[str, str], ...] = (
    {"value": "", "label": "None"},
    *({"value": t, "label": t} for t in UNIT_TYPES),
)


def _encode(raw: str) -> str:
    return quote(raw, safe="")


def _today_iso_date() -> str:
    return reference_now().strftime("%Y-%m-%d")


def _status_presentation(status: str | None) -> tuple[str, str]:
    if status == "CONFIRMED":
        return "success", "Payment confirmed"
    return "warning-filled", "New"


def _share_origin(req: HttpRequest) -> str:
    site_url = os.environ.get("SITE_URL", "").strip().rstrip("/")
    if site_url:
        parsed = urlparse(site_url)
        if parsed.scheme in {"http", "https"} and parsed.hostname:
            return f"{parsed.scheme}://{parsed.netloc}"
        return ""
    host = (req.headers.get("x-forwarded-host") or req.headers.get("host") or "").strip()
    match = _LOOPBACK_HOST_RE.fullmatch(host)
    if not match:
        return ""
    port_text = match.group(1)
    if port_text is not None and not (1 <= int(port_text) <= 65535):
        return ""
    proto = req.headers.get("x-forwarded-proto", "http").strip().lower()
    if proto not in {"http", "https"}:
        proto = "http"
    return f"{proto}://{host}"


def _build_share_url(req: HttpRequest, campaign_id: str, share_token: str | None) -> str | None:
    if not share_token:
        return None
    origin = _share_origin(req)
    if not origin:
        return None
    bare_id = strip_prefix(campaign_id)
    return f"{origin}/o/{_encode(bare_id)}/{share_token}"


def _extract_method_name(entry: Any) -> str | None:
    raw = entry.get("name") if isinstance(entry, Mapping) else None
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _raw_payment_methods(owner_account_id: str) -> list[Any]:
    item = tables.accounts.get_item(
        Key={"accountId": ensure_account_id(owner_account_id)},
        ConsistentRead=True,
    ).get("Item")
    prefs = item.get("preferences") if isinstance(item, Mapping) else None
    raw = prefs.get("paymentMethods") if isinstance(prefs, Mapping) else None
    return raw if isinstance(raw, list) else []


def _available_payment_methods(owner_account_id: str) -> list[str]:
    names = ["Cash", "Check"]
    seen = {"cash", "check"}
    for entry in _raw_payment_methods(owner_account_id):
        name = _extract_method_name(entry)
        if name and name.lower() not in seen:
            names.append(name)
            seen.add(name.lower())
    return names


def _list_accessible_profiles(caller_id: str) -> list[dict[str, Any]]:
    owned = query_all_items(
        tables.profiles,
        {
            "KeyConditionExpression": "ownerAccountId = :owner",
            "ExpressionAttributeValues": {":owner": caller_id},
        },
    )
    profiles = [{**row, "isOwner": True} for row in owned]
    shares = query_all_items(
        tables.shares,
        {
            "IndexName": "targetAccountId-index",
            "KeyConditionExpression": "targetAccountId = :target",
            "ExpressionAttributeValues": {":target": caller_id},
        },
    )
    for share in shares:
        shared_row = _writable_shared_profile(share)
        if shared_row is not None:
            profiles.append(shared_row)
    return profiles


def _share_profile_key(share: Mapping[str, Any]) -> dict[str, Any] | None:
    if "WRITE" not in (share.get("permissions") or []):
        return None
    owner = share.get("ownerAccountId")
    pid = share.get("profileId")
    return {"ownerAccountId": owner, "profileId": pid} if (owner and pid) else None


def _writable_shared_profile(share: Mapping[str, Any]) -> dict[str, Any] | None:
    key = _share_profile_key(share)
    if key is None:
        return None
    row = tables.profiles.get_item(Key=key, ConsistentRead=True).get("Item")
    return {**row, "isOwner": False} if isinstance(row, Mapping) else None


def _is_new_active_catalog(item: Mapping[str, Any], seen: set[str]) -> bool:
    cid = str(item.get("catalogId") or "")
    return bool(cid) and cid not in seen and item.get("isDeleted") is not True


def _list_all_catalogs(req: HttpRequest) -> list[dict[str, Any]]:
    from . import rest_catalogs

    managed = rest_catalogs.fetch_managed_catalogs_fresh()
    mine = parse_json_response(rest_catalogs.list_my_catalogs(req)) or []
    seen: set[str] = set()
    combined: list[dict[str, Any]] = []
    for item in [*mine, *managed]:
        if _is_new_active_catalog(item, seen):
            seen.add(str(item["catalogId"]))
            combined.append(item)
    return combined


def _load_profile_row(db_profile_id: str) -> dict[str, Any]:
    from . import rest_campaigns_orders

    owner_key = rest_campaigns_orders._profile_owner_key(db_profile_id)
    row = tables.profiles.get_item(
        Key={"ownerAccountId": owner_key, "profileId": db_profile_id},
        ConsistentRead=True,
    ).get("Item")
    if not isinstance(row, Mapping):
        raise AppError(ErrorCode.NOT_FOUND, "Profile not found")
    return dict(row)


def _format_date_range(start_date: str | None, end_date: str | None) -> str | None:
    start = format_iso_date(start_date, style="long")
    end = format_iso_date(end_date, style="long")
    if start and end:
        return f"{start} - {end}"
    return start or end or None


def _active_campaign_tab(path_or_query: str) -> str:
    candidate = path_or_query.strip().lower()
    if candidate in {"orders", "summary", "reports", "settings"}:
        return candidate
    return "orders"


def _order_lines(order: Mapping[str, Any]) -> list[Any]:
    raw = order.get("lineItems")
    return raw if isinstance(raw, list) else []


def _order_item_count(lines: list[Any]) -> int:
    return sum(int(line.get("quantity") or 0) for line in lines if isinstance(line, Mapping))


_PAYMENT_CHIP_VARIANTS: dict[str, str] = {
    "CASH": "success",
    "CHECK": "primary",
}


def _decorate_order(order: Mapping[str, Any]) -> dict[str, Any]:
    lines = _order_lines(order)
    status = str(order["status"]) if order.get("status") else None
    status_variant, status_label = _status_presentation(status)
    payment_method = str(order.get("paymentMethod") or "")
    return {
        **order,
        "dateDisplay": format_iso_date(order.get("orderDate")),
        "phoneDisplay": format_phone(order.get("customerPhone")),
        "itemCount": _order_item_count(lines),
        "paymentLabel": payment_method.replace("_", " "),
        "paymentVariant": _PAYMENT_CHIP_VARIANTS.get(payment_method.upper()),
        "status": status,
        "statusVariant": status_variant,
        "statusLabel": status_label,
        "canConfirm": status == "NEW",
        "totalAmountCents": parse_stored_cents(order.get("totalAmountCents")),
    }


def _load_all_orders(
    req: HttpRequest,
    campaign_id: str,
    *,
    verified_campaign: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    from . import rest_campaigns_orders

    orders_req = replace(req, path_params={"campaignId": campaign_id}, query_params={"limit": "100"})
    items: list[dict[str, Any]] = []
    while True:
        response = (
            rest_campaigns_orders._list_campaign_orders_impl(orders_req, verified_campaign)
            if verified_campaign is not None
            else rest_campaigns_orders.list_campaign_orders(orders_req)
        )
        payload = parse_json_response(response)
        items.extend(payload.get("orders") or [])
        token = payload.get("nextToken")
        if not token:
            break
        orders_req = replace(orders_req, query_params={"limit": "100", "nextToken": token})
    return items


def _build_orders_context(req: HttpRequest, campaign_id: str) -> dict[str, Any]:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign, role = rest_campaigns_orders._load_campaign_with_role(caller_id, campaign_id)
    profile_id = str(campaign["profileId"])
    raw_orders = _load_all_orders(req, str(campaign["campaignId"]), verified_campaign=campaign)
    orders = [_decorate_order(o) for o in raw_orders]
    return {
        "campaign_id": str(campaign["campaignId"]),
        "profile_id": profile_id,
        "has_write_permission": role in ("OWNER", "WRITE"),
        "orders": orders,
        "total_orders": len(orders),
        "total_revenue_cents": sum(int(o["totalAmountCents"]) for o in orders),
        "unique_customers": len({str(o.get("customerName") or "") for o in orders}),
        "total_items_sold": sum(int(o["itemCount"]) for o in orders),
    }


def _payment_totals(orders: list[dict[str, Any]], active_keys: set[str]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for order in orders:
        method = str(order.get("paymentMethod") or "Other")
        entry = grouped.setdefault(
            method,
            {"name": method, "amount_cents": 0, "order_count": 0, "is_active": method.lower() in active_keys},
        )
        entry["amount_cents"] += parse_stored_cents(order.get("totalAmountCents"))
        entry["order_count"] += 1
    return sorted(grouped.values(), key=lambda e: str(e["name"]).lower())


def _accumulate_product(grouped: dict[str, dict[str, Any]], line: Any) -> None:
    if not isinstance(line, Mapping):
        return
    name = str(line.get("productName") or "")
    entry = grouped.setdefault(name, {"name": name, "quantity": 0, "revenue_cents": 0})
    entry["quantity"] += int(line.get("quantity") or 0)
    entry["revenue_cents"] += parse_stored_cents(line.get("subtotalCents"))


def _top_products(orders: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for order in orders:
        for line in _order_lines(order):
            _accumulate_product(grouped, line)
    return sorted(grouped.values(), key=lambda e: int(e["revenue_cents"]), reverse=True)[:limit]


def _default_line_item() -> dict[str, Any]:
    return {"lineItemId": "", "productId": "", "quantity": 1, "pricePerUnitCents": 0, "subtotalCents": 0}


def _editor_order_fields(order: Mapping[str, Any] | None, default_method: str) -> dict[str, Any]:
    if order is None:
        return {
            "is_editing": False,
            "line_items": [_default_line_item()],
            "total_cents": 0,
            "selected_payment_method": default_method,
            "order_date": _today_iso_date(),
        }
    lines = _order_lines(order)
    return {
        "is_editing": True,
        "line_items": lines if lines else [_default_line_item()],
        "total_cents": parse_stored_cents(order.get("totalAmountCents")),
        "selected_payment_method": str(order.get("paymentMethod") or default_method),
        "order_date": str(order.get("orderDate") or _today_iso_date()),
    }


def _missing_order_products(
    order: Mapping[str, Any],
    products_map: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    seen_product_ids = set(products_map.keys())
    extra: list[dict[str, Any]] = []
    for line in _order_lines(order):
        if not isinstance(line, Mapping):
            continue
        pid = str(line.get("productId") or "")
        if pid and pid not in seen_product_ids:
            seen_product_ids.add(pid)
            extra.append(
                {
                    "productId": pid,
                    "productName": str(line.get("productName") or pid),
                    "priceCents": parse_stored_cents(line.get("pricePerUnitCents")),
                }
            )
    return extra


def _editor_states(order: Mapping[str, Any]) -> tuple[str, ...]:
    address = order.get("customerAddress")
    saved_state = str(address.get("state") or "") if isinstance(address, Mapping) else ""
    return (*US_STATES, saved_state) if saved_state and saved_state not in US_STATES else US_STATES


def _augment_existing_editor_options(
    order: Mapping[str, Any],
    products: list[dict[str, Any]],
    products_map: Mapping[str, Mapping[str, Any]],
    methods: list[str],
) -> tuple[list[dict[str, Any]], list[str], tuple[str, ...]]:
    selected_method = str(order.get("paymentMethod") or "")
    if selected_method and selected_method not in methods:
        methods = [*methods, selected_method]
    extra_products = _missing_order_products(order, products_map)
    return ([*products, *extra_products] if extra_products else products), methods, _editor_states(order)


def _custody_product_id(item: Mapping[str, Any], prefix: str) -> str:
    raw = item.get("productId")
    return str(raw) if raw else str(item.get("sk", "")).removeprefix(prefix)


def _custody_balance_entry(
    item: Mapping[str, Any],
    prefix: str,
    products_map: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any] | None:
    qty = int(item.get("withScoutQty", 0))
    if qty <= 0:
        return None
    product_id = _custody_product_id(item, prefix)
    product_name = str(products_map.get(product_id, {}).get("productName") or product_id)
    return {"productId": product_id, "productName": product_name, "withScoutQty": qty}


def _load_custody_context(
    campaign: Mapping[str, Any],
    products_map: Mapping[str, Mapping[str, Any]],
) -> tuple[bool, list[dict[str, Any]]]:
    uc_id = resolve_active_unit_origin(str(campaign["campaignId"]), campaign).get("unitCampaignId")
    if not uc_id:
        return False, []
    prefix = f"CUSTODY#{campaign['profileId']}#"
    rows = query_all_items(
        tables.unit_campaign_ledger,
        {
            "KeyConditionExpression": Key("pk").eq(str(uc_id)) & Key("sk").begins_with(prefix),
            "ConsistentRead": True,
        },
    )
    balances = [entry for row in rows if (entry := _custody_balance_entry(row, prefix, products_map)) is not None]
    balances.sort(key=lambda b: (str(b["productName"]).casefold(), str(b["productId"])))
    return True, balances


def _positive_fulfilled_line_id(line: Any) -> str | None:
    if not isinstance(line, Mapping):
        return None
    lid = line.get("lineItemId")
    qty = int(line.get("fulfilledQuantity") or 0)
    if not lid or qty <= 0:
        return None
    return str(lid)


def _fulfillment_line_ids(order: Mapping[str, Any]) -> set[str]:
    raw = order.get("fulfillments")
    entries = raw if isinstance(raw, list) else []
    return {str(entry["lineItemId"]) for entry in entries if isinstance(entry, Mapping) and entry.get("lineItemId")}


def _locked_line_ids(order: Mapping[str, Any] | None) -> set[str]:
    if order is None:
        return set()
    fulfilled_ids = {lid for line in _order_lines(order) if (lid := _positive_fulfilled_line_id(line)) is not None}
    return fulfilled_ids | _fulfillment_line_ids(order)


def _presign_qr_safe(owner_key: str, name: str, stored_key: str) -> str | None:
    try:
        return generate_presigned_get_url(strip_prefix(owner_key), name, s3_key=stored_key, expiry_seconds=900) or None
    except AppError as exc:
        if exc.error_code != ErrorCode.FORBIDDEN:
            raise
        return None
    except KeyError, ValueError:
        return None


def _presigned_method_qr(owner_key: str, name: str, stored_key: Any) -> str | None:
    if not isinstance(stored_key, str) or not stored_key:
        return None
    return _presign_qr_safe(owner_key, name, stored_key)


def _payment_method_qr_urls(owner_key: str) -> dict[str, str]:
    urls: dict[str, str] = {}
    for entry in _raw_payment_methods(owner_key):
        if not isinstance(entry, Mapping):
            continue
        name = _extract_method_name(entry)
        if name is None:
            continue
        url = _presigned_method_qr(owner_key, name, entry.get("qrCodeUrl"))
        if url is not None:
            urls[name] = url
    return urls


def _load_editor_context(
    campaign: Mapping[str, Any],
    order: Mapping[str, Any] | None,
) -> dict[str, Any]:
    from . import rest_campaigns_orders

    profile_id = str(campaign["profileId"])
    owner_key = rest_campaigns_orders._profile_owner_key(profile_id)
    products_map = rest_campaigns_orders._catalog_products_map(campaign)
    products = sorted(products_map.values(), key=lambda p: int(p.get("sortOrder") or 0))
    methods = _available_payment_methods(owner_key)
    us_states: tuple[str, ...] = US_STATES
    custody_available = False
    custody_balances: list[dict[str, Any]] = []
    if order is not None:
        products, methods, us_states = _augment_existing_editor_options(order, products, products_map, methods)
    else:
        custody_available, custody_balances = _load_custody_context(campaign, products_map)
    order_fields = _editor_order_fields(order, methods[0])
    selected_payment_method = str(order_fields["selected_payment_method"])
    payment_method_qr_urls = _payment_method_qr_urls(owner_key)
    return {
        "campaign_id": str(campaign["campaignId"]),
        "profile_id": profile_id,
        "order": order,
        "products": products,
        "payment_methods": methods,
        "us_states": us_states,
        "custody_available": custody_available,
        "custody_balances": custody_balances,
        "locked_line_ids": _locked_line_ids(order),
        "payment_method_qr_urls": payment_method_qr_urls,
        "selected_qr_url": payment_method_qr_urls.get(selected_payment_method, ""),
        "idempotency_key": str(uuid.uuid4()) if order is None else "",
        **order_fields,
    }


def _form_first(form: Mapping[str, list[str]], key: str) -> str:
    values = form.get(key)
    return values[0].strip() if values else ""


def _optional_form_int(raw: str, label: str) -> int | None:
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer") from None


def _parse_optional_address(form: Mapping[str, list[str]]) -> dict[str, str] | None:
    street = _form_first(form, "street")
    city = _form_first(form, "city")
    state = _form_first(form, "state")
    zip_code = _form_first(form, "zipCode")
    if not any((street, city, state, zip_code)):
        return None
    return {"street": street, "city": city, "state": state, "zipCode": zip_code}


def _build_form_line_item(pid: str, raw_qty: str, raw_lid: str) -> dict[str, Any]:
    qty = _optional_form_int(raw_qty, "quantity") or 0
    entry: dict[str, Any] = {"productId": pid.strip(), "quantity": qty}
    if raw_lid.strip():
        entry["lineItemId"] = raw_lid.strip()
    return entry


def _parse_form_line_items(form: Mapping[str, list[str]]) -> list[dict[str, Any]]:
    product_ids = form.get("productId", [])
    quantities = form.get("quantity", [])
    line_ids = form.get("lineItemId", [])
    return [
        _build_form_line_item(
            pid,
            quantities[idx].strip() if idx < len(quantities) else "1",
            line_ids[idx] if idx < len(line_ids) else "",
        )
        for idx, pid in enumerate(product_ids)
        if pid.strip()
    ]


def _parse_campaign_create_payload(req: HttpRequest) -> dict[str, Any]:
    if isinstance(req.json_body, dict):
        return dict(req.json_body)
    form = parse_form_values(req)
    payload: dict[str, Any] = {
        "profileId": _form_first(form, "profileId"),
        "catalogId": _form_first(form, "catalogId"),
        "campaignName": _form_first(form, "campaignName"),
        "campaignYear": _optional_form_int(_form_first(form, "campaignYear"), "campaignYear"),
    }
    for key in ("startDate", "endDate", "unitType", "city", "state"):
        val = _form_first(form, key)
        if val:
            payload[key] = val
    unit_num = _optional_form_int(_form_first(form, "unitNumber"), "unitNumber")
    if unit_num is not None:
        payload["unitNumber"] = unit_num
    return payload


def _parse_campaign_patch_payload(req: HttpRequest, campaign: Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(req.json_body, dict):
        return dict(req.json_body)
    form = parse_form_values(req)
    start_date = _form_first(form, "startDate") or None
    end_date = _form_first(form, "endDate") or None
    payload: dict[str, Any] = {
        "campaignName": _form_first(form, "campaignName"),
        "catalogId": _form_first(form, "catalogId"),
        "isActive": parse_checkbox(form.get("isActive")),
        "startDate": start_date,
        "endDate": end_date,
    }
    if not campaign.get("sharedCampaignCode"):
        _attach_unit_patch_fields(form, payload)
    return payload


def _attach_unit_patch_fields(form: Mapping[str, list[str]], payload: dict[str, Any]) -> None:
    unit_type = _form_first(form, "unitType")
    if not unit_type:
        payload.update({"unitType": None, "unitNumber": None, "city": None, "state": None})
        return
    unit_number = _optional_form_int(_form_first(form, "unitNumber"), "unitNumber")
    city = _form_first(form, "city")
    state = _form_first(form, "state")
    payload.update(
        {
            "unitType": unit_type,
            "unitNumber": unit_number,
            "city": city,
            "state": state,
        }
    )


def _optional_form_text(form: Mapping[str, list[str]], key: str) -> str | None:
    return _form_first(form, key) or None


def _attach_order_address(form: Mapping[str, list[str]], payload: dict[str, Any], *, allow_clear: bool) -> None:
    address = _parse_optional_address(form)
    if address is not None:
        payload["customerAddress"] = address
    elif allow_clear and _ADDRESS_FIELDS_SET.intersection(form.keys()):
        payload["customerAddress"] = None


def _attach_create_order_fields(form: Mapping[str, list[str]], payload: dict[str, Any]) -> None:
    payload["orderDate"] = _form_first(form, "orderDate") or _today_iso_date()
    if (
        parse_checkbox(form.get("consumeScoutCustody"))
        or _form_first(form, "fulfillmentMode") == "CONSUME_SCOUT_CUSTODY"
    ):
        payload["fulfillmentMode"] = "CONSUME_SCOUT_CUSTODY"
    idempotency_key = _form_first(form, "idempotencyKey")
    if idempotency_key:
        payload["idempotencyKey"] = idempotency_key


def _attach_optional_order_fields(form: Mapping[str, list[str]], payload: dict[str, Any], include_date: bool) -> None:
    if "productId" in form:
        payload["lineItems"] = _parse_form_line_items(form)
    _attach_order_address(form, payload, allow_clear=not include_date)
    if include_date:
        _attach_create_order_fields(form, payload)


def _parse_order_payload(req: HttpRequest, *, include_date: bool) -> dict[str, Any]:
    if isinstance(req.json_body, dict):
        return dict(req.json_body)
    form = parse_form_values(req)
    if "status" in form and set(form.keys()) == {"status"}:
        return {"status": _form_first(form, "status")}
    payload: dict[str, Any] = {
        "customerName": _form_first(form, "customerName"),
        "customerPhone": _optional_form_text(form, "customerPhone"),
        "paymentMethod": _form_first(form, "paymentMethod"),
        "notes": _optional_form_text(form, "notes"),
    }
    _attach_optional_order_fields(form, payload, include_date)
    return payload


def _resolve_public_enabled(action: str, current: Mapping[str, Any]) -> bool:
    if action == "enable":
        return True
    if action == "disable":
        return False
    return current.get("enabled") is True


def _trimmed_non_empty(values: list[str]) -> list[str]:
    return [m.strip() for m in values if m.strip()]


def _parse_public_settings_payload(req: HttpRequest, current: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    if isinstance(req.json_body, dict):
        return dict(req.json_body), "save"
    form = parse_form_values(req)
    action = _form_first(form, "action").lower() or "save"
    acks = parse_checkbox(form.get("paymentAckAccepted")) and parse_checkbox(form.get("disclosureAckAccepted"))
    return (
        {
            "enabled": _resolve_public_enabled(action, current),
            "allowedPaymentMethods": _trimmed_non_empty(form.get("allowedPaymentMethods", [])),
            "acknowledgementsAccepted": acks,
            "rotateToken": action == "rotate",
        },
        action,
    )


def _public_settings_context(
    req: HttpRequest, campaign: Mapping[str, Any], settings: Mapping[str, Any]
) -> dict[str, Any]:
    from . import rest_campaigns_orders

    owner_key = rest_campaigns_orders._profile_owner_key(str(campaign["profileId"]))
    available_methods = _available_payment_methods(owner_key)
    allowed_list = list(settings.get("allowedPaymentMethods") or [])
    count = int(settings.get("publicOrderCount") or 0)
    remaining = max(0, PUBLIC_ORDER_CAP - count)
    capacity_pct = round((count / PUBLIC_ORDER_CAP) * 100)
    return {
        "settings": settings,
        "share_url": _build_share_url(req, str(settings["campaignId"]), settings.get("shareToken")),
        "available_methods": available_methods,
        "allowed_keys": {str(m).lower() for m in allowed_list},
        "ack_accepted": settings.get("ackVersion") is not None,
        "public_order_cap": PUBLIC_ORDER_CAP,
        "remaining_orders": remaining,
        "capacity_pct": capacity_pct,
    }


def _toast_response(resp: HttpResponse, message: str) -> HttpResponse:
    return HttpResponse(status_code=resp.status_code, body=resp.body + toast_oob_html(message), headers=resp.headers)


def create_campaign_page_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    profiles = _list_accessible_profiles(caller_id)
    catalogs = _list_all_catalogs(req)
    raw_profile = req.query_params.get("profileId", "")
    raw_catalog = req.query_params.get("catalogId", "")
    selected_profile_id = (
        ensure_profile_id(raw_profile) if raw_profile else (str(profiles[0]["profileId"]) if profiles else "")
    )
    return render_ui(
        "campaigns/create.html",
        cache_control=NO_STORE,
        profiles=profiles,
        catalogs=catalogs,
        selected_profile_id=selected_profile_id,
        selected_catalog_id=ensure_catalog_id(raw_catalog) if raw_catalog else "",
        default_year=reference_now().year,
        unit_types=_UNIT_TYPES,
        us_states=US_STATES,
    )


def _split_campaigns(campaigns: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    active = [c for c in campaigns if c.get("isActive") is not False]
    inactive = [c for c in campaigns if c.get("isActive") is False]
    return active, inactive


def _load_all_campaigns_by_profile(req: HttpRequest, *, verified_profile_id: str | None = None) -> list[dict[str, Any]]:
    from . import rest_campaigns_orders

    page_req = replace(req, query_params={"limit": "100"})
    items: list[dict[str, Any]] = []
    while True:
        response = (
            rest_campaigns_orders._list_campaigns_by_profile_impl(page_req, verified_profile_id)
            if verified_profile_id is not None
            else rest_campaigns_orders.list_campaigns_by_profile(page_req)
        )
        data = parse_json_response(response)
        items.extend(data.get("campaigns") or [])
        token = data.get("nextToken")
        if not token:
            break
        page_req = replace(page_req, query_params={"limit": "100", "nextToken": token})
    return items


def list_campaigns_by_profile_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    raw_pid = req.path_params["profileId"]
    try:
        db_pid = rest_campaigns_orders._require_profile_read(caller_id, raw_pid)
        profile = _load_profile_row(db_pid)
    except AppError as exc:
        if exc.error_code in (ErrorCode.NOT_FOUND, ErrorCode.FORBIDDEN):
            return render_ui("campaigns/by_profile.html", status_code=404, cache_control=NO_STORE, not_found=True)
        raise
    role = rest_campaigns_orders._profile_role(caller_id, db_pid)
    active, inactive = _split_campaigns(_load_all_campaigns_by_profile(req, verified_profile_id=db_pid))
    return render_ui(
        "campaigns/by_profile.html",
        cache_control=NO_STORE,
        not_found=False,
        profile=profile,
        can_edit=role in ("OWNER", "WRITE"),
        active_campaigns=active,
        inactive_campaigns=inactive,
    )


def create_campaign_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    payload = _parse_campaign_create_payload(req)
    created = parse_json_response(rest_campaigns_orders.create_campaign(replace(req, json_body=payload)))
    location = f"/scouts/{url_id(created['profileId'])}/campaigns/{url_id(created['campaignId'])}/orders"
    return hx_navigate_response(location, toast="Campaign created.")


def campaign_shell_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign, role = rest_campaigns_orders._load_campaign_with_role(caller_id, req.path_params["campaignId"])
    profile_id = str(campaign["profileId"])
    profile = _load_profile_row(profile_id)
    has_write_permission = role in ("OWNER", "WRITE")
    return render_ui(
        "campaigns/shell.html",
        cache_control=NO_STORE,
        campaign=campaign,
        profile_id=profile_id,
        seller_name=str(profile.get("sellerName") or ""),
        date_range=_format_date_range(campaign.get("startDate"), campaign.get("endDate")),
        active_tab=_active_campaign_tab(req.query_params.get("tab", "orders")),
        has_write_permission=has_write_permission,
    )


def campaign_orders_ui(req: HttpRequest) -> HttpResponse:
    context = _build_orders_context(req, req.path_params["campaignId"])
    return render_ui("campaigns/orders.html", cache_control=NO_STORE, **context)


def new_order_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign = rest_campaigns_orders._load_campaign_for_write(caller_id, req.path_params["campaignId"])
    return render_ui("campaigns/order_editor.html", cache_control=NO_STORE, **_load_editor_context(campaign, None))


def _load_order_for_edit(order_id: str, campaign_id: str | None) -> dict[str, Any]:
    from . import rest_campaigns_orders

    try:
        return rest_campaigns_orders._load_order(order_id)
    except AppError as exc:
        if exc.error_code != ErrorCode.NOT_FOUND or not campaign_id:
            raise
        composite_id = build_order_id(campaign_id, order_id)
        if composite_id is None:
            raise
        return rest_campaigns_orders._load_order(composite_id)


def edit_order_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    order = _load_order_for_edit(req.path_params["orderId"], req.query_params.get("campaignId"))
    campaign = rest_campaigns_orders._load_campaign_for_write(caller_id, str(order["campaignId"]))
    return render_ui(
        "campaigns/order_editor.html",
        cache_control=NO_STORE,
        **_load_editor_context(campaign, rest_campaigns_orders._order_view(order)),
    )


def create_order_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    payload = _parse_order_payload(req, include_date=True)
    created = parse_json_response(rest_campaigns_orders.create_order(replace(req, json_body=payload)))
    location = f"/scouts/{url_id(created['profileId'])}/campaigns/{url_id(created['campaignId'])}/orders"
    return hx_navigate_response(location, toast="Order created.")


def update_order_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    payload = _parse_order_payload(req, include_date=False)
    updated = parse_json_response(rest_campaigns_orders.update_order(replace(req, json_body=payload)))
    if set(payload.keys()) == {"status"}:
        context = _build_orders_context(req, str(updated["campaignId"]))
        return _toast_response(
            render_ui("campaigns/orders.html", cache_control=NO_STORE, **context), "Payment confirmed."
        )
    location = f"/scouts/{url_id(updated['profileId'])}/campaigns/{url_id(updated['campaignId'])}/orders"
    return hx_navigate_response(location, toast="Order updated.")


def delete_order_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    order = rest_campaigns_orders._load_order(req.path_params["orderId"])
    rest_campaigns_orders._require_profile_write(caller_id, order.get("profileId"))
    rest_campaigns_orders._delete_order_impl(order)
    context = _build_orders_context(req, str(order["campaignId"]))
    return _toast_response(render_ui("campaigns/orders.html", cache_control=NO_STORE, **context), "Order deleted.")


def _summary_custody_entries(
    uc_pk: str, profile_id: str, campaign_id: str, products_map: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    prefix = f"CUSTODY#{profile_id}#"
    rows = query_all_items(
        tables.unit_campaign_ledger,
        {
            "KeyConditionExpression": Key("pk").eq(uc_pk) & Key("sk").begins_with(prefix),
            "ConsistentRead": True,
        },
    )
    entries = [
        entry
        for row in rows
        if (not row.get("campaignId") or row.get("campaignId") == campaign_id)
        and (entry := _custody_balance_entry(row, prefix, products_map)) is not None
    ]
    entries.sort(key=lambda b: (str(b["productName"]).casefold(), str(b["productId"])))
    return entries


def _summary_unit_context(campaign: Mapping[str, Any], total_revenue_cents: int) -> dict[str, Any]:
    from . import rest_campaigns_orders

    campaign_id = str(campaign["campaignId"])
    profile_id = str(campaign["profileId"])
    uc_pk = _resolve_campaign_uc_pk(campaign_id, campaign, profile_id)
    if not uc_pk:
        return {"is_unit_joined": False}
    credit_row = tables.unit_campaign_ledger.get_item(
        Key={"pk": uc_pk, "sk": f"CREDIT_SUMMARY#{campaign_id}"},
        ConsistentRead=True,
    ).get("Item")
    approved_credit_cents = (
        parse_stored_cents(credit_row.get("approvedAmountCents")) if isinstance(credit_row, Mapping) else 0
    )
    products_map = rest_campaigns_orders._catalog_products_map(campaign)
    return {
        "is_unit_joined": True,
        "approved_credit_cents": approved_credit_cents,
        "combined_sales_cents": total_revenue_cents + approved_credit_cents,
        "custody_balances": _summary_custody_entries(uc_pk, profile_id, campaign_id, products_map),
    }


def campaign_summary_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign = rest_campaigns_orders._load_campaign_for_read(caller_id, req.path_params["campaignId"])
    profile_id = str(campaign["profileId"])
    owner_key = rest_campaigns_orders._profile_owner_key(profile_id)
    orders = _load_all_orders(req, str(campaign["campaignId"]), verified_campaign=campaign)
    active_keys = {m.lower() for m in _available_payment_methods(owner_key)}
    total_revenue_cents = sum(parse_stored_cents(o.get("totalAmountCents")) for o in orders)
    return render_ui(
        "campaigns/summary.html",
        cache_control=NO_STORE,
        total_orders=len(orders),
        total_revenue_cents=total_revenue_cents,
        unique_customers=len({str(o.get("customerName") or "") for o in orders}),
        payment_totals=_payment_totals(orders, active_keys),
        top_products=_top_products(orders),
        **_summary_unit_context(campaign, total_revenue_cents),
    )


def campaign_reports_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign, role = rest_campaigns_orders._load_campaign_with_role(caller_id, req.path_params["campaignId"])
    campaign_id = str(campaign["campaignId"])
    profile_id = str(campaign["profileId"])
    unit_campaign_id = _resolve_campaign_uc_pk(campaign_id, campaign, profile_id) or ""
    can_calendar = bool(unit_campaign_id) and _can_view_campaign_calendar(
        caller_id, campaign, access_level=role, unit_campaign_id=unit_campaign_id
    )
    return render_ui(
        "campaigns/reports.html",
        cache_control=NO_STORE,
        campaign_id=campaign_id,
        profile_id=profile_id,
        unit_campaign_id=unit_campaign_id,
        can_calendar=can_calendar,
    )


def _catalogs_with_current(req: HttpRequest, campaign: Mapping[str, Any]) -> list[dict[str, Any]]:
    catalogs = _list_all_catalogs(req)
    current_catalog_id = str(campaign.get("catalogId") or "")
    if current_catalog_id and all(str(c.get("catalogId")) != current_catalog_id for c in catalogs):
        item = tables.catalogs.get_item(Key={"catalogId": current_catalog_id}, ConsistentRead=True).get("Item")
        entry = dict(item) if isinstance(item, Mapping) else {"catalogName": current_catalog_id}
        catalogs.append({"catalogType": "", **entry, "catalogId": current_catalog_id})
    return catalogs


def _render_settings(
    req: HttpRequest,
    campaign: Mapping[str, Any],
    role: str,
    *,
    hydrate_catalogs: bool = False,
) -> HttpResponse:
    catalogs = _catalogs_with_current(req, campaign) if hydrate_catalogs else None
    start_raw = str(campaign.get("startDate") or "")
    end_raw = str(campaign.get("endDate") or "")
    return render_ui(
        "campaigns/settings.html",
        cache_control=NO_STORE,
        campaign=campaign,
        profile_id=str(campaign["profileId"]),
        catalogs=catalogs,
        start_date=start_raw.split("T", 1)[0],
        end_date=end_raw.split("T", 1)[0],
        unit_types=_UNIT_TYPES,
        us_states=US_STATES,
        is_owner=(role == "OWNER"),
    )


def _require_writable_campaign_with_role(caller_id: str, campaign_id: str) -> tuple[dict[str, Any], str]:
    from . import rest_campaigns_orders

    campaign, role = rest_campaigns_orders._load_campaign_with_role(caller_id, campaign_id)
    if role == "READ":
        raise AppError(ErrorCode.FORBIDDEN, "You do not have WRITE access to this profile")
    return campaign, role


def campaign_settings_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign, role = _require_writable_campaign_with_role(caller_id, req.path_params["campaignId"])
    return _render_settings(req, campaign, role, hydrate_catalogs=False)


def campaign_catalog_options_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign = rest_campaigns_orders._load_campaign_for_write(caller_id, req.path_params["campaignId"])
    return render_ui(
        "campaigns/_catalog_options.html",
        cache_control=NO_STORE,
        campaign=campaign,
        catalogs=_catalogs_with_current(req, campaign),
    )


def get_public_settings_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign = rest_campaigns_orders._load_campaign(req.path_params["campaignId"])
    rest_campaigns_orders._require_profile_owner(caller_id, str(campaign["profileId"]))
    settings = parse_json_response(rest_campaigns_orders._get_public_settings_impl(campaign))
    return render_ui(
        "campaigns/public_settings.html", cache_control=NO_STORE, **_public_settings_context(req, campaign, settings)
    )


def update_public_settings_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign = rest_campaigns_orders._load_campaign(req.path_params["campaignId"])
    rest_campaigns_orders._require_profile_owner(caller_id, str(campaign["profileId"]))
    current = rest_campaigns_orders._compose_public_settings(campaign)
    payload, action = _parse_public_settings_payload(req, current)
    updated = parse_json_response(
        rest_campaigns_orders._update_public_settings_impl(replace(req, json_body=payload), campaign)
    )
    messages = {
        "enable": "Public orders enabled.",
        "disable": "Public orders disabled.",
        "rotate": "Share token rotated.",
    }
    toast_msg = messages.get(action, "Public order settings saved.")
    return _toast_response(
        render_ui(
            "campaigns/public_settings.html", cache_control=NO_STORE, **_public_settings_context(req, campaign, updated)
        ),
        toast_msg,
    )


def update_campaign_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign, role = _require_writable_campaign_with_role(caller_id, req.path_params["campaignId"])
    payload = _parse_campaign_patch_payload(req, campaign)
    updated = parse_json_response(
        rest_campaigns_orders._update_campaign_impl(replace(req, json_body=payload), caller_id, campaign)
    )
    response = _render_settings(req, updated, role, hydrate_catalogs=True)
    response.body += render_ui(
        "campaigns/_settings_patch_oob.html",
        cache_control=NO_STORE,
        campaign_name=str(updated.get("campaignName") or ""),
        campaign_year=updated.get("campaignYear", ""),
        profile_id=str(updated["profileId"]),
        date_range=_format_date_range(updated.get("startDate"), updated.get("endDate")),
        is_owner=(role == "OWNER"),
    ).body
    return _toast_response(response, "Campaign updated.")


def delete_campaign_ui(req: HttpRequest) -> HttpResponse:
    from . import rest_campaigns_orders

    caller_id = rest_campaigns_orders._caller_id(req)
    campaign = rest_campaigns_orders._load_campaign_for_write(caller_id, req.path_params["campaignId"])
    profile_id = str(campaign["profileId"])
    rest_campaigns_orders._delete_campaign_impl(campaign)
    return hx_navigate_response(f"/scouts/{url_id(profile_id)}/campaigns", toast="Campaign deleted.", replace=True)


def register_ui_routes(router: Router) -> None:
    router.route("GET", "/api/ui/campaigns/create", cache_control=NO_STORE, require_mfa=False)(create_campaign_page_ui)
    router.route("GET", "/api/ui/campaigns/by-profile/{profileId}", cache_control=NO_STORE, require_mfa=False)(
        list_campaigns_by_profile_ui
    )
    router.route("POST", "/api/ui/campaigns", cache_control=NO_STORE, require_mfa=False)(create_campaign_ui)
    router.route("GET", "/api/ui/campaigns/orders/{orderId}/edit", cache_control=NO_STORE, require_mfa=False)(
        edit_order_ui
    )
    router.route("PATCH", "/api/ui/campaigns/orders/{orderId}", cache_control=NO_STORE, require_mfa=False)(
        update_order_ui
    )
    router.route("DELETE", "/api/ui/campaigns/orders/{orderId}", cache_control=NO_STORE, require_mfa=False)(
        delete_order_ui
    )
    router.route("GET", "/api/ui/campaigns/{campaignId}/shell", cache_control=NO_STORE, require_mfa=False)(
        campaign_shell_ui
    )
    router.route("GET", "/api/ui/campaigns/{campaignId}/orders", cache_control=NO_STORE, require_mfa=False)(
        campaign_orders_ui
    )
    router.route("GET", "/api/ui/campaigns/{campaignId}/orders/new", cache_control=NO_STORE, require_mfa=False)(
        new_order_ui
    )
    router.route("POST", "/api/ui/campaigns/{campaignId}/orders", cache_control=NO_STORE, require_mfa=False)(
        create_order_ui
    )
    router.route("GET", "/api/ui/campaigns/{campaignId}/summary", cache_control=NO_STORE, require_mfa=False)(
        campaign_summary_ui
    )
    router.route("GET", "/api/ui/campaigns/{campaignId}/reports", cache_control=NO_STORE, require_mfa=False)(
        campaign_reports_ui
    )
    router.route("GET", "/api/ui/campaigns/{campaignId}/settings", cache_control=NO_STORE, require_mfa=False)(
        campaign_settings_ui
    )
    router.route("GET", "/api/ui/campaigns/{campaignId}/catalog-options", cache_control=NO_STORE, require_mfa=False)(
        campaign_catalog_options_ui
    )
    router.route("GET", "/api/ui/campaigns/{campaignId}/public-settings", cache_control=NO_STORE, require_mfa=False)(
        get_public_settings_ui
    )
    router.route("PUT", "/api/ui/campaigns/{campaignId}/public-settings", cache_control=NO_STORE, require_mfa=False)(
        update_public_settings_ui
    )
    router.route("PATCH", "/api/ui/campaigns/{campaignId}", cache_control=NO_STORE, require_mfa=False)(
        update_campaign_ui
    )
    router.route("DELETE", "/api/ui/campaigns/{campaignId}", cache_control=NO_STORE, require_mfa=False)(
        delete_campaign_ui
    )
