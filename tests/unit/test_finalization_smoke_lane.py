from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from typing import Any, Dict, List, Tuple

import pytest

from src.utils import inventory_models as inv
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from tests.unit.show_sell_finalization_fixtures import (
    ADMIN,
    PROFILES,
    SCOUT_A,
    SCOUT_B,
    SCOUT_C,
    FinalizationLane,
    allocation_of,
    approve,
    arrange_confirmed_work,
    assign,
    campaign_balances,
    campaign_total,
    clean_finalization_lane,
    create_past_event,
    credit_states,
    event_version,
    expected_cash,
    ledger,
    obligation_rows,
    previous_id_chain,
    receive_stock,
    reconcile_ledger,
    reopen,
    seed_finalization_lane,
    sell,
    version_snapshot,
)
from tests.unit.show_sell_fixtures import (
    dispatch_unit_event,
    seed_show_sell_fixtures,
    unit_campaign_membership_item,
    unit_operation_event,
)

SCOUT_D = "Taylor"
FOUR = (SCOUT_A, SCOUT_B, SCOUT_C, SCOUT_D)
TRIO = (SCOUT_A, SCOUT_B, SCOUT_C)

TABLE_NAMES = ("units", "unit_campaigns", "catalogs", "show_and_sells", "inventory")


@pytest.fixture
def smoke_world(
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


def _lane(world: Dict[str, Any], scenario: str, *, prices: Tuple[str, str]) -> FinalizationLane:
    lane = replace(FinalizationLane.new(scenario), prices=(Decimal(prices[0]), Decimal(prices[1])))
    seed_finalization_lane(world["units"], world["unit_campaigns"], world["catalogs"], lane=lane)
    return lane


def _join(world: Dict[str, Any], lane: FinalizationLane, scouts: Tuple[str, ...]) -> None:
    for scout in scouts:
        world["unit_campaigns"].put_item(
            Item=unit_campaign_membership_item(
                lane.lane_campaign,
                lane.pack,
                str(_profile(scout)["campaignId"]),
                str(_profile(scout)["profileId"]),
                joined_by=scout,
            )
        )


def _profile(scout: str) -> Dict[str, Any]:
    return PROFILES[scout]


def _turn(field: str, mutation: Dict[str, Any], caller: str = ADMIN) -> Any:
    return dispatch_unit_event(unit_operation_event(field, caller, input=mutation), None)


def _preview(event_id: str, caller: str = ADMIN) -> Dict[str, Any]:
    answer = _query("showAndSellFinalizationPreview", {"showAndSellId": event_id}, caller=caller)
    assert not (isinstance(answer, dict) and answer.get("__isError")), answer
    return answer


def _query(field: str, arguments: Dict[str, Any], caller: str = ADMIN) -> Any:
    return dispatch_unit_event(unit_operation_event(field, caller, arguments=arguments), None)


def _ok(answer: Any) -> Dict[str, Any]:
    assert not (isinstance(answer, dict) and answer.get("__isError")), answer
    return answer


def _refused(answer: Any, code: str = "CONFLICT") -> Dict[str, Any]:
    assert isinstance(answer, dict) and answer.get("__isError"), answer
    assert answer["errorCode"] == code, answer
    return answer


def _scout_total(lane: FinalizationLane, scout: str) -> int:
    row = campaign_total(lane.lane_campaign, str(_profile(scout)["campaignId"]))
    return 0 if row is None else int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE])


def _scan_all(table: Any) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    exclusive: Dict[str, Any] = {}
    while True:
        page = table.scan(**({"ExclusiveStartKey": exclusive} if exclusive else {}))
        items.extend(page["Items"])
        exclusive = page.get("LastEvaluatedKey") or {}
        if not exclusive:
            return items


def _lane_census(world: Dict[str, Any], lane: FinalizationLane) -> Dict[str, Dict[str, str]]:
    census: Dict[str, Dict[str, str]] = {}
    for name in TABLE_NAMES:
        rows = {}
        for row in _scan_all(world[name]):
            if lane.data_id in json.dumps(row, sort_keys=True, default=str):
                key = f"{row.get('pk') or row.get('catalogId')}|{row.get('sk', '')}"
                rows[key] = json.dumps(row, sort_keys=True, default=str)
        census[name] = rows
    return census


def _residue(census: Dict[str, Dict[str, str]]) -> List[Tuple[str, str]]:
    return sorted((table, key) for table, rows in census.items() for key in rows)


def _assert_lane_swept(world: Dict[str, Any], lane: FinalizationLane, canary: FinalizationLane) -> None:
    before = _lane_census(world, canary)
    removed = clean_finalization_lane(
        world["units"],
        world["unit_campaigns"],
        world["catalogs"],
        world["show_and_sells"],
        world["inventory"],
        lane=lane,
    )
    assert all(count > 0 for count in removed.values()), removed
    assert not _residue(_lane_census(world, lane)), "the lane left rows behind: %s" % _residue(
        _lane_census(world, lane)
    )
    assert _lane_census(world, canary) == before, "cleanup reached a lane it was never given"


def test_ss_sm_05_runs_the_four_box_workflow_from_warning_to_afternoon_reduction(smoke_world: Dict[str, Any]) -> None:
    lane = _lane(smoke_world, "sm05", prices=("30.00", "30.00"))
    _join(smoke_world, lane, FOUR)
    canary = replace(FinalizationLane.new("sm05-canary"), prices=lane.prices)
    seed_finalization_lane(smoke_world["units"], smoke_world["unit_campaigns"], smoke_world["catalogs"], lane=canary)

    morning = create_past_event(
        lane, label="kroger-morning", split=ssm.SPLIT_METHOD_TIME_WORKED, start_step=-900, end_step=-720
    )
    afternoon = create_past_event(
        lane, label="kroger-afternoon", split=ssm.SPLIT_METHOD_TIME_WORKED, start_step=-660, end_step=-480
    )
    receive_stock(lane, product_a=4)

    first = assign(morning, {lane.product_a: 3}, lane=lane, label="morning-assign")
    assert first["warnings"] == [], first
    assert allocation_of(morning, lane.product_a) == {"allocatedQty": 3, "soldQty": 0, "releasedQty": 0}
    assert campaign_balances(lane.lane_campaign)[lane.product_a]["kernelPhysicalQty"] == 4

    second = assign(afternoon, {lane.product_a: 3}, lane=lane, label="afternoon-assign")
    assert len(second["warnings"]) == 1, second
    warning = second["warnings"][0]
    assert warning["productId"] == lane.product_a, warning
    assert warning["code"] == "SEQUENTIAL_OVER_ASSIGNMENT", warning
    assert (warning["currentStockQty"], warning["assignedQty"], warning["overageQty"]) == (4, 6, 2), warning

    overlap = create_past_event(
        lane, label="kroger-overlap", split=ssm.SPLIT_METHOD_TIME_WORKED, start_step=-840, end_step=-780
    )
    refused = _turn(
        "assignShowAndSellInventory",
        {
            "showAndSellId": overlap,
            "items": [{"productId": lane.product_a, "quantity": 3}],
            "version": {"expectedVersion": event_version(overlap)},
            "idempotency": {"idempotencyKey": lane.key("overlap-assign")},
        },
    )
    _refused(refused)
    assert "overlap" in refused["message"].lower() or "overage" in refused["message"].lower(), refused["message"]
    with pytest.raises(Exception):
        allocation_of(overlap, lane.product_a)

    _refused(
        _turn(
            "createShowAndSellSale",
            {
                "showAndSellId": morning,
                "saleAt": lane.moment(-750),
                "lineItems": [{"productId": lane.product_a, "immediateQty": 2, "weOweQty": 0}],
                "paymentMethodCode": "CASH",
                "buyerName": "Nora Cash",
                "version": {"expectedVersion": event_version(morning)},
                "idempotency": {"idempotencyKey": lane.key("scout-sale")},
            },
            caller=SCOUT_A,
        ),
        "NOT_FOUND",
    )
    sale = sell(
        morning, [(lane.product_a, 2, 0)], lane=lane, label="morning-sale", buyer="Nora Cash", sale_at_step=-750
    )
    assert int(sale["sale"]["totalCents"]) == 6000, sale
    assert allocation_of(morning, lane.product_a) == {"allocatedQty": 3, "soldQty": 2, "releasedQty": 0}
    assert allocation_of(afternoon, lane.product_a) == {"allocatedQty": 3, "soldQty": 0, "releasedQty": 0}
    assert campaign_balances(lane.lane_campaign)[lane.product_a]["kernelPhysicalQty"] == 2

    assert fm.finalization_rows(morning) == []
    assert [(_scout_total(lane, scout), scout) for scout in FOUR] == [(0, scout) for scout in FOUR]

    arrange_confirmed_work(
        morning,
        {SCOUT_A: 180, SCOUT_B: 60, SCOUT_C: 60, SCOUT_D: 60},
        lane=lane,
        label="morning",
        start_step=-900,
        end_step=-720,
    )

    preview = _preview(morning)
    assert int(preview["wholePoolCents"]) == 6000, preview
    shares = {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in preview["baseAllocations"]
    }
    assert shares == {
        str(_profile(scout)["profileId"]): cents
        for scout, cents in ((SCOUT_A, 3000), (SCOUT_B, 1000), (SCOUT_C, 1000), (SCOUT_D, 1000))
    }, shares
    assert sum(shares.values()) == 6000
    assert int(preview["unassignedCents"]) == 0, preview
    assert int(preview["cashPreview"]["calculatedExpectedCents"]) == 6000, preview["cashPreview"]

    approved = approve(
        morning,
        lane=lane,
        returns=[(lane.product_a, 1)],
        actual_cash_cents=expected_cash(morning),
        label="morning-approve",
    )
    finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    assert approved["finalization"][fm.STATUS_ATTRIBUTE] == fm.FINALIZATION_STATUS_APPROVED
    version_row = next(
        row for row in fm.finalization_rows(morning) if str(row[fm.FINALIZATION_ID_ATTRIBUTE]) == finalization_id
    )
    assert int(version_row[fm.CASH_ATTRIBUTE][fm.DISCREPANCY_CENTS_ATTRIBUTE]) == 0, version_row[fm.CASH_ATTRIBUTE]
    assert {scout: state for scout, state in credit_states(morning).items()} and all(
        state == fm.ALLOCATION_STATUS_APPROVED for state in credit_states(morning).values()
    ), credit_states(morning)

    assert allocation_of(afternoon, lane.product_a) == {"allocatedQty": 2, "soldQty": 0, "releasedQty": 0}
    reductions = [
        entry for entry in ledger(smoke_world["inventory"], lane.lane_campaign) if entry[0] == inv.EVENT_AUTO_REDUCE
    ]
    assert reductions == [(inv.EVENT_AUTO_REDUCE, "popcorn-a", 0, -1, 0)], reductions
    assert not any("NOTIFICATION" in str(row["sk"]) for row in _scan_all(smoke_world["show_and_sells"]))

    assert [(_scout_total(lane, scout), scout) for scout in FOUR] == [
        (3000, SCOUT_A),
        (1000, SCOUT_B),
        (1000, SCOUT_C),
        (1000, SCOUT_D),
    ]
    assert all(_scout_total(lane, scout) != 6000 for scout in FOUR)

    balances = campaign_balances(lane.lane_campaign)[lane.product_a]
    assert balances == {"kernelPhysicalQty": 2, "soldInPossessionQty": 0, "councilOnOrderQty": 0}, balances
    assert allocation_of(afternoon, lane.product_a)["allocatedQty"] == 2
    seen_types = {entry[0] for entry in ledger(smoke_world["inventory"], lane.lane_campaign)}
    assert seen_types == {
        "RECEIPT",
        inv.EVENT_ASSIGN,
        inv.EVENT_IMMEDIATE_SALE,
        inv.EVENT_RELEASE,
        inv.EVENT_AUTO_REDUCE,
    }

    reconcile_ledger(smoke_world["inventory"], lane.lane_campaign)
    version = version_snapshot(morning, finalization_id)
    assert (version["sales"], version["work"], version["returns"], version["credits"]) == (1, 4, 1, 4), version
    _assert_lane_swept(smoke_world, lane, canary)


def test_ss_sm_08_splits_one_four_hundred_dollar_pool_and_freezes_the_payment_name(smoke_world: Dict[str, Any]) -> None:
    lane = _lane(smoke_world, "sm08", prices=("25.00", "20.00"))
    _join(smoke_world, lane, FOUR)
    canary = replace(FinalizationLane.new("sm08-canary"), prices=lane.prices)
    seed_finalization_lane(smoke_world["units"], smoke_world["unit_campaigns"], smoke_world["catalogs"], lane=canary)

    school = create_past_event(lane, label="school", start_step=-300, end_step=-60)
    receive_stock(lane, product_a=12, product_b=5)
    assign(school, {lane.product_a: 12, lane.product_b: 5}, lane=lane, label="school-assign")

    created = _ok(
        _turn(
            "createUnitPaymentMethod",
            {
                "unitId": lane.pack,
                "displayName": f"Venmo {lane.data_id}",
                "idempotency": {"idempotencyKey": lane.key("venmo-create")},
            },
        )
    )
    method_id = str(created["paymentMethodId"])

    morning_sale = sell(school, [(lane.product_a, 12, 0)], lane=lane, label="morning-sale", sale_at_step=-260)
    assert int(morning_sale["sale"]["totalCents"]) == 30000, morning_sale
    afternoon_sale = sell(
        school,
        [(lane.product_b, 5, 0)],
        lane=lane,
        label="afternoon-sale",
        method=f"CUSTOM:{method_id}",
        sale_at_step=-120,
    )
    assert int(afternoon_sale["sale"]["totalCents"]) == 10000, afternoon_sale
    assert afternoon_sale["sale"]["paymentMethodSnapshot"]["displayName"] == f"Venmo {lane.data_id}"

    arrange_confirmed_work(school, {SCOUT_A: 60, SCOUT_B: 60}, lane=lane, label="am", start_step=-300, end_step=-180)
    arrange_confirmed_work(school, {SCOUT_C: 60, SCOUT_D: 60}, lane=lane, label="pm", start_step=-180, end_step=-60)

    preview = _preview(school)
    assert int(preview["wholePoolCents"]) == 40000, preview
    assert {int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in preview["baseAllocations"]} == {10000}
    assert len(preview["baseAllocations"]) == 4
    assert int(preview["unassignedCents"]) == 0, preview
    assert int(preview["cashPreview"]["calculatedExpectedCents"]) == 30000, preview["cashPreview"]

    assert [(_scout_total(lane, scout), scout) for scout in FOUR] == [(0, scout) for scout in FOUR]
    approved = approve(
        school,
        lane=lane,
        returns=[(lane.product_a, 0), (lane.product_b, 0)],
        actual_cash_cents=expected_cash(school),
        label="school-approve",
    )
    finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    assert int(approved["finalization"][fm.WHOLE_POOL_CENTS_ATTRIBUTE]) == 40000
    assert [(_scout_total(lane, scout), scout) for scout in FOUR] == [(10000, scout) for scout in FOUR]

    before = {str(row["paymentMethodId"]): row for row in _ok(_query("unitPaymentMethods", {"unitId": lane.pack}))}
    assert method_id in before, sorted(before)
    read_version = int(before[method_id]["version"])
    _ok(
        _turn(
            "updateUnitPaymentMethod",
            {
                "unitId": lane.pack,
                "paymentMethodId": method_id,
                "displayName": f"Venmo (Unit) {lane.data_id}",
                "version": {"expectedVersion": read_version},
                "idempotency": {"idempotencyKey": lane.key("venmo-rename")},
            },
        )
    )
    live = {
        str(row["displayName"]): str(row["paymentMethodId"])
        for row in _ok(_query("unitPaymentMethods", {"unitId": lane.pack}))
    }
    assert live.get(f"Venmo (Unit) {lane.data_id}") == method_id, live
    assert f"Venmo {lane.data_id}" not in live, live
    _refused(
        _turn(
            "updateUnitPaymentMethod",
            {
                "unitId": lane.pack,
                "paymentMethodId": method_id,
                "displayName": f"Venmo (Garage) {lane.data_id}",
                "version": {"expectedVersion": read_version},
                "idempotency": {"idempotencyKey": lane.key("venmo-rename-stale")},
            },
        )
    )
    snapshots = _ok(
        _query("showAndSellFinalizationSaleSnapshots", {"showAndSellId": school, "finalizationId": finalization_id})
    )["items"]
    frozen = {str(row["paymentMethodSnapshot"]["displayName"]) for row in snapshots}
    assert frozen == {f"Venmo {lane.data_id}", "Cash"}, frozen
    assert len(snapshots) == 2

    trio_lane = _lane(smoke_world, "sm08b", prices=("20.00", "20.00"))
    _join(smoke_world, trio_lane, TRIO)
    garage = create_past_event(trio_lane, label="garage")
    receive_stock(trio_lane, product_a=5)
    assign(garage, {trio_lane.product_a: 5}, lane=trio_lane, label="garage-assign")
    arrange_confirmed_work(garage, {scout: 60 for scout in TRIO}, lane=trio_lane, label="garage")
    garage_sale = sell(garage, [(trio_lane.product_a, 5, 0)], lane=trio_lane, label="garage-sale")
    assert int(garage_sale["sale"]["totalCents"]) == 10000, garage_sale
    garage_preview = _preview(garage)
    assert {int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in garage_preview["baseAllocations"]} == {3333}
    assert int(garage_preview["unassignedCents"]) == 1, garage_preview

    blocked = _turn(
        "finalizeShowAndSell",
        {
            "showAndSellId": garage,
            "returns": [{"productId": trio_lane.product_a, "actualQty": 0}],
            "cash": {"actualCashCents": 10000},
            "roundingAssignments": [],
            "version": {"expectedVersion": event_version(garage)},
            "idempotency": {"idempotencyKey": trio_lane.key("garage-blocked")},
        },
    )
    _refused(blocked, "INVALID_INPUT")
    assert "unassigned cent" in blocked["message"].lower(), blocked["message"]
    assert fm.finalization_rows(garage) == [] and credit_states(garage) == {}
    assert [(_scout_total(trio_lane, scout), scout) for scout in TRIO] == [(0, scout) for scout in TRIO]

    named = approve(
        garage,
        lane=trio_lane,
        returns=[(trio_lane.product_a, 0)],
        actual_cash_cents=10000,
        rounding=[(SCOUT_B, 1)],
        label="garage-approve",
    )
    credits = {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in named["scoutAllocations"]
    }
    assert credits == {
        str(_profile(scout)["profileId"]): cents for scout, cents in ((SCOUT_A, 3333), (SCOUT_B, 3334), (SCOUT_C, 3333))
    }, credits
    assert sum(credits.values()) == 10000

    reconcile_ledger(smoke_world["inventory"], lane.lane_campaign)
    reconcile_ledger(smoke_world["inventory"], trio_lane.lane_campaign)
    _assert_lane_swept(smoke_world, lane, trio_lane)
    _assert_lane_swept(smoke_world, trio_lane, lane)


def test_ss_sm_09_reopens_suspends_the_credit_and_makes_the_cent_follow_the_new_version(
    smoke_world: Dict[str, Any],
) -> None:
    lane = _lane(smoke_world, "sm09", prices=("20.00", "20.00"))
    _join(smoke_world, lane, TRIO)
    canary = replace(FinalizationLane.new("sm09-canary"), prices=lane.prices)
    seed_finalization_lane(smoke_world["units"], smoke_world["unit_campaigns"], smoke_world["catalogs"], lane=canary)

    garage = create_past_event(lane, label="garage")
    receive_stock(lane, product_a=5)
    assign(garage, {lane.product_a: 5}, lane=lane, label="garage-assign")
    arrange_confirmed_work(garage, {scout: 60 for scout in TRIO}, lane=lane, label="garage")
    sell(garage, [(lane.product_a, 5, 0)], lane=lane, label="garage-sale")
    first = approve(
        garage, lane=lane, returns=[(lane.product_a, 0)], actual_cash_cents=10000, rounding=[(SCOUT_B, 1)], label="v1"
    )
    first_id = str(first["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    before_totals = {scout: _scout_total(lane, scout) for scout in TRIO}
    assert before_totals == {SCOUT_A: 3333, SCOUT_B: 3334, SCOUT_C: 3333}, before_totals
    stock_before = (ledger(smoke_world["inventory"], lane.lane_campaign), campaign_balances(lane.lane_campaign))

    reopened = reopen(garage, lane=lane, label="reopen", reason="the cent went to the wrong Scout")
    assert reopened["finalization"][fm.STATUS_ATTRIBUTE] == fm.FINALIZATION_STATUS_SUSPENDED
    assert reopened["finalization"][fm.SUSPENSION_REASON_ATTRIBUTE] == "the cent went to the wrong Scout"
    assert {state for state in credit_states(garage).values()} == {fm.ALLOCATION_STATUS_SUSPENDED}, credit_states(
        garage
    )
    assert {scout: _scout_total(lane, scout) for scout in TRIO} == {SCOUT_A: 0, SCOUT_B: 0, SCOUT_C: 0}
    event_row = ssm.load_show_and_sell_or_not_found(garage)
    assert ssm.derive_event_status(event_row) == ssm.STATUS_REOPENED
    assert ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE not in event_row
    assert str(event_row[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE]) == first_id

    assert (ledger(smoke_world["inventory"], lane.lane_campaign), campaign_balances(lane.lane_campaign)) == stock_before

    second = approve(
        garage, lane=lane, returns=[(lane.product_a, 0)], actual_cash_cents=10000, rounding=[(SCOUT_A, 1)], label="v2"
    )
    second_id = str(second["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    assert second_id != first_id
    credits = {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in second["scoutAllocations"]
    }
    assert credits == {
        str(_profile(scout)["profileId"]): cents for scout, cents in ((SCOUT_A, 3334), (SCOUT_B, 3333), (SCOUT_C, 3333))
    }, credits
    assert [(_scout_total(lane, scout), scout) for scout in TRIO] == [(3334, SCOUT_A), (3333, SCOUT_B), (3333, SCOUT_C)]
    states = credit_states(garage)
    assert {state for key, state in states.items() if key.startswith(f"{second_id}/")} == {
        fm.ALLOCATION_STATUS_APPROVED
    }, states
    assert {state for key, state in states.items() if key.startswith(f"{first_id}/")} == {"SUPERSEDED"}, states

    chain = previous_id_chain(garage)
    assert [str(row[fm.FINALIZATION_ID_ATTRIBUTE]) for row in chain] == [first_id, second_id], chain
    assert [row["versionNumber"] for row in chain] == [1, 2], chain
    assert chain[1]["previousFinalizationId"] == first_id and chain[0]["previousFinalizationId"] == "", chain
    assert [row["status"] for row in chain] == ["SUPERSEDED", fm.FINALIZATION_STATUS_APPROVED], chain
    versions = {str(row[fm.FINALIZATION_ID_ATTRIBUTE]): row for row in fm.finalization_rows(garage)}
    assert all(
        str(versions[version][fm.APPROVED_BY_ATTRIBUTE]) and str(versions[version][fm.APPROVED_AT_ATTRIBUTE])
        for version in (first_id, second_id)
    ), versions
    assert versions[first_id][fm.APPROVED_AT_ATTRIBUTE] != versions[second_id][fm.APPROVED_AT_ATTRIBUTE]
    old_cents = {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.ROUNDING_CREDIT_CENTS_ATTRIBUTE])
        for row in fm.finalization_credit_rows(garage, first_id)
    }
    new_cents = {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.ROUNDING_CREDIT_CENTS_ATTRIBUTE])
        for row in fm.finalization_credit_rows(garage, second_id)
    }
    assert old_cents[str(_profile(SCOUT_B)["profileId"])] == 1 and old_cents[str(_profile(SCOUT_A)["profileId"])] == 0
    assert new_cents[str(_profile(SCOUT_A)["profileId"])] == 1 and new_cents[str(_profile(SCOUT_B)["profileId"])] == 0

    reconcile_ledger(smoke_world["inventory"], lane.lane_campaign)
    assert obligation_rows(garage) == []
    _assert_lane_swept(smoke_world, lane, canary)


def test_a_finished_lane_sweeps_every_row_it_wrote_and_a_second_lane_keeps_its_own(smoke_world: Dict[str, Any]) -> None:
    lane = _lane(smoke_world, "sm09-sweep", prices=("20.00", "20.00"))
    canary = _lane(smoke_world, "neighbour", prices=("20.00", "20.00"))
    _join(smoke_world, lane, TRIO)
    _join(smoke_world, canary, TRIO)

    morning = create_past_event(lane, label="morning", start_step=-300, end_step=-240)
    afternoon = create_past_event(lane, label="afternoon", start_step=-120, end_step=-60)
    arrange_confirmed_work(
        morning, {scout: 60 for scout in TRIO}, lane=lane, label="morning", start_step=-300, end_step=-240
    )
    receive_stock(lane, product_a=5)
    assign(morning, {lane.product_a: 4}, lane=lane, label="morning-assign")
    assign(afternoon, {lane.product_a: 4}, lane=lane, label="afternoon-assign")
    sell(morning, [(lane.product_a, 2, 0)], lane=lane, label="cash-sale", sale_at_step=-260)
    approve(
        morning, lane=lane, returns=[(lane.product_a, 2)], actual_cash_cents=4000, rounding=[(SCOUT_A, 1)], label="v1"
    )
    reopen(morning, lane=lane, label="reopen")
    approve(
        morning, lane=lane, returns=[(lane.product_a, 2)], actual_cash_cents=4000, rounding=[(SCOUT_B, 1)], label="v2"
    )

    neighbour_event = create_past_event(canary, label="own", start_step=-300, end_step=-240)
    arrange_confirmed_work(
        neighbour_event, {scout: 60 for scout in TRIO}, lane=canary, label="own", start_step=-300, end_step=-240
    )
    receive_stock(canary, product_a=4)
    assign(neighbour_event, {canary.product_a: 4}, lane=canary, label="own-assign")
    sell(neighbour_event, [(canary.product_a, 4, 0)], lane=canary, label="own-sale", sale_at_step=-260)
    approve(
        neighbour_event,
        lane=canary,
        returns=[(canary.product_a, 0)],
        actual_cash_cents=8000,
        rounding=[(SCOUT_A, 1), (SCOUT_B, 1)],
        label="own-approve",
    )

    assert allocation_of(afternoon, lane.product_a) == {"allocatedQty": 3, "soldQty": 0, "releasedQty": 0}
    census_before = _lane_census(smoke_world, lane)
    assert census_before["show_and_sells"], "the lane wrote nothing to sweep"
    assert any(key.startswith("IDEM#") for key in census_before["show_and_sells"]), census_before[
        "show_and_sells"
    ].keys()
    assert _lane_census(smoke_world, canary)

    _assert_lane_swept(smoke_world, lane, canary)

    assert ssm.load_show_and_sell_or_not_found(neighbour_event)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_FINALIZED
    assert [(_scout_total(canary, scout), scout) for scout in TRIO] == [
        (2667, SCOUT_A),
        (2667, SCOUT_B),
        (2666, SCOUT_C),
    ]
    assert obligation_rows(neighbour_event) == []
