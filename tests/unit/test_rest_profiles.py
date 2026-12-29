# cspell:ignore collab
from __future__ import annotations

import base64
import json
import time
from typing import Any
from unittest.mock import patch

import boto3
from botocore.exceptions import ClientError

from src.handlers.rest_profiles import lambda_handler, router
from src.handlers.transfer_profile_ownership import _ShareRepair, _ShareRepairFailures
from src.utils.errors import AppError, ErrorCode


def _apigw_event(
    method: str,
    path: str,
    *,
    sub: str = "owner-1",
    groups: list[str] | None = None,
    mfa: bool = False,
    body: Any = None,
    query: dict[str, str] | None = None,
) -> dict[str, Any]:
    claims: dict[str, Any] = {"sub": sub, "token_use": "id", "mfa": mfa}
    if groups is not None:
        claims["cognito:groups"] = groups
    return {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": query or {},
        "headers": {"X-Requested-With": "fetch", "Content-Type": "application/json"},
        "body": json.dumps(body) if body is not None else None,
        "requestContext": {"requestId": "req-1", "authorizer": {"claims": claims}},
    }


def _table(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _accounts() -> Any:
    return _table("kernelworx-accounts-ue1-dev")


def _profiles() -> Any:
    return _table("kernelworx-profiles-v2-ue1-dev")


def _campaigns() -> Any:
    return _table("kernelworx-campaigns-v2-ue1-dev")


def _orders() -> Any:
    return _table("kernelworx-orders-v2-ue1-dev")


def _shares() -> Any:
    return _table("kernelworx-shares-ue1-dev")


def _invites() -> Any:
    return _table("kernelworx-invites-ue1-dev")


def _units() -> Any:
    return _table("kernelworx-units-ue1-dev")


def _ledger() -> Any:
    return _table("kernelworx-unit-campaign-ledger-ue1-dev")


def test_routes_order_and_registration() -> None:
    routes = [(spec.method, spec.pattern) for spec in router.list_routes()]
    assert routes.index(("GET", "/api/v1/profiles/shared")) < routes.index(("GET", "/api/v1/profiles/{profileId}"))
    assert routes.index(("POST", "/api/v1/profiles/invites/redeem")) < routes.index(
        ("GET", "/api/v1/profiles/{profileId}")
    )


def test_list_create_get_update_profiles(dynamodb_table: Any) -> None:
    bad_body = lambda_handler(_apigw_event("POST", "/api/v1/profiles", body=["bad"]), None)
    assert bad_body["statusCode"] == 400
    bad_name = lambda_handler(_apigw_event("POST", "/api/v1/profiles", body={"sellerName": " "}), None)
    assert bad_name["statusCode"] == 400
    long_name = lambda_handler(_apigw_event("POST", "/api/v1/profiles", body={"sellerName": "a" * 101}), None)
    assert long_name["statusCode"] == 400
    bad_ut = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles", body={"sellerName": "Sam", "unitType": "Squad"}),
        None,
    )
    assert bad_ut["statusCode"] == 400
    for extra_ut in ("Club", "District", "Council", "Other"):
        ok_ut = lambda_handler(
            _apigw_event("POST", "/api/v1/profiles", body={"sellerName": f"Sam {extra_ut}", "unitType": extra_ut}),
            None,
        )
        assert ok_ut["statusCode"] == 201
        assert json.loads(ok_ut["body"])["unitType"] == extra_ut
    bool_un = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles", body={"sellerName": "Sam", "unitNumber": True}),
        None,
    )
    assert bool_un["statusCode"] == 400

    p1 = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles", body={"sellerName": "  Sam ", "unitType": "Pack", "unitNumber": "12"}),
        None,
    )
    assert p1["statusCode"] == 201
    p1_data = json.loads(p1["body"])
    p1_id = p1_data["profileId"]
    assert p1_data["sellerName"] == "Sam"
    assert p1_data["unitNumber"] == 12

    p2 = lambda_handler(_apigw_event("POST", "/api/v1/profiles", body={"sellerName": "Max", "unitNumber": ""}), None)
    assert p2["statusCode"] == 201

    _campaigns().put_item(Item={"profileId": p1_id, "campaignId": "CAMPAIGN#c1", "campaignName": "Fall"})
    _profiles().update_item(
        Key={"ownerAccountId": "ACCOUNT#owner-1", "profileId": p1_id},
        UpdateExpression="SET latestCampaignId = :cid",
        ExpressionAttributeValues={":cid": "CAMPAIGN#c1"},
    )

    bad_limit = lambda_handler(_apigw_event("GET", "/api/v1/profiles", query={"limit": "abc"}), None)
    assert bad_limit["statusCode"] == 400
    oob_limit = lambda_handler(_apigw_event("GET", "/api/v1/profiles", query={"limit": "101"}), None)
    assert oob_limit["statusCode"] == 400
    bad_cursor = lambda_handler(_apigw_event("GET", "/api/v1/profiles", query={"nextToken": "not-base64!!!"}), None)
    assert bad_cursor["statusCode"] == 400
    non_ascii_cursor = lambda_handler(_apigw_event("GET", "/api/v1/profiles", query={"nextToken": "café"}), None)
    assert non_ascii_cursor["statusCode"] == 400
    empty_pid_cursor = base64.urlsafe_b64encode(
        json.dumps({"ownerAccountId": "ACCOUNT#owner-1", "profileId": ""}).encode()
    ).decode()
    assert (
        lambda_handler(_apigw_event("GET", "/api/v1/profiles", query={"nextToken": empty_pid_cursor}), None)[
            "statusCode"
        ]
        == 400
    )
    non_dict_cursor = base64.urlsafe_b64encode(b"[]").decode()
    assert (
        lambda_handler(_apigw_event("GET", "/api/v1/profiles", query={"nextToken": non_dict_cursor}), None)[
            "statusCode"
        ]
        == 400
    )
    wrong_owner_cursor = base64.urlsafe_b64encode(
        json.dumps({"ownerAccountId": "ACCOUNT#other", "profileId": p1_id}).encode()
    ).decode()
    forged = lambda_handler(_apigw_event("GET", "/api/v1/profiles", query={"nextToken": wrong_owner_cursor}), None)
    assert forged["statusCode"] == 400

    page1 = lambda_handler(_apigw_event("GET", "/api/v1/profiles", query={"limit": "1"}), None)
    assert page1["statusCode"] == 200
    page1_data = json.loads(page1["body"])
    assert len(page1_data["profiles"]) == 1
    assert page1_data["nextToken"] is not None

    page2 = lambda_handler(
        _apigw_event("GET", "/api/v1/profiles", query={"limit": "1", "nextToken": page1_data["nextToken"]}),
        None,
    )
    assert page2["statusCode"] == 200
    assert len(json.loads(page2["body"])["profiles"]) == 1

    fetched = lambda_handler(_apigw_event("GET", f"/api/v1/profiles/{p1_id}"), None)
    assert fetched["statusCode"] == 200
    fetched_body = json.loads(fetched["body"])
    assert fetched_body["isOwner"] is True
    assert fetched_body["latestCampaign"]["campaignId"] == "CAMPAIGN#c1"

    empty_patch = lambda_handler(_apigw_event("PATCH", f"/api/v1/profiles/{p1_id}", body={}), None)
    assert empty_patch["statusCode"] == 400

    patched = lambda_handler(
        _apigw_event("PATCH", f"/api/v1/profiles/{p1_id}", body={"sellerName": "Samuel", "unitNumber": 99}),
        None,
    )
    assert patched["statusCode"] == 200
    patched_body = json.loads(patched["body"])
    assert patched_body["sellerName"] == "Samuel"
    assert patched_body["latestCampaign"]["campaignId"] == "CAMPAIGN#c1"

    _campaigns().update_item(
        Key={"profileId": p1_id, "campaignId": "CAMPAIGN#c1"},
        UpdateExpression="SET isActive = :inactive",
        ExpressionAttributeValues={":inactive": False},
    )
    deactivated = lambda_handler(_apigw_event("GET", f"/api/v1/profiles/{p1_id}"), None)
    assert deactivated["statusCode"] == 200
    assert json.loads(deactivated["body"])["latestCampaign"] is None

    # Fallback query via profileId-createdAt-index finds newest active campaign when pinned one is inactive or missing.
    _campaigns().put_item(
        Item={
            "profileId": p1_id,
            "campaignId": "CAMPAIGN#c-older-active",
            "campaignName": "Older Active",
            "createdAt": "2026-01-01T00:00:00Z",
            "isActive": True,
            "publicOrders": {"enabled": True},
            "publicOrderCount": 3,
        }
    )
    _campaigns().put_item(
        Item={
            "profileId": p1_id,
            "campaignId": "CAMPAIGN#c-newest-inactive",
            "campaignName": "Newest Inactive",
            "createdAt": "2026-12-01T00:00:00Z",
            "isActive": False,
        }
    )
    fallback_resp = lambda_handler(_apigw_event("GET", f"/api/v1/profiles/{p1_id}"), None)
    assert fallback_resp["statusCode"] == 200
    fallback_latest = json.loads(fallback_resp["body"])["latestCampaign"]
    assert fallback_latest["campaignId"] == "CAMPAIGN#c-older-active"
    assert "publicOrders" not in fallback_latest
    assert "publicOrderCount" not in fallback_latest
    _campaigns().delete_item(Key={"profileId": p1_id, "campaignId": "CAMPAIGN#c-older-active"})
    _campaigns().delete_item(Key={"profileId": p1_id, "campaignId": "CAMPAIGN#c-newest-inactive"})

    with patch(
        "src.handlers.rest_profiles.tables.profiles.update_item",
        side_effect=ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException", "Message": "missing"}},
            "UpdateItem",
        ),
    ):
        missing_patch = lambda_handler(
            _apigw_event("PATCH", f"/api/v1/profiles/{p1_id}", body={"sellerName": "Ghost"}),
            None,
        )
    assert missing_patch["statusCode"] == 404

    with patch(
        "src.handlers.rest_profiles.tables.profiles.update_item",
        side_effect=ClientError({"Error": {"Code": "InternalServerError", "Message": "boom"}}, "UpdateItem"),
    ):
        err_patch = lambda_handler(
            _apigw_event("PATCH", f"/api/v1/profiles/{p1_id}", body={"sellerName": "Err"}),
            None,
        )
    assert err_patch["statusCode"] == 500

    stranger = lambda_handler(_apigw_event("GET", f"/api/v1/profiles/{p1_id}", sub="stranger"), None)
    assert stranger["statusCode"] == 404
    stranger_patch = lambda_handler(
        _apigw_event("PATCH", f"/api/v1/profiles/{p1_id}", sub="stranger", body={"sellerName": "X"}),
        None,
    )
    assert stranger_patch["statusCode"] == 404


def test_shared_profiles_and_share_crud(dynamodb_table: Any) -> None:
    _accounts().put_item(
        Item={"accountId": "ACCOUNT#collab-1", "email": "collab@example.com", "preferences": {"secret": "hidden"}}
    )
    _accounts().put_item(Item={"accountId": "ACCOUNT#owner-1", "email": "owner@example.com"})
    _profiles().put_item(Item={"ownerAccountId": "ACCOUNT#owner-1", "profileId": "PROFILE#p1", "sellerName": "Sam"})

    bad_email = lambda_handler(
        _apigw_event(
            "POST", "/api/v1/profiles/PROFILE#p1/shares", body={"targetAccountEmail": "", "permissions": ["READ"]}
        ),
        None,
    )
    assert bad_email["statusCode"] == 400
    bad_perms = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/shares",
            body={"targetAccountEmail": "collab@example.com", "permissions": []},
        ),
        None,
    )
    assert bad_perms["statusCode"] == 400
    bad_perm_val = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/shares",
            body={"targetAccountEmail": "collab@example.com", "permissions": ["ADMIN"]},
        ),
        None,
    )
    assert bad_perm_val["statusCode"] == 400
    missing_acct = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/shares",
            body={"targetAccountEmail": "nobody@example.com", "permissions": ["READ"]},
        ),
        None,
    )
    assert missing_acct["statusCode"] == 404
    self_share = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/shares",
            body={"targetAccountEmail": "owner@example.com", "permissions": ["READ"]},
        ),
        None,
    )
    assert self_share["statusCode"] == 400

    created = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/shares",
            body={"targetAccountEmail": "Collab@Example.com", "permissions": ["READ", "READ"]},
        ),
        None,
    )
    assert created["statusCode"] == 201
    assert json.loads(created["body"])["targetAccountId"] == "collab-1"

    dup = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/shares",
            body={"targetAccountEmail": "collab@example.com", "permissions": ["READ"]},
        ),
        None,
    )
    assert dup["statusCode"] == 409

    with patch(
        "src.handlers.rest_profiles.tables.shares.put_item",
        side_effect=ClientError({"Error": {"Code": "InternalServerError", "Message": "boom"}}, "PutItem"),
    ):
        put_err = lambda_handler(
            _apigw_event(
                "POST",
                "/api/v1/profiles/PROFILE#p1/shares",
                body={"targetAccountEmail": "collab@example.com", "permissions": ["READ"]},
            ),
            None,
        )
    assert put_err["statusCode"] == 500

    _shares().put_item(
        Item={
            "profileId": "PROFILE#stale",
            "targetAccountId": "ACCOUNT#collab-1",
            "ownerAccountId": "ACCOUNT#gone",
            "permissions": ["READ"],
        }
    )
    _shares().put_item(
        Item={
            "profileId": "PROFILE#no-owner",
            "targetAccountId": "ACCOUNT#collab-1",
            "permissions": ["READ"],
        }
    )
    _profiles().put_item(
        Item={"ownerAccountId": "ACCOUNT#owner-1", "profileId": "PROFILE#empty-perm", "sellerName": "E"}
    )
    _shares().put_item(
        Item={
            "profileId": "PROFILE#empty-perm",
            "targetAccountId": "ACCOUNT#collab-1",
            "ownerAccountId": "ACCOUNT#owner-1",
            "permissions": [],
        }
    )
    _profiles().put_item(Item={"ownerAccountId": "ACCOUNT#owner-1", "profileId": "PROFILE#bad-perm", "sellerName": "B"})
    _shares().put_item(
        Item={
            "profileId": "PROFILE#bad-perm",
            "targetAccountId": "ACCOUNT#collab-1",
            "ownerAccountId": "ACCOUNT#owner-1",
            "permissions": ["ADMIN"],
        }
    )
    shared = lambda_handler(_apigw_event("GET", "/api/v1/profiles/shared", sub="collab-1"), None)
    assert shared["statusCode"] == 200
    assert [p["profileId"] for p in json.loads(shared["body"])] == ["PROFILE#p1"]

    collab_get = lambda_handler(_apigw_event("GET", "/api/v1/profiles/PROFILE#p1", sub="collab-1"), None)
    assert collab_get["statusCode"] == 200
    assert json.loads(collab_get["body"])["isOwner"] is False

    empty_perm_get = lambda_handler(_apigw_event("GET", "/api/v1/profiles/PROFILE#empty-perm", sub="collab-1"), None)
    assert empty_perm_get["statusCode"] == 404
    bad_perm_get = lambda_handler(_apigw_event("GET", "/api/v1/profiles/PROFILE#bad-perm", sub="collab-1"), None)
    assert bad_perm_get["statusCode"] == 404

    stale_get = lambda_handler(_apigw_event("GET", "/api/v1/profiles/PROFILE#stale", sub="collab-1"), None)
    assert stale_get["statusCode"] == 404
    no_owner_get = lambda_handler(_apigw_event("GET", "/api/v1/profiles/PROFILE#no-owner", sub="collab-1"), None)
    assert no_owner_get["statusCode"] == 404

    collab_patch = lambda_handler(
        _apigw_event("PATCH", "/api/v1/profiles/PROFILE#p1", sub="collab-1", body={"sellerName": "Nope"}),
        None,
    )
    assert collab_patch["statusCode"] == 403

    read_list_shares = lambda_handler(_apigw_event("GET", "/api/v1/profiles/PROFILE#p1/shares", sub="collab-1"), None)
    assert read_list_shares["statusCode"] == 403
    stranger_list_shares = lambda_handler(
        _apigw_event("GET", "/api/v1/profiles/PROFILE#p1/shares", sub="stranger"),
        None,
    )
    assert stranger_list_shares["statusCode"] == 404

    owner_shares = lambda_handler(_apigw_event("GET", "/api/v1/profiles/PROFILE#p1/shares"), None)
    assert owner_shares["statusCode"] == 200
    shares_data = json.loads(owner_shares["body"])
    assert shares_data[0]["targetAccount"]["email"] == "collab@example.com"
    assert "preferences" not in shares_data[0]["targetAccount"]

    _shares().put_item(
        Item={
            "profileId": "PROFILE#p1",
            "targetAccountId": "ACCOUNT#writer",
            "ownerAccountId": "ACCOUNT#owner-1",
            "permissions": ["WRITE"],
        }
    )
    writer_shares = lambda_handler(_apigw_event("GET", "/api/v1/profiles/PROFILE#p1/shares", sub="writer"), None)
    assert writer_shares["statusCode"] == 200

    deleted = lambda_handler(_apigw_event("DELETE", "/api/v1/profiles/PROFILE#p1/shares/collab-1"), None)
    assert deleted["statusCode"] == 200
    assert json.loads(deleted["body"]) == {"deleted": True}

    _accounts().put_item(Item={"accountId": "ACCOUNT#mixed-1", "email": "MixedCase@Example.com"})
    mixed_share = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/shares",
            body={"targetAccountEmail": "  MixedCase@Example.com  ", "permissions": ["READ"]},
        ),
        None,
    )
    assert mixed_share["statusCode"] == 201
    assert json.loads(mixed_share["body"])["targetAccountId"] == "mixed-1"


def test_invites_crud_and_atomic_redeem(dynamodb_table: Any) -> None:
    _profiles().put_item(Item={"ownerAccountId": "ACCOUNT#owner-1", "profileId": "PROFILE#p1", "sellerName": "Sam"})

    bad_days = lambda_handler(
        _apigw_event(
            "POST", "/api/v1/profiles/PROFILE#p1/invites", body={"permissions": ["READ"], "expiresInDays": 15}
        ),
        None,
    )
    assert bad_days["statusCode"] == 400
    bool_days = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/invites",
            body={"permissions": ["READ"], "expiresInDays": True},
        ),
        None,
    )
    assert bool_days["statusCode"] == 400

    created = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/PROFILE#p1/invites", body={"permissions": ["WRITE"]}),
        None,
    )
    assert created["statusCode"] == 201
    invite_code = json.loads(created["body"])["inviteCode"]

    _invites().put_item(
        Item={
            "inviteCode": "USED123",
            "profileId": "PROFILE#p1",
            "ownerAccountId": "ACCOUNT#owner-1",
            "permissions": ["READ"],
            "expiresAt": int(time.time()) + 3600,
            "used": True,
        }
    )
    _invites().put_item(
        Item={
            "inviteCode": "EXPIRED123",
            "profileId": "PROFILE#p1",
            "ownerAccountId": "ACCOUNT#owner-1",
            "permissions": ["READ"],
            "expiresAt": int(time.time()) - 10,
            "used": False,
        }
    )
    _invites().put_item(
        Item={
            "inviteCode": "LEGACY123",
            "profileId": "PROFILE#p1",
            "ownerAccountId": "ACCOUNT#owner-1",
            "createdBy": "owner-1",
            "permissions": ["READ"],
            "expiresAt": int(time.time()) + 3600,
            "used": False,
        }
    )
    _invites().put_item(
        Item={
            "inviteCode": "NO-CREATOR",
            "profileId": "PROFILE#p1",
            "ownerAccountId": "ACCOUNT#owner-1",
            "permissions": ["READ"],
            "expiresAt": int(time.time()) + 3600,
            "expiresAtIso": "2099-01-01T00:00:00Z",
            "used": False,
        }
    )
    listed = lambda_handler(_apigw_event("GET", "/api/v1/profiles/PROFILE#p1/invites"), None)
    assert listed["statusCode"] == 200
    listed_by_code = {i["inviteCode"]: i for i in json.loads(listed["body"])}
    assert set(listed_by_code) == {invite_code, "LEGACY123", "NO-CREATOR"}
    assert listed_by_code["LEGACY123"]["createdByAccountId"] == "ACCOUNT#owner-1"
    assert listed_by_code["NO-CREATOR"]["createdByAccountId"] == ""
    assert all("expiresAtIso" not in item for item in listed_by_code.values())
    _invites().delete_item(Key={"inviteCode": "LEGACY123"})
    _invites().delete_item(Key={"inviteCode": "NO-CREATOR"})

    bad_redeem = lambda_handler(_apigw_event("POST", "/api/v1/profiles/invites/redeem", body={"inviteCode": ""}), None)
    assert bad_redeem["statusCode"] == 400
    expired_redeem = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/invites/redeem", sub="collab-1", body={"inviteCode": "EXPIRED123"}),
        None,
    )
    assert expired_redeem["statusCode"] == 404
    self_redeem = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/invites/redeem", sub="owner-1", body={"inviteCode": invite_code}),
        None,
    )
    assert self_redeem["statusCode"] == 400

    _invites().put_item(
        Item={
            "inviteCode": "STALE-PROFILE",
            "profileId": "PROFILE#missing",
            "ownerAccountId": "ACCOUNT#owner-1",
            "createdByAccountId": "ACCOUNT#owner-1",
            "permissions": ["READ"],
            "expiresAt": int(time.time()) + 3600,
        }
    )
    stale_redeem = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/invites/redeem", sub="collab-1", body={"inviteCode": "STALE-PROFILE"}),
        None,
    )
    assert stale_redeem["statusCode"] == 404

    _invites().put_item(
        Item={
            "inviteCode": "NO-OWNER",
            "permissions": ["READ"],
            "expiresAt": int(time.time()) + 3600,
        }
    )
    no_owner_redeem = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/invites/redeem", sub="collab-1", body={"inviteCode": "NO-OWNER"}),
        None,
    )
    assert no_owner_redeem["statusCode"] == 404

    redeemed = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/invites/redeem", sub="collab-1", body={"inviteCode": invite_code}),
        None,
    )
    assert redeemed["statusCode"] == 201
    assert json.loads(redeemed["body"])["targetAccountId"] == "collab-1"

    already_used = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/invites/redeem", sub="collab-2", body={"inviteCode": invite_code}),
        None,
    )
    assert already_used["statusCode"] == 404

    c2 = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/PROFILE#p1/invites", body={"permissions": ["READ"], "expiresInDays": 1}),
        None,
    )
    code2 = json.loads(c2["body"])["inviteCode"]
    dup_redeem = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/invites/redeem", sub="collab-1", body={"inviteCode": code2}),
        None,
    )
    assert dup_redeem["statusCode"] == 409

    with patch("src.handlers.rest_profiles.TransactUnitOfWork.commit") as mock_commit:
        mock_commit.side_effect = AppError(ErrorCode.CONFLICT, "canceled")
        race_404 = lambda_handler(
            _apigw_event("POST", "/api/v1/profiles/invites/redeem", sub="collab-3", body={"inviteCode": code2}),
            None,
        )
        assert race_404["statusCode"] == 404

        mock_commit.side_effect = AppError(ErrorCode.RESOURCE_BUSY, "busy")
        busy = lambda_handler(
            _apigw_event("POST", "/api/v1/profiles/invites/redeem", sub="collab-3", body={"inviteCode": code2}),
            None,
        )
        assert busy["statusCode"] == 503

    wrong_delete = lambda_handler(
        _apigw_event("DELETE", "/api/v1/profiles/PROFILE#p1/invites/NO-OWNER"),
        None,
    )
    assert wrong_delete["statusCode"] == 404

    del_resp = lambda_handler(_apigw_event("DELETE", f"/api/v1/profiles/PROFILE#p1/invites/{code2}"), None)
    assert del_resp["statusCode"] == 200
    assert json.loads(del_resp["body"]) == {"deleted": True}


def test_delete_profile_guards_and_cascade(dynamodb_table: Any, s3_bucket: Any) -> None:
    _profiles().put_item(Item={"ownerAccountId": "ACCOUNT#owner-1", "profileId": "PROFILE#p1", "sellerName": "Sam"})

    # Stale GSI row without canonical active MEMBER# row (and REMOVED rows) must not block deletion.
    with patch(
        "src.handlers.deletion_cascade.query_all_items",
        return_value=[
            {"pk": "UC#rem", "sk": "MEMBER#PROFILE#p1", "unitCampaignId": "UC#rem", "status": "REMOVED"},
            {"pk": "UC#stale", "sk": "MEMBER#PROFILE#p1", "unitCampaignId": "UC#stale", "status": "ACTIVE"},
        ],
    ):
        from src.handlers.deletion_cascade import _check_profile_unit_membership

        _check_profile_unit_membership("PROFILE#p1")

    _units().put_item(
        Item={
            "pk": "UC#1",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "unitCampaignId": "UC#1",
            "status": "ACTIVE",
        }
    )
    blocked_unit = lambda_handler(_apigw_event("DELETE", "/api/v1/profiles/PROFILE#p1"), None)
    assert blocked_unit["statusCode"] == 409
    _units().delete_item(Key={"pk": "UC#1", "sk": "MEMBER#PROFILE#p1"})

    _campaigns().put_item(Item={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c-guard"})
    _units().put_item(Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#c-guard", "sk": "GUARD", "activeUnitCampaignId": "UC#active"})
    blocked_guard = lambda_handler(_apigw_event("DELETE", "/api/v1/profiles/PROFILE#p1"), None)
    assert blocked_guard["statusCode"] == 409
    _units().delete_item(Key={"pk": "CAMPAIGN_JOIN#CAMPAIGN#c-guard", "sk": "GUARD"})
    _campaigns().delete_item(Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c-guard"})

    _ledger().put_item(Item={"pk": "UC#1", "sk": "CUSTODY#p1#0", "profileId": "PROFILE#p1", "withScoutQty": 0})
    _ledger().put_item(Item={"pk": "UC#1", "sk": "CUSTODY#p1#1", "profileId": "PROFILE#p1", "withScoutQty": 2})
    blocked_custody = lambda_handler(_apigw_event("DELETE", "/api/v1/profiles/PROFILE#p1"), None)
    assert blocked_custody["statusCode"] == 409
    assert json.loads(blocked_custody["body"])["error"]["details"]["subcode"] == "SCOUT_CUSTODY_NONZERO"
    _ledger().delete_item(Key={"pk": "UC#1", "sk": "CUSTODY#p1#1"})

    _campaigns().put_item(Item={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"})
    _orders().put_item(Item={"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#o1", "unitCampaignId": "UC#1"})
    blocked_uc_order = lambda_handler(_apigw_event("DELETE", "/api/v1/profiles/PROFILE#p1"), None)
    assert blocked_uc_order["statusCode"] == 409

    _orders().put_item(
        Item={"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#o1", "lineItems": [{"fulfilledQuantity": 1}]}
    )
    blocked_fulfilled = lambda_handler(_apigw_event("DELETE", "/api/v1/profiles/PROFILE#p1"), None)
    assert blocked_fulfilled["statusCode"] == 409

    _orders().put_item(
        Item={"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#o1", "lineItems": [{"fulfilledQuantity": 0}]}
    )
    _shares().put_item(
        Item={"profileId": "PROFILE#p1", "targetAccountId": "ACCOUNT#other", "ownerAccountId": "ACCOUNT#owner-1"}
    )
    _invites().put_item(Item={"inviteCode": "INV1", "profileId": "PROFILE#p1", "expiresAt": int(time.time()) + 3600})

    deleted = lambda_handler(_apigw_event("DELETE", "/api/v1/profiles/PROFILE#p1"), None)
    assert deleted["statusCode"] == 200
    assert json.loads(deleted["body"]) == {"deleted": True}
    assert (
        _profiles().get_item(Key={"ownerAccountId": "ACCOUNT#owner-1", "profileId": "PROFILE#p1"}).get("Item") is None
    )


def test_delete_profile_without_orders_or_campaign_id(dynamodb_table: Any, s3_bucket: Any) -> None:
    _profiles().put_item(Item={"ownerAccountId": "ACCOUNT#owner-1", "profileId": "PROFILE#p2", "sellerName": "Two"})
    with (
        patch(
            "src.handlers.rest_profiles.query_all_items",
            side_effect=[[{"profileId": "PROFILE#p2"}], [], []],
        ),
        patch("src.handlers.deletion_cascade.query_all_items", side_effect=[[], []]),
        patch("src.handlers.rest_profiles._delete_campaigns"),
        patch("src.handlers.rest_profiles._delete_profile"),
    ):
        deleted = lambda_handler(_apigw_event("DELETE", "/api/v1/profiles/PROFILE#p2"), None)
    assert deleted["statusCode"] == 200


def test_transfer_ownership_paths(dynamodb_table: Any) -> None:
    _profiles().put_item(Item={"ownerAccountId": "ACCOUNT#owner-1", "profileId": "PROFILE#p1", "sellerName": "Sam"})
    _shares().put_item(
        Item={
            "profileId": "PROFILE#p1",
            "targetAccountId": "ACCOUNT#new-owner",
            "ownerAccountId": "ACCOUNT#owner-1",
            "permissions": ["WRITE"],
        }
    )

    bad_input = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/PROFILE#p1/transfer", body={"newOwnerAccountId": ""}),
        None,
    )
    assert bad_input["statusCode"] == 400

    stranger_transfer = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/transfer",
            sub="stranger",
            body={"newOwnerAccountId": "new-owner"},
        ),
        None,
    )
    assert stranger_transfer["statusCode"] == 404

    _shares().put_item(
        Item={
            "profileId": "PROFILE#p1",
            "targetAccountId": "ACCOUNT#shared-user",
            "ownerAccountId": "ACCOUNT#owner-1",
            "permissions": ["WRITE"],
        }
    )
    shared_transfer = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/transfer",
            sub="shared-user",
            body={"newOwnerAccountId": "new-owner"},
        ),
        None,
    )
    assert shared_transfer["statusCode"] == 403

    admin_no_mfa = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/transfer",
            sub="admin-1",
            groups=["ADMIN"],
            mfa=False,
            body={"newOwnerAccountId": "new-owner"},
        ),
        None,
    )
    assert admin_no_mfa["statusCode"] == 404

    _shares().put_item(
        Item={
            "profileId": "PROFILE#p1",
            "targetAccountId": "ACCOUNT#admin-1",
            "ownerAccountId": "ACCOUNT#owner-1",
            "permissions": ["WRITE"],
        }
    )
    admin_no_mfa_shared = lambda_handler(
        _apigw_event(
            "POST",
            "/api/v1/profiles/PROFILE#p1/transfer",
            sub="admin-1",
            groups=["ADMIN"],
            mfa=False,
            body={"newOwnerAccountId": "new-owner"},
        ),
        None,
    )
    assert admin_no_mfa_shared["statusCode"] == 403
    _shares().delete_item(Key={"profileId": "PROFILE#p1", "targetAccountId": "ACCOUNT#admin-1"})

    with patch("src.handlers.rest_profiles.get_logger") as mock_get_logger:
        admin_str_mfa = lambda_handler(
            _apigw_event(
                "POST",
                "/api/v1/profiles/PROFILE#p1/transfer",
                sub="admin-1",
                groups=["ADMIN"],
                mfa="true",  # type: ignore[arg-type]
                body={"newOwnerAccountId": "new-owner"},
            ),
            None,
        )
    assert admin_str_mfa["statusCode"] == 200
    admin_transferred = json.loads(admin_str_mfa["body"])
    assert admin_transferred["isOwner"] is False
    assert admin_transferred["permissions"] == []
    mock_get_logger.return_value.info.assert_called_once_with(
        "Admin transferred profile ownership",
        profile_id="PROFILE#p1",
        previous_owner="ACCOUNT#owner-1",
        new_owner="ACCOUNT#new-owner",
        actor_sub="admin-1",
    )
    _profiles().put_item(Item={"ownerAccountId": "ACCOUNT#owner-1", "profileId": "PROFILE#p1", "sellerName": "Sam"})
    _profiles().delete_item(Key={"ownerAccountId": "ACCOUNT#new-owner", "profileId": "PROFILE#p1"})
    _shares().put_item(
        Item={
            "profileId": "PROFILE#p1",
            "targetAccountId": "ACCOUNT#new-owner",
            "ownerAccountId": "ACCOUNT#owner-1",
            "permissions": ["WRITE"],
        }
    )

    with (
        patch(
            "src.handlers.rest_profiles._repair_shares",
            return_value=(
                _ShareRepair(reassigned=[], repaired_owner_id="ACCOUNT#new-owner"),
                _ShareRepairFailures(1, 0),
            ),
        ),
        patch("src.handlers.rest_profiles._undo_share_repair") as mock_undo,
    ):
        transient = lambda_handler(
            _apigw_event("POST", "/api/v1/profiles/PROFILE#p1/transfer", body={"newOwnerAccountId": "new-owner"}),
            None,
        )
        assert transient["statusCode"] == 503
        mock_undo.assert_called_once()

    with (
        patch(
            "src.handlers.rest_profiles._repair_shares",
            return_value=(
                _ShareRepair(reassigned=[], repaired_owner_id="ACCOUNT#new-owner"),
                _ShareRepairFailures(0, 1),
            ),
        ),
        patch("src.handlers.rest_profiles._undo_share_repair"),
    ):
        perm = lambda_handler(
            _apigw_event("POST", "/api/v1/profiles/PROFILE#p1/transfer", body={"newOwnerAccountId": "new-owner"}),
            None,
        )
        assert perm["statusCode"] == 500

    with (
        patch(
            "src.handlers.rest_profiles._transfer_ownership",
            side_effect=AppError(ErrorCode.CONFLICT, "already moved"),
        ),
        patch("src.handlers.rest_profiles._transfer_without_commit_confirmed", return_value=False),
        patch("src.handlers.rest_profiles._undo_share_repair") as mock_undo_app_skip,
    ):
        tx_app_skip = lambda_handler(
            _apigw_event("POST", "/api/v1/profiles/PROFILE#p1/transfer", body={"newOwnerAccountId": "new-owner"}),
            None,
        )
        assert tx_app_skip["statusCode"] == 409
        mock_undo_app_skip.assert_not_called()

    with (
        patch(
            "src.handlers.rest_profiles._transfer_ownership",
            side_effect=AppError(ErrorCode.INTERNAL_ERROR, "tx failed"),
        ),
        patch("src.handlers.rest_profiles._transfer_without_commit_confirmed", return_value=True),
        patch("src.handlers.rest_profiles._undo_share_repair") as mock_undo_app,
    ):
        tx_app_err = lambda_handler(
            _apigw_event("POST", "/api/v1/profiles/PROFILE#p1/transfer", body={"newOwnerAccountId": "new-owner"}),
            None,
        )
        assert tx_app_err["statusCode"] == 500
        mock_undo_app.assert_called_once()

    with (
        patch("src.handlers.rest_profiles._transfer_ownership", side_effect=RuntimeError("boom")),
        patch("src.handlers.rest_profiles._transfer_without_commit_confirmed", return_value=True),
        patch("src.handlers.rest_profiles._undo_share_repair") as mock_undo_rt,
    ):
        tx_rt_err = lambda_handler(
            _apigw_event("POST", "/api/v1/profiles/PROFILE#p1/transfer", body={"newOwnerAccountId": "new-owner"}),
            None,
        )
        assert tx_rt_err["statusCode"] == 500
        mock_undo_rt.assert_called_once()

    with (
        patch("src.handlers.rest_profiles._transfer_ownership", side_effect=RuntimeError("boom")),
        patch("src.handlers.rest_profiles._transfer_without_commit_confirmed", return_value=False),
        patch("src.handlers.rest_profiles._undo_share_repair") as mock_undo_skip,
    ):
        tx_skip = lambda_handler(
            _apigw_event("POST", "/api/v1/profiles/PROFILE#p1/transfer", body={"newOwnerAccountId": "new-owner"}),
            None,
        )
        assert tx_skip["statusCode"] == 500
        mock_undo_skip.assert_not_called()

    ok = lambda_handler(
        _apigw_event("POST", "/api/v1/profiles/PROFILE#p1/transfer", body={"newOwnerAccountId": "new-owner"}),
        None,
    )
    assert ok["statusCode"] == 200
    transferred = json.loads(ok["body"])
    assert transferred["ownerAccountId"] == "ACCOUNT#new-owner"
    assert transferred["isOwner"] is False
    assert transferred["permissions"] == []
    assert "latestCampaign" in transferred
    assert (
        _shares().get_item(Key={"profileId": "PROFILE#p1", "targetAccountId": "ACCOUNT#new-owner"}).get("Item") is None
    )
    assert (
        _profiles().get_item(Key={"ownerAccountId": "ACCOUNT#new-owner", "profileId": "PROFILE#p1"}).get("Item")
        is not None
    )

    with patch("src.handlers.rest_profiles.get_logger") as mock_own_admin_logger:
        own_admin_transfer = lambda_handler(
            _apigw_event(
                "POST",
                "/api/v1/profiles/PROFILE#p1/transfer",
                sub="new-owner",
                groups=["ADMIN"],
                mfa=True,
                body={"newOwnerAccountId": "owner-1"},
            ),
            None,
        )
    assert own_admin_transfer["statusCode"] == 200
    mock_own_admin_logger.return_value.info.assert_not_called()


def test_latest_campaign_strips_public_order_fields(dynamodb_table: Any) -> None:
    _profiles().put_item(
        Item={
            "ownerAccountId": "ACCOUNT#owner-1",
            "profileId": "PROFILE#p-pub",
            "sellerName": "Sam",
            "latestCampaignId": "CAMPAIGN#c-pub",
        }
    )
    _campaigns().put_item(
        Item={
            "profileId": "PROFILE#p-pub",
            "campaignId": "CAMPAIGN#c-pub",
            "campaignName": "Fall",
            "isActive": True,
            "publicOrders": [{"orderId": "secret"}],
            "publicOrderCount": 1,
        }
    )
    resp = lambda_handler(_apigw_event("GET", "/api/v1/profiles/PROFILE#p-pub"), None)
    assert resp["statusCode"] == 200
    latest = json.loads(resp["body"])["latestCampaign"]
    assert latest["campaignName"] == "Fall"
    assert "publicOrders" not in latest
    assert "publicOrderCount" not in latest


def test_list_my_profiles_cursor_with_no_missing_shares(dynamodb_table: Any) -> None:
    resp = lambda_handler(_apigw_event("GET", "/api/v1/profiles/shared", sub="empty-user"), None)
    assert resp["statusCode"] == 200
    assert json.loads(resp["body"]) == []


def test_latest_campaign_deduplicates_pinned_and_bounds_gsi_fallback(dynamodb_table: Any) -> None:
    from src.handlers import rest_profiles

    pid_a = "PROFILE#p-pinned-a"
    pid_b = "PROFILE#p-pinned-b"
    pid_missing = "PROFILE#p-missing"
    for pid, cid in ((pid_a, "CAMPAIGN#c-a"), (pid_b, "CAMPAIGN#c-b")):
        _profiles().put_item(
            Item={
                "ownerAccountId": "ACCOUNT#owner-1",
                "profileId": pid,
                "sellerName": "Sam",
                "latestCampaignId": cid,
            }
        )
        _campaigns().put_item(
            Item={
                "profileId": pid,
                "campaignId": cid,
                "campaignName": "Pinned Active",
                "createdAt": "2026-01-01T00:00:00Z",
                "isActive": True,
            }
        )
    _profiles().put_item(
        Item={
            "ownerAccountId": "ACCOUNT#owner-1",
            "profileId": pid_missing,
            "sellerName": "No Pin",
            "latestCampaignId": "CAMPAIGN#c-inactive",
        }
    )
    _campaigns().put_item(
        Item={
            "profileId": pid_missing,
            "campaignId": "CAMPAIGN#c-inactive",
            "createdAt": "2026-05-01T00:00:00Z",
            "isActive": False,
        }
    )
    _campaigns().put_item(
        Item={
            "profileId": pid_missing,
            "campaignId": "CAMPAIGN#c-fallback-active",
            "createdAt": "2026-03-01T00:00:00Z",
            "isActive": True,
        }
    )
    assert rest_profiles._load_latest_campaigns([{}]) == {}

    fallback_profile_ids: list[str] = []
    orig_query = rest_profiles._query_newest_active_campaign

    def _spy_fallback(profile_id: str) -> dict[str, Any] | None:
        fallback_profile_ids.append(profile_id)
        return orig_query(profile_id)

    with patch.object(rest_profiles, "_query_newest_active_campaign", side_effect=_spy_fallback):
        resp_pinned = lambda_handler(_apigw_event("GET", "/api/v1/profiles"), None)
    assert resp_pinned["statusCode"] == 200
    by_pid = {p["profileId"]: p["latestCampaign"]["campaignId"] for p in json.loads(resp_pinned["body"])["profiles"]}
    assert by_pid == {
        pid_a: "CAMPAIGN#c-a",
        pid_b: "CAMPAIGN#c-b",
        pid_missing: "CAMPAIGN#c-fallback-active",
    }
    assert fallback_profile_ids == [pid_missing]

    # _query_newest_active_campaign bounds page size to Limit=5, filters inactive, and stops on first match.
    calls: list[dict[str, Any]] = []

    def _recording_iter(table: Any, kwargs: dict[str, Any]) -> Any:
        calls.append(kwargs)
        yield {"profileId": pid_a, "campaignId": "CAMPAIGN#first", "isActive": True}
        raise AssertionError("must stop iterating after first active match")

    with patch.object(rest_profiles, "query_all_items_iter", side_effect=_recording_iter):
        match = rest_profiles._query_newest_active_campaign(pid_a)
    assert match == {"profileId": pid_a, "campaignId": "CAMPAIGN#first", "isActive": True}
    assert calls[0]["Limit"] == 5
    assert calls[0]["ScanIndexForward"] is False
    assert "FilterExpression" in calls[0]

    # Paginates past >5 newer inactive campaigns to locate an older active one.
    pid2 = "PROFILE#p-paged"
    for idx in range(6):
        _campaigns().put_item(
            Item={
                "profileId": pid2,
                "campaignId": f"CAMPAIGN#inactive-{idx}",
                "createdAt": f"2026-12-0{idx + 1}T00:00:00Z",
                "isActive": False,
            }
        )
    _campaigns().put_item(
        Item={
            "profileId": pid2,
            "campaignId": "CAMPAIGN#older-ok",
            "createdAt": "2026-02-01T00:00:00Z",
            "isActive": True,
        }
    )
    found = rest_profiles._query_newest_active_campaign(pid2)
    assert found is not None and found["campaignId"] == "CAMPAIGN#older-ok"

    _campaigns().delete_item(Key={"profileId": pid_missing, "campaignId": "CAMPAIGN#c-fallback-active"})
    assert rest_profiles._load_latest_campaigns([{"profileId": pid_missing}]) == {}
