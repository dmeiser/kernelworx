"""
DynamoDB table schema definitions for testing.

Centralizes table creation logic used across all tests via conftest.py fixtures.
This module consolidates repetitive table schema definitions into reusable functions,
making it easier to:
1. Understand the schema for each table at a glance
2. Modify schemas in one place
3. Reuse schemas across different test fixtures
"""

from typing import Any


def create_accounts_table_schema() -> dict[str, Any]:
    """
    Schema for accounts table.

    Key structure: PK=accountId
    GSI:
    - email-index (for account lookup by email)
    - emailSearchIndex (emailSearchKey HASH + email RANGE) for email prefix
      search; the RANGE key is what makes ``begins_with(email, :prefix)`` legal
    """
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
    """
    Schema for catalogs table.

    Key structure: PK=catalogId
    GSIs:
    - ownerAccountId-index: list catalogs by owner
    - isPublic-createdAt-index: list public catalogs sorted by creation date
    """
    return {
        "TableName": "kernelworx-catalogs-ue1-dev",
        "KeySchema": [
            {"AttributeName": "catalogId", "KeyType": "HASH"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "catalogId", "AttributeType": "S"},
            {"AttributeName": "ownerAccountId", "AttributeType": "S"},
            {"AttributeName": "isPublicStr", "AttributeType": "S"},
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
                    {"AttributeName": "isPublicStr", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_profiles_table_schema() -> dict[str, Any]:
    """
    Schema for profiles table (V2 multi-table design).

    Key structure: PK=ownerAccountId, SK=profileId
    GSIs:
    - profileId-index: direct profile lookups
    - unitType-unitNumber-index: list profiles in a unit without scanning

    This enables:
    - Direct query for listMyProfiles (no GSI needed, just query by PK)
    - Lookup by profileId via GSI
    - Efficient listUnitCatalogs queries by unit
    """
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
    """
    Schema for campaigns table (V2 multi-table design).

    Key structure: PK=profileId, SK=campaignId
    GSIs:
    - campaignId-index: direct campaign lookup
    - catalogId-index: find campaigns using a specific catalog
    - profileId-createdAt-index: list campaigns for a profile sorted by creation date
    """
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
            {"AttributeName": "createdAt", "AttributeType": "S"},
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
                "IndexName": "profileId-createdAt-index",
                "KeySchema": [
                    {"AttributeName": "profileId", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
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
    """
    Schema for shares table (dedicated table for profile shares).

    Key structure: PK=profileId, SK=targetAccountId
    GSI: targetAccountId-index (list shares for a specific account)
    """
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
    """
    Schema for invites table (dedicated table for profile invites).

    Key structure: PK=inviteCode
    GSI: profileId-index (list invites for a specific profile)
    """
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
            {"AttributeName": "metadataKey", "AttributeType": "S"},
            {"AttributeName": "createdAt", "AttributeType": "S"},
            {"AttributeName": "catalogId", "AttributeType": "S"},
            {"AttributeName": "profileId", "AttributeType": "S"},
            {"AttributeName": "unitCampaignId", "AttributeType": "S"},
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
                "IndexName": "metadataKey-createdAt-index",
                "KeySchema": [
                    {"AttributeName": "metadataKey", "KeyType": "HASH"},
                    {"AttributeName": "createdAt", "KeyType": "RANGE"},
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
                "IndexName": "profileId-unitCampaignId-index",
                "KeySchema": [
                    {"AttributeName": "profileId", "KeyType": "HASH"},
                    {"AttributeName": "unitCampaignId", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_unit_campaign_ledger_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-unit-campaign-ledger-ue1-dev",
        "KeySchema": [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
            {"AttributeName": "profileId", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "profileId-sk-index",
                "KeySchema": [
                    {"AttributeName": "profileId", "KeyType": "HASH"},
                    {"AttributeName": "sk", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def create_public_order_throttles_table_schema() -> dict[str, Any]:
    return {
        "TableName": "kernelworx-public-order-throttles-ue1-dev",
        "KeySchema": [
            {"AttributeName": "key", "KeyType": "HASH"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "key", "AttributeType": "S"},
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def get_all_table_schemas() -> list[dict[str, Any]]:
    return [
        create_accounts_table_schema(),
        create_catalogs_table_schema(),
        create_profiles_table_schema(),
        create_campaigns_table_schema(),
        create_orders_table_schema(),
        create_shares_table_schema(),
        create_invites_table_schema(),
        create_units_table_schema(),
        create_unit_campaign_ledger_table_schema(),
        create_public_order_throttles_table_schema(),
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
        ("units", create_units_table_schema),
        ("unit_campaign_ledger", create_unit_campaign_ledger_table_schema),
        ("public_order_throttles", create_public_order_throttles_table_schema),
    ]

    for name, schema_creator in schema_creators:
        schema = schema_creator()
        tables[name] = dynamodb_resource.create_table(**schema)

    return tables


TABLE_NAMES = {
    "accounts": "kernelworx-accounts-ue1-dev",
    "catalogs": "kernelworx-catalogs-ue1-dev",
    "profiles": "kernelworx-profiles-v2-ue1-dev",
    "campaigns": "kernelworx-campaigns-v2-ue1-dev",
    "orders": "kernelworx-orders-v2-ue1-dev",
    "shares": "kernelworx-shares-ue1-dev",
    "invites": "kernelworx-invites-ue1-dev",
    "units": "kernelworx-units-ue1-dev",
    "unit_campaign_ledger": "kernelworx-unit-campaign-ledger-ue1-dev",
    "public_order_throttles": "kernelworx-public-order-throttles-ue1-dev",
}
