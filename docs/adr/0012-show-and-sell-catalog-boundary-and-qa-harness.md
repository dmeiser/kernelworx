# ADR-0012: Show & Sell Catalog Boundary, QA Fixture Ownership, and Acceptance Harness

- **Status**: Accepted
- **Date**: 2026-12-20 (consolidates WORK-161, WORK-162, WORK-201)

## Context

Show & Sell integrates unit-level inventory/custody with existing Scout campaigns and requires repeatable QA against `https://dev.kernelworx.app` without committing credentials or letting CI touch fixture accounts.

## Decision

### 1. Catalog boundary between joined Scout Campaign and Unit Campaign (WORK-161)

- `createOrder` prices line items in the catalog of the Campaign named in the input (`get_campaign_for_order_fn.js` stashes that Campaign's `catalogId` and the pipeline's `get_catalog_fn.js` resolves product IDs against it — not the `getCatalog` query resolver).
- Unit Campaign inventory, custody, and event product identity are keyed to the Unit Campaign's immutable `catalogId`, and no product ID crosses catalogs (`UNIT-06`, `CYCLE-01`).
- The join-time identity check and post-join drift guard have landed, so a joined pair can no longer diverge by catalog: the join itself is refused when the Scout Campaign's catalog does not match the Unit Campaign's catalog (`unit_campaign_operations.py`), and the AppSync resolver refuses a catalog change on a joined Campaign (`check_joined_campaign_catalog_fn.js`). `unitCampaignRoster` exposes `scoutCampaignCatalogId` (null if unreadable) so callers can compare IDs before writing.
- Scout names on roster rows resolve via `profileId-index` GSI on `profiles` (`unit_campaign_models.seller_display_name`); `roster_display` batch-reads joined `campaigns` via `batch_get_chunked` (already permitted by `lambda_unit_tenant_dynamodb`).

### 2. QA fixture ownership (`scripts/qa_fixture.py`, WORK-201 / WORK-162)

- `scripts/qa_fixture.py` (`status` / `up` / `down` / `sweep`) is the **only** supported way to provision, tear down, or sweep the five `qa-show-sell-{admin,admin2,scout,outside,api}@dev.kernelworx.app` identities in dev pool `us-east-1_sDiuCOarb`. Do not add boto3/Cognito provisioning paths to test code.
- **Preview group (`show-sell-preview`)**: retired and unused — `frontend/src/ShowSellRoutes.tsx` no longer gates the `/show-sell/*` tree (WORK-183 removed the gate), so no identity is a member of `show-sell-preview` and the group stays provisioned in `tofu/application/modules/cognito/main.tf` with no reader.
- **Secrets file**: `scripts/qa_fixture.py` writes `$QA_FIXTURE_SECRETS_FILE` (default `~/.kernelworx/qa-fixture-secrets.json`, mode `0600`) using `json.dump` with alphabet `letters + digits + "!@#$%^&*-_+="`. Do not shell-source it; parse it as JSON and quote values (loader in `tests/e2e/README.md`).
- **Pool identity shape**: dev pool stores `Username` as the UUID `sub` (except `Google_<id>` federated rows) even though `username_attributes = ["email"]`; join rows on `sub`, never `Username`.
- **Client ID**: dev pool contains 18 app clients all named `KernelWorx-Web`; always pass `TEST_USER_POOL_CLIENT_ID` explicitly instead of resolving by name.
- **Teardown & sweep invariants**: `down` deletes rows before identities; `sweep` uses typed `kind=value` tokens and reviewed per-key rules (exact identity beats attribution for active-join guards and idempotency markers); `InventoryMovement` rows are `HISTORY` (never swept); `BLOCKED` tables reflect IAM denials (`kernelworx-qa-ue1-dev` can scan only the three swept tables); `kept` survives exit 0 while `UNKNOWN` fails closed. Full details and WORK-162 Amendment B acceptance rules live in `docs/QA_FIXTURE_RUNBOOK.md`.

### 3. Acceptance harness posture (`tests/e2e/test_smoke_show_sell.py`)

- Marked `slow`, never `smoke`; **no CI workflow may run it or reference the fixture identities** (guarded by `tests/unit/test_show_sell_acceptance_harness.py`). It is a reproducible record, not a substitute for QA execution.
- `publish_base_url()` in `tests/e2e/utils/show_sell_graphql.py` (called by `target_origin`) writes `TEST_QA_SHOW_SELL_BASE_URL` into `E2E_BASE_URL` before navigation.
- **Artifact hygiene** (`tests/e2e/utils/show_sell_evidence.py`): start Playwright trace *after* login; overwrite 16-char fixture codes with a same-length placeholder (traces are NDJSON with byte offsets); any password found in an artifact fails the run.
- **Screenshot masking**: `_screenshot` requires explicit `masks` using `CODE_MASK_SELECTORS` because `UnitCampaignWorkspacePage.tsx` renders live join codes (`data-testid="join-code"`).
- **ID spelling normalization**: compare through `profile_key` / `bare_account_id` (`PROFILE#<uuid>` vs `ACCOUNT#<sub>` vs bare UUIDs).
- **Four-slot GraphQL error extraction**: decorated Lambdas emit `extensions.code`/`extensions.errorCode`; AppSync JS resolvers emit top-level `errorType` + `errorInfo.errorCode` with no `extensions` or `details`. `show_sell_graphql.py:error_summaries` reads all four slots (do not match message text).

## References

- `docs/QA_FIXTURE_RUNBOOK.md`
- `tests/e2e/README.md`
- `scripts/qa_fixture.py`
- `tests/e2e/test_smoke_show_sell.py`, `tests/e2e/utils/show_sell_graphql.py`, `tests/e2e/utils/show_sell_evidence.py`
- `tests/unit/test_show_sell_acceptance_harness.py`
- `docs/specs/show_sell/SHOW_AND_SELL_EXISTING_APPLICATION_IMPACT.md`, `SHOW_AND_SELL_GRAPHQL_API.md`
