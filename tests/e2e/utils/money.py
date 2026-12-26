from __future__ import annotations

import re
from decimal import Decimal


def parse_currency(value: str) -> Decimal:
    cleaned = value.strip()
    negative = cleaned.startswith("(") or cleaned.startswith("-")
    cleaned = re.sub(r"[^0-9.]", "", cleaned)
    if not cleaned:
        raise ValueError(f"No numeric value found in currency string: {value!r}")
    amount = Decimal(cleaned)
    return -amount if negative else amount


def format_cents(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def assert_currency(actual: str, expected_cents: int) -> None:
    parsed = parse_currency(actual)
    expected = Decimal(expected_cents) / 100
    assert parsed == expected, f"Expected {format_cents(expected_cents)}, got {actual!r} ({parsed})"
