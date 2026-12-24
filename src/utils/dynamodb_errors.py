from __future__ import annotations

from typing import Any, cast

from botocore.exceptions import ClientError

TRANSIENT_ERROR_CODES: frozenset[str] = frozenset(
    {
        "ProvisionedThroughputExceededException",
        "ThrottlingException",
        "TooManyRequestsException",
        "RequestLimitExceeded",
    }
)

TOP_LEVEL_TX_CONTENTION_CODES: frozenset[str] = frozenset(
    {"TransactionInProgressException", "TransactionConflictException"}
)

PER_ITEM_THROTTLE_CODES: frozenset[str] = frozenset({"ThrottlingError", "ProvisionedThroughputExceeded"})

PER_ITEM_CONTENTION_CODES: frozenset[str] = frozenset({"TransactionConflict"})

RETRYABLE_TX_CANCEL_CODES: frozenset[str] = (
    PER_ITEM_THROTTLE_CODES | PER_ITEM_CONTENTION_CODES | frozenset({"RequestLimitExceeded"})
)


def is_transient_client_error(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code", "") in TRANSIENT_ERROR_CODES


def cancellation_reasons(exc: ClientError) -> list[dict[str, Any]]:
    raw = exc.response.get("CancellationReasons") or []
    if not isinstance(raw, list):
        return []
    return [cast("dict[str, Any]", entry) for entry in raw if isinstance(entry, dict)]


def cancellation_codes(exc: ClientError, *, missing_code: str = "UNKNOWN") -> list[str]:
    return [str(reason.get("Code", missing_code)) for reason in cancellation_reasons(exc)]


def is_condition_check_failed_at(exc: BaseException, action_index: int) -> bool:
    cause = exc.__cause__
    if not isinstance(cause, ClientError):
        return False
    if cause.response.get("Error", {}).get("Code") != "TransactionCanceledException":
        return False
    raw = cause.response.get("CancellationReasons") or []
    if not isinstance(raw, list) or len(raw) <= action_index:
        return False
    reason = raw[action_index]
    return isinstance(reason, dict) and reason.get("Code") == "ConditionalCheckFailed"
