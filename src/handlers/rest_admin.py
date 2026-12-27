from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Callable

from .admin_account_purge import admin_purge_user_account
from .admin_credential_reset import admin_reset_user_password
from .admin_share_campaign_ops import admin_delete_share, admin_get_profile_shares
from .admin_user_deletion import (
    admin_delete_user_campaigns,
    admin_delete_user_orders,
    admin_delete_user_profiles,
    admin_delete_user_shares,
)
from .admin_user_operations import admin_list_users, admin_search_user
from .admin_user_reads import admin_get_user_campaigns, admin_get_user_catalogs, admin_get_user_profiles
from .ui_admin import register_ui_routes

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.money import parse_request_cents
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.ids import ensure_account_id
    from src.utils.logging import get_logger
else:  # pragma: no cover
    try:
        from domain.money import parse_request_cents
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.ids import ensure_account_id
        from utils.logging import get_logger
    except ModuleNotFoundError:
        from ..domain.money import parse_request_cents
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.ids import ensure_account_id
        from ..utils.logging import get_logger

logger = get_logger(__name__)
router = Router()
ui_router = Router()


LegacyHandler = Callable[[dict[str, Any], Any], Any]


def _unwrap_legacy_result(result: Any) -> Any:
    if isinstance(result, dict) and result.get("__isError") is True:
        code = result.get("errorCode")
        message = result.get("message")
        details = result.get("details")
        raise AppError(
            code if isinstance(code, str) else ErrorCode.INTERNAL_ERROR,
            message if isinstance(message, str) else "Admin operation failed",
            details=details if isinstance(details, dict) else None,
        )
    return result


def _strip_catalog_internal_fields(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k != "isPublicStr"}


def _strip_campaign_catalog_fields(campaign: dict[str, Any]) -> dict[str, Any]:
    catalog = campaign.get("catalog")
    if isinstance(catalog, dict) and "isPublicStr" in catalog:
        return {**campaign, "catalog": _strip_catalog_internal_fields(catalog)}
    return campaign


def _legacy_event(request: HttpRequest, arguments: dict[str, Any], field_name: str) -> dict[str, Any]:
    normalized_claims = {
        **request.claims,
        "mfa": request.has_mfa,
        "cognito:groups": ["ADMIN"] if request.is_admin else [],
    }
    return {
        "arguments": arguments,
        "identity": {"sub": request.caller_sub, "claims": normalized_claims},
        "info": {"fieldName": field_name},
        "requestId": request.request_id,
    }


def _invoke_legacy(handler: LegacyHandler, request: HttpRequest, arguments: dict[str, Any], field_name: str) -> Any:
    result = handler(_legacy_event(request, arguments, field_name), None)
    return _unwrap_legacy_result(result)


def _body_object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Request body must be a JSON object")
    return value


def _limit_arguments(query: dict[str, str]) -> dict[str, Any]:
    args: dict[str, Any] = {}
    if "limit" in query:
        try:
            args["limit"] = int(query["limit"])
        except ValueError, TypeError:
            raise AppError(ErrorCode.INVALID_INPUT, "limit must be an integer") from None
    if "nextToken" in query:
        args["nextToken"] = query["nextToken"]
    return args


@router.route("GET", "/api/v1/admin/users", require_admin=True, require_mfa=True, cache_control="no-store")
def _list_users(request: HttpRequest) -> HttpResponse:
    result = _invoke_legacy(admin_list_users, request, _limit_arguments(request.query_params), "adminListUsers")
    return json_response(result)


@router.route("GET", "/api/v1/admin/users/search", require_admin=True, require_mfa=True, cache_control="no-store")
def _search_users(request: HttpRequest) -> HttpResponse:
    args = {"query": request.query_params.get("q", "")}
    result = _invoke_legacy(admin_search_user, request, args, "adminSearchUser")
    return json_response(result)


@router.route(
    "GET", "/api/v1/admin/users/{accountId}/profiles", require_admin=True, require_mfa=True, cache_control="no-store"
)
def _user_profiles(request: HttpRequest) -> HttpResponse:
    args = {"accountId": request.path_params["accountId"]}
    result = _invoke_legacy(admin_get_user_profiles, request, args, "adminGetUserProfiles")
    return json_response(result)


@router.route(
    "GET", "/api/v1/admin/users/{accountId}/catalogs", require_admin=True, require_mfa=True, cache_control="no-store"
)
def _user_catalogs(request: HttpRequest) -> HttpResponse:
    args = {"accountId": request.path_params["accountId"]}
    result = _invoke_legacy(admin_get_user_catalogs, request, args, "adminGetUserCatalogs")
    projected = [_strip_catalog_internal_fields(item) if isinstance(item, dict) else item for item in result]
    return json_response(projected)


@router.route(
    "GET", "/api/v1/admin/users/{accountId}/campaigns", require_admin=True, require_mfa=True, cache_control="no-store"
)
def _user_campaigns(request: HttpRequest) -> HttpResponse:
    args = {"accountId": request.path_params["accountId"]}
    result = _invoke_legacy(admin_get_user_campaigns, request, args, "adminGetUserCampaigns")
    projected = [_strip_campaign_catalog_fields(item) if isinstance(item, dict) else item for item in result]
    return json_response(projected)


@router.route(
    "GET", "/api/v1/admin/profiles/{profileId}/shares", require_admin=True, require_mfa=True, cache_control="no-store"
)
def _profile_shares(request: HttpRequest) -> HttpResponse:
    args = {"profileId": request.path_params["profileId"]}
    result = _invoke_legacy(admin_get_profile_shares, request, args, "adminGetProfileShares")
    return json_response(result)


@router.route(
    "DELETE",
    "/api/v1/admin/profiles/{profileId}/shares/{targetAccountId}",
    require_admin=True,
    require_mfa=True,
    cache_control="no-store",
)
def _delete_share(request: HttpRequest) -> HttpResponse:
    args = {
        "profileId": request.path_params["profileId"],
        "targetAccountId": request.path_params["targetAccountId"],
    }
    result = _invoke_legacy(admin_delete_share, request, args, "adminDeleteShare")
    return json_response(result)


@router.route(
    "POST", "/api/v1/admin/users/reset-password", require_admin=True, require_mfa=True, cache_control="no-store"
)
def _reset_password(request: HttpRequest) -> HttpResponse:
    body = _body_object(request.json_body)
    email = body.get("email")
    result = _invoke_legacy(
        admin_reset_user_password, request, {"email": email if isinstance(email, str) else ""}, "adminResetUserPassword"
    )
    return json_response(result)


def _product_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Product name is required")
    return value.strip()


def _product_description(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Product description must be a string")
    return value.strip() or None


def _product_sort_order(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, "Product sortOrder must be an integer")
    return value


def _catalog_product(item: Any) -> dict[str, Any]:
    data = _body_object(item)
    if "price" in data:
        raise AppError(ErrorCode.INVALID_INPUT, "priceCents is required; legacy price is not accepted")
    price_cents = parse_request_cents(data.get("priceCents"), allow_zero=True)
    product: dict[str, Any] = {
        "productId": f"PRODUCT#{uuid.uuid4()}",
        "productName": _product_name(data.get("productName")),
        "priceCents": price_cents,
        "sortOrder": _product_sort_order(data.get("sortOrder", 0)),
    }
    description = _product_description(data.get("description"))
    if description is not None:
        product["description"] = description
    return product


def _catalog_products(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise AppError(ErrorCode.INVALID_INPUT, "Products array cannot be empty")
    return [_catalog_product(item) for item in value]


def _catalog_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Catalog name is required")
    return value.strip()


def _catalog_is_public(value: Any) -> bool:
    if not isinstance(value, bool):
        raise AppError(ErrorCode.INVALID_INPUT, "isPublic must be a boolean")
    return value


@router.route("POST", "/api/v1/admin/catalogs", require_admin=True, require_mfa=True, cache_control="no-store")
def _create_catalog(request: HttpRequest) -> HttpResponse:
    body = _body_object(request.json_body)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    is_public = _catalog_is_public(body.get("isPublic", True))
    item = {
        "catalogId": f"CATALOG#{uuid.uuid4()}",
        "catalogName": _catalog_name(body.get("catalogName")),
        "catalogType": "ADMIN_MANAGED",
        "ownerAccountId": ensure_account_id(request.caller_sub),
        "isPublic": is_public,
        "isPublicStr": "true" if is_public else "false",
        "isDeleted": False,
        "products": _catalog_products(body.get("products")),
        "createdAt": now,
        "updatedAt": now,
    }
    tables.catalogs.put_item(Item=item)
    logger.info("Created managed catalog", catalog_id=item["catalogId"], actor_sub=request.caller_sub)
    return json_response(_strip_catalog_internal_fields(item), status_code=201)


def _delete_step_arguments(request: HttpRequest) -> dict[str, Any]:
    return {"accountId": request.path_params["accountId"]}


@router.route(
    "POST",
    "/api/v1/admin/users/{accountId}/delete-orders",
    require_admin=True,
    require_mfa=True,
    cache_control="no-store",
)
def _delete_user_orders(request: HttpRequest) -> HttpResponse:
    result = _invoke_legacy(admin_delete_user_orders, request, _delete_step_arguments(request), "adminDeleteUserOrders")
    return json_response(result)


@router.route(
    "POST",
    "/api/v1/admin/users/{accountId}/delete-campaigns",
    require_admin=True,
    require_mfa=True,
    cache_control="no-store",
)
def _delete_user_campaigns(request: HttpRequest) -> HttpResponse:
    result = _invoke_legacy(
        admin_delete_user_campaigns, request, _delete_step_arguments(request), "adminDeleteUserCampaigns"
    )
    return json_response(result)


@router.route(
    "POST",
    "/api/v1/admin/users/{accountId}/delete-shares",
    require_admin=True,
    require_mfa=True,
    cache_control="no-store",
)
def _delete_user_shares(request: HttpRequest) -> HttpResponse:
    result = _invoke_legacy(admin_delete_user_shares, request, _delete_step_arguments(request), "adminDeleteUserShares")
    return json_response(result)


@router.route(
    "POST",
    "/api/v1/admin/users/{accountId}/delete-profiles",
    require_admin=True,
    require_mfa=True,
    cache_control="no-store",
)
def _delete_user_profiles(request: HttpRequest) -> HttpResponse:
    result = _invoke_legacy(
        admin_delete_user_profiles, request, _delete_step_arguments(request), "adminDeleteUserProfiles"
    )
    return json_response(result)


@router.route(
    "POST", "/api/v1/admin/users/{accountId}/purge", require_admin=True, require_mfa=True, cache_control="no-store"
)
def _purge_user(request: HttpRequest) -> HttpResponse:
    body = _body_object(request.json_body)
    args = {**_delete_step_arguments(request), "profileIds": body.get("profileIds")}
    result = _invoke_legacy(admin_purge_user_account, request, args, "adminPurgeUserAccount")
    return json_response(result)


register_ui_routes(ui_router)
_v1_dispatch = router.as_lambda_handler()
_ui_dispatch = ui_router.as_lambda_handler()


def _is_ui_event(event: Mapping[str, Any]) -> bool:
    raw_path = str(event.get("path", ""))
    request_context = event.get("requestContext")
    stage = str(request_context.get("stage", "")) if isinstance(request_context, dict) else ""
    path = raw_path.removeprefix(f"/{stage}") if stage else raw_path
    return path.startswith("/api/ui/")


def lambda_handler(event: Mapping[str, Any], context: Any = None) -> dict[str, Any]:
    dispatch = _ui_dispatch if _is_ui_event(event) else _v1_dispatch
    return dispatch(event, context)
