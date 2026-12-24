from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

import pytest
from botocore.exceptions import ClientError

from src.handlers import inventory_operations
from src.handlers.inventory_operations import (
    FULFILL_LINE_FIELD,
    ORDER_DATE_ATTRIBUTE,
    ORDER_FULFILLMENTS_FIELD,
    RECORD_RECEIPT_FIELD,
    REVERSE_FULFILLMENT_FIELD,
    UNIT_SCOUT_ORDERS_FIELD,
)
from src.utils import order_fulfillment_models as ful
from src.utils.dynamodb import get_dynamodb_client
from tests.unit.show_sell_fixtures import (
    FIXTURE_PRODUCT_ID,
    PACK_3149,
    PACK_3149_FALL,
    PACK_3149_OLD,
    PROFILES,
    account_id,
    assert_is_error,
    dispatch_unit_event,
    order_line_item,
    seed_show_sell_fixtures,
    sold_order_item,
    unit_operation_event,
)

CAMPAIGN = PACK_3149_FALL
ORIGIN_OTHER = PACK_3149_OLD
PRODUCT = FIXTURE_PRODUCT_ID
LINE = "line-fixture-1"
ORDER = sold_order_item("Devon", unit_id=PACK_3149, unit_campaign_id=CAMPAIGN)
ORDER_ID = str(ORDER["orderId"])
PAST_ORDER = sold_order_item("Emery", suffix="order-spring", unit_id=PACK_3149, unit_campaign_id=ORIGIN_OTHER)
PAST_ORDER_ID = str(PAST_ORDER["orderId"])
FREE_ORDER = sold_order_item("Riley", suffix="order-independent")
FREE_ORDER_ID = str(FREE_ORDER["orderId"])
DEVON_PROFILE = str(PROFILES["Devon"]["profileId"])


def _call(
    field: str,
    caller: Optional[str],
    *,
    mutation: Optional[Dict[str, Any]] = None,
    arguments: Optional[Dict[str, Any]] = None,
) -> Any:
    return dispatch_unit_event(unit_operation_event(field, caller, input=mutation, arguments=arguments), None)


def _ok(payload: Any) -> Dict[str, Any]:
    failed = isinstance(payload, dict) and payload.get("__isError")
    assert not failed, f"expected a success payload, got {payload!r}"
    return payload


def _idem(key: str) -> Dict[str, Any]:
    return {"idempotency": {"idempotencyKey": key}}


def _receipt(*, quantity: int = 10, campaign: str = CAMPAIGN, key: str = "receipt-1") -> Any:
    return _call(
        RECORD_RECEIPT_FIELD,
        "Avery",
        mutation={"unitCampaignId": campaign, "productId": PRODUCT, "quantity": quantity, **_idem(key)},
    )


def _fulfill(
    caller: Optional[str] = "Avery",
    *,
    order_id: str = ORDER_ID,
    line_item_id: Any = LINE,
    quantity: Any = 2,
    source: Any = "KERNEL_STOCK",
    version: Any = 0,
    key: str = "fulfill-1",
) -> Any:
    return _call(
        FULFILL_LINE_FIELD,
        caller,
        mutation={
            "orderId": order_id,
            "lineItemId": line_item_id,
            "quantity": quantity,
            "source": source,
            "fulfillmentVersion": {"expectedVersion": version},
            **_idem(key),
        },
    )


def _reverse(
    caller: Optional[str] = "Avery",
    *,
    order_id: str = ORDER_ID,
    fulfillment_id: Any,
    version: Any = 1,
    key: str = "reverse-1",
) -> Any:
    return _call(
        REVERSE_FULFILLMENT_FIELD,
        caller,
        mutation={
            "orderId": order_id,
            "fulfillmentId": fulfillment_id,
            "fulfillmentVersion": {"expectedVersion": version},
            **_idem(key),
        },
    )


def _audit(
    caller: Optional[str] = "Avery",
    *,
    order_id: Any = ORDER_ID,
    page: Optional[Dict[str, Any]] = None,
) -> Any:
    arguments: Dict[str, Any] = {"orderId": order_id}
    if page is not None:
        arguments["page"] = page
    return _call(ORDER_FULFILLMENTS_FIELD, caller, arguments=arguments)


def _stored_order(orders_table: Any, order_id: str = ORDER_ID) -> Dict[str, Any]:
    campaign_id = str(ful.order_row_key(order_id)["campaignId"])
    item = orders_table.get_item(Key={"campaignId": campaign_id, "orderId": order_id}).get("Item")
    assert item, f"no Order row for {order_id}"
    return dict(item)


def _stored_line(orders_table: Any, order_id: str = ORDER_ID, line_item_id: str = LINE) -> Dict[str, Any]:
    for line in _stored_order(orders_table, order_id)["lineItems"]:
        if line.get("lineItemId") == line_item_id:
            return dict(line)
    raise AssertionError(f"no line {line_item_id} on {order_id}")


def _fulfillment_rows(fulfillments_table: Any, order_id: str = ORDER_ID) -> List[Dict[str, Any]]:
    rows = fulfillments_table.scan().get("Items", [])
    return [dict(row) for row in rows if row.get("entityType") == "OrderFulfillment" and row.get("pk") == order_id]


def _movement_rows(inventory_table: Any) -> List[Dict[str, Any]]:
    return [
        dict(row) for row in inventory_table.scan().get("Items", []) if row.get("entityType") == "InventoryMovement"
    ]


def _balance_row(inventory_table: Any, campaign: str = CAMPAIGN) -> Optional[Dict[str, Any]]:
    for row in inventory_table.scan().get("Items", []):
        if row.get("entityType") == "InventoryBalance" and row.get("unitCampaignId") == campaign:
            return dict(row)
    return None


def _custody_row(inventory_table: Any, *, profile_id: str = DEVON_PROFILE) -> Optional[Dict[str, Any]]:
    for row in inventory_table.scan().get("Items", []):
        if row.get("entityType") == "ScoutCustodyBalance" and row.get("profileId") == profile_id:
            return dict(row)
    return None


def _strip_marker_payload(fulfillments_table: Any, operation: str) -> None:
    markers = [
        row
        for row in fulfillments_table.scan()["Items"]
        if str(row["pk"]).startswith("IDEM#") and operation in str(row["pk"])
    ]
    assert len(markers) == 1, markers
    get_dynamodb_client().update_item(
        TableName=fulfillments_table.table_name,
        Key={"pk": {"S": markers[0]["pk"]}, "sk": {"S": markers[0]["sk"]}},
        UpdateExpression="REMOVE resultPayload",
    )


def _sale_fulfilled_line(
    orders_table: Any, order: Dict[str, Any], *, quantity: int, version: int, line_item_id: str = LINE
) -> None:
    stored = _stored_order(orders_table, str(order["orderId"]))
    orders_table.update_item(
        Key={"campaignId": order["campaignId"], "orderId": order["orderId"]},
        UpdateExpression="SET lineItems = :lines, fulfillmentVersion = :version",
        ExpressionAttributeValues={
            ":lines": ful.apply_line_fulfillment(stored, line_item_id, quantity),
            ":version": version,
        },
    )


def _plant_fulfillment(
    fulfillments_table: Any,
    *,
    order: Dict[str, Any],
    fulfillment_id: str,
    source: str,
    quantity: int,
    line_item_id: str = LINE,
    product_id: str = PRODUCT,
    unit_campaign_id: Optional[str] = None,
    created_at: str = "2026-11-07T08:00:00+00:00",
    inventory_movement_id: Optional[str] = None,
) -> Dict[str, Any]:
    if source in ful.SOURCE_MOVES_STOCK and inventory_movement_id is None:
        inventory_movement_id = f"mov-planted-{fulfillment_id}"
    item = ful.build_fulfillment_item(
        fulfillment_id=fulfillment_id,
        order_id=order["orderId"],
        campaign_id=order["campaignId"],
        profile_id=order["profileId"],
        unit_id=order.get("unitId"),
        unit_campaign_id=unit_campaign_id if unit_campaign_id is not None else order.get("unitCampaignId"),
        line_item_id=line_item_id,
        product_id=product_id,
        record_type=ful.RECORD_TYPE_FULFILL,
        quantity=quantity,
        source=source,
        actor_account_id=account_id("Avery"),
        created_at=created_at,
        inventory_movement_id=inventory_movement_id,
    )
    fulfillments_table.put_item(Item=item)
    return item


@pytest.fixture
def world(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    inventory_table: Any,
    orders_table: Any,
    order_fulfillments_table: Any,
) -> Dict[str, Any]:
    seeded = seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    orders_table.put_item(Item=ORDER)
    orders_table.put_item(Item=PAST_ORDER)
    orders_table.put_item(Item=FREE_ORDER)
    return seeded


def test_inv_m_06_01_a_kernel_stock_fulfillment_moves_line_stock_record_and_marker(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))

    result = _ok(_fulfill(quantity=2))

    assert result["order"]["orderId"] == ORDER_ID
    assert result["order"]["fulfillmentVersion"] == 1
    assert result["order"]["lineItems"][0]["fulfilledQuantity"] == 2
    assert result["order"]["lineItems"][0]["lineItemId"] == LINE
    assert result["order"]["unitId"] == PACK_3149
    assert result["order"]["unitCampaignId"] == CAMPAIGN
    assert "fulfillments" not in result["order"], "the participant field is its own resolver's answer"
    assert result["inventoryPosition"]["kernelPhysicalQty"] == 8
    assert result["inventoryPosition"]["version"] == 2

    record = result["fulfillment"]
    assert record["recordType"] == "FULFILL"
    assert record["source"] == "KERNEL_STOCK"
    assert record["quantity"] == 2
    assert record["orderId"] == ORDER_ID
    assert record["lineItemId"] == LINE
    assert record["productId"] == PRODUCT
    assert record["profileId"] == DEVON_PROFILE
    assert record["unitId"] == PACK_3149
    assert record["unitCampaignId"] == CAMPAIGN
    assert record["actorAccountId"] == account_id("Avery")
    assert record["reversalOfFulfillmentId"] is None

    stored = _stored_order(orders_table)
    assert int(stored["fulfillmentVersion"]) == 1
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 2
    assert stored["updatedAt"] != ORDER["updatedAt"], "a fulfilled line leaves the Order's updatedAt stale"
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 8

    rows = _fulfillment_rows(order_fulfillments_table)
    assert len(rows) == 1
    assert rows[0]["sk"] == ful.fulfillment_sort_key(rows[0]["createdAt"], rows[0]["fulfillmentId"])

    movements = _movement_rows(inventory_table)
    assert len(movements) == 2, "a fulfillment appends exactly one movement beside the receipt"
    movement = [row for row in movements if row["movementType"] == "INDIVIDUAL_FULFILL"][0]
    assert movement["kernelPhysicalDelta"] == -2
    assert movement["orderId"] == ORDER_ID
    assert movement["fulfillmentId"] == record["fulfillmentId"]
    assert movement["inventoryVersion"] == 2
    assert record["inventoryMovementId"] == movement["movementId"]


def test_fulfilling_a_pre_index_joined_order_populates_its_reporting_sort_key(
    world: Dict[str, Any], orders_table: Any
) -> None:
    from src.utils.order_keys import ORDER_SORT_KEY_ATTRIBUTE, build_order_sort_key

    _ok(_receipt(quantity=10))
    orders_table.update_item(
        Key={"campaignId": ORDER["campaignId"], "orderId": ORDER_ID},
        UpdateExpression="REMOVE orderSortKey",
    )
    assert "orderSortKey" not in _stored_order(orders_table)

    result = _ok(_fulfill(quantity=2))

    assert result["order"]["fulfillmentVersion"] == 1
    stored = _stored_order(orders_table)
    assert stored[ORDER_SORT_KEY_ATTRIBUTE] == build_order_sort_key(stored["orderDate"], ORDER_ID)


def test_inv_m_06_02_two_partial_fulfillments_of_one_line_cannot_double_spend_it(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    first = _ok(_fulfill(quantity=3, key="fulfill-a"))
    assert first["order"]["fulfillmentVersion"] == 1

    second = _ok(_fulfill(quantity=1, version=first["order"]["fulfillmentVersion"], key="fulfill-b"))
    assert second["order"]["fulfillmentVersion"] == 2
    assert int(_stored_line(orders_table, ORDER_ID)["fulfilledQuantity"]) == 4
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 6
    assert len(_fulfillment_rows(order_fulfillments_table)) == 2


def test_inv_m_06_03_external_council_fulfillment_never_opens_an_inventory_row(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    result = _ok(_fulfill(quantity=4, source="EXTERNAL_COUNCIL"))

    assert result["order"]["fulfillmentVersion"] == 1
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 4
    assert "inventoryPosition" not in result, "no Kernel position changed, so none is answered"
    assert _balance_row(inventory_table) is None
    assert _movement_rows(inventory_table) == []

    record = result["fulfillment"]
    assert record["source"] == "EXTERNAL_COUNCIL"
    assert record["inventoryMovementId"] is None
    rows = _fulfillment_rows(order_fulfillments_table)
    assert len(rows) == 1
    assert int(_stored_order(orders_table)["fulfillmentVersion"]) == 1


def test_inv_m_06_04_excess_quantity_is_refused_before_anything_is_written(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    refused = assert_is_error(_fulfill(quantity=5), "INVALID_INPUT")

    assert "unfulfilled" in refused["message"]
    assert _fulfillment_rows(order_fulfillments_table) == []
    assert [row for row in _movement_rows(inventory_table) if row["movementType"] == "INDIVIDUAL_FULFILL"] == []
    assert int(_stored_order(orders_table)["fulfillmentVersion"]) == 0
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 10


def test_inv_m_06_05_an_unknown_line_and_a_bad_quantity_are_the_callers_to_fix(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    assert_is_error(_fulfill(line_item_id="line-nobody-minted"), "INVALID_INPUT")
    assert_is_error(_fulfill(quantity=0), "INVALID_INPUT")
    assert_is_error(_fulfill(quantity=-1), "INVALID_INPUT")
    assert_is_error(_fulfill(quantity="two"), "INVALID_INPUT")
    assert_is_error(_fulfill(source="NOT_A_SOURCE"), "INVALID_INPUT")
    assert_is_error(_fulfill(version=None), "INVALID_INPUT")
    assert_is_error(_fulfill(version=-1), "INVALID_INPUT")
    assert_is_error(_fulfill(version="zero"), "INVALID_INPUT")
    assert_is_error(_fulfill(version=True), "INVALID_INPUT")
    assert _fulfillment_rows(order_fulfillments_table) == []


def test_inv_m_06_06_scout_custody_is_not_a_choice_this_mutation_gets_to_make(
    world: Dict[str, Any], inventory_table: Any, order_fulfillments_table: Any
) -> None:
    refused = assert_is_error(_fulfill(source="SCOUT_CUSTODY"), "INVALID_INPUT")

    assert "SCOUT_CUSTODY" not in refused["message"]
    assert "KERNEL_STOCK" not in refused["message"]
    assert "EXTERNAL_COUNCIL" not in refused["message"]
    assert "Stock with Scouts" in refused["message"]
    assert "Unit stock" in refused["message"]
    assert "direct from Council" in refused["message"]
    assert _fulfillment_rows(order_fulfillments_table) == []
    assert _movement_rows(inventory_table) == []


def test_inv_m_06_07_a_stale_version_conflicts_instead_of_over_fulfilling(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    _ok(_fulfill(quantity=1, key="screen-one"))

    refused = assert_is_error(_fulfill(quantity=2, version=0, key="screen-two"), "CONFLICT")

    assert refused["errorCode"] == "CONFLICT"
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 1
    assert len(_fulfillment_rows(order_fulfillments_table)) == 1
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 9


def test_inv_m_06_08_a_retry_with_the_same_key_replays_and_writes_nothing_twice(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    first = _ok(_fulfill(quantity=2, key="retry-me"))

    again = _ok(_fulfill(quantity=2, key="retry-me"))

    assert again == first
    assert len(_fulfillment_rows(order_fulfillments_table)) == 1
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 2
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 8

    changed = assert_is_error(_fulfill(quantity=3, key="retry-me"), "INVALID_INPUT")
    assert "idempotencyKey" in changed["message"] or "fingerprint" in changed["message"]


def _replay_stale_order_read(monkeypatch: pytest.MonkeyPatch, stale_order: Dict[str, Any]) -> None:
    live_reload = inventory_operations._reload_order
    served = False

    def reload_stale_once(key: Mapping[str, str]) -> Optional[Dict[str, Any]]:
        nonlocal served
        if not served:
            served = True
            return dict(stale_order)
        return live_reload(key)

    monkeypatch.setattr(inventory_operations, "_reload_order", reload_stale_once)


def test_func_5_a_fulfillment_from_a_stale_snapshot_cannot_commit_against_a_newer_version(
    world: Dict[str, Any],
    inventory_table: Any,
    orders_table: Any,
    order_fulfillments_table: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ok(_receipt(quantity=10))
    stale_read = _stored_order(orders_table)
    _ok(_fulfill(quantity=2, version=0, key="race-first"))

    _replay_stale_order_read(monkeypatch, stale_read)
    refused = assert_is_error(_fulfill(quantity=3, version=1, key="race-second"), "CONFLICT")

    assert refused["errorCode"] == "CONFLICT"
    stored = _stored_order(orders_table)
    assert int(stored["fulfillmentVersion"]) == 1
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 2
    assert len(_fulfillment_rows(order_fulfillments_table)) == 1
    fulfill_movements = [row for row in _movement_rows(inventory_table) if row["movementType"] == "INDIVIDUAL_FULFILL"]
    assert len(fulfill_movements) == 1
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 8
    markers = [row for row in order_fulfillments_table.scan()["Items"] if str(row["pk"]).startswith("IDEM#")]
    assert len(markers) == 1, "a refused fulfillment must not leave a marker behind"

    retried = _ok(_fulfill(quantity=2, version=1, key="race-second"))
    assert retried["order"]["fulfillmentVersion"] == 2
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 4
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 6
    assert len(_fulfillment_rows(order_fulfillments_table)) == 2


def test_inv_m_06_09_kernel_stock_is_limited_to_the_stock_no_event_has_claimed(
    world: Dict[str, Any], inventory_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    _ok(
        _call(
            "issueStockToScout",
            "Avery",
            mutation={
                "unitCampaignId": CAMPAIGN,
                "campaignId": str(PROFILES["Devon"]["campaignId"]),
                "profileId": DEVON_PROFILE,
                "productId": PRODUCT,
                "quantity": 7,
                **_idem("issue-before-fulfill"),
            },
        )
    )

    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 3
    refused = assert_is_error(_fulfill(quantity=4), "INVALID_INPUT")

    assert "unassigned" in refused["message"]
    assert _fulfillment_rows(order_fulfillments_table) == []
    _ok(_fulfill(quantity=3, key="fulfill-the-rest"))


def test_inv_m_06_10_kernel_stock_without_a_balance_row_is_refused_external_stock_is_not(
    world: Dict[str, Any], inventory_table: Any, order_fulfillments_table: Any
) -> None:
    assert_is_error(_fulfill(quantity=1, source="KERNEL_STOCK"), "INVALID_INPUT")
    _ok(_fulfill(quantity=1, source="EXTERNAL_COUNCIL", key="external-no-balance"))
    assert _balance_row(inventory_table) is None


def test_inv_m_06_11_the_stock_comes_from_the_campaign_the_order_originate_in(
    world: Dict[str, Any], inventory_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10, campaign=CAMPAIGN, key="receipt-fall"))
    _ok(_receipt(quantity=6, campaign=ORIGIN_OTHER, key="receipt-spring"))

    result = _ok(_fulfill(order_id=PAST_ORDER_ID, quantity=4))

    assert result["inventoryPosition"]["unitCampaignId"] == ORIGIN_OTHER
    assert _balance_row(inventory_table, campaign=ORIGIN_OTHER)["kernelPhysicalQty"] == 2
    assert _balance_row(inventory_table, campaign=CAMPAIGN)["kernelPhysicalQty"] == 10
    rows = _fulfillment_rows(order_fulfillments_table, PAST_ORDER_ID)
    assert rows[0]["unitCampaignId"] == ORIGIN_OTHER


def test_inv_m_06_12_an_independent_order_has_no_unit_admin_to_ask(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    refused = assert_is_error(_fulfill(order_id=FREE_ORDER_ID), "FORBIDDEN")

    assert "no originating Unit" in refused["message"]
    assert _fulfillment_rows(order_fulfillments_table, FREE_ORDER_ID) == []


def test_inv_m_06_13_a_scout_and_a_foreign_admin_are_both_refused(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    assert_is_error(_fulfill(caller="Devon"), "NOT_FOUND")
    assert_is_error(_fulfill(caller="Riley"), "NOT_FOUND")
    assert_is_error(_fulfill(caller="Blake"), "NOT_FOUND")
    assert _fulfillment_rows(order_fulfillments_table) == []


def test_inv_m_06_14_an_unparsable_order_id_and_a_missing_order_are_told_apart(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    refused = assert_is_error(_fulfill(order_id="ORDER#only-a-uuid"), "INVALID_INPUT")
    assert "campaign" in refused["message"]
    assert_is_error(_fulfill(order_id="ORDER#camp-devon-fixture#no-such-order"), "NOT_FOUND")
    assert _fulfillment_rows(order_fulfillments_table) == []


def test_inv_m_06_15_a_line_that_carries_no_product_cannot_be_fulfilled(
    world: Dict[str, Any], orders_table: Any, order_fulfillments_table: Any
) -> None:
    broken = order_line_item()
    del broken["productId"]
    orders_table.update_item(
        Key={"campaignId": ORDER["campaignId"], "orderId": ORDER_ID},
        UpdateExpression="SET lineItems = :lines",
        ExpressionAttributeValues={":lines": [broken]},
    )
    _ok(_receipt(quantity=10))

    assert_is_error(_fulfill(quantity=1), "INVALID_INPUT")
    assert _fulfillment_rows(order_fulfillments_table) == []


def test_inv_m_06_16_a_kernel_fulfillment_needs_the_originating_campaign(
    world: Dict[str, Any], orders_table: Any, order_fulfillments_table: Any
) -> None:
    orders_table.update_item(
        Key={"campaignId": ORDER["campaignId"], "orderId": ORDER_ID},
        UpdateExpression="REMOVE unitCampaignId",
    )

    assert_is_error(_fulfill(quantity=1), "INVALID_INPUT")
    assert _fulfillment_rows(order_fulfillments_table) == []


def test_inv_m_06_17_a_replayed_answer_is_rebuilt_from_the_rows_it_wrote(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    _ok(_fulfill(quantity=2, key="vanishing"))
    _strip_marker_payload(order_fulfillments_table, FULFILL_LINE_FIELD)
    record = _fulfillment_rows(order_fulfillments_table)[0]
    record_id = str(record["fulfillmentId"])

    again = _ok(_fulfill(quantity=2, key="vanishing"))
    assert again["fulfillment"]["fulfillmentId"] == record_id
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 2
    assert len(_fulfillment_rows(order_fulfillments_table)) == 1
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 8

    order_fulfillments_table.delete_item(Key={"pk": ORDER_ID, "sk": record["sk"]})
    assert_is_error(_fulfill(quantity=2, key="vanishing"), "INTERNAL_ERROR")
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 2


def _fulfillment_id_of(fulfillments_table: Any, order_id: str = ORDER_ID) -> str:
    rows = [row for row in _fulfillment_rows(fulfillments_table, order_id) if row["recordType"] == "FULFILL"]
    assert len(rows) == 1, rows
    return str(rows[0]["fulfillmentId"])


def test_inv_m_07_01_reversing_a_kernel_fulfillment_restores_stock_and_demand_once(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    fulfilled = _ok(_fulfill(quantity=3))
    fulfillment_id = str(fulfilled["fulfillment"]["fulfillmentId"])

    result = _ok(_reverse(fulfillment_id=fulfillment_id, version=1))

    assert result["order"]["fulfillmentVersion"] == 2
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 0
    assert result["inventoryPosition"]["kernelPhysicalQty"] == 10
    assert result["reversal"]["recordType"] == "REVERSAL"
    assert result["reversal"]["source"] == "KERNEL_STOCK"
    assert result["reversal"]["quantity"] == 3
    assert result["reversal"]["reversalOfFulfillmentId"] == fulfillment_id
    assert result["reversal"]["lineItemId"] == LINE
    assert result["reversal"]["productId"] == PRODUCT

    rows = _fulfillment_rows(order_fulfillments_table)
    assert len(rows) == 2
    reversal = [row for row in rows if row["recordType"] == "REVERSAL"][0]
    assert reversal["sk"] == ful.reversal_sort_key(fulfillment_id)

    movements = [row for row in _movement_rows(inventory_table) if row["movementType"] == "REVERSAL"]
    assert len(movements) == 1
    assert movements[0]["kernelPhysicalDelta"] == 3
    assert movements[0]["fulfillmentId"] == fulfillment_id
    assert movements[0]["orderId"] == ORDER_ID
    assert movements[0]["inventoryVersion"] == 3
    assert reversal["inventoryMovementId"] == movements[0]["movementId"]


def test_func_5_a_reversal_from_a_stale_snapshot_cannot_commit_against_a_newer_version(
    world: Dict[str, Any],
    inventory_table: Any,
    orders_table: Any,
    order_fulfillments_table: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ok(_receipt(quantity=10))
    first_id = str(_ok(_fulfill(quantity=2, version=0, key="reverse-race-first"))["fulfillment"]["fulfillmentId"])
    stale_read = _stored_order(orders_table)
    _ok(_fulfill(quantity=2, version=1, key="reverse-race-second"))

    _replay_stale_order_read(monkeypatch, stale_read)
    refused = assert_is_error(_reverse(fulfillment_id=first_id, version=2, key="reverse-race-undo"), "CONFLICT")

    assert refused["errorCode"] == "CONFLICT"
    stored = _stored_order(orders_table)
    assert int(stored["fulfillmentVersion"]) == 2
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 4
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 6
    rows = _fulfillment_rows(order_fulfillments_table)
    assert [row["recordType"] for row in rows] == ["FULFILL", "FULFILL"]
    assert [row for row in _movement_rows(inventory_table) if row["movementType"] == "REVERSAL"] == []

    retried = _ok(_reverse(fulfillment_id=first_id, version=2, key="reverse-race-undo"))
    assert retried["order"]["fulfillmentVersion"] == 3
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 2
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 8
    assert [row["recordType"] for row in _fulfillment_rows(order_fulfillments_table)] == [
        "FULFILL",
        "FULFILL",
        "REVERSAL",
    ]


def test_inv_m_07_02_reversing_an_external_fulfillment_restores_demand_only(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    fulfilled = _ok(_fulfill(quantity=4, source="EXTERNAL_COUNCIL"))

    result = _ok(_reverse(fulfillment_id=str(fulfilled["fulfillment"]["fulfillmentId"]), version=1))

    assert result["order"]["fulfillmentVersion"] == 2
    assert int(_stored_line(orders_table)["fulfilledQuantity"]) == 0
    assert "inventoryPosition" not in result
    assert _balance_row(inventory_table) is None
    assert _movement_rows(inventory_table) == []
    stored_reversal = _fulfillment_rows(order_fulfillments_table)[1]
    assert "inventoryMovementId" not in stored_reversal, "an external reversal claims no stock moved"
    assert ful.fulfillment_payload(stored_reversal)["inventoryMovementId"] is None


def test_inv_m_07_03_reversing_a_custody_fulfillment_returns_custody_not_kernel_stock(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    _ok(
        _call(
            "issueStockToScout",
            "Avery",
            mutation={
                "unitCampaignId": CAMPAIGN,
                "campaignId": str(PROFILES["Devon"]["campaignId"]),
                "profileId": DEVON_PROFILE,
                "productId": PRODUCT,
                "quantity": 5,
                **_idem("issue-for-custody-reversal"),
            },
        )
    )
    kernel_after_issue = _balance_row(inventory_table)["kernelPhysicalQty"]
    _plant_fulfillment(
        order_fulfillments_table,
        order=ORDER,
        fulfillment_id="ful-custody-1",
        source="SCOUT_CUSTODY",
        quantity=2,
    )
    _sale_fulfilled_line(orders_table, ORDER, quantity=2, version=1)
    result = _ok(_reverse(fulfillment_id="ful-custody-1", version=1))

    assert result["order"]["fulfillmentVersion"] == 2
    assert int(result["order"]["lineItems"][0]["fulfilledQuantity"]) == 0
    assert "inventoryPosition" not in result, "the Kernel's position did not change"
    assert _custody_row(inventory_table)["withScoutQty"] == 7
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == kernel_after_issue
    movements = [row for row in _movement_rows(inventory_table) if row["movementType"] == "REVERSAL"]
    assert len(movements) == 1
    assert movements[0]["withScoutDelta"] == 2
    assert movements[0]["kernelPhysicalDelta"] == 0
    assert movements[0]["profileId"] == DEVON_PROFILE
    assert movements[0]["fulfillmentId"] == "ful-custody-1"


def test_inv_m_07_04_a_second_reversal_of_one_fulfillment_conflicts(
    world: Dict[str, Any], inventory_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    fulfillment_id = str(_ok(_fulfill(quantity=3))["fulfillment"]["fulfillmentId"])
    _ok(_reverse(fulfillment_id=fulfillment_id, version=1, key="reverse-first"))

    refused = assert_is_error(_reverse(fulfillment_id=fulfillment_id, version=2, key="reverse-again"), "CONFLICT")

    assert refused["errorCode"] == "CONFLICT"
    reversals = [row for row in _fulfillment_rows(order_fulfillments_table) if row["recordType"] == "REVERSAL"]
    assert len(reversals) == 1
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 10
    assert len([row for row in _movement_rows(inventory_table) if row["movementType"] == "REVERSAL"]) == 1


def test_second_reversal_with_remaining_fulfillment_reports_already_reversed(
    world: Dict[str, Any], inventory_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    first_id = str(_ok(_fulfill(quantity=2, version=0, key="fulfill-first"))["fulfillment"]["fulfillmentId"])
    _ok(_fulfill(quantity=2, version=1, key="fulfill-second"))
    _ok(_reverse(fulfillment_id=first_id, version=2, key="reverse-first"))

    refused = assert_is_error(_reverse(fulfillment_id=first_id, version=3, key="reverse-again"), "CONFLICT")

    assert refused["errorCode"] == "CONFLICT"
    assert refused["message"] == "This fulfillment record has already been reversed."
    reversals = [row for row in _fulfillment_rows(order_fulfillments_table) if row["recordType"] == "REVERSAL"]
    assert len(reversals) == 1
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 8
    assert len([row for row in _movement_rows(inventory_table) if row["movementType"] == "REVERSAL"]) == 1


def test_inv_m_07_05_a_reversal_record_cannot_itself_be_reversed(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    fulfillment_id = str(_ok(_fulfill(quantity=3))["fulfillment"]["fulfillmentId"])
    reversal_id = str(
        _ok(_reverse(fulfillment_id=fulfillment_id, version=1, key="reverse-once"))["reversal"]["fulfillmentId"]
    )

    refused = assert_is_error(
        _reverse(fulfillment_id=reversal_id, version=2, key="reverse-the-reversal"), "INVALID_INPUT"
    )

    assert "REVERSAL" in refused["message"]
    assert len(_fulfillment_rows(order_fulfillments_table)) == 2


def test_inv_m_07_06_an_id_from_another_order_is_not_found_here(
    world: Dict[str, Any], inventory_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10, key="receipt-miss"))
    fulfillment_id = str(_ok(_fulfill(quantity=2, key="fulfill-miss"))["fulfillment"]["fulfillmentId"])

    assert_is_error(_reverse(order_id=PAST_ORDER_ID, fulfillment_id=fulfillment_id), "NOT_FOUND")
    assert_is_error(_reverse(fulfillment_id="ful-never-written"), "NOT_FOUND")

    assert len(_fulfillment_rows(order_fulfillments_table)) == 1
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 8


def test_inv_m_07_07_a_stale_version_conflicts_and_a_retry_replays(
    world: Dict[str, Any], inventory_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    fulfillment_id = str(_ok(_fulfill(quantity=3))["fulfillment"]["fulfillmentId"])

    assert_is_error(_reverse(fulfillment_id=fulfillment_id, version=0, key="stale-reverse"), "CONFLICT")
    first = _ok(_reverse(fulfillment_id=fulfillment_id, version=1, key="good-reverse"))
    again = _ok(_reverse(fulfillment_id=fulfillment_id, version=1, key="good-reverse"))
    assert again == first

    assert_is_error(_reverse(caller="Riley", fulfillment_id=fulfillment_id, key="foreign-reverse"), "NOT_FOUND")
    assert int(_fulfillment_rows(order_fulfillments_table)[1]["quantity"]) == 3


def test_inv_m_07_08_a_line_that_no_longer_holds_the_quantity_conflicts(
    world: Dict[str, Any], orders_table: Any, order_fulfillments_table: Any
) -> None:
    _plant_fulfillment(
        order_fulfillments_table,
        order=ORDER,
        fulfillment_id="ful-planted-3",
        source="EXTERNAL_COUNCIL",
        quantity=3,
    )

    refused = assert_is_error(_reverse(fulfillment_id="ful-planted-3"), "CONFLICT")

    assert "fulfilledQuantity" in refused["message"]
    assert len(_fulfillment_rows(order_fulfillments_table)) == 1


def test_inv_m_07_09_a_custody_reversal_without_an_originating_campaign_is_refused(
    world: Dict[str, Any], orders_table: Any, order_fulfillments_table: Any
) -> None:
    _plant_fulfillment(
        order_fulfillments_table,
        order={key: value for key, value in ORDER.items() if key != "unitCampaignId"},
        fulfillment_id="ful-no-scope",
        source="SCOUT_CUSTODY",
        quantity=1,
    )
    _sale_fulfilled_line(orders_table, ORDER, quantity=1, version=1)

    assert_is_error(_reverse(fulfillment_id="ful-no-scope", version=1), "INVALID_INPUT")
    assert len(_fulfillment_rows(order_fulfillments_table)) == 1


def test_inv_q_03_01_the_admin_sees_source_actor_movement_and_reversal(
    world: Dict[str, Any], inventory_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    fulfillment_id = str(_ok(_fulfill(quantity=4, key="audit-fulfill"))["fulfillment"]["fulfillmentId"])
    reversal = _ok(_reverse(fulfillment_id=fulfillment_id, version=1, key="audit-reverse"))

    page = _ok(_audit())

    assert page["pageInfo"]["hasNextPage"] is False
    assert page["pageInfo"]["endCursor"] is None
    items = page["items"]
    assert [item["recordType"] for item in items] == ["FULFILL", "REVERSAL"]
    assert items[0]["fulfillmentId"] == fulfillment_id
    assert items[1]["fulfillmentId"] == reversal["reversal"]["fulfillmentId"]
    assert all(item["actorAccountId"] == account_id("Avery") for item in items)
    assert all(item["inventoryMovementId"] for item in items), "both records moved Kernel stock"
    assert items[1]["reversalOfFulfillmentId"] == fulfillment_id
    assert all(item["source"] == "KERNEL_STOCK" for item in items)
    assert items[0]["createdAt"] <= items[1]["createdAt"]


def test_inv_q_03_02_a_history_is_ordered_by_when_it_happened(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    _plant_fulfillment(
        order_fulfillments_table,
        order=ORDER,
        fulfillment_id="ful-later",
        source="EXTERNAL_COUNCIL",
        quantity=1,
        created_at="2026-11-09T08:00:00+00:00",
    )
    _plant_fulfillment(
        order_fulfillments_table,
        order=ORDER,
        fulfillment_id="ful-earlier",
        source="EXTERNAL_COUNCIL",
        quantity=1,
        created_at="2026-11-05T08:00:00+00:00",
    )
    order_fulfillments_table.put_item(
        Item=dict(
            ful.build_fulfillment_item(
                fulfillment_id="rev-of-earlier",
                order_id=ORDER_ID,
                campaign_id=ORDER["campaignId"],
                profile_id=ORDER["profileId"],
                unit_id=PACK_3149,
                unit_campaign_id=CAMPAIGN,
                line_item_id=LINE,
                product_id=PRODUCT,
                record_type=ful.RECORD_TYPE_REVERSAL,
                quantity=1,
                source="EXTERNAL_COUNCIL",
                actor_account_id=account_id("Avery"),
                created_at="2026-11-06T08:00:00+00:00",
                reversal_of_fulfillment_id="ful-earlier",
            )
        )
    )

    items = _ok(_audit())["items"]

    assert [item["fulfillmentId"] for item in items] == ["ful-earlier", "rev-of-earlier", "ful-later"]


def test_inv_q_03_03_only_an_admin_of_the_originating_unit_reads_the_audit(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    _plant_fulfillment(
        order_fulfillments_table, order=ORDER, fulfillment_id="ful-audit", source="EXTERNAL_COUNCIL", quantity=1
    )

    assert_is_error(_audit(caller="Devon"), "NOT_FOUND")
    assert_is_error(_audit(caller="Riley"), "NOT_FOUND")
    assert_is_error(_audit(caller=None), "UNAUTHORIZED")
    assert_is_error(_audit(order_id=FREE_ORDER_ID), "NOT_FOUND")
    assert_is_error(_audit(order_id="ORDER#bare-uuid"), "INVALID_INPUT")


def test_inv_q_03_04_pages_walk_one_orders_history_and_no_other(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    for index in range(3):
        _plant_fulfillment(
            order_fulfillments_table,
            order=ORDER,
            fulfillment_id=f"ful-page-{index}",
            source="EXTERNAL_COUNCIL",
            quantity=1,
            created_at=f"2026-11-0{index + 4}T08:00:00+00:00",
        )
    _plant_fulfillment(
        order_fulfillments_table,
        order=PAST_ORDER,
        fulfillment_id="ful-other-order",
        source="EXTERNAL_COUNCIL",
        quantity=1,
    )

    first = _ok(_audit(page={"limit": 2}))
    assert [item["fulfillmentId"] for item in first["items"]] == ["ful-page-0", "ful-page-1"]
    assert first["pageInfo"]["hasNextPage"] is True

    second = _ok(_audit(page={"limit": 2, "cursor": first["pageInfo"]["endCursor"]}))
    assert [item["fulfillmentId"] for item in second["items"]] == ["ful-page-2"]
    assert second["pageInfo"]["hasNextPage"] is False

    assert_is_error(
        _audit(order_id=PAST_ORDER_ID, page={"limit": 1, "cursor": first["pageInfo"]["endCursor"]}), "INVALID_INPUT"
    )


def test_inv_q_03_05_the_participant_projection_never_carries_the_audit_fields(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    _plant_fulfillment(
        order_fulfillments_table, order=ORDER, fulfillment_id="ful-split", source="KERNEL_STOCK", quantity=1
    )
    row = _fulfillment_rows(order_fulfillments_table)[0]

    admin_view = ful.fulfillment_payload(row)
    participant_view = ful.participant_fulfillment_payload(row)

    assert {"actorAccountId", "inventoryMovementId"} <= set(admin_view)
    assert set(admin_view) - set(participant_view) == set(ful.ADMIN_ONLY_FULFILLMENT_FIELDS)
    assert "actorAccountId" not in participant_view and "inventoryMovementId" not in participant_view
    assert participant_view["quantity"] == 1 and participant_view["source"] == "KERNEL_STOCK"

    items = _ok(_audit())["items"]
    assert "actorAccountId" in items[0], "the admin query keeps what the participant field drops"


def test_inv_q_03_06_an_order_with_no_history_answers_an_empty_page(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    page = _ok(_audit())

    assert page["items"] == []
    assert page["pageInfo"] == {"endCursor": None, "hasNextPage": False}
    assert _fulfillment_rows(order_fulfillments_table) == []


def test_inv_q_03_07_an_argument_that_is_not_a_page_object_is_refused(
    world: Dict[str, Any], order_fulfillments_table: Any
) -> None:
    assert_is_error(_audit(page="first"), "INVALID_INPUT")
    assert_is_error(_call(ORDER_FULFILLMENTS_FIELD, "Avery", arguments={}), "INVALID_INPUT")


DEVON_CAMPAIGN = str(PROFILES["Devon"]["campaignId"])
EMERY_CAMPAIGN = str(PROFILES["Emery"]["campaignId"])


def _orders(
    caller: Optional[str] = "Avery",
    *,
    unit_campaign_id: Any = CAMPAIGN,
    campaign_id: Any = DEVON_CAMPAIGN,
    page: Any = None,
) -> Any:
    arguments: Dict[str, Any] = {"unitCampaignId": unit_campaign_id, "campaignId": campaign_id}
    if page is not None:
        arguments["page"] = page
    return _call(UNIT_SCOUT_ORDERS_FIELD, caller, arguments=arguments)


def test_the_unit_admin_reads_the_orders_taken_under_her_own_campaign(world: Dict[str, Any], orders_table: Any) -> None:
    page = _ok(_orders())

    assert [order["orderId"] for order in page["items"]] == [ORDER_ID]
    order = page["items"][0]
    assert order["profileId"] == DEVON_PROFILE
    assert order["campaignId"] == DEVON_CAMPAIGN
    assert order["unitId"] == PACK_3149
    assert order["unitCampaignId"] == CAMPAIGN
    assert order["fulfillmentVersion"] == 0
    assert order["lineItems"] == [
        {
            "lineItemId": LINE,
            "productId": PRODUCT,
            "productName": "Fixture Trail Mix",
            "quantity": 4,
            "fulfilledQuantity": 0,
        }
    ]
    assert page["pageInfo"] == {"endCursor": None, "hasNextPage": False}


def test_a_foreign_origin_and_an_independent_sale_sit_in_the_partition_and_are_not_answered(
    world: Dict[str, Any], orders_table: Any
) -> None:
    assert _ok(_orders(campaign_id=EMERY_CAMPAIGN))["items"] == []

    assert _ok(_orders(campaign_id=str(PROFILES["Riley"]["campaignId"])))["items"] == []

    spring = _ok(_orders(unit_campaign_id=ORIGIN_OTHER, campaign_id=EMERY_CAMPAIGN))
    assert [order["orderId"] for order in spring["items"]] == [PAST_ORDER_ID]
    assert spring["items"][0]["unitCampaignId"] == ORIGIN_OTHER
    assert _ok(_orders(unit_campaign_id=ORIGIN_OTHER, campaign_id=DEVON_CAMPAIGN))["items"] == []


def test_a_caller_who_does_not_admin_the_origin_scope_is_refused(world: Dict[str, Any]) -> None:
    assert_is_error(_orders(caller="Devon"), "NOT_FOUND")
    assert_is_error(_orders(caller="Riley"), "NOT_FOUND")
    assert_is_error(_orders(caller=None), "UNAUTHORIZED")


def test_the_projection_carries_no_customer_contact_detail(world: Dict[str, Any]) -> None:
    order = _ok(_orders())["items"][0]

    assert set(order) == {
        "orderId",
        "profileId",
        "campaignId",
        "unitId",
        "unitCampaignId",
        "customerName",
        "orderDate",
        "fulfillmentVersion",
        "lineItems",
    }
    assert set(order["lineItems"][0]) == {"lineItemId", "productId", "productName", "quantity", "fulfilledQuantity"}
    for leaked in ("customerPhone", "phone", "address", "notes", "paymentMethod", "totalAmount", "status"):
        assert leaked not in order


def test_a_line_written_before_stable_ids_answers_no_identity_and_zero_fulfilled(
    world: Dict[str, Any], orders_table: Any
) -> None:
    legacy = dict(ORDER)
    legacy_line = {
        k: v
        for k, v in ORDER["lineItems"][0].items()
        if k not in (ful.LINE_ITEM_ID_ATTRIBUTE, ful.FULFILLED_QUANTITY_ATTRIBUTE)
    }
    legacy[ful.LINE_ITEMS_ATTRIBUTE] = [legacy_line]
    legacy.pop(ful.FULFILLMENT_VERSION_ATTRIBUTE, None)
    orders_table.put_item(Item=legacy)

    order = _ok(_orders())["items"][0]

    assert order["lineItems"][0]["lineItemId"] is None
    assert order["lineItems"][0]["fulfilledQuantity"] == 0
    assert order["fulfillmentVersion"] == 0


def test_newest_first_compares_the_instant_and_not_the_text_of_the_timestamp(
    world: Dict[str, Any], orders_table: Any
) -> None:
    behind = sold_order_item("Devon", suffix="order-offset", unit_id=PACK_3149, unit_campaign_id=CAMPAIGN)
    behind[ORDER_DATE_ATTRIBUTE] = "2026-12-09T09:00:00+01:00"
    ahead = sold_order_item("Devon", suffix="order-zulu", unit_id=PACK_3149, unit_campaign_id=CAMPAIGN)
    ahead[ORDER_DATE_ATTRIBUTE] = "2026-12-09T08:30:00Z"
    unreadable = sold_order_item("Devon", suffix="order-unreadable", unit_id=PACK_3149, unit_campaign_id=CAMPAIGN)
    unreadable[ORDER_DATE_ATTRIBUTE] = "the ninth of December, roughly"
    for item in (behind, ahead, unreadable):
        orders_table.put_item(Item=item)

    first = _ok(_orders(page={"limit": 2}))

    assert [order["orderId"] for order in first["items"]] == [str(ahead["orderId"]), str(behind["orderId"])]
    assert first["pageInfo"]["hasNextPage"] is True

    second = _ok(_orders(page={"limit": 2, "cursor": first["pageInfo"]["endCursor"]}))

    assert first["items"][0]["orderDate"] == "2026-12-09T08:30:00Z"
    assert second["items"][-1]["orderId"] == str(unreadable["orderId"])
    assert second["items"][-1]["orderDate"] == "the ninth of December, roughly"
    assert str(ahead["orderId"]) not in [order["orderId"] for order in second["items"]]


def test_orders_are_paged_newest_first_and_the_cursor_belongs_to_one_campaign_pair(
    world: Dict[str, Any], orders_table: Any
) -> None:
    older = sold_order_item("Devon", suffix="order-old", unit_id=PACK_3149, unit_campaign_id=CAMPAIGN)
    older[ORDER_DATE_ATTRIBUTE] = "2026-11-01T08:00:00+00:00"
    newest = sold_order_item("Devon", suffix="order-new", unit_id=PACK_3149, unit_campaign_id=CAMPAIGN)
    newest[ORDER_DATE_ATTRIBUTE] = "2026-11-09T08:00:00+00:00"
    orders_table.put_item(Item=older)
    orders_table.put_item(Item=newest)

    first = _ok(_orders(page={"limit": 2}))
    assert [order["orderId"] for order in first["items"]] == [
        str(newest["orderId"]),
        str(older["orderId"]),
    ]
    assert first["pageInfo"]["hasNextPage"] is True

    second = _ok(_orders(page={"limit": 2, "cursor": first["pageInfo"]["endCursor"]}))
    assert [order["orderId"] for order in second["items"]] == [ORDER_ID]
    assert second["pageInfo"]["hasNextPage"] is False

    assert_is_error(
        _orders(campaign_id=EMERY_CAMPAIGN, page={"limit": 1, "cursor": first["pageInfo"]["endCursor"]}),
        "INVALID_INPUT",
    )
    assert_is_error(
        _orders(unit_campaign_id=ORIGIN_OTHER, page={"limit": 1, "cursor": first["pageInfo"]["endCursor"]}),
        "INVALID_INPUT",
    )


def test_arguments_that_are_not_an_order_list_request_are_refused(world: Dict[str, Any]) -> None:
    assert_is_error(_call(UNIT_SCOUT_ORDERS_FIELD, "Avery", arguments={"campaignId": DEVON_CAMPAIGN}), "INVALID_INPUT")
    assert_is_error(_call(UNIT_SCOUT_ORDERS_FIELD, "Avery", arguments={"unitCampaignId": CAMPAIGN}), "INVALID_INPUT")
    assert_is_error(_orders(campaign_id=""), "INVALID_INPUT")
    assert_is_error(_orders(campaign_id="x" * 300), "INVALID_INPUT")
    assert_is_error(_orders(page="first"), "INVALID_INPUT")


def test_the_order_partition_is_read_wholly_and_consistently(
    world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    pages = [
        {"Items": [dict(ORDER)], "LastEvaluatedKey": {"campaignId": DEVON_CAMPAIGN, "orderId": ORDER_ID}},
        {"Items": [dict(PAST_ORDER)]},
    ]
    calls: List[Dict[str, Any]] = []

    class TwoPageOrders:
        def query(self, **kwargs: Any) -> Dict[str, Any]:
            calls.append(kwargs)
            return pages[len(calls) - 1]

    monkeypatch.setattr(type(ful.tables), "orders", property(lambda self: TwoPageOrders()))

    rows = ful.scout_campaign_order_rows(DEVON_CAMPAIGN)

    assert [str(row[ful.ORDER_ID_ATTRIBUTE]) for row in rows] == [ORDER_ID, PAST_ORDER_ID]
    assert len(calls) == 2, "the walk stopped at the first page"
    assert calls[1].get("ExclusiveStartKey") == {"campaignId": DEVON_CAMPAIGN, "orderId": ORDER_ID}
    assert all(call["ConsistentRead"] is True for call in calls)
    assert all("IndexName" not in call for call in calls), "the base table carries the campaignId hash key"


def _assert_unit_order_projection(order: Dict[str, Any], *, version: int, fulfilled: int) -> None:
    assert set(order) == {
        "orderId",
        "profileId",
        "campaignId",
        "unitId",
        "unitCampaignId",
        "customerName",
        "orderDate",
        "fulfillmentVersion",
        "lineItems",
    }
    assert order["orderId"] == ORDER_ID
    assert order["fulfillmentVersion"] == version
    assert len(order["lineItems"]) == 1
    line = order["lineItems"][0]
    assert set(line) == {"lineItemId", "productId", "productName", "quantity", "fulfilledQuantity"}
    assert line["lineItemId"] == LINE
    assert line["productId"] == PRODUCT
    assert line["quantity"] == 4
    assert line["fulfilledQuantity"] == fulfilled


def test_fulfill_and_reverse_answer_only_the_unit_order_projection_for_fresh_and_replayed_writes(
    world: Dict[str, Any], orders_table: Any
) -> None:
    orders_table.update_item(
        Key={"campaignId": ORDER["campaignId"], "orderId": ORDER_ID},
        UpdateExpression=(
            "SET customerPhone = :phone, customerAddress = :address, notes = :notes, "
            "#status = :status, confirmedBy = :by, confirmedAt = :at"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":phone": "555-0100",
            ":address": "123 Private Way",
            ":notes": "Leave at side door",
            ":status": "CONFIRMED",
            ":by": "ACCOUNT#admin",
            ":at": "2026-11-07T09:00:00+00:00",
        },
    )
    _ok(_receipt(quantity=10))

    fresh_fulfill = _ok(_fulfill(quantity=2, key="sec1-fulfill"))
    _assert_unit_order_projection(fresh_fulfill["order"], version=1, fulfilled=2)

    replayed_fulfill = _ok(_fulfill(quantity=2, key="sec1-fulfill"))
    assert replayed_fulfill == fresh_fulfill
    _assert_unit_order_projection(replayed_fulfill["order"], version=1, fulfilled=2)

    fulfillment_id = str(fresh_fulfill["fulfillment"]["fulfillmentId"])
    fresh_reverse = _ok(_reverse(fulfillment_id=fulfillment_id, version=1, key="sec1-reverse"))
    _assert_unit_order_projection(fresh_reverse["order"], version=2, fulfilled=0)

    replayed_reverse = _ok(_reverse(fulfillment_id=fulfillment_id, version=1, key="sec1-reverse"))
    assert replayed_reverse == fresh_reverse
    _assert_unit_order_projection(replayed_reverse["order"], version=2, fulfilled=0)

    # Private fields stay on the stored Order; only the projection omits them.
    stored = _stored_order(orders_table)
    assert stored["customerPhone"] == "555-0100"
    assert stored["customerAddress"] == "123 Private Way"
    assert stored["notes"] == "Leave at side door"


def _order_key() -> Dict[str, str]:
    return {"campaignId": str(ORDER["campaignId"]), "orderId": ORDER_ID}


def test_fulfilling_a_deleted_order_is_refused_and_writes_nothing(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    orders_table.delete_item(Key=_order_key())

    refused = assert_is_error(_fulfill(quantity=2), "NOT_FOUND")

    assert refused["errorCode"] == "NOT_FOUND"
    assert orders_table.get_item(Key=_order_key()).get("Item") is None
    assert _fulfillment_rows(order_fulfillments_table) == []
    assert [row for row in _movement_rows(inventory_table) if row.get("orderId") == ORDER_ID] == []


def test_the_fulfillment_condition_refuses_a_deleted_order_rather_than_recreating_it(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    read = orders_table.get_item(Key=_order_key()).get("Item")
    assert read is not None, "the fixture Order must exist before the race is staged"
    orders_table.delete_item(Key=_order_key())

    _, update_params = ful.order_fulfillment_update_action(
        order=read,
        line_items=list(read["lineItems"]),
        expected_version=0,
        occurred_at="2026-11-17T08:00:00+00:00",
    )

    with pytest.raises(ClientError) as caught:
        get_dynamodb_client().transact_write_items(TransactItems=[{"Update": update_params}])

    assert caught.value.response["Error"]["Code"] in ("TransactionCanceledException", "ConditionalCheckFailedException")
    assert orders_table.get_item(Key=_order_key()).get("Item") is None, (
        "a failed condition must not recreate the Order row"
    )
    assert _fulfillment_rows(order_fulfillments_table) == []
    balance = _balance_row(inventory_table)
    assert balance is not None and int(balance["kernelPhysicalQty"]) == 10, "the receipt stands; nothing else moved"


def test_reversing_a_deleted_order_is_refused_and_writes_nothing(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any
) -> None:
    _ok(_receipt(quantity=10))
    payload = _ok(_fulfill(quantity=2))
    fulfillment_id = payload["fulfillment"]["fulfillmentId"]
    before = len(_fulfillment_rows(order_fulfillments_table))

    orders_table.delete_item(Key=_order_key())
    refused = assert_is_error(_reverse(fulfillment_id=fulfillment_id), "NOT_FOUND")

    assert refused["errorCode"] == "NOT_FOUND"
    assert orders_table.get_item(Key=_order_key()).get("Item") is None
    assert len(_fulfillment_rows(order_fulfillments_table)) == before, "a reversal of a gone Order adds no row"


def test_replayed_fulfillment_execute_returns_committed_result(
    world: Dict[str, Any], inventory_table: Any, orders_table: Any, order_fulfillments_table: Any, monkeypatch: Any
) -> None:
    from src.utils.mutations import IdempotentMutationRunner, MutationOutcome

    _ok(_receipt(quantity=10))
    payload = _ok(_fulfill(quantity=2))
    fulfillment_id = payload["fulfillment"]["fulfillmentId"]
    sentinel = {"fulfillment": {"fulfillmentId": "FUL#committed"}}
    monkeypatch.setattr(
        IdempotentMutationRunner,
        "execute",
        lambda *args, **kwargs: MutationOutcome(replayed=True, result=sentinel),
    )
    assert _ok(_fulfill(quantity=1, version=1, key="ful-replay")) == sentinel
    assert _ok(_reverse(fulfillment_id=fulfillment_id, version=1, key="rev-replay")) == sentinel


def test_js_minted_long_ids_work_across_fulfill_reverse_and_campaign_handlers(
    world: Dict[str, Any],
    unit_campaigns_table: Any,
    inventory_table: Any,
    orders_table: Any,
    order_fulfillments_table: Any,
) -> None:
    from src.handlers import show_and_sell_finalization_reads, show_and_sell_slots, unit_common
    from src.utils import unit_campaign_models as ucm
    from src.utils.errors import AppError, ErrorCode

    profile_uuid = "u" * 36
    safe_key = "k" * 128
    bare = f"IDEM-{profile_uuid}-{safe_key}"
    long_campaign_id = f"CAMPAIGN#{bare}"  # 179 chars
    long_order_id = f"ORDER#{bare}#{profile_uuid}"  # 213 chars
    too_long_campaign_id = f"CAMPAIGN#{'c' * 172}"  # 181 chars
    too_long_other_id = "x" * 101

    long_order = dict(ORDER)
    long_order["orderId"] = long_order_id
    long_order["campaignId"] = long_campaign_id
    long_order["fulfillmentVersion"] = 0
    long_order["lineItems"] = [order_line_item(line_item_id=LINE, quantity=4, fulfilled_quantity=0)]
    orders_table.put_item(Item=long_order)

    # unitScoutCampaignOrders returns orders for a 179-char campaignId and rejects 181 chars.
    listed = _ok(_orders(campaign_id=long_campaign_id))
    assert [row["orderId"] for row in listed["items"]] == [long_order_id]
    assert_is_error(_orders(campaign_id=too_long_campaign_id), "INVALID_INPUT")

    # _order_line_filters accepts 179-char campaignId and keeps profileId/productId at 100.
    line_filters = inventory_operations._order_line_filters({"arguments": {"campaignId": long_campaign_id}})
    assert line_filters["campaignId"] == long_campaign_id
    for field, bad_value in (("campaignId", too_long_campaign_id), ("profileId", too_long_other_id)):
        with pytest.raises(AppError) as exc:
            inventory_operations._order_line_filters({"arguments": {field: bad_value}})
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    # _credit_allocation_filters accepts 179-char campaignId and keeps profileId/showAndSellId at 100.
    credit_filters = show_and_sell_finalization_reads._credit_allocation_filters(
        {"arguments": {"campaignId": long_campaign_id}}
    )
    assert credit_filters["campaignId"] == long_campaign_id
    for field, bad_value in (("campaignId", too_long_campaign_id), ("profileId", too_long_other_id)):
        with pytest.raises(AppError) as exc:
            show_and_sell_finalization_reads._credit_allocation_filters({"arguments": {field: bad_value}})
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    # scout_campaign_read_scope accepts 179-char campaignId and rejects 181 chars.
    scope_campaign_id, scope_uc_id, _ = unit_common.scout_campaign_read_scope(
        {"arguments": {"unitCampaignId": CAMPAIGN, "campaignId": long_campaign_id}},
        account_id("Avery"),
    )
    assert scope_campaign_id == long_campaign_id
    assert scope_uc_id == CAMPAIGN
    with pytest.raises(AppError) as exc:
        unit_common.scout_campaign_read_scope(
            {"arguments": {"unitCampaignId": CAMPAIGN, "campaignId": too_long_campaign_id}},
            account_id("Avery"),
        )
    assert exc.value.error_code == ErrorCode.INVALID_INPUT

    # Active membership lets issueStockToScout, returnStockFromScout, and _signup_scout_identity run.
    unit_campaigns_table.put_item(
        Item=ucm.build_membership_item(
            unit_campaign_id=CAMPAIGN,
            unit_id=PACK_3149,
            campaign_id=long_campaign_id,
            profile_id=DEVON_PROFILE,
            joined_by_account_id=account_id("Avery"),
            now_iso="2026-11-01T00:00:00+00:00",
        )
    )
    signup_member = show_and_sell_slots._signup_scout_identity(
        {"profileId": DEVON_PROFILE, "campaignId": long_campaign_id},
        {"unitCampaignId": CAMPAIGN, "unitId": PACK_3149},
        account_id("Avery"),
    )
    assert signup_member["campaignId"] == long_campaign_id
    with pytest.raises(AppError) as exc:
        show_and_sell_slots._signup_scout_identity(
            {"profileId": DEVON_PROFILE, "campaignId": too_long_campaign_id},
            {"unitCampaignId": CAMPAIGN, "unitId": PACK_3149},
            account_id("Avery"),
        )
    assert exc.value.error_code == ErrorCode.INVALID_INPUT

    # fulfillIndividualOrderLine (KERNEL_STOCK) exercises build_fulfillment_item and _movement_links.
    _ok(_receipt(quantity=10))
    fulfilled = _ok(_fulfill(order_id=long_order_id, quantity=2, version=0, key="long-fulfill-kernel"))
    kernel_ful_id = fulfilled["fulfillment"]["fulfillmentId"]
    kernel_movements = [row for row in _movement_rows(inventory_table) if row["movementType"] == "INDIVIDUAL_FULFILL"]
    assert len(kernel_movements) == 1
    assert kernel_movements[0]["orderId"] == long_order_id

    # reverseIndividualOrderFulfillment (KERNEL_STOCK) restores stock and writes REVERSAL movement.
    _ok(_reverse(order_id=long_order_id, fulfillment_id=kernel_ful_id, version=1, key="long-reverse-kernel"))
    assert _balance_row(inventory_table)["kernelPhysicalQty"] == 10
    reversal_movements = [
        row
        for row in _movement_rows(inventory_table)
        if row["movementType"] == "REVERSAL" and row["orderId"] == long_order_id
    ]
    assert len(reversal_movements) == 1

    # reverseIndividualOrderFulfillment (SCOUT_CUSTODY) with NO prior custody row exercises
    # build_scout_custody_balance_item with the 179-char campaignId.
    assert _custody_row(inventory_table) is None
    _plant_fulfillment(
        order_fulfillments_table,
        order=long_order,
        fulfillment_id="ful-long-custody",
        source="SCOUT_CUSTODY",
        quantity=2,
    )
    _sale_fulfilled_line(orders_table, long_order, quantity=2, version=2)
    _ok(_reverse(order_id=long_order_id, fulfillment_id="ful-long-custody", version=2, key="long-reverse-custody"))
    custody = _custody_row(inventory_table)
    assert custody is not None
    assert custody["campaignId"] == long_campaign_id
    assert custody["withScoutQty"] == 2

    # issueStockToScout and returnStockFromScout accept 179-char campaignId and reject 181 chars.
    _ok(
        _call(
            "issueStockToScout",
            "Avery",
            mutation={
                "unitCampaignId": CAMPAIGN,
                "campaignId": long_campaign_id,
                "profileId": DEVON_PROFILE,
                "productId": PRODUCT,
                "quantity": 1,
                **_idem("long-issue"),
            },
        )
    )
    assert _custody_row(inventory_table)["withScoutQty"] == 3
    _ok(
        _call(
            "returnStockFromScout",
            "Avery",
            mutation={
                "unitCampaignId": CAMPAIGN,
                "campaignId": long_campaign_id,
                "profileId": DEVON_PROFILE,
                "items": [{"productId": PRODUCT, "quantity": 1}],
                **_idem("long-return"),
            },
        )
    )
    assert _custody_row(inventory_table)["withScoutQty"] == 2
    assert_is_error(
        _call(
            "issueStockToScout",
            "Avery",
            mutation={
                "unitCampaignId": CAMPAIGN,
                "campaignId": too_long_campaign_id,
                "profileId": DEVON_PROFILE,
                "productId": PRODUCT,
                "quantity": 1,
                **_idem("too-long-issue"),
            },
        ),
        "INVALID_INPUT",
    )
    assert_is_error(
        _call(
            "returnStockFromScout",
            "Avery",
            mutation={
                "unitCampaignId": CAMPAIGN,
                "campaignId": too_long_campaign_id,
                "profileId": DEVON_PROFILE,
                "items": [{"productId": PRODUCT, "quantity": 1}],
                **_idem("too-long-return"),
            },
        ),
        "INVALID_INPUT",
    )


def test_unit_scout_campaign_orders_accepts_a_bare_campaign_id(world: Dict[str, Any], orders_table: Any) -> None:
    bare = DEVON_CAMPAIGN.removeprefix("CAMPAIGN#")
    assert [order["orderId"] for order in _ok(_orders(campaign_id=bare))["items"]] == [ORDER_ID]
