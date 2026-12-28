"""Tests for validation utilities."""

import pytest

from src.utils.errors import AppError, ErrorCode
from src.utils.validation import (
    _ASCII_ZIP_RE,
    ASCII_ZIP_RE,
    MAX_PHONE_LENGTH,
    MAX_UNIT_NUMBER,
    normalize_optional_us_phone,
    normalize_us_phone,
    validate_unit_number,
)


class TestValidateUnitNumber:
    """Tests for validate_unit_number function."""

    def test_valid_positive_integer(self) -> None:
        """Test that a positive integer is returned."""
        result = validate_unit_number(42)
        assert result == 42

    def test_valid_positive_integer_string(self) -> None:
        """Test that a positive integer string is converted."""
        result = validate_unit_number("123")
        assert result == 123

    def test_zero_raises_error(self) -> None:
        """Test that zero is rejected."""
        with pytest.raises(AppError) as exc_info:
            validate_unit_number(0)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "positive" in exc_info.value.message

    def test_negative_raises_error(self) -> None:
        """Test that negative values are rejected."""
        with pytest.raises(AppError) as exc_info:
            validate_unit_number(-5)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert "positive" in exc_info.value.message

    def test_invalid_string_raises_error(self) -> None:
        """Test that non-numeric strings are rejected."""
        with pytest.raises(AppError) as exc_info:
            validate_unit_number("abc")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT

    def test_non_numeric_type_raises_error(self) -> None:
        """Test that a non-numeric, non-string type is rejected as INVALID_INPUT."""
        with pytest.raises(AppError) as exc_info:
            validate_unit_number(["1"])
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT

    def test_optional_missing_returns_none(self) -> None:
        """Test that None returns None when not required."""
        result = validate_unit_number(None)
        assert result is None

    def test_optional_empty_string_returns_none(self) -> None:
        """Test that empty string returns None when not required."""
        result = validate_unit_number("")
        assert result is None

    def test_required_missing_raises_error(self) -> None:
        """Test that None raises error when required."""
        with pytest.raises(AppError) as exc_info:
            validate_unit_number(None, required=True)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT

    @pytest.mark.parametrize("bad_value", [True, False, 1.5, float("nan"), float("inf"), float("-inf")])
    def test_rejects_bool_and_invalid_float(self, bad_value: object) -> None:
        with pytest.raises(AppError) as exc_info:
            validate_unit_number(bad_value)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT

    def test_accepts_finite_integral_float(self) -> None:
        result = validate_unit_number(4.0)
        assert result == 4
        assert type(result) is int

    def test_unit_number_upper_bound(self) -> None:
        assert MAX_UNIT_NUMBER == 999_999
        assert validate_unit_number(MAX_UNIT_NUMBER) == MAX_UNIT_NUMBER
        with pytest.raises(AppError) as exc_info:
            validate_unit_number(MAX_UNIT_NUMBER + 1)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        assert str(MAX_UNIT_NUMBER) in exc_info.value.message


class TestZipAndPhoneValidation:
    def test_ascii_zip_regex_aliases_and_matches(self) -> None:
        assert _ASCII_ZIP_RE is ASCII_ZIP_RE
        for valid in ("80202", "80202-1234", "80202 1234", "802021234"):
            assert ASCII_ZIP_RE.fullmatch(valid)
        for invalid in ("8020", "80202--1234", "abcde", "\uff18\uff10\uff12\uff10\uff12"):
            assert not ASCII_ZIP_RE.fullmatch(invalid)

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("5551234567", "+15551234567"),
            ("(555) 123-4567", "+15551234567"),
            ("1-800-555-1234", "+18005551234"),
        ],
    )
    def test_normalize_us_phone_valid(self, raw: str, expected: str) -> None:
        assert normalize_us_phone(raw) == expected

    @pytest.mark.parametrize(
        "bad",
        [
            "12345",
            "2225551234567",
            "\uff15\uff15\uff15\uff11\uff12\uff13\uff14\uff15\uff16\uff17",
            "1" * (MAX_PHONE_LENGTH + 1),
            " " * (MAX_PHONE_LENGTH + 1) + "5551234567",
        ],
    )
    def test_normalize_us_phone_invalid(self, bad: str) -> None:
        with pytest.raises(AppError) as exc:
            normalize_us_phone(bad)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    def test_normalize_optional_us_phone(self) -> None:
        assert normalize_optional_us_phone(None) is None
        assert normalize_optional_us_phone("   ") is None
        assert normalize_optional_us_phone("555-123-4567") == "+15551234567"
        with pytest.raises(AppError) as bad_type:
            normalize_optional_us_phone(5551234567, type_error="customerPhone must be a string")
        assert bad_type.value.message == "customerPhone must be a string"
        with pytest.raises(AppError) as too_long:
            normalize_optional_us_phone(" " * (MAX_PHONE_LENGTH + 1))
        assert too_long.value.error_code == ErrorCode.INVALID_INPUT
