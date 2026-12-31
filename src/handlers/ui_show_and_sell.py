# cspell:ignore pids reswap retarget
from __future__ import annotations

import json
import re
import uuid
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from . import show_sell_common as common
from .show_sell_events_ops import (
    bulk_generate_show_and_sell_slots,
    cancel_show_and_sell,
    create_show_and_sell,
    delete_show_and_sell_slot,
    get_show_and_sell,
    list_show_and_sells,
    update_show_and_sell,
    update_show_and_sell_slots,
    upsert_show_and_sell_slot,
)
from .show_sell_sales_ops import fulfill_we_owe, list_we_owe, release_we_owe, reserve_we_owe
from .show_sell_signups_ops import (
    cancel_slot_signup,
    confirm_show_and_sell_work,
    confirm_signup_work,
    create_slot_signup,
    set_event_allocations,
)

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.storage import unit_ledger as ledger
    from src.utils import unit_auth
    from src.utils.dynamodb import batch_get_chunked, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.jinja import url_id
    from src.utils.ui_helpers import (
        child_request,
        format_time_range_in_timezone,
        format_unit_local_datetime,
        format_window_in_timezone,
        parse_bool_field,
        parse_int_field,
        parse_json_response,
        parse_local_date_time_in_tz,
        parse_request_data,
        render_ui,
        split_iso_to_local_date_time,
        with_toast,
    )
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from storage import unit_ledger as ledger
        from utils import unit_auth
        from utils.dynamodb import batch_get_chunked, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.jinja import url_id
        from utils.ui_helpers import (
            child_request,
            format_time_range_in_timezone,
            format_unit_local_datetime,
            format_window_in_timezone,
            parse_bool_field,
            parse_int_field,
            parse_json_response,
            parse_local_date_time_in_tz,
            parse_request_data,
            render_ui,
            split_iso_to_local_date_time,
            with_toast,
        )
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..storage import unit_ledger as ledger
        from ..utils import unit_auth
        from ..utils.dynamodb import batch_get_chunked, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.jinja import url_id
        from ..utils.ui_helpers import (
            child_request,
            format_time_range_in_timezone,
            format_unit_local_datetime,
            format_window_in_timezone,
            parse_bool_field,
            parse_int_field,
            parse_json_response,
            parse_local_date_time_in_tz,
            parse_request_data,
            render_ui,
            split_iso_to_local_date_time,
            with_toast,
        )

_NO_STORE = "no-store"
_SS_TABS = frozenset({"allocations", "slots", "work", "sales", "finalization", "report"})
_UNLOCKED_STATUSES = frozenset({"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"})
_EDIT_RESCHEDULE_STATUSES = frozenset({"SCHEDULED", "ACTIVE", "ENDED"})
_WORK_STATUSES = frozenset({"ACTIVE", "ENDED", "REOPENED"})
_WE_OWE_FILTERS = frozenset({"ALL", "OPEN", "CLOSED"})
_STALE_SUB_CODES = frozenset({"VERSION_MISMATCH", "WE_OWE_VERSION_STALE"})
_STALE_EVENT_WARNING = "This Show & Sell event was updated elsewhere. The view has been refreshed — please try again."
_STALE_WE_OWE_WARNING = "This We Owe obligation was updated elsewhere. The view has been refreshed — please try again."
_SAFE_ROUTE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_SS_TAB_DEFS: tuple[tuple[str, str], ...] = (
    ("allocations", "Allocations"),
    ("slots", "Slots & Signups"),
    ("work", "Work Confirmation"),
    ("sales", "Sales Desk"),
    ("finalization", "Finalization & Reopen"),
    ("report", "Event Report"),
)
_WE_OWE_SOURCE_LABELS = {
    "RESERVED_KERNEL": "Reserved Kernel",
    "KERNEL_STOCK": "Reserved Kernel",
    "COUNCIL_DIRECT": "Council Direct",
    "EXTERNAL_COUNCIL": "Council Direct",
}
_STATUS_CHIP_MAP: dict[str, str] = {
    "SCHEDULED": "scheduled",
    "ACTIVE": "active",
    "ENDED": "ended",
    "FINALIZED": "finalized",
    "REOPENED": "reopened",
    "CANCELLED": "cancelled",
    "OPEN": "open",
    "CLOSED": "closed",
    "APPROVED": "fulfilled",
    "SUSPENDED": "suspended",
    "SUPERSEDED": "default",
    "VOIDED": "cancelled",
}


def _status_class(status: str) -> str:
    return _STATUS_CHIP_MAP.get(status, "default")


def _active_ss_tab(raw: str | None) -> str:
    return raw if raw in _SS_TABS else "allocations"


def _new_idempotency_key() -> str:
    return str(uuid.uuid4())


def _safe_error_id(prefix: str, item_id: str) -> str:
    return f"{prefix}-{item_id.encode('utf-8').hex()}"


def _is_stale_conflict(exc: AppError) -> bool:
    return exc.error_code == ErrorCode.CONFLICT and exc.details.get("subcode") in _STALE_SUB_CODES


def _stale_headers(panel_id: str) -> dict[str, str]:
    return {"HX-Retarget": f"#{panel_id}", "HX-Reswap": "innerHTML"}


def _load_catalog(catalog_id: str) -> tuple[str, dict[str, dict[str, Any]]]:
    item = tables.catalogs.get_item(Key={"catalogId": catalog_id}, ConsistentRead=True).get("Item")
    if not isinstance(item, Mapping):
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    products = {
        str(e["productId"]): dict(e)
        for e in common.as_list(item, "products")
        if isinstance(e, Mapping) and e.get("productId")
    }
    return str(item.get("catalogName", "")), products


def _uc_header_ctx(
    meta: Mapping[str, Any], uc: Mapping[str, Any], catalog_name: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    unit_ctx = {
        "unitId": str(meta["unitId"]),
        "displayName": str(meta.get("displayName", "")),
        "timezone": str(meta.get("timezone", "UTC")),
        "councilNeedBasis": str(meta.get("councilNeedBasis") or "PHYSICAL_STOCK"),
    }
    uc_ctx = {
        "unitCampaignId": str(uc["unitCampaignId"]),
        "campaignName": str(uc.get("campaignName", "")),
        "campaignYear": uc.get("campaignYear", ""),
        "catalogName": catalog_name,
        "isActive": uc.get("isActive", True) is not False,
    }
    return unit_ctx, uc_ctx


def _opt_text(data: Mapping[str, Any], key: str) -> str | None:
    raw = data.get(key)
    cleaned = raw.strip() if isinstance(raw, str) else ""
    return cleaned or None


def _copy_opt_idempotency(payload: dict[str, Any], data: Mapping[str, Any]) -> None:
    key = _opt_text(data, "idempotencyKey")
    if key is not None:
        payload["idempotencyKey"] = key


def _as_raw_str_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(v) for v in raw]
    if isinstance(raw, str):
        return [raw]
    return []


def _at(values: Sequence[str], idx: int, default: str = "") -> str:
    return values[idx] if idx < len(values) else default


def _parse_json_list(raw: str, label: str) -> list[Any]:
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be valid JSON") from None
    if not isinstance(parsed, list):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a list")
    return parsed


def _dicts_only(items: list[Any], label: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise AppError(ErrorCode.INVALID_INPUT, f"{label} entries must be objects")
        out.append(dict(item))
    return out


def _extract_dict_list(raw: Any, label: str) -> list[dict[str, Any]] | None:
    if isinstance(raw, list):
        return _dicts_only(raw, label)
    if isinstance(raw, str) and raw.strip():
        return _dicts_only(_parse_json_list(raw, label), label)
    return None


def _enrich_event_header(ev_ctx: dict[str, Any], tz_name: str) -> dict[str, Any]:
    return common.enrich_event_header(ev_ctx, tz_name, status_class=_status_class(str(ev_ctx["status"])))


def _not_found_response(req: HttpRequest) -> HttpResponse:
    return render_ui(
        "show_and_sell/not_found.html",
        status_code=404,
        cache_control=_NO_STORE,
        headers={
            "X-KW-Swap-404": "1",
            "HX-Retarget": "#kw-main-content",
            "HX-Reswap": "innerHTML",
        },
        back_url=_not_found_back_url(req),
    )


def _safe_clean_segment(raw: str) -> str:
    cleaned = url_id(raw).strip()
    return cleaned if _SAFE_ROUTE_ID_RE.fullmatch(cleaned) else ""


def _not_found_back_url(req: HttpRequest) -> str:
    uid = _safe_clean_segment(_opt_text(req.query_params, "unitId") or "")
    uc_id = _safe_clean_segment(_opt_text(req.query_params, "unitCampaignId") or "")
    if uid and uc_id:
        return f"/units/{uid}/campaigns/{uc_id}/show-sells"
    return "/units"


def _load_scoped_event_for_admin(req: HttpRequest) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    caller_id = common.require_caller_id(req)
    meta, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    common.assert_event_matches_route_scope(
        event, req.query_params.get("unitId"), req.query_params.get("unitCampaignId")
    )
    return meta, uc, event


def _ss_tabs_context(
    unit: Mapping[str, Any], campaign: Mapping[str, Any], event: Mapping[str, Any]
) -> list[dict[str, str]]:
    base_path = f"/units/{url_id(unit['unitId'])}/campaigns/{url_id(campaign['unitCampaignId'])}/show-sells/{url_id(event['showAndSellId'])}"
    bare_u, bare_uc, bare_ev = (
        url_id(unit["unitId"]),
        url_id(campaign["unitCampaignId"]),
        url_id(event["showAndSellId"]),
    )
    tenancy = f"unitId={bare_u}&unitCampaignId={bare_uc}"
    tabs: list[dict[str, str]] = []
    for key, label in _SS_TAB_DEFS:
        api_url = (
            f"/api/ui/datasets/show-and-sells/{bare_ev}/report?{tenancy}"
            if key == "report"
            else f"/api/ui/show-and-sells/{bare_ev}/{key}?{tenancy}"
        )
        tabs.append({"key": key, "label": label, "nav_url": f"{base_path}/{key}", "api_url": api_url})
    return tabs


def _ui_event_shell(req: HttpRequest) -> HttpResponse:
    try:
        meta, uc, event = _load_scoped_event_for_admin(req)
    except AppError as exc:
        if exc.error_code != ErrorCode.NOT_FOUND:
            raise
        return _not_found_response(req)
    catalog_name, _ = _load_catalog(str(uc["catalogId"]))
    unit_ctx, uc_ctx = _uc_header_ctx(meta, uc, catalog_name)
    ev_ctx = _enrich_event_header(common.format_event(event), str(unit_ctx["timezone"]))
    active_tab = _active_ss_tab(req.query_params.get("tab"))
    return render_ui(
        "show_and_sell/event_shell.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        active_tab=active_tab,
        tabs=_ss_tabs_context(unit_ctx, uc_ctx, ev_ctx),
    )


def _decorate_event_summary(ev: Mapping[str, Any], tz_name: str) -> dict[str, Any]:
    enriched = _enrich_event_header({**dict(ev)}, tz_name)
    stored = str(ev.get("storedStatus", ev["status"]))
    raw_reason = str(ev.get("cancellationReason") or "").strip()
    enriched["canReschedule"] = stored in _EDIT_RESCHEDULE_STATUSES and not ev.get("latestFinalizationId")
    enriched["canCancel"] = stored in _UNLOCKED_STATUSES
    enriched["reasonText"] = raw_reason if enriched["effectiveStatus"] == "CANCELLED" else ""
    return enriched


def _render_unit_list(
    req: HttpRequest,
    meta: Mapping[str, Any],
    uc: Mapping[str, Any],
    *,
    error_message: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
    oob_show_we_owe: bool = False,
) -> HttpResponse:
    catalog_name, _ = _load_catalog(str(uc["catalogId"]))
    unit_ctx, uc_ctx = _uc_header_ctx(meta, uc, catalog_name)
    tz_name = unit_ctx["timezone"]
    data = parse_json_response(list_show_and_sells(child_request(req), verified_uc=(dict(meta), dict(uc))))
    events = [_decorate_event_summary(ev, tz_name) for ev in data["events"]]
    return render_ui(
        "show_and_sell/unit_list.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        events=events,
        uc_encoded=url_id(uc_ctx["unitCampaignId"]),
        unit_encoded=url_id(unit_ctx["unitId"]),
        default_split_method=str(meta.get("splitDefault", "EQUAL")),
        error_message=error_message,
        new_idempotency_key=_new_idempotency_key,
        oob_show_we_owe=oob_show_we_owe,
    )


def _ui_unit_list(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    return _render_unit_list(req, meta, uc)


def _build_create_event_payload(data: Mapping[str, Any], tz_name: str) -> dict[str, Any]:
    date_s = str(data.get("date") or data.get("eventDate") or "")
    payload: dict[str, Any] = {
        "locationName": data.get("locationName"),
        "address": _opt_text(data, "address"),
        "startAt": parse_local_date_time_in_tz(date_s, str(data.get("startTime") or ""), tz_name),
        "endAt": parse_local_date_time_in_tz(date_s, str(data.get("endTime") or ""), tz_name),
        "splitMethod": data.get("splitMethod"),
        "weOweEnabled": parse_bool_field(data, "weOweEnabled"),
        "productIds": [],
        "slots": [],
    }
    _copy_opt_idempotency(payload, data)
    return payload


def _ui_create_event(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    data = parse_request_data(req)
    payload = _build_create_event_payload(data, str(meta.get("timezone", "")))
    create_show_and_sell(child_request(req, body=payload))
    return with_toast(
        _render_unit_list(req, meta, uc, oob_show_we_owe=payload["weOweEnabled"]),
        "Show & Sell event created",
    )


def _we_owe_status_label(ow: Mapping[str, Any]) -> str:
    if ow.get("status") != "CLOSED":
        return "Open"
    return "Closed · Fulfilled" if ow.get("closeCategory") == "FULFILLED" else "Closed · Cancelled"


def _we_owe_selected_status(raw: Any) -> str:
    return raw if isinstance(raw, str) and raw in _WE_OWE_FILTERS else "ALL"


def _decorate_fulfillment(row: Mapping[str, Any], tz_name: str) -> dict[str, Any]:
    raw_at = row.get("fulfilledAt")
    return {
        **dict(row),
        "sourceLabel": _WE_OWE_SOURCE_LABELS.get(str(row.get("source", "")), "Council Direct"),
        "fulfilledAtLocal": format_unit_local_datetime(str(raw_at), tz_name) if raw_at else "",
        "note": row.get("note"),
    }


def _decorate_obligation(
    ow: Mapping[str, Any],
    product_names: Mapping[str, str],
    sellable: Mapping[str, int],
    tz_name: str,
) -> dict[str, Any]:
    pid = str(ow["productId"])
    wid = str(ow["weOweId"])
    fulfillments = [
        _decorate_fulfillment(f, tz_name) for f in common.as_list(ow, "fulfillments") if isinstance(f, Mapping)
    ]
    return {
        **dict(ow),
        "productName": str(ow.get("productNameSnapshot") or product_names.get(pid, pid)),
        "sellableKernelQty": int(sellable.get(pid, 0)),
        "statusClass": "fulfilled" if ow.get("closeCategory") == "FULFILLED" else _status_class(str(ow["status"])),
        "statusLabel": _we_owe_status_label(ow),
        "fulfillmentRows": fulfillments,
        "errorId": _safe_error_id("kw-we-owe-error", wid),
    }


def _render_we_owe(
    req: HttpRequest,
    meta: Mapping[str, Any],
    uc: Mapping[str, Any],
    *,
    selected_status: str = "ALL",
    stale_warning: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    catalog_name, _ = _load_catalog(str(uc["catalogId"]))
    unit_ctx, uc_ctx = _uc_header_ctx(meta, uc, catalog_name)
    tz_name = unit_ctx["timezone"]
    data = parse_json_response(
        list_we_owe(
            child_request(
                req,
                path_params={"unitCampaignId": uc_ctx["unitCampaignId"]},
                query_params={"status": selected_status},
            ),
            verified_uc=(dict(meta), dict(uc)),
        )
    )
    product_names = data["productNames"]
    sellable = data["sellableKernelQtyByProduct"]
    obligations = [_decorate_obligation(ow, product_names, sellable, tz_name) for ow in data["obligations"]]
    return render_ui(
        "show_and_sell/we_owe.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        obligations=obligations,
        selected_status=selected_status,
        stale_warning=stale_warning,
        new_idempotency_key=_new_idempotency_key,
    )


def _ui_we_owe(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    return _render_we_owe(req, meta, uc, selected_status=_we_owe_selected_status(req.query_params.get("status")))


def _we_owe_form_status(data: Mapping[str, Any], req: HttpRequest) -> str:
    raw = data.get("filterStatus") or req.query_params.get("status")
    return _we_owe_selected_status(raw)


def _ui_we_owe_action(
    req: HttpRequest,
    handler: Callable[[HttpRequest], HttpResponse],
    toast_msg: str,
    *,
    include_source: bool = False,
) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc, _ = common.load_we_owe_for_admin(caller_id, req.path_params["weOweId"])
    data = parse_request_data(req)
    selected_status = _we_owe_form_status(data, req)
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
        "quantity": parse_int_field(data, "quantity", "quantity", minimum=1),
    }
    if include_source:
        payload["source"] = data.get("source")
        note = _opt_text(data, "note")
        if note is not None:
            payload["note"] = note
    _copy_opt_idempotency(payload, data)
    try:
        handler(child_request(req, body=payload))
    except AppError as exc:
        if _is_stale_conflict(exc):
            return _render_we_owe(
                req,
                meta,
                uc,
                selected_status=selected_status,
                stale_warning=_STALE_WE_OWE_WARNING,
                status_code=409,
                extra_headers=_stale_headers("kw-uc-tab-panel"),
            )
        raise
    return with_toast(_render_we_owe(req, meta, uc, selected_status=selected_status), toast_msg)


def _ui_we_owe_reserve(req: HttpRequest) -> HttpResponse:
    return _ui_we_owe_action(req, reserve_we_owe, "Stock reserved for We Owe")


def _ui_we_owe_release(req: HttpRequest) -> HttpResponse:
    return _ui_we_owe_action(req, release_we_owe, "Reserved stock released")


def _ui_we_owe_fulfill(req: HttpRequest) -> HttpResponse:
    return _ui_we_owe_action(req, fulfill_we_owe, "We Owe fulfilled", include_source=True)


_HUB_UPCOMING_STATUSES = frozenset({"SCHEDULED", "ACTIVE"})
_HUB_PAST_STATUSES = frozenset({"SCHEDULED", "ACTIVE", "ENDED", "FINALIZED", "REOPENED"})
_HUB_WRITE_LEVELS = frozenset({"OWNER", "WRITE"})


@dataclass(frozen=True)
class _HubUcScope:
    uc_pk: str
    uc: dict[str, Any]
    unit: dict[str, Any]
    levels: dict[str, str]
    names: dict[str, str]
    now: datetime


def _hub_tz_name(unit: Mapping[str, Any]) -> str:
    tz = unit.get("timezone")
    return str(tz) if tz else "UTC"


def _parse_utc_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _instant_after(value: Any, now: datetime) -> bool:
    dt = _parse_utc_iso(value)
    return dt is not None and dt > now


def _hub_profile_directory(caller_id: str) -> tuple[dict[str, str], dict[str, str]]:
    levels: dict[str, str] = {}
    names: dict[str, str] = {}
    for profile, level in unit_auth.list_caller_accessible_profiles(caller_id):
        pid = str(profile.get("profileId") or "")
        if not pid:
            continue
        levels[pid] = level
        seller_name = profile.get("sellerName")
        names[pid] = str(seller_name) if seller_name else pid
    return levels, names


def _membership_level_pair(row: Mapping[str, Any], levels: Mapping[str, str]) -> tuple[str, str, str] | None:
    uc_pk = str(row.get("pk") or "")
    pid = str(row.get("profileId") or "")
    level = levels.get(pid)
    if not uc_pk or level is None:
        return None
    return uc_pk, pid, level


def _group_uc_profile_levels(
    memberships: Sequence[Mapping[str, Any]],
    levels: Mapping[str, str],
) -> dict[str, dict[str, str]]:
    grouped: dict[str, dict[str, str]] = {}
    for row in memberships:
        pair = _membership_level_pair(row, levels)
        if pair is not None:
            grouped.setdefault(pair[0], {})[pair[1]] = pair[2]
    return grouped


def _batch_units_by_pk(keys: Sequence[dict[str, str]]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}

    def _on_item(item: dict[str, Any]) -> None:
        if item.get("pk"):
            found[str(item["pk"])] = dict(item)

    batch_get_chunked(tables.units.table_name, [dict(k) for k in keys], _on_item, consistent_read=True)
    return found


def _unique_sorted_non_empty(values: Sequence[str]) -> list[str]:
    return sorted({v for v in values if v})


def _uc_meta_unit_pk(uc_meta: Mapping[str, Any] | None) -> str:
    if uc_meta is None:
        return ""
    uid = uc_meta.get("unitId")
    return str(uid) if uid else ""


def _pair_uc_unit_meta(
    uc_pk: str,
    uc_metas: Mapping[str, dict[str, Any]],
    unit_metas: Mapping[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    uc_meta = uc_metas.get(uc_pk)
    unit_meta = unit_metas.get(_uc_meta_unit_pk(uc_meta))
    if uc_meta is None or unit_meta is None:
        return None
    return uc_meta, unit_meta


def _assemble_uc_infos(
    unique_pks: Sequence[str],
    uc_metas: Mapping[str, dict[str, Any]],
    unit_metas: Mapping[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    infos: dict[str, dict[str, Any]] = {}
    for uc_pk in unique_pks:
        pair = _pair_uc_unit_meta(uc_pk, uc_metas, unit_metas)
        if pair is not None:
            infos[uc_pk] = {"uc": pair[0], "unit": pair[1]}
    return infos


def _load_hub_uc_infos(uc_pks: Sequence[str]) -> dict[str, dict[str, Any]]:
    unique_pks = _unique_sorted_non_empty(uc_pks)
    uc_metas = _batch_units_by_pk([{"pk": pk, "sk": "METADATA"} for pk in unique_pks])
    unit_ids = _unique_sorted_non_empty([_uc_meta_unit_pk(m) for m in uc_metas.values()])
    unit_metas = _batch_units_by_pk([{"pk": uid, "sk": "METADATA"} for uid in unit_ids])
    return _assemble_uc_infos(unique_pks, uc_metas, unit_metas)


def _open_slot_count(slots: Sequence[Mapping[str, Any]]) -> int:
    count = 0
    for s in slots:
        if ledger.as_int(s.get("activeCount")) < ledger.as_int(s.get("capacity")):
            count += 1
    return count


def _availability_label(slots: Sequence[Mapping[str, Any]]) -> str:
    if not slots:
        return "No slots yet"
    open_count = _open_slot_count(slots)
    if open_count == 0:
        return "Full"
    return "1 slot open" if open_count == 1 else f"{open_count} slots open"


def _shift_label(count: int) -> str:
    return "1 shift" if count == 1 else f"{count} shifts"


def _scout_chips(signups: Sequence[Mapping[str, Any]], names: Mapping[str, str]) -> list[dict[str, str]]:
    counts: Counter[str] = Counter(common.signup_profile_id(r) for r in signups)
    return [
        {"sellerName": names.get(pid, pid), "shiftLabel": _shift_label(count)}
        for pid, count in sorted(counts.items(), key=lambda kv: (names.get(kv[0], kv[0]).casefold(), kv[0]))
    ]


def _is_active_signup_for(row: Mapping[str, Any], allowed_pids: Collection[str]) -> bool:
    return row.get("status") == "ACTIVE" and common.signup_profile_id(row) in allowed_pids


def _active_event_signups(uc_pk: str, eid: str, allowed_pids: Collection[str]) -> list[dict[str, Any]]:
    rows = ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#")
    return [dict(r) for r in rows if _is_active_signup_for(r, allowed_pids)]


def _hub_event_in_scope(eff: str, include_past: bool) -> bool:
    allowed = _HUB_PAST_STATUSES if include_past else _HUB_UPCOMING_STATUSES
    return eff in allowed


def _build_hub_card(scope: _HubUcScope, ev: Mapping[str, Any], include_past: bool) -> dict[str, Any] | None:
    eff = common.effective_status(ev, scope.now)
    if not _hub_event_in_scope(eff, include_past):
        return None
    ev_ctx = _enrich_event_header(common.format_event(ev, scope.now), _hub_tz_name(scope.unit))
    signups = _active_event_signups(scope.uc_pk, str(ev["showAndSellId"]), set(scope.levels))
    return {
        **ev_ctx,
        "unitDisplayName": str(scope.unit.get("displayName") or ""),
        "campaignName": str(scope.uc.get("campaignName") or ""),
        "availabilityLabel": _availability_label(common.as_list(ev, "slots")),
        "scoutChips": _scout_chips(signups, scope.names),
    }


def _hub_cards_for_uc(scope: _HubUcScope, include_past: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ev in ledger.query_ledger_prefix(scope.uc_pk, "EVENT#"):
        card = _build_hub_card(scope, ev, include_past)
        if card is not None:
            out.append(card)
    return out


def _collect_hub_cards(
    uc_pids_map: Mapping[str, dict[str, str]],
    uc_infos: Mapping[str, dict[str, Any]],
    names: Mapping[str, str],
    include_past: bool,
    now: datetime,
) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for uc_pk, levels in uc_pids_map.items():
        info = uc_infos.get(uc_pk)
        if info is None:
            continue
        scope = _HubUcScope(uc_pk, info["uc"], info["unit"], levels, dict(names), now)
        cards.extend(_hub_cards_for_uc(scope, include_past))
    cards.sort(key=lambda c: (c["startAt"], c["locationName"], c["showAndSellId"]))
    return cards


def _ui_hub(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    include_past = req.query_params.get("past") == "1"
    now = common.now_utc()
    levels, names = _hub_profile_directory(caller_id)
    memberships = unit_auth.list_profile_uc_memberships(list(levels))
    uc_pids_map = _group_uc_profile_levels(memberships, levels)
    uc_infos = _load_hub_uc_infos(list(uc_pids_map))
    events = _collect_hub_cards(uc_pids_map, uc_infos, names, include_past, now)
    return render_ui(
        "show_and_sell/hub.html",
        cache_control=_NO_STORE,
        include_past=include_past,
        events=events,
    )


def _hub_not_found() -> AppError:
    return AppError(ErrorCode.NOT_FOUND, "Show & Sell event not found")


def _load_hub_event_triplet(raw_eid: str, now: datetime) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    try:
        eid = common.normalize_event_id(raw_eid)
        meta, uc, event = common.load_event_context(eid)
    except AppError as exc:
        if exc.error_code != ErrorCode.NOT_FOUND:
            raise
        raise _hub_not_found() from None
    if common.effective_status(event, now) == "CANCELLED":
        raise _hub_not_found()
    return meta, uc, event


def _hub_scope_for_event(
    meta: Mapping[str, Any],
    uc: Mapping[str, Any],
    memberships: Sequence[Mapping[str, Any]],
    levels: Mapping[str, str],
    names: Mapping[str, str],
    now: datetime,
) -> _HubUcScope:
    uc_pk = str(uc["unitCampaignId"])
    uc_levels = _group_uc_profile_levels(memberships, levels).get(uc_pk, {})
    if not uc_levels:
        raise _hub_not_found()
    return _HubUcScope(uc_pk, dict(uc), dict(meta), dict(uc_levels), dict(names), now)


def _hub_my_signup(su: Mapping[str, Any], scope: _HubUcScope) -> dict[str, Any]:
    pid = common.signup_profile_id(su)
    return {
        "profileId": pid,
        "sellerName": scope.names.get(pid, pid),
        "actualMinutes": ledger.as_int(su.get("actualMinutes")),
        "canWrite": scope.levels.get(pid) in _HUB_WRITE_LEVELS,
    }


def _hub_eligible_scouts(slot_signups: Sequence[Mapping[str, Any]], scope: _HubUcScope) -> list[dict[str, str]]:
    signed = {common.signup_profile_id(su) for su in slot_signups}
    scouts = [
        {"profileId": pid, "sellerName": scope.names.get(pid, pid)}
        for pid, level in scope.levels.items()
        if level in _HUB_WRITE_LEVELS and pid not in signed
    ]
    scouts.sort(key=lambda s: (s["sellerName"].casefold(), s["profileId"]))
    return scouts


def _decorate_hub_slot(
    slot: Mapping[str, Any],
    eff: str,
    slot_signups: Sequence[dict[str, Any]],
    scope: _HubUcScope,
) -> dict[str, Any]:
    formatted = common.format_slot(slot)
    start_at, end_at = str(formatted["startAt"]), str(formatted["endAt"])
    my_signups = [_hub_my_signup(su, scope) for su in slot_signups]
    my_signups.sort(key=lambda s: (s["sellerName"].casefold(), s["profileId"]))
    return {
        **formatted,
        "label": _opt_text(slot, "label"),
        "timeRange": format_time_range_in_timezone(start_at, end_at, _hub_tz_name(scope.unit)),
        "openSpots": max(0, formatted["capacity"] - formatted["activeCount"]),
        "selfServiceOpen": eff in _HUB_UPCOMING_STATUSES and _instant_after(start_at, scope.now),
        "mySignups": my_signups,
        "eligibleScouts": _hub_eligible_scouts(slot_signups, scope),
        "slot_bare": url_id(str(formatted["slotId"])),
    }


def _hub_orphan_row(su: Mapping[str, Any], eff: str, scope: _HubUcScope) -> dict[str, Any]:
    base = _hub_my_signup(su, scope)
    slot_id = str(su.get("slotId") or "")
    return {
        **base,
        "slotId": slot_id,
        "slot_bare": url_id(slot_id),
        "canCancel": bool(base["canWrite"]) and eff in _HUB_UPCOMING_STATUSES,
    }


def _hub_orphan_signups(
    active_signups: Sequence[Mapping[str, Any]],
    slot_ids: set[str],
    eff: str,
    scope: _HubUcScope,
) -> list[dict[str, Any]]:
    rows = [_hub_orphan_row(s, eff, scope) for s in active_signups if str(s.get("slotId") or "") not in slot_ids]
    rows.sort(key=lambda r: (r["sellerName"].casefold(), r["slotId"], r["profileId"]))
    return rows


def _render_hub_detail(req: HttpRequest, raw_eid: str) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    now = common.now_utc()
    meta, uc, event = _load_hub_event_triplet(raw_eid, now)
    levels, names = _hub_profile_directory(caller_id)
    memberships = unit_auth.list_profile_uc_memberships(list(levels))
    scope = _hub_scope_for_event(meta, uc, memberships, levels, names, now)
    eff = common.effective_status(event, now)
    eid = str(event["showAndSellId"])
    active_signups = _active_event_signups(scope.uc_pk, eid, set(scope.levels))
    by_slot = _active_signups_by_slot(active_signups)
    raw_slots = common.as_list(event, "slots")
    slot_ids = {str(s.get("slotId") or "") for s in raw_slots}
    slots_ctx = [_decorate_hub_slot(s, eff, by_slot.get(str(s.get("slotId") or ""), []), scope) for s in raw_slots]
    unit_ctx, uc_ctx = _uc_header_ctx(meta, uc, "")
    ev_ctx = _enrich_event_header(common.format_event(event, now), _hub_tz_name(scope.unit))
    orphans = _hub_orphan_signups(active_signups, slot_ids, eff, scope)
    return render_ui(
        "show_and_sell/hub_detail.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        uc=uc_ctx,
        ev=ev_ctx,
        ev_bare=url_id(eid),
        slots=slots_ctx,
        orphan_signups=orphans,
        new_idempotency_key=_new_idempotency_key,
    )


def _hub_not_found_response() -> HttpResponse:
    return render_ui(
        "show_and_sell/not_found.html",
        status_code=404,
        cache_control=_NO_STORE,
        headers={"X-KW-Swap-404": "1", "HX-Retarget": "#kw-main-content", "HX-Reswap": "innerHTML"},
        back_url="/show-sells",
    )


def _ui_hub_detail(req: HttpRequest) -> HttpResponse:
    try:
        return _render_hub_detail(req, req.path_params["showAndSellId"])
    except AppError as exc:
        if exc.error_code != ErrorCode.NOT_FOUND:
            raise
        return _hub_not_found_response()


def _load_hub_event_context_or_404(raw_eid: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    try:
        eid = common.normalize_event_id(raw_eid)
        _, uc, event = common.load_event_context(eid)
    except AppError as exc:
        if exc.error_code != ErrorCode.NOT_FOUND:
            raise
        raise _hub_not_found() from None
    return eid, uc, event


def _require_hub_participant_access(caller_id: str, raw_eid: str, pid: str) -> str:
    if common.check_profile_access_level(caller_id, pid) == "NONE":
        raise _hub_not_found()
    eid, uc, event = _load_hub_event_context_or_404(raw_eid)
    uc_pk = str(uc["unitCampaignId"])
    if common.get_unit_item(uc_pk, f"MEMBER#{pid}") is None:
        raise _hub_not_found()
    if common.effective_status(event) == "CANCELLED":
        raise _hub_not_found()
    return eid


def _ui_hub_signup(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    data = parse_request_data(req)
    pid = common.normalize_profile_id(data.get("profileId"))
    slot_id = common.normalize_slot_id_param(req.path_params["slotId"])
    idem_key = inv_d.validate_optional_idempotency_key(data.get("idempotencyKey"))
    eid = _require_hub_participant_access(caller_id, req.path_params["showAndSellId"], pid)
    payload: dict[str, Any] = {"profileId": pid}
    if idem_key is not None:
        payload["idempotencyKey"] = idem_key
    create_slot_signup(
        child_request(
            req,
            path_params={"showAndSellId": eid, "slotId": slot_id},
            body=payload,
        ),
        participant_only=True,
    )
    return with_toast(_render_hub_detail(req, eid), "Signed up for shift")


def _ui_hub_cancel(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    data = parse_request_data(req)
    pid = common.normalize_profile_id(data.get("profileId"), error_code=ErrorCode.NOT_FOUND)
    slot_id = common.normalize_slot_id_param(req.path_params["slotId"])
    eid = _require_hub_participant_access(caller_id, req.path_params["showAndSellId"], pid)
    cancel_slot_signup(
        child_request(
            req,
            path_params={
                "showAndSellId": eid,
                "slotId": slot_id,
                "profileId": pid,
            },
        ),
        participant_only=True,
    )
    return with_toast(_render_hub_detail(req, eid), "Shift signup cancelled")


def _load_event_detail(
    req: HttpRequest,
    *,
    sections: frozenset[str],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    meta, uc, event = _load_scoped_event_for_admin(req)
    catalog_name, _ = _load_catalog(str(uc["catalogId"]))
    unit_ctx, uc_ctx = _uc_header_ctx(meta, uc, catalog_name)
    detail = parse_json_response(
        get_show_and_sell(
            child_request(req),
            verified_context=(meta, uc, event),
            sections=sections,
        )
    )
    ev_ctx = _enrich_event_header(detail["event"], str(detail["timezone"]))
    return unit_ctx, uc_ctx, ev_ctx, detail


def _active_signups_by_slot(signups: Sequence[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_slot: dict[str, list[dict[str, Any]]] = {}
    for row in signups:
        if row.get("status") == "ACTIVE":
            by_slot.setdefault(str(row["slotId"]), []).append(dict(row))
    return by_slot


def _eligible_slot_members(
    roster: Sequence[Mapping[str, Any]], signups: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    signed_ids = {str(s["profileId"]) for s in signups}
    return [dict(m) for m in roster if str(m["profileId"]) not in signed_ids]


def _decorate_admin_slot(
    slot: Mapping[str, Any],
    signups: Sequence[dict[str, Any]],
    tz_name: str,
    roster: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    start_at, end_at = str(slot["startAt"]), str(slot["endAt"])
    return {
        **dict(slot),
        "windowLabel": format_time_range_in_timezone(start_at, end_at, tz_name),
        "startTimeInput": split_iso_to_local_date_time(start_at, tz_name)[1],
        "endTimeInput": split_iso_to_local_date_time(end_at, tz_name)[1],
        "signups": list(signups),
        "eligibleMembers": _eligible_slot_members(roster, signups),
        "errorId": _safe_error_id("kw-slot-error", str(slot["slotId"])),
    }


def _can_cancel_event(ev: Mapping[str, Any]) -> bool:
    return str(ev.get("storedStatus", ev["status"])) in _UNLOCKED_STATUSES


def _render_slots(
    req: HttpRequest,
    *,
    stale_warning: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    unit_ctx, uc_ctx, ev_ctx, detail = _load_event_detail(req, sections=frozenset({"slots"}))
    tz_name = str(detail["timezone"])
    by_slot = _active_signups_by_slot(detail["signups"])
    roster = detail["activeRosterMembers"]
    slots = [
        _decorate_admin_slot(slot, by_slot.get(str(slot["slotId"]), []), tz_name, roster) for slot in ev_ctx["slots"]
    ]
    status = str(ev_ctx["status"])
    unlocked = status in _UNLOCKED_STATUSES
    return render_ui(
        "show_and_sell/slots.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        timezone=tz_name,
        event_date=ev_ctx["editDate"],
        default_start_time=ev_ctx["editStartTime"],
        default_end_time=ev_ctx["editEndTime"],
        slots=slots,
        existing_windows_json=json.dumps([f"{s['startTimeInput']}-{s['endTimeInput']}" for s in slots]),
        active_roster=roster,
        can_edit_slots=unlocked,
        can_cancel_event=_can_cancel_event(ev_ctx),
        can_manage_signups=unlocked,
        can_add_scouts=unlocked,
        can_edit_settings=bool(ev_ctx.get("canReschedule", unlocked)),
        stale_warning=stale_warning,
        new_idempotency_key=_new_idempotency_key,
    )


def _is_uc_tab_target(req: HttpRequest) -> bool:
    return str(req.headers.get("hx-target") or "").lstrip("#") == "kw-uc-tab-panel"


def _render_after_event_mutation(
    req: HttpRequest,
    meta: Mapping[str, Any],
    uc: Mapping[str, Any],
    *,
    stale_warning: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    if _is_uc_tab_target(req):
        return _render_unit_list(
            req,
            meta,
            uc,
            error_message=stale_warning,
            status_code=status_code,
            extra_headers=extra_headers,
        )
    return _render_slots(req, stale_warning=stale_warning, status_code=status_code, extra_headers=extra_headers)


def _run_event_mutation(
    req: HttpRequest,
    meta: Mapping[str, Any],
    uc: Mapping[str, Any],
    action: Callable[[], Any],
    toast_msg: str,
) -> HttpResponse:
    try:
        action()
    except AppError as exc:
        if _is_stale_conflict(exc):
            target_panel = "kw-uc-tab-panel" if _is_uc_tab_target(req) else "kw-ss-tab-panel"
            return _render_after_event_mutation(
                req,
                meta,
                uc,
                stale_warning=_STALE_EVENT_WARNING,
                status_code=409,
                extra_headers=_stale_headers(target_panel),
            )
        raise
    return with_toast(_render_after_event_mutation(req, meta, uc), toast_msg)


def _ui_event_slots(req: HttpRequest) -> HttpResponse:
    return _render_slots(req)


def _apply_edit_window(payload: dict[str, Any], data: Mapping[str, Any], tz_name: str) -> None:
    if data.get("preserveOriginalWindow") == "1":
        return
    date_s = _opt_text(data, "date")
    if date_s is not None:
        payload["startAt"] = parse_local_date_time_in_tz(date_s, str(data.get("startTime") or ""), tz_name)
        payload["endAt"] = parse_local_date_time_in_tz(date_s, str(data.get("endTime") or ""), tz_name)
    elif "startAt" in data or "endAt" in data:
        payload["startAt"] = data.get("startAt")
        payload["endAt"] = data.get("endAt")


def _event_settings_payload(data: Mapping[str, Any], tz_name: str) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
        "locationName": data.get("locationName"),
        "address": _opt_text(data, "address"),
    }
    if data.get("splitMethod") is not None:
        payload["splitMethod"] = data["splitMethod"]
    if "weOweEnabled" in data:
        payload["weOweEnabled"] = parse_bool_field(data, "weOweEnabled")
    _apply_edit_window(payload, data, tz_name)
    _copy_opt_idempotency(payload, data)
    return payload


def _ui_update_settings(req: HttpRequest) -> HttpResponse:
    meta, uc, _ = _load_scoped_event_for_admin(req)
    data = parse_request_data(req)
    payload = _event_settings_payload(data, str(meta.get("timezone", "")))
    return _run_event_mutation(
        req,
        meta,
        uc,
        lambda: update_show_and_sell(child_request(req, body=payload)),
        "Event settings updated",
    )


def _ui_cancel_event(req: HttpRequest) -> HttpResponse:
    meta, uc, _ = _load_scoped_event_for_admin(req)
    data = parse_request_data(req)
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
    }
    reason = _opt_text(data, "reason")
    if reason is not None:
        payload["reason"] = reason
    _copy_opt_idempotency(payload, data)
    return _run_event_mutation(
        req,
        meta,
        uc,
        lambda: cancel_show_and_sell(child_request(req, body=payload)),
        "Event cancelled",
    )


def _single_slot_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "startTime": data.get("startTime"),
        "endTime": data.get("endTime"),
        "capacity": parse_int_field(data, "capacity", "capacity", minimum=1, maximum=100),
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
    }
    slot_id = _opt_text(data, "slotId")
    if slot_id is not None:
        payload["slotId"] = slot_id
    event_date = _opt_text(data, "eventDate")
    if event_date is not None:
        payload["eventDate"] = event_date
    _copy_opt_idempotency(payload, data)
    return payload


def _ui_update_slots(req: HttpRequest) -> HttpResponse:
    meta, uc, _ = _load_scoped_event_for_admin(req)
    data = parse_request_data(req)
    raw_list = _extract_dict_list(data.get("slots"), "slots")
    if raw_list is not None:
        payload: dict[str, Any] = {
            "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
            "slots": raw_list,
        }
        _copy_opt_idempotency(payload, data)
        return _run_event_mutation(
            req,
            meta,
            uc,
            lambda: update_show_and_sell_slots(child_request(req, body=payload)),
            "Slots updated",
        )
    upsert_payload = _single_slot_payload(data)
    return _run_event_mutation(
        req,
        meta,
        uc,
        lambda: upsert_show_and_sell_slot(child_request(req, body=upsert_payload)),
        "Slot saved",
    )


def _ui_bulk_slots(req: HttpRequest) -> HttpResponse:
    meta, uc, _ = _load_scoped_event_for_admin(req)
    data = parse_request_data(req)
    payload: dict[str, Any] = {
        "startTime": data.get("startTime"),
        "endTime": data.get("endTime"),
        "durationMinutes": parse_int_field(data, "durationMinutes", "durationMinutes", minimum=5, maximum=720),
        "capacity": parse_int_field(data, "capacity", "capacity", default=2, minimum=1, maximum=100),
        "remainderMode": data.get("remainderMode") or "SKIP",
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
    }
    _copy_opt_idempotency(payload, data)
    return _run_event_mutation(
        req,
        meta,
        uc,
        lambda: bulk_generate_show_and_sell_slots(child_request(req, body=payload)),
        "Slots generated",
    )


def _ui_delete_slot(req: HttpRequest) -> HttpResponse:
    meta, uc, _ = _load_scoped_event_for_admin(req)
    data = parse_request_data(req)
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
    }
    _copy_opt_idempotency(payload, data)
    return _run_event_mutation(
        req,
        meta,
        uc,
        lambda: delete_show_and_sell_slot(child_request(req, body=payload)),
        "Slot deleted",
    )


def _ui_admin_signup(req: HttpRequest) -> HttpResponse:
    _load_scoped_event_for_admin(req)
    data = parse_request_data(req)
    payload: dict[str, Any] = {"profileId": data.get("profileId")}
    _copy_opt_idempotency(payload, data)
    create_slot_signup(child_request(req, body=payload))
    return with_toast(_render_slots(req), "Scout signed up for slot")


def _ui_admin_cancel_signup(req: HttpRequest) -> HttpResponse:
    _load_scoped_event_for_admin(req)
    cancel_slot_signup(child_request(req))
    return with_toast(_render_slots(req), "Signup cancelled")


def _ui_confirm_signup_work(req: HttpRequest) -> HttpResponse:
    meta, uc, _ = _load_scoped_event_for_admin(req)
    data = parse_request_data(req)
    payload: dict[str, Any] = {
        "actualMinutes": parse_int_field(data, "actualMinutes", "actualMinutes", minimum=0),
    }
    if _opt_text(data, "expectedVersion") is not None:
        payload["expectedVersion"] = parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1)
    _copy_opt_idempotency(payload, data)
    return _run_event_mutation(
        req,
        meta,
        uc,
        lambda: confirm_signup_work(child_request(req, body=payload)),
        "Work minutes confirmed",
    )


def _slot_duration_minutes(start_at: str, end_at: str) -> int:
    start_dt = datetime.fromisoformat(start_at.replace("Z", "+00:00"))
    end_dt = datetime.fromisoformat(end_at.replace("Z", "+00:00"))
    return max(0, int((end_dt - start_dt).total_seconds() // 60))


def _work_rows(ev_ctx: Mapping[str, Any], signups: Sequence[Mapping[str, Any]], tz_name: str) -> list[dict[str, Any]]:
    by_slot = _active_signups_by_slot(signups)
    rows: list[dict[str, Any]] = []
    for slot in common.as_list(ev_ctx, "slots"):
        for su in by_slot.get(str(slot["slotId"]), []):
            duration = _slot_duration_minutes(str(slot["startAt"]), str(slot["endAt"]))
            rows.append(
                {
                    "profileId": str(su["profileId"]),
                    "slotId": str(slot["slotId"]),
                    "sellerName": str(su.get("sellerName") or su["profileId"]),
                    "slotWindow": format_time_range_in_timezone(str(slot["startAt"]), str(slot["endAt"]), tz_name),
                    "durationMinutes": duration,
                    "actualMinutes": int(su.get("actualMinutes") or 0),
                }
            )
    return rows


def _render_work(
    req: HttpRequest,
    *,
    stale_warning: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    unit_ctx, uc_ctx, ev_ctx, detail = _load_event_detail(req, sections=frozenset({"slots"}))
    tz_name = str(detail["timezone"])
    rows = _work_rows(ev_ctx, detail["signups"], tz_name)
    total_minutes = sum(int(r["actualMinutes"]) for r in rows)
    eff_status = str(ev_ctx["status"])
    return render_ui(
        "show_and_sell/work.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        timezone=tz_name,
        effective_status=eff_status,
        work_rows=rows,
        total_confirmed_minutes=total_minutes,
        work_allowed=eff_status in _WORK_STATUSES,
        stale_warning=stale_warning,
        new_idempotency_key=_new_idempotency_key,
    )


def _ui_event_work(req: HttpRequest) -> HttpResponse:
    return _render_work(req)


def _parallel_work_entry(
    profile_ids: Sequence[str], sids: Sequence[str], mins: Sequence[str], idx: int
) -> dict[str, Any]:
    return {
        "profileId": profile_ids[idx].strip(),
        "slotId": _at(sids, idx).strip(),
        "actualMinutes": parse_int_field(
            {"actualMinutes": _at(mins, idx)}, "actualMinutes", "actualMinutes", minimum=0
        ),
    }


def _json_work_entry(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "profileId": str(item.get("profileId") or ""),
        "slotId": str(item.get("slotId") or ""),
        "actualMinutes": parse_int_field(item, "actualMinutes", "actualMinutes", minimum=0),
    }


def _parse_work_entries(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    parsed = _extract_dict_list(data.get("entries"), "entries")
    if parsed is not None:
        return [_json_work_entry(item) for item in parsed]
    profile_ids = _as_raw_str_list(data.get("profileId"))
    sids = _as_raw_str_list(data.get("slotId"))
    mins = _as_raw_str_list(data.get("actualMinutes"))
    return [_parallel_work_entry(profile_ids, sids, mins, idx) for idx in range(len(profile_ids))]


def _ui_confirm_batch_work(req: HttpRequest) -> HttpResponse:
    _load_scoped_event_for_admin(req)
    data = parse_request_data(req)
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
        "entries": _parse_work_entries(data),
    }
    _copy_opt_idempotency(payload, data)
    try:
        confirm_show_and_sell_work(child_request(req, body=payload))
    except AppError as exc:
        if _is_stale_conflict(exc):
            return _render_work(
                req,
                stale_warning=_STALE_EVENT_WARNING,
                status_code=409,
                extra_headers=_stale_headers("kw-ss-tab-panel"),
            )
        raise
    return with_toast(_render_work(req), "Work confirmation saved")


def _alloc_qty_pair(raw_pid: str, raw_qty: str, qty_key: str) -> dict[str, Any]:
    pid = raw_pid.strip()
    if not pid:
        raise AppError(ErrorCode.INVALID_INPUT, "productId is required")
    return {"productId": pid, qty_key: parse_int_field({qty_key: raw_qty.strip()}, qty_key, qty_key, minimum=0)}


def _parse_alloc_pairs(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    parsed = _extract_dict_list(data.get("allocations"), "allocations")
    if parsed is not None:
        return parsed
    product_ids = _as_raw_str_list(data.get("productId"))
    qty_key = "remainingQty" if data.get("remainingQty") is not None else "allocatedQty"
    quantities = _as_raw_str_list(data.get(qty_key))
    return [_alloc_qty_pair(pid, _at(quantities, idx), qty_key) for idx, pid in enumerate(product_ids)]


def _merge_alloc_warnings(
    primary: Sequence[Mapping[str, Any]], extra: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    merged: list[dict[str, Any]] = []
    for row in (*primary, *extra):
        key = (str(row.get("code") or ""), str(row.get("productId") or ""))
        if key not in seen:
            seen.add(key)
            merged.append(dict(row))
    return merged


def _render_allocations(
    req: HttpRequest,
    *,
    extra_warnings: Sequence[Mapping[str, Any]] = (),
    stale_warning: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    unit_ctx, uc_ctx, ev_ctx, detail = _load_event_detail(req, sections=frozenset({"allocations"}))
    warnings = _merge_alloc_warnings(detail["overAssignmentWarnings"], extra_warnings)
    return render_ui(
        "show_and_sell/allocations.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        allocations=detail["products"],
        warnings=warnings,
        stale_warning=stale_warning,
        can_edit_allocations=str(ev_ctx["status"]) in _UNLOCKED_STATUSES,
        new_idempotency_key=_new_idempotency_key,
    )


def _ui_event_allocations(req: HttpRequest) -> HttpResponse:
    return _render_allocations(req)


def _ui_set_allocations(req: HttpRequest) -> HttpResponse:
    _load_scoped_event_for_admin(req)
    data = parse_request_data(req)
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
        "allocations": _parse_alloc_pairs(data),
    }
    _copy_opt_idempotency(payload, data)
    try:
        res = parse_json_response(set_event_allocations(child_request(req, body=payload)))
    except AppError as exc:
        if _is_stale_conflict(exc):
            return _render_allocations(
                req,
                stale_warning=_STALE_EVENT_WARNING,
                status_code=409,
                extra_headers=_stale_headers("kw-ss-tab-panel"),
            )
        raise
    post_warnings = [dict(w) for w in res.get("warnings") or []]
    toast_msg = "Allocations saved with sequential over-assignment warnings" if post_warnings else "Allocations updated"
    severity = "warning" if post_warnings else "success"
    return with_toast(_render_allocations(req, extra_warnings=post_warnings), toast_msg, severity=severity)


def _custom_payment_options(payment_methods: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"displayName": str(pm["displayName"]), "qrCodeUrl": pm.get("qrCodeUrl"), "isActive": pm.get("isActive", True)}
        for pm in payment_methods
        if not pm.get("isBuiltIn") and pm.get("isActive", True) is not False
    ]


def _effective_alloc_remaining(
    allocations: Sequence[Mapping[str, Any]],
    *,
    is_reopened: bool,
    sales: Sequence[Mapping[str, Any]],
) -> dict[str, int]:
    if not is_reopened:
        return {str(a["productId"]): int(a["remainingQty"]) for a in allocations}
    sold_by_pid = common.sold_immediate_by_product(sales)
    return {
        str(a["productId"]): max(0, int(a.get("allocatedQty", 0)) - sold_by_pid.get(str(a["productId"]), 0))
        for a in allocations
    }


def _sales_desk_products(
    products: Sequence[Mapping[str, Any]],
    allocations: Sequence[Mapping[str, Any]],
    *,
    is_reopened: bool = False,
    sales: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    alloc_by_pid = _effective_alloc_remaining(allocations, is_reopened=is_reopened, sales=sales)
    out: list[dict[str, Any]] = []
    for prod in products:
        pid = str(prod["productId"])
        cap = alloc_by_pid.get(pid, 0)
        out.append(
            {
                "productId": pid,
                "productName": str(prod.get("productName") or pid),
                "priceCents": int(prod.get("priceCents", 0)),
                "remainingQty": cap,
                "remainingAllocation": cap,
            }
        )
    return out


def _sale_edit_item(line: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "productId": str(line["productId"]),
        "immediateQty": int(line.get("immediateQty") or 0),
        "weOweQty": int(line.get("weOweQty") or 0),
    }


def _str_or_empty(value: Any) -> str:
    return str(value) if value else ""


def _sale_edit_payload(sale: Mapping[str, Any], payment_display: str, other_details: Any) -> dict[str, Any]:
    return {
        "saleId": str(sale["saleId"]),
        "saleAt": str(sale["saleAt"]),
        "revision": int(sale.get("revision", 1)),
        "paymentMethod": payment_display,
        "otherDetails": _str_or_empty(other_details),
        "buyerName": _str_or_empty(sale.get("buyerName")),
        "buyerPhone": _str_or_empty(sale.get("buyerPhone")),
        "buyerEmail": _str_or_empty(sale.get("buyerEmail")),
        "items": [_sale_edit_item(ln) for ln in common.as_list(sale, "lineItems")],
    }


def _decorate_sale_row(sale: Mapping[str, Any], tz_name: str) -> dict[str, Any]:
    snap = common.as_dict(sale, "paymentMethodSnapshot")
    payment_display = str(snap.get("displayName", ""))
    other_details = snap.get("otherDetails")
    return {
        **dict(sale),
        "buyerDisplayName": str(sale.get("buyerName") or "Walk-up"),
        "saleAtLocal": format_unit_local_datetime(str(sale["saleAt"]), tz_name),
        "paymentDisplayName": payment_display,
        "otherDetails": other_details,
        "statusClass": _status_class(str(sale["status"])),
        "statusLabel": str(sale["status"]).replace("_", " ").title(),
        "editPayload": _sale_edit_payload(sale, payment_display, other_details),
    }


def _sale_item_labels(sale: Mapping[str, Any], prods: Mapping[str, Mapping[str, Any]]) -> list[str]:
    return [common._print_line_label(ln, prods) for ln in common.as_list(sale, "lineItems") if isinstance(ln, Mapping)]


def _ui_event_sales(req: HttpRequest) -> HttpResponse:
    unit_ctx, uc_ctx, ev_ctx, detail = _load_event_detail(req, sections=frozenset({"sales"}))
    tz_name = str(detail["timezone"])
    config = {
        "showAndSellId": ev_ctx["showAndSellId"],
        "status": ev_ctx["status"],
        "startAt": ev_ctx["startAt"],
        "endAt": ev_ctx["endAt"],
        "timezone": tz_name,
        "weOweEnabled": bool(ev_ctx["weOweEnabled"]),
        "eventVersion": int(ev_ctx["version"]),
        "products": _sales_desk_products(
            detail["products"],
            detail["allocations"],
            is_reopened=ev_ctx["status"] == "REOPENED",
            sales=detail["sales"],
        ),
        "paymentMethods": _custom_payment_options(detail["paymentMethods"]),
    }
    prods = {str(p["productId"]): p for p in detail["products"]}
    sales = []
    for s in detail["sales"]:
        row = _decorate_sale_row(s, tz_name)
        row["itemLabels"] = _sale_item_labels(s, prods)
        sales.append(row)
    return render_ui(
        "show_and_sell/sales.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        sales_desk_config=config,
        sales=sales,
        can_void_sales=str(ev_ctx["status"]) in _WORK_STATUSES,
    )


def _print_products(
    products: Sequence[Mapping[str, Any]], allocations: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    alloc_by_pid = {str(a["productId"]): int(a["allocatedQty"]) for a in allocations}
    return [
        {
            "productName": str(prod.get("productName") or prod["productId"]),
            "priceCents": int(prod.get("priceCents", 0)),
            "allocatedQty": alloc_by_pid.get(str(prod["productId"]), 0),
        }
        for prod in products
    ]


def _print_payment_methods(payment_methods: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"displayName": str(pm["displayName"]), "qrCodeUrl": pm.get("qrCodeUrl")}
        for pm in payment_methods
        if pm.get("isActive", True) is not False
    ]


def _ui_event_print(req: HttpRequest) -> HttpResponse:
    unit_ctx, uc_ctx, ev_ctx, detail = _load_event_detail(req, sections=frozenset({"print"}))
    tz_name = str(detail["timezone"])
    config = {
        "locationName": ev_ctx["locationName"],
        "address": ev_ctx.get("address"),
        "dateRange": format_window_in_timezone(str(ev_ctx["startAt"]), str(ev_ctx["endAt"]), tz_name),
        "unitTimezone": tz_name,
        "products": _print_products(detail["products"], detail["allocations"]),
        "paymentMethods": _print_payment_methods(detail["paymentMethods"]),
        "activeSales": [
            {**dict(s), "saleAt": format_unit_local_datetime(str(s["saleAt"]), tz_name)} for s in detail["activeSales"]
        ],
    }
    return render_ui(
        "show_and_sell/print.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        print_config=config,
    )


def _prior_return_lines(finalizations: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    if not finalizations:
        return {}
    return {
        str(line["productId"]): line
        for line in common.as_list(finalizations[0], "returnLines")
        if line.get("productId") and line.get("actualReturnQty") is not None
    }


def _return_products(
    products: Sequence[Mapping[str, Any]],
    allocations: Sequence[Mapping[str, Any]],
    sales: Sequence[Mapping[str, Any]],
    finalizations: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    alloc_by_pid = {str(a["productId"]): int(a["allocatedQty"]) for a in allocations}
    sold_by_pid = common.sold_immediate_by_product(sales)
    prior_by_pid = _prior_return_lines(finalizations)
    out: list[dict[str, Any]] = []
    for prod in products:
        pid = str(prod["productId"])
        allocated = alloc_by_pid.get(pid, 0)
        sold = sold_by_pid.get(pid, 0)
        expected = max(0, allocated - sold)
        prior_line = prior_by_pid.get(pid)
        row: dict[str, Any] = {
            "productId": pid,
            "productName": str(prod.get("productName") or pid),
            "allocatedQty": allocated,
            "soldImmediateQty": sold,
            "expectedReturnQty": expected,
            "actualReturnQty": int(prior_line["actualReturnQty"]) if prior_line is not None else expected,
        }
        prior_reason = str(prior_line.get("varianceReason") or "").strip() if prior_line is not None else ""
        if prior_reason:
            row["varianceReason"] = prior_reason
        out.append(row)
    return out


def _accumulate_scout_minutes(totals: dict[str, dict[str, Any]], row: Mapping[str, Any]) -> None:
    pid = str(row["profileId"])
    entry = totals.setdefault(
        pid, {"profileId": pid, "displayName": str(row.get("sellerName") or pid), "actualMinutes": 0}
    )
    entry["actualMinutes"] += int(row.get("actualMinutes") or 0)


def _eligible_scouts(signups: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    totals: dict[str, dict[str, Any]] = {}
    for row in signups:
        if row.get("status") == "ACTIVE":
            _accumulate_scout_minutes(totals, row)
    return sorted((e for e in totals.values() if e["actualMinutes"] > 0), key=lambda e: e["profileId"])


def _find_approved_snapshot(
    ev_ctx: Mapping[str, Any], history: Sequence[Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    approved_id = ev_ctx.get("approvedFinalizationId")
    if not approved_id:
        return None
    for item in history:
        if item.get("finalizationId") == approved_id:
            return item
    return None


def _decorate_finalization(fin: Mapping[str, Any], scout_names: Mapping[str, str], tz_name: str) -> dict[str, Any]:
    credits = [
        {**dict(c), "displayName": scout_names.get(str(c["profileId"]), str(c["profileId"]))}
        for c in common.as_list(fin, "credits")
    ]
    warnings = [dict(w) for w in common.as_list(fin, "warnings") if isinstance(w, Mapping)]
    return {
        **dict(fin),
        "statusClass": _status_class(str(fin.get("status", ""))),
        "statusLabel": str(fin.get("status", "")).replace("_", " ").title(),
        "approvedAtLocal": format_unit_local_datetime(str(fin.get("approvedAt", "")), tz_name),
        "credits": credits,
        "warnings": warnings,
    }


def _build_finalization_config(
    ev_ctx: Mapping[str, Any],
    detail: Mapping[str, Any],
    finalizations: Sequence[Mapping[str, Any]],
    history: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    config: dict[str, Any] = {
        "showAndSellId": ev_ctx["showAndSellId"],
        "status": str(ev_ctx["storedStatus"]),
        "effectiveStatus": str(ev_ctx["effectiveStatus"]),
        "eventStatus": str(ev_ctx["storedStatus"]),
        "unitTimezone": str(detail["unitTimezone"]),
        "openWeOweCents": int(detail["openWeOweCents"]),
        "openWeOweCount": int(detail["openWeOweCount"]),
        "unassignedCents": int(detail["splitPreview"]["unassignedCents"]),
        "confirmedMinutes": int(detail["splitPreview"]["totalWorkedMinutes"]),
        "eventVersion": int(ev_ctx["version"]),
        "splitMethod": ev_ctx["splitMethod"],
        "wholePoolCents": int(detail["splitPreview"]["wholePoolCents"]),
        "calculatedExpectedCashCents": int(detail["cashExpectedCents"]),
        "returnProducts": _return_products(detail["products"], detail["allocations"], detail["sales"], finalizations),
        "eligibleScouts": _eligible_scouts(detail["signups"]),
        "roundingDraftByProfileId": ev_ctx["roundingDraftByProfileId"],
        "isReopen": str(ev_ctx["storedStatus"]) == "REOPENED",
    }
    approved = _find_approved_snapshot(ev_ctx, history)
    if approved is not None:
        config["approvedFinalizationVersion"] = int(approved["versionNumber"])
        config["approvedSnapshot"] = dict(approved)
    return config


def _ui_event_finalization(req: HttpRequest) -> HttpResponse:
    unit_ctx, uc_ctx, ev_ctx, detail = _load_event_detail(req, sections=frozenset({"finalization"}))
    tz_name = str(detail["timezone"])
    finalizations = detail["finalizations"]
    scout_names = {str(s["profileId"]): str(s.get("sellerName") or s["profileId"]) for s in detail["signups"]}
    history = [_decorate_finalization(fin, scout_names, tz_name) for fin in finalizations]
    config = _build_finalization_config(ev_ctx, detail, finalizations, history)
    return render_ui(
        "show_and_sell/finalization.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        finalization_config=config,
        finalizations=history,
        latest_warnings=history[0]["warnings"] if history else [],
    )


# Static routes MUST be registered BEFORE /{showAndSellId}; /slots/bulk BEFORE /slots/{slotId}/delete.
_UI_ROUTE_TABLE = (
    ("GET", "/api/ui/show-and-sells/hub", _ui_hub),
    ("GET", "/api/ui/show-and-sells/hub/{showAndSellId}", _ui_hub_detail),
    ("POST", "/api/ui/show-and-sells/hub/{showAndSellId}/slots/{slotId}/signup", _ui_hub_signup),
    ("POST", "/api/ui/show-and-sells/hub/{showAndSellId}/slots/{slotId}/cancel", _ui_hub_cancel),
    ("GET", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}", _ui_unit_list),
    ("POST", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}", _ui_create_event),
    ("GET", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}/we-owe", _ui_we_owe),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/reserve", _ui_we_owe_reserve),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/release", _ui_we_owe_release),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/fulfill", _ui_we_owe_fulfill),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/shell", _ui_event_shell),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/slots", _ui_event_slots),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/settings", _ui_update_settings),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/cancel", _ui_cancel_event),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/bulk", _ui_bulk_slots),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots", _ui_update_slots),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/delete", _ui_delete_slot),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups", _ui_admin_signup),
    (
        "POST",
        "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/cancel",
        _ui_admin_cancel_signup,
    ),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/work", _ui_confirm_signup_work),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/work", _ui_event_work),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/work", _ui_confirm_batch_work),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/allocations", _ui_event_allocations),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/allocations", _ui_set_allocations),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/sales", _ui_event_sales),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/print", _ui_event_print),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/finalization", _ui_event_finalization),
)


def register_ui_routes(router: Router) -> None:
    for method, pattern, handler in _UI_ROUTE_TABLE:
        router.route(method, pattern, auth="cognito", require_mfa=False, cache_control=_NO_STORE)(handler)
