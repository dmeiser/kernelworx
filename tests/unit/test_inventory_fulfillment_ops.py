"""Unit tests for the inventory fulfillment mutations (Show & Sell slice 3D).

Direct op-function calls plus routing through the ``inventory_operations``
router, riding moto DynamoDB through the conftest ``dynamodb_table`` fixture.
``uow._default_client`` is patched to a plain ``boto3.client("dynamodb")`` so
``TransactUnitOfWork.commit`` lands in the mock, mirroring the order-operations
suite. Every write is asserted at three layers: the returned view, the stored
rows, and the append-only movement row.
"""

import re
from typing import Any, Dict, List, Optional

import boto3
import pytest

from src.handlers import inventory_fulfillment_ops as ops
from src.handlers import inventory_operations as router
from src.storage import uow
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UNIT = "unit-1"
SUB = "fulfill-sub-1"
DB_CALLER = f"ACCOUNT#{SUB}"
PROFILE_ID = "PROFILE#p1"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
CATALOG_ID = "CATALOG#cat-1"
PRODUCT = "PROD#widget-1"
PRODUCT2 = "PROD#widget-2"
UC_SK = "UC#row-1"
UC_ID = "UC#unit-1#row-1"
LEDGER_PK = "UC#unit-1#row-1"  # ledger_pk keeps the UC# prefix as-is
ORDER_ID = "ORDER#camp-1#abc"
ORDER_DATE = "2026-01-15T10:00:00+00:00"
SEED_TS = "2026-01-15T10:00:00.000000Z"
SELLER_NAME = "Sam Seller"
_CANONICAL_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")

# The buyer/payer footprint the unit view must never leak.
PII_FIELDS = (
    "customerName",
    "customerPhone",
    "customerAddress",
    "customerEmail",
    "paymentMethod",
    "notes",
    "totalAmountCents",
)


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


def _seed_unit_stack(member: bool = True) -> None:
    """Seed METADATA, the caller's GRANT, and the unit-campaign row; optionally the ACTIVE membership."""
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
    if member:
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                "profileId": PROFILE_ID,
                "campaignId": CAMPAIGN_ID,
                "status": "ACTIVE",
                "version": 1,
            }
        )


def _seed_catalog() -> None:
    """Seed the unit campaign's catalog naming both products."""
    tables.catalogs.put_item(
        Item={
            "catalogId": CATALOG_ID,
            "products": [
                {"productId": PRODUCT, "productName": "Widget"},
                {"productId": PRODUCT2, "productName": "Widget 2"},
            ],
        }
    )


def _seed_profile() -> None:
    """Seed the seller profile row the sellerName GSI lookup resolves."""
    tables.profiles.put_item(Item={"ownerAccountId": DB_CALLER, "profileId": PROFILE_ID, "sellerName": SELLER_NAME})


def _seed_balance(qty: int = 10, sold: int = 0, version: int = 1, product: str = PRODUCT) -> None:
    """Seed one kernel balance row."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{product}",
            "productId": product,
            "kernelPhysicalQty": qty,
            "soldInPossessionQty": sold,
            "councilOnOrderQty": 0,
            "version": version,
            "updatedAt": SEED_TS,
        }
    )


def _seed_custody(
    qty: int = 5, version: int = 2, product: str = PRODUCT, profile: str = PROFILE_ID, campaign: str = CAMPAIGN_ID
) -> None:
    """Seed one Scout custody row."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"CUSTODY#{profile}#{product}",
            "profileId": profile,
            "campaignId": campaign,
            "productId": product,
            "withScoutQty": qty,
            "version": version,
            "updatedAt": SEED_TS,
        }
    )


def _seed_order(
    line_items: Optional[List[Dict[str, Any]]] = None,
    fulfillments: Optional[List[Dict[str, Any]]] = None,
    fulfillment_version: Optional[int] = 0,
    order_id: str = ORDER_ID,
    unit_campaign_id: str = UC_ID,
) -> None:
    """Seed one orders row carrying the full PII footprint the view must redact."""
    item: Dict[str, Any] = {
        "orderId": order_id,
        "campaignId": CAMPAIGN_ID,
        "profileId": PROFILE_ID,
        "unitCampaignId": unit_campaign_id,
        "orderDate": ORDER_DATE,
        "lineItems": line_items
        if line_items is not None
        else [{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 0}],
    }
    if fulfillment_version is not None:
        item["fulfillmentVersion"] = fulfillment_version
    if fulfillments is not None:
        item["fulfillments"] = fulfillments
    item.update(
        {
            "customerName": "Jane Buyer",
            "customerPhone": "+15551234567",
            "customerAddress": {"street": "12 Main St"},
            "customerEmail": "jane@example.com",
            "paymentMethod": "Visa",
            "notes": "Gift wrap",
            "totalAmountCents": 4500,
        }
    )
    tables.orders.put_item(Item=item)


def _fulfillment_record(
    fulfillment_id: str,
    *,
    source: str = "KERNEL_STOCK",
    quantity: int = 2,
    line_id: str = "L1",
    product: str = PRODUCT,
    record_type: str = "FULFILLMENT",
    reversal_of: Optional[str] = None,
) -> Dict[str, Any]:
    """One stored fulfillment/reversal record with the full record shape."""
    return {
        "fulfillmentId": fulfillment_id,
        "lineItemId": line_id,
        "productId": product,
        "quantity": quantity,
        "source": source,
        "recordType": record_type,
        "reversalOfFulfillmentId": reversal_of,
        "occurredAt": SEED_TS,
        "actorAccountId": DB_CALLER,
        "movementId": f"MOV#seed#{fulfillment_id}",
    }


def _row(table: Any, key: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Read one base-table row; None when missing."""
    item: Optional[Dict[str, Any]] = table.get_item(Key=key).get("Item")
    return item


def _ledger_row(sort_key: str) -> Optional[Dict[str, Any]]:
    """Read one ledger row under the unit campaign's partition."""
    return _row(tables.unit_campaign_ledger, {"pk": LEDGER_PK, "sk": sort_key})


def _order_row(order_id: str = ORDER_ID) -> Optional[Dict[str, Any]]:
    """Read the seeded orders row."""
    return _row(tables.orders, {"campaignId": CAMPAIGN_ID, "orderId": order_id})


def _movements(movement_type: Optional[str] = None) -> List[Dict[str, Any]]:
    """Every MOV# row under the ledger partition, optionally narrowed by type."""
    response = tables.unit_campaign_ledger.query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
        ExpressionAttributeValues={":pk": LEDGER_PK, ":p": "MOV#"},
    )
    rows: List[Dict[str, Any]] = response.get("Items", [])
    return [row for row in rows if movement_type is None or row.get("movementType") == movement_type]


def _marker(operation: str, scope: str) -> Optional[Dict[str, Any]]:
    """Read one idempotency marker row; None when the write never committed."""
    return _row(tables.unit_campaign_ledger, {"pk": f"IDEM#{DB_CALLER}#{operation}#{scope}", "sk": "IDEM"})


def _return_args(**overrides: Any) -> Dict[str, Any]:
    """A valid returnStockFromScout payload with the given overrides applied."""
    args: Dict[str, Any] = {
        "unitCampaignId": UC_ID,
        "profileId": "p1",
        "campaignId": "camp-1",
        "items": [{"productId": PRODUCT, "quantity": 2}],
        "idempotencyKey": "return-1",
    }
    args.update(overrides)
    return args


def _fulfill_args(**overrides: Any) -> Dict[str, Any]:
    """A valid fulfillIndividualOrderLine payload with the given overrides applied."""
    args: Dict[str, Any] = {
        "unitCampaignId": UC_ID,
        "orderId": ORDER_ID,
        "lineItemId": "L1",
        "quantity": 2,
        "source": "KERNEL_STOCK",
        "expectedFulfillmentVersion": 0,
        "idempotencyKey": "fulfill-1",
    }
    args.update(overrides)
    return args


def _reverse_args(**overrides: Any) -> Dict[str, Any]:
    """A valid reverseIndividualOrderFulfillment payload with the given overrides applied."""
    args: Dict[str, Any] = {
        "unitCampaignId": UC_ID,
        "orderId": ORDER_ID,
        "fulfillmentId": "f1",
        "reason": "Wrong bag issued",
        "expectedFulfillmentVersion": 1,
        "idempotencyKey": "reverse-1",
    }
    args.update(overrides)
    return args


class TestReturnStockFromScout:
    """returnStockFromScout: the atomic batch, the optimistic locks, and the replay guard."""

    def test_single_product_return(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, sold=0, version=3)
        _seed_custody(qty=5, version=2)
        result = ops.return_stock_from_scout(
            _return_args(
                items=[{"productId": PRODUCT, "quantity": 2, "expectedCustodyVersion": 2}],
                reason="Scout is selling elsewhere",
            ),
            SUB,
        )
        assert len(result["positions"]) == 1
        pos = result["positions"][0]
        assert pos["productId"] == PRODUCT
        assert pos["productName"] == "Widget"
        assert pos["kernelPhysicalQty"] == 12
        assert pos["version"] == 4
        assert pos["withScoutQty"] == 3
        _assert_canonical_ts(pos["updatedAt"])
        assert len(result["custodyBalances"]) == 1
        cb = result["custodyBalances"][0]
        assert cb["unitCampaignId"] == UC_ID
        assert cb["profileId"] == PROFILE_ID
        assert cb["campaignId"] == CAMPAIGN_ID
        assert cb["productId"] == PRODUCT
        assert cb["productName"] == "Widget"
        assert cb["sellerName"] == SELLER_NAME
        assert cb["withScoutQty"] == 3
        assert cb["version"] == 3
        _assert_canonical_ts(cb["updatedAt"])
        # The stored rows moved exactly once.
        bal = _ledger_row(f"BAL#{PRODUCT}")
        assert bal is not None
        assert bal["kernelPhysicalQty"] == 12
        assert bal["version"] == 4
        row = _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")
        assert row is not None
        assert row["withScoutQty"] == 3
        assert row["version"] == 3
        # The movement row carries the return's shape.
        mov = _movements("SCOUT_RETURN")
        assert len(mov) == 1
        m = mov[0]
        assert m["physicalDelta"] == 2
        assert m["custodyDelta"] == -2
        assert m["soldInPossessionDelta"] == 0
        assert m["councilOnOrderDelta"] == 0
        assert m["profileId"] == PROFILE_ID
        assert m["reason"] == "Scout is selling elsewhere"
        assert m["productId"] == PRODUCT
        assert m["unitCampaignId"] == UC_ID
        assert m["actorAccountId"] == DB_CALLER
        assert m["idempotencyKey"] == "return-1"
        assert m["sk"].startswith("MOV#")
        assert m["movementId"] in m["sk"]
        _assert_canonical_ts(m["occurredAt"])
        marker = _marker("returnStockFromScout", "return-1")
        assert marker is not None
        assert marker["resultId"] == f"{PROFILE_ID}#{CAMPAIGN_ID}"

    def test_single_product_return_with_reason(self, dynamodb_table: Any) -> None:
        """The reason rides on the movement row."""
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_custody(qty=5, version=1)
        ops.return_stock_from_scout(_return_args(reason="Scout is selling elsewhere"), SUB)
        assert _movements("SCOUT_RETURN")[0]["reason"] == "Scout is selling elsewhere"

    def test_return_without_reason_omits_reason_key(self, dynamodb_table: Any) -> None:
        """No reason given: the movement row carries no reason attribute at all."""
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_custody(qty=5, version=1)
        ops.return_stock_from_scout(_return_args(idempotencyKey="return-plain"), SUB)
        assert "reason" not in _movements("SCOUT_RETURN")[0]

    def test_multi_product_batch(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_balance(qty=20, version=5, product=PRODUCT2)
        _seed_custody(qty=5, version=2)
        _seed_custody(qty=4, version=7, product=PRODUCT2)
        result = ops.return_stock_from_scout(
            _return_args(
                items=[{"productId": PRODUCT, "quantity": 2}, {"productId": PRODUCT2, "quantity": 1}],
                idempotencyKey="return-multi",
            ),
            SUB,
        )
        assert len(result["positions"]) == 2
        assert result["positions"][0]["productId"] == PRODUCT
        assert result["positions"][0]["kernelPhysicalQty"] == 12
        assert result["positions"][1]["productId"] == PRODUCT2
        assert result["positions"][1]["kernelPhysicalQty"] == 21
        assert len(result["custodyBalances"]) == 2
        assert result["custodyBalances"][0]["withScoutQty"] == 3
        assert result["custodyBalances"][1]["withScoutQty"] == 3
        assert _ledger_row(f"BAL#{PRODUCT2}")["kernelPhysicalQty"] == 21
        assert _ledger_row(f"BAL#{PRODUCT2}")["version"] == 6
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT2}")["withScoutQty"] == 3
        assert len(_movements("SCOUT_RETURN")) == 2

    def test_batch_rejected_when_any_item_exceeds_custody(self, dynamodb_table: Any) -> None:
        """One over-custody item refuses the ENTIRE batch: zero partial writes anywhere."""
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, sold=0, version=3)
        _seed_custody(qty=5, version=2)
        _seed_balance(qty=20, version=5, product=PRODUCT2)
        _seed_custody(qty=1, version=7, product=PRODUCT2)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.return_stock_from_scout(
                _return_args(
                    items=[{"productId": PRODUCT, "quantity": 2}, {"productId": PRODUCT2, "quantity": 99}],
                    idempotencyKey="return-atomic",
                ),
                SUB,
            ),
        )
        assert "exceeds the available custody balance" in error.message
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 10
        assert _ledger_row(f"BAL#{PRODUCT}")["version"] == 3
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")["withScoutQty"] == 5
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")["version"] == 2
        assert _ledger_row(f"BAL#{PRODUCT2}")["kernelPhysicalQty"] == 20
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT2}")["withScoutQty"] == 1
        assert _movements() == []
        assert _marker("returnStockFromScout", "return-atomic") is None

    def test_stale_expected_custody_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=3)
        _seed_custody(qty=5, version=2)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.return_stock_from_scout(
                _return_args(items=[{"productId": PRODUCT, "quantity": 2, "expectedCustodyVersion": 1}]),
                SUB,
            ),
        )
        assert error.message == "Concurrent modification conflict"
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 10
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")["withScoutQty"] == 5
        assert _movements() == []

    def test_non_member_is_not_found(self, dynamodb_table: Any) -> None:
        """No membership row at all: the scout is not in this unit campaign."""
        _seed_unit_stack(member=False)
        _seed_catalog()
        _seed_profile()
        _seed_balance()
        _seed_custody()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.return_stock_from_scout(_return_args(), SUB),
        )
        assert error.message == "Scout is not a member of this unit campaign"
        assert _movements() == []

    def test_removed_member_can_return_held_stock(self, dynamodb_table: Any) -> None:
        """A REMOVED scout may still return stock it holds: the return gate accepts ACTIVE or REMOVED."""
        _seed_unit_stack()
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                "profileId": PROFILE_ID,
                "campaignId": CAMPAIGN_ID,
                "status": "REMOVED",
                "version": 1,
            }
        )
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, sold=0, version=3)
        _seed_custody(qty=5, version=2)
        result = ops.return_stock_from_scout(_return_args(items=[{"productId": PRODUCT, "quantity": 2}]), SUB)
        assert result["custodyBalances"][0]["withScoutQty"] == 3
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")["withScoutQty"] == 3
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 12
        assert len(_movements("SCOUT_RETURN")) == 1

    def test_bogus_status_member_is_not_found(self, dynamodb_table: Any) -> None:
        """A membership row with a status outside ACTIVE/REMOVED is not a returnable member."""
        _seed_unit_stack()
        tables.units.put_item(
            Item={
                "pk": f"UNIT#{UNIT}",
                "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
                "profileId": PROFILE_ID,
                "campaignId": CAMPAIGN_ID,
                "status": "PENDING",
                "version": 1,
            }
        )
        _seed_catalog()
        _seed_profile()
        _seed_balance()
        _seed_custody()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.return_stock_from_scout(_return_args(), SUB),
        )
        assert error.message == "Scout is not a member of this unit campaign"
        assert _movements() == []

    def test_return_product_absent_from_catalog_falls_back_to_id(self, dynamodb_table: Any) -> None:
        """A product dropped from the catalog can still be returned; productName falls back to productId."""
        _seed_unit_stack()
        _seed_catalog()  # seeds PRODUCT + PRODUCT2 only
        _seed_profile()
        orphan = "PROD#widget-3"  # holds custody but is absent from the catalog
        _seed_balance(qty=10, sold=0, version=3, product=orphan)
        _seed_custody(qty=5, version=2, product=orphan)
        result = ops.return_stock_from_scout(_return_args(items=[{"productId": orphan, "quantity": 2}]), SUB)
        assert result["positions"][0]["productName"] == orphan
        assert result["custodyBalances"][0]["productName"] == orphan
        assert _ledger_row(f"BAL#{orphan}")["kernelPhysicalQty"] == 12

    def test_idempotency_replay_returns_identical_payload(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_custody(qty=10, version=1)
        args = _return_args(items=[{"productId": PRODUCT, "quantity": 2}], idempotencyKey="return-replay")
        first = ops.return_stock_from_scout(args, SUB)
        second = ops.return_stock_from_scout(args, SUB)
        assert second == first
        # The replay wrote nothing: custody dropped once, one movement row.
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")["withScoutQty"] == 8
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 12
        assert len(_movements("SCOUT_RETURN")) == 1

    def test_replay_with_different_payload_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_custody(qty=10, version=1)
        args = _return_args(items=[{"productId": PRODUCT, "quantity": 2}], idempotencyKey="return-fingerprint")
        ops.return_stock_from_scout(args, SUB)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.return_stock_from_scout(
                {**args, "items": [{"productId": PRODUCT, "quantity": 1}]},
                SUB,
            ),
        )
        assert "different parameters" in error.message
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")["withScoutQty"] == 8
        assert len(_movements("SCOUT_RETURN")) == 1


class TestFulfillIndividualOrderLine:
    """fulfillIndividualOrderLine: the source-specific draws, the version lock, and the guards."""

    def test_kernel_stock_full_fulfillment(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, sold=0, version=5)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 2, "fulfilledQuantity": 0}],
            fulfillment_version=0,
        )
        result = ops.fulfill_individual_order_line(_fulfill_args(quantity=2), SUB)
        assert result["orderId"] == ORDER_ID
        assert result["sellerName"] == SELLER_NAME
        assert result["fulfillmentVersion"] == 1
        assert result["lineItems"][0]["fulfilledQuantity"] == 2
        assert len(result["fulfillments"]) == 1
        rec = result["fulfillments"][0]
        assert rec["recordType"] == "FULFILLMENT"
        assert rec["quantity"] == 2
        assert rec["source"] == "KERNEL_STOCK"
        assert rec["reversalOfFulfillmentId"] is None
        assert rec["lineItemId"] == "L1"
        assert rec["productId"] == PRODUCT
        _assert_canonical_ts(rec["occurredAt"])
        # The stored order row moved once.
        row = _order_row()
        assert row is not None
        assert row["fulfillmentVersion"] == 1
        assert row["lineItems"][0]["fulfilledQuantity"] == 2
        assert len(row["fulfillments"]) == 1
        # The kernel balance decremented.
        bal = _ledger_row(f"BAL#{PRODUCT}")
        assert bal["kernelPhysicalQty"] == 8
        assert bal["version"] == 6
        # The movement row carries the fulfillment's shape.
        mov = _movements("ORDER_KERNEL_FULFILLMENT")
        assert len(mov) == 1
        m = mov[0]
        assert m["physicalDelta"] == -2
        assert m["soldInPossessionDelta"] == 0
        assert m["councilOnOrderDelta"] == 0
        assert m["custodyDelta"] == 0
        assert m["orderId"] == ORDER_ID
        assert m["fulfillmentId"] == rec["fulfillmentId"]
        assert m["productId"] == PRODUCT
        assert m["actorAccountId"] == DB_CALLER
        assert m["idempotencyKey"] == "fulfill-1"
        assert m["unitCampaignId"] == UC_ID
        assert m["sk"].startswith("MOV#")
        assert m["movementId"] in m["sk"]
        marker = _marker("fulfillIndividualOrderLine", "fulfill-1")
        assert marker is not None
        assert marker["resultId"] == rec["fulfillmentId"]

    def test_kernel_stock_partial_fulfillment(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 0}],
            fulfillment_version=0,
        )
        result = ops.fulfill_individual_order_line(_fulfill_args(quantity=1), SUB)
        assert result["lineItems"][0]["fulfilledQuantity"] == 1
        assert _order_row()["lineItems"][0]["fulfilledQuantity"] == 1
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 9
        assert _movements("ORDER_KERNEL_FULFILLMENT")[0]["physicalDelta"] == -1

    def test_fulfillment_respects_sold_in_possession_floor(self, dynamodb_table: Any) -> None:
        """A draw may consume down to the sold floor, never below it."""
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, sold=4, version=1)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 8, "fulfilledQuantity": 0}],
            fulfillment_version=0,
        )
        result = ops.fulfill_individual_order_line(_fulfill_args(quantity=6), SUB)
        assert result["lineItems"][0]["fulfilledQuantity"] == 6
        bal = _ledger_row(f"BAL#{PRODUCT}")
        assert bal["kernelPhysicalQty"] == 4  # exactly at the floor
        assert bal["soldInPossessionQty"] == 4

    def test_kernel_draw_beyond_unassigned_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, sold=4, version=1)  # unassigned = 6
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 8, "fulfilledQuantity": 0}],
            fulfillment_version=0,
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.fulfill_individual_order_line(_fulfill_args(quantity=7), SUB),
        )
        assert "exceeds the unassigned kernel balance" in error.message
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 10
        assert _ledger_row(f"BAL#{PRODUCT}")["version"] == 1
        assert _movements() == []
        row = _order_row()
        assert row["fulfillmentVersion"] == 0
        assert row["lineItems"][0]["fulfilledQuantity"] == 0

    def test_council_direct_needs_no_balance_row(self, dynamodb_table: Any) -> None:
        """COUNCIL_DIRECT writes no balance at all: every balance row stays untouched."""
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=3)  # only PRODUCT has a balance row
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT2, "quantity": 2, "fulfilledQuantity": 0}],
            fulfillment_version=0,
        )
        result = ops.fulfill_individual_order_line(
            _fulfill_args(lineItemId="L1", source="COUNCIL_DIRECT", quantity=2),
            SUB,
        )
        assert _ledger_row(f"BAL#{PRODUCT2}") is None  # no balance row was minted
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 10
        assert _ledger_row(f"BAL#{PRODUCT}")["version"] == 3
        assert result["fulfillments"][0]["source"] == "COUNCIL_DIRECT"
        assert result["fulfillments"][0]["recordType"] == "FULFILLMENT"
        mov = _movements("ORDER_COUNCIL_FULFILLMENT")
        assert len(mov) == 1
        m = mov[0]
        assert m["physicalDelta"] == 0
        assert m["soldInPossessionDelta"] == 0
        assert m["councilOnOrderDelta"] == 0
        assert m["custodyDelta"] == 0
        assert m["productId"] == PRODUCT2
        assert m["orderId"] == ORDER_ID

    def test_scout_custody_source_is_invalid_input(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_order(fulfillment_version=0)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.fulfill_individual_order_line(_fulfill_args(source="SCOUT_CUSTODY"), SUB),
        )
        assert "must be one of" in error.message
        assert _movements() == []
        assert _order_row()["fulfillmentVersion"] == 0

    def test_over_remaining_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 2, "fulfilledQuantity": 0}],
            fulfillment_version=0,
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.fulfill_individual_order_line(_fulfill_args(quantity=3), SUB),
        )
        assert "exceeds the unfulfilled line quantity" in error.message
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 10
        assert _movements() == []

    def test_stale_fulfillment_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=5)
        _seed_order(fulfillment_version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.fulfill_individual_order_line(_fulfill_args(expectedFulfillmentVersion=0), SUB),
        )
        assert error.message == "Concurrent modification conflict"
        row = _order_row()
        assert row["fulfillmentVersion"] == 1
        assert row["lineItems"][0]["fulfilledQuantity"] == 0
        assert not row.get("fulfillments")
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 10
        assert _ledger_row(f"BAL#{PRODUCT}")["version"] == 5
        assert _movements() == []

    @pytest.mark.parametrize("raw", [None, "1", True, -1, 1.5])
    def test_invalid_expected_fulfillment_version(self, dynamodb_table: Any, raw: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_order(fulfillment_version=0)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.fulfill_individual_order_line(_fulfill_args(expectedFulfillmentVersion=raw), SUB),
        )
        assert "expectedFulfillmentVersion must be a non-negative integer" in error.message
        assert _movements() == []
        assert _order_row()["fulfillmentVersion"] == 0

    def test_legacy_order_without_fulfillment_version_succeeds(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_order(fulfillment_version=None)  # the attribute is absent entirely
        result = ops.fulfill_individual_order_line(_fulfill_args(expectedFulfillmentVersion=0), SUB)
        assert result["fulfillmentVersion"] == 1
        row = _order_row()
        assert row["fulfillmentVersion"] == 1
        assert row["lineItems"][0]["fulfilledQuantity"] == 2
        assert len(_movements("ORDER_KERNEL_FULFILLMENT")) == 1

    def test_missing_order_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.fulfill_individual_order_line(_fulfill_args(orderId="ORDER#camp-1#ghost"), SUB),
        )
        assert error.message == "Order not found in this unit campaign"

    def test_wrong_unit_campaign_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_order(unit_campaign_id="UC#unit-9#row-9")
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.fulfill_individual_order_line(_fulfill_args(), SUB),
        )
        assert error.message == "Order not found in this unit campaign"

    def test_missing_line_item_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_order()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.fulfill_individual_order_line(_fulfill_args(lineItemId="L99"), SUB),
        )
        assert error.message == "Order line not found"

    def test_order_without_line_items_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        tables.orders.put_item(
            Item={"orderId": ORDER_ID, "campaignId": CAMPAIGN_ID, "profileId": PROFILE_ID, "unitCampaignId": UC_ID}
        )
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.fulfill_individual_order_line(_fulfill_args(), SUB),
        )
        assert error.message == "Order line not found"

    def test_returned_view_is_pii_redacted(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_order(fulfillment_version=0)
        result = ops.fulfill_individual_order_line(_fulfill_args(quantity=2), SUB)
        for field in PII_FIELDS:
            assert field not in result
        assert result["sellerName"] == SELLER_NAME
        assert set(result) == {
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
        # Redaction is the view layer's job; the stored row keeps its PII.
        row = _order_row()
        assert row["customerName"] == "Jane Buyer"
        assert row["paymentMethod"] == "Visa"
        assert row["totalAmountCents"] == 4500

    def test_idempotency_replay(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 5, "fulfilledQuantity": 0}],
            fulfillment_version=0,
        )
        args = _fulfill_args(quantity=2, idempotencyKey="fulfill-replay")
        first = ops.fulfill_individual_order_line(args, SUB)
        second = ops.fulfill_individual_order_line(args, SUB)
        assert second == first
        # The stock was consumed once, not twice.
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 8
        assert len(_movements("ORDER_KERNEL_FULFILLMENT")) == 1
        row = _order_row()
        assert row["fulfillmentVersion"] == 1
        assert row["lineItems"][0]["fulfilledQuantity"] == 2
        assert len(row["fulfillments"]) == 1

    def test_multiline_order_target_not_first(self, dynamodb_table: Any) -> None:
        """The target line is the second one: only its row moves, the first stays put."""
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_order(
            line_items=[
                {"lineItemId": "L1", "productId": PRODUCT2, "quantity": 2, "fulfilledQuantity": 0},
                {"lineItemId": "L2", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 1},
            ],
            fulfillment_version=0,
        )
        result = ops.fulfill_individual_order_line(_fulfill_args(lineItemId="L2", quantity=1), SUB)
        assert result["lineItems"][0]["fulfilledQuantity"] == 0
        assert result["lineItems"][1]["fulfilledQuantity"] == 2
        row = _order_row()
        assert row["lineItems"][0]["fulfilledQuantity"] == 0
        assert row["lineItems"][1]["fulfilledQuantity"] == 2
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 9
        assert len(_movements("ORDER_KERNEL_FULFILLMENT")) == 1


class TestReverseIndividualOrderFulfillment:
    """reverseIndividualOrderFulfillment: the source-specific restores and the one-shot guard."""

    def test_kernel_stock_reversal_restores_stock(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=8, version=5)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="KERNEL_STOCK", quantity=2)],
            fulfillment_version=1,
        )
        result = ops.reverse_individual_order_fulfillment(_reverse_args(), SUB)
        assert result["fulfillmentVersion"] == 2
        assert result["lineItems"][0]["fulfilledQuantity"] == 0
        assert len(result["fulfillments"]) == 2
        rev = result["fulfillments"][1]
        assert rev["recordType"] == "REVERSAL"
        assert rev["quantity"] == -2
        assert rev["reversalOfFulfillmentId"] == "f1"
        assert rev["source"] == "KERNEL_STOCK"
        assert rev["lineItemId"] == "L1"
        assert rev["productId"] == PRODUCT
        _assert_canonical_ts(rev["occurredAt"])
        # The kernel balance was restored.
        bal = _ledger_row(f"BAL#{PRODUCT}")
        assert bal["kernelPhysicalQty"] == 10
        assert bal["version"] == 6
        assert bal["soldInPossessionQty"] == 0
        # The movement row carries the reversal's shape and the reason.
        mov = _movements("ORDER_FULFILLMENT_REVERSAL")
        assert len(mov) == 1
        m = mov[0]
        assert m["physicalDelta"] == 2
        assert m["soldInPossessionDelta"] == 0
        assert m["councilOnOrderDelta"] == 0
        assert m["custodyDelta"] == 0
        assert m["reason"] == "Wrong bag issued"
        assert m["orderId"] == ORDER_ID
        assert m["productId"] == PRODUCT
        assert m["actorAccountId"] == DB_CALLER
        assert m["idempotencyKey"] == "reverse-1"
        assert "profileId" not in m
        assert m["fulfillmentId"] == rev["fulfillmentId"]
        assert m["sk"].startswith("MOV#")
        assert m["movementId"] in m["sk"]
        # The stored order row moved once.
        row = _order_row()
        assert row["fulfillmentVersion"] == 2
        assert row["lineItems"][0]["fulfilledQuantity"] == 0
        assert len(row["fulfillments"]) == 2
        marker = _marker("reverseIndividualOrderFulfillment", "reverse-1")
        assert marker is not None
        assert marker["resultId"] == rev["fulfillmentId"]

    def test_scout_custody_reversal_restores_custody(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=9)  # must stay untouched
        _seed_custody(qty=3, version=4)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="SCOUT_CUSTODY", quantity=2)],
            fulfillment_version=1,
        )
        result = ops.reverse_individual_order_fulfillment(_reverse_args(), SUB)
        row = _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")
        assert row["withScoutQty"] == 5
        assert row["version"] == 5
        assert row["profileId"] == PROFILE_ID
        bal = _ledger_row(f"BAL#{PRODUCT}")
        assert bal["kernelPhysicalQty"] == 10
        assert bal["version"] == 9
        mov = _movements("ORDER_FULFILLMENT_REVERSAL")
        assert len(mov) == 1
        m = mov[0]
        assert m["physicalDelta"] == 0
        assert m["soldInPossessionDelta"] == 0
        assert m["councilOnOrderDelta"] == 0
        assert m["custodyDelta"] == 2
        assert m["profileId"] == PROFILE_ID
        assert m["reason"] == "Wrong bag issued"
        assert result["lineItems"][0]["fulfilledQuantity"] == 0

    def test_scout_custody_reversal_keeps_the_stored_campaign_id(self, dynamodb_table: Any) -> None:
        """The custody row's stored campaignId wins over the order's when reversing a SCOUT_CUSTODY draw."""
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=9)  # must stay untouched
        other_campaign = "CAMPAIGN#camp-2"
        _seed_custody(qty=3, version=4, campaign=other_campaign)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="SCOUT_CUSTODY", quantity=2)],
            fulfillment_version=1,
        )
        ops.reverse_individual_order_fulfillment(_reverse_args(), SUB)
        row = _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")
        assert row["campaignId"] == other_campaign  # the stored campaign survives, not the order's
        assert row["withScoutQty"] == 5

    def test_scout_custody_reversal_without_stored_campaign_falls_back_to_order(self, dynamodb_table: Any) -> None:
        """A custody row carrying no campaignId leaves the pair on the order's campaignId."""
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=9)  # must stay untouched
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": LEDGER_PK,
                "sk": f"CUSTODY#{PROFILE_ID}#{PRODUCT}",
                "profileId": PROFILE_ID,
                "productId": PRODUCT,
                "withScoutQty": 3,
                "version": 4,
                "updatedAt": SEED_TS,
            }
        )  # deliberately no campaignId attribute
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="SCOUT_CUSTODY", quantity=2)],
            fulfillment_version=1,
        )
        ops.reverse_individual_order_fulfillment(_reverse_args(), SUB)
        row = _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")
        assert row["campaignId"] == CAMPAIGN_ID  # falls back to the order's campaignId
        assert row["withScoutQty"] == 5

    def test_council_direct_reversal_touches_no_balances(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=3)
        _seed_custody(qty=5, version=2)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="COUNCIL_DIRECT", quantity=2)],
            fulfillment_version=1,
        )
        result = ops.reverse_individual_order_fulfillment(_reverse_args(), SUB)
        # Demand is restored; every balance and custody row stays put.
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 10
        assert _ledger_row(f"BAL#{PRODUCT}")["version"] == 3
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")["withScoutQty"] == 5
        assert _ledger_row(f"CUSTODY#{PROFILE_ID}#{PRODUCT}")["version"] == 2
        mov = _movements("ORDER_FULFILLMENT_REVERSAL")
        assert len(mov) == 1
        m = mov[0]
        assert m["physicalDelta"] == 0
        assert m["soldInPossessionDelta"] == 0
        assert m["councilOnOrderDelta"] == 0
        assert m["custodyDelta"] == 0
        assert "profileId" not in m
        assert m["reason"] == "Wrong bag issued"
        assert result["lineItems"][0]["fulfilledQuantity"] == 0
        assert result["fulfillments"][1]["recordType"] == "REVERSAL"
        assert result["fulfillments"][1]["quantity"] == -2
        assert result["fulfillments"][1]["reversalOfFulfillmentId"] == "f1"

    @pytest.mark.parametrize(
        "raw,expect",
        [(None, "must not be blank"), ("   ", "must not be blank"), (42, "must be a string")],
    )
    def test_missing_or_blank_reason_is_invalid_input(self, dynamodb_table: Any, raw: Any, expect: str) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=8, version=5)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="KERNEL_STOCK", quantity=2)],
            fulfillment_version=1,
        )
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.reverse_individual_order_fulfillment(_reverse_args(reason=raw), SUB),
        )
        assert expect in error.message
        assert _movements() == []
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 8

    def test_duplicate_reversal_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=6)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 0}],
            fulfillments=[
                _fulfillment_record("f1", source="KERNEL_STOCK", quantity=2),
                _fulfillment_record("r1", source="KERNEL_STOCK", quantity=-2, record_type="REVERSAL", reversal_of="f1"),
            ],
            fulfillment_version=2,
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.reverse_individual_order_fulfillment(
                _reverse_args(fulfillmentId="f1", expectedFulfillmentVersion=2, idempotencyKey="reverse-duplicate"),
                SUB,
            ),
        )
        assert error.message == "This fulfillment has already been reversed"
        assert _movements() == []
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 10
        assert len(_order_row()["fulfillments"]) == 2

    def test_reversing_a_reversal_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=6)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 0}],
            fulfillments=[
                _fulfillment_record("f1", source="KERNEL_STOCK", quantity=2),
                _fulfillment_record("r1", source="KERNEL_STOCK", quantity=-2, record_type="REVERSAL", reversal_of="f1"),
            ],
            fulfillment_version=2,
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.reverse_individual_order_fulfillment(
                _reverse_args(fulfillmentId="r1", expectedFulfillmentVersion=2, idempotencyKey="reverse-reversal"),
                SUB,
            ),
        )
        assert error.message == "Only a fulfillment record can be reversed"
        assert _movements() == []

    def test_missing_fulfillment_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=8, version=5)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="KERNEL_STOCK", quantity=2)],
            fulfillment_version=1,
        )
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.reverse_individual_order_fulfillment(_reverse_args(fulfillmentId="f9"), SUB),
        )
        assert error.message == "Fulfillment not found"
        assert _movements() == []

    def test_order_without_fulfillments_is_not_found(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=8, version=5)
        _seed_order(fulfillment_version=0)
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.reverse_individual_order_fulfillment(_reverse_args(), SUB),
        )
        assert error.message == "Fulfillment not found"

    def test_stale_fulfillment_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=8, version=5)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="KERNEL_STOCK", quantity=2)],
            fulfillment_version=1,
        )
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.reverse_individual_order_fulfillment(_reverse_args(expectedFulfillmentVersion=0), SUB),
        )
        assert error.message == "Concurrent modification conflict"
        row = _order_row()
        assert row["fulfillmentVersion"] == 1
        assert row["lineItems"][0]["fulfilledQuantity"] == 2
        assert len(row["fulfillments"]) == 1
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 8
        assert _ledger_row(f"BAL#{PRODUCT}")["version"] == 5
        assert _movements() == []

    @pytest.mark.parametrize("raw", [None, "1", True, -1])
    def test_invalid_expected_fulfillment_version(self, dynamodb_table: Any, raw: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=8, version=5)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="KERNEL_STOCK", quantity=2)],
            fulfillment_version=1,
        )
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.reverse_individual_order_fulfillment(_reverse_args(expectedFulfillmentVersion=raw), SUB),
        )
        assert "expectedFulfillmentVersion must be a non-negative integer" in error.message
        assert _movements() == []
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 8

    def test_replayed_reversal_returns_identical_payload(self, dynamodb_table: Any) -> None:
        """A replayed reversal hits the idempotency marker after auth (before domain guards),
        returning the identical cached payload without modifying stock or orders twice."""
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=8, version=5)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="KERNEL_STOCK", quantity=2)],
            fulfillment_version=1,
        )
        args = _reverse_args()
        first = ops.reverse_individual_order_fulfillment(args, SUB)
        rid = first["fulfillments"][1]["fulfillmentId"]
        marker = _marker("reverseIndividualOrderFulfillment", "reverse-1")
        assert marker is not None
        assert marker["resultId"] == rid
        second = ops.reverse_individual_order_fulfillment(args, SUB)
        assert second == first
        # Nothing was applied twice.
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 10
        assert _ledger_row(f"BAL#{PRODUCT}")["version"] == 6
        assert len(_movements("ORDER_FULFILLMENT_REVERSAL")) == 1
        row = _order_row()
        assert row["fulfillmentVersion"] == 2
        assert row["lineItems"][0]["fulfilledQuantity"] == 0
        assert len(row["fulfillments"]) == 2


class TestRouterDispatch:
    """The inventory_operations router routes the three fulfillment fields end to end."""

    def _event(self, field: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """An AppSync event for one mutation field, wrapped the way the router expects."""
        return {"identity": {"sub": SUB}, "info": {"fieldName": field}, "arguments": {"input": arguments}}

    def test_return_stock_via_router(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_custody(qty=5, version=1)
        result = router.lambda_handler(
            self._event("returnStockFromScout", _return_args(idempotencyKey="router-return")),
            None,
        )
        assert result["positions"][0]["kernelPhysicalQty"] == 12
        assert result["custodyBalances"][0]["withScoutQty"] == 3
        assert len(_movements("SCOUT_RETURN")) == 1

    def test_fulfill_via_router(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_order(fulfillment_version=0)
        result = router.lambda_handler(
            self._event("fulfillIndividualOrderLine", _fulfill_args(idempotencyKey="router-fulfill")),
            None,
        )
        assert result["fulfillmentVersion"] == 1
        assert result["lineItems"][0]["fulfilledQuantity"] == 2
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 8

    def test_reverse_via_router(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=8, version=5)
        _seed_order(
            line_items=[{"lineItemId": "L1", "productId": PRODUCT, "quantity": 3, "fulfilledQuantity": 2}],
            fulfillments=[_fulfillment_record("f1", source="KERNEL_STOCK", quantity=2)],
            fulfillment_version=1,
        )
        result = router.lambda_handler(
            self._event("reverseIndividualOrderFulfillment", _reverse_args(idempotencyKey="router-reverse")),
            None,
        )
        assert result["fulfillmentVersion"] == 2
        assert result["lineItems"][0]["fulfilledQuantity"] == 0
        assert _ledger_row(f"BAL#{PRODUCT}")["kernelPhysicalQty"] == 10

    def test_router_error_payload_is_structured(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_profile()
        _seed_balance(qty=10, version=1)
        _seed_order(fulfillment_version=0)
        result = router.lambda_handler(
            self._event("fulfillIndividualOrderLine", _fulfill_args(source="SCOUT_CUSTODY")),
            None,
        )
        assert isinstance(result, dict)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT
        assert "must be one of" in result["message"]
