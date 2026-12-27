# cspell:ignore referrerpolicy
from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlencode

import boto3
from bs4 import BeautifulSoup

from src.handlers import rest_payments

_PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _apigw_event(
    method: str,
    path: str,
    *,
    sub: str = "user-123-456",
    body: str | None = None,
    content_type: str = "application/x-www-form-urlencoded",
) -> dict[str, Any]:
    return {
        "httpMethod": method,
        "path": path,
        "headers": {"HX-Request": "true", "Content-Type": content_type},
        "body": body,
        "requestContext": {
            "requestId": "req-pay-ui-1",
            "authorizer": {"claims": {"sub": sub, "token_use": "id", "mfa": False}},
        },
    }


def _accounts_table() -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-accounts-ue1-dev")


def test_ui_payments_routes_registered() -> None:
    keys = {(spec.method, spec.pattern) for spec in rest_payments.router.list_routes()}
    expected = {
        ("GET", "/api/ui/payments"),
        ("POST", "/api/ui/payments/methods"),
        ("POST", "/api/ui/payments/methods/{name}"),
        ("DELETE", "/api/ui/payments/methods/{name}"),
        ("DELETE", "/api/ui/payments/methods/{name}/qr"),
    }
    assert expected.issubset(keys)


def test_payments_page_renders_builtins_custom_qr_and_refresh_trigger(dynamodb_table: Any, s3_bucket: Any) -> None:
    bucket = os.environ["EXPORTS_BUCKET"]
    qr_key = "payment-qr-codes/user-123-456/venmo.png"
    s3_bucket.put_object(Bucket=bucket, Key=qr_key, Body=_PNG_BYTES, ContentType="image/png")
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "ada@example.com",
            "preferences": {
                "paymentMethods": [
                    {"name": "Venmo", "qrCodeUrl": qr_key},
                    {"name": "Apple Pay", "qrCodeUrl": None},
                ]
            },
        }
    )

    resp = rest_payments.lambda_handler(_apigw_event("GET", "/api/ui/payments"), None)
    assert resp["statusCode"] == 200
    assert resp["headers"]["Content-Type"] == "text/html; charset=utf-8"
    assert resp["headers"]["Cache-Control"] == "no-store"

    soup = BeautifulSoup(resp["body"], "html.parser")
    root = soup.select_one("[hx-get='/api/ui/payments']")
    assert root is not None
    assert root.get("hx-trigger") == "kw:payment-methods-refresh from:#kw-main-content"

    names = [el.get_text(strip=True) for el in soup.select(".kw-card .kw-h6")]
    assert names == ["Apple Pay", "Cash", "Check", "Venmo"]
    assert soup.select_one("button[aria-label='Back to settings']") is not None
    assert soup.select(".kw-btn.kw-icon-btn") == []
    assert soup.select(".kw-card.kw-card-body") == []
    assert "Built-in" in resp["body"]
    assert soup.select_one("button[aria-label='Upload QR code for Apple Pay']") is not None
    assert soup.select_one("kw-qr-uploader[data-method-name='Apple Pay']") is not None
    qr_dialog = soup.select_one("dialog[id^='kw-qr-upload-dialog-']")
    assert qr_dialog is not None
    assert qr_dialog.select("button") == []
    create_input = soup.select_one("#kw-create-method-name")
    assert create_input is not None and create_input.get("data-enable-submit-min") == "1"
    create_field = soup.select_one("#kw-create-method-dialog .kw-field")
    assert create_field is not None and "kw-field--filled" not in (create_field.get("class") or [])
    assert "kw-field--floating" in (create_field.get("class") or [])
    create_helper = soup.select_one("#kw-create-method-dialog .kw-helper")
    assert create_helper is not None and create_helper.get_text(strip=True) == (
        "Enter a unique name for this payment method"
    )
    create_submit = soup.select_one("#kw-create-method-dialog button[type='submit']")
    assert create_submit is not None and create_submit.has_attr("disabled")
    assert soup.select_one("button[aria-label='View QR code for Venmo']") is not None
    assert soup.select_one("button[aria-label='Delete QR code for Venmo']") is not None

    qr_img = soup.select_one("img[alt='QR code for Venmo']")
    assert qr_img is not None
    assert qr_img.get("referrerpolicy") == "no-referrer"
    assert qr_img.get("crossorigin") == "anonymous"
    assert "/api/ui/payments/methods/Apple%20Pay" in resp["body"]


def test_payments_crud_and_qr_delete_and_validation(dynamodb_table: Any, s3_bucket: Any) -> None:
    bucket = os.environ["EXPORTS_BUCKET"]
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "ada@example.com",
            "preferences": {"paymentMethods": []},
        }
    )

    empty_create = rest_payments.lambda_handler(
        _apigw_event("POST", "/api/ui/payments/methods", body=urlencode({"name": "   "})),
        None,
    )
    assert empty_create["statusCode"] == 422

    bad_type = rest_payments.lambda_handler(
        _apigw_event(
            "POST",
            "/api/ui/payments/methods",
            body=json.dumps({"name": 123}),
            content_type="application/json",
        ),
        None,
    )
    assert bad_type["statusCode"] == 422

    created = rest_payments.lambda_handler(
        _apigw_event("POST", "/api/ui/payments/methods", body=urlencode({"name": "Venmo"})),
        None,
    )
    assert created["statusCode"] == 200
    assert "Payment method created successfully" in created["body"]
    assert "hx-swap-oob" in created["body"]
    assert "Venmo" in created["body"]

    reserved_rename = rest_payments.lambda_handler(
        _apigw_event("POST", "/api/ui/payments/methods/Cash", body=urlencode({"newName": "Card"})),
        None,
    )
    assert reserved_rename["statusCode"] == 422

    renamed = rest_payments.lambda_handler(
        _apigw_event(
            "POST",
            "/api/ui/payments/methods/Venmo",
            body=json.dumps({"newName": "Zelle"}),
            content_type="application/json",
        ),
        None,
    )
    assert renamed["statusCode"] == 200
    assert "Payment method updated successfully" in renamed["body"]
    assert "Zelle" in renamed["body"]

    qr_key = "payment-qr-codes/user-123-456/zelle.png"
    s3_bucket.put_object(Bucket=bucket, Key=qr_key, Body=_PNG_BYTES, ContentType="image/png")
    _accounts_table().update_item(
        Key={"accountId": "ACCOUNT#user-123-456"},
        UpdateExpression="SET preferences.paymentMethods[0].qrCodeUrl = :key",
        ExpressionAttributeValues={":key": qr_key},
    )

    qr_deleted = rest_payments.lambda_handler(_apigw_event("DELETE", "/api/ui/payments/methods/Zelle/qr"), None)
    assert qr_deleted["statusCode"] == 200
    assert "QR code deleted successfully" in qr_deleted["body"]
    assert "Upload QR code for Zelle" in qr_deleted["body"]

    deleted = rest_payments.lambda_handler(_apigw_event("DELETE", "/api/ui/payments/methods/Zelle"), None)
    assert deleted["statusCode"] == 200
    assert "Payment method deleted successfully" in deleted["body"]
    deleted_soup = BeautifulSoup(deleted["body"], "html.parser")
    remaining_names = [el.get_text(strip=True) for el in deleted_soup.select(".kw-card .kw-h6")]
    assert "Zelle" not in remaining_names
    assert remaining_names == ["Cash", "Check"]


def test_payments_escapes_xss_method_name(dynamodb_table: Any, s3_bucket: Any) -> None:
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "ada@example.com",
            "preferences": {"paymentMethods": [{"name": "<script>alert(1)</script>", "qrCodeUrl": None}]},
        }
    )
    resp = rest_payments.lambda_handler(_apigw_event("GET", "/api/ui/payments"), None)
    assert resp["statusCode"] == 200
    assert "<script>alert(1)</script>" not in resp["body"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in resp["body"]
