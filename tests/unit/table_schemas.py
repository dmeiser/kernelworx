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
    - unitCampaignKey-index: find campaigns for a unit+campaign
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
    """
    Schema for orders table (V2 multi-table design).

    Key structure: PK=campaignId, SK=orderId
    GSIs:
    - orderId-index: direct order lookup
    - unitCampaignId-orderSortKey-index: reporting-only Unit Campaign order-line
      read in normalized (orderDate instant, orderId) order (data model rule 7)
    """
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


def create_shared_campaigns_table_schema() -> dict[str, Any]:
    """
    Schema for shared campaigns table (Phase 1).

    Key structure: PK=sharedCampaignCode, SK=METADATA
    GSIs:
    - GSI1: createdBy + createdAt (list by creator)
    - GSI2: unitCampaignKey + sharedCampaignCode (discover by unit+campaign)
    - catalogId-index: catalogId (enforce catalog delete constraints)
    """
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
    """
    Schema for the Show & Sell Units table (data model §6.1).

    Key structure: PK=pk, SK=sk
      UNIT#<unitId> / METADATA                     Unit
      UNIT#<unitId> / GRANT#<accountId>            UnitAccessGrant
      UNIT#<unitId> / PAYMENT#<normalizedName>     UnitPaymentMethod
      INVITE#<inviteCode> / UNIT#<unitId>          UnitInvite
      IDEM#<actorId>#<operationType>#<scope> / IDEM#<idempotencyKey>   marker
    GSIs:
    - accountId-unitId-index: "my Units" discovery from a caller's grant
    - unitId-createdAt-index: invites for Unit administration (sparse)
    - metadataKey-createdAt-index: duplicate warning lookup (never authorization)
    TTL: expiresAtEpoch (UnitInvite expiry and the seven-day marker horizon share
    the attribute name; DynamoDB allows one TTL attribute per table).
    """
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
    """
    Schema for the Show & Sell Unit Campaigns table (data model §6.2).

    Key structure: PK=pk, SK=sk, holding UnitCampaign metadata, memberships,
    join-code pointers, Scout commitment/membership guards, and Scout Campaign
    Show & Sell totals (later stages).
    GSIs:
    - unitId-createdAt-index: Unit Campaign list for a Unit
    - campaignId-index: membership lookup by Scout Campaign
    - profileId-unitCampaignId-index: membership/commitment discovery
    - catalogId-index: catalog-usage guard for Unit Campaign references
    Key structure also hosts campaign-scoped idempotency markers
    (IDEM#<actorId>#<operationType>#<scope> / IDEM#<idempotencyKey>; data model
    §8.9 - join now, sales later), so the marker TTL is armed here exactly as
    on the units table.
    """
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


# Tables that host idempotency markers (data model §8.9). The marker's
# seven-day TTL (MARKER_TTL_ATTRIBUTE, "expiresAtEpoch") must be armed on
# EVERY one of them: a marker written to a table without TTL would silently
# live forever instead of expiring. Tests enumerate this tuple rather than
# pinning one table's TTL, so a new marker-capable table cannot land
# un-armed. The marker-capable set is exactly the Show & Sell aggregate tables
# the marker key contract names; the legacy `invites` table is NOT marker-capable
# (its TTL stays the string `expiresAt`). `inventory` joins it in Stage 2: a
# receipt or adjustment stages its marker on the table whose rows it writes.
MARKER_CAPABLE_TABLE_KEYS = ("units", "unit_campaigns", "inventory", "order_fulfillments")


def create_public_order_throttles_table_schema() -> dict[str, Any]:
    """
    Schema for the throttle table (data model §6.6).

    Single hash key `key`; TTL on `expiresAt`. Two independent counter
    contracts share it: the public-order share-token window
    ("<shareToken>#<windowStartEpoch>") and the Unit-invite redemption window
    ("UNIT_INVITE_REDEMPTION#<accountId>#WINDOW#<yyyy-MM-ddTHH>"). Not part of
    ``get_all_table_schemas``/``create_all_tables``: the 10-table
    fixture-count contract stays exact, and tests that exercise the §6.6
    counters create this table explicitly (see
    tests/unit/test_unit_invites.py).
    """
    return {
        "TableName": "kernelworx-public-order-throttles-ue1-dev",
        "KeySchema": [{"AttributeName": "key", "KeyType": "HASH"}],
        "AttributeDefinitions": [{"AttributeName": "key", "AttributeType": "S"}],
        "BillingMode": "PAY_PER_REQUEST",
        "TimeToLiveSpecification": {"AttributeName": "expiresAt", "Enabled": True},
    }


def create_inventory_table_schema() -> dict[str, Any]:
    """
    Schema for the inventory table (data model §5.7, §5.8, §5.11, §6.3).

    One partition per Unit Campaign holds that campaign's balances
    (`PRODUCT#<productId>#BALANCE`), event allocations, Scout custody rows, and the
    append-only movement trail. The three GSIs are audit locators only — the
    balance read is a partition query, and the movement trail is read through the
    product prefix — so no read of record depends on an index being current.
    TTL is the shared seven-day idempotency-marker horizon (`expiresAtEpoch`,
    §8.9); balance and movement rows never carry an expiry.

    Not part of ``get_all_table_schemas``/``create_all_tables``: the 10-table
    fixture-count contract stays exact, and the tests that exercise inventory
    create this table explicitly (see tests/unit/test_inventory_operations.py).
    """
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
    """
    Schema for the individual-Order fulfillment table (data model §6.5).

    One partition per Order (`ORDER#<orderId>`) holds its append-only
    fulfillment history: `FULFILLMENT#<createdAt>#<fulfillmentId>` for a
    fulfillment and the deterministic `REVERSAL#<reversalOfFulfillmentId>`
    for the single reversal that fulfillment can ever have. The
    `campaignId-createdAt-index` GSI is a Campaign-history locator only; the
    per-Order audit read is a partition query, so no read of a record depends
    on an index being current.

    TTL is the shared seven-day idempotency-marker horizon (`expiresAtEpoch`,
    §8.9): fulfillment and reversal rows never carry an expiry, because the
    row is the audit trail of a sale.

    Not part of ``get_all_table_schemas``/``create_all_tables``: the 10-table
    fixture-count contract stays exact, and the tests that exercise
    fulfillment create this table explicitly (WORK-160, checklist §2.4).
    """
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
    """
    Schema for the Show & Sell event aggregate table (data model §5.10, §6.4, §8.9).

    One partition per event (`SHOW_AND_SELL#<showAndSellId>`) holds the event's
    `METADATA` row plus its `SLOT#` and `SIGNUP#` rows, so the aggregate is the
    serialization point every later stage conditions on. The five GSIs are discovery
    and lookup paths only — the schedule read re-reads each row through its own key,
    and an allocation is found through the event's `productIds` rather than through
    an index — so no read of record depends on an index being current.

    TTL is the shared seven-day idempotency-marker horizon (`expiresAtEpoch`, §8.9):
    the marker for a Show & Sell mutation rides the table that mutation writes, and
    event, slot, and signup rows never carry an expiry.

    Not part of ``get_all_table_schemas``/``create_all_tables``: the 10-table fixture
    count stays exact, and the Stage 3.1 event tests create this table explicitly
    (WORK-163, checklist §3.1).
    """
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
    """
    Get all table schemas as a list.

    Returns:
        List of table schema dictionaries suitable for dynamodb.create_table(**schema),
        in table order: accounts, catalogs, profiles, campaigns, orders,
        shares, invites, shared_campaigns, units, unit_campaigns.
    """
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
    """
    Create all DynamoDB tables for testing.

    Args:
        dynamodb_resource: Mocked boto3 DynamoDB resource

    Returns:
        Dictionary mapping table names to table objects:
        - accounts: Account table
        - catalogs: Catalogs table
        - profiles: Profiles V2 table
        - campaigns: Campaigns V2 table
        - orders: Orders V2 table
        - shares: Shares table
        - invites: Invites table
        - shared_campaigns: Shared campaigns table
        - units: Units table
        - unit_campaigns: Unit campaigns table
    """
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
        # DynamoDB configures TTL on a separate call; the schema dict carries it
        # so contract tests can assert the TTL attribute name, and the fixture
        # applies it so the mock table matches the deployed table.
        ttl = schema.pop("TimeToLiveSpecification", None)
        table = dynamodb_resource.create_table(**schema)
        if ttl is not None:
            dynamodb_resource.meta.client.update_time_to_live(TableName=table.table_name, TimeToLiveSpecification=ttl)
        tables[name] = table

    return tables


# Table names mapping for easy access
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
