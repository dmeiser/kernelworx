"""
Input validation utilities.

The module holds the shared "positive integer" rule for a scout unit number.
``utils.appsync_types.require_unit_number`` delegates to
``validate_unit_number`` so the rule lives in one place, and the AppSync
resolvers enforce the same bounds in ``js-resolvers/``.

Everything else that used to live here (seller-name length, unit-type enum,
address/invite-code/phone/date validation and the typed ``*Input`` models) had
no production caller and was removed in #527: the live validation paths enforce
those rules in the AppSync resolvers, and the typed models were never wired
into request handling.

The multi-type handler in this module (``except ValueError, TypeError:``) is
PEP 758 syntax, valid on the pinned Python 3.14 floor. It is a tuple of
exception types, NOT Python 2's ``except Exception, name:`` catch-and-bind
form, and does not bind anything. This is also the spelling ``ruff format``
produces at that target version, so do not add parentheses: the formatter
strips them, and the file cannot be parsed at all by a 3.13-or-earlier tool.
See tests/unit/test_except_syntax.py.
"""

import math
import re
from typing import TYPE_CHECKING, Any, Optional

from .errors import AppError, ErrorCode

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.units import MAX_UNIT_NUMBER as MAX_UNIT_NUMBER
else:  # pragma: no cover
    try:
        from domain.units import MAX_UNIT_NUMBER
    except ModuleNotFoundError:
        from ..domain.units import MAX_UNIT_NUMBER

MAX_PHONE_LENGTH = 64
ASCII_ZIP_RE = re.compile(r"^[0-9]{5}(?:[ -]?[0-9]{4})?$")
_ASCII_ZIP_RE = ASCII_ZIP_RE
_PHONE_ERROR = "Phone number must be a valid 10-digit US number"


def _digits_only(value: str) -> str:
    return "".join(ch for ch in value if "0" <= ch <= "9")


def normalize_us_phone(raw: str) -> str:
    if len(raw) > MAX_PHONE_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, _PHONE_ERROR)
    digits = _digits_only(raw)
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    if len(digits) != 10:
        raise AppError(ErrorCode.INVALID_INPUT, _PHONE_ERROR)
    return f"+1{digits}"


def normalize_optional_us_phone(value: Any, *, type_error: str = "Phone number must be a string") -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, type_error)
    if len(value) > MAX_PHONE_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, _PHONE_ERROR)
    text = value.strip()
    return normalize_us_phone(text) if text else None


def _coerce_unit_number(value: Any) -> int:
    if isinstance(value, bool):
        raise AppError(ErrorCode.INVALID_INPUT, "unitNumber must be a valid integer")
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise AppError(ErrorCode.INVALID_INPUT, "unitNumber must be a valid integer")
        value = int(value)
    try:
        return int(value)
    except ValueError, TypeError:
        raise AppError(ErrorCode.INVALID_INPUT, "unitNumber must be a valid integer")


def validate_unit_number(value: Any, required: bool = False) -> Optional[int]:
    """
    Validate and convert unit number to integer.

    Args:
        value: Value to validate (may be string, int, or None)
        required: Whether value is required

    Returns:
        Validated integer or None if not required and not provided

    Raises:
        AppError: If validation fails
    """
    if value is None or value == "":
        if required:
            raise AppError(ErrorCode.INVALID_INPUT, "unitNumber is required when unitType is provided")
        return None

    number = _coerce_unit_number(value)
    if number < 1:
        raise AppError(ErrorCode.INVALID_INPUT, "unitNumber must be a positive integer")
    if number > MAX_UNIT_NUMBER:
        raise AppError(ErrorCode.INVALID_INPUT, f"unitNumber must be at most {MAX_UNIT_NUMBER}")
    return number
