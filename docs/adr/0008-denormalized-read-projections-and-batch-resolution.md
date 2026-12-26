# ADR-0008: Denormalized Read Projections and Batch Field Resolution

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates #330, #331, #332, #371, #746)

## Context

List views (`listMyProfiles`, `listMyShares`, campaigns, shared campaigns) previously triggered per-item GSI Queries or `GetItem` N+1 calls from field resolvers. AppSync pipeline functions cannot loop, and DynamoDB `BatchGetItem` caps at 100 keys per call. Additionally, AppSync always executes an attached field resolver and overwrites pipeline-attached values (the #330 `PaymentMethod.qrCodeUrl` trap).

## Decision

### 1. Denormalized `profile.latestCampaignId` (#331)

- `SellerProfile.latestCampaign` and `SharedProfile.latestCampaign` read a denormalized `latestCampaignId` pointing to the latest active campaign by `createdAt`:
  - **Create pipeline**: `set_profile_latest_campaign` SETs the new campaign ID unconditionally.
  - **Update pipeline**: `refresh_latest_campaign_lookup` + `refresh_latest_campaign_write` run only when `input.isActive` is present (`runtime.earlyReturn` otherwise), excluding a just-deactivated ID and re-adding a just-reactivated ID to counter GSI staleness.
  - **Delete pipeline**: same refresh pair runs after `delete_campaign` and before `verify_campaign_delete_propagation`, excluding the just-deleted ID.
- **Read paths**: `listMyProfiles` runs `list_my_profiles` → `batch_latest_campaigns` (single `BatchGetItem` via `templatefile` `${campaigns_table_name}`); pages with 0 or >100 keys skip batching and fall back to the field resolver.
- `seller_profile_latest_campaign_resolver.js` first `runtime.earlyReturn`s `ctx.source.latestCampaign` when attached (zero datastore calls), then tries a single `GetItem` via `latestCampaignId`, and keeps the per-item GSI Query only for unmigrated profiles.
- `batch_get_shared_profiles_fn.js` (`listMyShares`) must explicitly copy `latestCampaignId` into its `SharedProfile` merge (#371 removed the Lambda that did this).
- No backfill required; unmigrated rows work via fallback and migrate on their next campaign mutation.

### 2. Denormalized `campaign.totalOrders` and `totalRevenue` (#746)

- Authenticated order-write pipelines maintain counters (`ADD #totalOrders :count, #totalRevenue :revenue`):
  - `create_order_fn`: `+1` / `totalAmount` inside its `TransactWriteItems` (conditioned on campaign existence and `attribute_not_exists(deletionPending)` so an order cannot commit during deletion; trailing `sync_campaign_totals` early-returns)
  - `update_order_fn`: `count: 0`, delta rounded to cents (only when `lineItems` changes and delta is non-zero)
  - `delete_order_fn`: `-1` / `-totalAmount` (omitted on idempotent no-op delete; ordered before `verify_order_delete_propagation`)
- `publicCreateOrder` already uses **10 pipeline functions** (AppSync's hard cap), so its counter update rides inside `create_public_order`'s `TransactWriteItems` merged with the ARCH-1 existence guard (DynamoDB rejects two operations on the same item in one transaction).
- Bulk-delete paths (`delete_campaign_orders` Lambda, admin user deletion) omit counter updates because they only leave the campaign row alive on partial failure (accepted drift documented in `increment_public_order_count_fn.js`).
- Field resolvers (`campaign_total_orders_resolver.js`, `campaign_total_revenue_resolver.js`) are `APPSYNC_JS` unit resolvers that early-return the stored counter (including `0`) and fall back to COUNT/SUM queries rounded to cents in JS (VTL lacks `$math.roundTo`, and IEEE-754 accumulation drifts: `19.99 * 3 = 59.970000000000006`).

### 3. Batch-resolving `Campaign.catalog` / `SharedCampaign.catalog` (#332)

- The field resolver pipeline's first step, `check_source_catalog_fn.js`, early-returns whenever `catalog` is already attached on `ctx.source`.
- AppSync list pipelines (`batch_get_catalogs_fn.js`, `batch_get_shared_campaign_catalogs_fn.js`, `js-resolvers/lib/batch_catalogs.js`) batch up to 100 distinct IDs.
- Admin Lambdas (`admin_get_user_campaigns`, `admin_get_user_shared_campaigns` in `src/handlers/admin_user_reads.py` / `admin_operations.py`) use chunked `BatchGetItem` (100-key chunks + `UnprocessedKeys` retry) with no page-size cap.
- Preserve per-type contracts: `Campaign.catalog` returns the raw item including soft-deleted catalogs; `SharedCampaign.catalog` maps soft-deleted or missing catalogs to `null`. Always set `catalog = null` for missing IDs (never omit the key, which would re-trigger the field resolver).

## Consequences

- Any new campaign-creating mutation must maintain `latestCampaignId`.
- Any new order-write path must maintain `totalOrders`/`totalRevenue`.

## References

- `tests/unit/test_appsync_pipeline_functions.py::test_order_write_pipelines_sync_campaign_totals`
- `tests/unit/test_public_order_write_path.py::test_public_create_order_pipeline_order`
- `tofu/application/appsync/js-resolvers/sync_campaign_totals_fn.js`
- `tofu/application/appsync/js-resolvers/lib/batch_catalogs.js`
