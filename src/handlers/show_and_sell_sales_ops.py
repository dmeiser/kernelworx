"""Show & Sell sale writes: record, correct, and void sales, each moving immediate stock
through the inventory ledger in the sale's version-guarded transaction, one dual balance per product."""

import uuid
from typing import Any, Dict, List, Optional, Set, Tuple, cast

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import show_and_sell_sales as sales_rules
    from domain.units import validate_idempotency_key
    from handlers import inventory_ledger_ops as ledger
    from handlers import show_and_sell_store as store
    from handlers import show_and_sell_we_owe_ops as we_owe
    from handlers import unit_payment_ops as payment
    from storage.uow import TransactUnitOfWork
    from utils import errors
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import show_and_sell_sales as sales_rules
    from ..domain.units import validate_idempotency_key
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import show_and_sell_store as store
    from ..handlers import show_and_sell_we_owe_ops as we_owe
    from ..handlers import unit_payment_ops as payment
    from ..storage.uow import TransactUnitOfWork
    from ..utils import errors

AppError, ErrorCode = errors.AppError, errors.ErrorCode
Row = Dict[str, Any]
Rows = List[Dict[str, Any]]
OptRow = Optional[Row]

_MOVEMENT_SALE, _MOVEMENT_SALE_CORRECTION = "EVENT_SALE", "EVENT_SALE_CORRECTION"
_MOVEMENT_SALE_VOID, _MOVEMENT_RELEASE = "EVENT_SALE_VOID", "WE_OWE_RELEASE"
_MSG_SELLABLE = "Insufficient sellable kernel stock for immediate handoff"
_MSG_ALLOCATION = "Insufficient event allocation for immediate handoff"
_MSG_OWE_FLOOR = "Cannot reduce We Owe quantity below already-fulfilled quantity"
_MSG_VOID_FULFILLED = "Cannot void a sale with fulfilled We Owe items"


def _bundle(arguments: Dict[str, Any], caller_id: str) -> Row:
    """The unit-admin event bundle for the mutation's showAndSellId argument."""
    return cast(Row, store._event_admin_context(payment._clean_text(arguments, "showAndSellId"), caller_id))


def _sale_write_parts(bundle: Row, arguments: Dict[str, Any], caller_id: str) -> Tuple[Row, str, Row]:
    """The event, timestamp, and ledger vocabulary every sale write shares."""
    event = cast(Row, bundle["event"])
    now, actor = store._now_canonical(), payment._db_caller(caller_id)
    sales_rules.require_sale_allowed(store._effective_status(event, now))
    ctx: Row = {"bundle": bundle, "event": event, "event_id": str(event["showAndSellId"]), "now": now, "actor": actor}
    ctx["idem"] = validate_idempotency_key(arguments.get("idempotencyKey"))
    return event, now, ctx


def _sale_at(arguments: Dict[str, Any], event: Row, fallback: str) -> str:
    """The sale's saleAt: the canonical argument when given, else the fallback, both kept inside the event window."""
    raw, start, end = arguments.get("saleAt"), str(event.get("startAt", "")), str(event.get("endAt", ""))
    sale_at = store.canonical_utc_iso(raw) if raw is not None else _clamp_into(fallback, start, end)
    if sale_at != _clamp_into(sale_at, start, end):
        raise AppError(ErrorCode.INVALID_INPUT, "saleAt must fall within the event window")
    return sale_at


def _clamp_into(value: str, low: str, high: str) -> str:
    """Squeeze a canonical timestamp into [low, high]; a missing bound leaves the value as-is."""
    return min(max(value, low), high) if low and high else value


def _sale_inputs(bundle: Row, arguments: Dict[str, Any], ids: Optional[Dict[str, str]], code: Optional[str]) -> Any:
    """The validated sale lines and total, buyer snapshot, and payment-method snapshot."""
    lines, total, owes = sales_rules.validate_sale_lines(
        arguments.get("lineItems"),
        we_owe._catalog_products_full(bundle["catalogId"]),
        we_owe_enabled=bool(bundle["event"].get("weOweEnabled", False)),
        existing_line_ids_by_product=ids,
    )
    name, phone, email = arguments.get("buyerName"), arguments.get("buyerPhone"), arguments.get("buyerEmail")
    buyer = sales_rules.validate_sale_buyer(name, phone, email, require_name=owes)
    method, details = arguments.get("paymentMethodCode"), arguments.get("otherDetails")
    methods = bundle["metadata"].get("paymentMethods") or []
    snapshot = sales_rules.resolve_payment_method_snapshot(method, details, methods, allow_inactive_code=code)
    return lines, total, buyer, snapshot


def _stored_sale_context(sale: Row, now: str) -> Tuple[str, Dict[str, str], str]:
    """The stored sale's saleAt, its line item ids by product, and its payment method code."""
    sale_at = str(sale.get("saleAt", "")) or now
    ids = {str(line.get("productId", "")): str(line.get("lineItemId", "")) for line in sale.get("lineItems") or []}
    method_code = str((sale.get("paymentMethodSnapshot") or {}).get("methodCode", ""))
    return sale_at, ids, method_code


def _qty_totals(rows: Optional[Rows], field: str) -> Dict[str, int]:
    """Each product's quantity across one sale's lines, keyed by productId."""
    totals: Dict[str, int] = {}
    for row in rows or []:
        pid = str(row["productId"])
        totals[pid] = totals.get(pid, 0) + store._int_of(row.get(field))
    return totals


def _sale_owed_rows(pk: str, sale_id: str) -> Rows:
    """The sale's raw WE_OWE# obligation rows, keys kept for version-guarded rewrites."""
    return [row for row in store._prefix_rows(pk, we_owe._WE_OWE_PREFIX) if row.get("saleId") == sale_id]


def _require_open_allocation(allocation: OptRow, delta: int) -> None:
    """A pre-finalized sale must draw on an OPEN allocation that still covers the units."""
    if allocation is None or str(allocation.get("status", "")) != "OPEN":
        raise AppError(ErrorCode.CONFLICT, _MSG_ALLOCATION)
    if store._int_of(allocation.get("remainingQty")) < delta:
        raise AppError(ErrorCode.CONFLICT, _MSG_ALLOCATION)


def _require_handoff(balance: Row, allocation: OptRow, delta: int, pre_finalized: bool, rel_q: int = 0) -> None:
    """An immediate sell must fit the sellable stock and, pre-finalized, the OPEN allocation."""
    if delta > 0:
        sellable = store._int_of(balance.get("kernelPhysicalQty")) - store._int_of(balance.get("soldInPossessionQty"))
        if sellable + rel_q < delta:
            raise AppError(ErrorCode.CONFLICT, _MSG_SELLABLE)
        if pre_finalized:
            _require_open_allocation(allocation, delta)


def _apply_alloc_state(updated: Row, remaining: int, released: int, delta: int, released_row: bool) -> None:
    if released_row and delta < 0:
        updated.update({"status": "RELEASED", "remainingQty": 0, "releasedQty": released - delta})
    else:
        updated["remainingQty"] = max(0, remaining - delta)


def _allocation_update(allocation: Row, delta: int, pre_finalized: bool, now: str) -> OptRow:
    """The ALLOC# rewrite an immediate handoff produces under the row's version guard."""
    released_row = str(allocation.get("status", "")) == "RELEASED"
    if not pre_finalized and released_row:
        return None
    sold_qty = max(0, store._int_of(allocation.get("soldQty")) + delta)
    remaining, released = store._int_of(allocation.get("remainingQty")), store._int_of(allocation.get("releasedQty"))
    version = store._int_of(allocation.get("version")) + 1
    updated: Row = {**allocation, "soldQty": sold_qty, "version": version, "updatedAt": now}
    if pre_finalized:
        _apply_alloc_state(updated, remaining, released, delta, released_row)
    else:
        updated.update({"status": "RELEASED", "remainingQty": 0, "releasedQty": released + remaining})
    return updated


def _owed_buyer_name(stored: Row, buyer: Row, remaining: int) -> Optional[str]:
    """The obligation's buyer name: the correction's, or the stored row's when closing nameless."""
    name = buyer["buyerName"]
    if remaining == 0 and name is None:
        return cast(Optional[str], stored.get("buyerName"))
    return cast(Optional[str], name)


def _owed_update(stored: Row, new_we_owe: int, buyer: Row, now: str) -> Tuple[Row, int]:
    """The corrected obligation row and the reserved stock it releases, or a refusal."""
    fulfilled = store._int_of(stored.get("fulfilledQty"))
    if new_we_owe < fulfilled:
        raise AppError(ErrorCode.CONFLICT, _MSG_OWE_FLOOR)
    remaining = new_we_owe - fulfilled
    reserved = store._int_of(stored.get("reservedQty"))
    kept = min(reserved, remaining)
    original = max(store._int_of(stored.get("originalQty")), new_we_owe)
    status = sales_rules.WE_OWE_STATUS_CLOSED if remaining == 0 else sales_rules.WE_OWE_STATUS_OPEN
    close_reason = sales_rules.WE_OWE_CLOSE_FULFILLED if fulfilled > 0 else sales_rules.WE_OWE_CLOSE_CANCELLED
    updated: Row = {**stored, "originalQty": original, "cancelledQty": original - fulfilled - remaining}
    updated.update({"remainingQty": remaining, "reservedQty": kept, "uncoveredQty": remaining - kept, "updatedAt": now})
    updated.update({"status": status, "closeReason": close_reason if remaining == 0 else None})
    updated.update({"buyerName": _owed_buyer_name(stored, buyer, remaining), "buyerPhone": buyer["buyerPhone"]})
    updated.update({"buyerEmail": buyer["buyerEmail"], "version": store._int_of(stored.get("version")) + 1})
    return updated, reserved - kept


def _minted_owed_pair(ctx: Row, sale_id: str, line: Row, buyer: Row) -> Rows:
    """The WE_OWE# obligation row and its WE_OWE_LOOKUP# pointer a fresh owed line opens."""
    we_owe_id = str(uuid.uuid4())
    bundle, event, event_id, now = ctx["bundle"], ctx["event"], ctx["event_id"], ctx["now"]
    qty = store._int_of(line.get("weOweQty"))
    row: Row = {**we_owe._we_owe_key(bundle["pk"], we_owe_id), "weOweId": we_owe_id}
    row.update({"productId": str(line["productId"]), "productNameSnapshot": line.get("productNameSnapshot")})
    row.update({"unitPriceCentsSnapshot": line.get("unitPriceCentsSnapshot"), "lineItemId": str(line["lineItemId"])})
    row.update({"showAndSellId": event_id, "saleId": sale_id, "locationName": str(event.get("locationName", ""))})
    row.update({"unitId": str(bundle["unitId"]), "unitCampaignId": str(bundle["ucId"]), **buyer})
    row.update({"originalQty": qty, "fulfilledQty": 0, "cancelledQty": 0, "remainingQty": qty})
    row.update({"reservedQty": 0, "uncoveredQty": qty, "status": sales_rules.WE_OWE_STATUS_OPEN})
    row.update({"closeReason": None, "fulfillments": [], "version": 1, "createdAt": now, "updatedAt": now})
    lookup: Row = {**we_owe._we_owe_lookup_key(we_owe_id), "weOweId": we_owe_id, "unitId": str(bundle["unitId"])}
    lookup.update({"unitCampaignId": str(bundle["ucId"]), "showAndSellId": event_id, "saleId": sale_id})
    lookup.update({"lineItemId": str(line["lineItemId"]), "version": 1, "createdAt": now, "updatedAt": now})
    return [row, lookup]


def _owe_rows(ctx: Row, sale_id: str, lines: Rows, buyer: Row) -> Rows:
    """Every obligation row and lookup pointer the sale's owed lines open."""
    pairs = [_minted_owed_pair(ctx, sale_id, line, buyer) for line in lines if store._int_of(line.get("weOweQty")) > 0]
    return [row for pair in pairs for row in pair]


def _load_active_sale(bundle: Row, sale_id: str, expected_version: int) -> Row:
    """The ACTIVE sale at the caller-read version, or a CONFLICT refusal."""
    sale = we_owe._get_row(we_owe._sale_key(bundle["pk"], str(bundle["event"]["showAndSellId"]), sale_id), "Sale")
    if str(sale.get("status", "")) != sales_rules.SALE_STATUS_ACTIVE:
        raise AppError(ErrorCode.CONFLICT, "Sale is not ACTIVE")
    if store._int_of(sale.get("version")) != expected_version:
        raise AppError(ErrorCode.CONFLICT, "Sale version changed; re-read and retry")
    return cast(Row, sale)


def _product_effect(ctx: Row, pid: str, old_q: int, new_q: int, rel_q: int, mov: str, reason: Optional[str]) -> Row:
    """One product's ledger effect for a sale write: balance move, ALLOC# rewrite, movements."""
    bundle, event, now, actor, idem = ctx["bundle"], ctx["event"], ctx["now"], ctx["actor"], ctx["idem"]
    balance = ledger._read_balance(bundle["pk"], pid)
    allocation = store._get_item(store._ledger(), {"pk": bundle["pk"], "sk": store._alloc_sk(pid, ctx["event_id"])})
    pre_finalized = not event.get("latestFinalizationId")
    delta = new_q - old_q
    _require_handoff(balance, allocation, delta, pre_finalized, rel_q)
    tags: Dict[str, Any] = {"showAndSellId": ctx["event_id"], "reason": reason}

    def mov_row(mid: str, movement_type: str, deltas: Tuple[int, int, int, int]) -> Row:
        return cast(Row, ledger._movement_row(bundle, mid, movement_type, pid, deltas, now, actor, idem, **tags))

    alloc, alloc_expected = None, 0
    if delta != 0 and allocation is not None:
        alloc = _allocation_update(allocation, delta, pre_finalized, now)
        alloc_expected = store._int_of(allocation.get("version"))
    movements: Rows = []
    if delta != 0:
        movements.append(mov_row(str(uuid.uuid4()), mov, (-delta, 0, 0, 0)))
    if rel_q > 0:
        movements.append(mov_row(str(uuid.uuid4()), _MOVEMENT_RELEASE, (0, -rel_q, 0, 0)))
    effect: Row = {"pid": pid, "phys": -delta, "sip": -rel_q, "bal_v": store._int_of(balance.get("version"))}
    effect.update({"alloc": alloc, "alloc_v": alloc_expected, "moves": movements})
    return effect


def _correction_owe_writes(ctx: Row, sale_id: str, owed: Rows, lines: Rows, buyer: Row) -> Tuple[Rows, Dict[str, int]]:
    """The obligation rewrites a correction produces and the reserved stock each releases."""
    new_we_owe = _qty_totals(lines, "weOweQty")
    writes: Rows = []
    released: Dict[str, int] = {}
    existing: Set[str] = set()
    for row in owed:
        pid = str(row["productId"])
        existing.add(pid)
        updated, rel = _owed_update(row, new_we_owe.get(pid, 0), buyer, ctx["now"])
        writes.append(updated)
        released[pid] = rel
    for line in lines:
        pid = str(line["productId"])
        if pid not in existing and new_we_owe.get(pid, 0) > 0:
            writes.extend(_minted_owed_pair(ctx, sale_id, line, buyer))
    return writes, released


def _queue_versioned_put(unit: TransactUnitOfWork, row: Row, expected_version: int) -> None:
    """Put a rewritten ledger row, refused when its version moved since the read."""
    cond = store._version_clause(expected_version)
    vals: Dict[str, Any] = {":expectedVersion": expected_version}
    unit.put(store._ledger().table_name, row, condition=cond, expr_names={"#v": "version"}, expr_values=vals)


def _queue_effect(unit: TransactUnitOfWork, bundle: Row, effect: Row, now: str) -> None:
    """Queue one product effect: the dual balance move, the ALLOC# rewrite, and its movements."""
    table, pk, pid = store._ledger().table_name, bundle["pk"], effect["pid"]
    if effect["phys"] or effect["sip"]:
        we_owe._queue_dual_balance(unit, pk, pid, effect["phys"], effect["sip"], effect["bal_v"], now)
    alloc = effect["alloc"]
    if alloc is not None:
        _queue_versioned_put(unit, alloc, effect["alloc_v"])
    for movement in effect["moves"]:
        unit.put(table, movement)


def create_show_and_sell_sale(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Record a sale at a Show & Sell event, moving its immediate stock off the ledger."""
    bundle = _bundle(arguments, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "createShowAndSellSale")) is not None:
        return dict(replay)
    event, now, ctx = _sale_write_parts(bundle, arguments, caller_id)
    sale_id = str(uuid.uuid4())
    sale_at = _sale_at(arguments, event, now)
    lines, total, buyer, snapshot = _sale_inputs(bundle, arguments, None, None)
    sale_row: Row = {**we_owe._sale_key(ctx["bundle"]["pk"], ctx["event_id"], sale_id), "saleId": sale_id}
    sale_row.update({"showAndSellId": ctx["event_id"], "unitCampaignId": str(ctx["bundle"]["ucId"]), "saleAt": sale_at})
    sale_row.update({"status": sales_rules.SALE_STATUS_ACTIVE, "revision": 1, "priorRevisions": []})
    sale_row.update({**buyer, "paymentMethodSnapshot": snapshot, "lineItems": lines, "totalCents": total})
    sale_row.update({"enteredByAccountId": ctx["actor"], "voidedByAccountId": None, "voidedAt": None})
    sale_row.update({"voidReason": None, "version": 1, "createdAt": ctx["now"], "updatedAt": ctx["now"]})
    effects = [
        _product_effect(ctx, str(line["productId"]), 0, store._int_of(line["immediateQty"]), 0, _MOVEMENT_SALE, None)
        for line in lines
    ]
    event_version = store._require_non_neg_int(arguments.get("expectedEventVersion"), "expectedEventVersion")
    updates = {"productIds": sorted(set(event.get("productIds") or []) | {str(line["productId"]) for line in lines})}
    result: Row = we_owe._sale_view(sale_row)

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        _queue_versioned_put(unit, sale_row, 0)
        for row in _owe_rows(ctx, sale_id, lines, buyer):
            _queue_versioned_put(unit, row, store._int_of(row.get("version")) - 1)
        for effect in effects:
            _queue_effect(unit, bundle, effect, now)
        store._queue_event_fields_update(unit, bundle["pk"], ctx["event_id"], updates, event_version, now)
        return result, None

    return store._commit_write(arguments, caller_id, "createShowAndSellSale", sale_id, queue)


def correct_show_and_sell_sale(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Correct a recorded sale, freezing the prior state as one revision."""
    bundle = _bundle(arguments, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "correctShowAndSellSale")) is not None:
        return dict(replay)
    event, now, ctx = _sale_write_parts(bundle, arguments, caller_id)
    sale_id = payment._clean_text(arguments, "saleId")
    expected_sale_version = store._require_non_neg_int(arguments.get("expectedSaleVersion"), "expectedSaleVersion")
    sale = _load_active_sale(bundle, sale_id, expected_sale_version)
    stored_sale_at, line_ids, method_code = _stored_sale_context(sale, now)
    sale_at = _sale_at(arguments, event, stored_sale_at)
    reason = sales_rules.validate_reason(arguments.get("reason"))
    lines, total, buyer, snapshot = _sale_inputs(bundle, arguments, line_ids, method_code)
    owe_writes, released = _correction_owe_writes(ctx, sale_id, _sale_owed_rows(bundle["pk"], sale_id), lines, buyer)
    old_q, new_q = _qty_totals(sale.get("lineItems"), "immediateQty"), _qty_totals(lines, "immediateQty")
    effects = [
        _product_effect(
            ctx, pid, old_q.get(pid, 0), new_q.get(pid, 0), released.get(pid, 0), _MOVEMENT_SALE_CORRECTION, reason
        )
        for pid in set(old_q) | set(new_q)
    ]
    prior_snapshot: Row = {"revision": store._int_of(sale.get("revision")), "saleAt": str(sale.get("saleAt", ""))}
    prior_snapshot.update({"buyerName": sale.get("buyerName"), "buyerPhone": sale.get("buyerPhone")})
    prior_snapshot.update(
        {"buyerEmail": sale.get("buyerEmail"), "paymentMethodSnapshot": sale.get("paymentMethodSnapshot")}
    )
    prior_snapshot.update({"lineItems": sale.get("lineItems"), "totalCents": store._int_of(sale.get("totalCents"))})
    prior_snapshot.update({"editedByAccountId": ctx["actor"], "editedAt": now, "reason": reason})
    prior = [*(sale.get("priorRevisions", [])), prior_snapshot]
    updated_sale: Row = {**sale}
    updated_sale.update({"saleAt": sale_at, "paymentMethodSnapshot": snapshot, "lineItems": lines, "totalCents": total})
    updated_sale.update(buyer)
    updated_sale.update({"revision": store._int_of(sale.get("revision")) + 1, "priorRevisions": prior})
    updated_sale.update({"version": expected_sale_version + 1, "updatedAt": now})
    event_version = store._require_non_neg_int(arguments.get("expectedEventVersion"), "expectedEventVersion")
    updates = {"productIds": sorted(set(event.get("productIds") or []) | {str(line["productId"]) for line in lines})}
    result: Row = we_owe._sale_view(updated_sale)

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        _queue_versioned_put(unit, updated_sale, expected_sale_version)
        for row in owe_writes:
            _queue_versioned_put(unit, row, store._int_of(row.get("version")) - 1)
        for effect in effects:
            _queue_effect(unit, bundle, effect, now)
        store._queue_event_fields_update(unit, bundle["pk"], ctx["event_id"], updates, event_version, now)
        return result, None

    return store._commit_write(arguments, caller_id, "correctShowAndSellSale", sale_id, queue)


def void_show_and_sell_sale(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Void a sale, restoring its immediate stock and cancelling its obligations."""
    bundle = _bundle(arguments, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "voidShowAndSellSale")) is not None:
        return dict(replay)
    event, now, ctx = _sale_write_parts(bundle, arguments, caller_id)
    sale_id = payment._clean_text(arguments, "saleId")
    expected_sale_version = store._require_non_neg_int(arguments.get("expectedSaleVersion"), "expectedSaleVersion")
    sale = _load_active_sale(bundle, sale_id, expected_sale_version)
    reason = sales_rules.validate_reason(arguments.get("reason"))
    owed_rows = _sale_owed_rows(bundle["pk"], sale_id)
    for row in owed_rows:
        if store._int_of(row.get("fulfilledQty")) > 0:
            raise AppError(ErrorCode.CONFLICT, _MSG_VOID_FULFILLED)
    old_q, old_res = _qty_totals(sale.get("lineItems"), "immediateQty"), _qty_totals(owed_rows, "reservedQty")
    voided_sale: Row = {**sale}
    voided_sale.update({"status": sales_rules.SALE_STATUS_VOIDED, "voidedByAccountId": ctx["actor"], "voidedAt": now})
    voided_sale.update({"voidReason": reason, "version": expected_sale_version + 1, "updatedAt": now})
    effects = [
        _product_effect(ctx, pid, old_q.get(pid, 0), 0, old_res.get(pid, 0), _MOVEMENT_SALE_VOID, reason)
        for pid in set(old_q) | set(old_res)
    ]
    event_version = store._require_non_neg_int(arguments.get("expectedEventVersion"), "expectedEventVersion")
    result: Row = we_owe._sale_view(voided_sale)

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        _queue_versioned_put(unit, voided_sale, expected_sale_version)
        for row in owed_rows:
            closed: Row = {**row, "status": sales_rules.WE_OWE_STATUS_CLOSED}
            closed.update({"closeReason": sales_rules.WE_OWE_CLOSE_CANCELLED, "updatedAt": now})
            closed.update({"cancelledQty": store._int_of(row.get("originalQty")), "remainingQty": 0})
            closed.update({"reservedQty": 0, "uncoveredQty": 0, "version": store._int_of(row.get("version")) + 1})
            _queue_versioned_put(unit, closed, store._int_of(row.get("version")))
        for effect in effects:
            _queue_effect(unit, bundle, effect, now)
        store._queue_event_fields_update(unit, bundle["pk"], ctx["event_id"], {}, event_version, now)
        return result, None

    return store._commit_write(arguments, caller_id, "voidShowAndSellSale", sale_id, queue)
