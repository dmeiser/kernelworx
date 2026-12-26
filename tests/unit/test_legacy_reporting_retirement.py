from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.utils import qr_objects
from tests.unit.test_edge_security import REPO_ROOT, TF_APP, block, load_hcl, resources

IAM_MODULE = TF_APP / "modules" / "iam" / "main.tf"
LAMBDA_MODULE = TF_APP / "modules" / "lambda" / "main.tf"
ENV_MAINS = {
    "dev": TF_APP / "environments" / "dev" / "main.tf",
    "ephemeral": TF_APP / "environments" / "ephemeral" / "main.tf",
    "prod": TF_APP / "environments" / "prod" / "main.tf",
}

_RETIRED_FUNCTIONS = ("unit-reporting", "request-report")
_QR_FUNCTIONS = (
    "request-qr-upload",
    "confirm-qr-upload",
    "generate-qr-code-presigned-url",
    "delete-qr-code",
)


def _policy_documents(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for entry in doc.get("data", []):
        for dtype, bodies in entry.items():
            if dtype != "aws_iam_policy_document":
                continue
            for label, attrs in bodies.items():
                found[label] = attrs
    return found


def _role_policy_names(doc: dict[str, Any]) -> dict[str, list[str]]:
    by_role: dict[str, list[str]] = {}
    for label, attrs in resources(doc, "aws_iam_role_policy"):
        role = str(attrs.get("role", ""))
        by_role.setdefault(role, []).append(label)
    return by_role


def _lambda_functions() -> dict[str, Any]:
    doc = load_hcl(LAMBDA_MODULE)
    for local_block in doc.get("locals", []):
        if "functions" in local_block:
            return local_block["functions"]
    raise AssertionError("locals.functions not found in lambda module")


def _env_domain_role_arns(env_path: Path) -> dict[str, str]:
    doc = load_hcl(env_path)
    for entry in doc.get("module", []):
        if "lambda" not in entry:
            continue
        raw = entry["lambda"].get("lambda_domain_role_arns", {})
        if isinstance(raw, dict):
            return raw
        if str(raw) == "${module.iam.lambda_domain_role_arns}":
            for out in load_hcl(IAM_MODULE).get("output", []):
                if "lambda_domain_role_arns" in out:
                    return block(out["lambda_domain_role_arns"]["value"])
        return {}
    raise AssertionError(f"module.lambda not found in {env_path}")


class TestNoReportWriterOrUrl:
    def test_retired_handler_and_limit_modules_are_not_importable(self) -> None:
        for module_name in (
            "src.handlers.campaign_reporting",
            "src.handlers.request_report",
            "src.utils.report_limits",
        ):
            with pytest.raises(ModuleNotFoundError):
                importlib.import_module(module_name)

    def test_lambda_module_and_envs_have_no_retired_report_functions(self) -> None:
        functions = _lambda_functions()
        for retired in _RETIRED_FUNCTIONS:
            assert retired not in functions, f"retired lambda {retired} still declared in lambda module"

        for env_name, env_path in ENV_MAINS.items():
            role_arns = _env_domain_role_arns(env_path)
            for retired in _RETIRED_FUNCTIONS:
                assert retired not in role_arns, f"retired lambda {retired} still mapped in {env_name}"

    def test_no_source_module_writes_or_presigns_reports_prefix(self) -> None:
        src_root = REPO_ROOT / "src"
        offenders: list[str] = []
        for path in sorted(src_root.rglob("*.py")):
            # delete_profile_cascade.py retains purge-only cleanup of legacy reports/* objects.
            if path.name == "delete_profile_cascade.py":
                continue
            text = path.read_text(encoding="utf-8")
            if "reports/" in text and any(
                token in text
                for token in ("put_object", "upload_file", "generate_presigned_url", "generate_presigned_post")
            ):
                offenders.append(str(path.relative_to(REPO_ROOT)))
        assert offenders == [], f"unexpected report S3 writer or presigner modules: {offenders}"


class TestFormerRoleWriteAndPresignDenied:
    def test_account_reporting_role_has_no_s3_reports_write_or_get_policy(self) -> None:
        doc = load_hcl(IAM_MODULE)
        docs = _policy_documents(doc)
        assert "lambda_account_reporting_s3" not in docs

        policies_by_role = _role_policy_names(doc)
        account_reporting_policies = policies_by_role.get("${aws_iam_role.lambda_account_reporting_execution.id}", [])
        assert "lambda_account_reporting_s3" not in account_reporting_policies

        for label, attrs in resources(doc, "aws_iam_role_policy"):
            if attrs.get("role") != "${aws_iam_role.lambda_account_reporting_execution.id}":
                continue
            policy_ref = str(attrs.get("policy", ""))
            for doc_name, policy_doc in docs.items():
                if doc_name not in policy_ref:
                    continue
                for stmt in policy_doc.get("statement", []):
                    stmt_block = block(stmt)
                    actions = stmt_block.get("actions", [])
                    assert not any(str(a).startswith("s3:") for a in actions), (
                        f"former reporting role policy {label} still grants S3 actions: {actions}"
                    )

    def test_retired_report_policy_has_no_recovery_import(self) -> None:
        recovery = (REPO_ROOT / "scripts" / "ephemeral-recover-common.sh").read_text(encoding="utf-8")
        assert "module.iam.aws_iam_role_policy.lambda_account_reporting_s3" not in recovery

    def test_campaign_role_has_no_s3_policy(self) -> None:
        doc = load_hcl(IAM_MODULE)
        policies_by_role = _role_policy_names(doc)
        campaign_policies = policies_by_role.get("${aws_iam_role.lambda_campaign_execution.id}", [])
        assert not any("s3" in name.lower() for name in campaign_policies)

        for label, attrs in resources(doc, "aws_iam_role_policy"):
            if attrs.get("role") != "${aws_iam_role.lambda_campaign_execution.id}":
                continue
            assert "s3" not in label.lower()


class TestSharedRoleScopePreserved:
    def test_shared_roles_remain_wired_to_non_report_functions(self) -> None:
        for env_name, env_path in ENV_MAINS.items():
            role_arns = _env_domain_role_arns(env_path)
            assert "lambda_account_reporting_execution" in str(role_arns["list-catalogs-in-use"]), (
                f"{env_name}: list-catalogs-in-use lost its shared role"
            )
            assert "lambda_campaign_execution" in str(role_arns["delete-campaign-orders"]), (
                f"{env_name}: delete-campaign-orders lost its shared role"
            )

    def test_account_reporting_dynamodb_and_profile_cleanup_s3_remain_scoped(self) -> None:
        doc = load_hcl(IAM_MODULE)
        docs = _policy_documents(doc)

        assert "lambda_account_reporting_dynamodb" in docs
        ddb_stmts = [block(s) for s in docs["lambda_account_reporting_dynamodb"].get("statement", [])]
        ddb_actions = {action for stmt in ddb_stmts for action in stmt.get("actions", [])}
        assert {"dynamodb:GetItem", "dynamodb:Query", "dynamodb:BatchGetItem"} <= ddb_actions

        cleanup_stmts = [block(s) for s in docs["lambda_profile_sharing_s3"].get("statement", [])]
        cleanup_actions = {action for stmt in cleanup_stmts for action in stmt.get("actions", [])}
        assert "s3:PutObject" not in cleanup_actions
        assert "s3:GetObject" not in cleanup_actions
        assert {"s3:DeleteObject", "s3:DeleteObjectVersion", "s3:ListBucketVersions"} <= cleanup_actions


class TestQrRegression:
    def test_qr_functions_remain_wired_to_payment_role(self) -> None:
        functions = _lambda_functions()
        for fn in _QR_FUNCTIONS:
            assert fn in functions, f"QR function {fn} missing from lambda module"

        for env_name, env_path in ENV_MAINS.items():
            role_arns = _env_domain_role_arns(env_path)
            for fn in _QR_FUNCTIONS:
                assert "lambda_payment_execution" in str(role_arns[fn]), (
                    f"{env_name}: QR function {fn} lost its payment execution role"
                )

    def test_qr_presigned_download_still_works(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_s3 = MagicMock()
        mock_s3.generate_presigned_url.return_value = "https://example.invalid/qr/code.png?sig=abc"
        monkeypatch.setattr(qr_objects, "get_s3_client", lambda: mock_s3)

        result = qr_objects.presigned_qr_download("exports-bucket", "qr/profile-1/code.png")

        assert result["downloadUrl"] == "https://example.invalid/qr/code.png?sig=abc"
        assert "expiresAt" in result
        mock_s3.generate_presigned_url.assert_called_once()
        call_args = mock_s3.generate_presigned_url.call_args
        assert call_args.args[0] == "get_object"
        assert call_args.kwargs["Params"]["Bucket"] == "exports-bucket"
        assert call_args.kwargs["Params"]["Key"] == "qr/profile-1/code.png"
