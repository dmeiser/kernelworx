from decimal import Decimal
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from src.handlers.campaign_operations import (
    _fulfillment_version_delete_condition,
    _order_fulfillment_version,
    _query_order_fulfillment_keys_bounded,
    _query_order_keys_for_campaign,
    _verify_campaign_deleted,
    _verify_order_keys_deleted,
    batch_delete_keys,
    delete_campaign_orders,
    delete_order_and_fulfillments,
    delete_orders_for_campaign,
    fulfillment_keys_for_orders,
)
from src.utils import inventory_models, show_and_sell_finalization_models, show_and_sell_models, unit_campaign_models
from src.utils.dynamodb import get_dynamodb_client
from src.utils.errors import AppError, ErrorCode
from src.utils.order_fulfillment_models import fulfillment_version_condition
from tests.unit.fixtures import batch_delete_table, unprocessed_batches


@pytest.fixture(autouse=True)
def unit_domain_tables(unit_campaigns_table: Any, inventory_table: Any, show_and_sells_table: Any) -> None:
    """Provision the Unit-domain tables for the §7.2 deleteCampaign preflight."""


class TestDeleteCampaignOrders:
    _OWNER_SUB = "owner-sub-001"

    @staticmethod
    def _seed_owned_campaign(
        profiles_table: Any,
        campaigns_table: Any,
        profile_id: str,
        campaign_id: str,
        owner_sub: str,
    ) -> None:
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
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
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

        assert result["deletedCount"] == 5 and result["claimToken"]
        remaining = orders_table.query(
            KeyConditionExpression="campaignId = :cid",
            ExpressionAttributeValues={":cid": campaign_id},
        )
        assert len(remaining.get("Items", [])) == 0

    def test_a_fulfillment_landing_mid_delete_leaves_the_order_for_the_retry(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
        campaign_id = "CAMPAIGN#campaign-race"
        profile_id = "PROFILE#profile-race"
        order_key = {"campaignId": campaign_id, "orderId": "ORDER#1"}
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer 1",
                "totalAmount": Decimal("4.0"),
                "fulfillmentVersion": 1,
            }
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

        with patch(
            "src.handlers.campaign_operations._query_order_fulfillment_keys_bounded",
            side_effect=query_then_fulfill,
        ):
            first = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert first["__isError"] is True, f"the pinned delete must fail: {first!r}"
        assert first["errorCode"] == "CONFLICT"
        assert orders_table.get_item(Key=order_key).get("Item") is not None, "the pinned delete removed a changed Order"
        assert len(order_fulfillments_table.scan()["Items"]) == 1, "the arriving record was deleted or orphaned"

        second = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert second["deletedCount"] == 1 and second["claimToken"]
        assert orders_table.scan()["Items"] == [], "the retry left the Order behind"
        assert order_fulfillments_table.scan()["Items"] == [], "the retry left fulfillment history orphaned"

    def test_a_concurrent_update_with_existing_history_commits_nothing(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
        campaign_id = "CAMPAIGN#campaign-tx-race"
        profile_id = "PROFILE#profile-tx-race"
        order_key = {"campaignId": campaign_id, "orderId": "ORDER#1"}
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer 1",
                "totalAmount": Decimal("4.0"),
                "fulfillmentVersion": 1,
            }
        )
        order_fulfillments_table.put_item(
            Item={
                "pk": "ORDER#1",
                "sk": "FULFILLMENT#2024-10-02T00:00:00+00:00#ful-1",
                "entityType": "OrderFulfillment",
                "orderId": "ORDER#1",
                "campaignId": campaign_id,
                "fulfillmentId": "ful-1",
                "quantity": 1,
                "createdAt": "2024-10-02T00:00:00+00:00",
            }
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
                        "sk": "FULFILLMENT#2024-10-02T00:00:01+00:00#ful-2",
                        "entityType": "OrderFulfillment",
                        "orderId": "ORDER#1",
                        "campaignId": campaign_id,
                        "fulfillmentId": "ful-2",
                        "quantity": 1,
                        "createdAt": "2024-10-02T00:00:01+00:00",
                    }
                )
                orders_table.update_item(
                    Key=order_key,
                    UpdateExpression="SET fulfillmentVersion = :v",
                    ExpressionAttributeValues={":v": 2},
                )
            return keys

        with patch(
            "src.handlers.campaign_operations._query_order_fulfillment_keys_bounded",
            side_effect=query_then_fulfill,
        ):
            first = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert first["__isError"] is True
        assert first["errorCode"] == "CONFLICT"
        assert orders_table.get_item(Key=order_key).get("Item") is not None
        assert len(order_fulfillments_table.scan()["Items"]) == 2

    def test_a_history_larger_than_one_transaction_window_is_refused_before_any_write(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
        campaign_id = "CAMPAIGN#campaign-oversize"
        profile_id = "PROFILE#profile-oversize"
        order_key = {"campaignId": campaign_id, "orderId": "ORDER#1"}
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer 1",
                "totalAmount": Decimal("4.0"),
            }
        )
        for i in range(100):
            order_fulfillments_table.put_item(
                Item={
                    "pk": "ORDER#1",
                    "sk": f"FULFILLMENT#2024-10-02T00:00:00+00:00#ful-{i:03d}",
                    "entityType": "OrderFulfillment",
                    "orderId": "ORDER#1",
                    "campaignId": campaign_id,
                    "fulfillmentId": f"ful-{i:03d}",
                    "quantity": 1,
                    "createdAt": "2024-10-02T00:00:00+00:00",
                }
            )

        with pytest.raises(AppError) as excinfo:
            delete_order_and_fulfillments(campaign_id, "ORDER#1")

        assert excinfo.value.error_code == ErrorCode.CONFLICT
        assert excinfo.value.details["subcode"] == ErrorCode.OPERATION_TOO_LARGE
        assert excinfo.value.details["maxChildren"] == 99
        assert excinfo.value.details["maxActions"] == 100
        assert orders_table.get_item(Key=order_key).get("Item") is not None
        assert len(order_fulfillments_table.scan()["Items"]) == 100

    def test_a_history_of_exactly_99_records_deletes_in_one_transaction(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
        campaign_id = "CAMPAIGN#campaign-exact-99"
        profile_id = "PROFILE#profile-exact-99"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer 1",
                "totalAmount": Decimal("4.0"),
                "fulfillmentVersion": 1,
            }
        )
        for i in range(99):
            order_fulfillments_table.put_item(
                Item={
                    "pk": "ORDER#1",
                    "sk": f"FULFILLMENT#2024-10-02T00:00:00+00:00#ful-{i:03d}",
                    "entityType": "OrderFulfillment",
                    "orderId": "ORDER#1",
                    "campaignId": campaign_id,
                    "fulfillmentId": f"ful-{i:03d}",
                    "quantity": 1,
                    "createdAt": "2024-10-02T00:00:00+00:00",
                }
            )

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result["deletedCount"] == 1 and result["claimToken"]
        assert orders_table.scan()["Items"] == []
        assert order_fulfillments_table.scan()["Items"] == []

    def test_an_interrupted_history_read_leaves_the_order_and_its_history_in_place(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
        campaign_id = "CAMPAIGN#campaign-sweep-fails"
        profile_id = "PROFILE#profile-sweep-fails"
        order_key = {"campaignId": campaign_id, "orderId": "ORDER#1"}
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "customerName": "Customer 1",
                "totalAmount": Decimal("4.0"),
                "fulfillmentVersion": 1,
            }
        )
        order_fulfillments_table.put_item(
            Item={
                "pk": "ORDER#1",
                "sk": "FULFILLMENT#2024-10-02T00:00:00+00:00#ful-1",
                "entityType": "OrderFulfillment",
                "orderId": "ORDER#1",
                "campaignId": campaign_id,
                "fulfillmentId": "ful-1",
                "quantity": 2,
                "createdAt": "2024-10-02T00:00:00+00:00",
            }
        )

        real_query = _query_order_fulfillment_keys_bounded
        attempts = {"count": 0}

        def fail_the_first_query(order_id: str) -> List[Dict[str, str]]:
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise AppError(ErrorCode.RESOURCE_BUSY, "Temporarily unable to delete data. Please retry.")
            return real_query(order_id)

        with patch(
            "src.handlers.campaign_operations._query_order_fulfillment_keys_bounded",
            side_effect=fail_the_first_query,
        ):
            first = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)
            assert first["errorCode"] == "RESOURCE_BUSY"
            assert orders_table.get_item(Key=order_key).get("Item") is not None
            assert len(order_fulfillments_table.scan()["Items"]) == 1

            second = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert second["deletedCount"] == 1 and second["claimToken"]
        assert orders_table.scan()["Items"] == []
        assert order_fulfillments_table.scan()["Items"] == []

    def test_delete_campaign_orders_chunks_batches(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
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

        assert result["deletedCount"] == 30 and result["claimToken"]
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
        campaign_id = "CAMPAIGN#campaign-empty"
        profile_id = "PROFILE#profile-empty"
        self._seed_owned_campaign(profiles_table, campaigns_table, profile_id, campaign_id, self._OWNER_SUB)

        result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

        assert result["deletedCount"] == 0 and result["claimToken"]

    def test_delete_campaign_orders_unprefixed_id(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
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

        assert result["deletedCount"] == 1 and result["claimToken"]

    def test_delete_campaign_orders_missing_campaign_id(
        self,
        lambda_context: Any,
    ) -> None:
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
        result = delete_campaign_orders(self._event("CAMPAIGN#ghost", self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND

    def test_delete_campaign_orders_campaign_missing_profile_id(
        self,
        lambda_context: Any,
    ) -> None:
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
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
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
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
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

        assert result["deletedCount"] == 1 and result["claimToken"]
        assert (
            orders_table.get_item(Key={"campaignId": other_campaign, "orderId": "ORDER#other"}).get("Item") is not None
        )

    def test_delete_campaign_orders_unexpected_error(
        self,
        campaigns_table: Any,
        profiles_table: Any,
        lambda_context: Any,
    ) -> None:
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
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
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

        with patch("src.handlers.campaign_operations.tables.orders.meta.client.batch_write_item") as mock_delete:
            error_response = {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "Throttled"}}
            mock_delete.side_effect = ClientError(error_response, "BatchWriteItem")

            result = delete_campaign_orders(self._event(campaign_id, self._OWNER_SUB), lambda_context)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.RESOURCE_BUSY
            assert (
                orders_table.get_item(Key={"campaignId": campaign_id, "orderId": "ORDER#1"}).get("Item") is not None
            ), "a failed delete removed the Order it could not clean"

    def test_delete_campaign_orders_verifies_order_id_gsi(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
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

        assert result["deletedCount"] == 3 and result["claimToken"]
        for order_id in order_ids:
            gsi_response = orders_table.query(
                IndexName="orderId-index",
                KeyConditionExpression="orderId = :oid",
                ExpressionAttributeValues={":oid": order_id},
            )
            assert len(gsi_response.get("Items", [])) == 0


class TestVerifyOrderKeysDeleted:
    def test_returns_when_all_order_keys_are_absent(self) -> None:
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
        mock_resource = MagicMock()
        with patch("src.utils.dynamodb.get_dynamodb_resource", return_value=mock_resource):
            _verify_order_keys_deleted([])

        mock_resource.batch_get_item.assert_not_called()

    def test_uses_custom_table_name_from_table_attribute(self) -> None:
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
    def test_returns_when_campaign_is_absent(self) -> None:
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
    @patch("src.handlers.campaign_operations.query_all_items")
    def test_queries_orders_by_campaign_id(self, mock_query: MagicMock) -> None:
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


class TestDeleteOrderAndFulfillments:
    @staticmethod
    def _tables(order_item: Dict[str, Any] | None) -> MagicMock:
        mock_tables = MagicMock()
        mock_tables.orders.get_item.return_value = {"Item": order_item} if order_item is not None else {}
        mock_tables.orders.name = "kernelworx-orders-v2-ue1-dev"
        mock_tables.order_fulfillments.name = "kernelworx-order-fulfillments-ue1-dev"
        return mock_tables

    def test_reads_the_order_strongly_and_deletes_children_and_order_in_one_transaction(self) -> None:
        order_item = {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": Decimal("3")}
        child_keys = [
            {"pk": "ORDER#1", "sk": "FULFILLMENT#a"},
            {"pk": "ORDER#1", "sk": "REVERSAL#a"},
        ]
        mock_tables = self._tables(order_item)
        mock_client = MagicMock()
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch("src.handlers.campaign_operations._query_order_fulfillment_keys_bounded", return_value=child_keys),
            patch("src.handlers.campaign_operations.get_dynamodb_client", return_value=mock_client),
        ):
            deleted, records = delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1")

        assert (deleted, records) == (True, 2)
        mock_tables.orders.get_item.assert_called_once_with(
            Key={"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1"}, ConsistentRead=True
        )
        mock_tables.orders.delete_item.assert_not_called()
        tx_items = mock_client.transact_write_items.call_args.kwargs["TransactItems"]
        assert len(tx_items) == 3
        assert tx_items[0]["Delete"]["TableName"] == "kernelworx-order-fulfillments-ue1-dev"
        assert tx_items[0]["Delete"]["Key"] == {"pk": {"S": "ORDER#1"}, "sk": {"S": "FULFILLMENT#a"}}
        assert tx_items[1]["Delete"]["TableName"] == "kernelworx-order-fulfillments-ue1-dev"
        assert tx_items[1]["Delete"]["Key"] == {"pk": {"S": "ORDER#1"}, "sk": {"S": "REVERSAL#a"}}
        order_delete = tx_items[2]["Delete"]
        assert order_delete["TableName"] == "kernelworx-orders-v2-ue1-dev"
        assert order_delete["Key"] == {"campaignId": {"S": "CAMPAIGN#c1"}, "orderId": {"S": "ORDER#1"}}
        assert (
            order_delete["ConditionExpression"]
            == "#fulfillmentVersion = :expectedFulfillmentVersion AND attribute_exists(#orderId)"
        )
        assert order_delete["ExpressionAttributeValues"] == {":expectedFulfillmentVersion": {"N": "3"}}

    def test_a_pre_wave_3_order_that_carries_no_version_is_pinned_at_zero(self) -> None:
        order_item = {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1"}
        mock_tables = self._tables(order_item)
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch("src.handlers.campaign_operations._query_order_fulfillment_keys_bounded", return_value=[]),
        ):
            assert delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1") == (True, 0)

        condition = mock_tables.orders.delete_item.call_args.kwargs["ConditionExpression"]
        assert condition == (
            "(attribute_not_exists(#fulfillmentVersion) OR #fulfillmentVersion = :expectedFulfillmentVersion) "
            "AND attribute_exists(#orderId)"
        )

    def test_an_order_that_is_already_gone_issues_no_query_and_no_write(self) -> None:
        mock_tables = self._tables(None)
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch("src.handlers.campaign_operations._query_order_fulfillment_keys_bounded") as mock_query,
        ):
            assert delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1") == (False, 0)

        mock_query.assert_not_called()
        mock_tables.orders.delete_item.assert_not_called()

    def test_an_oversized_history_refuses_before_any_write(self) -> None:
        order_item = {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": Decimal("1")}
        mock_tables = self._tables(order_item)
        mock_client = MagicMock()
        mock_tables.order_fulfillments.query.return_value = {
            "Items": [{"pk": "ORDER#1", "sk": f"FULFILLMENT#{i:03d}"} for i in range(100)]
        }
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch("src.handlers.campaign_operations.get_dynamodb_client", return_value=mock_client),
            pytest.raises(AppError) as excinfo,
        ):
            delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1")

        assert excinfo.value.error_code == ErrorCode.CONFLICT
        assert excinfo.value.details["subcode"] == ErrorCode.OPERATION_TOO_LARGE
        mock_tables.orders.delete_item.assert_not_called()
        mock_client.transact_write_items.assert_not_called()

    def test_a_failed_pin_is_a_retryable_conflict_that_names_the_unfinished_order(self) -> None:
        from botocore.exceptions import ClientError

        order_item = {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": Decimal("2")}
        mock_tables = self._tables(order_item)
        mock_tables.orders.delete_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException", "Message": "The conditional check failed."}},
            "DeleteItem",
        )
        mock_logger = MagicMock()
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch("src.handlers.campaign_operations._query_order_fulfillment_keys_bounded", return_value=[]),
            pytest.raises(AppError) as excinfo,
        ):
            delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1", logger=mock_logger)

        assert excinfo.value.error_code == ErrorCode.CONFLICT
        assert excinfo.value.details == {"subcode": "VERSION_MISMATCH"}
        assert "ORDER#1 was fulfilled while its delete was in flight" in excinfo.value.message
        mock_logger.warning.assert_called_once()

    def test_a_failed_transactional_pin_emits_version_mismatch_subcode(self) -> None:
        from botocore.exceptions import ClientError

        order_item = {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": Decimal("2")}
        mock_tables = self._tables(order_item)
        mock_client = MagicMock()
        mock_client.transact_write_items.side_effect = ClientError(
            {
                "Error": {"Code": "TransactionCanceledException", "Message": "Cancelled"},
                "CancellationReasons": [{"Code": "ConditionalCheckFailed"}],
            },
            "TransactWriteItems",
        )
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch(
                "src.handlers.campaign_operations._query_order_fulfillment_keys_bounded",
                return_value=[{"pk": "ORDER#1", "sk": "FULFILLMENT#a"}],
            ),
            patch("src.handlers.campaign_operations.get_dynamodb_client", return_value=mock_client),
            pytest.raises(AppError) as excinfo,
        ):
            delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1")

        assert excinfo.value.error_code == ErrorCode.CONFLICT
        assert excinfo.value.details == {"subcode": "VERSION_MISMATCH"}

    def test_a_throttled_order_delete_keeps_the_shared_transient_verdict(self) -> None:
        from botocore.exceptions import ClientError

        order_item = {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": Decimal("2")}
        mock_tables = self._tables(order_item)
        mock_tables.orders.delete_item.side_effect = ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "Throttled"}},
            "DeleteItem",
        )
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch("src.handlers.campaign_operations._query_order_fulfillment_keys_bounded", return_value=[]),
            pytest.raises(AppError) as excinfo,
        ):
            delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1")

        assert excinfo.value.error_code == ErrorCode.RESOURCE_BUSY

    @pytest.mark.parametrize(
        "reason_code",
        ["ThrottlingError", "ProvisionedThroughputExceeded", "TransactionConflict", "RequestLimitExceeded"],
    )
    def test_a_transaction_cancellation_with_retryable_reason_raises_resource_busy(self, reason_code: str) -> None:
        from botocore.exceptions import ClientError

        order_item = {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": Decimal("2")}
        mock_tables = self._tables(order_item)
        mock_client = MagicMock()
        mock_client.transact_write_items.side_effect = ClientError(
            {
                "Error": {"Code": "TransactionCanceledException", "Message": "Cancelled"},
                "CancellationReasons": [{"Code": reason_code}],
            },
            "TransactWriteItems",
        )
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch(
                "src.handlers.campaign_operations._query_order_fulfillment_keys_bounded",
                return_value=[{"pk": "ORDER#1", "sk": "FULFILLMENT#a"}],
            ),
            patch("src.handlers.campaign_operations.get_dynamodb_client", return_value=mock_client),
            pytest.raises(AppError) as excinfo,
        ):
            delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1")

        assert excinfo.value.error_code == ErrorCode.RESOURCE_BUSY

    @pytest.mark.parametrize(
        "error_code",
        [
            "TransactionInProgressException",
            "TransactionConflictException",
            "ProvisionedThroughputExceededException",
            "ThrottlingException",
            "TooManyRequestsException",
            "RequestLimitExceeded",
        ],
    )
    def test_top_level_transaction_contention_raises_resource_busy(self, error_code: str) -> None:
        from botocore.exceptions import ClientError

        order_item = {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": Decimal("2")}
        mock_tables = self._tables(order_item)
        mock_client = MagicMock()
        mock_client.transact_write_items.side_effect = ClientError(
            {"Error": {"Code": error_code, "Message": "Contention"}},
            "TransactWriteItems",
        )
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch(
                "src.handlers.campaign_operations._query_order_fulfillment_keys_bounded",
                return_value=[{"pk": "ORDER#1", "sk": "FULFILLMENT#a"}],
            ),
            patch("src.handlers.campaign_operations.get_dynamodb_client", return_value=mock_client),
            pytest.raises(AppError) as excinfo,
        ):
            delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1")

        assert excinfo.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_a_transaction_cancellation_without_condition_failure_delegates_to_delete_error(self) -> None:
        from botocore.exceptions import ClientError

        order_item = {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": Decimal("2")}
        mock_tables = self._tables(order_item)
        mock_client = MagicMock()
        mock_client.transact_write_items.side_effect = ClientError(
            {
                "Error": {"Code": "TransactionCanceledException", "Message": "Cancelled"},
                "CancellationReasons": [{"Code": "ValidationError"}],
            },
            "TransactWriteItems",
        )
        mock_logger = MagicMock()
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch(
                "src.handlers.campaign_operations._query_order_fulfillment_keys_bounded",
                return_value=[{"pk": "ORDER#1", "sk": "FULFILLMENT#a"}],
            ),
            patch("src.handlers.campaign_operations.get_dynamodb_client", return_value=mock_client),
            pytest.raises(AppError) as excinfo,
        ):
            delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1", logger=mock_logger)

        assert excinfo.value.error_code == ErrorCode.INTERNAL_ERROR
        mock_logger.warning.assert_called_once()

    def test_a_transaction_internal_error_delegates_to_shared_classifier(self) -> None:
        from botocore.exceptions import ClientError

        order_item = {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": Decimal("2")}
        mock_tables = self._tables(order_item)
        mock_client = MagicMock()
        mock_client.transact_write_items.side_effect = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "Boom"}},
            "TransactWriteItems",
        )
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            patch(
                "src.handlers.campaign_operations._query_order_fulfillment_keys_bounded",
                return_value=[{"pk": "ORDER#1", "sk": "FULFILLMENT#a"}],
            ),
            patch("src.handlers.campaign_operations.get_dynamodb_client", return_value=mock_client),
            pytest.raises(AppError) as excinfo,
        ):
            delete_order_and_fulfillments("CAMPAIGN#c1", "ORDER#1")

        assert excinfo.value.error_code == ErrorCode.INTERNAL_ERROR

    def test_bounded_query_paginates_across_pages(self) -> None:
        mock_tables = self._tables(None)
        mock_tables.order_fulfillments.query.side_effect = [
            {
                "Items": [{"pk": "ORDER#1", "sk": "FULFILLMENT#1"}],
                "LastEvaluatedKey": {"pk": "ORDER#1", "sk": "1"},
            },
            {"Items": [{"pk": "ORDER#1", "sk": "FULFILLMENT#2"}]},
        ]
        with patch("src.handlers.campaign_operations.tables", mock_tables):
            keys = _query_order_fulfillment_keys_bounded("ORDER#1")

        assert keys == [
            {"pk": "ORDER#1", "sk": "FULFILLMENT#1"},
            {"pk": "ORDER#1", "sk": "FULFILLMENT#2"},
        ]

    def test_bounded_query_fails_closed_on_malformed_row(self) -> None:
        mock_tables = self._tables(None)
        mock_tables.order_fulfillments.query.return_value = {
            "Items": [{"pk": "ORDER#1", "sk": "FULFILLMENT#1"}, {"pk": "ORDER#1"}],
        }
        with (
            patch("src.handlers.campaign_operations.tables", mock_tables),
            pytest.raises(AppError) as excinfo,
        ):
            _query_order_fulfillment_keys_bounded("ORDER#1")

        assert excinfo.value.error_code == ErrorCode.INTERNAL_ERROR
        assert "nothing was deleted" in excinfo.value.message

    def test_the_version_the_delete_pins_is_the_version_the_row_carries(self) -> None:
        assert _order_fulfillment_version({"fulfillmentVersion": Decimal("7")}) == 7
        assert _order_fulfillment_version({}) == 0


class TestDeleteConditionMatchesTheFulfillmentWriteOwner:
    @staticmethod
    def _wire_to_python(values: Dict[str, Any]) -> Dict[str, int]:
        return {name: int(value["N"]) for name, value in values.items()}

    def test_every_version_spells_the_same_guard(self) -> None:
        for version in (0, 1, 2, 99):
            owner = fulfillment_version_condition(version)
            cascade = _fulfillment_version_delete_condition(version)

            assert cascade["ConditionExpression"] == owner["ConditionExpression"], f"version {version}"
            assert cascade["ExpressionAttributeNames"] == owner["ExpressionAttributeNames"], f"version {version}"
            assert self._wire_to_python(owner["ExpressionAttributeValues"]) == cascade["ExpressionAttributeValues"], (
                f"version {version}"
            )

    def test_the_guard_still_requires_the_row_itself(self) -> None:
        for version in (0, 3):
            assert "attribute_exists(#orderId)" in _fulfillment_version_delete_condition(version)["ConditionExpression"]


class TestBatchDeleteKeys:
    def test_empty_keys_returns_zero(self) -> None:
        mock_table = batch_delete_table()
        count = batch_delete_keys(mock_table, [])
        assert count == 0
        mock_table.meta.client.batch_write_item.assert_not_called()

    def test_duplicate_keys_are_deleted_once(self) -> None:
        mock_table = batch_delete_table()
        keys = [{"pk": "1", "sk": "a"}, {"pk": "1", "sk": "b"}, {"pk": "1", "sk": "a"}]

        count = batch_delete_keys(mock_table, keys, ["pk", "sk"])

        assert count == 2
        sent = mock_table.meta.client.batch_write_item.call_args.kwargs["RequestItems"]["test-table"]
        assert [request["DeleteRequest"]["Key"] for request in sent] == [{"pk": "1", "sk": "a"}, {"pk": "1", "sk": "b"}]

    def test_unprocessed_items_are_retried_until_they_clear(self) -> None:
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
        mock_table = batch_delete_table()
        mock_table.meta.client.batch_write_item.side_effect = RuntimeError("network crash")
        keys = [{"id": "1"}]
        with pytest.raises(AppError) as exc_info:
            batch_delete_keys(mock_table, keys)
        assert exc_info.value.error_code == ErrorCode.INTERNAL_ERROR

    def test_custom_logger_used(self) -> None:
        mock_table = batch_delete_table()
        mock_logger = MagicMock()

        keys = [{"id": "1"}, {"id": "2"}]
        count = batch_delete_keys(mock_table, keys, logger=mock_logger)
        assert count == 2
        mock_logger.info.assert_called_once()


class TestDeleteOrdersForCampaign:
    def test_each_order_is_swept_then_deleted_pinned_and_the_set_is_verified(self) -> None:
        orders = [
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": 1},
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#2", "fulfillmentVersion": 2},
        ]
        mock_logger = MagicMock()
        with (
            patch("src.handlers.campaign_operations._query_order_keys_for_campaign", return_value=orders),
            patch(
                "src.handlers.campaign_operations.delete_order_and_fulfillments",
                return_value=(True, 3),
            ) as mock_delete,
            patch("src.handlers.campaign_operations._verify_order_keys_deleted") as mock_verify,
        ):
            count = delete_orders_for_campaign("CAMPAIGN#c1", logger=mock_logger)

        assert count == 2
        assert [call.args for call in mock_delete.call_args_list] == [
            ("CAMPAIGN#c1", "ORDER#1"),
            ("CAMPAIGN#c1", "ORDER#2"),
        ]
        for order, call in zip(orders, mock_delete.call_args_list, strict=True):
            assert call.kwargs == {"order": order, "logger": mock_logger}
        mock_verify.assert_called_once_with(orders)
        mock_logger.info.assert_called_once()

    def test_an_order_another_path_already_removed_is_not_counted_as_deleted(self) -> None:
        orders = [
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": 1},
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#2", "fulfillmentVersion": 1},
        ]
        with (
            patch("src.handlers.campaign_operations._query_order_keys_for_campaign", return_value=orders),
            patch(
                "src.handlers.campaign_operations.delete_order_and_fulfillments", side_effect=[(False, 0), (True, 0)]
            ),
            patch("src.handlers.campaign_operations._verify_order_keys_deleted"),
        ):
            assert delete_orders_for_campaign("CAMPAIGN#c1") == 1

    def test_a_pinned_delete_that_fails_stops_the_campaign_delete(self) -> None:
        orders = [
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1", "fulfillmentVersion": 1},
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#2", "fulfillmentVersion": 1},
        ]
        with (
            patch("src.handlers.campaign_operations._query_order_keys_for_campaign", return_value=orders),
            patch(
                "src.handlers.campaign_operations.delete_order_and_fulfillments",
                side_effect=AppError(
                    ErrorCode.CONFLICT,
                    "ORDER#1 was fulfilled while its delete was in flight; nothing was deleted for it, re-read and retry",
                ),
            ) as mock_delete,
            patch("src.handlers.campaign_operations._verify_order_keys_deleted") as mock_verify,
        ):
            with pytest.raises(AppError) as excinfo:
                delete_orders_for_campaign("CAMPAIGN#c1")

        assert excinfo.value.error_code == ErrorCode.CONFLICT
        assert mock_delete.call_count == 1, "the cascade stops at the Order it could not clean up"
        mock_verify.assert_not_called()

    def test_no_orders_means_no_partitions_left_to_sweep(self) -> None:
        with (
            patch("src.handlers.campaign_operations._query_order_keys_for_campaign", return_value=[]),
            patch("src.handlers.campaign_operations.delete_order_and_fulfillments") as mock_delete,
        ):
            assert delete_orders_for_campaign("CAMPAIGN#empty") == 0

        mock_delete.assert_not_called()

    def test_delete_order_rows_empty_returns_zero(self) -> None:
        from src.handlers.campaign_operations import delete_order_rows

        assert delete_order_rows([]) == (0, 0)

    def test_500_unfulfilled_non_unit_orders_batch_delete_without_get_item_or_fulfillment_queries(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        campaign_id = "CAMPAIGN#bulk-500"
        profile_id = "PROFILE#bulk-500"
        profiles_table.put_item(
            Item={"ownerAccountId": "ACCOUNT#owner-bulk", "profileId": profile_id, "sellerName": "Scout"}
        )
        campaigns_table.put_item(
            Item={"profileId": profile_id, "campaignId": campaign_id, "campaignName": "Fall", "campaignYear": 2026}
        )
        with orders_table.batch_writer() as writer:
            for i in range(500):
                writer.put_item(
                    Item={
                        "campaignId": campaign_id,
                        "orderId": f"ORDER#{i:04d}",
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

        with (
            patch.object(botocore.client.BaseClient, "_make_api_call", record_api_call),
            patch("src.handlers.campaign_operations._assert_no_commitments_or_credit") as mock_commitments,
            patch("src.handlers.campaign_operations._assert_no_custody_or_totals") as mock_custody,
        ):
            result = delete_campaign_orders(
                {"arguments": {"campaignId": campaign_id}, "identity": {"sub": "owner-bulk"}},
                lambda_context,
            )

        assert result["deletedCount"] == 500 and result["claimToken"]
        assert ops.count(("BatchWriteItem", orders_table.name)) == 20
        assert ("GetItem", orders_table.name) not in ops
        assert ("DeleteItem", orders_table.name) not in ops
        assert ("Query", order_fulfillments_table.name) not in ops
        assert mock_commitments.call_count == 1
        assert mock_custody.call_count == 1
        assert orders_table.scan()["Items"] == []

    def test_mixed_orders_batch_delete_unfulfilled_and_reuse_queried_rows_for_pinned(
        self,
        orders_table: Any,
        campaigns_table: Any,
        profiles_table: Any,
        order_fulfillments_table: Any,
        lambda_context: Any,
    ) -> None:
        campaign_id = "CAMPAIGN#mixed"
        profile_id = "PROFILE#mixed"
        profiles_table.put_item(
            Item={"ownerAccountId": "ACCOUNT#owner-mixed", "profileId": profile_id, "sellerName": "Scout"}
        )
        campaigns_table.put_item(
            Item={"profileId": profile_id, "campaignId": campaign_id, "campaignName": "Fall", "campaignYear": 2026}
        )
        orders_table.put_item(
            Item={"campaignId": campaign_id, "orderId": "ORDER#plain", "customerName": "Plain", "totalAmount": 5}
        )
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#fulfilled",
                "customerName": "Fulfilled",
                "totalAmount": 10,
                "fulfillmentVersion": 1,
            }
        )
        order_fulfillments_table.put_item(
            Item={
                "pk": "ORDER#fulfilled",
                "sk": "FULFILLMENT#2026-10-02T00:00:00+00:00#ful-1",
                "entityType": "OrderFulfillment",
                "orderId": "ORDER#fulfilled",
                "campaignId": campaign_id,
                "fulfillmentId": "ful-1",
                "quantity": 1,
                "createdAt": "2026-10-02T00:00:00+00:00",
            }
        )

        with patch.object(orders_table, "get_item", wraps=orders_table.get_item) as mock_get_order:
            result = delete_campaign_orders(
                {"arguments": {"campaignId": campaign_id}, "identity": {"sub": "owner-mixed"}},
                lambda_context,
            )

        assert result["deletedCount"] == 2 and result["claimToken"]
        mock_get_order.assert_not_called()
        assert orders_table.scan()["Items"] == []
        assert order_fulfillments_table.scan()["Items"] == []


class TestFulfillmentKeysForOrders:
    def test_one_strongly_consistent_partition_read_per_order(self) -> None:
        row = {"pk": "ORDER#1", "sk": "FULFILLMENT#2024-10-02T00:00:00+00:00#ful-1"}
        with (
            patch("src.handlers.campaign_operations.tables"),
            patch("src.handlers.campaign_operations.query_all_items", return_value=[row]) as mock_query,
        ):
            keys = fulfillment_keys_for_orders(["ORDER#1", "ORDER#2"])

        assert keys == [{"pk": "ORDER#1", "sk": row["sk"]}] * 2
        assert mock_query.call_count == 2
        for call in mock_query.call_args_list:
            params = call.args[1]
            assert params["ConsistentRead"] is True
            assert params["KeyConditionExpression"] == "pk = :pk"

    def test_a_row_without_its_key_pair_is_never_handed_to_the_batch_writer(self) -> None:
        rows = [{"pk": "ORDER#1"}, {"sk": "FULFILLMENT#x"}, "not-a-row", {"pk": "ORDER#1", "sk": "FULFILLMENT#a"}]
        with (
            patch("src.handlers.campaign_operations.tables"),
            patch("src.handlers.campaign_operations.query_all_items", return_value=rows),
        ):
            keys = fulfillment_keys_for_orders(["ORDER#1"])

        assert keys == [{"pk": "ORDER#1", "sk": "FULFILLMENT#a"}]


class TestDeleteCampaignOrdersUnitPreflight:
    """FUNC-2 / §7.2: deleteCampaign preflights Unit Campaign dependencies before any delete."""

    _OWNER_SUB = "owner-sub-001"
    _PROFILE_ID = "PROFILE#profile-preflight"
    _CAMPAIGN_ID = "CAMPAIGN#campaign-preflight"
    _UNIT_CAMPAIGN_ID = "unit-campaign-preflight"
    _NOW = "2026-10-01T12:00:00+00:00"

    @staticmethod
    def _event(campaign_id: str, caller_sub: str) -> Dict[str, Any]:
        return {
            "arguments": {"campaignId": campaign_id},
            "identity": {"sub": caller_sub},
        }

    def _seed_campaign(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        campaign_id: str = _CAMPAIGN_ID,
    ) -> None:
        profiles_table.put_item(
            Item={"ownerAccountId": f"ACCOUNT#{self._OWNER_SUB}", "profileId": self._PROFILE_ID, "sellerName": "Scout"}
        )
        campaigns_table.put_item(
            Item={
                "profileId": self._PROFILE_ID,
                "campaignId": campaign_id,
                "campaignName": "Fall",
                "campaignYear": 2026,
            }
        )
        orders_table.put_item(
            Item={"campaignId": campaign_id, "orderId": "ORDER#preflight-1", "customerName": "Buyer", "totalAmount": 10}
        )

    def _seed_join(
        self,
        unit_campaigns_table: Any,
        *,
        campaign_id: str = _CAMPAIGN_ID,
        profile_id: str = _PROFILE_ID,
        status: str = unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE,
    ) -> None:
        if (
            unit_campaigns_table.get_item(
                Key=unit_campaign_models.unit_campaign_metadata_key(self._UNIT_CAMPAIGN_ID)
            ).get("Item")
            is None
        ):
            unit_campaigns_table.put_item(
                Item=unit_campaign_models.build_unit_campaign_item(
                    unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                    unit_id="unit-1",
                    campaign_name="Pack Fall",
                    campaign_year=2026,
                    catalog_id="CATALOG#cat-1",
                    join_code="JOINCODE2026TEST",
                    created_by_account_id="ACCOUNT#admin-1",
                    now_iso=self._NOW,
                )
            )
        membership = unit_campaign_models.build_membership_item(
            unit_campaign_id=self._UNIT_CAMPAIGN_ID,
            unit_id="unit-1",
            campaign_id=campaign_id,
            profile_id=profile_id,
            joined_by_account_id="ACCOUNT#admin-1",
            now_iso=self._NOW,
            status=unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE,
        )
        if status == unit_campaign_models.MEMBERSHIP_STATUS_REMOVED:
            membership.update(
                {"status": status, "version": 2, "removedAt": self._NOW, "removedByAccountId": "ACCOUNT#admin-1"}
            )
        unit_campaigns_table.put_item(Item=membership)
        unit_campaigns_table.put_item(
            Item=unit_campaign_models.build_membership_guard_item(
                campaign_id=campaign_id,
                profile_id=profile_id,
                active_unit_campaign_id=(self._UNIT_CAMPAIGN_ID if status == "ACTIVE" else None),
                unit_id=("unit-1" if status == "ACTIVE" else None),
                membership_version=int(membership["version"]),
                now_iso=self._NOW,
            )
        )

    def _assert_nothing_deleted(
        self, orders_table: Any, campaigns_table: Any, unit_campaigns_table: Any, campaign_id: str = _CAMPAIGN_ID
    ) -> None:
        assert orders_table.get_item(Key={"campaignId": campaign_id, "orderId": "ORDER#preflight-1"}).get("Item")
        assert campaigns_table.get_item(Key={"profileId": self._PROFILE_ID, "campaignId": campaign_id}).get("Item")
        assert unit_campaigns_table.get_item(
            Key=unit_campaign_models.membership_key(self._UNIT_CAMPAIGN_ID, self._PROFILE_ID)
        ).get("Item")

    def test_active_membership_refuses_delete_with_conflict(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        inventory_table: Any,
        show_and_sells_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table)

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_inert_membership_with_outstanding_custody_refuses_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        inventory_table: Any,
        show_and_sells_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        inventory_table.put_item(
            Item=inventory_models.build_scout_custody_balance_item(
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                product_id="PRODUCT#popcorn",
                profile_id=self._PROFILE_ID,
                campaign_id=self._CAMPAIGN_ID,
                with_scout_qty=4,
                now_iso=self._NOW,
            )
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_inert_membership_with_signup_commitment_and_credit_refuses_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        inventory_table: Any,
        show_and_sells_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        event_id = "show-sell-1"
        show_and_sells_table.put_item(
            Item=show_and_sell_models.build_show_and_sell_item(
                show_and_sell_id=event_id,
                unit_id="unit-1",
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                location_name="Storefront",
                start_at="2026-10-10T09:00:00Z",
                end_at="2026-10-10T11:00:00Z",
                created_by_account_id="ACCOUNT#admin-1",
                now_iso=self._NOW,
            )
        )
        show_and_sells_table.put_item(
            Item=show_and_sell_models.build_show_and_sell_signup_item(
                event={"showAndSellId": event_id, "unitCampaignId": self._UNIT_CAMPAIGN_ID},
                slot_id="slot-1",
                profile_id=self._PROFILE_ID,
                campaign_id=self._CAMPAIGN_ID,
                signed_up_by_account_id=f"ACCOUNT#{self._OWNER_SUB}",
                now_iso=self._NOW,
            )
        )
        show_and_sells_table.put_item(
            Item=show_and_sell_finalization_models.build_credit_row(
                finalization={
                    "finalizationId": "fin-1",
                    "showAndSellId": event_id,
                    "unitCampaignId": self._UNIT_CAMPAIGN_ID,
                },
                campaign_id=self._CAMPAIGN_ID,
                profile_id=self._PROFILE_ID,
                actual_minutes=60,
                base_amount_cents=2500,
                rounding_credit_cents=0,
                created_at=self._NOW,
                updated_at=self._NOW,
            )
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_inert_membership_only_cleans_membership_and_guard_before_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        inventory_table: Any,
        show_and_sells_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        other_campaign = "CAMPAIGN#other-scout"
        other_profile = "PROFILE#other-scout"
        self._seed_join(unit_campaigns_table, campaign_id=other_campaign, profile_id=other_profile)

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["deletedCount"] == 1 and result["claimToken"]
        assert (
            orders_table.get_item(Key={"campaignId": self._CAMPAIGN_ID, "orderId": "ORDER#preflight-1"}).get("Item")
            is None
        )
        assert (
            unit_campaigns_table.get_item(
                Key=unit_campaign_models.membership_key(self._UNIT_CAMPAIGN_ID, self._PROFILE_ID)
            ).get("Item")
            is None
        )
        assert unit_campaigns_table.get_item(Key=unit_campaign_models.guard_key(self._CAMPAIGN_ID)).get("Item") is None
        # Non-target membership/guard and the Unit Campaign metadata survive untouched.
        assert (
            unit_campaigns_table.get_item(
                Key=unit_campaign_models.membership_key(self._UNIT_CAMPAIGN_ID, other_profile)
            ).get("Item")
            is not None
        )
        assert unit_campaigns_table.get_item(Key=unit_campaign_models.guard_key(other_campaign)).get("Item") is not None
        assert (
            unit_campaigns_table.get_item(
                Key=unit_campaign_models.unit_campaign_metadata_key(self._UNIT_CAMPAIGN_ID)
            ).get("Item")
            is not None
        )

    def test_concurrent_rejoin_during_inert_cleanup_aborts_before_order_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        inventory_table: Any,
        show_and_sells_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)

        real_client = get_dynamodb_client()
        original_transact = real_client.transact_write_items

        def reactivate_then_transact(**kwargs: Any) -> Any:
            # A rejoin commits after the preflight read and before the cleanup transaction.
            unit_campaigns_table.update_item(
                Key=unit_campaign_models.membership_key(self._UNIT_CAMPAIGN_ID, self._PROFILE_ID),
                UpdateExpression="SET #status = :active, #version = :version",
                ExpressionAttributeNames={"#status": "status", "#version": "version"},
                ExpressionAttributeValues={":active": "ACTIVE", ":version": 3},
            )
            return original_transact(**kwargs)

        with patch(
            "src.handlers.campaign_operations.get_dynamodb_client",
            return_value=MagicMock(transact_write_items=MagicMock(side_effect=reactivate_then_transact)),
        ):
            result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_active_membership_without_guard_refuses_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE)
        unit_campaigns_table.delete_item(Key=unit_campaign_models.guard_key(self._CAMPAIGN_ID))

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_legacy_unit_campaign_link_discovers_membership_when_gsi_lags(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        campaigns_table.update_item(
            Key={"profileId": self._PROFILE_ID, "campaignId": self._CAMPAIGN_ID},
            UpdateExpression="SET unitCampaignId = :unit_campaign_id",
            ExpressionAttributeValues={":unit_campaign_id": self._UNIT_CAMPAIGN_ID},
        )
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE)
        unit_campaigns_table.delete_item(Key=unit_campaign_models.guard_key(self._CAMPAIGN_ID))

        with patch(
            "src.handlers.campaign_operations.unit_campaign_models.list_memberships_for_campaign",
            return_value=[],
        ):
            result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_membership_dedup_and_missing_base_row_are_handled(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        stale_candidates = [
            {"unitCampaignId": self._UNIT_CAMPAIGN_ID, "profileId": self._PROFILE_ID},
            {"unitCampaignId": self._UNIT_CAMPAIGN_ID, "profileId": self._PROFILE_ID},
        ]
        with patch(
            "src.handlers.campaign_operations.unit_campaign_models.list_memberships_for_campaign",
            return_value=stale_candidates,
        ):
            result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["deletedCount"] == 1 and result["claimToken"]

    def test_commitment_projection_refuses_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        unit_campaigns_table.put_item(
            Item=show_and_sell_models.build_scout_commitment_item(
                profile_id=self._PROFILE_ID,
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                show_and_sell_id="show-sell-1",
                slot_id="slot-1",
                start_at="2026-10-10T09:00:00Z",
                end_at="2026-10-10T11:00:00Z",
                now_iso=self._NOW,
                version=1,
            )
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_event_work_snapshot_refuses_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        show_and_sells_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        event_id = "show-sell-work"
        show_and_sells_table.put_item(
            Item=show_and_sell_models.build_show_and_sell_item(
                show_and_sell_id=event_id,
                unit_id="unit-1",
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                location_name="Storefront",
                start_at="2026-10-10T09:00:00Z",
                end_at="2026-10-10T11:00:00Z",
                created_by_account_id="ACCOUNT#admin-1",
                now_iso=self._NOW,
            )
        )
        show_and_sells_table.put_item(
            Item=show_and_sell_finalization_models.build_finalization_row(
                show_and_sell_id=event_id,
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                finalization_id="fin-work",
                version_number=1,
                whole_pool_cents=1000,
                split_method="EQUAL",
                cash=show_and_sell_finalization_models.cash_reconciliation(
                    calculated_expected_cents=1000,
                    actual_cash_cents=1000,
                ),
                approved_by_account_id="ACCOUNT#admin-1",
                approved_at=self._NOW,
                source_event_version=1,
            )
        )
        show_and_sells_table.put_item(
            Item=show_and_sell_finalization_models.build_work_snapshot_row(
                finalization_id="fin-work",
                show_and_sell_id=event_id,
                slot_id="slot-1",
                profile_id=self._PROFILE_ID,
                campaign_id=self._CAMPAIGN_ID,
                actual_minutes=60,
                source_signup_version=1,
            )
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_unrelated_legacy_link_commitment_signup_and_work_do_not_block(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        show_and_sells_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        campaigns_table.update_item(
            Key={"profileId": self._PROFILE_ID, "campaignId": self._CAMPAIGN_ID},
            UpdateExpression="SET unitCampaignId = :unit_campaign_id",
            ExpressionAttributeValues={":unit_campaign_id": "unit-campaign-missing"},
        )
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        # Commitment on a different Unit Campaign should not block.
        unit_campaigns_table.put_item(
            Item=show_and_sell_models.build_scout_commitment_item(
                profile_id=self._PROFILE_ID,
                unit_campaign_id="unit-campaign-other",
                show_and_sell_id="show-sell-other",
                slot_id="slot-other",
                start_at="2026-10-12T09:00:00Z",
                end_at="2026-10-12T11:00:00Z",
                now_iso=self._NOW,
                version=1,
            )
        )
        # Event on this Unit Campaign with signup/work belonging to a different Scout Campaign.
        event_id = "show-sell-unrelated"
        show_and_sells_table.put_item(
            Item=show_and_sell_models.build_show_and_sell_item(
                show_and_sell_id=event_id,
                unit_id="unit-1",
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                location_name="Storefront",
                start_at="2026-10-10T09:00:00Z",
                end_at="2026-10-10T11:00:00Z",
                created_by_account_id="ACCOUNT#admin-1",
                now_iso=self._NOW,
            )
        )
        show_and_sells_table.put_item(
            Item=show_and_sell_models.build_show_and_sell_signup_item(
                event={"showAndSellId": event_id, "unitCampaignId": self._UNIT_CAMPAIGN_ID},
                slot_id="slot-1",
                profile_id="PROFILE#other-scout",
                campaign_id="CAMPAIGN#other-scout",
                signed_up_by_account_id=f"ACCOUNT#{self._OWNER_SUB}",
                now_iso=self._NOW,
            )
        )
        show_and_sells_table.put_item(
            Item=show_and_sell_finalization_models.build_finalization_row(
                show_and_sell_id=event_id,
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                finalization_id="fin-other",
                version_number=1,
                whole_pool_cents=1000,
                split_method="EQUAL",
                cash=show_and_sell_finalization_models.cash_reconciliation(
                    calculated_expected_cents=1000,
                    actual_cash_cents=1000,
                ),
                approved_by_account_id="ACCOUNT#admin-1",
                approved_at=self._NOW,
                source_event_version=1,
            )
        )
        show_and_sells_table.put_item(
            Item=show_and_sell_finalization_models.build_work_snapshot_row(
                finalization_id="fin-other",
                show_and_sell_id=event_id,
                slot_id="slot-1",
                profile_id="PROFILE#other-scout",
                campaign_id="CAMPAIGN#other-scout",
                actual_minutes=60,
                source_signup_version=1,
            )
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["deletedCount"] == 1 and result["claimToken"]
        assert (
            unit_campaigns_table.get_item(
                Key=unit_campaign_models.membership_key(self._UNIT_CAMPAIGN_ID, self._PROFILE_ID)
            ).get("Item")
            is None
        )

    def test_stale_legacy_link_does_not_affect_other_campaign_of_same_profile(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        """Finding 2: another Scout Campaign of the same profile on legacy_unit_campaign_id is untouched."""
        for status in (unit_campaign_models.MEMBERSHIP_STATUS_REMOVED, unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE):
            campaign_a = f"CAMPAIGN#stale-{status.lower()}"
            campaign_b = f"CAMPAIGN#other-{status.lower()}"
            unit_campaign_id = f"uc-shared-{status.lower()}"
            self._seed_campaign(profiles_table, campaigns_table, orders_table, campaign_id=campaign_a)
            campaigns_table.update_item(
                Key={"profileId": self._PROFILE_ID, "campaignId": campaign_a},
                UpdateExpression="SET unitCampaignId = :unit_campaign_id",
                ExpressionAttributeValues={":unit_campaign_id": unit_campaign_id},
            )
            unit_campaigns_table.put_item(
                Item=unit_campaign_models.build_membership_item(
                    unit_campaign_id=unit_campaign_id,
                    unit_id="unit-1",
                    campaign_id=campaign_b,
                    profile_id=self._PROFILE_ID,
                    joined_by_account_id="ACCOUNT#admin-1",
                    now_iso=self._NOW,
                    status=status,
                )
            )
            # Make campaign_a's order row exist for this campaign_id
            orders_table.put_item(
                Item={
                    "campaignId": campaign_a,
                    "orderId": "ORDER#preflight-1",
                    "customerName": "Buyer",
                    "totalAmount": 10,
                }
            )

            result = delete_campaign_orders(self._event(campaign_a, self._OWNER_SUB), lambda_context)

            assert result["deletedCount"] == 1 and result["claimToken"]
            surviving = unit_campaigns_table.get_item(
                Key=unit_campaign_models.membership_key(unit_campaign_id, self._PROFILE_ID)
            ).get("Item")
            assert surviving is not None
            assert surviving["campaignId"] == campaign_b
            assert surviving["status"] == status

    def test_unit_linked_order_refuses_delete_when_custody_is_zero(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        inventory_table: Any,
        lambda_context: Any,
    ) -> None:
        """Finding 3: custody-sale Order with unitCampaignId blocks delete even with withScoutQty == 0."""
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        inventory_table.put_item(
            Item=inventory_models.build_scout_custody_balance_item(
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                product_id="PRODUCT#popcorn",
                profile_id=self._PROFILE_ID,
                campaign_id=self._CAMPAIGN_ID,
                with_scout_qty=0,
                now_iso=self._NOW,
            )
        )
        orders_table.put_item(
            Item={
                "campaignId": self._CAMPAIGN_ID,
                "orderId": "ORDER#preflight-1",
                "customerName": "Buyer",
                "totalAmount": 10,
                "unitCampaignId": self._UNIT_CAMPAIGN_ID,
            }
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_unit_linked_order_fulfillment_refuses_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        """Finding 3: Unit-fulfilled Order (OrderFulfillment with unitCampaignId) blocks delete."""
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        orders_table.update_item(
            Key={"campaignId": self._CAMPAIGN_ID, "orderId": "ORDER#preflight-1"},
            UpdateExpression="SET fulfillmentVersion = :v",
            ExpressionAttributeValues={":v": 1},
        )
        order_fulfillments_table.put_item(
            Item={
                "pk": "ORDER#preflight-1",
                "sk": "FULFILLMENT#2026-10-02T00:00:00+00:00#ful-unit-1",
                "entityType": "OrderFulfillment",
                "orderId": "ORDER#preflight-1",
                "campaignId": self._CAMPAIGN_ID,
                "unitCampaignId": self._UNIT_CAMPAIGN_ID,
                "fulfillmentId": "ful-unit-1",
                "quantity": 1,
                "createdAt": self._NOW,
            }
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_deletion_pending_claim_blocks_concurrent_join_and_first_join_race(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        """Finding 4: deletionPending blocks joinUnitCampaign; concurrent first join aborts claim."""
        from botocore.exceptions import ClientError

        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        campaigns_table.update_item(
            Key={"profileId": self._PROFILE_ID, "campaignId": self._CAMPAIGN_ID},
            UpdateExpression="SET catalogId = :catalog_id",
            ExpressionAttributeValues={":catalog_id": "CATALOG#cat-1"},
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)
        assert result["deletedCount"] == 1 and result["claimToken"]

        claimed = campaigns_table.get_item(Key={"profileId": self._PROFILE_ID, "campaignId": self._CAMPAIGN_ID}).get(
            "Item"
        )
        assert claimed is not None and isinstance(claimed["deletionPending"], str) and claimed["deletionPending"]

        # A concurrent joinUnitCampaign running after preflight fails campaign_latest_link_action.
        _, link_action = unit_campaign_models.campaign_latest_link_action(
            profile_id=self._PROFILE_ID,
            campaign_id=self._CAMPAIGN_ID,
            unit_id="unit-1",
            unit_campaign_id=self._UNIT_CAMPAIGN_ID,
            expected_catalog_id="CATALOG#cat-1",
        )
        with pytest.raises(ClientError) as exc_info:
            get_dynamodb_client().transact_write_items(TransactItems=[{"Update": link_action}])
        assert exc_info.value.response["Error"]["Code"] == "TransactionCanceledException"

        # A never-joined campaign where a guard appears between preflight read and claim aborts with CONFLICT.
        race_campaign = "CAMPAIGN#first-join-race"
        self._seed_campaign(profiles_table, campaigns_table, orders_table, campaign_id=race_campaign)
        real_client = get_dynamodb_client()
        original_transact = real_client.transact_write_items

        def insert_guard_then_transact(**kwargs: Any) -> Any:
            unit_campaigns_table.put_item(
                Item=unit_campaign_models.build_membership_guard_item(
                    campaign_id=race_campaign,
                    profile_id=self._PROFILE_ID,
                    active_unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                    unit_id="unit-1",
                    membership_version=1,
                    now_iso=self._NOW,
                )
            )
            return original_transact(**kwargs)

        with patch(
            "src.handlers.campaign_operations.get_dynamodb_client",
            return_value=MagicMock(transact_write_items=MagicMock(side_effect=insert_guard_then_transact)),
        ):
            race_result = delete_campaign_orders(self._event(race_campaign, self._OWNER_SUB), lambda_context)

        assert race_result["__isError"] is True
        assert race_result["errorCode"] == ErrorCode.CONFLICT
        assert (
            orders_table.get_item(Key={"campaignId": race_campaign, "orderId": "ORDER#preflight-1"}).get("Item")
            is not None
        )

    def test_consistent_campaign_missing_returns_not_found(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, MagicMock())
        with patch("src.handlers.campaign_operations._get_campaign_consistent", return_value=None):
            result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.NOT_FOUND

    def test_cancelled_commitment_and_signup_do_not_block_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        show_and_sells_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        unit_campaigns_table.put_item(
            Item=show_and_sell_models.build_scout_commitment_item(
                profile_id=self._PROFILE_ID,
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                show_and_sell_id="show-sell-cancelled",
                slot_id="slot-1",
                start_at="2026-10-10T09:00:00Z",
                end_at="2026-10-10T11:00:00Z",
                now_iso=self._NOW,
                version=2,
                status=show_and_sell_models.SIGNUP_CANCELLED,
            )
        )
        show_and_sells_table.put_item(
            Item=show_and_sell_models.build_show_and_sell_item(
                show_and_sell_id="show-sell-cancelled",
                unit_id="unit-1",
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                location_name="Storefront",
                start_at="2026-10-10T09:00:00Z",
                end_at="2026-10-10T11:00:00Z",
                created_by_account_id="ACCOUNT#admin-1",
                now_iso=self._NOW,
            )
        )
        show_and_sells_table.put_item(
            Item=show_and_sell_models.build_show_and_sell_signup_item(
                event={"showAndSellId": "show-sell-cancelled", "unitCampaignId": self._UNIT_CAMPAIGN_ID},
                slot_id="slot-1",
                profile_id=self._PROFILE_ID,
                campaign_id=self._CAMPAIGN_ID,
                signed_up_by_account_id=f"ACCOUNT#{self._OWNER_SUB}",
                now_iso=self._NOW,
                status=show_and_sell_models.SIGNUP_CANCELLED,
                version=2,
            )
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["deletedCount"] == 1 and result["claimToken"]

    def test_other_campaign_custody_does_not_block_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        inventory_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        inventory_table.put_item(
            Item=inventory_models.build_scout_custody_balance_item(
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                product_id="PRODUCT#popcorn",
                profile_id=self._PROFILE_ID,
                campaign_id="CAMPAIGN#different-campaign",
                with_scout_qty=5,
                now_iso=self._NOW,
            )
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["deletedCount"] == 1 and result["claimToken"]

    def test_oversized_inert_membership_cleanup_refuses_with_operation_too_large(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        fake_actions = [{"Delete": {}} for _ in range(100)]
        with patch("src.handlers.campaign_operations._campaign_claim_actions", return_value=fake_actions):
            result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert (
            orders_table.get_item(Key={"campaignId": self._CAMPAIGN_ID, "orderId": "ORDER#preflight-1"}).get("Item")
            is not None
        )

    def test_failed_order_delete_preserves_inert_membership_and_guard_for_retry(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)

        with patch(
            "src.handlers.campaign_operations.delete_orders_for_campaign",
            side_effect=AppError(ErrorCode.RESOURCE_BUSY, "transient failure"),
        ):
            first = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert first["__isError"] is True
        assert first["errorCode"] == ErrorCode.RESOURCE_BUSY
        # The failed attempt releases its claim so the retry can re-claim; inert membership + guard remain durable.
        claimed = campaigns_table.get_item(Key={"profileId": self._PROFILE_ID, "campaignId": self._CAMPAIGN_ID}).get(
            "Item"
        )
        assert claimed is not None and "deletionPending" not in claimed
        assert (
            unit_campaigns_table.get_item(
                Key=unit_campaign_models.membership_key(self._UNIT_CAMPAIGN_ID, self._PROFILE_ID)
            ).get("Item")
            is not None
        )
        assert (
            unit_campaigns_table.get_item(Key=unit_campaign_models.guard_key(self._CAMPAIGN_ID)).get("Item") is not None
        )

        second = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)
        assert second["deletedCount"] == 1 and second["claimToken"]
        assert (
            unit_campaigns_table.get_item(
                Key=unit_campaign_models.membership_key(self._UNIT_CAMPAIGN_ID, self._PROFILE_ID)
            ).get("Item")
            is None
        )
        assert unit_campaigns_table.get_item(Key=unit_campaign_models.guard_key(self._CAMPAIGN_ID)).get("Item") is None

    def test_total_row_without_membership_row_keeps_unit_campaign_in_scope(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        """A SHOW_AND_SELL_TOTAL candidate keeps its Unit Campaign in scope even with no membership row."""
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        unit_campaigns_table.put_item(
            Item=show_and_sell_finalization_models.build_total_row(
                campaign_id=self._CAMPAIGN_ID,
                profile_id=self._PROFILE_ID,
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                approved_amount_cents=900,
                version=1,
                updated_at=self._NOW,
            )
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert orders_table.get_item(Key={"campaignId": self._CAMPAIGN_ID, "orderId": "ORDER#preflight-1"}).get("Item")

    def test_non_membership_candidates_do_not_block_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        patched_candidates = [
            {
                "sk": show_and_sell_finalization_models.SHOW_AND_SELL_TOTAL_SK,
                "campaignId": "CAMPAIGN#different-campaign",
                "unitCampaignId": "unit-campaign-other",
                "profileId": self._PROFILE_ID,
            },
            {
                "sk": show_and_sell_finalization_models.SHOW_AND_SELL_TOTAL_SK,
                "campaignId": self._CAMPAIGN_ID,
                "profileId": self._PROFILE_ID,
            },
            {
                "sk": "COMMITMENT#2026-10-10T09:00:00Z#unit-campaign-other#slot-1",
                "unitCampaignId": "unit-campaign-other",
                "profileId": self._PROFILE_ID,
            },
        ]
        with patch(
            "src.handlers.campaign_operations.unit_campaign_models.list_memberships_for_campaign",
            return_value=patched_candidates,
        ):
            result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["deletedCount"] == 1 and result["claimToken"]

    def test_unit_order_created_during_order_sweep_refuses_phase3_cleanup(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)

        def insert_late_unit_order(campaign_id: str, **_kwargs: Any) -> int:
            orders_table.put_item(
                Item={
                    "campaignId": campaign_id,
                    "orderId": "ORDER#late-unit",
                    "customerName": "Late Buyer",
                    "totalAmount": 10,
                    "unitCampaignId": self._UNIT_CAMPAIGN_ID,
                }
            )
            return 1

        with patch(
            "src.handlers.campaign_operations.delete_orders_for_campaign",
            side_effect=insert_late_unit_order,
        ):
            result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert (
            unit_campaigns_table.get_item(
                Key=unit_campaign_models.membership_key(self._UNIT_CAMPAIGN_ID, self._PROFILE_ID)
            ).get("Item")
            is not None
        )
        assert (
            unit_campaigns_table.get_item(Key=unit_campaign_models.guard_key(self._CAMPAIGN_ID)).get("Item") is not None
        )

    def test_event_signup_without_credit_refuses_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        show_and_sells_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        event_id = "show-sell-signup"
        show_and_sells_table.put_item(
            Item=show_and_sell_models.build_show_and_sell_item(
                show_and_sell_id=event_id,
                unit_id="unit-1",
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                location_name="Storefront",
                start_at="2026-10-10T09:00:00Z",
                end_at="2026-10-10T11:00:00Z",
                created_by_account_id="ACCOUNT#admin-1",
                now_iso=self._NOW,
            )
        )
        show_and_sells_table.put_item(
            Item=show_and_sell_models.build_show_and_sell_signup_item(
                event={"showAndSellId": event_id, "unitCampaignId": self._UNIT_CAMPAIGN_ID},
                slot_id="slot-1",
                profile_id=self._PROFILE_ID,
                campaign_id=self._CAMPAIGN_ID,
                signed_up_by_account_id=f"ACCOUNT#{self._OWNER_SUB}",
                now_iso=self._NOW,
            )
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)

    def test_zero_custody_allows_inert_cleanup_and_total_refuses_delete(
        self,
        profiles_table: Any,
        campaigns_table: Any,
        orders_table: Any,
        order_fulfillments_table: Any,
        unit_campaigns_table: Any,
        inventory_table: Any,
        lambda_context: Any,
    ) -> None:
        self._seed_campaign(profiles_table, campaigns_table, orders_table)
        self._seed_join(unit_campaigns_table, status=unit_campaign_models.MEMBERSHIP_STATUS_REMOVED)
        inventory_table.put_item(
            Item=inventory_models.build_scout_custody_balance_item(
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                product_id="PRODUCT#popcorn",
                profile_id=self._PROFILE_ID,
                campaign_id=self._CAMPAIGN_ID,
                with_scout_qty=0,
                now_iso=self._NOW,
            )
        )
        unit_campaigns_table.put_item(
            Item=show_and_sell_finalization_models.build_total_row(
                campaign_id=self._CAMPAIGN_ID,
                profile_id=self._PROFILE_ID,
                unit_campaign_id=self._UNIT_CAMPAIGN_ID,
                approved_amount_cents=1500,
                version=1,
                updated_at=self._NOW,
            )
        )

        result = delete_campaign_orders(self._event(self._CAMPAIGN_ID, self._OWNER_SUB), lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        self._assert_nothing_deleted(orders_table, campaigns_table, unit_campaigns_table)
