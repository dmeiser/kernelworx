"""Tests for src/utils/dynamodb.py - centralized table access utilities."""

import os
from typing import Generator
from unittest.mock import MagicMock, patch

import boto3
import pytest
from moto import mock_aws

from src.utils.boto import DEFAULT_BOTO_CONFIG
from src.utils.dynamodb import (
    TableAccessor,
    _get_dynamodb,
    batch_get_chunked,
    clear_all_overrides,
    override_table,
    reset_dynamodb_resource,
    reset_singleton,
    tables,
)


@pytest.fixture(autouse=True)
def reset_between_tests(aws_credentials: None) -> Generator[None, None, None]:
    """Reset singleton, overrides, and cached DynamoDB resource between tests."""
    # Store original env vars
    table_env_vars = [
        "ACCOUNTS_TABLE_NAME",
        "PROFILES_TABLE_NAME",
        "CAMPAIGNS_TABLE_NAME",
        "ORDERS_TABLE_NAME",
        "SHARES_TABLE_NAME",
        "CATALOGS_TABLE_NAME",
        "INVITES_TABLE_NAME",
        "UNITS_TABLE_NAME",
        "UNIT_CAMPAIGN_LEDGER_TABLE_NAME",
        "PUBLIC_ORDER_THROTTLES_TABLE_NAME",
    ]
    original_values = {k: os.environ.get(k) for k in table_env_vars}

    # Clear table name env vars to test defaults
    for var in table_env_vars:
        if var in os.environ:
            del os.environ[var]

    clear_all_overrides()
    reset_singleton()
    reset_dynamodb_resource()
    yield
    clear_all_overrides()
    reset_singleton()
    reset_dynamodb_resource()

    # Restore original env vars
    for k, v in original_values.items():
        if v is not None:
            os.environ[k] = v
        elif k in os.environ:
            del os.environ[k]


class TestGetDynamoDB:
    """Tests for _get_dynamodb function."""

    def test_returns_dynamodb_resource(self, aws_credentials: None) -> None:
        """Test that _get_dynamodb returns a DynamoDB resource."""
        with mock_aws():
            result = _get_dynamodb()
            assert result is not None
            # Verify it's a DynamoDB resource by checking for a known attribute
            assert hasattr(result, "Table")

    def test_uses_endpoint_override(self) -> None:
        """Test that endpoint URL is used when set."""
        reset_dynamodb_resource()
        with patch.dict(os.environ, {"DYNAMODB_ENDPOINT": "http://localhost:8000"}):
            with patch("boto3.resource") as mock_resource:
                mock_resource.return_value = MagicMock()
                _get_dynamodb()
                mock_resource.assert_called_once_with(
                    "dynamodb", endpoint_url="http://localhost:8000", config=DEFAULT_BOTO_CONFIG
                )

    def test_carries_the_default_boto_config(self) -> None:
        """The resource is built with the shared bounded-socket config (SHOULD-2)."""
        reset_dynamodb_resource()
        with patch("boto3.resource") as mock_resource:
            mock_resource.return_value = MagicMock()
            _get_dynamodb()
            config = mock_resource.call_args.kwargs["config"]
            assert config is DEFAULT_BOTO_CONFIG
            assert config.connect_timeout == 3
            assert config.read_timeout == 5
            assert config.retries == {"total_max_attempts": 4, "mode": "standard"}


class TestTableAccessor:
    """Tests for TableAccessor class."""

    def test_is_singleton(self) -> None:
        """Test that TableAccessor is a singleton."""
        accessor1 = TableAccessor()
        accessor2 = TableAccessor()
        assert accessor1 is accessor2

    def test_reset_singleton_creates_new_instance(self) -> None:
        """Test that reset_singleton allows creation of new instance."""
        accessor1 = TableAccessor()
        reset_singleton()
        accessor2 = TableAccessor()
        assert accessor1 is not accessor2


class TestTableProperties:
    """Tests for individual table properties."""

    def test_accounts_table_missing_env_raises(self, aws_credentials: None) -> None:
        """Test accounts table raises ValueError when env var is missing."""
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'ACCOUNTS_TABLE_NAME' is not set"):
                _ = tables.accounts

    def test_accounts_table_custom_name(self, aws_credentials: None) -> None:
        """Test accounts table uses custom name from env."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-accounts",
                KeySchema=[{"AttributeName": "accountId", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "accountId", "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"ACCOUNTS_TABLE_NAME": "custom-accounts"}):
                reset_singleton()
                table = tables.accounts
                assert table.name == "custom-accounts"

    def test_profiles_table_missing_env_raises(self, aws_credentials: None) -> None:
        """Test profiles table raises ValueError when env var is missing."""
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'PROFILES_TABLE_NAME' is not set"):
                _ = tables.profiles

    def test_profiles_table_custom_name(self, aws_credentials: None) -> None:
        """Test profiles table uses custom name from env."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-profiles",
                KeySchema=[
                    {"AttributeName": "ownerAccountId", "KeyType": "HASH"},
                    {"AttributeName": "profileId", "KeyType": "RANGE"},
                ],
                AttributeDefinitions=[
                    {"AttributeName": "ownerAccountId", "AttributeType": "S"},
                    {"AttributeName": "profileId", "AttributeType": "S"},
                ],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"PROFILES_TABLE_NAME": "custom-profiles"}):
                reset_singleton()
                table = tables.profiles
                assert table.name == "custom-profiles"

    def test_campaigns_table_missing_env_raises(self, aws_credentials: None) -> None:
        """Test campaigns table raises ValueError when env var is missing."""
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'CAMPAIGNS_TABLE_NAME' is not set"):
                _ = tables.campaigns

    def test_campaigns_table_custom_name(self, aws_credentials: None) -> None:
        """Test campaigns table uses custom name from env."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-campaigns",
                KeySchema=[
                    {"AttributeName": "profileId", "KeyType": "HASH"},
                    {"AttributeName": "campaignId", "KeyType": "RANGE"},
                ],
                AttributeDefinitions=[
                    {"AttributeName": "profileId", "AttributeType": "S"},
                    {"AttributeName": "campaignId", "AttributeType": "S"},
                ],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"CAMPAIGNS_TABLE_NAME": "custom-campaigns"}):
                reset_singleton()
                table = tables.campaigns
                assert table.name == "custom-campaigns"

    def test_orders_table_missing_env_raises(self, aws_credentials: None) -> None:
        """Test orders table raises ValueError when env var is missing."""
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'ORDERS_TABLE_NAME' is not set"):
                _ = tables.orders

    def test_orders_table_custom_name(self, aws_credentials: None) -> None:
        """Test orders table uses custom name from env."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-orders",
                KeySchema=[
                    {"AttributeName": "campaignId", "KeyType": "HASH"},
                    {"AttributeName": "orderId", "KeyType": "RANGE"},
                ],
                AttributeDefinitions=[
                    {"AttributeName": "campaignId", "AttributeType": "S"},
                    {"AttributeName": "orderId", "AttributeType": "S"},
                ],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"ORDERS_TABLE_NAME": "custom-orders"}):
                reset_singleton()
                table = tables.orders
                assert table.name == "custom-orders"

    def test_shares_table_missing_env_raises(self, aws_credentials: None) -> None:
        """Test shares table raises ValueError when env var is missing."""
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'SHARES_TABLE_NAME' is not set"):
                _ = tables.shares

    def test_shares_table_custom_name(self, aws_credentials: None) -> None:
        """Test shares table uses custom name from env."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-shares",
                KeySchema=[
                    {"AttributeName": "profileId", "KeyType": "HASH"},
                    {"AttributeName": "targetAccountId", "KeyType": "RANGE"},
                ],
                AttributeDefinitions=[
                    {"AttributeName": "profileId", "AttributeType": "S"},
                    {"AttributeName": "targetAccountId", "AttributeType": "S"},
                ],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"SHARES_TABLE_NAME": "custom-shares"}):
                reset_singleton()
                table = tables.shares
                assert table.name == "custom-shares"

    def test_catalogs_table_missing_env_raises(self, aws_credentials: None) -> None:
        """Test catalogs table raises ValueError when env var is missing."""
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'CATALOGS_TABLE_NAME' is not set"):
                _ = tables.catalogs

    def test_catalogs_table_custom_name(self, aws_credentials: None) -> None:
        """Test catalogs table uses custom name from env."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-catalogs",
                KeySchema=[{"AttributeName": "catalogId", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "catalogId", "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"CATALOGS_TABLE_NAME": "custom-catalogs"}):
                reset_singleton()
                table = tables.catalogs
                assert table.name == "custom-catalogs"

    def test_invites_table_missing_env_raises(self, aws_credentials: None) -> None:
        """Test invites table raises ValueError when env var is missing."""
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'INVITES_TABLE_NAME' is not set"):
                _ = tables.invites

    def test_invites_table_custom_name(self, aws_credentials: None) -> None:
        """Test invites table uses custom name from env."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-invites",
                KeySchema=[{"AttributeName": "inviteCode", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "inviteCode", "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"INVITES_TABLE_NAME": "custom-invites"}):
                reset_singleton()
                table = tables.invites
                assert table.name == "custom-invites"

    def test_units_table_missing_env_raises(self, aws_credentials: None) -> None:
        """Test units table raises ValueError when env var is missing."""
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'UNITS_TABLE_NAME' is not set"):
                _ = tables.units

    def test_units_table_custom_name(self, aws_credentials: None) -> None:
        """Test units table uses custom name from env."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-units",
                KeySchema=[
                    {"AttributeName": "pk", "KeyType": "HASH"},
                    {"AttributeName": "sk", "KeyType": "RANGE"},
                ],
                AttributeDefinitions=[
                    {"AttributeName": "pk", "AttributeType": "S"},
                    {"AttributeName": "sk", "AttributeType": "S"},
                ],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"UNITS_TABLE_NAME": "custom-units"}):
                reset_singleton()
                table = tables.units
                assert table.name == "custom-units"

    def test_unit_campaign_ledger_table_missing_env_raises(self, aws_credentials: None) -> None:
        """Test unit_campaign_ledger table raises ValueError when env var is missing."""
        with mock_aws():
            with pytest.raises(
                ValueError, match="Required environment variable 'UNIT_CAMPAIGN_LEDGER_TABLE_NAME' is not set"
            ):
                _ = tables.unit_campaign_ledger

    def test_unit_campaign_ledger_table_custom_name(self, aws_credentials: None) -> None:
        """Test unit_campaign_ledger table uses custom name from env."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-ledger",
                KeySchema=[
                    {"AttributeName": "pk", "KeyType": "HASH"},
                    {"AttributeName": "sk", "KeyType": "RANGE"},
                ],
                AttributeDefinitions=[
                    {"AttributeName": "pk", "AttributeType": "S"},
                    {"AttributeName": "sk", "AttributeType": "S"},
                ],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"UNIT_CAMPAIGN_LEDGER_TABLE_NAME": "custom-ledger"}):
                reset_singleton()
                table = tables.unit_campaign_ledger
                assert table.name == "custom-ledger"

    def test_public_order_throttles_table_missing_env_raises(self, aws_credentials: None) -> None:
        """Test public_order_throttles table raises ValueError when env var is missing."""
        with mock_aws():
            with pytest.raises(
                ValueError, match="Required environment variable 'PUBLIC_ORDER_THROTTLES_TABLE_NAME' is not set"
            ):
                _ = tables.public_order_throttles

    def test_public_order_throttles_table_custom_name(self, aws_credentials: None) -> None:
        """Test public_order_throttles table uses custom name from env."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-throttles",
                KeySchema=[{"AttributeName": "key", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "key", "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"PUBLIC_ORDER_THROTTLES_TABLE_NAME": "custom-throttles"}):
                reset_singleton()
                table = tables.public_order_throttles
                assert table.name == "custom-throttles"


class TestTableOverrides:
    """Tests for table override functionality."""

    def test_override_table_uses_override(self) -> None:
        """Test that overriding a table returns the override."""
        mock_table = MagicMock()
        mock_table.name = "override-accounts"

        override_table("accounts", mock_table)
        result = tables.accounts
        assert result is mock_table
        assert result.name == "override-accounts"

    def test_override_table_with_none_clears_override(self, aws_credentials: None) -> None:
        """Test that setting override to None clears it."""
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-accounts",
                KeySchema=[{"AttributeName": "accountId", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "accountId", "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST",
            )

            mock_table = MagicMock()
            mock_table.name = "override"

            override_table("accounts", mock_table)
            assert tables.accounts.name == "override"

            with patch.dict(os.environ, {"ACCOUNTS_TABLE_NAME": "custom-accounts"}):
                reset_singleton()
                override_table("accounts", None)
                # Now it should use the real table from env
                assert tables.accounts.name == "custom-accounts"

    def test_clear_all_overrides(self) -> None:
        """Test that clear_all_overrides clears all overrides."""
        mock_table1 = MagicMock()
        mock_table2 = MagicMock()

        override_table("accounts", mock_table1)
        override_table("profiles", mock_table2)

        # Verify overrides are in place
        assert tables.accounts is mock_table1
        assert tables.profiles is mock_table2

        # Clear all
        clear_all_overrides()

        # Verify we can still access the properties (they'll hit real boto3 now)
        # Just verify the override is cleared by checking the dict is empty
        from src.utils.dynamodb import _table_overrides

        assert len(_table_overrides) == 0

    def test_multiple_table_overrides(self) -> None:
        """Test that multiple tables can be overridden independently."""
        mock_accounts = MagicMock()
        mock_accounts.name = "mock-accounts"
        mock_profiles = MagicMock()
        mock_profiles.name = "mock-profiles"
        mock_campaigns = MagicMock()
        mock_campaigns.name = "mock-campaigns"

        override_table("accounts", mock_accounts)
        override_table("profiles", mock_profiles)
        override_table("campaigns", mock_campaigns)

        assert tables.accounts.name == "mock-accounts"
        assert tables.profiles.name == "mock-profiles"
        assert tables.campaigns.name == "mock-campaigns"

    def test_override_orders_shares_catalogs_invites_rebuild_tables(self) -> None:
        """Test overriding orders, shares, catalogs, invites, and the rebuild tables."""
        mock_orders = MagicMock()
        mock_shares = MagicMock()
        mock_catalogs = MagicMock()
        mock_invites = MagicMock()
        mock_units = MagicMock()
        mock_ledger = MagicMock()
        mock_throttles = MagicMock()

        mock_orders.name = "mock-orders"
        mock_shares.name = "mock-shares"
        mock_catalogs.name = "mock-catalogs"
        mock_invites.name = "mock-invites"
        mock_units.name = "mock-units"
        mock_ledger.name = "mock-ledger"
        mock_throttles.name = "mock-throttles"

        override_table("orders", mock_orders)
        override_table("shares", mock_shares)
        override_table("catalogs", mock_catalogs)
        override_table("invites", mock_invites)
        override_table("units", mock_units)
        override_table("unit_campaign_ledger", mock_ledger)
        override_table("public_order_throttles", mock_throttles)

        assert tables.orders.name == "mock-orders"
        assert tables.shares.name == "mock-shares"
        assert tables.catalogs.name == "mock-catalogs"
        assert tables.invites.name == "mock-invites"
        assert tables.units.name == "mock-units"
        assert tables.unit_campaign_ledger.name == "mock-ledger"
        assert tables.public_order_throttles.name == "mock-throttles"


class TestBatchGetChunkedShortCircuit:
    """batch_get_chunked's empty-key short-circuit: no resource, no API call."""

    def test_empty_keys_makes_no_api_call(self) -> None:
        """An empty key list returns before the DynamoDB resource is resolved."""
        with patch("src.utils.dynamodb.get_dynamodb_resource") as mock_resource:
            batch_get_chunked("t", [], MagicMock())
        mock_resource.assert_not_called()
