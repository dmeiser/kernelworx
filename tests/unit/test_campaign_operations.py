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
from src.utils.errors import AppError, ErrorCode
from src.utils.order_fulfillment_models import fulfillment_version_condition
from tests.unit.fixtures import batch_delete_table, unprocessed_batches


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

        assert result == {"deletedCount": 5}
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
                    ExpressionAttributeValues={":v": 1},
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

        assert second == {"deletedCount": 1}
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

        assert result == {"deletedCount": 1}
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

        assert second == {"deletedCount": 1}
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

        assert result == {"deletedCount": 1}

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

        with patch("src.handlers.campaign_operations.tables.orders.meta.client.delete_item") as mock_delete:
            error_response = {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "Throttled"}}
            mock_delete.side_effect = ClientError(error_response, "DeleteItem")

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

        assert result == {"deletedCount": 3}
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
        assert "ORDER#1 was fulfilled while its delete was in flight" in excinfo.value.message
        mock_logger.warning.assert_called_once()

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

    def test_bounded_query_fails_closed_on_unaddressable_row(self) -> None:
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
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1"},
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#2"},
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
        for call in mock_delete.call_args_list:
            assert call.kwargs == {"logger": mock_logger}
        mock_verify.assert_called_once_with(orders)
        mock_logger.info.assert_called_once()

    def test_an_order_another_path_already_removed_is_not_counted_as_deleted(self) -> None:
        orders = [
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1"},
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#2"},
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
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#1"},
            {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#2"},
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
