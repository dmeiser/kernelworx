import json
import logging
import os
import pathlib
import subprocess
import sys
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

from src.handlers import post_authentication, pre_signup, pre_token_generation
from src.utils.logging import mask_email


def _structured_records(capsys: Any) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for line in capsys.readouterr().out.splitlines():
        if line.strip().startswith("{"):
            records.append(json.loads(line))
    return records


def _assert_structured_records(records: List[Dict[str, Any]]) -> None:
    assert records, "no log records emitted"
    for record in records:
        assert record["correlationId"], "record missing correlationId"
        assert record["level"] in {"INFO", "WARNING", "ERROR", "DEBUG"}
        assert record["message"], "record missing message"
        assert "timestamp" in record


_ROOT_LOGGER_PROBE = """
import logging

for module in (
    "src.handlers.pre_signup",
    "src.handlers.post_authentication",
    "src.handlers.pre_token_generation",
):
    __import__(module)

root = logging.getLogger()
print(root.level, len(root.handlers))
"""


def test_trigger_imports_leave_the_root_logger_untouched() -> None:
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    env = dict(os.environ, PYTHONPATH=str(repo_root), AWS_DEFAULT_REGION="us-east-1")

    result = subprocess.run(
        [sys.executable, "-c", _ROOT_LOGGER_PROBE],
        capture_output=True,
        text=True,
        cwd=str(repo_root),
        env=env,
        check=True,
    )
    level, handler_count = result.stdout.strip().split()

    assert int(level) == logging.WARNING, f"importing the triggers reconfigured the root logger to level {level}"
    assert int(handler_count) == 0, "importing the triggers attached handlers to the root logger"


def test_pre_signup_emits_structured_json_records(capsys: Any) -> None:
    event: Dict[str, Any] = {
        "version": "1",
        "triggerSource": "PreSignUp_SignUp",
        "userPoolId": "us-east-1_TEST123",
        "userName": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
        "request": {"userAttributes": {"email": "user@example.com"}},
        "response": {},
    }

    result = pre_signup.lambda_handler(event, MagicMock())

    assert result is event
    records = _structured_records(capsys)
    _assert_structured_records(records)
    assert any(record["message"] == "Pre-signup trigger invoked" for record in records)


def test_pre_signup_native_signup_log_record_has_no_clear_text_email(capsys: Any) -> None:
    email = "victim@example.com"
    event: Dict[str, Any] = {
        "version": "1",
        "triggerSource": "PreSignUp_SignUp",
        "userPoolId": "us-east-1_TEST123",
        "userName": email,
        "request": {"userAttributes": {"email": email}},
        "response": {},
    }

    result = pre_signup.lambda_handler(event, MagicMock())

    assert result is event
    records = _structured_records(capsys)
    invoked = [record for record in records if record["message"] == "Pre-signup trigger invoked"]
    assert invoked, "invocation record not emitted"
    assert invoked[0]["username"] == mask_email(email)
    for record in records:
        assert record["correlationId"], "record missing correlationId"
        assert record["level"] == "INFO"
        for key, value in record.items():
            if isinstance(value, str):
                assert email not in value, f"clear-text email leaked in field {key}"


def test_pre_signup_invocation_log_never_emits_a_clear_text_email(capsys: Any) -> None:
    address = "signer@example.com"
    event: Dict[str, Any] = {
        "version": "1",
        "triggerSource": "PreSignUp_SignUp",
        "userPoolId": "us-east-1_TEST123",
        "userName": address,
        "request": {"userAttributes": {"email": address}},
        "response": {},
    }

    assert pre_signup.lambda_handler(event, MagicMock()) is event

    invoked = [r for r in _structured_records(capsys) if r["message"] == "Pre-signup trigger invoked"]
    assert invoked, "invocation record not emitted"
    record = invoked[0]
    assert address not in json.dumps(record), f"clear-text email leaked into log record: {record}"
    assert record["level"] == "INFO"
    assert record["correlationId"]


def test_post_authentication_emits_structured_json_records(capsys: Any, dynamodb_table: Any) -> None:
    event: Dict[str, Any] = {
        "version": "1",
        "triggerSource": "PostAuthentication_Authentication",
        "userPoolId": "us-east-1_TEST123",
        "userName": "google_123456789",
        "request": {
            "userAttributes": {
                "sub": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
                "email": "user@example.com",
            },
        },
        "response": {},
    }

    result = post_authentication.lambda_handler(event, MagicMock())

    assert result == event
    records = _structured_records(capsys)
    _assert_structured_records(records)
    assert any(record["message"] == "Account bootstrap trigger invoked" for record in records)


def test_pre_token_generation_emits_structured_json_records(capsys: Any) -> None:
    event: Dict[str, Any] = {
        "version": "2",
        "triggerSource": "TokenGeneration_Authentication",
        "userPoolId": "us-east-1_TEST123",
        "userName": "Google_1234567890",
        "request": {
            "userAttributes": {
                "sub": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
                "identities": ('[{"providerName":"Google","providerType":"Google","userId":"1234567890"}]'),
            },
        },
        "response": {},
    }

    with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
        pre_token_generation.lambda_handler(event, MagicMock())

    mock_client.assert_not_called()
    records = _structured_records(capsys)
    _assert_structured_records(records)
    assert any(record["message"] == "pre-token-generation: federated identity -> mfa=false" for record in records)


def test_pre_token_generation_emits_structured_traceback_on_lookup_failure(capsys: Any) -> None:
    event: Dict[str, Any] = {
        "version": "2",
        "triggerSource": "TokenGeneration_Authentication",
        "userPoolId": "us-east-1_TEST123",
        "userName": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
        "request": {
            "userAttributes": {
                "sub": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
            },
        },
        "response": {},
    }

    with patch("src.handlers.pre_token_generation._cognito_client") as mock_client:
        mock_client.return_value.admin_get_user.side_effect = Exception("cognito down")
        result = pre_token_generation.lambda_handler(event, MagicMock())

    assert result == event

    records = _structured_records(capsys)
    _assert_structured_records(records)
    failures = [
        record
        for record in records
        if record["message"] == "pre-token-generation: AdminGetUser failed; setting mfa=false (fail-closed)"
    ]
    assert failures, "fail-closed AdminGetUser warning not emitted"
    assert "traceback" in failures[0]
    assert "cognito down" in failures[0]["traceback"]
