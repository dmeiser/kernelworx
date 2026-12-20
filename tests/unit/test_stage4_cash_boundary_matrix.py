from __future__ import annotations

from typing import Any, Dict, List

import pytest

from src.handlers.show_and_sell_operations import (
    CREATE_SALE_FIELD,
    SHOW_AND_SELL_SALES_FIELD,
)
from src.handlers.unit_operations import (
    CREATE_PAYMENT_METHOD_FIELD,
)
from src.utils import inventory_models as inv
from src.utils import show_and_sell_models as ssm
from src.utils import show_and_sell_sale_models as sm
from tests.unit.show_sell_fixtures import assert_is_error, dispatch_unit_event, unit_operation_event
from tests.unit.show_sell_stage4_fixtures import (
    ACTUAL_CASH_CENTS,
    ADMIN,
    BUTTER,
    CASH_ADJUSTMENT_CENTS,
    CASH_ADJUSTMENT_REASON,
    CASH_EXPLANATION,
    CHOCOLATE,
    DEFAULT_LANE,
    SalesLane,
    assign_stock,
    attempt_sale,
    blocked_sales,
    create_church_on_elm,
    enable_we_owe,
    event_version,
    product_rows,
    record_stock,
    sales_evidence,
    seed_sales_lane,
    stock_picture,
)

SAM_SPLIT_NOTE = "$10 cash + $10 Venmo"

QUINN_NOTE = "Apple Pay; Kernel reimbursed unit by Venmo"

SNAPSHOT_FIELDS = {"methodCode", "displayName", "otherDetails"}


@pytest.fixture
def desk(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    inventory_table: Any,
    show_and_sells_table: Any,
) -> Dict[str, Any]:
    seed_sales_lane(units_table, unit_campaigns_table, catalogs_table, lane=DEFAULT_LANE)
    event_id = create_church_on_elm(DEFAULT_LANE)
    record_stock(DEFAULT_LANE)
    assign_stock(event_id, DEFAULT_LANE)
    blocked = blocked_sales(event_id, DEFAULT_LANE)
    enable_we_owe(event_id, DEFAULT_LANE)

    nora = _ok(
        attempt_sale(
            event_id,
            key="sale-nora",
            buyer="Nora Cash",
            lines=[{"productId": CHOCOLATE, "immediateQty": 1, "weOweQty": 0}],
        )
    )
    quinn = _ok(
        attempt_sale(
            event_id,
            key="sale-quinn",
            buyer="Quinn WeOwe",
            lines=[{"productId": CHOCOLATE, "immediateQty": 1, "weOweQty": 2}],
            method="OTHER",
            other_details=QUINN_NOTE,
        )
    )
    sam = _ok(
        attempt_sale(
            event_id,
            key="sale-sam",
            buyer="Sam Split",
            lines=[{"productId": BUTTER, "immediateQty": 1, "weOweQty": 0}],
            method="OTHER",
            other_details=SAM_SPLIT_NOTE,
        )
    )
    return {
        "units": units_table,
        "unit_campaigns": unit_campaigns_table,
        "catalogs": catalogs_table,
        "inventory": inventory_table,
        "show_and_sells": show_and_sells_table,
        "eventId": event_id,
        "blocked": blocked,
        "sales": {"nora": nora, "quinn": quinn, "sam": sam},
    }


def _ok(payload: Any) -> Dict[str, Any]:
    assert isinstance(payload, dict) and not payload.get("__isError"), f"expected success, got {payload!r}"
    return payload


def _turn(field: str, mutation: Dict[str, Any]) -> Any:
    return dispatch_unit_event(unit_operation_event(field, ADMIN, input=mutation), None)


def _sale_turn(mutation: Dict[str, Any]) -> Any:
    return _turn(CREATE_SALE_FIELD, mutation)


def _sales_page(desk_state: Dict[str, Any], **arguments: Any) -> Dict[str, Any]:
    return _ok(
        dispatch_unit_event(
            unit_operation_event(
                SHOW_AND_SELL_SALES_FIELD, ADMIN, arguments={"showAndSellId": desk_state["eventId"], **arguments}
            ),
            None,
        )
    )


def _drawer(desk_state: Dict[str, Any]) -> int:
    return sum(int(item["expectedCashCents"]) for item in _sales_page(desk_state)["items"])


def _stored_rows(desk_state: Dict[str, Any]) -> List[Dict[str, Any]]:
    return sm.event_sale_rows(str(desk_state["eventId"]))


def _cash_named(names: Any) -> List[str]:
    return sorted(name for name in names if "cash" in str(name).lower())


def _movements(desk_state: Dict[str, Any], product_id: str) -> List[Dict[str, Any]]:
    rows = product_rows(desk_state["inventory"], DEFAULT_LANE.sales_campaign, product_id)
    return [row for row in rows if row.get("entityType") == inv.MOVEMENT_ENTITY_TYPE]


def _by_buyer(desk_state: Dict[str, Any], buyer: str) -> Dict[str, Any]:
    matches = [
        sm.sale_payload(row) for row in _stored_rows(desk_state) if str(row.get(sm.BUYER_NAME_ATTRIBUTE) or "") == buyer
    ]
    assert len(matches) == 1, f"{buyer} owes exactly one sale: {[m['buyerName'] for m in matches]}"
    return matches[0]


def test_a_split_payment_is_one_sale_row_whose_note_is_the_only_record_of_the_split(desk: Dict[str, Any]) -> None:
    sam = _by_buyer(desk, "Sam Split")
    assert sam["paymentMethodSnapshot"] == {
        "methodCode": "OTHER",
        "displayName": "Other",
        "otherDetails": SAM_SPLIT_NOTE,
    }, "the note is stored verbatim, and it is the only place the split exists"
    assert sam["totalCents"] == 2_000 and sam["expectedCashCents"] == 0
    assert len(sam["lineItems"]) == 1, "a split payment never splits the line either"
    line = sam["lineItems"][0]
    assert (line["productId"], line["immediateQty"], line["weOweQty"], line["subtotalCents"]) == (
        BUTTER,
        1,
        0,
        2_000,
    )

    stored = next(row for row in _stored_rows(desk) if row[sm.SALE_ID_ATTRIBUTE] == sam["saleId"])
    assert _cash_named(stored) == [], "CASH-02: no cash-portion field is added to the sale — not even a zero"
    assert set(stored[sm.PAYMENT_SNAPSHOT_ATTRIBUTE]) == SNAPSHOT_FIELDS

    butter = _movements(desk, BUTTER)
    assert [str(row[inv.MOVEMENT_TYPE_ATTRIBUTE]) for row in butter] == [
        "RECEIPT",
        "EVENT_ASSIGN",
        inv.EVENT_IMMEDIATE_SALE,
    ]
    immediate = [row for row in butter if row[inv.MOVEMENT_TYPE_ATTRIBUTE] == inv.EVENT_IMMEDIATE_SALE]
    assert len(immediate) == 1 and int(immediate[0][inv.KERNEL_PHYSICAL_DELTA]) == -1
    assert stock_picture(desk["inventory"], DEFAULT_LANE.sales_campaign, BUTTER)["kernelPhysicalQty"] == 0


def test_the_desk_cannot_send_a_cash_portion_for_a_split(desk: Dict[str, Any]) -> None:
    refused_note = assert_is_error(
        _sale_turn(
            {
                "showAndSellId": desk["eventId"],
                "saleAt": DEFAULT_LANE.moment(30),
                "lineItems": [{"productId": CHOCOLATE, "immediateQty": 1, "weOweQty": 0}],
                "paymentMethodCode": "CASH",
                "otherDetails": "$10 of it cash, the rest in a pocket",
                "version": {"expectedVersion": event_version(str(desk["eventId"]))},
                "idempotency": {"idempotencyKey": DEFAULT_LANE.key("sale-cash-note")},
            }
        ),
        "INVALID_INPUT",
    )
    assert "otherDetails" in refused_note["message"], refused_note["message"]

    blank_note = assert_is_error(
        attempt_sale(
            desk["eventId"],
            key="sale-blank-note",
            buyer="Tess Tender",
            lines=[{"productId": CHOCOLATE, "immediateQty": 1, "weOweQty": 0}],
            method="OTHER",
            other_details="   ",
        ),
        "INVALID_INPUT",
    )
    assert "otherDetails" in blank_note["message"], blank_note["message"]

    assert len(_stored_rows(desk)) == 3, "neither attempt wrote a row"
    assert _drawer(desk) == 2_500, "and neither moved the drawer"


def test_expected_cash_is_25_of_the_120_pool_the_lane_made(desk: Dict[str, Any]) -> None:
    page = _sales_page(desk)
    per_sale = sorted(
        (
            str(item["buyerName"]),
            str(item["paymentMethodSnapshot"]["methodCode"]),
            int(item["totalCents"]),
            int(item["expectedCashCents"]),
        )
        for item in page["items"]
    )
    assert per_sale == [
        ("Nora Cash", "CASH", 2_500, 2_500),
        ("Quinn WeOwe", "OTHER", 7_500, 0),
        ("Sam Split", "OTHER", 2_000, 0),
    ]
    assert _drawer(desk) == 2_500 == 25 * 100, "the plan's $25, reached by adding what the server answered"

    assert _cash_named(page.keys()) == [], page.keys()
    assert _cash_named(page["items"][0].keys()) == ["expectedCashCents"]

    evidence = sales_evidence(desk["inventory"], desk["show_and_sells"], str(desk["eventId"]))
    assert evidence["poolCents"] == 12_000 and evidence["expectedCashCents"] == 2_500
    assert evidence["movementViolations"] == []


def test_notes_about_money_and_a_name_that_says_cash_neither_put_money_in_the_drawer(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    inventory_table: Any,
    show_and_sells_table: Any,
) -> None:
    lane = SalesLane.new("SS-SM-07", lane_id="L02")
    seed_sales_lane(units_table, unit_campaigns_table, catalogs_table, lane=lane)
    event_id = create_church_on_elm(lane)
    record_stock(lane)
    assign_stock(event_id, lane)

    created = _ok(
        _turn(
            CREATE_PAYMENT_METHOD_FIELD,
            {
                "unitId": lane.pack,
                "displayName": "Cash at the door",
                "idempotency": {"idempotencyKey": lane.key("payment-method-cash-door")},
            },
        )
    )
    named_cash = _ok(
        attempt_sale(
            event_id,
            lane=lane,
            key="sale-named-cash",
            buyer="Ned Named",
            lines=[{"productId": lane.butter, "immediateQty": 1, "weOweQty": 0}],
            method=f"CUSTOM:{created['paymentMethodId']}",
        )
    )
    real_cash = _ok(
        attempt_sale(
            event_id,
            lane=lane,
            key="sale-real-cash",
            buyer="Nora Cash",
            lines=[{"productId": lane.chocolate, "immediateQty": 1, "weOweQty": 0}],
        )
    )

    assert named_cash["sale"]["paymentMethodSnapshot"]["displayName"] == "Cash at the door"
    assert named_cash["sale"]["expectedCashCents"] == 0, "the Unit's wording is not a tender type"
    assert real_cash["sale"]["expectedCashCents"] == 2_500

    desk_state = {"inventory": inventory_table, "show_and_sells": show_and_sells_table, "eventId": event_id}
    assert _drawer(desk_state) == 2_500


def test_a_sale_that_was_refused_contributes_nothing_to_the_drawer(desk: Dict[str, Any]) -> None:
    before = stock_picture(desk["inventory"], DEFAULT_LANE.sales_campaign, CHOCOLATE)
    movements_before = len(_movements(desk, CHOCOLATE))

    refused = assert_is_error(
        attempt_sale(
            desk["eventId"],
            key="sale-too-many",
            buyer="Nina Over",
            lines=[{"productId": CHOCOLATE, "immediateQty": 3, "weOweQty": 0}],
        ),
        "CONFLICT",
    )
    assert "3 asked for, but this event holds" in refused["message"], refused["message"]

    assert len(_stored_rows(desk)) == 3
    assert _drawer(desk) == 2_500
    assert stock_picture(desk["inventory"], DEFAULT_LANE.sales_campaign, CHOCOLATE) == before
    assert len(_movements(desk, CHOCOLATE)) == movements_before


def test_the_adjustment_the_actual_count_and_the_explanation_arrive_with_finalization(
    desk: Dict[str, Any],
) -> None:
    calculated = _drawer(desk)
    adjusted = calculated + CASH_ADJUSTMENT_CENTS
    discrepancy = ACTUAL_CASH_CENTS - adjusted

    assert calculated == 2_500, "$25"
    assert CASH_ADJUSTMENT_CENTS == 1_000 and CASH_ADJUSTMENT_REASON == "Cash portion of Sam Split Other payment"
    assert adjusted == 3_500, "$35"
    assert ACTUAL_CASH_CENTS == 3_400, "$34"
    assert discrepancy == -100, "-$1, and CASH-03 defines it as actual minus adjusted expected"
    assert CASH_EXPLANATION.strip(), "CASH-04: a nonzero discrepancy is finalizable only with an explanation"

    for row in _stored_rows(desk):
        assert _cash_named(row) == [], row
        assert _cash_named(sm.sale_payload(row)) == ["expectedCashCents"]
    event = ssm.event_admin_payload(ssm.load_show_and_sell_or_not_found(str(desk["eventId"])))
    assert _cash_named(event) == []
    assert event["status"] == "ENDED", "the lane stops before finalization, which is what opens reconciliation"
