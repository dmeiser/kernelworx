from typing import Any, Dict

from src.utils.errors import AppError, ErrorCode
from src.utils.handlers import lambda_handler


class TestLambdaHandlerDecorator:
    def test_app_error_returns_structured_payload(self) -> None:
        original = AppError(ErrorCode.NOT_FOUND, "User not found", {"userId": "u1"})

        @lambda_handler
        def handler(event: Dict[str, Any], context: Any) -> Any:
            raise original

        result = handler({}, None)

        assert result == {
            "__isError": True,
            "errorCode": ErrorCode.NOT_FOUND,
            "message": "User not found",
        }

    def test_app_error_forwards_only_authorized_operation_too_large_details(self) -> None:
        original = AppError(
            ErrorCode.CONFLICT,
            "Too large",
            {
                "subcode": ErrorCode.OPERATION_TOO_LARGE,
                "plannedActions": 95,
                "maxActions": 90,
                "reduction": "Split the operation",
                "internalHint": "secret-table-name",
            },
        )

        @lambda_handler
        def handler(event: Dict[str, Any], context: Any) -> Any:
            raise original

        result = handler({}, None)

        assert result == {
            "__isError": True,
            "errorCode": ErrorCode.CONFLICT,
            "message": "Too large",
            "details": {
                "subcode": ErrorCode.OPERATION_TOO_LARGE,
                "plannedActions": 95,
                "maxActions": 90,
                "reduction": "Split the operation",
            },
        }

    def test_app_error_forwards_only_subcode_for_unit_and_payment_method_errors(self) -> None:
        cases = [
            (
                ErrorCode.INVALID_INPUT,
                {"subcode": "DUPLICATE_UNIT_METADATA", "existingUnitCount": 3},
                "DUPLICATE_UNIT_METADATA",
            ),
            (
                ErrorCode.CONFLICT,
                {"subcode": "DUPLICATE_PAYMENT_METHOD_NAME", "internal": "drop"},
                "DUPLICATE_PAYMENT_METHOD_NAME",
            ),
            (
                ErrorCode.CONFLICT,
                {"subcode": "PAYMENT_METHOD_LIMIT_REACHED", "activeMethods": 20},
                "PAYMENT_METHOD_LIMIT_REACHED",
            ),
            (
                ErrorCode.CONFLICT,
                {"subcode": "VERSION_MISMATCH", "expectedVersion": 1, "currentVersion": 2},
                "VERSION_MISMATCH",
            ),
            (
                ErrorCode.CONFLICT,
                {"subcode": "STALE_SALE_REVISION", "revision": 3, "expectedRevision": 2},
                "STALE_SALE_REVISION",
            ),
            (
                ErrorCode.CONFLICT,
                {"subcode": "WE_OWE_VERSION_STALE", "we_owe_id": "WO#1", "currentVersion": 4},
                "WE_OWE_VERSION_STALE",
            ),
        ]
        for error_code, details, expected_subcode in cases:

            @lambda_handler
            def handler(event: Dict[str, Any], context: Any) -> Any:
                raise AppError(error_code, "Refused", details)

            result = handler({}, None)
            assert result == {
                "__isError": True,
                "errorCode": error_code,
                "message": "Refused",
                "details": {"subcode": expected_subcode},
            }

    def test_app_error_strips_unauthorized_or_mismatched_details(self) -> None:
        cases = [
            (ErrorCode.CONFLICT, {"subcode": "INTERNAL_DIAGNOSTIC", "reason": "boom"}),
            (ErrorCode.NOT_FOUND, {"subcode": ErrorCode.OPERATION_TOO_LARGE}),
            (ErrorCode.CONFLICT, {"subcode": 123}),
        ]
        for error_code, details in cases:

            @lambda_handler
            def handler(event: Dict[str, Any], context: Any) -> Any:
                raise AppError(error_code, "Refused", details)

            result = handler({}, None)
            assert result == {
                "__isError": True,
                "errorCode": error_code,
                "message": "Refused",
            }

    def test_generic_exception_returns_internal_error_payload(self) -> None:

        @lambda_handler
        def handler(event: Dict[str, Any], context: Any) -> Any:
            raise ValueError("boom")

        result = handler({}, None)

        assert result == {
            "__isError": True,
            "errorCode": ErrorCode.INTERNAL_ERROR,
            "message": "Failed to execute handler",
        }

    def test_custom_error_message_used(self) -> None:

        @lambda_handler(error_message="Failed to list users")
        def handler(event: Dict[str, Any], context: Any) -> Any:
            raise RuntimeError("db down")

        result = handler({}, None)

        assert result == {
            "__isError": True,
            "errorCode": ErrorCode.INTERNAL_ERROR,
            "message": "Failed to list users",
        }

    def test_normal_return_value_unchanged(self) -> None:

        @lambda_handler
        def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
            return {"result": event["value"]}

        result = handler({"value": 42}, None)

        assert result == {"result": 42}

    def test_error_log_names_the_function(self, capsys: Any) -> None:
        import json

        @lambda_handler(error_message="Failed to do the thing")
        def my_failing_handler(event: Dict[str, Any], context: Any) -> Any:
            raise RuntimeError("kaput")

        result = my_failing_handler({}, None)

        assert result["__isError"] is True
        log_line = capsys.readouterr().out.strip()
        entry = json.loads(log_line)
        assert entry["level"] == "ERROR"
        assert entry["message"] == "Unexpected error in my_failing_handler"
        assert entry["error"] == "kaput"

    def test_denial_app_error_logs_warning_without_payload_or_details(self, capsys: Any) -> None:
        import json

        @lambda_handler
        def guarded_handler(event: Dict[str, Any], context: Any) -> Any:
            raise AppError(
                ErrorCode.RATE_LIMIT_EXCEEDED,
                "Too many attempts",
                {"subcode": "INVITE_REDEMPTION_THROTTLE", "window": "2026-12-22T23"},
            )

        secret_code = "SECRET-INVITE-CODE"
        result = guarded_handler(
            {"info": {"fieldName": "redeemUnitInvite"}, "arguments": {"input": {"inviteCode": secret_code}}},
            None,
        )

        assert result["errorCode"] == ErrorCode.RATE_LIMIT_EXCEEDED
        raw_out = capsys.readouterr().out
        assert secret_code not in raw_out
        assert "INVITE_REDEMPTION_THROTTLE" not in raw_out
        entry = json.loads(raw_out.strip())
        assert entry["level"] == "WARNING"
        assert entry["message"] == "Request denied in guarded_handler"
        assert entry["error_code"] == ErrorCode.RATE_LIMIT_EXCEEDED
        assert entry["field_name"] == "redeemUnitInvite"

    def test_denial_app_error_without_field_name_logs_warning(self, capsys: Any) -> None:
        import json

        @lambda_handler
        def guarded_handler(event: Dict[str, Any], context: Any) -> Any:
            raise AppError(ErrorCode.UNAUTHORIZED, "Sign in required")

        result = guarded_handler({"info": "not-a-dict"}, None)

        assert result["errorCode"] == ErrorCode.UNAUTHORIZED
        entry = json.loads(capsys.readouterr().out.strip())
        assert entry["level"] == "WARNING"
        assert entry["error_code"] == ErrorCode.UNAUTHORIZED
        assert "field_name" not in entry

    def test_non_denial_app_error_does_not_log_warning(self, capsys: Any) -> None:
        @lambda_handler
        def lookup_handler(event: Dict[str, Any], context: Any) -> Any:
            raise AppError(ErrorCode.NOT_FOUND, "Missing")

        result = lookup_handler({}, None)

        assert result["errorCode"] == ErrorCode.NOT_FOUND
        assert capsys.readouterr().out.strip() == ""
