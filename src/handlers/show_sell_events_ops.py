from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

from . import show_sell_common as common
from . import unit_qr_ops

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.domain import show_and_sell as ss
    from src.storage import unit_ledger as ledger
    from src.storage.uow import MAX_TRANSACT_ITEMS, TransactUnitOfWork, expected_version_condition
    from src.utils import ids, unit_auth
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
        from storage.uow import MAX_TRANSACT_ITEMS, TransactUnitOfWork, expected_version_condition
        from utils import ids, unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
        from utils.logging import get_logger
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import show_and_sell as ss
        from ..storage import unit_ledger as ledger
        from ..storage.uow import MAX_TRANSACT_ITEMS, TransactUnitOfWork, expected_version_condition
        from ..utils import ids, unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response
        from ..utils.logging import get_logger
        from ..utils.pagination import query_all_items

logger = get_logger(__name__)
_EDITABLE_STATUSES: frozenset[str] = frozenset({"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"})
_ALL_SECTIONS: frozenset[str] = frozenset({"slots", "allocations", "sales", "weOwe", "finalization", "print"})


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


def create_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    meta, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    uc_pk, uid, body = str(uc["unitCampaignId"]), str(meta["unitId"]), common.require_dict_body(req.json_body)
    idem_pair = common.check_idempotency(req, "createShowAndSell", uc_pk, body, resource_scope=uc_pk)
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
        resource_scope=uc_pk,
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


def _event_allocs(
    uc_pk: str, event_id: str, product_ids: Sequence[str], prods: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    sellable = common.sellable_by_product(uc_pk)
    return [
        common.format_allocation(
            r,
            product_name=str(prods.get(str(r["productId"]), {}).get("productName", r["productId"])),
            sellable_kernel_qty=sellable.get(str(r["productId"]), 0),
        )
        for r in common.load_event_allocations_batch(uc_pk, event_id, product_ids)
        if r.get("showAndSellId") == event_id
    ]


def _event_we_owe(uc_pk: str, eid: str) -> list[dict[str, Any]]:
    return [
        common.format_we_owe(r) for r in ledger.query_ledger_prefix(uc_pk, "WE_OWE#") if r.get("showAndSellId") == eid
    ]


def _event_products(
    event: Mapping[str, Any],
    prods: Mapping[str, Mapping[str, Any]],
    historical_ids: set[str],
) -> list[dict[str, Any]]:
    ordered = list(dict.fromkeys(str(pid) for pid in common.as_list(event, "productIds")))
    ordered.extend(sorted(pid for pid in historical_ids if pid not in ordered))
    return [dict(prods.get(pid, {"productId": pid, "productName": pid, "priceCents": 0})) for pid in ordered]


def _needs_section(active: frozenset[str], *targets: str) -> bool:
    return any(t in active for t in targets)


def _active_member_ids(members: Sequence[Mapping[str, Any]]) -> list[str]:
    return [str(m["profileId"]) for m in members if m.get("status", "ACTIVE") == "ACTIVE" and m.get("profileId")]


def _detail_roster_and_signups(
    uc_pk: str, eid: str, active: frozenset[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    if not _needs_section(active, "slots", "finalization"):
        return [], [], {}
    members = common.load_uc_members(uc_pk)
    signups = ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#")
    all_profile_ids = [*_active_member_ids(members), *(common.signup_profile_id(r) for r in signups)]
    names = unit_auth.hydrate_live_seller_names(members, profile_ids=all_profile_ids)
    return members, signups, names


def _resolve_event_context(
    req: HttpRequest, verified_context: tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    if verified_context is not None:
        return verified_context
    return common.load_event_for_admin(common.require_caller_id(req), req.path_params["showAndSellId"])


def _load_detail_allocs(
    uc_pk: str,
    eid: str,
    event: Mapping[str, Any],
    prods: Mapping[str, Mapping[str, Any]],
    *,
    want_allocs: bool,
    sales: Sequence[Mapping[str, Any]] | None,
    finals: Sequence[Mapping[str, Any]] | None,
) -> tuple[list[dict[str, Any]], set[str]]:
    if not want_allocs:
        return [], set()
    historical_ids = common.event_historical_product_ids(uc_pk, eid, sales=sales, finals=finals)
    all_product_ids = list(
        dict.fromkeys([*(str(p) for p in common.as_list(event, "productIds")), *sorted(historical_ids)])
    )
    return _event_allocs(uc_pk, eid, all_product_ids, prods), historical_ids


def _load_prefix_if(uc_pk: str, prefix: str, wanted: bool) -> list[dict[str, Any]]:
    return ledger.query_ledger_prefix(uc_pk, prefix) if wanted else []


def _wants_sales(active: frozenset[str], event: Mapping[str, Any]) -> bool:
    return _needs_section(active, "sales", "finalization") or (
        "allocations" in active and event.get("status") == "REOPENED"
    )


def _load_detail_sections(
    uc_pk: str, eid: str, event: Mapping[str, Any], active: frozenset[str], prods: Mapping[str, Mapping[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], set[str]]:
    want_sales = _wants_sales(active, event)
    want_finals = _needs_section(active, "finalization", "allocations", "print")
    sales = _load_prefix_if(uc_pk, f"SALE#{eid}#", want_sales)
    finals = _load_prefix_if(uc_pk, f"FINAL#{eid}#", want_finals)
    allocs, historical_ids = _load_detail_allocs(
        uc_pk,
        eid,
        event,
        prods,
        want_allocs=_needs_section(active, "allocations", "sales", "finalization", "print"),
        sales=sales if want_sales else (),
        finals=finals if want_finals else (),
    )
    we_owe = _event_we_owe(uc_pk, eid) if "weOwe" in active else []
    return sales, finals, allocs, we_owe, historical_ids


def _format_finals_desc(finals: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        (common.format_finalization(r) for r in finals),
        key=lambda i: ledger.as_int(i.get("versionNumber")),
        reverse=True,
    )


def get_show_and_sell(
    req: HttpRequest,
    *,
    verified_context: tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None = None,
    sections: frozenset[str] | None = None,
) -> HttpResponse:
    meta, uc, event = _resolve_event_context(req, verified_context)
    active = _ALL_SECTIONS if sections is None else sections
    uc_pk, eid = str(uc["unitCampaignId"]), str(event["showAndSellId"])
    prods = common.load_catalog_products(str(uc["catalogId"]))
    members, signups, names = _detail_roster_and_signups(uc_pk, eid, active)
    sales, finals, allocs, we_owe, historical_ids = _load_detail_sections(uc_pk, eid, event, active, prods)
    split = ss.compute_event_split_preview(
        ss.compute_whole_event_pool_cents(sales), str(event.get("splitMethod", "EQUAL")), _active_minutes(signups)
    )
    tz = str(meta.get("timezone", "UTC"))
    pms = (
        unit_qr_ops.format_unit_payment_methods(meta, sign_qr=True) if _needs_section(active, "sales", "print") else []
    )
    return json_response(
        {
            "event": common.format_event(event),
            "timezone": tz,
            "unit": {"unitId": str(meta["unitId"]), "displayName": str(meta.get("displayName", "")), "timezone": tz},
            "paymentMethods": pms,
            "products": _event_products(event, prods, historical_ids),
            "allocations": allocs,
            "signups": [
                common.format_signup(r, seller_name=names.get(common.signup_profile_id(r), "")) for r in signups
            ],
            "sales": [common.format_sale(r) for r in sales],
            "weOwe": we_owe,
            "finalizations": _format_finals_desc(finals),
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
    _check_removed_products(op, updates)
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
    common.commit_tx(uow, req, "updateShowAndSell", op.uc_pk, op.body, {}, resource_scope=op.event_id)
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


def _append_one_signup_cancel(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    s: Mapping[str, Any],
    slots_by_id: Mapping[str, Mapping[str, Any]],
    now: str,
) -> None:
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


def _next_pre_batch(pre_batches: list[TransactUnitOfWork], needed: int) -> TransactUnitOfWork:
    if not pre_batches or pre_batches[-1].item_count + needed > MAX_TRANSACT_ITEMS:
        pre_batches.append(TransactUnitOfWork())
    return pre_batches[-1]


def _pick_target_uow(
    final_uow: TransactUnitOfWork, pre_batches: list[TransactUnitOfWork], needed: int, final_limit: int
) -> TransactUnitOfWork:
    if final_uow.item_count + needed <= final_limit:
        return final_uow
    return _next_pre_batch(pre_batches, needed)


def _cancel_signup_chunks(
    final_uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    slots_by_id: Mapping[str, Mapping[str, Any]],
    now: str,
    *,
    reserve_for_idem: int,
) -> tuple[int, list[TransactUnitOfWork]]:
    rows = [s for s in ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#") if s.get("status") == "ACTIVE"]
    pre_batches: list[TransactUnitOfWork] = []
    final_limit = MAX_TRANSACT_ITEMS - reserve_for_idem
    for s in rows:
        needed = 2 if str(s["slotId"]) in slots_by_id else 1
        target = _pick_target_uow(final_uow, pre_batches, needed, final_limit)
        _append_one_signup_cancel(target, uc_pk, eid, s, slots_by_id, now)
    return len(rows), pre_batches


def _commit_pre_batches(pre_batches: Sequence[TransactUnitOfWork]) -> None:
    for extra_uow in pre_batches:
        extra_uow.commit(conflict_subcode="VERSION_MISMATCH", conflict_message=common.EVENT_VERSION_MISMATCH_MSG)


def cancel_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    _, uc, event = common.load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    uc_pk, eid, body = str(uc["unitCampaignId"]), str(event["showAndSellId"]), common.require_dict_body(req.json_body)
    exp_ver = inv_d.validate_expected_version(body.get("expectedVersion"))
    idem_pair = common.check_idempotency(req, "cancelShowAndSell", uc_pk, body, resource_scope=eid)
    if idem_pair[1] is not None and idem_pair[1].replay is not None:
        return json_response(idem_pair[1].replay)
    now_dt = common.now_utc()
    ledger.assert_version_matches(ledger.as_int(event.get("version"), 1), exp_ver, common.EVENT_VERSION_MISMATCH_MSG)
    reason = ss.validate_event_cancel(str(event["status"]), str(event["startAt"]), now_dt, body.get("reason"))
    now, raw_slots = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), common.as_list(event, "slots")
    zeroed, final_uow = [{**dict(s), "activeCount": 0} for s in raw_slots], TransactUnitOfWork()
    next_ver = common.append_event_version_bump(
        final_uow,
        uc_pk,
        eid,
        exp_ver,
        caller_id,
        now,
        extra_clauses=("#st = :c", "cancellationReason = :r", "slots = :s"),
        extra_names={"#st": "status"},
        extra_values={":c": "CANCELLED", ":r": reason, ":s": zeroed},
    )
    released = _cancel_allocs(final_uow, uc_pk, eid, reason, req, now)
    cancelled, pre_batches = _cancel_signup_chunks(
        final_uow,
        uc_pk,
        eid,
        {str(s["slotId"]): s for s in raw_slots},
        now,
        reserve_for_idem=int(idem_pair[0] is not None),
    )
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
    _commit_pre_batches(pre_batches)
    result = common.commit_tx(
        final_uow, req, "cancelShowAndSell", uc_pk, body, payload, resource_scope=eid, idem_pair=idem_pair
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

    @property
    def op_count(self) -> int:
        return len(self.stale_sks) + int(self.needs_end_update) + int(self.needs_put)


@dataclass(frozen=True)
class _ScoutShiftPlan:
    profile_id: str
    guard_item: Mapping[str, Any] | None
    slot_ops: tuple[_SlotShiftOp, ...]

    @property
    def op_count(self) -> int:
        return 1 + sum(op.op_count for op in self.slot_ops)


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


def _apply_slot_shift_op(
    uow: TransactUnitOfWork, cpk: str, pid: str, event: Mapping[str, Any], op: _SlotShiftOp, now: str
) -> None:
    eid = str(event["showAndSellId"])
    for stale_sk in op.stale_sks:
        common.ledger_update(
            uow,
            cpk,
            stale_sk,
            "SET #st = :can, updatedAt = :n",
            names={"#st": "status"},
            vals={":can": "CANCELLED", ":n": now},
        )
    if op.needs_end_update and op.same_start_sk is not None:
        common.ledger_update(
            uow, cpk, op.same_start_sk, "SET endAt = :e, updatedAt = :n", vals={":e": op.spec.end_at, ":n": now}
        )
    if op.needs_put:
        item = {
            "pk": cpk,
            "sk": ledger.scout_commit_sk(op.spec.start_at, eid, op.spec.slot_id),
            "scoutProfileId": pid,
            "unitId": str(event["unitId"]),
            "unitCampaignId": str(event["unitCampaignId"]),
            "showAndSellId": eid,
            "slotId": op.spec.slot_id,
            "startAt": op.spec.start_at,
            "endAt": op.spec.end_at,
            "status": "ACTIVE",
            "updatedAt": now,
        }
        common.ledger_put(
            uow,
            item,
            cond="attribute_not_exists(pk) OR #st = :can",
            names={"#st": "status"},
            vals={":can": "CANCELLED"},
        )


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


def _build_scout_shift_plan(
    pid: str,
    held: Sequence[str],
    shifted: Sequence[str],
    eid: str,
    new_slots: Mapping[str, ss.SlotSpec],
) -> _ScoutShiftPlan | None:
    cpk = ledger.scout_commit_pk(pid)
    commits, guard_item = _scout_commit_and_guard_rows(cpk)
    _check_overlaps(pid, eid, commits, [new_slots[sid] for sid in held])
    slot_ops = tuple(op for sid in shifted if (op := _plan_slot_shift(commits, eid, new_slots[sid])) is not None)
    if not slot_ops:
        return None
    return _ScoutShiftPlan(profile_id=pid, guard_item=guard_item, slot_ops=slot_ops)


def _apply_scout_shift_plan(uow: TransactUnitOfWork, plan: _ScoutShiftPlan, event: Mapping[str, Any], now: str) -> None:
    cpk = ledger.scout_commit_pk(plan.profile_id)
    common.append_scout_guard_bump(uow, plan.profile_id, plan.guard_item, now)
    for op in plan.slot_ops:
        _apply_slot_shift_op(uow, cpk, plan.profile_id, event, op, now)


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


def _pack_shift_plans(
    final_uow: TransactUnitOfWork, plans: Sequence[_ScoutShiftPlan], event: Mapping[str, Any], now: str
) -> list[TransactUnitOfWork]:
    pre_batches: list[TransactUnitOfWork] = []
    final_limit = MAX_TRANSACT_ITEMS - 1
    for plan in plans:
        target = _pick_target_uow(final_uow, pre_batches, plan.op_count, final_limit)
        _apply_scout_shift_plan(target, plan, event, now)
    return pre_batches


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
    changed = _changed_slot_ids(old_slots, new_slots)
    plans = _plan_and_check_all_shifts(op.uc_pk, op.event_id, new_slots, changed)
    now, final_uow = common.now_iso(), TransactUnitOfWork()
    pre_batches = _pack_shift_plans(final_uow, plans, op.event, now)
    slot_dicts = [sp.to_dict() for sp in validated]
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
    _commit_pre_batches(pre_batches)
    common.commit_tx(final_uow, req, "updateShowAndSellSlots", op.uc_pk, op.body, {}, resource_scope=op.event_id)
    return json_response(
        {"event": common.format_event({**op.event, "slots": slot_dicts, "version": next_ver, "updatedAt": now})}
    )
