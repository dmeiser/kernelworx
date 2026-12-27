"""Tests for scripts/migrate_money_to_cents.py (dollar -> integer cents money migration).

Money attributes exist in two generations: dollar values (``price``,
``pricePerUnit``, ``subtotal``, ``totalAmount``, ``totalRevenue``) written
before the cents attributes existed, and the integer-cents attributes the
current write paths use. These tests run the script against real moto tables
and assert the migrated attributes, the ``--verify`` gate, and that re-runs
are idempotent no-ops.
"""

from __future__ import annotations

import importlib.util
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any, Dict

import pytest

SCRIPT_REL = Path("scripts") / "migrate_money_to_cents.py"


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture
def script(repo_root: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("migrate_money_to_cents", repo_root / SCRIPT_REL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _catalog_item(table: Any, catalog_id: str) -> Dict[str, Any]:
    return table.get_item(Key={"catalogId": catalog_id})["Item"]


def _order_item(table: Any, campaign_id: str, order_id: str) -> Dict[str, Any]:
    return table.get_item(Key={"campaignId": campaign_id, "orderId": order_id})["Item"]


def _campaign_item(table: Any, profile_id: str, campaign_id: str) -> Dict[str, Any]:
    return table.get_item(Key={"profileId": profile_id, "campaignId": campaign_id})["Item"]


def test_legacy_catalog_prices_migrate_and_verify_gates(
    script: ModuleType, catalogs_table: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    catalogs_table.put_item(
        Item={
            "catalogId": "CATALOG#legacy",
            "products": [
                {"productId": "PROD#1", "price": Decimal("15.50")},
                {"productId": "PROD#2", "price": Decimal("20")},
            ],
        }
    )

    assert script.main(["--verify"]) == 1

    assert script.main([]) == 0
    assert "Scanned 1 catalogs; migrated 1" in capsys.readouterr().out

    item = _catalog_item(catalogs_table, "CATALOG#legacy")
    assert item["products"][0] == {"productId": "PROD#1", "priceCents": 1550}
    assert item["products"][1] == {"productId": "PROD#2", "priceCents": 2000}

    assert script.main(["--verify"]) == 0

    assert script.main([]) == 0
    assert "Scanned 1 catalogs; migrated 0" in capsys.readouterr().out


def test_already_migrated_catalog_is_untouched(script: ModuleType, catalogs_table: Any) -> None:
    item: Dict[str, Any] = {"catalogId": "CATALOG#migrated", "products": [{"productId": "PROD#1", "priceCents": 1550}]}
    catalogs_table.put_item(Item=item)

    assert script.main([]) == 0
    assert _catalog_item(catalogs_table, "CATALOG#migrated") == item
    assert script.main(["--verify"]) == 0


def test_stale_price_alongside_price_cents_is_dropped(script: ModuleType, catalogs_table: Any) -> None:
    catalogs_table.put_item(
        Item={
            "catalogId": "CATALOG#mixed",
            "products": [{"productId": "PROD#1", "priceCents": 1550, "price": Decimal("15.50")}],
        }
    )

    assert script.main([]) == 0
    item = _catalog_item(catalogs_table, "CATALOG#mixed")
    assert item["products"] == [{"productId": "PROD#1", "priceCents": 1550}]


def test_legacy_order_money_migrates_to_cents(script: ModuleType, orders_table: Any) -> None:
    orders_table.put_item(
        Item={
            "campaignId": "CAMPAIGN#c1",
            "orderId": "ORDER#o1",
            "lineItems": [
                {"productId": "PROD#1", "quantity": 2, "pricePerUnit": Decimal("3.50"), "subtotal": Decimal("7.00")}
            ],
            "totalAmount": Decimal("7.00"),
        }
    )

    assert script.main(["--verify"]) == 1
    assert script.main([]) == 0

    item = _order_item(orders_table, "CAMPAIGN#c1", "ORDER#o1")
    assert item["lineItems"] == [{"productId": "PROD#1", "quantity": 2, "pricePerUnitCents": 350, "subtotalCents": 700}]
    assert item["totalAmountCents"] == 700
    assert "totalAmount" not in item
    assert script.main(["--verify"]) == 0


def test_order_without_subtotal_or_total_computes_from_line_cents(script: ModuleType, orders_table: Any) -> None:
    orders_table.put_item(
        Item={
            "campaignId": "CAMPAIGN#c2",
            "orderId": "ORDER#o2",
            "lineItems": [
                {"productId": "PROD#2", "pricePerUnitCents": 500, "pricePerUnit": Decimal("5.00"), "quantity": 3}
            ],
        }
    )

    assert script.main([]) == 0
    item = _order_item(orders_table, "CAMPAIGN#c2", "ORDER#o2")
    assert item["lineItems"] == [
        {"productId": "PROD#2", "pricePerUnitCents": 500, "subtotalCents": 1500, "quantity": 3}
    ]
    assert item["totalAmountCents"] == 1500
    assert "totalAmount" not in item


def test_already_migrated_order_is_untouched(script: ModuleType, orders_table: Any) -> None:
    item: Dict[str, Any] = {
        "campaignId": "CAMPAIGN#c3",
        "orderId": "ORDER#o3",
        "lineItems": [{"productId": "PROD#3", "pricePerUnitCents": 350, "subtotalCents": 700, "quantity": 2}],
        "totalAmountCents": 700,
    }
    orders_table.put_item(Item=item)

    assert script.main([]) == 0
    assert _order_item(orders_table, "CAMPAIGN#c3", "ORDER#o3") == item
    assert script.main(["--verify"]) == 0


def test_legacy_campaign_revenue_migrates_to_cents(script: ModuleType, campaigns_table: Any) -> None:
    campaigns_table.put_item(
        Item={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c4", "totalRevenue": Decimal("12.34")}
    )

    assert script.main(["--verify"]) == 1
    assert script.main([]) == 0

    item = _campaign_item(campaigns_table, "PROFILE#p1", "CAMPAIGN#c4")
    assert item["totalRevenueCents"] == 1234
    assert "totalRevenue" not in item
    assert script.main(["--verify"]) == 0


def test_campaign_with_null_total_revenue_drops_the_key(script: ModuleType, campaigns_table: Any) -> None:
    campaigns_table.put_item(Item={"profileId": "PROFILE#p2", "campaignId": "CAMPAIGN#c5", "totalRevenue": None})

    assert script.main([]) == 0
    item = _campaign_item(campaigns_table, "PROFILE#p2", "CAMPAIGN#c5")
    assert "totalRevenue" not in item


def test_main_aborts_without_required_table_names(script: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CATALOGS_TABLE_NAME", raising=False)
    monkeypatch.delenv("ORDERS_TABLE_NAME", raising=False)

    with pytest.raises(RuntimeError, match="CATALOGS_TABLE_NAME"):
        script.main([])


def test_dollars_to_cents_converts_money(script: ModuleType) -> None:
    assert script.dollars_to_cents(Decimal("15.50")) == 1550
    assert script.dollars_to_cents("20") == 2000
    assert script.dollars_to_cents(3.5) == 350
    assert script.dollars_to_cents(0) == 0
    assert script.dollars_to_cents(Decimal("0.005")) == 1


@pytest.mark.parametrize(
    "bad_value",
    [True, False, Decimal("-0.01"), -5, float("nan"), float("inf"), Decimal("NaN"), Decimal("Infinity")],
)
def test_dollars_to_cents_rejects_bad_values(script: ModuleType, bad_value: Any) -> None:
    with pytest.raises(ValueError):
        script.dollars_to_cents(bad_value)


def test_order_update_expression_separates_clauses_without_comma(script: ModuleType) -> None:
    expr_with_lines, values_with_lines = script._order_update({"totalAmount": Decimal("10.00")}, [], 1000)
    assert expr_with_lines == "SET lineItems = :li, totalAmountCents = :tot REMOVE totalAmount"
    assert ", REMOVE" not in expr_with_lines
    assert values_with_lines == {":li": [], ":tot": 1000}

    expr_without_lines, values_without_lines = script._order_update({"totalAmount": Decimal("10.00")}, None, 1000)
    assert expr_without_lines == "SET totalAmountCents = :tot REMOVE totalAmount"
    assert ", REMOVE" not in expr_without_lines
    assert values_without_lines == {":tot": 1000}


def test_order_line_drops_stale_subtotal_preserving_subtotal_cents(script: ModuleType) -> None:
    line = {"productId": "p1", "quantity": 2, "pricePerUnitCents": 500, "subtotalCents": 1000, "subtotal": Decimal("9")}
    migrated, changed = script._migrate_subtotal(line)
    assert changed is True
    assert migrated["subtotalCents"] == 1000
    assert "subtotal" not in migrated
