"""Tests for scripts/migrate_money_to_cents.py (dollar -> integer cents money migration).

Money attributes exist in two generations: dollar values (``price``,
``pricePerUnit``, ``subtotal``, ``totalAmount``, ``totalRevenue``) written
before the cents attributes existed, and the integer-cents attributes the
current write paths use. These tests run the script against real moto tables
and assert the migrated attributes, the ``--verify`` gate (which flags both
legacy dollar attributes and missing/invalid ``*Cents`` attributes), and that
re-runs are idempotent no-ops.
"""

from __future__ import annotations

import importlib.util
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List

import pytest
from botocore.exceptions import ClientError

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

    with pytest.raises(RuntimeError) as exc_info:
        script.main([])
    message = str(exc_info.value)
    assert "CATALOGS_TABLE_NAME" in message
    assert "ORDERS_TABLE_NAME" in message
    assert "aborting migration" in message


@pytest.mark.parametrize("var", ["CATALOGS_TABLE_NAME", "ORDERS_TABLE_NAME", "CAMPAIGNS_TABLE_NAME"])
def test_main_aborts_when_any_single_table_name_env_var_is_missing(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, var: str
) -> None:
    monkeypatch.delenv(var, raising=False)

    with pytest.raises(RuntimeError) as exc_info:
        script.main([])
    assert var in str(exc_info.value)


@pytest.mark.parametrize("var", ["CATALOGS_TABLE_NAME", "ORDERS_TABLE_NAME", "CAMPAIGNS_TABLE_NAME"])
def test_main_aborts_when_a_table_name_env_var_is_empty(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, var: str
) -> None:
    monkeypatch.setenv(var, "")

    with pytest.raises(RuntimeError) as exc_info:
        script.main([])
    assert var in str(exc_info.value)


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


@pytest.mark.parametrize("value", [0, 100, Decimal("0"), Decimal("1550")])
def test_is_valid_cents_accepts_non_negative_integers(script: ModuleType, value: Any) -> None:
    assert script._is_valid_cents(value) is True


@pytest.mark.parametrize(
    "value",
    [None, True, False, -1, Decimal("-0.01"), Decimal("15.5"), 3.5, "100", float("nan"), float("inf")],
)
def test_is_valid_cents_rejects_everything_else(script: ModuleType, value: Any) -> None:
    assert script._is_valid_cents(value) is False


def test_verify_flags_catalog_with_missing_or_invalid_price_cents(
    script: ModuleType, catalogs_table: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    catalogs_table.put_item(
        Item={
            "catalogId": "CATALOG#bad-cents",
            "products": [
                {"productId": "PROD#1"},  # priceCents missing entirely
                {"productId": "PROD#2", "priceCents": None},  # explicit null
                {"productId": "PROD#3", "priceCents": -5},  # negative
                {"productId": "PROD#4", "priceCents": Decimal("15.5")},  # fractional
            ],
        }
    )

    assert script.main(["--verify"]) == 1
    assert "catalogs: 1 rows still carry legacy money attributes" in capsys.readouterr().out

    # The migration itself only rewrites the dollar generation; a row that
    # merely lacks valid cents is left for --verify to keep flagging.
    assert script.main([]) == 0
    assert script.main(["--verify"]) == 1


def test_verify_flags_order_with_missing_or_invalid_cents(
    script: ModuleType, orders_table: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    orders_table.put_item(
        Item={
            "campaignId": "CAMPAIGN#bad",
            "orderId": "ORDER#bad",
            "lineItems": [
                {"productId": "PROD#1", "quantity": 1, "pricePerUnitCents": None, "subtotalCents": 100},
                {"productId": "PROD#2", "quantity": 1, "pricePerUnitCents": 200, "subtotalCents": Decimal("-1")},
            ],
            "totalAmountCents": Decimal("3.75"),
        }
    )

    assert script.main(["--verify"]) == 1
    assert "orders: 1 rows still carry legacy money attributes" in capsys.readouterr().out


def test_verify_flags_order_missing_total_amount_cents(script: ModuleType, orders_table: Any) -> None:
    orders_table.put_item(
        Item={
            "campaignId": "CAMPAIGN#no-total",
            "orderId": "ORDER#no-total",
            "lineItems": [{"productId": "PROD#1", "quantity": 1, "pricePerUnitCents": 100, "subtotalCents": 100}],
        }
    )

    assert script.main(["--verify"]) == 1


def test_verify_flags_campaign_with_invalid_revenue_cents(script: ModuleType, campaigns_table: Any) -> None:
    campaigns_table.put_item(
        Item={"profileId": "PROFILE#p-bad", "campaignId": "CAMPAIGN#bad", "totalRevenueCents": Decimal("12.5")}
    )
    campaigns_table.put_item(
        Item={"profileId": "PROFILE#p-neg", "campaignId": "CAMPAIGN#neg", "totalRevenueCents": Decimal("-1")}
    )

    assert script.main(["--verify"]) == 1


def test_verify_allows_campaign_without_revenue_attributes(script: ModuleType, campaigns_table: Any) -> None:
    # Campaigns with zero orders legitimately carry neither revenue attribute;
    # an explicit null totalRevenueCents is treated as absent, not invalid.
    campaigns_table.put_item(Item={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#zero", "campaignName": "Zero"})
    campaigns_table.put_item(Item={"profileId": "PROFILE#p2", "campaignId": "CAMPAIGN#null", "totalRevenueCents": None})

    assert script.main(["--verify"]) == 0


class _FakeUpdateTable:
    """Minimal boto3-Table stand-in recording update_item calls; raises queued errors."""

    def __init__(self, errors: List[ClientError] | None = None) -> None:
        self.calls: List[Dict[str, Any]] = []
        self._errors = list(errors or [])

    def update_item(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)
        if self._errors:
            raise self._errors.pop(0)


class _PagedScanTable:
    """Fake table whose scan() hands out canned pages, exercising pagination."""

    def __init__(self, pages: List[Dict[str, Any]]) -> None:
        self._pages = list(pages)
        self.scan_calls: List[Dict[str, Any]] = []

    def scan(self, **params: Any) -> Dict[str, Any]:
        self.scan_calls.append(params)
        return self._pages.pop(0)


def test_scan_all_follows_pagination(script: ModuleType) -> None:
    table = _PagedScanTable(
        [
            {"Items": [{"n": 1}], "LastEvaluatedKey": {"n": 1}},
            {"Items": [{"n": 2}]},
        ]
    )

    assert list(script.scan_all(table)) == [{"n": 1}, {"n": 2}]
    assert table.scan_calls == [{}, {"ExclusiveStartKey": {"n": 1}}]


def test_migrate_catalog_products_keeps_non_dict_products(script: ModuleType) -> None:
    products: List[Any] = ["not-a-dict", {"productId": "PROD#1", "price": Decimal("2.00")}]

    migrated, changed = script.migrate_catalog_products(products)

    assert migrated == ["not-a-dict", {"productId": "PROD#1", "priceCents": 200}]
    assert changed is True


def test_catalog_without_products_is_left_alone(script: ModuleType, catalogs_table: Any) -> None:
    catalogs_table.put_item(Item={"catalogId": "CATALOG#empty", "catalogName": "No products"})

    assert script.main([]) == 0
    assert script.main(["--verify"]) == 0


def test_migrate_catalog_item_without_apply_writes_nothing(script: ModuleType) -> None:
    table = _FakeUpdateTable()
    item = {"catalogId": "CATALOG#c", "products": [{"productId": "PROD#1", "price": Decimal("1.00")}]}

    assert script.migrate_catalog_item(item, table, False) is True
    assert table.calls == []


def test_product_is_legacy_checks_price_then_price_cents(script: ModuleType) -> None:
    assert script._product_is_legacy("nope") is False
    assert script._product_is_legacy({"productId": "p", "priceCents": 100}) is False
    assert script._product_is_legacy({"productId": "p"}) is True
    assert script.catalog_is_legacy({"catalogId": "c"}) is False


def test_migrate_subtotal_without_any_money_drops_subtotal_only(script: ModuleType) -> None:
    line = {"productId": "PROD#1", "quantity": 2, "subtotal": None}

    migrated, changed = script._migrate_subtotal(line)

    assert changed is True
    assert migrated == {"productId": "PROD#1", "quantity": 2}


def test_migrate_line_items_passes_through_non_lists_and_non_dicts(script: ModuleType) -> None:
    assert script._migrate_line_items("not-a-list") == ("not-a-list", False)

    migrated, changed = script._migrate_line_items(["nope", {"pricePerUnit": Decimal("1.00")}])

    # The line without quantity gets subtotalCents = pricePerUnitCents * 0.
    assert migrated == ["nope", {"pricePerUnitCents": 100, "subtotalCents": 0}]
    assert changed is True


def test_subtotal_cents_sum_of_non_list_is_zero(script: ModuleType) -> None:
    assert script._subtotal_cents_sum("not-a-list") == 0


def test_order_with_existing_total_amount_cents_keeps_it(script: ModuleType, orders_table: Any) -> None:
    orders_table.put_item(
        Item={
            "campaignId": "CAMPAIGN#keep",
            "orderId": "ORDER#keep",
            "lineItems": [{"productId": "PROD#1", "quantity": 1, "pricePerUnit": Decimal("5.00")}],
            "totalAmount": Decimal("99.00"),
            "totalAmountCents": 4242,
        }
    )

    assert script.main([]) == 0
    item = _order_item(orders_table, "CAMPAIGN#keep", "ORDER#keep")
    # The existing cents attribute wins over the dollar total.
    assert item["totalAmountCents"] == 4242
    assert "totalAmount" not in item
    assert item["lineItems"] == [{"productId": "PROD#1", "quantity": 1, "pricePerUnitCents": 500, "subtotalCents": 500}]
    assert script.main(["--verify"]) == 0


def test_migrate_order_item_without_apply_writes_nothing(script: ModuleType) -> None:
    table = _FakeUpdateTable()
    item = {
        "campaignId": "CAMPAIGN#c",
        "orderId": "ORDER#o",
        "lineItems": [{"productId": "PROD#1", "quantity": 1, "pricePerUnit": Decimal("1.00")}],
        "totalAmount": Decimal("1.00"),
    }

    assert script.migrate_order_item(item, table, False) is True
    assert table.calls == []


def test_line_is_legacy_checks_each_dollar_and_cents_attribute(script: ModuleType) -> None:
    assert script._line_is_legacy("nope") is False
    assert script._line_is_legacy({"pricePerUnit": Decimal("1.00")}) is True
    assert script._line_is_legacy({"subtotal": Decimal("1.00")}) is True
    assert script._line_is_legacy({"pricePerUnitCents": -5, "subtotalCents": 100}) is True
    assert script._line_is_legacy({"pricePerUnitCents": 100, "subtotalCents": None}) is True
    assert script._line_is_legacy({"pricePerUnitCents": 100, "subtotalCents": 100}) is False


def test_verify_flags_orders_with_legacy_lines_but_valid_totals(
    script: ModuleType, orders_table: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    # Valid totalAmountCents must not mask legacy dollars or invalid cents on
    # the lines themselves.
    orders_table.put_item(
        Item={
            "campaignId": "CAMPAIGN#l1",
            "orderId": "ORDER#l1",
            "lineItems": [{"productId": "PROD#1", "quantity": 1, "pricePerUnit": Decimal("1.00")}],
            "totalAmountCents": 100,
        }
    )
    orders_table.put_item(
        Item={
            "campaignId": "CAMPAIGN#l2",
            "orderId": "ORDER#l2",
            "lineItems": [{"productId": "PROD#2", "quantity": 1, "subtotal": Decimal("1.00")}],
            "totalAmountCents": 100,
        }
    )
    orders_table.put_item(
        Item={
            "campaignId": "CAMPAIGN#l3",
            "orderId": "ORDER#l3",
            "lineItems": [{"productId": "PROD#3", "quantity": 1, "pricePerUnitCents": -5, "subtotalCents": 100}],
            "totalAmountCents": 100,
        }
    )

    assert script.main(["--verify"]) == 1
    assert "orders: 3 rows still carry legacy money attributes" in capsys.readouterr().out


def test_order_without_line_items_is_not_legacy_when_total_cents_valid(script: ModuleType) -> None:
    assert script.order_is_legacy({"totalAmountCents": 100}) is False


def test_campaign_without_total_revenue_is_left_alone(script: ModuleType, campaigns_table: Any) -> None:
    campaigns_table.put_item(Item={"profileId": "PROFILE#p9", "campaignId": "CAMPAIGN#c9", "campaignName": "Fresh"})

    assert script.main([]) == 0
    assert "totalRevenue" not in _campaign_item(campaigns_table, "PROFILE#p9", "CAMPAIGN#c9")
    assert script.main(["--verify"]) == 0


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "UpdateItem")


_LEGACY_CAMPAIGN: Dict[str, Any] = {
    "profileId": "PROFILE#p1",
    "campaignId": "CAMPAIGN#c1",
    "totalRevenue": Decimal("12.34"),
}


def test_migrate_campaign_revenue_conditions_on_absent_cents(script: ModuleType) -> None:
    table = _FakeUpdateTable()

    assert script._migrate_campaign_revenue(_LEGACY_CAMPAIGN, table, True) is True

    assert len(table.calls) == 1
    call = table.calls[0]
    assert call["ConditionExpression"] == "attribute_not_exists(totalRevenueCents)"
    assert call["UpdateExpression"] == "SET totalRevenueCents = :rev REMOVE totalRevenue"
    assert call["ExpressionAttributeValues"] == {":rev": 1234}
    assert call["Key"] == {"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"}


def test_migrate_campaign_revenue_without_apply_writes_nothing(script: ModuleType) -> None:
    table = _FakeUpdateTable()

    assert script._migrate_campaign_revenue(_LEGACY_CAMPAIGN, table, False) is True
    assert table.calls == []


def test_migrate_campaign_revenue_falls_back_to_remove_on_condition_failure(script: ModuleType) -> None:
    table = _FakeUpdateTable([_client_error("ConditionalCheckFailedException")])

    assert script._migrate_campaign_revenue(_LEGACY_CAMPAIGN, table, True) is True

    assert len(table.calls) == 2
    assert table.calls[1]["UpdateExpression"] == "REMOVE totalRevenue"
    assert "ConditionExpression" not in table.calls[1]
    assert table.calls[1]["Key"] == {"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"}


def test_migrate_campaign_revenue_reraises_other_client_errors(script: ModuleType) -> None:
    table = _FakeUpdateTable([_client_error("ValidationException")])

    with pytest.raises(ClientError):
        script._migrate_campaign_revenue(_LEGACY_CAMPAIGN, table, True)

    assert len(table.calls) == 1


def test_migrate_campaign_item_without_apply_writes_nothing(script: ModuleType) -> None:
    table = _FakeUpdateTable()
    item = {
        "profileId": "PROFILE#p",
        "campaignId": "CAMPAIGN#c",
        "totalRevenue": Decimal("5.00"),
        "totalRevenueCents": Decimal("500"),
    }

    assert script.migrate_campaign_item(item, table, False) is True
    assert table.calls == []
