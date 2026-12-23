from __future__ import annotations

import pytest

from tests.unit.test_edge_security import TF_APP, block, load_hcl, modules
from tests.unit.test_lambda_table_env_closure import common_env, deployed_workloads, workload_env

IAM_MODULE = TF_APP / "modules" / "iam" / "main.tf"
DYNAMODB_MODULE = TF_APP / "modules" / "dynamodb" / "main.tf"
LAMBDA_MODULE = TF_APP / "modules" / "lambda" / "main.tf"
ENVIRONMENTS = TF_APP / "environments"
ENVS = ("dev", "ephemeral", "prod")

EXPECTED_DOMAIN_ROLES = {
    "delete-campaign-orders": "lambda_campaign_execution",
    "transfer-ownership": "lambda_profile_sharing_execution",
    "delete-profile-cascade": "lambda_profile_sharing_execution",
    "request-qr-upload": "lambda_payment_execution",
    "confirm-qr-upload": "lambda_payment_execution",
    "generate-qr-code-presigned-url": "lambda_payment_execution",
    "delete-qr-code": "lambda_payment_execution",
    "list-catalogs-in-use": "lambda_account_reporting_execution",
    "post-auth": "lambda_post_auth_execution",
    "public-orders": "lambda_public_orders_execution",
    "unit-operations": "lambda_unit_tenant_execution",
    "unit-campaign-operations": "lambda_unit_campaign_execution",
    "inventory-operations": "lambda_inventory_execution",
    "show-and-sell-operations": "lambda_show_and_sell_execution",
    "participant-data": "lambda_participant_data_execution",
}

EXPECTED_TABLE_KEYS = {
    "accounts",
    "catalogs",
    "profiles",
    "campaigns",
    "orders",
    "shares",
    "invites",
    "shared_campaigns",
    "public_order_throttles",
    "units",
    "unit_campaigns",
    "inventory",
    "order_fulfillments",
    "show_and_sells",
}

UNIT_TABLES_ENV = {
    "UNITS_TABLE_NAME": "${var.table_names.units}",
    "UNIT_CAMPAIGNS_TABLE_NAME": "${var.table_names.unit_campaigns}",
    "INVENTORY_TABLE_NAME": "${var.table_names.inventory}",
    "SHOW_AND_SELLS_TABLE_NAME": "${var.table_names.show_and_sells}",
}

STANDALONE_UNIT_TABLE_FUNCTIONS = (
    "list-catalogs-in-use",
    "unit-operations",
    "unit-campaign-operations",
    "inventory-operations",
    "show-and-sell-operations",
    "participant-data",
    "delete-campaign-orders",
    "delete-profile-cascade",
)

USER_POOL_UNIT_TABLE_FUNCTIONS = ("delete-account", "admin-operations")


def _output_value(module_path, name: str) -> dict:
    for entry in load_hcl(module_path).get("output", []):
        if name in entry:
            value = block(entry[name])["value"]
            return block(value)
    raise AssertionError(f"{module_path}: output {name} not found")


@pytest.mark.parametrize("env_name", ENVS)
def test_environment_reuses_iam_role_map_and_dynamodb_table_names(env_name: str) -> None:
    found = modules(load_hcl(ENVIRONMENTS / env_name / "main.tf"), "lambda")
    assert len(found) == 1, f"{env_name}: expected exactly one module.lambda block"
    body = found[0]
    assert body["lambda_domain_role_arns"] == "${module.iam.lambda_domain_role_arns}"
    assert body["table_names"] == "${module.dynamodb.table_names}"


def test_iam_module_exports_exact_domain_role_map() -> None:
    exported = _output_value(IAM_MODULE, "lambda_domain_role_arns")
    expected = {key: f"${{aws_iam_role.{role}.arn}}" for key, role in EXPECTED_DOMAIN_ROLES.items()}
    assert exported == expected

    individual_outputs = {
        name: block(body)["value"] for entry in load_hcl(IAM_MODULE).get("output", []) for name, body in entry.items()
    }
    for function_key, role_label in EXPECTED_DOMAIN_ROLES.items():
        matching_outputs = [
            value
            for name, value in individual_outputs.items()
            if name.startswith("lambda_")
            and name.endswith("_execution_role_arn")
            and value == f"${{aws_iam_role.{role_label}.arn}}"
        ]
        assert matching_outputs, f"role {role_label} for {function_key} has no matching scoped role ARN output"


def test_dynamodb_table_names_output_matches_expected_keys() -> None:
    exported = _output_value(DYNAMODB_MODULE, "table_names")
    assert set(exported) == EXPECTED_TABLE_KEYS
    assert exported == {key: f"${{aws_dynamodb_table.{key}.name}}" for key in sorted(EXPECTED_TABLE_KEYS)}


def test_lambda_module_extracts_unit_tables_env_local() -> None:
    locals_blocks = load_hcl(LAMBDA_MODULE).get("locals", [])
    merged_locals: dict = {}
    for entry in locals_blocks:
        merged_locals.update(block(entry))
    assert block(merged_locals["unit_tables_env"]) == UNIT_TABLES_ENV


@pytest.mark.parametrize("key", STANDALONE_UNIT_TABLE_FUNCTIONS)
def test_standalone_functions_reuse_unit_tables_env_local(key: str) -> None:
    config = block(deployed_workloads()[key])
    assert config["extra_env"] == "${local.unit_tables_env}"
    env = workload_env(key)
    for env_key, expression in UNIT_TABLES_ENV.items():
        assert env[env_key] == expression
    assert not (set(UNIT_TABLES_ENV) & set(common_env()))


@pytest.mark.parametrize("key", USER_POOL_UNIT_TABLE_FUNCTIONS)
def test_user_pool_functions_merge_unit_tables_env_local(key: str) -> None:
    config = block(deployed_workloads()[key])
    text = str(config["extra_env"])
    assert text.startswith("${merge(local.unit_tables_env,"), (
        f"{key}: extra_env must merge local.unit_tables_env, got {text}"
    )
    assert "UNITS_TABLE_NAME" not in text
    env = workload_env(key)
    for env_key, expression in UNIT_TABLES_ENV.items():
        assert env[env_key] == expression
    assert env["USER_POOL_ID"] == "${var.user_pool_id}"
