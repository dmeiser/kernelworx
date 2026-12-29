from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from storage.uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.pagination import query_all_items
        from .uow import IdempotencyGuard, TransactUnitOfWork, expected_version_condition

VERSION_MISMATCH_MSG = "Inventory was modified concurrently — please refresh and try again"
_MOVEMENT_OPTIONAL_STRING_FIELDS: tuple[str, ...] = ("orderId", "lineItemId", "fulfillmentId", "source")


def _is_integral_decimal(value: Any) -> bool:
    return isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value()


def as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if _is_integral_decimal(value):
        return int(value)
    return default


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def balance_sk(product_id: str) -> str:
    return f"BAL#{product_id}"


def custody_sk(profile_id: str, product_id: str) -> str:
    return f"CUSTODY#{profile_id}#{product_id}"


def movement_sk(occurred_at: str, movement_id: str) -> str:
    return f"MOV#{occurred_at}#{movement_id}"


def get_ledger_item(unit_campaign_pk: str, sk: str) -> dict[str, Any] | None:
    item = tables.unit_campaign_ledger.get_item(
        Key={"pk": unit_campaign_pk, "sk": sk},
        ConsistentRead=True,
    ).get("Item")
    return dict(item) if isinstance(item, Mapping) else None


def balance_from_item(product_id: str, item: Mapping[str, Any] | None) -> inv_d.ProductBalance:
    if item is None:
        return inv_d.ProductBalance(product_id=product_id)
    return inv_d.ProductBalance(
        product_id=product_id,
        kernel_physical_qty=as_int(item.get("kernelPhysicalQty")),
        sold_in_possession_qty=as_int(item.get("soldInPossessionQty")),
        council_on_order_qty=as_int(item.get("councilOnOrderQty")),
        version=as_int(item.get("version")),
    )


def custody_item_version(custody: Mapping[str, Any] | None) -> int:
    return as_int(custody.get("version")) if custody is not None else 0


def query_ledger_prefix(unit_campaign_pk: str, prefix: str) -> list[dict[str, Any]]:
    return query_all_items(
        tables.unit_campaign_ledger,
        {
            "KeyConditionExpression": Key("pk").eq(unit_campaign_pk) & Key("sk").begins_with(prefix),
            "ConsistentRead": True,
        },
    )


def _parse_alloc_product_id(body: str) -> str:
    sep = "#EVENT#" if "#EVENT#" in body else "#"
    if sep not in body:
        return ""
    head, tail = body.rsplit(sep, 1)
    return head if tail else ""


def parse_product_id_from_sk(sk: str, prefix: str) -> str:
    if not sk.startswith(prefix):
        return ""
    body = sk[len(prefix) :]
    if prefix == "BAL#":
        return body
    if prefix == "ALLOC#":
        return _parse_alloc_product_id(body)
    return ""


def _row_product_id(row: Mapping[str, Any], sk: str) -> str:
    explicit = row.get("productId")
    if explicit:
        return str(explicit)
    if sk.startswith("BAL#"):
        return parse_product_id_from_sk(sk, "BAL#")
    return parse_product_id_from_sk(sk, "ALLOC#")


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
        assigned_open[product_id] = assigned_open.get(product_id, 0) + as_int(row.get("remainingQty"))
    elif sk.startswith("WE_OWE#"):
        we_owe_remaining[product_id] = we_owe_remaining.get(product_id, 0) + as_int(row.get("remainingQty"))
        we_owe_reserved[product_id] = we_owe_reserved.get(product_id, 0) + as_int(row.get("reservedQty"))


def partition_ledger_rows(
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
        sk = str(row.get("sk", ""))
        product_id = _row_product_id(row, sk)
        if not product_id:
            continue
        if sk.startswith("BAL#"):
            balances[product_id] = balance_from_item(product_id, row)
        elif sk.startswith("CUSTODY#"):
            custody_rows.append(dict(row))
        else:
            _record_open_ledger_row(row, sk, product_id, assigned_open, we_owe_remaining, we_owe_reserved)
    return balances, custody_rows, assigned_open, we_owe_remaining, we_owe_reserved


def _attach_optional_strings(item: dict[str, Any], pairs: Sequence[tuple[str, str | None]]) -> None:
    for key, value in pairs:
        if value:
            item[key] = value


def build_movement_item(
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
        "sk": movement_sk(occurred_at, resolved_id),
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
    # Store Scout profile under scoutProfileId so profileId-sk-index stays strictly sparse.
    _attach_optional_strings(
        item,
        (
            ("scoutProfileId", profile_id),
            ("orderId", order_id),
            ("lineItemId", line_item_id),
            ("fulfillmentId", fulfillment_id),
            ("source", source),
        ),
    )
    if new_council_on_order_qty is not None:
        item["newCouncilOnOrderQty"] = new_council_on_order_qty
    return item


def _resolve_movement_profile_id(item: Mapping[str, Any]) -> str:
    raw = item.get("scoutProfileId")
    if raw:
        return str(raw)
    legacy = item.get("profileId")
    return str(legacy) if legacy else ""


def format_movement(item: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "movementId": str(item["movementId"]),
        "unitCampaignId": str(item["unitCampaignId"]),
        "movementType": str(item["movementType"]),
        "productId": str(item["productId"]),
        "quantityDelta": as_int(item.get("quantityDelta")),
        "actorAccountId": str(item.get("actorAccountId", "")),
        "actorLabel": str(item.get("actorLabel", "")),
        "reason": str(item.get("reason", "")),
        "occurredAt": str(item.get("occurredAt", "")),
    }
    profile_id = _resolve_movement_profile_id(item)
    if profile_id:
        result["profileId"] = profile_id
    for field in _MOVEMENT_OPTIONAL_STRING_FIELDS:
        if item.get(field):
            result[field] = str(item[field])
    if item.get("newCouncilOnOrderQty") is not None:
        result["newCouncilOnOrderQty"] = as_int(item["newCouncilOnOrderQty"])
    return result


def check_idempotency_replay(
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


def commit_uow(
    uow: TransactUnitOfWork,
    *,
    actor_id: str,
    operation: str,
    unit_campaign_pk: str,
    idempotency_key: str | None,
    payload: Any,
    result_payload: dict[str, Any],
    conflict_subcode: str = "VERSION_MISMATCH",
    conflict_message: str = VERSION_MISMATCH_MSG,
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


def assert_version_matches(actual: int, expected: int, message: str = VERSION_MISMATCH_MSG) -> None:
    if actual != expected:
        raise AppError(ErrorCode.CONFLICT, message, details={"subcode": "VERSION_MISMATCH"})


def assert_sellable_available(balance: inv_d.ProductBalance, required_qty: int) -> None:
    sellable = balance.kernel_physical_qty - balance.sold_in_possession_qty
    if sellable < required_qty:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient sellable Kernel stock",
            details={"subcode": "INSUFFICIENT_SELLABLE_STOCK"},
        )


def load_custody_for_return(unit_campaign_pk: str, profile_id: str, product_id: str, quantity: int) -> dict[str, Any]:
    custody = get_ledger_item(unit_campaign_pk, custody_sk(profile_id, product_id))
    if custody is None:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient Scout custody quantity",
            details={"subcode": "INSUFFICIENT_CUSTODY_STOCK"},
        )
    if custody.get("profileId") != profile_id or custody.get("productId") != product_id:
        raise AppError(
            ErrorCode.CONFLICT,
            "Custody record key mismatch",
            details={"subcode": "CUSTODY_MISMATCH"},
        )
    if as_int(custody.get("withScoutQty")) < quantity:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient Scout custody quantity",
            details={"subcode": "INSUFFICIENT_CUSTODY_STOCK"},
        )
    return custody


def append_balance_put(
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
        "sk": balance_sk(product_id),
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


def append_balance_delta_update(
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
    uow.update(
        tables.unit_campaign_ledger.table_name,
        {"pk": unit_campaign_pk, "sk": balance_sk(balance.product_id)},
        "SET kernelPhysicalQty = kernelPhysicalQty + :delta, version = version + :one, updatedAt = :now",
        condition_expression=cond_expr,
        expression_attribute_values=values,
    )
    return {
        "productId": balance.product_id,
        "kernelPhysicalQty": balance.kernel_physical_qty + quantity_delta,
        "soldInPossessionQty": balance.sold_in_possession_qty,
        "councilOnOrderQty": balance.council_on_order_qty,
        "version": balance.version + 1,
        "updatedAt": now,
    }


def append_custody_put(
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
        "sk": custody_sk(profile_id, product_id),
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


def append_custody_delta_update(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    custody: Mapping[str, Any],
    *,
    quantity_delta: int,
    now: str,
) -> dict[str, Any]:
    current_version = as_int(custody.get("version"))
    current_qty = as_int(custody.get("withScoutQty"))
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
        {"pk": unit_campaign_pk, "sk": custody_sk(profile_id, product_id)},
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
