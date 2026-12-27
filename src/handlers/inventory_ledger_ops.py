"""Inventory ledger I/O primitives, folds, projections, and the write skeleton (Show & Sell slice 3D).

Ledger rows hang under ``UC#<unitId>#<ucUuid>``; CRITICAL: never bind the table at import — use ``_ledger()``.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, List, Tuple

from botocore.exceptions import ClientError

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from domain import inventory as inventory_rules
    from domain import units as unit_rules
    from handlers import unit_campaign_ops as campaign
    from handlers import unit_payment_ops as payment
    from storage import uow
    from storage.uow import TransactUnitOfWork
    from utils import dynamodb, errors, ids, order_keys, unit_auth
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import inventory as inventory_rules
    from ..domain import units as unit_rules
    from ..handlers import unit_campaign_ops as campaign
    from ..handlers import unit_payment_ops as payment
    from ..storage import uow
    from ..storage.uow import TransactUnitOfWork
    from ..utils import dynamodb, errors, ids, order_keys, unit_auth

tables = dynamodb.tables
AppError, ErrorCode = errors.AppError, errors.ErrorCode
ensure_campaign_id, ensure_profile_id = ids.ensure_campaign_id, ids.ensure_profile_id
require_unit_admin = unit_auth.require_unit_admin

_BAL_PREFIX, _CUSTODY_PREFIX = "BAL#", "CUSTODY#"
_ALLOC_PREFIX, _WE_OWE_PREFIX, _MOV_PREFIX = "ALLOC#", "WE_OWE#", "MOV#"
_ORDERS_GSI, _ORDER_ID_GSI = "unitCampaignId-orderSortKey-index", "orderId-index"
_BALANCE_SET = (
    "SET #attr = if_not_exists(#attr, :zero) + :delta, #v = if_not_exists(#v, :zero) + :one, #updatedAt = :now"
)
_CUSTODY_SET = (
    "SET withScoutQty = if_not_exists(withScoutQty, :zero) + :delta, #v = if_not_exists(#v, :zero) + :one, "
    "#updatedAt = :now, profileId = :profileId, campaignId = :campaignId, productId = :productId"
)
_ORDER_FULFILL_SET = "SET #li = :li, #v = if_not_exists(#v, :zero) + :one, #fu = :fu, #updatedAt = :now"
WriteQueue = Callable[
    [TransactUnitOfWork], Tuple[Dict[str, Any], Callable[[List[Dict[str, Any]], ClientError], None] | None]
]


def _ledger() -> Any:
    """Resolve the ledger table per call so moto mocks installed after import win."""
    return tables.unit_campaign_ledger


def _get_item(table: Any, key: Dict[str, Any]) -> Dict[str, Any] | None:
    item: Dict[str, Any] | None = table.get_item(Key=key, ConsistentRead=True).get("Item")
    return item


def _query_page(table: Any, kwargs: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any] | None]:
    response = table.query(**kwargs)
    return response.get("Items", []), response.get("LastEvaluatedKey")


def _prefix_rows(pk: str, prefix: str) -> List[Dict[str, Any]]:
    cond = "pk = :pk AND begins_with(sk, :prefix)"
    vals: Dict[str, Any] = {":pk": pk, ":prefix": prefix}
    rows: List[Dict[str, Any]] = []
    key: Dict[str, Any] | None = None
    while True:
        spec = {"KeyConditionExpression": cond, "ExpressionAttributeValues": vals, "ConsistentRead": True}
        if key is not None:
            spec["ExclusiveStartKey"] = key
        page, key = _query_page(_ledger(), spec)
        rows.extend(page)
        if key is None:
            return rows


def _gsi_first(table: Any, index: str, field: str, value: Any) -> Dict[str, Any] | None:
    spec: Dict[str, Any] = {"IndexName": index, "Limit": 1}
    spec.update({"KeyConditionExpression": f"{field} = :v", "ExpressionAttributeValues": {":v": value}})
    rows, _ = _query_page(table, spec)
    return rows[0] if rows else None


def _ledger_pk(unit_campaign_id: str) -> str:
    pk: str = inventory_rules.ledger_pk(unit_campaign_id)
    return pk


def _now_canonical() -> str:
    now: str = inventory_rules.canonical_utc_iso(datetime.now(timezone.utc))
    return now


def _read_balance(pk: str, product_id: str) -> Dict[str, Any]:
    return _get_item(_ledger(), {"pk": pk, "sk": f"{_BAL_PREFIX}{product_id}"}) or {}


def _read_custody(pk: str, profile_id: str, product_id: str) -> Dict[str, Any]:
    return _get_item(_ledger(), {"pk": pk, "sk": f"{_CUSTODY_PREFIX}{profile_id}#{product_id}"}) or {}


def _clean_optional(arguments: Dict[str, Any], name: str) -> str | None:
    value = arguments.get(name)
    return str(value).strip() if isinstance(value, str) and value.strip() else None


def _unit_context(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    unit_campaign_id = payment._clean_text(arguments, "unitCampaignId")
    unit_id, uc_sk = campaign._split_unit_campaign_id(unit_campaign_id)
    metadata = require_unit_admin(unit_id, caller_id)
    row = campaign._load_unit_campaign(unit_id, uc_sk)
    uc_id = str(row.get("unitCampaignId", ""))
    ident: Dict[str, Any] = {"ucId": uc_id, "catalogId": str(row.get("catalogId", "")), "unitId": unit_id}
    return {"pk": _ledger_pk(uc_id), "ucSk": uc_sk, "metadata": metadata, **ident}


def _require_membership(unit_id: str, uc_sk: str, profile_id: str, campaign_id: str) -> None:
    sk = f"{uc_sk}{campaign._MEMBER_SK_SEPARATOR}{profile_id}"
    member = _get_item(tables.units, {"pk": f"UNIT#{unit_id}", "sk": sk})
    if member is None or member.get("status") != campaign._ACTIVE_STATUS or member.get("campaignId") != campaign_id:
        raise AppError(ErrorCode.NOT_FOUND, "Scout is not a member of this unit campaign")


def _scout_pair(arguments: Dict[str, Any]) -> Tuple[str, str]:
    profile_id = ensure_profile_id(payment._clean_text(arguments, "profileId"))
    campaign_id = ensure_campaign_id(payment._clean_text(arguments, "campaignId"))
    assert profile_id is not None and campaign_id is not None  # pragma: no cover
    return profile_id, campaign_id


def _get_order(order_id: str, unit_campaign_id: str) -> Dict[str, Any]:
    parsed = order_keys.parse_order_id(order_id)
    if parsed is not None:
        item = _get_item(tables.orders, {"campaignId": ensure_campaign_id(parsed[0]), "orderId": order_id})
    else:
        hit = _gsi_first(tables.orders, _ORDER_ID_GSI, "orderId", order_id)
        item = _get_item(tables.orders, {"campaignId": hit["campaignId"], "orderId": hit["orderId"]}) if hit else None
    if item is None or item.get("unitCampaignId") != unit_campaign_id:
        raise AppError(ErrorCode.NOT_FOUND, "Order not found in this unit campaign")
    return item


def _seller_name(profile_id: str) -> str | None:
    row = _gsi_first(tables.profiles, "profileId-index", "profileId", profile_id)
    return str(row["sellerName"]) if row is not None and isinstance(row.get("sellerName"), str) else None


def _catalog_products(catalog_id: str) -> Dict[str, str]:
    row = campaign._catalog_row(catalog_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    return {str(p.get("productId", "")): str(p.get("productName", "")) for p in row.get("products", [])}


def _require_product_name(catalog_id: str, product_id: str) -> str:
    name = _catalog_products(catalog_id).get(product_id)
    if name is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Product {product_id} not found in catalog")
    return name


def _int_of(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    return int(value) if isinstance(value, (int, Decimal)) else 0


def _require_non_neg_int(raw: Any, name: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise AppError(ErrorCode.INVALID_INPUT, f"{name} must be a non-negative integer")
    return raw


def _fold_qty(rows: List[Dict[str, Any]], attr: str, prefix: str, subtract: str | None = None) -> Dict[str, int]:
    totals: Dict[str, int] = {}
    for row in rows:
        pid = str(row.get("productId", "")) or str(row.get("sk", ""))[len(prefix) :]
        if pid:
            qty = max(0, _int_of(row.get(attr)) - (_int_of(row.get(subtract)) if subtract else 0))
            totals[pid] = totals.get(pid, 0) + qty
    return totals


def _fold_rows(rows: List[Dict[str, Any]], prefix: str) -> Dict[str, Dict[str, Any]]:
    return {str(row.get("sk", ""))[len(prefix) :]: row for row in rows}


def _fold_line_gaps(rows: List[Dict[str, Any]], totals: Dict[str, int]) -> None:
    for row in rows:
        for line in row.get("lineItems") or []:
            pid = str(line.get("productId", ""))
            if pid:
                gap = max(0, _int_of(line.get("quantity")) - _int_of(line.get("fulfilledQuantity")))
                totals[pid] = totals.get(pid, 0) + gap


def _orders_query(
    unit_campaign_id: str, key: Dict[str, Any] | None, campaign_id: str | None = None, limit: int | None = None
) -> Dict[str, Any]:
    spec: Dict[str, Any] = {"IndexName": _ORDERS_GSI, "KeyConditionExpression": "unitCampaignId = :uc"}
    spec.update({"ScanIndexForward": False, "ExpressionAttributeValues": {":uc": unit_campaign_id}})
    if campaign_id is not None:
        spec["FilterExpression"] = "campaignId = :cid"
        spec["ExpressionAttributeValues"][":cid"] = campaign_id
    if limit is not None:
        spec["Limit"] = limit
    if key is not None:
        spec["ExclusiveStartKey"] = key
    return spec


def _unfulfilled_by_product(unit_campaign_id: str) -> Dict[str, int]:
    totals: Dict[str, int] = {}
    key: Dict[str, Any] | None = None
    while True:
        rows, key = _query_page(tables.orders, _orders_query(unit_campaign_id, key))
        _fold_line_gaps(rows, totals)
        if key is None:
            break
    return totals


def _demand_sums(ctx: Dict[str, Any]) -> Tuple[Dict[str, int], Dict[str, int], Dict[str, int], Dict[str, int]]:
    alloc = _fold_qty(_prefix_rows(ctx["pk"], _ALLOC_PREFIX), "remainingQty", _ALLOC_PREFIX)
    owed = _fold_qty(_prefix_rows(ctx["pk"], _WE_OWE_PREFIX), "remainingQty", _WE_OWE_PREFIX, subtract="reservedQty")
    scout = _fold_qty(_prefix_rows(ctx["pk"], _CUSTODY_PREFIX), "withScoutQty", _CUSTODY_PREFIX)
    return alloc, owed, scout, _unfulfilled_by_product(ctx["ucId"])


def _position_from(pid: str, name: str, balance: Dict[str, Any], sums: Dict[str, int]) -> Dict[str, Any]:
    position: Dict[str, Any] = inventory_rules.compute_inventory_position(
        product_id=pid,
        product_name=name,
        kernel_physical_qty=_int_of(balance.get("kernelPhysicalQty")),
        sold_in_possession_qty=_int_of(balance.get("soldInPossessionQty")),
        council_on_order_qty=_int_of(balance.get("councilOnOrderQty")),
        assigned_open_qty=sums.get("assigned", 0),
        with_scout_qty=sums.get("scout", 0),
        unfulfilled_individual_qty=sums.get("unfulfilled", 0),
        uncovered_we_owe_qty=sums.get("owed", 0),
        version=_int_of(balance.get("version")),
        updated_at=_clean_optional(balance, "updatedAt"),
    )
    return position


def _position_view(
    ctx: Dict[str, Any], pid: str, balance: Dict[str, Any], deltas: Tuple[int, int, int, int], now: str
) -> Dict[str, Any]:
    name = _require_product_name(ctx["catalogId"], pid)
    a, o, s, u = _demand_sums(ctx)
    sums = {
        "assigned": a.get(pid, 0),
        "owed": o.get(pid, 0),
        "scout": s.get(pid, 0) + deltas[3],
        "unfulfilled": u.get(pid, 0),
    }
    after = {
        **balance,
        "kernelPhysicalQty": _int_of(balance.get("kernelPhysicalQty")) + deltas[0],
        "soldInPossessionQty": _int_of(balance.get("soldInPossessionQty")) + deltas[1],
        "councilOnOrderQty": _int_of(balance.get("councilOnOrderQty")) + deltas[2],
        "version": _int_of(balance.get("version")) + 1,
        "updatedAt": now,
    }
    return _position_from(pid, name, after, sums)


def _custody_view(ctx: Dict[str, Any], row: Dict[str, Any], names: Dict[str, str]) -> Dict[str, Any]:
    pid, profile_id = str(row.get("productId", "")), str(row.get("profileId", ""))
    return {
        "unitCampaignId": ctx["ucId"],
        "profileId": profile_id,
        "sellerName": _seller_name(profile_id),
        "campaignId": str(row.get("campaignId", "")),
        "productId": pid,
        "productName": names.get(pid, pid),
        "withScoutQty": _int_of(row.get("withScoutQty")),
        "version": _int_of(row.get("version")),
        "updatedAt": str(row.get("updatedAt", "")),
    }


def _unassigned_kernel(ctx: Dict[str, Any], product_id: str) -> Tuple[int, Dict[str, Any]]:
    balance = _read_balance(ctx["pk"], product_id)
    sellable = _int_of(balance.get("kernelPhysicalQty")) - _int_of(balance.get("soldInPossessionQty"))
    alloc = _fold_qty(_prefix_rows(ctx["pk"], _ALLOC_PREFIX), "remainingQty", _ALLOC_PREFIX)
    return max(0, sellable - alloc.get(product_id, 0)), balance


def _movement_row(
    ctx: Dict[str, Any],
    movement_id: str,
    movement_type: str,
    product_id: str,
    deltas: Tuple[int, int, int, int],
    occurred_at: str,
    actor: str,
    idem_key: str,
    **tags: str | None,
) -> Dict[str, Any]:
    """One append-only movement row; deltas are (physical, sold, council, custody)."""
    sk = f"{_MOV_PREFIX}{occurred_at}#{movement_id}"
    base: Dict[str, Any] = {"pk": ctx["pk"], "sk": sk, "movementId": movement_id, "unitCampaignId": ctx["ucId"]}
    ident: Dict[str, Any] = {"productId": product_id, "movementType": movement_type, "occurredAt": occurred_at}
    who: Dict[str, Any] = {"actorAccountId": actor, "idempotencyKey": idem_key}
    keyed = dict(zip(("physicalDelta", "soldInPossessionDelta", "councilOnOrderDelta", "custodyDelta"), deltas))
    return {**base, **ident, **who, **keyed, **{k: v for k, v in tags.items() if v is not None}}


def _replay_common(arguments: Dict[str, Any], caller_id: str, operation: str) -> Dict[str, Any]:
    return {
        "actor_id": payment._db_caller(caller_id),
        "operation": operation,
        "scope": unit_rules.validate_idempotency_key(arguments.get("idempotencyKey")),
        "request_fingerprint": uow.compute_request_fingerprint(arguments),
    }


def _check_replay(arguments: Dict[str, Any], caller_id: str, operation: str) -> Dict[str, Any] | None:
    replay: Dict[str, Any] | None = uow.check_idempotency_replay(
        _ledger(), **_replay_common(arguments, caller_id, operation)
    )
    return replay


def _commit_ledger_write(
    arguments: Dict[str, Any], caller_id: str, operation: str, result_id: str, queue: WriteQueue
) -> Any:
    common = _replay_common(arguments, caller_id, operation)
    unit = TransactUnitOfWork()
    view, hook = queue(unit)
    unit.add_idempotency_marker(_ledger().table_name, result_id=result_id, result_payload=view, **common)
    unit.commit(on_cancellation=hook)
    return view


def _ledger_condition(
    floor_expr: str, delta: int, min_after: int, expected: int | None, names: Dict[str, Any], vals: Dict[str, Any]
) -> str | None:
    parts: List[str] = []
    if delta < 0:
        parts.append(f"{floor_expr} >= :floor")
        vals[":floor"] = min_after + (-delta)
    if expected is not None:
        cond, cond_names, cond_vals = uow.version_condition(expected)
        cond = f"(attribute_not_exists(#v) OR {cond})" if expected == 0 else cond
        parts.append(cond)
        names.update(cond_names)
        vals.update(cond_vals)
    return " AND ".join(parts) or None


def _queue_balance(
    unit: TransactUnitOfWork,
    pk: str,
    pid: str,
    attr: str,
    delta: int,
    expected: int | None,
    now: str,
    min_after: int = 0,
) -> None:
    names: Dict[str, Any] = {"#attr": attr, "#v": "version", "#updatedAt": "updatedAt"}
    vals: Dict[str, Any] = {":zero": 0, ":one": 1, ":delta": delta, ":now": now}
    cond = _ledger_condition("#attr", delta, min_after, expected, names, vals)
    key = {"pk": pk, "sk": f"{_BAL_PREFIX}{pid}"}
    unit.update(_ledger().table_name, key, _BALANCE_SET, condition=cond, expr_names=names, expr_values=vals)


def _queue_custody(
    unit: TransactUnitOfWork, pk: str, pair: Tuple[str, str], pid: str, delta: int, expected: int | None, now: str
) -> None:
    profile_id, campaign_id = pair
    names: Dict[str, Any] = {"#v": "version", "#updatedAt": "updatedAt"}
    vals: Dict[str, Any] = {":zero": 0, ":one": 1, ":delta": delta, ":now": now}
    vals.update({":profileId": profile_id, ":campaignId": campaign_id, ":productId": pid})
    cond = _ledger_condition("withScoutQty", delta, 0, expected, names, vals)
    key = {"pk": pk, "sk": f"{_CUSTODY_PREFIX}{profile_id}#{pid}"}
    unit.update(_ledger().table_name, key, _CUSTODY_SET, condition=cond, expr_names=names, expr_values=vals)


def _queue_order_update(
    unit: TransactUnitOfWork,
    key: Dict[str, Any],
    lines: List[Dict[str, Any]],
    records: List[Dict[str, Any]],
    expected: int,
) -> None:
    cond, names, vals = uow.version_condition(expected, attr_name="fulfillmentVersion")
    if expected == 0:
        cond = f"(attribute_not_exists(#v) OR {cond})"
    names.update({"#li": "lineItems", "#fu": "fulfillments", "#updatedAt": "updatedAt"})
    vals.update({":li": lines, ":fu": records, ":zero": 0, ":one": 1, ":now": _now_canonical()})
    unit.update(tables.orders.table_name, key, _ORDER_FULFILL_SET, condition=cond, expr_names=names, expr_values=vals)
