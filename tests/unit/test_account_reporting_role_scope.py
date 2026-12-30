"""Static scope contract for the account/catalog execution role (retiring server reports).

The account/reporting domain role now serves the REST account and catalog handlers.
It grants read-only DynamoDB reads (GetItem/Query/BatchGetItem) plus narrow
PutItem/UpdateItem writes on only the accounts and catalogs tables, and carries
ZERO S3 permissions after the server-side report writer was retired.
"""

from typing import Any, Dict, List

from tests.unit.test_edge_security import TF_APP, load_hcl, resources

IAM_DOC = load_hcl(TF_APP / "modules" / "iam" / "main.tf")
ROLE_LABEL = "lambda_account_reporting_execution"


def _policy_document(name: str) -> Dict[str, Any]:
    for entry in IAM_DOC.get("data", []):
        bodies = entry.get("aws_iam_policy_document", {})
        if name in bodies:
            body = bodies[name]
            return body[0] if isinstance(body, list) else body
    raise AssertionError(f"data.aws_iam_policy_document.{name} not found")


def _locals() -> Dict[str, Any]:
    merged: Dict[str, Any] = {}
    for entry in IAM_DOC.get("locals", []):
        merged.update(entry)
    return merged


def _inline_policies_for_role() -> List[tuple[str, str]]:
    attached: List[tuple[str, str]] = []
    for label, body in resources(IAM_DOC, "aws_iam_role_policy"):
        if body.get("role") == f"${{aws_iam_role.{ROLE_LABEL}.id}}":
            ref = body["policy"]
            prefix = "${data.aws_iam_policy_document."
            assert ref.startswith(prefix) and ref.endswith(".json}")
            attached.append((label, ref[len(prefix) : -len(".json}")]))
    return attached


def test_account_role_has_no_s3_policy_and_no_report_writer_policy() -> None:
    data_names = {
        name for entry in IAM_DOC.get("data", []) for name in (entry.get("aws_iam_policy_document", {}) or {})
    }
    assert "lambda_account_reporting_s3" not in data_names

    policy_labels = {label for label, _ in resources(IAM_DOC, "aws_iam_role_policy")}
    assert "lambda_account_reporting_s3" not in policy_labels

    attached = _inline_policies_for_role()
    assert attached == [("lambda_account_reporting_dynamodb", "lambda_account_reporting_dynamodb")]

    for _, body in resources(IAM_DOC, "aws_iam_role_policy"):
        statements_text = str(body.get("policy", ""))
        assert "lambda_account_reporting_s3" not in statements_text


def test_account_role_dynamodb_scope_is_reads_plus_accounts_catalogs_writes_only() -> None:
    doc = _policy_document("lambda_account_reporting_dynamodb")
    statements = doc["statement"]
    assert len(statements) == 2

    reads, writes = statements
    assert sorted(reads["actions"]) == ["dynamodb:BatchGetItem", "dynamodb:GetItem", "dynamodb:Query"]
    assert "account_reporting_table_arns" in str(reads["resources"])

    assert sorted(writes["actions"]) == ["dynamodb:PutItem", "dynamodb:UpdateItem"]
    assert "account_reporting_write_table_arns" in str(writes["resources"])

    write_tables = _locals()["account_reporting_write_table_arns"]
    assert write_tables == '${[for k in ["accounts", "catalogs"] : var.dynamodb_table_arns[k]]}'

    for stmt in statements:
        actions = stmt["actions"]
        assert not any(a.startswith("s3:") for a in actions)
        assert "dynamodb:Scan" not in actions
        assert "dynamodb:DeleteItem" not in actions
        assert "dynamodb:BatchWriteItem" not in actions
