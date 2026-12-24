from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from src.handlers import unit_operations
from src.utils.dynamodb import TRANSIENT_ERROR_CODES, is_transient_client_error
from src.utils.dynamodb_errors import (
    PER_ITEM_CONTENTION_CODES,
    PER_ITEM_THROTTLE_CODES,
    RETRYABLE_TX_CANCEL_CODES,
    TOP_LEVEL_TX_CONTENTION_CODES,
    cancellation_codes,
    cancellation_reasons,
    is_condition_check_failed_at,
)
from src.utils.errors import AppError, ErrorCode
from src.utils.mutations import classify_transaction_error

REPO_ROOT = Path(__file__).resolve().parents[2]


def _client_error(code: str, reasons: Any = None, *, include_reasons: bool = False) -> ClientError:
    response: dict[str, Any] = {"Error": {"Code": code, "Message": "boom"}}
    if include_reasons or reasons is not None:
        response["CancellationReasons"] = reasons
    return ClientError(response, "TransactWriteItems")


def _wrapped(cause: BaseException) -> AppError:
    exc = AppError(ErrorCode.CONFLICT, "wrapper")
    exc.__cause__ = cause
    return exc


class TestCentralizedErrorSets:
    def test_dynamodb_reexports_the_canonical_transient_set_and_helper(self) -> None:
        import src.utils.dynamodb as dynamodb_mod
        import src.utils.dynamodb_errors as errors_mod

        assert dynamodb_mod.TRANSIENT_ERROR_CODES is errors_mod.TRANSIENT_ERROR_CODES
        assert dynamodb_mod.is_transient_client_error is errors_mod.is_transient_client_error

    @pytest.mark.parametrize("code", sorted(TRANSIENT_ERROR_CODES))
    def test_transient_set_includes_request_limit_exceeded(self, code: str) -> None:
        assert is_transient_client_error(_client_error(code)) is True

    def test_request_limit_exceeded_is_transient(self) -> None:
        assert "RequestLimitExceeded" in TRANSIENT_ERROR_CODES

    def test_non_transient_and_missing_error_code_are_not_transient(self) -> None:
        assert is_transient_client_error(_client_error("ValidationException")) is False
        missing_code = ClientError({"Error": {"Message": "no code"}}, "GetItem")
        assert is_transient_client_error(missing_code) is False

    def test_transaction_and_per_item_sets_have_no_inline_duplicates(self) -> None:
        assert TOP_LEVEL_TX_CONTENTION_CODES == frozenset(
            {"TransactionInProgressException", "TransactionConflictException"}
        )
        assert PER_ITEM_THROTTLE_CODES == frozenset({"ThrottlingError", "ProvisionedThroughputExceeded"})
        assert PER_ITEM_CONTENTION_CODES == frozenset({"TransactionConflict"})
        assert RETRYABLE_TX_CANCEL_CODES == (
            PER_ITEM_THROTTLE_CODES | PER_ITEM_CONTENTION_CODES | frozenset({"RequestLimitExceeded"})
        )

    def test_leaf_module_imports_without_dynamodb_or_pagination(self) -> None:
        script = (
            "import sys; import src.utils.dynamodb_errors; "
            "assert 'src.utils.pagination' not in sys.modules; "
            "assert 'src.utils.dynamodb' not in sys.modules"
        )
        subprocess.run([sys.executable, "-c", script], cwd=REPO_ROOT, check=True)

    def test_pagination_does_not_import_dynamodb(self) -> None:
        source = (REPO_ROOT / "src" / "utils" / "pagination.py").read_text(encoding="utf-8")
        assert "from .dynamodb import" not in source


class TestCancellationHelpers:
    def test_cancellation_reasons_filters_to_dicts(self) -> None:
        exc = _client_error("TransactionCanceledException", [{"Code": "ThrottlingError"}, "bad", None])
        assert cancellation_reasons(exc) == [{"Code": "ThrottlingError"}]

    @pytest.mark.parametrize("raw", [None, [], "junk", {"Code": "x"}])
    def test_cancellation_reasons_handles_missing_or_non_list(self, raw: Any) -> None:
        exc = _client_error("TransactionCanceledException", raw)
        assert cancellation_reasons(exc) == []

    def test_cancellation_codes_default_and_custom_missing_code(self) -> None:
        exc = _client_error("TransactionCanceledException", [{"Code": 42}, {}, {"Code": "None"}])
        assert cancellation_codes(exc) == ["42", "UNKNOWN", "None"]
        assert cancellation_codes(exc, missing_code="") == ["42", "", "None"]

    def test_condition_check_failed_at_index(self) -> None:
        exc = _wrapped(
            _client_error("TransactionCanceledException", [{"Code": "None"}, {"Code": "ConditionalCheckFailed"}])
        )
        assert is_condition_check_failed_at(exc, 1) is True
        assert is_condition_check_failed_at(exc, 0) is False

    def test_condition_check_failed_at_index_does_not_shift_non_dict_entries(self) -> None:
        exc = _wrapped(_client_error("TransactionCanceledException", ["junk", {"Code": "ConditionalCheckFailed"}]))
        assert is_condition_check_failed_at(exc, 0) is False
        assert is_condition_check_failed_at(exc, 1) is True

    def test_condition_check_failed_rejects_non_client_cause(self) -> None:
        assert is_condition_check_failed_at(_wrapped(ValueError("nope")), 0) is False

    def test_condition_check_failed_rejects_non_cancel_error_code(self) -> None:
        assert is_condition_check_failed_at(_wrapped(_client_error("ValidationException", [])), 0) is False

    @pytest.mark.parametrize("raw", ["junk", [], [{"Code": "None"}]])
    def test_condition_check_failed_rejects_missing_index_or_non_list(self, raw: Any) -> None:
        exc = _wrapped(_client_error("TransactionCanceledException", raw))
        assert is_condition_check_failed_at(exc, 1) is False


class TestCallSitesUseCentralizedClassification:
    def test_pagination_retries_request_limit_exceeded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from unittest.mock import MagicMock

        from src.utils import pagination

        monkeypatch.setattr(pagination.time, "sleep", lambda _: None)
        table = MagicMock()
        table.query.side_effect = [_client_error("RequestLimitExceeded"), {"Items": [{"pk": "1"}]}]
        assert pagination.query_all_items(table, {"KeyConditionExpression": "pk = :pk"}) == [{"pk": "1"}]
        assert table.query.call_count == 2

    def test_unit_invite_counter_treats_request_limit_exceeded_as_busy(self) -> None:
        err = unit_operations._attempt_counter_failure(_client_error("RequestLimitExceeded"))
        assert err.error_code == ErrorCode.RESOURCE_BUSY
        other = unit_operations._attempt_counter_failure(_client_error("AccessDeniedException"))
        assert other.error_code == ErrorCode.DATABASE_ERROR

    def test_unit_condition_check_rejected_delegates_to_leaf_helper(self) -> None:
        exc = _wrapped(_client_error("TransactionCanceledException", [{"Code": "ConditionalCheckFailed"}]))
        assert unit_operations._condition_check_rejected(exc, 0) is True

    def test_mutations_top_level_and_per_item_request_limit_exceeded_are_busy(self) -> None:
        top_level = classify_transaction_error(_client_error("RequestLimitExceeded"), operation="op")
        assert top_level.error_code == ErrorCode.RESOURCE_BUSY
        per_item = classify_transaction_error(
            _client_error("TransactionCanceledException", [{"Code": "RequestLimitExceeded"}]), operation="op"
        )
        assert per_item.error_code == ErrorCode.RESOURCE_BUSY

    def test_mutations_top_level_contention_codes_still_busy(self) -> None:
        for code in sorted(TOP_LEVEL_TX_CONTENTION_CODES):
            assert classify_transaction_error(_client_error(code), operation="op").error_code == (
                ErrorCode.RESOURCE_BUSY
            )
