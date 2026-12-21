import re
from decimal import Decimal
from typing import Any, Dict, List, Set, Tuple

import botocore.client
import pytest

from src.handlers.campaign_operations import delete_campaign_orders
from src.handlers.campaign_reporting import get_unit_report
from src.utils import unit_campaign_models
from src.utils.ids import build_unit_campaign_key as _build_unit_campaign_key
from tests.unit.test_edge_security import TF_APP, block, load_hcl

IAM_MODULE = TF_APP / "modules" / "iam" / "main.tf"

PROFILE_TABLE = "kernelworx-profiles-v2-ue1-dev"
CAMPAIGNS_TABLE = "kernelworx-campaigns-v2-ue1-dev"
ORDERS_TABLE = "kernelworx-orders-v2-ue1-dev"
ORDER_FULFILLMENTS_TABLE = "kernelworx-order-fulfillments-ue1-dev"
SHARES_TABLE = "kernelworx-shares-ue1-dev"
UNIT_CAMPAIGNS_TABLE = "kernelworx-unit-campaigns-ue1-dev"
INVENTORY_TABLE = "kernelworx-inventory-ue1-dev"
SHOW_AND_SELLS_TABLE = "kernelworx-show-and-sells-ue1-dev"

_TABLE_KEY_TO_NAME = {
    "profiles": PROFILE_TABLE,
    "campaigns": CAMPAIGNS_TABLE,
    "orders": ORDERS_TABLE,
    "order_fulfillments": ORDER_FULFILLMENTS_TABLE,
    "shares": SHARES_TABLE,
    "unit_campaigns": UNIT_CAMPAIGNS_TABLE,
    "inventory": INVENTORY_TABLE,
    "show_and_sells": SHOW_AND_SELLS_TABLE,
}

_TRANSACT_ITEM_ACTIONS = {
    "Put": "PutItem",
    "Update": "UpdateItem",
    "Delete": "DeleteItem",
    "ConditionCheck": "ConditionCheckItem",
}

_ARN_KEYS = re.compile(r'dynamodb_table_arns\["([a-z_]+)"\]')
_ACTION_NAMES = re.compile(r'"dynamodb:([A-Za-z]+)"')


def _campaign_role_grants() -> Dict[str, Set[str]]:
    """Parse data.aws_iam_policy_document.lambda_campaign_dynamodb grants from HCL."""
    doc = load_hcl(IAM_MODULE)
    campaign_keys: List[str] = []
    for local_block in doc.get("locals", []):
        body = block(local_block)
        if "campaign_table_keys" in body:
            campaign_keys = [str(k).strip('"') for k in body["campaign_table_keys"]]
            break
    assert campaign_keys, "local.campaign_table_keys not found in IAM module"

    statements: List[Dict[str, Any]] = []
    for entry in doc.get("data", []):
        bodies = entry.get("aws_iam_policy_document")
        if isinstance(bodies, dict) and "lambda_campaign_dynamodb" in bodies:
            statements = [block(s) for s in bodies["lambda_campaign_dynamodb"]["statement"]]
            break
    assert statements, "data.aws_iam_policy_document.lambda_campaign_dynamodb not found"

    grants: Dict[str, Set[str]] = {}
    for statement in statements:
        raw_actions = statement.get("actions")
        if isinstance(raw_actions, list):
            actions = {str(a).split(":")[-1] for a in raw_actions}
        else:
            actions = set(_ACTION_NAMES.findall(str(raw_actions).replace("\\", "")))
        resources_text = str(statement.get("resources", "")).replace("\\", "")
        keys = set(_ARN_KEYS.findall(resources_text))
        if "campaign_table_arns" in resources_text:
            keys.update(campaign_keys)
        for key in keys:
            table_name = _TABLE_KEY_TO_NAME[key]
            grants.setdefault(table_name, set()).update(actions)
    return grants


DOMAIN_TABLES = set(_TABLE_KEY_TO_NAME.values())

ALLOWED_ACTIONS = {
    "GetItem",
    "Query",
    "BatchGetItem",
    "DeleteItem",
    "UpdateItem",
    "ConditionCheckItem",
    "TransactWriteItems",
}


@pytest.fixture(autouse=True)
def unit_domain_tables(unit_campaigns_table: Any, inventory_table: Any, show_and_sells_table: Any) -> None:
    """Provision the Unit-domain tables for the §7.2 deleteCampaign preflight."""


OWNER_SUB = "owner-sub-001"
FRIEND_SUB = "friend-sub-002"
PROFILE_ID = "PROFILE#profile-123"
CAMPAIGN_ID = "CAMPAIGN#campaign-123"


class DynamoDbCallRecorder:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: List[Tuple[str, str]] = []
        self._monkeypatch = monkeypatch

    def attach(self) -> None:
        original = botocore.client.BaseClient._make_api_call
        calls = self.calls

        def recording_call(self: Any, operation_name: str, params: Any) -> Any:
            if self.meta.service_model.service_name == "dynamodb":
                tables: List[str] = []
                if isinstance(params, dict):
                    if isinstance(params.get("TableName"), str):
                        tables.append(params["TableName"])
                    if isinstance(params.get("RequestItems"), dict):
                        tables.extend(params["RequestItems"].keys())
                    if isinstance(params.get("TransactItems"), list):
                        for transact_item in params["TransactItems"]:
                            if isinstance(transact_item, dict):
                                for action_kind, action_body in transact_item.items():
                                    if isinstance(action_body, dict) and isinstance(action_body.get("TableName"), str):
                                        target = action_body["TableName"]
                                        tables.append(target)
                                        if action_kind in _TRANSACT_ITEM_ACTIONS:
                                            calls.append((_TRANSACT_ITEM_ACTIONS[action_kind], target))
                for table in tables:
                    calls.append((operation_name, table))
            return original(self, operation_name, params)

        self._monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", recording_call)


@pytest.fixture
def dynamodb_calls(monkeypatch: pytest.MonkeyPatch) -> DynamoDbCallRecorder:
    return DynamoDbCallRecorder(monkeypatch)


def assert_within_campaign_role_scope(calls: List[Tuple[str, str]]) -> None:
    assert calls, "expected the handler to issue DynamoDB calls"
    operations = {op for op, _ in calls}
    tables = {table for _, table in calls}
    assert operations <= ALLOWED_ACTIONS, f"unexpected DynamoDB actions: {operations - ALLOWED_ACTIONS}"
    assert tables <= DOMAIN_TABLES, f"handler touched tables outside the campaign role scope: {tables - DOMAIN_TABLES}"
    transact_tables = {table for op, table in calls if op == "TransactWriteItems"}
    assert transact_tables <= {ORDERS_TABLE, ORDER_FULFILLMENTS_TABLE, UNIT_CAMPAIGNS_TABLE, CAMPAIGNS_TABLE}, (
        f"TransactWriteItems outside orders/order-fulfillments/unit_campaigns/campaigns: {transact_tables}"
    )
    delete_item_tables = {table for op, table in calls if op == "DeleteItem"}
    assert delete_item_tables <= {ORDERS_TABLE, ORDER_FULFILLMENTS_TABLE, UNIT_CAMPAIGNS_TABLE}, (
        f"DeleteItem outside orders/order-fulfillments/unit_campaigns: {delete_item_tables}"
    )
    grants = _campaign_role_grants()
    missing = sorted({(op, table) for op, table in calls if op not in grants.get(table, set())})
    assert not missing, "lambda_campaign_dynamodb does not grant these DynamoDB (action, table) pairs: " + ", ".join(
        f"dynamodb:{op} on {table}" for op, table in missing
    )


def seed_campaign_with_orders(
    profiles_table: Any, campaigns_table: Any, orders_table: Any, order_count: int = 3
) -> None:
    profiles_table.put_item(
        Item={
            "ownerAccountId": f"ACCOUNT#{OWNER_SUB}",
            "profileId": PROFILE_ID,
            "profileName": "Test Profile",
            "sellerName": "Test Seller",
        }
    )
    campaigns_table.put_item(
        Item={
            "profileId": PROFILE_ID,
            "campaignId": CAMPAIGN_ID,
            "campaignName": "Fall",
            "campaignYear": 2024,
            "catalogId": "CATALOG#catalog-123",
            "unitCampaignKey": _build_unit_campaign_key("Pack", 158, "Springfield", "IL", "Fall", 2024),
        }
    )
    for i in range(order_count):
        orders_table.put_item(
            Item={
                "campaignId": CAMPAIGN_ID,
                "orderId": f"ORDER#{i}",
                "customerName": f"Customer {i}",
                "orderDate": "2024-10-01T00:00:00Z",
                "totalAmount": Decimal("10.0"),
            }
        )


def grant_share(shares_table: Any, caller_sub: str, permissions: List[str]) -> None:
    shares_table.put_item(
        Item={
            "profileId": PROFILE_ID,
            "targetAccountId": f"ACCOUNT#{caller_sub}",
            "ownerAccountId": f"ACCOUNT#{OWNER_SUB}",
            "permissions": permissions,
            "createdAt": "2024-01-01T00:00:00Z",
        }
    )


class TestDeleteCampaignOrdersScope:
    def test_owner_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        lambda_context: Any,
        dynamodb_calls: DynamoDbCallRecorder,
    ) -> None:
        seed_campaign_with_orders(profiles_table, campaigns_table, orders_table)
        order_fulfillments_table.put_item(
            Item={
                "pk": "ORDER#1",
                "sk": "FULFILLMENT#2024-10-02T00:00:00+00:00#ful-1",
                "entityType": "OrderFulfillment",
                "orderId": "ORDER#1",
                "campaignId": CAMPAIGN_ID,
                "fulfillmentId": "ful-1",
                "quantity": 2,
                "createdAt": "2024-10-02T00:00:00+00:00",
            }
        )
        dynamodb_calls.attach()

        result = delete_campaign_orders(
            {"arguments": {"campaignId": CAMPAIGN_ID}, "identity": {"sub": OWNER_SUB}}, lambda_context
        )

        assert result["deletedCount"] == 3 and result["claimToken"]
        assert ("TransactWriteItems", ORDERS_TABLE) in dynamodb_calls.calls
        assert ("TransactWriteItems", ORDER_FULFILLMENTS_TABLE) in dynamodb_calls.calls
        assert ("DeleteItem", ORDERS_TABLE) in dynamodb_calls.calls
        assert_within_campaign_role_scope(dynamodb_calls.calls)

        assert order_fulfillments_table.scan()["Items"] == [], "the campaign delete orphaned fulfillment history"
        calls = dynamodb_calls.calls
        sweep = next(
            (i for i, (op, table) in enumerate(calls) if table == ORDER_FULFILLMENTS_TABLE and op == "Query"),
            -1,
        )
        tx_delete = next(
            (i for i, (op, table) in enumerate(calls) if table == ORDERS_TABLE and op == "TransactWriteItems"), -1
        )
        assert sweep >= 0, "the campaign delete never read the fulfillment history it was about to orphan"
        assert sweep < tx_delete, "the campaign deleted its Order before reading its fulfillment history"

    def test_inert_membership_cleanup_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
        dynamodb_calls: DynamoDbCallRecorder,
    ) -> None:
        seed_campaign_with_orders(profiles_table, campaigns_table, orders_table, order_count=1)
        unit_campaigns_table.put_item(
            Item=unit_campaign_models.build_membership_item(
                unit_campaign_id="uc-scope",
                unit_id="unit-1",
                campaign_id=CAMPAIGN_ID,
                profile_id=PROFILE_ID,
                joined_by_account_id="ACCOUNT#admin-1",
                now_iso="2026-10-01T12:00:00+00:00",
                status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED,
            )
        )
        unit_campaigns_table.put_item(
            Item=unit_campaign_models.build_membership_guard_item(
                campaign_id=CAMPAIGN_ID,
                profile_id=PROFILE_ID,
                active_unit_campaign_id=None,
                membership_version=1,
                now_iso="2026-10-01T12:00:00+00:00",
            )
        )
        dynamodb_calls.attach()

        result = delete_campaign_orders(
            {"arguments": {"campaignId": CAMPAIGN_ID}, "identity": {"sub": OWNER_SUB}}, lambda_context
        )

        assert result["deletedCount"] == 1 and result["claimToken"]
        assert ("TransactWriteItems", UNIT_CAMPAIGNS_TABLE) in dynamodb_calls.calls
        assert_within_campaign_role_scope(dynamodb_calls.calls)
        assert (
            unit_campaigns_table.get_item(Key=unit_campaign_models.membership_key("uc-scope", PROFILE_ID)).get("Item")
            is None
        )

    def test_shared_writer_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        shares_table: Any,
        lambda_context: Any,
        dynamodb_calls: DynamoDbCallRecorder,
    ) -> None:
        seed_campaign_with_orders(profiles_table, campaigns_table, orders_table)
        grant_share(shares_table, FRIEND_SUB, ["WRITE"])
        dynamodb_calls.attach()

        result = delete_campaign_orders(
            {"arguments": {"campaignId": CAMPAIGN_ID}, "identity": {"sub": FRIEND_SUB}}, lambda_context
        )

        assert result["deletedCount"] == 3 and result["claimToken"]
        assert ("GetItem", SHARES_TABLE) in dynamodb_calls.calls
        assert_within_campaign_role_scope(dynamodb_calls.calls)
        assert order_fulfillments_table.scan()["Items"] == []


class TestGetUnitReportScope:
    @staticmethod
    def _event(caller_sub: str) -> Dict[str, Any]:
        return {
            "arguments": {
                "unitType": "Pack",
                "unitNumber": 158,
                "city": "Springfield",
                "state": "IL",
                "campaignName": "Fall",
                "campaignYear": 2024,
                "catalogId": "CATALOG#catalog-123",
            },
            "identity": {"sub": caller_sub},
        }

    def test_owner_report(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        lambda_context: Any,
        dynamodb_calls: DynamoDbCallRecorder,
    ) -> None:
        seed_campaign_with_orders(profiles_table, campaigns_table, orders_table)
        dynamodb_calls.attach()

        result = get_unit_report(self._event(OWNER_SUB), lambda_context)

        assert result["totalOrders"] == 3
        assert len(result["sellers"]) == 1
        assert all(op != "BatchWriteItem" for op, _ in dynamodb_calls.calls)
        assert_within_campaign_role_scope(dynamodb_calls.calls)

    def test_shared_reader_report(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        shares_table: Any,
        lambda_context: Any,
        dynamodb_calls: DynamoDbCallRecorder,
    ) -> None:
        seed_campaign_with_orders(profiles_table, campaigns_table, orders_table)
        grant_share(shares_table, FRIEND_SUB, ["READ"])
        dynamodb_calls.attach()

        result = get_unit_report(self._event(FRIEND_SUB), lambda_context)

        assert result["totalOrders"] == 3
        assert_within_campaign_role_scope(dynamodb_calls.calls)
