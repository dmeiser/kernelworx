from __future__ import annotations

from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

from .payment_methods_handlers import (
    _clear_qr_url_in_payment_method,
    _get_payment_method_qr_key,
    _update_payment_method_qr_url,
    _validate_payment_method_name,
    _validate_qr_upload_inputs,
    _validate_s3_object_exists,
    _verify_payment_method_exists,
)

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.auth import _normalize_permissions
    from src.utils.boto import get_s3_client
    from src.utils.dynamodb import get_required_env, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.ids import ensure_profile_id, strip_prefix
    from src.utils.logging import get_logger
    from src.utils.payment_methods import (
        _delete_qr_if_exists,
        create_payment_method,
        delete_payment_method,
        generate_presigned_get_url,
        generate_qr_code_s3_key,
        get_payment_methods,
        is_reserved_name,
        update_payment_method,
    )
else:  # pragma: no cover
    try:
        from utils.auth import _normalize_permissions
        from utils.boto import get_s3_client
        from utils.dynamodb import get_required_env, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.ids import ensure_profile_id, strip_prefix
        from utils.logging import get_logger
        from utils.payment_methods import (
            _delete_qr_if_exists,
            create_payment_method,
            delete_payment_method,
            generate_presigned_get_url,
            generate_qr_code_s3_key,
            get_payment_methods,
            is_reserved_name,
            update_payment_method,
        )
    except ModuleNotFoundError:
        from ..utils.auth import _normalize_permissions
        from ..utils.boto import get_s3_client
        from ..utils.dynamodb import get_required_env, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.ids import ensure_profile_id, strip_prefix
        from ..utils.logging import get_logger
        from ..utils.payment_methods import (
            _delete_qr_if_exists,
            create_payment_method,
            delete_payment_method,
            generate_presigned_get_url,
            generate_qr_code_s3_key,
            get_payment_methods,
            is_reserved_name,
            update_payment_method,
        )

router = Router()
logger = get_logger(__name__)

_BUILTIN_METHODS: tuple[dict[str, Any], ...] = (
    {"name": "Cash", "qrCodeUrl": None},
    {"name": "Check", "qrCodeUrl": None},
)
_PRESIGN_EXPIRY_SECONDS = 900
_MAX_QR_UPLOAD_BYTES = 5 * 1024 * 1024


def _validate_route_safe_name(name: str) -> str:
    if "/" in name or "\\" in name or "\x00" in name or name in (".", ".."):
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method name must be route-safe")
    return name


def _require_str_field(body: Any, field: str) -> str:
    if not isinstance(body, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Request body must be a JSON object")
    raw = body.get(field)
    if not isinstance(raw, str) or not raw.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} is required")
    return raw.strip()


def _sign_qr_url(owner_bare_id: str, method_name: str, stored_key: Any) -> str | None:
    if not isinstance(stored_key, str) or not stored_key:
        return None
    try:
        return generate_presigned_get_url(
            owner_bare_id,
            method_name,
            s3_key=stored_key,
            expiry_seconds=_PRESIGN_EXPIRY_SECONDS,
        )
    except AppError as exc:
        if exc.error_code == ErrorCode.FORBIDDEN:
            return None
        raise


def _merge_and_sort_methods(
    owner_bare_id: str, custom_methods: list[dict[str, Any]], *, sign_qr: bool
) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    for item in _BUILTIN_METHODS:
        by_key[item["name"].lower()] = dict(item)
    for method in custom_methods:
        name = str(method.get("name", ""))
        qr_url = _sign_qr_url(owner_bare_id, name, method.get("qrCodeUrl")) if sign_qr else None
        by_key[name.lower()] = {"name": name, "qrCodeUrl": qr_url}
    return [by_key[key] for key in sorted(by_key)]


def _lookup_profile_owner_via_gsi(db_profile_id: str) -> str | None:
    items = tables.profiles.query(
        IndexName="profileId-index",
        KeyConditionExpression=Key("profileId").eq(db_profile_id),
        Limit=1,
    ).get("Items", [])
    if not items:
        return None
    owner = items[0].get("ownerAccountId")
    return str(owner) if owner else None


def _verify_share_owner_and_perms(
    share: dict[str, Any],
    db_profile_id: str,
    profile_id: str,
) -> tuple[str, bool]:
    owner_id = str(share.get("ownerAccountId") or "") or (_lookup_profile_owner_via_gsi(db_profile_id) or "")
    if not owner_id:
        raise AppError(ErrorCode.NOT_FOUND, f"Profile {profile_id} not found")
    profile = tables.profiles.get_item(
        Key={"ownerAccountId": owner_id, "profileId": db_profile_id},
        ConsistentRead=True,
    ).get("Item")
    if profile is None:
        raise AppError(ErrorCode.NOT_FOUND, f"Profile {profile_id} not found")
    permissions = _normalize_permissions(share.get("permissions", []))
    if "WRITE" in permissions:
        return owner_id, True
    if "READ" in permissions:
        return owner_id, False
    raise AppError(ErrorCode.NOT_FOUND, f"Profile {profile_id} not found")


def _resolve_profile_payment_access(caller_account_id: str, profile_id: str) -> tuple[str, bool]:
    db_profile_id = ensure_profile_id(profile_id) or ""
    owned = tables.profiles.get_item(
        Key={"ownerAccountId": caller_account_id, "profileId": db_profile_id},
        ConsistentRead=True,
    ).get("Item")
    if owned is not None:
        return caller_account_id, True
    share = tables.shares.get_item(
        Key={"profileId": db_profile_id, "targetAccountId": caller_account_id},
        ConsistentRead=True,
    ).get("Item")
    if share is None:
        raise AppError(ErrorCode.NOT_FOUND, f"Profile {profile_id} not found")
    return _verify_share_owner_and_perms(dict(share), db_profile_id, profile_id)


@router.route("GET", "/api/v1/payments/methods", auth="cognito", require_mfa=False, cache_control="no-store")
def list_my_payment_methods(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    custom_methods = get_payment_methods(req.caller_sub)
    return json_response(_merge_and_sort_methods(req.caller_sub, custom_methods, sign_qr=True))


@router.route(
    "GET",
    "/api/v1/payments/profiles/{profileId}/methods",
    auth="cognito",
    require_mfa=False,
    cache_control="no-store",
)
def list_profile_payment_methods(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    owner_account_id, can_see_qr = _resolve_profile_payment_access(
        req.caller_account_id,
        req.path_params["profileId"],
    )
    owner_bare_id = strip_prefix(owner_account_id)
    custom_methods = get_payment_methods(owner_bare_id)
    return json_response(_merge_and_sort_methods(owner_bare_id, custom_methods, sign_qr=can_see_qr))


@router.route("POST", "/api/v1/payments/methods", auth="cognito", require_mfa=False, cache_control="no-store")
def create_method(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    name = _validate_route_safe_name(_require_str_field(req.json_body, "name"))
    return json_response(create_payment_method(req.caller_sub, name), status_code=201)


@router.route("PATCH", "/api/v1/payments/methods/{name}", auth="cognito", require_mfa=False, cache_control="no-store")
def rename_method(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    old_name = req.path_params["name"].strip()
    if is_reserved_name(old_name):
        raise AppError(ErrorCode.INVALID_INPUT, f"Cannot modify reserved payment method '{old_name}'")
    new_name = _validate_route_safe_name(_require_str_field(req.json_body, "newName"))
    updated = update_payment_method(req.caller_sub, old_name, new_name)
    qr_url = _sign_qr_url(req.caller_sub, updated["name"], updated.get("qrCodeUrl"))
    return json_response({"name": updated["name"], "qrCodeUrl": qr_url})


@router.route("DELETE", "/api/v1/payments/methods/{name}", auth="cognito", require_mfa=False, cache_control="no-store")
def remove_method(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    delete_payment_method(req.caller_sub, req.path_params["name"].strip())
    return json_response({"deleted": True})


@router.route(
    "POST",
    "/api/v1/payments/methods/{name}/qr-upload",
    auth="cognito",
    require_mfa=False,
    cache_control="no-store",
)
def request_qr_upload_route(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    method_name = req.path_params["name"].strip()
    _validate_payment_method_name(method_name)
    _verify_payment_method_exists(req.caller_sub, method_name)

    s3_key = generate_qr_code_s3_key(req.caller_sub, "png")
    bucket_name = get_required_env("EXPORTS_BUCKET")
    presigned_post = get_s3_client().generate_presigned_post(
        Bucket=bucket_name,
        Key=s3_key,
        Fields={"Content-Type": "image/png"},
        Conditions=[
            {"Content-Type": "image/png"},
            ["content-length-range", 1, _MAX_QR_UPLOAD_BYTES],
        ],
        ExpiresIn=_PRESIGN_EXPIRY_SECONDS,
    )
    return json_response({"uploadUrl": presigned_post["url"], "fields": presigned_post["fields"], "s3Key": s3_key})


@router.route(
    "POST",
    "/api/v1/payments/methods/{name}/qr-confirm",
    auth="cognito",
    require_mfa=False,
    cache_control="no-store",
)
def confirm_qr_upload_route(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    method_name = req.path_params["name"].strip()
    s3_key = _require_str_field(req.json_body, "s3Key")
    _validate_qr_upload_inputs(method_name, s3_key, req.caller_sub)
    _verify_payment_method_exists(req.caller_sub, method_name)
    _validate_s3_object_exists(get_required_env("EXPORTS_BUCKET"), s3_key)

    previous_qr_key = _get_payment_method_qr_key(req.caller_sub, method_name)
    if previous_qr_key and previous_qr_key != s3_key:
        _delete_qr_if_exists(
            logger,
            req.caller_sub,
            method_name,
            {"qrCodeUrl": previous_qr_key},
            raise_on_error=True,
        )
    _update_payment_method_qr_url(req.caller_sub, method_name, s3_key)
    presigned_url = _sign_qr_url(req.caller_sub, method_name, s3_key)
    return json_response({"name": method_name, "qrCodeUrl": presigned_url})


@router.route(
    "DELETE",
    "/api/v1/payments/methods/{name}/qr",
    auth="cognito",
    require_mfa=False,
    cache_control="no-store",
)
def delete_qr_route(req: HttpRequest) -> HttpResponse:
    assert req.caller_sub is not None
    method_name = req.path_params["name"].strip()
    _validate_payment_method_name(method_name)
    target = _verify_payment_method_exists(req.caller_sub, method_name)
    _delete_qr_if_exists(logger, req.caller_sub, method_name, target, raise_on_error=True)
    _clear_qr_url_in_payment_method(req.caller_sub, method_name)
    return json_response({"deleted": True})


from .ui_payments import register_ui_routes  # noqa: E402

register_ui_routes(router)

lambda_handler = router.as_lambda_handler()
