"""Unit tests for the inventory-operations router and its ledger primitives (Show & Sell slice 3D).

The router serves three reads -- the campaign snapshot, the movement history,
and the PII-redacted order list -- plus nine replay-guarded mutations over
the unit-campaign ledger (the two atomic batch mutations live in
``inventory_batch_ops`` and are dispatched from here). These tests ride moto's
in-memory DynamoDB through the conftest ``dynamodb_table`` fixture (the same
plain-client transaction path the order/unit-operation suites use) and drive
every branch of ``inventory_operations``, ``inventory_batch_ops``, and
``inventory_ledger_ops``: the date-window, filter, and pagination arcs of the
movement history, the order-list cursor, the optimistic-lock and idempotency
guards of every mutation, the batch atomicity arcs, and the pure ledger folds
and queue builders.
"""

import re
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

from src.handlers import inventory_batch_ops as batch_ops
from src.handlers import inventory_ledger_ops as ledger
from src.handlers import inventory_operations as ops
from src.storage import uow
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UNIT = "unit-1"
SUB = "caller-sub-1"
DB_CALLER = f"ACCOUNT#{SUB}"
PROFILE_ID = "PROFILE#p1"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
CATALOG_ID = "CATALOG#cat-1"
PRODUCT = "PROD#widget-1"
OTHER_PRODUCT = "PROD#widget-2"
GHOST_PRODUCT = "PROD#ghost-1"
UC_ID = "UC#unit-1#row-1"
UC_SK = "UC#row-1"
# ledger_pk() keeps the UC#-prefixed spelling as-is, so the ledger partition
# key of this campaign is the campaign id itself.
LEDGER_PK = UC_ID
JAN10 = "2026-01-10T00:00:00.000000Z"
JAN20 = "2026-01-20T00:00:00.000000Z"
JAN25 = "2026-01-25T00:00:00.000000Z"
JAN30 = "2026-01-30T00:00:00.000000Z"
_SEED_TS = "2026-01-01T00:00:00.000000Z"
_CANONICAL_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")

# The router unwraps a mutation's payload from ``arguments["input"]``; these
# three query fields take their arguments at the top level instead.
_QUERY_FIELDS = frozenset({"unitCampaignInventory", "inventoryMovements", "unitScoutCampaignOrders"})


def _event(field: str, arguments: Optional[Dict[str, Any]] = None, sub: str = SUB) -> Dict[str, Any]:
    """A minimal AppSync event for one inventory field, wrapped the way the router expects."""
    raw = arguments if arguments is not None else {}
    payload: Dict[str, Any] = raw if field in _QUERY_FIELDS else {"input": raw}
    return {"arguments": payload, "identity": {"sub": sub}, "info": {"fieldName": field}}


def _call(field: str, arguments: Optional[Dict[str, Any]] = None, sub: str = SUB) -> Any:
    """Dispatch one field through the decorated router handler."""
    return ops.lambda_handler(_event(field, arguments, sub), None)


def _expect_app_error(code: str, call: Callable[[], Any]) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == code
    return raised.value


def _expect_error(code: str, result: Any) -> str:
    """Assert a structured error payload and return its message."""
    assert isinstance(result, dict)
    assert result["__isError"] is True
    assert result["errorCode"] == code
    return str(result["message"])


def _assert_canonical_ts(ts: Any) -> None:
    """The ledger stamps canonical UTC instants; assert the shape, not the value."""
    assert isinstance(ts, str)
    assert _CANONICAL_TS.match(ts), f"not a canonical UTC instant: {ts!r}"


def _seed_metadata(*, basis: Optional[str] = "PHYSICAL_STOCK") -> None:
    """Seed the unit's METADATA row (the admin gate and the snapshot's need basis)."""
    item: Dict[str, Any] = {"pk": f"UNIT#{UNIT}", "sk": "METADATA", "unitType": "Pack", "adminCount": 1}
    if basis is not None:
        item["councilNeedBasis"] = basis
    tables.units.put_item(Item=item)


def _seed_grant() -> None:
    """Seed the caller's admin GRANT row."""
    tables.units.put_item(
        Item={"pk": f"UNIT#{UNIT}", "sk": f"GRANT#{DB_CALLER}", "accountId": DB_CALLER, "unitId": UNIT, "role": "ADMIN"}
    )


def _seed_uc_row() -> None:
    """Seed the unit-campaign row the ledger context loads."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": UC_SK,
            "unitCampaignId": UC_ID,
            "unitId": UNIT,
            "catalogId": CATALOG_ID,
            "isActive": True,
            "version": 1,
        }
    )


def _seed_catalog(*, products: Optional[List[Dict[str, Any]]] = None) -> None:
    """Seed the campaign's catalog row; products may be omitted entirely."""
    item: Dict[str, Any] = {"catalogId": CATALOG_ID}
    if products is not None:
        item["products"] = products
    tables.catalogs.put_item(Item=item)


def _default_products() -> List[Dict[str, Any]]:
    """The two-product catalog every full stack sells from."""
    return [
        {"productId": PRODUCT, "productName": "Widget", "priceCents": 1500},
        {"productId": OTHER_PRODUCT, "productName": "Gadget", "priceCents": 2500},
    ]


def _seed_member(*, status: str = "ACTIVE", campaign_id: str = CAMPAIGN_ID) -> None:
    """Seed the scout's membership row under the unit campaign."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
            "profileId": PROFILE_ID,
            "campaignId": campaign_id,
            "status": status,
        }
    )


def _seed_profile(*, seller_name: Any = "Sam Seller", profile_id: str = PROFILE_ID) -> None:
    """Seed a profiles row for the seller-name lookups."""
    item: Dict[str, Any] = {"ownerAccountId": DB_CALLER, "profileId": profile_id}
    if seller_name is not None:
        item["sellerName"] = seller_name
    tables.profiles.put_item(Item=item)


def _seed_full_stack() -> None:
    """Seed everything the ledger context resolves: unit, grant, campaign, catalog, profile."""
    _seed_metadata()
    _seed_grant()
    _seed_uc_row()
    _seed_catalog(products=_default_products())
    _seed_profile()


def _seed_balance(
    *, kernel: int = 0, sold: int = 0, council: int = 0, version: int = 0, product_id: str = PRODUCT
) -> None:
    """Seed the product's balance row in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{product_id}",
            "productId": product_id,
            "kernelPhysicalQty": kernel,
            "soldInPossessionQty": sold,
            "councilOnOrderQty": council,
            "version": version,
            "updatedAt": _SEED_TS,
        }
    )


def _seed_custody(*, qty: int = 2, version: int = 1, product_id: str = PRODUCT, profile_id: str = PROFILE_ID) -> None:
    """Seed a scout custody row in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"CUSTODY#{profile_id}#{product_id}",
            "productId": product_id,
            "profileId": profile_id,
            "campaignId": CAMPAIGN_ID,
            "withScoutQty": qty,
            "version": version,
            "updatedAt": _SEED_TS,
        }
    )


def _seed_alloc(*, product_id: str = PRODUCT, remaining: int = 3) -> None:
    """Seed an open assignment row (ALLOC#) in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={"pk": LEDGER_PK, "sk": f"ALLOC#{product_id}", "productId": product_id, "remainingQty": remaining}
    )


def _seed_movement(
    occurred_at: str,
    movement_id: str = "m1",
    movement_type: str = "RECEIPT",
    product_id: str = PRODUCT,
    profile_id: Optional[str] = None,
    *,
    sk: Optional[str] = None,
) -> None:
    """Seed one movement row; ``sk`` overrides the default MOV#<ts>#<id> sort key."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": sk or f"MOV#{occurred_at}#{movement_id}",
        "movementId": movement_id,
        "unitCampaignId": UC_ID,
        "productId": product_id,
        "movementType": movement_type,
        "occurredAt": occurred_at,
        "actorAccountId": DB_CALLER,
        "idempotencyKey": f"idem-{movement_id}",
        "physicalDelta": 1,
        "soldInPossessionDelta": 0,
        "councilOnOrderDelta": 0,
        "custodyDelta": 0,
    }
    if profile_id is not None:
        item["profileId"] = profile_id
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_order(
    order_id: str, *, sort_key: str, campaign_id: str = CAMPAIGN_ID, profile_id: str = PROFILE_ID, pii: bool = False
) -> None:
    """Seed one orders row keyed for the unit-campaign GSI; ``pii`` adds the buyer fields."""
    item: Dict[str, Any] = {
        "campaignId": campaign_id,
        "orderId": order_id,
        "unitCampaignId": UC_ID,
        "unitId": UNIT,
        "profileId": profile_id,
        "orderDate": "2026-01-15T10:00:00+00:00",
        "orderSortKey": sort_key,
        "lineItems": [{"productId": PRODUCT, "quantity": 2, "fulfilledQuantity": 0, "lineItemId": "l1"}],
        "fulfillments": [],
    }
    if pii:
        item.update(
            {
                "customerName": "Jane Buyer",
                "customerPhone": "+15551234567",
                "customerAddress": {"street": "12 Main St", "city": "Springfield"},
                "email": "jane@example.com",
                "notes": "Gift wrap",
                "paymentMethod": "Visa",
                "totalAmountCents": 3000,
            }
        )
    tables.orders.put_item(Item=item)


def _ledger_row(sk: str) -> Optional[Dict[str, Any]]:
    """Read one base-table ledger row; None when missing."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(Key={"pk": LEDGER_PK, "sk": sk}).get("Item")
    return item


def _idem_marker(operation: str, idem_key: str) -> Optional[Dict[str, Any]]:
    """Read the caller's idempotency marker row (scope is the idempotency key)."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": f"IDEM#{DB_CALLER}#{operation}#{idem_key}", "sk": "IDEM"}
    ).get("Item")
    return item


def _movement_rows() -> List[Dict[str, Any]]:
    """Every MOV# row in the campaign's ledger partition."""
    return tables.unit_campaign_ledger.query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
        ExpressionAttributeValues={":pk": LEDGER_PK, ":p": "MOV#"},
    ).get("Items", [])


def _receipt_input(*, quantity: int, key: str, reason: Optional[str] = None) -> Dict[str, Any]:
    """A recordInventoryReceipt payload with the given overrides applied."""
    args: Dict[str, Any] = {"unitCampaignId": UC_ID, "productId": PRODUCT, "quantity": quantity, "idempotencyKey": key}
    if reason is not None:
        args["reason"] = reason
    return args


def _adjust_input(
    *, delta: int, key: str, reason: Optional[str] = "count correction", expected: Optional[int] = None
) -> Dict[str, Any]:
    """An adjustInventory payload with the given overrides applied."""
    args: Dict[str, Any] = {
        "unitCampaignId": UC_ID,
        "productId": PRODUCT,
        "quantityDelta": delta,
        "idempotencyKey": key,
    }
    if reason is not None:
        args["reason"] = reason
    if expected is not None:
        args["expectedVersion"] = expected
    return args


def _council_input(
    *, delta: int, key: str, reason: Optional[str] = None, expected: Optional[int] = None
) -> Dict[str, Any]:
    """An adjustCouncilOnOrder payload with the given overrides applied."""
    args: Dict[str, Any] = {
        "unitCampaignId": UC_ID,
        "productId": PRODUCT,
        "quantityDelta": delta,
        "idempotencyKey": key,
    }
    if reason is not None:
        args["reason"] = reason
    if expected is not None:
        args["expectedVersion"] = expected
    return args


def _issue_input(
    *, quantity: int = 3, key: str = "issue-1", reason: Optional[str] = None, product_id: str = PRODUCT
) -> Dict[str, Any]:
    """An issueStockToScout payload with the given overrides applied."""
    args: Dict[str, Any] = {
        "unitCampaignId": UC_ID,
        "profileId": "p1",
        "campaignId": "camp-1",
        "productId": product_id,
        "quantity": quantity,
        "idempotencyKey": key,
    }
    if reason is not None:
        args["reason"] = reason
    return args


def _receipts_input(*, items: List[Dict[str, Any]], key: str, reason: Optional[str] = None) -> Dict[str, Any]:
    """A recordInventoryReceipts batch payload with the given overrides applied."""
    args: Dict[str, Any] = {"unitCampaignId": UC_ID, "items": items, "idempotencyKey": key}
    if reason is not None:
        args["reason"] = reason
    return args


def _batch_issue_input(*, items: List[Dict[str, Any]], key: str, reason: Optional[str] = None) -> Dict[str, Any]:
    """An issueStockBatchToScout batch payload with the given overrides applied."""
    args: Dict[str, Any] = {
        "unitCampaignId": UC_ID,
        "profileId": "p1",
        "campaignId": "camp-1",
        "items": items,
        "idempotencyKey": key,
    }
    if reason is not None:
        args["reason"] = reason
    return args


def _patch_query_pages(
    monkeypatch: pytest.MonkeyPatch, pages: List[Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]]
) -> List[Dict[str, Any]]:
    """Serve canned ``_query_page`` pages in order; returns the query kwargs each call saw."""
    seen: List[Dict[str, Any]] = []
    queue = list(pages)

    def fake(table: Any, kwargs: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        items, key = queue.pop(0)
        seen.append(kwargs)
        return items, key

    monkeypatch.setattr(ledger, "_query_page", fake)
    return seen


class TestLedgerPureHelpers:
    """The pure ledger helpers: int coercion, the non-negative guard, and the folds."""

    def test_int_of_variants(self) -> None:
        assert ledger._int_of(True) == 0  # bool is not a quantity
        assert ledger._int_of(False) == 0
        assert ledger._int_of(7) == 7
        assert ledger._int_of(Decimal("7")) == 7
        assert ledger._int_of("7") == 0
        assert ledger._int_of(None) == 0
        assert ledger._int_of(3.5) == 0

    def test_require_non_neg_int(self) -> None:
        assert ledger._require_non_neg_int(0, "count") == 0
        assert ledger._require_non_neg_int(5, "count") == 5
        for raw in (True, -1, "5", 2.5, None):
            error = _expect_app_error(
                ErrorCode.INVALID_INPUT, lambda raw=raw: ledger._require_non_neg_int(raw, "count")
            )
            assert error.message == "count must be a non-negative integer"

    def test_clean_optional_variants(self) -> None:
        assert ledger._clean_optional({}, "field") is None
        assert ledger._clean_optional({"field": 42}, "field") is None
        assert ledger._clean_optional({"field": "   "}, "field") is None
        assert ledger._clean_optional({"field": None}, "field") is None
        assert ledger._clean_optional({"field": "  a  "}, "field") == "a"

    def test_fold_qty_product_attr_then_sk_suffix_then_skip(self) -> None:
        rows = [
            {"productId": PRODUCT, "remainingQty": 2},  # productId attribute path
            {"sk": f"ALLOC#{PRODUCT}", "remainingQty": 3},  # no attribute -> sk suffix
            {"productId": "", "sk": "ALLOC#", "remainingQty": 9},  # both empty -> skipped
            {"productId": OTHER_PRODUCT},  # quantity attribute missing -> 0
        ]
        totals = ledger._fold_qty(rows, "remainingQty", "ALLOC#")
        assert totals == {PRODUCT: 5, OTHER_PRODUCT: 0}

    def test_fold_qty_owed_subtracts_reserved(self) -> None:
        # (a) A WE_OWE row with reserved stock contributes only the uncovered remainder.
        rows = [{"sk": f"WE_OWE#{PRODUCT}", "remainingQty": 2, "reservedQty": 1}]
        assert ledger._fold_qty(rows, "remainingQty", "WE_OWE#", subtract="reservedQty") == {PRODUCT: 1}

    def test_fold_qty_owed_without_reserved_is_full_remaining(self) -> None:
        # (b) With no reservedQty attribute the full remainingQty counts as uncovered we-owe.
        rows = [{"productId": PRODUCT, "remainingQty": 2}]
        assert ledger._fold_qty(rows, "remainingQty", "WE_OWE#", subtract="reservedQty") == {PRODUCT: 2}

    def test_fold_qty_owed_reserved_over_remaining_clamps_to_zero(self) -> None:
        # (c) reservedQty beyond remainingQty must never drive the contribution negative.
        rows = [{"productId": PRODUCT, "remainingQty": 1, "reservedQty": 4}]
        assert ledger._fold_qty(rows, "remainingQty", "WE_OWE#", subtract="reservedQty") == {PRODUCT: 0}

    def test_fold_line_gaps_skips_empty_and_clamps(self) -> None:
        rows = [
            {"lineItems": [{"productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 1}]},  # gap 2
            {"lineItems": [{"productId": "", "quantity": 5}]},  # empty productId -> skipped
            {},  # no lineItems attribute at all
            {"lineItems": [{"productId": OTHER_PRODUCT, "quantity": 1, "fulfilledQuantity": 4}]},  # gap clamps at 0
            {"lineItems": [{"productId": PRODUCT, "quantity": 2}]},  # fulfilledQuantity missing -> 0
        ]
        totals: Dict[str, int] = {}
        ledger._fold_line_gaps(rows, totals)
        assert totals == {PRODUCT: 4, OTHER_PRODUCT: 0}

    def test_movement_row_filters_none_tags_and_maps_deltas(self) -> None:
        ctx: Dict[str, Any] = {"pk": LEDGER_PK, "ucId": UC_ID}
        row = ledger._movement_row(
            ctx, "mid-1", "RECEIPT", PRODUCT, (5, 0, 0, 0), JAN10, DB_CALLER, "idem-1", reason=None
        )
        assert row["sk"] == f"MOV#{JAN10}#mid-1"
        assert row["movementType"] == "RECEIPT"
        assert row["physicalDelta"] == 5
        assert row["custodyDelta"] == 0
        assert "reason" not in row  # a None tag never rides the row
        tagged = ledger._movement_row(
            ctx,
            "mid-2",
            "SCOUT_ISSUE",
            PRODUCT,
            (-3, 0, 0, 3),
            JAN20,
            DB_CALLER,
            "idem-2",
            profileId=PROFILE_ID,
            reason="why",
        )
        assert tagged["profileId"] == PROFILE_ID
        assert tagged["reason"] == "why"
        assert tagged["soldInPossessionDelta"] == 0
        assert tagged["councilOnOrderDelta"] == 0

    def test_ledger_condition_arc_variants(self) -> None:
        names: Dict[str, Any] = {}
        vals: Dict[str, Any] = {}
        assert ledger._ledger_condition("#attr", 5, 0, None, names, vals) is None  # no parts at all
        assert vals == {}
        condition = ledger._ledger_condition("withScoutQty", -3, 2, None, names, vals)
        assert condition == "withScoutQty >= :floor"
        assert vals[":floor"] == 5  # min_after (2) plus the absolute drop (3)
        condition = ledger._ledger_condition("#attr", 2, 0, 0, names, vals)
        assert condition == "(attribute_not_exists(#v) OR #v = :expectedVersion)"
        assert names["#v"] == "version"
        assert vals[":expectedVersion"] == 0
        condition = ledger._ledger_condition("#attr", 2, 0, 3, names, vals)
        assert condition == "#v = :expectedVersion"
        assert vals[":expectedVersion"] == 3
        condition = ledger._ledger_condition("withScoutQty", -1, 0, 4, names, vals)
        assert condition == "withScoutQty >= :floor AND #v = :expectedVersion"


class TestLedgerQueueBuilders:
    """The queue builders: custody floors/version guards and the order fulfillment write."""

    def _queued_update(self, build: Callable[[Any], None]) -> Dict[str, Any]:
        """Queue one write through a fresh unit and return the queued Update operation."""
        unit = uow.TransactUnitOfWork()
        build(unit)
        return unit._items[0]["Update"]

    def _custody_write(self, unit: Any, delta: int, expected: Optional[int]) -> None:
        """Queue one custody write with the standard pair/product arguments."""
        ledger._queue_custody(unit, LEDGER_PK, (PROFILE_ID, CAMPAIGN_ID), PRODUCT, delta, expected, JAN10)

    def _order_write(self, unit: Any, expected: int) -> None:
        """Queue one order fulfillment write with the standard line/record arguments."""
        ledger._queue_order_update(
            unit,
            {"campaignId": CAMPAIGN_ID, "orderId": "ORDER#camp-1#o1"},
            [{"productId": PRODUCT, "quantity": 1}],
            [{"fulfillmentId": "f1"}],
            expected,
        )

    def test_queue_custody_negative_delta_floors(self) -> None:
        operation = self._queued_update(lambda unit: self._custody_write(unit, -3, None))
        assert operation["UpdateExpression"] == ledger._CUSTODY_SET
        assert operation["ConditionExpression"] == "withScoutQty >= :floor"
        assert operation["ExpressionAttributeValues"][":floor"] == {"N": "3"}
        assert operation["ExpressionAttributeValues"][":profileId"] == {"S": PROFILE_ID}
        assert operation["ExpressionAttributeValues"][":campaignId"] == {"S": CAMPAIGN_ID}
        assert operation["ExpressionAttributeValues"][":productId"] == {"S": PRODUCT}
        assert operation["Key"] == {"pk": {"S": LEDGER_PK}, "sk": {"S": f"CUSTODY#{PROFILE_ID}#{PRODUCT}"}}

    def test_queue_custody_expected_zero_and_positive(self) -> None:
        zero = self._queued_update(lambda unit: self._custody_write(unit, 2, 0))
        assert zero["ConditionExpression"] == "(attribute_not_exists(#v) OR #v = :expectedVersion)"
        assert zero["ExpressionAttributeValues"][":expectedVersion"] == {"N": "0"}
        positive = self._queued_update(lambda unit: self._custody_write(unit, 2, 4))
        assert positive["ConditionExpression"] == "#v = :expectedVersion"
        assert positive["ExpressionAttributeValues"][":expectedVersion"] == {"N": "4"}

    def test_queue_custody_negative_delta_with_version_guard(self) -> None:
        both = self._queued_update(lambda unit: self._custody_write(unit, -1, 2))
        assert both["ConditionExpression"] == "withScoutQty >= :floor AND #v = :expectedVersion"

    def test_queue_order_update_expected_zero_is_legacy_friendly(self) -> None:
        operation = self._queued_update(lambda unit: self._order_write(unit, 0))
        assert operation["UpdateExpression"] == ledger._ORDER_FULFILL_SET
        assert operation["ConditionExpression"] == "(attribute_not_exists(#v) OR #v = :expectedVersion)"
        assert operation["ExpressionAttributeNames"]["#v"] == "fulfillmentVersion"
        assert operation["ExpressionAttributeNames"]["#li"] == "lineItems"
        assert operation["ExpressionAttributeNames"]["#fu"] == "fulfillments"
        assert operation["ExpressionAttributeValues"][":expectedVersion"] == {"N": "0"}
        assert operation["ExpressionAttributeValues"][":li"] == {
            "L": [{"M": {"productId": {"S": PRODUCT}, "quantity": {"N": "1"}}}]
        }
        _assert_canonical_ts(operation["ExpressionAttributeValues"][":now"]["S"])

    def test_queue_order_update_expected_positive(self) -> None:
        operation = self._queued_update(lambda unit: self._order_write(unit, 3))
        assert operation["ConditionExpression"] == "#v = :expectedVersion"
        assert operation["ExpressionAttributeValues"][":expectedVersion"] == {"N": "3"}


class TestLedgerReadsAndGuards:
    """The table-backed ledger reads: pagination, order lookup, seller/catalog resolution, membership."""

    def test_prefix_rows_collects_across_pages(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        first = [{"pk": LEDGER_PK, "sk": "BAL#A"}, {"pk": LEDGER_PK, "sk": "BAL#B"}]
        second = [{"pk": LEDGER_PK, "sk": "BAL#C"}]
        seen = _patch_query_pages(monkeypatch, [(first, {"pk": LEDGER_PK, "sk": "BAL#B"}), (second, None)])
        rows = ledger._prefix_rows(LEDGER_PK, "BAL#")
        assert [row["sk"] for row in rows] == ["BAL#A", "BAL#B", "BAL#C"]
        assert seen[0]["KeyConditionExpression"] == "pk = :pk AND begins_with(sk, :prefix)"
        assert "ExclusiveStartKey" not in seen[0]
        assert seen[1]["ExclusiveStartKey"] == {"pk": LEDGER_PK, "sk": "BAL#B"}

    def test_unfulfilled_by_product_collects_across_pages(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        page = [
            {"orderId": "ORDER#camp-1#o1", "lineItems": [{"productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 1}]}
        ]
        seen = _patch_query_pages(
            monkeypatch, [(page, {"campaignId": CAMPAIGN_ID, "orderId": "ORDER#camp-1#o1"}), ([], None)]
        )
        totals = ledger._unfulfilled_by_product(UC_ID)
        assert totals == {PRODUCT: 2}
        assert "ExclusiveStartKey" not in seen[0]
        assert seen[1]["ExclusiveStartKey"] == {"campaignId": CAMPAIGN_ID, "orderId": "ORDER#camp-1#o1"}
        assert seen[1]["IndexName"] == "unitCampaignId-orderSortKey-index"

    def test_get_order_composite_key_and_legacy_gsi(self, dynamodb_table: Any) -> None:
        tables.orders.put_item(Item={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#camp-1#abc", "unitCampaignId": UC_ID})
        order = ledger._get_order("ORDER#camp-1#abc", UC_ID)
        assert order["orderId"] == "ORDER#camp-1#abc"
        tables.orders.put_item(Item={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#legacy1", "unitCampaignId": UC_ID})
        legacy = ledger._get_order("ORDER#legacy1", UC_ID)
        assert legacy["orderId"] == "ORDER#legacy1"

    def test_get_order_missing_and_wrong_campaign(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ledger._get_order("ORDER#camp-1#ghost", UC_ID))
        assert error.message == "Order not found in this unit campaign"
        tables.orders.put_item(
            Item={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#camp-1#other", "unitCampaignId": "UC#other#row"}
        )
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ledger._get_order("ORDER#camp-1#other", UC_ID))
        assert error.message == "Order not found in this unit campaign"
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ledger._get_order("ORDER#ghost-2", UC_ID))
        assert error.message == "Order not found in this unit campaign"

    def test_get_order_stale_gsi_hit_fails_closed(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """The orderId GSI only locates the row: a stale hit whose base row is gone or
        rewritten must fail closed instead of trusting the eventually-consistent projection."""
        stale: Dict[str, Any] = {"campaignId": CAMPAIGN_ID, "orderId": "ORDER#legacy1", "unitCampaignId": UC_ID}
        seen: List[Dict[str, Any]] = []
        real_get = ledger._get_item

        def tracked_get(table: Any, key: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            seen.append(dict(key))
            return real_get(table, key)

        monkeypatch.setattr(ledger, "_gsi_first", lambda table, index, field, value: dict(stale))
        monkeypatch.setattr(ledger, "_get_item", tracked_get)
        # (a) The base row the GSI still projects has been deleted: the strong re-read finds nothing.
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ledger._get_order("ORDER#legacy1", UC_ID))
        assert error.message == "Order not found in this unit campaign"
        assert seen == [{"campaignId": CAMPAIGN_ID, "orderId": "ORDER#legacy1"}]  # the re-read keyed off the hit
        # (b) The base row exists but has been rewritten to another unit campaign.
        tables.orders.put_item(
            Item={"campaignId": CAMPAIGN_ID, "orderId": "ORDER#legacy1", "unitCampaignId": "UC#other#row"}
        )
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ledger._get_order("ORDER#legacy1", UC_ID))
        assert error.message == "Order not found in this unit campaign"
        assert seen[-1] == {"campaignId": CAMPAIGN_ID, "orderId": "ORDER#legacy1"}

    def test_seller_name_found_missing_and_non_text(self, dynamodb_table: Any) -> None:
        _seed_profile()
        assert ledger._seller_name(PROFILE_ID) == "Sam Seller"
        assert ledger._seller_name("PROFILE#ghost") is None
        _seed_profile(seller_name=42, profile_id="PROFILE#p2")
        assert ledger._seller_name("PROFILE#p2") is None

    def test_catalog_products_missing_and_shapes(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ledger._catalog_products("CATALOG#ghost"))
        assert error.message == "Catalog not found"
        tables.catalogs.put_item(
            Item={
                "catalogId": CATALOG_ID,
                "products": [
                    {"productId": PRODUCT, "productName": "Widget"},
                    {"productId": OTHER_PRODUCT, "productName": "Gadget"},
                ],
            }
        )
        assert ledger._catalog_products(CATALOG_ID) == {PRODUCT: "Widget", OTHER_PRODUCT: "Gadget"}
        tables.catalogs.put_item(Item={"catalogId": "CATALOG#empty"})
        assert ledger._catalog_products("CATALOG#empty") == {}
        tables.catalogs.put_item(Item={"catalogId": "CATALOG#odd", "products": [{"productName": "Nameless"}]})
        assert ledger._catalog_products("CATALOG#odd") == {"": "Nameless"}

    def test_require_product_name(self, dynamodb_table: Any) -> None:
        tables.catalogs.put_item(
            Item={"catalogId": CATALOG_ID, "products": [{"productId": PRODUCT, "productName": "Widget"}]}
        )
        assert ledger._require_product_name(CATALOG_ID, PRODUCT) == "Widget"
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ledger._require_product_name(CATALOG_ID, GHOST_PRODUCT)
        )
        assert f"Product {GHOST_PRODUCT} not found in catalog" == error.message

    def test_require_membership_every_rejection_arc(self, dynamodb_table: Any) -> None:
        message = "Scout is not a member of this unit campaign"
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ledger._require_membership(UNIT, UC_SK, PROFILE_ID, CAMPAIGN_ID)
        )
        assert error.message == message  # no member row at all
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                "status": "REMOVED",
                "campaignId": CAMPAIGN_ID,
            }
        )
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ledger._require_membership(UNIT, UC_SK, PROFILE_ID, CAMPAIGN_ID)
        )
        assert error.message == message  # a removed membership does not count
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                "status": "ACTIVE",
                "campaignId": "CAMPAIGN#other",
            }
        )
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ledger._require_membership(UNIT, UC_SK, PROFILE_ID, CAMPAIGN_ID)
        )
        assert error.message == message  # the membership points at another campaign
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                "status": "ACTIVE",
                "campaignId": CAMPAIGN_ID,
            }
        )
        ledger._require_membership(UNIT, UC_SK, PROFILE_ID, CAMPAIGN_ID)  # the happy path does not raise

    def test_unit_context_error_arcs_and_happy_path(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ledger._unit_context({"unitCampaignId": "unit-1"}, SUB)
        )
        assert error.message == "Invalid unit campaign id"
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ledger._unit_context({"unitCampaignId": UC_ID}, SUB))
        assert error.message == "Unit not found"  # no grant or metadata row
        _seed_metadata()
        _seed_grant()
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ledger._unit_context({"unitCampaignId": UC_ID}, SUB))
        assert error.message == "Unit campaign not found"  # authorized, but the campaign row is gone
        _seed_uc_row()
        ctx = ledger._unit_context({"unitCampaignId": UC_ID}, SUB)
        assert ctx["pk"] == LEDGER_PK
        assert ctx["ucId"] == UC_ID
        assert ctx["unitId"] == UNIT
        assert ctx["catalogId"] == CATALOG_ID
        assert ctx["ucSk"] == UC_SK
        assert ctx["metadata"]["adminCount"] == 1

    def test_read_balance_and_custody_missing_rows(self, dynamodb_table: Any) -> None:
        assert ledger._read_balance(LEDGER_PK, GHOST_PRODUCT) == {}
        assert ledger._read_custody(LEDGER_PK, PROFILE_ID, GHOST_PRODUCT) == {}
        _seed_balance(kernel=4, version=2)
        _seed_custody(qty=6, version=3)
        assert ledger._read_balance(LEDGER_PK, PRODUCT)["kernelPhysicalQty"] == 4
        assert ledger._read_custody(LEDGER_PK, PROFILE_ID, PRODUCT)["withScoutQty"] == 6


class TestUnitCampaignInventory:
    """The campaign snapshot: every catalog position, balances, demand sums, and custody rows."""

    def test_full_snapshot(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, sold=2, council=3, version=5)
        _seed_custody(qty=4, version=2)
        _seed_custody(qty=1, version=1, product_id=GHOST_PRODUCT, profile_id="PROFILE#p2")
        _seed_alloc(remaining=3)
        tables.unit_campaign_ledger.put_item(
            Item={"pk": LEDGER_PK, "sk": f"WE_OWE#{PRODUCT}", "productId": PRODUCT, "remainingQty": 1}
        )
        tables.orders.put_item(
            Item={
                "campaignId": CAMPAIGN_ID,
                "orderId": "ORDER#camp-1#o1",
                "unitCampaignId": UC_ID,
                "orderSortKey": "2026-01-01T00:00:00.000000Z#ORDER#camp-1#o1",
                "lineItems": [{"productId": PRODUCT, "quantity": 5, "fulfilledQuantity": 2}],
            }
        )
        view = _call("unitCampaignInventory", {"unitCampaignId": UC_ID})
        assert view["unitCampaignId"] == UC_ID
        assert view["unitId"] == UNIT
        assert view["councilNeedBasis"] == "PHYSICAL_STOCK"
        widget = next(position for position in view["positions"] if position["productId"] == PRODUCT)
        assert widget["productName"] == "Widget"
        assert widget["kernelPhysicalQty"] == 10
        assert widget["soldInPossessionQty"] == 2
        assert widget["sellableKernelQty"] == 8
        assert widget["assignedOpenQty"] == 3
        assert widget["unassignedKernelQty"] == 5
        assert widget["assignmentOverageQty"] == 0
        assert widget["withScoutQty"] == 4
        assert widget["totalUnitOwnedUndeliveredQty"] == 14
        assert widget["councilOnOrderQty"] == 3
        assert widget["unfulfilledIndividualQty"] == 3
        assert widget["uncoveredWeOweQty"] == 1
        assert widget["actualCouncilDemandQty"] == 4
        assert widget["physicalStockCouncilNeed"] == 0
        assert widget["afterAssignmentsCouncilNeed"] == 0
        assert widget["version"] == 5
        assert widget["updatedAt"] == _SEED_TS
        gadget = next(position for position in view["positions"] if position["productId"] == OTHER_PRODUCT)
        assert gadget["kernelPhysicalQty"] == 0
        assert gadget["version"] == 0
        assert gadget["updatedAt"] is None
        assert len(view["scoutCustody"]) == 2
        held = next(row for row in view["scoutCustody"] if row["productId"] == PRODUCT)
        assert held["sellerName"] == "Sam Seller"
        assert held["productName"] == "Widget"
        assert held["withScoutQty"] == 4
        assert held["version"] == 2
        assert held["profileId"] == PROFILE_ID
        assert held["campaignId"] == CAMPAIGN_ID
        assert held["unitCampaignId"] == UC_ID
        ghost = next(row for row in view["scoutCustody"] if row["productId"] == GHOST_PRODUCT)
        assert ghost["sellerName"] is None  # no profiles row behind PROFILE#p2
        assert ghost["productName"] == GHOST_PRODUCT  # not in the catalog: the id is the fallback name

    def test_snapshot_we_owe_contribution_is_uncovered_after_reserved(self, dynamodb_table: Any) -> None:
        # The owed fold subtracts reservedQty, so a WE_OWE row of 2 with 1 reserved
        # surfaces as uncoveredWeOweQty 1 in the campaign snapshot.
        _seed_full_stack()
        tables.unit_campaign_ledger.put_item(
            Item={"pk": LEDGER_PK, "sk": f"WE_OWE#{PRODUCT}", "productId": PRODUCT, "remainingQty": 2, "reservedQty": 1}
        )
        view = _call("unitCampaignInventory", {"unitCampaignId": UC_ID})
        widget = next(position for position in view["positions"] if position["productId"] == PRODUCT)
        assert widget["uncoveredWeOweQty"] == 1

    def test_snapshot_without_ledger_rows_or_basis(self, dynamodb_table: Any) -> None:
        _seed_metadata(basis=None)
        _seed_grant()
        _seed_uc_row()
        _seed_catalog(products=_default_products())
        view = _call("unitCampaignInventory", {"unitCampaignId": UC_ID})
        assert view["councilNeedBasis"] == ""
        assert len(view["positions"]) == 2
        assert all(position["kernelPhysicalQty"] == 0 for position in view["positions"])
        assert view["scoutCustody"] == []

    def test_snapshot_not_admin(self, dynamodb_table: Any) -> None:
        _seed_metadata()
        _seed_uc_row()
        message = _expect_error(
            ErrorCode.NOT_FOUND, _call("unitCampaignInventory", {"unitCampaignId": UC_ID}, sub="other-sub")
        )
        assert message == "Unit not found"


class TestInventoryMovements:
    """The movement history: date windows, filters, multi-page collection, and the cursor."""

    def test_date_window_arcs(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_movement(JAN10, movement_id="m10")
        _seed_movement(JAN20, movement_id="m20")
        # A row whose sort key sits exactly on the exclusive upper bound: BETWEEN
        # includes it, but the occurredAt comparison must exclude it.
        _seed_movement(JAN25, movement_id="edge", sk=f"MOV#{JAN25}")
        _seed_movement(JAN30, movement_id="m30")
        both = _call(
            "inventoryMovements",
            {"unitCampaignId": UC_ID, "startAt": "2026-01-15T00:00:00Z", "endAt": "2026-01-25T00:00:00Z"},
        )
        assert [item["movementId"] for item in both["items"]] == ["m20"]
        assert both["nextToken"] is None
        end_only = _call("inventoryMovements", {"unitCampaignId": UC_ID, "endAt": "2026-01-25T00:00:00Z"})
        assert [item["movementId"] for item in end_only["items"]] == ["m20", "m10"]
        start_only = _call("inventoryMovements", {"unitCampaignId": UC_ID, "startAt": "2026-01-15T00:00:00Z"})
        assert [item["movementId"] for item in start_only["items"]] == ["m30", "edge", "m20"]
        unbounded = _call("inventoryMovements", {"unitCampaignId": UC_ID})
        assert [item["movementId"] for item in unbounded["items"]] == ["m30", "edge", "m20", "m10"]

    def test_filters_product_type_and_profile(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_movement(JAN10, movement_id="r1", movement_type="RECEIPT", profile_id=PROFILE_ID)
        _seed_movement(
            JAN20, movement_id="r2", movement_type="ADJUSTMENT", product_id=OTHER_PRODUCT, profile_id="PROFILE#p2"
        )
        _seed_movement(JAN30, movement_id="r3", movement_type="SCOUT_ISSUE", profile_id=PROFILE_ID)
        by_product = _call("inventoryMovements", {"unitCampaignId": UC_ID, "productId": PRODUCT})
        assert [item["movementId"] for item in by_product["items"]] == ["r3", "r1"]
        by_type = _call("inventoryMovements", {"unitCampaignId": UC_ID, "movementType": "RECEIPT"})
        assert [item["movementId"] for item in by_type["items"]] == ["r1"]
        by_profile_raw = _call("inventoryMovements", {"unitCampaignId": UC_ID, "profileId": "p1"})
        assert [item["movementId"] for item in by_profile_raw["items"]] == ["r3", "r1"]
        by_profile_prefixed = _call("inventoryMovements", {"unitCampaignId": UC_ID, "profileId": PROFILE_ID})
        assert [item["movementId"] for item in by_profile_prefixed["items"]] == ["r3", "r1"]

    def test_key_columns_stripped_from_view(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_movement(JAN10, movement_id="r1")
        items = _call("inventoryMovements", {"unitCampaignId": UC_ID})["items"]
        assert items[0]["movementId"] == "r1"
        assert "pk" not in items[0]
        assert "sk" not in items[0]
        assert items[0]["occurredAt"] == JAN10

    def test_multi_page_collection_with_filters(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        # Six movements, RECEIPT on the odd ids: a limit of 5 forces the collector
        # past the first page (only 2 matches on it) before the table runs out.
        for index, stamp in enumerate(
            (
                JAN10,
                "2026-01-11T00:00:00.000000Z",
                JAN20,
                "2026-01-21T00:00:00.000000Z",
                JAN30,
                "2026-01-31T00:00:00.000000Z",
            )
        ):
            movement_id = f"m{index + 1}"
            movement_type = "RECEIPT" if index % 2 == 0 else "ADJUSTMENT"
            _seed_movement(stamp, movement_id=movement_id, movement_type=movement_type)
        result = _call("inventoryMovements", {"unitCampaignId": UC_ID, "movementType": "RECEIPT", "limit": 5})
        assert [item["movementId"] for item in result["items"]] == ["m5", "m3", "m1"]
        assert result["nextToken"] is None

    def test_cursor_round_trip(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        for index, stamp in enumerate((JAN10, "2026-01-11T00:00:00.000000Z", JAN20, "2026-01-21T00:00:00.000000Z")):
            _seed_movement(stamp, movement_id=f"m{index + 1}")
        first = _call("inventoryMovements", {"unitCampaignId": UC_ID, "limit": 3})
        assert [item["movementId"] for item in first["items"]] == ["m4", "m3", "m2"]
        assert isinstance(first["nextToken"], str)
        second = _call("inventoryMovements", {"unitCampaignId": UC_ID, "limit": 3, "nextToken": first["nextToken"]})
        assert [item["movementId"] for item in second["items"]] == ["m1"]
        assert second["nextToken"] is None

    def test_empty_history(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        result = _call("inventoryMovements", {"unitCampaignId": UC_ID})
        assert result == {"items": [], "nextToken": None}


class TestUnitScoutCampaignOrders:
    """The PII-redacted order list: campaign filter, pagination, and the redaction contract."""

    _VIEW_KEYS = {
        "orderId",
        "profileId",
        "campaignId",
        "sellerName",
        "unitId",
        "unitCampaignId",
        "orderDate",
        "fulfillmentVersion",
        "lineItems",
        "fulfillments",
    }

    def test_list_without_campaign_filter_and_redaction(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_order("ORDER#camp-1#o1", sort_key="2026-01-01T00:00:00.000000Z#ORDER#camp-1#o1", pii=True)
        _seed_order("ORDER#camp-1#o2", sort_key="2026-01-02T00:00:00.000000Z#ORDER#camp-1#o2", profile_id="PROFILE#p2")
        _seed_order(
            "ORDER#camp-2#o3", sort_key="2026-01-03T00:00:00.000000Z#ORDER#camp-2#o3", campaign_id="CAMPAIGN#camp-2"
        )
        result = _call("unitScoutCampaignOrders", {"unitCampaignId": UC_ID})
        assert [item["orderId"] for item in result["items"]] == [
            "ORDER#camp-2#o3",
            "ORDER#camp-1#o2",
            "ORDER#camp-1#o1",
        ]
        assert result["nextToken"] is None
        assert set(result["items"][0]) == self._VIEW_KEYS
        # The buyer's PII fields were seeded on o1; the view must not carry any of them.
        redacted = next(item for item in result["items"] if item["orderId"] == "ORDER#camp-1#o1")
        for secret in (
            "customerName",
            "customerPhone",
            "customerAddress",
            "email",
            "notes",
            "paymentMethod",
            "totalAmountCents",
        ):
            assert secret not in redacted
        assert redacted["lineItems"][0]["fulfilledQuantity"] == 0
        assert redacted["sellerName"] == "Sam Seller"  # the profiles row resolves
        assert redacted["unitCampaignId"] == UC_ID
        # An order whose seller has no profiles row reports a null seller name.
        unnamed = next(item for item in result["items"] if item["orderId"] == "ORDER#camp-1#o2")
        assert unnamed["sellerName"] is None

    def test_campaign_id_filter(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_order("ORDER#camp-1#o1", sort_key="2026-01-01T00:00:00.000000Z#ORDER#camp-1#o1")
        _seed_order(
            "ORDER#camp-2#o2", sort_key="2026-01-02T00:00:00.000000Z#ORDER#camp-2#o2", campaign_id="CAMPAIGN#camp-2"
        )
        result = _call("unitScoutCampaignOrders", {"unitCampaignId": UC_ID, "campaignId": "camp-1"})
        assert [item["orderId"] for item in result["items"]] == ["ORDER#camp-1#o1"]

    def test_pagination_cursor(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        for index in range(4):
            _seed_order(
                f"ORDER#camp-1#o{index + 1}",
                sort_key=f"2026-01-0{index + 1}T00:00:00.000000Z#ORDER#camp-1#o{index + 1}",
            )
        first = _call("unitScoutCampaignOrders", {"unitCampaignId": UC_ID, "limit": 2})
        assert [item["orderId"] for item in first["items"]] == ["ORDER#camp-1#o4", "ORDER#camp-1#o3"]
        assert isinstance(first["nextToken"], str)
        second = _call(
            "unitScoutCampaignOrders", {"unitCampaignId": UC_ID, "limit": 2, "nextToken": first["nextToken"]}
        )
        assert [item["orderId"] for item in second["items"]] == ["ORDER#camp-1#o2", "ORDER#camp-1#o1"]
        assert second["nextToken"] is None

    def test_empty_order_list(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        result = _call("unitScoutCampaignOrders", {"unitCampaignId": UC_ID})
        assert result == {"items": [], "nextToken": None}


class TestRecordInventoryReceipt:
    """recordInventoryReceipt: the new/existing balance write, the reason, and the replay guards."""

    def test_new_balance_row(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        view = ops.record_inventory_receipt(_receipt_input(quantity=5, key="receipt-1"), SUB)
        assert view["kernelPhysicalQty"] == 5
        assert view["version"] == 1
        assert view["soldInPossessionQty"] == 0
        assert view["productName"] == "Widget"
        _assert_canonical_ts(view["updatedAt"])
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 5
        assert row["version"] == 1
        movement = _movement_rows()[0]
        assert movement["movementType"] == "RECEIPT"
        assert movement["physicalDelta"] == 5
        assert movement["custodyDelta"] == 0
        assert "reason" not in movement
        assert movement["idempotencyKey"] == "receipt-1"
        assert movement["actorAccountId"] == DB_CALLER
        assert movement["productId"] == PRODUCT
        assert movement["unitCampaignId"] == UC_ID
        assert movement["sk"].startswith("MOV#")
        assert movement["movementId"] in movement["sk"]
        marker = _idem_marker("recordInventoryReceipt", "receipt-1")
        assert marker is not None
        assert marker["resultId"] == PRODUCT

    def test_existing_row_increments(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, sold=2, version=3)
        view = ops.record_inventory_receipt(_receipt_input(quantity=5, key="receipt-2"), SUB)
        assert view["kernelPhysicalQty"] == 15
        assert view["version"] == 4
        assert view["soldInPossessionQty"] == 2  # the other balances ride along untouched
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 15
        assert row["version"] == 4

    def test_reason_rides_on_the_movement(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        ops.record_inventory_receipt(_receipt_input(quantity=2, key="receipt-3", reason="  Winter receipt  "), SUB)
        movement = _movement_rows()[0]
        assert movement["reason"] == "Winter receipt"

    def test_replay_returns_the_stored_view(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        args = _receipt_input(quantity=5, key="receipt-4")
        first = ops.record_inventory_receipt(args, SUB)
        second = ops.record_inventory_receipt(dict(args), SUB)
        assert second == first
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 5  # applied exactly once

    def test_replay_conflict_on_different_payload(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        ops.record_inventory_receipt(_receipt_input(quantity=5, key="receipt-5"), SUB)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.record_inventory_receipt(_receipt_input(quantity=6, key="receipt-5"), SUB)
        )
        assert "different parameters" in error.message


class TestAdjustInventory:
    """adjustInventory: signed deltas, the reason gate, and both sold-in-possession floors."""

    def test_positive_delta(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, sold=0, version=2)
        view = ops.adjust_inventory(_adjust_input(delta=5, key="adjust-1"), SUB)
        assert view["kernelPhysicalQty"] == 15
        assert view["version"] == 3
        movement = _movement_rows()[0]
        assert movement["movementType"] == "ADJUSTMENT"
        assert movement["physicalDelta"] == 5
        assert movement["reason"] == "count correction"

    def test_negative_delta_within_floor(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, sold=0, version=1)
        view = ops.adjust_inventory(_adjust_input(delta=-4, key="adjust-2"), SUB)
        assert view["kernelPhysicalQty"] == 6
        assert view["version"] == 2
        movement = _movement_rows()[0]
        assert movement["physicalDelta"] == -4

    def test_domain_floor_at_sold_in_possession(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, sold=8, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.adjust_inventory(_adjust_input(delta=-5, key="adjust-3"), SUB)
        )
        assert "sold-in-possession" in error.message

    def test_domain_floor_at_zero(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        # A negative sold-in-possession balance lets the physical floor be the
        # binding one: -2 clears the sold bound (-3) but is still negative.
        _seed_balance(kernel=3, sold=-3, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.adjust_inventory(_adjust_input(delta=-5, key="adjust-4"), SUB)
        )
        assert "negative" in error.message

    def test_reason_is_required(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, version=1)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.adjust_inventory(_adjust_input(delta=2, key="adjust-5", reason=None), SUB),
        )
        assert "must not be blank" in error.message

    def test_expected_version_zero_on_a_new_row(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        view = ops.adjust_inventory(_adjust_input(delta=5, key="adjust-6", expected=0), SUB)
        assert view["kernelPhysicalQty"] == 5
        assert view["version"] == 1
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["version"] == 1

    def test_expected_version_match_and_stale_conflict(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, version=2)
        view = ops.adjust_inventory(_adjust_input(delta=1, key="adjust-7", expected=2), SUB)
        assert view["version"] == 3
        _seed_balance(kernel=10, version=3)  # a concurrent writer bumped the version
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.adjust_inventory(_adjust_input(delta=1, key="adjust-8", expected=2), SUB)
        )
        assert error.message == "Concurrent modification conflict"

    def test_atomic_floor_refuses_a_concurrent_drop(self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        _seed_full_stack()
        _seed_balance(kernel=3, sold=0, version=1)
        real_read = ledger._read_balance
        reads = {"count": 0}

        def stale_first_read(pk: str, product_id: str) -> Dict[str, Any]:
            reads["count"] += 1
            if reads["count"] == 1:  # the domain check reads a stale, larger balance
                return {"kernelPhysicalQty": 10, "soldInPossessionQty": 0}
            return real_read(pk, product_id)

        monkeypatch.setattr(ledger, "_read_balance", stale_first_read)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.adjust_inventory(_adjust_input(delta=-5, key="adjust-9"), SUB)
        )
        assert error.message == "Concurrent modification conflict"
        assert _movement_rows() == []  # the whole transaction cancelled; nothing landed
        assert _idem_marker("adjustInventory", "adjust-9") is None

    def test_replay_returns_the_stored_view(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=5, sold=0, version=1)
        args = _adjust_input(delta=-5, key="adjust-replay")
        first = ops.adjust_inventory(args, SUB)
        second = ops.adjust_inventory(args, SUB)
        assert second == first
        assert len(_movement_rows()) == 1


class TestAdjustCouncilOnOrder:
    """adjustCouncilOnOrder: the on-order ledger, its zero floor, and the version guards."""

    def test_positive_delta_on_a_new_row(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        view = ops.adjust_council_on_order(_council_input(delta=4, key="council-1"), SUB)
        assert view["councilOnOrderQty"] == 4
        assert view["version"] == 1
        movement = _movement_rows()[0]
        assert movement["movementType"] == "COUNCIL_ON_ORDER_ADJUSTMENT"
        assert movement["councilOnOrderDelta"] == 4
        assert "reason" not in movement  # the reason is optional here

    def test_negative_delta_within_floor(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(council=10, version=1)
        view = ops.adjust_council_on_order(_council_input(delta=-4, key="council-2", reason="overcount"), SUB)
        assert view["councilOnOrderQty"] == 6
        movement = _movement_rows()[0]
        assert movement["reason"] == "overcount"

    def test_zero_floor(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(council=2, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.adjust_council_on_order(_council_input(delta=-5, key="council-3"), SUB)
        )
        assert "cannot go negative" in error.message

    def test_expected_version_zero_and_stale(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        view = ops.adjust_council_on_order(_council_input(delta=2, key="council-4", expected=0), SUB)
        assert view["councilOnOrderQty"] == 2
        assert view["version"] == 1
        _seed_balance(council=5, version=3)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.adjust_council_on_order(_council_input(delta=1, key="council-5", expected=2), SUB),
        )
        assert error.message == "Concurrent modification conflict"

    def test_replay_returns_the_stored_view(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(council=5, version=1)
        args = _council_input(delta=-5, key="council-replay")
        first = ops.adjust_council_on_order(args, SUB)
        second = ops.adjust_council_on_order(args, SUB)
        assert second == first
        assert len(_movement_rows()) == 1


class TestIssueStockToScout:
    """issueStockToScout: the custody row lifecycle, the membership/product gates, and the floors."""

    def test_first_issue_creates_the_custody_row(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, sold=0, version=1)
        view = ops.issue_stock_to_scout(_issue_input(quantity=3, key="issue-1"), SUB)
        assert view["unitCampaignId"] == UC_ID
        assert view["profileId"] == PROFILE_ID
        assert view["campaignId"] == CAMPAIGN_ID
        assert view["productId"] == PRODUCT
        assert view["productName"] == "Widget"
        assert view["sellerName"] == "Sam Seller"
        assert view["withScoutQty"] == 3
        assert view["version"] == 1
        _assert_canonical_ts(view["updatedAt"])
        custody = _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")
        assert custody is not None
        assert custody["withScoutQty"] == 3
        assert custody["version"] == 1
        assert custody["profileId"] == PROFILE_ID
        assert custody["campaignId"] == CAMPAIGN_ID
        assert custody["productId"] == PRODUCT
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 7
        assert row["version"] == 2
        movement = _movement_rows()[0]
        assert movement["movementType"] == "SCOUT_ISSUE"
        assert movement["physicalDelta"] == -3
        assert movement["custodyDelta"] == 3
        assert movement["profileId"] == PROFILE_ID

    def test_second_issue_increments_the_existing_row(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, sold=0, version=1)
        _seed_custody(qty=2, version=1)
        view = ops.issue_stock_to_scout(_issue_input(quantity=3, key="issue-2"), SUB)
        assert view["withScoutQty"] == 5
        assert view["version"] == 2
        custody = _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")
        assert custody is not None
        assert custody["withScoutQty"] == 5
        assert custody["version"] == 2
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 7

    def test_reason_rides_on_the_movement(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        ops.issue_stock_to_scout(_issue_input(quantity=1, key="issue-3", reason="  field delivery  "), SUB)
        assert _movement_rows()[0]["reason"] == "field delivery"

    def test_replay_returns_the_stored_view(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        args = _issue_input(quantity=3, key="issue-4")
        first = ops.issue_stock_to_scout(args, SUB)
        second = ops.issue_stock_to_scout(dict(args), SUB)
        assert second == first
        custody = _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")
        assert custody is not None
        assert custody["withScoutQty"] == 3  # applied exactly once

    def test_unknown_product_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.issue_stock_to_scout(_issue_input(quantity=1, key="issue-5", product_id=GHOST_PRODUCT), SUB),
        )
        assert f"Product {GHOST_PRODUCT} not found in catalog" == error.message

    def test_non_member_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, version=1)
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.issue_stock_to_scout(_issue_input(quantity=1, key="issue-6"), SUB)
        )
        assert "not a member" in error.message

    def test_removed_or_wrong_campaign_member_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, version=1)
        _seed_member(status="REMOVED")
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.issue_stock_to_scout(_issue_input(quantity=1, key="issue-7"), SUB)
        )
        assert "not a member" in error.message
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                "status": "ACTIVE",
                "campaignId": "CAMPAIGN#other",
            }
        )
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops.issue_stock_to_scout(_issue_input(quantity=1, key="issue-8"), SUB)
        )
        assert "not a member" in error.message

    def test_over_unassigned_kernel_conflicts(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, sold=0, version=1)
        _seed_alloc(remaining=8)  # 10 sellable, 8 already assigned -> 2 unassigned
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.issue_stock_to_scout(_issue_input(quantity=3, key="issue-9"), SUB)
        )
        assert "Cannot issue more stock" in error.message

    def test_negative_sellable_balance_clamps_to_zero(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=2, sold=5, version=1)  # sellable is -3; the unassigned floor clamps at 0
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.issue_stock_to_scout(_issue_input(quantity=1, key="issue-10"), SUB)
        )
        assert "Cannot issue more stock" in error.message

    def test_atomic_sold_floor_refuses_a_concurrent_draw(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, sold=8, version=1)
        # The domain check sees room (an inflated unassigned count), but the balance
        # snapshot's sold floor still binds at commit time.
        stale = {"kernelPhysicalQty": 10, "soldInPossessionQty": 8, "version": 1}
        monkeypatch.setattr(ledger, "_unassigned_kernel", lambda ctx, product_id: (100, stale))
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.issue_stock_to_scout(_issue_input(quantity=5, key="issue-11"), SUB)
        )
        assert error.message == "Concurrent modification conflict"
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}") is None  # nothing landed
        assert _movement_rows() == []

    def test_concurrent_version_bump_between_read_and_commit_conflicts(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A writer that bumps BAL#<pid>.version after the validation read must reject the
        issue with CONFLICT, leaving the balance and custody rows untouched."""
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, sold=0, version=1)
        real_read = ledger._read_balance

        def read_then_bump(pk: str, product_id: str) -> Dict[str, Any]:
            balance = real_read(pk, product_id)
            tables.unit_campaign_ledger.update_item(  # a concurrent writer lands mid-flight
                Key={"pk": pk, "sk": f"BAL#{product_id}"},
                UpdateExpression="SET #v = #v + :one",
                ExpressionAttributeNames={"#v": "version"},
                ExpressionAttributeValues={":one": 1},
            )
            return balance

        monkeypatch.setattr(ledger, "_read_balance", read_then_bump)
        error = _expect_app_error(
            ErrorCode.CONFLICT, lambda: ops.issue_stock_to_scout(_issue_input(quantity=3, key="issue-race"), SUB)
        )
        assert error.message == "Concurrent modification conflict"
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 10  # the rejected issue never landed
        assert row["version"] == 2  # only the concurrent bump landed
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}") is None  # custody untouched
        assert _movement_rows() == []
        assert _idem_marker("issueStockToScout", "issue-race") is None


class TestRecordInventoryReceipts:
    """recordInventoryReceipts: the atomic multi-product receipt batch and its guards."""

    def test_multi_product_batch_lands_every_line(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=4, version=2)
        result = batch_ops.record_inventory_receipts(
            _receipts_input(
                items=[{"productId": PRODUCT, "quantity": 3}, {"productId": OTHER_PRODUCT, "quantity": 5}],
                key="receipts-1",
                reason="  bulk drop  ",
            ),
            SUB,
        )
        assert [position["productId"] for position in result] == [PRODUCT, OTHER_PRODUCT]
        assert result[0]["productName"] == "Widget"
        assert result[0]["kernelPhysicalQty"] == 7
        assert result[1]["productName"] == "Gadget"
        assert result[1]["kernelPhysicalQty"] == 5
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 7
        assert row["version"] == 3
        other = _ledger_row(f"BAL#{OTHER_PRODUCT}")
        assert other is not None
        assert other["kernelPhysicalQty"] == 5
        assert other["version"] == 1
        movements = _movement_rows()
        assert len(movements) == 2
        assert {movement["productId"] for movement in movements} == {PRODUCT, OTHER_PRODUCT}
        assert all(movement["movementType"] == "RECEIPT" for movement in movements)
        assert all(movement["physicalDelta"] > 0 for movement in movements)
        assert all(movement["reason"] == "bulk drop" for movement in movements)

    def test_position_reflects_the_prefetched_demand_sums(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, version=1)
        _seed_alloc(product_id=PRODUCT, remaining=4)
        result = batch_ops.record_inventory_receipts(
            _receipts_input(items=[{"productId": PRODUCT, "quantity": 2}], key="receipts-2"), SUB
        )
        position = result[0]
        assert position["kernelPhysicalQty"] == 12
        assert position["assignedOpenQty"] == 4
        assert position["sellableKernelQty"] == 12
        assert position["unassignedKernelQty"] == 8
        assert position["version"] == 2

    def test_replay_returns_the_stored_positions(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        args = _receipts_input(items=[{"productId": PRODUCT, "quantity": 3}], key="receipts-3")
        first = batch_ops.record_inventory_receipts(args, SUB)
        second = batch_ops.record_inventory_receipts(dict(args), SUB)
        assert second == first
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 3  # applied exactly once
        marker = _idem_marker("recordInventoryReceipts", "receipts-3")
        assert marker is not None
        assert marker["resultPayload"]["positions"][0]["kernelPhysicalQty"] == 3

    def test_replay_conflict_on_different_payload(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        batch_ops.record_inventory_receipts(
            _receipts_input(items=[{"productId": PRODUCT, "quantity": 3}], key="receipts-4"), SUB
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: batch_ops.record_inventory_receipts(
                _receipts_input(items=[{"productId": PRODUCT, "quantity": 4}], key="receipts-4"), SUB
            ),
        )
        assert "Idempotency key reused with different parameters" in error.message

    def test_empty_items_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: batch_ops.record_inventory_receipts(_receipts_input(items=[], key="receipts-5"), SUB),
        )
        assert "non-empty list" in error.message

    def test_over_cap_items_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        items = [{"productId": PRODUCT, "quantity": 1}] * 46
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: batch_ops.record_inventory_receipts(_receipts_input(items=items, key="receipts-6"), SUB),
        )
        assert "limited to 45 products" in error.message

    def test_unknown_catalog_product_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: batch_ops.record_inventory_receipts(
                _receipts_input(items=[{"productId": GHOST_PRODUCT, "quantity": 1}], key="receipts-7"), SUB
            ),
        )
        assert f"Product {GHOST_PRODUCT} not found in catalog" == error.message

    def test_duplicate_products_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        items = [{"productId": PRODUCT, "quantity": 1}, {"productId": PRODUCT, "quantity": 2}]
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: batch_ops.record_inventory_receipts(_receipts_input(items=items, key="receipts-8"), SUB),
        )
        assert "duplicate product" in error.message

    def test_invalid_quantity_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: batch_ops.record_inventory_receipts(
                _receipts_input(items=[{"productId": PRODUCT, "quantity": 0}], key="receipts-9"), SUB
            ),
        )
        assert "Receipt quantity" in error.message


class TestIssueStockBatchToScout:
    """issueStockBatchToScout: the all-or-nothing multi-product custody issue and its guards."""

    def test_multi_product_issue_moves_every_line(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        _seed_balance(kernel=6, version=3, product_id=OTHER_PRODUCT)
        result = batch_ops.issue_stock_batch_to_scout(
            _batch_issue_input(
                items=[{"productId": PRODUCT, "quantity": 2}, {"productId": OTHER_PRODUCT, "quantity": 1}],
                key="batch-issue-1",
                reason="  field kit  ",
            ),
            SUB,
        )
        positions = result["positions"]
        custody = result["custodyBalances"]
        assert [position["productId"] for position in positions] == [PRODUCT, OTHER_PRODUCT]
        assert positions[0]["kernelPhysicalQty"] == 8
        assert positions[0]["withScoutQty"] == 2
        assert positions[0]["productName"] == "Widget"
        assert positions[1]["kernelPhysicalQty"] == 5
        assert positions[1]["withScoutQty"] == 1
        assert [balance["productId"] for balance in custody] == [PRODUCT, OTHER_PRODUCT]
        assert custody[0]["withScoutQty"] == 2
        assert custody[0]["sellerName"] == "Sam Seller"
        assert custody[0]["productName"] == "Widget"
        assert custody[0]["version"] == 1
        assert custody[1]["version"] == 1
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 8
        assert row["version"] == 2
        other = _ledger_row(f"BAL#{OTHER_PRODUCT}")
        assert other is not None
        assert other["kernelPhysicalQty"] == 5
        assert other["version"] == 4
        stored = _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")
        assert stored is not None
        assert stored["withScoutQty"] == 2
        assert stored["version"] == 1
        movements = _movement_rows()
        assert len(movements) == 2
        assert all(movement["movementType"] == "SCOUT_ISSUE" for movement in movements)
        assert all(movement["profileId"] == PROFILE_ID for movement in movements)
        assert {movement["physicalDelta"] for movement in movements} == {-2, -1}
        assert {movement["custodyDelta"] for movement in movements} == {2, 1}
        assert all(movement["reason"] == "field kit" for movement in movements)

    def test_replay_returns_the_stored_result(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        args = _batch_issue_input(items=[{"productId": PRODUCT, "quantity": 2}], key="batch-issue-2")
        first = batch_ops.issue_stock_batch_to_scout(args, SUB)
        second = batch_ops.issue_stock_batch_to_scout(dict(args), SUB)
        assert second == first
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 8  # applied exactly once

    def test_replay_conflict_on_different_payload(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        batch_ops.issue_stock_batch_to_scout(
            _batch_issue_input(items=[{"productId": PRODUCT, "quantity": 2}], key="batch-issue-3"), SUB
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: batch_ops.issue_stock_batch_to_scout(
                _batch_issue_input(items=[{"productId": PRODUCT, "quantity": 3}], key="batch-issue-3"), SUB
            ),
        )
        assert "Idempotency key reused with different parameters" in error.message

    def test_empty_items_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: batch_ops.issue_stock_batch_to_scout(_batch_issue_input(items=[], key="batch-issue-4"), SUB),
        )
        assert "non-empty list" in error.message

    def test_non_list_items_is_invalid_input(self, dynamodb_table: Any) -> None:
        # A non-list items never reaches the catalog gate; the batch validator refuses it.
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        args = _batch_issue_input(items=[], key="batch-issue-5")
        args["items"] = "P1"  # type: ignore[assignment]
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: batch_ops.issue_stock_batch_to_scout(args, SUB))
        assert "non-empty list" in error.message

    def test_over_cap_items_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        items = [{"productId": PRODUCT, "quantity": 1}] * 30
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: batch_ops.issue_stock_batch_to_scout(_batch_issue_input(items=items, key="batch-issue-6"), SUB),
        )
        assert "limited to 29 products" in error.message

    def test_unknown_catalog_product_is_invalid_input_not_conflict(self, dynamodb_table: Any) -> None:
        # GHOST carries no balance row, so the balance rule would CONFLICT (1 > 0);
        # the catalog gate must answer INVALID_INPUT first.
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: batch_ops.issue_stock_batch_to_scout(
                _batch_issue_input(items=[{"productId": GHOST_PRODUCT, "quantity": 1}], key="batch-issue-7"), SUB
            ),
        )
        assert f"Product {GHOST_PRODUCT} not found in catalog" == error.message

    def test_malformed_items_skip_the_catalog_gate_and_get_their_own_error(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        for item, message in (
            ("not-a-dict", "Each issue item must be an object"),
            ({"productId": "  ", "quantity": 1}, "must be a non-empty string"),
            ({"productId": 5, "quantity": 1}, "must be a non-empty string"),
        ):
            error = _expect_app_error(
                ErrorCode.INVALID_INPUT,
                lambda: batch_ops.issue_stock_batch_to_scout(
                    _batch_issue_input(items=[item], key="batch-issue-8"),
                    SUB,  # type: ignore[list-item]
                ),
            )
            assert message in error.message

    def test_non_member_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_balance(kernel=10, version=1)
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: batch_ops.issue_stock_batch_to_scout(
                _batch_issue_input(items=[{"productId": PRODUCT, "quantity": 1}], key="batch-issue-9"), SUB
            ),
        )
        assert "not a member" in error.message

    def test_removed_member_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member(status="REMOVED")
        _seed_balance(kernel=10, version=1)
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: batch_ops.issue_stock_batch_to_scout(
                _batch_issue_input(items=[{"productId": PRODUCT, "quantity": 1}], key="batch-issue-10"), SUB
            ),
        )
        assert "not a member" in error.message

    def test_over_unassigned_conflicts_and_nothing_lands(self, dynamodb_table: Any) -> None:
        # PRODUCT has 10 unassigned; OTHER_PRODUCT has no balance row (0 unassigned).
        # The second line's over-issue must reject the ENTIRE batch: no partial write.
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: batch_ops.issue_stock_batch_to_scout(
                _batch_issue_input(
                    items=[{"productId": PRODUCT, "quantity": 2}, {"productId": OTHER_PRODUCT, "quantity": 1}],
                    key="batch-issue-11",
                ),
                SUB,
            ),
        )
        assert error.message == f"Issue quantity for product {OTHER_PRODUCT} exceeds the unassigned kernel balance"
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 10  # the rejected issue never landed
        assert row["version"] == 1
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}") is None
        assert _movement_rows() == []
        assert _idem_marker("issueStockBatchToScout", "batch-issue-11") is None

    def test_open_assignments_reduce_the_unassigned_balance(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, version=1)
        _seed_alloc(product_id=PRODUCT, remaining=8)  # 2 unassigned
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: batch_ops.issue_stock_batch_to_scout(
                _batch_issue_input(items=[{"productId": PRODUCT, "quantity": 3}], key="batch-issue-12"), SUB
            ),
        )
        assert "exceeds the unassigned kernel balance" in error.message

    def test_atomic_sold_floor_refuses_a_concurrent_draw(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The domain check sees room (an inflated unassigned count), but the
        # balance snapshot's sold floor still binds at commit time.
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, sold=8, version=1)
        monkeypatch.setattr(batch_ops, "_unassigned_by_product", lambda balances, alloc: {PRODUCT: 100})
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: batch_ops.issue_stock_batch_to_scout(
                _batch_issue_input(items=[{"productId": PRODUCT, "quantity": 5}], key="batch-issue-13"), SUB
            ),
        )
        assert error.message == "Concurrent modification conflict"
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 10
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}") is None
        assert _movement_rows() == []
        assert _idem_marker("issueStockBatchToScout", "batch-issue-13") is None

    def test_concurrent_version_bump_between_read_and_commit_conflicts(
        self, dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A writer that bumps BAL#<pid>.version after the batch's balance fold must
        reject the issue with CONFLICT, leaving the balance and custody rows untouched."""
        _seed_full_stack()
        _seed_member()
        _seed_balance(kernel=10, sold=0, version=1)
        real_prefix_rows = ledger._prefix_rows

        def prefix_then_bump(pk: str, prefix: str) -> List[Dict[str, Any]]:
            rows = real_prefix_rows(pk, prefix)
            if prefix == ledger._BAL_PREFIX:
                tables.unit_campaign_ledger.update_item(  # a concurrent writer lands mid-flight
                    Key={"pk": pk, "sk": f"BAL#{PRODUCT}"},
                    UpdateExpression="SET #v = #v + :one",
                    ExpressionAttributeNames={"#v": "version"},
                    ExpressionAttributeValues={":one": 1},
                )
            return rows

        monkeypatch.setattr(ledger, "_prefix_rows", prefix_then_bump)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: batch_ops.issue_stock_batch_to_scout(
                _batch_issue_input(items=[{"productId": PRODUCT, "quantity": 3}], key="batch-issue-race"), SUB
            ),
        )
        assert error.message == "Concurrent modification conflict"
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 10  # the rejected issue never landed
        assert row["version"] == 2  # only the concurrent bump landed
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}") is None  # custody untouched
        assert _movement_rows() == []
        assert _idem_marker("issueStockBatchToScout", "batch-issue-race") is None


class TestLambdaHandlerRouter:
    """The router envelope: caller enforcement, argument shape, field dispatch, and the error contract."""

    def test_missing_identity_is_unauthorized(self) -> None:
        event: Dict[str, Any] = {"arguments": {}, "info": {"fieldName": "unitCampaignInventory"}}
        message = _expect_error(ErrorCode.UNAUTHORIZED, ops.lambda_handler(event, None))
        assert "signed in" in message

    def test_unknown_field_is_invalid_input(self) -> None:
        message = _expect_error(ErrorCode.INVALID_INPUT, _call("bogusField"))
        assert "Unsupported operation: bogusField" in message

    def test_event_without_info_is_invalid_input(self) -> None:
        # No info block at all: the field name defaults to "" and is unsupported.
        event: Dict[str, Any] = {"identity": {"sub": SUB}, "arguments": {}}
        message = _expect_error(ErrorCode.INVALID_INPUT, ops.lambda_handler(event, None))
        assert message == "Unsupported operation: "

    def test_mutation_without_input_is_invalid_input(self, dynamodb_table: Any) -> None:
        # A mutation must carry its payload under "input"; a bare arguments object is refused.
        event: Dict[str, Any] = {
            "arguments": {},
            "identity": {"sub": SUB},
            "info": {"fieldName": "recordInventoryReceipt"},
        }
        message = _expect_error(ErrorCode.INVALID_INPUT, ops.lambda_handler(event, None))
        assert message == "Missing input"

    def test_mutation_with_non_dict_input_is_invalid_input(self, dynamodb_table: Any) -> None:
        event: Dict[str, Any] = {
            "arguments": {"input": "not-a-dict"},
            "identity": {"sub": SUB},
            "info": {"fieldName": "recordInventoryReceipt"},
        }
        message = _expect_error(ErrorCode.INVALID_INPUT, ops.lambda_handler(event, None))
        assert message == "Missing input"

    def test_query_without_arguments_key(self, dynamodb_table: Any) -> None:
        # A query with no arguments object at all: the router substitutes {}, and the
        # handler refuses the missing unitCampaignId.
        event: Dict[str, Any] = {"identity": {"sub": SUB}, "info": {"fieldName": "unitCampaignInventory"}}
        message = _expect_error(ErrorCode.INVALID_INPUT, ops.lambda_handler(event, None))
        assert "unitCampaignId" in message

    def test_query_dispatch_reads_arguments_directly(self, dynamodb_table: Any) -> None:
        # The three query fields take event["arguments"] itself, not a nested "input".
        _seed_full_stack()
        view = _call("unitCampaignInventory", {"unitCampaignId": UC_ID})
        assert view["unitCampaignId"] == UC_ID
        assert len(view["positions"]) == 2

    def test_mutation_dispatch_unwraps_input(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        result = _call("recordInventoryReceipt", _receipt_input(quantity=5, key="router-1"))
        assert result["kernelPhysicalQty"] == 5
        row = _ledger_row(f"BAL#{PRODUCT}")
        assert row is not None
        assert row["kernelPhysicalQty"] == 5

    def test_fulfillment_fields_route_to_their_modules(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The three fulfillment fields live in inventory_fulfillment_ops; the dispatch
        # map captures the function references at import, so the map entries are what
        # gets patched to observe routing without standing up the ledger.
        seen: List[Tuple[Dict[str, Any], str]] = []

        def fake(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
            seen.append((arguments, caller_id))
            return {"delegated": True}

        fields = ("returnStockFromScout", "fulfillIndividualOrderLine", "reverseIndividualOrderFulfillment")
        for field in fields:
            monkeypatch.setitem(ops._FIELD_HANDLERS, field, fake)
        for field in fields:
            result = _call(field, {"orderId": "ORDER#camp-1#o1", "quantity": 2})
            assert result == {"delegated": True}
        assert seen == [({"orderId": "ORDER#camp-1#o1", "quantity": 2}, SUB)] * 3

    def test_batch_fields_route_to_their_module(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The two atomic batch fields live in inventory_batch_ops; same map-entry
        # patching trick as the fulfillment routing test above.
        seen: List[Tuple[Dict[str, Any], str]] = []

        def fake(arguments: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
            seen.append((arguments, caller_id))
            return {"delegated": True}

        fields = ("recordInventoryReceipts", "issueStockBatchToScout")
        for field in fields:
            monkeypatch.setitem(ops._FIELD_HANDLERS, field, fake)
        for field in fields:
            result = _call(field, {"unitCampaignId": UC_ID, "items": []})
            assert result == {"delegated": True}
        assert seen == [({"unitCampaignId": UC_ID, "items": []}, SUB)] * 2
