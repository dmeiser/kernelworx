"""Atomic batch inventory writes: multi-product receipts and multi-product scout issues.

Built on the ``inventory_ledger_ops`` primitives (one-way dependency; the
``inventory_operations`` router imports this module). A receipt batch adds
received stock for up to ``MAX_RECEIPT_PRODUCTS`` products in ONE
TransactWriteItems call; a batch issue moves up to ``MAX_ISSUE_PRODUCTS``
products from the kernel balance into one scout's custody, all-or-nothing:
one line over its unassigned kernel balance rejects the ENTIRE batch. Both
are replay-guarded on their idempotency key (the stored result payload is the
positions list / the positions+custody pair), both record exactly one movement
row per product line, and both fetch the catalog names and the demand sums
ONCE so a batch never queries the ledger per line.
"""

import uuid
from typing import Any, Dict, List, Tuple

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import inventory as inventory_rules
    from domain.units import validate_idempotency_key
    from handlers import inventory_ledger_ops as ledger
    from handlers import unit_payment_ops as payment
    from storage.uow import TransactUnitOfWork
    from utils import errors
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import inventory as inventory_rules
    from ..domain.units import validate_idempotency_key
    from ..handlers import inventory_ledger_ops as ledger
    from ..handlers import unit_payment_ops as payment
    from ..storage.uow import TransactUnitOfWork
    from ..utils import errors

AppError, ErrorCode = errors.AppError, errors.ErrorCode


def _require_catalog_membership(names: Dict[str, str], validated: List[Tuple[str, int]]) -> None:
    """Every batch line must name a product the campaign's catalog actually carries."""
    for product_id, _ in validated:
        if product_id not in names:
            raise AppError(ErrorCode.INVALID_INPUT, f"Product {product_id} not found in catalog")


def _item_product_id(item: Any) -> str | None:
    """A raw batch item's trimmed product id when it is well formed; None otherwise.

    A malformed id is the batch validator's INVALID_INPUT to raise; this read
    only feeds the catalog pre-check, which must run BEFORE the balance rule
    so an unknown product answers INVALID_INPUT, never CONFLICT.
    """
    if not isinstance(item, dict) or not isinstance(item.get("productId"), str):
        return None
    return item["productId"].strip() or None


def _require_known_products(names: Dict[str, str], items: Any) -> None:
    """Refuse a batch naming a product the catalog does not carry, before any balance rule.

    Only well-formed product ids are checked here: a non-list ``items`` or a
    malformed id is left to ``validate_issue_batch``'s own INVALID_INPUT.
    """
    if not isinstance(items, list):
        return
    for item in items:
        product_id = _item_product_id(item)
        if product_id is not None and product_id not in names:
            raise AppError(ErrorCode.INVALID_INPUT, f"Product {product_id} not found in catalog")


def _unassigned_by_product(balances_by_pid: Dict[str, Dict[str, Any]], alloc: Dict[str, int]) -> Dict[str, int]:
    """Every product's unassigned kernel balance: sellable minus open assignments, clamped at zero."""
    return {
        product_id: max(
            0,
            ledger._int_of(balance.get("kernelPhysicalQty"))
            - ledger._int_of(balance.get("soldInPossessionQty"))
            - alloc.get(product_id, 0),
        )
        for product_id, balance in balances_by_pid.items()
    }


def _sums_for(
    product_id: str,
    alloc: Dict[str, int],
    owed: Dict[str, int],
    scout: Dict[str, int],
    unfulfilled: Dict[str, int],
    scout_delta: int = 0,
) -> Dict[str, int]:
    """The demand-sum slice one product line's position view needs (scout_delta for a custody move)."""
    return {
        "assigned": alloc.get(product_id, 0),
        "owed": owed.get(product_id, 0),
        "scout": scout.get(product_id, 0) + scout_delta,
        "unfulfilled": unfulfilled.get(product_id, 0),
    }


def _rewritten_position(
    balance: Dict[str, Any],
    product_id: str,
    name: str,
    delta: int,
    sums: Dict[str, int],
    now: str,
) -> Dict[str, Any]:
    """The position one ledger line rewrites: kernel physical +delta, version +1."""
    after = {
        **balance,
        "kernelPhysicalQty": ledger._int_of(balance.get("kernelPhysicalQty")) + delta,
        "version": ledger._int_of(balance.get("version")) + 1,
        "updatedAt": now,
    }
    position: Dict[str, Any] = ledger._position_from(product_id, name, after, sums)
    return position


def _issue_custody_view(
    ctx: Dict[str, Any],
    row: Dict[str, Any],
    pair: Tuple[str, str],
    product_id: str,
    name: str,
    quantity: int,
    seller: str | None,
    now: str,
) -> Dict[str, Any]:
    """The custody view one issue line rewrites: withScoutQty +qty, version +1."""
    profile_id, campaign_id = pair
    return {
        "unitCampaignId": ctx["ucId"],
        "profileId": profile_id,
        "sellerName": seller,
        "campaignId": campaign_id,
        "productId": product_id,
        "productName": name,
        "withScoutQty": ledger._int_of(row.get("withScoutQty")) + quantity,
        "version": ledger._int_of(row.get("version")) + 1,
        "updatedAt": now,
    }


def record_inventory_receipts(arguments: Dict[str, Any], caller_id: str) -> List[Dict[str, Any]]:
    """Record received stock for multiple products in one atomic, replay-guarded batch."""
    ctx = ledger._unit_context(arguments, caller_id)
    if (replay := ledger._check_replay(arguments, caller_id, "recordInventoryReceipts")) is not None:
        return list(replay["positions"])
    validated = inventory_rules.validate_receipt_batch(arguments.get("items"))
    reason = inventory_rules.validate_optional_reason(arguments.get("reason"))
    names = ledger._catalog_products(ctx["catalogId"])
    _require_catalog_membership(names, validated)
    alloc, owed, scout, unfulfilled = ledger._demand_sums(ctx)
    actor = payment._db_caller(caller_id)
    idem = validate_idempotency_key(arguments.get("idempotencyKey"))
    now = ledger._now_canonical()
    pk = ctx["pk"]

    def queue(unit: TransactUnitOfWork) -> Tuple[Dict[str, Any], None]:
        positions: List[Dict[str, Any]] = []
        for product_id, quantity in validated:
            balance = ledger._read_balance(pk, product_id)
            ledger._queue_balance(unit, pk, product_id, "kernelPhysicalQty", quantity, None, now)
            mid = str(uuid.uuid4())
            unit.put(
                ledger._ledger().table_name,
                ledger._movement_row(
                    ctx, mid, "RECEIPT", product_id, (quantity, 0, 0, 0), now, actor, idem, reason=reason
                ),
            )
            sums = _sums_for(product_id, alloc, owed, scout, unfulfilled)
            positions.append(
                _rewritten_position(balance, product_id, names.get(product_id, product_id), quantity, sums, now)
            )
        return {"positions": positions}, None

    result: Dict[str, Any] = ledger._commit_ledger_write(
        arguments, caller_id, "recordInventoryReceipts", ctx["ucId"], queue
    )
    return list(result["positions"])


def issue_stock_batch_to_scout(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Move multiple products from kernel stock into one scout's custody, all-or-nothing."""
    ctx = ledger._unit_context(arguments, caller_id)
    if (replay := ledger._check_replay(arguments, caller_id, "issueStockBatchToScout")) is not None:
        return dict(replay)
    profile_id, campaign_id = ledger._scout_pair(arguments)
    ledger._require_membership(ctx["unitId"], ctx["ucSk"], profile_id, campaign_id)
    reason = inventory_rules.validate_optional_reason(arguments.get("reason"))
    names = ledger._catalog_products(ctx["catalogId"])
    _require_known_products(names, arguments.get("items"))
    pk = ctx["pk"]
    # ONE strongly consistent read of every balance row beats N GetItems: the
    # fold gives each product's quantities AND its OCC version up front.
    balances_by_pid = ledger._fold_rows(ledger._prefix_rows(pk, ledger._BAL_PREFIX), ledger._BAL_PREFIX)
    alloc, owed, scout, unfulfilled = ledger._demand_sums(ctx)
    validated = inventory_rules.validate_issue_batch(
        arguments.get("items"), _unassigned_by_product(balances_by_pid, alloc)
    )
    actor = payment._db_caller(caller_id)
    idem = validate_idempotency_key(arguments.get("idempotencyKey"))
    now = ledger._now_canonical()
    pair = (profile_id, campaign_id)
    seller = ledger._seller_name(profile_id)

    def queue(unit: TransactUnitOfWork) -> Tuple[Dict[str, Any], None]:
        positions: List[Dict[str, Any]] = []
        custody: List[Dict[str, Any]] = []
        for product_id, quantity in validated:
            balance = balances_by_pid.get(product_id, {})
            sold = ledger._int_of(balance.get("soldInPossessionQty"))
            bal_version = ledger._int_of(balance.get("version"))
            row = ledger._read_custody(pk, profile_id, product_id)
            ledger._queue_custody(unit, pk, pair, product_id, quantity, None, now)
            ledger._queue_balance(
                unit, pk, product_id, "kernelPhysicalQty", -quantity, bal_version, now, min_after=sold
            )
            mid = str(uuid.uuid4())
            unit.put(
                ledger._ledger().table_name,
                ledger._movement_row(
                    ctx,
                    mid,
                    "SCOUT_ISSUE",
                    product_id,
                    (-quantity, 0, 0, quantity),
                    now,
                    actor,
                    idem,
                    profileId=profile_id,
                    reason=reason,
                ),
            )
            sums = _sums_for(product_id, alloc, owed, scout, unfulfilled, scout_delta=quantity)
            positions.append(
                _rewritten_position(balance, product_id, names.get(product_id, product_id), -quantity, sums, now)
            )
            custody.append(
                _issue_custody_view(
                    ctx, row, pair, product_id, names.get(product_id, product_id), quantity, seller, now
                )
            )
        return {"positions": positions, "custodyBalances": custody}, None

    result: Dict[str, Any] = ledger._commit_ledger_write(
        arguments, caller_id, "issueStockBatchToScout", f"{profile_id}#{campaign_id}", queue
    )
    return result
