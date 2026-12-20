import time
from typing import Any, Callable

from botocore.exceptions import BotoCoreError, ClientError

COGNITO_TRANSIENT_ERROR_CODES: frozenset[str] = frozenset(
    {"TooManyRequestsException", "InternalErrorException", "ProvisionedThroughputExceededException"}
)
_RETRY_MAX_ATTEMPTS: int = 3
_RETRY_BASE_BACKOFF_SECONDS: float = 0.1


def is_transient_cognito_error(error: BaseException) -> bool:
    if isinstance(error, BotoCoreError):
        return True
    if not isinstance(error, ClientError):
        return False
    return error.response.get("Error", {}).get("Code", "") in COGNITO_TRANSIENT_ERROR_CODES


def retry_on_transient_errors(method: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    attempt = 0
    while True:
        try:
            return method(*args, **kwargs)
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code")
            if attempt < _RETRY_MAX_ATTEMPTS - 1 and error_code in COGNITO_TRANSIENT_ERROR_CODES:
                time.sleep(_RETRY_BASE_BACKOFF_SECONDS * (2**attempt))
                attempt += 1
                continue
            raise
