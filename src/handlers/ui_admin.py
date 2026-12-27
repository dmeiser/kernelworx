from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.money import parse_request_cents
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, RouteHandler, Router, html_response
    from src.utils.ids import ensure_account_id
    from src.utils.jinja import render_template
    from src.utils.logging import get_logger
    from src.utils.pagination import query_all_items
    from src.utils.ui_helpers import (
        format_iso_date,
        hx_trigger_json,
        parse_form_values,
        parse_request_data,
        render_ui,
        toast_oob_html,
    )
else:  # pragma: no cover
    try:
        from domain.money import parse_request_cents
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, RouteHandler, Router, html_response
        from utils.ids import ensure_account_id
        from utils.jinja import render_template
        from utils.logging import get_logger
        from utils.pagination import query_all_items
        from utils.ui_helpers import (
            format_iso_date,
            hx_trigger_json,
            parse_form_values,
            parse_request_data,
            render_ui,
            toast_oob_html,
        )
    except ModuleNotFoundError:
        from ..domain.money import parse_request_cents
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, RouteHandler, Router, html_response
        from ..utils.ids import ensure_account_id
        from ..utils.jinja import render_template
        from ..utils.logging import get_logger
        from ..utils.pagination import query_all_items
        from ..utils.ui_helpers import (
            format_iso_date,
            hx_trigger_json,
            parse_form_values,
            parse_request_data,
            render_ui,
            toast_oob_html,
        )

logger = get_logger(__name__)

_STATUS_LABELS: dict[str, tuple[str, str]] = {
    "CONFIRMED": ("Active", "success"),
    "UNCONFIRMED": ("Unconfirmed", "warning"),
    "FORCE_CHANGE_PASSWORD": ("Password Reset", "warning"),
}
_BOOL_STRINGS: dict[str, bool] = {
    "true": True,
    "on": True,
    "1": True,
    "false": False,
    "off": False,
    "0": False,
    "": False,
}


def _rest_admin() -> Any:
    from . import rest_admin

    return rest_admin


def _invoke(handler: Callable[..., Any], request: HttpRequest, arguments: dict[str, Any], field_name: str) -> Any:
    return _rest_admin()._invoke_legacy(handler, request, arguments, field_name)


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _str_or_dash(value: Any) -> str:
    text = _str(value)
    return text if text else "—"


def _str_or_default(value: Any, default: str) -> str:
    text = _str(value)
    return text if text else default


def _list_value(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _env_or(names: tuple[str, ...], default: str) -> str:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return default


def _storage_tables_label() -> str:
    names = (
        os.environ.get("ACCOUNTS_TABLE_NAME", ""),
        os.environ.get("PROFILES_TABLE_NAME", ""),
        os.environ.get("CAMPAIGNS_TABLE_NAME", ""),
        os.environ.get("CATALOGS_TABLE_NAME", ""),
    )
    present = [name for name in names if name]
    if not present:
        return "DynamoDB"
    return ", ".join(present)


def _status_chip(status: Any, enabled: Any) -> tuple[str, str]:
    if enabled is False:
        return ("Disabled", "error")
    return _STATUS_LABELS.get(_str(status), (_str_or_dash(status), "primary"))


def _user_row_view(user: Mapping[str, Any]) -> dict[str, Any]:
    status_label, status_variant = _status_chip(user.get("status"), user.get("enabled"))
    created = format_iso_date(_str(user.get("createdAt")), style="numeric")
    is_admin = user.get("isAdmin") is True
    return {
        "account_id": _str(user.get("accountId")),
        "email": _str(user.get("email")),
        "display_name": _str_or_dash(user.get("displayName")),
        "status_label": status_label,
        "status_variant": status_variant,
        "is_admin": is_admin,
        "role_label": "Admin" if is_admin else "User",
        "created_display": _str_or_dash(created),
    }


def _product_count(value: Any) -> int:
    return len(value) if isinstance(value, list) else 0


def _catalog_row_view(item: Mapping[str, Any]) -> dict[str, Any]:
    is_managed = item.get("catalogType") == "ADMIN_MANAGED"
    return {
        "catalog_id": _str(item.get("catalogId")),
        "catalog_name": _str_or_default(item.get("catalogName"), "Unnamed Catalog"),
        "product_count": _product_count(item.get("products")),
        "is_managed": is_managed,
        "type_label": "Managed" if is_managed else "User",
        "public_label": "Yes" if item.get("isPublic") is True else "No",
    }


def _profile_view(profile: Mapping[str, Any]) -> dict[str, Any]:
    created = format_iso_date(_str(profile.get("createdAt")), style="numeric")
    return {
        "profile_id": _str(profile.get("profileId")),
        "seller_name": _str_or_default(profile.get("sellerName"), "Unnamed"),
        "created_display": _str_or_dash(created),
    }


def _picker_view(profile: Mapping[str, Any]) -> dict[str, str]:
    return {
        "profile_id": _str(profile.get("profileId")),
        "seller_name": _str_or_default(profile.get("sellerName"), "Unnamed"),
    }


def _picker_list(profiles: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [_picker_view(profile) for profile in profiles]


def _selected_profile_id(request: HttpRequest, picker: list[dict[str, str]]) -> str:
    param = request.query_params.get("profileId", "")
    if param:
        return param
    if picker:
        return picker[0]["profile_id"]
    return ""


def _campaign_matches(campaign: Mapping[str, Any], selected_profile_id: str) -> bool:
    if not selected_profile_id:
        return False
    return campaign.get("profileId") == selected_profile_id


def _campaign_view(campaign: Mapping[str, Any]) -> dict[str, Any]:
    start = format_iso_date(_str(campaign.get("startDate")), style="numeric")
    end = format_iso_date(_str(campaign.get("endDate")), style="numeric")
    dates = f"{_str_or_dash(start)} - {_str_or_dash(end)}"
    year = campaign.get("campaignYear")
    return {
        "campaign_name": _str_or_default(campaign.get("campaignName"), "Unnamed"),
        "campaign_year": year if year is not None and not isinstance(year, bool) else "—",
        "dates_display": dates,
        "catalog_id": _str(campaign.get("catalogId")),
    }


def _share_permissions(share: Mapping[str, Any]) -> list[str]:
    perms = share.get("permissions")
    if not isinstance(perms, (list, tuple, set)):
        return []
    return sorted(str(perm) for perm in perms)


def _account_identity(target_account_id: str) -> tuple[str, str]:
    if not target_account_id:
        return ("Unknown", "")
    db_id = _str(ensure_account_id(target_account_id))
    item = tables.accounts.get_item(Key={"accountId": db_id}).get("Item")
    if not isinstance(item, dict):
        return (target_account_id, "")
    email = _str_or_default(item.get("email"), target_account_id)
    full_name = f"{_str(item.get('givenName'))} {_str(item.get('familyName'))}".strip()
    return (email, full_name)


def _share_view(share: Mapping[str, Any]) -> dict[str, Any]:
    target_id = _str(share.get("targetAccountId"))
    email, full_name = _account_identity(target_id)
    created = format_iso_date(_str(share.get("createdAt")), style="numeric")
    return {
        "target_id": target_id,
        "email": email,
        "name_display": full_name,
        "permissions": _share_permissions(share),
        "granted_display": _str_or_dash(created),
    }


def _query_catalogs_by_visibility(is_public_str: str) -> list[dict[str, Any]]:
    return query_all_items(
        tables.catalogs,
        {
            "IndexName": "isPublic-createdAt-index",
            "KeyConditionExpression": "isPublicStr = :isPublicStr",
            "ExpressionAttributeValues": {":isPublicStr": is_public_str},
        },
    )


def _is_active_managed(item: Mapping[str, Any]) -> bool:
    if item.get("catalogType") != "ADMIN_MANAGED":
        return False
    return not item.get("isDeleted")


def _fetch_managed_catalogs() -> list[dict[str, Any]]:
    rows = _query_catalogs_by_visibility("true") + _query_catalogs_by_visibility("false")
    managed = [item for item in rows if _is_active_managed(item)]
    by_id = {str(item["catalogId"]): item for item in managed}
    ordered = sorted(by_id.values(), key=lambda row: _str(row.get("createdAt")), reverse=True)
    return [_strip_catalog_item(row) for row in ordered]


def _strip_catalog_item(item: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key != "isPublicStr"}


def _to_decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value).strip())
    except InvalidOperation, ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "Product price must be a valid number") from None


def _dollars_to_cents(value: Any) -> int:
    if isinstance(value, bool):
        raise AppError(ErrorCode.INVALID_INPUT, "Product price must be a valid number")
    amount = _to_decimal(value)
    if not amount.is_finite():
        raise AppError(ErrorCode.INVALID_INPUT, "Product price must be a valid number")
    if amount < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "Valid product price is required")
    try:
        cents = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        raise AppError(ErrorCode.INVALID_INPUT, "Product price must be a valid number") from None
    return parse_request_cents(cents, allow_zero=True)


def _int_cents(value: Any) -> int:
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            raise AppError(ErrorCode.INVALID_INPUT, "priceCents must be an integer") from None
    return parse_request_cents(value, allow_zero=True)


def _parse_price_cents(raw: Mapping[str, Any]) -> int:
    if "priceCents" not in raw:
        return _dollars_to_cents(raw.get("price"))
    return _int_cents(raw.get("priceCents"))


def _description(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Product description must be a string")
    return value.strip() or None


def _normalize_product(raw: Mapping[str, Any], sort_order: int) -> dict[str, Any]:
    name = raw.get("productName")
    if not isinstance(name, str) or not name.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Product name is required")
    product: dict[str, Any] = {
        "productId": f"PRODUCT#{uuid.uuid4()}",
        "productName": name.strip(),
        "priceCents": _parse_price_cents(raw),
        "sortOrder": sort_order,
    }
    description = _description(raw.get("description"))
    if description is not None:
        product["description"] = description
    return product


def _form_price_entry(index: int, cents: list[Any], prices: list[Any]) -> dict[str, Any]:
    if index < len(cents):
        return {"priceCents": cents[index]}
    if index < len(prices):
        return {"price": prices[index]}
    raise AppError(ErrorCode.INVALID_INPUT, "Price is required for each product")


def _form_product_dicts(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    names = _list_value(data.get("productName"))
    cents = _list_value(data.get("priceCents"))
    prices = _list_value(data.get("price"))
    return [
        _normalize_product({"productName": name, **_form_price_entry(index, cents, prices)}, index)
        for index, name in enumerate(names)
    ]


def _json_product(item: Any, index: int) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each product must be an object")
    return _normalize_product(item, index)


def _products_from_data(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    if "products" in data:
        raw = data["products"]
        if not isinstance(raw, list):
            raise AppError(ErrorCode.INVALID_INPUT, "products must be an array")
        return [_json_product(item, index) for index, item in enumerate(raw)]
    return _form_product_dicts(data)


def _product_source(request: HttpRequest, data: Mapping[str, Any]) -> Mapping[str, Any]:
    form_values = parse_form_values(request)
    if form_values:
        return form_values
    return data


def _bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, "isPublic must be a boolean")
    key = value.strip().lower()
    if key not in _BOOL_STRINGS:
        raise AppError(ErrorCode.INVALID_INPUT, "isPublic must be a boolean")
    return _BOOL_STRINGS[key]


def _is_public_flag(data: Mapping[str, Any]) -> bool:
    values = _list_value(data.get("isPublic", True))
    if not values:
        return True
    return _bool_value(values[-1])


def _catalog_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Catalog name is required")
    return value.strip()


def _catalog_views() -> list[dict[str, Any]]:
    return [_catalog_row_view(item) for item in _fetch_managed_catalogs()]


def _admin_shell(request: HttpRequest) -> HttpResponse:
    return render_ui(
        "admin/shell.html", users=[], query="", searched=False, request_id=request.request_id, cache_control="no-store"
    )


def _search_users_ui(request: HttpRequest) -> HttpResponse:
    raw_q = request.query_params.get("q")
    if raw_q is None:
        return render_ui("admin/_users_tab.html", users=[], query="", searched=False, cache_control="no-store")
    query = raw_q.strip()
    if not query:
        return render_ui(
            "admin/_user_search_results.html", users=[], query=query, searched=False, cache_control="no-store"
        )
    result = _invoke(_rest_admin().admin_search_user, request, {"query": query}, "adminSearchUser")
    users = [_user_row_view(row) for row in cast(list[dict[str, Any]], result)]
    return render_ui(
        "admin/_user_search_results.html", users=users, query=query, searched=True, cache_control="no-store"
    )


def _lookup_account_email(account_id: str) -> str:
    db_id = _str(ensure_account_id(account_id))
    item = tables.accounts.get_item(Key={"accountId": db_id}, ConsistentRead=True).get("Item")
    if not isinstance(item, dict):
        return ""
    return _str(item.get("email")).strip()


def _reset_email(request: HttpRequest, account_id: str, data: Mapping[str, Any]) -> str:
    body_email = _str(data.get("email")).strip()
    if body_email:
        return body_email
    query_email = request.query_params.get("email", "").strip()
    if query_email:
        return query_email
    account_email = _lookup_account_email(account_id)
    if account_email:
        return account_email
    raise AppError(ErrorCode.INVALID_INPUT, "Email is required")


def _reset_password_ui(request: HttpRequest) -> HttpResponse:
    data = parse_request_data(request)
    account_id = request.path_params["accountId"]
    email = _reset_email(request, account_id, data)
    _invoke(_rest_admin().admin_reset_user_password, request, {"email": email}, "adminResetUserPassword")
    message = toast_oob_html(f"Password reset email sent to {email}", "success")
    return html_response(message, cache_control="no-store")


def _catalogs_ui(request: HttpRequest) -> HttpResponse:
    return render_ui(
        "admin/_catalogs_tab.html", catalogs=_catalog_views(), request_id=request.request_id, cache_control="no-store"
    )


def _create_catalog_ui(request: HttpRequest) -> HttpResponse:
    data = parse_request_data(request)
    products = _products_from_data(_product_source(request, data))
    if not products:
        raise AppError(ErrorCode.INVALID_INPUT, "Products array cannot be empty")
    is_public = _is_public_flag(data)
    now = _now_iso()
    item: dict[str, Any] = {
        "catalogId": f"CATALOG#{uuid.uuid4()}",
        "catalogName": _catalog_name(data.get("catalogName")),
        "catalogType": "ADMIN_MANAGED",
        "ownerAccountId": _str(ensure_account_id(request.caller_sub)),
        "isPublic": is_public,
        "isPublicStr": "true" if is_public else "false",
        "isDeleted": False,
        "products": products,
        "createdAt": now,
        "updatedAt": now,
    }
    tables.catalogs.put_item(Item=item)
    logger.info("Created managed catalog", catalog_id=item["catalogId"], actor_sub=request.caller_sub)
    response = render_ui(
        "admin/_catalogs_list.html",
        catalogs=_catalog_views(),
        headers={"HX-Trigger": hx_trigger_json({"kw:admin-catalogs-changed": True})},
        cache_control="no-store",
    )
    response.body += render_template("admin/_catalog_dialog.html", oob=True) + toast_oob_html(
        "Catalog created successfully"
    )
    return response


def _system_info_ui(request: HttpRequest) -> HttpResponse:
    return render_ui(
        "admin/_system_info.html",
        version=_env_or(("APP_VERSION", "APPLICATION_VERSION"), "1.0.0"),
        environment=_env_or(("ENVIRONMENT", "ENV", "AWS_EXECUTION_ENV"), "unknown"),
        api_tier=_env_or(("API_TIER",), "API Gateway HTTP API"),
        storage_tables=_storage_tables_label(),
        request_id=request.request_id,
        cache_control="no-store",
    )


def _user_profiles(account_id: str, request: HttpRequest) -> list[dict[str, Any]]:
    result = _invoke(_rest_admin().admin_get_user_profiles, request, {"accountId": account_id}, "adminGetUserProfiles")
    return cast(list[dict[str, Any]], result)


def _user_data_shell(request: HttpRequest) -> HttpResponse:
    account_id = request.path_params["accountId"]
    short_id = account_id.removeprefix("ACCOUNT#")
    crumbs = [
        {"label": "Admin Console", "href": "/admin"},
        {"label": f"User Data: {short_id}", "href": ""},
    ]
    if request.query_params.get("defer") == "1":
        return render_ui(
            "admin/user_data_shell.html",
            account_id=account_id,
            account_short_id=short_id,
            crumbs=crumbs,
            profiles=[],
            catalog_count=0,
            campaign_count=0,
            defer_tab_load=True,
            cache_control="no-store",
        )
    profiles = [_profile_view(row) for row in _user_profiles(account_id, request)]
    catalogs = cast(
        list[dict[str, Any]],
        _invoke(_rest_admin().admin_get_user_catalogs, request, {"accountId": account_id}, "adminGetUserCatalogs"),
    )
    campaigns = cast(
        list[dict[str, Any]],
        _invoke(_rest_admin().admin_get_user_campaigns, request, {"accountId": account_id}, "adminGetUserCampaigns"),
    )
    return render_ui(
        "admin/user_data_shell.html",
        account_id=account_id,
        account_short_id=short_id,
        crumbs=crumbs,
        profiles=profiles,
        catalog_count=len(catalogs),
        campaign_count=len(campaigns),
        defer_tab_load=False,
        cache_control="no-store",
    )


def _profiles_tab_response(request: HttpRequest, account_id: str) -> HttpResponse:
    profiles = [_profile_view(row) for row in _user_profiles(account_id, request)]
    if request.query_params.get("counts") != "1":
        return render_ui(
            "admin/_user_profiles_tab.html", account_id=account_id, profiles=profiles, cache_control="no-store"
        )
    catalogs = cast(
        list[dict[str, Any]],
        _invoke(_rest_admin().admin_get_user_catalogs, request, {"accountId": account_id}, "adminGetUserCatalogs"),
    )
    campaigns = cast(
        list[dict[str, Any]],
        _invoke(_rest_admin().admin_get_user_campaigns, request, {"accountId": account_id}, "adminGetUserCampaigns"),
    )
    return render_ui(
        "admin/_user_profiles_tab.html",
        account_id=account_id,
        profiles=profiles,
        include_counts=True,
        profile_count=len(profiles),
        catalog_count=len(catalogs),
        campaign_count=len(campaigns),
        cache_control="no-store",
    )


def _catalogs_tab_response(request: HttpRequest, account_id: str) -> HttpResponse:
    result = _invoke(_rest_admin().admin_get_user_catalogs, request, {"accountId": account_id}, "adminGetUserCatalogs")
    catalogs = [_catalog_row_view(row) for row in cast(list[dict[str, Any]], result)]
    return render_ui("admin/_user_catalogs_tab.html", catalogs=catalogs, cache_control="no-store")


def _campaigns_tab_response(request: HttpRequest, account_id: str) -> HttpResponse:
    picker = _picker_list(_user_profiles(account_id, request))
    selected = _selected_profile_id(request, picker)
    result = _invoke(
        _rest_admin().admin_get_user_campaigns, request, {"accountId": account_id}, "adminGetUserCampaigns"
    )
    all_campaigns = cast(list[dict[str, Any]], result)
    filtered = [row for row in all_campaigns if _campaign_matches(row, selected)]
    return render_ui(
        "admin/_user_campaigns_tab.html",
        account_id=account_id,
        profiles=picker,
        selected_profile_id=selected,
        campaigns=[_campaign_view(row) for row in filtered],
        total_campaigns=len(all_campaigns),
        cache_control="no-store",
    )


def _shares_for_profile(request: HttpRequest, profile_id: str) -> list[dict[str, Any]]:
    if not profile_id:
        return []
    result = _invoke(
        _rest_admin().admin_get_profile_shares, request, {"profileId": profile_id}, "adminGetProfileShares"
    )
    return cast(list[dict[str, Any]], result)


def _shares_tab_response(request: HttpRequest, account_id: str) -> HttpResponse:
    picker = _picker_list(_user_profiles(account_id, request))
    selected = _selected_profile_id(request, picker)
    shares = [_share_view(row) for row in _shares_for_profile(request, selected)]
    return render_ui(
        "admin/_user_shares_tab.html",
        account_id=account_id,
        profiles=picker,
        selected_profile_id=selected,
        shares=shares,
        cache_control="no-store",
    )


_TAB_RENDERERS: dict[str, Callable[[HttpRequest, str], HttpResponse]] = {
    "profiles": _profiles_tab_response,
    "catalogs": _catalogs_tab_response,
    "campaigns": _campaigns_tab_response,
    "shares": _shares_tab_response,
}


def _user_data_tab(request: HttpRequest) -> HttpResponse:
    tab_name = request.path_params["tabName"]
    if tab_name not in _TAB_RENDERERS:
        raise AppError(ErrorCode.NOT_FOUND, f"Unknown user data tab: {tab_name}")
    return _TAB_RENDERERS[tab_name](request, request.path_params["accountId"])


_ROUTES: tuple[tuple[str, str, RouteHandler], ...] = (
    ("GET", "/api/ui/admin/shell", _admin_shell),
    ("GET", "/api/ui/admin/users/search", _search_users_ui),
    ("POST", "/api/ui/admin/users/{accountId}/reset-password", _reset_password_ui),
    ("GET", "/api/ui/admin/catalogs", _catalogs_ui),
    ("POST", "/api/ui/admin/catalogs", _create_catalog_ui),
    ("GET", "/api/ui/admin/system-info", _system_info_ui),
    ("GET", "/api/ui/admin/users/{accountId}/shell", _user_data_shell),
    ("GET", "/api/ui/admin/users/{accountId}/tab/{tabName}", _user_data_tab),
)


def register_ui_routes(router: Router) -> None:
    for method, pattern, handler in _ROUTES:
        router.route(
            method,
            pattern,
            auth="cognito",
            require_admin=True,
            require_mfa=True,
            cache_control="no-store",
        )(handler)
