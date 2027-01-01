"""Show & Sell sale writes: record, correct, and void sales, each moving immediate stock
through the inventory ledger in the sale's version-guarded transaction."""

import uuid
from typing import Any, Dict, List, Optional, Set, Tuple, cast

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import show_and_sell_sales as sales_rules
    from domain.units import validate_idempotency_key
    from handlers import inventory_ledger_ops as ledger
    from handlers import show_and_sell_store as store
    from handlers import unit_payment_ops as payment
    from storage.uow import TransactUnitOfWork
    from utils import errors
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import show_and_sell_sales as sales_rules
    from ..domain.units import validate_idempotency_key
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import show_and_sell_store as store
    from ..handlers import unit_payment_ops as payment
    from ..storage.uow import TransactUnitOfWork
    from ..utils import errors

AppError, ErrorCode = errors.AppError, errors.ErrorCode
Row = Dict[str, Any]
Rows = List[Dict[str, Any]]
OptRow = Optional[Row]

_MOVEMENT_SALE, _MOVEMENT_SALE_CORRECTION = "EVENT_SALE", "EVENT_SALE_CORRECTION"
_MOVEMENT_SALE_VOID = "EVENT_SALE_VOID"
_MSG_SELLABLE = "Insufficient sellable kernel stock for immediate handoff"
_MSG_ALLOCATION = "Insufficient event allocation for immediate handoff"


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


def _sale_inputs(
    bundle: Row, arguments: Dict[str, Any], ids: Optional[Dict[str, str]], codes: Set[str]
) -> Tuple[Rows, int, Row, Row, Rows]:
    """The validated sale lines and total, buyer snapshot, payment summary, and payment legs."""
    lines, total = sales_rules.validate_sale_lines(
        arguments.get("lineItems"),
        store._catalog_products_full(bundle["catalogId"]),
        existing_line_ids_by_product=ids,
    )
    name, phone, email = arguments.get("buyerName"), arguments.get("buyerPhone"), arguments.get("buyerEmail")
    buyer = sales_rules.validate_sale_buyer(name, phone, email)
    methods = bundle["metadata"].get("paymentMethods") or []
    snapshot, payments = sales_rules.resolve_sale_payments(
        arguments.get("payments"),
        arguments.get("paymentMethodCode"),
        arguments.get("otherDetails"),
        total,
        methods,
        allow_inactive_codes=codes,
    )
    return lines, total, buyer, snapshot, payments


def _stored_sale_context(sale: Row, now: str) -> Tuple[str, Dict[str, str], Set[str]]:
    """The stored sale's saleAt, its line item ids by product, and its payment method codes.

    The code set covers every method the stored sale already paid through --
    all legs of a split sale -- so a correction may keep any of them even when
    the unit has since deactivated one.
    """
    sale_at = str(sale.get("saleAt", "")) or now
    ids = {str(line.get("productId", "")): str(line.get("lineItemId", "")) for line in sale.get("lineItems") or []}
    codes = {str(leg.get("methodCode", "")) for leg in sales_rules.sale_payments(sale)}
    return sale_at, ids, codes


def _qty_totals(rows: Optional[Rows], field: str) -> Dict[str, int]:
    """Each product's quantity across one sale's lines, keyed by productId."""
    totals: Dict[str, int] = {}
    for row in rows or []:
        pid = str(row["productId"])
        totals[pid] = totals.get(pid, 0) + store._int_of(row.get(field))
    return totals


def _require_open_allocation(allocation: OptRow, delta: int) -> None:
    """A pre-finalized sale must draw on an OPEN allocation that still covers the units."""
    if allocation is None or str(allocation.get("status", "")) != "OPEN":
        raise AppError(ErrorCode.CONFLICT, _MSG_ALLOCATION)
    if store._int_of(allocation.get("remainingQty")) < delta:
        raise AppError(ErrorCode.CONFLICT, _MSG_ALLOCATION)


def _require_handoff(balance: Row, allocation: OptRow, delta: int, pre_finalized: bool) -> None:
    """An immediate sell must fit the sellable stock and, pre-finalized, the OPEN allocation."""
    if delta > 0:
        sellable = store._int_of(balance.get("kernelPhysicalQty"))
        if sellable < delta:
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


def _load_active_sale(bundle: Row, sale_id: str, expected_version: int) -> Row:
    """The ACTIVE sale at the caller-read version, or a CONFLICT refusal."""
    sale = store._get_row(store._sale_key(bundle["pk"], str(bundle["event"]["showAndSellId"]), sale_id), "Sale")
    if str(sale.get("status", "")) != sales_rules.SALE_STATUS_ACTIVE:
        raise AppError(ErrorCode.CONFLICT, "Sale is not ACTIVE")
    if store._int_of(sale.get("version")) != expected_version:
        raise AppError(ErrorCode.CONFLICT, "Sale version changed; re-read and retry")
    return cast(Row, sale)


def _product_effect(ctx: Row, pid: str, old_q: int, new_q: int, mov: str, reason: Optional[str]) -> Row:
    """One product's ledger effect for a sale write: balance move, ALLOC# rewrite, movements."""
    bundle, event, now, actor, idem = ctx["bundle"], ctx["event"], ctx["now"], ctx["actor"], ctx["idem"]
    balance = ledger._read_balance(bundle["pk"], pid)
    allocation = store._get_item(store._ledger(), {"pk": bundle["pk"], "sk": store._alloc_sk(pid, ctx["event_id"])})
    pre_finalized = not event.get("latestFinalizationId")
    delta = new_q - old_q
    _require_handoff(balance, allocation, delta, pre_finalized)
    tags: Dict[str, Any] = {"showAndSellId": ctx["event_id"], "reason": reason}

    def mov_row(mid: str, movement_type: str, deltas: Tuple[int, int, int]) -> Row:
        return cast(Row, ledger._movement_row(bundle, mid, movement_type, pid, deltas, now, actor, idem, **tags))

    alloc, alloc_expected = None, 0
    if delta != 0 and allocation is not None:
        alloc = _allocation_update(allocation, delta, pre_finalized, now)
        alloc_expected = store._int_of(allocation.get("version"))
    movements: Rows = []
    if delta != 0:
        movements.append(mov_row(str(uuid.uuid4()), mov, (-delta, 0, 0)))
    effect: Row = {"pid": pid, "phys": -delta, "bal_v": store._int_of(balance.get("version"))}
    effect.update({"alloc": alloc, "alloc_v": alloc_expected, "moves": movements})
    return effect


def _queue_versioned_put(unit: TransactUnitOfWork, row: Row, expected_version: int) -> None:
    """Put a rewritten ledger row, refused when its version moved since the read."""
    cond = store._version_clause(expected_version)
    vals: Dict[str, Any] = {":expectedVersion": expected_version}
    unit.put(store._ledger().table_name, row, condition=cond, expr_names={"#v": "version"}, expr_values=vals)


def _queue_effect(unit: TransactUnitOfWork, bundle: Row, effect: Row, now: str) -> None:
    """Queue one product effect: the balance move, the ALLOC# rewrite, and its movements."""
    table, pk, pid = store._ledger().table_name, bundle["pk"], effect["pid"]
    if effect["phys"]:
        ledger._queue_balance(unit, pk, pid, "kernelPhysicalQty", effect["phys"], effect["bal_v"], now)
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
    lines, total, buyer, snapshot, payments = _sale_inputs(bundle, arguments, None, set())
    sale_row: Row = {**store._sale_key(ctx["bundle"]["pk"], ctx["event_id"], sale_id), "saleId": sale_id}
    sale_row.update({"showAndSellId": ctx["event_id"], "unitCampaignId": str(ctx["bundle"]["ucId"]), "saleAt": sale_at})
    sale_row.update({"status": sales_rules.SALE_STATUS_ACTIVE, "revision": 1, "priorRevisions": []})
    sale_row.update({**buyer, "paymentMethodSnapshot": snapshot, "payments": payments})
    sale_row.update({"lineItems": lines, "totalCents": total})
    sale_row.update({"enteredByAccountId": ctx["actor"], "voidedByAccountId": None, "voidedAt": None})
    sale_row.update({"voidReason": None, "version": 1, "createdAt": ctx["now"], "updatedAt": ctx["now"]})
    effects = [
        _product_effect(ctx, str(line["productId"]), 0, store._int_of(line["immediateQty"]), _MOVEMENT_SALE, None)
        for line in lines
    ]
    event_version = store._require_non_neg_int(arguments.get("expectedEventVersion"), "expectedEventVersion")
    updates = {"productIds": sorted(set(event.get("productIds") or []) | {str(line["productId"]) for line in lines})}
    result: Row = store._sale_view(sale_row)

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        _queue_versioned_put(unit, sale_row, 0)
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
    stored_sale_at, line_ids, codes = _stored_sale_context(sale, now)
    sale_at = _sale_at(arguments, event, stored_sale_at)
    reason = sales_rules.validate_reason(arguments.get("reason"))
    lines, total, buyer, snapshot, payments = _sale_inputs(bundle, arguments, line_ids, codes)
    old_q, new_q = _qty_totals(sale.get("lineItems"), "immediateQty"), _qty_totals(lines, "immediateQty")
    effects = [
        _product_effect(ctx, pid, old_q.get(pid, 0), new_q.get(pid, 0), _MOVEMENT_SALE_CORRECTION, reason)
        for pid in set(old_q) | set(new_q)
    ]
    prior_snapshot: Row = {"revision": store._int_of(sale.get("revision")), "saleAt": str(sale.get("saleAt", ""))}
    prior_snapshot.update({"buyerName": sale.get("buyerName"), "buyerPhone": sale.get("buyerPhone")})
    prior_snapshot.update(
        {"buyerEmail": sale.get("buyerEmail"), "paymentMethodSnapshot": sale.get("paymentMethodSnapshot")}
    )
    prior_snapshot.update({"payments": store._payments_view(sale, store._int_of(sale.get("totalCents")))})
    prior_snapshot.update({"lineItems": sale.get("lineItems"), "totalCents": store._int_of(sale.get("totalCents"))})
    prior_snapshot.update({"editedByAccountId": ctx["actor"], "editedAt": now, "reason": reason})
    prior = [*(sale.get("priorRevisions", [])), prior_snapshot]
    updated_sale: Row = {**sale}
    updated_sale.update({"saleAt": sale_at, "paymentMethodSnapshot": snapshot, "payments": payments})
    updated_sale.update({"lineItems": lines, "totalCents": total})
    updated_sale.update(buyer)
    updated_sale.update({"revision": store._int_of(sale.get("revision")) + 1, "priorRevisions": prior})
    updated_sale.update({"version": expected_sale_version + 1, "updatedAt": now})
    event_version = store._require_non_neg_int(arguments.get("expectedEventVersion"), "expectedEventVersion")
    updates = {"productIds": sorted(set(event.get("productIds") or []) | {str(line["productId"]) for line in lines})}
    result: Row = store._sale_view(updated_sale)

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        _queue_versioned_put(unit, updated_sale, expected_sale_version)
        for effect in effects:
            _queue_effect(unit, bundle, effect, now)
        store._queue_event_fields_update(unit, bundle["pk"], ctx["event_id"], updates, event_version, now)
        return result, None

    return store._commit_write(arguments, caller_id, "correctShowAndSellSale", sale_id, queue)


def void_show_and_sell_sale(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Void a sale, restoring its immediate stock to the ledger."""
    bundle = _bundle(arguments, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "voidShowAndSellSale")) is not None:
        return dict(replay)
    event, now, ctx = _sale_write_parts(bundle, arguments, caller_id)
    sale_id = payment._clean_text(arguments, "saleId")
    expected_sale_version = store._require_non_neg_int(arguments.get("expectedSaleVersion"), "expectedSaleVersion")
    sale = _load_active_sale(bundle, sale_id, expected_sale_version)
    reason = sales_rules.validate_reason(arguments.get("reason"))
    old_q = _qty_totals(sale.get("lineItems"), "immediateQty")
    voided_sale: Row = {**sale}
    voided_sale.update({"status": sales_rules.SALE_STATUS_VOIDED, "voidedByAccountId": ctx["actor"], "voidedAt": now})
    voided_sale.update({"voidReason": reason, "version": expected_sale_version + 1, "updatedAt": now})
    effects = [_product_effect(ctx, pid, old_q.get(pid, 0), 0, _MOVEMENT_SALE_VOID, reason) for pid in set(old_q)]
    event_version = store._require_non_neg_int(arguments.get("expectedEventVersion"), "expectedEventVersion")
    result: Row = store._sale_view(voided_sale)

    def queue(unit: TransactUnitOfWork) -> Tuple[OptRow, None]:
        _queue_versioned_put(unit, voided_sale, expected_sale_version)
        for effect in effects:
            _queue_effect(unit, bundle, effect, now)
        store._queue_event_fields_update(unit, bundle["pk"], ctx["event_id"], {}, event_version, now)
        return result, None

    return store._commit_write(arguments, caller_id, "voidShowAndSellSale", sale_id, queue)
