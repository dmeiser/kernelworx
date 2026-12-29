from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from .inventory import validate_fulfillment_source, validate_positive_qty, validate_reason

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.errors import AppError, ErrorCode
else:  # pragma: no cover
    try:
        from utils.errors import AppError, ErrorCode
    except ModuleNotFoundError:
        from ..utils.errors import AppError, ErrorCode

FULFILLMENT_MODES: frozenset[str] = frozenset({"STANDARD", "CONSUME_SCOUT_CUSTODY"})
_CUSTODY_SALE_REASON = "Door-to-door Scout custody sale"
MAX_EMBEDDED_FULFILLMENTS = 150

_ALLOWLISTED_FULFILLMENT_FIELDS = (
    "fulfillmentId",
    "recordType",
    "lineItemId",
    "productId",
    "quantity",
    "source",
    "movementId",
    "actorAccountId",
    "actorLabel",
    "createdAt",
    "reason",
)


@dataclass(frozen=True)
class CustodyConsumptionPlan:
    updated_lines: list[dict[str, Any]]
    new_fulfillments: list[dict[str, Any]]
    custody_decrements: dict[str, int]
    fulfillment_version: int
    any_shortage: bool


@dataclass(frozen=True)
class LineFulfillmentPlan:
    updated_lines: list[dict[str, Any]]
    updated_fulfillments: list[dict[str, Any]]
    new_fulfillment: dict[str, Any]
    next_fulfillment_version: int
    product_id: str
    quantity: int
    source: str


@dataclass(frozen=True)
class ReversalPlan:
    updated_lines: list[dict[str, Any]]
    updated_fulfillments: list[dict[str, Any]]
    reversal_record: dict[str, Any]
    next_fulfillment_version: int
    product_id: str
    quantity: int
    stock_restore_source: str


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


def validate_fulfillment_mode(raw: Any) -> str:
    if raw is None:
        return "STANDARD"
    if not isinstance(raw, str) or raw not in FULFILLMENT_MODES:
        raise AppError(ErrorCode.INVALID_INPUT, "fulfillmentMode must be STANDARD or CONSUME_SCOUT_CUSTODY")
    return raw


def _build_fulfillment_record(
    *,
    fulfillment_id: str,
    record_type: str,
    line_item_id: str,
    product_id: str,
    quantity: int,
    source: str,
    movement_id: str,
    actor_account_id: str,
    actor_label: str,
    created_at: str,
    reason: str,
    reversal_of_fulfillment_id: str | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "fulfillmentId": fulfillment_id,
        "recordType": record_type,
        "lineItemId": line_item_id,
        "productId": product_id,
        "quantity": quantity,
        "source": source,
        "movementId": movement_id,
        "actorAccountId": actor_account_id,
        "actorLabel": actor_label,
        "createdAt": created_at,
        "reason": reason,
    }
    if reversal_of_fulfillment_id is not None:
        record["reversalOfFulfillmentId"] = reversal_of_fulfillment_id
    return record


def _consume_line_custody(
    raw_line: Mapping[str, Any],
    remaining: dict[str, int],
    custody_decrements: dict[str, int],
    *,
    actor_account_id: str,
    actor_label: str,
    created_at: str,
    id_factory: Callable[[], str],
) -> tuple[dict[str, Any], dict[str, Any] | None, bool]:
    line_copy = dict(raw_line)
    product_id = str(line_copy.get("productId", ""))
    line_qty = max(0, _as_int(line_copy.get("quantity")))
    available = remaining.get(product_id, 0)
    consume = min(line_qty, available)
    line_copy["fulfilledQuantity"] = consume
    fulfillment: dict[str, Any] | None = None
    if consume > 0:
        remaining[product_id] = available - consume
        custody_decrements[product_id] = custody_decrements.get(product_id, 0) + consume
        fulfillment = _build_fulfillment_record(
            fulfillment_id=id_factory(),
            record_type="FULFILLMENT",
            line_item_id=str(line_copy.get("lineItemId", "")),
            product_id=product_id,
            quantity=consume,
            source="SCOUT_CUSTODY",
            movement_id=id_factory(),
            actor_account_id=actor_account_id,
            actor_label=actor_label,
            created_at=created_at,
            reason=_CUSTODY_SALE_REASON,
        )
    return line_copy, fulfillment, consume < line_qty


def _init_remaining_custody(custody_by_product: Mapping[str, int]) -> dict[str, int]:
    return {pid: max(0, _as_int(qty)) for pid, qty in custody_by_product.items()}


def _build_consumption_plan(
    results: Sequence[tuple[dict[str, Any], dict[str, Any] | None, bool]],
    custody_decrements: dict[str, int],
) -> CustodyConsumptionPlan:
    updated_lines: list[dict[str, Any]] = []
    new_fulfillments: list[dict[str, Any]] = []
    any_shortage = False
    for line_copy, rec, shortage in results:
        updated_lines.append(line_copy)
        if rec is not None:
            new_fulfillments.append(rec)
        if shortage:
            any_shortage = True
    return CustodyConsumptionPlan(
        updated_lines=updated_lines,
        new_fulfillments=new_fulfillments,
        custody_decrements=custody_decrements,
        fulfillment_version=min(1, len(new_fulfillments)),
        any_shortage=any_shortage,
    )


def plan_scout_custody_consumption(
    lines: Sequence[Mapping[str, Any]],
    custody_by_product: Mapping[str, int],
    *,
    actor_account_id: str,
    actor_label: str,
    created_at: str,
    id_factory: Callable[[], str],
) -> CustodyConsumptionPlan:
    """Plan door-to-door Scout custody consumption across order lines.

    ``id_factory`` is a zero-argument callable returning a unique string id. It
    is called twice per line with ``consume > 0``: first for ``fulfillmentId``,
    then for ``movementId``.
    """
    remaining = _init_remaining_custody(custody_by_product)
    custody_decrements: dict[str, int] = {}
    results = [
        _consume_line_custody(
            raw_line,
            remaining,
            custody_decrements,
            actor_account_id=actor_account_id,
            actor_label=actor_label,
            created_at=created_at,
            id_factory=id_factory,
        )
        for raw_line in lines
    ]
    return _build_consumption_plan(results, custody_decrements)


def _copy_mapping_list(raw_items: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_items, Sequence) or isinstance(raw_items, (str, bytes)):
        return []
    return [dict(item) for item in raw_items if isinstance(item, Mapping)]


def _find_line_by_id(lines: Sequence[dict[str, Any]], line_item_id: str) -> dict[str, Any] | None:
    for line in lines:
        if line.get("lineItemId") == line_item_id:
            return line
    return None


def _find_fulfillment_by_id(fulfillments: Sequence[dict[str, Any]], fulfillment_id: str) -> dict[str, Any] | None:
    for entry in fulfillments:
        if entry.get("fulfillmentId") == fulfillment_id:
            return entry
    return None


def _has_existing_reversal(fulfillments: Sequence[dict[str, Any]], target_fulfillment_id: str) -> bool:
    return any(
        entry.get("recordType") == "REVERSAL" and entry.get("reversalOfFulfillmentId") == target_fulfillment_id
        for entry in fulfillments
    )


def _embedded_fulfillment_count(fulfillments: Sequence[dict[str, Any]]) -> int:
    return sum(1 for entry in fulfillments if entry.get("recordType") == "FULFILLMENT")


def plan_line_fulfillment(
    order: Mapping[str, Any],
    *,
    line_item_id: str,
    source: str,
    quantity: int,
    actor_account_id: str,
    actor_label: str,
    created_at: str,
    reason: str,
    fulfillment_id: str,
    movement_id: str,
) -> LineFulfillmentPlan:
    validated_source = validate_fulfillment_source(source)
    validated_qty = validate_positive_qty(quantity, label="quantity")
    cleaned_reason = validate_reason(reason, required=False)

    updated_lines = _copy_mapping_list(order.get("lineItems"))
    target_line = _find_line_by_id(updated_lines, line_item_id)
    if target_line is None:
        raise AppError(ErrorCode.NOT_FOUND, "Order line item not found")

    current_fulfilled = _as_int(target_line.get("fulfilledQuantity"))
    remaining = _as_int(target_line.get("quantity")) - current_fulfilled
    if validated_qty > remaining:
        raise AppError(
            ErrorCode.CONFLICT,
            "Fulfillment quantity exceeds remaining unfulfilled quantity",
            details={"subcode": "OVER_FULFILLMENT"},
        )

    product_id = str(target_line.get("productId", ""))
    target_line["fulfilledQuantity"] = current_fulfilled + validated_qty
    new_fulfillment = _build_fulfillment_record(
        fulfillment_id=fulfillment_id,
        record_type="FULFILLMENT",
        line_item_id=line_item_id,
        product_id=product_id,
        quantity=validated_qty,
        source=validated_source,
        movement_id=movement_id,
        actor_account_id=actor_account_id,
        actor_label=actor_label,
        created_at=created_at,
        reason=cleaned_reason,
    )
    updated_fulfillments = _copy_mapping_list(order.get("fulfillments"))
    if _embedded_fulfillment_count(updated_fulfillments) >= MAX_EMBEDDED_FULFILLMENTS:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Order reached the maximum of {MAX_EMBEDDED_FULFILLMENTS} embedded fulfillments",
            details={"subcode": "FULFILLMENT_HISTORY_LIMIT"},
        )
    updated_fulfillments.append(new_fulfillment)
    return LineFulfillmentPlan(
        updated_lines=updated_lines,
        updated_fulfillments=updated_fulfillments,
        new_fulfillment=new_fulfillment,
        next_fulfillment_version=_as_int(order.get("fulfillmentVersion")) + 1,
        product_id=product_id,
        quantity=validated_qty,
        source=validated_source,
    )


def _validate_reversal_target(fulfillments: Sequence[dict[str, Any]], target_fulfillment_id: str) -> dict[str, Any]:
    target = _find_fulfillment_by_id(fulfillments, target_fulfillment_id)
    if target is None:
        raise AppError(ErrorCode.NOT_FOUND, "Fulfillment record not found")
    if target.get("recordType") == "REVERSAL":
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot reverse a reversal record",
            details={"subcode": "INVALID_REVERSAL_TARGET"},
        )
    if _has_existing_reversal(fulfillments, target_fulfillment_id):
        raise AppError(
            ErrorCode.CONFLICT,
            "Fulfillment has already been reversed",
            details={"subcode": "ALREADY_REVERSED"},
        )
    return target


def plan_fulfillment_reversal(
    order: Mapping[str, Any],
    *,
    target_fulfillment_id: str,
    actor_account_id: str,
    actor_label: str,
    created_at: str,
    reason: str,
    reversal_id: str,
    movement_id: str,
) -> ReversalPlan:
    cleaned_reason = validate_reason(reason, required=False)
    updated_fulfillments = _copy_mapping_list(order.get("fulfillments"))
    target = _validate_reversal_target(updated_fulfillments, target_fulfillment_id)

    updated_lines = _copy_mapping_list(order.get("lineItems"))
    line_item_id = str(target.get("lineItemId", ""))
    target_line = _find_line_by_id(updated_lines, line_item_id)
    if target_line is None:
        raise AppError(
            ErrorCode.CONFLICT,
            "Order line item for fulfillment is missing",
            details={"subcode": "FULFILLMENT_LINE_MISSING"},
        )

    target_qty = _as_int(target.get("quantity"))
    current_fulfilled = _as_int(target_line.get("fulfilledQuantity"))
    if current_fulfilled < target_qty:
        raise AppError(
            ErrorCode.CONFLICT,
            "Fulfilled quantity is less than reversal quantity",
            details={"subcode": "INSUFFICIENT_FULFILLED_QUANTITY"},
        )

    product_id = str(target.get("productId", ""))
    target_source = str(target.get("source", ""))
    target_line["fulfilledQuantity"] = current_fulfilled - target_qty
    reversal_record = _build_fulfillment_record(
        fulfillment_id=reversal_id,
        record_type="REVERSAL",
        line_item_id=line_item_id,
        product_id=product_id,
        quantity=target_qty,
        source=target_source,
        movement_id=movement_id,
        actor_account_id=actor_account_id,
        actor_label=actor_label,
        created_at=created_at,
        reason=cleaned_reason,
        reversal_of_fulfillment_id=target_fulfillment_id,
    )
    updated_fulfillments.append(reversal_record)
    return ReversalPlan(
        updated_lines=updated_lines,
        updated_fulfillments=updated_fulfillments,
        reversal_record=reversal_record,
        next_fulfillment_version=_as_int(order.get("fulfillmentVersion")) + 1,
        product_id=product_id,
        quantity=target_qty,
        stock_restore_source=target_source,
    )


def _project_redacted_line(line: Mapping[str, Any]) -> dict[str, Any]:
    quantity = _as_int(line.get("quantity"))
    fulfilled = _as_int(line.get("fulfilledQuantity"))
    return {
        "lineItemId": str(line.get("lineItemId", "")),
        "productId": str(line.get("productId", "")),
        "productName": str(line.get("productName", "")),
        "quantity": quantity,
        "fulfilledQuantity": fulfilled,
        "remainingQuantity": max(0, quantity - fulfilled),
    }


def _project_redacted_fulfillment(entry: Mapping[str, Any]) -> dict[str, Any]:
    projected: dict[str, Any] = {field: entry.get(field) for field in _ALLOWLISTED_FULFILLMENT_FIELDS}
    projected["quantity"] = _as_int(entry.get("quantity"))
    reversal_of = entry.get("reversalOfFulfillmentId")
    if reversal_of is not None:
        projected["reversalOfFulfillmentId"] = str(reversal_of)
    return projected


def project_unit_order_redacted(order: Mapping[str, Any], *, seller_name_fallback: str = "") -> dict[str, Any]:
    raw_lines = _copy_mapping_list(order.get("lineItems"))
    raw_fulfillments = _copy_mapping_list(order.get("fulfillments"))
    return {
        "orderId": str(order.get("orderId", "")),
        "campaignId": str(order.get("campaignId", "")),
        "profileId": str(order.get("profileId", "")),
        "sellerName": str(order.get("sellerName") or seller_name_fallback),
        "orderDate": str(order.get("orderDate", "")),
        "status": str(order.get("status", "")),
        "fulfillmentVersion": _as_int(order.get("fulfillmentVersion")),
        "totalAmountCents": _as_int(order.get("totalAmountCents")),
        "fulfillments": [_project_redacted_fulfillment(entry) for entry in raw_fulfillments],
        "lineItems": [_project_redacted_line(line) for line in raw_lines],
    }
