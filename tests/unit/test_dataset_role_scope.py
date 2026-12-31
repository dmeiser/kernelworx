from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

import boto3
import hcl2
import pytest
from moto import mock_aws

from src.handlers import rest_datasets
from src.storage import unit_ledger as ledger
from src.utils.dynamodb import reset_dynamodb_resource
from tests.unit.table_schemas import TABLE_NAMES, get_all_table_schemas
from tests.unit.test_rest_datasets import (
    ADMIN_SUB,
    CAT_ID,
    CID_1,
    CID_GUARDED,
    CID_SOLO,
    EID,
    OWNER_SUB,
    P_CHOC,
    PID_1,
    READER_SUB,
    STRANGER_SUB,
    UC_PK,
    UNIT2_PK,
    UNIT_PK,
    WRITER_SUB,
    _seed_all,
)
from tests.unit.test_rest_role_scopes import (
    REGION,
    DynamoDbAndS3CallRecorder,
    assert_within_role_scope,
    load_role_statements,
)

IAM_MAIN_TF = Path(__file__).resolve().parents[2] / "tofu" / "application" / "modules" / "iam" / "main.tf"
ROLE_LABEL = "lambda_dataset_execution"
EXPECTED_DATASET_TABLE_KEYS = [
    "units",
    "unit_campaign_ledger",
    "orders",
    "campaigns",
    "profiles",
    "shares",
    "catalogs",
]
ALLOWED_DDB_ACTIONS = {"dynamodb:GetItem", "dynamodb:Query", "dynamodb:BatchGetItem"}
ALLOWED_BOTOCORE_OPS = {"GetItem", "Query", "BatchGetItem"}


def _unquote_key(key: Any) -> Any:
    return key[1:-1] if isinstance(key, str) and key.startswith('"') and key.endswith('"') else key


def _clean_hcl(value: Any) -> Any:
    if isinstance(value, dict):
        return {_unquote_key(k): _clean_hcl(v) for k, v in value.items() if k not in ("__is_block__", "__comments__")}
    if isinstance(value, list):
        return [_clean_hcl(v) for v in value]
    if isinstance(value, str) and value.startswith('"') and value.endswith('"'):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _iam_hcl_doc() -> dict[str, Any]:
    with IAM_MAIN_TF.open() as handle:
        return _clean_hcl(hcl2.load(handle))


def _named_blocks(doc: Mapping[str, Any], top_key: str, block_type: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for entry in doc.get(top_key, []):
        for btype, bodies in entry.items():
            if btype != block_type:
                continue
            for label, body in bodies.items():
                out[str(label)] = body[0] if isinstance(body, list) and len(body) == 1 else body
    return out


@pytest.fixture
def aws_env(aws_credentials: None) -> Iterator[Any]:
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name=REGION)
        for schema in get_all_table_schemas():
            ddb.create_table(**schema).wait_until_exists()
        reset_dynamodb_resource()
        _seed_all(ddb)
        yield ddb
        reset_dynamodb_resource()


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> DynamoDbAndS3CallRecorder:
    return DynamoDbAndS3CallRecorder(monkeypatch)


def _invoke(
    method: str, path: str, *, sub: str = ADMIN_SUB, query: dict[str, str] | None = None, htmx: bool = False
) -> int:
    headers: dict[str, str] = {"content-type": "application/json"}
    if htmx:
        headers["hx-request"] = "true"
    event = {
        "httpMethod": method,
        "path": path,
        "headers": headers,
        "queryStringParameters": query or {},
        "body": "",
        "requestContext": {
            "requestId": "req-ds-scope",
            "authorizer": {"claims": {"sub": sub, "token_use": "id", "mfa": False}},
        },
    }
    resp = rest_datasets.lambda_handler(event, None)
    return int(resp["statusCode"])


def test_lambda_dataset_execution_hcl_policy_shape() -> None:
    doc = _iam_hcl_doc()
    roles = _named_blocks(doc, "resource", "aws_iam_role")
    assert ROLE_LABEL in roles

    policies = _named_blocks(doc, "resource", "aws_iam_role_policy")
    role_policy = policies["lambda_dataset_dynamodb"]
    assert role_policy["role"] == "${aws_iam_role.lambda_dataset_execution.id}"
    assert role_policy["policy"] == "${data.aws_iam_policy_document.lambda_dataset_dynamodb.json}"

    policy_docs = _named_blocks(doc, "data", "aws_iam_policy_document")
    dataset_doc = policy_docs["lambda_dataset_dynamodb"]
    statements = dataset_doc["statement"]
    stmts = statements if isinstance(statements, list) else [statements]
    assert len(stmts) == 1
    stmt = stmts[0]
    assert stmt["effect"] == "Allow"
    assert set(stmt["actions"]) == ALLOWED_DDB_ACTIONS
    assert stmt["resources"] == "${concat(local.dataset_table_arns, local.dataset_index_arns)}"

    locals_merged: dict[str, Any] = {}
    for loc in doc.get("locals", []):
        locals_merged.update(loc)
    assert locals_merged["dataset_table_keys"] == EXPECTED_DATASET_TABLE_KEYS
    assert len(locals_merged["dataset_table_keys"]) == 7
    assert "local.dataset_table_keys" in str(locals_merged["dataset_table_arns"])
    assert "/index/*" in str(locals_merged["dataset_index_arns"])

    # Cross-check shared policy statement loader used by assert_within_role_scope.
    stmts_loaded = load_role_statements(ROLE_LABEL)
    assert len(stmts_loaded) == 1
    assert set(stmts_loaded[0].actions) == ALLOWED_DDB_ACTIONS


def test_all_7_dataset_routes_stay_within_lambda_dataset_execution(
    aws_env: Any, recorder: DynamoDbAndS3CallRecorder
) -> None:
    enc_uc = quote(UC_PK, safe="")
    enc_eid = quote(EID, safe="")
    enc_cid = quote(CID_1, safe="")
    recorder.attach()

    statuses = [
        # 1. Unit campaign dataset REST
        _invoke("GET", f"/api/v1/datasets/unit-campaigns/{enc_uc}/dataset"),
        # 2. Order lines REST (two pages via nextToken cursor)
        _invoke("GET", f"/api/v1/datasets/unit-campaigns/{enc_uc}/order-lines", query={"limit": "2"}),
        # 3. Show & Sell dataset REST (live + immutable snapshot)
        _invoke("GET", f"/api/v1/datasets/show-and-sells/{enc_eid}/dataset"),
        _invoke("GET", f"/api/v1/datasets/show-and-sells/{enc_eid}/dataset", query={"finalizationVersion": "1"}),
        # 4. Scout campaign dataset REST (Owner, WRITE, READ share, guard-resolved UC, standalone)
        _invoke("GET", f"/api/v1/datasets/scout-campaigns/{enc_cid}/dataset", sub=OWNER_SUB),
        _invoke("GET", f"/api/v1/datasets/scout-campaigns/{enc_cid}/dataset", sub=WRITER_SUB),
        _invoke("GET", f"/api/v1/datasets/scout-campaigns/{enc_cid}/dataset", sub=READER_SUB),
        _invoke("GET", f"/api/v1/datasets/scout-campaigns/{quote(CID_GUARDED, safe='')}/dataset", sub=OWNER_SUB),
        _invoke("GET", f"/api/v1/datasets/scout-campaigns/{quote(CID_SOLO, safe='')}/dataset", sub=OWNER_SUB),
        # 5. Calendar data REST (Owner + Unit Admin non-profile paths)
        _invoke("GET", f"/api/v1/datasets/scout-campaigns/{enc_cid}/calendar-data", sub=OWNER_SUB),
        _invoke("GET", f"/api/v1/datasets/scout-campaigns/{enc_cid}/calendar-data", sub=ADMIN_SUB),
        # 6-7. UI dataset routes
        _invoke("GET", f"/api/ui/datasets/unit-campaigns/{enc_uc}/reports", htmx=True),
        _invoke("GET", f"/api/ui/datasets/show-and-sells/{enc_eid}/report", htmx=True),
    ]
    assert statuses == [200] * len(statuses)

    # Non-admin negative auth probes also stay read-only and in scope.
    assert _invoke("GET", f"/api/v1/datasets/unit-campaigns/{enc_uc}/dataset", sub=STRANGER_SUB) == 404
    assert _invoke("GET", f"/api/v1/datasets/scout-campaigns/{enc_cid}/calendar-data", sub=READER_SUB) == 403

    # Drain order-lines pagination cursor so ExclusiveStartKey path is exercised.
    next_token: str | None = None
    while True:
        raw_page = rest_datasets.lambda_handler(_order_lines_page_event(UC_PK, "2", next_token or ""), None)
        assert int(raw_page["statusCode"]) == 200
        next_token = json.loads(raw_page["body"])["nextToken"]
        if next_token is None:
            break

    assert recorder.dynamodb_calls and recorder.dynamodb_checks
    botocore_ops = {op for op, _ in recorder.dynamodb_calls}
    assert botocore_ops == ALLOWED_BOTOCORE_OPS

    iam_actions = {act for act, _ in recorder.dynamodb_checks}
    assert iam_actions == ALLOWED_DDB_ACTIONS
    for forbidden in (
        "dynamodb:Scan",
        "dynamodb:PutItem",
        "dynamodb:UpdateItem",
        "dynamodb:DeleteItem",
        "dynamodb:BatchWriteItem",
        "dynamodb:TransactWriteItems",
    ):
        assert forbidden not in iam_actions

    declared_table_names = {TABLE_NAMES[k] for k in EXPECTED_DATASET_TABLE_KEYS}
    used_tables = {table for _, table in recorder.dynamodb_calls}
    assert used_tables == declared_table_names
    assert TABLE_NAMES["accounts"] not in used_tables
    assert TABLE_NAMES["invites"] not in used_tables
    assert TABLE_NAMES["public_order_throttles"] not in used_tables

    declared_table_arns = {f"arn:aws:dynamodb:table/{t}" for t in declared_table_names}
    for _, resource in recorder.dynamodb_checks:
        assert any(resource == arn or resource.startswith(f"{arn}/index/") for arn in declared_table_arns), (
            f"resource outside declared dataset tables: {resource}"
        )

    assert recorder.s3_checks == [] and recorder.s3_prefixes == []
    assert_within_role_scope(ROLE_LABEL, recorder)


def _order_lines_page_event(uc_id: str, limit: str, token: str) -> dict[str, Any]:
    query: dict[str, str] = {"limit": limit}
    if token:
        query["nextToken"] = token
    return {
        "httpMethod": "GET",
        "path": f"/api/v1/datasets/unit-campaigns/{quote(uc_id, safe='')}/order-lines",
        "headers": {"content-type": "application/json"},
        "queryStringParameters": query,
        "body": "",
        "requestContext": {
            "requestId": "req-ds-scope-page",
            "authorizer": {"claims": {"sub": ADMIN_SUB, "token_use": "id", "mfa": False}},
        },
    }


def _invoke_full(
    method: str,
    path: str,
    *,
    sub: str = ADMIN_SUB,
    query: dict[str, str] | None = None,
    htmx: bool = False,
) -> dict[str, Any]:
    headers: dict[str, str] = {"content-type": "application/json"}
    if htmx:
        headers["hx-request"] = "true"
    event = {
        "httpMethod": method,
        "path": path,
        "headers": headers,
        "queryStringParameters": query or {},
        "body": "",
        "requestContext": {
            "requestId": "req-ds-scope-extra",
            "authorizer": {"claims": {"sub": sub, "token_use": "id", "mfa": False}},
        },
    }
    return dict(rest_datasets.lambda_handler(event, None))


def test_cross_partition_scout_dataset_and_campaign_reports_hub_role_scope(
    aws_env: Any, recorder: DynamoDbAndS3CallRecorder
) -> None:
    uc_hist = "UC#uc-ds-hist-scope"
    eid_hist = "EVENT#ev-ds-hist-scope"
    ledger_table = aws_env.Table(TABLE_NAMES["unit_campaign_ledger"])
    aws_env.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": uc_hist,
            "sk": "METADATA",
            "unitCampaignId": uc_hist,
            "unitId": UNIT2_PK,
            "campaignName": "Winter 2025",
            "campaignYear": 2025,
            "catalogId": CAT_ID,
            "isActive": False,
            "version": 1,
        }
    )
    ledger_table.put_item(
        Item={
            "pk": uc_hist,
            "sk": eid_hist,
            "showAndSellId": eid_hist,
            "unitId": UNIT2_PK,
            "unitCampaignId": uc_hist,
            "locationName": "Winter Booth",
            "startAt": "2025-12-10T15:00:00Z",
            "endAt": "2025-12-10T18:00:00Z",
            "status": "FINALIZED",
        }
    )
    ledger_table.put_item(
        Item={
            "pk": uc_hist,
            "sk": ledger.credit_summary_sk(CID_1),
            "campaignId": CID_1,
            "profileId": PID_1,
            "approvedAmountCents": 2500,
            "byShowAndSellId": {eid_hist: {"amountCents": 2500, "actualMinutes": 60}},
            "version": 1,
        }
    )
    ledger_table.put_item(
        Item={
            "pk": uc_hist,
            "sk": ledger.custody_sk(PID_1, P_CHOC),
            "profileId": PID_1,
            "unitCampaignId": uc_hist,
            "campaignId": CID_1,
            "productId": P_CHOC,
            "withScoutQty": 6,
            "version": 1,
        }
    )

    recorder.attach()
    enc_cid = quote(CID_1, safe="")
    scout_resp = _invoke_full("GET", f"/api/v1/datasets/scout-campaigns/{enc_cid}/dataset", sub=OWNER_SUB)
    assert int(scout_resp["statusCode"]) == 200, scout_resp["body"]
    scout_body = json.loads(scout_resp["body"])
    assert scout_body["creditSummary"]["approvedAmountCents"] == 1500 + 2500
    assert eid_hist in scout_body["creditSummary"]["byShowAndSellId"]
    custody = scout_body["custody"]
    assert len(custody) == 3
    hist_custody = [c for c in custody if c["unitCampaignId"] == uc_hist and c["productId"] == P_CHOC]
    assert len(hist_custody) == 1 and hist_custody[0]["withScoutQty"] == 6

    hub_unit = _invoke_full("GET", "/api/ui/datasets/campaign-reports", sub=ADMIN_SUB, htmx=True)
    assert int(hub_unit["statusCode"]) == 200, hub_unit["body"]
    assert 'data-mode="unit"' in hub_unit["body"] and 'data-kw-replace-url="/campaign-reports/unit/' in hub_unit["body"]

    hub_scout = _invoke_full("GET", "/api/ui/datasets/campaign-reports", sub=OWNER_SUB, htmx=True)
    assert int(hub_scout["statusCode"]) == 200, hub_scout["body"]
    assert (
        'data-mode="scout"' in hub_scout["body"]
        and 'data-kw-replace-url="/campaign-reports/scout/' in hub_scout["body"]
    )

    unauthorized_probes = [
        _invoke_full(
            "GET",
            "/api/ui/datasets/campaign-reports",
            sub=OWNER_SUB,
            query={"mode": "unit", "unitId": UNIT_PK},
            htmx=True,
        ),
        _invoke_full(
            "GET",
            "/api/ui/datasets/campaign-reports",
            sub=OWNER_SUB,
            query={"mode": "unit", "unitCampaignId": UC_PK},
            htmx=True,
        ),
        _invoke_full(
            "GET",
            "/api/ui/datasets/campaign-reports",
            sub=ADMIN_SUB,
            query={"mode": "scout", "profileId": PID_1},
            htmx=True,
        ),
        _invoke_full(
            "GET",
            "/api/ui/datasets/campaign-reports",
            sub=ADMIN_SUB,
            query={"mode": "scout", "campaignId": CID_1},
            htmx=True,
        ),
    ]
    for resp in unauthorized_probes:
        assert int(resp["statusCode"]) == 404
        assert "kw-campaign-reports-not-found" in resp["body"]

    assert recorder.dynamodb_calls and recorder.dynamodb_checks
    botocore_ops = {op for op, _ in recorder.dynamodb_calls}
    assert botocore_ops <= ALLOWED_BOTOCORE_OPS
    assert all(act != "dynamodb:Scan" for act, _ in recorder.dynamodb_checks)
    assert any("profileId-sk-index" in resource for _, resource in recorder.dynamodb_checks)
    declared_table_names = {TABLE_NAMES[k] for k in EXPECTED_DATASET_TABLE_KEYS}
    assert {table for _, table in recorder.dynamodb_calls} <= declared_table_names
    assert recorder.s3_checks == [] and recorder.s3_prefixes == []
    assert_within_role_scope(ROLE_LABEL, recorder)


def test_dataset_role_scope_verifier_rejects_forbidden_operations(
    recorder: DynamoDbAndS3CallRecorder,
) -> None:
    forbidden_checks = [
        ("dynamodb:Scan", f"arn:aws:dynamodb:table/{TABLE_NAMES['unit_campaign_ledger']}"),
        ("dynamodb:PutItem", f"arn:aws:dynamodb:table/{TABLE_NAMES['unit_campaign_ledger']}"),
        ("dynamodb:Query", f"arn:aws:dynamodb:table/{TABLE_NAMES['invites']}"),
        ("dynamodb:GetItem", f"arn:aws:dynamodb:table/{TABLE_NAMES['accounts']}"),
    ]
    recorder.dynamodb_calls[:] = [("GetItem", TABLE_NAMES["unit_campaign_ledger"])]
    for action, arn in forbidden_checks:
        recorder.dynamodb_checks[:] = [(action, arn)]
        with pytest.raises(AssertionError, match="denied|dynamodb:Scan"):
            assert_within_role_scope(ROLE_LABEL, recorder)

    recorder.dynamodb_checks[:] = [("dynamodb:GetItem", f"arn:aws:dynamodb:table/{TABLE_NAMES['units']}")]
    recorder.s3_checks[:] = [("s3:GetObject", "arn:aws:s3:::kernelworx-exports-ue1-dev/reports/x.csv")]
    with pytest.raises(AssertionError, match="denied"):
        assert_within_role_scope(ROLE_LABEL, recorder)
