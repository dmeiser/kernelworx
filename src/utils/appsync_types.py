import math
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Dict, Optional, cast

from .errors import AppError, ErrorCode
from .validation import validate_unit_number


def get_caller_id(event: Dict[str, Any]) -> Optional[str]:
    identity = event.get("identity")
    if not isinstance(identity, Mapping):
        return None
    result: Optional[str] = identity.get("sub")
    return result


def require_str(arguments: Mapping[str, Any], name: str) -> str:
    value = arguments.get(name)
    if value is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Argument '{name}' is required")
    if not isinstance(value, str) or not value:
        raise AppError(ErrorCode.INVALID_INPUT, f"Argument '{name}' must be a non-empty string")
    return value


def require_int(arguments: Mapping[str, Any], name: str) -> int:
    value = arguments.get(name)
    if value is None:
        raise AppError(ErrorCode.INVALID_INPUT, f"Argument '{name}' is required")
    try:
        return int(value)
    except ValueError, TypeError:
        raise AppError(ErrorCode.INVALID_INPUT, f"Argument '{name}' must be an integer") from None


def require_unit_number(arguments: Mapping[str, Any], name: str) -> int:
    return cast(int, validate_unit_number(arguments.get(name), required=True))


def as_float(value: Any) -> Optional[float]:
    if not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None
