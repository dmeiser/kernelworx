"""Wave 7.1 — the raw Order-line reporting reads (checklist §2.5.1, §2.5.2).

Resolver-level cases for the two queries the browser report engine assembles the
Seller Report, Order Details, and Council Needs from:

- ``unitCampaignOrderLines`` — the Unit Admin's raw line dataset (§2.5.1): one row per
  Order line with the customer contact, payment detail, and money the Order Details
  screen already shows that admin, whole cents included, and no server-side total
  anywhere (``DATA-Q-01``);
- ``scoutCampaignOrderLines`` — the same sales in the participant projection: the
  Scout's own lines with no customer name, phone, address, payment method, actor, or
  administrative audit field, and no aggregate summary (``DATA-Q-04``, ``AUTH-P``).

Both are read through the deployed handler against moto, so the authorization, the
origin-tenancy filter, the cursor scope, and the exact projected field set are the
deployed ones. The orders are planted as ``createOrder`` stores them — legacy rows
included, since pre-Wave-3 Orders carry no ``lineItemId`` and no ``fulfilledQuantity``
and the reporting read has to answer them like every other line.

``PAGE-01`` matters here more than anywhere else in this API: a report is only
authoritative when the loader reached every page, so a cursor that repositioned the
caller inside a different filter set, or a page that failed and left a short list
behind, is a wrong report rather than a truncated one.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from src.handlers.inventory_operations import (
    SCOUT_CAMPAIGN_ORDER_LINES_FIELD,
    UNIT_CAMPAIGN_ORDER_LINES_FIELD,
)
from src.handlers.participant_data import (
    SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD,
    SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD,
)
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

#: The whole SDL ``AdminOrderLineFact`` field set, asserted as a set so a widened
#: projection is caught even when the assertion that reads a field still passes.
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

#: The whole SDL ``ParticipantOrderLineFact`` field set (§2.5.2).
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

#: What may never appear anywhere inside a participant answer — the buyer's contact
#: detail, the payment the buyer used, and every actor field (§10.2, DATA-Q-04).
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
    """An Order business moment at ``day`` of November 2026, UTC."""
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
    """One line as the writers stored it before Wave 3: no id, no fulfilled quantity."""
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
    """One Order row, at a chosen business moment.

    ``day`` is what makes the page order and the ``dateRange`` boundary testable; the
    fixture default puts every sale at the same instant, where the tie-break decides.
    """
    item = sold_order_item(
        owner,
        suffix=suffix,
        unit_id=unit_id,
        unit_campaign_id=unit_campaign_id,
        lines=lines if lines is not None else [_line()],
    )
    item["orderDate"] = _moment(day)
    item["customerPhone"] = "303-555-0142"
    item["customerAddress"] = {"street": "12 Fixture Way", "city": "Aurora", "state": "CO", "zipCode": "80013"}
    return item


# Devon's Scout Campaign is joined to the fall Unit Campaign (ACTIVE membership). Its
# sales are the ones that Unit Campaign's report answers.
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
#: A sale Devon took while the same Scout Campaign was linked to the spring Unit
#: Campaign: same partition, different report (§5.19 freezes the origin). This one is
#: also the pre-Wave-3 shape: no line identity, no fulfilled quantity, no version.
SPRING_ORIGIN_ORDER = _order(
    "Devon", "spring", unit_id=PACK_3149, unit_campaign_id=PACK_3149_OLD, lines=[_legacy_line()], day=3
)
SPRING_ORIGIN_ORDER.pop("fulfillmentVersion")
#: An independent sale: no Unit scope, so no Unit Admin's report answers it.
INDEPENDENT_ORDER = _order("Devon", "free", lines=[_line(line_item_id="line-d1")], day=8)
#: A pre-Wave-3 independent sale, so the legacy shape is answered outside every Unit too.
LEGACY_ORDER = _order("Devon", "legacy", lines=[_legacy_line(product_id=PRODUCT_TWO)], day=1)
LEGACY_ORDER.pop("fulfillmentVersion")
# Emery's campaign sits in the spring Unit Campaign with a REMOVED membership, and
# Riley's in another Unit entirely.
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
#: Devon's campaign with an unparseable business moment: a row a report can still list,
#: but never inside a window it cannot be placed in.
UNPARSEABLE_ORDER = _order(
    "Devon", "garbage", unit_id=PACK_3149, unit_campaign_id=PACK_3149_FALL, lines=[_line(line_item_id="line-g1")], day=9
)
UNPARSEABLE_ORDER["orderDate"] = "not-a-date"
# A real record can carry the field and no value in it. The read answers "" rather
# than guessing, and the report shows an empty cell rather than a missing one.
UNPARSEABLE_ORDER["customerName"] = ""
#: Taylor's campaign has never joined a Unit, and this is its only sale. Seeded by the
#: test that needs it rather than by ``world``: the read has to answer an independent
#: campaign to its owner, and no Unit Campaign's report may answer it.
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
    """Follow every cursor the way the browser loader does, and return every row."""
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
    """What identifies one answer row, so overlap and duplication are visible."""
    return [(row["orderId"], row["productId"], row["lineItemId"]) for row in items]


def _walk_names(value: Any) -> set[str]:
    """Every key anywhere inside an answer, so a field cannot hide in a nested object."""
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
    """The persona world plus the ``orders`` rows both reads flatten into line facts."""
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


# --- §2.5.1 unitCampaignOrderLines (DATA-Q-01, AUTH-U) ---------------------------


def test_admin_reads_one_row_per_line_with_the_full_projection(world: Dict[str, Any]) -> None:
    """DATA-Q-01-01: the whole Order Details shape per line, nothing summed."""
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
    # Money is whole cents, and the Order total rides every line of its Order so a page
    # of lines never needs a second read to show the Order total.
    assert first["pricePerUnitCents"] == 350
    assert first["subtotalCents"] == 1400
    assert first["orderTotalCents"] == 1400 + 1999
    shared = [row for row in items if row["orderId"] == FALL_ORDER["orderId"]]
    assert {row["orderTotalCents"] for row in shared} == {3399}
    # DATA-Q-01: the answer is rows. ``set(first) == ADMIN_FIELDS`` above is what holds
    # the line to the contract: one Order total per line, and no per-seller, per-Scout,
    # or per-campaign aggregate anywhere.


def test_money_is_whole_cents_and_never_float_drift(world: Dict[str, Any]) -> None:
    """The cent conversion is exact for the prices the catalog actually holds."""
    items = {row["lineItemId"]: row for row in _items(_admin())}
    assert items["line-a2"]["pricePerUnitCents"] == 1999
    assert items["line-a2"]["subtotalCents"] == 1999
    assert items["line-b2"]["pricePerUnitCents"] == 350
    assert items["line-b2"]["subtotalCents"] == 700


#: The Order-level fields the Order Details screen shows for a sale: exactly what the
#: deployed ``getOrder`` resolver answers, which is the stored row verbatim.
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
    """The parity claim rests on what ``getOrder`` actually is: a pass-through.

    If that JS resolver ever starts projecting or reshaping fields, comparing the
    reporting row against the stored row stops proving parity with the screen, and this
    guard is the test that says so.
    """
    resolver = Path("tofu/application/appsync/js-resolvers/return_order_fn.js").read_text(encoding="utf-8")
    assert "return order;" in resolver, "getOrder answers ctx.stash.order as stored"
    assert "const projection" not in resolver, "the resolver builds no new object"


def test_order_details_parity_with_the_order_projection(world: Dict[str, Any]) -> None:
    """DATA-Q-01-01: the same sale answers identically through the Order screen and here.

    ``getOrder`` answers the stored row verbatim (see the guard above), so the comparison
    is against the stored row itself -- not against a Python builder the Order screen
    never calls, which is the comparison that would pass while the screen disagreed. Both
    shapes are exercised: a current row and a pre-Wave-3 row with no line identity, no
    fulfilled quantity, and no version, because a Seller Report answers both.
    """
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
    # Fields the stored row never carried answer the zero the screen shows, not a copy
    # of something guessed: fulfillmentVersion is the read's own absence answer.
    assert "fulfillmentVersion" not in SPRING_ORIGIN_ORDER
    assert legacy["fulfillmentVersion"] == 0


def test_legacy_line_without_identity_or_version_answers_like_every_other_line(world: Dict[str, Any]) -> None:
    """A pre-Wave-3 row is a report row too: no id, no fulfilled quantity, no version.

    Nothing is backfilled for the reporting reads, so the row written before Wave 3 has
    to answer with the same shape — ``lineItemId`` null, ``fulfilledQuantity`` 0,
    ``fulfillmentVersion`` 0 — or a Seller Report would silently drop a season of sales.
    """
    items = _items(_admin(unit_campaign_id=PACK_3149_OLD, campaign_id=DEVON_CAMPAIGN))
    assert len(items) == 1
    row = items[0]
    assert row["orderId"] == SPRING_ORIGIN_ORDER["orderId"]
    assert row["lineItemId"] is None
    assert row["fulfilledQuantity"] == 0
    assert row["fulfillmentVersion"] == 0
    assert row["pricePerUnitCents"] == 200
    assert row["subtotalCents"] == 400
    # The independent sale sits in the same partition and has no origin at all, so no
    # Unit Campaign's report is entitled to it.
    assert INDEPENDENT_ORDER["orderId"] not in {item["orderId"] for item in items}


def test_a_field_the_record_carries_no_value_for_answers_empty(world: Dict[str, Any]) -> None:
    """No value is not no field: the row keeps its shape and answers ``""``.

    Dropping the key would make one report row a different shape from the next, and a
    browser sorting or grouping by that column would have to handle a hole that the
    contract says is an empty string.
    """
    rows = {row["lineItemId"]: row for row in _items(_admin())}
    sparse = rows["line-g1"]
    assert set(sparse) == ADMIN_FIELDS
    assert sparse["customerName"] == ""
    assert sparse["customerPhone"] == UNPARSEABLE_ORDER["customerPhone"]


def test_report_rows_come_from_the_rows_own_origin_not_the_scope_named(world: Dict[str, Any]) -> None:
    """AUTH-U: naming a scope is not an access path, and a filter never widens an answer.

    The spring-origin sale, the independent sale, and another Unit's sale all sit in
    partitions this read touches; none is answered for the fall campaign. And pointing
    ``campaignId`` at a Scout Campaign this campaign has no sales in answers empty
    rather than opening that campaign's sales.
    """
    items = _items(_admin())
    answered = {row["orderId"] for row in items}
    assert answered == {FALL_ORDER["orderId"], FALL_ORDER_LATER["orderId"], UNPARSEABLE_ORDER["orderId"]}
    assert all(row["unitCampaignId"] == PACK_3149_FALL for row in items)

    assert _items(_admin(campaign_id=EMERY_CAMPAIGN)) == []
    assert _items(_admin(campaign_id=RILEY_CAMPAIGN)) == []


def test_removed_membership_still_contributes_its_sales(world: Dict[str, Any]) -> None:
    """A sale taken while the Scout was in the campaign stays in that campaign's report.

    Removal never rewrites history (API-FIX-05), so the roster read that picks the Scout
    Campaigns to walk includes REMOVED memberships; the alternative is a report that
    loses a Scout's sales because they left.
    """
    items = _items(_admin(unit_campaign_id=PACK_3149_OLD))
    assert _line_keys(items) == [(SPRING_MEMBERSHIP_ORDER["orderId"], PRODUCT_ONE, "line-e1")]


def test_readers_without_unit_admin_are_refused(world: Dict[str, Any]) -> None:
    """AUTH-U: a Profile share is not a Unit grant, and a foreign admin gets nothing."""
    # Taylor holds WRITE on the selling Scout's profile and is not a Unit Admin.
    assert_is_error(_admin("Taylor"), "NOT_FOUND")
    # Riley admins a different Unit; the answer is the one a campaign that does not
    # exist gets, so a Unit Campaign id is not an existence oracle.
    assert_is_error(_admin("Riley"), "NOT_FOUND")
    # An unauthenticated caller is refused the same way every Unit read refuses it.
    assert_is_error(_admin(None), "UNAUTHORIZED")


def _page(cursor: Optional[str], limit: int) -> Dict[str, Any]:
    """The ``page`` argument for one step of a walk."""
    return {"limit": limit, **({"cursor": cursor} if cursor else {})}


def test_multi_page_walks_every_line_once(world: Dict[str, Any]) -> None:
    """PAGE-01: the cursor reaches the whole set, in the order the first page promised."""
    walked = _line_keys(_walk_pages(lambda cursor: _admin(arguments={"page": _page(cursor, 2)})))
    assert sorted(walked) == sorted(_line_keys(_items(_admin())))
    assert len(walked) == len(set(walked)), "no line twice, and none skipped"
    # Newest first by the Order's own moment, then the line's identity inside one Order.
    assert walked[0][0] == FALL_ORDER_LATER["orderId"]
    assert [key[2] for key in walked[:2]] == ["line-b2", "line-b1"]


def _continue_walk(call: Any, first_page: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Walk on from a page the caller already holds, the way the browser loader does."""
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
    """PAGE-01: a pre-Wave-3 line has no id, but the page cut still counts it.

    Two lines of the same product on one Order share (instant, orderId, product) --
    the whole position when nothing else distinguishes them -- so a strict boundary
    comparison at that cut answered the walk finished after the first of them. The line's
    place in its Order is part of its position, which gives each row a position of its
    own without inventing an id the stored row never had.
    """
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
    # Every other row reaches the walk exactly once; it is the two legacy lines of one
    # product that cannot be told apart by identity, and the count above is what counts
    # them -- the line ids the read may not invent stay None for both.
    assert len(keys) == 7


def test_reordering_one_orders_lines_does_not_repeat_a_line_the_caller_holds(
    world: Dict[str, Any], orders_table: Any
) -> None:
    """PAGE-01: an ``updateOrder`` may hand back the same lines in a different array order.

    ``update_order_fn`` inherits the stored ``lineItemId`` of every line it is given, so a
    line keeps its identity while its place in the array moves. A boundary built on that
    place would name a different line on the next page: the caller is served a line it
    already holds and loses the one that moved below it. A line with an identity is
    positioned by that identity, so the edit moves nothing the caller is standing on.
    """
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
    """PAGE-01: a boundary inside an identity-less Order cannot be followed after a rewrite.

    A pre-Wave-3 line has no ``lineItemId``, so it is positioned by its place in the
    array -- and an Order edit that hands those lines real ids moves every one of them.
    Continuing from a boundary that no longer names the line it was issued for would end
    the walk early with lines still unread, which is what the review found. The read
    refuses that page instead, naming why, so the browser starts the report again rather
    than publishing a short one.
    """
    legacy_pair = _order(
        "Devon",
        "legacy-edit",
        unit_id=PACK_3149,
        unit_campaign_id=PACK_3149_FALL,
        lines=[_legacy_line(product_id=PRODUCT_TWO), _legacy_line(product_id=PRODUCT_TWO)],
        day=13,
    )
    orders_table.put_item(Item=legacy_pair)
    # The page boundary has to fall inside the identity-less Order, which is what the
    # edit below moves: productId=prod-2 puts the two legacy lines between the two
    # identified ones, and limit 1 walks one line per page.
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
    """PAGE-01: a cursor names the row the caller holds, not how many rows came before it.

    The list is rebuilt from live Orders on every request, so a sale can leave it between
    pages. An offset counts the rows that *used to be* ahead of the caller: with two lines
    gone from ahead, the next page would start two rows late and the walk would end having
    never seen them, with a full page and no error to show. A boundary compares against
    the rows themselves, so what moved around it cannot move the cut.
    """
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
    """PAGE-01 on a filtered walk: the filter is re-applied per page, so rows leave it.

    A Council Needs list reads ``fulfilled: false`` while its Scout lane works through the
    queue. The line the caller already holds leaves the filter mid-walk, which under an
    offset pulls the unread rows up into its place and drops one off the end of the report.
    """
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
    """PAGE-01: a cursor is a position in one result set, not a global offset."""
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
    """PAGE-01: a cursor page one issues, page two must accept.

    The scope token spells out every filter, and with writer-format ids and both ends of
    a date window it outgrows the length ``parse_page_cursor`` refuses -- over 512
    characters, the issued token was rejected by the very next call with data still to
    read. Every filter the read documents is set on the first page; the walk that follows
    has to complete.
    """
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
    """A page that cannot be honoured answers an error, never a shorter list.

    The browser loader treats a returned page as authoritative, so an out-of-range
    position has to be a failure the loader can see: answering it with an empty page
    would end the walk and publish a report that is quietly missing rows.
    """
    payload = _admin(arguments={"page": {"limit": 101}})
    assert_is_error(payload, "INVALID_INPUT")
    payload = _admin(arguments={"page": {"limit": 0}})
    assert_is_error(payload, "INVALID_INPUT")
    assert "items" not in payload, "a refused page returns no items at all"


def test_a_page_that_fails_after_one_succeeded_fails_the_walk_too(world: Dict[str, Any]) -> None:
    """PAGE-01: a failure mid-walk is not softened by the pages that came before it.

    A loader that saw a good first page would otherwise be able to publish that page as
    a report, so the failure has to answer with the same refusal on the second call as on
    the first, with no items in it at all.
    """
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
    """The 50/100 contract: no page is capped below what the scope holds."""
    page = _ok(_admin())
    assert len(page["items"]) == 5
    assert page["pageInfo"]["hasNextPage"] is False


def test_filters_narrow_the_rows_and_the_cursor_scope_with_them(world: Dict[str, Any]) -> None:
    """``profileId``/``productId``/``fulfilled``/``dateRange`` select lines, not Orders."""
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
    # The row whose date cannot be placed is kept when nothing asked for a window and
    # dropped when one did; it is never guessed into range.
    assert "line-g1" in {row["lineItemId"] for row in _items(_admin())}
    assert "line-g1" not in {row["lineItemId"] for row in window}


def test_an_invalid_filter_is_refused_before_any_page_is_answered(world: Dict[str, Any]) -> None:
    assert_is_error(_admin(arguments={"productId": ""}), "INVALID_INPUT")
    assert_is_error(_admin(arguments={"fulfilled": "yes"}), "INVALID_INPUT")
    assert_is_error(_admin(arguments={"dateRange": {"startAt": _moment(10), "endAt": _moment(9)}}), "INVALID_INPUT")


# --- §2.5.2 scoutCampaignOrderLines (DATA-Q-04, AUTH-P) --------------------------


def test_participant_answer_carries_only_its_own_facts(world: Dict[str, Any]) -> None:
    """DATA-Q-04-01: the sale's facts, and no buyer contact or administrative field.

    The check is on every key at every depth rather than on the top-level field list,
    because the projection's whole purpose is that a widened Order row cannot reach a
    Scout's report by somebody forgetting to subtract a field.
    """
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
    """The participant door is the Profile grant: the owner reads their own campaign."""
    owner = _items(_participant("Devon", campaign_id=DEVON_CAMPAIGN))
    writer = _items(_participant("Taylor", campaign_id=DEVON_CAMPAIGN))
    assert _line_keys(owner) == _line_keys(writer)
    assert_is_error(_participant("Devon", campaign_id=RILEY_CAMPAIGN), "FORBIDDEN")


def test_scouts_may_not_read_another_scouts_lines(world: Dict[str, Any]) -> None:
    """AUTH-P: Riley holds READ on Avery, and Avery has no sales here."""
    assert_is_error(_participant("Riley", campaign_id=DEVON_CAMPAIGN), "FORBIDDEN")
    assert_is_error(_participant(None, campaign_id=DEVON_CAMPAIGN), "UNAUTHORIZED")
    assert_is_error(_participant("Emery", campaign_id=DEVON_CAMPAIGN), "FORBIDDEN")


def test_a_scout_campaign_with_no_unit_membership_is_its_owners_to_read(
    world: Dict[str, Any], orders_table: Any
) -> None:
    """AUTH-P: independence is not invisibility to the Scout who owns the sales.

    The roster is how a campaign's Profiles are found, and a campaign that never joined a
    Unit has no roster row. Its owner is still the Profile the campaign record names, and
    a report over their own sales is the read this surface exists for; the Profile grant,
    not a membership, is what authorizes it.
    """
    orders_table.put_item(Item=INDEPENDENT_CAMPAIGN_ORDER)

    items = _items(_participant("Taylor", campaign_id=TAYLOR_CAMPAIGN))
    assert _line_keys(items) == [(INDEPENDENT_CAMPAIGN_ORDER["orderId"], PRODUCT_ONE, "line-h1")]
    assert all(row["unitCampaignId"] is None for row in items), "an independent sale has no origin"
    assert not (_walk_names(items) & FORBIDDEN_PARTICIPANT_NAMES)

    # The owner door is the only one. Avery admins a Unit these sales were not taken in,
    # and Blake has no grant on the Profile at all; both get the refusal a campaign they
    # may not read always gets.
    assert_is_error(_participant("Avery", campaign_id=TAYLOR_CAMPAIGN), "FORBIDDEN")
    assert_is_error(_participant("Blake", campaign_id=TAYLOR_CAMPAIGN), "FORBIDDEN")
    # A campaign id that names no campaign has no owner to fall back to either, so the
    # last resort is a refusal, not an open door.
    assert_is_error(_participant("Taylor", campaign_id="CAMPAIGN#camp-nobody-fixture"), "FORBIDDEN")
    # And a Unit Admin's report still does not answer it: no origin means no Unit
    # Campaign's Seller Report carries it, owner or not.
    assert _items(_admin(unit_campaign_id=PACK_3149_FALL, campaign_id=TAYLOR_CAMPAIGN)) == []


def test_the_owner_fallback_does_not_open_the_credit_reads(world: Dict[str, Any], orders_table: Any) -> None:
    """The independent-campaign fallback is the Order-line read's, and only its.

    ``scoutCampaignCreditAllocations`` and ``scoutCampaignPendingAllocations`` resolve
    access through the same roster helper, so a fallback left in the helper would quietly
    open both: an independent campaign's owner would read credit through endpoints whose
    authorization this reporting card was never asked to widen.
    """
    orders_table.put_item(Item=INDEPENDENT_CAMPAIGN_ORDER)

    for field in (SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS_FIELD, SCOUT_CAMPAIGN_PENDING_ALLOCATIONS_FIELD):
        assert_is_error(
            _read(field, "Taylor", campaign_id=TAYLOR_CAMPAIGN, arguments={"page": {"limit": 2}}), "FORBIDDEN"
        )
    # The control: the fallback answers the Order-line read for the same owner, and a
    # campaign with a roster still answers its credit reads untouched.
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
    """PAGE-01 on the participant surface: a sale leaving the rebuilt list is not resurrected.

    The admin door has the same drift tests; a Scout's own report needs them too, because
    the read their Seller Report is built from is the participant one, not the admin one.
    """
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
    """AUTH-U: a Unit Admin is not answered across every Unit it happens to hold."""
    assert_is_error(_participant("Avery", campaign_id=DEVON_CAMPAIGN), "FORBIDDEN")
    named = _items(_participant("Avery", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_FALL))
    assert {row["lineItemId"] for row in named} == {"line-a1", "line-a2", "line-b1", "line-b2", "line-g1"}
    # Even with the admin door open, the projection stays participant-shaped.
    assert not (_walk_names(named) & FORBIDDEN_PARTICIPANT_NAMES)


def test_each_scope_is_answered_on_its_own(world: Dict[str, Any]) -> None:
    """DATA-Q-04-02: one Scout Campaign spanning Unit Campaigns is two answers.

    Devon's campaign sold under fall and under spring. Naming either scope answers only
    that scope, and the two together are the same set of lines the unscoped read gave —
    never one merged total, and never a line in both.
    """
    fall = _items(_participant("Avery", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_FALL))
    spring = _items(_participant("Avery", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_OLD))
    assert {row["lineItemId"] for row in fall} == {"line-a1", "line-a2", "line-b1", "line-b2", "line-g1"}
    assert {row["lineItemId"] for row in spring} == {None}
    assert all(row["unitCampaignId"] == PACK_3149_OLD for row in spring)


def test_a_scope_the_caller_may_not_read_is_refused_not_answered_empty(world: Dict[str, Any]) -> None:
    """AUTH-P/AUTH-U: an unauthorized named scope is the answer a missing scope gets.

    An empty page would say "no sales in this scope", which is a different fact from
    "you may not read this one", and it would let a caller walk a Unit Campaign list
    looking for one that answers.
    """
    assert_is_error(_participant("Riley", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_FALL), "NOT_FOUND")
    assert_is_error(_participant("Devon", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=CREW_529_SPRING), "NOT_FOUND")


def test_revoked_access_stops_answering_immediately(world: Dict[str, Any], shares_table: Any) -> None:
    """A share that is gone is gone: nothing about this read is cached across calls."""
    assert _items(_participant("Taylor", campaign_id=DEVON_CAMPAIGN))
    assert _items(_participant("Taylor", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_FALL))
    shares_table.delete_item(Key={"profileId": DEVON_PROFILE, "targetAccountId": f"ACCOUNT#{account_id('Taylor')}"})
    assert_is_error(_participant("Taylor", campaign_id=DEVON_CAMPAIGN), "FORBIDDEN")
    assert_is_error(_participant("Taylor", campaign_id=DEVON_CAMPAIGN, unit_campaign_id=PACK_3149_FALL), "NOT_FOUND")


def test_rejoining_a_unit_campaign_reports_each_line_once(world: Dict[str, Any], unit_campaigns_table: Any) -> None:
    """No duplication after a rejoin: the line is one row, wherever the Scout sits now.

    Emery's campaign left the spring campaign and joins the fall one. The membership
    read that resolves the participant scope sees the profile twice across the two
    scopes, and the Order partitions are walked once, so a report built over both scopes
    cannot count one sale twice — and the spring sale keeps answering under the scope it
    was taken in rather than moving with the Scout.
    """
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
    """PAGE-01 on the participant surface: every line reached, and no cursor crossing."""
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
    """An empty report is a real answer; the refusal is reserved for the scope.

    The two answers stay distinguishable on purpose: a filter that selects nothing is
    "no sales match", while a scope the caller may not read is a refusal, and a loader
    that could not tell them apart would publish an empty report over a denial.
    """
    page = _ok(
        _participant("Devon", campaign_id=DEVON_CAMPAIGN, arguments={"productId": "CATALOG#fixture-default#prod-9"})
    )
    assert page["items"] == []
    assert page["pageInfo"] == {"endCursor": None, "hasNextPage": False}
