from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, html_response
    from src.utils.jinja import render_template
    from src.utils.ui_helpers import (
        format_iso_date,
        hx_navigate_response,
        parse_form_values,
        parse_json_response,
        parse_request_data,
        render_ui,
        toast_oob_html,
    )
else:  # pragma: no cover
    try:
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, html_response
        from utils.jinja import render_template
        from utils.ui_helpers import (
            format_iso_date,
            hx_navigate_response,
            parse_form_values,
            parse_json_response,
            parse_request_data,
            render_ui,
            toast_oob_html,
        )
    except ModuleNotFoundError:
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, html_response
        from ..utils.jinja import render_template
        from ..utils.ui_helpers import (
            format_iso_date,
            hx_navigate_response,
            parse_form_values,
            parse_json_response,
            parse_request_data,
            render_ui,
            toast_oob_html,
        )

_NO_STORE = "no-store"


def _child_request(
    req: HttpRequest,
    *,
    body: Mapping[str, Any] | None = None,
    query: Mapping[str, str] | None = None,
) -> HttpRequest:
    return replace(
        req,
        json_body=dict(body) if body is not None else None,
        body_raw="",
        query_params=dict(query) if query is not None else {},
    )


def _owned_profiles(req: HttpRequest) -> list[dict[str, Any]]:
    from . import rest_profiles as ops

    owned: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        query = {"limit": "100", "nextToken": token} if token is not None else {"limit": "100"}
        page = parse_json_response(ops.list_my_profiles(_child_request(req, query=query)))
        owned.extend(page["profiles"])
        token = page["nextToken"]
        if token is None:
            return owned


def _preferences_map(raw: Any) -> Mapping[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    if isinstance(raw, Mapping):
        return raw
    return {}


def _account_show_read_only(account_id: str) -> bool:
    item = tables.accounts.get_item(Key={"accountId": account_id}, ConsistentRead=True).get("Item")
    if not isinstance(item, Mapping):
        return True
    value = _preferences_map(item.get("preferences")).get("showReadOnlyProfiles", True)
    return value is not False and value != "false"


def _show_read_only(req: HttpRequest) -> bool:
    raw = req.query_params.get("showReadOnlyProfiles")
    if raw is not None:
        return raw.strip().lower() in {"true", "1", "yes", "on"}
    assert req.caller_account_id is not None
    return _account_show_read_only(req.caller_account_id)


def _visible_shared(shared: list[dict[str, Any]], show_read_only: bool) -> list[dict[str, Any]]:
    if show_read_only:
        return shared
    return [item for item in shared if "WRITE" in item.get("permissions", [])]


def _scouts_html(req: HttpRequest) -> HttpResponse:
    from . import rest_profiles as ops

    show_read_only = _show_read_only(req)
    shared = parse_json_response(ops.list_shared_profiles(_child_request(req)))
    return render_ui(
        "profiles/scouts.html",
        owned_profiles=_owned_profiles(req),
        shared_profiles=_visible_shared(shared, show_read_only),
        show_read_only=show_read_only,
        cache_control=_NO_STORE,
    )


def _with_toast(response: HttpResponse, message: str) -> HttpResponse:
    response.body += toast_oob_html(message)
    return response


def _format_numeric_date(raw: Any) -> str:
    return format_iso_date(raw, style="numeric") if isinstance(raw, str) else ""


def _format_invite_for_ui(item: Mapping[str, Any], formatter: Any) -> dict[str, Any]:
    formatted = dict(formatter(item))
    expires_iso = item.get("expiresAtIso")
    if isinstance(expires_iso, str) and expires_iso:
        formatted["expiresAt"] = expires_iso
    return formatted


def _manage_html(req: HttpRequest, new_invite_code: str | None = None) -> HttpResponse:
    from . import rest_profiles as ops

    profile = parse_json_response(ops.get_profile(_child_request(req)))
    invites = [
        _format_invite_for_ui(item, ops._format_invite) for item in ops._query_active_invites(_child_request(req))
    ]
    shares = parse_json_response(ops.list_shares(_child_request(req)))
    return render_ui(
        "profiles/manage.html",
        profile=profile,
        invites=invites,
        shares=shares,
        new_invite_code=new_invite_code,
        format_date=_format_numeric_date,
        cache_control=_NO_STORE,
    )


def _expiry_days_value(raw: Any) -> Any:
    if isinstance(raw, str) and raw.isdigit():
        return int(raw)
    return raw


def _invite_payload(req: HttpRequest) -> dict[str, Any]:
    payload = parse_request_data(req)
    form_values = parse_form_values(req)
    if "permissions" in form_values:
        payload["permissions"] = form_values["permissions"]
    permissions = payload.get("permissions")
    if isinstance(permissions, str):
        payload["permissions"] = [permissions]
    elif permissions is None:
        payload["permissions"] = []
    payload["expiresInDays"] = _expiry_days_value(payload.get("expiresInDays"))
    return payload


def _handle_redeem_not_found(code: Any, exc: AppError) -> HttpResponse:
    existing = tables.invites.get_item(
        Key={"inviteCode": str(code).strip().upper()},
        ConsistentRead=True,
    ).get("Item")
    if existing is None:
        return html_response(
            render_template(
                "partials/validation_alert.html",
                message=exc.message,
                code=ErrorCode.INVALID_INPUT,
                details={},
            ),
            status_code=422,
            headers={"X-KW-Invite-Not-Found": "true"},
            cache_control=_NO_STORE,
        )
    raise AppError(ErrorCode.INVALID_INPUT, exc.message) from exc


def register_ui_routes(router: Router) -> None:
    from . import rest_profiles as ops

    @router.route("GET", "/api/ui/profiles", auth="cognito", require_mfa=False, cache_control="no-store")
    def ui_list_profiles(req: HttpRequest) -> HttpResponse:
        return _scouts_html(req)

    @router.route("POST", "/api/ui/profiles", auth="cognito", require_mfa=False, cache_control="no-store")
    def ui_create_profile(req: HttpRequest) -> HttpResponse:
        ops.create_profile(_child_request(req, body=parse_request_data(req)))
        return _with_toast(_scouts_html(req), "Scout created")

    @router.route(
        "POST", "/api/ui/profiles/invites/redeem", auth="cognito", require_mfa=False, cache_control="no-store"
    )
    def ui_redeem_invite(req: HttpRequest) -> HttpResponse:
        data = parse_request_data(req)
        raw_code = data.get("inviteCode")
        code = raw_code if isinstance(raw_code, str) and raw_code.strip() else data.get("code")
        try:
            redeemed = parse_json_response(ops.redeem_invite(_child_request(req, body={"inviteCode": code})))
        except AppError as exc:
            if exc.error_code == ErrorCode.NOT_FOUND:
                return _handle_redeem_not_found(code, exc)
            raise
        permissions = [str(item) for item in redeemed.get("permissions", [])]
        message = f"Successfully accepted! You now have {' and '.join(permissions)} access."
        return render_ui(
            "profiles/redeem_success.html",
            message=message,
            cache_control=_NO_STORE,
        )

    @router.route(
        "GET",
        "/api/ui/profiles/{profileId}/shell",
        auth="cognito",
        require_mfa=False,
        cache_control="no-store",
    )
    def ui_profile_shell(req: HttpRequest) -> HttpResponse:
        profile = parse_json_response(ops.get_profile(_child_request(req)))
        return render_ui("profiles/shell.html", profile=profile, cache_control=_NO_STORE)

    @router.route(
        "GET",
        "/api/ui/profiles/{profileId}/campaigns-shell",
        auth="cognito",
        require_mfa=False,
        cache_control="no-store",
    )
    def ui_profile_campaigns_shell(req: HttpRequest) -> HttpResponse:
        profile = parse_json_response(ops.get_profile(_child_request(req)))
        permissions = profile.get("permissions") or []
        can_edit = bool(profile.get("isOwner")) or ("WRITE" in permissions)
        return render_ui(
            "profiles/campaigns_shell.html",
            profile=profile,
            profile_id=str(profile.get("profileId") or ""),
            seller_name=str(profile.get("sellerName") or ""),
            can_edit=can_edit,
            cache_control=_NO_STORE,
        )

    @router.route(
        "GET",
        "/api/ui/profiles/{profileId}/manage",
        auth="cognito",
        require_mfa=False,
        cache_control="no-store",
    )
    def ui_manage_profile(req: HttpRequest) -> HttpResponse:
        return _manage_html(req)

    @router.route("POST", "/api/ui/profiles/{profileId}", auth="cognito", require_mfa=False, cache_control="no-store")
    def ui_update_profile(req: HttpRequest) -> HttpResponse:
        ops.update_profile(_child_request(req, body=parse_request_data(req)))
        return _with_toast(_manage_html(req), "Scout updated")

    @router.route("DELETE", "/api/ui/profiles/{profileId}", auth="cognito", require_mfa=False, cache_control="no-store")
    def ui_delete_profile(req: HttpRequest) -> HttpResponse:
        ops.delete_profile(_child_request(req))
        return hx_navigate_response("/scouts", toast="Scout deleted", replace=True)

    @router.route(
        "POST", "/api/ui/profiles/{profileId}/invites", auth="cognito", require_mfa=False, cache_control="no-store"
    )
    def ui_create_invite(req: HttpRequest) -> HttpResponse:
        created = parse_json_response(ops.create_invite(_child_request(req, body=_invite_payload(req))))
        invite_code = str(created["inviteCode"])
        return _with_toast(_manage_html(req, new_invite_code=invite_code), "Invite created")

    @router.route(
        "DELETE",
        "/api/ui/profiles/{profileId}/invites/{inviteCode}",
        auth="cognito",
        require_mfa=False,
        cache_control="no-store",
    )
    def ui_delete_invite(req: HttpRequest) -> HttpResponse:
        ops.delete_invite(_child_request(req))
        return _with_toast(_manage_html(req), "Invite deleted")

    @router.route(
        "DELETE",
        "/api/ui/profiles/{profileId}/shares/{targetAccountId}",
        auth="cognito",
        require_mfa=False,
        cache_control="no-store",
    )
    def ui_revoke_share(req: HttpRequest) -> HttpResponse:
        ops.delete_share(_child_request(req))
        return _with_toast(_manage_html(req), "Access revoked")

    @router.route(
        "POST",
        "/api/ui/profiles/{profileId}/transfer",
        auth="cognito",
        require_mfa=False,
        cache_control="no-store",
    )
    def ui_transfer_ownership(req: HttpRequest) -> HttpResponse:
        ops.transfer_ownership(_child_request(req, body=parse_request_data(req)))
        return hx_navigate_response("/scouts", toast="Ownership transferred", replace=True)
