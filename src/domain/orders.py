"""Pure validation and derivation rules for the Orders domain.

This module mirrors the exact validation contracts the AppSync resolvers
enforce today -- ``lib/validation.js`` (phone/address), ``lib/line_items.js``
(integer-cents line-item math), and ``update_order_fn.js`` (the one-way
``CONFIRMED`` status transition) -- so the Python handlers that take over
createOrder/updateOrder/deleteOrder validate identically.

Dependency-free by design: no boto3, no botocore, no AWS service clients --
only the Python standard library plus the shared error vocabulary
(``utils.errors``) via the repo's dual-import fallback. Money is integer
cents end to end: no float ever touches a price, a subtotal, or a total.
"""

import uuid
from typing import Any

from .inventory import canonical_utc_iso

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from utils.errors import AppError, ErrorCode
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.errors import AppError, ErrorCode

# The only order status this domain ever writes (the one-way confirmation).
CONFIRMED_STATUS = "CONFIRMED"

# The only order source the confirmation transition accepts.
PUBLIC_ORDER_SOURCE = "PUBLIC"

# Fulfillment modes an order write may choose; None means "no custody draw".
VALID_FULFILLMENT_MODES = frozenset({"NONE", "CONSUME_SCOUT_CUSTODY"})

# The custody source a CONSUME_SCOUT_CUSTODY order mints; the fulfillment
# record type for every order-side fulfillment entry.
SCOUT_CUSTODY_SOURCE = "SCOUT_CUSTODY"
FULFILLMENT_RECORD_TYPE = "FULFILLMENT"

# US phone digits: ASCII 0-9 only, mirroring validation.js's char filter.
_PHONE_DIGITS = "0123456789"

# The address fields a supplied address must carry, in check order.
_ADDRESS_REQUIRED_FIELDS = ("street", "city", "state", "zipCode")


def validate_customer_name(raw: Any) -> str:
    """The buyer's name: a non-empty trimmed string, nothing else."""
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Customer name must be a string")
    cleaned = raw.strip()
    if not cleaned:
        raise AppError(ErrorCode.INVALID_INPUT, "Customer name must not be blank")
    return cleaned


def _extract_digits(raw: str) -> str:
    """Keep only ASCII digits, mirroring validation.js's character filter."""
    return "".join(ch for ch in raw if ch in _PHONE_DIGITS)


def _normalize_us_phone_digits(raw: str) -> str:
    """Strip a leading country '1' from an 11-digit run, else return as-is."""
    digits = _extract_digits(raw)
    if len(digits) == 11 and digits.startswith("1"):
        return digits[1:]
    return digits


def _optional_trimmed_text(raw: Any, field: str) -> str | None:
    """None stays None; a non-string is refused; else the trimmed text or None."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a string")
    return raw.strip() or None


def validate_phone(raw: Any) -> str | None:
    """Normalize one optional phone number to ``+1XXXXXXXXXX``.

    None or blank means "not provided". Otherwise every non-digit is dropped
    (mirroring validation.js), an 11-digit run starting with '1' loses its
    country code, and exactly 10 digits remain -- anything else is
    INVALID_INPUT.
    """
    cleaned = _optional_trimmed_text(raw, "Phone number")
    if cleaned is None:
        return None
    digits = _normalize_us_phone_digits(cleaned)
    if len(digits) != 10:
        raise AppError(ErrorCode.INVALID_INPUT, "Phone number must be a valid 10-digit US number")
    return f"+1{digits}"


def _require_address_field(value: Any, field: str) -> str:
    """One address field: a non-empty trimmed string or the address is refused."""
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"Address is missing required fields: {field}")
    return value.strip()


def _require_zip_digits(zip_code: str) -> None:
    """The ZIP must carry exactly 5 or 9 digits (ZIP+4 included)."""
    digits = _extract_digits(zip_code)
    if len(digits) not in (5, 9):
        raise AppError(ErrorCode.INVALID_INPUT, "ZIP code must be 5 or 9 digits")


def validate_address(raw: Any) -> dict[str, str] | None:
    """Validate one optional mailing address; None means "not provided".

    A supplied address must carry a non-empty street, city, state, and a ZIP
    of 5 or 9 digits -- mirroring validation.js's required-field and ZIP
    rules. The cleaned (trimmed) four-field shape is what gets stored.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Address is missing required fields")
    cleaned = {field: _require_address_field(raw.get(field), field) for field in _ADDRESS_REQUIRED_FIELDS}
    _require_zip_digits(cleaned["zipCode"])
    return cleaned


def validate_order_date(raw: Any) -> str:
    """The order date: a non-empty ISO-8601 string, verified canonical.

    The trimmed original is what gets stored; ``build_order_sort_key`` is the
    single place that canonicalizes it into the UTC sort instant.
    """
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Order date is required")
    cleaned = raw.strip()
    if not cleaned:
        raise AppError(ErrorCode.INVALID_INPUT, "Order date is required")
    canonical_utc_iso(cleaned)
    return cleaned


def build_order_sort_key(order_date: str, order_id: str) -> str:
    """The GSI sort key: the canonical UTC instant, then the order id.

    ``<YYYY-MM-DDTHH:MM:SS.ffffffZ>#<orderId>`` sorts lexically by instant
    regardless of the client's timezone offset, with the id breaking ties.
    """
    return f"{canonical_utc_iso(order_date)}#{order_id}"


def _require_confirmed_status(status: Any) -> None:
    """The confirmation transition accepts CONFIRMED and nothing else."""
    if status is None:
        raise AppError(ErrorCode.INVALID_INPUT, "Status cannot be null; omit the field to leave it unchanged")
    if status != CONFIRMED_STATUS:
        raise AppError(ErrorCode.INVALID_INPUT, "Only CONFIRMED can be set on an order status")


def _require_public_unconfirmed_order(existing_order: dict[str, Any] | None) -> None:
    """Only a public, not-yet-confirmed order may take the transition."""
    if existing_order is None or existing_order.get("orderSource") != PUBLIC_ORDER_SOURCE:
        raise AppError(ErrorCode.INVALID_INPUT, "Status can only be set on public orders")
    if existing_order.get("status") == CONFIRMED_STATUS:
        raise AppError(ErrorCode.INVALID_INPUT, "Order is already confirmed; there is no path back from CONFIRMED")


def validate_status_transition(payload: dict[str, Any], existing_order: dict[str, Any] | None) -> str | None:
    """The seller-side payment confirmation: a one-way CONFIRMED transition.

    Key presence, not the value, decides whether the transition is requested
    (an omitted field leaves the status untouched; an explicit null is
    refused). CONFIRMED is accepted only on a PUBLIC order that is not
    already CONFIRMED -- there is no path back. Returns the status to write,
    or None when the payload does not request a transition.
    """
    if "status" not in payload:
        return None
    _require_confirmed_status(payload["status"])
    _require_public_unconfirmed_order(existing_order)
    return CONFIRMED_STATUS


def validate_fulfillment_mode(raw: Any) -> str:
    """Resolve the order's fulfillment mode: None means NONE.

    Only NONE and CONSUME_SCOUT_CUSTODY are accepted; any other value is
    INVALID_INPUT.
    """
    if raw is None:
        return "NONE"
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Fulfillment mode must be a string")
    if raw not in VALID_FULFILLMENT_MODES:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Fulfillment mode must be one of: {', '.join(sorted(VALID_FULFILLMENT_MODES))}",
        )
    return raw


def _require_nonempty_list(value: Any, field: str) -> list[Any]:
    """A batch input must be a non-empty list; anything else is refused."""
    if not isinstance(value, list) or not value:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a non-empty list")
    return value


def _require_line_object(item: Any) -> dict[str, Any]:
    """Each line item must arrive as an object."""
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Line items must be objects")
    return item


def _require_line_quantity(quantity: Any) -> int:
    """A line quantity: a true int (bool is not one) of at least 1.

    Mirrors line_items.js: floats and non-finite numbers never reach the
    money math, so every subtotal stays an exact integer of cents.
    """
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise AppError(ErrorCode.INVALID_INPUT, "Quantity must be an integer")
    if quantity < 1:
        raise AppError(ErrorCode.INVALID_INPUT, "Quantity must be at least 1")
    return quantity


def _require_product_id(value: Any) -> str:
    """The product id must be a non-empty string before any catalog lookup."""
    if not isinstance(value, str) or not value:
        raise AppError(ErrorCode.INVALID_INPUT, "productId must be a non-empty string")
    return value


def _catalog_price_index(catalog_products: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Index catalog products by their string productId, mirroring line_items.js."""
    index: dict[str, dict[str, Any]] = {}
    for product in catalog_products:
        product_id = product.get("productId")
        if isinstance(product_id, str) and product_id:
            index.setdefault(product_id, product)
    return index


def _require_catalog_product(index: dict[str, dict[str, Any]], product_id: str) -> dict[str, Any]:
    """The product must exist in the catalog at order time."""
    product = index.get(product_id)
    if product is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Product {product_id} not found in catalog")
    return product


def _require_price_cents(product: dict[str, Any], product_id: str) -> int:
    """The catalog price must be a non-negative true int of cents.

    Mirrors line_items.js: a missing, fractional, negative, or non-int
    priceCents refuses the whole line -- no float ever enters the math.
    """
    price = product.get("priceCents")
    if isinstance(price, bool) or not isinstance(price, int) or price < 0:
        raise AppError(ErrorCode.INVALID_INPUT, f"Product {product_id} has no valid price")
    return price


def _build_new_line(incoming: dict[str, Any], index: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Mint one stored line item: fresh lineItemId, repriced from the catalog.

    ``fulfilledQuantity`` starts at 0; custody consumption (when requested)
    stamps it afterwards.
    """
    quantity = _require_line_quantity(incoming.get("quantity"))
    product_id = _require_product_id(incoming.get("productId"))
    product = _require_catalog_product(index, product_id)
    price = _require_price_cents(product, product_id)
    return {
        "lineItemId": str(uuid.uuid4()),
        "productId": product_id,
        "productName": product.get("productName"),
        "quantity": quantity,
        "pricePerUnitCents": price,
        "subtotalCents": price * quantity,
        "fulfilledQuantity": 0,
    }


def _mint_order_fulfillment(
    line: dict[str, Any],
    consumed: int,
    actor_account_id: str,
    now_iso: str,
) -> dict[str, Any]:
    """Record the custody draw against one line; the movementId rides along."""
    return {
        "fulfillmentId": str(uuid.uuid4()),
        "lineItemId": str(line["lineItemId"]),
        "productId": str(line["productId"]),
        "quantity": consumed,
        "source": SCOUT_CUSTODY_SOURCE,
        "recordType": FULFILLMENT_RECORD_TYPE,
        "reversalOfFulfillmentId": None,
        "occurredAt": now_iso,
        "actorAccountId": actor_account_id,
        "movementId": str(uuid.uuid4()),
    }


def _consume_custody_for_line(
    line: dict[str, Any],
    remaining: dict[str, int],
    consume_custody: bool,
    actor_account_id: str,
    now_iso: str,
) -> dict[str, Any] | None:
    """Draw custody for one line without ever blocking the order.

    The draw is ``min(quantity, remaining)`` -- it can never go negative and
    never fails the order when the Scout's custody runs short mid-batch. A
    zero draw records nothing; a positive draw stamps ``fulfilledQuantity``
    and mints the OrderFulfillment entry (movementId included, so the
    handler writes the MOV# row under the same id).
    """
    if not consume_custody:
        return None
    product_id = str(line["productId"])
    available = max(0, remaining.get(product_id, 0))
    consumed = min(int(line["quantity"]), available)
    if consumed < 1:
        return None
    line["fulfilledQuantity"] = consumed
    remaining[product_id] = available - consumed
    return _mint_order_fulfillment(line, consumed, actor_account_id, now_iso)


def _enrich_all_lines(
    items: list[Any],
    index: dict[str, dict[str, Any]],
    custody_by_product: dict[str, int],
    consume_custody: bool,
    actor_account_id: str,
    now_iso: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Enrich every incoming line, tracking custody remaining across lines."""
    enriched: list[dict[str, Any]] = []
    fulfillments: list[dict[str, Any]] = []
    remaining = dict(custody_by_product)
    for incoming in items:
        _require_line_object(incoming)
        line = _build_new_line(incoming, index)
        fulfillment = _consume_custody_for_line(line, remaining, consume_custody, actor_account_id, now_iso)
        enriched.append(line)
        if fulfillment is not None:
            fulfillments.append(fulfillment)
    return enriched, fulfillments


def _summarize_custody_consumption(enriched: list[dict[str, Any]]) -> dict[str, int]:
    """Per-product custody totals for the lines that actually drew custody."""
    consumed: dict[str, int] = {}
    for line in enriched:
        quantity = int(line["fulfilledQuantity"])
        if quantity < 1:
            continue
        product_id = str(line["productId"])
        consumed[product_id] = consumed.get(product_id, 0) + quantity
    return consumed


def _sum_subtotal_cents(lines: list[dict[str, Any]]) -> int:
    """The order total: the exact integer sum of every line's subtotalCents."""
    return sum(int(line["subtotalCents"]) for line in lines)


def enrich_new_line_items(
    line_items: Any,
    catalog_products: list[dict[str, Any]],
    *,
    custody_by_product: dict[str, int],
    consume_custody: bool,
    actor_account_id: str,
    now_iso: str,
) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]], dict[str, int]]:
    """Enrich one order's incoming line items: money math plus custody draws.

    Returns ``(line_items, total_amount_cents, fulfillments,
    custody_consumed_by_product)``. Every quantity is a true int of at least
    1, every product must exist in the catalog with a non-negative integer
    ``priceCents``, and each line mints a UUID ``lineItemId`` with
    ``subtotalCents = priceCents * quantity``.

    When ``consume_custody`` is True the enrichment also tracks the custody
    remaining per product ACROSS lines: each line draws ``min(quantity,
    remaining)``, stamps its ``fulfilledQuantity``, and records an
    OrderFulfillment entry (source SCOUT_CUSTODY, recordType FULFILLMENT,
    a minted ``movementId`` whenever the draw is positive). The draw never
    goes negative and never blocks the order -- a short custody simply
    fulfills less.
    """
    items = _require_nonempty_list(line_items, "Line items")
    index = _catalog_price_index(catalog_products)
    enriched, fulfillments = _enrich_all_lines(
        items, index, custody_by_product, consume_custody, actor_account_id, now_iso
    )
    return enriched, _sum_subtotal_cents(enriched), fulfillments, _summarize_custody_consumption(enriched)


def _text_or_none(value: Any) -> str | None:
    """A non-empty trimmed string, or None when the value is not one."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _fulfilled_quantity(line: dict[str, Any]) -> int:
    """How much of a stored line has already been fulfilled (default 0)."""
    return int(line.get("fulfilledQuantity", 0))


class _LineItemMatcher:
    """Pairs incoming lines with existing lines deterministically.

    Each existing line is consumed AT MOST ONCE: a supplied ``lineItemId``
    matches that exact line (an unknown id is INVALID_INPUT, a second
    reference to an already-consumed line is a CONFLICT), and a line without
    an id falls back to the first unconsumed existing line carrying the same
    ``productId``. Lines left unmatched are drops.
    """

    def __init__(self, existing_lines: list[dict[str, Any]]) -> None:
        self._existing = existing_lines
        self._by_line_item_id: dict[str, int] = {}
        self._by_product_id: dict[str, list[int]] = {}
        self._consumed: set[int] = set()
        for position, line in enumerate(existing_lines):
            self._index(position, line)

    def _index(self, position: int, line: dict[str, Any]) -> None:
        """Record one existing line under its id and its product."""
        line_id = _text_or_none(line.get("lineItemId"))
        if line_id is not None:
            self._by_line_item_id.setdefault(line_id, position)
        product_id = _text_or_none(line.get("productId"))
        if product_id is not None:
            self._by_product_id.setdefault(product_id, []).append(position)

    def _match_by_line_item_id(self, line_id: str) -> int:
        """Resolve a supplied lineItemId to exactly one existing line."""
        position = self._by_line_item_id.get(line_id)
        if position is None:
            raise AppError(ErrorCode.INVALID_INPUT, f"Unknown lineItemId: {line_id}")
        if position in self._consumed:
            raise AppError(ErrorCode.CONFLICT, f"lineItemId {line_id} appears more than once in the update")
        self._consumed.add(position)
        return position

    def _match_by_product_id(self, product_id: str | None) -> int | None:
        """Fall back to the first unconsumed existing line with this product."""
        if product_id is None:
            return None
        for position in self._by_product_id.get(product_id, []):
            if position not in self._consumed:
                self._consumed.add(position)
                return position
        return None

    def match(self, incoming: dict[str, Any]) -> int | None:
        """Locate the existing line this incoming line replaces, or None."""
        line_id = _text_or_none(incoming.get("lineItemId"))
        if line_id is not None:
            return self._match_by_line_item_id(line_id)
        return self._match_by_product_id(_text_or_none(incoming.get("productId")))

    def existing_at(self, position: int) -> dict[str, Any]:
        """The stored line at a matched position."""
        return self._existing[position]

    def require_drops_allowed(self) -> None:
        """Every existing line the update did not match must be unfulfilled."""
        for position, line in enumerate(self._existing):
            if position not in self._consumed and _fulfilled_quantity(line) > 0:
                raise AppError(ErrorCode.CONFLICT, "A fulfilled line item cannot be removed by an update")


def _require_product_swap_allowed(existing: dict[str, Any], product_id: str) -> None:
    """A fulfilled line may never change product; an unfulfilled one may."""
    if _fulfilled_quantity(existing) > 0 and existing.get("productId") != product_id:
        raise AppError(ErrorCode.CONFLICT, "A fulfilled line item cannot change product")


def _require_quantity_floor(existing: dict[str, Any], quantity: int) -> None:
    """Quantity may not drop below what the line has already fulfilled."""
    if quantity < _fulfilled_quantity(existing):
        raise AppError(ErrorCode.CONFLICT, "Quantity cannot drop below the fulfilled quantity")


def _resolve_line_identity(existing: dict[str, Any]) -> str:
    """Keep the stored lineItemId when the line has one; otherwise mint one."""
    line_id = _text_or_none(existing.get("lineItemId"))
    if line_id is not None:
        return line_id
    return str(uuid.uuid4())


def _build_replaced_line(
    existing: dict[str, Any],
    product_id: str,
    product: dict[str, Any],
    price: int,
    quantity: int,
) -> dict[str, Any]:
    """Keep a matched line's identity and fulfilled quantity; reprice from catalog."""
    return {
        "lineItemId": _resolve_line_identity(existing),
        "productId": product_id,
        "productName": product.get("productName"),
        "quantity": quantity,
        "pricePerUnitCents": price,
        "subtotalCents": price * quantity,
        "fulfilledQuantity": _fulfilled_quantity(existing),
    }


def _reconcile_one(
    incoming: dict[str, Any],
    matcher: _LineItemMatcher,
    index: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Validate one incoming line and merge it with what it replaces."""
    position = matcher.match(incoming)
    quantity = _require_line_quantity(incoming.get("quantity"))
    product_id = _require_product_id(incoming.get("productId"))
    product = _require_catalog_product(index, product_id)
    price = _require_price_cents(product, product_id)
    if position is None:
        return _build_new_line(incoming, index)
    existing = matcher.existing_at(position)
    _require_product_swap_allowed(existing, product_id)
    _require_quantity_floor(existing, quantity)
    return _build_replaced_line(existing, product_id, product, price, quantity)


def reconcile_updated_line_items(
    existing_lines: list[dict[str, Any]],
    incoming_lines: Any,
    catalog_products: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Merge an updateOrder line-item array onto the stored lines.

    Returns ``(merged_lines, total_amount_cents)``. The incoming array must
    be non-empty. Lines are paired deterministically -- by ``lineItemId``
    when supplied, otherwise by ``productId`` against the first unconsumed
    existing line -- and each existing line is consumed at most once. An
    unknown ``lineItemId`` is INVALID_INPUT; a fulfilled line whose product
    changes, whose quantity drops below its fulfilled quantity, or that the
    update drops outright is a CONFLICT. Newly added lines mint fresh
    ``lineItemId`` values with ``fulfilledQuantity`` 0, and every subtotal
    and the order total are recomputed as exact integers from the catalog.
    """
    items = _require_nonempty_list(incoming_lines, "Line items")
    index = _catalog_price_index(catalog_products)
    matcher = _LineItemMatcher(existing_lines)
    merged: list[dict[str, Any]] = []
    for incoming in items:
        _require_line_object(incoming)
        merged.append(_reconcile_one(incoming, matcher, index))
    matcher.require_drops_allowed()
    return merged, _sum_subtotal_cents(merged)


def _has_fulfilled_line_items(order: dict[str, Any]) -> bool:
    """True when any stored line item has already been fulfilled."""
    return any(int(line.get("fulfilledQuantity", 0)) > 0 for line in order.get("lineItems") or [])


def can_delete_order(order: dict[str, Any]) -> bool:
    """Whether an order may be deleted outright.

    False when the order is unit-linked (``unitCampaignId`` set), carries any
    fulfillments, or has any line item with ``fulfilledQuantity > 0`` --
    those rows are part of the inventory audit trail. Otherwise True.
    """
    if order.get("unitCampaignId"):
        return False
    if order.get("fulfillments"):
        return False
    return not _has_fulfilled_line_items(order)


def _project_unit_line_item(line: dict[str, Any]) -> dict[str, Any]:
    """One line in the unit view: identity, product, quantity, fulfillment state."""
    return {
        "lineItemId": line.get("lineItemId"),
        "productId": line.get("productId"),
        "productName": line.get("productName"),
        "quantity": line.get("quantity"),
        "fulfilledQuantity": line.get("fulfilledQuantity", 0),
    }


def project_unit_order(order: dict[str, Any], seller_name: str | None) -> dict[str, Any]:
    """The unit-admin order view: strictly PII-redacted.

    Only the order's identity, the seller's name, and what was ordered --
    never WHO bought it or HOW it was paid for: no buyer name, phone,
    address, or email, no payment method, no notes, and no totals.
    """
    return {
        "orderId": order.get("orderId"),
        "profileId": order.get("profileId"),
        "campaignId": order.get("campaignId"),
        "sellerName": seller_name,
        "unitId": order.get("unitId"),
        "unitCampaignId": order.get("unitCampaignId"),
        "orderDate": order.get("orderDate"),
        "fulfillmentVersion": order.get("fulfillmentVersion"),
        "lineItems": [_project_unit_line_item(line) for line in order.get("lineItems") or []],
        "fulfillments": order.get("fulfillments") or [],
    }
