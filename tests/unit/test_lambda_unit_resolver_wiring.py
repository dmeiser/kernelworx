from __future__ import annotations

from pathlib import Path

import hcl2

REPO_ROOT = Path(__file__).resolve().parents[2]
APPSYNC_MODULE = REPO_ROOT / "tofu" / "application" / "modules" / "appsync"
RESOLVER_FILES = [
    APPSYNC_MODULE / "resolvers_mutations.tf",
    APPSYNC_MODULE / "resolvers_queries.tf",
    APPSYNC_MODULE / "resolvers_fields.tf",
]
UNIT_RESOLVER = "lambda_unit_resolver.js"

EXPECTED_UNIT_FIELDS = {
    "aws_appsync_datasource.list_catalogs_in_use.name": {"listCatalogsInUse"},
    "aws_appsync_datasource.unit_reporting.name": {"getUnitReport"},
    "aws_appsync_datasource.delete_account.name": {"deleteMyAccount"},
    "aws_appsync_datasource.transfer_ownership.name": {"transferProfileOwnership"},
    "aws_appsync_datasource.request_qr_upload.name": {"requestPaymentMethodQRCodeUpload"},
    "aws_appsync_datasource.delete_qr_code.name": {"deletePaymentMethodQRCode"},
    "aws_appsync_datasource.public_orders.name": {"publicGetOrderOffer", "publicGetOrderReceipt"},
}


def test_confirm_upload_is_a_pipeline_not_a_unit_resolver():
    confirm = next(
        (attrs for _, attrs in _all_resolvers() if _norm(attrs["field"]) == "confirmPaymentMethodQRCodeUpload"),
        None,
    )
    assert confirm is not None, "confirmPaymentMethodQRCodeUpload resolver missing"
    assert _norm(confirm.get("kind", "")) == "PIPELINE"
    assert "data_source" not in confirm, "pipeline resolver must not bind a unit data_source"
    pipeline = confirm.get("pipeline_config", [{}])[0].get("functions", [])
    assert any("aws_appsync_function.confirm_qr_upload" in str(fn) for fn in pipeline), pipeline


def _norm(value):
    if isinstance(value, str):
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        if value.startswith("${") and value.endswith("}"):
            value = value[2:-1]
    return value


def _all_resolvers():
    resolvers = []
    for path in RESOLVER_FILES:
        with path.open() as handle:
            parsed = hcl2.load(handle)
        for block in parsed["resource"]:
            for type_name, named in block.items():
                if _norm(type_name) != "aws_appsync_resolver":
                    continue
                for resolver_name, attrs in named.items():
                    resolvers.append((_norm(resolver_name), attrs))
    return resolvers


def _unit_resolvers():
    return [
        (name, attrs) for name, attrs in _all_resolvers() if _norm(attrs.get("data_source", "")) in EXPECTED_UNIT_FIELDS
    ]


def test_unit_resolver_fields_match_expected_per_datasource():
    for data_source, expected_fields in EXPECTED_UNIT_FIELDS.items():
        fields = {
            _norm(attrs["field"]) for _, attrs in _all_resolvers() if _norm(attrs.get("data_source", "")) == data_source
        }
        assert fields == expected_fields, f"{data_source}: {fields} != {expected_fields}"


def test_every_decorated_lambda_resolver_runs_unit_code_as_unit_resolver():
    unit = _unit_resolvers()
    assert len(unit) == sum(len(fields) for fields in EXPECTED_UNIT_FIELDS.values())
    for name, attrs in unit:
        code = str(attrs.get("code", ""))
        assert UNIT_RESOLVER in code, f"{name} missing {UNIT_RESOLVER}"
        runtimes = attrs.get("runtime") or []
        assert len(runtimes) == 1, f"{name} must declare exactly one runtime"
        assert _norm(runtimes[0].get("name", "")) == "APPSYNC_JS", f"{name} runtime"
        assert _norm(runtimes[0].get("runtime_version", "")) == "1.0.0", f"{name} runtime version"
        assert "kind" not in attrs, f"{name} must stay a UNIT resolver"
