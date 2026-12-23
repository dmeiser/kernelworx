from __future__ import annotations

import heapq
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, cast

from .dynamodb import tables
from .errors import AppError, ErrorCode
from .ids import ensure_campaign_id, ensure_profile_id
from .mutations import put_new_item_action, wire_key, wire_value
from .pagination import _call_with_retry, query_all_items, query_all_items_iter, query_keyset_page
from .unit_models import (
    MAX_CAMPAIGN_ID_LENGTH,
    MAX_ID_LENGTH,
    MAX_ORDER_ID_LENGTH,
    invalid_input,
    normalize_key_id,
    normalize_required_text,
)

INVENTORY_PK_PREFIX = "UNIT_CAMPAIGN"
PRODUCT_SK_PREFIX = "PRODUCT"
BALANCE_SK_SUFFIX = "BALANCE"
ALLOCATION_SK_MARKER = "EVENT"
CUSTODY_SK_MARKER = "CUSTODY"
MOVEMENT_SK_MARKER = "MOVEMENT"
PRODUCT_KEY_PREFIX = f"{PRODUCT_SK_PREFIX}#"
MOVEMENT_SK_PREFIX = f"{MOVEMENT_SK_MARKER}#"


RECEIPT = "RECEIPT"
STOCK_ADJUSTMENT = "STOCK_ADJUSTMENT"
COUNCIL_ON_ORDER_ADJUST = "COUNCIL_ON_ORDER_ADJUST"
EVENT_ASSIGN = "EVENT_ASSIGN"
EVENT_MANUAL_REDUCE = "EVENT_MANUAL_REDUCE"
EVENT_AUTO_REDUCE = "EVENT_AUTO_REDUCE"
EVENT_IMMEDIATE_SALE = "EVENT_IMMEDIATE_SALE"
EVENT_RELEASE = "EVENT_RELEASE"
EVENT_RETURN_RECONCILE = "EVENT_RETURN_RECONCILE"
EVENT_RE_FINALIZE_ADJUST = "EVENT_RE_FINALIZE_ADJUST"
SCOUT_ISSUE = "SCOUT_ISSUE"
SCOUT_SALE_CONSUME = "SCOUT_SALE_CONSUME"
SCOUT_RETURN = "SCOUT_RETURN"
INDIVIDUAL_FULFILL = "INDIVIDUAL_FULFILL"
WE_OWE_RESERVE = "WE_OWE_RESERVE"
WE_OWE_RELEASE = "WE_OWE_RELEASE"
WE_OWE_FULFILL = "WE_OWE_FULFILL"
REVERSAL = "REVERSAL"

INVENTORY_MOVEMENT_TYPES: frozenset[str] = frozenset(
    {
        RECEIPT,
        STOCK_ADJUSTMENT,
        COUNCIL_ON_ORDER_ADJUST,
        EVENT_ASSIGN,
        EVENT_MANUAL_REDUCE,
        EVENT_AUTO_REDUCE,
        EVENT_IMMEDIATE_SALE,
        EVENT_RELEASE,
        EVENT_RETURN_RECONCILE,
        EVENT_RE_FINALIZE_ADJUST,
        SCOUT_ISSUE,
        SCOUT_SALE_CONSUME,
        SCOUT_RETURN,
        INDIVIDUAL_FULFILL,
        WE_OWE_RESERVE,
        WE_OWE_RELEASE,
        WE_OWE_FULFILL,
        REVERSAL,
    }
)

ALLOCATION_OPEN = "OPEN"
ALLOCATION_RELEASED = "RELEASED"
ALLOCATION_CANCELLED = "CANCELLED"

ALLOCATION_STATUSES: frozenset[str] = frozenset({ALLOCATION_OPEN, ALLOCATION_RELEASED, ALLOCATION_CANCELLED})

ALLOCATION_TRANSITIONS: dict[str, frozenset[str]] = {
    ALLOCATION_OPEN: frozenset({ALLOCATION_RELEASED, ALLOCATION_CANCELLED}),
    ALLOCATION_RELEASED: frozenset(),
    ALLOCATION_CANCELLED: frozenset(),
}


KERNEL_PHYSICAL_QTY = "kernelPhysicalQty"
SOLD_IN_POSSESSION_QTY = "soldInPossessionQty"
COUNCIL_ON_ORDER_QTY = "councilOnOrderQty"
WITH_SCOUT_QTY = "withScoutQty"
ALLOCATED_QTY = "allocatedQty"
SOLD_QTY = "soldQty"
RELEASED_QTY = "releasedQty"
REMAINING_QTY = "remainingQty"

VERSION_ATTRIBUTE = "version"
CREATED_AT_ATTRIBUTE = "createdAt"
UPDATED_AT_ATTRIBUTE = "updatedAt"
ENTITY_TYPE_ATTRIBUTE = "entityType"

BALANCE_ENTITY_TYPE = "InventoryBalance"
CUSTODY_ENTITY_TYPE = "ScoutCustodyBalance"
ALLOCATION_ENTITY_TYPE = "EventInventoryAllocation"
MOVEMENT_ENTITY_TYPE = "InventoryMovement"

_SECTION_BY_ENTITY_TYPE: dict[str, str] = {
    BALANCE_ENTITY_TYPE: "balance",
    ALLOCATION_ENTITY_TYPE: "allocations",
    CUSTODY_ENTITY_TYPE: "custody",
}
UNIT_CAMPAIGN_ID_ATTRIBUTE = "unitCampaignId"
PRODUCT_ID_ATTRIBUTE = "productId"
PROFILE_ID_ATTRIBUTE = "profileId"
CAMPAIGN_ID_ATTRIBUTE = "campaignId"
SHOW_AND_SELL_ID_ATTRIBUTE = "showAndSellId"

STATUS_ATTRIBUTE = "status"

BALANCE_QUANTITY_ATTRIBUTES: frozenset[str] = frozenset(
    {KERNEL_PHYSICAL_QTY, SOLD_IN_POSSESSION_QTY, COUNCIL_ON_ORDER_QTY}
)
CUSTODY_QUANTITY_ATTRIBUTES: frozenset[str] = frozenset({WITH_SCOUT_QTY})
ALLOCATION_QUANTITY_ATTRIBUTES: frozenset[str] = frozenset({ALLOCATED_QTY, SOLD_QTY, RELEASED_QTY, REMAINING_QTY})

KERNEL_PHYSICAL_DELTA = "kernelPhysicalDelta"
SOLD_POSSESSION_DELTA = "soldPossessionDelta"
WITH_SCOUT_DELTA = "withScoutDelta"
ASSIGNED_DELTA = "assignedDelta"
COUNCIL_ON_ORDER_DELTA = "councilOnOrderDelta"

MOVEMENT_DELTA_ATTRIBUTES: frozenset[str] = frozenset(
    {
        KERNEL_PHYSICAL_DELTA,
        SOLD_POSSESSION_DELTA,
        WITH_SCOUT_DELTA,
        ASSIGNED_DELTA,
        COUNCIL_ON_ORDER_DELTA,
    }
)

MOVEMENT_ID_ATTRIBUTE = "movementId"
CAMPAIGN_PRODUCT_ID_ATTRIBUTE = "campaignProductId"
MOVEMENT_TYPE_ATTRIBUTE = "movementType"
SALE_ID_ATTRIBUTE = "saleId"
ORDER_ID_ATTRIBUTE = "orderId"
WE_OWE_ID_ATTRIBUTE = "weOweId"
FULFILLMENT_ID_ATTRIBUTE = "fulfillmentId"
FINALIZATION_ID_ATTRIBUTE = "finalizationId"
REASON_ATTRIBUTE = "reason"
ACTOR_ACCOUNT_ID_ATTRIBUTE = "actorAccountId"
OCCURRED_AT_ATTRIBUTE = "occurredAt"
INVENTORY_VERSION_ATTRIBUTE = "inventoryVersion"
IDEMPOTENCY_KEY_ATTRIBUTE = "idempotencyKey"

MOVEMENT_ALLOWED_DELTAS: dict[str, frozenset[str]] = {
    RECEIPT: frozenset({KERNEL_PHYSICAL_DELTA}),
    STOCK_ADJUSTMENT: frozenset({KERNEL_PHYSICAL_DELTA}),
    COUNCIL_ON_ORDER_ADJUST: frozenset({COUNCIL_ON_ORDER_DELTA}),
    EVENT_ASSIGN: frozenset({ASSIGNED_DELTA}),
    EVENT_MANUAL_REDUCE: frozenset({ASSIGNED_DELTA}),
    EVENT_AUTO_REDUCE: frozenset({ASSIGNED_DELTA}),
    EVENT_IMMEDIATE_SALE: frozenset({KERNEL_PHYSICAL_DELTA, WITH_SCOUT_DELTA, ASSIGNED_DELTA}),
    EVENT_RELEASE: frozenset({ASSIGNED_DELTA}),
    EVENT_RETURN_RECONCILE: frozenset({KERNEL_PHYSICAL_DELTA, ASSIGNED_DELTA}),
    EVENT_RE_FINALIZE_ADJUST: frozenset({KERNEL_PHYSICAL_DELTA, ASSIGNED_DELTA}),
    SCOUT_ISSUE: frozenset({KERNEL_PHYSICAL_DELTA, WITH_SCOUT_DELTA}),
    SCOUT_SALE_CONSUME: frozenset({WITH_SCOUT_DELTA}),
    SCOUT_RETURN: frozenset({KERNEL_PHYSICAL_DELTA, WITH_SCOUT_DELTA}),
    INDIVIDUAL_FULFILL: frozenset({KERNEL_PHYSICAL_DELTA, WITH_SCOUT_DELTA}),
    WE_OWE_RESERVE: frozenset({SOLD_POSSESSION_DELTA}),
    WE_OWE_RELEASE: frozenset({SOLD_POSSESSION_DELTA}),
    WE_OWE_FULFILL: frozenset({KERNEL_PHYSICAL_DELTA, SOLD_POSSESSION_DELTA}),
    REVERSAL: frozenset(MOVEMENT_DELTA_ATTRIBUTES),
}

MOVEMENT_REQUIRED_LINKS: dict[str, frozenset[str]] = {
    RECEIPT: frozenset(),
    STOCK_ADJUSTMENT: frozenset(),
    COUNCIL_ON_ORDER_ADJUST: frozenset(),
    EVENT_ASSIGN: frozenset({SHOW_AND_SELL_ID_ATTRIBUTE}),
    EVENT_MANUAL_REDUCE: frozenset({SHOW_AND_SELL_ID_ATTRIBUTE}),
    EVENT_AUTO_REDUCE: frozenset({SHOW_AND_SELL_ID_ATTRIBUTE}),
    EVENT_IMMEDIATE_SALE: frozenset({SHOW_AND_SELL_ID_ATTRIBUTE, SALE_ID_ATTRIBUTE}),
    EVENT_RELEASE: frozenset({SHOW_AND_SELL_ID_ATTRIBUTE}),
    EVENT_RETURN_RECONCILE: frozenset({SHOW_AND_SELL_ID_ATTRIBUTE}),
    EVENT_RE_FINALIZE_ADJUST: frozenset({SHOW_AND_SELL_ID_ATTRIBUTE}),
    SCOUT_ISSUE: frozenset({PROFILE_ID_ATTRIBUTE}),
    SCOUT_SALE_CONSUME: frozenset({PROFILE_ID_ATTRIBUTE, ORDER_ID_ATTRIBUTE, FULFILLMENT_ID_ATTRIBUTE}),
    SCOUT_RETURN: frozenset({PROFILE_ID_ATTRIBUTE}),
    INDIVIDUAL_FULFILL: frozenset({ORDER_ID_ATTRIBUTE, FULFILLMENT_ID_ATTRIBUTE}),
    WE_OWE_RESERVE: frozenset({WE_OWE_ID_ATTRIBUTE}),
    WE_OWE_RELEASE: frozenset({WE_OWE_ID_ATTRIBUTE}),
    WE_OWE_FULFILL: frozenset({WE_OWE_ID_ATTRIBUTE, FULFILLMENT_ID_ATTRIBUTE}),
    REVERSAL: frozenset({FULFILLMENT_ID_ATTRIBUTE}),
}

MOVEMENT_ROW_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "pk",
        "sk",
        ENTITY_TYPE_ATTRIBUTE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE,
        MOVEMENT_ID_ATTRIBUTE,
        PRODUCT_ID_ATTRIBUTE,
        CAMPAIGN_PRODUCT_ID_ATTRIBUTE,
        MOVEMENT_TYPE_ATTRIBUTE,
        PROFILE_ID_ATTRIBUTE,
        SHOW_AND_SELL_ID_ATTRIBUTE,
        SALE_ID_ATTRIBUTE,
        ORDER_ID_ATTRIBUTE,
        WE_OWE_ID_ATTRIBUTE,
        FULFILLMENT_ID_ATTRIBUTE,
        FINALIZATION_ID_ATTRIBUTE,
        REASON_ATTRIBUTE,
        ACTOR_ACCOUNT_ID_ATTRIBUTE,
        OCCURRED_AT_ATTRIBUTE,
        INVENTORY_VERSION_ATTRIBUTE,
        IDEMPOTENCY_KEY_ATTRIBUTE,
    }
    | MOVEMENT_DELTA_ATTRIBUTES
)


MAX_QUANTITY = 1_000_000
MAX_REASON_LENGTH = 500
MAX_DATE_RANGE_DAYS = 366
MAX_POSITION_PRODUCT_IDS = 15

_MOMENT_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


def new_inventory_movement_id() -> str:
    return str(uuid.uuid4())


def normalize_inventory_id(value: Any, field: str, max_length: int = MAX_ID_LENGTH) -> str:
    return normalize_key_id(value, field, max_length)


def _integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise invalid_input(field, "must be an integer")
    try:
        return int(value)
    except ArithmeticError, ValueError:
        raise invalid_input(field, "must be an integer") from None


def normalize_quantity(value: Any, field: str, *, minimum: int = 0, maximum: int = MAX_QUANTITY) -> int:
    number = _integer(value, field)
    if number < minimum:
        raise invalid_input(field, f"must be at least {minimum}")
    if number > maximum:
        raise invalid_input(field, f"must be at most {maximum}")
    return number


def normalize_signed_delta(value: Any, field: str, *, nonzero: bool) -> int:
    number = _integer(value, field)
    if abs(number) > MAX_QUANTITY:
        raise invalid_input(field, f"must be between -{MAX_QUANTITY} and {MAX_QUANTITY}")
    if nonzero and number == 0:
        raise invalid_input(field, "must not be zero")
    return number


def normalize_reason(value: Any, field: str, *, required: bool) -> Optional[str]:
    if value is None:
        if required:
            raise invalid_input(field, "is required")
        return None
    if not isinstance(value, str):
        raise invalid_input(field, "must be a string")
    text = value.strip()
    if not text:
        if required:
            raise invalid_input(field, "is required")
        return None
    if len(text) > MAX_REASON_LENGTH:
        raise invalid_input(field, f"must be at most {MAX_REASON_LENGTH} characters")
    return text


def normalize_moment(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _MOMENT_PATTERN.fullmatch(value.strip()):
        raise invalid_input(field, "must be an ISO 8601 date-time with a time zone")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise invalid_input(field, "must be an ISO 8601 date-time with a time zone") from None
    return parsed.astimezone(timezone.utc).isoformat()


def normalize_date_range(value: Any) -> tuple[Optional[str], Optional[str]]:
    if value is None:
        return (None, None)
    if not isinstance(value, Mapping):
        raise invalid_input("dateRange", "must be an object")
    start_at = None if value.get("startAt") is None else normalize_moment(value["startAt"], "dateRange.startAt")
    end_at = None if value.get("endAt") is None else normalize_moment(value["endAt"], "dateRange.endAt")
    if start_at is not None and end_at is not None:
        start = datetime.fromisoformat(start_at)
        end = datetime.fromisoformat(end_at)
        if end <= start:
            raise invalid_input("dateRange.endAt", "must be after dateRange.startAt")
        if end - start > timedelta(days=MAX_DATE_RANGE_DAYS):
            raise invalid_input("dateRange", f"must span at most {MAX_DATE_RANGE_DAYS} days")
    return (start_at, end_at)


def normalize_product_ids(value: Any) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise invalid_input("productIds", "must be a list of product ids")
    ids = [normalize_inventory_id(item, "productIds") for item in value]
    if len(ids) > MAX_POSITION_PRODUCT_IDS:
        raise invalid_input("productIds", f"must contain at most {MAX_POSITION_PRODUCT_IDS} products")
    if len(set(ids)) != len(ids):
        raise invalid_input("productIds", "must not repeat a product")
    return ids


def normalize_return_items(value: Any) -> list[tuple[str, int]]:
    if not isinstance(value, (list, tuple)) or not value:
        raise invalid_input("items", "must contain at least one product to return")
    items: list[tuple[str, int]] = []
    for entry in value:
        if not isinstance(entry, Mapping):
            raise invalid_input("items", "each item needs a productId and a quantity")
        product_id = normalize_inventory_id(entry.get("productId"), "productId")
        quantity = normalize_quantity(entry.get("quantity"), "quantity", minimum=1)
        items.append((product_id, quantity))
    if len({product_id for product_id, _quantity in items}) != len(items):
        raise invalid_input("items", "must not repeat a product")
    return items


def normalize_movement_type(value: Any, field: str = "movementType") -> str:
    if not isinstance(value, str) or value not in INVENTORY_MOVEMENT_TYPES:
        raise invalid_input(field, "must be a known inventory movement type")
    return value


def normalize_allocation_status(value: Any, field: str = "status") -> str:
    if not isinstance(value, str) or value not in ALLOCATION_STATUSES:
        raise invalid_input(field, "must be OPEN, RELEASED, or CANCELLED")
    return value


def require_allocation_transition(current: Any, target: Any) -> None:
    from_status = normalize_allocation_status(current, "allocation status")
    to_status = normalize_allocation_status(target, "allocation status")
    if to_status not in ALLOCATION_TRANSITIONS[from_status]:
        raise invalid_input("status", f"cannot move an allocation from {from_status} to {to_status}")


def inventory_pk(unit_campaign_id: str) -> str:
    return f"{INVENTORY_PK_PREFIX}#{normalize_inventory_id(unit_campaign_id, 'unitCampaignId')}"


def balance_sk(product_id: str) -> str:
    return f"{PRODUCT_SK_PREFIX}#{normalize_inventory_id(product_id, 'productId')}#{BALANCE_SK_SUFFIX}"


def allocation_sk(product_id: str, show_and_sell_id: str) -> str:
    product = normalize_inventory_id(product_id, "productId")
    event = normalize_inventory_id(show_and_sell_id, "showAndSellId")
    return f"{PRODUCT_SK_PREFIX}#{product}#{ALLOCATION_SK_MARKER}#{event}"


def custody_sk(product_id: str, profile_id: str) -> str:
    product = normalize_inventory_id(product_id, "productId")
    profile = str(ensure_profile_id(normalize_inventory_id(profile_id, "profileId")))
    return f"{PRODUCT_SK_PREFIX}#{product}#{CUSTODY_SK_MARKER}#{profile}"


def movement_sk(occurred_at: str, movement_id: str) -> str:
    moment = normalize_moment(occurred_at, OCCURRED_AT_ATTRIBUTE)
    identifier = normalize_inventory_id(movement_id, MOVEMENT_ID_ATTRIBUTE)
    return f"{MOVEMENT_SK_PREFIX}{moment}#{identifier}"


def product_scope_prefix(product_id: str) -> str:
    return f"{PRODUCT_KEY_PREFIX}{normalize_inventory_id(product_id, 'productId')}#"


def product_movement_prefix(product_id: str) -> str:
    return f"{product_scope_prefix(product_id)}{MOVEMENT_SK_MARKER}#"


def campaign_product_key(unit_campaign_id: str, product_id: str) -> str:
    return (
        f"{normalize_inventory_id(unit_campaign_id, 'unitCampaignId')}"
        f"#{normalize_inventory_id(product_id, 'productId')}"
    )


def balance_key(unit_campaign_id: str, product_id: str) -> Dict[str, str]:
    return {"pk": inventory_pk(unit_campaign_id), "sk": balance_sk(product_id)}


def allocation_key(unit_campaign_id: str, product_id: str, show_and_sell_id: str) -> Dict[str, str]:
    return {"pk": inventory_pk(unit_campaign_id), "sk": allocation_sk(product_id, show_and_sell_id)}


def custody_key(unit_campaign_id: str, product_id: str, profile_id: str) -> Dict[str, str]:
    return {"pk": inventory_pk(unit_campaign_id), "sk": custody_sk(product_id, profile_id)}


def build_inventory_balance_item(
    *,
    unit_campaign_id: Any,
    product_id: Any,
    kernel_physical_qty: Any = 0,
    sold_in_possession_qty: Any = 0,
    council_on_order_qty: Any = 0,
    now_iso: Any,
    version: Any = 1,
) -> Dict[str, Any]:
    physical = normalize_quantity(kernel_physical_qty, KERNEL_PHYSICAL_QTY)
    in_possession = normalize_quantity(sold_in_possession_qty, SOLD_IN_POSSESSION_QTY)
    on_order = normalize_quantity(council_on_order_qty, COUNCIL_ON_ORDER_QTY)
    stamp = normalize_moment(now_iso, CREATED_AT_ATTRIBUTE)
    aggregate_version = normalize_quantity(version, VERSION_ATTRIBUTE, minimum=1)
    item: Dict[str, Any] = {
        "pk": inventory_pk(str(unit_campaign_id)),
        "sk": balance_sk(str(product_id)),
        ENTITY_TYPE_ATTRIBUTE: BALANCE_ENTITY_TYPE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE: normalize_inventory_id(unit_campaign_id, "unitCampaignId"),
        PRODUCT_ID_ATTRIBUTE: normalize_inventory_id(product_id, "productId"),
        KERNEL_PHYSICAL_QTY: physical,
        SOLD_IN_POSSESSION_QTY: in_possession,
        COUNCIL_ON_ORDER_QTY: on_order,
        VERSION_ATTRIBUTE: aggregate_version,
        CREATED_AT_ATTRIBUTE: stamp,
        UPDATED_AT_ATTRIBUTE: stamp,
    }
    violations = balance_invariant_violations(item)
    if violations:
        raise invalid_input(KERNEL_PHYSICAL_QTY, f"would break the inventory invariants: {'; '.join(violations)}")
    return item


def _movement_deltas(
    kind: str,
    *,
    kernel_physical_delta: int,
    sold_possession_delta: int,
    with_scout_delta: int,
    assigned_delta: int,
    council_on_order_delta: int,
) -> Dict[str, int]:
    raw = {
        KERNEL_PHYSICAL_DELTA: kernel_physical_delta,
        SOLD_POSSESSION_DELTA: sold_possession_delta,
        WITH_SCOUT_DELTA: with_scout_delta,
        ASSIGNED_DELTA: assigned_delta,
        COUNCIL_ON_ORDER_DELTA: council_on_order_delta,
    }
    deltas = {name: _integer(value, name) for name, value in raw.items()}
    outside = sorted(name for name, value in deltas.items() if value and name not in MOVEMENT_ALLOWED_DELTAS[kind])
    if outside:
        raise invalid_input(
            MOVEMENT_TYPE_ATTRIBUTE,
            f"{kind} movements carry no {', '.join(outside)}; another movement type records that change",
        )
    for name, value in deltas.items():
        if abs(value) > MAX_QUANTITY:
            raise invalid_input(name, f"must be between -{MAX_QUANTITY} and {MAX_QUANTITY}")
    return deltas


def _movement_links(
    kind: str,
    *,
    profile_id: Optional[str],
    show_and_sell_id: Optional[str],
    sale_id: Optional[str],
    order_id: Optional[str],
    we_owe_id: Optional[str],
    fulfillment_id: Optional[str],
    finalization_id: Optional[str],
) -> Dict[str, str]:
    raw = {
        PROFILE_ID_ATTRIBUTE: profile_id,
        SHOW_AND_SELL_ID_ATTRIBUTE: show_and_sell_id,
        SALE_ID_ATTRIBUTE: sale_id,
        ORDER_ID_ATTRIBUTE: order_id,
        WE_OWE_ID_ATTRIBUTE: we_owe_id,
        FULFILLMENT_ID_ATTRIBUTE: fulfillment_id,
        FINALIZATION_ID_ATTRIBUTE: finalization_id,
    }
    missing = sorted(name for name in MOVEMENT_REQUIRED_LINKS[kind] if raw[name] is None)
    if missing:
        raise invalid_input(
            MOVEMENT_TYPE_ATTRIBUTE,
            f"{kind} movements must name {', '.join(missing)}; these links trace the movement to its source",
        )
    return {
        name: normalize_inventory_id(value, name, MAX_ORDER_ID_LENGTH if name == ORDER_ID_ATTRIBUTE else MAX_ID_LENGTH)
        for name, value in raw.items()
        if value is not None
    }


def build_inventory_movement_item(
    *,
    movement_id: Any,
    unit_campaign_id: Any,
    product_id: Any,
    movement_type: Any,
    actor_account_id: Any,
    occurred_at: Any,
    idempotency_key: Any,
    kernel_physical_delta: int = 0,
    sold_possession_delta: int = 0,
    with_scout_delta: int = 0,
    assigned_delta: int = 0,
    council_on_order_delta: int = 0,
    profile_id: Optional[str] = None,
    show_and_sell_id: Optional[str] = None,
    sale_id: Optional[str] = None,
    order_id: Optional[str] = None,
    we_owe_id: Optional[str] = None,
    fulfillment_id: Optional[str] = None,
    finalization_id: Optional[str] = None,
    reason: Optional[str] = None,
    inventory_version: Optional[int] = None,
) -> Dict[str, Any]:
    kind = normalize_movement_type(movement_type)
    deltas = _movement_deltas(
        kind,
        kernel_physical_delta=kernel_physical_delta,
        sold_possession_delta=sold_possession_delta,
        with_scout_delta=with_scout_delta,
        assigned_delta=assigned_delta,
        council_on_order_delta=council_on_order_delta,
    )
    moment = normalize_moment(occurred_at, OCCURRED_AT_ATTRIBUTE)
    unit_campaign = normalize_inventory_id(unit_campaign_id, "unitCampaignId")
    product = normalize_inventory_id(product_id, "productId")
    item: Dict[str, Any] = {
        "pk": inventory_pk(str(unit_campaign_id)),
        "sk": movement_sk(moment, str(movement_id)),
        ENTITY_TYPE_ATTRIBUTE: MOVEMENT_ENTITY_TYPE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE: unit_campaign,
        MOVEMENT_ID_ATTRIBUTE: normalize_inventory_id(movement_id, MOVEMENT_ID_ATTRIBUTE),
        PRODUCT_ID_ATTRIBUTE: product,
        CAMPAIGN_PRODUCT_ID_ATTRIBUTE: f"{unit_campaign}#{product}",
        MOVEMENT_TYPE_ATTRIBUTE: kind,
        OCCURRED_AT_ATTRIBUTE: moment,
        ACTOR_ACCOUNT_ID_ATTRIBUTE: normalize_required_text(
            actor_account_id, ACTOR_ACCOUNT_ID_ATTRIBUTE, MAX_ID_LENGTH
        ),
        IDEMPOTENCY_KEY_ATTRIBUTE: normalize_required_text(idempotency_key, IDEMPOTENCY_KEY_ATTRIBUTE, 128),
        **deltas,
        **_movement_links(
            kind,
            profile_id=profile_id,
            show_and_sell_id=show_and_sell_id,
            sale_id=sale_id,
            order_id=order_id,
            we_owe_id=we_owe_id,
            fulfillment_id=fulfillment_id,
            finalization_id=finalization_id,
        ),
    }
    if reason is not None:
        item[REASON_ATTRIBUTE] = normalize_reason(reason, REASON_ATTRIBUTE, required=True)
    if inventory_version is not None:
        item[INVENTORY_VERSION_ATTRIBUTE] = normalize_quantity(
            inventory_version, INVENTORY_VERSION_ATTRIBUTE, minimum=1
        )
    return item


def build_event_inventory_allocation_item(
    *,
    unit_campaign_id: Any,
    product_id: Any,
    show_and_sell_id: Any,
    start_at: Any,
    end_at: Any,
    allocated_qty: Any,
    status: Any = ALLOCATION_OPEN,
    sold_qty: Any = 0,
    released_qty: Any = 0,
    now_iso: Any,
    version: Any = 1,
) -> Dict[str, Any]:
    allocated = normalize_quantity(allocated_qty, ALLOCATED_QTY)
    sold = normalize_quantity(sold_qty, SOLD_QTY)
    released = normalize_quantity(released_qty, RELEASED_QTY)
    stamp = normalize_moment(now_iso, CREATED_AT_ATTRIBUTE)
    item: Dict[str, Any] = {
        "pk": inventory_pk(str(unit_campaign_id)),
        "sk": allocation_sk(str(product_id), str(show_and_sell_id)),
        ENTITY_TYPE_ATTRIBUTE: ALLOCATION_ENTITY_TYPE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE: normalize_inventory_id(unit_campaign_id, "unitCampaignId"),
        PRODUCT_ID_ATTRIBUTE: normalize_inventory_id(product_id, "productId"),
        SHOW_AND_SELL_ID_ATTRIBUTE: normalize_inventory_id(show_and_sell_id, "showAndSellId"),
        "startAt": normalize_moment(start_at, "startAt"),
        "endAt": normalize_moment(end_at, "endAt"),
        "status": normalize_allocation_status(status),
        ALLOCATED_QTY: allocated,
        SOLD_QTY: sold,
        RELEASED_QTY: released,
        REMAINING_QTY: allocated - sold - released,
        VERSION_ATTRIBUTE: normalize_quantity(version, VERSION_ATTRIBUTE, minimum=1),
        CREATED_AT_ATTRIBUTE: stamp,
        UPDATED_AT_ATTRIBUTE: stamp,
    }
    violations = allocation_invariant_violations(item)
    if violations:
        raise invalid_input(ALLOCATED_QTY, f"would break the allocation invariants: {'; '.join(violations)}")
    return item


def build_scout_custody_balance_item(
    *,
    unit_campaign_id: Any,
    product_id: Any,
    profile_id: Any,
    campaign_id: Any,
    with_scout_qty: Any = 0,
    now_iso: Any,
    version: Any = 1,
) -> Dict[str, Any]:
    profile = str(ensure_profile_id(normalize_inventory_id(profile_id, "profileId")))
    campaign = normalize_inventory_id(
        ensure_campaign_id(normalize_inventory_id(campaign_id, "campaignId", MAX_CAMPAIGN_ID_LENGTH)),
        "campaignId",
        MAX_CAMPAIGN_ID_LENGTH,
    )
    item: Dict[str, Any] = {
        "pk": inventory_pk(str(unit_campaign_id)),
        "sk": custody_sk(str(product_id), profile),
        ENTITY_TYPE_ATTRIBUTE: CUSTODY_ENTITY_TYPE,
        UNIT_CAMPAIGN_ID_ATTRIBUTE: normalize_inventory_id(unit_campaign_id, "unitCampaignId"),
        PRODUCT_ID_ATTRIBUTE: normalize_inventory_id(product_id, "productId"),
        PROFILE_ID_ATTRIBUTE: profile,
        CAMPAIGN_ID_ATTRIBUTE: campaign,
        WITH_SCOUT_QTY: normalize_quantity(with_scout_qty, WITH_SCOUT_QTY),
        VERSION_ATTRIBUTE: normalize_quantity(version, VERSION_ATTRIBUTE, minimum=1),
        CREATED_AT_ATTRIBUTE: normalize_moment(now_iso, CREATED_AT_ATTRIBUTE),
        UPDATED_AT_ATTRIBUTE: normalize_moment(now_iso, UPDATED_AT_ATTRIBUTE),
    }
    return item


def _count(item: Mapping[str, Any], name: str) -> int:
    value = item.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        return 0
    return int(value)


def balance_invariant_violations(item: Mapping[str, Any]) -> List[str]:
    violations: List[str] = []
    physical = _count(item, KERNEL_PHYSICAL_QTY)
    in_possession = _count(item, SOLD_IN_POSSESSION_QTY)
    if in_possession < 0:
        violations.append(f"{SOLD_IN_POSSESSION_QTY} is negative")
    if physical < in_possession:
        violations.append(f"{KERNEL_PHYSICAL_QTY} is below {SOLD_IN_POSSESSION_QTY}")
    if _count(item, COUNCIL_ON_ORDER_QTY) < 0:
        violations.append(f"{COUNCIL_ON_ORDER_QTY} is negative")
    return violations


def custody_invariant_violations(item: Mapping[str, Any]) -> List[str]:
    return [f"{WITH_SCOUT_QTY} is negative"] if _count(item, WITH_SCOUT_QTY) < 0 else []


def allocation_invariant_violations(item: Mapping[str, Any]) -> List[str]:
    violations: List[str] = []
    allocated = _count(item, ALLOCATED_QTY)
    sold = _count(item, SOLD_QTY)
    released = _count(item, RELEASED_QTY)
    remaining = _count(item, REMAINING_QTY)
    if allocated < sold:
        violations.append(f"{ALLOCATED_QTY} is below {SOLD_QTY}")
    if released < 0:
        violations.append(f"{RELEASED_QTY} is negative")
    if remaining != allocated - sold - released:
        violations.append(f"{REMAINING_QTY} does not equal {ALLOCATED_QTY} - {SOLD_QTY} - {RELEASED_QTY}")
    if remaining < 0:
        violations.append(f"{REMAINING_QTY} is negative")
    return violations


def movement_row_violations(item: Mapping[str, Any]) -> List[str]:
    violations = [f"unexpected attribute {name}" for name in sorted(set(item) - MOVEMENT_ROW_ATTRIBUTES)]
    if VERSION_ATTRIBUTE in item:
        violations.append(f"{VERSION_ATTRIBUTE} would make an append-only movement mutable")
    return violations


def sellable_kernel_qty(balance: Optional[Mapping[str, Any]]) -> int:
    if balance is None:
        return 0
    return _count(balance, KERNEL_PHYSICAL_QTY) - _count(balance, SOLD_IN_POSSESSION_QTY)


def assigned_open_qty(allocations: Iterable[Mapping[str, Any]]) -> int:
    return sum(
        _count(allocation, REMAINING_QTY) for allocation in allocations if _status(allocation) == ALLOCATION_OPEN
    )


def _status(item: Mapping[str, Any]) -> str:
    value = item.get(STATUS_ATTRIBUTE)
    return value if isinstance(value, str) else ""


def unassigned_kernel_qty(balance: Optional[Mapping[str, Any]], allocations: Iterable[Mapping[str, Any]]) -> int:
    return max(0, sellable_kernel_qty(balance) - assigned_open_qty(allocations))


def assignment_overage_qty(balance: Optional[Mapping[str, Any]], allocations: Iterable[Mapping[str, Any]]) -> int:
    return max(0, assigned_open_qty(allocations) - sellable_kernel_qty(balance))


def with_scout_qty(custody_rows: Iterable[Mapping[str, Any]]) -> int:
    return sum(_count(row, WITH_SCOUT_QTY) for row in custody_rows)


def total_unit_owned_undelivered_qty(
    balance: Optional[Mapping[str, Any]], custody_rows: Iterable[Mapping[str, Any]]
) -> int:
    physical = 0 if balance is None else _count(balance, KERNEL_PHYSICAL_QTY)
    return physical + with_scout_qty(custody_rows)


def derived_inventory_quantities(
    balance: Optional[Mapping[str, Any]],
    allocations: Iterable[Mapping[str, Any]],
    custody_rows: Iterable[Mapping[str, Any]],
) -> Dict[str, int]:
    allocation_rows = list(allocations)
    custody = list(custody_rows)
    return {
        "sellableKernelQty": sellable_kernel_qty(balance),
        "assignedOpenQty": assigned_open_qty(allocation_rows),
        "unassignedKernelQty": unassigned_kernel_qty(balance, allocation_rows),
        "assignmentOverageQty": assignment_overage_qty(balance, allocation_rows),
        "withScoutQty": with_scout_qty(custody),
        "totalUnitOwnedUndeliveredQty": total_unit_owned_undelivered_qty(balance, custody),
    }


def read_inventory_balance(unit_campaign_id: str, product_id: str) -> Optional[Dict[str, Any]]:
    response = tables.inventory.get_item(Key=balance_key(unit_campaign_id, product_id), ConsistentRead=True)
    item = response.get("Item")
    return cast(Optional[Dict[str, Any]], dict(item) if isinstance(item, dict) else None)


def exact_product_rows(rows: Iterable[Mapping[str, Any]], product_id: str) -> List[Dict[str, Any]]:
    wanted = normalize_inventory_id(product_id, "productId")
    return [dict(row) for row in rows if str(row.get(PRODUCT_ID_ATTRIBUTE)) == wanted]


def read_inventory_product_rows(unit_campaign_id: str, product_id: str) -> List[Dict[str, Any]]:
    wanted = normalize_inventory_id(product_id, "productId")
    prefix = product_scope_prefix(wanted)
    return exact_product_rows(
        query_all_items(
            tables.inventory,
            {
                "KeyConditionExpression": "#pk = :pk and #sk BETWEEN :start and :end",
                "FilterExpression": "#entityType IN (:balance, :allocation, :custody) and #productId = :productId",
                "ExpressionAttributeNames": {
                    "#pk": "pk",
                    "#sk": "sk",
                    "#entityType": ENTITY_TYPE_ATTRIBUTE,
                    "#productId": PRODUCT_ID_ATTRIBUTE,
                },
                "ExpressionAttributeValues": {
                    ":pk": inventory_pk(unit_campaign_id),
                    ":start": f"{prefix}{BALANCE_SK_SUFFIX}",
                    ":end": f"{prefix}{ALLOCATION_SK_MARKER}$",
                    ":balance": BALANCE_ENTITY_TYPE,
                    ":allocation": ALLOCATION_ENTITY_TYPE,
                    ":custody": CUSTODY_ENTITY_TYPE,
                    ":productId": wanted,
                },
                "ConsistentRead": True,
            },
        ),
        wanted,
    )


def read_campaign_inventory_rows(unit_campaign_id: str) -> List[Dict[str, Any]]:
    return list(
        query_all_items(
            tables.inventory,
            {
                "KeyConditionExpression": "#pk = :pk and begins_with(#sk, :productPrefix)",
                "FilterExpression": "#entityType IN (:balance, :allocation, :custody)",
                "ExpressionAttributeNames": {
                    "#pk": "pk",
                    "#sk": "sk",
                    "#entityType": ENTITY_TYPE_ATTRIBUTE,
                },
                "ExpressionAttributeValues": {
                    ":pk": inventory_pk(unit_campaign_id),
                    ":productPrefix": PRODUCT_KEY_PREFIX,
                    ":balance": BALANCE_ENTITY_TYPE,
                    ":allocation": ALLOCATION_ENTITY_TYPE,
                    ":custody": CUSTODY_ENTITY_TYPE,
                },
                "ConsistentRead": True,
            },
        )
    )


def read_scout_custody(unit_campaign_id: str, product_id: str, profile_id: str) -> Optional[Dict[str, Any]]:
    response = tables.inventory.get_item(Key=custody_key(unit_campaign_id, product_id, profile_id), ConsistentRead=True)
    item = response.get("Item")
    return cast(Optional[Dict[str, Any]], dict(item) if isinstance(item, dict) else None)


def _read_event_allocation(unit_campaign_id: str, product_id: str, show_and_sell_id: str) -> Optional[Dict[str, Any]]:
    response = tables.inventory.get_item(
        Key=allocation_key(unit_campaign_id, product_id, show_and_sell_id), ConsistentRead=True
    )
    item = response.get("Item")
    return cast(Optional[Dict[str, Any]], dict(item) if isinstance(item, dict) else None)


def _custody_by_profile_index(unit_campaign_id: str, profile_id: str) -> List[Dict[str, Any]]:
    return list(
        query_all_items(
            tables.inventory,
            {
                "IndexName": "profileId-unitCampaignId-index",
                "KeyConditionExpression": "#profileId = :profileId and #unitCampaignId = :unitCampaignId",
                "FilterExpression": "#entityType = :custodyType",
                "ExpressionAttributeNames": {
                    "#profileId": PROFILE_ID_ATTRIBUTE,
                    "#unitCampaignId": UNIT_CAMPAIGN_ID_ATTRIBUTE,
                    "#entityType": ENTITY_TYPE_ATTRIBUTE,
                },
                "ExpressionAttributeValues": {
                    ":profileId": str(ensure_profile_id(normalize_inventory_id(profile_id, PROFILE_ID_ATTRIBUTE))),
                    ":unitCampaignId": normalize_inventory_id(unit_campaign_id, UNIT_CAMPAIGN_ID_ATTRIBUTE),
                    ":custodyType": CUSTODY_ENTITY_TYPE,
                },
            },
        )
    )


def campaign_custody_rows(
    unit_campaign_id: str,
    *,
    profile_id: Optional[str] = None,
    product_id: Optional[str] = None,
    consistent: bool = True,
) -> List[Dict[str, Any]]:
    if product_id is not None and profile_id is not None:
        item = read_scout_custody(unit_campaign_id, product_id, profile_id)
        if item is None or item.get(ENTITY_TYPE_ATTRIBUTE) != CUSTODY_ENTITY_TYPE:
            return []
        return [item]
    if not consistent and profile_id is not None and product_id is None:
        return _custody_by_profile_index(unit_campaign_id, profile_id)
    names: Dict[str, str] = {"#pk": "pk", "#sk": "sk", "#entityType": ENTITY_TYPE_ATTRIBUTE}
    values: Dict[str, Any] = {":pk": inventory_pk(unit_campaign_id), ":custodyType": CUSTODY_ENTITY_TYPE}
    filters: List[str] = ["#entityType = :custodyType"]
    key_condition = "#pk = :pk and begins_with(#sk, :prefix)"
    if product_id is not None:
        wanted = normalize_inventory_id(product_id, "productId")
        names["#productId"] = PRODUCT_ID_ATTRIBUTE
        values[":prefix"] = f"{product_scope_prefix(wanted)}{CUSTODY_SK_MARKER}#"
        values[":productId"] = wanted
        filters.append("#productId = :productId")
    else:
        values[":prefix"] = PRODUCT_KEY_PREFIX
    if profile_id is not None:
        names["#profileId"] = PROFILE_ID_ATTRIBUTE
        values[":profileId"] = str(ensure_profile_id(profile_id))
        filters.append("#profileId = :profileId")
    return list(
        query_all_items(
            tables.inventory,
            {
                "KeyConditionExpression": key_condition,
                "FilterExpression": " and ".join(filters),
                "ExpressionAttributeNames": names,
                "ExpressionAttributeValues": values,
                "ConsistentRead": True,
            },
        )
    )


def scout_custody_scopes(profile_id: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = list(
        query_all_items(
            tables.inventory,
            {
                "IndexName": "profileId-unitCampaignId-index",
                "KeyConditionExpression": "#profile_id = :profile_id",
                "ExpressionAttributeNames": {
                    "#profile_id": PROFILE_ID_ATTRIBUTE,
                    "#entity_type": ENTITY_TYPE_ATTRIBUTE,
                },
                "ExpressionAttributeValues": {
                    ":profile_id": str(ensure_profile_id(normalize_inventory_id(profile_id, PROFILE_ID_ATTRIBUTE))),
                    ":custody_type": CUSTODY_ENTITY_TYPE,
                },
                "FilterExpression": "#entity_type = :custody_type",
            },
        )
    )
    by_unit: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        unit_campaign_id = str(row[UNIT_CAMPAIGN_ID_ATTRIBUTE])
        by_unit.setdefault(
            unit_campaign_id,
            {
                UNIT_CAMPAIGN_ID_ATTRIBUTE: unit_campaign_id,
                PROFILE_ID_ATTRIBUTE: str(row[PROFILE_ID_ATTRIBUTE]),
                CAMPAIGN_ID_ATTRIBUTE: str(row[CAMPAIGN_ID_ATTRIBUTE]),
            },
        )
    return [by_unit[key] for key in sorted(by_unit)]


def _read_exact_allocation(
    unit_campaign_id: str, product_id: str, show_and_sell_id: str, status: Optional[str]
) -> List[Dict[str, Any]]:
    item = _read_event_allocation(unit_campaign_id, product_id, show_and_sell_id)
    if item is None or item.get(ENTITY_TYPE_ATTRIBUTE) != ALLOCATION_ENTITY_TYPE:
        return []
    if status is not None and item.get(STATUS_ATTRIBUTE) != status:
        return []
    return [item]


def _append_eq_filter(
    names: Dict[str, str], values: Dict[str, Any], filters: List[str], attr: str, value: Optional[str]
) -> None:
    if value is not None:
        names[f"#{attr}"] = attr
        values[f":{attr}"] = value
        filters.append(f"#{attr} = :{attr}")


def _allocation_query_kwargs(
    unit_campaign_id: str,
    *,
    product_id: Optional[str] = None,
    show_and_sell_id: Optional[str] = None,
    status: Optional[str] = None,
) -> tuple[Dict[str, Any], str]:
    wanted = None if status is None else normalize_allocation_status(status)
    names: Dict[str, str] = {"#pk": "pk", "#sk": "sk", "#entityType": ENTITY_TYPE_ATTRIBUTE}
    values: Dict[str, Any] = {":pk": inventory_pk(unit_campaign_id), ":allocationType": ALLOCATION_ENTITY_TYPE}
    filters: List[str] = ["#entityType = :allocationType"]
    key_condition = "#pk = :pk and begins_with(#sk, :prefix)"
    if product_id is not None:
        wanted_product = normalize_inventory_id(product_id, "productId")
        sk_prefix = f"{product_scope_prefix(wanted_product)}{ALLOCATION_SK_MARKER}#"
        values[":prefix"] = sk_prefix
        _append_eq_filter(names, values, filters, PRODUCT_ID_ATTRIBUTE, wanted_product)
    else:
        sk_prefix = PRODUCT_KEY_PREFIX
        values[":prefix"] = sk_prefix
    _append_eq_filter(names, values, filters, SHOW_AND_SELL_ID_ATTRIBUTE, show_and_sell_id)
    _append_eq_filter(names, values, filters, STATUS_ATTRIBUTE, wanted)
    return (
        {
            "KeyConditionExpression": key_condition,
            "FilterExpression": " and ".join(filters),
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": values,
            "ConsistentRead": True,
        },
        sk_prefix,
    )


def campaign_allocation_rows(
    unit_campaign_id: str,
    *,
    product_id: Optional[str] = None,
    show_and_sell_id: Optional[str] = None,
    status: Optional[str] = None,
) -> List[Dict[str, Any]]:
    wanted = None if status is None else normalize_allocation_status(status)
    if product_id is not None and show_and_sell_id is not None:
        return _read_exact_allocation(unit_campaign_id, product_id, show_and_sell_id, wanted)
    query_kwargs, _ = _allocation_query_kwargs(
        unit_campaign_id, product_id=product_id, show_and_sell_id=show_and_sell_id, status=wanted
    )
    return list(query_all_items(tables.inventory, query_kwargs))


def campaign_allocation_rows_page(
    unit_campaign_id: str,
    *,
    product_id: Optional[str] = None,
    show_and_sell_id: Optional[str] = None,
    status: Optional[str] = None,
    limit: int,
    start_sk: Optional[str] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    wanted = None if status is None else normalize_allocation_status(status)
    if product_id is not None and show_and_sell_id is not None:
        rows = _read_exact_allocation(unit_campaign_id, product_id, show_and_sell_id, wanted)
        if start_sk is not None:
            rows = [row for row in rows if str(row.get("sk") or "") > start_sk]
        return rows[:limit], False
    query_kwargs, sk_prefix = _allocation_query_kwargs(
        unit_campaign_id, product_id=product_id, show_and_sell_id=show_and_sell_id, status=wanted
    )
    start_key: Optional[Dict[str, str]] = None
    if start_sk is not None:
        if not start_sk.startswith(sk_prefix):
            raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
        start_key = {"pk": inventory_pk(unit_campaign_id), "sk": start_sk}
    return query_keyset_page(tables.inventory, query_kwargs, limit=limit, start_key=start_key)


def product_inventory_sections(rows: Sequence[Mapping[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    sections: Dict[str, List[Dict[str, Any]]] = {"balance": [], "allocations": [], "custody": []}
    for row in rows:
        kind = _SECTION_BY_ENTITY_TYPE.get(str(row.get(ENTITY_TYPE_ATTRIBUTE)))
        if kind is not None:
            sections[kind].append(cast(Dict[str, Any], dict(row)))
    return sections


def _movement_sort_key(row: Mapping[str, Any]) -> tuple[str, str]:
    return (str(row.get(OCCURRED_AT_ATTRIBUTE, "")), str(row.get(MOVEMENT_ID_ATTRIBUTE, "")))


def _append_movement_filter(
    names: Dict[str, str],
    values: Dict[str, Any],
    filters: List[str],
    *,
    movement_type: Optional[str] = None,
    show_and_sell_id: Optional[str] = None,
    profile_id: Optional[str] = None,
    start_at: Optional[str] = None,
    end_at: Optional[str] = None,
) -> None:
    if movement_type is not None:
        names["#movementType"] = MOVEMENT_TYPE_ATTRIBUTE
        values[":movementType"] = movement_type
        filters.append("#movementType = :movementType")
    if show_and_sell_id is not None:
        names["#showAndSellId"] = SHOW_AND_SELL_ID_ATTRIBUTE
        values[":showAndSellId"] = show_and_sell_id
        filters.append("#showAndSellId = :showAndSellId")
    if profile_id is not None:
        names["#profileId"] = PROFILE_ID_ATTRIBUTE
        values[":profileId"] = str(ensure_profile_id(profile_id))
        filters.append("#profileId = :profileId")
    if start_at is not None:
        names["#occurredAt"] = OCCURRED_AT_ATTRIBUTE
        values[":startAt"] = start_at
        filters.append("#occurredAt >= :startAt")
    if end_at is not None:
        names["#occurredAt"] = OCCURRED_AT_ATTRIBUTE
        values[":endAt"] = end_at
        filters.append("#occurredAt <= :endAt")


def _deduplicate_movements(rows: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[str] = set()
    result: List[Dict[str, Any]] = []
    for row in rows:
        movement_id = str(row[MOVEMENT_ID_ATTRIBUTE])
        if movement_id in seen:
            continue
        seen.add(movement_id)
        result.append(cast(Dict[str, Any], dict(row)))
    return result


def _movement_base_query(
    unit_campaign_id: str,
    prefix: str,
    *,
    product_id: Optional[str],
    movement_type: Optional[str],
    show_and_sell_id: Optional[str],
    profile_id: Optional[str],
    start_at: Optional[str],
    end_at: Optional[str],
    consistent: bool,
) -> Dict[str, Any]:
    names: Dict[str, str] = {
        "#pk": "pk",
        "#sk": "sk",
        f"#{ENTITY_TYPE_ATTRIBUTE}": ENTITY_TYPE_ATTRIBUTE,
    }
    values: Dict[str, Any] = {
        ":pk": inventory_pk(unit_campaign_id),
        ":prefix": prefix,
        ":movementEntityType": MOVEMENT_ENTITY_TYPE,
    }
    filters: List[str] = [f"#{ENTITY_TYPE_ATTRIBUTE} = :movementEntityType"]
    if product_id is not None:
        names[f"#{PRODUCT_ID_ATTRIBUTE}"] = PRODUCT_ID_ATTRIBUTE
        values[":movementProductId"] = normalize_inventory_id(product_id, "productId")
        filters.append(f"#{PRODUCT_ID_ATTRIBUTE} = :movementProductId")
    _append_movement_filter(
        names,
        values,
        filters,
        movement_type=movement_type,
        show_and_sell_id=show_and_sell_id,
        profile_id=profile_id,
        start_at=start_at,
        end_at=end_at,
    )
    query: Dict[str, Any] = {
        "KeyConditionExpression": "#pk = :pk and begins_with(#sk, :prefix)",
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
        "FilterExpression": " and ".join(filters),
    }
    if consistent:
        query["ConsistentRead"] = True
    return query


def _movement_product_index_query(
    unit_campaign_id: str,
    wanted_product: str,
    *,
    movement_type: Optional[str],
    show_and_sell_id: Optional[str],
    profile_id: Optional[str],
    start_at: Optional[str],
    end_at: Optional[str],
    cursor_boundary: Optional[tuple[str, str]],
) -> Dict[str, Any]:
    names: Dict[str, str] = {
        f"#{ENTITY_TYPE_ATTRIBUTE}": ENTITY_TYPE_ATTRIBUTE,
        f"#{CAMPAIGN_PRODUCT_ID_ATTRIBUTE}": CAMPAIGN_PRODUCT_ID_ATTRIBUTE,
        f"#{UNIT_CAMPAIGN_ID_ATTRIBUTE}": UNIT_CAMPAIGN_ID_ATTRIBUTE,
        f"#{PRODUCT_ID_ATTRIBUTE}": PRODUCT_ID_ATTRIBUTE,
    }
    values: Dict[str, Any] = {
        ":movementEntityType": MOVEMENT_ENTITY_TYPE,
        ":campaignProductId": campaign_product_key(unit_campaign_id, wanted_product),
        ":unitCampaignId": normalize_inventory_id(unit_campaign_id, "unitCampaignId"),
        ":movementProductId": wanted_product,
    }
    filters: List[str] = [
        f"#{ENTITY_TYPE_ATTRIBUTE} = :movementEntityType",
        f"#{UNIT_CAMPAIGN_ID_ATTRIBUTE} = :unitCampaignId",
        f"#{PRODUCT_ID_ATTRIBUTE} = :movementProductId",
    ]
    key_condition = _occurred_at_key_condition(
        names,
        values,
        start_at,
        end_at,
        cursor_boundary,
        hash_name="#campaignProductId",
        hash_value=":campaignProductId",
    )
    _append_movement_filter(
        names,
        values,
        filters,
        movement_type=movement_type,
        show_and_sell_id=show_and_sell_id,
        profile_id=profile_id,
    )
    return {
        "IndexName": "campaignProductId-occurredAt-index",
        "KeyConditionExpression": key_condition,
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
        "FilterExpression": " and ".join(filters),
        "ScanIndexForward": False,
    }


def list_inventory_movements(
    unit_campaign_id: str,
    *,
    product_id: Optional[str] = None,
    movement_type: Optional[str] = None,
    show_and_sell_id: Optional[str] = None,
    profile_id: Optional[str] = None,
    start_at: Optional[str] = None,
    end_at: Optional[str] = None,
    consistent: bool = False,
) -> List[Dict[str, Any]]:
    if product_id is not None:
        wanted = normalize_inventory_id(product_id, "productId")
        primary_query = (
            _movement_base_query(
                unit_campaign_id,
                MOVEMENT_SK_PREFIX,
                product_id=wanted,
                movement_type=movement_type,
                show_and_sell_id=show_and_sell_id,
                profile_id=profile_id,
                start_at=start_at,
                end_at=end_at,
                consistent=True,
            )
            if consistent
            else _movement_product_index_query(
                unit_campaign_id,
                wanted,
                movement_type=movement_type,
                show_and_sell_id=show_and_sell_id,
                profile_id=profile_id,
                start_at=start_at,
                end_at=end_at,
                cursor_boundary=None,
            )
        )
        legacy_query = _movement_base_query(
            unit_campaign_id,
            product_movement_prefix(wanted),
            product_id=wanted,
            movement_type=movement_type,
            show_and_sell_id=show_and_sell_id,
            profile_id=profile_id,
            start_at=start_at,
            end_at=end_at,
            consistent=consistent,
        )
        rows = _deduplicate_movements(
            [*query_all_items(tables.inventory, primary_query), *query_all_items(tables.inventory, legacy_query)]
        )
        return sorted(rows, key=_movement_sort_key)
    if not consistent:
        names: Dict[str, str] = {f"#{ENTITY_TYPE_ATTRIBUTE}": ENTITY_TYPE_ATTRIBUTE}
        values: Dict[str, Any] = {":movementEntityType": MOVEMENT_ENTITY_TYPE}
        filters: List[str] = [f"#{ENTITY_TYPE_ATTRIBUTE} = :movementEntityType"]
        query, _ = _campaign_time_movements_query(
            unit_campaign_id,
            names,
            values,
            filters,
            movement_type=movement_type,
            show_and_sell_id=show_and_sell_id,
            profile_id=profile_id,
            start_at=start_at,
            end_at=end_at,
            cursor_boundary=None,
        )
        query["ExpressionAttributeNames"] = names
        query["ExpressionAttributeValues"] = values
        query["FilterExpression"] = " and ".join(filters)
        rows = _deduplicate_movements(query_all_items(tables.inventory, query))
    else:
        primary_query = _movement_base_query(
            unit_campaign_id,
            MOVEMENT_SK_PREFIX,
            product_id=None,
            movement_type=movement_type,
            show_and_sell_id=show_and_sell_id,
            profile_id=profile_id,
            start_at=start_at,
            end_at=end_at,
            consistent=True,
        )
        legacy_query = _movement_base_query(
            unit_campaign_id,
            PRODUCT_KEY_PREFIX,
            product_id=None,
            movement_type=movement_type,
            show_and_sell_id=show_and_sell_id,
            profile_id=profile_id,
            start_at=start_at,
            end_at=end_at,
            consistent=True,
        )
        rows = _deduplicate_movements(
            [*query_all_items(tables.inventory, primary_query), *query_all_items(tables.inventory, legacy_query)]
        )
    return sorted(rows, key=_movement_sort_key)


def _drain_movement_page_query(query_kwargs: Dict[str, Any], limit: int) -> tuple[List[Dict[str, Any]], bool]:
    matched: List[Dict[str, Any]] = []
    while True:
        response = _call_with_retry(cast(Any, tables.inventory.query), query_kwargs, "query")
        for item in response.get("Items", []):
            matched.append(cast(Dict[str, Any], dict(item)))
            if len(matched) > limit:
                return matched[:limit], True
        last_evaluated_key = response.get("LastEvaluatedKey")
        if last_evaluated_key is None:
            return matched, False
        query_kwargs["ExclusiveStartKey"] = last_evaluated_key


def _query_product_movements_page(
    unit_campaign_id: str,
    product_id: str,
    *,
    movement_type: Optional[str],
    show_and_sell_id: Optional[str],
    profile_id: Optional[str],
    start_at: Optional[str],
    end_at: Optional[str],
    limit: int,
    cursor_boundary: Optional[tuple[str, str]],
    consistent: bool,
) -> tuple[List[Dict[str, Any]], bool]:
    wanted = normalize_inventory_id(product_id, "productId")
    has_extra_filters = any(v is not None for v in (movement_type, show_and_sell_id, profile_id, start_at, end_at))
    if consistent:
        primary_query = _movement_base_query(
            unit_campaign_id,
            MOVEMENT_SK_PREFIX,
            product_id=wanted,
            movement_type=movement_type,
            show_and_sell_id=show_and_sell_id,
            profile_id=profile_id,
            start_at=start_at,
            end_at=end_at,
            consistent=True,
        )
        primary_query["ScanIndexForward"] = False
        # productId is evaluated in FilterExpression under MOVEMENT#, so fetch larger batches.
        primary_query["Limit"] = max(limit + 1, 50)
        if cursor_boundary is not None:
            primary_query["ExclusiveStartKey"] = {
                "pk": inventory_pk(unit_campaign_id),
                "sk": f"{MOVEMENT_SK_PREFIX}{cursor_boundary[0]}#{cursor_boundary[1]}",
            }
        primary_rows, _ = _drain_movement_page_query(primary_query, limit + 1)
    else:
        index_query = _movement_product_index_query(
            unit_campaign_id,
            wanted,
            movement_type=movement_type,
            show_and_sell_id=show_and_sell_id,
            profile_id=profile_id,
            start_at=start_at,
            end_at=end_at,
            cursor_boundary=cursor_boundary,
        )
        primary_rows, _ = _collect_top_movements(
            query_all_items_iter(tables.inventory, index_query),
            limit=limit + 1,
            cursor_boundary=cursor_boundary,
            ordered_by_occurred_at=True,
        )
    legacy_prefix = product_movement_prefix(wanted)
    legacy_query = _movement_base_query(
        unit_campaign_id,
        legacy_prefix,
        product_id=wanted,
        movement_type=movement_type,
        show_and_sell_id=show_and_sell_id,
        profile_id=profile_id,
        start_at=start_at,
        end_at=end_at,
        consistent=consistent,
    )
    legacy_query["ScanIndexForward"] = False
    legacy_query["Limit"] = max(limit + 1, 50) if has_extra_filters else limit + 1
    if cursor_boundary is not None:
        legacy_query["ExclusiveStartKey"] = {
            "pk": inventory_pk(unit_campaign_id),
            "sk": f"{legacy_prefix}{cursor_boundary[0]}#{cursor_boundary[1]}",
        }
    legacy_rows, _ = _drain_movement_page_query(legacy_query, limit + 1)
    return _collect_top_movements(
        _deduplicate_movements([*primary_rows, *legacy_rows]),
        limit=limit,
        cursor_boundary=cursor_boundary,
        ordered_by_occurred_at=False,
    )


def _occurred_at_key_condition(
    names: Dict[str, str],
    values: Dict[str, Any],
    start_at: Optional[str],
    end_at: Optional[str],
    cursor_boundary: Optional[tuple[str, str]],
    *,
    hash_name: str = "#unitCampaignId",
    hash_value: str = ":unitCampaignId",
) -> str:
    effective_end = end_at
    if cursor_boundary is not None and (effective_end is None or cursor_boundary[0] < effective_end):
        effective_end = cursor_boundary[0]
    condition = f"{hash_name} = {hash_value}"
    if start_at is not None and effective_end is not None:
        names["#occurredAt"] = OCCURRED_AT_ATTRIBUTE
        values[":startAt"] = start_at
        values[":endAt"] = effective_end
        return f"{condition} and #occurredAt BETWEEN :startAt and :endAt"
    if start_at is not None:
        names["#occurredAt"] = OCCURRED_AT_ATTRIBUTE
        values[":startAt"] = start_at
        return f"{condition} and #occurredAt >= :startAt"
    if effective_end is not None:
        names["#occurredAt"] = OCCURRED_AT_ATTRIBUTE
        values[":endAt"] = effective_end
        return f"{condition} and #occurredAt <= :endAt"
    return condition


def _profile_movements_query(
    unit_campaign_id: str,
    profile_id: str,
    names: Dict[str, str],
    values: Dict[str, Any],
    filters: List[str],
    **kw: Optional[str],
) -> tuple[Dict[str, Any], bool]:
    names["#profileId"] = PROFILE_ID_ATTRIBUTE
    names["#unitCampaignId"] = UNIT_CAMPAIGN_ID_ATTRIBUTE
    values[":profileId"] = str(ensure_profile_id(profile_id))
    values[":unitCampaignId"] = unit_campaign_id
    _append_movement_filter(names, values, filters, **kw)
    return (
        {
            "IndexName": "profileId-unitCampaignId-index",
            "KeyConditionExpression": "#profileId = :profileId and #unitCampaignId = :unitCampaignId",
        },
        False,
    )


def _event_movements_query(
    unit_campaign_id: str,
    show_and_sell_id: str,
    names: Dict[str, str],
    values: Dict[str, Any],
    filters: List[str],
    **kw: Optional[str],
) -> tuple[Dict[str, Any], bool]:
    names["#showAndSellId"] = SHOW_AND_SELL_ID_ATTRIBUTE
    names["#unitCampaignId"] = UNIT_CAMPAIGN_ID_ATTRIBUTE
    values[":showAndSellId"] = show_and_sell_id
    values[":unitCampaignId"] = unit_campaign_id
    filters.append("#unitCampaignId = :unitCampaignId")
    _append_movement_filter(names, values, filters, **kw)
    return (
        {"IndexName": "showAndSellId-index", "KeyConditionExpression": "#showAndSellId = :showAndSellId"},
        False,
    )


def _campaign_time_movements_query(
    unit_campaign_id: str,
    names: Dict[str, str],
    values: Dict[str, Any],
    filters: List[str],
    *,
    movement_type: Optional[str],
    show_and_sell_id: Optional[str],
    profile_id: Optional[str],
    start_at: Optional[str],
    end_at: Optional[str],
    cursor_boundary: Optional[tuple[str, str]],
) -> tuple[Dict[str, Any], bool]:
    names["#unitCampaignId"] = UNIT_CAMPAIGN_ID_ATTRIBUTE
    values[":unitCampaignId"] = unit_campaign_id
    key_condition = _occurred_at_key_condition(names, values, start_at, end_at, cursor_boundary)
    _append_movement_filter(
        names,
        values,
        filters,
        movement_type=movement_type,
        show_and_sell_id=show_and_sell_id,
        profile_id=profile_id,
    )
    return (
        {
            "IndexName": "unitCampaignId-occurredAt-index",
            "KeyConditionExpression": key_condition,
            "ScanIndexForward": False,
        },
        True,
    )


def _campaign_movements_query(
    unit_campaign_id: str,
    *,
    movement_type: Optional[str],
    show_and_sell_id: Optional[str],
    profile_id: Optional[str],
    start_at: Optional[str],
    end_at: Optional[str],
    cursor_boundary: Optional[tuple[str, str]],
) -> tuple[Dict[str, Any], bool]:
    names: Dict[str, str] = {f"#{ENTITY_TYPE_ATTRIBUTE}": ENTITY_TYPE_ATTRIBUTE}
    values: Dict[str, Any] = {":movementEntityType": MOVEMENT_ENTITY_TYPE}
    filters: List[str] = [f"#{ENTITY_TYPE_ATTRIBUTE} = :movementEntityType"]
    if profile_id is not None:
        query, ordered = _profile_movements_query(
            unit_campaign_id,
            profile_id,
            names,
            values,
            filters,
            movement_type=movement_type,
            show_and_sell_id=show_and_sell_id,
            start_at=start_at,
            end_at=end_at,
        )
    elif show_and_sell_id is not None:
        query, ordered = _event_movements_query(
            unit_campaign_id,
            show_and_sell_id,
            names,
            values,
            filters,
            movement_type=movement_type,
            profile_id=profile_id,
            start_at=start_at,
            end_at=end_at,
        )
    else:
        query, ordered = _campaign_time_movements_query(
            unit_campaign_id,
            names,
            values,
            filters,
            movement_type=movement_type,
            show_and_sell_id=show_and_sell_id,
            profile_id=profile_id,
            start_at=start_at,
            end_at=end_at,
            cursor_boundary=cursor_boundary,
        )
    query["ExpressionAttributeNames"] = names
    query["ExpressionAttributeValues"] = values
    query["FilterExpression"] = " and ".join(filters)
    return query, ordered


def _query_campaign_movements_consistent_page(
    unit_campaign_id: str,
    *,
    movement_type: Optional[str],
    show_and_sell_id: Optional[str],
    profile_id: Optional[str],
    start_at: Optional[str],
    end_at: Optional[str],
    limit: int,
    cursor_boundary: Optional[tuple[str, str]],
) -> tuple[List[Dict[str, Any]], bool]:
    primary_query = _movement_base_query(
        unit_campaign_id,
        MOVEMENT_SK_PREFIX,
        product_id=None,
        movement_type=movement_type,
        show_and_sell_id=show_and_sell_id,
        profile_id=profile_id,
        start_at=start_at,
        end_at=end_at,
        consistent=True,
    )
    primary_query["ScanIndexForward"] = False
    primary_rows, _ = _collect_top_movements(
        query_all_items_iter(tables.inventory, primary_query),
        limit=limit + 1,
        cursor_boundary=cursor_boundary,
        ordered_by_occurred_at=True,
    )
    legacy_query = _movement_base_query(
        unit_campaign_id,
        PRODUCT_KEY_PREFIX,
        product_id=None,
        movement_type=movement_type,
        show_and_sell_id=show_and_sell_id,
        profile_id=profile_id,
        start_at=start_at,
        end_at=end_at,
        consistent=True,
    )
    legacy_rows, _ = _collect_top_movements(
        query_all_items_iter(tables.inventory, legacy_query),
        limit=limit + 1,
        cursor_boundary=cursor_boundary,
        ordered_by_occurred_at=False,
    )
    return _collect_top_movements(
        _deduplicate_movements([*primary_rows, *legacy_rows]),
        limit=limit,
        cursor_boundary=cursor_boundary,
        ordered_by_occurred_at=False,
    )


def _iter_unique_movements(
    rows: Iterable[Mapping[str, Any]], cursor_boundary: Optional[tuple[str, str]]
) -> Iterable[tuple[tuple[str, str], Dict[str, Any]]]:
    seen: set[str] = set()
    for row in rows:
        key = _movement_sort_key(row)
        if cursor_boundary is not None and key >= cursor_boundary:
            continue
        if key[1] in seen:
            continue
        seen.add(key[1])
        yield key, cast(Dict[str, Any], dict(row))


def _collect_top_movements(
    rows: Iterable[Mapping[str, Any]],
    *,
    limit: int,
    cursor_boundary: Optional[tuple[str, str]],
    ordered_by_occurred_at: bool,
) -> tuple[List[Dict[str, Any]], bool]:
    keep = limit + 1
    heap: List[tuple[tuple[str, str], int, Dict[str, Any]]] = []
    counter = 0
    for key, item in _iter_unique_movements(rows, cursor_boundary):
        if ordered_by_occurred_at and len(heap) >= keep and key[0] < heap[0][0][0]:
            break
        entry = (key, counter, item)
        counter += 1
        if len(heap) < keep:
            heapq.heappush(heap, entry)
        elif key > heap[0][0]:
            heapq.heapreplace(heap, entry)
    ordered = [entry[2] for entry in sorted(heap, key=lambda item: item[0], reverse=True)]
    return ordered[:limit], len(heap) > limit


def list_inventory_movements_page(
    unit_campaign_id: str,
    *,
    product_id: Optional[str] = None,
    movement_type: Optional[str] = None,
    show_and_sell_id: Optional[str] = None,
    profile_id: Optional[str] = None,
    start_at: Optional[str] = None,
    end_at: Optional[str] = None,
    limit: int,
    cursor_boundary: Optional[tuple[str, str]] = None,
    consistent: bool = False,
) -> tuple[List[Dict[str, Any]], bool]:
    if start_at is not None and cursor_boundary is not None and cursor_boundary[0] < start_at:
        return [], False
    if product_id is not None:
        return _query_product_movements_page(
            unit_campaign_id,
            product_id,
            movement_type=movement_type,
            show_and_sell_id=show_and_sell_id,
            profile_id=profile_id,
            start_at=start_at,
            end_at=end_at,
            limit=limit,
            cursor_boundary=cursor_boundary,
            consistent=consistent,
        )
    if consistent:
        return _query_campaign_movements_consistent_page(
            unit_campaign_id,
            movement_type=movement_type,
            show_and_sell_id=show_and_sell_id,
            profile_id=profile_id,
            start_at=start_at,
            end_at=end_at,
            limit=limit,
            cursor_boundary=cursor_boundary,
        )
    query, ordered_by_occurred_at = _campaign_movements_query(
        unit_campaign_id,
        movement_type=movement_type,
        show_and_sell_id=show_and_sell_id,
        profile_id=profile_id,
        start_at=start_at,
        end_at=end_at,
        cursor_boundary=cursor_boundary,
    )
    return _collect_top_movements(
        query_all_items_iter(tables.inventory, query),
        limit=limit,
        cursor_boundary=cursor_boundary,
        ordered_by_occurred_at=ordered_by_occurred_at,
    )


def inventory_position_rows(unit_campaign_id: str, product_id: str) -> Dict[str, List[Dict[str, Any]]]:
    return product_inventory_sections(read_inventory_product_rows(unit_campaign_id, product_id))


def campaign_product_sections(
    unit_campaign_id: str, product_ids: Optional[Sequence[str]] = None
) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    if product_ids:
        return {str(pid): inventory_position_rows(unit_campaign_id, str(pid)) for pid in product_ids}
    sections: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for row in read_campaign_inventory_rows(unit_campaign_id):
        kind = _SECTION_BY_ENTITY_TYPE.get(str(row.get(ENTITY_TYPE_ATTRIBUTE)))
        if kind is None:
            continue
        product_id = row.get(PRODUCT_ID_ATTRIBUTE)
        if not isinstance(product_id, str) or not product_id:
            continue
        bucket = sections.setdefault(product_id, {"balance": [], "allocations": [], "custody": []})
        bucket[kind].append(dict(row))
    return dict(sorted(sections.items()))


def put_inventory_balance_action(item: Mapping[str, Any]) -> tuple[str, Dict[str, Any]]:
    return put_new_item_action(tables.inventory.table_name, item)


def put_inventory_movement_action(item: Mapping[str, Any]) -> tuple[str, Dict[str, Any]]:
    return put_new_item_action(tables.inventory.table_name, item)


def inventory_balance_delta_action(
    *,
    unit_campaign_id: str,
    product_id: str,
    existing: Optional[Mapping[str, Any]],
    expected_version: int,
    kernel_physical_delta: int = 0,
    council_on_order_delta: int = 0,
    sold_possession_delta: int = 0,
    now_iso: str,
) -> tuple[str, Dict[str, Any]]:
    names = {
        "#version": VERSION_ATTRIBUTE,
        "#updatedAt": UPDATED_AT_ATTRIBUTE,
    }
    values: Dict[str, Any] = {
        ":expectedVersion": wire_value(expected_version),
        ":one": wire_value(1),
        ":updatedAt": wire_value(normalize_moment(now_iso, UPDATED_AT_ATTRIBUTE)),
    }
    sets = ["#version = #version + :one", "#updatedAt = :updatedAt"]
    conditions = ["#version = :expectedVersion"]
    if kernel_physical_delta:
        _balance_delta_term(names, values, sets, conditions, KERNEL_PHYSICAL_QTY, "kernelDelta", kernel_physical_delta)
    if council_on_order_delta:
        _balance_delta_term(
            names, values, sets, conditions, COUNCIL_ON_ORDER_QTY, "councilDelta", council_on_order_delta
        )
    if sold_possession_delta:
        _balance_delta_term(
            names, values, sets, conditions, SOLD_IN_POSSESSION_QTY, "soldPossessionDelta", sold_possession_delta
        )
    if kernel_physical_delta or sold_possession_delta:
        _balance_condition(
            names,
            values,
            conditions,
            "physicalAbovePossession",
            KERNEL_PHYSICAL_QTY,
            _count(existing or {}, SOLD_IN_POSSESSION_QTY) + sold_possession_delta - kernel_physical_delta,
        )
    return (
        "Update",
        {
            "TableName": tables.inventory.table_name,
            "Key": wire_key(balance_key(unit_campaign_id, product_id)),
            "UpdateExpression": "SET " + ", ".join(sets),
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": values,
            "ConditionExpression": " AND ".join(conditions),
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def _balance_delta_term(
    names: Dict[str, str],
    values: Dict[str, Any],
    sets: List[str],
    conditions: List[str],
    attribute: str,
    placeholder: str,
    delta: int,
) -> None:
    names[f"#{attribute}"] = attribute
    values[f":{placeholder}"] = wire_value(delta)
    sets.append(f"#{attribute} = #{attribute} + :{placeholder}")
    if delta < 0:
        _balance_condition(names, values, conditions, f"{placeholder}Floor", attribute, -delta)


def _balance_condition(
    names: Dict[str, str],
    values: Dict[str, Any],
    conditions: List[str],
    placeholder: str,
    attribute: str,
    floor: int,
) -> None:
    if floor > 0:
        names[f"#{attribute}"] = attribute
        values[f":{placeholder}"] = wire_value(floor)
        conditions.append(f"#{attribute} >= :{placeholder}")


def put_scout_custody_action(item: Mapping[str, Any]) -> tuple[str, Dict[str, Any]]:
    return put_new_item_action(tables.inventory.table_name, item)


def scout_custody_delta_action(
    *,
    unit_campaign_id: str,
    product_id: str,
    profile_id: str,
    existing: Optional[Mapping[str, Any]],
    expected_version: int,
    with_scout_delta: int,
    now_iso: str,
) -> tuple[str, Dict[str, Any]]:
    names = {
        "#version": VERSION_ATTRIBUTE,
        "#updatedAt": UPDATED_AT_ATTRIBUTE,
        f"#{WITH_SCOUT_QTY}": WITH_SCOUT_QTY,
    }
    values: Dict[str, Any] = {
        ":expectedVersion": wire_value(expected_version),
        ":one": wire_value(1),
        ":updatedAt": wire_value(normalize_moment(now_iso, UPDATED_AT_ATTRIBUTE)),
        ":scoutDelta": wire_value(with_scout_delta),
    }
    sets = [
        "#version = #version + :one",
        "#updatedAt = :updatedAt",
        f"#{WITH_SCOUT_QTY} = #{WITH_SCOUT_QTY} + :scoutDelta",
    ]
    conditions = ["#version = :expectedVersion"]
    custody_floor = -with_scout_delta
    if custody_floor > 0:
        values[":scoutFloor"] = wire_value(custody_floor)
        conditions.append(f"#{WITH_SCOUT_QTY} >= :scoutFloor")
    return (
        "Update",
        {
            "TableName": tables.inventory.table_name,
            "Key": wire_key(custody_key(unit_campaign_id, product_id, profile_id)),
            "UpdateExpression": "SET " + ", ".join(sets),
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": values,
            "ConditionExpression": " AND ".join(conditions),
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )
