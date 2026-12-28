from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.errors import AppError, ErrorCode
else:  # pragma: no cover
    try:
        from utils.errors import AppError, ErrorCode
    except ModuleNotFoundError:
        from ..utils.errors import AppError, ErrorCode


@dataclass(frozen=True)
class SplitAllocation:
    pool_cents: int
    base_shares: dict[str, int]
    unassigned_cents: int
    eligible_scout_ids: tuple[str, ...]


def _require_int(value: Any, label: str) -> int:
    # bool subclasses int in Python, so reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be an integer")
    return value


MAX_PRICE_CENTS = 99_999_999
MAX_PRICE_INPUT_LENGTH = 64
MAX_UNBOUNDED_CENTS_DIGITS = 18
_US_THOUSANDS_RE = re.compile(r"^[+-]?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]*)?$")

_MIN_CENTS_MESSAGES = {
    True: "cents must be non-negative",
    False: "cents must be positive",
}
_MIN_PRICE_MESSAGES = {
    True: "Price must be non-negative",
    False: "Price must be positive",
}


def _check_cents_bounds(cents: int, *, allow_zero: bool, max_cents: int | None) -> int:
    min_cents = 0 if allow_zero else 1
    if cents < min_cents:
        raise AppError(ErrorCode.INVALID_INPUT, _MIN_CENTS_MESSAGES[allow_zero])
    if max_cents is not None and cents > max_cents:
        raise AppError(ErrorCode.INVALID_INPUT, f"cents must not exceed {max_cents}")
    return cents


def _max_price_message(max_cents: int) -> str:
    return f"Price must not exceed {format_cents(max_cents)}"


def _check_cents_magnitude(digits: tuple[int, ...], exp: int, max_cents: int | None) -> None:
    total_digits = len(digits) + exp
    if max_cents is not None and total_digits > len(str(max_cents)):
        raise AppError(ErrorCode.INVALID_INPUT, _max_price_message(max_cents))
    if total_digits > MAX_UNBOUNDED_CENTS_DIGITS:
        raise AppError(ErrorCode.INVALID_INPUT, "Price must be a valid number")


def _strip_currency_symbol(text: str) -> str:
    if text.startswith("$"):
        return text[1:].strip()
    if len(text) >= 2 and text[0] in ("+", "-") and text[1:].lstrip().startswith("$"):
        rest = text[1:].lstrip()[1:].strip()
        if not rest or rest[0] in ("+", "-"):
            raise AppError(ErrorCode.INVALID_INPUT, "Price must be a valid number")
        return f"{text[0]}{rest}"
    return text


def normalize_currency_input(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    if len(raw) > MAX_PRICE_INPUT_LENGTH or "_" in raw or any(ch.isdigit() and not ch.isascii() for ch in raw):
        raise AppError(ErrorCode.INVALID_INPUT, "Price must be a valid number")
    text = _strip_currency_symbol(raw.strip())
    if "," in text:
        if not _US_THOUSANDS_RE.fullmatch(text):
            raise AppError(ErrorCode.INVALID_INPUT, "Price must be a valid number")
        text = text.replace(",", "")
    return text


def parse_request_cents(value: Any, *, allow_zero: bool = False, max_cents: int | None = None) -> int:
    cents = _require_int(value, "cents")
    return _check_cents_bounds(cents, allow_zero=allow_zero, max_cents=max_cents)


def _strip_trailing_zero_digits(digits: tuple[int, ...], exp: int) -> tuple[tuple[int, ...], int]:
    end = len(digits)
    while end > 0 and digits[end - 1] == 0:
        end -= 1
        exp += 1
    return digits[:end], exp


def _zero_dollars_to_cents(*, allow_zero: bool, allow_negative: bool) -> int:
    if not allow_zero:
        message = "Price must be non-zero" if allow_negative else _MIN_PRICE_MESSAGES[False]
        raise AppError(ErrorCode.INVALID_INPUT, message)
    return 0


def _scaled_signed_cents(digits: tuple[int, ...], exp: int, is_negative: int, max_cents: int | None) -> int:
    _check_cents_magnitude(digits, exp, max_cents)
    magnitude = int("".join(str(d) for d in digits)) * int(10**exp)
    if max_cents is not None and magnitude > max_cents:
        raise AppError(ErrorCode.INVALID_INPUT, _max_price_message(max_cents))
    return -magnitude if is_negative else magnitude


def _exact_dollars_to_cents(
    amount: Decimal,
    *,
    allow_zero: bool,
    allow_negative: bool,
    max_cents: int | None,
) -> int:
    tup = amount.as_tuple()
    if not isinstance(tup.exponent, int):
        raise AppError(ErrorCode.INVALID_INPUT, "Price must be a valid number")
    digits, exp = _strip_trailing_zero_digits(tup.digits, tup.exponent + 2)
    if not digits:
        return _zero_dollars_to_cents(allow_zero=allow_zero, allow_negative=allow_negative)
    if exp < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "Price must have at most 2 decimal places")
    if tup.sign and not allow_negative:
        raise AppError(ErrorCode.INVALID_INPUT, _MIN_PRICE_MESSAGES[allow_zero])
    return _scaled_signed_cents(digits, exp, tup.sign, max_cents)


def parse_dollars_to_cents(
    value: Any,
    *,
    allow_zero: bool = True,
    allow_negative: bool = False,
    max_cents: int | None = MAX_PRICE_CENTS,
) -> int:
    if value is None or isinstance(value, bool):
        raise AppError(ErrorCode.INVALID_INPUT, "Price must be a valid number")
    normalized = normalize_currency_input(value)
    raw = normalized if isinstance(normalized, str) else str(normalized).strip()
    if not raw or len(raw) > MAX_PRICE_INPUT_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, "Price must be a valid number")
    try:
        amount = Decimal(raw)
    except DecimalException:
        raise AppError(ErrorCode.INVALID_INPUT, "Price must be a valid number") from None
    return _exact_dollars_to_cents(amount, allow_zero=allow_zero, allow_negative=allow_negative, max_cents=max_cents)


def _is_integral_decimal(value: Any) -> bool:
    return isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value()


def parse_stored_cents(value: Any, *, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise AppError(ErrorCode.INVALID_INPUT, "stored cents must be an integer")
    if isinstance(value, int):
        return value
    if _is_integral_decimal(value):
        return int(value)
    raise AppError(ErrorCode.INVALID_INPUT, "stored cents must be an integral number")


def _format_signed_cents(cents: int | Decimal, *, prefix: str, grouping: bool = False) -> str:
    if isinstance(cents, bool):
        raise AppError(ErrorCode.INVALID_INPUT, "cents must be an integer")
    if isinstance(cents, int):
        validated = cents
    elif _is_integral_decimal(cents):
        validated = int(cents)
    else:
        raise AppError(ErrorCode.INVALID_INPUT, "cents must be an integer")
    sign = "-" if validated < 0 else ""
    abs_cents = abs(validated)
    dollars = f"{abs_cents // 100:,}" if grouping else f"{abs_cents // 100}"
    return f"{sign}{prefix}{dollars}.{abs_cents % 100:02d}"


def format_cents(cents: int | Decimal) -> str:
    return _format_signed_cents(cents, prefix="$", grouping=True)


def format_cents_decimal(cents: int | Decimal) -> str:
    return _format_signed_cents(cents, prefix="")


def compute_line_subtotal_cents(price_cents: int, quantity: int) -> int:
    price = parse_request_cents(price_cents, allow_zero=True)
    qty = _require_int(quantity, "quantity")
    if qty < 1:
        raise AppError(ErrorCode.INVALID_INPUT, "quantity must be at least 1")
    return price * qty


def split_pool_equal(pool_cents: int, scout_ids: Sequence[str]) -> SplitAllocation:
    pool = parse_request_cents(pool_cents, allow_zero=True)
    eligible = tuple(sorted(set(scout_ids)))
    if not eligible:
        return SplitAllocation(pool_cents=pool, base_shares={}, unassigned_cents=pool, eligible_scout_ids=())
    share = pool // len(eligible)
    base_shares = {scout_id: share for scout_id in eligible}
    return SplitAllocation(
        pool_cents=pool,
        base_shares=base_shares,
        unassigned_cents=pool - share * len(eligible),
        eligible_scout_ids=eligible,
    )


def _validate_non_negative_minutes(minutes_by_scout: Mapping[str, int]) -> dict[str, int]:
    validated: dict[str, int] = {}
    for scout_id, minutes in minutes_by_scout.items():
        mins = _require_int(minutes, f"minutes for {scout_id}")
        if mins < 0:
            raise AppError(ErrorCode.INVALID_INPUT, f"minutes for {scout_id} must be non-negative")
        if mins > 0:
            validated[scout_id] = mins
    return validated


def split_pool_time_worked(pool_cents: int, minutes_by_scout: Mapping[str, int]) -> SplitAllocation:
    pool = parse_request_cents(pool_cents, allow_zero=True)
    positive = _validate_non_negative_minutes(minutes_by_scout)
    eligible = tuple(sorted(positive))
    if not eligible:
        return SplitAllocation(pool_cents=pool, base_shares={}, unassigned_cents=pool, eligible_scout_ids=())
    total_minutes = sum(positive[scout_id] for scout_id in eligible)
    base_shares = {scout_id: (pool * positive[scout_id]) // total_minutes for scout_id in eligible}
    return SplitAllocation(
        pool_cents=pool,
        base_shares=base_shares,
        unassigned_cents=pool - sum(base_shares.values()),
        eligible_scout_ids=eligible,
    )


def _validate_rounding_assignments(
    eligible_scout_ids: tuple[str, ...],
    assignments: Mapping[str, int],
) -> dict[str, int]:
    eligible = set(eligible_scout_ids)
    validated: dict[str, int] = {}
    for scout_id, extra in assignments.items():
        if scout_id not in eligible:
            raise AppError(ErrorCode.INVALID_INPUT, f"rounding assignment for ineligible scout {scout_id}")
        cents = _require_int(extra, f"rounding cents for {scout_id}")
        if cents < 0:
            raise AppError(ErrorCode.INVALID_INPUT, f"rounding cents for {scout_id} must be non-negative")
        validated[scout_id] = cents
    return validated


def apply_rounding_assignments(
    allocation: SplitAllocation,
    assignments: Mapping[str, int],
) -> dict[str, int]:
    validated = _validate_rounding_assignments(allocation.eligible_scout_ids, assignments)
    if sum(validated.values()) != allocation.unassigned_cents:
        raise AppError(
            ErrorCode.CONFLICT,
            "Rounding assignments must equal unassigned cents",
            details={"subcode": "ROUNDING_REQUIRED"},
        )
    return {
        scout_id: allocation.base_shares[scout_id] + validated.get(scout_id, 0)
        for scout_id in allocation.eligible_scout_ids
    }
