from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import unquote

from botocore.exceptions import ClientError

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.auth import has_mfa_claims, is_admin_claims
    from src.utils.dynamodb import TRANSIENT_ERROR_CODES
    from src.utils.errors import AppError, ErrorCode
    from src.utils.logging import get_logger
else:  # pragma: no cover
    try:
        from utils.auth import has_mfa_claims, is_admin_claims
        from utils.dynamodb import TRANSIENT_ERROR_CODES
        from utils.errors import AppError, ErrorCode
        from utils.logging import get_logger
    except ModuleNotFoundError:
        from .auth import has_mfa_claims, is_admin_claims
        from .dynamodb import TRANSIENT_ERROR_CODES
        from .errors import AppError, ErrorCode
        from .logging import get_logger

_logger = get_logger(__name__)

_TRANSIENT_CLIENT_ERROR_CODES = TRANSIENT_ERROR_CODES | {"TransactionConflictException"}

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_MFA_TRIGGER_HEADER = '{"kw:mfa-required": true}'

_STATIC_ERROR_STATUS = {
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.MFA_REQUIRED: 403,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.INSUFFICIENT_PERMISSIONS: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.ALREADY_EXISTS: 409,
    ErrorCode.RATE_LIMIT_EXCEEDED: 429,
    ErrorCode.PUBLIC_ORDER_LIMIT_EXCEEDED: 429,
    ErrorCode.RESOURCE_BUSY: 503,
}
_UI_HTML_ERROR_STATUSES = frozenset({409, 429})
_VALIDATION_ERROR_CODES = frozenset(
    {
        ErrorCode.INVALID_INPUT,
        ErrorCode.INVALID_PHONE,
        ErrorCode.INVALID_ADDRESS,
        ErrorCode.INVITE_EXPIRED,
        ErrorCode.INVITE_ALREADY_USED,
        ErrorCode.CAMPAIGN_READ_ONLY,
    }
)

AuthMode = Literal["cognito", "public"]


@dataclass(frozen=True)
class HttpRequest:
    method: str
    path: str
    raw_path: str
    path_params: dict[str, str]
    query_params: dict[str, str]
    headers: dict[str, str]
    body_raw: str
    json_body: Any
    claims: dict[str, Any]
    caller_sub: str | None
    caller_account_id: str | None
    is_admin: bool
    has_mfa: bool
    is_htmx: bool
    request_id: str


@dataclass
class HttpResponse:
    status_code: int
    body: str
    headers: dict[str, str] = field(default_factory=dict)

    def to_apigw_dict(self) -> dict[str, Any]:
        return {
            "statusCode": self.status_code,
            "headers": dict(self.headers),
            "body": self.body,
            "isBase64Encoded": False,
        }


RouteHandler = Callable[[HttpRequest], HttpResponse]


@dataclass(frozen=True)
class RouteSpec:
    method: str
    pattern: str
    handler: RouteHandler
    auth: AuthMode = "cognito"
    require_mfa: bool = False
    require_admin: bool = False
    cache_control: str = "no-store"
    vary: str | None = None
    ui_validation_status: int = 422


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _build_headers(
    content_type: str,
    *,
    headers: Mapping[str, str] | None,
    cache_control: str | None,
    vary: str | None,
) -> dict[str, str]:
    result = dict(headers) if headers else {}
    result.setdefault("Content-Type", content_type)
    if cache_control is not None:
        result["Cache-Control"] = cache_control
    if vary is not None:
        result["Vary"] = vary
    return result


def json_response(
    body: Any,
    status_code: int = 200,
    *,
    headers: Mapping[str, str] | None = None,
    cache_control: str | None = None,
    vary: str | None = None,
) -> HttpResponse:
    merged = _build_headers("application/json", headers=headers, cache_control=cache_control, vary=vary)
    return HttpResponse(status_code=status_code, body=json.dumps(body, default=_json_default), headers=merged)


def html_response(
    html: str,
    status_code: int = 200,
    *,
    headers: Mapping[str, str] | None = None,
    cache_control: str | None = None,
    vary: str | None = None,
) -> HttpResponse:
    merged = _build_headers("text/html; charset=utf-8", headers=headers, cache_control=cache_control, vary=vary)
    return HttpResponse(status_code=status_code, body=html, headers=merged)


def no_content_response(*, headers: Mapping[str, str] | None = None) -> HttpResponse:
    return HttpResponse(status_code=204, body="", headers=dict(headers) if headers else {})


def _normalize_headers(headers: Any) -> dict[str, str]:
    if not isinstance(headers, Mapping):
        return {}
    return {str(key).lower(): str(value) for key, value in headers.items() if value is not None}


def _strip_stage(path: str, stage: str | None) -> str:
    if not stage:
        return path
    prefix = f"/{stage}"
    if path == prefix:
        return "/"
    if path.startswith(f"{prefix}/"):
        return path[len(prefix) :]
    return path


def _split_path(path: str) -> list[str]:
    stripped = path.strip("/")
    return stripped.split("/") if stripped else []


def _match_single_segment(expected: str, actual: str, params: dict[str, str]) -> bool:
    if expected.startswith("{") and expected.endswith("}"):
        if not actual:
            return False
        params[expected[1:-1]] = actual
        return True
    return expected == actual


def _match_segments(pattern_parts: list[str], path_parts: list[str]) -> dict[str, str] | None:
    if len(pattern_parts) != len(path_parts):
        return None
    params: dict[str, str] = {}
    for expected, actual in zip(pattern_parts, path_parts):
        if not _match_single_segment(expected, actual, params):
            return None
    return params


def _decode_path_params(raw_params: Mapping[str, str]) -> dict[str, str]:
    decoded: dict[str, str] = {}
    for key, raw_value in raw_params.items():
        value = unquote(raw_value)
        if not value or "/" in value or "\\" in value or "\x00" in value or value in (".", ".."):
            raise AppError(ErrorCode.INVALID_INPUT, f"Invalid path parameter '{key}'")
        decoded[key] = value
    return decoded


def _check_origin_verify(headers: Mapping[str, str]) -> None:
    expected = os.environ.get("ORIGIN_VERIFY_SECRET", "")
    if not expected:
        return
    provided = headers.get("x-origin-verify", "")
    # Encode as UTF-8 bytes so non-ASCII headers return 403 instead of TypeError.
    if not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise AppError(ErrorCode.FORBIDDEN, "Forbidden origin")


def _extract_claims(event: Mapping[str, Any]) -> dict[str, Any]:
    request_context = event.get("requestContext")
    if not isinstance(request_context, Mapping):
        return {}
    authorizer = request_context.get("authorizer")
    if not isinstance(authorizer, Mapping):
        return {}
    claims = authorizer.get("claims")
    return dict(claims) if isinstance(claims, Mapping) else {}


def _validate_cognito_claims(claims: Mapping[str, Any]) -> str:
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise AppError(ErrorCode.UNAUTHORIZED, "Unauthorized")
    if claims.get("token_use") != "id":
        raise AppError(ErrorCode.UNAUTHORIZED, "Unauthorized")
    return sub


def _check_csrf(method: str, headers: Mapping[str, str]) -> None:
    if method not in _MUTATING_METHODS:
        return
    hx_req = headers.get("hx-request", "").lower() == "true"
    x_req = headers.get("x-requested-with", "").lower() == "fetch"
    if not (hx_req or x_req):
        raise AppError(ErrorCode.FORBIDDEN, "Missing CSRF header")


def _enforce_access(spec: RouteSpec, *, is_admin: bool, has_mfa: bool) -> None:
    if spec.require_admin and not is_admin:
        raise AppError(ErrorCode.FORBIDDEN, "Admin access required")
    if spec.require_mfa and not has_mfa:
        raise AppError(ErrorCode.MFA_REQUIRED, "MFA required")


def _decode_raw_body(event: Mapping[str, Any]) -> str:
    raw = event.get("body")
    if not raw:
        return ""
    if not event.get("isBase64Encoded"):
        return str(raw)
    try:
        return base64.b64decode(raw, validate=True).decode("utf-8")
    except binascii.Error, UnicodeDecodeError:
        raise AppError(ErrorCode.INVALID_INPUT, "Malformed base64 request body") from None


def _expects_json(content_type: str) -> bool:
    return not content_type or "json" in content_type


def _parse_json_body(body_raw: str, method: str, headers: Mapping[str, str]) -> Any:
    if method not in _MUTATING_METHODS or not body_raw:
        return None
    if not _expects_json(headers.get("content-type", "").lower()):
        return None
    try:
        return json.loads(body_raw)
    except json.JSONDecodeError:
        raise AppError(ErrorCode.INVALID_INPUT, "Malformed JSON request body") from None


def _error_status(code: str, *, is_htmx: bool, path: str, ui_validation_status: int) -> int:
    if code in _VALIDATION_ERROR_CODES:
        return ui_validation_status if is_htmx and path.startswith("/api/ui/") else 400
    return _STATIC_ERROR_STATUS.get(code, 500)


def _render_validation_alert(error: AppError) -> str:
    if TYPE_CHECKING:  # pragma: no cover
        from src.utils.jinja import render_template
    else:  # pragma: no cover
        try:
            from utils.jinja import render_template
        except ModuleNotFoundError:
            from .jinja import render_template
    return render_template(
        "partials/validation_alert.html",
        message=error.message,
        code=error.error_code,
        details=error.details,
    )


def _error_response(
    error: AppError,
    *,
    is_htmx: bool,
    path: str,
    ui_validation_status: int,
    request_id: str,
) -> HttpResponse:
    status = _error_status(error.error_code, is_htmx=is_htmx, path=path, ui_validation_status=ui_validation_status)
    extra_headers = {"HX-Trigger": _MFA_TRIGGER_HEADER} if error.error_code == ErrorCode.MFA_REQUIRED else None
    if (
        is_htmx
        and path.startswith("/api/ui/")
        and (status == ui_validation_status or status in _UI_HTML_ERROR_STATUSES)
    ):
        return html_response(
            _render_validation_alert(error),
            status_code=status,
            headers=extra_headers,
            cache_control="no-store",
        )
    payload = {
        "error": {
            "code": error.error_code,
            "message": error.message,
            "details": error.details,
            "requestId": request_id,
        },
        "errorCode": error.error_code,
        "message": error.message,
        "requestId": request_id,
    }
    return json_response(payload, status_code=status, headers=extra_headers, cache_control="no-store")


def _append_vary_tokens(value: str | None, seen: set[str], tokens: list[str]) -> None:
    if not value:
        return
    for part in value.split(","):
        token = part.strip()
        lowered = token.lower()
        if token and lowered not in seen:
            seen.add(lowered)
            tokens.append(token)


def _merge_vary(*values: str | None) -> str:
    tokens: list[str] = []
    seen: set[str] = set()
    for value in values:
        _append_vary_tokens(value, seen, tokens)
    return ", ".join(tokens)


def _default_vary_for_spec(spec: RouteSpec | None) -> str:
    if spec is not None and spec.auth == "cognito":
        return "Authorization, HX-Request, HX-Target"
    return "HX-Request, HX-Target"


def _ensure_cache_control(headers: dict[str, str], lower_keys: Mapping[str, str], spec: RouteSpec | None) -> None:
    if "cache-control" not in lower_keys:
        headers["Cache-Control"] = spec.cache_control if spec is not None else "no-store"


def _apply_response_headers(response: HttpResponse, spec: RouteSpec | None) -> HttpResponse:
    lower_keys = {key.lower(): key for key in response.headers}
    _ensure_cache_control(response.headers, lower_keys, spec)
    existing_vary = response.headers.pop(lower_keys["vary"]) if "vary" in lower_keys else None
    route_vary = spec.vary if spec is not None else None
    response.headers["Vary"] = _merge_vary(_default_vary_for_spec(spec), route_vary, existing_vary)
    return response


def _query_params(event: Mapping[str, Any]) -> dict[str, str]:
    params = event.get("queryStringParameters")
    if not isinstance(params, Mapping):
        return {}
    return {str(key): str(value) for key, value in params.items() if value is not None}


def _request_context_field(event: Mapping[str, Any], field_name: str) -> str:
    context = event.get("requestContext")
    if not isinstance(context, Mapping):
        return ""
    value = context.get(field_name)
    return str(value) if value else ""


class Router:
    def __init__(self) -> None:
        self._routes: list[tuple[RouteSpec, list[str]]] = []

    def route(
        self,
        method: str,
        pattern: str,
        *,
        auth: AuthMode = "cognito",
        require_mfa: bool = False,
        require_admin: bool = False,
        cache_control: str = "no-store",
        vary: str | None = None,
        ui_validation_status: int = 422,
    ) -> Callable[[RouteHandler], RouteHandler]:
        effective_mfa = True if require_admin else require_mfa
        normalized_method = method.upper()
        pattern_parts = _split_path(pattern)

        def decorator(handler: RouteHandler) -> RouteHandler:
            spec = RouteSpec(
                method=normalized_method,
                pattern=pattern,
                handler=handler,
                auth=auth,
                require_mfa=effective_mfa,
                require_admin=require_admin,
                cache_control=cache_control,
                vary=vary,
                ui_validation_status=ui_validation_status,
            )
            self._routes.append((spec, pattern_parts))
            return handler

        return decorator

    def list_routes(self) -> tuple[RouteSpec, ...]:
        return tuple(spec for spec, _ in self._routes)

    def _match_route(self, method: str, path: str) -> tuple[RouteSpec | None, dict[str, str], list[str]]:
        path_parts = _split_path(path)
        allowed: list[str] = []
        for spec, pattern_parts in self._routes:
            params = _match_segments(pattern_parts, path_parts)
            if params is None:
                continue
            if spec.method == method:
                return spec, params, allowed
            if spec.method not in allowed:
                allowed.append(spec.method)
        return None, {}, allowed

    def _build_request(
        self,
        event: Mapping[str, Any],
        spec: RouteSpec,
        method: str,
        raw_path: str,
        path: str,
        raw_params: Mapping[str, str],
        headers: dict[str, str],
        is_htmx: bool,
    ) -> HttpRequest:
        claims = _extract_claims(event) if spec.auth == "cognito" else {}
        caller_sub: str | None = None
        caller_account_id: str | None = None
        is_admin = False
        has_mfa = False
        if spec.auth == "cognito":
            caller_sub = _validate_cognito_claims(claims)
            caller_account_id = f"ACCOUNT#{caller_sub}"
            is_admin = is_admin_claims(claims)
            has_mfa = has_mfa_claims(claims)
            _check_csrf(method, headers)
            _enforce_access(spec, is_admin=is_admin, has_mfa=has_mfa)
        path_params = _decode_path_params(raw_params)
        body_raw = _decode_raw_body(event)
        json_body = _parse_json_body(body_raw, method, headers)
        return HttpRequest(
            method=method,
            path=path,
            raw_path=raw_path,
            path_params=path_params,
            query_params=_query_params(event),
            headers=headers,
            body_raw=body_raw,
            json_body=json_body,
            claims=claims,
            caller_sub=caller_sub,
            caller_account_id=caller_account_id,
            is_admin=is_admin,
            has_mfa=has_mfa,
            is_htmx=is_htmx,
            request_id=_request_context_field(event, "requestId"),
        )

    def _execute_route(
        self,
        event: Mapping[str, Any],
        spec: RouteSpec,
        method: str,
        raw_path: str,
        path: str,
        raw_params: Mapping[str, str],
        headers: dict[str, str],
        is_htmx: bool,
        request_id: str,
    ) -> HttpResponse:
        try:
            request = self._build_request(event, spec, method, raw_path, path, raw_params, headers, is_htmx)
            return spec.handler(request)
        except AppError as exc:
            return _error_response(
                exc,
                is_htmx=is_htmx,
                path=path,
                ui_validation_status=spec.ui_validation_status,
                request_id=request_id,
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in _TRANSIENT_CLIENT_ERROR_CODES:
                return _error_response(
                    AppError(ErrorCode.RESOURCE_BUSY, "Service is temporarily busy"),
                    is_htmx=is_htmx,
                    path=path,
                    ui_validation_status=spec.ui_validation_status,
                    request_id=request_id,
                )
            raise

    def _handle_matched(
        self,
        event: Mapping[str, Any],
        method: str,
        raw_path: str,
        path: str,
        headers: dict[str, str],
        is_htmx: bool,
        request_id: str,
    ) -> tuple[RouteSpec | None, HttpResponse]:
        _check_origin_verify(headers)
        spec, raw_params, allowed = self._match_route(method, path)
        if spec is None:
            if allowed:
                allow_header = ", ".join(sorted(allowed))
                return None, json_response(
                    {
                        "error": {
                            "code": "METHOD_NOT_ALLOWED",
                            "message": "Method not allowed",
                            "details": {},
                            "requestId": request_id,
                        },
                        "errorCode": "METHOD_NOT_ALLOWED",
                        "message": "Method not allowed",
                        "requestId": request_id,
                    },
                    status_code=405,
                    headers={"Allow": allow_header},
                )
            raise AppError(ErrorCode.NOT_FOUND, "Route not found")
        return spec, self._execute_route(event, spec, method, raw_path, path, raw_params, headers, is_htmx, request_id)

    def dispatch(self, event: Mapping[str, Any], context: Any = None) -> dict[str, Any]:
        method = str(event.get("httpMethod", "")).upper()
        raw_path = str(event.get("path", "/"))
        path = _strip_stage(raw_path, _request_context_field(event, "stage") or None)
        headers = _normalize_headers(event.get("headers"))
        is_htmx = headers.get("hx-request", "").lower() == "true"
        request_id = _request_context_field(event, "requestId")
        spec: RouteSpec | None = None
        try:
            spec, response = self._handle_matched(event, method, raw_path, path, headers, is_htmx, request_id)
        except AppError as exc:
            ui_status = spec.ui_validation_status if spec is not None else 422
            response = _error_response(
                exc, is_htmx=is_htmx, path=path, ui_validation_status=ui_status, request_id=request_id
            )
        except Exception:
            _logger.error("Unhandled HTTP router error", exc_info=True)
            response = _error_response(
                AppError(ErrorCode.INTERNAL_ERROR, "Internal server error"),
                is_htmx=is_htmx,
                path=path,
                ui_validation_status=422,
                request_id=request_id,
            )
        return _apply_response_headers(response, spec).to_apigw_dict()

    def as_lambda_handler(self) -> Callable[[Mapping[str, Any], Any], dict[str, Any]]:
        return self.dispatch
