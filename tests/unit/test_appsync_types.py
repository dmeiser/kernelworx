from decimal import Decimal
from typing import Any, Dict

import pytest

from src.utils.appsync_types import get_caller_id, require_int
from src.utils.errors import AppError, ErrorCode


class TestGetCallerId:
    def test_returns_sub_from_identity(self) -> None:
        event: Dict[str, Any] = {"identity": {"sub": "user-123"}}
        assert get_caller_id(event) == "user-123"

    def test_returns_none_when_no_identity(self) -> None:
        event: Dict[str, Any] = {}
        assert get_caller_id(event) is None

    def test_returns_none_when_no_sub(self) -> None:
        event: Dict[str, Any] = {"identity": {}}
        assert get_caller_id(event) is None

    def test_returns_none_when_identity_is_null(self) -> None:
        event: Dict[str, Any] = {"identity": None}
        assert get_caller_id(event) is None


class TestRequireInt:
    def test_missing_raises(self) -> None:
        try:
            require_int({}, "x")
        except AppError as exc:
            assert exc.error_code == ErrorCode.INVALID_INPUT
        else:
            raise AssertionError("expected AppError")

    def test_invalid_raises(self) -> None:
        try:
            require_int({"x": "abc"}, "x")
        except AppError as exc:
            assert exc.error_code == ErrorCode.INVALID_INPUT
        else:
            raise AssertionError("expected AppError")

    def test_valid_returns_int(self) -> None:
        assert require_int({"x": "42"}, "x") == 42
        assert require_int({"x": 42}, "x") == 42
        assert require_int({"x": Decimal("42")}, "x") == 42
        assert require_int({"x": Decimal("42.0")}, "x") == 42

    @pytest.mark.parametrize(
        "value",
        [True, False, 1.9, 1.0, Decimal("1.9"), Decimal("NaN"), Decimal("Infinity"), "1.9", "abc", {"nested": 1}],
    )
    def test_non_integer_values_raise_invalid_input(self, value: Any) -> None:
        with pytest.raises(AppError) as raised:
            require_int({"x": value}, "x")
        assert raised.value.error_code == ErrorCode.INVALID_INPUT
        assert raised.value.message == "Argument 'x' must be an integer"
