from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.money import parse_request_cents
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.ids import strip_prefix
    from src.utils.ui_helpers import format_iso_date, parse_form_values, render_ui, toast_oob_html
else:  # pragma: no cover
    try:
        from domain.money import parse_request_cents
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.ids import strip_prefix
        from utils.ui_helpers import format_iso_date, parse_form_values, render_ui, toast_oob_html
    except ModuleNotFoundError:
        from ..domain.money import parse_request_cents
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.ids import strip_prefix
        from ..utils.ui_helpers import format_iso_date, parse_form_values, render_ui, toast_oob_html

from . import rest_catalogs

NO_STORE = "no-store"
_MAX_CENTS = 99_999_999
_EDITOR_DIALOG_CLASS_RE = re.compile(r'(<dialog id="kw-catalog-dialog-(?:new|edit-\d+)" )class="kw-dialog"')


def _parse_json_response(resp: HttpResponse) -> Any:
    return json.loads(resp.body) if resp.body else None


def _decorate_catalog(item: Mapping[str, Any]) -> dict[str, Any]:
    raw_id = str(item.get("catalogId") or "")
    return {
        **item,
        "catalogId": raw_id,
        "previewId": strip_prefix(raw_id),
        "products": list(item.get("products") or []),
        "createdDisplay": format_iso_date(item.get("createdAt")),
    }


def _active_tab(req: HttpRequest) -> str:
    raw = req.query_params.get("tab", "").strip().lower()
    if raw == "managed":
        return "managed"
    form = parse_form_values(req)
    form_tab = form.get("tab", [""])[0].strip().lower()
    return "managed" if form_tab == "managed" else "mine"


def _is_used_public_catalog(catalog: Mapping[str, Any], owned_ids: set[str], in_use: set[str]) -> bool:
    cid = str(catalog.get("catalogId"))
    return catalog.get("isPublic") is True and cid not in owned_ids and cid in in_use


def _build_my_catalogs(
    my_owned: list[dict[str, Any]],
    managed: list[dict[str, Any]],
    in_use: set[str],
) -> list[dict[str, Any]]:
    owned_ids = {str(c.get("catalogId")) for c in my_owned}
    used_public = [c for c in managed if _is_used_public_catalog(c, owned_ids, in_use)]
    return [*my_owned, *used_public]


def _load_catalogs_context(req: HttpRequest, tab: str) -> dict[str, Any]:
    managed = [_decorate_catalog(c) for c in _parse_json_response(rest_catalogs.list_managed_catalogs(req))]
    my_owned = [_decorate_catalog(c) for c in _parse_json_response(rest_catalogs.list_my_catalogs(req))]
    in_use = set(_parse_json_response(rest_catalogs.list_in_use_catalogs(req)))
    owned_ids = {str(c["catalogId"]) for c in my_owned}
    catalogs = managed if tab == "managed" else _build_my_catalogs(my_owned, managed, in_use)
    return {
        "active_tab": tab,
        "catalogs": catalogs,
        "owned_ids": owned_ids,
        "in_use_ids": in_use,
    }


def _parse_dollar_decimal(raw: str) -> Decimal:
    text = raw.strip().lstrip("$").replace(",", "")
    if not text:
        raise AppError(ErrorCode.INVALID_INPUT, "Product price is required")
    try:
        return Decimal(text)
    except InvalidOperation:
        raise AppError(ErrorCode.INVALID_INPUT, "Product price must be a valid number") from None


def _decimal_dollars_to_cents(raw: str) -> int:
    amount = _parse_dollar_decimal(raw)
    if not amount.is_finite() or amount < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "Product price must be non-negative")
    scaled = amount * 100
    if scaled != scaled.to_integral_value():
        raise AppError(ErrorCode.INVALID_INPUT, "Product price cannot have more than 2 decimal places")
    return parse_request_cents(int(scaled), allow_zero=True, max_cents=_MAX_CENTS)


def _int_cents_from_raw(raw: Any) -> int:
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise AppError(ErrorCode.INVALID_INPUT, "priceCents must be an integer")
        try:
            raw = int(text)
        except ValueError:
            raise AppError(ErrorCode.INVALID_INPUT, "priceCents must be an integer") from None
    return parse_request_cents(raw, allow_zero=True, max_cents=_MAX_CENTS)


def _list_at(values: list[str], index: int) -> str:
    return values[index] if index < len(values) else ""


def _parse_product_row(form: Mapping[str, list[str]], index: int) -> dict[str, Any]:
    names = form.get("productName", [])
    descriptions = form.get("description", [])
    prices = form.get("price", [])
    price_cents_list = form.get("priceCents", [])
    product_ids = form.get("productId", [])
    price_cents = (
        _int_cents_from_raw(_list_at(price_cents_list, index))
        if price_cents_list
        else _decimal_dollars_to_cents(_list_at(prices, index))
    )
    entry: dict[str, Any] = {
        "productName": _list_at(names, index).strip(),
        "priceCents": price_cents,
        "sortOrder": index,
    }
    description = _list_at(descriptions, index).strip()
    if description:
        entry["description"] = description
    pid = _list_at(product_ids, index).strip()
    if pid:
        entry["productId"] = pid
    return entry


def _convert_price_product(raw: Mapping[str, Any], index: int) -> dict[str, Any]:
    converted = {k: v for k, v in raw.items() if k != "price"}
    converted["priceCents"] = _decimal_dollars_to_cents(str(raw["price"]))
    converted["sortOrder"] = raw.get("sortOrder", index)
    return converted


def _normalize_json_product(raw: Any, index: int) -> Any:
    if not isinstance(raw, dict):
        return raw
    if "priceCents" in raw:
        return {**raw, "priceCents": _int_cents_from_raw(raw["priceCents"])}
    if "price" in raw:
        return _convert_price_product(raw, index)
    return raw


def _parse_catalog_payload(req: HttpRequest) -> dict[str, Any]:
    if isinstance(req.json_body, dict):
        payload = dict(req.json_body)
        if isinstance(payload.get("products"), list):
            payload["products"] = [_normalize_json_product(p, idx) for idx, p in enumerate(payload["products"])]
        return payload
    form = parse_form_values(req)
    count = len(form.get("productName", []))
    products = [_parse_product_row(form, idx) for idx in range(count)]
    return {
        "catalogName": form.get("catalogName", [""])[0].strip(),
        "products": products,
    }


def _with_md_editor_dialogs(resp: HttpResponse) -> HttpResponse:
    body = _EDITOR_DIALOG_CLASS_RE.sub(r'\1class="kw-dialog kw-dialog--md"', resp.body)
    return replace(resp, body=body)


def _render_catalogs_with_toast(req: HttpRequest, message: str, *, status_code: int = 200) -> HttpResponse:
    tab = _active_tab(req)
    context = _load_catalogs_context(req, tab)
    resp = _with_md_editor_dialogs(
        render_ui("catalogs/list.html", status_code=status_code, cache_control=NO_STORE, **context)
    )
    return replace(resp, body=resp.body + toast_oob_html(message))


def list_catalogs_ui(req: HttpRequest) -> HttpResponse:
    tab = _active_tab(req)
    resp = render_ui("catalogs/list.html", cache_control=NO_STORE, **_load_catalogs_context(req, tab))
    return _with_md_editor_dialogs(resp)


def preview_catalog_ui(req: HttpRequest) -> HttpResponse:
    catalog = _decorate_catalog(_parse_json_response(rest_catalogs.get_catalog(req)))
    return render_ui(
        "catalogs/preview.html",
        cache_control=NO_STORE,
        catalog=catalog,
        product_count=len(catalog["products"]),
    )


def create_catalog_ui(req: HttpRequest) -> HttpResponse:
    payload = _parse_catalog_payload(req)
    rest_catalogs.create_catalog(replace(req, json_body=payload))
    return _render_catalogs_with_toast(req, "Catalog created.", status_code=201)


def update_catalog_ui(req: HttpRequest) -> HttpResponse:
    payload = _parse_catalog_payload(req)
    rest_catalogs.update_catalog(replace(req, json_body=payload))
    return _render_catalogs_with_toast(req, "Catalog updated.")


def delete_catalog_ui(req: HttpRequest) -> HttpResponse:
    rest_catalogs.delete_catalog(req)
    return _render_catalogs_with_toast(req, "Catalog deleted.")


def register_ui_routes(router: Router) -> None:
    router.route("GET", "/api/ui/catalogs", cache_control=NO_STORE, require_mfa=False)(list_catalogs_ui)
    router.route("GET", "/api/ui/catalogs/{catalogId}/preview", cache_control=NO_STORE, require_mfa=False)(
        preview_catalog_ui
    )
    router.route("POST", "/api/ui/catalogs", cache_control=NO_STORE, require_mfa=False)(create_catalog_ui)
    router.route("PUT", "/api/ui/catalogs/{catalogId}", cache_control=NO_STORE, require_mfa=False)(update_catalog_ui)
    router.route("DELETE", "/api/ui/catalogs/{catalogId}", cache_control=NO_STORE, require_mfa=False)(delete_catalog_ui)
