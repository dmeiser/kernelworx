from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from . import show_sell_common as common
from . import show_sell_sales_ops as sales_ops

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.domain import show_and_sell as ss
    from src.storage import unit_ledger as ledger
    from src.storage.uow import TransactUnitOfWork, expected_version_condition
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, json_response
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from domain import show_and_sell as ss
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import show_and_sell as ss
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response


def _require_non_neg_int(val: Any, message: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise AppError(ErrorCode.INVALID_INPUT, message)
    return val


def _parse_int_map(raw: Any, label: str) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an object")
    return {str(k): _require_non_neg_int(v, f"{label} values must be non-negative integers") for k, v in raw.items()}


def save_rounding_draft(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(
        req,
        "saveRoundingDraft",
        allowed=ss.SALE_ALLOWED_STATUSES,
        disallow_msg="Rounding draft cannot be updated in the current event status",
        disallow_subcode="EVENT_STATUS_DISALLOWS_ROUNDING",
    )
    raw_map = (
        op.body["roundingAssignments"] if "roundingAssignments" in op.body else op.body.get("roundingDraftByProfileId")
    )
    rounding_map = _parse_int_map(raw_map, "roundingAssignments")
    uow = TransactUnitOfWork()
    next_ver = common.append_event_version_bump(
        uow,
        op.uc_pk,
        op.event_id,
        op.expected_version,
        caller_id,
        common.now_iso(),
        extra_clauses=("roundingDraftByProfileId = :rd",),
        extra_values={":rd": rounding_map},
    )
    common.commit_tx(uow, req, "saveRoundingDraft", op.uc_pk, op.body, {})
    return json_response({"eventVersion": next_ver, "version": next_ver, "roundingDraftByProfileId": rounding_map})


def _parse_return_entry(entry: Any) -> tuple[str, int]:
    if not isinstance(entry, Mapping) or not entry.get("productId"):
        raise AppError(ErrorCode.INVALID_INPUT, "Each return line must include productId")
    return str(entry["productId"]), _require_non_neg_int(
        entry.get("actualReturnQty", 0), "actualReturnQty must be a non-negative integer"
    )


def _parse_returns_map(raw: Any) -> dict[str, int]:
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        return _parse_int_map(raw, "returnsByProductId")
    if not isinstance(raw, list):
        raise AppError(ErrorCode.INVALID_INPUT, "returnsByProductId must be an object or list")
    return dict(_parse_return_entry(e) for e in raw)


def _resolve_rounding(body: Mapping[str, Any], event: Mapping[str, Any]) -> dict[str, int] | None:
    if body.get("roundingAssignments") is not None:
        return _parse_int_map(body["roundingAssignments"], "roundingAssignments")
    saved = common.as_dict(event, "roundingDraftByProfileId")
    return {str(k): ledger.as_int(v) for k, v in saved.items()} if saved else None


def _desired_ow_lines(
    sales: Sequence[Mapping[str, Any]],
) -> dict[tuple[str, str], tuple[Mapping[str, Any], Mapping[str, Any]]]:
    return {
        (str(s["saleId"]), str(ln["lineItemId"])): (s, ln)
        for s in sales
        for ln in common.as_list(s, "lineItems")
        if ledger.as_int(ln.get("weOweQty")) > 0
    }


def _reconcile_one_ow_entry(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    key: tuple[str, str],
    ow: Mapping[str, Any],
    desired: Mapping[tuple[str, str], tuple[Mapping[str, Any], Mapping[str, Any]]],
    req: HttpRequest,
    now: str,
) -> int:
    match = desired.get(key)
    qty = ledger.as_int(match[1].get("weOweQty")) if match is not None else 0
    buyer_name = str(match[0].get("buyerName") or "") if match is not None else ""
    return sales_ops.reconcile_we_owe_line(
        uow, uc_pk, eid, key[0], ow, qty, buyer_name=buyer_name, req=req, reason=f"Re-finalize {eid}", now=now
    )


def _reconcile_existing_ow(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    existing: Mapping[tuple[str, str], Mapping[str, Any]],
    desired: Mapping[tuple[str, str], tuple[Mapping[str, Any], Mapping[str, Any]]],
    req: HttpRequest,
    now: str,
) -> dict[str, int]:
    sold_deltas: dict[str, int] = {}
    for key, ow in existing.items():
        rel = _reconcile_one_ow_entry(uow, uc_pk, eid, key, ow, desired, req, now)
        if rel > 0:
            pid = str(ow["productId"])
            sold_deltas[pid] = sold_deltas.get(pid, 0) - rel
    return sold_deltas


def _reconcile_reopened_ow(
    uow: TransactUnitOfWork,
    uid: str,
    uc_pk: str,
    eid: str,
    sales: Sequence[Mapping[str, Any]],
    req: HttpRequest,
    now: str,
) -> dict[str, int]:
    desired = _desired_ow_lines(sales)
    existing = {
        (str(ow["saleId"]), str(ow["lineItemId"])): ow
        for ow in ledger.query_ledger_prefix(uc_pk, "WE_OWE#")
        if ow.get("showAndSellId") == eid
    }
    sold_deltas = _reconcile_existing_ow(uow, uc_pk, eid, existing, desired, req, now)
    for key, (sale, ln) in desired.items():
        if key not in existing:
            sales_ops.put_we_owe_with_pointer(
                uow, uid, uc_pk, sales_ops.build_we_owe_item(uc_pk, uid, eid, key[0], ln, sale, now)
            )
    return sold_deltas


def _apply_auto_step(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    row: Mapping[str, Any],
    step: inv_d.AutoReductionStep,
    product_name: str,
    req: HttpRequest,
    now: str,
) -> dict[str, Any]:
    cond, vals = expected_version_condition(ledger.as_int(row.get("version"), 1))
    common.ledger_update(
        uow,
        uc_pk,
        str(row["sk"]),
        "SET remainingQty = :rem, releasedQty = releasedQty + :red, version = version + :o, updatedAt = :n",
        cond=f"{cond} AND #st = :op",
        names={"#st": "status"},
        vals={**vals, ":rem": step.new_remaining_qty, ":red": step.reduction_qty, ":o": 1, ":n": now, ":op": "OPEN"},
    )
    common.put_ss_movement(
        uow,
        uc_pk,
        "EVENT_AUTO_REDUCE",
        step.product_id,
        -step.reduction_qty,
        req,
        f"Auto-reduced after finalizing {eid}",
        now,
        event_id=step.show_and_sell_id,
    )
    return {
        "code": "AUTOMATIC_ALLOCATION_REDUCTION",
        "showAndSellId": step.show_and_sell_id,
        "productId": step.product_id,
        "productName": product_name,
        "previousRemainingQty": step.previous_remaining_qty,
        "newRemainingQty": step.new_remaining_qty,
        "reductionQty": step.reduction_qty,
        "message": f"{product_name} allocation for {step.show_and_sell_id} auto-reduced from {step.previous_remaining_qty} to {step.new_remaining_qty}.",
    }


def _auto_reduce_product(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    pid: str,
    product_name: str,
    new_sellable: int,
    other_open: Sequence[Mapping[str, Any]],
    req: HttpRequest,
    now: str,
) -> list[dict[str, Any]]:
    by_eid = {str(r["showAndSellId"]): r for r in other_open if r.get("productId") == pid}
    windows = [
        inv_d.AllocationWindow(
            show_and_sell_id=k,
            product_id=pid,
            start_at_iso=str(r["startAt"]),
            end_at_iso=str(r["endAt"]),
            remaining_qty=ledger.as_int(r.get("remainingQty")),
        )
        for k, r in by_eid.items()
    ]
    return [
        _apply_auto_step(uow, uc_pk, eid, by_eid[s.show_and_sell_id], s, product_name, req, now)
        for s in inv_d.plan_allocation_auto_reduction(new_sellable, windows)
    ]


def _release_event_allocs(uow: TransactUnitOfWork, uc_pk: str, allocs: Sequence[Mapping[str, Any]], now: str) -> None:
    for r in allocs:
        if r.get("status") == "OPEN":
            cond, vals = expected_version_condition(ledger.as_int(r.get("version"), 1))
            common.ledger_update(
                uow,
                uc_pk,
                str(r["sk"]),
                "SET #st = :rel, releasedQty = releasedQty + :rem, remainingQty = :z, version = version + :o, updatedAt = :n",
                cond=cond,
                names={"#st": "status"},
                vals={
                    **vals,
                    ":rel": "RELEASED",
                    ":rem": ledger.as_int(r.get("remainingQty")),
                    ":z": 0,
                    ":o": 1,
                    ":n": now,
                },
            )


def _apply_one_finalize_product(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    pid: str,
    pd: int,
    sd: int,
    other_open: Sequence[Mapping[str, Any]],
    product_names: Mapping[str, str],
    req: HttpRequest,
    now: str,
) -> list[dict[str, Any]]:
    bal = ledger.balance_from_item(pid, ledger.get_ledger_item(uc_pk, ledger.balance_sk(pid)))
    if pd != 0 or sd != 0:
        common.append_balance_upsert(uow, uc_pk, bal, phys_delta=pd, sold_delta=sd, now=now)
    if pd != 0:
        common.put_ss_movement(
            uow,
            uc_pk,
            "SHOW_AND_SELL_FINALIZATION_VARIANCE",
            pid,
            pd,
            req,
            f"Finalization variance for {eid}",
            now,
            event_id=eid,
        )
    sellable = (bal.kernel_physical_qty + pd) - (bal.sold_in_possession_qty + sd)
    return _auto_reduce_product(uow, uc_pk, eid, pid, product_names.get(pid, pid), sellable, other_open, req, now)


def _apply_stock_and_reductions(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    deltas: Sequence[ss.FinalizationStockDelta],
    ow_deltas: Mapping[str, int],
    other_open: Sequence[Mapping[str, Any]],
    product_names: Mapping[str, str],
    req: HttpRequest,
    now: str,
) -> list[dict[str, Any]]:
    by_pid = {d.product_id: d for d in deltas}
    warnings: list[dict[str, Any]] = []
    for pid in sorted(set(by_pid) | set(ow_deltas) | {str(r["productId"]) for r in other_open}):
        pd = by_pid[pid].balance_delta if pid in by_pid else 0
        warnings.extend(
            _apply_one_finalize_product(
                uow, uc_pk, eid, pid, pd, ow_deltas.get(pid, 0), other_open, product_names, req, now
            )
        )
    return warnings


def _put_credit_summary(
    uow: TransactUnitOfWork, uc_pk: str, eid: str, fid: str, pid: str, cid: str, amt: int, mins: int, now: str
) -> None:
    sk = ledger.credit_summary_sk(cid)
    existing = ledger.get_ledger_item(uc_pk, sk)
    by_event = {
        **common.as_dict(existing or {}, "byShowAndSellId"),
        eid: {"finalizationId": fid, "amountCents": amt, "actualMinutes": mins},
    }
    total = sum(ledger.as_int(v.get("amountCents")) for v in by_event.values() if isinstance(v, Mapping))
    common.put_versioned_item(
        uow,
        {
            "pk": uc_pk,
            "sk": sk,
            "unitCampaignId": uc_pk,
            "campaignId": cid,
            "profileId": pid,
            "approvedAmountCents": total,
            "byShowAndSellId": by_event,
            "version": (ledger.as_int(existing.get("version")) + 1) if existing else 1,
            "updatedAt": now,
        },
        existing,
    )


def _update_credit_summaries(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    fid: str,
    camp_by_pid: Mapping[str, str],
    split: ss.EventSplitPreview,
    mins_by_pid: Mapping[str, int],
    now: str,
) -> None:
    for pid, amt in sorted(split.final_shares_by_profile.items()):
        if cid := camp_by_pid.get(pid, ""):
            _put_credit_summary(uow, uc_pk, eid, fid, pid, cid, amt, mins_by_pid.get(pid, 0), now)


def _sum_imm_sold(sales: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for sale in sales:
        for ln in common.as_list(sale, "lineItems"):
            pid = str(ln["productId"])
            totals[pid] = totals.get(pid, 0) + ledger.as_int(ln.get("immediateQty"))
    return totals


def _collect_work(signups: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, str]]:
    work: list[dict[str, Any]] = []
    mins: dict[str, int] = {}
    camps: dict[str, str] = {}
    for r in signups:
        if r.get("status") != "ACTIVE":
            continue
        pid, m = common.signup_profile_id(r), ledger.as_int(r.get("actualMinutes"))
        mins[pid] = mins.get(pid, 0) + m
        if r.get("campaignId"):
            camps[pid] = str(r["campaignId"])
        if m > 0:
            work.append({"profileId": pid, "slotId": str(r["slotId"]), "actualMinutes": m})
    return work, mins, camps


def _write_snapshot(
    uow: TransactUnitOfWork,
    op: common.EventOp,
    fid: str,
    snap: dict[str, Any],
    prior: Mapping[str, Any] | None,
    rd: Mapping[str, int] | None,
    caller_id: str,
    now: str,
) -> dict[str, Any]:
    common.ledger_put(uow, {"pk": op.uc_pk, "sk": fid, **snap}, cond="attribute_not_exists(pk)")
    if prior is not None:
        common.ledger_update(
            uow, op.uc_pk, str(prior["sk"]), "SET #st = :sup", names={"#st": "status"}, vals={":sup": "SUPERSEDED"}
        )
    rd_dict = dict(rd or {})
    next_ver = common.append_event_version_bump(
        uow,
        op.uc_pk,
        op.event_id,
        op.expected_version,
        caller_id,
        now,
        extra_clauses=(
            "#st = :fin",
            "approvedFinalizationId = :fid",
            "latestFinalizationId = :fid",
            "roundingDraftByProfileId = :rd",
        ),
        extra_names={"#st": "status"},
        extra_values={":fin": "FINALIZED", ":fid": fid, ":rd": rd_dict},
    )
    return {
        **op.event,
        "status": "FINALIZED",
        "approvedFinalizationId": fid,
        "latestFinalizationId": fid,
        "roundingDraftByProfileId": rd_dict,
        "version": next_ver,
        "updatedAt": now,
    }


def _prior_suspended(op: common.EventOp) -> dict[str, Any] | None:
    if op.eff_status != "REOPENED" or not op.event.get("latestFinalizationId"):
        return None
    return ledger.get_ledger_item(op.uc_pk, str(op.event["latestFinalizationId"]))


def _partition_allocs(uc_pk: str, event_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ev_allocs: list[dict[str, Any]] = []
    other_open: list[dict[str, Any]] = []
    for row in ledger.query_ledger_prefix(uc_pk, "ALLOC#"):
        if row.get("showAndSellId") == event_id:
            ev_allocs.append(row)
        elif row.get("status") == "OPEN":
            other_open.append(row)
    return ev_allocs, other_open


def _active_event_sales(uc_pk: str, event_id: str) -> list[dict[str, Any]]:
    return [s for s in ledger.query_ledger_prefix(uc_pk, f"SALE#{event_id}#") if s.get("status", "ACTIVE") == "ACTIVE"]


def _product_name_map(catalog_id: str) -> dict[str, str]:
    return {pid: str(d.get("productName") or pid) for pid, d in common.load_catalog_products(catalog_id).items()}


def _compute_finalize_inputs(
    op: common.EventOp,
) -> tuple[
    dict[str, str],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, int],
    dict[str, str],
    ss.CashReconciliation,
    dict[str, int] | None,
    ss.EventSplitPreview,
    dict[str, Any] | None,
    tuple[ss.FinalizationStockDelta, ...],
]:
    product_names = _product_name_map(str(op.unit_campaign["catalogId"]))
    ev_allocs, other_open = _partition_allocs(op.uc_pk, op.event_id)
    sales = _active_event_sales(op.uc_pk, op.event_id)
    work, mins, camps = _collect_work(ledger.query_ledger_prefix(op.uc_pk, f"SIGNUP#{op.event_id}#"))
    cash = ss.compute_cash_reconciliation(
        sales,
        op.body.get("manualCashAdjustmentCents", op.body.get("manualAdjustmentCents", 0)),
        op.body.get("manualCashAdjustmentReason", op.body.get("adjustmentReason")),
        op.body.get("actualCashCents"),
        op.body.get("cashDiscrepancyReason", op.body.get("discrepancyExplanation")),
    )
    returns_map = _parse_returns_map(op.body.get("returnsByProductId"))
    rounding = _resolve_rounding(op.body, op.event)
    split = ss.compute_event_split_preview(
        ss.compute_whole_event_pool_cents(sales),
        str(op.event.get("splitMethod", "EQUAL")),
        mins,
        rounding,
        require_resolved=True,
    )
    prior = _prior_suspended(op)
    alloc_map = {str(r["productId"]): ledger.as_int(r.get("allocatedQty")) for r in ev_allocs}
    prior_lines = prior.get("returnLines") if prior else None
    deltas = ss.compute_finalization_stock_deltas(alloc_map, _sum_imm_sold(sales), returns_map, prior_lines)
    return product_names, ev_allocs, other_open, sales, work, mins, camps, cash, rounding, split, prior, deltas


def _next_final_ver(uc_pk: str, event_id: str) -> int:
    return (
        max(
            (ledger.as_int(f.get("versionNumber")) for f in ledger.query_ledger_prefix(uc_pk, f"FINAL#{event_id}#")),
            default=0,
        )
        + 1
    )


def finalize_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(
        req,
        "finalizeShowAndSell",
        allowed=ss.SALE_ALLOWED_STATUSES,
        disallow_msg="Event cannot be finalized in its current status",
        disallow_subcode="EVENT_STATUS_DISALLOWS_FINALIZE",
        idempotent=True,
    )
    if op.replay is not None:
        return json_response(op.replay)
    product_names, ev_allocs, other_open, sales, work, mins, camps, cash, rounding, split, prior, deltas = (
        _compute_finalize_inputs(op)
    )
    now, uow = common.now_iso(), TransactUnitOfWork()
    ow_deltas = (
        _reconcile_reopened_ow(uow, str(op.unit_meta["unitId"]), op.uc_pk, op.event_id, sales, req, now)
        if op.eff_status == "REOPENED"
        else {}
    )
    warnings = _apply_stock_and_reductions(
        uow, op.uc_pk, op.event_id, deltas, ow_deltas, other_open, product_names, req, now
    )
    _release_event_allocs(uow, op.uc_pk, ev_allocs, now)
    ver_num = _next_final_ver(op.uc_pk, op.event_id)
    fid = ledger.finalization_sk(op.event_id, ver_num)
    prev_id = str(prior["finalizationId"]) if prior else None
    snap = ss.build_finalization_snapshot(
        finalization_id=fid,
        show_and_sell_id=op.event_id,
        unit_campaign_id=op.uc_pk,
        version_number=ver_num,
        source_event_version=op.expected_version,
        split_preview=split,
        cash=cash,
        stock_deltas=deltas,
        active_sales=sales,
        work_entries=work,
        approved_by_account_id=caller_id,
        approved_at=now,
        previous_finalization_id=prev_id,
        product_names=product_names,
        warnings=warnings,
    )
    _update_credit_summaries(uow, op.uc_pk, op.event_id, fid, camps, split, mins, now)
    updated = _write_snapshot(uow, op, fid, snap, prior, rounding, caller_id, now)
    return json_response(
        common.commit_tx(
            uow,
            req,
            "finalizeShowAndSell",
            op.uc_pk,
            op.body,
            {
                "finalization": common.format_finalization(snap),
                "event": common.format_event(updated),
                "warnings": warnings,
            },
            idem_pair=op.idem_pair,
        )
    )


def _subtract_one_credit(uow: TransactUnitOfWork, uc_pk: str, eid: str, cid: str, now: str) -> None:
    sk = ledger.credit_summary_sk(cid)
    existing = ledger.get_ledger_item(uc_pk, sk)
    if existing is None:
        return
    by_event = common.as_dict(existing, "byShowAndSellId")
    by_event.pop(eid, None)
    total = sum(ledger.as_int(v.get("amountCents")) for v in by_event.values() if isinstance(v, Mapping))
    cond, vals = expected_version_condition(ledger.as_int(existing.get("version")))
    common.ledger_update(
        uow,
        uc_pk,
        sk,
        "SET approvedAmountCents = :t, byShowAndSellId = :be, version = version + :o, updatedAt = :n",
        cond=cond,
        vals={**vals, ":t": total, ":be": by_event, ":o": 1, ":n": now},
    )


def _campaign_ids_for_reopen(uc_pk: str, eid: str, finalization: Mapping[str, Any]) -> list[str]:
    camp_by_pid = {
        common.signup_profile_id(r): str(r["campaignId"])
        for r in ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#")
        if r.get("campaignId")
    }
    return sorted(
        {
            camp_by_pid[pid]
            for c in common.as_list(finalization, "credits")
            if (pid := str(c.get("profileId", ""))) in camp_by_pid
        }
    )


def _subtract_credits(uow: TransactUnitOfWork, uc_pk: str, eid: str, finalization: Mapping[str, Any], now: str) -> None:
    for cid in _campaign_ids_for_reopen(uc_pk, eid, finalization):
        _subtract_one_credit(uow, uc_pk, eid, cid, now)


def _load_approved_finalization(uc_pk: str, event: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    approved_id = str(event.get("approvedFinalizationId") or "")
    approved = ledger.get_ledger_item(uc_pk, approved_id) if approved_id else None
    if approved is None:
        raise AppError(
            ErrorCode.CONFLICT, "Approved finalization snapshot not found", details={"subcode": "FINALIZATION_MISSING"}
        )
    return approved_id, approved


def reopen_show_and_sell(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(
        req,
        "reopenShowAndSell",
        allowed=frozenset({"FINALIZED"}),
        disallow_msg="Only FINALIZED events can be reopened",
        disallow_subcode="EVENT_NOT_FINALIZED",
        idempotent=True,
    )
    if op.replay is not None:
        return json_response(op.replay)
    reason = inv_d.validate_reason(op.body.get("reason"), required=True)
    approved_id, approved = _load_approved_finalization(op.uc_pk, op.event)
    now, uow = common.now_iso(), TransactUnitOfWork()
    # REOPEN-02: mark snapshot SUSPENDED and subtract credits while moving ZERO stock.
    common.ledger_update(
        uow,
        op.uc_pk,
        approved_id,
        "SET #st = :sus, suspendedByAccountId = :a, suspendedAt = :n, suspensionReason = :r",
        cond="#st = :app",
        names={"#st": "status"},
        vals={":sus": "SUSPENDED", ":app": "APPROVED", ":a": caller_id, ":n": now, ":r": reason},
    )
    _subtract_credits(uow, op.uc_pk, op.event_id, approved, now)
    cond, vals = expected_version_condition(op.expected_version)
    next_ver = op.expected_version + 1
    common.ledger_update(
        uow,
        op.uc_pk,
        op.event_id,
        "SET #st = :re, version = :nv, updatedAt = :n, updatedByAccountId = :a REMOVE approvedFinalizationId",
        cond=cond,
        names={"#st": "status"},
        vals={**vals, ":re": "REOPENED", ":nv": next_ver, ":n": now, ":a": caller_id},
    )
    updated = {k: v for k, v in op.event.items() if k != "approvedFinalizationId"} | {
        "status": "REOPENED",
        "version": next_ver,
        "updatedAt": now,
    }
    suspended = {
        **approved,
        "status": "SUSPENDED",
        "suspendedByAccountId": caller_id,
        "suspendedAt": now,
        "suspensionReason": reason,
    }
    return json_response(
        common.commit_tx(
            uow,
            req,
            "reopenShowAndSell",
            op.uc_pk,
            op.body,
            {"event": common.format_event(updated), "suspendedFinalization": common.format_finalization(suspended)},
            idem_pair=op.idem_pair,
        )
    )
