"""
Classification helpers for DynamoDB transaction and condition failures.

``TransactWriteItems`` reports per-operation outcomes through
``TransactionCanceledException``'s ``CancellationReasons``, and a failed
``ConditionExpression`` surfaces (standalone or inside a transaction) as
``ConditionalCheckFailedException``. These helpers give every write path one
classification instead of re-deriving the wire shapes: a conditional-check
failure is a caller-visible CONFLICT, a transaction conflict or a throttling
condition is a retryable RESOURCE_BUSY, and anything else is a DATABASE_ERROR.
"""

from typing import Any, cast

from botocore.exceptions import ClientError

from .dynamodb import is_transient_client_error
from .errors import AppError, ErrorCode

# The wire codes these helpers recognize. Owned here so the transaction
# write-unit (storage.uow) and any handler classify against one source.
TRANSACTION_CANCELED_CODE = "TransactionCanceledException"
CONDITIONAL_CHECK_FAILED_CODE = "ConditionalCheckFailedException"

# The per-reason codes inside a TransactionCanceledException's reasons.
_CONFLICT_REASON_CODE = "TransactionConflict"
_CONDITION_REASON_CODE = "ConditionalCheckFailed"


def _error_code(error: ClientError) -> str:
    """Return the AWS error code of a ClientError, or "" when absent."""
    return str(error.response.get("Error", {}).get("Code", ""))


def _reason_codes(error: ClientError) -> list[str]:
    """Return the reason Codes reported by a TransactionCanceledException."""
    reasons = cast(list[dict[str, Any]], error.response.get("CancellationReasons") or [])
    return [str(reason.get("Code", "")) for reason in reasons if isinstance(reason, dict)]


def extract_cancellation_reasons(error: ClientError) -> list[dict[str, Any]]:
    """Return the raw CancellationReasons of a TransactionCanceledException, else [].

    Non-transaction errors carry no per-operation outcomes, so they yield an
    empty list rather than raising: callers can hand the result straight to a
    reporting callback without branching on the error shape first.
    """
    if _error_code(error) != TRANSACTION_CANCELED_CODE:
        return []
    return cast(list[dict[str, Any]], error.response.get("CancellationReasons") or [])


def is_conditional_check_failed(error: ClientError) -> bool:
    """True when a ConditionExpression failed, standalone or inside a transaction.

    Both wire shapes mean the same thing to a caller: the write was refused
    because the row is not in the state the condition expected, so it is a
    CONFLICT, never a retry.
    """
    if _error_code(error) == CONDITIONAL_CHECK_FAILED_CODE:
        return True
    if _error_code(error) != TRANSACTION_CANCELED_CODE:
        return False
    return _CONDITION_REASON_CODE in _reason_codes(error)


def is_transaction_conflict(error: ClientError) -> bool:
    """True when a transaction was canceled because of a concurrent write conflict.

    DynamoDB cancels the whole transaction when two of them touch the same item
    in overlapping windows; the retry that follows can well succeed, so this is
    the retryable side of a cancellation.
    """
    if _error_code(error) != TRANSACTION_CANCELED_CODE:
        return False
    return _CONFLICT_REASON_CODE in _reason_codes(error)


def classify_dynamodb_error(
    error: ClientError,
    *,
    conflict_message: str = "Concurrent modification conflict",
    busy_message: str = "Service is temporarily busy, please retry",
) -> AppError:
    """Map a DynamoDB ClientError onto the typed error vocabulary.

    Throttling and transaction conflicts become a retryable RESOURCE_BUSY (the
    messages are caller-tunable because the retry prompt is user-facing text);
    a failed condition becomes CONFLICT; anything else -- a malformed request,
    a missing table, a denied permission -- is a permanent DATABASE_ERROR.
    Returns the AppError; raising it stays the caller's decision.
    """
    if is_transient_client_error(error) or is_transaction_conflict(error):
        return AppError(ErrorCode.RESOURCE_BUSY, busy_message)
    if is_conditional_check_failed(error):
        return AppError(ErrorCode.CONFLICT, conflict_message)
    return AppError(ErrorCode.DATABASE_ERROR, "Database operation failed")
