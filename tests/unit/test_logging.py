import json
import logging
from decimal import Decimal
from typing import Any, Dict, List

from src.utils.logging import StructuredLogger, get_correlation_id, mask_email


class TestStructuredLogger:
    def test_logger_initialization(self) -> None:
        logger = StructuredLogger("test", "test-id-123")

        assert logger.correlation_id == "test-id-123"

    def test_logger_generates_correlation_id(self) -> None:
        logger = StructuredLogger("test")

        assert logger.correlation_id is not None
        assert len(logger.correlation_id) > 0

    def test_info_logs_json(self, capsys: Any) -> None:
        logger = StructuredLogger("test", "test-id")

        logger.info("Test message", key="value")

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert log_entry["level"] == "INFO"
        assert log_entry["message"] == "Test message"
        assert log_entry["correlationId"] == "test-id"
        assert log_entry["key"] == "value"
        assert "timestamp" in log_entry

    def test_warning_logs_json(self, capsys: Any) -> None:
        logger = StructuredLogger("test", "test-id")

        logger.warning("Warning message", code=123)

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert log_entry["level"] == "WARNING"
        assert log_entry["message"] == "Warning message"
        assert log_entry["code"] == 123

    def test_error_logs_json(self, capsys: Any) -> None:
        logger = StructuredLogger("test", "test-id")

        logger.error("Error message", error="details")

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert log_entry["level"] == "ERROR"
        assert log_entry["message"] == "Error message"
        assert log_entry["error"] == "details"

    def test_debug_logs_json(self, capsys: Any) -> None:
        logger = StructuredLogger("test-debug", "test-id")
        logger.logger.setLevel("DEBUG")

        logger.debug("Debug message", data={"key": "value"})

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert log_entry["level"] == "DEBUG"
        assert log_entry["message"] == "Debug message"

    def test_none_values_filtered(self, capsys: Any) -> None:
        logger = StructuredLogger("test", "test-id")

        logger.info("Test", value=None, other="present")

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert "value" not in log_entry
        assert log_entry["other"] == "present"

    def test_disabled_level_does_not_output(self, capsys: Any) -> None:
        logger = StructuredLogger("disabled-test", "test-id")
        logger.logger.setLevel(40)

        logger.info("Should not appear")

        captured = capsys.readouterr()
        assert captured.out.strip() == ""

    def test_default_level_is_info(self, capsys: Any) -> None:
        logger = StructuredLogger("default-level-test", "test-id")

        logger.debug("Should not appear by default")
        logger.info("Should appear by default")

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())
        assert log_entry["message"] == "Should appear by default"

    def test_serializes_non_json_serializable_kwargs(self, capsys: Any) -> None:
        logger = StructuredLogger("test", "test-id")

        logger.info("Total price", total=Decimal("100.50"))

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert log_entry["message"] == "Total price"
        assert log_entry["total"] == "100.50"

    def test_extra_dict_merged(self, capsys: Any) -> None:
        logger = StructuredLogger("extra-test", "test-id")

        logger.info("Test", extra={"service": "test-service"})

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert log_entry["service"] == "test-service"

    def test_exc_info_true_adds_traceback(self, capsys: Any) -> None:
        logger = StructuredLogger("exc-true-test", "test-id")

        try:
            raise ValueError("boom")
        except ValueError:
            logger.error("Oops", exc_info=True)

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert log_entry["message"] == "Oops"
        assert "traceback" in log_entry
        assert "ValueError: boom" in log_entry["traceback"]

    def test_exc_info_exception_instance_adds_traceback(self, capsys: Any) -> None:
        logger = StructuredLogger("exc-instance-test", "test-id")

        err = ValueError("instance boom")
        logger.error("Oops", exc_info=err)

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert "traceback" in log_entry
        assert "ValueError: instance boom" in log_entry["traceback"]

    def test_exc_info_tuple_none_does_not_add_traceback(self, capsys: Any) -> None:
        logger = StructuredLogger("exc-none-test", "test-id")

        logger.error("Oops", exc_info=(None, None, None))

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert "traceback" not in log_entry
        assert log_entry["message"] == "Oops"

    def test_non_standard_level_falls_back_to_info(self, capsys: Any) -> None:
        logger = StructuredLogger("custom-level-test", "test-id")

        logger._log("CUSTOM", "Custom level message")

        captured = capsys.readouterr()
        log_entry = json.loads(captured.out.strip())

        assert log_entry["level"] == "CUSTOM"
        assert log_entry["message"] == "Custom level message"

    def test_output_reaches_handlers_on_logging_chain(self) -> None:
        logger = StructuredLogger("chain-test", "test-id")

        received: List[logging.LogRecord] = []

        class CaptureHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                received.append(record)

        capture = CaptureHandler()
        root_logger = logging.getLogger()
        root_logger.addHandler(capture)
        try:
            logger.info("Handler chain message")
        finally:
            root_logger.removeHandler(capture)

        assert len(received) == 1
        assert received[0].levelno == logging.INFO
        log_entry = json.loads(received[0].getMessage())
        assert log_entry["message"] == "Handler chain message"
        assert log_entry["correlationId"] == "test-id"


class TestGetCorrelationId:
    def test_extract_from_appsync_request_context(self) -> None:
        event = {"requestContext": {"requestId": "appsync-request-123"}}

        correlation_id = get_correlation_id(event)

        assert correlation_id == "appsync-request-123"

    def test_extract_from_custom_header(self) -> None:
        event = {"request": {"headers": {"x-correlation-id": "custom-id-456"}}}

        correlation_id = get_correlation_id(event)

        assert correlation_id == "custom-id-456"

    def test_generate_new_id_if_not_found(self) -> None:
        event: Dict[str, Any] = {}

        correlation_id = get_correlation_id(event)

        assert correlation_id is not None
        assert len(correlation_id) > 0

    def test_appsync_context_takes_precedence(self) -> None:
        event = {
            "requestContext": {"requestId": "appsync-123"},
            "request": {"headers": {"x-correlation-id": "header-456"}},
        }

        correlation_id = get_correlation_id(event)

        assert correlation_id == "appsync-123"


class TestSensitiveKeyRedaction:
    def test_email_extra_is_masked(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-email", "test-id")

        logger.info("Account lookup", email="user@example.com")

        log_entry = json.loads(capsys.readouterr().out.strip())
        assert log_entry["email"] == "u***@example.com"

    def test_username_extra_is_masked(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-username", "test-id")

        logger.info("Federated link", username="person@example.com")

        log_entry = json.loads(capsys.readouterr().out.strip())
        assert log_entry["username"] == "p***@example.com"

    def test_email_extra_from_extra_dict_is_masked(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-extra-dict", "test-id")

        logger.info("Signup", extra={"email": "user@example.com", "provider": "Google"})

        log_entry = json.loads(capsys.readouterr().out.strip())
        assert log_entry["email"] == "u***@example.com"
        assert log_entry["provider"] == "Google"

    def test_non_email_sensitive_keys_are_replaced(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-others", "test-id")

        logger.info(
            "Order payload",
            phone="+15555550123",
            customerPhone="+15555550124",
            address="1 Main St",
            qrCodeUrl="payment-qr-codes/account-1/venmo.png",
            password="hunter2",
        )

        log_entry = json.loads(capsys.readouterr().out.strip())
        for key in ("phone", "customerPhone", "address", "qrCodeUrl", "password"):
            assert log_entry[key] == "***"

    def test_already_masked_email_stays_masked(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-idempotent", "test-id")

        logger.info("Deleted user", email=mask_email("user@example.com"))

        log_entry = json.loads(capsys.readouterr().out.strip())
        assert log_entry["email"] == "u***@example.com"

    def test_keys_named_mask_are_left_alone(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-mask-key", "test-id")

        logger.info("Deleted user", maskedEmail="u***@example.com")

        log_entry = json.loads(capsys.readouterr().out.strip())
        assert log_entry["maskedEmail"] == "u***@example.com"

    def test_non_string_sensitive_value_is_fully_masked(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-non-string", "test-id")

        logger.info("Contact", email={"address": "user@example.com"})

        log_entry = json.loads(capsys.readouterr().out.strip())
        assert log_entry["email"] == "***"

    def test_similar_but_ordinary_keys_are_not_redacted(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-similar", "test-id")

        logger.info("Order", emailVerified=True, order_id="ORDER#123")

        log_entry = json.loads(capsys.readouterr().out.strip())
        assert log_entry["emailVerified"] is True
        assert log_entry["order_id"] == "ORDER#123"

    def test_caller_dict_is_not_mutated(self) -> None:
        logger = StructuredLogger("redact-no-mutate", "test-id")

        payload = {"email": "user@example.com", "nested": {"password": "hunter2"}}
        logger.info("Signup", extra=payload)

        assert payload == {"email": "user@example.com", "nested": {"password": "hunter2"}}

    def test_nested_dict_values_are_redacted(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-nested", "test-id")

        logger.info(
            "Nested payload",
            payload={"user": {"Email": "user@example.com", "name": "Jane"}, "Password": "hunter2"},
        )

        log_entry = json.loads(capsys.readouterr().out.strip())
        assert log_entry["payload"] == {"user": {"Email": "u***@example.com", "name": "Jane"}, "Password": "***"}

    def test_sensitive_keys_inside_lists_are_redacted(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-list", "test-id")

        logger.info("Batch", items=[{"email": "user@example.com"}, {"order_id": "ORDER#123"}])

        log_entry = json.loads(capsys.readouterr().out.strip())
        assert log_entry["items"] == [{"email": "u***@example.com"}, {"order_id": "ORDER#123"}]

    def test_shared_campaign_code_is_redacted(self, capsys: Any) -> None:
        logger = StructuredLogger("redact-shared-code", "test-id")

        logger.info("Share", sharedCampaignCode="SECRET-CODE-123")

        log_entry = json.loads(capsys.readouterr().out.strip())
        assert log_entry["sharedCampaignCode"] == "***"


class TestMaskEmail:
    def test_masks_local_part(self) -> None:
        assert mask_email("user@example.com") == "u***@example.com"

    def test_masks_single_character_local_part(self) -> None:
        assert mask_email("a@example.com") == "***@example.com"

    def test_returns_masked_for_missing_at(self) -> None:
        assert mask_email("not-an-email") == "***"

    def test_returns_masked_for_none(self) -> None:
        assert mask_email(None) == "***"

    def test_returns_masked_for_empty_local_part(self) -> None:
        assert mask_email("@example.com") == "***@example.com"
