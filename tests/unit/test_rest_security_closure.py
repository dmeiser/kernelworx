from __future__ import annotations

import ast
import importlib
from pathlib import Path

from tests.unit.rest_security_manifest import (
    REST_SECURITY_MANIFEST,
    RestRouteContract,
    extract_security_contract_routes,
)
from tests.unit.test_edge_security import REPO_ROOT, TF_APP, load_hcl, modules, resources
from tests.unit.test_monolithic_role_retirement import _inline_policy_statements, _locals

ENVIRONMENTS = ("dev", "ephemeral", "prod", "floci")
LIVE_API_DIR = REPO_ROOT / "tests" / "live_api"
PHASE1_MODULES = (
    "rest_account",
    "account_operations",
    "rest_payments",
    "rest_profiles",
    "rest_catalogs",
    "rest_campaigns_orders",
    "rest_public_orders",
    "rest_admin",
    "rest_units",
    "rest_inventory",
    "rest_show_and_sell",
    "rest_datasets",
)

IAM_DOC = load_hcl(TF_APP / "modules" / "iam" / "main.tf")
LAMBDA_DOC = load_hcl(TF_APP / "modules" / "lambda" / "main.tf")
FLOCI_DOC = load_hcl(TF_APP / "environments" / "floci" / "main.tf")


def _router_contracts() -> set[tuple[str, str, str, str, bool, bool]]:
    found: set[tuple[str, str, str, str, bool, bool]] = set()
    for module_name in PHASE1_MODULES:
        mod = importlib.import_module(f"src.handlers.{module_name}")
        for spec in mod.router.list_routes():
            entry = (
                module_name,
                spec.method,
                spec.pattern,
                spec.auth,
                spec.require_admin,
                spec.require_mfa,
            )
            assert entry not in found, f"Duplicate route registered: {entry}"
            found.add(entry)
    return found


def _route_key_for_pattern(
    pattern: str,
    domain_routes: dict[str, dict[str, str | None]],
) -> tuple[str, str, str | None]:
    parts = [part for part in pattern.strip("/").split("/") if part]
    assert len(parts) >= 3 and parts[0] == "api", f"Unexpected route pattern: {pattern}"
    tier, prefix = parts[1], parts[2]
    if len(parts) >= 4 and (tier, prefix, parts[3]) in {
        (route["tier"], route["prefix"], route.get("sub_path")) for route in domain_routes.values()
    }:
        return tier, prefix, parts[3]
    return tier, prefix, None


def _table_accessor_env_vars() -> set[str]:
    source = (REPO_ROOT / "src" / "utils" / "dynamodb.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "TableAccessor":
            return {
                f"{member.name.upper()}_TABLE_NAME"
                for member in node.body
                if isinstance(member, ast.FunctionDef)
                and any(isinstance(dec, ast.Name) and dec.id == "property" for dec in member.decorator_list)
            }
    raise AssertionError("TableAccessor class not found in src/utils/dynamodb.py")


def test_manifest_has_unique_242_routes() -> None:
    keys = [entry.contract_key for entry in REST_SECURITY_MANIFEST]
    assert len(keys) == 242
    assert len(set(keys)) == len(keys)
    assert {entry.module_name for entry in REST_SECURITY_MANIFEST} == set(PHASE1_MODULES)


def test_manifest_matches_all_registered_router_routes() -> None:
    manifest_entries = {
        (entry.module_name, entry.method, entry.pattern, entry.auth, entry.require_admin, entry.require_mfa)
        for entry in REST_SECURITY_MANIFEST
    }
    router_entries = _router_contracts()
    assert manifest_entries - router_entries == set(), (
        f"Stale manifest routes: {sorted(manifest_entries - router_entries)}"
    )
    assert router_entries - manifest_entries == set(), (
        f"Missing manifest routes: {sorted(router_entries - manifest_entries)}"
    )


def _assert_domain_routes_cover_manifest_two_way(env: str) -> None:
    doc = load_hcl(TF_APP / "environments" / env / "main.tf")
    apigw_blocks = modules(doc, "apigateway")
    assert len(apigw_blocks) == 1
    domain_routes = apigw_blocks[0]["domain_routes"]
    by_tuple = {(route["tier"], route["prefix"], route.get("sub_path")): route for route in domain_routes.values()}
    assert len(by_tuple) == len(domain_routes)

    matched_tuples: set[tuple[str, str, str | None]] = set()
    for entry in REST_SECURITY_MANIFEST:
        route_tuple = _route_key_for_pattern(entry.pattern, domain_routes)
        assert route_tuple in by_tuple, f"{env}: no domain_routes entry for {entry.contract_key} ({route_tuple})"
        route = by_tuple[route_tuple]
        assert route["lambda_key"] == entry.lambda_key, (
            f"{env}: {entry.contract_key} routed to {route['lambda_key']}, expected {entry.lambda_key}"
        )
        matched_tuples.add(route_tuple)

    # /api/v1/* and /api/ui/* share the same domain Lambdas; every non-health
    # route prefix must correspond to a manifest route on its domain lambda.
    non_health_lambda_keys = {
        route["lambda_key"] for route in domain_routes.values() if route["lambda_key"] != "floci-probe"
    }
    manifest_lambda_keys = {entry.lambda_key for entry in REST_SECURITY_MANIFEST}
    assert non_health_lambda_keys == manifest_lambda_keys

    matched_lambda_prefixes = {
        (prefix, sub_path, by_tuple[(tier, prefix, sub_path)]["lambda_key"])
        for tier, prefix, sub_path in matched_tuples
    }
    all_non_health_prefixes = {
        (route["prefix"], route.get("sub_path"), route["lambda_key"])
        for route in domain_routes.values()
        if route["lambda_key"] != "floci-probe"
    }
    assert matched_lambda_prefixes == all_non_health_prefixes


def test_floci_domain_routes_cover_manifest_two_way() -> None:
    _assert_domain_routes_cover_manifest_two_way("floci")


def test_all_environments_domain_routes_cover_manifest_two_way() -> None:
    for env in ENVIRONMENTS:
        _assert_domain_routes_cover_manifest_two_way(env)


def test_cross_environment_iam_role_closure() -> None:
    lambda_locals = _locals(LAMBDA_DOC)
    admin_keys = set(lambda_locals["admin_function_keys"])

    by_lambda: dict[str, RestRouteContract] = {}
    for entry in REST_SECURITY_MANIFEST:
        if entry.lambda_key in by_lambda:
            assert by_lambda[entry.lambda_key].iam_role == entry.iam_role
        else:
            by_lambda[entry.lambda_key] = entry

    for lambda_key, entry in by_lambda.items():
        if entry.iam_role == "lambda_admin_execution":
            assert lambda_key in admin_keys, f"{lambda_key} missing from admin_function_keys"
            continue

        expected_arn_ref = f"${{module.iam.{entry.iam_role}_role_arn}}"
        for env in ENVIRONMENTS:
            lam_block = modules(load_hcl(TF_APP / "environments" / env / "main.tf"), "lambda")[0]
            domain_map = lam_block["lambda_domain_role_arns"]
            assert domain_map.get(lambda_key) == expected_arn_ref, (
                f"{env}: {lambda_key} mapped to {domain_map.get(lambda_key)}, expected {expected_arn_ref}"
            )


def test_table_accessor_env_vars_present_in_lambda_common_env() -> None:
    common_env_expr = str(_locals(LAMBDA_DOC)["common_env"])
    missing = sorted(var for var in _table_accessor_env_vars() if var not in common_env_expr)
    assert not missing, f"Missing table env vars in local.common_env: {missing}"


def test_non_admin_iam_roles_never_grant_dynamodb_scan() -> None:
    non_admin_roles = [
        label
        for label, _ in resources(IAM_DOC, "aws_iam_role")
        if label.startswith("lambda_") and label != "lambda_admin_execution"
    ]
    assert non_admin_roles
    for role_label in non_admin_roles:
        for policy_label, statements in _inline_policy_statements(IAM_DOC, role_label):
            actions = {action for stmt in statements for action in stmt.get("actions", [])}
            assert "dynamodb:Scan" not in actions, f"{role_label}.{policy_label} grants dynamodb:Scan"


def test_extract_security_contract_routes_parses_decorators(tmp_path: Path) -> None:
    sample = tmp_path / "test_sample.py"
    sample.write_text(
        """
def other_decorator(value: str):
    return lambda fn: fn

@security_contract("GET /api/v1/alpha", tier="v1")
def test_alpha() -> None:
    pass

@mod.security_contract("POST /api/v1/beta/{id}")
@other_decorator("ignored")
async def test_beta() -> None:
    pass
""",
        encoding="utf-8",
    )
    (tmp_path / "ignored.txt").write_text('@security_contract("GET /api/v1/nope")\n', encoding="utf-8")

    assert extract_security_contract_routes(tmp_path) == {
        "GET /api/v1/alpha",
        "POST /api/v1/beta/{id}",
    }


def test_live_security_contract_closure() -> None:
    assert extract_security_contract_routes(LIVE_API_DIR) == {entry.contract_key for entry in REST_SECURITY_MANIFEST}
