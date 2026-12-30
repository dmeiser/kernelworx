"""Static guard that report generation is browser-only (no server report builders/uploads)."""

import ast
from pathlib import Path
from typing import Any

from tests.unit.test_edge_security import TF_APP, load_hcl

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"

FORBIDDEN_IMPORT_ROOTS = frozenset({"csv", "openpyxl", "xlsxwriter", "reportlab", "weasyprint", "icalendar"})
FORBIDDEN_MIME_SUBSTRINGS = (
    "text/csv",
    "text/calendar",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/pdf",
)
S3_WRITE_METHODS = frozenset({"put_object", "upload_file", "upload_fileobj", "generate_presigned_post"})
SERVER_BYTE_WRITE_METHODS = frozenset({"put_object", "upload_file", "upload_fileobj"})
# Pre-signed POST generation for browser-uploaded payment QR images is allowed in the
# payment/unit handlers; server-side byte uploads (put_object/upload_file*) are allowed
# only for unit QR attachments in unit_qr_ops.py. None may touch reports/*.
ALLOWED_PRESIGN_POST_FILES = frozenset({"unit_qr_ops.py", "payment_methods_handlers.py", "rest_payments.py"})


def test_no_server_reporting_library_imports_in_src() -> None:
    offenders: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            roots: list[str] = []
            if isinstance(node, ast.Import):
                roots = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                roots = [node.module.split(".")[0]]
            for root in roots:
                if root in FORBIDDEN_IMPORT_ROOTS:
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno} imports {root}")
    assert offenders == [], f"server report libraries imported: {offenders}"


def test_no_forbidden_server_report_mime_literals_in_src() -> None:
    offenders: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                lowered = node.value.lower()
                for mime in FORBIDDEN_MIME_SUBSTRINGS:
                    if mime in lowered:
                        offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno} contains {mime!r}")
    assert offenders == [], f"forbidden server-report MIME literals found: {offenders}"


def _call_method_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def test_no_server_s3_report_writes_anywhere_in_src() -> None:
    offenders: list[str] = []
    presign_files: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _call_method_name(node) in S3_WRITE_METHODS):
                continue
            method = _call_method_name(node)
            label = f"{path.relative_to(REPO_ROOT)}:{node.lineno} {method}"

            if "reports/" in source:
                offenders.append(f"{label}: file references reports/ alongside S3 writes")

            key_exprs = [
                ast.unparse(kw.value)
                for kw in node.keywords
                if kw.arg in ("Key", "key", "KeyPrefix") and kw.value is not None
            ]
            for expr in key_exprs:
                if "report" in expr.lower():
                    offenders.append(f"{label}: S3 write key expression references reports: {expr}")

            if method in SERVER_BYTE_WRITE_METHODS and path.name != "unit_qr_ops.py":
                offenders.append(f"{label}: server-side byte upload outside unit_qr_ops.py")

            if method == "generate_presigned_post":
                presign_files.append(path.name)
                if path.name not in ALLOWED_PRESIGN_POST_FILES:
                    offenders.append(f"{label}: unexpected generate_presigned_post location")

    assert offenders == [], f"disallowed S3 report/write operations found: {offenders}"
    assert "unit_qr_ops.py" in presign_files


def test_unit_qr_s3_writes_stay_on_unit_qr_prefix() -> None:
    units_domain = (SRC_ROOT / "domain" / "units.py").read_text(encoding="utf-8")
    assert "payment-qr-codes/units/" in units_domain
    qr_ops_source = (SRC_ROOT / "handlers" / "unit_qr_ops.py").read_text(encoding="utf-8")
    assert "build_unit_qr_upload_key" in qr_ops_source
    assert "build_unit_qr_attachment_key" in qr_ops_source


def test_iam_grants_no_s3_putobject_on_reports_or_wildcard() -> None:
    iam_path = TF_APP / "modules" / "iam" / "main.tf"
    iam_doc = load_hcl(iam_path)

    checked_put_policies = 0
    for entry in iam_doc.get("data", []):
        bodies = entry.get("aws_iam_policy_document", {})
        if not isinstance(bodies, dict):
            continue
        for doc_name, doc_body in bodies.items():
            body = doc_body[0] if isinstance(doc_body, list) else doc_body
            stmts = body.get("statement", [])
            if isinstance(stmts, dict):
                stmts = [stmts]
            for stmt in stmts:
                actions = stmt.get("actions", [])
                if isinstance(actions, str):
                    actions = [actions]
                has_put = any(a in ("s3:PutObject", "s3:*") for a in actions)
                if not has_put:
                    continue
                checked_put_policies += 1
                raw_resources: Any = stmt.get("resources", [])
                resources_list = raw_resources if isinstance(raw_resources, list) else [raw_resources]
                for r in resources_list:
                    text = str(r)
                    assert text != "*", f"{doc_name} grants s3:PutObject on wildcard '*'"
                    assert "reports/" not in text and "reports*" not in text, (
                        f"{doc_name} grants s3:PutObject on reports prefix: {text}"
                    )
    assert checked_put_policies >= 2, "expected to inspect the QR S3 PutObject policy statements"


def test_report_lambdas_and_modules_are_absent() -> None:
    lambda_doc = load_hcl(TF_APP / "modules" / "lambda" / "main.tf")
    locals_merged: dict[str, Any] = {}
    for entry in lambda_doc.get("locals", []):
        locals_merged.update(entry)
    functions = locals_merged["functions"]
    assert "unit-reporting" not in functions
    assert "request-report" not in functions

    assert not (SRC_ROOT / "handlers" / "campaign_reporting.py").exists()
    assert not (SRC_ROOT / "utils" / "report_limits.py").exists()
