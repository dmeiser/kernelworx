"""Inventory operations router: queries, balance mutations, and field dispatch (Show & Sell slice 3D).

The inventory-operations Lambda serves the unit-campaign inventory surface:
three reads (the campaign snapshot, the movement history, the PII-redacted
order list) and nine replay-guarded mutations. The ledger primitives live in
``inventory_ledger_ops``; the three fulfillment mutations live in
``inventory_fulfillment_ops`` and the two atomic batch mutations in
``inventory_batch_ops``, both delegated here. This module's dependency chain
is one-way: operations -> fulfillment/batch -> ledger.
"""

import uuid
from typing import Any, Callable, Dict, Optional, Tuple

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import inventory as inventory_rules
    from domain import orders as order_rules
    from domain.units import validate_idempotency_key
    from handlers import inventory_batch_ops as batch_ops
    from handlers import inventory_fulfillment_ops as fulfillment
    from handlers import inventory_ledger_ops as ledger
    from handlers import unit_payment_ops as payment
    from storage.uow import TransactUnitOfWork
    from utils import appsync_types, dynamodb, errors, ids
    from utils.handlers import lambda_handler as with_error_handling
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import inventory as inventory_rules
    from ..domain import orders as order_rules
    from ..domain.units import validate_idempotency_key
    from ..handlers import inventory_batch_ops as batch_ops
    from ..handlers import inventory_fulfillment_ops as fulfillment
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import unit_payment_ops as payment
    from ..storage.uow import TransactUnitOfWork
    from ..utils import appsync_types, dynamodb, errors, ids
    from ..utils.handlers import lambda_handler as with_error_handling

get_caller_id, tables = appsync_types.get_caller_id, dynamodb.tables
AppError, ErrorCode = errors.AppError, errors.ErrorCode
ensure_campaign_id, ensure_profile_id = ids.ensure_campaign_id, ids.ensure_profile_id

# The three read fields take their arguments directly; the nine mutations
# unwrap them from a nested ``input`` object.
_QUERY_FIELDS = frozenset({"unitCampaignInventory", "inventoryMovements", "unitScoutCampaignOrders"})


def _movement_range(pk: str, start: Optional[str], end: Optional[str]) -> Tuple[str, Dict[str, Any]]:
    """The MOV# BETWEEN key range for a movement page, narrowed by an optional date window."""
    lo = f"{ledger._MOV_PREFIX}{start}" if start is not None else ledger._MOV_PREFIX
    hi = f"{ledger._MOV_PREFIX}{end}" if end is not None else f"{ledger._MOV_PREFIX}\uffff"
    return "pk = :pk AND sk BETWEEN :lo AND :hi", {":pk": pk, ":lo": lo, ":hi": hi}


def _normalized_filter(field: str, wanted: Any) -> str:
    """Normalize a filter value; profileId matches raw or PROFILE#-prefixed callers."""
    if field == "profileId":
        return str(ensure_profile_id(str(wanted)))
    return str(wanted)


def _before_end(row: Dict[str, Any], end: Optional[str]) -> bool:
    """True when no exclusive upper bound is set or the movement occurred strictly before it."""
    return end is None or str(row.get("occurredAt", "")) < end


def _movement_matches(row: Dict[str, Any], arguments: Dict[str, Any], end: Optional[str]) -> bool:
    """True when a movement row passes the date bound and product/type/profile filters."""
    if not _before_end(row, end):
        return False
    for field in ("productId", "movementType", "profileId"):
        wanted = arguments.get(field)
        if wanted is not None and str(row.get(field, "")) != _normalized_filter(field, wanted):
            return False
    return True


def _movement_spec(cond: str, vals: Dict[str, Any], remaining: int, key: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """One DynamoDB page query spec for movement history, newest first."""
    spec: Dict[str, Any] = {
        "KeyConditionExpression": cond,
        "ExpressionAttributeValues": vals,
        "Limit": remaining,
        "ScanIndexForward": False,
    }
    if key is not None:
        spec["ExclusiveStartKey"] = key
    return spec


def _movement_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """A movement row as its GraphQL view without DynamoDB key attributes."""
    return {key: value for key, value in row.items() if key not in ("pk", "sk")}


def _snapshot_view(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """The campaign's full inventory snapshot: every catalog position plus every custody balance."""
    names = ledger._catalog_products(ctx["catalogId"])
    bal = ledger._fold_rows(ledger._prefix_rows(ctx["pk"], ledger._BAL_PREFIX), ledger._BAL_PREFIX)
    a, o, s, u = ledger._demand_sums(ctx)
    positions = [
        ledger._position_from(
            pid,
            name,
            bal.get(pid, {}),
            {"assigned": a.get(pid, 0), "owed": o.get(pid, 0), "scout": s.get(pid, 0), "unfulfilled": u.get(pid, 0)},
        )
        for pid, name in names.items()
    ]
    custody = [ledger._custody_view(ctx, row, names) for row in ledger._prefix_rows(ctx["pk"], ledger._CUSTODY_PREFIX)]
    return {
        "unitCampaignId": ctx["ucId"],
        "unitId": ctx["unitId"],
        "councilNeedBasis": str(ctx["metadata"].get("councilNeedBasis", "")),
        "positions": positions,
        "scoutCustody": custody,
    }


def _collect_movements(
    cond: str,
    vals: Dict[str, Any],
    arguments: Dict[str, Any],
    end: Optional[str],
    limit: int,
    key: Optional[Dict[str, Any]],
) -> Tuple[list[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Collect up to limit matching movement rows across DynamoDB pages."""
    items: list[Dict[str, Any]] = []
    last: Optional[Dict[str, Any]] = key
    while len(items) < limit:
        rows, last = ledger._query_page(ledger._ledger(), _movement_spec(cond, vals, limit - len(items), last))
        items.extend(_movement_view(row) for row in rows if _movement_matches(row, arguments, end))
        if last is None:
            break
    return items, last


def _balance_mutation(
    arguments: Dict[str, Any],
    caller_id: str,
    ctx: Dict[str, Any],
    operation: str,
    attr: str,
    delta: int,
    reason: Optional[str],
    movement_type: str,
    min_after: int = 0,
) -> Dict[str, Any]:
    """The shared balance-write skeleton: one movement row plus the balance delta, replay-guarded."""
    db_caller = payment._db_caller(caller_id)
    now = ledger._now_canonical()
    mid = str(uuid.uuid4())
    idem = validate_idempotency_key(arguments.get("idempotencyKey"))
    product_id = payment._clean_text(arguments, "productId")
    pk = ctx["pk"]
    expected = arguments.get("expectedVersion")

    def queue(unit: TransactUnitOfWork) -> Tuple[Dict[str, Any], None]:
        balance = ledger._read_balance(pk, product_id)
        deltas = (delta, 0, 0, 0) if attr == "kernelPhysicalQty" else (0, 0, delta, 0)
        ledger._queue_balance(unit, pk, product_id, attr, delta, expected, now, min_after=min_after)
        unit.put(
            ledger._ledger().table_name,
            ledger._movement_row(ctx, mid, movement_type, product_id, deltas, now, db_caller, idem, reason=reason),
        )
        view: Dict[str, Any] = ledger._position_view(ctx, product_id, balance, deltas, now)
        return view, None

    result: Dict[str, Any] = ledger._commit_ledger_write(arguments, caller_id, operation, product_id, queue)
    return result


def record_inventory_receipt(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Record received stock into the kernel balance."""
    ctx = ledger._unit_context(arguments, caller_id)
    if (replay := ledger._check_replay(arguments, caller_id, "recordInventoryReceipt")) is not None:
        return dict(replay)
    qty: int = inventory_rules.validate_receipt_qty(arguments.get("quantity"))
    reason = inventory_rules.validate_optional_reason(arguments.get("reason"))
    return _balance_mutation(
        arguments, caller_id, ctx, "recordInventoryReceipt", "kernelPhysicalQty", qty, reason, "RECEIPT"
    )


def adjust_inventory(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Apply a signed kernel-stock correction under optional position-version OCC."""
    ctx = ledger._unit_context(arguments, caller_id)
    if (replay := ledger._check_replay(arguments, caller_id, "adjustInventory")) is not None:
        return dict(replay)
    product_id = payment._clean_text(arguments, "productId")
    balance = ledger._read_balance(ctx["pk"], product_id)
    current = ledger._int_of(balance.get("kernelPhysicalQty"))
    sold = ledger._int_of(balance.get("soldInPossessionQty"))
    new_physical, reason = inventory_rules.validate_stock_adjustment(
        current_physical=current,
        sold_in_possession=sold,
        quantity_delta=arguments.get("quantityDelta"),
        reason=arguments.get("reason"),
    )
    return _balance_mutation(
        arguments,
        caller_id,
        ctx,
        "adjustInventory",
        "kernelPhysicalQty",
        new_physical - current,
        reason,
        "ADJUSTMENT",
        min_after=sold,
    )


def adjust_council_on_order(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Apply a signed correction to the council on-order quantity."""
    ctx = ledger._unit_context(arguments, caller_id)
    if (replay := ledger._check_replay(arguments, caller_id, "adjustCouncilOnOrder")) is not None:
        return dict(replay)
    product_id = payment._clean_text(arguments, "productId")
    current = ledger._int_of(ledger._read_balance(ctx["pk"], product_id).get("councilOnOrderQty"))
    new_on_order, reason = inventory_rules.validate_council_on_order_adjustment(
        current_on_order=current, quantity_delta=arguments.get("quantityDelta"), reason=arguments.get("reason")
    )
    return _balance_mutation(
        arguments,
        caller_id,
        ctx,
        "adjustCouncilOnOrder",
        "councilOnOrderQty",
        new_on_order - current,
        reason,
        "COUNCIL_ON_ORDER_ADJUSTMENT",
    )


def issue_stock_to_scout(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Move stock from the kernel balance into a scout's custody; returns the updated custody balance."""
    ctx = ledger._unit_context(arguments, caller_id)
    if (replay := ledger._check_replay(arguments, caller_id, "issueStockToScout")) is not None:
        return dict(replay)
    profile_id, campaign_id = ledger._scout_pair(arguments)
    ledger._require_membership(ctx["unitId"], ctx["ucSk"], profile_id, campaign_id)
    product_id = payment._clean_text(arguments, "productId")
    ledger._require_product_name(ctx["catalogId"], product_id)
    unassigned, balance = ledger._unassigned_kernel(ctx, product_id)
    qty: int = inventory_rules.validate_issue_to_scout(
        quantity=arguments.get("quantity"), unassigned_kernel_qty=unassigned
    )
    reason = inventory_rules.validate_optional_reason(arguments.get("reason"))
    actor = payment._db_caller(caller_id)
    idem = validate_idempotency_key(arguments.get("idempotencyKey"))
    now = ledger._now_canonical()
    mid = str(uuid.uuid4())
    pk = ctx["pk"]
    sold = ledger._int_of(balance.get("soldInPossessionQty"))
    bal_version = ledger._int_of(balance.get("version"))
    pair = (profile_id, campaign_id)
    names = ledger._catalog_products(ctx["catalogId"])

    def queue(unit: TransactUnitOfWork) -> Tuple[Dict[str, Any], None]:
        row = ledger._read_custody(pk, profile_id, product_id)
        ledger._queue_custody(unit, pk, pair, product_id, qty, None, now)
        ledger._queue_balance(unit, pk, product_id, "kernelPhysicalQty", -qty, bal_version, now, min_after=sold)
        unit.put(
            ledger._ledger().table_name,
            ledger._movement_row(
                ctx,
                mid,
                "SCOUT_ISSUE",
                product_id,
                (-qty, 0, 0, qty),
                now,
                actor,
                idem,
                profileId=profile_id,
                reason=reason,
            ),
        )
        after = dict(row)
        after.update({"profileId": profile_id, "campaignId": campaign_id, "productId": product_id})
        after["withScoutQty"] = ledger._int_of(row.get("withScoutQty")) + qty
        after["version"] = ledger._int_of(row.get("version")) + 1
        after["updatedAt"] = now
        view: Dict[str, Any] = ledger._custody_view(ctx, after, names)
        return view, None

    result: Dict[str, Any] = ledger._commit_ledger_write(
        arguments, caller_id, "issueStockToScout", f"{profile_id}#{product_id}", queue
    )
    return result


def unit_campaign_inventory(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The campaign's full inventory snapshot: every catalog position plus every custody balance."""
    ctx = ledger._unit_context(arguments, caller_id)
    return _snapshot_view(ctx)


def inventory_movements(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The campaign's movement history, newest first, filtered and paginated."""
    ctx = ledger._unit_context(arguments, caller_id)
    start, end = inventory_rules.validate_movement_date_range(arguments.get("startAt"), arguments.get("endAt"))
    limit: int = inventory_rules.validate_page_limit(arguments.get("limit"))
    key = inventory_rules.decode_cursor(ctx["ucId"], arguments.get("nextToken"))
    cond, vals = _movement_range(ctx["pk"], start, end)
    items, last = _collect_movements(cond, vals, arguments, end, limit, key)
    token = inventory_rules.encode_cursor(ctx["ucId"], last) if last else None
    return {"items": items, "nextToken": token}


def _collect_orders(
    unit_campaign_id: str, campaign_id: Optional[str], limit: int, key: Optional[Dict[str, Any]]
) -> Tuple[list[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Collect up to limit projected unit orders across DynamoDB pages."""
    items: list[Dict[str, Any]] = []
    last: Optional[Dict[str, Any]] = key
    while len(items) < limit:
        rows, last = ledger._query_page(
            tables.orders, ledger._orders_query(unit_campaign_id, last, campaign_id, limit - len(items))
        )
        items.extend(
            order_rules.project_unit_order(row, ledger._seller_name(str(row.get("profileId", "")))) for row in rows
        )
        if last is None:
            break
    return items, last


def unit_scout_campaign_orders(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The PII-redacted order list of one seller campaign inside the unit campaign."""
    ctx = ledger._unit_context(arguments, caller_id)
    campaign_id = ensure_campaign_id(ledger._clean_optional(arguments, "campaignId"))
    limit: int = inventory_rules.validate_page_limit(arguments.get("limit"))
    key = inventory_rules.decode_cursor(ctx["ucId"], arguments.get("nextToken"))
    items, last = _collect_orders(ctx["ucId"], campaign_id, limit, key)
    token = inventory_rules.encode_cursor(ctx["ucId"], last) if last else None
    return {"items": items, "nextToken": token}


def _resolve_arguments(field: str, event: Dict[str, Any]) -> Dict[str, Any]:
    """The mutation's unwrapped ``input``, or the query's direct top-level arguments."""
    raw: Dict[str, Any] = event.get("arguments") or {}
    if field in _QUERY_FIELDS:
        return raw
    if not isinstance(wrapped := raw.get("input"), dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Missing input")
    return wrapped


_FIELD_HANDLERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    "unitCampaignInventory": unit_campaign_inventory,
    "inventoryMovements": inventory_movements,
    "unitScoutCampaignOrders": unit_scout_campaign_orders,
    "recordInventoryReceipt": record_inventory_receipt,
    "recordInventoryReceipts": batch_ops.record_inventory_receipts,
    "adjustInventory": adjust_inventory,
    "adjustCouncilOnOrder": adjust_council_on_order,
    "issueStockToScout": issue_stock_to_scout,
    "issueStockBatchToScout": batch_ops.issue_stock_batch_to_scout,
    "returnStockFromScout": fulfillment.return_stock_from_scout,
    "fulfillIndividualOrderLine": fulfillment.fulfill_individual_order_line,
    "reverseIndividualOrderFulfillment": fulfillment.reverse_individual_order_fulfillment,
}


@with_error_handling  # type: ignore[untyped-decorator]
def lambda_handler(event: Dict[str, Any], context: Any) -> Any:
    """Route one inventory field, enforcing a signed-in caller."""
    caller_id = get_caller_id(event)
    if caller_id is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "You must be signed in to use inventory operations")
    field = str(event.get("info", {}).get("fieldName", ""))
    if (handler := _FIELD_HANDLERS.get(field)) is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Unsupported operation: {field}")
    return handler(_resolve_arguments(field, event), caller_id)
