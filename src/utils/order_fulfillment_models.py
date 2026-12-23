from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional

from .dynamodb import tables
from .errors import AppError, ErrorCode
from .ids import ensure_campaign_id
from .inventory_models import (
    normalize_inventory_id,
    normalize_moment,
    normalize_quantity,
    normalize_signed_delta,
)
from .mutations import wire_key, wire_value
from .order_keys import ORDER_ID_PREFIX, ORDER_SORT_KEY_ATTRIBUTE, build_order_sort_key, parse_order_id
from .pagination import _call_with_retry, query_all_items, query_all_items_iter
from .unit_models import MAX_CAMPAIGN_ID_LENGTH, MAX_ID_LENGTH, MAX_ORDER_ID_LENGTH, normalize_required_text

PK_PREFIX: str = ORDER_ID_PREFIX

FULFILLMENT_SK_PREFIX = "FULFILLMENT"
REVERSAL_SK_PREFIX = "REVERSAL"


RECORD_TYPE_FULFILL = "FULFILL"
RECORD_TYPE_REVERSAL = "REVERSAL"

FULFILLMENT_RECORD_TYPES: frozenset[str] = frozenset({RECORD_TYPE_FULFILL, RECORD_TYPE_REVERSAL})

SOURCE_KERNEL_STOCK = "KERNEL_STOCK"
SOURCE_SCOUT_CUSTODY = "SCOUT_CUSTODY"
SOURCE_EXTERNAL_COUNCIL = "EXTERNAL_COUNCIL"

FULFILLMENT_SOURCES: frozenset[str] = frozenset({SOURCE_KERNEL_STOCK, SOURCE_SCOUT_CUSTODY, SOURCE_EXTERNAL_COUNCIL})

SOURCE_MOVES_STOCK: frozenset[str] = frozenset({SOURCE_KERNEL_STOCK, SOURCE_SCOUT_CUSTODY})


FULFILLMENT_ENTITY_TYPE = "OrderFulfillment"

FULFILLMENT_ID_ATTRIBUTE = "fulfillmentId"
ORDER_ID_ATTRIBUTE = "orderId"
CAMPAIGN_ID_ATTRIBUTE = "campaignId"
PROFILE_ID_ATTRIBUTE = "profileId"
UNIT_ID_ATTRIBUTE = "unitId"
UNIT_CAMPAIGN_ID_ATTRIBUTE = "unitCampaignId"
LINE_ITEM_ID_ATTRIBUTE = "lineItemId"
PRODUCT_ID_ATTRIBUTE = "productId"
RECORD_TYPE_ATTRIBUTE = "recordType"
QUANTITY_ATTRIBUTE = "quantity"
SOURCE_ATTRIBUTE = "source"
INVENTORY_MOVEMENT_ID_ATTRIBUTE = "inventoryMovementId"
REVERSAL_OF_FULFILLMENT_ID_ATTRIBUTE = "reversalOfFulfillmentId"
ACTOR_ACCOUNT_ID_ATTRIBUTE = "actorAccountId"
CREATED_AT_ATTRIBUTE = "createdAt"
ENTITY_TYPE_ATTRIBUTE = "entityType"

LINE_ITEMS_ATTRIBUTE = "lineItems"
FULFILLED_QUANTITY_ATTRIBUTE = "fulfilledQuantity"
FULFILLMENT_VERSION_ATTRIBUTE = "fulfillmentVersion"

ADMIN_ONLY_FULFILLMENT_FIELDS: frozenset[str] = frozenset({ACTOR_ACCOUNT_ID_ATTRIBUTE, INVENTORY_MOVEMENT_ID_ATTRIBUTE})


def _invalid(field: str, rule: str) -> AppError:
    return AppError(ErrorCode.INVALID_INPUT, f"{field} {rule}")


def normalize_fulfillment_record_type(value: Any, field: str = RECORD_TYPE_ATTRIBUTE) -> str:
    if not isinstance(value, str) or value not in FULFILLMENT_RECORD_TYPES:
        raise _invalid(field, "must be FULFILL or REVERSAL")
    return value


def normalize_fulfillment_source(value: Any, field: str = SOURCE_ATTRIBUTE) -> str:
    if not isinstance(value, str) or value not in FULFILLMENT_SOURCES:
        raise _invalid(field, "must be KERNEL_STOCK, SCOUT_CUSTODY, or EXTERNAL_COUNCIL")
    return value


def _optional_id(value: Any, field: str) -> Optional[str]:
    return None if value is None else normalize_inventory_id(value, field)


def _movement_link_rule(source: str, inventory_movement_id: Optional[str]) -> None:
    if source in SOURCE_MOVES_STOCK and inventory_movement_id is None:
        raise _invalid(
            INVENTORY_MOVEMENT_ID_ATTRIBUTE,
            f"a {source} fulfillment must name the inventory movement that moved the stock",
        )
    if source == SOURCE_EXTERNAL_COUNCIL and inventory_movement_id is not None:
        raise _invalid(
            INVENTORY_MOVEMENT_ID_ATTRIBUTE,
            "an EXTERNAL_COUNCIL fulfillment moves no Kernel balance, so it has no movement to name",
        )


def _reversal_link_rule(record_type: str, reversal_of_fulfillment_id: Optional[str]) -> None:
    if record_type == RECORD_TYPE_REVERSAL and reversal_of_fulfillment_id is None:
        raise _invalid(REVERSAL_OF_FULFILLMENT_ID_ATTRIBUTE, "a REVERSAL must name the fulfillment it reverses")
    if record_type == RECORD_TYPE_FULFILL and reversal_of_fulfillment_id is not None:
        raise _invalid(REVERSAL_OF_FULFILLMENT_ID_ATTRIBUTE, "only a REVERSAL names the fulfillment it reverses")


def fulfillment_partition_key(order_id: str) -> str:
    identifier = normalize_inventory_id(order_id, ORDER_ID_ATTRIBUTE, MAX_ORDER_ID_LENGTH)
    if identifier.startswith(f"{PK_PREFIX}#"):
        return identifier
    return f"{PK_PREFIX}#{identifier}"


def fulfillment_sort_key(created_at: str, fulfillment_id: str) -> str:
    moment = normalize_moment(created_at, CREATED_AT_ATTRIBUTE)
    identifier = normalize_inventory_id(fulfillment_id, FULFILLMENT_ID_ATTRIBUTE)
    return f"{FULFILLMENT_SK_PREFIX}#{moment}#{identifier}"


def reversal_sort_key(original_fulfillment_id: str) -> str:
    original = normalize_inventory_id(original_fulfillment_id, REVERSAL_OF_FULFILLMENT_ID_ATTRIBUTE)
    return f"{REVERSAL_SK_PREFIX}#{original}"


def build_fulfillment_item(
    *,
    fulfillment_id: Any,
    order_id: Any,
    campaign_id: Any,
    profile_id: Any,
    unit_id: Any,
    unit_campaign_id: Any,
    line_item_id: Any,
    product_id: Any,
    record_type: Any,
    quantity: Any,
    source: Any,
    actor_account_id: Any,
    created_at: Any,
    inventory_movement_id: Optional[Any] = None,
    reversal_of_fulfillment_id: Optional[Any] = None,
) -> Dict[str, Any]:
    kind = normalize_fulfillment_record_type(record_type)
    origin = normalize_fulfillment_source(source)
    movement_id = _optional_id(inventory_movement_id, INVENTORY_MOVEMENT_ID_ATTRIBUTE)
    reversal_of = _optional_id(reversal_of_fulfillment_id, REVERSAL_OF_FULFILLMENT_ID_ATTRIBUTE)
    _movement_link_rule(origin, movement_id)
    _reversal_link_rule(kind, reversal_of)
    identifier = normalize_inventory_id(fulfillment_id, FULFILLMENT_ID_ATTRIBUTE)
    moment = normalize_moment(created_at, CREATED_AT_ATTRIBUTE)
    sort_key = reversal_sort_key(reversal_of) if reversal_of is not None else fulfillment_sort_key(moment, identifier)
    optional: Dict[str, Any] = {
        UNIT_ID_ATTRIBUTE: _optional_id(unit_id, UNIT_ID_ATTRIBUTE),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: _optional_id(unit_campaign_id, UNIT_CAMPAIGN_ID_ATTRIBUTE),
        INVENTORY_MOVEMENT_ID_ATTRIBUTE: movement_id,
        REVERSAL_OF_FULFILLMENT_ID_ATTRIBUTE: reversal_of,
    }
    return {
        "pk": fulfillment_partition_key(str(order_id)),
        "sk": sort_key,
        ENTITY_TYPE_ATTRIBUTE: FULFILLMENT_ENTITY_TYPE,
        FULFILLMENT_ID_ATTRIBUTE: identifier,
        ORDER_ID_ATTRIBUTE: normalize_inventory_id(order_id, ORDER_ID_ATTRIBUTE, MAX_ORDER_ID_LENGTH),
        CAMPAIGN_ID_ATTRIBUTE: normalize_inventory_id(campaign_id, CAMPAIGN_ID_ATTRIBUTE, MAX_CAMPAIGN_ID_LENGTH),
        PROFILE_ID_ATTRIBUTE: normalize_inventory_id(profile_id, PROFILE_ID_ATTRIBUTE),
        LINE_ITEM_ID_ATTRIBUTE: normalize_inventory_id(line_item_id, LINE_ITEM_ID_ATTRIBUTE),
        PRODUCT_ID_ATTRIBUTE: normalize_inventory_id(product_id, PRODUCT_ID_ATTRIBUTE),
        RECORD_TYPE_ATTRIBUTE: kind,
        QUANTITY_ATTRIBUTE: normalize_quantity(quantity, QUANTITY_ATTRIBUTE, minimum=1),
        SOURCE_ATTRIBUTE: origin,
        ACTOR_ACCOUNT_ID_ATTRIBUTE: normalize_required_text(
            actor_account_id, ACTOR_ACCOUNT_ID_ATTRIBUTE, MAX_ID_LENGTH
        ),
        CREATED_AT_ATTRIBUTE: moment,
        **{name: value for name, value in optional.items() if value is not None},
    }


def _count(item: Mapping[str, Any], name: str) -> int:
    value = item.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        return 0
    return int(value)


def _text(item: Mapping[str, Any], name: str) -> Optional[str]:
    value = item.get(name)
    return value if isinstance(value, str) else None


def fulfillment_payload(item: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        FULFILLMENT_ID_ATTRIBUTE: _text(item, FULFILLMENT_ID_ATTRIBUTE),
        ORDER_ID_ATTRIBUTE: _text(item, ORDER_ID_ATTRIBUTE),
        CAMPAIGN_ID_ATTRIBUTE: _text(item, CAMPAIGN_ID_ATTRIBUTE),
        PROFILE_ID_ATTRIBUTE: _text(item, PROFILE_ID_ATTRIBUTE),
        UNIT_ID_ATTRIBUTE: _text(item, UNIT_ID_ATTRIBUTE),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: _text(item, UNIT_CAMPAIGN_ID_ATTRIBUTE),
        LINE_ITEM_ID_ATTRIBUTE: _text(item, LINE_ITEM_ID_ATTRIBUTE),
        PRODUCT_ID_ATTRIBUTE: _text(item, PRODUCT_ID_ATTRIBUTE),
        RECORD_TYPE_ATTRIBUTE: _text(item, RECORD_TYPE_ATTRIBUTE),
        QUANTITY_ATTRIBUTE: _count(item, QUANTITY_ATTRIBUTE),
        SOURCE_ATTRIBUTE: _text(item, SOURCE_ATTRIBUTE),
        INVENTORY_MOVEMENT_ID_ATTRIBUTE: _text(item, INVENTORY_MOVEMENT_ID_ATTRIBUTE),
        REVERSAL_OF_FULFILLMENT_ID_ATTRIBUTE: _text(item, REVERSAL_OF_FULFILLMENT_ID_ATTRIBUTE),
        ACTOR_ACCOUNT_ID_ATTRIBUTE: _text(item, ACTOR_ACCOUNT_ID_ATTRIBUTE),
        CREATED_AT_ATTRIBUTE: _text(item, CREATED_AT_ATTRIBUTE),
    }


def participant_fulfillment_payload(item: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        name: value for name, value in fulfillment_payload(item).items() if name not in ADMIN_ONLY_FULFILLMENT_FIELDS
    }


def _order_lines(order: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    lines = order.get(LINE_ITEMS_ATTRIBUTE)
    if not isinstance(lines, (list, tuple)):
        return []
    entries: List[Mapping[str, Any]] = []
    for entry in lines:
        if isinstance(entry, Mapping):
            entries.append(entry)
    return entries


def order_line_items(order: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    return _order_lines(order)


def find_order_line(order: Mapping[str, Any], line_item_id: str) -> Optional[Mapping[str, Any]]:
    return _find_line(order, line_item_id)


def _find_line(order: Mapping[str, Any], line_item_id: str) -> Optional[Mapping[str, Any]]:
    for line in _order_lines(order):
        if line.get(LINE_ITEM_ID_ATTRIBUTE) == line_item_id:
            return line
    return None


def line_quantity_violations(order: Mapping[str, Any], line_item_id: str, requested: int) -> Optional[str]:
    line = _find_line(order, line_item_id)
    if line is None:
        return f"this order has no line item {line_item_id}"
    if requested < 1:
        return f"{QUANTITY_ATTRIBUTE} must be at least 1"
    outstanding = _count(line, QUANTITY_ATTRIBUTE) - _count(line, FULFILLED_QUANTITY_ATTRIBUTE)
    if requested > outstanding:
        return f"line item {line_item_id} has {outstanding} of {_count(line, QUANTITY_ATTRIBUTE)} left unfulfilled"
    return None


def apply_line_fulfillment(order: Mapping[str, Any], line_item_id: str, delta: int) -> List[Dict[str, Any]]:
    line = _find_line(order, line_item_id)
    if line is None:
        raise AppError(ErrorCode.CONFLICT, f"this order has no line item {line_item_id}")
    amount = normalize_signed_delta(delta, "delta", nonzero=True)
    updated = _count(line, FULFILLED_QUANTITY_ATTRIBUTE) + amount
    ceiling = _count(line, QUANTITY_ATTRIBUTE)
    if updated < 0 or updated > ceiling:
        raise AppError(
            ErrorCode.CONFLICT,
            f"line item {line_item_id} cannot hold {FULFILLED_QUANTITY_ATTRIBUTE} of {updated}; it orders {ceiling}",
        )
    return [
        dict(entry, **{FULFILLED_QUANTITY_ATTRIBUTE: updated}) if entry is line else dict(entry)
        for entry in _order_lines(order)
    ]


def fulfillment_version_condition(expected_version: int) -> Dict[str, Any]:
    placeholder = f"#{FULFILLMENT_VERSION_ATTRIBUTE}"
    exists = f"attribute_exists(#{ORDER_ID_ATTRIBUTE})"
    equality = f"{placeholder} = :expectedFulfillmentVersion"
    version_test = f"(attribute_not_exists({placeholder}) OR {equality})" if expected_version == 0 else equality
    return {
        "ConditionExpression": f"{version_test} AND {exists}",
        "ExpressionAttributeNames": {
            placeholder: FULFILLMENT_VERSION_ATTRIBUTE,
            f"#{ORDER_ID_ATTRIBUTE}": ORDER_ID_ATTRIBUTE,
        },
        "ExpressionAttributeValues": {":expectedFulfillmentVersion": wire_value(expected_version)},
    }


def new_fulfillment_id() -> str:
    return str(uuid.uuid4())


def order_row_key(order_id: Any) -> Optional[Dict[str, str]]:
    parsed = parse_order_id(order_id)
    campaign_id = ensure_campaign_id(parsed[0]) if parsed is not None else None
    if campaign_id is None:
        return None
    return {"campaignId": campaign_id, "orderId": str(order_id)}


def fulfillment_rows(order_id: Any) -> List[Dict[str, Any]]:
    return list(
        query_all_items(
            tables.order_fulfillments,
            {
                "KeyConditionExpression": "#pk = :pk",
                "ExpressionAttributeNames": {"#pk": "pk"},
                "ExpressionAttributeValues": {":pk": fulfillment_partition_key(str(order_id))},
                "ConsistentRead": True,
            },
        )
    )


def find_fulfillment(order_id: Any, fulfillment_id: Any) -> Optional[Dict[str, Any]]:
    wanted = normalize_inventory_id(fulfillment_id, FULFILLMENT_ID_ATTRIBUTE)
    for row in fulfillment_rows(order_id):
        if row.get(FULFILLMENT_ID_ATTRIBUTE) == wanted:
            return row
    return None


ORDER_ID_INDEX = "orderId-index"
UNIT_CAMPAIGN_ORDER_SORT_KEY_INDEX = "unitCampaignId-orderSortKey-index"


def _query_orders_with_retry(kwargs: Dict[str, Any], label: str) -> Dict[str, Any]:
    def _run(**query_kwargs: Any) -> Dict[str, Any]:
        return dict(tables.orders.query(**query_kwargs))

    return _call_with_retry(_run, kwargs, label)


def lookup_order_by_id(order_id: str) -> Optional[Dict[str, Any]]:
    """Fetch an Order by ID via primary key, falling back to ``orderId-index`` for legacy IDs."""
    key = order_row_key(order_id)
    if key is not None:
        item = tables.orders.get_item(Key=key, ConsistentRead=True).get("Item")
        return item if isinstance(item, dict) else None
    response = _query_orders_with_retry(
        {
            "IndexName": ORDER_ID_INDEX,
            "KeyConditionExpression": "#orderId = :orderId",
            "ExpressionAttributeNames": {"#orderId": ORDER_ID_ATTRIBUTE},
            "ExpressionAttributeValues": {":orderId": order_id},
            "Limit": 1,
        },
        "orderId-index query",
    )
    items = response.get("Items") or []
    return items[0] if items else None


def scout_campaign_order_rows(campaign_id: str) -> List[Dict[str, Any]]:
    return list(
        query_all_items(
            tables.orders,
            {
                "KeyConditionExpression": "#campaignId = :campaignId",
                "ExpressionAttributeNames": {"#campaignId": CAMPAIGN_ID_ATTRIBUTE},
                "ExpressionAttributeValues": {":campaignId": campaign_id},
                "ConsistentRead": True,
            },
        )
    )


def scout_campaign_has_unindexed_joined_orders(
    campaign_id: str,
    unit_campaign_id: str,
) -> bool:
    """Return True if a Scout Campaign holds any joined Order for ``unit_campaign_id`` lacking ``orderSortKey``."""
    query_kwargs: Dict[str, Any] = {
        "KeyConditionExpression": "#campaignId = :campaignId",
        "FilterExpression": "#unitCampaignId = :unitCampaignId AND attribute_not_exists(#orderSortKey)",
        "ExpressionAttributeNames": {
            "#campaignId": CAMPAIGN_ID_ATTRIBUTE,
            "#unitCampaignId": UNIT_CAMPAIGN_ID_ATTRIBUTE,
            "#orderSortKey": ORDER_SORT_KEY_ATTRIBUTE,
        },
        "ExpressionAttributeValues": {
            ":campaignId": campaign_id,
            ":unitCampaignId": unit_campaign_id,
        },
        "Select": "COUNT",
        "ConsistentRead": True,
    }
    while True:
        response = _query_orders_with_retry(query_kwargs, "orders count query")
        if int(response.get("Count") or 0) > 0:
            return True
        last_evaluated_key = response.get("LastEvaluatedKey")
        if last_evaluated_key is None:
            return False
        query_kwargs["ExclusiveStartKey"] = last_evaluated_key


def iter_unit_campaign_order_rows(
    unit_campaign_id: str,
    *,
    lower_sort_key: Optional[str] = None,
    upper_sort_key: Optional[str] = None,
    campaign_id: Optional[str] = None,
    profile_id: Optional[str] = None,
    page_size: Optional[int] = None,
) -> Iterable[Dict[str, Any]]:
    """Yield a Unit Campaign's Orders from newest to oldest via its orderSortKey GSI.

    Uses ``query_all_items_iter`` so callers that stop once a report page is full
    do not request or evaluate subsequent DynamoDB pages.
    """
    names: Dict[str, str] = {"#unitCampaignId": UNIT_CAMPAIGN_ID_ATTRIBUTE}
    values: Dict[str, Any] = {":unitCampaignId": unit_campaign_id}
    key_conditions = ["#unitCampaignId = :unitCampaignId"]
    if lower_sort_key is not None and upper_sort_key is not None:
        names["#orderSortKey"] = ORDER_SORT_KEY_ATTRIBUTE
        values[":lowerSortKey"] = lower_sort_key
        values[":upperSortKey"] = upper_sort_key
        key_conditions.append("#orderSortKey BETWEEN :lowerSortKey AND :upperSortKey")
    elif lower_sort_key is not None:
        names["#orderSortKey"] = ORDER_SORT_KEY_ATTRIBUTE
        values[":lowerSortKey"] = lower_sort_key
        key_conditions.append("#orderSortKey >= :lowerSortKey")
    elif upper_sort_key is not None:
        names["#orderSortKey"] = ORDER_SORT_KEY_ATTRIBUTE
        values[":upperSortKey"] = upper_sort_key
        key_conditions.append("#orderSortKey <= :upperSortKey")

    query_kwargs: Dict[str, Any] = {
        "IndexName": UNIT_CAMPAIGN_ORDER_SORT_KEY_INDEX,
        "KeyConditionExpression": " AND ".join(key_conditions),
        "ScanIndexForward": False,
    }
    filters: List[str] = []
    if campaign_id is not None:
        names["#campaignId"] = CAMPAIGN_ID_ATTRIBUTE
        values[":campaignId"] = campaign_id
        filters.append("#campaignId = :campaignId")
    if profile_id is not None:
        names["#profileId"] = PROFILE_ID_ATTRIBUTE
        values[":profileId"] = profile_id
        filters.append("#profileId = :profileId")
    if filters:
        query_kwargs["FilterExpression"] = " AND ".join(filters)
    if page_size is not None:
        query_kwargs["Limit"] = page_size
    query_kwargs["ExpressionAttributeNames"] = names
    query_kwargs["ExpressionAttributeValues"] = values
    yield from query_all_items_iter(tables.orders, query_kwargs)


def wire_line_item_value(value: Any) -> Dict[str, Any]:
    if isinstance(value, bool):
        return {"BOOL": value}
    if isinstance(value, (int, Decimal)):
        return {"N": str(value)}
    if isinstance(value, float):
        return {"N": repr(value)}
    if value is None:
        return {"NULL": True}
    return {"S": str(value)}


def wire_line_items(lines: List[Mapping[str, Any]]) -> Dict[str, Any]:
    return {"L": [{"M": {name: wire_line_item_value(value) for name, value in line.items()}} for line in lines]}


def order_fulfillment_update_action(
    *, order: Mapping[str, Any], line_items: List[Mapping[str, Any]], expected_version: int, occurred_at: str
) -> tuple[str, Dict[str, Any]]:
    # WORK-595: line math uses the snapshot; without this check two requests reading
    # version 0 can commit against versions 0 and 1, recording two fills while counting one.
    read_version = _count(order, FULFILLMENT_VERSION_ATTRIBUTE)
    if read_version != expected_version:
        raise AppError(
            ErrorCode.CONFLICT,
            f"the Order changed since it was read: expected fulfillmentVersion {expected_version}, read {read_version}",
            details={"subcode": "VERSION_MISMATCH"},
        )

    condition = fulfillment_version_condition(expected_version)
    names = dict(condition["ExpressionAttributeNames"])
    names["#" + LINE_ITEMS_ATTRIBUTE] = LINE_ITEMS_ATTRIBUTE
    names["#" + FULFILLMENT_VERSION_ATTRIBUTE] = FULFILLMENT_VERSION_ATTRIBUTE
    names["#updatedAt"] = "updatedAt"
    values = dict(condition["ExpressionAttributeValues"])
    values[":lineItems"] = wire_line_items(line_items)
    values[":nextFulfillmentVersion"] = wire_value(expected_version + 1)
    values[":updatedAt"] = wire_value(normalize_moment(occurred_at, "updatedAt"))
    update_expression = (
        "SET #lineItems = :lineItems, #fulfillmentVersion = :nextFulfillmentVersion, #updatedAt = :updatedAt"
    )
    scope = order.get(UNIT_CAMPAIGN_ID_ATTRIBUTE)
    if isinstance(scope, str) and scope:
        names["#" + ORDER_SORT_KEY_ATTRIBUTE] = ORDER_SORT_KEY_ATTRIBUTE
        moment = order.get("orderDate") or order.get("createdAt")
        values[":orderSortKey"] = wire_value(build_order_sort_key(moment, order[ORDER_ID_ATTRIBUTE]))
        update_expression += f", #{ORDER_SORT_KEY_ATTRIBUTE} = :orderSortKey"
    elif UNIT_CAMPAIGN_ID_ATTRIBUTE in order and scope is None:
        names["#" + UNIT_CAMPAIGN_ID_ATTRIBUTE] = UNIT_CAMPAIGN_ID_ATTRIBUTE
        update_expression += f" REMOVE #{UNIT_CAMPAIGN_ID_ATTRIBUTE}"
    return (
        "Update",
        {
            "TableName": tables.orders.table_name,
            "Key": wire_key({"campaignId": order[CAMPAIGN_ID_ATTRIBUTE], "orderId": order[ORDER_ID_ATTRIBUTE]}),
            "UpdateExpression": update_expression,
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": values,
            "ConditionExpression": condition["ConditionExpression"],
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def put_fulfillment_action(item: Mapping[str, Any]) -> tuple[str, Dict[str, Any]]:
    return (
        "Put",
        {
            "TableName": tables.order_fulfillments.table_name,
            "Item": {name: wire_value(value) for name, value in item.items()},
            "ConditionExpression": "attribute_not_exists(#pk) AND attribute_not_exists(#sk)",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )
