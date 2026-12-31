from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

from . import show_sell_common as common

if TYPE_CHECKING:  # pragma: no cover
    from src.storage import unit_ledger as ledger
    from src.utils import auth, ids, unit_auth
    from src.utils.dynamodb import batch_get_chunked, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, html_response
    from src.utils.jinja import url_id
    from src.utils.pagination import query_all_items
    from src.utils.ui_helpers import render_ui
else:  # pragma: no cover
    try:
        from storage import unit_ledger as ledger
        from utils import auth, ids, unit_auth
        from utils.dynamodb import batch_get_chunked, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, html_response
        from utils.jinja import url_id
        from utils.pagination import query_all_items
        from utils.ui_helpers import render_ui
    except ModuleNotFoundError:
        from ..storage import unit_ledger as ledger
        from ..utils import auth, ids, unit_auth
        from ..utils.dynamodb import batch_get_chunked, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, html_response
        from ..utils.jinja import url_id
        from ..utils.pagination import query_all_items
        from ..utils.ui_helpers import render_ui

_NO_STORE = "no-store"
_EVENT_STATUS_CLASSES = {
    "SCHEDULED": "scheduled",
    "ACTIVE": "active",
    "ENDED": "ended",
    "FINALIZED": "finalized",
    "REOPENED": "reopened",
    "CANCELLED": "cancelled",
}


def _shell_unit_and_campaign(meta: Mapping[str, Any], uc: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    catalog = ledger.load_catalog(str(uc["catalogId"]))
    unit_ctx = {
        "unitId": str(meta["unitId"]),
        "displayName": str(meta.get("displayName", "")),
        "timezone": str(meta.get("timezone", "UTC")),
    }
    campaign_ctx = {
        "unitCampaignId": str(uc["unitCampaignId"]),
        "campaignName": str(uc.get("campaignName", "")),
        "campaignYear": uc.get("campaignYear", ""),
        "catalogName": str(catalog.get("catalogName", "")),
        "isActive": uc.get("isActive", True) is not False,
    }
    return unit_ctx, campaign_ctx


def _unit_campaign_reports_ui(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = unit_auth.verify_unit_campaign_admin(caller_id, req.path_params["unitCampaignId"])
    unit_ctx, campaign_ctx = _shell_unit_and_campaign(meta, uc)
    return render_ui(
        "datasets/unit_campaign_reports.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=campaign_ctx,
        unit_campaign_id=str(uc["unitCampaignId"]),
        unit_id=str(meta["unitId"]),
        council_need_basis=_council_basis(meta),
    )


def _council_basis(meta: Mapping[str, Any]) -> str:
    raw = meta.get("councilNeedBasis")
    return str(raw) if raw else "PHYSICAL_STOCK"


def _valid_version_param(raw: str | None) -> str:
    cleaned = raw.strip() if isinstance(raw, str) else ""
    return cleaned if cleaned.isascii() and cleaned.isdigit() and int(cleaned) >= 1 else ""


def _show_and_sell_report_ui(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    common.assert_event_matches_route_scope(
        event, req.query_params.get("unitId"), req.query_params.get("unitCampaignId")
    )
    unit_ctx, campaign_ctx = _shell_unit_and_campaign(meta, uc)
    event_ctx = common.format_event(event)
    status_class = _EVENT_STATUS_CLASSES.get(str(event_ctx["status"]), "default")
    common.enrich_event_header(event_ctx, unit_ctx["timezone"], status_class=status_class)
    return render_ui(
        "datasets/show_and_sell_report.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=campaign_ctx,
        event=event_ctx,
        show_and_sell_id=str(event["showAndSellId"]),
        unit_campaign_id=str(uc["unitCampaignId"]),
        finalization_version=_valid_version_param(req.query_params.get("version")),
    )


_HUB_MODES = frozenset({"unit", "scout"})
_PROFILE_LEVEL_RANK = {"": 0, "READ": 1, "WRITE": 2, "OWNER": 3}
_HUB_NOT_FOUND_HTML = (
    '<div class="kw-stack kw-stack--lg" id="kw-campaign-reports-not-found">'
    '<div class="kw-card kw-paper--padded kw-stack">'
    "<h1>Campaign Report Not Found</h1>"
    "<p>This report could not be found or you no longer have access to it.</p>"
    '<a class="kw-btn kw-btn--primary" href="/campaign-reports" data-nav="/campaign-reports">'
    "Back to Campaign Reports</a>"
    "</div></div>"
)


def _opt_str(raw: Any) -> str:
    return raw.strip() if isinstance(raw, str) else ""


def _uc_sort_key(uc: Mapping[str, Any]) -> tuple[int, str, str]:
    return (
        -ledger.as_int(uc.get("campaignYear")),
        _opt_str(uc.get("campaignName")).casefold(),
        str(uc["unitCampaignId"]),
    )


def _camp_sort_key(camp: Mapping[str, Any]) -> tuple[int, str, str]:
    return (
        -ledger.as_int(camp.get("campaignYear")),
        _opt_str(camp.get("campaignName")).casefold(),
        str(camp["campaignId"]),
    )


def _uc_id_from_row(row: Mapping[str, Any]) -> str:
    raw = _opt_str(row.get("unitCampaignId"))
    if raw:
        return ids.ensure_unit_campaign_id(raw) or ""
    sk = _opt_str(row.get("sk"))
    return sk if sk.startswith("UC#") else ""


def _is_unit_uc_row(row: Mapping[str, Any], unit_pk: str) -> bool:
    row_unit = _opt_str(row.get("unitId"))
    return not row_unit or ids.ensure_unit_id(row_unit) == unit_pk


def _query_unit_uc_rows(unit_pk: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for prefix in ("UC#", "CAMPAIGN#"):
        found = query_all_items(
            tables.units,
            {
                "KeyConditionExpression": Key("pk").eq(unit_pk) & Key("sk").begins_with(prefix),
                "ConsistentRead": True,
            },
        )
        rows.extend(found)
    return rows


def _unit_uc_options(unit_pk: str) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for row in _query_unit_uc_rows(unit_pk):
        uc_id = _uc_id_from_row(row)
        if uc_id and _is_unit_uc_row(row, unit_pk):
            unique.setdefault(
                uc_id,
                {
                    "unitCampaignId": uc_id,
                    "campaignName": _opt_str(row.get("campaignName")),
                    "campaignYear": ledger.as_int(row.get("campaignYear")),
                    "href": f"/campaign-reports/unit/{url_id(unit_pk)}/{url_id(uc_id)}",
                },
            )
    return sorted(unique.values(), key=_uc_sort_key)


def _unit_select_href(unit_pk: str, campaigns: Sequence[Mapping[str, Any]]) -> str:
    base = f"/campaign-reports/unit/{url_id(unit_pk)}"
    return f"{base}/{url_id(campaigns[0]['unitCampaignId'])}" if campaigns else base


def _unit_options(caller_id: str) -> list[dict[str, Any]]:
    metas = [meta for meta, _grant in unit_auth.list_caller_unit_grants(caller_id)]
    metas.sort(key=lambda m: (_opt_str(m.get("displayName")).casefold(), _opt_str(m.get("unitId"))))
    out: list[dict[str, Any]] = []
    for meta in metas:
        uid = str(meta["unitId"])
        campaigns = _unit_uc_options(uid)
        out.append(
            {
                "unitId": uid,
                "displayName": _opt_str(meta.get("displayName")),
                "councilNeedBasis": _council_basis(meta),
                "campaigns": campaigns,
                "selectHref": _unit_select_href(uid, campaigns),
            }
        )
    return out


def _share_access_level(share: Mapping[str, Any]) -> str:
    perms = set(auth.normalize_permissions(share.get("permissions", [])))
    if "WRITE" in perms:
        return "WRITE"
    return "READ" if "READ" in perms else ""


def _shared_profile_entries(
    shares: Sequence[Mapping[str, Any]],
) -> list[tuple[str, str, dict[str, str]]]:
    entries: list[tuple[str, str, dict[str, str]]] = []
    for share in shares:
        level = _share_access_level(share)
        owner_id, pid = _opt_str(share.get("ownerAccountId")), _opt_str(share.get("profileId"))
        if not level or not owner_id or not pid:
            continue
        entries.append((pid, level, {"ownerAccountId": owner_id, "profileId": pid}))
    return entries


def _accessible_profiles(caller_id: str) -> list[dict[str, Any]]:
    owned = query_all_items(
        tables.profiles,
        {"KeyConditionExpression": Key("ownerAccountId").eq(caller_id), "ConsistentRead": True},
    )
    shares = query_all_items(
        tables.shares,
        {"IndexName": "targetAccountId-index", "KeyConditionExpression": Key("targetAccountId").eq(caller_id)},
    )
    entries = _shared_profile_entries(shares)
    fetched: dict[str, dict[str, Any]] = {}
    merged: dict[str, tuple[str, dict[str, Any]]] = {}

    def _on_profile(item: dict[str, Any]) -> None:
        fetched[str(item["profileId"])] = item

    for item in owned:
        pid = str(item["profileId"])
        fetched[pid] = item
        merged[pid] = ("OWNER", item)

    batch_get_chunked(tables.profiles.table_name, [entry[2] for entry in entries], _on_profile, consistent_read=True)
    for pid, level, _key in entries:
        cur_level = merged[pid][0] if pid in merged else ""
        if pid in fetched and _PROFILE_LEVEL_RANK[level] > _PROFILE_LEVEL_RANK[cur_level]:
            merged[pid] = (level, fetched[pid])

    out = [
        {"profileId": pid, "sellerName": _opt_str(item.get("sellerName")), "permission": level}
        for pid, (level, item) in merged.items()
    ]
    out.sort(key=lambda p: (str(p["sellerName"]).casefold(), str(p["profileId"])))
    return out


def _profile_campaigns(pid: str) -> list[dict[str, Any]]:
    rows = query_all_items(
        tables.campaigns,
        {"KeyConditionExpression": Key("profileId").eq(pid), "ConsistentRead": True},
    )
    camps = [
        {
            "campaignId": str(r["campaignId"]),
            "campaignName": _opt_str(r.get("campaignName")),
            "campaignYear": ledger.as_int(r.get("campaignYear")),
            "href": f"/campaign-reports/scout/{url_id(pid)}/{url_id(str(r['campaignId']))}",
        }
        for r in rows
    ]
    camps.sort(key=_camp_sort_key)
    return camps


def _profile_select_href(pid: str, campaigns: Sequence[Mapping[str, Any]]) -> str:
    base = f"/campaign-reports/scout/{url_id(pid)}"
    return f"{base}/{url_id(campaigns[0]['campaignId'])}" if campaigns else base


def _scout_options(caller_id: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for profile in _accessible_profiles(caller_id):
        pid = str(profile["profileId"])
        campaigns = _profile_campaigns(pid)
        out.append({**profile, "campaigns": campaigns, "selectHref": _profile_select_href(pid, campaigns)})
    return out


def _norm_query_id(raw: Any, ensure_fn: Callable[[str | None], str | None]) -> str | None:
    text = _opt_str(raw)
    return ensure_fn(text) if text else None


def _select_option(
    options: Sequence[dict[str, Any]],
    id_key: str,
    raw_id: Any,
    ensure_fn: Callable[[str | None], str | None],
) -> tuple[dict[str, Any] | None, bool]:
    explicit = _norm_query_id(raw_id, ensure_fn)
    by_id = {str(o[id_key]): o for o in options}
    if explicit is not None:
        chosen = by_id.get(explicit)
        if chosen is None:
            raise AppError(ErrorCode.NOT_FOUND, "Report not found")
        return chosen, False
    if not options:
        return None, False
    return options[0], True


def _unit_canonical_url(selected_unit: Mapping[str, Any] | None, selected_uc: Mapping[str, Any] | None) -> str | None:
    if selected_unit is None:
        return None
    base = f"/campaign-reports/unit/{url_id(selected_unit['unitId'])}"
    return f"{base}/{url_id(selected_uc['unitCampaignId'])}" if selected_uc else base


def _unit_hub_context(req: HttpRequest, mode_auto: bool, units: list[dict[str, Any]]) -> dict[str, Any]:
    selected_unit, unit_auto = _select_option(units, "unitId", req.query_params.get("unitId"), ids.ensure_unit_id)
    ucs = selected_unit["campaigns"] if selected_unit is not None else []
    selected_uc, uc_auto = _select_option(
        ucs, "unitCampaignId", req.query_params.get("unitCampaignId"), ids.ensure_unit_campaign_id
    )
    canonical_url = _unit_canonical_url(selected_unit, selected_uc) if (mode_auto or unit_auto or uc_auto) else None
    council_basis = _council_basis(selected_unit) if selected_unit is not None else "PHYSICAL_STOCK"
    return {
        "mode": "unit",
        "canonical_url": canonical_url,
        "units": units,
        "unit_campaigns": ucs,
        "selected_unit_id": str(selected_unit["unitId"]) if selected_unit else "",
        "selected_uc_id": str(selected_uc["unitCampaignId"]) if selected_uc else "",
        "council_need_basis": council_basis,
    }


def _scout_canonical_url(selected_profile: Mapping[str, Any] | None, selected_camp: Mapping[str, Any] | None) -> str:
    if selected_profile is not None and selected_camp is not None:
        return f"/campaign-reports/scout/{url_id(selected_profile['profileId'])}/{url_id(selected_camp['campaignId'])}"
    return "/campaign-reports/scout"


def _scout_hub_context(req: HttpRequest, mode_auto: bool, profiles: list[dict[str, Any]]) -> dict[str, Any]:
    selected_profile, prof_auto = _select_option(
        profiles, "profileId", req.query_params.get("profileId"), ids.ensure_profile_id
    )
    camps = selected_profile["campaigns"] if selected_profile is not None else []
    selected_camp, camp_auto = _select_option(
        camps, "campaignId", req.query_params.get("campaignId"), ids.ensure_campaign_id
    )
    canonical_url = (
        _scout_canonical_url(selected_profile, selected_camp) if (mode_auto or prof_auto or camp_auto) else None
    )
    return {
        "mode": "scout",
        "canonical_url": canonical_url,
        "profiles": profiles,
        "profile_campaigns": camps,
        "selected_profile_id": str(selected_profile["profileId"]) if selected_profile else "",
        "selected_campaign_id": str(selected_camp["campaignId"]) if selected_camp else "",
    }


def _campaign_reports_hub_inner(req: HttpRequest, caller_id: str) -> HttpResponse:
    mode = _opt_str(req.query_params.get("mode"))
    if mode and mode not in _HUB_MODES:
        raise AppError(ErrorCode.NOT_FOUND, "Report not found")
    units = _unit_options(caller_id)
    profiles = _scout_options(caller_id)
    mode_auto = not mode
    resolved_mode = mode or ("unit" if units else "scout")
    context = (
        _unit_hub_context(req, mode_auto, units)
        if resolved_mode == "unit"
        else _scout_hub_context(req, mode_auto, profiles)
    )
    context["unit_mode_href"] = str(units[0]["selectHref"]) if units else "/campaign-reports/unit"
    context["scout_mode_href"] = str(profiles[0]["selectHref"]) if profiles else "/campaign-reports/scout"
    return render_ui("datasets/campaign_reports.html", cache_control=_NO_STORE, **context)


def _hub_not_found_response() -> HttpResponse:
    return html_response(
        _HUB_NOT_FOUND_HTML,
        status_code=404,
        cache_control=_NO_STORE,
        headers={"X-KW-Swap-404": "1"},
    )


def _campaign_reports_hub(req: HttpRequest) -> HttpResponse:
    try:
        caller_id = common.require_caller_id(req)
        return _campaign_reports_hub_inner(req, caller_id)
    except AppError as exc:
        if exc.error_code != ErrorCode.NOT_FOUND:
            raise
        return _hub_not_found_response()


_UI_ROUTE_TABLE = (
    ("GET", "/api/ui/datasets/campaign-reports", _campaign_reports_hub),
    ("GET", "/api/ui/datasets/unit-campaigns/{unitCampaignId}/reports", _unit_campaign_reports_ui),
    ("GET", "/api/ui/datasets/show-and-sells/{showAndSellId}/report", _show_and_sell_report_ui),
)


def register_ui_routes(router: Router) -> None:
    for method, pattern, handler in _UI_ROUTE_TABLE:
        router.route(method, pattern, auth="cognito", require_mfa=False, cache_control=_NO_STORE)(handler)
