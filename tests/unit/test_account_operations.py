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


class TestRestDeleteMyAccountAndUnitGuards:
    def _rest_event(self, path: str, sub: str) -> Dict[str, Any]:
        return {
            "httpMethod": "DELETE",
            "path": path,
            "headers": {"X-Requested-With": "fetch"},
            "requestContext": {
                "requestId": "req-del-1",
                "authorizer": {"claims": {"sub": sub, "token_use": "id", "mfa": False}},
            },
        }

    def test_rest_delete_blocks_sole_unit_admin_before_any_write(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        import json

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        units_table = dynamodb.Table("kernelworx-units-ue1-dev")
        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(Item={"accountId": account_id_key, "email": "admin@example.com"})
        units_table.put_item(Item={"pk": "UNIT#u1", "sk": "METADATA", "adminCount": 1, "version": 1})
        units_table.put_item(
            Item={"pk": "UNIT#u1", "sk": f"GRANT#{account_id_key}", "accountId": account_id_key, "unitId": "UNIT#u1"}
        )

        orig_boto_client = boto3.client
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.side_effect = lambda svc, **kwargs: (
                mock_cognito if svc == "cognito-idp" else orig_boto_client(svc, **kwargs)
            )
            mock_cognito.list_users.return_value = {"Users": [{"Username": "admin@example.com"}]}

            resp = delete_my_account(self._rest_event("/api/v1/account/delete", sample_account_id), lambda_context)

        assert resp["statusCode"] == 409
        body = json.loads(resp["body"])
        assert body["error"]["code"] == ErrorCode.CONFLICT
        assert body["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is not None
        mock_cognito.admin_delete_user.assert_not_called()

    def test_rest_delete_revokes_multi_admin_unit_grant_and_skips_orphans(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        lambda_context: Any,
        monkeypatch: Any,
        s3_bucket: Any,
    ) -> None:
        import json

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        units_table = dynamodb.Table("kernelworx-units-ue1-dev")
        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(Item={"accountId": account_id_key, "email": "admin@example.com"})
        units_table.put_item(Item={"pk": "UNIT#u2", "sk": "METADATA", "adminCount": 2, "version": 3})
        units_table.put_item(
            Item={"pk": "UNIT#u2", "sk": f"GRANT#{account_id_key}", "accountId": account_id_key, "unitId": "UNIT#u2"}
        )
        units_table.put_item(
            Item={
                "pk": "UNIT#u2",
                "sk": f"GRANT#DUP#{account_id_key}",
                "accountId": account_id_key,
                "unitId": "UNIT#u2",
            }
        )
        units_table.put_item(
            Item={
                "pk": "UNIT#orphan",
                "sk": f"GRANT#{account_id_key}",
                "accountId": account_id_key,
                "unitId": "UNIT#orphan",
            }
        )

        orig_boto_client = boto3.client
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.side_effect = lambda svc, **kwargs: (
                mock_cognito if svc == "cognito-idp" else orig_boto_client(svc, **kwargs)
            )
            mock_cognito.list_users.return_value = {"Users": [{"Username": "admin@example.com"}]}

            resp = delete_my_account(self._rest_event("/api/ui/account/delete", sample_account_id), lambda_context)

        assert resp["statusCode"] == 200
        assert json.loads(resp["body"]) == {"deleted": True}
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is None
        assert units_table.get_item(Key={"pk": "UNIT#u2", "sk": f"GRANT#{account_id_key}"}).get("Item") is None
        metadata = units_table.get_item(Key={"pk": "UNIT#u2", "sk": "METADATA"}).get("Item")
        assert metadata is not None
        assert int(metadata["adminCount"]) == 1
        assert int(metadata["version"]) == 4
        mock_cognito.admin_delete_user.assert_called_once()

    def test_rest_delete_skips_stale_gsi_entry_without_canonical_grant(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        lambda_context: Any,
        monkeypatch: Any,
        s3_bucket: Any,
    ) -> None:
        import json

        from src.handlers.account_operations import delete_my_account
        from src.handlers.deletion_cascade import _unique_unit_ids

        assert _unique_unit_ids([{"unitId": ""}, {"unitId": "UNIT#a"}, {"unitId": "a"}]) == [("UNIT#a", "UNIT#a")]

        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        units_table = dynamodb.Table("kernelworx-units-ue1-dev")
        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(Item={"accountId": account_id_key, "email": "admin@example.com"})
        units_table.put_item(Item={"pk": "UNIT#stale", "sk": "METADATA", "adminCount": 1, "version": 1})
        # Non-canonical GSI row simulates an already-deleted canonical grant projection.
        units_table.put_item(
            Item={
                "pk": "UNIT#stale",
                "sk": f"GRANT#DUP#{account_id_key}",
                "accountId": account_id_key,
                "unitId": "UNIT#stale",
            }
        )

        orig_boto_client = boto3.client
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.side_effect = lambda svc, **kwargs: (
                mock_cognito if svc == "cognito-idp" else orig_boto_client(svc, **kwargs)
            )
            mock_cognito.list_users.return_value = {"Users": [{"Username": "admin@example.com"}]}

            resp = delete_my_account(self._rest_event("/api/v1/account/delete", sample_account_id), lambda_context)

        assert resp["statusCode"] == 200
        assert json.loads(resp["body"]) == {"deleted": True}
        assert int(units_table.get_item(Key={"pk": "UNIT#stale", "sk": "METADATA"})["Item"]["adminCount"]) == 1
        mock_cognito.admin_delete_user.assert_called_once()

    def test_rest_delete_blocked_by_custody_does_not_revoke_multi_admin_grants(
        self,
        dynamodb_table: Any,
        sample_account_id: str,
        lambda_context: Any,
        monkeypatch: Any,
    ) -> None:
        import json

        from src.handlers.account_operations import delete_my_account

        monkeypatch.setenv("USER_POOL_ID", "us-east-1_test123")
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        accounts_table = dynamodb.Table("kernelworx-accounts-ue1-dev")
        profiles_table = dynamodb.Table("kernelworx-profiles-v2-ue1-dev")
        units_table = dynamodb.Table("kernelworx-units-ue1-dev")
        ledger_table = dynamodb.Table("kernelworx-unit-campaign-ledger-ue1-dev")
        account_id_key = f"ACCOUNT#{sample_account_id}"

        accounts_table.put_item(Item={"accountId": account_id_key, "email": "admin@example.com"})
        profiles_table.put_item(
            Item={"ownerAccountId": account_id_key, "profileId": "PROFILE#scout-1", "sellerName": "Scout"}
        )
        units_table.put_item(Item={"pk": "UNIT#u-multi", "sk": "METADATA", "adminCount": 2, "version": 1})
        units_table.put_item(
            Item={
                "pk": "UNIT#u-multi",
                "sk": f"GRANT#{account_id_key}",
                "accountId": account_id_key,
                "unitId": "UNIT#u-multi",
            }
        )
        ledger_table.put_item(
            Item={
                "pk": "UC#1",
                "sk": "CUSTODY#PROFILE#scout-1#0",
                "profileId": "PROFILE#scout-1",
                "withScoutQty": 3,
            }
        )

        orig_boto_client = boto3.client
        with patch("boto3.client") as mock_boto_client:
            mock_cognito = MagicMock()
            mock_boto_client.side_effect = lambda svc, **kwargs: (
                mock_cognito if svc == "cognito-idp" else orig_boto_client(svc, **kwargs)
            )
            mock_cognito.list_users.return_value = {"Users": [{"Username": "admin@example.com"}]}

            resp = delete_my_account(self._rest_event("/api/v1/account/delete", sample_account_id), lambda_context)

        assert resp["statusCode"] == 409
        assert "custody" in json.loads(resp["body"])["error"]["message"]
        assert units_table.get_item(Key={"pk": "UNIT#u-multi", "sk": f"GRANT#{account_id_key}"}).get("Item") is not None
        assert int(units_table.get_item(Key={"pk": "UNIT#u-multi", "sk": "METADATA"})["Item"]["adminCount"]) == 2
        assert accounts_table.get_item(Key={"accountId": account_id_key}).get("Item") is not None
        mock_cognito.admin_delete_user.assert_not_called()
