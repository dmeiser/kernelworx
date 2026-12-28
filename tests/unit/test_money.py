import ast
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from src.domain.money import (
    MAX_PRICE_CENTS,
    SplitAllocation,
    apply_rounding_assignments,
    compute_line_subtotal_cents,
    format_cents,
    format_cents_decimal,
    normalize_currency_input,
    parse_dollars_to_cents,
    parse_request_cents,
    parse_stored_cents,
    split_pool_equal,
    split_pool_time_worked,
)
from src.utils.errors import AppError, ErrorCode

DOMAIN_DIR = Path(__file__).resolve().parents[2] / "src" / "domain"


def test_domain_has_no_boto_imports() -> None:
    py_files = sorted(DOMAIN_DIR.rglob("*.py"))
    assert py_files
    forbidden = {"boto3", "botocore"}
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, f"{path} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, f"{path} imports {node.module}"


class TestParseRequestCents:
    def test_accepts_positive_int(self) -> None:
        assert parse_request_cents(3000) == 3000

    def test_zero_handling(self) -> None:
        assert parse_request_cents(0, allow_zero=True) == 0
        with pytest.raises(AppError) as exc:
            parse_request_cents(0)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    def test_max_cents(self) -> None:
        assert parse_request_cents(500, max_cents=500) == 500
        with pytest.raises(AppError) as exc:
            parse_request_cents(501, max_cents=500)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
        assert exc.value.message == "cents must not exceed 500"

    @pytest.mark.parametrize("bad_value", [True, False, 1.5, 30.0, "3000", None, -1, Decimal("10")])
    def test_rejects_invalid_values(self, bad_value: Any) -> None:
        with pytest.raises(AppError) as exc:
            parse_request_cents(bad_value, allow_zero=True)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT


class TestParseDollarsToCents:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (12, 12),
            (Decimal("3.20"), Decimal("3.20")),
            ("  $30.00  ", "30.00"),
            ("$ 1,250.00", "1250.00"),
            ("1,250", "1250"),
            ("-1,250.00", "-1250.00"),
            ("-$5.00", "-5.00"),
            ("+$5.00", "+5.00"),
            ("-$1,250.00", "-1250.00"),
            ("+$1,250.00", "+1250.00"),
            ("- $5.00", "-5.00"),
            ("12.50", "12.50"),
        ],
    )
    def test_normalize_currency_input_valid(self, raw: Any, expected: Any) -> None:
        assert normalize_currency_input(raw) == expected

    @pytest.mark.parametrize(
        "bad",
        [
            "30,00",
            "1,23.00",
            ",500",
            "1,,000",
            "1,2345.00",
            " " * 65 + "1.00",
            "1_000.00",
            "\u0661\u0660.00",
            "\uff11\uff10.00",
            "-$-5.00",
            "-$",
        ],
    )
    def test_normalize_currency_input_rejects_bad_commas(self, bad: str) -> None:
        with pytest.raises(AppError) as exc:
            normalize_currency_input(bad)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
        assert exc.value.message == "Price must be a valid number"

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (0, 0),
            ("0", 0),
            ("0.00", 0),
            (5, 500),
            ("5.5", 550),
            ("12.34", 1234),
            ("  19.99  ", 1999),
            ("$30.00", 3000),
            ("+$5.00", 500),
            ("  $ 1,250.00  ", 125_000),
            ("+$1,250.00", 125_000),
            ("1,250.00", 125_000),
            (Decimal("3.20"), 320),
            (MAX_PRICE_CENTS / 100, MAX_PRICE_CENTS),
            ("999999.99", MAX_PRICE_CENTS),
            ("1.500", 150),
            ("0e-10000000", 0),
            ("0e1000000", 0),
        ],
    )
    def test_accepts_valid_amounts(self, value: Any, expected: int) -> None:
        assert parse_dollars_to_cents(value) == expected

    def test_allow_zero_false(self) -> None:
        with pytest.raises(AppError) as exc:
            parse_dollars_to_cents("0", allow_zero=False)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
        assert exc.value.message == "Price must be positive"
        with pytest.raises(AppError) as exc_neg:
            parse_dollars_to_cents("-0.01", allow_zero=True)
        assert exc_neg.value.error_code == ErrorCode.INVALID_INPUT
        assert exc_neg.value.message == "Price must be non-negative"
        with pytest.raises(AppError) as exc_neg_sym:
            parse_dollars_to_cents("-$5.00", allow_zero=True)
        assert exc_neg_sym.value.error_code == ErrorCode.INVALID_INPUT
        assert exc_neg_sym.value.message == "Price must be non-negative"
        assert parse_dollars_to_cents("-$5.00", allow_negative=True) == -500
        assert parse_dollars_to_cents("-$1,250.00", allow_negative=True) == -125_000
        with pytest.raises(AppError) as exc_zero_neg:
            parse_dollars_to_cents("0", allow_zero=False, allow_negative=True)
        assert exc_zero_neg.value.message == "Price must be non-zero"
        with pytest.raises(AppError) as exc_neg_max:
            parse_dollars_to_cents("-$1000000.00", allow_negative=True)
        assert exc_neg_max.value.message == "Price must not exceed $999,999.99"
        assert parse_dollars_to_cents("0.01", allow_zero=False) == 1

    @pytest.mark.parametrize(
        "bad_value",
        [
            None,
            True,
            False,
            "",
            "   ",
            "abc",
            "$$30.00",
            "30,00",
            "1,23.00",
            "9" * 65,
            int("9" * 65),
            " " * 65 + "1.00",
            "1_000.00",
            "\u0661\u0660.00",
            "NaN",
            "Infinity",
            "-Infinity",
            "-0.01",
            -1,
            "1.999",
            "0.001",
            "1000000.00",
            "1." + ("0" * 27) + "1",
            "1e1000000",
            "-1e1000000",
            "1e-10000000",
        ],
    )
    def test_rejects_invalid_amounts(self, bad_value: Any) -> None:
        with pytest.raises(AppError) as exc:
            parse_dollars_to_cents(bad_value)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    def test_custom_max_cents(self) -> None:
        assert parse_dollars_to_cents("10.00", max_cents=1000) == 1000
        with pytest.raises(AppError) as exc:
            parse_dollars_to_cents("10.01", max_cents=1000)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
        assert exc.value.message == "Price must not exceed $10.00"
        with pytest.raises(AppError) as exc_default_max:
            parse_dollars_to_cents("1000000.00")
        assert exc_default_max.value.message == "Price must not exceed $999,999.99"
        assert parse_dollars_to_cents("1000000.00", max_cents=None) == 100_000_000
        assert parse_dollars_to_cents("9999999999999999.99", max_cents=None) == 999_999_999_999_999_999
        for bad_unbounded in ("1e1000000", "10000000000000000.00", "NaN"):
            with pytest.raises(AppError) as exc_unbounded:
                parse_dollars_to_cents(bad_unbounded, max_cents=None)
            assert exc_unbounded.value.error_code == ErrorCode.INVALID_INPUT
            assert exc_unbounded.value.message == "Price must be a valid number"
        with pytest.raises(AppError) as exc_neg:
            parse_dollars_to_cents("-1e1000000", allow_zero=False)
        assert exc_neg.value.error_code == ErrorCode.INVALID_INPUT
        assert exc_neg.value.message == "Price must be positive"
        assert parse_dollars_to_cents("0e-10000000", allow_zero=True) == 0
        with pytest.raises(AppError) as exc_zero:
            parse_dollars_to_cents("0e-10000000", allow_zero=False)
        assert exc_zero.value.error_code == ErrorCode.INVALID_INPUT
        assert exc_zero.value.message == "Price must be positive"


class TestParseStoredCents:
    def test_accepts_none_int_and_integral_decimal(self) -> None:
        assert parse_stored_cents(None) == 0
        assert parse_stored_cents(None, default=42) == 42
        assert parse_stored_cents(2500) == 2500
        assert parse_stored_cents(-100) == -100
        assert parse_stored_cents(Decimal("3000")) == 3000
        assert parse_stored_cents(Decimal("-50.00")) == -50

    @pytest.mark.parametrize(
        "bad_value",
        [True, False, 12.0, "100", Decimal("10.5"), Decimal("NaN"), Decimal("Infinity"), object()],
    )
    def test_rejects_invalid_stored_values(self, bad_value: Any) -> None:
        with pytest.raises(AppError) as exc:
            parse_stored_cents(bad_value)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT


class TestFormattingAndSubtotals:
    def test_format_cents(self) -> None:
        assert format_cents(3000) == "$30.00"
        assert format_cents(-100) == "-$1.00"
        assert format_cents(0) == "$0.00"
        assert format_cents(5) == "$0.05"
        assert format_cents(-5) == "-$0.05"
        assert format_cents(Decimal("2500")) == "$25.00"
        assert format_cents(Decimal("-105.00")) == "-$1.05"
        assert format_cents(99_999_999) == "$999,999.99"

    def test_format_cents_decimal(self) -> None:
        assert format_cents_decimal(3000) == "30.00"
        assert format_cents_decimal(-100) == "-1.00"
        assert format_cents_decimal(0) == "0.00"
        assert format_cents_decimal(7) == "0.07"
        assert format_cents_decimal(Decimal("2500")) == "25.00"
        assert format_cents_decimal(Decimal("-105")) == "-1.05"
        assert format_cents_decimal(99_999_999) == "999999.99"

    @pytest.mark.parametrize(
        "bad_value",
        [True, False, None, 12.5, 12.0, "100", Decimal("10.5"), Decimal("NaN"), Decimal("Infinity")],
    )
    def test_format_rejects_non_int(self, bad_value: Any) -> None:
        with pytest.raises(AppError) as exc:
            format_cents(bad_value)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    def test_compute_line_subtotal_cents(self) -> None:
        assert compute_line_subtotal_cents(3000, 3) == 9000
        assert compute_line_subtotal_cents(0, 2) == 0
        with pytest.raises(AppError) as exc:
            compute_line_subtotal_cents(3000, 0)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
        with pytest.raises(AppError) as exc:
            compute_line_subtotal_cents(3000, True)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT


class TestSplitsAndRounding:
    def test_split_pool_equal_with_remainder_and_dedup(self) -> None:
        allocation = split_pool_equal(10000, ["c", "a", "b", "a"])
        assert allocation == SplitAllocation(
            pool_cents=10000,
            base_shares={"a": 3333, "b": 3333, "c": 3333},
            unassigned_cents=1,
            eligible_scout_ids=("a", "b", "c"),
        )

    def test_split_pool_equal_empty(self) -> None:
        assert split_pool_equal(500, []) == SplitAllocation(
            pool_cents=500, base_shares={}, unassigned_cents=500, eligible_scout_ids=()
        )
        assert split_pool_equal(0, []) == SplitAllocation(
            pool_cents=0, base_shares={}, unassigned_cents=0, eligible_scout_ids=()
        )

    def test_split_pool_time_worked(self) -> None:
        allocation = split_pool_time_worked(6000, {"devon": 60, "avery": 180, "blake": 60, "charlie": 60, "zero": 0})
        assert allocation == SplitAllocation(
            pool_cents=6000,
            base_shares={"avery": 3000, "blake": 1000, "charlie": 1000, "devon": 1000},
            unassigned_cents=0,
            eligible_scout_ids=("avery", "blake", "charlie", "devon"),
        )

    def test_split_pool_time_worked_remainder_and_empty(self) -> None:
        allocation = split_pool_time_worked(1000, {"b": 1, "a": 1, "c": 1})
        assert allocation.base_shares == {"a": 333, "b": 333, "c": 333}
        assert allocation.unassigned_cents == 1
        assert split_pool_time_worked(500, {"a": 0}) == SplitAllocation(
            pool_cents=500, base_shares={}, unassigned_cents=500, eligible_scout_ids=()
        )

    def test_split_pool_time_worked_rejects_invalid_minutes(self) -> None:
        with pytest.raises(AppError) as exc:
            split_pool_time_worked(1000, {"a": -5})
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
        with pytest.raises(AppError) as exc:
            split_pool_time_worked(1000, {"a": True})
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    def test_apply_rounding_assignments(self) -> None:
        allocation = split_pool_equal(10000, ["avery", "blake", "charlie"])
        merged = apply_rounding_assignments(allocation, {"blake": 1})
        assert merged == {"avery": 3333, "blake": 3334, "charlie": 3333}

    def test_apply_rounding_assignments_zero_remainder(self) -> None:
        allocation = split_pool_equal(9000, ["a", "b", "c"])
        assert apply_rounding_assignments(allocation, {}) == {"a": 3000, "b": 3000, "c": 3000}

    def test_apply_rounding_assignments_rejects_mismatch_or_bad_entries(self) -> None:
        allocation = split_pool_equal(10000, ["a", "b", "c"])
        with pytest.raises(AppError) as exc:
            apply_rounding_assignments(allocation, {})
        assert exc.value.error_code == ErrorCode.CONFLICT
        assert exc.value.details == {"subcode": "ROUNDING_REQUIRED"}

        with pytest.raises(AppError) as exc:
            apply_rounding_assignments(allocation, {"stranger": 1})
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

        with pytest.raises(AppError) as exc:
            apply_rounding_assignments(allocation, {"a": -1})
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

        with pytest.raises(AppError) as exc:
            apply_rounding_assignments(allocation, {"a": True})
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
