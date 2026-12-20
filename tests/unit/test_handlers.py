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
