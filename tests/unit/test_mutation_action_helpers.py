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
from src.utils.mutations import (
    NEW_ITEM_PUT_CONDITION,
    put_new_item_action,
    versioned_update_action,
    wire_item,
    wire_value,
)


def _expected_action(table_name: str, encoded_item: dict[str, Any]) -> dict[str, Any]:
    return {
        "TableName": table_name,
        "Item": encoded_item,
        "ConditionExpression": NEW_ITEM_PUT_CONDITION,
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def test_put_new_item_action_uses_recursive_encoder_by_default() -> None:
    item = {
        "pk": "UNIT#1",
        "sk": "META",
        "count": 3,
        "price": 19.99,
        "active": True,
        "unitPrice": Decimal("12.50"),
        "note": None,
        "tags": frozenset({"b", "a"}),
        "lines": [{"qty": 2, "meta": {"ok": True}}],
    }

    kind, action = put_new_item_action("my-table", item)

    assert kind == "Put"
    assert action == _expected_action(
        "my-table",
        {
            "pk": {"S": "UNIT#1"},
            "sk": {"S": "META"},
            "count": {"N": "3"},
            "price": {"N": "19.99"},
            "active": {"BOOL": True},
            "unitPrice": {"N": "12.50"},
            "note": {"NULL": True},
            "tags": {"SS": ["a", "b"]},
            "lines": {"L": [{"M": {"qty": {"N": "2"}, "meta": {"M": {"ok": {"BOOL": True}}}}}]},
        },
    )


def test_put_new_item_action_accepts_custom_encoder() -> None:
    item = {"pk": "SHOW_AND_SELL#1", "sk": "SALE#1", "lines": [{"qty": 2, "meta": {"ok": True}}]}

    kind, action = put_new_item_action("show-table", item, encoder=wire_item)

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
    encoded = wire_item(nested)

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


def test_wire_value_recursively_encodes_float_sequences_sets_and_mappings() -> None:
    assert wire_value(19.99) == {"N": "19.99"}
    assert wire_value(0.0001) == {"N": "0.0001"}
    assert wire_value([1, 2.5, {"ok": True}]) == {"L": [{"N": "1"}, {"N": "2.5"}, {"M": {"ok": {"BOOL": True}}}]}
    assert wire_value(("a", None)) == {"L": [{"S": "a"}, {"NULL": True}]}
    assert wire_value({"z", "a"}) == {"SS": ["a", "z"]}
    assert wire_value({1: Decimal("3.25")}) == {"M": {"1": {"N": "3.25"}}}


def test_versioned_update_action_honors_custom_version_attribute_and_recursive_values() -> None:
    kind, action = versioned_update_action(
        "events-table",
        {"pk": "SSE#1", "sk": "SALE#1"},
        expected_version=3,
        version_attribute="revision",
        sets={"payload": {"rate": 0.5, "items": [1, 2]}, "buyerEmail": None},
        removes=("legacyFlag",),
        extra_conditions=((":active", "#status = :active", "ACTIVE"),),
        increment_version=True,
        allow_none_as_remove=True,
    )

    assert kind == "Update"
    assert action == {
        "TableName": "events-table",
        "Key": {"pk": {"S": "SSE#1"}, "sk": {"S": "SALE#1"}},
        "UpdateExpression": "SET #version = #version + :one, #payload = :payload REMOVE #legacyFlag, #buyerEmail",
        "ConditionExpression": "#version = :expectedVersion AND #status = :active",
        "ExpressionAttributeNames": {
            "#version": "revision",
            "#payload": "payload",
            "#legacyFlag": "legacyFlag",
            "#buyerEmail": "buyerEmail",
            "#status": "status",
        },
        "ExpressionAttributeValues": {
            ":expectedVersion": {"N": "3"},
            ":one": {"N": "1"},
            ":payload": {"M": {"rate": {"N": "0.5"}, "items": {"L": [{"N": "1"}, {"N": "2"}]}}},
            ":active": {"S": "ACTIVE"},
        },
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def test_versioned_update_action_remove_only_has_no_set_clause() -> None:
    kind, action = versioned_update_action(
        "events-table",
        {"pk": "SSE#1", "sk": "META"},
        expected_version=1,
        sets={"oldField": None},
        allow_none_as_remove=True,
    )

    assert kind == "Update"
    assert action["UpdateExpression"] == "REMOVE #oldField"
    assert action["ExpressionAttributeNames"] == {"#version": "version", "#oldField": "oldField"}
    assert action["ExpressionAttributeValues"] == {":expectedVersion": {"N": "1"}}


def test_duplicate_wire_serializers_and_update_builders_are_removed() -> None:
    from src.handlers import campaign_operations

    for name in ("wire_line_item_value", "wire_line_items"):
        assert not hasattr(order_fulfillment_models, name)
    for name in ("wire_values", "wire_item_value", "_conditioned_update", "_assignment_event_update"):
        assert not hasattr(show_and_sell_models, name)
    assert not hasattr(show_and_sell_sale_models, "_versioned_update")
    assert not hasattr(campaign_operations, "_serialize_map")
