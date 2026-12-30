# cspell:ignore RESCHEDULABLE
from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

from boto3.dynamodb.conditions import Key

from . import show_sell_common as common

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.domain import show_and_sell as ss
    from src.storage import unit_ledger as ledger
    from src.storage.uow import TransactUnitOfWork, expected_version_condition
    from src.utils import ids, ui_helpers, unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, json_response
    from src.utils.logging import get_logger
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from domain import show_and_sell as ss
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils import ids, ui_helpers, unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
        from utils.logging import get_logger
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import show_and_sell as ss
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils import ids, ui_helpers, unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response
        from ..utils.logging import get_logger
        from ..utils.pagination import query_all_items

logger = get_logger(__name__)
_EDITABLE_STATUSES: frozenset[str] = frozenset({"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"})
_RESCHEDULE_BLOCKED_STATUSES: frozenset[str] = frozenset({"FINALIZED", "CANCELLED", "REOPENED"})
_PATCHABLE_KEYS: tuple[str, ...] = ("locationName", "address", "splitMethod", "productIds", "weOweEnabled")


def _summarize_event(event: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    row = common.format_event(event, now)
    slots = row["slots"]
    row.update(
        slotCount=len(slots),
        totalCapacity=sum(s["capacity"] for s in slots),
        totalSignups=sum(s["activeCount"] for s in slots),
        saleCount=ledger.as_int(event.get("activeSaleCount")),
        totalSalesCents=ledger.as_int(event.get("totalSalesCents")),
    )
    return row


def list_show_and_sells(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    if verified_uc is not None:
        meta, uc = verified_uc
    else:
        caller_id = common.require_caller_id(req)
        meta, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    uc_pk = str(uc["unitCampaignId"])
    now = common.now_utc()
    events = sorted(
        (_summarize_event(e, now) for e in ledger.query_ledger_prefix(uc_pk, "EVENT#")),
        key=lambda i: (i["startAt"], i["showAndSellId"]),
    )
    return json_response(
        {
            "unitCampaignId": uc_pk,
            "unitId": str(meta["unitId"]),
            "timezone": str(meta.get("timezone", "UTC")),
            "events": events,
        }
    )


def _prep_slots(raw_slots: Any) -> Any:
    if not isinstance(raw_slots, list):
        return raw_slots
    return [
        {**dict(s), "slotId": f"SLOT#{uuid.uuid4()}"} if isinstance(s, Mapping) and s.get("slotId") is None else s
        for s in raw_slots
    ]


def _build_event_item(
    eid: str, uid: str, uc_pk: str, v: ss.EventCreateInput, caller_id: str, now: str
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "pk": uc_pk,
        "sk": eid,
        "showAndSellId": eid,
        "unitId": uid,
        "unitCampaignId": uc_pk,
        "locationName": v.location_name,
        "startAt": v.start_at,
        "endAt": v.end_at,
        "status": "SCHEDULED",
        "splitMethod": v.split_method,
        "weOweEnabled": v.we_owe_enabled,
        "productIds": list(v.product_ids),
        "slots": [s.to_dict() for s in v.slots],
        "roundingDraftByProfileId": {},
        "activeSaleCount": 0,
        "totalSalesCents": 0,
        "version": 1,
        "createdByAccountId": caller_id,
        "updatedByAccountId": caller_id,
        "createdAt": now,
        "updatedAt": now,
    }
    if v.address is not None:
        item["address"] = v.address
    return item


def _append_create_writes(
    uow: TransactUnitOfWork, uid: str, uc_pk: str, caller_id: str, event_item: dict[str, Any]
) -> None:
    uow.condition_check(
        tables.units.table_name,
        {"pk": uc_pk, "sk": "METADATA"},
        "isActive = :t",
        expression_attribute_values={":t": True},
    )
    uow.condition_check(
        tables.units.table_name,
        {"pk": uid, "sk": str(ids.unit_grant_sk(caller_id))},
        "#role = :a",
        expression_attribute_names={"#role": "role"},
        expression_attribute_values={":a": unit_auth.UNIT_ADMIN_ROLE},
    )
    common.ledger_put(uow, event_item, cond="attribute_not_exists(pk)")
    common.ledger_put(
        uow,
        {
            "pk": ledger.event_lookup_pk(str(event_item["showAndSellId"])),
            "sk": "POINTER",
            "unitId": uid,
            "unitCampaignId": uc_pk,
        },
        cond="attribute_not_exists(pk)",
    )


def _local_window_from_fields(body: Mapping[str, Any], date_value: Any, tz_name: str) -> tuple[str, str]:
    date_s = str(date_value or "")
    return (
        ui_helpers.parse_local_date_time_in_tz(date_s, str(body.get("startTime") or ""), tz_name),
        ui_helpers.parse_local_date_time_in_tz(date_s, str(body.get("endTime") or ""), tz_name),
    )


def _create_window(body: Mapping[str, Any], tz_name: str) -> dict[str, Any]:
    if "startAt" in body or "endAt" in body:
        return {"startAt": body.get("startAt"), "endAt": body.get("endAt")}
    start_iso, end_iso = _local_window_from_fields(body, body.get("eventDate"), tz_name)
    return {"startAt": start_iso, "endAt": end_iso}


def _body_or(body: Mapping[str, Any], key: str, default: Any) -> Any:
    return body[key] if key in body else default


def _or_default(mapping: Mapping[str, Any], key: str, default: Any) -> Any:
    val = mapping.get(key)
    return default if val is None else val


def _idem_replay(idem_pair: tuple[str | None, Any]) -> dict[str, Any] | None:
    return idem_pair[1].replay if idem_pair[1] is not None else None


def create_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    uc_pk, uid, body = str(uc["unitCampaignId"]), str(meta["unitId"]), common.require_dict_body(req.json_body)
    idem_pair = common.check_idempotency(req, "createShowAndSell", uc_pk, body, resource_scope=uc_pk)
    replay = _idem_replay(idem_pair)
    if replay is not None:
        return json_response(replay, status_code=201)
    if uc.get("isActive", True) is False:
        raise AppError(ErrorCode.CONFLICT, "Unit Campaign is inactive", details={"subcode": "UNIT_CAMPAIGN_INACTIVE"})
    tz_name = ui_helpers.require_valid_iana_timezone(_body_or(body, "unitTimezone", meta.get("timezone"))).key
    prods = common.load_catalog_products(str(uc["catalogId"]))
    payload = {
        **body,
        **_create_window(body, tz_name),
        "slots": _prep_slots(_or_default(body, "slots", [])),
        "productIds": _or_default(body, "productIds", []),
        "weOweEnabled": _or_default(body, "weOweEnabled", False),
    }
    v = ss.validate_event_create(
        payload,
        default_split_method=str(meta.get("splitDefault", "EQUAL")),
        valid_product_ids=prods.keys(),
    )
    event_item, uow = (
        _build_event_item(f"EVENT#{uuid.uuid4()}", uid, uc_pk, v, caller_id, common.now_iso()),
        TransactUnitOfWork(),
    )
    _append_create_writes(uow, uid, uc_pk, caller_id, event_item)
    res = common.commit_tx(
        uow,
        req,
        "createShowAndSell",
        uc_pk,
        body,
        {"event": common.format_event(event_item)},
        idem_pair=idem_pair,
        resource_scope=uc_pk,
        conflict_msg="Unable to create Show & Sell event — verify Unit Campaign is active",
    )
    return json_response(res, status_code=201)


def get_show_and_sell(
    req: HttpRequest,
    *,
    verified_context: tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None = None,
    sections: frozenset[str] | None = None,
) -> HttpResponse:
    meta, uc, event = (
        verified_context
        if verified_context is not None
        else common.load_event_for_admin(common.require_caller_id(req), req.path_params["showAndSellId"])
    )
    return json_response(common.load_event_detail(meta, uc, event, sections=sections))


def _sale_uses_we_owe(s: Mapping[str, Any]) -> bool:
    return s.get("status", "ACTIVE") == "ACTIVE" and any(
        ledger.as_int(ln.get("weOweQty")) > 0 for ln in common.as_list(s, "lineItems")
    )


def _ow_row_used(r: Mapping[str, Any], event_id: str) -> bool:
    return r.get("showAndSellId") == event_id and (
        r.get("status") == "OPEN" or ledger.as_int(r.get("fulfilledQty")) > 0
    )


def _has_we_owe_usage(uc_pk: str, event_id: str) -> bool:
    sales_used = any(_sale_uses_we_owe(s) for s in ledger.query_ledger_prefix(uc_pk, f"SALE#{event_id}#"))
    return sales_used or any(_ow_row_used(r, event_id) for r in ledger.query_ledger_prefix(uc_pk, "WE_OWE#"))


def _patch_expr(updates: Mapping[str, Any]) -> tuple[list[str], list[str], dict[str, str], dict[str, Any]]:
    sets, rems, names, vals = [], [], {}, {}
    for idx, (field, value) in enumerate(updates.items()):
        names[f"#f{idx}"] = field
        if value is None:
            rems.append(f"#f{idx}")
        else:
            vals[f":f{idx}"] = value
            sets.append(f"#f{idx} = :f{idx}")
    return sets, rems, names, vals


def _format_update_expr(sets: Sequence[str], rems: Sequence[str]) -> str:
    base = f"SET {', '.join(['version = :nv', 'updatedAt = :n', 'updatedByAccountId = :c', *sets])}"
    return f"{base} REMOVE {', '.join(rems)}" if rems else base


def _patched_event_dict(
    event: Mapping[str, Any], updates: Mapping[str, Any], next_ver: int, now: str
) -> dict[str, Any]:
    merged = {**event, **updates, "version": next_ver, "updatedAt": now}
    for field, value in updates.items():
        if value is None:
            merged.pop(field, None)
    return merged


def _assert_products_removable(op: common.EventOp, removed: set[str]) -> None:
    in_use = removed & common.event_historical_product_ids(op.uc_pk, op.event_id)
    if in_use:
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot remove products that have allocations, sales, or finalizations on this event",
            details={"subcode": "PRODUCT_IN_USE", "productIds": sorted(in_use)},
        )


def _check_removed_products(op: common.EventOp, updates: Mapping[str, Any]) -> None:
    if "productIds" not in updates:
        return
    removed = {str(pid) for pid in common.as_list(op.event, "productIds")} - {str(pid) for pid in updates["productIds"]}
    if removed:
        _assert_products_removable(op, removed)


def _patch_updates(body: Mapping[str, Any], prods: Mapping[str, Mapping[str, Any]], used: bool) -> dict[str, Any]:
    if not any(key in body for key in _PATCHABLE_KEYS):
        return {}
    clean = {k: v for k, v in body.items() if k not in ("startAt", "endAt")}
    return ss.validate_event_patch(clean, valid_product_ids=prods.keys(), has_we_owe_usage=used)


def _canon_iso_after(s_iso: Any, e_iso: Any) -> tuple[str, str]:
    s_dt = ss.parse_iso_utc(s_iso, "startAt")
    e_dt = ss.parse_iso_utc(e_iso, "endAt")
    if e_dt <= s_dt:
        raise AppError(ErrorCode.INVALID_INPUT, "endAt must be after startAt")
    return ss.format_iso_utc(s_dt), ss.format_iso_utc(e_dt)


def _update_window_pair(body: Mapping[str, Any], raw_tz: Any) -> tuple[str, str] | None:
    has_s, has_e = "startAt" in body, "endAt" in body
    if has_s != has_e:
        raise AppError(ErrorCode.INVALID_INPUT, "startAt and endAt must be supplied together")
    if has_s:
        return _canon_iso_after(body.get("startAt"), body.get("endAt"))
    if any(k in body for k in ("eventDate", "startTime", "endTime")):
        tz_name = ui_helpers.require_valid_iana_timezone(raw_tz).key
        s_iso, e_iso = _local_window_from_fields(body, body.get("eventDate"), tz_name)
        return _canon_iso_after(s_iso, e_iso)
    return None


def _max_actual_minutes_by_slot(signups: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in signups:
        if row.get("status") == "ACTIVE":
            sid = str(row["slotId"])
            out[sid] = max(out.get(sid, 0), ledger.as_int(row.get("actualMinutes")))
    return out


def _assert_slot_duration_floor(specs: Sequence[ss.SlotSpec], signups: Sequence[Mapping[str, Any]]) -> None:
    max_by = _max_actual_minutes_by_slot(signups)
    for sp in specs:
        dur = int(
            (ss.parse_iso_utc(sp.end_at, "endAt") - ss.parse_iso_utc(sp.start_at, "startAt")).total_seconds() // 60
        )
        limit = max(max_by.get(sp.slot_id, 0), max_by.get(str(ids.strip_prefix(sp.slot_id)), 0))
        if dur < limit:
            raise AppError(
                ErrorCode.CONFLICT,
                "Slot duration cannot be less than confirmed work minutes",
                details={"subcode": "SLOT_DURATION_BELOW_ACTUAL_MINUTES", "slotId": sp.slot_id},
            )


def _active_sale_rows(uc_pk: str, eid: str) -> list[dict[str, Any]]:
    return [s for s in ledger.query_ledger_prefix(uc_pk, f"SALE#{eid}#") if s.get("status", "ACTIVE") != "VOIDED"]


def _open_we_owe_rows(uc_pk: str, eid: str) -> list[dict[str, Any]]:
    return [
        r
        for r in ledger.query_ledger_prefix(uc_pk, "WE_OWE#")
        if r.get("showAndSellId") == eid and r.get("status") == "OPEN"
    ]


def _event_sales_and_open_we_owe(uc_pk: str, eid: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    return _active_sale_rows(uc_pk, eid), _open_we_owe_rows(uc_pk, eid)


def _has_future_work_signup(signups: Sequence[Mapping[str, Any]]) -> bool:
    for row in signups:
        if row.get("status") != "ACTIVE":
            continue
        if ledger.as_int(row.get("actualMinutes")) > 0 or row.get("confirmedAt"):
            return True
    return False


def _assert_reschedule_status(op: common.EventOp) -> None:
    stored = str(op.event["status"])
    if stored in _RESCHEDULE_BLOCKED_STATUSES or op.eff_status in _RESCHEDULE_BLOCKED_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            "Event cannot be rescheduled in its current status",
            details={"subcode": "EVENT_NOT_RESCHEDULABLE"},
        )
    if op.event.get("latestFinalizationId"):
        raise AppError(
            ErrorCode.CONFLICT,
            "Event with prior finalization cannot be rescheduled",
            details={"subcode": "EVENT_FINALIZED_BEFORE"},
        )


def _assert_reschedule_preconditions(
    op: common.EventOp, signups: Sequence[Mapping[str, Any]], new_s_dt: datetime
) -> None:
    _assert_reschedule_status(op)
    sales, open_ow = _event_sales_and_open_we_owe(op.uc_pk, op.event_id)
    if sales:
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot reschedule an event with recorded sales",
            details={"subcode": "ACTIVE_SALES_EXIST"},
        )
    if open_ow:
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot reschedule an event with open We Owe obligations",
            details={"subcode": "OPEN_WE_OWE_EXIST"},
        )
    if new_s_dt > common.now_utc() and _has_future_work_signup(signups):
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot move a future event with confirmed or recorded work",
            details={"subcode": "SIGNUP_WORK_RECORDED"},
        )


def _other_open_windows_by_product(
    all_allocs: Sequence[Mapping[str, Any]], eid: str
) -> dict[str, list[inv_d.AllocationWindow]]:
    out: dict[str, list[inv_d.AllocationWindow]] = {}
    for r in all_allocs:
        if r.get("status") == "OPEN" and r.get("showAndSellId") != eid and r.get("productId"):
            pid = str(r["productId"])
            out.setdefault(pid, []).append(
                inv_d.AllocationWindow(
                    str(r["showAndSellId"]),
                    pid,
                    str(r["startAt"]),
                    str(r["endAt"]),
                    ledger.as_int(r.get("remainingQty")),
                )
            )
    return out


def _assert_reschedule_window_fits(
    row: Mapping[str, Any],
    others: Sequence[inv_d.AllocationWindow],
    sellable: Mapping[str, int],
    eid: str,
    new_s_iso: str,
    new_e_iso: str,
) -> None:
    pid, rem = str(row["productId"]), ledger.as_int(row.get("remainingQty"))
    chk = inv_d.evaluate_allocation_windows(
        sellable.get(pid, 0), others, inv_d.AllocationWindow(eid, pid, new_s_iso, new_e_iso, rem)
    )
    if chk.exceeds_concurrent:
        raise AppError(
            ErrorCode.CONFLICT,
            "Concurrent allocation exceeds sellable stock after reschedule",
            details={
                "subcode": "CONCURRENT_OVER_ASSIGNMENT",
                "productId": pid,
                "available": max(0, sellable.get(pid, 0)),
                "concurrentPeak": chk.concurrent_peak_qty,
            },
        )


def _check_reschedule_alloc_windows(
    all_allocs: Sequence[Mapping[str, Any]],
    eid: str,
    new_s_iso: str,
    new_e_iso: str,
    sellable: Mapping[str, int],
) -> list[Mapping[str, Any]]:
    others = _other_open_windows_by_product(all_allocs, eid)
    open_rows = [a for a in all_allocs if a.get("showAndSellId") == eid and a.get("status") == "OPEN"]
    for row in open_rows:
        pid = str(row["productId"])
        _assert_reschedule_window_fits(row, others.get(pid, []), sellable, eid, new_s_iso, new_e_iso)
    return open_rows


def _append_reschedule_alloc_writes(
    uow: TransactUnitOfWork,
    uc_pk: str,
    open_allocs: Sequence[Mapping[str, Any]],
    bal_by_pid: Mapping[str, Mapping[str, Any]],
    new_s_iso: str,
    new_e_iso: str,
    now: str,
) -> None:
    for row in open_allocs:
        pid = str(row["productId"])
        cond, vals = expected_version_condition(ledger.as_int(row.get("version"), 1))
        common.ledger_update(
            uow,
            uc_pk,
            str(row["sk"]),
            "SET startAt = :sa, endAt = :ea, version = version + :o, updatedAt = :n",
            cond=f"{cond} AND #st = :op",
            names={"#st": "status"},
            vals={**vals, ":sa": new_s_iso, ":ea": new_e_iso, ":op": "OPEN", ":o": 1, ":n": now},
        )
        bal_item = bal_by_pid.get(pid)
        if bal_item is not None:
            bal_cond, bal_vals = expected_version_condition(ledger.as_int(bal_item.get("version")))
            uow.condition_check(
                tables.unit_campaign_ledger.table_name,
                {"pk": uc_pk, "sk": ledger.balance_sk(pid)},
                bal_cond,
                expression_attribute_values=bal_vals,
            )


def _apply_event_update(
    uow: TransactUnitOfWork,
    op: common.EventOp,
    caller_id: str,
    updates: Mapping[str, Any],
    now: str,
) -> tuple[int, dict[str, Any]]:
    sets, rems, names, vals = _patch_expr(updates)
    cond, cond_vals = expected_version_condition(op.expected_version)
    next_ver = op.expected_version + 1
    common.ledger_update(
        uow,
        op.uc_pk,
        op.event_id,
        _format_update_expr(sets, rems),
        cond=cond,
        names=names or None,
        vals={**cond_vals, ":nv": next_ver, ":n": now, ":c": caller_id, **vals},
    )
    updated = _patched_event_dict(op.event, updates, next_ver, now)
    return next_ver, updated


def _bal_rows_by_pid(uc_pk: str) -> dict[str, dict[str, Any]]:
    return {str(r["productId"]): r for r in ledger.query_ledger_prefix(uc_pk, "BAL#") if r.get("productId")}


def _sellable_from_bal(bal_by_pid: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    return {
        pid: ledger.as_int(r.get("kernelPhysicalQty")) - ledger.as_int(r.get("soldInPossessionQty"))
        for pid, r in bal_by_pid.items()
    }


def _prepare_reschedule(
    op: common.EventOp, pair: tuple[str, str], raw_tz: Any
) -> tuple[dict[str, Any], list[_ScoutShiftPlan], list[Mapping[str, Any]], dict[str, dict[str, Any]]]:
    tz_resolved = ui_helpers.require_valid_iana_timezone(raw_tz).key
    signups = ledger.query_ledger_prefix(op.uc_pk, f"SIGNUP#{op.event_id}#")
    new_s_dt = ss.parse_iso_utc(pair[0], "startAt")
    _assert_reschedule_preconditions(op, signups, new_s_dt)
    slot_specs = ss.plan_reschedule_slots(
        common.as_list(op.event, "slots"),
        old_start_at=str(op.event["startAt"]),
        old_end_at=str(op.event["endAt"]),
        new_start_at=pair[0],
        new_end_at=pair[1],
        tz_name=tz_resolved,
        max_actual_minutes_by_slot=_max_actual_minutes_by_slot(signups),
    )
    new_slots = {sp.slot_id: sp for sp in slot_specs}
    changed = _changed_slot_ids({str(s["slotId"]): s for s in common.as_list(op.event, "slots")}, new_slots)
    plans = _plan_and_check_all_shifts(op.uc_pk, op.event_id, new_slots, changed)
    all_allocs = ledger.query_ledger_prefix(op.uc_pk, "ALLOC#")
    bal_by_pid = _bal_rows_by_pid(op.uc_pk)
    open_allocs = _check_reschedule_alloc_windows(
        all_allocs, op.event_id, pair[0], pair[1], _sellable_from_bal(bal_by_pid)
    )
    updates = {"startAt": pair[0], "endAt": pair[1], "slots": [sp.to_dict() for sp in slot_specs]}
    return updates, plans, open_allocs, bal_by_pid


def _commit_reschedule_update(
    req: HttpRequest,
    op: common.EventOp,
    caller_id: str,
    patch_updates: dict[str, Any],
    pair: tuple[str, str],
    raw_tz: Any,
) -> HttpResponse:
    updates, plans, open_allocs, bal_by_pid = _prepare_reschedule(op, pair, raw_tz)
    now, uow = common.now_iso(), TransactUnitOfWork()
    _apply_scout_shift_plans(uow, plans, op.event, now)
    _append_reschedule_alloc_writes(uow, op.uc_pk, open_allocs, bal_by_pid, pair[0], pair[1], now)
    _, updated = _apply_event_update(uow, op, caller_id, {**patch_updates, **updates}, now)
    payload = {"event": common.format_event(updated)}
    res = common.commit_tx(
        uow, req, "updateShowAndSell", op.uc_pk, op.body, payload, resource_scope=op.event_id, idem_pair=op.idem_pair
    )
    return json_response(res)


def _commit_patch_update(
    req: HttpRequest,
    op: common.EventOp,
    caller_id: str,
    patch_updates: dict[str, Any],
) -> HttpResponse:
    if not patch_updates:
        return json_response({"event": common.format_event(op.event)})
    common.require_status_in(
        op.eff_status, _EDITABLE_STATUSES, "Event cannot be edited in its current status", "EVENT_NOT_EDITABLE"
    )
    now, uow = common.now_iso(), TransactUnitOfWork()
    _, updated = _apply_event_update(uow, op, caller_id, patch_updates, now)
    payload = {"event": common.format_event(updated)}
    res = common.commit_tx(
        uow, req, "updateShowAndSell", op.uc_pk, op.body, payload, resource_scope=op.event_id, idem_pair=op.idem_pair
    )
    return json_response(res)


def _window_pair_changed(event: Mapping[str, Any], pair: tuple[str, str] | None) -> bool:
    if pair is None:
        return False
    old_s = ss.format_iso_utc(ss.parse_iso_utc(str(event["startAt"]), "startAt"))
    old_e = ss.format_iso_utc(ss.parse_iso_utc(str(event["endAt"]), "endAt"))
    return pair != (old_s, old_e)


def update_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(req, "updateShowAndSell", allowed=None, idempotent=True)
    if op.replay is not None:
        return json_response(op.replay)
    raw_tz = _body_or(op.body, "unitTimezone", op.unit_meta.get("timezone"))
    pair = _update_window_pair(op.body, raw_tz)
    prods = common.load_catalog_products(str(op.unit_campaign["catalogId"]))
    used = op.body.get("weOweEnabled") is False and _has_we_owe_usage(op.uc_pk, op.event_id)
    patch_updates = _patch_updates(op.body, prods, used)
    _check_removed_products(op, patch_updates)
    if _window_pair_changed(op.event, pair):
        assert pair is not None
        return _commit_reschedule_update(req, op, caller_id, patch_updates, pair, raw_tz)
    return _commit_patch_update(req, op, caller_id, patch_updates)


def _cancel_one_alloc(
    uow: TransactUnitOfWork,
    uc_pk: str,
    alloc: Mapping[str, Any],
    eid: str,
    reason: str,
    req: HttpRequest,
    now: str,
) -> None:
    rem = ledger.as_int(alloc.get("remainingQty"))
    cond, cond_vals = expected_version_condition(ledger.as_int(alloc.get("version"), 1))
    common.ledger_update(
        uow,
        uc_pk,
        str(alloc["sk"]),
        "SET #st = :st_val, releasedQty = releasedQty + :r, remainingQty = :z, version = version + :o, updatedAt = :n",
        cond=f"{cond} AND #st = :op",
        names={"#st": "status"},
        vals={**cond_vals, ":st_val": "RELEASED", ":op": "OPEN", ":r": rem, ":z": 0, ":o": 1, ":n": now},
    )
    if rem > 0:
        common.put_ss_movement(
            uow, uc_pk, "EVENT_RELEASE", str(alloc["productId"]), -rem, req, reason, now, event_id=eid
        )


def _cancel_signup_row(uow: TransactUnitOfWork, uc_pk: str, s: Mapping[str, Any], now: str) -> None:
    cond, cond_vals = expected_version_condition(ledger.as_int(s.get("version"), 1))
    common.ledger_update(
        uow,
        uc_pk,
        str(s["sk"]),
        "SET #st = :can, actualMinutes = :z, confirmedAt = :nc, confirmedByAccountId = :nba, version = version + :o, updatedAt = :n",
        cond=f"{cond} AND #st = :act",
        names={"#st": "status"},
        vals={
            **cond_vals,
            ":can": "CANCELLED",
            ":act": "ACTIVE",
            ":z": 0,
            ":nc": None,
            ":nba": None,
            ":o": 1,
            ":n": now,
        },
    )


def _append_cancel_commit_cleanup(uow: TransactUnitOfWork, eid: str, profile_ids: Sequence[str], now: str) -> int:
    deleted = 0
    for pid in profile_ids:
        cpk = ledger.scout_commit_pk(pid)
        commits, guard = _scout_commit_and_guard_rows(cpk)
        for c in commits:
            if c.get("showAndSellId") == eid:
                common.ledger_delete(uow, cpk, str(c["sk"]))
                deleted += 1
        common.append_scout_guard_bump(uow, pid, guard, now)
    return deleted


def _assert_cancel_financial_guards(uc_pk: str, eid: str) -> None:
    sales, open_ow = _event_sales_and_open_we_owe(uc_pk, eid)
    if sales:
        raise AppError(
            ErrorCode.CONFLICT, "Cannot cancel an event with active sales", details={"subcode": "ACTIVE_SALES_EXIST"}
        )
    if open_ow:
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot cancel an event with open We Owe obligations",
            details={"subcode": "OPEN_WE_OWE_EXIST"},
        )
    finals = ledger.query_ledger_prefix(uc_pk, f"FINAL#{eid}#")
    if not all(v == 0 for v in ss.compute_net_prior_return_variance(finals).values()):
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot cancel an event with non-zero net return variance from prior finalizations",
            details={"subcode": "RETURN_VARIANCE_NONZERO"},
        )


def _cancel_alloc_rows(
    uow: TransactUnitOfWork, uc_pk: str, eid: str, reason: str, req: HttpRequest, now: str
) -> list[dict[str, Any]]:
    rows = [
        a
        for a in ledger.query_ledger_prefix(uc_pk, "ALLOC#")
        if a.get("showAndSellId") == eid and a.get("status") == "OPEN"
    ]
    for alloc in rows:
        _cancel_one_alloc(uow, uc_pk, alloc, eid, reason, req, now)
    return rows


def _cancel_event_extra(reason: str | None, zeroed: list[dict[str, Any]]) -> tuple[list[str], dict[str, Any]]:
    clauses = ["#st = :c", "roundingDraftByProfileId = :rd", "slots = :s"]
    values: dict[str, Any] = {":c": "CANCELLED", ":rd": {}, ":s": zeroed}
    if reason is not None:
        clauses.append("cancellationReason = :r")
        values[":r"] = reason
    return clauses, values


def _cancelled_event_dict(
    event: Mapping[str, Any], zeroed: list[dict[str, Any]], next_ver: int, now: str, reason: str | None
) -> dict[str, Any]:
    updated = {k: v for k, v in event.items() if k != "cancellationReason"}
    updated.update(
        {
            "status": "CANCELLED",
            "roundingDraftByProfileId": {},
            "slots": zeroed,
            "version": next_ver,
            "updatedAt": now,
        }
    )
    if reason is not None:
        updated["cancellationReason"] = reason
    return updated


def _active_signup_rows(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [s for s in rows if s.get("status") == "ACTIVE"]


def _signup_profile_ids(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    return sorted({common.signup_profile_id(s) for s in rows if common.signup_profile_id(s)})


def _apply_cancel_cascade(
    uow: TransactUnitOfWork,
    req: HttpRequest,
    event: Mapping[str, Any],
    uc_pk: str,
    eid: str,
    exp_ver: int,
    caller_id: str,
    reason: str | None,
    now: str,
) -> tuple[int, int, int, int, dict[str, Any]]:
    raw_slots = common.as_list(event, "slots")
    zeroed = [{**dict(s), "activeCount": 0} for s in raw_slots]
    extra_clauses, extra_values = _cancel_event_extra(reason, zeroed)
    next_ver = common.append_event_version_bump(
        uow,
        uc_pk,
        eid,
        exp_ver,
        caller_id,
        now,
        extra_clauses=extra_clauses,
        extra_names={"#st": "status"},
        extra_values=extra_values,
    )
    allocs = _cancel_alloc_rows(uow, uc_pk, eid, reason if reason else "Event cancelled", req, now)
    all_signups = ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#")
    active_signups = _active_signup_rows(all_signups)
    for row in active_signups:
        _cancel_signup_row(uow, uc_pk, row, now)
    deleted_commits = _append_cancel_commit_cleanup(uow, eid, _signup_profile_ids(all_signups), now)
    updated = _cancelled_event_dict(event, zeroed, next_ver, now, reason)
    return next_ver, len(allocs), len(active_signups), deleted_commits, updated


def cancel_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    _, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    uc_pk, eid, body = str(uc["unitCampaignId"]), str(event["showAndSellId"]), common.require_dict_body(req.json_body)
    exp_ver = inv_d.validate_expected_version(body.get("expectedVersion"))
    idem_pair = common.check_idempotency(req, "cancelShowAndSell", uc_pk, body, resource_scope=eid)
    replay = _idem_replay(idem_pair)
    if replay is not None:
        return json_response(replay)
    ledger.assert_version_matches(ledger.as_int(event.get("version"), 1), exp_ver, common.EVENT_VERSION_MISMATCH_MSG)
    common.require_status_in(
        str(event["status"]),
        _EDITABLE_STATUSES,
        "Event cannot be cancelled in its current status (FINALIZED must reopen first; CANCELLED is terminal)",
        "EVENT_NOT_CANCELLABLE",
    )
    reason = ss.validate_optional_cancel_reason(body.get("reason"))
    _assert_cancel_financial_guards(uc_pk, eid)
    now_dt, now = common.now_utc(), common.now_iso()
    uow = TransactUnitOfWork()
    _, released, cancelled, deleted_commits, updated_full = _apply_cancel_cascade(
        uow, req, event, uc_pk, eid, exp_ver, caller_id, reason, now
    )
    payload = {
        "event": common.format_event(updated_full, now_dt),
        "releasedAllocations": released,
        "cancelledSignups": cancelled,
        "deletedCommits": deleted_commits,
    }
    result = common.commit_tx(
        uow, req, "cancelShowAndSell", uc_pk, body, payload, resource_scope=eid, idem_pair=idem_pair
    )
    logger.info(
        "SS_EVENT_CANCELLED",
        actor_sub=req.caller_sub,
        unitCampaignId=uc_pk,
        showAndSellId=eid,
        releasedAllocations=released,
        cancelledSignups=cancelled,
    )
    return json_response(result)


def _changed_slot_ids(old_slots: Mapping[str, Mapping[str, Any]], new_slots: Mapping[str, ss.SlotSpec]) -> set[str]:
    return {
        sid
        for sid, sp in new_slots.items()
        if (old := old_slots.get(sid)) is not None
        and (old.get("startAt") != sp.start_at or old.get("endAt") != sp.end_at)
    }


def _assert_no_overlap(spec: ss.SlotSpec, others: Sequence[tuple[str, str]], pid: str) -> None:
    for start, end in others:
        if ss.intervals_overlap(spec.start_at, spec.end_at, start, end):
            raise AppError(
                ErrorCode.CONFLICT,
                "Updated slot overlaps another active signup for a Scout",
                details={"subcode": "SCOUT_SCHEDULE_CONFLICT", "profileId": pid, "slotId": spec.slot_id},
            )


def _is_external_active_commit(c: Mapping[str, Any], eid: str) -> bool:
    return c.get("status") == "ACTIVE" and c.get("showAndSellId") != eid


def _check_overlaps(pid: str, eid: str, commits: Sequence[Mapping[str, Any]], slots: Sequence[ss.SlotSpec]) -> None:
    ext = [(str(c["startAt"]), str(c["endAt"])) for c in commits if _is_external_active_commit(c, eid)]
    for idx, sp in enumerate(slots):
        _assert_no_overlap(sp, ext, pid)
        _assert_no_overlap(sp, [(o.start_at, o.end_at) for o in slots[idx + 1 :]], pid)


@dataclass(frozen=True)
class _SlotShiftOp:
    spec: ss.SlotSpec
    stale_sks: tuple[str, ...]
    same_start_sk: str | None
    needs_end_update: bool
    needs_put: bool


@dataclass(frozen=True)
class _ScoutShiftPlan:
    profile_id: str
    guard_item: Mapping[str, Any] | None
    slot_ops: tuple[_SlotShiftOp, ...]


def _active_commits_for_slot(commits: Sequence[Mapping[str, Any]], eid: str, sid: str) -> list[Mapping[str, Any]]:
    return [
        c
        for c in commits
        if c.get("status") == "ACTIVE" and c.get("showAndSellId") == eid and str(c.get("slotId")) == sid
    ]


def _same_start_commit(active: Sequence[Mapping[str, Any]], target_sk: str) -> Mapping[str, Any] | None:
    return next((c for c in active if str(c["sk"]) == target_sk), None)


def _needs_slot_shift(stale_sks: tuple[str, ...], needs_end_update: bool, needs_put: bool) -> bool:
    return bool(stale_sks) or needs_end_update or needs_put


def _make_slot_shift_op(
    sp: ss.SlotSpec, stale_sks: tuple[str, ...], same: Mapping[str, Any] | None, target_sk: str
) -> _SlotShiftOp | None:
    needs_end_update = same is not None and str(same.get("endAt")) != sp.end_at
    needs_put = same is None
    if not _needs_slot_shift(stale_sks, needs_end_update, needs_put):
        return None
    return _SlotShiftOp(
        spec=sp,
        stale_sks=stale_sks,
        same_start_sk=target_sk if same is not None else None,
        needs_end_update=needs_end_update,
        needs_put=needs_put,
    )


def _plan_slot_shift(commits: Sequence[Mapping[str, Any]], eid: str, sp: ss.SlotSpec) -> _SlotShiftOp | None:
    target_sk = ledger.scout_commit_sk(sp.start_at, eid, sp.slot_id)
    active = _active_commits_for_slot(commits, eid, sp.slot_id)
    stale_sks = tuple(str(c["sk"]) for c in active if str(c["sk"]) != target_sk)
    return _make_slot_shift_op(sp, stale_sks, _same_start_commit(active, target_sk), target_sk)


def _commit_item_for_spec(pid: str, eid: str, event: Mapping[str, Any], sp: ss.SlotSpec, now: str) -> dict[str, Any]:
    return {
        "pk": ledger.scout_commit_pk(pid),
        "sk": ledger.scout_commit_sk(sp.start_at, eid, sp.slot_id),
        "scoutProfileId": pid,
        "unitId": str(event["unitId"]),
        "unitCampaignId": str(event["unitCampaignId"]),
        "showAndSellId": eid,
        "slotId": sp.slot_id,
        "startAt": sp.start_at,
        "endAt": sp.end_at,
        "status": "ACTIVE",
        "updatedAt": now,
    }


def _apply_slot_shift_op(
    uow: TransactUnitOfWork, cpk: str, pid: str, event: Mapping[str, Any], op: _SlotShiftOp, now: str
) -> None:
    eid = str(event["showAndSellId"])
    for stale_sk in op.stale_sks:
        common.ledger_delete(uow, cpk, stale_sk)
    if op.needs_end_update and op.same_start_sk is not None:
        common.ledger_update(
            uow, cpk, op.same_start_sk, "SET endAt = :e, updatedAt = :n", vals={":e": op.spec.end_at, ":n": now}
        )
    if op.needs_put:
        common.ledger_put(uow, _commit_item_for_spec(pid, eid, event, op.spec, now))


def _active_slots_by_profile(uc_pk: str, eid: str) -> dict[str, list[str]]:
    by_pid: dict[str, list[str]] = {}
    for s in ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#"):
        if s.get("status") == "ACTIVE":
            by_pid.setdefault(common.signup_profile_id(s), []).append(str(s["slotId"]))
    return by_pid


def _scout_shift_entries(uc_pk: str, event_id: str, changed: set[str]) -> list[tuple[str, list[str], list[str]]]:
    entries: list[tuple[str, list[str], list[str]]] = []
    for pid, held in sorted(_active_slots_by_profile(uc_pk, event_id).items()):
        if shifted := [sid for sid in held if sid in changed]:
            entries.append((pid, held, shifted))
    return entries


def _scout_commit_and_guard_rows(cpk: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    rows = query_all_items(
        tables.unit_campaign_ledger,
        {"KeyConditionExpression": Key("pk").eq(cpk), "ConsistentRead": True},
    )
    commits = [row for row in rows if str(row.get("sk", "")).startswith("COMMIT#")]
    guard_item = next((row for row in rows if row.get("sk") == "GUARD"), None)
    return commits, guard_item


def _plan_scout_slot_ops(
    commits: Sequence[Mapping[str, Any]], eid: str, shifted: Sequence[str], new_slots: Mapping[str, ss.SlotSpec]
) -> tuple[_SlotShiftOp, ...]:
    ops: list[_SlotShiftOp] = []
    for sid in shifted:
        spec = new_slots.get(sid)
        if spec is not None:
            op = _plan_slot_shift(commits, eid, spec)
            if op is not None:
                ops.append(op)
    return tuple(ops)


def _build_scout_shift_plan(
    pid: str,
    held: Sequence[str],
    shifted: Sequence[str],
    eid: str,
    new_slots: Mapping[str, ss.SlotSpec],
) -> _ScoutShiftPlan | None:
    cpk = ledger.scout_commit_pk(pid)
    commits, guard_item = _scout_commit_and_guard_rows(cpk)
    _check_overlaps(pid, eid, commits, [new_slots[sid] for sid in held if sid in new_slots])
    slot_ops = _plan_scout_slot_ops(commits, eid, shifted, new_slots)
    if not slot_ops:
        return None
    return _ScoutShiftPlan(profile_id=pid, guard_item=guard_item, slot_ops=slot_ops)


def _apply_scout_shift_plan(uow: TransactUnitOfWork, plan: _ScoutShiftPlan, event: Mapping[str, Any], now: str) -> None:
    common.append_scout_guard_bump(uow, plan.profile_id, plan.guard_item, now)
    cpk = ledger.scout_commit_pk(plan.profile_id)
    for op in plan.slot_ops:
        _apply_slot_shift_op(uow, cpk, plan.profile_id, event, op, now)


def _apply_scout_shift_plans(
    uow: TransactUnitOfWork, plans: Sequence[_ScoutShiftPlan], event: Mapping[str, Any], now: str
) -> None:
    for plan in plans:
        _apply_scout_shift_plan(uow, plan, event, now)


def _plan_and_check_all_shifts(
    uc_pk: str, eid: str, new_slots: Mapping[str, ss.SlotSpec], changed: set[str]
) -> list[_ScoutShiftPlan]:
    if not changed:
        return []
    plans: list[_ScoutShiftPlan] = []
    for pid, held, shifted in _scout_shift_entries(uc_pk, eid, changed):
        plan = _build_scout_shift_plan(pid, held, shifted, eid, new_slots)
        if plan is not None:
            plans.append(plan)
    return plans


def _assert_slots_editable(event: Mapping[str, Any]) -> None:
    common.require_status_in(
        common.effective_status(event),
        _EDITABLE_STATUSES,
        "Slots cannot be modified in the current event status",
        "EVENT_STATUS_DISALLOWS_SLOTS",
    )


def _is_blank_version(raw: Any) -> bool:
    return raw is None or (isinstance(raw, str) and not raw.strip())


def _coerce_version_int(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError:
            raise AppError(ErrorCode.INVALID_INPUT, "expectedVersion must be a non-negative integer") from None
    return raw


def _read_expected_version(raw: Any, current_version: int) -> int:
    if _is_blank_version(raw):
        return inv_d.validate_expected_version(None, default=current_version)
    return inv_d.validate_expected_version(_coerce_version_int(raw))


def _begin_unlocked_slot_op(req: HttpRequest, op_name: str) -> common.EventOp:
    caller_id = common.require_caller_id(req)
    meta, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    body = common.require_dict_body(req.json_body)
    uc_pk, eid = str(uc["unitCampaignId"]), str(event["showAndSellId"])
    idem_pair = common.check_idempotency(req, op_name, uc_pk, body, resource_scope=eid)
    replay = _idem_replay(idem_pair)
    exp_ver = _read_expected_version(body.get("expectedVersion"), ledger.as_int(event.get("version"), 1))
    if replay is None:
        _assert_slots_editable(event)
        ledger.assert_version_matches(
            ledger.as_int(event.get("version"), 1), exp_ver, common.EVENT_VERSION_MISMATCH_MSG
        )
    return common.EventOp(meta, uc, event, uc_pk, eid, body, exp_ver, common.effective_status(event), idem_pair, replay)


def _slot_local_pair(body: Mapping[str, Any], event: Mapping[str, Any], meta: Mapping[str, Any]) -> tuple[str, str]:
    raw_tz = _body_or(body, "unitTimezone", meta.get("timezone", ""))
    tz_name = ui_helpers.require_valid_iana_timezone(raw_tz).key
    date_s = (
        str(body["eventDate"])
        if body.get("eventDate")
        else ui_helpers.split_iso_to_local_date_time(str(event["startAt"]), tz_name)[0]
    )
    return _local_window_from_fields(body, date_s, tz_name)


def _explicit_slot_window(
    body: Mapping[str, Any], event: Mapping[str, Any], meta: Mapping[str, Any]
) -> tuple[Any, Any] | None:
    if "startAt" in body or "endAt" in body:
        return body.get("startAt"), body.get("endAt")
    if "startTime" in body or "endTime" in body:
        return _slot_local_pair(body, event, meta)
    return None


def _slot_window_for_body(
    body: Mapping[str, Any], event: Mapping[str, Any], meta: Mapping[str, Any], existing: Mapping[str, Any] | None
) -> tuple[Any, Any]:
    pair = _explicit_slot_window(body, event, meta)
    if pair is not None:
        return pair
    if existing is not None:
        return existing.get("startAt"), existing.get("endAt")
    raise AppError(ErrorCode.INVALID_INPUT, "Slot window startAt/endAt or startTime/endTime is required")


def _slot_field(body: Mapping[str, Any], key: str, existing: Mapping[str, Any] | None, default: Any) -> Any:
    if key in body:
        return body[key]
    return existing.get(key) if existing is not None else default


def _plain_existing_slot(s: Mapping[str, Any]) -> dict[str, Any]:
    row = dict(s)
    row["capacity"] = ledger.as_int(s.get("capacity"))
    row["activeCount"] = ledger.as_int(s.get("activeCount"))
    if row.get("label") is not None:
        row["label"] = str(row["label"])
    return row


def _existing_cap(existing: Mapping[str, Any] | None) -> int:
    return ledger.as_int(existing.get("capacity")) if existing is not None else 2


def _resolve_target_slot_id(raw_sid: Any) -> str:
    if raw_sid is not None and not isinstance(raw_sid, str):
        raise AppError(ErrorCode.INVALID_INPUT, "slotId is invalid")
    clean_sid = raw_sid.strip() if isinstance(raw_sid, str) else ""
    return str(ids.ensure_slot_id(clean_sid)) if clean_sid else f"SLOT#{uuid.uuid4()}"


def _row_at(rows: Sequence[Mapping[str, Any]], idx: int | None) -> Mapping[str, Any] | None:
    return rows[idx] if idx is not None else None


def _upsert_target_and_candidate(
    body: Mapping[str, Any], event: Mapping[str, Any], meta: Mapping[str, Any], raw_slots: Sequence[Mapping[str, Any]]
) -> tuple[str, int | None, dict[str, Any]]:
    target_sid = _resolve_target_slot_id(body.get("slotId"))
    existing_idx = next((i for i, s in enumerate(raw_slots) if str(s["slotId"]) == target_sid), None)
    existing = _row_at(raw_slots, existing_idx)
    s_raw, e_raw = _slot_window_for_body(body, event, meta, existing)
    candidate = {
        "slotId": target_sid,
        "label": _slot_field(body, "label", existing, None),
        "startAt": s_raw,
        "endAt": e_raw,
        "capacity": body["capacity"] if "capacity" in body else _existing_cap(existing),
    }
    return target_sid, existing_idx, candidate


def _merged_upsert_slots(
    raw_slots: Sequence[Mapping[str, Any]], existing_idx: int | None, candidate: dict[str, Any]
) -> list[dict[str, Any]]:
    merged = [_plain_existing_slot(s) for s in raw_slots]
    if existing_idx is not None:
        merged[existing_idx] = candidate
    else:
        merged.append(candidate)
    return merged


def _spec_dicts(validated: Sequence[ss.SlotSpec]) -> list[dict[str, Any]]:
    return [sp.to_dict() for sp in validated]


def _validated_upsert(
    body: Mapping[str, Any], event: Mapping[str, Any], meta: Mapping[str, Any]
) -> tuple[list[ss.SlotSpec], ss.SlotSpec, list[dict[str, Any]]]:
    raw_slots = common.as_list(event, "slots")
    target_sid, existing_idx, candidate = _upsert_target_and_candidate(body, event, meta, raw_slots)
    merged = _merged_upsert_slots(raw_slots, existing_idx, candidate)
    validated = ss.validate_slots(merged, str(event["startAt"]), str(event["endAt"]), existing_slots=raw_slots)
    saved_spec = next(sp for sp in validated if sp.slot_id == target_sid)
    return list(validated), saved_spec, _spec_dicts(validated)


def _bump_slots_in_uow(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    exp_ver: int,
    caller_id: str,
    slot_dicts: list[dict[str, Any]],
    now: str,
) -> int:
    return common.append_event_version_bump(
        uow,
        uc_pk,
        eid,
        exp_ver,
        caller_id,
        now,
        extra_clauses=("slots = :slots",),
        extra_values={":slots": slot_dicts},
    )


def upsert_show_and_sell_slot(req: HttpRequest) -> HttpResponse:
    op = _begin_unlocked_slot_op(req, "upsertShowAndSellSlot")
    if op.replay is not None:
        return json_response(op.replay)
    body, event, idem_pair = op.body, op.event, op.idem_pair
    validated, saved_spec, slot_dicts = _validated_upsert(body, event, op.unit_meta)
    signups = ledger.query_ledger_prefix(op.uc_pk, f"SIGNUP#{op.event_id}#")
    _assert_slot_duration_floor([saved_spec], signups)
    new_map = {sp.slot_id: sp for sp in validated}
    changed = _changed_slot_ids({str(s["slotId"]): s for s in common.as_list(event, "slots")}, new_map)
    plans = _plan_and_check_all_shifts(op.uc_pk, op.event_id, new_map, changed)
    uow = TransactUnitOfWork()
    now = common.now_iso()
    _apply_scout_shift_plans(uow, plans, event, now)
    next_ver = _bump_slots_in_uow(
        uow, op.uc_pk, op.event_id, op.expected_version, common.require_caller_id(req), slot_dicts, now
    )
    updated = {**event, "slots": slot_dicts, "version": next_ver, "updatedAt": now}
    payload = {
        "event": common.format_event(updated),
        "slot": common.format_slot(saved_spec.to_dict()),
        "slotId": saved_spec.slot_id,
        "eventVersion": next_ver,
    }
    result = common.commit_tx(
        uow, req, "upsertShowAndSellSlot", op.uc_pk, body, payload, resource_scope=op.event_id, idem_pair=idem_pair
    )
    return json_response(result)


def _slot_delete_body_and_exp(req: HttpRequest) -> tuple[dict[str, Any], dict[str, Any]]:
    raw_body: dict[str, Any] = req.json_body if isinstance(req.json_body, dict) else {}
    merged = dict(raw_body)
    if "expectedVersion" not in merged and req.query_params.get("expectedVersion"):
        merged["expectedVersion"] = req.query_params["expectedVersion"]
    return raw_body, merged


def _slot_has_active_signups(uc_pk: str, eid: str, slots: Sequence[Mapping[str, Any]], idx: int, slot_id: str) -> bool:
    signups = ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#{slot_id}#")
    active_signups = _active_signup_rows(signups)
    return bool(active_signups) or ledger.as_int(slots[idx].get("activeCount")) > 0


def _assert_slot_deletable(
    uc_pk: str, eid: str, slots: Sequence[Mapping[str, Any]], idx: int | None, slot_id: str
) -> None:
    if idx is None:
        raise AppError(ErrorCode.NOT_FOUND, "Slot not found")
    if _slot_has_active_signups(uc_pk, eid, slots, idx, slot_id):
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot delete a slot with active signups",
            details={"subcode": "SLOT_HAS_ACTIVE_SIGNUPS", "slotId": slot_id},
        )


def _delete_exp_raw(raw_body: Mapping[str, Any], req: HttpRequest) -> Any:
    return raw_body.get("expectedVersion") if "expectedVersion" in raw_body else req.query_params.get("expectedVersion")


def _slot_idx_or_none(slots: Sequence[Mapping[str, Any]], slot_id: str) -> int | None:
    return next((i for i, s in enumerate(slots) if str(s["slotId"]) == slot_id), None)


def delete_show_and_sell_slot(req: HttpRequest) -> HttpResponse:
    raw_body, body_for_idem = _slot_delete_body_and_exp(req)
    caller_id = common.require_caller_id(req)
    _, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    uc_pk, eid = str(uc["unitCampaignId"]), str(event["showAndSellId"])
    slot_id = common.normalize_slot_id_param(req.path_params["slotId"])
    exp_ver = _read_expected_version(_delete_exp_raw(raw_body, req), ledger.as_int(event.get("version"), 1))
    idem_pair = common.check_idempotency(req, "deleteShowAndSellSlot", uc_pk, body_for_idem, resource_scope=eid)
    replay = _idem_replay(idem_pair)
    if replay is not None:
        return json_response(replay)
    _assert_slots_editable(event)
    ledger.assert_version_matches(ledger.as_int(event.get("version"), 1), exp_ver, common.EVENT_VERSION_MISMATCH_MSG)
    slots = [dict(s) for s in common.as_list(event, "slots")]
    idx = _slot_idx_or_none(slots, slot_id)
    _assert_slot_deletable(uc_pk, eid, slots, idx, slot_id)
    remaining = [s for i, s in enumerate(slots) if i != idx]
    now, uow = common.now_iso(), TransactUnitOfWork()
    next_ver = common.append_event_version_bump(
        uow, uc_pk, eid, exp_ver, caller_id, now, extra_clauses=("slots = :slots",), extra_values={":slots": remaining}
    )
    updated = {**event, "slots": remaining, "version": next_ver, "updatedAt": now}
    payload = {
        "event": common.format_event(updated),
        "deletedSlotId": slot_id,
        "slotId": slot_id,
        "eventVersion": next_ver,
    }
    result = common.commit_tx(
        uow, req, "deleteShowAndSellSlot", uc_pk, body_for_idem, payload, resource_scope=eid, idem_pair=idem_pair
    )
    return json_response(result)


def _bulk_generate_params(
    body: Mapping[str, Any], event: Mapping[str, Any], meta: Mapping[str, Any]
) -> tuple[str, str, str]:
    tz_name = ui_helpers.require_valid_iana_timezone(_body_or(body, "unitTimezone", meta.get("timezone", ""))).key
    _, default_start_hhmm = ui_helpers.split_iso_to_local_date_time(str(event["startAt"]), tz_name)
    _, default_end_hhmm = ui_helpers.split_iso_to_local_date_time(str(event["endAt"]), tz_name)
    win_start = body.get("windowStartTime") or body.get("startTime") or default_start_hhmm
    win_end = body.get("windowEndTime") or body.get("endTime") or default_end_hhmm
    return str(win_start), str(win_end), tz_name


def _run_bulk_generator(
    body: Mapping[str, Any], event: Mapping[str, Any], meta: Mapping[str, Any]
) -> tuple[ss.SlotSpec, ...]:
    win_start, win_end, tz_name = _bulk_generate_params(body, event, meta)
    generated = ss.generate_bulk_slots(
        str(event["startAt"]),
        str(event["endAt"]),
        window_start_time=win_start,
        window_end_time=win_end,
        duration_minutes=cast(int, body.get("durationMinutes")),
        capacity=body.get("capacity", 2),
        remainder_mode=str(body.get("remainderMode") or "SKIP"),
        tz_name=tz_name,
        existing_slots=common.as_list(event, "slots"),
    )
    if not generated:
        raise AppError(
            ErrorCode.CONFLICT,
            "No new slots were generated (all windows already exist or window is too short)",
            details={"subcode": "NO_SLOTS_GENERATED"},
        )
    return generated


def _bulk_result_payload(
    event: Mapping[str, Any],
    slot_dicts: list[dict[str, Any]],
    generated: Sequence[ss.SlotSpec],
    next_ver: int,
    now: str,
) -> dict[str, Any]:
    updated = {**event, "slots": slot_dicts, "version": next_ver, "updatedAt": now}
    return {
        "event": common.format_event(updated),
        "slots": [common.format_slot(s) for s in slot_dicts],
        "generatedSlots": [common.format_slot(sp.to_dict()) for sp in generated],
        "generatedCount": len(generated),
        "eventVersion": next_ver,
    }


def bulk_generate_show_and_sell_slots(req: HttpRequest) -> HttpResponse:
    op = _begin_unlocked_slot_op(req, "bulkGenerateShowAndSellSlots")
    if op.replay is not None:
        return json_response(op.replay)
    body, event, idem_pair = op.body, op.event, op.idem_pair
    generated = _run_bulk_generator(body, event, op.unit_meta)
    slot_dicts = [dict(s) for s in common.as_list(event, "slots")] + _spec_dicts(generated)
    uow = TransactUnitOfWork()
    now = common.now_iso()
    next_ver = common.append_event_version_bump(
        uow,
        op.uc_pk,
        op.event_id,
        op.expected_version,
        common.require_caller_id(req),
        now,
        extra_clauses=("slots = :slots",),
        extra_values={":slots": slot_dicts},
    )
    payload = _bulk_result_payload(event, slot_dicts, generated, next_ver, now)
    result = common.commit_tx(
        uow,
        req,
        "bulkGenerateShowAndSellSlots",
        op.uc_pk,
        body,
        payload,
        resource_scope=op.event_id,
        idem_pair=idem_pair,
    )
    return json_response(result)


def update_show_and_sell_slots(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(
        req,
        "updateShowAndSellSlots",
        allowed=_EDITABLE_STATUSES,
        disallow_msg="Slots cannot be updated in the current event status",
        disallow_subcode="EVENT_STATUS_DISALLOWS_SLOTS",
        idempotent=True,
    )
    if op.replay is not None:
        return json_response(op.replay)
    raw_slots = common.as_list(op.event, "slots")
    validated = ss.validate_slots(
        _or_default(op.body, "slots", []),
        str(op.event["startAt"]),
        str(op.event["endAt"]),
        existing_slots=raw_slots,
    )
    signups = ledger.query_ledger_prefix(op.uc_pk, f"SIGNUP#{op.event_id}#")
    _assert_slot_duration_floor(validated, signups)
    old_slots, new_slots = {str(s["slotId"]): s for s in raw_slots}, {sp.slot_id: sp for sp in validated}
    changed = _changed_slot_ids(old_slots, new_slots)
    plans = _plan_and_check_all_shifts(op.uc_pk, op.event_id, new_slots, changed)
    now, final_uow = common.now_iso(), TransactUnitOfWork()
    _apply_scout_shift_plans(final_uow, plans, op.event, now)
    slot_dicts = _spec_dicts(validated)
    next_ver = common.append_event_version_bump(
        final_uow,
        op.uc_pk,
        op.event_id,
        op.expected_version,
        caller_id,
        now,
        extra_clauses=("slots = :slots",),
        extra_values={":slots": slot_dicts},
    )
    payload = {"event": common.format_event({**op.event, "slots": slot_dicts, "version": next_ver, "updatedAt": now})}
    res = common.commit_tx(
        final_uow,
        req,
        "updateShowAndSellSlots",
        op.uc_pk,
        op.body,
        payload,
        resource_scope=op.event_id,
        idem_pair=op.idem_pair,
    )
    return json_response(res)
