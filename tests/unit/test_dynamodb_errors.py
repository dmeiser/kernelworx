"""Unit tests for the DynamoDB error classification helpers.

``TransactWriteItems`` reports per-operation outcomes through
``TransactionCanceledException``'s ``CancellationReasons``, and a failed
``ConditionExpression`` surfaces as ``ConditionalCheckFailedException``. These
tests pin the one classification every write path shares: a failed condition
is a caller-visible CONFLICT, a transaction conflict or a throttling condition
is a retryable RESOURCE_BUSY, and anything else is a permanent DATABASE_ERROR.
"""

from typing import Any, Dict, List

import pytest
from botocore.exceptions import ClientError

from src.utils.dynamodb_errors import (
    CONDITIONAL_CHECK_FAILED_CODE,
    TRANSACTION_CANCELED_CODE,
    classify_dynamodb_error,
    extract_cancellation_reasons,
    is_conditional_check_failed,
    is_transaction_conflict,
)
from src.utils.errors import AppError, ErrorCode


def _error(code: str, extra_response: Dict[str, Any] | None = None) -> ClientError:
    """Build a ClientError carrying ``code`` (and any transaction response fields)."""
    response: Dict[str, Any] = {"Error": {"Code": code, "Message": "test failure"}}
    if extra_response:
        response.update(extra_response)
    return ClientError(response, "TransactWriteItems")


def _canceled(reason_codes: List[str]) -> ClientError:
    """Build a TransactionCanceledException carrying the given per-operation reasons."""
    return _error(
        TRANSACTION_CANCELED_CODE,
        {"CancellationReasons": [{"Code": code} for code in reason_codes]},
    )


class TestErrorShapeHelpers:
    """The wire-shape readers tolerate missing and malformed pieces."""

    def test_error_without_code_reads_empty(self) -> None:
        """A response with no Error block still classifies -- as the permanent bucket."""
        error = ClientError({}, "TransactWriteItems")
        assert classify_dynamodb_error(error).error_code == ErrorCode.DATABASE_ERROR

    def test_extract_reasons_non_transaction_is_empty(self) -> None:
        """Non-transaction errors carry no per-operation outcomes."""
        assert extract_cancellation_reasons(_error("ValidationException")) == []

    def test_extract_reasons_transaction_returns_raw_list(self) -> None:
        reasons = [{"Code": "TransactionConflict", "Item": None}]
        assert (
            extract_cancellation_reasons(_error(TRANSACTION_CANCELED_CODE, {"CancellationReasons": reasons})) == reasons
        )

    def test_extract_reasons_transaction_without_reasons_is_empty(self) -> None:
        assert extract_cancellation_reasons(_error(TRANSACTION_CANCELED_CODE)) == []

    def test_reason_codes_filter_non_dict_entries(self) -> None:
        """A malformed reason entry degrades to an empty code, never an exception."""
        error = _error(
            TRANSACTION_CANCELED_CODE,
            {"CancellationReasons": [{"Code": "ConditionalCheckFailed"}, "not-a-dict", {}]},
        )
        assert is_conditional_check_failed(error) is True


class TestConditionalCheckFailed:
    """Both wire shapes of a failed condition mean the same thing to a caller."""

    def test_standalone_conditional_check_failure(self) -> None:
        assert is_conditional_check_failed(_error(CONDITIONAL_CHECK_FAILED_CODE)) is True

    def test_conditional_reason_inside_transaction(self) -> None:
        assert is_conditional_check_failed(_canceled(["ConditionalCheckFailed"])) is True

    def test_transaction_conflict_reason_is_not_a_conditional_failure(self) -> None:
        assert is_conditional_check_failed(_canceled(["TransactionConflict"])) is False

    def test_unrelated_error_is_not_a_conditional_failure(self) -> None:
        assert is_conditional_check_failed(_error("ValidationException")) is False


class TestTransactionConflict:
    """The retryable side of a cancellation."""

    def test_conflict_reason(self) -> None:
        assert is_transaction_conflict(_canceled(["TransactionConflict"])) is True

    def test_other_cancellation_reason_is_not_a_conflict(self) -> None:
        assert is_transaction_conflict(_canceled(["ConditionalCheckFailed"])) is False

    def test_non_transaction_error_is_not_a_conflict(self) -> None:
        assert is_transaction_conflict(_error("ValidationException")) is False


class TestClassification:
    """The typed vocabulary every write path raises through."""

    @pytest.mark.parametrize(
        "code",
        ["ProvisionedThroughputExceededException", "ThrottlingException", "TooManyRequestsException"],
    )
    def test_throttling_is_retryable_resource_busy(self, code: str) -> None:
        error = classify_dynamodb_error(_error(code))
        assert isinstance(error, AppError)
        assert error.error_code == ErrorCode.RESOURCE_BUSY
        assert error.message == "Service is temporarily busy, please retry"

    def test_transaction_conflict_is_retryable(self) -> None:
        error = classify_dynamodb_error(_canceled(["TransactionConflict"]))
        assert error.error_code == ErrorCode.RESOURCE_BUSY

    def test_conflict_wins_when_cancellation_carries_both_reasons(self) -> None:
        """A cancellation with a conflict reason is retryable even alongside a failed condition."""
        error = classify_dynamodb_error(_canceled(["TransactionConflict", "ConditionalCheckFailed"]))
        assert error.error_code == ErrorCode.RESOURCE_BUSY

    def test_conditional_check_failed_is_conflict(self) -> None:
        error = classify_dynamodb_error(_error(CONDITIONAL_CHECK_FAILED_CODE))
        assert error.error_code == ErrorCode.CONFLICT
        assert error.message == "Concurrent modification conflict"

    def test_conditional_failure_inside_transaction_is_conflict(self) -> None:
        error = classify_dynamodb_error(_canceled(["ConditionalCheckFailed"]))
        assert error.error_code == ErrorCode.CONFLICT

    def test_anything_else_is_database_error(self) -> None:
        error = classify_dynamodb_error(_error("ValidationException"))
        assert error.error_code == ErrorCode.DATABASE_ERROR
        assert error.message == "Database operation failed"

    def test_messages_are_caller_tunable(self) -> None:
        """The retry prompt and the conflict text are user-facing, so callers own them."""
        busy = classify_dynamodb_error(_error("ThrottlingException"), busy_message="Slow down")
        conflict = classify_dynamodb_error(_error(CONDITIONAL_CHECK_FAILED_CODE), conflict_message="Row moved")
        assert busy.message == "Slow down"
        assert conflict.message == "Row moved"
