from decimal import Decimal
from typing import Any, Dict

import boto3
import pytest

from src.handlers.campaign_reporting import get_unit_report
from src.utils.dynamodb import get_dynamodb_resource


class TestCampaignReportingBatchAuth:
    def test_get_unit_report_batches_authorization(
        self,
        dynamodb_table: Any,
        lambda_context: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        caller = "caller-account"
        other = "other-account"
        unit_campaign_key = "Pack#158#Springfield#IL#Fall#2024"
        catalog_id = "CATALOG#catalog-123"

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        profiles_table = dynamodb_table
        campaigns_table = dynamodb.Table("kernelworx-campaigns-v2-ue1-dev")
        orders_table = dynamodb.Table("kernelworx-orders-v2-ue1-dev")
        shares_table = dynamodb.Table("kernelworx-shares-ue1-dev")

        accessible_ids: list[str] = []

        for i in range(10):
            profile_id = f"PROFILE#owned-{i:03d}"
            profiles_table.put_item(
                Item={
                    "ownerAccountId": f"ACCOUNT#{caller}",
                    "profileId": profile_id,
                    "sellerName": f"Owned {i}",
                    "unitType": "Pack",
                    "unitNumber": 158,
                }
            )
            campaigns_table.put_item(
                Item={
                    "profileId": profile_id,
                    "campaignId": f"CAMPAIGN#owned-{i:03d}",
                    "campaignName": "Fall",
                    "campaignYear": 2024,
                    "catalogId": catalog_id,
                    "unitCampaignKey": unit_campaign_key,
                }
            )
            orders_table.put_item(
                Item={
                    "orderId": f"ORDER#owned-{i:03d}",
                    "campaignId": f"CAMPAIGN#owned-{i:03d}",
                    "profileId": profile_id,
                    "customerName": "Customer",
                    "orderDate": "2024-10-01T12:00:00Z",
                    "totalAmount": Decimal("10.00"),
                    "lineItems": [],
                }
            )
            accessible_ids.append(profile_id)

        for i in range(10):
            profile_id = f"PROFILE#shared-{i:03d}"
            profiles_table.put_item(
                Item={
                    "ownerAccountId": f"ACCOUNT#{other}",
                    "profileId": profile_id,
                    "sellerName": f"Shared {i}",
                    "unitType": "Pack",
                    "unitNumber": 158,
                }
            )
            campaigns_table.put_item(
                Item={
                    "profileId": profile_id,
                    "campaignId": f"CAMPAIGN#shared-{i:03d}",
                    "campaignName": "Fall",
                    "campaignYear": 2024,
                    "catalogId": catalog_id,
                    "unitCampaignKey": unit_campaign_key,
                }
            )
            shares_table.put_item(
                Item={
                    "profileId": profile_id,
                    "targetAccountId": f"ACCOUNT#{caller}",
                    "permissions": ["READ"],
                }
            )
            orders_table.put_item(
                Item={
                    "orderId": f"ORDER#shared-{i:03d}",
                    "campaignId": f"CAMPAIGN#shared-{i:03d}",
                    "profileId": profile_id,
                    "customerName": "Customer",
                    "orderDate": "2024-10-01T12:00:00Z",
                    "totalAmount": Decimal("10.00"),
                    "lineItems": [],
                }
            )
            accessible_ids.append(profile_id)

        for i in range(10):
            profile_id = f"PROFILE#denied-{i:03d}"
            profiles_table.put_item(
                Item={
                    "ownerAccountId": f"ACCOUNT#{other}",
                    "profileId": profile_id,
                    "sellerName": f"Denied {i}",
                    "unitType": "Pack",
                    "unitNumber": 158,
                }
            )
            campaigns_table.put_item(
                Item={
                    "profileId": profile_id,
                    "campaignId": f"CAMPAIGN#denied-{i:03d}",
                    "campaignName": "Fall",
                    "campaignYear": 2024,
                    "catalogId": catalog_id,
                    "unitCampaignKey": unit_campaign_key,
                }
            )

        resource = get_dynamodb_resource()
        original_batch_get_item = resource.batch_get_item
        batch_get_item_calls = 0

        def counted_batch_get_item(*args: Any, **kwargs: Any) -> Dict[str, Any]:
            nonlocal batch_get_item_calls
            batch_get_item_calls += 1
            return original_batch_get_item(*args, **kwargs)

        monkeypatch.setattr(resource, "batch_get_item", counted_batch_get_item)
        monkeypatch.setattr("src.utils.dynamodb.get_dynamodb_resource", lambda: resource)

        event = {
            "arguments": {
                "unitType": "Pack",
                "unitNumber": 158,
                "city": "Springfield",
                "state": "IL",
                "campaignName": "Fall",
                "campaignYear": 2024,
                "catalogId": catalog_id,
            },
            "identity": {"sub": caller},
        }

        result = get_unit_report(event, lambda_context)

        assert len(result["sellers"]) == 20
        assert result["totalOrders"] == 20
        assert result["totalSales"] == 200.0

        assert batch_get_item_calls == 2
