"""Order-write Lambda handlers (Show & Sell slice 3E): authz, validation, custody draws; one transaction per write."""

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

try:  # pragma: no cover
    from domain import inventory, orders, units
    from storage.uow import TransactUnitOfWork, check_idempotency_replay, compute_request_fingerprint
    from utils import appsync_types, auth, dynamodb, errors, ids, order_keys
    from utils.handlers import lambda_handler as with_error_handling
    from utils.payment_methods import RESERVED_NAMES
except ModuleNotFoundError:  # pragma: no cover
    from ..domain import inventory, orders, units
    from ..storage.uow import TransactUnitOfWork, check_idempotency_replay, compute_request_fingerprint
    from ..utils import appsync_types, auth, dynamodb, errors, ids, order_keys
    from ..utils.handlers import lambda_handler as with_error_handling
    from ..utils.payment_methods import RESERVED_NAMES

get_caller_id, tables, as_cents = appsync_types.get_caller_id, dynamodb.tables, appsync_types.as_cents
AppError, ErrorCode = errors.AppError, errors.ErrorCode
Products = List[Dict[str, Any]]

_GUARD_PK_PREFIX, _GUARD_SK, _ACTIVE_UC_ATTR = "CAMPAIGN_JOIN#", "GUARD", "activeUnitCampaignId"
_CUSTODY_PREFIX, _MOV_PREFIX = "CUSTODY#", "MOV#"
_PROFILE_ID_GSI, _CAMPAIGN_ID_GSI, _ORDER_ID_GSI = "profileId-index", "campaignId-index", "orderId-index"
_MOVEMENT_TYPE, _CONSUME_MODE = "ORDER_CUSTODY_FULFILLMENT", "CONSUME_SCOUT_CUSTODY"
_PAYMENT_NULL_MESSAGE = "paymentMethod cannot be null; omit the field to keep the current value"
_DELETE_CONFLICT_MESSAGE = "Cannot delete an order linked to a Unit Campaign or with fulfillment history"


def _require_text(payload: Dict[str, Any], name: str) -> str:
    cleaned: str = appsync_types.require_str(payload, name).strip()
    if not cleaned:
        raise AppError(ErrorCode.INVALID_INPUT, f"Argument '{name}' must not be blank")
    return cleaned


def _get_item(table: Any, key: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    item: Optional[Dict[str, Any]] = table.get_item(Key=key, ConsistentRead=True).get("Item")
    return item


def _gsi_first(table: Any, index: str, field: str, value: Any) -> Optional[Dict[str, Any]]:
    spec: Dict[str, Any] = {"IndexName": index, "KeyConditionExpression": f"{field} = :v", "Limit": 1}
    spec["ExpressionAttributeValues"] = {":v": value}
    rows: List[Dict[str, Any]] = table.query(**spec).get("Items", [])
    return rows[0] if rows else None


def _profile_owner(db_profile_id: str) -> str:
    row = _gsi_first(tables.profiles, _PROFILE_ID_GSI, "profileId", db_profile_id)
    if row is None:
        raise AppError(ErrorCode.RESOURCE_BUSY, "Profile is not visible yet; retry")
    return str(row.get("ownerAccountId", ""))


def _require_campaign(db_campaign_id: str, db_profile_id: str) -> Dict[str, Any]:
    campaign = _gsi_first(tables.campaigns, _CAMPAIGN_ID_GSI, "campaignId", db_campaign_id)
    if campaign is None:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    if ids.ensure_profile_id(str(campaign.get("profileId", ""))) != db_profile_id:
        raise AppError(ErrorCode.UNAUTHORIZED, "Campaign does not belong to the specified profile")
    return campaign


def _priced(products: Any) -> Products:
    return [{**p, "priceCents": as_cents(p.get("priceCents"))} for p in products]


def _campaign_catalog(campaign: Dict[str, Any]) -> Products:
    catalog_id = str(campaign.get("catalogId") or "").strip()
    if not catalog_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Campaign has no catalog assigned")
    row = _get_item(tables.catalogs, {"catalogId": ids.ensure_catalog_id(catalog_id)})
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    products: Any = row.get("products")
    return _priced(products) if isinstance(products, list) else []


def _unit_link(db_campaign_id: str) -> Optional[str]:
    row = _get_item(tables.units, {"pk": f"{_GUARD_PK_PREFIX}{db_campaign_id}", "sk": _GUARD_SK})
    active: str = str(row.get(_ACTIVE_UC_ATTR, "")) if row is not None else ""
    return active or None


def _custody_state(unit_campaign_id: Optional[str], db_profile_id: str) -> Dict[str, Tuple[int, int]]:
    if unit_campaign_id is None:
        return {}
    pk: str = inventory.ledger_pk(unit_campaign_id)
    kwargs: Dict[str, Any] = {"KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)", "ConsistentRead": True}
    kwargs["ExpressionAttributeValues"] = {":pk": pk, ":prefix": f"{_CUSTODY_PREFIX}{db_profile_id}#"}
    response: Dict[str, Any] = tables.unit_campaign_ledger.query(**kwargs)
    state: Dict[str, Tuple[int, int]] = {}
    for row in response.get("Items", []):
        state[str(row.get("productId", ""))] = (int(row.get("withScoutQty", 0)), int(row.get("version", 0)))
    return state


def _account_payment_names(owner_account_id: str) -> Set[str]:
    account = _get_item(tables.accounts, {"accountId": ids.ensure_account_id(owner_account_id)}) or {}
    methods = (account.get("preferences") or {}).get("paymentMethods") or []
    return {str(method.get("name", "")).strip().lower() for method in methods}


def _resolve_payment_method(raw: Any, owner_account_id: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method is required")
    cleaned = raw.strip()
    if cleaned.lower() in RESERVED_NAMES or cleaned.lower() in _account_payment_names(owner_account_id):
        return cleaned
    raise AppError(ErrorCode.INVALID_INPUT, f"Payment method '{raw}' does not exist for this account")


def _create_idem_kwargs(db_caller: str, idem_key: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    fingerprint: str = compute_request_fingerprint(payload)
    return {"actor_id": db_caller, "operation": "createOrder", "scope": idem_key, "request_fingerprint": fingerprint}


def _create_replay(payload: Dict[str, Any], db_caller: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    if (raw := payload.get("idempotencyKey")) is None:
        return None, None
    idem_key: str = units.validate_idempotency_key(raw)
    replay = check_idempotency_replay(tables.unit_campaign_ledger, **_create_idem_kwargs(db_caller, idem_key, payload))
    return idem_key, replay


def _stamp_customer(item: Dict[str, Any], phone: Optional[str], address: Optional[Dict[str, str]], notes: Any) -> None:
    if phone is not None:
        item["customerPhone"] = phone
    if address is not None:
        item["customerAddress"] = address
    if notes:
        item["notes"] = notes


def _stamp_unit_link(item: Dict[str, Any], uc_id: Optional[str], order_date: str, order_id: str) -> None:
    if uc_id is not None:
        item["unitId"] = uc_id.split("#")[1]
        item["unitCampaignId"] = uc_id
        item["orderSortKey"] = orders.build_order_sort_key(order_date, order_id)


def _lookup_order(order_id: str) -> Optional[Dict[str, Any]]:
    parsed = order_keys.parse_order_id(order_id)
    if parsed is not None:
        return _get_item(tables.orders, {"campaignId": ids.ensure_campaign_id(parsed[0]), "orderId": order_id})
    if (row := _gsi_first(tables.orders, _ORDER_ID_GSI, "orderId", order_id)) is None:
        return None
    # The GSI is eventually consistent: re-read the base table strongly.
    return _get_item(tables.orders, {"campaignId": str(row["campaignId"]), "orderId": str(row["orderId"])})


def _queue_campaign_totals(
    unit: TransactUnitOfWork, db_profile_id: str, db_campaign_id: str, count: int, revenue_cents: int
) -> None:
    unit.update(
        tables.campaigns.table_name,
        {"profileId": db_profile_id, "campaignId": db_campaign_id},
        "ADD #totalOrders :count, #totalRevenueCents :revenueCents",
        condition="attribute_exists(campaignId)",
        expr_names={"#totalOrders": "totalOrders", "#totalRevenueCents": "totalRevenueCents"},
        expr_values={":count": count, ":revenueCents": revenue_cents},
    )


def _queue_order_ledger(
    unit: TransactUnitOfWork,
    db_campaign_id: str,
    uc_id: Optional[str],
    db_profile_id: str,
    db_caller: str,
    order_id: str,
    idem_key: Optional[str],
    fulfillments: List[Dict[str, Any]],
    consumed: Dict[str, int],
    custody: Dict[str, Tuple[int, int]],
) -> None:
    if uc_id is None:
        return
    # Race guard: the transaction fails unless the guard row still points at the captured uc_id.
    guard: Dict[str, Any] = {"pk": f"{_GUARD_PK_PREFIX}{db_campaign_id}", "sk": _GUARD_SK}
    unit.condition_check(tables.units.table_name, guard, f"{_ACTIVE_UC_ATTR} = :ucId", expr_values={":ucId": uc_id})
    pk: str = inventory.ledger_pk(uc_id)
    for product_id, qty in consumed.items():
        _, version = custody[product_id]
        unit.update(
            tables.unit_campaign_ledger.table_name,
            {"pk": pk, "sk": f"{_CUSTODY_PREFIX}{db_profile_id}#{product_id}"},
            "SET withScoutQty = withScoutQty - :qty, #v = #v + :one",
            condition="withScoutQty >= :qty AND #v = :expected",
            expr_names={"#v": "version"},
            expr_values={":qty": qty, ":one": 1, ":expected": version},
        )
    for record in fulfillments:
        movement_id: str = str(record["movementId"])
        row: Dict[str, Any] = {"pk": pk, "movementType": _MOVEMENT_TYPE, "custodyDelta": -int(record["quantity"])}
        row.update({"movementId": movement_id, "unitCampaignId": uc_id, "productId": str(record["productId"])})
        row.update({"orderId": order_id, "profileId": db_profile_id, "fulfillmentId": str(record["fulfillmentId"])})
        row.update({"physicalDelta": 0, "soldInPossessionDelta": 0, "councilOnOrderDelta": 0})
        row.update({"occurredAt": str(record["occurredAt"]), "actorAccountId": db_caller})
        row["idempotencyKey"] = idem_key or movement_id
        row["sk"] = f"{_MOV_PREFIX}{inventory.canonical_utc_iso(str(record['occurredAt']))}#{movement_id}"
        unit.put(tables.unit_campaign_ledger.table_name, row)


def _new_order_id(db_campaign_id: str) -> str:
    built: Optional[str] = order_keys.build_order_id(db_campaign_id, str(uuid.uuid4()))
    if built is None:
        raise AppError(ErrorCode.INVALID_INPUT, "Campaign id cannot form an order key")
    return built


def _create_order(payload: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    db_profile_id: Optional[str] = ids.ensure_profile_id(_require_text(payload, "profileId"))
    db_campaign_id: Optional[str] = ids.ensure_campaign_id(_require_text(payload, "campaignId"))
    db_caller: Optional[str] = ids.ensure_account_id(caller_id)
    assert db_profile_id and db_campaign_id and db_caller  # pragma: no cover
    auth.require_profile_access(caller_id, db_profile_id, "WRITE")
    idem_key, replay = _create_replay(payload, db_caller)
    if replay is not None:
        return replay
    payment_method = _resolve_payment_method(_require_text(payload, "paymentMethod"), _profile_owner(db_profile_id))
    customer_name = orders.validate_customer_name(payload.get("customerName"))
    phone = orders.validate_phone(payload.get("customerPhone"))
    address = orders.validate_address(payload.get("customerAddress"))
    order_date = orders.validate_order_date(payload.get("orderDate"))
    catalog_products = _campaign_catalog(_require_campaign(db_campaign_id, db_profile_id))
    uc_id = _unit_link(db_campaign_id)
    custody = _custody_state(uc_id, db_profile_id)
    order_id: str = _new_order_id(db_campaign_id)
    now_iso: str = inventory.canonical_utc_iso(datetime.now(timezone.utc))
    lines, total, fulfillments, consumed = orders.enrich_new_line_items(
        payload.get("lineItems"),
        catalog_products,
        custody_by_product={pid: qty for pid, (qty, _) in custody.items()},
        consume_custody=orders.validate_fulfillment_mode(payload.get("fulfillmentMode")) == _CONSUME_MODE,
        actor_account_id=db_caller,
        now_iso=now_iso,
    )
    order_item: Dict[str, Any] = {"orderId": order_id, "profileId": db_profile_id, "campaignId": db_campaign_id}
    order_item.update({"customerName": customer_name, "orderDate": order_date, "paymentMethod": payment_method})
    order_item.update({"lineItems": lines, "totalAmountCents": total, "createdAt": now_iso, "updatedAt": now_iso})
    order_item.update({"fulfillmentVersion": 0, "fulfillments": fulfillments})
    _stamp_customer(order_item, phone, address, payload.get("notes"))
    _stamp_unit_link(order_item, uc_id, order_date, order_id)
    unit = TransactUnitOfWork()
    unit.put(tables.orders.table_name, order_item, condition="attribute_not_exists(orderId)")
    _queue_campaign_totals(unit, db_profile_id, db_campaign_id, 1, total)
    _queue_order_ledger(
        unit, db_campaign_id, uc_id, db_profile_id, db_caller, order_id, idem_key, fulfillments, consumed, custody
    )
    if idem_key is not None:
        marker: Dict[str, Any] = _create_idem_kwargs(db_caller, idem_key, payload)
        marker["result_id"], marker["result_payload"] = order_item["orderId"], order_item
        unit.add_idempotency_marker(tables.unit_campaign_ledger.table_name, **marker)
    unit.commit()
    return order_item


class _UpdatePlan:
    def __init__(self) -> None:
        self.updates: List[str] = []
        self.names: Dict[str, str] = {}
        self.values: Dict[str, Any] = {}
        self.writes: Dict[str, Any] = {}
        self.revenue_delta = 0

    def add(self, field: str, value: Any) -> None:
        self.names[f"#{field}"] = field
        self.updates.append(f"#{field} = :{field}")
        self.values[f":{field}"] = value
        self.writes[field] = value


def _plan_payment_method(plan: _UpdatePlan, payload: Dict[str, Any], owner_account_id: str) -> None:
    if "paymentMethod" not in payload:
        return
    if payload["paymentMethod"] is None:
        raise AppError(ErrorCode.INVALID_INPUT, _PAYMENT_NULL_MESSAGE)
    plan.add("paymentMethod", _resolve_payment_method(payload["paymentMethod"], owner_account_id))


def _plan_customer_fields(plan: _UpdatePlan, payload: Dict[str, Any]) -> None:
    if "customerName" in payload:
        plan.add("customerName", orders.validate_customer_name(payload["customerName"]))
    if "customerPhone" in payload:
        plan.add("customerPhone", orders.validate_phone(payload["customerPhone"]))
    if "customerAddress" in payload:
        plan.add("customerAddress", orders.validate_address(payload["customerAddress"]))
    if "notes" in payload:
        plan.add("notes", payload["notes"])


def _plan_date_status(plan: _UpdatePlan, payload: Dict[str, Any], order: Dict[str, Any], caller: str, now: str) -> None:
    if "orderDate" in payload:
        date = orders.validate_order_date(payload["orderDate"])
        plan.add("orderDate", date)
        if order.get("unitCampaignId"):
            plan.add("orderSortKey", orders.build_order_sort_key(date, str(order["orderId"])))
    status = orders.validate_status_transition(payload, order)
    if status is not None:
        plan.add("status", status)
        plan.add("confirmedBy", caller)
        plan.add("confirmedAt", now)


def _plan_line_items(plan: _UpdatePlan, payload: Dict[str, Any], order: Dict[str, Any], products: Products) -> None:
    if "lineItems" not in payload:
        return
    merged, total = orders.reconcile_updated_line_items(order.get("lineItems") or [], payload["lineItems"], products)
    plan.revenue_delta = total - int(order.get("totalAmountCents") or 0)
    plan.add("lineItems", merged)
    plan.add("totalAmountCents", total)


def _commit_update_write(plan: _UpdatePlan, order: Dict[str, Any], db_profile_id: str, db_campaign_id: str) -> None:
    versioned = "fulfillmentVersion" in order
    condition = "attribute_exists(orderId)"
    condition += " AND #fv = :expectedFv" if versioned else " AND attribute_not_exists(#fv)"
    plan.names["#fv"] = "fulfillmentVersion"
    if versioned:
        plan.values[":expectedFv"] = int(order["fulfillmentVersion"])
    # The SET always advances fulfillmentVersion; condition and SET bindings are distinct names for one attribute.
    next_fv: int = int(order["fulfillmentVersion"]) + 1 if versioned else 1
    plan.add("fulfillmentVersion", next_fv)
    key: Dict[str, Any] = {"campaignId": order["campaignId"], "orderId": order["orderId"]}
    updates: str = "SET " + ", ".join(plan.updates)
    unit = TransactUnitOfWork()
    unit.update(
        tables.orders.table_name, key, updates, condition=condition, expr_names=plan.names, expr_values=plan.values
    )
    if plan.revenue_delta != 0:
        _queue_campaign_totals(unit, db_profile_id, db_campaign_id, 0, plan.revenue_delta)
    unit.commit()


def _update_order(payload: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    assert (db_caller := ids.ensure_account_id(caller_id)) is not None  # pragma: no cover
    order = _lookup_order(_require_text(payload, "orderId"))
    if order is None:
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    db_profile_id = str(order.get("profileId", ""))
    auth.require_profile_access(caller_id, db_profile_id, "WRITE")
    products: Products = []
    if "lineItems" in payload:
        products = _campaign_catalog(_require_campaign(str(order.get("campaignId", "")), db_profile_id))
    now_iso: str = inventory.canonical_utc_iso(datetime.now(timezone.utc))
    plan = _UpdatePlan()
    _plan_payment_method(plan, payload, _profile_owner(db_profile_id))
    _plan_customer_fields(plan, payload)
    _plan_date_status(plan, payload, order, db_caller, now_iso)
    _plan_line_items(plan, payload, order, products)
    plan.add("updatedAt", now_iso)
    _commit_update_write(plan, order, db_profile_id, str(order.get("campaignId", "")))
    return {**order, **plan.writes}


def _delete_order_row(order: Dict[str, Any], db_campaign_id: str, db_profile_id: str) -> None:
    versioned = "fulfillmentVersion" in order
    condition = "attribute_exists(orderId) AND attribute_not_exists(unitCampaignId)"
    condition += " AND #fv = :expectedFv" if versioned else ""
    expr_names: Optional[Dict[str, str]] = {"#fv": "fulfillmentVersion"} if versioned else None
    expr_values: Optional[Dict[str, Any]] = {":expectedFv": int(order["fulfillmentVersion"])} if versioned else None
    key: Dict[str, Any] = {"campaignId": order["campaignId"], "orderId": order["orderId"]}
    unit = TransactUnitOfWork()
    unit.delete(tables.orders.table_name, key, condition=condition, expr_names=expr_names, expr_values=expr_values)
    _queue_campaign_totals(unit, db_profile_id, db_campaign_id, -1, -int(order.get("totalAmountCents") or 0))
    unit.commit()


def _delete_order(payload: Dict[str, Any], caller_id: str) -> bool:
    order = _lookup_order(_require_text(payload, "orderId"))
    if order is None:
        return True
    db_profile_id = str(order.get("profileId", ""))
    auth.require_profile_access(caller_id, db_profile_id, "WRITE")
    if not orders.can_delete_order(order):
        raise AppError(ErrorCode.CONFLICT, _DELETE_CONFLICT_MESSAGE)
    _delete_order_row(order, str(order.get("campaignId", "")), db_profile_id)
    return True


_FIELD_HANDLERS = {"createOrder": _create_order, "updateOrder": _update_order, "deleteOrder": _delete_order}


@with_error_handling  # type: ignore[untyped-decorator]
def lambda_handler(event: Dict[str, Any], context: Any) -> Any:
    caller_id = get_caller_id(event)
    if caller_id is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "You must be signed in to use order operations")
    field = str(event.get("info", {}).get("fieldName", ""))
    if (handler := _FIELD_HANDLERS.get(field)) is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Unsupported operation: {field}")
    args: Any = event.get("arguments", {}) if field == "deleteOrder" else event.get("arguments", {}).get("input")
    if not isinstance(args, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Missing input")
    return handler(args, caller_id)
