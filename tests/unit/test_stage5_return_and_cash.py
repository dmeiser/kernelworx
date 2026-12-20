from __future__ import annotations

from typing import Any, Dict, List

import pytest

from src.utils import inventory_models as inv
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from tests.unit.show_sell_fixtures import seed_show_sell_fixtures
from tests.unit.show_sell_stage5_fixtures import (
    SCOUT_A,
    SCOUT_B,
    FinalizationLane,
    adjustments,
    allocation_of,
    approve,
    approve_attempt,
    arrange_confirmed_work,
    assign,
    balance_row,
    campaign_balances,
    clean_finalization_lane,
    create_past_event,
    event_version,
    expected_cash,
    ledger,
    morning_afternoon_reductions,
    product_suffix,
    receive_stock,
    reconcile_ledger,
    return_line_numbers,
    return_variance,
    seed_finalization_lane,
    sell,
)

CASH_RULE_REFUSALS = (
    (
        {"actual_cash_cents": 5000, "manual_adjustment": (-300, None)},
        "a nonzero expected-cash adjustment must carry its reason",
    ),
    (
        {"actual_cash_cents": 5000, "manual_adjustment": (0, "a reason with nothing to explain it")},
        "an expected-cash reason requires a nonzero adjustment",
    ),
    (
        {"actual_cash_cents": 4700},
        "a nonzero cash discrepancy must carry an explanation before approval (CASH-04)",
    ),
    (
        {"actual_cash_cents": 5000, "discrepancy_explanation": "nothing actually moved"},
        "a cash explanation requires a nonzero discrepancy",
    ),
    (
        {"actual_cash_cents": 5000, "manual_adjustment": (-6000, "more than the pool was")},
        "the expected-cash adjustment cannot take adjusted expected cash below zero",
    ),
)


@pytest.fixture
def cash_world(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    inventory_table: Any,
    show_and_sells_table: Any,
) -> Dict[str, Any]:
    seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    return {
        "units": units_table,
        "unit_campaigns": unit_campaigns_table,
        "catalogs": catalogs_table,
        "inventory": inventory_table,
        "show_and_sells": show_and_sells_table,
    }


def _lane(cash_world: Dict[str, Any], label: str) -> FinalizationLane:
    lane = FinalizationLane.new(label)
    seed_finalization_lane(cash_world["units"], cash_world["unit_campaigns"], cash_world["catalogs"], lane=lane)
    return lane


def _movement_versions(cash_world: Dict[str, Any], lane: FinalizationLane) -> List[Any]:
    rows = sorted(inv.list_inventory_movements(lane.lane_campaign, consistent=True), key=lambda row: str(row["sk"]))
    return [row.get(inv.INVENTORY_VERSION_ATTRIBUTE) for row in rows]


def _event_state(cash_world: Dict[str, Any], event_id: str) -> Dict[str, Any]:
    row = cash_world["show_and_sells"].get_item(Key=ssm.event_metadata_key(event_id)).get("Item", {})
    return {
        "status": str(row.get(ssm.STATUS_ATTRIBUTE)),
        "version": int(row[ssm.VERSION_ATTRIBUTE]),
        "approvedFinalizationId": str(row.get(ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE) or ""),
        "latestFinalizationId": str(row.get(ssm.LATEST_FINALIZATION_ID_ATTRIBUTE) or ""),
    }


def _sold_event(cash_world: Dict[str, Any], lane: FinalizationLane, label: str, *, boxes: int = 2) -> str:
    event_id = create_past_event(lane, label=label)
    arrange_confirmed_work(event_id, {SCOUT_A: 60, SCOUT_B: 60}, lane=lane, label=label)
    receive_stock(lane, product_a=4)
    assign(event_id, {lane.product_a: 4}, lane=lane, label=f"{label}-assign")
    sell(event_id, [(lane.product_a, boxes, 0)], lane=lane, label=f"{label}-sale")
    return event_id


def test_the_return_line_states_the_count_the_shelf_and_the_movement_that_explains_both(
    cash_world: Dict[str, Any],
) -> None:
    lane = _lane(cash_world, "cash-return-variance")
    event_id = _sold_event(cash_world, lane, "variance", boxes=1)
    approved = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id),
        return_reasons={lane.product_a: "one box was crushed at the table and pulled from stock"},
        label="variance-approve",
    )

    assert return_line_numbers(event_id, approved["finalization"]) == {"popcorn-a": (4, 3, 2, -1, -2)}
    assert ledger(cash_world["inventory"], lane.lane_campaign) == [
        ("RECEIPT", "popcorn-a", 4, 0, 0),
        ("EVENT_ASSIGN", "popcorn-a", 0, 4, 0),
        ("EVENT_IMMEDIATE_SALE", "popcorn-a", -1, -1, 0),
        ("EVENT_RETURN_RECONCILE", "popcorn-a", -1, -3, 0),
    ], ledger(cash_world["inventory"], lane.lane_campaign)

    rows = fm.finalization_return_line_rows(event_id, str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE]))
    assert len(rows) == 1
    line = rows[0]
    assert line[fm.REASON_ATTRIBUTE] == "one box was crushed at the table and pulled from stock"
    reconcile_id = str(line[fm.RECONCILIATION_MOVEMENT_ID_ATTRIBUTE])
    assert reconcile_id in {
        str(row[inv.MOVEMENT_ID_ATTRIBUTE])
        for row in inv.list_inventory_movements(lane.lane_campaign)
        if row[inv.MOVEMENT_TYPE_ATTRIBUTE] == inv.EVENT_RETURN_RECONCILE
    }, "the line must name the row that moved the shelf, not a row of its own"

    balance = balance_row(cash_world["inventory"], lane.lane_campaign, lane.product_a)
    assert balance == {"physical": 2, "possession": 0, "council": 0, "version": 4}, balance
    assert _movement_versions(cash_world, lane) == [1, 2, 3, 4], "one balance write per movement"
    assert allocation_of(event_id, lane.product_a) == {"allocatedQty": 4, "soldQty": 1, "releasedQty": 3}
    reconcile_ledger(cash_world["inventory"], lane.lane_campaign)


def test_the_return_variance_scenario_holds_its_reason_its_cash_short_and_its_balance(
    cash_world: Dict[str, Any],
) -> None:
    lane = _lane(cash_world, "cash-scenario-variance")
    scenario = return_variance(lane)
    event_id = str(scenario["event"])

    assert return_line_numbers(event_id, scenario["finalization"]) == {"popcorn-a": (4, 3, 2, -1, -2)}
    assert scenario["returnReasons"] == {lane.product_a: "one box was crushed and pulled from stock at the table"}
    rows = fm.finalization_return_line_rows(event_id, str(scenario["finalization"][fm.FINALIZATION_ID_ATTRIBUTE]))
    assert rows[0][fm.REASON_ATTRIBUTE] == "one box was crushed and pulled from stock at the table"
    assert str(rows[0][fm.RECONCILIATION_MOVEMENT_ID_ATTRIBUTE] or "") != ""

    cash = dict(scenario["finalization"][fm.CASH_ATTRIBUTE])
    assert cash == {
        fm.CALCULATED_EXPECTED_CENTS_ATTRIBUTE: 2500,
        fm.MANUAL_ADJUSTMENT_CENTS_ATTRIBUTE: 0,
        fm.MANUAL_ADJUSTMENT_REASON_ATTRIBUTE: None,
        fm.ADJUSTED_EXPECTED_CENTS_ATTRIBUTE: 2500,
        fm.ACTUAL_CASH_CENTS_ATTRIBUTE: 2000,
        fm.DISCREPANCY_CENTS_ATTRIBUTE: -500,
        fm.DISCREPANCY_EXPLANATION_ATTRIBUTE: "the buyer paid one five-dollar bill short and promised the rest at church",
    }, cash
    assert fm.validate_cash_reconciliation(cash) == cash

    assert scenario["balances"] == campaign_balances(lane.lane_campaign)
    assert balance_row(cash_world["inventory"], lane.lane_campaign, lane.product_a)["physical"] == 2
    assert adjustments(cash_world["inventory"], lane.lane_campaign) == []
    reconcile_ledger(cash_world["inventory"], lane.lane_campaign)


def test_a_manual_cash_adjustment_is_stored_with_the_arithmetic_it_claims(
    cash_world: Dict[str, Any],
) -> None:
    lane = _lane(cash_world, "cash-adjustment")
    event_id = _sold_event(cash_world, lane, "adjust", boxes=2)
    before = ledger(cash_world["inventory"], lane.lane_campaign)

    approved = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=4700,
        manual_adjustment=(-300, "one five-dollar bill was short and the buyer promised the rest"),
        label="adjust-approve",
    )

    cash = dict(approved["finalization"][fm.CASH_ATTRIBUTE])
    assert set(cash) == set(fm.CASH_MAP_KEYS), cash
    assert cash == {
        fm.CALCULATED_EXPECTED_CENTS_ATTRIBUTE: 5000,
        fm.MANUAL_ADJUSTMENT_CENTS_ATTRIBUTE: -300,
        fm.MANUAL_ADJUSTMENT_REASON_ATTRIBUTE: "one five-dollar bill was short and the buyer promised the rest",
        fm.ADJUSTED_EXPECTED_CENTS_ATTRIBUTE: 4700,
        fm.ACTUAL_CASH_CENTS_ATTRIBUTE: 4700,
        fm.DISCREPANCY_CENTS_ATTRIBUTE: 0,
        fm.DISCREPANCY_EXPLANATION_ATTRIBUTE: None,
    }, cash
    assert fm.validate_cash_reconciliation(cash) == cash

    finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    pool = int(approved["finalization"][fm.WHOLE_POOL_CENTS_ATTRIBUTE])
    assert pool == 5000, pool
    credits = fm.finalization_credit_rows(event_id, finalization_id)
    assert sum(int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in credits) == pool

    after = ledger(cash_world["inventory"], lane.lane_campaign)
    assert [entry for entry in after if entry not in before] == [("EVENT_RELEASE", "popcorn-a", 0, -2, 0)], after
    assert return_line_numbers(event_id, approved["finalization"]) == {"popcorn-a": (4, 2, 2, 0, -2)}
    reconcile_ledger(cash_world["inventory"], lane.lane_campaign)


def test_every_cash_rule_refuses_before_a_single_row_is_written(cash_world: Dict[str, Any]) -> None:
    lane = _lane(cash_world, "cash-refusals")
    event_id = _sold_event(cash_world, lane, "refuse", boxes=2)

    ledger_before = ledger(cash_world["inventory"], lane.lane_campaign)
    balance_before = balance_row(cash_world["inventory"], lane.lane_campaign, lane.product_a)
    state_before = _event_state(cash_world, event_id)

    for index, (typed, message) in enumerate(CASH_RULE_REFUSALS):
        answer = approve_attempt(
            event_id,
            lane=lane,
            returns=[(lane.product_a, 2)],
            label=f"refuse-{index}",
            **typed,
        )
        assert isinstance(answer, dict) and answer.get("__isError"), (index, answer)
        assert answer["errorCode"] == "CONFLICT", (index, answer)
        assert message in answer["message"], (index, answer)
        assert fm.finalization_rows(event_id) == [], f"attempt {index} wrote a finalization row"
        assert ledger(cash_world["inventory"], lane.lane_campaign) == ledger_before, index
        assert balance_row(cash_world["inventory"], lane.lane_campaign, lane.product_a) == balance_before, index
        assert _event_state(cash_world, event_id) == state_before, index

    accepted = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=4700,
        discrepancy_explanation="the buyer handed over three dollars short and said the rest was at home",
        label="refuse-accepted",
    )
    cash = dict(accepted["finalization"][fm.CASH_ATTRIBUTE])
    assert cash[fm.DISCREPANCY_CENTS_ATTRIBUTE] == -300, cash
    assert cash[fm.DISCREPANCY_EXPLANATION_ATTRIBUTE] == (
        "the buyer handed over three dollars short and said the rest was at home"
    )
    assert fm.validate_cash_reconciliation(cash) == cash
    assert _event_state(cash_world, event_id)["status"] == ssm.STATUS_FINALIZED
    assert ledger(cash_world["inventory"], lane.lane_campaign) == ledger_before + [
        ("EVENT_RELEASE", "popcorn-a", 0, -2, 0)
    ]
    reconcile_ledger(cash_world["inventory"], lane.lane_campaign)


def test_finalizing_morning_reduces_afternoon_by_one_box_in_one_balance_write(
    cash_world: Dict[str, Any],
) -> None:
    lane = _lane(cash_world, "cash-morning")
    morning = create_past_event(lane, label="morning", start_step=-300, end_step=-240)
    afternoon = create_past_event(lane, label="afternoon", start_step=-120, end_step=-60)
    receive_stock(lane, product_a=4)
    assign(morning, {lane.product_a: 3}, lane=lane, label="morning-assign")
    assign(afternoon, {lane.product_a: 3}, lane=lane, label="afternoon-assign")
    arrange_confirmed_work(
        morning, {SCOUT_A: 60, SCOUT_B: 30}, lane=lane, label="morning", start_step=-300, end_step=-240
    )
    sell(morning, [(lane.product_a, 2, 0)], lane=lane, label="morning-sale", sale_at_step=-250)

    ledger_before = ledger(cash_world["inventory"], lane.lane_campaign)
    balance_before = balance_row(cash_world["inventory"], lane.lane_campaign, lane.product_a)
    afternoon_version_before = event_version(afternoon)
    assert balance_before == {"physical": 2, "possession": 0, "council": 0, "version": 4}, balance_before
    assert allocation_of(morning, lane.product_a) == {"allocatedQty": 3, "soldQty": 2, "releasedQty": 0}
    assert allocation_of(afternoon, lane.product_a) == {"allocatedQty": 3, "soldQty": 0, "releasedQty": 0}

    approved = approve(
        morning,
        lane=lane,
        returns=[(lane.product_a, 1)],
        actual_cash_cents=expected_cash(morning),
        label="morning-approve",
    )

    added = [entry for entry in ledger(cash_world["inventory"], lane.lane_campaign) if entry not in ledger_before]
    assert sorted(added) == sorted(
        [("EVENT_RELEASE", "popcorn-a", 0, -1, 0), ("EVENT_AUTO_REDUCE", "popcorn-a", 0, -1, 0)]
    ), added
    finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    reduce_rows = [
        row
        for row in inv.list_inventory_movements(lane.lane_campaign)
        if row[inv.MOVEMENT_TYPE_ATTRIBUTE] == inv.EVENT_AUTO_REDUCE
    ]
    assert len(reduce_rows) == 1
    assert str(reduce_rows[0][ssm.SHOW_AND_SELL_ID_ATTRIBUTE]) == afternoon
    assert str(reduce_rows[0][fm.FINALIZATION_ID_ATTRIBUTE]) == finalization_id

    versions = {
        str(row[inv.MOVEMENT_ID_ATTRIBUTE]): row.get(inv.INVENTORY_VERSION_ATTRIBUTE)
        for row in inv.list_inventory_movements(lane.lane_campaign)
    }
    released_ids = [
        str(row[inv.MOVEMENT_ID_ATTRIBUTE])
        for row in inv.list_inventory_movements(lane.lane_campaign)
        if row[inv.MOVEMENT_TYPE_ATTRIBUTE] in (inv.EVENT_AUTO_REDUCE, inv.EVENT_RELEASE)
    ]
    assert {versions[movement_id] for movement_id in released_ids} == {5}, (
        "the release and the reduction are one balance write, not two"
    )

    balance_after = balance_row(cash_world["inventory"], lane.lane_campaign, lane.product_a)
    assert balance_after == {"physical": 2, "possession": 0, "council": 0, "version": 5}, balance_after
    assert allocation_of(morning, lane.product_a) == {"allocatedQty": 3, "soldQty": 2, "releasedQty": 1}
    assert allocation_of(afternoon, lane.product_a) == {"allocatedQty": 2, "soldQty": 0, "releasedQty": 0}
    assert event_version(afternoon) == afternoon_version_before + 1, "the reduction touched the later event's row"
    assert _event_state(cash_world, afternoon)["status"] != ssm.STATUS_FINALIZED, "the later event was not finalized"

    assert [warning["code"] for warning in approved["warnings"]] == ["AUTOMATIC_ALLOCATION_REDUCTION"], approved[
        "warnings"
    ]
    warning = approved["warnings"][0]
    assert warning["productId"] == lane.product_a
    assert (warning["currentStockQty"], warning["assignedQty"], warning["overageQty"]) == (2, 2, 1), warning

    position = approved["inventoryPositions"][0]
    assert (
        position["sellableKernelQty"],
        position["assignedOpenQty"],
        position["unassignedKernelQty"],
        position["assignmentOverageQty"],
        position["withScoutQty"],
    ) == (2, 2, 0, 0, 0), position

    assert return_line_numbers(morning, approved["finalization"]) == {"popcorn-a": (3, 1, 1, 0, -2)}
    assert adjustments(cash_world["inventory"], lane.lane_campaign) == [], (
        "a first approval never writes a re-finalization adjustment"
    )
    reconcile_ledger(cash_world["inventory"], lane.lane_campaign)


def test_the_morning_afternoon_scenario_cleans_up_its_reduction_and_leaves_the_canary(
    cash_world: Dict[str, Any],
) -> None:
    lane = _lane(cash_world, "cash-scenario-morning")
    neighbour = _lane(cash_world, "cash-scenario-neighbour")
    scenario = morning_afternoon_reductions(lane)
    neighbour_scenario = morning_afternoon_reductions(neighbour)

    assert scenario["afternoonAllocation"] == {"allocatedQty": 2, "soldQty": 0, "releasedQty": 0}
    assert [
        entry for entry in ledger(cash_world["inventory"], lane.lane_campaign) if entry[0] == inv.EVENT_AUTO_REDUCE
    ] == [("EVENT_AUTO_REDUCE", "popcorn-a", 0, -1, 0)]
    reconcile_ledger(cash_world["inventory"], lane.lane_campaign)
    neighbour_before = ledger(cash_world["inventory"], neighbour.lane_campaign)
    neighbour_balances = campaign_balances(neighbour.lane_campaign)

    removed = clean_finalization_lane(
        cash_world["units"],
        cash_world["unit_campaigns"],
        cash_world["catalogs"],
        cash_world["show_and_sells"],
        cash_world["inventory"],
        lane=lane,
    )
    assert removed["inventory"] > 0, removed
    assert ledger(cash_world["inventory"], lane.lane_campaign) == []
    assert campaign_balances(lane.lane_campaign) == {}
    assert ledger(cash_world["inventory"], neighbour.lane_campaign) == neighbour_before, "a neighbour's reduction moved"
    assert campaign_balances(neighbour.lane_campaign) == neighbour_balances
    assert scenario["afternoon"] != neighbour_scenario["afternoon"]
    assert product_suffix(lane.product_a) == product_suffix(neighbour.product_a)
