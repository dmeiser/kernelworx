"""Semantic HCL guards for the API Gateway REST v1 module and cost guardrails."""

from pathlib import Path
from typing import Any

import pytest

from tests.unit.test_edge_security import block, load_hcl, resources

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_DIR = REPO_ROOT / "tofu" / "application" / "modules" / "apigateway"


@pytest.fixture(scope="module")
def main_doc() -> dict[str, Any]:
    return load_hcl(MODULE_DIR / "main.tf")


@pytest.fixture(scope="module")
def variables_doc() -> dict[str, Any]:
    return load_hcl(MODULE_DIR / "variables.tf")


@pytest.fixture(scope="module")
def outputs_doc() -> dict[str, Any]:
    return load_hcl(MODULE_DIR / "outputs.tf")


def _bodies(doc: dict[str, Any], rtype: str) -> dict[str, dict[str, Any]]:
    return dict(resources(doc, rtype))


def _var(variables_doc: dict[str, Any], name: str) -> dict[str, Any]:
    for entry in variables_doc["variable"]:
        if name in entry:
            return entry[name]
    raise AssertionError(f"missing variable {name}")


def test_rest_api_is_regional(main_doc: dict[str, Any]) -> None:
    rest_api = _bodies(main_doc, "aws_api_gateway_rest_api")["main"]
    endpoint_cfg = block(rest_api["endpoint_configuration"])
    assert endpoint_cfg["types"] == ["REGIONAL"]


def test_stage_cache_cluster_disabled_and_create_before_destroy(main_doc: dict[str, Any]) -> None:
    stages = _bodies(main_doc, "aws_api_gateway_stage")
    assert stages["main"]["cache_cluster_enabled"] is False

    deployment = _bodies(main_doc, "aws_api_gateway_deployment")["main"]
    lifecycle = block(deployment["lifecycle"])
    assert lifecycle["create_before_destroy"] is True
    assert "redeployment" in deployment["triggers"]


def test_zero_regional_waf_and_only_aws_proxy_integrations(main_doc: dict[str, Any]) -> None:
    assert resources(main_doc, "aws_wafv2_web_acl_association") == []
    assert resources(main_doc, "aws_wafregional_web_acl") == []
    assert resources(main_doc, "aws_wafregional_rule") == []
    for entry in main_doc.get("resource", []):
        assert "waf" not in str(entry).lower()

    integrations = _bodies(main_doc, "aws_api_gateway_integration")
    assert set(integrations) == {"prefix", "proxy"}
    for body in integrations.values():
        assert body["type"] == "AWS_PROXY"
        assert body["integration_http_method"] == "POST"
        assert body["uri"] == "${each.value.lambda_invoke_arn}"


def test_cognito_authorizer(main_doc: dict[str, Any]) -> None:
    auth = _bodies(main_doc, "aws_api_gateway_authorizer")["cognito"]
    assert auth["type"] == "COGNITO_USER_POOLS"
    assert auth["identity_source"] == "method.request.header.Authorization"
    assert auth["provider_arns"] == ["${var.cognito_user_pool_arn}"]


def test_methods_on_both_prefix_and_proxy_with_public_none_auth(main_doc: dict[str, Any]) -> None:
    methods = _bodies(main_doc, "aws_api_gateway_method")
    assert set(methods) == {"prefix", "proxy"}
    for body in methods.values():
        assert body["http_method"] == "ANY"
        assert body["authorization"] == '${each.value.tier == "public" ? "NONE" : "COGNITO_USER_POOLS"}'
        assert "aws_api_gateway_authorizer.cognito.id" in body["authorizer_id"]

    prefix_res = _bodies(main_doc, "aws_api_gateway_resource")
    assert prefix_res["proxy"]["path_part"] == "{proxy+}"
    assert prefix_res["api"]["path_part"] == "api"
    assert prefix_res["prefix"]["path_part"] == "${each.value.prefix}"
    assert prefix_res["prefix"]["parent_id"] == "${aws_api_gateway_resource.tier[each.value.tier].id}"

    locals_block = main_doc["locals"][0]
    assert "ui" in locals_block["tier_names"]
    assert "v1" in locals_block["tier_names"]
    assert "public" in locals_block["tier_names"]


def test_method_settings_and_throttling(main_doc: dict[str, Any], variables_doc: dict[str, Any]) -> None:
    settings = _bodies(main_doc, "aws_api_gateway_method_settings")["public"]
    assert "var.enable_method_settings" in settings["count"]
    block_settings = block(settings["settings"])
    assert block_settings["throttling_burst_limit"] == "${var.public_throttle_burst_limit}"
    assert block_settings["throttling_rate_limit"] == "${var.public_throttle_rate_limit}"

    assert _var(variables_doc, "public_throttle_burst_limit")["default"] == 20
    assert _var(variables_doc, "public_throttle_rate_limit")["default"] == 10
    assert _var(variables_doc, "stage_name")["default"] == "v1"
    assert _var(variables_doc, "enable_method_settings")["default"] is True

    validation = block(_var(variables_doc, "domain_routes")["validation"])
    condition = validation["condition"]
    assert '"ui"' in condition and '"v1"' in condition and '"public"' in condition


def test_lambda_permission_and_outputs(main_doc: dict[str, Any], outputs_doc: dict[str, Any]) -> None:
    perm = _bodies(main_doc, "aws_lambda_permission")["apigateway"]
    assert perm["principal"] == "apigateway.amazonaws.com"
    assert perm["action"] == "lambda:InvokeFunction"
    assert perm["source_arn"] == "${aws_api_gateway_rest_api.main.execution_arn}/*/*"
    assert perm["for_each"] == "${local.lambda_function_names}"

    lambda_names_local = main_doc["locals"][0]["lambda_function_names"]
    assert "distinct" in lambda_names_local

    output_names = {name for entry in outputs_doc["output"] for name in entry}
    for name in ("rest_api_id", "rest_api_arn", "execution_arn", "stage_name", "invoke_url", "authorizer_id"):
        assert name in output_names
