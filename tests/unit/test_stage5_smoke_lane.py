"""Wave 6.5 (§5.5.7) — the three named smoke scenarios run end to end on one lane each.

The five orders before this one proved each finalization oracle separately: the ``$60``
time-worked split, the ``$400`` whole-event pool, ``$100/3`` with one Kernel-assigned cent,
the credit lifecycle, the re-finalization deltas, return/cash reconciliation, the race matrix
and the 90-action budget. A smoke scenario is a different claim: the steps in
``SHOW_AND_SELL_SMOKE_TEST_PLAN.md`` run in order on one lane, and the answers have to still
line up step to step — the warning that step 2 saves is the warning step 4's refusal is read
against, the pending credit of step 6 is the credit step 9 approves, the allocation step 10
reduced is the allocation step 12 counts. These three tests are that continuity, through the
deployed resolvers against real DynamoDB-shaped tables, with the smoke plan's own numbers.

Every actor, id and dollar in this module is the plan's, mapped onto the personas this lane
seeds: the plan's Avery/Blake/Charlie/Devon are the four Kernels this lane enrolls
(``Devon``/``Blake``/``Emery``/``Taylor``), and prices are per-lane so a box costs what the
oracle needs — ``$30.00`` for the four-box ``$60`` sale, ``$25.00``/``$20.00`` for the
``$300``/``$100`` fixture, ``$20.00`` for the five-box ``$100`` rounding garage.

Each scenario ends by sweeping its own lane, and the cleanup test proves the sweep is exact:
no row anywhere still names that lane — event partitions, idempotency markers, inventory
partitions, both Unit Campaigns, the scoped credit projections under their composite keys, the
join-code pointers, the Unit and the catalog — while a second lane that was doing its own work
in the same tables keeps every byte of its rows.
"""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from typing import Any, Dict, List, Tuple

import pytest

from src.handlers.unit_operations import handle_unit_operation
from src.utils import inventory_models as inv
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from tests.unit.show_sell_fixtures import (
    seed_show_sell_fixtures,
    unit_campaign_membership_item,
    unit_operation_event,
)
from tests.unit.show_sell_stage5_fixtures import (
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

#: A fourth Kernel: the four-box workflow names four participants and this lane seeds three.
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


# --- Lane, turns, and the census every scenario reconciles against ---------------


def _lane(world: Dict[str, Any], scenario: str, *, prices: Tuple[str, str]) -> FinalizationLane:
    """A fresh lane priced so the scenario's dollars are reachable by whole boxes."""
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
    return handle_unit_operation(unit_operation_event(field, caller, input=mutation), None)


def _preview(event_id: str, caller: str = ADMIN) -> Dict[str, Any]:
    answer = _query("showAndSellFinalizationPreview", {"showAndSellId": event_id}, caller=caller)
    assert not (isinstance(answer, dict) and answer.get("__isError")), answer
    return answer


def _query(field: str, arguments: Dict[str, Any], caller: str = ADMIN) -> Any:
    return handle_unit_operation(unit_operation_event(field, caller, arguments=arguments), None)


def _ok(answer: Any) -> Dict[str, Any]:
    assert not (isinstance(answer, dict) and answer.get("__isError")), answer
    return answer


def _refused(answer: Any, code: str = "CONFLICT") -> Dict[str, Any]:
    assert isinstance(answer, dict) and answer.get("__isError"), answer
    assert answer["errorCode"] == code, answer
    return answer


def _scout_total(lane: FinalizationLane, scout: str) -> int:
    """What the projection says this Scout earned in this Unit Campaign — cents, or nothing at all."""
    row = campaign_total(lane.lane_campaign, str(_profile(scout)["campaignId"]))
    return 0 if row is None else int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE])


def _scan_all(table: Any) -> List[Dict[str, Any]]:
    """Every item in a table, following the pagination cursor to the end."""
    items: List[Dict[str, Any]] = []
    exclusive: Dict[str, Any] = {}
    while True:
        page = table.scan(**({"ExclusiveStartKey": exclusive} if exclusive else {}))
        items.extend(page["Items"])
        exclusive = page.get("LastEvaluatedKey") or {}
        if not exclusive:
            return items


def _lane_census(world: Dict[str, Any], lane: FinalizationLane) -> Dict[str, Dict[str, str]]:
    """Every row in the app that names this lane, and every byte of it.

    A row belongs to the lane when any value it carries names the lane's ``DATA_ID`` — that
    reaches the join-code pointer (whose partition key is a digest) and the idempotency markers
    (whose keys escape ``#``) as well as the obvious partitions. This is both the residue check
    and the canary's byte-for-byte comparison.
    """
    census: Dict[str, Dict[str, str]] = {}  # table -> key -> the whole row, byte for byte
    for name in TABLE_NAMES:
        rows = {}
        for row in _scan_all(world[name]):
            if lane.data_id in json.dumps(row, sort_keys=True, default=str):
                key = f"{row.get('pk') or row.get('catalogId')}|{row.get('sk', '')}"
                rows[key] = json.dumps(row, sort_keys=True, default=str)
        census[name] = rows
    return census


def _residue(census: Dict[str, Dict[str, str]]) -> List[Tuple[str, str]]:
    """The rows a census found, flattened — the residue a cleanup owes nothing on."""
    return sorted((table, key) for table, rows in census.items() for key in rows)


def _assert_lane_swept(world: Dict[str, Any], lane: FinalizationLane, canary: FinalizationLane) -> None:
    """Cleanup removed this lane completely and left the canary's rows untouched."""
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


# --- SS-SM-05 — four-box workflow and time-worked finalization ------------------


def test_ss_sm_05_runs_the_four_box_workflow_from_warning_to_afternoon_reduction(smoke_world: Dict[str, Any]) -> None:
    """Steps 1-12 of ``SS-SM-05``, one lane, in the plan's order, with the plan's dollars.

    Step 3 (opening the overage help with keyboard and touch) is the browser's assertion and
    lives in the frontend suite; everything below it is the server's answer the browser reads.
    The numbers are the plan's: 4 boxes at ``$30.00``, 3 assigned to Morning and 3 to Afternoon
    (an overage of 2 against 4 physically present), the overlap refused, a 2-box ``$60`` Cash
    sale, 180/60/60/60 minutes of confirmed work, a ``$60`` pool that splits ``$30/$10/$10/$10``,
    and Afternoon found at 2 rather than 3 because the earlier event got there first.
    """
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

    # Step 1: three to Morning — assigned 3, Kernel physical still 4, and no warning at all.
    first = assign(morning, {lane.product_a: 3}, lane=lane, label="morning-assign")
    assert first["warnings"] == [], first
    assert allocation_of(morning, lane.product_a) == {"allocatedQty": 3, "soldQty": 0, "releasedQty": 0}
    assert campaign_balances(lane.lane_campaign)[lane.product_a]["kernelPhysicalQty"] == 4

    # Step 2: three more to Afternoon — legal because the events never overlap, and it saves
    # with the warning naming the product, the stock, the assigned total and the overage.
    second = assign(afternoon, {lane.product_a: 3}, lane=lane, label="afternoon-assign")
    assert len(second["warnings"]) == 1, second
    warning = second["warnings"][0]
    assert warning["productId"] == lane.product_a, warning
    assert warning["code"] == "SEQUENTIAL_OVER_ASSIGNMENT", warning
    assert (warning["currentStockQty"], warning["assignedQty"], warning["overageQty"]) == (4, 6, 2), warning

    # Step 4: the overlap attempt is refused whole — 10:00-11:00 sits inside Morning's
    # 09:00-12:00, so the same boxes would be promised twice, and the refusal allocates nothing.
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

    # Step 5: Casey enters the Morning sale — 2 boxes, $60, buyer Nora Cash, Cash. A Scout who
    # tries it is answered "Unit not found": this server never confirms a Unit exists to a caller
    # with no Unit role, which is a stronger answer than FORBIDDEN. Afternoon keeps its 3 until
    # Morning finalizes.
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

    # Step 6: nothing is approved yet — no credit row, no scoped total, and the preview is the
    # only place a pending share exists.
    assert fm.finalization_rows(morning) == []
    assert [(_scout_total(lane, scout), scout) for scout in FOUR] == [(0, scout) for scout in FOUR]

    # Step 7: confirmed work — 180 + 60 + 60 + 60 = 360 minutes.
    arrange_confirmed_work(
        morning,
        {SCOUT_A: 180, SCOUT_B: 60, SCOUT_C: 60, SCOUT_D: 60},
        lane=lane,
        label="morning",
        start_step=-900,
        end_step=-720,
    )

    # Step 8: the split preview is one $60 whole-event pool, not four slot pools, and it adds up.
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

    # Step 9: one return, matching cash, and Morning is approved.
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

    # Step 10: Afternoon's allocation came down from 3 to 2 by earlier-event priority, and the
    # reduction is on the audit trail — the only way anyone learns, since nothing notifies.
    assert allocation_of(afternoon, lane.product_a) == {"allocatedQty": 2, "soldQty": 0, "releasedQty": 0}
    reductions = [
        entry for entry in ledger(smoke_world["inventory"], lane.lane_campaign) if entry[0] == inv.EVENT_AUTO_REDUCE
    ]
    assert reductions == [(inv.EVENT_AUTO_REDUCE, "popcorn-a", 0, -1, 0)], reductions
    assert not any("NOTIFICATION" in str(row["sk"]) for row in _scan_all(smoke_world["show_and_sells"]))

    # Step 11: the Scout totals carry the split, and no Scout was given the whole $60.
    assert [(_scout_total(lane, scout), scout) for scout in FOUR] == [
        (3000, SCOUT_A),
        (1000, SCOUT_B),
        (1000, SCOUT_C),
        (1000, SCOUT_D),
    ]
    assert all(_scout_total(lane, scout) != 6000 for scout in FOUR)

    # Step 12: the shelf is what the workflow says it is — 2 physical, Afternoon holding 2,
    # nothing unassigned, no overage, and no Scout custody movement anywhere.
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


# --- SS-SM-08 — whole-event pool, payment snapshot, and rounding ----------------


def test_ss_sm_08_splits_one_four_hundred_dollar_pool_and_freezes_the_payment_name(smoke_world: Dict[str, Any]) -> None:
    """Fixture A steps 1-5 and Fixture B steps 6-8, in one lane.

    Fixture A is the pool claim: a ``$300`` Cash sale and a ``$100`` named-method sale in the
    same event become **one** ``$400`` whole-event pool with four pending ``$100`` shares — never
    two slot pools — while the drawer expectation stays ``$300`` because the named method is not
    Cash. Approval is what turns pending into approved, and the rename afterwards cannot reach
    the sale that already happened: the frozen snapshot still reports ``Venmo <DATA_ID>``.

    Fixture B is the cent: five ``$20.00`` boxes are exactly ``$100.00`` over three Scouts, each
    base share rounds down to ``$33.33``, and finalization refuses while one cent is unassigned —
    specifically for that cent, with every other input valid — until the Kernel names a recipient.
    """
    lane = _lane(smoke_world, "sm08", prices=("25.00", "20.00"))
    _join(smoke_world, lane, FOUR)
    canary = replace(FinalizationLane.new("sm08-canary"), prices=lane.prices)
    seed_finalization_lane(smoke_world["units"], smoke_world["unit_campaigns"], smoke_world["catalogs"], lane=canary)

    # Fixture A step 1's stage: one ended event with two slots and the stock the plan names.
    school = create_past_event(lane, label="school", start_step=-300, end_step=-60)
    receive_stock(lane, product_a=12, product_b=5)
    assign(school, {lane.product_a: 12, lane.product_b: 5}, lane=lane, label="school-assign")

    # The named method is one the Unit created through its own mutation, so the id the sale names is
    # the server's, and step 5's rename goes through the same door. A row written behind the mutation
    # would let a regression in that mutation pass this scenario.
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
    # Step 2: the afternoon sale names the Unit's method, and the sale keeps that name as its own.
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

    # Step 3: one $400 pool, four pending $100 shares, no residue to assign.
    preview = _preview(school)
    assert int(preview["wholePoolCents"]) == 40000, preview
    assert {int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in preview["baseAllocations"]} == {10000}
    assert len(preview["baseAllocations"]) == 4
    assert int(preview["unassignedCents"]) == 0, preview
    # The drawer is not the pool: the named method is not Cash, so only $300 is expected inside.
    assert int(preview["cashPreview"]["calculatedExpectedCents"]) == 30000, preview["cashPreview"]

    # Step 4: approved totals before approval hold no event credit; after, exactly $100 each.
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

    # Step 5: the rename goes through ``updateUnitPaymentMethod``, the only path the app ships for it.
    # It renames by moving the row to a new name key under the same stable ``paymentMethodId`` and
    # deleting the old key, which is exactly the drift a sale's payment snapshot has to survive
    # (PAY-06). Both halves are read back through the endpoints the screens use, not through the rows.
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
    # The rename really moved one row: a rename staged from the read taken before it is refused, and
    # a method the sale named still resolves by its stable id even though its name key is gone.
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

    # Fixture B step 6: five $20 boxes over three Scouts — $33.33 each and one reported cent.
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

    # Step 7: finalizing without naming the recipient is blocked for that cent alone, and the
    # block writes nothing — no version, no credit, no stock movement.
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

    # Step 8: the Kernel names the recipient; the application never picked one.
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


# --- SS-SM-09 — reopen, suspend credit, move the cent, re-finalize --------------


def test_ss_sm_09_reopens_suspends_the_credit_and_makes_the_cent_follow_the_new_version(
    smoke_world: Dict[str, Any],
) -> None:
    """Steps 1-4, arranged independently: the plan's ``$100`` garage, cent on Blake first.

    Reopening is a money move and nothing else: the version and its credits go SUSPENDED as a
    unit, the scoped totals give the cents straight back, the previous approved version stays
    readable, and not one inventory row changes. Re-approval with the cent on Avery publishes a
    second version whose credits are the only approved ones, and history shows both — the old
    one with Blake's extra cent, the new one with Avery's — with each version's actor and
    timestamp preserved.
    """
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

    # Step 1: the reopen suspends the version and its credits together, and the totals empty.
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

    # Step 2: nothing on the shelf moved because a version was reopened.
    assert (ledger(smoke_world["inventory"], lane.lane_campaign), campaign_balances(lane.lane_campaign)) == stock_before

    # Step 3: the cent moves, the facts do not, and only the new version's credit is approved.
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

    # Step 4: both versions and both actors stay readable, in the order they happened.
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


# --- Cleanup: the lane's own sweep, proven against a working neighbour ----------


def test_a_finished_lane_sweeps_every_row_it_wrote_and_a_second_lane_keeps_its_own(smoke_world: Dict[str, Any]) -> None:
    """Acceptance 5 for this card: complete lane cleanup, with the canary stated as data.

    The lane runs a full money-out lifecycle — stock in, two events, a sale, an approval that
    reduces the later event, a reopen and a re-approval — and then is removed. The proof is a
    census over all five tables: every row whose contents name this lane (event partitions,
    idempotency markers, allocations, movements, balances, both Unit Campaigns, the scoped
    credit totals under their composite keys, join-code pointers, the Unit, the catalog) is gone,
    and the neighbour lane — which received stock and finalized an event of its own — is
    byte-for-byte what it was, keys, versions and amounts included.
    """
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

    # The neighbour is still a working lane after the sweep: readable, and still writable.
    assert ssm.load_show_and_sell_or_not_found(neighbour_event)[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_FINALIZED
    assert [(_scout_total(canary, scout), scout) for scout in TRIO] == [
        (2667, SCOUT_A),
        (2667, SCOUT_B),
        (2666, SCOUT_C),
    ]
    assert obligation_rows(neighbour_event) == []
