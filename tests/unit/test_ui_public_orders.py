from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlencode

import boto3
import pytest

from src.handlers import rest_public_orders as rest
from src.handlers import ui_public_orders as ui
from src.utils.errors import AppError, ErrorCode
from src.utils.http_router import HttpRequest

TOKEN = "share-token-abc123"
CAMPAIGNS_TABLE = "kernelworx-campaigns-v2-ue1-dev"
PROFILES_TABLE = "kernelworx-profiles-v2-ue1-dev"
CATALOGS_TABLE = "kernelworx-catalogs-ue1-dev"
ORDERS_TABLE = "kernelworx-orders-v2-ue1-dev"
ACCOUNTS_TABLE = "kernelworx-accounts-ue1-dev"


@pytest.fixture(autouse=True)
def _moto_tables(dynamodb_table: Any) -> None:
    pass


def _table(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _seed(
    *,
    products: list[dict[str, Any]] | None = None,
    allowed_methods: list[str] | None = None,
    order_count: int = 0,
    seller_name: str = "Seller One",
) -> None:
    _table(CAMPAIGNS_TABLE).put_item(
        Item={
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#c1",
            "campaignName": "Fall Sale",
            "catalogId": "CATALOG#cat1",
            "isActive": True,
            "publicOrderCount": order_count,
            "publicOrders": {
                "enabled": True,
                "token": TOKEN,
                "allowedPaymentMethods": allowed_methods if allowed_methods is not None else ["Cash", "Venmo"],
            },
        }
    )
    _table(PROFILES_TABLE).put_item(
        Item={"ownerAccountId": "ACCOUNT#sub1", "profileId": "PROFILE#p1", "sellerName": seller_name}
    )
    _table(CATALOGS_TABLE).put_item(
        Item={
            "catalogId": "CATALOG#cat1",
            "catalogName": "Popcorn",
            "products": products
            if products is not None
            else [
                {
                    "productId": "PRODUCT#p1",
                    "productName": "Kettle Corn",
                    "description": "Sweet & salty",
                    "priceCents": 1250,
                    "sortOrder": 0,
                }
            ],
        }
    )
    _table(ACCOUNTS_TABLE).put_item(
        Item={
            "accountId": "ACCOUNT#sub1",
            "preferences": {"paymentMethods": [{"name": "Venmo"}]},
        }
    )


def _call_htmx(
    method: str,
    path: str,
    *,
    form: list[tuple[str, str]] | None = None,
    json_body: Any = None,
) -> tuple[int, str, dict[str, str]]:
    headers = {"hx-request": "true"}
    if json_body is not None:
        headers["content-type"] = "application/json"
        body = json.dumps(json_body)
    elif form is not None:
        headers["content-type"] = "application/x-www-form-urlencoded"
        body = urlencode(form)
    else:
        body = ""
    event = {
        "httpMethod": method,
        "path": path,
        "headers": headers,
        "requestContext": {"requestId": "req-htmx"},
        "body": body,
    }
    resp = rest.lambda_handler(event, None)
    return resp["statusCode"], resp.get("body", ""), resp["headers"]


def test_public_offer_htmx_preserves_testids_and_escapes_xss() -> None:
    _seed(seller_name="Scout <script>alert(1)</script>")
    status, html, headers = _call_htmx("GET", f"/api/public/offers/c1/{TOKEN}")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert headers["Cache-Control"] == "no-store"
    assert "<h4" in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html
    for testid in (
        "order-total",
        "remaining-orders",
        "submit-order",
        "payment-label-Cash",
        "payment-method-Cash",
        "no-email-continue",
        "no-email-go-back",
        "product-row-PRODUCT#p1",
    ):
        assert f'data-testid="{testid}"' in html
    assert 'aria-label="Quantity for Kettle Corn"' in html
    assert "qty-dec-PRODUCT#p1" not in html
    assert "qty-inc-PRODUCT#p1" not in html
    assert "qty-val-PRODUCT#p1" not in html
    assert "payment-qr-Cash" not in html
    assert "kw-public-offer-wrap" in html
    assert "kw-grid-address" in html
    assert "kw-public-product-qty" in html
    assert "kw-textarea--rows-2" in html
    assert "kw-divider--full" in html
    assert "kw-paper kw-stack" not in html


def test_public_offer_htmx_sold_out_no_methods_and_unavailable() -> None:
    _seed(allowed_methods=[], order_count=500)
    status, html, _ = _call_htmx("GET", f"/api/public/offers/c1/{TOKEN}")
    assert status == 200
    assert 'data-testid="sold-out-alert"' in html
    assert 'data-testid="no-methods-alert"' in html
    assert "disabled" in html

    s404, h404, _ = _call_htmx("GET", "/api/public/offers/c1/wrong-token")
    assert s404 == 404
    assert "This order link is not available." in h404


def test_public_offer_htmx_rate_limit_status(monkeypatch: pytest.MonkeyPatch) -> None:
    def _limit(*_args: Any, **_kwargs: Any) -> Any:
        raise AppError(ErrorCode.PUBLIC_ORDER_LIMIT_EXCEEDED, "limit")

    monkeypatch.setattr(rest, "_load_offer_payload", _limit)
    status, html, _ = _call_htmx("GET", f"/api/public/offers/c1/{TOKEN}")
    assert status == 429
    assert "This order link is not available." in html

    def _busy(*_args: Any, **_kwargs: Any) -> Any:
        raise AppError(ErrorCode.RESOURCE_BUSY, "temporarily busy")

    monkeypatch.setattr(rest, "_load_offer_payload", _busy)
    status_busy, _, _ = _call_htmx("GET", f"/api/public/offers/c1/{TOKEN}")
    assert status_busy == 503
    assert ui._error_status(AppError(ErrorCode.RESOURCE_BUSY, "busy")) == 503
    assert ui._error_status(AppError(ErrorCode.RATE_LIMIT_EXCEEDED, "rate")) == 429


def test_public_order_create_htmx_success_variants_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed()
    monkeypatch.setattr(rest, "handle_send_order_emails", lambda *_a, **_k: {"confirmationEmailSent": True})
    status, html, _ = _call_htmx(
        "POST",
        f"/api/public/offers/c1/{TOKEN}/orders",
        form=[
            ("firstName", "Ada"),
            ("lastName", "Lovelace"),
            ("phone", "555-123-4567"),
            ("email", "ada@example.com"),
            ("paymentMethod", "Cash"),
            ("acknowledgementsAccepted", "true"),
            ("qty_PRODUCT#p1", "2"),
            ("qty_PRODUCT#zero", "0"),
            ("qty_PRODUCT#blank", ""),
            ("other_field", "ignored"),
        ],
    )
    assert status == 201
    assert 'data-testid="public-order-success"' in html
    assert 'data-testid="order-reference"' in html
    assert 'data-testid="receipt-link"' in html
    assert 'data-testid="summary-item-PRODUCT#p1"' in html
    assert "A confirmation email was sent to ada@example.com." in html
    assert "$25.00" in html

    monkeypatch.setattr(rest, "handle_send_order_emails", lambda *_a, **_k: {"confirmationEmailSent": False})
    s_fail_email, h_fail_email, _ = _call_htmx(
        "POST",
        f"/api/public/offers/c1/{TOKEN}/orders",
        json_body={
            "firstName": "Grace",
            "lastName": "Hopper",
            "phone": "555-123-4567",
            "email": "grace@example.com",
            "paymentMethod": "Cash",
            "acknowledgementsAccepted": True,
            "lineItems": [{"productId": "PRODUCT#p1", "quantity": 1}],
        },
    )
    assert s_fail_email == 201
    assert "We could not send the confirmation email." in h_fail_email

    s_no_email, h_no_email, _ = _call_htmx(
        "POST",
        f"/api/public/offers/c1/{TOKEN}/orders",
        form=[
            ("firstName", "Alan"),
            ("lastName", "Turing"),
            ("street", "1 Main St"),
            ("city", "Austin"),
            ("state", "TX"),
            ("zipCode", "78701"),
            ("paymentMethod", "Cash"),
            ("acknowledgementsAccepted", "true"),
            ("qty_PRODUCT#p1", "1"),
        ],
    )
    assert s_no_email == 201
    assert "No confirmation email was sent, because no email address was given." in h_no_email

    s_bad, h_bad, _ = _call_htmx(
        "POST",
        f"/api/public/offers/c1/{TOKEN}/orders",
        form=[
            ("firstName", "Bad"),
            ("lastName", "Qty"),
            ("phone", "555-123-4567"),
            ("paymentMethod", "Cash"),
            ("acknowledgementsAccepted", "true"),
            ("qty_PRODUCT#p1", "abc"),
        ],
    )
    assert s_bad == 422
    assert 'data-testid="submit-error"' in h_bad

    s_no_contact, h_no_contact, _ = _call_htmx(
        "POST",
        f"/api/public/offers/c1/{TOKEN}/orders",
        form=[
            ("firstName", "No"),
            ("lastName", "Contact"),
            ("paymentMethod", "Cash"),
            ("acknowledgementsAccepted", "true"),
            ("qty_PRODUCT#p1", "1"),
        ],
    )
    assert s_no_contact == 422
    assert "phone number or a complete address" in h_no_contact

    s_bad_zip, h_bad_zip, _ = _call_htmx(
        "POST",
        f"/api/public/offers/c1/{TOKEN}/orders",
        form=[
            ("firstName", "Bad"),
            ("lastName", "Zip"),
            ("street", "1 Main"),
            ("city", "Austin"),
            ("state", "TX"),
            ("zipCode", "123"),
            ("paymentMethod", "Cash"),
            ("acknowledgementsAccepted", "true"),
            ("qty_PRODUCT#p1", "1"),
        ],
    )
    assert s_bad_zip == 422
    assert "ZIP code must be 5 or 9 digits" in h_bad_zip

    s_unicode_zip, h_unicode_zip, _ = _call_htmx(
        "POST",
        f"/api/public/offers/c1/{TOKEN}/orders",
        form=[
            ("firstName", "Uni"),
            ("lastName", "Zip"),
            ("street", "1 Main"),
            ("city", "Austin"),
            ("state", "TX"),
            ("zipCode", "١٢٣٤٥"),
            ("paymentMethod", "Cash"),
            ("acknowledgementsAccepted", "true"),
            ("qty_PRODUCT#p1", "1"),
        ],
    )
    assert s_unicode_zip == 422
    assert "ZIP code must be 5 or 9 digits" in h_unicode_zip

    s_spaced_zip, _, _ = _call_htmx(
        "POST",
        f"/api/public/offers/c1/{TOKEN}/orders",
        form=[
            ("firstName", "Spaced"),
            ("lastName", "Zip"),
            ("street", "1 Main"),
            ("city", "Austin"),
            ("state", "TX"),
            ("zipCode", "12345 6789"),
            ("paymentMethod", "Cash"),
            ("acknowledgementsAccepted", "true"),
            ("qty_PRODUCT#p1", "1"),
        ],
    )
    assert s_spaced_zip == 201


def test_public_receipt_htmx_and_error_states(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed()
    monkeypatch.setattr(rest, "handle_send_order_emails", lambda *_a, **_k: {"confirmationEmailSent": False})
    create_event = {
        "httpMethod": "POST",
        "path": f"/api/public/offers/c1/{TOKEN}/orders",
        "headers": {"content-type": "application/json"},
        "requestContext": {"requestId": "req-json"},
        "body": json.dumps(
            {
                "firstName": "Ada",
                "lastName": "Lovelace",
                "phone": "555-123-4567",
                "paymentMethod": "Cash",
                "acknowledgementsAccepted": True,
                "lineItems": [{"productId": "PRODUCT#p1", "quantity": 1}],
            }
        ),
    }
    created = json.loads(rest.lambda_handler(create_event, None)["body"])
    receipt_api_path = created["receiptUrl"].replace("/r/", "/api/public/receipts/", 1)

    s_new, h_new, _ = _call_htmx("GET", receipt_api_path)
    assert s_new == 200
    assert 'data-testid="receipt-status-chip"' in h_new
    assert '<span class="kw-chip__label">Awaiting payment confirmation</span>' in h_new
    assert 'class="kw-body2 kw-gutter-bottom">Placed:' in h_new
    assert "kw-public-receipt-wrap" in h_new
    assert "kw-public-receipt-paper" in h_new
    assert "kw-divider--flush" in h_new
    assert '<th class="kw-text-right">Subtotal</th>' in h_new
    assert '<code class="kw-body2">Order reference:' in h_new

    _table(ORDERS_TABLE).update_item(
        Key={"campaignId": "CAMPAIGN#c1", "orderId": created["orderId"]},
        UpdateExpression="SET #s = :c",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":c": "CONFIRMED"},
    )
    s_conf, h_conf, _ = _call_htmx("GET", receipt_api_path)
    assert s_conf == 200
    assert "Payment confirmed" in h_conf

    s_404, h_404, _ = _call_htmx("GET", "/api/public/receipts/c1/missing/bad-token")
    assert s_404 == 404
    assert "This order link is not available." in h_404

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AppError(ErrorCode.PUBLIC_ORDER_LIMIT_EXCEEDED, "busy")

    monkeypatch.setattr(rest, "_load_receipt_payload", _boom)
    s_429, h_429, _ = _call_htmx("GET", receipt_api_path)
    assert s_429 == 429
    assert 'data-testid="receipt-load-error"' in h_429
    assert 'data-testid="receipt-retry"' in h_429


def test_ui_public_orders_helper_branches() -> None:
    assert ui._resolve_receipt_url(None) is None
    assert ui._resolve_receipt_url("javascript:alert(1)") is None
    assert ui._resolve_receipt_url("/r/c1/o1/tok") == "/r/c1/o1/tok"
    assert ui._confirmation_copy(True, True, None) == "A confirmation email was sent."
    assert ui._optional_str("") is None
    assert ui._optional_str("x") == "x"
    req = HttpRequest(
        method="GET",
        path="/api/public/receipts/c1/o1/tok",
        raw_path="/api/public/receipts/c1/o1/tok",
        path_params={"campaignId": "c1", "orderSuffix": "o1", "receiptToken": "tok"},
        query_params={},
        headers={},
        body_raw="",
        json_body=None,
        claims={},
        caller_sub=None,
        caller_account_id=None,
        is_admin=False,
        has_mfa=False,
        is_htmx=True,
        request_id="r",
    )
    err_resp = ui.render_receipt_error_htmx(req, AppError(ErrorCode.INTERNAL_ERROR, "oops"))
    assert err_resp.status_code == 500
    assert 'data-testid="receipt-retry"' in err_resp.body
