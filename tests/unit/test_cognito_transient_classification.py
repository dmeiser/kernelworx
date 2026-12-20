from typing import Any

import pytest
from botocore.exceptions import BotoCoreError, ClientError

from src.utils.cognito import COGNITO_TRANSIENT_ERROR_CODES, is_transient_cognito_error


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "boom"}}, "ListUsers")


@pytest.mark.parametrize("code", sorted(COGNITO_TRANSIENT_ERROR_CODES))
def test_known_transient_codes_are_retryable(code: str) -> None:
    assert is_transient_cognito_error(_client_error(code)) is True


def test_a_permanent_service_code_is_not_retryable() -> None:
    assert is_transient_cognito_error(_client_error("NotAuthorizedException")) is False


def test_a_transport_fault_is_retryable_without_a_service_code() -> None:
    assert is_transient_cognito_error(BotoCoreError()) is True


def test_a_non_botocore_exception_is_permanent() -> None:
    assert is_transient_cognito_error(RuntimeError("boom")) is False
    assert is_transient_cognito_error(ValueError("boom")) is False


def test_a_client_error_without_an_error_block_is_permanent() -> None:
    assert is_transient_cognito_error(ClientError({}, "ListUsers")) is False


def test_the_retry_wrapper_and_the_classifier_agree_on_the_same_set() -> None:
    import inspect

    from src.utils import cognito

    source = inspect.getsource(cognito.retry_on_transient_errors)
    assert "COGNITO_TRANSIENT_ERROR_CODES" in source
    assert "_RETRYABLE_CODES" not in source
    assert not hasattr(cognito, "_RETRYABLE_CODES")


def test_transport_faults_classify_as_retryable_for_the_deletion_paths() -> None:

    def classify(error: Any) -> bool:
        return is_transient_cognito_error(error)

    assert classify(BotoCoreError()) is True
