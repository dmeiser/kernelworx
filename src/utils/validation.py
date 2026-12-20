from typing import Any, Optional

from .errors import AppError, ErrorCode


def validate_unit_number(value: Any, required: bool = False) -> Optional[int]:
    if value is None or value == "":
        if required:
            raise AppError(ErrorCode.INVALID_INPUT, "unitNumber is required when unitType is provided")
        return None

    try:
        number = int(value)
        if number < 1:
            raise AppError(ErrorCode.INVALID_INPUT, "unitNumber must be a positive integer")
        return number
    except ValueError, TypeError:
        raise AppError(ErrorCode.INVALID_INPUT, "unitNumber must be a valid integer")
