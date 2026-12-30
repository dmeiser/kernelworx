# cspell:ignore reswap retarget
from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import show_sell_common as common
from .show_sell_events_ops import (
    cancel_show_and_sell,
    create_show_and_sell,
    get_show_and_sell,
    list_show_and_sells,
    update_show_and_sell,
    update_show_and_sell_slots,
)
from .show_sell_sales_ops import (
    cancel_we_owe,
    fulfill_we_owe,
    list_we_owe,
    release_we_owe,
    reserve_we_owe,
)
from .show_sell_signups_ops import (
    _load_campaign_by_id,
    _require_profile_write,
    cancel_slot_signup,
    confirm_signup_work,
    create_slot_signup,
    list_campaign_opportunities,
    set_event_allocations,
)

if TYPE_CHECKING:  # pragma: no cover
    from src.utils import unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router
    from src.utils.jinja import url_id
    from src.utils.ui_helpers import (
        child_request,
        format_unit_local_datetime,
        parse_bool_field,
        parse_int_field,
        parse_json_response,
        parse_request_data,
        render_ui,
        with_toast,
    )
else:  # pragma: no cover
    try:
        from utils import unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router
        from utils.jinja import url_id
        from utils.ui_helpers import (
            child_request,
            format_unit_local_datetime,
            parse_bool_field,
            parse_int_field,
            parse_json_response,
            parse_request_data,
            render_ui,
            with_toast,
        )
    except ModuleNotFoundError:
        from ..utils import unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router
        from ..utils.jinja import url_id
        from ..utils.ui_helpers import (
            child_request,
            format_unit_local_datetime,
            parse_bool_field,
            parse_int_field,
            parse_json_response,
            parse_request_data,
            render_ui,
            with_toast,
        )

_NO_STORE = "no-store"
_SS_TABS = frozenset({"slots", "allocations", "sales", "print", "finalization", "report"})
_STALE_SUB_CODES = frozenset({"VERSION_MISMATCH", "WE_OWE_VERSION_STALE"})
_STALE_EVENT_WARNING = "This Show & Sell event was updated elsewhere. The view has been refreshed — please try again."
_STALE_WE_OWE_WARNING = "This We Owe obligation was updated elsewhere. The view has been refreshed — please try again."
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
    return raw if raw in _SS_TABS else "slots"


def _new_idempotency_key() -> str:
    return str(uuid.uuid4())


def _safe_error_id(prefix: str, item_id: str) -> str:
    return f"{prefix}-{item_id.encode('utf-8').hex()}"


def _zone(tz_name: str) -> ZoneInfo | Any:
    try:
        return ZoneInfo(tz_name) if tz_name else UTC
    except ZoneInfoNotFoundError, ValueError:
        return UTC


def _is_stale_conflict(exc: AppError) -> bool:
    return exc.error_code == ErrorCode.CONFLICT and exc.details.get("subcode") in _STALE_SUB_CODES


def _stale_headers(panel_id: str) -> dict[str, str]:
    return {"HX-Retarget": f"#{panel_id}", "HX-Reswap": "innerHTML"}


def _localize_naive_wall_clock(parsed: datetime, tz_name: str, label: str) -> str:
    tz = _zone(tz_name)
    utc_dt = parsed.replace(tzinfo=tz).astimezone(UTC)
    if utc_dt.astimezone(tz).replace(tzinfo=None) != parsed:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} does not exist in timezone {tz_name}")
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_iso_datetime_text(raw: Any, label: str) -> str:
    text = raw.strip() if isinstance(raw, str) else ""
    if not text:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is required")
    if "T" not in text:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must include a time")
    return text


def _to_utc_iso(raw: Any, tz_name: str, label: str) -> str:
    text = _require_iso_datetime_text(raw, label)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is not a valid date/time") from None
    if parsed.tzinfo is not None:
        return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return _localize_naive_wall_clock(parsed, tz_name, label)


def _to_local_input(iso_utc: str, tz_name: str) -> str:
    try:
        parsed = datetime.fromisoformat(str(iso_utc).strip())
    except ValueError:
        return ""
    utc_dt = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed
    return utc_dt.astimezone(_zone(tz_name)).strftime("%Y-%m-%dT%H:%M")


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


def _has_present_field(data: Mapping[str, Any], key: str) -> bool:
    if key not in data or data[key] is None:
        return False
    return not (isinstance(data[key], str) and not data[key].strip())


def _copy_opt_idempotency(payload: dict[str, Any], data: Mapping[str, Any]) -> None:
    key = _opt_text(data, "idempotencyKey")
    if key is not None:
        payload["idempotencyKey"] = key


def _copy_opt_reason(payload: dict[str, Any], data: Mapping[str, Any]) -> None:
    reason = _opt_text(data, "reason")
    if reason is not None:
        payload["reason"] = reason


def _cleaned_str_items(raw: list[Any]) -> list[str]:
    return [text for v in raw if (text := str(v).strip())]


def _as_str_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return _cleaned_str_items(raw)
    cleaned = raw.strip() if isinstance(raw, str) else ""
    return [cleaned] if cleaned else []


def _as_raw_str_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(v) for v in raw]
    if isinstance(raw, str):
        return [raw]
    return []


def _parse_json_list(raw: str, label: str) -> list[Any]:
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be valid JSON") from None
    if not isinstance(parsed, list):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a list")
    return parsed


def _at(values: Sequence[str], idx: int, default: str = "") -> str:
    return values[idx] if idx < len(values) else default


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


def _normalize_json_slot(item: dict[str, Any], tz_name: str) -> dict[str, Any]:
    out = dict(item)
    if "startAt" in out:
        out["startAt"] = _to_utc_iso(out["startAt"], tz_name, "slotStartAt")
    if "endAt" in out:
        out["endAt"] = _to_utc_iso(out["endAt"], tz_name, "slotEndAt")
    return out


def _slot_row_from_parallel(
    labels: Sequence[str],
    starts: Sequence[str],
    ends: Sequence[str],
    caps: Sequence[str],
    ids_list: Sequence[str],
    idx: int,
    tz_name: str,
    *,
    assign_id: bool,
) -> dict[str, Any]:
    label = labels[idx].strip()
    if not label:
        raise AppError(ErrorCode.INVALID_INPUT, "Slot label is required")
    raw_id = _at(ids_list, idx).strip()
    cap = parse_int_field({"capacity": _at(caps, idx).strip()}, "capacity", "Slot capacity", minimum=1)
    row: dict[str, Any] = {
        "label": label,
        "startAt": _to_utc_iso(_at(starts, idx).strip(), tz_name, "slotStartAt"),
        "endAt": _to_utc_iso(_at(ends, idx).strip(), tz_name, "slotEndAt"),
        "capacity": cap,
    }
    slot_id = raw_id or (f"SLOT#{uuid.uuid4()}" if assign_id else "")
    if slot_id:
        row["slotId"] = slot_id
    return row


def _parse_slots(data: Mapping[str, Any], tz_name: str, *, assign_id: bool) -> list[dict[str, Any]]:
    parsed = _extract_dict_list(data.get("slots"), "slots")
    if parsed is not None:
        return [_normalize_json_slot(row, tz_name) for row in parsed]
    labels = _as_raw_str_list(data.get("slotLabel"))
    starts = _as_raw_str_list(data.get("slotStartAt"))
    ends = _as_raw_str_list(data.get("slotEndAt"))
    caps = _as_raw_str_list(data.get("slotCapacity"))
    ids_list = _as_raw_str_list(data.get("slotId"))
    return [
        _slot_row_from_parallel(labels, starts, ends, caps, ids_list, idx, tz_name, assign_id=assign_id)
        for idx in range(len(labels))
    ]


def _alloc_pair_from_parallel(raw_pid: str, raw_qty: str) -> dict[str, Any]:
    pid = raw_pid.strip()
    if not pid:
        raise AppError(ErrorCode.INVALID_INPUT, "productId is required")
    qty = parse_int_field({"allocatedQty": raw_qty.strip()}, "allocatedQty", "allocatedQty", minimum=0)
    return {"productId": pid, "allocatedQty": qty}


def _parse_alloc_pairs(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    parsed = _extract_dict_list(data.get("allocations"), "allocations")
    if parsed is not None:
        return parsed
    product_ids = _as_raw_str_list(data.get("productId"))
    quantities = _as_raw_str_list(data.get("allocatedQty"))
    return [_alloc_pair_from_parallel(pid, _at(quantities, idx)) for idx, pid in enumerate(product_ids)]


def _decorate_event_summary(ev: Mapping[str, Any], tz_name: str) -> dict[str, Any]:
    start_local = format_unit_local_datetime(str(ev["startAt"]), tz_name)
    end_local = format_unit_local_datetime(str(ev["endAt"]), tz_name)
    return {
        **dict(ev),
        "startLocal": start_local,
        "endLocal": end_local,
        "dateRange": f"{start_local} - {end_local}",
        "statusClass": _status_class(str(ev["status"])),
    }


def _render_unit_list(
    req: HttpRequest,
    meta: Mapping[str, Any],
    uc: Mapping[str, Any],
    *,
    error_message: str | None = None,
    status_code: int = 200,
    oob_show_we_owe: bool = False,
) -> HttpResponse:
    catalog_name, prods = _load_catalog(str(uc["catalogId"]))
    unit_ctx, uc_ctx = _uc_header_ctx(meta, uc, catalog_name)
    tz_name = unit_ctx["timezone"]
    data = parse_json_response(list_show_and_sells(child_request(req), verified_uc=(dict(meta), dict(uc))))
    events = [_decorate_event_summary(ev, tz_name) for ev in data["events"]]
    products = sorted(prods.values(), key=lambda p: str(p.get("productName") or p.get("productId", "")).casefold())
    return render_ui(
        "show_and_sell/unit_list.html",
        status_code=status_code,
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        events=events,
        products=products,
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
    payload: dict[str, Any] = {
        "locationName": data.get("locationName"),
        "address": _opt_text(data, "address"),
        "startAt": _to_utc_iso(data.get("startAt"), tz_name, "startAt"),
        "endAt": _to_utc_iso(data.get("endAt"), tz_name, "endAt"),
        "splitMethod": data.get("splitMethod"),
        "weOweEnabled": parse_bool_field(data, "weOweEnabled"),
        "productIds": _as_str_list(data.get("productIds")),
        "slots": _parse_slots(data, tz_name, assign_id=False),
    }
    _copy_opt_idempotency(payload, data)
    return payload


def _ui_create_event(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    data = parse_request_data(req)
    payload = _build_create_event_payload(data, str(meta.get("timezone", "UTC")))
    create_show_and_sell(child_request(req, body=payload))
    return with_toast(
        _render_unit_list(req, meta, uc, oob_show_we_owe=payload["weOweEnabled"]),
        "Show & Sell event created",
    )


def _decorate_obligation(
    ow: Mapping[str, Any], product_names: Mapping[str, str], sellable: Mapping[str, int]
) -> dict[str, Any]:
    pid = str(ow["productId"])
    wid = str(ow["weOweId"])
    return {
        **dict(ow),
        "productName": str(ow.get("productNameSnapshot") or product_names.get(pid, pid)),
        "sellableKernelQty": int(sellable.get(pid, 0)),
        "statusClass": _status_class(str(ow["status"])),
        "errorId": _safe_error_id("kw-we-owe-error", wid),
    }


def _render_we_owe(
    req: HttpRequest,
    meta: Mapping[str, Any],
    uc: Mapping[str, Any],
    *,
    stale_warning: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    catalog_name, _ = _load_catalog(str(uc["catalogId"]))
    unit_ctx, uc_ctx = _uc_header_ctx(meta, uc, catalog_name)
    data = parse_json_response(
        list_we_owe(
            child_request(req, path_params={"unitCampaignId": uc_ctx["unitCampaignId"]}),
            verified_uc=(dict(meta), dict(uc)),
        )
    )
    product_names = data["productNames"]
    sellable = data["sellableKernelQtyByProduct"]
    obligations = [_decorate_obligation(ow, product_names, sellable) for ow in data["obligations"]]
    return render_ui(
        "show_and_sell/we_owe.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        obligations=obligations,
        stale_warning=stale_warning,
        new_idempotency_key=_new_idempotency_key,
    )


def _ui_we_owe(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    return _render_we_owe(req, meta, uc)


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
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
        "quantity": parse_int_field(data, "quantity", "quantity", minimum=1),
    }
    if include_source:
        payload["source"] = data.get("source")
    _copy_opt_reason(payload, data)
    _copy_opt_idempotency(payload, data)
    try:
        handler(child_request(req, body=payload))
    except AppError as exc:
        if _is_stale_conflict(exc):
            return _render_we_owe(
                req,
                meta,
                uc,
                stale_warning=_STALE_WE_OWE_WARNING,
                status_code=409,
                extra_headers=_stale_headers("kw-uc-tab-panel"),
            )
        raise
    return with_toast(_render_we_owe(req, meta, uc), toast_msg)


def _ui_we_owe_reserve(req: HttpRequest) -> HttpResponse:
    return _ui_we_owe_action(req, reserve_we_owe, "Stock reserved for We Owe")


def _ui_we_owe_release(req: HttpRequest) -> HttpResponse:
    return _ui_we_owe_action(req, release_we_owe, "Reserved stock released")


def _ui_we_owe_fulfill(req: HttpRequest) -> HttpResponse:
    return _ui_we_owe_action(req, fulfill_we_owe, "We Owe fulfilled", include_source=True)


def _ui_we_owe_cancel(req: HttpRequest) -> HttpResponse:
    return _ui_we_owe_action(req, cancel_we_owe, "We Owe cancelled")


def _decorate_opp_slot(slot: Mapping[str, Any], tz_name: str) -> dict[str, Any]:
    start_local = format_unit_local_datetime(str(slot["startAt"]), tz_name)
    end_local = format_unit_local_datetime(str(slot["endAt"]), tz_name)
    return {**dict(slot), "startLocal": start_local, "endLocal": end_local, "dateRange": f"{start_local} - {end_local}"}


def _decorate_opp_event(ev: Mapping[str, Any], tz_name: str) -> dict[str, Any]:
    start_local = format_unit_local_datetime(str(ev["startAt"]), tz_name)
    end_local = format_unit_local_datetime(str(ev["endAt"]), tz_name)
    return {
        **dict(ev),
        "startLocal": start_local,
        "endLocal": end_local,
        "dateRange": f"{start_local} - {end_local}",
        "statusClass": _status_class(str(ev["status"])),
        "slots": [_decorate_opp_slot(slot, tz_name) for slot in ev["slots"]],
    }


def _require_opp_campaign_origin(caller_id: str, raw_cid: str) -> tuple[str, dict[str, Any], str, str]:
    cid, camp = _load_campaign_by_id(raw_cid)
    pid = str(camp["profileId"])
    _require_profile_write(caller_id, pid)
    origin, err = unit_auth.resolve_active_unit_origin_status(cid, camp, use_batch_get=False)
    uc_pk = str(origin.get("unitCampaignId") or "")
    if err is not None or not uc_pk:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    return cid, camp, pid, uc_pk


def _render_opportunities(
    req: HttpRequest,
    campaign_id: str,
    *,
    verified_campaign: tuple[str, dict[str, Any]] | None = None,
) -> HttpResponse:
    data = parse_json_response(
        list_campaign_opportunities(
            child_request(req, path_params={"campaignId": campaign_id}),
            verified_campaign=verified_campaign,
        )
    )
    tz_name = str(data.get("timezone") or "UTC")
    events = [_decorate_opp_event(ev, tz_name) for ev in data["events"]]
    return render_ui(
        "show_and_sell/opportunities.html",
        cache_control=_NO_STORE,
        joined=bool(data["joined"]),
        profile_id=str(data["profileId"]),
        campaign_id=str(data["campaignId"]),
        unit_display_name=data.get("unitDisplayName"),
        timezone=tz_name,
        events=events,
        new_idempotency_key=_new_idempotency_key,
    )


def _ui_opportunities(req: HttpRequest) -> HttpResponse:
    return _render_opportunities(req, req.path_params["campaignId"])


def _ui_opp_signup(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    cid, camp, pid, uc_pk = _require_opp_campaign_origin(caller_id, req.path_params["campaignId"])
    data = parse_request_data(req)
    payload: dict[str, Any] = {"profileId": pid}
    _copy_opt_idempotency(payload, data)
    create_slot_signup(
        child_request(
            req,
            path_params={"showAndSellId": req.path_params["showAndSellId"], "slotId": req.path_params["slotId"]},
            body=payload,
        ),
        participant_only=True,
        expected_uc_pk=uc_pk,
    )
    return with_toast(_render_opportunities(req, cid, verified_campaign=(cid, camp)), "Signed up for shift")


def _ui_opp_cancel(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    cid, camp, pid, uc_pk = _require_opp_campaign_origin(caller_id, req.path_params["campaignId"])
    cancel_slot_signup(
        child_request(
            req,
            path_params={
                "showAndSellId": req.path_params["showAndSellId"],
                "slotId": req.path_params["slotId"],
                "profileId": pid,
            },
        ),
        participant_only=True,
        expected_uc_pk=uc_pk,
    )
    return with_toast(_render_opportunities(req, cid, verified_campaign=(cid, camp)), "Shift signup cancelled")


def _load_event_detail(
    req: HttpRequest,
    *,
    sections: frozenset[str],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    caller_id = common.require_caller_id(req)
    meta, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    catalog_name, _ = _load_catalog(str(uc["catalogId"]))
    unit_ctx, uc_ctx = _uc_header_ctx(meta, uc, catalog_name)
    detail = parse_json_response(
        get_show_and_sell(
            child_request(req),
            verified_context=(meta, uc, event),
            sections=sections,
        )
    )
    detail["event"]["statusClass"] = _status_class(str(detail["event"]["status"]))
    return unit_ctx, uc_ctx, detail["event"], detail


def _ui_event_shell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    catalog_name, _ = _load_catalog(str(uc["catalogId"]))
    unit_ctx, uc_ctx = _uc_header_ctx(meta, uc, catalog_name)
    ev_ctx = common.format_event(event)
    ev_ctx["statusClass"] = _status_class(str(ev_ctx["status"]))
    return render_ui(
        "show_and_sell/event_shell.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        active_tab=_active_ss_tab(req.query_params.get("tab")),
    )


def _active_signups_by_slot(signups: Sequence[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_slot: dict[str, list[dict[str, Any]]] = {}
    for row in signups:
        if row.get("status") == "ACTIVE":
            by_slot.setdefault(str(row["slotId"]), []).append(dict(row))
    return by_slot


def _decorate_admin_slot(slot: Mapping[str, Any], signups: Sequence[dict[str, Any]], tz_name: str) -> dict[str, Any]:
    start_at = str(slot["startAt"])
    end_at = str(slot["endAt"])
    start_local = format_unit_local_datetime(start_at, tz_name)
    end_local = format_unit_local_datetime(end_at, tz_name)
    return {
        **dict(slot),
        "startLocal": start_local,
        "endLocal": end_local,
        "startLocalInput": _to_local_input(start_at, tz_name),
        "endLocalInput": _to_local_input(end_at, tz_name),
        "dateRange": f"{start_local} - {end_local}",
        "signups": list(signups),
        "errorId": _safe_error_id("kw-slot-error", str(slot["slotId"])),
    }


def _can_cancel_event(ev: Mapping[str, Any]) -> bool:
    if ev.get("storedStatus", ev["status"]) != "SCHEDULED":
        return False
    start_dt = datetime.fromisoformat(str(ev["startAt"]).replace("Z", "+00:00"))
    return common.now_utc() < start_dt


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
    slots = [_decorate_admin_slot(slot, by_slot.get(str(slot["slotId"]), []), tz_name) for slot in ev_ctx["slots"]]
    status = ev_ctx["status"]
    return render_ui(
        "show_and_sell/slots.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        timezone=tz_name,
        slots=slots,
        active_roster=detail["activeRosterMembers"],
        can_edit_slots=status == "SCHEDULED",
        can_cancel_event=_can_cancel_event(ev_ctx),
        can_manage_signups=status in {"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"},
        can_edit_work=status in {"ACTIVE", "ENDED", "REOPENED"},
        can_edit_settings=status in {"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"},
        can_add_scouts=status in {"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"} and uc_ctx["isActive"],
        stale_warning=stale_warning,
        new_idempotency_key=_new_idempotency_key,
    )


def _run_slots_mutation(req: HttpRequest, action: Callable[[], Any], toast_msg: str) -> HttpResponse:
    try:
        action()
    except AppError as exc:
        if _is_stale_conflict(exc):
            return _render_slots(
                req,
                stale_warning=_STALE_EVENT_WARNING,
                status_code=409,
                extra_headers=_stale_headers("kw-ss-tab-panel"),
            )
        raise
    return with_toast(_render_slots(req), toast_msg)


def _ui_event_slots(req: HttpRequest) -> HttpResponse:
    return _render_slots(req)


def _ui_update_settings(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    data = parse_request_data(req)
    # Rescheduling (startAt/endAt edits) is intentionally disallowed.
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
        "locationName": data.get("locationName"),
        "address": _opt_text(data, "address"),
        "splitMethod": data.get("splitMethod"),
        "weOweEnabled": parse_bool_field(data, "weOweEnabled"),
    }
    return _run_slots_mutation(
        req,
        lambda: update_show_and_sell(child_request(req, body=payload)),
        "Event settings updated",
    )


def _ui_cancel_event(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    data = parse_request_data(req)
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
        "reason": data.get("reason"),
    }
    _copy_opt_idempotency(payload, data)
    return _run_slots_mutation(
        req,
        lambda: cancel_show_and_sell(child_request(req, body=payload)),
        "Event cancelled",
    )


def _ui_update_slots(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, _, _ = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    data = parse_request_data(req)
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
        "slots": _parse_slots(data, str(meta.get("timezone", "UTC")), assign_id=True),
    }
    return _run_slots_mutation(
        req,
        lambda: update_show_and_sell_slots(child_request(req, body=payload)),
        "Slots updated",
    )


def _ui_admin_signup(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    data = parse_request_data(req)
    payload: dict[str, Any] = {"profileId": data.get("profileId")}
    _copy_opt_idempotency(payload, data)
    create_slot_signup(child_request(req, body=payload))
    return with_toast(_render_slots(req), "Scout signed up for slot")


def _ui_admin_cancel_signup(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    cancel_slot_signup(child_request(req))
    return with_toast(_render_slots(req), "Signup cancelled")


def _ui_confirm_work(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    data = parse_request_data(req)
    payload: dict[str, Any] = {
        "actualMinutes": parse_int_field(data, "actualMinutes", "actualMinutes", minimum=0),
    }
    if _has_present_field(data, "expectedVersion"):
        payload["expectedVersion"] = parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1)
    return _run_slots_mutation(
        req,
        lambda: confirm_signup_work(child_request(req, body=payload)),
        "Work minutes confirmed",
    )


def _alloc_row_qty(alloc: Mapping[str, Any], pid: str, sold_by_pid: Mapping[str, int] | None) -> tuple[int, int, int]:
    allocated = int(alloc.get("allocatedQty", 0))
    if sold_by_pid is None:
        return allocated, int(alloc.get("soldQty", 0)), int(alloc.get("remainingQty", 0))
    sold = sold_by_pid.get(pid, 0)
    return allocated, sold, max(0, allocated - sold)


def _finalization_sold_map(fin: Mapping[str, Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for ln in common.as_list(fin, "returnLines"):
        if isinstance(ln, Mapping) and ln.get("productId"):
            out[str(ln["productId"])] = int(ln.get("immediateSoldQty") or 0)
    return out


def _alloc_sold_by_product(
    status: str, sales: Sequence[Mapping[str, Any]], finalizations: Sequence[Mapping[str, Any]]
) -> dict[str, int] | None:
    if status == "REOPENED":
        return common.sold_immediate_by_product(sales)
    if status == "FINALIZED" and finalizations:
        return _finalization_sold_map(finalizations[0])
    return None


def _build_alloc_rows(
    uc_pk: str,
    products: Sequence[Mapping[str, Any]],
    existing_allocs: Sequence[Mapping[str, Any]],
    *,
    status: str = "",
    sales: Sequence[Mapping[str, Any]] = (),
    finalizations: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    by_pid = {str(a["productId"]): a for a in existing_allocs}
    sellable = common.sellable_by_product(uc_pk)
    sold_by_pid = _alloc_sold_by_product(status, sales, finalizations)
    rows: list[dict[str, Any]] = []
    for prod in products:
        pid = str(prod["productId"])
        alloc = by_pid.get(pid, {})
        allocated, sold, remaining = _alloc_row_qty(alloc, pid, sold_by_pid)
        rows.append(
            {
                "productId": pid,
                "productName": str(prod.get("productName") or pid),
                "sellableKernelQty": int(alloc.get("sellableKernelQty", sellable.get(pid, 0))),
                "allocatedQty": allocated,
                "soldQty": sold,
                "remainingQty": remaining,
            }
        )
    return rows


def _render_allocations(
    req: HttpRequest,
    *,
    warnings: Sequence[Mapping[str, Any]] = (),
    stale_warning: str | None = None,
    status_code: int = 200,
    extra_headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    unit_ctx, uc_ctx, ev_ctx, detail = _load_event_detail(req, sections=frozenset({"allocations"}))
    rows = _build_alloc_rows(
        uc_ctx["unitCampaignId"],
        detail["products"],
        detail["allocations"],
        status=str(ev_ctx["status"]),
        sales=detail["sales"],
        finalizations=detail["finalizations"],
    )
    return render_ui(
        "show_and_sell/allocations.html",
        status_code=status_code,
        headers=extra_headers,
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        allocations=rows,
        warnings=list(warnings),
        stale_warning=stale_warning,
        can_edit_allocations=ev_ctx["status"] in {"SCHEDULED", "ACTIVE", "ENDED"},
    )


def _ui_event_allocations(req: HttpRequest) -> HttpResponse:
    return _render_allocations(req)


def _alloc_toast(req: HttpRequest, warnings: Sequence[Mapping[str, Any]]) -> HttpResponse:
    resp = _render_allocations(req, warnings=warnings)
    message = "Allocations saved with sequential over-assignment warnings" if warnings else "Allocations updated"
    return with_toast(resp, message, severity="warning" if warnings else "success")


def _ui_set_allocations(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    data = parse_request_data(req)
    payload: dict[str, Any] = {
        "expectedVersion": parse_int_field(data, "expectedVersion", "expectedVersion", minimum=1),
        "allocations": _parse_alloc_pairs(data),
    }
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
    return _alloc_toast(req, res.get("warnings") or [])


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
        entry: dict[str, Any] = {
            "productId": pid,
            "productName": str(prod.get("productName") or pid),
            "priceCents": int(prod.get("priceCents", 0)),
        }
        if pid in alloc_by_pid:
            entry["remainingQty"] = alloc_by_pid[pid]
        out.append(entry)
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
        "saleAtLocal": format_unit_local_datetime(str(sale["saleAt"]), tz_name),
        "paymentDisplayName": payment_display,
        "otherDetails": other_details,
        "statusClass": _status_class(str(sale["status"])),
        "editPayload": _sale_edit_payload(sale, payment_display, other_details),
    }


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
    sales = [_decorate_sale_row(s, tz_name) for s in detail["sales"]]
    return render_ui(
        "show_and_sell/sales.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        sales_desk_config=config,
        sales=sales,
        can_void_sales=ev_ctx["status"] in {"ACTIVE", "ENDED", "REOPENED"},
    )


def _print_products(
    products: Sequence[Mapping[str, Any]], allocations: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    alloc_by_pid = {str(a["productId"]): int(a["allocatedQty"]) for a in allocations}
    out: list[dict[str, Any]] = []
    for prod in products:
        pid = str(prod["productId"])
        entry: dict[str, Any] = {
            "productName": str(prod.get("productName") or pid),
            "priceCents": int(prod.get("priceCents", 0)),
        }
        if pid in alloc_by_pid:
            entry["allocatedQty"] = alloc_by_pid[pid]
        out.append(entry)
    return out


def _ui_event_print(req: HttpRequest) -> HttpResponse:
    unit_ctx, uc_ctx, ev_ctx, detail = _load_event_detail(req, sections=frozenset({"print"}))
    tz_name = str(detail["timezone"])
    start_local = format_unit_local_datetime(str(ev_ctx["startAt"]), tz_name)
    end_local = format_unit_local_datetime(str(ev_ctx["endAt"]), tz_name)
    active_pms = [
        {"displayName": str(pm["displayName"]), "qrCodeUrl": pm.get("qrCodeUrl")}
        for pm in detail["paymentMethods"]
        if not pm.get("isBuiltIn") and pm.get("isActive", True) is not False
    ]
    config = {
        "locationName": ev_ctx["locationName"],
        "address": ev_ctx.get("address"),
        "dateRange": f"{start_local} - {end_local}",
        "products": _print_products(detail["products"], detail["allocations"]),
        "paymentMethods": active_pms,
    }
    return render_ui(
        "show_and_sell/print.html",
        cache_control=_NO_STORE,
        unit=unit_ctx,
        campaign=uc_ctx,
        event=ev_ctx,
        print_config=config,
    )


def _prior_return_qty(finalizations: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    if not finalizations:
        return {}
    return {
        str(line["productId"]): int(line["actualReturnQty"])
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
    prior_by_pid = _prior_return_qty(finalizations)
    out: list[dict[str, Any]] = []
    for prod in products:
        pid = str(prod["productId"])
        allocated = alloc_by_pid.get(pid, 0)
        sold = sold_by_pid.get(pid, 0)
        row: dict[str, Any] = {
            "productId": pid,
            "productName": str(prod.get("productName") or pid),
            "allocatedQty": allocated,
            "soldImmediateQty": sold,
            "expectedReturnQty": max(0, allocated - sold),
        }
        if pid in prior_by_pid:
            row["actualReturnQty"] = prior_by_pid[pid]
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


def _approved_final_version(ev_ctx: Mapping[str, Any], finalizations: Sequence[Mapping[str, Any]]) -> int | None:
    approved_id = ev_ctx.get("approvedFinalizationId")
    for fin in finalizations:
        if approved_id and fin.get("finalizationId") == approved_id:
            return int(fin["versionNumber"])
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
        "approvedAtLocal": format_unit_local_datetime(str(fin.get("approvedAt", "")), tz_name),
        "credits": credits,
        "warnings": warnings,
    }


def _build_finalization_config(
    ev_ctx: Mapping[str, Any],
    detail: Mapping[str, Any],
    finalizations: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    approved_ver = _approved_final_version(ev_ctx, finalizations)
    config: dict[str, Any] = {
        "showAndSellId": ev_ctx["showAndSellId"],
        "status": ev_ctx["status"],
        "eventVersion": int(ev_ctx["version"]),
        "splitMethod": ev_ctx["splitMethod"],
        "wholePoolCents": int(detail["splitPreview"]["wholePoolCents"]),
        "calculatedExpectedCashCents": int(detail["cashExpectedCents"]),
        "returnProducts": _return_products(detail["products"], detail["allocations"], detail["sales"], finalizations),
        "eligibleScouts": _eligible_scouts(detail["signups"]),
        "roundingDraftByProfileId": ev_ctx["roundingDraftByProfileId"],
        "isReopen": ev_ctx["status"] == "REOPENED",
    }
    if approved_ver is not None:
        config["approvedFinalizationVersion"] = approved_ver
    return config


def _ui_event_finalization(req: HttpRequest) -> HttpResponse:
    unit_ctx, uc_ctx, ev_ctx, detail = _load_event_detail(req, sections=frozenset({"finalization"}))
    tz_name = str(detail["timezone"])
    finalizations = detail["finalizations"]
    config = _build_finalization_config(ev_ctx, detail, finalizations)
    scout_names = {str(s["profileId"]): str(s.get("sellerName") or s["profileId"]) for s in detail["signups"]}
    history = [_decorate_finalization(fin, scout_names, tz_name) for fin in finalizations]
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


def _ui_hub_stub(req: HttpRequest) -> HttpResponse:
    return render_ui(
        "show_and_sell/hub_stub.html",
        cache_control=_NO_STORE,
        include_past=req.query_params.get("past") == "1",
    )


# Static routes MUST be registered BEFORE /{showAndSellId}.
_UI_ROUTE_TABLE = (
    ("GET", "/api/ui/show-and-sells/hub", _ui_hub_stub),
    ("GET", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}", _ui_unit_list),
    ("POST", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}", _ui_create_event),
    ("GET", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}/we-owe", _ui_we_owe),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/reserve", _ui_we_owe_reserve),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/release", _ui_we_owe_release),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/fulfill", _ui_we_owe_fulfill),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/cancel", _ui_we_owe_cancel),
    ("GET", "/api/ui/show-and-sells/campaigns/{campaignId}/opportunities", _ui_opportunities),
    (
        "POST",
        "/api/ui/show-and-sells/campaigns/{campaignId}/opportunities/{showAndSellId}/slots/{slotId}/signup",
        _ui_opp_signup,
    ),
    (
        "POST",
        "/api/ui/show-and-sells/campaigns/{campaignId}/opportunities/{showAndSellId}/slots/{slotId}/cancel",
        _ui_opp_cancel,
    ),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/shell", _ui_event_shell),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/slots", _ui_event_slots),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/settings", _ui_update_settings),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/cancel", _ui_cancel_event),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots", _ui_update_slots),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups", _ui_admin_signup),
    (
        "POST",
        "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/cancel",
        _ui_admin_cancel_signup,
    ),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/work", _ui_confirm_work),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/allocations", _ui_event_allocations),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/allocations", _ui_set_allocations),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/sales", _ui_event_sales),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/print", _ui_event_print),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/finalization", _ui_event_finalization),
)


def register_ui_routes(router: Router) -> None:
    for method, pattern, handler in _UI_ROUTE_TABLE:
        router.route(method, pattern, auth="cognito", require_mfa=False, cache_control=_NO_STORE)(handler)
