from __future__ import annotations

from decimal import Decimal
from typing import Any

from src.handlers import inventory_operations, show_and_sell_operations, unit_campaign_operations, unit_common
from src.utils import (
    inventory_models,
    order_fulfillment_models,
    show_and_sell_models,
    show_and_sell_sale_models,
    unit_campaign_models,
)
from src.utils.dynamodb import tables
from src.utils.mutations import NEW_ITEM_PUT_CONDITION, put_new_item_action


def _expected_action(table_name: str, encoded_item: dict[str, Any]) -> dict[str, Any]:
    return {
        "TableName": table_name,
        "Item": encoded_item,
        "ConditionExpression": NEW_ITEM_PUT_CONDITION,
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def test_put_new_item_action_uses_flat_encoder_by_default() -> None:
    item = {"pk": "UNIT#1", "sk": "META", "count": 3, "active": True, "price": Decimal("12.50"), "note": None}

    kind, action = put_new_item_action("my-table", item)

    assert kind == "Put"
    assert action == _expected_action(
        "my-table",
        {
            "pk": {"S": "UNIT#1"},
            "sk": {"S": "META"},
            "count": {"N": "3"},
            "active": {"BOOL": True},
            "price": {"N": "12.50"},
            "note": {"NULL": True},
        },
    )


def test_put_new_item_action_accepts_custom_recursive_encoder() -> None:
    item = {"pk": "SHOW_AND_SELL#1", "sk": "SALE#1", "lines": [{"qty": 2, "meta": {"ok": True}}]}

    kind, action = put_new_item_action("show-table", item, encoder=show_and_sell_models.wire_item)

    assert kind == "Put"
    assert action == _expected_action(
        "show-table",
        {
            "pk": {"S": "SHOW_AND_SELL#1"},
            "sk": {"S": "SALE#1"},
            "lines": {"L": [{"M": {"qty": {"N": "2"}, "meta": {"M": {"ok": {"BOOL": True}}}}}]},
        },
    )


def test_flat_encoded_put_builders_delegate_to_put_new_item_action() -> None:
    item = {"pk": "P#1", "sk": "S#1", "count": 1}
    encoded = {"pk": {"S": "P#1"}, "sk": {"S": "S#1"}, "count": {"N": "1"}}

    assert unit_common._put_action(item) == _expected_action(tables.units.table_name, encoded)
    assert inventory_models.put_inventory_balance_action(item) == (
        "Put",
        _expected_action(tables.inventory.table_name, encoded),
    )
    assert inventory_models.put_inventory_movement_action(item) == (
        "Put",
        _expected_action(tables.inventory.table_name, encoded),
    )
    assert inventory_models.put_scout_custody_action(item) == (
        "Put",
        _expected_action(tables.inventory.table_name, encoded),
    )
    assert order_fulfillment_models.put_fulfillment_action(item) == (
        "Put",
        _expected_action(tables.order_fulfillments.table_name, encoded),
    )
    assert unit_campaign_models.put_membership_action(item) == (
        "Put",
        _expected_action(tables.unit_campaigns.table_name, encoded),
    )


def test_show_and_sell_put_builders_preserve_recursive_encoding() -> None:
    nested = {"pk": "P#1", "sk": "S#1", "lines": [{"qty": 2}], "nested": {"flag": False}}
    encoded = show_and_sell_models.wire_item(nested)

    cases = [
        (
            show_and_sell_operations._put_new_row(tables.show_and_sells.table_name, nested),
            tables.show_and_sells.table_name,
        ),
        (show_and_sell_models.put_show_and_sell_action(nested), tables.show_and_sells.table_name),
        (show_and_sell_models.put_allocation_action(nested), tables.inventory.table_name),
        (show_and_sell_models.put_signup_action(item=nested), tables.show_and_sells.table_name),
        (show_and_sell_models.put_commitment_action(item=nested), tables.unit_campaigns.table_name),
        (show_and_sell_models.put_slot_action(nested), tables.show_and_sells.table_name),
        (show_and_sell_models.put_commitment_guard_action(item=nested), tables.unit_campaigns.table_name),
        (show_and_sell_sale_models.put_we_owe_fulfillment_action(nested), tables.show_and_sells.table_name),
        (show_and_sell_sale_models.put_sale_action(nested), tables.show_and_sells.table_name),
        (show_and_sell_sale_models.put_sale_revision_action(nested), tables.show_and_sells.table_name),
        (show_and_sell_sale_models.put_we_owe_action(nested), tables.show_and_sells.table_name),
    ]

    for result, table_name in cases:
        assert result == ("Put", _expected_action(table_name, encoded))


def test_table_marker_and_wrappers_match_table_registry() -> None:
    cases = [
        (
            unit_common._marker(caller_id="ACCOUNT#a", operation="op", scope="s", idempotency_key="k1"),
            "units",
            tables.units.table_name,
        ),
        (
            unit_campaign_operations._campaign_marker(
                caller_id="ACCOUNT#a", operation="op", scope="s", idempotency_key="k1"
            ),
            "unit_campaigns",
            tables.unit_campaigns.table_name,
        ),
        (
            unit_campaign_operations._inventory_marker(
                caller_id="ACCOUNT#a", operation="op", scope="s", idempotency_key="k1"
            ),
            "inventory",
            tables.inventory.table_name,
        ),
        (
            inventory_operations._order_fulfillment_marker(
                caller_id="ACCOUNT#a", operation="op", order_id="s", idempotency_key="k1"
            ),
            "order_fulfillments",
            tables.order_fulfillments.table_name,
        ),
        (
            inventory_operations._show_and_sell_marker(
                caller_id="ACCOUNT#a", operation="op", scope="s", idempotency_key="k1"
            ),
            "show_and_sells",
            tables.show_and_sells.table_name,
        ),
    ]

    for keys, expected_table_key, expected_table_name in cases:
        direct = unit_common.table_marker(
            expected_table_key, caller_id="ACCOUNT#a", operation="op", scope="s", idempotency_key="k1"
        )
        assert keys == direct
        assert keys.table_key == expected_table_key
        assert keys.table_name == expected_table_name
