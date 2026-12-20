import re
from typing import Literal

from .errors import AppError, ErrorCode

CognitoFilterField = Literal["sub", "email", "email_prefix"]

CognitoEmailShape = Literal["loose", "strict"]

_COGNITO_FILTER_METACHARS = frozenset('"\\')

_MAX_LENGTH = {"sub": 256, "email": 254, "email_prefix": 254}

_FIELD_ATTRIBUTE = {"sub": "sub", "email": "email", "email_prefix": "email"}

_REQUIRED_MESSAGE = {
    "sub": "Account ID is required",
    "email": "Email is required",
    "email_prefix": "Search query is required",
}

_INVALID_MESSAGE = {
    "sub": "Invalid account ID",
    "email": "Invalid email",
    "email_prefix": "Invalid search query",
}

_LOOSE_EMAIL_SHAPE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_STRICT_EMAIL_SHAPE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_EMAIL_SHAPE = {"loose": _LOOSE_EMAIL_SHAPE, "strict": _STRICT_EMAIL_SHAPE}

_EMAIL_PREFIX_SHAPE = re.compile(r"[a-zA-Z0-9._%+-]+(?:@[a-zA-Z0-9.-]*)?")


def _check_shape(field: CognitoFilterField, value: str, email_shape: CognitoEmailShape) -> None:
    if field == "sub":
        return
    pattern = _EMAIL_SHAPE[email_shape] if field == "email" else _EMAIL_PREFIX_SHAPE
    if pattern.fullmatch(value) is None:
        raise AppError(ErrorCode.INVALID_INPUT, _INVALID_MESSAGE[field])


def cognito_user_filter(
    field: CognitoFilterField,
    value: str,
    *,
    email_shape: CognitoEmailShape = "loose",
) -> str:
    if not isinstance(value, str) or not value or len(value) > _MAX_LENGTH[field]:
        raise AppError(ErrorCode.INVALID_INPUT, _REQUIRED_MESSAGE[field])
    if any(ch in _COGNITO_FILTER_METACHARS or ch.isspace() for ch in value):
        raise AppError(ErrorCode.INVALID_INPUT, _INVALID_MESSAGE[field])
    _check_shape(field, value, email_shape)

    operator = "^=" if field == "email_prefix" else "="
    return f'{_FIELD_ATTRIBUTE[field]} {operator} "{value}"'
