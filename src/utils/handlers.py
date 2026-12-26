from functools import wraps
from typing import Any, Callable, Dict, Optional, Union, overload

from .errors import AppError, ErrorCode
from .logging import get_logger

HandlerFunc = Callable[[Dict[str, Any], Any], Any]


_DENIAL_ERROR_CODES = frozenset(
    {
        ErrorCode.UNAUTHORIZED,
        ErrorCode.FORBIDDEN,
        ErrorCode.MFA_REQUIRED,
        ErrorCode.INSUFFICIENT_PERMISSIONS,
        ErrorCode.RATE_LIMIT_EXCEEDED,
    }
)

_AUTHORIZED_ERROR_DETAILS: Dict[tuple[str, str], frozenset[str]] = {
    (ErrorCode.CONFLICT, ErrorCode.OPERATION_TOO_LARGE): frozenset(
        {"subcode", "plannedActions", "maxActions", "reduction"}
    ),
    (ErrorCode.INVALID_INPUT, "DUPLICATE_UNIT_METADATA"): frozenset({"subcode"}),
    (ErrorCode.CONFLICT, "DUPLICATE_PAYMENT_METHOD_NAME"): frozenset({"subcode"}),
    (ErrorCode.CONFLICT, "PAYMENT_METHOD_LIMIT_REACHED"): frozenset({"subcode"}),
    (ErrorCode.CONFLICT, "ORDER_INDEX_INCOMPLETE"): frozenset({"subcode"}),
    (ErrorCode.CONFLICT, "VERSION_MISMATCH"): frozenset({"subcode"}),
    (ErrorCode.CONFLICT, "STALE_SALE_REVISION"): frozenset({"subcode"}),
    (ErrorCode.CONFLICT, "WE_OWE_VERSION_STALE"): frozenset({"subcode"}),
}


def _safe_error_details(code: str, details: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not details:
        return None
    subcode = details.get("subcode")
    if not isinstance(subcode, str):
        return None
    allowed = _AUTHORIZED_ERROR_DETAILS.get((code, subcode))
    if not allowed:
        return None
    return {key: value for key, value in details.items() if key in allowed}


def _structured_error(error_code: str, message: str, details: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    code = getattr(error_code, "value", error_code)
    payload: Dict[str, Any] = {"__isError": True, "errorCode": code, "message": message}
    safe_details = _safe_error_details(code, details)
    if safe_details is not None:
        payload["details"] = safe_details
    return payload


@overload
def lambda_handler(func: HandlerFunc, *, error_message: Optional[str] = None) -> HandlerFunc: ...  # pragma: no cover


@overload
def lambda_handler(  # pragma: no cover
    func: None = None, *, error_message: Optional[str] = None
) -> Callable[[HandlerFunc], HandlerFunc]: ...


def lambda_handler(
    func: Optional[HandlerFunc] = None, *, error_message: Optional[str] = None
) -> Union[HandlerFunc, Callable[[HandlerFunc], HandlerFunc]]:

    def decorator(target: HandlerFunc) -> HandlerFunc:
        @wraps(target)
        def wrapper(event: Dict[str, Any], context: Any) -> Any:
            try:
                return target(event, context)
            except AppError as e:
                if e.error_code in _DENIAL_ERROR_CODES:
                    info = event.get("info")
                    field_name = info.get("fieldName") if isinstance(info, dict) else None
                    get_logger(target.__module__).warning(
                        f"Request denied in {target.__name__}",
                        error_code=e.error_code,
                        field_name=str(field_name) if field_name else None,
                    )
                return _structured_error(e.error_code, e.message, e.details)
            except Exception as e:
                logger = get_logger(target.__module__)
                logger.error(f"Unexpected error in {target.__name__}", error=str(e))
                return _structured_error(
                    ErrorCode.INTERNAL_ERROR,
                    error_message or f"Failed to execute {target.__name__}",
                )

        return wrapper

    if func is None:
        return decorator
    return decorator(func)
