# cspell:ignore reswap retarget
from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from boto3.dynamodb.conditions import Key

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import units as ud
    from src.utils import unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.pagination import query_all_items
    from src.utils.ui_helpers import (
        format_iso_date,
        parse_checkbox,
        parse_json_response,
        parse_request_data,
        reference_now,
        render_ui,
        toast_oob_html,
    )
else:  # pragma: no cover
    try:
        from domain import units as ud
        from utils import unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.pagination import query_all_items
        from utils.ui_helpers import (
            format_iso_date,
            parse_checkbox,
            parse_json_response,
            parse_request_data,
            reference_now,
            render_ui,
            toast_oob_html,
        )
    except ModuleNotFoundError:
        from ..domain import units as ud
        from ..utils import unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.pagination import query_all_items
        from ..utils.ui_helpers import (
            format_iso_date,
            parse_checkbox,
            parse_json_response,
            parse_request_data,
            reference_now,
            render_ui,
            toast_oob_html,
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
_UNIT_CAMPAIGN_TABS: tuple[str, ...] = ("overview", "inventory", "fulfillment")
_BOOL_STRINGS: dict[str, bool] = {"true": True, "false": False}


def _child_request(
    req: HttpRequest,
    *,
    body: Mapping[str, Any] | None = None,
    query: Mapping[str, str] | None = None,
    path_params: Mapping[str, str] | None = None,
) -> HttpRequest:
    return replace(
        req,
        json_body=dict(body) if body is not None else None,
        body_raw="",
        query_params=dict(query) if query is not None else {},
        path_params=dict(path_params) if path_params is not None else req.path_params,
    )


def _with_toast(response: HttpResponse, message: str) -> HttpResponse:
    response.body += toast_oob_html(message)
    return response


def _format_short_date(raw: Any) -> str:
    return format_iso_date(raw, style="short") if isinstance(raw, str) else ""


def _parse_int_field(raw: Any, label: str) -> int:
    # bool subclasses int in Python, so reject it explicitly.
    if isinstance(raw, bool):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return int(raw.strip())
        except ValueError:
            pass
    raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")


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
    return {"HX-Retarget": "#kw-main-content", "HX-Reswap": "innerHTML"}


def _uc_version_mismatch_headers() -> dict[str, str]:
    return {"HX-Retarget": "#kw-uc-tab-panel", "HX-Reswap": "innerHTML"}


def _active_uc_tab(raw: str | None) -> str:
    candidate = (raw or "").strip().lower()
    return candidate if candidate in _UNIT_CAMPAIGN_TABS else "overview"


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
        "unitNumber": _parse_int_field(data.get("unitNumber"), "unitNumber"),
        "city": data.get("city"),
        "state": _normalize_state_input(data.get("state")),
        "duplicateConfirmed": parse_checkbox(data.get("duplicateConfirmed")),
    }
    _copy_non_blank_strings(payload, data, _OPTIONAL_CREATE_STRINGS)
    return payload


def _unit_update_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "expectedVersion": _parse_int_field(data.get("expectedVersion"), "expectedVersion"),
        "duplicateConfirmed": parse_checkbox(data.get("duplicateConfirmed")),
    }
    if "unitNumber" in data:
        payload["unitNumber"] = _parse_int_field(data["unitNumber"], "unitNumber")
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
    return {"expiresInDays": _parse_int_field(raw_days, "expiresInDays")}


def _payment_method_create_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    return {"displayName": data["displayName"] if "displayName" in data else data.get("name", "")}


def _payment_method_update_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "expectedVersion": _parse_int_field(data.get("expectedVersion"), "expectedVersion"),
    }
    if "displayName" in data:
        payload["displayName"] = data["displayName"]
    if "isActive" in data:
        payload["isActive"] = _parse_bool_field(data["isActive"], "isActive")
    return payload


def _unit_campaign_create_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "campaignName": data.get("campaignName"),
        "campaignYear": _parse_int_field(data.get("campaignYear"), "campaignYear"),
        "catalogId": data.get("catalogId"),
    }


def _unit_campaign_update_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "expectedVersion": _parse_int_field(data.get("expectedVersion"), "expectedVersion"),
    }
    if "campaignName" in data:
        payload["campaignName"] = data["campaignName"]
    if "campaignYear" in data:
        payload["campaignYear"] = _parse_int_field(data["campaignYear"], "campaignYear")
    if "isActive" in data:
        payload["isActive"] = _parse_bool_field(data["isActive"], "isActive")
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

    units = parse_json_response(ops.list_units(_child_request(req)))["units"]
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


def _detail_html(
    req: HttpRequest,
    *,
    new_invite_code: str | None = None,
    settings_error: str | None = None,
    payment_error: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    from . import rest_units as ops

    assert req.caller_account_id is not None
    unit = parse_json_response(ops.get_unit(_child_request(req)))
    admins_resp = parse_json_response(ops.list_unit_admins(_child_request(req)))
    invites = parse_json_response(ops.list_unit_invites(_child_request(req)))["invites"]
    campaigns = parse_json_response(ops.list_unit_campaigns(_child_request(req)))["campaigns"]
    payment_methods = unit["paymentMethods"]
    return render_ui(
        "units/detail.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit=unit,
        admins=admins_resp["admins"],
        admin_count=admins_resp["adminCount"],
        invites=invites,
        campaigns=campaigns,
        builtin_payment_methods=[pm for pm in payment_methods if pm.get("isBuiltIn")],
        custom_payment_methods=[pm for pm in payment_methods if not pm.get("isBuiltIn")],
        catalogs=_list_accessible_catalogs(req.caller_account_id),
        caller_account_id=req.caller_account_id,
        new_invite_code=new_invite_code,
        settings_error=settings_error,
        payment_error=payment_error,
        unit_types=ud.UNIT_TYPES,
        us_states=ud.US_STATES,
        split_defaults=_SPLIT_DEFAULT_LABELS,
        council_need_bases=_COUNCIL_NEED_BASIS_LABELS,
        default_campaign_year=reference_now().year,
        format_date=_format_short_date,
    )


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

    campaign = parse_json_response(ops.get_unit_campaign(_child_request(req)))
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
    unit_ctx = {"unitId": unit_pk, "displayName": str(meta.get("displayName", ""))}
    campaign_ctx = {
        **uc_ops._format_uc_summary(uc),
        "catalogId": catalog_id,
        "catalogName": uc_ops._catalog_name(catalog_id),
    }
    return unit_ctx, campaign_ctx


def _campaign_shell_html(req: HttpRequest) -> HttpResponse:
    unit_ctx, campaign_ctx = _load_uc_shell_context(req)
    return render_ui(
        "units/campaign_shell.html",
        cache_control=_NO_STORE,
        campaign=campaign_ctx,
        unit=unit_ctx,
        active_tab=_active_uc_tab(req.query_params.get("tab")),
    )


def _join_html(
    req: HttpRequest,
    *,
    initial_code: str = "",
    preview: Mapping[str, Any] | None = None,
    preview_error: str | None = None,
    joined_membership: Mapping[str, Any] | None = None,
) -> HttpResponse:
    from . import rest_units as ops

    memberships = parse_json_response(ops.list_my_unit_memberships(_child_request(req)))["memberships"]
    return render_ui(
        "units/join.html",
        cache_control=_NO_STORE,
        memberships=memberships,
        initial_code=initial_code,
        preview=preview,
        preview_error=preview_error,
        joined_membership=joined_membership,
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
        "hasSelectableProfiles": any(ep["joinMode"] != "BLOCKED" for ep in profiles),
    }


def _load_join_preview(req: HttpRequest, code: str, *, catch_invalid: bool) -> tuple[dict[str, Any] | None, str | None]:
    from . import rest_units as ops

    try:
        preview = parse_json_response(ops.get_join_preview(_child_request(req, path_params={"joinCode": code})))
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
            ops.create_unit(_child_request(req, body=_unit_create_payload(data)))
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
        return _with_toast(_index_html(req), "Unit created")

    @router.route("POST", "/api/ui/units/invites/redeem", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_redeem_unit_invite(req: HttpRequest) -> HttpResponse:
        code = _redeem_code(parse_request_data(req))
        try:
            redeemed = parse_json_response(ops.redeem_unit_invite(_child_request(req, body={"inviteCode": code})))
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
        return _with_toast(response, "Unit Admin invite accepted")

    @router.route("GET", "/api/ui/units/join", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_join_page(req: HttpRequest) -> HttpResponse:
        initial_code = req.query_params.get("code", "").strip()
        preview: dict[str, Any] | None = None
        preview_error: str | None = None
        if initial_code:
            preview, preview_error = _load_join_preview(req, initial_code, catch_invalid=True)
        return _join_html(req, initial_code=initial_code, preview=preview, preview_error=preview_error)

    @router.route("GET", "/api/ui/units/join/preview", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_join_preview(req: HttpRequest) -> HttpResponse:
        code = req.query_params.get("joinCode", "").strip()
        preview, preview_error = _load_join_preview(req, code, catch_invalid=False)
        status_code = 404 if preview_error is not None else 200
        return render_ui(
            "units/_join_preview.html",
            status_code=status_code,
            cache_control=_NO_STORE,
            preview=preview,
            preview_error=preview_error,
        )

    @router.route("POST", "/api/ui/units/join", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_join_submit(req: HttpRequest) -> HttpResponse:
        joined = parse_json_response(
            ops.join_unit_campaign(_child_request(req, body=_join_payload(parse_request_data(req))))
        )
        return _with_toast(_join_html(req, joined_membership=joined), "Joined Unit Campaign")

    @router.route("GET", "/api/ui/units/{unitId}", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_get_unit(req: HttpRequest) -> HttpResponse:
        return _detail_html(req)

    @router.route("POST", "/api/ui/units/{unitId}", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_update_unit(req: HttpRequest) -> HttpResponse:
        data = parse_request_data(req)
        try:
            ops.update_unit(_child_request(req, body=_unit_update_payload(data)))
        except AppError as exc:
            if _is_duplicate_unit_conflict(exc):
                unit_path = quote(req.path_params["unitId"], safe="")
                return _duplicate_warning_response(
                    exc,
                    data,
                    submit_url=f"/api/ui/units/{unit_path}",
                    error_target="#kw-unit-settings-error",
                    submit_label="Save Changes Anyway",
                    preserve_keys=_UPDATE_PRESERVE_KEYS,
                )
            if _is_version_mismatch(exc):
                return _detail_html(
                    req,
                    settings_error="This Unit was updated elsewhere. The view has been refreshed — please try again.",
                    status_code=409,
                    extra_headers=_version_mismatch_headers(),
                )
            raise
        return _with_toast(_detail_html(req), "Unit updated")

    @router.route(
        "DELETE",
        "/api/ui/units/{unitId}/admins/{accountId}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_revoke_unit_admin(req: HttpRequest) -> HttpResponse:
        ops.revoke_unit_admin(_child_request(req))
        return _with_toast(_detail_html(req), "Unit Admin removed")

    @router.route("POST", "/api/ui/units/{unitId}/invites", auth="cognito", require_mfa=False, cache_control=_NO_STORE)
    def ui_create_unit_invite(req: HttpRequest) -> HttpResponse:
        created = parse_json_response(
            ops.create_unit_invite(_child_request(req, body=_invite_create_payload(parse_request_data(req))))
        )
        return _with_toast(_detail_html(req, new_invite_code=str(created["inviteCode"])), "Unit Admin invite created")

    @router.route(
        "DELETE",
        "/api/ui/units/{unitId}/invites/{inviteCode}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_revoke_unit_invite(req: HttpRequest) -> HttpResponse:
        ops.revoke_unit_invite(_child_request(req))
        return _with_toast(_detail_html(req), "Invite revoked")

    @router.route(
        "POST", "/api/ui/units/{unitId}/payment-methods", auth="cognito", require_mfa=False, cache_control=_NO_STORE
    )
    def ui_create_unit_payment_method(req: HttpRequest) -> HttpResponse:
        ops.create_unit_payment_method(
            _child_request(req, body=_payment_method_create_payload(parse_request_data(req)))
        )
        return _with_toast(_detail_html(req), "Payment method added")

    @router.route(
        "POST",
        "/api/ui/units/{unitId}/payment-methods/{paymentMethodId}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_update_unit_payment_method(req: HttpRequest) -> HttpResponse:
        try:
            ops.update_unit_payment_method(
                _child_request(req, body=_payment_method_update_payload(parse_request_data(req)))
            )
        except AppError as exc:
            if _is_version_mismatch(exc):
                return _detail_html(
                    req,
                    payment_error="This payment method was updated elsewhere. The view has been refreshed — please try again.",
                    status_code=409,
                    extra_headers=_version_mismatch_headers(),
                )
            raise
        return _with_toast(_detail_html(req), "Payment method updated")

    @router.route(
        "DELETE",
        "/api/ui/units/{unitId}/payment-methods/{paymentMethodId}/qr",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_delete_unit_qr(req: HttpRequest) -> HttpResponse:
        try:
            ops.delete_unit_qr(_child_request(req, query=req.query_params))
        except AppError as exc:
            if _is_version_mismatch(exc):
                return _detail_html(
                    req,
                    payment_error="This payment method was updated elsewhere. The view has been refreshed — please try again.",
                    status_code=409,
                    extra_headers=_version_mismatch_headers(),
                )
            raise
        return _with_toast(_detail_html(req), "QR code removed")

    @router.route(
        "POST", "/api/ui/units/{unitId}/campaigns", auth="cognito", require_mfa=False, cache_control=_NO_STORE
    )
    def ui_create_unit_campaign(req: HttpRequest) -> HttpResponse:
        ops.create_unit_campaign(_child_request(req, body=_unit_campaign_create_payload(parse_request_data(req))))
        return _with_toast(_detail_html(req), "Unit Campaign created")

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
        "/api/ui/units/{unitId}/campaigns/{unitCampaignId}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_get_unit_campaign(req: HttpRequest) -> HttpResponse:
        return _campaign_detail_html(req)

    @router.route(
        "POST",
        "/api/ui/units/{unitId}/campaigns/{unitCampaignId}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_update_unit_campaign(req: HttpRequest) -> HttpResponse:
        try:
            ops.update_unit_campaign(_child_request(req, body=_unit_campaign_update_payload(parse_request_data(req))))
        except AppError as exc:
            if _is_version_mismatch(exc):
                return _campaign_detail_html(
                    req,
                    campaign_error="This Unit Campaign was updated elsewhere. The view has been refreshed — please try again.",
                    status_code=409,
                    extra_headers=_uc_version_mismatch_headers(),
                    include_oob_header=True,
                )
            raise
        return _with_toast(_campaign_detail_html(req, include_oob_header=True), "Unit Campaign updated")

    @router.route(
        "DELETE",
        "/api/ui/units/{unitId}/campaigns/{unitCampaignId}/members/{profileId}",
        auth="cognito",
        require_mfa=False,
        cache_control=_NO_STORE,
    )
    def ui_remove_unit_campaign_member(req: HttpRequest) -> HttpResponse:
        ops.remove_unit_campaign_member(_child_request(req))
        return _with_toast(_campaign_detail_html(req), "Scout removed from roster")
