from __future__ import annotations

import copy
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from . import money

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.errors import AppError, ErrorCode
    from src.utils.ids import ensure_slot_id, is_safe_id_part, strip_prefix
    from src.utils.validation import normalize_optional_us_phone
else:  # pragma: no cover
    try:
        from utils.errors import AppError, ErrorCode
        from utils.ids import ensure_slot_id, is_safe_id_part, strip_prefix
        from utils.validation import normalize_optional_us_phone
    except ModuleNotFoundError:
        from ..utils.errors import AppError, ErrorCode
        from ..utils.ids import ensure_slot_id, is_safe_id_part, strip_prefix
        from ..utils.validation import normalize_optional_us_phone

SPLIT_METHODS: tuple[str, ...] = ("EQUAL", "TIME_WORKED")
WE_OWE_FULFILLMENT_SOURCES: tuple[str, ...] = ("KERNEL_STOCK", "EXTERNAL_COUNCIL")
BUILTIN_CASH_METHOD_CODE = "builtin:cash"
BUILTIN_CHECK_METHOD_CODE = "builtin:check"
BUILTIN_OTHER_METHOD_CODE = "builtin:other"

_BUILTIN_METHOD_NAMES: dict[str, str] = {
    BUILTIN_CASH_METHOD_CODE: "Cash",
    BUILTIN_CHECK_METHOD_CODE: "Check",
    BUILTIN_OTHER_METHOD_CODE: "Other",
}
_TERMINAL_OR_EXPLICIT_STATUSES: frozenset[str] = frozenset({"FINALIZED", "REOPENED", "CANCELLED"})
_CLOCK_DRIVEN_STATUSES: frozenset[str] = frozenset({"SCHEDULED", "ACTIVE", "ENDED"})
SALE_ALLOWED_STATUSES: frozenset[str] = frozenset({"ACTIVE", "ENDED", "REOPENED"})
WORK_ALLOWED_STATUSES: frozenset[str] = frozenset({"ACTIVE", "ENDED", "REOPENED"})

MAX_SLOTS_PER_EVENT = 20
MIN_SLOTS_PER_EVENT = 1
MAX_SLOT_CAPACITY = 100
MAX_SLOT_LABEL_LENGTH = 100
MAX_SALE_LINE_ITEMS = 15
MAX_SALE_PRIOR_REVISIONS = 20
MAX_LOCATION_NAME_LENGTH = 200
MAX_ADDRESS_LENGTH = 500
MAX_OTHER_DETAILS_LENGTH = 250
MAX_BUYER_NAME_LENGTH = 200
MAX_BUYER_EMAIL_LENGTH = 254
MAX_REASON_LENGTH = 500
MAX_SALE_QTY = 100_000
MAX_EVENT_PRODUCTS = 25

_ALLOWED_SALE_LINE_KEYS: frozenset[str] = frozenset({"lineItemId", "productId", "immediateQty", "weOweQty"})

FORBIDDEN_SALE_PRICE_FIELDS: frozenset[str] = frozenset(
    {
        "price",
        "pricePerUnit",
        "priceCents",
        "pricePerUnitCents",
        "subtotal",
        "subtotalCents",
        "totalAmount",
        "totalAmountCents",
        "unitPriceCents",
        "unitPriceCentsSnapshot",
        "totalCents",
    }
)


@dataclass(frozen=True)
class SlotSpec:
    slot_id: str
    label: str
    start_at: str
    end_at: str
    capacity: int
    active_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "slotId": self.slot_id,
            "label": self.label,
            "startAt": self.start_at,
            "endAt": self.end_at,
            "capacity": self.capacity,
            "activeCount": self.active_count,
        }


@dataclass(frozen=True)
class EventCreateInput:
    location_name: str
    address: str | None
    start_at: str
    end_at: str
    split_method: str
    we_owe_enabled: bool
    product_ids: tuple[str, ...]
    slots: tuple[SlotSpec, ...]


@dataclass(frozen=True)
class PaymentMethodSnapshot:
    method_code: str
    display_name: str
    other_details: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "methodCode": self.method_code,
            "displayName": self.display_name,
        }
        if self.other_details is not None:
            result["otherDetails"] = self.other_details
        return result


@dataclass(frozen=True)
class PricedSaleLine:
    line_item_id: str
    product_id: str
    product_name_snapshot: str
    unit_price_cents_snapshot: int
    immediate_qty: int
    we_owe_qty: int
    subtotal_cents: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "lineItemId": self.line_item_id,
            "productId": self.product_id,
            "productNameSnapshot": self.product_name_snapshot,
            "unitPriceCentsSnapshot": self.unit_price_cents_snapshot,
            "immediateQty": self.immediate_qty,
            "weOweQty": self.we_owe_qty,
            "subtotalCents": self.subtotal_cents,
        }


@dataclass(frozen=True)
class PricedSale:
    sale_at: str
    payment_method_snapshot: PaymentMethodSnapshot
    line_items: tuple[PricedSaleLine, ...]
    total_cents: int
    buyer_name: str | None
    buyer_phone: str | None
    buyer_email: str | None
    has_we_owe: bool


@dataclass(frozen=True)
class WeOweTransitionPlan:
    action: str
    qty: int
    source: str | None
    fulfilled_qty: int
    cancelled_qty: int
    remaining_qty: int
    reserved_qty: int
    status: str
    close_reason: str | None
    kernel_physical_delta: int
    sold_in_possession_delta: int
    next_version: int


@dataclass(frozen=True)
class CashReconciliation:
    calculated_expected_cash_cents: int
    manual_adjustment_cents: int
    adjustment_reason: str | None
    adjusted_expected_cash_cents: int
    actual_cash_cents: int
    discrepancy_cents: int
    discrepancy_explanation: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "calculatedExpectedCashCents": self.calculated_expected_cash_cents,
            "manualAdjustmentCents": self.manual_adjustment_cents,
            "adjustmentReason": self.adjustment_reason,
            "adjustedExpectedCashCents": self.adjusted_expected_cash_cents,
            "actualCashCents": self.actual_cash_cents,
            "discrepancyCents": self.discrepancy_cents,
            "discrepancyExplanation": self.discrepancy_explanation,
        }


@dataclass(frozen=True)
class EventSplitPreview:
    whole_pool_cents: int
    split_method: str
    total_worked_minutes: int
    eligible_scout_ids: tuple[str, ...]
    base_shares_by_profile: dict[str, int]
    unassigned_cents: int
    final_shares_by_profile: dict[str, int]


@dataclass(frozen=True)
class FinalizationStockDelta:
    product_id: str
    allocated_qty: int
    immediate_sold_qty: int
    expected_return_qty: int
    actual_return_qty: int
    variance_qty: int
    balance_delta: int

    def to_return_line(self, product_name: str = "") -> dict[str, Any]:
        return {
            "productId": self.product_id,
            "productName": product_name or self.product_id,
            "allocatedQty": self.allocated_qty,
            "immediateSoldQty": self.immediate_sold_qty,
            "expectedReturnQty": self.expected_return_qty,
            "actualReturnQty": self.actual_return_qty,
            "varianceQty": self.variance_qty,
            "balanceDelta": self.balance_delta,
        }


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _require_mapping(raw: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a JSON object")
    return raw


def _require_strict_int(raw: Any, label: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")
    return raw


def _require_int_in_range(raw: Any, label: str, *, minimum: int, maximum: int) -> int:
    value = _require_strict_int(raw, label)
    if not minimum <= value <= maximum:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be between {minimum} and {maximum}")
    return value


def _require_bool(raw: Any, label: str) -> bool:
    if not isinstance(raw, bool):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a boolean")
    return raw


def _require_bounded_text(raw: Any, label: str, max_length: int) -> str:
    if not isinstance(raw, str) or _has_control_chars(raw):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a valid string")
    cleaned = raw.strip()
    if not 1 <= len(cleaned) <= max_length:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be between 1 and {max_length} characters")
    return cleaned


def _require_optional_text_str(raw: Any, label: str) -> str:
    if not isinstance(raw, str) or _has_control_chars(raw):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a valid string")
    return raw.strip()


def _optional_bounded_text(raw: Any, label: str, max_length: int) -> str | None:
    if raw is None:
        return None
    cleaned = _require_optional_text_str(raw, label)
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be at most {max_length} characters")
    return cleaned


def _require_split_method(raw: Any) -> str:
    if not isinstance(raw, str) or raw not in SPLIT_METHODS:
        raise AppError(ErrorCode.INVALID_INPUT, "splitMethod must be EQUAL or TIME_WORKED")
    return raw


def _parse_iso_datetime_str(cleaned: str, label: str) -> datetime:
    normalized = f"{cleaned[:-1]}+00:00" if cleaned.endswith("Z") else cleaned
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a valid ISO-8601 UTC timestamp") from None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def parse_iso_utc(raw: Any, label: str = "timestamp") -> datetime:
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a valid ISO-8601 UTC timestamp")
    cleaned = raw.strip()
    if "T" not in cleaned:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a valid ISO-8601 UTC timestamp")
    return _parse_iso_datetime_str(cleaned, label)


def format_iso_utc(dt: datetime) -> str:
    utc_dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    if utc_dt.microsecond:
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _to_utc_dt(value: datetime | str, label: str) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return parse_iso_utc(value, label)


def _require_interval(
    start: datetime | str,
    end: datetime | str,
    *,
    start_label: str = "startAt",
    end_label: str = "endAt",
) -> tuple[datetime, datetime]:
    start_dt = _to_utc_dt(start, start_label)
    end_dt = _to_utc_dt(end, end_label)
    if end_dt <= start_dt:
        raise AppError(ErrorCode.INVALID_INPUT, f"{end_label} must be after {start_label}")
    return start_dt, end_dt


def intervals_overlap(
    start_a: datetime | str,
    end_a: datetime | str,
    start_b: datetime | str,
    end_b: datetime | str,
) -> bool:
    sa, ea = _require_interval(start_a, end_a, start_label="startA", end_label="endA")
    sb, eb = _require_interval(start_b, end_b, start_label="startB", end_label="endB")
    return sa < eb and sb < ea


def _resolve_clock_status(stored_status: str, start_dt: datetime, end_dt: datetime, now_dt: datetime) -> str:
    if now_dt >= end_dt:
        return "ENDED"
    if stored_status == "SCHEDULED" and now_dt >= start_dt:
        return "ACTIVE"
    return stored_status


def resolve_effective_event_status(
    stored_status: str,
    start_at: datetime | str,
    end_at: datetime | str,
    now: datetime | str,
) -> str:
    if stored_status in _TERMINAL_OR_EXPLICIT_STATUSES:
        return stored_status
    if stored_status not in _CLOCK_DRIVEN_STATUSES:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid event status")
    start_dt, end_dt = _require_interval(start_at, end_at)
    return _resolve_clock_status(stored_status, start_dt, end_dt, _to_utc_dt(now, "now"))


def _append_unique_product_id(
    entry: Any,
    valid_product_ids: Collection[str] | None,
    seen: set[str],
    cleaned_ids: list[str],
) -> None:
    pid = _require_bounded_text(entry, "productId", 128)
    if valid_product_ids is not None and pid not in valid_product_ids:
        raise AppError(ErrorCode.INVALID_INPUT, f"Unknown productId: {pid}")
    if pid in seen:
        raise AppError(ErrorCode.INVALID_INPUT, f"Duplicate productId: {pid}")
    seen.add(pid)
    cleaned_ids.append(pid)


def _validate_product_id_list(
    raw: Any,
    valid_product_ids: Collection[str] | None,
) -> tuple[str, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise AppError(ErrorCode.INVALID_INPUT, "productIds must be a list")
    if not 1 <= len(raw) <= MAX_EVENT_PRODUCTS:
        raise AppError(ErrorCode.INVALID_INPUT, f"productIds must contain 1 to {MAX_EVENT_PRODUCTS} items")
    seen: set[str] = set()
    cleaned_ids: list[str] = []
    for entry in raw:
        _append_unique_product_id(entry, valid_product_ids, seen, cleaned_ids)
    return tuple(cleaned_ids)


def _normalize_slot_id(raw: Any) -> str:
    if not isinstance(raw, str):
        raise AppError(ErrorCode.INVALID_INPUT, "slotId is invalid")
    normalized = ensure_slot_id(raw.strip())
    if not normalized or not is_safe_id_part(strip_prefix(normalized)):
        raise AppError(ErrorCode.INVALID_INPUT, "slotId is invalid")
    return normalized


def _extract_existing_active_counts(existing_slots: Sequence[Mapping[str, Any]] | None) -> dict[str, int]:
    if not existing_slots:
        return {}
    counts: dict[str, int] = {}
    for entry in existing_slots:
        slot_id = _normalize_slot_id(entry.get("slotId"))
        counts[slot_id] = max(0, money.parse_stored_cents(entry.get("activeCount")))
    return counts


def _check_deleted_active_slots(existing_counts: Mapping[str, int], kept_ids: set[str]) -> None:
    for slot_id, active_count in existing_counts.items():
        if slot_id not in kept_ids and active_count > 0:
            raise AppError(
                ErrorCode.CONFLICT,
                "Cannot delete a slot with active signups",
                details={"subcode": "SLOT_HAS_ACTIVE_SIGNUPS", "slotId": slot_id},
            )


def _validate_single_slot(
    raw: Any,
    event_start_dt: datetime,
    event_end_dt: datetime,
    existing_counts: Mapping[str, int],
) -> SlotSpec:
    data = _require_mapping(raw, "Slot")
    slot_id = _normalize_slot_id(data.get("slotId"))
    label = _require_bounded_text(data.get("label"), "slot label", MAX_SLOT_LABEL_LENGTH)
    start_dt, end_dt = _require_interval(
        data.get("startAt", ""),
        data.get("endAt", ""),
        start_label="slot startAt",
        end_label="slot endAt",
    )
    if start_dt < event_start_dt or end_dt > event_end_dt:
        raise AppError(ErrorCode.INVALID_INPUT, "Slot window must fall within the event window")
    capacity = _require_int_in_range(data.get("capacity"), "capacity", minimum=1, maximum=MAX_SLOT_CAPACITY)
    active_count = existing_counts.get(slot_id, 0)
    if capacity < active_count:
        raise AppError(
            ErrorCode.CONFLICT,
            "Slot capacity cannot be less than active signups",
            details={"subcode": "CAPACITY_BELOW_ACTIVE_COUNT", "slotId": slot_id},
        )
    return SlotSpec(
        slot_id=slot_id,
        label=label,
        start_at=format_iso_utc(start_dt),
        end_at=format_iso_utc(end_dt),
        capacity=capacity,
        active_count=active_count,
    )


def _collect_validated_slots(
    slots: Sequence[Any],
    event_start_dt: datetime,
    event_end_dt: datetime,
    existing_counts: Mapping[str, int],
) -> tuple[tuple[SlotSpec, ...], set[str]]:
    seen_ids: set[str] = set()
    validated: list[SlotSpec] = []
    for raw_slot in slots:
        spec = _validate_single_slot(raw_slot, event_start_dt, event_end_dt, existing_counts)
        if spec.slot_id in seen_ids:
            raise AppError(ErrorCode.INVALID_INPUT, f"Duplicate slotId: {spec.slot_id}")
        seen_ids.add(spec.slot_id)
        validated.append(spec)
    return tuple(validated), seen_ids


def validate_slots(
    slots: Any,
    event_start_at: datetime | str,
    event_end_at: datetime | str,
    existing_slots: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[SlotSpec, ...]:
    event_start_dt, event_end_dt = _require_interval(event_start_at, event_end_at)
    if not isinstance(slots, Sequence) or isinstance(slots, (str, bytes)):
        raise AppError(ErrorCode.INVALID_INPUT, "slots must be a list")
    if not MIN_SLOTS_PER_EVENT <= len(slots) <= MAX_SLOTS_PER_EVENT:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"slots must contain between {MIN_SLOTS_PER_EVENT} and {MAX_SLOTS_PER_EVENT} items",
        )
    existing_counts = _extract_existing_active_counts(existing_slots)
    validated, seen_ids = _collect_validated_slots(slots, event_start_dt, event_end_dt, existing_counts)
    _check_deleted_active_slots(existing_counts, seen_ids)
    return validated


def validate_event_create(
    payload: Mapping[str, Any],
    *,
    default_split_method: str = "EQUAL",
    valid_product_ids: Collection[str] | None = None,
) -> EventCreateInput:
    data = _require_mapping(payload, "Event create payload")
    location_name = _require_bounded_text(data.get("locationName"), "locationName", MAX_LOCATION_NAME_LENGTH)
    address = _optional_bounded_text(data.get("address"), "address", MAX_ADDRESS_LENGTH)
    start_dt, end_dt = _require_interval(data.get("startAt", ""), data.get("endAt", ""))
    raw_split = data.get("splitMethod")
    split_method = _require_split_method(default_split_method if raw_split is None else raw_split)
    raw_we_owe = data.get("weOweEnabled")
    we_owe_enabled = False if raw_we_owe is None else _require_bool(raw_we_owe, "weOweEnabled")
    product_ids = _validate_product_id_list(data.get("productIds"), valid_product_ids)
    slots = validate_slots(data.get("slots"), start_dt, end_dt)
    return EventCreateInput(
        location_name=location_name,
        address=address,
        start_at=format_iso_utc(start_dt),
        end_at=format_iso_utc(end_dt),
        split_method=split_method,
        we_owe_enabled=we_owe_enabled,
        product_ids=product_ids,
        slots=slots,
    )


def _apply_we_owe_patch(updates: dict[str, Any], raw_value: Any, *, has_we_owe_usage: bool) -> None:
    enabled = _require_bool(raw_value, "weOweEnabled")
    if not enabled and has_we_owe_usage:
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot disable We Owe while sales or obligations use it",
            details={"subcode": "WE_OWE_IN_USE"},
        )
    updates["weOweEnabled"] = enabled


def _apply_patch_fields(
    data: Mapping[str, Any],
    *,
    valid_product_ids: Collection[str] | None,
    has_we_owe_usage: bool,
) -> dict[str, Any]:
    validators: dict[str, Callable[[Any], Any]] = {
        "locationName": lambda value: _require_bounded_text(value, "locationName", MAX_LOCATION_NAME_LENGTH),
        "address": lambda value: _optional_bounded_text(value, "address", MAX_ADDRESS_LENGTH),
        "splitMethod": _require_split_method,
        "productIds": lambda value: list(_validate_product_id_list(value, valid_product_ids)),
    }
    updates: dict[str, Any] = {key: validator(data[key]) for key, validator in validators.items() if key in data}
    if "weOweEnabled" in data:
        _apply_we_owe_patch(updates, data["weOweEnabled"], has_we_owe_usage=has_we_owe_usage)
    return updates


def validate_event_patch(
    payload: Mapping[str, Any],
    *,
    valid_product_ids: Collection[str] | None = None,
    has_we_owe_usage: bool = False,
) -> dict[str, Any]:
    data = _require_mapping(payload, "Event patch payload")
    if "startAt" in data or "endAt" in data:
        raise AppError(ErrorCode.INVALID_INPUT, "Event startAt and endAt are immutable")
    updates = _apply_patch_fields(data, valid_product_ids=valid_product_ids, has_we_owe_usage=has_we_owe_usage)
    if not updates:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one event field must be provided")
    return updates


def validate_event_cancel(
    stored_status: str,
    start_at: datetime | str,
    now: datetime | str,
    reason: Any,
) -> str:
    if stored_status != "SCHEDULED":
        raise AppError(
            ErrorCode.CONFLICT,
            "Only SCHEDULED events can be cancelled",
            details={"subcode": "EVENT_NOT_CANCELLABLE"},
        )
    start_dt = _to_utc_dt(start_at, "startAt")
    now_dt = _to_utc_dt(now, "now")
    if now_dt >= start_dt:
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot cancel an event once it has started",
            details={"subcode": "EVENT_ALREADY_STARTED"},
        )
    return _require_bounded_text(reason, "reason", MAX_REASON_LENGTH)


def validate_work_minutes(
    actual_minutes: Any,
    slot_start_at: datetime | str,
    slot_end_at: datetime | str,
    effective_status: str,
) -> int:
    if effective_status not in WORK_ALLOWED_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            "Work minutes cannot be edited in the current event status",
            details={"subcode": "EVENT_STATUS_DISALLOWS_WORK"},
        )
    start_dt, end_dt = _require_interval(slot_start_at, slot_end_at, start_label="slot startAt", end_label="slot endAt")
    max_minutes = int((end_dt - start_dt).total_seconds() // 60)
    return _require_int_in_range(actual_minutes, "actualMinutes", minimum=0, maximum=max_minutes)


def _reject_forbidden_price_fields(mapping: Mapping[str, Any], label: str) -> None:
    forbidden = sorted(key for key in mapping if key in FORBIDDEN_SALE_PRICE_FIELDS)
    if forbidden:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Client-supplied price fields are forbidden in {label}: {', '.join(forbidden)}",
        )


def _is_valid_email_shape(cleaned: str) -> bool:
    if " " in cleaned or cleaned.count("@") != 1:
        return False
    local, domain = cleaned.split("@", 1)
    return bool(local) and bool(domain) and "." in domain


def _validate_optional_email(raw: Any) -> str | None:
    cleaned = _optional_bounded_text(raw, "buyerEmail", MAX_BUYER_EMAIL_LENGTH)
    if cleaned is None:
        return None
    if not _is_valid_email_shape(cleaned):
        raise AppError(ErrorCode.INVALID_INPUT, "buyerEmail must be a valid email address")
    return cleaned


def _validate_buyer_info(data: Mapping[str, Any], *, has_we_owe: bool) -> tuple[str | None, str | None, str | None]:
    if has_we_owe:
        buyer_name: str | None = _require_bounded_text(data.get("buyerName"), "buyerName", MAX_BUYER_NAME_LENGTH)
    else:
        buyer_name = _optional_bounded_text(data.get("buyerName"), "buyerName", MAX_BUYER_NAME_LENGTH)
    buyer_phone = normalize_optional_us_phone(data.get("buyerPhone"), type_error="buyerPhone must be a string")
    buyer_email = _validate_optional_email(data.get("buyerEmail"))
    return buyer_name, buyer_phone, buyer_email


def _find_custom_payment_method(
    method_code: str,
    unit_payment_methods: Sequence[Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    for entry in unit_payment_methods:
        if entry.get("paymentMethodId") == method_code:
            return entry
    return None


def _require_active_method_name(entry: Mapping[str, Any] | None, method_code: str) -> str:
    if entry is None:
        raise AppError(ErrorCode.INVALID_INPUT, "Unknown payment method")
    if entry.get("isActive", True) is False:
        raise AppError(
            ErrorCode.CONFLICT,
            "Selected payment method is inactive",
            details={"subcode": "PAYMENT_METHOD_INACTIVE"},
        )
    return str(entry.get("displayName") or method_code)


def _resolve_custom_payment_method(
    method_code: str,
    unit_payment_methods: Sequence[Mapping[str, Any]],
    existing_snapshot: Mapping[str, Any] | None,
) -> str:
    if existing_snapshot and existing_snapshot.get("methodCode") == method_code:
        return str(existing_snapshot.get("displayName") or method_code)
    return _require_active_method_name(_find_custom_payment_method(method_code, unit_payment_methods), method_code)


def _existing_payment_snapshot(existing_sale: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    raw = existing_sale.get("paymentMethodSnapshot") if isinstance(existing_sale, Mapping) else None
    return raw if isinstance(raw, Mapping) else None


def _resolve_other_details(method_code: str, data: Mapping[str, Any]) -> str | None:
    if method_code != BUILTIN_OTHER_METHOD_CODE:
        return None
    return _require_bounded_text(data.get("otherDetails"), "otherDetails", MAX_OTHER_DETAILS_LENGTH)


def _resolve_payment_method(
    data: Mapping[str, Any],
    unit_payment_methods: Sequence[Mapping[str, Any]],
    existing_sale: Mapping[str, Any] | None,
) -> PaymentMethodSnapshot:
    raw_code = data.get("paymentMethodId") if "paymentMethodId" in data else data.get("methodCode")
    method_code = _require_bounded_text(raw_code, "paymentMethodId", 128)
    builtin_name = _BUILTIN_METHOD_NAMES.get(method_code)
    display_name = (
        builtin_name
        if builtin_name is not None
        else _resolve_custom_payment_method(
            method_code, unit_payment_methods, _existing_payment_snapshot(existing_sale)
        )
    )
    return PaymentMethodSnapshot(
        method_code=method_code,
        display_name=display_name,
        other_details=_resolve_other_details(method_code, data),
    )


def _validate_line_quantities(line: Mapping[str, Any], *, we_owe_enabled: bool) -> tuple[int, int]:
    immediate_qty = _require_int_in_range(line.get("immediateQty", 0), "immediateQty", minimum=0, maximum=MAX_SALE_QTY)
    we_owe_qty = _require_int_in_range(line.get("weOweQty", 0), "weOweQty", minimum=0, maximum=MAX_SALE_QTY)
    if immediate_qty + we_owe_qty <= 0:
        raise AppError(ErrorCode.INVALID_INPUT, "Each sale line must have immediateQty + weOweQty > 0")
    if we_owe_qty > 0 and not we_owe_enabled:
        raise AppError(
            ErrorCode.CONFLICT,
            "We Owe is disabled for this event",
            details={"subcode": "WE_OWE_DISABLED"},
        )
    return immediate_qty, we_owe_qty


def _resolve_line_item_id(raw_line_id: Any, idx: int, line_id_factory: Callable[[int], str] | None) -> str:
    if raw_line_id is not None:
        return _require_bounded_text(raw_line_id, "lineItemId", 128)
    return line_id_factory(idx) if line_id_factory is not None else f"line-{idx + 1}"


def _reject_unknown_sale_line_keys(line: Mapping[str, Any]) -> None:
    unknown = sorted(key for key in line if key not in _ALLOWED_SALE_LINE_KEYS)
    if unknown:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Unsupported fields in sale line item: {', '.join(unknown)}",
        )


def _price_single_sale_line(
    raw_line: Any,
    idx: int,
    *,
    catalog_products: Mapping[str, Mapping[str, Any]],
    allowed_product_ids: Collection[str] | None,
    we_owe_enabled: bool,
    line_id_factory: Callable[[int], str] | None,
) -> PricedSaleLine:
    line = _require_mapping(raw_line, "Sale line item")
    _reject_forbidden_price_fields(line, "sale line item")
    _reject_unknown_sale_line_keys(line)
    product_id = _require_bounded_text(line.get("productId"), "productId", 128)
    product = catalog_products.get(product_id)
    if product is None or (allowed_product_ids is not None and product_id not in allowed_product_ids):
        raise AppError(ErrorCode.INVALID_INPUT, f"Unknown productId: {product_id}")
    immediate_qty, we_owe_qty = _validate_line_quantities(line, we_owe_enabled=we_owe_enabled)
    unit_price_cents = money.parse_stored_cents(product.get("priceCents"))
    subtotal_cents = money.compute_line_subtotal_cents(unit_price_cents, immediate_qty + we_owe_qty)
    return PricedSaleLine(
        line_item_id=_resolve_line_item_id(line.get("lineItemId"), idx, line_id_factory),
        product_id=product_id,
        product_name_snapshot=str(product.get("productName") or product_id),
        unit_price_cents_snapshot=unit_price_cents,
        immediate_qty=immediate_qty,
        we_owe_qty=we_owe_qty,
        subtotal_cents=subtotal_cents,
    )


def _check_we_owe_fulfillment_floor(
    priced_lines: Sequence[PricedSaleLine],
    fulfilled_we_owe_by_line: Mapping[str, int] | None,
) -> None:
    if not fulfilled_we_owe_by_line:
        return
    new_we_owe = {line.line_item_id: line.we_owe_qty for line in priced_lines}
    for line_item_id, fulfilled_qty in fulfilled_we_owe_by_line.items():
        if new_we_owe.get(line_item_id, 0) < fulfilled_qty:
            raise AppError(
                ErrorCode.CONFLICT,
                "Cannot reduce We Owe quantity below already fulfilled quantity",
                details={"subcode": "WE_OWE_BELOW_FULFILLED", "lineItemId": line_item_id},
            )


def _sum_immediate_by_product(priced_lines: Sequence[PricedSaleLine]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for line in priced_lines:
        totals[line.product_id] = totals.get(line.product_id, 0) + line.immediate_qty
    return totals


def _check_immediate_allocation_cap(
    priced_lines: Sequence[PricedSaleLine],
    *,
    we_owe_enabled: bool,
    remaining_allocations: Mapping[str, int] | None,
) -> None:
    if we_owe_enabled or remaining_allocations is None:
        return
    for product_id, requested in _sum_immediate_by_product(priced_lines).items():
        available = max(0, money.parse_stored_cents(remaining_allocations.get(product_id, 0)))
        if requested > available:
            raise AppError(
                ErrorCode.CONFLICT,
                "Sale quantity exceeds remaining event allocation while We Owe is disabled",
                details={"subcode": "EXCEEDS_REMAINING_ALLOCATION", "productId": product_id},
            )


def _append_unique_sale_line(
    line: PricedSaleLine, seen_ids: set[str], seen_products: set[str], priced: list[PricedSaleLine]
) -> None:
    if line.line_item_id in seen_ids:
        raise AppError(ErrorCode.INVALID_INPUT, f"Duplicate lineItemId: {line.line_item_id}")
    if line.product_id in seen_products:
        raise AppError(ErrorCode.INVALID_INPUT, f"Duplicate productId: {line.product_id}")
    seen_ids.add(line.line_item_id)
    seen_products.add(line.product_id)
    priced.append(line)


def _validate_sale_lines(
    raw_lines: Any,
    *,
    catalog_products: Mapping[str, Mapping[str, Any]],
    allowed_product_ids: Collection[str] | None,
    we_owe_enabled: bool,
    line_id_factory: Callable[[int], str] | None,
) -> tuple[PricedSaleLine, ...]:
    if not isinstance(raw_lines, Sequence) or isinstance(raw_lines, (str, bytes)):
        raise AppError(ErrorCode.INVALID_INPUT, "lineItems must be a list")
    if not 1 <= len(raw_lines) <= MAX_SALE_LINE_ITEMS:
        raise AppError(ErrorCode.INVALID_INPUT, f"lineItems must contain 1 to {MAX_SALE_LINE_ITEMS} items")
    seen_ids: set[str] = set()
    seen_products: set[str] = set()
    priced: list[PricedSaleLine] = []
    for idx, raw_line in enumerate(raw_lines):
        line = _price_single_sale_line(
            raw_line,
            idx,
            catalog_products=catalog_products,
            allowed_product_ids=allowed_product_ids,
            we_owe_enabled=we_owe_enabled,
            line_id_factory=line_id_factory,
        )
        _append_unique_sale_line(line, seen_ids, seen_products, priced)
    return tuple(priced)


def validate_and_price_sale(
    payload: Mapping[str, Any],
    *,
    effective_status: str,
    event_start_at: datetime | str,
    event_end_at: datetime | str,
    we_owe_enabled: bool,
    catalog_products: Mapping[str, Mapping[str, Any]],
    unit_payment_methods: Sequence[Mapping[str, Any]],
    allowed_product_ids: Collection[str] | None = None,
    remaining_allocations: Mapping[str, int] | None = None,
    existing_sale: Mapping[str, Any] | None = None,
    fulfilled_we_owe_by_line: Mapping[str, int] | None = None,
    line_id_factory: Callable[[int], str] | None = None,
) -> PricedSale:
    if effective_status not in SALE_ALLOWED_STATUSES:
        raise AppError(
            ErrorCode.CONFLICT,
            "Sales cannot be recorded or edited in the current event status",
            details={"subcode": "EVENT_STATUS_DISALLOWS_SALE"},
        )
    data = _require_mapping(payload, "Sale payload")
    _reject_forbidden_price_fields(data, "sale body")
    event_start_dt, event_end_dt = _require_interval(event_start_at, event_end_at)
    sale_dt = parse_iso_utc(data.get("saleAt"), "saleAt")
    if not event_start_dt <= sale_dt <= event_end_dt:
        raise AppError(ErrorCode.INVALID_INPUT, "saleAt must fall within the event window")
    priced_lines = _validate_sale_lines(
        data.get("lineItems"),
        catalog_products=catalog_products,
        allowed_product_ids=allowed_product_ids,
        we_owe_enabled=we_owe_enabled,
        line_id_factory=line_id_factory,
    )
    _check_we_owe_fulfillment_floor(priced_lines, fulfilled_we_owe_by_line)
    _check_immediate_allocation_cap(
        priced_lines,
        we_owe_enabled=we_owe_enabled,
        remaining_allocations=remaining_allocations,
    )
    has_we_owe = any(line.we_owe_qty > 0 for line in priced_lines)
    payment_snapshot = _resolve_payment_method(data, unit_payment_methods, existing_sale)
    buyer_name, buyer_phone, buyer_email = _validate_buyer_info(data, has_we_owe=has_we_owe)
    return PricedSale(
        sale_at=format_iso_utc(sale_dt),
        payment_method_snapshot=payment_snapshot,
        line_items=priced_lines,
        total_cents=sum(line.subtotal_cents for line in priced_lines),
        buyer_name=buyer_name,
        buyer_phone=buyer_phone,
        buyer_email=buyer_email,
        has_we_owe=has_we_owe,
    )


def _open_we_owe_state(obligation: Mapping[str, Any]) -> tuple[int, int, int, int, int]:
    if obligation.get("status") != "OPEN":
        raise AppError(
            ErrorCode.CONFLICT,
            "We Owe obligation is already closed",
            details={"subcode": "WE_OWE_CLOSED"},
        )
    return (
        money.parse_stored_cents(obligation.get("fulfilledQty")),
        money.parse_stored_cents(obligation.get("cancelledQty")),
        money.parse_stored_cents(obligation.get("remainingQty")),
        money.parse_stored_cents(obligation.get("reservedQty")),
        money.parse_stored_cents(obligation.get("version")),
    )


def _require_positive_we_owe_qty(qty: Any) -> int:
    return _require_int_in_range(qty, "qty", minimum=1, maximum=MAX_SALE_QTY)


def _close_state(fulfilled_qty: int, remaining_qty: int, reserved_qty: int) -> tuple[str, str | None]:
    if remaining_qty == 0 and reserved_qty == 0:
        return "CLOSED", ("FULFILLED" if fulfilled_qty > 0 else "CANCELLED")
    return "OPEN", None


def plan_we_owe_reserve(
    obligation: Mapping[str, Any],
    qty: int,
    sellable_kernel_qty: int,
) -> WeOweTransitionPlan:
    fulfilled, cancelled, remaining, reserved, version = _open_we_owe_state(obligation)
    requested = _require_positive_we_owe_qty(qty)
    sellable = _require_strict_int(sellable_kernel_qty, "sellableKernelQty")
    if requested > remaining - reserved:
        raise AppError(
            ErrorCode.CONFLICT,
            "Reserve quantity exceeds uncovered We Owe quantity",
            details={"subcode": "EXCEEDS_UNCOVERED_WE_OWE"},
        )
    if requested > sellable:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient sellable Kernel stock",
            details={"subcode": "INSUFFICIENT_SELLABLE_STOCK"},
        )
    return WeOweTransitionPlan(
        action="RESERVE",
        qty=requested,
        source=None,
        fulfilled_qty=fulfilled,
        cancelled_qty=cancelled,
        remaining_qty=remaining,
        reserved_qty=reserved + requested,
        status="OPEN",
        close_reason=None,
        kernel_physical_delta=0,
        sold_in_possession_delta=requested,
        next_version=version + 1,
    )


def plan_we_owe_release(obligation: Mapping[str, Any], qty: int) -> WeOweTransitionPlan:
    fulfilled, cancelled, remaining, reserved, version = _open_we_owe_state(obligation)
    requested = _require_positive_we_owe_qty(qty)
    if requested > reserved:
        raise AppError(
            ErrorCode.CONFLICT,
            "Release quantity exceeds reserved We Owe quantity",
            details={"subcode": "EXCEEDS_RESERVED_WE_OWE"},
        )
    return WeOweTransitionPlan(
        action="RELEASE",
        qty=requested,
        source=None,
        fulfilled_qty=fulfilled,
        cancelled_qty=cancelled,
        remaining_qty=remaining,
        reserved_qty=reserved - requested,
        status="OPEN",
        close_reason=None,
        kernel_physical_delta=0,
        sold_in_possession_delta=-requested,
        next_version=version + 1,
    )


def _fulfill_we_owe_kernel(
    requested: int,
    fulfilled: int,
    cancelled: int,
    remaining: int,
    reserved: int,
    version: int,
) -> WeOweTransitionPlan:
    if requested > reserved or requested > remaining:
        raise AppError(
            ErrorCode.CONFLICT,
            "Kernel Stock fulfillment requires reserved We Owe stock",
            details={"subcode": "INSUFFICIENT_RESERVED_WE_OWE"},
        )
    new_fulfilled = fulfilled + requested
    new_remaining = remaining - requested
    new_reserved = reserved - requested
    status, close_reason = _close_state(new_fulfilled, new_remaining, new_reserved)
    return WeOweTransitionPlan(
        action="FULFILL",
        qty=requested,
        source="KERNEL_STOCK",
        fulfilled_qty=new_fulfilled,
        cancelled_qty=cancelled,
        remaining_qty=new_remaining,
        reserved_qty=new_reserved,
        status=status,
        close_reason=close_reason,
        kernel_physical_delta=-requested,
        sold_in_possession_delta=-requested,
        next_version=version + 1,
    )


def _fulfill_we_owe_external(
    requested: int,
    fulfilled: int,
    cancelled: int,
    remaining: int,
    reserved: int,
    version: int,
) -> WeOweTransitionPlan:
    if requested > remaining - reserved:
        raise AppError(
            ErrorCode.CONFLICT,
            "External Council fulfillment exceeds uncovered We Owe quantity",
            details={"subcode": "EXCEEDS_UNCOVERED_WE_OWE"},
        )
    new_fulfilled = fulfilled + requested
    new_remaining = remaining - requested
    status, close_reason = _close_state(new_fulfilled, new_remaining, reserved)
    return WeOweTransitionPlan(
        action="FULFILL",
        qty=requested,
        source="EXTERNAL_COUNCIL",
        fulfilled_qty=new_fulfilled,
        cancelled_qty=cancelled,
        remaining_qty=new_remaining,
        reserved_qty=reserved,
        status=status,
        close_reason=close_reason,
        kernel_physical_delta=0,
        sold_in_possession_delta=0,
        next_version=version + 1,
    )


def plan_we_owe_fulfill(obligation: Mapping[str, Any], qty: int, source: Any) -> WeOweTransitionPlan:
    fulfilled, cancelled, remaining, reserved, version = _open_we_owe_state(obligation)
    requested = _require_positive_we_owe_qty(qty)
    if not isinstance(source, str) or source not in WE_OWE_FULFILLMENT_SOURCES:
        raise AppError(ErrorCode.INVALID_INPUT, "source must be KERNEL_STOCK or EXTERNAL_COUNCIL")
    if source == "KERNEL_STOCK":
        return _fulfill_we_owe_kernel(requested, fulfilled, cancelled, remaining, reserved, version)
    return _fulfill_we_owe_external(requested, fulfilled, cancelled, remaining, reserved, version)


def plan_we_owe_cancel(obligation: Mapping[str, Any], qty: int) -> WeOweTransitionPlan:
    fulfilled, cancelled, remaining, reserved, version = _open_we_owe_state(obligation)
    requested = _require_positive_we_owe_qty(qty)
    if requested > remaining - reserved:
        raise AppError(
            ErrorCode.CONFLICT,
            "Cancel quantity exceeds uncovered We Owe quantity",
            details={"subcode": "EXCEEDS_UNCOVERED_WE_OWE"},
        )
    new_cancelled = cancelled + requested
    new_remaining = remaining - requested
    status, close_reason = _close_state(fulfilled, new_remaining, reserved)
    return WeOweTransitionPlan(
        action="CANCEL",
        qty=requested,
        source=None,
        fulfilled_qty=fulfilled,
        cancelled_qty=new_cancelled,
        remaining_qty=new_remaining,
        reserved_qty=reserved,
        status=status,
        close_reason=close_reason,
        kernel_physical_delta=0,
        sold_in_possession_delta=0,
        next_version=version + 1,
    )


def _is_active_sale(sale: Mapping[str, Any]) -> bool:
    return bool(sale.get("status", "ACTIVE") == "ACTIVE")


def _sale_method_code(sale: Mapping[str, Any]) -> str:
    snapshot = sale.get("paymentMethodSnapshot")
    return str(snapshot.get("methodCode", "")) if isinstance(snapshot, Mapping) else ""


def compute_whole_event_pool_cents(sales: Sequence[Mapping[str, Any]]) -> int:
    return sum(money.parse_stored_cents(sale.get("totalCents")) for sale in sales if _is_active_sale(sale))


def _require_note_if_nonzero(amount: int, raw_note: Any, label: str) -> str | None:
    if amount != 0:
        return _require_bounded_text(raw_note, label, MAX_REASON_LENGTH)
    return _optional_bounded_text(raw_note, label, MAX_REASON_LENGTH)


def compute_cash_reconciliation(
    active_sales: Sequence[Mapping[str, Any]],
    manual_adjustment_cents: Any,
    adjustment_reason: Any,
    actual_cash_cents: Any,
    discrepancy_explanation: Any,
) -> CashReconciliation:
    calculated_expected = sum(
        money.parse_stored_cents(sale.get("totalCents"))
        for sale in active_sales
        if _is_active_sale(sale) and _sale_method_code(sale) == BUILTIN_CASH_METHOD_CODE
    )
    adjustment = _require_strict_int(manual_adjustment_cents, "manualAdjustmentCents")
    cleaned_reason = _require_note_if_nonzero(adjustment, adjustment_reason, "adjustmentReason")
    adjusted_expected = calculated_expected + adjustment
    actual = money.parse_request_cents(actual_cash_cents, allow_zero=True)
    discrepancy = actual - adjusted_expected
    cleaned_explanation = _require_note_if_nonzero(discrepancy, discrepancy_explanation, "discrepancyExplanation")
    return CashReconciliation(
        calculated_expected_cash_cents=calculated_expected,
        manual_adjustment_cents=adjustment,
        adjustment_reason=cleaned_reason,
        adjusted_expected_cash_cents=adjusted_expected,
        actual_cash_cents=actual,
        discrepancy_cents=discrepancy,
        discrepancy_explanation=cleaned_explanation,
    )


def _validate_scout_minutes(scout_minutes_by_profile: Mapping[str, int]) -> dict[str, int]:
    validated: dict[str, int] = {}
    for profile_id, minutes in scout_minutes_by_profile.items():
        validated[profile_id] = _require_int_in_range(
            minutes,
            f"minutes for {profile_id}",
            minimum=0,
            maximum=100_000,
        )
    return validated


def _allocate_base_split(
    whole_pool_cents: int,
    split_method: str,
    minutes_map: Mapping[str, int],
) -> money.SplitAllocation:
    if split_method == "EQUAL":
        eligible_ids = [pid for pid, mins in minutes_map.items() if mins > 0]
        return money.split_pool_equal(whole_pool_cents, eligible_ids)
    return money.split_pool_time_worked(whole_pool_cents, minutes_map)


def _apply_rounding_or_conflict(
    allocation: money.SplitAllocation,
    rounding_assignments: Mapping[str, int],
) -> dict[str, int]:
    try:
        return money.apply_rounding_assignments(allocation, rounding_assignments)
    except AppError as exc:
        if exc.error_code == ErrorCode.CONFLICT and exc.details.get("subcode") == "ROUNDING_REQUIRED":
            raise AppError(
                ErrorCode.CONFLICT,
                "Rounding assignments must equal unassigned cents",
                details={"subcode": "UNASSIGNED_ROUNDING_CENTS", "unassignedCents": allocation.unassigned_cents},
            ) from None
        raise


def _resolve_split_shares(
    allocation: money.SplitAllocation,
    rounding_assignments: Mapping[str, int] | None,
    *,
    require_resolved: bool,
) -> dict[str, int]:
    if rounding_assignments is not None:
        return _apply_rounding_or_conflict(allocation, rounding_assignments)
    if require_resolved and allocation.unassigned_cents > 0:
        raise AppError(
            ErrorCode.CONFLICT,
            "Unassigned rounding cents must be assigned before finalization",
            details={"subcode": "UNASSIGNED_ROUNDING_CENTS", "unassignedCents": allocation.unassigned_cents},
        )
    return dict(allocation.base_shares)


def compute_event_split_preview(
    whole_pool_cents: int,
    split_method: str,
    scout_minutes_by_profile: Mapping[str, int],
    rounding_assignments: Mapping[str, int] | None = None,
    *,
    require_resolved: bool = False,
) -> EventSplitPreview:
    method = _require_split_method(split_method)
    minutes_map = _validate_scout_minutes(scout_minutes_by_profile)
    allocation = _allocate_base_split(whole_pool_cents, method, minutes_map)
    resolved = _resolve_split_shares(allocation, rounding_assignments, require_resolved=require_resolved)
    all_profiles = sorted(minutes_map)
    return EventSplitPreview(
        whole_pool_cents=allocation.pool_cents,
        split_method=method,
        total_worked_minutes=sum(minutes_map.values()),
        eligible_scout_ids=allocation.eligible_scout_ids,
        base_shares_by_profile={pid: allocation.base_shares.get(pid, 0) for pid in all_profiles},
        unassigned_cents=allocation.unassigned_cents,
        final_shares_by_profile={pid: resolved.get(pid, 0) for pid in all_profiles},
    )


def _prior_returns_by_product(
    prior_snapshot_return_lines: Sequence[Mapping[str, Any]] | None,
) -> dict[str, tuple[int, int, int]] | None:
    if prior_snapshot_return_lines is None:
        return None
    prior: dict[str, tuple[int, int, int]] = {}
    for line in prior_snapshot_return_lines:
        pid = str(line["productId"])
        prior[pid] = (
            money.parse_stored_cents(line.get("allocatedQty")),
            money.parse_stored_cents(line.get("immediateSoldQty")),
            money.parse_stored_cents(line.get("actualReturnQty")),
        )
    return prior


def _build_product_stock_delta(
    product_id: str,
    allocated: int,
    sold: int,
    actual_return: int,
    prior_by_product: Mapping[str, tuple[int, int, int]] | None,
) -> FinalizationStockDelta:
    expected_return = max(0, allocated - sold)
    variance = actual_return - expected_return
    if prior_by_product is None:
        balance_delta = actual_return - expected_return
    else:
        prior_allocated, prior_sold, prior_actual_return = prior_by_product.get(product_id, (0, 0, 0))
        balance_delta = (actual_return - max(allocated, sold)) - (
            prior_actual_return - max(prior_allocated, prior_sold)
        )
    return FinalizationStockDelta(
        product_id=product_id,
        allocated_qty=allocated,
        immediate_sold_qty=sold,
        expected_return_qty=expected_return,
        actual_return_qty=actual_return,
        variance_qty=variance,
        balance_delta=balance_delta,
    )


def compute_finalization_stock_deltas(
    allocations_by_product: Mapping[str, int],
    immediate_sold_by_product: Mapping[str, int],
    actual_returns_by_product: Mapping[str, int],
    prior_snapshot_return_lines: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[FinalizationStockDelta, ...]:
    prior_by_product = _prior_returns_by_product(prior_snapshot_return_lines)
    product_ids = set(allocations_by_product) | set(immediate_sold_by_product) | set(actual_returns_by_product)
    if prior_by_product is not None:
        product_ids.update(prior_by_product)
    deltas: list[FinalizationStockDelta] = []
    for pid in sorted(product_ids):
        allocated = _require_int_in_range(allocations_by_product.get(pid, 0), "allocatedQty", minimum=0, maximum=10**9)
        sold = _require_int_in_range(
            immediate_sold_by_product.get(pid, 0), "immediateSoldQty", minimum=0, maximum=10**9
        )
        actual_ret = _require_int_in_range(
            actual_returns_by_product.get(pid, 0), "actualReturnQty", minimum=0, maximum=10**9
        )
        deltas.append(_build_product_stock_delta(pid, allocated, sold, actual_ret, prior_by_product))
    return tuple(deltas)


def _snapshot_credits(
    split_preview: EventSplitPreview,
    work_entries: Sequence[Mapping[str, Any]],
    campaign_ids_by_profile: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    camps = campaign_ids_by_profile or {}
    minutes_by_profile: dict[str, int] = {}
    for entry in work_entries:
        pid = str(entry["profileId"])
        minutes_by_profile[pid] = minutes_by_profile.get(pid, 0) + money.parse_stored_cents(entry.get("actualMinutes"))
    return [
        {
            "profileId": pid,
            "campaignId": str(camps.get(pid, "")),
            "actualMinutes": minutes_by_profile.get(pid, 0),
            "baseAmountCents": split_preview.base_shares_by_profile.get(pid, 0),
            "amountCents": amount_cents,
        }
        for pid, amount_cents in sorted(split_preview.final_shares_by_profile.items())
    ]


def _copy_mappings(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [copy.deepcopy(dict(entry)) for entry in entries]


def _copy_dict_list(raw: Any) -> list[dict[str, Any]]:
    return copy.deepcopy([dict(ln) for ln in (raw or [])])


def _project_sale_snapshot(sale: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "saleId": str(sale["saleId"]),
        "saleAt": str(sale.get("saleAt", "")),
        "buyerName": str(sale.get("buyerName") or ""),
        "status": "ACTIVE",
        "revision": money.parse_stored_cents(sale.get("revision")) or 1,
        "totalCents": money.parse_stored_cents(sale.get("totalCents")),
        "paymentMethodSnapshot": copy.deepcopy(dict(sale.get("paymentMethodSnapshot") or {})),
        "lineItems": _copy_dict_list(sale.get("lineItems")),
    }


def _compact_sale_snapshots(active_sales: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [_project_sale_snapshot(sale) for sale in active_sales]


def _snapshot_work_entries(
    work_entries: Sequence[Mapping[str, Any]],
    campaign_ids_by_profile: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    camps = campaign_ids_by_profile or {}
    out: list[dict[str, Any]] = []
    for entry in work_entries:
        copied = copy.deepcopy(dict(entry))
        pid = str(copied["profileId"])
        copied["campaignId"] = str(copied.get("campaignId") or camps.get(pid, ""))
        out.append(copied)
    return out


def _build_return_lines(
    stock_deltas: Sequence[FinalizationStockDelta],
    product_names: Mapping[str, str] | None,
) -> list[dict[str, Any]]:
    names = product_names or {}
    return [delta.to_return_line(names.get(delta.product_id, "")) for delta in stock_deltas]


def build_finalization_snapshot(
    *,
    finalization_id: str,
    show_and_sell_id: str,
    unit_campaign_id: str,
    version_number: int,
    source_event_version: int,
    split_preview: EventSplitPreview,
    cash: CashReconciliation,
    stock_deltas: Sequence[FinalizationStockDelta],
    active_sales: Sequence[Mapping[str, Any]],
    work_entries: Sequence[Mapping[str, Any]],
    approved_by_account_id: str,
    approved_at: str,
    previous_finalization_id: str | None = None,
    product_names: Mapping[str, str] | None = None,
    warnings: Sequence[Mapping[str, Any]] = (),
    campaign_ids_by_profile: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    if (
        split_preview.unassigned_cents > 0
        and sum(split_preview.final_shares_by_profile.values()) != split_preview.whole_pool_cents
    ):
        raise AppError(
            ErrorCode.CONFLICT,
            "Unassigned rounding cents must be assigned before finalization",
            details={"subcode": "UNASSIGNED_ROUNDING_CENTS", "unassignedCents": split_preview.unassigned_cents},
        )
    return {
        "finalizationId": finalization_id,
        "showAndSellId": show_and_sell_id,
        "unitCampaignId": unit_campaign_id,
        "versionNumber": version_number,
        "status": "APPROVED",
        "previousFinalizationId": previous_finalization_id,
        "sourceEventVersion": source_event_version,
        "wholePoolCents": split_preview.whole_pool_cents,
        "splitMethod": split_preview.split_method,
        "cash": cash.to_dict(),
        "returnLines": _build_return_lines(stock_deltas, product_names),
        "saleSnapshots": _compact_sale_snapshots(active_sales),
        "workSnapshots": _snapshot_work_entries(work_entries, campaign_ids_by_profile),
        "credits": _snapshot_credits(split_preview, work_entries, campaign_ids_by_profile),
        "warnings": _copy_mappings(warnings),
        "approvedByAccountId": approved_by_account_id,
        "approvedAt": approved_at,
    }
