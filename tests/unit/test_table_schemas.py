"""Tests for DynamoDB table schema definitions."""

import pytest

from tests.unit.table_schemas import (
    TABLE_NAMES,
    create_accounts_table_schema,
    create_all_tables,
    create_campaigns_table_schema,
    create_catalogs_table_schema,
    create_invites_table_schema,
    create_orders_table_schema,
    create_profiles_table_schema,
    create_public_order_throttles_table_schema,
    create_shares_table_schema,
    create_unit_campaign_ledger_table_schema,
    create_units_table_schema,
    get_all_table_schemas,
)


class TestAccountsTableSchema:
    """Tests for accounts table schema."""

    def test_table_name(self):
        """Schema has correct table name."""
        schema = create_accounts_table_schema()
        assert schema["TableName"] == "kernelworx-accounts-ue1-dev"

    def test_key_schema(self):
        """Schema has correct key structure."""
        schema = create_accounts_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "accountId", "KeyType": "HASH"},
        ]

    def test_has_email_index(self):
        """Schema includes email GSI."""
        schema = create_accounts_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "email-index" in gsi_names


class TestCatalogsTableSchema:
    """Tests for catalogs table schema."""

    def test_table_name(self):
        """Schema has correct table name."""
        schema = create_catalogs_table_schema()
        assert schema["TableName"] == "kernelworx-catalogs-ue1-dev"

    def test_key_schema(self):
        """Schema has correct key structure."""
        schema = create_catalogs_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "catalogId", "KeyType": "HASH"},
        ]

    def test_has_owner_and_public_indexes(self):
        """Schema includes owner and isPublic GSIs."""
        schema = create_catalogs_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "ownerAccountId-index" in gsi_names
        assert "isPublic-createdAt-index" in gsi_names


class TestProfilesTableSchema:
    """Tests for profiles V2 table schema."""

    def test_table_name(self):
        """Schema has correct table name."""
        schema = create_profiles_table_schema()
        assert schema["TableName"] == "kernelworx-profiles-v2-ue1-dev"

    def test_key_schema(self):
        """Schema has composite key (ownerAccountId, profileId)."""
        schema = create_profiles_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "ownerAccountId", "KeyType": "HASH"},
            {"AttributeName": "profileId", "KeyType": "RANGE"},
        ]

    def test_has_profile_id_index(self):
        """Schema includes profileId GSI."""
        schema = create_profiles_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "profileId-index" in gsi_names


class TestCampaignsTableSchema:
    """Tests for campaigns V2 table schema."""

    def test_table_name(self):
        """Schema has correct table name."""
        schema = create_campaigns_table_schema()
        assert schema["TableName"] == "kernelworx-campaigns-v2-ue1-dev"

    def test_key_schema(self):
        """Schema has composite key (profileId, campaignId)."""
        schema = create_campaigns_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "profileId", "KeyType": "HASH"},
            {"AttributeName": "campaignId", "KeyType": "RANGE"},
        ]

    def test_has_campaign_and_catalog_indexes(self):
        """Schema includes campaignId and catalogId GSIs."""
        schema = create_campaigns_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "campaignId-index" in gsi_names
        assert "catalogId-index" in gsi_names


class TestOrdersTableSchema:
    """Tests for orders V2 table schema."""

    def test_table_name(self):
        """Schema has correct table name."""
        schema = create_orders_table_schema()
        assert schema["TableName"] == "kernelworx-orders-v2-ue1-dev"

    def test_key_schema(self):
        """Schema has composite key (campaignId, orderId)."""
        schema = create_orders_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "campaignId", "KeyType": "HASH"},
            {"AttributeName": "orderId", "KeyType": "RANGE"},
        ]

    def test_has_order_index(self):
        """Schema includes orderId GSI and excludes dropped profileId-index."""
        schema = create_orders_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "orderId-index" in gsi_names
        assert "profileId-index" not in gsi_names
        assert "unitCampaignId-orderSortKey-index" in gsi_names


class TestSharesTableSchema:
    """Tests for shares table schema."""

    def test_table_name(self):
        """Schema has correct table name."""
        schema = create_shares_table_schema()
        assert schema["TableName"] == "kernelworx-shares-ue1-dev"

    def test_key_schema(self):
        """Schema has composite key (profileId, targetAccountId)."""
        schema = create_shares_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "profileId", "KeyType": "HASH"},
            {"AttributeName": "targetAccountId", "KeyType": "RANGE"},
        ]

    def test_has_target_account_index(self):
        """Schema includes targetAccountId GSI."""
        schema = create_shares_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "targetAccountId-index" in gsi_names


class TestInvitesTableSchema:
    """Tests for invites table schema."""

    def test_table_name(self):
        """Schema has correct table name."""
        schema = create_invites_table_schema()
        assert schema["TableName"] == "kernelworx-invites-ue1-dev"

    def test_key_schema(self):
        """Schema has simple key (inviteCode)."""
        schema = create_invites_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "inviteCode", "KeyType": "HASH"},
        ]

    def test_has_profile_id_index(self):
        """Schema includes profileId GSI."""
        schema = create_invites_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "profileId-index" in gsi_names


class TestUnitsTableSchema:
    """Tests for units table schema."""

    def test_table_name(self):
        """Schema has correct table name."""
        schema = create_units_table_schema()
        assert schema["TableName"] == "kernelworx-units-ue1-dev"

    def test_key_schema(self):
        """Schema has composite key (pk, sk)."""
        schema = create_units_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ]

    def test_has_all_indexes(self):
        """Schema includes all four GSIs."""
        schema = create_units_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "accountId-unitId-index" in gsi_names
        assert "metadataKey-createdAt-index" in gsi_names
        assert "catalogId-index" in gsi_names
        assert "profileId-unitCampaignId-index" in gsi_names


class TestUnitCampaignLedgerTableSchema:
    """Tests for unit-campaign ledger table schema."""

    def test_table_name(self):
        """Schema has correct table name."""
        schema = create_unit_campaign_ledger_table_schema()
        assert schema["TableName"] == "kernelworx-unit-campaign-ledger-ue1-dev"

    def test_key_schema(self):
        """Schema has composite key (pk, sk)."""
        schema = create_unit_campaign_ledger_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ]

    def test_has_profile_id_sk_index(self):
        """Schema includes the profileId-sk-index GSI."""
        schema = create_unit_campaign_ledger_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "profileId-sk-index" in gsi_names


class TestPublicOrderThrottlesTableSchema:
    """Tests for public order throttles table schema."""

    def test_table_name(self):
        """Schema has correct table name."""
        schema = create_public_order_throttles_table_schema()
        assert schema["TableName"] == "kernelworx-public-order-throttles-ue1-dev"

    def test_key_schema(self):
        """Schema has simple key (key)."""
        schema = create_public_order_throttles_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "key", "KeyType": "HASH"},
        ]

    def test_has_no_indexes(self):
        """Schema has no GSIs: the throttle is a blind keyed UpdateItem."""
        schema = create_public_order_throttles_table_schema()
        assert "GlobalSecondaryIndexes" not in schema


class TestGetAllTableSchemas:
    """Tests for get_all_table_schemas function."""

    def test_returns_all_ten_schemas(self):
        """Function returns all 10 table schemas."""
        schemas = get_all_table_schemas()
        assert len(schemas) == 10

    def test_all_schemas_have_table_name(self):
        """All schemas have a TableName key."""
        schemas = get_all_table_schemas()
        for schema in schemas:
            assert "TableName" in schema

    def test_all_schemas_have_key_schema(self):
        """All schemas have a KeySchema key."""
        schemas = get_all_table_schemas()
        for schema in schemas:
            assert "KeySchema" in schema

    def test_all_schemas_have_billing_mode(self):
        """All schemas have BillingMode set to PAY_PER_REQUEST."""
        schemas = get_all_table_schemas()
        for schema in schemas:
            assert schema["BillingMode"] == "PAY_PER_REQUEST"


class TestTableNames:
    """Tests for TABLE_NAMES constant."""

    def test_has_all_tables(self):
        """TABLE_NAMES includes all 10 tables."""
        expected_keys = {
            "accounts",
            "catalogs",
            "profiles",
            "campaigns",
            "orders",
            "shares",
            "invites",
            "units",
            "unit_campaign_ledger",
            "public_order_throttles",
        }
        assert set(TABLE_NAMES.keys()) == expected_keys

    def test_names_match_schemas(self):
        """TABLE_NAMES values match schema TableName values."""
        schemas = get_all_table_schemas()
        schema_table_names = {s["TableName"] for s in schemas}
        assert set(TABLE_NAMES.values()) == schema_table_names


class TestCreateAllTables:
    """Tests for create_all_tables function."""

    def test_creates_all_tables(self, aws_credentials, dynamodb_resource):
        """Function creates all 10 tables."""
        tables = create_all_tables(dynamodb_resource)
        assert len(tables) == 10

    def test_returns_dict_with_correct_keys(self, aws_credentials, dynamodb_resource):
        """Function returns dict with expected table keys."""
        tables = create_all_tables(dynamodb_resource)
        expected_keys = {
            "accounts",
            "catalogs",
            "profiles",
            "campaigns",
            "orders",
            "shares",
            "invites",
            "units",
            "unit_campaign_ledger",
            "public_order_throttles",
        }
        assert set(tables.keys()) == expected_keys

    def test_tables_are_accessible(self, aws_credentials, dynamodb_resource):
        """Created tables can be accessed."""
        tables = create_all_tables(dynamodb_resource)
        # Each table should have a table_name attribute
        for name, table in tables.items():
            assert table.table_name is not None


@pytest.fixture
def aws_credentials():
    """Set fake AWS credentials for moto."""
    import os

    os.environ["AWS_ACCESS_KEY_ID"] = "testing"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
    os.environ["AWS_SECURITY_TOKEN"] = "testing"
    os.environ["AWS_SESSION_TOKEN"] = "testing"
    os.environ["AWS_DEFAULT_REGION"] = "us-east-1"


@pytest.fixture
def dynamodb_resource(aws_credentials):
    """Create mocked DynamoDB resource."""
    import boto3
    from moto import mock_aws

    with mock_aws():
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        yield dynamodb
