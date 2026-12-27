"""Show & Sell We Owe operations plus the sale/obligation view vocabulary.

Owns the We Owe write path (reserve / fulfill) and the row keys, views, and ledger
helpers the sales and finalization ops share. Tables resolve per call
(``store._ledger()``); every stored ``Decimal`` is coerced through ``store._int_of``
before a domain call or a GraphQL view. Policy lives in ``domain.show_and_sell_sales``.
"""

import uuid
from typing import Any, Dict, List, Optional, Tuple, cast

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import show_and_sell_sales as sales_rules
    from domain.units import validate_idempotency_key
    from handlers import inventory_ledger_ops as ledger
    from handlers import show_and_sell_store as store
    from handlers import unit_campaign_ops as campaign
    from handlers import unit_payment_ops as payment
    from storage.uow import TransactUnitOfWork
    from utils import errors
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import show_and_sell_sales as sales_rules
    from ..domain.units import validate_idempotency_key
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import show_and_sell_store as store
    from ..handlers import unit_campaign_ops as campaign
    from ..handlers import unit_payment_ops as payment
    from ..storage.uow import TransactUnitOfWork
    from ..utils import errors

AppError, ErrorCode = errors.AppError, errors.ErrorCode
Row = Dict[str, Any]
Rows = List[Dict[str, Any]]

# Row-key vocabulary of the show-and-sell ledger partitions this module owns.
_SALE_PREFIX = "SALE#"
_WE_OWE_PREFIX = "WE_OWE#"
_WE_OWE_LOOKUP_PREFIX = "WE_OWE_LOOKUP#"
_POINTER_SK = "POINTER"

# The fulfillment movement type and the Council-direct fallback reason.
_MOVEMENT_FULFILL = "WE_OWE_FULFILL"
_COUNCIL_REASON = "Council direct fulfillment"

# The obligation statuses the query filter accepts.
_STATUS_FILTERS = frozenset({"OPEN", "CLOSED"})

# Numeric fields coerced to plain ints for a GraphQL view / domain call.
_LINE_QTY_FIELDS = ("unitPriceCentsSnapshot", "immediateQty", "weOweQty", "subtotalCents")
_OBLIGATION_QTY_FIELDS: Tuple[str, ...] = ("unitPriceCentsSnapshot", "originalQty", "fulfilledQty", "cancelledQty")
_OBLIGATION_QTY_FIELDS += ("remainingQty", "reservedQty", "version")


def _sale_key(pk: str, event_id: str, sale_id: str) -> Row:
    """The base-table key of one ``SALE#<eventId>#<saleId>`` row."""
    return {"pk": pk, "sk": f"{_SALE_PREFIX}{event_id}#{sale_id}"}


def _we_owe_key(pk: str, we_owe_id: str) -> Row:
    """The base-table key of one ``WE_OWE#<weOweId>`` obligation row."""
    return {"pk": pk, "sk": f"{_WE_OWE_PREFIX}{we_owe_id}"}


def _we_owe_lookup_key(we_owe_id: str) -> Row:
    """The key of the ``WE_OWE_LOOKUP#<weOweId>/POINTER`` row locating an obligation."""
    return {"pk": f"{_WE_OWE_LOOKUP_PREFIX}{we_owe_id}", "sk": _POINTER_SK}


def _get_row(key: Row, what: str) -> Row:
    """A strongly consistent base-table read, or NOT_FOUND when the row is gone."""
    item = store._get_item(store._ledger(), key)
    if item is None:
        raise AppError(ErrorCode.NOT_FOUND, f"{what} not found")
    return cast(Row, item)


def _catalog_products_full(catalog_id: str) -> Dict[str, Row]:
    """The catalog's products in sale-validation shape, keyed by productId."""
    row = campaign._catalog_row(catalog_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    products: Dict[str, Row] = {}
    for product in row.get("products", []):
        pid = str(product.get("productId", ""))
        price = store._int_of(product.get("priceCents"))
        products[pid] = {"productId": pid, "productName": str(product.get("productName", "")), "priceCents": price}
        products[pid].update({"description": product.get("description"), "unitPriceCents": price})
        products[pid]["sortOrder"] = store._int_of(product.get("sortOrder"))
    return products


def _line_view(line: Row) -> Row:
    """The ShowAndSellSaleLine projection of one stored sale line."""
    view: Row = {**line}
    for field in _LINE_QTY_FIELDS:
        view[field] = store._int_of(line.get(field))
    return view


def _revision_view(rev: Row) -> Row:
    """The ShowAndSellSaleRevision projection of one stored correction."""
    view: Row = {**rev}
    view["revision"] = store._int_of(rev.get("revision"))
    view["totalCents"] = store._int_of(rev.get("totalCents"))
    view["lineItems"] = [_line_view(line) for line in rev.get("lineItems") or []]
    return view


def _sale_view(row: Row) -> Row:
    """The exact GraphQL ShowAndSellSale projection of one stored sale row."""
    view: Row = {**row}
    view.pop("pk", None)
    view.pop("sk", None)
    view["revision"] = store._int_of(row.get("revision"))
    view["totalCents"] = store._int_of(row.get("totalCents"))
    view["version"] = store._int_of(row.get("version"))
    view["lineItems"] = [_line_view(line) for line in row.get("lineItems") or []]
    view["priorRevisions"] = [_revision_view(rev) for rev in row.get("priorRevisions") or []]
    return view


def _fulfillment_view(entry: Row) -> Row:
    """The WeOweFulfillment projection of one stored fulfillment entry."""
    view: Row = {**entry}
    view["quantity"] = store._int_of(entry.get("quantity"))
    return view


def _we_owe_view(row: Row) -> Row:
    """The exact GraphQL WeOweObligation projection of one stored obligation."""
    view: Row = {**row}
    view.pop("pk", None)
    view.pop("sk", None)
    for field in _OBLIGATION_QTY_FIELDS:
        view[field] = store._int_of(row.get(field))
    view["uncoveredQty"] = max(0, view["remainingQty"] - view["reservedQty"])
    view["totalValueCents"] = view["originalQty"] * view["unitPriceCentsSnapshot"]
    view["fulfillments"] = [_fulfillment_view(entry) for entry in row.get("fulfillments") or []]
    return view


def _event_sales(pk: str, event_id: str) -> Rows:
    """Every sale recorded for one event, ordered by (saleAt, saleId)."""
    views = [_sale_view(row) for row in store._prefix_rows(pk, f"{_SALE_PREFIX}{event_id}#")]
    views.sort(key=lambda view: (view["saleAt"], view["saleId"]))
    return views


def _event_we_owes(pk: str, event_id: str) -> Rows:
    """Every obligation of one event, ordered by (createdAt, weOweId)."""
    rows = [row for row in store._prefix_rows(pk, _WE_OWE_PREFIX) if row.get("showAndSellId") == event_id]
    views = [_we_owe_view(row) for row in rows]
    views.sort(key=lambda view: (view["createdAt"], view["weOweId"]))
    return views


def _queue_dual_balance(
    unit: TransactUnitOfWork, pk: str, pid: str, phys: int, sip: int, expected: int, now: str
) -> None:
    """ONE UpdateItem on ``BAL#<pid>`` moving both balance attributes under one guard."""
    names: Dict[str, Any] = {"#phys": "kernelPhysicalQty", "#sip": "soldInPossessionQty", "#v": "version"}
    names["#updatedAt"] = "updatedAt"
    vals: Dict[str, Any] = {":zero": 0, ":one": 1, ":phys": phys, ":sip": sip, ":now": now}
    vals[":expectedVersion"] = expected
    parts: List[str] = [store._version_clause(expected)]
    if phys < 0:
        parts.append("#phys >= :physFloor")
        vals[":physFloor"] = -phys
    if sip < 0:
        parts.append("#sip >= :sipFloor")
        vals[":sipFloor"] = -sip
    expr = "SET #phys = if_not_exists(#phys, :zero) + :phys, #sip = if_not_exists(#sip, :zero) + :sip, "
    expr += "#v = if_not_exists(#v, :zero) + :one, #updatedAt = :now"
    table, key = store._ledger().table_name, {"pk": pk, "sk": store._bal_sk(pid)}
    unit.update(table, key, expr, condition=" AND ".join(parts), expr_names=names, expr_values=vals)


def _position_after(
    bundle: Row, pid: str, balance: Row, phys_delta: int, sip_delta: int, uncovered_delta: int, now: str
) -> Row:
    """The InventoryPosition after a queued balance write, from current demand sums."""
    alloc, owed, scout, unfulfilled = ledger._demand_sums(bundle)
    sums: Dict[str, int] = {
        "assigned": alloc.get(pid, 0),
        "owed": max(0, owed.get(pid, 0) + uncovered_delta),
        "scout": scout.get(pid, 0),
        "unfulfilled": unfulfilled.get(pid, 0),
    }
    changed = bool(phys_delta or sip_delta)
    after: Row = {**balance}
    after["kernelPhysicalQty"] = store._int_of(balance.get("kernelPhysicalQty")) + phys_delta
    after["soldInPossessionQty"] = store._int_of(balance.get("soldInPossessionQty")) + sip_delta
    after["version"] = store._int_of(balance.get("version")) + 1 if changed else store._int_of(balance.get("version"))
    after["updatedAt"] = now if changed else balance.get("updatedAt")
    return cast(Row, ledger._position_from(pid, ledger._require_product_name(bundle["catalogId"], pid), after, sums))


def _status_filter(raw: Any) -> Optional[str]:
    """The optional obligation-status filter: None, OPEN, or CLOSED; anything else is refused."""
    if raw is None:
        return None
    if raw in _STATUS_FILTERS:
        return str(raw)
    raise AppError(ErrorCode.INVALID_INPUT, "status must be OPEN or CLOSED")


def _obligation_bundle(arguments: Dict[str, Any], caller_id: str) -> Row:
    """The unit-admin context for one obligation, located through its lookup pointer."""
    we_owe_id = payment._clean_text(arguments, "weOweId")
    pointer = _get_row(_we_owe_lookup_key(we_owe_id), "We Owe obligation")
    return cast(Row, store._unit_campaign_context(str(pointer.get("unitCampaignId", "")), caller_id))


def _versioned_obligation(arguments: Dict[str, Any], stored: Row) -> Tuple[int, Row]:
    """The caller-read version (stale is CONFLICT) plus the int-normalized obligation."""
    expected_version = store._require_non_neg_int(arguments.get("expectedVersion"), "expectedVersion")
    if expected_version != store._int_of(stored.get("version")):
        raise AppError(ErrorCode.CONFLICT, "We Owe obligation version changed; re-read and retry")
    norm: Row = {**stored}
    for field in _OBLIGATION_QTY_FIELDS:
        norm[field] = store._int_of(stored.get(field))
    norm["uncoveredQty"] = max(0, norm["remainingQty"] - norm["reservedQty"])
    return expected_version, norm


def _reservation_row(stored: Row, plan: Row, expected_version: int, now: str) -> Row:
    """The obligation rewrite a reservation plan produces under the version guard."""
    updated: Row = {**stored, "reservedQty": int(plan["reservedQty"]), "uncoveredQty": int(plan["uncoveredQty"])}
    updated["version"] = expected_version + 1
    updated["updatedAt"] = now
    return updated


def _fulfillment_update(stored: Row, plan: Row, entry: Row, expected_version: int, now: str) -> Row:
    """The obligation rewrite a fulfillment plan produces, appending the fulfillment entry."""
    updated: Row = {**stored}
    for field in ("fulfilledQty", "remainingQty", "reservedQty", "uncoveredQty"):
        updated[field] = int(plan[field])
    updated["status"] = str(plan["status"])
    updated["closeReason"] = plan["closeReason"]
    updated["fulfillments"] = [*(stored.get("fulfillments") or []), entry]
    updated["version"] = expected_version + 1
    updated["updatedAt"] = now
    return updated


def _fulfillment_reason(note: Optional[str], source: Any) -> Optional[str]:
    """The movement's reason: a Council-direct delivery falls back to a canned note."""
    if source == sales_rules.WE_OWE_SOURCE_COUNCIL:
        return note or _COUNCIL_REASON
    return note


def _queue_obligation_put(unit: TransactUnitOfWork, updated: Row, expected_version: int) -> None:
    """Put the rewritten obligation row, refused when its version moved since the read."""
    cond = store._version_clause(expected_version)
    vals = {":expectedVersion": expected_version}
    unit.put(store._ledger().table_name, updated, condition=cond, expr_names={"#v": "version"}, expr_values=vals)


def unit_campaign_we_owe_obligations(arguments: Dict[str, Any], caller_id: str) -> Rows:
    """Every we-owe obligation on a unit campaign, optionally filtered by status."""
    bundle = store._unit_campaign_context(payment._clean_text(arguments, "unitCampaignId"), caller_id)
    status = _status_filter(arguments.get("status"))
    rows = store._prefix_rows(bundle["pk"], _WE_OWE_PREFIX)
    if status is not None:
        rows = [row for row in rows if row.get("status") == status]
    views = [_we_owe_view(row) for row in rows]
    views.sort(key=lambda view: (view["createdAt"], view["weOweId"]))
    return views


def set_we_owe_reservation(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Move an obligation's reserved kernel stock to a target, moving the ledger with it."""
    bundle = _obligation_bundle(arguments, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "setWeOweReservation")) is not None:
        return dict(replay)
    now, actor = store._now_canonical(), payment._db_caller(caller_id)
    idem = validate_idempotency_key(arguments.get("idempotencyKey"))
    we_owe_id = payment._clean_text(arguments, "weOweId")
    stored = _get_row(_we_owe_key(bundle["pk"], we_owe_id), "We Owe obligation")
    expected_version, norm = _versioned_obligation(arguments, stored)
    pid, eid = str(stored.get("productId", "")), str(stored.get("showAndSellId", ""))
    balance = ledger._read_balance(bundle["pk"], pid)
    bal_v = store._int_of(balance.get("version"))
    alloc, _, _, _ = ledger._demand_sums(bundle)
    sellable = store._int_of(balance.get("kernelPhysicalQty")) - store._int_of(balance.get("soldInPossessionQty"))
    unassigned = max(0, sellable - alloc.get(pid, 0))
    plan = sales_rules.plan_we_owe_reservation(norm, arguments.get("reservedQty"), unassigned)
    updated = _reservation_row(stored, plan, expected_version, now)
    delta = int(plan["soldInPossessionDelta"])
    uncovered_delta = int(plan["uncoveredQty"]) - int(norm["uncoveredQty"])
    mid = str(uuid.uuid4())
    mov = plan["movementType"]
    movement: Optional[Row] = None
    if mov is not None:
        tags: Dict[str, Any] = {"showAndSellId": eid, "weOweId": we_owe_id}
        movement = ledger._movement_row(bundle, mid, mov, pid, (0, delta, 0, 0), now, actor, idem, **tags)
    position = _position_after(bundle, pid, balance, 0, delta, uncovered_delta, now)
    result: Row = {"obligation": _we_owe_view(updated), "position": position}

    def queue(unit: TransactUnitOfWork) -> Tuple[Optional[Dict[str, Any]], None]:
        table = store._ledger().table_name
        _queue_obligation_put(unit, updated, expected_version)
        if movement is not None:
            _queue_dual_balance(unit, bundle["pk"], pid, 0, delta, bal_v, now)
            unit.put(table, movement)
        return result, None

    return store._commit_write(arguments, caller_id, "setWeOweReservation", we_owe_id, queue)


def fulfill_we_owe(arguments: Dict[str, Any], caller_id: str) -> Any:
    """Deliver stock against an obligation, from the event's reserve or Council directly."""
    bundle = _obligation_bundle(arguments, caller_id)
    if (replay := store._check_replay(arguments, caller_id, "fulfillWeOwe")) is not None:
        return dict(replay)
    now, actor = store._now_canonical(), payment._db_caller(caller_id)
    idem = validate_idempotency_key(arguments.get("idempotencyKey"))
    we_owe_id = payment._clean_text(arguments, "weOweId")
    stored = _get_row(_we_owe_key(bundle["pk"], we_owe_id), "We Owe obligation")
    expected_version, norm = _versioned_obligation(arguments, stored)
    note = sales_rules.validate_optional_note(arguments.get("note"))
    source = arguments.get("source")
    plan = sales_rules.plan_we_owe_fulfillment(norm, arguments.get("quantity"), source)
    pid, eid = str(stored.get("productId", "")), str(stored.get("showAndSellId", ""))
    phys, sip = int(plan["physicalDelta"]), int(plan["soldInPossessionDelta"])
    uncovered_delta = int(plan["uncoveredQty"]) - int(norm["uncoveredQty"])
    mid = str(uuid.uuid4())
    entry: Row = {"fulfillmentId": mid, "quantity": int(plan["fulfilledQty"]) - int(norm["fulfilledQty"])}
    entry.update({"source": source, "movementId": mid, "occurredAt": now, "actorAccountId": actor, "note": note})
    updated = _fulfillment_update(stored, plan, entry, expected_version, now)
    tags: Dict[str, Any] = {"showAndSellId": eid, "weOweId": we_owe_id, "reason": _fulfillment_reason(note, source)}
    movement = ledger._movement_row(bundle, mid, _MOVEMENT_FULFILL, pid, (phys, sip, 0, 0), now, actor, idem, **tags)
    balance = ledger._read_balance(bundle["pk"], pid)
    bal_v = store._int_of(balance.get("version"))
    position = _position_after(bundle, pid, balance, phys, sip, uncovered_delta, now)
    result: Row = {"obligation": _we_owe_view(updated), "position": position}

    def queue(unit: TransactUnitOfWork) -> Tuple[Optional[Dict[str, Any]], None]:
        table = store._ledger().table_name
        _queue_obligation_put(unit, updated, expected_version)
        if phys != 0 or sip != 0:
            _queue_dual_balance(unit, bundle["pk"], pid, phys, sip, bal_v, now)
        unit.put(table, movement)
        return result, None

    return store._commit_write(arguments, caller_id, "fulfillWeOwe", we_owe_id, queue)
