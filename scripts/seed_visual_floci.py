# cspell:ignore collab creds rtok
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.utils.cognito_filters import cognito_user_filter  # noqa: E402

FLOCI_ENV_DIR = REPO_ROOT / "tofu" / "application" / "environments" / "floci"
DEFAULT_ENDPOINT = "http://localhost:4566"
DEFAULT_EXPORTS_BUCKET = "kernelworx-exports-ue1-floci"
DEFAULT_STATE_DIR = "/tmp/kw-visual-state"
LOCAL_ORIGIN = "http://localhost:4173"
AWS_CREDS = {"aws_access_key_id": "test", "aws_secret_access_key": "test", "region_name": "us-east-1"}

TABLES = {
    "accounts": "kernelworx-accounts-ue1-floci",
    "campaigns": "kernelworx-campaigns-ue1-floci",
    "catalogs": "kernelworx-catalogs-ue1-floci",
    "invites": "kernelworx-invites-ue1-floci",
    "orders": "kernelworx-orders-ue1-floci",
    "profiles": "kernelworx-profiles-ue1-floci",
    "public-order-throttles": "kernelworx-public-order-throttles-ue1-floci",
    "shares": "kernelworx-shares-ue1-floci",
}

QR_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)

USER_EMAIL = "alex.scout@example.com"
ADMIN_EMAIL = "admin.kernel@example.com"
COLLAB_EMAIL = "casey.helper@example.com"
SEEDED_EMAILS = (USER_EMAIL, ADMIN_EMAIL, COLLAB_EMAIL)

SEEDED_PROFILE_IDS = ("PROFILE#prof-1", "PROFILE#prof-2", "PROFILE#prof-3")
SEEDED_ACCOUNT_IDS = ("ACCOUNT#acc-1",)
SEEDED_CAMPAIGN_KEYS = (
    ("PROFILE#prof-1", "CAMPAIGN#camp-1"),
    ("PROFILE#prof-1", "CAMPAIGN#camp-old"),
    ("PROFILE#prof-2", "CAMPAIGN#camp-2"),
)
SEEDED_CATALOG_IDS = ("CATALOG#cat-1", "CATALOG#cat-2")
SEEDED_ORDER_KEYS = (("CAMPAIGN#camp-old", "ORDER#camp-old#ord-rcpt"),)
SEEDED_INVITE_CODES = ("SCOUTINV1234",)
SEEDED_SHARE_TOKENS = ("tok-1",)

PRODUCTS: list[dict[str, Any]] = [
    {
        "productId": "PRODUCT#caramel",
        "productName": "Caramel Corn",
        "description": "Classic sweet caramel glaze popcorn tin.",
        "priceCents": 3000,
        "sortOrder": 1,
    },
    {
        "productId": "PRODUCT#butter",
        "productName": "Butter Popcorn",
        "description": "Microwave movie theater butter packs.",
        "priceCents": 2000,
        "sortOrder": 2,
    },
    {
        "productId": "PRODUCT#chocolate",
        "productName": "Chocolate Drizzle",
        "description": "Dark and milk chocolate drizzled kettle corn.",
        "priceCents": 2500,
        "sortOrder": 3,
    },
]

# Mode buckets for empty states:
#   empty-leaf      -> prof-1, camp-1, cat-1 (0 products), 0 orders/invites/shares/paymentMethods
#   empty-campaigns -> prof-1 only, 0 campaigns, 0 catalogs
#   empty-root      -> 0 owned profiles, 0 shared profiles, 0 campaigns
VALID_MODES = ("populated", "populated-admin-user-data", "empty-leaf", "empty-campaigns", "empty-root", "cleanup")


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


def _resolve_config() -> dict[str, str]:
    outputs = _tofu_outputs()
    endpoint = os.environ.get("FLOCI_ENDPOINT_URL") or DEFAULT_ENDPOINT
    pool_id = os.environ.get("FLOCI_COGNITO_USER_POOL_ID") or outputs.get("cognito_user_pool_id")
    client_id = os.environ.get("FLOCI_COGNITO_CLIENT_ID") or outputs.get("cognito_client_id")
    bucket = os.environ.get("FLOCI_EXPORTS_BUCKET") or outputs.get("exports_bucket") or DEFAULT_EXPORTS_BUCKET
    if not pool_id or not client_id:
        raise RuntimeError(
            "Floci Cognito config missing; set FLOCI_COGNITO_USER_POOL_ID and FLOCI_COGNITO_CLIENT_ID "
            "or initialize tofu outputs"
        )
    return {
        "endpoint": str(endpoint),
        "user_pool_id": str(pool_id),
        "client_id": str(client_id),
        "exports_bucket": str(bucket),
    }


def _totp_code(secret_b32: str) -> str:
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    counter = int(time.time()) // 30
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def _query_all(table: Any, **kwargs: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            return items
        kwargs["ExclusiveStartKey"] = last_key


def _make_clients(endpoint: str) -> dict[str, Any]:
    return {
        "cognito": boto3.client("cognito-idp", endpoint_url=endpoint, **AWS_CREDS),
        "ddb": boto3.resource("dynamodb", endpoint_url=endpoint, **AWS_CREDS),
        "s3": boto3.client("s3", endpoint_url=endpoint, **AWS_CREDS),
    }


def _ensure_admin_group(cognito: Any, pool_id: str) -> None:
    try:
        cognito.create_group(UserPoolId=pool_id, GroupName="ADMIN")
    except ClientError as exc:
        if "Exists" not in exc.response.get("Error", {}).get("Code", ""):
            raise


def _find_cognito_users_by_email(cognito: Any, pool_id: str, email: str) -> list[dict[str, Any]]:
    resp = cognito.list_users(UserPoolId=pool_id, Filter=cognito_user_filter("email", email), Limit=10)
    return list(resp.get("Users", []))


def _user_sub(user_obj: dict[str, Any]) -> str | None:
    for attr in user_obj.get("Attributes", []):
        if attr.get("Name") == "sub":
            return str(attr["Value"])
    return None


def _purge_s3_prefix(s3: Any, bucket: str, prefix: str) -> None:
    token: str | None = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        resp = s3.list_objects_v2(**kwargs)
        for obj in resp.get("Contents", []):
            s3.delete_object(Bucket=bucket, Key=obj["Key"])
        if not resp.get("IsTruncated"):
            return
        token = resp.get("NextContinuationToken")
        if not token:
            return


def _delete_seeded_profile_tree(ddb: Any, profile_ids: set[str]) -> None:
    profiles = ddb.Table(TABLES["profiles"])
    campaigns = ddb.Table(TABLES["campaigns"])
    orders = ddb.Table(TABLES["orders"])
    shares = ddb.Table(TABLES["shares"])
    invites = ddb.Table(TABLES["invites"])

    campaign_keys = set(SEEDED_CAMPAIGN_KEYS)
    for pid in profile_ids:
        for row in _query_all(profiles, IndexName="profileId-index", KeyConditionExpression=Key("profileId").eq(pid)):
            profiles.delete_item(Key={"ownerAccountId": row["ownerAccountId"], "profileId": row["profileId"]})
        for camp in _query_all(campaigns, KeyConditionExpression=Key("profileId").eq(pid)):
            if camp.get("campaignId"):
                campaign_keys.add((pid, str(camp["campaignId"])))
        for share in _query_all(shares, KeyConditionExpression=Key("profileId").eq(pid)):
            shares.delete_item(Key={"profileId": share["profileId"], "targetAccountId": share["targetAccountId"]})
        for invite in _query_all(invites, IndexName="profileId-index", KeyConditionExpression=Key("profileId").eq(pid)):
            if invite.get("inviteCode"):
                invites.delete_item(Key={"inviteCode": invite["inviteCode"]})

    for pid, cid in campaign_keys:
        for order in _query_all(orders, KeyConditionExpression=Key("campaignId").eq(cid)):
            orders.delete_item(Key={"campaignId": cid, "orderId": order["orderId"]})
        campaigns.delete_item(Key={"profileId": pid, "campaignId": cid})

    for cid, oid in SEEDED_ORDER_KEYS:
        orders.delete_item(Key={"campaignId": cid, "orderId": oid})


def _cleanup_all(cfg: dict[str, str], clients: dict[str, Any], state_dir: Path) -> None:
    cognito = clients["cognito"]
    ddb = clients["ddb"]
    s3 = clients["s3"]
    pool_id = cfg["user_pool_id"]
    bucket = cfg["exports_bucket"]

    accounts = ddb.Table(TABLES["accounts"])
    profiles = ddb.Table(TABLES["profiles"])
    catalogs = ddb.Table(TABLES["catalogs"])
    shares = ddb.Table(TABLES["shares"])
    invites = ddb.Table(TABLES["invites"])
    throttles = ddb.Table(TABLES["public-order-throttles"])

    found_subs: set[str] = {acct_id.removeprefix("ACCOUNT#") for acct_id in SEEDED_ACCOUNT_IDS}
    usernames: list[str] = []
    for email in SEEDED_EMAILS:
        for user_obj in _find_cognito_users_by_email(cognito, pool_id, email):
            usernames.append(str(user_obj["Username"]))
            sub = _user_sub(user_obj)
            if sub:
                found_subs.add(sub)
        for row in _query_all(accounts, IndexName="email-index", KeyConditionExpression=Key("email").eq(email)):
            acct_id = str(row["accountId"])
            found_subs.add(acct_id.removeprefix("ACCOUNT#"))

    profile_ids = set(SEEDED_PROFILE_IDS)
    catalog_ids = set(SEEDED_CATALOG_IDS)
    for sub in found_subs:
        acct_id = f"ACCOUNT#{sub}"
        for row in _query_all(profiles, KeyConditionExpression=Key("ownerAccountId").eq(acct_id)):
            if row.get("profileId"):
                profile_ids.add(str(row["profileId"]))
        for share in _query_all(
            shares, IndexName="targetAccountId-index", KeyConditionExpression=Key("targetAccountId").eq(acct_id)
        ):
            shares.delete_item(Key={"profileId": share["profileId"], "targetAccountId": share["targetAccountId"]})
        for cat in _query_all(
            catalogs, IndexName="ownerAccountId-index", KeyConditionExpression=Key("ownerAccountId").eq(acct_id)
        ):
            if cat.get("catalogId"):
                catalog_ids.add(str(cat["catalogId"]))

    _delete_seeded_profile_tree(ddb, profile_ids)
    for code in SEEDED_INVITE_CODES:
        invites.delete_item(Key={"inviteCode": code})
    for cid in catalog_ids:
        catalogs.delete_item(Key={"catalogId": cid})

    now_window = (int(time.time()) // 60) * 60
    for token in SEEDED_SHARE_TOKENS:
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        for offset in (-120, -60, 0, 60, 120):
            throttles.delete_item(Key={"key": f"{digest}#{now_window + offset}"})

    for sub in found_subs:
        accounts.delete_item(Key={"accountId": f"ACCOUNT#{sub}"})
        _purge_s3_prefix(s3, bucket, f"payment-qr-codes/{sub}/")

    for username in usernames:
        try:
            cognito.admin_delete_user(UserPoolId=pool_id, Username=username)
        except ClientError:
            pass

    for filename in ("user.json", "admin.json"):
        path = state_dir / filename
        if path.exists():
            path.unlink()


def _create_user_with_tokens(
    cognito: Any,
    cfg: dict[str, str],
    *,
    email: str,
    given_name: str,
    family_name: str,
    groups: tuple[str, ...] = (),
    totp: bool = False,
) -> dict[str, Any]:
    pool_id = cfg["user_pool_id"]
    client_id = cfg["client_id"]
    password = f"VisualSeed1!{uuid.uuid4().hex}aA"
    created = cognito.admin_create_user(
        UserPoolId=pool_id,
        Username=email,
        UserAttributes=[
            {"Name": "email", "Value": email},
            {"Name": "email_verified", "Value": "true"},
            {"Name": "given_name", "Value": given_name},
            {"Name": "family_name", "Value": family_name},
        ],
        MessageAction="SUPPRESS",
    )
    username = str(created["User"]["Username"])
    sub = _user_sub(created["User"])
    assert sub, f"Missing sub attribute for {email}"
    cognito.admin_set_user_password(UserPoolId=pool_id, Username=username, Password=password, Permanent=True)
    for group in groups:
        cognito.admin_add_user_to_group(UserPoolId=pool_id, Username=username, GroupName=group)

    auth = dict(
        cognito.admin_initiate_auth(
            UserPoolId=pool_id,
            ClientId=client_id,
            AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": password},
        )["AuthenticationResult"]
    )
    if totp:
        auth = _enroll_totp_and_auth(cognito, pool_id, client_id, username, email, password, auth["AccessToken"])

    return {
        "username": username,
        "sub": sub,
        "account_id": f"ACCOUNT#{sub}",
        "email": email,
        "given_name": given_name,
        "family_name": family_name,
        "id_token": auth["IdToken"],
        "access_token": auth["AccessToken"],
        "refresh_token": auth.get("RefreshToken", ""),
    }


def _enroll_totp_and_auth(
    cognito: Any,
    pool_id: str,
    client_id: str,
    username: str,
    email: str,
    password: str,
    access_token: str,
) -> dict[str, Any]:
    secret = cognito.associate_software_token(AccessToken=access_token)["SecretCode"]
    verified = False
    for _ in range(3):
        result = cognito.verify_software_token(AccessToken=access_token, UserCode=_totp_code(secret))
        if result.get("Status") == "SUCCESS":
            verified = True
            break
        time.sleep(1.1)
    if not verified:
        raise RuntimeError(f"TOTP verification failed for {email}")
    cognito.admin_set_user_mfa_preference(
        UserPoolId=pool_id,
        Username=username,
        SoftwareTokenMfaSettings={"Enabled": True, "PreferredMfa": True},
    )
    last_error: Exception | None = None
    for _ in range(3):
        challenge = cognito.admin_initiate_auth(
            UserPoolId=pool_id,
            ClientId=client_id,
            AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": password},
        )
        if challenge.get("ChallengeName") != "SOFTWARE_TOKEN_MFA":
            raise RuntimeError(f"Expected SOFTWARE_TOKEN_MFA challenge for {email}")
        try:
            result = cognito.respond_to_auth_challenge(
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
    raise RuntimeError(f"SOFTWARE_TOKEN_MFA failed for {email}: {last_error}")


def _write_storage_state(path: Path, client_id: str, user: dict[str, Any]) -> None:
    prefix = f"CognitoIdentityServiceProvider.{client_id}"
    user_prefix = f"{prefix}.{user['username']}"
    entries = [
        {"name": f"{prefix}.LastAuthUser", "value": user["username"]},
        {"name": f"{user_prefix}.idToken", "value": user["id_token"]},
        {"name": f"{user_prefix}.accessToken", "value": user["access_token"]},
        {"name": f"{user_prefix}.refreshToken", "value": user["refresh_token"]},
        {"name": f"{user_prefix}.clockDrift", "value": "0"},
        {
            "name": f"{user_prefix}.signInDetails",
            "value": json.dumps({"loginId": user["email"], "authFlowType": "USER_SRP_AUTH"}),
        },
    ]
    payload = {
        "cookies": [],
        "origins": [{"origin": LOCAL_ORIGIN, "localStorage": entries}],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{json.dumps(payload, indent=2)}\n", encoding="utf-8")


def _seed_accounts(
    ddb: Any,
    s3: Any,
    bucket: str,
    user: dict[str, Any],
    admin: dict[str, Any],
    collab: dict[str, Any],
    *,
    with_payment_methods: bool,
) -> None:
    accounts = ddb.Table(TABLES["accounts"])
    user_prefs: dict[str, Any] = {"showReadOnlyProfiles": True}
    if with_payment_methods:
        qr_key = f"payment-qr-codes/{user['sub']}/venmo.png"
        s3.put_object(Bucket=bucket, Key=qr_key, Body=QR_PNG_BYTES, ContentType="image/png")
        user_prefs["paymentMethods"] = [
            {"name": "Venmo", "qrCodeUrl": qr_key},
            {"name": "Zelle", "qrCodeUrl": None},
        ]

    for record, prefs in (
        (user, user_prefs),
        (admin, {"showReadOnlyProfiles": True}),
        (collab, {"showReadOnlyProfiles": True}),
    ):
        accounts.put_item(
            Item={
                "accountId": record["account_id"],
                "email": record["email"],
                "emailSearchKey": "EMAIL",
                "givenName": record["given_name"],
                "familyName": record["family_name"],
                "city": "Denver",
                "state": "CO",
                "unitType": "Pack",
                "unitNumber": 3149,
                "preferences": prefs,
                "createdAt": "2026-08-01T12:00:00Z",
                "updatedAt": "2026-10-10T12:00:00Z",
            }
        )


def _seed_catalogs(ddb: Any, mode: str, user_acct: str, admin_acct: str) -> None:
    if mode == "empty-campaigns":
        return
    catalogs = ddb.Table(TABLES["catalogs"])
    managed_products = [] if mode == "empty-leaf" else PRODUCTS
    catalogs.put_item(
        Item={
            "catalogId": "CATALOG#cat-1",
            "catalogName": "2026 Council Popcorn Catalog",
            "catalogType": "ADMIN_MANAGED",
            "ownerAccountId": admin_acct,
            "isPublic": True,
            "isPublicStr": "true",
            "isDeleted": False,
            "products": managed_products,
            "createdAt": "2026-08-01T12:00:00Z",
            "updatedAt": "2026-09-15T12:00:00Z",
        }
    )
    if mode == "populated":
        catalogs.put_item(
            Item={
                "catalogId": "CATALOG#cat-2",
                "catalogName": "Pack 3149 Fall Extras",
                "catalogType": "USER_CREATED",
                "ownerAccountId": user_acct,
                "isPublic": False,
                "isPublicStr": "false",
                "isDeleted": False,
                "products": PRODUCTS[:2],
                "createdAt": "2026-09-01T12:00:00Z",
                "updatedAt": "2026-09-10T12:00:00Z",
            }
        )


def _seed_profiles_campaigns_orders(
    ddb: Any,
    mode: str,
    user: dict[str, Any],
    collab: dict[str, Any],
) -> None:
    if mode == "empty-root":
        return
    profiles = ddb.Table(TABLES["profiles"])
    campaigns = ddb.Table(TABLES["campaigns"])
    orders = ddb.Table(TABLES["orders"])
    shares = ddb.Table(TABLES["shares"])
    invites = ddb.Table(TABLES["invites"])

    prof1: dict[str, Any] = {
        "ownerAccountId": user["account_id"],
        "profileId": "PROFILE#prof-1",
        "sellerName": "Avery Rivera",
        "createdAt": "2026-08-15T12:00:00Z",
        "updatedAt": "2026-10-01T12:00:00Z",
    }
    if mode != "empty-campaigns":
        prof1["latestCampaignId"] = "CAMPAIGN#camp-1"
    profiles.put_item(Item=prof1)

    if mode == "empty-campaigns":
        return

    is_populated = mode == "populated"
    campaigns.put_item(
        Item={
            "profileId": "PROFILE#prof-1",
            "campaignId": "CAMPAIGN#camp-1",
            "campaignName": "Fall 2026 Popcorn",
            "campaignYear": 2026,
            "startDate": "2026-09-01T00:00:00Z",
            "endDate": "2026-11-30T00:00:00Z",
            "catalogId": "CATALOG#cat-1",
            "unitType": "Pack",
            "unitNumber": 3149,
            "city": "Denver",
            "state": "CO",
            "isActive": True,
            "publicOrders": {
                "enabled": True,
                "token": "tok-1",
                "allowedPaymentMethods": ["Cash", "Check", "Venmo"] if is_populated else [],
                "acknowledgedAt": "2026-10-01T12:00:00Z",
                "ackVersion": 1,
            },
            "publicOrderCount": 4 if is_populated else 0,
            "totalOrders": 3 if is_populated else 0,
            "totalRevenueCents": 16500 if is_populated else 0,
            "createdAt": "2026-09-01T12:00:00Z",
            "updatedAt": "2026-10-10T12:00:00Z",
        }
    )

    if not is_populated:
        return

    campaigns.put_item(
        Item={
            "profileId": "PROFILE#prof-1",
            "campaignId": "CAMPAIGN#camp-old",
            "campaignName": "Fall 2025 Popcorn",
            "campaignYear": 2025,
            "startDate": "2025-09-01T00:00:00Z",
            "endDate": "2025-11-30T00:00:00Z",
            "catalogId": "CATALOG#cat-1",
            "unitType": "Pack",
            "unitNumber": 3149,
            "city": "Denver",
            "state": "CO",
            "isActive": False,
            "totalOrders": 12,
            "totalRevenueCents": 48000,
            "createdAt": "2025-09-01T12:00:00Z",
            "updatedAt": "2025-11-30T12:00:00Z",
        }
    )

    profiles.put_item(
        Item={
            "ownerAccountId": collab["account_id"],
            "profileId": "PROFILE#prof-2",
            "sellerName": "Blake Chen",
            "unitType": "Pack",
            "unitNumber": 3149,
            "latestCampaignId": "CAMPAIGN#camp-2",
            "createdAt": "2026-08-20T12:00:00Z",
            "updatedAt": "2026-10-02T12:00:00Z",
        }
    )
    campaigns.put_item(
        Item={
            "profileId": "PROFILE#prof-2",
            "campaignId": "CAMPAIGN#camp-2",
            "campaignName": "Fall 2026 Popcorn",
            "campaignYear": 2026,
            "startDate": "2026-09-01T00:00:00Z",
            "endDate": "2026-11-30T00:00:00Z",
            "catalogId": "CATALOG#cat-1",
            "unitType": "Pack",
            "unitNumber": 3149,
            "city": "Denver",
            "state": "CO",
            "isActive": True,
            "totalOrders": 0,
            "totalRevenueCents": 0,
            "createdAt": "2026-09-01T12:00:00Z",
            "updatedAt": "2026-10-02T12:00:00Z",
        }
    )
    profiles.put_item(
        Item={
            "ownerAccountId": collab["account_id"],
            "profileId": "PROFILE#prof-3",
            "sellerName": "Charlie Patel",
            "unitType": "Pack",
            "unitNumber": 3149,
            "createdAt": "2026-08-22T12:00:00Z",
            "updatedAt": "2026-10-03T12:00:00Z",
        }
    )

    shares.put_item(
        Item={
            "profileId": "PROFILE#prof-1",
            "targetAccountId": collab["account_id"],
            "shareId": f"SHARE#{collab['account_id']}",
            "ownerAccountId": user["account_id"],
            "permissions": ["READ", "WRITE"],
            "createdAt": "2026-09-20T12:00:00Z",
            "createdByAccountId": user["account_id"],
        }
    )
    shares.put_item(
        Item={
            "profileId": "PROFILE#prof-2",
            "targetAccountId": user["account_id"],
            "shareId": f"SHARE#{user['account_id']}",
            "ownerAccountId": collab["account_id"],
            "permissions": ["READ", "WRITE"],
            "createdAt": "2026-09-21T12:00:00Z",
            "createdByAccountId": collab["account_id"],
        }
    )
    shares.put_item(
        Item={
            "profileId": "PROFILE#prof-3",
            "targetAccountId": user["account_id"],
            "shareId": f"SHARE#{user['account_id']}",
            "ownerAccountId": collab["account_id"],
            "permissions": ["READ"],
            "createdAt": "2026-09-22T12:00:00Z",
            "createdByAccountId": collab["account_id"],
        }
    )

    invites.put_item(
        Item={
            "inviteCode": "SCOUTINV1234",
            "profileId": "PROFILE#prof-1",
            "ownerAccountId": user["account_id"],
            "permissions": ["READ", "WRITE"],
            "expiresAt": int(time.time()) + 14 * 86400,
            "createdAt": "2026-10-15T12:00:00Z",
            "createdBy": user["sub"],
            "createdByAccountId": user["account_id"],
            "used": False,
        }
    )

    order_rows: list[dict[str, Any]] = [
        {
            "campaignId": "CAMPAIGN#camp-1",
            "orderId": "ORDER#camp-1#ord-1",
            "orderSortKey": "2026-10-12T16:30:00Z#ORDER#camp-1#ord-1",
            "profileId": "PROFILE#prof-1",
            "sellerName": "Avery Rivera",
            "customerName": "Morgan Ellis",
            "customerFirstName": "Morgan",
            "customerLastName": "Ellis",
            "customerPhone": "3035550101",
            "customerAddress": {"street": "142 Pine St", "city": "Denver", "state": "CO", "zipCode": "80202"},
            "orderDate": "2026-10-12T16:30:00Z",
            "paymentMethod": "Cash",
            "lineItems": [
                {
                    "lineItemId": "line-1",
                    "productId": "PRODUCT#caramel",
                    "productName": "Caramel Corn",
                    "quantity": 2,
                    "pricePerUnitCents": 3000,
                    "subtotalCents": 6000,
                    "fulfilledQuantity": 0,
                }
            ],
            "totalAmountCents": 6000,
            "notes": "Leave on porch.",
            "status": "CONFIRMED",
            "fulfillmentVersion": 0,
            "fulfillments": [],
            "createdAt": "2026-10-12T16:30:00Z",
            "updatedAt": "2026-10-12T16:30:00Z",
        },
        {
            "campaignId": "CAMPAIGN#camp-1",
            "orderId": "ORDER#camp-1#ord-2",
            "orderSortKey": "2026-10-14T18:00:00Z#ORDER#camp-1#ord-2",
            "profileId": "PROFILE#prof-1",
            "sellerName": "Avery Rivera",
            "customerName": "Quinn Harper",
            "customerFirstName": "Quinn",
            "customerLastName": "Harper",
            "customerPhone": "3035550144",
            "customerAddress": {"street": "88 Oak Ave", "city": "Denver", "state": "CO", "zipCode": "80203"},
            "orderDate": "2026-10-14T18:00:00Z",
            "paymentMethod": "Venmo",
            "lineItems": [
                {
                    "lineItemId": "line-2a",
                    "productId": "PRODUCT#butter",
                    "productName": "Butter Popcorn",
                    "quantity": 2,
                    "pricePerUnitCents": 2000,
                    "subtotalCents": 4000,
                    "fulfilledQuantity": 0,
                },
                {
                    "lineItemId": "line-2b",
                    "productId": "PRODUCT#chocolate",
                    "productName": "Chocolate Drizzle",
                    "quantity": 1,
                    "pricePerUnitCents": 2500,
                    "subtotalCents": 2500,
                    "fulfilledQuantity": 0,
                },
            ],
            "totalAmountCents": 6500,
            "status": "NEW",
            "fulfillmentVersion": 0,
            "fulfillments": [],
            "createdAt": "2026-10-14T18:00:00Z",
            "updatedAt": "2026-10-14T18:00:00Z",
        },
        {
            "campaignId": "CAMPAIGN#camp-1",
            "orderId": "ORDER#camp-1#ord-3",
            "orderSortKey": "2026-10-15T11:15:00Z#ORDER#camp-1#ord-3",
            "profileId": "PROFILE#prof-1",
            "sellerName": "Avery Rivera",
            "customerName": "Sam Brooks",
            "customerFirstName": "Sam",
            "customerLastName": "Brooks",
            "customerPhone": "3035550199",
            "orderDate": "2026-10-15T11:15:00Z",
            "paymentMethod": "Check",
            "lineItems": [
                {
                    "lineItemId": "line-3",
                    "productId": "PRODUCT#butter",
                    "productName": "Butter Popcorn",
                    "quantity": 2,
                    "pricePerUnitCents": 2000,
                    "subtotalCents": 4000,
                    "fulfilledQuantity": 0,
                }
            ],
            "totalAmountCents": 4000,
            "notes": "Neighbor pickup.",
            "fulfillmentVersion": 0,
            "fulfillments": [],
            "createdAt": "2026-10-15T11:15:00Z",
            "updatedAt": "2026-10-15T11:15:00Z",
        },
        {
            "campaignId": "CAMPAIGN#camp-old",
            "orderId": "ORDER#camp-old#ord-rcpt",
            "orderSortKey": "2026-10-12T16:30:00Z#ORDER#camp-old#ord-rcpt",
            "profileId": "PROFILE#prof-1",
            "sellerName": "Avery Rivera",
            "customerName": "Morgan Ellis",
            "customerFirstName": "Morgan",
            "customerLastName": "Ellis",
            "customerPhone": "3035550101",
            "customerAddress": {"street": "142 Pine St", "city": "Denver", "state": "CO", "zipCode": "80202"},
            "orderDate": "2026-10-12T16:30:00Z",
            "paymentMethod": "Cash",
            "lineItems": [
                {
                    "lineItemId": "line-rcpt",
                    "productId": "PRODUCT#caramel",
                    "productName": "Caramel Corn",
                    "quantity": 2,
                    "pricePerUnitCents": 3000,
                    "subtotalCents": 6000,
                    "fulfilledQuantity": 0,
                }
            ],
            "totalAmountCents": 6000,
            "notes": "Leave on porch.",
            "status": "NEW",
            "orderSource": "PUBLIC",
            "receiptToken": "rcpt-1",
            "fulfillmentVersion": 0,
            "fulfillments": [],
            "createdAt": "2026-10-12T16:30:00Z",
            "updatedAt": "2026-10-12T16:30:00Z",
        },
    ]
    for row in order_rows:
        orders.put_item(Item=row)


def _seed_admin_user_data(ddb: Any) -> None:
    accounts = ddb.Table(TABLES["accounts"])
    profiles = ddb.Table(TABLES["profiles"])
    catalogs = ddb.Table(TABLES["catalogs"])

    acc_id = "ACCOUNT#acc-1"
    accounts.put_item(
        Item={
            "accountId": acc_id,
            "email": USER_EMAIL,
            "emailSearchKey": "EMAIL",
            "givenName": "Alex",
            "familyName": "Rivera",
            "city": "Denver",
            "state": "CO",
            "unitType": "Pack",
            "unitNumber": 3149,
            "preferences": {"showReadOnlyProfiles": True},
            "createdAt": "2026-08-01T12:00:00Z",
            "updatedAt": "2026-10-10T12:00:00Z",
        }
    )
    profiles.put_item(
        Item={
            "ownerAccountId": acc_id,
            "profileId": "PROFILE#prof-1",
            "sellerName": "Avery Rivera",
            "createdAt": "2026-08-15T12:00:00Z",
            "updatedAt": "2026-10-01T12:00:00Z",
        }
    )
    catalogs.put_item(
        Item={
            "catalogId": "CATALOG#cat-1",
            "catalogName": "2026 Council Popcorn Catalog",
            "catalogType": "ADMIN_MANAGED",
            "ownerAccountId": acc_id,
            "isPublic": True,
            "isPublicStr": "true",
            "isDeleted": False,
            "products": PRODUCTS,
            "createdAt": "2026-08-01T12:00:00Z",
            "updatedAt": "2026-09-15T12:00:00Z",
        }
    )
    catalogs.put_item(
        Item={
            "catalogId": "CATALOG#cat-2",
            "catalogName": "Pack 3149 Fall Extras",
            "catalogType": "USER_CREATED",
            "ownerAccountId": acc_id,
            "isPublic": False,
            "isPublicStr": "false",
            "isDeleted": False,
            "products": PRODUCTS[:2],
            "createdAt": "2026-09-01T12:00:00Z",
            "updatedAt": "2026-09-10T12:00:00Z",
        }
    )


def _seed_mode(cfg: dict[str, str], clients: dict[str, Any], mode: str, state_dir: Path) -> None:
    _ensure_admin_group(clients["cognito"], cfg["user_pool_id"])
    _cleanup_all(cfg, clients, state_dir)

    user = _create_user_with_tokens(
        clients["cognito"],
        cfg,
        email=USER_EMAIL,
        given_name="Alex",
        family_name="Rivera",
        totp=True,
    )
    admin = _create_user_with_tokens(
        clients["cognito"],
        cfg,
        email=ADMIN_EMAIL,
        given_name="Jordan",
        family_name="Taylor",
        groups=("ADMIN",),
        totp=True,
    )
    collab = _create_user_with_tokens(
        clients["cognito"],
        cfg,
        email=COLLAB_EMAIL,
        given_name="Casey",
        family_name="Morgan",
        totp=False,
    )

    _seed_accounts(
        clients["ddb"],
        clients["s3"],
        cfg["exports_bucket"],
        user,
        admin,
        collab,
        with_payment_methods=(mode == "populated"),
    )
    if mode == "populated-admin-user-data":
        _seed_admin_user_data(clients["ddb"])
    else:
        _seed_catalogs(clients["ddb"], mode, user["account_id"], admin["account_id"])
        _seed_profiles_campaigns_orders(clients["ddb"], mode, user, collab)

    _write_storage_state(state_dir / "user.json", cfg["client_id"], user)
    _write_storage_state(state_dir / "admin.json", cfg["client_id"], admin)


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed or clean Floci state for visual parity tests.")
    parser.add_argument("--mode", required=True, choices=VALID_MODES)
    parser.add_argument("--state-dir", default=DEFAULT_STATE_DIR)
    args = parser.parse_args()

    cfg = _resolve_config()
    clients = _make_clients(cfg["endpoint"])
    state_dir = Path(args.state_dir)

    if args.mode == "cleanup":
        _cleanup_all(cfg, clients, state_dir)
        print(json.dumps({"mode": "cleanup", "status": "ok"}))
        return

    _seed_mode(cfg, clients, args.mode, state_dir)
    print(
        json.dumps(
            {
                "mode": args.mode,
                "status": "ok",
                "userStorageState": str(state_dir / "user.json"),
                "adminStorageState": str(state_dir / "admin.json"),
            }
        )
    )


if __name__ == "__main__":
    main()
