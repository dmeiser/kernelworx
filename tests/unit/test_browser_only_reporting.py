"""Static guards for the browser-only reporting architecture (Slice 6A).

Server-side report and document generation is retired: every report and
spreadsheet is assembled in the browser from the three Cognito-only dataset
queries (``unitCampaignDataset``, ``unitCampaignOrderLines``,
``scoutCampaignDataset``). These guards fail if any retired server-side
surface reappears anywhere in the contract:

1. GraphQL schema (``tofu/application/schema/schema.graphql``): none of the
   twelve retired report/sheet root fields nor the four retired report types
   may be declared in ``type Query`` / ``type Mutation``, and the three
   browser-dataset queries must exist on ``type Query`` carrying no
   ``@aws_api_key`` directive.
2. OpenTofu wiring: the lambda module must not declare ``unit-reporting``
   or ``request-report`` functions, nor any handler referencing
   ``campaign_reporting`` / ``report_generation``; the appsync module must
   not declare ``unit_reporting`` / ``request_report`` datasources nor
   ``getUnitReport`` / ``requestCampaignReport`` resolvers.
3. IAM: no policy-document statement may grant ``s3:PutObject`` or
   ``s3:GetObject`` on a ``reports/`` resource (the legacy purge cleanup on
   ``lambda_profile_sharing_s3`` deletes only - ListBucketVersions /
   DeleteObject / DeleteObjectVersion - and is not a writer), and no
   ``lambda_account_reporting_s3`` policy may exist.
4. Python: ``src/handlers/campaign_reporting.py`` and
   ``src/utils/report_limits.py`` must not exist.
5. Frontend: no ``.ts``/``.tsx`` source may reference the retired
   server-side report operations, and ``frontend/src/lib/reports/`` must
   remain the home of the browser report builders.

The HCL guards parse the configuration into a semantic model with
python-hcl2 (the pattern established by test_monolithic_role_retirement.py
and test_s3_deny_insecure_transport.py); the schema guard strips GraphQL
docstrings and comments before matching.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.unit.test_edge_security import TF_APP, load_hcl, resources

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "tofu" / "application" / "schema" / "schema.graphql"
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"

LAMBDA_DOC = load_hcl(TF_APP / "modules" / "lambda" / "main.tf")
DATASOURCE_DOC = load_hcl(TF_APP / "modules" / "appsync" / "datasources_lambda.tf")
QUERY_RESOLVER_DOC = load_hcl(TF_APP / "modules" / "appsync" / "resolvers_queries.tf")
IAM_DOC = load_hcl(TF_APP / "modules" / "iam" / "main.tf")

# The twelve retired server-side report / document-generation root fields.
RETIRED_ROOT_FIELDS = (
    "getUnitReport",
    "requestCampaignReport",
    "requestUnitReportExport",
    "showAndSellReport",
    "inventoryReport",
    "councilNeedsReport",
    "unitSellerReport",
    "weOweReport",
    "scoutCampaignSalesSummary",
    "showAndSellSalesSheet",
    "showAndSellPaymentHelpSheet",
    "showAndSellSignupCalendar",
)

# The four retired server-side report types.
RETIRED_REPORT_TYPES = ("UnitReport", "UnitSellerSummary", "UnitOrderDetail", "CampaignReport")

# The three browser-dataset queries that replace server-side report generation.
BROWSER_DATASET_QUERIES = ("unitCampaignDataset", "unitCampaignOrderLines", "scoutCampaignDataset")

# Retired Lambda function keys and handler modules (Slice 6A retirement).
RETIRED_LAMBDA_KEYS = {"unit-reporting", "request-report"}
RETIRED_HANDLER_TOKENS = ("campaign_reporting", "report_generation")

# Retired AppSync wiring.
RETIRED_DATASOURCE_KEYS = {"unit_reporting", "request_report"}
RETIRED_RESOLVER_FIELDS = {"getUnitReport", "requestCampaignReport"}
# Datasource `name` attributes are AWS-side identifiers (e.g. ListCatalogsInUseDS);
# match the retired reporting names with any separator style.
_RETIRED_DATASOURCE_NAME_RE = re.compile(r"unit[_-]?reporting|request[_-]?report", re.IGNORECASE)

# S3 actions that make a role a writer of report objects.
REPORT_WRITER_ACTIONS = {"s3:PutObject", "s3:GetObject"}

# Frontend tokens of the retired server-side report operations.
RETIRED_FRONTEND_TOKENS = ("getUnitReport", "GET_UNIT_REPORT", "requestCampaignReport", "requestUnitReportExport")

# The browser report builders frontend/src/lib/reports must export.
BROWSER_REPORT_BUILDERS = (
    "buildShowAndSellReport",
    "buildSellerReport",
    "buildInventoryAndCouncilReport",
    "buildWeOweReport",
    "buildScoutCampaignReport",
)

_DOCSTRING_RE = re.compile(r'"""(?:.|\n)*?"""')
_COMMENT_RE = re.compile(r"#[^\n]*")
# Fields sit at exactly two spaces of indent; arguments at four.
_FIELD_RE = re.compile(r"^  ([A-Za-z_][A-Za-z0-9_]*)[ \t]*[(:]", re.MULTILINE)


def _stripped_schema() -> str:
    """The schema with GraphQL docstrings and comments removed."""
    text = SCHEMA_PATH.read_text()
    text = _DOCSTRING_RE.sub('""', text)
    return _COMMENT_RE.sub("", text)


def _type_block(stripped: str, name: str) -> str:
    """The body of a top-level ``type <name> { ... }`` declaration."""
    match = re.search(rf"^type[ \t]+{name}[ \t]*\{{[ \t]*\n(.*?)^\}}", stripped, re.MULTILINE | re.DOTALL)
    assert match, f"type {name} not found in the schema"
    return match.group(1)


def _field_names(body: str) -> set[str]:
    return {m.group(1) for m in _FIELD_RE.finditer(body)}


def _field_segments(body: str) -> dict[str, str]:
    """Map each field name to its definition text (up to the next field)."""
    matches = list(_FIELD_RE.finditer(body))
    segments: dict[str, str] = {}
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        segments[match.group(1)] = body[match.start() : end]
    return segments


def _lambda_locals() -> dict:
    merged: dict = {}
    for entry in LAMBDA_DOC.get("locals", []):
        merged.update(entry)
    return merged


def _policy_documents(doc: dict) -> dict[str, dict]:
    """Map every data.aws_iam_policy_document label to its body."""
    found: dict[str, dict] = {}
    for entry in doc.get("data", []):
        for dtype, bodies in entry.items():
            if dtype != "aws_iam_policy_document":
                continue
            for label, body in bodies.items():
                found[label] = body
    return found


def _frontend_sources() -> list[Path]:
    return sorted(p for p in FRONTEND_SRC.rglob("*") if p.suffix in (".ts", ".tsx"))


class TestSchemaHasNoServerSideReportSurface:
    """The retired report root fields and types are gone from the schema."""

    def test_no_retired_report_root_fields(self) -> None:
        stripped = _stripped_schema()
        query_fields = _field_names(_type_block(stripped, "Query"))
        mutation_fields = _field_names(_type_block(stripped, "Mutation"))
        assert query_fields and mutation_fields, "field extraction broke - the guard must not pass vacuously"
        present = [f for f in RETIRED_ROOT_FIELDS if f in query_fields or f in mutation_fields]
        assert not present, f"retired server-side report root fields still declared: {present}"

    def test_no_retired_report_types(self) -> None:
        stripped = _stripped_schema()
        present = [t for t in RETIRED_REPORT_TYPES if re.search(rf"^type[ \t]+{t}\b", stripped, re.MULTILINE)]
        assert not present, f"retired server-side report types still declared: {present}"

    def test_browser_dataset_queries_are_cognito_only(self) -> None:
        """The three dataset queries exist on type Query and carry no
        @aws_api_key directive - reporting datasets are Cognito-only."""
        segments = _field_segments(_type_block(_stripped_schema(), "Query"))
        for name in BROWSER_DATASET_QUERIES:
            assert name in segments, f"browser dataset query {name} missing from type Query"
            assert "@aws_api_key" not in segments[name], f"{name} must not carry the @aws_api_key directive"


class TestLambdaModuleHasNoReportingFunctions:
    """The reporting Lambda functions and their handlers are retired."""

    def test_retired_function_keys_absent(self) -> None:
        merged = _lambda_locals()
        keys = set(merged.get("functions") or {}) | set(merged.get("trigger_functions") or {})
        leaked = RETIRED_LAMBDA_KEYS & keys
        assert not leaked, f"retired reporting Lambda keys still declared: {sorted(leaked)}"

    def test_no_retired_handler_modules(self) -> None:
        merged = _lambda_locals()
        offenders = []
        for map_name in ("functions", "trigger_functions"):
            for key, body in (merged.get(map_name) or {}).items():
                handler = str(body.get("handler", ""))
                for token in RETIRED_HANDLER_TOKENS:
                    if token in handler:
                        offenders.append(f"{map_name}.{key}: {handler}")
        assert not offenders, f"retired reporting handler references remain: {offenders}"


class TestAppsyncModuleHasNoReportingWiring:
    """The reporting datasources and resolvers are retired."""

    def test_no_retired_lambda_datasources(self) -> None:
        labels = {label for label, _ in resources(DATASOURCE_DOC, "aws_appsync_datasource")}
        leaked = RETIRED_DATASOURCE_KEYS & labels
        assert not leaked, f"retired reporting datasources still declared: {sorted(leaked)}"
        for label, body in resources(DATASOURCE_DOC, "aws_appsync_datasource"):
            name = str(body.get("name", ""))
            assert not _RETIRED_DATASOURCE_NAME_RE.search(name), (
                f"datasource {label} still carries a retired reporting name: {name}"
            )

    def test_no_retired_query_resolvers(self) -> None:
        for label, body in resources(QUERY_RESOLVER_DOC, "aws_appsync_resolver"):
            assert str(body.get("field", "")) not in RETIRED_RESOLVER_FIELDS, (
                f"retired reporting resolver {label} still declared"
            )


class TestIamHasNoReportsWriter:
    """No role can write report objects; the account-reporting S3 policy is gone."""

    def test_no_put_or_get_object_grants_on_reports_prefix(self) -> None:
        """Every data.aws_iam_policy_document statement: no Allow grants
        s3:PutObject / s3:GetObject on a reports/ resource. The legacy
        purge cleanup (delete-only actions on lambda_profile_sharing_s3)
        is not a writer and stays permitted."""
        offenders = []
        for label, body in _policy_documents(IAM_DOC).items():
            for stmt in body.get("statement", []):
                if str(stmt.get("effect", "Allow")) != "Allow":
                    continue
                actions = stmt.get("actions")
                if isinstance(actions, str):
                    actions = [actions]
                if not REPORT_WRITER_ACTIONS & set(actions or []):
                    continue
                resource_list = stmt.get("resources")
                if isinstance(resource_list, str):
                    resource_list = [resource_list]
                for resource in resource_list or []:
                    if "reports/" in str(resource):
                        offenders.append(f"{label}: {sorted(actions or [])} on {resource}")
        assert not offenders, f"report-writer grants on the reports/ prefix: {offenders}"

    def test_no_account_reporting_s3_policy(self) -> None:
        assert "lambda_account_reporting_s3" not in _policy_documents(IAM_DOC)
        policy_labels = {label for label, _ in resources(IAM_DOC, "aws_iam_role_policy")}
        assert "lambda_account_reporting_s3" not in policy_labels


class TestRetiredPythonModulesAreGone:
    """The server-side reporting handlers and helpers no longer exist."""

    def test_campaign_reporting_handler_absent(self) -> None:
        assert not (REPO_ROOT / "src" / "handlers" / "campaign_reporting.py").exists(), (
            "src/handlers/campaign_reporting.py must stay retired"
        )

    def test_report_limits_utility_absent(self) -> None:
        assert not (REPO_ROOT / "src" / "utils" / "report_limits.py").exists(), (
            "src/utils/report_limits.py must stay retired"
        )


class TestFrontendHasNoRetiredReportCalls:
    """The client builds reports in-browser and never calls the retired operations."""

    def test_no_retired_operation_tokens(self) -> None:
        offenders = []
        for path in _frontend_sources():
            text = path.read_text()
            for token in RETIRED_FRONTEND_TOKENS:
                if token in text:
                    offenders.append(f"{path.relative_to(REPO_ROOT)}: {token}")
        assert not offenders, f"frontend still references retired server-side report operations: {offenders}"

    def test_browser_report_builders_exported(self) -> None:
        """frontend/src/lib/reports/ exists and its barrel exports the
        browser report builders."""
        reports_dir = FRONTEND_SRC / "lib" / "reports"
        assert reports_dir.is_dir(), "frontend/src/lib/reports/ must exist"
        index = reports_dir / "index.ts"
        assert index.is_file(), "frontend/src/lib/reports/index.ts must exist"
        text = index.read_text()
        missing = [builder for builder in BROWSER_REPORT_BUILDERS if builder not in text]
        assert not missing, f"browser report builders no longer exported from the barrel: {missing}"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
