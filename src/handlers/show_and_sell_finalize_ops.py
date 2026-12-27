"""Show & Sell finalize: the APPROVED write's cash/return/inventory/credit side effects; reopen suspends it."""

import uuid
from typing import Any, Dict, List, Optional, Tuple

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import money
    from domain import show_and_sell_sales as sales_rules
    from domain.units import validate_idempotency_key
    from handlers import inventory_ledger_ops as ledger
    from handlers import show_and_sell_dataset_ops as dataset
    from handlers import show_and_sell_store as store
    from handlers import show_and_sell_we_owe_ops as we_owe
    from handlers import unit_payment_ops as payment
    from storage.uow import TransactUnitOfWork
    from utils import errors
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import money
    from ..domain import show_and_sell_sales as sales_rules
    from ..domain.units import validate_idempotency_key
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import show_and_sell_dataset_ops as dataset
    from ..handlers import show_and_sell_store as store
    from ..handlers import show_and_sell_we_owe_ops as we_owe
    from ..handlers import unit_payment_ops as payment
    from ..storage.uow import TransactUnitOfWork
    from ..utils import errors

# cspell:ignore finalizable reopenable

AppError, ErrorCode = errors.AppError, errors.ErrorCode
Row = Dict[str, Any]
Rows = List[Dict[str, Any]]
OptRow = Optional[Row]
Puts = List[Tuple[Row, int]]
Sums = Tuple[Dict[str, int], Dict[str, int], Dict[str, int], Dict[str, int]]
_EVENT_RELEASE, _EVENT_RETURN_VARIANCE = "EVENT_RELEASE", "EVENT_RETURN_VARIANCE"
_EVENT_AUTO_REDUCE = "EVENT_AUTO_REDUCE"
_STATUS_FINALIZED, _STATUS_REOPENED, _STATUS_OPEN = "FINALIZED", "REOPENED", "OPEN"


def _queue_versioned_put(unit: TransactUnitOfWork, row: Row, expected_version: int) -> None:
    """Put a rewritten ledger row, refused when its version moved since the read."""
    cond = store._version_clause(expected_version)
    vals: Dict[str, Any] = {":expectedVersion": expected_version}
    unit.put(store._ledger().table_name, row, condition=cond, expr_names={"#v": "version"}, expr_values=vals)


def _variance_post_phys(phys: int, sip: int, variance: int) -> int:
    """The post-variance physical stock, refused when it would drop below zero or sold-in-possession stock."""
    post = phys + variance
    if post < 0 or post < sip:
        message = "Return variance would reduce kernel physical stock below zero or sold-in-possession stock"
        raise AppError(ErrorCode.CONFLICT, message)
    return post


def _own_release(own_alloc: OptRow, now: str) -> OptRow:
    """The RELEASED rewrite plan of this event's own OPEN allocation, or None."""
    if own_alloc is None or own_alloc.get("status") != _STATUS_OPEN:
        return None
    alloc_v = store._int_of(own_alloc.get("version"))
    remaining = store._int_of(own_alloc.get("remainingQty"))
    row: Row = {**own_alloc, "status": "RELEASED", "remainingQty": 0, "updatedAt": now, "version": alloc_v + 1}
    row["releasedQty"] = store._int_of(own_alloc.get("releasedQty")) + remaining
    return {"put": row, "expected_version": alloc_v, "released_qty": remaining}


def _movement(ctx: Row, pid: str, kind: str, deltas: Tuple[int, int, int, int], eid: str, **tags: Any) -> Any:
    """One append-only movement row for the given event id."""
    who = (ctx["bundle"], str(uuid.uuid4()), kind, pid, deltas, ctx["now"], ctx["actor"], ctx["idem"])
    return ledger._movement_row(*who, showAndSellId=eid, **tags)


def _product_movements(ctx: Row, pid: str, reason: Optional[str], variance: int, own_plan: OptRow) -> Rows:
    """The EVENT_RELEASE and EVENT_RETURN_VARIANCE movements one product emits."""
    moves: Rows = []
    if own_plan is not None:
        moves.append(_movement(ctx, pid, _EVENT_RELEASE, (0, 0, 0, 0), ctx["event_id"]))
    if variance != 0:
        moves.append(_movement(ctx, pid, _EVENT_RETURN_VARIANCE, (variance, 0, 0, 0), ctx["event_id"], reason=reason))
    return moves


def _guarded_version(arguments: Dict[str, Any], event: Row) -> int:
    """The caller's expectedVersion, refused when the stored event version moved since the read."""
    expected: int = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    if expected != store._int_of(event.get("version")):
        raise AppError(ErrorCode.CONFLICT, "Show & Sell event version changed; re-read and retry")
    return expected


def _require_scout(pool: int, eligible: Rows) -> None:
    """Refuse a non-zero whole pool that no confirmed scout can split."""
    if pool > 0 and not eligible:
        raise AppError(ErrorCode.CONFLICT, "A non-zero whole pool requires at least one confirmed scout")


def _scout_credits(pk: str, event_id: str, sales: Rows, args: Row, split_method: str) -> Tuple[Rows, Row, int, int]:
    """The eligible scouts' credits, rounding map, confirmed minutes, and whole pool for one event."""
    signup_views = [store._signup_view(row) for row in store._prefix_rows(pk, f"{store._SIGNUP_PREFIX}{event_id}#")]
    eligible = money.aggregate_eligible_scouts(signup_views)
    pool = dataset._pool_cents(sales)
    _require_scout(pool, eligible)
    _, unassigned = money.compute_base_shares(pool, split_method, eligible)
    rounding_map = money.validate_rounding_assignments(
        args.get("roundingAssignments"), [s["profileId"] for s in eligible], unassigned, require_complete=True
    )
    credits, _ = money.build_scout_credits(pool, split_method, eligible, rounding_map)
    return credits, rounding_map, sum(int(s["actualMinutes"]) for s in eligible), pool


def _credits_by_campaign(credits: Rows) -> Dict[str, Rows]:
    """This event's credits grouped by their campaign's CREDIT_SUMMARY key."""
    out: Dict[str, Rows] = {}
    for credit in credits:
        out.setdefault(str(credit["campaignId"]), []).append(credit)
    return out


def _credit_summary_rewrite(ctx: Row, campaign_id: str, entries: Rows, existing: OptRow, first: Row) -> Tuple[Row, int]:
    """A version-guarded CREDIT_SUMMARY rewrite carrying exactly these entries."""
    existing_v = store._int_of(existing.get("version")) if existing is not None else 0
    row: Row = {**existing} if existing is not None else {**dataset._credit_key(ctx["pk"], campaign_id)}
    row.update({"entries": entries, "version": existing_v + 1, "unitCampaignId": ctx["bundle"]["ucId"]})
    row.update({"campaignId": campaign_id, "profileId": first["profileId"], "sellerName": first["sellerName"]})
    row["approvedAmountCents"] = sum(store._int_of(e.get("amountCents")) for e in entries)
    row["updatedAt"] = ctx["now"]
    return row, existing_v


def _credit_summary_row(ctx: Row, campaign_credits: Rows, finalization_id: str, existing: OptRow) -> Tuple[Row, int]:
    """One CREDIT_SUMMARY rewrite: the row and the version its guard expects."""
    first = campaign_credits[0]
    stored: Rows = [] if existing is None else dataset._credit_summary_view(existing)["entries"]
    entries = [e for e in stored if e.get("showAndSellId") != ctx["event_id"]]
    template: Row = {"showAndSellId": ctx["event_id"], "finalizationId": finalization_id}
    for credit in campaign_credits:
        entry: Row = {**template, "amountCents": credit["totalCreditCents"], "actualMinutes": credit["actualMinutes"]}
        entries.append(entry)
    return _credit_summary_rewrite(ctx, first["campaignId"], entries, existing, first)


def _credit_summary_rows(ctx: Row, finalization_id: str) -> Puts:
    """The version-guarded CREDIT_SUMMARY rewrites carrying this finalization's credits."""
    out: Puts = []
    for db_campaign_id, campaign_credits in _credits_by_campaign(ctx["credits"]).items():
        existing = store._get_item(store._ledger(), dataset._credit_key(ctx["pk"], db_campaign_id))
        out.append(_credit_summary_row(ctx, campaign_credits, finalization_id, existing))
    return out


def _kept_entries(entries: Rows, approved_id: Any, event_id: str) -> Rows:
    """Stored credit entries that are neither the approved finalization's nor this event's."""
    return [e for e in entries if e.get("finalizationId") != approved_id and e.get("showAndSellId") != event_id]


def _credit_removal_rows(ctx: Row) -> Puts:
    """The version-guarded CREDIT_SUMMARY rewrites that drop the approved finalization's entries."""
    approved_id = ctx["event"].get("approvedFinalizationId")
    out: Puts = []
    for db_campaign_id in _credits_by_campaign(ctx["credits"]):
        existing = store._get_item(store._ledger(), dataset._credit_key(ctx["pk"], db_campaign_id))
        if existing is None:
            continue
        entries = _kept_entries(dataset._credit_summary_view(existing)["entries"], approved_id, ctx["event_id"])
        identity: Row = {"profileId": existing.get("profileId"), "sellerName": existing.get("sellerName")}
        out.append(_credit_summary_rewrite(ctx, db_campaign_id, entries, existing, identity))
    return out


def _stripped_warning(warning: Row) -> Row:
    """A later-event reduction warning with its showAndSellId stripped for the finalization row."""
    return {k: v for k, v in warning.items() if k != "showAndSellId"}


def _rounding_draft(credits: Rows) -> Row:
    """The positive rounding-cents draft keyed by profileId that a suspended finalization leaves behind."""
    cents = {str(c["profileId"]): store._int_of(c.get("roundingCents")) for c in credits}
    return {pid: cents[pid] for pid in cents if cents[pid] > 0}


def _later_reductions(ctx: Row, pid: str, post_sellable: int) -> Tuple[Puts, Rows, Rows, int]:
    """Version-guarded puts, movements, warnings, and the reduced-qty total for later events."""
    other_raw = {
        str(row.get("showAndSellId", "")): row for row in store._prefix_rows(ctx["pk"], f"{store._ALLOC_PREFIX}{pid}#")
    }
    other_open = [store._allocation_view(row, ctx["names"]) for row in other_raw.values()]
    start_at = str(ctx["event"].get("startAt", ""))
    reductions, warns = sales_rules.plan_later_allocation_reductions(
        pid, ctx["names"].get(pid, pid), post_sellable, ctx["event_id"], start_at, other_open
    )
    puts: Puts = []
    moved: Rows = []
    total = 0
    for red, warning in zip(reductions, warns):
        eid = red["showAndSellId"]
        orig = other_raw[eid]
        orig_v = store._int_of(orig.get("version"))
        rewritten: Row = {**orig, "status": red["newStatus"], "remainingQty": red["newRemainingQty"]}
        rewritten.update({"releasedQty": red["newReleasedQty"], "version": orig_v + 1, "updatedAt": ctx["now"]})
        puts.append((rewritten, orig_v))
        moved.append(_movement(ctx, pid, _EVENT_AUTO_REDUCE, (0, 0, 0, 0), eid, reason=warning["message"]))
        total += store._int_of(orig.get("remainingQty")) - red["newRemainingQty"]
    return puts, moved, warns, total


def _balance_after(balance: Row, post_phys: int, bal_v: int, changed: bool, now: str) -> Row:
    """The post-write balance view: physical stock, version bump, and timestamp."""
    after: Row = {**balance, "kernelPhysicalQty": post_phys}
    after["version"] = bal_v + 1 if changed else bal_v
    after["updatedAt"] = now if changed else balance.get("updatedAt")
    return after


def _product_plan(ctx: Row, pid: str, sums: Sums) -> Row:
    """One product's finalize write plan: release, variance, later reductions, position."""
    balance = ledger._read_balance(ctx["pk"], pid)
    phys, sip = store._int_of(balance.get("kernelPhysicalQty")), store._int_of(balance.get("soldInPossessionQty"))
    bal_v = store._int_of(balance.get("version"))
    line = ctx["return_by_pid"][pid]
    variance = int(line["varianceQty"])
    post_phys = _variance_post_phys(phys, sip, variance)
    own_plan = _own_release(ctx["own_alloc_by_pid"].get(pid), ctx["now"])
    later_puts, later_moves, warnings, auto_reduced = _later_reductions(ctx, pid, max(0, post_phys - sip))
    versioned_puts: Puts = [(own_plan["put"], own_plan["expected_version"])] if own_plan is not None else []
    versioned_puts.extend(later_puts)
    released = own_plan["released_qty"] if own_plan is not None else 0
    movements = _product_movements(ctx, pid, line.get("reason"), variance, own_plan) + later_moves
    alloc, owed, scout, unfulfilled = sums
    new_assigned = max(0, alloc.get(pid, 0) - released - auto_reduced)
    view: Row = {"assigned": new_assigned}
    view.update({"owed": owed.get(pid, 0), "scout": scout.get(pid, 0), "unfulfilled": unfulfilled.get(pid, 0)})
    after = _balance_after(balance, post_phys, bal_v, variance != 0, ctx["now"])
    position = ledger._position_from(pid, ctx["names"].get(pid, pid), after, view)
    entry: Row = {"pid": pid, "versioned_puts": versioned_puts, "variance": variance, "bal_version": bal_v}
    entry.update({"movements": movements, "warnings": warnings, "position": position})
    return entry


def _finalize_inventory_plan(ctx: Row) -> Row:
    """The per-product write plans and post-write positions for one finalization."""
    sums = ledger._demand_sums(ctx["bundle"])
    product_ids = sorted(ctx["return_by_pid"])
    plans = [_product_plan(ctx, pid, sums) for pid in product_ids]
    warnings: Rows = [_stripped_warning(w) for plan in plans for w in plan["warnings"]]
    return {"plans": plans, "positions": [plan["position"] for plan in plans], "all_warnings": warnings}


def _finalize_context(bundle: Row, arguments: Dict[str, Any], caller_id: str) -> Row:
    """The guarded read + validation context for one finalization write."""
    event: Row = bundle["event"]
    pk, event_id = bundle["pk"], str(event.get("showAndSellId", ""))
    expected_version = _guarded_version(arguments, event)
    idem = validate_idempotency_key(arguments.get("idempotencyKey"))
    now, actor = store._now_canonical(), payment._db_caller(caller_id)
    sales_rules.require_finalizable(store._effective_status(event, now))
    names = ledger._catalog_products(bundle["catalogId"])
    alloc_rows = dataset._event_allocations(pk, event_id)
    sale_views = we_owe._event_sales(pk, event_id)
    active_sales = dataset._active_sales(sale_views)
    final_rows = dataset._event_finalization_rows(pk, event_id)
    prior_row: OptRow = next(reversed(final_rows), None)
    split_method = str(event.get("splitMethod", ""))
    credits, rounding_map, total_minutes, pool = _scout_credits(pk, event_id, sale_views, arguments, split_method)
    manual_cents, manual_reason = (
        arguments.get("manualCashAdjustmentCents"),
        arguments.get("manualCashAdjustmentReason"),
    )
    actual, explanation = arguments.get("actualCashCents"), arguments.get("cashDiscrepancyExplanation")
    cash = sales_rules.validate_cash_reconciliation(active_sales, manual_cents, manual_reason, actual, explanation)
    cash["adjustedExpectedCashCents"] = cash["calculatedExpectedCashCents"] + cash["manualAdjustmentCents"]
    views = [store._allocation_view(row, names) for row in alloc_rows]
    prior = dataset._prior_for_preview(prior_row)
    we_owe_views = we_owe._event_we_owes(pk, event_id)
    expected = sales_rules.compute_expected_returns(views, active_sales, names, prior, we_owe_views)
    validated = sales_rules.validate_return_reconciliation(arguments.get("returns"), expected)
    return_lines = [{**line, "productName": names.get(line["productId"], line["productId"])} for line in validated]
    ctx: Row = {"bundle": bundle, "event": event, "pk": pk, "event_id": event_id, "expected_version": expected_version}
    ctx.update({"idem": idem, "now": now, "actor": actor, "names": names, "active_sales": active_sales})
    ctx.update({"pool": pool, "split_method": split_method, "credits": credits, "cash": cash})
    ctx.update({"rounding_map": rounding_map, "return_lines": return_lines, "total_minutes": total_minutes})
    ctx.update({"prior_row": prior_row})
    ctx.update({"return_by_pid": {line["productId"]: line for line in return_lines}})
    ctx.update({"own_alloc_by_pid": {str(row.get("productId", "")): row for row in alloc_rows}})
    return ctx


def _finalization_row(ctx: Row, plan: Row, finalization_id: str) -> Row:
    """The APPROVED ShowAndSellFinalization row for one finalization write."""
    prior = ctx["prior_row"]
    version_number = (store._int_of(prior.get("versionNumber")) + 1) if prior is not None else 1
    previous_id = str(prior.get("finalizationId")) if prior is not None else None
    uc_id, eid, now, actor, pool = ctx["bundle"]["ucId"], ctx["event_id"], ctx["now"], ctx["actor"], ctx["pool"]
    row: Row = {**dataset._final_key(ctx["pk"], eid, version_number), "finalizationId": finalization_id}
    row.update({"showAndSellId": eid, "unitCampaignId": uc_id, "versionNumber": version_number})
    row.update({"status": sales_rules.FINAL_STATUS_APPROVED, "previousFinalizationId": previous_id})
    row.update({"sourceEventVersion": ctx["expected_version"], "wholePoolCents": pool})
    row.update({"splitMethod": ctx["split_method"], "cash": ctx["cash"], "returnLines": ctx["return_lines"]})
    row.update({"credits": ctx["credits"], "warnings": plan["all_warnings"], "saleCount": len(ctx["active_sales"])})
    row.update({"totalConfirmedMinutes": ctx["total_minutes"], "approvedByAccountId": actor})
    row.update({"approvedAt": now, "suspendedByAccountId": None, "suspendedAt": None})
    row.update({"suspensionReason": None, "salesSnapshot": ctx["active_sales"]})
    return row


def _queue_inventory_writes(unit: TransactUnitOfWork, plan: Row, pk: str, now: str) -> None:
    """Queue every touched product's allocation puts, variance balance update, and movements."""
    for entry in plan["plans"]:
        for row, expected in entry["versioned_puts"]:
            _queue_versioned_put(unit, row, expected)
        if entry["variance"] != 0:
            we_owe._queue_dual_balance(unit, pk, entry["pid"], entry["variance"], 0, entry["bal_version"], now)
        for movement in entry["movements"]:
            unit.put(store._ledger().table_name, movement)


def _queue_finalization_writes(unit: TransactUnitOfWork, ctx: Row, final_row: Row, credit_rows: Puts) -> None:
    """The finalization put, the superseded prior rewrite, and the credit summary puts."""
    unit.put(store._ledger().table_name, final_row)
    if ctx["prior_row"] is not None:
        unit.put(store._ledger().table_name, {**ctx["prior_row"], "status": sales_rules.FINAL_STATUS_SUPERSEDED})
    for row, expected in credit_rows:
        _queue_versioned_put(unit, row, expected)


def finalize_show_and_sell(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Finalize one Show & Sell event: cash/return reconciliation, inventory writes, credits, APPROVED stamp."""
    bundle = store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id)
    replay = store._check_replay(arguments, caller_id, "finalizeShowAndSell")
    if replay is not None:
        return dict(replay)
    ctx = _finalize_context(bundle, arguments, caller_id)
    plan = _finalize_inventory_plan(ctx)
    finalization_id = str(uuid.uuid4())
    updates: Row = {"status": _STATUS_FINALIZED, "approvedFinalizationId": finalization_id}
    updates.update({"latestFinalizationId": finalization_id, "roundingDraftByProfileId": ctx["rounding_map"]})
    final_row = _finalization_row(ctx, plan, finalization_id)
    credit_rows = _credit_summary_rows(ctx, finalization_id)
    updated: Row = {**ctx["event"], **updates, "version": ctx["expected_version"] + 1, "updatedAt": ctx["now"]}
    result: Row = {"event": dataset._event_view_with_draft(updated, ctx["now"]), "warnings": plan["all_warnings"]}
    result.update({"finalization": dataset._finalization_view(final_row), "positions": plan["positions"]})

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        store._queue_event_fields_update(unit, ctx["pk"], ctx["event_id"], updates, ctx["expected_version"], ctx["now"])
        _queue_finalization_writes(unit, ctx, final_row, credit_rows)
        _queue_inventory_writes(unit, plan, ctx["pk"], ctx["now"])
        return result, None

    return store._commit_write(arguments, caller_id, "finalizeShowAndSell", finalization_id, queue)


def _reopen_context(bundle: Row, arguments: Dict[str, Any], caller_id: str) -> Row:
    """The guarded read context for one reopen write."""
    event: Row = bundle["event"]
    pk, event_id = bundle["pk"], str(event.get("showAndSellId", ""))
    expected_version = _guarded_version(arguments, event)
    now, actor = store._now_canonical(), payment._db_caller(caller_id)
    sales_rules.require_reopenable(str(event.get("status", "")))
    reason = sales_rules.validate_reason(arguments.get("reason"), "Reopen reason")
    rows = dataset._event_finalization_rows(pk, event_id)
    approved_row = next((row for row in rows if row.get("finalizationId") == event.get("approvedFinalizationId")), None)
    if approved_row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Approved finalization not found")
    credits: Rows = approved_row.get("credits") or []
    suspended: Row = {**approved_row, "status": sales_rules.FINAL_STATUS_SUSPENDED}
    suspended.update({"suspendedByAccountId": actor, "suspendedAt": now, "suspensionReason": reason})
    draft = _rounding_draft(credits)
    updates: Row = {"status": _STATUS_REOPENED, "approvedFinalizationId": None, "roundingDraftByProfileId": draft}
    ctx: Row = {"bundle": bundle, "event": event, "pk": pk, "event_id": event_id, "expected_version": expected_version}
    ctx.update({"now": now, "suspended": suspended, "credits": credits, "updates": updates})
    return ctx


def reopen_show_and_sell(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Reopen a finalized event: suspend the APPROVED row and roll back its credit entries."""
    bundle = store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id)
    replay = store._check_replay(arguments, caller_id, "reopenShowAndSell")
    if replay is not None:
        return dict(replay)
    ctx = _reopen_context(bundle, arguments, caller_id)
    removals = _credit_removal_rows(ctx)
    updated: Row = {**ctx["event"], **ctx["updates"], "version": ctx["expected_version"] + 1, "updatedAt": ctx["now"]}
    result: Row = {"event": dataset._event_view_with_draft(updated, ctx["now"])}
    result.update({"finalization": dataset._finalization_view(ctx["suspended"])})

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        store._queue_event_fields_update(
            unit, ctx["pk"], ctx["event_id"], ctx["updates"], ctx["expected_version"], ctx["now"]
        )
        unit.put(store._ledger().table_name, ctx["suspended"])
        for row, expected in removals:
            _queue_versioned_put(unit, row, expected)
        return result, None

    return store._commit_write(arguments, caller_id, "reopenShowAndSell", ctx["event_id"], queue)
