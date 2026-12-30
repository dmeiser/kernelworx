# cspell:ignore reswap retarget
from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import units as ud
    from src.utils import unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.ids import strip_prefix
    from src.utils.pagination import query_all_items
    from src.utils.ui_helpers import (
        child_request,
        format_iso_date,
        hx_navigate_response,
        parse_bool_field,
        parse_int_field,
        parse_json_response,
        parse_request_data,
        reference_now,
        render_ui,
        with_toast,
    )
else:  # pragma: no cover
    try:
        from domain import units as ud
        from utils import unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.ids import strip_prefix
        from utils.pagination import query_all_items
        from utils.ui_helpers import (
            child_request,
            format_iso_date,
            hx_navigate_response,
            parse_bool_field,
            parse_int_field,
            parse_json_response,
            parse_request_data,
            reference_now,
            render_ui,
            with_toast,
        )
    except ModuleNotFoundError:
        from ..domain import units as ud
        from ..utils import unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.ids import strip_prefix
        from ..utils.pagination import query_all_items
        from ..utils.ui_helpers import (
            child_request,
            format_iso_date,
            hx_navigate_response,
            parse_bool_field,
            parse_int_field,
            parse_json_response,
            parse_request_data,
            reference_now,
            render_ui,
            with_toast,
        )

_NO_STORE = "no-store"
_SPLIT_DEFAULT_LABELS: tuple[tuple[str, str], ...] = (
    ("EQUAL", "Equal Split"),
    ("TIME_WORKED", "Time Worked"),
)
_COUNCIL_NEED_BASIS_LABELS: tuple[tuple[str, str], ...] = (
    ("PHYSICAL_STOCK", "Physical Stock"),
    ("AFTER_ASSIGNMENTS", "After Assignments"),
)
_CREATE_PRESERVE_KEYS: tuple[str, ...] = (
    "unitType",
    "unitNumber",
    "city",
    "state",
    "displayName",
    "timezone",
    "splitDefault",
    "councilNeedBasis",
    "idempotencyKey",
)
_UPDATE_PRESERVE_KEYS: tuple[str, ...] = ("expectedVersion", *_CREATE_PRESERVE_KEYS)
_OPTIONAL_CREATE_STRINGS: tuple[str, ...] = (
    "displayName",
    "timezone",
    "splitDefault",
    "councilNeedBasis",
    "idempotencyKey",
)
_UNIT_PATCH_COPY_KEYS: tuple[str, ...] = (
    "unitId",
    "unitType",
    "city",
    "displayName",
    "timezone",
    "splitDefault",
    "councilNeedBasis",
)
_UNIT_CAMPAIGN_TABS: tuple[str, ...] = (
    "stock",
    "show-sells",
    "custody",
    "orders",
    "credits",
    "movements",
    "we-owe",
)
_UNIT_DETAIL_TABS: tuple[str, ...] = ("settings", "access", "payments", "campaigns")
_UNIT_TAB_TEMPLATES: dict[str, str] = {
    "settings": "units/_settings_tab.html",
    "access": "units/_access_tab.html",
    "payments": "units/_payments_tab.html",
    "campaigns": "units/_campaigns_tab.html",
}
_BOOL_STRINGS: dict[str, bool] = {"true": True, "false": False}
_TRUE_STRINGS = frozenset({"1", "true", "on", "yes"})
_UNIT_DETAIL_PANEL_ID = "kw-unit-tab-panel"
_UNIT_DETAIL_TAB_PANEL_TARGET = "#kw-unit-tab-panel"


def _verify_ui_unit_admin(req: HttpRequest) -> None:
    assert req.caller_account_id is not None
    unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])


def _format_short_date(raw: Any) -> str:
    return format_iso_date(raw, style="short") if isinstance(raw, str) else ""


def _parse_bool_field(raw: Any, label: str) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        parsed = _BOOL_STRINGS.get(raw.strip().lower())
        if parsed is not None:
            return parsed
    raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a boolean")


def _is_duplicate_unit_conflict(exc: AppError) -> bool:
    return exc.error_code == ErrorCode.CONFLICT and exc.details.get("subcode") == "DUPLICATE_UNIT_METADATA"


def _is_version_mismatch(exc: AppError) -> bool:
    return exc.error_code == ErrorCode.CONFLICT and exc.details.get("subcode") == "VERSION_MISMATCH"


def _version_mismatch_headers() -> dict[str, str]:
    return {"HX-Retarget": _UNIT_DETAIL_TAB_PANEL_TARGET, "HX-Reswap": "innerHTML"}


def _uc_version_mismatch_headers() -> dict[str, str]:
    return {"HX-Retarget": "#kw-uc-tab-panel", "HX-Reswap": "innerHTML"}


def _active_uc_tab(raw: str | None) -> str:
    candidate = (raw or "").strip().lower()
    return candidate if candidate in _UNIT_CAMPAIGN_TABS else "stock"


def _active_unit_tab(raw: str | None) -> str:
    candidate = (raw or "").strip().lower()
    return candidate if candidate in _UNIT_DETAIL_TABS else "settings"


def _non_blank_str(raw: Any) -> str | None:
    return raw if isinstance(raw, str) and raw.strip() else None


def _is_embedded(values: Mapping[str, Any]) -> bool:
    raw = values.get("embedded")
    if isinstance(raw, bool):
        return raw
    return isinstance(raw, str) and raw.strip().lower() in _TRUE_STRINGS


def _normalize_state_input(raw_state: Any) -> Any:
    return raw_state.strip().upper() if isinstance(raw_state, str) else raw_state


def _preserved_fields(data: Mapping[str, Any], keys: tuple[str, ...]) -> list[tuple[str, str]]:
    return [(key, str(data[key])) for key in keys if key in data and data[key] is not None]


def _duplicate_warning_response(
    exc: AppError,
    data: Mapping[str, Any],
    *,
    submit_url: str,
    error_target: str,
    submit_label: str,
    preserve_keys: tuple[str, ...],
    swap_target: str = "#kw-main-content",
) -> HttpResponse:
    return render_ui(
        "units/_duplicate_warning.html",
        status_code=409,
        cache_control=_NO_STORE,
        matches=exc.details.get("matches") or [],
        submit_url=submit_url,
        error_target=error_target,
        submit_label=submit_label,
        preserved_fields=_preserved_fields(data, preserve_keys),
        swap_target=swap_target,
    )


def _copy_non_blank_strings(payload: dict[str, Any], data: Mapping[str, Any], keys: tuple[str, ...]) -> None:
    for key in keys:
        if key not in data or data[key] is None:
            continue
        value = data[key]
        if not isinstance(value, str) or value.strip():
            payload[key] = value


def _unit_create_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "unitType": data.get("unitType"),
        "unitNumber": parse_int_field(data, "unitNumber", "unitNumber"),
        "city": data.get("city"),
        "state": _normalize_state_input(data.get("state")),
        "duplicateConfirmed": parse_bool_field(data, "duplicateConfirmed"),
    }
    _copy_non_blank_strings(payload, data, _OPTIONAL_CREATE_STRINGS)
    return payload


def _unit_update_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion"),
        "duplicateConfirmed": parse_bool_field(data, "duplicateConfirmed"),
    }
    if "unitNumber" in data:
        payload["unitNumber"] = parse_int_field(data, "unitNumber", "unitNumber")
    if "state" in data:
        payload["state"] = _normalize_state_input(data["state"])
    for key in _UNIT_PATCH_COPY_KEYS:
        if key in data:
            payload[key] = data[key]
    return payload


def _invite_create_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    raw_days = data.get("expiresInDays")
    if raw_days is None or (isinstance(raw_days, str) and not raw_days.strip()):
        return {}
    return {"expiresInDays": parse_int_field(data, "expiresInDays", "expiresInDays")}


def _payment_method_create_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    return {"displayName": data["displayName"] if "displayName" in data else data.get("name", "")}


def _payment_method_update_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion"),
    }
    if "displayName" in data:
        payload["displayName"] = data["displayName"]
    if "isActive" in data:
        payload["isActive"] = _parse_bool_field(data["isActive"], "isActive")
    return payload


def _unit_campaign_create_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "campaignName": data.get("campaignName"),
        "campaignYear": parse_int_field(data, "campaignYear", "campaignYear"),
        "catalogId": data.get("catalogId"),
    }


def _unit_campaign_update_payload(
    data: Mapping[str, Any], *, query_params: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    qp = query_params or {}
    version_source = data if "expectedVersion" in data else qp
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(version_source, "expectedVersion", "expectedVersion"),
    }
    if "campaignName" in data:
        payload["campaignName"] = data["campaignName"]
    if "campaignYear" in data:
        payload["campaignYear"] = parse_int_field(data, "campaignYear", "campaignYear")
    if "isActive" in data:
        payload["isActive"] = _parse_bool_field(data["isActive"], "isActive")
    idem = _non_blank_str(data.get("idempotencyKey")) or _non_blank_str(qp.get("idempotencyKey"))
    if idem is not None:
        payload["idempotencyKey"] = idem
    return payload


def _member_removal_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion"),
    }
    idem = _non_blank_str(data.get("idempotencyKey"))
    if idem is not None:
        payload["idempotencyKey"] = idem
    return payload


def _join_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "joinCode": data.get("joinCode"),
        "profileId": data.get("profileId"),
    }
    if "campaignId" in data and data["campaignId"] is not None:
        campaign_id = data["campaignId"]
        if not isinstance(campaign_id, str) or campaign_id.strip():
            payload["campaignId"] = campaign_id
    idem = _non_blank_str(data.get("idempotencyKey"))
    if idem is not None:
        payload["idempotencyKey"] = idem
    return payload


def _redeem_code(data: Mapping[str, Any]) -> Any:
    raw_code = data.get("inviteCode")
    return raw_code if isinstance(raw_code, str) and raw_code.strip() else data.get("code")


def _list_accessible_catalogs(caller_account_id: str) -> list[dict[str, Any]]:
    public_rows = query_all_items(
        tables.catalogs,
        {
            "IndexName": "isPublic-createdAt-index",
            "KeyConditionExpression": Key("isPublicStr").eq("true"),
        },
    )
    owned_rows = query_all_items(
        tables.catalogs,
        {
            "IndexName": "ownerAccountId-index",
            "KeyConditionExpression": Key("ownerAccountId").eq(caller_account_id),
        },
    )
    by_id: dict[str, dict[str, Any]] = {}
    for row in (*public_rows, *owned_rows):
        cid = row.get("catalogId")
        if not cid or row.get("isDeleted"):
            continue
        by_id.setdefault(str(cid), dict(row))
    return sorted(
        by_id.values(),
        key=lambda item: (
            0 if item.get("catalogType") == "ADMIN_MANAGED" else 1,
            str(item.get("catalogName", "")).casefold(),
            str(item["catalogId"]),
        ),
    )


def _index_html(req: HttpRequest) -> HttpResponse:
    from . import rest_units as ops

    units = parse_json_response(ops.list_units(child_request(req)))["units"]
    return render_ui(
        "units/index.html",
        cache_control=_NO_STORE,
        units=units,
        unit_types=ud.UNIT_TYPES,
        us_states=ud.US_STATES,
        split_defaults=_SPLIT_DEFAULT_LABELS,
        council_need_bases=_COUNCIL_NEED_BASIS_LABELS,
        default_timezone=ud.DEFAULT_UNIT_TIMEZONE,
        idempotency_key=str(uuid.uuid4()),
    )


def _split_payment_methods(
    payment_methods: Sequence[Mapping[str, Any]],
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    builtin = [pm for pm in payment_methods if pm.get("isBuiltIn")]
    custom = [pm for pm in payment_methods if not pm.get("isBuiltIn")]
    return builtin, custom


def _access_tab_context(req: HttpRequest) -> dict[str, Any]:
    from . import rest_units as ops

    admins_resp = parse_json_response(ops.list_unit_admins(child_request(req)))
    invites = parse_json_response(ops.list_unit_invites(child_request(req)))["invites"]
    return {
        "admins": admins_resp["admins"],
        "admin_count": admins_resp["adminCount"],
        "invites": invites,
        "caller_account_id": req.caller_account_id,
    }


def _campaigns_tab_context(req: HttpRequest) -> dict[str, Any]:
    from . import rest_units as ops

    assert req.caller_account_id is not None
    summaries = parse_json_response(ops.list_unit_campaigns(child_request(req)))["campaigns"]
    campaigns: list[dict[str, Any]] = []
    for summary in summaries:
        detail = parse_json_response(
            ops.get_unit_campaign(
                child_request(
                    req,
                    path_params={
                        **req.path_params,
                        "unitCampaignId": str(summary["unitCampaignId"]),
                    },
                )
            )
        )
        campaigns.append({**summary, "members": detail["members"]})
    return {
        "campaigns": campaigns,
        "catalogs": _list_accessible_catalogs(req.caller_account_id),
        "default_campaign_year": reference_now().year,
    }


def _unit_tab_specific_context(req: HttpRequest, tab: str, unit: Mapping[str, Any]) -> dict[str, Any]:
    if tab == "settings":
        return {
            "unit_types": ud.UNIT_TYPES,
            "us_states": ud.US_STATES,
            "split_defaults": _SPLIT_DEFAULT_LABELS,
            "council_need_bases": _COUNCIL_NEED_BASIS_LABELS,
        }
    if tab == "access":
        return _access_tab_context(req)
    if tab == "payments":
        builtin, custom = _split_payment_methods(unit["paymentMethods"])
        return {"builtin_payment_methods": builtin, "custom_payment_methods": custom}
    return _campaigns_tab_context(req)


def _load_unit_tab_context(req: HttpRequest, tab: str, **extra: Any) -> dict[str, Any]:
    from . import rest_units as ops

    unit = parse_json_response(ops.get_unit(child_request(req)))
    base: dict[str, Any] = {
        "settings_error": None,
        "payment_error": None,
        "campaign_error": None,
        "new_invite_code": None,
        "include_oob_header": False,
        "unit": unit,
        "format_date": _format_short_date,
        **_unit_tab_specific_context(req, tab, unit),
    }
    return {**base, **extra}


def _render_unit_tab(
    req: HttpRequest,
    tab: str,
    *,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
    **extra: Any,
) -> HttpResponse:
    template = _UNIT_TAB_TEMPLATES.get(tab)
    if template is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit detail tab not found")
    context = _load_unit_tab_context(req, tab, **extra)
    return render_ui(
        template,
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        **context,
    )


def _detail_shell_html(
    req: HttpRequest,
    *,
    active_tab: str,
    render_initial_tab: bool = True,
    status_code: int = 200,
) -> HttpResponse:
    context: dict[str, Any]
    if render_initial_tab:
        context = _load_unit_tab_context(req, active_tab)
    else:
        assert req.caller_account_id is not None
        meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
        context = {"unit": meta}
    return render_ui(
        "units/detail_shell.html",
        status_code=status_code,
        cache_control=_NO_STORE,
        active_tab=active_tab,
        active_tab_template=_UNIT_TAB_TEMPLATES[active_tab],
        render_initial_tab=render_initial_tab,
        **context,
    )


def _unit_not_found_html() -> HttpResponse:
    return render_ui(
        "units/not_found.html",
        status_code=404,
        cache_control=_NO_STORE,
        headers={
            "X-KW-Swap-404": "1",
            "HX-Retarget": "#kw-main-content",
            "HX-Reswap": "innerHTML",
        },
    )


def _is_unit_detail_context(req: HttpRequest, data: Mapping[str, Any]) -> bool:
    context = data.get("context", req.query_params.get("context"))
    return context == "unit_campaigns" or req.headers.get("hx-target") == _UNIT_DETAIL_PANEL_ID


def _active_custom_payment_methods(payment_methods: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [pm for pm in payment_methods if not pm.get("isBuiltIn") and pm.get("isActive")]


def _campaign_detail_html(
    req: HttpRequest,
    *,
    campaign_error: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
    include_oob_header: bool = False,
) -> HttpResponse:
    from . import rest_units as ops

    campaign = parse_json_response(ops.get_unit_campaign(child_request(req)))
    payment_methods = campaign["paymentMethods"]
    return render_ui(
        "units/campaign_detail.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        campaign=campaign,
        unit=campaign["unit"],
        members=campaign["members"],
        builtin_payment_methods=[pm for pm in payment_methods if pm.get("isBuiltIn")],
        active_custom_payment_methods=_active_custom_payment_methods(payment_methods),
        campaign_error=campaign_error,
        format_date=_format_short_date,
        include_oob_header=include_oob_header,
    )


def _load_uc_shell_context(req: HttpRequest) -> tuple[dict[str, Any], dict[str, Any]]:
    from . import unit_campaign_ops as uc_ops

    assert req.caller_account_id is not None
    meta, _ = unit_auth.verify_unit_admin(req.caller_account_id, req.path_params["unitId"])
    unit_pk = str(meta["unitId"])
    uc = uc_ops._load_uc_for_unit(unit_pk, req.path_params["unitCampaignId"])
    catalog_id = str(uc["catalogId"])
    unit_ctx = {
        "unitId": unit_pk,
        "displayName": str(meta.get("displayName", "")),
        "councilNeedBasis": str(meta.get("councilNeedBasis", "PHYSICAL_STOCK")),
    }
    campaign_ctx = {
        **uc_ops._format_uc_summary(uc),
        "catalogId": catalog_id,
        "catalogName": uc_ops._catalog_name(catalog_id),
    }
    return unit_ctx, campaign_ctx


def _campaign_shell_html(req: HttpRequest) -> HttpResponse:
    from . import unit_campaign_ops as ops

    unit_ctx, campaign_ctx = _load_uc_shell_context(req)
    active_tab = _active_uc_tab(req.query_params.get("tab"))
    show_we_owe = active_tab == "we-owe" or ops.unit_campaign_has_we_owe(str(campaign_ctx["unitCampaignId"]))
    return render_ui(
        "units/campaign_shell.html",
        cache_control=_NO_STORE,
        campaign=campaign_ctx,
        unit=unit_ctx,
        active_tab=active_tab,
        show_we_owe=show_we_owe,
    )


def _join_html(
    req: HttpRequest,
    *,
    initial_code: str = "",
    preview: Mapping[str, Any] | None = None,
    preview_error: str | None = None,
    joined_membership: Mapping[str, Any] | None = None,
    embedded: bool = False,
) -> HttpResponse:
    from . import rest_units as ops

    memberships = (
        [] if embedded else parse_json_response(ops.list_my_unit_memberships(child_request(req)))["memberships"]
    )
    return render_ui(
        "units/join.html",
        cache_control=_NO_STORE,
        memberships=memberships,
        initial_code=initial_code,
        preview=preview,
        preview_error=preview_error,
        joined_membership=joined_membership,
        embedded=embedded,
        idempotency_key=str(uuid.uuid4()),
        format_date=_format_short_date,
    )


def _classify_removed_membership(membership: Mapping[str, Any], has_stored_campaign: bool) -> dict[str, Any]:
    if not membership.get("campaignExists", True):
        return {
            "joinMode": "BLOCKED",
            "isRejoin": False,
            "lockedCampaignId": "",
            "campaignAvailable": False,
            "membershipStatus": "REMOVED_MISSING",
            "statusLabel": " (Original campaign deleted — cannot rejoin)",
        }
    if not membership.get("catalogMatches", True):
        return {
            "joinMode": "BLOCKED",
            "isRejoin": False,
            "lockedCampaignId": "",
            "campaignAvailable": False,
            "membershipStatus": "REMOVED_MISMATCH",
            "statusLabel": " (Original campaign changed catalog — cannot rejoin)",
        }
    available = bool(membership.get("campaignAvailable", True)) and has_stored_campaign
    if not available:
        return {
            "joinMode": "BLOCKED",
            "isRejoin": False,
            "lockedCampaignId": "",
            "campaignAvailable": False,
            "membershipStatus": "REMOVED_ELSEWHERE",
            "statusLabel": " (Original campaign joined to another Unit Campaign — cannot rejoin)",
        }
    return {
        "joinMode": "REJOIN",
        "isRejoin": True,
        "lockedCampaignId": str(membership["campaignId"]),
        "campaignAvailable": True,
        "membershipStatus": "REMOVED",
        "statusLabel": " (Previously joined — will reactivate)",
    }


def _decorate_existing_membership(membership: Mapping[str, Any], matching_ids: set[str]) -> dict[str, Any]:
    campaign_id = str(membership["campaignId"])
    has_stored_campaign = campaign_id in matching_ids
    status = str(membership["status"])
    if status == "REMOVED":
        return _classify_removed_membership(membership, has_stored_campaign)
    return {
        "joinMode": "ACTIVE",
        "isRejoin": False,
        "lockedCampaignId": campaign_id if has_stored_campaign else "",
        "campaignAvailable": has_stored_campaign,
        "membershipStatus": status,
        "statusLabel": " (Already joined)" if status == "ACTIVE" else "",
    }


def _decorate_eligible_profile(ep: Mapping[str, Any]) -> dict[str, Any]:
    membership = ep.get("existingMembership")
    if not isinstance(membership, Mapping):
        return {
            **dict(ep),
            "joinMode": "NEW",
            "isRejoin": False,
            "lockedCampaignId": "",
            "campaignAvailable": True,
            "membershipStatus": "",
            "statusLabel": "",
        }
    matching_ids = {str(c["campaignId"]) for c in ep.get("matchingCampaigns") or []}
    return {**dict(ep), **_decorate_existing_membership(membership, matching_ids)}


def _decorate_join_preview(preview: Mapping[str, Any]) -> dict[str, Any]:
    profiles = [_decorate_eligible_profile(ep) for ep in preview.get("eligibleProfiles") or []]
    return {
        **dict(preview),
        "eligibleProfiles": profiles,
    }


def _load_join_preview(req: HttpRequest, code: str, *, catch_invalid: bool) -> tuple[dict[str, Any] | None, str | None]:
    from . import rest_units as ops

    try:
        preview = parse_json_response(ops.get_join_preview(child_request(req, path_params={"joinCode": code})))
    except AppError as exc:
        if exc.error_code == ErrorCode.NOT_FOUND or (catch_invalid and exc.error_code == ErrorCode.INVALID_INPUT):
            return None, exc.message
        raise
    return _decorate_join_preview(preview), None


def register_ui_routes(router: Router) -> None:
    from . import rest_units as ops

    @router.route("GET", "/api/ui/units", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_list_units(req: HttpRequest) -> HttpResponse:
        return _index_html(req)

    @router.route("POST", "/api/ui/units", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_create_unit(req: HttpRequest) -> HttpResponse:
        data = parse_request_data(req)
        try:
            ops.create_unit(child_request(req, body=_unit_create_payload(data)))
        except AppError as exc:
            if _is_duplicate_unit_conflict(exc):
                return _duplicate_warning_response(
                    exc,
                    data,
                    submit_url="/api/ui/units",
                    error_target="#kw-create-unit-error",
                    submit_label="Create Separate Unit Anyway",
                    preserve_keys=_CREATE_PRESERVE_KEYS,
                )
            raise
        return with_toast(_index_html(req), "Unit created")

    @router.route("POST", "/api/ui/units/invites/redeem", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_redeem_unit_invite(req: HttpRequest) -> HttpResponse:
        code = _redeem_code(parse_request_data(req))
        try:
            redeemed = parse_json_response(ops.redeem_unit_invite(child_request(req, body={"inviteCode": code})))
        except AppError as exc:
            if exc.error_code == ErrorCode.NOT_FOUND:
                raise AppError(ErrorCode.INVALID_INPUT, exc.message) from exc
            raise
        response = render_ui(
            "units/redeem_success.html",
            cache_control=_NO_STORE,
            unit_id=redeemed["unitId"],
            display_name=redeemed["displayName"],
            already_admin=bool(redeemed.get("alreadyAdmin")),
        )
        return with_toast(response, "Unit Admin invite accepted")

    @router.route("GET", "/api/ui/units/join", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_join_page(req: HttpRequest) -> HttpResponse:
        initial_code = (req.query_params.get("code") or req.query_params.get("joinCode") or "").strip()
        embedded = _is_embedded(req.query_params)
        preview: dict[str, Any] | None = None
        preview_error: str | None = None
        if initial_code:
            preview, preview_error = _load_join_preview(req, initial_code, catch_invalid=True)
        return _join_html(
            req, initial_code=initial_code, preview=preview, preview_error=preview_error, embedded=embedded
        )

    @router.route("GET", "/api/ui/units/join/preview", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_join_preview(req: HttpRequest) -> HttpResponse:
        code = (req.query_params.get("joinCode") or req.query_params.get("code") or "").strip()
        preview, preview_error = _load_join_preview(req, code, catch_invalid=False)
        status_code = 404 if preview_error is not None else 200
        return render_ui(
            "units/_join_preview.html",
            status_code=status_code,
            cache_control=_NO_STORE,
            preview=preview,
            preview_error=preview_error,
            embedded=_is_embedded(req.query_params),
            idempotency_key=str(uuid.uuid4()),
        )

    @router.route("POST", "/api/ui/units/join", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_join_submit(req: HttpRequest) -> HttpResponse:
        data = {**req.query_params, **parse_request_data(req)}
        joined = parse_json_response(ops.join_unit_campaign(child_request(req, body=_join_payload(data))))
        return with_toast(
            _join_html(
                req,
                initial_code=str(data.get("joinCode") or ""),
                joined_membership=joined,
                embedded=_is_embedded(data),
            ),
            "Joined Unit Campaign",
        )

    @router.route("GET", "/api/ui/units/{unitId}/shell", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_get_unit_shell(req: HttpRequest) -> HttpResponse:
        try:
            return _detail_shell_html(
                req,
                active_tab=_active_unit_tab(req.query_params.get("tab")),
                render_initial_tab=False,
            )
        except AppError as exc:
            if exc.error_code != ErrorCode.NOT_FOUND:
                raise
            return _unit_not_found_html()

    @router.route("GET", "/api/ui/units/{unitId}/tab/{tab}", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_get_unit_tab(req: HttpRequest) -> HttpResponse:
        try:
            return _render_unit_tab(req, req.path_params["tab"])
        except AppError as exc:
            if exc.error_code != ErrorCode.NOT_FOUND:
                raise
            return _unit_not_found_html()

    @router.route("GET", "/api/ui/units/{unitId}", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_get_unit(req: HttpRequest) -> HttpResponse:
        try:
            return _detail_shell_html(
                req,
                active_tab=_active_unit_tab(req.query_params.get("tab")),
                render_initial_tab=True,
            )
        except AppError as exc:
            if exc.error_code != ErrorCode.NOT_FOUND:
                raise
            return _unit_not_found_html()

    @router.route("POST", "/api/ui/units/{unitId}", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_update_unit(req: HttpRequest) -> HttpResponse:
        _verify_ui_unit_admin(req)
        data = parse_request_data(req)
        try:
            ops.update_unit(child_request(req, body=_unit_update_payload(data)))
        except AppError as exc:
            if _is_duplicate_unit_conflict(exc):
                unit_path = strip_prefix(req.path_params["unitId"])
                return _duplicate_warning_response(
                    exc,
                    data,
                    submit_url=f"/api/ui/units/{unit_path}",
                    error_target="#kw-unit-settings-error",
                    submit_label="Save Changes Anyway",
                    preserve_keys=_UPDATE_PRESERVE_KEYS,
                    swap_target=_UNIT_DETAIL_TAB_PANEL_TARGET,
                )
            if _is_version_mismatch(exc):
                return _render_unit_tab(
                    req,
                    "settings",
                    settings_error="This Unit was updated elsewhere. The view has been refreshed — please try again.",
                    status_code=409,
                    extra_headers=_version_mismatch_headers(),
                    include_oob_header=True,
                )
            raise
        return with_toast(_render_unit_tab(req, "settings", include_oob_header=True), "Unit updated")

    @router.route(
        "DELETE",
        "/api/ui/units/{unitId}/admins/{accountId}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_revoke_unit_admin(req: HttpRequest) -> HttpResponse:
        _verify_ui_unit_admin(req)
        ops.revoke_unit_admin(child_request(req))
        target_id = strip_prefix(req.path_params["accountId"])
        caller_id = strip_prefix(str(req.caller_account_id))
        if target_id == caller_id:
            return hx_navigate_response("/units", toast="You removed your Unit Admin access.", replace=True)
        return with_toast(_render_unit_tab(req, "access"), "Unit Admin removed")

    @router.route("POST", "/api/ui/units/{unitId}/invites", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_create_unit_invite(req: HttpRequest) -> HttpResponse:
        _verify_ui_unit_admin(req)
        created = parse_json_response(
            ops.create_unit_invite(child_request(req, body=_invite_create_payload(parse_request_data(req))))
        )
        return with_toast(
            _render_unit_tab(req, "access", new_invite_code=str(created["inviteCode"])),
            "Unit Admin invite created",
        )

    @router.route(
        "DELETE",
        "/api/ui/units/{unitId}/invites/{inviteCode}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_revoke_unit_invite(req: HttpRequest) -> HttpResponse:
        _verify_ui_unit_admin(req)
        ops.revoke_unit_invite(child_request(req))
        return with_toast(_render_unit_tab(req, "access"), "Invite revoked")

    @router.route(
        "POST", "/api/ui/units/{unitId}/payment-methods", auth="cognito", require_mfa=False, cache_control=_NO_STORE
    )
    def ui_create_unit_payment_method(req: HttpRequest) -> HttpResponse:
        _verify_ui_unit_admin(req)
        ops.create_unit_payment_method(child_request(req, body=_payment_method_create_payload(parse_request_data(req))))
        return with_toast(_render_unit_tab(req, "payments"), "Payment method added")

    @router.route(
        "POST",
        "/api/ui/units/{unitId}/payment-methods/{paymentMethodId}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_update_unit_payment_method(req: HttpRequest) -> HttpResponse:
        _verify_ui_unit_admin(req)
        try:
            ops.update_unit_payment_method(
                child_request(req, body=_payment_method_update_payload(parse_request_data(req)))
            )
        except AppError as exc:
            if _is_version_mismatch(exc):
                return _render_unit_tab(
                    req,
                    "payments",
                    payment_error="This payment method was updated elsewhere. The view has been refreshed — please try again.",
                    status_code=409,
                    extra_headers=_version_mismatch_headers(),
                )
            raise
        return with_toast(_render_unit_tab(req, "payments"), "Payment method updated")

    @router.route(
        "DELETE",
        "/api/ui/units/{unitId}/payment-methods/{paymentMethodId}/qr",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_delete_unit_qr(req: HttpRequest) -> HttpResponse:
        _verify_ui_unit_admin(req)
        try:
            ops.delete_unit_qr(child_request(req, query_params=req.query_params))
        except AppError as exc:
            if _is_version_mismatch(exc):
                return _render_unit_tab(
                    req,
                    "payments",
                    payment_error="This payment method was updated elsewhere. The view has been refreshed — please try again.",
                    status_code=409,
                    extra_headers=_version_mismatch_headers(),
                )
            raise
        return with_toast(_render_unit_tab(req, "payments"), "QR code removed")

    @router.route(
        "POST", "/api/ui/units/{unitId}/campaigns", auth="cognito", require_mfa=False, cache_control=_NO_STORE
    )
    def ui_create_unit_campaign(req: HttpRequest) -> HttpResponse:
        _verify_ui_unit_admin(req)
        ops.create_unit_campaign(child_request(req, body=_unit_campaign_create_payload(parse_request_data(req))))
        return with_toast(_render_unit_tab(req, "campaigns"), "Unit Campaign created")

    @router.route(
        "GET",
        "/api/ui/units/{unitId}/campaigns/{unitCampaignId}/shell",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_get_unit_campaign_shell(req: HttpRequest) -> HttpResponse:
        return _campaign_shell_html(req)

    @router.route(
        "GET",
        "/api/ui/units/{unitId}/campaigns/{unitCampaignId}/credits",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_get_unit_campaign_credits(req: HttpRequest) -> HttpResponse:
        from . import rest_units as ops

        credits = parse_json_response(ops.get_unit_campaign_credits(child_request(req)))
        return render_ui(
            "units/scout_credits.html",
            cache_control=_NO_STORE,
            scouts=credits["scouts"],
            total_approved_cents=credits["totalApprovedAmountCents"],
            unit_timezone=credits["unitTimezone"],
        )

    @router.route(
        "GET",
        "/api/ui/units/{unitId}/campaigns/{unitCampaignId}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_get_unit_campaign(req: HttpRequest) -> HttpResponse:
        return _campaign_detail_html(req, include_oob_header=True)

    @router.route(
        "POST",
        "/api/ui/units/{unitId}/campaigns/{unitCampaignId}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_update_unit_campaign(req: HttpRequest) -> HttpResponse:
        _verify_ui_unit_admin(req)
        data = parse_request_data(req)
        on_unit_detail = _is_unit_detail_context(req, data)
        try:
            ops.update_unit_campaign(
                child_request(
                    req,
                    body=_unit_campaign_update_payload(data, query_params=req.query_params),
                )
            )
        except AppError as exc:
            if _is_version_mismatch(exc):
                if on_unit_detail:
                    return _render_unit_tab(
                        req,
                        "campaigns",
                        campaign_error="This Unit Campaign was updated elsewhere. The view has been refreshed — please try again.",
                        status_code=409,
                        extra_headers=_version_mismatch_headers(),
                    )
                return _campaign_detail_html(
                    req,
                    campaign_error="This Unit Campaign was updated elsewhere. The view has been refreshed — please try again.",
                    status_code=409,
                    extra_headers=_uc_version_mismatch_headers(),
                    include_oob_header=True,
                )
            raise
        if on_unit_detail:
            return with_toast(_render_unit_tab(req, "campaigns"), "Unit Campaign updated")
        return with_toast(_campaign_detail_html(req, include_oob_header=True), "Unit Campaign updated")

    @router.route(
        "DELETE",
        "/api/ui/units/{unitId}/campaigns/{unitCampaignId}/members/{profileId}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_remove_unit_campaign_member(req: HttpRequest) -> HttpResponse:
        _verify_ui_unit_admin(req)
        data = {**req.query_params, **parse_request_data(req)}
        on_unit_detail = _is_unit_detail_context(req, data)
        try:
            ops.remove_unit_campaign_member(child_request(req, body=_member_removal_payload(data)))
        except AppError as exc:
            if on_unit_detail and exc.error_code == ErrorCode.CONFLICT:
                return render_ui(
                    "partials/validation_alert.html",
                    status_code=409,
                    cache_control=_NO_STORE,
                    message=exc.message,
                    code=exc.error_code,
                    details=exc.details,
                )
            raise
        if on_unit_detail:
            return with_toast(_render_unit_tab(req, "campaigns"), "Scout removed from roster")
        return with_toast(_campaign_detail_html(req, include_oob_header=True), "Scout removed from roster")
