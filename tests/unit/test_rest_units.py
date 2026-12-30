# cspell:ignore collab
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import quote

import boto3
import pytest
from botocore.exceptions import ClientError

from src.domain import units as ud
from src.handlers import rest_units, unit_campaign_ops, unit_qr_ops
from src.utils.errors import AppError, ErrorCode

OWNER_SUB = "owner-1"
COLLAB_SUB = "collab-2"
OTHER_SUB = "other-3"
OWNER_ID = f"ACCOUNT#{OWNER_SUB}"
COLLAB_ID = f"ACCOUNT#{COLLAB_SUB}"
BUCKET = os.environ["EXPORTS_BUCKET"]
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"unit-qr-png"
PNG_SHA = hashlib.sha256(PNG_BYTES).hexdigest()
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"unit-qr-jpeg"
WEBP_BYTES = b"RIFF\x10\x00\x00\x00WEBP" + b"VP8 " + b"unit-qr-webp"


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any, s3_bucket: Any) -> None:
    pass


def _table(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _units() -> Any:
    return _table("kernelworx-units-ue1-dev")


def _accounts() -> Any:
    return _table("kernelworx-accounts-ue1-dev")


def _profiles() -> Any:
    return _table("kernelworx-profiles-v2-ue1-dev")


def _shares() -> Any:
    return _table("kernelworx-shares-ue1-dev")


def _campaigns() -> Any:
    return _table("kernelworx-campaigns-v2-ue1-dev")


def _catalogs() -> Any:
    return _table("kernelworx-catalogs-ue1-dev")


def _ledger() -> Any:
    return _table("kernelworx-unit-campaign-ledger-ue1-dev")


def _throttles() -> Any:
    return _table("kernelworx-public-order-throttles-ue1-dev")


def _s3() -> Any:
    return boto3.client("s3", region_name="us-east-1")


def _enc(value: str) -> str:
    return quote(value, safe="")


def _member_ver(uc_id: str, pid: str) -> str:
    item = _units().get_item(Key={"pk": uc_id, "sk": f"MEMBER#{pid}"})["Item"]
    return str(int(item["version"]))


def _del_member(uid: str, uc_id: str, pid: str, version: str | None = None, **kw: Any) -> tuple[int, dict[str, Any]]:
    ver = version if version is not None else _member_ver(uc_id, pid)
    return _call(
        "DELETE",
        f"/api/v1/units/{_enc(uid)}/campaigns/{_enc(uc_id)}/members/{_enc(pid)}",
        query={"expectedVersion": ver},
        **kw,
    )


def _call(
    method: str,
    path: str,
    *,
    sub: str = OWNER_SUB,
    body: Any = None,
    raw_body: str | None = None,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    payload = raw_body if raw_body is not None else (json.dumps(body) if body is not None else "")
    event = {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": query or {},
        "headers": {
            "content-type": "application/json",
            "x-requested-with": "fetch",
            **(headers or {}),
        },
        "body": payload,
        "requestContext": {
            "requestId": "req-u1",
            "authorizer": {"claims": {"sub": sub, "token_use": "id", "mfa": False}},
        },
    }
    resp = rest_units.lambda_handler(event, None)
    return resp["statusCode"], json.loads(resp["body"])


def _seed_unit(
    sub: str = OWNER_SUB, number: int = 42, city: str = "Denver", state: str = "CO", **extra: Any
) -> dict[str, Any]:
    body = {"unitType": "Pack", "unitNumber": number, "city": city, "state": state, **extra}
    status, data = _call("POST", "/api/v1/units", sub=sub, body=body)
    assert status == 201
    return data


def _seed_catalog(cid: str = "CATALOG#cat-1", **extra: Any) -> None:
    _catalogs().put_item(
        Item={
            "catalogId": cid,
            "catalogName": extra.pop("catalogName", "Fall Catalog"),
            "catalogType": extra.pop("catalogType", "ADMIN_MANAGED"),
            "isPublic": extra.pop("isPublic", True),
            "isDeleted": extra.pop("isDeleted", False),
            **extra,
        }
    )


def _seed_profile(owner_sub: str = OWNER_SUB, pid: str = "PROFILE#p1", name: str = "Scout One") -> None:
    _profiles().put_item(Item={"ownerAccountId": f"ACCOUNT#{owner_sub}", "profileId": pid, "sellerName": name})


def _seed_share(owner_sub: str, target_sub: str, pid: str, perms: list[str]) -> None:
    _shares().put_item(
        Item={
            "profileId": pid,
            "targetAccountId": f"ACCOUNT#{target_sub}",
            "ownerAccountId": f"ACCOUNT#{owner_sub}",
            "permissions": perms,
        }
    )


def _client_error(code: str, op: str = "TestOp") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, op)


def test_routes_registered_with_static_precedence_and_auth() -> None:
    routes = [r for r in rest_units.router.list_routes() if r.pattern.startswith("/api/v1/units")]
    expected = [
        ("GET", "/api/v1/units"),
        ("POST", "/api/v1/units"),
        ("POST", "/api/v1/units/invites/redeem"),
        ("GET", "/api/v1/units/join/{joinCode}"),
        ("POST", "/api/v1/units/join"),
        ("GET", "/api/v1/units/memberships"),
        ("GET", "/api/v1/units/{unitId}"),
        ("PATCH", "/api/v1/units/{unitId}"),
        ("GET", "/api/v1/units/{unitId}/admins"),
        ("DELETE", "/api/v1/units/{unitId}/admins/{accountId}"),
        ("GET", "/api/v1/units/{unitId}/invites"),
        ("POST", "/api/v1/units/{unitId}/invites"),
        ("DELETE", "/api/v1/units/{unitId}/invites/{inviteCode}"),
        ("GET", "/api/v1/units/{unitId}/payment-methods"),
        ("POST", "/api/v1/units/{unitId}/payment-methods"),
        ("PATCH", "/api/v1/units/{unitId}/payment-methods/{paymentMethodId}"),
        ("POST", "/api/v1/units/{unitId}/payment-methods/{paymentMethodId}/qr-upload"),
        ("POST", "/api/v1/units/{unitId}/payment-methods/{paymentMethodId}/qr-confirm"),
        ("DELETE", "/api/v1/units/{unitId}/payment-methods/{paymentMethodId}/qr"),
        ("GET", "/api/v1/units/{unitId}/campaigns"),
        ("POST", "/api/v1/units/{unitId}/campaigns"),
        ("GET", "/api/v1/units/{unitId}/campaigns/{unitCampaignId}"),
        ("PATCH", "/api/v1/units/{unitId}/campaigns/{unitCampaignId}"),
        ("GET", "/api/v1/units/{unitId}/campaigns/{unitCampaignId}/credits"),
        ("DELETE", "/api/v1/units/{unitId}/campaigns/{unitCampaignId}/members/{profileId}"),
    ]
    assert [(r.method, r.pattern) for r in routes] == expected
    for spec in routes:
        assert spec.auth == "cognito"
        assert spec.require_mfa is False
        assert spec.cache_control == "no-store"


def test_units_crud_idempotency_and_duplicate_metadata() -> None:
    status, empty = _call("GET", "/api/v1/units")
    assert status == 200 and empty == {"units": []}

    assert _call("POST", "/api/v1/units", raw_body="[]")[0] == 400
    for bad_key in (123, "bad\x00key", "   ", "k" * 129):
        s, _ = _call(
            "POST",
            "/api/v1/units",
            body={"unitType": "Pack", "unitNumber": 1, "city": "Denver", "state": "CO", "idempotencyKey": bad_key},
        )
        assert s == 400

    create_body = {
        "unitType": "Pack",
        "unitNumber": 42,
        "city": "Denver",
        "state": "CO",
        "idempotencyKey": "boot-1",
    }
    status, created = _call("POST", "/api/v1/units", body=create_body)
    assert status == 201
    assert created["displayName"] == "Pack 42"
    assert [m["displayName"] for m in created["paymentMethods"]] == ["Cash", "Check", "Other"]

    status, replay = _call("POST", "/api/v1/units", body=create_body)
    assert status == 201 and replay == created

    mismatch_body = {**create_body, "city": "Boulder"}
    assert _call("POST", "/api/v1/units", body=mismatch_body)[0] == 400

    status, dup = _call(
        "POST", "/api/v1/units", body={"unitType": "pack", "unitNumber": 42, "city": "DENVER", "state": "CO"}
    )
    assert status == 409 and dup["error"]["details"]["subcode"] == "DUPLICATE_UNIT_METADATA"
    assert (
        _call("POST", "/api/v1/units", body={"unitType": "", "unitNumber": 42, "city": "Denver", "state": "CO"})[0]
        == 400
    )
    status, dup = _call(
        "POST", "/api/v1/units", body={"unitType": "Pack", "unitNumber": 42, "city": "denver", "state": "CO"}
    )
    assert status == 409 and dup["error"]["details"]["subcode"] == "DUPLICATE_UNIT_METADATA"
    assert dup["error"]["details"]["matches"][0]["unitId"] == created["unitId"]

    confirmed = _seed_unit(duplicateConfirmed=True)
    assert confirmed["unitId"] != created["unitId"]

    for bad_flag in ("true", "false", 1):
        s_bad_flag, _ = _call(
            "POST",
            "/api/v1/units",
            body={
                "unitType": "Pack",
                "unitNumber": 42,
                "city": "Denver",
                "state": "CO",
                "duplicateConfirmed": bad_flag,
            },
        )
        assert s_bad_flag == 400

    assert len(_call("GET", "/api/v1/units")[1]["units"]) == 2
    uid = created["unitId"]
    assert _call("GET", f"/api/v1/units/{_enc(uid)}")[0] == 200
    assert _call("GET", f"/api/v1/units/{_enc(uid)}", sub=OTHER_SUB)[0] == 404

    assert (
        _call(
            "PATCH",
            f"/api/v1/units/{_enc(uid)}",
            body={"unitId": "UNIT#other", "expectedVersion": 1, "displayName": "X"},
        )[0]
        == 400
    )
    assert (
        _call("PATCH", f"/api/v1/units/{_enc(uid)}", body={"unitId": 123, "expectedVersion": 1, "displayName": "X"})[0]
        == 400
    )
    for bad_ver in (None, True, 0, "1"):
        assert (
            _call("PATCH", f"/api/v1/units/{_enc(uid)}", body={"expectedVersion": bad_ver, "displayName": "X"})[0]
            == 400
        )

    status, updated = _call(
        "PATCH",
        f"/api/v1/units/{_enc(uid)}",
        body={"unitId": uid, "expectedVersion": 1, "displayName": "Pack 42 Mile High"},
    )
    assert status == 200 and updated["version"] == 2 and updated["displayName"] == "Pack 42 Mile High"

    assert _call("PATCH", f"/api/v1/units/{_enc(uid)}", body={"expectedVersion": 1, "displayName": "Stale"})[0] == 409

    other = _seed_unit(number=99, city="Aurora")
    status, patch_dup = _call(
        "PATCH",
        f"/api/v1/units/{_enc(other['unitId'])}",
        body={"expectedVersion": 1, "unitNumber": 42, "city": "Denver"},
    )
    assert status == 409 and patch_dup["error"]["details"]["subcode"] == "DUPLICATE_UNIT_METADATA"

    assert (
        _call(
            "PATCH",
            f"/api/v1/units/{_enc(other['unitId'])}",
            body={"expectedVersion": 1, "unitNumber": 42, "city": "Denver", "duplicateConfirmed": "true"},
        )[0]
        == 400
    )

    status, patch_ok = _call(
        "PATCH",
        f"/api/v1/units/{_enc(other['unitId'])}",
        body={"expectedVersion": 1, "unitNumber": 42, "city": "Denver", "duplicateConfirmed": True},
    )
    assert status == 200 and patch_ok["version"] == 2

    # duplicateMetadataWarning surfaces on both get_unit and update_unit responses.
    status, detail_dup = _call("GET", f"/api/v1/units/{_enc(uid)}")
    assert status == 200 and detail_dup["duplicateMetadataWarning"] is True
    clean_unit = _seed_unit(number=555, city="Vail")
    status, other_detail = _call("GET", f"/api/v1/units/{_enc(clean_unit['unitId'])}")
    assert status == 200 and other_detail["duplicateMetadataWarning"] is False
    status, renamed_dup = _call(
        "PATCH", f"/api/v1/units/{_enc(uid)}", body={"expectedVersion": 2, "displayName": "Renamed Dup"}
    )
    assert status == 200 and renamed_dup["duplicateMetadataWarning"] is True
    status, blank_name = _call(
        "PATCH",
        f"/api/v1/units/{_enc(uid)}",
        body={"expectedVersion": 3, "displayName": "  ", "unitType": "Troop", "unitNumber": 7},
    )
    assert status == 200 and blank_name["displayName"] == "Troop 7"
    status, none_name = _call("PATCH", f"/api/v1/units/{_enc(uid)}", body={"expectedVersion": 4, "displayName": None})
    assert status == 200 and none_name["displayName"] == "Troop 7"
    _units().update_item(
        Key={"pk": uid, "sk": "METADATA"},
        UpdateExpression="REMOVE metadataKey",
    )
    assert _call("GET", f"/api/v1/units/{_enc(uid)}")[1]["duplicateMetadataWarning"] is False


def test_admins_invites_redeem_and_throttling(capsys: Any) -> None:
    _accounts().put_item(
        Item={"accountId": OWNER_ID, "email": "owner@example.com", "givenName": "Ada", "familyName": "L"}
    )
    _accounts().put_item(Item={"accountId": COLLAB_ID, "email": "collab@example.com"})
    unit = _seed_unit()
    uid = unit["unitId"]

    status, admins = _call("GET", f"/api/v1/units/{_enc(uid)}/admins")
    assert status == 200 and admins["adminCount"] == 1 and admins["admins"][0]["email"] == "owner@example.com"

    assert _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/ACCOUNT%23")[0] == 404
    assert _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/{_enc(f'GRANT#{COLLAB_ID}')}")[0] == 404
    assert _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/{OTHER_SUB}")[0] == 404
    status, sole = _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/{OWNER_SUB}")
    assert status == 409 and sole["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"

    status, invite = _call("POST", f"/api/v1/units/{_enc(uid)}/invites", body={"expiresInDays": 7})
    assert status == 201
    code = invite["inviteCode"]

    _units().put_item(
        Item={
            "pk": uid,
            "sk": "INVITE#EXPIRED000000000",
            "inviteCode": "EXPIRED000000000",
            "unitId": uid,
            "createdAt": "2020-01-01T00:00:00Z",
            "expiresAt": "2020-01-02T00:00:00Z",
            "expiresAtEpoch": 1000,
        }
    )
    status, listed = _call("GET", f"/api/v1/units/{_enc(uid)}/invites")
    assert status == 200 and [i["inviteCode"] for i in listed["invites"]] == [code]

    assert _call("DELETE", f"/api/v1/units/{_enc(uid)}/invites/ZZZZZZZZZZZZZZZZ")[0] == 404
    assert _call("DELETE", f"/api/v1/units/{_enc(uid)}/invites/{code}")[0] == 200

    # Fill to 20 active invites (expired one does not count).
    for _ in range(ud.MAX_ACTIVE_UNIT_INVITES):
        assert _call("POST", f"/api/v1/units/{_enc(uid)}/invites")[0] == 201
    status, cap = _call("POST", f"/api/v1/units/{_enc(uid)}/invites")
    assert status == 409 and cap["error"]["details"]["subcode"] == "INVITE_LIMIT_REACHED"

    active_codes = [i["inviteCode"] for i in _call("GET", f"/api/v1/units/{_enc(uid)}/invites")[1]["invites"]]
    first_code, second_code = active_codes[0], active_codes[1]

    assert _call("POST", "/api/v1/units/invites/redeem", sub=COLLAB_SUB, body={"inviteCode": "   "})[0] == 400
    assert _call("POST", "/api/v1/units/invites/redeem", sub=COLLAB_SUB, body={"inviteCode": "X" * 3000})[0] == 400
    status, redeemed = _call(
        "POST", "/api/v1/units/invites/redeem", sub=COLLAB_SUB, body={"inviteCode": first_code.lower()}
    )
    assert status == 200 and redeemed["alreadyAdmin"] is False and redeemed["role"] == "UNIT_ADMIN"
    assert _call("GET", f"/api/v1/units/{_enc(uid)}/admins")[1]["adminCount"] == 2
    assert _call("GET", f"/api/v1/units/{_enc(uid)}")[1]["activeInviteCount"] == ud.MAX_ACTIVE_UNIT_INVITES - 1

    # Replay is idempotent and does not increment throttle.
    status, replay = _call("POST", "/api/v1/units/invites/redeem", sub=COLLAB_SUB, body={"inviteCode": first_code})
    assert status == 200 and replay == redeemed
    assert _throttles().scan()["Items"] == []

    # Existing admin redeeming another invite gets 409 ALREADY_EXISTS without consuming invite or throttle.
    status, already = _call("POST", "/api/v1/units/invites/redeem", sub=COLLAB_SUB, body={"inviteCode": second_code})
    assert status == 409 and already["error"]["details"]["subcode"] == "ALREADY_EXISTS"
    assert already["message"] == "You are already a Unit Admin for this unit"
    assert _call("GET", f"/api/v1/units/{_enc(uid)}/admins")[1]["adminCount"] == 2
    assert _call("GET", f"/api/v1/units/{_enc(uid)}")[1]["activeInviteCount"] == ud.MAX_ACTIVE_UNIT_INVITES - 1
    assert _throttles().scan()["Items"] == []
    # A non-admin can still redeem that un-consumed invite afterwards.
    assert (
        _call("POST", "/api/v1/units/invites/redeem", sub="second-code-taker", body={"inviteCode": second_code})[0]
        == 200
    )
    assert _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/second-code-taker")[0] == 200

    # Valid redemption succeeds before hitting the throttle limit (attempts == 9).
    pre_ok_unit = _seed_unit(number=101, city="Boulder")
    pre_ok_inv = _call("POST", f"/api/v1/units/{_enc(pre_ok_unit['unitId'])}/invites")[1]["inviteCode"]
    _, pre_ok_key = rest_units._invite_throttle_key("ACCOUNT#near-limit")
    _throttles().put_item(Item={"key": pre_ok_key, "attempts": 9, "expiresAt": int(time.time()) + 3600})
    assert _call("POST", "/api/v1/units/invites/redeem", sub="near-limit", body={"inviteCode": pre_ok_inv})[0] == 200

    # Expired pointer fails and increments throttle; missing unit metadata also fails.
    _units().put_item(Item={"pk": "INVITE#EXPIRED000000000", "sk": "POINTER", "unitId": uid, "expiresAtEpoch": 1000})
    assert (
        _call("POST", "/api/v1/units/invites/redeem", sub=OTHER_SUB, body={"inviteCode": "EXPIRED000000000"})[0] == 404
    )
    _units().put_item(
        Item={
            "pk": "INVITE#GHOST00000000000",
            "sk": "POINTER",
            "unitId": "UNIT#missing",
            "expiresAtEpoch": int(time.time()) + 3600,
        }
    )
    assert (
        _call("POST", "/api/v1/units/invites/redeem", sub=OTHER_SUB, body={"inviteCode": "GHOST00000000000"})[0] == 404
    )
    # 8 more failures => 10th still 404, 11th => 429 + structured log (even with a valid unused invite!).
    for _ in range(8):
        assert (
            _call("POST", "/api/v1/units/invites/redeem", sub=OTHER_SUB, body={"inviteCode": "MISSING000000000"})[0]
            == 404
        )
    # Seed a completed redemption for OTHER_SUB to confirm replay stays 200 while throttled.
    from src.storage.uow import request_fingerprint

    unused_unit = _seed_unit(number=102, city="Golden")
    unused_code = _call("POST", f"/api/v1/units/{_enc(unused_unit['unitId'])}/invites")[1]["inviteCode"]
    replay_seed_code = active_codes[3]
    _units().put_item(
        Item={
            "pk": f"IDEM#ACCOUNT#{OTHER_SUB}#redeemUnitInvite#{replay_seed_code}",
            "sk": "IDEM",
            "status": "COMPLETED",
            "requestFingerprint": request_fingerprint({"inviteCode": replay_seed_code}),
            "expiresAtEpoch": int(time.time()) + 3600,
            "resultPayload": {"unitId": uid, "displayName": "Pack 42", "role": "UNIT_ADMIN", "alreadyAdmin": False},
        }
    )
    status, limited = _call("POST", "/api/v1/units/invites/redeem", sub=OTHER_SUB, body={"inviteCode": unused_code})
    assert status == 429 and limited["errorCode"] == "RATE_LIMIT_EXCEEDED"
    assert _call("GET", f"/api/v1/units/{_enc(unused_unit['unitId'])}", sub=OTHER_SUB)[0] == 404
    assert _call("POST", "/api/v1/units/invites/redeem", sub="bystander-1", body={"inviteCode": unused_code})[0] == 200
    assert _call("POST", "/api/v1/units/invites/redeem", sub=OTHER_SUB, body={"inviteCode": replay_seed_code})[0] == 200
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip().startswith("{")]
    assert any(rec["message"] == "INVITE_REDEMPTION_THROTTLE" and rec["level"] == "WARNING" for rec in logs)
    assert any(rec["message"] == "UNIT_ADMIN_INVITE_REDEEMED" for rec in logs)

    # Concurrent conflict branches on redeem (retry success, retry abort paths, double conflict) and revoke.
    third_code = active_codes[2]
    with patch.object(rest_units.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.RESOURCE_BUSY, "busy")):
        assert (
            _call("POST", "/api/v1/units/invites/redeem", sub="racer-busy", body={"inviteCode": third_code})[0] == 503
        )
    with patch.object(
        rest_units.TransactUnitOfWork, "commit", side_effect=[AppError(ErrorCode.CONFLICT, "race"), None]
    ):
        assert (
            _call("POST", "/api/v1/units/invites/redeem", sub="racer-retry", body={"inviteCode": third_code})[0] == 200
        )
    assert _call("POST", "/api/v1/units/invites/redeem", sub="racer-retry", body={"inviteCode": third_code})[0] == 200
    fourth_code = active_codes[4]
    with patch.object(rest_units.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "race")):
        assert (
            _call("POST", "/api/v1/units/invites/redeem", sub="racer-double", body={"inviteCode": fourth_code})[0]
            == 404
        )
    with (
        patch.object(rest_units.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "race")),
        patch.object(
            rest_units,
            "_fetch_live_invite_context",
            side_effect=[(uid, {"displayName": "Pack 42"}, None), None],
        ),
    ):
        assert _call("POST", "/api/v1/units/invites/redeem", sub="racer-9", body={"inviteCode": fourth_code})[0] == 404
    assert rest_units._fetch_live_invite_context("MISSING000000000", "ACCOUNT#x") is None
    assert rest_units._fetch_live_invite_context("GHOST00000000000", "ACCOUNT#x") is None

    # Preflight breach computes window/key once and raises 429 directly (no UTC hour rollover fallthrough).
    rollover_window, rollover_key = rest_units._invite_throttle_key("ACCOUNT#rollover")
    _throttles().put_item(
        Item={"key": rollover_key, "attempts": ud.UNIT_INVITE_MAX_FAILED_PER_HOUR, "expiresAt": int(time.time()) + 3600}
    )
    with patch.object(
        rest_units,
        "_invite_throttle_key",
        side_effect=[(rollover_window, rollover_key), ("2099-01-01T00", "unused-next-hour")],
    ) as mock_key:
        with pytest.raises(AppError) as rollover_exc:
            rest_units._enforce_invite_throttle_preflight("ACCOUNT#rollover")
    assert rollover_exc.value.error_code == ErrorCode.RATE_LIMIT_EXCEEDED
    assert mock_key.call_count == 1
    assert int(_throttles().get_item(Key={"key": rollover_key})["Item"]["attempts"]) == (
        ud.UNIT_INVITE_MAX_FAILED_PER_HOUR + 1
    )

    # Concurrent race hitting _record_failed_invite_attempt past max raises 429.
    _, race_limit_key = rest_units._invite_throttle_key("ACCOUNT#race-limit")
    _throttles().put_item(
        Item={
            "key": race_limit_key,
            "attempts": ud.UNIT_INVITE_MAX_FAILED_PER_HOUR,
            "expiresAt": int(time.time()) + 3600,
        }
    )
    with pytest.raises(AppError) as race_limit_exc:
        rest_units._record_failed_invite_attempt("ACCOUNT#race-limit")
    assert race_limit_exc.value.error_code == ErrorCode.RATE_LIMIT_EXCEEDED
    with (
        patch.object(rest_units.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "race")),
        patch.object(
            rest_units.IdempotencyGuard,
            "check",
            side_effect=[("fp", None), ("fp", {"unitId": uid, "role": "UNIT_ADMIN"})],
        ),
    ):
        assert _call("POST", "/api/v1/units/invites/redeem", sub="racer-10", body={"inviteCode": fourth_code})[0] == 200

    with patch.object(rest_units.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.RESOURCE_BUSY, "busy")):
        assert _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/{COLLAB_SUB}")[0] == 503
    with patch.object(rest_units.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "race")):
        assert _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/{COLLAB_SUB}")[0] == 409
    with (
        patch.object(rest_units.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "caller-gone")),
        patch.object(rest_units, "get_unit_item", side_effect=[{"pk": uid}, None]),
    ):
        caller_gone_status, caller_gone_body = _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/{COLLAB_SUB}")
        assert caller_gone_status == 404 and caller_gone_body["message"] == "Unit not found"
    with (
        patch.object(rest_units.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "target-gone")),
        patch.object(rest_units, "get_unit_item", side_effect=[{"pk": uid}, {"pk": uid}, None]),
    ):
        target_gone_status, target_gone_body = _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/{COLLAB_SUB}")
        assert target_gone_status == 404 and target_gone_body["message"] == "Unit Admin not found"

    assert _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/{COLLAB_SUB}")[0] == 200
    assert _call("DELETE", f"/api/v1/units/{_enc(uid)}/admins/racer-retry")[0] == 200
    assert _call("GET", f"/api/v1/units/{_enc(uid)}/admins")[1]["adminCount"] == 1
    revoke_logs = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip().startswith("{")]
    assert any(rec["message"] == "UNIT_ADMIN_REVOKED" for rec in revoke_logs)

    # Self-revoke when adminCount == 2 succeeds without caller condition_check.
    self_unit = _seed_unit(number=103, city="Lakewood")
    self_uid = self_unit["unitId"]
    self_inv = _call("POST", f"/api/v1/units/{_enc(self_uid)}/invites")[1]["inviteCode"]
    assert _call("POST", "/api/v1/units/invites/redeem", sub=COLLAB_SUB, body={"inviteCode": self_inv})[0] == 200
    assert _call("DELETE", f"/api/v1/units/{_enc(self_uid)}/admins/{OWNER_SUB}")[0] == 200
    assert _call("GET", f"/api/v1/units/{_enc(self_uid)}", sub=OWNER_SUB)[0] == 404


def test_payment_methods_and_two_prefix_qr_lifecycle() -> None:
    unit = _seed_unit()
    uid = unit["unitId"]
    base = f"/api/v1/units/{_enc(uid)}/payment-methods"

    assert _call("POST", base, body={"displayName": "Cash"})[0] == 400
    status, venmo = _call("POST", base, body={"displayName": "Venmo"})
    assert status == 201 and venmo["version"] == 1 and venmo["qrCodeUrl"] is None
    status, zelle = _call("POST", base, body={"name": "Zelle"})
    assert status == 201
    mid = venmo["paymentMethodId"]
    assert _call("POST", base, body={"displayName": "venmo"})[0] == 409

    assert _call("GET", base)[1]["paymentMethods"][-2]["displayName"] == "Venmo"
    assert _call("PATCH", f"{base}/missing", body={"expectedVersion": 1, "displayName": "X"})[0] == 404
    assert _call("PATCH", f"{base}/{mid}", body={"expectedVersion": 2, "displayName": "X"})[0] == 409
    assert _call("PATCH", f"{base}/{mid}", body={"expectedVersion": 1})[0] == 400
    assert _call("PATCH", f"{base}/{mid}", body={"expectedVersion": 1, "isActive": "yes"})[0] == 400

    status, renamed = _call(
        "PATCH", f"{base}/{mid}", body={"expectedVersion": 1, "displayName": "Venmo HQ", "isActive": False}
    )
    assert (
        status == 200
        and renamed["displayName"] == "Venmo HQ"
        and renamed["isActive"] is False
        and renamed["version"] == 2
    )
    # Idempotent keep-inactive update and reactivation.
    status, still_off = _call("PATCH", f"{base}/{mid}", body={"expectedVersion": 2, "isActive": False})
    assert status == 200 and still_off["version"] == 3
    status, back_on = _call("PATCH", f"{base}/{mid}", body={"expectedVersion": 3, "isActive": True})
    assert status == 200 and back_on["isActive"] is True and back_on["version"] == 4

    # Deactivate, fill to 50 active others, then verify reactivation hits limit.
    assert _call("PATCH", f"{base}/{mid}", body={"expectedVersion": 4, "isActive": False})[0] == 200
    for i in range(ud.MAX_CUSTOM_PAYMENT_METHODS - 1):
        assert _call("POST", base, body={"displayName": f"Method {i}"})[0] == 201
    status, reactivate_cap = _call("PATCH", f"{base}/{mid}", body={"expectedVersion": 5, "isActive": True})
    assert status == 409 and reactivate_cap["error"]["details"]["subcode"] == "PAYMENT_METHOD_LIMIT_REACHED"

    # Delete QR when none is attached is idempotent.
    assert _call("DELETE", f"{base}/{mid}/qr")[0] == 200

    # Presigned upload request.
    assert _call("POST", f"{base}/{mid}/qr-upload", body={"contentType": "image/gif"})[0] == 400
    status, ticket = _call("POST", f"{base}/{mid}/qr-upload", body={"contentType": "image/png", "sha256": PNG_SHA})
    assert status == 200 and "/uploads/" in ticket["s3Key"]
    upload_key = ticket["s3Key"]

    # Reject attachments/ key and missing staging object (without attempting delete).
    attach_fake = upload_key.replace("/uploads/", "/attachments/")
    assert _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": attach_fake})[0] == 400
    assert _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": upload_key})[0] == 404

    fake_s3 = MagicMock()
    fake_s3.get_object.side_effect = _client_error("AccessDenied", "GetObject")
    with patch.object(unit_qr_ops, "get_s3_client", return_value=fake_s3):
        assert _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": upload_key})[0] == 500
    fake_s3.delete_object.assert_not_called()

    # Oversized/empty ContentLength and streams close body and delete staging object.
    for obj_spec in (
        {"ContentLength": ud.MAX_QR_BYTES + 1, "data": b"x"},
        {"ContentLength": 0, "data": b""},
        {"ContentLength": None, "data": b""},
        {"ContentLength": None, "data": b"x" * (ud.MAX_QR_BYTES + 1)},
    ):
        body_stream = MagicMock()
        body_stream.read.return_value = obj_spec["data"]
        response_obj: dict[str, Any] = {"Body": body_stream}
        if obj_spec["ContentLength"] is not None:
            response_obj["ContentLength"] = obj_spec["ContentLength"]
        size_s3 = MagicMock()
        size_s3.get_object.return_value = response_obj
        with patch.object(unit_qr_ops, "get_s3_client", return_value=size_s3):
            assert _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": upload_key})[0] == 400
        body_stream.close.assert_called_once()
        size_s3.delete_object.assert_called_once_with(Bucket=BUCKET, Key=upload_key)

    # Embedded SHA-256 mismatch against body sha256 or actual bytes deletes staging object.
    _s3().put_object(Bucket=BUCKET, Key=upload_key, Body=PNG_BYTES, ContentType="image/png")
    assert _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": upload_key, "sha256": "0" * 64})[0] == 400
    with pytest.raises(ClientError):
        _s3().head_object(Bucket=BUCKET, Key=upload_key)

    wrong_embedded_key = upload_key.replace(PNG_SHA, "1" * 64)
    _s3().put_object(Bucket=BUCKET, Key=wrong_embedded_key, Body=PNG_BYTES, ContentType="image/png")
    assert _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": wrong_embedded_key})[0] == 400
    with pytest.raises(ClientError):
        _s3().head_object(Bucket=BUCKET, Key=wrong_embedded_key)

    # Invalid magic bytes deletes staging object.
    _s3().put_object(Bucket=BUCKET, Key=upload_key, Body=b"not-an-image", ContentType="image/png")
    assert _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": upload_key})[0] == 400
    with pytest.raises(ClientError):
        _s3().head_object(Bucket=BUCKET, Key=upload_key)

    # Valid PNG promotes uploads/ -> attachments/ and removes uploads/.
    # Inactive custom payment methods still receive signed qrCodeUrl for Unit Admin previews.
    _s3().put_object(Bucket=BUCKET, Key=upload_key, Body=PNG_BYTES, ContentType="image/png")
    status, confirmed = _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": upload_key, "sha256": PNG_SHA})
    assert status == 200 and confirmed["isActive"] is False and confirmed["qrCodeUrl"] is not None
    unit_meta_now = unit_qr_ops.get_unit_item(uid, "METADATA") or {}
    stored_entry = next(m for m in unit_meta_now["paymentMethods"] if m["paymentMethodId"] == mid)
    assert str(stored_entry["qrCodeS3Key"]).startswith("payment-qr-codes/units/")
    formatted_off = unit_qr_ops.format_unit_payment_methods(unit_meta_now)
    custom_off = next(m for m in formatted_off if m["paymentMethodId"] == mid)
    assert custom_off["qrCodeUrl"] is not None and custom_off["isActive"] is False
    detail_off = _call("GET", f"/api/v1/units/{_enc(uid)}")[1]
    listed_off = next(m for m in detail_off["paymentMethods"] if m["paymentMethodId"] == mid)
    assert listed_off["qrCodeUrl"] is not None and listed_off["isActive"] is False
    listed_pm_off = next(m for m in _call("GET", base)[1]["paymentMethods"] if m["paymentMethodId"] == mid)
    assert listed_pm_off["qrCodeUrl"] is not None
    assert unit_qr_ops.format_custom_payment_method(uid, stored_entry, sign_qr=False)["qrCodeUrl"] is None
    active_entry = {**stored_entry, "isActive": True}
    assert "/attachments/" in str(unit_qr_ops.format_custom_payment_method(uid, active_entry)["qrCodeUrl"])
    active_meta = {**unit_meta_now, "paymentMethods": [active_entry]}
    custom_on = next(m for m in unit_qr_ops.format_unit_payment_methods(active_meta) if m["paymentMethodId"] == mid)
    assert custom_on["qrCodeUrl"] is not None and custom_on["isActive"] is True
    with pytest.raises(ClientError):
        _s3().head_object(Bucket=BUCKET, Key=upload_key)

    # Check non-attachment stored key is never signed.
    assert unit_qr_ops._sign_attachment_url(uid, mid, upload_key, sign_qr=True) is None

    # Confirm commit failure cleans up newly written attachments/ object and preserves uploads/ key for retry.
    status, t_fail = _call("POST", f"{base}/{mid}/qr-upload", body={"contentType": "image/jpeg"})
    assert status == 200
    _s3().put_object(Bucket=BUCKET, Key=t_fail["s3Key"], Body=JPEG_BYTES, ContentType="image/jpeg")
    with patch.object(unit_qr_ops, "_commit_payment_methods", side_effect=AppError(ErrorCode.CONFLICT, "stale")):
        assert _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": t_fail["s3Key"]})[0] == 409
    remaining_keys = {obj["Key"] for obj in _s3().list_objects_v2(Bucket=BUCKET).get("Contents", [])}
    assert len(remaining_keys) == 2 and t_fail["s3Key"] in remaining_keys
    assert _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": t_fail["s3Key"]})[0] == 200

    # Replace existing QR triggers cleanup and pruning of pendingCleanupS3Keys.
    status, t2 = _call("POST", f"{base}/{mid}/qr-upload", body={"contentType": "image/webp"})
    assert status == 200
    _s3().put_object(Bucket=BUCKET, Key=t2["s3Key"], Body=WEBP_BYTES, ContentType="image/webp")
    status, replaced = _call("POST", f"{base}/{mid}/qr-confirm", body={"s3Key": t2["s3Key"]})
    assert status == 200 and replaced["isActive"] is False and replaced["qrCodeUrl"] is not None
    stored_pm = next(
        m for m in unit_qr_ops.get_unit_item(uid, "METADATA")["paymentMethods"] if m["paymentMethodId"] == mid
    )  # type: ignore[index]
    assert stored_pm["pendingCleanupS3Keys"] == []

    # Cleanup error leaves pending key; prune conflict is swallowed; non-conflict re-raises.
    real_s3 = _s3()
    fail_del_s3 = MagicMock(wraps=real_s3)
    fail_del_s3.delete_object.side_effect = _client_error("InternalError", "DeleteObject")
    with patch.object(unit_qr_ops, "get_s3_client", return_value=fail_del_s3):
        assert _call("DELETE", f"{base}/{mid}/qr", query={"expectedVersion": "not-an-int"})[0] == 400
        assert _call("DELETE", f"{base}/{mid}/qr", query={"expectedVersion": "999"})[0] == 409
        assert _call("DELETE", f"{base}/{mid}/qr", body={"expectedVersion": 999})[0] == 409
        assert _call("DELETE", f"{base}/{mid}/qr", query={"expectedVersion": "   "})[0] == 200
    stored_pm = next(
        m for m in unit_qr_ops.get_unit_item(uid, "METADATA")["paymentMethods"] if m["paymentMethodId"] == mid
    )  # type: ignore[index]
    assert len(stored_pm["pendingCleanupS3Keys"]) == 1

    pending_keys = list(stored_pm["pendingCleanupS3Keys"])
    methods_copy = unit_qr_ops._custom_methods(unit_qr_ops.get_unit_item(uid, "METADATA") or {})
    idx_copy = unit_qr_ops._find_method_index(methods_copy, mid)
    with patch.object(unit_qr_ops, "_commit_payment_methods", side_effect=AppError(ErrorCode.CONFLICT, "race")):
        unit_qr_ops._cleanup_pending_qr_keys(uid, methods_copy, idx_copy, pending_keys, 999, OWNER_ID)
    with patch.object(unit_qr_ops, "_commit_payment_methods", side_effect=AppError(ErrorCode.RESOURCE_BUSY, "busy")):
        with pytest.raises(AppError):
            unit_qr_ops._cleanup_pending_qr_keys(uid, methods_copy, idx_copy, pending_keys, 999, OWNER_ID)

    # Calling delete_unit_qr when qrCodeS3Key is None drains pendingCleanupS3Keys.
    assert _call("DELETE", f"{base}/{mid}/qr")[0] == 200
    stored_after_drain = next(
        m for m in unit_qr_ops.get_unit_item(uid, "METADATA")["paymentMethods"] if m["paymentMethodId"] == mid
    )  # type: ignore[index]
    assert stored_after_drain["pendingCleanupS3Keys"] == []
    assert zelle["paymentMethodId"] != mid


def test_unit_campaigns_join_roster_and_sparse_gsi_invariants(capsys: Any) -> None:
    unit = _seed_unit()
    other_unit = _seed_unit(number=77, city="Boulder")
    uid = unit["unitId"]
    _seed_catalog("CATALOG#pub")
    _seed_catalog("CATALOG#mine", isPublic=False, catalogType="USER", ownerAccountId=OWNER_ID)
    _seed_catalog("CATALOG#other-priv", isPublic=False, catalogType="USER", ownerAccountId="ACCOUNT#stranger")
    _seed_catalog("CATALOG#deleted", isDeleted=True)
    _seed_profile(OWNER_SUB, "PROFILE#p-own", "Own Scout")
    _seed_profile(COLLAB_SUB, "PROFILE#p-write", "Write Scout")
    _seed_profile(COLLAB_SUB, "PROFILE#p-read", "Read Scout")
    _seed_profile(OTHER_SUB, "PROFILE#p-stranger", "Stranger Scout")
    _seed_share(COLLAB_SUB, OWNER_SUB, "PROFILE#p-write", ["WRITE"])
    _seed_share(COLLAB_SUB, OWNER_SUB, "PROFILE#p-read", ["READ"])
    _shares().put_item(
        Item={
            "profileId": "PROFILE#p-stale",
            "targetAccountId": OWNER_ID,
            "ownerAccountId": "ACCOUNT#gone",
            "permissions": ["WRITE"],
        }
    )

    camp_base = f"/api/v1/units/{_enc(uid)}/campaigns"
    assert (
        _call("POST", camp_base, body={"campaignName": "Bad", "campaignYear": 2026, "catalogId": "CATALOG#missing"})[0]
        == 404
    )
    assert (
        _call("POST", camp_base, body={"campaignName": "Bad", "campaignYear": 2026, "catalogId": "CATALOG#deleted"})[0]
        == 404
    )
    assert (
        _call("POST", camp_base, body={"campaignName": "Bad", "campaignYear": 2026, "catalogId": "CATALOG#other-priv"})[
            0
        ]
        == 404
    )
    assert (
        _call("POST", camp_base, body={"campaignName": "Mine", "campaignYear": 2026, "catalogId": "CATALOG#mine"})[0]
        == 201
    )

    with patch.object(
        unit_campaign_ops.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.RESOURCE_BUSY, "busy")
    ):
        assert (
            _call("POST", camp_base, body={"campaignName": "Err", "campaignYear": 2026, "catalogId": "CATALOG#pub"})[0]
            == 503
        )
    with patch.object(
        unit_campaign_ops.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "collide")
    ):
        assert (
            _call("POST", camp_base, body={"campaignName": "Err", "campaignYear": 2026, "catalogId": "CATALOG#pub"})[0]
            == 409
        )

    status, uc = _call(
        "POST", camp_base, body={"campaignName": "Fall 2026", "campaignYear": 2026, "catalogId": "CATALOG#pub"}
    )
    assert status == 201 and uc["catalogName"] == "Fall Catalog"
    uc_id, join_code = uc["unitCampaignId"], uc["joinCode"]
    assert len(_call("GET", camp_base)[1]["campaigns"]) == 2
    assert _call("GET", f"{camp_base}/UC%23")[0] == 404
    assert _call("GET", f"/api/v1/units/{_enc(other_unit['unitId'])}/campaigns/{_enc(uc_id)}")[0] == 404

    assert (
        _call("PATCH", f"{camp_base}/{_enc(uc_id)}", body={"catalogId": "CATALOG#mine", "expectedVersion": 1})[0] == 400
    )
    assert _call("PATCH", f"{camp_base}/{_enc(uc_id)}", body={"expectedVersion": 1})[0] == 400
    assert _call("PATCH", f"{camp_base}/{_enc(uc_id)}", body={"expectedVersion": 1, "isActive": "no"})[0] == 400
    assert _call("PATCH", f"{camp_base}/{_enc(uc_id)}", body={"expectedVersion": 1, "isActive": False})[0] == 200
    assert _call("GET", f"/api/v1/units/join/{join_code}")[0] == 404
    assert (
        _call(
            "PATCH",
            f"{camp_base}/{_enc(uc_id)}",
            body={"expectedVersion": 2, "isActive": True, "campaignName": "Fall 2026 Updated"},
        )[0]
        == 200
    )
    assert _call("GET", "/api/v1/units/join/NOPE1234")[0] == 404

    # Seed matching and non-matching campaigns on owned scout.
    _campaigns().put_item(
        Item={
            "profileId": "PROFILE#p-own",
            "campaignId": "CAMPAIGN#match",
            "campaignName": "My Match",
            "campaignYear": 2026,
            "catalogId": "CATALOG#pub",
        }
    )
    _campaigns().put_item(
        Item={
            "profileId": "PROFILE#p-own",
            "campaignId": "CAMPAIGN#wrong-cat",
            "campaignName": "Wrong",
            "campaignYear": 2026,
            "catalogId": "CATALOG#mine",
        }
    )
    _campaigns().put_item(
        Item={
            "profileId": "PROFILE#p-own",
            "campaignId": "CAMPAIGN#elsewhere",
            "campaignName": "Joined Elsewhere",
            "campaignYear": 2026,
            "catalogId": "CATALOG#pub",
        }
    )
    _units().put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#elsewhere",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#other-uc",
        }
    )

    orig_query_all = unit_campaign_ops.query_all_items
    campaign_queries: list[dict[str, Any]] = []

    def _recording_query_all(table: Any, kwargs: dict[str, Any], *args: Any, **kw: Any) -> list[dict[str, Any]]:
        if table.table_name == _campaigns().table_name:
            campaign_queries.append(kwargs)
        return orig_query_all(table, kwargs, *args, **kw)

    with patch.object(unit_campaign_ops, "query_all_items", side_effect=_recording_query_all):
        status, preview = _call("GET", f"/api/v1/units/join/{join_code}")
    assert status == 200
    assert campaign_queries
    for q_kwargs in campaign_queries:
        assert q_kwargs["ProjectionExpression"] == "campaignId, campaignName, campaignYear, catalogId, isActive"
    assert "admins" not in preview and "invites" not in preview and "createdByAccountId" not in preview
    profile_ids = [p["profileId"] for p in preview["eligibleProfiles"]]
    assert profile_ids == ["PROFILE#p-own", "PROFILE#p-write"]
    own_entry = preview["eligibleProfiles"][0]
    assert [c["campaignId"] for c in own_entry["matchingCampaigns"]] == ["CAMPAIGN#match"]
    assert own_entry["existingMembership"] is None

    _units().put_item(
        Item={
            "pk": "JOIN#DEAD1234",
            "sk": "POINTER",
            "unitCampaignId": "UC#missing",
            "unitId": uid,
            "isActive": True,
        }
    )
    assert _call("GET", "/api/v1/units/join/DEAD1234")[0] == 404

    _seed_profile(COLLAB_SUB, "PROFILE#p-empty-perm", "Empty Perm Scout")
    _seed_share(COLLAB_SUB, OWNER_SUB, "PROFILE#p-empty-perm", [])

    # Auth & validation errors on join.
    assert (
        _call("POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#", "campaignId": None})[
            0
        ]
        == 400
    )
    assert (
        _call(
            "POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-own", "campaignId": 123}
        )[0]
        == 400
    )
    assert _call("POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-read"})[0] == 403
    assert _call("POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-stale"})[0] == 404
    assert (
        _call("POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-empty-perm"})[0] == 404
    )
    assert (
        _call("POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-stranger"})[0] == 404
    )
    assert (
        _call(
            "POST",
            "/api/v1/units/join",
            body={"joinCode": join_code, "profileId": "PROFILE#p-own", "campaignId": "CAMPAIGN#nope"},
        )[0]
        == 404
    )
    assert (
        _call(
            "POST",
            "/api/v1/units/join",
            body={"joinCode": join_code, "profileId": "PROFILE#p-own", "campaignId": "CAMPAIGN#wrong-cat"},
        )[0]
        == 400
    )

    # Join existing campaign.
    status, j1 = _call(
        "POST",
        "/api/v1/units/join",
        body={"joinCode": join_code, "profileId": "PROFILE#p-own", "campaignId": "CAMPAIGN#match"},
    )
    assert status == 201 and j1["campaignId"] == "CAMPAIGN#match" and j1["status"] == "ACTIVE"
    assert (
        _call(
            "POST",
            "/api/v1/units/join",
            body={"joinCode": join_code, "profileId": "PROFILE#p-own", "campaignId": "CAMPAIGN#match"},
        )[0]
        == 200
    )
    status, imm = _call(
        "POST",
        "/api/v1/units/join",
        body={"joinCode": join_code, "profileId": "PROFILE#p-own", "campaignId": "CAMPAIGN#other"},
    )
    assert status == 409 and imm["error"]["details"]["subcode"] == "MEMBERSHIP_CAMPAIGN_IMMUTABLE"

    # Auto-provision via WRITE share stamps the bound campaignId on profiles.latestCampaignId.
    status, j2 = _call(
        "POST",
        "/api/v1/units/join",
        body={"joinCode": join_code, "profileId": "PROFILE#p-write", "campaignId": "   "},
    )
    assert status == 201 and j2["campaignId"].startswith("CAMPAIGN#")
    shared_profile = _profiles().get_item(Key={"ownerAccountId": COLLAB_ID, "profileId": "PROFILE#p-write"})["Item"]
    assert shared_profile["latestCampaignId"] == j2["campaignId"]

    # Preview now exposes existingMembership with campaignExists and catalogMatches.
    preview_after = _call("GET", f"/api/v1/units/join/{join_code}")[1]
    assert preview_after["eligibleProfiles"][0]["existingMembership"]["status"] == "ACTIVE"
    assert preview_after["eligibleProfiles"][0]["existingMembership"]["campaignExists"] is True
    assert preview_after["eligibleProfiles"][0]["existingMembership"]["catalogMatches"] is True

    # Unit campaign detail batch-hydrates sellerName when profileOwnerAccountId is set and falls back for legacy rows.
    _units().update_item(
        Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-own"},
        UpdateExpression="SET sellerName = :s",
        ExpressionAttributeValues={":s": "Old Snapshot"},
    )
    _units().update_item(
        Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-write"},
        UpdateExpression="REMOVE profileOwnerAccountId",
    )
    _profiles().delete_item(Key={"ownerAccountId": COLLAB_ID, "profileId": "PROFILE#p-write"})
    _seed_profile(OWNER_SUB, "PROFILE#p-blank", "")
    _units().put_item(
        Item=unit_campaign_ops._member_item(
            uc_id, uid, "PROFILE#p-blank", "CAMPAIGN#blank", "Blank Fallback", OWNER_ID, "2026-01-01T00:00:00Z"
        )
    )
    _units().update_item(
        Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-blank"},
        UpdateExpression="SET profileOwnerAccountId = :o",
        ExpressionAttributeValues={":o": OWNER_ID},
    )
    detail = _call("GET", f"{camp_base}/{_enc(uc_id)}")[1]
    names = {m["profileId"]: m["sellerName"] for m in detail["members"]}
    assert names == {
        "PROFILE#p-own": "Own Scout",
        "PROFILE#p-write": "Write Scout",
        "PROFILE#p-blank": "Blank Fallback",
    }
    _units().delete_item(Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-blank"})
    _profiles().delete_item(Key={"ownerAccountId": OWNER_ID, "profileId": "PROFILE#p-blank"})

    # BatchGetItem miss on stale profileOwnerAccountId falls back to _profile_seller_name.
    _units().update_item(
        Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-own"},
        UpdateExpression="SET profileOwnerAccountId = :stale",
        ExpressionAttributeValues={":stale": "ACCOUNT#stale-owner"},
    )
    stale_owner_detail = _call("GET", f"{camp_base}/{_enc(uc_id)}")[1]
    stale_names = {m["profileId"]: m["sellerName"] for m in stale_owner_detail["members"]}
    assert stale_names["PROFILE#p-own"] == "Own Scout"
    _units().update_item(
        Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-own"},
        UpdateExpression="SET profileOwnerAccountId = :owner",
        ExpressionAttributeValues={":owner": OWNER_ID},
    )

    # Seed ledger row and confirm member removal leaves ledger untouched.
    _ledger().put_item(
        Item={
            "pk": uc_id,
            "sk": "CUSTODY#PROFILE#p-own",
            "profileId": "PROFILE#p-own",
            "withScoutQty": 3,
        }
    )
    assert _del_member(uid, uc_id, "PROFILE#", version="1")[0] == 404
    assert _del_member(uid, uc_id, "PROFILE#missing", version="1")[0] == 404
    status, rem = _del_member(uid, uc_id, "PROFILE#p-own")
    assert status == 200 and rem["status"] == "REMOVED" and rem["version"] == 2
    assert _del_member(uid, uc_id, "PROFILE#p-own", version="1")[0] == 409
    assert _del_member(uid, uc_id, "PROFILE#p-own")[0] == 200
    assert _ledger().get_item(Key={"pk": uc_id, "sk": "CUSTODY#PROFILE#p-own"})["Item"]["withScoutQty"] == 3

    # Re-joining removed membership rejects different campaign and reactivates original.
    assert (
        _call(
            "POST",
            "/api/v1/units/join",
            body={"joinCode": join_code, "profileId": "PROFILE#p-own", "campaignId": "CAMPAIGN#other"},
        )[0]
        == 409
    )
    # Reactivation preserves existing profileOwnerAccountId when omitted, and sets it when provided.
    _units().update_item(
        Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-own"},
        UpdateExpression="REMOVE profileOwnerAccountId",
    )
    status, react = _call("POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-own"})
    assert (
        status == 200
        and react["status"] == "ACTIVE"
        and react["campaignId"] == "CAMPAIGN#match"
        and react["version"] == 3
    )
    react_member = _units().get_item(Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-own"})["Item"]
    assert react_member["profileOwnerAccountId"] == OWNER_ID

    assert _del_member(uid, uc_id, "PROFILE#p-own")[0] == 200
    _units().update_item(
        Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-own"},
        UpdateExpression="SET profileOwnerAccountId = :kept",
        ExpressionAttributeValues={":kept": "ACCOUNT#kept"},
    )
    unit_campaign_ops._reactivate_removed_membership(
        _units().get_item(Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-own"})["Item"],
        _units().get_item(Key={"pk": uc_id, "sk": "METADATA"})["Item"],
        _units().get_item(Key={"pk": uid, "sk": "METADATA"})["Item"],
        "Own Scout",
        OWNER_ID,
    )
    kept_member = _units().get_item(Key={"pk": uc_id, "sk": "MEMBER#PROFILE#p-own"})["Item"]
    assert kept_member["profileOwnerAccountId"] == "ACCOUNT#kept"

    # Join/reactivate conflict disambiguation covers non-conflict, inactive UC, deleted/mismatched camp, and fallback.
    uc_meta = _units().get_item(Key={"pk": uc_id, "sk": "METADATA"})["Item"]
    with pytest.raises(AppError) as busy_exc:
        unit_campaign_ops._disambiguate_join_conflict(
            AppError(ErrorCode.RESOURCE_BUSY, "busy"),
            uc_id,
            "PROFILE#p-own",
            "CAMPAIGN#match",
            "CATALOG#pub",
            is_reactivation=True,
        )
    assert busy_exc.value.error_code == ErrorCode.RESOURCE_BUSY

    with (
        patch.object(unit_campaign_ops, "get_unit_item", return_value={**uc_meta, "isActive": False}),
        pytest.raises(AppError) as inactive_exc,
    ):
        unit_campaign_ops._disambiguate_join_conflict(
            AppError(ErrorCode.CONFLICT, "race"),
            uc_id,
            "PROFILE#p-own",
            "CAMPAIGN#match",
            "CATALOG#pub",
            is_reactivation=True,
        )
    assert inactive_exc.value.error_code == ErrorCode.NOT_FOUND

    assert _del_member(uid, uc_id, "PROFILE#p-own")[0] == 200
    with (
        patch.object(unit_campaign_ops.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "race")),
    ):
        status, fallback_react = _call(
            "POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-own"}
        )
    assert status == 409 and fallback_react["message"] == "race"

    with (
        patch.object(unit_campaign_ops.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "race")),
        patch.object(
            unit_campaign_ops.tables.campaigns,
            "get_item",
            side_effect=[
                {"Item": {"profileId": "PROFILE#p-own", "campaignId": "CAMPAIGN#match", "catalogId": "CATALOG#pub"}},
                {},
            ],
        ),
    ):
        status, del_race = _call(
            "POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-own"}
        )
    assert status == 409 and del_race["error"]["details"]["subcode"] == "MEMBERSHIP_CAMPAIGN_DELETED"

    _campaigns().put_item(
        Item={
            "profileId": "PROFILE#p-own",
            "campaignId": "CAMPAIGN#new-race",
            "campaignName": "New Race",
            "campaignYear": 2026,
            "catalogId": "CATALOG#pub",
        }
    )
    _seed_profile(OWNER_SUB, "PROFILE#p-race-new", "Race Scout")
    _campaigns().put_item(
        Item={
            "profileId": "PROFILE#p-race-new",
            "campaignId": "CAMPAIGN#new-race",
            "campaignName": "New Race",
            "campaignYear": 2026,
            "catalogId": "CATALOG#pub",
        }
    )
    with (
        patch.object(unit_campaign_ops.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "race")),
        patch.object(
            unit_campaign_ops.tables.campaigns,
            "get_item",
            side_effect=[
                {
                    "Item": {
                        "profileId": "PROFILE#p-race-new",
                        "campaignId": "CAMPAIGN#new-race",
                        "catalogId": "CATALOG#pub",
                    }
                },
                {
                    "Item": {
                        "profileId": "PROFILE#p-race-new",
                        "campaignId": "CAMPAIGN#new-race",
                        "catalogId": "CATALOG#mine",
                    }
                },
            ],
        ),
    ):
        status, cat_race_new = _call(
            "POST",
            "/api/v1/units/join",
            body={"joinCode": join_code, "profileId": "PROFILE#p-race-new", "campaignId": "CAMPAIGN#new-race"},
        )
    assert status == 400 and cat_race_new["errorCode"] == "INVALID_INPUT"

    with pytest.raises(AppError) as cat_race_react:
        unit_campaign_ops._raise_campaign_conflict({"catalogId": "CATALOG#mine"}, "CATALOG#pub", is_reactivation=True)
    assert cat_race_react.value.error_code == ErrorCode.CONFLICT
    assert cat_race_react.value.details == {"subcode": "MEMBERSHIP_CATALOG_MISMATCH"}

    with pytest.raises(AppError) as already_joined_exc:
        unit_campaign_ops._disambiguate_join_conflict(
            AppError(ErrorCode.CONFLICT, "joined"),
            uc_id,
            "PROFILE#p-race-new",
            None,
            "CATALOG#pub",
            is_reactivation=False,
        )
    assert already_joined_exc.value.error_code == ErrorCode.CONFLICT
    assert already_joined_exc.value.message == "joined"

    _campaigns().delete_item(Key={"profileId": "PROFILE#p-own", "campaignId": "CAMPAIGN#new-race"})
    _campaigns().delete_item(Key={"profileId": "PROFILE#p-race-new", "campaignId": "CAMPAIGN#new-race"})
    _profiles().delete_item(Key={"ownerAccountId": OWNER_ID, "profileId": "PROFILE#p-race-new"})

    assert _call("POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-own"})[0] == 200
    assert _del_member(uid, uc_id, "PROFILE#p-own")[0] == 200
    _campaigns().update_item(
        Key={"profileId": "PROFILE#p-own", "campaignId": "CAMPAIGN#match"},
        UpdateExpression="SET catalogId = :cat",
        ExpressionAttributeValues={":cat": "CATALOG#mine"},
    )
    preview_mismatch = _call("GET", f"/api/v1/units/join/{join_code}")[1]
    assert preview_mismatch["eligibleProfiles"][0]["existingMembership"]["campaignExists"] is True
    assert preview_mismatch["eligibleProfiles"][0]["existingMembership"]["catalogMatches"] is False
    status, mismatch_camp = _call(
        "POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-own"}
    )
    assert status == 409 and mismatch_camp["error"]["details"]["subcode"] == "MEMBERSHIP_CATALOG_MISMATCH"

    _campaigns().delete_item(Key={"profileId": "PROFILE#p-own", "campaignId": "CAMPAIGN#match"})
    status, deleted_camp = _call(
        "POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#p-own"}
    )
    assert status == 409 and deleted_camp["error"]["details"]["subcode"] == "MEMBERSHIP_CAMPAIGN_DELETED"

    # REMOVED campaign joined to another Unit Campaign reports campaignAvailable=False.
    uc2 = _call(
        "POST", f"{camp_base}", body={"campaignName": "Spring 2027", "campaignYear": 2027, "catalogId": "CATALOG#pub"}
    )[1]
    _campaigns().put_item(
        Item={
            "profileId": "PROFILE#p-own",
            "campaignId": "CAMPAIGN#match",
            "campaignName": "Match Camp",
            "campaignYear": 2026,
            "catalogId": "CATALOG#pub",
            "isActive": True,
        }
    )
    _units().put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#match",
            "sk": "GUARD",
            "campaignId": "CAMPAIGN#match",
            "profileId": "PROFILE#p-own",
            "unitId": unit["unitId"],
            "activeUnitCampaignId": uc2["unitCampaignId"],
        }
    )
    preview_elsewhere = _call("GET", f"/api/v1/units/join/{join_code}")[1]
    p_own_entry = next(ep for ep in preview_elsewhere["eligibleProfiles"] if ep["profileId"] == "PROFILE#p-own")
    assert p_own_entry["existingMembership"]["campaignExists"] is True
    assert p_own_entry["existingMembership"]["catalogMatches"] is True
    assert p_own_entry["existingMembership"]["campaignAvailable"] is False

    camp_logs = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip().startswith("{")]
    assert any(rec["message"] == "UNIT_CAMPAIGN_JOINED" and rec["reactivated"] is False for rec in camp_logs)
    assert any(rec["message"] == "UNIT_CAMPAIGN_JOINED" and rec["reactivated"] is True for rec in camp_logs)
    assert any(rec["message"] == "UNIT_CAMPAIGN_MEMBER_REMOVED" for rec in camp_logs)

    # List memberships includes owned and READ-shared profiles.
    _seed_profile(COLLAB_SUB, "PROFILE#p-write", "Write Scout")
    memberships = _call("GET", "/api/v1/units/memberships")[1]["memberships"]
    assert {m["profileId"] for m in memberships} == {"PROFILE#p-own", "PROFILE#p-write"}

    # Sparse GSI invariant audit across every raw item in kernelworx-units-ue1-dev.
    for item in _units().scan()["Items"]:
        pk, sk = str(item["pk"]), str(item["sk"])
        if "accountId" in item:
            assert sk.startswith("GRANT#"), f"accountId leaked onto {pk}/{sk}"
        if "metadataKey" in item:
            assert pk.startswith("UNIT#") and sk == "METADATA", f"metadataKey leaked onto {pk}/{sk}"
        if "catalogId" in item:
            assert pk.startswith("UC#") and sk == "METADATA", f"catalogId leaked onto {pk}/{sk}"
        if "profileId" in item and "unitCampaignId" in item:
            assert sk.startswith("MEMBER#"), f"profileId+unitCampaignId leaked onto {pk}/{sk}"


def _seed_camp_row(
    pid: str, cid: str, catalog_id: str, *, created_at: str, is_active: Any = True, omit_active: bool = False
) -> None:
    item: dict[str, Any] = {
        "profileId": pid,
        "campaignId": cid,
        "campaignName": f"Camp {cid}",
        "campaignYear": 2026,
        "catalogId": catalog_id,
        "createdAt": created_at,
    }
    if not omit_active:
        item["isActive"] = is_active
    _campaigns().put_item(Item=item)


def test_uc_list_enrichment_and_preview_is_owner() -> None:
    unit = _seed_unit()
    uid = unit["unitId"]
    _seed_catalog("CATALOG#cat1", catalogName="Fall Catalog")
    uc = _call(
        "POST",
        f"/api/v1/units/{_enc(uid)}/campaigns",
        body={"campaignName": "Fall 2026", "campaignYear": 2026, "catalogId": "CATALOG#cat1"},
    )[1]
    uc_id = uc["unitCampaignId"]
    uc2 = _call(
        "POST",
        f"/api/v1/units/{_enc(uid)}/campaigns",
        body={"campaignName": "No Catalog UC", "campaignYear": 2027, "catalogId": "CATALOG#cat1"},
    )[1]
    uc2_id = uc2["unitCampaignId"]
    _units().update_item(Key={"pk": uc2_id, "sk": "METADATA"}, UpdateExpression="REMOVE catalogId")

    _seed_profile(OWNER_SUB, "PROFILE#pa", "Scout A")
    _units().put_item(
        Item=unit_campaign_ops._member_item(
            uc_id, uid, "PROFILE#pa", "CAMPAIGN#c1", "Scout A", OWNER_ID, "2026-01-01T00:00:00Z"
        )
    )
    removed_member = unit_campaign_ops._member_item(
        uc_id, uid, "PROFILE#pb", "CAMPAIGN#c2", "Scout B", OWNER_ID, "2026-01-01T00:00:00Z"
    )
    removed_member["status"] = "REMOVED"
    _units().put_item(Item=removed_member)

    listed = _call("GET", f"/api/v1/units/{_enc(uid)}/campaigns")[1]["campaigns"]
    by_uc = {c["unitCampaignId"]: c for c in listed}
    assert by_uc[uc_id]["catalogId"] == "CATALOG#cat1"
    assert by_uc[uc_id]["catalogName"] == "Fall Catalog"
    assert by_uc[uc_id]["activeSellerCount"] == 1
    assert by_uc[uc2_id]["catalogId"] == ""
    assert by_uc[uc2_id]["catalogName"] == ""

    _seed_profile(COLLAB_SUB, "PROFILE#shared", "Shared Scout")
    _seed_share(COLLAB_SUB, OWNER_SUB, "PROFILE#shared", ["WRITE"])
    preview = _call("GET", f"/api/v1/units/join/{uc['joinCode']}")[1]
    by_pid = {ep["profileId"]: ep for ep in preview["eligibleProfiles"]}
    assert by_pid["PROFILE#pa"]["isOwner"] is True
    assert by_pid["PROFILE#shared"]["isOwner"] is False


def test_one_click_join_auto_select_reuse_and_provision() -> None:
    unit = _seed_unit()
    uid = unit["unitId"]
    _seed_catalog("CATALOG#cat1")
    uc = _call(
        "POST",
        f"/api/v1/units/{_enc(uid)}/campaigns",
        body={"campaignName": "Fall Popcorn", "campaignYear": 2026, "catalogId": "CATALOG#cat1"},
    )[1]
    uc_id, join_code = uc["unitCampaignId"], uc["joinCode"]

    _seed_profile(OWNER_SUB, "PROFILE#p-auto", "Auto Scout")
    _profiles().update_item(
        Key={"ownerAccountId": OWNER_ID, "profileId": "PROFILE#p-auto"},
        UpdateExpression="SET latestCampaignId = :c",
        ExpressionAttributeValues={":c": "CAMPAIGN#keep-latest"},
    )
    _seed_camp_row(
        "PROFILE#p-auto", "CAMPAIGN#z-older", "CATALOG#cat1", created_at="2026-01-01T00:00:00Z", omit_active=True
    )
    _seed_camp_row("PROFILE#p-auto", "CAMPAIGN#a-newer", "CATALOG#cat1", created_at="2026-05-01T00:00:00Z")
    _seed_camp_row("PROFILE#p-auto", "CAMPAIGN#guard-taken", "CATALOG#cat1", created_at="2025-01-01T00:00:00Z")
    _units().put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#guard-taken",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#other-uc",
        }
    )
    _seed_camp_row(
        "PROFILE#p-auto", "CAMPAIGN#inactive", "CATALOG#cat1", created_at="2024-01-01T00:00:00Z", is_active=False
    )
    _seed_camp_row("PROFILE#p-auto", "CAMPAIGN#wrong-cat", "CATALOG#other", created_at="2023-01-01T00:00:00Z")

    join_url = "/api/v1/units/join"
    body = {"joinCode": join_code, "profileId": "PROFILE#p-auto", "idempotencyKey": "auto-join-1"}
    status, j1 = _call("POST", join_url, body=body)
    assert status == 201 and j1["campaignId"] == "CAMPAIGN#z-older"
    linked = _campaigns().get_item(Key={"profileId": "PROFILE#p-auto", "campaignId": "CAMPAIGN#z-older"})["Item"]
    assert linked["unitCampaignId"] == uc_id
    prof_after = _profiles().get_item(Key={"ownerAccountId": OWNER_ID, "profileId": "PROFILE#p-auto"})["Item"]
    assert prof_after["latestCampaignId"] == "CAMPAIGN#keep-latest"

    # Replay via idempotencyKey returns HTTP 200 with saved payload, bypassing ALREADY_MEMBER.
    status, replay = _call("POST", join_url, body=body)
    assert status == 200 and replay == j1

    # Non-replay ACTIVE membership without campaignId raises 409 ALREADY_MEMBER.
    status, already_member = _call(
        "POST", join_url, body={"joinCode": join_code, "profileId": "PROFILE#p-auto", "idempotencyKey": "auto-join-2"}
    )
    assert status == 409 and already_member["error"]["details"]["subcode"] == "ALREADY_MEMBER"
    assert already_member["message"] == "This profile is already a member of this unit campaign"

    # Same idempotencyKey reused with different payload is rejected.
    assert _call("POST", join_url, body={**body, "campaignId": "CAMPAIGN#a-newer"})[0] == 400

    # REMOVED membership reactivates its bound campaign (ignoring an even-older free campaign).
    assert _del_member(uid, uc_id, "PROFILE#p-auto")[0] == 200
    _seed_camp_row("PROFILE#p-auto", "CAMPAIGN#even-older", "CATALOG#cat1", created_at="2022-01-01T00:00:00Z")
    status, react = _call(
        "POST",
        join_url,
        body={"joinCode": join_code, "profileId": "PROFILE#p-auto", "idempotencyKey": "react-idem-1"},
    )
    assert status == 200 and react["status"] == "ACTIVE" and react["campaignId"] == "CAMPAIGN#z-older"

    # Invalid idempotencyKey values on join are rejected.
    for bad_idem in (123, "bad\x01key", "   ", "k" * 129):
        assert (
            _call(
                "POST",
                join_url,
                body={"joinCode": join_code, "profileId": "PROFILE#p-auto", "idempotencyKey": bad_idem},
            )[0]
            == 400
        )

    # Header-based idempotency-key on join auto-provisions and replays.
    _seed_profile(OWNER_SUB, "PROFILE#p-hdr", "Header Scout")
    hdr_body = {"joinCode": join_code, "profileId": "PROFILE#p-hdr"}
    status, h1 = _call("POST", join_url, body=hdr_body, headers={"idempotency-key": "hdr-join-key-1"})
    assert status == 201
    status, h2 = _call("POST", join_url, body=hdr_body, headers={"idempotency-key": "hdr-join-key-1"})
    assert status == 200 and h2 == h1

    # Auto-provision with empty profiles.latestCampaignId write + non-idem conflict disambiguation.
    _seed_profile(OWNER_SUB, "PROFILE#p-prov", "Provision Scout")
    _seed_camp_row(
        "PROFILE#p-prov", "CAMPAIGN#p-inactive", "CATALOG#cat1", created_at="2026-01-01T00:00:00Z", is_active=False
    )
    _seed_camp_row("PROFILE#p-prov", "CAMPAIGN#p-taken", "CATALOG#cat1", created_at="2026-02-01T00:00:00Z")
    _units().put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#p-taken", "sk": "GUARD", "activeUnitCampaignId": "UC#elsewhere"}
    )
    status, prov = _call("POST", join_url, body={"joinCode": join_code, "profileId": "PROFILE#p-prov"})
    assert status == 201
    prov_profile = _profiles().get_item(Key={"ownerAccountId": OWNER_ID, "profileId": "PROFILE#p-prov"})["Item"]
    assert prov_profile["latestCampaignId"] == prov["campaignId"]
    assert prov_profile["updatedAt"]

    _seed_profile(OWNER_SUB, "PROFILE#p-prov2", "Provision Conflict Scout")
    with patch.object(
        unit_campaign_ops.TransactUnitOfWork, "commit", side_effect=AppError(ErrorCode.CONFLICT, "prov-race")
    ):
        status, prov_err = _call("POST", join_url, body={"joinCode": join_code, "profileId": "PROFILE#p-prov2"})
    assert status == 409 and prov_err["message"] == "prov-race"

    # Guard-availability reactivation edge cases (inactive campaign, foreign guard, same-UC guard, empty guard).
    _seed_profile(OWNER_SUB, "PROFILE#p-remedge", "RemEdge Scout")
    _seed_camp_row(
        "PROFILE#p-remedge", "CAMPAIGN#re-camp", "CATALOG#cat1", created_at="2026-01-01T00:00:00Z", is_active=False
    )

    def _put_removed_member() -> None:
        row = unit_campaign_ops._member_item(
            uc_id, uid, "PROFILE#p-remedge", "CAMPAIGN#re-camp", "RemEdge Scout", OWNER_ID, "2026-01-01T00:00:00Z"
        )
        row["status"] = "REMOVED"
        _units().put_item(Item=row)

    _put_removed_member()
    edge_url_body = {"joinCode": join_code, "profileId": "PROFILE#p-remedge"}
    status, inactive_res = _call("POST", join_url, body=edge_url_body)
    assert status == 409 and inactive_res["error"]["details"]["subcode"] == "MEMBERSHIP_CAMPAIGN_INACTIVE"

    _campaigns().update_item(
        Key={"profileId": "PROFILE#p-remedge", "campaignId": "CAMPAIGN#re-camp"},
        UpdateExpression="SET isActive = :t",
        ExpressionAttributeValues={":t": True},
    )
    _units().put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#re-camp", "sk": "GUARD", "activeUnitCampaignId": "UC#foreign"}
    )
    status, foreign_guard = _call("POST", join_url, body=edge_url_body)
    assert status == 409 and foreign_guard["error"]["details"]["subcode"] == "CAMPAIGN_ALREADY_JOINED"

    _units().update_item(
        Key={"pk": "CAMPAIGN_JOIN#CAMPAIGN#re-camp", "sk": "GUARD"},
        UpdateExpression="SET activeUnitCampaignId = :u",
        ExpressionAttributeValues={":u": uc_id},
    )
    assert _call("POST", join_url, body=edge_url_body)[0] == 200

    _del_member(uid, uc_id, "PROFILE#p-remedge")
    _units().put_item(Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#re-camp", "sk": "GUARD", "activeUnitCampaignId": None})
    assert _call("POST", join_url, body=edge_url_body)[0] == 200


def test_commit_join_uow_replayed_status_branch() -> None:
    from src.storage.uow import TransactUnitOfWork

    guard = MagicMock()
    idem = unit_campaign_ops._JoinIdem(guard=guard, fingerprint="fp", scope="s", payload={})
    guard.commit_idempotent_with_status.return_value = ({"campaignId": "CAMPAIGN#r"}, True)
    resp_replayed = unit_campaign_ops._commit_join_uow(
        TransactUnitOfWork(),
        caller=OWNER_ID,
        result={"campaignId": "CAMPAIGN#r"},
        status_code=201,
        conflict_subcode="X",
        conflict_message="msg",
        idem=idem,
    )
    assert resp_replayed.status_code == 200 and json.loads(resp_replayed.body) == {"campaignId": "CAMPAIGN#r"}

    guard.commit_idempotent_with_status.return_value = ({"campaignId": "CAMPAIGN#r"}, False)
    resp_fresh = unit_campaign_ops._commit_join_uow(
        TransactUnitOfWork(),
        caller=OWNER_ID,
        result={"campaignId": "CAMPAIGN#r"},
        status_code=201,
        conflict_subcode="X",
        conflict_message="msg",
        idem=idem,
    )
    assert resp_fresh.status_code == 201


def test_remove_member_expected_version_idempotency_and_signup_guard() -> None:
    unit = _seed_unit()
    uid = unit["unitId"]
    _seed_catalog("CATALOG#cat1")
    uc = _call(
        "POST",
        f"/api/v1/units/{_enc(uid)}/campaigns",
        body={"campaignName": "Fall 2026", "campaignYear": 2026, "catalogId": "CATALOG#cat1"},
    )[1]
    uc_id, join_code = uc["unitCampaignId"], uc["joinCode"]
    _seed_profile(OWNER_SUB, "PROFILE#pg", "Guard Scout")
    _seed_profile(OWNER_SUB, "PROFILE#pg2", "Guard Scout Two")
    assert _call("POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#pg"})[0] == 201
    assert _call("POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#pg2"})[0] == 201
    del_path = f"/api/v1/units/{_enc(uid)}/campaigns/{_enc(uc_id)}/members/{_enc('PROFILE#pg')}"

    status, missing_ev = _call("DELETE", del_path)
    assert status == 400 and missing_ev["message"] == "expectedVersion is required"
    status, blank_ev = _call("DELETE", del_path, body={"expectedVersion": "  "}, query={"expectedVersion": "1"})
    assert status == 400 and blank_ev["message"] == "expectedVersion is required"
    for bad_ev in ("abc", "0", "-3", "   "):
        assert _call("DELETE", del_path, query={"expectedVersion": bad_ev})[0] == 400
    for bad_body_ev in (True, 1.5, 0, None):
        assert _call("DELETE", del_path, body={"expectedVersion": bad_body_ev})[0] == 400

    status, stale = _call("DELETE", del_path, query={"expectedVersion": "99"})
    assert status == 409 and stale["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    # Seed an active upcoming Show & Sell signup for PROFILE#pg in this UC.
    db_pid = "PROFILE#pg"
    eid, sid = "EVENT#sse1", "SLOT#slot-1"
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{db_pid}",
            "sk": f"COMMIT#2099-01-01T09:00:00Z#{eid}#{sid}",
            "unitCampaignId": uc_id,
            "showAndSellId": eid,
            "slotId": sid,
            "endAt": "2099-01-01T11:00:00Z",
            "status": "ACTIVE",
        }
    )
    _ledger().put_item(Item={"pk": uc_id, "sk": eid, "status": "SCHEDULED"})
    _ledger().put_item(Item={"pk": uc_id, "sk": f"SIGNUP#{eid}#{sid}#{db_pid}", "status": "ACTIVE"})

    rm_body = {"expectedVersion": 1, "idempotencyKey": "rm-idem-1"}
    status, blocked = _call("DELETE", del_path, body=rm_body)
    assert status == 409 and blocked["error"]["details"]["subcode"] == "ACTIVE_SHOW_AND_SELL_SIGNUPS"
    assert _member_ver(uc_id, db_pid) == "1"

    # Cancel the signup -> removal succeeds and replay returns saved payload.
    _ledger().update_item(
        Key={"pk": uc_id, "sk": f"SIGNUP#{eid}#{sid}#{db_pid}"},
        UpdateExpression="SET #s = :c",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":c": "CANCELLED"},
    )
    status, removed = _call("DELETE", del_path, body=rm_body)
    assert status == 200 and removed["status"] == "REMOVED" and removed["version"] == 2
    status, replayed = _call("DELETE", del_path, body=rm_body)
    assert status == 200 and replayed == removed

    # Already REMOVED with matching version returns idempotent 200 without re-running guard.
    status, already_removed = _call("DELETE", del_path, query={"expectedVersion": "2"})
    assert status == 200 and already_removed["version"] == 2 and already_removed["status"] == "REMOVED"

    # Non-dict JSON body falls back to query param; body idempotencyKey None falls back to header.
    status, non_dict = _call("DELETE", del_path, raw_body="[]", query={"expectedVersion": "2"})
    assert status == 200

    del_path2 = f"/api/v1/units/{_enc(uid)}/campaigns/{_enc(uc_id)}/members/{_enc('PROFILE#pg2')}"
    body2 = {"expectedVersion": 1, "idempotencyKey": None}
    status, h_removed = _call("DELETE", del_path2, body=body2, headers={"idempotency-key": "hdr-rm-key-2"})
    assert status == 200 and h_removed["version"] == 2
    status, h_replay = _call("DELETE", del_path2, body=body2, headers={"idempotency-key": "hdr-rm-key-2"})
    assert status == 200 and h_replay == h_removed

    # Removal idempotency race: commit conflict recovers saved idempotency record.
    _seed_profile(OWNER_SUB, "PROFILE#pg3", "Guard Scout Three")
    assert _call("POST", "/api/v1/units/join", body={"joinCode": join_code, "profileId": "PROFILE#pg3"})[0] == 201
    del_path3 = f"/api/v1/units/{_enc(uid)}/campaigns/{_enc(uc_id)}/members/{_enc('PROFILE#pg3')}"
    saved_payload = {"unitCampaignId": uc_id, "profileId": "PROFILE#pg3", "status": "REMOVED", "version": 2}
    with (
        patch.object(
            unit_campaign_ops.TransactUnitOfWork,
            "commit",
            side_effect=AppError(ErrorCode.CONFLICT, "race"),
        ),
        patch.object(
            unit_campaign_ops.IdempotencyGuard,
            "check",
            side_effect=[("fp1", None), ("fp1", saved_payload)],
        ),
    ):
        status, race_res = _call(
            "DELETE",
            del_path3,
            body={"expectedVersion": 1, "idempotencyKey": "rm-race-3"},
        )
    assert status == 200 and race_res == saved_payload


def test_unit_campaign_has_we_owe_uses_consistent_queries() -> None:
    pk = "UC#we-owe-detect"
    assert unit_campaign_ops.unit_campaign_has_we_owe(pk) is False

    _ledger().put_item(Item={"pk": pk, "sk": "BAL#PRODUCT#b1", "soldInPossessionQty": 0})
    _ledger().put_item(Item={"pk": pk, "sk": "BAL#PRODUCT#b2"})
    assert unit_campaign_ops.unit_campaign_has_we_owe(pk) is False

    _ledger().put_item(Item={"pk": pk, "sk": "EVENT#e1", "weOweEnabled": False})
    _ledger().put_item(Item={"pk": pk, "sk": "EVENT#e2"})
    assert unit_campaign_ops.unit_campaign_has_we_owe(pk) is False

    _ledger().update_item(
        Key={"pk": pk, "sk": "EVENT#e1"},
        UpdateExpression="SET weOweEnabled = :t",
        ExpressionAttributeValues={":t": True},
    )
    assert unit_campaign_ops.unit_campaign_has_we_owe(pk) is True
    _ledger().update_item(
        Key={"pk": pk, "sk": "EVENT#e1"},
        UpdateExpression="SET weOweEnabled = :f",
        ExpressionAttributeValues={":f": False},
    )

    _ledger().update_item(
        Key={"pk": pk, "sk": "BAL#PRODUCT#b1"},
        UpdateExpression="SET soldInPossessionQty = :q",
        ExpressionAttributeValues={":q": 3},
    )
    assert unit_campaign_ops.unit_campaign_has_we_owe(pk) is True
    _ledger().update_item(
        Key={"pk": pk, "sk": "BAL#PRODUCT#b1"},
        UpdateExpression="SET soldInPossessionQty = :z",
        ExpressionAttributeValues={":z": 0},
    )
    assert unit_campaign_ops.unit_campaign_has_we_owe(pk) is False

    _ledger().put_item(Item={"pk": pk, "sk": "WE_OWE#w1", "status": "CLOSED"})
    assert unit_campaign_ops.unit_campaign_has_we_owe(pk) is True


def test_get_unit_campaign_credits_endpoint() -> None:
    unit = _seed_unit(timezone="America/Denver")
    uid = str(unit["unitId"])
    _seed_catalog("CATALOG#credit-cat")
    st_uc, uc_data = _call(
        "POST",
        f"/api/v1/units/{_enc(uid)}/campaigns",
        body={"campaignName": "Credits Camp", "campaignYear": 2026, "catalogId": "CATALOG#credit-cat"},
    )
    assert st_uc == 201
    uc_pk = str(uc_data["unitCampaignId"])
    url = f"/api/v1/units/{_enc(uid)}/campaigns/{_enc(uc_pk)}/credits"

    st_empty, empty_data = _call("GET", url)
    assert st_empty == 200
    assert empty_data == {
        "unitCampaignId": uc_pk,
        "unitTimezone": "America/Denver",
        "totalApprovedAmountCents": 0,
        "scouts": [],
    }

    assert _call("GET", url, sub=OTHER_SUB)[0] == 404
    unit_b = _seed_unit(number=77)
    uid_b = str(unit_b["unitId"])
    assert _call("GET", f"/api/v1/units/{_enc(uid_b)}/campaigns/{_enc(uc_pk)}/credits")[0] == 404
    assert _call("GET", f"/api/v1/units/{_enc(uid)}/campaigns/{_enc('UC#missing')}/credits")[0] == 404

    _units().put_item(
        Item={
            "pk": uc_pk,
            "sk": "MEMBER#PROFILE#p-alpha",
            "profileId": "PROFILE#p-alpha",
            "sellerName": "Member Alpha Fallback",
            "profileOwnerAccountId": OWNER_ID,
        }
    )
    _seed_profile(OWNER_SUB, "PROFILE#p-alpha", "Beta Live Scout")
    _units().put_item(
        Item={"pk": uc_pk, "sk": "MEMBER#PROFILE#p-beta", "profileId": "PROFILE#p-beta", "sellerName": "alpha member"}
    )
    _units().put_item(Item={"pk": uc_pk, "sk": "MEMBER#PROFILE#p-noowner", "profileId": "PROFILE#p-noowner"})
    _units().put_item(Item={"pk": uc_pk, "sk": "MEMBER#no-pid", "sellerName": "No Pid"})

    _ledger().put_item(
        Item={
            "pk": uc_pk,
            "sk": "EVENT#e1",
            "showAndSellId": "EVENT#e1",
            "locationName": "City Hall",
            "startAt": "2026-10-15T20:30:00Z",
        }
    )
    _ledger().put_item(Item={"pk": uc_pk, "sk": "EVENT#e2", "showAndSellId": "EVENT#e2"})
    _ledger().put_item(Item={"pk": uc_pk, "sk": "EVENT#no-id", "locationName": "Orphan"})

    summaries = [
        {
            "pk": uc_pk,
            "sk": "CREDIT_SUMMARY#CAMPAIGN#c-alpha",
            "profileId": "PROFILE#p-alpha",
            "campaignId": "CAMPAIGN#c-alpha",
            "approvedAmountCents": 2500,
            "byShowAndSellId": {
                "EVENT#e1": {"amountCents": 1500, "actualMinutes": 45},
                "EVENT#e2": {"amountCents": 1000, "actualMinutes": 30},
                "EVENT#not-map": "skip-me",
                "EVENT#missing-ev": {"amountCents": 0, "actualMinutes": 5},
            },
        },
        {
            "pk": uc_pk,
            "sk": "CREDIT_SUMMARY#CAMPAIGN#c-beta",
            "profileId": "PROFILE#p-beta",
            "campaignId": "CAMPAIGN#c-beta",
            "approvedAmountCents": 0,
            "byShowAndSellId": {"EVENT#e1": {"amountCents": 0, "actualMinutes": 20}},
        },
        {
            "pk": uc_pk,
            "sk": "CREDIT_SUMMARY#CAMPAIGN#c-noowner",
            "profileId": "PROFILE#p-noowner",
            "campaignId": "CAMPAIGN#c-noowner",
            "approvedAmountCents": 500,
            "byShowAndSellId": "not-a-mapping",
        },
        {
            "pk": uc_pk,
            "sk": "CREDIT_SUMMARY#CAMPAIGN#c-zero",
            "profileId": "PROFILE#p-zero",
            "campaignId": "CAMPAIGN#c-zero",
            "approvedAmountCents": 0,
            "byShowAndSellId": {},
        },
        {
            "pk": uc_pk,
            "sk": "CREDIT_SUMMARY#no-pid",
            "approvedAmountCents": 0,
            "byShowAndSellId": {},
        },
    ]
    for summary in summaries:
        _ledger().put_item(Item=summary)

    status, data = _call("GET", url)
    assert status == 200
    assert data["unitCampaignId"] == uc_pk
    assert data["unitTimezone"] == "America/Denver"
    assert data["totalApprovedAmountCents"] == 3000
    scouts = data["scouts"]
    assert [(s["profileId"], s["sellerName"]) for s in scouts] == [
        ("PROFILE#p-beta", "alpha member"),
        ("PROFILE#p-alpha", "Beta Live Scout"),
        ("PROFILE#p-noowner", "PROFILE#p-noowner"),
    ]
    assert scouts[0] == {
        "profileId": "PROFILE#p-beta",
        "campaignId": "CAMPAIGN#c-beta",
        "sellerName": "alpha member",
        "approvedAmountCents": 0,
        "eventCount": 1,
        "events": [
            {
                "showAndSellId": "EVENT#e1",
                "locationName": "City Hall",
                "startAt": "2026-10-15T20:30:00Z",
                "eventDate": "Oct 15, 2026",
                "actualMinutes": 20,
                "amountCents": 0,
            }
        ],
    }
    alpha_events = scouts[1]["events"]
    assert scouts[1]["eventCount"] == 3
    assert [(e["showAndSellId"], e["startAt"], e["eventDate"]) for e in alpha_events] == [
        ("EVENT#e2", "", ""),
        ("EVENT#missing-ev", "", ""),
        ("EVENT#e1", "2026-10-15T20:30:00Z", "Oct 15, 2026"),
    ]
    assert alpha_events[0] == {
        "showAndSellId": "EVENT#e2",
        "locationName": "Show & Sell Event",
        "startAt": "",
        "eventDate": "",
        "actualMinutes": 30,
        "amountCents": 1000,
    }
    assert scouts[2] == {
        "profileId": "PROFILE#p-noowner",
        "campaignId": "CAMPAIGN#c-noowner",
        "sellerName": "PROFILE#p-noowner",
        "approvedAmountCents": 500,
        "eventCount": 0,
        "events": [],
    }

    _units().update_item(
        Key={"pk": uid, "sk": "METADATA"},
        UpdateExpression="REMOVE #tz",
        ExpressionAttributeNames={"#tz": "timezone"},
    )
    st_utc, utc_data = _call("GET", url)
    assert st_utc == 200 and utc_data["unitTimezone"] == "UTC"
