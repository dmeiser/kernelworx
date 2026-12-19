## What this solves

A Scout Campaign can no longer join a Unit Campaign that uses a different catalog, and a joined Scout Campaign's `catalogId` can no longer be changed while the join is live. Editing a joined campaign's name, dates, or active status from Campaign Settings (which resends the current `catalogId`) still saves normally. Orders and Unit stock/custody balances stay anchored to the same catalog, including when a join and a catalog edit overlap at commit time.

## What was wrong

- `joinUnitCampaign` (`src/handlers/unit_operations.py:1843-1851`) never compared the Scout Campaign's `catalogId` against the Unit Campaign's `catalogId`, and its transaction only checked that the Scout Campaign row existed (`src/utils/unit_campaign_models.py:977-1014`), leaving a window for a concurrent catalog edit to slip a mismatched join in.
- `updateCampaign` (`tofu/application/appsync/js-resolvers/update_campaign_fn.js`) updated `catalogId` unconditionally. Reading the membership guard in a separate pipeline step leaves a TOCTOU window before the write, and the campaign snapshot comes from the eventually consistent `campaignId-index` GSI (`lookup_campaign_fn.js`), so an apparent no-op against a stale snapshot could overwrite a newer live catalog.

## What changed

- **Join path (`src/handlers/unit_operations.py`, `src/utils/unit_campaign_models.py`):** `_join_scout_profile` returns the Scout Campaign row it already reads, and `_require_join_catalog_match` compares both catalogs after normalizing with `ensure_catalog_id`. `campaign_latest_link_action` now conditions the join transaction on `attribute_exists(#campaignId) AND #catalogId = :expectedCatalogId`, pinning the exact catalog the join validated. A concurrent catalog edit cancels the entire join transaction (`CONFLICT`) with no membership, guard, or link written.
- **`updateCampaign` pipeline (`tofu/application/appsync/js-resolvers/update_campaign_fn.js`, `functions_campaigns.tf`, `resolvers_mutations.tf`):**
  - `check_joined_campaign_catalog_fn.js` runs between `verify_update_catalog_access` and `update_campaign` (9 pipeline functions, within AppSync's 10-function cap) and refuses an actual catalog move with `INVALID_INPUT` when the membership guard shows an active join.
  - **Same-catalog settings save:** when the supplied `catalogId` normalizes to the snapshot's current catalog, `update_campaign_fn.js` leaves `catalogId` out of the `SET` expression and issues a single-table conditional `UpdateItem` (`attribute_exists(#campaignId) AND #catalogId = :expectedCatalogId`). A joined campaign can save its other settings, and a stale snapshot fails the condition (`CONFLICT`) without overwriting the live catalog.
  - **Actual catalog change:** the write runs as a `TransactWriteItems` (loaded via `templatefile()` with the `campaigns` and `unit_campaigns` table names) combining the snapshot-conditioned `UpdateItem` with a `ConditionCheck` on the `MEMBERSHIP_GUARD` row requiring `attribute_not_exists(activeUnitCampaignId)`. Whichever transaction commits first wins; the loser is cancelled.
- **Tests:** join catalog-mismatch and prefix-normalization tests, a join-vs-catalog-edit commit race test, model-level condition cancellation, pipeline-order and `templatefile()` wiring tests, and 17 `update_campaign_fn` / `check_joined_campaign_catalog_fn` JS tests covering actual catalog moves, same-catalog settings saves with `catalogId`, stale snapshots, and guard pins.

## How it was verified

- Pre-fix check: `uv run pytest tests/unit/test_unit_campaign_operations.py::test_join_refuses_a_scout_campaign_on_a_different_catalog --no-cov -q` failed against the unmodified handler; with the fix it passes.
- `uv run ruff check src/ tests/`, `uv run mypy src/`, and `uv run xenon --max-average A --max-absolute B --exclude '*payment_methods.py,*logging.py' src/` — all clean.
- `uv run pytest tests/unit --cov=src --cov-fail-under=100 -q` — 4593 passed, 2 skipped; coverage 100.00%.
- `npm run test:js-resolvers` — 1471 passed, 0 failed; `npm run build:resolvers` — bundled successfully; `npm run test:guards` — 788 passed.
- `tofu fmt -check` on both modified `.tf` files — clean.
- Frontend (no frontend files changed): cspell (489 files, 0 issues), `npm run lint`, `npm run typecheck` clean; local Vitest hit load-induced 20s timeouts in `ShowSellReportPage.test.tsx` and `ShowSellSalesDesk.test.tsx` under the full 213-file parallel run, and both passed in isolation (68/68). Local `npm ci` in `frontend/` required `--allow-remote=all` under npm 12 for the pinned SheetJS CDN tarball (`EALLOWREMOTE`).

## Risk

- Campaigns already joined with a mismatched catalog before this change are not backfilled or altered; the invariant applies to new joins and subsequent catalog moves. Leaving the roster clears `activeUnitCampaignId` and permits a catalog change again.
- Rollback is reverting this PR; no schema or data migration is involved.
