"""Tests for src/utils/appsync_types.py - AppSync event type utilities."""

from decimal import Decimal
from typing import Any, Dict

from src.utils.appsync_types import as_cents, dollars_to_cents, get_caller_id, require_int, require_unit_number
from src.utils.errors import AppError, ErrorCode


class TestGetCallerId:
    """Tests for get_caller_id function."""

    def test_returns_sub_from_identity(self) -> None:
        """Test extracting sub from identity."""
        event: Dict[str, Any] = {"identity": {"sub": "user-123"}}
        assert get_caller_id(event) == "user-123"

    def test_returns_none_when_no_identity(self) -> None:
        """Test returns None when identity is missing."""
        event: Dict[str, Any] = {}
        assert get_caller_id(event) is None

    def test_returns_none_when_no_sub(self) -> None:
        """Test returns None when sub is missing."""
        event: Dict[str, Any] = {"identity": {}}
        assert get_caller_id(event) is None

    def test_returns_none_when_identity_is_null(self) -> None:
        """Test returns None instead of raising when identity is explicitly null.

        AppSync omits `identity` for an unauthenticated invocation, and the
        hand-inlined `event["identity"]["sub"]` dialect raised `KeyError` on
        exactly this shape.
        """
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


class TestRequireUnitNumber:
    """Tests for require_unit_number function."""

    def test_valid_returns_int(self) -> None:
        assert require_unit_number({"unitNumber": "42"}, "unitNumber") == 42

    def test_missing_or_invalid_raises(self) -> None:
        for args in ({}, {"unitNumber": 0}, {"unitNumber": "abc"}):
            try:
                require_unit_number(args, "unitNumber")
            except AppError as exc:
                assert exc.error_code == ErrorCode.INVALID_INPUT
            else:
                raise AssertionError(f"expected AppError for {args!r}")


class TestAsCents:
    """Tests for as_cents function (the *Cents money contract)."""

    def test_whole_int_cents(self) -> None:
        assert as_cents(1005) == 1005

    def test_whole_float_cents(self) -> None:
        assert as_cents(1005.0) == 1005

    def test_str_cents(self) -> None:
        assert as_cents("1005") == 1005

    def test_decimal_cents(self) -> None:
        assert as_cents(Decimal("1005")) == 1005

    def test_zero_is_money(self) -> None:
        assert as_cents(0) == 0

    def test_fractional_cent_is_not_money(self) -> None:
        assert as_cents(10.5) is None
        assert as_cents(Decimal("10.5")) is None

    def test_negative_is_not_money(self) -> None:
        assert as_cents(-1) is None
        assert as_cents("-1") is None

    def test_bool_is_not_money(self) -> None:
        # bool is an int subclass; a boolean price is never a price.
        assert as_cents(True) is None
        assert as_cents(False) is None

    def test_non_numeric_is_not_money(self) -> None:
        assert as_cents(None) is None
        assert as_cents("not a number") is None
        assert as_cents([1]) is None

    def test_non_finite_is_not_money(self) -> None:
        assert as_cents(float("nan")) is None
        assert as_cents(Decimal("NaN")) is None
        assert as_cents(Decimal("Infinity")) is None


class TestDollarsToCents:
    """Tests for dollars_to_cents (legacy dollar rows convert half-up)."""

    def test_whole_dollars(self) -> None:
        assert dollars_to_cents(10) == 1000

    def test_two_decimal_dollars(self) -> None:
        assert dollars_to_cents(10.05) == 1005

    def test_str_and_decimal(self) -> None:
        assert dollars_to_cents("10.05") == 1005
        assert dollars_to_cents(Decimal("10.05")) == 1005

    def test_float_noise_absorbed(self) -> None:
        # 0.1 + 0.2 style noise rounds half-up to the cent.
        assert dollars_to_cents(0.30000000000000004) == 30

    def test_rounds_half_up_to_the_cent(self) -> None:
        assert dollars_to_cents(10.005) == 1001
        assert dollars_to_cents(10.004) == 1000

    def test_zero_is_money(self) -> None:
        assert dollars_to_cents(0) == 0

    def test_negative_is_not_money(self) -> None:
        assert dollars_to_cents(-1) is None
        assert dollars_to_cents("-0.01") is None

    def test_bool_is_not_money(self) -> None:
        assert dollars_to_cents(True) is None

    def test_non_numeric_is_not_money(self) -> None:
        assert dollars_to_cents(None) is None
        assert dollars_to_cents("not a number") is None
        assert dollars_to_cents([1]) is None

    def test_non_finite_is_not_money(self) -> None:
        assert dollars_to_cents(float("nan")) is None
        assert dollars_to_cents(Decimal("NaN")) is None
        assert dollars_to_cents(Decimal("Infinity")) is None

    def test_extreme_magnitude_is_not_money(self) -> None:
        # 1e27 cannot be expressed at cent precision within the Decimal
        # context: quantize raises InvalidOperation, and the value is not
        # money -- None, never a leaked InvalidOperation.
        assert dollars_to_cents(Decimal("1e27")) is None
        assert dollars_to_cents("1e27") is None
        assert dollars_to_cents(1e27) is None
