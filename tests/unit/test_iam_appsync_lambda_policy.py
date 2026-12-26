from __future__ import annotations

import json
from pathlib import Path

import hcl2

REPO_ROOT = Path(__file__).resolve().parents[2]
IAM_MODULE = REPO_ROOT / "tofu" / "application" / "modules" / "iam" / "main.tf"

EXPECTED_COUNT_EXPR = "length(local.lambda_invoke_arns) > 0 ? 1 : 0"


def _norm(value):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in ("__is_block__", "__comments__"):
                continue
            out[_norm(k)] = _norm(v)
        return out
    if isinstance(value, list):
        return [_norm(v) for v in value]
    if isinstance(value, str) and value.startswith('"') and value.endswith('"'):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _load() -> dict:
    with IAM_MODULE.open() as f:
        return _norm(hcl2.load(f))


def _find(blocks: list[dict], btype: str, name: str) -> dict:
    matches = [b[btype][name] for b in blocks if btype in b and name in b[btype]]
    assert len(matches) == 1, f"expected exactly one {btype}.{name}, got {len(matches)}"
    return matches[0]


def _unwrap_interpolation(value: str) -> str:
    if value.startswith("${") and value.endswith("}"):
        return value[2:-1]
    return value


def test_appsync_lambda_policy_document_is_count_guarded():
    doc = _find(_load()["data"], "aws_iam_policy_document", "appsync_lambda")
    assert _unwrap_interpolation(doc["count"]) == EXPECTED_COUNT_EXPR


def test_appsync_lambda_role_policy_is_count_guarded():
    policy = _find(_load()["resource"], "aws_iam_role_policy", "appsync_lambda")
    assert _unwrap_interpolation(policy["count"]) == EXPECTED_COUNT_EXPR


def test_appsync_lambda_resources_have_no_wildcard_fallback():
    doc = _find(_load()["data"], "aws_iam_policy_document", "appsync_lambda")
    (statement,) = doc["statement"]
    assert statement["actions"] == ["lambda:InvokeFunction"]
    raw = statement["resources"]
    raw = raw if isinstance(raw, list) else [raw]
    resources = [_unwrap_interpolation(r) for r in raw]
    assert resources == ["local.lambda_invoke_arns"]
    assert "*" not in resources
