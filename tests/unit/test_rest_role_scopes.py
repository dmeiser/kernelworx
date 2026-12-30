# cspell:ignore collab
from __future__ import annotations

import fnmatch
import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import boto3
import botocore.client
import pytest
from moto import mock_aws

from src.handlers import (
    rest_account,
    rest_campaigns_orders,
    rest_catalogs,
    rest_inventory,
    rest_payments,
    rest_profiles,
    rest_public_orders,
    rest_units,
)
from src.storage import unit_ledger as ledger_store
from src.utils.dynamodb import reset_dynamodb_resource
from src.utils.memory_cache import catalog_cache
from tests.unit.table_schemas import TABLE_NAMES, get_all_table_schemas
from tests.unit.test_edge_security import TF_APP, load_hcl
from tests.unit.test_monolithic_role_retirement import _inline_policy_statements, _locals

EXPORTS_BUCKET = "kernelworx-exports-ue1-dev"
REGION = "us-east-1"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"qr-image-bytes"

OWNER_SUB = "owner-sub-1"
COLLABORATOR_SUB = "collab-sub-2"
OTHER_SUB = "other-sub-3"
OWNER_ACCOUNT = f"ACCOUNT#{OWNER_SUB}"
COLLABORATOR_ACCOUNT = f"ACCOUNT#{COLLABORATOR_SUB}"
OTHER_ACCOUNT = f"ACCOUNT#{OTHER_SUB}"

IAM_DOC = load_hcl(TF_APP / "modules" / "iam" / "main.tf")
IAM_LOCALS = _locals(IAM_DOC)

_TRANSACT_ACTION_MAP = {
    "Put": "dynamodb:PutItem",
    "Update": "dynamodb:UpdateItem",
    "Delete": "dynamodb:DeleteItem",
    "ConditionCheck": "dynamodb:ConditionCheckItem",
}
_S3_ACTION_MAP = {
    "HeadObject": "s3:GetObject",
    "GetObject": "s3:GetObject",
    "PutObject": "s3:PutObject",
    "DeleteObject": "s3:DeleteObject",
    "ListObjectVersions": "s3:ListBucketVersions",
}


def _table_arn(table_name: str) -> str:
    return f"arn:aws:dynamodb:table/{table_name}"


def _bucket_arn(bucket: str = EXPORTS_BUCKET) -> str:
    return f"arn:aws:s3:::{bucket}"


def _object_arn(key: str, bucket: str = EXPORTS_BUCKET) -> str:
    return f"arn:aws:s3:::{bucket}/{key}"


def _eval_string_list_literal(expr: str) -> list[str]:
    return re.findall(r'"([^"]+)"', expr)


def _resolve_local(name: str) -> list[str]:
    if name not in IAM_LOCALS:
        raise AssertionError(f"Unknown IAM local: {name}")
    raw = IAM_LOCALS[name]
    if isinstance(raw, list):
        resolved: list[str] = []
        for entry in raw:
            entry_str = str(entry)
            if entry_str in TABLE_NAMES:
                resolved.append(entry_str)
            else:
                resolved.extend(_resolve_resource_expr(entry_str))
        return resolved
    return _resolve_resource_expr(str(raw))


def _resolve_for_expr(expr: str) -> list[str]:
    match = re.fullmatch(r"\[for\s+(\w+)\s+in\s+(.+?)\s*:\s*(.+)\]", expr.strip())
    if match is None:
        raise AssertionError(f"Unsupported HCL for-expression: {expr}")
    _, source_expr, body_expr = match.groups()
    source_expr = source_expr.strip()
    body_expr = body_expr.strip()

    if source_expr.startswith("local."):
        source_items = _resolve_local(source_expr.removeprefix("local."))
    elif source_expr.startswith("[") and source_expr.endswith("]"):
        source_items = _eval_string_list_literal(source_expr)
    else:
        raise AssertionError(f"Unsupported for-expression source: {source_expr}")

    if body_expr == "var.dynamodb_table_arns[k]":
        return [_table_arn(TABLE_NAMES[key]) for key in source_items]
    if body_expr == '"${arn}/index/*"':
        return [f"{arn}/index/*" for arn in source_items]
    if body_expr == '"${var.dynamodb_table_arns[k]}/index/*"':
        return [f"{_table_arn(TABLE_NAMES[key])}/index/*" for key in source_items]
    raise AssertionError(f"Unsupported for-expression body: {body_expr}")


def _resolve_resource_expr(expr: str) -> list[str]:
    text = expr.strip()
    if text.startswith("${") and text.endswith("}"):
        text = text[2:-1].strip()
    if text.startswith("concat(") and text.endswith(")"):
        inner = text[len("concat(") : -1]
        parts = [part.strip() for part in inner.split(",")]
        out: list[str] = []
        for part in parts:
            out.extend(_resolve_resource_expr(part))
        return out
    if text.startswith("local."):
        return _resolve_local(text.removeprefix("local."))
    if text.startswith("[for "):
        return _resolve_for_expr(text)
    if text == "var.exports_bucket_arn":
        return [_bucket_arn()]
    prefix_match = re.fullmatch(r"\$\{var\.exports_bucket_arn\}/(.+)", expr.strip())
    if prefix_match is not None:
        return [_object_arn(prefix_match.group(1))]
    table_match = re.fullmatch(r'var\.dynamodb_table_arns\["([^"]+)"\]', text)
    if table_match is not None:
        return [_table_arn(TABLE_NAMES[table_match.group(1)])]
    if text.startswith("var.ses_") or "ses_order_" in text:
        return []
    raise AssertionError(f"Unsupported IAM resource expression: {expr}")


@dataclass(frozen=True)
class PolicyStatement:
    actions: frozenset[str]
    resources: tuple[str, ...]

    def allows(self, action: str, resource: str) -> bool:
        return action in self.actions and any(fnmatch.fnmatchcase(resource, pattern) for pattern in self.resources)


def load_role_statements(role_label: str) -> tuple[PolicyStatement, ...]:
    statements: list[PolicyStatement] = []
    for _, raw_statements in _inline_policy_statements(IAM_DOC, role_label):
        for stmt in raw_statements:
            if stmt.get("effect") != "Allow":
                continue
            raw_resources = stmt.get("resources", [])
            resolved: list[str] = []
            if isinstance(raw_resources, str):
                resolved.extend(_resolve_resource_expr(raw_resources))
            else:
                for entry in raw_resources:
                    resolved.extend(_resolve_resource_expr(str(entry)))
            statements.append(PolicyStatement(frozenset(stmt.get("actions", [])), tuple(resolved)))
    return tuple(statements)


class DynamoDbAndS3CallRecorder:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.dynamodb_calls: list[tuple[str, str]] = []
        self.dynamodb_checks: list[tuple[str, str]] = []
        self.s3_checks: list[tuple[str, str]] = []
        self.s3_prefixes: list[tuple[str, str]] = []
        self._monkeypatch = monkeypatch
        self._paused = False

    @contextmanager
    def paused(self) -> Iterator[None]:
        previous = self._paused
        self._paused = True
        try:
            yield
        finally:
            self._paused = previous

    def _record_dynamodb(self, operation_name: str, params: dict[str, Any]) -> None:
        if isinstance(params.get("TableName"), str):
            table = params["TableName"]
            self.dynamodb_calls.append((operation_name, table))
            target = (
                f"{_table_arn(table)}/index/{params['IndexName']}" if params.get("IndexName") else _table_arn(table)
            )
            self.dynamodb_checks.append((f"dynamodb:{operation_name}", target))

        if isinstance(params.get("RequestItems"), dict):
            for table in params["RequestItems"]:
                self.dynamodb_calls.append((operation_name, table))
                self.dynamodb_checks.append((f"dynamodb:{operation_name}", _table_arn(table)))

        for entry in params.get("TransactItems", []) or []:
            if not isinstance(entry, dict):
                continue
            for item_op, iam_action in _TRANSACT_ACTION_MAP.items():
                payload = entry.get(item_op)
                if isinstance(payload, dict) and isinstance(payload.get("TableName"), str):
                    table = payload["TableName"]
                    self.dynamodb_calls.append((operation_name, table))
                    self.dynamodb_checks.append((iam_action, _table_arn(table)))
                    self.dynamodb_checks.append(("dynamodb:TransactWriteItems", _table_arn(table)))

    def _record_s3(self, operation_name: str, params: dict[str, Any]) -> None:
        bucket = str(params.get("Bucket") or EXPORTS_BUCKET)
        if operation_name == "ListObjectVersions":
            self.s3_checks.append(("s3:ListBucketVersions", _bucket_arn(bucket)))
            self.s3_prefixes.append((operation_name, str(params.get("Prefix") or "")))
            return
        if operation_name == "DeleteObjects":
            delete = params.get("Delete") or {}
            for obj in delete.get("Objects", []) or []:
                if isinstance(obj, dict) and isinstance(obj.get("Key"), str):
                    iam_action = "s3:DeleteObjectVersion" if obj.get("VersionId") else "s3:DeleteObject"
                    self.s3_checks.append((iam_action, _object_arn(obj["Key"], bucket)))
            return
        iam_action = _S3_ACTION_MAP.get(operation_name)
        key = params.get("Key")
        if iam_action and isinstance(key, str):
            self.s3_checks.append((iam_action, _object_arn(key, bucket)))

    def attach(self) -> None:
        original = botocore.client.BaseClient._make_api_call

        def recording_call(client: Any, operation_name: str, params: Any) -> Any:
            if not self._paused and isinstance(params, dict):
                service = client.meta.service_model.service_name
                if service == "dynamodb":
                    self._record_dynamodb(operation_name, params)
                elif service == "s3":
                    self._record_s3(operation_name, params)
            return original(client, operation_name, params)

        self._monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", recording_call)


def assert_within_role_scope(
    role_label: str,
    recorder: DynamoDbAndS3CallRecorder,
    *,
    allowed_s3_prefixes: tuple[str, ...] = (),
) -> None:
    statements = load_role_statements(role_label)
    assert recorder.dynamodb_calls, f"{role_label}: expected DynamoDB calls to be exercised"
    assert all(action != "dynamodb:Scan" for action, _ in recorder.dynamodb_checks), (
        f"{role_label}: handler issued dynamodb:Scan"
    )
    for action, resource in recorder.dynamodb_checks:
        assert any(stmt.allows(action, resource) for stmt in statements), f"{role_label}: denied {action} on {resource}"
    for action, resource in recorder.s3_checks:
        assert any(stmt.allows(action, resource) for stmt in statements), f"{role_label}: denied {action} on {resource}"
    if allowed_s3_prefixes:
        for op, prefix in recorder.s3_prefixes:
            assert any(prefix.startswith(allowed) for allowed in allowed_s3_prefixes), (
                f"{role_label}: {op} prefix {prefix!r} outside {allowed_s3_prefixes}"
            )


@pytest.fixture
def aws_env(aws_credentials: None) -> Iterator[tuple[Any, Any]]:
    catalog_cache.clear()
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name=REGION)
        for schema in get_all_table_schemas():
            ddb.create_table(**schema).wait_until_exists()
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(Bucket=os.environ["EXPORTS_BUCKET"])
        reset_dynamodb_resource()
        yield ddb, s3
        reset_dynamodb_resource()
        catalog_cache.clear()


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> DynamoDbAndS3CallRecorder:
    return DynamoDbAndS3CallRecorder(monkeypatch)


def _event(
    method: str,
    path: str,
    *,
    sub: str | None = OWNER_SUB,
    email: str = "owner@example.com",
    body: Any = None,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    claims: dict[str, Any] = {}
    if sub is not None:
        claims = {"sub": sub, "email": email, "token_use": "id", "mfa": False}
    req_headers = {"content-type": "application/json", "x-requested-with": "fetch"}
    if headers:
        req_headers.update(headers)
    return {
        "httpMethod": method,
        "path": path,
        "headers": req_headers,
        "queryStringParameters": query or {},
        "body": json.dumps(body) if body is not None else "",
        "requestContext": {"requestId": "req-scope", "authorizer": {"claims": claims}},
    }


def _invoke(handler: Any, event: dict[str, Any]) -> tuple[int, Any]:
    response = handler(event, None)
    raw = response.get("body") or ""
    return response["statusCode"], json.loads(raw) if raw else None


def _invoke_html(handler: Any, event: dict[str, Any]) -> tuple[int, str]:
    response = handler(event, None)
    return response["statusCode"], str(response.get("body") or "")


def test_role_policy_verifier_rejects_out_of_scope_calls(recorder: DynamoDbAndS3CallRecorder) -> None:
    recorder.dynamodb_calls.append(("Scan", TABLE_NAMES["accounts"]))
    recorder.dynamodb_checks.append(("dynamodb:Scan", _table_arn(TABLE_NAMES["accounts"])))
    with pytest.raises(AssertionError, match="dynamodb:Scan"):
        assert_within_role_scope("lambda_payment_execution", recorder)

    recorder.dynamodb_checks[:] = [("dynamodb:PutItem", _table_arn(TABLE_NAMES["orders"]))]
    with pytest.raises(AssertionError, match="denied dynamodb:PutItem"):
        assert_within_role_scope("lambda_payment_execution", recorder)

    recorder.dynamodb_checks[:] = [("dynamodb:GetItem", _table_arn(TABLE_NAMES["accounts"]))]
    recorder.s3_checks[:] = [("s3:GetObject", _object_arn("reports/PROFILE#1/r.csv"))]
    with pytest.raises(AssertionError, match="denied s3:GetObject"):
        assert_within_role_scope("lambda_payment_execution", recorder)


def test_rest_account_stays_within_account_reporting_role(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
) -> None:
    recorder.attach()

    status, _ = _invoke(rest_account.lambda_handler, _event("GET", "/api/v1/account/me"))
    assert status == 200
    status, _ = _invoke(rest_account.lambda_handler, _event("GET", "/api/ui/account/shell"))
    assert status == 200
    status, _ = _invoke(
        rest_account.lambda_handler,
        _event("PATCH", "/api/v1/account/profile", body={"givenName": "Alex", "familyName": "Scout"}),
    )
    assert status == 200
    status, _ = _invoke(
        rest_account.lambda_handler,
        _event("PATCH", "/api/v1/account/preferences", body={"theme": "dark"}),
    )
    assert status == 200

    status, _ = _invoke_html(
        rest_account.lambda_handler,
        _event("GET", "/api/ui/account/shell", headers={"hx-request": "true"}),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_account.lambda_handler,
        _event("GET", "/api/ui/account/home", headers={"hx-request": "true"}),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_account.lambda_handler,
        _event("GET", "/api/ui/account/settings", headers={"hx-request": "true"}),
    )
    assert status == 200

    assert ("PutItem", TABLE_NAMES["accounts"]) in recorder.dynamodb_calls
    assert ("UpdateItem", TABLE_NAMES["accounts"]) in recorder.dynamodb_calls
    assert_within_role_scope("lambda_account_reporting_execution", recorder)


def test_rest_payments_stays_within_payment_role(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
) -> None:
    ddb, s3 = aws_env
    ddb.Table(TABLE_NAMES["accounts"]).put_item(
        Item={"accountId": OWNER_ACCOUNT, "email": "owner@example.com", "preferences": {"paymentMethods": []}}
    )
    ddb.Table(TABLE_NAMES["profiles"]).put_item(
        Item={"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#p1", "sellerName": "Scout"}
    )
    ddb.Table(TABLE_NAMES["shares"]).put_item(
        Item={
            "profileId": "PROFILE#p1",
            "targetAccountId": COLLABORATOR_ACCOUNT,
            "ownerAccountId": OWNER_ACCOUNT,
            "permissions": ["WRITE"],
        }
    )
    old_key = f"payment-qr-codes/{OWNER_SUB}/old.png"
    s3.put_object(Bucket=EXPORTS_BUCKET, Key=old_key, Body=PNG_BYTES)
    recorder.attach()

    status, _ = _invoke(
        rest_payments.lambda_handler,
        _event("POST", "/api/v1/payments/methods", body={"name": "Venmo"}),
    )
    assert status == 201
    status, upload = _invoke(
        rest_payments.lambda_handler,
        _event("POST", "/api/v1/payments/methods/Venmo/qr-upload"),
    )
    assert status == 200
    new_key = upload["s3Key"]
    with recorder.paused():
        s3.put_object(Bucket=EXPORTS_BUCKET, Key=new_key, Body=PNG_BYTES)
    status, _ = _invoke(
        rest_payments.lambda_handler,
        _event("POST", "/api/v1/payments/methods/Venmo/qr-confirm", body={"s3Key": new_key}),
    )
    assert status == 200
    with recorder.paused():
        s3.put_object(Bucket=EXPORTS_BUCKET, Key=old_key, Body=PNG_BYTES)
    status, _ = _invoke(
        rest_payments.lambda_handler,
        _event("POST", "/api/v1/payments/methods/Venmo/qr-confirm", body={"s3Key": old_key}),
    )
    assert status == 200
    status, _ = _invoke(
        rest_payments.lambda_handler,
        _event("GET", "/api/v1/payments/profiles/PROFILE%23p1/methods", sub=COLLABORATOR_SUB),
    )
    assert status == 200
    status, _ = _invoke(rest_payments.lambda_handler, _event("GET", "/api/v1/payments/methods"))
    assert status == 200
    status, _ = _invoke(rest_payments.lambda_handler, _event("DELETE", "/api/v1/payments/methods/Venmo/qr"))
    assert status == 200
    status, _ = _invoke(
        rest_payments.lambda_handler,
        _event("PATCH", "/api/v1/payments/methods/Venmo", body={"newName": "Zelle"}),
    )
    assert status == 200
    status, _ = _invoke(rest_payments.lambda_handler, _event("DELETE", "/api/v1/payments/methods/Zelle"))
    assert status == 200

    status, _ = _invoke_html(
        rest_payments.lambda_handler,
        _event("GET", "/api/ui/payments", headers={"hx-request": "true"}),
    )
    assert status == 200

    assert ("s3:GetObject", _object_arn(new_key)) in recorder.s3_checks
    assert ("s3:DeleteObject", _object_arn(new_key)) in recorder.s3_checks
    assert_within_role_scope("lambda_payment_execution", recorder)


def test_rest_profiles_stays_within_profile_sharing_role(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
) -> None:
    ddb, s3 = aws_env
    ddb.Table(TABLE_NAMES["accounts"]).put_item(
        Item={"accountId": COLLABORATOR_ACCOUNT, "email": "partner@example.com", "emailSearchKey": "EMAIL"}
    )
    ddb.Table(TABLE_NAMES["accounts"]).put_item(
        Item={"accountId": OTHER_ACCOUNT, "email": "third@example.com", "emailSearchKey": "EMAIL"}
    )
    recorder.attach()

    status, created = _invoke(
        rest_profiles.lambda_handler,
        _event("POST", "/api/v1/profiles", body={"sellerName": "Scout One"}),
    )
    assert status == 201
    profile_id = created["profileId"]
    encoded_pid = profile_id.replace("#", "%23")

    status, _ = _invoke(rest_profiles.lambda_handler, _event("GET", "/api/v1/profiles"))
    assert status == 200
    status, _ = _invoke(rest_profiles.lambda_handler, _event("GET", f"/api/v1/profiles/{encoded_pid}"))
    assert status == 200
    status, _ = _invoke(
        rest_profiles.lambda_handler,
        _event("PATCH", f"/api/v1/profiles/{encoded_pid}", body={"sellerName": "Scout Updated"}),
    )
    assert status == 200

    status, _ = _invoke(
        rest_profiles.lambda_handler,
        _event(
            "POST",
            f"/api/v1/profiles/{encoded_pid}/shares",
            body={"targetAccountEmail": "partner@example.com", "permissions": ["READ", "WRITE"]},
        ),
    )
    assert status == 201
    status, _ = _invoke(rest_profiles.lambda_handler, _event("GET", f"/api/v1/profiles/{encoded_pid}/shares"))
    assert status == 200
    status, _ = _invoke(rest_profiles.lambda_handler, _event("GET", "/api/v1/profiles/shared", sub=COLLABORATOR_SUB))
    assert status == 200

    status, invite = _invoke(
        rest_profiles.lambda_handler,
        _event("POST", f"/api/v1/profiles/{encoded_pid}/invites", body={"permissions": ["READ"]}),
    )
    assert status == 201
    status, _ = _invoke(rest_profiles.lambda_handler, _event("GET", f"/api/v1/profiles/{encoded_pid}/invites"))
    assert status == 200
    status, _ = _invoke(
        rest_profiles.lambda_handler,
        _event(
            "POST",
            "/api/v1/profiles/invites/redeem",
            sub=OTHER_SUB,
            body={"inviteCode": invite["inviteCode"]},
        ),
    )
    assert status == 201

    status, spare_invite = _invoke(
        rest_profiles.lambda_handler,
        _event("POST", f"/api/v1/profiles/{encoded_pid}/invites", body={"permissions": ["READ"]}),
    )
    assert status == 201
    status, _ = _invoke(
        rest_profiles.lambda_handler,
        _event("DELETE", f"/api/v1/profiles/{encoded_pid}/invites/{spare_invite['inviteCode']}"),
    )
    assert status == 200

    status, _ = _invoke(
        rest_profiles.lambda_handler,
        _event("POST", f"/api/v1/profiles/{encoded_pid}/transfer", body={"newOwnerAccountId": COLLABORATOR_SUB}),
    )
    assert status == 200
    status, _ = _invoke(
        rest_profiles.lambda_handler,
        _event(
            "DELETE",
            f"/api/v1/profiles/{encoded_pid}/shares/{OTHER_SUB}",
            sub=COLLABORATOR_SUB,
        ),
    )
    assert status == 200

    status, _ = _invoke_html(
        rest_profiles.lambda_handler,
        _event("GET", "/api/ui/profiles", headers={"hx-request": "true"}),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_profiles.lambda_handler,
        _event(
            "GET",
            f"/api/ui/profiles/{encoded_pid}/campaigns-shell",
            sub=COLLABORATOR_SUB,
            headers={"hx-request": "true"},
        ),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_profiles.lambda_handler,
        _event("GET", f"/api/ui/profiles/{encoded_pid}/manage", sub=COLLABORATOR_SUB, headers={"hx-request": "true"}),
    )
    assert status == 200

    with recorder.paused():
        ddb.Table(TABLE_NAMES["campaigns"]).put_item(
            Item={"profileId": profile_id, "campaignId": "CAMPAIGN#c1", "campaignName": "Fall"}
        )
        ddb.Table(TABLE_NAMES["orders"]).put_item(
            Item={"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#c1#1", "customerName": "Buyer"}
        )
        s3.put_object(Bucket=EXPORTS_BUCKET, Key=f"reports/{profile_id}/report.csv", Body=b"csv")
    status, _ = _invoke(
        rest_profiles.lambda_handler,
        _event("DELETE", f"/api/v1/profiles/{encoded_pid}", sub=COLLABORATOR_SUB),
    )
    assert status == 200

    assert ("TransactWriteItems", TABLE_NAMES["invites"]) in recorder.dynamodb_calls
    assert ("TransactWriteItems", TABLE_NAMES["profiles"]) in recorder.dynamodb_calls
    assert ("BatchWriteItem", TABLE_NAMES["orders"]) in recorder.dynamodb_calls
    assert ("s3:ListBucketVersions", _bucket_arn()) in recorder.s3_checks
    assert_within_role_scope("lambda_profile_sharing_execution", recorder, allowed_s3_prefixes=("reports/",))


def test_rest_catalogs_stays_within_account_reporting_role(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
) -> None:
    ddb, _ = aws_env
    ddb.Table(TABLE_NAMES["catalogs"]).put_item(
        Item={
            "catalogId": "CATALOG#managed-1",
            "catalogName": "Managed",
            "catalogType": "ADMIN_MANAGED",
            "isPublic": True,
            "isPublicStr": "true",
            "isDeleted": False,
            "createdAt": "2026-01-01T00:00:00Z",
            "products": [{"productId": "PROD#1", "productName": "Popcorn", "priceCents": 1000, "sortOrder": 0}],
        }
    )
    ddb.Table(TABLE_NAMES["profiles"]).put_item(
        Item={"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#p1", "sellerName": "Scout"}
    )
    ddb.Table(TABLE_NAMES["campaigns"]).put_item(
        Item={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1", "catalogId": "CATALOG#managed-1"}
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={"pk": "UNIT#u1", "sk": "METADATA", "unitId": "UNIT#u1", "displayName": "Pack 1"}
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": "UNIT#u1",
            "sk": f"GRANT#{OWNER_ACCOUNT}",
            "unitId": "UNIT#u1",
            "accountId": OWNER_ACCOUNT,
            "role": "UNIT_ADMIN",
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(Item={"pk": "UNIT#u1", "sk": "CAMPAIGN#UC#1", "unitCampaignId": "UC#1"})
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={"pk": "UC#1", "sk": "METADATA", "unitCampaignId": "UC#1", "catalogId": "CATALOG#managed-1"}
    )
    recorder.attach()

    status, _ = _invoke(rest_catalogs.lambda_handler, _event("GET", "/api/v1/catalogs/managed"))
    assert status == 200
    status, created = _invoke(
        rest_catalogs.lambda_handler,
        _event(
            "POST",
            "/api/v1/catalogs",
            body={
                "catalogName": "Mine",
                "products": [{"productName": "Caramel", "priceCents": 1200}],
            },
        ),
    )
    assert status == 201
    encoded_cid = created["catalogId"].replace("#", "%23")

    status, _ = _invoke(rest_catalogs.lambda_handler, _event("GET", "/api/v1/catalogs/mine"))
    assert status == 200
    status, _ = _invoke(rest_catalogs.lambda_handler, _event("GET", "/api/v1/catalogs/in-use"))
    assert status == 200
    status, _ = _invoke(rest_catalogs.lambda_handler, _event("GET", f"/api/v1/catalogs/{encoded_cid}"))
    assert status == 200
    status, _ = _invoke(
        rest_catalogs.lambda_handler,
        _event(
            "PUT",
            f"/api/v1/catalogs/{encoded_cid}",
            body={
                "catalogName": "Mine Updated",
                "products": [{"productName": "Butter", "priceCents": 1500}],
            },
        ),
    )
    assert status == 200
    status, _ = _invoke(rest_catalogs.lambda_handler, _event("DELETE", f"/api/v1/catalogs/{encoded_cid}"))
    assert status == 200

    status, _ = _invoke_html(
        rest_catalogs.lambda_handler,
        _event("GET", "/api/ui/catalogs", headers={"hx-request": "true"}),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_catalogs.lambda_handler,
        _event("GET", "/api/ui/catalogs/CATALOG%23managed-1/preview", headers={"hx-request": "true"}),
    )
    assert status == 200

    assert ("PutItem", TABLE_NAMES["catalogs"]) in recorder.dynamodb_calls
    assert ("UpdateItem", TABLE_NAMES["catalogs"]) in recorder.dynamodb_calls
    assert_within_role_scope("lambda_account_reporting_execution", recorder)


def test_rest_campaigns_orders_stays_within_campaign_role(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
) -> None:
    ddb, _ = aws_env
    ddb.Table(TABLE_NAMES["profiles"]).put_item(
        Item={"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#p1", "sellerName": "Scout"}
    )
    ddb.Table(TABLE_NAMES["catalogs"]).put_item(
        Item={
            "catalogId": "CATALOG#cat1",
            "catalogName": "Fall",
            "ownerAccountId": OWNER_ACCOUNT,
            "isPublic": False,
            "isPublicStr": "false",
            "products": [{"productId": "prod1", "productName": "Caramel", "priceCents": 500, "sortOrder": 0}],
        }
    )
    recorder.attach()

    status, campaign = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event(
            "POST",
            "/api/v1/campaigns",
            body={
                "profileId": "PROFILE#p1",
                "catalogId": "CATALOG#cat1",
                "campaignName": "Fall 2026",
                "campaignYear": 2026,
            },
        ),
    )
    assert status == 201
    encoded_cid = campaign["campaignId"].replace("#", "%23")

    status, _ = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("GET", "/api/v1/campaigns/by-profile/PROFILE%23p1"),
    )
    assert status == 200
    status, _ = _invoke(rest_campaigns_orders.lambda_handler, _event("GET", f"/api/v1/campaigns/{encoded_cid}"))
    assert status == 200
    status, _ = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("PATCH", f"/api/v1/campaigns/{encoded_cid}", body={"campaignName": "Fall Renamed"}),
    )
    assert status == 200
    status, _ = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("PATCH", f"/api/v1/campaigns/{encoded_cid}", body={"catalogId": "CATALOG#cat1"}),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_campaigns_orders.lambda_handler,
        _event("GET", f"/api/ui/campaigns/{encoded_cid}/shell", headers={"hx-request": "true"}),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_campaigns_orders.lambda_handler,
        _event("GET", f"/api/ui/campaigns/{encoded_cid}/orders", headers={"hx-request": "true"}),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_campaigns_orders.lambda_handler,
        _event("GET", f"/api/ui/campaigns/{encoded_cid}/catalog-options", headers={"hx-request": "true"}),
    )
    assert status == 200
    status, _ = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event(
            "PUT",
            f"/api/v1/campaigns/{encoded_cid}/public-settings",
            body={"enabled": True, "allowedPaymentMethods": ["Cash"], "acknowledgementsAccepted": True},
        ),
    )
    assert status == 200
    status, _ = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("GET", f"/api/v1/campaigns/{encoded_cid}/public-settings"),
    )
    assert status == 200

    status, order = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event(
            "POST",
            f"/api/v1/campaigns/{encoded_cid}/orders",
            body={
                "customerName": "Jane Doe",
                "paymentMethod": "Cash",
                "orderDate": "2026-10-01T00:00:00Z",
                "lineItems": [{"productId": "prod1", "quantity": 2}],
            },
        ),
    )
    assert status == 201
    encoded_oid = order["orderId"].replace("#", "%23")

    status, _ = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("GET", f"/api/v1/campaigns/{encoded_cid}/orders"),
    )
    assert status == 200
    status, _ = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("GET", f"/api/v1/campaigns/orders/{encoded_oid}"),
    )
    assert status == 200
    status, _ = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("PATCH", f"/api/v1/campaigns/orders/{encoded_oid}", body={"notes": "Leave at porch"}),
    )
    assert status == 200
    status, _ = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("DELETE", f"/api/v1/campaigns/orders/{encoded_oid}"),
    )
    assert status == 200

    status, remaining_order = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event(
            "POST",
            f"/api/v1/campaigns/{encoded_cid}/orders",
            body={
                "customerName": "Bob Buyer",
                "paymentMethod": "Cash",
                "orderDate": "2026-10-02T00:00:00Z",
                "lineItems": [{"productId": "prod1", "quantity": 1}],
            },
        ),
    )
    assert status == 201
    assert remaining_order["orderId"]
    status, _ = _invoke(rest_campaigns_orders.lambda_handler, _event("DELETE", f"/api/v1/campaigns/{encoded_cid}"))
    assert status == 200

    with recorder.paused():
        ddb.Table(TABLE_NAMES["campaigns"]).put_item(
            Item={
                "profileId": "PROFILE#p1",
                "campaignId": "CAMPAIGN#c-joined",
                "campaignName": "Joined Fall",
                "campaignYear": 2026,
                "catalogId": "CATALOG#cat1",
                "unitId": "UNIT#u-scope",
                "unitCampaignId": "UC#uc-scope",
                "isActive": True,
                "totalOrders": 0,
                "totalRevenueCents": 0,
            }
        )
        ddb.Table(TABLE_NAMES["units"]).put_item(
            Item={
                "pk": "CAMPAIGN_JOIN#CAMPAIGN#c-joined",
                "sk": "GUARD",
                "unitId": "UNIT#u-scope",
                "activeUnitCampaignId": "UC#uc-scope",
            }
        )
        ddb.Table(TABLE_NAMES["units"]).put_item(
            Item={
                "pk": "UC#uc-scope",
                "sk": "METADATA",
                "unitCampaignId": "UC#uc-scope",
                "unitId": "UNIT#u-scope",
                "isActive": True,
            }
        )
        ddb.Table(TABLE_NAMES["units"]).put_item(
            Item={
                "pk": "UC#uc-scope",
                "sk": "MEMBER#PROFILE#p1",
                "unitCampaignId": "UC#uc-scope",
                "unitId": "UNIT#u-scope",
                "profileId": "PROFILE#p1",
                "campaignId": "CAMPAIGN#c-joined",
                "status": "ACTIVE",
            }
        )
        ddb.Table(TABLE_NAMES["unit_campaign_ledger"]).put_item(
            Item={
                "pk": "UC#uc-scope",
                "sk": "CUSTODY#PROFILE#p1#prod1",
                "profileId": "PROFILE#p1",
                "campaignId": "CAMPAIGN#c-joined",
                "productId": "prod1",
                "withScoutQty": 3,
                "version": 1,
            }
        )
    status, custody_order = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event(
            "POST",
            "/api/v1/campaigns/CAMPAIGN%23c-joined/orders",
            body={
                "customerName": "Custody Buyer",
                "paymentMethod": "Cash",
                "orderDate": "2026-10-03T00:00:00Z",
                "fulfillmentMode": "CONSUME_SCOUT_CUSTODY",
                "lineItems": [{"productId": "prod1", "quantity": 2}],
            },
        ),
    )
    assert status == 201
    assert custody_order["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert custody_order["lineItems"][0]["fulfilledQuantity"] == 2
    assert ("dynamodb:ConditionCheckItem", _table_arn(TABLE_NAMES["units"])) in recorder.dynamodb_checks
    units_forbidden_writes = [
        (action, resource)
        for action, resource in recorder.dynamodb_checks
        if resource == _table_arn(TABLE_NAMES["units"])
        and action in {"dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:BatchWriteItem"}
    ]
    assert units_forbidden_writes == []

    idem_body = {
        "customerName": "Idempotent Custody Buyer",
        "paymentMethod": "Cash",
        "orderDate": "2026-10-04T00:00:00Z",
        "fulfillmentMode": "CONSUME_SCOUT_CUSTODY",
        "lineItems": [{"productId": "prod1", "quantity": 1}],
        "idempotencyKey": "scope-create-order-1",
    }
    status, idem_first = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("POST", "/api/v1/campaigns/CAMPAIGN%23c-joined/orders", body=idem_body),
    )
    assert status == 201
    status, idem_replay = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("POST", "/api/v1/campaigns/CAMPAIGN%23c-joined/orders", body=idem_body),
    )
    assert status == 201
    assert idem_replay == idem_first
    status, idem_conflict = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event(
            "POST",
            "/api/v1/campaigns/CAMPAIGN%23c-joined/orders",
            body={**idem_body, "customerName": "Different Buyer"},
        ),
    )
    assert status == 400
    assert idem_conflict["error"]["details"]["subcode"] == "IDEMPOTENCY_CONFLICT"

    zero_body = {
        "customerName": "Zero Custody Buyer",
        "paymentMethod": "Cash",
        "orderDate": "2026-10-05T00:00:00Z",
        "fulfillmentMode": "CONSUME_SCOUT_CUSTODY",
        "lineItems": [{"productId": "prod1", "quantity": 2}],
    }
    status, zero_order = _invoke(
        rest_campaigns_orders.lambda_handler,
        _event("POST", "/api/v1/campaigns/CAMPAIGN%23c-joined/orders", body=zero_body),
    )
    assert status == 201
    assert zero_order["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert zero_order["fulfillmentVersion"] == 0
    assert zero_order["fulfillments"] == []
    assert zero_order["lineItems"][0]["fulfilledQuantity"] == 0

    with recorder.paused():
        ddb.Table(TABLE_NAMES["accounts"]).put_item(
            Item={
                "accountId": OWNER_ACCOUNT,
                "email": "owner@example.com",
                "preferences": {
                    "paymentMethods": [
                        {
                            "name": "Venmo",
                            "qrCodeUrl": f"payment-qr-codes/{OWNER_SUB}/venmo.png",
                        }
                    ]
                },
            }
        )
    status, editor_html = _invoke_html(
        rest_campaigns_orders.lambda_handler,
        _event("GET", "/api/ui/campaigns/CAMPAIGN%23c-joined/orders/new", headers={"hx-request": "true"}),
    )
    assert status == 200
    assert "data-qr-url=" in editor_html
    assert f"payment-qr-codes/{OWNER_SUB}/venmo.png" in editor_html

    qr_object_arn = _object_arn(f"payment-qr-codes/{OWNER_SUB}/venmo.png")
    campaign_stmts = load_role_statements("lambda_campaign_execution")
    assert any(stmt.allows("s3:GetObject", qr_object_arn) for stmt in campaign_stmts)
    for denied_s3 in ("s3:PutObject", "s3:DeleteObject"):
        assert not any(stmt.allows(denied_s3, qr_object_arn) for stmt in campaign_stmts)
    assert not any(stmt.allows("s3:ListBucket", _bucket_arn()) for stmt in campaign_stmts)

    assert ("TransactWriteItems", TABLE_NAMES["campaigns"]) in recorder.dynamodb_calls
    assert ("TransactWriteItems", TABLE_NAMES["profiles"]) in recorder.dynamodb_calls
    assert ("TransactWriteItems", TABLE_NAMES["orders"]) in recorder.dynamodb_calls
    assert ("TransactWriteItems", TABLE_NAMES["unit_campaign_ledger"]) in recorder.dynamodb_calls
    assert ("BatchWriteItem", TABLE_NAMES["orders"]) in recorder.dynamodb_calls
    ledger_deletes = [
        (action, resource)
        for action, resource in recorder.dynamodb_checks
        if resource.startswith(_table_arn(TABLE_NAMES["unit_campaign_ledger"])) and action == "dynamodb:DeleteItem"
    ]
    assert ledger_deletes == []
    assert_within_role_scope("lambda_campaign_execution", recorder)


def test_rest_public_orders_stays_within_public_orders_role(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
) -> None:
    ddb, _ = aws_env
    token = f"tok-{int(time.time())}"
    ddb.Table(TABLE_NAMES["accounts"]).put_item(
        Item={
            "accountId": OWNER_ACCOUNT,
            "email": "owner@example.com",
            "preferences": {"paymentMethods": [{"name": "Venmo", "qrCodeUrl": None}]},
        }
    )
    ddb.Table(TABLE_NAMES["profiles"]).put_item(
        Item={"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#p1", "sellerName": "Scout"}
    )
    ddb.Table(TABLE_NAMES["catalogs"]).put_item(
        Item={
            "catalogId": "CATALOG#cat1",
            "catalogName": "Fall",
            "ownerAccountId": OWNER_ACCOUNT,
            "products": [{"productId": "prod1", "productName": "Caramel", "priceCents": 500, "sortOrder": 0}],
        }
    )
    ddb.Table(TABLE_NAMES["campaigns"]).put_item(
        Item={
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#c1",
            "campaignName": "Fall",
            "catalogId": "CATALOG#cat1",
            "isActive": True,
            "publicOrders": {
                "enabled": True,
                "token": token,
                "allowedPaymentMethods": ["Cash", "Venmo"],
            },
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#c1",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#uc1",
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": "UC#uc1",
            "sk": "METADATA",
            "unitCampaignId": "UC#uc1",
            "unitId": "UNIT#u1",
            "isActive": True,
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": "UC#uc1",
            "sk": "MEMBER#PROFILE#p1",
            "unitCampaignId": "UC#uc1",
            "unitId": "UNIT#u1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#c1",
            "status": "ACTIVE",
        }
    )
    recorder.attach()

    status, offer = _invoke(
        rest_public_orders.lambda_handler,
        _event("GET", f"/api/public/offers/c1/{token}", sub=None),
    )
    assert status == 200
    assert offer["campaignId"] == "c1"

    status, created = _invoke(
        rest_public_orders.lambda_handler,
        _event(
            "POST",
            f"/api/public/offers/c1/{token}/orders",
            sub=None,
            body={
                "firstName": "Ada",
                "lastName": "Buyer",
                "phone": "3035550199",
                "paymentMethod": "Venmo",
                "acknowledgementsAccepted": True,
                "lineItems": [{"productId": "prod1", "quantity": 2}],
            },
        ),
    )
    assert status == 201
    _, campaign_seg, suffix, receipt_token = created["receiptUrl"].strip("/").split("/")

    status, html_offer = _invoke_html(
        rest_public_orders.lambda_handler,
        _event("GET", f"/api/public/offers/c1/{token}", sub=None, headers={"hx-request": "true"}),
    )
    assert status == 200
    assert "order-total" in html_offer

    status, receipt = _invoke(
        rest_public_orders.lambda_handler,
        _event("GET", f"/api/public/receipts/{campaign_seg}/{suffix}/{receipt_token}", sub=None),
    )
    assert status == 200
    assert receipt["totalAmountCents"] == 1000

    with recorder.paused():
        stored_order = (
            ddb.Table(TABLE_NAMES["orders"])
            .get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": created["orderId"]})
            .get("Item")
        )
    assert stored_order is not None
    assert stored_order["unitId"] == "UNIT#u1"
    assert stored_order["unitCampaignId"] == "UC#uc1"

    assert ("GetItem", TABLE_NAMES["units"]) in recorder.dynamodb_calls
    assert ("UpdateItem", TABLE_NAMES["public_order_throttles"]) in recorder.dynamodb_calls
    assert ("TransactWriteItems", TABLE_NAMES["orders"]) in recorder.dynamodb_calls
    assert ("TransactWriteItems", TABLE_NAMES["campaigns"]) in recorder.dynamodb_calls
    assert_within_role_scope("lambda_public_orders_execution", recorder)


def test_unit_ops_role_scope(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
) -> None:
    ddb, s3 = aws_env
    ddb.Table(TABLE_NAMES["accounts"]).put_item(
        Item={"accountId": OWNER_ACCOUNT, "email": "owner@example.com", "givenName": "Ada", "familyName": "Lovelace"}
    )
    ddb.Table(TABLE_NAMES["accounts"]).put_item(Item={"accountId": COLLABORATOR_ACCOUNT, "email": "collab@example.com"})
    ddb.Table(TABLE_NAMES["catalogs"]).put_item(
        Item={
            "catalogId": "CATALOG#cat-u1",
            "catalogName": "Unit Fall",
            "catalogType": "ADMIN_MANAGED",
            "isPublic": True,
            "isDeleted": False,
            "products": [{"productId": "p1", "productName": "Popcorn", "priceCents": 1000, "sortOrder": 0}],
        }
    )
    ddb.Table(TABLE_NAMES["profiles"]).put_item(
        Item={"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#s1", "sellerName": "Scout One"}
    )
    ddb.Table(TABLE_NAMES["profiles"]).put_item(
        Item={"ownerAccountId": COLLABORATOR_ACCOUNT, "profileId": "PROFILE#s2", "sellerName": "Scout Two"}
    )
    ddb.Table(TABLE_NAMES["campaigns"]).put_item(
        Item={
            "profileId": "PROFILE#s1",
            "campaignId": "CAMPAIGN#c-existing",
            "campaignName": "Existing Fall",
            "campaignYear": 2026,
            "catalogId": "CATALOG#cat-u1",
        }
    )
    recorder.attach()

    status, unit = _invoke(
        rest_units.lambda_handler,
        _event(
            "POST",
            "/api/v1/units",
            body={
                "unitType": "Pack",
                "unitNumber": 42,
                "city": "Denver",
                "state": "CO",
                "idempotencyKey": "scope-boot",
            },
        ),
    )
    assert status == 201
    enc_uid = unit["unitId"].replace("#", "%23")

    status, _ = _invoke(rest_units.lambda_handler, _event("GET", "/api/v1/units"))
    assert status == 200
    status, _ = _invoke(rest_units.lambda_handler, _event("GET", f"/api/v1/units/{enc_uid}"))
    assert status == 200
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event("PATCH", f"/api/v1/units/{enc_uid}", body={"displayName": "Pack 42 Denver", "expectedVersion": 1}),
    )
    assert status == 200

    status, inv = _invoke(rest_units.lambda_handler, _event("POST", f"/api/v1/units/{enc_uid}/invites", body={}))
    assert status == 201
    status, _ = _invoke(rest_units.lambda_handler, _event("GET", f"/api/v1/units/{enc_uid}/invites"))
    assert status == 200
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event("POST", "/api/v1/units/invites/redeem", sub=COLLABORATOR_SUB, body={"inviteCode": inv["inviteCode"]}),
    )
    assert status == 200
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event("POST", "/api/v1/units/invites/redeem", sub=OTHER_SUB, body={"inviteCode": "MISSING123456789"}),
    )
    assert status == 404
    status, _ = _invoke(rest_units.lambda_handler, _event("GET", f"/api/v1/units/{enc_uid}/admins"))
    assert status == 200
    status, spare = _invoke(rest_units.lambda_handler, _event("POST", f"/api/v1/units/{enc_uid}/invites", body={}))
    assert status == 201
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event("DELETE", f"/api/v1/units/{enc_uid}/invites/{spare['inviteCode']}"),
    )
    assert status == 200

    status, pm = _invoke(
        rest_units.lambda_handler,
        _event("POST", f"/api/v1/units/{enc_uid}/payment-methods", body={"displayName": "Venmo"}),
    )
    assert status == 201
    mid = pm["paymentMethodId"]
    status, _ = _invoke(rest_units.lambda_handler, _event("GET", f"/api/v1/units/{enc_uid}/payment-methods"))
    assert status == 200
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event(
            "PATCH",
            f"/api/v1/units/{enc_uid}/payment-methods/{mid}",
            body={"displayName": "Zelle", "expectedVersion": 1},
        ),
    )
    assert status == 200
    status, ticket = _invoke(
        rest_units.lambda_handler,
        _event("POST", f"/api/v1/units/{enc_uid}/payment-methods/{mid}/qr-upload", body={"contentType": "image/png"}),
    )
    assert status == 200
    with recorder.paused():
        s3.put_object(Bucket=EXPORTS_BUCKET, Key=ticket["s3Key"], Body=PNG_BYTES, ContentType="image/png")
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event("POST", f"/api/v1/units/{enc_uid}/payment-methods/{mid}/qr-confirm", body={"s3Key": ticket["s3Key"]}),
    )
    assert status == 200
    status, ticket2 = _invoke(
        rest_units.lambda_handler,
        _event("POST", f"/api/v1/units/{enc_uid}/payment-methods/{mid}/qr-upload", body={"contentType": "image/png"}),
    )
    assert status == 200
    with recorder.paused():
        s3.put_object(Bucket=EXPORTS_BUCKET, Key=ticket2["s3Key"], Body=PNG_BYTES, ContentType="image/png")
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event("POST", f"/api/v1/units/{enc_uid}/payment-methods/{mid}/qr-confirm", body={"s3Key": ticket2["s3Key"]}),
    )
    assert status == 200
    status, _ = _invoke(
        rest_units.lambda_handler, _event("DELETE", f"/api/v1/units/{enc_uid}/payment-methods/{mid}/qr")
    )
    assert status == 200

    status, uc = _invoke(
        rest_units.lambda_handler,
        _event(
            "POST",
            f"/api/v1/units/{enc_uid}/campaigns",
            body={"campaignName": "Fall 2026", "campaignYear": 2026, "catalogId": "CATALOG#cat-u1"},
        ),
    )
    assert status == 201
    enc_uc_id = uc["unitCampaignId"].replace("#", "%23")
    status, _ = _invoke(rest_units.lambda_handler, _event("GET", f"/api/v1/units/{enc_uid}/campaigns"))
    assert status == 200
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event(
            "PATCH",
            f"/api/v1/units/{enc_uid}/campaigns/{enc_uc_id}",
            body={"campaignName": "Fall 2026 A", "expectedVersion": 1},
        ),
    )
    assert status == 200
    status, _ = _invoke(rest_units.lambda_handler, _event("GET", f"/api/v1/units/join/{uc['joinCode']}"))
    assert status == 200
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event(
            "POST",
            "/api/v1/units/join",
            body={"joinCode": uc["joinCode"], "profileId": "PROFILE#s1", "campaignId": "CAMPAIGN#c-existing"},
        ),
    )
    assert status == 201
    status, joined_s2 = _invoke(
        rest_units.lambda_handler,
        _event(
            "POST",
            "/api/v1/units/join",
            sub=COLLABORATOR_SUB,
            body={"joinCode": uc["joinCode"], "profileId": "PROFILE#s2"},
        ),
    )
    assert status == 201
    s2_profile = ddb.Table(TABLE_NAMES["profiles"]).get_item(
        Key={"ownerAccountId": COLLABORATOR_ACCOUNT, "profileId": "PROFILE#s2"}
    )["Item"]
    assert s2_profile["latestCampaignId"] == joined_s2["campaignId"]
    status, _ = _invoke(rest_units.lambda_handler, _event("GET", f"/api/v1/units/{enc_uid}/campaigns/{enc_uc_id}"))
    assert status == 200
    uc_pk_value = str(uc["unitCampaignId"])
    with recorder.paused():
        ddb.Table(TABLE_NAMES["unit_campaign_ledger"]).put_item(
            Item={
                "pk": uc_pk_value,
                "sk": "CREDIT_SUMMARY#CAMPAIGN#c-existing",
                "profileId": "PROFILE#s1",
                "campaignId": "CAMPAIGN#c-existing",
                "approvedAmountCents": 2500,
                "byShowAndSellId": {"EVENT#ss-1": {"actualMinutes": 60, "amountCents": 2500}},
            }
        )
        ddb.Table(TABLE_NAMES["unit_campaign_ledger"]).put_item(
            Item={
                "pk": uc_pk_value,
                "sk": "WE_OWE#w-scope",
                "productId": "p1",
                "status": "OPEN",
                "remainingQty": 2,
            }
        )
    status, credits = _invoke(
        rest_units.lambda_handler,
        _event("GET", f"/api/v1/units/{enc_uid}/campaigns/{enc_uc_id}/credits"),
    )
    assert status == 200
    assert credits["totalApprovedAmountCents"] == 2500
    assert credits["scouts"][0]["profileId"] == "PROFILE#s1"
    status, credits_html = _invoke_html(
        rest_units.lambda_handler,
        _event("GET", f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/credits"),
    )
    assert status == 200
    assert 'data-testid="scout-credits-panel"' in credits_html
    status, shell_with_we_owe = _invoke_html(
        rest_units.lambda_handler,
        _event(
            "GET",
            f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/shell",
            query={"tab": "inventory"},
            headers={"hx-request": "true"},
        ),
    )
    assert status == 200
    assert 'id="kw-uc-tab-we-owe"' in shell_with_we_owe
    status, _ = _invoke(rest_units.lambda_handler, _event("GET", "/api/v1/units/memberships"))
    assert status == 200
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event(
            "DELETE",
            f"/api/v1/units/{enc_uid}/campaigns/{enc_uc_id}/members/PROFILE%23s1",
            query={"expectedVersion": "1"},
        ),
    )
    assert status == 200
    status, _ = _invoke(
        rest_units.lambda_handler,
        _event("DELETE", f"/api/v1/units/{enc_uid}/admins/{COLLABORATOR_SUB}"),
    )
    assert status == 200

    assert ("TransactWriteItems", TABLE_NAMES["units"]) in recorder.dynamodb_calls
    assert ("TransactWriteItems", TABLE_NAMES["campaigns"]) in recorder.dynamodb_calls
    assert ("UpdateItem", TABLE_NAMES["public_order_throttles"]) in recorder.dynamodb_calls
    assert ("BatchGetItem", TABLE_NAMES["accounts"]) in recorder.dynamodb_calls
    assert any(
        op == "s3:GetObject" and res.startswith(_object_arn("payment-qr-codes/units/"))
        for op, res in recorder.s3_checks
    )
    assert any(
        op == "s3:PutObject" and res.startswith(_object_arn("payment-qr-codes/units/"))
        for op, res in recorder.s3_checks
    )
    assert any(
        op == "s3:DeleteObject" and res.startswith(_object_arn("payment-qr-codes/units/"))
        for op, res in recorder.s3_checks
    )
    profile_arn = _table_arn(TABLE_NAMES["profiles"])
    profile_forbidden_writes = [
        (action, resource)
        for action, resource in recorder.dynamodb_checks
        if resource.startswith(profile_arn) and action in {"dynamodb:PutItem", "dynamodb:DeleteItem"}
    ]
    assert profile_forbidden_writes == []
    # Only base-table UpdateItem via TransactWriteItems is used for latestCampaignId (never indexes or Put/Delete).
    assert ("dynamodb:UpdateItem", profile_arn) in recorder.dynamodb_checks
    assert ("dynamodb:TransactWriteItems", profile_arn) in recorder.dynamodb_checks
    assert all(
        resource == profile_arn
        for action, resource in recorder.dynamodb_checks
        if action == "dynamodb:UpdateItem" and resource.startswith(profile_arn)
    )
    # assert_no_active_unit_campaign_signups queried the unit_campaign_ledger during member removal.
    assert ("Query", TABLE_NAMES["unit_campaign_ledger"]) in recorder.dynamodb_calls
    assert_within_role_scope("lambda_unit_ops_execution", recorder, allowed_s3_prefixes=("payment-qr-codes/units/",))

    # Static IAM statement check: profiles base-table write statement grants ONLY UpdateItem, ConditionCheckItem, TransactWriteItems.
    statements = load_role_statements("lambda_unit_ops_execution")
    profile_write_stmts = [s for s in statements if profile_arn in s.resources and s.actions & {"dynamodb:UpdateItem"}]
    assert profile_write_stmts
    allowed_profile_actions = {"dynamodb:UpdateItem", "dynamodb:ConditionCheckItem", "dynamodb:TransactWriteItems"}
    for stmt in profile_write_stmts:
        assert stmt.resources == (profile_arn,)
        assert stmt.actions <= allowed_profile_actions


def _ui_form_event(
    method: str,
    path: str,
    *,
    form: dict[str, str] | None = None,
    query: dict[str, str] | None = None,
) -> dict[str, Any]:
    from urllib.parse import urlencode

    headers = {
        "content-type": "application/x-www-form-urlencoded",
        "hx-request": "true",
        "x-requested-with": "fetch",
    }
    return {
        "httpMethod": method,
        "path": path,
        "headers": headers,
        "queryStringParameters": query or {},
        "body": urlencode(form or {}),
        "requestContext": {
            "requestId": "req-scope-ui",
            "authorizer": {"claims": {"sub": OWNER_SUB, "email": "owner@example.com", "token_use": "id", "mfa": False}},
        },
    }


def test_inventory_ops_role_scope(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
) -> None:
    ddb, _ = aws_env
    unit_pk = "UNIT#inv-u1"
    uc_pk = "UC#inv-uc1"
    enc_uc = "UC%23inv-uc1"
    order_id = "ORDER#c-inv1#o1"
    enc_oid = "ORDER%23c-inv1%23o1"

    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": unit_pk,
            "sk": "METADATA",
            "unitId": unit_pk,
            "displayName": "Pack 99",
            "councilNeedBasis": "PHYSICAL_STOCK",
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": unit_pk,
            "sk": f"GRANT#{OWNER_ACCOUNT}",
            "unitId": unit_pk,
            "accountId": OWNER_ACCOUNT,
            "role": "UNIT_ADMIN",
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": uc_pk,
            "sk": "METADATA",
            "unitCampaignId": uc_pk,
            "unitId": unit_pk,
            "campaignName": "Fall 2026",
            "campaignYear": 2026,
            "catalogId": "CATALOG#cat-inv1",
            "isActive": True,
            "version": 1,
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": uc_pk,
            "sk": "MEMBER#PROFILE#s1",
            "unitCampaignId": uc_pk,
            "unitId": unit_pk,
            "profileId": "PROFILE#s1",
            "campaignId": "CAMPAIGN#c-inv1",
            "sellerName": "Avery Scout",
            "status": "ACTIVE",
            "joinedAt": "2026-09-01T00:00:00Z",
            "version": 1,
        }
    )
    ddb.Table(TABLE_NAMES["catalogs"]).put_item(
        Item={
            "catalogId": "CATALOG#cat-inv1",
            "catalogName": "Popcorn",
            "products": [
                {"productId": "PROD#butter", "productName": "Butter", "priceCents": 1000, "sortOrder": 0},
                {"productId": "PROD#salt", "productName": "Salt", "priceCents": 500, "sortOrder": 1},
            ],
        }
    )
    ddb.Table(TABLE_NAMES["unit_campaign_ledger"]).put_item(
        Item={
            "pk": uc_pk,
            "sk": "ALLOC#PROD#butter#EVENT#e1",
            "productId": "PROD#butter",
            "status": "OPEN",
            "remainingQty": 2,
            "version": 1,
        }
    )
    ddb.Table(TABLE_NAMES["unit_campaign_ledger"]).put_item(
        Item={
            "pk": uc_pk,
            "sk": "WE_OWE#w1",
            "productId": "PROD#butter",
            "status": "OPEN",
            "remainingQty": 3,
            "reservedQty": 1,
        }
    )
    ddb.Table(TABLE_NAMES["orders"]).put_item(
        Item={
            "campaignId": "CAMPAIGN#c-inv1",
            "orderId": order_id,
            "profileId": "PROFILE#s1",
            "unitId": unit_pk,
            "unitCampaignId": uc_pk,
            "orderSortKey": f"2026-10-01T00:00:00.000000Z#{order_id}",
            "orderDate": "2026-10-01",
            "status": "CONFIRMED",
            "customerName": "Secret Buyer",
            "customerPhone": "3035550101",
            "customerEmail": "secret@example.com",
            "customerAddress": {"street": "123 Secret Ln"},
            "notes": "Gate code 9999",
            "receiptToken": "secret-tok",
            "fulfillmentVersion": 0,
            "fulfillments": [],
            "totalAmountCents": 6000,
            "lineItems": [
                {
                    "lineItemId": "line-1",
                    "productId": "PROD#butter",
                    "productName": "Butter",
                    "quantity": 6,
                    "fulfilledQuantity": 0,
                }
            ],
        }
    )

    def _ledger_item(sk: str) -> dict[str, Any]:
        with recorder.paused():
            item = ddb.Table(TABLE_NAMES["unit_campaign_ledger"]).get_item(Key={"pk": uc_pk, "sk": sk}).get("Item")
        return dict(item) if item else {}

    def _bal_version(product_id: str) -> int:
        item = _ledger_item(ledger_store.balance_sk(product_id))
        return int(item.get("version", 0))

    def _custody_version(product_id: str) -> int:
        item = _ledger_item(ledger_store.custody_sk("PROFILE#s1", product_id))
        return int(item.get("version", 0))

    recorder.attach()

    status, _ = _invoke(
        rest_inventory.lambda_handler,
        _event("GET", f"/api/v1/inventory/unit-campaigns/{enc_uc}"),
    )
    assert status == 200
    status, _ = _invoke(
        rest_inventory.lambda_handler,
        _event(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{enc_uc}/receipts",
            body={"productId": "PROD#butter", "quantity": 10, "expectedVersion": 0},
        ),
    )
    assert status == 201
    status, _ = _invoke(
        rest_inventory.lambda_handler,
        _event(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{enc_uc}/adjustments",
            body={"productId": "PROD#butter", "quantityDelta": 2, "reason": "Found tin", "expectedVersion": 1},
        ),
    )
    assert status == 201
    status, zero_council = _invoke(
        rest_inventory.lambda_handler,
        _event(
            "PATCH",
            f"/api/v1/inventory/unit-campaigns/{enc_uc}/council-on-order",
            body={"productId": "PROD#butter", "quantityDelta": 0, "expectedVersion": 2},
        ),
    )
    assert status == 400
    assert zero_council["errorCode"] == "INVALID_INPUT"
    status, council_body = _invoke(
        rest_inventory.lambda_handler,
        _event(
            "PATCH",
            f"/api/v1/inventory/unit-campaigns/{enc_uc}/council-on-order",
            body={"productId": "PROD#butter", "quantityDelta": 3, "expectedVersion": 2},
        ),
    )
    assert status == 200
    assert council_body["balance"]["councilOnOrderQty"] == 3
    status, _ = _invoke(
        rest_inventory.lambda_handler,
        _event(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{enc_uc}/receipts",
            body={"productId": "PROD#salt", "quantity": 5, "expectedVersion": 0},
        ),
    )
    assert status == 201
    status, _ = _invoke(
        rest_inventory.lambda_handler,
        _event(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{enc_uc}/custody/issue",
            body={
                "profileId": "PROFILE#s1",
                "productId": "PROD#salt",
                "quantity": 2,
                "expectedBalanceVersion": 1,
                "expectedCustodyVersion": 0,
            },
        ),
    )
    assert status == 201
    status, _ = _invoke(
        rest_inventory.lambda_handler,
        _event(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{enc_uc}/custody/issue",
            body={
                "profileId": "PROFILE#s1",
                "productId": "PROD#butter",
                "quantity": 4,
                "expectedBalanceVersion": 3,
                "expectedCustodyVersion": 0,
            },
        ),
    )
    assert status == 201
    status, batch_return = _invoke(
        rest_inventory.lambda_handler,
        _event(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{enc_uc}/custody/return",
            body={
                "profileId": "PROFILE#s1",
                "items": [
                    {
                        "productId": "PROD#butter",
                        "quantity": 1,
                        "expectedBalanceVersion": _bal_version("PROD#butter"),
                        "expectedCustodyVersion": _custody_version("PROD#butter"),
                    },
                    {
                        "productId": "PROD#salt",
                        "quantity": 1,
                        "expectedBalanceVersion": _bal_version("PROD#salt"),
                        "expectedCustodyVersion": _custody_version("PROD#salt"),
                    },
                ],
                "reason": "Batch scout return",
            },
        ),
    )
    assert status == 201
    assert len(batch_return["balances"]) == 2
    assert len(batch_return["custodies"]) == 2
    assert len(batch_return["movements"]) == 2
    status, _ = _invoke(
        rest_inventory.lambda_handler,
        _event("GET", f"/api/v1/inventory/unit-campaigns/{enc_uc}/movements"),
    )
    assert status == 200
    status, orders_resp = _invoke(
        rest_inventory.lambda_handler,
        _event("GET", f"/api/v1/inventory/unit-campaigns/{enc_uc}/unit-orders"),
    )
    assert status == 200
    assert "Secret Buyer" not in json.dumps(orders_resp)

    fv = 0
    status, scout_src_rejected = _invoke(
        rest_inventory.lambda_handler,
        _event(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{enc_uc}/orders/{enc_oid}/fulfill",
            body={
                "lineItemId": "line-1",
                "source": "SCOUT_CUSTODY",
                "quantity": 1,
                "expectedFulfillmentVersion": fv,
            },
        ),
    )
    assert status == 400
    assert scout_src_rejected["errorCode"] == "INVALID_INPUT"

    for source, expected_source in (
        ("KERNEL_STOCK", "KERNEL_STOCK"),
        ("COUNCIL_DIRECT", "COUNCIL_DIRECT"),
        ("EXTERNAL_COUNCIL", "COUNCIL_DIRECT"),
    ):
        status, fulfilled = _invoke(
            rest_inventory.lambda_handler,
            _event(
                "POST",
                f"/api/v1/inventory/unit-campaigns/{enc_uc}/orders/{enc_oid}/fulfill",
                body={
                    "lineItemId": "line-1",
                    "source": source,
                    "quantity": 1,
                    "expectedFulfillmentVersion": fv,
                },
            ),
        )
        assert status == 200
        assert fulfilled["fulfillment"]["source"] == expected_source
        assert "totalAmountCents" not in fulfilled["order"]
        assert "status" not in fulfilled["order"]
        fv = fulfilled["order"]["fulfillmentVersion"]
        fid = fulfilled["fulfillment"]["fulfillmentId"]
        status, missing_reason = _invoke(
            rest_inventory.lambda_handler,
            _event(
                "POST",
                f"/api/v1/inventory/unit-campaigns/{enc_uc}/orders/{enc_oid}/fulfillments/{fid}/reverse",
                body={"expectedFulfillmentVersion": fv},
            ),
        )
        assert status == 400
        assert missing_reason["errorCode"] == "INVALID_INPUT"
        status, blank_reason = _invoke(
            rest_inventory.lambda_handler,
            _event(
                "POST",
                f"/api/v1/inventory/unit-campaigns/{enc_uc}/orders/{enc_oid}/fulfillments/{fid}/reverse",
                body={"expectedFulfillmentVersion": fv, "reason": "   "},
            ),
        )
        assert status == 400
        assert blank_reason["errorCode"] == "INVALID_INPUT"
        status, reversed_resp = _invoke(
            rest_inventory.lambda_handler,
            _event(
                "POST",
                f"/api/v1/inventory/unit-campaigns/{enc_uc}/orders/{enc_oid}/fulfillments/{fid}/reverse",
                body={"expectedFulfillmentVersion": fv, "reason": "Undo fulfillment"},
            ),
        )
        assert status == 200
        fv = reversed_resp["order"]["fulfillmentVersion"]

    status, stock_html = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event("GET", f"/api/ui/inventory/unit-campaigns/{enc_uc}/stock"),
    )
    assert status == 200
    assert "kw-stock-receipt-dialog" in stock_html
    status, custody_html = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event("GET", f"/api/ui/inventory/unit-campaigns/{enc_uc}/custody"),
    )
    assert status == 200
    assert "kw-issue-custody-dialog" in custody_html
    status, _ = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{enc_uc}/receipts",
            form={"productId": "PROD#butter", "quantity": "2", "expectedVersion": str(_bal_version("PROD#butter"))},
        ),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{enc_uc}/adjustments",
            form={
                "productId": "PROD#butter",
                "quantityDelta": "-1",
                "reason": "Sample",
                "expectedVersion": str(_bal_version("PROD#butter")),
            },
        ),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{enc_uc}/council-on-order",
            form={
                "productId": "PROD#butter",
                "quantityDelta": "4",
                "expectedVersion": str(_bal_version("PROD#butter")),
            },
        ),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{enc_uc}/custody/issue",
            form={
                "profileId": "PROFILE#s1",
                "productId": "PROD#butter",
                "quantity": "1",
                "expectedBalanceVersion": str(_bal_version("PROD#butter")),
            },
        ),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{enc_uc}/custody/return",
            form={
                "profileId": "PROFILE#s1",
                "productId": "PROD#butter",
                "quantity": "1",
                "expectedBalanceVersion": str(_bal_version("PROD#butter")),
                "expectedCustodyVersion": str(_custody_version("PROD#butter")),
            },
        ),
    )
    assert status == 200
    status, _ = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event("GET", f"/api/ui/inventory/unit-campaigns/{enc_uc}/movements"),
    )
    assert status == 200
    status, html_fulfill = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event("GET", f"/api/ui/inventory/unit-campaigns/{enc_uc}/fulfillment"),
    )
    assert status == 200
    assert "Secret Buyer" not in html_fulfill
    status, _ = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{enc_uc}/orders/{enc_oid}/fulfill",
            form={
                "lineItemId": "line-1",
                "source": "KERNEL_STOCK",
                "quantity": "1",
                "expectedFulfillmentVersion": str(fv),
            },
        ),
    )
    assert status == 200
    with recorder.paused():
        refreshed = (
            ddb.Table(TABLE_NAMES["orders"])
            .get_item(Key={"campaignId": "CAMPAIGN#c-inv1", "orderId": order_id})
            .get("Item", {})
        )
    latest_fid = refreshed["fulfillments"][-1]["fulfillmentId"]
    next_fv = refreshed["fulfillmentVersion"]
    status, _ = _invoke_html(
        rest_inventory.lambda_handler,
        _ui_form_event(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{enc_uc}/orders/{enc_oid}/fulfillments/{latest_fid}/reverse",
            form={"expectedFulfillmentVersion": str(next_fv), "reason": "UI reverse"},
        ),
    )
    assert status == 200

    assert ("TransactWriteItems", TABLE_NAMES["unit_campaign_ledger"]) in recorder.dynamodb_calls
    assert ("TransactWriteItems", TABLE_NAMES["orders"]) in recorder.dynamodb_calls
    assert all(table != TABLE_NAMES["accounts"] for _, table in recorder.dynamodb_calls)
    assert all(table != TABLE_NAMES["shares"] for _, table in recorder.dynamodb_calls)
    assert all(table != TABLE_NAMES["campaigns"] for _, table in recorder.dynamodb_calls)
    ledger_deletes = [
        (action, resource)
        for action, resource in recorder.dynamodb_checks
        if resource.startswith(_table_arn(TABLE_NAMES["unit_campaign_ledger"])) and action == "dynamodb:DeleteItem"
    ]
    assert ledger_deletes == []
    order_puts_deletes = [
        (action, resource)
        for action, resource in recorder.dynamodb_checks
        if resource.startswith(_table_arn(TABLE_NAMES["orders"]))
        and action in {"dynamodb:PutItem", "dynamodb:DeleteItem"}
    ]
    assert order_puts_deletes == []
    unit_writes = [
        (action, resource)
        for action, resource in recorder.dynamodb_checks
        if resource.startswith(_table_arn(TABLE_NAMES["units"]))
        and action
        in {
            "dynamodb:PutItem",
            "dynamodb:UpdateItem",
            "dynamodb:DeleteItem",
            "dynamodb:ConditionCheckItem",
            "dynamodb:TransactWriteItems",
        }
    ]
    assert unit_writes == []
    assert all(action != "dynamodb:Scan" for action, _ in recorder.dynamodb_checks)
    assert_within_role_scope("lambda_inventory_ops_execution", recorder)

    inv_statements = load_role_statements("lambda_inventory_ops_execution")
    for denied_action, denied_resource in (
        ("dynamodb:GetItem", _table_arn(TABLE_NAMES["shares"])),
        ("dynamodb:Query", _table_arn(TABLE_NAMES["shares"])),
        ("dynamodb:GetItem", _table_arn(TABLE_NAMES["campaigns"])),
        ("dynamodb:Query", _table_arn(TABLE_NAMES["campaigns"])),
        ("dynamodb:DeleteItem", _table_arn(TABLE_NAMES["unit_campaign_ledger"])),
        ("dynamodb:PutItem", _table_arn(TABLE_NAMES["orders"])),
        ("dynamodb:DeleteItem", _table_arn(TABLE_NAMES["orders"])),
    ):
        assert not any(stmt.allows(denied_action, denied_resource) for stmt in inv_statements), (
            f"lambda_inventory_ops_execution must deny {denied_action} on {denied_resource}"
        )
