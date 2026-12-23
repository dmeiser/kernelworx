from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, NoReturn, Optional, Sequence, Tuple, cast

from . import inventory_models, show_and_sell_models
from .dynamodb import batch_get_chunked, tables
from .errors import AppError, ErrorCode
from .inventory_models import (
    ACTOR_ACCOUNT_ID_ATTRIBUTE,
    ALLOCATED_QTY,
    ALLOCATION_OPEN,
    FULFILLMENT_ID_ATTRIBUTE,
    KERNEL_PHYSICAL_QTY,
    RELEASED_QTY,
    REMAINING_QTY,
    SOLD_IN_POSSESSION_QTY,
    SOLD_QTY,
    VERSION_ATTRIBUTE,
)
from .mutations import wire_key
from .pagination import query_all_items
from .sale_payment_models import expected_cash_cents
from .show_and_sell_models import (
    CREATED_AT_ATTRIBUTE,
    PRODUCT_IDS_ATTRIBUTE,
    SALE_SK_PREFIX,
    SHOW_AND_SELL_ID_ATTRIBUTE,
    STATUS_ATTRIBUTE,
    UNIT_CAMPAIGN_ID_ATTRIBUTE,
    UNIT_ID_ATTRIBUTE,
    UPDATED_AT_ATTRIBUTE,
    UPDATED_BY_ATTRIBUTE,
    WE_OWE_FULFILLMENT_SK_MARKER,
    WE_OWE_SK_PREFIX,
    WE_OWE_STATUS_CLOSED,
    WE_OWE_STATUS_OPEN,
    event_metadata_key,
    event_we_owe_rows,
    query_partition_prefix_rows,
    show_and_sell_pk,
    we_owe_fulfillment_rows,
    wire_item,
    wire_item_value,
)
from .unit_models import MAX_ID_LENGTH, normalize_optional_text, normalize_required_text

SALE_ENTITY_TYPE = "ShowAndSellSale"
SALE_REVISION_ENTITY_TYPE = "ShowAndSellSaleRevision"
WE_OWE_ENTITY_TYPE = "WeOweObligation"

SALE_STATUS_ACTIVE = "ACTIVE"
SALE_STATUS_VOIDED = "VOIDED"
SALE_STATUSES: frozenset[str] = frozenset({SALE_STATUS_ACTIVE, SALE_STATUS_VOIDED})

WE_OWE_CLOSE_FULFILLED = "FULFILLED"
WE_OWE_CLOSE_CANCELLED = "CANCELLED"
WE_OWE_CLOSE_REASONS: frozenset[str] = frozenset({WE_OWE_CLOSE_FULFILLED, WE_OWE_CLOSE_CANCELLED})

WE_OWE_FULFILLMENT_ENTITY_TYPE = "WeOweFulfillment"

WE_OWE_SOURCE_KERNEL = "KERNEL_STOCK"
WE_OWE_SOURCE_EXTERNAL = "EXTERNAL_COUNCIL"
WE_OWE_SOURCES: frozenset[str] = frozenset({WE_OWE_SOURCE_KERNEL, WE_OWE_SOURCE_EXTERNAL})


SALE_ID_ATTRIBUTE = "saleId"
SALE_AT_ATTRIBUTE = "saleAt"
ENTERED_BY_ATTRIBUTE = "enteredByAccountId"
BUYER_NAME_ATTRIBUTE = "buyerName"
BUYER_PHONE_ATTRIBUTE = "buyerPhone"
BUYER_EMAIL_ATTRIBUTE = "buyerEmail"
LINE_ITEMS_ATTRIBUTE = "lineItems"
TOTAL_CENTS_ATTRIBUTE = "totalCents"
PAYMENT_SNAPSHOT_ATTRIBUTE = "paymentMethodSnapshot"
REVISION_ATTRIBUTE = "revision"
VOIDED_BY_ATTRIBUTE = "voidedByAccountId"
VOIDED_AT_ATTRIBUTE = "voidedAt"
IDEMPOTENCY_KEY_ATTRIBUTE = "idempotencyKey"

LINE_ITEM_ID_ATTRIBUTE = "lineItemId"
PRODUCT_ID_ATTRIBUTE = "productId"
PRODUCT_NAME_SNAPSHOT_ATTRIBUTE = "productNameSnapshot"
UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE = "unitPriceCentsSnapshot"
IMMEDIATE_QTY_ATTRIBUTE = "immediateQty"
WE_OWE_QTY_ATTRIBUTE = "weOweQty"
SUBTOTAL_CENTS_ATTRIBUTE = "subtotalCents"

WE_OWE_ID_ATTRIBUTE = "weOweId"
SALE_ID_LINK_ATTRIBUTE = "saleId"
ORIGINAL_QTY_ATTRIBUTE = "originalQty"
FULFILLED_QTY_ATTRIBUTE = "fulfilledQty"
CANCELLED_QTY_ATTRIBUTE = "cancelledQty"
RESERVED_QTY_ATTRIBUTE = "reservedQty"
REMAINING_QTY_ATTRIBUTE = REMAINING_QTY
UNCOVERED_QTY_ATTRIBUTE = "uncoveredQty"
VALUE_CENTS_SNAPSHOT_ATTRIBUTE = "valueCentsSnapshot"
CLOSE_REASON_ATTRIBUTE = "closeReason"
CLOSED_AT_ATTRIBUTE = "closedAt"


FULFILLMENT_QTY_ATTRIBUTE = "quantity"
FULFILLMENT_SOURCE_ATTRIBUTE = "source"
FULFILLMENT_MOVEMENT_ATTRIBUTE = "inventoryMovementId"

TARGET_RESERVED_QTY_ARGUMENT = "targetReservedQty"

CORRECTED_BY_ATTRIBUTE = "correctedByAccountId"
CORRECTED_AT_ATTRIBUTE = "correctedAt"
REASON_ATTRIBUTE = "reason"


MAX_MONEY_CENTS = 100_000_000
MAX_BUYER_NAME_LENGTH = 200
MAX_BUYER_PHONE_LENGTH = 40
MAX_BUYER_EMAIL_LENGTH = 254
MAX_SALE_REASON_LENGTH = 500
MAX_LINE_ITEMS = 100


INSUFFICIENT_EVENT_STOCK = "INSUFFICIENT_EVENT_STOCK"
NO_EVENT_ALLOCATION = "NO_EVENT_ALLOCATION"
FULFILLED_WE_OWE_PROTECTED = "FULFILLED_WE_OWE_PROTECTED"
LINE_ITEM_NOT_FOUND = "LINE_ITEM_NOT_FOUND"
DUPLICATE_LINE_ITEM = "DUPLICATE_LINE_ITEM"
SALE_ALREADY_VOIDED = "SALE_ALREADY_VOIDED"
WE_OWE_NOT_ENABLED = "WE_OWE_NOT_ENABLED"


WE_OWE_OBLIGATION_CLOSED = "WE_OWE_OBLIGATION_CLOSED"
RESERVATION_ABOVE_REMAINING = "RESERVATION_ABOVE_REMAINING"
RESERVATION_ABOVE_UNASSIGNED = "RESERVATION_ABOVE_UNASSIGNED"
FULFILLMENT_ABOVE_REMAINING = "FULFILLMENT_ABOVE_REMAINING"
FULFILLMENT_ABOVE_RESERVED = "FULFILLMENT_ABOVE_RESERVED"
FULFILLMENT_ABOVE_UNCOVERED = "FULFILLMENT_ABOVE_UNCOVERED"
WE_OWE_VERSION_STALE = "WE_OWE_VERSION_STALE"

SALE_STATE_LIVE = "LIVE"
SALE_STATE_DRAFT = "DRAFT"


def _invalid(field: str, rule: str) -> AppError:
    return AppError(ErrorCode.INVALID_INPUT, f"{field} {rule}")


def _refuse(code: str, message: str, **details: Any) -> NoReturn:
    raise AppError(ErrorCode.CONFLICT, message, details={"subcode": code, **details})


def new_sale_id() -> str:
    return str(uuid.uuid4())


def new_line_item_id() -> str:
    return str(uuid.uuid4())


def new_we_owe_id() -> str:
    return str(uuid.uuid4())


def new_fulfillment_id() -> str:
    return str(uuid.uuid4())


def normalize_fulfillment_id(value: Any, field: str = FULFILLMENT_ID_ATTRIBUTE) -> str:
    return normalize_sale_key_id(value, field)


def normalize_sale_key_id(value: Any, field: str, max_length: int = MAX_ID_LENGTH) -> str:
    text = normalize_required_text(value, field, max_length)
    if "#" in text and (text.startswith("#") or text.endswith("#") or "##" in text):
        raise _invalid(field, "must not contain an empty # segment")
    return text


def normalize_sale_id(value: Any, field: str = SALE_ID_ATTRIBUTE) -> str:
    return normalize_sale_key_id(value, field)


def normalize_we_owe_id(value: Any, field: str = WE_OWE_ID_ATTRIBUTE) -> str:
    return normalize_sale_key_id(value, field)


def normalize_line_item_id(value: Any, field: str = LINE_ITEM_ID_ATTRIBUTE) -> str:
    return normalize_sale_key_id(value, field)


def normalize_sale_at(value: Any, field: str = SALE_AT_ATTRIBUTE) -> str:
    return show_and_sell_models.normalize_moment(value, field)


def normalize_buyer_name(value: Any, field: str = BUYER_NAME_ATTRIBUTE) -> Optional[str]:
    return normalize_optional_text(value, field, MAX_BUYER_NAME_LENGTH)


def normalize_buyer_name_filter(value: Any, field: str) -> str:
    return normalize_required_text(value, field, MAX_BUYER_NAME_LENGTH)


def normalize_buyer_phone(value: Any, field: str = BUYER_PHONE_ATTRIBUTE) -> Optional[str]:
    return normalize_optional_text(value, field, MAX_BUYER_PHONE_LENGTH)


def normalize_buyer_email(value: Any, field: str = BUYER_EMAIL_ATTRIBUTE) -> Optional[str]:
    return normalize_optional_text(value, field, MAX_BUYER_EMAIL_LENGTH)


def normalize_sale_reason(value: Any, field: str = REASON_ATTRIBUTE) -> str:
    return normalize_required_text(value, field, MAX_SALE_REASON_LENGTH)


def normalize_sale_status(value: Any, field: str = STATUS_ATTRIBUTE) -> str:
    if not isinstance(value, str) or value not in SALE_STATUSES:
        raise _invalid(field, f"must be one of {', '.join(sorted(SALE_STATUSES))}")
    return value


def normalize_we_owe_status(value: Any, field: str = STATUS_ATTRIBUTE) -> str:
    if not isinstance(value, str) or value not in {WE_OWE_STATUS_OPEN, WE_OWE_STATUS_CLOSED}:
        raise _invalid(field, f"must be one of {WE_OWE_STATUS_OPEN}, {WE_OWE_STATUS_CLOSED}")
    return value


def normalize_we_owe_close_reason(value: Any, field: str = CLOSE_REASON_ATTRIBUTE) -> str:
    if not isinstance(value, str) or value not in WE_OWE_CLOSE_REASONS:
        raise _invalid(field, f"must be one of {', '.join(sorted(WE_OWE_CLOSE_REASONS))}")
    return value


def normalize_we_owe_source(value: Any, field: str = FULFILLMENT_SOURCE_ATTRIBUTE) -> str:
    if not isinstance(value, str) or value not in WE_OWE_SOURCES:
        raise _invalid(field, f"must be one of {', '.join(sorted(WE_OWE_SOURCES))}")
    return value


def normalize_reservation_target(value: Any, field: str = TARGET_RESERVED_QTY_ARGUMENT) -> int:
    return normalize_quantity(value, field)


def normalize_fulfillment_qty(value: Any, field: str = FULFILLMENT_QTY_ATTRIBUTE) -> int:
    return inventory_models.normalize_quantity(value, field, minimum=1)


def normalize_quantity(value: Any, field: str) -> int:
    return inventory_models.normalize_quantity(value, field)


def normalize_money_cents(value: Any, field: str) -> int:
    return inventory_models.normalize_quantity(value, field, maximum=MAX_MONEY_CENTS)


def unit_price_cents(price: Any) -> int:
    # Capped here, mirroring the JS unitPriceCents, so safety never depends
    # on every caller remembering normalize_money_cents downstream. The
    # finite/sign checks stay outside the try so broadening its except
    # can never misreport a negative price as "must be a number".
    if isinstance(price, bool) or not isinstance(price, (int, float, Decimal, str)):
        raise _invalid("price", "must be a number")
    try:
        decimal_price = Decimal(str(price))
    except InvalidOperation, ValueError, ArithmeticError:
        raise _invalid("price", "must be a number") from None
    if not decimal_price.is_finite():
        raise _invalid("price", "must be a number")
    if decimal_price < 0:
        raise _invalid("price", "must not be negative")
    try:
        amount = (decimal_price * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    except InvalidOperation, ValueError, ArithmeticError:
        raise _invalid("price", "must be a number") from None
    if amount > MAX_MONEY_CENTS:
        raise _invalid("price", f"must not exceed {MAX_MONEY_CENTS} cents")
    return int(amount)


def sale_sk(sale_id: str) -> str:
    return f"{SALE_SK_PREFIX}#{sale_id}"


def sale_key(show_and_sell_id: str, sale_id: str) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": sale_sk(sale_id)}


def sale_revision_sk(sale_id: str, revision: int) -> str:
    return f"{sale_sk(sale_id)}#REVISION#{int(revision)}"


def sale_revision_key(show_and_sell_id: str, sale_id: str, revision: int) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": sale_revision_sk(sale_id, revision)}


def we_owe_sk(we_owe_id: str) -> str:
    return f"{WE_OWE_SK_PREFIX}#{we_owe_id}"


def we_owe_key(show_and_sell_id: str, we_owe_id: str) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": we_owe_sk(we_owe_id)}


def we_owe_fulfillment_sk(we_owe_id: str, fulfillment_id: str) -> str:
    return f"{we_owe_sk(we_owe_id)}{WE_OWE_FULFILLMENT_SK_MARKER}{fulfillment_id}"


def we_owe_fulfillment_key(show_and_sell_id: str, we_owe_id: str, fulfillment_id: str) -> Dict[str, str]:
    return {"pk": show_and_sell_pk(show_and_sell_id), "sk": we_owe_fulfillment_sk(we_owe_id, fulfillment_id)}


def read_sale(show_and_sell_id: str, sale_id: str) -> Optional[Dict[str, Any]]:
    response = tables.show_and_sells.get_item(Key=sale_key(show_and_sell_id, sale_id), ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if isinstance(item, Mapping) else None


def load_sale_or_not_found(show_and_sell_id: str, sale_id: str) -> Dict[str, Any]:
    row = read_sale(show_and_sell_id, sale_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell sale not found")
    return row


def read_we_owe(show_and_sell_id: str, we_owe_id: str) -> Optional[Dict[str, Any]]:
    response = tables.show_and_sells.get_item(Key=we_owe_key(show_and_sell_id, we_owe_id), ConsistentRead=True)
    item = response.get("Item")
    return dict(item) if isinstance(item, Mapping) else None


def load_we_owe_or_internal(show_and_sell_id: str, we_owe_id: str) -> Dict[str, Any]:
    row = read_we_owe(show_and_sell_id, we_owe_id)
    if row is None:
        raise AppError(ErrorCode.INTERNAL_ERROR, "the obligation could not be loaded")
    return row


def we_owe_row_by_id(we_owe_id: str) -> Optional[Dict[str, Any]]:
    found = [
        row
        for row in query_all_items(
            tables.show_and_sells,
            {
                "IndexName": "weOweId-index",
                "KeyConditionExpression": "#weOweId = :weOweId",
                "ExpressionAttributeNames": {"#weOweId": WE_OWE_ID_ATTRIBUTE},
                "ExpressionAttributeValues": {":weOweId": we_owe_id},
            },
        )
        if row.get("entityType") == WE_OWE_ENTITY_TYPE and WE_OWE_FULFILLMENT_SK_MARKER not in str(row.get("sk") or "")
    ]
    for row in found:
        show_and_sell_id = str(row.get(SHOW_AND_SELL_ID_ATTRIBUTE) or "")
        if not show_and_sell_id:
            continue
        authoritative = read_we_owe(show_and_sell_id, we_owe_id)
        if authoritative is not None:
            return authoritative
    return None


def load_we_owe_by_id_or_not_found(we_owe_id: str) -> Dict[str, Any]:
    row = we_owe_row_by_id(we_owe_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "We Owe obligation not found")
    return row


def _campaign_we_owe_candidates(unit_campaign_id: str) -> List[Tuple[str, str]]:
    rows: List[Dict[str, Any]] = []
    for state in (WE_OWE_STATUS_OPEN, WE_OWE_STATUS_CLOSED):
        rows.extend(
            query_all_items(
                tables.show_and_sells,
                {
                    "IndexName": "unitCampaignId-status-index",
                    "KeyConditionExpression": "#unitCampaignId = :unitCampaignId AND #status = :status",
                    "ExpressionAttributeNames": {
                        "#unitCampaignId": UNIT_CAMPAIGN_ID_ATTRIBUTE,
                        "#status": STATUS_ATTRIBUTE,
                    },
                    "ExpressionAttributeValues": {":unitCampaignId": unit_campaign_id, ":status": state},
                },
            )
        )
    candidates = {
        (str(row.get(SHOW_AND_SELL_ID_ATTRIBUTE) or ""), str(row.get(WE_OWE_ID_ATTRIBUTE) or ""))
        for row in rows
        if row.get("entityType") == WE_OWE_ENTITY_TYPE
        and WE_OWE_FULFILLMENT_SK_MARKER not in str(row.get("sk") or "")
        and row.get(SHOW_AND_SELL_ID_ATTRIBUTE)
        and row.get(WE_OWE_ID_ATTRIBUTE)
    }
    return sorted(candidates)


def _order_we_owe_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    newest_first = sorted(
        rows,
        key=lambda row: (str(row.get(CREATED_AT_ATTRIBUTE) or ""), str(row.get(WE_OWE_ID_ATTRIBUTE) or "")),
        reverse=True,
    )
    return sorted(newest_first, key=lambda row: 0 if str(row.get(STATUS_ATTRIBUTE) or "") == WE_OWE_STATUS_OPEN else 1)


def campaign_we_owe_rows(unit_campaign_id: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
    candidates = _campaign_we_owe_candidates(unit_campaign_id)
    authoritative: List[Dict[str, Any]] = []
    batch_get_chunked(
        tables.show_and_sells.table_name,
        [we_owe_key(show_and_sell_id, we_owe_id) for show_and_sell_id, we_owe_id in candidates],
        authoritative.append,
        consistent_read=True,
    )
    rows_by_id = {str(row.get(WE_OWE_ID_ATTRIBUTE) or ""): row for row in authoritative}
    filtered = [
        row
        for row in rows_by_id.values()
        if row.get("entityType") == WE_OWE_ENTITY_TYPE
        and (status is None or str(row.get(STATUS_ATTRIBUTE) or "") == status)
    ]
    return _order_we_owe_rows(filtered)


def we_owe_fulfillment_history(show_and_sell_id: str, we_owe_id: str) -> List[Dict[str, Any]]:
    rows = we_owe_fulfillment_rows(show_and_sell_id, we_owe_id)
    return sorted(
        rows,
        key=lambda row: (str(row.get(CREATED_AT_ATTRIBUTE) or ""), str(row.get(FULFILLMENT_ID_ATTRIBUTE) or "")),
    )


def sale_obligations(show_and_sell_id: str, sale_id: str) -> List[Dict[str, Any]]:
    rows = [row for row in event_we_owe_rows(show_and_sell_id) if str(row.get(SALE_ID_ATTRIBUTE) or "") == sale_id]
    return sorted(rows, key=lambda row: str(row.get(LINE_ITEM_ID_ATTRIBUTE) or ""))


def sale_revision_rows(show_and_sell_id: str, sale_id: str) -> List[Dict[str, Any]]:
    rows = query_partition_prefix_rows(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{sale_sk(sale_id)}#",
    )
    return sorted(rows, key=lambda row: int(row.get(REVISION_ATTRIBUTE) or 0))


def read_sale_revision(show_and_sell_id: str, sale_id: str, revision: int) -> Optional[Dict[str, Any]]:
    response = tables.show_and_sells.get_item(
        Key=sale_revision_key(show_and_sell_id, sale_id, revision), ConsistentRead=True
    )
    item = response.get("Item")
    return dict(item) if isinstance(item, Mapping) else None


def event_sale_rows(show_and_sell_id: str) -> List[Dict[str, Any]]:
    return query_partition_prefix_rows(
        tables.show_and_sells,
        show_and_sell_pk(show_and_sell_id),
        f"{SALE_SK_PREFIX}#",
        entity_type=SALE_ENTITY_TYPE,
    )


def _line_quantities(raw: Mapping[str, Any], index: int) -> Tuple[int, int]:
    immediate = normalize_quantity(raw.get(IMMEDIATE_QTY_ATTRIBUTE), f"lineItems[{index}].{IMMEDIATE_QTY_ATTRIBUTE}")
    we_owe = normalize_quantity(raw.get(WE_OWE_QTY_ATTRIBUTE), f"lineItems[{index}].{WE_OWE_QTY_ATTRIBUTE}")
    if immediate + we_owe < 1:
        raise _invalid(
            f"lineItems[{index}]",
            "must ask for at least one item: immediateQty + weOweQty must be greater than zero",
        )
    return immediate, we_owe


def normalize_sale_lines(value: Any) -> List[Dict[str, Any]]:
    return _normalize_lines(value, allow_line_ids=False)


def normalize_correction_lines(value: Any) -> List[Dict[str, Any]]:
    return _normalize_lines(value, allow_line_ids=True)


def _normalize_lines(value: Any, *, allow_line_ids: bool) -> List[Dict[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or not value:
        raise _invalid("lineItems", "must be a non-empty list of sale lines")
    if len(value) > MAX_LINE_ITEMS:
        raise _invalid("lineItems", f"must be at most {MAX_LINE_ITEMS} sale lines")
    lines: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(value):
        if not isinstance(raw, Mapping):
            raise _invalid(f"lineItems[{index}]", "must be an object")
        immediate, we_owe = _line_quantities(raw, index)
        line = {
            PRODUCT_ID_ATTRIBUTE: inventory_models.normalize_inventory_id(
                raw.get(PRODUCT_ID_ATTRIBUTE), f"lineItems[{index}].{PRODUCT_ID_ATTRIBUTE}"
            ),
            IMMEDIATE_QTY_ATTRIBUTE: immediate,
            WE_OWE_QTY_ATTRIBUTE: we_owe,
        }
        raw_id = raw.get(LINE_ITEM_ID_ATTRIBUTE)
        if allow_line_ids and raw_id is not None:
            line_item_id = normalize_line_item_id(raw_id, f"lineItems[{index}].{LINE_ITEM_ID_ATTRIBUTE}")
            if line_item_id in seen:
                raise AppError(
                    ErrorCode.INVALID_INPUT,
                    f"lineItems carries {LINE_ITEM_ID_ATTRIBUTE} {line_item_id} twice; a correction says each line's whole quantity once",
                    details={"subcode": DUPLICATE_LINE_ITEM, LINE_ITEM_ID_ATTRIBUTE: line_item_id},
                )
            seen.add(line_item_id)
            line[LINE_ITEM_ID_ATTRIBUTE] = line_item_id
        lines.append(line)
    return lines


def catalog_price_table(products: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {
        str(product["productId"]): {
            PRODUCT_NAME_SNAPSHOT_ATTRIBUTE: str(product["productName"]),
            UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE: unit_price_cents(product["price"]),
        }
        for product in products
        if isinstance(product, Mapping) and product.get("productId")
    }


def build_sale_line_item(
    *,
    line_item_id: str,
    product_id: str,
    product_name_snapshot: str,
    unit_price_cents_snapshot: int,
    immediate_qty: int,
    we_owe_qty: int,
) -> Dict[str, Any]:
    item = {
        LINE_ITEM_ID_ATTRIBUTE: normalize_line_item_id(line_item_id),
        PRODUCT_ID_ATTRIBUTE: inventory_models.normalize_inventory_id(product_id, PRODUCT_ID_ATTRIBUTE),
        PRODUCT_NAME_SNAPSHOT_ATTRIBUTE: normalize_required_text(
            product_name_snapshot, PRODUCT_NAME_SNAPSHOT_ATTRIBUTE, MAX_ID_LENGTH
        ),
        UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE: normalize_money_cents(
            unit_price_cents_snapshot, UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE
        ),
        IMMEDIATE_QTY_ATTRIBUTE: normalize_quantity(immediate_qty, IMMEDIATE_QTY_ATTRIBUTE),
        WE_OWE_QTY_ATTRIBUTE: normalize_quantity(we_owe_qty, WE_OWE_QTY_ATTRIBUTE),
    }
    item[SUBTOTAL_CENTS_ATTRIBUTE] = line_subtotal_cents(item)
    return item


def snapshot_line_items(
    lines: Sequence[Mapping[str, Any]], prices: Mapping[str, Mapping[str, Any]]
) -> List[Dict[str, Any]]:
    snapshot: List[Dict[str, Any]] = []
    for line in lines:
        product_id = str(line[PRODUCT_ID_ATTRIBUTE])
        offered = prices.get(product_id)
        if offered is None:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"{PRODUCT_ID_ATTRIBUTE} {product_id} is not a product of this campaign's catalog",
            )
        snapshot.append(
            build_sale_line_item(
                line_item_id=str(line.get(LINE_ITEM_ID_ATTRIBUTE) or new_line_item_id()),
                product_id=product_id,
                product_name_snapshot=str(offered[PRODUCT_NAME_SNAPSHOT_ATTRIBUTE]),
                unit_price_cents_snapshot=int(offered[UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE]),
                immediate_qty=int(line[IMMEDIATE_QTY_ATTRIBUTE]),
                we_owe_qty=int(line[WE_OWE_QTY_ATTRIBUTE]),
            )
        )
    return snapshot


def line_subtotal_cents(line: Mapping[str, Any]) -> int:
    quantity = int(line[IMMEDIATE_QTY_ATTRIBUTE]) + int(line[WE_OWE_QTY_ATTRIBUTE])
    return normalize_money_cents(quantity * int(line[UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE]), SUBTOTAL_CENTS_ATTRIBUTE)


def sale_total_cents(line_items: Sequence[Mapping[str, Any]]) -> int:
    return normalize_money_cents(sum(int(line[SUBTOTAL_CENTS_ATTRIBUTE]) for line in line_items), TOTAL_CENTS_ATTRIBUTE)


def reprice_line_item(line: Mapping[str, Any], immediate_qty: int, we_owe_qty: int) -> Dict[str, Any]:
    return build_sale_line_item(
        line_item_id=str(line[LINE_ITEM_ID_ATTRIBUTE]),
        product_id=str(line[PRODUCT_ID_ATTRIBUTE]),
        product_name_snapshot=str(line[PRODUCT_NAME_SNAPSHOT_ATTRIBUTE]),
        unit_price_cents_snapshot=int(line[UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE]),
        immediate_qty=immediate_qty,
        we_owe_qty=we_owe_qty,
    )


def sale_line_quantities(line_items: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    totals: Dict[str, int] = {}
    for line in line_items:
        product_id = str(line[PRODUCT_ID_ATTRIBUTE])
        totals[product_id] = totals.get(product_id, 0) + int(line[IMMEDIATE_QTY_ATTRIBUTE])
    return totals


def buyer_name_required(line_items: Sequence[Mapping[str, Any]]) -> bool:
    return any(int(line[WE_OWE_QTY_ATTRIBUTE]) > 0 for line in line_items)


_SALE_REQUIRED_ATTRIBUTES: Tuple[str, ...] = (
    SALE_ID_ATTRIBUTE,
    SHOW_AND_SELL_ID_ATTRIBUTE,
    UNIT_ID_ATTRIBUTE,
    UNIT_CAMPAIGN_ID_ATTRIBUTE,
    SALE_AT_ATTRIBUTE,
    ENTERED_BY_ATTRIBUTE,
    LINE_ITEMS_ATTRIBUTE,
    TOTAL_CENTS_ATTRIBUTE,
    PAYMENT_SNAPSHOT_ATTRIBUTE,
    REVISION_ATTRIBUTE,
    STATUS_ATTRIBUTE,
)
_SALE_LINE_REQUIRED_ATTRIBUTES: Tuple[str, ...] = (
    LINE_ITEM_ID_ATTRIBUTE,
    PRODUCT_ID_ATTRIBUTE,
    PRODUCT_NAME_SNAPSHOT_ATTRIBUTE,
    UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE,
    IMMEDIATE_QTY_ATTRIBUTE,
    WE_OWE_QTY_ATTRIBUTE,
    SUBTOTAL_CENTS_ATTRIBUTE,
)


def _missing_required(item: Mapping[str, Any], required: Sequence[str]) -> List[str]:
    return [f"{name} is required" for name in required if item.get(name) is None]


def sale_line_violations(line: Mapping[str, Any]) -> List[str]:
    missing = _missing_required(line, _SALE_LINE_REQUIRED_ATTRIBUTES)
    if missing:
        return missing
    quantity = int(line[IMMEDIATE_QTY_ATTRIBUTE]) + int(line[WE_OWE_QTY_ATTRIBUTE])
    violations: List[str] = []
    if quantity < 1:
        violations.append("immediateQty + weOweQty must be greater than zero")
    if int(line[SUBTOTAL_CENTS_ATTRIBUTE]) != quantity * int(line[UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE]):
        violations.append("subtotalCents must equal (immediateQty + weOweQty) * unitPriceCentsSnapshot")
    return violations


def sale_invariant_violations(item: Mapping[str, Any]) -> List[str]:
    violations = _missing_required(item, _SALE_REQUIRED_ATTRIBUTES)
    if violations:
        return violations
    lines = list(item[LINE_ITEMS_ATTRIBUTE] or [])
    if not lines:
        violations.append("lineItems must not be empty")
    for line in lines:
        violations.extend(sale_line_violations(line))
    violations.extend(_sale_total_violation(item, lines))
    violations.extend(_payment_snapshot_violations(item[PAYMENT_SNAPSHOT_ATTRIBUTE]))
    violations.extend(_sale_revision_violation(item))
    return violations


def _sale_total_violation(item: Mapping[str, Any], lines: Sequence[Mapping[str, Any]]) -> List[str]:
    subtotal_sum = sum(int(line.get(SUBTOTAL_CENTS_ATTRIBUTE) or 0) for line in lines)
    if subtotal_sum != int(item[TOTAL_CENTS_ATTRIBUTE]):
        return ["totalCents must equal the sum of the line subtotals"]
    return []


def _sale_revision_violation(item: Mapping[str, Any]) -> List[str]:
    revision = int(item[REVISION_ATTRIBUTE])
    if revision < 1:
        return ["revision must be a positive integer"]
    if revision > 1 and not item.get(CREATED_AT_ATTRIBUTE):
        return ["createdAt must be stored so a prior revision can be read as history"]
    return []


def _payment_snapshot_violations(snapshot: Any) -> List[str]:
    if not isinstance(snapshot, Mapping):
        return ["paymentMethodSnapshot must carry methodCode and displayName"]
    violations: List[str] = []
    code = snapshot.get("methodCode")
    if not isinstance(code, str) or not code:
        violations.append("paymentMethodSnapshot.methodCode is required")
    if not isinstance(snapshot.get("displayName"), str) or not str(snapshot.get("displayName")):
        violations.append("paymentMethodSnapshot.displayName is required")
    violations.extend(_other_details_violations(code, snapshot))
    return violations


def _other_details_violations(code: Any, snapshot: Mapping[str, Any]) -> List[str]:
    details = str(snapshot.get("otherDetails") or "").strip()
    if code == "OTHER" and not details:
        return ["paymentMethodSnapshot.otherDetails is required for the Other method"]
    if code not in (None, "OTHER") and details:
        return ["paymentMethodSnapshot.otherDetails belongs only to the Other method"]
    return []


def build_show_and_sell_sale_item(
    *,
    show_and_sell_id: str,
    unit_id: str,
    unit_campaign_id: str,
    sale_at: str,
    entered_by_account_id: str,
    line_items: Sequence[Mapping[str, Any]],
    payment_method_snapshot: Mapping[str, Any],
    idempotency_key: str,
    now_iso: str,
    sale_id: Optional[str] = None,
    buyer_name: Optional[str] = None,
    buyer_phone: Optional[str] = None,
    buyer_email: Optional[str] = None,
    revision: int = 1,
    status: str = SALE_STATUS_ACTIVE,
    created_at: Optional[str] = None,
    voided_by_account_id: Optional[str] = None,
    voided_at: Optional[str] = None,
    require_buyer_name: bool = True,
) -> Dict[str, Any]:
    buyer = normalize_buyer_name(buyer_name)
    if require_buyer_name and buyer is None and buyer_name_required(line_items):
        raise _invalid(
            BUYER_NAME_ATTRIBUTE,
            "is required because at least one line creates We Owe; a We Owe obligation has no Account, only a buyer name",
        )
    stable_sale_id = normalize_sale_id(sale_id or new_sale_id())
    item: Dict[str, Any] = {
        "pk": show_and_sell_pk(show_and_sell_id),
        "sk": sale_sk(stable_sale_id),
        "entityType": SALE_ENTITY_TYPE,
        SALE_ID_ATTRIBUTE: stable_sale_id,
        SHOW_AND_SELL_ID_ATTRIBUTE: show_and_sell_models.normalize_event_id(show_and_sell_id),
        UNIT_ID_ATTRIBUTE: normalize_sale_key_id(unit_id, UNIT_ID_ATTRIBUTE),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: normalize_sale_key_id(unit_campaign_id, UNIT_CAMPAIGN_ID_ATTRIBUTE),
        SALE_AT_ATTRIBUTE: normalize_sale_at(sale_at),
        ENTERED_BY_ATTRIBUTE: normalize_sale_key_id(entered_by_account_id, ENTERED_BY_ATTRIBUTE),
        LINE_ITEMS_ATTRIBUTE: [dict(line) for line in line_items],
        TOTAL_CENTS_ATTRIBUTE: sale_total_cents(line_items),
        PAYMENT_SNAPSHOT_ATTRIBUTE: dict(payment_method_snapshot),
        REVISION_ATTRIBUTE: normalize_quantity(revision, REVISION_ATTRIBUTE),
        STATUS_ATTRIBUTE: normalize_sale_status(status),
        IDEMPOTENCY_KEY_ATTRIBUTE: normalize_required_text(idempotency_key, IDEMPOTENCY_KEY_ATTRIBUTE, 128),
        CREATED_AT_ATTRIBUTE: show_and_sell_models.normalize_moment(created_at or now_iso, CREATED_AT_ATTRIBUTE),
        UPDATED_AT_ATTRIBUTE: show_and_sell_models.normalize_moment(now_iso, UPDATED_AT_ATTRIBUTE),
    }
    for name, value in _sale_optional_attributes(
        buyer, buyer_phone, buyer_email, voided_by_account_id, voided_at
    ).items():
        item[name] = value
    violations = sale_invariant_violations(item)
    if violations:
        raise _invalid("lineItems", f"would break the sale invariants: {'; '.join(violations)}")
    return item


def _sale_optional_attributes(
    buyer_name: Optional[str],
    buyer_phone: Optional[str],
    buyer_email: Optional[str],
    voided_by_account_id: Optional[str],
    voided_at: Optional[str],
) -> Dict[str, Any]:
    candidates: Tuple[Tuple[str, Any], ...] = (
        (BUYER_NAME_ATTRIBUTE, buyer_name),
        (BUYER_PHONE_ATTRIBUTE, normalize_buyer_phone(buyer_phone)),
        (BUYER_EMAIL_ATTRIBUTE, normalize_buyer_email(buyer_email)),
        (
            VOIDED_BY_ATTRIBUTE,
            None if voided_by_account_id is None else normalize_sale_key_id(voided_by_account_id, VOIDED_BY_ATTRIBUTE),
        ),
        (VOIDED_AT_ATTRIBUTE, None if voided_at is None else normalize_sale_at(voided_at)),
    )
    return {name: value for name, value in candidates if value is not None}


def build_sale_revision_item(
    sale_row: Mapping[str, Any],
    *,
    corrected_by_account_id: str,
    reason: str,
    corrected_at: str,
) -> Dict[str, Any]:
    sale_id = normalize_sale_id(sale_row[SALE_ID_ATTRIBUTE])
    show_and_sell_id = str(sale_row[SHOW_AND_SELL_ID_ATTRIBUTE])
    revision = int(sale_row[REVISION_ATTRIBUTE])
    if revision < 1:
        raise _invalid(REVISION_ATTRIBUTE, "must be a positive integer before a revision can be archived")
    item: Dict[str, Any] = {
        "pk": show_and_sell_pk(show_and_sell_id),
        "sk": sale_revision_sk(sale_id, revision),
        "entityType": SALE_REVISION_ENTITY_TYPE,
        SHOW_AND_SELL_ID_ATTRIBUTE: show_and_sell_id,
        UNIT_ID_ATTRIBUTE: sale_row[UNIT_ID_ATTRIBUTE],
        UNIT_CAMPAIGN_ID_ATTRIBUTE: sale_row[UNIT_CAMPAIGN_ID_ATTRIBUTE],
        SALE_ID_ATTRIBUTE: sale_id,
        REVISION_ATTRIBUTE: revision,
        SALE_AT_ATTRIBUTE: sale_row[SALE_AT_ATTRIBUTE],
        ENTERED_BY_ATTRIBUTE: sale_row[ENTERED_BY_ATTRIBUTE],
        LINE_ITEMS_ATTRIBUTE: [sale_line_payload(line) for line in sale_row[LINE_ITEMS_ATTRIBUTE]],
        TOTAL_CENTS_ATTRIBUTE: int(sale_row[TOTAL_CENTS_ATTRIBUTE]),
        PAYMENT_SNAPSHOT_ATTRIBUTE: dict(sale_row[PAYMENT_SNAPSHOT_ATTRIBUTE]),
        STATUS_ATTRIBUTE: normalize_sale_status(sale_row[STATUS_ATTRIBUTE]),
        CREATED_AT_ATTRIBUTE: sale_row[CREATED_AT_ATTRIBUTE],
        CORRECTED_BY_ATTRIBUTE: normalize_sale_key_id(corrected_by_account_id, CORRECTED_BY_ATTRIBUTE),
        CORRECTED_AT_ATTRIBUTE: normalize_sale_at(corrected_at),
        REASON_ATTRIBUTE: normalize_sale_reason(reason),
    }
    for name in (
        BUYER_NAME_ATTRIBUTE,
        BUYER_PHONE_ATTRIBUTE,
        BUYER_EMAIL_ATTRIBUTE,
        VOIDED_BY_ATTRIBUTE,
        VOIDED_AT_ATTRIBUTE,
    ):
        if sale_row.get(name) is not None:
            item[name] = sale_row[name]
    return item


def build_we_owe_item(
    *,
    show_and_sell_id: str,
    unit_campaign_id: str,
    sale_id: str,
    line_item: Mapping[str, Any],
    buyer_name: str,
    now_iso: str,
    we_owe_id: Optional[str] = None,
    quantity: Optional[int] = None,
) -> Dict[str, Any]:
    owed = (
        int(line_item[WE_OWE_QTY_ATTRIBUTE])
        if quantity is None
        else normalize_quantity(quantity, ORIGINAL_QTY_ATTRIBUTE)
    )
    if owed < 1:
        raise _invalid(WE_OWE_QTY_ATTRIBUTE, "must be greater than zero to create a We Owe obligation")
    price = int(line_item[UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE])
    obligation_id = normalize_we_owe_id(we_owe_id or new_we_owe_id())
    return {
        "pk": show_and_sell_pk(show_and_sell_id),
        "sk": we_owe_sk(obligation_id),
        "entityType": WE_OWE_ENTITY_TYPE,
        WE_OWE_ID_ATTRIBUTE: obligation_id,
        SHOW_AND_SELL_ID_ATTRIBUTE: show_and_sell_models.normalize_event_id(show_and_sell_id),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: normalize_sale_key_id(unit_campaign_id, UNIT_CAMPAIGN_ID_ATTRIBUTE),
        SALE_ID_ATTRIBUTE: normalize_sale_id(sale_id),
        LINE_ITEM_ID_ATTRIBUTE: normalize_line_item_id(line_item[LINE_ITEM_ID_ATTRIBUTE]),
        BUYER_NAME_ATTRIBUTE: normalize_required_text(buyer_name, BUYER_NAME_ATTRIBUTE, MAX_BUYER_NAME_LENGTH),
        PRODUCT_ID_ATTRIBUTE: inventory_models.normalize_inventory_id(
            line_item[PRODUCT_ID_ATTRIBUTE], PRODUCT_ID_ATTRIBUTE
        ),
        PRODUCT_NAME_SNAPSHOT_ATTRIBUTE: str(line_item[PRODUCT_NAME_SNAPSHOT_ATTRIBUTE]),
        ORIGINAL_QTY_ATTRIBUTE: owed,
        FULFILLED_QTY_ATTRIBUTE: 0,
        CANCELLED_QTY_ATTRIBUTE: 0,
        RESERVED_QTY_ATTRIBUTE: 0,
        REMAINING_QTY_ATTRIBUTE: owed,
        UNCOVERED_QTY_ATTRIBUTE: owed,
        VALUE_CENTS_SNAPSHOT_ATTRIBUTE: normalize_money_cents(owed * price, VALUE_CENTS_SNAPSHOT_ATTRIBUTE),
        STATUS_ATTRIBUTE: WE_OWE_STATUS_OPEN,
        VERSION_ATTRIBUTE: 1,
        CREATED_AT_ATTRIBUTE: show_and_sell_models.normalize_moment(now_iso, CREATED_AT_ATTRIBUTE),
    }


_WE_OWE_REQUIRED_ATTRIBUTES: Tuple[str, ...] = (
    WE_OWE_ID_ATTRIBUTE,
    SHOW_AND_SELL_ID_ATTRIBUTE,
    SALE_ID_ATTRIBUTE,
    LINE_ITEM_ID_ATTRIBUTE,
    BUYER_NAME_ATTRIBUTE,
    PRODUCT_ID_ATTRIBUTE,
    ORIGINAL_QTY_ATTRIBUTE,
    FULFILLED_QTY_ATTRIBUTE,
    CANCELLED_QTY_ATTRIBUTE,
    RESERVED_QTY_ATTRIBUTE,
    REMAINING_QTY_ATTRIBUTE,
    UNCOVERED_QTY_ATTRIBUTE,
    STATUS_ATTRIBUTE,
    VERSION_ATTRIBUTE,
)


def we_owe_invariant_violations(item: Mapping[str, Any]) -> List[str]:
    violations = _missing_required(item, _WE_OWE_REQUIRED_ATTRIBUTES)
    if violations:
        return violations
    violations.extend(_we_owe_quantity_violations(item))
    violations.extend(_we_owe_status_violations(item))
    return violations


def _we_owe_quantity_violations(item: Mapping[str, Any]) -> List[str]:
    original = int(item[ORIGINAL_QTY_ATTRIBUTE])
    fulfilled = int(item[FULFILLED_QTY_ATTRIBUTE])
    cancelled = int(item[CANCELLED_QTY_ATTRIBUTE])
    reserved = int(item[RESERVED_QTY_ATTRIBUTE])
    remaining = int(item[REMAINING_QTY_ATTRIBUTE])
    uncovered = int(item[UNCOVERED_QTY_ATTRIBUTE])
    violations: List[str] = []
    if original < fulfilled + cancelled or fulfilled + cancelled < 0:
        violations.append("originalQty must be at least fulfilledQty + cancelledQty")
    if remaining != original - fulfilled - cancelled:
        violations.append("remainingQty must equal originalQty - fulfilledQty - cancelledQty")
    if reserved < 0 or reserved > remaining:
        violations.append("reservedQty must stay between 0 and remainingQty")
    if uncovered != remaining - reserved:
        violations.append("uncoveredQty must equal remainingQty - reservedQty")
    return violations


def _we_owe_status_violations(item: Mapping[str, Any]) -> List[str]:
    status = str(item[STATUS_ATTRIBUTE])
    violations: List[str] = []
    if status not in {WE_OWE_STATUS_OPEN, WE_OWE_STATUS_CLOSED}:
        violations.append(f"status must be one of {WE_OWE_STATUS_OPEN}, {WE_OWE_STATUS_CLOSED}")
    elif status == WE_OWE_STATUS_CLOSED and (
        int(item[REMAINING_QTY_ATTRIBUTE]) != 0 or int(item[RESERVED_QTY_ATTRIBUTE]) != 0
    ):
        violations.append("status CLOSED requires remainingQty and reservedQty to be zero")
    if int(item[VERSION_ATTRIBUTE]) < 1:
        violations.append("version must be a positive integer")
    return violations


def build_we_owe_fulfillment_item(
    *,
    show_and_sell_id: str,
    we_owe_id: str,
    fulfillment_id: str,
    quantity: int,
    source: Any,
    actor_account_id: str,
    now_iso: str,
    inventory_movement_id: Optional[str] = None,
) -> Dict[str, Any]:
    kind = normalize_we_owe_source(source)
    record_id = normalize_fulfillment_id(fulfillment_id)
    item: Dict[str, Any] = {
        "pk": show_and_sell_pk(show_and_sell_id),
        "sk": we_owe_fulfillment_sk(normalize_we_owe_id(we_owe_id), record_id),
        "entityType": WE_OWE_FULFILLMENT_ENTITY_TYPE,
        WE_OWE_ID_ATTRIBUTE: normalize_we_owe_id(we_owe_id),
        FULFILLMENT_ID_ATTRIBUTE: record_id,
        FULFILLMENT_QTY_ATTRIBUTE: normalize_fulfillment_qty(quantity),
        FULFILLMENT_SOURCE_ATTRIBUTE: kind,
        ACTOR_ACCOUNT_ID_ATTRIBUTE: normalize_required_text(
            actor_account_id, ACTOR_ACCOUNT_ID_ATTRIBUTE, MAX_ID_LENGTH
        ),
        CREATED_AT_ATTRIBUTE: show_and_sell_models.normalize_moment(now_iso, CREATED_AT_ATTRIBUTE),
    }
    if inventory_movement_id is not None:
        item[FULFILLMENT_MOVEMENT_ATTRIBUTE] = inventory_models.normalize_inventory_id(
            inventory_movement_id, FULFILLMENT_MOVEMENT_ATTRIBUTE
        )
    violations = we_owe_fulfillment_invariant_violations(item)
    if violations:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "We Owe fulfillment record failed its own invariant: " + "; ".join(violations),
        )
    return item


_WE_OWE_FULFILLMENT_REQUIRED_ATTRIBUTES: Tuple[str, ...] = (
    WE_OWE_ID_ATTRIBUTE,
    FULFILLMENT_ID_ATTRIBUTE,
    FULFILLMENT_QTY_ATTRIBUTE,
    FULFILLMENT_SOURCE_ATTRIBUTE,
    ACTOR_ACCOUNT_ID_ATTRIBUTE,
    CREATED_AT_ATTRIBUTE,
)


def we_owe_fulfillment_invariant_violations(item: Mapping[str, Any]) -> List[str]:
    violations = _missing_required(item, _WE_OWE_FULFILLMENT_REQUIRED_ATTRIBUTES)
    if violations:
        return violations
    if VERSION_ATTRIBUTE in item:
        violations.append(f"{VERSION_ATTRIBUTE} would make an append-only record mutable")
    if int(item[FULFILLMENT_QTY_ATTRIBUTE]) < 1:
        violations.append("quantity must be a positive integer")
    source = str(item[FULFILLMENT_SOURCE_ATTRIBUTE])
    if source not in WE_OWE_SOURCES:
        violations.append(f"source must be one of {', '.join(sorted(WE_OWE_SOURCES))}")
    elif source == WE_OWE_SOURCE_KERNEL and not item.get(FULFILLMENT_MOVEMENT_ATTRIBUTE):
        violations.append("a KERNEL_STOCK fulfillment must name the inventory movement that moved the stock")
    elif source == WE_OWE_SOURCE_EXTERNAL and item.get(FULFILLMENT_MOVEMENT_ATTRIBUTE):
        violations.append("an EXTERNAL_COUNCIL fulfillment changed no Unit stock and must name no movement")
    return violations


def we_owe_fulfillment_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        FULFILLMENT_ID_ATTRIBUTE: str(row[FULFILLMENT_ID_ATTRIBUTE]),
        WE_OWE_ID_ATTRIBUTE: str(row[WE_OWE_ID_ATTRIBUTE]),
        FULFILLMENT_QTY_ATTRIBUTE: int(row[FULFILLMENT_QTY_ATTRIBUTE]),
        FULFILLMENT_SOURCE_ATTRIBUTE: str(row[FULFILLMENT_SOURCE_ATTRIBUTE]),
        FULFILLMENT_MOVEMENT_ATTRIBUTE: row.get(FULFILLMENT_MOVEMENT_ATTRIBUTE),
        ACTOR_ACCOUNT_ID_ATTRIBUTE: str(row[ACTOR_ACCOUNT_ID_ATTRIBUTE]),
        CREATED_AT_ATTRIBUTE: str(row[CREATED_AT_ATTRIBUTE]),
    }


def put_we_owe_fulfillment_action(item: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return (
        "Put",
        {
            "TableName": tables.show_and_sells.table_name,
            "Item": wire_item(item),
            "ConditionExpression": "attribute_not_exists(#pk) AND attribute_not_exists(#sk)",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def load_we_owe_fulfillment_or_internal(show_and_sell_id: str, we_owe_id: str, fulfillment_id: str) -> Dict[str, Any]:
    response = tables.show_and_sells.get_item(
        Key=we_owe_fulfillment_key(show_and_sell_id, we_owe_id, fulfillment_id), ConsistentRead=True
    )
    item = response.get("Item")
    if not isinstance(item, Mapping):
        raise AppError(ErrorCode.INTERNAL_ERROR, "the fulfillment record could not be loaded")
    return dict(item)


def require_we_owe_version(row: Mapping[str, Any], expected_version: int) -> None:
    current = int(row[VERSION_ATTRIBUTE])
    if current == expected_version:
        return
    raise AppError(
        ErrorCode.CONFLICT,
        "This obligation changed since you read it. Re-read it and try again.",
        details={
            "subcode": WE_OWE_VERSION_STALE,
            "we_owe_id": str(row[WE_OWE_ID_ATTRIBUTE]),
            "expectedVersion": expected_version,
            "currentVersion": current,
        },
    )


def require_sale_state(event_row: Mapping[str, Any], now_iso: Optional[str] = None) -> str:
    status = show_and_sell_models.derive_event_status(event_row, now_iso)
    if status in {show_and_sell_models.STATUS_ACTIVE, show_and_sell_models.STATUS_ENDED}:
        return SALE_STATE_LIVE
    if status == show_and_sell_models.STATUS_REOPENED:
        return SALE_STATE_DRAFT
    raise AppError(
        ErrorCode.CONFLICT,
        f"Pooled sales are entered while an event is ACTIVE, ENDED, or REOPENED; this event is {status}.",
        details={"subcode": "EVENT_STATE_REFUSES_SALE", STATUS_ATTRIBUTE: status},
    )


def require_we_owe_available(event_row: Mapping[str, Any], line_items: Sequence[Mapping[str, Any]]) -> None:
    if bool(event_row.get(show_and_sell_models.WE_OWE_ENABLED_ATTRIBUTE) or False):
        return
    owed = sorted({str(line[PRODUCT_ID_ATTRIBUTE]) for line in line_items if int(line[WE_OWE_QTY_ATTRIBUTE]) > 0})
    if not owed:
        return
    _refuse(
        WE_OWE_NOT_ENABLED,
        "This event does not offer We Owe; sell the quantity immediately or reopen the event "
        "with We Owe enabled: " + ", ".join(owed),
        product_ids=owed,
        show_and_sell_id=str(event_row[show_and_sell_models.SHOW_AND_SELL_ID_ATTRIBUTE]),
    )


def require_sale_at_in_event(sale_at: str, event_row: Mapping[str, Any]) -> str:
    moment = normalize_sale_at(sale_at)
    start_at = str(event_row[show_and_sell_models.START_AT_ATTRIBUTE])
    end_at = str(event_row[show_and_sell_models.END_AT_ATTRIBUTE])
    if moment < start_at or moment > end_at:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"saleAt must fall inside the event's interval {start_at} to {end_at}; this sale is {moment}.",
            details={"subcode": "SALE_AT_OUTSIDE_EVENT", SALE_AT_ATTRIBUTE: moment},
        )
    return moment


def sale_expected_cash_cents(sale_row: Mapping[str, Any]) -> int:
    return expected_cash_cents(sale_row[PAYMENT_SNAPSHOT_ATTRIBUTE], sale_row[TOTAL_CENTS_ATTRIBUTE])


def require_sale_active(sale_row: Mapping[str, Any]) -> None:
    if str(sale_row.get(STATUS_ATTRIBUTE) or "") != SALE_STATUS_ACTIVE:
        raise AppError(
            ErrorCode.CONFLICT,
            "This sale is already voided; a voided sale is history and is corrected by entering a new one.",
            details={"subcode": SALE_ALREADY_VOIDED, SALE_ID_ATTRIBUTE: str(sale_row.get(SALE_ID_ATTRIBUTE, ""))},
        )


def require_sale_revision(sale_row: Mapping[str, Any], expected_revision: int) -> None:
    stored = int(sale_row[REVISION_ATTRIBUTE])
    if stored != int(expected_revision):
        raise AppError(
            ErrorCode.CONFLICT,
            f"This sale is at revision {stored}; the correction was taken against revision {expected_revision}. "
            "Re-read the sale and correct it again.",
            details={
                "subcode": "STALE_SALE_REVISION",
                REVISION_ATTRIBUTE: stored,
                "expectedRevision": int(expected_revision),
            },
        )


@dataclass(frozen=True)
class SaleStockChange:
    product_id: str
    immediate_delta: int
    new_sold_qty: int
    new_remaining_qty: int
    allocation_version: int
    balance_version: int
    physical_delta: int
    movement_type: str


def _refuse_no_allocation(product_id: str, show_and_sell_id: str, allocation: Optional[Mapping[str, Any]]) -> NoReturn:
    if allocation is not None and str(allocation.get(STATUS_ATTRIBUTE) or "") != ALLOCATION_OPEN:
        _refuse(
            INSUFFICIENT_EVENT_STOCK,
            f"{product_id}: this event's allocation is {allocation.get(STATUS_ATTRIBUTE)} and holds nothing to sell.",
            product_id=product_id,
            show_and_sell_id=show_and_sell_id,
        )
    _refuse(
        NO_EVENT_ALLOCATION,
        f"{product_id}: this event has no stock assigned, so it has nothing to sell. Assign stock first.",
        product_id=product_id,
        show_and_sell_id=show_and_sell_id,
    )


def _refuse_insufficient_stock(product_id: str, immediate_qty: int, available_qty: int) -> NoReturn:
    _refuse(
        INSUFFICIENT_EVENT_STOCK,
        f"{product_id}: {immediate_qty} asked for, but this event holds {available_qty} to sell.",
        product_id=product_id,
        requestedQty=immediate_qty,
        availableQty=available_qty,
    )


def plan_sale_stock(
    *,
    show_and_sell_id: str,
    product_id: str,
    immediate_qty: int,
    allocation: Optional[Mapping[str, Any]],
    balance: Optional[Mapping[str, Any]],
) -> Optional[SaleStockChange]:
    quantity = normalize_quantity(immediate_qty, IMMEDIATE_QTY_ATTRIBUTE)
    if quantity == 0:
        return None
    _require_coverable_stock(product_id, quantity, balance)
    if allocation is None or str(allocation.get(STATUS_ATTRIBUTE) or "") != ALLOCATION_OPEN:
        _refuse_no_allocation(product_id, show_and_sell_id, allocation)
    allocated = int(allocation[ALLOCATED_QTY])
    sold = int(allocation[SOLD_QTY])
    released = int(allocation.get(RELEASED_QTY) or 0)
    if sold + quantity > allocated - released:
        _refuse_insufficient_stock(product_id, quantity, allocated - released - sold)
    return SaleStockChange(
        product_id=inventory_models.normalize_inventory_id(product_id, PRODUCT_ID_ATTRIBUTE),
        immediate_delta=quantity,
        new_sold_qty=sold + quantity,
        new_remaining_qty=allocated - released - sold - quantity,
        allocation_version=int(allocation[VERSION_ATTRIBUTE]),
        balance_version=int(balance[VERSION_ATTRIBUTE]) if balance is not None else 0,
        physical_delta=-quantity,
        movement_type=inventory_models.EVENT_IMMEDIATE_SALE,
    )


def _require_coverable_stock(product_id: str, quantity: int, balance: Optional[Mapping[str, Any]]) -> None:
    if balance is None:
        _refuse_insufficient_stock(product_id, quantity, 0)
    available = int(balance[KERNEL_PHYSICAL_QTY]) - int(balance[SOLD_IN_POSSESSION_QTY])
    if quantity > available:
        _refuse_insufficient_stock(product_id, quantity, available)


def corrected_sale_stock_change(
    *,
    show_and_sell_id: str,
    product_id: str,
    immediate_delta: int,
    allocation: Optional[Mapping[str, Any]],
    balance: Optional[Mapping[str, Any]],
) -> Optional[SaleStockChange]:
    delta = inventory_models.normalize_signed_delta(immediate_delta, "immediateDelta", nonzero=False)
    if delta == 0:
        return None
    if delta < 0:
        sold = _live_sold_qty(allocation)
        _refuse_overcorrected_stock(product_id, -delta, sold)
        allocation_row = cast(Mapping[str, Any], allocation)
        allocated = int(allocation_row[ALLOCATED_QTY])
        released = int(allocation_row.get(RELEASED_QTY) or 0)
        return SaleStockChange(
            product_id=inventory_models.normalize_inventory_id(product_id, PRODUCT_ID_ATTRIBUTE),
            immediate_delta=delta,
            new_sold_qty=sold + delta,
            new_remaining_qty=allocated - released - sold - delta,
            allocation_version=int(allocation_row[VERSION_ATTRIBUTE]),
            balance_version=int(balance[VERSION_ATTRIBUTE]) if balance is not None else 0,
            physical_delta=-delta,
            movement_type=inventory_models.EVENT_IMMEDIATE_SALE,
        )
    return plan_sale_stock(
        show_and_sell_id=show_and_sell_id,
        product_id=product_id,
        immediate_qty=delta,
        allocation=allocation,
        balance=balance,
    )


def _live_sold_qty(allocation: Optional[Mapping[str, Any]]) -> int:
    if allocation is None or str(allocation.get(STATUS_ATTRIBUTE) or "") != ALLOCATION_OPEN:
        return 0
    return int(allocation[SOLD_QTY])


def _refuse_overcorrected_stock(product_id: str, handed_back: int, recorded_sold: int) -> None:
    if handed_back > recorded_sold:
        _refuse_insufficient_stock(product_id, handed_back, recorded_sold)


def sale_immediate_movement_action(
    *,
    event_row: Mapping[str, Any],
    sale_id: str,
    change: SaleStockChange,
    actor_account_id: str,
    occurred_at: str,
    idempotency_key: str,
    inventory_version: Optional[int] = None,
) -> Tuple[str, Dict[str, Any]]:
    item = inventory_models.build_inventory_movement_item(
        movement_id=inventory_models.new_inventory_movement_id(),
        unit_campaign_id=str(event_row[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        product_id=change.product_id,
        movement_type=change.movement_type,
        actor_account_id=actor_account_id,
        occurred_at=occurred_at,
        idempotency_key=idempotency_key,
        kernel_physical_delta=change.physical_delta,
        assigned_delta=-change.immediate_delta,
        show_and_sell_id=str(event_row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        sale_id=sale_id,
        inventory_version=inventory_version,
    )
    return inventory_models.put_inventory_movement_action(item)


def sale_allocation_action(
    change: SaleStockChange, allocation: Mapping[str, Any], updated_at: str
) -> Tuple[str, Dict[str, Any]]:
    return _versioned_update(
        {"pk": str(allocation["pk"]), "sk": str(allocation["sk"])},
        tables.inventory.table_name,
        expected_version=change.allocation_version,
        sets={
            SOLD_QTY: change.new_sold_qty,
            REMAINING_QTY: change.new_remaining_qty,
            VERSION_ATTRIBUTE: change.allocation_version + 1,
            UPDATED_AT_ATTRIBUTE: updated_at,
        },
        version_attribute=VERSION_ATTRIBUTE,
        extra_conditions=((":guardSold", f"#{ALLOCATED_QTY} >= :guardSold", change.new_sold_qty, (ALLOCATED_QTY,)),),
    )


def we_owe_release_movement_action(
    *,
    unit_campaign_id: str,
    product_id: str,
    we_owe_id: str,
    release_qty: int,
    inventory_version: int,
    actor_account_id: str,
    occurred_at: str,
    idempotency_key: str,
) -> Tuple[str, Dict[str, Any]]:
    item = inventory_models.build_inventory_movement_item(
        movement_id=inventory_models.new_inventory_movement_id(),
        unit_campaign_id=unit_campaign_id,
        product_id=product_id,
        movement_type=inventory_models.WE_OWE_RELEASE,
        actor_account_id=actor_account_id,
        occurred_at=occurred_at,
        idempotency_key=idempotency_key,
        sold_possession_delta=-release_qty,
        we_owe_id=we_owe_id,
        inventory_version=inventory_version,
    )
    return inventory_models.put_inventory_movement_action(item)


def we_owe_reserve_movement_action(
    *,
    unit_campaign_id: str,
    product_id: str,
    we_owe_id: str,
    reserve_qty: int,
    inventory_version: int,
    actor_account_id: str,
    occurred_at: str,
    idempotency_key: str,
) -> Tuple[str, Dict[str, Any]]:
    item = inventory_models.build_inventory_movement_item(
        movement_id=inventory_models.new_inventory_movement_id(),
        unit_campaign_id=unit_campaign_id,
        product_id=product_id,
        movement_type=inventory_models.WE_OWE_RESERVE,
        actor_account_id=actor_account_id,
        occurred_at=occurred_at,
        idempotency_key=idempotency_key,
        sold_possession_delta=reserve_qty,
        we_owe_id=we_owe_id,
        inventory_version=inventory_version,
    )
    return inventory_models.put_inventory_movement_action(item)


def we_owe_fulfill_movement_action(
    *,
    unit_campaign_id: str,
    product_id: str,
    we_owe_id: str,
    fulfillment_id: str,
    movement_id: str,
    quantity: int,
    inventory_version: int,
    actor_account_id: str,
    occurred_at: str,
    idempotency_key: str,
) -> Tuple[str, Dict[str, Any]]:
    item = inventory_models.build_inventory_movement_item(
        movement_id=movement_id,
        unit_campaign_id=unit_campaign_id,
        product_id=product_id,
        movement_type=inventory_models.WE_OWE_FULFILL,
        actor_account_id=actor_account_id,
        occurred_at=occurred_at,
        idempotency_key=idempotency_key,
        kernel_physical_delta=-quantity,
        sold_possession_delta=-quantity,
        we_owe_id=we_owe_id,
        fulfillment_id=fulfillment_id,
        inventory_version=inventory_version,
    )
    return inventory_models.put_inventory_movement_action(item)


def we_owe_reservation_targets(
    row: Mapping[str, Any],
    target_reserved_qty: Any,
    *,
    unassigned_qty: int,
) -> WeOweTarget:
    _require_open_obligation(row)
    original = int(row[ORIGINAL_QTY_ATTRIBUTE])
    fulfilled = int(row[FULFILLED_QTY_ATTRIBUTE])
    cancelled = int(row[CANCELLED_QTY_ATTRIBUTE])
    reserved = int(row[RESERVED_QTY_ATTRIBUTE])
    remaining = original - fulfilled - cancelled
    target = normalize_reservation_target(target_reserved_qty)
    if target > remaining:
        _refuse(
            RESERVATION_ABOVE_REMAINING,
            f"Only {remaining} of this obligation is still owed; a reservation cannot hold more than that.",
            we_owe_id=str(row[WE_OWE_ID_ATTRIBUTE]),
            remainingQty=remaining,
            requestedQty=target,
        )
    increase = target - reserved
    if increase > unassigned_qty:
        _refuse(
            RESERVATION_ABOVE_UNASSIGNED,
            f"Only {unassigned_qty} unassigned units are available for this product; "
            f"reserving {increase} more would take stock already assigned to an event or reserved elsewhere.",
            we_owe_id=str(row[WE_OWE_ID_ATTRIBUTE]),
            unassignedQty=unassigned_qty,
            requestedIncrease=increase,
        )
    closed = remaining == 0 and target == 0
    return WeOweTarget(
        we_owe_id=str(row[WE_OWE_ID_ATTRIBUTE]),
        line_item_id=str(row[LINE_ITEM_ID_ATTRIBUTE]),
        fulfilled_qty=fulfilled,
        cancelled_qty=cancelled,
        reserved_qty=target,
        remaining_qty=remaining,
        uncovered_qty=remaining - target,
        status=WE_OWE_STATUS_CLOSED if closed else WE_OWE_STATUS_OPEN,
        close_reason=(WE_OWE_CLOSE_CANCELLED if cancelled else WE_OWE_CLOSE_FULFILLED) if closed else None,
        release_qty=reserved - target if target < reserved else 0,
        changed=target != reserved,
    )


@dataclass(frozen=True)
class WeOweFulfillmentTarget:
    target: WeOweTarget
    fulfillment_id: str
    source: str
    quantity: int
    inventory_movement_id: Optional[str]
    kernel_physical_delta: int
    sold_possession_delta: int


def we_owe_fulfillment_targets(row: Mapping[str, Any], quantity: Any, source: Any) -> WeOweFulfillmentTarget:
    _require_open_obligation(row)
    kind = normalize_we_owe_source(source)
    amount = normalize_fulfillment_qty(quantity)
    original = int(row[ORIGINAL_QTY_ATTRIBUTE])
    fulfilled = int(row[FULFILLED_QTY_ATTRIBUTE])
    cancelled = int(row[CANCELLED_QTY_ATTRIBUTE])
    reserved = int(row[RESERVED_QTY_ATTRIBUTE])
    remaining = original - fulfilled - cancelled
    uncovered = remaining - reserved
    obligation_id = str(row[WE_OWE_ID_ATTRIBUTE])
    if amount > remaining:
        _refuse(
            FULFILLMENT_ABOVE_REMAINING,
            f"This obligation owes {remaining} more; {amount} cannot be fulfilled against it.",
            we_owe_id=obligation_id,
            remainingQty=remaining,
            requestedQty=amount,
        )
    if kind == WE_OWE_SOURCE_KERNEL:
        if amount > reserved:
            _refuse(
                FULFILLMENT_ABOVE_RESERVED,
                f"Only {reserved} units are reserved for this obligation; fulfill Kernel stock up to that "
                "or record the rest as EXTERNAL_COUNCIL.",
                we_owe_id=obligation_id,
                reservedQty=reserved,
                requestedQty=amount,
            )
        physical_delta = -amount
        possession_delta = -amount
        new_reserved = reserved - amount
        movement_id: Optional[str] = inventory_models.new_inventory_movement_id()
    else:
        if amount > uncovered:
            _refuse(
                FULFILLMENT_ABOVE_UNCOVERED,
                f"Only {uncovered} of this obligation is uncovered; release the reservation on the covered "
                "portion before a Council supplies it.",
                we_owe_id=obligation_id,
                uncoveredQty=uncovered,
                requestedQty=amount,
            )
        physical_delta = 0
        possession_delta = 0
        new_reserved = reserved
        movement_id = None
    new_fulfilled = fulfilled + amount
    target_remaining = original - new_fulfilled - cancelled
    closed = target_remaining == 0 and new_reserved == 0
    target = WeOweTarget(
        we_owe_id=obligation_id,
        line_item_id=str(row[LINE_ITEM_ID_ATTRIBUTE]),
        fulfilled_qty=new_fulfilled,
        cancelled_qty=cancelled,
        reserved_qty=new_reserved,
        remaining_qty=target_remaining,
        uncovered_qty=target_remaining - new_reserved,
        status=WE_OWE_STATUS_CLOSED if closed else WE_OWE_STATUS_OPEN,
        close_reason=WE_OWE_CLOSE_FULFILLED if closed else None,
        release_qty=0,
        changed=True,
    )
    return WeOweFulfillmentTarget(
        target=target,
        fulfillment_id=new_fulfillment_id(),
        source=kind,
        quantity=amount,
        inventory_movement_id=movement_id,
        kernel_physical_delta=physical_delta,
        sold_possession_delta=possession_delta,
    )


def _require_open_obligation(row: Mapping[str, Any]) -> None:
    if str(row.get(STATUS_ATTRIBUTE) or "") != WE_OWE_STATUS_CLOSED:
        return
    _refuse(
        WE_OWE_OBLIGATION_CLOSED,
        "This obligation is closed: it owes nothing and has no stock held against it.",
        we_owe_id=str(row[WE_OWE_ID_ATTRIBUTE]),
        closeReason=str(row.get(CLOSE_REASON_ATTRIBUTE) or ""),
    )


@dataclass(frozen=True)
class WeOweTarget:
    we_owe_id: str
    line_item_id: str
    fulfilled_qty: int
    cancelled_qty: int
    reserved_qty: int
    remaining_qty: int
    uncovered_qty: int
    status: str
    close_reason: Optional[str]
    release_qty: int
    changed: bool


def we_owe_correction_targets(row: Mapping[str, Any], corrected_line_qty: int) -> WeOweTarget:
    original = int(row[ORIGINAL_QTY_ATTRIBUTE])
    fulfilled = int(row[FULFILLED_QTY_ATTRIBUTE])
    reserved = int(row[RESERVED_QTY_ATTRIBUTE])
    owed = normalize_quantity(corrected_line_qty, "correctedLineQty")
    if owed < fulfilled:
        raise _refuse(
            FULFILLED_WE_OWE_PROTECTED,
            f"This line already has {fulfilled} fulfilled; a correction or void cannot take back stock the buyer has (SALE-M-03-02).",
            we_owe_id=str(row[WE_OWE_ID_ATTRIBUTE]),
            fulfilledQty=fulfilled,
            requestedQty=owed,
        )
    if owed > original:
        raise _invalid(
            WE_OWE_QTY_ATTRIBUTE,
            f"an existing line's We Owe quantity cannot exceed the {original} it was entered with; add a new line for more",
        )
    target_remaining = owed - fulfilled
    target_cancelled = original - fulfilled - target_remaining
    target_reserved = min(reserved, target_remaining)
    release = reserved - target_reserved
    closed = target_remaining == 0 and target_reserved == 0
    return WeOweTarget(
        we_owe_id=str(row[WE_OWE_ID_ATTRIBUTE]),
        line_item_id=str(row[LINE_ITEM_ID_ATTRIBUTE]),
        fulfilled_qty=fulfilled,
        cancelled_qty=target_cancelled,
        reserved_qty=target_reserved,
        remaining_qty=target_remaining,
        uncovered_qty=target_remaining - target_reserved,
        status=WE_OWE_STATUS_CLOSED if closed else WE_OWE_STATUS_OPEN,
        close_reason=(WE_OWE_CLOSE_CANCELLED if target_cancelled else WE_OWE_CLOSE_FULFILLED) if closed else None,
        release_qty=release,
        changed=(
            target_cancelled != int(row[CANCELLED_QTY_ATTRIBUTE])
            or target_reserved != reserved
            or target_remaining != int(row[REMAINING_QTY_ATTRIBUTE])
        ),
    )


def we_owe_update_action(
    *,
    row: Mapping[str, Any],
    target: WeOweTarget,
    updated_at: str,
    fulfilled_qty: Optional[int] = None,
) -> Tuple[str, Dict[str, Any]]:
    expected_version = int(row[VERSION_ATTRIBUTE])
    sets: Dict[str, Any] = {
        CANCELLED_QTY_ATTRIBUTE: target.cancelled_qty,
        RESERVED_QTY_ATTRIBUTE: target.reserved_qty,
        REMAINING_QTY_ATTRIBUTE: target.remaining_qty,
        UNCOVERED_QTY_ATTRIBUTE: target.uncovered_qty,
        STATUS_ATTRIBUTE: target.status,
        VERSION_ATTRIBUTE: expected_version + 1,
        UPDATED_AT_ATTRIBUTE: updated_at,
    }
    if fulfilled_qty is not None:
        sets[FULFILLED_QTY_ATTRIBUTE] = normalize_quantity(fulfilled_qty, FULFILLED_QTY_ATTRIBUTE)
    removes: List[str] = []
    if target.close_reason is None:
        removes.extend([CLOSE_REASON_ATTRIBUTE, CLOSED_AT_ATTRIBUTE])
    else:
        sets[CLOSE_REASON_ATTRIBUTE] = normalize_we_owe_close_reason(target.close_reason)
        sets[CLOSED_AT_ATTRIBUTE] = updated_at
    return _versioned_update(
        we_owe_key(str(row[SHOW_AND_SELL_ID_ATTRIBUTE]), target.we_owe_id),
        tables.show_and_sells.table_name,
        expected_version=expected_version,
        sets=sets,
        removes=removes,
        version_attribute=VERSION_ATTRIBUTE,
    )


def _sets_expression(
    sets: Mapping[str, Any],
    removes: Sequence[str],
    names: Dict[str, str],
    values: Dict[str, Any],
) -> str:
    set_parts: List[str] = []
    removed: List[str] = list(removes)
    for attribute, value in sets.items():
        if value is None:
            removed.append(attribute)
            continue
        names[f"#{attribute}"] = attribute
        values[f":{attribute}"] = value
        set_parts.append(f"#{attribute} = :{attribute}")
    parts: List[str] = []
    if set_parts:
        parts.append("SET " + ", ".join(set_parts))
    if removed:
        for attribute in removed:
            names[f"#{attribute}"] = attribute
        parts.append("REMOVE " + ", ".join(f"#{attribute}" for attribute in removed))
    return " ".join(parts)


def _extra_condition_parts(
    extra_conditions: Sequence[Tuple[str, str, Any, Sequence[str]]],
    names: Dict[str, str],
    values: Dict[str, Any],
) -> List[str]:
    condition_parts = ["#version = :expectedVersion"]
    for placeholder, fragment, value, attribute_names in extra_conditions:
        values[placeholder] = value
        for attribute in attribute_names:
            names[f"#{attribute}"] = attribute
        condition_parts.append(fragment)
    return condition_parts


def _versioned_update(
    key: Mapping[str, str],
    table_name: str,
    *,
    expected_version: int,
    sets: Mapping[str, Any],
    version_attribute: str,
    removes: Sequence[str] = (),
    extra_conditions: Sequence[Tuple[str, str, Any, Sequence[str]]] = (),
) -> Tuple[str, Dict[str, Any]]:
    names: Dict[str, str] = {"#version": version_attribute}
    values: Dict[str, Any] = {":expectedVersion": expected_version}
    update_expression = _sets_expression(sets, list(removes), names, values)
    condition_parts = _extra_condition_parts(extra_conditions, names, values)
    return (
        "Update",
        {
            "TableName": table_name,
            "Key": wire_key(key),
            "UpdateExpression": update_expression,
            "ConditionExpression": " AND ".join(condition_parts),
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": {name: wire_item_value(value) for name, value in values.items()},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def sale_event_action(
    *,
    show_and_sell_id: str,
    expected_version: int,
    product_ids: Sequence[str],
    updated_by_account_id: str,
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    return _versioned_update(
        event_metadata_key(show_and_sell_id),
        tables.show_and_sells.table_name,
        expected_version=expected_version,
        sets={
            PRODUCT_IDS_ATTRIBUTE: list(product_ids),
            UPDATED_BY_ATTRIBUTE: normalize_sale_key_id(updated_by_account_id, UPDATED_BY_ATTRIBUTE),
            VERSION_ATTRIBUTE: expected_version + 1,
            UPDATED_AT_ATTRIBUTE: show_and_sell_models.normalize_moment(updated_at, UPDATED_AT_ATTRIBUTE),
        },
        removes=[],
        version_attribute=VERSION_ATTRIBUTE,
        extra_conditions=(
            (
                ":saleStateScheduled",
                "#status = :saleStateScheduled",
                show_and_sell_models.STATUS_SCHEDULED,
                (STATUS_ATTRIBUTE,),
            ),
        ),
    )


def put_sale_action(item: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return (
        "Put",
        {
            "TableName": tables.show_and_sells.table_name,
            "Item": wire_item(item),
            "ConditionExpression": "attribute_not_exists(#pk) AND attribute_not_exists(#sk)",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def put_sale_revision_action(item: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return (
        "Put",
        {
            "TableName": tables.show_and_sells.table_name,
            "Item": wire_item(item),
            "ConditionExpression": "attribute_not_exists(#pk) AND attribute_not_exists(#sk)",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def put_we_owe_action(item: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    return (
        "Put",
        {
            "TableName": tables.show_and_sells.table_name,
            "Item": wire_item(item),
            "ConditionExpression": "attribute_not_exists(#pk) AND attribute_not_exists(#sk)",
            "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
            "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
        },
    )


def sale_revision_update_action(
    *,
    show_and_sell_id: str,
    sale_id: str,
    expected_revision: int,
    sets: Mapping[str, Any],
    updated_at: str,
) -> Tuple[str, Dict[str, Any]]:
    values: Dict[str, Any] = dict(sets)
    values[UPDATED_AT_ATTRIBUTE] = updated_at
    return _versioned_update(
        sale_key(show_and_sell_id, sale_id),
        tables.show_and_sells.table_name,
        expected_version=expected_revision,
        sets=values,
        removes=[],
        version_attribute=REVISION_ATTRIBUTE,
    )


def sale_line_payload(line: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        LINE_ITEM_ID_ATTRIBUTE: str(line[LINE_ITEM_ID_ATTRIBUTE]),
        PRODUCT_ID_ATTRIBUTE: str(line[PRODUCT_ID_ATTRIBUTE]),
        PRODUCT_NAME_SNAPSHOT_ATTRIBUTE: str(line[PRODUCT_NAME_SNAPSHOT_ATTRIBUTE]),
        UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE: _whole(line[UNIT_PRICE_CENTS_SNAPSHOT_ATTRIBUTE]),
        IMMEDIATE_QTY_ATTRIBUTE: _whole(line[IMMEDIATE_QTY_ATTRIBUTE]),
        WE_OWE_QTY_ATTRIBUTE: _whole(line[WE_OWE_QTY_ATTRIBUTE]),
        SUBTOTAL_CENTS_ATTRIBUTE: _whole(line[SUBTOTAL_CENTS_ATTRIBUTE]),
    }


def sale_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        SALE_ID_ATTRIBUTE: str(row[SALE_ID_ATTRIBUTE]),
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        UNIT_ID_ATTRIBUTE: str(row[UNIT_ID_ATTRIBUTE]),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: str(row[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        SALE_AT_ATTRIBUTE: str(row[SALE_AT_ATTRIBUTE]),
        ENTERED_BY_ATTRIBUTE: str(row[ENTERED_BY_ATTRIBUTE]),
        BUYER_NAME_ATTRIBUTE: row.get(BUYER_NAME_ATTRIBUTE),
        BUYER_PHONE_ATTRIBUTE: row.get(BUYER_PHONE_ATTRIBUTE),
        BUYER_EMAIL_ATTRIBUTE: row.get(BUYER_EMAIL_ATTRIBUTE),
        LINE_ITEMS_ATTRIBUTE: [sale_line_payload(line) for line in row[LINE_ITEMS_ATTRIBUTE]],
        TOTAL_CENTS_ATTRIBUTE: int(row[TOTAL_CENTS_ATTRIBUTE]),
        PAYMENT_SNAPSHOT_ATTRIBUTE: dict(row[PAYMENT_SNAPSHOT_ATTRIBUTE]),
        REVISION_ATTRIBUTE: int(row[REVISION_ATTRIBUTE]),
        STATUS_ATTRIBUTE: str(row[STATUS_ATTRIBUTE]),
        VOIDED_BY_ATTRIBUTE: row.get(VOIDED_BY_ATTRIBUTE),
        VOIDED_AT_ATTRIBUTE: row.get(VOIDED_AT_ATTRIBUTE),
        CREATED_AT_ATTRIBUTE: _optional_text(row.get(CREATED_AT_ATTRIBUTE)),
        UPDATED_AT_ATTRIBUTE: _optional_text(row.get(UPDATED_AT_ATTRIBUTE)),
        "expectedCashCents": sale_expected_cash_cents(row),
    }


def sale_revision_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        SALE_ID_ATTRIBUTE: str(row[SALE_ID_ATTRIBUTE]),
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        REVISION_ATTRIBUTE: int(row[REVISION_ATTRIBUTE]),
        SALE_AT_ATTRIBUTE: str(row[SALE_AT_ATTRIBUTE]),
        ENTERED_BY_ATTRIBUTE: str(row[ENTERED_BY_ATTRIBUTE]),
        BUYER_NAME_ATTRIBUTE: row.get(BUYER_NAME_ATTRIBUTE),
        BUYER_PHONE_ATTRIBUTE: row.get(BUYER_PHONE_ATTRIBUTE),
        BUYER_EMAIL_ATTRIBUTE: row.get(BUYER_EMAIL_ATTRIBUTE),
        LINE_ITEMS_ATTRIBUTE: [sale_line_payload(line) for line in row[LINE_ITEMS_ATTRIBUTE]],
        TOTAL_CENTS_ATTRIBUTE: int(row[TOTAL_CENTS_ATTRIBUTE]),
        PAYMENT_SNAPSHOT_ATTRIBUTE: dict(row[PAYMENT_SNAPSHOT_ATTRIBUTE]),
        STATUS_ATTRIBUTE: str(row[STATUS_ATTRIBUTE]),
        CORRECTED_BY_ATTRIBUTE: str(row[CORRECTED_BY_ATTRIBUTE]),
        CORRECTED_AT_ATTRIBUTE: str(row[CORRECTED_AT_ATTRIBUTE]),
        REASON_ATTRIBUTE: str(row[REASON_ATTRIBUTE]),
    }


def we_owe_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        WE_OWE_ID_ATTRIBUTE: str(row[WE_OWE_ID_ATTRIBUTE]),
        UNIT_CAMPAIGN_ID_ATTRIBUTE: str(row[UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        SHOW_AND_SELL_ID_ATTRIBUTE: str(row[SHOW_AND_SELL_ID_ATTRIBUTE]),
        SALE_ID_ATTRIBUTE: str(row[SALE_ID_ATTRIBUTE]),
        LINE_ITEM_ID_ATTRIBUTE: str(row[LINE_ITEM_ID_ATTRIBUTE]),
        BUYER_NAME_ATTRIBUTE: str(row[BUYER_NAME_ATTRIBUTE]),
        PRODUCT_ID_ATTRIBUTE: str(row[PRODUCT_ID_ATTRIBUTE]),
        PRODUCT_NAME_SNAPSHOT_ATTRIBUTE: str(row[PRODUCT_NAME_SNAPSHOT_ATTRIBUTE]),
        ORIGINAL_QTY_ATTRIBUTE: int(row[ORIGINAL_QTY_ATTRIBUTE]),
        FULFILLED_QTY_ATTRIBUTE: int(row[FULFILLED_QTY_ATTRIBUTE]),
        CANCELLED_QTY_ATTRIBUTE: int(row[CANCELLED_QTY_ATTRIBUTE]),
        RESERVED_QTY_ATTRIBUTE: int(row[RESERVED_QTY_ATTRIBUTE]),
        REMAINING_QTY_ATTRIBUTE: int(row[REMAINING_QTY_ATTRIBUTE]),
        UNCOVERED_QTY_ATTRIBUTE: int(row[UNCOVERED_QTY_ATTRIBUTE]),
        VALUE_CENTS_SNAPSHOT_ATTRIBUTE: int(row[VALUE_CENTS_SNAPSHOT_ATTRIBUTE]),
        STATUS_ATTRIBUTE: str(row[STATUS_ATTRIBUTE]),
        CLOSE_REASON_ATTRIBUTE: row.get(CLOSE_REASON_ATTRIBUTE),
        VERSION_ATTRIBUTE: int(row[VERSION_ATTRIBUTE]),
        CREATED_AT_ATTRIBUTE: _optional_text(row.get(CREATED_AT_ATTRIBUTE)),
        CLOSED_AT_ATTRIBUTE: _optional_text(row.get(CLOSED_AT_ATTRIBUTE)),
    }


def _whole(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise _invalid("quantity", "must be a whole number")
    return int(value)


def _optional_text(value: Any) -> Optional[str]:
    return None if value is None else str(value)
