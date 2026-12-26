import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import boto3
import pytest
from botocore.exceptions import ClientError

from src.handlers import delete_profile_cascade
from src.handlers.delete_profile_cascade import (
    _get_profile_owner_id,
    lambda_handler,
)
from src.utils.dynamodb import clear_all_overrides
from src.utils.errors import AppError, ErrorCode
from tests.unit.fixtures import accept_batch_deletes


@pytest.fixture(autouse=True)
def reset_tables() -> None:
    clear_all_overrides()


@pytest.fixture(autouse=True)
def no_unit_dependencies() -> Any:
    """Keep legacy cascade tests off the optional inventory and Show & Sell tables."""
    with (
        patch("src.utils.unit_deletion._campaign_has_credit", return_value=False),
        patch("src.utils.unit_deletion._assert_no_active_commitments"),
        patch("src.utils.unit_deletion._discover_custody_campaigns", return_value=set()),
    ):
        yield


@pytest.fixture(autouse=True)
def exports_bucket(dynamodb_table: Any) -> None:
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=os.environ["EXPORTS_BUCKET"])


def _create_profile(profiles_table: Any, owner_account_id: str, profile_id: str) -> Dict[str, Any]:
    profile = {
        "ownerAccountId": f"ACCOUNT#{owner_account_id}",
        "profileId": profile_id,
        "sellerName": "Test Scout",
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "updatedAt": datetime.now(timezone.utc).isoformat(),
    }
    profiles_table.put_item(Item=profile)
    return profile


def _create_share(shares_table: Any, profile_id: str, target_account_id: str) -> None:
    shares_table.put_item(
        Item={
            "profileId": profile_id,
            "targetAccountId": f"ACCOUNT#{target_account_id}",
            "permissions": ["READ"],
            "createdAt": datetime.now(timezone.utc).isoformat(),
        }
    )


def _create_invite(invites_table: Any, invite_code: str, profile_id: str) -> None:
    invites_table.put_item(
        Item={
            "inviteCode": invite_code,
            "profileId": profile_id,
            "permissions": ["READ"],
            "expiresAt": datetime.now(timezone.utc).isoformat(),
            "createdAt": datetime.now(timezone.utc).isoformat(),
            "createdByAccountId": "ACCOUNT#owner",
        }
    )


def _create_campaign(campaigns_table: Any, profile_id: str, campaign_id: str) -> None:
    campaigns_table.put_item(
        Item={
            "profileId": profile_id,
            "campaignId": campaign_id,
            "campaignName": "Test Campaign",
            "campaignYear": 2025,
            "catalogId": "CATALOG#default",
            "createdAt": datetime.now(timezone.utc).isoformat(),
        }
    )


def _create_order(orders_table: Any, profile_id: str, campaign_id: str, order_id: str) -> None:
    orders_table.put_item(
        Item={
            "orderId": order_id,
            "campaignId": campaign_id,
            "profileId": profile_id,
            "customerName": "Customer",
            "paymentMethod": "CASH",
            "lineItems": [],
            "totalAmount": Decimal("0.0"),
            "createdAt": datetime.now(timezone.utc).isoformat(),
        }
    )


class TestDeleteProfileCascade:
    def test_missing_profile_id_returns_error_payload(self) -> None:
        event = {"arguments": {}, "identity": {"sub": "owner-123"}}
        result = lambda_handler(event, None)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT
        assert result["message"] == "profileId is required"

    def test_profile_not_found_returns_error_payload(self, profiles_table: Any) -> None:
        event = {
            "arguments": {"profileId": "PROFILE#nonexistent"},
            "identity": {"sub": "owner-123"},
        }
        result = lambda_handler(event, None)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND

    def test_get_profile_owner_id_not_found(self, profiles_table: Any) -> None:
        with patch("src.handlers.delete_profile_cascade.time.sleep"):
            with pytest.raises(AppError) as exc_info:
                _get_profile_owner_id("PROFILE#nonexistent", "ACCOUNT#owner-123")
        assert exc_info.value.error_code == "NOT_FOUND"

    def test_get_profile_owner_id_uses_strongly_consistent_base_table_read(self) -> None:
        with patch("src.handlers.delete_profile_cascade.tables.profiles.get_item") as mock_get_item:
            mock_get_item.return_value = {"Item": {"ownerAccountId": "ACCOUNT#owner-123"}}
            owner_id = _get_profile_owner_id("PROFILE#test", "ACCOUNT#owner-123")

        assert owner_id == "ACCOUNT#owner-123"
        mock_get_item.assert_called_once_with(
            Key={"ownerAccountId": "ACCOUNT#owner-123", "profileId": "PROFILE#test"},
            ConsistentRead=True,
        )

    def test_get_profile_owner_id_succeeds_after_initial_miss(self) -> None:
        with patch("src.handlers.delete_profile_cascade.tables.profiles.get_item") as mock_get_item:
            mock_get_item.side_effect = [
                {},
                {"Item": {"ownerAccountId": "ACCOUNT#owner-123"}},
            ]
            with patch("src.handlers.delete_profile_cascade.time.sleep") as mock_sleep:
                owner_id = _get_profile_owner_id("PROFILE#test", "ACCOUNT#owner-123")

        assert owner_id == "ACCOUNT#owner-123"
        assert mock_get_item.call_count == 2
        mock_sleep.assert_called_once()

    def test_get_profile_owner_id_raises_after_exhausting_retries(self) -> None:
        with patch("src.handlers.delete_profile_cascade.tables.profiles.get_item") as mock_get_item:
            mock_get_item.return_value = {}
            with patch("src.handlers.delete_profile_cascade.time.sleep") as mock_sleep:
                with pytest.raises(AppError) as exc_info:
                    _get_profile_owner_id("PROFILE#test", "ACCOUNT#owner-123")

        assert exc_info.value.error_code == "NOT_FOUND"
        assert mock_get_item.call_count == 3
        assert mock_sleep.call_count == 2

    def test_delete_proceeds_when_first_ownership_read_misses_then_succeeds(self) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#consistent-read"

        with patch("src.handlers.delete_profile_cascade.tables") as mock_tables:
            mock_tables.profiles.get_item.side_effect = [
                {},
                {"Item": {"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id}},
            ]
            mock_tables.profiles.delete_item.return_value = {}
            mock_tables.shares.query.return_value = {"Items": []}
            mock_tables.invites.query.return_value = {"Items": []}
            mock_tables.campaigns.query.return_value = {"Items": []}
            mock_tables.orders.query.return_value = {"Items": []}

            event = {
                "arguments": {"profileId": profile_id},
                "identity": {"sub": owner_id},
            }
            with patch("src.handlers.delete_profile_cascade.time.sleep"):
                result = lambda_handler(event, None)

        assert result is True
        assert mock_tables.profiles.get_item.call_count == 2
        mock_tables.profiles.delete_item.assert_called_once_with(
            Key={"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id}
        )

    def test_unauthorized_call_raises_not_found(self, profiles_table: Any) -> None:
        _create_profile(profiles_table, "owner-123", "PROFILE#test")
        event = {
            "arguments": {"profileId": "PROFILE#test"},
            "identity": {"sub": "other-user"},
        }
        with patch("src.handlers.delete_profile_cascade.time.sleep"):
            result = lambda_handler(event, None)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND

    def test_delete_empty_profile(self, profiles_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#empty"
        _create_profile(profiles_table, owner_id, profile_id)

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        response = profiles_table.get_item(Key={"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id})
        assert "Item" not in response

    def test_delete_profile_with_shares(self, profiles_table: Any, shares_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#with-shares"
        _create_profile(profiles_table, owner_id, profile_id)
        _create_share(shares_table, profile_id, "user-1")
        _create_share(shares_table, profile_id, "user-2")

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        response = shares_table.query(
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(response.get("Items", [])) == 0

    def test_delete_profile_with_invites(self, profiles_table: Any, invites_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#with-invites"
        _create_profile(profiles_table, owner_id, profile_id)
        _create_invite(invites_table, "INVITE1", profile_id)
        _create_invite(invites_table, "INVITE2", profile_id)

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        response = invites_table.query(
            IndexName="profileId-index",
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(response.get("Items", [])) == 0

    def test_delete_profile_with_campaigns(self, profiles_table: Any, campaigns_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#with-campaigns"
        _create_profile(profiles_table, owner_id, profile_id)
        _create_campaign(campaigns_table, profile_id, "CAMPAIGN#1")
        _create_campaign(campaigns_table, profile_id, "CAMPAIGN#2")

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        response = campaigns_table.query(
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(response.get("Items", [])) == 0

    def test_delete_profile_with_orders(
        self, profiles_table: Any, campaigns_table: Any, orders_table: Any, order_fulfillments_table: Any
    ) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#with-orders"
        campaign_id = "CAMPAIGN#1"
        _create_profile(profiles_table, owner_id, profile_id)
        _create_campaign(campaigns_table, profile_id, campaign_id)
        _create_order(orders_table, profile_id, campaign_id, "ORDER#1")
        _create_order(orders_table, profile_id, campaign_id, "ORDER#2")

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        orders_response = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(orders_response.get("Items", [])) == 0

        campaigns_response = campaigns_table.query(
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(campaigns_response.get("Items", [])) == 0

    def test_a_fulfillment_landing_mid_cascade_leaves_the_order_and_profile_for_the_retry(
        self, profiles_table: Any, campaigns_table: Any, orders_table: Any, order_fulfillments_table: Any
    ) -> None:
        from src.handlers.campaign_operations import _query_order_fulfillment_keys_bounded

        owner_id = "owner-race"
        profile_id = "PROFILE#race"
        campaign_id = "CAMPAIGN#race"
        order_key = {"campaignId": campaign_id, "orderId": "ORDER#1"}
        _create_profile(profiles_table, owner_id, profile_id)
        _create_campaign(campaigns_table, profile_id, campaign_id)
        _create_order(orders_table, profile_id, campaign_id, "ORDER#1")
        orders_table.update_item(
            Key=order_key,
            UpdateExpression="SET fulfillmentVersion = :v",
            ExpressionAttributeValues={":v": 1},
        )

        real_query = _query_order_fulfillment_keys_bounded
        injections = {"count": 0}

        def query_then_fulfill(order_id: str) -> List[Dict[str, str]]:
            keys = real_query(order_id)
            if injections["count"] == 0:
                injections["count"] = 1
                order_fulfillments_table.put_item(
                    Item={
                        "pk": "ORDER#1",
                        "sk": "FULFILLMENT#2024-10-02T00:00:00+00:00#late",
                        "entityType": "OrderFulfillment",
                        "orderId": "ORDER#1",
                        "campaignId": campaign_id,
                        "fulfillmentId": "late",
                        "quantity": 1,
                        "createdAt": "2024-10-02T00:00:00+00:00",
                    }
                )
                orders_table.update_item(
                    Key=order_key,
                    UpdateExpression="SET fulfillmentVersion = :v",
                    ExpressionAttributeValues={":v": 2},
                )
            return keys

        event = {"arguments": {"profileId": profile_id}, "identity": {"sub": owner_id}}
        with patch(
            "src.handlers.campaign_operations._query_order_fulfillment_keys_bounded",
            side_effect=query_then_fulfill,
        ):
            first = lambda_handler(event, None)

        assert isinstance(first, dict) and first.get("__isError") is True, f"expected a CONFLICT payload: {first!r}"
        assert first["errorCode"] == ErrorCode.CONFLICT
        assert orders_table.get_item(Key=order_key).get("Item") is not None
        assert (
            campaigns_table.get_item(Key={"profileId": profile_id, "campaignId": campaign_id}).get("Item") is not None
        )
        assert (
            profiles_table.get_item(Key={"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id}).get("Item")
            is not None
        )
        assert len(order_fulfillments_table.scan()["Items"]) == 1

        second = lambda_handler(event, None)

        assert isinstance(second, dict) and second.get("__isError") is True, f"expected a CONFLICT payload: {second!r}"
        assert second["errorCode"] == ErrorCode.CONFLICT
        assert orders_table.get_item(Key=order_key).get("Item") is not None
        assert (
            campaigns_table.get_item(Key={"profileId": profile_id, "campaignId": campaign_id}).get("Item") is not None
        )
        assert (
            profiles_table.get_item(Key={"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id}).get("Item")
            is not None
        )
        assert len(order_fulfillments_table.scan()["Items"]) == 1

    def test_an_order_a_concurrent_path_removed_first_is_not_counted_and_does_not_abort(
        self, profiles_table: Any, campaigns_table: Any, orders_table: Any, order_fulfillments_table: Any
    ) -> None:
        from src.handlers.campaign_operations import delete_order_and_fulfillments as delete_order_and_history

        owner_id = "owner-concurrent"
        profile_id = "PROFILE#concurrent"
        campaign_id = "CAMPAIGN#concurrent"
        _create_profile(profiles_table, owner_id, profile_id)
        _create_campaign(campaigns_table, profile_id, campaign_id)
        _create_order(orders_table, profile_id, campaign_id, "ORDER#1")
        _create_order(orders_table, profile_id, campaign_id, "ORDER#2")
        for order_id in ("ORDER#1", "ORDER#2"):
            orders_table.update_item(
                Key={"campaignId": campaign_id, "orderId": order_id},
                UpdateExpression="SET fulfillmentVersion = :v",
                ExpressionAttributeValues={":v": 1},
            )

        wins = {"count": 0}

        def delete_one_order_first(
            campaign_id_arg: str, order_id: str, *, order: Any = None, logger: Any = None
        ) -> Any:
            if wins["count"] == 0 and order_id == "ORDER#1":
                wins["count"] = 1
                delete_order_and_history(campaign_id_arg, "ORDER#2", logger=logger)
            return delete_order_and_history(campaign_id_arg, order_id, order=order, logger=logger)

        event = {"arguments": {"profileId": profile_id}, "identity": {"sub": owner_id}}
        with patch(
            "src.handlers.campaign_operations.delete_order_and_fulfillments",
            side_effect=delete_one_order_first,
        ):
            assert lambda_handler(event, None) is True

        assert orders_table.scan()["Items"] == []
        assert order_fulfillments_table.scan()["Items"] == [], "the concurrent delete orphaned the history it owned"

    def test_delete_profile_with_all_related_data(
        self,
        profiles_table: Any,
        shares_table: Any,
        invites_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
    ) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#full"
        campaign_id = "CAMPAIGN#1"
        _create_profile(profiles_table, owner_id, profile_id)
        _create_share(shares_table, profile_id, "user-1")
        _create_invite(invites_table, "INVITE1", profile_id)
        _create_campaign(campaigns_table, profile_id, campaign_id)
        _create_order(orders_table, profile_id, campaign_id, "ORDER#1")

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        assert "Item" not in profiles_table.get_item(
            Key={"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id}
        )
        shares_response = shares_table.query(
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(shares_response.get("Items", [])) == 0
        invites_response = invites_table.query(
            IndexName="profileId-index",
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(invites_response.get("Items", [])) == 0
        campaigns_response = campaigns_table.query(
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(campaigns_response.get("Items", [])) == 0
        orders_response = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(orders_response.get("Items", [])) == 0

    def test_delete_large_number_of_items(self, profiles_table: Any, shares_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#many-shares"
        _create_profile(profiles_table, owner_id, profile_id)

        for i in range(30):
            _create_share(shares_table, profile_id, f"user-{i}")

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        response = shares_table.query(
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(response.get("Items", [])) == 0

    def test_delete_with_many_orders(
        self, profiles_table: Any, campaigns_table: Any, orders_table: Any, order_fulfillments_table: Any
    ) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#many-orders"
        campaign_id = "CAMPAIGN#1"
        _create_profile(profiles_table, owner_id, profile_id)
        _create_campaign(campaigns_table, profile_id, campaign_id)

        for i in range(30):
            _create_order(orders_table, profile_id, campaign_id, f"ORDER#{i}")

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        orders_response = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(orders_response.get("Items", [])) == 0

    def test_delete_500_unfulfilled_non_unit_orders_uses_batch_delete(
        self, profiles_table: Any, campaigns_table: Any, orders_table: Any, order_fulfillments_table: Any
    ) -> None:
        owner_id = "owner-bulk"
        profile_id = "PROFILE#bulk-500"
        campaign_id = "CAMPAIGN#bulk-500"
        _create_profile(profiles_table, owner_id, profile_id)
        _create_campaign(campaigns_table, profile_id, campaign_id)
        with orders_table.batch_writer() as writer:
            for i in range(500):
                writer.put_item(
                    Item={
                        "campaignId": campaign_id,
                        "orderId": f"ORDER#{i:04d}",
                        "profileId": profile_id,
                        "customerName": f"Customer {i}",
                        "totalAmount": Decimal("10.0"),
                    }
                )

        import botocore.client

        original_make_api_call = botocore.client.BaseClient._make_api_call
        ops: List[tuple[str, str]] = []

        def record_api_call(client_self: Any, operation_name: str, params: Any) -> Any:
            if client_self.meta.service_model.service_name == "dynamodb" and isinstance(params, dict):
                if isinstance(params.get("TableName"), str):
                    ops.append((operation_name, params["TableName"]))
                if isinstance(params.get("RequestItems"), dict):
                    for tbl in params["RequestItems"]:
                        ops.append((operation_name, tbl))
            return original_make_api_call(client_self, operation_name, params)

        with patch.object(botocore.client.BaseClient, "_make_api_call", record_api_call):
            result = lambda_handler(
                {"arguments": {"profileId": profile_id}, "identity": {"sub": owner_id}},
                None,
            )

        assert result is True
        assert ops.count(("BatchWriteItem", orders_table.name)) == 20
        assert ("GetItem", orders_table.name) not in ops
        assert ("DeleteItem", orders_table.name) not in ops
        assert ("Query", order_fulfillments_table.name) not in ops
        assert orders_table.scan()["Items"] == []

    def test_delete_accepts_unprefixed_profile_id(self, profiles_table: Any) -> None:
        owner_id = "owner-123"
        raw_id = "raw-profile-id"
        profile_id = f"PROFILE#{raw_id}"
        _create_profile(profiles_table, owner_id, profile_id)

        event = {
            "arguments": {"profileId": raw_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        response = profiles_table.get_item(Key={"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id})
        assert "Item" not in response

    def test_shared_user_with_write_access_cannot_delete(self, profiles_table: Any, shares_table: Any) -> None:
        owner_id = "owner-123"
        writer_id = "writer-456"
        profile_id = "PROFILE#shared-delete"
        _create_profile(profiles_table, owner_id, profile_id)
        shares_table.put_item(
            Item={
                "profileId": profile_id,
                "targetAccountId": f"ACCOUNT#{writer_id}",
                "permissions": ["WRITE"],
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": writer_id},
        }
        result = lambda_handler(event, None)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND

    def test_unauthenticated_user_cannot_delete(self, profiles_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#unauthenticated-delete"
        _create_profile(profiles_table, owner_id, profile_id)

        event = {
            "arguments": {"profileId": profile_id},
        }
        result = lambda_handler(event, None)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED

    def test_shared_user_with_read_only_cannot_delete(self, profiles_table: Any, shares_table: Any) -> None:
        owner_id = "owner-123"
        reader_id = "reader-789"
        profile_id = "PROFILE#shared-readonly"
        _create_profile(profiles_table, owner_id, profile_id)
        shares_table.put_item(
            Item={
                "profileId": profile_id,
                "targetAccountId": f"ACCOUNT#{reader_id}",
                "permissions": ["READ"],
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": reader_id},
        }
        result = lambda_handler(event, None)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND

    def test_campaign_without_campaign_id_is_skipped(
        self, profiles_table: Any, campaigns_table: Any, orders_table: Any, monkeypatch: Any
    ) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#bad-campaign"
        campaign_id = "CAMPAIGN#1"
        _create_profile(profiles_table, owner_id, profile_id)
        _create_campaign(campaigns_table, profile_id, campaign_id)

        def _mock_query_all_items(
            table: Any,
            query_kwargs: Dict[str, Any],
            max_items: int | None = None,
        ) -> List[Dict[str, Any]]:
            if table.name == delete_profile_cascade.tables.campaigns.name:
                return [
                    {"profileId": profile_id, "campaignName": "Malformed"},
                    {"profileId": profile_id, "campaignId": campaign_id},
                ]
            return []

        monkeypatch.setattr(delete_profile_cascade, "query_all_items", _mock_query_all_items)

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        response = profiles_table.get_item(Key={"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id})
        assert "Item" not in response

    def test_multiple_campaigns_with_orders(
        self, profiles_table: Any, campaigns_table: Any, orders_table: Any, order_fulfillments_table: Any
    ) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#multi-campaign"
        _create_profile(profiles_table, owner_id, profile_id)

        for c in range(3):
            campaign_id = f"CAMPAIGN#{c}"
            _create_campaign(campaigns_table, profile_id, campaign_id)
            for o in range(5):
                _create_order(orders_table, profile_id, campaign_id, f"ORDER#{c}-{o}")

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        for c in range(3):
            campaign_id = f"CAMPAIGN#{c}"
            orders_response = orders_table.query(
                KeyConditionExpression="campaignId = :cid",
                ExpressionAttributeValues={":cid": campaign_id},
            )
            assert len(orders_response.get("Items", [])) == 0

        campaigns_response = campaigns_table.query(
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(campaigns_response.get("Items", [])) == 0

    def test_delete_profile_metadata_failure_raises_error(self, profiles_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#delete-fail"
        _create_profile(profiles_table, owner_id, profile_id)

        with patch("src.handlers.delete_profile_cascade.tables") as mock_tables:
            mock_tables.profiles.get_item.return_value = {
                "Item": {"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id}
            }
            mock_tables.profiles.delete_item.side_effect = Exception("DynamoDB error")
            mock_tables.shares.query.return_value = {"Items": []}
            mock_tables.invites.query.return_value = {"Items": []}
            mock_tables.campaigns.query.return_value = {"Items": []}
            mock_tables.orders.query.return_value = {"Items": []}

            event = {
                "arguments": {"profileId": profile_id},
                "identity": {"sub": owner_id},
            }
            result = lambda_handler(event, None)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR

    def test_delete_orders_with_pagination(self, profiles_table: Any, campaigns_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#paginated-orders"
        campaign_id = "CAMPAIGN#1"
        _create_profile(profiles_table, owner_id, profile_id)
        _create_campaign(campaigns_table, profile_id, campaign_id)

        mock_table = MagicMock()
        mock_table.name = "kernelworx-orders-v2-ue1-dev"
        mock_table.query.side_effect = [
            {
                "Items": [{"campaignId": campaign_id, "orderId": "ORDER#0"}],
                "LastEvaluatedKey": {"campaignId": campaign_id, "orderId": "ORDER#0"},
            },
            {
                "Items": [
                    {"campaignId": campaign_id, "orderId": "ORDER#1"},
                    {"campaignId": campaign_id, "orderId": "ORDER#2"},
                ]
            },
        ]
        with (
            patch("src.handlers.delete_profile_cascade.tables") as mock_tables,
            patch("src.handlers.campaign_operations.tables") as mock_campaign_tables,
            patch("src.utils.dynamodb.get_dynamodb_resource") as mock_dynamo_resource,
        ):
            mock_campaign_tables.order_fulfillments.query.return_value = {"Items": []}
            mock_dynamo_resource.return_value.batch_get_item.return_value = {"Responses": {}}
            mock_tables.profiles.get_item.return_value = {
                "Item": {"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id}
            }
            mock_tables.profiles.delete_item.return_value = {}
            mock_tables.shares.query.return_value = {"Items": []}
            mock_tables.invites.query.return_value = {"Items": []}
            mock_tables.campaigns.query.return_value = {"Items": [{"profileId": profile_id, "campaignId": campaign_id}]}
            mock_campaign_tables.orders = mock_table
            accept_batch_deletes(
                mock_tables.profiles,
                mock_tables.shares,
                mock_tables.invites,
                mock_tables.campaigns,
                mock_campaign_tables.orders,
            )

            mock_campaign_tables.campaigns.get_item.return_value = {}

            event = {
                "arguments": {"profileId": profile_id},
                "identity": {"sub": owner_id},
            }
            result = lambda_handler(event, None)
            assert result is True
            mock_campaign_tables.orders.get_item.assert_not_called()

        assert mock_table.query.call_count == 2
        second_call_kwargs = mock_table.query.call_args_list[1][1]
        assert "ExclusiveStartKey" in second_call_kwargs
        batch_calls = mock_campaign_tables.orders.meta.client.batch_write_item.call_args_list
        assert len(batch_calls) == 1
        requests = next(iter(batch_calls[0].kwargs["RequestItems"].values()))
        assert [req["DeleteRequest"]["Key"]["orderId"] for req in requests] == ["ORDER#0", "ORDER#1", "ORDER#2"]

    def test_batch_write_error_raises_before_deleting_profile(
        self,
        profiles_table: Any,
    ) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#batch-error"
        _create_profile(profiles_table, owner_id, profile_id)

        with patch("src.handlers.delete_profile_cascade.tables") as mock_tables:
            mock_tables.profiles.get_item.return_value = {
                "Item": {"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id}
            }
            mock_tables.profiles.delete_item.return_value = {}
            mock_tables.shares.query.return_value = {
                "Items": [{"profileId": profile_id, "targetAccountId": "ACCOUNT#user-1"}]
            }
            accept_batch_deletes(mock_tables.profiles, mock_tables.shares)
            mock_tables.shares.meta.client.batch_write_item.side_effect = Exception("Batch write failed")
            mock_tables.invites.query.return_value = {"Items": []}
            mock_tables.campaigns.query.return_value = {"Items": []}
            mock_tables.orders.query.return_value = {"Items": []}

            event = {
                "arguments": {"profileId": profile_id},
                "identity": {"sub": owner_id},
            }
            result = lambda_handler(event, None)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR

            mock_tables.profiles.delete_item.assert_not_called()

    def test_batch_write_client_error_returns_error_payload(
        self,
        profiles_table: Any,
    ) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#batch-client-error"
        _create_profile(profiles_table, owner_id, profile_id)

        error_response = {
            "Error": {"Code": "ProvisionedThroughputExceededException", "Message": "Throttled"},
            "ResponseMetadata": {"HTTPStatusCode": 400},
        }

        with patch("src.handlers.delete_profile_cascade.tables") as mock_tables:
            mock_tables.profiles.get_item.return_value = {
                "Item": {"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id}
            }
            mock_tables.profiles.delete_item.return_value = {}
            mock_tables.shares.query.return_value = {
                "Items": [{"profileId": profile_id, "targetAccountId": "ACCOUNT#user-1"}]
            }
            mock_tables.shares.meta.client.batch_write_item.side_effect = ClientError(error_response, "BatchWriteItem")
            mock_tables.invites.query.return_value = {"Items": []}
            mock_tables.campaigns.query.return_value = {"Items": []}
            mock_tables.orders.query.return_value = {"Items": []}

            event = {
                "arguments": {"profileId": profile_id},
                "identity": {"sub": owner_id},
            }
            result = lambda_handler(event, None)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.RESOURCE_BUSY

            mock_tables.profiles.delete_item.assert_not_called()

    def test_batch_write_non_throttling_client_error_returns_internal_error(
        self,
        profiles_table: Any,
    ) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#batch-client-error-internal"
        _create_profile(profiles_table, owner_id, profile_id)

        error_response = {
            "Error": {"Code": "ResourceNotFoundException", "Message": "Table not found"},
            "ResponseMetadata": {"HTTPStatusCode": 400},
        }

        with patch("src.handlers.delete_profile_cascade.tables") as mock_tables:
            mock_tables.profiles.get_item.return_value = {
                "Item": {"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id}
            }
            mock_tables.profiles.delete_item.return_value = {}
            mock_tables.shares.query.return_value = {
                "Items": [{"profileId": profile_id, "targetAccountId": "ACCOUNT#user-1"}]
            }
            mock_tables.shares.meta.client.batch_write_item.side_effect = ClientError(error_response, "BatchWriteItem")
            mock_tables.invites.query.return_value = {"Items": []}
            mock_tables.campaigns.query.return_value = {"Items": []}
            mock_tables.orders.query.return_value = {"Items": []}

            event = {
                "arguments": {"profileId": profile_id},
                "identity": {"sub": owner_id},
            }
            result = lambda_handler(event, None)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR

            mock_tables.profiles.delete_item.assert_not_called()

    def test_empty_shares_table(self, profiles_table: Any, shares_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#empty-shares"
        _create_profile(profiles_table, owner_id, profile_id)

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        response = profiles_table.get_item(Key={"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id})
        assert "Item" not in response

    def test_empty_invites_table(self, profiles_table: Any, invites_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#empty-invites"
        _create_profile(profiles_table, owner_id, profile_id)

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        response = profiles_table.get_item(Key={"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id})
        assert "Item" not in response

    def test_empty_campaigns_table(self, profiles_table: Any, campaigns_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#empty-campaigns"
        _create_profile(profiles_table, owner_id, profile_id)

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        response = profiles_table.get_item(Key={"ownerAccountId": f"ACCOUNT#{owner_id}", "profileId": profile_id})
        assert "Item" not in response

    def test_delete_invites_with_multiple_invites(self, profiles_table: Any, invites_table: Any) -> None:
        owner_id = "owner-123"
        profile_id = "PROFILE#many-invites"
        _create_profile(profiles_table, owner_id, profile_id)

        for i in range(5):
            _create_invite(invites_table, f"INVITE{i}", profile_id)

        event = {
            "arguments": {"profileId": profile_id},
            "identity": {"sub": owner_id},
        }
        result = lambda_handler(event, None)
        assert result is True

        invites_response = invites_table.query(
            IndexName="profileId-index",
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(invites_response.get("Items", [])) == 0

    def test_delete_s3_reports_success(self, monkeypatch: Any) -> None:
        from src.handlers.delete_profile_cascade import _delete_s3_reports

        monkeypatch.setenv("EXPORTS_BUCKET", "test-reports-bucket")
        mock_s3 = MagicMock()
        mock_paginator = MagicMock()
        mock_paginator.paginate.return_value = [
            {
                "Versions": [
                    {"Key": "reports/PROFILE#p1/c1/r1.xlsx", "VersionId": "v1"},
                    {"Key": "reports/PROFILE#p1/c1/r1.xlsx", "VersionId": "v2"},
                    {"Key": "", "VersionId": "v3"},
                    {"Key": "reports/PROFILE#p1/c1/r1.xlsx"},
                ],
                "DeleteMarkers": [
                    {"Key": "reports/PROFILE#p1/c1/r1.xlsx", "VersionId": "dm1"},
                    {"Key": "", "VersionId": "dm2"},
                    {"VersionId": "dm3"},
                ],
            },
            {"Versions": [], "DeleteMarkers": []},
        ]
        mock_s3.get_paginator.return_value = mock_paginator

        with patch("src.handlers.delete_profile_cascade.s3_client", mock_s3):
            count = _delete_s3_reports("PROFILE#p1")
            assert count >= 3
            mock_s3.delete_objects.assert_called()

    def test_delete_s3_reports_no_bucket(self, monkeypatch: Any) -> None:
        from src.handlers.delete_profile_cascade import _delete_s3_reports

        monkeypatch.delenv("EXPORTS_BUCKET", raising=False)
        count = _delete_s3_reports("PROFILE#p1")
        assert count == 0

    def test_delete_s3_reports_error_raises_app_error(self, monkeypatch: Any) -> None:
        from src.handlers.delete_profile_cascade import _delete_s3_reports

        monkeypatch.setenv("EXPORTS_BUCKET", "test-reports-bucket")
        mock_s3 = MagicMock()
        mock_s3.get_paginator.side_effect = Exception("S3 error")

        with patch("src.handlers.delete_profile_cascade.s3_client", mock_s3):
            with pytest.raises(AppError):
                _delete_s3_reports("PROFILE#p1")
            mock_s3.get_paginator.assert_called_once()

    def test_delete_s3_reports_transient_error_then_success(self, monkeypatch: Any) -> None:
        from src.handlers.delete_profile_cascade import _delete_s3_reports

        monkeypatch.setenv("EXPORTS_BUCKET", "test-reports-bucket")
        sleep_mock = MagicMock()
        monkeypatch.setattr("src.handlers.delete_profile_cascade.time.sleep", sleep_mock)
        mock_s3 = MagicMock()
        mock_paginator = MagicMock()
        throttled = ClientError({"Error": {"Code": "Throttling", "Message": "rate limited"}}, "ListObjectVersions")
        mock_paginator.paginate.side_effect = [
            throttled,
            [{"Versions": [{"Key": "reports/p1/c1/r1.xlsx", "VersionId": "v1"}]}],
        ]
        mock_s3.get_paginator.return_value = mock_paginator

        with patch("src.handlers.delete_profile_cascade.s3_client", mock_s3):
            count = _delete_s3_reports("p1")

        assert count == 1
        assert mock_paginator.paginate.call_count == 2
        sleep_mock.assert_called_once()
        mock_s3.delete_objects.assert_called_once()

    def test_delete_s3_reports_transient_error_exhausts_retries(self, monkeypatch: Any) -> None:
        from src.handlers.delete_profile_cascade import _delete_s3_reports

        monkeypatch.setenv("EXPORTS_BUCKET", "test-reports-bucket")
        sleep_mock = MagicMock()
        monkeypatch.setattr("src.handlers.delete_profile_cascade.time.sleep", sleep_mock)
        mock_s3 = MagicMock()
        service_fault = ClientError(
            {
                "Error": {"Code": "SomeFault", "Message": "backend error"},
                "ResponseMetadata": {"HTTPStatusCode": 500},
            },
            "ListObjectVersions",
        )
        mock_s3.get_paginator.side_effect = service_fault

        with patch("src.handlers.delete_profile_cascade.s3_client", mock_s3):
            with pytest.raises(AppError):
                _delete_s3_reports("PROFILE#p1")

        assert mock_s3.get_paginator.call_count == 3
        assert sleep_mock.call_count == 2

    def test_delete_s3_reports_non_transient_client_error_fails_fast(self, monkeypatch: Any) -> None:
        from src.handlers.delete_profile_cascade import _delete_s3_reports

        monkeypatch.setenv("EXPORTS_BUCKET", "test-reports-bucket")
        sleep_mock = MagicMock()
        monkeypatch.setattr("src.handlers.delete_profile_cascade.time.sleep", sleep_mock)
        mock_s3 = MagicMock()
        denied = ClientError({"Error": {"Code": "AccessDenied", "Message": "denied"}}, "ListObjectVersions")
        mock_s3.get_paginator.side_effect = denied

        with patch("src.handlers.delete_profile_cascade.s3_client", mock_s3):
            with pytest.raises(AppError):
                _delete_s3_reports("PROFILE#p1")

        mock_s3.get_paginator.assert_called_once()
        sleep_mock.assert_not_called()

    def test_s3_client_override_slot_is_passed_to_shared_factory(self, monkeypatch: Any) -> None:
        mock_s3 = MagicMock()
        with patch("src.handlers.delete_profile_cascade.get_s3_client", return_value=mock_s3) as mock_factory:
            from src.handlers.delete_profile_cascade import _delete_s3_reports

            monkeypatch.setenv("EXPORTS_BUCKET", "test-reports-bucket")
            mock_paginator = MagicMock()
            mock_paginator.paginate.return_value = [{"Versions": [], "DeleteMarkers": []}]
            mock_s3.get_paginator.return_value = mock_paginator

            with patch("src.handlers.delete_profile_cascade.s3_client", mock_s3):
                _delete_s3_reports("p1")

            mock_factory.assert_called_once_with(mock_s3)

    def test_delete_s3_reports_with_unprefixed_profile_id(self, monkeypatch: Any) -> None:
        from src.handlers.delete_profile_cascade import _delete_s3_reports

        monkeypatch.setenv("EXPORTS_BUCKET", "test-reports-bucket")
        mock_s3 = MagicMock()
        mock_paginator = MagicMock()
        mock_paginator.paginate.return_value = [
            {"Versions": [{"Key": "reports/p1/c1/r1.xlsx", "VersionId": "v10"}]},
        ]
        mock_s3.get_paginator.return_value = mock_paginator

        with patch("src.handlers.delete_profile_cascade.s3_client", mock_s3):
            count = _delete_s3_reports("p1")
            assert count == 1

    def test_collect_order_keys_delegates_to_query_order_keys_for_campaign(self) -> None:
        from src.handlers.delete_profile_cascade import _collect_order_keys

        with patch(
            "src.handlers.delete_profile_cascade._query_order_keys_for_campaign",
            return_value=[{"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": 2}],
        ) as mock_query:
            result = _collect_order_keys([{"campaignId": "CAMPAIGN#c1"}, {"noId": True}])

        mock_query.assert_called_once_with("CAMPAIGN#c1")
        assert result == [{"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": 2}]

    def test_delete_s3_reports_delegates_prefix_stripping_to_strip_prefix(self, monkeypatch: Any) -> None:
        from src.handlers.delete_profile_cascade import _delete_s3_reports

        monkeypatch.setenv("EXPORTS_BUCKET", "test-reports-bucket")
        mock_s3 = MagicMock()
        mock_paginator = MagicMock()
        mock_paginator.paginate.return_value = [{"Versions": [], "DeleteMarkers": []}]
        mock_s3.get_paginator.return_value = mock_paginator

        with (
            patch("src.handlers.delete_profile_cascade.s3_client", mock_s3),
            patch(
                "src.handlers.delete_profile_cascade.strip_prefix",
                return_value="stripped-id",
            ) as mock_strip,
        ):
            _delete_s3_reports("PROFILE#p1")

        mock_strip.assert_called_once_with("PROFILE#p1")
        prefixes = {call.kwargs["Prefix"] for call in mock_paginator.paginate.call_args_list}
        assert prefixes == {"reports/PROFILE#p1/", "reports/stripped-id/"}
