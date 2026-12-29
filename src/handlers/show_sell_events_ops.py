from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

from . import show_sell_common as common
from . import unit_qr_ops

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.domain import show_and_sell as ss
    from src.storage import unit_ledger as ledger
    from src.storage.uow import TransactUnitOfWork, expected_version_condition
    from src.utils import ids, unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, json_response
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from domain import show_and_sell as ss
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils import ids, unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import show_and_sell as ss
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils import ids, unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response
        from ..utils.pagination import query_all_items

_EDITABLE_STATUSES: frozenset[str] = frozenset({"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"})


def _event_sale_metrics(sales: Sequence[Mapping[str, Any]]) -> dict[str, tuple[int, int]]:
    metrics: dict[str, tuple[int, int]] = {}
    for sale in sales:
        if sale.get("status", "ACTIVE") == "ACTIVE":
            eid = str(sale.get("showAndSellId", ""))
            cnt, tot = metrics.get(eid, (0, 0))
            metrics[eid] = (cnt + 1, tot + ledger.as_int(sale.get("totalCents")))
    return metrics


def _summarize_event(event: Mapping[str, Any], metrics: Mapping[str, tuple[int, int]], now: datetime) -> dict[str, Any]:
    row = common.format_event(event, now)
    slots = row["slots"]
    sale_count, total_cents = metrics.get(row["showAndSellId"], (0, 0))
    row.update(
        slotCount=len(slots),
        totalCapacity=sum(s["capacity"] for s in slots),
        totalSignups=sum(s["activeCount"] for s in slots),
        saleCount=sale_count,
        totalSalesCents=total_cents,
    )
    return row


def list_show_and_sells(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    uc_pk = str(uc["unitCampaignId"])
    metrics, now = _event_sale_metrics(ledger.query_ledger_prefix(uc_pk, "SALE#")), common.now_utc()
    events = sorted(
        (_summarize_event(e, metrics, now) for e in ledger.query_ledger_prefix(uc_pk, "EVENT#")),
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


def create_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    uc_pk, uid, body = str(uc["unitCampaignId"]), str(meta["unitId"]), common.require_dict_body(req.json_body)
    idem_pair = common.check_idempotency(req, "createShowAndSell", uc_pk, body)
    if idem_pair[1] is not None and idem_pair[1].replay is not None:
        return json_response(idem_pair[1].replay, status_code=201)
    if uc.get("isActive", True) is False:
        raise AppError(ErrorCode.CONFLICT, "Unit Campaign is inactive", details={"subcode": "UNIT_CAMPAIGN_INACTIVE"})
    prods = common.load_catalog_products(str(uc["catalogId"]))
    v = ss.validate_event_create(
        {**body, "slots": _prep_slots(body.get("slots"))},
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
        conflict_msg="Unable to create Show & Sell event — verify Unit Campaign is active",
    )
    return json_response(res, status_code=201)


def _active_minutes(signups: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    mins: dict[str, int] = {}
    for row in signups:
        if row.get("status", "ACTIVE") == "ACTIVE":
            pid = common.signup_profile_id(row)
            mins[pid] = mins.get(pid, 0) + ledger.as_int(row.get("actualMinutes"))
    return mins


def _cash_expected(sales: Sequence[Mapping[str, Any]]) -> int:
    return sum(
        ledger.as_int(s.get("totalCents"))
        for s in sales
        if s.get("status", "ACTIVE") == "ACTIVE"
        and common.as_dict(s, "paymentMethodSnapshot").get("methodCode") == ss.BUILTIN_CASH_METHOD_CODE
    )


def _roster_entry(m: Mapping[str, Any], live_names: Mapping[str, str]) -> dict[str, Any]:
    pid = str(m["profileId"])
    return {
        "profileId": pid,
        "campaignId": str(m.get("campaignId", "")),
        "sellerName": live_names.get(pid) or str(m.get("sellerName") or pid),
    }


def _roster_list(members: Sequence[Mapping[str, Any]], live_names: Mapping[str, str]) -> list[dict[str, Any]]:
    rows = [
        _roster_entry(m, live_names) for m in members if m.get("status", "ACTIVE") == "ACTIVE" and m.get("profileId")
    ]
    return sorted(rows, key=lambda i: (i["sellerName"].casefold(), i["profileId"]))


def _event_allocs(uc_pk: str, event_id: str, prods: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    sellable = common.sellable_by_product(uc_pk)
    return [
        common.format_allocation(
            r,
            product_name=str(prods.get(str(r["productId"]), {}).get("productName", r["productId"])),
            sellable_kernel_qty=sellable.get(str(r["productId"]), 0),
        )
        for r in ledger.query_ledger_prefix(uc_pk, "ALLOC#")
        if r.get("showAndSellId") == event_id
    ]


def _detail_finals(uc_pk: str, event_id: str) -> list[dict[str, Any]]:
    return sorted(
        (common.format_finalization(r) for r in ledger.query_ledger_prefix(uc_pk, f"FINAL#{event_id}#")),
        key=lambda i: ledger.as_int(i.get("versionNumber")),
        reverse=True,
    )


def _event_we_owe(uc_pk: str, eid: str) -> list[dict[str, Any]]:
    return [
        common.format_we_owe(r) for r in ledger.query_ledger_prefix(uc_pk, "WE_OWE#") if r.get("showAndSellId") == eid
    ]


def _event_products(event: Mapping[str, Any], prods: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(prods[pid]) for pid in common.as_list(event, "productIds") if pid in prods]


def get_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    uc_pk, eid = str(uc["unitCampaignId"]), str(event["showAndSellId"])
    prods, members = common.load_catalog_products(str(uc["catalogId"])), common.load_uc_members(uc_pk)
    signups = ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#")
    names = unit_auth.hydrate_live_seller_names(members, profile_ids=[common.signup_profile_id(r) for r in signups])
    sales = ledger.query_ledger_prefix(uc_pk, f"SALE#{eid}#")
    split = ss.compute_event_split_preview(
        ss.compute_whole_event_pool_cents(sales), str(event.get("splitMethod", "EQUAL")), _active_minutes(signups)
    )
    tz = str(meta.get("timezone", "UTC"))
    return json_response(
        {
            "event": common.format_event(event),
            "timezone": tz,
            "unit": {"unitId": str(meta["unitId"]), "displayName": str(meta.get("displayName", "")), "timezone": tz},
            "paymentMethods": unit_qr_ops.format_unit_payment_methods(meta, sign_qr=True),
            "products": _event_products(event, prods),
            "allocations": _event_allocs(uc_pk, eid, prods),
            "signups": [
                common.format_signup(r, seller_name=names.get(common.signup_profile_id(r), "")) for r in signups
            ],
            "sales": [common.format_sale(r) for r in sales],
            "weOwe": _event_we_owe(uc_pk, eid),
            "finalizations": _detail_finals(uc_pk, eid),
            "splitPreview": common.format_split_preview(split),
            "cashExpectedCents": _cash_expected(sales),
            "activeRosterMembers": _roster_list(members, names),
        }
    )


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
    if "address" in updates and updates["address"] is None:
        merged.pop("address", None)
    return merged


def update_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(
        req,
        "updateShowAndSell",
        allowed=_EDITABLE_STATUSES,
        disallow_msg="Event cannot be edited in its current status",
        disallow_subcode="EVENT_NOT_EDITABLE",
    )
    prods = common.load_catalog_products(str(op.unit_campaign["catalogId"]))
    used = op.body.get("weOweEnabled") is False and _has_we_owe_usage(op.uc_pk, op.event_id)
    updates = ss.validate_event_patch(op.body, valid_product_ids=prods.keys(), has_we_owe_usage=used)
    sets, rems, names, vals = _patch_expr(updates)
    now, next_ver, uow = common.now_iso(), op.expected_version + 1, TransactUnitOfWork()
    cond, cond_vals = expected_version_condition(op.expected_version)
    common.ledger_update(
        uow,
        op.uc_pk,
        op.event_id,
        _format_update_expr(sets, rems),
        cond=cond,
        names=names or None,
        vals={**cond_vals, ":nv": next_ver, ":n": now, ":c": caller_id, **vals},
    )
    common.commit_tx(uow, req, "updateShowAndSell", op.uc_pk, op.body, {})
    return json_response({"event": common.format_event(_patched_event_dict(op.event, updates, next_ver, now))})


def _cancel_one_alloc(
    uow: TransactUnitOfWork, uc_pk: str, alloc: Mapping[str, Any], eid: str, reason: str, req: HttpRequest, now: str
) -> None:
    rem = ledger.as_int(alloc.get("remainingQty"))
    cond, cond_vals = expected_version_condition(ledger.as_int(alloc.get("version"), 1))
    common.ledger_update(
        uow,
        uc_pk,
        str(alloc["sk"]),
        "SET #st = :can, releasedQty = releasedQty + :r, remainingQty = :z, version = version + :o, updatedAt = :n",
        cond=f"{cond} AND #st = :op",
        names={"#st": "status"},
        vals={**cond_vals, ":can": "CANCELLED", ":op": "OPEN", ":r": rem, ":z": 0, ":o": 1, ":n": now},
    )
    if rem > 0:
        common.put_ss_movement(
            uow, uc_pk, "EVENT_ALLOCATION_RELEASE", str(alloc["productId"]), rem, req, reason, now, event_id=eid
        )


def _cancel_allocs(uow: TransactUnitOfWork, uc_pk: str, eid: str, reason: str, req: HttpRequest, now: str) -> int:
    rows = [
        a
        for a in ledger.query_ledger_prefix(uc_pk, "ALLOC#")
        if a.get("showAndSellId") == eid and a.get("status") == "OPEN"
    ]
    for alloc in rows:
        _cancel_one_alloc(uow, uc_pk, alloc, eid, reason, req, now)
    return len(rows)


def _cancel_signups(
    uow: TransactUnitOfWork, uc_pk: str, eid: str, slots_by_id: Mapping[str, Mapping[str, Any]], now: str
) -> int:
    rows = [s for s in ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#") if s.get("status") == "ACTIVE"]
    for s in rows:
        sid, pid = str(s["slotId"]), common.signup_profile_id(s)
        cond, cond_vals = expected_version_condition(ledger.as_int(s.get("version"), 1))
        common.ledger_update(
            uow,
            uc_pk,
            str(s["sk"]),
            "SET #st = :can, version = version + :o, updatedAt = :n",
            cond=cond,
            names={"#st": "status"},
            vals={**cond_vals, ":can": "CANCELLED", ":o": 1, ":n": now},
        )
        if sid in slots_by_id:
            common.ledger_update(
                uow,
                ledger.scout_commit_pk(pid),
                ledger.scout_commit_sk(str(slots_by_id[sid]["startAt"]), eid, sid),
                "SET #st = :can, updatedAt = :n",
                names={"#st": "status"},
                vals={":can": "CANCELLED", ":n": now},
            )
    return len(rows)


def cancel_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    _, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    uc_pk, eid, body = str(uc["unitCampaignId"]), str(event["showAndSellId"]), common.require_dict_body(req.json_body)
    exp_ver = inv_d.validate_expected_version(body.get("expectedVersion"))
    idem_pair = common.check_idempotency(req, "cancelShowAndSell", uc_pk, body)
    if idem_pair[1] is not None and idem_pair[1].replay is not None:
        return json_response(idem_pair[1].replay)
    now_dt = common.now_utc()
    reason = ss.validate_event_cancel(str(event["status"]), str(event["startAt"]), now_dt, body.get("reason"))
    ledger.assert_version_matches(ledger.as_int(event.get("version"), 1), exp_ver)
    now, raw_slots = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), common.as_list(event, "slots")
    zeroed, uow = [{**dict(s), "activeCount": 0} for s in raw_slots], TransactUnitOfWork()
    next_ver = common.append_event_version_bump(
        uow,
        uc_pk,
        eid,
        exp_ver,
        caller_id,
        now,
        extra_clauses=("#st = :c", "cancellationReason = :r", "slots = :s"),
        extra_names={"#st": "status"},
        extra_values={":c": "CANCELLED", ":r": reason, ":s": zeroed},
    )
    released = _cancel_allocs(uow, uc_pk, eid, reason, req, now)
    cancelled = _cancel_signups(uow, uc_pk, eid, {str(s["slotId"]): s for s in raw_slots}, now)
    updated = {
        **event,
        "status": "CANCELLED",
        "cancellationReason": reason,
        "slots": zeroed,
        "version": next_ver,
        "updatedAt": now,
    }
    payload = {
        "event": common.format_event(updated, now_dt),
        "releasedAllocations": released,
        "cancelledSignups": cancelled,
    }
    return json_response(common.commit_tx(uow, req, "cancelShowAndSell", uc_pk, body, payload, idem_pair=idem_pair))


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


def _shift_commit(
    uow: TransactUnitOfWork, pid: str, event: Mapping[str, Any], old: Mapping[str, Any], sp: ss.SlotSpec, now: str
) -> None:
    cpk, eid = ledger.scout_commit_pk(pid), str(event["showAndSellId"])
    old_sk = ledger.scout_commit_sk(str(old["startAt"]), eid, sp.slot_id)
    if str(old["startAt"]) == sp.start_at:
        common.ledger_update(uow, cpk, old_sk, "SET endAt = :e, updatedAt = :n", vals={":e": sp.end_at, ":n": now})
        return
    common.ledger_update(
        uow,
        cpk,
        old_sk,
        "SET #st = :can, updatedAt = :n",
        names={"#st": "status"},
        vals={":can": "CANCELLED", ":n": now},
    )
    item = {
        "pk": cpk,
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
    common.ledger_put(
        uow, item, cond="attribute_not_exists(pk) OR #st = :can", names={"#st": "status"}, vals={":can": "CANCELLED"}
    )


def _active_slots_by_profile(uc_pk: str, eid: str) -> dict[str, list[str]]:
    by_pid: dict[str, list[str]] = {}
    for s in ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#"):
        if s.get("status") == "ACTIVE":
            by_pid.setdefault(common.signup_profile_id(s), []).append(str(s["slotId"]))
    return by_pid


def _apply_shifts(
    uow: TransactUnitOfWork,
    uc_pk: str,
    event: Mapping[str, Any],
    old_slots: Mapping[str, Mapping[str, Any]],
    new_slots: Mapping[str, ss.SlotSpec],
    changed: set[str],
    now: str,
) -> None:
    for pid, held in sorted(_active_slots_by_profile(uc_pk, str(event["showAndSellId"])).items()):
        shifted = [sid for sid in held if sid in changed]
        if shifted:
            _shift_one_scout(uow, pid, held, shifted, event, old_slots, new_slots, now)


def _shift_one_scout(
    uow: TransactUnitOfWork,
    pid: str,
    held: Sequence[str],
    shifted: Sequence[str],
    event: Mapping[str, Any],
    old_slots: Mapping[str, Mapping[str, Any]],
    new_slots: Mapping[str, ss.SlotSpec],
    now: str,
) -> None:
    cpk = ledger.scout_commit_pk(pid)
    commits = query_all_items(
        tables.unit_campaign_ledger,
        {"KeyConditionExpression": Key("pk").eq(cpk) & Key("sk").begins_with("COMMIT#"), "ConsistentRead": True},
    )
    _check_overlaps(pid, str(event["showAndSellId"]), commits, [new_slots[sid] for sid in held])
    common.append_scout_guard_bump(uow, pid, ledger.get_ledger_item(cpk, "GUARD"), now)
    for sid in shifted:
        _shift_commit(uow, pid, event, old_slots[sid], new_slots[sid], now)


def update_show_and_sell_slots(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(
        req,
        "updateShowAndSellSlots",
        allowed=frozenset({"SCHEDULED"}),
        disallow_msg="Slots can only be updated while event is SCHEDULED",
        disallow_subcode="EVENT_NOT_SCHEDULED",
    )
    raw_slots = common.as_list(op.event, "slots")
    validated = ss.validate_slots(
        op.body.get("slots"), str(op.event["startAt"]), str(op.event["endAt"]), existing_slots=raw_slots
    )
    old_slots, new_slots = {str(s["slotId"]): s for s in raw_slots}, {sp.slot_id: sp for sp in validated}
    changed, now, uow = _changed_slot_ids(old_slots, new_slots), common.now_iso(), TransactUnitOfWork()
    if changed:
        _apply_shifts(uow, op.uc_pk, op.event, old_slots, new_slots, changed, now)
    slot_dicts = [sp.to_dict() for sp in validated]
    next_ver = common.append_event_version_bump(
        uow,
        op.uc_pk,
        op.event_id,
        op.expected_version,
        caller_id,
        now,
        extra_clauses=("slots = :slots",),
        extra_values={":slots": slot_dicts},
    )
    common.commit_tx(uow, req, "updateShowAndSellSlots", op.uc_pk, op.body, {})
    return json_response(
        {"event": common.format_event({**op.event, "slots": slot_dicts, "version": next_ver, "updatedAt": now})}
    )
