from decimal import Decimal
from typing import Any, Dict, List, Tuple

import botocore.client
import pytest

from src.handlers.campaign_operations import delete_campaign_orders
from src.handlers.campaign_reporting import get_unit_report
from src.utils import unit_campaign_models
from src.utils.ids import build_unit_campaign_key as _build_unit_campaign_key

PROFILE_TABLE = "kernelworx-profiles-v2-ue1-dev"
CAMPAIGNS_TABLE = "kernelworx-campaigns-v2-ue1-dev"
ORDERS_TABLE = "kernelworx-orders-v2-ue1-dev"
ORDER_FULFILLMENTS_TABLE = "kernelworx-order-fulfillments-ue1-dev"
SHARES_TABLE = "kernelworx-shares-ue1-dev"
UNIT_CAMPAIGNS_TABLE = "kernelworx-unit-campaigns-ue1-dev"
INVENTORY_TABLE = "kernelworx-inventory-ue1-dev"
SHOW_AND_SELLS_TABLE = "kernelworx-show-and-sells-ue1-dev"

DOMAIN_TABLES = {
    PROFILE_TABLE,
    CAMPAIGNS_TABLE,
    ORDERS_TABLE,
    SHARES_TABLE,
    ORDER_FULFILLMENTS_TABLE,
    UNIT_CAMPAIGNS_TABLE,
    INVENTORY_TABLE,
    SHOW_AND_SELLS_TABLE,
}

ALLOWED_ACTIONS = {"GetItem", "Query", "BatchGetItem", "DeleteItem", "TransactWriteItems"}


@pytest.fixture(autouse=True)
def unit_domain_tables(
    unit_campaigns_table: Any, inventory_table: Any, show_and_sells_table: Any
) -> None:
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
                    for item in params.get("TransactItems", []) or []:
                        if isinstance(item, dict):
                            for op in ("Put", "Delete", "Update", "ConditionCheck"):
                                if isinstance(item.get(op), dict) and isinstance(item[op].get("TableName"), str):
                                    tables.append(item[op]["TableName"])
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
    assert transact_tables <= {ORDERS_TABLE, ORDER_FULFILLMENTS_TABLE}, (
        f"TransactWriteItems outside orders/order-fulfillments tables: {transact_tables}"
    )
    delete_item_tables = {table for op, table in calls if op == "DeleteItem"}
    assert delete_item_tables <= {ORDERS_TABLE}, (
        f"DeleteItem outside the orders table (the fulfillmentVersion-pinned parent delete): {delete_item_tables}"
    )
    transact_tables = {table for op, table in calls if op == "TransactWriteItems"}
    assert transact_tables <= {UNIT_CAMPAIGNS_TABLE}, (
        f"TransactWriteItems outside unit_campaigns (the §7.2 inert membership/guard cleanup): {transact_tables}"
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

        assert result == {"deletedCount": 3}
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

        assert result == {"deletedCount": 1}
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

        assert result == {"deletedCount": 3}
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
