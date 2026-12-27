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
from tests.unit.test_edge_security import TF_APP, load_hcl, resources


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

    def test_public_index_uses_is_public_str_attribute(self):
        schema = create_catalogs_table_schema()
        attr_types = {a["AttributeName"]: a["AttributeType"] for a in schema["AttributeDefinitions"]}
        assert attr_types["isPublicStr"] == "S"
        assert "isPublic" not in attr_types
        gsi_map = {gsi["IndexName"]: gsi for gsi in schema["GlobalSecondaryIndexes"]}
        assert gsi_map["isPublic-createdAt-index"]["KeySchema"] == [
            {"AttributeName": "isPublicStr", "KeyType": "HASH"},
            {"AttributeName": "createdAt", "KeyType": "RANGE"},
        ]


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
        assert "profileId-createdAt-index" in gsi_names
        assert "unitCampaignKey-index" not in gsi_names

    def test_profile_created_at_index_and_attributes(self):
        schema = create_campaigns_table_schema()
        attr_types = {a["AttributeName"]: a["AttributeType"] for a in schema["AttributeDefinitions"]}
        assert attr_types["createdAt"] == "S"
        assert "unitCampaignKey" not in attr_types
        gsi_map = {gsi["IndexName"]: gsi for gsi in schema["GlobalSecondaryIndexes"]}
        assert gsi_map["profileId-createdAt-index"]["KeySchema"] == [
            {"AttributeName": "profileId", "KeyType": "HASH"},
            {"AttributeName": "createdAt", "KeyType": "RANGE"},
        ]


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
        schema = create_orders_table_schema()
        gsi_map = {gsi["IndexName"]: gsi for gsi in schema["GlobalSecondaryIndexes"]}
        assert "orderId-index" in gsi_map
        assert "profileId-index" not in gsi_map
        assert gsi_map["unitCampaignId-orderSortKey-index"]["KeySchema"] == [
            {"AttributeName": "unitCampaignId", "KeyType": "HASH"},
            {"AttributeName": "orderSortKey", "KeyType": "RANGE"},
        ]
        assert gsi_map["unitCampaignId-orderSortKey-index"]["Projection"] == {"ProjectionType": "ALL"}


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
    def test_table_name(self):
        schema = create_units_table_schema()
        assert schema["TableName"] == "kernelworx-units-ue1-dev"

    def test_key_schema(self):
        schema = create_units_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ]

    def test_has_four_sparse_indexes(self):
        schema = create_units_table_schema()
        gsi_map = {gsi["IndexName"]: gsi["KeySchema"] for gsi in schema["GlobalSecondaryIndexes"]}
        assert gsi_map == {
            "accountId-unitId-index": [
                {"AttributeName": "accountId", "KeyType": "HASH"},
                {"AttributeName": "unitId", "KeyType": "RANGE"},
            ],
            "metadataKey-createdAt-index": [
                {"AttributeName": "metadataKey", "KeyType": "HASH"},
                {"AttributeName": "createdAt", "KeyType": "RANGE"},
            ],
            "catalogId-index": [
                {"AttributeName": "catalogId", "KeyType": "HASH"},
            ],
            "profileId-unitCampaignId-index": [
                {"AttributeName": "profileId", "KeyType": "HASH"},
                {"AttributeName": "unitCampaignId", "KeyType": "RANGE"},
            ],
        }


class TestUnitCampaignLedgerTableSchema:
    def test_table_name(self):
        schema = create_unit_campaign_ledger_table_schema()
        assert schema["TableName"] == "kernelworx-unit-campaign-ledger-ue1-dev"

    def test_key_schema(self):
        schema = create_unit_campaign_ledger_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ]

    def test_has_profile_id_sk_index(self):
        schema = create_unit_campaign_ledger_table_schema()
        assert [(gsi["IndexName"], gsi["KeySchema"]) for gsi in schema["GlobalSecondaryIndexes"]] == [
            (
                "profileId-sk-index",
                [
                    {"AttributeName": "profileId", "KeyType": "HASH"},
                    {"AttributeName": "sk", "KeyType": "RANGE"},
                ],
            )
        ]


class TestPublicOrderThrottlesTableSchema:
    def test_table_name(self):
        schema = create_public_order_throttles_table_schema()
        assert schema["TableName"] == "kernelworx-public-order-throttles-ue1-dev"

    def test_key_schema(self):
        schema = create_public_order_throttles_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "key", "KeyType": "HASH"},
        ]
        assert "GlobalSecondaryIndexes" not in schema


class TestGetAllTableSchemas:
    def test_returns_all_ten_schemas(self):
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

    def test_hcl_dynamodb_schema_parity(self):
        def key_schema_from_names(hash_key: str, range_key: str | None) -> list[dict[str, str]]:
            keys = [{"AttributeName": hash_key, "KeyType": "HASH"}]
            if range_key is not None:
                keys.append({"AttributeName": range_key, "KeyType": "RANGE"})
            return keys

        def key_schema_from_hcl(entries: list[dict[str, str]]) -> list[dict[str, str]]:
            by_type = {e["key_type"]: e["attribute_name"] for e in entries}
            return key_schema_from_names(by_type["HASH"], by_type.get("RANGE"))

        def gsi_projection(gsi: dict) -> dict:
            return {
                "KeySchema": gsi["KeySchema"],
                "ProjectionType": gsi["Projection"]["ProjectionType"],
            }

        doc = load_hcl(TF_APP / "modules" / "dynamodb" / "main.tf")
        hcl_tables = dict(resources(doc, "aws_dynamodb_table"))
        schema_by_name = {schema["TableName"]: schema for schema in get_all_table_schemas()}
        python_tables = {label: schema_by_name[name] for label, name in TABLE_NAMES.items()}

        assert set(hcl_tables) == set(TABLE_NAMES) == set(python_tables)
        assert len(hcl_tables) == 10

        for label, table in hcl_tables.items():
            schema = python_tables[label]
            assert schema["BillingMode"] == table["billing_mode"] == "PAY_PER_REQUEST"
            assert schema["KeySchema"] == key_schema_from_names(table["hash_key"], table.get("range_key"))
            assert {a["AttributeName"]: a["AttributeType"] for a in schema["AttributeDefinitions"]} == {
                a["name"]: a["type"] for a in table["attribute"]
            }

            hcl_indexes = {
                gsi["name"]: {
                    "KeySchema": key_schema_from_hcl(gsi["key_schema"]),
                    "ProjectionType": gsi["projection_type"],
                }
                for gsi in table.get("global_secondary_index", [])
            }
            python_indexes = {gsi["IndexName"]: gsi_projection(gsi) for gsi in schema.get("GlobalSecondaryIndexes", [])}
            assert python_indexes == hcl_indexes


class TestTableNames:
    """Tests for TABLE_NAMES constant."""

    def test_has_all_tables(self):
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
        tables = create_all_tables(dynamodb_resource)
        assert len(tables) == 10

    def test_returns_dict_with_correct_keys(self, aws_credentials, dynamodb_resource):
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
