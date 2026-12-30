# cspell:ignore collab creds gmtime hdrs newurl vcid
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

import boto3
import pytest
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from src.utils.cognito_filters import cognito_user_filter

REPO_ROOT = Path(__file__).resolve().parents[2]
FLOCI_ENV_DIR = REPO_ROOT / "tofu" / "application" / "environments" / "floci"
FLOCI_ENDPOINT = "http://localhost:4566"
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _live_aws_base_url() -> str | None:
    raw = os.environ.get("TEST_API_ENDPOINT", "").strip()
    if not raw:
        return None
    host = (urlparse(raw).hostname or "").lower()
    if host in LOOPBACK_HOSTS:
        return None
    return raw.removesuffix("/api").rstrip("/")


EXPORTS_BUCKET = (os.environ.get("EXPORTS_BUCKET") if _live_aws_base_url() else None) or "kernelworx-exports-ue1-floci"
AWS_CREDS = {"aws_access_key_id": "test", "aws_secret_access_key": "test", "region_name": "us-east-1"}
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SHELL_CACHE_CONTROL = "no-store"
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
TABLES = {
    "accounts": "kernelworx-accounts-ue1-floci",
    "campaigns": "kernelworx-campaigns-ue1-floci",
    "catalogs": "kernelworx-catalogs-ue1-floci",
    "invites": "kernelworx-invites-ue1-floci",
    "orders": "kernelworx-orders-ue1-floci",
    "profiles": "kernelworx-profiles-ue1-floci",
    "public-order-throttles": "kernelworx-public-order-throttles-ue1-floci",
    "shares": "kernelworx-shares-ue1-floci",
    "unit-campaign-ledger": "kernelworx-unit-campaign-ledger-ue1-floci",
    "units": "kernelworx-units-ue1-floci",
}


def security_contract(*routes: str) -> Any:
    def decorator(func: Any) -> Any:
        existing = tuple(getattr(func, "_security_contracts", ()))
        setattr(func, "_security_contracts", existing + routes)
        return func

    return decorator


@dataclass
class ApiResult:
    status: int
    headers: dict[str, str]
    body: Any
    raw: str


@dataclass
class LiveUser:
    username: str
    sub: str
    email: str
    password: str
    id_token: str
    access_token: str

    @property
    def account_id(self) -> str:
        return f"ACCOUNT#{self.sub}"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_OPENER = build_opener(_NoRedirect)


def _seg(value: str) -> str:
    return quote(value, safe="")


def _decode_jwt_payload(token: str) -> dict[str, Any]:
    parts = token.split(".")
    assert len(parts) == 3
    padded = parts[1] + "=" * (-len(parts[1]) % 4)
    decoded: dict[str, Any] = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    return decoded


def _totp_code(secret_b32: str) -> str:
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    counter = int(time.time()) // 30
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def _multipart_post_body(fields: dict[str, str], content: bytes, filename: str = "qr.png") -> tuple[bytes, str]:
    boundary = f"----KWBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode("utf-8")
        )
    chunks.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: image/png\r\n\r\n".encode("utf-8")
        + content
        + b"\r\n"
    )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _raw_http(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = 30.0,
) -> ApiResult:
    req = Request(url, data=data, headers=headers or {}, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            status = resp.status
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
    except HTTPError as exc:
        raw = exc.read().decode("utf-8")
        status = exc.code
        hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
    try:
        body = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        body = None
    return ApiResult(status=status, headers=hdrs, body=body, raw=raw)


def _tofu_outputs() -> dict[str, Any]:
    proc = subprocess.run(
        ["tofu", f"-chdir={FLOCI_ENV_DIR}", "output", "-json"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0:
        return {}
    raw = json.loads(proc.stdout)
    return {key: entry.get("value") for key, entry in raw.items() if isinstance(entry, dict)}


def _query_all(table: Any, **kwargs: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            return items
        kwargs["ExclusiveStartKey"] = last_key


def _eventually(fetch: Callable[[], Any], predicate: Callable[[Any], bool], timeout: float = 8.0) -> Any:
    deadline = time.monotonic() + timeout
    last = fetch()
    while not predicate(last) and time.monotonic() < deadline:
        time.sleep(0.25)
        last = fetch()
    return last


def _assert_cognito_absent(cognito: Any, pool_id: str, sub: str) -> None:
    found = cognito.list_users(UserPoolId=pool_id, Filter=cognito_user_filter("sub", sub), Limit=1).get("Users", [])
    assert found == [], f"Cognito user {sub} still present: {found}"


def _assert_cognito_present(cognito: Any, pool_id: str, sub: str) -> None:
    found = cognito.list_users(UserPoolId=pool_id, Filter=cognito_user_filter("sub", sub), Limit=1).get("Users", [])
    assert len(found) == 1, f"Cognito user {sub} expected to exist, got {found}"


class LiveContext:
    def __init__(self, stack: dict[str, str], clients: dict[str, Any]) -> None:
        self.stack = stack
        self.table_names: dict[str, str] = dict(stack.get("table_names") or TABLES)
        self.exports_bucket = stack.get("exports_bucket") or EXPORTS_BUCKET
        self.clients = clients
        self.cognito = clients["cognito"]
        self.ddb = clients["ddb"]
        self.s3 = clients["s3"]
        self.users: list[LiveUser] = []
        self.user_identities: list[tuple[str, str, str]] = []
        self.profile_ids: set[str] = set()
        self.campaign_keys: set[tuple[str, str]] = set()
        self.catalog_ids: set[str] = set()
        self.invite_codes: set[str] = set()
        self.s3_keys: set[str] = set()
        self.unit_keys: set[tuple[str, str]] = set()
        self.throttle_tokens: set[str] = set()

    def table(self, name: str) -> Any:
        return self.ddb.Table(self.table_names[name])

    def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        body: Any = None,
        csrf: bool = True,
        extra_headers: dict[str, str] | None = None,
    ) -> ApiResult:
        url = path if path.startswith("http://") or path.startswith("https://") else f"{self.stack['base_url']}{path}"
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if csrf and method in MUTATING_METHODS:
            headers["X-Requested-With"] = "fetch"
        data: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        if extra_headers:
            headers.update(extra_headers)
        return _raw_http(method, url, headers=headers, data=data)

    def make_user(
        self,
        *,
        groups: tuple[str, ...] = (),
        with_account: bool = True,
        totp: bool = False,
    ) -> LiveUser:
        email = f"kw-p1-{uuid.uuid4().hex[:12]}@example.com"
        password = f"FlociProbe1!{uuid.uuid4().hex}aA"
        pool_id = self.stack["user_pool_id"]
        client_id = self.stack["client_id"]
        created = self.cognito.admin_create_user(
            UserPoolId=pool_id,
            Username=email,
            UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}],
            MessageAction="SUPPRESS",
        )
        username = str(created["User"]["Username"])
        sub = next(attr["Value"] for attr in created["User"]["Attributes"] if attr["Name"] == "sub")
        self.user_identities.append((username, sub, email))
        self.cognito.admin_set_user_password(UserPoolId=pool_id, Username=username, Password=password, Permanent=True)
        for group in groups:
            self.cognito.admin_add_user_to_group(UserPoolId=pool_id, Username=username, GroupName=group)
        auth = self._password_auth(client_id, email, password)
        if totp:
            auth = self._enroll_totp_and_auth(pool_id, client_id, username, email, password, auth["AccessToken"])
        user = LiveUser(
            username=username,
            sub=sub,
            email=email,
            password=password,
            id_token=auth["IdToken"],
            access_token=auth["AccessToken"],
        )
        self.users.append(user)
        claims = _decode_jwt_payload(user.id_token)
        assert claims.get("mfa") is bool(totp), claims
        if "ADMIN" in groups:
            assert "ADMIN" in claims.get("cognito:groups", []), claims
        if with_account:
            me = self.request("GET", "/api/v1/account/me", token=user.id_token)
            assert me.status == 200, me.raw
        return user

    def _password_auth(self, client_id: str, username: str, password: str) -> dict[str, Any]:
        result = self.cognito.admin_initiate_auth(
            UserPoolId=self.stack["user_pool_id"],
            ClientId=client_id,
            AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": username, "PASSWORD": password},
        )
        return dict(result["AuthenticationResult"])

    def _enroll_totp_and_auth(
        self,
        pool_id: str,
        client_id: str,
        username: str,
        email: str,
        password: str,
        access_token: str,
    ) -> dict[str, Any]:
        secret = self.cognito.associate_software_token(AccessToken=access_token)["SecretCode"]
        verified = False
        for _ in range(3):
            result = self.cognito.verify_software_token(AccessToken=access_token, UserCode=_totp_code(secret))
            if result.get("Status") == "SUCCESS":
                verified = True
                break
            time.sleep(1.1)
        assert verified, "TOTP verification failed on Floci"
        self.cognito.admin_set_user_mfa_preference(
            UserPoolId=pool_id,
            Username=username,
            SoftwareTokenMfaSettings={"Enabled": True, "PreferredMfa": True},
        )
        last_error: Exception | None = None
        for _ in range(3):
            challenge = self.cognito.admin_initiate_auth(
                UserPoolId=pool_id,
                ClientId=client_id,
                AuthFlow="ADMIN_USER_PASSWORD_AUTH",
                AuthParameters={"USERNAME": email, "PASSWORD": password},
            )
            if challenge.get("ChallengeName") != "SOFTWARE_TOKEN_MFA":
                raise AssertionError(f"Expected SOFTWARE_TOKEN_MFA challenge, got {challenge}")
            try:
                result = self.cognito.respond_to_auth_challenge(
                    ClientId=client_id,
                    ChallengeName="SOFTWARE_TOKEN_MFA",
                    Session=challenge["Session"],
                    ChallengeResponses={"USERNAME": email, "SOFTWARE_TOKEN_MFA_CODE": _totp_code(secret)},
                )
                return dict(result["AuthenticationResult"])
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code")
                if code not in ("CodeMismatchException", "ExpiredCodeException"):
                    raise
                last_error = exc
                time.sleep(1.1)
        raise AssertionError(f"SOFTWARE_TOKEN_MFA challenge failed after retries: {last_error}")

    def create_profile(self, user: LiveUser, seller_name: str | None = None, **extra: Any) -> dict[str, Any]:
        payload = {"sellerName": seller_name or f"Seller {uuid.uuid4().hex[:6]}", **extra}
        resp = self.request("POST", "/api/v1/profiles", token=user.id_token, body=payload)
        assert resp.status == 201, resp.raw
        self.profile_ids.add(resp.body["profileId"])
        return dict(resp.body)

    def create_catalog(
        self,
        user: LiveUser,
        products: list[dict[str, Any]] | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        payload = {
            "catalogName": name or f"Catalog {uuid.uuid4().hex[:6]}",
            "products": products or [{"productName": "Cookie Box", "priceCents": 500}],
        }
        resp = self.request("POST", "/api/v1/catalogs", token=user.id_token, body=payload)
        assert resp.status == 201, resp.raw
        self.catalog_ids.add(resp.body["catalogId"])
        return dict(resp.body)

    def create_campaign(
        self,
        user: LiveUser,
        profile_id: str,
        catalog_id: str,
        name: str | None = None,
    ) -> dict[str, Any]:
        payload = {
            "profileId": profile_id,
            "catalogId": catalog_id,
            "campaignName": name or f"Campaign {uuid.uuid4().hex[:6]}",
            "campaignYear": 2026,
        }
        resp = self.request("POST", "/api/v1/campaigns", token=user.id_token, body=payload)
        assert resp.status == 201, resp.raw
        self.campaign_keys.add((profile_id, resp.body["campaignId"]))
        return dict(resp.body)

    def share_profile(
        self,
        owner: LiveUser,
        profile_id: str,
        target_email: str,
        permissions: list[str],
    ) -> dict[str, Any]:
        path = f"/api/v1/profiles/{_seg(profile_id)}/shares"
        payload = {"targetAccountEmail": target_email, "permissions": permissions}

        def _do() -> ApiResult:
            return self.request("POST", path, token=owner.id_token, body=payload)

        resp = _eventually(_do, lambda r: not (r.status == 404 and "Target account not found" in r.raw), timeout=8.0)
        assert resp.status == 201, resp.raw
        return dict(resp.body)

    def enable_public_orders(
        self,
        owner: LiveUser,
        campaign_id: str,
        methods: list[str] | None = None,
    ) -> str:
        payload = {
            "enabled": True,
            "allowedPaymentMethods": methods or ["Cash"],
            "acknowledgementsAccepted": True,
        }
        resp = self.request(
            "PUT", f"/api/v1/campaigns/{_seg(campaign_id)}/public-settings", token=owner.id_token, body=payload
        )
        assert resp.status == 200, resp.raw
        token = str(resp.body["shareToken"])
        assert token
        self.throttle_tokens.add(token)
        return token

    def seed_sole_admin_unit(self, user: LiveUser) -> str:
        pk = f"UNIT#{uuid.uuid4()}"
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        metadata_key = (pk, "METADATA")
        grant_key = (pk, f"GRANT#{user.account_id}")
        units = self.table("units")
        units.put_item(Item={"pk": pk, "sk": "METADATA", "adminCount": 1, "unitId": pk})
        units.put_item(
            Item={
                "pk": pk,
                "sk": grant_key[1],
                "accountId": user.account_id,
                "unitId": pk,
                "role": "ADMIN",
                "createdAt": now,
            }
        )
        self.unit_keys.add(metadata_key)
        self.unit_keys.add(grant_key)
        return pk

    def remove_unit_rows(self, pk: str) -> None:
        units = self.table("units")
        for key in [k for k in self.unit_keys if k[0] == pk]:
            units.delete_item(Key={"pk": key[0], "sk": key[1]})
            self.unit_keys.discard(key)

    def cleanup(self) -> None:
        self._swallow(lambda: self._cleanup_units_and_throttles())
        self._swallow(self._cleanup_profiles_and_related)
        self._swallow(self._cleanup_catalogs_and_accounts)
        self._swallow(self._cleanup_s3)
        self._swallow(self._cleanup_cognito)

    def _swallow(self, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:
            pass

    def _cleanup_units_and_throttles(self) -> None:
        units = self.table("units")
        for pk, sk in list(self.unit_keys):
            self._swallow(lambda pk=pk, sk=sk: units.delete_item(Key={"pk": pk, "sk": sk}))
        throttles = self.table("public-order-throttles")
        now_window = (int(time.time()) // 60) * 60
        for token in self.throttle_tokens:
            digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
            for offset in (-120, -60, 0, 60, 120):
                key = f"{digest}#{now_window + offset}"
                self._swallow(lambda key=key: throttles.delete_item(Key={"key": key}))

    def _cleanup_profiles_and_related(self) -> None:
        profiles = self.table("profiles")
        campaigns = self.table("campaigns")
        orders = self.table("orders")
        shares = self.table("shares")
        invites = self.table("invites")

        candidate_profile_ids = set(self.profile_ids)
        for _, sub, _ in self.user_identities:
            owned = _query_all(profiles, KeyConditionExpression=Key("ownerAccountId").eq(f"ACCOUNT#{sub}"))
            for row in owned:
                if row.get("profileId"):
                    candidate_profile_ids.add(str(row["profileId"]))

        for pid in candidate_profile_ids:
            for row in self._swallow_result(
                lambda pid=pid: _query_all(
                    profiles, IndexName="profileId-index", KeyConditionExpression=Key("profileId").eq(pid)
                )
            ):
                self._swallow(
                    lambda row=row: profiles.delete_item(
                        Key={"ownerAccountId": row["ownerAccountId"], "profileId": row["profileId"]}
                    )
                )
            camp_rows = self._swallow_result(
                lambda pid=pid: _query_all(campaigns, KeyConditionExpression=Key("profileId").eq(pid))
            )
            for camp in camp_rows:
                cid = camp.get("campaignId")
                if cid:
                    self.campaign_keys.add((str(pid), str(cid)))
            for share in self._swallow_result(
                lambda pid=pid: _query_all(shares, KeyConditionExpression=Key("profileId").eq(pid))
            ):
                self._swallow(
                    lambda s=share: shares.delete_item(
                        Key={"profileId": s["profileId"], "targetAccountId": s["targetAccountId"]}
                    )
                )
            for invite in self._swallow_result(
                lambda pid=pid: _query_all(
                    invites, IndexName="profileId-index", KeyConditionExpression=Key("profileId").eq(pid)
                )
            ):
                if invite.get("inviteCode"):
                    self.invite_codes.add(str(invite["inviteCode"]))

        for _, sub, _ in self.user_identities:
            acct_id = f"ACCOUNT#{sub}"
            inbound = self._swallow_result(
                lambda a=acct_id: _query_all(
                    shares, IndexName="targetAccountId-index", KeyConditionExpression=Key("targetAccountId").eq(a)
                )
            )
            for s in inbound:
                self._swallow(
                    lambda s=s: shares.delete_item(
                        Key={"profileId": s["profileId"], "targetAccountId": s["targetAccountId"]}
                    )
                )

        for invite_code in list(self.invite_codes):
            self._swallow(lambda c=invite_code: invites.delete_item(Key={"inviteCode": c}))

        extra_campaigns = {(pid, cid) for pid, cid in self.campaign_keys}
        for pid in candidate_profile_ids:
            for camp in self._swallow_result(
                lambda pid=pid: _query_all(campaigns, KeyConditionExpression=Key("profileId").eq(pid))
            ):
                if camp.get("campaignId"):
                    extra_campaigns.add((pid, str(camp["campaignId"])))
        for pid, cid in extra_campaigns:
            for order in self._swallow_result(
                lambda cid=cid: _query_all(orders, KeyConditionExpression=Key("campaignId").eq(cid))
            ):
                self._swallow(
                    lambda o=order, cid=cid: orders.delete_item(Key={"campaignId": cid, "orderId": o["orderId"]})
                )
            self._swallow(lambda pid=pid, cid=cid: campaigns.delete_item(Key={"profileId": pid, "campaignId": cid}))

    def _cleanup_catalogs_and_accounts(self) -> None:
        catalogs = self.table("catalogs")
        accounts = self.table("accounts")
        cat_ids = set(self.catalog_ids)
        for _, sub, _ in self.user_identities:
            acct_id = f"ACCOUNT#{sub}"
            rows = self._swallow_result(
                lambda a=acct_id: _query_all(
                    catalogs, IndexName="ownerAccountId-index", KeyConditionExpression=Key("ownerAccountId").eq(a)
                )
            )
            for row in rows:
                if row.get("catalogId"):
                    cat_ids.add(str(row["catalogId"]))
        for cid in cat_ids:
            self._swallow(lambda cid=cid: catalogs.delete_item(Key={"catalogId": cid}))
        for _, sub, _ in self.user_identities:
            self._swallow(lambda s=sub: accounts.delete_item(Key={"accountId": f"ACCOUNT#{s}"}))

    def _cleanup_s3(self) -> None:
        for key in list(self.s3_keys):
            self._swallow(lambda key=key: self.s3.delete_object(Bucket=self.exports_bucket, Key=key))
        for _, sub, _ in self.user_identities:
            prefix = f"payment-qr-codes/{sub}/"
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

    def _cleanup_cognito(self) -> None:
        pool_id = self.stack["user_pool_id"]
        for username, _, _ in self.user_identities:
            self._swallow(lambda u=username: self.cognito.admin_delete_user(UserPoolId=pool_id, Username=u))

    def _swallow_result(self, fn: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
        try:
            return fn()
        except Exception:
            return []


def _resolve_live_table_names() -> dict[str, str]:
    accounts_name = os.environ.get("ACCOUNTS_TABLE_NAME", "").strip()
    names: dict[str, str] = {}
    for key in TABLES:
        env_key = f"{key.upper().replace('-', '_')}_TABLE_NAME"
        explicit = os.environ.get(env_key, "").strip()
        if explicit:
            names[key] = explicit
        elif accounts_name and "-accounts-" in accounts_name:
            names[key] = accounts_name.replace("-accounts-", f"-{key}-", 1)
        else:
            names[key] = TABLES[key]
    return names


@pytest.fixture(scope="module")
def floci_stack() -> dict[str, Any]:
    live_base = _live_aws_base_url()
    if live_base is not None:
        pool_id = os.environ.get("TEST_USER_POOL_ID")
        client_id = os.environ.get("TEST_USER_POOL_CLIENT_ID")
        if not pool_id or not client_id:
            pytest.fail(
                "TEST_USER_POOL_ID and TEST_USER_POOL_CLIENT_ID are required for non-loopback TEST_API_ENDPOINT"
            )
        exports_bucket = os.environ.get("EXPORTS_BUCKET", "").strip() or EXPORTS_BUCKET
        return {
            "api_id": "",
            "user_pool_id": pool_id,
            "client_id": client_id,
            "base_url": live_base,
            "region": os.environ.get("TEST_REGION", "us-east-1"),
            "exports_bucket": exports_bucket,
            "table_names": _resolve_live_table_names(),
        }
    outputs = _tofu_outputs()
    api_id = os.environ.get("FLOCI_REST_API_ID") or outputs.get("rest_api_id")
    pool_id = os.environ.get("FLOCI_COGNITO_USER_POOL_ID") or outputs.get("cognito_user_pool_id")
    client_id = os.environ.get("FLOCI_COGNITO_CLIENT_ID") or outputs.get("cognito_client_id")
    if not api_id or not pool_id or not client_id:
        pytest.fail("Floci stack outputs missing; set FLOCI_* env vars or apply floci environment")
    return {
        "api_id": str(api_id),
        "user_pool_id": str(pool_id),
        "client_id": str(client_id),
        "base_url": f"{FLOCI_ENDPOINT}/restapis/{api_id}/v1/_user_request_",
        "region": "us-east-1",
        "exports_bucket": EXPORTS_BUCKET,
        "table_names": dict(TABLES),
    }


@pytest.fixture(scope="module")
def clients(floci_stack: dict[str, Any]) -> dict[str, Any]:
    if _live_aws_base_url() is not None:
        region = floci_stack.get("region", os.environ.get("TEST_REGION", "us-east-1"))
        cognito = boto3.client("cognito-idp", region_name=region)
        try:
            cognito.create_group(UserPoolId=floci_stack["user_pool_id"], GroupName="ADMIN")
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if "Exists" not in code:
                raise
        return {
            "cognito": cognito,
            "ddb": boto3.resource("dynamodb", region_name=region),
            "s3": boto3.client("s3", region_name=region),
        }
    cognito = boto3.client("cognito-idp", endpoint_url=FLOCI_ENDPOINT, **AWS_CREDS)
    try:
        cognito.create_group(UserPoolId=floci_stack["user_pool_id"], GroupName="ADMIN")
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if "Exists" not in code:
            raise
    return {
        "cognito": cognito,
        "ddb": boto3.resource("dynamodb", endpoint_url=FLOCI_ENDPOINT, **AWS_CREDS),
        "s3": boto3.client("s3", endpoint_url=FLOCI_ENDPOINT, **AWS_CREDS),
    }


@pytest.fixture
def ctx(floci_stack: dict[str, str], clients: dict[str, Any]) -> Iterator[LiveContext]:
    context = LiveContext(floci_stack, clients)
    try:
        yield context
    finally:
        context.cleanup()


@pytest.fixture(scope="module")
def admin_mfa(floci_stack: dict[str, str], clients: dict[str, Any]) -> Iterator[LiveUser]:
    admin_ctx = LiveContext(floci_stack, clients)
    user: LiveUser | None = None
    try:
        user = admin_ctx.make_user(groups=("ADMIN",), with_account=True, totp=True)
        yield user
    finally:
        admin_ctx.cleanup()


@security_contract(
    "GET /api/v1/account/me",
    "GET /api/ui/account/me",
    "GET /api/ui/account/shell",
    "PATCH /api/v1/account/profile",
    "PATCH /api/v1/account/preferences",
)
def test_account_me_shell_profile_and_preferences(ctx: LiveContext) -> None:
    user = ctx.make_user(with_account=False)

    me_v1 = ctx.request("GET", "/api/v1/account/me", token=user.id_token)
    assert me_v1.status == 200, me_v1.raw
    assert me_v1.body["accountId"] == user.account_id
    assert me_v1.body["email"] == user.email
    assert me_v1.headers.get("cache-control") == "no-store"

    me_ui = ctx.request("GET", "/api/ui/account/me", token=user.id_token)
    assert me_ui.status == 200, me_ui.raw
    assert me_ui.body["accountId"] == user.account_id

    updates = {
        "givenName": "Ada",
        "familyName": "Lovelace",
        "city": "Denver",
        "state": "CO",
        "unitType": "Pack",
        "unitNumber": 3149,
    }
    patched = ctx.request("PATCH", "/api/v1/account/profile", token=user.id_token, body=updates)
    assert patched.status == 200, patched.raw
    for key, value in updates.items():
        assert patched.body[key] == value

    shell = ctx.request("GET", "/api/ui/account/shell", token=user.id_token)
    assert shell.status == 200, shell.raw
    assert shell.headers.get("cache-control") == SHELL_CACHE_CONTROL
    assert shell.body["accountId"] == user.account_id
    assert shell.body["email"] == user.email
    assert shell.body["displayName"] == "Ada Lovelace"
    assert shell.body["isAdmin"] is False
    assert shell.body["hasMfa"] is False
    assert shell.body["ownedProfileCount"] == 0
    assert shell.body["sharedProfileCount"] == 0

    prefs = ctx.request(
        "PATCH", "/api/v1/account/preferences", token=user.id_token, body={"theme": "dark", "rowsPerPage": 25}
    )
    assert prefs.status == 200, prefs.raw
    assert prefs.body["preferences"]["theme"] == "dark"
    assert prefs.body["preferences"]["rowsPerPage"] == 25

    after = ctx.request("GET", "/api/v1/account/me", token=user.id_token)
    assert after.status == 200
    assert after.body["givenName"] == "Ada"
    assert after.body["preferences"]["theme"] == "dark"


@security_contract(
    "GET /api/v1/payments/methods",
    "GET /api/v1/payments/profiles/{profileId}/methods",
    "POST /api/v1/payments/methods",
    "PATCH /api/v1/payments/methods/{name}",
    "DELETE /api/v1/payments/methods/{name}",
    "POST /api/v1/payments/methods/{name}/qr-upload",
    "POST /api/v1/payments/methods/{name}/qr-confirm",
    "DELETE /api/v1/payments/methods/{name}/qr",
)
def test_payments_crud_and_qr_presigned_post_access(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    writer = ctx.make_user()
    reader = ctx.make_user()
    outsider = ctx.make_user()

    profile = ctx.create_profile(owner)
    pid = profile["profileId"]
    ctx.share_profile(owner, pid, writer.email, ["WRITE"])
    ctx.share_profile(owner, pid, reader.email, ["READ"])

    base_name = f"Venmo{uuid.uuid4().hex[:8]}"
    created = ctx.request("POST", "/api/v1/payments/methods", token=owner.id_token, body={"name": base_name})
    assert created.status == 201, created.raw
    assert created.body == {"name": base_name, "qrCodeUrl": None}

    listed = ctx.request("GET", "/api/v1/payments/methods", token=owner.id_token)
    assert listed.status == 200, listed.raw
    names = {item["name"] for item in listed.body}
    assert {base_name, "Cash", "Check"}.issubset(names)

    new_name = f"{base_name}Q"
    renamed = ctx.request(
        "PATCH", f"/api/v1/payments/methods/{_seg(base_name)}", token=owner.id_token, body={"newName": new_name}
    )
    assert renamed.status == 200, renamed.raw
    assert renamed.body["name"] == new_name

    qr_upload = ctx.request(
        "POST", f"/api/v1/payments/methods/{_seg(new_name)}/qr-upload", token=owner.id_token, body={}
    )
    assert qr_upload.status == 200, qr_upload.raw
    upload_url = qr_upload.body["uploadUrl"]
    fields = qr_upload.body["fields"]
    s3_key = qr_upload.body["s3Key"]
    assert s3_key.startswith(f"payment-qr-codes/{owner.sub}/")
    ctx.s3_keys.add(s3_key)

    multipart_data, content_type = _multipart_post_body(fields, PNG_1X1)
    s3_post = _raw_http("POST", upload_url, headers={"Content-Type": content_type}, data=multipart_data)
    assert s3_post.status in (200, 201, 204), f"S3 presigned POST failed: {s3_post.status} {s3_post.raw[:500]}"

    wrong_owner_key = f"payment-qr-codes/{outsider.sub}/{uuid.uuid4().hex}.png"
    bad_confirm = ctx.request(
        "POST",
        f"/api/v1/payments/methods/{_seg(new_name)}/qr-confirm",
        token=owner.id_token,
        body={"s3Key": wrong_owner_key},
    )
    assert bad_confirm.status == 403, bad_confirm.raw
    assert bad_confirm.body["errorCode"] == "FORBIDDEN"

    missing_own_key = f"payment-qr-codes/{owner.sub}/{uuid.uuid4().hex}.png"
    missing_confirm = ctx.request(
        "POST",
        f"/api/v1/payments/methods/{_seg(new_name)}/qr-confirm",
        token=owner.id_token,
        body={"s3Key": missing_own_key},
    )
    assert missing_confirm.status == 404, missing_confirm.raw

    confirmed = ctx.request(
        "POST", f"/api/v1/payments/methods/{_seg(new_name)}/qr-confirm", token=owner.id_token, body={"s3Key": s3_key}
    )
    assert confirmed.status == 200, confirmed.raw
    assert confirmed.body["name"] == new_name
    assert confirmed.body["qrCodeUrl"]

    def _method_entry(token: str) -> dict[str, Any] | None:
        resp = ctx.request("GET", f"/api/v1/payments/profiles/{_seg(pid)}/methods", token=token)
        assert resp.status == 200, resp.raw
        return next((m for m in resp.body if m["name"] == new_name), None)

    owner_entry = _method_entry(owner.id_token)
    assert owner_entry is not None and owner_entry["qrCodeUrl"]
    writer_entry = _method_entry(writer.id_token)
    assert writer_entry is not None and writer_entry["qrCodeUrl"]
    reader_entry = _method_entry(reader.id_token)
    assert reader_entry is not None and reader_entry["qrCodeUrl"] is None

    outsider_view = ctx.request("GET", f"/api/v1/payments/profiles/{_seg(pid)}/methods", token=outsider.id_token)
    assert outsider_view.status == 404, outsider_view.raw

    del_qr = ctx.request("DELETE", f"/api/v1/payments/methods/{_seg(new_name)}/qr", token=owner.id_token)
    assert del_qr.status == 200, del_qr.raw
    assert del_qr.body["deleted"] is True
    after_qr_del = _method_entry(owner.id_token)
    assert after_qr_del is not None and after_qr_del["qrCodeUrl"] is None

    throwaway = ctx.request("POST", "/api/v1/payments/methods", token=owner.id_token, body={"name": "ZelleProbe"})
    assert throwaway.status == 201, throwaway.raw
    removed = ctx.request("DELETE", f"/api/v1/payments/methods/{_seg('ZelleProbe')}", token=owner.id_token)
    assert removed.status == 200, removed.raw
    assert removed.body["deleted"] is True
    after_methods = ctx.request("GET", "/api/v1/payments/methods", token=owner.id_token)
    assert new_name in {m["name"] for m in after_methods.body}
    assert "ZelleProbe" not in {m["name"] for m in after_methods.body}


@security_contract(
    "GET /api/v1/profiles",
    "GET /api/v1/profiles/shared",
    "POST /api/v1/profiles",
    "GET /api/v1/profiles/{profileId}",
    "PATCH /api/v1/profiles/{profileId}",
    "DELETE /api/v1/profiles/{profileId}",
    "GET /api/v1/profiles/{profileId}/shares",
    "POST /api/v1/profiles/{profileId}/shares",
    "DELETE /api/v1/profiles/{profileId}/shares/{targetAccountId}",
)
def test_profile_crud_and_share_permissions(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    collab = ctx.make_user()
    outsider = ctx.make_user()

    profile = ctx.create_profile(owner, sellerName="Original Scout", unitType="Troop", unitNumber=42)
    pid = profile["profileId"]
    assert pid.startswith("PROFILE#")

    mine = ctx.request("GET", "/api/v1/profiles", token=owner.id_token)
    assert mine.status == 200, mine.raw
    assert pid in {p["profileId"] for p in mine.body["profiles"]}

    got = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}", token=owner.id_token)
    assert got.status == 200, got.raw
    assert got.body["isOwner"] is True
    assert got.body["sellerName"] == "Original Scout"

    updated = ctx.request(
        "PATCH", f"/api/v1/profiles/{_seg(pid)}", token=owner.id_token, body={"sellerName": "Renamed Scout"}
    )
    assert updated.status == 200, updated.raw
    assert updated.body["sellerName"] == "Renamed Scout"

    outsider_get = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}", token=outsider.id_token)
    assert outsider_get.status == 404
    outsider_patch = ctx.request(
        "PATCH", f"/api/v1/profiles/{_seg(pid)}", token=outsider.id_token, body={"sellerName": "Nope"}
    )
    assert outsider_patch.status == 404
    outsider_del = ctx.request("DELETE", f"/api/v1/profiles/{_seg(pid)}", token=outsider.id_token)
    assert outsider_del.status == 404

    share = ctx.share_profile(owner, pid, collab.email, ["WRITE"])
    assert share["targetAccountId"] == collab.sub

    shares_list = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}/shares", token=owner.id_token)
    assert shares_list.status == 200, shares_list.raw
    assert any(s["targetAccountId"] == collab.sub for s in shares_list.body)

    shared_with_collab = ctx.request("GET", "/api/v1/profiles/shared", token=collab.id_token)
    assert shared_with_collab.status == 200, shared_with_collab.raw
    collab_view = next(p for p in shared_with_collab.body if p["profileId"] == pid)
    assert collab_view["isOwner"] is False
    assert "WRITE" in collab_view["permissions"]

    collab_get = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}", token=collab.id_token)
    assert collab_get.status == 200
    collab_patch = ctx.request(
        "PATCH", f"/api/v1/profiles/{_seg(pid)}", token=collab.id_token, body={"sellerName": "Collab Rename"}
    )
    assert collab_patch.status == 403, collab_patch.raw
    assert collab_patch.body["errorCode"] == "FORBIDDEN"
    collab_del = ctx.request("DELETE", f"/api/v1/profiles/{_seg(pid)}", token=collab.id_token)
    assert collab_del.status == 403

    revoked = ctx.request(
        "DELETE",
        f"/api/v1/profiles/{_seg(pid)}/shares/{_seg(collab.sub)}",
        token=owner.id_token,
    )
    assert revoked.status == 200, revoked.raw
    assert revoked.body["deleted"] is True
    after_revoke = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}/shares", token=owner.id_token)
    assert all(s["targetAccountId"] != collab.sub for s in after_revoke.body)

    del_profile = ctx.request("DELETE", f"/api/v1/profiles/{_seg(pid)}", token=owner.id_token)
    assert del_profile.status == 200, del_profile.raw
    assert del_profile.body["deleted"] is True
    gone = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}", token=owner.id_token)
    assert gone.status == 404


@security_contract(
    "POST /api/v1/profiles/invites/redeem",
    "GET /api/v1/profiles/{profileId}/invites",
    "POST /api/v1/profiles/{profileId}/invites",
    "DELETE /api/v1/profiles/{profileId}/invites/{inviteCode}",
    "POST /api/v1/profiles/{profileId}/transfer",
)
def test_invites_race_revocation_and_ownership_transfer(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    writer = ctx.make_user()
    outsider = ctx.make_user()

    profile = ctx.create_profile(owner)
    pid = profile["profileId"]

    invite_a = ctx.request(
        "POST", f"/api/v1/profiles/{_seg(pid)}/invites", token=owner.id_token, body={"permissions": ["WRITE"]}
    )
    assert invite_a.status == 201, invite_a.raw
    code_a = invite_a.body["inviteCode"]
    ctx.invite_codes.add(code_a)

    listed = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}/invites", token=owner.id_token)
    assert listed.status == 200, listed.raw
    assert code_a in {i["inviteCode"] for i in listed.body}

    redeemed = ctx.request(
        "POST", "/api/v1/profiles/invites/redeem", token=writer.id_token, body={"inviteCode": code_a}
    )
    assert redeemed.status == 201, redeemed.raw
    assert redeemed.body["targetAccountId"] == writer.sub
    writer_token = writer.id_token

    assert ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}/invites", token=writer_token).status == 403
    assert ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}/invites", token=outsider.id_token).status == 404
    writer_create_invite = ctx.request(
        "POST", f"/api/v1/profiles/{_seg(pid)}/invites", token=writer_token, body={"permissions": ["READ"]}
    )
    assert writer_create_invite.status == 403
    outsider_create_invite = ctx.request(
        "POST", f"/api/v1/profiles/{_seg(pid)}/invites", token=outsider.id_token, body={"permissions": ["READ"]}
    )
    assert outsider_create_invite.status == 404

    invite_b = ctx.request(
        "POST", f"/api/v1/profiles/{_seg(pid)}/invites", token=owner.id_token, body={"permissions": ["READ"]}
    )
    assert invite_b.status == 201
    code_b = invite_b.body["inviteCode"]
    ctx.invite_codes.add(code_b)
    assert (
        ctx.request("DELETE", f"/api/v1/profiles/{_seg(pid)}/invites/{_seg(code_b)}", token=writer_token).status == 403
    )
    assert (
        ctx.request("DELETE", f"/api/v1/profiles/{_seg(pid)}/invites/{_seg(code_b)}", token=outsider.id_token).status
        == 404
    )
    deleted_invite = ctx.request("DELETE", f"/api/v1/profiles/{_seg(pid)}/invites/{_seg(code_b)}", token=owner.id_token)
    assert deleted_invite.status == 200, deleted_invite.raw
    assert deleted_invite.body["deleted"] is True

    race_invite = ctx.request(
        "POST", f"/api/v1/profiles/{_seg(pid)}/invites", token=owner.id_token, body={"permissions": ["READ"]}
    )
    assert race_invite.status == 201
    race_code = race_invite.body["inviteCode"]
    ctx.invite_codes.add(race_code)
    racer1 = ctx.make_user()
    racer2 = ctx.make_user()
    barrier = threading.Barrier(2, timeout=15)

    def _redeem(token: str) -> int:
        barrier.wait()
        return ctx.request(
            "POST", "/api/v1/profiles/invites/redeem", token=token, body={"inviteCode": race_code}
        ).status

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_redeem, racer1.id_token)
        f2 = pool.submit(_redeem, racer2.id_token)
        statuses = sorted([f1.result(), f2.result()])
    assert statuses in ([201, 404], [201, 409]), statuses

    shares_after_race = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}/shares", token=owner.id_token)
    assert shares_after_race.status == 200
    racer_ids = {racer1.sub, racer2.sub}
    winning_shares = [s for s in shares_after_race.body if s["targetAccountId"] in racer_ids]
    assert len(winning_shares) == 1

    assert ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}", token=writer_token).status == 200
    revoke = ctx.request("DELETE", f"/api/v1/profiles/{_seg(pid)}/shares/{_seg(writer.sub)}", token=owner.id_token)
    assert revoke.status == 200, revoke.raw

    replay_get = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}", token=writer_token)
    assert replay_get.status == 404, replay_get.raw
    replay_patch = ctx.request(
        "PATCH", f"/api/v1/profiles/{_seg(pid)}", token=writer_token, body={"sellerName": "Stale Token Write"}
    )
    assert replay_patch.status in (403, 404), replay_patch.raw

    profile2 = ctx.create_profile(owner, sellerName="Transfer Target")
    pid2 = profile2["profileId"]
    new_owner = ctx.make_user()
    ctx.share_profile(owner, pid2, new_owner.email, ["READ"])
    no_share_user = ctx.make_user()

    non_owner_transfer = ctx.request(
        "POST",
        f"/api/v1/profiles/{_seg(pid2)}/transfer",
        token=new_owner.id_token,
        body={"newOwnerAccountId": owner.sub},
    )
    assert non_owner_transfer.status == 403, non_owner_transfer.raw

    unshared_transfer = ctx.request(
        "POST",
        f"/api/v1/profiles/{_seg(pid2)}/transfer",
        token=owner.id_token,
        body={"newOwnerAccountId": no_share_user.sub},
    )
    assert unshared_transfer.status == 400, unshared_transfer.raw

    transfer = ctx.request(
        "POST",
        f"/api/v1/profiles/{_seg(pid2)}/transfer",
        token=owner.id_token,
        body={"newOwnerAccountId": new_owner.account_id},
    )
    assert transfer.status == 200, transfer.raw

    after_transfer = ctx.request("GET", f"/api/v1/profiles/{_seg(pid2)}", token=new_owner.id_token)
    assert after_transfer.status == 200, after_transfer.raw
    assert after_transfer.body["isOwner"] is True
    assert after_transfer.body["ownerAccountId"] == new_owner.account_id

    cleanup_del = ctx.request("DELETE", f"/api/v1/profiles/{_seg(pid2)}", token=new_owner.id_token)
    assert cleanup_del.status == 200, cleanup_del.raw


def test_anonymous_requests_return_401(ctx: LiveContext) -> None:
    paths = [
        "/api/v1/account/me",
        "/api/ui/account/me",
        "/api/ui/account/shell",
        "/api/v1/payments/methods",
        "/api/v1/profiles",
        "/api/v1/catalogs/managed",
        "/api/v1/campaigns/by-profile/PROFILE%23x",
        "/api/v1/admin/users",
    ]
    for path in paths:
        resp = ctx.request("GET", path, csrf=False)
        assert resp.status == 401, f"Anonymous GET {path} returned {resp.status}: {resp.raw}"

    user = ctx.make_user()
    access_token_resp = ctx.request("GET", "/api/v1/profiles", token=user.access_token, csrf=False)
    assert access_token_resp.status == 401, access_token_resp.raw
    garbage = ctx.request("GET", "/api/v1/profiles", token="not-a-jwt", csrf=False)
    assert garbage.status == 401
    anon_post = ctx.request("POST", "/api/v1/profiles", body={"sellerName": "Anon"}, csrf=True)
    assert anon_post.status == 401, anon_post.raw


def test_csrf_guard_rejects_mutations_without_headers(ctx: LiveContext) -> None:
    user = ctx.make_user()
    cid = f"CATALOG#{uuid.uuid4()}"
    pid = f"PROFILE#{uuid.uuid4()}"
    cases = [
        ("PATCH", "/api/v1/account/profile", {"givenName": "NoCsrf"}),
        ("POST", "/api/v1/payments/methods", {"name": f"NoCsrf{uuid.uuid4().hex[:6]}"}),
        ("POST", "/api/v1/profiles", {"sellerName": "NoCsrf Profile"}),
        ("POST", "/api/v1/profiles/invites/redeem", {"inviteCode": "ABCDEFGHIJKLMNOP"}),
        ("POST", "/api/v1/catalogs", {"catalogName": "NoCsrf", "products": [{"productName": "P", "priceCents": 100}]}),
        (
            "POST",
            "/api/v1/campaigns",
            {"profileId": pid, "catalogId": cid, "campaignName": "NoCsrf", "campaignYear": 2026},
        ),
        (
            "PUT",
            f"/api/v1/campaigns/{_seg('CAMPAIGN#' + str(uuid.uuid4()))}/public-settings",
            {"enabled": True, "allowedPaymentMethods": ["Cash"], "acknowledgementsAccepted": True},
        ),
        ("POST", "/api/v1/admin/users/reset-password", {"email": user.email}),
    ]
    for method, path, body in cases:
        resp = ctx.request(method, path, token=user.id_token, body=body, csrf=False)
        assert resp.status == 403, f"{method} {path} returned {resp.status}: {resp.raw}"
        assert resp.body["message"] == "Missing CSRF header", resp.raw

    me = ctx.request("GET", "/api/v1/account/me", token=user.id_token)
    assert me.body.get("givenName") != "NoCsrf"

    hx_create = ctx.request(
        "POST",
        "/api/v1/profiles",
        token=user.id_token,
        body={"sellerName": "HX CSRF OK"},
        csrf=False,
        extra_headers={"HX-Request": "true"},
    )
    assert hx_create.status == 201, hx_create.raw
    ctx.profile_ids.add(hx_create.body["profileId"])


@security_contract(
    "GET /api/v1/catalogs/mine",
    "GET /api/v1/catalogs/in-use",
    "GET /api/v1/catalogs/{catalogId}",
    "POST /api/v1/catalogs",
    "PUT /api/v1/catalogs/{catalogId}",
    "DELETE /api/v1/catalogs/{catalogId}",
)
def test_catalogs_cents_product_ids_and_in_use_soft_delete_guard(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    outsider = ctx.make_user()

    catalog = ctx.create_catalog(
        owner,
        name="Scout Catalog",
        products=[{"productName": "Thin Mints", "priceCents": 500}, {"productName": "Caramel Corn", "priceCents": 600}],
    )
    cid = catalog["catalogId"]
    p0, p1 = catalog["products"]
    assert isinstance(p0["priceCents"], int) and p0["priceCents"] == 500
    assert p0["productId"].startswith("PRODUCT#")

    float_price = ctx.request(
        "POST",
        "/api/v1/catalogs",
        token=owner.id_token,
        body={"catalogName": "Legacy Price", "products": [{"productName": "Bad", "price": 5.0}]},
    )
    assert float_price.status == 400, float_price.raw
    assert float_price.body["errorCode"] == "INVALID_INPUT"

    float_cents = ctx.request(
        "POST",
        "/api/v1/catalogs",
        token=owner.id_token,
        body={"catalogName": "Float Cents", "products": [{"productName": "Bad", "priceCents": 5.5}]},
    )
    assert float_cents.status == 400, float_cents.raw

    mine = _eventually(
        lambda: ctx.request("GET", "/api/v1/catalogs/mine", token=owner.id_token),
        lambda r: r.status == 200 and cid in {c["catalogId"] for c in r.body},
    )
    assert mine.status == 200 and cid in {c["catalogId"] for c in mine.body}

    got = ctx.request("GET", f"/api/v1/catalogs/{_seg(cid)}", token=owner.id_token)
    assert got.status == 200 and got.body["catalogId"] == cid
    outsider_get = ctx.request("GET", f"/api/v1/catalogs/{_seg(cid)}", token=outsider.id_token)
    assert outsider_get.status == 404, outsider_get.raw

    put_ok = ctx.request(
        "PUT",
        f"/api/v1/catalogs/{_seg(cid)}",
        token=owner.id_token,
        body={
            "catalogName": "Scout Catalog v2",
            "products": [
                {"productId": p0["productId"], "productName": "Thin Mints Plus", "priceCents": 550},
                {"productName": "Tagalongs", "priceCents": 650},
            ],
        },
    )
    assert put_ok.status == 200, put_ok.raw
    by_name = {p["productName"]: p for p in put_ok.body["products"]}
    assert by_name["Thin Mints Plus"]["productId"] == p0["productId"]
    assert by_name["Thin Mints Plus"]["priceCents"] == 550
    assert by_name["Tagalongs"]["productId"] not in {p0["productId"], p1["productId"]}
    assert isinstance(by_name["Tagalongs"]["priceCents"], int)

    put_unknown = ctx.request(
        "PUT",
        f"/api/v1/catalogs/{_seg(cid)}",
        token=owner.id_token,
        body={
            "catalogName": "Bad Product Id",
            "products": [{"productId": f"PRODUCT#{uuid.uuid4()}", "productName": "Ghost", "priceCents": 100}],
        },
    )
    assert put_unknown.status == 400, put_unknown.raw
    assert put_unknown.body["errorCode"] == "INVALID_INPUT"

    profile = ctx.create_profile(owner)
    campaign = ctx.create_campaign(owner, profile["profileId"], cid)

    in_use = _eventually(
        lambda: ctx.request("GET", "/api/v1/catalogs/in-use", token=owner.id_token),
        lambda r: r.status == 200 and cid in r.body,
    )
    assert in_use.status == 200 and cid in in_use.body

    delete_used = ctx.request("DELETE", f"/api/v1/catalogs/{_seg(cid)}", token=owner.id_token)
    assert delete_used.status == 409, delete_used.raw
    assert delete_used.body["errorCode"] == "CONFLICT"

    del_camp = ctx.request("DELETE", f"/api/v1/campaigns/{_seg(campaign['campaignId'])}", token=owner.id_token)
    assert del_camp.status == 200, del_camp.raw

    soft_deleted = ctx.request("DELETE", f"/api/v1/catalogs/{_seg(cid)}", token=owner.id_token)
    assert soft_deleted.status == 200, soft_deleted.raw
    assert soft_deleted.body["deleted"] is True

    row = ctx.table("catalogs").get_item(Key={"catalogId": cid}).get("Item")
    assert row is not None and row["isDeleted"] is True
    mine_after = _eventually(
        lambda: ctx.request("GET", "/api/v1/catalogs/mine", token=owner.id_token),
        lambda r: r.status == 200 and cid not in {c["catalogId"] for c in r.body},
    )
    assert cid not in {c["catalogId"] for c in mine_after.body}


@security_contract(
    "GET /api/v1/campaigns/by-profile/{profileId}",
    "POST /api/v1/campaigns",
    "GET /api/v1/campaigns/orders/{orderId}",
    "PATCH /api/v1/campaigns/orders/{orderId}",
    "DELETE /api/v1/campaigns/orders/{orderId}",
    "GET /api/v1/campaigns/{campaignId}/public-settings",
    "PUT /api/v1/campaigns/{campaignId}/public-settings",
    "GET /api/v1/campaigns/{campaignId}/orders",
    "POST /api/v1/campaigns/{campaignId}/orders",
    "GET /api/v1/campaigns/{campaignId}",
    "PATCH /api/v1/campaigns/{campaignId}",
    "DELETE /api/v1/campaigns/{campaignId}",
)
def test_campaigns_public_settings_and_orders_cents_totals(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    writer = ctx.make_user()
    outsider = ctx.make_user()

    catalog = ctx.create_catalog(
        owner, products=[{"productName": "Caramel", "priceCents": 250}, {"productName": "Butter", "priceCents": 125}]
    )
    cid_cat = catalog["catalogId"]
    prod_a, prod_b = catalog["products"][0]["productId"], catalog["products"][1]["productId"]
    profile = ctx.create_profile(owner)
    pid = profile["profileId"]
    ctx.share_profile(owner, pid, writer.email, ["WRITE"])

    campaign = ctx.create_campaign(owner, pid, cid_cat, name="Fall Fundraiser")
    cid = campaign["campaignId"]
    assert campaign["totalOrders"] == 0 and campaign["totalRevenueCents"] == 0

    got = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}", token=owner.id_token)
    assert got.status == 200 and got.body["campaignName"] == "Fall Fundraiser"
    assert ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}", token=outsider.id_token).status == 404

    patched = ctx.request(
        "PATCH", f"/api/v1/campaigns/{_seg(cid)}", token=owner.id_token, body={"campaignName": "Fall Fundraiser 2026"}
    )
    assert patched.status == 200 and patched.body["campaignName"] == "Fall Fundraiser 2026"
    null_name = ctx.request(
        "PATCH", f"/api/v1/campaigns/{_seg(cid)}", token=owner.id_token, body={"campaignName": None}
    )
    assert null_name.status == 400

    by_profile = ctx.request("GET", f"/api/v1/campaigns/by-profile/{_seg(pid)}", token=owner.id_token)
    assert by_profile.status == 200, by_profile.raw
    assert cid in {c["campaignId"] for c in by_profile.body["campaigns"]}

    ps_get = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}/public-settings", token=owner.id_token)
    assert ps_get.status == 200 and ps_get.body["enabled"] is False
    assert ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}/public-settings", token=writer.id_token).status == 403
    writer_put_ps = ctx.request(
        "PUT",
        f"/api/v1/campaigns/{_seg(cid)}/public-settings",
        token=writer.id_token,
        body={"enabled": True, "allowedPaymentMethods": ["Cash"], "acknowledgementsAccepted": True},
    )
    assert writer_put_ps.status == 403, writer_put_ps.raw

    no_ack = ctx.request(
        "PUT",
        f"/api/v1/campaigns/{_seg(cid)}/public-settings",
        token=owner.id_token,
        body={"enabled": True, "allowedPaymentMethods": ["Cash"]},
    )
    assert no_ack.status == 400
    token = ctx.enable_public_orders(owner, cid)
    assert isinstance(token, str) and len(token) > 10

    camp_view = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}", token=writer.id_token)
    assert camp_view.status == 200
    assert "publicOrders" not in camp_view.body and "publicOrderCount" not in camp_view.body
    by_prof_view = ctx.request("GET", f"/api/v1/campaigns/by-profile/{_seg(pid)}", token=writer.id_token)
    assert by_prof_view.status == 200
    assert all("publicOrders" not in c and "publicOrderCount" not in c for c in by_prof_view.body["campaigns"])
    prof_view = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}", token=writer.id_token)
    assert prof_view.status == 200
    assert isinstance(prof_view.body.get("latestCampaign"), dict)
    assert "publicOrders" not in prof_view.body["latestCampaign"]
    assert "publicOrderCount" not in prof_view.body["latestCampaign"]
    shared_view = ctx.request("GET", "/api/v1/profiles/shared", token=writer.id_token)
    assert shared_view.status == 200
    matched_shared = next(p for p in shared_view.body if p["profileId"] == pid)
    assert isinstance(matched_shared.get("latestCampaign"), dict)
    assert "publicOrders" not in matched_shared["latestCampaign"]
    assert "publicOrderCount" not in matched_shared["latestCampaign"]

    order_path = f"/api/v1/campaigns/{_seg(cid)}/orders"
    order_body = {
        "customerName": "Pat Buyer",
        "orderDate": "2026-12-26",
        "paymentMethod": "Cash",
        "lineItems": [{"productId": prod_a, "quantity": 3}],
    }
    for bad_field in ({"price": 0.5}, {"totalAmountCents": 10}):
        bad = ctx.request("POST", order_path, token=owner.id_token, body={**order_body, **bad_field})
        assert bad.status == 400, bad.raw
        assert bad.body["errorCode"] == "INVALID_INPUT"
    bad_line_price = ctx.request(
        "POST",
        order_path,
        token=owner.id_token,
        body={**order_body, "lineItems": [{"productId": prod_a, "quantity": 1, "priceCents": 1}]},
    )
    assert bad_line_price.status == 400

    o1 = ctx.request("POST", order_path, token=owner.id_token, body=order_body)
    assert o1.status == 201, o1.raw
    assert o1.body["totalAmountCents"] == 750
    assert o1.body["lineItems"][0]["pricePerUnitCents"] == 250
    assert o1.body["lineItems"][0]["subtotalCents"] == 750
    assert "totalAmount" not in o1.body

    o2 = ctx.request(
        "POST",
        order_path,
        token=owner.id_token,
        body={**order_body, "lineItems": [{"productId": prod_b, "quantity": 2}]},
    )
    assert o2.status == 201 and o2.body["totalAmountCents"] == 250

    totals = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}", token=owner.id_token)
    assert totals.body["totalOrders"] == 2 and totals.body["totalRevenueCents"] == 1000
    by_prof2 = ctx.request("GET", f"/api/v1/campaigns/by-profile/{_seg(pid)}", token=owner.id_token)
    row = next(c for c in by_prof2.body["campaigns"] if c["campaignId"] == cid)
    assert row["totalOrders"] == 2 and row["totalRevenueCents"] == 1000

    oid1 = o1.body["orderId"]
    oid2 = o2.body["orderId"]
    get_o1 = ctx.request("GET", f"/api/v1/campaigns/orders/{_seg(oid1)}", token=owner.id_token)
    assert get_o1.status == 200 and get_o1.body["orderId"] == oid1
    assert ctx.request("GET", f"/api/v1/campaigns/orders/{_seg(oid1)}", token=outsider.id_token).status == 404

    list_orders = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}/orders", token=owner.id_token)
    assert list_orders.status == 200
    assert {o["orderId"] for o in list_orders.body["orders"]} == {oid1, oid2}

    patch_order = ctx.request(
        "PATCH",
        f"/api/v1/campaigns/orders/{_seg(oid1)}",
        token=owner.id_token,
        body={"customerName": "Pat Updated", "lineItems": [{"productId": prod_a, "quantity": 4}]},
    )
    assert patch_order.status == 200, patch_order.raw
    assert patch_order.body["customerName"] == "Pat Updated"
    assert patch_order.body["totalAmountCents"] == 1000
    totals_after_patch = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}", token=owner.id_token)
    assert totals_after_patch.body["totalRevenueCents"] == 1250

    bad_patch_price = ctx.request(
        "PATCH", f"/api/v1/campaigns/orders/{_seg(oid1)}", token=owner.id_token, body={"totalAmountCents": 1}
    )
    assert bad_patch_price.status == 400

    del_o2 = ctx.request("DELETE", f"/api/v1/campaigns/orders/{_seg(oid2)}", token=owner.id_token)
    assert del_o2.status == 200 and del_o2.body["deleted"] is True
    totals_after_del = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}", token=owner.id_token)
    assert totals_after_del.body["totalOrders"] == 1 and totals_after_del.body["totalRevenueCents"] == 1000

    del_camp = ctx.request("DELETE", f"/api/v1/campaigns/{_seg(cid)}", token=owner.id_token)
    assert del_camp.status == 200 and del_camp.body["deleted"] is True
    assert ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}", token=owner.id_token).status == 404


def test_phase8_order_zero_custody_address_idempotency_and_delete_guards(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    catalog = ctx.create_catalog(owner, products=[{"productName": "Mint", "priceCents": 300}])
    prod_id = str(catalog["products"][0]["productId"])
    profile = ctx.create_profile(owner)
    campaign = ctx.create_campaign(owner, str(profile["profileId"]), str(catalog["catalogId"]))
    cid = str(campaign["campaignId"])
    order_path = f"/api/v1/campaigns/{_seg(cid)}/orders"

    before_camp = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}", token=owner.id_token)
    assert before_camp.status == 200, before_camp.raw

    zero = ctx.request(
        "POST",
        order_path,
        token=owner.id_token,
        body={
            "customerName": "Zero Custody Buyer",
            "orderDate": "2026-12-26",
            "paymentMethod": "Cash",
            "fulfillmentMode": "CONSUME_SCOUT_CUSTODY",
            "lineItems": [{"productId": prod_id, "quantity": 3}],
        },
    )
    assert zero.status == 201, zero.raw
    assert zero.body["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert zero.body["fulfillmentVersion"] == 0
    assert zero.body["fulfillments"] == []
    assert zero.body["lineItems"][0]["fulfilledQuantity"] == 0
    assert "unitCampaignId" not in zero.body

    partial = ctx.request(
        "POST",
        order_path,
        token=owner.id_token,
        body={
            "customerName": "Partial Address Buyer",
            "orderDate": "2026-12-26",
            "paymentMethod": "Cash",
            "customerAddress": {"city": " Denver ", "zipCode": " 80202 "},
            "lineItems": [{"productId": prod_id, "quantity": 1}],
        },
    )
    assert partial.status == 201, partial.raw
    assert partial.body["customerAddress"] == {"city": "Denver", "zipCode": "80202"}

    bad_zip = ctx.request(
        "POST",
        order_path,
        token=owner.id_token,
        body={
            "customerName": "Bad Zip Buyer",
            "orderDate": "2026-12-26",
            "paymentMethod": "Cash",
            "customerAddress": {"zipCode": "12"},
            "lineItems": [{"productId": prod_id, "quantity": 1}],
        },
    )
    assert bad_zip.status == 400, bad_zip.raw
    assert bad_zip.body["errorCode"] == "INVALID_INPUT"

    idem_key = f"phase1-create-idem-{uuid.uuid4().hex}"
    idem_body = {
        "customerName": "Idem Buyer",
        "orderDate": "2026-12-26",
        "paymentMethod": "Cash",
        "notes": "leave on porch",
        "idempotencyKey": idem_key,
        "lineItems": [{"productId": prod_id, "quantity": 2}],
    }
    idem_first = ctx.request("POST", order_path, token=owner.id_token, body=idem_body)
    assert idem_first.status == 201, idem_first.raw
    idem_replay = ctx.request("POST", order_path, token=owner.id_token, body=idem_body)
    assert idem_replay.status == 201, idem_replay.raw
    assert idem_replay.body == idem_first.body
    idem_mismatch = ctx.request("POST", order_path, token=owner.id_token, body={**idem_body, "notes": "changed note"})
    assert idem_mismatch.status == 400, idem_mismatch.raw
    assert idem_mismatch.body["errorCode"] == "INVALID_INPUT"
    assert idem_mismatch.body["error"]["details"]["subcode"] == "IDEMPOTENCY_CONFLICT"

    after_camp = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}", token=owner.id_token)
    assert after_camp.status == 200, after_camp.raw
    assert after_camp.body["totalOrders"] - before_camp.body["totalOrders"] == 3
    expected_rev = 3 * 300 + 1 * 300 + 2 * 300
    assert after_camp.body["totalRevenueCents"] - before_camp.body["totalRevenueCents"] == expected_rev

    history_order = ctx.request(
        "POST",
        order_path,
        token=owner.id_token,
        body={
            "customerName": "History Buyer",
            "orderDate": "2026-12-26",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": prod_id, "quantity": 2}],
        },
    )
    assert history_order.status == 201, history_order.raw
    oid = str(history_order.body["orderId"])
    fulfillment_entry = {
        "fulfillmentId": f"ful-{uuid.uuid4().hex}",
        "recordType": "FULFILLMENT",
        "lineItemId": str(history_order.body["lineItems"][0]["lineItemId"]),
        "productId": prod_id,
        "quantity": 2,
        "source": "COUNCIL_DIRECT",
    }
    reversal_entry = {
        "fulfillmentId": f"rev-{uuid.uuid4().hex}",
        "recordType": "REVERSAL",
        "lineItemId": str(history_order.body["lineItems"][0]["lineItemId"]),
        "productId": prod_id,
        "quantity": 2,
        "source": "COUNCIL_DIRECT",
        "reversalOfFulfillmentId": fulfillment_entry["fulfillmentId"],
    }
    ctx.table("orders").update_item(
        Key={"campaignId": cid, "orderId": oid},
        UpdateExpression="SET fulfillments = :fl, fulfillmentVersion = :fv",
        ExpressionAttributeValues={":fl": [fulfillment_entry, reversal_entry], ":fv": 2},
    )
    blocked_delete = ctx.request("DELETE", f"/api/v1/campaigns/orders/{_seg(oid)}", token=owner.id_token)
    assert blocked_delete.status == 409, blocked_delete.raw
    assert blocked_delete.body["errorCode"] == "CONFLICT"
    assert blocked_delete.body["message"] == "Cannot delete order with Unit or fulfilled line items"
    still_there = ctx.request("GET", f"/api/v1/campaigns/orders/{_seg(oid)}", token=owner.id_token)
    assert still_there.status == 200, still_there.raw


@security_contract(
    "GET /api/public/offers/{campaignId}/{token}",
    "POST /api/public/offers/{campaignId}/{token}/orders",
    "GET /api/public/receipts/{campaignId}/{orderSuffix}/{receiptToken}",
)
def test_public_offer_order_receipt_and_confirmation_flow(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    catalog = ctx.create_catalog(owner, products=[{"productName": "Mint", "priceCents": 425}])
    prod_id = catalog["products"][0]["productId"]
    profile = ctx.create_profile(owner, sellerName="Public Seller")
    campaign = ctx.create_campaign(owner, profile["profileId"], catalog["catalogId"], name="Public Sale")
    cid = campaign["campaignId"]
    bare_cid = cid.split("#", 1)[1]
    share_token = ctx.enable_public_orders(owner, cid)

    offer = ctx.request("GET", f"/api/public/offers/{_seg(cid)}/{share_token}", csrf=False)
    assert offer.status == 200, offer.raw
    assert offer.body["campaignId"] == bare_cid
    assert offer.body["sellerName"] == "Public Seller"
    assert offer.body["isSoldOut"] is False
    assert isinstance(offer.body["remainingOrders"], int)
    assert len(offer.body["products"]) == 1
    prod = offer.body["products"][0]
    assert prod["priceCents"] == 425 and isinstance(prod["priceCents"], int)
    assert "price" not in prod

    bad_offer1 = ctx.request("GET", f"/api/public/offers/{_seg(cid)}/definitely-wrong-token", csrf=False)
    bad_offer2 = ctx.request(
        "GET", f"/api/public/offers/{_seg('CAMPAIGN#' + str(uuid.uuid4()))}/definitely-wrong-token", csrf=False
    )
    assert bad_offer1.status == bad_offer2.status == 404
    assert bad_offer1.body["message"] == bad_offer2.body["message"] == "Offer not available"
    assert bad_offer1.body["errorCode"] == "NOT_FOUND"

    order_url = f"/api/public/offers/{_seg(cid)}/{share_token}/orders"
    buyer = {
        "acknowledgementsAccepted": True,
        "firstName": "Jamie",
        "lastName": "Buyer",
        "phone": "3035550199",
        "paymentMethod": "Cash",
        "lineItems": [{"productId": prod_id, "quantity": 2}],
    }
    for extra in ({"totalAmountCents": 1}, {"price": 1.25}):
        rejected = ctx.request("POST", order_url, body={**buyer, **extra}, csrf=False)
        assert rejected.status == 400, rejected.raw
    line_price_reject = ctx.request(
        "POST",
        order_url,
        body={**buyer, "lineItems": [{"productId": prod_id, "quantity": 2, "priceCents": 1}]},
        csrf=False,
    )
    assert line_price_reject.status == 400

    created = ctx.request("POST", order_url, body=buyer, csrf=False)
    assert created.status == 201, created.raw
    assert created.body["totalAmountCents"] == 850
    assert created.body["buyerEmailProvided"] is False

    receipt_parts = created.body["receiptUrl"].strip("/").split("/")
    assert receipt_parts[0] == "r" and receipt_parts[1] == bare_cid
    order_suffix, receipt_token = receipt_parts[2], receipt_parts[3]
    order_id = created.body["orderId"]
    assert order_id == f"ORDER#{bare_cid}#{order_suffix}"

    receipt = ctx.request("GET", f"/api/public/receipts/{bare_cid}/{order_suffix}/{receipt_token}", csrf=False)
    assert receipt.status == 200, receipt.raw
    assert receipt.body["totalAmountCents"] == 850 and isinstance(receipt.body["totalAmountCents"], int)
    assert receipt.body["status"] == "NEW"
    assert receipt.body["paymentMethodName"] == "Cash"
    assert receipt.body["lineItems"][0]["pricePerUnitCents"] == 425
    assert receipt.body["lineItems"][0]["subtotalCents"] == 850
    assert "totalAmount" not in receipt.body
    assert "price" not in receipt.body["lineItems"][0]

    bad_rec1 = ctx.request("GET", f"/api/public/receipts/{bare_cid}/{order_suffix}/wrong-receipt-token", csrf=False)
    bad_rec2 = ctx.request("GET", f"/api/public/receipts/{bare_cid}/{uuid.uuid4()}/wrong-receipt-token", csrf=False)
    assert bad_rec1.status == bad_rec2.status == 404
    assert bad_rec1.body["message"] == bad_rec2.body["message"] == "Receipt not available"

    confirm = ctx.request(
        "PATCH", f"/api/v1/campaigns/orders/{_seg(order_id)}", token=owner.id_token, body={"status": "CONFIRMED"}
    )
    assert confirm.status == 200, confirm.raw
    assert confirm.body["status"] == "CONFIRMED"
    assert "receiptToken" not in confirm.body

    order_get = ctx.request("GET", f"/api/v1/campaigns/orders/{_seg(order_id)}", token=owner.id_token)
    assert order_get.status == 200 and "receiptToken" not in order_get.body
    orders_list = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}/orders", token=owner.id_token)
    assert orders_list.status == 200
    assert orders_list.body["orders"]
    assert all("receiptToken" not in o for o in orders_list.body["orders"])

    receipt_after = ctx.request("GET", f"/api/public/receipts/{bare_cid}/{order_suffix}/{receipt_token}", csrf=False)
    assert receipt_after.status == 200 and receipt_after.body["status"] == "CONFIRMED"


def _delete_throttle_rows(ctx: LiveContext, token: str) -> None:
    throttles = ctx.table("public-order-throttles")
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now_window = (int(time.time()) // 60) * 60
    for offset in (-120, -60, 0, 60, 120):
        throttles.delete_item(Key={"key": f"{digest}#{now_window + offset}"})


def test_public_order_throttle_sixth_request_returns_429(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    catalog = ctx.create_catalog(owner, products=[{"productName": "Snack", "priceCents": 100}])
    prod_id = catalog["products"][0]["productId"]
    profile = ctx.create_profile(owner)
    campaign = ctx.create_campaign(owner, profile["profileId"], catalog["catalogId"])

    buyer = {
        "acknowledgementsAccepted": True,
        "firstName": "Throttle",
        "lastName": "Buyer",
        "phone": "3035550199",
        "paymentMethod": "Cash",
        "lineItems": [{"productId": prod_id, "quantity": 1}],
    }

    for attempt in range(2):
        token = ctx.enable_public_orders(owner, campaign["campaignId"], methods=["Cash"])
        ctx.throttle_tokens.add(token)
        _delete_throttle_rows(ctx, token)
        url = f"/api/public/offers/{_seg(campaign['campaignId'])}/{token}/orders"
        win_before = int(time.time()) // 60
        try:
            statuses = [ctx.request("POST", url, body=buyer, csrf=False).status for _ in range(5)]
            sixth = ctx.request("POST", url, body=buyer, csrf=False)
        finally:
            _delete_throttle_rows(ctx, token)
        same_window = (int(time.time()) // 60) == win_before
        if same_window or attempt == 1:
            assert statuses == [201, 201, 201, 201, 201], statuses
            assert sixth.status == 429, sixth.raw
            assert sixth.body["errorCode"] == "PUBLIC_ORDER_LIMIT_EXCEEDED", sixth.raw
            assert sixth.body["error"]["code"] == "PUBLIC_ORDER_LIMIT_EXCEEDED"
            break


def test_admin_rbac_and_mfa_gate(ctx: LiveContext) -> None:
    non_admin = ctx.make_user()
    forbidden = ctx.request("GET", "/api/v1/admin/users", token=non_admin.id_token)
    assert forbidden.status == 403, forbidden.raw
    assert forbidden.body["errorCode"] == "FORBIDDEN"

    non_admin_create_cat = ctx.request(
        "POST",
        "/api/v1/admin/catalogs",
        token=non_admin.id_token,
        body={"catalogName": "Nope", "isPublic": True, "products": [{"productName": "P", "priceCents": 100}]},
    )
    assert non_admin_create_cat.status == 403
    assert non_admin_create_cat.body["errorCode"] == "FORBIDDEN"

    admin_no_mfa = ctx.make_user(groups=("ADMIN",), totp=False)
    resp = ctx.request("GET", "/api/v1/admin/users", token=admin_no_mfa.id_token)
    assert resp.status == 403, resp.raw
    assert resp.body["errorCode"] == "MFA_REQUIRED", resp.raw
    assert "kw:mfa-required" in resp.headers.get("hx-trigger", "")

    post_gate = ctx.request(
        "POST",
        "/api/v1/admin/users/reset-password",
        token=admin_no_mfa.id_token,
        body={"email": non_admin.email},
    )
    assert post_gate.status == 403
    assert post_gate.body["errorCode"] == "MFA_REQUIRED"
    assert "kw:mfa-required" in post_gate.headers.get("hx-trigger", "")


@security_contract(
    "GET /api/v1/catalogs/managed",
    "GET /api/v1/admin/users",
    "GET /api/v1/admin/users/search",
    "GET /api/v1/admin/users/{accountId}/profiles",
    "GET /api/v1/admin/users/{accountId}/catalogs",
    "GET /api/v1/admin/users/{accountId}/campaigns",
    "GET /api/v1/admin/profiles/{profileId}/shares",
    "DELETE /api/v1/admin/profiles/{profileId}/shares/{targetAccountId}",
    "POST /api/v1/admin/users/reset-password",
    "POST /api/v1/admin/catalogs",
)
def test_admin_mfa_reads_managed_catalog_shares_and_password_reset(ctx: LiveContext, admin_mfa: LiveUser) -> None:
    admin_headers_token = admin_mfa.id_token
    assert _decode_jwt_payload(admin_headers_token).get("mfa") is True

    target = ctx.make_user()
    shared_user = ctx.make_user()
    target_catalog = ctx.create_catalog(target)
    target_profile = ctx.create_profile(target)
    pid = target_profile["profileId"]
    campaign = ctx.create_campaign(target, pid, target_catalog["catalogId"])
    ctx.share_profile(target, pid, shared_user.email, ["READ"])

    users_resp = ctx.request("GET", "/api/v1/admin/users?limit=50", token=admin_headers_token)
    assert users_resp.status == 200, users_resp.raw
    assert isinstance(users_resp.body.get("users"), list) and users_resp.body["users"]

    search = ctx.request("GET", f"/api/v1/admin/users/search?q={_seg(target.sub)}", token=admin_headers_token)
    assert search.status == 200, search.raw
    assert isinstance(search.body, list) and target.sub in json.dumps(search.body)

    legacy_price_admin = ctx.request(
        "POST",
        "/api/v1/admin/catalogs",
        token=admin_headers_token,
        body={"catalogName": "Bad", "isPublic": True, "products": [{"productName": "P", "price": 2.0}]},
    )
    assert legacy_price_admin.status == 400, legacy_price_admin.raw

    managed_cat = ctx.request(
        "POST",
        "/api/v1/admin/catalogs",
        token=admin_headers_token,
        body={
            "catalogName": f"Admin Managed {uuid.uuid4().hex[:6]}",
            "isPublic": True,
            "products": [{"productName": "Managed Bar", "priceCents": 325, "sortOrder": 0}],
        },
    )
    assert managed_cat.status == 201, managed_cat.raw
    managed_id = managed_cat.body["catalogId"]
    ctx.catalog_ids.add(managed_id)
    assert managed_cat.body["catalogType"] == "ADMIN_MANAGED"
    assert managed_cat.body["products"][0]["priceCents"] == 325
    assert isinstance(managed_cat.body["products"][0]["priceCents"], int)
    assert "isPublicStr" not in managed_cat.body

    managed_list = ctx.request("GET", "/api/v1/catalogs/managed", token=target.id_token)
    assert managed_list.status == 200, managed_list.raw
    assert isinstance(managed_list.body, list) and managed_list.body
    assert managed_id in {item["catalogId"] for item in managed_list.body}
    assert all(item.get("catalogType") == "ADMIN_MANAGED" for item in managed_list.body)
    assert all("isPublicStr" not in item and "ownerAccountId" not in item for item in managed_list.body)

    target_managed_get = ctx.request("GET", f"/api/v1/catalogs/{_seg(managed_id)}", token=target.id_token)
    assert target_managed_get.status == 200, target_managed_get.raw
    assert "isPublicStr" not in target_managed_get.body
    assert "ownerAccountId" not in target_managed_get.body

    profiles_resp = ctx.request("GET", f"/api/v1/admin/users/{target.sub}/profiles", token=admin_headers_token)
    assert profiles_resp.status == 200, profiles_resp.raw
    assert pid in {p["profileId"] for p in profiles_resp.body}

    cats_resp = _eventually(
        lambda: ctx.request("GET", f"/api/v1/admin/users/{target.sub}/catalogs", token=admin_headers_token),
        lambda r: r.status == 200 and target_catalog["catalogId"] in {c["catalogId"] for c in r.body},
    )
    assert cats_resp.status == 200 and target_catalog["catalogId"] in {c["catalogId"] for c in cats_resp.body}
    assert all("isPublicStr" not in c for c in cats_resp.body)

    ctx.enable_public_orders(target, campaign["campaignId"])
    camps_resp = ctx.request("GET", f"/api/v1/admin/users/{target.sub}/campaigns", token=admin_headers_token)
    assert camps_resp.status == 200, camps_resp.raw
    assert campaign["campaignId"] in {c["campaignId"] for c in camps_resp.body}
    assert all("publicOrders" not in c and "publicOrderCount" not in c for c in camps_resp.body)
    target_camp = next(c for c in camps_resp.body if c["campaignId"] == campaign["campaignId"])
    assert isinstance(target_camp.get("catalog"), dict)
    assert "isPublicStr" not in target_camp["catalog"]

    shares_resp = ctx.request("GET", f"/api/v1/admin/profiles/{_seg(pid)}/shares", token=admin_headers_token)
    assert shares_resp.status == 200, shares_resp.raw
    assert any(shared_user.sub in str(s.get("targetAccountId", "")) for s in shares_resp.body)

    del_share = ctx.request(
        "DELETE",
        f"/api/v1/admin/profiles/{_seg(pid)}/shares/{_seg(shared_user.sub)}",
        token=admin_headers_token,
    )
    assert del_share.status == 200, del_share.raw
    assert del_share.body is True

    owner_shares = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}/shares", token=target.id_token)
    assert owner_shares.status == 200
    assert all(s["targetAccountId"] != shared_user.sub for s in owner_shares.body)

    non_admin_put = ctx.request(
        "PUT",
        f"/api/v1/catalogs/{_seg(managed_id)}",
        token=target.id_token,
        body={"catalogName": "Blocked", "products": [{"productName": "X", "priceCents": 100}]},
    )
    assert non_admin_put.status == 403 and non_admin_put.body["errorCode"] == "FORBIDDEN"
    non_admin_del = ctx.request("DELETE", f"/api/v1/catalogs/{_seg(managed_id)}", token=target.id_token)
    assert non_admin_del.status == 403 and non_admin_del.body["errorCode"] == "FORBIDDEN"

    admin_no_mfa = ctx.make_user(groups=("ADMIN",), totp=False)
    no_mfa_put = ctx.request(
        "PUT",
        f"/api/v1/catalogs/{_seg(managed_id)}",
        token=admin_no_mfa.id_token,
        body={"catalogName": "No MFA", "products": [{"productName": "X", "priceCents": 100}]},
    )
    assert no_mfa_put.status == 403 and no_mfa_put.body["errorCode"] == "MFA_REQUIRED"
    no_mfa_del = ctx.request("DELETE", f"/api/v1/catalogs/{_seg(managed_id)}", token=admin_no_mfa.id_token)
    assert no_mfa_del.status == 403 and no_mfa_del.body["errorCode"] == "MFA_REQUIRED"

    co_admin = ctx.make_user(groups=("ADMIN",), totp=True)
    co_admin_put = ctx.request(
        "PUT",
        f"/api/v1/catalogs/{_seg(managed_id)}",
        token=co_admin.id_token,
        body={
            "catalogName": "Co-Admin Updated",
            "isPublic": True,
            "products": [{"productName": "Managed Bar", "priceCents": 350, "sortOrder": 0}],
        },
    )
    assert co_admin_put.status == 200, co_admin_put.raw
    assert "isPublicStr" not in co_admin_put.body
    assert co_admin_put.body["catalogName"] == "Co-Admin Updated"
    co_admin_del = ctx.request("DELETE", f"/api/v1/catalogs/{_seg(managed_id)}", token=co_admin.id_token)
    assert co_admin_del.status == 200, co_admin_del.raw
    assert co_admin_del.body["deleted"] is True

    reset = ctx.request(
        "POST", "/api/v1/admin/users/reset-password", token=admin_headers_token, body={"email": target.email}
    )
    assert reset.status == 200, reset.raw
    assert reset.body is True


@security_contract(
    "POST /api/v1/admin/users/{accountId}/delete-orders",
    "POST /api/v1/admin/users/{accountId}/delete-campaigns",
    "POST /api/v1/admin/users/{accountId}/delete-shares",
    "POST /api/v1/admin/users/{accountId}/delete-profiles",
    "POST /api/v1/admin/users/{accountId}/purge",
)
def test_admin_five_step_purge_preserves_catalogs(ctx: LiveContext, admin_mfa: LiveUser) -> None:
    admin_token = admin_mfa.id_token
    victim = ctx.make_user()
    other_user = ctx.make_user()

    victim_catalog = ctx.create_catalog(victim, products=[{"productName": "Keepsake", "priceCents": 700}])
    vcid = victim_catalog["catalogId"]
    profile1 = ctx.create_profile(victim, sellerName="Purge One")
    profile2 = ctx.create_profile(victim, sellerName="Purge Two")
    pid1 = profile1["profileId"]
    campaign = ctx.create_campaign(victim, pid1, vcid)
    camp_id = campaign["campaignId"]
    order = ctx.request(
        "POST",
        f"/api/v1/campaigns/{_seg(camp_id)}/orders",
        token=victim.id_token,
        body={
            "customerName": "Buyer X",
            "orderDate": "2026-12-26",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": victim_catalog["products"][0]["productId"], "quantity": 2}],
        },
    )
    assert order.status == 201, order.raw
    ctx.share_profile(victim, pid1, other_user.email, ["READ"])
    invite = ctx.request(
        "POST", f"/api/v1/profiles/{_seg(pid1)}/invites", token=victim.id_token, body={"permissions": ["READ"]}
    )
    assert invite.status == 201
    ctx.invite_codes.add(invite.body["inviteCode"])

    pre_profiles = ctx.request("GET", f"/api/v1/admin/users/{victim.sub}/profiles", token=admin_token)
    assert pre_profiles.status == 200
    profile_ids = sorted(p["profileId"] for p in pre_profiles.body)
    assert profile_ids == sorted([pid1, profile2["profileId"]])

    step1 = ctx.request("POST", f"/api/v1/admin/users/{victim.sub}/delete-orders", token=admin_token, body={})
    assert step1.status == 200 and isinstance(step1.body, int) and step1.body >= 1, step1.raw
    orders_after = ctx.request("GET", f"/api/v1/campaigns/{_seg(camp_id)}/orders", token=victim.id_token)
    assert orders_after.status == 200 and orders_after.body["orders"] == []

    step2 = ctx.request("POST", f"/api/v1/admin/users/{victim.sub}/delete-campaigns", token=admin_token, body={})
    assert step2.status == 200 and isinstance(step2.body, int) and step2.body >= 1, step2.raw
    assert ctx.table("campaigns").get_item(Key={"profileId": pid1, "campaignId": camp_id}).get("Item") is None

    step3 = ctx.request("POST", f"/api/v1/admin/users/{victim.sub}/delete-shares", token=admin_token, body={})
    assert step3.status == 200 and isinstance(step3.body, int) and step3.body >= 1, step3.raw
    remaining_shares = _query_all(ctx.table("shares"), KeyConditionExpression=Key("profileId").eq(pid1))
    assert remaining_shares == []

    step4 = ctx.request("POST", f"/api/v1/admin/users/{victim.sub}/delete-profiles", token=admin_token, body={})
    assert step4.status == 200 and isinstance(step4.body, int) and step4.body >= 2, step4.raw
    post_profiles = ctx.request("GET", f"/api/v1/admin/users/{victim.sub}/profiles", token=admin_token)
    assert post_profiles.status == 200 and post_profiles.body == []

    step5 = ctx.request(
        "POST",
        f"/api/v1/admin/users/{victim.sub}/purge",
        token=admin_token,
        body={"profileIds": profile_ids},
    )
    assert step5.status == 200 and step5.body is True, step5.raw

    _assert_cognito_absent(ctx.cognito, ctx.stack["user_pool_id"], victim.sub)
    assert ctx.table("accounts").get_item(Key={"accountId": victim.account_id}).get("Item") is None

    surviving_catalog = ctx.table("catalogs").get_item(Key={"catalogId": vcid}).get("Item")
    assert surviving_catalog is not None, "User catalog was deleted by admin purge; catalogs must be preserved"
    assert not surviving_catalog.get("isDeleted")


@security_contract(
    "DELETE /api/ui/account/delete",
    "DELETE /api/v1/account/delete",
)
def test_sole_unit_admin_guards_and_self_account_deletion(ctx: LiveContext, admin_mfa: LiveUser) -> None:
    pool_id = ctx.stack["user_pool_id"]
    user_a = ctx.make_user()
    user_b = ctx.make_user()

    pk_a = ctx.seed_sole_admin_unit(user_a)
    pk_b = ctx.seed_sole_admin_unit(user_b)
    cat_b = ctx.create_catalog(user_b, products=[{"productName": "Bar", "priceCents": 200}])
    prof_b = ctx.create_profile(user_b, sellerName="Guarded Scout")
    camp_b = ctx.create_campaign(user_b, prof_b["profileId"], cat_b["catalogId"])
    order_b = ctx.request(
        "POST",
        f"/api/v1/campaigns/{_seg(camp_b['campaignId'])}/orders",
        token=user_b.id_token,
        body={
            "customerName": "Keep Me",
            "orderDate": "2026-12-26",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": cat_b["products"][0]["productId"], "quantity": 1}],
        },
    )
    assert order_b.status == 201, order_b.raw

    del_a_guarded = ctx.request("DELETE", "/api/v1/account/delete", token=user_a.id_token)
    assert del_a_guarded.status == 409, del_a_guarded.raw
    assert del_a_guarded.body["errorCode"] == "CONFLICT"
    assert del_a_guarded.body["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"

    del_b_guarded = ctx.request("DELETE", "/api/ui/account/delete", token=user_b.id_token)
    assert del_b_guarded.status == 409, del_b_guarded.raw
    assert del_b_guarded.body["errorCode"] == "CONFLICT"
    assert del_b_guarded.body["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"

    step1_guarded = ctx.request(
        "POST", f"/api/v1/admin/users/{user_b.sub}/delete-orders", token=admin_mfa.id_token, body={}
    )
    assert step1_guarded.status == 409, step1_guarded.raw
    assert step1_guarded.body["errorCode"] == "CONFLICT"
    assert step1_guarded.body["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"
    assert (
        ctx.table("orders")
        .get_item(Key={"campaignId": camp_b["campaignId"], "orderId": order_b.body["orderId"]})
        .get("Item")
        is not None
    )
    assert (
        ctx.table("campaigns")
        .get_item(Key={"profileId": prof_b["profileId"], "campaignId": camp_b["campaignId"]})
        .get("Item")
        is not None
    )
    assert (
        ctx.table("profiles")
        .get_item(Key={"ownerAccountId": user_b.account_id, "profileId": prof_b["profileId"]})
        .get("Item")
        is not None
    )

    purge_b_guarded = ctx.request(
        "POST",
        f"/api/v1/admin/users/{user_b.sub}/purge",
        token=admin_mfa.id_token,
        body={"profileIds": []},
    )
    assert purge_b_guarded.status == 409, purge_b_guarded.raw
    assert purge_b_guarded.body["errorCode"] == "CONFLICT"
    assert purge_b_guarded.body["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"

    for u in (user_a, user_b):
        _assert_cognito_present(ctx.cognito, pool_id, u.sub)
        assert ctx.table("accounts").get_item(Key={"accountId": u.account_id}).get("Item") is not None
        still_me = ctx.request("GET", "/api/v1/account/me", token=u.id_token)
        assert still_me.status == 200

    ctx.remove_unit_rows(pk_b)
    purge_empty_ids = ctx.request(
        "POST",
        f"/api/v1/admin/users/{user_b.sub}/purge",
        token=admin_mfa.id_token,
        body={"profileIds": []},
    )
    assert purge_empty_ids.status == 409, purge_empty_ids.raw
    assert purge_empty_ids.body["errorCode"] == "CONFLICT"
    _assert_cognito_present(ctx.cognito, pool_id, user_b.sub)
    assert ctx.table("accounts").get_item(Key={"accountId": user_b.account_id}).get("Item") is not None
    assert (
        ctx.table("profiles")
        .get_item(Key={"ownerAccountId": user_b.account_id, "profileId": prof_b["profileId"]})
        .get("Item")
        is not None
    )

    del_b_ok = ctx.request("DELETE", "/api/ui/account/delete", token=user_b.id_token)
    assert del_b_ok.status == 200 and del_b_ok.body["deleted"] is True, del_b_ok.raw
    _assert_cognito_absent(ctx.cognito, pool_id, user_b.sub)
    assert ctx.table("accounts").get_item(Key={"accountId": user_b.account_id}).get("Item") is None

    ctx.remove_unit_rows(pk_a)
    del_a_ok = ctx.request("DELETE", "/api/v1/account/delete", token=user_a.id_token)
    assert del_a_ok.status == 200 and del_a_ok.body["deleted"] is True, del_a_ok.raw
    _assert_cognito_absent(ctx.cognito, pool_id, user_a.sub)
    assert ctx.table("accounts").get_item(Key={"accountId": user_a.account_id}).get("Item") is None


def test_public_order_stamps_active_unit_origin(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    catalog = ctx.create_catalog(owner, products=[{"productName": "Unit Popcorn", "priceCents": 1000}])
    prod_id = catalog["products"][0]["productId"]
    profile = ctx.create_profile(owner, sellerName="Joined Seller")
    campaign = ctx.create_campaign(owner, profile["profileId"], catalog["catalogId"], name="Joined Sale")
    cid = campaign["campaignId"]
    share_token = ctx.enable_public_orders(owner, cid)

    unit_id = f"UNIT#{uuid.uuid4()}"
    uc_id = f"UC#{uuid.uuid4()}"
    join_pk = f"CAMPAIGN_JOIN#{cid}"
    member_sk = f"MEMBER#{profile['profileId']}"
    ctx.table("units").put_item(
        Item={
            "pk": join_pk,
            "sk": "GUARD",
            "activeUnitCampaignId": uc_id,
            "profileId": profile["profileId"],
        }
    )
    ctx.table("units").put_item(Item={"pk": uc_id, "sk": "METADATA", "unitId": unit_id, "isActive": True})
    ctx.table("units").put_item(Item={"pk": uc_id, "sk": member_sk, "status": "ACTIVE", "campaignId": cid})
    ctx.unit_keys.add((join_pk, "GUARD"))
    ctx.unit_keys.add((uc_id, "METADATA"))
    ctx.unit_keys.add((uc_id, member_sk))

    created = ctx.request(
        "POST",
        f"/api/public/offers/{_seg(cid)}/{share_token}/orders",
        body={
            "acknowledgementsAccepted": True,
            "firstName": "Unit",
            "lastName": "Buyer",
            "phone": "3035550199",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": prod_id, "quantity": 1}],
        },
        csrf=False,
    )
    assert created.status == 201, created.raw
    stored = ctx.table("orders").get_item(Key={"campaignId": cid, "orderId": created.body["orderId"]}).get("Item")
    assert stored is not None
    assert stored["unitId"] == unit_id
    assert stored["unitCampaignId"] == uc_id
    assert stored["fulfillments"] == []
