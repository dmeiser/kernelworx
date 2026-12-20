from typing import Any


def create_accounts_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-accounts-ue1-dev",
        "KeySchema": [
            {"AttributeName": "accountId", "KeyType": "HASH"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "accountId", "AttributeType": "S"},
            {"AttributeName": "email", "AttributeType": "S"},
            {"AttributeName": "emailSearchKey", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "email-index",
                "KeySchema": [
                    {"AttributeName": "email", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "emailSearchIndex",
                "KeySchema": [
                    {"AttributeName": "emailSearchKey", "KeyType": "HASH"},
                    {"AttributeName": "email", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_catalogs_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-catalogs-ue1-dev",
        "KeySchema": [
            {"AttributeName": "catalogId", "KeyType": "HASH"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "catalogId", "AttributeType": "S"},
            {"AttributeName": "ownerAccountId", "AttributeType": "S"},
            {"AttributeName": "isPublic", "AttributeType": "S"},
            {"AttributeName": "createdAt", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "ownerAccountId-index",
                "KeySchema": [
                    {"AttributeName": "ownerAccountId", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "isPublic-createdAt-index",
                "KeySchema": [
                    {"AttributeName": "isPublic", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_profiles_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-profiles-v2-ue1-dev",
        "KeySchema": [
            {"AttributeName": "ownerAccountId", "KeyType": "HASH"},
            {"AttributeName": "profileId", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "ownerAccountId", "AttributeType": "S"},
            {"AttributeName": "profileId", "AttributeType": "S"},
            {"AttributeName": "unitType", "AttributeType": "S"},
            {"AttributeName": "unitNumber", "AttributeType": "N"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "profileId-index",
                "KeySchema": [
                    {"AttributeName": "profileId", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "unitType-unitNumber-index",
                "KeySchema": [
                    {"AttributeName": "unitType", "KeyType": "HASH"},
                    {"AttributeName": "unitNumber", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_campaigns_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-campaigns-v2-ue1-dev",
        "KeySchema": [
            {"AttributeName": "profileId", "KeyType": "HASH"},
            {"AttributeName": "campaignId", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "profileId", "AttributeType": "S"},
            {"AttributeName": "campaignId", "AttributeType": "S"},
            {"AttributeName": "catalogId", "AttributeType": "S"},
            {"AttributeName": "unitCampaignKey", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "campaignId-index",
                "KeySchema": [
                    {"AttributeName": "campaignId", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "catalogId-index",
                "KeySchema": [
                    {"AttributeName": "catalogId", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "unitCampaignKey-index",
                "KeySchema": [
                    {"AttributeName": "unitCampaignKey", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_orders_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-orders-v2-ue1-dev",
        "KeySchema": [
            {"AttributeName": "campaignId", "KeyType": "HASH"},
            {"AttributeName": "orderId", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "campaignId", "AttributeType": "S"},
            {"AttributeName": "orderId", "AttributeType": "S"},
            {"AttributeName": "unitCampaignId", "AttributeType": "S"},
            {"AttributeName": "orderSortKey", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "orderId-index",
                "KeySchema": [
                    {"AttributeName": "orderId", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "unitCampaignId-orderSortKey-index",
                "KeySchema": [
                    {"AttributeName": "unitCampaignId", "KeyType": "HASH"},
                    {"AttributeName": "orderSortKey", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_shares_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-shares-ue1-dev",
        "KeySchema": [
            {"AttributeName": "profileId", "KeyType": "HASH"},
            {"AttributeName": "targetAccountId", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "profileId", "AttributeType": "S"},
            {"AttributeName": "targetAccountId", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "targetAccountId-index",
                "KeySchema": [
                    {"AttributeName": "targetAccountId", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_invites_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-invites-ue1-dev",
        "KeySchema": [
            {"AttributeName": "inviteCode", "KeyType": "HASH"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "inviteCode", "AttributeType": "S"},
            {"AttributeName": "profileId", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "profileId-index",
                "KeySchema": [
                    {"AttributeName": "profileId", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_shared_campaigns_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-shared-campaigns-ue1-dev",
        "KeySchema": [
            {"AttributeName": "sharedCampaignCode", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "sharedCampaignCode", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
            {"AttributeName": "createdBy", "AttributeType": "S"},
            {"AttributeName": "createdAt", "AttributeType": "S"},
            {"AttributeName": "unitCampaignKey", "AttributeType": "S"},
            {"AttributeName": "catalogId", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "GSI1",
                "KeySchema": [
                    {"AttributeName": "createdBy", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "GSI2",
                "KeySchema": [
                    {"AttributeName": "unitCampaignKey", "KeyType": "HASH"},
                    {"AttributeName": "sharedCampaignCode", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "catalogId-index",
                "KeySchema": [
                    {"AttributeName": "catalogId", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_units_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-units-ue1-dev",
        "KeySchema": [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
            {"AttributeName": "accountId", "AttributeType": "S"},
            {"AttributeName": "unitId", "AttributeType": "S"},
            {"AttributeName": "createdAt", "AttributeType": "S"},
            {"AttributeName": "metadataKey", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "accountId-unitId-index",
                "KeySchema": [
                    {"AttributeName": "accountId", "KeyType": "HASH"},
                    {"AttributeName": "unitId", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "unitId-createdAt-index",
                "KeySchema": [
                    {"AttributeName": "unitId", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "metadataKey-createdAt-index",
                "KeySchema": [
                    {"AttributeName": "metadataKey", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
        "TimeToLiveSpecification": {"AttributeName": "expiresAtEpoch", "Enabled": True},
    }


def create_unit_campaigns_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-unit-campaigns-ue1-dev",
        "KeySchema": [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
            {"AttributeName": "unitId", "AttributeType": "S"},
            {"AttributeName": "createdAt", "AttributeType": "S"},
            {"AttributeName": "campaignId", "AttributeType": "S"},
            {"AttributeName": "profileId", "AttributeType": "S"},
            {"AttributeName": "unitCampaignId", "AttributeType": "S"},
            {"AttributeName": "catalogId", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "unitId-createdAt-index",
                "KeySchema": [
                    {"AttributeName": "unitId", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "campaignId-index",
                "KeySchema": [
                    {"AttributeName": "campaignId", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "profileId-unitCampaignId-index",
                "KeySchema": [
                    {"AttributeName": "profileId", "KeyType": "HASH"},
                    {"AttributeName": "unitCampaignId", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "catalogId-index",
                "KeySchema": [
                    {"AttributeName": "catalogId", "KeyType": "HASH"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
        "TimeToLiveSpecification": {"AttributeName": "expiresAtEpoch", "Enabled": True},
    }


MARKER_CAPABLE_TABLE_KEYS = ("units", "unit_campaigns", "inventory", "order_fulfillments")


def create_public_order_throttles_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-public-order-throttles-ue1-dev",
        "KeySchema": [{"AttributeName": "key", "KeyType": "HASH"}],
        "AttributeDefinitions": [{"AttributeName": "key", "AttributeType": "S"}],
        "BillingMode": "PAY_PER_REQUEST",
        "TimeToLiveSpecification": {"AttributeName": "expiresAt", "Enabled": True},
    }


def create_inventory_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-inventory-ue1-dev",
        "KeySchema": [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
            {"AttributeName": "showAndSellId", "AttributeType": "S"},
            {"AttributeName": "profileId", "AttributeType": "S"},
            {"AttributeName": "unitCampaignId", "AttributeType": "S"},
            {"AttributeName": "movementType", "AttributeType": "S"},
            {"AttributeName": "occurredAt", "AttributeType": "S"},
        ],
        "BillingMode": "PAY_PER_REQUEST",
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "showAndSellId-index",
                "KeySchema": [{"AttributeName": "showAndSellId", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "profileId-unitCampaignId-index",
                "KeySchema": [
                    {"AttributeName": "profileId", "KeyType": "HASH"},
                    {"AttributeName": "unitCampaignId", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "movementType-occurredAt-index",
                "KeySchema": [
                    {"AttributeName": "movementType", "KeyType": "HASH"},
                    {"AttributeName": "occurredAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "TimeToLiveSpecification": {"AttributeName": "expiresAtEpoch", "Enabled": True},
    }


def create_order_fulfillments_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-order-fulfillments-ue1-dev",
        "KeySchema": [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
            {"AttributeName": "campaignId", "AttributeType": "S"},
            {"AttributeName": "createdAt", "AttributeType": "S"},
        ],
        "BillingMode": "PAY_PER_REQUEST",
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "campaignId-createdAt-index",
                "KeySchema": [
                    {"AttributeName": "campaignId", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "TimeToLiveSpecification": {"AttributeName": "expiresAtEpoch", "Enabled": True},
    }


def create_show_and_sells_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-show-and-sells-ue1-dev",
        "KeySchema": [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
            {"AttributeName": "unitCampaignId", "AttributeType": "S"},
            {"AttributeName": "startAt", "AttributeType": "S"},
            {"AttributeName": "saleId", "AttributeType": "S"},
            {"AttributeName": "weOweId", "AttributeType": "S"},
            {"AttributeName": "campaignId", "AttributeType": "S"},
            {"AttributeName": "status", "AttributeType": "S"},
        ],
        "BillingMode": "PAY_PER_REQUEST",
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "unitCampaignId-startAt-index",
                "KeySchema": [
                    {"AttributeName": "unitCampaignId", "KeyType": "HASH"},
                    {"AttributeName": "startAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "saleId-index",
                "KeySchema": [{"AttributeName": "saleId", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "weOweId-index",
                "KeySchema": [{"AttributeName": "weOweId", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "campaignId-status-index",
                "KeySchema": [
                    {"AttributeName": "campaignId", "KeyType": "HASH"},
                    {"AttributeName": "status", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "unitCampaignId-status-index",
                "KeySchema": [
                    {"AttributeName": "unitCampaignId", "KeyType": "HASH"},
                    {"AttributeName": "status", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "TimeToLiveSpecification": {"AttributeName": "expiresAtEpoch", "Enabled": True},
    }
    """
    Get all table schemas as a list.

    Returns:
        List of table schema dictionaries suitable for dynamodb.create_table(**schema),
        in table order: accounts, catalogs, profiles, campaigns, orders,
        shares, invites, shared_campaigns, units, unit_campaigns.
    """


def get_all_table_schemas() -> list[dict[str, Any]]:
    return [
        create_accounts_table_schema(),
        create_catalogs_table_schema(),
        create_profiles_table_schema(),
        create_campaigns_table_schema(),
        create_orders_table_schema(),
        create_shares_table_schema(),
        create_invites_table_schema(),
        create_shared_campaigns_table_schema(),
        create_units_table_schema(),
        create_unit_campaigns_table_schema(),
    ]


def create_all_tables(dynamodb_resource: Any) -> dict[str, Any]:
    tables: dict[str, Any] = {}

    schema_creators = [
        ("accounts", create_accounts_table_schema),
        ("catalogs", create_catalogs_table_schema),
        ("profiles", create_profiles_table_schema),
        ("campaigns", create_campaigns_table_schema),
        ("orders", create_orders_table_schema),
        ("shares", create_shares_table_schema),
        ("invites", create_invites_table_schema),
        ("shared_campaigns", create_shared_campaigns_table_schema),
        ("units", create_units_table_schema),
        ("unit_campaigns", create_unit_campaigns_table_schema),
    ]

    for name, schema_creator in schema_creators:
        schema = schema_creator()
        ttl = schema.pop("TimeToLiveSpecification", None)
        table = dynamodb_resource.create_table(**schema)
        if ttl is not None:
            dynamodb_resource.meta.client.update_time_to_live(TableName=table.table_name, TimeToLiveSpecification=ttl)
        tables[name] = table

    return tables


TABLE_NAMES = {
    "accounts": "kernelworx-accounts-ue1-dev",
    "catalogs": "kernelworx-catalogs-ue1-dev",
    "profiles": "kernelworx-profiles-v2-ue1-dev",
    "campaigns": "kernelworx-campaigns-v2-ue1-dev",
    "orders": "kernelworx-orders-v2-ue1-dev",
    "shares": "kernelworx-shares-ue1-dev",
    "invites": "kernelworx-invites-ue1-dev",
    "shared_campaigns": "kernelworx-shared-campaigns-ue1-dev",
    "units": "kernelworx-units-ue1-dev",
    "unit_campaigns": "kernelworx-unit-campaigns-ue1-dev",
}
