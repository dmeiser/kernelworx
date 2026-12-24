import pytest

from tests.unit.table_schemas import (
    MARKER_CAPABLE_TABLE_KEYS,
    TABLE_NAMES,
    create_accounts_table_schema,
    create_all_tables,
    create_campaigns_table_schema,
    create_catalogs_table_schema,
    create_inventory_table_schema,
    create_invites_table_schema,
    create_order_fulfillments_table_schema,
    create_orders_table_schema,
    create_profiles_table_schema,
    create_shared_campaigns_table_schema,
    create_shares_table_schema,
    create_unit_campaigns_table_schema,
    create_units_table_schema,
    get_all_table_schemas,
)

MARKER_FACTORIES = {
    "units": create_units_table_schema,
    "unit_campaigns": create_unit_campaigns_table_schema,
    "inventory": create_inventory_table_schema,
    "order_fulfillments": create_order_fulfillments_table_schema,
}


class TestAccountsTableSchema:
    def test_table_name(self):
        schema = create_accounts_table_schema()
        assert schema["TableName"] == "kernelworx-accounts-ue1-dev"

    def test_key_schema(self):
        schema = create_accounts_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "accountId", "KeyType": "HASH"},
        ]

    def test_has_email_index(self):
        schema = create_accounts_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "email-index" in gsi_names


class TestCatalogsTableSchema:
    def test_table_name(self):
        schema = create_catalogs_table_schema()
        assert schema["TableName"] == "kernelworx-catalogs-ue1-dev"

    def test_key_schema(self):
        schema = create_catalogs_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "catalogId", "KeyType": "HASH"},
        ]

    def test_has_owner_and_public_indexes(self):
        schema = create_catalogs_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "ownerAccountId-index" in gsi_names
        assert "isPublic-createdAt-index" in gsi_names


class TestProfilesTableSchema:
    def test_table_name(self):
        schema = create_profiles_table_schema()
        assert schema["TableName"] == "kernelworx-profiles-v2-ue1-dev"

    def test_key_schema(self):
        schema = create_profiles_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "ownerAccountId", "KeyType": "HASH"},
            {"AttributeName": "profileId", "KeyType": "RANGE"},
        ]

    def test_has_profile_id_index(self):
        schema = create_profiles_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "profileId-index" in gsi_names
        assert "unitType-unitNumber-index" not in gsi_names
        declared = {a["AttributeName"] for a in schema["AttributeDefinitions"]}
        assert "unitType" not in declared
        assert "unitNumber" not in declared


class TestCampaignsTableSchema:
    def test_table_name(self):
        schema = create_campaigns_table_schema()
        assert schema["TableName"] == "kernelworx-campaigns-v2-ue1-dev"

    def test_key_schema(self):
        schema = create_campaigns_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "profileId", "KeyType": "HASH"},
            {"AttributeName": "campaignId", "KeyType": "RANGE"},
        ]

    def test_has_campaign_and_catalog_indexes(self):
        schema = create_campaigns_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "campaignId-index" in gsi_names
        assert "catalogId-index" in gsi_names
        assert "unitCampaignKey-index" not in gsi_names
        declared = {a["AttributeName"] for a in schema["AttributeDefinitions"]}
        assert "unitCampaignKey" not in declared


class TestOrdersTableSchema:
    def test_table_name(self):
        schema = create_orders_table_schema()
        assert schema["TableName"] == "kernelworx-orders-v2-ue1-dev"

    def test_key_schema(self):
        schema = create_orders_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "campaignId", "KeyType": "HASH"},
            {"AttributeName": "orderId", "KeyType": "RANGE"},
        ]

    def test_has_order_index(self):
        schema = create_orders_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "orderId-index" in gsi_names
        assert "profileId-index" not in gsi_names

    def test_has_unit_campaign_report_index(self):
        schema = create_orders_table_schema()
        (gsi,) = [
            gsi for gsi in schema["GlobalSecondaryIndexes"] if gsi["IndexName"] == "unitCampaignId-orderSortKey-index"
        ]
        assert gsi["KeySchema"] == [
            {"AttributeName": "unitCampaignId", "KeyType": "HASH"},
            {"AttributeName": "orderSortKey", "KeyType": "RANGE"},
        ]
        assert gsi["Projection"] == {"ProjectionType": "ALL"}
        definitions = {d["AttributeName"]: d["AttributeType"] for d in schema["AttributeDefinitions"]}
        assert definitions["unitCampaignId"] == "S"
        assert definitions["orderSortKey"] == "S"


class TestSharesTableSchema:
    def test_table_name(self):
        schema = create_shares_table_schema()
        assert schema["TableName"] == "kernelworx-shares-ue1-dev"

    def test_key_schema(self):
        schema = create_shares_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "profileId", "KeyType": "HASH"},
            {"AttributeName": "targetAccountId", "KeyType": "RANGE"},
        ]

    def test_has_target_account_index(self):
        schema = create_shares_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "targetAccountId-index" in gsi_names


class TestInvitesTableSchema:
    def test_table_name(self):
        schema = create_invites_table_schema()
        assert schema["TableName"] == "kernelworx-invites-ue1-dev"

    def test_key_schema(self):
        schema = create_invites_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "inviteCode", "KeyType": "HASH"},
        ]

    def test_has_profile_id_index(self):
        schema = create_invites_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "profileId-index" in gsi_names


class TestSharedCampaignsTableSchema:
    def test_table_name(self):
        schema = create_shared_campaigns_table_schema()
        assert schema["TableName"] == "kernelworx-shared-campaigns-ue1-dev"

    def test_key_schema(self):
        schema = create_shared_campaigns_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "sharedCampaignCode", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ]

    def test_has_gsi1_and_gsi2(self):
        schema = create_shared_campaigns_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "GSI1" in gsi_names
        assert "GSI2" in gsi_names

    def test_has_catalog_id_index(self):
        schema = create_shared_campaigns_table_schema()
        gsi_names = [gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]]
        assert "catalogId-index" in gsi_names


class TestGetAllTableSchemas:
    def test_returns_all_ten_schemas(self):
        schemas = get_all_table_schemas()
        assert len(schemas) == 10

    def test_all_schemas_have_table_name(self):
        schemas = get_all_table_schemas()
        for schema in schemas:
            assert "TableName" in schema

    def test_all_schemas_have_key_schema(self):
        schemas = get_all_table_schemas()
        for schema in schemas:
            assert "KeySchema" in schema

    def test_all_schemas_have_billing_mode(self):
        schemas = get_all_table_schemas()
        for schema in schemas:
            assert schema["BillingMode"] == "PAY_PER_REQUEST"


class TestTableNames:
    def test_has_all_tables(self):
        expected_keys = {
            "accounts",
            "catalogs",
            "profiles",
            "campaigns",
            "orders",
            "shares",
            "invites",
            "shared_campaigns",
            "units",
            "unit_campaigns",
        }
        assert set(TABLE_NAMES.keys()) == expected_keys

    def test_names_match_schemas(self):
        schemas = get_all_table_schemas()
        schema_table_names = {s["TableName"] for s in schemas}
        assert set(TABLE_NAMES.values()) == schema_table_names


class TestCreateAllTables:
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
            "shared_campaigns",
            "units",
            "unit_campaigns",
        }
        assert set(tables.keys()) == expected_keys

    def test_tables_are_accessible(self, aws_credentials, dynamodb_resource):
        tables = create_all_tables(dynamodb_resource)
        for name, table in tables.items():
            assert table.table_name is not None


class TestUnitsTableSchema:
    def test_table_name(self):
        schema = create_units_table_schema()
        assert schema["TableName"] == "kernelworx-units-ue1-dev"

    def test_key_schema_is_pk_sk(self):
        schema = create_units_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ]

    def test_has_the_three_contracted_indexes(self):
        gsi_names = {gsi["IndexName"] for gsi in create_units_table_schema()["GlobalSecondaryIndexes"]}
        assert gsi_names == {
            "accountId-unitId-index",
            "unitId-createdAt-index",
            "metadataKey-createdAt-index",
        }

    def test_index_key_shapes(self):
        indexes = {gsi["IndexName"]: gsi["KeySchema"] for gsi in create_units_table_schema()["GlobalSecondaryIndexes"]}
        assert indexes["accountId-unitId-index"] == [
            {"AttributeName": "accountId", "KeyType": "HASH"},
            {"AttributeName": "unitId", "KeyType": "RANGE"},
        ]
        assert indexes["unitId-createdAt-index"] == [
            {"AttributeName": "unitId", "KeyType": "HASH"},
            {"AttributeName": "createdAt", "KeyType": "RANGE"},
        ]
        assert indexes["metadataKey-createdAt-index"] == [
            {"AttributeName": "metadataKey", "KeyType": "HASH"},
            {"AttributeName": "createdAt", "KeyType": "RANGE"},
        ]

    def test_ttl_is_expires_at_epoch(self):
        schema = create_units_table_schema()
        assert schema["TimeToLiveSpecification"] == {"AttributeName": "expiresAtEpoch", "Enabled": True}


class TestMarkerTtlContract:
    @pytest.mark.parametrize("key", MARKER_CAPABLE_TABLE_KEYS)
    def test_marker_ttl_is_numeric_epoch_seconds(self, key: str):
        schema = MARKER_FACTORIES[key]()
        assert schema["TimeToLiveSpecification"] == {"AttributeName": "expiresAtEpoch", "Enabled": True}


class TestUnitCampaignsTableSchema:
    def test_table_name(self):
        schema = create_unit_campaigns_table_schema()
        assert schema["TableName"] == "kernelworx-unit-campaigns-ue1-dev"

    def test_key_schema_is_pk_sk(self):
        schema = create_unit_campaigns_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ]

    def test_has_the_three_contracted_indexes_including_catalog_usage_guard(self):
        indexes = {
            gsi["IndexName"]: gsi["KeySchema"] for gsi in create_unit_campaigns_table_schema()["GlobalSecondaryIndexes"]
        }
        assert set(indexes) == {
            "unitId-createdAt-index",
            "campaignId-index",
            "catalogId-index",
        }
        assert "profileId-unitCampaignId-index" not in indexes
        assert indexes["catalogId-index"] == [{"AttributeName": "catalogId", "KeyType": "HASH"}]

    def test_every_gsi_key_attribute_is_declared(self):
        schema = create_unit_campaigns_table_schema()
        declared = {a["AttributeName"] for a in schema["AttributeDefinitions"]}
        for gsi in schema["GlobalSecondaryIndexes"]:
            for key in gsi["KeySchema"]:
                assert key["AttributeName"] in declared, f"{gsi['IndexName']} uses undeclared {key['AttributeName']}"


class TestDroppedOrderFulfillmentsAndShowAndSellsIndexes:
    def test_order_fulfillments_has_no_unused_campaign_created_at_index(self):
        from tests.unit.table_schemas import create_order_fulfillments_table_schema

        schema = create_order_fulfillments_table_schema()
        assert "GlobalSecondaryIndexes" not in schema
        assert {a["AttributeName"] for a in schema["AttributeDefinitions"]} == {"pk", "sk"}

    def test_show_and_sells_drops_unused_sale_id_index(self):
        from tests.unit.table_schemas import create_show_and_sells_table_schema

        schema = create_show_and_sells_table_schema()
        gsi_names = {gsi["IndexName"] for gsi in schema["GlobalSecondaryIndexes"]}
        assert "saleId-index" not in gsi_names
        assert "saleId" not in {a["AttributeName"] for a in schema["AttributeDefinitions"]}


class TestInventoryTableSchema:
    def test_table_name(self):
        schema = create_inventory_table_schema()
        assert schema["TableName"] == "kernelworx-inventory-ue1-dev"

    def test_key_schema_is_pk_sk(self):
        schema = create_inventory_table_schema()
        assert schema["KeySchema"] == [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ]

    def test_has_the_four_contracted_indexes(self):
        gsi_names = {gsi["IndexName"] for gsi in create_inventory_table_schema()["GlobalSecondaryIndexes"]}
        assert gsi_names == {
            "showAndSellId-index",
            "profileId-unitCampaignId-index",
            "unitCampaignId-occurredAt-index",
            "campaignProductId-occurredAt-index",
        }

    def test_index_key_shapes(self):
        indexes = {
            gsi["IndexName"]: gsi["KeySchema"] for gsi in create_inventory_table_schema()["GlobalSecondaryIndexes"]
        }
        assert indexes["showAndSellId-index"] == [{"AttributeName": "showAndSellId", "KeyType": "HASH"}]
        assert indexes["profileId-unitCampaignId-index"] == [
            {"AttributeName": "profileId", "KeyType": "HASH"},
            {"AttributeName": "unitCampaignId", "KeyType": "RANGE"},
        ]
        assert indexes["unitCampaignId-occurredAt-index"] == [
            {"AttributeName": "unitCampaignId", "KeyType": "HASH"},
            {"AttributeName": "occurredAt", "KeyType": "RANGE"},
        ]
        assert indexes["campaignProductId-occurredAt-index"] == [
            {"AttributeName": "campaignProductId", "KeyType": "HASH"},
            {"AttributeName": "occurredAt", "KeyType": "RANGE"},
        ]

    def test_every_gsi_key_attribute_is_declared(self):
        schema = create_inventory_table_schema()
        declared = {a["AttributeName"] for a in schema["AttributeDefinitions"]}
        for gsi in schema["GlobalSecondaryIndexes"]:
            for key in gsi["KeySchema"]:
                assert key["AttributeName"] in declared, f"{gsi['IndexName']} uses undeclared {key['AttributeName']}"

    def test_not_in_the_always_created_fixture_set(self):
        names = [schema["TableName"] for schema in get_all_table_schemas()]
        assert create_inventory_table_schema()["TableName"] not in names
        assert "inventory" not in TABLE_NAMES


@pytest.fixture
def aws_credentials():
    import os

    os.environ["AWS_ACCESS_KEY_ID"] = "testing"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
    os.environ["AWS_SECURITY_TOKEN"] = "testing"
    os.environ["AWS_SESSION_TOKEN"] = "testing"
    os.environ["AWS_DEFAULT_REGION"] = "us-east-1"


@pytest.fixture
def dynamodb_resource(aws_credentials):
    import boto3
    from moto import mock_aws

    with mock_aws():
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        yield dynamodb
