"""Wave 6.5 (§5.5.3) — the re-finalization ledger, counted row by row.

§5.4.2-§5.4.4 proved each re-finalization *rule* one movement at a time
(``test_show_and_sell_reopening``). This file audits the whole ledger those rules leave
behind, on the Wave 6.4 lane, and asks the arithmetic question the checklist poses: does
the movement history of a re-approved event contain exactly the difference between the two
versions — no row re-applied from the retired version, no row missing, no balance written
twice?

Four shapes, counted:

- **unchanged re-approval** — not one movement row added, and the balance row not even
  rewritten: its ``version`` says so;
- **a voided sale and an added sale** — the shelf moves by one box (the difference between
  four sold and three sold), not by the whole count, and the two draft corrections wrote
  no stock row of their own while the event sat REOPENED;
- **a product that joined after the approval** — its effect is counted once, against a
  baseline of literally no row at all, while the product that did not change is not touched
  again;
- **a We Owe correction** — only the hold the obligation no longer needs is released, the
  delivered box stays delivered, and the release plus the stock difference land in one
  balance write rather than two.

Each case also reconciles the ledger the way a report does: the sum of every movement delta
for a product equals that product's balance row, quantities and no row left over.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

import pytest

from src.handlers.unit_operations import (
    CORRECT_SALE_FIELD,
    SET_WE_OWE_RESERVATION_FIELD,
    handle_unit_operation,
)
from src.utils import inventory_models as inv
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from src.utils import show_and_sell_sale_models as sm
from tests.unit.show_sell_fixtures import seed_show_sell_fixtures, unit_operation_event
from tests.unit.show_sell_stage5_fixtures import (
    ADMIN,
    SCOUT_A,
    SCOUT_B,
    FinalizationLane,
    added_and_voided_sales,
    allocation_of,
    approve,
    arrange_confirmed_work,
    assign,
    campaign_balances,
    clean_finalization_lane,
    create_past_event,
    event_version,
    expected_cash,
    fulfill_we_owe,
    movement_counts,
    new_product_zero_baseline,
    obligation_rows,
    previous_id_chain,
    receive_stock,
    reopen,
    reopened_mixed_we_owe,
    seed_finalization_lane,
    sell,
    unchanged_re_finalization,
    void_sale,
)

# (productId suffix, kernelPhysicalDelta, assignedDelta, soldPossessionDelta)
Adjustment = Tuple[str, int, int, int]


@pytest.fixture
def delta_world(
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


def _lane(delta_world: Dict[str, Any], label: str) -> FinalizationLane:
    lane = FinalizationLane.new(label)
    seed_finalization_lane(delta_world["units"], delta_world["unit_campaigns"], delta_world["catalogs"], lane=lane)
    return lane


def _pid(product_id: Any) -> str:
    """The catalog suffix of a product id, so an asserted ledger reads like English."""
    return str(product_id).rsplit("#", 1)[-1]


def _rows(delta_world: Dict[str, Any], lane: FinalizationLane) -> List[Dict[str, Any]]:
    """Every movement row this lane's Unit Campaign holds, in ledger order."""
    rows = inv.list_inventory_movements(lane.lane_campaign, consistent=True)
    return sorted(rows, key=lambda row: str(row["sk"]))


def _ledger(delta_world: Dict[str, Any], lane: FinalizationLane) -> List[Tuple[str, str, int, int, int]]:
    """The ledger as a table: (type, product, physical, assigned, possession) per row."""
    return [
        (
            str(row[inv.MOVEMENT_TYPE_ATTRIBUTE]),
            _pid(row[inv.PRODUCT_ID_ATTRIBUTE]),
            int(row.get(inv.KERNEL_PHYSICAL_DELTA) or 0),
            int(row.get(inv.ASSIGNED_DELTA) or 0),
            int(row.get(inv.SOLD_POSSESSION_DELTA) or 0),
        )
        for row in _rows(delta_world, lane)
    ]


def _adjustments(delta_world: Dict[str, Any], lane: FinalizationLane) -> List[Adjustment]:
    """The rows a re-approval alone can write, and no others."""
    return [entry[1:] for entry in _ledger(delta_world, lane) if entry[0] == inv.EVENT_RE_FINALIZE_ADJUST]


def _balance(delta_world: Dict[str, Any], lane: FinalizationLane, product_id: str) -> Dict[str, int]:
    """One product's balance row: the quantities a ledger of movements has to equal."""
    for row in delta_world["inventory"].scan()["Items"]:
        if row.get("entityType") != inv.BALANCE_ENTITY_TYPE:
            continue
        if str(row.get(inv.UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") != lane.lane_campaign:
            continue
        if str(row[inv.PRODUCT_ID_ATTRIBUTE]) != product_id:
            continue
        return {
            "physical": int(row[inv.KERNEL_PHYSICAL_QTY]),
            "possession": int(row[inv.SOLD_IN_POSSESSION_QTY]),
            "council": int(row[inv.COUNCIL_ON_ORDER_QTY]),
            "version": int(row[inv.VERSION_ATTRIBUTE]),
        }
    raise AssertionError(f"no balance row for {_pid(product_id)} on this lane")


def _reconcile(delta_world: Dict[str, Any], lane: FinalizationLane) -> None:
    """The ledger *is* the balance: summed deltas equal each product's row, exactly.

    A re-finalization that applied its delta twice, or that wrote the delta but dropped the
    movement, or that moved a quantity no row explains, fails here rather than in a report.
    """
    sums: Dict[str, Dict[str, int]] = {}
    for _kind, product, physical, _assigned, possession in _ledger(delta_world, lane):
        totals = sums.setdefault(product, {"physical": 0, "possession": 0, "council": 0})
        totals["physical"] += physical
        totals["possession"] += possession
    balances = campaign_balances(lane.lane_campaign)
    assert sorted(sums) == sorted(_pid(product_id) for product_id in balances), (
        f"a product holds a balance no ledger reaches: {sorted(sums)} vs {sorted(balances)}"
    )
    for product, totals in sums.items():
        stored = next(
            balance for product_id, balance in balances.items() if _pid(product_id) == product
        )
        assert totals["physical"] == stored[inv.KERNEL_PHYSICAL_QTY], (
            f"{product}: movements sum to {totals['physical']} physical, the row holds {stored[inv.KERNEL_PHYSICAL_QTY]}"
        )
        assert totals["possession"] == stored[inv.SOLD_IN_POSSESSION_QTY], (
            f"{product}: movements sum to {totals['possession']} in possession, the row holds {stored[inv.SOLD_IN_POSSESSION_QTY]}"
        )
        assert totals["council"] == stored[inv.COUNCIL_ON_ORDER_QTY], product


def _line_numbers(event_id: str, finalization: Dict[str, Any]) -> Dict[str, Tuple[int, int, int, int, int]]:
    """A version's return lines: product → (allocated, expected, actual, variance, net effect)."""
    finalization_id = str(finalization[fm.FINALIZATION_ID_ATTRIBUTE])
    return {
        _pid(row[inv.PRODUCT_ID_ATTRIBUTE]): (
            int(row[fm.ALLOCATED_QTY_ATTRIBUTE]),
            int(row[fm.EXPECTED_QTY_ATTRIBUTE]),
            int(row[fm.ACTUAL_QTY_ATTRIBUTE]),
            int(row[fm.VARIANCE_QTY_ATTRIBUTE]),
            int(row[fm.NET_STOCK_EFFECT_QTY_ATTRIBUTE]),
        )
        for row in fm.finalization_return_line_rows(event_id, finalization_id)
    }


def _obligation_numbers(row: Dict[str, Any]) -> Tuple[int, int, int, int, int, int, str]:
    """(original, fulfilled, cancelled, remaining, reserved, uncovered, status)."""
    return (
        int(row[sm.ORIGINAL_QTY_ATTRIBUTE]),
        int(row[sm.FULFILLED_QTY_ATTRIBUTE]),
        int(row[sm.CANCELLED_QTY_ATTRIBUTE]),
        int(row[sm.REMAINING_QTY_ATTRIBUTE]),
        int(row[sm.RESERVED_QTY_ATTRIBUTE]),
        int(row[sm.UNCOVERED_QTY_ATTRIBUTE]),
        str(row["status"]),
    )


def _reserve(delta_world: Dict[str, Any], lane: FinalizationLane, we_owe_id: str, target: int) -> Dict[str, Any]:
    """``setWeOweReservation`` for real — the hold a Kernel sets from unassigned stock.

    The Wave 6.4 reopening scenarios seed a reservation onto the row; this writes it through
    the deployed resolver, so the release a correction owes is measured against a hold the
    reservation operation actually established.
    """
    row = sm.load_we_owe_by_id_or_not_found(we_owe_id)
    payload = handle_unit_operation(
        unit_operation_event(
            SET_WE_OWE_RESERVATION_FIELD,
            ADMIN,
            input={
                "weOweId": we_owe_id,
                "targetReservedQty": target,
                "version": {"expectedVersion": int(row[sm.VERSION_ATTRIBUTE])},
                "idempotency": {"idempotencyKey": lane.key(f"reserve-{target}")},
            },
        ),
        None,
    )
    assert not (isinstance(payload, dict) and payload.get("__isError")), payload
    return dict(payload)


def _correct_sale(
    lane: FinalizationLane,
    event_id: str,
    sale_id: str,
    line_items: List[Dict[str, Any]],
    *,
    label: str,
) -> Dict[str, Any]:
    """``correctShowAndSellSale`` while the event sits REOPENED."""
    sale_row = sm.load_sale_or_not_found(event_id, sale_id)
    payload = handle_unit_operation(
        unit_operation_event(
            CORRECT_SALE_FIELD,
            ADMIN,
            input={
                "showAndSellId": event_id,
                "saleId": sale_id,
                "reason": "the table count was short by two boxes",
                "lineItems": line_items,
                "saleVersion": {"expectedVersion": int(sale_row[sm.REVISION_ATTRIBUTE])},
                "version": {"expectedVersion": event_version(event_id)},
                "idempotency": {"idempotencyKey": lane.key(label)},
            },
        ),
        None,
    )
    assert not (isinstance(payload, dict) and payload.get("__isError")), payload
    return dict(payload)


def _ended_with_two_scouts(lane: FinalizationLane, label: str) -> str:
    event_id = create_past_event(lane, label=label)
    arrange_confirmed_work(event_id, {SCOUT_A: 60, SCOUT_B: 60}, lane=lane, label=label)
    return event_id


# --- unchanged re-finalization: zero stock adjustment --------------------------------


def test_an_unchanged_re_approval_adds_no_movement_row_and_never_rewrites_the_balance(
    delta_world: Dict[str, Any],
) -> None:
    """The second version supersedes the first and moves nothing: the balance row proves it.

    ``version`` is the tell. A balance row that is written gains a version, so an unchanged
    re-approval that merely re-stated the same settlement leaves the row on the version the
    first approval left it — which is the only way the ledger can say "this approval changed
    nothing" without a reader recomputing every quantity by hand.
    """
    lane = _lane(delta_world, "delta-unchanged")
    event_id = _ended_with_two_scouts(lane, "unchanged")
    receive_stock(lane, product_a=4)
    assign(event_id, {lane.product_a: 4}, lane=lane, label="unchanged-assign")
    sell(event_id, [(lane.product_a, 2, 0)], lane=lane, label="unchanged-sale")
    first = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id),
        label="unchanged-approve-1",
    )

    ledger_after_v1 = _ledger(delta_world, lane)
    balance_after_v1 = _balance(delta_world, lane, lane.product_a)
    allocation_after_v1 = allocation_of(event_id, lane.product_a)
    assert movement_counts(delta_world["inventory"], lane.lane_campaign) == {
        "RECEIPT": 1,
        "EVENT_ASSIGN": 1,
        "EVENT_IMMEDIATE_SALE": 1,
        "EVENT_RELEASE": 1,
    }, ledger_after_v1
    assert balance_after_v1["physical"] == 2, balance_after_v1
    _reconcile(delta_world, lane)

    reopen(event_id, lane=lane, label="unchanged-reopen")
    assert _ledger(delta_world, lane) == ledger_after_v1, "the reopen wrote a stock row"
    assert _balance(delta_world, lane, lane.product_a) == balance_after_v1, "the reopen moved the shelf"

    second = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id),
        label="unchanged-approve-2",
    )

    assert int(first["finalization"][fm.VERSION_NUMBER_ATTRIBUTE]) == 1
    assert int(second["finalization"][fm.VERSION_NUMBER_ATTRIBUTE]) == 2
    assert _adjustments(delta_world, lane) == [], _ledger(delta_world, lane)
    assert _ledger(delta_world, lane) == ledger_after_v1, _ledger(delta_world, lane)
    assert _balance(delta_world, lane, lane.product_a) == balance_after_v1, (
        "an unchanged re-approval wrote the balance row anyway"
    )
    assert allocation_of(event_id, lane.product_a) == allocation_after_v1

    # Both versions state the same settlement, and neither claims a stock move it did not make.
    lines_first, lines_second = _line_numbers(event_id, first["finalization"]), _line_numbers(
        event_id, second["finalization"]
    )
    assert lines_first == lines_second == {"popcorn-a": (4, 2, 2, 0, -2)}, (lines_first, lines_second)
    for finalization in (first["finalization"], second["finalization"]):
        rows = fm.finalization_return_line_rows(event_id, str(finalization[fm.FINALIZATION_ID_ATTRIBUTE]))
        assert [row.get(fm.RECONCILIATION_MOVEMENT_ID_ATTRIBUTE) for row in rows] == [None], rows
    _reconcile(delta_world, lane)

    removed = clean_finalization_lane(
        delta_world["units"],
        delta_world["unit_campaigns"],
        delta_world["catalogs"],
        delta_world["show_and_sells"],
        delta_world["inventory"],
        lane=lane,
    )
    assert removed["inventory"] > 0, removed


# --- added and voided sales: the delta only -----------------------------------------


def test_a_voided_sale_and_an_added_sale_move_the_shelf_by_the_difference_and_nothing_else(
    delta_world: Dict[str, Any],
) -> None:
    """Four boxes sold became three: the shelf moves one box, and the ledger says so once.

    Two halves of the rule are counted here. While the event sat REOPENED the void and the
    added sale wrote money rows only — no movement, no balance — and the approval that
    followed then applied one ``EVENT_RE_FINALIZE_ADJUST`` of +1 physical / -1 assigned.
    Re-applying the whole count would have moved four boxes, and double-counting the
    correction would have moved two.
    """
    lane = _lane(delta_world, "delta-sales")
    event_id = _ended_with_two_scouts(lane, "delta")
    receive_stock(lane, product_a=6)
    assign(event_id, {lane.product_a: 6}, lane=lane, label="delta-assign")
    sell(event_id, [(lane.product_a, 2, 0)], lane=lane, label="delta-sale-kept")
    doomed = sell(event_id, [(lane.product_a, 2, 0)], lane=lane, label="delta-sale-doomed")
    first = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id),
        label="delta-approve-1",
    )

    ledger_after_v1 = _ledger(delta_world, lane)
    balance_after_v1 = _balance(delta_world, lane, lane.product_a)
    assert balance_after_v1["physical"] == 2, balance_after_v1
    assert allocation_of(event_id, lane.product_a) == {"allocatedQty": 6, "soldQty": 4, "releasedQty": 2}
    assert _line_numbers(event_id, first["finalization"]) == {"popcorn-a": (6, 2, 2, 0, -4)}
    _reconcile(delta_world, lane)

    reopen(event_id, lane=lane, label="delta-reopen")
    void_sale(event_id, str(doomed["sale"]["saleId"]), lane=lane, label="delta-void")
    sell(event_id, [(lane.product_a, 1, 0)], lane=lane, label="delta-sale-added")

    # REOPEN-02: the corrections moved money, and the stock consequence waits for the version.
    assert _ledger(delta_world, lane) == ledger_after_v1, _ledger(delta_world, lane)
    assert _balance(delta_world, lane, lane.product_a) == balance_after_v1, "a draft correction touched the shelf"

    second = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 3)],
        actual_cash_cents=expected_cash(event_id),
        label="delta-approve-2",
    )

    assert movement_counts(delta_world["inventory"], lane.lane_campaign) == {
        "RECEIPT": 1,
        "EVENT_ASSIGN": 1,
        "EVENT_IMMEDIATE_SALE": 2,
        "EVENT_RELEASE": 1,
        inv.EVENT_RE_FINALIZE_ADJUST: 1,
    }, _ledger(delta_world, lane)
    assert _adjustments(delta_world, lane) == [("popcorn-a", 1, -1, 0)], _ledger(delta_world, lane)
    balance_after_v2 = _balance(delta_world, lane, lane.product_a)
    assert balance_after_v2["physical"] == 3, balance_after_v2
    assert balance_after_v2["version"] == balance_after_v1["version"] + 1, (
        "the difference is one balance write"
    )
    assert allocation_of(event_id, lane.product_a) == {"allocatedQty": 6, "soldQty": 3, "releasedQty": 3}

    # The retired version's line still reads four boxes; the new one reads three. The baseline
    # was corrected, not re-applied.
    assert _line_numbers(event_id, first["finalization"]) == {"popcorn-a": (6, 2, 2, 0, -4)}
    assert _line_numbers(event_id, second["finalization"]) == {"popcorn-a": (6, 3, 3, 0, -3)}
    assert [(row["versionNumber"], row["previousFinalizationId"]) for row in previous_id_chain(event_id)] == [
        (1, ""),
        (2, str(first["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])),
    ], "the new version replaces the retired one, it does not sit beside it"
    _reconcile(delta_world, lane)


# --- a product that joined after the approval ---------------------------------------


def test_a_product_that_joined_after_the_approval_is_counted_once_against_no_baseline_at_all(
    delta_world: Dict[str, Any],
) -> None:
    """A product with no line in the retired version has a baseline of zero, not a phantom one.

    The retired version has no return line and no allocation row for popcorn-B, so its whole
    effect is new — and counting the boxes the first version already sold a second time would
    show up as popcorn-A moving, which it does not: A's balance row keeps the version the
    first approval gave it.
    """
    lane = _lane(delta_world, "delta-new-product")
    event_id = _ended_with_two_scouts(lane, "new-product")
    receive_stock(lane, product_a=4, product_b=3)
    assign(event_id, {lane.product_a: 4}, lane=lane, label="np-assign-a")
    sell(event_id, [(lane.product_a, 2, 0)], lane=lane, label="np-sale-a")
    first = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2)],
        actual_cash_cents=expected_cash(event_id),
        label="np-approve-1",
    )

    balance_a_v1 = _balance(delta_world, lane, lane.product_a)
    balance_b_v1 = _balance(delta_world, lane, lane.product_b)
    assert _has_allocation_row(delta_world, event_id, lane.product_b) is False, "the new product already has a row"
    assert _line_numbers(event_id, first["finalization"]) == {"popcorn-a": (4, 2, 2, 0, -2)}
    assert balance_b_v1 == {"physical": 3, "possession": 0, "council": 0, "version": 1}, balance_b_v1
    _reconcile(delta_world, lane)

    reopen(event_id, lane=lane, label="np-reopen")
    assign(event_id, {lane.product_a: 4, lane.product_b: 3}, lane=lane, label="np-assign-b")
    sell(event_id, [(lane.product_b, 1, 0)], lane=lane, label="np-sale-b")

    second = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 2), (lane.product_b, 3)],
        actual_cash_cents=expected_cash(event_id),
        label="np-approve-2",
    )

    # One adjustment row in the whole lane, and it belongs to the product that joined.
    assert _adjustments(delta_world, lane) == [("popcorn-b", 0, -2, 0)], _ledger(delta_world, lane)
    assert _balance(delta_world, lane, lane.product_a) == balance_a_v1, "the unchanged product moved again"
    assert _balance(delta_world, lane, lane.product_b) == balance_b_v1, "a held box was recounted"

    assert allocation_of(event_id, lane.product_a) == {"allocatedQty": 4, "soldQty": 2, "releasedQty": 2}
    assert allocation_of(event_id, lane.product_b) == {"allocatedQty": 3, "soldQty": 1, "releasedQty": 2}

    lines = _line_numbers(event_id, second["finalization"])
    assert lines == {"popcorn-a": (4, 2, 2, 0, -2), "popcorn-b": (3, 2, 3, 1, 0)}, lines
    # B's variance nets to no stock change, so it claims no adjustment row beside it.
    rows = fm.finalization_return_line_rows(event_id, str(second["finalization"][fm.FINALIZATION_ID_ATTRIBUTE]))
    links = {_pid(row[inv.PRODUCT_ID_ATTRIBUTE]): row.get(fm.RECONCILIATION_MOVEMENT_ID_ATTRIBUTE) for row in rows}
    assert links == {"popcorn-a": None, "popcorn-b": None}, links
    _reconcile(delta_world, lane)


def _has_allocation_row(delta_world: Dict[str, Any], event_id: str, product_id: str) -> bool:
    """Does this event hold an allocation row for the product yet?"""
    return any(
        str(row.get(ssm.SHOW_AND_SELL_ID_ATTRIBUTE) or "") == event_id
        and str(row.get(inv.PRODUCT_ID_ATTRIBUTE) or "") == product_id
        and row.get("entityType") == inv.ALLOCATION_ENTITY_TYPE
        for row in delta_world["inventory"].scan()["Items"]
    )


# --- We Owe corrections --------------------------------------------------------------


def test_a_we_owe_correction_releases_only_the_hold_it_no_longer_owes_in_one_balance_write(
    delta_world: Dict[str, Any],
) -> None:
    """Three owed, two held, one delivered: correcting the line to one box frees one hold.

    The reservation is written by ``setWeOweReservation`` for real, the delivery by
    ``fulfillWeOwe``, and the correction by ``correctShowAndSellSale`` while the event is
    reopened — so the release the approval owes is measured against stock moves the deployed
    resolvers made, not against a seeded obligation row:

    - the delivered box is never taken back: ``fulfilledQty`` stays 1 and its
      ``WE_OWE_FULFILL`` row stays in the ledger;
    - only the hold with nothing owed under it is released: one ``WE_OWE_RELEASE`` of -1
      possession, not -2;
    - the released hold and the box that came back are ONE balance write, which is what the
      row's ``version`` says;
    - the return line that moved the shelf names the movement that did it (FIN-03).
    """
    lane = _lane(delta_world, "delta-we-owe")
    event_id = create_past_event(lane, label="we-owe-hold", we_owe=True)
    arrange_confirmed_work(event_id, {SCOUT_A: 60, SCOUT_B: 60}, lane=lane, label="we-owe-hold")
    receive_stock(lane, product_a=6)
    assign(event_id, {lane.product_a: 4}, lane=lane, label="wo-assign")
    sale = sell(event_id, [(lane.product_a, 1, 3)], lane=lane, label="wo-sale", buyer="Quinn Fixture")
    obligation_id = str(obligation_rows(event_id)[0][sm.WE_OWE_ID_ATTRIBUTE])

    _reserve(delta_world, lane, obligation_id, 2)
    assert _obligation_numbers(obligation_rows(event_id)[0]) == (3, 0, 0, 3, 2, 1, sm.WE_OWE_STATUS_OPEN)
    assert _balance(delta_world, lane, lane.product_a)["possession"] == 2
    _reconcile(delta_world, lane)

    fulfill_we_owe(obligation_id, 1, lane=lane, label="wo-fulfill", source="KERNEL_STOCK")
    assert _obligation_numbers(obligation_rows(event_id)[0]) == (3, 1, 0, 2, 1, 1, sm.WE_OWE_STATUS_OPEN)
    _reconcile(delta_world, lane)

    first = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 3)],
        actual_cash_cents=expected_cash(event_id),
        label="wo-approve-1",
    )
    balance_after_v1 = _balance(delta_world, lane, lane.product_a)
    ledger_after_v1 = _ledger(delta_world, lane)
    assert balance_after_v1 == {"physical": 4, "possession": 1, "council": 0, "version": 6}, balance_after_v1
    assert _obligation_numbers(obligation_rows(event_id)[0]) == (3, 1, 0, 2, 1, 1, sm.WE_OWE_STATUS_OPEN), (
        "the approval is not where a reservation moves"
    )
    assert ("WE_OWE_RELEASE", "popcorn-a", 0, 0, 0) not in ledger_after_v1
    assert _line_numbers(event_id, first["finalization"]) == {"popcorn-a": (4, 3, 3, 0, -1)}
    _reconcile(delta_world, lane)

    reopen(event_id, lane=lane, label="wo-reopen")
    sale_id = str(sale["sale"]["saleId"])
    line_id = str(sm.load_sale_or_not_found(event_id, sale_id)[sm.LINE_ITEMS_ATTRIBUTE][0][sm.LINE_ITEM_ID_ATTRIBUTE])
    _correct_sale(
        lane,
        event_id,
        sale_id,
        [{"lineItemId": line_id, "productId": lane.product_a, "immediateQty": 1, "weOweQty": 1}],
        label="wo-correct",
    )

    # The draft correction rewrote the sale and nothing else — not the obligation, not the shelf.
    assert _obligation_numbers(obligation_rows(event_id)[0]) == (3, 1, 0, 2, 1, 1, sm.WE_OWE_STATUS_OPEN)
    assert _ledger(delta_world, lane) == ledger_after_v1, _ledger(delta_world, lane)
    assert _balance(delta_world, lane, lane.product_a) == balance_after_v1

    second = approve(
        event_id,
        lane=lane,
        returns=[(lane.product_a, 4)],
        actual_cash_cents=expected_cash(event_id),
        return_reasons={lane.product_a: "a box was still in the trailer when the count was taken"},
        label="wo-approve-2",
    )

    obligations = obligation_rows(event_id)
    assert len(obligations) == 1, "the line shrank, so no supplemental obligation was owed"
    assert _obligation_numbers(obligations[0]) == (
        3,
        1,
        2,
        0,
        0,
        0,
        sm.WE_OWE_STATUS_CLOSED,
    ), "two units were cancelled; the delivered one is still delivered"

    releases = [entry for entry in _ledger(delta_world, lane) if entry[0] == "WE_OWE_RELEASE"]
    assert releases == [("WE_OWE_RELEASE", "popcorn-a", 0, 0, -1)], "the excess hold only, not the whole reservation"
    assert _adjustments(delta_world, lane) == [("popcorn-a", 1, 0, 0)], _ledger(delta_world, lane)

    balance_after_v2 = _balance(delta_world, lane, lane.product_a)
    assert balance_after_v2["possession"] == 0, balance_after_v2
    assert balance_after_v2["physical"] == 5, balance_after_v2
    assert balance_after_v2["version"] == balance_after_v1["version"] + 1, (
        "the freed hold and the returned box are one balance write, not two"
    )

    lines = fm.finalization_return_line_rows(event_id, str(second["finalization"][fm.FINALIZATION_ID_ATTRIBUTE]))
    assert len(lines) == 1
    adjustment_ids = {
        str(row[inv.MOVEMENT_ID_ATTRIBUTE])
        for row in _rows(delta_world, lane)
        if row[inv.MOVEMENT_TYPE_ATTRIBUTE] == inv.EVENT_RE_FINALIZE_ADJUST
    }
    assert str(lines[0][fm.RECONCILIATION_MOVEMENT_ID_ATTRIBUTE]) in adjustment_ids, lines[0]
    assert lines[0][fm.REASON_ATTRIBUTE] == "a box was still in the trailer when the count was taken"
    assert _line_numbers(event_id, second["finalization"]) == {"popcorn-a": (4, 3, 4, 1, 0)}
    _reconcile(delta_world, lane)


# --- the four Wave 6.4 scenarios, audited as ledgers --------------------------------


def test_the_four_reopening_scenarios_each_leave_a_ledger_that_adds_up_to_the_balance(
    delta_world: Dict[str, Any],
) -> None:
    """Each named scenario's whole movement history, counted, then summed back to the shelf.

    This is the audit the reports run: no scenario may hold a balance row no movement
    reaches, a movement that no balance reflects, or a re-finalization adjustment whose
    quantity differs from the difference between its two versions.
    """
    scenarios = (
        ("ledger-unchanged", unchanged_re_finalization, []),
        ("ledger-sales", added_and_voided_sales, [("popcorn-a", 1, -1, 0)]),
        ("ledger-product", new_product_zero_baseline, [("popcorn-b", -1, -2, 0)]),
        ("ledger-we-owe", reopened_mixed_we_owe, [("popcorn-a", -1, 1, 0)]),
    )
    for label, build, expected_adjustments in scenarios:
        lane = _lane(delta_world, label)
        out = build(lane)
        event_id = str(out["event"])
        assert _adjustments(delta_world, lane) == expected_adjustments, (label, _ledger(delta_world, lane))
        _reconcile(delta_world, lane)

        versions = sorted(fm.finalization_rows(event_id), key=lambda row: int(row[fm.VERSION_NUMBER_ATTRIBUTE]))
        assert [int(row[fm.VERSION_NUMBER_ATTRIBUTE]) for row in versions] == [1, 2], (label, versions)
        for finalization in versions:
            finalization_id = str(finalization[fm.FINALIZATION_ID_ATTRIBUTE])
            assert fm.finalization_return_line_rows(event_id, finalization_id), (label, finalization_id)

        removed = clean_finalization_lane(
            delta_world["units"],
            delta_world["unit_campaigns"],
            delta_world["catalogs"],
            delta_world["show_and_sells"],
            delta_world["inventory"],
            lane=lane,
        )
        assert removed["inventory"] > 0 and removed["scopedTotals"] > 0, (label, removed)
        assert campaign_balances(lane.lane_campaign) == {}, (label, campaign_balances(lane.lane_campaign))
