"""Pure validation and derivation rules for the inventory domain.

This module is deliberately dependency-free: no boto3, no botocore, and no
AWS service clients -- only the Python standard library plus the shared
error vocabulary (``utils.errors``), reached through the repo's dual-import
fallback so the module resolves under both the Lambda zip layout (top-level
``utils`` package) and the unit-test layout (``src`` package).

Every function here is a pure rule: validate inputs, derive the position
quantities the GraphQL ``InventoryPosition`` answers with, or wrap/unwrap
pagination cursors. The inventory handlers compose these rules around the
unit-campaign ledger transactions; nothing in this module touches the
network or a database.
"""

import base64
import json
from datetime import datetime, timezone
from typing import Any

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from utils.errors import AppError, ErrorCode
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.errors import AppError, ErrorCode

# Guard rails shared by every inventory write.
MAX_RECEIPT_QTY = 100_000
MAX_REASON_LENGTH = 300
# 3 * 29 + 1 = 88 leaves headroom under DynamoDB's 100-item transaction cap.
MAX_RETURN_PRODUCTS = 29
# 2 * 45 + 1 = 91 leaves headroom under DynamoDB's 100-item transaction cap
# (a receipt batch writes one balance update plus one movement row per product).
MAX_RECEIPT_PRODUCTS = 45
# 3 * 29 + 1 = 88 leaves headroom under DynamoDB's 100-item transaction cap
# (a batch issue writes custody + balance updates plus one movement row per product).
MAX_ISSUE_PRODUCTS = 29
DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 100
MAX_MOVEMENT_RANGE_DAYS = 366

# The fulfillment sources a manual line fulfillment may draw from.
# SCOUT_CUSTODY is deliberately absent: custody consumption is minted by the
# order-fulfillment enrichment (orders.enrich_new_line_items), never by this
# resolver-facing rule.
VALID_FULFILLMENT_SOURCES = frozenset({"KERNEL_STOCK", "COUNCIL_DIRECT"})

# The full InventoryMovementType vocabulary (matches the schema enum).
VALID_MOVEMENT_TYPES = frozenset(
    {
        "RECEIPT",
        "ADJUSTMENT",
        "COUNCIL_ON_ORDER_ADJUSTMENT",
        "SCOUT_ISSUE",
        "SCOUT_RETURN",
        "ORDER_CUSTODY_FULFILLMENT",
        "ORDER_KERNEL_FULFILLMENT",
        "ORDER_COUNCIL_FULFILLMENT",
        "ORDER_FULFILLMENT_REVERSAL",
        "EVENT_ASSIGN",
        "EVENT_RELEASE",
        "EVENT_AUTO_REDUCE",
        "EVENT_SALE",
        "EVENT_SALE_CORRECTION",
        "EVENT_SALE_VOID",
        "EVENT_RETURN_VARIANCE",
        "WE_OWE_RESERVE",
        "WE_OWE_RELEASE",
        "WE_OWE_FULFILL",
    }
)

# The ledger partition-key prefix every unit-campaign row hangs under.
_LEDGER_PREFIX = "UC#"

# Movement date ranges span at most this many days (366 = a leap year).
_MAX_RANGE_SECONDS = MAX_MOVEMENT_RANGE_DAYS * 86400

# The UTC timestamp spelling every stored instant uses.
_UTC_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def ledger_pk(unit_campaign_id: str) -> str:
    """The ledger partition key for one unit campaign: always ``UC#``-prefixed.

    Whitespace is stripped first, so ' UC#abc ' and 'UC#abc' land on the same
    partition; a blank id is refused rather than minting a bare ``UC#`` key.
    """
    cleaned = unit_campaign_id.strip()
    if not cleaned:
        raise AppError(ErrorCode.INVALID_INPUT, "Unit campaign id must not be blank")
    if cleaned.startswith(_LEDGER_PREFIX):
        return cleaned
    return f"{_LEDGER_PREFIX}{cleaned}"


def _parse_iso_timestamp(value: str) -> datetime:
    """Parse an ISO-8601 string (trailing 'Z' included); blank/garbage is refused."""
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError as error:
        raise AppError(ErrorCode.INVALID_INPUT, f"Invalid ISO-8601 timestamp: {value}") from error


def canonical_utc_iso(value: str | datetime) -> str:
    """The canonical UTC instant string: ``%Y-%m-%dT%H:%M:%S.%fZ``.

    A naive datetime is treated as UTC; an aware one is converted. An
    ISO-8601 string (trailing 'Z' supported) is parsed the same way. Anything
    else -- or an unparseable string -- is INVALID_INPUT.
    """
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        moment = _parse_iso_timestamp(value)
    else:
        raise AppError(ErrorCode.INVALID_INPUT, "Timestamp must be an ISO-8601 string or a datetime")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime(_UTC_TIMESTAMP_FORMAT)


def compute_inventory_position(
    *,
    product_id: str,
    product_name: str,
    kernel_physical_qty: int,
    sold_in_possession_qty: int,
    council_on_order_qty: int,
    assigned_open_qty: int,
    with_scout_qty: int,
    unfulfilled_individual_qty: int,
    uncovered_we_owe_qty: int,
    version: int = 0,
    updated_at: str | None = None,
) -> dict[str, Any]:
    """Derive one product's full ``InventoryPosition`` from stored quantities.

    The stored balances answer for what IS; the derived fields answer for what
    the Council still NEEDS. ``sellableKernelQty`` is physical stock minus the
    We Owe-reserved portion; unassigned/overage clamp at zero so a reservation
    that exceeds the sellable balance reports the gap instead of going
    negative.
    """
    sellable = kernel_physical_qty - sold_in_possession_qty
    unassigned = max(0, sellable - assigned_open_qty)
    overage = max(0, assigned_open_qty - sellable)
    demand = unfulfilled_individual_qty + uncovered_we_owe_qty
    return {
        "productId": product_id,
        "productName": product_name,
        "kernelPhysicalQty": kernel_physical_qty,
        "soldInPossessionQty": sold_in_possession_qty,
        "sellableKernelQty": sellable,
        "assignedOpenQty": assigned_open_qty,
        "unassignedKernelQty": unassigned,
        "assignmentOverageQty": overage,
        "withScoutQty": with_scout_qty,
        "totalUnitOwnedUndeliveredQty": kernel_physical_qty + with_scout_qty,
        "councilOnOrderQty": council_on_order_qty,
        "unfulfilledIndividualQty": unfulfilled_individual_qty,
        "uncoveredWeOweQty": uncovered_we_owe_qty,
        "actualCouncilDemandQty": demand,
        "physicalStockCouncilNeed": max(0, demand - sellable),
        "afterAssignmentsCouncilNeed": max(0, demand - unassigned),
        "version": version,
        "updatedAt": updated_at,
    }


def _require_int(value: Any, field: str) -> int:
    """Require a true int -- bool is NOT an int here -- and return it."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be an integer")
    return value


def _require_int_in_range(value: Any, low: int, high: int, field: str) -> int:
    """Require a true int inside [low, high]; return it."""
    number = _require_int(value, field)
    if not low <= number <= high:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be between {low} and {high}")
    return number


def _require_int_at_least(value: Any, floor: int, field: str) -> int:
    """Require a true int greater than or equal to ``floor``; return it."""
    number = _require_int(value, field)
    if number < floor:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be at least {floor}")
    return number


def _require_nonzero_int(value: Any, field: str) -> int:
    """Require a true int that is not zero; return it."""
    number = _require_int(value, field)
    if number == 0:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be non-zero")
    return number


def _clean_reason_text(reason: Any, field: str) -> str | None:
    """Trim one reason field: None/blank resolve to None, over-length is refused."""
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a string")
    cleaned = reason.strip()
    if len(cleaned) > MAX_REASON_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be at most {MAX_REASON_LENGTH} characters")
    return cleaned or None


def validate_receipt_qty(qty: Any) -> int:
    """One receipt must carry a true int quantity in 1..MAX_RECEIPT_QTY."""
    return _require_int_in_range(qty, 1, MAX_RECEIPT_QTY, "Receipt quantity")


def validate_optional_reason(reason: Any) -> str | None:
    """An optional reason: None/blank become None, else trimmed bounded text."""
    return _clean_reason_text(reason, "Reason")


def validate_required_reason(reason: Any, label: str = "Reason") -> str:
    """A required reason: trimmed, non-empty, and at most MAX_REASON_LENGTH."""
    cleaned = _clean_reason_text(reason, label)
    if cleaned is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must not be blank")
    return cleaned


def validate_stock_adjustment(
    *,
    current_physical: int,
    sold_in_possession: int,
    quantity_delta: Any,
    reason: Any,
) -> tuple[int, str]:
    """Validate one signed central-stock adjustment.

    The delta must be a non-zero true int and the reason is required (a manual
    stock change is always explained). The resulting balance must not drop
    below zero, nor below the We Owe-reserved sold-in-possession stock --
    either refusal is a CONFLICT, not INVALID_INPUT: the request is well
    formed, the stock just cannot absorb it.
    """
    delta = _require_nonzero_int(quantity_delta, "Quantity delta")
    clean_reason = validate_required_reason(reason)
    new_physical = current_physical + delta
    if new_physical < sold_in_possession:
        raise AppError(ErrorCode.CONFLICT, "Stock adjustment cannot drop below the sold-in-possession balance")
    if new_physical < 0:
        raise AppError(ErrorCode.CONFLICT, "Stock adjustment cannot drive physical stock negative")
    return new_physical, clean_reason


def validate_council_on_order_adjustment(
    *,
    current_on_order: int,
    quantity_delta: Any,
    reason: Any,
) -> tuple[int, str | None]:
    """Validate one signed Council-on-order adjustment; the reason is optional.

    The on-order balance is a separate ledger from physical stock and may
    never go negative.
    """
    delta = _require_nonzero_int(quantity_delta, "Quantity delta")
    clean_reason = validate_optional_reason(reason)
    new_on_order = current_on_order + delta
    if new_on_order < 0:
        raise AppError(ErrorCode.CONFLICT, "Council on-order balance cannot go negative")
    return new_on_order, clean_reason


def validate_issue_to_scout(*, quantity: Any, unassigned_kernel_qty: int) -> int:
    """Validate one stock issue into a Scout's custody.

    The quantity must be at least 1, and the unassigned kernel balance must
    cover it -- issuing reserved or already-assigned stock is a CONFLICT.
    """
    qty = _require_int_at_least(quantity, 1, "Quantity")
    if qty > unassigned_kernel_qty:
        raise AppError(ErrorCode.CONFLICT, "Cannot issue more stock than the unassigned kernel balance holds")
    return qty


def _require_product_id(value: Any, field: str) -> str:
    """Require a non-empty string id and return it trimmed."""
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a non-empty string")
    return value.strip()


def _clean_optional_version(value: Any, field: str) -> int | None:
    """An optimistic-lock version: None stays None, else a non-negative true int."""
    if value is None:
        return None
    return _require_int_at_least(value, 0, field)


def _validate_return_item(item: Any, custody_by_product: dict[str, int]) -> tuple[str, int, int | None]:
    """Validate one return-batch entry against the Scout's custody balance."""
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each return item must be an object")
    product_id = _require_product_id(item.get("productId"), "Return item productId")
    quantity = _require_int_at_least(item.get("quantity"), 1, "Return item quantity")
    available = custody_by_product.get(product_id, 0)
    if quantity > available:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Return quantity for product {product_id} exceeds the available custody balance",
        )
    return product_id, quantity, _clean_optional_version(item.get("expectedCustodyVersion"), "expectedCustodyVersion")


def _reject_duplicate_products(entries: list[tuple[Any, ...]], label: str) -> None:
    """Refuse a batch that lists the same product twice; ids are unique per batch."""
    seen: set[str] = set()
    for product_id, *_ in entries:
        if product_id in seen:
            raise AppError(ErrorCode.INVALID_INPUT, f"{label} batch contains duplicate product: {product_id}")
        seen.add(product_id)


def _require_return_batch_shape(items: Any) -> None:
    """The batch must be a non-empty list no larger than MAX_RETURN_PRODUCTS."""
    if not isinstance(items, list) or not items:
        raise AppError(ErrorCode.INVALID_INPUT, "Return items must be a non-empty list")
    if len(items) > MAX_RETURN_PRODUCTS:
        raise AppError(ErrorCode.INVALID_INPUT, f"A return batch is limited to {MAX_RETURN_PRODUCTS} products")


def validate_return_batch(items: Any, custody_by_product: dict[str, int]) -> list[tuple[str, int, int | None]]:
    """Validate one atomic Scout-return batch.

    Every entry must name a unique product, carry a quantity of at least 1,
    and stay within the custody balance that product holds -- one entry over
    the balance rejects the ENTIRE batch (the return is all-or-nothing). An
    optional ``expectedCustodyVersion`` rides along for optimistic locking.
    """
    _require_return_batch_shape(items)
    validated = [_validate_return_item(item, custody_by_product) for item in items]
    _reject_duplicate_products(validated, "Return")
    return validated


def _validate_receipt_item(item: Any) -> tuple[str, int]:
    """Validate one receipt-batch entry: a product id and a bounded quantity."""
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each receipt item must be an object")
    product_id = _require_product_id(item.get("productId"), "Receipt item productId")
    return product_id, validate_receipt_qty(item.get("quantity"))


def _require_receipt_batch_shape(items: Any) -> None:
    """The batch must be a non-empty list no larger than MAX_RECEIPT_PRODUCTS."""
    if not isinstance(items, list) or not items:
        raise AppError(ErrorCode.INVALID_INPUT, "Receipt items must be a non-empty list")
    if len(items) > MAX_RECEIPT_PRODUCTS:
        raise AppError(ErrorCode.INVALID_INPUT, f"A receipt batch is limited to {MAX_RECEIPT_PRODUCTS} products")


def validate_receipt_batch(items: Any) -> list[tuple[str, int]]:
    """Validate one atomic multi-product receipt batch.

    Every entry must name a unique product and carry a quantity in
    1..MAX_RECEIPT_QTY; one bad line rejects the ENTIRE batch (the receipt is
    all-or-nothing). Returns the (product_id, quantity) pairs in input order.
    """
    _require_receipt_batch_shape(items)
    validated = [_validate_receipt_item(item) for item in items]
    _reject_duplicate_products(validated, "Receipt")
    return validated


def _validate_issue_item(item: Any) -> tuple[str, int]:
    """Validate one issue-batch entry's shape: a product id and a quantity of at least 1."""
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each issue item must be an object")
    product_id = _require_product_id(item.get("productId"), "Issue item productId")
    return product_id, _require_int_at_least(item.get("quantity"), 1, "Issue item quantity")


def _require_issue_balance(product_id: str, quantity: int, unassigned_by_product: dict[str, int]) -> None:
    """One line over its product's unassigned kernel balance rejects the ENTIRE batch."""
    if quantity > unassigned_by_product.get(product_id, 0):
        raise AppError(
            ErrorCode.CONFLICT,
            f"Issue quantity for product {product_id} exceeds the unassigned kernel balance",
        )


def _require_issue_batch_shape(items: Any) -> None:
    """The batch must be a non-empty list no larger than MAX_ISSUE_PRODUCTS."""
    if not isinstance(items, list) or not items:
        raise AppError(ErrorCode.INVALID_INPUT, "Issue items must be a non-empty list")
    if len(items) > MAX_ISSUE_PRODUCTS:
        raise AppError(ErrorCode.INVALID_INPUT, f"A batch issue is limited to {MAX_ISSUE_PRODUCTS} products")


def validate_issue_batch(items: Any, unassigned_by_product: dict[str, int]) -> list[tuple[str, int]]:
    """Validate one atomic multi-product issue into a Scout's custody.

    Every entry must name a unique product, carry a quantity of at least 1,
    and stay within that product's unassigned kernel balance -- one line over
    the balance rejects the ENTIRE batch (the issue is all-or-nothing). The
    OCC guard is the per-product balance version the handler reads with the
    batch, not a caller-supplied expected version. Returns the
    (product_id, quantity) pairs in input order.
    """
    _require_issue_batch_shape(items)
    validated = [_validate_issue_item(item) for item in items]
    _reject_duplicate_products(validated, "Issue")
    for product_id, quantity in validated:
        _require_issue_balance(product_id, quantity, unassigned_by_product)
    return validated


def _require_fulfillment_source(source: Any) -> str:
    """The source must be KERNEL_STOCK or COUNCIL_DIRECT -- never SCOUT_CUSTODY."""
    if not isinstance(source, str) or source not in VALID_FULFILLMENT_SOURCES:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Fulfillment source must be one of: {', '.join(sorted(VALID_FULFILLMENT_SOURCES))}",
        )
    return source


def _require_kernel_balance(qty: int, source: str, unassigned_kernel_qty: int) -> None:
    """A KERNEL_STOCK fulfillment may only draw from the unassigned balance."""
    if source == "KERNEL_STOCK" and qty > unassigned_kernel_qty:
        raise AppError(ErrorCode.CONFLICT, "Kernel-stock fulfillment exceeds the unassigned kernel balance")


def validate_fulfillment(
    *,
    quantity: Any,
    remaining_qty: int,
    source: Any,
    unassigned_kernel_qty: int,
) -> tuple[int, str]:
    """Validate one individual-order line fulfillment.

    The quantity must cover 1..remaining (over the unfulfilled remainder is a
    CONFLICT; below 1 is INVALID_INPUT), the source must be one of the two
    manual fulfillment sources, and a KERNEL_STOCK draw may not exceed the
    unassigned kernel balance.
    """
    clean_source = _require_fulfillment_source(source)
    qty = _require_int_at_least(quantity, 1, "Quantity")
    if qty > remaining_qty:
        raise AppError(ErrorCode.CONFLICT, "Fulfillment quantity exceeds the unfulfilled line quantity")
    _require_kernel_balance(qty, clean_source, unassigned_kernel_qty)
    return qty, clean_source


def _find_fulfillment(fulfillments: list[dict[str, Any]], fulfillment_id: str) -> dict[str, Any]:
    """Locate the fulfillment record to reverse; an absent id is NOT_FOUND."""
    for record in fulfillments:
        if record.get("fulfillmentId") == fulfillment_id:
            return record
    raise AppError(ErrorCode.NOT_FOUND, "Fulfillment not found")


def _is_already_reversed(fulfillments: list[dict[str, Any]], fulfillment_id: str) -> bool:
    """True when some embedded record already reverses this fulfillment."""
    return any(record.get("reversalOfFulfillmentId") == fulfillment_id for record in fulfillments)


def validate_fulfillment_reversal(
    *,
    fulfillments: list[dict[str, Any]],
    fulfillment_id: str,
    reason: Any,
) -> tuple[dict[str, Any], str]:
    """Validate one fulfillment reversal.

    The target must exist (NOT_FOUND), be a FULFILLMENT record rather than an
    earlier reversal (CONFLICT), and not already be reversed by another entry
    (CONFLICT -- at most one reversal per fulfillment). The reason is
    required: a reversal is always explained.
    """
    target = _find_fulfillment(fulfillments, fulfillment_id)
    if target.get("recordType") != "FULFILLMENT":
        raise AppError(ErrorCode.CONFLICT, "Only a fulfillment record can be reversed")
    if _is_already_reversed(fulfillments, fulfillment_id):
        raise AppError(ErrorCode.CONFLICT, "This fulfillment has already been reversed")
    return target, validate_required_reason(reason)


def _optional_canonical(value: Any) -> str | None:
    """Canonicalize one optional timestamp; None stays None."""
    if value is None:
        return None
    return canonical_utc_iso(value)


def _require_ordered_range(start_iso: str, end_iso: str) -> None:
    """The range must not run backward and must span at most MAX_MOVEMENT_RANGE_DAYS."""
    start = datetime.fromisoformat(start_iso)
    end = datetime.fromisoformat(end_iso)
    if end < start:
        raise AppError(ErrorCode.INVALID_INPUT, "Movement date range end cannot precede its start")
    if (end - start).total_seconds() > _MAX_RANGE_SECONDS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Movement date range cannot span more than {MAX_MOVEMENT_RANGE_DAYS} days",
        )


def validate_movement_date_range(start_at: Any, end_at: Any) -> tuple[str | None, str | None]:
    """Canonicalize and order one movement-history date range.

    Each end is optional on its own; when both are present the range must run
    forward and span at most MAX_MOVEMENT_RANGE_DAYS (366) days.
    """
    start_iso = _optional_canonical(start_at)
    end_iso = _optional_canonical(end_at)
    if start_iso is not None and end_iso is not None:
        _require_ordered_range(start_iso, end_iso)
    return start_iso, end_iso


def validate_page_limit(limit: Any) -> int:
    """Resolve the page limit: None means the default, else a bounded true int."""
    if limit is None:
        return DEFAULT_PAGE_LIMIT
    return _require_int_in_range(limit, 1, MAX_PAGE_LIMIT, "Page limit")


def encode_cursor(unit_campaign_id: str, last_key: dict[str, Any]) -> str:
    """Wrap a pagination cursor: base64url JSON binding the key to its tenant.

    The ``uc`` member is the unit campaign the key belongs to, so a cursor
    lifted from one tenant's page cannot be replayed against another's.
    """
    payload = {"uc": unit_campaign_id, "k": last_key}
    blob = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(blob).decode("ascii")


def _decode_cursor_payload(token: str) -> dict[str, Any]:
    """Unwrap the base64url JSON blob; anything malformed is INVALID_INPUT."""
    try:
        blob = base64.urlsafe_b64decode(token.encode("ascii"))
        payload = json.loads(blob)
    except ValueError as error:
        raise AppError(ErrorCode.INVALID_INPUT, "Pagination cursor is malformed") from error
    if not isinstance(payload, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Pagination cursor payload is malformed")
    return payload


def _require_cursor_key(payload: dict[str, Any]) -> dict[str, Any]:
    """The cursor's stored key must be an object; anything else is malformed."""
    key = payload.get("k")
    if not isinstance(key, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Pagination cursor payload is malformed")
    return key


def decode_cursor(unit_campaign_id: str, token: Any) -> dict[str, Any] | None:
    """Unwrap a pagination cursor for exactly one unit campaign.

    None means "no cursor yet" (the first page). A token that is not a
    string, not valid base64url JSON, not an object, or bound to a DIFFERENT
    unit campaign is INVALID_INPUT -- cursors cannot cross tenants.
    """
    if token is None:
        return None
    if not isinstance(token, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Pagination cursor must be a string")
    payload = _decode_cursor_payload(token)
    if payload.get("uc") != unit_campaign_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Pagination cursor belongs to a different unit campaign")
    return _require_cursor_key(payload)
