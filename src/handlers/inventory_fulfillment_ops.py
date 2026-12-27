"""Inventory fulfillment mutations: scout returns and order-line fulfill/reverse (Show & Sell slice 3D).

Built on the ``inventory_ledger_ops`` primitives (one-way dependency; the
``inventory_operations`` router imports this module). A return is an
all-or-nothing batch; a fulfill or reversal locks the order row on its
fulfillmentVersion, so a race yields exactly one winner and CONFLICT losers.
"""

import uuid
from typing import Any, Dict, List, Tuple

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import inventory as inventory_rules
    from domain import orders as order_rules
    from domain.units import validate_idempotency_key
    from handlers import inventory_ledger_ops as ledger
    from handlers import unit_payment_ops as payment
    from storage.uow import TransactUnitOfWork
    from utils import errors
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import inventory as inventory_rules
    from ..domain import orders as order_rules
    from ..domain.units import validate_idempotency_key
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import unit_payment_ops as payment
    from ..storage.uow import TransactUnitOfWork
    from ..utils import errors

AppError, ErrorCode = errors.AppError, errors.ErrorCode

# The OrderFulfillment record's key order (built with dict(zip) so both the
# fulfillment and reversal records share one shape).
_ORDER_RECORD_KEYS = (
    "fulfillmentId",
    "lineItemId",
    "productId",
    "quantity",
    "source",
    "recordType",
    "reversalOfFulfillmentId",
    "occurredAt",
    "actorAccountId",
    "movementId",
)

# Membership row layout + the statuses a Scout return accepts (a removed scout
# may still return stock it holds). Mirrors unit_campaign_ops; the ledger module
# is not owned here, so the two constants are redefined locally.
_MEMBER_SK_SEP = "#MEMBER#"
_RETURNABLE_STATUSES = frozenset({"ACTIVE", "REMOVED"})


def _find_line(order: Dict[str, Any], line_id: str) -> Dict[str, Any]:
    for line in order.get("lineItems") or []:
        if str(line.get("lineItemId", "")) == line_id:
            found: Dict[str, Any] = line
            return found
    raise AppError(ErrorCode.NOT_FOUND, "Order line not found")


def _order_key(order: Dict[str, Any]) -> Dict[str, Any]:
    return {"campaignId": str(order.get("campaignId", "")), "orderId": str(order.get("orderId", ""))}


def _bump_line(lines: List[Dict[str, Any]], line_id: str, delta: int) -> None:
    for item in lines:
        if str(item.get("lineItemId", "")) == line_id:
            item["fulfilledQuantity"] = max(0, ledger._int_of(item.get("fulfilledQuantity")) + delta)


def _scout_custody(ctx: Dict[str, Any], profile_id: str) -> Dict[str, int]:
    rows = [
        row
        for row in ledger._prefix_rows(ctx["pk"], ledger._CUSTODY_PREFIX)
        if str(row.get("profileId", "")) == profile_id
    ]
    folded: Dict[str, int] = ledger._fold_qty(rows, "withScoutQty", ledger._CUSTODY_PREFIX)
    return folded


def _next_lines(order: Dict[str, Any], line_id: str, delta: int) -> List[Dict[str, Any]]:
    lines = [dict(item) for item in order.get("lineItems") or []]
    _bump_line(lines, line_id, delta)
    return lines


def _append_record(order: Dict[str, Any], record: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [*list(order.get("fulfillments") or []), record]


def _queue_fulfill_ledger(
    unit: TransactUnitOfWork,
    ctx: Dict[str, Any],
    product_id: str,
    quantity: int,
    source: str,
    now: str,
    bal_v: int,
    sold: int,
) -> Tuple[Tuple[int, int, int, int], str]:
    """Queue the source-specific balance write (none for COUNCIL_DIRECT); return (deltas, movement_type)."""
    if source == "KERNEL_STOCK":
        ledger._queue_balance(unit, ctx["pk"], product_id, "kernelPhysicalQty", -quantity, bal_v, now, min_after=sold)
        return (-quantity, 0, 0, 0), "ORDER_KERNEL_FULFILLMENT"
    return (0, 0, 0, 0), "ORDER_COUNCIL_FULFILLMENT"


def _queue_reversal_ledger(
    unit: TransactUnitOfWork,
    ctx: Dict[str, Any],
    pair: Tuple[str, str],
    product_id: str,
    quantity: int,
    source: str,
    now: str,
) -> Tuple[Tuple[int, int, int, int], str | None]:
    """Restore only the original fulfillment source (none for COUNCIL_DIRECT); return (deltas, profile_id)."""
    if source == "SCOUT_CUSTODY":
        ledger._queue_custody(unit, ctx["pk"], pair, product_id, quantity, None, now)
        return (0, 0, 0, quantity), pair[0]
    if source == "COUNCIL_DIRECT":
        return (0, 0, 0, 0), None
    ledger._queue_balance(unit, ctx["pk"], product_id, "kernelPhysicalQty", quantity, None, now)
    return (quantity, 0, 0, 0), None


def _require_return_membership(ctx: Dict[str, Any], profile_id: str) -> None:
    """A scout may return held stock while ACTIVE or REMOVED; the stored campaignId is not re-checked."""
    sk = f"{ctx['ucSk']}{_MEMBER_SK_SEP}{profile_id}"
    member = ledger._get_item(ledger.tables.units, {"pk": f"UNIT#{ctx['unitId']}", "sk": sk})
    if member is None or member.get("status") not in _RETURNABLE_STATUSES:
        raise AppError(ErrorCode.NOT_FOUND, "Scout is not a member of this unit campaign")


def return_stock_from_scout(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Return a scout's held stock to the kernel ledger; the batch is all-or-nothing."""
    ctx = ledger._unit_context(arguments, caller_id)
    if (replay := ledger._check_replay(arguments, caller_id, "returnStockFromScout")) is not None:
        return dict(replay)
    profile_id, campaign_id = ledger._scout_pair(arguments)
    _require_return_membership(ctx, profile_id)
    validated = inventory_rules.validate_return_batch(arguments.get("items"), _scout_custody(ctx, profile_id))
    actor = payment._db_caller(caller_id)
    idem = validate_idempotency_key(arguments.get("idempotencyKey"))
    now = ledger._now_canonical()
    pk = ctx["pk"]
    pair = (profile_id, campaign_id)
    reason = inventory_rules.validate_optional_reason(arguments.get("reason"))
    names = ledger._catalog_products(ctx["catalogId"])
    seller = ledger._seller_name(profile_id)
    alloc, owed, scout, unfulfilled = ledger._demand_sums(ctx)

    def queue(unit: TransactUnitOfWork) -> Tuple[Dict[str, Any], None]:
        positions: List[Dict[str, Any]] = []
        custody: List[Dict[str, Any]] = []
        for product_id, quantity, expected in validated:
            balance = ledger._read_balance(pk, product_id)
            row = ledger._read_custody(pk, profile_id, product_id)
            ledger._queue_custody(unit, pk, pair, product_id, -quantity, expected, now)
            ledger._queue_balance(unit, pk, product_id, "kernelPhysicalQty", quantity, None, now)
            mid = str(uuid.uuid4())
            deltas = (quantity, 0, 0, -quantity)
            unit.put(
                ledger._ledger().table_name,
                ledger._movement_row(
                    ctx, mid, "SCOUT_RETURN", product_id, deltas, now, actor, idem, profileId=profile_id, reason=reason
                ),
            )
            sums = {
                "assigned": alloc.get(product_id, 0),
                "owed": owed.get(product_id, 0),
                "scout": scout.get(product_id, 0) + deltas[3],
                "unfulfilled": unfulfilled.get(product_id, 0),
            }
            after_balance = {
                **balance,
                "kernelPhysicalQty": ledger._int_of(balance.get("kernelPhysicalQty")) + deltas[0],
                "soldInPossessionQty": ledger._int_of(balance.get("soldInPossessionQty")) + deltas[1],
                "councilOnOrderQty": ledger._int_of(balance.get("councilOnOrderQty")) + deltas[2],
                "version": ledger._int_of(balance.get("version")) + 1,
                "updatedAt": now,
            }
            positions.append(ledger._position_from(product_id, names.get(product_id, product_id), after_balance, sums))
            after = dict(row)
            after["withScoutQty"] = ledger._int_of(row.get("withScoutQty")) - quantity
            after["version"] = ledger._int_of(row.get("version")) + 1
            after["updatedAt"] = now
            after["campaignId"] = campaign_id
            pid = str(after.get("productId", ""))
            custody.append(
                {
                    "unitCampaignId": ctx["ucId"],
                    "profileId": str(after.get("profileId", "")),
                    "sellerName": seller,
                    "campaignId": str(after.get("campaignId", "")),
                    "productId": pid,
                    "productName": names.get(pid, pid),
                    "withScoutQty": ledger._int_of(after.get("withScoutQty")),
                    "version": ledger._int_of(after.get("version")),
                    "updatedAt": str(after.get("updatedAt", "")),
                }
            )
        return {"positions": positions, "custodyBalances": custody}, None

    result: Dict[str, Any] = ledger._commit_ledger_write(
        arguments, caller_id, "returnStockFromScout", f"{profile_id}#{campaign_id}", queue
    )
    return result


def fulfill_individual_order_line(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Consume stock for one order line and record the fulfillment; locks the order version."""
    ctx = ledger._unit_context(arguments, caller_id)
    if (replay := ledger._check_replay(arguments, caller_id, "fulfillIndividualOrderLine")) is not None:
        return dict(replay)
    order = ledger._get_order(payment._clean_text(arguments, "orderId"), ctx["ucId"])
    line = _find_line(order, payment._clean_text(arguments, "lineItemId"))
    product_id = str(line.get("productId", ""))
    balance = ledger._read_balance(ctx["pk"], product_id)
    sold = ledger._int_of(balance.get("soldInPossessionQty"))
    sellable = ledger._int_of(balance.get("kernelPhysicalQty")) - sold
    alloc, _, _, _ = ledger._demand_sums(ctx)
    unassigned = max(0, sellable - alloc.get(product_id, 0))
    bal_v = ledger._int_of(balance.get("version"))
    remaining = ledger._int_of(line.get("quantity")) - ledger._int_of(line.get("fulfilledQuantity"))
    quantity, source = inventory_rules.validate_fulfillment(
        quantity=arguments.get("quantity"),
        remaining_qty=remaining,
        source=arguments.get("source"),
        unassigned_kernel_qty=unassigned,
    )
    actor = payment._db_caller(caller_id)
    idem = validate_idempotency_key(arguments.get("idempotencyKey"))
    now = ledger._now_canonical()
    expected = ledger._require_non_neg_int(arguments.get("expectedFulfillmentVersion"), "expectedFulfillmentVersion")
    mid = str(uuid.uuid4())
    fid = str(uuid.uuid4())
    line_id = str(line.get("lineItemId", ""))
    lines = _next_lines(order, line_id, quantity)
    record = dict(
        zip(
            _ORDER_RECORD_KEYS,
            (fid, line_id, product_id, quantity, source, "FULFILLMENT", None, now, actor, mid),
        )
    )
    records = _append_record(order, record)
    seller = ledger._seller_name(str(order.get("profileId", "")))

    def queue(unit: TransactUnitOfWork) -> Tuple[Dict[str, Any], None]:
        ledger._queue_order_update(unit, _order_key(order), lines, records, expected)
        deltas, movement_type = _queue_fulfill_ledger(unit, ctx, product_id, quantity, source, now, bal_v, sold)
        unit.put(
            ledger._ledger().table_name,
            ledger._movement_row(
                ctx,
                mid,
                movement_type,
                product_id,
                deltas,
                now,
                actor,
                idem,
                orderId=payment._clean_text(arguments, "orderId"),
                fulfillmentId=fid,
            ),
        )
        updated = dict(order)
        updated.update({"lineItems": lines, "fulfillments": records})
        updated.update({"fulfillmentVersion": expected + 1, "updatedAt": now})
        view: Dict[str, Any] = order_rules.project_unit_order(updated, seller)
        return view, None

    result: Dict[str, Any] = ledger._commit_ledger_write(arguments, caller_id, "fulfillIndividualOrderLine", fid, queue)
    return result


def reverse_individual_order_fulfillment(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Return the stock one fulfillment consumed; at most one reversal per fulfillment."""
    ctx = ledger._unit_context(arguments, caller_id)
    if (replay := ledger._check_replay(arguments, caller_id, "reverseIndividualOrderFulfillment")) is not None:
        return dict(replay)
    order = ledger._get_order(payment._clean_text(arguments, "orderId"), ctx["ucId"])
    target, reason = inventory_rules.validate_fulfillment_reversal(
        fulfillments=order.get("fulfillments") or [],
        fulfillment_id=payment._clean_text(arguments, "fulfillmentId"),
        reason=arguments.get("reason"),
    )
    source = str(target.get("source", ""))
    quantity = ledger._int_of(target.get("quantity"))
    product_id = str(target.get("productId", ""))
    actor = payment._db_caller(caller_id)
    idem = validate_idempotency_key(arguments.get("idempotencyKey"))
    now = ledger._now_canonical()
    expected = ledger._require_non_neg_int(arguments.get("expectedFulfillmentVersion"), "expectedFulfillmentVersion")
    mid = str(uuid.uuid4())
    rid = str(uuid.uuid4())
    pair = (str(order.get("profileId", "")), str(order.get("campaignId", "")))
    if source == "SCOUT_CUSTODY":
        stored_campaign = str(ledger._read_custody(ctx["pk"], pair[0], product_id).get("campaignId", ""))
        if stored_campaign:
            pair = (pair[0], stored_campaign)
    line_id = str(target.get("lineItemId", ""))
    lines = _next_lines(order, line_id, -quantity)
    record = dict(
        zip(
            _ORDER_RECORD_KEYS,
            (
                rid,
                line_id,
                product_id,
                -quantity,
                source,
                "REVERSAL",
                str(target.get("fulfillmentId", "")),
                now,
                actor,
                mid,
            ),
        )
    )
    records = _append_record(order, record)
    seller = ledger._seller_name(str(order.get("profileId", "")))

    def queue(unit: TransactUnitOfWork) -> Tuple[Dict[str, Any], None]:
        deltas, movement_profile = _queue_reversal_ledger(unit, ctx, pair, product_id, quantity, source, now)
        ledger._queue_order_update(unit, _order_key(order), lines, records, expected)
        unit.put(
            ledger._ledger().table_name,
            ledger._movement_row(
                ctx,
                mid,
                "ORDER_FULFILLMENT_REVERSAL",
                product_id,
                deltas,
                now,
                actor,
                idem,
                reason=reason,
                profileId=movement_profile,
                orderId=payment._clean_text(arguments, "orderId"),
                fulfillmentId=rid,
            ),
        )
        updated = dict(order)
        updated.update({"lineItems": lines, "fulfillments": records})
        updated.update({"fulfillmentVersion": expected + 1, "updatedAt": now})
        view: Dict[str, Any] = order_rules.project_unit_order(updated, seller)
        return view, None

    result: Dict[str, Any] = ledger._commit_ledger_write(
        arguments, caller_id, "reverseIndividualOrderFulfillment", rid, queue
    )
    return result
