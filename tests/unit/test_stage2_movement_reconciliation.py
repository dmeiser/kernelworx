from __future__ import annotations

from typing import Any, Dict, List

import pytest

from src.utils import inventory_models as inv
from src.utils import order_fulfillment_models as ful
from tests.unit.show_sell_fixtures import seed_show_sell_fixtures
from tests.unit.show_sell_stock_fixtures import (
    ADMIN,
    DEFAULT_LANE,
    SmokeLane,
    council_on_order,
    fulfill_line,
    issue_to_scout,
    lane_inventory_rows,
    lane_orders,
    movement_history,
    movement_trail_violations,
    product_rows,
    record_receipt,
    return_from_scout,
    reverse_fulfillment,
    seed_smoke_lane,
    setup_ss_sm_03,
    setup_ss_sm_04,
    setup_ss_sm_10,
    stock_adjust,
)


def _lane_products(lane: SmokeLane) -> List[str]:
    return [lane.caramel, lane.butter, lane.chocolate]


@pytest.fixture
def run(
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
    seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    seed_smoke_lane(units_table, unit_campaigns_table, catalogs_table, lane=DEFAULT_LANE)
    stock_admin = setup_ss_sm_03(inventory_table, lane=DEFAULT_LANE)
    door_to_door = setup_ss_sm_04(inventory_table, orders_table, order_fulfillments_table, lane=DEFAULT_LANE)
    council = setup_ss_sm_10(inventory_table, orders_table, lane=DEFAULT_LANE)

    _ok(
        record_receipt(
            DEFAULT_LANE.four_box,
            DEFAULT_LANE.caramel,
            6,
            key=DEFAULT_LANE.key("multi-receipt-caramel"),
            occurred_at=DEFAULT_LANE.moment(30),
        )
    )
    _ok(
        record_receipt(
            DEFAULT_LANE.four_box,
            DEFAULT_LANE.chocolate,
            5,
            key=DEFAULT_LANE.key("multi-receipt-chocolate"),
            occurred_at=DEFAULT_LANE.moment(31),
        )
    )
    _ok(
        council_on_order(
            DEFAULT_LANE.four_box,
            DEFAULT_LANE.chocolate,
            2,
            "Council promised a case",
            key=DEFAULT_LANE.key("multi-council-chocolate"),
            occurred_at=DEFAULT_LANE.moment(32),
        )
    )
    _ok(
        stock_adjust(
            DEFAULT_LANE.four_box,
            DEFAULT_LANE.caramel,
            -1,
            "Recount at the scout shed",
            key=DEFAULT_LANE.key("multi-adjust-caramel"),
            occurred_at=DEFAULT_LANE.moment(33),
        )
    )
    _ok(
        issue_to_scout(
            DEFAULT_LANE.four_box,
            ADMIN,
            DEFAULT_LANE.caramel,
            2,
            key=DEFAULT_LANE.key("multi-issue-caramel"),
            occurred_at=DEFAULT_LANE.moment(34),
        )
    )
    _ok(
        return_from_scout(
            DEFAULT_LANE.four_box,
            ADMIN,
            [(DEFAULT_LANE.caramel, 1)],
            key=DEFAULT_LANE.key("multi-return-caramel"),
            occurred_at=DEFAULT_LANE.moment(35),
        )
    )

    return {
        "lane": DEFAULT_LANE,
        "inventory": inventory_table,
        "orders": orders_table,
        "fulfillments": order_fulfillments_table,
        "stock_admin": stock_admin,
        "door_to_door": door_to_door,
        "council": council,
    }


def _ok(payload: Any) -> Any:
    assert not (isinstance(payload, dict) and payload.get("__isError")), f"expected success, got {payload!r}"
    return payload


def _partitions(lane: SmokeLane) -> List[Dict[str, str]]:
    return [
        {"unitCampaignId": campaign_id, "productId": product_id}
        for campaign_id in lane.stock_campaign_ids
        for product_id in _lane_products(lane)
    ]


def _movements(inventory_table: Any, campaign_id: str, product_id: str) -> List[Dict[str, Any]]:
    rows = product_rows(inventory_table, campaign_id, product_id)
    return [row for row in rows if row.get(inv.ENTITY_TYPE_ATTRIBUTE) == inv.MOVEMENT_ENTITY_TYPE]


def _balance(inventory_table: Any, campaign_id: str, product_id: str) -> Dict[str, Any]:
    rows = [
        row
        for row in product_rows(inventory_table, campaign_id, product_id)
        if row.get(inv.ENTITY_TYPE_ATTRIBUTE) == inv.BALANCE_ENTITY_TYPE
    ]
    assert len(rows) <= 1, f"one product has at most one balance row, got {rows!r}"
    return rows[0] if rows else {}


def _moves_balance(movement: Dict[str, Any]) -> bool:
    return any(
        int(movement.get(name, 0) or 0)
        for name in (inv.KERNEL_PHYSICAL_DELTA, inv.SOLD_POSSESSION_DELTA, inv.COUNCIL_ON_ORDER_DELTA)
    )


def test_every_partition_of_a_live_lane_reconciles_its_trail_to_its_balances(run: Dict[str, Any]) -> None:
    lane: SmokeLane = run["lane"]
    inventory_table = run["inventory"]

    checked = 0
    for partition in _partitions(lane):
        violations = movement_trail_violations(inventory_table, partition["unitCampaignId"], partition["productId"])
        assert violations == [], f"{partition}: {violations}"
        if _movements(inventory_table, partition["unitCampaignId"], partition["productId"]):
            checked += 1
    assert checked >= 5, f"the lane wrote movements in only {checked} partitions; the sweep is vacuous"


def test_the_resolver_s_history_and_the_stored_trail_hold_the_same_rows(run: Dict[str, Any]) -> None:
    lane: SmokeLane = run["lane"]
    inventory_table = run["inventory"]
    campaign = lane.door_to_door

    page = movement_history(campaign, page={"limit": 100})
    stored = _movements(inventory_table, campaign, lane.butter)
    assert len(page["items"]) == len(stored), (page["items"], stored)
    assert sorted(item["movementId"] for item in page["items"]) == sorted(
        row[inv.MOVEMENT_ID_ATTRIBUTE] for row in stored
    )


def test_each_movement_records_the_balance_version_it_produced(run: Dict[str, Any]) -> None:
    lane: SmokeLane = run["lane"]
    inventory_table = run["inventory"]
    chained = 0
    for partition in _partitions(lane):
        campaign_id, product_id = partition["unitCampaignId"], partition["productId"]
        balance = _balance(inventory_table, campaign_id, product_id)
        if not balance:
            continue
        chain = sorted(
            int(row[inv.INVENTORY_VERSION_ATTRIBUTE])
            for row in _movements(inventory_table, campaign_id, product_id)
            if _moves_balance(row)
        )
        assert chain == list(range(1, int(balance[inv.VERSION_ATTRIBUTE]) + 1)), (
            f"{partition}: movements recorded versions {chain}, the balance is at version {balance[inv.VERSION_ATTRIBUTE]}"
        )
        chained += 1
    assert chained >= 5, f"only {chained} partitions carry a balance; the sweep is vacuous"


def _lane_fulfillments(run: Dict[str, Any]) -> List[Dict[str, Any]]:
    lane: SmokeLane = run["lane"]
    rows: List[Dict[str, Any]] = []
    for order in lane_orders(run["orders"], lane.stock_campaign_ids):
        rows.extend(ful.fulfillment_rows(str(order["orderId"])))
    return rows


def test_every_fulfillment_names_a_movement_that_exists(run: Dict[str, Any]) -> None:
    lane: SmokeLane = run["lane"]
    inventory_table = run["inventory"]
    all_movements = {
        str(row[inv.MOVEMENT_ID_ATTRIBUTE])
        for campaign_id in lane.stock_campaign_ids
        for product_id in _lane_products(lane)
        for row in lane_inventory_rows(inventory_table, campaign_id)
        if row.get(inv.ENTITY_TYPE_ATTRIBUTE) == inv.MOVEMENT_ENTITY_TYPE
    }

    fulfillments = _lane_fulfillments(run)
    assert fulfillments, "the lane wrote no fulfillment history, so this sweep proves nothing"
    linked = 0
    for row in fulfillments:
        movement_id = row.get(ful.INVENTORY_MOVEMENT_ID_ATTRIBUTE)
        if not movement_id:
            assert row[ful.SOURCE_ATTRIBUTE] == ful.SOURCE_EXTERNAL_COUNCIL, (
                f"{row[ful.FULFILLMENT_ID_ATTRIBUTE]}: only an outside fulfillment may name no movement"
            )
            continue
        assert str(movement_id) in all_movements, f"fulfillment {row[ful.FULFILLMENT_ID_ATTRIBUTE]} names {movement_id}"
        linked += 1
    assert linked >= 2, f"only {linked} fulfillment rows carried a movement link"


def test_a_kernel_fulfillment_and_its_reversal_move_stock_once_each(run: Dict[str, Any]) -> None:
    lane: SmokeLane = run["lane"]
    inventory_table = run["inventory"]
    council = run["council"]

    before = _balance(inventory_table, lane.council_planning, lane.butter)
    physical_before = int(before[inv.KERNEL_PHYSICAL_QTY])
    version_before = int(before[inv.VERSION_ATTRIBUTE])

    fulfilled = fulfill_line(
        council["orderId"], council["lineItemId"], 2, "KERNEL_STOCK", version=0, key=lane.key("budget-free-fulfill")
    )
    assert not fulfilled.get("__isError"), fulfilled
    after_fulfill = _balance(inventory_table, lane.council_planning, lane.butter)
    assert int(after_fulfill[inv.KERNEL_PHYSICAL_QTY]) == physical_before - 2

    rows = ful.fulfillment_rows(str(council["orderId"]))
    source_row = next(row for row in rows if row[ful.RECORD_TYPE_ATTRIBUTE] == ful.RECORD_TYPE_FULFILL)
    reversed_row = reverse_fulfillment(
        council["orderId"],
        str(source_row[ful.FULFILLMENT_ID_ATTRIBUTE]),
        version=1,
        key=lane.key("budget-free-reverse"),
    )
    assert not reversed_row.get("__isError"), reversed_row

    after_reverse = _balance(inventory_table, lane.council_planning, lane.butter)
    assert int(after_reverse[inv.KERNEL_PHYSICAL_QTY]) == physical_before
    assert int(after_reverse[inv.VERSION_ATTRIBUTE]) == version_before + 2

    kinds = {
        str(row[inv.MOVEMENT_TYPE_ATTRIBUTE]): int(row.get(inv.KERNEL_PHYSICAL_DELTA, 0) or 0)
        for row in _movements(inventory_table, lane.council_planning, lane.butter)
        if row[inv.MOVEMENT_TYPE_ATTRIBUTE] in (inv.INDIVIDUAL_FULFILL, inv.REVERSAL)
    }
    assert kinds == {inv.INDIVIDUAL_FULFILL: -2, inv.REVERSAL: 2}, kinds
    assert movement_trail_violations(inventory_table, lane.council_planning, lane.butter) == []
