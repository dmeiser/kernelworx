"""Unit tests for the Show & Sell We Owe write path (reserve / fulfill / obligations query).

Direct op-function calls riding moto DynamoDB through the conftest
``dynamodb_table`` fixture, with ``uow._default_client`` patched to a plain
``boto3.client("dynamodb")`` so ``TransactUnitOfWork.commit`` lands in the mock,
mirroring the schedule-ops suite. Every write is asserted at three layers: the
returned view, the stored rows, and the idempotency marker. The balance-ledger
moves are additionally asserted through a ``TransactUnitOfWork`` spy, pinning
the dual-attribute single-UpdateItem contract (and its floor conditions) exactly.
"""

import re
from decimal import Decimal
from typing import Any, Dict, List, Optional

import boto3
import pytest

from src.handlers import show_and_sell_we_owe_ops as ops
from src.storage import uow
from src.storage.uow import TransactUnitOfWork
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UNIT = "unit-1"
ADMIN_SUB = "admin-sub-1"
DB_CALLER = f"ACCOUNT#{ADMIN_SUB}"
OUTSIDER_SUB = "outsider-sub-9"
CATALOG_ID = "CATALOG#cat-1"
PRODUCT = "PROD#widget-1"
OTHER_PRODUCT = "PROD#gadget-1"
PRICE_CENTS = 1500
UC_SK = "UC#row-1"
UC_ID = "UC#unit-1#row-1"
LEDGER_PK = "UC#unit-1#row-1"  # ledger_pk keeps the UC# prefix as-is
EVENT_ID = "ss-event-1"
OTHER_EVENT_ID = "ss-event-2"
WE_OWE_ID = "we-owe-1"
SEED_TS = "2026-01-15T10:00:00.000000Z"
LATER_TS = "2026-02-01T00:00:00.000000Z"
_CANONICAL_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
_UUID_SHAPE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# The exact dual-balance update expression the queue builder emits, so a spy
# assertion can pin it verbatim instead of re-deriving it.
_BALANCE_SET = (
    "SET #phys = if_not_exists(#phys, :zero) + :phys, #sip = if_not_exists(#sip, :zero) + :sip, "
    "#v = if_not_exists(#v, :zero) + :one, #updatedAt = :now"
)
_VERSION_GUARD = "#v = :expectedVersion"
_PHYS_FLOOR = "#phys >= :physFloor"
_SIP_FLOOR = "#sip >= :sipFloor"


@pytest.fixture(autouse=True)
def _moto_default_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Point TransactUnitOfWork's low-level client at moto's in-memory DynamoDB."""
    monkeypatch.setattr(uow, "_default_client", lambda: boto3.client("dynamodb"))


def _expect_app_error(code: str, call: Any) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == code
    return raised.value


def _assert_canonical_ts(ts: Any) -> None:
    """The handlers stamp canonical UTC instants; assert the shape, not the value."""
    assert isinstance(ts, str)
    assert _CANONICAL_TS.match(ts), f"not a canonical UTC instant: {ts!r}"


def _seed_unit_stack() -> None:
    """Seed METADATA, the admin's GRANT, and the unit-campaign row (the authz stack)."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": "METADATA",
            "unitType": "Pack",
            "unitNumber": 158,
            "displayName": "Pack 158",
            "adminCount": 1,
            "version": 1,
        }
    )
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"GRANT#{DB_CALLER}",
            "accountId": DB_CALLER,
            "unitId": UNIT,
            "role": "ADMIN",
            "version": 1,
        }
    )
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": UC_SK,
            "unitCampaignId": UC_ID,
            "catalogId": CATALOG_ID,
            "isActive": True,
            "version": 1,
        }
    )


def _seed_catalog(*, products: Optional[List[Dict[str, Any]]] = None) -> None:
    """Seed the unit campaign's catalog row; products may be omitted entirely."""
    item: Dict[str, Any] = {"catalogId": CATALOG_ID}
    if products is not None:
        item["products"] = products
    tables.catalogs.put_item(Item=item)


def _seed_balance(*, kernel: int = 10, sold: int = 0, council: int = 0, version: int = 5) -> None:
    """Seed the product's BAL# row in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{PRODUCT}",
            "productId": PRODUCT,
            "kernelPhysicalQty": kernel,
            "soldInPossessionQty": sold,
            "councilOnOrderQty": council,
            "version": version,
            "updatedAt": SEED_TS,
        }
    )


def _seed_pointer(we_owe_id: str = WE_OWE_ID) -> None:
    """Seed the WE_OWE_LOOKUP# pointer row locating the obligation."""
    tables.unit_campaign_ledger.put_item(
        Item={"pk": f"WE_OWE_LOOKUP#{we_owe_id}", "sk": "POINTER", "unitCampaignId": UC_ID}
    )


def _seed_obligation(
    we_owe_id: str = WE_OWE_ID,
    *,
    status: str = "OPEN",
    remaining: int = 5,
    reserved: int = 0,
    fulfilled: int = 0,
    cancelled: int = 0,
    original: int = 5,
    version: int = 1,
    created_at: str = SEED_TS,
    event_id: str = EVENT_ID,
    fulfillments: Optional[List[Dict[str, Any]]] = None,
    close_reason: Optional[str] = None,
) -> None:
    """Seed one WE_OWE# obligation row (plus nothing else) under the ledger partition."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"WE_OWE#{we_owe_id}",
        "weOweId": we_owe_id,
        "showAndSellId": event_id,
        "productId": PRODUCT,
        "buyerName": "Sam Buyer",
        "status": status,
        "unitPriceCentsSnapshot": PRICE_CENTS,
        "originalQty": original,
        "fulfilledQty": fulfilled,
        "cancelledQty": cancelled,
        "remainingQty": remaining,
        "reservedQty": reserved,
        "version": version,
        "createdAt": created_at,
        "updatedAt": created_at,
    }
    if fulfillments is not None:
        item["fulfillments"] = fulfillments
    if close_reason is not None:
        item["closeReason"] = close_reason
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_sale_row(
    sale_id: str,
    sale_at: str,
    *,
    event_id: str = EVENT_ID,
    revision: int = 1,
    total_cents: int = 1500,
    version: int = 1,
    line_items: Optional[List[Dict[str, Any]]] = None,
    prior_revisions: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Seed one SALE#<eventId>#<saleId> row; None omits the attribute entirely."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"SALE#{event_id}#{sale_id}",
        "saleId": sale_id,
        "showAndSellId": event_id,
        "saleAt": sale_at,
        "status": "ACTIVE",
        "revision": revision,
        "totalCents": total_cents,
        "version": version,
        "buyerName": "Sam Buyer",
    }
    if line_items is not None:
        item["lineItems"] = line_items
    if prior_revisions is not None:
        item["priorRevisions"] = prior_revisions
    tables.unit_campaign_ledger.put_item(Item=item)


def _obligation_row(we_owe_id: str = WE_OWE_ID) -> Optional[Dict[str, Any]]:
    """Read one stored obligation row; None when missing."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": LEDGER_PK, "sk": f"WE_OWE#{we_owe_id}"}
    ).get("Item")
    return item


def _balance_row() -> Optional[Dict[str, Any]]:
    """Read the stored BAL# row."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": LEDGER_PK, "sk": f"BAL#{PRODUCT}"}
    ).get("Item")
    return item


def _mov_rows() -> List[Dict[str, Any]]:
    """Every MOV# ledger movement row of the partition."""
    response = tables.unit_campaign_ledger.query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
        ExpressionAttributeValues={":pk": LEDGER_PK, ":p": "MOV#"},
    )
    rows: List[Dict[str, Any]] = response.get("Items", [])
    return rows


def _marker(operation: str, scope: str) -> Optional[Dict[str, Any]]:
    """Read one idempotency marker row; None when the write never committed."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": f"IDEM#{DB_CALLER}#{operation}#{scope}", "sk": "IDEM"}
    ).get("Item")
    return item


def _reserve_args(**overrides: Any) -> Dict[str, Any]:
    """A valid reserve payload: target 2, obligation version 1."""
    args: Dict[str, Any] = {
        "weOweId": WE_OWE_ID,
        "reservedQty": 2,
        "expectedVersion": 1,
        "idempotencyKey": "reserve-1",
    }
    args.update(overrides)
    return args


def _fulfill_args(**overrides: Any) -> Dict[str, Any]:
    """A valid fulfill payload: quantity 2 from the kernel reserve, version 1."""
    args: Dict[str, Any] = {
        "weOweId": WE_OWE_ID,
        "quantity": 2,
        "source": "RESERVED_KERNEL",
        "expectedVersion": 1,
        "idempotencyKey": "fulfill-1",
    }
    args.update(overrides)
    return args


def _obligations_args(**overrides: Any) -> Dict[str, Any]:
    """A valid obligations-query payload: the unit campaign, no status filter."""
    args: Dict[str, Any] = {"unitCampaignId": UC_ID}
    args.update(overrides)
    return args


def _spy_unit_of_work(monkeypatch: pytest.MonkeyPatch) -> List[Dict[str, Any]]:
    """Record every Put/Update the transaction queues, still delegating to the real methods."""
    recorded: List[Dict[str, Any]] = []
    real_put = TransactUnitOfWork.put
    real_update = TransactUnitOfWork.update

    def put(
        self: TransactUnitOfWork,
        table_name: str,
        item: Dict[str, Any],
        *,
        condition: Optional[str] = None,
        expr_names: Optional[Dict[str, Any]] = None,
        expr_values: Optional[Dict[str, Any]] = None,
    ) -> None:
        recorded.append({"kind": "put", "table": table_name, "item": item})
        real_put(self, table_name, item, condition=condition, expr_names=expr_names, expr_values=expr_values)

    def update(
        self: TransactUnitOfWork,
        table_name: str,
        key: Dict[str, Any],
        update_expression: str,
        *,
        condition: Optional[str] = None,
        expr_names: Optional[Dict[str, Any]] = None,
        expr_values: Optional[Dict[str, Any]] = None,
    ) -> None:
        recorded.append(
            {
                "kind": "update",
                "table": table_name,
                "key": key,
                "expression": update_expression,
                "condition": condition,
                "expr_values": expr_values,
            }
        )
        real_update(
            self,
            table_name,
            key,
            update_expression,
            condition=condition,
            expr_names=expr_names,
            expr_values=expr_values,
        )

    monkeypatch.setattr(TransactUnitOfWork, "put", put)
    monkeypatch.setattr(TransactUnitOfWork, "update", update)
    return recorded


class TestRowKeys:
    """The three row-key builders of the ledger partition vocabulary."""

    def test_sale_key(self) -> None:
        assert ops._sale_key(LEDGER_PK, EVENT_ID, "sale-a") == {"pk": LEDGER_PK, "sk": f"SALE#{EVENT_ID}#sale-a"}

    def test_we_owe_key(self) -> None:
        assert ops._we_owe_key(LEDGER_PK, WE_OWE_ID) == {"pk": LEDGER_PK, "sk": f"WE_OWE#{WE_OWE_ID}"}

    def test_we_owe_lookup_key(self) -> None:
        assert ops._we_owe_lookup_key(WE_OWE_ID) == {"pk": f"WE_OWE_LOOKUP#{WE_OWE_ID}", "sk": "POINTER"}


class TestGetRow:
    """The strongly consistent base-table read: present rows and the NOT_FOUND arc."""

    def test_present_row_and_missing_row(self, dynamodb_table: Any) -> None:
        tables.unit_campaign_ledger.put_item(Item={"pk": LEDGER_PK, "sk": f"WE_OWE#{WE_OWE_ID}", "marker": "x"})
        row = ops._get_row(ops._we_owe_key(LEDGER_PK, WE_OWE_ID), "We Owe obligation")
        assert row == {"pk": LEDGER_PK, "sk": f"WE_OWE#{WE_OWE_ID}", "marker": "x"}
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops._get_row(ops._we_owe_key(LEDGER_PK, "ghost"), "Catalog")
        )
        assert error.message == "Catalog not found"  # the `what` label rides the message


class TestCatalogProductsFull:
    """The sale-validation product projection: Decimal coercion and the missing catalog."""

    def test_missing_catalog_is_not_found(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops._catalog_products_full("CATALOG#ghost-9"))
        assert error.message == "Catalog not found"

    def test_products_carry_coerced_prices_and_sort_order(self, dynamodb_table: Any) -> None:
        _seed_catalog(
            products=[
                {
                    "productId": PRODUCT,
                    "productName": "Widget",
                    "priceCents": PRICE_CENTS,
                    "description": "A sturdy widget",
                    "sortOrder": 2,
                },
                {"productId": OTHER_PRODUCT, "productName": "Gadget", "priceCents": 2500},
            ]
        )
        products = ops._catalog_products_full(CATALOG_ID)
        assert set(products) == {PRODUCT, OTHER_PRODUCT}
        widget = products[PRODUCT]
        assert widget == {
            "productId": PRODUCT,
            "productName": "Widget",
            "priceCents": PRICE_CENTS,
            "description": "A sturdy widget",
            "unitPriceCents": PRICE_CENTS,
            "sortOrder": 2,
        }
        # moto hands back Decimals; the projection coerces every numeric field to int.
        assert isinstance(widget["priceCents"], int)
        assert isinstance(widget["sortOrder"], int)
        gadget = products[OTHER_PRODUCT]
        assert gadget["priceCents"] == 2500
        assert gadget["unitPriceCents"] == 2500
        assert gadget["description"] is None  # absent description passes through as None
        assert gadget["sortOrder"] == 0  # absent sortOrder degrades to zero


class TestViews:
    """The pure row-to-view projections: key stripping, Decimal coercion, list mapping."""

    def test_line_view_coerces_and_preserves(self) -> None:
        line = {
            "lineItemId": "l-1",
            "productId": PRODUCT,
            "productNameSnapshot": "Widget",
            "unitPriceCentsSnapshot": Decimal(str(PRICE_CENTS)),
            "immediateQty": Decimal("1"),
            "weOweQty": Decimal("2"),
            "subtotalCents": Decimal("4500"),
        }
        view = ops._line_view(line)
        assert view["lineItemId"] == "l-1"
        assert view["productId"] == PRODUCT
        assert view["productNameSnapshot"] == "Widget"
        for field in ("unitPriceCentsSnapshot", "immediateQty", "weOweQty", "subtotalCents"):
            assert isinstance(view[field], int)
        assert view["subtotalCents"] == 4500

    def test_revision_view_maps_lines_or_defaults_to_empty(self) -> None:
        rev = {
            "revision": Decimal("2"),
            "totalCents": Decimal("3000"),
            "lineItems": [
                {
                    "productId": PRODUCT,
                    "unitPriceCentsSnapshot": Decimal(str(PRICE_CENTS)),
                    "immediateQty": Decimal("1"),
                    "weOweQty": Decimal("0"),
                    "subtotalCents": Decimal(str(PRICE_CENTS)),
                }
            ],
        }
        view = ops._revision_view(rev)
        assert view["revision"] == 2
        assert view["totalCents"] == 3000
        assert len(view["lineItems"]) == 1
        assert view["lineItems"][0]["subtotalCents"] == PRICE_CENTS
        bare = ops._revision_view({"revision": Decimal("1"), "totalCents": Decimal("100")})
        assert bare["lineItems"] == []  # a revision without lines projects an empty list

    def test_sale_view_strips_keys_and_maps_both_lists(self) -> None:
        row = {
            "pk": LEDGER_PK,
            "sk": f"SALE#{EVENT_ID}#sale-a",
            "saleId": "sale-a",
            "saleAt": LATER_TS,
            "status": "ACTIVE",
            "revision": Decimal("2"),
            "totalCents": Decimal("4500"),
            "version": Decimal("3"),
            "lineItems": [
                {
                    "productId": PRODUCT,
                    "unitPriceCentsSnapshot": Decimal(str(PRICE_CENTS)),
                    "immediateQty": Decimal("1"),
                    "weOweQty": Decimal("2"),
                    "subtotalCents": Decimal("4500"),
                }
            ],
            "priorRevisions": [
                {
                    "revision": Decimal("1"),
                    "totalCents": Decimal(str(PRICE_CENTS)),
                    "lineItems": [
                        {
                            "productId": PRODUCT,
                            "unitPriceCentsSnapshot": Decimal(str(PRICE_CENTS)),
                            "immediateQty": Decimal("1"),
                            "weOweQty": Decimal("0"),
                            "subtotalCents": Decimal(str(PRICE_CENTS)),
                        }
                    ],
                }
            ],
        }
        view = ops._sale_view(row)
        assert "pk" not in view and "sk" not in view
        assert view["saleId"] == "sale-a"
        assert view["revision"] == 2
        assert view["totalCents"] == 4500
        assert view["version"] == 3
        assert len(view["lineItems"]) == 1
        assert view["lineItems"][0]["subtotalCents"] == 4500
        assert len(view["priorRevisions"]) == 1
        assert view["priorRevisions"][0]["revision"] == 1
        assert view["priorRevisions"][0]["lineItems"][0]["subtotalCents"] == PRICE_CENTS
        minimal = ops._sale_view({"saleId": "sale-b", "saleAt": SEED_TS})
        assert minimal["lineItems"] == []
        assert minimal["priorRevisions"] == []
        assert minimal["revision"] == 0
        assert minimal["totalCents"] == 0
        assert minimal["version"] == 0

    def test_fulfillment_view_coerces_quantity(self) -> None:
        entry = {
            "fulfillmentId": "f-1",
            "quantity": Decimal("2"),
            "source": "RESERVED_KERNEL",
            "note": None,
        }
        view = ops._fulfillment_view(entry)
        assert isinstance(view["quantity"], int)
        assert view["quantity"] == 2
        assert view["fulfillmentId"] == "f-1"
        assert view["source"] == "RESERVED_KERNEL"
        assert view["note"] is None

    def test_we_owe_view_clamps_uncovered_and_totals_value(self) -> None:
        row = {
            "pk": LEDGER_PK,
            "sk": f"WE_OWE#{WE_OWE_ID}",
            "weOweId": WE_OWE_ID,
            "status": "OPEN",
            "unitPriceCentsSnapshot": Decimal(str(PRICE_CENTS)),
            "originalQty": Decimal("5"),
            "fulfilledQty": Decimal("2"),
            "cancelledQty": Decimal("0"),
            "remainingQty": Decimal("3"),
            "reservedQty": Decimal("5"),  # drifted above the remainder: clamps at zero
            "version": Decimal("1"),
            "fulfillments": [{"fulfillmentId": "f-0", "quantity": Decimal("2")}],
        }
        view = ops._we_owe_view(row)
        assert "pk" not in view and "sk" not in view
        assert view["uncoveredQty"] == 0  # max(0, 3 - 5), never negative
        assert view["totalValueCents"] == 5 * PRICE_CENTS
        assert view["fulfillments"][0]["quantity"] == 2
        assert isinstance(view["reservedQty"], int)
        assert isinstance(view["originalQty"], int)
        bare = ops._we_owe_view({"weOweId": "x", "originalQty": Decimal("2"), "unitPriceCentsSnapshot": Decimal("100")})
        assert bare["fulfillments"] == []
        assert bare["totalValueCents"] == 200
        assert bare["uncoveredQty"] == 0


class TestEventScans:
    """The event-scoped sale / obligation scans: prefix scoping, event filtering, ordering."""

    def test_event_sales_sort_by_sale_at_then_sale_id(self, dynamodb_table: Any) -> None:
        _seed_sale_row(
            "sale-b",
            LATER_TS,
            line_items=[
                {
                    "productId": PRODUCT,
                    "productNameSnapshot": "Widget",
                    "unitPriceCentsSnapshot": PRICE_CENTS,
                    "immediateQty": 1,
                    "weOweQty": 2,
                    "subtotalCents": 4500,
                }
            ],
            prior_revisions=[
                {
                    "revision": 1,
                    "totalCents": PRICE_CENTS,
                    "lineItems": [
                        {
                            "productId": PRODUCT,
                            "unitPriceCentsSnapshot": PRICE_CENTS,
                            "immediateQty": 1,
                            "weOweQty": 0,
                            "subtotalCents": PRICE_CENTS,
                        }
                    ],
                }
            ],
            revision=2,
            total_cents=4500,
        )
        _seed_sale_row("sale-a", "2026-01-10T00:00:00.000000Z")  # no lineItems / priorRevisions
        _seed_sale_row("sale-c", "2026-01-10T00:00:00.000000Z")  # same saleAt: saleId breaks the tie
        _seed_sale_row("sale-x", "2025-12-01T00:00:00.000000Z", event_id=OTHER_EVENT_ID)  # other event
        views = ops._event_sales(LEDGER_PK, EVENT_ID)
        assert [view["saleId"] for view in views] == ["sale-a", "sale-c", "sale-b"]
        for view in views:
            assert "pk" not in view and "sk" not in view
        bare = views[0]
        assert bare["lineItems"] == []
        assert bare["priorRevisions"] == []
        assert isinstance(bare["revision"], int)
        rich = views[2]
        assert rich["revision"] == 2
        assert rich["totalCents"] == 4500
        assert len(rich["lineItems"]) == 1
        assert isinstance(rich["lineItems"][0]["subtotalCents"], int)
        assert rich["lineItems"][0]["subtotalCents"] == 4500
        assert len(rich["priorRevisions"]) == 1
        assert rich["priorRevisions"][0]["revision"] == 1
        assert rich["priorRevisions"][0]["lineItems"][0]["subtotalCents"] == PRICE_CENTS

    def test_event_we_owes_filter_by_event_and_sort(self, dynamodb_table: Any) -> None:
        _seed_obligation("we-owe-2", created_at="2026-03-01T00:00:00.000000Z", remaining=5, reserved=2)
        _seed_obligation("we-owe-1", created_at="2026-01-01T00:00:00.000000Z", status="CLOSED", remaining=2, reserved=0)
        # Another event's obligation under the same partition: filtered out of the scan.
        _seed_obligation("we-owe-0", created_at="2025-12-01T00:00:00.000000Z", event_id=OTHER_EVENT_ID)
        views = ops._event_we_owes(LEDGER_PK, EVENT_ID)
        assert [view["weOweId"] for view in views] == ["we-owe-1", "we-owe-2"]
        for view in views:
            assert "pk" not in view and "sk" not in view
        assert views[0]["status"] == "CLOSED"
        assert views[0]["uncoveredQty"] == 2
        assert views[1]["uncoveredQty"] == 3  # 5 remaining - 2 reserved


class TestQueueDualBalance:
    """The dual-balance queue builder: version guard plus the two floor arcs."""

    def test_floor_conditions_track_negative_deltas(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        unit = TransactUnitOfWork()
        recorded: List[Dict[str, Any]] = []
        real_update = TransactUnitOfWork.update

        def update(
            self: TransactUnitOfWork,
            table_name: str,
            key: Dict[str, Any],
            update_expression: str,
            *,
            condition: Optional[str] = None,
            expr_names: Optional[Dict[str, Any]] = None,
            expr_values: Optional[Dict[str, Any]] = None,
        ) -> None:
            recorded.append(
                {
                    "table": table_name,
                    "key": key,
                    "expression": update_expression,
                    "condition": condition,
                    "expr_names": expr_names,
                    "expr_values": expr_values,
                }
            )
            real_update(
                self,
                table_name,
                key,
                update_expression,
                condition=condition,
                expr_names=expr_names,
                expr_values=expr_values,
            )

        monkeypatch.setattr(TransactUnitOfWork, "update", update)
        # Positive deltas: no floor clauses at all.
        ops._queue_dual_balance(unit, LEDGER_PK, PRODUCT, 3, 0, 5, LATER_TS)
        # Negative physical only: the phys floor appears.
        ops._queue_dual_balance(unit, LEDGER_PK, PRODUCT, -2, 0, 5, LATER_TS)
        # Negative sold-in-possession only: the sip floor appears.
        ops._queue_dual_balance(unit, LEDGER_PK, PRODUCT, 0, -3, 5, LATER_TS)
        # Both negative: ONE UpdateItem carrying both floors.
        ops._queue_dual_balance(unit, LEDGER_PK, PRODUCT, -2, -2, 5, LATER_TS)
        assert len(recorded) == 4
        for call in recorded:
            assert call["table"] == tables.unit_campaign_ledger.table_name
            assert call["key"] == {"pk": LEDGER_PK, "sk": f"BAL#{PRODUCT}"}
            assert call["expression"] == _BALANCE_SET
            assert call["expr_names"] == {
                "#phys": "kernelPhysicalQty",
                "#sip": "soldInPossessionQty",
                "#v": "version",
                "#updatedAt": "updatedAt",
            }
        plain = recorded[0]
        assert plain["condition"] == _VERSION_GUARD
        assert plain["expr_values"] == {
            ":zero": 0,
            ":one": 1,
            ":phys": 3,
            ":sip": 0,
            ":now": LATER_TS,
            ":expectedVersion": 5,
        }
        assert ":physFloor" not in plain["expr_values"]
        assert ":sipFloor" not in plain["expr_values"]
        phys_only = recorded[1]
        assert phys_only["condition"] == f"{_VERSION_GUARD} AND {_PHYS_FLOOR}"
        assert phys_only["expr_values"][":physFloor"] == 2
        assert ":sipFloor" not in phys_only["expr_values"]
        sip_only = recorded[2]
        assert sip_only["condition"] == f"{_VERSION_GUARD} AND {_SIP_FLOOR}"
        assert sip_only["expr_values"][":sipFloor"] == 3
        assert ":physFloor" not in sip_only["expr_values"]
        both = recorded[3]
        assert both["condition"] == f"{_VERSION_GUARD} AND {_PHYS_FLOOR} AND {_SIP_FLOOR}"
        assert both["expr_values"][":physFloor"] == 2
        assert both["expr_values"][":sipFloor"] == 2
        assert both["expr_values"][":phys"] == -2
        assert both["expr_values"][":sip"] == -2


class TestPositionAfter:
    """The post-write position projection: both `changed` arcs and the owed clamps."""

    def test_position_reflects_deltas_and_clamps_owed(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        bundle: Dict[str, Any] = {"pk": LEDGER_PK, "ucId": UC_ID, "catalogId": CATALOG_ID}
        balance: Dict[str, Any] = {
            "kernelPhysicalQty": 10,
            "soldInPossessionQty": 2,
            "version": 5,
            "updatedAt": SEED_TS,
        }
        moved = ops._position_after(bundle, PRODUCT, balance, -2, -2, 0, LATER_TS)
        assert moved["productName"] == "Widget"
        assert moved["kernelPhysicalQty"] == 8
        assert moved["soldInPossessionQty"] == 0
        assert moved["sellableKernelQty"] == 8
        assert moved["uncoveredWeOweQty"] == 0  # no obligation rows: the delta adds nothing
        assert moved["version"] == 6  # changed=True bumps the balance version
        assert moved["updatedAt"] == LATER_TS
        held = ops._position_after(bundle, PRODUCT, balance, 0, 0, 0, LATER_TS)
        assert held["kernelPhysicalQty"] == 10
        assert held["soldInPossessionQty"] == 2
        assert held["version"] == 5  # changed=False keeps the stored version
        assert held["updatedAt"] == SEED_TS  # and the stored stamp
        # No stored obligations and a negative uncovered delta: owed clamps at zero.
        clamped = ops._position_after(bundle, PRODUCT, balance, 0, 0, -3, LATER_TS)
        assert clamped["uncoveredWeOweQty"] == 0
        assert clamped["actualCouncilDemandQty"] == 0
        # A stored obligation feeds the owed sum; the delta adjusts it.
        tables.unit_campaign_ledger.put_item(
            Item={"pk": LEDGER_PK, "sk": "WE_OWE#we-owe-9", "productId": PRODUCT, "remainingQty": 4, "reservedQty": 1}
        )
        grown = ops._position_after(bundle, PRODUCT, balance, 0, 0, 1, LATER_TS)
        assert grown["uncoveredWeOweQty"] == 4  # (4 - 1) stored + 1 delta
        assert grown["actualCouncilDemandQty"] == 4


class TestStatusFilter:
    """The obligation-status filter: None, the two accepted values, and the refusal."""

    def test_accepts_none_open_and_closed_and_refuses_the_rest(self) -> None:
        assert ops._status_filter(None) is None
        assert ops._status_filter("OPEN") == "OPEN"
        assert ops._status_filter("CLOSED") == "CLOSED"
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._status_filter("BOGUS"))
        assert error.message == "status must be OPEN or CLOSED"


class TestObligationsQuery:
    """unitCampaignWeOweObligations: the unfiltered scan, both status filters, and the guards."""

    def _seed_three(self) -> None:
        _seed_unit_stack()
        _seed_obligation(
            "we-owe-2",
            created_at="2026-03-01T00:00:00.000000Z",
            remaining=5,
            reserved=2,
            fulfillments=[{"fulfillmentId": "f-0", "quantity": 2}],
        )
        _seed_obligation(
            "we-owe-1",
            created_at="2026-01-01T00:00:00.000000Z",
            status="CLOSED",
            remaining=2,
            reserved=5,  # drifted above the remainder: the view clamps it
            original=4,
            cancelled=2,
            close_reason="CANCELLED",
        )
        _seed_obligation("we-owe-0", created_at="2026-03-01T00:00:00.000000Z", remaining=3, reserved=0, original=3)

    def test_unfiltered_returns_every_status_sorted(self, dynamodb_table: Any) -> None:
        self._seed_three()
        views = ops.unit_campaign_we_owe_obligations(_obligations_args(), ADMIN_SUB)
        assert [view["weOweId"] for view in views] == ["we-owe-1", "we-owe-0", "we-owe-2"]
        closed = views[0]
        assert "pk" not in closed and "sk" not in closed
        assert closed["status"] == "CLOSED"
        assert closed["closeReason"] == "CANCELLED"
        assert closed["uncoveredQty"] == 0  # max(0, 2 - 5)
        assert closed["totalValueCents"] == 4 * PRICE_CENTS
        assert len(closed["fulfillments"]) == 0
        middle = views[1]
        assert middle["uncoveredQty"] == 3
        assert middle["totalValueCents"] == 3 * PRICE_CENTS
        assert middle["fulfillments"] == []
        last = views[2]
        assert last["uncoveredQty"] == 3  # 5 remaining - 2 reserved
        assert last["totalValueCents"] == 5 * PRICE_CENTS
        assert len(last["fulfillments"]) == 1
        assert isinstance(last["fulfillments"][0]["quantity"], int)
        assert last["fulfillments"][0]["quantity"] == 2
        assert isinstance(last["remainingQty"], int)

    def test_open_filter_returns_only_open(self, dynamodb_table: Any) -> None:
        self._seed_three()
        views = ops.unit_campaign_we_owe_obligations(_obligations_args(status="OPEN"), ADMIN_SUB)
        assert [view["weOweId"] for view in views] == ["we-owe-0", "we-owe-2"]
        assert all(view["status"] == "OPEN" for view in views)

    def test_closed_filter_returns_only_closed(self, dynamodb_table: Any) -> None:
        self._seed_three()
        views = ops.unit_campaign_we_owe_obligations(_obligations_args(status="CLOSED"), ADMIN_SUB)
        assert [view["weOweId"] for view in views] == ["we-owe-1"]
        assert views[0]["status"] == "CLOSED"

    def test_invalid_status_is_invalid_input(self, dynamodb_table: Any) -> None:
        self._seed_three()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.unit_campaign_we_owe_obligations(_obligations_args(status="BOGUS"), ADMIN_SUB),
        )
        assert error.message == "status must be OPEN or CLOSED"

    def test_unauthorized_caller_is_denied(self, dynamodb_table: Any) -> None:
        self._seed_three()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.unit_campaign_we_owe_obligations(_obligations_args(), OUTSIDER_SUB)
        )
        assert error.message == "Unit not found"  # no GRANT row for the outsider


class TestSetWeOweReservation:
    """setWeOweReservation: reserve up, release down, the no-op, and every guard."""

    def test_reserve_up_moves_stock_and_records_the_movement(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=0, version=5)  # 10 unassigned kernel units
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=0, version=1)
        recorded = _spy_unit_of_work(monkeypatch)
        result = ops.set_we_owe_reservation(_reserve_args(reservedQty=2), ADMIN_SUB)
        obligation = result["obligation"]
        assert "pk" not in obligation and "sk" not in obligation
        assert obligation["status"] == "OPEN"
        assert obligation["reservedQty"] == 2
        assert obligation["uncoveredQty"] == 3  # 5 remaining - 2 reserved
        assert obligation["remainingQty"] == 5
        assert obligation["version"] == 2
        assert obligation["totalValueCents"] == 5 * PRICE_CENTS
        assert obligation["fulfillments"] == []
        _assert_canonical_ts(obligation["updatedAt"])
        position = result["position"]
        assert position["kernelPhysicalQty"] == 10
        assert position["soldInPossessionQty"] == 2  # the reserved stock is sold-in-possession
        assert position["sellableKernelQty"] == 8
        assert position["unassignedKernelQty"] == 8
        assert position["uncoveredWeOweQty"] == 3  # 5 owed - 2 now reserved
        assert position["version"] == 6  # the balance row bumped
        _assert_canonical_ts(position["updatedAt"])
        # ONE UpdateItem on BAL# moving sold-in-possession up; no floor clauses.
        moves = [op for op in recorded if op["kind"] == "update"]
        assert len(moves) == 1
        assert moves[0]["key"] == {"pk": LEDGER_PK, "sk": f"BAL#{PRODUCT}"}
        assert moves[0]["expression"] == _BALANCE_SET
        assert moves[0]["condition"] == _VERSION_GUARD
        assert moves[0]["expr_values"][":sip"] == 2
        assert ":physFloor" not in moves[0]["expr_values"]
        assert ":sipFloor" not in moves[0]["expr_values"]
        # The stored rows moved exactly once.
        stored = _obligation_row()
        assert stored is not None
        assert stored["version"] == 2
        assert stored["reservedQty"] == 2
        assert stored["uncoveredQty"] == 3
        balance = _balance_row()
        assert balance is not None
        assert balance["soldInPossessionQty"] == 2
        assert balance["version"] == 6
        movements = _mov_rows()
        assert len(movements) == 1
        movement = movements[0]
        assert movement["movementType"] == "WE_OWE_RESERVE"
        assert _UUID_SHAPE.match(str(movement["movementId"]))  # server-minted movement id
        assert movement["productId"] == PRODUCT
        assert movement["unitCampaignId"] == UC_ID
        assert movement["showAndSellId"] == EVENT_ID
        assert movement["weOweId"] == WE_OWE_ID
        assert movement["physicalDelta"] == 0
        assert movement["soldInPossessionDelta"] == 2
        assert movement["actorAccountId"] == DB_CALLER
        assert movement["idempotencyKey"] == "reserve-1"
        assert "reason" not in movement  # a reservation carries no reason
        _assert_canonical_ts(movement["occurredAt"])
        marker = _marker("setWeOweReservation", "reserve-1")
        assert marker is not None
        assert marker["resultId"] == WE_OWE_ID
        assert isinstance(marker["resultPayload"], dict)

    def test_release_down_returns_the_stock_and_floors_the_balance(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=2, version=5)
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=2, version=1)
        result = ops.set_we_owe_reservation(_reserve_args(reservedQty=0, idempotencyKey="reserve-down"), ADMIN_SUB)
        obligation = result["obligation"]
        assert obligation["reservedQty"] == 0
        assert obligation["uncoveredQty"] == 5  # the whole remainder is uncovered again
        assert obligation["version"] == 2
        position = result["position"]
        assert position["soldInPossessionQty"] == 0
        assert position["sellableKernelQty"] == 10
        assert position["uncoveredWeOweQty"] == 5
        assert position["version"] == 6
        # The release floors the sold-in-possession balance at zero.
        balance = _balance_row()
        assert balance is not None
        assert balance["soldInPossessionQty"] == 0
        assert balance["version"] == 6
        movements = _mov_rows()
        assert len(movements) == 1
        assert movements[0]["movementType"] == "WE_OWE_RELEASE"
        assert movements[0]["soldInPossessionDelta"] == -2
        assert movements[0]["physicalDelta"] == 0
        marker = _marker("setWeOweReservation", "reserve-down")
        assert marker is not None

    def test_noop_target_skips_balance_and_movement_writes(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=2, version=5)
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=2, version=1)
        recorded = _spy_unit_of_work(monkeypatch)
        result = ops.set_we_owe_reservation(_reserve_args(reservedQty=2, idempotencyKey="reserve-noop"), ADMIN_SUB)
        # The obligation version still bumps; nothing else moves.
        assert result["obligation"]["version"] == 2
        assert result["obligation"]["reservedQty"] == 2
        assert result["obligation"]["uncoveredQty"] == 3
        position = result["position"]
        assert position["version"] == 5  # changed=False: the balance version stands
        assert position["updatedAt"] == SEED_TS  # and so does its stamp
        assert position["soldInPossessionQty"] == 2
        assert position["uncoveredWeOweQty"] == 3
        assert not [op for op in recorded if op["kind"] == "update"]  # no balance write at all
        puts = [op for op in recorded if op["kind"] == "put"]
        assert len(puts) == 2  # the obligation rewrite + the idempotency marker
        balance = _balance_row()
        assert balance is not None
        assert balance["soldInPossessionQty"] == 2
        assert balance["version"] == 5
        assert balance["updatedAt"] == SEED_TS
        assert _mov_rows() == []  # no movement for a no-op
        stored = _obligation_row()
        assert stored is not None
        assert stored["version"] == 2
        marker = _marker("setWeOweReservation", "reserve-noop")
        assert marker is not None

    def test_insufficient_unassigned_kernel_stock_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_balance(kernel=3, sold=0, version=5)  # only 3 unassigned units
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=0, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.set_we_owe_reservation(_reserve_args(reservedQty=5), ADMIN_SUB)
        )
        assert error.message == "Insufficient unassigned kernel stock to reserve for We Owe"
        stored = _obligation_row()
        assert stored is not None
        assert stored["version"] == 1  # nothing moved
        assert stored["reservedQty"] == 0
        assert _mov_rows() == []

    def test_stale_expected_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=0, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.set_we_owe_reservation(_reserve_args(expectedVersion=0), ADMIN_SUB)
        )
        assert error.message == "We Owe obligation version changed; re-read and retry"
        assert _mov_rows() == []

    def test_missing_lookup_pointer_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_obligation(remaining=5, reserved=0, version=1)  # the obligation exists, the pointer does not
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.set_we_owe_reservation(_reserve_args(), ADMIN_SUB))
        assert error.message == "We Owe obligation not found"

    def test_missing_obligation_row_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_pointer()  # the pointer exists, the obligation row does not
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.set_we_owe_reservation(_reserve_args(), ADMIN_SUB))
        assert error.message == "We Owe obligation not found"

    def test_closed_obligation_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_balance(kernel=10, sold=2, version=5)
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=2, version=1, status="CLOSED", close_reason="CANCELLED")
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.set_we_owe_reservation(_reserve_args(), ADMIN_SUB))
        assert error.message == "Only an OPEN We Owe obligation can be modified"
        stored = _obligation_row()
        assert stored is not None
        assert stored["version"] == 1
        assert _mov_rows() == []

    def test_idempotency_replay_returns_the_stored_payload(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=0, version=1)
        args = _reserve_args(reservedQty=2, idempotencyKey="reserve-replay")
        first = ops.set_we_owe_reservation(args, ADMIN_SUB)
        # The replay runs with the now-stale expectedVersion and still answers from the marker.
        second = ops.set_we_owe_reservation(args, ADMIN_SUB)
        assert second == first
        stored = _obligation_row()
        assert stored is not None
        assert stored["version"] == 2  # applied exactly once
        assert stored["reservedQty"] == 2
        balance = _balance_row()
        assert balance is not None
        assert balance["version"] == 6
        assert len(_mov_rows()) == 1

    def test_reserve_reads_balance_before_demand_sums_and_guards_with_same_version(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=0, version=7)
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=0, version=1)
        order: List[str] = []
        real_read = ops.ledger._read_balance
        real_sums = ops.ledger._demand_sums

        def tracked_read(pk: str, pid: str) -> Any:
            order.append("read_balance")
            return real_read(pk, pid)

        def tracked_sums(bundle: Any) -> Any:
            order.append("demand_sums")
            return real_sums(bundle)

        monkeypatch.setattr(ops.ledger, "_read_balance", tracked_read)
        monkeypatch.setattr(ops.ledger, "_demand_sums", tracked_sums)
        recorded = _spy_unit_of_work(monkeypatch)
        ops.set_we_owe_reservation(_reserve_args(reservedQty=2, idempotencyKey="reserve-occ"), ADMIN_SUB)
        assert order[0] == "read_balance"
        assert order[1] == "demand_sums"
        assert order.count("read_balance") == 1
        moves = [op for op in recorded if op["kind"] == "update"]
        assert len(moves) == 1
        assert moves[0]["expr_values"][":expectedVersion"] == 7


class TestFulfillWeOwe:
    """fulfillWeOwe: the two sources, the close arc, the refusal guards, and the replay."""

    def test_reserved_kernel_partial_fulfillment_decrements_both_balances(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=2, version=5)
        _seed_pointer()
        _seed_obligation(
            remaining=5,
            reserved=2,
            fulfilled=1,
            version=1,
            fulfillments=[{"fulfillmentId": "f-0", "quantity": 1}],
        )
        recorded = _spy_unit_of_work(monkeypatch)
        result = ops.fulfill_we_owe(_fulfill_args(quantity=2, idempotencyKey="fulfill-part"), ADMIN_SUB)
        obligation = result["obligation"]
        assert obligation["status"] == "OPEN"  # 3 units still owed: not closed
        assert obligation["closeReason"] is None
        assert obligation["fulfilledQty"] == 3
        assert obligation["remainingQty"] == 3
        assert obligation["reservedQty"] == 0  # the draw consumed the reserve
        assert obligation["uncoveredQty"] == 3
        assert obligation["version"] == 2
        assert len(obligation["fulfillments"]) == 2  # the stored entry plus the new one
        assert obligation["fulfillments"][1]["quantity"] == 2  # this call delivered 2 (3 fulfilled - 1 before)
        assert obligation["fulfillments"][1]["source"] == "RESERVED_KERNEL"
        assert obligation["fulfillments"][1]["note"] is None
        position = result["position"]
        assert position["kernelPhysicalQty"] == 8  # 10 - 2: the goods left the shelf
        assert position["soldInPossessionQty"] == 0  # 2 - 2: the commitment is spent
        assert position["sellableKernelQty"] == 8
        assert position["uncoveredWeOweQty"] == 3
        assert position["version"] == 6
        # ONE UpdateItem on BAL# decrements BOTH attributes under both floors.
        moves = [op for op in recorded if op["kind"] == "update"]
        assert len(moves) == 1
        assert moves[0]["key"] == {"pk": LEDGER_PK, "sk": f"BAL#{PRODUCT}"}
        assert moves[0]["expression"] == _BALANCE_SET
        assert moves[0]["condition"] == f"{_VERSION_GUARD} AND {_PHYS_FLOOR} AND {_SIP_FLOOR}"
        assert moves[0]["expr_values"][":phys"] == -2
        assert moves[0]["expr_values"][":sip"] == -2
        assert moves[0]["expr_values"][":physFloor"] == 2
        assert moves[0]["expr_values"][":sipFloor"] == 2
        assert moves[0]["expr_values"][":expectedVersion"] == 5
        # The stored rows moved exactly once.
        stored = _obligation_row()
        assert stored is not None
        assert stored["status"] == "OPEN"
        assert stored["fulfilledQty"] == 3
        assert stored["remainingQty"] == 3
        assert stored["reservedQty"] == 0
        assert stored["version"] == 2
        assert len(stored["fulfillments"]) == 2
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 8
        assert balance["soldInPossessionQty"] == 0
        assert balance["version"] == 6
        movements = _mov_rows()
        assert len(movements) == 1
        movement = movements[0]
        assert movement["movementType"] == "WE_OWE_FULFILL"
        assert movement["physicalDelta"] == -2
        assert movement["soldInPossessionDelta"] == -2
        assert _UUID_SHAPE.match(str(movement["movementId"]))
        assert obligation["fulfillments"][1]["movementId"] == movement["movementId"]
        assert obligation["fulfillments"][1]["fulfillmentId"] == movement["movementId"]
        assert "reason" not in movement  # no note: the tag is dropped, not null-filled
        marker = _marker("fulfillWeOwe", "fulfill-part")
        assert marker is not None
        assert marker["resultId"] == WE_OWE_ID

    def test_reserved_kernel_full_fulfillment_closes_the_obligation(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=2, version=5)
        _seed_pointer()
        _seed_obligation(remaining=2, reserved=2, fulfilled=3, original=5, version=1)
        result = ops.fulfill_we_owe(_fulfill_args(quantity=2, idempotencyKey="fulfill-close"), ADMIN_SUB)
        obligation = result["obligation"]
        assert obligation["status"] == "CLOSED"
        assert obligation["closeReason"] == "FULFILLED"
        assert obligation["fulfilledQty"] == 5
        assert obligation["remainingQty"] == 0
        assert obligation["reservedQty"] == 0
        assert obligation["uncoveredQty"] == 0
        assert obligation["version"] == 2
        assert len(obligation["fulfillments"]) == 1  # first fulfillment: the list was empty
        position = result["position"]
        assert position["kernelPhysicalQty"] == 8
        assert position["soldInPossessionQty"] == 0
        assert position["uncoveredWeOweQty"] == 0  # nothing left owed
        assert position["actualCouncilDemandQty"] == 0
        stored = _obligation_row()
        assert stored is not None
        assert stored["status"] == "CLOSED"
        assert stored["closeReason"] == "FULFILLED"
        assert len(_mov_rows()) == 1
        assert _mov_rows()[0]["movementType"] == "WE_OWE_FULFILL"

    def test_council_direct_fulfillment_with_a_note_leaves_the_balance_untouched(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=0, fulfilled=0, version=1)
        recorded = _spy_unit_of_work(monkeypatch)
        result = ops.fulfill_we_owe(
            _fulfill_args(
                quantity=2,
                source="COUNCIL_DIRECT",
                note="Brought from Council directly",
                idempotencyKey="fulfill-council",
            ),
            ADMIN_SUB,
        )
        obligation = result["obligation"]
        assert obligation["status"] == "OPEN"
        assert obligation["fulfilledQty"] == 2
        assert obligation["remainingQty"] == 3
        assert obligation["reservedQty"] == 0
        assert obligation["uncoveredQty"] == 3
        assert obligation["version"] == 2
        assert obligation["fulfillments"][0]["note"] == "Brought from Council directly"
        position = result["position"]
        assert position["kernelPhysicalQty"] == 10  # Council stock: the unit shelf did not move
        assert position["soldInPossessionQty"] == 0
        assert position["uncoveredWeOweQty"] == 3  # 5 owed - 2 fulfilled
        assert position["version"] == 5  # changed=False: no balance write happened
        assert position["updatedAt"] == SEED_TS
        # ZERO balance writes: the movement alone carries the fulfillment.
        assert not [op for op in recorded if op["kind"] == "update"]
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 10
        assert balance["soldInPossessionQty"] == 0
        assert balance["version"] == 5
        assert balance["updatedAt"] == SEED_TS
        movements = _mov_rows()
        assert len(movements) == 1
        movement = movements[0]
        assert movement["movementType"] == "WE_OWE_FULFILL"
        assert movement["physicalDelta"] == 0
        assert movement["soldInPossessionDelta"] == 0
        assert movement["reason"] == "Brought from Council directly"
        assert obligation["fulfillments"][0]["movementId"] == movement["movementId"]

    def test_council_direct_without_a_note_falls_back_to_the_canned_reason(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=0, fulfilled=0, version=1)
        result = ops.fulfill_we_owe(
            _fulfill_args(quantity=1, source="COUNCIL_DIRECT", idempotencyKey="fulfill-council-bare"), ADMIN_SUB
        )
        assert result["obligation"]["fulfilledQty"] == 1
        assert result["obligation"]["fulfillments"][0]["note"] is None
        movements = _mov_rows()
        assert len(movements) == 1
        assert movements[0]["reason"] == "Council direct fulfillment"
        assert movements[0]["physicalDelta"] == 0
        assert movements[0]["soldInPossessionDelta"] == 0

    def test_council_direct_beyond_the_uncovered_quantity_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=2, version=1)  # only 3 uncovered
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.fulfill_we_owe(
                _fulfill_args(quantity=4, source="COUNCIL_DIRECT", idempotencyKey="fulfill-council-over"), ADMIN_SUB
            ),
        )
        assert error.message == "Release reserved stock before fulfilling that quantity from Council Direct"
        stored = _obligation_row()
        assert stored is not None
        assert stored["version"] == 1  # nothing moved
        assert stored["fulfilledQty"] == 0
        assert _mov_rows() == []

    def test_reserved_kernel_beyond_the_reserved_quantity_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=2, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.fulfill_we_owe(_fulfill_args(quantity=3, idempotencyKey="fulfill-over"), ADMIN_SUB),
        )
        assert error.message == "Fulfillment quantity exceeds the obligation's reserved kernel stock"
        stored = _obligation_row()
        assert stored is not None
        assert stored["version"] == 1
        assert _mov_rows() == []

    def test_stale_expected_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=2, version=5)
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=2, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.fulfill_we_owe(_fulfill_args(expectedVersion=0), ADMIN_SUB)
        )
        assert error.message == "We Owe obligation version changed; re-read and retry"
        assert _mov_rows() == []

    def test_closed_obligation_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=2, version=5)
        _seed_pointer()
        _seed_obligation(remaining=5, reserved=2, version=1, status="CLOSED", close_reason="FULFILLED")
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops.fulfill_we_owe(_fulfill_args(), ADMIN_SUB))
        assert error.message == "Only an OPEN We Owe obligation can be modified"
        assert _mov_rows() == []

    def test_missing_lookup_pointer_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.fulfill_we_owe(_fulfill_args(), ADMIN_SUB))
        assert error.message == "We Owe obligation not found"

    def test_missing_obligation_row_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_pointer()
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops.fulfill_we_owe(_fulfill_args(), ADMIN_SUB))
        assert error.message == "We Owe obligation not found"

    def test_idempotency_replay_returns_the_stored_payload(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog(products=[{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}])
        _seed_balance(kernel=10, sold=2, version=5)
        _seed_pointer()
        _seed_obligation(
            remaining=5, reserved=2, fulfilled=1, version=1, fulfillments=[{"fulfillmentId": "f-0", "quantity": 1}]
        )
        args = _fulfill_args(quantity=2, idempotencyKey="fulfill-replay")
        first = ops.fulfill_we_owe(args, ADMIN_SUB)
        # The replay runs with the now-stale expectedVersion and still answers from the marker.
        second = ops.fulfill_we_owe(args, ADMIN_SUB)
        assert second == first
        stored = _obligation_row()
        assert stored is not None
        assert stored["version"] == 2  # applied exactly once
        assert stored["fulfilledQty"] == 3
        assert len(stored["fulfillments"]) == 2
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 8
        assert balance["version"] == 6
        assert len(_mov_rows()) == 1
