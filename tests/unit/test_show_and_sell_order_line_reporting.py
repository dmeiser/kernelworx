from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest

from src.handlers import inventory_operations as inventory_operations_module
from src.handlers.inventory_operations import (
    SCOUT_CAMPAIGN_ORDER_LINES_FIELD,
    UNIT_CAMPAIGN_ORDER_LINES_FIELD,
)
from src.handlers.participant_data import (
    SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
    SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
)
from src.utils.order_fulfillment_models import (
    UNIT_CAMPAIGN_ORDER_SORT_KEY_INDEX,
    iter_unit_campaign_order_rows,
    scout_campaign_has_unindexed_joined_orders,
)
from src.utils.order_keys import build_order_sort_key
from src.utils.pagination import encode_keyset_cursor
from tests.unit.show_sell_fixtures import (
    CREW_529,
    CREW_529_SPRING,
    PACK_3149,
    PACK_3149_FALL,
    PACK_3149_OLD,
    PROFILES,
    account_id,
    assert_is_error,
    dispatch_unit_event,
    order_line_item,
    seed_show_sell_fixtures,
    sold_order_item,
    unit_campaign_membership_item,
    unit_operation_event,
)

DEVON_PROFILE = str(PROFILES["Devon"]["profileId"])
DEVON_CAMPAIGN = str(PROFILES["Devon"]["campaignId"])
EMERY_PROFILE = str(PROFILES["Emery"]["profileId"])
EMERY_CAMPAIGN = str(PROFILES["Emery"]["campaignId"])
RILEY_CAMPAIGN = str(PROFILES["Riley"]["campaignId"])
TAYLOR_CAMPAIGN = str(PROFILES["Taylor"]["campaignId"])

PRODUCT_ONE = "CATALOG#fixture-default#prod-1"
PRODUCT_TWO = "CATALOG#fixture-default#prod-2"

ADMIN_FIELDS = {
    "orderId",
    "campaignId",
    "profileId",
    "unitId",
    "unitCampaignId",
    "customerName",
    "customerPhone",
    "customerAddress",
    "productId",
    "productName",
    "lineItemId",
    "quantity",
    "fulfilledQuantity",
    "pricePerUnitCents",
    "subtotalCents",
    "orderTotalCents",
    "paymentMethod",
    "orderDate",
    "fulfillmentVersion",
}

PARTICIPANT_FIELDS = {
    "orderId",
    "campaignId",
    "profileId",
    "unitId",
    "unitCampaignId",
    "productId",
    "productName",
    "lineItemId",
    "quantity",
    "fulfilledQuantity",
    "pricePerUnitCents",
    "subtotalCents",
    "orderTotalCents",
    "orderDate",
    "fulfillmentVersion",
}

FORBIDDEN_PARTICIPANT_NAMES = {
    "customerName",
    "customerPhone",
    "customerAddress",
    "paymentMethod",
    "notes",
    "status",
    "confirmedBy",
    "confirmedAt",
    "actorAccountId",
    "inventoryMovementId",
    "finalizationId",
}


def _moment(day: int, hour: int = 12) -> str:
    return datetime(2026, 11, day, hour, tzinfo=timezone.utc).isoformat()


def _line(
    *,
    product_id: str = PRODUCT_ONE,
    quantity: int = 4,
    price: Decimal = Decimal("3.50"),
    line_item_id: str = "line-1",
    fulfilled_quantity: int = 0,
) -> Dict[str, Any]:
    return order_line_item(
        product_id=product_id,
        quantity=quantity,
        price=price,
        line_item_id=line_item_id,
        fulfilled_quantity=fulfilled_quantity,
    )


def _legacy_line(*, product_id: str = PRODUCT_ONE) -> Dict[str, Any]:
    return {
        "productId": product_id,
        "productName": "Old Mix",
        "quantity": 2,
        "pricePerUnit": Decimal("2.00"),
        "subtotal": Decimal("4.00"),
    }


def _order(
    owner: str,
    suffix: str,
    *,
    unit_id: Optional[str] = None,
    unit_campaign_id: Optional[str] = None,
    lines: Optional[List[Dict[str, Any]]] = None,
    day: int = 10,
) -> Dict[str, Any]:
    item = sold_order_item(
        owner,
        suffix=suffix,
        unit_id=unit_id,
        unit_campaign_id=unit_campaign_id,
        lines=lines if lines is not None else [_line()],
    )
    item["orderDate"] = _moment(day)
    item["orderSortKey"] = build_order_sort_key(item["orderDate"], item["orderId"])
    item["customerPhone"] = "303-555-0142"
    item["customerAddress"] = {"street": "12 Fixture Way", "city": "Aurora", "state": "CO", "zipCode": "80013"}
    return item


FALL_ORDER = _order(
    "Devon",
    "fall-a",
    unit_id=PACK_3149,
    unit_campaign_id=PACK_3149_FALL,
    lines=[
        _line(line_item_id="line-a1", fulfilled_quantity=2),
        _line(product_id=PRODUCT_TWO, quantity=1, price=Decimal("19.99"), line_item_id="line-a2"),
    ],
    day=10,
)
FALL_ORDER_LATER = _order(
    "Devon",
    "fall-b",
    unit_id=PACK_3149,
    unit_campaign_id=PACK_3149_FALL,
    lines=[_line(line_item_id="line-b1"), _line(product_id=PRODUCT_TWO, line_item_id="line-b2", quantity=2)],
    day=14,
)
SPRING_ORIGIN_ORDER = _order(
    "Devon", "spring", unit_id=PACK_3149, unit_campaign_id=PACK_3149_OLD, lines=[_legacy_line()], day=3
)
SPRING_ORIGIN_ORDER.pop("fulfillmentVersion")
INDEPENDENT_ORDER = _order("Devon", "free", lines=[_line(line_item_id="line-d1")], day=8)
LEGACY_ORDER = _order("Devon", "legacy", lines=[_legacy_line(product_id=PRODUCT_TWO)], day=1)
LEGACY_ORDER.pop("fulfillmentVersion")
SPRING_MEMBERSHIP_ORDER = _order(
    "Emery",
    "emery-fall",
    unit_id=PACK_3149,
    unit_campaign_id=PACK_3149_OLD,
    lines=[_line(line_item_id="line-e1")],
    day=5,
)
OTHER_UNIT_ORDER = _order(
    "Riley", "crew", unit_id=CREW_529, unit_campaign_id=CREW_529_SPRING, lines=[_line(line_item_id="line-f1")], day=12
)
UNPARSEABLE_ORDER = _order(
    "Devon", "garbage", unit_id=PACK_3149, unit_campaign_id=PACK_3149_FALL, lines=[_line(line_item_id="line-g1")], day=9
)
UNPARSEABLE_ORDER["orderDate"] = "not-a-date"
UNPARSEABLE_ORDER["orderSortKey"] = build_order_sort_key(UNPARSEABLE_ORDER["orderDate"], UNPARSEABLE_ORDER["orderId"])
UNPARSEABLE_ORDER["customerName"] = ""
INDEPENDENT_CAMPAIGN_ORDER = _order("Taylor", "solo", lines=[_line(line_item_id="line-h1")], day=7)

ALL_ORDERS = [
    FALL_ORDER,
    FALL_ORDER_LATER,
    SPRING_ORIGIN_ORDER,
    INDEPENDENT_ORDER,
    LEGACY_ORDER,
    SPRING_MEMBERSHIP_ORDER,
    OTHER_UNIT_ORDER,
    UNPARSEABLE_ORDER,
]


def _ok(payload: Any) -> Dict[str, Any]:
    assert not (isinstance(payload, dict) and payload.get("__isError")), f"expected success, got {payload!r}"
    return payload


def _read(
    field: str,
    caller: Optional[str],
    *,
    unit_campaign_id: Optional[str] = None,
    campaign_id: Optional[str] = None,
    arguments: Optional[Dict[str, Any]] = None,
) -> Any:
    args: Dict[str, Any] = dict(arguments or {})
    if unit_campaign_id is not None:
        args["unitCampaignId"] = unit_campaign_id
    if campaign_id is not None:
        args["campaignId"] = campaign_id
    return dispatch_unit_event(unit_operation_event(field, caller, arguments=args), None)


def _admin(caller: Optional[str] = "Avery", *, unit_campaign_id: str = PACK_3149_FALL, **kwargs: Any) -> Any:
    return _read(UNIT_CAMPAIGN_ORDER_LINES_FIELD, caller, unit_campaign_id=unit_campaign_id, **kwargs)


def _participant(caller: Optional[str], *, campaign_id: str, **kwargs: Any) -> Any:
    return _read(SCOUT_CAMPAIGN_ORDER_LINES_FIELD, caller, campaign_id=campaign_id, **kwargs)


def _items(payload: Any) -> List[Dict[str, Any]]:
    return list(_ok(payload)["items"])


def _walk_pages(call: Any, *, limit: int = 2) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    cursor: Optional[str] = None
    for _ in range(10):
        page = _ok(call(cursor))
        items.extend(page["items"])
        cursor = page["pageInfo"]["endCursor"]
        if not page["pageInfo"]["hasNextPage"]:
            return items
    raise AssertionError("the walk never ended")


def _line_keys(items: List[Dict[str, Any]]) -> List[Any]:
    return [(row["orderId"], row["productId"], row["lineItemId"]) for row in items]


def _walk_names(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {nested for child in value.values() for nested in _walk_names(child)}
    if isinstance(value, list):
        return {nested for child in value for nested in _walk_names(child)}
    return set()


@pytest.fixture
def world(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    orders_table: Any,
) -> Dict[str, Any]:
    seeded = seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    for order in ALL_ORDERS:
        orders_table.put_item(Item=order)
    return seeded


def test_admin_reads_one_row_per_line_with_the_full_projection(world: Dict[str, Any]) -> None:
    items = _items(_admin())
    assert len(items) == 5, "three Orders in this origin scope, two of them two lines each"
    assert {row["orderId"] for row in items} == {
        FALL_ORDER["orderId"],
        FALL_ORDER_LATER["orderId"],
        UNPARSEABLE_ORDER["orderId"],
    }
    first = next(row for row in items if row["lineItemId"] == "line-a1")
    assert set(first) == ADMIN_FIELDS
    assert first["customerName"] == "Fixture Customer"
    assert first["customerPhone"] == "303-555-0142"
    assert first["customerAddress"] == {"street": "12 Fixture Way", "city": "Aurora", "state": "CO", "zipCode": "80013"}
    assert first["paymentMethod"] == "Cash"
    assert first["productId"] == PRODUCT_ONE
    assert first["productName"] == "Fixture Trail Mix"
    assert first["quantity"] == 4
    assert first["fulfilledQuantity"] == 2
    assert first["orderDate"] == _moment(10)
    assert first["unitId"] == PACK_3149
    assert first["unitCampaignId"] == PACK_3149_FALL
    assert first["fulfillmentVersion"] == 0
    assert first["pricePerUnitCents"] == 350
    assert first["subtotalCents"] == 1400
    assert first["orderTotalCents"] == 1400 + 1999
    shared = [row for row in items if row["orderId"] == FALL_ORDER["orderId"]]
    assert {row["orderTotalCents"] for row in shared} == {3399}


def test_money_is_whole_cents_and_never_float_drift(world: Dict[str, Any]) -> None:
    items = {row["lineItemId"]: row for row in _items(_admin())}
    assert items["line-a2"]["pricePerUnitCents"] == 1999
    assert items["line-a2"]["subtotalCents"] == 1999
    assert items["line-b2"]["pricePerUnitCents"] == 350
    assert items["line-b2"]["subtotalCents"] == 700


ORDER_DETAILS_FIELDS = (
    "orderId",
    "campaignId",
    "profileId",
    "customerName",
    "customerPhone",
    "customerAddress",
    "orderDate",
    "paymentMethod",
    "unitId",
    "unitCampaignId",
)


def test_get_order_answers_the_stored_row_unchanged() -> None:
    resolver = Path("tofu/application/appsync/js-resolvers/return_order_fn.js").read_text(encoding="utf-8")
    assert "return order;" in resolver, "getOrder answers ctx.stash.order as stored"
    assert "const projection" not in resolver, "the resolver builds no new object"


def test_order_details_parity_with_the_order_projection(world: Dict[str, Any]) -> None:
    rows = {row["lineItemId"]: row for row in _items(_admin())}
    for line_item_id in ("line-a1", "line-a2"):
        row = rows[line_item_id]
        for field in ORDER_DETAILS_FIELDS:
            assert row[field] == FALL_ORDER[field], f"{line_item_id}: {field}"
        line = next(item for item in FALL_ORDER["lineItems"] if item["lineItemId"] == line_item_id)
        assert row["productId"] == line["productId"]
        assert row["productName"] == line["productName"]
        assert row["quantity"] == line["quantity"]
        assert row["fulfilledQuantity"] == line["fulfilledQuantity"]
        assert row["pricePerUnitCents"] == round(line["pricePerUnit"] * 100)
        assert row["subtotalCents"] == round(line["subtotal"] * 100)
        assert row["orderTotalCents"] == round(FALL_ORDER["totalAmount"] * 100)
        assert row["fulfillmentVersion"] == FALL_ORDER["fulfillmentVersion"]

    legacy_rows = _items(_admin(unit_campaign_id=PACK_3149_OLD, campaign_id=DEVON_CAMPAIGN))
    assert len(legacy_rows) == 1
    legacy = legacy_rows[0]
    for field in ORDER_DETAILS_FIELDS:
        assert legacy[field] == SPRING_ORIGIN_ORDER[field], f"legacy: {field}"
    legacy_line = SPRING_ORIGIN_ORDER["lineItems"][0]
    assert legacy["productId"] == legacy_line["productId"]
    assert legacy["quantity"] == legacy_line["quantity"]
    assert legacy["pricePerUnitCents"] == round(legacy_line["pricePerUnit"] * 100)
    assert legacy["subtotalCents"] == round(legacy_line["subtotal"] * 100)
    assert legacy["orderTotalCents"] == round(SPRING_ORIGIN_ORDER["totalAmount"] * 100)
    assert "fulfillmentVersion" not in SPRING_ORIGIN_ORDER
    assert legacy["fulfillmentVersion"] == 0


def test_legacy_line_without_identity_or_version_answers_like_every_other_line(world: Dict[str, Any]) -> None:
    items = _items(_admin(unit_campaign_id=PACK_3149_OLD, campaign_id=DEVON_CAMPAIGN))
    assert len(items) == 1
    row = items[0]
    assert row["orderId"] == SPRING_ORIGIN_ORDER["orderId"]
    assert row["lineItemId"] is None
    assert row["fulfilledQuantity"] == 0
    assert row["fulfillmentVersion"] == 0
    assert row["pricePerUnitCents"] == 200
    assert row["subtotalCents"] == 400
    assert INDEPENDENT_ORDER["orderId"] not in {item["orderId"] for item in items}


def test_a_field_the_record_carries_no_value_for_answers_empty(world: Dict[str, Any]) -> None:
    rows = {row["lineItemId"]: row for row in _items(_admin())}
    sparse = rows["line-g1"]
    assert set(sparse) == ADMIN_FIELDS
    assert sparse["customerName"] == ""
    assert sparse["customerPhone"] == UNPARSEABLE_ORDER["customerPhone"]


def test_report_rows_come_from_the_rows_own_origin_not_the_scope_named(world: Dict[str, Any]) -> None:
    items = _items(_admin())
    answered = {row["orderId"] for row in items}
    assert answered == {FALL_ORDER["orderId"], FALL_ORDER_LATER["orderId"], UNPARSEABLE_ORDER["orderId"]}
    assert all(row["unitCampaignId"] == PACK_3149_FALL for row in items)

    assert _items(_admin(campaign_id=EMERY_CAMPAIGN)) == []
    assert _items(_admin(campaign_id=RILEY_CAMPAIGN)) == []


def test_removed_membership_still_contributes_its_sales(world: Dict[str, Any]) -> None:
    items = _items(_admin(unit_campaign_id=PACK_3149_OLD))
    assert _line_keys(items) == [
        (SPRING_MEMBERSHIP_ORDER["orderId"], PRODUCT_ONE, "line-e1"),
        (SPRING_ORIGIN_ORDER["orderId"], PRODUCT_ONE, None),
    ]


def test_readers_without_unit_admin_are_refused(world: Dict[str, Any]) -> None:
    assert_is_error(_admin("Taylor"), "NOT_FOUND")
    assert_is_error(_admin("Riley"), "NOT_FOUND")
    assert_is_error(_admin(None), "UNAUTHORIZED")


def _page(cursor: Optional[str], limit: int) -> Dict[str, Any]:
    return {"limit": limit, **({"cursor": cursor} if cursor else {})}


def test_multi_page_walks_every_line_once(world: Dict[str, Any]) -> None:
    walked = _line_keys(_walk_pages(lambda cursor: _admin(arguments={"page": _page(cursor, 2)})))
    assert sorted(walked) == sorted(_line_keys(_items(_admin())))
    assert len(walked) == len(set(walked)), "no line twice, and none skipped"
    assert walked[0][0] == FALL_ORDER_LATER["orderId"]
    assert [key[2] for key in walked[:2]] == ["line-b2", "line-b1"]


def _continue_walk(call: Any, first_page: Dict[str, Any]) -> List[Dict[str, Any]]:
    seen: List[Dict[str, Any]] = list(first_page["items"])
    cursor = first_page["pageInfo"]["endCursor"]
    for _ in range(10):
        if cursor is None:
            return seen
        page = _ok(call(cursor))
        seen.extend(page["items"])
        cursor = page["pageInfo"]["endCursor"]
    raise AssertionError("the walk never ended")


def test_two_legacy_lines_of_one_product_on_one_order_both_reach_the_walk(
    world: Dict[str, Any], orders_table: Any
) -> None:
    legacy_pair = _order(
        "Devon",
        "legacy-pair",
        unit_id=PACK_3149,
        unit_campaign_id=PACK_3149_FALL,
        lines=[_legacy_line(product_id=PRODUCT_TWO), _legacy_line(product_id=PRODUCT_TWO)],
        day=13,
    )
    orders_table.put_item(Item=legacy_pair)

    walked = _walk_pages(lambda cursor: _admin(arguments={"page": _page(cursor, 1)}))
    keys = _line_keys(walked)
    assert [key for key in keys if key[0] == legacy_pair["orderId"]] == [
        (legacy_pair["orderId"], PRODUCT_TWO, None),
        (legacy_pair["orderId"], PRODUCT_TWO, None),
    ], "both lines of the same product reach a walk that cuts between them"
    assert keys.count((legacy_pair["orderId"], PRODUCT_TWO, None)) == 2
    assert len(keys) == 7


def test_reordering_one_orders_lines_does_not_repeat_a_line_the_caller_holds(
    world: Dict[str, Any], orders_table: Any
) -> None:
    first = _ok(_admin(arguments={"page": {"limit": 1}}))
    assert [row["lineItemId"] for row in first["items"]] == ["line-b2"]

    reordered = dict(FALL_ORDER_LATER)
    reordered["lineItems"] = list(reversed([dict(line) for line in FALL_ORDER_LATER["lineItems"]]))
    orders_table.put_item(Item=reordered)

    seen = _continue_walk(lambda cursor: _admin(arguments={"page": _page(cursor, 1)}), first)
    keys = _line_keys(seen)
    assert len(keys) == len(set(keys)), "no line twice"
    assert [row["lineItemId"] for row in seen if row["orderId"] == FALL_ORDER_LATER["orderId"]] == [
        "line-b2",
        "line-b1",
    ], "both lines of the reordered Order, in the order the first page promised"


def test_an_edit_that_gives_identity_to_legacy_lines_refuses_the_stale_boundary(
    world: Dict[str, Any], orders_table: Any
) -> None:
    legacy_pair = _order(
        "Devon",
        "legacy-edit",
        unit_id=PACK_3149,
        unit_campaign_id=PACK_3149_FALL,
        lines=[_legacy_line(product_id=PRODUCT_TWO), _legacy_line(product_id=PRODUCT_TWO)],
        day=13,
    )
    orders_table.put_item(Item=legacy_pair)
    filters = {"productId": PRODUCT_TWO}
    first = _ok(_admin(arguments={"page": {"limit": 1}, **filters}))
    assert [row["lineItemId"] for row in first["items"]] == ["line-b2"]
    second = _ok(_admin(arguments={"page": _page(first["pageInfo"]["endCursor"], 1), **filters}))
    assert [row["lineItemId"] for row in second["items"]] == [None], "one legacy line"
    cursor = second["pageInfo"]["endCursor"]

    edited = dict(legacy_pair)
    edited["lineItems"] = [
        {**dict(line), "lineItemId": f"line-edit-{index}"} for index, line in enumerate(legacy_pair["lineItems"])
    ]
    orders_table.put_item(Item=edited)

    stale = _admin(arguments={"page": {"limit": 1, "cursor": cursor}, **filters})
    refused = assert_is_error(stale, "INVALID_INPUT")
    assert "start the report again" in refused["message"], "the refusal says what to do about it"
    assert legacy_pair["orderId"] in refused["message"], "and which Order moved under the caller"
    assert "items" not in stale, "a refused page carries no rows to publish"


def test_a_sale_voided_ahead_of_the_cursor_does_not_short_the_walk(world: Dict[str, Any], orders_table: Any) -> None:
    first = _ok(_admin(arguments={"page": {"limit": 2}}))
    assert [row["lineItemId"] for row in first["items"]] == ["line-b2", "line-b1"]
    assert first["pageInfo"]["hasNextPage"] is True

    orders_table.delete_item(Key={"campaignId": DEVON_CAMPAIGN, "orderId": FALL_ORDER_LATER["orderId"]})

    seen = _continue_walk(lambda cursor: _admin(arguments={"page": _page(cursor, 2)}), first)
    keys = _line_keys(seen)
    assert len(keys) == len(set(keys)), "no line twice"
    assert {key[2] for key in keys} == {"line-b2", "line-b1", "line-a2", "line-a1", "line-g1"}, (
        "the lines that were still there are all there"
    )


def test_a_line_fulfilling_out_of_the_active_filter_does_not_short_the_walk(
    world: Dict[str, Any], orders_table: Any
) -> None:
    first = _ok(_admin(arguments={"page": {"limit": 2}, "fulfilled": False}))
    assert [row["lineItemId"] for row in first["items"]] == ["line-b2", "line-b1"]

    fulfilled = {"lineItemId": "line-b1", "fulfilledQuantity": 1}
    order = dict(FALL_ORDER_LATER)
    order["lineItems"] = [dict(line) for line in order["lineItems"]]
    order["lineItems"][0].update(fulfilled)
    orders_table.put_item(Item=order)

    seen = _continue_walk(lambda cursor: _admin(arguments={"page": _page(cursor, 2), "fulfilled": False}), first)
    keys = _line_keys(seen)
    assert len(keys) == len(set(keys)), "no line twice"
    assert {key[2] for key in keys} == {"line-b2", "line-b1", "line-a2", "line-g1"}, (
        "every line still unfulfilled, plus the one that left the filter"
    )


def test_cursor_is_bound_to_the_filter_set_that_issued_it(world: Dict[str, Any]) -> None:
    first = _ok(_admin(arguments={"page": {"limit": 2}}))
    cursor = first["pageInfo"]["endCursor"]
    carried = _admin(arguments={"page": {"limit": 2, "cursor": cursor}, "productId": PRODUCT_TWO})
    assert_is_error(carried, "INVALID_INPUT")
    tampered = _admin(arguments={"page": {"limit": 2, "cursor": "bm90LWEtY3Vyc29y"}})
    assert_is_error(tampered, "INVALID_INPUT")
    foreign = _ok(_participant("Devon", campaign_id=DEVON_CAMPAIGN, arguments={"page": {"limit": 3}}))
    assert cursor != foreign["pageInfo"]["endCursor"]
    assert_is_error(
        _admin(arguments={"page": {"limit": 2, "cursor": foreign["pageInfo"]["endCursor"]}}), "INVALID_INPUT"
    )


def test_a_cursor_with_every_filter_set_issued_stays_inside_the_token_the_next_page_accepts(
    world: Dict[str, Any],
) -> None:
    filters: Dict[str, Any] = {
        "campaignId": DEVON_CAMPAIGN,
        "profileId": DEVON_PROFILE,
        "productId": PRODUCT_TWO,
        "fulfilled": False,
        "dateRange": {"startAt": _moment(9), "endAt": _moment(15)},
    }
    walked: List[Any] = []
    cursor: Optional[str] = None
    for _ in range(5):
        page = _ok(_admin(arguments={"page": _page(cursor, 1), **filters}))
        for row in page["items"]:
            walked.append(row["lineItemId"])
        cursor = page["pageInfo"]["endCursor"]
        if cursor is None:
            break
        assert len(cursor) <= 512, "a cursor this read will not accept back"
    assert walked == ["line-b2", "line-a2"]


def test_a_failed_page_fails_the_read_rather_than_shortening_it(world: Dict[str, Any]) -> None:
    payload = _admin(arguments={"page": {"limit": 101}})
    assert_is_error(payload, "INVALID_INPUT")
    payload = _admin(arguments={"page": {"limit": 0}})
    assert_is_error(payload, "INVALID_INPUT")
    assert "items" not in payload, "a refused page returns no items at all"


def test_a_page_that_fails_after_one_succeeded_fails_the_walk_too(world: Dict[str, Any]) -> None:
    first = _ok(_admin(arguments={"page": {"limit": 2}}))
    assert len(first["items"]) == 2
    assert first["pageInfo"]["hasNextPage"] is True

    too_far = _admin(arguments={"page": {"limit": 101, "cursor": first["pageInfo"]["endCursor"]}})
    assert_is_error(too_far, "INVALID_INPUT")
    assert "items" not in too_far, "the refused page carries no rows to publish"

    tampered = _admin(arguments={"page": {"limit": 2, "cursor": f"{first['pageInfo']['endCursor']}x"}})
    assert_is_error(tampered, "INVALID_INPUT")
    assert "items" not in tampered


def test_default_page_is_fifty_and_a_full_scope_fits_in_one_answer(world: Dict[str, Any]) -> None:
    page = _ok(_admin())
    assert len(page["items"]) == 5
    assert page["pageInfo"]["hasNextPage"] is False


def test_filters_narrow_the_rows_and_the_cursor_scope_with_them(world: Dict[str, Any]) -> None:
    assert _line_keys(_items(_admin(arguments={"productId": PRODUCT_TWO}))) == [
        (FALL_ORDER_LATER["orderId"], PRODUCT_TWO, "line-b2"),
        (FALL_ORDER["orderId"], PRODUCT_TWO, "line-a2"),
    ]
    assert {row["orderId"] for row in _items(_admin(arguments={"profileId": DEVON_PROFILE}))} == {
        FALL_ORDER["orderId"],
        FALL_ORDER_LATER["orderId"],
        UNPARSEABLE_ORDER["orderId"],
    }
    assert _items(_admin(arguments={"profileId": EMERY_PROFILE})) == []
    assert {row["lineItemId"] for row in _items(_admin(arguments={"fulfilled": True}))} == {"line-a1"}
    assert {row["lineItemId"] for row in _items(_admin(arguments={"fulfilled": False}))} == {
        "line-a2",
        "line-b1",
        "line-b2",
        "line-g1",
    }
    window = _items(_admin(arguments={"dateRange": {"startAt": _moment(11), "endAt": _moment(15)}}))
    assert {row["orderId"] for row in window} == {FALL_ORDER_LATER["orderId"]}
    assert "line-g1" in {row["lineItemId"] for row in _items(_admin())}
    assert "line-g1" not in {row["lineItemId"] for row in window}


def test_an_invalid_filter_is_refused_before_any_page_is_answered(world: Dict[str, Any]) -> None:
    assert_is_error(_admin(arguments={"productId": ""}), "INVALID_INPUT")
    assert_is_error(_admin(arguments={"fulfilled": "yes"}), "INVALID_INPUT")
    assert_is_error(_admin(arguments={"dateRange": {"startAt": _moment(10), "endAt": _moment(9)}}), "INVALID_INPUT")


def test_participant_answer_carries_only_its_own_facts(world: Dict[str, Any]) -> None:
    items = _items(_participant("Devon", campaign_id=DEVON_CAMPAIGN))
    assert {row["lineItemId"] for row in items} == {
        "line-a1",
        "line-a2",
        "line-b1",
        "line-b2",
        "line-d1",
        "line-g1",
        None,
    }, "every line of this Scout Campaign's sales, the pre-Wave-3 rows included"
    for row in items:
        assert set(row) == PARTICIPANT_FIELDS
    names = _walk_names(items)
    assert not (names & FORBIDDEN_PARTICIPANT_NAMES), (
        f"{sorted(names & FORBIDDEN_PARTICIPANT_NAMES)} reached a participant"
    )
    first = next(row for row in items if row["lineItemId"] == "line-a1")
    assert first["pricePerUnitCents"] == 350
    assert first["orderTotalCents"] == 3399
    assert first["unitCampaignId"] == PACK_3149_FALL


def test_own_scout_scope_answers_every_sale_of_that_scout_campaign(world: Dict[str, Any]) -> None:
    owner = _items(_participant("Devon", campaign_id=DEVON_CAMPAIGN))
    writer = _items(_participant("Taylor", campaign_id=DEVON_CAMPAIGN))
    assert _line_keys(owner) == _line_keys(writer)
    assert_is_error(_participant("Devon", campaign_id=RILEY_CAMPAIGN), "FORBIDDEN")


def test_scouts_may_not_read_another_scouts_lines(world: Dict[str, Any]) -> None:
    assert_is_error(_participant("Riley", campaign_id=DEVON_CAMPAIGN), "FORBIDDEN")
    assert_is_error(_participant(None, campaign_id=DEVON_CAMPAIGN), "UNAUTHORIZED")
    assert_is_error(_participant("Emery", campaign_id=DEVON_CAMPAIGN), "FORBIDDEN")


def test_a_scout_campaign_with_no_unit_membership_is_its_owners_to_read(
    world: Dict[str, Any], orders_table: Any
) -> None:
    orders_table.put_item(Item=INDEPENDENT_CAMPAIGN_ORDER)

    items = _items(_participant("Taylor", campaign_id=TAYLOR_CAMPAIGN))
    assert _line_keys(items) == [(INDEPENDENT_CAMPAIGN_ORDER["orderId"], PRODUCT_ONE, "line-h1")]
    assert all(row["unitCampaignId"] is None for row in items), "an independent sale has no origin"
    assert not (_walk_names(items) & FORBIDDEN_PARTICIPANT_NAMES)

    assert_is_error(_participant("Avery", campaign_id=TAYLOR_CAMPAIGN), "FORBIDDEN")
    assert_is_error(_participant("Blake", campaign_id=TAYLOR_CAMPAIGN), "FORBIDDEN")
    assert_is_error(_participant("Taylor", campaign_id="CAMPAIGN#camp-nobody-fixture"), "FORBIDDEN")
    assert _items(_admin(unit_campaign_id=PACK_3149_FALL, campaign_id=TAYLOR_CAMPAIGN)) == []


def test_the_owner_fallback_does_not_open_the_credit_reads(world: Dict[str, Any], orders_table: Any) -> None:
    orders_table.put_item(Item=INDEPENDENT_CAMPAIGN_ORDER)

    for field in (SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD):
        assert_is_error(
            _read(field, "Taylor", campaign_id=TAYLOR_CAMPAIGN, arguments={"page": {"limit": 2}}), "FORBIDDEN"
        )
    assert _items(_participant("Taylor", campaign_id=TAYLOR_CAMPAIGN))
    assert (
        _read(
            SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
            "Devon",
            campaign_id=DEVON_CAMPAIGN,
            arguments={"page": {"limit": 2}},
        )
        is not None
    )


def test_a_sale_voided_ahead_of_the_participant_cursor_does_not_short_the_walk(
    world: Dict[str, Any], orders_table: Any
) -> None:
    first = _ok(_participant("Devon", campaign_id=DEVON_CAMPAIGN, arguments={"page": {"limit": 3}}))
    assert [row["lineItemId"] for row in first["items"]] == ["line-b2", "line-b1", "line-a2"]
    assert first["pageInfo"]["hasNextPage"] is True

    orders_table.delete_item(Key={"campaignId": DEVON_CAMPAIGN, "orderId": FALL_ORDER_LATER["orderId"]})

    seen = _continue_walk(
        lambda cursor: _participant("Devon", campaign_id=DEVON_CAMPAIGN, arguments={"page": _page(cursor, 2)}),
        first,
    )
    keys = _line_keys(seen)
    assert len(keys) == len(set(keys)), "no line twice"
    assert {key[2] for key in keys} == {"line-b2", "line-b1", "line-d1", "line-a2", "line-a1", "line-g1", None}, (
        "every line still there is there"
    )


def test_unit_admin_must_name_the_scope_it_is_reading(world: Dict[str, Any]) -> None:
    assert_is_error(_participant("Avery", campaign_id=DEVON_CAMPAIGN), "FORBIDDEN")
    named = _items(_participant("Avery", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_FALL))
    assert {row["lineItemId"] for row in named} == {"line-a1", "line-a2", "line-b1", "line-b2", "line-g1"}
    assert not (_walk_names(named) & FORBIDDEN_PARTICIPANT_NAMES)


def test_each_scope_is_answered_on_its_own(world: Dict[str, Any]) -> None:
    fall = _items(_participant("Avery", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_FALL))
    spring = _items(_participant("Avery", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_OLD))
    assert {row["lineItemId"] for row in fall} == {"line-a1", "line-a2", "line-b1", "line-b2", "line-g1"}
    assert {row["lineItemId"] for row in spring} == {None}
    assert all(row["unitCampaignId"] == PACK_3149_OLD for row in spring)


def test_a_scope_the_caller_may_not_read_is_refused_not_answered_empty(world: Dict[str, Any]) -> None:
    assert_is_error(_participant("Riley", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_FALL), "NOT_FOUND")
    assert_is_error(_participant("Devon", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=CREW_529_SPRING), "NOT_FOUND")


def test_revoked_access_stops_answering_immediately(world: Dict[str, Any], shares_table: Any) -> None:
    assert _items(_participant("Taylor", campaign_id=DEVON_CAMPAIGN))
    assert _items(_participant("Taylor", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_FALL))
    shares_table.delete_item(Key={"profileId": DEVON_PROFILE, "targetAccountId": f"ACCOUNT#{account_id('Taylor')}"})
    assert_is_error(_participant("Taylor", campaign_id=DEVON_CAMPAIGN), "FORBIDDEN")
    assert_is_error(_participant("Taylor", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_FALL), "NOT_FOUND")


def test_rejoining_a_unit_campaign_reports_each_line_once(world: Dict[str, Any], unit_campaigns_table: Any) -> None:
    unit_campaigns_table.put_item(
        Item=unit_campaign_membership_item(
            PACK_3149_FALL,
            PACK_3149,
            EMERY_CAMPAIGN,
            EMERY_PROFILE,
            joined_by="Emery",
        )
    )
    unscoped = _items(_participant("Emery", campaign_id=EMERY_CAMPAIGN))
    assert _line_keys(unscoped) == [(SPRING_MEMBERSHIP_ORDER["orderId"], PRODUCT_ONE, "line-e1")]
    old_scope = _items(_participant("Avery", campaign_id=EMERY_CAMPAIGN, unit_campaign_id=PACK_3149_OLD))
    new_scope = _items(_participant("Avery", campaign_id=EMERY_CAMPAIGN, unit_campaign_id=PACK_3149_FALL))
    assert _line_keys(old_scope) == _line_keys(unscoped)
    assert new_scope == [], "a sale taken under the old scope does not move to the new one"


def test_participant_pagination_is_bounded_to_its_own_scope(world: Dict[str, Any]) -> None:
    walked = _line_keys(
        _walk_pages(
            lambda cursor: _participant("Devon", campaign_id=DEVON_CAMPAIGN, arguments={"page": _page(cursor, 3)})
        )
    )
    assert sorted(walked) == sorted(_line_keys(_items(_participant("Devon", campaign_id=DEVON_CAMPAIGN))))
    assert len(walked) == len(set(walked))
    first = _ok(_participant("Devon", campaign_id=DEVON_CAMPAIGN, arguments={"page": {"limit": 3}}))
    cursor = first["pageInfo"]["endCursor"]
    carried = _participant(
        "Devon",
        campaign_id=DEVON_CAMPAIGN,
        arguments={"page": {"limit": 3, "cursor": cursor}, "productId": PRODUCT_TWO},
    )
    assert_is_error(carried, "INVALID_INPUT")
    scoped = _participant(
        "Devon",
        campaign_id=DEVON_CAMPAIGN,
        unit_campaign_id=PACK_3149_FALL,
        arguments={"page": {"limit": 3, "cursor": cursor}},
    )
    assert_is_error(scoped, "INVALID_INPUT")


def test_a_scope_with_no_matching_sale_answers_an_empty_page_not_an_error(world: Dict[str, Any]) -> None:
    page = _ok(
        _participant("Devon", campaign_id=DEVON_CAMPAIGN, arguments={"productId": "CATALOG#fixture-default#prod-9"})
    )
    assert page["items"] == []
    assert page["pageInfo"] == {"endCursor": None, "hasNextPage": False}


def test_an_incomplete_or_malformed_line_cursor_is_refused_before_reading_orders(
    world: Dict[str, Any], orders_table: Any
) -> None:
    """A cursor with a truncated or wrong-typed position fails INVALID_INPUT, not IndexError."""
    filters = inventory_operations_module._order_line_filters(
        unit_operation_event(UNIT_CAMPAIGN_ORDER_LINES_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL})
    )
    scope = inventory_operations_module._order_line_cursor_scope(
        UNIT_CAMPAIGN_ORDER_LINES_FIELD, (PACK_3149_FALL,), filters
    )
    valid = ["2026-11-14T12:00:00+00:00", FALL_ORDER_LATER["orderId"], "line-b1", 0, ""]
    malformed = [
        valid[:1],
        valid[:4],
        [*valid[:3], "zero", valid[4]],
        [*valid[:3], True, valid[4]],
        [*valid[:3], -1, valid[4]],
        [*valid, "extra"],
    ]
    live_orders_table = inventory_operations_module.order_fulfillment_models.tables.orders
    with patch.object(live_orders_table, "query", wraps=live_orders_table.query) as query_spy:
        for position in malformed:
            cursor = encode_keyset_cursor(scope, position)
            refused = assert_is_error(_admin(arguments={"page": {"limit": 2, "cursor": cursor}}), "INVALID_INPUT")
            assert "items" not in refused
        query_spy.assert_not_called()


def test_full_order_line_walk_uses_gsi_without_rereading_all_orders_per_page(
    world: Dict[str, Any], orders_table: Any
) -> None:
    """Walking all report pages scans O(N + P) Orders via the GSI instead of P * N base-table drains."""
    extra_orders = [
        _order(
            "Devon",
            f"walk-{index:02d}",
            unit_id=PACK_3149,
            unit_campaign_id=PACK_3149_FALL,
            lines=[_line(line_item_id=f"line-w{index:02d}")],
            day=1 + (index % 20),
            # distinct hour keeps every orderDate unique within the fixture month
        )
        for index in range(18)
    ]
    for index, order in enumerate(extra_orders):
        order["orderDate"] = _moment(1 + (index % 20), hour=index % 24)
        order["orderSortKey"] = build_order_sort_key(order["orderDate"], order["orderId"])
        orders_table.put_item(Item=order)

    live_orders_table = inventory_operations_module.order_fulfillment_models.tables.orders
    real_query = live_orders_table.query
    gsi_calls: List[Dict[str, Any]] = []
    count_calls: List[Dict[str, Any]] = []
    scanned_total = 0

    def spy_query(**kwargs: Any) -> Dict[str, Any]:
        nonlocal scanned_total
        response = real_query(**kwargs)
        if kwargs.get("Select") == "COUNT":
            count_calls.append(kwargs)
        else:
            gsi_calls.append(kwargs)
            scanned_total += int(response.get("ScannedCount", 0))
        return response

    with patch.object(live_orders_table, "query", side_effect=spy_query):
        walked = _walk_pages(lambda cursor: _admin(arguments={"page": _page(cursor, 4)}))

    expected_lines = _items(_admin(arguments={"page": {"limit": 100}}))
    assert _line_keys(walked) == _line_keys(expected_lines)
    assert len(walked) == len(expected_lines) == 23
    assert gsi_calls, "expected GSI queries"
    assert all(call.get("IndexName") == UNIT_CAMPAIGN_ORDER_SORT_KEY_INDEX for call in gsi_calls)
    assert all(call.get("ScanIndexForward") is False for call in gsi_calls)
    expected_roster = inventory_operations_module._report_scout_campaign_ids(PACK_3149_FALL, None)
    assert len(count_calls) == len(expected_roster), "one COUNT per Scout Campaign on page 1, none on page 2+"
    assert {call["ExpressionAttributeValues"][":campaignId"] for call in count_calls} == set(expected_roster)
    assert all(call.get("IndexName") is None for call in count_calls)
    total_orders_in_scope = 21  # 3 fixture orders + 18 extra orders
    page_count = 6  # ceil(23 / 4)
    naive_quadratic_scans = total_orders_in_scope * page_count
    assert scanned_total < naive_quadratic_scans
    assert scanned_total <= total_orders_in_scope + (page_count * 2)


def test_unit_campaign_order_line_date_window_and_bounds(world: Dict[str, Any], orders_table: Any) -> None:
    """dateRange applies orderSortKey bounds; a cursor past the window returns empty without querying."""
    window = {"startAt": _moment(10, 0), "endAt": _moment(15, 0)}
    rows = _items(_admin(arguments={"dateRange": window}))
    assert _line_keys(rows) == [
        (FALL_ORDER_LATER["orderId"], PRODUCT_TWO, "line-b2"),
        (FALL_ORDER_LATER["orderId"], PRODUCT_ONE, "line-b1"),
        (FALL_ORDER["orderId"], PRODUCT_TWO, "line-a2"),
        (FALL_ORDER["orderId"], PRODUCT_ONE, "line-a1"),
    ]

    filters = inventory_operations_module._order_line_filters(
        unit_operation_event(
            UNIT_CAMPAIGN_ORDER_LINES_FIELD,
            "Avery",
            arguments={"unitCampaignId": PACK_3149_FALL, "dateRange": window},
        )
    )
    scope = inventory_operations_module._order_line_cursor_scope(
        UNIT_CAMPAIGN_ORDER_LINES_FIELD, (PACK_3149_FALL,), filters
    )
    older_cursor = encode_keyset_cursor(scope, [_moment(5, 0), "ORDER#old#1", "line-old", 0, ""])
    live_orders_table = inventory_operations_module.order_fulfillment_models.tables.orders
    with patch.object(live_orders_table, "query", wraps=live_orders_table.query) as query_spy:
        empty = _ok(_admin(arguments={"dateRange": window, "page": {"limit": 5, "cursor": older_cursor}}))
        assert empty == {"items": [], "pageInfo": {"endCursor": None, "hasNextPage": False}}
        query_spy.assert_not_called()


def test_iter_unit_campaign_order_rows_lower_bound_only(world: Dict[str, Any]) -> None:
    """iter_unit_campaign_order_rows supports lower_sort_key alone without page_size."""
    rows = list(
        iter_unit_campaign_order_rows(
            PACK_3149_FALL,
            lower_sort_key=build_order_sort_key(_moment(12, 0), ""),
        )
    )
    assert [row["orderId"] for row in rows] == [FALL_ORDER_LATER["orderId"]]


def test_scout_order_lines_date_profile_filters_and_stale_boundary(world: Dict[str, Any], orders_table: Any) -> None:
    """Keep date/profile filtering and stale legacy-line refusal covered on the Scout Campaign path."""
    in_window = _items(
        _participant(
            "Devon",
            campaign_id=DEVON_CAMPAIGN,
            arguments={"dateRange": {"startAt": _moment(10, 0), "endAt": _moment(15, 0)}},
        )
    )
    assert all(row["orderId"] in {FALL_ORDER["orderId"], FALL_ORDER_LATER["orderId"]} for row in in_window)
    assert (
        _items(
            _participant(
                "Devon",
                campaign_id=DEVON_CAMPAIGN,
                arguments={"profileId": EMERY_PROFILE},
            )
        )
        == []
    )

    legacy_pair = _order(
        "Devon",
        "scout-legacy-edit",
        unit_id=PACK_3149,
        unit_campaign_id=PACK_3149_FALL,
        lines=[_legacy_line(product_id=PRODUCT_TWO), _legacy_line(product_id=PRODUCT_TWO)],
        day=13,
    )
    orders_table.put_item(Item=legacy_pair)
    filters = {"productId": PRODUCT_TWO}
    first = _ok(_participant("Devon", campaign_id=DEVON_CAMPAIGN, arguments={"page": {"limit": 1}, **filters}))
    second = _ok(
        _participant(
            "Devon",
            campaign_id=DEVON_CAMPAIGN,
            arguments={"page": _page(first["pageInfo"]["endCursor"], 1), **filters},
        )
    )
    cursor = second["pageInfo"]["endCursor"]
    edited = dict(legacy_pair)
    edited["lineItems"] = [
        {**dict(line), "lineItemId": f"line-edit-{index}"} for index, line in enumerate(legacy_pair["lineItems"])
    ]
    orders_table.put_item(Item=edited)
    stale = _participant(
        "Devon", campaign_id=DEVON_CAMPAIGN, arguments={"page": {"limit": 1, "cursor": cursor}, **filters}
    )
    assert_is_error(stale, "INVALID_INPUT")


def test_stale_legacy_cursor_is_refused_even_when_boundary_order_date_moves_forward(
    world: Dict[str, Any], orders_table: Any
) -> None:
    """Editing a legacy boundary Order and moving its orderDate newer must still raise CURSOR_STALE."""
    legacy_pair = _order(
        "Devon",
        "legacy-moved-forward",
        unit_id=PACK_3149,
        unit_campaign_id=PACK_3149_FALL,
        lines=[_legacy_line(product_id=PRODUCT_TWO), _legacy_line(product_id=PRODUCT_TWO)],
        day=13,
    )
    orders_table.put_item(Item=legacy_pair)
    filters = {"productId": PRODUCT_TWO}
    first = _ok(_admin(arguments={"page": {"limit": 1}, **filters}))
    second = _ok(_admin(arguments={"page": _page(first["pageInfo"]["endCursor"], 1), **filters}))
    cursor = second["pageInfo"]["endCursor"]

    edited = dict(legacy_pair)
    edited["orderDate"] = _moment(25)
    edited["orderSortKey"] = build_order_sort_key(edited["orderDate"], edited["orderId"])
    edited["lineItems"] = [
        {**dict(line), "lineItemId": f"line-moved-{index}"} for index, line in enumerate(legacy_pair["lineItems"])
    ]
    orders_table.put_item(Item=edited)

    stale = _admin(arguments={"page": {"limit": 1, "cursor": cursor}, **filters})
    refused = assert_is_error(stale, "INVALID_INPUT")
    assert "start the report again" in refused["message"]
    assert legacy_pair["orderId"] in refused["message"]

    # Non-parseable orderId and missing order return cleanly without crashing.
    scope = inventory_operations_module._order_line_cursor_scope(
        UNIT_CAMPAIGN_ORDER_LINES_FIELD,
        (PACK_3149_FALL,),
        inventory_operations_module._order_line_filters(
            unit_operation_event(UNIT_CAMPAIGN_ORDER_LINES_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL})
        ),
    )
    inventory_operations_module._reject_stale_order_boundary(
        PACK_3149_FALL, [_moment(13), "not-an-order-id", "", 0, "deadbeef"]
    )
    orders_table.delete_item(Key={"campaignId": DEVON_CAMPAIGN, "orderId": legacy_pair["orderId"]})
    inventory_operations_module._reject_stale_order_boundary(
        PACK_3149_FALL, [_moment(13), legacy_pair["orderId"], "", 0, "deadbeef"]
    )
    assert scope.startswith(UNIT_CAMPAIGN_ORDER_LINES_FIELD)


def test_pre_index_joined_order_refuses_first_page_with_order_index_incomplete(
    world: Dict[str, Any], orders_table: Any
) -> None:
    """A joined Order lacking orderSortKey makes page 1 refuse with ORDER_INDEX_INCOMPLETE."""
    from src.utils.errors import AppError

    pre_index = _order(
        "Devon",
        "pre-index-joined",
        unit_id=PACK_3149,
        unit_campaign_id=PACK_3149_FALL,
        lines=[_line(line_item_id="line-pre-1")],
        day=11,
    )
    pre_index.pop("orderSortKey", None)
    orders_table.put_item(Item=pre_index)

    response = _admin(arguments={"page": {"limit": 5}})
    refused = assert_is_error(response, "CONFLICT")
    assert "reporting index" in refused["message"]
    assert "items" not in response
    assert refused["details"] == {"subcode": "ORDER_INDEX_INCOMPLETE"}

    # Verify the structured AppError subcode directly (matching OPERATION_TOO_LARGE / CURSOR_STALE tests).
    with pytest.raises(AppError) as raised:
        inventory_operations_module._reject_incomplete_order_index(PACK_3149_FALL, None)
    assert raised.value.error_code == "CONFLICT"
    assert raised.value.details["subcode"] == "ORDER_INDEX_INCOMPLETE"
    assert raised.value.details["campaignId"] == DEVON_CAMPAIGN

    # Named campaignId filter counts only that campaign.
    filtered = _admin(arguments={"campaignId": DEVON_CAMPAIGN, "page": {"limit": 5}})
    assert "reporting index" in assert_is_error(filtered, "CONFLICT")["message"]


def test_scout_campaign_has_unindexed_joined_orders_follows_last_evaluated_key(world: Dict[str, Any]) -> None:
    """COUNT detection continues across LastEvaluatedKey pages and returns False when all are zero."""
    live_orders_table = inventory_operations_module.order_fulfillment_models.tables.orders
    responses = [
        {"Count": 0, "LastEvaluatedKey": {"campaignId": DEVON_CAMPAIGN, "orderId": "o-1"}},
        {"Count": 0},
    ]
    with patch.object(live_orders_table, "query", side_effect=responses) as query_spy:
        assert scout_campaign_has_unindexed_joined_orders(DEVON_CAMPAIGN, PACK_3149_FALL) is False
    assert query_spy.call_count == 2
    assert query_spy.call_args_list[0].kwargs["FilterExpression"] == (
        "#unitCampaignId = :unitCampaignId AND attribute_not_exists(#orderSortKey)"
    )
    assert query_spy.call_args_list[0].kwargs["ExpressionAttributeValues"] == {
        ":campaignId": DEVON_CAMPAIGN,
        ":unitCampaignId": PACK_3149_FALL,
    }
    assert query_spy.call_args_list[1].kwargs["ExclusiveStartKey"] == {
        "campaignId": DEVON_CAMPAIGN,
        "orderId": "o-1",
    }


def test_stale_legacy_two_part_order_id_is_checked_via_order_id_index(world: Dict[str, Any], orders_table: Any) -> None:
    """A genuine legacy ORDER#<uuid> Order is fetched via orderId-index for CURSOR_STALE checks."""
    from botocore.exceptions import ClientError

    legacy_id = "ORDER#legacy-two-part-uuid"
    legacy_order = _order(
        "Devon",
        "ignored",
        unit_id=PACK_3149,
        unit_campaign_id=PACK_3149_FALL,
        lines=[_legacy_line(product_id=PRODUCT_TWO), _legacy_line(product_id=PRODUCT_TWO)],
        day=13,
    )
    legacy_order["orderId"] = legacy_id
    legacy_order["orderSortKey"] = build_order_sort_key(legacy_order["orderDate"], legacy_id)
    orders_table.put_item(Item=legacy_order)

    filters = {"productId": PRODUCT_TWO}
    first = _ok(_admin(arguments={"page": {"limit": 1}, **filters}))
    second = _ok(_admin(arguments={"page": _page(first["pageInfo"]["endCursor"], 1), **filters}))
    cursor = second["pageInfo"]["endCursor"]

    edited = dict(legacy_order)
    edited["lineItems"] = [
        {**dict(line), "lineItemId": f"line-two-part-{index}"} for index, line in enumerate(legacy_order["lineItems"])
    ]
    orders_table.put_item(Item=edited)

    stale = _admin(arguments={"page": {"limit": 1, "cursor": cursor}, **filters})
    refused = assert_is_error(stale, "INVALID_INPUT")
    assert legacy_id in refused["message"]

    # Transient throttling on the COUNT query is retried via _call_with_retry.
    throttle = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "throttled"}},
        "Query",
    )
    live_orders_table = inventory_operations_module.order_fulfillment_models.tables.orders
    with (
        patch.object(live_orders_table, "query", side_effect=[throttle, {"Count": 0}]) as query_spy,
        patch("src.utils.pagination.time.sleep") as sleep_spy,
    ):
        assert scout_campaign_has_unindexed_joined_orders(DEVON_CAMPAIGN, PACK_3149_FALL) is False
    assert query_spy.call_count == 2
    assert sleep_spy.call_count == 1


def test_independent_order_without_unit_campaign_id_does_not_trigger_order_index_incomplete(
    world: Dict[str, Any], orders_table: Any
) -> None:
    independent = _order("Devon", "free-2", lines=[_line(line_item_id="line-free-2")], day=8)
    independent.pop("orderSortKey", None)
    orders_table.put_item(Item=independent)

    page = _ok(_admin())
    assert all(row["orderId"] != independent["orderId"] for row in page["items"])


def test_other_unit_campaign_unindexed_order_does_not_refuse_or_leak(world: Dict[str, Any], orders_table: Any) -> None:
    """A joined Order for another Unit Campaign in the same Scout Campaign does not refuse this report."""
    foreign = _order(
        "Devon",
        "crew-2",
        unit_id=CREW_529,
        unit_campaign_id=CREW_529_SPRING,
        lines=[_line(line_item_id="line-crew-2")],
        day=12,
    )
    foreign.pop("orderSortKey", None)
    orders_table.put_item(Item=foreign)

    page = _ok(_admin())
    assert all(row["orderId"] != foreign["orderId"] for row in page["items"])


def test_unit_campaign_order_lines_accept_a_bare_campaign_id_filter(world: Dict[str, Any]) -> None:
    expected = _items(_admin(unit_campaign_id=PACK_3149_OLD, campaign_id=DEVON_CAMPAIGN))
    assert expected
    bare = DEVON_CAMPAIGN.removeprefix("CAMPAIGN#")
    assert _items(_admin(unit_campaign_id=PACK_3149_OLD, campaign_id=bare)) == expected


def test_unit_campaign_order_lines_accept_a_bare_profile_id_filter(world: Dict[str, Any]) -> None:
    expected = _items(_admin(unit_campaign_id=PACK_3149_OLD, arguments={"profileId": DEVON_PROFILE}))
    assert expected
    bare = DEVON_PROFILE.removeprefix("PROFILE#")
    assert _items(_admin(unit_campaign_id=PACK_3149_OLD, arguments={"profileId": bare})) == expected
