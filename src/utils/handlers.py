from functools import wraps
from typing import Any, Callable, Dict, Optional, Union, overload

from .errors import AppError, ErrorCode
from .logging import get_logger

HandlerFunc = Callable[[Dict[str, Any], Any], Any]


def _structured_error(error_code: str, message: str) -> Dict[str, Any]:
    code = getattr(error_code, "value", error_code)
    return {"__isError": True, "errorCode": code, "message": message}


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
                return _structured_error(e.error_code, e.message)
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
