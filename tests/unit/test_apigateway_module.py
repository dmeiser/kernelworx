# cspell:ignore strcontains
import json
import shutil
import subprocess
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


def test_terraform_version_and_provider_pin() -> None:
    doc = load_hcl(MODULE_DIR / "terraform.tf")
    terraform_block = doc["terraform"][0]
    assert terraform_block["required_version"] == ">= 1.8.0"
    aws_provider = terraform_block["required_providers"][0]["aws"]
    assert aws_provider["source"] == "hashicorp/aws"
    assert aws_provider["version"] == "~> 6.56"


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


def test_deployment_redeployment_trigger_covers_routes_and_integrations(main_doc: dict[str, Any]) -> None:
    deployment = _bodies(main_doc, "aws_api_gateway_deployment")["main"]
    trigger = deployment["triggers"]["redeployment"]
    for expected in (
        "var.cognito_user_pool_arn",
        "var.domain_routes",
        "aws_api_gateway_authorizer.cognito.id",
        "aws_api_gateway_method.prefix",
        "aws_api_gateway_method.proxy",
        "aws_api_gateway_method.sub_route",
        "aws_api_gateway_integration.prefix",
        "aws_api_gateway_integration.proxy",
        "aws_api_gateway_integration.sub_route",
    ):
        assert expected in trigger
    for label in ("method", "integration"):
        assert trigger.count(f"{label}_ids") >= 3
    assert trigger.count("integration_uris") >= 3


def test_zero_regional_waf_and_only_aws_proxy_integrations(main_doc: dict[str, Any]) -> None:
    assert resources(main_doc, "aws_wafv2_web_acl_association") == []
    assert resources(main_doc, "aws_wafregional_web_acl") == []
    assert resources(main_doc, "aws_wafregional_rule") == []
    for entry in main_doc.get("resource", []):
        assert "waf" not in str(entry).lower()

    integrations = _bodies(main_doc, "aws_api_gateway_integration")
    assert set(integrations) == {"prefix", "proxy", "sub_route"}
    for body in integrations.values():
        assert body["type"] == "AWS_PROXY"
        assert body["integration_http_method"] == "POST"
        assert body["uri"] == "${each.value.lambda_invoke_arn}"


def test_cognito_authorizer(main_doc: dict[str, Any]) -> None:
    auth = _bodies(main_doc, "aws_api_gateway_authorizer")["cognito"]
    assert auth["type"] == "COGNITO_USER_POOLS"
    assert auth["identity_source"] == "method.request.header.Authorization"
    assert auth["provider_arns"] == ["${var.cognito_user_pool_arn}"]


def test_methods_on_prefix_proxy_and_sub_route(main_doc: dict[str, Any]) -> None:
    methods = _bodies(main_doc, "aws_api_gateway_method")
    assert set(methods) == {"prefix", "proxy", "sub_route"}
    for body in methods.values():
        assert body["http_method"] == "ANY"
        assert body["api_key_required"] is False
        assert body["authorization"] == '${each.value.tier == "public" ? "NONE" : "COGNITO_USER_POOLS"}'
        assert "aws_api_gateway_authorizer.cognito.id" in body["authorizer_id"]

    prefix_res = _bodies(main_doc, "aws_api_gateway_resource")
    assert prefix_res["proxy"]["path_part"] == "{proxy+}"
    assert prefix_res["api"]["path_part"] == "api"
    assert prefix_res["prefix"]["path_part"] == "${each.value.prefix}"
    assert prefix_res["prefix"]["parent_id"] == "${aws_api_gateway_resource.tier[each.value.tier].id}"
    assert prefix_res["proxy"]["for_each"] == "${local.primary_routes}"
    assert prefix_res["prefix"]["for_each"] == "${local.primary_routes}"

    sub = prefix_res["sub_route"]
    assert sub["for_each"] == "${local.sub_routes}"
    assert sub["path_part"] == "${each.value.sub_path}"
    assert sub["parent_id"] == '${aws_api_gateway_resource.prefix["${each.value.tier}/${each.value.prefix}"].id}'
    assert methods["sub_route"]["resource_id"] == "${aws_api_gateway_resource.sub_route[each.key].id}"
    assert _bodies(main_doc, "aws_api_gateway_integration")["sub_route"]["resource_id"] == (
        "${aws_api_gateway_resource.sub_route[each.key].id}"
    )

    locals_block = main_doc["locals"][0]
    assert all(t in locals_block["tier_names"] for t in ("ui", "v1", "public"))
    assert "route.sub_path == null" in locals_block["primary_routes"]
    assert "route.sub_path != null" in locals_block["sub_routes"]


def test_method_settings_use_valid_paths_and_cost_off_settings(
    main_doc: dict[str, Any], variables_doc: dict[str, Any]
) -> None:
    settings = _bodies(main_doc, "aws_api_gateway_method_settings")
    assert set(settings) == {"all", "public"}
    assert "*/api/public/*" not in str(settings)

    all_settings = settings["all"]
    assert "var.enable_method_settings" in all_settings["count"]
    assert all_settings["method_path"] == "*/*"
    assert all_settings["depends_on"] == ["${aws_api_gateway_stage.main}"]
    block_all = block(all_settings["settings"])
    assert block_all["throttling_burst_limit"] == "${var.stage_throttle_burst_limit}"
    assert block_all["throttling_rate_limit"] == "${var.stage_throttle_rate_limit}"

    public_entry = settings["public"]
    assert public_entry["method_path"] == "${each.value}"
    assert public_entry["depends_on"] == [
        "${aws_api_gateway_stage.main}",
        "${aws_api_gateway_method_settings.all}",
    ]
    assert "var.enable_method_settings" in public_entry["for_each"]
    assert "local.public_method_paths" in public_entry["for_each"]

    for entry in settings.values():
        cfg = block(entry["settings"])
        assert cfg["metrics_enabled"] is False
        assert cfg["logging_level"] == "OFF"
        assert cfg["data_trace_enabled"] is False
        assert cfg["caching_enabled"] is False

    public_cfg = block(public_entry["settings"])
    assert public_cfg["throttling_burst_limit"] == "${var.public_throttle_burst_limit}"
    assert public_cfg["throttling_rate_limit"] == "${var.public_throttle_rate_limit}"

    assert _var(variables_doc, "stage_throttle_burst_limit")["default"] == 100
    assert _var(variables_doc, "stage_throttle_rate_limit")["default"] == 50
    assert _var(variables_doc, "public_throttle_burst_limit")["default"] == 20
    assert _var(variables_doc, "public_throttle_rate_limit")["default"] == 10
    assert _var(variables_doc, "stage_name")["default"] == "v1"
    assert _var(variables_doc, "enable_method_settings")["default"] is True


def test_public_method_paths_cover_prefix_proxy_and_public_sub_routes(main_doc: dict[str, Any]) -> None:
    locals_block = main_doc["locals"][0]
    assert 'route.tier == "public"' in locals_block["public_sub_routes"]
    assert "local.sub_routes" in locals_block["public_sub_routes"]

    paths_text = str(locals_block["public_method_paths"])
    assert "merge(" in paths_text
    assert "local.public_primary_routes" in paths_text
    assert "local.public_sub_routes" in paths_text
    assert "aws_api_gateway_resource.prefix[" in paths_text
    assert "aws_api_gateway_method.prefix[" in paths_text
    assert "aws_api_gateway_resource.proxy[" in paths_text
    assert "aws_api_gateway_method.proxy[" in paths_text
    assert "aws_api_gateway_resource.sub_route[" in paths_text
    assert "aws_api_gateway_method.sub_route[" in paths_text
    assert "trimprefix(" in paths_text
    assert paths_text.count("local.public_primary_routes") == 2
    assert paths_text.count("local.public_sub_routes") == 1


def test_domain_routes_schema_and_validation(variables_doc: dict[str, Any]) -> None:
    domain_routes = _var(variables_doc, "domain_routes")
    type_expr = str(domain_routes["type"])
    for needle in ("sub_path", "lambda_key", "lambda_invoke_arn", "lambda_function_name"):
        assert needle in type_expr

    validations = [block(v) for v in domain_routes["validation"]]
    conditions = [v["condition"] for v in validations]
    joined = "\n".join(conditions)
    assert '"ui"' in joined and '"v1"' in joined and '"public"' in joined
    assert "route.lambda_key" in joined
    assert "route.prefix" in joined and "route.sub_path" in joined
    assert 'split("/", route.prefix)' in joined and 'split("/", route.sub_path)' in joined
    assert "route.sub_path == null" in joined

    lambda_key_uniqueness = [
        v for v in validations if "distinct(" in v["condition"] and "lambda_function_name" in v["condition"]
    ]
    assert len(lambda_key_uniqueness) == 1
    uniq_cond = lambda_key_uniqueness[0]["condition"]
    assert "route.lambda_key == key" in uniq_cond
    assert "length(distinct(" in uniq_cond
    assert "== 1" in uniq_cond
    assert "lambda_function_name" in lambda_key_uniqueness[0]["error_message"]

    no_proxy_sub_path = [v for v in validations if "{proxy+}" in v["condition"]]
    assert len(no_proxy_sub_path) == 1
    assert 'route.sub_path != "{proxy+}"' in no_proxy_sub_path[0]["condition"]
    assert "sub_path" in no_proxy_sub_path[0]["error_message"]

    primary_required = [
        v for v in validations if "contains(" in v["condition"] and "primary.sub_path == null" in v["condition"]
    ]
    assert len(primary_required) == 1
    prim_cond = primary_required[0]["condition"]
    assert "route.sub_path == null ||" in prim_cond
    assert "primary.tier" in prim_cond and "primary.prefix" in prim_cond
    assert "route.tier" in prim_cond and "route.prefix" in prim_cond
    assert "primary" in primary_required[0]["error_message"]


def test_domain_routes_prin2_validation_blocks(variables_doc: dict[str, Any]) -> None:
    domain_routes = _var(variables_doc, "domain_routes")
    validations = [block(v) for v in domain_routes["validation"]]

    non_empty = [v for v in validations if "length(var.domain_routes) > 0" in v["condition"]]
    assert len(non_empty) == 1
    assert non_empty[0]["error_message"]

    braces = [v for v in validations if "strcontains(" in v["condition"]]
    assert len(braces) == 1
    assert 'strcontains(route.sub_path, "{")' in braces[0]["condition"]
    assert 'strcontains(route.sub_path, "}")' in braces[0]["condition"]
    assert "route.sub_path == null" in braces[0]["condition"]

    tuple_uniq = [v for v in validations if "distinct(" in v["condition"] and "r.sub_path" in v["condition"]]
    assert len(tuple_uniq) == 1
    assert "values(var.domain_routes)" in tuple_uniq[0]["condition"]
    assert "length(var.domain_routes)" in tuple_uniq[0]["condition"]


def test_domain_routes_prin2_validations_enforced_by_tofu(tmp_path: Path) -> None:
    tofu_bin = shutil.which("tofu")
    if tofu_bin is None:
        pytest.skip("OpenTofu (tofu) is not installed in this environment")

    main_tf = (MODULE_DIR / "variables.tf").read_text()
    (tmp_path / "main.tf").write_text(main_tf + "\noutput route_count {\n  value = length(var.domain_routes)\n}\n")
    init = subprocess.run(
        [tofu_bin, "init", "-input=false", "-backend=false"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert init.returncode == 0, init.stderr

    base = {
        "name_prefix": "kw",
        "environment": "floci",
        "region_abbrev": "ue1",
        "cognito_user_pool_arn": "arn:aws:cognito-idp:us-east-1:123456789012:userpool/us-east-1_Test",
    }

    def route(**overrides: Any) -> dict[str, Any]:
        return {
            "tier": "v1",
            "prefix": "account",
            "lambda_key": "account-ops",
            "lambda_invoke_arn": "arn:aws:lambda:us-east-1:123456789012:function:a",
            "lambda_function_name": "fn-a",
            **overrides,
        }

    cases = [
        ("valid_primary_and_sub", {"a": route(), "b": route(sub_path="delete")}, True, ""),
        ("empty_map", {}, False, "at least one route"),
        (
            "open_brace_in_sub_path",
            {"a": route(), "b": route(sub_path="{id}", lambda_key="k2", lambda_function_name="fn-b")},
            False,
            "braces",
        ),
        (
            "close_brace_in_sub_path",
            {"a": route(), "b": route(sub_path="x}", lambda_key="k2", lambda_function_name="fn-b")},
            False,
            "braces",
        ),
        ("duplicate_primary_tuple", {"a": route(), "b": route()}, False, "unique (tier, prefix, sub_path) tuples"),
        (
            "duplicate_sub_path_tuple_across_keys",
            {
                "primary": route(),
                "a": route(sub_path="delete"),
                "b": route(sub_path="delete", lambda_key="k2", lambda_function_name="fn-b"),
            },
            False,
            "unique (tier, prefix, sub_path) tuples",
        ),
    ]
    for label, routes, should_pass, expected_fragment in cases:
        vars_file = tmp_path / f"{label}.vars.json"
        vars_file.write_text(json.dumps({**base, "domain_routes": routes}))
        plan = subprocess.run(
            [tofu_bin, "plan", "-input=false", f"-var-file={vars_file.name}"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        if should_pass:
            assert plan.returncode == 0, f"{label} should pass: {plan.stderr}"
        else:
            assert plan.returncode != 0, f"{label} should be rejected"
            assert expected_fragment in plan.stderr, f"{label}: unexpected error: {plan.stderr}"


def test_lambda_permission_keyed_by_static_lambda_key(main_doc: dict[str, Any]) -> None:
    perm = _bodies(main_doc, "aws_lambda_permission")["apigateway"]
    assert perm["principal"] == "apigateway.amazonaws.com"
    assert perm["action"] == "lambda:InvokeFunction"
    assert perm["source_arn"] == "${aws_api_gateway_rest_api.main.execution_arn}/*/*"
    assert perm["for_each"] == "${local.lambda_permissions}"
    assert perm["function_name"] == "${each.value}"
    assert "function_name" not in perm["for_each"]
    assert "each.key" in perm["statement_id"]

    locals_block = main_doc["locals"][0]
    assert "route.lambda_key => route" in locals_block["lambda_permissions"]


def test_outputs_include_origin_domain_and_path(outputs_doc: dict[str, Any]) -> None:
    outputs = {name: body for entry in outputs_doc["output"] for name, body in entry.items()}
    for name in (
        "rest_api_id",
        "rest_api_arn",
        "execution_arn",
        "stage_name",
        "invoke_url",
        "authorizer_id",
        "origin_domain_name",
        "origin_path",
    ):
        assert name in outputs

    assert outputs["origin_domain_name"]["value"] == (
        '${replace(aws_api_gateway_stage.main.invoke_url, "/^https:\\\\/\\\\/([^\\\\/]+).*$/", "$1")}'
    )
    assert outputs["origin_path"]["value"] == "/${aws_api_gateway_stage.main.stage_name}"
