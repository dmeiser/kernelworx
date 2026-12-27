"""Unit tests for the order-write Lambda handlers (Show & Sell slice 3E).

Direct op-function calls (the #329 decorator lives on the router), riding moto
DynamoDB through the conftest ``dynamodb_table`` fixture. Every branch of
createOrder / updateOrder / deleteOrder and the ``lambda_handler`` router is
exercised, plus the pure helpers that carry the branch logic (authz, custody
draws, idempotency replay, the update plan, and the delete guards).
"""

import re
from typing import Any, Dict, List, Optional

import pytest

from src.domain import inventory
from src.handlers import order_operations as ops
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

SUB = "order-sub-1"
DB_CALLER = f"ACCOUNT#{SUB}"
OTHER_SUB = "other-sub-9"
OTHER_CALLER = f"ACCOUNT#{OTHER_SUB}"
PROFILE_ID = "PROFILE#p1"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
CATALOG_ID = "CATALOG#cat-1"
PRODUCT = "PROD#widget-1"
UC_ID = "UC#unit-1#row-1"
ORDER_DATE = "2026-01-15T10:00:00+00:00"
PRICE_CENTS = 1500
_CANONICAL_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")


def _expect_app_error(code: str, call: Any) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == code
    return raised.value


def _assert_canonical_ts(ts: Any) -> None:
    """The handler stamps canonical UTC instants; assert the shape, not the value."""
    assert isinstance(ts, str)
    assert _CANONICAL_TS.match(ts), f"not a canonical UTC instant: {ts!r}"


def _seed_profile(owner: str = DB_CALLER, profile_id: str = PROFILE_ID) -> None:
    """Seed the profiles owner row (PK=ownerAccountId, SK=profileId)."""
    tables.profiles.put_item(Item={"ownerAccountId": owner, "profileId": profile_id})


def _seed_account(methods: Optional[List[str]] = None) -> None:
    """Seed the caller's account, optionally with named payment methods."""
    item: Dict[str, Any] = {"accountId": DB_CALLER}
    if methods:
        item["preferences"] = {"paymentMethods": [{"name": m} for m in methods]}
    tables.accounts.put_item(Item=item)


def _seed_campaign(profile_id: str = PROFILE_ID, campaign_id: str = CAMPAIGN_ID, catalog_id: str = CATALOG_ID) -> None:
    """Seed the campaigns row the order write resolves through.

    An empty catalog_id omits the attribute entirely: the campaigns GSI keys
    on catalogId, so an empty string is rejected at write time, and the
    handler's ``campaign.get("catalogId") or ""`` treats a missing attribute
    exactly like an unassigned catalog.
    """
    item: Dict[str, Any] = {
        "profileId": profile_id,
        "campaignId": campaign_id,
        "totalOrders": 0,
        "totalRevenueCents": 0,
    }
    if catalog_id:
        item["catalogId"] = catalog_id
    tables.campaigns.put_item(Item=item)


def _seed_catalog(products: Optional[List[Dict[str, Any]]] = None) -> None:
    """Seed the catalogs row; products may be omitted to exercise the no-list branch."""
    item: Dict[str, Any] = {"catalogId": CATALOG_ID}
    if products is not None:
        item["products"] = products
    tables.catalogs.put_item(Item=item)


def _seed_guard(uc_id: str = UC_ID, campaign_id: str = CAMPAIGN_ID) -> None:
    """Seed the seller campaign's single-membership guard row."""
    tables.units.put_item(Item={"pk": f"CAMPAIGN_JOIN#{campaign_id}", "sk": "GUARD", "activeUnitCampaignId": uc_id})


def _seed_custody(uc_id: str = UC_ID, qty: int = 10, version: int = 1) -> None:
    """Seed a Scout custody ledger row for the caller's profile and PRODUCT."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": inventory.ledger_pk(uc_id),
            "sk": f"CUSTODY#{PROFILE_ID}#{PRODUCT}",
            "productId": PRODUCT,
            "withScoutQty": qty,
            "version": version,
        }
    )


def _seed_order(order_id: str, **kwargs: Any) -> Dict[str, Any]:
    """Seed one orders row with a controlled schema (fv/unit/fulfillments optional)."""
    item: Dict[str, Any] = {
        "orderId": order_id,
        "profileId": kwargs.get("profile_id", PROFILE_ID),
        "campaignId": kwargs.get("campaign_id", CAMPAIGN_ID),
        "customerName": "Jane Buyer",
        "paymentMethod": "Visa",
        "totalAmountCents": kwargs.get("total", PRICE_CENTS * 2),
        "lineItems": kwargs.get("line_items", [{"productId": PRODUCT, "quantity": 2, "fulfilledQuantity": 0}]),
    }
    if kwargs.get("fulfillment_version") is not None:
        item["fulfillmentVersion"] = kwargs["fulfillment_version"]
    if kwargs.get("unit_campaign_id") is not None:
        item["unitCampaignId"] = kwargs["unit_campaign_id"]
    if kwargs.get("fulfillments") is not None:
        item["fulfillments"] = kwargs["fulfillments"]
    if kwargs.get("order_source") is not None:
        item["orderSource"] = kwargs["order_source"]
    if kwargs.get("status") is not None:
        item["status"] = kwargs["status"]
    tables.orders.put_item(Item=item)
    return item


def _base_payload(**overrides: Any) -> Dict[str, Any]:
    """A valid createOrder payload with the given overrides applied."""
    payload: Dict[str, Any] = {
        "profileId": "p1",
        "campaignId": "camp-1",
        "paymentMethod": "Visa",
        "customerName": "Jane Buyer",
        "orderDate": ORDER_DATE,
        "lineItems": [{"productId": PRODUCT, "quantity": 2}],
    }
    payload.update(overrides)
    return payload


def _seed_full_stack() -> None:
    """Seed profile owner, account with Visa, campaign, and a priced catalog."""
    _seed_profile()
    _seed_account(["Visa"])
    _seed_campaign()
    _seed_catalog([{"productId": PRODUCT, "priceCents": PRICE_CENTS, "productName": "Widget"}])


def _row(table: Any, key: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Read one base-table row; None when missing."""
    item: Optional[Dict[str, Any]] = table.get_item(Key=key).get("Item")
    return item


class TestRequireText:
    """_require_text: a present, non-blank string argument."""

    def test_valid_trims(self) -> None:
        assert ops._require_text({"name": "  Jane  "}, "name") == "Jane"

    def test_blank(self) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._require_text({"name": "   "}, "name"))
        assert "must not be blank" in error.message


class TestGsiFirst:
    """_gsi_first: the found and not-found arcs of the GSI query."""

    def test_found(self, dynamodb_table: Any) -> None:
        _seed_campaign()
        row = ops._gsi_first(tables.campaigns, "campaignId-index", "campaignId", CAMPAIGN_ID)
        assert row is not None
        assert row["campaignId"] == CAMPAIGN_ID

    def test_missing(self, dynamodb_table: Any) -> None:
        assert ops._gsi_first(tables.campaigns, "campaignId-index", "campaignId", "CAMPAIGN#ghost") is None


class TestProfileOwner:
    """_profile_owner: the owner row, or RESOURCE_BUSY when the GSI has not caught up."""

    def test_found(self, dynamodb_table: Any) -> None:
        _seed_profile()
        assert ops._profile_owner(PROFILE_ID) == DB_CALLER

    def test_missing(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.RESOURCE_BUSY, lambda: ops._profile_owner("PROFILE#ghost"))
        assert "retry" in error.message


class TestRequireCampaign:
    """_require_campaign: missing, wrong-profile, and the matching row."""

    def test_found(self, dynamodb_table: Any) -> None:
        _seed_campaign()
        assert ops._require_campaign(CAMPAIGN_ID, PROFILE_ID)["campaignId"] == CAMPAIGN_ID

    def test_missing(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops._require_campaign("CAMPAIGN#ghost", PROFILE_ID))
        assert error.message == "Campaign not found"

    def test_wrong_profile(self, dynamodb_table: Any) -> None:
        _seed_campaign(profile_id="PROFILE#other")
        error = _expect_app_error(ErrorCode.UNAUTHORIZED, lambda: ops._require_campaign(CAMPAIGN_ID, PROFILE_ID))
        assert "does not belong" in error.message


class TestCampaignCatalog:
    """_campaign_catalog: no-id, missing row, priced products, and the non-list fallback."""

    def test_priced_normalizes_decimal(self, dynamodb_table: Any) -> None:
        _seed_catalog([{"productId": PRODUCT, "priceCents": PRICE_CENTS, "productName": "Widget"}])
        products = ops._campaign_catalog({"catalogId": "cat-1"})
        assert products[0]["priceCents"] == PRICE_CENTS
        assert isinstance(products[0]["priceCents"], int)

    def test_no_catalog_id(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._campaign_catalog({"campaignId": CAMPAIGN_ID}))
        assert "no catalog assigned" in error.message

    def test_catalog_missing(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops._campaign_catalog({"catalogId": "cat-1"}))
        assert error.message == "Catalog not found"

    def test_products_not_a_list(self, dynamodb_table: Any) -> None:
        _seed_catalog()
        assert ops._campaign_catalog({"catalogId": "cat-1"}) == []

    def test_priced_helper(self) -> None:
        products = ops._priced([{"productId": PRODUCT, "priceCents": PRICE_CENTS}])
        assert products == [{"productId": PRODUCT, "priceCents": PRICE_CENTS}]


class TestUnitLink:
    """_unit_link: no guard row, a guard without an active id, and the active link."""

    def test_missing_row(self, dynamodb_table: Any) -> None:
        assert ops._unit_link("CAMPAIGN#ghost") is None

    def test_guard_without_active(self, dynamodb_table: Any) -> None:
        tables.units.put_item(Item={"pk": f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "sk": "GUARD"})
        assert ops._unit_link(CAMPAIGN_ID) is None

    def test_guard_active(self, dynamodb_table: Any) -> None:
        _seed_guard()
        assert ops._unit_link(CAMPAIGN_ID) == UC_ID


class TestCustodyState:
    """_custody_state: no unit campaign, no rows, and the read-captured snapshot."""

    def test_none_unit_campaign(self, dynamodb_table: Any) -> None:
        assert ops._custody_state(None, PROFILE_ID) == {}

    def test_no_rows(self, dynamodb_table: Any) -> None:
        assert ops._custody_state(UC_ID, PROFILE_ID) == {}

    def test_with_rows(self, dynamodb_table: Any) -> None:
        _seed_custody(qty=10, version=3)
        assert ops._custody_state(UC_ID, PROFILE_ID)[PRODUCT] == (10, 3)


class TestAccountPaymentNames:
    """_account_payment_names: the lowercased name set, empty when the account is absent."""

    def test_with_methods(self, dynamodb_table: Any) -> None:
        _seed_account(["Visa", "Cash"])
        assert ops._account_payment_names(DB_CALLER) == {"visa", "cash"}

    def test_account_missing(self, dynamodb_table: Any) -> None:
        assert ops._account_payment_names(DB_CALLER) == set()


class TestResolvePaymentMethod:
    """_resolve_payment_method: required, reserved, in-account, and not-in-account."""

    def test_reserved_cash(self) -> None:
        assert ops._resolve_payment_method("cash", DB_CALLER) == "cash"

    def test_reserved_check_trimmed(self) -> None:
        assert ops._resolve_payment_method("  check  ", DB_CALLER) == "check"

    def test_valid_in_account(self, dynamodb_table: Any) -> None:
        _seed_account(["Visa"])
        assert ops._resolve_payment_method(" Visa ", DB_CALLER) == "Visa"

    def test_not_in_account(self, dynamodb_table: Any) -> None:
        _seed_account(["Visa"])
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._resolve_payment_method("Amex", DB_CALLER))
        assert "does not exist" in error.message

    @pytest.mark.parametrize("raw", [None, 123, "   ", ""])
    def test_required(self, raw: Any) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._resolve_payment_method(raw, DB_CALLER))
        assert "Payment method is required" in error.message


class TestIdempotencyHelpers:
    """_create_idem_kwargs / _create_replay: the marker shape and the no-key, first-write, replay arcs."""

    def test_idem_kwargs_shape(self) -> None:
        kwargs = ops._create_idem_kwargs(DB_CALLER, "key-1", {"a": 1})
        assert kwargs["actor_id"] == DB_CALLER
        assert kwargs["operation"] == "createOrder"
        assert kwargs["scope"] == "key-1"
        assert len(kwargs["request_fingerprint"]) == 64

    def test_replay_no_key(self) -> None:
        idem_key, replay = ops._create_replay({"profileId": "p1"}, DB_CALLER)
        assert idem_key is None
        assert replay is None

    def test_replay_first_write(self, dynamodb_table: Any) -> None:
        idem_key, replay = ops._create_replay({"idempotencyKey": "key-1", "profileId": "p1"}, DB_CALLER)
        assert idem_key == "key-1"
        assert replay is None


class TestStampCustomer:
    """_stamp_customer: the three optional stamps, set or skipped."""

    def test_stamps_all(self) -> None:
        item: Dict[str, Any] = {}
        ops._stamp_customer(item, "+15551234567", {"street": "12 Main St"}, "Gift wrap")
        assert item["customerPhone"] == "+15551234567"
        assert item["customerAddress"] == {"street": "12 Main St"}
        assert item["notes"] == "Gift wrap"

    def test_stamps_none(self) -> None:
        item: Dict[str, Any] = {}
        ops._stamp_customer(item, None, None, None)
        assert item == {}


class TestStampUnitLink:
    """_stamp_unit_link: the unit columns, set only for a unit-linked order."""

    def test_stamps_unit(self) -> None:
        item: Dict[str, Any] = {}
        ops._stamp_unit_link(item, UC_ID, ORDER_DATE, "ORDER#camp-1#suffix")
        assert item["unitId"] == "unit-1"
        assert item["unitCampaignId"] == UC_ID
        assert item["orderSortKey"] == "2026-01-15T10:00:00.000000Z#ORDER#camp-1#suffix"

    def test_no_unit(self) -> None:
        item: Dict[str, Any] = {}
        ops._stamp_unit_link(item, None, ORDER_DATE, "ORDER#camp-1#suffix")
        assert item == {}


class TestLookupOrder:
    """_lookup_order: the campaign-keyed GetItem and the legacy GSI fallback."""

    def test_campaign_keyed(self, dynamodb_table: Any) -> None:
        _seed_order("ORDER#camp-1#abc")
        order = ops._lookup_order("ORDER#camp-1#abc")
        assert order is not None
        assert order["orderId"] == "ORDER#camp-1#abc"

    def test_legacy_gsi(self, dynamodb_table: Any) -> None:
        _seed_order("ORDER#legacy1")
        order = ops._lookup_order("ORDER#legacy1")
        assert order is not None
        assert order["orderId"] == "ORDER#legacy1"

    def test_missing(self, dynamodb_table: Any) -> None:
        assert ops._lookup_order("ORDER#camp-1#ghost") is None

    def test_gsi_miss_returns_none(self, dynamodb_table: Any) -> None:
        assert ops._lookup_order("ORDER#ghost-legacy") is None


class TestNewOrderId:
    """_new_order_id: the minted key, and the degenerate campaign id that cannot form one."""

    def test_builds(self) -> None:
        assert ops._new_order_id(CAMPAIGN_ID).startswith("ORDER#camp-1#")

    def test_cannot_build(self) -> None:
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._new_order_id("CAMPAIGN#camp#1"))
        assert "cannot form an order key" in error.message


class TestCreateOrder:
    """createOrder: the happy write, idempotency replay, custody draws, and every guard."""

    def test_happy_path_full_customer_and_key(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        payload = _base_payload(
            customerPhone="+15551234567",
            customerAddress={"street": "12 Main St", "city": "Springfield", "state": "IL", "zipCode": "62701"},
            notes="Gift wrap",
            idempotencyKey="order-1",
        )
        order = ops._create_order(payload, SUB)
        assert order["orderId"].startswith("ORDER#camp-1#")
        assert order["profileId"] == PROFILE_ID
        assert order["campaignId"] == CAMPAIGN_ID
        assert order["paymentMethod"] == "Visa"
        assert order["customerName"] == "Jane Buyer"
        assert order["customerPhone"] == "+15551234567"
        assert order["customerAddress"]["street"] == "12 Main St"
        assert order["notes"] == "Gift wrap"
        assert order["totalAmountCents"] == PRICE_CENTS * 2
        assert order["fulfillments"] == []
        assert order["fulfillmentVersion"] == 0
        assert order["lineItems"][0]["pricePerUnitCents"] == PRICE_CENTS
        assert order["lineItems"][0]["subtotalCents"] == PRICE_CENTS * 2
        assert order["lineItems"][0]["fulfilledQuantity"] == 0
        _assert_canonical_ts(order["createdAt"])
        assert order["createdAt"] == order["updatedAt"]
        row = _row(tables.orders, {"campaignId": CAMPAIGN_ID, "orderId": order["orderId"]})
        assert row is not None
        assert row["paymentMethod"] == "Visa"
        camp = _row(tables.campaigns, {"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID})
        assert camp is not None
        assert camp["totalOrders"] == 1
        assert camp["totalRevenueCents"] == PRICE_CENTS * 2
        marker = _row(tables.unit_campaign_ledger, {"pk": f"IDEM#{DB_CALLER}#createOrder#order-1", "sk": "IDEM"})
        assert marker is not None
        assert marker["resultId"] == order["orderId"]

    def test_minimal_no_optional_fields_no_key(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        order = ops._create_order(_base_payload(), SUB)
        assert order["orderId"].startswith("ORDER#camp-1#")
        assert order["totalAmountCents"] == PRICE_CENTS * 2
        assert "customerPhone" not in order
        assert "customerAddress" not in order
        assert "notes" not in order
        assert "unitCampaignId" not in order

    def test_replay_returns_stored_result(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        payload = _base_payload(idempotencyKey="order-2")
        first = ops._create_order(payload, SUB)
        second = ops._create_order(payload, SUB)
        assert second["orderId"] == first["orderId"]
        assert second["totalAmountCents"] == first["totalAmountCents"] == PRICE_CENTS * 2

    def test_replay_conflict_different_payload(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        ops._create_order(_base_payload(idempotencyKey="order-3"), SUB)
        error = _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: ops._create_order(_base_payload(customerName="Different Buyer", idempotencyKey="order-3"), SUB),
        )
        assert "different parameters" in error.message

    def test_custody_consume_draws_and_writes_ledger(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_guard()
        _seed_custody(qty=10, version=1)
        payload = _base_payload(
            lineItems=[{"productId": PRODUCT, "quantity": 3}],
            fulfillmentMode="CONSUME_SCOUT_CUSTODY",
            idempotencyKey="order-4",
        )
        order = ops._create_order(payload, SUB)
        assert len(order["fulfillments"]) == 1
        assert order["lineItems"][0]["fulfilledQuantity"] == 3
        assert order["totalAmountCents"] == PRICE_CENTS * 3
        assert order["unitCampaignId"] == UC_ID
        assert order["unitId"] == "unit-1"
        assert order["orderSortKey"].startswith("2026-01-15T10:00:00.000000Z#")
        custody = _row(
            tables.unit_campaign_ledger, {"pk": inventory.ledger_pk(UC_ID), "sk": f"CUSTODY#{PROFILE_ID}#{PRODUCT}"}
        )
        assert custody is not None
        assert custody["withScoutQty"] == 7
        assert custody["version"] == 2
        movement_rows = tables.unit_campaign_ledger.query(
            KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
            ExpressionAttributeValues={":pk": inventory.ledger_pk(UC_ID), ":p": "MOV#"},
        ).get("Items", [])
        assert len(movement_rows) == 1
        mov = movement_rows[0]
        assert mov["movementType"] == "ORDER_CUSTODY_FULFILLMENT"
        assert mov["custodyDelta"] == -3
        assert mov["unitCampaignId"] == UC_ID
        assert mov["productId"] == PRODUCT
        assert mov["orderId"] == order["orderId"]
        assert mov["profileId"] == PROFILE_ID
        assert mov["actorAccountId"] == DB_CALLER
        assert mov["idempotencyKey"] == "order-4"
        assert mov["physicalDelta"] == 0
        assert mov["soldInPossessionDelta"] == 0
        assert mov["councilOnOrderDelta"] == 0
        assert mov["sk"].startswith("MOV#")
        assert mov["movementId"] in mov["sk"]
        camp = _row(tables.campaigns, {"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID})
        assert camp is not None
        assert camp["totalOrders"] == 1
        assert camp["totalRevenueCents"] == PRICE_CENTS * 3

    def test_reserved_payment_method(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        order = ops._create_order(_base_payload(paymentMethod="cash"), SUB)
        assert order["paymentMethod"] == "cash"

    def test_payment_method_not_in_account(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_account(["Visa"])
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ops._create_order(_base_payload(paymentMethod="Amex"), SUB)
        )
        assert "does not exist" in error.message

    @pytest.mark.parametrize(
        "override,expect",
        [
            ({"customerName": None}, "Customer name must be a string"),
            ({"customerPhone": "123"}, "10-digit"),
            ({"customerAddress": {"street": "s", "city": "c", "state": "I", "zipCode": "1"}}, "ZIP code"),
            ({"orderDate": "not-a-date"}, "Invalid ISO-8601"),
            ({"lineItems": []}, "non-empty list"),
            ({"fulfillmentMode": "BAD"}, "must be one of"),
        ],
    )
    def test_domain_validation_refused(self, dynamodb_table: Any, override: Any, expect: str) -> None:
        _seed_full_stack()
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._create_order(_base_payload(**override), SUB))
        assert expect in error.message

    def test_missing_payment_method(self, dynamodb_table: Any) -> None:
        _seed_profile()
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ops._create_order(_base_payload(paymentMethod=None), SUB)
        )
        assert "paymentMethod" in error.message

    def test_forbidden_not_owner(self, dynamodb_table: Any) -> None:
        _seed_profile(owner=OTHER_CALLER)
        error = _expect_app_error(ErrorCode.FORBIDDEN, lambda: ops._create_order(_base_payload(), SUB))
        assert "WRITE access" in error.message

    def test_profile_missing(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops._create_order(_base_payload(), SUB))
        assert "not found" in error.message

    def test_campaign_missing(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_account(["Visa"])
        error = _expect_app_error(ErrorCode.NOT_FOUND, lambda: ops._create_order(_base_payload(), SUB))
        assert error.message == "Campaign not found"

    def test_campaign_wrong_profile(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_account(["Visa"])
        _seed_campaign(profile_id="PROFILE#other")
        error = _expect_app_error(ErrorCode.UNAUTHORIZED, lambda: ops._create_order(_base_payload(), SUB))
        assert "does not belong" in error.message

    def test_catalog_products_not_a_list(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_account(["Visa"])
        _seed_campaign()
        _seed_catalog()
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._create_order(_base_payload(), SUB))
        assert "not found in catalog" in error.message

    def test_campaign_without_catalog(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_account(["Visa"])
        _seed_campaign(catalog_id="")
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: ops._create_order(_base_payload(), SUB))
        assert "no catalog assigned" in error.message


class TestUpdateOrder:
    """updateOrder: the field plans, the version-guarded write, and the guards."""

    def _created_order(self, dynamodb_table: Any) -> str:
        """Create one order and return its id (the fixture seeds the stack)."""
        _seed_full_stack()
        return ops._create_order(_base_payload(idempotencyKey="upd-seed"), SUB)["orderId"]

    def test_update_customer_name_only(self, dynamodb_table: Any) -> None:
        oid = self._created_order(dynamodb_table)
        result = ops._update_order({"orderId": oid, "customerName": "Updated Buyer"}, SUB)
        assert result["customerName"] == "Updated Buyer"
        assert result["orderId"] == oid
        _assert_canonical_ts(result["updatedAt"])

    def test_update_all_customer_fields(self, dynamodb_table: Any) -> None:
        oid = self._created_order(dynamodb_table)
        result = ops._update_order(
            {
                "orderId": oid,
                "customerName": "Full Buyer",
                "customerPhone": "+15559876543",
                "customerAddress": {"street": "9 Elm St", "city": "Metropolis", "state": "NY", "zipCode": "10001"},
                "notes": "Rush",
            },
            SUB,
        )
        assert result["customerName"] == "Full Buyer"
        assert result["customerPhone"] == "+15559876543"
        assert result["customerAddress"]["city"] == "Metropolis"
        assert result["notes"] == "Rush"

    def test_update_line_items_changes_total_and_campaign(self, dynamodb_table: Any) -> None:
        oid = self._created_order(dynamodb_table)
        result = ops._update_order({"orderId": oid, "lineItems": [{"productId": PRODUCT, "quantity": 4}]}, SUB)
        assert result["totalAmountCents"] == PRICE_CENTS * 4
        assert result["lineItems"][0]["quantity"] == 4
        camp = _row(tables.campaigns, {"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID})
        assert camp is not None
        assert camp["totalOrders"] == 1
        assert camp["totalRevenueCents"] == PRICE_CENTS * 4

    def test_update_order_date_unlinked_no_sort_key(self, dynamodb_table: Any) -> None:
        oid = self._created_order(dynamodb_table)
        result = ops._update_order({"orderId": oid, "orderDate": "2026-02-20T12:00:00+00:00"}, SUB)
        assert result["orderDate"] == "2026-02-20T12:00:00+00:00"
        assert "orderSortKey" not in result

    def test_update_order_date_unit_linked_refreshes_sort_key(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_guard()
        _seed_custody(qty=10, version=1)
        oid = ops._create_order(
            _base_payload(lineItems=[{"productId": PRODUCT, "quantity": 3}], fulfillmentMode="CONSUME_SCOUT_CUSTODY"),
            SUB,
        )["orderId"]
        result = ops._update_order({"orderId": oid, "orderDate": "2026-02-20T12:00:00+00:00"}, SUB)
        assert result["orderDate"] == "2026-02-20T12:00:00+00:00"
        assert result["orderSortKey"] == "2026-02-20T12:00:00.000000Z#" + oid

    def test_update_payment_method_to_reserved(self, dynamodb_table: Any) -> None:
        oid = self._created_order(dynamodb_table)
        result = ops._update_order({"orderId": oid, "paymentMethod": "cash"}, SUB)
        assert result["paymentMethod"] == "cash"

    def test_update_payment_method_null_refused(self, dynamodb_table: Any) -> None:
        oid = self._created_order(dynamodb_table)
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: ops._update_order({"orderId": oid, "paymentMethod": None}, SUB)
        )
        assert "cannot be null" in error.message

    def test_update_status_confirms_public_order(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_order("ORDER#camp-1#conf", order_source="PUBLIC")
        result = ops._update_order({"orderId": "ORDER#camp-1#conf", "status": "CONFIRMED"}, SUB)
        assert result["status"] == "CONFIRMED"
        assert result["confirmedBy"] == DB_CALLER
        _assert_canonical_ts(result["confirmedAt"])

    def test_update_order_not_found(self, dynamodb_table: Any) -> None:
        error = _expect_app_error(
            ErrorCode.NOT_FOUND, lambda: ops._update_order({"orderId": "ORDER#camp-1#ghost"}, SUB)
        )
        assert error.message == "Order not found"

    def test_update_order_forbidden(self, dynamodb_table: Any) -> None:
        _seed_profile(owner=OTHER_CALLER)
        _seed_order("ORDER#camp-1#forb")
        error = _expect_app_error(ErrorCode.FORBIDDEN, lambda: ops._update_order({"orderId": "ORDER#camp-1#forb"}, SUB))
        assert "WRITE access" in error.message

    def test_update_line_item_product_not_in_catalog(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        _seed_order("ORDER#camp-1#recon", line_items=[{"productId": PRODUCT, "quantity": 1, "fulfilledQuantity": 0}])
        error = _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: ops._update_order(
                {"orderId": "ORDER#camp-1#recon", "lineItems": [{"productId": "PROD#ghost", "quantity": 1}]}, SUB
            ),
        )
        assert "not found in catalog" in error.message

    def test_update_advances_fulfillment_version(self, dynamodb_table: Any) -> None:
        oid = self._created_order(dynamodb_table)
        result = ops._update_order({"orderId": oid, "customerName": "Updated Buyer"}, SUB)
        assert result["fulfillmentVersion"] == 1
        stored = _row(tables.orders, {"campaignId": CAMPAIGN_ID, "orderId": oid})
        assert stored is not None
        assert stored["fulfillmentVersion"] == 1

    def test_update_legacy_order_gets_fulfillment_version(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_order("ORDER#camp-1#legacy")
        result = ops._update_order({"orderId": "ORDER#camp-1#legacy", "customerName": "Updated Buyer"}, SUB)
        assert result["fulfillmentVersion"] == 1
        stored = _row(tables.orders, {"campaignId": CAMPAIGN_ID, "orderId": "ORDER#camp-1#legacy"})
        assert stored is not None
        assert stored["fulfillmentVersion"] == 1


class TestDeleteOrder:
    """deleteOrder: the deletable write, the idempotent miss, and the audit-trail guards."""

    def test_delete_deletable_order(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        oid = ops._create_order(_base_payload(idempotencyKey="del-1"), SUB)["orderId"]
        assert ops._delete_order({"orderId": oid}, SUB) is True
        assert _row(tables.orders, {"campaignId": CAMPAIGN_ID, "orderId": oid}) is None
        camp = _row(tables.campaigns, {"profileId": PROFILE_ID, "campaignId": CAMPAIGN_ID})
        assert camp is not None
        assert camp["totalOrders"] == 0
        assert camp["totalRevenueCents"] == 0

    def test_delete_missing_order_is_idempotent(self, dynamodb_table: Any) -> None:
        assert ops._delete_order({"orderId": "ORDER#camp-1#ghost"}, SUB) is True

    def test_delete_legacy_order_without_fulfillment_version(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_campaign()
        _seed_order("ORDER#legacy1")
        assert ops._delete_order({"orderId": "ORDER#legacy1"}, SUB) is True
        assert _row(tables.orders, {"campaignId": CAMPAIGN_ID, "orderId": "ORDER#legacy1"}) is None

    def test_delete_conflict_unit_linked(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_order("ORDER#camp-1#uc", unit_campaign_id=UC_ID)
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops._delete_order({"orderId": "ORDER#camp-1#uc"}, SUB))
        assert error.message == "Cannot delete an order linked to a Unit Campaign or with fulfillment history"

    def test_delete_conflict_fulfillments(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_order("ORDER#camp-1#ful", fulfillments=[{"fulfillmentId": "f1", "quantity": 1}])
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops._delete_order({"orderId": "ORDER#camp-1#ful"}, SUB))
        assert "fulfillment history" in error.message

    def test_delete_conflict_fulfilled_line(self, dynamodb_table: Any) -> None:
        _seed_profile()
        _seed_order("ORDER#camp-1#fl", line_items=[{"productId": PRODUCT, "quantity": 2, "fulfilledQuantity": 1}])
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: ops._delete_order({"orderId": "ORDER#camp-1#fl"}, SUB))
        assert "fulfillment history" in error.message

    def test_delete_forbidden(self, dynamodb_table: Any) -> None:
        _seed_profile(owner=OTHER_CALLER)
        _seed_order("ORDER#camp-1#forb")
        error = _expect_app_error(ErrorCode.FORBIDDEN, lambda: ops._delete_order({"orderId": "ORDER#camp-1#forb"}, SUB))
        assert "WRITE access" in error.message


class TestLambdaHandlerRouter:
    """lambda_handler: caller extraction, field dispatch, argument shape, and the __isError contract."""

    def _event(self, field: str, arguments: Any) -> Dict[str, Any]:
        """Build an AppSync event with the caller's sub and the given field/arguments."""
        return {"identity": {"sub": SUB}, "info": {"fieldName": field}, "arguments": arguments}

    def test_missing_identity_unauthorized(self) -> None:
        result = ops.lambda_handler({"info": {"fieldName": "createOrder"}, "arguments": {}}, None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED
        assert "signed in" in result["message"]

    def test_unknown_field_unsupported(self) -> None:
        result = ops.lambda_handler(self._event("bogusField", {}), None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT
        assert result["message"] == "Unsupported operation: bogusField"

    def test_create_order_missing_input(self, dynamodb_table: Any) -> None:
        # arguments present but no "input" key -> args is None -> not a dict.
        result = ops.lambda_handler(self._event("createOrder", {}), None)
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT
        assert result["message"] == "Missing input"

    def test_create_order_happy_via_router(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        result = ops.lambda_handler(
            self._event("createOrder", {"input": _base_payload(idempotencyKey="router-1")}), None
        )
        assert result["orderId"].startswith("ORDER#camp-1#")
        assert result["totalAmountCents"] == PRICE_CENTS * 2

    def test_delete_order_reads_arguments_directly(self, dynamodb_table: Any) -> None:
        # deleteOrder takes event["arguments"] itself, not a nested "input".
        _seed_full_stack()
        oid = ops._create_order(_base_payload(idempotencyKey="router-2"), SUB)["orderId"]
        result = ops.lambda_handler(self._event("deleteOrder", {"orderId": oid}), None)
        assert result is True
        assert _row(tables.orders, {"campaignId": CAMPAIGN_ID, "orderId": oid}) is None

    def test_update_order_via_router(self, dynamodb_table: Any) -> None:
        _seed_full_stack()
        oid = ops._create_order(_base_payload(idempotencyKey="router-3"), SUB)["orderId"]
        result = ops.lambda_handler(
            self._event("updateOrder", {"input": {"orderId": oid, "customerName": "Router Buyer"}}), None
        )
        assert result["customerName"] == "Router Buyer"
        assert result["orderId"] == oid
