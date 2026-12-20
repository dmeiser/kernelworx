import os
from typing import Any, Generator
from unittest.mock import MagicMock, patch

import boto3
import pytest
from moto import mock_aws

from src.utils.dynamodb import (
    TableAccessor,
    _get_dynamodb,
    clear_all_overrides,
    override_table,
    reset_dynamodb_resource,
    reset_singleton,
    tables,
)
from tests.unit.table_schemas import (
    create_public_order_throttles_table_schema,
    create_unit_campaigns_table_schema,
    create_units_table_schema,
)


@pytest.fixture(autouse=True)
def reset_between_tests(aws_credentials: None) -> Generator[None, None, None]:
    table_env_vars = [
        "ACCOUNTS_TABLE_NAME",
        "PROFILES_TABLE_NAME",
        "CAMPAIGNS_TABLE_NAME",
        "ORDERS_TABLE_NAME",
        "SHARES_TABLE_NAME",
        "CATALOGS_TABLE_NAME",
        "INVITES_TABLE_NAME",
        "SHARED_CAMPAIGNS_TABLE_NAME",
        "UNITS_TABLE_NAME",
        "UNIT_CAMPAIGNS_TABLE_NAME",
        "PUBLIC_ORDER_THROTTLES_TABLE_NAME",
    ]
    original_values = {k: os.environ.get(k) for k in table_env_vars}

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

    for k, v in original_values.items():
        if v is not None:
            os.environ[k] = v
        elif k in os.environ:
            del os.environ[k]


class TestGetDynamoDB:
    def test_returns_dynamodb_resource(self, aws_credentials: None) -> None:
        with mock_aws():
            result = _get_dynamodb()
            assert result is not None
            assert hasattr(result, "Table")

    def test_uses_endpoint_override(self) -> None:
        reset_dynamodb_resource()
        with patch.dict(os.environ, {"DYNAMODB_ENDPOINT": "http://localhost:8000"}):
            with patch("boto3.resource") as mock_resource:
                mock_resource.return_value = MagicMock()
                _get_dynamodb()
                mock_resource.assert_called_once_with("dynamodb", endpoint_url="http://localhost:8000")


class TestTableAccessor:
    def test_is_singleton(self) -> None:
        accessor1 = TableAccessor()
        accessor2 = TableAccessor()
        assert accessor1 is accessor2

    def test_reset_singleton_creates_new_instance(self) -> None:
        accessor1 = TableAccessor()
        reset_singleton()
        accessor2 = TableAccessor()
        assert accessor1 is not accessor2


class TestTableProperties:
    def test_accounts_table_missing_env_raises(self, aws_credentials: None) -> None:
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'ACCOUNTS_TABLE_NAME' is not set"):
                _ = tables.accounts

    def test_accounts_table_custom_name(self, aws_credentials: None) -> None:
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
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'PROFILES_TABLE_NAME' is not set"):
                _ = tables.profiles

    def test_profiles_table_custom_name(self, aws_credentials: None) -> None:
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
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'CAMPAIGNS_TABLE_NAME' is not set"):
                _ = tables.campaigns

    def test_campaigns_table_custom_name(self, aws_credentials: None) -> None:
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
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'ORDERS_TABLE_NAME' is not set"):
                _ = tables.orders

    def test_orders_table_custom_name(self, aws_credentials: None) -> None:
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
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'SHARES_TABLE_NAME' is not set"):
                _ = tables.shares

    def test_shares_table_custom_name(self, aws_credentials: None) -> None:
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
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'CATALOGS_TABLE_NAME' is not set"):
                _ = tables.catalogs

    def test_catalogs_table_custom_name(self, aws_credentials: None) -> None:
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
        with mock_aws():
            with pytest.raises(ValueError, match="Required environment variable 'INVITES_TABLE_NAME' is not set"):
                _ = tables.invites

    def test_invites_table_custom_name(self, aws_credentials: None) -> None:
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

    def test_shared_campaigns_table_missing_env_raises(self, aws_credentials: None) -> None:
        with mock_aws():
            with pytest.raises(
                ValueError, match="Required environment variable 'SHARED_CAMPAIGNS_TABLE_NAME' is not set"
            ):
                _ = tables.shared_campaigns

    def test_shared_campaigns_table_custom_name(self, aws_credentials: None) -> None:
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            dynamodb.create_table(
                TableName="custom-shared-campaigns",
                KeySchema=[
                    {"AttributeName": "sharedCampaignCode", "KeyType": "HASH"},
                    {"AttributeName": "SK", "KeyType": "RANGE"},
                ],
                AttributeDefinitions=[
                    {"AttributeName": "sharedCampaignCode", "AttributeType": "S"},
                    {"AttributeName": "SK", "AttributeType": "S"},
                ],
                BillingMode="PAY_PER_REQUEST",
            )
            with patch.dict(os.environ, {"SHARED_CAMPAIGNS_TABLE_NAME": "custom-shared-campaigns"}):
                reset_singleton()
                table = tables.shared_campaigns
                assert table.name == "custom-shared-campaigns"


class TestShowAndSellTableAccessors:
    @pytest.mark.parametrize(
        ("accessor", "env_name"),
        [
            ("units", "UNITS_TABLE_NAME"),
            ("unit_campaigns", "UNIT_CAMPAIGNS_TABLE_NAME"),
            ("public_order_throttles", "PUBLIC_ORDER_THROTTLES_TABLE_NAME"),
        ],
    )
    def test_missing_env_raises(self, aws_credentials: None, accessor: str, env_name: str) -> None:
        with mock_aws():
            with pytest.raises(ValueError, match=f"Required environment variable '{env_name}' is not set"):
                _ = getattr(tables, accessor)

    @pytest.mark.parametrize(
        ("accessor", "env_name", "schema_factory", "custom_name"),
        [
            ("units", "UNITS_TABLE_NAME", create_units_table_schema, "custom-units"),
            (
                "unit_campaigns",
                "UNIT_CAMPAIGNS_TABLE_NAME",
                create_unit_campaigns_table_schema,
                "custom-unit-campaigns",
            ),
            (
                "public_order_throttles",
                "PUBLIC_ORDER_THROTTLES_TABLE_NAME",
                create_public_order_throttles_table_schema,
                "custom-throttles",
            ),
        ],
    )
    def test_custom_table_name(
        self,
        aws_credentials: None,
        accessor: str,
        env_name: str,
        schema_factory: Any,
        custom_name: str,
    ) -> None:
        with mock_aws():
            dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
            schema = schema_factory()
            schema["TableName"] = custom_name
            ttl = schema.pop("TimeToLiveSpecification", None)
            dynamodb.create_table(**schema)
            if ttl is not None:
                dynamodb.meta.client.update_time_to_live(TableName=custom_name, TimeToLiveSpecification=ttl)
            with patch.dict(os.environ, {env_name: custom_name}):
                reset_singleton()
                assert getattr(tables, accessor).name == custom_name

    def test_overrides_apply_to_new_tables(self) -> None:
        units = MagicMock()
        units.name = "mock-units"
        unit_campaigns = MagicMock()
        unit_campaigns.name = "mock-unit-campaigns"
        throttles = MagicMock()
        throttles.name = "mock-throttles"

        override_table("units", units)
        override_table("unit_campaigns", unit_campaigns)
        override_table("public_order_throttles", throttles)

        assert tables.units is units
        assert tables.unit_campaigns is unit_campaigns
        assert tables.public_order_throttles is throttles


class TestTableOverrides:
    def test_override_table_uses_override(self) -> None:
        mock_table = MagicMock()
        mock_table.name = "override-accounts"

        override_table("accounts", mock_table)
        result = tables.accounts
        assert result is mock_table
        assert result.name == "override-accounts"

    def test_override_table_with_none_clears_override(self, aws_credentials: None) -> None:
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
                assert tables.accounts.name == "custom-accounts"

    def test_clear_all_overrides(self) -> None:
        mock_table1 = MagicMock()
        mock_table2 = MagicMock()

        override_table("accounts", mock_table1)
        override_table("profiles", mock_table2)

        assert tables.accounts is mock_table1
        assert tables.profiles is mock_table2

        clear_all_overrides()

        from src.utils.dynamodb import _table_overrides

        assert len(_table_overrides) == 0

    def test_multiple_table_overrides(self) -> None:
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

    def test_override_orders_shares_catalogs_invites(self) -> None:
        mock_orders = MagicMock()
        mock_shares = MagicMock()
        mock_catalogs = MagicMock()
        mock_invites = MagicMock()
        mock_shared_campaigns = MagicMock()

        mock_orders.name = "mock-orders"
        mock_shares.name = "mock-shares"
        mock_catalogs.name = "mock-catalogs"
        mock_invites.name = "mock-invites"
        mock_shared_campaigns.name = "mock-shared-campaigns"

        override_table("orders", mock_orders)
        override_table("shares", mock_shares)
        override_table("catalogs", mock_catalogs)
        override_table("invites", mock_invites)
        override_table("shared_campaigns", mock_shared_campaigns)

        assert tables.orders.name == "mock-orders"
        assert tables.shares.name == "mock-shares"
        assert tables.catalogs.name == "mock-catalogs"
        assert tables.invites.name == "mock-invites"
        assert tables.shared_campaigns.name == "mock-shared-campaigns"
