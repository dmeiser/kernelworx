"""Unit tests for delete_campaign_orders Lambda handler and deletion helpers."""

import os
from decimal import Decimal
from typing import Any, Dict
from unittest.mock import MagicMock, patch

import boto3
import pytest

from src.handlers.campaign_operations import (
    _query_order_keys_for_campaign,
    _verify_campaign_deleted,
    _verify_order_keys_deleted,
    batch_delete_keys,
    delete_campaign_orders,
    delete_order_keys,
    delete_orders_for_campaign,
    order_blocks_delete,
)
from src.utils.errors import AppError, ErrorCode
from tests.unit.fixtures import batch_delete_table, unprocessed_batches


def _units_table() -> Any:
    """The moto units table (created by the dynamodb_table fixture)."""
    return boto3.resource("dynamodb", region_name="us-east-1").Table(os.environ["UNITS_TABLE_NAME"])


def _ledger_table() -> Any:
    """The moto unit-campaign ledger table (created by the dynamodb_table fixture)."""
    return boto3.resource("dynamodb", region_name="us-east-1").Table(os.environ["UNIT_CAMPAIGN_LEDGER_TABLE_NAME"])


class TestDeleteCampaignOrders:
    """Tests for delete_campaign_orders Lambda handler."""

    _OWNER_SUB = "owner-sub-001"

    @staticmethod
    def _seed_owned_campaign(
        profiles_table: Any,
        campaigns_table: Any,
        profile_id: str,
        campaign_id: str,
        owner_sub: str,
    ) -> None:
        """Seed a profile owned by owner_sub and a campaign on that profile."""
        profiles_table.put_item(
            Item={
                "ownerAccountId": f"ACCOUNT#{owner_sub}",
                "profileId": profile_id,
                "profileName": f"Profile {profile_id}",
            }
        )
        campaigns_table.put_item(
            Item={
                "profileId": profile_id,
                "campaignId": campaign_id,
                "campaignName": "Test Campaign",
                "campaignYear": 2024,
            }
        )

    @staticmethod
    def _event(campaign_id: str, caller_sub: str) -> Dict[str, Any]:
        return {
            "arguments": {"campaignId": campaign_id},
            "identity": {"sub": caller_sub},
        }

    def test_delete_campaign_orders_success(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test deleting all orders for a campaign owned by the caller."""
        campaign_id = "CAMPAIGN#campaign-123"
        profile_id = "PROFILE#profile-123"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        for i in range(5):
            orders_table.put_item(
                Item={
                    "campaignId": campaign_id,
                    "orderId": f"ORDER#{i}",
                    "customerName": f"Customer {i}",
                    "totalAmount": Decimal("10.0"),
                }
            )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result == {"deletedCount": 5}
        remaining = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(remaining.get("Items", [])) == 0

    def test_delete_campaign_orders_chunks_batches(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test deleting more than 25 orders chunks deletes into batches."""
        campaign_id = "CAMPAIGN#campaign-many"
        profile_id = "PROFILE#profile-many"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        for i in range(30):
            orders_table.put_item(
                Item={
                    "campaignId": campaign_id,
                    "orderId": f"ORDER#{i}",
                    "customerName": f"Customer {i}",
                    "totalAmount": Decimal("10.0"),
                }
            )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result == {"deletedCount": 30}
        remaining = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(remaining.get("Items", [])) == 0

    def test_delete_campaign_orders_empty(
        self,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test deleting orders for a campaign with no orders."""
        campaign_id = "CAMPAIGN#campaign-empty"
        profile_id = "PROFILE#profile-empty"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result == {"deletedCount": 0}

    def test_delete_campaign_orders_unprefixed_id(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test that an unprefixed campaignId is normalized."""
        campaign_id = "CAMPAIGN#campaign-raw"
        profile_id = "PROFILE#profile-raw"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )

        result = delete_campaign_orders(self._event("campaign-raw", self._OWNER_SUB), lambda_context)

        assert result == {"deletedCount": 1}

    def test_delete_campaign_orders_missing_campaign_id(
        self,
        lambda_context: Any,
    ) -> None:
        """Test that missing campaignId returns an error payload."""
        event = {"arguments": {}, "identity": {"sub": self._OWNER_SUB}}
        result = delete_campaign_orders(event, lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INVALID_INPUT

    def test_delete_campaign_orders_missing_identity(
        self,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test that missing caller identity raises UNAUTHORIZED."""
        campaign_id = "CAMPAIGN#no-identity"
        profile_id = "PROFILE#no-identity"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)

        result = delete_campaign_orders({"arguments": {"campaignId": campaign_id}}, lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED

    def test_delete_campaign_orders_campaign_not_found(
        self,
        campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test that deleting a nonexistent campaign returns NOT_FOUND."""
        result = delete_campaign_orders(self._event("CAMPAIGN#ghost", self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND

    def test_delete_campaign_orders_campaign_missing_profile_id(
        self,
        lambda_context: Any,
    ) -> None:
        """Test that a campaign row with no profileId raises NOT_FOUND."""
        campaign_id = "CAMPAIGN#no-profile"
        with patch(
            "src.handlers.campaign_operations._get_campaign_by_id",
            return_value={"campaignId": campaign_id, "campaignName": "Orphan"},
        ):
            result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND

    def test_delete_campaign_orders_denied_non_owner(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test that a non-owner caller without a WRITE share is denied."""
        campaign_id = "CAMPAIGN#owned-by-other"
        profile_id = "PROFILE#owned-by-other"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )

        result = delete_campaign_orders(self._event(campaign_id, "intruder-sub"), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.FORBIDDEN
        remaining = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(remaining.get("Items", [])) == 1

    def test_delete_campaign_orders_only_targets_requested_campaign(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test that orders for other campaigns are not deleted."""
        target_campaign = "CAMPAIGN#target"
        other_campaign = "CAMPAIGN#other"
        target_profile = "PROFILE#target"
        other_profile = "PROFILE#other"
        self._seed_owned_campaign(profiles_table, campaigns_table, target_profile, target_campaign, self._OWNER_SUB)
        self._seed_owned_campaign(profiles_table, campaigns_table, other_profile, other_campaign, self._OWNER_SUB)

        orders_table.put_item(
            Item={
                "campaignId": target_campaign,
                "orderId": "ORDER#target",
                "customerName": "Target",
                "totalAmount": Decimal("10.0"),
            }
        )
        orders_table.put_item(
            Item={
                "campaignId": other_campaign,
                "orderId": "ORDER#other",
                "customerName": "Other",
                "totalAmount": Decimal("10.0"),
            }
        )

        result = delete_campaign_orders(self._event(target_campaign, self._OWNER_SUB), lambda_context)

        assert result == {"deletedCount": 1}
        assert (
            orders_table.get_item(Key={"campaignId": other_campaign, "orderId": "ORDER#other"}).get("Item") is not None
        )

    def test_delete_campaign_orders_unexpected_error(
        self,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test that unexpected errors are wrapped in an INTERNAL_ERROR AppError."""
        campaign_id = "CAMPAIGN#any"
        profile_id = "PROFILE#any"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)

        with patch("src.handlers.campaign_operations.delete_orders_for_campaign") as mock_delete:
            mock_delete.side_effect = RuntimeError("unexpected failure")

            result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR
            assert "Failed to delete campaign orders" in result["message"]

    def test_delete_campaign_orders_throttled_raises_resource_busy(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test that throttling during delete_campaign_orders returns RESOURCE_BUSY."""
        from botocore.exceptions import ClientError

        campaign_id = "CAMPAIGN#throttled"
        profile_id = "PROFILE#throttled"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer 1",
                "totalAmount": Decimal("10.0"),
            }
        )

        with patch("src.handlers.campaign_operations.tables.orders.meta.client.batch_write_item") as mock_bw:
            error_response = {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "Throttled"}}
            mock_bw.side_effect = ClientError(error_response, "BatchWriteItem")

            result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.RESOURCE_BUSY

    def test_delete_campaign_orders_verifies_order_id_gsi(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Test that deleted orders are no longer visible in the orderId-index GSI."""
        campaign_id = "CAMPAIGN#gsi-verify"
        profile_id = "PROFILE#gsi-verify"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        order_ids = [f"ORDER#{i}" for i in range(3)]
        for order_id in order_ids:
            orders_table.put_item(
                Item={
                    "campaignId": campaign_id,
                    "orderId": order_id,
                    "customerName": "Customer",
                    "totalAmount": Decimal("10.0"),
                }
            )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result == {"deletedCount": 3}
        for order_id in order_ids:
            gsi_response = orders_table.query(
                IndexName="orderId-index",
                KeyConditionExpression="orderId = :oid",
                ExpressionAttributeValues={":oid": order_id},
            )
            assert len(gsi_response.get("Items", [])) == 0

    def test_delete_campaign_orders_active_unit_membership_blocks(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """An ACTIVE CAMPAIGN_JOIN guard refuses deletion with zero orders removed."""
        campaign_id = "CAMPAIGN#guard-member"
        profile_id = "PROFILE#guard-member"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )
        _units_table().put_item(
            Item={
                "pk": f"CAMPAIGN_JOIN#{campaign_id}",
                "sk": "GUARD",
                "activeUnitCampaignId": "UC#unit-1#uc-1",
            }
        )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert result["message"] == (
            "Cannot delete campaign while it has an active Unit Campaign membership. "
            "Remove it from the Unit Campaign first."
        )
        remaining = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(remaining.get("Items", [])) == 1

    def test_delete_campaign_orders_released_unit_membership_guard_allows(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """A guard row whose activeUnitCampaignId was cleared does not block deletion."""
        campaign_id = "CAMPAIGN#guard-released"
        profile_id = "PROFILE#guard-released"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )
        _units_table().put_item(
            Item={
                "pk": f"CAMPAIGN_JOIN#{campaign_id}",
                "sk": "GUARD",
                "activeUnitCampaignId": "",
            }
        )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result == {"deletedCount": 1}

    def test_delete_campaign_orders_scout_custody_blocks(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """A CUSTODY# ledger row with withScoutQty for this campaign refuses deletion."""
        campaign_id = "CAMPAIGN#guard-custody"
        profile_id = "PROFILE#guard-custody"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )
        _ledger_table().put_item(
            Item={
                "pk": "UC#unit-1#uc-1",
                "sk": f"CUSTODY#{campaign_id}",
                "profileId": profile_id,
                "campaignId": campaign_id,
                "withScoutQty": 2,
            }
        )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert result["message"] == "Cannot delete campaign while the Scout still holds With Scout inventory custody."
        remaining = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(remaining.get("Items", [])) == 1

    def test_delete_campaign_orders_zero_scout_custody_allows(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """A zero (or missing) withScoutQty on this campaign's custody rows does not block."""
        campaign_id = "CAMPAIGN#guard-zero-custody"
        profile_id = "PROFILE#guard-zero-custody"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )
        ledger = _ledger_table()
        ledger.put_item(
            Item={
                "pk": "UC#unit-1#uc-1",
                "sk": f"CUSTODY#{campaign_id}",
                "profileId": profile_id,
                "campaignId": campaign_id,
                "withScoutQty": 0,
            }
        )
        ledger.put_item(
            Item={
                "pk": "UC#unit-1#uc-2",
                "sk": f"CUSTODY#{campaign_id}#second",
                "profileId": profile_id,
                "campaignId": campaign_id,
            }
        )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result == {"deletedCount": 1}

    def test_delete_campaign_orders_other_campaign_custody_allows(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """Custody held for a different campaign does not block this deletion."""
        campaign_id = "CAMPAIGN#guard-other-custody"
        profile_id = "PROFILE#guard-other-custody"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )
        _ledger_table().put_item(
            Item={
                "pk": "UC#unit-2#uc-1",
                "sk": "CUSTODY#CAMPAIGN#other",
                "profileId": profile_id,
                "campaignId": "CAMPAIGN#other",
                "withScoutQty": 5,
            }
        )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result == {"deletedCount": 1}

    def test_delete_campaign_orders_unit_linked_order_blocks(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """An order linked to a Unit Campaign refuses deletion; every order survives."""
        campaign_id = "CAMPAIGN#order-block-linked"
        profile_id = "PROFILE#order-block-linked"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#plain",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#linked",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
                "unitCampaignId": "UC#unit-1#uc-1",
            }
        )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert result["message"] == (
            "Cannot delete campaign with orders linked to a Unit Campaign or with fulfillment history."
        )
        remaining = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(remaining.get("Items", [])) == 2

    def test_delete_campaign_orders_fulfilled_line_order_blocks(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """An order with a fulfilled line item refuses deletion; every order survives."""
        campaign_id = "CAMPAIGN#order-block-fulfilled"
        profile_id = "PROFILE#order-block-fulfilled"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#plain",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#fulfilled",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
                "lineItems": [{"productId": "PROD#1", "quantity": 2, "fulfilledQuantity": 1}],
            }
        )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert result["message"] == (
            "Cannot delete campaign with orders linked to a Unit Campaign or with fulfillment history."
        )
        remaining = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(remaining.get("Items", [])) == 2

    def test_delete_campaign_orders_fulfillments_list_order_blocks(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
        """An order carrying fulfillment history refuses deletion; every order survives."""
        campaign_id = "CAMPAIGN#order-block-fulfillments"
        profile_id = "PROFILE#order-block-fulfillments"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#plain",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#fulfilled",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
                "fulfillments": [{"fulfillmentId": "fulfillment-1", "status": "SHIPPED"}],
            }
        )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert result["message"] == (
            "Cannot delete campaign with orders linked to a Unit Campaign or with fulfillment history."
        )
        remaining = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(remaining.get("Items", [])) == 2


class TestVerifyOrderKeysDeleted:
    """Tests for the base-table order deletion verification helper."""

    def test_returns_when_all_order_keys_are_absent(self) -> None:
        """Test that verification succeeds when every deleted order is gone."""
        mock_resource = MagicMock()
        mock_resource.batch_get_item.return_value = {"Responses": {"kernelworx-orders-v2-ue1-dev": []}}

        order_keys = [
            {"campaignId": "CAMPAIGN#batch", "orderId": "ORDER#1"},
            {"campaignId": "CAMPAIGN#batch", "orderId": "ORDER#2"},
        ]

        with patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource):
            _verify_order_keys_deleted(order_keys)

        mock_resource.batch_get_item.assert_called_once()
        req = mock_resource.batch_get_item.call_args.kwargs["RequestItems"]["kernelworx-orders-v2-ue1-dev"]
        assert req["ConsistentRead"] is True
        assert req["Keys"] == order_keys

    def test_chunks_order_keys_at_100_keys_per_call(self) -> None:
        """Test that keys are split into chunks of at most 100 per BatchGetItem call."""
        mock_resource = MagicMock()
        mock_resource.batch_get_item.return_value = {"Responses": {"kernelworx-orders-v2-ue1-dev": []}}

        order_keys = [{"campaignId": "CAMPAIGN#batch", "orderId": f"ORDER#{i}"} for i in range(250)]

        with patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource):
            _verify_order_keys_deleted(order_keys)

        assert mock_resource.batch_get_item.call_count == 3
        sizes = [
            len(call.kwargs["RequestItems"]["kernelworx-orders-v2-ue1-dev"]["Keys"])
            for call in mock_resource.batch_get_item.call_args_list
        ]
        assert sizes == [100, 100, 50]
        for call in mock_resource.batch_get_item.call_args_list:
            assert call.kwargs["RequestItems"]["kernelworx-orders-v2-ue1-dev"]["ConsistentRead"] is True

    def test_retries_unprocessed_keys_with_backoff(self) -> None:
        """Test that unprocessed keys are retried with backoff and succeed."""
        table_name = "kernelworx-orders-v2-ue1-dev"
        mock_resource = MagicMock()
        unprocessed_key = {"campaignId": "CAMPAIGN#batch", "orderId": "ORDER#2"}
        mock_resource.batch_get_item.side_effect = [
            {"Responses": {table_name: []}, "UnprocessedKeys": {table_name: {"Keys": [unprocessed_key]}}},
            {"Responses": {table_name: []}, "UnprocessedKeys": {}},
        ]

        order_keys = [
            {"campaignId": "CAMPAIGN#batch", "orderId": "ORDER#1"},
            unprocessed_key,
        ]

        with (
            patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource),
            patch("src.utils.dynamodb.time.sleep") as mock_sleep,
        ):
            _verify_order_keys_deleted(order_keys)

        assert mock_resource.batch_get_item.call_count == 2
        assert mock_sleep.call_count == 1

    def test_raises_when_unprocessed_keys_exceed_retry_cap(self) -> None:
        """Test that persistent unprocessed keys raise RESOURCE_BUSY after retry cap."""
        table_name = "kernelworx-orders-v2-ue1-dev"
        mock_resource = MagicMock()
        mock_resource.batch_get_item.return_value = {
            "Responses": {table_name: []},
            "UnprocessedKeys": {table_name: {"Keys": [{"campaignId": "CAMPAIGN#batch", "orderId": "ORDER#1"}]}},
        }

        with (
            patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource),
            patch("src.utils.dynamodb.time.sleep"),
            pytest.raises(AppError) as exc_info,
        ):
            _verify_order_keys_deleted([{"campaignId": "CAMPAIGN#batch", "orderId": "ORDER#1"}])

        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_raises_when_an_order_key_persists(self) -> None:
        """Test that verification raises INTERNAL_ERROR when an order persists."""
        table_name = "kernelworx-orders-v2-ue1-dev"
        mock_resource = MagicMock()
        mock_resource.batch_get_item.return_value = {
            "Responses": {table_name: [{"campaignId": "CAMPAIGN#x", "orderId": "ORDER#2"}]}
        }

        with (
            patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource),
            pytest.raises(AppError) as exc_info,
        ):
            _verify_order_keys_deleted(
                [
                    {"campaignId": "CAMPAIGN#x", "orderId": "ORDER#1"},
                    {"campaignId": "CAMPAIGN#x", "orderId": "ORDER#2"},
                ]
            )

        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        assert "Failed to delete order" in str(exc_info.value.message)

    def test_empty_keys_makes_no_api_call(self) -> None:
        """Test that empty order keys list performs no API call."""
        mock_resource = MagicMock()
        with patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource):
            _verify_order_keys_deleted([])

        mock_resource.batch_get_item.assert_not_called()

    def test_uses_custom_table_name_from_table_attribute(self) -> None:
        """Test that custom table name is read from tables.orders.name when set."""
        mock_table = MagicMock()
        mock_table.name = "custom-orders-table"
        mock_resource = MagicMock()
        mock_resource.batch_get_item.return_value = {"Responses": {"custom-orders-table": []}}

        with (
            patch("src.handlers.campaign_operations.tables") as mock_tables,
            patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource),
        ):
            mock_tables.orders = mock_table
            _verify_order_keys_deleted([{"campaignId": "C", "orderId": "O1"}])

        assert "custom-orders-table" in mock_resource.batch_get_item.call_args.kwargs["RequestItems"]

    def test_falls_back_to_env_var_when_table_has_no_name(self, monkeypatch: Any) -> None:
        """Test fallback to environment variable when table object lacks name."""
        monkeypatch.setenv("ORDERS_TABLE_NAME", "env-orders-table")
        mock_resource = MagicMock()
        mock_resource.batch_get_item.return_value = {"Responses": {"env-orders-table": []}}

        with (
            patch("src.handlers.campaign_operations.tables") as mock_tables,
            patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource),
        ):
            mock_tables.orders = object()
            _verify_order_keys_deleted([{"campaignId": "C", "orderId": "O1"}])

        assert "env-orders-table" in mock_resource.batch_get_item.call_args.kwargs["RequestItems"]


class TestVerifyCampaignDeleted:
    """Tests for the base-table campaign deletion verification helper."""

    def test_returns_when_campaign_is_absent(self) -> None:
        """Test that verification succeeds when the deleted campaign is gone."""
        table_name = "kernelworx-campaigns-v2-ue1-dev"
        mock_resource = MagicMock()
        mock_resource.batch_get_item.return_value = {"Responses": {table_name: []}}

        with patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource):
            _verify_campaign_deleted("PROFILE#1", "CAMPAIGN#gone")

        mock_resource.batch_get_item.assert_called_once()
        req = mock_resource.batch_get_item.call_args.kwargs["RequestItems"][table_name]
        assert req["ConsistentRead"] is True
        assert req["Keys"] == [{"profileId": "PROFILE#1", "campaignId": "CAMPAIGN#gone"}]

    def test_retries_unprocessed_keys_with_backoff(self) -> None:
        """Test that unprocessed keys are retried with backoff and succeed."""
        table_name = "kernelworx-campaigns-v2-ue1-dev"
        mock_resource = MagicMock()
        unprocessed_key = {"profileId": "PROFILE#1", "campaignId": "CAMPAIGN#retry"}
        mock_resource.batch_get_item.side_effect = [
            {"Responses": {table_name: []}, "UnprocessedKeys": {table_name: {"Keys": [unprocessed_key]}}},
            {"Responses": {table_name: []}, "UnprocessedKeys": {}},
        ]

        with (
            patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource),
            patch("src.utils.dynamodb.time.sleep") as mock_sleep,
        ):
            _verify_campaign_deleted("PROFILE#1", "CAMPAIGN#retry")

        assert mock_resource.batch_get_item.call_count == 2
        assert mock_sleep.call_count == 1

    def test_raises_when_unprocessed_keys_exceed_retry_cap(self) -> None:
        """Test that persistent unprocessed keys raise RESOURCE_BUSY after retry cap."""
        table_name = "kernelworx-campaigns-v2-ue1-dev"
        mock_resource = MagicMock()
        mock_resource.batch_get_item.return_value = {
            "Responses": {table_name: []},
            "UnprocessedKeys": {table_name: {"Keys": [{"profileId": "PROFILE#1", "campaignId": "CAMPAIGN#busy"}]}},
        }

        with (
            patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource),
            patch("src.utils.dynamodb.time.sleep"),
            pytest.raises(AppError) as exc_info,
        ):
            _verify_campaign_deleted("PROFILE#1", "CAMPAIGN#busy")

        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_raises_when_campaign_persists(self) -> None:
        """Test that verification raises INTERNAL_ERROR when the campaign persists."""
        table_name = "kernelworx-campaigns-v2-ue1-dev"
        mock_resource = MagicMock()
        mock_resource.batch_get_item.return_value = {
            "Responses": {table_name: [{"profileId": "PROFILE#1", "campaignId": "CAMPAIGN#stuck"}]}
        }

        with (
            patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource),
            pytest.raises(AppError) as exc_info,
        ):
            _verify_campaign_deleted("PROFILE#1", "CAMPAIGN#stuck")

        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR
        assert "Failed to delete campaign" in str(exc_info.value.message)

    def test_uses_custom_table_name_from_table_attribute(self) -> None:
        """Test that custom table name is read from tables.campaigns.name when set."""
        mock_table = MagicMock()
        mock_table.name = "custom-campaigns-table"
        mock_resource = MagicMock()
        mock_resource.batch_get_item.return_value = {"Responses": {"custom-campaigns-table": []}}

        with (
            patch("src.handlers.campaign_operations.tables") as mock_tables,
            patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource),
        ):
            mock_tables.campaigns = mock_table
            _verify_campaign_deleted("PROFILE#1", "CAMPAIGN#gone")

        assert "custom-campaigns-table" in mock_resource.batch_get_item.call_args.kwargs["RequestItems"]


class TestQueryOrderKeysForCampaign:
    """Tests for the order key query helper."""

    @patch("src.handlers.campaign_operations.query_all_items")
    def test_queries_orders_by_campaign_id(self, mock_query: MagicMock) -> None:
        """Test that _query_order_keys_for_campaign queries the orders table."""
        mock_query.return_value = [
            {"campaignId": "CAMPAIGN#q", "orderId": "ORDER#1"},
            {"campaignId": "CAMPAIGN#q", "orderId": "ORDER#2"},
        ]

        result = _query_order_keys_for_campaign("CAMPAIGN#q")

        assert len(result) == 2
        mock_query.assert_called_once()
        call_args = mock_query.call_args.args
        assert call_args[1]["KeyConditionExpression"] == "campaignId = :cid"
        assert call_args[1]["ExpressionAttributeValues"] == {":cid": "CAMPAIGN#q"}


class TestDeleteOrderKeys:
    """Tests for the shared order batch delete helper."""

    def test_deletes_orders_in_batches(self) -> None:
        """Test that delete_order_keys issues one BatchWriteItem per batch."""
        mock_table = batch_delete_table("orders-table")

        orders = [{"campaignId": "CAMPAIGN#batch", "orderId": f"ORDER#{i}"} for i in range(3)]

        with patch("src.handlers.campaign_operations.tables") as mock_tables:
            mock_tables.orders = mock_table
            count = delete_order_keys(orders)

        assert count == 3
        sent = mock_table.meta.client.batch_write_item.call_args.kwargs["RequestItems"]
        assert len(sent["orders-table"]) == 3
        assert sent["orders-table"][0] == {
            "DeleteRequest": {"Key": {"campaignId": "CAMPAIGN#batch", "orderId": "ORDER#0"}}
        }


class TestBatchDeleteKeys:
    """Tests for batch_delete_keys helper."""

    def test_empty_keys_returns_zero(self) -> None:
        """Test that an empty keys list returns 0 without calling BatchWriteItem."""
        mock_table = batch_delete_table()
        count = batch_delete_keys(mock_table, [])
        assert count == 0
        mock_table.meta.client.batch_write_item.assert_not_called()

    def test_duplicate_keys_are_deleted_once(self) -> None:
        """Test that duplicate keys collapse to a single DeleteRequest."""
        mock_table = batch_delete_table()
        keys = [{"pk": "1", "sk": "a"}, {"pk": "1", "sk": "b"}, {"pk": "1", "sk": "a"}]

        count = batch_delete_keys(mock_table, keys, ["pk", "sk"])

        assert count == 2
        sent = mock_table.meta.client.batch_write_item.call_args.kwargs["RequestItems"]["test-table"]
        assert [request["DeleteRequest"]["Key"] for request in sent] == [{"pk": "1", "sk": "a"}, {"pk": "1", "sk": "b"}]

    def test_unprocessed_items_are_retried_until_they_clear(self) -> None:
        """Test that UnprocessedItems drive a bounded retry that eventually succeeds."""
        mock_table = batch_delete_table()
        keys = [{"id": "1"}]
        requests = [{"DeleteRequest": {"Key": {"id": "1"}}}]
        unprocessed_batches(mock_table, requests, attempts=2)

        with patch("src.handlers.campaign_operations.time.sleep") as mock_sleep:
            count = batch_delete_keys(mock_table, keys)

        assert count == 1
        assert mock_table.meta.client.batch_write_item.call_count == 3
        assert [call.args[0] for call in mock_sleep.call_args_list] == [0.05, 0.1]

    def test_unprocessed_items_at_the_attempt_cap_raise_resource_busy(self) -> None:
        """Test that items still unprocessed at the cap surface as RESOURCE_BUSY, not a spin."""
        from src.handlers.campaign_operations import MAX_BATCH_WRITE_ATTEMPTS

        mock_table = batch_delete_table()
        keys = [{"id": "1"}]
        requests = [{"DeleteRequest": {"Key": {"id": "1"}}}]
        unprocessed_batches(mock_table, requests, attempts=MAX_BATCH_WRITE_ATTEMPTS)

        with patch("src.handlers.campaign_operations.time.sleep") as mock_sleep:
            with pytest.raises(AppError) as exc_info:
                batch_delete_keys(mock_table, keys)

        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY
        assert mock_table.meta.client.batch_write_item.call_count == MAX_BATCH_WRITE_ATTEMPTS
        assert mock_sleep.call_count == MAX_BATCH_WRITE_ATTEMPTS - 1

    def test_throttling_raises_resource_busy(self) -> None:
        """Test that persistent throttling raises AppError with RESOURCE_BUSY."""
        from botocore.exceptions import ClientError

        mock_table = batch_delete_table()
        mock_table.meta.client.batch_write_item.side_effect = ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "Throttled"}},
            "BatchWriteItem",
        )
        keys = [{"id": "1"}]
        with pytest.raises(AppError) as exc_info:
            batch_delete_keys(mock_table, keys)
        assert exc_info.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_non_throttling_client_error_raises_internal_error(self) -> None:
        """Test that non-throttling ClientError raises AppError with INTERNAL_ERROR."""
        from botocore.exceptions import ClientError

        mock_table = batch_delete_table()
        mock_table.meta.client.batch_write_item.side_effect = ClientError(
            {"Error": {"Code": "ResourceNotFoundException", "Message": "Not found"}},
            "BatchWriteItem",
        )
        keys = [{"id": "1"}]
        with pytest.raises(AppError) as exc_info:
            batch_delete_keys(mock_table, keys)
        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR

    def test_unexpected_exception_raises_internal_error(self) -> None:
        """Test that unexpected non-ClientError raises AppError with INTERNAL_ERROR."""
        mock_table = batch_delete_table()
        mock_table.meta.client.batch_write_item.side_effect = RuntimeError("network crash")
        keys = [{"id": "1"}]
        with pytest.raises(AppError) as exc_info:
            batch_delete_keys(mock_table, keys)
        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR

    def test_custom_logger_used(self) -> None:
        """Test that a custom logger is invoked during deletion."""
        mock_table = batch_delete_table()
        mock_logger = MagicMock()

        keys = [{"id": "1"}, {"id": "2"}]
        count = batch_delete_keys(mock_table, keys, logger=mock_logger)
        assert count == 2
        mock_logger.info.assert_called_once()


class TestDeleteOrdersForCampaign:
    """Tests for delete_orders_for_campaign helper."""

    def test_empty_orders_returns_zero(self, dynamodb_table: Any) -> None:
        """Test that a campaign with no orders returns 0."""
        with patch("src.handlers.campaign_operations._query_order_keys_for_campaign", return_value=[]):
            count = delete_orders_for_campaign("CAMPAIGN#empty")
            assert count == 0

    def test_deletes_and_verifies_orders(self, dynamodb_table: Any) -> None:
        """Test that orders are queried, batch-deleted, and verified."""
        orders = [{"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1"}]
        mock_logger = MagicMock()
        with (
            patch("src.handlers.campaign_operations._query_order_keys_for_campaign", return_value=orders),
            patch("src.handlers.campaign_operations.batch_delete_keys", return_value=1) as mock_delete,
            patch("src.handlers.campaign_operations._verify_order_keys_deleted") as mock_verify,
        ):
            count = delete_orders_for_campaign("CAMPAIGN#c1", logger=mock_logger)
            assert count == 1
            mock_delete.assert_called_once()
            mock_verify.assert_called_once_with(orders)
            mock_logger.info.assert_called_once()

    def test_unit_linked_order_blocks_deletion_before_any_delete(self, dynamodb_table: Any) -> None:
        """A blocking order raises CONFLICT and no delete or verify step runs."""
        orders = [
            {"campaignId": "CAMPAIGN#block", "orderId": "ORDER#plain"},
            {"campaignId": "CAMPAIGN#block", "orderId": "ORDER#linked", "unitCampaignId": "UC#unit-1#uc-1"},
        ]
        with (
            patch("src.handlers.campaign_operations._query_order_keys_for_campaign", return_value=orders),
            patch("src.handlers.campaign_operations.batch_delete_keys") as mock_delete,
            patch("src.handlers.campaign_operations._verify_order_keys_deleted") as mock_verify,
            pytest.raises(AppError) as exc_info,
        ):
            delete_orders_for_campaign("CAMPAIGN#block")

        assert exc_info.value.error_code == ErrorCode.CONFLICT
        assert exc_info.value.message == (
            "Cannot delete campaign with orders linked to a Unit Campaign or with fulfillment history."
        )
        mock_delete.assert_not_called()
        mock_verify.assert_not_called()

    def test_active_membership_blocks_zero_order_campaign(self, dynamodb_table: Any) -> None:
        """The membership guard runs before the zero-order early return."""
        campaign_id = "CAMPAIGN#guard-zero"
        _units_table().put_item(
            Item={
                "pk": f"CAMPAIGN_JOIN#{campaign_id}",
                "sk": "GUARD",
                "activeUnitCampaignId": "UC#unit-1#uc-1",
            }
        )
        with (
            patch("src.handlers.campaign_operations._query_order_keys_for_campaign", return_value=[]) as mock_query,
            pytest.raises(AppError) as exc_info,
        ):
            delete_orders_for_campaign(campaign_id)

        assert exc_info.value.error_code == ErrorCode.CONFLICT
        assert exc_info.value.message == (
            "Cannot delete campaign while it has an active Unit Campaign membership. "
            "Remove it from the Unit Campaign first."
        )
        # The guard refused before any order was even read.
        mock_query.assert_not_called()

    def test_scout_custody_blocks_zero_order_campaign(self, campaigns_table: Any) -> None:
        """The custody guard runs before the zero-order early return."""
        campaign_id = "CAMPAIGN#guard-custody-zero"
        profile_id = "PROFILE#guard-custody-zero"
        campaigns_table.put_item(
            Item={
                "profileId": profile_id,
                "campaignId": campaign_id,
                "campaignName": "Test Campaign",
                "campaignYear": 2024,
            }
        )
        _ledger_table().put_item(
            Item={
                "pk": "UC#unit-1#uc-1",
                "sk": f"CUSTODY#{campaign_id}",
                "profileId": profile_id,
                "campaignId": campaign_id,
                "withScoutQty": 2,
            }
        )
        with (
            patch("src.handlers.campaign_operations._query_order_keys_for_campaign", return_value=[]) as mock_query,
            pytest.raises(AppError) as exc_info,
        ):
            delete_orders_for_campaign(campaign_id)

        assert exc_info.value.error_code == ErrorCode.CONFLICT
        assert exc_info.value.message == (
            "Cannot delete campaign while the Scout still holds With Scout inventory custody."
        )
        mock_query.assert_not_called()

    def test_campaign_row_without_profile_id_skips_custody(self, dynamodb_table: Any) -> None:
        """A campaign row with no profileId cannot route the custody check: orders still delete."""
        orders = [{"campaignId": "CAMPAIGN#c-noprofile", "orderId": "ORDER#1"}]
        with (
            patch(
                "src.handlers.campaign_operations._get_campaign_by_id",
                return_value={"campaignId": "CAMPAIGN#c-noprofile"},
            ),
            patch("src.handlers.campaign_operations._query_order_keys_for_campaign", return_value=orders),
            patch("src.handlers.campaign_operations.batch_delete_keys", return_value=1) as mock_delete,
            patch("src.handlers.campaign_operations._verify_order_keys_deleted") as mock_verify,
        ):
            count = delete_orders_for_campaign("CAMPAIGN#c-noprofile")

        assert count == 1
        mock_delete.assert_called_once()
        mock_verify.assert_called_once_with(orders)


class TestOrderBlocksDelete:
    """The shared fulfillment-state block check (Slice 3C)."""

    def test_plain_order_does_not_block(self) -> None:
        """An order with no unit link and no fulfillment state is deletable."""
        assert order_blocks_delete({"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1"}) is False

    def test_unit_campaign_link_blocks(self) -> None:
        """An order linked to a Unit Campaign blocks deletion."""
        assert order_blocks_delete({"unitCampaignId": "UC#unit-1#uc-1"}) is True

    def test_fulfillments_list_blocks(self) -> None:
        """An order carrying any fulfillment history blocks deletion."""
        assert order_blocks_delete({"fulfillments": [{"fulfillmentId": "fulfillment-1"}]}) is True

    def test_fulfilled_line_item_blocks(self) -> None:
        """An order with a fulfilled line item blocks deletion."""
        assert order_blocks_delete({"lineItems": [{"productId": "PROD#1", "fulfilledQuantity": 1}]}) is True

    def test_zero_fulfilled_quantity_does_not_block(self) -> None:
        """A zero fulfilledQuantity on every line item does not block."""
        assert order_blocks_delete({"lineItems": [{"productId": "PROD#1", "fulfilledQuantity": 0}]}) is False
