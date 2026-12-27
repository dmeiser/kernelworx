from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .payment_methods_handlers import (
    _clear_qr_url_in_payment_method,
    _validate_payment_method_name,
    _verify_payment_method_exists,
)

if TYPE_CHECKING:  # pragma: no cover
    from src.handlers import rest_payments
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, html_response
    from src.utils.jinja import render_template
    from src.utils.logging import get_logger
    from src.utils.payment_methods import (
        _delete_qr_if_exists,
        create_payment_method,
        delete_payment_method,
        get_payment_methods,
        is_reserved_name,
        update_payment_method,
    )
    from src.utils.ui_helpers import parse_request_data, render_ui, toast_oob_html
else:  # pragma: no cover
    try:
        from handlers import rest_payments
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, html_response
        from utils.jinja import render_template
        from utils.logging import get_logger
        from utils.payment_methods import (
            _delete_qr_if_exists,
            create_payment_method,
            delete_payment_method,
            get_payment_methods,
            is_reserved_name,
            update_payment_method,
        )
        from utils.ui_helpers import parse_request_data, render_ui, toast_oob_html
    except ModuleNotFoundError:
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, html_response
        from ..utils.jinja import render_template
        from ..utils.logging import get_logger
        from ..utils.payment_methods import (
            _delete_qr_if_exists,
            create_payment_method,
            delete_payment_method,
            get_payment_methods,
            is_reserved_name,
            update_payment_method,
        )
        from ..utils.ui_helpers import parse_request_data, render_ui, toast_oob_html
        from . import rest_payments

logger = get_logger(__name__)


def _require_non_empty(data: Mapping[str, Any], field: str) -> str:
    raw = data.get(field)
    if not isinstance(raw, str) or not raw.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} is required")
    return raw.strip()


def _build_method_views(caller_sub: str) -> list[dict[str, Any]]:
    custom_methods = get_payment_methods(caller_sub)
    merged = rest_payments._merge_and_sort_methods(caller_sub, custom_methods, sign_qr=True)
    return [
        {
            "name": str(item["name"]),
            "encoded_name": quote(str(item["name"]), safe=""),
            "qr_code_url": item.get("qrCodeUrl"),
            "is_reserved": is_reserved_name(str(item["name"])),
        }
        for item in merged
    ]


def _render_payments(caller_sub: str, *, toast_message: str | None = None) -> HttpResponse:
    built_methods = _build_method_views(caller_sub)
    methods = built_methods if any(not item["is_reserved"] for item in built_methods) else []
    if toast_message is None:
        return render_ui("payments/index.html", cache_control="no-store", methods=methods)
    body = render_template("payments/index.html", methods=methods)
    return html_response(f"{body}{toast_oob_html(toast_message, 'success')}", cache_control="no-store")


def _get_payments(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    return _render_payments(req.caller_sub)


def _post_create_method(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    name = rest_payments._validate_route_safe_name(_require_non_empty(parse_request_data(req), "name"))
    create_payment_method(req.caller_sub, name)
    return _render_payments(req.caller_sub, toast_message="Payment method created successfully")


def _post_rename_method(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    old_name = req.path_params["name"].strip()
    if is_reserved_name(old_name):
        raise AppError(ErrorCode.INVALID_INPUT, f"Cannot modify reserved payment method '{old_name}'")
    new_name = rest_payments._validate_route_safe_name(_require_non_empty(parse_request_data(req), "newName"))
    update_payment_method(req.caller_sub, old_name, new_name)
    return _render_payments(req.caller_sub, toast_message="Payment method updated successfully")


def _delete_method(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    delete_payment_method(req.caller_sub, req.path_params["name"].strip())
    return _render_payments(req.caller_sub, toast_message="Payment method deleted successfully")


def _delete_method_qr(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    method_name = req.path_params["name"].strip()
    _validate_payment_method_name(method_name)
    target = _verify_payment_method_exists(req.caller_sub, method_name)
    _delete_qr_if_exists(logger, req.caller_sub, method_name, target, raise_on_error=True)
    _clear_qr_url_in_payment_method(req.caller_sub, method_name)
    return _render_payments(req.caller_sub, toast_message="QR code deleted successfully")


def register_ui_routes(router: Router) -> None:
    router.route("GET", "/api/ui/payments", auth="cognito", require_mfa=False, cache_control="no-store")(_get_payments)
    router.route("POST", "/api/ui/payments/methods", auth="cognito", require_mfa=False, cache_control="no-store")(
        _post_create_method
    )
    router.route(
        "POST",
        "/api/ui/payments/methods/{name}",
        auth="cognito",
        require_mfa=False,
        cache_control="no-store",
    )(_post_rename_method)
    router.route(
        "DELETE",
        "/api/ui/payments/methods/{name}",
        auth="cognito",
        require_mfa=False,
        cache_control="no-store",
    )(_delete_method)
    router.route(
        "DELETE",
        "/api/ui/payments/methods/{name}/qr",
        auth="cognito",
        require_mfa=False,
        cache_control="no-store",
    )(_delete_method_qr)
