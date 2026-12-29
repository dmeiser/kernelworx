# Data Schema - KernelWorx

Visual schema documentation for the DynamoDB data model.

## Tables Overview

```mermaid
graph LR
    A["📋 ACCOUNTS<br/>PK: accountId<br/>GSI: email, emailSearchKey+email"] 
    B["👤 PROFILES<br/>PK: ownerAccountId + profileId<br/>GSI: profileId"]
    C["📊 CAMPAIGNS<br/>PK: profileId + campaignId<br/>GSI: campaignId, catalogId, unitCampaignKey, profileId+createdAt"]
    D["📦 ORDERS<br/>PK: campaignId + orderId<br/>GSI: orderId, unitCampaignId+orderSortKey"]
    E["🛍️ CATALOGS<br/>PK: catalogId<br/>GSI: ownerAccountId, isPublic+createdAt"]
    F["🔗 SHARES<br/>PK: profileId + targetAccountId<br/>GSI: targetAccountId"]
    G["🎫 INVITES<br/>PK: inviteCode<br/>GSI: profileId<br/>TTL: expiresAt"]
    I["🏕️ UNITS<br/>PK: pk + sk<br/>GSI: accountId+unitId, metadataKey+createdAt, catalogId, profileId+unitCampaignId<br/>TTL: expiresAtEpoch"]
    J["📒 UNIT_CAMPAIGN_LEDGER<br/>PK: pk + sk<br/>GSI: profileId+sk<br/>TTL: expiresAtEpoch"]
    K["⏱️ PUBLIC_ORDER_THROTTLES<br/>PK: key<br/>TTL: expiresAt"]
    
    B -->|created by| A
    C -->|in| B
    D -->|in| C
    C -->|uses| E
    F -->|grants access to| B
    G -->|for| B
    C -->|scout campaigns join| I
    J -->|ledger of unit campaigns| I
    K -->|throttles public orders on| C
    E -->|created by| A
```

## Table Details

### accounts
Primary Key: `accountId` (String)
Global Secondary Indexes:
- `email-index` (email)
- `emailSearchIndex` (emailSearchKey + email)

`emailSearchIndex` is a prefix-segment index: a constant HASH key (`emailSearchKey`) plus
`email` as the RANGE key, which is what makes `begins_with(email, :prefix)` a legal Query
key condition for admin email search (`email-index` is HASH-only, so a Query key condition
there must be an equality). The index is **sparse**: an account is only searchable once it
carries `emailSearchKey`, which the Cognito account bootstrap trigger writes and
`scripts/backfill_email_search_key.py` backfills for pre-existing accounts.

| Attribute | Type | Purpose |
|-----------|------|---------|
| accountId | String | PK - Cognito user sub |
| email | String | GSI - User lookup by email; range key of emailSearchIndex |
| emailSearchKey | String | GSI - Constant HASH key (`EMAIL`) of emailSearchIndex |
| givenName | String | User's first name |
| familyName | String | User's last name |
| city | String | Location |
| state | String | Location |
| unitType | String | Scout unit type |
| unitNumber | Integer | Scout unit number |
| isAdmin | Boolean | Admin flag (derived from Cognito ADMIN group at read time, not stored — see `src/utils/auth.py`) |
| preferences | JSON | User settings |
| createdAt | DateTime | Timestamp |
| updatedAt | DateTime | Timestamp |

### profiles
Primary Key: `ownerAccountId` + `profileId` (Composite)
Global Secondary Indexes:
- `profileId-index` (profileId)
- `unitType-unitNumber-index` (unitType + unitNumber)

| Attribute | Type | Purpose |
|-----------|------|---------|
| ownerAccountId | String | PK - Account owner |
| profileId | String | SK - Profile ID, also in GSI |
| sellerName | String | Scout/seller name |
| unitType | String | Scout unit type |
| unitNumber | Integer | Scout unit number |
| createdAt | DateTime | Timestamp |
| updatedAt | DateTime | Timestamp |

### campaigns
Primary Key: `profileId` + `campaignId` (Composite)
Global Secondary Indexes: 
- `campaignId-index` (campaignId)
- `catalogId-index` (catalogId)
- `unitCampaignKey-index` (unitCampaignKey)
- `profileId-createdAt-index` (profileId + createdAt)

| Attribute | Type | Purpose |
|-----------|------|---------|
| profileId | String | PK - Profile owner |
| campaignId | String | SK - Campaign ID, also in GSI |
| campaignName | String | Campaign display name |
| campaignYear | Integer | Sales year |
| startDate | DateTime | Optional start date |
| endDate | DateTime | Optional end date |
| catalogId | String | GSI - Which catalog used; a campaign provisioned by `joinUnitCampaign` (one-click join) inherits the unit campaign's catalog |
| unitType | String | Scout unit type |
| unitNumber | Integer | Scout unit number |
| city | String | Unit location |
| state | String | Unit location |
| isActive | Boolean | Active/inactive flag |
| publicOrders | Map | Public-orders settings for this campaign (enabled flag, share token, allowed payment methods, acknowledgement stamp); written whole by `updateCampaignPublicOrderSettings`, deleted with the campaign |
| totalOrders | Integer | Denormalized order counter (+1 per authenticated order write); the field resolver falls back to an ORDER COUNT query on rows that predate it (#746) |
| totalRevenueCents | Integer | Denormalized revenue counter in cents (revenue delta per order write); falls back to the projected SUM query on rows that predate it (#746) |
| totalRevenue | Float | Legacy dollar-generation revenue; superseded by `totalRevenueCents` |
| unitCampaignKey | String | GSI - Composite lookup key |
| createdAt | DateTime | GSI - Sorting |
| updatedAt | DateTime | Timestamp |

### orders
Primary Key: `campaignId` + `orderId` (Composite)
Global Secondary Indexes:
- `orderId-index` (orderId)
- `unitCampaignId-orderSortKey-index` (unitCampaignId + orderSortKey) — unit-campaign order lines; projected so a unit's lines resolve without touching the base table

| Attribute | Type | Purpose |
|-----------|------|---------|
| campaignId | String | PK - Campaign |
| orderId | String | SK - Order ID, also in GSI |
| profileId | String | Profile ID |
| unitId | String | Selling unit (unit campaigns); absent on legacy seller campaigns |
| unitCampaignId | String | GSI - Joined unit campaign this order belongs to (unit campaigns only) |
| orderSortKey | String | GSI - Composite sort key for `unitCampaignId-orderSortKey-index` |
| customerName | String | Customer name |
| customerEmail | String | Customer email |
| customerPhone | String | Customer phone |
| orderDate | DateTime | When the order was placed |
| lineItems | JSON | Line items array (each with `priceCents`/`subtotalCents` integer cents; legacy rows carry the dollar generation) |
| totalAmountCents | Integer | Order total in cents |
| totalAmount | Float | Legacy dollar-generation total; superseded by `totalAmountCents` |
| paymentMethod | String | Payment type |
| notes | String | Order notes |
| status | String | Payment-verification state (`NEW`/`CONFIRMED`, `OrderStatus`). Absent on pre-feature and authenticated rows; the public path always writes `NEW` |
| orderSource | String | `PUBLIC` for orders placed via the public order page; absent on authenticated orders |
| sellerName | String | Denormalized seller display name captured at public order time; not an `Order` GraphQL field |
| receiptToken | String | Public receipt capability token from the `/r/` URL; not an `Order` GraphQL field |
| createdAt | DateTime | Timestamp |
| updatedAt | DateTime | Timestamp |

### catalogs
Primary Key: `catalogId` (String)
Global Secondary Indexes:
- `ownerAccountId-index` (ownerAccountId)
- `isPublic-createdAt-index` (isPublicStr + createdAt)

| Attribute | Type | Purpose |
|-----------|------|---------|
| catalogId | String | PK - Catalog ID |
| catalogName | String | Catalog name |
| products | JSON | Product definitions |
| ownerAccountId | String | GSI - User's catalogs |
| catalogType | String | ADMIN_MANAGED or USER_CREATED |
| isPublic | Boolean | Visibility flag |
| isPublicStr | String | String version for GSI |
| isDeleted | Boolean | Soft-delete flag |
| createdAt | DateTime | GSI - Sorting |
| updatedAt | DateTime | Timestamp |

> **Legacy rows:** catalogs written before the `isPublic` BOOL fix (issue #428) may still store `isPublic` as the DynamoDB String `"true"`/`"false"`. They are repaired on their next `updateCatalog` write; no backfill is performed and no read-side coercion exists — the read-path normalization added with #428 was removed in #464 because no legacy rows exist, so read paths (AppSync resolvers, catalog-returning Lambda handlers, and the `get_catalog_response.vtl` authorization check added by #509) read the attribute as-is and must expect the native BOOL.

### shares
Primary Key: `profileId` + `targetAccountId` (Composite)
Global Secondary Indexes: `targetAccountId-index` (targetAccountId)

| Attribute | Type | Purpose |
|-----------|------|---------|
| profileId | String | PK - Shared profile |
| targetAccountId | String | SK - Recipient account, also in GSI |
| ownerAccountId | String | Owner at time of share creation; auth validates this still matches the profile's current owner |
| permissions | StringSet | READ, WRITE |
| createdAt | DateTime | Timestamp |
| updatedAt | DateTime | Timestamp |

### invites
Primary Key: `inviteCode` (String)
Global Secondary Indexes: `profileId-index` (profileId)
TTL: `expiresAt` (default 14 days, max 14)

| Attribute | Type | Purpose |
|-----------|------|---------|
| inviteCode | String | PK - 16-char code |
| profileId | String | GSI - Profile being invited to |
| permissions | StringSet | READ, WRITE permissions |
| expiresAt | DateTime | TTL - Auto-delete after expiry (default 14 days, max 14) |
| createdAt | DateTime | Timestamp |

### units
Primary Key: `pk` + `sk` (Composite; item families selected by prefix)
Global Secondary Indexes:
- `accountId-unitId-index` (accountId + unitId)
- `metadataKey-createdAt-index` (metadataKey + createdAt) — duplicate-unit detection
- `catalogId-index` (catalogId) — catalog delete constraints for unit campaigns
- `profileId-unitCampaignId-index` (profileId + unitCampaignId)
TTL: `expiresAtEpoch`

| Attribute | Type | Purpose |
|-----------|------|---------|
| pk | String | PK - Item-family prefix + id (`UNIT#<unitId>`, `INVITE#<code>` pointer rows, `CAMPAIGN_JOIN#<campaignId>` guard) |
| sk | String | SK - Item-family suffix (`METADATA`, `POINTER`, `GRANT#<accountId>`, `INVITE#<code>` membership, `UC#...` unit-campaign row, `<uc_sk>#MEMBER#<profileId>` scout membership, `GUARD` on the join-guard row) |
| accountId | String | GSI - Unit owner / grantee account |
| unitId | String | GSI - Unit identifier |
| metadataKey | String | GSI - Human-facing unit label used for duplicate detection |
| catalogId | String | GSI - Catalog referenced by this unit's campaigns |
| profileId | String | GSI - Seller profile owning a unit campaign |
| unitCampaignId | String | GSI - Joined unit campaign identifier (`UC#...`) |
| role | String | UNIT_ADMIN/SCOUT role on a GRANT row |
| status | String | `ACTIVE` on member rows; a member is only counted when its campaign still matches |
| activeInviteCount / adminCount | Number | Invite/admin bookkeeping counters on the unit's METADATA row |
| activeUnitCampaignId | String | On the `CAMPAIGN_JOIN#<campaignId>` GUARD row: the one campaign currently joined; the guard's existence/absence is the join invariant (re-verified inside the publicCreateOrder transaction) |
| expiresAtEpoch | Number | TTL - Auto-delete (invite pointer rows) |
| createdAt / updatedAt | DateTime | Timestamps |

### unit_campaign_ledger
Primary Key: `pk` + `sk` (Composite; ledger families selected by prefix)
Global Secondary Indexes: `profileId-sk-index` (profileId + sk)
TTL: `expiresAtEpoch`

| Attribute | Type | Purpose |
|-----------|------|---------|
| pk | String | PK - Ledger-family prefix + id (`BAL#<unitCampaignId>`, `CUSTODY#<unitCampaignId>#<profileId>`, `MOV#`, `ALLOC#<productId>`, `WE_OWE#<oweId>`, `EVENT#<eventId>`, `SIGNUP#<eventId>#<slotId>`, `EVENT_LOOKUP#<eventId>`, `SCOUT_COMMIT#<profileId>`) |
| sk | String | SK - Ledger entry suffix (product id on BAL/CUSTODY, `<occurredAt>#<movementId>` on MOV, `<productId>#<eventId>` on ALLOC, `<eventId>#<slotId>#<profileId>` on SIGNUP, `<canonicalStart>#<eventId>#<slotId>` on SCOUT_COMMIT, `POINTER` on the EVENT_LOOKUP locator row) |
| profileId | String | GSI - Seller profile the ledger belongs to |
| kernelPhysicalQty / soldInPossessionQty / councilOnOrderQty | Number | Balance columns on BAL rows (integer units; atomically `ADD`ed with a `version` condition) |
| withScoutQty | Number | Custody column on CUSTODY rows (units physically with a scout) |
| remainingQty / reservedQty | Number | Allocation/We-Owe bookkeeping columns |
| version | Number | Optimistic-lock counter, incremented on every balance mutation |
| expiresAtEpoch | Number | TTL - Auto-delete (transient entries) |
| createdAt / updatedAt | DateTime | Timestamps |

### public_order_throttles
Primary Key: `key` (String; no range key)
Global Secondary Indexes: none — reads are key-free; the throttle is a blind `UpdateItem` (`ADD attempts`) keyed by construction
TTL: `expiresAt` (epoch seconds)

| Attribute | Type | Purpose |
|-----------|------|---------|
| key | String | PK - `<shareToken>#<windowStartEpoch>` for public orders, or `UNIT_INVITE_REDEMPTION#<accountId>#WINDOW#<yyyy-MM-ddTHH>` for failed unit-invite redemptions |
| attempts | Number | Atomic counter per window (`ADD :one` on every attempt) |
| expiresAt | Number | TTL - Auto-delete; load-bearing only for storage reclamation (the window in the key means an expired item is never read) |

## Query Flows

### Get User's Profiles
```mermaid
flowchart TD
    A["User Calls listMyProfiles"] -->|Uses accountId| B["Query ACCOUNT→SELLER_PROFILE"]
    B -->|ownerAccountId = accountId| C["Return one page of profiles (capped server-side)"]
```

### Get Campaign with Orders
```mermaid
flowchart TD
    A["User Requests Campaign"] -->|campaignId| B["Query CAMPAIGN by campaignId-index"]
    B -->|Returns Campaign| C["Query CAMPAIGN→CATALOG"]
    C -->|Returns Catalog| D["Query ORDER by campaignId"]
    D -->|Returns Orders| E["Merge Campaign + Catalog + Orders"]
```

### Check Profile Access
```mermaid
flowchart TD
    A["User Accesses Profile"] -->|profileId + accountId| B{Is Owner?}
    B -->|Yes: strongly consistent base-table lookup succeeds| C["Full Access"]
    B -->|No| D["Query SHARE table"]
    D -->|Found entry| E["Check Permissions"]
    E -->|READ/WRITE| F["Validate share against current owner"]
    F -->|ownerAccountId still valid| G["Grant Access"]
    F -->|stale / owner changed| H["Deny Access"]
    D -->|Not Found| H["Deny Access"]
```

### Find Unit's Campaign
```mermaid
flowchart TD
    A["Search Unit Campaign"] -->|unitType + unitNumber + city + state + campaignName + campaignYear| B["Build unitCampaignKey"]
    B -->|unitCampaignKey = Troop#123#Denver#CO#Fall#2025| C["Query CAMPAIGN unitCampaignKey-index"]
    C -->|Returns Campaign| D["Found!"]
```

## Data Flow: Share Profile with Invite Code

```mermaid
sequenceDiagram
    Owner->>Frontend: Generate invite for profile
    Frontend->>GraphQL: CreateInvite(profileId, permissions)
    GraphQL->>Lambda: Generate 16-char code
    Lambda->>INVITE: Put invite (PK: inviteCode)
    Lambda->>INVITE: Set expiresAt = now + expiresInDays (default 14, max 14)
    Lambda->>Frontend: Return invite code & URL
    Frontend->>Owner: Display shareable link
    
    Recipient->>Frontend: Accept invite with code
    Frontend->>GraphQL: AcceptInvite(inviteCode)
    GraphQL->>Lambda: Look up invite
    Lambda->>INVITE: Query by inviteCode (PK)
    Lambda->>SHARE: Create share entry with current ownerAccountId
    Lambda->>INVITE: Delete invite (now consumed)
    Lambda->>Frontend: Success
    Frontend->>Recipient: Profile now accessible
```

## Campaign Totals

`Campaign.totalOrders` and `Campaign.totalRevenue` are denormalized counters on the campaign item, maintained per order write (#746): the order-write pipelines run a `sync_campaign_totals` step that atomically `ADD`s the delta (`+1`/revenue on create, the difference on update, `-1`/negative revenue on delete). On the anonymous `publicCreateOrder` path the update rides INSIDE the order's `TransactWriteItems` (AppSync caps a resolver at 10 functions, so the pipeline has no room for a separate step) — atomic with the order row.

The field resolvers serve the stored counter when the attribute is present (a 0 counter is served, not treated as missing) and fall back to the original on-demand queries on rows that predate the counters: a COUNT query for `totalOrders`, a projected SUM query for `totalRevenue` (rounded to cents — IEEE-754 accumulation drifts).

```mermaid
flowchart TD
    A["Field resolver: Campaign.totalOrders"] -->|attribute present| B["Serve stored counter"]
    A -->|attribute absent (pre-#746 row)| C["Query ORDER by campaignId<br/>Select: COUNT"]
    D["Field resolver: Campaign.totalRevenue"] -->|attribute present| E["Serve stored counter"]
    D -->|attribute absent| F["Query ORDER by campaignId<br/>Project totalAmount only, round to cents"]
    G["Order write (authenticated)"] -->|sync_campaign_totals step| H["ADD counter delta on campaign item"]
    I["publicCreateOrder"] -->|inside TransactWriteItems| H
```

## Index Strategy

```mermaid
graph TD
    subgraph "DynamoDB Tables"
        A["ACCOUNT<br/>PK: accountId"]
        B["SELLER_PROFILE<br/>PK: ownerAccountId + profileId"]
        C["CAMPAIGN<br/>PK: profileId + campaignId"]
        D["ORDER<br/>PK: campaignId + orderId"]
        E["CATALOG<br/>PK: catalogId"]
        F["SHARE<br/>PK: profileId + targetAccountId"]
        G["INVITE<br/>PK: inviteCode"]
        I2["UNIT<br/>PK: pk + sk"]
        J2["UNIT_CAMPAIGN_LEDGER<br/>PK: pk + sk"]
        K2["PUBLIC_ORDER_THROTTLES<br/>PK: key"]
    end
    
    subgraph "Global Secondary Indexes"
        A1["ACCOUNT<br/>GSI: email"]
        B1["SELLER_PROFILE<br/>GSI: profileId"]
        C1["CAMPAIGN<br/>GSI1: campaignId<br/>GSI2: catalogId<br/>GSI3: unitCampaignKey<br/>GSI4: profileId+createdAt"]
        D1["ORDER<br/>GSI1: orderId<br/>GSI2: unitCampaignId+orderSortKey"]
        E1["CATALOG<br/>GSI1: ownerAccountId<br/>GSI2: isPublic+createdAt"]
        F1["SHARE<br/>GSI: targetAccountId"]
        G1["INVITE<br/>GSI: profileId"]
        I1["UNIT<br/>GSI1: accountId+unitId<br/>GSI2: metadataKey+createdAt<br/>GSI3: catalogId<br/>GSI4: profileId+unitCampaignId"]
        J1["UNIT_CAMPAIGN_LEDGER<br/>GSI: profileId+sk"]
        K1["PUBLIC_ORDER_THROTTLES<br/>No GSIs (blind UpdateItem)"]
    end
    
    A --> A1
    B --> B1
    C --> C1
    D --> D1
    E --> E1
    F --> F1
    G --> G1
    I2 --> I1
    J2 --> J1
    K2 --> K1
```

## Permission Model

```mermaid
graph TD
    A["User wants to access Profile"] -->|Strongly consistent base-table check: ownerAccountId = user| B{Is Owner?}
    B -->|Yes| C["✓ Full Access<br/>Read + Write + Delete"]
    B -->|No| D["Query SHARE table"]
    D -->|Share exists| E{Has WRITE?}
    D -->|Share not found| F["✗ No Access"]
    E -->|Yes| G{"ownerAccountId in share still current owner?"}
    E -->|No| H{"ownerAccountId in share still current owner?"}
    G -->|Yes| I["✓ Write Access<br/>Read + Write"]
    G -->|No| F
    H -->|Yes| J["✓ Read-Only Access<br/>Read Only"]
    H -->|No| F
```

## State Management

### Active vs Inactive Campaigns
```mermaid
stateDiagram-v2
    [*] --> Active
    Active --> Inactive: endDate passed or set isActive=false
    Inactive --> Active: set isActive=true
    Active --> Archived: user explicitly archives
    
    note right of Active
        Appears in user's active campaigns list
        Orders can be created
        Shown in dashboards
    end note
    
    note right of Inactive
        Hidden from active list
        Orders cannot be created
        Historical data preserved
    end note
```

## Lifecycle: Order to Revenue

```mermaid
graph LR
    A["Customer places Order<br/>totalAmountCents = value (cents)"] -->|Stored in| B["ORDER table"]
    B -->|Order write| C["sync_campaign_totals step<br/>ADD totalOrders/totalRevenueCents<br/>on the campaign item"]
    C -->|Served from| D["Campaign counters<br/>(field resolvers fall back to<br/>COUNT/SUM on pre-#746 rows)"]
    A -->|Order contains| E["Line items array<br/>priceCents/subtotalCents"]
    E -->|Product quantity| F["Inventory tracking<br/>for reporting"]
```

## TTL: Invite Expiration

```mermaid
flowchart TD
    A["Invite created"] -->|expiresAt = now + N days (default 14, max 14)| B["TTL enabled"]
    B -->|After expiry| C["DynamoDB auto-deletes"]
    C -->|No manual cleanup needed| D["Cost efficient"]
    
    E["Invite accepted"] -->|Before expiration| F["User accepts invite<br/>Create SHARE entry"]
    F -->|Delete INVITE manually| G["Consumed, no TTL wait"]
```

## References

- **GraphQL Schema**: [tofu/application/schema/schema.graphql](../tofu/application/schema/schema.graphql)
- **DynamoDB Infrastructure**: [tofu/application/modules/dynamodb/main.tf](../tofu/application/modules/dynamodb/main.tf)
- **Authorization Rules**: [AGENTS.md](../AGENTS.md#appsync-resolver-only-authorization-posture-71)
- **Developer Guide**: [DEVELOPER_GUIDE.md](DEVELOPER_GUIDE.md)
