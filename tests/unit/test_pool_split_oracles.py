from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any, Dict, List, Tuple

import pytest

from src.handlers.show_and_sell_operations import (
    FINALIZE_SHOW_AND_SELL_FIELD,
    SHOW_AND_SELL_FINALIZATION_PREVIEW_FIELD,
)
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from tests.unit.show_sell_finalization_fixtures import (
    ADMIN,
    SCOUT_A,
    SCOUT_B,
    SCOUT_C,
    FinalizationLane,
    approve,
    arrange_confirmed_work,
    assign,
    campaign_total,
    create_past_event,
    draft_rounding,
    expected_cash,
    receive_stock,
    seed_finalization_lane,
    sell,
)
from tests.unit.show_sell_fixtures import (
    PROFILES,
    dispatch_unit_event,
    seed_show_sell_fixtures,
    unit_campaign_membership_item,
    unit_operation_event,
)

SCOUT_D = "Taylor"

ALL_SCOUTS = (SCOUT_A, SCOUT_B, SCOUT_C, SCOUT_D)


def _sale_rows(*, totals: List[int], statuses: List[str] | None = None) -> List[Dict[str, Any]]:
    statuses = statuses or ["ACTIVE"] * len(totals)
    return [{fm.TOTAL_CENTS_ATTRIBUTE: total, fm.STATUS_ATTRIBUTE: status} for total, status in zip(totals, statuses)]


def test_the_sixty_dollar_time_worked_pool_divides_thirty_and_three_tens() -> None:
    pool = fm.whole_pool_cents(_sale_rows(totals=[6000]))
    assert pool == 6000

    shares = fm.base_shares(
        whole_pool_cents=pool,
        split_method=ssm.SPLIT_METHOD_TIME_WORKED,
        eligible_work=[("PROFILE#a", 180), ("PROFILE#b", 60), ("PROFILE#c", 60), ("PROFILE#d", 60)],
    )
    assert sorted(shares.values()) == [1000, 1000, 1000, 3000], shares
    assert shares["PROFILE#a"] == 3000
    assert fm.unassigned_cents(pool, shares) == 0


def test_a_four_hundred_dollar_event_is_one_pool_divided_four_ways() -> None:
    pool = fm.whole_pool_cents(_sale_rows(totals=[30000, 10000]))
    assert pool == 40000

    shares = fm.base_shares(
        whole_pool_cents=pool,
        split_method=ssm.SPLIT_METHOD_EQUAL,
        eligible_work=[
            (f"PROFILE#{letter}", minutes) for letter, minutes in (("a", 30), ("b", 90), ("c", 15), ("d", 60))
        ],
    )
    assert sorted(shares.values()) == [10000, 10000, 10000, 10000], shares
    assert fm.unassigned_cents(pool, shares) == 0


def test_a_hundred_dollar_pool_across_three_leaves_the_kernel_one_cent_never_a_decimal() -> None:
    shares = fm.base_shares(
        whole_pool_cents=10000,
        split_method=ssm.SPLIT_METHOD_EQUAL,
        eligible_work=[("PROFILE#a", 60), ("PROFILE#b", 60), ("PROFILE#c", 60)],
    )
    assert sorted(shares.values()) == [3333, 3333, 3333], shares
    assert fm.unassigned_cents(10000, shares) == 1
    assert all(int(value) == value for value in shares.values())


@pytest.fixture
def oracle_world(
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


def _lane(world: Dict[str, Any], *, prices: Tuple[str, str]) -> FinalizationLane:
    lane = replace(FinalizationLane.new("split-oracle"), prices=(Decimal(prices[0]), Decimal(prices[1])))
    seed_finalization_lane(world["units"], world["unit_campaigns"], world["catalogs"], lane=lane)
    return lane


def _join(world: Dict[str, Any], lane: FinalizationLane, scout: str) -> None:
    world["unit_campaigns"].put_item(
        Item=unit_campaign_membership_item(
            lane.lane_campaign,
            lane.pack,
            str(PROFILES[scout]["campaignId"]),
            str(PROFILES[scout]["profileId"]),
            joined_by=scout,
        )
    )


def _preview(event_id: str) -> Dict[str, Any]:
    answer = dispatch_unit_event(
        unit_operation_event(SHOW_AND_SELL_FINALIZATION_PREVIEW_FIELD, ADMIN, arguments={"showAndSellId": event_id}),
        None,
    )
    assert not (isinstance(answer, dict) and answer.get("__isError")), answer
    return answer


def _shares_by_scout(preview: Dict[str, Any]) -> Dict[str, int]:
    return {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in preview["baseAllocations"]
    }


def _stored_credits(event_id: str, finalization_id: str) -> Dict[str, Dict[str, int]]:
    return {
        str(row[fm.PROFILE_ID_ATTRIBUTE]): {
            "baseAmountCents": int(row[fm.BASE_AMOUNT_CENTS_ATTRIBUTE]),
            "roundingCreditCents": int(row[fm.ROUNDING_CREDIT_CENTS_ATTRIBUTE]),
            "amountCents": int(row[fm.AMOUNT_CENTS_ATTRIBUTE]),
            "minutes": int(row[fm.ACTUAL_MINUTES_ATTRIBUTE]),
        }
        for row in fm.finalization_credit_rows(event_id, finalization_id)
    }


def test_the_sixty_dollar_time_worked_event_approves_the_cents_it_previewed(oracle_world: Dict[str, Any]) -> None:
    lane = _lane(oracle_world, prices=("30.00", "30.00"))
    for scout in ALL_SCOUTS:
        _join(oracle_world, lane, scout)
    event_id = create_past_event(
        lane, label="sixty", split=ssm.SPLIT_METHOD_TIME_WORKED, start_step=-600, end_step=-240
    )
    receive_stock(lane, product_a=2)
    assign(event_id, {lane.product_a: 2}, lane=lane, label="sixty-assign")
    arrange_confirmed_work(
        event_id,
        {SCOUT_A: 180, SCOUT_B: 60, SCOUT_C: 60, SCOUT_D: 60},
        lane=lane,
        label="sixty",
        show_and_sells_table=oracle_world["show_and_sells"],
        start_step=-600,
        end_step=-240,
    )
    sell(event_id, [(lane.product_a, 2, 0)], lane=lane, label="sixty-sale", sale_at_step=-250)

    preview = _preview(event_id)
    assert preview["wholePoolCents"] == 6000, preview
    assert _shares_by_scout(preview) == {
        str(PROFILES[scout]["profileId"]): cents
        for scout, cents in ((SCOUT_A, 3000), (SCOUT_B, 1000), (SCOUT_C, 1000), (SCOUT_D, 1000))
    }
    assert preview["unassignedCents"] == 0, preview
    assert preview["cashPreview"]["calculatedExpectedCents"] == 6000, preview
    assert preview["issues"] == [], preview

    answer = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=6000,
        label="sixty-approve",
    )
    finalization_id = str(answer["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    credits = _stored_credits(event_id, finalization_id)
    assert sorted(row["amountCents"] for row in credits.values()) == [1000, 1000, 1000, 3000], credits
    assert sum(row["amountCents"] for row in credits.values()) == 6000, credits
    assert credits[str(PROFILES[SCOUT_A]["profileId"])] == {
        "baseAmountCents": 3000,
        "roundingCreditCents": 0,
        "amountCents": 3000,
        "minutes": 180,
    }, credits
    for scout in ALL_SCOUTS:
        total = campaign_total(lane.lane_campaign, str(PROFILES[scout]["campaignId"]))
        assert total is not None
        assert (
            int(total[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE])
            == _shares_by_scout(preview)[str(PROFILES[scout]["profileId"])]
        )


def test_a_four_hundred_dollar_event_across_two_slots_answers_one_pool_of_one_hundred_each(
    oracle_world: Dict[str, Any],
) -> None:
    lane = _lane(oracle_world, prices=("25.00", "20.00"))
    for scout in ALL_SCOUTS:
        _join(oracle_world, lane, scout)
    event_id = create_past_event(lane, label="four-hundred", start_step=-300, end_step=-180)
    receive_stock(lane, product_a=12, product_b=5)
    assign(event_id, {lane.product_a: 12, lane.product_b: 5}, lane=lane, label="four-hundred-assign")
    for label, start_step, end_step in (("morning", -300, -240), ("afternoon", -240, -180)):
        arrange_confirmed_work(
            event_id,
            {scout: 60 for scout in ALL_SCOUTS},
            lane=lane,
            label=label,
            show_and_sells_table=oracle_world["show_and_sells"],
            start_step=start_step,
            end_step=end_step,
        )
    sell(event_id, [(lane.product_a, 12, 0)], lane=lane, label="morning-sale", sale_at_step=-290)
    sell(event_id, [(lane.product_b, 5, 0)], lane=lane, label="afternoon-sale", sale_at_step=-250)

    preview = _preview(event_id)
    assert preview["wholePoolCents"] == 40000, preview
    assert preview["unassignedCents"] == 0, preview
    assert len(preview["baseAllocations"]) == len(ALL_SCOUTS), preview["baseAllocations"]
    assert {int(row["baseAmountCents"]) for row in preview["baseAllocations"]} == {10000}, preview["baseAllocations"]
    assert sum(int(row["baseAmountCents"]) for row in preview["baseAllocations"]) == 40000, preview

    answer = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0), (lane.product_b, 0)],
        actual_cash_cents=40000,
        label="four-hundred-approve",
    )
    finalization_id = str(answer["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    credits = _stored_credits(event_id, finalization_id)
    assert len(credits) == len(ALL_SCOUTS), credits
    assert sum(row["amountCents"] for row in credits.values()) == 40000, credits
    assert all(row["amountCents"] == 10000 and row["roundingCreditCents"] == 0 for row in credits.values()), credits


def test_the_hundred_dollar_event_refuses_approval_until_the_cent_is_placed(oracle_world: Dict[str, Any]) -> None:
    lane = _lane(oracle_world, prices=("25.00", "25.00"))
    event_id = create_past_event(lane, label="garage")
    receive_stock(lane, product_a=4)
    assign(event_id, {lane.product_a: 4}, lane=lane, label="garage-assign")
    arrange_confirmed_work(
        event_id,
        {SCOUT_A: 60, SCOUT_B: 60, SCOUT_C: 60},
        lane=lane,
        label="garage",
        show_and_sells_table=oracle_world["show_and_sells"],
    )
    sell(event_id, [(lane.product_a, 4, 0)], lane=lane, label="garage-sale")

    preview = _preview(event_id)
    assert preview["wholePoolCents"] == 10000, preview
    assert preview["unassignedCents"] == 1, preview
    assert [int(row["baseAmountCents"]) for row in preview["baseAllocations"]] == [3333, 3333, 3333], preview
    assert [str(issue["code"]) for issue in preview["issues"]] == ["ROUNDING_CENTS_UNASSIGNED"], preview

    blocked = dispatch_unit_event(
        unit_operation_event(
            FINALIZE_SHOW_AND_SELL_FIELD,
            ADMIN,
            input={
                "showAndSellId": event_id,
                "returns": [{"productId": lane.product_a, "actualQty": 0}],
                "cash": {"actualCashCents": expected_cash(event_id)},
                "roundingAssignments": [],
                "version": {
                    "expectedVersion": int(ssm.load_show_and_sell_or_not_found(event_id)[ssm.VERSION_ATTRIBUTE])
                },
                "idempotency": {"idempotencyKey": lane.key("garage-blocked")},
            },
        ),
        None,
    )
    assert isinstance(blocked, dict) and blocked.get("__isError"), blocked

    draft_rounding(event_id, {SCOUT_B: 1}, lane=lane, label="garage-draft")
    answer = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10000,
        rounding=[(SCOUT_B, 1)],
        label="garage-approve",
    )
    finalization_id = str(answer["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    credits = _stored_credits(event_id, finalization_id)
    assert credits[str(PROFILES[SCOUT_B]["profileId"])]["amountCents"] == 3334, credits
    assert sorted(row["amountCents"] for row in credits.values()) == [3333, 3333, 3334], credits
    assert sum(row["amountCents"] for row in credits.values()) == 10000, credits

    totals = [
        int(campaign_total(lane.lane_campaign, str(PROFILES[scout]["campaignId"]))[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE])
        for scout in (SCOUT_A, SCOUT_B, SCOUT_C)
    ]
    assert sum(totals) == 10000, totals
