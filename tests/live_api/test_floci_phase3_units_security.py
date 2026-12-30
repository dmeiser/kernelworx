# cspell:ignore hdrs
from __future__ import annotations

import hashlib
import re
import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request

import pytest
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from tests.live_api.test_floci_phase1_security import (
    _OPENER,
    PNG_1X1,
    LiveContext,
    LiveUser,
    _assert_cognito_absent,
    _assert_cognito_present,
    _decode_jwt_payload,
    _multipart_post_body,
    _query_all,
    _raw_http,
    _seg,
    admin_mfa,
    clients,
    floci_stack,
    security_contract,
)
from tests.live_api.test_floci_phase2_ui_security import (
    HTML_CONTENT_TYPE,
    XSS_ESCAPED,
    XSS_PAYLOAD,
    _assert_html_ok,
    _assert_xss_escaped,
    _form_request,
)

__all__ = ["admin_mfa", "clients", "ctx", "floci_stack"]

_NOT_FOUND_S3_CODES = frozenset({"404", "NoSuchKey", "NotFound"})
_UNIT_INVITE_CODE_RE = re.compile(r"New Unit Admin invite code:\s*([A-Z0-9]{16})")
_JOIN_PREVIEW_KEYS = frozenset(
    {
        "unitCampaignId",
        "unitId",
        "unitDisplayName",
        "unitType",
        "unitNumber",
        "city",
        "state",
        "campaignName",
        "campaignYear",
        "catalogId",
        "catalogName",
        "joinCode",
        "eligibleProfiles",
    }
)
_ELIGIBLE_PROFILE_KEYS = frozenset({"profileId", "sellerName", "isOwner", "matchingCampaigns", "existingMembership"})


def _raw_http_bytes(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict[str, str], bytes]:
    req = Request(url, headers=headers or {}, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
    except HTTPError as exc:
        hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        return exc.code, hdrs, exc.read()


def _assert_no_store(resp: Any) -> None:
    assert resp.headers.get("cache-control") == "no-store", resp.headers


def _assert_s3_absent(s3_client: Any, key: str, *, bucket: str) -> None:
    try:
        s3_client.head_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        assert exc.response.get("Error", {}).get("Code", "") in _NOT_FOUND_S3_CODES, str(exc)
        return
    raise AssertionError(f"Expected S3 object {key} to be absent")


def _throttle_key(account_id: str, when: datetime) -> str:
    return f"UNIT_INVITE_REDEMPTION#{account_id}#WINDOW#{when.strftime('%Y-%m-%dT%H')}"


def _current_throttle_attempts(ctx_obj: UnitLiveContext, account_id: str) -> int:
    key = _throttle_key(account_id, datetime.now(UTC))
    item = ctx_obj.table("public-order-throttles").get_item(Key={"key": key}, ConsistentRead=True).get("Item")
    return int(item.get("attempts", 0)) if item else 0


class UnitLiveContext(LiveContext):
    def __init__(self, stack: dict[str, str], clients_map: dict[str, Any]) -> None:
        super().__init__(stack, clients_map)
        self.unit_ids: set[str] = set()
        self.uc_ids: set[str] = set()
        self.unit_invite_codes: set[str] = set()
        self.join_codes: set[str] = set()
        self.ledger_keys: set[tuple[str, str]] = set()
        self.idem_keys: set[tuple[str, str]] = set()

    def ledger_table(self) -> Any:
        return self.table("unit-campaign-ledger")

    def unit_version(self, unit_id: str) -> int:
        item = self.table("units").get_item(Key={"pk": unit_id, "sk": "METADATA"}, ConsistentRead=True).get("Item")
        assert item is not None, f"Unit {unit_id} missing"
        return int(item["version"])

    def uc_version(self, uc_id: str) -> int:
        item = self.table("units").get_item(Key={"pk": uc_id, "sk": "METADATA"}, ConsistentRead=True).get("Item")
        assert item is not None, f"Unit Campaign {uc_id} missing"
        return int(item["version"])

    def create_unit(self, user: LiveUser, **overrides: Any) -> dict[str, Any]:
        unique_num = (int(uuid.uuid4().hex[:6], 16) % 900_000) + 100
        payload: dict[str, Any] = {
            "unitType": "Pack",
            "unitNumber": unique_num,
            "city": f"TestCity{uuid.uuid4().hex[:6]}",
            "state": "CO",
            **overrides,
        }
        resp = self.request("POST", "/api/v1/units", token=user.id_token, body=payload)
        assert resp.status == 201, resp.raw
        _assert_no_store(resp)
        uid = str(resp.body["unitId"])
        self.unit_ids.add(uid)
        return dict(resp.body)

    def create_unit_campaign(self, user: LiveUser, unit_id: str, catalog_id: str, **overrides: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "campaignName": f"Fall Sale {uuid.uuid4().hex[:6]}",
            "campaignYear": 2026,
            "catalogId": catalog_id,
            **overrides,
        }
        resp = self.request("POST", f"/api/v1/units/{_seg(unit_id)}/campaigns", token=user.id_token, body=payload)
        assert resp.status == 201, resp.raw
        _assert_no_store(resp)
        uc_id = str(resp.body["unitCampaignId"])
        self.uc_ids.add(uc_id)
        if resp.body.get("joinCode"):
            self.join_codes.add(str(resp.body["joinCode"]))
        return dict(resp.body)

    def create_unit_invite(self, user: LiveUser, unit_id: str, **body: Any) -> dict[str, Any]:
        resp = self.request("POST", f"/api/v1/units/{_seg(unit_id)}/invites", token=user.id_token, body=body)
        assert resp.status == 201, resp.raw
        _assert_no_store(resp)
        code = str(resp.body["inviteCode"])
        self.unit_invite_codes.add(code)
        return dict(resp.body)

    def _discover_cleanup_targets(self) -> tuple[set[str], set[str], set[str]]:
        unit_ids = set(self.unit_ids)
        units = self.table("units")
        for _, sub, _ in self.user_identities:
            rows = self._swallow_result(
                lambda s=sub: _query_all(
                    units,
                    IndexName="accountId-unitId-index",
                    KeyConditionExpression=Key("accountId").eq(f"ACCOUNT#{s}"),
                )
            )
            for row in rows:
                if row.get("unitId"):
                    unit_ids.add(str(row["unitId"]))

        profile_ids = set(self.profile_ids)
        profiles = self.table("profiles")
        for _, sub, _ in self.user_identities:
            for row in self._swallow_result(
                lambda s=sub: _query_all(profiles, KeyConditionExpression=Key("ownerAccountId").eq(f"ACCOUNT#{s}"))
            ):
                if row.get("profileId"):
                    profile_ids.add(str(row["profileId"]))

        campaign_ids = {cid for _, cid in self.campaign_keys}
        campaigns = self.table("campaigns")
        for pid in profile_ids:
            for camp in self._swallow_result(
                lambda p=pid: _query_all(campaigns, KeyConditionExpression=Key("profileId").eq(p))
            ):
                if camp.get("campaignId"):
                    cid = str(camp["campaignId"])
                    campaign_ids.add(cid)
                    self.campaign_keys.add((str(pid), cid))
        return unit_ids, campaign_ids, profile_ids

    def _delete_s3_prefix(self, prefix: str) -> None:
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self.exports_bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            resp = self.s3.list_objects_v2(**kwargs)
            for obj in resp.get("Contents", []):
                self._swallow(lambda k=obj["Key"]: self.s3.delete_object(Bucket=self.exports_bucket, Key=k))
            if not resp.get("IsTruncated"):
                break
            token = resp.get("NextContinuationToken")
            if not token:
                break

    def _cleanup_unit_partitions(
        self,
        unit_ids: set[str],
        uc_ids: set[str],
        invite_codes: set[str],
        join_codes: set[str],
        campaign_ids: set[str],
    ) -> None:
        units = self.table("units")
        for unit_id in unit_ids:
            rows = self._swallow_result(lambda u=unit_id: _query_all(units, KeyConditionExpression=Key("pk").eq(u)))
            for row in rows:
                sk = str(row["sk"])
                if sk.startswith("INVITE#") and row.get("inviteCode"):
                    invite_codes.add(str(row["inviteCode"]))
                if sk.startswith("CAMPAIGN#") and row.get("unitCampaignId"):
                    uc_ids.add(str(row["unitCampaignId"]))
                    if row.get("joinCode"):
                        join_codes.add(str(row["joinCode"]))
                self._swallow(lambda pk=row["pk"], sk=sk: units.delete_item(Key={"pk": pk, "sk": sk}))
            bare_unit = unit_id.removeprefix("UNIT#")
            self._swallow(lambda p=f"payment-qr-codes/units/{bare_unit}/": self._delete_s3_prefix(p))

        ledger = self.ledger_table()
        for uc_id in uc_ids:
            rows = self._swallow_result(lambda u=uc_id: _query_all(units, KeyConditionExpression=Key("pk").eq(u)))
            for row in rows:
                if row.get("joinCode"):
                    join_codes.add(str(row["joinCode"]))
                if str(row["sk"]).startswith("MEMBER#") and row.get("campaignId"):
                    campaign_ids.add(str(row["campaignId"]))
                self._swallow(lambda pk=row["pk"], sk=row["sk"]: units.delete_item(Key={"pk": pk, "sk": sk}))
            ledger_rows = self._swallow_result(
                lambda u=uc_id: _query_all(ledger, KeyConditionExpression=Key("pk").eq(u))
            )
            for row in ledger_rows:
                self._swallow(lambda pk=row["pk"], sk=row["sk"]: ledger.delete_item(Key={"pk": pk, "sk": sk}))

    def _cleanup_unit_pointers_and_throttles(
        self,
        invite_codes: set[str],
        join_codes: set[str],
        campaign_ids: set[str],
    ) -> None:
        ledger = self.ledger_table()
        for pk, sk in list(self.ledger_keys):
            self._swallow(lambda pk=pk, sk=sk: ledger.delete_item(Key={"pk": pk, "sk": sk}))

        units = self.table("units")
        for code in join_codes:
            self._swallow(lambda c=code: units.delete_item(Key={"pk": f"JOIN#{c}", "sk": "POINTER"}))
        for code in invite_codes:
            self._swallow(lambda c=code: units.delete_item(Key={"pk": f"INVITE#{c}", "sk": "POINTER"}))
            for _, sub, _ in self.user_identities:
                pk = f"IDEM#ACCOUNT#{sub}#redeemUnitInvite#{code}"
                self._swallow(lambda p=pk: units.delete_item(Key={"pk": p, "sk": "IDEM"}))
        for pk, sk in list(self.idem_keys):
            self._swallow(lambda pk=pk, sk=sk: units.delete_item(Key={"pk": pk, "sk": sk}))
        for cid in campaign_ids:
            self._swallow(lambda c=cid: units.delete_item(Key={"pk": f"CAMPAIGN_JOIN#{c}", "sk": "GUARD"}))

        throttles = self.table("public-order-throttles")
        now = datetime.now(UTC)
        windows = (now, now - timedelta(hours=1))
        for _, sub, _ in self.user_identities:
            account_id = f"ACCOUNT#{sub}"
            for window in windows:
                key = _throttle_key(account_id, window)
                self._swallow(lambda k=key: throttles.delete_item(Key={"key": k}))

    def cleanup(self) -> None:
        def _sweep_units() -> None:
            unit_ids, campaign_ids, _ = self._discover_cleanup_targets()
            uc_ids = set(self.uc_ids)
            invite_codes = set(self.unit_invite_codes)
            join_codes = set(self.join_codes)
            self._cleanup_unit_partitions(unit_ids, uc_ids, invite_codes, join_codes, campaign_ids)
            self._cleanup_unit_pointers_and_throttles(invite_codes, join_codes, campaign_ids)

        self._swallow(_sweep_units)
        super().cleanup()


@pytest.fixture
def ctx(floci_stack: dict[str, str], clients: dict[str, Any]) -> Iterator[UnitLiveContext]:
    context = UnitLiveContext(floci_stack, clients)
    try:
        yield context
    finally:
        context.cleanup()


def _member_version(ctx_obj: UnitLiveContext, uc_id: str, profile_id: str) -> int:
    item = (
        ctx_obj.table("units")
        .get_item(Key={"pk": uc_id, "sk": f"MEMBER#{profile_id}"}, ConsistentRead=True)
        .get("Item")
    )
    assert item is not None, f"Member {profile_id} missing in {uc_id}"
    return int(item["version"])


def _track_join_idem(ctx_obj: UnitLiveContext, user: LiveUser, uc_id: str, idem_key: str) -> None:
    ctx_obj.idem_keys.add((f"IDEM#{user.account_id}#joinUnitCampaign#{uc_id}#{idem_key}", "IDEM"))


def _upload_qr_via_presigned_post(
    ctx_obj: UnitLiveContext,
    user: LiveUser,
    unit_id: str,
    method_id: str,
    content: bytes,
    *,
    content_type: str = "image/png",
    sha256: str | None = None,
) -> tuple[str, str]:
    payload: dict[str, Any] = {"contentType": content_type}
    if sha256 is not None:
        payload["sha256"] = sha256
    up = ctx_obj.request(
        "POST",
        f"/api/v1/units/{_seg(unit_id)}/payment-methods/{_seg(method_id)}/qr-upload",
        token=user.id_token,
        body=payload,
    )
    assert up.status == 200, up.raw
    _assert_no_store(up)
    s3_key = str(up.body["s3Key"])
    ctx_obj.s3_keys.add(s3_key)
    multipart_data, mp_content_type = _multipart_post_body(up.body["fields"], content)
    s3_post = _raw_http("POST", up.body["uploadUrl"], headers={"Content-Type": mp_content_type}, data=multipart_data)
    assert s3_post.status in (200, 201, 204), f"S3 presigned POST failed: {s3_post.status} {s3_post.raw[:400]}"
    return s3_key, str(up.body["uploadUrl"])


def test_units_auth_csrf_cross_tenant_and_global_admin_isolation(
    ctx: UnitLiveContext,
    admin_mfa: LiveUser,
) -> None:
    owner = ctx.make_user()
    outsider = ctx.make_user()
    reader = ctx.make_user()

    unit = ctx.create_unit(owner)
    uid = unit["unitId"]
    catalog = ctx.create_catalog(owner)
    uc = ctx.create_unit_campaign(owner, uid, catalog["catalogId"])
    uc_id = uc["unitCampaignId"]
    join_code = uc["joinCode"]
    profile = ctx.create_profile(owner, sellerName="Isolated Scout")
    pid = profile["profileId"]
    ctx.share_profile(owner, pid, reader.email, ["READ"])

    v0 = ctx.unit_version(uid)
    uc_v0 = ctx.uc_version(uc_id)

    admin_claims = _decode_jwt_payload(admin_mfa.id_token)
    assert admin_claims.get("mfa") is True, admin_claims
    assert "ADMIN" in admin_claims.get("cognito:groups", []), admin_claims

    for path in (
        "/api/v1/units",
        "/api/ui/units",
        f"/api/v1/units/{_seg(uid)}",
        f"/api/ui/units/{_seg(uid)}",
    ):
        anon = ctx.request("GET", path)
        assert anon.status == 401, f"Anonymous GET {path} returned {anon.status}: {anon.raw}"
        wrong_use = ctx.request("GET", path, token=owner.access_token)
        assert wrong_use.status == 401, f"Access-token GET {path} returned {wrong_use.status}: {wrong_use.raw}"

    csrf_v1_cases = [
        ("POST", "/api/v1/units", {"unitType": "Pack", "unitNumber": 9001, "city": "Denver", "state": "CO"}),
        ("PATCH", f"/api/v1/units/{_seg(uid)}", {"expectedVersion": v0, "displayName": "NoCsrf"}),
        ("DELETE", f"/api/v1/units/{_seg(uid)}/admins/{_seg(owner.account_id)}", None),
        ("POST", f"/api/v1/units/{_seg(uid)}/invites", {}),
        ("POST", f"/api/v1/units/{_seg(uid)}/payment-methods", {"displayName": "NoCsrf"}),
        ("POST", f"/api/v1/units/{_seg(uid)}/campaigns", {"campaignName": "X", "campaignYear": 2026}),
        ("PATCH", f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}", {"expectedVersion": uc_v0, "isActive": False}),
    ]
    for method, path, body in csrf_v1_cases:
        resp = ctx.request(method, path, token=owner.id_token, body=body, csrf=False)
        assert resp.status == 403, f"{method} {path} returned {resp.status}: {resp.raw}"
        assert resp.body["message"] == "Missing CSRF header", resp.raw

    csrf_ui_cases = [
        ("POST", "/api/ui/units", {"unitType": "Pack", "unitNumber": "9002", "city": "Denver", "state": "CO"}),
        ("POST", f"/api/ui/units/{_seg(uid)}", {"expectedVersion": str(v0), "displayName": "NoCsrf"}),
        ("DELETE", f"/api/ui/units/{_seg(uid)}/admins/{_seg(owner.account_id)}", None),
        ("POST", f"/api/ui/units/{_seg(uid)}/invites", {"expiresInDays": "7"}),
        ("POST", f"/api/ui/units/{_seg(uid)}/payment-methods", {"displayName": "NoCsrf"}),
        ("POST", f"/api/ui/units/{_seg(uid)}/campaigns", {"campaignName": "X", "campaignYear": "2026"}),
    ]
    for method, path, form in csrf_ui_cases:
        resp = _form_request(ctx, method, path, token=owner.id_token, form=form, csrf=False, htmx=False)
        assert resp.status == 403, f"{method} {path} returned {resp.status}: {resp.raw}"
        assert resp.body["message"] == "Missing CSRF header", resp.raw

    cross_tenant_v1 = [
        ("GET", f"/api/v1/units/{_seg(uid)}", None),
        ("PATCH", f"/api/v1/units/{_seg(uid)}", {"expectedVersion": v0, "displayName": "Intruder"}),
        ("GET", f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}", None),
        ("PATCH", f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}", {"expectedVersion": uc_v0, "isActive": False}),
    ]
    for method, path, body in cross_tenant_v1:
        resp = ctx.request(method, path, token=outsider.id_token, body=body)
        assert resp.status == 404, f"Outsider {method} {path} returned {resp.status}: {resp.raw}"
        assert resp.body["errorCode"] == "NOT_FOUND", resp.raw

    cross_tenant_ui = [
        ("GET", f"/api/ui/units/{_seg(uid)}", None),
        ("POST", f"/api/ui/units/{_seg(uid)}", {"expectedVersion": str(v0), "displayName": "Intruder"}),
        ("GET", f"/api/ui/units/{_seg(uid)}/campaigns/{_seg(uc_id)}", None),
        (
            "POST",
            f"/api/ui/units/{_seg(uid)}/campaigns/{_seg(uc_id)}",
            {"expectedVersion": str(uc_v0), "isActive": "false"},
        ),
    ]
    for method, path, form in cross_tenant_ui:
        resp = _form_request(ctx, method, path, token=outsider.id_token, form=form)
        assert resp.status == 404, f"Outsider UI {method} {path} returned {resp.status}: {resp.raw}"

    # SS-API-04: Global ADMIN with MFA must never bypass Unit Admin grant checks.
    global_admin_probes = [
        ("GET", f"/api/v1/units/{_seg(uid)}", None),
        ("PATCH", f"/api/v1/units/{_seg(uid)}", {"expectedVersion": v0, "displayName": "GlobalAdmin"}),
        ("GET", f"/api/v1/units/{_seg(uid)}/admins", None),
        ("DELETE", f"/api/v1/units/{_seg(uid)}/admins/{_seg(owner.account_id)}", None),
        ("GET", f"/api/v1/units/{_seg(uid)}/invites", None),
        ("POST", f"/api/v1/units/{_seg(uid)}/invites", {}),
        ("GET", f"/api/v1/units/{_seg(uid)}/payment-methods", None),
        ("POST", f"/api/v1/units/{_seg(uid)}/payment-methods", {"displayName": "GlobalAdmin"}),
        ("GET", f"/api/v1/units/{_seg(uid)}/campaigns", None),
        (
            "POST",
            f"/api/v1/units/{_seg(uid)}/campaigns",
            {"campaignName": "GlobalAdmin", "campaignYear": 2026, "catalogId": catalog["catalogId"]},
        ),
        ("GET", f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}", None),
        ("PATCH", f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}", {"expectedVersion": uc_v0, "isActive": False}),
    ]
    for method, path, body in global_admin_probes:
        resp = ctx.request(method, path, token=admin_mfa.id_token, body=body)
        assert resp.status == 404, f"Global ADMIN {method} {path} returned {resp.status}: {resp.raw}"
        assert resp.body["errorCode"] == "NOT_FOUND", resp.raw

    for ui_path in (f"/api/ui/units/{_seg(uid)}", f"/api/ui/units/{_seg(uid)}/campaigns/{_seg(uc_id)}"):
        resp = _form_request(ctx, "GET", ui_path, token=admin_mfa.id_token)
        assert resp.status == 404, f"Global ADMIN UI GET {ui_path} returned {resp.status}: {resp.raw}"

    assert ctx.unit_version(uid) == v0
    assert ctx.uc_version(uc_id) == uc_v0

    read_only_join = ctx.request(
        "POST", "/api/v1/units/join", token=reader.id_token, body={"joinCode": join_code, "profileId": pid}
    )
    assert read_only_join.status == 403, read_only_join.raw
    assert read_only_join.body["errorCode"] == "FORBIDDEN", read_only_join.raw

    stranger_join = ctx.request(
        "POST", "/api/v1/units/join", token=outsider.id_token, body={"joinCode": join_code, "profileId": pid}
    )
    assert stranger_join.status == 404, stranger_join.raw
    assert stranger_join.body["errorCode"] == "NOT_FOUND", stranger_join.raw


@security_contract(
    "GET /api/v1/units",
    "POST /api/v1/units",
    "GET /api/v1/units/{unitId}",
    "GET /api/v1/units/{unitId}/admins",
    "DELETE /api/v1/units/{unitId}/admins/{accountId}",
    "GET /api/v1/units/{unitId}/invites",
    "POST /api/v1/units/{unitId}/invites",
    "DELETE /api/v1/units/{unitId}/invites/{inviteCode}",
    "POST /api/v1/units/invites/redeem",
)
def test_unit_admin_invite_lifecycle_and_immediate_revocation(ctx: UnitLiveContext) -> None:
    owner = ctx.make_user()
    user_b = ctx.make_user()

    unit = ctx.create_unit(owner, displayName="Alpha Unit")
    uid = unit["unitId"]

    listed = ctx.request("GET", "/api/v1/units", token=owner.id_token)
    assert listed.status == 200, listed.raw
    _assert_no_store(listed)
    assert uid in {u["unitId"] for u in listed.body["units"]}

    detail = ctx.request("GET", f"/api/v1/units/{_seg(uid)}", token=owner.id_token)
    assert detail.status == 200, detail.raw
    _assert_no_store(detail)
    assert detail.body["adminCount"] == 1

    invite = ctx.create_unit_invite(owner, uid, expiresInDays=7)
    code = invite["inviteCode"]
    assert len(code) == 16

    invites = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/invites", token=owner.id_token)
    assert invites.status == 200, invites.raw
    _assert_no_store(invites)
    assert code in {i["inviteCode"] for i in invites.body["invites"]}

    redeemed = ctx.request("POST", "/api/v1/units/invites/redeem", token=user_b.id_token, body={"inviteCode": code})
    assert redeemed.status == 200, redeemed.raw
    _assert_no_store(redeemed)
    assert redeemed.body["unitId"] == uid
    assert redeemed.body["alreadyAdmin"] is False

    admins = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/admins", token=owner.id_token)
    assert admins.status == 200, admins.raw
    _assert_no_store(admins)
    assert admins.body["adminCount"] == 2
    assert {a["accountId"] for a in admins.body["admins"]} == {owner.account_id, user_b.account_id}

    b_v1 = ctx.request("GET", f"/api/v1/units/{_seg(uid)}", token=user_b.id_token)
    assert b_v1.status == 200, b_v1.raw
    b_ui = _form_request(ctx, "GET", f"/api/ui/units/{_seg(uid)}", token=user_b.id_token)
    _assert_html_ok(b_ui)

    revoked = ctx.request("DELETE", f"/api/v1/units/{_seg(uid)}/admins/{_seg(user_b.account_id)}", token=owner.id_token)
    assert revoked.status == 200, revoked.raw
    _assert_no_store(revoked)
    assert revoked.body["deleted"] is True

    replay_v1 = ctx.request("GET", f"/api/v1/units/{_seg(uid)}", token=user_b.id_token)
    assert replay_v1.status == 404, replay_v1.raw
    assert replay_v1.body["errorCode"] == "NOT_FOUND", replay_v1.raw

    replay_ui = _form_request(ctx, "GET", f"/api/ui/units/{_seg(uid)}", token=user_b.id_token)
    assert replay_ui.status == 404, replay_ui.raw

    b_list = ctx.request("GET", "/api/v1/units", token=user_b.id_token)
    assert b_list.status == 200, b_list.raw
    assert uid not in {u["unitId"] for u in b_list.body["units"]}

    invite2 = ctx.create_unit_invite(owner, uid, expiresInDays=3)
    code2 = invite2["inviteCode"]
    del_inv = ctx.request("DELETE", f"/api/v1/units/{_seg(uid)}/invites/{_seg(code2)}", token=owner.id_token)
    assert del_inv.status == 200, del_inv.raw
    _assert_no_store(del_inv)
    assert del_inv.body["deleted"] is True

    invites_after = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/invites", token=owner.id_token)
    assert invites_after.status == 200, invites_after.raw
    assert code2 not in {i["inviteCode"] for i in invites_after.body["invites"]}

    redeem_revoked = ctx.request(
        "POST", "/api/v1/units/invites/redeem", token=user_b.id_token, body={"inviteCode": code2}
    )
    assert redeem_revoked.status == 404, redeem_revoked.raw


@security_contract(
    "GET /api/v1/units/{unitId}/payment-methods",
    "POST /api/v1/units/{unitId}/payment-methods",
    "PATCH /api/v1/units/{unitId}/payment-methods/{paymentMethodId}",
    "POST /api/v1/units/{unitId}/payment-methods/{paymentMethodId}/qr-upload",
    "POST /api/v1/units/{unitId}/payment-methods/{paymentMethodId}/qr-confirm",
    "DELETE /api/v1/units/{unitId}/payment-methods/{paymentMethodId}/qr",
)
def test_unit_qr_two_prefix_s3_enforcement(ctx: UnitLiveContext) -> None:
    owner = ctx.make_user()
    unit = ctx.create_unit(owner)
    other_unit = ctx.create_unit(owner)
    uid = unit["unitId"]
    bare_uid = uid.removeprefix("UNIT#")
    other_bare_uid = other_unit["unitId"].removeprefix("UNIT#")

    created_pm = ctx.request(
        "POST",
        f"/api/v1/units/{_seg(uid)}/payment-methods",
        token=owner.id_token,
        body={"displayName": "VenmoUnit"},
    )
    assert created_pm.status == 201, created_pm.raw
    _assert_no_store(created_pm)
    mid = str(created_pm.body["paymentMethodId"])

    patched_pm = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}",
        token=owner.id_token,
        body={"expectedVersion": int(created_pm.body["version"]), "displayName": "VenmoQR"},
    )
    assert patched_pm.status == 200, patched_pm.raw
    _assert_no_store(patched_pm)
    assert patched_pm.body["displayName"] == "VenmoQR"

    bad_mime = ctx.request(
        "POST",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}/qr-upload",
        token=owner.id_token,
        body={"contentType": "image/svg+xml"},
    )
    assert bad_mime.status == 400, bad_mime.raw

    bad_prefix_keys = [
        f"payment-qr-codes/units/{bare_uid}/{mid}/attachments/{'a' * 64}-x.png",
        f"payment-qr-codes/units/{other_bare_uid}/{mid}/uploads/{'a' * 64}-x.png",
    ]
    for bad_key in bad_prefix_keys:
        resp = ctx.request(
            "POST",
            f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}/qr-confirm",
            token=owner.id_token,
            body={"s3Key": bad_key},
        )
        assert resp.status == 400, f"Key {bad_key} returned {resp.status}: {resp.raw}"

    missing_key = f"payment-qr-codes/units/{bare_uid}/{mid}/uploads/{'b' * 64}-missing.png"
    missing = ctx.request(
        "POST",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}/qr-confirm",
        token=owner.id_token,
        body={"s3Key": missing_key},
    )
    assert missing.status == 404, missing.raw

    spoof_key, _ = _upload_qr_via_presigned_post(ctx, owner, uid, mid, b"not a real png")
    spoof_confirm = ctx.request(
        "POST",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}/qr-confirm",
        token=owner.id_token,
        body={"s3Key": spoof_key},
    )
    assert spoof_confirm.status == 400, spoof_confirm.raw

    meta_after_spoof = ctx.table("units").get_item(Key={"pk": uid, "sk": "METADATA"}, ConsistentRead=True)["Item"]
    stored_after_spoof = next(m for m in meta_after_spoof["paymentMethods"] if m["paymentMethodId"] == mid)
    assert stored_after_spoof["qrCodeS3Key"] is None

    listed_after_spoof = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/payment-methods", token=owner.id_token)
    assert listed_after_spoof.status == 200, listed_after_spoof.raw
    _assert_no_store(listed_after_spoof)
    pm_after_spoof = next(m for m in listed_after_spoof.body["paymentMethods"] if m["paymentMethodId"] == mid)
    assert pm_after_spoof["qrCodeUrl"] is None

    real_sha = hashlib.sha256(PNG_1X1).hexdigest()
    upload_key, _ = _upload_qr_via_presigned_post(ctx, owner, uid, mid, PNG_1X1, sha256=real_sha)
    assert upload_key.startswith(f"payment-qr-codes/units/{bare_uid}/{mid}/uploads/")

    confirmed = ctx.request(
        "POST",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}/qr-confirm",
        token=owner.id_token,
        body={"s3Key": upload_key, "sha256": real_sha},
    )
    assert confirmed.status == 200, confirmed.raw
    _assert_no_store(confirmed)
    assert confirmed.body["qrCodeUrl"]

    meta_after_confirm = ctx.table("units").get_item(Key={"pk": uid, "sk": "METADATA"}, ConsistentRead=True)["Item"]
    stored_after_confirm = next(m for m in meta_after_confirm["paymentMethods"] if m["paymentMethodId"] == mid)
    attachment_key = str(stored_after_confirm["qrCodeS3Key"])
    assert attachment_key.startswith(f"payment-qr-codes/units/{bare_uid}/{mid}/attachments/{real_sha}-")
    assert attachment_key.endswith(".png")
    ctx.s3_keys.add(attachment_key)
    _assert_s3_absent(ctx.s3, upload_key, bucket=ctx.exports_bucket)

    listed_with_qr = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/payment-methods", token=owner.id_token)
    assert listed_with_qr.status == 200, listed_with_qr.raw
    pm_with_qr = next(m for m in listed_with_qr.body["paymentMethods"] if m["paymentMethodId"] == mid)
    get_url = str(pm_with_qr["qrCodeUrl"])
    status, _, body_bytes = _raw_http_bytes("GET", get_url)
    assert status == 200, f"Presigned GET failed with {status}"
    assert body_bytes == PNG_1X1

    deactivated_pm = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}",
        token=owner.id_token,
        body={"expectedVersion": int(pm_with_qr["version"]), "isActive": False},
    )
    assert deactivated_pm.status == 200, deactivated_pm.raw
    assert deactivated_pm.body["isActive"] is False, deactivated_pm.raw

    listed_inactive = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/payment-methods", token=owner.id_token)
    assert listed_inactive.status == 200, listed_inactive.raw
    _assert_no_store(listed_inactive)
    pm_inactive = next(m for m in listed_inactive.body["paymentMethods"] if m["paymentMethodId"] == mid)
    assert pm_inactive["isActive"] is False
    assert pm_inactive["qrCodeUrl"], pm_inactive
    inactive_url = str(pm_inactive["qrCodeUrl"])
    inactive_status, _, inactive_bytes = _raw_http_bytes("GET", inactive_url)
    assert inactive_status == 200, f"Inactive method presigned GET failed with {inactive_status}"
    assert inactive_bytes == PNG_1X1

    deleted_qr = ctx.request(
        "DELETE",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}/qr",
        token=owner.id_token,
    )
    assert deleted_qr.status == 200, deleted_qr.raw
    _assert_no_store(deleted_qr)
    assert deleted_qr.body["deleted"] is True

    listed_after_del = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/payment-methods", token=owner.id_token)
    assert listed_after_del.status == 200, listed_after_del.raw
    pm_after_del = next(m for m in listed_after_del.body["paymentMethods"] if m["paymentMethodId"] == mid)
    assert pm_after_del["qrCodeUrl"] is None
    meta_after_del = ctx.table("units").get_item(Key={"pk": uid, "sk": "METADATA"}, ConsistentRead=True)["Item"]
    stored_after_del = next(m for m in meta_after_del["paymentMethods"] if m["paymentMethodId"] == mid)
    assert stored_after_del["qrCodeS3Key"] is None
    _assert_s3_absent(ctx.s3, attachment_key, bucket=ctx.exports_bucket)


@security_contract(
    "PATCH /api/v1/units/{unitId}",
    "GET /api/v1/units/{unitId}/campaigns",
    "POST /api/v1/units/{unitId}/campaigns",
    "GET /api/v1/units/{unitId}/campaigns/{unitCampaignId}",
    "PATCH /api/v1/units/{unitId}/campaigns/{unitCampaignId}",
    "GET /api/v1/units/join/{joinCode}",
    "POST /api/v1/units/join",
    "GET /api/v1/units/memberships",
    "DELETE /api/v1/units/{unitId}/campaigns/{unitCampaignId}/members/{profileId}",
)
def test_unit_duplicates_payment_rules_campaigns_and_roster_lifecycle(
    ctx: UnitLiveContext,
    admin_mfa: LiveUser,
) -> None:
    owner = ctx.make_user()
    scout_parent = ctx.make_user()

    u1 = ctx.create_unit(owner, unitType="Pack", unitNumber=3149, city="Denver", state="CO")
    uid = u1["unitId"]

    dup_resp = ctx.request(
        "POST",
        "/api/v1/units",
        token=owner.id_token,
        body={"unitType": "Pack", "unitNumber": 3149, "city": "Denver", "state": "CO"},
    )
    assert dup_resp.status == 409, dup_resp.raw
    assert dup_resp.body["error"]["details"]["subcode"] == "DUPLICATE_UNIT_METADATA"

    u2 = ctx.create_unit(owner, unitType="Pack", unitNumber=3149, city="Denver", state="CO", duplicateConfirmed=True)
    assert u2["unitId"] != uid

    denver_149 = ctx.create_unit(owner, unitType="Pack", unitNumber=149, city="Denver", state="CO")
    boulder_149 = ctx.create_unit(owner, unitType="Pack", unitNumber=149, city="Boulder", state="CO")
    assert denver_149["unitId"] != boulder_149["unitId"]

    patched_unit = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}",
        token=owner.id_token,
        body={"expectedVersion": int(u1["version"]), "displayName": "Pack 3149 Updated"},
    )
    assert patched_unit.status == 200, patched_unit.raw
    _assert_no_store(patched_unit)
    assert patched_unit.body["displayName"] == "Pack 3149 Updated"
    assert patched_unit.body["version"] == int(u1["version"]) + 1

    stale_unit = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}",
        token=owner.id_token,
        body={"expectedVersion": int(u1["version"]), "displayName": "Stale"},
    )
    assert stale_unit.status == 409, stale_unit.raw
    assert stale_unit.body["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    pms = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/payment-methods", token=owner.id_token)
    assert pms.status == 200, pms.raw
    assert [m["displayName"] for m in pms.body["paymentMethods"] if m["isBuiltIn"]] == ["Cash", "Check", "Other"]

    for reserved in ("cash", "Check", "Other"):
        bad_pm = ctx.request(
            "POST", f"/api/v1/units/{_seg(uid)}/payment-methods", token=owner.id_token, body={"displayName": reserved}
        )
        assert bad_pm.status == 400, f"Reserved {reserved} returned {bad_pm.status}: {bad_pm.raw}"

    venmo = ctx.request(
        "POST", f"/api/v1/units/{_seg(uid)}/payment-methods", token=owner.id_token, body={"displayName": "venmo"}
    )
    assert venmo.status == 201, venmo.raw
    dup_pm = ctx.request(
        "POST", f"/api/v1/units/{_seg(uid)}/payment-methods", token=owner.id_token, body={"displayName": "Venmo"}
    )
    assert dup_pm.status == 409, dup_pm.raw
    assert dup_pm.body["error"]["details"]["subcode"] == "DUPLICATE_PAYMENT_METHOD_NAME"

    mid = str(venmo.body["paymentMethodId"])
    renamed_pm = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}",
        token=owner.id_token,
        body={"expectedVersion": 1, "displayName": "Venmo Main"},
    )
    assert renamed_pm.status == 200 and renamed_pm.body["version"] == 2, renamed_pm.raw

    deactivated_pm = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}",
        token=owner.id_token,
        body={"expectedVersion": 2, "isActive": False},
    )
    assert (
        deactivated_pm.status == 200
        and deactivated_pm.body["isActive"] is False
        and deactivated_pm.body["version"] == 3
    ), deactivated_pm.raw

    react_pm = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}",
        token=owner.id_token,
        body={"expectedVersion": 3, "isActive": True},
    )
    assert react_pm.status == 200 and react_pm.body["isActive"] is True and react_pm.body["version"] == 4, react_pm.raw

    stale_pm = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}",
        token=owner.id_token,
        body={"expectedVersion": 1, "displayName": "Stale PM"},
    )
    assert stale_pm.status == 409, stale_pm.raw
    assert stale_pm.body["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    catalog_resp = ctx.request(
        "POST",
        "/api/v1/admin/catalogs",
        token=admin_mfa.id_token,
        body={
            "catalogName": f"Unit Popcorn Catalog {uuid.uuid4().hex[:6]}",
            "isPublic": True,
            "products": [{"productName": "Cookie Box", "priceCents": 500, "sortOrder": 0}],
        },
    )
    assert catalog_resp.status == 201, catalog_resp.raw
    catalog = dict(catalog_resp.body)
    ctx.catalog_ids.add(str(catalog["catalogId"]))
    other_catalog = ctx.create_catalog(scout_parent, name="Other Catalog")
    uc = ctx.create_unit_campaign(owner, uid, catalog["catalogId"], campaignName="2026 Popcorn Sale")
    uc_id = uc["unitCampaignId"]
    join_code = uc["joinCode"]

    listed_uc = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/campaigns", token=owner.id_token)
    assert listed_uc.status == 200, listed_uc.raw
    _assert_no_store(listed_uc)
    assert uc_id in {c["unitCampaignId"] for c in listed_uc.body["campaigns"]}

    bad_cat_patch = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}",
        token=owner.id_token,
        body={"expectedVersion": 1, "catalogId": other_catalog["catalogId"]},
    )
    assert bad_cat_patch.status == 400, bad_cat_patch.raw

    profile_auto = ctx.create_profile(scout_parent, sellerName="Auto Join Scout")
    profile_existing = ctx.create_profile(scout_parent, sellerName="Existing Join Scout")
    owner_profile = ctx.create_profile(owner, sellerName="Other Family Scout")
    p_auto = profile_auto["profileId"]
    p_exist = profile_existing["profileId"]
    camp_match = ctx.create_campaign(scout_parent, p_exist, catalog["catalogId"], name="Matched Scout Sale")
    camp_alt = ctx.create_campaign(scout_parent, p_exist, catalog["catalogId"], name="Second Matched Sale")
    camp_wrong = ctx.create_campaign(scout_parent, p_exist, other_catalog["catalogId"], name="Wrong Cat Sale")

    signup_key = (uc_id, f"SIGNUP#{uuid.uuid4()}#{p_exist}")
    custody_key = (uc_id, f"CUSTODY#{p_exist}#PROD#1")
    ledger = ctx.ledger_table()
    signup_row = {"pk": signup_key[0], "sk": signup_key[1], "profileId": p_exist, "amountCents": 1500}
    custody_row = {"pk": custody_key[0], "sk": custody_key[1], "profileId": p_exist, "withScoutQty": 4}
    ledger.put_item(Item=signup_row)
    ledger.put_item(Item=custody_row)
    ctx.ledger_keys.add(signup_key)
    ctx.ledger_keys.add(custody_key)

    deactivated_uc = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}",
        token=owner.id_token,
        body={"expectedVersion": 1, "isActive": False},
    )
    assert deactivated_uc.status == 200 and deactivated_uc.body["isActive"] is False, deactivated_uc.raw

    inactive_preview = ctx.request("GET", f"/api/v1/units/join/{_seg(join_code)}", token=scout_parent.id_token)
    assert inactive_preview.status == 404, inactive_preview.raw
    assert ledger.get_item(Key={"pk": signup_key[0], "sk": signup_key[1]}, ConsistentRead=True)["Item"] == signup_row
    assert ledger.get_item(Key={"pk": custody_key[0], "sk": custody_key[1]}, ConsistentRead=True)["Item"] == custody_row

    react_uc = ctx.request(
        "PATCH",
        f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}",
        token=owner.id_token,
        body={"expectedVersion": 2, "isActive": True},
    )
    assert react_uc.status == 200 and react_uc.body["isActive"] is True, react_uc.raw

    preview = ctx.request("GET", f"/api/v1/units/join/{_seg(join_code)}", token=scout_parent.id_token)
    assert preview.status == 200, preview.raw
    _assert_no_store(preview)
    assert set(preview.body.keys()) == _JOIN_PREVIEW_KEYS
    for ep in preview.body["eligibleProfiles"]:
        assert set(ep.keys()) == _ELIGIBLE_PROFILE_KEYS
    eligible_profile_ids = {ep["profileId"] for ep in preview.body["eligibleProfiles"]}
    assert eligible_profile_ids == {p_auto, p_exist}
    assert owner_profile["profileId"] not in eligible_profile_ids

    mismatch_join = ctx.request(
        "POST",
        "/api/v1/units/join",
        token=scout_parent.id_token,
        body={"joinCode": join_code, "profileId": p_exist, "campaignId": camp_wrong["campaignId"]},
    )
    assert mismatch_join.status == 400, mismatch_join.raw

    joined_auto = ctx.request(
        "POST",
        "/api/v1/units/join",
        token=scout_parent.id_token,
        body={"joinCode": join_code, "profileId": p_auto},
    )
    assert joined_auto.status == 201, joined_auto.raw
    _assert_no_store(joined_auto)
    assert joined_auto.body["status"] == "ACTIVE"
    ctx.campaign_keys.add((p_auto, str(joined_auto.body["campaignId"])))

    joined_exist = ctx.request(
        "POST",
        "/api/v1/units/join",
        token=scout_parent.id_token,
        body={"joinCode": join_code, "profileId": p_exist, "campaignId": camp_match["campaignId"]},
    )
    assert joined_exist.status == 201, joined_exist.raw
    assert joined_exist.body["campaignId"] == camp_match["campaignId"]
    assert joined_exist.body["status"] == "ACTIVE"
    assert joined_exist.body["version"] == 1

    memberships = ctx.request("GET", "/api/v1/units/memberships", token=scout_parent.id_token)
    assert memberships.status == 200, memberships.raw
    _assert_no_store(memberships)
    assert {(m["unitCampaignId"], m["profileId"]) for m in memberships.body["memberships"]} == {
        (uc_id, p_auto),
        (uc_id, p_exist),
    }

    uc_detail = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}", token=owner.id_token)
    assert uc_detail.status == 200, uc_detail.raw
    _assert_no_store(uc_detail)
    assert {m["profileId"] for m in uc_detail.body["members"]} == {p_auto, p_exist}

    member_path = f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}/members/{_seg(p_exist)}"
    member_ver = _member_version(ctx, uc_id, str(p_exist))

    missing_ver = ctx.request("DELETE", member_path, token=owner.id_token)
    assert missing_ver.status == 400, missing_ver.raw
    assert missing_ver.body["errorCode"] == "INVALID_INPUT", missing_ver.raw

    stale_ver = ctx.request("DELETE", member_path, token=owner.id_token, body={"expectedVersion": member_ver + 1})
    assert stale_ver.status == 409, stale_ver.raw
    assert stale_ver.body["errorCode"] == "CONFLICT", stale_ver.raw
    assert stale_ver.body["error"]["details"]["subcode"] == "VERSION_MISMATCH", stale_ver.raw

    removed = ctx.request(
        "DELETE",
        member_path,
        token=owner.id_token,
        body={"expectedVersion": member_ver},
    )
    assert removed.status == 200, removed.raw
    _assert_no_store(removed)
    assert removed.body["status"] == "REMOVED"
    assert removed.body["version"] == 2

    guard = ctx.table("units").get_item(
        Key={"pk": f"CAMPAIGN_JOIN#{camp_match['campaignId']}", "sk": "GUARD"},
        ConsistentRead=True,
    )["Item"]
    assert guard.get("activeUnitCampaignId") is None
    assert ledger.get_item(Key={"pk": signup_key[0], "sk": signup_key[1]}, ConsistentRead=True)["Item"] == signup_row
    assert ledger.get_item(Key={"pk": custody_key[0], "sk": custody_key[1]}, ConsistentRead=True)["Item"] == custody_row

    rejoin_diff = ctx.request(
        "POST",
        "/api/v1/units/join",
        token=scout_parent.id_token,
        body={"joinCode": join_code, "profileId": p_exist, "campaignId": camp_alt["campaignId"]},
    )
    assert rejoin_diff.status == 409, rejoin_diff.raw
    assert rejoin_diff.body["error"]["details"]["subcode"] == "MEMBERSHIP_CAMPAIGN_IMMUTABLE"

    rejoin_same = ctx.request(
        "POST",
        "/api/v1/units/join",
        token=scout_parent.id_token,
        body={"joinCode": join_code, "profileId": p_exist, "campaignId": camp_match["campaignId"]},
    )
    assert rejoin_same.status == 200, rejoin_same.raw
    assert rejoin_same.body["unitCampaignId"] == uc_id
    assert rejoin_same.body["profileId"] == p_exist
    assert rejoin_same.body["campaignId"] == camp_match["campaignId"]
    assert rejoin_same.body["status"] == "ACTIVE"
    assert rejoin_same.body["version"] == 3

    guard_after = ctx.table("units").get_item(
        Key={"pk": f"CAMPAIGN_JOIN#{camp_match['campaignId']}", "sk": "GUARD"},
        ConsistentRead=True,
    )["Item"]
    assert guard_after["activeUnitCampaignId"] == uc_id


def test_sole_admin_vs_co_admin_account_deletion_preflight(ctx: UnitLiveContext) -> None:
    pool_id = ctx.stack["user_pool_id"]
    throwaway = ctx.make_user()
    co_admin = ctx.make_user()

    unit = ctx.create_unit(throwaway)
    uid = unit["unitId"]

    blocked = ctx.request("DELETE", "/api/v1/account/delete", token=throwaway.id_token)
    assert blocked.status == 409, blocked.raw
    assert blocked.body["errorCode"] == "CONFLICT"
    assert blocked.body["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"
    _assert_cognito_present(ctx.cognito, pool_id, throwaway.sub)
    assert ctx.table("accounts").get_item(Key={"accountId": throwaway.account_id}).get("Item") is not None

    invite = ctx.create_unit_invite(throwaway, uid)
    redeemed = ctx.request(
        "POST", "/api/v1/units/invites/redeem", token=co_admin.id_token, body={"inviteCode": invite["inviteCode"]}
    )
    assert redeemed.status == 200, redeemed.raw

    admins_before = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/admins", token=co_admin.id_token)
    assert admins_before.status == 200 and admins_before.body["adminCount"] == 2

    deleted = ctx.request("DELETE", "/api/v1/account/delete", token=throwaway.id_token)
    assert deleted.status == 200 and deleted.body["deleted"] is True, deleted.raw
    _assert_cognito_absent(ctx.cognito, pool_id, throwaway.sub)
    assert ctx.table("accounts").get_item(Key={"accountId": throwaway.account_id}).get("Item") is None

    admins_after = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/admins", token=co_admin.id_token)
    assert admins_after.status == 200, admins_after.raw
    assert admins_after.body["adminCount"] == 1
    assert [a["accountId"] for a in admins_after.body["admins"]] == [co_admin.account_id]


def test_unit_concurrency_races_and_invite_throttle(ctx: UnitLiveContext) -> None:
    owner = ctx.make_user()
    racer_a = ctx.make_user()
    racer_b = ctx.make_user()
    throttled_user = ctx.make_user()
    bystander = ctx.make_user()

    unit = ctx.create_unit(owner)
    uid = unit["unitId"]
    race_invite = ctx.create_unit_invite(owner, uid)
    barrier = threading.Barrier(2)

    def _redeem(token: str, code: str) -> Any:
        barrier.wait()
        return ctx.request("POST", "/api/v1/units/invites/redeem", token=token, body={"inviteCode": code})

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_a = pool.submit(_redeem, racer_a.id_token, race_invite["inviteCode"])
        f_b = pool.submit(_redeem, racer_b.id_token, race_invite["inviteCode"])
        res_a, res_b = f_a.result(), f_b.result()

    assert sorted([res_a.status, res_b.status]) == [200, 404], (res_a.raw, res_b.raw)
    winner = racer_a if res_a.status == 200 else racer_b
    admins = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/admins", token=owner.id_token)
    assert admins.status == 200 and admins.body["adminCount"] == 2

    second_invite = ctx.create_unit_invite(owner, uid)
    already = ctx.request(
        "POST",
        "/api/v1/units/invites/redeem",
        token=winner.id_token,
        body={"inviteCode": second_invite["inviteCode"]},
    )
    assert already.status == 409, already.raw
    assert already.body["errorCode"] == "CONFLICT", already.raw
    assert already.body["error"]["details"]["subcode"] == "ALREADY_EXISTS", already.raw
    admins_after_second = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/admins", token=owner.id_token)
    assert admins_after_second.status == 200 and admins_after_second.body["adminCount"] == 2

    open_invites = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/invites", token=owner.id_token)
    assert open_invites.status == 200, open_invites.raw
    assert second_invite["inviteCode"] in {i["inviteCode"] for i in open_invites.body["invites"]}

    consumed = ctx.request(
        "POST",
        "/api/v1/units/invites/redeem",
        token=bystander.id_token,
        body={"inviteCode": second_invite["inviteCode"]},
    )
    assert consumed.status == 200, consumed.raw
    assert consumed.body["alreadyAdmin"] is False, consumed.raw
    admins_after_third = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/admins", token=owner.id_token)
    assert admins_after_third.status == 200 and admins_after_third.body["adminCount"] == 3

    throttle_unit = ctx.create_unit(owner)
    valid_invite = ctx.create_unit_invite(owner, throttle_unit["unitId"])
    valid_code = valid_invite["inviteCode"]
    first_ok = ctx.request(
        "POST", "/api/v1/units/invites/redeem", token=throttled_user.id_token, body={"inviteCode": valid_code}
    )
    assert first_ok.status == 200, first_ok.raw
    replay_before = ctx.request(
        "POST", "/api/v1/units/invites/redeem", token=throttled_user.id_token, body={"inviteCode": valid_code}
    )
    assert replay_before.status == 200, replay_before.raw
    assert _current_throttle_attempts(ctx, throttled_user.account_id) == 0

    for i in range(10):
        bad_code = f"INVALID0000000{i:02d}"
        bad = ctx.request(
            "POST", "/api/v1/units/invites/redeem", token=throttled_user.id_token, body={"inviteCode": bad_code}
        )
        assert bad.status == 404, f"Attempt {i + 1} returned {bad.status}: {bad.raw}"
    assert _current_throttle_attempts(ctx, throttled_user.account_id) == 10

    unused_unit = ctx.create_unit(owner)
    unused_uid = unused_unit["unitId"]
    unused_invite = ctx.create_unit_invite(owner, unused_uid)
    unused_code = unused_invite["inviteCode"]
    blocked_valid = ctx.request(
        "POST",
        "/api/v1/units/invites/redeem",
        token=throttled_user.id_token,
        body={"inviteCode": unused_code},
    )
    assert blocked_valid.status == 429, blocked_valid.raw
    assert blocked_valid.body["errorCode"] == "RATE_LIMIT_EXCEEDED", blocked_valid.raw
    assert _current_throttle_attempts(ctx, throttled_user.account_id) == 11
    assert ctx.request("GET", f"/api/v1/units/{_seg(unused_uid)}", token=throttled_user.id_token).status == 404
    admins_unused = ctx.request("GET", f"/api/v1/units/{_seg(unused_uid)}/admins", token=owner.id_token)
    assert admins_unused.status == 200 and admins_unused.body["adminCount"] == 1
    bystander_ok = ctx.request(
        "POST",
        "/api/v1/units/invites/redeem",
        token=bystander.id_token,
        body={"inviteCode": unused_code},
    )
    assert bystander_ok.status == 200, bystander_ok.raw
    assert bystander_ok.body["unitId"] == unused_uid

    replay_after = ctx.request(
        "POST", "/api/v1/units/invites/redeem", token=throttled_user.id_token, body={"inviteCode": valid_code}
    )
    assert replay_after.status == 200, replay_after.raw
    assert _current_throttle_attempts(ctx, throttled_user.account_id) == 11

    twelfth_invalid = ctx.request(
        "POST",
        "/api/v1/units/invites/redeem",
        token=throttled_user.id_token,
        body={"inviteCode": "INVALID000000010"},
    )
    assert twelfth_invalid.status == 429, twelfth_invalid.raw
    assert twelfth_invalid.body["errorCode"] == "RATE_LIMIT_EXCEEDED", twelfth_invalid.raw
    assert _current_throttle_attempts(ctx, throttled_user.account_id) == 12

    # SS-API-06: Concurrent mutual revocations must leave at least one Unit Admin grant.
    revoke_unit = ctx.create_unit(owner)
    revoke_uid = revoke_unit["unitId"]
    rev_invite = ctx.create_unit_invite(owner, revoke_uid)
    rev_redeem = ctx.request(
        "POST", "/api/v1/units/invites/redeem", token=racer_a.id_token, body={"inviteCode": rev_invite["inviteCode"]}
    )
    assert rev_redeem.status == 200, rev_redeem.raw

    rev_barrier = threading.Barrier(2)

    def _revoke(actor_token: str, target_account_id: str) -> Any:
        rev_barrier.wait()
        return ctx.request(
            "DELETE", f"/api/v1/units/{_seg(revoke_uid)}/admins/{_seg(target_account_id)}", token=actor_token
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        rf1 = pool.submit(_revoke, owner.id_token, racer_a.account_id)
        rf2 = pool.submit(_revoke, racer_a.id_token, owner.account_id)
        rr1, rr2 = rf1.result(), rf2.result()

    statuses = [rr1.status, rr2.status]
    assert statuses.count(200) == 1, (rr1.raw, rr2.raw)
    loser = rr2 if rr1.status == 200 else rr1
    assert loser.status in (404, 409), loser.raw
    if loser.status == 409:
        assert loser.body["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"

    meta = ctx.table("units").get_item(Key={"pk": revoke_uid, "sk": "METADATA"}, ConsistentRead=True)["Item"]
    assert int(meta["adminCount"]) == 1
    grants = _query_all(
        ctx.table("units"),
        KeyConditionExpression=Key("pk").eq(revoke_uid) & Key("sk").begins_with("GRANT#"),
        ConsistentRead=True,
    )
    assert len(grants) == 1


@security_contract(
    "GET /api/ui/units",
    "POST /api/ui/units",
    "POST /api/ui/units/invites/redeem",
    "GET /api/ui/units/join",
    "GET /api/ui/units/join/preview",
    "POST /api/ui/units/join",
    "GET /api/ui/units/{unitId}",
    "POST /api/ui/units/{unitId}",
    "DELETE /api/ui/units/{unitId}/admins/{accountId}",
    "POST /api/ui/units/{unitId}/invites",
    "DELETE /api/ui/units/{unitId}/invites/{inviteCode}",
    "POST /api/ui/units/{unitId}/payment-methods",
    "POST /api/ui/units/{unitId}/payment-methods/{paymentMethodId}",
    "DELETE /api/ui/units/{unitId}/payment-methods/{paymentMethodId}/qr",
    "POST /api/ui/units/{unitId}/campaigns",
    "GET /api/ui/units/{unitId}/campaigns/{unitCampaignId}",
    "POST /api/ui/units/{unitId}/campaigns/{unitCampaignId}",
    "DELETE /api/ui/units/{unitId}/campaigns/{unitCampaignId}/members/{profileId}",
)
def test_ui_units_all_htmx_routes_xss_escaping_and_invite_fallback(ctx: UnitLiveContext) -> None:
    owner = ctx.make_user()
    co_admin = ctx.make_user()
    scout_parent = ctx.make_user()
    catalog = ctx.create_catalog(owner, name="UI Unit Catalog")
    profile = ctx.create_profile(scout_parent, sellerName="UI Join Scout")
    pid = profile["profileId"]

    bad_create = _form_request(
        ctx,
        "POST",
        "/api/ui/units",
        token=owner.id_token,
        form={"unitType": "Pack", "unitNumber": "0", "city": "Denver", "state": "CO"},
    )
    assert bad_create.status == 422, bad_create.raw
    assert bad_create.headers.get("content-type") == HTML_CONTENT_TYPE, bad_create.headers
    _assert_no_store(bad_create)
    assert 'role="alert"' in bad_create.raw

    unit_num = str((int(uuid.uuid4().hex[:6], 16) % 900_000) + 500)
    unit_city = f"UiCity{uuid.uuid4().hex[:6]}"
    create_html = _form_request(
        ctx,
        "POST",
        "/api/ui/units",
        token=owner.id_token,
        form={
            "unitType": "Pack",
            "unitNumber": unit_num,
            "city": unit_city,
            "state": "CO",
            "displayName": XSS_PAYLOAD,
        },
    )
    _assert_html_ok(create_html)
    _assert_no_store(create_html)
    _assert_xss_escaped(create_html.raw)

    dup_html = _form_request(
        ctx,
        "POST",
        "/api/ui/units",
        token=owner.id_token,
        form={
            "unitType": "Pack",
            "unitNumber": unit_num,
            "city": unit_city,
            "state": "CO",
            "displayName": "Duplicate Attempt",
        },
    )
    _assert_html_ok(dup_html, status=409)
    _assert_no_store(dup_html)
    assert "A similar Unit already exists" in dup_html.raw
    assert 'name="duplicateConfirmed" value="true"' in dup_html.raw

    listed_units = ctx.request("GET", "/api/v1/units", token=owner.id_token)
    assert listed_units.status == 200 and len(listed_units.body["units"]) == 1
    uid = str(listed_units.body["units"][0]["unitId"])
    ctx.unit_ids.add(uid)

    index_html = _form_request(ctx, "GET", "/api/ui/units", token=owner.id_token)
    _assert_html_ok(index_html)
    _assert_no_store(index_html)
    _assert_xss_escaped(index_html.raw)

    detail_html = _form_request(ctx, "GET", f"/api/ui/units/{_seg(uid)}", token=owner.id_token)
    _assert_html_ok(detail_html)
    _assert_no_store(detail_html)
    _assert_xss_escaped(detail_html.raw)

    updated_html = _form_request(
        ctx,
        "POST",
        f"/api/ui/units/{_seg(uid)}",
        token=owner.id_token,
        form={"expectedVersion": "1", "displayName": XSS_PAYLOAD},
    )
    _assert_html_ok(updated_html)
    _assert_no_store(updated_html)
    _assert_xss_escaped(updated_html.raw)

    inv1_html = _form_request(
        ctx, "POST", f"/api/ui/units/{_seg(uid)}/invites", token=owner.id_token, form={"expiresInDays": "7"}
    )
    _assert_html_ok(inv1_html)
    _assert_no_store(inv1_html)
    match1 = _UNIT_INVITE_CODE_RE.search(inv1_html.raw)
    assert match1 is not None, inv1_html.raw[:500]
    code1 = match1.group(1)
    ctx.unit_invite_codes.add(code1)

    fallback = _form_request(
        ctx, "POST", "/api/ui/profiles/invites/redeem", token=co_admin.id_token, form={"inviteCode": code1}
    )
    assert fallback.status == 422, fallback.raw
    assert fallback.headers.get("x-kw-invite-not-found") == "true", fallback.headers

    redeem_html = _form_request(
        ctx, "POST", "/api/ui/units/invites/redeem", token=co_admin.id_token, form={"inviteCode": code1}
    )
    _assert_html_ok(redeem_html)
    _assert_no_store(redeem_html)
    assert "Unit Admin invite accepted" in redeem_html.raw

    inv2_html = _form_request(
        ctx, "POST", f"/api/ui/units/{_seg(uid)}/invites", token=owner.id_token, form={"expiresInDays": "5"}
    )
    _assert_html_ok(inv2_html)
    match2 = _UNIT_INVITE_CODE_RE.search(inv2_html.raw)
    assert match2 is not None, inv2_html.raw[:500]
    code2 = match2.group(1)
    ctx.unit_invite_codes.add(code2)

    del_inv_html = _form_request(
        ctx, "DELETE", f"/api/ui/units/{_seg(uid)}/invites/{_seg(code2)}", token=owner.id_token
    )
    _assert_html_ok(del_inv_html)
    _assert_no_store(del_inv_html)
    assert "Invite revoked" in del_inv_html.raw

    del_admin_html = _form_request(
        ctx, "DELETE", f"/api/ui/units/{_seg(uid)}/admins/{_seg(co_admin.account_id)}", token=owner.id_token
    )
    _assert_html_ok(del_admin_html)
    _assert_no_store(del_admin_html)
    assert "Unit Admin removed" in del_admin_html.raw

    bad_pm_html = _form_request(
        ctx, "POST", f"/api/ui/units/{_seg(uid)}/payment-methods", token=owner.id_token, form={"displayName": "Cash"}
    )
    assert bad_pm_html.status == 422, bad_pm_html.raw
    assert bad_pm_html.headers.get("content-type") == HTML_CONTENT_TYPE, bad_pm_html.headers
    _assert_no_store(bad_pm_html)
    assert 'role="alert"' in bad_pm_html.raw

    create_pm_html = _form_request(
        ctx,
        "POST",
        f"/api/ui/units/{_seg(uid)}/payment-methods",
        token=owner.id_token,
        form={"displayName": XSS_PAYLOAD},
    )
    _assert_html_ok(create_pm_html)
    _assert_no_store(create_pm_html)
    assert XSS_PAYLOAD not in create_pm_html.raw
    assert XSS_ESCAPED in create_pm_html.raw

    pms = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/payment-methods", token=owner.id_token)
    assert pms.status == 200, pms.raw
    custom_pm = next(m for m in pms.body["paymentMethods"] if not m["isBuiltIn"])
    mid = str(custom_pm["paymentMethodId"])

    update_pm_html = _form_request(
        ctx,
        "POST",
        f"/api/ui/units/{_seg(uid)}/payment-methods/{_seg(mid)}",
        token=owner.id_token,
        form={"expectedVersion": "1", "displayName": XSS_PAYLOAD, "isActive": "true"},
    )
    _assert_html_ok(update_pm_html)
    _assert_no_store(update_pm_html)
    assert XSS_PAYLOAD not in update_pm_html.raw
    assert XSS_ESCAPED in update_pm_html.raw

    real_sha = hashlib.sha256(PNG_1X1).hexdigest()
    upload_key, _ = _upload_qr_via_presigned_post(ctx, owner, uid, mid, PNG_1X1, sha256=real_sha)
    confirmed = ctx.request(
        "POST",
        f"/api/v1/units/{_seg(uid)}/payment-methods/{_seg(mid)}/qr-confirm",
        token=owner.id_token,
        body={"s3Key": upload_key, "sha256": real_sha},
    )
    assert confirmed.status == 200, confirmed.raw
    meta = ctx.table("units").get_item(Key={"pk": uid, "sk": "METADATA"}, ConsistentRead=True)["Item"]
    att_key = next(m for m in meta["paymentMethods"] if m["paymentMethodId"] == mid)["qrCodeS3Key"]
    if att_key:
        ctx.s3_keys.add(str(att_key))

    del_qr_html = _form_request(
        ctx,
        "DELETE",
        f"/api/ui/units/{_seg(uid)}/payment-methods/{_seg(mid)}/qr",
        token=owner.id_token,
    )
    _assert_html_ok(del_qr_html)
    _assert_no_store(del_qr_html)
    assert "QR code removed" in del_qr_html.raw

    create_uc_html = _form_request(
        ctx,
        "POST",
        f"/api/ui/units/{_seg(uid)}/campaigns",
        token=owner.id_token,
        form={"campaignName": "UI Fall Drive", "campaignYear": "2026", "catalogId": catalog["catalogId"]},
    )
    _assert_html_ok(create_uc_html)
    _assert_no_store(create_uc_html)
    assert "UI Fall Drive" in create_uc_html.raw

    ucs = ctx.request("GET", f"/api/v1/units/{_seg(uid)}/campaigns", token=owner.id_token)
    assert ucs.status == 200 and len(ucs.body["campaigns"]) == 1
    uc_id = str(ucs.body["campaigns"][0]["unitCampaignId"])
    join_code = str(ucs.body["campaigns"][0]["joinCode"])
    ctx.uc_ids.add(uc_id)
    ctx.join_codes.add(join_code)

    uc_detail_html = _form_request(
        ctx, "GET", f"/api/ui/units/{_seg(uid)}/campaigns/{_seg(uc_id)}", token=owner.id_token
    )
    _assert_html_ok(uc_detail_html)
    _assert_no_store(uc_detail_html)
    assert "UI Fall Drive" in uc_detail_html.raw

    uc_update_html = _form_request(
        ctx,
        "POST",
        f"/api/ui/units/{_seg(uid)}/campaigns/{_seg(uc_id)}",
        token=owner.id_token,
        form={"expectedVersion": "1", "campaignName": "UI Fall Drive v2", "isActive": "true"},
    )
    _assert_html_ok(uc_update_html)
    _assert_no_store(uc_update_html)
    assert "UI Fall Drive v2" in uc_update_html.raw

    join_page_html = _form_request(
        ctx, "GET", f"/api/ui/units/join?code={_seg(join_code)}", token=scout_parent.id_token
    )
    _assert_html_ok(join_page_html)
    _assert_no_store(join_page_html)
    assert "UI Fall Drive v2" in join_page_html.raw

    preview_html = _form_request(
        ctx, "GET", f"/api/ui/units/join/preview?joinCode={_seg(join_code)}", token=scout_parent.id_token
    )
    _assert_html_ok(preview_html)
    _assert_no_store(preview_html)
    assert "UI Join Scout" in preview_html.raw

    join_submit_html = _form_request(
        ctx,
        "POST",
        "/api/ui/units/join",
        token=scout_parent.id_token,
        form={"joinCode": join_code, "profileId": pid},
    )
    _assert_html_ok(join_submit_html)
    _assert_no_store(join_submit_html)
    assert "Joined Unit Campaign" in join_submit_html.raw

    ui_member_url = f"/api/ui/units/{_seg(uid)}/campaigns/{_seg(uc_id)}/members/{_seg(pid)}"
    ui_member_ver = _member_version(ctx, uc_id, str(pid))

    ui_missing_ver = _form_request(ctx, "DELETE", ui_member_url, token=owner.id_token, htmx=False)
    assert ui_missing_ver.status == 400, ui_missing_ver.raw

    ui_stale_ver = _form_request(
        ctx,
        "DELETE",
        ui_member_url,
        token=owner.id_token,
        form={"expectedVersion": str(ui_member_ver + 1)},
        htmx=False,
    )
    assert ui_stale_ver.status == 409, ui_stale_ver.raw

    remove_member_html = _form_request(
        ctx,
        "DELETE",
        ui_member_url,
        token=owner.id_token,
        form={"expectedVersion": str(ui_member_ver)},
    )
    _assert_html_ok(remove_member_html)
    _assert_no_store(remove_member_html)
    assert "Scout removed from roster" in remove_member_html.raw


@security_contract(
    "GET /api/ui/units/{unitId}/shell",
    "GET /api/ui/units/{unitId}/tab/{tab}",
)
def test_unit_shell_and_tab_routes_security_contract(ctx: UnitLiveContext, admin_mfa: LiveUser) -> None:
    owner = ctx.make_user()
    outsider = ctx.make_user()

    unit = ctx.create_unit(owner)
    uid = str(unit["unitId"])

    shell_path = f"/api/ui/units/{_seg(uid)}/shell"
    tab_paths = [f"/api/ui/units/{_seg(uid)}/tab/{tab}" for tab in ("settings", "access", "payments", "campaigns")]
    all_paths = [shell_path, *tab_paths]

    for path in all_paths:
        anon = ctx.request("GET", path, token=None)
        assert anon.status == 401, f"Anonymous GET {path} -> {anon.status}: {anon.raw[:300]}"

        cross = _form_request(ctx, "GET", path, token=outsider.id_token)
        assert cross.status == 404, f"Cross-tenant GET {path} -> {cross.status}: {cross.raw[:300]}"

        global_admin = _form_request(ctx, "GET", path, token=admin_mfa.id_token)
        assert global_admin.status == 404, f"Global admin without grant GET {path} -> {global_admin.status}"

        ok = _form_request(ctx, "GET", path, token=owner.id_token)
        _assert_html_ok(ok)
        _assert_no_store(ok)

    shell_ok = _form_request(ctx, "GET", shell_path, token=owner.id_token)
    assert 'id="kw-unit-detail-root"' in shell_ok.raw
    assert "hasSelectableProfiles" not in shell_ok.raw


@security_contract(
    "GET /api/v1/units/{unitId}/campaigns/{unitCampaignId}/credits",
    "GET /api/ui/units/{unitId}/campaigns/{unitCampaignId}/credits",
)
def test_unit_campaign_credits_v1_and_ui_security_contract(ctx: UnitLiveContext, admin_mfa: LiveUser) -> None:
    owner = ctx.make_user()
    other_admin = ctx.make_user()
    scout_parent = ctx.make_user()
    outsider = ctx.make_user()

    catalog = ctx.create_catalog(owner)
    unit_a = ctx.create_unit(owner)
    unit_b = ctx.create_unit(other_admin)
    uid_a = str(unit_a["unitId"])
    uid_b = str(unit_b["unitId"])
    uc_a = ctx.create_unit_campaign(owner, uid_a, str(catalog["catalogId"]))
    uc_id = str(uc_a["unitCampaignId"])

    scout_profile = ctx.create_profile(scout_parent, seller_name="Credits Scout")
    scout_pid = str(scout_profile["profileId"])
    joined = ctx.request(
        "POST",
        "/api/v1/units/join",
        token=scout_parent.id_token,
        body={"joinCode": uc_a["joinCode"], "profileId": scout_pid},
    )
    assert joined.status == 201, joined.raw
    ctx.campaign_keys.add((scout_pid, str(joined.body["campaignId"])))

    ledger = ctx.ledger_table()
    ledger.put_item(
        Item={
            "pk": uc_id,
            "sk": "EVENT#EVENT#ss-credit-live",
            "showAndSellId": "EVENT#ss-credit-live",
            "locationName": "Credits Market",
            "startAt": "2026-10-10T15:00:00Z",
        }
    )
    ledger.put_item(
        Item={
            "pk": uc_id,
            "sk": f"CREDIT_SUMMARY#{scout_pid}",
            "profileId": scout_pid,
            "campaignId": str(joined.body["campaignId"]),
            "approvedAmountCents": 2500,
            "byShowAndSellId": {
                "EVENT#ss-credit-live": {"actualMinutes": 60, "amountCents": 2500},
            },
        }
    )

    v1_url = f"/api/v1/units/{_seg(uid_a)}/campaigns/{_seg(uc_id)}/credits"
    ui_url = f"/api/ui/units/{_seg(uid_a)}/campaigns/{_seg(uc_id)}/credits"
    cross_unit_v1 = f"/api/v1/units/{_seg(uid_b)}/campaigns/{_seg(uc_id)}/credits"
    cross_unit_ui = f"/api/ui/units/{_seg(uid_b)}/campaigns/{_seg(uc_id)}/credits"

    for url in (v1_url, cross_unit_v1):
        anon = ctx.request("GET", url, token=None)
        assert anon.status == 401, anon.raw
        wrong = ctx.request("GET", url, token=owner.access_token)
        assert wrong.status == 401, wrong.raw
    for url in (cross_unit_ui,):
        anon_ui = _form_request(ctx, "GET", url, token=None)
        assert anon_ui.status == 401, anon_ui.raw

    for label, token in (
        ("cross-unit admin on unit A", other_admin.id_token),
        ("outsider", outsider.id_token),
        ("global admin without grant", admin_mfa.id_token),
    ):
        denied_v1 = ctx.request("GET", v1_url, token=token)
        assert denied_v1.status == 404, f"{label}: {denied_v1.raw}"
        assert denied_v1.body["errorCode"] == "NOT_FOUND"
        denied_ui = _form_request(ctx, "GET", ui_url, token=token)
        assert denied_ui.status == 404, f"{label}: {denied_ui.raw}"
    assert ctx.request("GET", cross_unit_v1, token=other_admin.id_token).status == 404
    assert _form_request(ctx, "GET", cross_unit_ui, token=other_admin.id_token).status == 404

    v1_ok = ctx.request("GET", v1_url, token=owner.id_token)
    assert v1_ok.status == 200, v1_ok.raw
    _assert_no_store(v1_ok)
    assert v1_ok.body["unitCampaignId"] == uc_id
    assert v1_ok.body["totalApprovedAmountCents"] == 2500
    assert len(v1_ok.body["scouts"]) == 1
    scout_entry = v1_ok.body["scouts"][0]
    assert scout_entry["profileId"] == scout_pid
    assert scout_entry["sellerName"] == "Credits Scout"
    assert scout_entry["approvedAmountCents"] == 2500
    assert scout_entry["eventCount"] == 1

    ui_ok = _form_request(ctx, "GET", ui_url, token=owner.id_token)
    _assert_html_ok(ui_ok)
    _assert_no_store(ui_ok)
    assert 'data-testid="scout-credits-panel"' in ui_ok.raw
    assert "Credits Scout" in ui_ok.raw
    assert "Credits Market" in ui_ok.raw
    assert "%23" not in ui_ok.raw
    assert "UC#" not in ui_ok.raw
    assert "style=" not in ui_ok.raw


def test_unit_one_click_join_auto_campaign_and_idempotency(ctx: UnitLiveContext, admin_mfa: LiveUser) -> None:
    owner = ctx.make_user()
    parent_a = ctx.make_user()
    parent_b = ctx.make_user()

    unit = ctx.create_unit(owner)
    uid = str(unit["unitId"])
    catalog_resp = ctx.request(
        "POST",
        "/api/v1/admin/catalogs",
        token=admin_mfa.id_token,
        body={
            "catalogName": f"OneClick Catalog {uuid.uuid4().hex[:6]}",
            "isPublic": True,
            "products": [{"productName": "Cookie Box", "priceCents": 500, "sortOrder": 0}],
        },
    )
    assert catalog_resp.status == 201, catalog_resp.raw
    catalog_id = str(catalog_resp.body["catalogId"])
    ctx.catalog_ids.add(catalog_id)
    uc = ctx.create_unit_campaign(owner, uid, catalog_id)
    uc_id = str(uc["unitCampaignId"])
    join_code = str(uc["joinCode"])

    prof_a = ctx.create_profile(parent_a, sellerName="Auto Reuse Scout")
    pid_a = str(prof_a["profileId"])
    older = ctx.create_campaign(parent_a, pid_a, catalog_id, name="Older Free Campaign")
    newer = ctx.create_campaign(parent_a, pid_a, catalog_id, name="Newer Free Campaign")
    older_cid = str(older["campaignId"])
    newer_cid = str(newer["campaignId"])
    campaigns_tbl = ctx.table("campaigns")
    campaigns_tbl.update_item(
        Key={"profileId": pid_a, "campaignId": older_cid},
        UpdateExpression="SET createdAt = :ts",
        ExpressionAttributeValues={":ts": "2026-01-01T00:00:00Z"},
    )
    campaigns_tbl.update_item(
        Key={"profileId": pid_a, "campaignId": newer_cid},
        UpdateExpression="SET createdAt = :ts",
        ExpressionAttributeValues={":ts": "2026-06-01T00:00:00Z"},
    )

    idem_a = f"join-auto-a-{uuid.uuid4().hex}"
    _track_join_idem(ctx, parent_a, uc_id, idem_a)
    reuse = ctx.request(
        "POST",
        "/api/v1/units/join",
        token=parent_a.id_token,
        body={"joinCode": join_code, "profileId": pid_a, "idempotencyKey": idem_a},
    )
    assert reuse.status == 201, reuse.raw
    assert reuse.body["campaignId"] == older_cid, reuse.raw
    assert reuse.body["campaignId"] != newer_cid
    assert reuse.body["unitCampaignId"] == uc_id
    ctx.campaign_keys.add((pid_a, older_cid))

    prof_b = ctx.create_profile(parent_b, sellerName="Auto Provision Scout")
    pid_b = str(prof_b["profileId"])
    idem_b = f"join-auto-b-{uuid.uuid4().hex}"
    _track_join_idem(ctx, parent_b, uc_id, idem_b)
    body_b = {"joinCode": join_code, "profileId": pid_b, "idempotencyKey": idem_b}

    provisioned = ctx.request("POST", "/api/v1/units/join", token=parent_b.id_token, body=body_b)
    assert provisioned.status == 201, provisioned.raw
    new_cid = str(provisioned.body["campaignId"])
    ctx.campaign_keys.add((pid_b, new_cid))
    assert new_cid.startswith("CAMPAIGN#")

    camp_row = campaigns_tbl.get_item(Key={"profileId": pid_b, "campaignId": new_cid}, ConsistentRead=True).get("Item")
    assert camp_row is not None and camp_row["catalogId"] == catalog_id and camp_row["isActive"] is True, camp_row

    prof_row = (
        ctx.table("profiles")
        .get_item(Key={"ownerAccountId": parent_b.account_id, "profileId": pid_b}, ConsistentRead=True)
        .get("Item")
    )
    assert prof_row is not None and prof_row.get("latestCampaignId") == new_cid, prof_row

    repeat_idem = f"join-auto-b2-{uuid.uuid4().hex}"
    _track_join_idem(ctx, parent_b, uc_id, repeat_idem)
    repeat = ctx.request(
        "POST",
        "/api/v1/units/join",
        token=parent_b.id_token,
        body={"joinCode": join_code, "profileId": pid_b, "idempotencyKey": repeat_idem},
    )
    assert repeat.status == 409, repeat.raw
    assert repeat.body["errorCode"] == "CONFLICT", repeat.raw
    assert repeat.body["error"]["details"]["subcode"] == "ALREADY_MEMBER", repeat.raw

    replay = ctx.request("POST", "/api/v1/units/join", token=parent_b.id_token, body=body_b)
    assert replay.status == 200, replay.raw
    assert replay.body["campaignId"] == new_cid and replay.body["unitCampaignId"] == uc_id, replay.raw


def test_unit_remove_member_blocked_by_active_show_and_sell_signup(ctx: UnitLiveContext, admin_mfa: LiveUser) -> None:
    owner = ctx.make_user()
    scout_parent = ctx.make_user()

    unit = ctx.create_unit(owner)
    uid = str(unit["unitId"])
    catalog_resp = ctx.request(
        "POST",
        "/api/v1/admin/catalogs",
        token=admin_mfa.id_token,
        body={
            "catalogName": f"Guard Catalog {uuid.uuid4().hex[:6]}",
            "isPublic": True,
            "products": [{"productName": "Cookie Box", "priceCents": 500, "sortOrder": 0}],
        },
    )
    assert catalog_resp.status == 201, catalog_resp.raw
    catalog_id = str(catalog_resp.body["catalogId"])
    product_id = str(catalog_resp.body["products"][0]["productId"])
    ctx.catalog_ids.add(catalog_id)
    uc = ctx.create_unit_campaign(owner, uid, catalog_id)
    uc_id = str(uc["unitCampaignId"])
    join_code = str(uc["joinCode"])

    profile = ctx.create_profile(scout_parent, sellerName="Booth Shift Scout")
    pid = str(profile["profileId"])
    joined = ctx.request(
        "POST",
        "/api/v1/units/join",
        token=scout_parent.id_token,
        body={"joinCode": join_code, "profileId": pid},
    )
    assert joined.status == 201, joined.raw
    ctx.campaign_keys.add((pid, str(joined.body["campaignId"])))

    start_at = (datetime.now(UTC) + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end_at = (datetime.now(UTC) + timedelta(hours=28)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ev_resp = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/unit-campaigns/{_seg(uc_id)}",
        token=owner.id_token,
        body={
            "locationName": "Guard Booth",
            "startAt": start_at,
            "endAt": end_at,
            "productIds": [product_id],
            "splitMethod": "EQUAL",
            "weOweEnabled": False,
            "slots": [{"label": "Shift 1", "startAt": start_at, "endAt": end_at, "capacity": 3}],
        },
    )
    assert ev_resp.status == 201, ev_resp.raw
    event = ev_resp.body["event"]
    eid = str(event["showAndSellId"])
    slot_id = str(event["slots"][0]["slotId"])

    signup = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(eid)}/slots/{_seg(slot_id)}/signups",
        token=scout_parent.id_token,
        body={"profileId": pid},
    )
    assert signup.status == 201, signup.raw

    ledger = ctx.ledger_table()
    commit_rows = _query_all(ledger, KeyConditionExpression=Key("pk").eq(f"SCOUT_COMMIT#{pid}"))
    assert commit_rows, "Expected SCOUT_COMMIT rows for active signup"
    for row in commit_rows:
        ctx.ledger_keys.add((str(row["pk"]), str(row["sk"])))
    ctx.ledger_keys.add((f"EVENT_LOOKUP#{eid}", "POINTER"))

    member_ver = _member_version(ctx, uc_id, pid)
    remove_path = f"/api/v1/units/{_seg(uid)}/campaigns/{_seg(uc_id)}/members/{_seg(pid)}"
    blocked = ctx.request("DELETE", remove_path, token=owner.id_token, body={"expectedVersion": member_ver})
    assert blocked.status == 409, blocked.raw
    assert blocked.body["errorCode"] == "CONFLICT", blocked.raw
    assert blocked.body["error"]["details"]["subcode"] == "ACTIVE_SHOW_AND_SELL_SIGNUPS", blocked.raw
    assert _member_version(ctx, uc_id, pid) == member_ver

    cancel = ctx.request(
        "DELETE",
        f"/api/v1/show-and-sells/{_seg(eid)}/slots/{_seg(slot_id)}/signups/{_seg(pid)}",
        token=scout_parent.id_token,
    )
    assert cancel.status == 200, cancel.raw

    removed = ctx.request("DELETE", remove_path, token=owner.id_token, body={"expectedVersion": member_ver})
    assert removed.status == 200, removed.raw
    assert removed.body["status"] == "REMOVED"
