"""Unit tests for the Show & Sell sale writes: create, correct, and void.

Direct op-function calls riding moto DynamoDB through the conftest
``dynamodb_table`` fixture, with ``uow._default_client`` patched to a plain
``boto3.client("dynamodb")`` so ``TransactUnitOfWork.commit`` lands in the
mock, mirroring the We Owe suite. Every write is asserted at three layers:
the returned view, the stored rows, and the idempotency marker.

The event stack is seeded per test: the unit's METADATA/GRANT/UC rows, the
catalog, the EVENT# row plus its locating pointer, the product's BAL# row,
and -- for the sale writes -- its ALLOC# row, SALE# row, and WE_OWE#
obligations. The default event window is far-past (derives ENDED,
sale-allowed); a far-future window derives SCHEDULED and an explicit
FINALIZED/REOPENED status passes through verbatim.
"""

import re
from typing import Any, Dict, List, Optional

import boto3
import pytest

from src.handlers import show_and_sell_sales_ops as ops
from src.storage import uow
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UNIT = "unit-1"
ADMIN_SUB = "admin-sub-1"
DB_CALLER = f"ACCOUNT#{ADMIN_SUB}"
OUTSIDER_SUB = "outsider-sub-9"
CATALOG_ID = "CATALOG#cat-1"
PRODUCT = "PROD#widget-1"
OTHER_PRODUCT = "PROD#gadget-1"
ALPHA_PRODUCT = "PROD#alpha-1"
PRICE_CENTS = 1500
OTHER_PRICE_CENTS = 2500
ALPHA_PRICE_CENTS = 100
UC_SK = "UC#row-1"
UC_ID = "UC#unit-1#row-1"
LEDGER_PK = UC_ID  # ledger_pk() keeps the UC#-prefixed spelling as-is
EVENT_ID = "ss-event-1"
SALE_ID = "sale-1"
WE_OWE_ID = "we-owe-1"
LINE_ITEM_ID = "li-1"
SEED_TS = "2026-01-15T10:00:00.000000Z"
SALE_TS = "2000-01-10T10:00:00.000000Z"  # inside the default far-past event window
PAST_START = "2000-01-10T09:00:00.000000Z"  # a far-past window derives ENDED
PAST_END = "2000-01-10T12:00:00.000000Z"
FAR_FUTURE = "2099-03-01T09:00:00.000000Z"
FAR_END = "2099-03-01T12:00:00.000000Z"
REASON = "Buyer bought one more widget"
_CASH_SNAPSHOT = {"methodCode": "CASH", "displayName": "Cash", "otherDetails": None}
_CANONICAL_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
_UUID_SHAPE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_PRICES = {PRODUCT: PRICE_CENTS, OTHER_PRODUCT: OTHER_PRICE_CENTS, ALPHA_PRODUCT: ALPHA_PRICE_CENTS}
_NAMES = {PRODUCT: "Widget", OTHER_PRODUCT: "Gadget", ALPHA_PRODUCT: "Alpha"}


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


def _assert_uuid(value: Any) -> None:
    """Assert a minted identifier carries the UUID4 shape."""
    assert isinstance(value, str)
    assert _UUID_SHAPE.match(value), f"not a UUID: {value!r}"


def _seed_unit_stack(*, payment_methods: Optional[List[Dict[str, Any]]] = None) -> None:
    """Seed METADATA, the admin's GRANT, and the unit-campaign row (the authz stack)."""
    metadata: Dict[str, Any] = {
        "pk": f"UNIT#{UNIT}",
        "sk": "METADATA",
        "unitType": "Pack",
        "unitNumber": 158,
        "displayName": "Pack 158",
        "adminCount": 1,
        "version": 1,
    }
    if payment_methods is not None:
        metadata["paymentMethods"] = payment_methods
    tables.units.put_item(Item=metadata)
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


def _default_catalog_products() -> List[Dict[str, Any]]:
    """The three-product catalog every full stack sells from, seeded out of sort order."""
    return [
        {"productId": OTHER_PRODUCT, "productName": "Gadget", "priceCents": OTHER_PRICE_CENTS},
        {"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS},
        {"productId": ALPHA_PRODUCT, "productName": "Alpha", "priceCents": ALPHA_PRICE_CENTS},
    ]


def _seed_catalog(*, products: Optional[List[Dict[str, Any]]] = None) -> None:
    """Seed the unit campaign's catalog row; None seeds the default three-product catalog."""
    item: Dict[str, Any] = {"catalogId": CATALOG_ID, "products": products or _default_catalog_products()}
    tables.catalogs.put_item(Item=item)


def _seed_event(
    *,
    event_id: str = EVENT_ID,
    status: str = "SCHEDULED",
    start_at: str = PAST_START,
    end_at: str = PAST_END,
    we_owe_enabled: bool = True,
    product_ids: Optional[List[str]] = None,
    latest_finalization_id: Optional[str] = None,
    version: int = 1,
) -> None:
    """Seed one EVENT# row plus its locating pointer; the far-past window derives ENDED."""
    event: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"EVENT#{event_id}",
        "showAndSellId": event_id,
        "unitId": UNIT,
        "unitCampaignId": UC_ID,
        "locationName": "Community Hall",
        "startAt": start_at,
        "endAt": end_at,
        "status": status,
        "weOweEnabled": we_owe_enabled,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
        "version": version,
    }
    if product_ids is not None:
        event["productIds"] = product_ids
    if latest_finalization_id is not None:
        event["latestFinalizationId"] = latest_finalization_id
    tables.unit_campaign_ledger.put_item(Item=event)
    tables.unit_campaign_ledger.put_item(
        Item={"pk": f"EVENT_LOOKUP#{event_id}", "sk": "POINTER", "unitId": UNIT, "unitCampaignId": UC_ID}
    )


def _seed_balance(*, product: str = PRODUCT, kernel: int = 10, sold: int = 0, version: int = 5) -> None:
    """Seed the product's BAL# row in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{product}",
            "productId": product,
            "kernelPhysicalQty": kernel,
            "soldInPossessionQty": sold,
            "version": version,
            "updatedAt": SEED_TS,
        }
    )


def _seed_allocation(
    *,
    product: str = PRODUCT,
    event_id: str = EVENT_ID,
    status: str = "OPEN",
    allocated: int = 5,
    sold: int = 0,
    remaining: int = 5,
    version: int = 1,
) -> None:
    """Seed the product's ALLOC# row for one event."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"ALLOC#{product}#{event_id}",
            "productId": product,
            "showAndSellId": event_id,
            "unitCampaignId": UC_ID,
            "status": status,
            "allocatedQty": allocated,
            "soldQty": sold,
            "remainingQty": remaining,
            "version": version,
            "updatedAt": SEED_TS,
        }
    )


def _stored_line(product: str, immediate: int, owed: int, line_item_id: str = LINE_ITEM_ID) -> Dict[str, Any]:
    """One stored sale line in the snapshot shape the sale writes store."""
    return {
        "lineItemId": line_item_id,
        "productId": product,
        "productNameSnapshot": _NAMES[product],
        "unitPriceCentsSnapshot": _PRICES[product],
        "immediateQty": immediate,
        "weOweQty": owed,
        "subtotalCents": (immediate + owed) * _PRICES[product],
    }


def _arg_line(product: str, immediate: int, owed: int) -> Dict[str, Any]:
    """One incoming sale-line argument: the product id plus the two quantities."""
    return {"productId": product, "immediateQty": immediate, "weOweQty": owed}


def _seed_sale_row(
    *,
    sale_id: str = SALE_ID,
    event_id: str = EVENT_ID,
    status: str = "ACTIVE",
    sale_at: Optional[str] = SALE_TS,
    buyer_name: Optional[str] = "Sam Buyer",
    buyer_phone: Optional[str] = None,
    buyer_email: Optional[str] = None,
    payment_method_snapshot: Optional[Dict[str, Any]] = None,
    line_items: Optional[List[Dict[str, Any]]] = None,
    total_cents: Optional[int] = None,
    revision: Optional[int] = None,
    prior_revisions: Optional[List[Dict[str, Any]]] = None,
    version: int = 1,
) -> None:
    """Seed one SALE# row; a None argument omits that attribute entirely (the bare shape)."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"SALE#{event_id}#{sale_id}",
        "saleId": sale_id,
        "showAndSellId": event_id,
        "unitCampaignId": UC_ID,
        "status": status,
        "version": version,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if sale_at is not None:
        item["saleAt"] = sale_at
    if buyer_name is not None:
        item["buyerName"] = buyer_name
    if buyer_phone is not None:
        item["buyerPhone"] = buyer_phone
    if buyer_email is not None:
        item["buyerEmail"] = buyer_email
    if payment_method_snapshot is not None:
        item["paymentMethodSnapshot"] = payment_method_snapshot
    if line_items is not None:
        item["lineItems"] = line_items
    if total_cents is not None:
        item["totalCents"] = total_cents
    if revision is not None:
        item["revision"] = revision
    if prior_revisions is not None:
        item["priorRevisions"] = prior_revisions
    tables.unit_campaign_ledger.put_item(Item=item)


def _seed_obligation(
    *,
    we_owe_id: str = WE_OWE_ID,
    sale_id: str = SALE_ID,
    product: str = PRODUCT,
    status: str = "OPEN",
    original: int = 5,
    fulfilled: int = 0,
    remaining: int = 5,
    reserved: int = 0,
    cancelled: int = 0,
    version: int = 1,
    buyer_name: Optional[str] = "Sam Buyer",
    buyer_phone: Optional[str] = None,
    buyer_email: Optional[str] = None,
    line_item_id: str = LINE_ITEM_ID,
    fulfillments: Optional[List[Dict[str, Any]]] = None,
    close_reason: Optional[str] = None,
) -> None:
    """Seed one WE_OWE# obligation row tied to a sale, buyer snapshot included."""
    item: Dict[str, Any] = {
        "pk": LEDGER_PK,
        "sk": f"WE_OWE#{we_owe_id}",
        "weOweId": we_owe_id,
        "productId": product,
        "productNameSnapshot": _NAMES[product],
        "unitPriceCentsSnapshot": _PRICES[product],
        "lineItemId": line_item_id,
        "showAndSellId": EVENT_ID,
        "saleId": sale_id,
        "locationName": "Community Hall",
        "unitId": UNIT,
        "unitCampaignId": UC_ID,
        "status": status,
        "originalQty": original,
        "fulfilledQty": fulfilled,
        "cancelledQty": cancelled,
        "remainingQty": remaining,
        "reservedQty": reserved,
        "version": version,
        "createdAt": SEED_TS,
        "updatedAt": SEED_TS,
    }
    if buyer_name is not None:
        item["buyerName"] = buyer_name
    if buyer_phone is not None:
        item["buyerPhone"] = buyer_phone
    if buyer_email is not None:
        item["buyerEmail"] = buyer_email
    if fulfillments is not None:
        item["fulfillments"] = fulfillments
    if close_reason is not None:
        item["closeReason"] = close_reason
    tables.unit_campaign_ledger.put_item(Item=item)


def _prefix_rows(prefix: str) -> List[Dict[str, Any]]:
    """Every ledger row under the partition whose sort key starts with ``prefix``."""
    response = tables.unit_campaign_ledger.query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
        ExpressionAttributeValues={":pk": LEDGER_PK, ":p": prefix},
    )
    rows: List[Dict[str, Any]] = response.get("Items", [])
    return rows


def _sale_row(sale_id: str = SALE_ID, event_id: str = EVENT_ID) -> Optional[Dict[str, Any]]:
    """Read one stored SALE# row; None when missing."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": LEDGER_PK, "sk": f"SALE#{event_id}#{sale_id}"}
    ).get("Item")
    return item


def _sale_rows(event_id: str = EVENT_ID) -> List[Dict[str, Any]]:
    """Every SALE# row recorded for one event."""
    return _prefix_rows(f"SALE#{event_id}#")


def _balance_row(product: str = PRODUCT) -> Optional[Dict[str, Any]]:
    """Read the stored BAL# row for one product."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": LEDGER_PK, "sk": f"BAL#{product}"}
    ).get("Item")
    return item


def _allocation_row(product: str = PRODUCT, event_id: str = EVENT_ID) -> Optional[Dict[str, Any]]:
    """Read the stored ALLOC# row for one product and event."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": LEDGER_PK, "sk": f"ALLOC#{product}#{event_id}"}
    ).get("Item")
    return item


def _event_row(event_id: str = EVENT_ID) -> Optional[Dict[str, Any]]:
    """Read the stored EVENT# row."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": LEDGER_PK, "sk": f"EVENT#{event_id}"}
    ).get("Item")
    return item


def _owed_rows(sale_id: str = SALE_ID) -> List[Dict[str, Any]]:
    """Every WE_OWE# obligation row tied to one sale."""
    return [row for row in _prefix_rows("WE_OWE#") if row.get("saleId") == sale_id]


def _movements() -> List[Dict[str, Any]]:
    """Every MOV# ledger movement row of the partition."""
    return _prefix_rows("MOV#")


def _marker(operation: str, scope: str) -> Optional[Dict[str, Any]]:
    """Read one idempotency marker row; None when the write never committed."""
    item: Optional[Dict[str, Any]] = tables.unit_campaign_ledger.get_item(
        Key={"pk": f"IDEM#{DB_CALLER}#{operation}#{scope}", "sk": "IDEM"}
    ).get("Item")
    return item


def _create_args(**overrides: Any) -> Dict[str, Any]:
    """A valid create payload: one immediate-widget line, CASH, event version 1."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "lineItems": [_arg_line(PRODUCT, 2, 0)],
        "paymentMethodCode": "CASH",
        "expectedEventVersion": 1,
        "idempotencyKey": "create-1",
    }
    args.update(overrides)
    return args


def _correct_args(sale_id: str = SALE_ID, **overrides: Any) -> Dict[str, Any]:
    """A valid correct payload: sale version 1, event version 1, a reason, a buyer name."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "saleId": sale_id,
        "lineItems": [_arg_line(PRODUCT, 3, 0)],
        "paymentMethodCode": "CASH",
        "buyerName": "Sam Buyer",
        "reason": REASON,
        "expectedSaleVersion": 1,
        "expectedEventVersion": 1,
        "idempotencyKey": "correct-1",
    }
    args.update(overrides)
    return args


def _void_args(sale_id: str = SALE_ID, **overrides: Any) -> Dict[str, Any]:
    """A valid void payload: sale version 1, event version 1, a reason."""
    args: Dict[str, Any] = {
        "showAndSellId": EVENT_ID,
        "saleId": sale_id,
        "reason": "Buyer cancelled the order",
        "expectedSaleVersion": 1,
        "expectedEventVersion": 1,
        "idempotencyKey": "void-1",
    }
    args.update(overrides)
    return args


class TestCreateShowAndSellSale:
    def test_immediate_only_sale_lands_every_layer(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(product_ids=[OTHER_PRODUCT])
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        view = ops.create_show_and_sell_sale(_create_args(), ADMIN_SUB)
        assert view["status"] == "ACTIVE"
        assert view["revision"] == 1
        assert view["version"] == 1
        assert view["totalCents"] == 3000
        assert view["paymentMethodSnapshot"] == _CASH_SNAPSHOT
        assert view["buyerName"] is None
        assert view["buyerPhone"] is None
        assert view["buyerEmail"] is None
        assert view["voidedByAccountId"] is None
        assert view["voidedAt"] is None
        assert view["voidReason"] is None
        assert view["priorRevisions"] == []
        assert view["enteredByAccountId"] == DB_CALLER
        assert view["showAndSellId"] == EVENT_ID
        assert view["unitCampaignId"] == UC_ID
        _assert_canonical_ts(view["saleAt"])
        _assert_canonical_ts(view["createdAt"])
        _assert_uuid(view["saleId"])
        _assert_uuid(view["lineItems"][0]["lineItemId"])
        assert view["lineItems"][0]["productId"] == PRODUCT
        assert view["lineItems"][0]["productNameSnapshot"] == "Widget"
        assert view["lineItems"][0]["unitPriceCentsSnapshot"] == PRICE_CENTS
        assert view["lineItems"][0]["immediateQty"] == 2
        assert view["lineItems"][0]["weOweQty"] == 0
        assert view["lineItems"][0]["subtotalCents"] == 3000
        sale_id = view["saleId"]
        row = _sale_row(sale_id)
        assert row is not None
        assert row["status"] == "ACTIVE"
        assert row["revision"] == 1
        assert row["version"] == 1
        assert row["totalCents"] == 3000
        assert _owed_rows(sale_id) == []
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 8
        assert balance["soldInPossessionQty"] == 0
        assert balance["version"] == 6
        _assert_canonical_ts(balance["updatedAt"])
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["status"] == "OPEN"
        assert allocation["soldQty"] == 2
        assert allocation["remainingQty"] == 3
        assert allocation["version"] == 2
        _assert_canonical_ts(allocation["updatedAt"])
        movements = _movements()
        assert len(movements) == 1
        movement = movements[0]
        assert movement["movementType"] == "EVENT_SALE"
        assert movement["productId"] == PRODUCT
        assert movement["physicalDelta"] == -2
        assert movement["soldInPossessionDelta"] == 0
        assert movement["councilOnOrderDelta"] == 0
        assert movement["custodyDelta"] == 0
        assert "reason" not in movement  # a create carries no reason tag
        assert movement["showAndSellId"] == EVENT_ID
        assert movement["actorAccountId"] == DB_CALLER
        assert movement["idempotencyKey"] == "create-1"
        assert movement["unitCampaignId"] == UC_ID
        _assert_uuid(movement["movementId"])
        _assert_canonical_ts(movement["occurredAt"])
        event = _event_row()
        assert event is not None
        assert event["version"] == 2
        assert event["productIds"] == [OTHER_PRODUCT, PRODUCT]
        marker = _marker("createShowAndSellSale", "create-1")
        assert marker is not None
        assert marker["resultId"] == sale_id
        assert isinstance(marker["resultPayload"], dict)

    def test_mixed_sale_mints_obligation_and_pointer(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        args = _create_args(
            lineItems=[_arg_line(PRODUCT, 2, 3)],
            buyerName="Sam Buyer",
            buyerPhone="+15551234567",
            buyerEmail="sam@example.com",
            idempotencyKey="create-2",
        )
        view = ops.create_show_and_sell_sale(args, ADMIN_SUB)
        assert view["totalCents"] == 7500
        sale_id = view["saleId"]
        owed = _owed_rows(sale_id)
        assert len(owed) == 1
        obligation = owed[0]
        assert obligation["productId"] == PRODUCT
        assert obligation["productNameSnapshot"] == "Widget"
        assert obligation["unitPriceCentsSnapshot"] == PRICE_CENTS
        assert obligation["lineItemId"] == view["lineItems"][0]["lineItemId"]
        assert obligation["showAndSellId"] == EVENT_ID
        assert obligation["saleId"] == sale_id
        assert obligation["locationName"] == "Community Hall"
        assert obligation["unitId"] == UNIT
        assert obligation["unitCampaignId"] == UC_ID
        assert obligation["buyerName"] == "Sam Buyer"
        assert obligation["buyerPhone"] == "+15551234567"
        assert obligation["buyerEmail"] == "sam@example.com"
        assert obligation["originalQty"] == 3
        assert obligation["fulfilledQty"] == 0
        assert obligation["cancelledQty"] == 0
        assert obligation["remainingQty"] == 3
        assert obligation["reservedQty"] == 0
        assert obligation["uncoveredQty"] == 3
        assert obligation["status"] == "OPEN"
        assert obligation["closeReason"] is None
        assert obligation["fulfillments"] == []
        assert obligation["version"] == 1
        _assert_uuid(obligation["weOweId"])
        _assert_canonical_ts(obligation["createdAt"])
        pointer = tables.unit_campaign_ledger.get_item(
            Key={"pk": f"WE_OWE_LOOKUP#{obligation['weOweId']}", "sk": "POINTER"}
        ).get("Item")
        assert pointer is not None
        assert pointer["weOweId"] == obligation["weOweId"]
        assert pointer["unitId"] == UNIT
        assert pointer["unitCampaignId"] == UC_ID
        assert pointer["showAndSellId"] == EVENT_ID
        assert pointer["saleId"] == sale_id
        assert pointer["lineItemId"] == view["lineItems"][0]["lineItemId"]
        assert pointer["version"] == 1
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 8
        assert balance["version"] == 6
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["soldQty"] == 2
        assert allocation["remainingQty"] == 3
        assert len(_movements()) == 1

    def test_owed_sale_without_buyer_name_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance()
        _seed_allocation()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.create_show_and_sell_sale(
                _create_args(lineItems=[_arg_line(PRODUCT, 1, 2)], idempotencyKey="create-3"), ADMIN_SUB
            ),
        )
        assert error.message == "Buyer name is required when the sale carries We Owe quantity"
        assert _prefix_rows("SALE#") == []
        assert _prefix_rows("WE_OWE#") == []

    def test_payment_method_snapshots(self, dynamodb_table: Any) -> None:
        _seed_unit_stack(
            payment_methods=[
                {"paymentMethodId": "scan-pay", "displayName": "Scan & Pay", "isActive": True},
                {"paymentMethodId": "old-scan", "displayName": "Old Scan", "isActive": False},
            ]
        )
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        first = ops.create_show_and_sell_sale(
            _create_args(lineItems=[_arg_line(PRODUCT, 1, 0)], paymentMethodCode="scan-pay", idempotencyKey="pay-1"),
            ADMIN_SUB,
        )
        assert first["paymentMethodSnapshot"] == {
            "methodCode": "scan-pay",
            "displayName": "Scan & Pay",
            "otherDetails": None,
        }
        second = ops.create_show_and_sell_sale(
            _create_args(
                lineItems=[_arg_line(PRODUCT, 1, 0)],
                paymentMethodCode="OTHER",
                otherDetails="Gift card received",
                expectedEventVersion=2,
                idempotencyKey="pay-2",
            ),
            ADMIN_SUB,
        )
        assert second["paymentMethodSnapshot"] == {
            "methodCode": "OTHER",
            "displayName": "Other",
            "otherDetails": "Gift card received",
        }
        assert len(_sale_rows()) == 2
        assert len(_movements()) == 2
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 8
        assert balance["version"] == 7

    def test_offset_sale_at_is_canonicalized_to_utc(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance()
        _seed_allocation()
        view = ops.create_show_and_sell_sale(_create_args(saleAt="2000-01-10T11:30:00+02:00"), ADMIN_SUB)
        assert view["saleAt"] == "2000-01-10T09:30:00.000000Z"
        row = _sale_row(view["saleId"])
        assert row is not None
        assert row["saleAt"] == "2000-01-10T09:30:00.000000Z"

    def test_out_of_window_sale_at_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance()
        _seed_allocation()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops.create_show_and_sell_sale(_create_args(saleAt="2026-06-01T00:00:00Z"), ADMIN_SUB),
        )
        assert error.message == "saleAt must fall within the event window"
        event = _event_row()
        assert event is not None
        assert event["version"] == 1  # the refusal landed before any write

    def test_omitted_sale_at_clamps_into_the_event_window(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()  # the far-past window derives ENDED
        _seed_balance()
        _seed_allocation()
        view = ops.create_show_and_sell_sale(_create_args(), ADMIN_SUB)
        assert view["saleAt"] == PAST_END  # the clock-minted now clamps to the window's end
        row = _sale_row(view["saleId"])
        assert row is not None
        assert row["saleAt"] == PAST_END

    def test_reopened_event_releases_allocation_and_refuses_thin_stock(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(status="REOPENED", latest_finalization_id="fin-1")
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        view = ops.create_show_and_sell_sale(_create_args(), ADMIN_SUB)
        assert view["status"] == "ACTIVE"
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["status"] == "RELEASED"
        assert allocation["remainingQty"] == 0
        assert allocation["soldQty"] == 2
        assert allocation["releasedQty"] == 5
        assert allocation["version"] == 2
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 8
        assert balance["version"] == 6
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.create_show_and_sell_sale(
                _create_args(lineItems=[_arg_line(PRODUCT, 9, 0)], idempotencyKey="create-6b"), ADMIN_SUB
            ),
        )
        assert error.message == "Insufficient sellable kernel stock for immediate handoff"
        assert len(_sale_rows()) == 1
        balance_again = _balance_row()
        assert balance_again is not None
        assert balance_again["kernelPhysicalQty"] == 8
        assert balance_again["version"] == 6

    def test_insufficient_sellable_stock_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=3, sold=0, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.create_show_and_sell_sale(_create_args(lineItems=[_arg_line(PRODUCT, 4, 0)]), ADMIN_SUB),
        )
        assert error.message == "Insufficient sellable kernel stock for immediate handoff"
        assert _prefix_rows("SALE#") == []
        assert _prefix_rows("MOV#") == []
        assert _marker("createShowAndSellSale", "create-1") is None
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 3
        assert balance["version"] == 5

    def test_allocation_guards_refuse_missing_released_and_thin(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(event_id="evt-miss")
        _seed_event(event_id="evt-released")
        _seed_event(event_id="evt-thin")
        _seed_balance()
        _seed_allocation(event_id="evt-released", status="RELEASED", allocated=5, sold=5, remaining=0, version=1)
        _seed_allocation(event_id="evt-thin", status="OPEN", allocated=5, sold=4, remaining=1, version=1)
        for event_id, key in (("evt-miss", "guard-1"), ("evt-released", "guard-2"), ("evt-thin", "guard-3")):
            error = _expect_app_error(
                ErrorCode.CONFLICT,
                lambda event_id=event_id, key=key: ops.create_show_and_sell_sale(
                    _create_args(showAndSellId=event_id, idempotencyKey=key), ADMIN_SUB
                ),
            )
            assert error.message == "Insufficient event allocation for immediate handoff"
        assert _prefix_rows("SALE#") == []
        assert _prefix_rows("MOV#") == []

    def test_we_owe_disabled_event_refuses_owed_lines(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(we_owe_enabled=False)
        _seed_balance()
        _seed_allocation()
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.create_show_and_sell_sale(
                _create_args(lineItems=[_arg_line(PRODUCT, 1, 3)], buyerName="Sam Buyer"), ADMIN_SUB
            ),
        )
        assert error.message == "We Owe is disabled for this Show & Sell"
        assert _prefix_rows("SALE#") == []

    def test_finalized_event_refuses_sales(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(status="FINALIZED")
        _seed_balance()
        _seed_allocation()
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.create_show_and_sell_sale(_create_args(), ADMIN_SUB),
        )
        assert error.message == "Sales cannot be recorded while the Show & Sell event is FINALIZED"
        assert _prefix_rows("SALE#") == []

    def test_scheduled_event_refuses_sales(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(start_at=FAR_FUTURE, end_at=FAR_END)
        _seed_balance()
        _seed_allocation()
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.create_show_and_sell_sale(_create_args(), ADMIN_SUB),
        )
        assert error.message == "Sales cannot be recorded while the Show & Sell event is SCHEDULED"
        assert _prefix_rows("SALE#") == []

    def test_stale_event_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(version=2)
        _seed_balance()
        _seed_allocation()
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.create_show_and_sell_sale(_create_args(expectedEventVersion=1), ADMIN_SUB),
        )
        assert error.message == "Concurrent modification conflict"
        assert _prefix_rows("SALE#") == []
        assert _marker("createShowAndSellSale", "create-1") is None
        event = _event_row()
        assert event is not None
        assert event["version"] == 2

    def test_outsider_caller_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance()
        _seed_allocation()
        error = _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: ops.create_show_and_sell_sale(_create_args(), OUTSIDER_SUB),
        )
        assert error.message == "Unit not found"  # no GRANT row for the outsider
        assert _marker("createShowAndSellSale", "create-1") is None

    def test_replay_returns_the_stored_result(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(product_ids=[OTHER_PRODUCT])
        _seed_balance()
        _seed_allocation()
        args = _create_args()
        first = ops.create_show_and_sell_sale(args, ADMIN_SUB)
        second = ops.create_show_and_sell_sale(args, ADMIN_SUB)
        assert second == first  # the marker replay round-trips the stored view
        assert len(_sale_rows()) == 1
        balance = _balance_row()
        assert balance is not None
        assert balance["version"] == 6
        assert len(_movements()) == 1


class TestCorrectShowAndSellSale:
    def test_correction_grows_immediate_stock_and_freezes_a_revision(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        _seed_sale_row(
            sale_at=SALE_TS,
            buyer_name="Sam Buyer",
            payment_method_snapshot=_CASH_SNAPSHOT,
            line_items=[_stored_line(PRODUCT, 2, 0)],
            total_cents=3000,
            revision=1,
        )
        view = ops.correct_show_and_sell_sale(_correct_args(lineItems=[_arg_line(PRODUCT, 3, 0)]), ADMIN_SUB)
        assert view["revision"] == 2
        assert view["version"] == 2
        assert view["totalCents"] == 4500
        assert view["saleAt"] == SALE_TS  # omitted from the correction: the stored value survives
        assert view["lineItems"][0]["lineItemId"] == LINE_ITEM_ID  # kept through the correction
        assert view["lineItems"][0]["immediateQty"] == 3
        prior = view["priorRevisions"][0]
        assert prior["revision"] == 1
        assert prior["saleAt"] == SALE_TS
        assert prior["buyerName"] == "Sam Buyer"
        assert prior["buyerPhone"] is None
        assert prior["buyerEmail"] is None
        assert prior["paymentMethodSnapshot"] == _CASH_SNAPSHOT
        assert len(prior["lineItems"]) == 1
        assert prior["lineItems"][0]["immediateQty"] == 2
        assert prior["totalCents"] == 3000
        assert prior["reason"] == REASON
        assert prior["editedByAccountId"] == DB_CALLER
        _assert_canonical_ts(prior["editedAt"])
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 9
        assert balance["soldInPossessionQty"] == 0
        assert balance["version"] == 6
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["soldQty"] == 1
        assert allocation["remainingQty"] == 4
        assert allocation["version"] == 2
        movements = _movements()
        assert len(movements) == 1
        assert movements[0]["movementType"] == "EVENT_SALE_CORRECTION"
        assert movements[0]["physicalDelta"] == -1
        assert movements[0]["reason"] == REASON
        event = _event_row()
        assert event is not None
        assert event["version"] == 2

    def test_correction_shrinks_and_moves_the_sale_at(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=3, remaining=2, version=1)
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 3, 0)], total_cents=4500, revision=1)
        view = ops.correct_show_and_sell_sale(
            _correct_args(lineItems=[_arg_line(PRODUCT, 1, 0)], saleAt="2000-01-10T11:00:00Z"), ADMIN_SUB
        )
        assert view["saleAt"] == "2000-01-10T11:00:00.000000Z"
        assert view["totalCents"] == 1500
        assert view["revision"] == 2
        assert view["version"] == 2
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 12
        assert balance["version"] == 6
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["soldQty"] == 1  # max(0, 3 - 2)
        assert allocation["remainingQty"] == 4  # 2 - (-2)
        assert allocation["version"] == 2
        movements = _movements()
        assert len(movements) == 1
        assert movements[0]["movementType"] == "EVENT_SALE_CORRECTION"
        assert movements[0]["physicalDelta"] == 2
        assert movements[0]["reason"] == REASON

    def test_correction_adds_lines_and_mints_a_new_obligation(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_balance(product=ALPHA_PRODUCT, kernel=10, sold=0, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        _seed_allocation(product=ALPHA_PRODUCT, status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 2, 0)], total_cents=3000, revision=1)
        view = ops.correct_show_and_sell_sale(
            _correct_args(
                lineItems=[
                    _arg_line(PRODUCT, 2, 0),
                    _arg_line(OTHER_PRODUCT, 0, 2),
                    _arg_line(ALPHA_PRODUCT, 1, 0),
                ],
                buyerName="Sam Buyer",
            ),
            ADMIN_SUB,
        )
        assert view["revision"] == 2
        assert view["version"] == 2
        assert view["totalCents"] == 8100
        assert len(view["lineItems"]) == 3
        by_product = {line["productId"]: line for line in view["lineItems"]}
        assert by_product[PRODUCT]["lineItemId"] == LINE_ITEM_ID  # the unchanged line keeps its id
        _assert_uuid(by_product[OTHER_PRODUCT]["lineItemId"])
        _assert_uuid(by_product[ALPHA_PRODUCT]["lineItemId"])
        assert view["priorRevisions"][0]["totalCents"] == 3000
        assert len(view["priorRevisions"][0]["lineItems"]) == 1
        owed = _owed_rows(SALE_ID)
        assert len(owed) == 1
        obligation = owed[0]
        assert obligation["productId"] == OTHER_PRODUCT
        assert obligation["productNameSnapshot"] == "Gadget"
        assert obligation["unitPriceCentsSnapshot"] == OTHER_PRICE_CENTS
        assert obligation["originalQty"] == 2
        assert obligation["remainingQty"] == 2
        assert obligation["reservedQty"] == 0
        assert obligation["uncoveredQty"] == 2
        assert obligation["status"] == "OPEN"
        assert obligation["version"] == 1
        assert obligation["lineItemId"] == by_product[OTHER_PRODUCT]["lineItemId"]
        pointer = tables.unit_campaign_ledger.get_item(
            Key={"pk": f"WE_OWE_LOOKUP#{obligation['weOweId']}", "sk": "POINTER"}
        ).get("Item")
        assert pointer is not None
        assert pointer["saleId"] == SALE_ID
        assert pointer["lineItemId"] == obligation["lineItemId"]
        # The unchanged product keeps its ledger rows; the new immediate line moves its own.
        untouched_balance = _balance_row()
        assert untouched_balance is not None
        assert untouched_balance["kernelPhysicalQty"] == 10
        assert untouched_balance["version"] == 5
        untouched_alloc = _allocation_row()
        assert untouched_alloc is not None
        assert untouched_alloc["version"] == 1
        alpha_balance = _balance_row(product=ALPHA_PRODUCT)
        assert alpha_balance is not None
        assert alpha_balance["kernelPhysicalQty"] == 9
        assert alpha_balance["version"] == 6
        alpha_alloc = _allocation_row(product=ALPHA_PRODUCT)
        assert alpha_alloc is not None
        assert alpha_alloc["soldQty"] == 1
        assert alpha_alloc["remainingQty"] == 4
        assert alpha_alloc["version"] == 2
        movements = _movements()
        assert len(movements) == 1
        assert movements[0]["movementType"] == "EVENT_SALE_CORRECTION"
        assert movements[0]["productId"] == ALPHA_PRODUCT
        assert movements[0]["physicalDelta"] == -1
        assert movements[0]["reason"] == REASON
        event = _event_row()
        assert event is not None
        assert event["version"] == 2
        assert event["productIds"] == [ALPHA_PRODUCT, OTHER_PRODUCT, PRODUCT]

    def test_correction_reducing_we_owe_releases_reserved_stock(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=10, sold=4, version=5)
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 1, 5)], total_cents=9000, revision=1)
        _seed_obligation(status="OPEN", original=5, fulfilled=0, remaining=5, reserved=4, version=1)
        # A second sale's obligation must not ride this correction's owe writes.
        _seed_obligation(we_owe_id="we-owe-2", sale_id="sale-2", product=OTHER_PRODUCT)
        view = ops.correct_show_and_sell_sale(
            _correct_args(
                lineItems=[_arg_line(PRODUCT, 1, 2)],
                buyerName="Sam Buyer",
                reason="Buyer only owes two now",
                idempotencyKey="correct-4",
            ),
            ADMIN_SUB,
        )
        assert view["revision"] == 2
        assert view["version"] == 2
        assert view["totalCents"] == 4500
        owed = _owed_rows(SALE_ID)
        assert len(owed) == 1  # the other sale's obligation stays out
        obligation = owed[0]
        assert obligation["originalQty"] == 5
        assert obligation["fulfilledQty"] == 0
        assert obligation["remainingQty"] == 2
        assert obligation["reservedQty"] == 2  # min(reserved, remaining)
        assert obligation["uncoveredQty"] == 0
        assert obligation["cancelledQty"] == 3
        assert obligation["status"] == "OPEN"
        assert obligation["closeReason"] is None
        assert obligation["buyerName"] == "Sam Buyer"
        assert obligation["version"] == 2
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 10  # no immediate delta: the kernel stands
        assert balance["soldInPossessionQty"] == 2
        assert balance["version"] == 6
        assert _allocation_row() is None  # delta zero never rewrites an allocation
        movements = _movements()
        assert len(movements) == 1
        assert movements[0]["movementType"] == "WE_OWE_RELEASE"
        assert movements[0]["physicalDelta"] == 0
        assert movements[0]["soldInPossessionDelta"] == -2
        assert movements[0]["reason"] == "Buyer only owes two now"

    def test_correction_closing_an_obligation_keeps_the_stored_buyer_name(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_sale_row(buyer_name="Sam Buyer", line_items=[_stored_line(PRODUCT, 1, 3)], total_cents=6000, revision=1)
        _seed_obligation(status="OPEN", original=3, fulfilled=0, remaining=3, reserved=0, version=1)
        view = ops.correct_show_and_sell_sale(
            _correct_args(lineItems=[_arg_line(PRODUCT, 1, 0)], buyerName=None, idempotencyKey="correct-5"),
            ADMIN_SUB,
        )
        assert view["revision"] == 2
        assert view["version"] == 2
        assert view["totalCents"] == 1500
        assert view["buyerName"] is None  # the correction carries no buyer name
        assert view["priorRevisions"][0]["buyerName"] == "Sam Buyer"
        obligation = _owed_rows(SALE_ID)[0]
        assert obligation["status"] == "CLOSED"
        assert obligation["closeReason"] == "CANCELLED"
        assert obligation["cancelledQty"] == 3
        assert obligation["remainingQty"] == 0
        assert obligation["reservedQty"] == 0
        assert obligation["uncoveredQty"] == 0
        assert obligation["buyerName"] == "Sam Buyer"  # kept from the stored row
        assert obligation["version"] == 2
        assert _movements() == []  # nothing moved: the delta and the release are both zero
        balance = _balance_row()
        assert balance is not None
        assert balance["version"] == 5  # untouched
        assert _allocation_row() is None

    def test_correction_closing_a_fulfilled_obligation(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=10, sold=1, version=5)
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 2, 2)], total_cents=6000, revision=1)
        _seed_obligation(
            status="OPEN",
            original=5,
            fulfilled=2,
            remaining=3,
            reserved=1,
            version=1,
            fulfillments=[{"fulfillmentId": "ful-1", "quantity": 2}],
        )
        view = ops.correct_show_and_sell_sale(
            _correct_args(
                lineItems=[_arg_line(PRODUCT, 2, 2)],
                buyerName="Sam Buyer",
                reason="Buyer picked the items up",
                idempotencyKey="correct-6",
            ),
            ADMIN_SUB,
        )
        assert view["totalCents"] == 6000
        obligation = _owed_rows(SALE_ID)[0]
        assert obligation["status"] == "CLOSED"
        assert obligation["closeReason"] == "FULFILLED"
        assert obligation["cancelledQty"] == 3
        assert obligation["remainingQty"] == 0
        assert obligation["reservedQty"] == 0
        assert obligation["uncoveredQty"] == 0
        assert obligation["buyerName"] == "Sam Buyer"
        assert obligation["fulfillments"] == [{"fulfillmentId": "ful-1", "quantity": 2}]
        assert obligation["version"] == 2
        balance = _balance_row()
        assert balance is not None
        assert balance["soldInPossessionQty"] == 0
        assert balance["version"] == 6
        movements = _movements()
        assert len(movements) == 1
        assert movements[0]["movementType"] == "WE_OWE_RELEASE"
        assert movements[0]["physicalDelta"] == 0
        assert movements[0]["soldInPossessionDelta"] == -1
        assert movements[0]["reason"] == "Buyer picked the items up"

    def test_correction_below_the_fulfilled_floor_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance()
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 1, 5)], total_cents=9000, revision=1)
        _seed_obligation(status="OPEN", original=5, fulfilled=3, remaining=2, reserved=0, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.correct_show_and_sell_sale(
                _correct_args(lineItems=[_arg_line(PRODUCT, 1, 1)], buyerName="Sam Buyer"), ADMIN_SUB
            ),
        )
        assert error.message == "Cannot reduce We Owe quantity below already-fulfilled quantity"
        obligation = _owed_rows(SALE_ID)[0]
        assert obligation["version"] == 1  # untouched
        row = _sale_row()
        assert row is not None
        assert row["version"] == 1  # untouched
        assert _movements() == []
        assert _marker("correctShowAndSellSale", "correct-1") is None

    def test_correcting_a_voided_sale_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_sale_row(status="VOIDED")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.correct_show_and_sell_sale(_correct_args(), ADMIN_SUB),
        )
        assert error.message == "Sale is not ACTIVE"

    def test_stale_sale_version_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_sale_row(version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.correct_show_and_sell_sale(_correct_args(expectedSaleVersion=0), ADMIN_SUB),
        )
        assert error.message == "Sale version changed; re-read and retry"

    def test_stale_event_version_conflicts(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(version=2)
        _seed_balance()
        _seed_allocation()
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 2, 0)], total_cents=3000, revision=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.correct_show_and_sell_sale(_correct_args(), ADMIN_SUB),
        )
        assert error.message == "Concurrent modification conflict"
        row = _sale_row()
        assert row is not None
        assert row["version"] == 1  # the whole transaction rolled back
        assert _marker("correctShowAndSellSale", "correct-1") is None

    def test_replay_returns_the_stored_result(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance()
        _seed_allocation()
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 2, 0)], total_cents=3000, revision=1)
        args = _correct_args()
        first = ops.correct_show_and_sell_sale(args, ADMIN_SUB)
        second = ops.correct_show_and_sell_sale(args, ADMIN_SUB)
        assert second == first
        row = _sale_row()
        assert row is not None
        assert row["version"] == 2
        balance = _balance_row()
        assert balance is not None
        assert balance["version"] == 6
        assert len(_movements()) == 1

    def test_correction_may_keep_an_inactive_payment_method(self, dynamodb_table: Any) -> None:
        _seed_unit_stack(
            payment_methods=[{"paymentMethodId": "old-scan", "displayName": "Old Scan", "isActive": False}]
        )
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        _seed_sale_row(
            payment_method_snapshot={"methodCode": "old-scan", "displayName": "Old Scan", "otherDetails": None},
            line_items=[_stored_line(PRODUCT, 1, 0)],
            total_cents=1500,
            revision=1,
        )
        view = ops.correct_show_and_sell_sale(
            _correct_args(
                lineItems=[_arg_line(PRODUCT, 1, 0)],
                paymentMethodCode="old-scan",
                idempotencyKey="correct-12",
            ),
            ADMIN_SUB,
        )
        assert view["revision"] == 2
        assert view["version"] == 2
        assert view["totalCents"] == 1500
        assert view["paymentMethodSnapshot"] == {
            "methodCode": "old-scan",
            "displayName": "Old Scan",
            "otherDetails": None,
        }
        balance = _balance_row()
        assert balance is not None
        assert balance["version"] == 5  # no delta, no release: untouched
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["version"] == 1  # untouched
        assert _movements() == []

    def test_correcting_a_bare_sale_row_fills_every_snapshot(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=10, sold=0, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        _seed_sale_row(
            sale_at=None,
            buyer_name=None,
            payment_method_snapshot=None,
            line_items=None,
            total_cents=None,
            revision=None,
            prior_revisions=None,
        )
        view = ops.correct_show_and_sell_sale(
            _correct_args(lineItems=[_arg_line(PRODUCT, 1, 0)], buyerName=None, idempotencyKey="correct-13"),
            ADMIN_SUB,
        )
        assert view["revision"] == 1  # the bare row carried revision 0
        assert view["version"] == 2
        assert view["totalCents"] == 1500
        _assert_canonical_ts(view["saleAt"])  # minted from the clock
        assert view["buyerName"] is None
        assert view["paymentMethodSnapshot"] == _CASH_SNAPSHOT
        _assert_uuid(view["lineItems"][0]["lineItemId"])  # minted, not kept
        prior = view["priorRevisions"][0]
        assert prior["revision"] == 0
        assert prior["saleAt"] == ""
        assert prior["lineItems"] == []
        assert prior["paymentMethodSnapshot"] is None
        assert prior["totalCents"] == 0
        assert prior["buyerName"] is None
        assert prior["reason"] == REASON
        assert prior["editedByAccountId"] == DB_CALLER
        _assert_canonical_ts(prior["editedAt"])
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 9
        assert balance["version"] == 6
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["soldQty"] == 1
        assert allocation["remainingQty"] == 4
        assert allocation["version"] == 2
        movements = _movements()
        assert len(movements) == 1
        assert movements[0]["movementType"] == "EVENT_SALE_CORRECTION"
        assert movements[0]["physicalDelta"] == -1
        assert movements[0]["reason"] == REASON
        event = _event_row()
        assert event is not None
        assert event["version"] == 2


class TestVoidShowAndSellSale:
    def test_void_restores_stock_and_cancels_obligations(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=8, sold=2, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=2, remaining=3, version=1)
        _seed_sale_row(
            sale_at=SALE_TS,
            buyer_name="Sam Buyer",
            payment_method_snapshot=_CASH_SNAPSHOT,
            line_items=[_stored_line(PRODUCT, 2, 3)],
            total_cents=7500,
            revision=1,
        )
        _seed_obligation(status="OPEN", original=3, fulfilled=0, remaining=3, reserved=2, version=1)
        view = ops.void_show_and_sell_sale(_void_args(), ADMIN_SUB)
        assert view["status"] == "VOIDED"
        assert view["voidedByAccountId"] == DB_CALLER
        _assert_canonical_ts(view["voidedAt"])
        assert view["voidReason"] == "Buyer cancelled the order"
        assert view["version"] == 2
        assert view["revision"] == 1
        assert view["totalCents"] == 7500
        obligation = _owed_rows(SALE_ID)[0]
        assert obligation["status"] == "CLOSED"
        assert obligation["closeReason"] == "CANCELLED"
        assert obligation["cancelledQty"] == 3
        assert obligation["remainingQty"] == 0
        assert obligation["reservedQty"] == 0
        assert obligation["uncoveredQty"] == 0
        assert obligation["buyerName"] == "Sam Buyer"
        assert obligation["version"] == 2
        _assert_canonical_ts(obligation["updatedAt"])
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 10
        assert balance["soldInPossessionQty"] == 0
        assert balance["version"] == 6
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["status"] == "OPEN"
        assert allocation["soldQty"] == 0
        assert allocation["remainingQty"] == 5
        assert allocation["version"] == 2
        movements = _movements()
        assert len(movements) == 2  # the stock restore and the reservation release
        by_type = {movement["movementType"]: movement for movement in movements}
        assert by_type["EVENT_SALE_VOID"]["physicalDelta"] == 2
        assert by_type["EVENT_SALE_VOID"]["soldInPossessionDelta"] == 0
        assert by_type["EVENT_SALE_VOID"]["reason"] == "Buyer cancelled the order"
        assert by_type["WE_OWE_RELEASE"]["physicalDelta"] == 0
        assert by_type["WE_OWE_RELEASE"]["soldInPossessionDelta"] == -2
        assert by_type["WE_OWE_RELEASE"]["reason"] == "Buyer cancelled the order"
        for movement in movements:
            _assert_uuid(movement["movementId"])
            _assert_canonical_ts(movement["occurredAt"])
            assert movement["showAndSellId"] == EVENT_ID
            assert movement["actorAccountId"] == DB_CALLER
            assert movement["idempotencyKey"] == "void-1"
        event = _event_row()
        assert event is not None
        assert event["version"] == 2
        marker = _marker("voidShowAndSellSale", "void-1")
        assert marker is not None
        assert marker["resultId"] == SALE_ID

    def test_voiding_a_sale_with_fulfilled_we_owe_items_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 2, 3)], total_cents=7500, revision=1)
        _seed_obligation(status="OPEN", original=3, fulfilled=2, remaining=1, reserved=0, version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.void_show_and_sell_sale(_void_args(), ADMIN_SUB),
        )
        assert error.message == "Cannot void a sale with fulfilled We Owe items"
        row = _sale_row()
        assert row is not None
        assert row["version"] == 1
        obligation = _owed_rows(SALE_ID)[0]
        assert obligation["version"] == 1
        assert _movements() == []
        assert _marker("voidShowAndSellSale", "void-1") is None

    def test_voiding_a_voided_sale_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_sale_row(status="VOIDED")
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.void_show_and_sell_sale(_void_args(), ADMIN_SUB),
        )
        assert error.message == "Sale is not ACTIVE"

    def test_stale_sale_version_is_refused(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_sale_row(version=1)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops.void_show_and_sell_sale(_void_args(expectedSaleVersion=0), ADMIN_SUB),
        )
        assert error.message == "Sale version changed; re-read and retry"

    def test_replay_returns_the_stored_result(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=8, sold=2, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=2, remaining=3, version=1)
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 2, 3)], total_cents=7500, revision=1)
        _seed_obligation(status="OPEN", original=3, fulfilled=0, remaining=3, reserved=2, version=1)
        args = _void_args()
        first = ops.void_show_and_sell_sale(args, ADMIN_SUB)
        second = ops.void_show_and_sell_sale(args, ADMIN_SUB)
        assert second == first
        row = _sale_row()
        assert row is not None
        assert row["version"] == 2
        obligation = _owed_rows(SALE_ID)[0]
        assert obligation["version"] == 2
        assert len(_movements()) == 2

    def test_voiding_a_post_finalized_sale_without_an_allocation(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(status="REOPENED", latest_finalization_id="fin-1")
        _seed_balance(kernel=8, sold=0, version=5)
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 2, 0)], total_cents=3000, revision=1)
        view = ops.void_show_and_sell_sale(_void_args(), ADMIN_SUB)
        assert view["status"] == "VOIDED"
        assert view["version"] == 2
        assert _allocation_row() is None  # the guard never minted one
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 10
        assert balance["version"] == 6
        movements = _movements()
        assert len(movements) == 1
        assert movements[0]["movementType"] == "EVENT_SALE_VOID"
        assert movements[0]["physicalDelta"] == 2
        assert movements[0]["reason"] == "Buyer cancelled the order"
        event = _event_row()
        assert event is not None
        assert event["version"] == 2

    def test_converting_we_owe_to_immediate_uses_released_reserved_stock(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=2, sold=2, version=5)
        _seed_allocation(status="OPEN", allocated=5, sold=0, remaining=5, version=1)
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 0, 2)], total_cents=3000, revision=1)
        _seed_obligation(status="OPEN", original=2, fulfilled=0, remaining=2, reserved=2, version=1)
        view = ops.correct_show_and_sell_sale(
            _correct_args(
                lineItems=[_arg_line(PRODUCT, 2, 0)],
                buyerName=None,
                reason="Handed stock over now",
                idempotencyKey="correct-convert",
            ),
            ADMIN_SUB,
        )
        assert view["lineItems"][0]["immediateQty"] == 2
        assert view["lineItems"][0]["weOweQty"] == 0
        balance = _balance_row()
        assert balance is not None
        assert balance["kernelPhysicalQty"] == 0
        assert balance["soldInPossessionQty"] == 0
        assert balance["version"] == 6

    def test_reopened_event_skips_rewriting_released_allocation(self, dynamodb_table: Any) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event(status="REOPENED", latest_finalization_id="fin-1")
        _seed_balance(kernel=10, sold=0, version=5)
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": LEDGER_PK,
                "sk": f"ALLOC#{PRODUCT}#{EVENT_ID}",
                "productId": PRODUCT,
                "showAndSellId": EVENT_ID,
                "unitCampaignId": UC_ID,
                "status": "RELEASED",
                "allocatedQty": 5,
                "soldQty": 1,
                "releasedQty": 4,
                "remainingQty": 0,
                "version": 2,
                "updatedAt": SEED_TS,
            }
        )
        ops.create_show_and_sell_sale(_create_args(idempotencyKey="create-reopened-rel"), ADMIN_SUB)
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["status"] == "RELEASED"
        assert allocation["soldQty"] == 1
        assert allocation["releasedQty"] == 4
        assert allocation["remainingQty"] == 0
        assert allocation["version"] == 2

    def test_pre_finalized_negative_delta_on_released_allocation_credits_released_qty(
        self, dynamodb_table: Any
    ) -> None:
        _seed_unit_stack()
        _seed_catalog()
        _seed_event()
        _seed_balance(kernel=5, sold=0, version=5)
        tables.unit_campaign_ledger.put_item(
            Item={
                "pk": LEDGER_PK,
                "sk": f"ALLOC#{PRODUCT}#{EVENT_ID}",
                "productId": PRODUCT,
                "showAndSellId": EVENT_ID,
                "unitCampaignId": UC_ID,
                "status": "RELEASED",
                "allocatedQty": 5,
                "soldQty": 5,
                "releasedQty": 0,
                "remainingQty": 0,
                "version": 2,
                "updatedAt": SEED_TS,
            }
        )
        _seed_sale_row(line_items=[_stored_line(PRODUCT, 3, 0)], total_cents=4500, revision=1)
        ops.void_show_and_sell_sale(_void_args(idempotencyKey="void-released-alloc"), ADMIN_SUB)
        allocation = _allocation_row()
        assert allocation is not None
        assert allocation["status"] == "RELEASED"
        assert allocation["remainingQty"] == 0
        assert allocation["soldQty"] == 2
        assert allocation["releasedQty"] == 3
        assert allocation["allocatedQty"] - allocation["soldQty"] - allocation["releasedQty"] == 0
        assert allocation["version"] == 3
