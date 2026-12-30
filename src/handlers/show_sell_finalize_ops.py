from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import show_sell_common as common
from . import show_sell_sales_ops as sales_ops

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.domain import show_and_sell as ss
    from src.storage import unit_ledger as ledger
    from src.storage.uow import TransactUnitOfWork, expected_version_condition
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, json_response
    from src.utils.logging import get_logger
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from domain import show_and_sell as ss
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
        from utils.logging import get_logger
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import show_and_sell as ss
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response
        from ..utils.logging import get_logger

logger = get_logger(__name__)
MAX_ROUNDING_DRAFT_ENTRIES = 200
MAX_CENTS_MAGNITUDE = 10**12


def _require_non_neg_int(val: Any, message: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise AppError(ErrorCode.INVALID_INPUT, message)
    return val


def _require_bounded_non_neg_cents(val: Any, label: str) -> int:
    amt = _require_non_neg_int(val, f"{label} values must be non-negative integers")
    if amt > MAX_CENTS_MAGNITUDE:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} exceeds maximum allowed magnitude")
    return amt


def _validate_optional_cents_bound(raw: Any, label: str) -> None:
    if isinstance(raw, int) and not isinstance(raw, bool) and abs(raw) > MAX_CENTS_MAGNITUDE:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} exceeds maximum allowed magnitude")


def _parse_rounding_map(raw: Any, label: str) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an object")
    if len(raw) > MAX_ROUNDING_DRAFT_ENTRIES:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must contain at most {MAX_ROUNDING_DRAFT_ENTRIES} entries")
    out: dict[str, int] = {}
    for k, v in raw.items():
        pid = common.normalize_profile_id(k)
        if pid in out:
            raise AppError(ErrorCode.INVALID_INPUT, f"Duplicate profileId in {label}: {pid}")
        out[pid] = _require_bounded_non_neg_cents(v, label)
    return out


def save_rounding_draft(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(
        req,
        "saveRoundingDraft",
        allowed=ss.SALE_ALLOWED_STATUSES,
        disallow_msg="Rounding draft cannot be updated in the current event status",
        disallow_subcode="EVENT_STATUS_DISALLOWS_ROUNDING",
        idempotent=True,
    )
    if op.replay is not None:
        return json_response(op.replay)
    raw_map = (
        op.body["roundingAssignments"] if "roundingAssignments" in op.body else op.body.get("roundingDraftByProfileId")
    )
    parsed_map = {} if raw_map is None else _parse_rounding_map(raw_map, "roundingAssignments")
    _, mins, _ = _collect_work(ledger.query_ledger_prefix(op.uc_pk, f"SIGNUP#{op.event_id}#"))
    pool_cents = ss.compute_whole_event_pool_cents(_active_event_sales(op.uc_pk, op.event_id))
    base_split = ss.compute_event_split_preview(pool_cents, str(op.event.get("splitMethod", "EQUAL")), mins)
    rounding_map = ss.validate_rounding_draft_strict(
        parsed_map,
        eligible_scouts={pid for pid, m in mins.items() if m > 0},
        unassigned_cents=base_split.unassigned_cents,
    )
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
    result_payload = {"eventVersion": next_ver, "version": next_ver, "roundingDraftByProfileId": rounding_map}
    common.commit_tx(
        uow,
        req,
        "saveRoundingDraft",
        op.uc_pk,
        op.body,
        result_payload,
        resource_scope=op.event_id,
        idem_pair=op.idem_pair,
    )
    return json_response(result_payload)


def _validate_return_product_id(raw_pid: Any, allowed_product_ids: Collection[str]) -> str:
    if not isinstance(raw_pid, str) or not raw_pid.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Each return line must include a valid productId")
    pid = raw_pid.strip()
    ledger.balance_sk(pid)
    if pid not in allowed_product_ids:
        raise AppError(ErrorCode.INVALID_INPUT, f"Product {pid} is not associated with this event")
    return pid


def _parse_return_entry(entry: Any, allowed_product_ids: Collection[str], seen: set[str]) -> tuple[str, int]:
    if not isinstance(entry, Mapping):
        raise AppError(ErrorCode.INVALID_INPUT, "Each return line must be an object")
    pid = _validate_return_product_id(entry.get("productId"), allowed_product_ids)
    if pid in seen:
        raise AppError(ErrorCode.INVALID_INPUT, f"Duplicate return line for productId: {pid}")
    seen.add(pid)
    return pid, _require_non_neg_int(entry.get("actualReturnQty", 0), "actualReturnQty must be a non-negative integer")


def _parse_returns_mapping(raw: Mapping[Any, Any], allowed_product_ids: Collection[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for k, v in raw.items():
        pid = _validate_return_product_id(k, allowed_product_ids)
        if pid in out:
            raise AppError(ErrorCode.INVALID_INPUT, f"Duplicate return line for productId: {pid}")
        out[pid] = _require_non_neg_int(v, "returnsByProductId values must be non-negative integers")
    return out


def _parse_returns_map(raw: Any, *, allowed_product_ids: Collection[str]) -> dict[str, int]:
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        return _parse_returns_mapping(raw, allowed_product_ids)
    if not isinstance(raw, list):
        raise AppError(ErrorCode.INVALID_INPUT, "returnsByProductId must be an object or list")
    seen: set[str] = set()
    return dict(_parse_return_entry(e, allowed_product_ids, seen) for e in raw)


def _parse_return_lines_list(raw: Any, allowed_product_ids: Collection[str]) -> tuple[dict[str, int], dict[str, Any]]:
    if not isinstance(raw, list):
        raise AppError(ErrorCode.INVALID_INPUT, "returnLines must be a list")
    actual_map: dict[str, int] = {}
    reasons: dict[str, Any] = {}
    for entry in raw:
        if not isinstance(entry, Mapping):
            raise AppError(ErrorCode.INVALID_INPUT, "Each return line must be an object")
        pid = _validate_return_product_id(entry.get("productId"), allowed_product_ids)
        if pid in actual_map:
            raise AppError(ErrorCode.INVALID_INPUT, f"Duplicate return line for productId: {pid}")
        actual_map[pid] = _require_non_neg_int(
            entry.get("actualReturnQty", 0), "actualReturnQty must be a non-negative integer"
        )
        reasons[pid] = entry.get("varianceReason")
    return actual_map, reasons


def _prepare_return_lines(
    body: Mapping[str, Any],
    *,
    allowed_product_ids: Collection[str],
    alloc_map: Mapping[str, int],
    sold_map: Mapping[str, int],
    prior_return_lines: Any,
    product_names: Mapping[str, str],
) -> tuple[list[dict[str, Any]], tuple[ss.FinalizationStockDelta, ...]]:
    if body.get("returnLines") is not None:
        actual_map, raw_reasons = _parse_return_lines_list(body["returnLines"], allowed_product_ids)
    else:
        actual_map = _parse_returns_map(body.get("returnsByProductId"), allowed_product_ids=allowed_product_ids)
        raw_reasons = {}
    deltas = ss.compute_finalization_stock_deltas(alloc_map, sold_map, actual_map, prior_return_lines)
    candidates = [
        {**d.to_return_line(product_names.get(d.product_id, "")), "varianceReason": raw_reasons.get(d.product_id)}
        for d in deltas
    ]
    return ss.validate_return_line_variance_reasons(candidates), deltas


def _write_return_variance_movements(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    return_lines: Sequence[Mapping[str, Any]],
    req: HttpRequest,
    now: str,
) -> None:
    for ln in return_lines:
        variance = ledger.as_int(ln.get("varianceQty"))
        if variance != 0:
            common.put_ss_movement(
                uow,
                uc_pk,
                "EVENT_RETURN_VARIANCE",
                str(ln["productId"]),
                variance,
                req,
                str(ln["varianceReason"]),
                now,
                event_id=eid,
            )


def _prune_rounding_draft(saved: Mapping[str, Any], eligible_ids: set[str]) -> dict[str, int] | None:
    pruned = {str(k): amt for k, v in saved.items() if (amt := ledger.as_int(v)) > 0 and str(k) in eligible_ids}
    return pruned or None


def _resolve_rounding(
    body: Mapping[str, Any], event: Mapping[str, Any], eligible_ids: set[str], unassigned_cents: int
) -> dict[str, int] | None:
    if body.get("roundingAssignments") is not None:
        return _parse_rounding_map(body["roundingAssignments"], "roundingAssignments")
    if unassigned_cents <= 0:
        return None
    pruned = _prune_rounding_draft(common.as_dict(event, "roundingDraftByProfileId"), eligible_ids)
    if pruned is None or sum(pruned.values()) != unassigned_cents:
        return None
    return pruned


def _desired_ow_lines(
    sales: Sequence[Mapping[str, Any]],
) -> dict[tuple[str, str], tuple[Mapping[str, Any], Mapping[str, Any]]]:
    return {
        (str(s["saleId"]), str(ln["lineItemId"])): (s, ln)
        for s in sales
        for ln in common.as_list(s, "lineItems")
        if ledger.as_int(ln.get("weOweQty")) > 0
    }


def _opt_str(mapping: Mapping[str, Any], key: str) -> str | None:
    return str(mapping[key]) if mapping.get(key) is not None else None


def _is_voided_closed_ow(ow: Mapping[str, Any]) -> bool:
    return ow.get("status") == "CLOSED" and ledger.as_int(ow.get("fulfilledQty")) == 0


def _nonempty_str(val: Any) -> str | None:
    return str(val) if val else None


def _ow_buyer_unchanged(
    ow: Mapping[str, Any], buyer_name: str, buyer_phone: str | None, buyer_email: str | None
) -> bool:
    old_name = str(ow.get("buyerName", ""))
    return (old_name, _nonempty_str(ow.get("buyerPhone")), _nonempty_str(ow.get("buyerEmail"))) == (
        buyer_name or old_name,
        _nonempty_str(buyer_phone),
        _nonempty_str(buyer_email),
    )


def _is_noop_ow_reconcile(
    ow: Mapping[str, Any], new_qty: int, buyer_name: str, buyer_phone: str | None, buyer_email: str | None
) -> bool:
    is_closed = ledger.as_int(ow.get("remainingQty")) == 0 and ledger.as_int(ow.get("reservedQty")) == 0
    expected_status = "CLOSED" if is_closed else "OPEN"
    return (
        ledger.as_int(ow.get("originalQty")) == new_qty
        and str(ow.get("status", "OPEN")) == expected_status
        and _ow_buyer_unchanged(ow, buyer_name, buyer_phone, buyer_email)
    )


def _reconcile_missing_ow(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    key: tuple[str, str],
    ow: Mapping[str, Any],
    active_sale_ids: Collection[str],
    active_sales_by_id: Mapping[str, Mapping[str, Any]],
    req: HttpRequest,
    now: str,
) -> int:
    sale_id = key[0]
    if sale_id not in active_sale_ids:
        if _is_voided_closed_ow(ow):
            return 0
        return sales_ops.reconcile_we_owe_line(
            uow,
            uc_pk,
            eid,
            sale_id,
            ow,
            0,
            buyer_name="",
            req=req,
            reason=f"Re-finalize {eid}",
            now=now,
            preserve_original=True,
        )
    sale = active_sales_by_id[sale_id]
    buyer_name = str(sale.get("buyerName") or "")
    buyer_phone = _opt_str(sale, "buyerPhone")
    buyer_email = _opt_str(sale, "buyerEmail")
    if _is_noop_ow_reconcile(ow, 0, buyer_name, buyer_phone, buyer_email):
        return 0
    return sales_ops.reconcile_we_owe_line(
        uow,
        uc_pk,
        eid,
        sale_id,
        ow,
        0,
        buyer_name=buyer_name,
        buyer_phone=buyer_phone,
        buyer_email=buyer_email,
        sync_buyer_contact=True,
        req=req,
        reason=f"Re-finalize {eid}",
        now=now,
        preserve_original=False,
    )


def _reconcile_one_ow_entry(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    key: tuple[str, str],
    ow: Mapping[str, Any],
    desired: Mapping[tuple[str, str], tuple[Mapping[str, Any], Mapping[str, Any]]],
    active_sale_ids: Collection[str],
    active_sales_by_id: Mapping[str, Mapping[str, Any]],
    req: HttpRequest,
    now: str,
) -> int:
    match = desired.get(key)
    if match is None:
        return _reconcile_missing_ow(uow, uc_pk, eid, key, ow, active_sale_ids, active_sales_by_id, req, now)
    sale, ln = match
    new_qty = ledger.as_int(ln.get("weOweQty"))
    buyer_name = str(sale.get("buyerName") or "")
    buyer_phone = _opt_str(sale, "buyerPhone")
    buyer_email = _opt_str(sale, "buyerEmail")
    if _is_noop_ow_reconcile(ow, new_qty, buyer_name, buyer_phone, buyer_email):
        return 0
    return sales_ops.reconcile_we_owe_line(
        uow,
        uc_pk,
        eid,
        key[0],
        ow,
        new_qty,
        buyer_name=buyer_name,
        buyer_phone=buyer_phone,
        buyer_email=buyer_email,
        sync_buyer_contact=True,
        req=req,
        reason=f"Re-finalize {eid}",
        now=now,
    )


def _reconcile_existing_ow(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    existing: Mapping[tuple[str, str], Mapping[str, Any]],
    desired: Mapping[tuple[str, str], tuple[Mapping[str, Any], Mapping[str, Any]]],
    active_sale_ids: Collection[str],
    active_sales_by_id: Mapping[str, Mapping[str, Any]],
    req: HttpRequest,
    now: str,
) -> dict[str, int]:
    sold_deltas: dict[str, int] = {}
    for key, ow in existing.items():
        rel = _reconcile_one_ow_entry(uow, uc_pk, eid, key, ow, desired, active_sale_ids, active_sales_by_id, req, now)
        if rel > 0:
            pid = str(ow["productId"])
            sold_deltas[pid] = sold_deltas.get(pid, 0) - rel
    return sold_deltas


def _existing_ow_for_event(uc_pk: str, eid: str) -> dict[tuple[str, str], Mapping[str, Any]]:
    return {
        (str(ow["saleId"]), str(ow["lineItemId"])): ow
        for ow in ledger.query_ledger_prefix(uc_pk, "WE_OWE#")
        if ow.get("showAndSellId") == eid
    }


def _add_missing_desired_ow(
    uow: TransactUnitOfWork,
    uid: str,
    uc_pk: str,
    eid: str,
    desired: Mapping[tuple[str, str], tuple[Mapping[str, Any], Mapping[str, Any]]],
    existing: Mapping[tuple[str, str], Mapping[str, Any]],
    now: str,
) -> None:
    for key, (sale, ln) in desired.items():
        if key not in existing:
            sales_ops.put_we_owe_with_pointer(
                uow, uid, uc_pk, sales_ops.build_we_owe_item(uc_pk, uid, eid, key[0], ln, sale, now)
            )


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
    existing = _existing_ow_for_event(uc_pk, eid)
    active_sales_by_id = {str(s["saleId"]): s for s in sales}
    active_sale_ids = set(active_sales_by_id)
    sold_deltas = _reconcile_existing_ow(
        uow, uc_pk, eid, existing, desired, active_sale_ids, active_sales_by_id, req, now
    )
    _add_missing_desired_ow(uow, uid, uc_pk, eid, desired, existing, now)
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
        "SET releasedQty = if_not_exists(releasedQty, :zero) + :red, remainingQty = :rem, #st = :nst, version = version + :o, updatedAt = :n",
        cond=f"{cond} AND #st = :op AND allocatedQty >= :red AND remainingQty = :exp_rem",
        names={"#st": "status"},
        vals={
            **vals,
            ":rem": step.new_remaining_qty,
            ":exp_rem": step.previous_remaining_qty,
            ":red": step.reduction_qty,
            ":zero": 0,
            ":nst": "RELEASED" if step.new_remaining_qty == 0 else "OPEN",
            ":o": 1,
            ":n": now,
            ":op": "OPEN",
        },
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


def _bucket_bal_or_guard(
    row: dict[str, Any], balances: dict[str, dict[str, Any]], guards: dict[str, dict[str, Any]]
) -> None:
    sk, pid = str(row.get("sk", "")), str(row.get("productId", ""))
    target = balances if sk.startswith("BAL#") else guards
    target[pid] = row


def _prefetch_bal_and_guards(
    uc_pk: str, product_ids: Sequence[str]
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    sks = [sk for pid in product_ids for sk in (ledger.balance_sk(pid), f"ALLOC_GUARD#{pid}")]
    balances: dict[str, dict[str, Any]] = {}
    guards: dict[str, dict[str, Any]] = {}
    for row in ledger.batch_get_ledger_items(uc_pk, sks):
        _bucket_bal_or_guard(row, balances, guards)
    return balances, guards


def _guard_auto_reduce_balance(
    uow: TransactUnitOfWork,
    uc_pk: str,
    pid: str,
    bal_item: Mapping[str, Any] | None,
    guard_item: Mapping[str, Any] | None,
    bal: inv_d.ProductBalance,
    *,
    balance_mutated: bool,
    now: str,
) -> None:
    ledger.append_guard_bump(uow, uc_pk, f"ALLOC_GUARD#{pid}", guard_item, now, create_attrs={"productId": pid})
    if not balance_mutated and bal_item is not None:
        bal_cond, bal_vals = expected_version_condition(bal.version)
        uow.condition_check(
            tables.unit_campaign_ledger.table_name,
            {"pk": uc_pk, "sk": ledger.balance_sk(pid)},
            bal_cond,
            expression_attribute_values=bal_vals,
        )


def _apply_one_finalize_product(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    pid: str,
    pd: int,
    sd: int,
    bal_item: Mapping[str, Any] | None,
    guard_item: Mapping[str, Any] | None,
    other_open: Sequence[Mapping[str, Any]],
    product_names: Mapping[str, str],
    req: HttpRequest,
    now: str,
) -> list[dict[str, Any]]:
    bal = ledger.balance_from_item(pid, bal_item)
    balance_mutated = pd != 0 or sd != 0
    if balance_mutated:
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
    steps = _auto_reduce_product(uow, uc_pk, eid, pid, product_names.get(pid, pid), sellable, other_open, req, now)
    if steps:
        _guard_auto_reduce_balance(uow, uc_pk, pid, bal_item, guard_item, bal, balance_mutated=balance_mutated, now=now)
    return steps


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
    all_product_ids = sorted(set(by_pid) | set(ow_deltas) | {str(r["productId"]) for r in other_open})
    balances, guards = _prefetch_bal_and_guards(uc_pk, all_product_ids)
    warnings: list[dict[str, Any]] = []
    for pid in all_product_ids:
        pd = by_pid[pid].balance_delta if pid in by_pid else 0
        warnings.extend(
            _apply_one_finalize_product(
                uow,
                uc_pk,
                eid,
                pid,
                pd,
                ow_deltas.get(pid, 0),
                balances.get(pid),
                guards.get(pid),
                other_open,
                product_names,
                req,
                now,
            )
        )
    return warnings


def _prefetch_credit_summaries(uc_pk: str, campaign_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    sks = [ledger.credit_summary_sk(cid) for cid in dict.fromkeys(campaign_ids)]
    return {str(row["campaignId"]): row for row in ledger.batch_get_ledger_items(uc_pk, sks) if row.get("campaignId")}


def _sum_credit_cents(by_event: Mapping[str, Any]) -> int:
    return sum(ledger.as_int(v.get("amountCents")) for v in by_event.values() if isinstance(v, Mapping))


def _next_credit_version(existing: Mapping[str, Any] | None) -> int:
    return (ledger.as_int(existing.get("version")) + 1) if existing is not None else 1


def _put_credit_summary(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    fid: str,
    pid: str,
    cid: str,
    amt: int,
    mins: int,
    existing: Mapping[str, Any] | None,
    now: str,
) -> None:
    prior_events = common.as_dict(existing or {}, "byShowAndSellId")
    if amt == 0 and mins == 0 and eid not in prior_events:
        return
    by_event = {**prior_events, eid: {"finalizationId": fid, "amountCents": amt, "actualMinutes": mins}}
    common.put_versioned_item(
        uow,
        {
            "pk": uc_pk,
            "sk": ledger.credit_summary_sk(cid),
            "unitCampaignId": uc_pk,
            "campaignId": cid,
            "profileId": pid,
            "approvedAmountCents": _sum_credit_cents(by_event),
            "byShowAndSellId": by_event,
            "version": _next_credit_version(existing),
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
    campaign_ids = [camp_by_pid[pid] for pid in sorted(split.final_shares_by_profile) if camp_by_pid.get(pid)]
    existing_map = _prefetch_credit_summaries(uc_pk, campaign_ids)
    for pid, amt in sorted(split.final_shares_by_profile.items()):
        if cid := camp_by_pid.get(pid, ""):
            _put_credit_summary(
                uow, uc_pk, eid, fid, pid, cid, amt, mins_by_pid.get(pid, 0), existing_map.get(cid), now
            )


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


def _allowed_finalize_product_ids(
    op: common.EventOp, ev_allocs: Sequence[Mapping[str, Any]], prior: Mapping[str, Any] | None
) -> set[str]:
    allowed = {str(pid) for pid in common.as_list(op.event, "productIds")}
    prior_list = [prior] if prior is not None else []
    allowed.update(common.event_historical_product_ids(op.uc_pk, op.event_id, allocs=ev_allocs, finals=prior_list))
    return allowed


@dataclass(frozen=True)
class _FinalizeInputs:
    product_names: dict[str, str]
    ev_allocs: list[dict[str, Any]]
    other_open: list[dict[str, Any]]
    sales: list[dict[str, Any]]
    work: list[dict[str, Any]]
    mins: dict[str, int]
    camps: dict[str, str]
    cash: ss.CashReconciliation
    rounding: dict[str, int] | None
    split: ss.EventSplitPreview
    prior: dict[str, Any] | None
    deltas: tuple[ss.FinalizationStockDelta, ...]
    return_lines: list[dict[str, Any]]
    scout_names: dict[str, str]


def _later_open_alloc_rows(other_open: Sequence[dict[str, Any]], finalized_start_at: str) -> list[dict[str, Any]]:
    windows = [
        inv_d.AllocationWindow(
            show_and_sell_id=str(r["showAndSellId"]),
            product_id=str(r["productId"]),
            start_at_iso=str(r["startAt"]),
            end_at_iso=str(r["endAt"]),
            remaining_qty=ledger.as_int(r.get("remainingQty")),
        )
        for r in other_open
    ]
    keep = {
        (w.show_and_sell_id, w.product_id)
        for w in inv_d.filter_later_open_allocations(windows, finalized_start_at=finalized_start_at)
    }
    return [r for r in other_open if (str(r["showAndSellId"]), str(r["productId"])) in keep]


def _scout_display_names(uc_pk: str) -> dict[str, str]:
    return {str(m["profileId"]): str(m.get("sellerName") or m["profileId"]) for m in common.load_uc_members(uc_pk)}


def _compute_finalize_inputs(op: common.EventOp) -> _FinalizeInputs:
    product_names = _product_name_map(str(op.unit_campaign["catalogId"]))
    ev_allocs, other_open_raw = _partition_allocs(op.uc_pk, op.event_id)
    other_open = _later_open_alloc_rows(other_open_raw, str(op.event["startAt"]))
    sales = _active_event_sales(op.uc_pk, op.event_id)
    prior = _prior_suspended(op)
    work, mins, camps = _collect_work(ledger.query_ledger_prefix(op.uc_pk, f"SIGNUP#{op.event_id}#"))
    raw_adj = op.body.get("manualCashAdjustmentCents", op.body.get("manualAdjustmentCents", 0))
    raw_actual = op.body.get("actualCashCents")
    _validate_optional_cents_bound(raw_adj, "manualCashAdjustmentCents")
    _validate_optional_cents_bound(raw_actual, "actualCashCents")
    cash = ss.compute_cash_reconciliation(
        sales,
        raw_adj,
        op.body.get("manualCashAdjustmentReason", op.body.get("adjustmentReason")),
        raw_actual,
        op.body.get("cashDiscrepancyReason", op.body.get("discrepancyExplanation")),
    )
    allowed_product_ids = _allowed_finalize_product_ids(op, ev_allocs, prior)
    alloc_map = {str(r["productId"]): ledger.as_int(r.get("allocatedQty")) for r in ev_allocs}
    prior_returns = prior.get("returnLines") if prior is not None else None
    return_lines, deltas = _prepare_return_lines(
        op.body,
        allowed_product_ids=allowed_product_ids,
        alloc_map=alloc_map,
        sold_map=common.sold_immediate_by_product(sales),
        prior_return_lines=prior_returns,
        product_names=product_names,
    )
    pool_cents = ss.compute_whole_event_pool_cents(sales)
    split_method = str(op.event.get("splitMethod", "EQUAL"))
    base_split = ss.compute_event_split_preview(pool_cents, split_method, mins)
    rounding = _resolve_rounding(
        op.body, op.event, {pid for pid, m in mins.items() if m > 0}, base_split.unassigned_cents
    )
    split = ss.compute_event_split_preview(pool_cents, split_method, mins, rounding, require_resolved=True)
    return _FinalizeInputs(
        product_names=product_names,
        ev_allocs=ev_allocs,
        other_open=other_open,
        sales=sales,
        work=work,
        mins=mins,
        camps=camps,
        cash=cash,
        rounding=rounding,
        split=split,
        prior=prior,
        deltas=deltas,
        return_lines=return_lines,
        scout_names=_scout_display_names(op.uc_pk),
    )


def _enrich_finalization_snapshot(snap: dict[str, Any], data: _FinalizeInputs, approved_by: str) -> dict[str, Any]:
    rounding = data.rounding or {}
    credits = [
        {
            **c,
            "displayName": data.scout_names.get(str(c["profileId"]), str(c["profileId"])),
            "roundingCents": ledger.as_int(rounding.get(str(c["profileId"]), 0)),
        }
        for c in snap["credits"]
    ]
    return {**snap, "approvedBy": approved_by, "returnLines": data.return_lines, "credits": credits}


def _load_replay_finalization(uc_pk: str, fin_id: str) -> dict[str, Any]:
    fin_item = ledger.get_ledger_item(uc_pk, fin_id) if fin_id else None
    return common.format_finalization(fin_item) if fin_item is not None else {}


def _hydrate_finalize_replay_payload(op: common.EventOp, replay: Mapping[str, Any]) -> dict[str, Any]:
    ev_item = ledger.get_ledger_item(op.uc_pk, op.event_id) or op.event
    return {
        "finalization": _load_replay_finalization(op.uc_pk, str(replay.get("finalizationId") or "")),
        "event": common.format_event(ev_item),
        "warnings": list(replay.get("warnings") or []),
    }


def _hydrate_finalize_replay(op: common.EventOp) -> dict[str, Any]:
    return _hydrate_finalize_replay_payload(op, op.replay if op.replay is not None else {})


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
        allowed=frozenset({"ENDED", "REOPENED"}),
        disallow_msg="Finalization opens once the Show & Sell ends.",
        disallow_subcode="EVENT_STATUS_DISALLOWS_FINALIZE",
        idempotent=True,
    )
    if op.replay is not None:
        return json_response(_hydrate_finalize_replay(op))
    data = _compute_finalize_inputs(op)
    now, uow = common.now_iso(), TransactUnitOfWork()
    ow_deltas = (
        _reconcile_reopened_ow(uow, str(op.unit_meta["unitId"]), op.uc_pk, op.event_id, data.sales, req, now)
        if op.eff_status == "REOPENED"
        else {}
    )
    warnings = _apply_stock_and_reductions(
        uow,
        op.uc_pk,
        op.event_id,
        data.deltas,
        ow_deltas,
        data.other_open,
        data.product_names,
        req,
        now,
    )
    _release_event_allocs(uow, op.uc_pk, data.ev_allocs, now)
    _write_return_variance_movements(uow, op.uc_pk, op.event_id, data.return_lines, req, now)
    ver_num = _next_final_ver(op.uc_pk, op.event_id)
    fid = ledger.finalization_sk(op.event_id, ver_num)
    prev_id = str(data.prior["finalizationId"]) if data.prior is not None else None
    base_snap = ss.build_finalization_snapshot(
        finalization_id=fid,
        show_and_sell_id=op.event_id,
        unit_campaign_id=op.uc_pk,
        version_number=ver_num,
        source_event_version=op.expected_version,
        split_preview=data.split,
        cash=data.cash,
        stock_deltas=data.deltas,
        active_sales=data.sales,
        work_entries=data.work,
        approved_by_account_id=caller_id,
        approved_at=now,
        previous_finalization_id=prev_id,
        product_names=data.product_names,
        warnings=warnings,
        campaign_ids_by_profile=data.camps,
    )
    snap = _enrich_finalization_snapshot(base_snap, data, common.actor_label(req))
    _update_credit_summaries(uow, op.uc_pk, op.event_id, fid, data.camps, data.split, data.mins, now)
    updated = _write_snapshot(uow, op, fid, snap, data.prior, data.rounding, caller_id, now)
    compact_replay = {
        "finalizationId": fid,
        "versionNumber": ver_num,
        "eventVersion": updated["version"],
        "warnings": warnings,
    }
    committed, replayed = common.commit_tx_with_status(
        uow,
        req,
        "finalizeShowAndSell",
        op.uc_pk,
        op.body,
        compact_replay,
        resource_scope=op.event_id,
        idem_pair=op.idem_pair,
    )
    if replayed:
        return json_response(_hydrate_finalize_replay_payload(op, committed))
    logger.info(
        "SS_EVENT_FINALIZED",
        actor_sub=req.caller_sub,
        unitCampaignId=op.uc_pk,
        showAndSellId=op.event_id,
        finalizationId=fid,
        versionNumber=ver_num,
    )
    return json_response(
        {
            "finalization": common.format_finalization(snap),
            "event": common.format_event(updated),
            "warnings": warnings,
        }
    )


def _subtract_one_credit(
    uow: TransactUnitOfWork, uc_pk: str, eid: str, cid: str, existing: Mapping[str, Any] | None, now: str
) -> None:
    if existing is None:
        return
    sk = ledger.credit_summary_sk(cid)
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


def _extract_credit_campaign_ids(finalization: Mapping[str, Any], camp_by_pid: Mapping[str, str]) -> list[str]:
    return sorted(
        {
            cid
            for c in common.as_list(finalization, "credits")
            if (cid := str(c.get("campaignId") or camp_by_pid.get(str(c.get("profileId", "")), "")))
        }
    )


def _campaign_ids_for_reopen(uc_pk: str, eid: str, finalization: Mapping[str, Any]) -> list[str]:
    camp_by_pid = {
        common.signup_profile_id(r): str(r["campaignId"])
        for r in ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#")
        if r.get("campaignId")
    }
    return _extract_credit_campaign_ids(finalization, camp_by_pid)


def _subtract_credits(uow: TransactUnitOfWork, uc_pk: str, eid: str, finalization: Mapping[str, Any], now: str) -> None:
    campaign_ids = _campaign_ids_for_reopen(uc_pk, eid, finalization)
    existing_map = _prefetch_credit_summaries(uc_pk, campaign_ids)
    for cid in campaign_ids:
        _subtract_one_credit(uow, uc_pk, eid, cid, existing_map.get(cid), now)


def _load_approved_finalization(uc_pk: str, event: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    approved_id = str(event.get("approvedFinalizationId") or "")
    approved = ledger.get_ledger_item(uc_pk, approved_id) if approved_id else None
    if approved is None:
        raise AppError(
            ErrorCode.CONFLICT, "Approved finalization snapshot not found", details={"subcode": "FINALIZATION_MISSING"}
        )
    return approved_id, approved


def _hydrate_reopen_replay(op: common.EventOp, replay: Mapping[str, Any]) -> dict[str, Any]:
    ev_item = ledger.get_ledger_item(op.uc_pk, op.event_id) or op.event
    fin_id = str(replay.get("suspendedFinalizationId") or "")
    return {
        "event": common.format_event(ev_item),
        "suspendedFinalization": _load_replay_finalization(op.uc_pk, fin_id),
    }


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
        return json_response(_hydrate_reopen_replay(op, op.replay))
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
    restored_rd = {
        str(c["profileId"]): ledger.as_int(c.get("roundingCents"))
        for c in common.as_list(approved, "credits")
        if ledger.as_int(c.get("roundingCents")) > 0
    }
    cond, vals = expected_version_condition(op.expected_version)
    next_ver = op.expected_version + 1
    common.ledger_update(
        uow,
        op.uc_pk,
        op.event_id,
        "SET #st = :re, version = :nv, updatedAt = :n, updatedByAccountId = :a, roundingDraftByProfileId = :rd REMOVE approvedFinalizationId",
        cond=cond,
        names={"#st": "status"},
        vals={**vals, ":re": "REOPENED", ":nv": next_ver, ":n": now, ":a": caller_id, ":rd": restored_rd},
    )
    updated = {k: v for k, v in op.event.items() if k != "approvedFinalizationId"} | {
        "status": "REOPENED",
        "version": next_ver,
        "roundingDraftByProfileId": restored_rd,
        "updatedAt": now,
    }
    suspended = {
        **approved,
        "status": "SUSPENDED",
        "suspendedByAccountId": caller_id,
        "suspendedAt": now,
        "suspensionReason": reason,
    }
    compact_replay = {"suspendedFinalizationId": approved_id, "eventVersion": next_ver}
    committed, replayed = common.commit_tx_with_status(
        uow,
        req,
        "reopenShowAndSell",
        op.uc_pk,
        op.body,
        compact_replay,
        resource_scope=op.event_id,
        idem_pair=op.idem_pair,
    )
    if replayed:
        return json_response(_hydrate_reopen_replay(op, committed))
    logger.info(
        "SS_EVENT_REOPENED",
        actor_sub=req.caller_sub,
        unitCampaignId=op.uc_pk,
        showAndSellId=op.event_id,
        suspendedFinalizationId=approved_id,
    )
    return json_response(
        {"event": common.format_event(updated), "suspendedFinalization": common.format_finalization(suspended)}
    )
