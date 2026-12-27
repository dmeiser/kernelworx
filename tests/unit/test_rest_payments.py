from __future__ import annotations

import json
import os
from typing import Any
from unittest.mock import patch

import boto3

from src.handlers.rest_payments import lambda_handler, router
from src.utils.errors import AppError, ErrorCode

_PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _apigw_event(
    method: str,
    path: str,
    *,
    sub: str = "user-123-456",
    body: Any = None,
) -> dict[str, Any]:
    return {
        "httpMethod": method,
        "path": path,
        "headers": {"X-Requested-With": "fetch", "Content-Type": "application/json"},
        "body": json.dumps(body) if body is not None else None,
        "requestContext": {
            "requestId": "req-1",
            "authorizer": {"claims": {"sub": sub, "token_use": "id", "mfa": False}},
        },
    }


def _accounts_table() -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-accounts-ue1-dev")


def _profiles_table() -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-profiles-v2-ue1-dev")


def _shares_table() -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-shares-ue1-dev")


def test_routes_registered_on_router() -> None:
    keys = {(spec.method, spec.pattern) for spec in router.list_routes()}
    assert {
        ("GET", "/api/v1/payments/methods"),
        ("GET", "/api/v1/payments/profiles/{profileId}/methods"),
        ("POST", "/api/v1/payments/methods"),
        ("PATCH", "/api/v1/payments/methods/{name}"),
        ("DELETE", "/api/v1/payments/methods/{name}"),
        ("POST", "/api/v1/payments/methods/{name}/qr-upload"),
        ("POST", "/api/v1/payments/methods/{name}/qr-confirm"),
        ("DELETE", "/api/v1/payments/methods/{name}/qr"),
    }.issubset(keys)


def test_list_create_rename_delete_payment_methods(dynamodb_table: Any, s3_bucket: Any) -> None:
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "a@example.com",
            "preferences": {"paymentMethods": []},
        }
    )

    bad_body = lambda_handler(_apigw_event("POST", "/api/v1/payments/methods", body=["bad"]), None)
    assert bad_body["statusCode"] == 400
    empty_name = lambda_handler(_apigw_event("POST", "/api/v1/payments/methods", body={"name": "  "}), None)
    assert empty_name["statusCode"] == 400
    for unsafe_name in ("Venmo/Personal", "Venmo\\Personal", "Venmo\x00Pay", ".", ".."):
        bad_create = lambda_handler(_apigw_event("POST", "/api/v1/payments/methods", body={"name": unsafe_name}), None)
        assert bad_create["statusCode"] == 400

    created = lambda_handler(_apigw_event("POST", "/api/v1/payments/methods", body={"name": "Venmo"}), None)
    assert created["statusCode"] == 201
    assert json.loads(created["body"]) == {"name": "Venmo", "qrCodeUrl": None}

    listed = lambda_handler(_apigw_event("GET", "/api/v1/payments/methods"), None)
    assert listed["statusCode"] == 200
    assert [m["name"] for m in json.loads(listed["body"])] == ["Cash", "Check", "Venmo"]

    reserved_rename = lambda_handler(
        _apigw_event("PATCH", "/api/v1/payments/methods/Cash", body={"newName": "Card"}),
        None,
    )
    assert reserved_rename["statusCode"] == 400
    for unsafe_name in ("Zelle/Biz", "Zelle\\Biz", "Zelle\x00Biz", ".", ".."):
        bad_rename = lambda_handler(
            _apigw_event("PATCH", "/api/v1/payments/methods/Venmo", body={"newName": unsafe_name}),
            None,
        )
        assert bad_rename["statusCode"] == 400

    renamed = lambda_handler(
        _apigw_event("PATCH", "/api/v1/payments/methods/Venmo", body={"newName": "Zelle"}),
        None,
    )
    assert renamed["statusCode"] == 200
    assert json.loads(renamed["body"]) == {"name": "Zelle", "qrCodeUrl": None}

    deleted = lambda_handler(_apigw_event("DELETE", "/api/v1/payments/methods/Zelle"), None)
    assert deleted["statusCode"] == 200
    assert json.loads(deleted["body"]) == {"deleted": True}


def test_qr_upload_confirm_list_and_delete(dynamodb_table: Any, s3_bucket: Any) -> None:
    bucket = os.environ["EXPORTS_BUCKET"]
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "a@example.com",
            "preferences": {"paymentMethods": [{"name": "Venmo", "qrCodeUrl": None}]},
        }
    )

    upload = lambda_handler(_apigw_event("POST", "/api/v1/payments/methods/Venmo/qr-upload"), None)
    assert upload["statusCode"] == 200
    upload_data = json.loads(upload["body"])
    s3_key = upload_data["s3Key"]
    assert s3_key.startswith("payment-qr-codes/user-123-456/")
    assert "uploadUrl" in upload_data
    assert "fields" in upload_data

    s3_bucket.put_object(Bucket=bucket, Key=s3_key, Body=_PNG_BYTES, ContentType="image/png")
    confirm = lambda_handler(
        _apigw_event("POST", "/api/v1/payments/methods/Venmo/qr-confirm", body={"s3Key": s3_key}),
        None,
    )
    assert confirm["statusCode"] == 200
    confirm_data = json.loads(confirm["body"])
    assert confirm_data["name"] == "Venmo"
    assert confirm_data["qrCodeUrl"].startswith("https://")

    second_upload = lambda_handler(_apigw_event("POST", "/api/v1/payments/methods/Venmo/qr-upload"), None)
    second_key = json.loads(second_upload["body"])["s3Key"]
    s3_bucket.put_object(Bucket=bucket, Key=second_key, Body=_PNG_BYTES, ContentType="image/png")
    confirm_replace = lambda_handler(
        _apigw_event("POST", "/api/v1/payments/methods/Venmo/qr-confirm", body={"s3Key": second_key}),
        None,
    )
    assert confirm_replace["statusCode"] == 200

    confirm_same = lambda_handler(
        _apigw_event("POST", "/api/v1/payments/methods/Venmo/qr-confirm", body={"s3Key": second_key}),
        None,
    )
    assert confirm_same["statusCode"] == 200

    listed = lambda_handler(_apigw_event("GET", "/api/v1/payments/methods"), None)
    venmo = next(m for m in json.loads(listed["body"]) if m["name"] == "Venmo")
    assert venmo["qrCodeUrl"].startswith("https://")

    deleted_qr = lambda_handler(_apigw_event("DELETE", "/api/v1/payments/methods/Venmo/qr"), None)
    assert deleted_qr["statusCode"] == 200
    assert json.loads(deleted_qr["body"]) == {"deleted": True}

    with patch("src.handlers.rest_payments._validate_s3_object_exists") as mock_s3_check:
        missing_method = lambda_handler(
            _apigw_event("POST", "/api/v1/payments/methods/Ghost/qr-confirm", body={"s3Key": s3_key}),
            None,
        )
    assert missing_method["statusCode"] == 404
    mock_s3_check.assert_not_called()


def test_profile_payment_methods_access_and_qr_redaction(dynamodb_table: Any, s3_bucket: Any) -> None:
    owner_sub = "owner-1"
    owner_id = f"ACCOUNT#{owner_sub}"
    qr_key = f"payment-qr-codes/{owner_sub}/qr.png"
    s3_bucket.put_object(Bucket=os.environ["EXPORTS_BUCKET"], Key=qr_key, Body=_PNG_BYTES, ContentType="image/png")
    _accounts_table().put_item(
        Item={
            "accountId": owner_id,
            "email": "owner@example.com",
            "preferences": {
                "paymentMethods": [
                    {"name": "Venmo", "qrCodeUrl": qr_key},
                    {"name": "BadKey", "qrCodeUrl": "payment-qr-codes/other-user/x.png"},
                ]
            },
        }
    )
    _profiles_table().put_item(Item={"ownerAccountId": owner_id, "profileId": "PROFILE#p1", "sellerName": "Scout"})

    owner_resp = lambda_handler(
        _apigw_event("GET", "/api/v1/payments/profiles/PROFILE#p1/methods", sub=owner_sub),
        None,
    )
    assert owner_resp["statusCode"] == 200
    owner_methods = {m["name"]: m["qrCodeUrl"] for m in json.loads(owner_resp["body"])}
    assert owner_methods["Venmo"].startswith("https://")
    assert owner_methods["BadKey"] is None

    with patch(
        "src.handlers.rest_payments.generate_presigned_get_url",
        side_effect=AppError(ErrorCode.INTERNAL_ERROR, "s3 down"),
    ):
        err_resp = lambda_handler(
            _apigw_event("GET", "/api/v1/payments/profiles/PROFILE#p1/methods", sub=owner_sub),
            None,
        )
    assert err_resp["statusCode"] == 500

    unrelated = lambda_handler(
        _apigw_event("GET", "/api/v1/payments/profiles/PROFILE#p1/methods", sub="stranger"),
        None,
    )
    assert unrelated["statusCode"] == 404

    _shares_table().put_item(
        Item={
            "profileId": "PROFILE#p1",
            "targetAccountId": "ACCOUNT#reader",
            "ownerAccountId": owner_id,
            "permissions": ["READ"],
        }
    )
    reader_resp = lambda_handler(
        _apigw_event("GET", "/api/v1/payments/profiles/PROFILE#p1/methods", sub="reader"),
        None,
    )
    assert reader_resp["statusCode"] == 200
    reader_methods = {m["name"]: m["qrCodeUrl"] for m in json.loads(reader_resp["body"])}
    assert reader_methods["Venmo"] is None

    _shares_table().put_item(
        Item={
            "profileId": "PROFILE#p1",
            "targetAccountId": "ACCOUNT#writer",
            "permissions": ["WRITE"],
        }
    )
    writer_resp = lambda_handler(
        _apigw_event("GET", "/api/v1/payments/profiles/PROFILE#p1/methods", sub="writer"),
        None,
    )
    assert writer_resp["statusCode"] == 200
    writer_methods = {m["name"]: m["qrCodeUrl"] for m in json.loads(writer_resp["body"])}
    assert writer_methods["Venmo"].startswith("https://")

    _shares_table().put_item(
        Item={
            "profileId": "PROFILE#p1",
            "targetAccountId": "ACCOUNT#empty-perm",
            "ownerAccountId": owner_id,
            "permissions": [],
        }
    )
    empty_perm = lambda_handler(
        _apigw_event("GET", "/api/v1/payments/profiles/PROFILE#p1/methods", sub="empty-perm"),
        None,
    )
    assert empty_perm["statusCode"] == 404

    _shares_table().put_item(
        Item={
            "profileId": "PROFILE#missing",
            "targetAccountId": "ACCOUNT#legacy",
            "permissions": ["READ"],
        }
    )
    missing_gsi = lambda_handler(
        _apigw_event("GET", "/api/v1/payments/profiles/PROFILE#missing/methods", sub="legacy"),
        None,
    )
    assert missing_gsi["statusCode"] == 404

    _shares_table().put_item(
        Item={
            "profileId": "PROFILE#p1",
            "targetAccountId": "ACCOUNT#stale",
            "ownerAccountId": "ACCOUNT#old-owner",
            "permissions": ["WRITE"],
        }
    )
    stale = lambda_handler(
        _apigw_event("GET", "/api/v1/payments/profiles/PROFILE#p1/methods", sub="stale"),
        None,
    )
    assert stale["statusCode"] == 404
