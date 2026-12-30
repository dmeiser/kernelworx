from __future__ import annotations

import os
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.units import UNIT_TYPES
    from src.utils.http_router import HttpRequest, HttpResponse, Router, html_response
    from src.utils.jinja import render_template
    from src.utils.ui_helpers import (
        format_iso_date,
        hx_trigger_json,
        parse_request_data,
        render_ui,
        toast_oob_html,
    )
else:  # pragma: no cover
    try:
        from domain.units import UNIT_TYPES
        from utils.http_router import HttpRequest, HttpResponse, Router, html_response
        from utils.jinja import render_template
        from utils.ui_helpers import (
            format_iso_date,
            hx_trigger_json,
            parse_request_data,
            render_ui,
            toast_oob_html,
        )
    except ModuleNotFoundError:
        from ..domain.units import UNIT_TYPES
        from ..utils.http_router import HttpRequest, HttpResponse, Router, html_response
        from ..utils.jinja import render_template
        from ..utils.ui_helpers import (
            format_iso_date,
            hx_trigger_json,
            parse_request_data,
            render_ui,
            toast_oob_html,
        )

_UNIT_TYPES: tuple[tuple[str, str], ...] = (("", "None"), *((t, t) for t in UNIT_TYPES))
_SHELL_CACHE_CONTROL = "no-store"
_TRUTHY_VALUES = frozenset({"true", "1", "on", "yes"})


def _extract_given_name(account: Mapping[str, Any]) -> str:
    from . import rest_account

    given = str(account.get("givenName") or "").strip()
    if given:
        return given
    display = rest_account._build_display_name(account)
    return display.split(" ", 1)[0] if display else ""


def _read_show_read_only(account: Mapping[str, Any]) -> bool:
    prefs = account.get("preferences")
    if isinstance(prefs, Mapping) and "showReadOnlyProfiles" in prefs:
        return bool(prefs.get("showReadOnlyProfiles"))
    return True


def _is_truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in _TRUTHY_VALUES


def _text_field(account: Mapping[str, Any], key: str) -> str:
    return str(account.get(key) or "")


def _settings_context(account: Mapping[str, Any], *, is_admin: bool) -> dict[str, Any]:
    return {
        "account_id": _text_field(account, "accountId"),
        "email": _text_field(account, "email"),
        "given_name": _text_field(account, "givenName"),
        "family_name": _text_field(account, "familyName"),
        "city": _text_field(account, "city"),
        "state": _text_field(account, "state"),
        "unit_type": _text_field(account, "unitType"),
        "unit_number": account.get("unitNumber"),
        "is_admin": is_admin,
        "created_at_display": format_iso_date(_text_field(account, "createdAt"), style="long"),
        "updated_at_display": format_iso_date(_text_field(account, "updatedAt"), style="long"),
        "show_read_only_profiles": _read_show_read_only(account),
        "unit_types": _UNIT_TYPES,
    }


def _base_preferences(existing: Mapping[str, Any] | None) -> dict[str, Any]:
    raw_prefs = existing.get("preferences") if isinstance(existing, Mapping) else None
    if not isinstance(raw_prefs, Mapping):
        return {}
    return {k: v for k, v in raw_prefs.items() if k != "paymentMethods"}


def _merge_ui_preferences(existing: Mapping[str, Any] | None, data: Mapping[str, Any]) -> dict[str, Any]:
    if "paymentMethods" in data:
        return dict(data)
    merged = _base_preferences(existing)
    if "showReadOnlyProfilesPresent" in data:
        merged["showReadOnlyProfiles"] = _is_truthy(data.get("showReadOnlyProfiles"))
        return merged
    merged.update(data)
    return merged


def _render_settings_with_toast(
    account: Mapping[str, Any],
    *,
    is_admin: bool,
    message: str,
    headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    body = render_template("account/settings.html", **_settings_context(account, is_admin=is_admin))
    return html_response(
        f"{body}{toast_oob_html(message, 'success')}",
        headers=headers,
        cache_control="no-store",
    )


def _profile_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload = dict(data)
    if "unitNumber" in payload and isinstance(payload["unitNumber"], str) and not payload["unitNumber"].strip():
        payload["unitNumber"] = None
    return payload


def render_shell_html(req: HttpRequest) -> HttpResponse:
    from . import rest_account

    assert req.caller_account_id is not None
    account = rest_account._get_or_create_account(req.caller_account_id, req.claims)
    return render_ui(
        "account/shell.html",
        cache_control=_SHELL_CACHE_CONTROL,
        display_name=rest_account._build_display_name(account),
        is_admin=req.is_admin,
    )


def _get_home(req: HttpRequest) -> HttpResponse:
    from . import rest_account

    assert req.caller_account_id is not None
    account = rest_account._get_or_create_account(req.caller_account_id, req.claims)
    return render_ui(
        "account/home.html",
        cache_control="no-store",
        given_name=_extract_given_name(account),
    )


def _get_settings(req: HttpRequest) -> HttpResponse:
    from . import rest_account

    assert req.caller_account_id is not None
    account = rest_account._get_or_create_account(req.caller_account_id, req.claims)
    return render_ui(
        "account/settings.html",
        cache_control="no-store",
        **_settings_context(account, is_admin=req.is_admin),
    )


def _post_profile(req: HttpRequest) -> HttpResponse:
    from . import rest_account

    assert req.caller_account_id is not None
    updated = rest_account._apply_profile_update(req.caller_account_id, _profile_payload(parse_request_data(req)))
    return _render_settings_with_toast(
        updated,
        is_admin=req.is_admin,
        message="Profile updated successfully",
        headers={"HX-Trigger": hx_trigger_json({"kw:shell-refresh": True})},
    )


def _post_preferences(req: HttpRequest) -> HttpResponse:
    from . import rest_account

    assert req.caller_account_id is not None
    existing = rest_account._get_account_consistent(req.caller_account_id)
    payload = _merge_ui_preferences(existing, parse_request_data(req))
    updated = rest_account._apply_preferences_update(req.caller_account_id, payload)
    return _render_settings_with_toast(
        updated,
        is_admin=req.is_admin,
        message="Preferences updated successfully",
    )


def _app_version() -> str:
    return os.environ.get("APP_VERSION") or os.environ.get("APPLICATION_VERSION") or "0.0.0"


def _get_security(req: HttpRequest) -> HttpResponse:
    return render_ui(
        "account/security.html",
        cache_control="no-store",
        is_admin=req.is_admin,
        version=_app_version(),
    )


_INVITE_MODES = frozenset({"profile", "unit", "unit-campaign"})


def _invite_mode(raw: Any) -> str:
    text = str(raw or "").strip()
    return text if text in _INVITE_MODES else "profile"


def _initial_invite_code(raw: Any) -> str:
    return str(raw or "").strip()[:64]


def _get_accept_invite(req: HttpRequest) -> HttpResponse:
    return render_ui(
        "account/accept_invite.html",
        cache_control="no-store",
        mode=_invite_mode(req.query_params.get("mode")),
        initial_code=_initial_invite_code(req.query_params.get("code")),
        is_admin=req.is_admin,
    )


def register_ui_routes(router: Router) -> None:
    router.route("GET", "/api/ui/account/home", auth="cognito", require_mfa=False, cache_control="no-store")(_get_home)
    router.route("GET", "/api/ui/account/settings", auth="cognito", require_mfa=False, cache_control="no-store")(
        _get_settings
    )
    router.route("POST", "/api/ui/account/profile", auth="cognito", require_mfa=False, cache_control="no-store")(
        _post_profile
    )
    router.route("POST", "/api/ui/account/preferences", auth="cognito", require_mfa=False, cache_control="no-store")(
        _post_preferences
    )
    router.route("GET", "/api/ui/account/security", auth="cognito", require_mfa=False, cache_control="no-store")(
        _get_security
    )
    router.route("GET", "/api/ui/account/accept-invite", auth="cognito", require_mfa=False, cache_control="no-store")(
        _get_accept_invite
    )
