"""The Wave 6.4 fixtures themselves (§5.4.5): every scenario produces its stated numbers, and
one lane's rows come out without taking another lane's with them.

Each test drives a scenario through the deployed resolvers and then reads the stored rows back,
so a number in the fixture module is checked against a second view of the same fact rather than
restated. The helpers the checklist asks for — complete version snapshots, movement counts,
previous-ID chains, lane cleanup — are what these tests read, so a fixture that silently lost a
row or left a row behind fails here instead of in someone's acceptance run.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, List, Tuple

import pytest

from src.handlers.inventory_operations import (
    RECORD_RECEIPT_FIELD,
)
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from src.utils import show_and_sell_sale_models as sm
from tests.unit.show_sell_fixtures import PROFILES, dispatch_unit_event, seed_show_sell_fixtures, unit_operation_event
from tests.unit.show_sell_stage5_fixtures import (
    ADMIN,
    SCOUT_A,
    SCOUT_B,
    SCOUT_C,
    FinalizationLane,
    _join_code,
    added_and_voided_sales,
    campaign_balances,
    clean_finalization_lane,
    morning_afternoon_reductions,
    new_product_zero_baseline,
    reopened_mixed_we_owe,
    return_variance,
    rounding_garage,
    seed_finalization_lane,
    unchanged_re_finalization,
    version_snapshot,
)


@pytest.fixture
def lane_world(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    inventory_table: Any,
    show_and_sells_table: Any,
) -> Iterator[Tuple[FinalizationLane, Dict[str, Any]]]:
    """One fresh lane per test: its own Unit, campaigns, catalog and event ids.

    A fresh ``run_id`` per lane is what makes the cleanup test meaningful — two lanes of the
    same scenario run against the same tables and only the lane's own rows may be removed.
    """
    seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    lane = FinalizationLane.new("fixture")
    seed_finalization_lane(
        units_table,
        unit_campaigns_table,
        catalogs_table,
        lane=lane,
    )
    yield (
        lane,
        {
            "units": units_table,
            "unit_campaigns": unit_campaigns_table,
            "catalogs": catalogs_table,
            "inventory": inventory_table,
            "show_and_sells": show_and_sells_table,
        },
    )


def _finalization_id(answer: Dict[str, Any]) -> str:
    return str(answer[fm.FINALIZATION_ID_ATTRIBUTE])


# --- the scenarios produce the numbers their names claim -------------------------


def test_rounding_garage_is_blocked_at_one_cent_and_then_divides_exactly(lane_world) -> None:
    """``$100`` across three equal Scouts: no approval until the odd cent is assigned (SPLIT-10)."""
    lane, _ = lane_world
    out = rounding_garage(lane)
    assert out["blocked"]["__isError"] is True, out["blocked"]
    assert out["blocked"]["errorCode"] == "INVALID_INPUT", out["blocked"]
    assert "unassigned cent" in str(out["blocked"]["message"]), out["blocked"]

    finalization = out["finalization"]
    assert finalization["wholePoolCents"] == 10_000, finalization
    amounts = sorted((int(row["amountCents"]), str(row["profileId"])) for row in out["credits"])
    assert [cents for cents, _ in amounts] == [3333, 3333, 3334], amounts
    assert sum(cents for cents, _ in amounts) == finalization["wholePoolCents"], amounts
    assert {profile for _, profile in amounts} == {
        str(PROFILES[name]["profileId"]) for name in (SCOUT_A, SCOUT_B, SCOUT_C)
    }

    snapshot = out["snapshot"]
    assert (snapshot["sales"], snapshot["work"], snapshot["credits"]) == (1, 3, 3), snapshot
    assert snapshot["minutes"] == 180 and snapshot["creditCents"] == 10_000, snapshot
    assert snapshot["poolCents"] == 10_000, snapshot

    assert [(row["versionNumber"], row["previousFinalizationId"]) for row in out["chain"]] == [(1, "")], out["chain"]
    assert out["movements"]["RECEIPT"] == 1, out["movements"]
    assert out["balances"][lane.product_a]["kernelPhysicalQty"] == 0, out["balances"]


def test_an_unchanged_re_finalization_moves_stock_nothing_and_credits_the_same(lane_world) -> None:
    """Approving the same facts twice is a new version, not a second adjustment (FIN-06)."""
    lane, _ = lane_world
    out = unchanged_re_finalization(lane)
    first, second = out["first"], out["second"]
    assert (first["versionNumber"], second["versionNumber"]) == (1, 2)
    assert second["previousFinalizationId"] == _finalization_id(first)
    assert first["wholePoolCents"] == second["wholePoolCents"]
    assert out["snapshotFirst"] == out["snapshotSecond"], (out["snapshotFirst"], out["snapshotSecond"])
    first_id, second_id = _finalization_id(first), _finalization_id(second)
    assert sorted(state for key, state in out["creditStates"].items() if key.startswith(f"{first_id}/")) == [
        "SUPERSEDED",
        "SUPERSEDED",
    ], out["creditStates"]
    assert sorted(state for key, state in out["creditStates"].items() if key.startswith(f"{second_id}/")) == [
        "APPROVED",
        "APPROVED",
    ], out["creditStates"]
    assert len(out["creditStates"]) == 4, out["creditStates"]
    # Nothing else in the campaign's stock picture moved between the two approvals.
    assert out["balances"][lane.product_a]["kernelPhysicalQty"] == 2, out["balances"]


def test_a_added_and_a_voided_sale_move_only_their_delta(lane_world) -> None:
    """The second version's pool is the kept sale plus the added one; the voided sale is gone."""
    lane, world = lane_world
    out = added_and_voided_sales(lane)
    assert out["first"]["wholePoolCents"] == 4 * 2_500, out["first"]
    assert out["second"]["wholePoolCents"] == 3 * 2_500, out["second"]
    # The snapshot counts agree while the money moves: the voided sale leaves the frozen
    # picture, the added sale takes its place, and only the delta is in the pool.
    assert out["snapshotSecond"]["sales"] == out["snapshotFirst"]["sales"], (
        out["snapshotFirst"],
        out["snapshotSecond"],
    )
    assert out["snapshotFirst"]["creditCents"] == 4 * 2_500, out["snapshotFirst"]
    assert out["snapshotSecond"]["creditCents"] == 3 * 2_500, out["snapshotSecond"]
    voided = out["voidedSale"]
    sale_rows = [
        row
        for row in world["show_and_sells"].scan()["Items"]
        if row.get("entityType") == "ShowAndSellSale" and row.get("saleId") == voided
    ]
    assert [row["status"] for row in sale_rows] == ["VOIDED"], sale_rows
    assert out["chain"][1]["previousFinalizationId"] == _finalization_id(out["first"])


def test_a_product_that_appears_only_at_the_second_approval_starts_at_zero(lane_world) -> None:
    """A new product's baseline is zero, so its first adjustment is its whole effect."""
    lane, _ = lane_world
    out = new_product_zero_baseline(lane)
    assert out["snapshotFirst"]["returnedProducts"] == [lane.product_a], out["snapshotFirst"]
    assert out["snapshotFirst"]["sales"] == 1 and out["snapshotFirst"]["poolCents"] == 5_000
    assert out["snapshotSecond"]["returnedProducts"] == sorted([lane.product_a, lane.product_b]), out["snapshotSecond"]
    assert out["snapshotSecond"]["sales"] == 2 and out["snapshotSecond"]["poolCents"] == 7_500
    # Product B was received 3, allocated 3, sold 1, returned 2: none of it existed at v1.
    assert out["allocationsSecond"] == {"allocatedQty": 3, "soldQty": 1, "releasedQty": 2}, out["allocationsSecond"]
    assert out["balances"][lane.product_b]["kernelPhysicalQty"] == 2, out["balances"]
    assert out["balances"][lane.product_a]["kernelPhysicalQty"] == 2, out["balances"]


def test_a_reopen_keeps_the_fulfilled_history_and_carries_the_open_obligations(lane_world) -> None:
    """We Owe across versions: nothing is deleted, and the second approval sees both lines."""
    lane, _ = lane_world
    out = reopened_mixed_we_owe(lane)
    assert out["first"]["wholePoolCents"] == 4 * 2_500, out["first"]
    assert out["second"]["wholePoolCents"] == 6 * 2_500, out["second"]
    after_approval = [
        (str(r["originalQty"]), str(r["remainingQty"]), str(r["status"])) for r in out["obligationsAfterFirstApproval"]
    ]
    assert after_approval == [("3", "3", "OPEN")], after_approval
    final = sorted((str(r["originalQty"]), str(r["remainingQty"])) for r in out["obligationsFinal"])
    assert final == [("1", "1"), ("3", "2")], final
    # The reopen deleted nothing: the obligation approved at v1 is the same row, partly
    # fulfilled, still open beside the second sale's line.
    assert len(out["obligationsAfterReopen"]) == 1, out["obligationsAfterReopen"]
    reopened_obligation = out["obligationsAfterReopen"][0]
    carried = next(
        row
        for row in out["obligationsFinal"]
        if str(row[sm.WE_OWE_ID_ATTRIBUTE]) == str(reopened_obligation[sm.WE_OWE_ID_ATTRIBUTE])
    )
    assert str(carried[sm.SALE_ID_ATTRIBUTE]) == out["firstSale"], carried
    assert (str(carried["originalQty"]), str(carried["fulfilledQty"]), str(carried["remainingQty"])) == (
        "3",
        "1",
        "2",
    ), carried
    statuses = sorted(out["creditStates"].values())
    assert statuses == ["APPROVED", "APPROVED", "SUPERSEDED", "SUPERSEDED"], out["creditStates"]


def test_a_return_variance_is_frozen_with_the_reason_and_the_stock_effect(lane_world) -> None:
    """What came back short is explained, and the explanation travels with the version (FIN-04)."""
    lane, _ = lane_world
    out = return_variance(lane)
    assert out["returnReasons"][lane.product_a].startswith("one box was crushed"), out["returnReasons"]
    cash = out["cash"]
    assert cash["discrepancyCents"] == -500, cash
    assert cash["discrepancyExplanation"], cash
    assert cash["calculatedExpectedCents"] == 2_500, cash
    assert out["snapshot"]["returnedProducts"] == [lane.product_a], out["snapshot"]
    assert out["balances"][lane.product_a]["kernelPhysicalQty"] == 2, out["balances"]


def test_the_morning_approval_reduces_the_afternoon_allocation_by_one(lane_world) -> None:
    """Four boxes, two events: earlier-event priority takes the overage from the later one."""
    lane, _ = lane_world
    out = morning_afternoon_reductions(lane)
    warnings = [warning for warning in out["warnings"] if warning["code"] == "AUTOMATIC_ALLOCATION_REDUCTION"]
    assert len(warnings) == 1, out["warnings"]
    assert warnings[0]["productId"] == lane.product_a and warnings[0]["overageQty"] == 1, warnings[0]
    assert out["afternoonAllocation"]["allocatedQty"] == 2, out["afternoonAllocation"]
    assert out["snapshot"]["sales"] == 1 and out["snapshot"]["work"] == 2, out["snapshot"]


# --- the helpers are honest ------------------------------------------------------


def test_a_snapshot_that_lost_a_row_would_not_match_the_stored_picture(lane_world) -> None:
    """The snapshot helper counts stored rows, so a helper change cannot quietly drop a category."""
    lane, world = lane_world
    out = added_and_voided_sales(lane)
    second = _finalization_id(out["second"])
    event_id = out["event"]
    stored_sales = len(fm.finalization_sale_snapshot_rows(event_id, second))
    stored_credits = len(fm.finalization_credit_rows(event_id, second))
    stored_work = len(fm.finalization_work_snapshot_rows(event_id, second))
    assert out["snapshotSecond"] == version_snapshot(event_id, second)
    assert (out["snapshotSecond"]["sales"], out["snapshotSecond"]["credits"], out["snapshotSecond"]["work"]) == (
        stored_sales,
        stored_credits,
        stored_work,
    )
    assert out["snapshotSecond"]["creditCents"] == sum(
        int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in fm.finalization_credit_rows(event_id, second)
    )


def test_cleanup_removes_every_row_the_lane_wrote_and_leaves_another_lane(lane_world) -> None:
    """The sweep is addressed by lane ids: this lane goes entirely, a second lane row-for-row.

    The canary is not exempt. It is a Unit Campaign this lane seeded, and a scenario gives
    it a balance row and an idempotency marker of its own, so a sweep that removed the
    campaign row and left the inventory partition behind would half-delete a scope — the
    next run would read a campaign-less balance and call it inventory.
    """
    lane, world = lane_world
    out = rounding_garage(lane)
    event_id = out["event"]

    dispatch_unit_event(
        unit_operation_event(
            RECORD_RECEIPT_FIELD,
            ADMIN,
            input={
                "unitCampaignId": lane.canary_campaign,
                "productId": lane.product_a,
                "quantity": 2,
                "idempotency": {"idempotencyKey": f"{lane.data_id}-canary-receipt"},
            },
        ),
        None,
    )
    other = FinalizationLane.new("other")
    seed_finalization_lane(world["units"], world["unit_campaigns"], world["catalogs"], lane=other)
    other_out = return_variance(other)

    canary_before = campaign_balances(lane.canary_campaign)
    other_balances_before = campaign_balances(other.lane_campaign)
    assert canary_before and other_balances_before, (canary_before, other_balances_before)

    removed = clean_finalization_lane(
        world["units"],
        world["unit_campaigns"],
        world["catalogs"],
        world["show_and_sells"],
        world["inventory"],
        lane=lane,
    )
    assert removed["eventRows"] > 0 and removed["inventory"] > 0, removed

    assert campaign_balances(lane.lane_campaign) == {}, campaign_balances(lane.lane_campaign)
    assert _scoped_totals(world["unit_campaigns"], lane.lane_campaign) == [], "an approved projection survived its lane"
    assert removed["scopedTotals"] > 0, removed
    assert campaign_balances(lane.canary_campaign) == {}, "the canary's inventory survived its campaign"
    assert _campaign_row(world["unit_campaigns"], lane.canary_campaign) is None
    for campaign_id in (lane.lane_campaign, lane.canary_campaign):
        assert _join_pointer(world["unit_campaigns"], _join_code(campaign_id, lane)) is None, campaign_id

    assert campaign_balances(other.lane_campaign) == other_balances_before, "another lane's rows moved"
    assert _scoped_totals(world["unit_campaigns"], other.lane_campaign), "another lane's credit projection moved"
    assert _stored_event(world["show_and_sells"], other_out["event"])[ssm.STATUS_ATTRIBUTE] == ssm.STATUS_FINALIZED
    assert world["show_and_sells"].get_item(Key=ssm.event_metadata_key(event_id)).get("Item") is None
    for campaign_id in (other.lane_campaign, other.canary_campaign):
        assert _join_pointer(world["unit_campaigns"], _join_code(campaign_id, other)) is not None, campaign_id
    markers = [
        row
        for row in world["show_and_sells"].scan()["Items"]
        if str(row.get("pk", "")).startswith("IDEM#") and lane.data_id in str(row.get("pk", ""))
    ]
    assert markers == [], markers


def test_two_attempts_of_one_scenario_do_not_share_a_join_pointer(lane_world) -> None:
    """Two runs of the same scenario each claim their own pointer; cleaning one leaves the other.

    A join code derived from the ends of the ids repeats whenever the scenario name is
    longer than the tail it samples — which is every scenario in this module — so the second
    attempt's seed overwrites the first attempt's pointer and the lane reads as a code
    collision. Deriving the code from the whole scope keeps attempts apart, and the cleanup
    of one attempt can then be proven against a live second attempt of the same scenario.
    """
    world = lane_world[1]
    first = FinalizationLane.new("rounding-garage")
    second = FinalizationLane.new("rounding-garage")
    seed_finalization_lane(world["units"], world["unit_campaigns"], world["catalogs"], lane=first)
    seed_finalization_lane(world["units"], world["unit_campaigns"], world["catalogs"], lane=second)

    codes = {
        _join_code(campaign_id, lane): (lane, campaign_id)
        for lane in (first, second)
        for campaign_id in (lane.lane_campaign, lane.canary_campaign)
    }
    assert len(codes) == 4, "two attempts of one scenario produced the same join code"
    for code, (lane, campaign_id) in codes.items():
        pointer = _join_pointer(world["unit_campaigns"], code)
        assert pointer is not None, code
        assert pointer["unitCampaignId"] == campaign_id, code

    clean_finalization_lane(
        world["units"],
        world["unit_campaigns"],
        world["catalogs"],
        world["show_and_sells"],
        world["inventory"],
        lane=first,
    )
    for campaign_id in (second.lane_campaign, second.canary_campaign):
        assert _campaign_row(world["unit_campaigns"], campaign_id) is not None, campaign_id
        assert _join_pointer(world["unit_campaigns"], _join_code(campaign_id, second)) is not None, campaign_id


def _campaign_row(unit_campaigns_table: Any, campaign_id: str) -> Any:
    return unit_campaigns_table.get_item(Key={"pk": f"UNIT_CAMPAIGN#{campaign_id}", "sk": "METADATA"}).get("Item")


def _scoped_totals(unit_campaigns_table: Any, campaign_id: str) -> List[Dict[str, Any]]:
    """The ``ScoutCampaignShowAndSellTotal`` rows one Unit Campaign holds (§5.18).

    They live under ``UNIT_CAMPAIGN#<unitCampaignId>#SCOUT_CAMPAIGN#<campaignId>``, a key the
    campaign's own partition does not contain, so a finalized lane leaves them behind unless
    the sweep answers them by name.
    """
    return [
        dict(row)
        for row in unit_campaigns_table.scan()["Items"]
        if str(row.get("pk", "")).startswith(f"UNIT_CAMPAIGN#{campaign_id}#")
        and row.get("entityType") == "ScoutCampaignShowAndSellTotal"
    ]


def _join_pointer(unit_campaigns_table: Any, code: str) -> Any:
    return unit_campaigns_table.get_item(Key={"pk": f"JOIN_CODE#{code}", "sk": "POINTER"}).get("Item")


def _stored_event(show_and_sells_table: Any, event_id: str) -> Dict[str, Any]:
    return dict(show_and_sells_table.get_item(Key=ssm.event_metadata_key(event_id))["Item"])
