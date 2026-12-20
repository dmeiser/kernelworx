import json
from decimal import Decimal
from typing import Any

import pytest

from src.handlers.campaign_reporting import _build_order_detail
from src.utils.errors import AppError, ErrorCode
from src.utils.report_limits import (
    MAX_CAMPAIGN_REPORT_GRAPH_BYTES,
    MAX_UNIT_REPORT_GRAPH_BYTES,
    OrderGraphBudget,
    order_graph_bytes,
)

_LONG_PRODUCT_NAME = "White Chocolate Caramel Popcorn (16oz Bucket)"

_APPROVED_REPORT_ORDERS = 5_000


def _line_item(index: int = 0) -> dict[str, Any]:
    return {
        "productId": f"PRODUCT#7d9a1c2e-4b3a-4c8d-9e0f-1a2b3c4d5e6f-{index}",
        "productName": _LONG_PRODUCT_NAME,
        "quantity": 12,
        "pricePerUnit": Decimal("12.50"),
        "subtotal": Decimal("150.00"),
    }


def _stored_order(line_items: int = 5) -> dict[str, Any]:
    return {
        "orderId": "ORDER#2f1c9d4a-8b3e-4a21-9c77-1f0d5e6a7b8c",
        "profileId": "PROFILE#0a1b2c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d",
        "campaignId": "CAMPAIGN#9a8b7c6d-5e4f-3a2b-1c0d-9e8f7a6b5c4d",
        "customerName": "Alexandra Montgomery-Whitfield",
        "customerPhone": "+1 (217) 555-0142",
        "customerAddress": {
            "street": "1234 Old Country Road Apt 12B",
            "city": "Springfield",
            "state": "IL",
            "zipCode": "62704",
        },
        "orderDate": "2024-10-01T12:00:00.000Z",
        "paymentMethod": "VENMO",
        "lineItems": [_line_item(i) for i in range(line_items)],
        "totalAmount": Decimal("1500.00"),
        "notes": "Please deliver after 4pm; ring the doorbell twice.",
        "createdAt": "2024-10-01T12:00:00.000Z",
        "updatedAt": "2024-10-01T12:00:00.000Z",
    }


def _widest_stored_order(line_items: int = 5) -> dict[str, Any]:
    return {
        "orderId": "ORDER#" + "a" * 200,
        "profileId": "PROFILE#" + "b" * 200,
        "campaignId": "CAMPAIGN#" + "c" * 200,
        "customerName": "N" * 200,
        "customerPhone": "P" * 50,
        "customerAddress": {"street": "S" * 200, "city": "C" * 200, "state": "T" * 200, "zipCode": "Z" * 200},
        "orderDate": "2024-10-01T12:00:00.000Z",
        "paymentMethod": "M" * 50,
        "lineItems": [
            {
                "productId": "PRODUCT#" + "d" * 200,
                "productName": "Q" * 500,
                "quantity": 999_999,
                "pricePerUnit": Decimal("-99999.99"),
                "subtotal": Decimal("-999999999.99"),
            }
            for _ in range(line_items)
        ],
        "totalAmount": Decimal("-9999999999.99"),
        "notes": "X" * 2000,
        "createdAt": "2024-10-01T12:00:00.000Z",
        "updatedAt": "2024-10-01T12:00:00.000Z",
    }


def _serialised_bytes(value: Any) -> int:
    return len(json.dumps(value, default=float, ensure_ascii=False).encode("utf-8"))


class TestChargeBoundsWhatIsReturned:
    @pytest.mark.parametrize("line_items", [1, 5, 20, 60])
    def test_charge_bounds_the_serialised_stored_order(self, line_items: int) -> None:
        order = _stored_order(line_items)

        assert order_graph_bytes(order) >= _serialised_bytes(order)

    @pytest.mark.parametrize("line_items", [1, 5, 20, 60])
    def test_charge_bounds_the_serialised_unit_report_detail(self, line_items: int) -> None:
        detail = _build_order_detail(_stored_order(line_items))

        assert order_graph_bytes(detail) >= _serialised_bytes(detail)

    def test_charge_bounds_the_widest_unit_report_detail(self) -> None:
        detail = _build_order_detail(_widest_stored_order())

        assert order_graph_bytes(detail) >= _serialised_bytes(detail)

    def test_unit_report_is_not_charged_for_fields_it_does_not_return(self) -> None:
        order = _stored_order(1)
        detail = _build_order_detail(order)

        assert order_graph_bytes(detail) < order_graph_bytes(order) / 2

    def test_charge_follows_the_record_rather_than_a_fixed_price(self) -> None:
        baseline = order_graph_bytes(_stored_order(5))
        narrow = order_graph_bytes({**_stored_order(5), "aNewlyAddedField": "x" * 500}) - baseline
        wide = order_graph_bytes({**_stored_order(5), "aNewlyAddedField": "x" * 5_000}) - baseline

        assert 0 < narrow < wide

    def test_charge_tracks_line_item_width(self) -> None:
        narrow = order_graph_bytes(_stored_order(1))
        wide = order_graph_bytes(_stored_order(20))

        assert wide > narrow * 5

    def test_charge_never_under_reads_non_ascii_text(self) -> None:
        order = _stored_order(5)
        order["customerName"] = "Zoë Ångström Škoda-Ñuñez"
        order["lineItems"][0]["productName"] = "Maïs/caramel，北米 — 16oz"

        assert order_graph_bytes(order) >= _serialised_bytes(order)


class TestBudgetEnforcement:
    def test_the_record_crossing_the_budget_is_refused(self) -> None:
        record = _stored_order(5)
        size = order_graph_bytes(record)
        budget = OrderGraphBudget("This unit's", size * 2)

        budget.admit(record)
        budget.admit(record)

        with pytest.raises(AppError) as exc_info:
            budget.admit(record)

        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY
        assert "too large" in exc_info.value.message

    def test_the_error_names_the_budget_that_was_crossed(self) -> None:
        budget = OrderGraphBudget("This campaign's", 500_000)
        order = _stored_order(60)

        with pytest.raises(AppError) as exc_info:
            for _ in range(200):
                budget.admit(order)

        assert exc_info.value.message == (
            "This campaign's report is too large to generate: its order details exceed 0.5 MB."
        )


class TestCeilingsCarryTheApprovedOrderCount:
    def test_unit_ceiling_reports_the_approved_order_count(self) -> None:
        budget = OrderGraphBudget("This unit's", MAX_UNIT_REPORT_GRAPH_BYTES)
        detail = _build_order_detail(_stored_order(1))

        for _ in range(_APPROVED_REPORT_ORDERS):
            budget.admit(detail)

    def test_the_buyer_email_column_costs_only_the_orders_that_have_one(self) -> None:
        without = _build_order_detail(_stored_order(1))
        with_email = _build_order_detail({**_stored_order(1), "customerEmail": "buyer@example.com"})

        assert "customerEmail" not in without
        assert order_graph_bytes(with_email) > order_graph_bytes(without)

    def test_unit_ceiling_refuses_the_same_count_when_the_orders_are_wide(self) -> None:
        budget = OrderGraphBudget("This unit's", MAX_UNIT_REPORT_GRAPH_BYTES)
        detail = _build_order_detail(_stored_order(20))

        with pytest.raises(AppError) as exc_info:
            for _ in range(_APPROVED_REPORT_ORDERS):
                budget.admit(detail)

        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_campaign_ceiling_exports_the_approved_order_count(self) -> None:
        budget = OrderGraphBudget("This campaign's", MAX_CAMPAIGN_REPORT_GRAPH_BYTES)
        order = _stored_order(20)

        for _ in range(_APPROVED_REPORT_ORDERS):
            budget.admit(order)

    def test_campaign_ceiling_refuses_a_graph_larger_than_the_lambda_holds(self) -> None:
        budget = OrderGraphBudget("This campaign's", MAX_CAMPAIGN_REPORT_GRAPH_BYTES)
        order = _widest_stored_order(20)

        with pytest.raises(AppError) as exc_info:
            for _ in range(_APPROVED_REPORT_ORDERS * 3):
                budget.admit(order)

        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY
