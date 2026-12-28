from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import boto3
from botocore.exceptions import ClientError

from src.handlers.rest_account import lambda_handler, router
from src.utils.errors import ErrorCode


def _apigw_event(
    method: str,
    path: str,
    *,
    sub: str = "user-123-456",
    email: str | None = "scout@example.com",
    groups: list[str] | None = None,
    mfa: bool = False,
    body: Any = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    merged_headers: dict[str, str] = {"X-Requested-With": "fetch", "Content-Type": "application/json"}
    if headers:
        merged_headers.update(headers)
    claims: dict[str, Any] = {"sub": sub, "token_use": "id", "mfa": mfa}
    if email is not None:
        claims["email"] = email
    if groups is not None:
        claims["cognito:groups"] = groups
    return {
        "httpMethod": method,
        "path": path,
        "headers": merged_headers,
        "body": json.dumps(body) if body is not None else None,
        "requestContext": {"requestId": "req-1", "authorizer": {"claims": claims}},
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
        ("GET", "/api/v1/account/me"),
        ("GET", "/api/ui/account/me"),
        ("GET", "/api/ui/account/shell"),
        ("PATCH", "/api/v1/account/profile"),
        ("PATCH", "/api/v1/account/preferences"),
    }.issubset(keys)


def test_get_me_creates_account_and_returns_existing(dynamodb_table: Any) -> None:
    resp = lambda_handler(_apigw_event("GET", "/api/v1/account/me", email="new@example.com"), None)
    assert resp["statusCode"] == 200
    assert resp["headers"]["Cache-Control"] == "no-store"
    data = json.loads(resp["body"])
    assert data["accountId"] == "ACCOUNT#user-123-456"
    assert data["email"] == "new@example.com"
    assert "emailSearchKey" not in data
    assert data["preferences"] == {}
    assert data["createdAt"].endswith("Z")
    assert data["updatedAt"].endswith("Z")
    stored = _accounts_table().get_item(Key={"accountId": "ACCOUNT#user-123-456"})["Item"]
    assert stored["emailSearchKey"] == "EMAIL"
    assert stored["email"] == "new@example.com"

    ui_resp = lambda_handler(_apigw_event("GET", "/api/ui/account/me", email="other@example.com"), None)
    assert ui_resp["statusCode"] == 200
    ui_data = json.loads(ui_resp["body"])
    assert ui_data["email"] == "new@example.com"
    assert "emailSearchKey" not in ui_data


def test_get_me_and_shell_omit_empty_or_absent_email(dynamodb_table: Any) -> None:
    for sub, email in (("no-email-user", None), ("blank-email-user", "   ")):
        me_resp = lambda_handler(_apigw_event("GET", "/api/v1/account/me", sub=sub, email=email), None)
        assert me_resp["statusCode"] == 200
        me_data = json.loads(me_resp["body"])
        assert "email" not in me_data
        assert "emailSearchKey" not in me_data
        stored = _accounts_table().get_item(Key={"accountId": f"ACCOUNT#{sub}"})["Item"]
        assert "email" not in stored
        assert "emailSearchKey" not in stored

    for sub, email in (("shell-no-email", None), ("shell-blank-email", " \t ")):
        shell_resp = lambda_handler(_apigw_event("GET", "/api/ui/account/shell", sub=sub, email=email), None)
        assert shell_resp["statusCode"] == 200
        shell_data = json.loads(shell_resp["body"])
        assert shell_data["email"] == ""
        assert shell_data["displayName"] == ""
        stored = _accounts_table().get_item(Key={"accountId": f"ACCOUNT#{sub}"})["Item"]
        assert "email" not in stored
        assert "emailSearchKey" not in stored


def test_get_me_handles_concurrent_creation_and_errors(dynamodb_table: Any) -> None:
    existing = {
        "accountId": "ACCOUNT#user-123-456",
        "email": "race@example.com",
        "preferences": {},
    }
    with (
        patch("src.handlers.rest_account._get_account_consistent", side_effect=[None, existing]),
        patch(
            "src.handlers.rest_account.tables.accounts.put_item",
            side_effect=ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "exists"}},
                "PutItem",
            ),
        ),
    ):
        resp = lambda_handler(_apigw_event("GET", "/api/v1/account/me"), None)
    assert resp["statusCode"] == 200
    assert json.loads(resp["body"])["email"] == "race@example.com"

    with (
        patch("src.handlers.rest_account._get_account_consistent", return_value=None),
        patch(
            "src.handlers.rest_account.tables.accounts.put_item",
            side_effect=ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "exists"}},
                "PutItem",
            ),
        ),
    ):
        fallback = lambda_handler(_apigw_event("GET", "/api/v1/account/me"), None)
    assert fallback["statusCode"] == 200

    with patch(
        "src.handlers.rest_account.tables.accounts.put_item",
        side_effect=ClientError({"Error": {"Code": "InternalServerError", "Message": "boom"}}, "PutItem"),
    ):
        err = lambda_handler(_apigw_event("GET", "/api/v1/account/me", sub="err-user"), None)
    assert err["statusCode"] == 500


def test_get_shell_returns_counts_and_display_name(dynamodb_table: Any) -> None:
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "scout@example.com",
            "givenName": "Ada",
            "familyName": "Lovelace",
            "preferences": {},
        }
    )
    _profiles_table().put_item(
        Item={"ownerAccountId": "ACCOUNT#user-123-456", "profileId": "PROFILE#1", "sellerName": "S1"}
    )
    _shares_table().put_item(
        Item={"profileId": "PROFILE#2", "targetAccountId": "ACCOUNT#user-123-456", "ownerAccountId": "ACCOUNT#other"}
    )
    resp = lambda_handler(
        _apigw_event("GET", "/api/ui/account/shell", groups=["ADMIN"], mfa=True),
        None,
    )
    assert resp["statusCode"] == 200
    assert resp["headers"]["Cache-Control"] == "no-store"
    body = json.loads(resp["body"])
    assert body == {
        "accountId": "ACCOUNT#user-123-456",
        "email": "scout@example.com",
        "displayName": "Ada Lovelace",
        "isAdmin": True,
        "hasMfa": True,
        "ownedProfileCount": 1,
        "sharedProfileCount": 1,
    }


def test_update_profile_success_and_validation(dynamodb_table: Any) -> None:
    missing = lambda_handler(_apigw_event("PATCH", "/api/v1/account/profile", body={"givenName": "Ada"}), None)
    assert missing["statusCode"] == 404

    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "a@example.com",
            "emailSearchKey": "EMAIL",
            "preferences": {},
        }
    )
    bad_body = lambda_handler(_apigw_event("PATCH", "/api/v1/account/profile", body=["bad"]), None)
    assert bad_body["statusCode"] == 400

    empty_body = lambda_handler(_apigw_event("PATCH", "/api/v1/account/profile", body={}), None)
    assert empty_body["statusCode"] == 400

    bool_unit = lambda_handler(_apigw_event("PATCH", "/api/v1/account/profile", body={"unitNumber": True}), None)
    assert bool_unit["statusCode"] == 400

    frac_unit = lambda_handler(_apigw_event("PATCH", "/api/v1/account/profile", body={"unitNumber": 42.7}), None)
    assert frac_unit["statusCode"] == 400

    for raw_bad in ('{"unitNumber": NaN}', '{"unitNumber": Infinity}', '{"unitNumber": -Infinity}'):
        bad_float_event = _apigw_event("PATCH", "/api/v1/account/profile")
        bad_float_event["body"] = raw_bad
        bad_float_resp = lambda_handler(bad_float_event, None)
        assert bad_float_resp["statusCode"] == 400

    int_float_unit = lambda_handler(_apigw_event("PATCH", "/api/v1/account/profile", body={"unitNumber": 7.0}), None)
    assert int_float_unit["statusCode"] == 200
    assert json.loads(int_float_unit["body"])["unitNumber"] == 7

    cleared_empty = lambda_handler(_apigw_event("PATCH", "/api/v1/account/profile", body={"unitNumber": ""}), None)
    assert cleared_empty["statusCode"] == 200
    assert "unitNumber" not in json.loads(cleared_empty["body"])

    _accounts_table().update_item(
        Key={"accountId": "ACCOUNT#user-123-456"},
        UpdateExpression="SET unitNumber = :n",
        ExpressionAttributeValues={":n": 42},
    )
    cleared_none = lambda_handler(_apigw_event("PATCH", "/api/v1/account/profile", body={"unitNumber": None}), None)
    assert cleared_none["statusCode"] == 200
    assert "unitNumber" not in json.loads(cleared_none["body"])
    assert "unitNumber" not in _accounts_table().get_item(Key={"accountId": "ACCOUNT#user-123-456"})["Item"]

    ignored_null_text = lambda_handler(
        _apigw_event("PATCH", "/api/v1/account/profile", body={"givenName": None, "city": "Denver"}),
        None,
    )
    assert ignored_null_text["statusCode"] == 200
    assert json.loads(ignored_null_text["body"])["city"] == "Denver"

    non_str = lambda_handler(_apigw_event("PATCH", "/api/v1/account/profile", body={"city": 123}), None)
    assert non_str["statusCode"] == 400

    ok = lambda_handler(
        _apigw_event(
            "PATCH",
            "/api/v1/account/profile",
            body={
                "givenName": "  Ada ",
                "familyName": " Lovelace ",
                "city": " Austin ",
                "state": " TX ",
                "unitType": " Pack ",
                "unitNumber": "42",
            },
        ),
        None,
    )
    assert ok["statusCode"] == 200
    attrs = json.loads(ok["body"])
    assert "emailSearchKey" not in attrs
    assert attrs["givenName"] == "Ada"
    assert attrs["familyName"] == "Lovelace"
    assert attrs["city"] == "Austin"
    assert attrs["state"] == "TX"
    assert attrs["unitType"] == "Pack"
    assert attrs["unitNumber"] == 42

    with patch(
        "src.handlers.rest_account.tables.accounts.update_item",
        side_effect=ClientError({"Error": {"Code": "InternalServerError", "Message": "boom"}}, "UpdateItem"),
    ):
        err = lambda_handler(_apigw_event("PATCH", "/api/v1/account/profile", body={"city": "LA"}), None)
    assert err["statusCode"] == 500


def test_update_preferences_preserves_payment_methods_and_locks(dynamodb_table: Any) -> None:
    missing = lambda_handler(_apigw_event("PATCH", "/api/v1/account/preferences", body={"theme": "dark"}), None)
    assert missing["statusCode"] == 404

    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "a@example.com",
            "emailSearchKey": "EMAIL",
            "preferences": {"paymentMethods": [{"name": "Venmo", "qrCodeUrl": "payment-qr-codes/user-123-456/a.png"}]},
        }
    )
    resp = lambda_handler(_apigw_event("PATCH", "/api/v1/account/preferences", body={"theme": "dark"}), None)
    assert resp["statusCode"] == 200
    pref_body = json.loads(resp["body"])
    assert "emailSearchKey" not in pref_body
    prefs = pref_body["preferences"]
    assert prefs["theme"] == "dark"
    assert prefs["paymentMethods"][0]["name"] == "Venmo"

    rejected_pm = lambda_handler(
        _apigw_event("PATCH", "/api/v1/account/preferences", body={"theme": "dark", "paymentMethods": []}),
        None,
    )
    assert rejected_pm["statusCode"] == 400
    assert json.loads(rejected_pm["body"])["errorCode"] == ErrorCode.INVALID_INPUT
    assert "paymentMethods" in json.loads(rejected_pm["body"])["error"]["message"]

    _accounts_table().put_item(Item={"accountId": "ACCOUNT#no-prefs", "email": "b@example.com"})
    no_prefs_resp = lambda_handler(
        _apigw_event("PATCH", "/api/v1/account/preferences", sub="no-prefs", body={"theme": "light"}),
        None,
    )
    assert no_prefs_resp["statusCode"] == 200
    assert json.loads(no_prefs_resp["body"])["preferences"] == {"theme": "light"}

    with patch(
        "src.handlers.rest_account.tables.accounts.update_item",
        side_effect=ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException", "Message": "conflict"}},
            "UpdateItem",
        ),
    ):
        conflict = lambda_handler(_apigw_event("PATCH", "/api/v1/account/preferences", body={"theme": "x"}), None)
    assert conflict["statusCode"] == 409

    with patch(
        "src.handlers.rest_account.tables.accounts.update_item",
        side_effect=ClientError({"Error": {"Code": "InternalServerError", "Message": "boom"}}, "UpdateItem"),
    ):
        err = lambda_handler(_apigw_event("PATCH", "/api/v1/account/preferences", body={"theme": "x"}), None)
    assert err["statusCode"] == 500


def test_update_preferences_converts_floats_and_rejects_non_finite(dynamodb_table: Any) -> None:
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "a@example.com",
            "emailSearchKey": "EMAIL",
            "preferences": {},
        }
    )
    resp = lambda_handler(
        _apigw_event(
            "PATCH",
            "/api/v1/account/preferences",
            body={"goal": 125.5, "nested": {"ratio": 0.25}, "tiers": [1.5, 2]},
        ),
        None,
    )
    assert resp["statusCode"] == 200
    prefs = json.loads(resp["body"])["preferences"]
    assert prefs == {"goal": 125.5, "nested": {"ratio": 0.25}, "tiers": [1.5, 2]}

    for raw_bad in ('{"goal": NaN}', '{"goal": Infinity}', '{"nested": {"x": -Infinity}}'):
        event = _apigw_event("PATCH", "/api/v1/account/preferences")
        event["body"] = raw_bad
        bad = lambda_handler(event, None)
        assert bad["statusCode"] == 400
        assert json.loads(bad["body"])["error"]["message"] == "Preferences numbers must be finite"


def test_update_preferences_normalizes_show_read_only_profiles(dynamodb_table: Any) -> None:
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "a@example.com",
            "emailSearchKey": "EMAIL",
            "preferences": {},
        }
    )
    cases = [
        (True, True),
        (False, False),
        ("true", True),
        (" TRUE ", True),
        ("1", True),
        ("on", True),
        ("yes", True),
        ("false", False),
        ("0", False),
        ("off", False),
        ("no", False),
        ("", False),
    ]
    for raw, expected in cases:
        resp = lambda_handler(
            _apigw_event("PATCH", "/api/v1/account/preferences", body={"showReadOnlyProfiles": raw}),
            None,
        )
        assert resp["statusCode"] == 200, raw
        assert json.loads(resp["body"])["preferences"]["showReadOnlyProfiles"] is expected

    for bad_value in ("maybe", 123, None, ["true"]):
        resp = lambda_handler(
            _apigw_event("PATCH", "/api/v1/account/preferences", body={"showReadOnlyProfiles": bad_value}),
            None,
        )
        assert resp["statusCode"] == 400, bad_value
        assert json.loads(resp["body"])["errorCode"] == ErrorCode.INVALID_INPUT
