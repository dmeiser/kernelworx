"""Wave 6.5 (§5.5.6) — the 90-action budget, and what a failed approval leaves behind.

Two claims, both measured on the transaction the deployed resolvers actually stage.

**The budget is real and it is counted on wire actions.** ``MAX_TRANSACTION_ACTIONS`` is 90 —
the deliberate headroom below DynamoDB's 100-item transact cap — and every finalization goes
through ``WritePlan``, which refuses a plan as it is built, not after. The widest event this
stage can admit (19 allocated products, two confirmed Scouts, two cash sales) stages a real
first-approval plan of 87 actions: one marker, one event row, one finalization row, four
actions per product, one snapshot per sale and per confirmed signup, and a credit plus a
Scout-total projection per Scout. The preflight prices the same event at exactly 90 — the plan
plus the three writes a reopen forces the next approval to add — so the guard is not
optimistic and the ceiling is not fictional: an event admitted at the budget has already been
charged for the approval that closes its next reopen.

**Refusals and failures cost nothing.** A source mutation that would leave an event
un-finalizable refuses with the same verdict as an oversized plan (``CONFLICT`` /
``OPERATION_TOO_LARGE``) and writes nothing; the plan counter is a backstop that fires even
when the preflight is disabled; an exception anywhere in plan building means DynamoDB was never
called; and nine service verdicts at the commit boundary — a failed condition, a per-item
throttle, a per-item conflict, a top-level conflict, a throttle, an oversize validation, the
idempotency-marker race, a service fault and a transport fault — each leave the lane exactly as
it was: no cash record, no credit, no snapshot, no stock movement, no balance write, no
obligation touch, no campaign total, no later-event write, and no marker, so the same key
re-runs and lands once.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import botocore.client
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from src.handlers.unit_operations import handle_unit_operation
from src.utils import allocation_models as am
from src.utils import inventory_models as inv
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from src.utils import show_and_sell_sale_models as sm
from src.utils.mutations import MAX_TRANSACTION_ACTIONS, WritePlan
from tests.unit.show_sell_fixtures import catalog_item, seed_show_sell_fixtures, unit_operation_event
from tests.unit.show_sell_stage5_fixtures import (
    ADMIN,
    SCOUT_A,
    SCOUT_B,
    FinalizationLane,
    allocation_of,
    approve,
    arrange_confirmed_work,
    assign,
    campaign_balances,
    create_past_event,
    event_version,
    expected_cash,
    ledger,
    obligation_rows,
    receive_stock,
    reconcile_ledger,
    return_line_numbers,
    seed_finalization_lane,
    sell,
)
from tests.unit.test_stage4_race_matrix import OneReadTwoPlans

#: Wide enough that the widest admitted shape (19 products) and the shape the preflight
#: refuses (20 products) both come out of one catalog.
CATALOG_PRODUCTS = 22

#: The widest event this module admits: 19 allocated products, two confirmed Scouts, two sales.
WIDE_PRODUCTS = 19
WIDE_SCOUTS = 2
WIDE_SALES = 2

FUNDAMENTAL_PLAN = 87


def _client_error(code: str, message: str, reasons: List[Dict[str, Any]] | None = None) -> ClientError:
    response: Dict[str, Any] = {"Error": {"Code": code, "Message": message}}
    if reasons is not None:
        response["CancellationReasons"] = reasons
    return ClientError(response, "TransactWriteItems")


#: The unpatched botocore call, captured once so fault intercepts delegate to the service
#: itself instead of to the previous attempt's intercept.
_REAL_MAKE_API_CALL = botocore.client.BaseClient._make_api_call


class WireFaults:
    """Answer this lane's ``TransactWriteItems`` with a chosen service verdict.

    The fault rides the wire, not the resolver: whatever plan the finalization staged — marker,
    credits, snapshots, stock, totals and a later event's rows together — is what fails, which
    is the only way to prove the failure left none of them behind. ``calls`` is the point of
    order for the failures that never reach the service at all.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, error: Optional[BaseException] = None) -> None:
        self.calls = 0
        original = _REAL_MAKE_API_CALL
        harness = self

        def intercept(client: Any, operation_name: str, params: Any) -> Any:
            if operation_name == "TransactWriteItems":
                harness.calls += 1
                if harness.error is not None:
                    raise harness.error
            return original(client, operation_name, params)

        self.error = error
        monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", intercept)


@pytest.fixture
def budget_world(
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


# --- Lanes, turns, audits ---------------------------------------------------------


def _turn(field: str, mutation: Dict[str, Any], caller: str = ADMIN) -> Any:
    return handle_unit_operation(unit_operation_event(field, caller, input=mutation), None)


def _wide_lane(budget_world: Dict[str, Any], label: str) -> FinalizationLane:
    """A lane whose catalog carries more than the widest event this module prices."""
    lane = FinalizationLane.new(label)
    seed_finalization_lane(budget_world["units"], budget_world["unit_campaigns"], budget_world["catalogs"], lane=lane)
    budget_world["catalogs"].put_item(
        Item=catalog_item(
            lane.catalog_id,
            f"Budget Catalog {lane.data_id}",
            owner=ADMIN,
            products=[
                {
                    "productId": _product_id(lane, index),
                    "productName": f"Box {index}",
                    "description": f"Budget product {index}",
                    "price": "25.00",
                    "sortOrder": index,
                }
                for index in range(1, CATALOG_PRODUCTS + 1)
            ],
        )
    )
    return lane


def _product_id(lane: FinalizationLane, index: int) -> str:
    return f"{lane.catalog_id}#p{index:02d}"


def _receive(budget_world: Dict[str, Any], lane: FinalizationLane, index: int, quantity: int = 1) -> None:
    """Put boxes into the lane's Unit Campaign, one product at a time."""
    answer = _turn(
        "recordInventoryReceipt",
        {
            "unitCampaignId": lane.lane_campaign,
            "productId": _product_id(lane, index),
            "quantity": quantity,
            "idempotency": {"idempotencyKey": lane.key(f"receive-{index}")},
        },
    )
    assert not (isinstance(answer, dict) and answer.get("__isError")), answer


def _wide_event(budget_world: Dict[str, Any], label: str, *, products: int, sales: int) -> Dict[str, Any]:
    """One ended event: ``products`` boxes allocated one per product, ``sales`` of them sold."""
    lane = _wide_lane(budget_world, label)
    event_id = create_past_event(lane, label=label)
    arrange_confirmed_work(event_id, {SCOUT_A: 60, SCOUT_B: 60}, lane=lane, label=label)
    for index in range(1, products + 1):
        _receive(budget_world, lane, index)
    assign(event_id, {_product_id(lane, index): 1 for index in range(1, products + 1)}, lane=lane, label="assign-all")
    for index in range(sales):
        sell(
            event_id, [(_product_id(lane, index + 1), 1, 0)], lane=lane, label=f"sale-{index}", sale_at_step=-70 - index
        )
    return {
        "lane": lane,
        "event": event_id,
        "products": [_product_id(lane, index) for index in range(1, products + 1)],
        "sales": sales,
    }


def _approval_mutation(budget_world: Dict[str, Any], shape: Dict[str, Any], key: str) -> Dict[str, Any]:
    """The approval this event's own read answers — same body on every attempt.

    Every product is answered at its expected return, so an attempt that fails for a transport
    or budget reason is not also a stock variance, and the retry re-sends exactly what the first
    attempt sent.
    """
    lane: FinalizationLane = shape["lane"]
    event_id = shape["event"]
    return {
        "showAndSellId": event_id,
        "returns": [
            {"productId": product_id, "actualQty": 0 if index < shape["sales"] else 1}
            for index, product_id in enumerate(shape["products"])
        ],
        "cash": {"actualCashCents": expected_cash(event_id)},
        "roundingAssignments": [],
        "version": {"expectedVersion": event_version(event_id)},
        "idempotency": {"idempotencyKey": lane.key(key)},
    }


def _row_kind(key: str) -> str:
    """Which kind of row a staged wire action writes, by its sort key."""
    if key.startswith("IDEM#"):
        return "marker"
    if key == "METADATA":
        return "eventRow"
    if key == "SHOW_AND_SELL_TOTAL":
        return "campaignTotal"
    if key.startswith("CREDIT#"):
        return "credit"
    if "#SALE#" in key:
        return "saleSnapshot"
    if "#WORK#" in key:
        return "workSnapshot"
    if "#RETURN#" in key:
        return "returnLine"
    if "#MOVEMENT#" in key:
        return "movement"
    if key.endswith("#BALANCE"):
        return "balance"
    if "#EVENT#" in key:
        return "allocation"
    if key.startswith("FINALIZATION#"):
        return "finalizationRow"
    raise AssertionError(f"unmapped row kind in a staged plan: {key}")


def _composition(plan: List[Dict[str, Any]]) -> Dict[str, int]:
    """What a staged plan is made of, counted off the wire actions themselves.

    The budget is a count of ``TransactWriteItems`` actions, so the composition comes from the
    staged items — never from the lengths of the caller's input lists. The widest event's plan
    asserts this dict exactly, and its counts sum to the plan's length, so an action this map
    does not name cannot slip past the budget claim.
    """
    counts: Dict[str, int] = {}
    for entry in plan:
        for action, body in entry.items():
            key = body.get("Key", {}).get("sk", {}).get("S") or (body.get("Item") or {}).get("sk", {}).get("S") or ""
            kind = _row_kind(str(key))
            counts[kind] = counts.get(kind, 0) + 1
    return counts


def _estimate(products: int, *, re_approval: Optional[int] = None) -> int:
    return am.minimum_finalization_action_count(
        products,
        confirmed_work_rows=WIDE_SCOUTS,
        participating_scouts=WIDE_SCOUTS,
        sale_count=WIDE_SALES,
        we_owe_count=0,
        re_approval_credit_count=re_approval,
    )


def _totals(budget_world: Dict[str, Any]) -> List[str]:
    return sorted(
        f"{row['pk']}|{row['sk']}|{row.get(fm.APPROVED_AMOUNT_CENTS_ATTRIBUTE)}|{row.get('version')}"
        for row in budget_world["unit_campaigns"].scan()["Items"]
        if str(row.get("sk")) == fm.SHOW_AND_SELL_TOTAL_SK
    )


def _allocations(budget_world: Dict[str, Any], lane: FinalizationLane) -> List[Tuple[str, int, int, int, int]]:
    rows = [row for row in budget_world["inventory"].scan()["Items"] if "#EVENT#" in str(row.get("sk"))]
    return sorted(
        (
            str(row["sk"]),
            int(row[inv.ALLOCATED_QTY]),
            int(row[inv.SOLD_QTY]),
            int(row[inv.RELEASED_QTY]),
            int(row["version"]),
        )
        for row in rows
    )


def _obligations(budget_world: Dict[str, Any], event_id: str) -> List[Tuple[str, int, int, int]]:
    return sorted(
        (
            str(row["sk"]),
            int(row[sm.ORIGINAL_QTY_ATTRIBUTE]),
            int(row[sm.FULFILLED_QTY_ATTRIBUTE]),
            int(row[sm.VERSION_ATTRIBUTE]),
        )
        for row in obligation_rows(event_id)
    )


def _finalization_rows(budget_world: Dict[str, Any]) -> List[str]:
    """The approval's own record: status, pool, and the cash reconciliation it froze.

    Only the version row itself — its three kinds of child row are counted under snapshots.
    """
    return sorted(
        (
            f"{row['sk']}|{row.get(fm.STATUS_ATTRIBUTE)}|{row.get(fm.WHOLE_POOL_CENTS_ATTRIBUTE)}"
            f"|{row['cash'].get(fm.ACTUAL_CASH_CENTS_ATTRIBUTE) if isinstance(row.get('cash'), dict) else ''}"
        )
        for row in budget_world["show_and_sells"].scan()["Items"]
        if str(row.get("sk", "")).startswith("FINALIZATION#") and str(row["sk"]).count("#") == 1
    )


def _markers(budget_world: Dict[str, Any]) -> List[str]:
    return sorted(
        f"{row['sk']}|{row.get('status')}"
        for row in budget_world["show_and_sells"].scan()["Items"]
        if str(row.get("pk", "")).startswith("IDEM#")
    )


def _lane_audit(budget_world: Dict[str, Any], lane: FinalizationLane, event_ids: List[str]) -> Dict[str, Any]:
    """Every row kind an approval can write, as one comparable value.

    Cash rides inside the finalization row; the audit names the finalization rows, their
    status and their pool, so a plan that half-committed could not hide a cash record.
    """
    return {
        "finalizationRows": _finalization_rows(budget_world),
        "credits": sorted(
            f"{row['sk']}|{row.get(fm.STATUS_ATTRIBUTE)}|{row.get(fm.AMOUNT_CENTS_ATTRIBUTE)}"
            for row in budget_world["show_and_sells"].scan()["Items"]
            if str(row.get("sk")).startswith("CREDIT#")
        ),
        "snapshots": sorted(
            str(row["sk"])
            for row in budget_world["show_and_sells"].scan()["Items"]
            if "#SALE#" in str(row.get("sk", ""))
            or "#WORK#" in str(row.get("sk", ""))
            or "#RETURN#" in str(row.get("sk", ""))
        ),
        "campaignTotals": _totals(budget_world),
        "movements": ledger(budget_world["inventory"], lane.lane_campaign),
        "allocations": _allocations(budget_world, lane),
        "balances": campaign_balances(lane.lane_campaign),
        "obligations": _obligations(budget_world, event_ids[0]),
        "events": {event_id: _event_state(event_id) for event_id in event_ids},
        "markers": _markers(budget_world),
    }


def _event_state(event_id: str) -> Dict[str, Any]:
    row = ssm.load_show_and_sell_or_not_found(event_id)
    return {
        "status": str(row[ssm.STATUS_ATTRIBUTE]),
        "version": int(row[ssm.VERSION_ATTRIBUTE]),
        "approvedFinalizationId": str(row.get(ssm.APPROVED_FINALIZATION_ID_ATTRIBUTE) or ""),
        "latestFinalizationId": str(row.get(ssm.LATEST_FINALIZATION_ID_ATTRIBUTE) or ""),
    }


# --- The budget, counted on the real plan ----------------------------------------


def test_the_widest_admitted_event_approves_in_one_transaction_under_the_budget(
    budget_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """19 products, two Scouts, two sales: 87 real actions, priced by the preflight at 90.

    The composition is counted off the staged items — one marker, one event row, one
    finalization row, four actions per allocated product (release, balance, return line,
    movement), one snapshot per sale and per confirmed signup, and a credit plus a Scout-total
    projection per Scout — and the plan then commits as one transaction against the service.
    The preflight's 90 is this plan plus exactly the three writes a reopen forces the next
    approval to add: the guard charges an event for the approval that closes its next reopen,
    which is why nothing here is left stranded.
    """
    shape = _wide_event(budget_world, "budget-wide", products=WIDE_PRODUCTS, sales=WIDE_SALES)
    lane, event_id = shape["lane"], shape["event"]

    harness = OneReadTwoPlans(monkeypatch)
    plan = harness.stage(lambda: _turn("finalizeShowAndSell", _approval_mutation(budget_world, shape, "fin")))

    assert _composition(plan) == {
        "marker": 1,
        "eventRow": 1,
        "finalizationRow": 1,
        "allocation": WIDE_PRODUCTS,
        "balance": WIDE_PRODUCTS,
        "returnLine": WIDE_PRODUCTS,
        "movement": WIDE_PRODUCTS,
        "saleSnapshot": WIDE_SALES,
        "workSnapshot": WIDE_SCOUTS,
        "credit": WIDE_SCOUTS,
        "campaignTotal": WIDE_SCOUTS,
    }, _composition(plan)
    staged = 3 + 4 * WIDE_PRODUCTS + WIDE_SALES + WIDE_SCOUTS + 2 * WIDE_SCOUTS
    assert len(plan) == staged == FUNDAMENTAL_PLAN, len(plan)
    assert staged <= MAX_TRANSACTION_ACTIONS, staged

    estimate = _estimate(WIDE_PRODUCTS)
    assert estimate == staged + am.reopen_retirement_actions(WIDE_SCOUTS) == MAX_TRANSACTION_ACTIONS, (
        estimate,
        staged,
    )

    assert harness.race([plan])["committed"] == 1
    state = _event_state(event_id)
    assert state["status"] == ssm.STATUS_FINALIZED, state
    finalization_id = state["approvedFinalizationId"]
    assert finalization_id == state["latestFinalizationId"] != ""
    assert len(fm.finalization_return_line_rows(event_id, finalization_id)) == WIDE_PRODUCTS
    credits = fm.finalization_credit_rows(event_id, finalization_id)
    assert len(credits) == WIDE_SCOUTS
    assert sum(int(row[fm.AMOUNT_CENTS_ATTRIBUTE]) for row in credits) == 2 * 2500
    assert len(_totals(budget_world)) == WIDE_SCOUTS
    assert return_line_numbers(event_id, {"finalizationId": finalization_id})[f"p{1:02d}"] == (1, 0, 0, 0, -1)
    reconcile_ledger(budget_world["inventory"], lane.lane_campaign)


def test_the_budgets_headroom_is_the_reopen_an_event_is_always_one_mutation_away_from(
    budget_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The extra 3 actions are not arithmetic padding: they are the supersede writes a re-approval carries.

    Reopening the widest admitted event and approving it again stages a plan that retires the
    suspended version and every credit it published — the finalization row and the credit rows
    appear twice — and stays inside the same 90 the preflight charged. An event admitted at
    exactly the budget could not otherwise afford the approval that closes its own reopen.
    """
    shape = _wide_event(budget_world, "budget-reopen", products=WIDE_PRODUCTS, sales=WIDE_SALES)
    lane, event_id = shape["lane"], shape["event"]
    approved = approve(
        event_id,
        lane=lane,
        returns=[(product_id, 0 if index < WIDE_SALES else 1) for index, product_id in enumerate(shape["products"])],
        actual_cash_cents=expected_cash(event_id),
        label="ap",
    )
    finalization_id = str(approved["finalization"][fm.FINALIZATION_ID_ATTRIBUTE])

    reopened = _turn(
        "reopenShowAndSell",
        {
            "showAndSellId": event_id,
            "reason": "the widest event is reopened like any other",
            "version": {"expectedVersion": event_version(event_id)},
            "idempotency": {"idempotencyKey": lane.key("reopen")},
        },
    )
    assert isinstance(reopened, dict) and not reopened.get("__isError"), reopened

    harness = OneReadTwoPlans(monkeypatch)
    plan = harness.stage(lambda: _turn("finalizeShowAndSell", _approval_mutation(budget_world, shape, "re-fin")))
    composition = _composition(plan)
    assert composition["finalizationRow"] == 2, composition
    assert composition["credit"] == 2 * WIDE_SCOUTS, composition
    assert len(plan) <= MAX_TRANSACTION_ACTIONS, len(plan)
    assert len(plan) <= _estimate(WIDE_PRODUCTS, re_approval=WIDE_SCOUTS) == MAX_TRANSACTION_ACTIONS, len(plan)

    assert harness.race([plan])["committed"] == 1
    state = _event_state(event_id)
    assert state["approvedFinalizationId"] != finalization_id, "the re-approval published a second version"
    superseded = next(
        row
        for row in budget_world["show_and_sells"].scan()["Items"]
        if str(row.get("sk")) == f"FINALIZATION#{finalization_id}"
    )
    assert str(superseded[fm.STATUS_ATTRIBUTE]) == "SUPERSEDED", superseded
    assert {str(row[fm.STATUS_ATTRIBUTE]) for row in fm.finalization_credit_rows(event_id, finalization_id)} == {
        "SUPERSEDED"
    }
    reconcile_ledger(budget_world["inventory"], lane.lane_campaign)


# --- Preflight refusals write nothing -------------------------------------------


def test_a_source_mutation_that_would_strand_the_event_refuses_and_writes_nothing(
    budget_world: Dict[str, Any],
) -> None:
    """The 20th product needs 94 actions and a 3rd sale needs 91: both are refused before a write.

    This is §8.10's admission rule seen from the mutation that grows the event — assignment and
    sale entry price the same finalization the approval will later stage. The verdict is the
    plan-size verdict (``CONFLICT`` / ``OPERATION_TOO_LARGE``, with the counts named), and the
    audit says the refusal cost nothing: the allocation set, the ledger, the balances, the
    obligations, the event rows and the markers are all exactly what they were, so the event is
    still finalizable and the refused key is still free.
    """
    shape = _wide_event(budget_world, "budget-refuse", products=WIDE_PRODUCTS, sales=WIDE_SALES)
    lane, event_id = shape["lane"], shape["event"]

    _turn(
        "recordInventoryReceipt",
        {
            "unitCampaignId": lane.lane_campaign,
            "productId": _product_id(lane, WIDE_PRODUCTS + 1),
            "quantity": 1,
            "idempotency": {"idempotencyKey": lane.key("receive-20")},
        },
    )

    # Stock for a 20th product is legal; only admitting it to the event would strand it.
    before = _lane_audit(budget_world, lane, [event_id])

    refused_assign = _turn(
        "assignShowAndSellInventory",
        {
            "showAndSellId": event_id,
            "items": [{"productId": _product_id(lane, WIDE_PRODUCTS + 1), "quantity": 1}],
            "version": {"expectedVersion": event_version(event_id)},
            "idempotency": {"idempotencyKey": lane.key("assign-20")},
        },
    )
    assert isinstance(refused_assign, dict) and refused_assign.get("__isError"), refused_assign
    assert refused_assign["errorCode"] == "CONFLICT", refused_assign
    # The wire payload is ``errorCode`` + ``message``; the preflight's message names both counts,
    # so the refusal says what the approval would have needed and what one transaction allows.
    assert (
        f"would need {_estimate(WIDE_PRODUCTS + 1)} actions to finalize, over the {MAX_TRANSACTION_ACTIONS}"
        in refused_assign["message"]
    ), refused_assign

    refused_sale = _turn(
        "createShowAndSellSale",
        {
            "showAndSellId": event_id,
            "saleAt": lane.moment(-65),
            "lineItems": [{"productId": _product_id(lane, WIDE_PRODUCTS), "immediateQty": 1, "weOweQty": 0}],
            "paymentMethodCode": "CASH",
            "version": {"expectedVersion": event_version(event_id)},
            "idempotency": {"idempotencyKey": lane.key("sale-3")},
        },
    )
    assert isinstance(refused_sale, dict) and refused_sale.get("__isError"), refused_sale
    assert refused_sale["errorCode"] == "CONFLICT", refused_sale
    assert "would need 91 actions to finalize, over the 90" in refused_sale["message"], refused_sale

    assert _lane_audit(budget_world, lane, [event_id]) == before, "a budget refusal wrote nothing anywhere"
    assert _event_state(event_id)["status"] == ssm.STATUS_SCHEDULED, _event_state(event_id)

    published = _turn("finalizeShowAndSell", _approval_mutation(budget_world, shape, "fin"))
    assert isinstance(published, dict) and not published.get("__isError"), published
    assert _event_state(event_id)["status"] == ssm.STATUS_FINALIZED
    reconcile_ledger(budget_world["inventory"], lane.lane_campaign)


def test_the_plan_counter_refuses_an_oversized_approval_even_with_the_preflight_disabled(
    budget_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two independent guards: disable the preflight and the write plan still refuses at 91.

    The 20-product approval would stage 91 actions. With
    :func:`allocation_models.require_finalization_feasible` replaced by a no-op — a fault
    injected into the guard, not a product path — the refusal comes from ``WritePlan`` counting
    real actions as they are staged, before a single DynamoDB call. The verdict and its details
    are the caller's contract either way, and nothing was written: the service was never asked.
    """
    shape = _wide_event(budget_world, "budget-backstop", products=WIDE_PRODUCTS, sales=WIDE_SALES)
    lane, event_id = shape["lane"], shape["event"]

    monkeypatch.setattr(am, "require_finalization_feasible", lambda *args, **kwargs: None)
    _receive(budget_world, lane, WIDE_PRODUCTS + 1)
    assigned = _turn(
        "assignShowAndSellInventory",
        {
            "showAndSellId": event_id,
            "items": [{"productId": _product_id(lane, WIDE_PRODUCTS + 1), "quantity": 1}],
            "version": {"expectedVersion": event_version(event_id)},
            "idempotency": {"idempotencyKey": lane.key("assign-20")},
        },
    )
    assert isinstance(assigned, dict) and not assigned.get("__isError"), assigned

    shape["products"].append(_product_id(lane, WIDE_PRODUCTS + 1))
    before = _lane_audit(budget_world, lane, [event_id])

    # Count the actions the plan really staged: the budget is a count of wire actions, and the
    # 91st is where WritePlan stops the plan.
    adds = {"n": 0}
    original_add = WritePlan.add

    def counting_add(self: Any, action: str, item: Dict[str, Any]) -> None:
        adds["n"] += 1
        original_add(self, action, item)

    monkeypatch.setattr(WritePlan, "add", counting_add)
    fault = WireFaults(monkeypatch)
    refused = _turn("finalizeShowAndSell", _approval_mutation(budget_world, shape, "fin-20"))
    assert isinstance(refused, dict) and refused.get("__isError"), refused
    assert refused["errorCode"] == "CONFLICT", refused
    assert "too large for one atomic write" in refused["message"], refused
    assert adds["n"] == FUNDAMENTAL_PLAN + 4 == MAX_TRANSACTION_ACTIONS + 1, adds
    assert fault.calls == 0, "the plan was refused while it was being built — the service never saw it"
    assert _lane_audit(budget_world, lane, [event_id]) == before

    assert len(_allocations(budget_world, lane)) == WIDE_PRODUCTS + 1, (
        "the 20th allocation did land; only the approval is refused"
    )
    reconcile_ledger(budget_world["inventory"], lane.lane_campaign)


def test_an_exception_halfway_through_plan_building_leaves_the_lane_untouched(
    budget_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plan is complete before it runs, so a crash while staging it cannot half-write anything.

    ``WritePlan`` stages every action and the runner submits the list once, which is what makes
    atomicity a property of the code and not of DynamoDB's luck. Fault injected: the 12th staged
    action raises. The turn dies before the service is called, and every row kind the approval
    would have written — cash, credits, snapshots, stock, obligations, totals, the later event —
    is exactly as it was.
    """
    shape = _wide_event(budget_world, "budget-crash", products=4, sales=2)
    lane, event_id = shape["lane"], shape["event"]
    before = _lane_audit(budget_world, lane, [event_id])

    original_add = WritePlan.add
    calls = {"n": 0}

    def exploding_add(self: Any, action: str, item: Dict[str, Any]) -> None:
        calls["n"] += 1
        if calls["n"] == 12:
            raise RuntimeError("injected: plan building failed")
        original_add(self, action, item)

    monkeypatch.setattr(WritePlan, "add", exploding_add)
    fault = WireFaults(monkeypatch)
    crashed = _turn("finalizeShowAndSell", _approval_mutation(budget_world, shape, "fin"))
    assert isinstance(crashed, dict) and crashed.get("__isError") and crashed["errorCode"] == "INTERNAL_ERROR", crashed
    assert calls["n"] == 12, calls
    assert fault.calls == 0, "nothing reached DynamoDB"
    monkeypatch.setattr(WritePlan, "add", original_add)

    assert _lane_audit(budget_world, lane, [event_id]) == before
    published = _turn("finalizeShowAndSell", _approval_mutation(budget_world, shape, "fin"))
    assert isinstance(published, dict) and not published.get("__isError"), published
    assert _event_state(event_id)["status"] == ssm.STATUS_FINALIZED
    reconcile_ledger(budget_world["inventory"], lane.lane_campaign)


# --- Injected service failures ---------------------------------------------------


def test_every_service_failure_at_the_commit_boundary_leaves_zero_partial_writes(
    budget_world: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nine verdicts, nine unchanged audits, one commit at the end — on the same idempotency key.

    The event is deliberately shaped so the plan carries every kind of row §5.5.6 names: cash on
    the finalization record, credits, sale and work snapshots, stock movements and balances,
    We Owe obligations to condition-check, campaign totals, and a later event's allocation and
    metadata rows for the automatic reduction. Each service verdict — a failed condition, a
    per-item throttle, a per-item transaction conflict, a top-level conflict, a top-level
    throttle, an oversize validation, the marker race, a service fault and a transport fault —
    cancels the whole transaction, and after each one the audit is byte-identical: no cash, no
    credit, no snapshot, no movement, no balance write, no obligation change, no total, no
    later-event row, and no marker. Because no marker landed, the same key is not a phantom
    answer: it re-runs, and the tenth attempt is the one that commits.
    """
    lane = FinalizationLane.new("budget-failures")
    seed_finalization_lane(budget_world["units"], budget_world["unit_campaigns"], budget_world["catalogs"], lane=lane)
    morning = create_past_event(lane, label="morning", start_step=-300, end_step=-240, we_owe=True)
    afternoon = create_past_event(lane, label="afternoon", start_step=-120, end_step=-60)
    arrange_confirmed_work(
        morning, {SCOUT_A: 60, SCOUT_B: 30}, lane=lane, label="morning", start_step=-300, end_step=-240
    )
    receive_stock(lane, product_a=4)
    assign(morning, {lane.product_a: 3}, lane=lane, label="morning-assign")
    assign(afternoon, {lane.product_a: 3}, lane=lane, label="afternoon-assign")
    sell(morning, [(lane.product_a, 1, 0)], lane=lane, label="cash-sale", sale_at_step=-260)
    sell(morning, [(lane.product_a, 1, 1)], lane=lane, label="mixed-sale", sale_at_step=-250, buyer="Buyer Cy")
    assert len(obligation_rows(morning)) == 1, obligation_rows(morning)

    mutation = {
        "showAndSellId": morning,
        "returns": [{"productId": lane.product_a, "actualQty": 1}],
        "cash": {"actualCashCents": expected_cash(morning)},
        "roundingAssignments": [],
        "version": {"expectedVersion": event_version(morning)},
        "idempotency": {"idempotencyKey": lane.key("one-key")},
    }
    before = _lane_audit(budget_world, lane, [morning, afternoon])
    marker_item = {
        "pk": {"S": "IDEM#marker#race"},
        "sk": {"S": "IDEM#race-key"},
        "fingerprint": {"S": "sha256:race"},
        "status": {"S": "IN_FLIGHT"},
    }

    # The wire payload is ``errorCode`` + ``message`` (the JS passthrough drops the structured
    # details), so what a Kernel sees is asserted here: the code, and the remedy its message names.
    verdicts: List[Tuple[Exception, str, Optional[str]]] = [
        (
            _client_error(
                "TransactionCanceledException", "Transaction cancelled.", [{"Code": "ConditionalCheckFailed"}]
            ),
            "CONFLICT",
            None,
        ),
        (
            _client_error("TransactionCanceledException", "Transaction cancelled.", [{"Code": "ThrottlingError"}]),
            "RESOURCE_BUSY",
            None,
        ),
        (
            _client_error("TransactionCanceledException", "Transaction cancelled.", [{"Code": "TransactionConflict"}]),
            "RESOURCE_BUSY",
            None,
        ),
        (
            _client_error(
                "TransactionCanceledException",
                "Transaction cancelled.",
                [{"Code": "ConditionalCheckFailed", "Item": marker_item}],
            ),
            "RESOURCE_BUSY",
            "still finishing",
        ),
        (
            _client_error("ValidationException", "Transaction request contains more than 100 items."),
            "CONFLICT",
            "too large",
        ),
        (_client_error("TransactionConflictException", "Transaction conflict."), "RESOURCE_BUSY", None),
        (_client_error("ThrottlingException", "Slow down."), "RESOURCE_BUSY", None),
        (_client_error("InternalServerError", "Internal server error."), "INTERNAL_ERROR", None),
        (EndpointConnectionError(endpoint_url="https://dynamodb.us-east-1.amazonaws.com"), "RESOURCE_BUSY", None),
    ]

    for index, (error, code, message_fragment) in enumerate(verdicts):
        fault = WireFaults(monkeypatch, error)
        answer = _turn("finalizeShowAndSell", mutation)
        assert fault.calls == 1, index
        assert isinstance(answer, dict) and answer.get("__isError"), (index, answer)
        assert answer["errorCode"] == code, (index, answer)
        if message_fragment is not None:
            assert message_fragment in answer["message"], (index, answer)
        assert _lane_audit(budget_world, lane, [morning, afternoon]) == before, f"attempt {index} left partial writes"

    WireFaults(monkeypatch)  # the wire answers normally again; the idempotency key is still unused
    committed = _turn("finalizeShowAndSell", mutation)
    assert isinstance(committed, dict) and not committed.get("__isError"), committed
    state = _event_state(morning)
    assert state["status"] == ssm.STATUS_FINALIZED, state
    assert len(_lane_audit(budget_world, lane, [morning, afternoon])["finalizationRows"]) == 1
    after = _lane_audit(budget_world, lane, [morning, afternoon])
    assert len(after["credits"]) == 2 and all(row.split("|")[1] == "APPROVED" for row in after["credits"]), after[
        "credits"
    ]
    assert len(after["campaignTotals"]) == 2, after["campaignTotals"]
    assert len(after["snapshots"]) == 5, after["snapshots"]  # two sales, two work rows, one return line
    assert after["obligations"] == before["obligations"], (
        "the condition checks read the obligation; they do not move it"
    )
    assert allocation_of(afternoon, lane.product_a) == {"allocatedQty": 2, "soldQty": 0, "releasedQty": 0}, (
        allocation_of(afternoon, lane.product_a)
    )
    assert [row[0] for row in after["movements"]].count("EVENT_AUTO_REDUCE") == 1, after["movements"]
    assert any(row.split("|")[1] == "COMPLETED" for row in after["markers"] if "one-key" in row), after["markers"]
    reconcile_ledger(budget_world["inventory"], lane.lane_campaign)
