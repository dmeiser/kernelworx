# cspell:ignore gmtime
from __future__ import annotations

import hashlib
import json
import time
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import boto3
import botocore.client
import pytest
from botocore.exceptions import ClientError

from src.handlers import public_order_emails as emails_mod
from src.handlers import public_orders_router as dispatcher
from src.handlers import rest_public_orders as rest
from src.utils.errors import AppError, ErrorCode

TOKEN = "share-token-abc123"
BUYER_EMAIL = "ada@example.com"
BUYER_PHONE_RAW = "(555) 123-4567"
BUYER_PHONE_STORED = "+15551234567"

CAMPAIGNS_TABLE = "kernelworx-campaigns-v2-ue1-dev"
PROFILES_TABLE = "kernelworx-profiles-v2-ue1-dev"
CATALOGS_TABLE = "kernelworx-catalogs-ue1-dev"
ORDERS_TABLE = "kernelworx-orders-v2-ue1-dev"
ACCOUNTS_TABLE = "kernelworx-accounts-ue1-dev"
THROTTLES_TABLE = "kernelworx-public-order-throttles-ue1-dev"


@pytest.fixture(autouse=True)
def _moto_tables(dynamodb_table: Any) -> None:
    pass


def _table(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _http_event(
    method: str,
    path: str,
    body: Any = None,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "httpMethod": method,
        "path": path,
        "headers": headers or {},
        "requestContext": {"requestId": "req-1"},
    }
    if body is not None:
        event["body"] = json.dumps(body)
    if query is not None:
        event["queryStringParameters"] = query
    return event


def _seed_campaign(
    *,
    public_orders: dict[str, Any] | None = None,
    products: Any = None,
    extra_campaign: dict[str, Any] | None = None,
    account_methods: list[dict[str, Any]] | None = None,
) -> None:
    blob: dict[str, Any] = (
        public_orders
        if public_orders is not None
        else {"enabled": True, "token": TOKEN, "allowedPaymentMethods": ["Cash", "Check", "Venmo"]}
    )
    _table(CAMPAIGNS_TABLE).put_item(
        Item={
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#c1",
            "campaignName": "Fall Sale",
            "catalogId": "CATALOG#cat1",
            "isActive": True,
            "publicOrders": blob,
            **(extra_campaign or {}),
        }
    )
    _table(PROFILES_TABLE).put_item(
        Item={"ownerAccountId": "ACCOUNT#sub1", "profileId": "PROFILE#p1", "sellerName": "Seller One"}
    )
    if products is None:
        products = [
            {
                "productId": "prod1",
                "productName": "Caramel",
                "priceCents": 300,
                "description": "Caramel crunch",
                "sortOrder": 2,
            },
            {
                "productId": "prod2",
                "productName": "Butter",
                "priceCents": 250,
                "sortOrder": 1,
            },
        ]
    _table(CATALOGS_TABLE).put_item(Item={"catalogId": "CATALOG#cat1", "catalogName": "Cookies", "products": products})
    _table(ACCOUNTS_TABLE).put_item(
        Item={
            "accountId": "ACCOUNT#sub1",
            "email": "seller@example.com",
            "preferences": {
                "paymentMethods": account_methods
                if account_methods is not None
                else [{"name": "Venmo", "qrCodeUrl": "payment-qr-codes/sub1/venmo.png"}]
            },
        }
    )


def _order_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "acknowledgementsAccepted": True,
        "firstName": " Ada ",
        "lastName": " Lovelace ",
        "phone": BUYER_PHONE_RAW,
        "email": BUYER_EMAIL,
        "paymentMethod": "Cash",
        "lineItems": [{"productId": "prod1", "quantity": 2}],
        "notes": "Leave at door",
    }
    body.update(overrides)
    return body


def _call_offer(campaign_id: str = "c1", token: str = TOKEN) -> dict[str, Any]:
    return rest.lambda_handler(_http_event("GET", f"/api/public/offers/{campaign_id}/{token}"), None)


def _call_create(body: Any = None, campaign_id: str = "c1", token: str = TOKEN) -> dict[str, Any]:
    return rest.lambda_handler(
        _http_event(
            "POST", f"/api/public/offers/{campaign_id}/{token}/orders", _order_body() if body is None else body
        ),
        None,
    )


def _seed_order(**overrides: Any) -> dict[str, Any]:
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    item: dict[str, Any] = {
        "campaignId": "CAMPAIGN#c1",
        "orderId": "ORDER#c1#suffix1",
        "sellerName": "Seller One",
        "orderDate": now,
        "paymentMethod": "Cash",
        "status": "NEW",
        "totalAmountCents": 600,
        "receiptToken": "receipt-secret-token",
        "customerFirstName": "Ada",
        "customerLastName": "Lovelace",
        "lineItems": [
            {
                "productId": "prod1",
                "productName": "Caramel",
                "quantity": Decimal(2),
                "pricePerUnitCents": Decimal(300),
                "subtotalCents": Decimal(600),
            }
        ],
    }
    item.update(overrides)
    _table(ORDERS_TABLE).put_item(Item=item)
    return item


class TestOfferRead:
    def test_route_specs_are_public_and_no_store(self) -> None:
        specs = rest.router.list_routes()
        assert len(specs) == 3
        for spec in specs:
            assert spec.auth == "public"
            assert spec.cache_control == "no-store"

    def test_happy_path_shapes_products_payment_methods_and_cap(self) -> None:
        _seed_campaign(
            extra_campaign={
                "publicOrders": {
                    "enabled": True,
                    "token": TOKEN,
                    "allowedPaymentMethods": ["Venmo", "Cash", "cash", 123],
                }
            }
        )
        campaign_tbl = _table(CAMPAIGNS_TABLE)
        campaign_tbl.update_item(
            Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"},
            UpdateExpression="SET publicOrderCount = :c",
            ExpressionAttributeValues={":c": 12},
        )
        resp = _call_offer()
        assert resp["statusCode"] == 200
        assert resp["headers"]["Cache-Control"] == "no-store"
        payload = json.loads(resp["body"])
        assert payload["sellerName"] == "Seller One"
        assert payload["campaignId"] == "c1"
        assert payload["campaignName"] == "Fall Sale"
        assert [p["productId"] for p in payload["products"]] == ["prod2", "prod1"]
        assert payload["products"][1] == {
            "productId": "prod1",
            "productName": "Caramel",
            "priceCents": 300,
            "description": "Caramel crunch",
            "sortOrder": 2,
        }
        assert payload["products"][0]["description"] is None
        assert payload["products"][0]["sortOrder"] == 1
        names = [m["name"] for m in payload["paymentMethods"]]
        assert names == ["Venmo", "Cash"]
        assert payload["paymentMethods"][1]["qrCodeUrl"] is None
        assert payload["remainingOrders"] == 488
        assert payload["isSoldOut"] is False

    def test_offer_count_uses_top_level_and_sold_out(self) -> None:
        _seed_campaign(extra_campaign={"publicOrderCount": 500})
        payload = json.loads(_call_offer()["body"])
        assert payload["remainingOrders"] == 0
        assert payload["isSoldOut"] is True

    def test_offer_and_create_ignore_nested_public_order_count(self) -> None:
        _seed_campaign(
            public_orders={
                "enabled": True,
                "token": TOKEN,
                "allowedPaymentMethods": ["Cash"],
                "publicOrderCount": 500,
            },
            extra_campaign={"publicOrderCount": 10},
        )
        assert rest._campaign_count({"publicOrders": {"publicOrderCount": 500}}) == 0
        payload = json.loads(_call_offer()["body"])
        assert payload["remainingOrders"] == 490 and payload["isSoldOut"] is False

        _table(CAMPAIGNS_TABLE).update_item(
            Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"},
            UpdateExpression="REMOVE publicOrderCount",
        )
        assert json.loads(_call_offer()["body"])["remainingOrders"] == 500
        created = _call_create()
        assert created["statusCode"] == 201
        campaign = _table(CAMPAIGNS_TABLE).get_item(Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"})[
            "Item"
        ]
        assert int(campaign["publicOrderCount"]) == 1
        assert int(campaign["publicOrders"]["publicOrderCount"]) == 500

    def test_offer_count_ignores_non_numeric_count(self) -> None:
        _seed_campaign(extra_campaign={"publicOrderCount": True})
        payload = json.loads(_call_offer()["body"])
        assert payload["remainingOrders"] == 500

    def test_offer_products_edge_shapes(self) -> None:
        _seed_campaign(
            products=[
                "not-a-dict",
                {"productId": "", "productName": "No id"},
                {"productId": "x", "productName": 5},
                {
                    "productId": "p3",
                    "productName": "P3",
                    "priceCents": Decimal(100),
                    "sortOrder": "bad",
                    "description": 7,
                },
            ]
        )
        payload = json.loads(_call_offer()["body"])
        assert payload["products"] == [
            {"productId": "p3", "productName": "P3", "priceCents": 100, "description": None, "sortOrder": None}
        ]

    def test_offer_products_missing_list(self) -> None:
        _seed_campaign(products=None)
        _table(CATALOGS_TABLE).update_item(Key={"catalogId": "CATALOG#cat1"}, UpdateExpression="REMOVE products")
        assert json.loads(_call_offer()["body"])["products"] == []
        assert rest._offer_products({"products": "bad"}) == []

    @pytest.mark.parametrize(
        "campaign_id",
        ["missing", "c1#extra"],
    )
    def test_offer_unknown_or_malformed_campaign_is_404(self, campaign_id: str) -> None:
        _seed_campaign()
        resp = _call_offer(campaign_id=campaign_id)
        assert resp["statusCode"] == 404
        assert json.loads(resp["body"])["message"] == "Offer not available"

    def test_offer_empty_campaign_segment(self) -> None:
        with pytest.raises(AppError) as exc:
            rest._confirm_public_campaign("", TOKEN)
        assert exc.value.error_code == ErrorCode.NOT_FOUND

    def test_offer_multiple_gii_projections_unavailable(self) -> None:
        _seed_campaign()
        _table(CAMPAIGNS_TABLE).put_item(
            Item={
                "profileId": "PROFILE#p2",
                "campaignId": "CAMPAIGN#c1",
                "publicOrders": {"enabled": True, "token": TOKEN},
            }
        )
        assert _call_offer()["statusCode"] == 404

    @pytest.mark.parametrize("public_orders", [None, {"token": TOKEN}, {"enabled": False, "token": TOKEN}])
    def test_offer_disabled_or_missing_blob_is_404(self, public_orders: dict[str, Any] | None) -> None:
        blob = public_orders if public_orders is not None else {}
        _seed_campaign(public_orders=blob)
        assert _call_offer()["statusCode"] == 404

    def test_offer_inactive_campaign_is_404(self) -> None:
        _seed_campaign(extra_campaign={"isActive": False})
        assert _call_offer()["statusCode"] == 404

    def test_offer_token_mismatch_logs_marker_without_token(self, capsys: pytest.CaptureFixture[str]) -> None:
        _seed_campaign()
        capsys.readouterr()
        resp = _call_offer(token="wrong-secret-token")
        out = capsys.readouterr().out
        assert resp["statusCode"] == 404
        assert "PUBLIC_ORDER_TOKEN_MISMATCH" in out
        assert "wrong-secret-token" not in out

    def test_offer_profile_resolution_failures(self) -> None:
        _seed_campaign()
        _table(PROFILES_TABLE).delete_item(Key={"ownerAccountId": "ACCOUNT#sub1", "profileId": "PROFILE#p1"})
        assert _call_offer()["statusCode"] == 404
        with patch.object(rest, "ensure_profile_id", return_value=None):
            assert _call_offer()["statusCode"] == 404

    def test_offer_catalog_missing_or_deleted(self) -> None:
        _seed_campaign()
        _table(CATALOGS_TABLE).delete_item(Key={"catalogId": "CATALOG#cat1"})
        assert _call_offer()["statusCode"] == 404
        _seed_campaign()
        _table(CATALOGS_TABLE).update_item(
            Key={"catalogId": "CATALOG#cat1"},
            UpdateExpression="SET isDeleted = :t",
            ExpressionAttributeValues={":t": True},
        )
        assert _call_offer()["statusCode"] == 404
        _table(CAMPAIGNS_TABLE).update_item(
            Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"}, UpdateExpression="REMOVE catalogId"
        )
        assert _call_offer()["statusCode"] == 404

    def test_offer_unexpected_error_scrubs_token(self, capsys: pytest.CaptureFixture[str]) -> None:
        _seed_campaign()
        capsys.readouterr()
        with patch.object(rest, "_load_catalog", side_effect=RuntimeError(f"driver echoed {TOKEN}")):
            resp = _call_offer()
        captured = capsys.readouterr()
        assert resp["statusCode"] == 500
        assert TOKEN not in captured.out and TOKEN not in captured.err
        assert "[redacted]" in captured.out or "[redacted]" in captured.err


class TestOrderCreateValidation:
    @pytest.mark.parametrize(
        "overrides",
        [
            {"acknowledgementsAccepted": False},
            {"acknowledgementsAccepted": 1},
            {"firstName": "   "},
            {"firstName": 123},
            {"firstName": "x" * 101},
            {"lastName": ""},
            {"lastName": None},
            {"paymentMethod": "   "},
            {"paymentMethod": 42},
            {"phone": 555},
            {"phone": "12345"},
            {"phone": " " * 65 + "5551234567"},
            {"phone": "2225551234567"},
            {"phone": "\uff15\uff15\uff15\uff11\uff12\uff13\uff14\uff15\uff16\uff17"},
            {"address": "not-a-dict"},
            {"address": {"street": "1 Main", "city": "Denver", "state": "CO"}},
            {"address": {"street": " ", "city": "Denver", "state": "CO", "zipCode": "80202"}},
            {"address": {"street": 1, "city": "Denver", "state": "CO", "zipCode": "80202"}},
            {"address": {"street": "s" * 401, "city": "Denver", "state": "CO", "zipCode": "80202"}},
            {"email": 99},
            {"email": "x" * 250 + "@example.com"},
            {"email": "not-an-email"},
            {"email": "a@b"},
            {"email": "a@b."},
            {"email": "@example.com"},
            {"email": "a@b@c.com"},
            {"email": ""},
            {"notes": 7},
            {"notes": "n" * 501},
            {"lineItems": "bad"},
            {"lineItems": []},
            {"lineItems": [{"productId": "prod1", "quantity": 1}] * 21},
            {"lineItems": ["bad"]},
            {"lineItems": [{"productId": "", "quantity": 1}]},
            {"lineItems": [{"productId": 5, "quantity": 1}]},
            {"lineItems": [{"productId": "p" * 201, "quantity": 1}]},
            {"lineItems": [{"productId": "prod1", "quantity": True}]},
            {"lineItems": [{"productId": "prod1", "quantity": 1.5}]},
            {"lineItems": [{"productId": "prod1", "quantity": 0}]},
            {"lineItems": [{"productId": "prod1", "quantity": 1000}]},
            {"lineItems": [{"productId": "ghost", "quantity": 1}]},
        ],
    )
    def test_invalid_buyer_payloads_return_400(self, overrides: dict[str, Any]) -> None:
        _seed_campaign()
        resp = _call_create(_order_body(**overrides))
        assert resp["statusCode"] == 400
        assert json.loads(resp["body"])["errorCode"] == "INVALID_INPUT"

    def test_non_object_body_is_400(self) -> None:
        _seed_campaign()
        assert _call_create([1, 2])["statusCode"] == 400

    @pytest.mark.parametrize("field", sorted(rest._FORBIDDEN_PRICE_FIELDS))
    @pytest.mark.parametrize("where", ["root", "line"])
    def test_client_price_fields_rejected_everywhere(self, field: str, where: str) -> None:
        _seed_campaign()
        body = _order_body()
        if where == "root":
            body[field] = 1
        else:
            body["lineItems"] = [{"productId": "prod1", "quantity": 1, field: 1}]
        resp = _call_create(body)
        assert resp["statusCode"] == 400
        assert json.loads(resp["body"])["errorCode"] == ErrorCode.INVALID_INPUT

    @pytest.mark.parametrize("phone", [None, "   "])
    def test_optional_fields_accept_absent_or_blank(self, phone: Any) -> None:
        _seed_campaign()
        body = _order_body(
            phone=phone,
            email=None,
            notes=None,
            address={"street": "1 Main St", "city": "Denver", "state": "CO", "zipCode": "80202"},
        )
        resp = _call_create(body)
        assert resp["statusCode"] == 201
        payload = json.loads(resp["body"])
        assert payload["buyerEmailProvided"] is False
        order_id = payload["orderId"]
        stored = _table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": order_id})["Item"]
        assert "customerPhone" not in stored and "customerEmail" not in stored and "notes" not in stored

    def test_missing_contact_and_invalid_zip_rejected(self) -> None:
        _seed_campaign()
        no_contact = _order_body(phone=None, address=None)
        assert _call_create(no_contact)["statusCode"] == 400

        bad_zip_ascii = _order_body(
            phone=None,
            address={"street": "1 Main St", "city": "Denver", "state": "CO", "zipCode": "8020"},
        )
        assert _call_create(bad_zip_ascii)["statusCode"] == 400

        bad_zip_unicode = _order_body(
            phone=None,
            address={
                "street": "1 Main St",
                "city": "Denver",
                "state": "CO",
                "zipCode": "\uff18\uff10\uff12\uff10\uff12",
            },
        )
        assert _call_create(bad_zip_unicode)["statusCode"] == 400

    def test_boundary_quantities_names_and_full_address_and_contact(self) -> None:
        _seed_campaign(public_orders={"enabled": True, "token": TOKEN, "allowedPaymentMethods": ["venmo"]})
        body = _order_body(
            firstName="f" * 100,
            lastName="l",
            phone="1-555-123-4567",
            address={"street": " 1 Main ", "city": " Denver ", "state": " CO ", "zipCode": " 80202 "},
            email=" ada@example.com ",
            paymentMethod="Venmo",
            lineItems=[
                {"productId": "prod1", "quantity": 1},
                {"productId": "prod2", "quantity": 999},
            ],
        )
        resp = _call_create(body)
        assert resp["statusCode"] == 201
        payload = json.loads(resp["body"])
        assert payload["totalAmountCents"] == 300 + 250 * 999
        order_id = payload["orderId"]
        stored = _table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": order_id})["Item"]
        assert stored["customerPhone"] == BUYER_PHONE_STORED
        assert stored["customerEmail"] == BUYER_EMAIL
        assert stored["customerAddress"]["street"] == "1 Main"
        assert stored["paymentMethod"] == "Venmo"
        assert "customerEmail" not in stored["lineItems"][0]

    def test_stored_invalid_price_rejected(self) -> None:
        _seed_campaign(products=[{"productId": "prod1", "productName": "P", "priceCents": Decimal("3.5")}])
        assert _call_create()["statusCode"] == 400
        assert rest._catalog_products_map({"products": None}) == {}


class TestOrderCreateFlow:
    def test_unavailable_offer_and_token_mismatch_on_create(self, capsys: pytest.CaptureFixture[str]) -> None:
        _seed_campaign(public_orders={"enabled": True, "token": "other-token", "allowedPaymentMethods": ["Cash"]})
        capsys.readouterr()
        resp = _call_create()
        out = capsys.readouterr().out
        assert resp["statusCode"] == 404
        assert json.loads(resp["body"])["message"] == "Offer not available"
        assert "PUBLIC_ORDER_TOKEN_MISMATCH" in out
        assert TOKEN not in out
        assert _call_create(campaign_id="nope")["statusCode"] == 404

    def test_create_disabled_blob_is_404(self) -> None:
        _seed_campaign(public_orders={"enabled": False, "token": TOKEN, "allowedPaymentMethods": ["Cash"]})
        assert _call_create()["statusCode"] == 404

    def test_create_profile_missing_is_404(self) -> None:
        _seed_campaign()
        _table(PROFILES_TABLE).delete_item(Key={"ownerAccountId": "ACCOUNT#sub1", "profileId": "PROFILE#p1"})
        with patch.object(rest, "_load_profile", side_effect=AppError(ErrorCode.NOT_FOUND, "Offer not available")):
            assert _call_create()["statusCode"] == 404

    def test_create_missing_profile_id_after_campaign_load(self) -> None:
        _seed_campaign()
        with patch.object(rest, "ensure_profile_id", return_value=None):
            assert _call_create()["statusCode"] == 404

    def test_payment_method_enforcement(self) -> None:
        _seed_campaign(public_orders={"enabled": True, "token": TOKEN, "allowedPaymentMethods": ["Cash"]})
        assert _call_create(_order_body(paymentMethod="Venmo"))["statusCode"] == 400
        assert _call_create(_order_body(paymentMethod="Check"))["statusCode"] == 400
        _seed_campaign(public_orders={"enabled": True, "token": TOKEN, "allowedPaymentMethods": "bad"})
        resp = _call_create(_order_body(paymentMethod="Cash"))
        assert resp["statusCode"] == 400
        _seed_campaign(
            public_orders={"enabled": True, "token": TOKEN, "allowedPaymentMethods": ["Venmo"]}, account_methods=[]
        )
        resp = _call_create(_order_body(paymentMethod="Venmo"))
        assert resp["statusCode"] == 400
        assert json.loads(resp["body"])["message"] == "Payment method is not available for this seller"

    def test_cash_and_check_allowed_without_account_methods(self) -> None:
        _seed_campaign(
            public_orders={"enabled": True, "token": TOKEN, "allowedPaymentMethods": ["Cash", "Check"]},
            account_methods=[],
        )
        assert _call_create(_order_body(paymentMethod="Check"))["statusCode"] == 201

    def test_throttle_rejects_sixth_create_and_hashes_token(self, capsys: pytest.CaptureFixture[str]) -> None:
        _seed_campaign()
        window_start = (int(time.time()) // 60) * 60
        expected_hash = hashlib.sha256(TOKEN.encode()).hexdigest()
        for i in range(5):
            resp = _call_create(_order_body(phone="5551234567"))
            assert resp["statusCode"] == 201, i
        capsys.readouterr()
        sixth = _call_create(_order_body(phone="5551234567"))
        out = capsys.readouterr().out
        assert sixth["statusCode"] == 429
        assert json.loads(sixth["body"])["errorCode"] == "PUBLIC_ORDER_LIMIT_EXCEEDED"
        assert "PUBLIC_ORDER_CAP_REJECTED" in out
        throttle_item = _table(THROTTLES_TABLE).get_item(Key={"key": f"{expected_hash}#{window_start}"})["Item"]
        assert throttle_item["cnt"] == 5
        assert int(throttle_item["expiresAt"]) == window_start + 120
        assert all(TOKEN not in k for k in [throttle_item["key"]])

    def test_throttle_non_conditional_client_error_maps_transient_503_and_fatal_500(self) -> None:
        _seed_campaign()
        transient = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "UpdateItem")
        with patch.object(rest.tables.public_order_throttles, "update_item", side_effect=transient):
            resp = _call_create()
            assert resp["statusCode"] == 503
            assert json.loads(resp["body"])["errorCode"] == "RESOURCE_BUSY"
        fatal = ClientError({"Error": {"Code": "InternalServerError"}}, "UpdateItem")
        with patch.object(rest.tables.public_order_throttles, "update_item", side_effect=fatal):
            assert _call_create()["statusCode"] == 500

    def test_cap_pre_check_logs_and_raises_limit(self, capsys: pytest.CaptureFixture[str]) -> None:
        _seed_campaign(extra_campaign={"publicOrderCount": 500})
        capsys.readouterr()
        resp = _call_create()
        assert resp["statusCode"] == 429
        assert "PUBLIC_ORDER_CAP_REJECTED" in capsys.readouterr().out

    def test_transaction_cap_condition_uses_top_level_count(self, capsys: pytest.CaptureFixture[str]) -> None:
        _seed_campaign(extra_campaign={"publicOrderCount": 499})
        first = _call_create()
        assert first["statusCode"] == 201

        with patch.object(rest, "_campaign_count", return_value=0):
            capsys.readouterr()
            second = _call_create()
            out = capsys.readouterr().out
        assert second["statusCode"] == 429
        assert json.loads(second["body"])["errorCode"] == "PUBLIC_ORDER_LIMIT_EXCEEDED"
        assert "PUBLIC_ORDER_CAP_REJECTED" in out
        campaign = _table(CAMPAIGNS_TABLE).get_item(Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"})[
            "Item"
        ]
        assert int(campaign["publicOrderCount"]) == 500
        assert "publicOrderCount" not in campaign["publicOrders"]
        assert int(campaign["totalOrders"]) == 1

    def test_emails_best_effort_outcomes(self) -> None:
        _seed_campaign()
        with patch.object(rest, "handle_send_order_emails", return_value={"confirmationEmailSent": True}) as m:
            payload = json.loads(_call_create()["body"])
            assert payload["confirmationEmailSent"] is True
            assert m.call_args[0][0]["operation"] == "send_order_emails"
        with patch.object(rest, "handle_send_order_emails", side_effect=RuntimeError("ses down")):
            assert json.loads(_call_create()["body"])["confirmationEmailSent"] is False
        with patch.object(rest, "handle_send_order_emails", return_value="not-a-dict"):
            assert json.loads(_call_create()["body"])["confirmationEmailSent"] is False
        with patch.object(rest, "handle_send_order_emails", return_value={"confirmationEmailSent": False}):
            assert json.loads(_call_create()["body"])["confirmationEmailSent"] is False

    def test_order_row_and_counters_written_atomically(self, capsys: pytest.CaptureFixture[str]) -> None:
        _seed_campaign()
        capsys.readouterr()
        payload = json.loads(_call_create(_order_body(phone="5551234567"))["body"])
        order_id = payload["orderId"]
        bare, suffix = order_id.split("#")[1], order_id.split("#")[2]
        assert bare == "c1"
        assert payload["receiptUrl"].startswith(f"/r/c1/{suffix}/")
        stored = _table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": order_id})["Item"]
        assert stored["status"] == "NEW" and stored["orderSource"] == "PUBLIC"
        assert stored["orderSortKey"] == f"{stored['orderDate']}#{order_id}"
        assert int(stored["totalAmountCents"]) == 600
        assert stored["lineItems"][0]["fulfilledQuantity"] == 0
        uuid.UUID(stored["lineItems"][0]["lineItemId"])
        uuid.UUID(suffix)
        campaign = _table(CAMPAIGNS_TABLE).get_item(Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"})[
            "Item"
        ]
        assert int(campaign["totalOrders"]) == 1
        assert int(campaign["totalRevenueCents"]) == 600
        assert int(campaign["publicOrderCount"]) == 1
        assert "publicOrderCount" not in campaign["publicOrders"]
        out = capsys.readouterr().out
        assert BUYER_EMAIL not in out and BUYER_PHONE_STORED not in out and BUYER_PHONE_RAW not in out
        assert stored["receiptToken"] not in out

    @pytest.mark.parametrize("fail_code", [ErrorCode.RESOURCE_BUSY, ErrorCode.CONFLICT])
    def test_commit_failure_paths(self, fail_code: str) -> None:
        _seed_campaign()
        fake_uow = MagicMock()
        fake_uow.commit.side_effect = AppError(fail_code, "tx failed")
        with patch.object(rest, "TransactUnitOfWork", return_value=fake_uow):
            resp = _call_create()
        assert resp["statusCode"] == (503 if fail_code == ErrorCode.RESOURCE_BUSY else 429)

    def test_commit_conflict_when_offer_disabled_or_gone(self) -> None:
        _seed_campaign()
        fake_uow = MagicMock()
        fake_uow.commit.side_effect = AppError(ErrorCode.CONFLICT, "tx failed")
        with patch.object(rest, "TransactUnitOfWork", return_value=fake_uow):
            with patch.object(rest, "_fresh_offer_matches", return_value=False):
                resp = _call_create()
                assert resp["statusCode"] == 404
                assert json.loads(resp["body"])["message"] == "Offer not available"

    def test_fresh_offer_matches_branches(self) -> None:
        _seed_campaign()
        campaign = {"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"}
        assert rest._fresh_offer_matches(campaign, TOKEN) is True
        assert rest._fresh_offer_matches(campaign, "wrong") is False
        _table(CAMPAIGNS_TABLE).update_item(
            Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"},
            UpdateExpression="SET publicOrders.enabled = :f",
            ExpressionAttributeValues={":f": False},
        )
        assert rest._fresh_offer_matches(campaign, TOKEN) is False
        with patch.object(rest.tables.campaigns, "get_item", return_value={}):
            assert rest._fresh_offer_matches(campaign, TOKEN) is False

    def test_create_unexpected_error_scrubs_token(self, capsys: pytest.CaptureFixture[str]) -> None:
        _seed_campaign()
        capsys.readouterr()
        with patch.object(rest, "_commit_order_transaction", side_effect=RuntimeError(f"bad {TOKEN}")):
            resp = _call_create()
        captured = capsys.readouterr()
        assert resp["statusCode"] == 500
        assert TOKEN not in captured.out and TOKEN not in captured.err


class TestReceiptRead:
    def test_end_to_end_create_then_receipt(self) -> None:
        _seed_campaign()
        created = json.loads(_call_create()["body"])
        suffix = created["orderId"].split("#")[-1]
        token = created["receiptUrl"].rsplit("/", 1)[-1]
        resp = rest.lambda_handler(_http_event("GET", f"/api/public/receipts/c1/{suffix}/{token}"), None)
        assert resp["statusCode"] == 200
        body = json.loads(resp["body"])
        assert body["orderId"] == created["orderId"]
        assert body["totalAmountCents"] == 600
        assert body["lineItems"] == [
            {
                "productId": "prod1",
                "productName": "Caramel",
                "quantity": 2,
                "pricePerUnitCents": 300,
                "subtotalCents": 600,
            }
        ]
        assert body["paymentMethodName"] == "Cash"
        assert body["status"] == "NEW"
        assert body["buyerFirstName"] == "Ada" and body["buyerLastName"] == "Lovelace"
        assert "receiptToken" not in body

    def test_receipt_status_and_line_defaults(self) -> None:
        _seed_order(status="CONFIRMED", lineItems=None)
        body = json.loads(_call_receipt()["body"])
        assert body["status"] == "CONFIRMED" and body["lineItems"] == []
        _seed_order(status="WEIRD", lineItems=["bad", {"productId": "p"}])
        body = json.loads(_call_receipt()["body"])
        assert body["status"] == "NEW"
        assert body["lineItems"] == [
            {"productId": "p", "productName": "", "quantity": 0, "pricePerUnitCents": 0, "subtotalCents": 0}
        ]

    def test_receipt_order_not_found(self) -> None:
        assert _call_receipt()["statusCode"] == 404

    def test_receipt_bad_token(self) -> None:
        _seed_order()
        resp = rest.lambda_handler(_http_event("GET", "/api/public/receipts/c1/suffix1/wrong"), None)
        assert resp["statusCode"] == 404

    def test_receipt_malformed_segments(self) -> None:
        _seed_order()
        for path in [
            "/api/public/receipts/c1%23x/suffix1/receipt-secret-token",
            "/api/public/receipts/c1/suffix%23x/receipt-secret-token",
        ]:
            assert rest.lambda_handler(_http_event("GET", path), None)["statusCode"] == 404
        req = SimpleNamespace(path_params={"campaignId": "", "orderSuffix": "s", "receiptToken": "t"})
        with pytest.raises(AppError):
            rest._get_receipt(req)

    def test_receipt_embedded_campaign_mismatch_and_legacy_id(self) -> None:
        for bad_id in ["ORDER#other#s1", "ORDER#legacy"]:
            _seed_order(orderId=bad_id)
            with patch.object(rest.tables.orders, "get_item", return_value={"Item": _read_order_raw(bad_id)}):
                assert _call_receipt()["statusCode"] == 404

    def test_receipt_expired(self) -> None:
        _seed_order(orderDate="2000-01-01T00:00:00Z")
        assert _call_receipt()["statusCode"] == 404

    def test_receipt_unexpected_error_scrubs_token(self, capsys: pytest.CaptureFixture[str]) -> None:
        _seed_order()
        capsys.readouterr()
        secret = "receipt-secret-token"
        with patch.object(rest.tables.orders, "get_item", side_effect=RuntimeError(f"echo {secret}")):
            resp = _call_receipt()
        captured = capsys.readouterr()
        assert resp["statusCode"] == 500
        assert secret not in captured.out and secret not in captured.err


def _call_receipt() -> dict[str, Any]:
    return rest.lambda_handler(_http_event("GET", "/api/public/receipts/c1/suffix1/receipt-secret-token"), None)


def _read_order_raw(order_id: str) -> dict[str, Any]:
    from boto3.dynamodb.conditions import Key

    items = _table(ORDERS_TABLE).query(
        KeyConditionExpression=Key("campaignId").eq("CAMPAIGN#c1") & Key("orderId").eq(order_id)
    )["Items"]
    return items[0]


class TestEmailCentsAndRouterDispatch:
    def test_email_amount_display_cents_and_fallbacks(self) -> None:
        order = {
            "orderId": "ORDER#c1#s1",
            "customerFirstName": "Ada",
            "totalAmountCents": Decimal(1250),
            "lineItems": [
                {"productName": "Caramel", "quantity": 1, "subtotalCents": 0},
                {"productName": "Butter", "quantity": 2, "subtotalCents": None, "subtotal": 3.5},
                {"productName": "Legacy", "quantity": 1, "subtotal": 2.25},
            ],
        }
        data = emails_mod._buyer_template_data(order, None, "Fall")
        assert data["totalAmount"] == "12.50"
        assert [li["subtotal"] for li in data["lineItems"]] == ["0.00", "3.50", "2.25"]
        assert (
            emails_mod._amount_display(
                {"totalAmountCents": None, "totalAmount": 4.5}, "totalAmountCents", "totalAmount"
            )
            == "4.50"
        )

    def test_public_orders_offer_handler_dispatches_http_events(self) -> None:
        from src.handlers import public_orders_offer

        event = _http_event("GET", "/api/public/offers/missing/tok")
        result = public_orders_offer.handler(event, None)
        assert result["statusCode"] == 404
        assert "__isError" not in result and json.loads(result["body"])["errorCode"] == "NOT_FOUND"
        with patch.object(dispatcher, "handle_send_order_emails", return_value={"ok": True}) as m:
            assert dispatcher.route({"operation": "send_order_emails", "order": {"orderId": "X"}}, None) == {"ok": True}
            m.assert_called_once()

    def test_deployed_offer_handler_passes_http_response_through(self) -> None:
        from src.handlers.public_orders_offer import handler

        result = handler(_http_event("GET", "/api/public/offers/missing/tok"), None)
        assert result["statusCode"] == 404


class TestPublicRestIamScope:
    def test_all_three_routes_stay_inside_public_orders_role_scope(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from src.utils.dynamodb import tables as dyn_tables
        from tests.unit.test_payment_role_scope import ApiCallRecorder as _BaseApiCallRecorder

        class ApiCallRecorder(_BaseApiCallRecorder):
            def attach(self) -> None:
                original = botocore.client.BaseClient._make_api_call
                dynamodb_calls = self.dynamodb_calls
                s3_calls = self.s3_calls

                def recording_call(client: Any, operation_name: str, params: Any) -> Any:
                    service = client.meta.service_model.service_name
                    if service == "dynamodb" and isinstance(params, dict):
                        names: list[str] = []
                        if isinstance(params.get("TableName"), str):
                            names.append(params["TableName"])
                        if isinstance(params.get("RequestItems"), dict):
                            names.extend(params["RequestItems"].keys())
                        for entry in params.get("TransactItems") or []:
                            if not isinstance(entry, dict):
                                continue
                            for action in ("Put", "Update", "Delete", "ConditionCheck"):
                                payload = entry.get(action)
                                if isinstance(payload, dict) and isinstance(payload.get("TableName"), str):
                                    names.append(payload["TableName"])
                        for table_name in names:
                            dynamodb_calls.append((operation_name, table_name))
                    elif service == "s3" and isinstance(params, dict) and isinstance(params.get("Key"), str):
                        s3_calls.append((operation_name, params["Key"]))
                    return original(client, operation_name, params)

                self._monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", recording_call)

        _seed_campaign()
        _table("kernelworx-units-ue1-dev").put_item(
            Item={
                "pk": "CAMPAIGN_JOIN#CAMPAIGN#c1",
                "sk": "GUARD",
                "activeUnitCampaignId": "uc-pub-1",
            }
        )
        _table("kernelworx-units-ue1-dev").put_item(
            Item={"pk": "UC#uc-pub-1", "sk": "METADATA", "unitId": "UNIT#pub-unit", "isActive": True}
        )
        _table("kernelworx-units-ue1-dev").put_item(
            Item={
                "pk": "UC#uc-pub-1",
                "sk": "MEMBER#PROFILE#p1",
                "profileId": "PROFILE#p1",
                "campaignId": "CAMPAIGN#c1",
                "status": "ACTIVE",
            }
        )
        recorder = ApiCallRecorder(monkeypatch)
        recorder.attach()
        offer_resp = _call_offer()
        create_resp = _call_create()
        assert offer_resp["statusCode"] == 200 and create_resp["statusCode"] == 201
        created = json.loads(create_resp["body"])
        stored_order = _table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": created["orderId"]})[
            "Item"
        ]
        assert stored_order["unitCampaignId"] == "UC#uc-pub-1" and stored_order["unitId"] == "UNIT#pub-unit"
        suffix = created["orderId"].split("#")[-1]
        token = created["receiptUrl"].rsplit("/", 1)[-1]
        receipt_resp = rest.lambda_handler(_http_event("GET", f"/api/public/receipts/c1/{suffix}/{token}"), None)
        assert receipt_resp["statusCode"] == 200

        allowed_ops = {"GetItem", "Query", "UpdateItem", "TransactWriteItems"}
        allowed_tables = {
            dyn_tables.accounts.name,
            dyn_tables.profiles.name,
            dyn_tables.campaigns.name,
            dyn_tables.catalogs.name,
            dyn_tables.orders.name,
            dyn_tables.public_order_throttles.name,
            dyn_tables.units.name,
        }
        ops = {op for op, _ in recorder.dynamodb_calls}
        touched = {t for _, t in recorder.dynamodb_calls}
        assert recorder.dynamodb_calls and ops <= allowed_ops
        assert "Scan" not in ops
        assert touched <= allowed_tables
        assert ("GetItem", dyn_tables.units.name) in recorder.dynamodb_calls
        assert ("TransactWriteItems", dyn_tables.orders.name) in recorder.dynamodb_calls
        assert ("TransactWriteItems", dyn_tables.campaigns.name) in recorder.dynamodb_calls
        assert recorder.s3_calls == []


def test_public_order_throttle_precedes_profile_load_and_payment_verification() -> None:
    _seed_campaign()
    window_start = (int(time.time()) // 60) * 60
    token_hash = hashlib.sha256(TOKEN.encode()).hexdigest()
    _table(THROTTLES_TABLE).put_item(
        Item={"key": f"{token_hash}#{window_start}", "cnt": 5, "expiresAt": window_start + 120}
    )
    with patch.object(rest, "_load_profile", side_effect=AssertionError("profile load should not run")) as load_p:
        resp = _call_create()
    assert resp["statusCode"] == 429
    load_p.assert_not_called()

    _table(CAMPAIGNS_TABLE).update_item(
        Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"},
        UpdateExpression="SET publicOrderCount = :c",
        ExpressionAttributeValues={":c": 500},
    )
    with patch.object(rest, "_enforce_create_throttle", side_effect=AssertionError("throttle after cap")) as thr:
        cap_resp = _call_create()
    assert cap_resp["statusCode"] == 429
    thr.assert_not_called()


def test_public_order_commit_enforces_active_campaign_and_absent_is_active() -> None:
    _seed_campaign()
    _table(CAMPAIGNS_TABLE).update_item(
        Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"},
        UpdateExpression="REMOVE isActive",
    )
    absent_ok = _call_create()
    assert absent_ok["statusCode"] == 201

    _seed_campaign()

    def _deactivate_mid_flight(token: str) -> None:
        _table(CAMPAIGNS_TABLE).update_item(
            Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"},
            UpdateExpression="SET isActive = :f",
            ExpressionAttributeValues={":f": False},
        )

    with patch.object(rest, "_enforce_create_throttle", side_effect=_deactivate_mid_flight):
        raced = _call_create()
    assert raced["statusCode"] == 404
    assert json.loads(raced["body"])["message"] == "Offer not available"
    assert rest._fresh_offer_matches({"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"}, TOKEN) is False


def test_public_order_without_unit_guard_has_no_origin_stamp() -> None:
    _seed_campaign()
    resp = _call_create()
    assert resp["statusCode"] == 201
    order_id = json.loads(resp["body"])["orderId"]
    stored = _table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": order_id})["Item"]
    assert "unitCampaignId" not in stored and "unitId" not in stored


def test_public_order_unstamped_for_inactive_uc_or_removed_member() -> None:
    _seed_campaign()
    units = _table("kernelworx-units-ue1-dev")
    units.put_item(Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#c1", "sk": "GUARD", "activeUnitCampaignId": "UC#uc-inactive"})
    units.put_item(Item={"pk": "UC#uc-inactive", "sk": "METADATA", "unitId": "UNIT#u1", "isActive": False})
    units.put_item(
        Item={
            "pk": "UC#uc-inactive",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#c1",
            "status": "ACTIVE",
        }
    )
    inactive_resp = _call_create()
    assert inactive_resp["statusCode"] == 201
    inactive_order_id = json.loads(inactive_resp["body"])["orderId"]
    inactive_stored = _table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": inactive_order_id})[
        "Item"
    ]
    assert "unitCampaignId" not in inactive_stored and "unitId" not in inactive_stored

    units.put_item(Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#c1", "sk": "GUARD", "activeUnitCampaignId": "UC#uc-removed"})
    units.put_item(Item={"pk": "UC#uc-removed", "sk": "METADATA", "unitId": "UNIT#u1", "isActive": True})
    units.put_item(
        Item={
            "pk": "UC#uc-removed",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#c1",
            "status": "REMOVED",
        }
    )
    removed_resp = _call_create()
    assert removed_resp["statusCode"] == 201
    removed_order_id = json.loads(removed_resp["body"])["orderId"]
    removed_stored = _table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": removed_order_id})[
        "Item"
    ]
    assert "unitCampaignId" not in removed_stored and "unitId" not in removed_stored


def test_rest_public_orders_does_not_import_rest_campaigns_orders() -> None:
    import ast
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "src" / "handlers" / "rest_public_orders.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all("rest_campaigns_orders" not in alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert "rest_campaigns_orders" not in (node.module or "")
            assert all(alias.name != "rest_campaigns_orders" for alias in node.names)


def test_htmx_offer_has_404_target_and_handles_client_and_app_errors(capsys: pytest.CaptureFixture[str]) -> None:
    _seed_campaign()
    offer_resp = rest.lambda_handler(
        _http_event("GET", f"/api/public/offers/c1/{TOKEN}", headers={"hx-request": "true"}),
        None,
    )
    assert offer_resp["statusCode"] == 200
    assert 'hx-target-404="#kw-public-submit-error"' in offer_resp["body"]

    with patch.object(rest, "_load_offer_payload", side_effect=AppError(ErrorCode.RESOURCE_BUSY, "busy")):
        busy_resp = rest.lambda_handler(
            _http_event("GET", f"/api/public/offers/c1/{TOKEN}", headers={"hx-request": "true"}),
            None,
        )
    assert busy_resp["statusCode"] == 503
    assert busy_resp["headers"]["Content-Type"].startswith("text/html")

    with patch.object(rest, "_load_offer_payload", side_effect=AppError(ErrorCode.INTERNAL_ERROR, "boom")):
        internal_resp = rest.lambda_handler(
            _http_event("GET", f"/api/public/offers/c1/{TOKEN}", headers={"hx-request": "true"}),
            None,
        )
    assert internal_resp["statusCode"] == 500
    assert internal_resp["headers"]["Content-Type"].startswith("application/json")

    transient_offer = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": f"echo {TOKEN}"}},
        "GetItem",
    )
    fatal_offer = ClientError(
        {"Error": {"Code": "InternalServerError", "Message": f"echo {TOKEN}"}},
        "GetItem",
    )
    capsys.readouterr()
    with patch.object(rest, "_load_offer_payload", side_effect=transient_offer):
        htmx_busy = rest.lambda_handler(
            _http_event("GET", f"/api/public/offers/c1/{TOKEN}", headers={"hx-request": "true"}),
            None,
        )
    captured = capsys.readouterr()
    assert htmx_busy["statusCode"] == 503 and htmx_busy["headers"]["Content-Type"].startswith("text/html")
    assert TOKEN not in captured.out and TOKEN not in captured.err

    with patch.object(rest, "_load_offer_payload", side_effect=fatal_offer):
        htmx_fatal = rest.lambda_handler(
            _http_event("GET", f"/api/public/offers/c1/{TOKEN}", headers={"hx-request": "true"}),
            None,
        )
    captured = capsys.readouterr()
    assert htmx_fatal["statusCode"] == 500
    assert TOKEN not in captured.out and TOKEN not in captured.err


def test_htmx_create_and_receipt_handle_transient_and_fatal_client_errors(capsys: pytest.CaptureFixture[str]) -> None:
    _seed_campaign()
    transient_create = ClientError(
        {"Error": {"Code": "TransactionConflictException", "Message": f"echo {TOKEN}"}},
        "TransactWriteItems",
    )
    fatal_create = ClientError(
        {"Error": {"Code": "InternalServerError", "Message": f"echo {TOKEN}"}},
        "TransactWriteItems",
    )
    capsys.readouterr()
    with patch.object(rest, "_execute_create_order", side_effect=transient_create):
        create_busy = rest.lambda_handler(
            _http_event("POST", f"/api/public/offers/c1/{TOKEN}/orders", _order_body(), headers={"hx-request": "true"}),
            None,
        )
    captured = capsys.readouterr()
    assert create_busy["statusCode"] == 503 and 'data-testid="submit-error"' in create_busy["body"]
    assert TOKEN not in captured.out and TOKEN not in captured.err

    with patch.object(rest, "_execute_create_order", side_effect=fatal_create):
        create_fatal = rest.lambda_handler(
            _http_event("POST", f"/api/public/offers/c1/{TOKEN}/orders", _order_body(), headers={"hx-request": "true"}),
            None,
        )
    captured = capsys.readouterr()
    assert create_fatal["statusCode"] == 500
    assert TOKEN not in captured.out and TOKEN not in captured.err

    secret = "receipt-secret-token"
    transient_receipt = ClientError(
        {"Error": {"Code": "ThrottlingException", "Message": f"echo {secret}"}},
        "GetItem",
    )
    fatal_receipt = ClientError(
        {"Error": {"Code": "InternalServerError", "Message": f"echo {secret}"}},
        "GetItem",
    )
    with patch.object(rest, "_load_receipt_payload", side_effect=transient_receipt):
        receipt_busy = rest.lambda_handler(
            _http_event("GET", f"/api/public/receipts/c1/suffix1/{secret}", headers={"hx-request": "true"}),
            None,
        )
    captured = capsys.readouterr()
    assert receipt_busy["statusCode"] == 503 and 'data-testid="receipt-load-error"' in receipt_busy["body"]
    assert secret not in captured.out and secret not in captured.err

    with patch.object(rest, "_load_receipt_payload", side_effect=fatal_receipt):
        receipt_fatal = rest.lambda_handler(
            _http_event("GET", f"/api/public/receipts/c1/suffix1/{secret}", headers={"hx-request": "true"}),
            None,
        )
    captured = capsys.readouterr()
    assert receipt_fatal["statusCode"] == 500
    assert secret not in captured.out and secret not in captured.err
