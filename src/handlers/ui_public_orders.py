from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse
    from src.utils.ui_helpers import format_iso_date, parse_form_values, render_ui
else:  # pragma: no cover
    try:
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse
        from utils.ui_helpers import format_iso_date, parse_form_values, render_ui
    except ModuleNotFoundError:
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse
        from ..utils.ui_helpers import format_iso_date, parse_form_values, render_ui

NO_STORE = "no-store"
_RECEIPT_PATH_RE = re.compile(r"^/r/[^#/]+/[^#/]+/[^#/]+$")
_HTMX_ERROR_STATUS = {
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.PUBLIC_ORDER_LIMIT_EXCEEDED: 429,
    ErrorCode.INVALID_INPUT: 422,
}


def _form_first(form: Mapping[str, list[str]], key: str) -> str:
    values = form.get(key)
    return values[0].strip() if values else ""


def _parse_qty(raw: str) -> int:
    text = raw.strip()
    if not text:
        return 0
    try:
        return int(text)
    except ValueError:
        return -1


def _extract_form_line_items(form: Mapping[str, list[str]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key, values in form.items():
        if not key.startswith("qty_"):
            continue
        qty = _parse_qty(values[0] if values else "")
        if qty != 0:
            items.append({"productId": key[4:], "quantity": qty})
    return items


def _extract_form_address(form: Mapping[str, list[str]]) -> dict[str, str] | None:
    fields = {name: _form_first(form, name) for name in ("street", "city", "state", "zipCode")}
    return fields if any(fields.values()) else None


def _validate_form_contact(phone: str | None, address: dict[str, str] | None) -> None:
    if not phone and address is None:
        raise AppError(ErrorCode.INVALID_INPUT, "Please provide a phone number or a complete address")
    if address is not None:
        zip_digits = "".join(ch for ch in address["zipCode"].strip() if "0" <= ch <= "9")
        if len(zip_digits) not in (5, 9):
            raise AppError(ErrorCode.INVALID_INPUT, "ZIP code must be 5 or 9 digits")


def parse_buyer_order_body(req: HttpRequest) -> Any:
    if isinstance(req.json_body, dict):
        return req.json_body
    form = parse_form_values(req)
    phone = _form_first(form, "phone") or None
    address = _extract_form_address(form)
    _validate_form_contact(phone, address)
    return {
        "firstName": _form_first(form, "firstName"),
        "lastName": _form_first(form, "lastName"),
        "phone": phone,
        "email": _form_first(form, "email") or None,
        "address": address,
        "paymentMethod": _form_first(form, "paymentMethod"),
        "notes": _form_first(form, "notes") or None,
        "acknowledgementsAccepted": _form_first(form, "acknowledgementsAccepted").lower() == "true",
        "lineItems": _extract_form_line_items(form),
    }


def _resolve_receipt_url(raw: str | None) -> str | None:
    if not raw:
        return None
    trimmed = raw.strip()
    return trimmed if _RECEIPT_PATH_RE.fullmatch(trimmed) else None


def _confirmation_copy(email_provided: bool, email_sent: bool, email: str | None) -> str:
    if not email_provided:
        return "No confirmation email was sent, because no email address was given."
    if email_sent:
        return f"A confirmation email was sent to {email}." if email else "A confirmation email was sent."
    return "We could not send the confirmation email. Your order was still placed — keep the order reference below."


def _receipt_status_presentation(status: str) -> tuple[str, str]:
    if status == "CONFIRMED":
        return "success", "Payment confirmed"
    return "warning-filled", "Awaiting payment confirmation"


def _error_status(error: AppError) -> int:
    return _HTMX_ERROR_STATUS.get(error.error_code, 500)


def render_offer_htmx(offer: Mapping[str, Any], token: str) -> HttpResponse:
    methods = list(offer.get("paymentMethods") or [])
    products = list(offer.get("products") or [])
    no_methods = not methods
    orderable = bool(methods) and bool(products) and not offer.get("isSoldOut")
    return render_ui(
        "public_orders/offer.html",
        cache_control=NO_STORE,
        offer=offer,
        token=token,
        no_methods=no_methods,
        orderable=orderable,
    )


def render_unavailable_htmx(status_code: int = 404) -> HttpResponse:
    return render_ui("public_orders/unavailable.html", status_code=status_code, cache_control=NO_STORE)


def render_submit_error_htmx(error: AppError) -> HttpResponse:
    return render_ui(
        "public_orders/submit_error.html",
        status_code=_error_status(error),
        cache_control=NO_STORE,
        message=error.message,
    )


def _optional_str(value: Any) -> str | None:
    return str(value) if isinstance(value, str) and value else None


def _item_list(order_item: Mapping[str, Any]) -> list[Any]:
    raw_items = order_item.get("lineItems")
    return list(raw_items) if isinstance(raw_items, list) else []


def _order_success_context(order_item: Mapping[str, Any], receipt_url: str, confirmation_sent: bool) -> dict[str, Any]:
    email_str = _optional_str(order_item.get("customerEmail"))
    phone_str = _optional_str(order_item.get("customerPhone"))
    return {
        "order_id": str(order_item["orderId"]),
        "receipt_url": _resolve_receipt_url(receipt_url),
        "confirmation_copy": _confirmation_copy(bool(email_str), confirmation_sent, email_str),
        "line_items": _item_list(order_item),
        "payment_method": str(order_item.get("paymentMethod") or ""),
        "total_amount_cents": int(order_item.get("totalAmountCents") or 0),
        "buyer_first_name": str(order_item.get("customerFirstName") or ""),
        "buyer_last_name": str(order_item.get("customerLastName") or ""),
        "buyer_phone": phone_str,
        "buyer_email": email_str,
    }


def render_order_success_htmx(order_item: Mapping[str, Any], receipt_url: str, confirmation_sent: bool) -> HttpResponse:
    return render_ui(
        "public_orders/order_success.html",
        status_code=201,
        cache_control=NO_STORE,
        **_order_success_context(order_item, receipt_url, confirmation_sent),
    )


def render_receipt_htmx(receipt: Mapping[str, Any]) -> HttpResponse:
    status_variant, status_label = _receipt_status_presentation(str(receipt.get("status") or "NEW"))
    return render_ui(
        "public_orders/receipt.html",
        cache_control=NO_STORE,
        receipt=receipt,
        placed_date=format_iso_date(str(receipt.get("orderDate") or ""), style="long"),
        status_variant=status_variant,
        status_label=status_label,
    )


def render_receipt_error_htmx(req: HttpRequest, error: AppError) -> HttpResponse:
    if error.error_code == ErrorCode.NOT_FOUND:
        return render_unavailable_htmx(status_code=404)
    cid = quote(req.path_params.get("campaignId", ""), safe="")
    suffix = quote(req.path_params.get("orderSuffix", ""), safe="")
    token = quote(req.path_params.get("receiptToken", ""), safe="")
    return render_ui(
        "public_orders/receipt_load_error.html",
        status_code=_error_status(error),
        cache_control=NO_STORE,
        retry_url=f"/api/public/receipts/{cid}/{suffix}/{token}",
    )
