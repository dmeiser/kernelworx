#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import shlex
import struct
import subprocess
import time
import urllib.parse
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parents[1]
FLOCI_ENV_DIR = REPO_ROOT / "tofu" / "application" / "environments" / "floci"
DEFAULT_ENDPOINT = "http://localhost:4566"
DEFAULT_BASE_URL = "http://localhost:4173"
DEFAULT_EXPORTS_BUCKET = "kernelworx-exports-ue1-floci"
REGION = "us-east-1"
EMAIL_SEARCH_KEY = "EMAIL"
TOTP_CACHE_FILE = Path(os.environ.get("E2E_FLOCI_TOTP_CACHE_FILE", "/tmp/kernelworx-e2e-floci-totp.json"))

_TABLE_DEFAULTS: dict[str, str] = {
    "accounts": "kernelworx-accounts-ue1-floci",
    "campaigns": "kernelworx-campaigns-ue1-floci",
    "catalogs": "kernelworx-catalogs-ue1-floci",
    "invites": "kernelworx-invites-ue1-floci",
    "orders": "kernelworx-orders-ue1-floci",
    "profiles": "kernelworx-profiles-ue1-floci",
    "public_order_throttles": "kernelworx-public-order-throttles-ue1-floci",
    "shares": "kernelworx-shares-ue1-floci",
    "unit_campaign_ledger": "kernelworx-unit-campaign-ledger-ue1-floci",
    "units": "kernelworx-units-ue1-floci",
}


@dataclass(frozen=True)
class UserSpec:
    label: str
    email: str
    default_password: str
    password_env: str
    is_admin: bool = False
    with_totp: bool = False


USER_SPECS: tuple[UserSpec, ...] = (
    UserSpec("owner", "owner@e2e.local", "E2eFloci!Owner2026", "TEST_OWNER_PASSWORD", is_admin=True, with_totp=True),
    UserSpec("contributor", "contributor@e2e.local", "E2eFloci!Contrib2026", "TEST_CONTRIBUTOR_PASSWORD"),
    UserSpec("readonly", "readonly@e2e.local", "E2eFloci!ReadOnly2026", "TEST_READONLY_PASSWORD"),
    UserSpec("smoke", "smoke@e2e.local", "E2eFloci!Smoke2026", "TEST_SMOKE_PASSWORD"),
)


def _password_for(spec: UserSpec) -> str:
    return os.environ.get(spec.password_env) or spec.default_password


def _boto3_kwargs(endpoint: str) -> dict[str, str]:
    return {
        "endpoint_url": endpoint,
        "region_name": REGION,
        "aws_access_key_id": "test",
        "aws_secret_access_key": "test",
    }


def _totp_code(secret: str) -> str:
    normalized = secret.upper() + "=" * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(normalized, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", int(time.time() // 30)), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{value:06d}"


def _extract_outputs(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    return {key: entry.get("value") for key, entry in payload.items() if isinstance(entry, dict) and "value" in entry}


def _tofu_outputs() -> dict[str, Any]:
    try:
        proc = subprocess.run(
            ["tofu", f"-chdir={FLOCI_ENV_DIR}", "output", "-json"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    except OSError, subprocess.TimeoutExpired:
        return {}
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    try:
        return _extract_outputs(json.loads(proc.stdout))
    except ValueError:
        return {}


def _state_outputs(state_path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(state_path.read_text())
    except OSError, ValueError:
        return {}
    return _extract_outputs(raw.get("outputs"))


def _candidate_state_files() -> list[Path]:
    paths: set[Path] = set()
    local_state = FLOCI_ENV_DIR / "terraform.tfstate"
    if local_state.is_file():
        paths.add(local_state)
    # Worktree-local backends keep state in sibling checkouts; prefer the freshest one.
    paths.update(REPO_ROOT.parent.glob("*/tofu/application/environments/floci/terraform.tfstate"))
    return sorted((p for p in paths if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)


def _pool_exists(cognito: Any, pool_id: str) -> bool:
    try:
        cognito.describe_user_pool(UserPoolId=pool_id)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("ResourceNotFoundException", "NotFoundException"):
            return False
        raise
    return True


def _client_id_for_pool(cognito: Any, pool_id: str) -> str:
    clients = cognito.list_user_pool_clients(UserPoolId=pool_id, MaxResults=50).get("UserPoolClients", [])
    if not clients:
        raise RuntimeError(f"No Cognito app clients found on Floci pool {pool_id}")
    preferred = next((c for c in clients if c.get("ClientName") == "KernelWorx-Web"), clients[0])
    return str(preferred["ClientId"])


def _table_names(raw: Any) -> dict[str, str]:
    tables = dict(_TABLE_DEFAULTS)
    if isinstance(raw, dict):
        tables.update({k: str(v) for k, v in raw.items() if isinstance(v, str) and v})
    return tables


def _outputs_complete(outputs: dict[str, Any], cognito: Any) -> bool:
    pool_id = outputs.get("cognito_user_pool_id")
    client_id = outputs.get("cognito_client_id")
    if not pool_id or not client_id or not _pool_exists(cognito, str(pool_id)):
        return False
    outputs.setdefault("table_names", {})
    return True


def resolve_stack(cognito: Any) -> dict[str, Any]:
    from_tofu = _tofu_outputs()
    if _outputs_complete(from_tofu, cognito):
        return _normalize_stack(from_tofu, cognito)

    for state_file in _candidate_state_files():
        candidate = _state_outputs(state_file)
        if _outputs_complete(candidate, cognito):
            return _normalize_stack(candidate, cognito)

    pools = cognito.list_user_pools(MaxResults=50).get("UserPools", [])
    if not pools:
        raise RuntimeError("No Cognito user pools exist on Floci; apply the floci tofu stack first")
    chosen = next((p for p in pools if "floci" in str(p.get("Name", "")).lower()), pools[0])
    pool_id = str(chosen["Id"])
    return {
        "pool_id": pool_id,
        "client_id": _client_id_for_pool(cognito, pool_id),
        "tables": dict(_TABLE_DEFAULTS),
        "rest_api_id": "",
        "exports_bucket": os.environ.get("EXPORTS_BUCKET") or DEFAULT_EXPORTS_BUCKET,
    }


def _normalize_stack(outputs: dict[str, Any], cognito: Any) -> dict[str, Any]:
    pool_id = str(outputs["cognito_user_pool_id"])
    client_id = str(outputs.get("cognito_client_id") or _client_id_for_pool(cognito, pool_id))
    return {
        "pool_id": pool_id,
        "client_id": client_id,
        "tables": _table_names(outputs.get("table_names")),
        "rest_api_id": str(outputs.get("rest_api_id") or ""),
        "exports_bucket": str(
            outputs.get("exports_bucket") or os.environ.get("EXPORTS_BUCKET") or DEFAULT_EXPORTS_BUCKET
        ),
    }


def _query_partition(table: Any, **kwargs: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    last_key: dict[str, Any] | None = None
    while True:
        if last_key is not None:
            kwargs["ExclusiveStartKey"] = last_key
        response = table.query(**kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return items


def _find_user(cognito: Any, pool_id: str, email: str) -> dict[str, Any] | None:
    try:
        return dict(cognito.admin_get_user(UserPoolId=pool_id, Username=email))
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("UserNotFoundException", "ResourceNotFoundException"):
            return None
        raise


def _create_user(cognito: Any, pool_id: str, email: str) -> tuple[str, str]:
    created = cognito.admin_create_user(
        UserPoolId=pool_id,
        Username=email,
        UserAttributes=[
            {"Name": "email", "Value": email},
            {"Name": "email_verified", "Value": "true"},
        ],
        MessageAction="SUPPRESS",
    )["User"]
    username = str(created["Username"])
    sub = next((str(a["Value"]) for a in created["Attributes"] if a["Name"] == "sub"), "")
    return username, sub


def _ensure_cognito_user(cognito: Any, pool_id: str, spec: UserSpec, password: str) -> tuple[str, str]:
    existing = _find_user(cognito, pool_id, spec.email)
    if existing is None:
        username, sub = _create_user(cognito, pool_id, spec.email)
    else:
        username = str(existing["Username"])
        sub = next((str(a["Value"]) for a in existing["UserAttributes"] if a["Name"] == "sub"), "")
    cognito.admin_set_user_password(
        UserPoolId=pool_id,
        Username=username,
        Password=password,
        Permanent=True,
    )
    return username, sub


def _ensure_admin_group(cognito: Any, pool_id: str, username: str) -> None:
    try:
        cognito.create_group(UserPoolId=pool_id, GroupName="ADMIN")
    except ClientError as exc:
        if "Exists" not in exc.response.get("Error", {}).get("Code", ""):
            raise
    cognito.admin_add_user_to_group(UserPoolId=pool_id, Username=username, GroupName="ADMIN")


def _password_auth(cognito: Any, pool_id: str, client_id: str, email: str, password: str) -> dict[str, Any]:
    return dict(
        cognito.admin_initiate_auth(
            UserPoolId=pool_id,
            ClientId=client_id,
            AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": password},
        )
    )


_TOTP_REJECT_CODES = frozenset(
    {
        "CodeMismatchException",
        "ExpiredCodeException",
        "NotAuthorizedException",
        "EnableSoftwareTokenMFAException",
    }
)


def _wait_for_next_totp_window() -> None:
    if os.environ.get("SKIP_TOTP_WINDOW_WAIT") == "1":
        return
    now = time.time()
    remaining = (int(now // 30) + 1) * 30 - now + 0.1
    if remaining > 0:
        time.sleep(remaining)


def _respond_totp(cognito: Any, client_id: str, session: str, email: str, secret: str) -> str | None:
    try:
        result = cognito.respond_to_auth_challenge(
            ChallengeName="SOFTWARE_TOKEN_MFA",
            ClientId=client_id,
            Session=session,
            ChallengeResponses={"USERNAME": email, "SOFTWARE_TOKEN_MFA_CODE": _totp_code(secret)},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in _TOTP_REJECT_CODES:
            return None
        raise
    auth_result = result.get("AuthenticationResult") or {}
    token = auth_result.get("AccessToken")
    return str(token) if token else None


def _load_cached_secret(pool_id: str) -> str:
    try:
        data = json.loads(TOTP_CACHE_FILE.read_text())
    except OSError, ValueError:
        return ""
    value = data.get(pool_id, "") if isinstance(data, dict) else ""
    return str(value) if value else ""


def _save_cached_secret(pool_id: str, secret: str) -> None:
    data: dict[str, str] = {}
    try:
        raw = json.loads(TOTP_CACHE_FILE.read_text())
        if isinstance(raw, dict):
            data = {str(k): str(v) for k, v in raw.items()}
    except OSError, ValueError:
        pass
    if secret:
        data[pool_id] = secret
    else:
        data.pop(pool_id, None)
    TOTP_CACHE_FILE.write_text(json.dumps(data))
    TOTP_CACHE_FILE.chmod(0o600)


def _enroll_fresh_totp(cognito: Any, pool_id: str, username: str, access_token: str) -> str:
    secret = str(cognito.associate_software_token(AccessToken=access_token)["SecretCode"])
    verified = False
    for _ in range(4):
        result = cognito.verify_software_token(AccessToken=access_token, UserCode=_totp_code(secret))
        if result.get("Status") == "SUCCESS":
            verified = True
            break
        time.sleep(1.1)
    if not verified:
        raise RuntimeError(f"TOTP verification failed for {username} on Floci")
    cognito.admin_set_user_mfa_preference(
        UserPoolId=pool_id,
        Username=username,
        SoftwareTokenMfaSettings={"Enabled": True, "PreferredMfa": True},
    )
    _wait_for_next_totp_window()
    return secret


def _ensure_owner_totp(
    cognito: Any,
    ddb: Any,
    tables: dict[str, str],
    pool_id: str,
    client_id: str,
    username: str,
    email: str,
    password: str,
    sub: str,
) -> tuple[str, str, str]:
    auth = _password_auth(cognito, pool_id, client_id, email, password)
    access_token = (auth.get("AuthenticationResult") or {}).get("AccessToken")

    if not access_token and auth.get("ChallengeName") == "SOFTWARE_TOKEN_MFA":
        session = str(auth.get("Session") or "")
        candidates = [s for s in (os.environ.get("TEST_OWNER_TOTP_SECRET", ""), _load_cached_secret(pool_id)) if s]
        for candidate in candidates:
            token = _respond_totp(cognito, client_id, session, email, candidate)
            if token:
                cognito.admin_set_user_mfa_preference(
                    UserPoolId=pool_id,
                    Username=username,
                    SoftwareTokenMfaSettings={"Enabled": True, "PreferredMfa": True},
                )
                _save_cached_secret(pool_id, candidate)
                _wait_for_next_totp_window()
                return candidate, username, sub

        # Stale or unknown device state: recreate cleanly so enrollment is deterministic.
        cleanup_dynamodb_users(ddb, tables, [email], delete_accounts=True)
        cognito.admin_delete_user(UserPoolId=pool_id, Username=username)
        username, sub = _create_user(cognito, pool_id, email)
        cognito.admin_set_user_password(
            UserPoolId=pool_id,
            Username=username,
            Password=password,
            Permanent=True,
        )
        auth = _password_auth(cognito, pool_id, client_id, email, password)
        access_token = (auth.get("AuthenticationResult") or {}).get("AccessToken")

    if not access_token:
        raise RuntimeError(f"Could not obtain an access token to enroll TOTP for {email}")
    secret = _enroll_fresh_totp(cognito, pool_id, username, str(access_token))
    _save_cached_secret(pool_id, secret)
    return secret, username, sub


def _account_key(sub: str) -> str:
    return sub if sub.startswith("ACCOUNT#") else f"ACCOUNT#{sub}"


def _ensure_account_row(accounts: Any, email: str, sub: str) -> None:
    existing = _query_partition(accounts, IndexName="email-index", KeyConditionExpression=Key("email").eq(email))
    if existing:
        return
    now = datetime.now(UTC).isoformat()
    accounts.put_item(
        Item={
            "accountId": _account_key(sub),
            "email": email,
            "emailSearchKey": EMAIL_SEARCH_KEY,
            "givenName": "",
            "familyName": "",
            "city": "",
            "state": "",
            "unitType": "",
            "preferences": {"paymentMethods": []},
            "createdAt": now,
            "updatedAt": now,
        }
    )


def _delete_s3_prefix(s3_client: Any, bucket: str, prefix: str) -> None:
    token: str | None = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        try:
            resp = s3_client.list_objects_v2(**kwargs)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "NoSuchBucket":
                return
            raise
        for obj in resp.get("Contents", []):
            s3_client.delete_object(Bucket=bucket, Key=obj["Key"])
        if not resp.get("IsTruncated"):
            return
        token = resp.get("NextContinuationToken")
        if not token:
            return


def _delete_unit_campaign_tree(uc_id: str, fallback_join_code: str, units: Any, ledger: Any) -> None:
    join_codes: set[str] = {fallback_join_code} if fallback_join_code else set()
    uc_meta = units.get_item(Key={"pk": uc_id, "sk": "METADATA"}).get("Item")
    if uc_meta and uc_meta.get("joinCode"):
        join_codes.add(str(uc_meta["joinCode"]))
    for join_code in join_codes:
        units.delete_item(Key={"pk": f"JOIN#{join_code}", "sk": "POINTER"})
    for uc_item in _query_partition(units, KeyConditionExpression=Key("pk").eq(uc_id)):
        if str(uc_item["sk"]).startswith("MEMBER#") and uc_item.get("campaignId"):
            units.delete_item(Key={"pk": f"CAMPAIGN_JOIN#{uc_item['campaignId']}", "sk": "GUARD"})
        units.delete_item(Key={"pk": uc_item["pk"], "sk": uc_item["sk"]})
    for row in _query_partition(ledger, KeyConditionExpression=Key("pk").eq(uc_id)):
        ledger.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})


def _delete_unit_tree(unit_id: str, units: Any, ledger: Any, s3_client: Any, exports_bucket: str) -> None:
    for item in _query_partition(units, KeyConditionExpression=Key("pk").eq(unit_id)):
        sk = str(item["sk"])
        if sk.startswith("INVITE#") and item.get("inviteCode"):
            units.delete_item(Key={"pk": f"INVITE#{item['inviteCode']}", "sk": "POINTER"})
        elif sk.startswith("CAMPAIGN#") and item.get("unitCampaignId"):
            _delete_unit_campaign_tree(str(item["unitCampaignId"]), str(item.get("joinCode") or ""), units, ledger)
        units.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
    if s3_client is not None and exports_bucket:
        _delete_s3_prefix(s3_client, exports_bucket, f"payment-qr-codes/units/{unit_id.removeprefix('UNIT#')}/")


def _delete_profile_unit_dependents(profile_id: str, units: Any, ledger: Any) -> None:
    for member in _query_partition(
        units,
        IndexName="profileId-unitCampaignId-index",
        KeyConditionExpression=Key("profileId").eq(profile_id),
    ):
        if member.get("campaignId"):
            units.delete_item(Key={"pk": f"CAMPAIGN_JOIN#{member['campaignId']}", "sk": "GUARD"})
        units.delete_item(Key={"pk": member["pk"], "sk": member["sk"]})
    for row in _query_partition(
        ledger,
        IndexName="profileId-sk-index",
        KeyConditionExpression=Key("profileId").eq(profile_id),
    ):
        ledger.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})


def _delete_profile_dependents(
    profile_id: str,
    shares: Any,
    invites: Any,
    campaigns: Any,
    orders: Any,
    units: Any,
) -> None:
    for share in _query_partition(shares, KeyConditionExpression=Key("profileId").eq(profile_id)):
        shares.delete_item(Key={"profileId": share["profileId"], "targetAccountId": share["targetAccountId"]})
    for invite in _query_partition(
        invites,
        IndexName="profileId-index",
        KeyConditionExpression=Key("profileId").eq(profile_id),
    ):
        invites.delete_item(Key={"inviteCode": invite["inviteCode"]})
    for campaign in _query_partition(campaigns, KeyConditionExpression=Key("profileId").eq(profile_id)):
        campaign_id = campaign["campaignId"]
        units.delete_item(Key={"pk": f"CAMPAIGN_JOIN#{campaign_id}", "sk": "GUARD"})
        for order in _query_partition(orders, KeyConditionExpression=Key("campaignId").eq(campaign_id)):
            orders.delete_item(Key={"campaignId": order["campaignId"], "orderId": order["orderId"]})
        campaigns.delete_item(Key={"profileId": campaign["profileId"], "campaignId": campaign_id})


def _delete_e2e_catalogs(ddb: Any, tables: dict[str, str], account_ids: set[str]) -> None:
    catalogs = ddb.Table(tables["catalogs"])
    for flag in ("true", "false"):
        for item in _query_partition(
            catalogs,
            IndexName="isPublic-createdAt-index",
            KeyConditionExpression=Key("isPublicStr").eq(flag),
        ):
            catalog_id = str(item.get("catalogId", ""))
            catalog_name = str(item.get("catalogName", ""))
            owner_id = str(item.get("ownerAccountId", ""))
            is_e2e_catalog = (
                owner_id in account_ids
                or catalog_id.startswith("CATALOG#e2e-managed-smoke-")
                or catalog_name.startswith("E2E ")
            )
            if catalog_id and is_e2e_catalog:
                catalogs.delete_item(Key={"catalogId": catalog_id})


def _revoke_shared_unit_admin_grant(units: Any, unit_id: str, account_id: str) -> None:
    client = units.meta.client
    try:
        client.transact_write_items(
            TransactItems=[
                {
                    "Delete": {
                        "TableName": units.name,
                        "Key": {"pk": {"S": unit_id}, "sk": {"S": f"GRANT#{account_id}"}},
                        "ConditionExpression": "attribute_exists(pk)",
                    }
                },
                {
                    "Update": {
                        "TableName": units.name,
                        "Key": {"pk": {"S": unit_id}, "sk": {"S": "METADATA"}},
                        "UpdateExpression": "SET adminCount = adminCount - :one, version = version + :one",
                        "ConditionExpression": "adminCount > :one",
                        "ExpressionAttributeValues": {":one": {"N": "1"}},
                    }
                },
            ]
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        grant = units.get_item(Key={"pk": unit_id, "sk": f"GRANT#{account_id}"}, ConsistentRead=True).get("Item")
        if grant is not None:
            raise RuntimeError(f"Could not revoke admin grant for {account_id} on shared unit {unit_id}") from exc


def cleanup_dynamodb_users(
    ddb: Any,
    tables: dict[str, str],
    emails: list[str],
    *,
    delete_accounts: bool,
    s3_client: Any = None,
    exports_bucket: str = "",
) -> None:
    accounts = ddb.Table(tables["accounts"])
    profiles = ddb.Table(tables["profiles"])
    campaigns = ddb.Table(tables["campaigns"])
    orders = ddb.Table(tables["orders"])
    shares = ddb.Table(tables["shares"])
    invites = ddb.Table(tables["invites"])
    units = ddb.Table(tables["units"])
    ledger = ddb.Table(tables["unit_campaign_ledger"])
    throttles = ddb.Table(tables["public_order_throttles"])
    utc_hour = datetime.now(UTC).strftime("%Y-%m-%dT%H")

    account_items: dict[str, dict[str, Any]] = {}
    for email in emails:
        for item in _query_partition(accounts, IndexName="email-index", KeyConditionExpression=Key("email").eq(email)):
            if item.get("accountId"):
                account_items[str(item["accountId"])] = item

    unit_ids: set[str] = set()
    for account_id in account_items:
        for grant in _query_partition(
            units,
            IndexName="accountId-unitId-index",
            KeyConditionExpression=Key("accountId").eq(account_id),
        ):
            if grant.get("unitId"):
                unit_ids.add(str(grant["unitId"]))
    for unit_id in unit_ids:
        meta = units.get_item(Key={"pk": unit_id, "sk": "METADATA"}).get("Item") or {}
        if meta.get("createdByAccountId") in account_items:
            _delete_unit_tree(unit_id, units, ledger, s3_client, exports_bucket)
        else:
            for account_id in account_items:
                _revoke_shared_unit_admin_grant(units, unit_id, account_id)

    for account_id, account_item in account_items.items():
        for share in _query_partition(
            shares,
            IndexName="targetAccountId-index",
            KeyConditionExpression=Key("targetAccountId").eq(account_id),
        ):
            shares.delete_item(Key={"profileId": share["profileId"], "targetAccountId": share["targetAccountId"]})

        prefs = dict(account_item.get("preferences") or {})
        prefs["paymentMethods"] = []
        accounts.update_item(
            Key={"accountId": account_id},
            UpdateExpression="SET preferences = :prefs",
            ExpressionAttributeValues={":prefs": prefs},
        )

        for profile in _query_partition(profiles, KeyConditionExpression=Key("ownerAccountId").eq(account_id)):
            _delete_profile_unit_dependents(profile["profileId"], units, ledger)
            _delete_profile_dependents(profile["profileId"], shares, invites, campaigns, orders, units)
            profiles.delete_item(Key={"ownerAccountId": profile["ownerAccountId"], "profileId": profile["profileId"]})

        throttles.delete_item(Key={"key": f"UNIT_INVITE_REDEMPTION#{account_id}#WINDOW#{utc_hour}"})

        if delete_accounts:
            accounts.delete_item(Key={"accountId": account_id})

    if delete_accounts:
        _delete_e2e_catalogs(ddb, tables, set(account_items.keys()))


def provision(endpoint: str, base_url: str) -> dict[str, str]:
    client_opts = _boto3_kwargs(endpoint)
    cognito = boto3.client("cognito-idp", **client_opts)
    ddb = boto3.resource("dynamodb", **client_opts)
    stack = resolve_stack(cognito)
    pool_id = stack["pool_id"]
    client_id = stack["client_id"]
    tables = stack["tables"]
    accounts = ddb.Table(tables["accounts"])

    env: dict[str, str] = {
        "E2E_BASE_URL": base_url,
        "AWS_ENDPOINT_URL": endpoint,
        "AWS_REGION": REGION,
        "TEST_REGION": REGION,
        "TEST_USER_POOL_ID": pool_id,
        "TEST_USER_POOL_CLIENT_ID": client_id,
        "CATALOGS_TABLE_NAME": tables["catalogs"],
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "FLOCI_ENDPOINT_URL": endpoint,
    }
    if stack["rest_api_id"]:
        env["FLOCI_REST_API_ID"] = stack["rest_api_id"]
    if stack["exports_bucket"]:
        env["EXPORTS_BUCKET"] = stack["exports_bucket"]
    for logical, table_name in tables.items():
        env[f"{logical.upper()}_TABLE_NAME"] = table_name

    for spec in USER_SPECS:
        password = _password_for(spec)
        username, sub = _ensure_cognito_user(cognito, pool_id, spec, password)
        if spec.with_totp:
            secret, username, sub = _ensure_owner_totp(
                cognito, ddb, tables, pool_id, client_id, username, spec.email, password, sub
            )
            env["TEST_OWNER_TOTP_SECRET"] = secret
        if spec.is_admin:
            _ensure_admin_group(cognito, pool_id, username)
        _ensure_account_row(accounts, spec.email, sub)
        env[spec.password_env] = password
        env[f"TEST_{spec.label.upper()}_EMAIL"] = spec.email

    ordered_keys = [
        "E2E_BASE_URL",
        "AWS_ENDPOINT_URL",
        "AWS_REGION",
        "TEST_REGION",
        "TEST_USER_POOL_ID",
        "TEST_USER_POOL_CLIENT_ID",
        "CATALOGS_TABLE_NAME",
        "TEST_OWNER_EMAIL",
        "TEST_OWNER_PASSWORD",
        "TEST_OWNER_TOTP_SECRET",
        "TEST_CONTRIBUTOR_EMAIL",
        "TEST_CONTRIBUTOR_PASSWORD",
        "TEST_READONLY_EMAIL",
        "TEST_READONLY_PASSWORD",
        "TEST_SMOKE_EMAIL",
        "TEST_SMOKE_PASSWORD",
    ]
    ordered = {key: env[key] for key in ordered_keys}
    ordered.update({k: v for k, v in sorted(env.items()) if k not in ordered})
    return ordered


def cleanup(endpoint: str) -> None:
    client_opts = _boto3_kwargs(endpoint)
    cognito = boto3.client("cognito-idp", **client_opts)
    ddb = boto3.resource("dynamodb", **client_opts)
    s3 = boto3.client("s3", **client_opts)
    stack = resolve_stack(cognito)
    pool_id = stack["pool_id"]
    emails = [spec.email for spec in USER_SPECS]

    for spec in USER_SPECS:
        existing = _find_user(cognito, pool_id, spec.email)
        if existing is None:
            continue
        try:
            cognito.admin_delete_user(UserPoolId=pool_id, Username=str(existing["Username"]))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "UserNotFoundException":
                raise

    cleanup_dynamodb_users(
        ddb,
        stack["tables"],
        emails,
        delete_accounts=True,
        s3_client=s3,
        exports_bucket=stack["exports_bucket"],
    )
    _save_cached_secret(pool_id, "")


def _default_endpoint() -> str:
    candidate = os.environ.get("FLOCI_ENDPOINT_URL") or os.environ.get("AWS_ENDPOINT_URL") or DEFAULT_ENDPOINT
    host = (urllib.parse.urlparse(candidate).hostname or "").lower()
    return candidate if host in ("localhost", "127.0.0.1", "::1") else DEFAULT_ENDPOINT


def main() -> int:
    parser = argparse.ArgumentParser(description="Provision or clean up KernelWorx E2E users on local Floci.")
    parser.add_argument("--env-out", type=Path, default=None)
    parser.add_argument("--cleanup", action="store_true")
    parser.add_argument("--endpoint", default=_default_endpoint())
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    args = parser.parse_args()

    if args.cleanup:
        cleanup(args.endpoint)
        print("Floci E2E users and DynamoDB records cleaned.")
        return 0

    env = provision(args.endpoint, args.base_url.rstrip("/"))
    if args.env_out:
        args.env_out.parent.mkdir(parents=True, exist_ok=True)
        lines = "\n".join(f"{key}={shlex.quote(value)}" for key, value in env.items()) + "\n"
        args.env_out.write_text(lines)
        args.env_out.chmod(0o600)
        print(f"Wrote Floci E2E environment to {args.env_out}")
    else:
        for key, value in env.items():
            print(f"export {key}={shlex.quote(value)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
