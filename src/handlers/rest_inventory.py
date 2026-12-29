from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.domain import orders as ord_d
    from src.handlers.ui_inventory import register_ui_routes
    from src.storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
    from src.utils import ids, unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from domain import orders as ord_d
        from handlers.ui_inventory import register_ui_routes
        from storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
        from utils import ids, unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import orders as ord_d
        from ..handlers.ui_inventory import register_ui_routes
        from ..storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
        from ..utils import ids, unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.pagination import query_all_items

router = Router()

_DEFAULT_PAGE_LIMIT = 50
_MAX_PAGE_LIMIT = 100
_UNIT_ORDERS_GSI = "unitCampaignId-orderSortKey-index"
_ORDER_ID_GSI = "orderId-index"
_VERSION_MISMATCH_MSG = "Inventory was modified concurrently — please refresh and try again"
_ORDER_VERSION_MISMATCH_MSG = "Order fulfillment was modified concurrently — please refresh and try again"
_MOVEMENT_TYPES_BY_SOURCE = {
    "KERNEL_STOCK": "ORDER_FULFILLMENT_KERNEL_STOCK",
    "SCOUT_CUSTODY": "ORDER_FULFILLMENT_SCOUT_CUSTODY",
    "EXTERNAL_COUNCIL": "ORDER_FULFILLMENT_EXTERNAL_COUNCIL",
}
_MOVEMENT_OPTIONAL_FIELDS = (
    "profileId",
    "orderId",
    "lineItemId",
    "fulfillmentId",
    "source",
    "newCouncilOnOrderQty",
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _is_integral_decimal(value: Any) -> bool:
    return isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value()


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if _is_integral_decimal(value):
        return int(value)
    return default


def _require_dict_body(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Request body must be a JSON object")
    return raw


def _require_non_blank_str(raw: Any, label: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is required")
    return raw.strip()


def _require_profile_id(raw: Any) -> str:
    cleaned = _require_non_blank_str(raw, "profileId")
    normalized = ids.ensure_profile_id(cleaned)
    if not normalized or not ids.strip_prefix(normalized):
        raise AppError(ErrorCode.INVALID_INPUT, "profileId is invalid")
    return normalized


def _optional_expected_version(raw: Any, label: str) -> int | None:
    if raw is None:
        return None
    return inv_d.validate_expected_version(raw, label=label)


def _actor_label(req: HttpRequest) -> str:
    # Read identity from Cognito claims directly so this role needs zero accounts-table access.
    email = req.claims.get("email")
    if isinstance(email, str) and email.strip():
        return email.strip()
    return str(req.caller_account_id)


def _normalize_uc_pk(raw_unit_campaign_id: str) -> str:
    normalized = ids.ensure_unit_campaign_id(raw_unit_campaign_id.strip())
    if not normalized or not ids.strip_prefix(normalized):
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")
    return normalized


def _require_unit_campaign_admin(
    caller_account_id: str,
    raw_unit_campaign_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    unit_campaign_pk = _normalize_uc_pk(raw_unit_campaign_id)
    unit_campaign = tables.units.get_item(
        Key={"pk": unit_campaign_pk, "sk": "METADATA"},
        ConsistentRead=True,
    ).get("Item")
    if not isinstance(unit_campaign, Mapping) or not unit_campaign.get("unitId"):
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")
    unit_meta, _ = unit_auth.verify_unit_admin(caller_account_id, str(unit_campaign["unitId"]))
    return unit_meta, dict(unit_campaign)


def _load_catalog(catalog_id: str) -> dict[str, Any]:
    item = tables.catalogs.get_item(Key={"catalogId": catalog_id}, ConsistentRead=True).get("Item")
    if not isinstance(item, Mapping):
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    return dict(item)


def _catalog_products_map(catalog: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    products_map: dict[str, dict[str, Any]] = {}
    for entry in catalog.get("products") or []:
        if isinstance(entry, Mapping) and entry.get("productId"):
            product_id = str(entry["productId"])
            products_map[product_id] = dict(entry)
    return products_map


def _require_catalog_product(catalog_id: str, raw_product_id: Any) -> dict[str, Any]:
    product_id = _require_non_blank_str(raw_product_id, "productId")
    catalog = _load_catalog(catalog_id)
    product = _catalog_products_map(catalog).get(product_id)
    if product is None:
        raise AppError(ErrorCode.INVALID_INPUT, "Unknown productId for this Unit Campaign catalog")
    return product


def _parse_limit(req: HttpRequest) -> int:
    raw = req.query_params.get("limit")
    if raw is None or raw == "":
        return _DEFAULT_PAGE_LIMIT
    try:
        limit = int(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "limit must be an integer") from None
    if not 1 <= limit <= _MAX_PAGE_LIMIT:
        raise AppError(ErrorCode.INVALID_INPUT, f"limit must be between 1 and {_MAX_PAGE_LIMIT}")
    return limit


def _encode_cursor(key: Mapping[str, Any] | None) -> str | None:
    if not key:
        return None
    return base64.urlsafe_b64encode(json.dumps(dict(key)).encode("utf-8")).decode("ascii")


def _all_non_empty_str_values(decoded: Mapping[Any, Any], expected_keys: set[str]) -> bool:
    return set(decoded.keys()) == expected_keys and all(
        isinstance(decoded[key], str) and bool(decoded[key]) for key in expected_keys
    )


def _parse_base64_json(token: str) -> Any:
    try:
        return json.loads(base64.urlsafe_b64decode(token.encode("utf-8")).decode("utf-8"))
    except ValueError, binascii.Error, UnicodeDecodeError:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken") from None


def _decode_cursor_dict(token: str | None, expected_keys: set[str]) -> dict[str, str] | None:
    if not token:
        return None
    decoded = _parse_base64_json(token)
    if not isinstance(decoded, dict) or not _all_non_empty_str_values(decoded, expected_keys):
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    return {str(key): str(decoded[key]) for key in expected_keys}


def _decode_movements_cursor(token: str | None, unit_campaign_pk: str) -> dict[str, str] | None:
    decoded = _decode_cursor_dict(token, {"pk", "sk"})
    if decoded is None:
        return None
    if decoded["pk"] != unit_campaign_pk or not decoded["sk"].startswith("MOV#"):
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    return decoded


def _decode_unit_orders_cursor(token: str | None, unit_campaign_pk: str) -> dict[str, str] | None:
    decoded = _decode_cursor_dict(token, {"unitCampaignId", "orderSortKey", "campaignId", "orderId"})
    if decoded is None:
        return None
    if decoded["unitCampaignId"] != unit_campaign_pk:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    return decoded


def _get_ledger_item(unit_campaign_pk: str, sk: str) -> dict[str, Any] | None:
    item = tables.unit_campaign_ledger.get_item(
        Key={"pk": unit_campaign_pk, "sk": sk},
        ConsistentRead=True,
    ).get("Item")
    return dict(item) if isinstance(item, Mapping) else None


def _balance_from_item(product_id: str, item: Mapping[str, Any] | None) -> inv_d.ProductBalance:
    if item is None:
        return inv_d.ProductBalance(product_id=product_id)
    return inv_d.ProductBalance(
        product_id=product_id,
        kernel_physical_qty=_as_int(item.get("kernelPhysicalQty")),
        sold_in_possession_qty=_as_int(item.get("soldInPossessionQty")),
        council_on_order_qty=_as_int(item.get("councilOnOrderQty")),
        version=_as_int(item.get("version")),
    )


def _format_balance(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "productId": str(item["productId"]),
        "kernelPhysicalQty": _as_int(item.get("kernelPhysicalQty")),
        "soldInPossessionQty": _as_int(item.get("soldInPossessionQty")),
        "councilOnOrderQty": _as_int(item.get("councilOnOrderQty")),
        "version": _as_int(item.get("version")),
        "updatedAt": str(item.get("updatedAt", "")),
    }


def _format_custody(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "profileId": str(item["profileId"]),
        "campaignId": str(item.get("campaignId", "")),
        "productId": str(item["productId"]),
        "withScoutQty": _as_int(item.get("withScoutQty")),
        "version": _as_int(item.get("version")),
        "updatedAt": str(item.get("updatedAt", "")),
    }


def _format_movement(item: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "movementId": str(item["movementId"]),
        "unitCampaignId": str(item["unitCampaignId"]),
        "movementType": str(item["movementType"]),
        "productId": str(item["productId"]),
        "quantityDelta": _as_int(item.get("quantityDelta")),
        "actorAccountId": str(item.get("actorAccountId", "")),
        "actorLabel": str(item.get("actorLabel", "")),
        "reason": str(item.get("reason", "")),
        "occurredAt": str(item.get("occurredAt", "")),
    }
    for field in _MOVEMENT_OPTIONAL_FIELDS:
        if field in item and item[field] is not None:
            result[field] = _as_int(item[field]) if field == "newCouncilOnOrderQty" else str(item[field])
    return result


def _build_movement_item(
    *,
    unit_campaign_pk: str,
    movement_type: str,
    product_id: str,
    quantity_delta: int,
    actor_account_id: str,
    actor_label: str,
    reason: str,
    occurred_at: str,
    movement_id: str | None = None,
    profile_id: str | None = None,
    order_id: str | None = None,
    line_item_id: str | None = None,
    fulfillment_id: str | None = None,
    source: str | None = None,
    new_council_on_order_qty: int | None = None,
) -> dict[str, Any]:
    resolved_id = movement_id if movement_id is not None else str(uuid.uuid4())
    item: dict[str, Any] = {
        "pk": unit_campaign_pk,
        "sk": f"MOV#{occurred_at}#{resolved_id}",
        "movementId": resolved_id,
        "unitCampaignId": unit_campaign_pk,
        "movementType": movement_type,
        "productId": product_id,
        "quantityDelta": quantity_delta,
        "actorAccountId": actor_account_id,
        "actorLabel": actor_label,
        "reason": reason,
        "occurredAt": occurred_at,
    }
    optionals: dict[str, Any] = {
        "profileId": profile_id,
        "orderId": order_id,
        "lineItemId": line_item_id,
        "fulfillmentId": fulfillment_id,
        "source": source,
        "newCouncilOnOrderQty": new_council_on_order_qty,
    }
    for key, value in optionals.items():
        if value is not None:
            item[key] = value
    return item


def _check_idempotency_replay(
    actor_id: str,
    operation: str,
    unit_campaign_pk: str,
    idempotency_key: str | None,
    payload: Any,
) -> dict[str, Any] | None:
    if idempotency_key is None:
        return None
    guard = IdempotencyGuard(tables.unit_campaign_ledger.table_name)
    _, replay = guard.check(
        actor_id=actor_id,
        op=operation,
        scope=f"{unit_campaign_pk}#{idempotency_key}",
        payload=payload,
    )
    return replay


def _commit_uow(
    uow: TransactUnitOfWork,
    *,
    actor_id: str,
    operation: str,
    unit_campaign_pk: str,
    idempotency_key: str | None,
    payload: Any,
    result_payload: dict[str, Any],
    conflict_subcode: str = "VERSION_MISMATCH",
    conflict_message: str = _VERSION_MISMATCH_MSG,
) -> dict[str, Any]:
    if idempotency_key is not None:
        guard = IdempotencyGuard(tables.unit_campaign_ledger.table_name)
        return guard.commit_idempotent(
            uow,
            actor_id=actor_id,
            op=operation,
            scope=f"{unit_campaign_pk}#{idempotency_key}",
            payload=payload,
            result_payload=result_payload,
            conflict_subcode=conflict_subcode,
            conflict_message=conflict_message,
        )
    uow.commit(conflict_subcode=conflict_subcode, conflict_message=conflict_message)
    return result_payload


def _assert_version_matches(actual: int, expected: int, message: str = _VERSION_MISMATCH_MSG) -> None:
    if actual != expected:
        raise AppError(ErrorCode.CONFLICT, message, details={"subcode": "VERSION_MISMATCH"})


def _assert_sellable_available(balance: inv_d.ProductBalance, required_qty: int) -> None:
    sellable = balance.kernel_physical_qty - balance.sold_in_possession_qty
    if sellable < required_qty:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient sellable Kernel stock",
            details={"subcode": "INSUFFICIENT_SELLABLE_STOCK"},
        )


def _load_uc_members(unit_campaign_pk: str) -> list[dict[str, Any]]:
    return query_all_items(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(unit_campaign_pk) & Key("sk").begins_with("MEMBER#"),
            "ConsistentRead": True,
        },
    )


def _load_member_item(unit_campaign_pk: str, profile_id: str) -> dict[str, Any]:
    item = tables.units.get_item(
        Key={"pk": unit_campaign_pk, "sk": f"MEMBER#{profile_id}"},
        ConsistentRead=True,
    ).get("Item")
    if not isinstance(item, Mapping):
        raise AppError(ErrorCode.NOT_FOUND, "Scout membership not found")
    return dict(item)


def _member_seller_name(unit_campaign_pk: str, profile_id: str) -> str:
    if not profile_id:
        return ""
    item = tables.units.get_item(
        Key={"pk": unit_campaign_pk, "sk": f"MEMBER#{profile_id}"},
        ConsistentRead=True,
    ).get("Item")
    return str(item.get("sellerName", "")) if isinstance(item, Mapping) else ""


def _query_order_key(raw_order_id: str) -> dict[str, Any]:
    order_id = ids.ensure_order_id(raw_order_id.strip())
    if not order_id or not ids.strip_prefix(order_id):
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    items = (
        tables.orders.query(
            IndexName=_ORDER_ID_GSI,
            KeyConditionExpression=Key("orderId").eq(order_id),
            Limit=1,
        ).get("Items")
        or []
    )
    if not items:
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    return {"campaignId": items[0]["campaignId"], "orderId": items[0]["orderId"]}


def _load_unit_order(unit_campaign_pk: str, raw_order_id: str) -> dict[str, Any]:
    key = _query_order_key(raw_order_id)
    row = tables.orders.get_item(Key=key, ConsistentRead=True).get("Item")
    if not isinstance(row, Mapping) or row.get("unitCampaignId") != unit_campaign_pk:
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    return dict(row)


def _order_version_condition(expected_version: int) -> tuple[str, dict[str, Any]]:
    if expected_version == 0:
        return (
            "attribute_exists(orderId) AND unitCampaignId = :uc_pk "
            "AND (attribute_not_exists(fulfillmentVersion) OR fulfillmentVersion = :expected_fv)",
            {":expected_fv": 0},
        )
    return (
        "attribute_exists(orderId) AND unitCampaignId = :uc_pk AND fulfillmentVersion = :expected_fv",
        {":expected_fv": expected_version},
    )


def _append_order_fulfillment_update(
    uow: TransactUnitOfWork,
    order: Mapping[str, Any],
    unit_campaign_pk: str,
    *,
    updated_lines: Sequence[Mapping[str, Any]],
    updated_fulfillments: Sequence[Mapping[str, Any]],
    expected_version: int,
    next_version: int,
    now: str,
) -> None:
    cond_expr, cond_vals = _order_version_condition(expected_version)
    uow.update(
        tables.orders.table_name,
        {"campaignId": str(order["campaignId"]), "orderId": str(order["orderId"])},
        "SET lineItems = :lines, fulfillments = :fulfillments, fulfillmentVersion = :next_fv, updatedAt = :now",
        condition_expression=cond_expr,
        expression_attribute_values={
            **cond_vals,
            ":uc_pk": unit_campaign_pk,
            ":lines": [dict(line) for line in updated_lines],
            ":fulfillments": [dict(entry) for entry in updated_fulfillments],
            ":next_fv": next_version,
            ":now": now,
        },
    )


def _append_balance_put(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    product_id: str,
    *,
    kernel_physical_qty: int,
    council_on_order_qty: int,
    now: str,
) -> dict[str, Any]:
    item = {
        "pk": unit_campaign_pk,
        "sk": f"BAL#{product_id}",
        "productId": product_id,
        "kernelPhysicalQty": kernel_physical_qty,
        "soldInPossessionQty": 0,
        "councilOnOrderQty": council_on_order_qty,
        "version": 1,
        "updatedAt": now,
    }
    uow.put(
        tables.unit_campaign_ledger.table_name,
        item,
        condition_expression="attribute_not_exists(pk)",
    )
    return item


def _append_balance_delta_update(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    balance: inv_d.ProductBalance,
    *,
    quantity_delta: int,
    now: str,
) -> dict[str, Any]:
    cond_expr, cond_vals = expected_version_condition(balance.version)
    values: dict[str, Any] = {
        **cond_vals,
        ":delta": quantity_delta,
        ":one": 1,
        ":now": now,
    }
    if quantity_delta < 0:
        cond_expr += " AND kernelPhysicalQty >= :min_physical AND soldInPossessionQty = :expected_sold"
        values[":min_physical"] = balance.sold_in_possession_qty - quantity_delta
        values[":expected_sold"] = balance.sold_in_possession_qty
    next_version = balance.version + 1
    next_physical = balance.kernel_physical_qty + quantity_delta
    uow.update(
        tables.unit_campaign_ledger.table_name,
        {"pk": unit_campaign_pk, "sk": f"BAL#{balance.product_id}"},
        "SET kernelPhysicalQty = kernelPhysicalQty + :delta, version = version + :one, updatedAt = :now",
        condition_expression=cond_expr,
        expression_attribute_values=values,
    )
    return {
        "productId": balance.product_id,
        "kernelPhysicalQty": next_physical,
        "soldInPossessionQty": balance.sold_in_possession_qty,
        "councilOnOrderQty": balance.council_on_order_qty,
        "version": next_version,
        "updatedAt": now,
    }


def _append_custody_put(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    profile_id: str,
    campaign_id: str,
    product_id: str,
    *,
    quantity: int,
    now: str,
) -> dict[str, Any]:
    item = {
        "pk": unit_campaign_pk,
        "sk": f"CUSTODY#{profile_id}#{product_id}",
        "profileId": profile_id,
        "campaignId": campaign_id,
        "productId": product_id,
        "withScoutQty": quantity,
        "version": 1,
        "updatedAt": now,
    }
    uow.put(
        tables.unit_campaign_ledger.table_name,
        item,
        condition_expression="attribute_not_exists(pk)",
    )
    return item


def _append_custody_delta_update(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    custody: Mapping[str, Any],
    *,
    quantity_delta: int,
    now: str,
) -> dict[str, Any]:
    current_version = _as_int(custody.get("version"))
    current_qty = _as_int(custody.get("withScoutQty"))
    profile_id = str(custody["profileId"])
    product_id = str(custody["productId"])
    cond_expr, cond_vals = expected_version_condition(current_version)
    values: dict[str, Any] = {
        **cond_vals,
        ":delta": quantity_delta,
        ":one": 1,
        ":now": now,
    }
    if quantity_delta < 0:
        cond_expr += " AND withScoutQty >= :required_qty"
        values[":required_qty"] = -quantity_delta
    uow.update(
        tables.unit_campaign_ledger.table_name,
        {"pk": unit_campaign_pk, "sk": f"CUSTODY#{profile_id}#{product_id}"},
        "SET withScoutQty = withScoutQty + :delta, version = version + :one, updatedAt = :now",
        condition_expression=cond_expr,
        expression_attribute_values=values,
    )
    return {
        "profileId": profile_id,
        "campaignId": str(custody.get("campaignId", "")),
        "productId": product_id,
        "withScoutQty": current_qty + quantity_delta,
        "version": current_version + 1,
        "updatedAt": now,
    }


def _record_open_ledger_row(
    row: Mapping[str, Any],
    sk: str,
    product_id: str,
    assigned_open: dict[str, int],
    we_owe_remaining: dict[str, int],
    we_owe_reserved: dict[str, int],
) -> None:
    if row.get("status") != "OPEN":
        return
    if sk.startswith("ALLOC#"):
        assigned_open[product_id] = assigned_open.get(product_id, 0) + _as_int(row.get("remainingQty"))
    elif sk.startswith("WE_OWE#"):
        we_owe_remaining[product_id] = we_owe_remaining.get(product_id, 0) + _as_int(row.get("remainingQty"))
        we_owe_reserved[product_id] = we_owe_reserved.get(product_id, 0) + _as_int(row.get("reservedQty"))


def _partition_ledger_rows(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[
    dict[str, inv_d.ProductBalance],
    list[dict[str, Any]],
    dict[str, int],
    dict[str, int],
    dict[str, int],
]:
    balances: dict[str, inv_d.ProductBalance] = {}
    custody_rows: list[dict[str, Any]] = []
    assigned_open: dict[str, int] = {}
    we_owe_remaining: dict[str, int] = {}
    we_owe_reserved: dict[str, int] = {}
    for row in rows:
        product_id = str(row.get("productId", ""))
        if not product_id:
            continue
        sk = str(row.get("sk", ""))
        if sk.startswith("BAL#"):
            balances[product_id] = _balance_from_item(product_id, row)
        elif sk.startswith("CUSTODY#"):
            custody_rows.append(dict(row))
        else:
            _record_open_ledger_row(row, sk, product_id, assigned_open, we_owe_remaining, we_owe_reserved)
    return balances, custody_rows, assigned_open, we_owe_remaining, we_owe_reserved


def _add_order_line_unfulfilled(totals: dict[str, int], line: Any) -> None:
    if not isinstance(line, Mapping) or not line.get("productId"):
        return
    remaining = max(0, _as_int(line.get("quantity")) - _as_int(line.get("fulfilledQuantity")))
    if remaining > 0:
        product_id = str(line["productId"])
        totals[product_id] = totals.get(product_id, 0) + remaining


def _aggregate_unfulfilled_orders(orders: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for order in orders:
        for line in order.get("lineItems") or []:
            _add_order_line_unfulfilled(totals, line)
    return totals


def _ordered_product_ids(
    catalog_products: Mapping[str, Mapping[str, Any]],
    extra_ids: Sequence[str],
) -> list[str]:
    ordered = sorted(
        catalog_products.keys(),
        key=lambda pid: (
            _as_int(catalog_products[pid].get("sortOrder")),
            str(catalog_products[pid].get("productName", "")).casefold(),
            pid,
        ),
    )
    seen = set(ordered)
    extras = sorted({pid for pid in extra_ids if pid not in seen})
    return [*ordered, *extras]


def _member_sort_key(member: Mapping[str, Any]) -> tuple[int, str, str]:
    status_rank = 0 if member["status"] == "ACTIVE" else 1
    return status_rank, str(member["sellerName"]).casefold(), str(member["profileId"])


def _format_members_list(raw_members: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    members = [
        {
            "profileId": str(row["profileId"]),
            "campaignId": str(row.get("campaignId", "")),
            "sellerName": str(row.get("sellerName") or row["profileId"]),
            "status": str(row.get("status", "ACTIVE")),
            "version": _as_int(row.get("version"), 1),
            "joinedAt": str(row.get("joinedAt", "")),
        }
        for row in raw_members
        if row.get("profileId")
    ]
    members.sort(key=_member_sort_key)
    return members


def _format_custody_list(
    custody_rows: Sequence[Mapping[str, Any]],
    members_by_pid: Mapping[str, Mapping[str, Any]],
    product_names: Mapping[str, str],
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in custody_rows:
        qty = _as_int(row.get("withScoutQty"))
        if qty <= 0:
            continue
        profile_id = str(row["profileId"])
        product_id = str(row["productId"])
        member = members_by_pid.get(profile_id, {})
        items.append(
            {
                "profileId": profile_id,
                "campaignId": str(row.get("campaignId", "")),
                "sellerName": str(member.get("sellerName") or profile_id),
                "memberStatus": str(member.get("status", "REMOVED")),
                "productId": product_id,
                "productName": product_names.get(product_id, product_id),
                "withScoutQty": qty,
                "version": _as_int(row.get("version")),
            }
        )
    items.sort(
        key=lambda item: (
            0 if item["memberStatus"] == "ACTIVE" else 1,
            str(item["sellerName"]).casefold(),
            str(item["productName"]).casefold(),
        )
    )
    return items


def _sum_custody_by_product(custody_rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for row in custody_rows:
        product_id = str(row["productId"])
        totals[product_id] = totals.get(product_id, 0) + max(0, _as_int(row.get("withScoutQty")))
    return totals


def _build_product_positions(
    catalog_products: Mapping[str, Mapping[str, Any]],
    product_ids: Sequence[str],
    product_names: Mapping[str, str],
    balances: Mapping[str, inv_d.ProductBalance],
    assigned_open: Mapping[str, int],
    with_scout_by_product: Mapping[str, int],
    unfulfilled_orders: Mapping[str, int],
    we_owe_remaining: Mapping[str, int],
    we_owe_reserved: Mapping[str, int],
) -> list[dict[str, Any]]:
    return [
        {
            **inv_d.compute_product_position(
                product_id=pid,
                product_name=product_names[pid],
                price_cents=_as_int(catalog_products.get(pid, {}).get("priceCents")),
                balance=balances.get(pid),
                assigned_open_qty=assigned_open.get(pid, 0),
                with_scout_qty=with_scout_by_product.get(pid, 0),
                unfulfilled_individual_order_qty=unfulfilled_orders.get(pid, 0),
                open_we_owe_remaining_qty=we_owe_remaining.get(pid, 0),
                open_we_owe_reserved_qty=we_owe_reserved.get(pid, 0),
            ).to_dict(),
            "inCatalog": pid in catalog_products,
        }
        for pid in product_ids
    ]


def _product_name_lookup(
    catalog_products: Mapping[str, Mapping[str, Any]],
    product_ids: Sequence[str],
) -> dict[str, str]:
    return {pid: str(catalog_products.get(pid, {}).get("productName") or pid) for pid in product_ids}


def get_unit_campaign_inventory(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    unit_meta, unit_campaign = _require_unit_campaign_admin(
        req.caller_account_id,
        req.path_params["unitCampaignId"],
    )
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    catalog = _load_catalog(str(unit_campaign["catalogId"]))
    catalog_products = _catalog_products_map(catalog)
    ledger_rows = query_all_items(
        tables.unit_campaign_ledger,
        {"KeyConditionExpression": Key("pk").eq(unit_campaign_pk), "ConsistentRead": True},
    )
    orders = query_all_items(
        tables.orders,
        {"IndexName": _UNIT_ORDERS_GSI, "KeyConditionExpression": Key("unitCampaignId").eq(unit_campaign_pk)},
    )
    members = _format_members_list(_load_uc_members(unit_campaign_pk))
    members_by_pid = {member["profileId"]: member for member in members}
    balances, custody_rows, assigned_open, we_owe_remaining, we_owe_reserved = _partition_ledger_rows(ledger_rows)
    unfulfilled_orders = _aggregate_unfulfilled_orders(orders)
    with_scout_by_product = _sum_custody_by_product(custody_rows)
    extra_product_ids = [
        *balances.keys(),
        *with_scout_by_product.keys(),
        *unfulfilled_orders.keys(),
        *assigned_open.keys(),
        *we_owe_remaining.keys(),
    ]
    product_ids = _ordered_product_ids(catalog_products, extra_product_ids)
    product_names = _product_name_lookup(catalog_products, product_ids)
    products = _build_product_positions(
        catalog_products,
        product_ids,
        product_names,
        balances,
        assigned_open,
        with_scout_by_product,
        unfulfilled_orders,
        we_owe_remaining,
        we_owe_reserved,
    )
    council_need_basis = str(unit_meta.get("councilNeedBasis", "PHYSICAL_STOCK"))
    return json_response(
        {
            "unit": {
                "unitId": str(unit_meta["unitId"]),
                "displayName": str(unit_meta.get("displayName", "")),
                "councilNeedBasis": council_need_basis,
            },
            "unitCampaign": {
                "unitCampaignId": unit_campaign_pk,
                "unitId": str(unit_campaign["unitId"]),
                "campaignName": str(unit_campaign.get("campaignName", "")),
                "campaignYear": _as_int(unit_campaign.get("campaignYear")),
                "catalogId": str(unit_campaign["catalogId"]),
                "catalogName": str(catalog.get("catalogName", "")),
                "isActive": unit_campaign.get("isActive", True) is not False,
                "version": _as_int(unit_campaign.get("version"), 1),
            },
            "councilNeedBasis": council_need_basis,
            "products": products,
            "custodyBalances": _format_custody_list(custody_rows, members_by_pid, product_names),
            "members": members,
        }
    )


def record_receipt(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    _, unit_campaign = _require_unit_campaign_admin(
        req.caller_account_id,
        req.path_params["unitCampaignId"],
    )
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    quantity = inv_d.validate_positive_qty(body.get("quantity"), label="quantity")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    expected_version = inv_d.validate_expected_version(body.get("expectedVersion"), default=0)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    replay = _check_idempotency_replay(req.caller_account_id, "recordReceipt", unit_campaign_pk, idempotency_key, body)
    if replay is not None:
        return json_response(replay, status_code=201)
    balance = _balance_from_item(product_id, _get_ledger_item(unit_campaign_pk, f"BAL#{product_id}"))
    _assert_version_matches(balance.version, expected_version)
    now = _utc_now_iso()
    uow = TransactUnitOfWork()
    if expected_version == 0:
        balance_item = _append_balance_put(
            uow, unit_campaign_pk, product_id, kernel_physical_qty=quantity, council_on_order_qty=0, now=now
        )
    else:
        balance_item = _append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=quantity, now=now)
    movement_item = _build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="RECEIPT",
        product_id=product_id,
        quantity_delta=quantity,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = _commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="recordReceipt",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={"balance": _format_balance(balance_item), "movement": _format_movement(movement_item)},
    )
    return json_response(result, status_code=201)


def record_adjustment(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    _, unit_campaign = _require_unit_campaign_admin(
        req.caller_account_id,
        req.path_params["unitCampaignId"],
    )
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    quantity_delta = inv_d.validate_non_zero_delta(body.get("quantityDelta"), label="quantityDelta")
    reason = inv_d.validate_reason(body.get("reason"), required=True)
    expected_version = inv_d.validate_expected_version(body.get("expectedVersion"), default=0)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    replay = _check_idempotency_replay(
        req.caller_account_id, "recordAdjustment", unit_campaign_pk, idempotency_key, body
    )
    if replay is not None:
        return json_response(replay, status_code=201)
    balance = _balance_from_item(product_id, _get_ledger_item(unit_campaign_pk, f"BAL#{product_id}"))
    _assert_version_matches(balance.version, expected_version)
    if quantity_delta < 0:
        _assert_sellable_available(balance, -quantity_delta)
    now = _utc_now_iso()
    uow = TransactUnitOfWork()
    if expected_version == 0:
        balance_item = _append_balance_put(
            uow, unit_campaign_pk, product_id, kernel_physical_qty=quantity_delta, council_on_order_qty=0, now=now
        )
    else:
        balance_item = _append_balance_delta_update(
            uow, unit_campaign_pk, balance, quantity_delta=quantity_delta, now=now
        )
    movement_item = _build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="ADJUSTMENT",
        product_id=product_id,
        quantity_delta=quantity_delta,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = _commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="recordAdjustment",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={"balance": _format_balance(balance_item), "movement": _format_movement(movement_item)},
    )
    return json_response(result, status_code=201)


def _append_council_on_order_write(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    balance: inv_d.ProductBalance,
    *,
    expected_version: int,
    new_qty: int,
    now: str,
) -> dict[str, Any]:
    if expected_version == 0:
        return _append_balance_put(
            uow, unit_campaign_pk, balance.product_id, kernel_physical_qty=0, council_on_order_qty=new_qty, now=now
        )
    cond_expr, cond_vals = expected_version_condition(expected_version)
    uow.update(
        tables.unit_campaign_ledger.table_name,
        {"pk": unit_campaign_pk, "sk": f"BAL#{balance.product_id}"},
        "SET councilOnOrderQty = :qty, version = version + :one, updatedAt = :now",
        condition_expression=cond_expr,
        expression_attribute_values={**cond_vals, ":qty": new_qty, ":one": 1, ":now": now},
    )
    return {
        "productId": balance.product_id,
        "kernelPhysicalQty": balance.kernel_physical_qty,
        "soldInPossessionQty": balance.sold_in_possession_qty,
        "councilOnOrderQty": new_qty,
        "version": expected_version + 1,
        "updatedAt": now,
    }


def update_council_on_order(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    _, unit_campaign = _require_unit_campaign_admin(
        req.caller_account_id,
        req.path_params["unitCampaignId"],
    )
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    new_qty = inv_d.validate_non_negative_qty(body.get("councilOnOrderQty"), label="councilOnOrderQty")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    expected_version = inv_d.validate_expected_version(body.get("expectedVersion"), default=0)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    replay = _check_idempotency_replay(
        req.caller_account_id, "updateCouncilOnOrder", unit_campaign_pk, idempotency_key, body
    )
    if replay is not None:
        return json_response(replay)
    balance = _balance_from_item(product_id, _get_ledger_item(unit_campaign_pk, f"BAL#{product_id}"))
    _assert_version_matches(balance.version, expected_version)
    now = _utc_now_iso()
    uow = TransactUnitOfWork()
    balance_item = _append_council_on_order_write(
        uow, unit_campaign_pk, balance, expected_version=expected_version, new_qty=new_qty, now=now
    )
    movement_item = _build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="COUNCIL_ON_ORDER_UPDATED",
        product_id=product_id,
        quantity_delta=new_qty - balance.council_on_order_qty,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
        new_council_on_order_qty=new_qty,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = _commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="updateCouncilOnOrder",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={"balance": _format_balance(balance_item), "movement": _format_movement(movement_item)},
    )
    return json_response(result)


def _validate_active_issue_member(
    unit_campaign: Mapping[str, Any],
    unit_campaign_pk: str,
    profile_id: str,
) -> dict[str, Any]:
    if unit_campaign.get("isActive", True) is False:
        raise AppError(
            ErrorCode.CONFLICT,
            "Unit Campaign is inactive",
            details={"subcode": "UNIT_CAMPAIGN_INACTIVE"},
        )
    member = _load_member_item(unit_campaign_pk, profile_id)
    if member.get("status") != "ACTIVE":
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot issue custody to a removed Scout",
            details={"subcode": "SCOUT_NOT_ACTIVE"},
        )
    return member


def _custody_item_version(custody: Mapping[str, Any] | None) -> int:
    return _as_int(custody.get("version")) if custody is not None else 0


def _write_custody_issue_item(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    custody: Mapping[str, Any] | None,
    profile_id: str,
    campaign_id: str,
    product_id: str,
    *,
    quantity: int,
    now: str,
) -> dict[str, Any]:
    if custody is None:
        return _append_custody_put(
            uow, unit_campaign_pk, profile_id, campaign_id, product_id, quantity=quantity, now=now
        )
    return _append_custody_delta_update(uow, unit_campaign_pk, custody, quantity_delta=quantity, now=now)


def _write_return_balance_item(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    balance: inv_d.ProductBalance,
    *,
    expected_balance_version: int,
    quantity: int,
    now: str,
) -> dict[str, Any]:
    if expected_balance_version == 0:
        return _append_balance_put(
            uow, unit_campaign_pk, balance.product_id, kernel_physical_qty=quantity, council_on_order_qty=0, now=now
        )
    return _append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=quantity, now=now)


def _load_custody_for_return(unit_campaign_pk: str, profile_id: str, product_id: str, quantity: int) -> dict[str, Any]:
    custody = _get_ledger_item(unit_campaign_pk, f"CUSTODY#{profile_id}#{product_id}")
    if custody is None or _as_int(custody.get("withScoutQty")) < quantity:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient Scout custody quantity",
            details={"subcode": "INSUFFICIENT_CUSTODY_STOCK"},
        )
    return custody


def issue_custody(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    _, unit_campaign = _require_unit_campaign_admin(
        req.caller_account_id,
        req.path_params["unitCampaignId"],
    )
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    profile_id = _require_profile_id(body.get("profileId"))
    product_id = _require_non_blank_str(body.get("productId"), "productId")
    quantity = inv_d.validate_positive_qty(body.get("quantity"), label="quantity")
    expected_balance_version = inv_d.validate_expected_version(
        body.get("expectedBalanceVersion"), label="expectedBalanceVersion", default=0
    )
    expected_custody_version = inv_d.validate_expected_version(
        body.get("expectedCustodyVersion"), label="expectedCustodyVersion", default=0
    )
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    replay = _check_idempotency_replay(req.caller_account_id, "issueCustody", unit_campaign_pk, idempotency_key, body)
    if replay is not None:
        return json_response(replay, status_code=201)
    member = _validate_active_issue_member(unit_campaign, unit_campaign_pk, profile_id)
    balance = _balance_from_item(product_id, _get_ledger_item(unit_campaign_pk, f"BAL#{product_id}"))
    custody = _get_ledger_item(unit_campaign_pk, f"CUSTODY#{profile_id}#{product_id}")
    _assert_version_matches(balance.version, expected_balance_version)
    _assert_version_matches(_custody_item_version(custody), expected_custody_version)
    _assert_sellable_available(balance, quantity)
    now = _utc_now_iso()
    uow = TransactUnitOfWork()
    balance_item = _append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=-quantity, now=now)
    custody_item = _write_custody_issue_item(
        uow,
        unit_campaign_pk,
        custody,
        profile_id,
        str(member["campaignId"]),
        product_id,
        quantity=quantity,
        now=now,
    )
    movement_item = _build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="CUSTODY_ISSUE",
        product_id=product_id,
        quantity_delta=-quantity,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
        profile_id=profile_id,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = _commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="issueCustody",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={
            "balance": _format_balance(balance_item),
            "custody": _format_custody(custody_item),
            "movement": _format_movement(movement_item),
        },
    )
    return json_response(result, status_code=201)


def return_custody(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    _, unit_campaign = _require_unit_campaign_admin(
        req.caller_account_id,
        req.path_params["unitCampaignId"],
    )
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    profile_id = _require_profile_id(body.get("profileId"))
    product_id = _require_non_blank_str(body.get("productId"), "productId")
    quantity = inv_d.validate_positive_qty(body.get("quantity"), label="quantity")
    expected_balance_version = inv_d.validate_expected_version(
        body.get("expectedBalanceVersion"), label="expectedBalanceVersion", default=0
    )
    expected_custody_version = inv_d.validate_expected_version(
        body.get("expectedCustodyVersion"), label="expectedCustodyVersion", default=0
    )
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    replay = _check_idempotency_replay(req.caller_account_id, "returnCustody", unit_campaign_pk, idempotency_key, body)
    if replay is not None:
        return json_response(replay, status_code=201)
    custody = _load_custody_for_return(unit_campaign_pk, profile_id, product_id, quantity)
    balance = _balance_from_item(product_id, _get_ledger_item(unit_campaign_pk, f"BAL#{product_id}"))
    _assert_version_matches(balance.version, expected_balance_version)
    _assert_version_matches(_as_int(custody.get("version")), expected_custody_version)
    now = _utc_now_iso()
    uow = TransactUnitOfWork()
    custody_item = _append_custody_delta_update(uow, unit_campaign_pk, custody, quantity_delta=-quantity, now=now)
    balance_item = _write_return_balance_item(
        uow,
        unit_campaign_pk,
        balance,
        expected_balance_version=expected_balance_version,
        quantity=quantity,
        now=now,
    )
    movement_item = _build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="CUSTODY_RETURN",
        product_id=product_id,
        quantity_delta=quantity,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
        profile_id=profile_id,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = _commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="returnCustody",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={
            "balance": _format_balance(balance_item),
            "custody": _format_custody(custody_item),
            "movement": _format_movement(movement_item),
        },
    )
    return json_response(result, status_code=201)


def list_movements(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    _, unit_campaign = _require_unit_campaign_admin(
        req.caller_account_id,
        req.path_params["unitCampaignId"],
    )
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    limit = _parse_limit(req)
    start_key = _decode_movements_cursor(req.query_params.get("nextToken"), unit_campaign_pk)
    query_kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(unit_campaign_pk) & Key("sk").begins_with("MOV#"),
        "ScanIndexForward": False,
        "ConsistentRead": True,
        "Limit": limit,
    }
    if start_key is not None:
        query_kwargs["ExclusiveStartKey"] = start_key
    response = tables.unit_campaign_ledger.query(**query_kwargs)
    return json_response(
        {
            "movements": [_format_movement(row) for row in response.get("Items") or []],
            "nextToken": _encode_cursor(response.get("LastEvaluatedKey")),
        }
    )


def _member_seller_names_map(unit_campaign_pk: str) -> dict[str, str]:
    return {
        str(member["profileId"]): str(member.get("sellerName", ""))
        for member in _load_uc_members(unit_campaign_pk)
        if member.get("profileId")
    }


def list_unit_orders(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    _, unit_campaign = _require_unit_campaign_admin(
        req.caller_account_id,
        req.path_params["unitCampaignId"],
    )
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    limit = _parse_limit(req)
    start_key = _decode_unit_orders_cursor(req.query_params.get("nextToken"), unit_campaign_pk)
    query_kwargs: dict[str, Any] = {
        "IndexName": _UNIT_ORDERS_GSI,
        "KeyConditionExpression": Key("unitCampaignId").eq(unit_campaign_pk),
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if start_key is not None:
        query_kwargs["ExclusiveStartKey"] = start_key
    response = tables.orders.query(**query_kwargs)
    seller_names = _member_seller_names_map(unit_campaign_pk)
    projected = [
        ord_d.project_unit_order_redacted(
            row,
            seller_name_fallback=seller_names.get(str(row.get("profileId", "")), ""),
        )
        for row in response.get("Items") or []
    ]
    return json_response(
        {
            "orders": projected,
            "nextToken": _encode_cursor(response.get("LastEvaluatedKey")),
        }
    )


def _deduct_kernel_stock(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    product_id: str,
    quantity: int,
    *,
    explicit_balance_version: int | None,
    now: str,
) -> int:
    balance = _balance_from_item(product_id, _get_ledger_item(unit_campaign_pk, f"BAL#{product_id}"))
    expected_version = balance.version if explicit_balance_version is None else explicit_balance_version
    _assert_version_matches(balance.version, expected_version)
    _assert_sellable_available(balance, quantity)
    _append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=-quantity, now=now)
    return -quantity


def _deduct_custody_stock(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    profile_id: str,
    product_id: str,
    quantity: int,
    *,
    explicit_custody_version: int | None,
    now: str,
) -> int:
    custody = _load_custody_for_return(unit_campaign_pk, profile_id, product_id, quantity)
    actual_version = _as_int(custody.get("version"))
    expected_version = actual_version if explicit_custody_version is None else explicit_custody_version
    _assert_version_matches(actual_version, expected_version)
    _append_custody_delta_update(uow, unit_campaign_pk, custody, quantity_delta=-quantity, now=now)
    return -quantity


def _apply_fulfillment_stock_delta(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    order: Mapping[str, Any],
    plan: ord_d.LineFulfillmentPlan,
    *,
    explicit_balance_version: int | None,
    explicit_custody_version: int | None,
    now: str,
) -> int:
    if plan.source == "KERNEL_STOCK":
        return _deduct_kernel_stock(
            uow,
            unit_campaign_pk,
            plan.product_id,
            plan.quantity,
            explicit_balance_version=explicit_balance_version,
            now=now,
        )
    if plan.source == "SCOUT_CUSTODY":
        return _deduct_custody_stock(
            uow,
            unit_campaign_pk,
            str(order.get("profileId", "")),
            plan.product_id,
            plan.quantity,
            explicit_custody_version=explicit_custody_version,
            now=now,
        )
    return 0


def fulfill_unit_order(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    _, unit_campaign = _require_unit_campaign_admin(
        req.caller_account_id,
        req.path_params["unitCampaignId"],
    )
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    order = _load_unit_order(unit_campaign_pk, req.path_params["orderId"])
    body = _require_dict_body(req.json_body)
    line_item_id = _require_non_blank_str(body.get("lineItemId"), "lineItemId")
    source = inv_d.validate_fulfillment_source(body.get("source"))
    quantity = inv_d.validate_positive_qty(body.get("quantity"), label="quantity")
    expected_fv = inv_d.validate_expected_version(
        body.get("expectedFulfillmentVersion"), label="expectedFulfillmentVersion"
    )
    explicit_balance_version = _optional_expected_version(body.get("expectedBalanceVersion"), "expectedBalanceVersion")
    explicit_custody_version = _optional_expected_version(body.get("expectedCustodyVersion"), "expectedCustodyVersion")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    idem_payload = {"orderId": str(order["orderId"]), **body}
    replay = _check_idempotency_replay(
        req.caller_account_id, "fulfillOrder", unit_campaign_pk, idempotency_key, idem_payload
    )
    if replay is not None:
        return json_response(replay)
    current_fv = _as_int(order.get("fulfillmentVersion"))
    _assert_version_matches(current_fv, expected_fv, _ORDER_VERSION_MISMATCH_MSG)
    now = _utc_now_iso()
    actor_label = _actor_label(req)
    movement_id = str(uuid.uuid4())
    fulfillment_id = str(uuid.uuid4())
    plan = ord_d.plan_line_fulfillment(
        order,
        line_item_id=line_item_id,
        source=source,
        quantity=quantity,
        actor_account_id=req.caller_account_id,
        actor_label=actor_label,
        created_at=now,
        reason=reason,
        fulfillment_id=fulfillment_id,
        movement_id=movement_id,
    )
    uow = TransactUnitOfWork()
    _append_order_fulfillment_update(
        uow,
        order,
        unit_campaign_pk,
        updated_lines=plan.updated_lines,
        updated_fulfillments=plan.updated_fulfillments,
        expected_version=expected_fv,
        next_version=plan.next_fulfillment_version,
        now=now,
    )
    movement_delta = _apply_fulfillment_stock_delta(
        uow,
        unit_campaign_pk,
        order,
        plan,
        explicit_balance_version=explicit_balance_version,
        explicit_custody_version=explicit_custody_version,
        now=now,
    )
    movement_item = _build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type=_MOVEMENT_TYPES_BY_SOURCE[plan.source],
        product_id=plan.product_id,
        quantity_delta=movement_delta,
        actor_account_id=req.caller_account_id,
        actor_label=actor_label,
        reason=reason,
        occurred_at=now,
        movement_id=movement_id,
        profile_id=str(order.get("profileId", "")),
        order_id=str(order["orderId"]),
        line_item_id=line_item_id,
        fulfillment_id=fulfillment_id,
        source=plan.source,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    updated_order = {
        **order,
        "lineItems": plan.updated_lines,
        "fulfillments": plan.updated_fulfillments,
        "fulfillmentVersion": plan.next_fulfillment_version,
    }
    redacted_order = ord_d.project_unit_order_redacted(
        updated_order,
        seller_name_fallback=_member_seller_name(unit_campaign_pk, str(order.get("profileId", ""))),
    )
    result = _commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="fulfillOrder",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=idem_payload,
        result_payload={"order": redacted_order, "fulfillment": plan.new_fulfillment},
        conflict_message=_ORDER_VERSION_MISMATCH_MSG,
    )
    return json_response(result)


def _restore_kernel_stock(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    product_id: str,
    quantity: int,
    *,
    explicit_balance_version: int | None,
    now: str,
) -> int:
    balance = _balance_from_item(product_id, _get_ledger_item(unit_campaign_pk, f"BAL#{product_id}"))
    expected_version = balance.version if explicit_balance_version is None else explicit_balance_version
    _assert_version_matches(balance.version, expected_version)
    if expected_version == 0:
        _append_balance_put(
            uow, unit_campaign_pk, product_id, kernel_physical_qty=quantity, council_on_order_qty=0, now=now
        )
    else:
        _append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=quantity, now=now)
    return quantity


def _restore_custody_stock(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    profile_id: str,
    campaign_id: str,
    product_id: str,
    quantity: int,
    *,
    explicit_custody_version: int | None,
    now: str,
) -> int:
    custody = _get_ledger_item(unit_campaign_pk, f"CUSTODY#{profile_id}#{product_id}")
    actual_version = _custody_item_version(custody)
    expected_version = actual_version if explicit_custody_version is None else explicit_custody_version
    _assert_version_matches(actual_version, expected_version)
    if custody is None:
        _append_custody_put(uow, unit_campaign_pk, profile_id, campaign_id, product_id, quantity=quantity, now=now)
    else:
        _append_custody_delta_update(uow, unit_campaign_pk, custody, quantity_delta=quantity, now=now)
    return quantity


def _apply_reversal_stock_delta(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    order: Mapping[str, Any],
    plan: ord_d.ReversalPlan,
    *,
    explicit_balance_version: int | None,
    explicit_custody_version: int | None,
    now: str,
) -> int:
    if plan.stock_restore_source == "KERNEL_STOCK":
        return _restore_kernel_stock(
            uow,
            unit_campaign_pk,
            plan.product_id,
            plan.quantity,
            explicit_balance_version=explicit_balance_version,
            now=now,
        )
    if plan.stock_restore_source == "SCOUT_CUSTODY":
        return _restore_custody_stock(
            uow,
            unit_campaign_pk,
            str(order.get("profileId", "")),
            str(order.get("campaignId", "")),
            plan.product_id,
            plan.quantity,
            explicit_custody_version=explicit_custody_version,
            now=now,
        )
    return 0


def reverse_unit_order_fulfillment(req: HttpRequest) -> HttpResponse:
    assert req.caller_account_id is not None
    _, unit_campaign = _require_unit_campaign_admin(
        req.caller_account_id,
        req.path_params["unitCampaignId"],
    )
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    order = _load_unit_order(unit_campaign_pk, req.path_params["orderId"])
    target_fulfillment_id = _require_non_blank_str(req.path_params["fulfillmentId"], "fulfillmentId")
    body = _require_dict_body(req.json_body)
    expected_fv = inv_d.validate_expected_version(
        body.get("expectedFulfillmentVersion"), label="expectedFulfillmentVersion"
    )
    explicit_balance_version = _optional_expected_version(body.get("expectedBalanceVersion"), "expectedBalanceVersion")
    explicit_custody_version = _optional_expected_version(body.get("expectedCustodyVersion"), "expectedCustodyVersion")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    idem_payload = {
        "orderId": str(order["orderId"]),
        "fulfillmentId": target_fulfillment_id,
        **body,
    }
    replay = _check_idempotency_replay(
        req.caller_account_id, "reverseFulfillment", unit_campaign_pk, idempotency_key, idem_payload
    )
    if replay is not None:
        return json_response(replay)
    current_fv = _as_int(order.get("fulfillmentVersion"))
    _assert_version_matches(current_fv, expected_fv, _ORDER_VERSION_MISMATCH_MSG)
    now = _utc_now_iso()
    actor_label = _actor_label(req)
    movement_id = str(uuid.uuid4())
    reversal_id = str(uuid.uuid4())
    plan = ord_d.plan_fulfillment_reversal(
        order,
        target_fulfillment_id=target_fulfillment_id,
        actor_account_id=req.caller_account_id,
        actor_label=actor_label,
        created_at=now,
        reason=reason,
        reversal_id=reversal_id,
        movement_id=movement_id,
    )
    uow = TransactUnitOfWork()
    _append_order_fulfillment_update(
        uow,
        order,
        unit_campaign_pk,
        updated_lines=plan.updated_lines,
        updated_fulfillments=plan.updated_fulfillments,
        expected_version=expected_fv,
        next_version=plan.next_fulfillment_version,
        now=now,
    )
    movement_delta = _apply_reversal_stock_delta(
        uow,
        unit_campaign_pk,
        order,
        plan,
        explicit_balance_version=explicit_balance_version,
        explicit_custody_version=explicit_custody_version,
        now=now,
    )
    movement_item = _build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="ORDER_FULFILLMENT_REVERSAL",
        product_id=plan.product_id,
        quantity_delta=movement_delta,
        actor_account_id=req.caller_account_id,
        actor_label=actor_label,
        reason=reason,
        occurred_at=now,
        movement_id=movement_id,
        profile_id=str(order.get("profileId", "")),
        order_id=str(order["orderId"]),
        line_item_id=str(plan.reversal_record["lineItemId"]),
        fulfillment_id=reversal_id,
        source=plan.stock_restore_source,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    updated_order = {
        **order,
        "lineItems": plan.updated_lines,
        "fulfillments": plan.updated_fulfillments,
        "fulfillmentVersion": plan.next_fulfillment_version,
    }
    redacted_order = ord_d.project_unit_order_redacted(
        updated_order,
        seller_name_fallback=_member_seller_name(unit_campaign_pk, str(order.get("profileId", ""))),
    )
    result = _commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="reverseFulfillment",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=idem_payload,
        result_payload={"order": redacted_order, "reversal": plan.reversal_record},
        conflict_message=_ORDER_VERSION_MISMATCH_MSG,
    )
    return json_response(result)


_ROUTE_TABLE = (
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}", get_unit_campaign_inventory),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/receipts", record_receipt),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/adjustments", record_adjustment),
    ("PATCH", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/council-on-order", update_council_on_order),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/custody/issue", issue_custody),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/custody/return", return_custody),
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/movements", list_movements),
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/unit-orders", list_unit_orders),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfill", fulfill_unit_order),
    (
        "POST",
        "/api/v1/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfillments/{fulfillmentId}/reverse",
        reverse_unit_order_fulfillment,
    ),
)

for _method, _pattern, _handler in _ROUTE_TABLE:
    router.route(_method, _pattern, auth="cognito", require_mfa=False, cache_control="no-store")(_handler)

register_ui_routes(router)

lambda_handler = router.as_lambda_handler()
