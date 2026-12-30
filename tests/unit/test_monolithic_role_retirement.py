"""Wiring contract for the #355 retirement of the monolithic Lambda role.

#326 split the monolithic shared Lambda execution role into scoped per-domain
roles (campaign #351, profile/sharing #352, payment #353, account/reporting
#354) plus a dedicated role for the Cognito post-auth trigger (#355). #355
(chunk 5, final) removes the monolithic role entirely:

- the iam module declares no ``aws_iam_role.lambda_execution``, its retired
  inline policies, or a ``lambda_execution_role_arn`` output;
- the post-auth replacement role's inline policy grants exactly
  GetItem/PutItem/UpdateItem on the accounts table — no S3, CloudFront, or
  Cognito grants anywhere in its attached policies;
- the lambda module has no ``lambda_role_arn`` variable and its role-resolution
  locals index ``var.lambda_domain_role_arns`` directly (no shared fallback —
  a missing entry fails the plan loudly);
- the cognito module attaches its admin policy to the dedicated admin-role
  variable, with no legacy ``lambda_execution_role_arn`` fallback;
- every non-admin Lambda function key (app and trigger) has an entry in the
  ``lambda_domain_role_arns`` map of ALL THREE environments (dev, prod,
  ephemeral), so tofu plan can never hit the loud missing-entry failure.

These tests parse the OpenTofu configuration into a semantic model (via
python-hcl2, the pattern established by test_cloudfront_oac.py,
test_admin_resolver_wiring.py, and test_edge_security.py) and assert the
meaning of the retirement contract. The recovery script's import list is
covered behaviorally by test_ephemeral_reliability.py, which executes the
script with stubbed aws/tofu executables and asserts the recorded ``tofu
import`` addresses: the retired monolithic role is absent and the post-auth
role plus its basic-execution attachment and DynamoDB policy are present.
"""

from __future__ import annotations

from tests.unit.test_edge_security import (
    TF_APP,
    block,
    first_resource,
    load_hcl,
    modules,
    resources,
)

IAM_DOC = load_hcl(TF_APP / "modules" / "iam" / "main.tf")
LAMBDA_DOC = load_hcl(TF_APP / "modules" / "lambda" / "main.tf")
DYNAMODB_DOC = load_hcl(TF_APP / "modules" / "dynamodb" / "main.tf")
COGNITO_DOC = load_hcl(TF_APP / "modules" / "cognito" / "main.tf")
ENVIRONMENTS = ("dev", "prod", "ephemeral", "floci")


def _variables(doc: dict) -> set[str]:
    return {name for entry in doc.get("variable", []) for name in entry}


def _variable_attrs(doc: dict, name: str) -> dict:
    for entry in doc.get("variable", []):
        if name in entry:
            return entry[name]
    raise AssertionError(f"variable {name} not found")


def _outputs(doc: dict) -> set[str]:
    return {name for entry in doc.get("output", []) for name in entry}


def _locals(doc: dict) -> dict:
    merged = {}
    for entry in doc.get("locals", []):
        merged.update(entry)
    return merged


def _policy_document(doc: dict, name: str) -> dict:
    name = name.removesuffix("[0]")
    for entry in doc.get("data", []):
        bodies = entry.get("aws_iam_policy_document", {})
        if name in bodies:
            return block(bodies[name])
    raise AssertionError(f"data.aws_iam_policy_document.{name} not found")


def _inline_policy_statements(doc: dict, role_label: str) -> list[tuple[str, list[dict]]]:
    """(policy label, statements) for every inline policy attached to the role."""
    attached = []
    for label, body in resources(doc, "aws_iam_role_policy"):
        if body.get("role") != f"${{aws_iam_role.{role_label}.id}}":
            continue
        ref = body.get("policy", "")
        prefix, suffix = "${data.aws_iam_policy_document.", ".json}"
        assert ref.startswith(prefix) and ref.endswith(suffix), (
            f"{label}: policy must be rendered from a data.aws_iam_policy_document"
        )
        attached.append((label, _policy_document(doc, ref[len(prefix) : -len(suffix)]).get("statement", [])))
    return attached


def _lambda_module_block(env: str) -> dict:
    found = modules(load_hcl(TF_APP / "environments" / env / "main.tf"), "lambda")
    assert len(found) == 1, f"{env}: exactly one lambda module block expected"
    return found[0]


def _all_function_keys() -> list[str]:
    merged = _locals(LAMBDA_DOC)
    admin = set(merged["admin_function_keys"]) | set(merged["admin_trigger_keys"])
    keys = sorted(set(merged["functions"]) | set(merged["trigger_functions"]))
    return [k for k in keys if k not in admin]


class TestMonolithicRoleRemoved:
    """The monolithic role, its policies, and its plumbing are gone."""

    def test_iam_module_declares_no_monolithic_role(self) -> None:
        assert all(label != "lambda_execution" for label, _ in resources(IAM_DOC, "aws_iam_role"))
        assert all(label != "lambda_basic" for label, _ in resources(IAM_DOC, "aws_iam_role_policy_attachment"))
        retired_policies = {"lambda_dynamodb", "lambda_s3", "lambda_cloudfront"}
        policy_labels = {label for label, _ in resources(IAM_DOC, "aws_iam_role_policy")}
        assert retired_policies.isdisjoint(policy_labels), (
            f"retired monolithic inline policies still declared: {retired_policies & policy_labels}"
        )
        assert "lambda_execution_role_arn" not in _outputs(IAM_DOC)
        assert "lambda_execution_role_name" not in _outputs(IAM_DOC)
        assert "lambda_execution_role_arn" not in _variables(IAM_DOC)

    def test_iam_module_declares_post_auth_role(self) -> None:
        role = first_resource(IAM_DOC, "aws_iam_role", "lambda_post_auth_execution")
        assert role["assume_role_policy"] == "${data.aws_iam_policy_document.lambda_assume_role.json}"
        assert "lambda_post_auth_execution_role_arn" in _outputs(IAM_DOC)
        attachment = first_resource(IAM_DOC, "aws_iam_role_policy_attachment", "lambda_post_auth_basic")
        assert attachment["role"] == "${aws_iam_role.lambda_post_auth_execution.name}"

    def test_post_auth_role_scoped_to_accounts_table(self) -> None:
        """The post-auth role's inline policies grant DynamoDB access to the
        accounts table only: exactly GetItem/PutItem/UpdateItem, no S3,
        CloudFront, or Cognito grants."""
        attached = _inline_policy_statements(IAM_DOC, "lambda_post_auth_execution")
        assert [label for label, _ in attached] == ["lambda_post_auth_dynamodb"], (
            "post-auth role must carry exactly its DynamoDB inline policy "
            "(plus the managed AWSLambdaBasicExecutionRole attachment)"
        )
        [(_, statements)] = attached
        assert len(statements) == 1
        statement = statements[0]
        assert statement.get("effect") == "Allow"
        assert sorted(statement.get("actions", [])) == [
            "dynamodb:GetItem",
            "dynamodb:PutItem",
            "dynamodb:UpdateItem",
        ]
        assert statement.get("resources") == ['${var.dynamodb_table_arns["accounts"]}']


class TestLambdaModuleHasNoSharedFallback:
    def test_no_shared_role_variable(self) -> None:
        assert "lambda_role_arn" not in _variables(LAMBDA_DOC)

    def test_role_resolution_indexes_domain_map_directly(self) -> None:
        merged = _locals(LAMBDA_DOC)
        for local_name in ("app_role_arn", "trigger_role_arn"):
            expr = merged[local_name]
            assert "var.lambda_domain_role_arns" in expr, (
                f"local.{local_name} must resolve non-admin functions through the domain-role map"
            )
            assert "var.lambda_role_arn" not in expr, f"local.{local_name} must not fall back to a shared role"
            assert "coalesce" not in expr, f"local.{local_name} must not coalesce a shared-role fallback"


class TestCognitoModuleHasNoLegacyFallback:
    def test_admin_policy_targets_admin_role_variable(self) -> None:
        assert "lambda_execution_role_arn" not in _variables(COGNITO_DOC)
        admin_var = _variable_attrs(COGNITO_DOC, "lambda_admin_execution_role_arn")
        assert "default" not in admin_var, "admin role ARN must be required (no fallback default)"
        policy = first_resource(COGNITO_DOC, "aws_iam_role_policy", "lambda_cognito_admin")
        assert "var.lambda_admin_execution_role_arn" in policy["role"], (
            "the Cognito admin policy must attach to the dedicated admin role (#121); "
            "the monolithic shared role was retired in #355"
        )


class TestEveryFunctionHasScopedRole:
    """Every non-admin function key resolves via lambda_domain_role_arns in all envs."""

    def test_all_non_admin_functions_have_domain_entries(self) -> None:
        function_keys = _all_function_keys()
        assert function_keys
        for env in ENVIRONMENTS:
            domain_map = _lambda_module_block(env)["lambda_domain_role_arns"]
            missing = [k for k in function_keys if k not in domain_map]
            assert not missing, f"{env}: functions missing a lambda_domain_role_arns entry: {missing}"
            assert domain_map["post-auth"] == "${module.iam.lambda_post_auth_execution_role_arn}", (
                f"{env}: post-auth trigger must map to the scoped post-auth role"
            )

    def test_environments_pass_no_monolithic_wiring(self) -> None:
        for env in ENVIRONMENTS:
            attrs = _lambda_module_block(env)
            legacy = {"lambda_role_arn", "lambda_execution_role_arn"} & {k for k in attrs if not k.startswith("__")}
            assert not legacy, f"{env}: legacy monolithic/shared role wiring remains: {sorted(legacy)}"


class TestPhase1TableAndRoleConsolidation:
    def test_ten_tables_and_map_outputs(self) -> None:
        tables = {label for label, _ in resources(DYNAMODB_DOC, "aws_dynamodb_table")}
        assert tables == {
            "accounts",
            "catalogs",
            "profiles",
            "campaigns",
            "orders",
            "shares",
            "invites",
            "public_order_throttles",
            "units",
            "unit_campaign_ledger",
        }
        for map_key in ("table_arns", "table_names"):
            outputs = [
                body["value"] for entry in DYNAMODB_DOC.get("output", []) for k, body in entry.items() if k == map_key
            ]
            assert len(outputs) == 1
            assert set(outputs[0]) == tables
        assert "shared_campaigns_table_name" not in _outputs(DYNAMODB_DOC)
        for name in ("units_table_name", "unit_campaign_ledger_table_name", "public_order_throttles_table_name"):
            assert name in _outputs(DYNAMODB_DOC)

    def test_units_and_ledger_keys_ttl_and_encryption(self) -> None:
        for label, gsi_names in (
            (
                "units",
                {
                    "accountId-unitId-index",
                    "metadataKey-createdAt-index",
                    "catalogId-index",
                    "profileId-unitCampaignId-index",
                },
            ),
            ("unit_campaign_ledger", {"profileId-sk-index"}),
        ):
            table = first_resource(DYNAMODB_DOC, "aws_dynamodb_table", label)
            assert table["hash_key"] == "pk" and table["range_key"] == "sk"
            assert table["billing_mode"] == "PAY_PER_REQUEST"
            assert table["ttl"] == [{"attribute_name": "expiresAtEpoch", "enabled": True}]
            assert block(table["server_side_encryption"])["enabled"] is False
            indexes = table["global_secondary_index"]
            assert {g["name"] for g in indexes} == gsi_names
            assert all(g["projection_type"] == "ALL" for g in indexes)

    def test_orders_gsi_added_and_campaign_key_index_retired(self) -> None:
        orders = first_resource(DYNAMODB_DOC, "aws_dynamodb_table", "orders")
        order_indexes = {g["name"]: g for g in orders["global_secondary_index"]}
        assert "unitCampaignId-orderSortKey-index" in order_indexes
        gsi = order_indexes["unitCampaignId-orderSortKey-index"]
        assert gsi["key_schema"] == [
            {"attribute_name": "unitCampaignId", "key_type": "HASH"},
            {"attribute_name": "orderSortKey", "key_type": "RANGE"},
        ]
        campaigns = first_resource(DYNAMODB_DOC, "aws_dynamodb_table", "campaigns")
        assert all(g["name"] != "unitCampaignKey-index" for g in campaigns["global_secondary_index"])
        assert all(a["name"] != "unitCampaignKey" for a in campaigns["attribute"])

    def test_admin_policy_has_transactions_and_non_admin_roles_have_no_scan(self) -> None:
        admin_actions = {a for s in _policy_document(IAM_DOC, "lambda_dynamodb")["statement"] for a in s["actions"]}
        assert "dynamodb:ConditionCheckItem" in admin_actions
        assert "dynamodb:TransactWriteItems" in admin_actions

        non_admin_roles = [
            label
            for label, _ in resources(IAM_DOC, "aws_iam_role")
            if label.startswith("lambda_") and label != "lambda_admin_execution"
        ]
        for role_label in non_admin_roles:
            for policy_label, statements in _inline_policy_statements(IAM_DOC, role_label):
                actions = {a for s in statements for a in s["actions"]}
                assert "dynamodb:Scan" not in actions, f"{role_label}.{policy_label} grants Scan"

    def test_unit_ops_write_tables_include_campaigns(self) -> None:
        assert _locals(IAM_DOC)["unit_ops_write_table_arns"] == (
            '${[for k in ["units", "public_order_throttles", "campaigns"] : var.dynamodb_table_arns[k]]}'
        )

    def test_campaign_ledger_policy_omits_standalone_deletes(self) -> None:
        campaign_writes = _locals(IAM_DOC)["campaign_write_table_arns"]
        assert campaign_writes == ('${[for k in ["campaigns", "orders", "profiles"] : var.dynamodb_table_arns[k]]}')
        assert '"unit_campaign_ledger"' not in campaign_writes
        assert '"units"' not in campaign_writes
        assert '"accounts"' not in campaign_writes

        statements = _policy_document(IAM_DOC, "lambda_campaign_dynamodb")["statement"]
        ledger_write_stmts = [
            stmt
            for stmt in statements
            if stmt.get("resources") == ['${var.dynamodb_table_arns["unit_campaign_ledger"]}']
        ]
        assert len(ledger_write_stmts) == 1
        assert sorted(ledger_write_stmts[0]["actions"]) == [
            "dynamodb:ConditionCheckItem",
            "dynamodb:PutItem",
            "dynamodb:TransactWriteItems",
            "dynamodb:UpdateItem",
        ]
        assert "dynamodb:DeleteItem" not in ledger_write_stmts[0]["actions"]
        assert "dynamodb:BatchWriteItem" not in ledger_write_stmts[0]["actions"]

        units_stmts = [stmt for stmt in statements if stmt.get("resources") == ['${var.dynamodb_table_arns["units"]}']]
        assert len(units_stmts) == 1
        assert sorted(units_stmts[0]["actions"]) == [
            "dynamodb:ConditionCheckItem",
            "dynamodb:TransactWriteItems",
        ]
        for forbidden_units_action in (
            "dynamodb:PutItem",
            "dynamodb:UpdateItem",
            "dynamodb:DeleteItem",
            "dynamodb:BatchWriteItem",
            "dynamodb:GetItem",
            "dynamodb:Query",
            "dynamodb:Scan",
        ):
            assert forbidden_units_action not in units_stmts[0]["actions"]

        write_actions = {
            "dynamodb:PutItem",
            "dynamodb:UpdateItem",
            "dynamodb:DeleteItem",
            "dynamodb:BatchWriteItem",
        }
        for stmt in statements:
            if set(stmt.get("actions", [])) & write_actions:
                resources_text = str(stmt.get("resources", []))
                assert '"units"' not in resources_text
                assert '"accounts"' not in resources_text

        accounts_txn_writes = [
            stmt
            for stmt in statements
            if "dynamodb:TransactWriteItems" in stmt.get("actions", [])
            and stmt.get("resources") == ['${var.dynamodb_table_arns["accounts"]}']
        ]
        assert accounts_txn_writes == []

        s3_stmts = _policy_document(IAM_DOC, "lambda_campaign_s3")["statement"]
        assert len(s3_stmts) == 1
        assert s3_stmts[0]["actions"] == ["s3:GetObject"]
        assert s3_stmts[0]["resources"] == ["${var.exports_bucket_arn}/payment-qr-codes/*"]

    def test_inventory_ops_role_policy_tightened(self) -> None:
        locals_ = _locals(IAM_DOC)
        assert locals_["inventory_ops_table_keys"] == [
            "unit_campaign_ledger",
            "orders",
            "units",
            "profiles",
            "catalogs",
        ]
        assert "inventory_ops_write_table_arns" not in locals_

        attached = _inline_policy_statements(IAM_DOC, "lambda_inventory_ops_execution")
        assert [label for label, _ in attached] == ["lambda_inventory_ops_dynamodb"]
        statements = _policy_document(IAM_DOC, "lambda_inventory_ops_dynamodb")["statement"]
        assert len(statements) == 3

        read_stmts = [
            stmt
            for stmt in statements
            if stmt.get("resources") == "${concat(local.inventory_ops_table_arns, local.inventory_ops_index_arns)}"
        ]
        assert len(read_stmts) == 1
        assert sorted(read_stmts[0]["actions"]) == [
            "dynamodb:BatchGetItem",
            "dynamodb:GetItem",
            "dynamodb:Query",
        ]

        ledger_stmts = [
            stmt
            for stmt in statements
            if stmt.get("resources") == ['${var.dynamodb_table_arns["unit_campaign_ledger"]}']
        ]
        assert len(ledger_stmts) == 1
        assert sorted(ledger_stmts[0]["actions"]) == [
            "dynamodb:ConditionCheckItem",
            "dynamodb:PutItem",
            "dynamodb:TransactWriteItems",
            "dynamodb:UpdateItem",
        ]
        assert "dynamodb:DeleteItem" not in ledger_stmts[0]["actions"]

        order_stmts = [stmt for stmt in statements if stmt.get("resources") == ['${var.dynamodb_table_arns["orders"]}']]
        assert len(order_stmts) == 1
        assert sorted(order_stmts[0]["actions"]) == [
            "dynamodb:ConditionCheckItem",
            "dynamodb:TransactWriteItems",
            "dynamodb:UpdateItem",
        ]
        assert "dynamodb:PutItem" not in order_stmts[0]["actions"]
        assert "dynamodb:DeleteItem" not in order_stmts[0]["actions"]

    def test_show_sell_ops_role_policy_tightened_and_s3_read_only(self) -> None:
        locals_ = _locals(IAM_DOC)
        assert locals_["show_sell_ops_table_keys"] == [
            "unit_campaign_ledger",
            "units",
            "profiles",
            "shares",
            "campaigns",
            "catalogs",
        ]
        assert "show_sell_ops_write_table_arns" not in locals_

        attached = _inline_policy_statements(IAM_DOC, "lambda_show_sell_ops_execution")
        assert {label for label, _ in attached} == {
            "lambda_show_sell_ops_dynamodb",
            "lambda_show_sell_ops_s3",
        }

        statements = _policy_document(IAM_DOC, "lambda_show_sell_ops_dynamodb")["statement"]
        assert len(statements) == 3

        read_stmts = [
            stmt
            for stmt in statements
            if stmt.get("resources") == "${concat(local.show_sell_ops_table_arns, local.show_sell_ops_index_arns)}"
        ]
        assert len(read_stmts) == 1
        assert sorted(read_stmts[0]["actions"]) == [
            "dynamodb:BatchGetItem",
            "dynamodb:GetItem",
            "dynamodb:Query",
        ]

        ledger_stmts = [
            stmt
            for stmt in statements
            if stmt.get("resources") == ['${var.dynamodb_table_arns["unit_campaign_ledger"]}']
        ]
        assert len(ledger_stmts) == 1
        assert sorted(ledger_stmts[0]["actions"]) == [
            "dynamodb:ConditionCheckItem",
            "dynamodb:DeleteItem",
            "dynamodb:PutItem",
            "dynamodb:TransactWriteItems",
            "dynamodb:UpdateItem",
        ]

        units_stmts = [stmt for stmt in statements if stmt.get("resources") == ['${var.dynamodb_table_arns["units"]}']]
        assert len(units_stmts) == 1
        assert sorted(units_stmts[0]["actions"]) == [
            "dynamodb:ConditionCheckItem",
            "dynamodb:TransactWriteItems",
        ]
        assert "dynamodb:DeleteItem" not in units_stmts[0]["actions"]
        assert {"dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"}.isdisjoint(units_stmts[0]["actions"])

        s3_policy = first_resource(IAM_DOC, "aws_iam_role_policy", "lambda_show_sell_ops_s3")
        assert s3_policy["name"] == "s3-unit-qr-read"
        assert s3_policy["role"] == "${aws_iam_role.lambda_show_sell_ops_execution.id}"
        s3_stmts = _policy_document(IAM_DOC, "lambda_show_sell_ops_s3")["statement"]
        assert len(s3_stmts) == 1
        assert s3_stmts[0]["effect"] == "Allow"
        assert s3_stmts[0]["actions"] == ["s3:GetObject"]
        assert s3_stmts[0]["resources"] == ["${var.exports_bucket_arn}/payment-qr-codes/units/*"]

    def test_dataset_role_is_strictly_read_only_and_new_role_outputs_exist(self) -> None:
        attached = _inline_policy_statements(IAM_DOC, "lambda_dataset_execution")
        assert [label for label, _ in attached] == ["lambda_dataset_dynamodb"]
        for _, statements in attached:
            for s in statements:
                assert set(s["actions"]) <= {"dynamodb:GetItem", "dynamodb:Query", "dynamodb:BatchGetItem"}
        outputs = _outputs(IAM_DOC)
        for name in (
            "lambda_unit_ops_execution_role_arn",
            "lambda_inventory_ops_execution_role_arn",
            "lambda_show_sell_ops_execution_role_arn",
            "lambda_dataset_execution_role_arn",
        ):
            assert name in outputs

    def test_lambda_common_env_and_rest_functions(self) -> None:
        locals_ = _locals(LAMBDA_DOC)
        common_env = str(locals_["common_env"])
        assert "SHARED_CAMPAIGNS_TABLE_NAME" not in common_env
        assert "UNITS_TABLE_NAME" in common_env and "var.table_names.units" in common_env
        assert "UNIT_CAMPAIGN_LEDGER_TABLE_NAME" in common_env and "var.table_names.unit_campaign_ledger" in common_env
        assert (
            "PUBLIC_ORDER_THROTTLES_TABLE_NAME" in common_env and "var.table_names.public_order_throttles" in common_env
        )

        expected_functions = {
            "account-operations": ("handlers.rest_account.lambda_handler", 15, 256),
            "payment-operations": ("handlers.rest_payments.lambda_handler", 15, 256),
            "profile-sharing-operations": ("handlers.rest_profiles.lambda_handler", 30, 256),
            "catalog-operations": ("handlers.rest_catalogs.lambda_handler", 15, 256),
            "campaign-order-operations": ("handlers.rest_campaigns_orders.lambda_handler", 30, 256),
            "unit-operations": ("handlers.rest_units.lambda_handler", 30, 256),
            "inventory-operations": ("handlers.rest_inventory.lambda_handler", 30, 256),
            "show-and-sell-operations": ("handlers.rest_show_and_sell.lambda_handler", 30, 256),
            "dataset-operations": ("handlers.rest_datasets.lambda_handler", 28, 256),
        }
        for key, (handler, timeout, memory) in expected_functions.items():
            spec = locals_["functions"][key]
            assert spec["handler"] == handler
            assert spec["timeout"] == timeout
            assert spec["memory_size"] == memory

        assert locals_["functions"]["public-orders"]["handler"] == "handlers.rest_public_orders.lambda_handler"
        assert "function_invoke_arns" in _outputs(LAMBDA_DOC)
        runtime_outputs = [
            body for entry in LAMBDA_DOC.get("output", []) for k, body in entry.items() if k == "python_runtime"
        ]
        assert runtime_outputs and runtime_outputs[0]["value"] == "python3.14"

    def test_lambda_map_outputs_use_explicit_literal_keys(self) -> None:
        outputs = {k: body for entry in LAMBDA_DOC.get("output", []) for k, body in entry.items()}
        locals_ = _locals(LAMBDA_DOC)
        app_keys = set(locals_["functions"])
        trigger_keys = set(locals_["trigger_functions"])
        expected = {
            "function_arns": (app_keys, "aws_lambda_function.functions", "arn"),
            "function_names": (app_keys, "aws_lambda_function.functions", "function_name"),
            "function_invoke_arns": (app_keys, "aws_lambda_function.functions", "invoke_arn"),
            "trigger_function_arns": (trigger_keys, "aws_lambda_function.trigger_functions", "arn"),
            "log_group_names": (app_keys, "aws_cloudwatch_log_group.functions", "name"),
        }
        assert len(app_keys) == 12
        assert len(trigger_keys) == 3
        for name, (keys, resource_ref, attr) in expected.items():
            value = outputs[name]["value"]
            assert isinstance(value, dict), name
            assert set(value) == keys, name
            for key, val in value.items():
                assert val == f'${{{resource_ref}["{key}"].{attr}}}', f"{name}[{key}]={val}"
        source = (TF_APP / "modules" / "lambda" / "main.tf").read_text()
        assert "{ for k, v in aws_lambda_function." not in source
        assert "{ for k, v in aws_cloudwatch_log_group." not in source

    def test_rest_operations_role_mappings_in_all_environments(self) -> None:
        expected_map = {
            "account-operations": "${module.iam.lambda_account_reporting_execution_role_arn}",
            "catalog-operations": "${module.iam.lambda_account_reporting_execution_role_arn}",
            "payment-operations": "${module.iam.lambda_payment_execution_role_arn}",
            "profile-sharing-operations": "${module.iam.lambda_profile_sharing_execution_role_arn}",
            "campaign-order-operations": "${module.iam.lambda_campaign_execution_role_arn}",
            "unit-operations": "${module.iam.lambda_unit_ops_execution_role_arn}",
            "inventory-operations": "${module.iam.lambda_inventory_ops_execution_role_arn}",
            "show-and-sell-operations": "${module.iam.lambda_show_sell_ops_execution_role_arn}",
            "dataset-operations": "${module.iam.lambda_dataset_execution_role_arn}",
        }
        for env in ENVIRONMENTS:
            domain_map = _lambda_module_block(env)["lambda_domain_role_arns"]
            for key, arn in expected_map.items():
                assert domain_map[key] == arn, f"{env}: {key} mapped to {domain_map.get(key)}, expected {arn}"

    def test_floci_domain_routes_wire_rest_and_account_delete(self) -> None:
        apigw_blocks = modules(load_hcl(TF_APP / "environments" / "floci" / "main.tf"), "apigateway")
        assert len(apigw_blocks) == 1
        routes = apigw_blocks[0]["domain_routes"]
        for key, tier, prefix, sub_path, lambda_key in (
            ("public_offers", "public", "offers", None, "public-orders"),
            ("public_receipts", "public", "receipts", None, "public-orders"),
        ):
            assert routes[key]["tier"] == tier
            assert routes[key]["prefix"] == prefix
            assert routes[key].get("sub_path") == sub_path
            assert routes[key]["lambda_key"] == lambda_key

        for tier in ("v1", "ui"):
            delete_route = routes[f"{tier}_account_delete"]
            assert delete_route["prefix"] == "account"
            assert delete_route["sub_path"] == "delete"
            assert delete_route["lambda_key"] == "delete-account"
            for label, prefix in (
                ("account", "account"),
                ("payments", "payments"),
                ("profiles", "profiles"),
                ("catalogs", "catalogs"),
                ("campaigns", "campaigns"),
                ("units", "units"),
                ("inventory", "inventory"),
                ("show_and_sells", "show-and-sells"),
                ("admin", "admin"),
            ):
                assert routes[f"{tier}_{label}"]["prefix"] == prefix
                assert routes[f"{tier}_{label}"].get("sub_path") is None
            assert routes[f"{tier}_units"]["lambda_key"] == "unit-operations"
            assert routes[f"{tier}_inventory"]["lambda_key"] == "inventory-operations"
            show_sell_route = routes[f"{tier}_show_and_sells"]
            assert show_sell_route["lambda_key"] == "show-and-sell-operations"
            assert show_sell_route["lambda_invoke_arn"] == (
                '${module.lambda.function_invoke_arns["show-and-sell-operations"]}'
            )
            assert show_sell_route["lambda_function_name"] == (
                '${module.lambda.function_names["show-and-sell-operations"]}'
            )

        assert all(r.get("sub_path") != "me" for r in routes.values())
        tuples = [(r["tier"], r["prefix"], r.get("sub_path")) for r in routes.values()]
        assert len(set(tuples)) == len(tuples)
