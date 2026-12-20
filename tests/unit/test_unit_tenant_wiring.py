"""Deployed wiring for the Unit-tenant Lambdas (Wave 2 §1.7 / SCOPE-1, WORK-575).

The 80 Unit-tenant SDL operations were split out of one 12,957-line
``unit_operations.py`` into five domain handlers, each deployed as its own
Lambda behind its own AppSync data source and scoped execution role:

- ``unit-operations`` (18 fields): Units, grants, invites, payment methods, QR;
- ``unit-campaign-operations`` (9 fields): Unit Campaigns, join, roster, catalog;
- ``inventory-operations`` (14 fields): balances, movements, custody, fulfillment;
- ``show-and-sell-operations`` (32 fields): events, allocations, slots, sales, We Owe;
- ``participant-data`` (7 fields): participant-safe read-only projections.

This file pins every deployed link for all five: the Lambda handler entry point
and table env closure, the scoped execution role's table grants, the three
environments' ``lambda_domain_role_arns`` entries, the AppSync data sources, and
every SDL resolver's binding to its owning domain data source.

Parsed with python-hcl2 through the harness in ``test_edge_security.py``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.unit.test_edge_security import TF_APP, block, load_hcl
from tests.unit.test_lambda_table_env_closure import SRC, closure_table_keys, workload_env

MODULES = TF_APP / "modules"
ENVIRONMENTS = TF_APP / "environments"

LAMBDA_MODULE = MODULES / "lambda" / "main.tf"
IAM_MODULE = MODULES / "iam" / "main.tf"
APPSYNC_DIR = MODULES / "appsync"

# function key -> (handler module, entry point, data source resource, IAM role label, DynamoDB policy doc)
DOMAIN_LAMBDAS = {
    "unit-operations": (
        "unit_operations",
        "handle_unit_operation",
        "unit_operations",
        "lambda_unit_tenant_execution",
        "lambda_unit_tenant_dynamodb",
    ),
    "unit-campaign-operations": (
        "unit_campaign_operations",
        "handle_unit_campaign_operation",
        "unit_campaign_operations",
        "lambda_unit_campaign_execution",
        "lambda_unit_campaign_dynamodb",
    ),
    "inventory-operations": (
        "inventory_operations",
        "handle_inventory_operation",
        "inventory_operations",
        "lambda_inventory_execution",
        "lambda_inventory_dynamodb",
    ),
    "show-and-sell-operations": (
        "show_and_sell_operations",
        "handle_show_and_sell_operation",
        "show_and_sell_operations",
        "lambda_show_and_sell_execution",
        "lambda_show_and_sell_dynamodb",
    ),
    "participant-data": (
        "participant_data",
        "handle_participant_data",
        "participant_data",
        "lambda_participant_data_execution",
        "lambda_participant_data_dynamodb",
    ),
}

# function key -> exact DynamoDB tables its scoped role may write.
DOMAIN_WRITE_TABLES = {
    "unit-operations": {"units", "public_order_throttles"},
    "unit-campaign-operations": {"unit_campaigns", "campaigns", "catalogs"},
    "inventory-operations": {"inventory", "order_fulfillments", "orders"},
    "show-and-sell-operations": {"show_and_sells", "inventory", "unit_campaigns"},
    "participant-data": set(),
}

QUERY_FIELDS = {
    "myUnits",
    "unit",
    "unitAdmins",
    "unitInvites",
    "unitCampaignJoinInfo",
    "unitCampaign",
    "unitCampaignCatalog",
    "unitCampaigns",
    "unitCampaignRoster",
    "inventoryPositions",
    "inventoryMovements",
    "scoutCustodyBalances",
    "myScoutCustody",
    "myScoutCustodyScopes",
    "orderFulfillments",
    "unitScoutCampaignOrders",
    "showAndSell",
    "showAndSells",
    "unitCampaignOpportunities",
    "showAndSellOpportunity",
    "eventInventoryAllocations",
    "showAndSellSignups",
    "myScoutCommitments",
    "showAndSellSignupCalendarData",
    "weOweObligation",
    "weOweObligations",
    "showAndSellSales",
    "showAndSellFinalizationPreview",
    "showAndSellFinalizations",
    "showAndSellFinalization",
    "showAndSellFinalizationSaleSnapshots",
    "showAndSellFinalizationWorkSnapshots",
    "showAndSellFinalizationReturnLines",
    "showAndSellFinalizationCredits",
    "unitCampaignCreditAllocations",
    "scoutCampaignCreditAllocations",
    "scoutCampaignPendingAllocations",
    "unitCampaignOrderLines",
    "scoutCampaignOrderLines",
    "unitPaymentMethods",
    "unitPaymentMethodQrDownloadUrl",
}
MUTATION_FIELDS = {
    "createUnit",
    "updateUnit",
    "createUnitInvite",
    "revokeUnitInvite",
    "redeemUnitInvite",
    "revokeUnitAccessGrant",
    "createUnitCampaign",
    "updateUnitCampaign",
    "joinUnitCampaign",
    "removeUnitCampaignMembership",
    "recordInventoryReceipt",
    "adjustInventory",
    "adjustCouncilOnOrder",
    "issueStockToScout",
    "returnStockFromScout",
    "fulfillIndividualOrderLine",
    "reverseIndividualOrderFulfillment",
    "createShowAndSell",
    "updateShowAndSell",
    "updateShowAndSellRoundingDraft",
    "finalizeShowAndSell",
    "reopenShowAndSell",
    "cancelShowAndSell",
    "assignShowAndSellInventory",
    "upsertShowAndSellSlot",
    "deleteShowAndSellSlot",
    "signupScoutForShowAndSellSlot",
    "cancelShowAndSellSignup",
    "confirmShowAndSellWork",
    "createShowAndSellSale",
    "correctShowAndSellSale",
    "voidShowAndSellSale",
    "setWeOweReservation",
    "fulfillWeOwe",
    "createUnitPaymentMethod",
    "updateUnitPaymentMethod",
    "deactivateUnitPaymentMethod",
    "requestUnitPaymentMethodQrUpload",
    "confirmUnitPaymentMethodQrUpload",
    "deleteUnitPaymentMethodQrCode",
}

_ARN_KEYS = re.compile(r'dynamodb_table_arns\["([a-z_]+)"\]')
_FOR_KEYS = re.compile(r"for k in \[([^\]]*)\]")


def _table_keys(statement: dict) -> set[str]:
    """The ``dynamodb_table_arns`` keys one policy statement's resources name."""
    text = str(statement["resources"]).replace("\\", "")
    keys = set(_ARN_KEYS.findall(text))
    for group in _FOR_KEYS.findall(text):
        keys |= {item.strip().strip('"') for item in group.split(",") if item.strip()}
    return keys


def _resource(doc: dict, rtype: str, name: str, section: str = "resource") -> dict:
    """The body of one named resource (or data source), or a loud failure."""
    for entry in doc.get(section, []):
        for rtype_key, bodies in entry.items():
            if rtype_key != rtype:
                continue
            if isinstance(bodies, dict) and name in bodies:
                return bodies[name]
    raise AssertionError(f"{section}.{rtype}.{name} is not declared")


def _function_configs() -> dict:
    """The lambda module's `functions` locals map, as a raw dict."""
    doc = load_hcl(LAMBDA_MODULE)
    for local_block in doc.get("locals", []):
        if "functions" in local_block:
            return local_block["functions"]
    raise AssertionError("the lambda module declares no `functions` locals map")


def _resolver_docs() -> list[dict]:
    return [_hcl(APPSYNC_DIR / "resolvers_queries.tf"), _hcl(APPSYNC_DIR / "resolvers_mutations.tf")]


def _hcl(path: Path) -> dict:
    return load_hcl(path)


@pytest.mark.parametrize("function_key", sorted(DOMAIN_LAMBDAS))
def test_domain_lambda_declares_its_handler_entry_point(function_key: str) -> None:
    module_name, entry_point, _, _, _ = DOMAIN_LAMBDAS[function_key]
    functions = _function_configs()
    assert function_key in functions, f"{function_key} is not deployed"
    config = block(functions[function_key])
    assert f"handlers.{module_name}.{entry_point}" in str(config["handler"]), (
        f"{function_key} must invoke {entry_point} in {module_name}"
    )


@pytest.mark.parametrize("function_key", sorted(DOMAIN_LAMBDAS))
def test_domain_lambda_env_names_every_table_its_closure_reaches(function_key: str) -> None:
    """An env var for each table the domain handler can ask the accessor for.

    ``TableAccessor._get_table`` calls ``get_required_env("<TABLE>_TABLE_NAME")``;
    an un-wired table raises inside the request and replaces the domain answer
    with ``INTERNAL_ERROR`` (the ``2f457c5e`` invite-throttle defect).
    """
    module_name = DOMAIN_LAMBDAS[function_key][0]
    env = workload_env(function_key)
    for key in sorted(closure_table_keys(SRC / "handlers" / f"{module_name}.py")):
        var = f"{key.upper()}_TABLE_NAME"
        assert var in env, f"{function_key}: closure reads tables.{key}, but {var} is not set"
        assert f"table_names.{key}" in env[var], f"{var} must come from var.table_names.{key}"


@pytest.mark.parametrize("function_key", sorted(DOMAIN_LAMBDAS))
def test_domain_role_grants_every_table_its_closure_reaches(function_key: str) -> None:
    """Every table the handler reads must be granted to its execution role."""
    policy_name = DOMAIN_LAMBDAS[function_key][4]
    module_name = DOMAIN_LAMBDAS[function_key][0]
    policy = _resource(load_hcl(IAM_MODULE), "aws_iam_policy_document", policy_name, section="data")
    granted: set[str] = set()
    for statement in [block(s) for s in policy["statement"]]:
        granted |= _table_keys(statement)
    missing = closure_table_keys(SRC / "handlers" / f"{module_name}.py") - granted
    assert not missing, f"{function_key}: role grants no access to {sorted(missing)}"


@pytest.mark.parametrize("function_key", sorted(DOMAIN_LAMBDAS))
def test_domain_role_has_only_its_domain_write_surface(function_key: str) -> None:
    """A domain role cannot write another domain's tables.

    ``participant-data`` holds no write actions at all; the Unit Campaign role
    alone holds the §8.2 legacy campaign link write; fulfillment on the legacy
    ``orders`` table is UpdateItem on the base table only.
    """
    policy_name = DOMAIN_LAMBDAS[function_key][4]
    role_label = DOMAIN_LAMBDAS[function_key][3]
    doc = load_hcl(IAM_MODULE)
    _resource(doc, "aws_iam_role", role_label)
    policy = _resource(doc, "aws_iam_policy_document", policy_name, section="data")

    write_actions = {"dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"}
    writable: set[str] = set()
    for statement in [block(s) for s in policy["statement"]]:
        if not write_actions & set(statement["actions"]):
            continue
        keys = _table_keys(statement)
        writable |= keys
        if "orders" in keys:
            assert set(statement["actions"]) <= {
                "dynamodb:GetItem",
                "dynamodb:Query",
                "dynamodb:UpdateItem",
                "dynamodb:ConditionCheckItem",
                "dynamodb:TransactWriteItems",
            }, "a fulfillment updates an existing Order: no PutItem/DeleteItem on legacy orders"
            assert "/index/" not in str(statement["resources"]), "the Order write targets the base table key"
        if keys & {"campaigns", "catalogs"}:
            assert set(statement["actions"]) == {"dynamodb:UpdateItem", "dynamodb:TransactWriteItems"}, (
                "the §8.2 join link is one conditional update on the campaigns base table"
            )
            assert "/index/" not in str(statement["resources"])
        if "inventory" in keys:
            assert "dynamodb:DeleteItem" not in statement["actions"], (
                "inventory movement history is append-only: Show & Sell deletes slot commitments "
                "on unit_campaigns, never inventory rows"
            )
    assert writable == DOMAIN_WRITE_TABLES[function_key], f"{function_key}: unexpected writes {writable}"
    if function_key == "participant-data":
        for statement in [block(s) for s in policy["statement"]]:
            assert set(statement["actions"]) <= {"dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query"}


def test_inventory_operations_can_query_only_the_orders_reporting_index() -> None:
    policy = _resource(
        load_hcl(IAM_MODULE),
        "aws_iam_policy_document",
        DOMAIN_LAMBDAS["inventory-operations"][4],
        section="data",
    )
    index_statements = [
        block(s)
        for s in policy["statement"]
        if any("orders" in str(r) and "/index/" in str(r) for r in s["resources"])
    ]
    assert len(index_statements) == 1
    assert set(index_statements[0]["actions"]) == {"dynamodb:Query"}
    assert [str(r).strip('"') for r in index_statements[0]["resources"]] == [
        '${var.dynamodb_table_arns["orders"]}/index/unitCampaignId-orderSortKey-index'
    ]


@pytest.mark.parametrize("env_name", ["dev", "prod", "ephemeral"])
def test_every_environment_assigns_each_scoped_domain_role(env_name: str) -> None:
    doc = _hcl(ENVIRONMENTS / env_name / "main.tf")
    for entry in doc.get("module", []):
        for name, bodies in entry.items():
            if name != "lambda":
                continue
            body = block(bodies)
            roles = body["lambda_domain_role_arns"]
            for function_key, (_, _, _, role_label, _) in DOMAIN_LAMBDAS.items():
                assert function_key in roles, f"{env_name}: {function_key} has no execution role entry"
                assert role_label in str(roles[function_key]), f"{env_name}: {function_key} must run on {role_label}"
            table_names = body["table_names"]
            assert "units" in table_names and "unit_campaigns" in table_names


@pytest.mark.parametrize("function_key", sorted(DOMAIN_LAMBDAS))
def test_domain_datasource_is_lambda_backed(function_key: str) -> None:
    _, _, ds_resource, _, _ = DOMAIN_LAMBDAS[function_key]
    doc = load_hcl(APPSYNC_DIR / "datasources_lambda.tf")
    datasource = _resource(doc, "aws_appsync_datasource", ds_resource)
    assert "AWS_LAMBDA" in str(datasource["type"])
    config = block(datasource["lambda_config"][0])
    assert f'lambda_function_arns["{function_key}"]' in str(config["function_arn"]), (
        f"the data source must invoke the {function_key} Lambda"
    )


def test_all_eighty_unit_fields_are_resolved_on_their_domain_datasources() -> None:
    """Every Unit-tenant SDL field resolves on its owning domain's data source.

    The domain handler routers are imported directly so the GraphQL field sets
    pinned here cannot drift from the code each Lambda actually dispatches.
    """
    from src.handlers.inventory_operations import _INVENTORY_RESOLVERS
    from src.handlers.participant_data import _PARTICIPANT_DATA_RESOLVERS
    from src.handlers.show_and_sell_operations import _SHOW_AND_SELL_RESOLVERS
    from src.handlers.unit_campaign_operations import _UNIT_CAMPAIGN_RESOLVERS
    from src.handlers.unit_operations import _RESOLVERS

    expected_field_ds = {
        **{field: "unit_operations" for field in _RESOLVERS},
        **{field: "unit_campaign_operations" for field in _UNIT_CAMPAIGN_RESOLVERS},
        **{field: "inventory_operations" for field in _INVENTORY_RESOLVERS},
        **{field: "show_and_sell_operations" for field in _SHOW_AND_SELL_RESOLVERS},
        **{field: "participant_data" for field in _PARTICIPANT_DATA_RESOLVERS},
    }
    assert len(expected_field_ds) == 81
    assert set(expected_field_ds) == QUERY_FIELDS | MUTATION_FIELDS

    bound: dict[str, str] = {}
    for doc in _resolver_docs():
        for resource in doc.get("resource", []):
            for res_type, instances in resource.items():
                if res_type != "aws_appsync_resolver":
                    continue
                for _, attrs in instances.items():
                    field = attrs.get("field")
                    datasource = attrs.get("data_source")
                    kind = attrs.get("type")
                    if isinstance(field, str) and field in expected_field_ds:
                        bound[f"{kind}:{field}"] = str(datasource)

    for field in sorted(QUERY_FIELDS):
        assert bound.get(f"Query:{field}") == f"${{aws_appsync_datasource.{expected_field_ds[field]}.name}}", (
            f"Query.{field} is bound to {bound.get(f'Query:{field}')}"
        )
    for field in sorted(MUTATION_FIELDS):
        assert bound.get(f"Mutation:{field}") == f"${{aws_appsync_datasource.{expected_field_ds[field]}.name}}", (
            f"Mutation.{field} is bound to {bound.get(f'Mutation:{field}')}"
        )
    assert len(bound) == 81, f"expected exactly 81 Unit-tenant resolvers, got {sorted(bound)}"


def test_iam_module_declares_unique_output_names() -> None:
    """Duplicate output names make OpenTofu reject the IAM module before planning."""
    doc = load_hcl(IAM_MODULE)
    outputs = [label for entry in doc.get("output", []) for label in entry]
    assert len(outputs) == len(set(outputs)), "duplicate output block in tofu/application/modules/iam/main.tf"
