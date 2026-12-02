"""Wave 6.5 (§5.5.5) — the races finalization has to lose whole.

Stage 4 proved the shape of a lost race for sales (§4.6.4): two requests read one state, the
winner's ``TransactWriteItems`` lands, and the loser's version pins are already false, so
DynamoDB cancels its sale row, stock, movement and idempotency marker together. This module
runs the same measurement on the money-out transaction, which is a much larger plan — the
pair that matters is not "did the loser fail" but "did it fail *everywhere at once*", because
an approval writes snapshots, credits, totals, return lines, stock movements and a later
event's row in one commit.

The pairs §5.5.5 names, each with the pin that actually catches it:

- **an approval against a concurrent sale** — the sale bumps the event row, so three pins fail
  at once (allocation, balance, event) and the frozen version never publishes;
- **an approval against a confirmed minute** — the new work row is a row the approval never
  read, so the event row is the only guard, and it is enough (§8.7: every source mutation
  increments the event version). Convergence is measured in money: the re-read approval splits
  three ways, not two;
- **an approval against a stock receipt** — a receipt does NOT touch the event row, so this is
  the pair the event pin cannot catch; the balance version is what cancels it;
- **an approval against a later event's allocation** — the automatic reduction is computed
  against the allocation the approval read; a change there cancels the reduction with it, and
  the re-read reduces the allocation that actually exists;
- **two reopens staged from one read** — the credit suspends and the campaign total advances
  exactly once, and the event keeps one finalization row with its approved pointer cleared;
- **identical and changed retries after a race** — the winner replays from its marker, a changed
  body is refused by fingerprint, and the loser's key re-runs instead of replaying nothing.

After every race the same four counts are taken: one approved version, no orphan
snapshot/credit/total rows, the ledger holding exactly the winner's movements, and no marker for
the cancelled attempt.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import pytest

from src.handlers.unit_operations import handle_unit_operation
from src.utils import inventory_models as inv
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from src.utils import show_and_sell_sale_models as sm
from src.utils.dynamodb import tables
from tests.unit.show_sell_fixtures import (
    PROFILES,
    account_id,
    seed_show_sell_fixtures,
    unit_operation_event,
)
from tests.unit.show_sell_stage5_fixtures import (
    SCOUT_A,
    SCOUT_B,
    SCOUT_C,
    FinalizationLane,
    allocation_of,
    approve,
    arrange_confirmed_work,
    assign,
    balance_row,
    campaign_balances,
    campaign_total,
    create_past_event,
    credit_states,
    event_version,
    expected_cash,
    ledger,
    receive_stock,
    reconcile_ledger,
    return_line_numbers,
    seed_finalization_lane,
    sell,
)
from tests.unit.test_stage4_race_matrix import (
    OneReadTwoPlans,
    _cancel_codes,
    _failed_rows,
    _one_lost_race,
)

#: The scout whose campaign the lane's credit total is written under.
SCOUT_CAMPAIGN = str(PROFILES[SCOUT_A]["campaignId"])


@pytest.fixture
def race_world(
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


# --- Turns and readers -------------------------------------------------------------


def _turn(field: str, mutation: Dict[str, Any], caller: str = "Avery") -> Any:
    """One raw resolver turn: no assertions, because a refused turn is the result here."""
    return handle_unit_operation(unit_operation_event(field, caller, input=mutation), None)


def _lane(race_world: Dict[str, Any], label: str) -> FinalizationLane:
    lane = FinalizationLane.new(label)
    seed_finalization_lane(race_world["units"], race_world["unit_campaigns"], race_world["catalogs"], lane=lane)
    return lane


def _finalize_turn(
    lane: FinalizationLane,
    event_id: str,
    *,
    actual_qty: int,
    cash_cents: int,
    key: str,
    expected_version: int,
    rounding: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """The ``finalizeShowAndSell`` mutation, built to a pinned version.

    The pinned version is the point: a race is two turns built from one read, and re-sending a
    loser verbatim — same key, same pinned version — is what distinguishes a re-run from a
    replay.
    """
    return {
        "showAndSellId": event_id,
        "returns": [{"productId": lane.product_a, "actualQty": actual_qty}],
        "cash": {"actualCashCents": cash_cents},
        "roundingAssignments": [
            {"profileId": str(PROFILES[scout]["profileId"]), "cents": cents}
            for scout, cents in (rounding or {}).items()
        ],
        "version": {"expectedVersion": expected_version},
        "idempotency": {"idempotencyKey": lane.key(key)},
    }


def _sale_turn(
    lane: FinalizationLane, event_id: str, *, key: str, expected_version: int, quantity: int = 1
) -> Dict[str, Any]:
    return {
        "showAndSellId": event_id,
        "saleAt": lane.moment(-70),
        "lineItems": [{"productId": lane.product_a, "immediateQty": quantity, "weOweQty": 0}],
        "paymentMethodCode": "CASH",
        "version": {"expectedVersion": expected_version},
        "idempotency": {"idempotencyKey": lane.key(key)},
    }


def _preview(event_id: str, caller: str = "Avery") -> Any:
    """The read side of finalization, answered as it came back.

    A preview is what a browser builds an approval screen from, so "what may a reader see while
    a version is approved, and what may it see once the reopen lands" is a race-visible fact.
    """
    return handle_unit_operation(
        unit_operation_event("showAndSellFinalizationPreview", caller, arguments={"showAndSellId": event_id}), None
    )


def _markers(race_world: Dict[str, Any], operation: str) -> List[Dict[str, Any]]:
    """This operation's idempotency markers in the lane's event table.

    Filtered by operation because the winner and the seeding turns leave their own markers
    behind; counting all of them would charge a race for rows it did not stage.
    """
    rows = race_world["show_and_sells"].scan()["Items"]
    return sorted(
        (row for row in rows if str(row.get("pk", "")).startswith("IDEM#") and f"#{operation}#" in str(row["pk"])),
        key=lambda row: str(row["sk"]),
    )


def _event_state(event_id: str) -> Dict[str, Any]:
    row = ssm.load_show_and_sell_or_not_found(event_id)
    return {
        "status": str(row[ssm.STATUS_ATTRIBUTE]),
        "version": int(row[ssm.VERSION_ATTRIBUTE]),
        "approvedFinalizationId": str(row.get(ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE) or ""),
        "latestFinalizationId": str(row.get(ssm.LATEST_FINALIZATION_ID_ATTRIBUTE) or ""),
    }


def _credit_rows(event_id: str) -> List[Dict[str, Any]]:
    approved = _event_state(event_id)["approvedFinalizationId"]
    assert approved, "the event has no approved version to read credits from"
    return fm.finalization_credit_rows(event_id, approved)


def _sold_lane(
    race_world: Dict[str, Any], label: str, *, boxes: int, scouts: Dict[str, int], assigned: int = 4
) -> tuple[str, FinalizationLane]:
    """One ended event with stock assigned, ``boxes`` sold for cash, and work confirmed."""
    lane = _lane(race_world, label)
    event_id = create_past_event(lane, label=label)
    arrange_confirmed_work(event_id, scouts, lane=lane, label=label)
    receive_stock(lane, product_a=assigned)
    assign(event_id, {lane.product_a: assigned}, lane=lane, label=f"{label}-assign")
    sell(event_id, [(lane.product_a, boxes, 0)], lane=lane, label=f"{label}-sale")
    return event_id, lane


# --- An approval against a concurrent sale -----------------------------------------


def test_a_sale_between_the_read_and_the_commit_cancels_the_approval_everywhere_at_once(
    race_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The desk sells while the Kernel approves: no snapshot, credit, total or stock row lands.

    The approval's plan froze a two-box pool, and the sale that won makes that picture wrong.
    Three pins fail together — the allocation it was releasing, the balance it was moving, and
    the event row it was publishing — which is what "no partial state" means at the wire: the
    loser left no marker either, so re-sending its own request verbatim re-runs into the same
    stale-version refusal instead of replaying an approval that never happened.
    """
    event_id, lane = _sold_lane(race_world, "race-sale", boxes=1, scouts={SCOUT_A: 60, SCOUT_B: 60})
    read_version = event_version(event_id)
    cash = expected_cash(event_id)
    before = ledger(race_world["inventory"], lane.lane_campaign)

    harness = OneReadTwoPlans(monkeypatch)
    approval = harness.stage(
        lambda: _turn(
            "finalizeShowAndSell",
            _finalize_turn(lane, event_id, actual_qty=3, cash_cents=cash, key="fin", expected_version=read_version),
        )
    )
    sale = harness.stage(
        lambda: _turn(
            "createShowAndSellSale", _sale_turn(lane, event_id, key="second-sale", expected_version=read_version)
        )
    )
    loser = _one_lost_race(harness.race([sale, approval]))

    assert _failed_rows(approval, loser["reasons"]) == [
        ssm.event_allocation_key(lane.lane_campaign, lane.product_a, event_id)["sk"],
        inv.balance_key(lane.lane_campaign, lane.product_a)["sk"],
        ssm.event_metadata_key(event_id)["sk"],
    ], _cancel_codes(loser["reasons"])

    assert fm.finalization_rows(event_id) == [], "a cancelled approval published no frozen version"
    assert _markers(race_world, "finalizeShowAndSell") == [], "the marker rode in the transaction, so the key is free"
    assert _event_state(event_id) == {
        "status": ssm.STATUS_SCHEDULED,
        "version": read_version + 1,
        "approvedFinalizationId": "",
        "latestFinalizationId": "",
    }, _event_state(event_id)
    assert ledger(race_world["inventory"], lane.lane_campaign) == before + [
        ("EVENT_IMMEDIATE_SALE", "popcorn-a", -1, -1, 0)
    ], ledger(race_world["inventory"], lane.lane_campaign)
    assert balance_row(race_world["inventory"], lane.lane_campaign, lane.product_a) == {
        "physical": 2,
        "possession": 0,
        "council": 0,
        "version": 4,
    }
    assert allocation_of(event_id, lane.product_a) == {"allocatedQty": 4, "soldQty": 2, "releasedQty": 0}

    refused = _turn(
        "finalizeShowAndSell",
        _finalize_turn(lane, event_id, actual_qty=3, cash_cents=cash, key="fin", expected_version=read_version),
    )
    assert isinstance(refused, dict) and refused.get("__isError") and refused["errorCode"] == "CONFLICT", refused
    assert "The event changed since you read it" in refused["message"], refused
    assert fm.finalization_rows(event_id) == []

    published = _turn(
        "finalizeShowAndSell",
        _finalize_turn(
            lane,
            event_id,
            actual_qty=2,
            cash_cents=expected_cash(event_id),
            key="fin-reread",
            expected_version=event_version(event_id),
        ),
    )
    assert isinstance(published, dict) and not published.get("__isError"), published
    finalization = published["finalization"]
    assert return_line_numbers(event_id, finalization) == {"popcorn-a": (4, 2, 2, 0, -2)}
    assert sum(int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in _credit_rows(event_id)) == 5000
    assert [_event_state(event_id)["approvedFinalizationId"]] == [str(finalization[fm.FINALIZATION_ID_ATTRIBUTE])]
    assert ledger(race_world["inventory"], lane.lane_campaign) == before + [
        ("EVENT_IMMEDIATE_SALE", "popcorn-a", -1, -1, 0),
        ("EVENT_RELEASE", "popcorn-a", 0, -2, 0),
    ]
    reconcile_ledger(race_world["inventory"], lane.lane_campaign)


def test_an_approval_that_committed_first_refuses_the_sale_staged_before_it(
    race_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other order of the same pair: the frozen version stands and the late sale is refused.

    The sale's own pins are what stop it — the allocation it meant to charge is no longer
    ``OPEN``, the balance moved, and the event row published a version it never read — so the
    version the Kernel approved keeps exactly the sales it froze, and the money-out books never
    disagree with the browser's report.
    """
    event_id, lane = _sold_lane(race_world, "race-sale2", boxes=1, scouts={SCOUT_A: 60, SCOUT_B: 60})
    read_version = event_version(event_id)
    cash = expected_cash(event_id)
    before = ledger(race_world["inventory"], lane.lane_campaign)

    harness = OneReadTwoPlans(monkeypatch)
    approval = harness.stage(
        lambda: _turn(
            "finalizeShowAndSell",
            _finalize_turn(lane, event_id, actual_qty=3, cash_cents=cash, key="fin", expected_version=read_version),
        )
    )
    sale = harness.stage(
        lambda: _turn(
            "createShowAndSellSale", _sale_turn(lane, event_id, key="late-sale", expected_version=read_version)
        )
    )
    loser = _one_lost_race(harness.race([approval, sale]))

    assert _failed_rows(sale, loser["reasons"]) == [
        inv.balance_key(lane.lane_campaign, lane.product_a)["sk"],
        ssm.event_allocation_key(lane.lane_campaign, lane.product_a, event_id)["sk"],
        ssm.event_metadata_key(event_id)["sk"],
    ], _cancel_codes(loser["reasons"])

    state = _event_state(event_id)
    assert state["status"] == ssm.STATUS_FINALIZED, state
    assert len(fm.finalization_rows(event_id)) == 1, fm.finalization_rows(event_id)
    assert state["approvedFinalizationId"] == state["latestFinalizationId"] != ""
    assert [str(row[sm.SALE_ID_ATTRIBUTE]) for row in sm.event_sale_rows(event_id)] == [
        str(row[sm.SALE_ID_ATTRIBUTE])
        for row in fm.finalization_sale_snapshot_rows(event_id, state["approvedFinalizationId"])
    ], "the frozen version holds exactly the sales it read — the refused one is in neither list"
    assert ledger(race_world["inventory"], lane.lane_campaign) == before + [("EVENT_RELEASE", "popcorn-a", 0, -3, 0)], (
        ledger(race_world["inventory"], lane.lane_campaign)
    )
    assert sum(int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in _credit_rows(event_id)) == 2500
    reconcile_ledger(race_world["inventory"], lane.lane_campaign)


# --- An approval against a confirmed minute ---------------------------------------


def test_a_minute_confirmed_between_the_read_and_the_commit_is_never_left_out_of_the_frozen_pool(
    race_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Scout's minute lands while the pool is being frozen: the event row is the guard, and the split re-converges.

    The confirmation writes a work row the approval never read, so no per-row condition could
    have caught it — the pin is on the event version, which every source mutation increments
    (§8.7). The proof is in the money: the cancelled approval would have split ``$75.00`` two
    ways, and the approval that re-reads splits it three ways.
    """
    event_id, lane = _sold_lane(race_world, "race-work", boxes=3, scouts={SCOUT_A: 60, SCOUT_B: 60})
    read_version = event_version(event_id)
    cash = expected_cash(event_id)
    assert cash == 7500, cash

    event_row = ssm.load_show_and_sell_or_not_found(event_id)
    race_world["show_and_sells"].put_item(
        Item=ssm.build_show_and_sell_signup_item(
            event=event_row,
            slot_id=lane.slot_id("race-work"),
            profile_id=str(PROFILES[SCOUT_C]["profileId"]),
            campaign_id=str(PROFILES[SCOUT_C]["campaignId"]),
            signed_up_by_account_id=account_id("Avery"),
            now_iso=lane.moment(-170),
        )
    )

    harness = OneReadTwoPlans(monkeypatch)
    approval = harness.stage(
        lambda: _turn(
            "finalizeShowAndSell",
            _finalize_turn(lane, event_id, actual_qty=1, cash_cents=cash, key="fin", expected_version=read_version),
        )
    )
    confirmation = harness.stage(
        lambda: _turn(
            "confirmShowAndSellWork",
            {
                "showAndSellId": event_id,
                "work": [
                    {
                        "slotId": lane.slot_id("race-work"),
                        "profileId": str(PROFILES[SCOUT_C]["profileId"]),
                        "actualMinutes": 60,
                    }
                ],
                "version": {"expectedVersion": read_version},
                "idempotency": {"idempotencyKey": lane.key("work-c")},
            },
        )
    )
    loser = _one_lost_race(harness.race([confirmation, approval]))

    # The only row the approval was refused on is the event's own metadata row.
    assert _failed_rows(approval, loser["reasons"]) == [ssm.event_metadata_key(event_id)["sk"]], _cancel_codes(
        loser["reasons"]
    )
    assert fm.finalization_rows(event_id) == []
    assert _markers(race_world, "finalizeShowAndSell") == []
    assert credit_states(event_id) == {}
    assert campaign_total(lane.lane_campaign, SCOUT_CAMPAIGN) is None, "no credit total published"

    published = _turn(
        "finalizeShowAndSell",
        _finalize_turn(
            lane,
            event_id,
            actual_qty=1,
            cash_cents=expected_cash(event_id),
            key="fin-reread",
            expected_version=event_version(event_id),
        ),
    )
    assert isinstance(published, dict) and not published.get("__isError"), published
    credits = _credit_rows(event_id)
    assert len(credits) == 3, [(str(row[fm.PROFILE_ID_ATTRIBUTE]), row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in credits]
    assert sorted(int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in credits) == [2500, 2500, 2500]
    assert sum(int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in credits) == 7500
    reconcile_ledger(race_world["inventory"], lane.lane_campaign)


# --- An approval against a stock write -------------------------------------------


def test_a_stock_receipt_between_the_read_and_the_commit_cancels_on_the_balance_row(
    race_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pair the event row cannot catch: a receipt never touches the event version.

    The event is at the exact version the approval read — so the only thing that could stop the
    approval from freezing a stock picture that had already moved is the balance row's own
    version, and it does. The receipt lands; the approval lands nowhere.
    """
    lane = _lane(race_world, "race-stock")
    event_id = create_past_event(lane, label="stock")
    arrange_confirmed_work(event_id, {SCOUT_A: 60}, lane=lane, label="stock")
    receive_stock(lane, product_a=4)
    assign(event_id, {lane.product_a: 3}, lane=lane, label="stock-assign")
    sell(event_id, [(lane.product_a, 1, 0)], lane=lane, label="stock-sale")
    read_version = event_version(event_id)
    before = ledger(race_world["inventory"], lane.lane_campaign)

    harness = OneReadTwoPlans(monkeypatch)
    approval = harness.stage(
        lambda: _turn(
            "finalizeShowAndSell",
            _finalize_turn(
                lane,
                event_id,
                actual_qty=2,
                cash_cents=expected_cash(event_id),
                key="fin",
                expected_version=read_version,
            ),
        )
    )
    receipt = harness.stage(
        lambda: _turn(
            "recordInventoryReceipt",
            {
                "unitCampaignId": lane.lane_campaign,
                "productId": lane.product_a,
                "quantity": 2,
                "idempotency": {"idempotencyKey": lane.key("receipt")},
            },
        )
    )
    loser = _one_lost_race(harness.race([receipt, approval]))

    assert _failed_rows(approval, loser["reasons"]) == [inv.balance_key(lane.lane_campaign, lane.product_a)["sk"]], (
        _cancel_codes(loser["reasons"])
    )
    assert event_version(event_id) == read_version, (
        "the receipt never moved the event row: the event pin could not have caught this"
    )
    assert fm.finalization_rows(event_id) == []
    assert _markers(race_world, "finalizeShowAndSell") == []
    assert ledger(race_world["inventory"], lane.lane_campaign) == before + [("RECEIPT", "popcorn-a", 2, 0, 0)]
    assert balance_row(race_world["inventory"], lane.lane_campaign, lane.product_a)["physical"] == 5
    reconcile_ledger(race_world["inventory"], lane.lane_campaign)

    published = _turn(
        "finalizeShowAndSell",
        _finalize_turn(
            lane,
            event_id,
            actual_qty=2,
            cash_cents=expected_cash(event_id),
            key="fin-reread",
            expected_version=event_version(event_id),
        ),
    )
    assert isinstance(published, dict) and not published.get("__isError"), published
    assert return_line_numbers(event_id, published["finalization"]) == {"popcorn-a": (3, 2, 2, 0, -1)}


# --- An approval against a later event's allocation ------------------------------


def test_a_later_events_allocation_moving_mid_flight_cancels_the_reduction_with_it(
    race_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reduction is computed from the allocation the approval read; if that moved, it goes too.

    Approving Morning reduces Afternoon's claim by earlier-event priority, which writes into
    another event's rows. A change to that allocation between the read and the commit is the
    one race where the approval's own event row says nothing has changed — so the later event's
    allocation and metadata rows keep their own pins, and the re-read reduces the allocation
    that actually exists rather than the one it remembered.
    """
    lane = _lane(race_world, "race-later")
    morning = create_past_event(lane, label="morning", start_step=-300, end_step=-240)
    afternoon = create_past_event(lane, label="afternoon", start_step=-120, end_step=-60)
    receive_stock(lane, product_a=4)
    assign(morning, {lane.product_a: 3}, lane=lane, label="morning-assign")
    assign(afternoon, {lane.product_a: 3}, lane=lane, label="afternoon-assign")
    arrange_confirmed_work(morning, {SCOUT_A: 60}, lane=lane, label="morning", start_step=-300, end_step=-240)
    sell(morning, [(lane.product_a, 2, 0)], lane=lane, label="morning-sale", sale_at_step=-250)
    before = ledger(race_world["inventory"], lane.lane_campaign)

    harness = OneReadTwoPlans(monkeypatch)
    approval = harness.stage(
        lambda: _turn(
            "finalizeShowAndSell",
            _finalize_turn(
                lane,
                morning,
                actual_qty=1,
                cash_cents=expected_cash(morning),
                key="fin",
                expected_version=event_version(morning),
            ),
        )
    )
    later_change = harness.stage(
        lambda: _turn(
            "assignShowAndSellInventory",
            {
                "showAndSellId": afternoon,
                "items": [{"productId": lane.product_a, "quantity": 2}],
                "version": {"expectedVersion": event_version(afternoon)},
                "idempotency": {"idempotencyKey": lane.key("afternoon-down")},
            },
        )
    )
    loser = _one_lost_race(harness.race([later_change, approval]))

    failed = _failed_rows(approval, loser["reasons"])
    assert ssm.event_allocation_key(lane.lane_campaign, lane.product_a, afternoon)["sk"] in failed, failed
    assert inv.balance_key(lane.lane_campaign, lane.product_a)["sk"] in failed, failed

    assert fm.finalization_rows(morning) == []
    assert _markers(race_world, "finalizeShowAndSell") == []
    assert [row for row in ledger(race_world["inventory"], lane.lane_campaign) if row[0] == inv.EVENT_AUTO_REDUCE] == []
    assert _event_state(afternoon)["status"] != ssm.STATUS_FINALIZED
    assert allocation_of(afternoon, lane.product_a) == {"allocatedQty": 2, "soldQty": 0, "releasedQty": 0}
    after_race = ledger(race_world["inventory"], lane.lane_campaign)
    assert [row for row in after_race if row not in before] == [("EVENT_MANUAL_REDUCE", "popcorn-a", 0, -1, 0)], (
        after_race
    )

    published = _turn(
        "finalizeShowAndSell",
        _finalize_turn(
            lane,
            morning,
            actual_qty=1,
            cash_cents=expected_cash(morning),
            key="fin-reread",
            expected_version=event_version(morning),
        ),
    )
    assert isinstance(published, dict) and not published.get("__isError"), published
    assert allocation_of(afternoon, lane.product_a) == {"allocatedQty": 2, "soldQty": 0, "releasedQty": 0}, (
        "the reduction was recomputed against the allocation that won — the later event now fits the stock"
    )
    added = [row for row in ledger(race_world["inventory"], lane.lane_campaign) if row not in after_race]
    assert added == [("EVENT_RELEASE", "popcorn-a", 0, -1, 0)], added
    assert [
        row for row in ledger(race_world["inventory"], lane.lane_campaign) if row[0] == inv.EVENT_AUTO_REDUCE
    ] == [], "the overage the approval had planned to reduce no longer exists, and neither does its row"
    reconcile_ledger(race_world["inventory"], lane.lane_campaign)


# --- A reopen against another reopen, and against the reads around it -----------


def test_two_reopens_staged_from_one_read_suspend_the_credit_and_the_total_exactly_once(
    race_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both Kernels press Reopen on the same screen: one wins, the credit suspends once.

    A reopen rewrites the frozen version's status, its credit rows and the campaign total in one
    transaction, so a second reopen built from the same read must not suspend one credit twice
    or advance the total's version twice. It cannot: the loser is cancelled on every row it read
    — the finalization row, the credit row, the total row and the event row — and afterwards the
    event holds one finalization row, ``SUSPENDED``, with its approved pointer cleared and its
    history pointer kept. There is no second approved version to find.

    ``reopen versus reads`` is the same fact from the browser's side: while the version is
    approved the preview refuses to compute a new answer ("read the finalization itself, or
    reopen"), and once the reopen commits that same read answers with the pending picture. A
    reader is never handed a mix of the two states.
    """
    event_id, lane = _sold_lane(race_world, "race-reopen", boxes=2, scouts={SCOUT_A: 60})
    approved = approve(
        event_id, lane=lane, returns=[(lane.product_a, 2)], actual_cash_cents=expected_cash(event_id), label="ap"
    )
    finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    read_version = event_version(event_id)
    ledger_after_approval = ledger(race_world["inventory"], lane.lane_campaign)
    assert int(campaign_total(lane.lane_campaign, SCOUT_CAMPAIGN)[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) == 5000

    blocked = _preview(event_id)
    assert isinstance(blocked, dict) and blocked.get("__isError"), blocked
    assert "or reopen the event to revise it" in blocked["message"], blocked

    def _reopen(key: str) -> Dict[str, Any]:
        return {
            "showAndSellId": event_id,
            "reason": "a box came back after the approval",
            "version": {"expectedVersion": read_version},
            "idempotency": {"idempotencyKey": lane.key(key)},
        }

    harness = OneReadTwoPlans(monkeypatch)
    first = harness.stage(lambda: _turn("reopenShowAndSell", _reopen("reopen-a")))
    second = harness.stage(lambda: _turn("reopenShowAndSell", _reopen("reopen-b")))
    loser = _one_lost_race(harness.race([first, second]))

    credit_sk = next(
        str(row["sk"]) for row in race_world["show_and_sells"].scan()["Items"] if str(row["sk"]).startswith("CREDIT#")
    )
    assert _failed_rows(second, loser["reasons"]) == [
        f"FINALIZATION#{finalization_id}",
        credit_sk,
        fm.SHOW_AND_SELL_TOTAL_SK,
        ssm.METADATA_SK,
    ], _cancel_codes(loser["reasons"])

    rows = fm.finalization_rows(event_id)
    assert len(rows) == 1, rows
    assert str(rows[0][fm.STATUS_ATTRIBUTE]) == "SUSPENDED", rows[0]
    state = _event_state(event_id)
    assert state["status"] == ssm.STATUS_REOPENED, state
    assert state["version"] == read_version + 1, state
    assert state["approvedFinalizationId"] == "", "the suspended version is no longer the approved one"
    assert state["latestFinalizationId"] == finalization_id, "and the history still holds exactly that version"
    assert set(credit_states(event_id).values()) == {"SUSPENDED"}, credit_states(event_id)
    total = campaign_total(lane.lane_campaign, SCOUT_CAMPAIGN)
    assert int(total[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]) == 0, total
    assert int(total["version"]) == 2, "the campaign total advanced once, not once per reopen"
    assert ledger(race_world["inventory"], lane.lane_campaign) == ledger_after_approval, (
        "a reopen moves credit, not stock"
    )
    assert len(_markers(race_world, "reopenShowAndSell")) == 1, _markers(race_world, "reopenShowAndSell")

    refused = _turn("reopenShowAndSell", _reopen("reopen-b"))
    assert isinstance(refused, dict) and refused.get("__isError") and refused["errorCode"] == "CONFLICT", refused
    assert "changed since you read it" in refused["message"], refused
    assert len(fm.finalization_rows(event_id)) == 1, "the refused reopen added no version"

    answered = _preview(event_id)
    assert isinstance(answered, dict) and not answered.get("__isError"), answered
    assert int(answered["eventVersion"]) == read_version + 1, answered
    assert int(answered["cashPreview"]["calculatedExpectedCents"]) == 5000, answered
    reconcile_ledger(race_world["inventory"], lane.lane_campaign)


def _projection(lane: FinalizationLane, event_id: str, finalization_id: str) -> Dict[str, Any]:
    """Every finalization and credit read a screen makes, taken as one snapshot.

    A reopen rewrites four kinds of row in one transaction — the frozen version, the Scout credit
    rows, the campaign total and the event — and each of these reads answers from a different one
    of them. Read together, in one instant, they either agree on one state or they show money no
    approval approved, which is the only thing a reader of this feature can be hurt by.
    """
    detail = handle_unit_operation(
        unit_operation_event(
            "showAndSellFinalization", "Avery", arguments={"showAndSellId": event_id, "finalizationId": finalization_id}
        ),
        None,
    )
    children = handle_unit_operation(
        unit_operation_event(
            "showAndSellFinalizationCredits",
            "Avery",
            arguments={"showAndSellId": event_id, "finalizationId": finalization_id},
        ),
        None,
    )["items"]
    raw = handle_unit_operation(
        unit_operation_event(
            "unitCampaignCreditAllocations", "Avery", arguments={"unitCampaignId": lane.lane_campaign}
        ),
        None,
    )["items"]
    own = handle_unit_operation(
        unit_operation_event(
            "scoutCampaignCreditAllocations",
            SCOUT_A,
            arguments={"campaignId": SCOUT_CAMPAIGN, "unitCampaignId": lane.lane_campaign},
        ),
        None,
    )["items"]
    pending = handle_unit_operation(
        unit_operation_event(
            "scoutCampaignPendingAllocations",
            SCOUT_A,
            arguments={"campaignId": SCOUT_CAMPAIGN, "unitCampaignId": lane.lane_campaign},
        ),
        None,
    )["items"]
    preview = _preview(event_id)
    event = _event_state(event_id)
    return {
        "event": (event["status"], event["approvedFinalizationId"] == finalization_id),
        "versions": [
            (str(row[fm.STATUS_ATTRIBUTE]), int(row[fm.VERSION_NUMBER_ATTRIBUTE]))
            for row in fm.finalization_rows(event_id)
        ],
        "detail": (str(detail[fm.STATUS_ATTRIBUTE]), int(detail[fm.VERSION_NUMBER_ATTRIBUTE])),
        "children": sorted((str(r[fm.STATUS_ATTRIBUTE]), int(r[fm.AMOUNT_CENTS_ATTRIBUTE])) for r in children),
        "raw": sorted((str(r[fm.STATUS_ATTRIBUTE]), int(r[fm.AMOUNT_CENTS_ATTRIBUTE])) for r in raw),
        "rawApprovedForCampaign": sum(
            int(r[fm.AMOUNT_CENTS_ATTRIBUTE])
            for r in raw
            if str(r[fm.STATUS_ATTRIBUTE]) == fm.ALLOCATION_STATUS_APPROVED
            and str(r[fm.CAMPAIGN_ID_ATTRIBUTE]) == SCOUT_CAMPAIGN
        ),
        "own": sorted((str(r["creditState"]), int(r["amountCents"])) for r in own),
        "pending": sorted(int(r["pendingAmountCents"]) for r in pending),
        "previewAnswered": not bool(preview.get("__isError")),
        "scopedTotal": int(campaign_total(lane.lane_campaign, SCOUT_CAMPAIGN)[fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE]),
    }


def _assert_one_whole_state(snapshot: Dict[str, Any], *, approved: bool, cents: int) -> None:
    """Assert every read in the snapshot answers the same state, and name the mix if it does not.

    ``approved`` picks which of the two whole states is legal here. The pairing is checked in both
    directions on purpose: an event that still reads APPROVED over credit rows that already read
    SUSPENDED is the same defect as credit rows still APPROVED under an event that reads REOPENED.
    """
    version_state = fm.FINALIZATION_STATUS_APPROVED if approved else fm.ALLOCATION_STATUS_SUSPENDED
    row_state = fm.ALLOCATION_STATUS_APPROVED if approved else fm.ALLOCATION_STATUS_SUSPENDED
    assert snapshot["versions"] == [(version_state, 1)], snapshot["versions"]
    assert snapshot["detail"] == (version_state, 1), snapshot["detail"]
    assert {state for state, _ in snapshot["children"]} == {row_state}, snapshot["children"]
    assert {state for state, _ in snapshot["raw"]} == {row_state}, snapshot["raw"]
    assert {state for state, _ in snapshot["own"]} == {row_state}, snapshot["own"]
    assert snapshot["scopedTotal"] == (cents if approved else 0), snapshot["scopedTotal"]
    assert snapshot["rawApprovedForCampaign"] == snapshot["scopedTotal"], (
        "the raw rows a report sums and the total it reads do not agree: %s" % snapshot
    )
    assert snapshot["pending"] == ([] if approved else [cents]), snapshot["pending"]
    assert snapshot["previewAnswered"] is not approved, snapshot["previewAnswered"]
    assert snapshot["event"] == (ssm.STATUS_FINALIZED if approved else ssm.STATUS_REOPENED, approved), snapshot["event"]


def test_a_read_taken_between_the_reopen_commits_answers_one_whole_state(
    race_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """§5.5.5's reopen-versus-reads, taken in the one instant where a mixed answer is possible.

    The pair above proves the loser cannot suspend anything twice. This one is about the reader:
    after the winner committed and before the loser was refused, every finalization and credit
    projection is read together — the stored versions, the version's own credit children, the raw
    campaign rows, the Scout's own rows, its pending credit, the preview, the scoped total and the
    event. Each of those answers comes off a different row the reopen rewrote, so a reopen that
    committed some of its rows and not the others shows up here as a mix: an event reading REOPENED
    over credit rows still APPROVED, or a scoped total that never subtracted a suspended credit.
    Both reopen plans are staged from one read, and the read happens between the two commits.
    """
    event_id, lane = _sold_lane(race_world, "race-reopen-read", boxes=2, scouts={SCOUT_A: 60, SCOUT_B: 60})
    approved = approve(
        event_id, lane=lane, returns=[(lane.product_a, 2)], actual_cash_cents=expected_cash(event_id), label="ap"
    )
    finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])
    read_version = event_version(event_id)

    before = _projection(lane, event_id, finalization_id)
    _assert_one_whole_state(before, approved=True, cents=2500)

    def _reopen(key: str) -> Dict[str, Any]:
        return {
            "showAndSellId": event_id,
            "reason": "the count was taken before the boxes were re-shelved",
            "version": {"expectedVersion": read_version},
            "idempotency": {"idempotencyKey": lane.key(key)},
        }

    stock_before = ledger(race_world["inventory"], lane.lane_campaign)
    harness = OneReadTwoPlans(monkeypatch)
    first = harness.stage(lambda: _turn("reopenShowAndSell", _reopen("read-a")))
    second = harness.stage(lambda: _turn("reopenShowAndSell", _reopen("read-b")))

    winner = harness.race([first])["verdicts"][0]
    assert winner["committed"], winner

    middle = _projection(lane, event_id, finalization_id)
    _assert_one_whole_state(middle, approved=False, cents=2500)
    assert ledger(race_world["inventory"], lane.lane_campaign) == stock_before, (
        "a reopen moves credit and totals, never stock"
    )

    loser = harness.race([second])["verdicts"][0]
    assert not loser["committed"] and "ConditionalCheckFailed" in str(_cancel_codes(loser["reasons"])), loser

    after = _projection(lane, event_id, finalization_id)
    _assert_one_whole_state(after, approved=False, cents=2500)
    assert after == middle, "the refused reopen changed no reader's answer: \n%s\n%s" % (middle, after)
    assert len(fm.finalization_rows(event_id)) == 1, "one version, suspended once, for two reopen turns"
    reconcile_ledger(race_world["inventory"], lane.lane_campaign)


# --- A write landing inside one endpoint read ------------------------------------


class _ReadBarrier:
    """Commit a real write between two DynamoDB reads of a single resolver call.

    ``tables.show_and_sells`` is cached, so wrapping its two read verbs sees every read the
    finalization endpoints make and nothing else. Each call is traced as ``(verb, key-marker)``; the
    barrier stops that read after a named call index, runs the pause action against the same live
    table, then lets the read continue. That is the only window a screen can be caught in: not
    "before the write" and not "after the write", but half of its reads on each side of it.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: List[Tuple[str, str]] = []
        self.paused_at: Optional[int] = None
        self.pause_action: Optional[Any] = None
        self.pauses = 0
        table = tables.show_and_sells
        for verb in ("get_item", "query"):
            monkeypatch.setattr(table, verb, self._wrap(verb, getattr(table, verb)))

    def _wrap(self, verb: str, original: Any) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            result = original(*args, **kwargs)
            self.calls.append((verb, _read_marker(verb, kwargs)))
            if self.pause_action is not None and len(self.calls) == self.paused_at and self.pauses == 0:
                self.pauses += 1
                self.pause_action()
            return result

        return call

    def read_unpaused(self, read: Any) -> Tuple[Any, List[Tuple[str, str]]]:
        """Run one read with the barrier watching, and hand back the reads it performed."""
        del self.calls[:]
        answer = read()
        return answer, list(self.calls)

    def read_paused_after(self, read: Any, *, after_call: int, action: Any) -> Any:
        """Run one read, committing ``action`` the instant its ``after_call``-th read is served."""
        del self.calls[:]
        self.paused_at, self.pause_action, self.pauses = after_call + 1, action, 0
        try:
            answer = read()
        finally:
            paused, trace = self.pauses, list(self.calls)
            self.paused_at, self.pause_action = None, None
        assert paused == 1, "the write never landed inside the read; its reads were %s" % trace
        return answer


def _read_marker(verb: str, kwargs: Dict[str, Any]) -> str:
    """Name the row or key-prefix one wrapped read addressed, so a pause point can be pointed at."""
    if verb == "get_item":
        return str(kwargs["Key"]["sk"])
    values = kwargs.get("ExpressionAttributeValues") or {}
    return str(values.get(":prefix", values.get(":sk", "page")))


def _credits_page(event_id: str, finalization_id: str) -> List[Dict[str, Any]]:
    """``showAndSellFinalizationCredits``' items for one version."""
    return handle_unit_operation(
        unit_operation_event(
            "showAndSellFinalizationCredits",
            "Avery",
            arguments={"showAndSellId": event_id, "finalizationId": finalization_id},
        ),
        None,
    )["items"]


def _reopen_body(event_id: str, lane: FinalizationLane, key: str) -> Dict[str, Any]:
    """A reopen written from the event version that is live right now."""
    return {
        "showAndSellId": event_id,
        "reason": "the count was taken before the boxes were re-shelved",
        "version": {"expectedVersion": event_version(event_id)},
        "idempotency": {"idempotencyKey": lane.key(key)},
    }


def test_a_credit_page_read_across_a_reopen_commit_answers_one_whole_page(
    race_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """§5.5.5's reopen-versus-reads with the write inside one endpoint read, not between two.

    ``showAndSellFinalizationCredits`` answers from three reads of the event table: the version row
    as the page's gate, the version's ``CREDIT#`` children, then the version row again per row
    because a credit row carries its ``finalizationId`` and never its version number
    (``_credit_version_number``). A reopen rewrites all of those rows in one transaction, so it can
    land between any two of them. The barrier pauses the page after a named read, commits a real
    ``reopenShowAndSell`` there, and resumes.

    The endpoint is allowed exactly two answers, and the pause point decides which: a page whose rows
    were read before the commit is the whole pre-reopen page, and a page whose rows were read after
    it is the whole suspended page. What this test exists to catch is the third answer — one Scout's
    cents suspended and the other's not, or a row carrying the reopen's ``updatedAt`` under the
    pre-reopen status, which is what a reopen that wrote its credit rows one at a time would hand a
    money report.
    """
    barrier = _ReadBarrier(monkeypatch)

    for pause_on, settled in (
        ("the version row that gates the page", "after"),
        ("the child-page query itself", "before"),
    ):
        event_id, lane = _sold_lane(race_world, f"race-credit-{settled}", boxes=2, scouts={SCOUT_A: 60, SCOUT_B: 60})
        approved = approve(
            event_id, lane=lane, returns=[(lane.product_a, 2)], actual_cash_cents=expected_cash(event_id), label="ap"
        )
        finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])

        before, trace = barrier.read_unpaused(lambda: _credits_page(event_id, finalization_id))
        version_sk = f"{ssm.FINALIZATION_SK_PREFIX}#{finalization_id}"
        credit_prefix = f"{ssm.CREDIT_SK_PREFIX}#{finalization_id}#"
        version_reads = [i for i, call in enumerate(trace) if call == ("get_item", version_sk)]
        row_reads = [i for i, call in enumerate(trace) if call == ("query", credit_prefix)]
        assert len(version_reads) == 2 and len(row_reads) == 1, trace
        assert version_reads[0] < row_reads[0] < version_reads[1], trace

        commits: List[Dict[str, Any]] = []

        def _commit_reopen() -> None:
            answer = _turn("reopenShowAndSell", _reopen_body(event_id, lane, f"pause-{settled}"))
            assert not bool(answer.get("__isError")), answer
            commits.append(answer)

        pause_after = row_reads[0] if settled == "before" else version_reads[0]
        raced = barrier.read_paused_after(
            lambda: _credits_page(event_id, finalization_id), after_call=pause_after, action=_commit_reopen
        )
        assert len(commits) == 1, "the reopen did not commit inside the read"
        assert _event_state(event_id)["status"] == ssm.STATUS_REOPENED, _event_state(event_id)
        after = _credits_page(event_id, finalization_id)

        assert {str(item["status"]) for item in before} == {fm.ALLOCATION_STATUS_APPROVED}, before
        assert {str(item["status"]) for item in after} == {fm.ALLOCATION_STATUS_SUSPENDED}, after
        assert before != after, "the two settled pages must be distinguishable or the pairing proves nothing"
        expected = before if settled == "before" else after
        assert raced == expected, "the page read %s, so it must answer the %s page whole; it answered:\n%s" % (
            pause_on,
            settled,
            raced,
        )
        for page in (before, raced, after):
            assert len(page) == 2, page
            assert {int(item["versionNumber"]) for item in page} == {1}, page
            assert {int(item["amountCents"]) for item in page} == {2500}, page
            assert {str(item["finalizationId"]) for item in page} == {finalization_id}, page
        assert len(fm.finalization_rows(event_id)) == 1, (
            "one version, suspended once by the reopen that committed mid-read"
        )
        reconcile_ledger(race_world["inventory"], lane.lane_campaign)


# --- Identical and changed retries across a race --------------------------------


def test_after_the_race_the_winner_replays_a_changed_body_is_refused_and_the_loser_reruns(
    race_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """§5.5.5's retry pair, measured on a race rather than on a quiet lane.

    The approval's marker rode inside its transaction, so an in-flight marker is proof the
    business rows committed: an identical retry is answered from it and stages no write, and a
    retry with a different answer is refused by fingerprint before anything is read. The
    cancelled sale's marker was cancelled with it, so its key is not a phantom answer — it
    re-runs, meets the version pin, and still writes nothing. One approved version throughout.
    """
    event_id, lane = _sold_lane(race_world, "race-retry", boxes=1, scouts={SCOUT_A: 60, SCOUT_B: 60})
    read_version = event_version(event_id)
    cash = expected_cash(event_id)

    harness = OneReadTwoPlans(monkeypatch)
    approval = harness.stage(
        lambda: _turn(
            "finalizeShowAndSell",
            _finalize_turn(lane, event_id, actual_qty=3, cash_cents=cash, key="fin", expected_version=read_version),
        )
    )
    sale = harness.stage(
        lambda: _turn(
            "createShowAndSellSale", _sale_turn(lane, event_id, key="contended-sale", expected_version=read_version)
        )
    )
    assert harness.race([approval, sale])["committed"] == 1
    committed = fm.finalization_rows(event_id)
    ledger_after = ledger(race_world["inventory"], lane.lane_campaign)
    balances_after = campaign_balances(lane.lane_campaign)
    totals_before = campaign_total(lane.lane_campaign, SCOUT_CAMPAIGN)
    state_after = _event_state(event_id)

    same = _turn(
        "finalizeShowAndSell",
        _finalize_turn(lane, event_id, actual_qty=3, cash_cents=cash, key="fin", expected_version=read_version),
    )
    assert isinstance(same, dict) and not same.get("__isError"), same
    assert str(same["finalization"][fm.FINALIZATION_ID_ATTRIBUTE]) == str(committed[0][fm.FINALIZATION_ID_ATTRIBUTE])

    changed = _turn(
        "finalizeShowAndSell",
        _finalize_turn(lane, event_id, actual_qty=2, cash_cents=cash, key="fin", expected_version=read_version),
    )
    assert isinstance(changed, dict) and changed.get("__isError") and changed["errorCode"] == "INVALID_INPUT", changed
    assert "already used with different request content" in changed["message"], changed

    orphan = _turn(
        "createShowAndSellSale", _sale_turn(lane, event_id, key="contended-sale", expected_version=read_version)
    )
    assert isinstance(orphan, dict) and orphan.get("__isError") and orphan["errorCode"] == "CONFLICT", orphan
    assert "this event is FINALIZED" in orphan["message"], orphan

    assert fm.finalization_rows(event_id) == committed
    assert ledger(race_world["inventory"], lane.lane_campaign) == ledger_after
    assert campaign_balances(lane.lane_campaign) == balances_after
    assert campaign_total(lane.lane_campaign, SCOUT_CAMPAIGN) == totals_before
    assert [row["status"] for row in _markers(race_world, "finalizeShowAndSell")] == ["IN_FLIGHT"], (
        "the winner's marker rode inside its transaction, so it is IN_FLIGHT; the retries added none"
    )
    assert _event_state(event_id) == state_after
    assert [_event_state(event_id)["approvedFinalizationId"]] == [str(committed[0][fm.FINALIZATION_ID_ATTRIBUTE])]
    reconcile_ledger(race_world["inventory"], lane.lane_campaign)
