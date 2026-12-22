"""WORK-658 regression: custom Unit payment methods must not hit AccessDeniedException.

Every Show & Sell sale or sale correction using a ``CUSTOM:<paymentMethodId>``
payment method stages a ``ConditionCheck`` on ``tables.units`` inside
``TransactWriteItems`` (``payment_method_condition_action`` in
``src/utils/sale_payment_models.py``, staged by ``show_and_sell_operations.py``
for both create and correct). DynamoDB authorizes each member action of a
transaction against the target table, so the ``show-and-sell-operations`` role
must grant ``ConditionCheckItem`` and ``TransactWriteItems`` on the ``units``
table. Before WORK-658 it granted only GetItem/BatchGetItem/Query there, and
every custom-method sale failed in AWS with ``AccessDeniedException``.
"""

from __future__ import annotations

import re

from tests.unit.test_edge_security import TF_APP, block, load_hcl

IAM_MODULE = TF_APP / "modules" / "iam" / "main.tf"
POLICY_NAME = "lambda_show_and_sell_dynamodb"
UNITS_TXN_ACTIONS = ["dynamodb:ConditionCheckItem", "dynamodb:TransactWriteItems"]
UNITS_ARN = '${var.dynamodb_table_arns["units"]}'
READ_ACTIONS = {"dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query"}


def _policy_statements() -> list[dict]:
    doc = load_hcl(IAM_MODULE)
    for entry in doc.get("data", []):
        bodies = entry.get("aws_iam_policy_document")
        if isinstance(bodies, dict) and POLICY_NAME in bodies:
            return [block(statement) for statement in bodies[POLICY_NAME]["statement"]]
    raise AssertionError(f"data.aws_iam_policy_document.{POLICY_NAME} is not declared")


def _table_keys(statement: dict) -> set[str]:
    return set(re.findall(r'dynamodb_table_arns\["([a-z_]+)"\]', str(statement["resources"]).replace("\\", "")))


def test_units_transaction_grant_exists_with_exact_actions_and_scope():
    txn_statements = [
        statement
        for statement in _policy_statements()
        if "units" in _table_keys(statement)
        and set(statement["actions"]) & set(UNITS_TXN_ACTIONS)
    ]
    assert len(txn_statements) == 1, (
        "expected exactly one statement granting transaction actions on the units table, "
        f"got {len(txn_statements)}"
    )
    (statement,) = txn_statements
    assert list(statement["actions"]) == UNITS_TXN_ACTIONS
    assert statement["effect"] == "Allow"
    resources = statement["resources"]
    resources = resources if isinstance(resources, list) else [resources]
    assert [str(resource).strip('"') for resource in resources] == [UNITS_ARN]
    assert "/index/" not in str(resources), "transactions never target GSIs: grant the units base table only"


def test_units_readonly_statement_does_not_carry_transaction_actions():
    for statement in _policy_statements():
        if "units" not in _table_keys(statement):
            continue
        if set(statement["actions"]) & set(UNITS_TXN_ACTIONS):
            continue
        assert set(statement["actions"]) <= READ_ACTIONS, (
            "a non-transaction statement touching units must stay read-only"
        )
