from __future__ import annotations

import io

import hcl2
import pytest

from tests.unit.test_edge_security import (
    TF_APP,
    _clean,
    first_resource,
    load_hcl,
)

S3_MODULE = TF_APP / "modules" / "s3" / "main.tf"
CLOUDFRONT_MODULE = TF_APP / "modules" / "cloudfront" / "main.tf"


def _parse_jsonencode_policy(policy_expr: str) -> dict:
    prefix = "${jsonencode("
    assert isinstance(policy_expr, str) and policy_expr.startswith(prefix) and policy_expr.endswith(")}"), (
        "expected a jsonencode(...) policy expression"
    )
    inner = policy_expr[len(prefix) : -2]
    return _clean(hcl2.load(io.StringIO(f"policy = {inner}")))["policy"]


def _norm_expr(value: str) -> str:
    if isinstance(value, str):
        return value.replace("${", "").replace("}", "")
    return value


def _stmt_value(stmt: dict, *keys: str):
    for key in keys:
        if key in stmt:
            return stmt[key]
    return None


def _denies_insecure_transport(stmt: dict) -> bool:
    condition = _stmt_value(stmt, "Condition", "condition")
    if isinstance(condition, list):
        matches = any(
            c.get("test") == "Bool"
            and _norm_expr(c.get("variable", "")) == "aws:SecureTransport"
            and c.get("values") == ["false"]
            for c in condition
        )
    else:
        matches = condition == {"Bool": {"aws:SecureTransport": "false"}}
    return (
        _stmt_value(stmt, "Sid", "sid") == "DenyInsecureTransport"
        and _stmt_value(stmt, "Effect", "effect") == "Deny"
        and matches
    )


def _deny_insecure_statements(statements: list[dict]) -> list[dict]:
    return [s for s in statements if _denies_insecure_transport(s)]


@pytest.fixture(scope="module")
def s3_doc() -> dict:
    return load_hcl(S3_MODULE)


@pytest.fixture(scope="module")
def cloudfront_doc() -> dict:
    return load_hcl(CLOUDFRONT_MODULE)


def _assert_deny_statement(stmt: dict, bucket_arn_expr: str, bucket_label: str) -> None:
    actions = _stmt_value(stmt, "Action", "actions")
    assert actions == "s3:*" or actions == ["s3:*"]
    principal = _stmt_value(stmt, "Principal", "principals")
    if isinstance(principal, list):
        assert principal == [{"type": "*", "identifiers": ["*"]}]
    else:
        assert principal in ("*", {"AWS": "*"}), "deny must apply to every principal"
    resources = [_norm_expr(r) for r in _stmt_value(stmt, "Resource", "resources")]
    assert resources == [bucket_arn_expr, f"{bucket_arn_expr}/*"], (
        f"{bucket_label}: deny must cover the bucket and its objects"
    )


def test_exports_bucket_policy_denies_insecure_transport(s3_doc: dict) -> None:
    policy = first_resource(s3_doc, "aws_s3_bucket_policy", "exports")
    assert policy["bucket"] == "${aws_s3_bucket.exports.id}", "exports bucket policy must attach to the exports bucket"
    data = s3_doc.get("data", [])
    deny_docs = [
        body
        for entry in data
        for dtype, bodies in entry.items()
        if dtype == "aws_iam_policy_document"
        for label, body in bodies.items()
        if body.get("statement", [{}])[0].get("sid") == "DenyInsecureTransport"
    ]
    assert deny_docs, "no aws_iam_policy_document carries the DenyInsecureTransport statement"
    stmt = deny_docs[0]["statement"][0]
    _assert_deny_statement(stmt, "aws_s3_bucket.exports.arn", "exports")

    assert len(deny_docs[0]["statement"]) == 1
    assert policy["policy"] == "${data.aws_iam_policy_document.exports_deny_insecure_transport.json}"


def test_static_bucket_policy_denies_insecure_transport(cloudfront_doc: dict) -> None:
    policy = first_resource(cloudfront_doc, "aws_s3_bucket_policy", "static")
    doc = _parse_jsonencode_policy(policy["policy"])
    statements = doc["Statement"]

    denies = _deny_insecure_statements(statements)
    assert len(denies) == 1, "static bucket policy must deny non-TLS requests"
    _assert_deny_statement(denies[0], "var.static_bucket_arn", "static")

    allows = [s for s in statements if s.get("Sid") == "AllowCloudFrontAccess"]
    assert len(allows) == 1
    assert allows[0]["Effect"] == "Allow"
    assert allows[0]["Principal"] == {"Service": "cloudfront.amazonaws.com"}
    assert allows[0]["Action"] == "s3:GetObject"
    assert allows[0]["Condition"] == {"StringEquals": {"AWS:SourceArn": "${aws_cloudfront_distribution.site.arn}"}}


def test_static_bucket_has_no_second_policy(s3_doc: dict) -> None:
    for entry in s3_doc.get("resource", []):
        for rtype, bodies in entry.items():
            if rtype != "aws_s3_bucket_policy":
                continue
            for label, body in bodies.items():
                assert "static" not in str(body.get("bucket", "")), (
                    "a second aws_s3_bucket_policy for the static bucket must not exist"
                )


def test_no_other_buckets_gain_a_policy(s3_doc: dict) -> None:
    policies = {}
    for entry in s3_doc.get("resource", []):
        for rtype, bodies in entry.items():
            if rtype != "aws_s3_bucket_policy":
                continue
            policies.update(bodies)
    assert list(policies) == ["exports"], f"unexpected bucket policies in the s3 module: {list(policies)}"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
