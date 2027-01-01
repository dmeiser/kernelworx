"""Pure sales, cash, returns, and finalization-preview rules.

This module is deliberately dependency-free: no boto3, no botocore, and no
AWS service clients -- only the Python standard library, the shared payout
vocabulary (``domain.money``), the shared timestamp vocabulary
(``domain.inventory``), and the error vocabulary (``utils.errors``), reached
through the repo's dual-import fallback so the module resolves under both the
Lambda zip layout (top-level ``utils`` package) and the unit-test layout
(``src`` package).

Every rule here is pure: validate sale inputs, snapshot payment methods and
buyer identity, reconcile cash and returns, plan the automatic allocation
reductions a finalization forces on later events, and assemble the
finalization preview. Money stays integer cents end to end. Nothing in this
module touches the network or a database.
"""

import uuid
from collections.abc import Collection
from typing import Any

from .inventory import canonical_utc_iso
from .money import SPLIT_EQUAL, aggregate_eligible_scouts, compute_base_shares

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from utils.errors import AppError, ErrorCode
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.errors import AppError, ErrorCode

# cspell:ignore finalizable reopenable refinalization

# Sale row statuses.
SALE_STATUS_ACTIVE = "ACTIVE"
SALE_STATUS_VOIDED = "VOIDED"

# Finalization record statuses.
FINAL_STATUS_APPROVED = "APPROVED"
FINAL_STATUS_SUSPENDED = "SUSPENDED"
FINAL_STATUS_SUPERSEDED = "SUPERSEDED"

# The event statuses under which sales may be recorded / finalization runs.
SALE_ALLOWED_STATUSES = frozenset({"ACTIVE", "ENDED", "REOPENED"})
FINALIZE_ALLOWED_STATUSES = frozenset({"ENDED", "REOPENED"})

# Built-in payment methods: code -> display name. Custom methods live in the
# unit's paymentMethods rows and are referenced by paymentMethodId.
BUILTIN_PAYMENT_METHODS = {"CASH": "Cash", "CHECK": "Check", "OTHER": "Other"}

# Guard rails shared by every sale write.
MAX_SALE_LINES = 50
MAX_SALE_PAYMENTS = 10
MAX_SALE_QTY = 1_000_000
MAX_REASON_LEN = 500
MAX_BUYER_NAME_LEN = 100
_MAX_BUYER_PHONE_LEN = 100
_MAX_BUYER_EMAIL_LEN = 254

# The summary snapshot a split sale carries in place of a single method's:
# the legs themselves live in the sale's `payments` list.
SPLIT_PAYMENT_SNAPSHOT = {"methodCode": "SPLIT", "displayName": "Split", "otherDetails": None}

# The allocation-row statuses a reduction plan writes.
_STATUS_OPEN = "OPEN"
_STATUS_RELEASED = "RELEASED"

# The only stored status an event can be reopened from.
_FINALIZED_STATUS = "FINALIZED"

# The warning code the automatic-reduction planner emits.
_REDUCTION_WARNING_CODE = "AUTOMATIC_ALLOCATION_REDUCTION"

# The signup status whose confirmed minutes make a scout eligible for payout.
_ACTIVE_SIGNUP_STATUS = "ACTIVE"


def require_sale_allowed(effective_status: str) -> None:
    """Refuse recording a sale unless the event's effective status allows it."""
    if effective_status not in SALE_ALLOWED_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Sales cannot be recorded while the Show & Sell event is {effective_status}",
        )


def require_finalizable(effective_status: str) -> None:
    """Refuse finalization unless the event has ended or been reopened."""
    if effective_status not in FINALIZE_ALLOWED_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Only an ENDED or REOPENED Show & Sell event can be finalized, not {effective_status}",
        )


def require_reopenable(stored_status: str) -> None:
    """Only a FINALIZED event can be reopened for corrections."""
    if stored_status != _FINALIZED_STATUS:
        raise AppError(
            ErrorCode.CONFLICT,
            f"Only a FINALIZED Show & Sell event can be reopened, not {stored_status}",
        )


def _require_text(value: Any, field: str) -> str:
    """Require non-blank text and return it trimmed."""
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be non-blank text")
    return value.strip()


def _require_bounded_text(value: str, field: str, limit: int) -> str:
    """Require text no longer than ``limit`` characters and return it."""
    if len(value) > limit:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be at most {limit} characters")
    return value


def _clean_optional_text(value: Any, field: str, limit: int) -> str | None:
    """Optional trimmed text: None/blank resolve to None, over-length is refused."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a string")
    cleaned = value.strip()
    if not cleaned:
        return None
    return _require_bounded_text(cleaned, field, limit)


def validate_reason(raw: Any, label: str = "Reason") -> str:
    """A required reason: trimmed, non-blank, and at most MAX_REASON_LEN."""
    if not isinstance(raw, str) or not raw.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be non-blank text")
    return _require_bounded_text(raw.strip(), label, MAX_REASON_LEN)


def validate_optional_note(raw: Any) -> str | None:
    """An optional note: None/blank resolve to None, else trimmed bounded text."""
    return _clean_optional_text(raw, "Note", MAX_REASON_LEN)


def _require_method_code(value: Any) -> str:
    """The payment method reference must be non-blank text."""
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method must be non-blank text")
    return value.strip()


def _allow_inactive_method(
    method_id: str,
    allow_inactive_code: str | None,
    allow_inactive_codes: frozenset[str] | set[str] | None,
) -> bool:
    """True when a correction's allowance names this method, by single code or by code set."""
    if allow_inactive_code == method_id:
        return True
    return allow_inactive_codes is not None and method_id in allow_inactive_codes


def _require_method_active(
    method: dict[str, Any],
    method_id: str,
    allow_inactive_code: str | None,
    allow_inactive_codes: frozenset[str] | set[str] | None,
) -> None:
    """An inactive method is only acceptable when a sale correction names it."""
    if method.get("isActive"):
        return
    if _allow_inactive_method(method_id, allow_inactive_code, allow_inactive_codes):
        return
    raise AppError(ErrorCode.CONFLICT, f"Payment method {method_id} is not active")


def _find_payment_method(
    unit_payment_methods: list[dict[str, Any]],
    method_id: str,
    allow_inactive_code: str | None,
    allow_inactive_codes: frozenset[str] | set[str] | None,
) -> dict[str, Any]:
    """The unit's stored payment method with this id; an unknown id is NOT_FOUND."""
    for method in unit_payment_methods:
        if method.get("paymentMethodId") == method_id:
            _require_method_active(method, method_id, allow_inactive_code, allow_inactive_codes)
            return method
    raise AppError(ErrorCode.NOT_FOUND, f"Payment method {method_id} not found")


def _require_other_details(other_details: Any) -> str:
    """The Other method demands non-blank, bounded detail text."""
    if not isinstance(other_details, str) or not other_details.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Other payment method details must be non-blank text")
    cleaned = other_details.strip()
    return _require_bounded_text(cleaned, "Other payment method details", MAX_REASON_LEN)


def _reject_other_details(other_details: Any) -> None:
    """Every non-Other method refuses payment method details outright."""
    if other_details is None:
        return
    if not isinstance(other_details, str) or other_details.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Payment method details are only accepted for the Other payment method")


def _resolve_details_snapshot(method_code_upper: str, other_details: Any) -> str | None:
    """The snapshot's otherDetails: required for Other, refused everywhere else."""
    if method_code_upper == "OTHER":
        return _require_other_details(other_details)
    _reject_other_details(other_details)
    return None


def resolve_payment_method_snapshot(
    method_code: Any,
    other_details: Any,
    unit_payment_methods: list[dict[str, Any]],
    *,
    allow_inactive_code: str | None = None,
    allow_inactive_codes: frozenset[str] | set[str] | None = None,
) -> dict[str, Any]:
    """Snapshot one sale's payment method for the finalization record.

    Built-in codes (CASH/CHECK/OTHER, case-insensitive) resolve from the
    shared vocabulary; anything else is the unit's custom paymentMethodId and
    must be active -- except when a sale correction names an inactive method
    via ``allow_inactive_code`` (a single code) or ``allow_inactive_codes``
    (every method code the stored sale already paid through), so correcting a
    sale whose method was later deactivated still works.
    """
    code = _require_method_code(method_code)
    upper = code.upper()
    display_name: str | None
    if upper in BUILTIN_PAYMENT_METHODS:
        display_name = BUILTIN_PAYMENT_METHODS[upper]
        resolved_code = upper
    else:
        method = _find_payment_method(unit_payment_methods, code, allow_inactive_code, allow_inactive_codes)
        display_name = method.get("displayName")
        resolved_code = code
    return {
        "methodCode": resolved_code,
        "displayName": display_name,
        "otherDetails": _resolve_details_snapshot(upper, other_details),
    }


def _reject_both_payment_forms(method_code: Any, other_details: Any) -> None:
    """The split form and the single-payment shorthand refuse to ride together."""
    if method_code is not None or other_details is not None:
        raise AppError(ErrorCode.INVALID_INPUT, "Specify either payments or paymentMethodCode, not both")


def _require_sale_payments_shape(payments_raw: Any) -> None:
    """The split batch must be a non-empty list no larger than MAX_SALE_PAYMENTS."""
    if not isinstance(payments_raw, list) or not payments_raw:
        raise AppError(ErrorCode.INVALID_INPUT, "Payments must be a non-empty list")
    if len(payments_raw) > MAX_SALE_PAYMENTS:
        raise AppError(ErrorCode.INVALID_INPUT, f"A sale is limited to {MAX_SALE_PAYMENTS} payment legs")


def _validate_payment_leg_amount(value: Any) -> int:
    """One leg's tendered amount: a true int, strictly positive; bool is NOT an int here."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise AppError(ErrorCode.INVALID_INPUT, "Payment leg amountCents must be a positive integer")
    return value


def _payment_leg(
    item: Any,
    unit_payment_methods: list[dict[str, Any]],
    allow_inactive_codes: frozenset[str] | set[str] | None,
) -> dict[str, Any]:
    """One validated payment leg: its method snapshot plus the tendered amount."""
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each payment leg must be an object")
    amount = _validate_payment_leg_amount(item.get("amountCents"))
    snapshot = resolve_payment_method_snapshot(
        item.get("paymentMethodCode"),
        item.get("otherDetails"),
        unit_payment_methods,
        allow_inactive_codes=allow_inactive_codes,
    )
    return {**snapshot, "amountCents": amount}


def _reject_duplicate_payment_methods(resolved: list[dict[str, Any]]) -> None:
    """Refuse a sale that pays the same method on two legs of one split."""
    method_codes = [leg["methodCode"] for leg in resolved]
    if len(set(method_codes)) != len(method_codes):
        raise AppError(ErrorCode.INVALID_INPUT, "Payment methods cannot be duplicated in one sale")


def _require_payment_total(resolved: list[dict[str, Any]], total_cents: int) -> None:
    """The legs must tender exactly the sale's total -- no short, no over."""
    if sum(leg["amountCents"] for leg in resolved) != total_cents:
        raise AppError(ErrorCode.INVALID_INPUT, "Payment amounts must sum to the sale total")


def _payment_summary(resolved: list[dict[str, Any]]) -> dict[str, Any]:
    """The sale's summary snapshot: the one leg, or the SPLIT placeholder for a split sale."""
    if len(resolved) == 1:
        single = resolved[0]
        return {
            "methodCode": single["methodCode"],
            "displayName": single["displayName"],
            "otherDetails": single["otherDetails"],
        }
    return dict(SPLIT_PAYMENT_SNAPSHOT)


def resolve_sale_payments(
    payments_raw: Any,
    method_code: Any,
    other_details: Any,
    total_cents: int,
    unit_payment_methods: list[dict[str, Any]],
    *,
    allow_inactive_codes: frozenset[str] | set[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Resolve a sale's payment legs and its summary snapshot (pure).

    The split form submits 1..MAX_SALE_PAYMENTS legs that must tender exactly
    the sale total through distinct payment methods; a single-payment sale may
    instead use the ``paymentMethodCode`` shorthand, which becomes one leg
    tendering the whole total. Exactly one of the two forms is accepted --
    never both. A single resolved leg doubles as the summary snapshot; two or
    more legs resolve to the SPLIT placeholder summary, with the legs
    themselves carrying the detail.
    """
    if payments_raw is not None:
        _reject_both_payment_forms(method_code, other_details)
        _require_sale_payments_shape(payments_raw)
        resolved = [_payment_leg(item, unit_payment_methods, allow_inactive_codes) for item in payments_raw]
        _reject_duplicate_payment_methods(resolved)
        _require_payment_total(resolved, total_cents)
        return _payment_summary(resolved), resolved
    snapshot = resolve_payment_method_snapshot(
        method_code, other_details, unit_payment_methods, allow_inactive_codes=allow_inactive_codes
    )
    _validate_payment_leg_amount(total_cents)
    return snapshot, [{**snapshot, "amountCents": total_cents}]


def sale_payments(sale: dict[str, Any]) -> list[dict[str, Any]]:
    """The sale's payment legs: the stored split, or one synthesized leg for a legacy row.

    A legacy DynamoDB row written before split payments carries only its
    ``paymentMethodSnapshot``; its single leg tendered the whole total. A row
    missing both still degrades to an amount-only leg rather than raising.
    """
    payments = sale.get("payments")
    if payments:
        return list(payments)
    snapshot = sale.get("paymentMethodSnapshot") or {}
    return [{**snapshot, "amountCents": sale.get("totalCents", 0)}]


def validate_sale_buyer(buyer_name: Any, buyer_phone: Any, buyer_email: Any) -> dict[str, str | None]:
    """The buyer identity snapshot of one sale.

    All three fields are optional: trimmed or None, bounded (at most 100,
    100, and 254 characters respectively).
    """
    return {
        "buyerName": _clean_optional_text(buyer_name, "Buyer name", MAX_BUYER_NAME_LEN),
        "buyerPhone": _clean_optional_text(buyer_phone, "Buyer phone", _MAX_BUYER_PHONE_LEN),
        "buyerEmail": _clean_optional_text(buyer_email, "Buyer email", _MAX_BUYER_EMAIL_LEN),
    }


def _validate_sale_line_qty(value: Any, field: str) -> int:
    """One sale line quantity: a true int in 1..MAX_SALE_QTY."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > MAX_SALE_QTY:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be an integer between 1 and {MAX_SALE_QTY}")
    return value


def _resolve_line_item_id(existing_line_ids_by_product: dict[str, str] | None, product_id: str) -> str:
    """Keep the stored line item id for a correction; mint a UUID4 otherwise."""
    if existing_line_ids_by_product is None:
        return str(uuid.uuid4())
    return existing_line_ids_by_product.get(product_id) or str(uuid.uuid4())


def _sale_line_row(
    product: dict[str, Any],
    product_id: str,
    immediate: int,
    existing_line_ids_by_product: dict[str, str] | None,
) -> dict[str, Any]:
    """One validated sale line with its product snapshots and line item id."""
    unit_price = product["unitPriceCents"]
    return {
        "lineItemId": _resolve_line_item_id(existing_line_ids_by_product, product_id),
        "productId": product_id,
        "productNameSnapshot": product.get("productName"),
        "unitPriceCentsSnapshot": unit_price,
        "immediateQty": immediate,
        "subtotalCents": immediate * unit_price,
    }


def _validate_sale_line(
    item: Any,
    catalog_products: dict[str, dict[str, Any]],
    existing_line_ids_by_product: dict[str, str] | None,
) -> dict[str, Any]:
    """Validate one sale line against the unit catalog and snapshot it."""
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each sale line must be an object")
    product_id = _require_text(item.get("productId"), "Sale line productId")
    product = catalog_products.get(product_id)
    if product is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Sale line product {product_id} is not in the unit catalog")
    immediate = _validate_sale_line_qty(item.get("immediateQty"), "Sale line immediateQty")
    return _sale_line_row(product, product_id, immediate, existing_line_ids_by_product)


def _require_sale_line_batch_shape(raw_lines: Any) -> None:
    """The batch must be a non-empty list no larger than MAX_SALE_LINES."""
    if not isinstance(raw_lines, list) or not raw_lines:
        raise AppError(ErrorCode.INVALID_INPUT, "Sale lines must be a non-empty list")
    if len(raw_lines) > MAX_SALE_LINES:
        raise AppError(ErrorCode.INVALID_INPUT, f"A sale is limited to {MAX_SALE_LINES} lines")


def _reject_duplicate_sale_products(lines: list[dict[str, Any]]) -> None:
    """Refuse a sale that lists the same product on two lines."""
    product_ids = [line["productId"] for line in lines]
    if len(set(product_ids)) != len(product_ids):
        raise AppError(ErrorCode.INVALID_INPUT, "Sale lines contain duplicate products")


def _total_cents(lines: list[dict[str, Any]]) -> int:
    """The sale's total cents: the sum of its line subtotals."""
    return sum(line["subtotalCents"] for line in lines)


def validate_sale_lines(
    raw_lines: Any,
    catalog_products: dict[str, dict[str, Any]],
    *,
    existing_line_ids_by_product: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Validate one sale's lines and total them (SS-SM-07).

    The batch is a non-empty list of 1..MAX_SALE_LINES entries naming unique
    catalog products, each carrying a true-int immediateQty in
    1..MAX_SALE_QTY. Every line snapshots its product name and unit price; a
    correction keeps the stored line item ids through
    ``existing_line_ids_by_product``, and a new line mints a UUID4.
    """
    _require_sale_line_batch_shape(raw_lines)
    lines = [_validate_sale_line(item, catalog_products, existing_line_ids_by_product) for item in raw_lines]
    _reject_duplicate_sale_products(lines)
    return lines, _total_cents(lines)


def _require_cash_int(value: Any, field: str) -> int:
    """A true int, positive or negative -- bool is NOT an int here."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be an integer")
    return value


def _require_non_negative_cash_int(value: Any, field: str) -> int:
    """A true int at or above zero; bools and negatives are refused."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a non-negative integer")
    return value


def _expected_cash_from_sales(active_sales: list[dict[str, Any]]) -> int:
    """The cash cents the active sales add up to, counting every CASH payment leg.

    A split sale contributes only its CASH leg's amount; a legacy row with no
    ``payments`` key contributes its whole total through the synthesized leg.
    """
    return sum(
        leg["amountCents"] for sale in active_sales for leg in sale_payments(sale) if leg.get("methodCode") == "CASH"
    )


def _resolve_reason_note(value: Any, label: str, required: bool) -> str | None:
    """A note that is required exactly when its number is non-zero."""
    if required:
        return validate_reason(value, label)
    return _clean_optional_text(value, label, MAX_REASON_LEN)


def validate_cash_reconciliation(
    active_sales: list[dict[str, Any]],
    manual_adjustment_cents: Any,
    manual_adjustment_reason: Any,
    actual_cash_cents: Any,
    discrepancy_explanation: Any,
) -> dict[str, Any]:
    """Reconcile the cash drawer against the event's cash sales (SS-SM-07).

    The expected cash is the sum of the active sales' cash totals plus the
    admin's manual adjustment; the discrepancy is the counted cash minus that
    expectation. A non-zero adjustment demands its reason and a non-zero
    discrepancy demands its explanation -- both bounded text.
    """
    adjustment = _require_cash_int(manual_adjustment_cents, "Manual cash adjustment")
    actual = _require_non_negative_cash_int(actual_cash_cents, "Actual cash on hand")
    calculated = _expected_cash_from_sales(active_sales)
    discrepancy = actual - (calculated + adjustment)
    return {
        "calculatedExpectedCashCents": calculated,
        "manualAdjustmentCents": adjustment,
        "manualAdjustmentReason": _resolve_reason_note(
            manual_adjustment_reason, "Manual cash adjustment reason", adjustment != 0
        ),
        "actualCashCents": actual,
        "discrepancyCents": discrepancy,
        "discrepancyExplanation": _resolve_reason_note(
            discrepancy_explanation, "Cash discrepancy explanation", discrepancy != 0
        ),
    }


def _require_non_negative_int(value: Any, field: str) -> int:
    """A true int at or above zero; bool is NOT an int here."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a non-negative integer")
    return value


def _union_product_ids(allocations: list[dict[str, Any]], active_sales: list[dict[str, Any]]) -> set[str]:
    """Every product the event's allocations and active sales touch."""
    product_ids: set[str] = set()
    for allocation in allocations:
        product_ids.add(allocation["productId"])
    for sale in active_sales:
        for line in sale.get("lineItems", sale.get("lines", [])):
            product_ids.add(line["productId"])
    return product_ids


def _remaining_qty_by_product(allocations: list[dict[str, Any]]) -> dict[str, int]:
    """Each allocated product's still-unreturned remaining quantity."""
    return {allocation["productId"]: allocation["remainingQty"] for allocation in allocations}


def _immediate_sold_by_product(sales: list[dict[str, Any]]) -> dict[str, int]:
    """Each product's immediate (taken-now) sold quantity across sales."""
    totals: dict[str, int] = {}
    for sale in sales:
        for line in sale.get("lineItems", sale.get("lines", [])):
            totals[line["productId"]] = totals.get(line["productId"], 0) + line["immediateQty"]
    return totals


def _prior_return_map(prior_finalization: dict[str, Any]) -> dict[str, int]:
    """The prior finalization's recorded actual return quantities."""
    return {line["productId"]: line["actualReturnQty"] for line in prior_finalization.get("returnLines", [])}


def _first_return_row(
    product_id: str, remaining_by_product: dict[str, int], catalog_names: dict[str, str]
) -> dict[str, Any]:
    """The first finalization's expected return: everything still allocated."""
    return {
        "productId": product_id,
        "productName": catalog_names.get(product_id, ""),
        "expectedReturnQty": remaining_by_product.get(product_id, 0),
    }


def _refinalization_qty(
    product_id: str,
    prior_returns: dict[str, int],
    prior_sold: dict[str, int],
    current_sold: dict[str, int],
) -> int:
    """What should come back now: prior actual minus what sold immediately since."""
    sold_delta = current_sold.get(product_id, 0) - prior_sold.get(product_id, 0)
    return max(0, prior_returns.get(product_id, 0) - sold_delta)


def _refinalization_rows(
    product_ids: list[str],
    prior_finalization: dict[str, Any],
    active_sales: list[dict[str, Any]],
    catalog_names: dict[str, str],
) -> list[dict[str, Any]]:
    """The re-finalization expected-return rows for every touched product."""
    prior_returns = _prior_return_map(prior_finalization)
    prior_sold = _immediate_sold_by_product(prior_finalization.get("sales", []))
    current_sold = _immediate_sold_by_product(active_sales)
    return [
        {
            "productId": product_id,
            "productName": catalog_names.get(product_id, ""),
            "expectedReturnQty": _refinalization_qty(product_id, prior_returns, prior_sold, current_sold),
        }
        for product_id in product_ids
    ]


def compute_expected_returns(
    allocations: list[dict[str, Any]],
    active_sales: list[dict[str, Any]],
    catalog_names: dict[str, str],
    prior_finalization: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """The products stock must come back for, sorted by productId.

    On the FIRST finalization every allocated product expects its whole
    remaining quantity back (zero when it has no allocation row). On a
    RE-finalization the prior finalization's actual returns are the baseline,
    shrunk by whatever sold immediately since, and the expectation never goes
    negative.
    """
    product_ids = sorted(_union_product_ids(allocations, active_sales))
    if prior_finalization is None:
        remaining_by_product = _remaining_qty_by_product(allocations)
        return [_first_return_row(product_id, remaining_by_product, catalog_names) for product_id in product_ids]
    return _refinalization_rows(product_ids, prior_finalization, active_sales, catalog_names)


def _validate_return_item(item: Any, expected_by_product: dict[str, int]) -> tuple[str, int, str | None]:
    """Validate one reconciliation line against the expected products."""
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each return line must be an object")
    product_id = _require_text(item.get("productId"), "Return line productId")
    if product_id not in expected_by_product:
        raise AppError(ErrorCode.INVALID_INPUT, f"Return line product {product_id} is not expected at finalization")
    actual = _require_non_negative_int(item.get("actualReturnQty"), "Return line actualReturnQty")
    variance = actual - expected_by_product[product_id]
    reason = (
        validate_reason(item.get("reason"), "Return reason")
        if variance != 0
        else validate_optional_note(item.get("reason"))
    )
    return product_id, actual, reason


def _require_exact_coverage(validated: list[tuple[str, int, str | None]], expected_ids: set[str]) -> None:
    """The reconciliation must cover exactly the expected products, no more.

    Duplicates are caught first (the id set shrinks), then missing or extra
    products -- both are INVALID_INPUT: the batch does not match the plan.
    """
    actual_ids = {product_id for product_id, _qty, _reason in validated}
    if len(validated) != len(actual_ids):
        raise AppError(ErrorCode.INVALID_INPUT, "Return reconciliation contains duplicate products")
    if actual_ids != expected_ids:
        raise AppError(ErrorCode.INVALID_INPUT, "Return reconciliation must cover exactly the expected products")


def _finalization_return_line(product_id: str, expected: int, actual: int, reason: str | None) -> dict[str, Any]:
    """One validated FinalizationReturnLine with its variance."""
    return {
        "productId": product_id,
        "expectedReturnQty": expected,
        "actualReturnQty": actual,
        "varianceQty": actual - expected,
        "reason": reason,
    }


def validate_return_reconciliation(raw_returns: Any, expected_returns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate the admin's counted returns against the expected ones.

    The batch must be a 1-to-1 match with the expected products -- no
    missing, no duplicate, no extra lines -- each carrying a non-negative
    true int actual quantity. A line whose variance from the expected
    quantity is non-zero demands its reason; a matching line may carry an
    optional note.
    """
    if not isinstance(raw_returns, list):
        raise AppError(ErrorCode.INVALID_INPUT, "Return reconciliation must be a list")
    expected_by_product = {row["productId"]: row["expectedReturnQty"] for row in expected_returns}
    validated = [_validate_return_item(item, expected_by_product) for item in raw_returns]
    _require_exact_coverage(validated, set(expected_by_product))
    return [
        _finalization_return_line(product_id, expected_by_product[product_id], qty, reason)
        for product_id, qty, reason in validated
    ]


def _later_open_allocations(
    open_allocations: list[dict[str, Any]], finalized_event_id: str, finalized_start_at: str
) -> list[dict[str, Any]]:
    """The other events' OPEN allocations starting at or after finalization."""
    candidates = [
        allocation
        for allocation in open_allocations
        if allocation.get("status") == "OPEN"
        and allocation.get("showAndSellId") != finalized_event_id
        and canonical_utc_iso(allocation["startAt"]) >= finalized_start_at
    ]
    return sorted(
        candidates, key=lambda allocation: (canonical_utc_iso(allocation["startAt"]), allocation["showAndSellId"])
    )


def _overlapping_windows(kept: list[tuple[str, str, int]], start_at: str, end_at: str) -> list[tuple[str, str, int]]:
    """The kept windows that overlap the candidate's half-open window."""
    return [window for window in kept if window[0] < end_at and start_at < window[1]]


def _peak_concurrent_load(windows: list[tuple[str, str, int]]) -> int:
    """Peak concurrent quantity across half-open windows, via a sweep line.

    Each window contributes an END event ``(end, 0, -qty)`` and a START
    event ``(start, 1, +qty)``; the order tag makes END (0) strictly
    precede START (1) at equal instants, so adjacent windows like
    ``[09:00, 12:00)`` and ``[12:00, 15:00)`` never count as overlapping.
    """
    events: list[tuple[str, int, int]] = []
    for start_at, end_at, qty in windows:
        events.append((end_at, 0, -qty))
        events.append((start_at, 1, qty))
    events.sort()
    peak = 0
    running = 0
    for _time, _order, delta in events:
        running += delta
        peak = max(peak, running)
    return peak


def _cap_for_candidate(post_sellable_qty: int, kept: list[tuple[str, str, int]], start_at: str, end_at: str) -> int:
    """The stock an allocation may keep given the concurrent load already kept."""
    peak_other = _peak_concurrent_load(_overlapping_windows(kept, start_at, end_at))
    return max(0, post_sellable_qty - peak_other)


def _reduction_plan(product_id: str, candidate: dict[str, Any], old_qty: int, cap: int) -> dict[str, Any]:
    """The planned row update that trims one over-committed allocation."""
    drop = old_qty - cap
    return {
        "showAndSellId": candidate["showAndSellId"],
        "productId": product_id,
        "newRemainingQty": cap,
        "newReleasedQty": candidate.get("releasedQty", 0) + drop,
        "newStatus": _STATUS_RELEASED if cap == 0 else _STATUS_OPEN,
    }


def _reduction_warning(
    product_id: str, product_name: str, candidate: dict[str, Any], post_sellable_qty: int, old_qty: int, cap: int
) -> dict[str, Any]:
    """The AllocationWarning that explains one automatic reduction."""
    event_id = candidate["showAndSellId"]
    drop = old_qty - cap
    return {
        "code": _REDUCTION_WARNING_CODE,
        "productId": product_id,
        "productName": product_name,
        "showAndSellId": event_id,
        "sellableKernelQty": post_sellable_qty,
        "totalAssignedQty": old_qty,
        "overageQty": drop,
        "message": (
            f"Product {product_name} allocation for event {event_id} is automatically reduced from {old_qty} to {cap}"
        ),
    }


def _record_reduction(
    reductions: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    product_id: str,
    product_name: str,
    candidate: dict[str, Any],
    post_sellable_qty: int,
    old_qty: int,
    cap: int,
) -> None:
    """Append the reduction plan and its AllocationWarning for one candidate."""
    reductions.append(_reduction_plan(product_id, candidate, old_qty, cap))
    warnings.append(_reduction_warning(product_id, product_name, candidate, post_sellable_qty, old_qty, cap))


def _earlier_open_windows(
    open_allocations: list[dict[str, Any]], finalized_event_id: str, finalized_start_at: str
) -> list[tuple[str, str, int]]:
    """Other events' OPEN allocations starting before finalization, as half-open windows."""
    return [
        (canonical_utc_iso(allocation["startAt"]), canonical_utc_iso(allocation["endAt"]), allocation["remainingQty"])
        for allocation in open_allocations
        if allocation.get("status") == _STATUS_OPEN
        and allocation.get("showAndSellId") != finalized_event_id
        and canonical_utc_iso(allocation["startAt"]) < finalized_start_at
    ]


def plan_later_allocation_reductions(
    product_id: str,
    product_name: str,
    post_sellable_qty: int,
    finalized_event_id: str,
    finalized_start_at: str,
    open_allocations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Plan the automatic reductions a finalization forces on later events (SS-SM-05).

    Finalizing an event frees the stock it held; later events' OPEN
    allocations that start at or after the finalized event may have
    over-committed what remains sellable. Non-candidate earlier-start OPEN
    allocations of other events seed the kept concurrent load so their
    windows are subtracted without emitting reductions for them. Walking
    candidates in priority order (earliest start, then event id as the
    tie-break), each allocation is capped at the stock left after the
    CONCURRENT load of the windows kept before it -- sequential windows
    never contend, overlapping ones do. An allocation above its cap is
    reduced to it, releasing the overage; driving it to zero releases the
    whole remainder.
    """
    start_cutoff = canonical_utc_iso(finalized_start_at)
    candidates = _later_open_allocations(open_allocations, finalized_event_id, start_cutoff)
    reductions: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    kept = _earlier_open_windows(open_allocations, finalized_event_id, start_cutoff)
    for candidate in candidates:
        start_at = canonical_utc_iso(candidate["startAt"])
        end_at = canonical_utc_iso(candidate["endAt"])
        old_qty: int = candidate["remainingQty"]
        cap = _cap_for_candidate(post_sellable_qty, kept, start_at, end_at)
        if old_qty > cap:
            _record_reduction(
                reductions, warnings, product_id, product_name, candidate, post_sellable_qty, old_qty, cap
            )
        kept.append((start_at, end_at, min(old_qty, cap)))
    return reductions, warnings


def _active_sales(sales: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The sales that count toward inventory: the non-VOIDED ones."""
    return [sale for sale in sales if sale.get("status") != SALE_STATUS_VOIDED]


def _confirmed_scouts(signups: list[dict[str, Any]]) -> bool:
    """True when at least one signup is ACTIVE with confirmed minutes."""
    return any(
        signup.get("status") == _ACTIVE_SIGNUP_STATUS and signup.get("actualMinutes", 0) > 0 for signup in signups
    )


def _status_blocker(effective_status: str) -> str | None:
    """The blocking reason when the status does not allow finalization."""
    if effective_status in FINALIZE_ALLOWED_STATUSES:
        return None
    return f"Only an ENDED or REOPENED Show & Sell event can be finalized, not {effective_status}"


def _scout_blocker(event: dict[str, Any], signups: list[dict[str, Any]]) -> str | None:
    """The blocking reason when a non-zero pool has no confirmed scouts."""
    if event.get("wholePoolCents", 0) <= 0 or _confirmed_scouts(signups):
        return None
    return "A non-zero whole pool requires at least one confirmed scout"


def _rounding_blocker(unassigned_cents: int) -> str | None:
    """The blocking reason when rounding cents are still unassigned."""
    if unassigned_cents <= 0:
        return None
    return f"{unassigned_cents} unassigned cent(s) remain; assign all rounding cents before finalizing"


def _finalization_blocking_reasons(
    event: dict[str, Any], signups: list[dict[str, Any]], effective_status: str, unassigned_cents: int
) -> list[str]:
    """Every reason this event cannot be finalized yet, in check order."""
    return [
        blocker
        for blocker in (
            _status_blocker(effective_status),
            _scout_blocker(event, signups),
            _rounding_blocker(unassigned_cents),
        )
        if blocker is not None
    ]


def _is_valid_draft_entry(profile_id: str, cents: Any, eligible_profile_ids: Collection[str], remaining: int) -> bool:
    """True when a draft entry names an eligible scout and fits within ``remaining``."""
    return (
        profile_id in eligible_profile_ids
        and not isinstance(cents, bool)
        and isinstance(cents, int)
        and 0 < cents <= remaining
    )


def sanitize_rounding_draft(
    rounding_draft: dict[str, int] | None,
    eligible_profile_ids: Collection[str],
    unassigned_cents: int,
) -> dict[str, int]:
    """Keep only eligible, positive draft entries that fit within ``unassigned_cents``."""
    if not rounding_draft or unassigned_cents <= 0:
        return {}
    sanitized: dict[str, int] = {}
    remaining = unassigned_cents
    for profile_id in sorted(rounding_draft):
        cents = rounding_draft[profile_id]
        if _is_valid_draft_entry(profile_id, cents, eligible_profile_ids, remaining):
            sanitized[profile_id] = cents
            remaining -= cents
    return sanitized


def build_finalization_preview(
    event: dict[str, Any],
    allocations: list[dict[str, Any]],
    signups: list[dict[str, Any]],
    sales: list[dict[str, Any]],
    catalog_names: dict[str, str],
    effective_status: str,
    prior_finalization: dict[str, Any] | None = None,
    rounding_draft: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Assemble the ShowAndSellFinalizationPreview for one event (pure).

    The preview runs the whole payout machinery read-only: the eligible
    scouts and their base shares come from the event's pool and the signup
    rows, the expected cash is what the active sales add up to, and the
    expected returns are computed against the prior finalization when there
    is one. ``canFinalize`` is true exactly when there are no blocking
    reasons: the status allows finalization, a non-zero pool has confirmed
    scouts, and no rounding cents remain after applying the sanitized
    rounding draft.
    """
    active_sales = _active_sales(sales)
    scouts = aggregate_eligible_scouts(signups)
    pool = event.get("wholePoolCents", 0)
    split_method = event.get("splitMethod", SPLIT_EQUAL)
    base_rows, unassigned_cents = compute_base_shares(pool, split_method, scouts)
    valid_draft = sanitize_rounding_draft(rounding_draft, {scout["profileId"] for scout in scouts}, unassigned_cents)
    remaining_unassigned = unassigned_cents - sum(valid_draft.values())
    blocking = _finalization_blocking_reasons(event, signups, effective_status, remaining_unassigned)
    return {
        "showAndSellId": event.get("showAndSellId"),
        "effectiveStatus": effective_status,
        "canFinalize": not blocking,
        "blockingReasons": blocking,
        "wholePoolCents": pool,
        "splitMethod": split_method,
        "eligibleScoutCount": len(scouts),
        "baseShares": base_rows,
        "unassignedCents": unassigned_cents,
        "expectedCashCents": _expected_cash_from_sales(active_sales),
        "expectedReturns": compute_expected_returns(allocations, active_sales, catalog_names, prior_finalization),
        "allocations": allocations,
        "sales": active_sales,
        "priorFinalization": prior_finalization,
    }
