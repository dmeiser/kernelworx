from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from src.handlers.participant_data import (
    SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
)
from src.handlers.show_and_sell_operations import (
    UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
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
    campaign_balances,
    campaign_total,
    clean_finalization_lane,
    create_past_event,
    draft_rounding,
    movement_counts,
    receive_stock,
    reopen,
    seed_finalization_lane,
    sell,
)
from tests.unit.show_sell_fixtures import (
    PROFILES,
    account_id,
    dispatch_unit_event,
    seed_show_sell_fixtures,
    unit_operation_event,
)

PAIR = (SCOUT_A, SCOUT_B)
TRIO = (SCOUT_A, SCOUT_B, SCOUT_C)


@pytest.fixture
def credit_world(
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


def _lane(world: Dict[str, Any]) -> FinalizationLane:
    lane = FinalizationLane.new("credit-lifecycle")
    seed_finalization_lane(world["units"], world["unit_campaigns"], world["catalogs"], lane=lane)
    return lane


def _call(field: str, arguments: Dict[str, Any], caller: str = ADMIN) -> Any:
    return dispatch_unit_event(unit_operation_event(field, caller, arguments=arguments), None)


def _ok(payload: Any) -> Dict[str, Any]:
    assert not (isinstance(payload, dict) and payload.get("__isError")), payload
    return payload


def _ended_event(lane: FinalizationLane, world: Dict[str, Any], *, label: str, boxes: int, scouts: List[str]) -> str:
    event_id = create_past_event(lane, label=label)
    receive_stock(lane, product_a=boxes)
    assign(event_id, {lane.product_a: boxes}, lane=lane, label=f"{label}-assign")
    arrange_confirmed_work(
        event_id,
        {scout: 60 for scout in scouts},
        lane=lane,
        label=label,
        show_and_sells_table=world["show_and_sells"],
    )
    sell(event_id, [(lane.product_a, boxes, 0)], lane=lane, label=f"{label}-sale")
    return event_id


def _total_cents(lane: FinalizationLane, scout: str) -> Optional[int]:
    row = campaign_total(lane.lane_campaign, str(PROFILES[scout]["campaignId"]))
    return None if row is None else int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE])


def _total_snapshot(lane: FinalizationLane, scouts: List[str]) -> Dict[str, Any]:
    snapshot: Dict[str, Any] = {}
    for scout in scouts:
        row = campaign_total(lane.lane_campaign, str(PROFILES[scout]["campaignId"]))
        snapshot[scout] = (
            None if row is None else (int(row[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]), int(row[fm.VERSION_ATTRIBUTE]))
        )
    return snapshot


def _reconcile(lane: FinalizationLane, scout: str) -> None:
    total = campaign_total(lane.lane_campaign, str(PROFILES[scout]["campaignId"]))
    assert total is not None, f"{scout} has no scoped total row to reconcile"
    rows = [
        row
        for row in fm.campaign_credit_rows(str(PROFILES[scout]["campaignId"]))
        if str(row[fm.UNIT_CAMPAIGN_ID_ATTRIBUTE]) == lane.lane_campaign
    ]
    fm.reconcile_total_with_credits(total, rows)


def _pending_shares(lane: FinalizationLane, scout: str) -> Dict[str, int]:
    page = _ok(
        _call(
            SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
            {"campaignId": str(PROFILES[scout]["campaignId"]), "unitCampaignId": lane.lane_campaign},
        )
    )
    return {str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row["pendingAmountCents"]) for row in page["items"]}


def _approved_rows(lane: FinalizationLane) -> List[Dict[str, Any]]:
    page = _ok(
        _call(UNIT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, {"unitCampaignId": lane.lane_campaign, "status": "APPROVED"})
    )
    return list(page["items"])


def _stored_credit_states(event_id: str) -> Dict[str, str]:
    states: Dict[str, str] = {}
    for version in fm.finalization_rows(event_id):
        finalization_id = str(version[fm.FINALIZATION_ID_ATTRIBUTE])
        for row in fm.finalization_credit_rows(event_id, finalization_id):
            states[f"v{version[fm.VERSION_NUMBER_ATTRIBUTE]}/{row[fm.PROFILE_ID_ATTRIBUTE]}"] = str(
                row[fm.STATUS_ATTRIBUTE]
            )
    return states


def test_a_second_pending_event_leaves_the_approved_total_exactly_where_it_was(
    credit_world: Dict[str, Any],
) -> None:
    lane = _lane(credit_world)
    approved_event = _ended_event(lane, credit_world, label="approved", boxes=4, scouts=list(PAIR))
    answer = approve(
        approved_event,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10_000,
        label="approved-approve",
    )
    assert int(answer["finalization"]["wholePoolCents"]) == 10_000
    settled = _total_snapshot(lane, list(PAIR))
    assert [settled[scout] for scout in PAIR] == [(5_000, 1), (5_000, 1)], settled

    pending_event = _ended_event(lane, credit_world, label="pending", boxes=2, scouts=list(PAIR))
    preview = _ok(_call("showAndSellFinalizationPreview", {"showAndSellId": pending_event}))
    assert preview["wholePoolCents"] == 5_000, preview
    assert {int(row["amountCents"]) for row in preview["baseAllocations"]} == {2_500}, preview
    for scout in PAIR:
        assert _pending_shares(lane, scout)[str(PROFILES[scout]["profileId"])] == 2_500

    assert _total_snapshot(lane, list(PAIR)) == settled, _total_snapshot(lane, list(PAIR))
    assert [(row["showAndSellId"], row["amountCents"]) for row in _approved_rows(lane)] == [
        (approved_event, 5_000),
        (approved_event, 5_000),
    ]
    for scout in PAIR:
        _reconcile(lane, scout)


def test_two_finalized_events_move_one_scout_s_total_by_their_sum_once_each(
    credit_world: Dict[str, Any],
) -> None:
    lane = _lane(credit_world)
    first = _ended_event(lane, credit_world, label="first", boxes=4, scouts=list(PAIR))
    approve(
        first,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10_000,
        label="first-approve",
    )
    second = _ended_event(lane, credit_world, label="second", boxes=2, scouts=list(PAIR))
    approve(
        second,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=5_000,
        label="second-approve",
    )

    assert [(_total_cents(lane, scout),) for scout in PAIR] == [(7_500,), (7_500,)]
    assert _total_snapshot(lane, list(PAIR)) == {SCOUT_A: (7_500, 2), SCOUT_B: (7_500, 2)}
    approved = _approved_rows(lane)
    assert len(approved) == 4, approved
    assert sum(int(row["amountCents"]) for row in approved) == 15_000, approved
    for scout in PAIR:
        _reconcile(lane, scout)


def test_a_reopen_gives_the_scoped_total_back_in_full_and_suspends_every_row_of_that_version(
    credit_world: Dict[str, Any],
) -> None:
    lane = _lane(credit_world)
    event_id = _ended_event(lane, credit_world, label="suspend", boxes=4, scouts=list(PAIR))
    approved = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10_000,
        label="suspend-approve",
    )
    finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    movements = movement_counts(credit_world["inventory"], lane.lane_campaign)
    balances = campaign_balances(lane.lane_campaign)
    assert [(_total_cents(lane, scout),) for scout in PAIR] == [(5_000,), (5_000,)]

    reopened = reopen(event_id, lane=lane, label="suspend-reopen", reason="a box came back after the approval")
    assert reopened["finalization"][fm.STATUS_ATTRIBUTE] == fm.FINALIZATION_STATUS_SUSPENDED

    assert [(_total_cents(lane, scout),) for scout in PAIR] == [(0,), (0,)]
    assert _total_snapshot(lane, list(PAIR)) == {SCOUT_A: (0, 2), SCOUT_B: (0, 2)}
    assert _stored_credit_states(event_id) == {
        f"v1/{PROFILES[scout]['profileId']}": fm.ALLOCATION_STATUS_SUSPENDED for scout in PAIR
    }
    assert _approved_rows(lane) == []

    event_row = ssm.load_show_and_sell_or_not_found(event_id)
    assert ssm.derive_event_status(event_row) == ssm.STATUS_REOPENED
    assert ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE not in event_row, event_row
    assert str(event_row[ssm.LATEST_FINALIZATION_ID_ATTRIBUTE]) == finalization_id, event_row

    for scout in PAIR:
        assert _pending_shares(lane, scout)[str(PROFILES[scout]["profileId"])] == 5_000
        _reconcile(lane, scout)

    assert movement_counts(credit_world["inventory"], lane.lane_campaign) == movements
    assert campaign_balances(lane.lane_campaign) == balances


def test_the_reopen_moves_the_odd_cent_and_the_new_version_is_the_only_credit(
    credit_world: Dict[str, Any],
) -> None:
    lane = _lane(credit_world)
    event_id = _ended_event(lane, credit_world, label="garage", boxes=4, scouts=list(TRIO))
    draft_rounding(event_id, {SCOUT_B: 1}, lane=lane, label="garage-draft-one")
    first = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10_000,
        rounding=[(SCOUT_B, 1)],
        label="garage-approve-one",
    )
    assert int(first["finalization"][fm.VERSION_NUMBER_ATTRIBUTE]) == 1
    assert [(_total_cents(lane, scout),) for scout in TRIO] == [(3_333,), (3_334,), (3_333,)]

    reopen(event_id, lane=lane, label="garage-reopen")
    assert [(_total_cents(lane, scout),) for scout in TRIO] == [(0,), (0,), (0,)]

    draft_rounding(event_id, {SCOUT_A: 1}, lane=lane, label="garage-draft-two")
    second = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10_000,
        rounding=[(SCOUT_A, 1)],
        label="garage-approve-two",
    )
    assert int(second["finalization"][fm.VERSION_NUMBER_ATTRIBUTE]) == 2

    assert [(_total_cents(lane, scout),) for scout in TRIO] == [(3_334,), (3_333,), (3_333,)]
    assert sum(_total_cents(lane, scout) or 0 for scout in TRIO) == 10_000
    for scout in TRIO:
        _reconcile(lane, scout)

    assert _stored_credit_states(event_id) == {
        **{f"v1/{PROFILES[scout]['profileId']}": fm.ALLOCATION_STATUS_SUPERSEDED for scout in TRIO},
        **{f"v2/{PROFILES[scout]['profileId']}": fm.ALLOCATION_STATUS_APPROVED for scout in TRIO},
    }

    versions = sorted(fm.finalization_rows(event_id), key=lambda row: int(row[fm.VERSION_NUMBER_ATTRIBUTE]))
    assert [(int(v[fm.VERSION_NUMBER_ATTRIBUTE]), str(v[fm.STATUS_ATTRIBUTE])) for v in versions] == [
        (1, fm.FINALIZATION_STATUS_SUPERSEDED),
        (2, fm.FINALIZATION_STATUS_APPROVED),
    ]
    for version in versions:
        assert str(version[fm.APPROVED_BY_ATTRIBUTE]) == account_id(ADMIN), version
        assert str(version[fm.APPROVED_AT_ATTRIBUTE])
    assert str(versions[1][fm.PREVIOUS_FINALIZATION_ID_ATTRIBUTE]) == str(versions[0][fm.FINALIZATION_ID_ATTRIBUTE]), (
        versions[1]
    )

    def rounding_by_scout(version: Dict[str, Any]) -> Dict[str, int]:
        return {
            str(row[fm.PROFILE_ID_ATTRIBUTE]): int(row[fm.ROUNDING_CREDIT_CENTS_ATTRIBUTE])
            for row in fm.finalization_credit_rows(event_id, str(version[fm.FINALIZATION_ID_ATTRIBUTE]))
        }

    assert rounding_by_scout(versions[0])[str(PROFILES[SCOUT_B]["profileId"])] == 1
    assert rounding_by_scout(versions[0])[str(PROFILES[SCOUT_A]["profileId"])] == 0
    assert rounding_by_scout(versions[1])[str(PROFILES[SCOUT_A]["profileId"])] == 1
    assert rounding_by_scout(versions[1])[str(PROFILES[SCOUT_B]["profileId"])] == 0


def test_a_finalized_event_answers_no_pending_picture_at_all(credit_world: Dict[str, Any]) -> None:
    lane = _lane(credit_world)
    event_id = _ended_event(lane, credit_world, label="finalized", boxes=4, scouts=list(PAIR))
    approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10_000,
        label="finalized-approve",
    )

    refused = _call("showAndSellFinalizationPreview", {"showAndSellId": event_id})
    assert isinstance(refused, dict) and refused.get("__isError"), refused
    for scout in PAIR:
        assert _pending_shares(lane, scout) == {}
    assert [(_total_cents(lane, scout),) for scout in PAIR] == [(5_000,), (5_000,)]


def test_a_lane_of_credit_lifecycle_cleans_up_without_touching_another_lane(
    credit_world: Dict[str, Any],
) -> None:
    lane = _lane(credit_world)
    other = FinalizationLane.new("credit-lifecycle")
    seed_finalization_lane(credit_world["units"], credit_world["unit_campaigns"], credit_world["catalogs"], lane=other)
    receive_stock(other, product_a=3)

    event_id = _ended_event(lane, credit_world, label="sweep", boxes=4, scouts=list(PAIR))
    approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10_000,
        label="sweep-approve",
    )
    reopen(event_id, lane=lane, label="sweep-reopen")
    approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 0)],
        actual_cash_cents=10_000,
        label="sweep-approve-two",
    )
    assert _approved_rows(lane)

    clean_finalization_lane(
        credit_world["units"],
        credit_world["unit_campaigns"],
        credit_world["catalogs"],
        credit_world["show_and_sells"],
        credit_world["inventory"],
        lane=lane,
    )

    assert campaign_total(lane.lane_campaign, str(PROFILES[SCOUT_A]["campaignId"])) is None
    assert fm.finalization_rows(event_id) == []
    assert fm.unit_campaign_credit_rows(lane.lane_campaign) == []
    assert campaign_balances(other.lane_campaign)[other.product_a]["kernelPhysicalQty"] == 3
    assert fm.unit_campaign_credit_rows(other.lane_campaign) == []
