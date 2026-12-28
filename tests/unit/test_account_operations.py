"""Unit tests for account operations Lambda handler.

Updated for multi-table design (accounts table).
"""

import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict
from unittest.mock import MagicMock, patch

import boto3
import pytest
from botocore.exceptions import EndpointConnectionError

from src.utils.errors import AppError, ErrorCode


class TestDeleteMyAccount:
    """Tests for delete_my_account handler - comprehensive cascade deletion tests."""

    def test_delete_account_deletes_everything(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
        s3_bucket: Any,
    ) -> None:
        """Test that deleting account deletes user data (profiles, campaigns, orders, shares) while preserving catalogs."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        profiles_table = dynamodb.Table("kernelworx-profiles-v2-ue1-dev")
        campaigns_table = dynamodb.Table("kernelworx-campaigns-v2-ue1-dev")
        catalogs_table = dynamodb.Table("kernelworx-catalogs-ue1-dev")
        orders_table = dynamodb.Table("kernelworx-orders-v2-ue1-dev")
        shares_table = dynamodb.Table("kernelworx-shares-ue1-dev")
        invites_table = dynamodb.Table("kernelworx-invites-ue1-dev")

        account_id_key = f"ACCOUNT#{sample_account_id}"
        profile_id = "PROFILE#test-profile-123"
        campaign_id = "CAMPAIGN#test-campaign-123"
        catalog_id = "CATALOG#test-catalog-123"
        order_id = "ORDER#test-order-123"
        invite_code = "INVITE#test-invite-123"

        # 0. Put payment QR code in S3
        qr_key = f"payment-qr-codes/{sample_account_id}/venmo.png"
        s3_bucket.put_object(Bucket=os.environ["EXPORTS_BUCKET"], Key=qr_key, Body=b"fake-qr-code")

        # 0b. Put report objects in S3 (both prefixed and unprefixed)
        clean_profile_id = profile_id.replace("PROFILE#", "")
        s3_bucket.put_object(
            Bucket=os.environ["EXPORTS_BUCKET"],
            Key=f"reports/{profile_id}/c1/report.xlsx",
            Body=b"fake-report",
        )
        s3_bucket.put_object(
            Bucket=os.environ["EXPORTS_BUCKET"],
            Key=f"reports/{clean_profile_id}/c1/report.xlsx",
            Body=b"fake-report",
        )

        # 1. Create account
        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # 2. Create profile (owned by test account)
        profiles_table.put_item(
            Item={
                "ownerAccountId": account_id_key,
                "profileId": profile_id,
                "sellerName": "Test Scout",
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # 3. Create campaign (linked to profile)
        campaigns_table.put_item(
            Item={
                "profileId": profile_id,
                "campaignId": campaign_id,
                "campaignName": "Fall 2025",
                "catalogId": catalog_id,
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # 4. Create CATALOG (owned by test account) - THIS IS CRITICAL
        catalogs_table.put_item(
            Item={
                "catalogId": catalog_id,
                "ownerAccountId": account_id_key,
                "catalogName": "Test Catalog",
                "products": [{"productId": "PROD1", "name": "Popcorn", "price": Decimal("10.0")}],
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "isDeleted": False,
            }
        )

        # 5. Create order (linked to campaign)
        orders_table.put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": order_id,
                "profileId": profile_id,
                "customerName": "John Doe",
                "totalAmount": Decimal("10.0"),
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # 6. Create share (profile shared with another user)
        shares_table.put_item(
            Item={
                "profileId": profile_id,
                "targetAccountId": "ACCOUNT#other-user",
                "permissions": ["READ", "WRITE"],
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # 7. Create invite for the owned profile
        invites_table.put_item(
            Item={
                "inviteCode": invite_code,
                "profileId": profile_id,
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # 8. Create inbound share where the deleted account is the target
        shares_table.put_item(
            Item={
                "profileId": "PROFILE#shared-with-me",
                "targetAccountId": account_id_key,
                "permissions": ["READ"],
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # Verify all data exists before deletion
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is not None
        assert (
            profiles_table.get_item(Key={"ownerAccountId": account_id_key, "profileId": profile_id}).get("Item")
            is not None
        )
        assert (
            campaigns_table.get_item(Key={"profileId": profile_id, "campaignId": campaign_id}).get("Item") is not None
        )
        assert catalogs_table.get_item(Key={"catalogId": catalog_id}).get("Item") is not None
        assert orders_table.get_item(Key={"campaignId": campaign_id, "orderId": order_id}).get("Item") is not None
        assert (
            shares_table.get_item(Key={"profileId": profile_id, "targetAccountId": "ACCOUNT#other-user"}).get("Item")
            is not None
        )
        assert invites_table.get_item(Key={"inviteCode": invite_code}).get("Item") is not None
        assert (
            shares_table.get_item(Key={"profileId": "PROFILE#shared-with-me", "targetAccountId": account_id_key}).get(
                "Item"
            )
            is not None
        )

        # Mock Cognito client
        orig_boto_client = boto3.client
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.side_effect = lambda svc, **kwargs: (
                mock_cognito if svc == "cognito-idp" else orig_boto_client(svc, **kwargs)
            )
            mock_cognito.list_users.return_value = {"Users": [{"Username": "testuser@example.com"}]}

            # Execute delete
            event = {
                **appsync_event,
                "identity": {
                    "sub": sample_account_id,
                    "claims": {"cognito:groups": ["ADMIN"]},  # Add admin claim for the pseudo event
                },
            }

            result = delete_my_account(event, lambda_context)
            assert result is True

        # Verify EVERYTHING is deleted
        # 1. Account record should be gone
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is None

        # 2. Profile should be gone
        assert (
            profiles_table.get_item(Key={"ownerAccountId": account_id_key, "profileId": profile_id}).get("Item") is None
        )

        # 3. Campaign should be gone
        assert campaigns_table.get_item(Key={"profileId": profile_id, "campaignId": campaign_id}).get("Item") is None

        # 4. CATALOG should be preserved (never deleted or soft-deleted)
        catalog_item = catalogs_table.get_item(Key={"catalogId": catalog_id}).get("Item")
        assert catalog_item is not None, "Catalog should still exist"
        assert catalog_item.get("isDeleted") is not True, "Catalog must not be deleted or marked as deleted"

        # 5. Order should be gone
        assert orders_table.get_item(Key={"campaignId": campaign_id, "orderId": order_id}).get("Item") is None

        # 6. Outbound share should be gone (check all shares for the profile - should be empty)
        shares_response = shares_table.query(
            KeyConditionExpression="profileId = :pid",
            ExpressionAttributeValues={":pid": profile_id},
        )
        assert len(shares_response.get("Items", [])) == 0, "All shares should be deleted"

        # 7. Invite for the owned profile should be gone
        assert invites_table.get_item(Key={"inviteCode": invite_code}).get("Item") is None

        # 8. Inbound share where the deleted account was the target should be gone
        inbound_shares_response = shares_table.query(
            IndexName="targetAccountId-index",
            KeyConditionExpression="targetAccountId = :tid",
            ExpressionAttributeValues={":tid": account_id_key},
        )
        assert len(inbound_shares_response.get("Items", [])) == 0, "Inbound shares should be deleted"

        # 9. Verify Cognito deletion was called
        mock_cognito.admin_delete_user.assert_called_once_with(
            UserPoolId="us-east-1_test123", Username="testuser@example.com"
        )

        # 10. Verify S3 QR code was deleted
        s3_objects = s3_bucket.list_objects_v2(
            Bucket=os.environ["EXPORTS_BUCKET"], Prefix=f"payment-qr-codes/{sample_account_id}/"
        )
        assert "Contents" not in s3_objects or len(s3_objects["Contents"]) == 0

        # 11. Verify S3 reports were deleted for both prefixed and unprefixed keys
        s3_reports_prefixed = s3_bucket.list_objects_v2(
            Bucket=os.environ["EXPORTS_BUCKET"], Prefix=f"reports/{profile_id}/"
        )
        assert "Contents" not in s3_reports_prefixed or len(s3_reports_prefixed["Contents"]) == 0

        s3_reports_unprefixed = s3_bucket.list_objects_v2(
            Bucket=os.environ["EXPORTS_BUCKET"], Prefix=f"reports/{clean_profile_id}/"
        )
        assert "Contents" not in s3_reports_unprefixed or len(s3_reports_unprefixed["Contents"]) == 0

    def test_cannot_delete_another_users_account(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        another_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """Test that a user cannot delete another user's account by impersonation."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")

        account_id_key_1 = f"ACCOUNT#{sample_account_id}"
        account_id_key_2 = f"ACCOUNT#{another_account_id}"

        # Create both accounts
        accounts_table.put_item(
            Item={
                "accountId": account_id_key_1,
                "email": "user1@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        accounts_table.put_item(
            Item={
                "accountId": account_id_key_2,
                "email": "user2@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # Mock Cognito
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito
            mock_cognito.list_users.return_value = {"Users": [{"Username": "user1@example.com"}]}

            # Try to delete as user1 (should succeed for their own account)
            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            result = delete_my_account(event, lambda_context)
            assert result is True

            # Verify user1's account is deleted
            assert accounts_table.get_item(Key={"accountId": account_id_key_1}).get("Item") is None

            # Verify user2's account still exists (was not deleted)
            user2_item = accounts_table.get_item(Key={"accountId": account_id_key_2}).get("Item")
            assert user2_item is not None
            assert user2_item["email"] == "user2@example.com"

    def test_delete_account_with_multiple_profiles(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
        s3_bucket: Any,
    ) -> None:
        """Test deleting account with multiple profiles/campaigns/orders."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        profiles_table = dynamodb.Table("kernelworx-profiles-v2-ue1-dev")
        campaigns_table = dynamodb.Table("kernelworx-campaigns-v2-ue1-dev")
        orders_table = dynamodb.Table("kernelworx-orders-v2-ue1-dev")
        catalogs_table = dynamodb.Table("kernelworx-catalogs-ue1-dev")

        account_id_key = f"ACCOUNT#{sample_account_id}"

        # Create account
        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # Create 3 profiles with campaigns and orders
        for i in range(3):
            profile_id = f"PROFILE#profile-{i}"
            campaign_id = f"CAMPAIGN#campaign-{i}"
            catalog_id = f"CATALOG#catalog-{i}"
            order_id = f"ORDER#order-{i}"

            # Profile
            profiles_table.put_item(
                Item={
                    "ownerAccountId": account_id_key,
                    "profileId": profile_id,
                    "sellerName": f"Scout {i}",
                    "createdAt": datetime.now(timezone.utc).isoformat(),
                }
            )

            # Campaign
            campaigns_table.put_item(
                Item={
                    "profileId": profile_id,
                    "campaignId": campaign_id,
                    "campaignName": f"Campaign {i}",
                    "catalogId": catalog_id,
                    "createdAt": datetime.now(timezone.utc).isoformat(),
                }
            )

            # Catalog
            catalogs_table.put_item(
                Item={
                    "catalogId": catalog_id,
                    "ownerAccountId": account_id_key,
                    "catalogName": f"Catalog {i}",
                    "createdAt": datetime.now(timezone.utc).isoformat(),
                    "isDeleted": False,
                }
            )

            # Order
            orders_table.put_item(
                Item={
                    "campaignId": campaign_id,
                    "orderId": order_id,
                    "profileId": profile_id,
                    "customerName": f"Customer {i}",
                    "totalAmount": Decimal("10.0") * (i + 1),
                    "createdAt": datetime.now(timezone.utc).isoformat(),
                }
            )

            # S3 Report
            s3_bucket.put_object(
                Bucket=os.environ["EXPORTS_BUCKET"],
                Key=f"reports/{profile_id}/export.xlsx",
                Body=b"fake-report",
            )

        # Verify all items exist
        profiles_response = profiles_table.scan(
            FilterExpression="ownerAccountId = :owner", ExpressionAttributeValues={":owner": account_id_key}
        )
        assert len(profiles_response["Items"]) == 3

        campaigns_response = campaigns_table.scan()
        assert len(campaigns_response["Items"]) == 3

        orders_response = orders_table.scan()
        assert len(orders_response["Items"]) == 3

        catalogs_response = catalogs_table.scan(
            FilterExpression="ownerAccountId = :owner", ExpressionAttributeValues={":owner": account_id_key}
        )
        assert len(catalogs_response["Items"]) == 3

        # Mock Cognito and delete
        orig_boto_client = boto3.client
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.side_effect = lambda svc, **kwargs: (
                mock_cognito if svc == "cognito-idp" else orig_boto_client(svc, **kwargs)
            )
            mock_cognito.list_users.return_value = {"Users": [{"Username": "testuser@example.com"}]}

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            result = delete_my_account(event, lambda_context)
            assert result is True

        # Verify everything is gone
        profiles_response = profiles_table.scan()
        assert len(profiles_response["Items"]) == 0

        campaigns_response = campaigns_table.scan()
        assert len(campaigns_response["Items"]) == 0

        orders_response = orders_table.scan()
        assert len(orders_response["Items"]) == 0

        # Catalogs are preserved and should not be deleted
        catalogs_response = catalogs_table.scan()
        assert len(catalogs_response["Items"]) == 3
        for catalog in catalogs_response["Items"]:
            assert catalog.get("isDeleted") is not True

        # S3 reports should be deleted for all profiles
        for i in range(3):
            s3_reports = s3_bucket.list_objects_v2(
                Bucket=os.environ["EXPORTS_BUCKET"], Prefix=f"reports/PROFILE#profile-{i}/"
            )
            assert "Contents" not in s3_reports or len(s3_reports["Contents"]) == 0

    def test_delete_account_with_no_data(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """Test deleting account with no associated data (clean account)."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")

        account_id_key = f"ACCOUNT#{sample_account_id}"

        # Create account only
        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # Mock Cognito
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito
            mock_cognito.list_users.return_value = {"Users": [{"Username": "testuser@example.com"}]}

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            result = delete_my_account(event, lambda_context)
            assert result is True

        # Verify account is deleted
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is None

        # Verify Cognito deletion was called
        mock_cognito.admin_delete_user.assert_called_once()

    def test_delete_account_cognito_user_not_found(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """Test deletion succeeds even if user not found in Cognito."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")

        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # Mock Cognito - user not found
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito

            # Simulate user not found in list_users
            mock_cognito.list_users.return_value = {"Users": []}

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            # Should not raise error - just log warning
            result = delete_my_account(event, lambda_context)
            assert result is True

        # Account should still be deleted from DynamoDB
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is None

    def test_delete_account_missing_identity(
        self,
        lambda_context: Any,
    ) -> None:
        """Test deletion fails with UNAUTHORIZED if caller identity is missing entirely."""
        from src.handlers.account_operations import delete_my_account

        result = delete_my_account({}, lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED
        assert "Caller identity is required" in result["message"]

    def test_delete_account_null_identity(
        self,
        lambda_context: Any,
    ) -> None:
        """Test deletion fails with UNAUTHORIZED if identity is None."""
        from src.handlers.account_operations import delete_my_account

        result = delete_my_account({"identity": None}, lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED
        assert "Caller identity is required" in result["message"]

    def test_delete_account_missing_sub_claim(
        self,
        lambda_context: Any,
    ) -> None:
        """Test deletion fails with UNAUTHORIZED if identity lacks sub claim."""
        from src.handlers.account_operations import delete_my_account

        result = delete_my_account({"identity": {"username": "test-user"}}, lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED
        assert "Caller identity is required" in result["message"]

    def test_delete_account_empty_sub_claim(
        self,
        lambda_context: Any,
    ) -> None:
        """Test deletion fails with UNAUTHORIZED if identity sub claim is empty."""
        from src.handlers.account_operations import delete_my_account

        result = delete_my_account({"identity": {"sub": ""}}, lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.UNAUTHORIZED
        assert "Caller identity is required" in result["message"]

    def test_delete_account_missing_user_pool_id(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """Test deletion fails if USER_POOL_ID is not configured."""
        from src.handlers.account_operations import delete_my_account

        # Don't set USER_POOL_ID
        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.delenv("USER_POOL_ID", raising=False)

        event = {
            **appsync_event,
            "identity": {"sub": sample_account_id},
        }

        result = delete_my_account(event, lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INTERNAL_ERROR
        assert "USER_POOL_ID not configured" in result["message"]

    def test_delete_account_cognito_client_error(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
        capsys: Any,
    ) -> None:
        """Test deletion handles Cognito client errors."""
        from botocore.exceptions import ClientError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")

        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # Mock Cognito - raise error
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito

            # Simulate Cognito error (not UserNotFoundException)
            error_response = {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}
            mock_cognito.list_users.side_effect = ClientError(error_response, "ListUsers")

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            result = delete_my_account(event, lambda_context)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR
            assert result["message"] == "Failed to delete account"
            assert "AccessDenied" not in result["message"]
            assert "ListUsers" not in result["message"]
            assert "Cognito" not in result["message"]

            captured = capsys.readouterr().out
            assert "Cognito lookup failed before deletion" in captured
            assert "AccessDenied" in captured
            assert "ListUsers" in captured
        # Account should NOT be deleted from DynamoDB if pre-check fails
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is not None

    def test_delete_account_cognito_admin_delete_error(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
        capsys: Any,
    ) -> None:
        """A non-transient Cognito admin_delete_user failure surfaces INTERNAL_ERROR naming the partial state."""
        from botocore.exceptions import ClientError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")

        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # Mock Cognito - list_users succeeds, admin_delete_user fails
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito

            # list_users returns a user
            mock_cognito.list_users.return_value = {
                "Users": [
                    {
                        "Username": "test-user",
                        "Attributes": [{"Name": "sub", "Value": sample_account_id}],
                    }
                ]
            }

            # admin_delete_user raises non-UserNotFoundException error
            error_response = {"Error": {"Code": "InternalError", "Message": "Internal error"}}
            mock_cognito.admin_delete_user.side_effect = ClientError(error_response, "AdminDeleteUser")

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            # The AppError is converted to an error payload by the decorator.
            result = delete_my_account(event, lambda_context)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR
            # The message must not promise a retry the code does not support,
            # and must not claim more than the code knows.
            assert "retry" not in result["message"]
            assert "complete the deletion manually in Cognito" in result["message"]
            assert "InternalError" not in result["message"]
            assert "AdminDeleteUser" not in result["message"]

            captured = capsys.readouterr().out
            assert "Account data swept but the Cognito delete did not report success" in captured
            assert '"account_id": "user-123-456"' in captured
            assert '"aws_error_code": "InternalError"' in captured
            # The failure is logged exactly once on this path.
            assert captured.count("the Cognito delete did not report success") == 1

        # The sweep ran to completion before the Cognito failure: user data is
        # gone while the Cognito user survives for the retry to remove.
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is None

    def test_delete_account_cognito_network_fault_keeps_the_partial_state_narration(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
        capsys: Any,
    ) -> None:
        """A non-ClientError network fault gets the same narration and typed error."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito
            mock_cognito.list_users.return_value = {
                "Users": [{"Username": "test-user", "Attributes": [{"Name": "sub", "Value": sample_account_id}]}]
            }
            mock_cognito.admin_delete_user.side_effect = EndpointConnectionError(endpoint_url="cognito")

            event = {**appsync_event, "identity": {"sub": sample_account_id}}
            result = delete_my_account(event, lambda_context)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR
            assert "retry" not in result["message"]
            assert "complete the deletion manually in Cognito" in result["message"]

            captured = capsys.readouterr().out
            assert "Account data swept but the Cognito delete did not report success" in captured
            assert '"account_id": "user-123-456"' in captured
            assert captured.count("the Cognito delete did not report success") == 1

    def test_delete_account_sweep_failure_keeps_account_attribution(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
        capsys: Any,
    ) -> None:
        """A data-sweep failure is logged with the account identity and leaves Cognito untouched."""
        from botocore.exceptions import ClientError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        with (
            patch("boto3.client") as mock_boto_client,
            patch("src.handlers.account_operations.delete_all_user_data") as mock_sweep,
        ):
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito
            mock_cognito.list_users.return_value = {
                "Users": [
                    {
                        "Username": "test-user",
                        "Attributes": [{"Name": "sub", "Value": sample_account_id}],
                    }
                ]
            }
            mock_sweep.side_effect = ClientError(
                {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "Throttled"}},
                "BatchWriteItem",
            )

            event = {**appsync_event, "identity": {"sub": sample_account_id}}
            result = delete_my_account(event, lambda_context)

            assert result["__isError"] is True
            # Message and code agree: a throttled sweep is the retryable case,
            # the same classification the sweep's own batch deletes get.
            assert result["errorCode"] == ErrorCode.RESOURCE_BUSY
            assert "Retry to complete the deletion" in result["message"]

            captured = capsys.readouterr().out
            assert "Data sweep failed before the Cognito delete" in captured
            assert '"account_id": "user-123-456"' in captured
            # The Cognito delete never ran: the sweep failed first.
            mock_cognito.admin_delete_user.assert_not_called()

    def test_delete_account_non_transient_sweep_failure_is_permanent(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
        capsys: Any,
    ) -> None:
        """A non-retryable sweep failure stays INTERNAL_ERROR and does not promise a retry."""
        from botocore.exceptions import ClientError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        with (
            patch("boto3.client") as mock_boto_client,
            patch("src.handlers.account_operations.delete_all_user_data") as mock_sweep,
        ):
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito
            mock_cognito.list_users.return_value = {
                "Users": [{"Username": "test-user", "Attributes": [{"Name": "sub", "Value": sample_account_id}]}]
            }
            mock_sweep.side_effect = ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "Denied"}},
                "Query",
            )

            event = {**appsync_event, "identity": {"sub": sample_account_id}}
            result = delete_my_account(event, lambda_context)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR
            assert result["message"] == "Failed to delete account data"
            assert "retry" not in result["message"]

            captured = capsys.readouterr().out
            assert "Data sweep failed before the Cognito delete" in captured
            assert '"account_id": "user-123-456"' in captured
            assert '"aws_error_code": "AccessDeniedException"' in captured

    def test_delete_account_cognito_lookup_throttle_is_retryable(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A lookup transient code that survives every retry is retryable RESOURCE_BUSY (#291)."""
        from botocore.exceptions import ClientError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito
            mock_cognito.list_users.side_effect = ClientError(
                {"Error": {"Code": "TooManyRequestsException", "Message": "Throttled"}},
                "ListUsers",
            )

            event = {**appsync_event, "identity": {"sub": sample_account_id}}

            with patch("time.sleep") as mock_sleep:
                result = delete_my_account(event, lambda_context)

                assert result["__isError"] is True
                # Message and code agree: the exhausted transient retry still
                # surfaces as retryable, with only the retry promising one.
                assert result["errorCode"] == ErrorCode.RESOURCE_BUSY
                assert result["message"] == "Failed to delete account. Retry to complete the deletion."
                assert mock_sleep.call_count == 2
                assert mock_cognito.list_users.call_count == 3

    def test_delete_account_cognito_lookup_transport_fault_is_retryable(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A BotoCoreError during the lookup is retryable, not a generic INTERNAL_ERROR.

        The lookup precedes the sweep, so a transport fault here has deleted
        nothing and a retry converges; without this the fault escapes to the
        decorator's generic path, which promises no retry.
        """
        from botocore.exceptions import BotoCoreError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito
            mock_cognito.list_users.side_effect = BotoCoreError()

            event = {**appsync_event, "identity": {"sub": sample_account_id}}

            with patch("time.sleep"):
                result = delete_my_account(event, lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.RESOURCE_BUSY
        assert "Retry" in result["message"]
        # The lookup failed, so the Cognito delete was never attempted.
        mock_cognito.admin_delete_user.assert_not_called()

    def test_delete_account_cognito_failure_then_retry_completes(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A Cognito failure after a successful sweep is a partial delete; a retry completes it.

        First attempt: user data is swept, the Cognito delete fails, and the
        caller gets the honest partial-state error. Second attempt: the sweep
        no-ops over the already-deleted rows and the Cognito delete succeeds,
        so the deletion completes cleanly.
        """
        from botocore.exceptions import ClientError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito
            mock_cognito.list_users.return_value = {
                "Users": [{"Username": "test-user", "Attributes": [{"Name": "sub", "Value": sample_account_id}]}]
            }
            mock_cognito.admin_delete_user.side_effect = [
                ClientError({"Error": {"Code": "InternalError", "Message": "Internal error"}}, "AdminDeleteUser"),
                {},
            ]

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            first = delete_my_account(event, lambda_context)

            assert first["__isError"] is True
            assert first["errorCode"] == ErrorCode.INTERNAL_ERROR
            # InternalError is permanent, so the message must not promise a retry.
            assert first["message"] == (
                "Account data was deleted but the Cognito user could not be confirmed deleted; "
                "complete the deletion manually in Cognito"
            )

            second = delete_my_account(event, lambda_context)

            assert second is True
            assert mock_cognito.admin_delete_user.call_count == 2

        # The retry completed the deletion: the account record is gone.
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is None

    def test_delete_account_unexpected_exception(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """Test deletion handles unexpected exceptions (covers lines 213-215)."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        # Mock Cognito
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito

            # Mock an unexpected exception type (not ClientError)
            mock_cognito.list_users.side_effect = RuntimeError("Unexpected error")

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            # Should catch and wrap as an INTERNAL_ERROR payload (lines 213-215)
            result = delete_my_account(event, lambda_context)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INTERNAL_ERROR
            assert "Failed to delete account" in result["message"]

    def test_delete_account_cognito_user_not_found_exception(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """Test deletion handles UserNotFoundException gracefully (covers line 171 inverse branch)."""
        from botocore.exceptions import ClientError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")

        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        # Mock Cognito - list_users succeeds, admin_delete_user fails with UserNotFoundException
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito

            # list_users returns a user
            mock_cognito.list_users.return_value = {
                "Users": [
                    {
                        "Username": "test-user",
                        "Attributes": [{"Name": "sub", "Value": sample_account_id}],
                    }
                ]
            }

            # admin_delete_user raises UserNotFoundException - should be swallowed (NOT re-raised)
            error_response = {"Error": {"Code": "UserNotFoundException", "Message": "User not found"}}
            mock_cognito.admin_delete_user.side_effect = ClientError(error_response, "AdminDeleteUser")

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            # Should succeed even though Cognito user wasn't found (already deleted)
            result = delete_my_account(event, lambda_context)

            assert result is True

    def test_delete_account_cognito_retry_success(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """Test transient Cognito errors are retried and succeed on subsequent attempt."""
        from botocore.exceptions import ClientError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito

            mock_cognito.list_users.return_value = {
                "Users": [{"Username": "test-user", "Attributes": [{"Name": "sub", "Value": sample_account_id}]}]
            }

            # First attempt fails with TooManyRequestsException, second succeeds
            throttle_error = ClientError(
                {"Error": {"Code": "TooManyRequestsException", "Message": "Throttled"}}, "AdminDeleteUser"
            )
            mock_cognito.admin_delete_user.side_effect = [throttle_error, {}]

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            with patch("time.sleep") as mock_sleep:
                result = delete_my_account(event, lambda_context)
                assert result is True
                assert mock_sleep.call_count == 1
                assert mock_cognito.admin_delete_user.call_count == 2

    def test_delete_account_cognito_retry_exhausted(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A throttled Cognito delete that exhausts every retry is retryable RESOURCE_BUSY (#291)."""
        from botocore.exceptions import ClientError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito

            mock_cognito.list_users.return_value = {
                "Users": [{"Username": "test-user", "Attributes": [{"Name": "sub", "Value": sample_account_id}]}]
            }

            # All attempts fail with TooManyRequestsException
            throttle_error = ClientError(
                {"Error": {"Code": "TooManyRequestsException", "Message": "Throttled"}}, "AdminDeleteUser"
            )
            mock_cognito.admin_delete_user.side_effect = throttle_error

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            with patch("time.sleep") as mock_sleep:
                result = delete_my_account(event, lambda_context)

                assert result["__isError"] is True
                # Message and code agree: throttling after retry exhaustion is
                # the retryable case, and only it promises a retry.
                assert result["errorCode"] == ErrorCode.RESOURCE_BUSY
                assert "retry to complete the deletion" in result["message"]
                assert "TooManyRequestsException" not in result["message"]
                assert "AdminDeleteUser" not in result["message"]
                assert mock_sleep.call_count == 2
                assert mock_cognito.admin_delete_user.call_count == 3

    def test_delete_account_cognito_lookup_retry_success(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """Test transient Cognito errors during user lookup are retried and succeed."""
        from botocore.exceptions import ClientError

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito

            throttle_error = ClientError(
                {"Error": {"Code": "TooManyRequestsException", "Message": "Throttled"}}, "ListUsers"
            )
            mock_cognito.list_users.side_effect = [
                throttle_error,
                {"Users": [{"Username": "test-user", "Attributes": [{"Name": "sub", "Value": sample_account_id}]}]},
            ]

            event = {
                **appsync_event,
                "identity": {"sub": sample_account_id},
            }

            with patch("time.sleep") as mock_sleep:
                result = delete_my_account(event, lambda_context)
                assert result is True
                assert mock_sleep.call_count == 1
                assert mock_cognito.list_users.call_count == 2

    def test_delete_user_s3_reports_missing_profile_id(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        monkeypatch: Any,
    ) -> None:
        """Test delete_user_s3_reports handles profiles missing profileId attribute."""
        from src.handlers.deletion_cascade import delete_user_s3_reports

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        account_id_key = f"ACCOUNT#{sample_account_id}"

        # A profile item missing profileId (or with None/empty) must be skipped.
        mock_logger = MagicMock()
        count = delete_user_s3_reports([{"ownerAccountId": account_id_key}], mock_logger)
        assert count == 0

    def test_delete_user_s3_reports_no_bucket(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        monkeypatch: Any,
    ) -> None:
        """Test delete_user_s3_reports returns 0 when EXPORTS_BUCKET is not set."""
        from src.handlers.deletion_cascade import delete_user_s3_reports

        monkeypatch.delenv("EXPORTS_BUCKET", raising=False)
        mock_logger = MagicMock()

        count = delete_user_s3_reports(
            [{"ownerAccountId": f"ACCOUNT#{sample_account_id}", "profileId": "p1"}], mock_logger
        )
        assert count == 0

    def test_delete_account_s3_reports_error_fails(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """Test delete_my_account fails when S3 report deletion raises AppError."""
        from src.handlers.account_operations import delete_my_account
        from src.utils.errors import AppError

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")
        monkeypatch.setenv("EXPORTS_BUCKET", "test-reports-bucket")

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        profiles_table = dynamodb.Table("kernelworx-profiles-v2-ue1-dev")
        account_id_key = f"ACCOUNT#{sample_account_id}"
        profile_id = "PROFILE#p-error-test"

        accounts_table.put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )
        profiles_table.put_item(
            Item={
                "ownerAccountId": account_id_key,
                "profileId": profile_id,
                "sellerName": "Test Scout",
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )

        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito
            mock_cognito.list_users.return_value = {"Users": [{"Username": "testuser@example.com"}]}

            with patch(
                "src.handlers.deletion_cascade._delete_s3_reports",
                side_effect=AppError(ErrorCode.INTERNAL_ERROR, "Failed to delete S3 reports"),
            ):
                event = {
                    **appsync_event,
                    "identity": {"sub": sample_account_id},
                }

                result = delete_my_account(event, lambda_context)
                assert result["__isError"] is True
                assert result["errorCode"] == ErrorCode.INTERNAL_ERROR

    def test_delete_user_s3_reports_versions_and_markers(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        monkeypatch: Any,
    ) -> None:
        """Test delete_user_s3_reports deletes versions and markers across prefixes."""
        from src.handlers.deletion_cascade import delete_user_s3_reports

        monkeypatch.setenv("EXPORTS_BUCKET", "test-reports-bucket")
        mock_s3 = MagicMock()
        mock_paginator = MagicMock()
        mock_paginator.paginate.return_value = [
            {
                "Versions": [
                    {"Key": "reports/PROFILE#p1/r1.xlsx", "VersionId": "v1"},
                    {"Key": "reports/PROFILE#p1/r2.xlsx", "VersionId": "v2"},
                ],
                "DeleteMarkers": [
                    {"Key": "reports/PROFILE#p1/r1.xlsx", "VersionId": "dm1"},
                ],
            }
        ]
        mock_s3.get_paginator.return_value = mock_paginator
        mock_logger = MagicMock()

        with patch("src.handlers.delete_profile_cascade.s3_client", mock_s3):
            count = delete_user_s3_reports([{"profileId": "PROFILE#p1"}], mock_logger)
            assert count >= 3
            mock_s3.delete_objects.assert_called()


class TestCognitoFilterValidation:
    """Tests for Cognito filter metacharacter validation on the self-service delete path (#124, #441)."""

    @pytest.mark.parametrize(
        "bad_sub", ['sub"quote', "sub\\backslash", "sub space"], ids=["quote", "backslash", "space"]
    )
    def test_delete_account_rejects_sub_with_filter_metachars(
        self,
        bad_sub: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A sub containing Cognito filter metacharacters is rejected before the ListUsers call."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito

            event = {**appsync_event, "identity": {"sub": bad_sub}}

            result = delete_my_account(event, lambda_context)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INVALID_INPUT
            mock_cognito.list_users.assert_not_called()
            mock_cognito.admin_delete_user.assert_not_called()

    def test_delete_account_rejects_oversized_sub_before_filter(
        self,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A sub longer than 256 chars is rejected by the validator before the ListUsers call (#124)."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.return_value = mock_cognito

            event = {**appsync_event, "identity": {"sub": "a" * 257}}

            result = delete_my_account(event, lambda_context)

            assert result["__isError"] is True
            assert result["errorCode"] == ErrorCode.INVALID_INPUT
            mock_cognito.list_users.assert_not_called()

    @pytest.mark.parametrize(
        "bad_sub",
        ['sub"quote', "sub\\backslash", "sub space", "a" * 257],
        ids=["quote", "backslash", "space", "oversized"],
    )
    def test_lookup_rejects_metachars_before_cognito(self, bad_sub: str) -> None:
        """_lookup_cognito_user_with_retry validates account_id before interpolating it into the filter."""
        from src.handlers.account_operations import _lookup_cognito_user_with_retry

        cognito = MagicMock()
        with pytest.raises(AppError) as exc_info:
            _lookup_cognito_user_with_retry(cognito, "us-east-1_test123", bad_sub)

        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
        cognito.list_users.assert_not_called()

    def test_lookup_normal_sub_builds_filter(self, sample_account_id: str) -> None:
        """A safe sub reaches Cognito and is interpolated into the ListUsers filter."""
        from src.handlers.account_operations import _lookup_cognito_user_with_retry

        cognito = MagicMock()
        cognito.list_users.return_value = {"Users": [{"Username": "testuser@example.com"}]}

        result = _lookup_cognito_user_with_retry(cognito, "us-east-1_test123", sample_account_id)

        assert result == "testuser@example.com"
        cognito.list_users.assert_called_once_with(
            UserPoolId="us-east-1_test123", Filter=f'sub = "{sample_account_id}"', Limit=1
        )


class TestDeleteAllUserData:
    """Tests for delete_all_user_data (deletion_cascade)."""

    def test_delete_all_user_data_prefixed(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        """delete_all_user_data normalizes ACCOUNT#-prefixed account ID."""
        from src.handlers.deletion_cascade import delete_all_user_data

        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        target_account_id = "11111111-1111-1111-1111-111111111111"
        accounts_table.put_item(
            Item={
                "accountId": f"ACCOUNT#{target_account_id}",
                "email": "target@example.com",
            }
        )

        delete_all_user_data(f"ACCOUNT#{target_account_id}")
        response = accounts_table.get_item(Key={"accountId": f"ACCOUNT#{target_account_id}"})
        assert "Item" not in response

    def test_delete_all_user_data_client_error(self, dynamodb_table: Any, s3_bucket: Any) -> None:
        """delete_all_user_data propagates ClientError on account delete."""
        from botocore.exceptions import ClientError

        from src.handlers.deletion_cascade import delete_all_user_data

        with patch("src.handlers.deletion_cascade.tables.accounts.delete_item") as mock_delete:
            mock_delete.side_effect = ClientError(
                {"Error": {"Code": "ResourceNotFoundException", "Message": "Table not found"}},
                "DeleteItem",
            )
            with pytest.raises(ClientError):
                delete_all_user_data("test-user")


class TestDeleteMyAccountUnitGrants:
    """Show & Sell slice 2: the unit-grant preflight gates delete_my_account.

    The sweep runs BEFORE any account data or Cognito user is deleted: a sole
    Unit Admin (adminCount <= 1) is refused with CONFLICT and zero records are
    deleted; a co-admin's grants are revoked atomically (grant deletes plus
    adminCount decrements) and the deletion proceeds normally.
    """

    def _seed_account_and_grant(self, sample_account_id: str, admin_count: int, version: int = 1) -> None:
        """Seed the account row, one UNIT_ADMIN grant row, and the unit's METADATA row."""
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        account_id_key = f"ACCOUNT#{sample_account_id}"

        dynamodb.Table("kernelworx-accounts-ue1-dev").put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )
        units_table = dynamodb.Table("kernelworx-units-ue1-dev")
        units_table.put_item(
            Item={
                "pk": "UNIT#u1",
                "sk": f"GRANT#{account_id_key}",
                "accountId": account_id_key,
                "unitId": "u1",
                "role": "UNIT_ADMIN",
            }
        )
        units_table.put_item(
            Item={
                "pk": "UNIT#u1",
                "sk": "METADATA",
                "adminCount": admin_count,
                "version": version,
            }
        )

    def test_sole_unit_admin_refuses_deletion(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A sole Unit Admin is refused with CONFLICT; zero records are deleted."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        account_id_key = f"ACCOUNT#{sample_account_id}"
        self._seed_account_and_grant(sample_account_id, admin_count=1, version=4)

        orig_boto_client = boto3.client
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.side_effect = lambda svc, **kwargs: (
                mock_cognito if svc == "cognito-idp" else orig_boto_client(svc, **kwargs)
            )
            mock_cognito.list_users.return_value = {"Users": [{"Username": "testuser@example.com"}]}

            event = {**appsync_event, "identity": {"sub": sample_account_id}}
            result = delete_my_account(event, lambda_context)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert "sole Unit Admin" in result["message"]
        # Zero records deleted: the account, the grant, and the metadata survive.
        mock_cognito.admin_delete_user.assert_not_called()
        accounts_table = boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-accounts-ue1-dev")
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is not None
        units_table = boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-units-ue1-dev")
        assert units_table.get_item(Key={"pk": "UNIT#u1", "sk": f"GRANT#{account_id_key}"}).get("Item") is not None
        meta = units_table.get_item(Key={"pk": "UNIT#u1", "sk": "METADATA"}).get("Item")
        assert meta is not None
        assert int(meta["adminCount"]) == 1
        assert int(meta["version"]) == 4

    def test_co_admin_grants_are_revoked_and_deletion_proceeds(
        self,
        dynamodb_table: Any,
        s3_bucket: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """adminCount > 1: the grants are revoked atomically and the deletion completes."""
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        account_id_key = f"ACCOUNT#{sample_account_id}"
        self._seed_account_and_grant(sample_account_id, admin_count=2, version=1)

        orig_boto_client = boto3.client
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.side_effect = lambda svc, **kwargs: (
                mock_cognito if svc == "cognito-idp" else orig_boto_client(svc, **kwargs)
            )
            mock_cognito.list_users.return_value = {"Users": [{"Username": "testuser@example.com"}]}

            event = {**appsync_event, "identity": {"sub": sample_account_id}}
            result = delete_my_account(event, lambda_context)

        assert result is True
        # The account and its data are gone ...
        accounts_table = boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-accounts-ue1-dev")
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is None
        # ... and the grant row was revoked with the metadata counter decremented.
        units_table = boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-units-ue1-dev")
        assert units_table.get_item(Key={"pk": "UNIT#u1", "sk": f"GRANT#{account_id_key}"}).get("Item") is None
        meta = units_table.get_item(Key={"pk": "UNIT#u1", "sk": "METADATA"}).get("Item")
        assert meta is not None
        assert int(meta["adminCount"]) == 1
        assert int(meta["version"]) == 2


class TestDeleteMyAccountDeletionPreflight:
    """The read-only deletion preflight gates delete_my_account on state.

    Every gate -- a sole Unit Admin, an ACTIVE Unit Campaign membership on an
    owned profile, the Slice 3C membership/custody guards, and a fulfillment-
    blocking order on an owned campaign -- runs BEFORE any account data or
    Cognito user is deleted: a CONFLICT refusal leaves zero records deleted.
    A transient DynamoDB fault in the gates or the grant sweep is retryable
    RESOURCE_BUSY; a permanent fault reaches the decorator's generic
    INTERNAL_ERROR path.
    """

    def _seed_account(self, sample_account_id: str) -> str:
        """Seed the account row and return its ACCOUNT# key."""
        account_id_key = f"ACCOUNT#{sample_account_id}"
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        dynamodb.Table("kernelworx-accounts-ue1-dev").put_item(
            Item={
                "accountId": account_id_key,
                "email": "test@example.com",
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
        )
        return account_id_key

    def _seed_owned_profile(self, account_id_key: str, profile_id: str) -> None:
        """Seed one profile owned by the account (the preflight walks owned profiles)."""
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        dynamodb.Table(os.environ["PROFILES_TABLE_NAME"]).put_item(
            Item={
                "ownerAccountId": account_id_key,
                "profileId": profile_id,
                "profileName": "Test Profile",
            }
        )

    def _seed_owned_campaign(self, account_id_key: str, profile_id: str, campaign_id: str) -> None:
        """Seed a campaign row on the owned profile (the preflight walks owned campaigns)."""
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        dynamodb.Table(os.environ["CAMPAIGNS_TABLE_NAME"]).put_item(
            Item={
                "profileId": profile_id,
                "campaignId": campaign_id,
                "campaignName": "Test Campaign",
                "campaignYear": 2024,
            }
        )

    def _run_deletion(
        self,
        appsync_event: Dict[str, Any],
        sample_account_id: str,
        lambda_context: Any,
        monkeypatch: Any,
    ) -> tuple[Any, MagicMock]:
        """Run delete_my_account with Cognito mocked; return (result, cognito mock).

        The pre-check's list_users finds the user, so the run reaches the
        preflight; ``admin_delete_user`` on the returned mock tells each test
        whether the Cognito delete was ever attempted.
        """
        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "kernelworx-accounts-ue1-dev")
        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")

        orig_boto_client = boto3.client
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.side_effect = lambda svc, **kwargs: (
                mock_cognito if svc == "cognito-idp" else orig_boto_client(svc, **kwargs)
            )
            mock_cognito.list_users.return_value = {"Users": [{"Username": "testuser@example.com"}]}
            event = {**appsync_event, "identity": {"sub": sample_account_id}}
            result = delete_my_account(event, lambda_context)
        return result, mock_cognito

    def _account_survives(self, account_id_key: str) -> None:
        """The account row is still there: the refusal deleted nothing."""
        accounts_table = boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-accounts-ue1-dev")
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is not None

    def test_active_unit_membership_on_profile_blocks(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """An ACTIVE unit-campaign membership on an owned profile refuses the deletion."""
        account_id_key = self._seed_account(sample_account_id)
        profile_id = "PROFILE#p1"
        self._seed_owned_profile(account_id_key, profile_id)
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        dynamodb.Table(os.environ["UNITS_TABLE_NAME"]).put_item(
            Item={
                "pk": f"UNIT#{profile_id}#uc-1",
                "sk": "CAMPAIGN#uc-1",
                "profileId": profile_id,
                "unitCampaignId": "uc-1",
                "status": "ACTIVE",
            }
        )

        result, mock_cognito = self._run_deletion(appsync_event, sample_account_id, lambda_context, monkeypatch)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert result["message"] == (
            "Cannot delete account while one of your profiles has an active Unit "
            "Campaign membership. Remove it from the Unit Campaign first."
        )
        mock_cognito.admin_delete_user.assert_not_called()
        self._account_survives(account_id_key)

    def test_campaign_unit_membership_guard_blocks(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """The campaign's CAMPAIGN_JOIN GUARD row refuses the deletion."""
        account_id_key = self._seed_account(sample_account_id)
        profile_id = "PROFILE#p1"
        campaign_id = "CAMPAIGN#c1"
        self._seed_owned_profile(account_id_key, profile_id)
        self._seed_owned_campaign(account_id_key, profile_id, campaign_id)
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        dynamodb.Table(os.environ["UNITS_TABLE_NAME"]).put_item(
            Item={
                "pk": f"CAMPAIGN_JOIN#{campaign_id}",
                "sk": "GUARD",
                "activeUnitCampaignId": "UC#unit-1#uc-1",
            }
        )

        result, mock_cognito = self._run_deletion(appsync_event, sample_account_id, lambda_context, monkeypatch)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert result["message"] == (
            "Cannot delete campaign while it has an active Unit Campaign membership. "
            "Remove it from the Unit Campaign first."
        )
        mock_cognito.admin_delete_user.assert_not_called()
        self._account_survives(account_id_key)

    def test_scout_custody_blocks(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """Scout custody of With Scout inventory for an owned campaign refuses."""
        account_id_key = self._seed_account(sample_account_id)
        profile_id = "PROFILE#p1"
        campaign_id = "CAMPAIGN#c1"
        self._seed_owned_profile(account_id_key, profile_id)
        self._seed_owned_campaign(account_id_key, profile_id, campaign_id)
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        dynamodb.Table(os.environ["UNIT_CAMPAIGN_LEDGER_TABLE_NAME"]).put_item(
            Item={
                "pk": "UC#unit-1#uc-1",
                "sk": f"CUSTODY#{campaign_id}",
                "profileId": profile_id,
                "campaignId": campaign_id,
                "withScoutQty": 2,
            }
        )

        result, mock_cognito = self._run_deletion(appsync_event, sample_account_id, lambda_context, monkeypatch)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert result["message"] == "Cannot delete campaign while the Scout still holds With Scout inventory custody."
        mock_cognito.admin_delete_user.assert_not_called()
        self._account_survives(account_id_key)

    def test_unit_linked_order_blocks(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """An order linked to a Unit Campaign on an owned campaign refuses."""
        account_id_key = self._seed_account(sample_account_id)
        profile_id = "PROFILE#p1"
        campaign_id = "CAMPAIGN#c1"
        self._seed_owned_profile(account_id_key, profile_id)
        self._seed_owned_campaign(account_id_key, profile_id, campaign_id)
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        dynamodb.Table(os.environ["ORDERS_TABLE_NAME"]).put_item(
            Item={
                "campaignId": campaign_id,
                "orderId": "ORDER#1",
                "unitCampaignId": "UC#unit-1#uc-1",
                "customerName": "Customer",
                "totalAmount": Decimal("10.0"),
            }
        )

        result, mock_cognito = self._run_deletion(appsync_event, sample_account_id, lambda_context, monkeypatch)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert result["message"] == (
            "Cannot delete account while one of your campaigns has orders linked to "
            "a Unit Campaign or with fulfillment history."
        )
        mock_cognito.admin_delete_user.assert_not_called()
        self._account_survives(account_id_key)

    def test_transient_preflight_fault_is_retryable(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A transient DynamoDB fault in the preflight reads is retryable RESOURCE_BUSY."""
        from botocore.exceptions import ClientError

        account_id_key = self._seed_account(sample_account_id)
        self._seed_owned_profile(account_id_key, "PROFILE#p1")

        with patch(
            "src.utils.unit_auth.query_all_items",
            side_effect=ClientError(
                {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow down"}},
                "Query",
            ),
        ):
            result, mock_cognito = self._run_deletion(appsync_event, sample_account_id, lambda_context, monkeypatch)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.RESOURCE_BUSY
        assert result["message"] == "Account deletion temporarily busy; retry"
        mock_cognito.admin_delete_user.assert_not_called()
        self._account_survives(account_id_key)

    def test_permanent_preflight_fault_is_internal_error(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A non-transient ClientError re-raises to the decorator's generic path."""
        from botocore.exceptions import ClientError

        account_id_key = self._seed_account(sample_account_id)
        self._seed_owned_profile(account_id_key, "PROFILE#p1")

        with patch(
            "src.utils.unit_auth.query_all_items",
            side_effect=ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "Query"),
        ):
            result, mock_cognito = self._run_deletion(appsync_event, sample_account_id, lambda_context, monkeypatch)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INTERNAL_ERROR
        assert result["message"] == "Failed to delete account"
        mock_cognito.admin_delete_user.assert_not_called()
        self._account_survives(account_id_key)

    def test_sweep_transient_fault_is_retryable(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A transient fault in the grant sweep -- after the read-only gates pass -- is retryable."""
        from botocore.exceptions import ClientError

        account_id_key = self._seed_account(sample_account_id)

        # The patched query feeds the two unit_auth reads in order: the
        # read-only sole-admin check (no grants) and then the grant sweep's
        # own re-read, which faults. The sweep wrapper maps it to RESOURCE_BUSY.
        with patch(
            "src.utils.unit_auth.query_all_items",
            side_effect=[
                [],
                ClientError(
                    {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow down"}},
                    "Query",
                ),
            ],
        ):
            result, mock_cognito = self._run_deletion(appsync_event, sample_account_id, lambda_context, monkeypatch)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.RESOURCE_BUSY
        assert result["message"] == "Account deletion temporarily busy; retry"
        mock_cognito.admin_delete_user.assert_not_called()
        self._account_survives(account_id_key)

    def test_sweep_permanent_fault_is_internal_error(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A non-transient fault in the grant sweep re-raises to the decorator's generic path."""
        from botocore.exceptions import ClientError

        account_id_key = self._seed_account(sample_account_id)

        with patch(
            "src.utils.unit_auth.query_all_items",
            side_effect=[
                [],
                ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "Query"),
            ],
        ):
            result, mock_cognito = self._run_deletion(appsync_event, sample_account_id, lambda_context, monkeypatch)

        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.INTERNAL_ERROR
        assert result["message"] == "Failed to delete account"
        mock_cognito.admin_delete_user.assert_not_called()
        self._account_survives(account_id_key)

    def test_campaign_row_without_id_is_skipped_and_deletion_completes(
        self,
        dynamodb_table: Any,
        s3_bucket: Any,
        sample_account_id: str,
        appsync_event: Dict[str, Any],
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        """A campaigns row without a campaignId is skipped; the valid one passes and the deletion completes."""
        account_id_key = self._seed_account(sample_account_id)
        profile_id = "PROFILE#p1"
        self._seed_owned_profile(account_id_key, profile_id)

        with patch(
            "src.handlers.account_operations.query_all_items",
            return_value=[
                {"profileId": profile_id},
                {"profileId": profile_id, "campaignId": "CAMPAIGN#c1"},
            ],
        ):
            result, mock_cognito = self._run_deletion(appsync_event, sample_account_id, lambda_context, monkeypatch)

        assert result is True
        # The account row is gone: the sweep, the cascade, and the Cognito delete ran.
        accounts_table = boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-accounts-ue1-dev")
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is None
        mock_cognito.admin_delete_user.assert_called_once()
