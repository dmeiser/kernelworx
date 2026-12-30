# KernelWorx Rewrite & Show & Sell Specification (API Gateway REST v1 + Python 3.14 Lambda + htmx + Floci)

> [!IMPORTANT]
> **Phases 7–10 Show & Sell Parity & Clean-URL Addendum:** Phases 0–6 below established the core API Gateway REST v1 + Python 3.14 + HTMX + Floci architecture. For all post-Phase-6 Show & Sell, Unit, Inventory, Multi-Kid Parent `/show-sells`, Global `/campaign-reports`, and Clean Slash-URL requirements ported from `origin/dev` (`#1247`–`#1262`), `docs/specs/HTMX_SHOW_AND_SELL_PARITY_PLAN.md` is authoritative and supersedes any conflicting Phase 3–6 rules below (such as `SCHEDULED`-only cancellation/slots, immutable event windows, or exposed seller-campaign pickers on `/join`).

**Status:** Approved Handoff Specification  
**Base Commit:** `origin/main` (`f3c8a771`) on branch `feat/htmx-apigw-floci`  
**Target Architecture:** Amazon API Gateway REST API (v1) + `AWS_PROXY` Python 3.14 Lambdas + Jinja2 + htmx + Semantic `--brand-*` CSS + TypeScript Browser Islands (In-Browser Reporting, Auth, POS, QR) + Floci Local Emulation

---

## 1. Objectives, Scope, and Cost Guardrails

### 1.1 Core Objectives

1. **Retire AWS AppSync completely:** Delete `tofu/application/modules/appsync/`, all AppSync JS/VTL resolvers (`tofu/application/appsync/`), `tofu/application/schema/schema.graphql`, `scripts/build-resolvers.mjs`, `scripts/appsync-ensure-resolver-order.sh`, and the 365-day expiring public-orders API key rotation workflow (`docs/PUBLIC_API_KEY_RUNBOOK.md`).
2. **Migrate the existing application from React/MUI/Apollo to htmx + lightweight TypeScript islands** with **automated pixel-perfect (`0`-layout-shift) visual proof** on every retained `origin/main` screen and **passing E2E smoke coverage** across all workflows.
3. **Deliver the complete Units, Unit Campaigns, Inventory, Scout Custody, Order Fulfillment, Show & Sell, We Owe, Finalization, and In-Browser Reporting feature set** natively in the new htmx + API Gateway REST v1 architecture with **zero legacy split-brain**:
   * **Zero production users = clean breaking domain consolidation:** Retire `SharedCampaign` completely (replacing it with `Unit` -> `UnitCampaign`), standardize **all money fields across the entire system on integer cents (`*Cents: int`)**, and retire server-side reporting (`getUnitReport`, `src/handlers/campaign_reporting.py`, `src/utils/report_limits.py`, and `unit-reporting` Lambda).
   * **100% browser-only reporting, CSV/XLSX exports, offline-capable printable sheets, and `.ics` calendar generation:** No server-generated report tables, CSV/XLSX/PDF/HTML report documents, `.ics` responses, or S3 `reports/*` outputs may exist anywhere in the backend.
4. **Prove the entire stack locally against Floci (`http://localhost:4566`):** Every OpenTofu resource (except CloudFront/ACM/Route53/WAF edge wrappers), API Gateway REST v1 authorizer/route, Docker Python 3.14 Lambda, DynamoDB transaction, S3 presigned upload, REST wire-security test, concurrency race, visual parity diff, and Playwright E2E user story must run and pass locally against **Floci**.

### 1.2 Hard Cost Guardrails ($10.00/mo Account Budget)

Both `dev` and `prod` enforce a **$10.00/month AWS budget** and a **$1.00/day anomaly threshold** (`tofu/bootstrap/budgets/`). Four rules keep idle spend near **$0.02/month** and peak-season spend under **$3.00/month**:

1. **No API Gateway Stage Cache (`cache_cluster_enabled = false`):** The smallest `0.5 GB` cache cluster costs ~$14.60/month per stage 24/7 while API Gateway still charges $3.50/1M requests on cache hits. All caching uses **browser HTTP disk cache (`Cache-Control: private`) + client in-memory state + warm-Lambda process-memory TTL cache (`$0.00/mo`)**.
2. **No steady-state Regional WAF (`aws_wafv2_web_acl_association` omitted):** A Regional WAF costs $7.00/month fixed per environment. Keep the existing **$0.00/month `CLOUDFRONT`-scoped WAF** bundled into the **CloudFront Free pricing plan**, reserving REST v1's Regional WAF compatibility strictly for break-glass incident response.
3. **No CloudFront tier upgrade:** Stay within the **CloudFront Free plan's 5-behavior hard limit** (`default S3` + `/api/*` + `/l*` + `/oauth2/*` + `/.well-known/*`), swapping `/graphql` 1-for-1 with `/api/*`.
4. **No direct API Gateway -> DynamoDB VTL integrations:** Route 100% of API endpoints through `AWS_PROXY` Python 3.14 Lambdas (`arm64` in AWS). AWS Lambda's permanent monthly free tier (`1M` requests + `400,000` GB-seconds) covers ~32M 50 ms executions at 256 MB, and past 1M requests REST v1 + Lambda ($3.70/1M) remains cheaper than AppSync ($4.00/1M) with zero VTL maintenance and full Floci fidelity.

### 1.3 Canonical Terminology Gate

All UI templates, error messages, and exported files must use:
* **`"Show & Sell"`** / **`"Show & Sells"`** — never `"Show and Sell"`, `"Show-and-Sell"`, or `"S&S"`.
* **`"We Owe"`** — always modeled and labeled as a product delivery obligation, never as a payment status.
* **`"Unit Admin"`** (with `"Unit Kernel"` allowed only as explanatory copy where specified; stored role is `UNIT_ADMIN` only).

---

## 2. System & Edge Architecture

```mermaid
flowchart LR
    subgraph Browser["Browser (htmx + TS Web Component Islands)"]
        Shell["Static S3 Shell (index.html + meta CSP)"]
        HTMX["htmx + @alpinejs/csp + .kw-* CSS"]
        Auth["<kw-auth-form> (Cognito SRP / Passkeys / TOTP)"]
        Rep["<kw-report-viewer> / <kw-print-sheets> / <kw-ics-button>"]
        POS["<kw-sales-desk> / <kw-finalization-form> / <kw-qr-uploader>"]
        DiskCache["Browser HTTP Disk Cache (GET Cache-Control: private)"]
    end

    subgraph Edge["CloudFront Free Plan ($0/mo) + CloudFront WAF"]
        CF_S3["Default (*) -> S3 Static Bucket (OAC)"]
        CF_Auth["/l*, /oauth2/*, /.well-known/* -> Cognito Custom Domain"]
        CF_API["/api/* -> API Gateway REST v1 (X-Origin-Verify)"]
    end

    subgraph APIGW["API Gateway REST v1 (cache_cluster_enabled = false)"]
        CognitoAuth["COGNITO_USER_POOLS Authorizer (/api/ui/*, /api/v1/*)"]
        PublicRoute["Unauthenticated + Method Throttling (/api/public/*)"]
    end

    subgraph Compute["Scoped Per-Domain Python 3.14 Lambdas"]
        Router["@http_handler (Origin + MFA + Error Mapper + Jinja2)"]
        Domain["src/domain/* (Pure Frozen Data Classes) + src/storage/uow.py"]
        MemCache["Warm-Lambda TTL Cache (Public Catalogs Only)"]
        DDB[("10 DynamoDB On-Demand Tables")]
        S3Exports[("S3 Exports Bucket (Payment QR Codes Only)")]
        SES["Amazon SES (Public Order Emails)"]
    end

    Shell --> CF_S3
    HTMX --> DiskCache --> CF_API
    Rep --> DiskCache
    POS --> CF_API
    Auth --> CF_Auth
    CF_API --> CognitoAuth & PublicRoute --> Router --> Domain
    Domain --> MemCache --> DDB
    Domain --> S3Exports & SES
```

### 2.1 Static S3 Document Shell + `/api/*` Hypermedia Split

1. **Default S3 Behavior (`*`, `403`/`404` -> `/index.html`):** Serves the static document shell (`index.html` carrying the sole `<meta http-equiv="Content-Security-Policy">` tag), `variables.css`, `kw-ui.<hash>.css`, self-hosted `.woff2` fonts, `htmx.min.js`, `@alpinejs/csp`, and the four TypeScript Web Component island bundles.
2. **Bearer Header Auth (Zero Cookie-CSRF, Zero Lambda Authorizer):** Top-level navigations (`/scouts`, `/units`, `F5` reload) load the cached `index.html` shell in ~10 ms; the boot script attaches `Authorization: Bearer <idToken>` via `htmx:configRequest` and `fetch()`, allowing API Gateway REST v1 to use its **free built-in `COGNITO_USER_POOLS` authorizer**.
3. **CloudFront `/l*` Reservation:** `/l*` proxies to Cognito (`login.<env>.kernelworx.app`). Never introduce any browser route or static asset path starting with lowercase `/l` (reserve `/login` and `/logout` exclusively).

---

## 3. Security Posture & HTTP Error Contract

### 3.1 Security Continuity Matrix

| Control | Requirement |
| --- | --- |
| **Edge WAF** | Preserve single `CLOUDFRONT`-scoped WAF (`AWSManagedRulesCommonRuleSet` Block in `prod`, Count in `dev`; 2000 req/300s IP rate limit excluding GitHub Actions IPv4 CIDR set). Zero `REGIONAL` WAFs or `aws_wafv2_web_acl_association` resources (`tests/unit/test_edge_security.py`). |
| **Direct-Origin Protection** | CloudFront injects a secret `X-Origin-Verify` custom origin header on `/api/*`; `@http_handler` rejects missing/wrong headers with `403` whenever `ORIGIN_VERIFY_SECRET` is configured (`dev`/`prod`), backed by REST v1 stage/method burst & rate limits. |
| **Cognito MFA & Passkeys** | Preserve `KernelWorx-Web` client targeting (`list_user_pool_clients` by name, never `--max-results 1`), `FactorConfiguration=MULTI_FACTOR_WITH_USER_VERIFICATION` WebAuthn CLI workaround, and `pre_token_generation.py` `V2_0` boolean `mfa` claim. `@http_handler` enforces `claims.get("mfa") in (True, "true")` on all MFA-gated routes (`403 MFA_REQUIRED` + `HX-Trigger: {"kw:mfa-required": true}`) and `ADMIN` in `cognito:groups` on `/api/*/admin/*`. |
| **CSRF Defense** | `Authorization: Bearer <idToken>` only (never cookies). Every state-changing request (`POST`, `PUT`, `PATCH`, `DELETE`) on authenticated routes must also carry `HX-Request: true` or `X-Requested-With: fetch`. |
| **Two-Phase Ownership & Unit Authz** | SellerProfile ownership is decided **only** by a strongly consistent base-table `GetItem` `{ownerAccountId: ACCOUNT#<sub >, profileId}`—never from the eventually consistent `profileId-index` GSI (used only on miss to locate the profile and validate `share.ownerAccountId == profile.ownerAccountId`). Unit Admin access is decided **only** by a strongly consistent `GetItem` `{pk: UNIT#<unitId>, sk: GRANT#<sub >}` on `units`. Global `ADMIN` never implies Unit access. |
| **Per-Domain IAM Isolation** | Delete `aws_iam_role.appsync_service`. Every Lambda runs under a scoped domain IAM role (`tofu/application/modules/iam/main.tf`) with no `dynamodb:Scan` on tenant tables (except bounded admin account search). Cognito destructive actions (`AdminDeleteUser`, `AdminResetUserPassword`, `AdminLinkProviderForUser`, `ListUsers`, `AdminGetUser`) remain exclusively on `lambda_admin_execution` (`admin-operations`, `delete-account`, `pre-signup`, `pre-token-generation`). Every `ListUsers` filter uses `cognito_user_filter(...)`. |
| **XSS & Tightened CSP** | Jinja2 uses `autoescape=select_autoescape(["html", "htm", "xml"])` globally; a CI AST guard rejects `\| safe` and `Markup(...)` outside allowlisted unit-tested helpers (`mui_icons.py`). Retiring Emotion/MUI lets `frontend/index.html` drop `'unsafe-inline'` from `style-src` (`default-src 'self'; font-src 'self'; style-src 'self'; script-src 'self'; ...`). Payment QR `<img>` tags keep `referrerPolicy="no-referrer"` and `crossOrigin="anonymous"`. |
| **Public Order Abuse Alarms** | Retire expiring AppSync API keys. Protect `/api/public/*` with REST v1 method burst/rate throttling + per-campaign share/receipt capability tokens + `public_order_throttles` caps. Migrate `PUBLIC_ORDER_TOKEN_MISMATCH`, `PUBLIC_ORDER_CAP_REJECTED`, `INVITE_REDEMPTION_THROTTLE`, and `4XXError` alarms (`tofu/application/modules/alarms/main.tf`) to API Gateway and Lambda log groups. |

### 3.2 Canonical HTTP Status & Error Vocabulary

| Condition | HTTP Status | `ErrorCode` | Notes |
| --- | --- | --- | --- |
| Missing/expired/invalid JWT | `401` | `UNAUTHORIZED` | Triggers client token refresh or sign-in redirect |
| Authenticated caller missing enrolled MFA | `403` | `MFA_REQUIRED` | Triggers `<kw-mfa-dialog>` modal |
| Disallowed action on a visible resource (`READ` share mutating, non-admin parent entering event sale or cancelling event, `READ` share requesting calendar data) | `403` | `FORBIDDEN` | Never leaks cross-tenant existence |
| Unknown ID, cross-tenant Unit/Profile/Event/WeOwe, inactive/unknown `joinCode`, expired/revoked/used `inviteCode`, missing S3 QR key | `404` | `NOT_FOUND` | Indistinguishable across non-existent vs. unauthorized tenants |
| Malformed field, negative/non-integer cents, extra client price fields on sale, reused `idempotencyKey` with different payload fingerprint | `400` / `422` | `INVALID_INPUT` | `422` swaps inline validation feedback partial on `/api/ui/*` forms |
| Stale `expectedVersion`, illegal event state (`FINALIZED`/`CANCELLED`), overlapping stock/slot conflict, sole-admin removal, We Owe/rounding blocker, >90-item write | `409` | `CONFLICT` | Carries authorized `details.subcode` (`VERSION_MISMATCH`, `STALE_SALE_REVISION`, `WE_OWE_VERSION_STALE`, `OPERATION_TOO_LARGE`, `DUPLICATE_PAYMENT_METHOD_NAME`, `PAYMENT_METHOD_LIMIT_REACHED`) |
| 11th failed Unit invite redemption in one UTC hour or public order throttle cap | `429` | `RATE_LIMIT_EXCEEDED` / `PUBLIC_ORDER_LIMIT_EXCEEDED` | Audited via structured log metric filter |
| DynamoDB/Cognito throttling (`ProvisionedThroughputExceededException`, `RequestLimitExceeded`, `TransactionConflictException`) | `503` | `RESOURCE_BUSY` | Marked retryable for dataset page loader |

---

## 4. Physical Storage Architecture (10 DynamoDB Tables)

Total DynamoDB tables: **10** (`9` on `origin/main` − retired `shared_campaigns` + `units` + `unit_campaign_ledger`), all `PAY_PER_REQUEST` with point-in-time recovery, deletion-protection variables, and `scripts/ephemeral-recover-common.sh` import coverage.

### 4.1 Retained & Extended Existing Tables (8 Tables)

1. **`accounts`** (`PK = accountId`; GSIs `email-index`, `emailSearchIndex`) — unchanged; personal payment methods remain in `preferences.paymentMethods` with snapshot-conditioned optimistic locking.
2. **`profiles`** (`PK = ownerAccountId`, `SK = profileId`; GSI `profileId-index`) — retains denormalized `latestCampaignId`.
3. **`shares`** (`PK = profileId`, `SK = targetAccountId`; GSI `targetAccountId-index`) — stores `ownerAccountId` and `permissions` (`READ`, `WRITE`).
4. **`invites`** (`PK = inviteCode`; GSI `profileId-index`; TTL `expiresAt`) — atomic single-use profile share redemption (`TransactWriteItems` conditional `Delete` on `invites` + `Put` on `shares`).
5. **`catalogs`** (`PK = catalogId`; GSIs `ownerAccountId-index`, `isPublic-createdAt-index`):
   * Store product prices as integer **`priceCents`** (no float `price`).
   * Updating a catalog preserves existing `productId` values for products supplied with `productId`, mints `PRODUCT#<uuid>` only for new entries omitting `productId`, and rejects unknown `productId`s (`INVALID_INPUT`). Product name is display text only, never identity.
6. **`campaigns`** (`PK = profileId`, `SK = campaignId`; GSIs `campaignId-index`, `catalogId-index`, `profileId-createdAt-index`; drop unused `unitCampaignKey-index` once `SharedCampaign` is retired):
   * Store denormalized `totalOrders` (int) and **`totalRevenueCents`** (int).
   * Add historical nullable `unitId` and `unitCampaignId` stamped on join (active eligibility always comes from `UnitCampaignMembership.status == ACTIVE`, not this field).
7. **`orders`** (`PK = campaignId`, `SK = orderId`; GSIs `orderId-index` and new **`unitCampaignId-orderSortKey-index`** where `orderSortKey = <YYYY-MM-DDTHH:MM:SS.ffffffZ>#<orderId>` in canonical UTC):
   * Store **`totalAmountCents`** on the order and **`pricePerUnitCents`**, **`subtotalCents`**, stable **`lineItemId`** (UUID), and integer **`fulfilledQuantity`** (`>= 0`) on every `lineItems` entry.
   * Stamp immutable nullable `unitId` and `unitCampaignId` from the Campaign's active `UnitCampaignMembership` at order creation (never modified by later membership removal) plus `fulfillmentVersion: int` (initial `0`).
   * Embed bounded **`fulfillments`** list directly on the `Order` item (`{ fulfillmentId, lineItemId, productId, quantity, source, recordType, reversalOfFulfillmentId, occurredAt, actorAccountId, movementId }`), eliminating any separate `order_fulfillments` table.
8. **`public_order_throttles`** (`PK = key`; TTL `expiresAt`):
   * Continues enforcing public-order caps and also stores hourly failed Unit-invite redemption counters under `key = UNIT_INVITE_REDEMPTION#<accountId>#WINDOW#<yyyy-MM-ddTHH>` (only failed attempts increment; attempt 11 in one UTC hour raises `429 RATE_LIMIT_EXCEEDED`; successful redemptions and idempotent replays of completed redemptions never increment it).

### 4.2 New Table 1: `units` (`PK = pk`, `SK = sk`, TTL = `expiresAtEpoch`)

Replaces `shared_campaigns`.

| `pk` | `sk` | Entity & Attributes |
| --- | --- | --- |
| `UNIT#<unitId>` | `METADATA` | `Unit`: `unitId`, `unitType`, `unitNumber`, `city`, `state`, `displayName` (auto-generated when omitted), `metadataKey` (`casefold(type#number#city#state)` for duplicate warning only), `timezone` (IANA), `splitDefault` (`EQUAL` \| `TIME_WORKED`), `councilNeedBasis` (`PHYSICAL_STOCK` \| `AFTER_ASSIGNMENTS`), `adminCount` (`>= 1`), `activeInviteCount` (`0..20`), embedded `paymentMethods` list (`<= 50` custom items: `{ paymentMethodId, displayName, normalizedName, qrCodeS3Key, pendingCleanupS3Keys, isActive, version, createdAt, updatedAt, createdByAccountId, updatedByAccountId }`), `version`, audit fields. |
| `UNIT#<unitId>` | `GRANT#<accountId>` | `UnitAccessGrant`: `unitId`, `accountId`, `role` (`UNIT_ADMIN`), `createdByAccountId`, `createdAt`. |
| `UNIT#<unitId>` | `INVITE#<inviteCode>` | `UnitInvite`: 16-char code, `unitId`, `createdByAccountId`, `createdAt`, `expiresAt` (`<= 14` days), `expiresAtEpoch`. |
| `INVITE#<inviteCode>` | `POINTER` | Atomic lookup pointer `{ unitId, expiresAt, expiresAtEpoch }`. |
| `UNIT#<unitId>` | `CAMPAIGN#<unitCampaignId>` | Unit-scoped listing entry for `UnitCampaign`s. |
| `UC#<unitCampaignId>` | `METADATA` | `UnitCampaign`: `unitCampaignId`, `unitId`, `campaignName`, `campaignYear`, immutable `catalogId`, `joinCode`, `isActive`, `version`, audit fields. |
| `JOIN#<joinCode>` | `POINTER` | Unique join-code pointer `{ unitCampaignId, unitId, isActive }`. |
| `UC#<unitCampaignId>` | `MEMBER#<profileId>` | `UnitCampaignMembership`: `unitCampaignId`, `unitId`, `profileId`, immutable `campaignId`, `status` (`ACTIVE` \| `REMOVED`), `joinedByAccountId`, `joinedAt`, `removedByAccountId`, `removedAt`, `version`. |
| `CAMPAIGN_JOIN#<campaignId>` | `GUARD` | Cross-campaign lock `{ campaignId, profileId, activeUnitCampaignId, membershipVersion, updatedAt }` ensuring a Scout Campaign holds at most one `ACTIVE` membership across all Unit Campaigns. |
| `IDEM#<actorId>#<op>#<scope>` | `IDEM` | 7-day TTL idempotency marker (`expiresAtEpoch`, `status`, `requestFingerprint`, `resultPayload`). (`createUnit` uses `scope = BOOTSTRAP`; `redeemUnitInvite` uses `scope = <inviteCode>`.) |

**Sparse GSIs on `units` (4):** `accountId-unitId-index` (on `GRANT#*`), `metadataKey-createdAt-index` (on `UNIT#*/METADATA`), `catalogId-index` (on `UC#*/METADATA`), and `profileId-unitCampaignId-index` (on `MEMBER#*`).

### 4.3 New Table 2: `unit_campaign_ledger` (`PK = pk`, `SK = sk`, TTL = `expiresAtEpoch`)

Co-locating a Unit Campaign's operational state under `PK = UC#<unitCampaignId>` allows single-Query dataset assembly and `<200ms` zero-scan test partition teardown.

| `pk` | `sk` | Entity & Attributes |
| --- | --- | --- |
| `UC#<unitCampaignId>` | `BAL#<productId>` | `InventoryBalance`: `kernelPhysicalQty`, `soldInPossessionQty`, `councilOnOrderQty`, `version`. |
| `UC#<unitCampaignId>` | `CUSTODY#<profileId>#<productId>` | `ScoutCustodyBalance`: `profileId`, `campaignId`, `productId`, `withScoutQty`, `version`. |
| `UC#<unitCampaignId>` | `EVENT#<showAndSellId>` | `ShowAndSell`: `showAndSellId`, `unitId`, `unitCampaignId`, `locationName`, optional `address`, immutable `startAt`/`endAt`, `status` (`SCHEDULED` \| `ACTIVE` \| `ENDED` \| `FINALIZED` \| `REOPENED` \| `CANCELLED`), `splitMethod`, `weOweEnabled`, embedded `slots` (`1..20`: `{ slotId, label, startAt, endAt, capacity, activeCount }`), `productIds`, `roundingDraftByProfileId`, `approvedFinalizationId`, `latestFinalizationId`, `cancellationReason`, `version`, audit fields. |
| `EVENT_LOOKUP#<showAndSellId>` | `POINTER` | Tenancy lookup `{ unitId, unitCampaignId }`. |
| `UC#<unitCampaignId>` | `ALLOC#<productId>#<showAndSellId>` | `EventInventoryAllocation`: denormalized `startAt`/`endAt`, `status` (`OPEN` \| `RELEASED` \| `CANCELLED`), `allocatedQty`, `soldQty`, `releasedQty`, `remainingQty`, `version`. |
| `UC#<unitCampaignId>` | `SIGNUP#<showAndSellId>#<slotId>#<profileId>` | `ShowAndSellSignup`: `campaignId`, `status` (`ACTIVE` \| `CANCELLED`), `actualMinutes` (`0` = unconfirmed), `confirmedByAccountId`, `version`. |
| `SCOUT_COMMIT#<profileId>` | `GUARD` | Cross-Unit signup serialization lock `{ profileId, version }`. |
| `SCOUT_COMMIT#<profileId>` | `COMMIT#<startAt>#<showAndSellId>#<slotId>` | Cross-Unit time-overlap row `{ endAt, unitId, unitCampaignId, showAndSellId, slotId, status }`. |
| `UC#<unitCampaignId>` | `SALE#<showAndSellId>#<saleId>` | `ShowAndSellSale`: `saleAt`, `status` (`ACTIVE` \| `VOIDED`), `revision`, `buyerName`, `buyerPhone`, `buyerEmail`, `paymentMethodSnapshot` (`{ methodCode, displayName, otherDetails }`), `lineItems` (`[{ lineItemId, productId, productNameSnapshot, unitPriceCentsSnapshot, immediateQty, weOweQty, subtotalCents }]`), `totalCents`, `priorRevisions`, `enteredByAccountId`. |
| `UC#<unitCampaignId>` | `WE_OWE#<weOweId>` | `WeOweObligation`: `weOweId`, `showAndSellId`, `saleId`, `lineItemId`, `productId`, `productNameSnapshot`, `unitPriceCentsSnapshot`, `buyerName`, `buyerPhone`, `buyerEmail`, `originalQty`, `fulfilledQty`, `cancelledQty`, `remainingQty`, `reservedQty`, `status` (`OPEN` \| `CLOSED`), `closeReason` (`FULFILLED` \| `CANCELLED`), embedded `fulfillments`, `version`. |
| `WE_OWE_LOOKUP#<weOweId>` | `POINTER` | Tenancy lookup `{ unitId, unitCampaignId }`. |
| `UC#<unitCampaignId>` | `FINAL#<showAndSellId>#<verZeroPadded>` | **Single-item immutable `ShowAndSellFinalization` snapshot (~10–30 KB):** `finalizationId`, `versionNumber`, `status` (`APPROVED` \| `SUSPENDED` \| `SUPERSEDED`), `previousFinalizationId`, `sourceEventVersion`, `wholePoolCents`, `splitMethod`, `cash`, `returnLines`, `saleSnapshots`, `workSnapshots`, `credits`, `warnings`, `approvedByAccountId`, `approvedAt`, `suspendedByAccountId`, `suspendedAt`, `suspensionReason`. |
| `UC#<unitCampaignId>` | `CREDIT_SUMMARY#<campaignId>` | `ScoutCampaignCreditSummary`: `campaignId`, `profileId`, `approvedAmountCents`, `byShowAndSellId` (`{ finalizationId, amountCents, actualMinutes }`), `version`. |
| `UC#<unitCampaignId>` | `MOV#<occurredAt>#<movementId>` | Append-only `InventoryMovement` audit row. |
| `IDEM#<actorId>#<op>#<scope>` | `IDEM` | 7-day TTL idempotency marker. |

**Sparse GSI on `unit_campaign_ledger` (1):** `profileId-sk-index` (on `CUSTODY#*` and `CREDIT_SUMMARY#*`).

### 4.4 S3 Two-Prefix Unit QR Immutability Contract

Reuse `EXPORTS_BUCKET` (matching `frontend/index.html` `img-src`):
* Pre-signed browser POST target (untrusted): `payment-qr-codes/units/<unitId>/<paymentMethodId>/uploads/<sha256>-<uuid>.<ext>` (`content-length-range` + PNG/JPEG/WEBP MIME policy).
* Published immutable key written only by `confirmUnitPaymentMethodQrUpload` after server magic-byte and SHA-256 verification: `payment-qr-codes/units/<unitId>/<paymentMethodId>/attachments/<sha256>-<uuid>.<ext>`.
* Never persist an `uploads/` key on a payment method; track displaced keys in `pendingCleanupS3Keys` for retry-safe S3 deletion.

---

## 5. Domain Rules & Exact Behavioral Invariants

### 5.1 Units, Payment Methods, Roster & Lifecycle
1. **Unit duplicate detection:** Warn only when the full normalized 4-tuple `unitType#unitNumber#city#state` matches an existing Unit (`Denver Pack 149` vs. `Boulder Pack 149` never warns). Submitting `duplicateConfirmed = true` creates a distinct `unitId` (never merges). Editing metadata later never alters `unitId`.
2. **Unit invites & admin grants:** 16-char single-use bearer codes (`<= 14` days, max `20` active). If an existing Unit Admin of `unitId` redeems a second valid invite for that Unit, consume the invite and return the existing grant **without incrementing `adminCount`**. Concurrent grant/revoke transactions enforce `adminCount >= 1` (`409 CONFLICT` on sole-admin revoke). No self-removal button is rendered in the UI.
3. **Unit payment methods:** Built-in `Cash`, `Check`, and `Other` are reserved case-insensitively and always available across every Unit Campaign and Show & Sell without per-campaign allowlists. Custom methods (`<= 50` active) enforce case-folded uniqueness; renaming updates future payment sheets while preserving historical `ShowAndSellSale.paymentMethodSnapshot` verbatim; deactivated custom methods block new sales, while `correctShowAndSellSale` may retain the sale's original deactivated method unchanged.
4. **Roster membership & campaign deactivation:** Joining requires an active `joinCode` and Profile Owner/`WRITE` (matching profile unit metadata never auto-joins). One membership row exists per `(unitCampaignId, profileId)` with an immutable `campaignId` (re-joining reactivates only that exact triple). Removing a member sets `status = REMOVED`, clears `CAMPAIGN_JOIN#<campaignId>`, blocks *new* signups and custody sales, and **leaves existing signups, work, pending/approved credits, and custody balances untouched** for Kernel review. Deactivating a `UnitCampaign` (`isActive = false`) makes `joinCode` return `404 NOT_FOUND`, moves **zero** balances/obligations, and still permits reasoned stock-only adjustments (e.g., volunteer gift write-offs).
5. **Deletion guards:** Account deletion (`deleteMyAccount` / `adminPurgeUserAccount`) pre-checks `accountId-unitId-index` and fails before any write with `409 CONFLICT` if the caller is sole admin (`adminCount == 1`) of any Unit; where `adminCount > 1`, it atomically revokes the grant and decrements `adminCount`. Deleting a `SellerProfile` or joined `Campaign` (or individual `Order`) fails with `409 CONFLICT` if `withScoutQty > 0`, `UnitCampaignMembership.status == ACTIVE`, `order.unitCampaignId != null`, or any `fulfilledQuantity > 0`. Catalogs are never hard-deleted (soft-deleted `isDeleted = true` only when unused by any Campaign or `UnitCampaign`).

### 5.2 Inventory, Council Needs, Custody & Allocations
1. **Derived inventory & Council Needs formulas (`src/domain/inventory.py`):**
   ```text
   sellableKernelQty            = kernelPhysicalQty - soldInPossessionQty
   assignedOpenQty              = sum(alloc.remainingQty for OPEN allocs)
   unassignedKernelQty          = max(0, sellableKernelQty - assignedOpenQty)
   assignmentOverageQty         = max(0, assignedOpenQty - sellableKernelQty)
   withScoutQty                 = sum(custody.withScoutQty for Scouts in campaign)
   totalUnitOwnedUndeliveredQty = kernelPhysicalQty + withScoutQty
   actualCouncilDemandQty       = unfulfilledIndividualOrderQty + (openWeOweRemainingQty - openWeOweReservedQty)
   physicalStockCouncilNeed     = max(0, actualCouncilDemandQty - sellableKernelQty)
   afterAssignmentsCouncilNeed  = max(0, actualCouncilDemandQty - unassignedKernelQty)
   ```
   *Both `Physical stock` and `After assignments` Council Needs values must always remain visible side-by-side in UI and reports (`Unit.councilNeedBasis` selects primary visual emphasis only). `withScoutQty` and `councilOnOrderQty` are displayed separately and never reduce Council Needs.*
2. **Stock-only receipts & reasoned adjustments:** Mutate `kernelPhysicalQty` and write an `InventoryMovement` with actor, timestamp, and reason—creating zero orders, payments, fulfillments, or Scout credits.
3. **Scout custody & door-to-door Orders:** Issuing/returning custody transfers units between `kernelPhysicalQty` and `withScoutQty` (`totalUnitOwnedUndeliveredQty` unchanged). An individual door-to-door `Order` with `CONSUME_SCOUT_CUSTODY` is **always accepted** even when `orderedQty > withScoutQty`: it consumes `min(orderedQty, withScoutQty)` (`fulfilledQuantity`), leaves the remainder unfulfilled (`withScoutQty` floors at `0`, `kernelPhysicalQty` untouched), and stamps originating `unitId`/`unitCampaignId`. Individual fulfillment from `KERNEL_STOCK` decrements `kernelPhysicalQty` and `actualCouncilDemandQty` equally; fulfillment from `EXTERNAL_COUNCIL` decrements `actualCouncilDemandQty` only (`councilOnOrderQty` changes only when explicitly adjusted by a Unit Admin).
4. **Sweep-line concurrent vs. sequential allocations:** Across immutable `[startAt, endAt)` windows of `OPEN` allocations for a product, if `maxConcurrentAssigned(t) > sellableKernelQty` at any instant `t`, reject with `409 CONFLICT` (zero writes). If non-overlapping sequential `OPEN` allocations sum above `sellableKernelQty` while every instant stays `<= sellableKernelQty`, save and return an accessible (keyboard + touch, non-hover-only) `SEQUENTIAL_OVER_ASSIGNMENT` warning naming the product, available qty, assigned total, and overage.

### 5.3 Events, Slots, Sales, We Owe, Finalization & `REOPEN-02`
1. **No rescheduling & cancellation rules:** `startAt`/`endAt` are immutable and no reschedule endpoint exists. Cancellation requires Unit Admin, `reason`, stored `SCHEDULED` status, and `now < startAt`—atomically releasing `OPEN` allocations, cancelling signups/`SCOUT_COMMIT#*` rows, and zeroing `activeCount`. Once `now >= startAt`, only finalization/reopening is allowed.
2. **Slots, signups & work confirmation:** Slot edits (`1..20` slots, capacity `1..100`) are `SCHEDULED`-only, forbid `capacity < activeCount` or deleting a slot with `activeCount > 0`, and re-verify signed-up Scouts for time overlaps. Adjacent slots (`endA == startB`) do **not** conflict; overlapping slots across *any* Unit for the same `profileId` fail with `409 CONFLICT` (while Unit Admin commitment queries remain scoped to the caller's `unitId`). Profile Owner/`WRITE` may cancel a signup in `SCHEDULED` only; Unit Admins may cancel in `SCHEDULED`/`ACTIVE`/`ENDED`/`REOPENED`. Actual work (`0 <= actualMinutes <= slotDurationMinutes`, allowed in `ACTIVE`/`ENDED`/`REOPENED`) need not equal slot duration; `0` clears confirmed participation and receives `$0.00` even under `EQUAL` split.
3. **Strict Show & Sell sales & We Owe:** Allowed in `ACTIVE`, `ENDED`, and `REOPENED` (rejected in `SCHEDULED`, `FINALIZED`, `CANCELLED`); requires `event.startAt <= saleAt <= event.endAt`. Client submits only `(productId, immediateQty, weOweQty)` (`immediateQty + weOweQty > 0`); server derives prices/names from the Unit Campaign catalog and **rejects extra client price/total fields (`400 INVALID_INPUT`)**. When `weOweEnabled == false`, any `weOweQty > 0` or `immediateQty > remainingAllocation` is rejected; disabling `weOweEnabled` is rejected if existing event sales/obligations use We Owe. `Other` payment requires `otherDetails` (`1..250` chars) and UI help text `"For split payments, select Other and enter each payment method and amount."` We Owe requires `buyerName` (`1..200` chars; phone/email optional, no due dates). Reserving stock for We Owe increments `soldInPossessionQty` and `reservedQty` (`kernelPhysicalQty` unchanged, `sellableKernelQty` reduced). Fulfilling We Owe via `KERNEL_STOCK` requires `qty <= reservedQty` (decrements both `kernelPhysicalQty` and `soldInPossessionQty`); via `EXTERNAL_COUNCIL` requires `qty <= (remainingQty - reservedQty)` (touches zero Kernel stock; release reservation first if covered). Obligation closes only when `remainingQty == 0 and reservedQty == 0`.
4. **Live vs. `REOPENED` stock discipline (`REOPEN-02`):**
   * In `ACTIVE` / `ENDED` (pre-first-finalization, `ALLOC` is `OPEN`): sale create/correct/void immediately updates `ALLOC#` (`soldQty`/`remainingQty`), `BAL#` (`kernelPhysicalQty`), and `WE_OWE#` obligations (clamping `reservedQty = min(reservedQty, newRemainingQty)` with `WE_OWE_RELEASE` movement; rejecting reductions below `fulfilledQty`).
   * On **`reopenShowAndSell` (`FINALIZED -> REOPENED`)**: mark approved `FINAL#` snapshot `SUSPENDED`, subtract its credits from `CREDIT_SUMMARY#`, and set `status = REOPENED` with **zero stock movement**.
   * While **`REOPENED`**: sale create/correct/void mutates **only `SALE#` rows** (still enforcing `newWeOweQty >= fulfilledQty` and bumping `event.version`), leaving previously returned `BAL#` stock untouched until **`finalizeShowAndSell`**, which applies the single net stock delta `balanceDelta = (newActualReturn - newAllocated) - (priorSnapshot.actualReturn - priorSnapshot.allocated)` and reconciles `WE_OWE#` rows in one atomic transaction.
5. **Finalization, cash, rounding & earlier-event auto-reduction:**
   * Whole-event pool sums all non-voided `ACTIVE` event sales (across all slots and including open We Owe). Neither cash discrepancies nor physical return variances alter the sales pool.
   * `calculatedExpectedCashCents` sums **only** built-in `Cash` sales (`Other` notes are never parsed); `adjustedExpected = calculatedExpected + manualAdjustmentCents` (reason required if `!= 0`); `discrepancy = actualCashCents - adjustedExpected` (explanation required if `!= 0`).
   * Base Scout shares use integer floor division (`pool // N` for `EQUAL`, `(pool * scoutMinutes) // totalMinutes` for `TIME_WORKED` across Scouts with `actualMinutes > 0`). If `unassignedCents > 0`, finalization is **blocked (`409 CONFLICT`)** until explicit `roundingAssignments` over eligible Scouts sum to `unassignedCents` exactly (never auto-picked).
   * Writes one immutable `FINAL#<showAndSellId>#<ver>` item (marking prior version `SUPERSEDED`), updates `CREDIT_SUMMARY#`, releases `OPEN` allocations (`OPEN -> RELEASED`), and walks later `OPEN` allocations in ascending `startAt` order to auto-reduce any excess above remaining `sellableKernelQty` (`EVENT_AUTO_REDUCE` movements + `AUTOMATIC_ALLOCATION_REDUCTION` warnings).

---

## 6. Libraries, Backend Layout, and REST Endpoint Map

### 6.1 Libraries & Dependencies

* **Python 3.14 Backend (`pyproject.toml`):** Keep `boto3`/`aioboto3` (preserving `botocore` coupling) and `tzdata`; add **`Jinja2>=3.1.5`** to production dependencies (`scripts/build-lambda-layer.sh`) and **`beautifulsoup4>=4.13` + `types-beautifulsoup4`** to `dev` dependencies. Keep `ruff>=0.14.10,<0.16`, `mypy` (strict), `xenon`, `moto`, `pytest`, and `playwright`.
* **Frontend Assets & TS Islands (`frontend/package.json`):** Add **`htmx.org` (`^2.0.4`)** (`includeIndicatorStyles: false`, `selfRequestsOnly: true`) and **`@alpinejs/csp` (`^3.14`)** (strictly the CSP build, never standard `alpinejs`). Retain `@fontsource/bricolage-grotesque`, `@fontsource/atkinson-hyperlegible`, `aws-amplify` (`auth`), `xlsx` (dynamic `import('xlsx')` only), `jsqr`, and `qrcode`. Add dev verification packages **`odiff-bin`**, **`@axe-core/playwright`**, **`pixelmatch`**, and **`pngjs`**. Optional Web Components (`@awesome.me/webawesome`) or native HTML5 `<dialog>` / `[popover]`. Retire `react`, `react-dom`, `react-router-dom`, `@mui/*`, `@emotion/*`, `@apollo/client`, `graphql`, and `@graphql-codegen/*` in Phase 6 after visual and E2E gates pass.

### 6.2 Layered Python Package Structure (`src/`)

```text
src/
  domain/                 # Pure frozen data classes & functions — ZERO boto3 imports
    money.py              # Integer cents parsing/formatting, floor split + exact rounding validation
    units.py              # metadataKey, reserved/duplicate payment names, invite & join validation
    inventory.py          # Derived positions, Council Needs, sweep-line overlap & auto-reduction
    show_and_sell.py      # Event phases, slots, signups, sales, We Owe, REOPEN-02 & finalization builder
    orders.py             # Origin stamping, custody consumption plan, line preservation on update
  storage/
    uow.py                # ~150-LOC TransactUnitOfWork (TypeSerializer/TypeDeserializer, @idempotent, expectedVersion)
    repositories.py       # Typed partition loaders/savers across the 10 DynamoDB tables
  templates/              # Auto-escaped Jinja2 layouts, partials, forms, and .kw-* macros
  utils/
    http_router.py        # Typed REST v1 route dispatcher, @http_handler, Origin/MFA/Admin gates, Cache-Control/Vary
    memory_cache.py       # Bounded monotonic-clock TTL dict for public/managed catalogs only
    mui_icons.py          # Exact 24x24 SVG path registry extracted from @mui/icons-material in Phase 0
    auth.py & unit_auth.py
  handlers/               # Thin (<400 LOC) per-domain AWS_PROXY Lambda entry points
```

### 6.3 API Gateway REST v1 Domain-Proxy Routing & Scoped IAM Roles

API Gateway REST v1 defines **10 domain-prefix `{proxy+}` integrations** (`cache_cluster_enabled = false`), mapping 1:1 to scoped per-domain IAM roles:

| REST Prefix | Auth | Lambda Key | Scoped IAM Role | Operations Covered |
| --- | --- | --- | --- | --- |
| `/api/{ui,v1}/account/*` | Cognito | `account-operations` (`/delete` -> `delete-account`) | `lambda_account_reporting_execution` (`lambda_admin_execution` on self-delete) | `GET /me`, `GET /shell`, `PATCH /profile`, `PATCH /preferences`, `DELETE /me` (with sole-Unit-Admin preflight) |
| `/api/{ui,v1}/payments/*` | Cognito | `payment-operations` | `lambda_payment_execution` | Personal & profile-owner payment methods CRUD + S3 `payment-qr-codes/*` presigned upload/confirm/delete/batch-URL |
| `/api/{ui,v1}/profiles/*` | Cognito | `profile-sharing-operations` | `lambda_profile_sharing_execution` | Profile CRUD + cascade delete (guarded on custody/membership/unit orders), `latestCampaign` batching, shares, atomic 14-day invites, ownership transfer |
| `/api/{ui,v1}/catalogs/*` | Cognito | `catalog-operations` | `lambda_account_reporting_execution` (+ `catalogs` write) | Managed & personal catalogs (`*Cents`, stable `productId`s, soft-delete guard across `campaigns` + `units.catalogId-index`), `in-use` query |
| `/api/{ui,v1}/campaigns/*` | Cognito | `campaign-order-operations` | `lambda_campaign_execution` | Scout Campaign CRUD (`latestCampaignId`, `totalOrders`, `totalRevenueCents`), public-order settings, door-to-door Orders (`CONSUME_SCOUT_CUSTODY` transaction, `lineItemId`/`fulfilledQuantity` preservation) |
| `/api/{ui,v1}/units/*` | Cognito | `unit-operations` | `lambda_unit_ops_execution` | Unit CRUD (`duplicateConfirmed`), co-admin grants/revocation, 16-char Unit invites + 10/hr throttle, embedded Unit payment methods + two-prefix S3 `payment-qr-codes/units/*` QR lifecycle, Unit Campaign CRUD, `joinCode` preview/join, roster removal |
| `/api/{ui,v1}/inventory/*` | Cognito | `inventory-operations` | `lambda_inventory_ops_execution` | Receipts, reasoned adjustments, Council on-order updates, Scout custody issue/return, cursor-paginated `movements`, PII-redacted `unit-orders`, individual order line fulfillment (`KERNEL_STOCK` / `SCOUT_CUSTODY` / `EXTERNAL_COUNCIL`) & at-most-once reversal |
| `/api/{ui,v1}/show-and-sells/*` | Cognito | `show-and-sell-operations` | `lambda_show_sell_ops_execution` | Event create/update/cancel, embedded slot CRUD, Scout signups/cancellations, cross-Unit overlap guard, actual work minutes, sweep-line inventory allocations, booth sales/corrections/voids, We Owe reservations/fulfillments, rounding draft, single-item `FinalizationSnapshot` approval, auto-reduction, reopen |
| `/api/{ui,v1}/datasets/*` | Cognito | `dataset-operations` (or routed on `unit`/`show-sell` read role) | Scoped read-only ledger/unit role | **Cohesive browser-reporting & calendar JSON endpoints (§7.3):** `GET /unit-campaigns/{id}/dataset`, `GET /unit-campaigns/{id}/order-lines`, `GET /show-and-sells/{id}/dataset`, `GET /scout-campaigns/{id}/dataset`, `GET /scout-campaigns/{id}/calendar-data` (Owner/`WRITE`/Unit Admin only; `READ` -> `403 FORBIDDEN`) |
| `/api/{ui,v1}/admin/*` | Cognito + `ADMIN` | `admin-operations` | `lambda_admin_execution` | User list/email-prefix search, user profiles/catalogs/campaigns/shares views, password reset, managed catalog creation, share delete, 5-step client-driven user deletion stepper (`/delete-orders` -> `/delete-campaigns` -> `/delete-shares` -> `/delete-profiles` -> `/purge` with sole-Unit-Admin check) |
| `/api/public/*` | `NONE` + throttle | `public-orders` | `lambda_public_orders_execution` | `GET /offers/{campaignId}/{token}`, `POST /offers/{campaignId}/{token}/orders` (`TransactWriteItems` + cap + best-effort SES emails), `GET /receipts/{campaignId}/{orderSuffix}/{receiptToken}` |

---

## 7. Design System, Two-Tier Caching, and Browser Islands

### 7.1 Design System (`docs/branding/system/variables.css` + `.kw-*`)

1. **Tokens & WCAG 2.1 AAA Contrast (`docs/branding/DESIGN.md`):** Consume `docs/branding/system/variables.css` (`218` `--brand-*` tokens) and self-hosted `Bricolage Grotesque` (headings/wordmark) + `Atkinson Hyperlegible` (body/UI/tables). Enforce AAA 7:1+ fills: primary filled buttons `#0c57ab` (`#1976d2` reserved strictly for non-text brand mark/icons/accent borders), links & outlined buttons `#005a9c`, danger buttons & error text `#9e0036`, body text `#4b4b4b`, secondary `#595959`, canvas `#f7f7f7`, cards `#ffffff`, `4px` radius, `8px` grid.
2. **Static Semantic Stylesheet (`kw-ui.<hash>.css`, ~15 KB gz):** Defines `.kw-shell`, `.kw-nav`, `.kw-card`, `.kw-btn`, `.kw-field`, `.kw-input`, `.kw-table`, `.kw-badge`, `.kw-callout`, `.kw-tabs`, `.kw-dialog`, `.kw-toast`, and `@media print` rules—cached `immutable` on S3/CloudFront Free so htmx responses stay compact (`2–6 KB`) and Lambda template deploys never depend on CSS rebuilds.
3. **Browser Routes (No `/l*` paths, `/shared-campaigns` retired):**
   * Retained & adapted `origin/main` routes: `/`, `/login` (Cognito/shell), `/signup`, `/forgot-password`, `/privacy`, `/story`, `/home`, `/scouts`, `/scouts/:profileId/campaigns`, `/scouts/:profileId/manage`, `/scouts/:profileId/campaigns/:campaignId/*` (orders, summary, reports, settings), `/create-campaign`, `/catalogs`, `/catalogs/:catalogId/preview`, `/payment-methods`, `/settings`, `/account/settings`, `/accept-invite` (unified for both Profile share codes and 16-char Unit Admin codes), `/admin`, `/admin/user-data/:accountId`, `/o/:campaignId/:token`, `/r/:campaignId/:orderSuffix/:receiptToken`.
   * New Unit & Show & Sell routes: `/units`, `/units/:unitId`, `/units/:unitId/campaigns/:unitCampaignId` (tabs: Overview/Roster, Inventory & Custody, Order Fulfillment, Show & Sells, We Owe, Reports), `/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId` (Slots/Signups/Work, Allocations, Sales Desk, Print Sheets, Finalization/Reopen, Event Report), `/join`, `/campaigns/:campaignId/opportunities`.

### 7.2 Two-Tier Zero-Fixed-Cost Caching Strategy

* **Browser HTTP Cache (`Cache-Control` + `Vary`):**
  * Static S3 assets (`*.<hash>.js`, `*.<hash>.css`, `.woff2`): `public, max-age=31536000, immutable`.
  * Historical finalized event snapshots (`GET /api/v1/datasets/show-and-sells/{id}/dataset?finalizationVersion=<n>`): `private, max-age=86400, immutable` + `Vary: Authorization`.
  * Managed/public catalogs: `private, max-age=300, stale-while-revalidate=600` + `Vary: Authorization, HX-Request, HX-Target`.
  * Navigation shell (`/api/ui/account/shell`, profile/unit nav summary): `private, max-age=60, stale-while-revalidate=120` + session cache-buster `?_cv=<n>` bumped on profile/share/unit mutations via `HX-Trigger`.
  * All version-locked forms, live inventory/order/event views, and live dataset reads: `Cache-Control: no-store` + `Vary: Authorization, HX-Request, HX-Target` (guarantees fresh `expectedVersion` hidden inputs and instant grant/share revocation).
* **Warm-Lambda TTL Cache (`src/utils/memory_cache.py`, `$0/mo`):** 60s bounded (`256`-entry) in-memory cache **only** for public/admin-managed catalogs; never cache ownership, shares, Unit grants, roster memberships, or versioned ledger items.

### 7.3 Four TypeScript Browser Islands (`frontend/src/islands/`)

1. **`auth-island.ts` (`<kw-auth-form>`, `<kw-mfa-dialog>`, `<kw-passkey-manager>`):** Preserves Cognito SRP, `USER_AUTH` factor menu, WebAuthn Passkeys (`passkeyMfa.ts`), raw `GetUser` MFA status (`mfaStatus.ts`), TOTP setup, Google OAuth, `popstate` history navigation, and `htmx:configRequest` Bearer token injection.
2. **`report-island.ts` (`<kw-report-viewer>`, `<kw-print-sheets>`, `<kw-ics-button>`):**
   * **100% In-Browser Report Assembly:** Consumes `GET /api/v1/datasets/unit-campaigns/{id}/dataset` (+ complete cursor drain of `/order-lines`, failing visibly on any incomplete/errored page), `GET /api/v1/datasets/show-and-sells/{id}/dataset`, `GET /api/v1/datasets/scout-campaigns/{id}/dataset`, and legacy `GET /api/v1/campaigns/{id}/orders`.
   * **Single-Source Reconciliation:** Pure TypeScript builders (`buildShowAndSellReport`, `buildSellerReport`, `buildInventoryAndCouncilReport`, `buildWeOweReport`, `buildScoutCampaignReport`, `buildIndividualCampaignOrderReport`) drive screen `.kw-table` rendering, sanitized `.csv`, dynamically-imported SheetJS `.xlsx` (`reportExport.ts` neutralizing leading `=`, `+`, `-`, `@`, `\t`, `\r`, `\n`, and NFKC formula triggers), and `window.print()` from identical rows and integer-cent totals.
   * **Offline-Capable Printable Sheets:** Works even on 0-sale events; pre-fetches authorized Unit QR presigned GET images while online and embeds the bytes as `<img src="data:...">` (`referrerPolicy="no-referrer"`) with a client generation timestamp before `window.print()`.
   * **Client RFC 5545 `.ics` Serializer (`buildSignupIcs.ts`):** Generates `<= 64 KiB` `VCALENDAR`/`VEVENT` files (CRLF line folding, property-injection escaping, deterministic `UID`, IANA `TZID`/DST-accurate `DTSTART`/`DTEND`, optional street address) and downloads via `URL.createObjectURL`.
3. **`pos-island.ts` (`<kw-sales-desk>`, `<kw-finalization-form>`):** Live integer-cent booth math, `Other` payment tooltip & validation, `immediateQty`/`weOweQty` checks, explicit unassigned-cent rounding selector (disabling Finalize until `unassignedCents == 0`), timezone wall-clock conversion, and payload-derived `WriteIntent` idempotency keys.
4. **`media-admin-island.ts` (`<kw-qr-uploader>`, `<kw-qr-payment>`, `<kw-account-purge-stepper>`):** `jsqr` canvas link decoding (`crossOrigin="anonymous"`, `referrerPolicy="no-referrer"`), `URL.createObjectURL` preview + direct S3 presigned POST to `uploads/`, and the 5-step client-driven admin account deletion stepper preserving catalogs.

---

## 8. Local Full-Stack Emulation & Verification With Floci

### 8.1 Verified Host & Rootless Podman Setup

```bash
# 1. Start Floci on host networking (required on rootless Podman so Python 3.14
#    Docker Lambdas reach Floci's RuntimeApiServer on 127.0.0.1:12000+ and share
#    localhost:4566 SigV4 Host headers with Playwright Chromium for S3 presigned URLs):
podman run -d --replace --name floci --network host \
  --security-opt label=disable \
  -v "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/podman/podman.sock:/var/run/docker.sock" \
  -e FLOCI_DOCKER_HOST_OVERRIDE=127.0.0.1 \
  -e FLOCI_SERVICES_LAMBDA_DOCKER_NETWORK=host \
  -e FLOCI_SERVICES_LAMBDA_HONOUR_ARCHITECTURES=false \
  -e FLOCI_SECURITY_ALLOW_PRIVATE_JWT_TARGETS=true \
  docker.io/floci/floci:latest
floci wait

# 2. Install workspace packages (repo-local devDependencies, never global)
npm ci && npm --prefix frontend ci
npm --prefix frontend install htmx.org @alpinejs/csp
npm --prefix frontend install -D odiff-bin @axe-core/playwright pixelmatch pngjs
uv add "Jinja2>=3.1.5" && uv add --dev "beautifulsoup4>=4.13" types-beautifulsoup4
```

### 8.2 OpenTofu `floci` Root (`tofu/application/environments/floci/`)

* Uses `backend "local"` and configures `aws` provider `endpoints` (`apigateway`, `lambda`, `dynamodb`, `s3`, `iam`, `cognito_idp`, `ses`, `logs`, `sts`) -> `http://localhost:4566` (`s3_use_path_style = true`).
* Gates off `terraform_data.webauthn_factor_configuration` live AWS CLI retries when `aws_cli_endpoint_url` targets Floci; routes `_ses_client()` (`public_order_emails.py`) and `DYNAMODB_ENDPOINT` through `src/utils/boto.py` `_validated_endpoint_override`.
* Local dev/test web server (`localhost:4173`) serves the static S3 shell + Vite assets and proxies `/api/*` to `http://localhost:4566/restapis/<api_id>/v1/_user_request_/api/*`.

### 8.3 Three-Tier Verification & Exact `SS-SM-01..11` Numerical Oracles

#### Tier 1 — Fast PR Unit, IAM-Scope & Static Closure Gates (`<30s`)
* `uv run pytest tests/unit --cov=src --cov-fail-under=100` (100% line + branch coverage across `src/domain/`, `src/storage/`, `src/handlers/`, and Jinja2 HTML/XSS autoescape tests) + `DynamoDbCallRecorder` asserting recorded `boto3` table/index/S3-prefix calls against `python-hcl2`-parsed `tofu/application/modules/iam/main.tf`.
* `tests/unit/rest_security_manifest.py` + `test_rest_security_closure.py`: two-way AST/HCL guard proving every route in `http_router.py` maps to a REST v1 proxy, scoped IAM role, Lambda table env-var closure, and `@security_contract(...)` live test.
* `tests/unit/test_browser_only_reporting.py`: static guard rejecting any server report/CSV/XLSX/print/ICS endpoint or S3 `reports/*` writer.
* `npm --prefix frontend run test -- --coverage` (100% coverage on TS islands and pure report/ICS/POS builders).

#### Tier 2 — Live Floci HTTP Wire-Security & Concurrency Matrix (`tests/live_api/`)
Runs over real HTTP against deployed **Floci REST v1** (and deployed AWS `dev` post-cutover):
* Negative auth probes first (verifying aggregate `version`s do not advance): `401` anonymous, `403 MFA_REQUIRED`, cross-Unit `404 NOT_FOUND`, global `ADMIN` without Unit grant `404 NOT_FOUND` (`SS-API-04`), `READ` collaborator `403 FORBIDDEN` (including calendar-data), non-admin parent denied on event sales/stock/finalization/grants (`SS-API-03`), recursive scan of participant responses proving zero admin/audit/buyer/cash/other-Scout fields leak.
* Immediate revocation: revoke `UnitAdmin2` grant and downgrade `WRITE` share to `READ`, then immediately replay their still-valid Cognito JWTs against Floci REST v1 (`404` / `403`).
* S3 presigned POST enforcement: wrong MIME, oversize payload, and unconfirmed `uploads/` key rejection.
* `ThreadPoolExecutor` concurrency races against Floci DynamoDB `TransactWriteItems`: overlapping 4-box `3 + 3` event allocation race (`SS-API-01`), last-unit sale race (`SS-API-02`), `capacity = 1` slot signup race, single-use `UnitInvite` double redemption + 11th-attempt `429 RATE_LIMIT_EXCEEDED`, idempotent sale/finalization replay (`SS-API-05`), and final-admin concurrent grant/revoke protection (`SS-API-06`).

#### Tier 3 — Playwright Happy-Path E2E & Exact `SS-SM-01..11` User Stories (`tests/e2e/`)
All retained `origin/main` `test_smoke_*.py` suites (24 files; `test_smoke_shared_campaigns.py` retired, report smokes pointed at `<kw-report-viewer>`) **plus** 6 Show & Sell Playwright suites using `RoleAuthCache` (`storageState`) and `<200ms` zero-scan `PK = UC#<id>` / `UNIT#<id>` partition teardown, asserting these exact numerical oracles (`America/Denver`; **Caramel = `3000`¢**, **Butter = `2000`¢**, **Chocolate = `2500`¢**):

| ID | Required Browser & Numerical Assertions |
| --- | --- |
| **`SS-SM-01`** | `Pack 3149` (`Pack`, `3149`, `Denver-<ID>`, `CO`); 16-char/14-day invite redeemed by Casey; `Duplicate Pack 3149` warns -> confirmed -> distinct `unitId`; `Denver Pack 149` vs. `Boulder Pack 149` warns nothing; `Troop 7150` sole-admin self-revoke -> `409 CONFLICT`; global `ADMIN` without grant -> `404`. |
| **`SS-SM-02`** | Avery, Blake, Charlie, Devon join via `joinCode`; unjoined Emery denied despite matching metadata. Blake has arranged future signup + work -> Alex removes Blake -> new signups for Blake & Emery rejected; Blake's existing signup/work preserved unchanged. |
| **`SS-SM-03`** | Built-in `Cash`/`Check`/`Other` + `Venmo` (with QR) & `Zelle` (no QR) shared across campaigns. Butter receipt `+2` (`=2`) -> `+2` trade adjustment (`=4`) -> `-1` gift adjustment (`=3`); movement audit shows actors/reasons; zero orders/payments/credits created. |
| **`SS-SM-04`** | Receive `10` Butter; issue `4` to Avery (`kernel=6, withScout=4, totalOwned=10`). Custody sale 1: `3` Butter (`6000`¢) -> `withScout=1, fulfilled=3, unfulfilled=0, kernel=6`. Custody sale 2: `2` Butter (`4000`¢) -> accepted: `withScout=0, fulfilled=1, unfulfilled=1, kernel=6` (total `10000`¢, `4` fulfilled, `1` unfulfilled). Issue `2` (`kernel=4, withScout=2`); one-click return `1` -> `kernel=5, withScout=1, totalOwned=6`. |
| **`SS-SM-05`** | Receive `4` Caramel. Assign `3` Morning (09:00–12:00) (`physical=4, assigned=3`). Assign `3` Afternoon (13:00–16:00) -> saves with accessible `SEQUENTIAL_OVER_ASSIGNMENT` (`available=4, assigned=6, overage=2`). Assign `3` Overlap (10:00–11:00) -> `409 CONFLICT`. Morning `Cash` sale: `2` Caramel (`6000`¢) -> `physical=2, morningRem=1, afternoonRem=3, approvedCredit=0`. Work: Avery `180`m, Blake/Charlie/Devon `60`m (`360`m total). `TIME_WORKED` preview: `6000`¢ -> Avery `3000`¢, others `1000`¢ each. Finalize Morning (`return=1, cash=6000`¢) -> Afternoon auto-reduces `3 -> 2` (`physical=2, assigned=2, unassigned=0, overage=0`). |
| **`SS-SM-06`** | Future event 09:00–12:30 (no address); slots (`capacity=1`): `First Sales` 09:00–10:30 (`90`m), `Midday` 10:30–12:30 (`120`m), `Full Booth` 09:00–12:00 (`180`m). Avery takes `First Sales` + valid `.ics` -> Blake blocked -> Avery takes adjacent `Midday` -> Avery blocked on `Full Booth` -> Charlie takes `Full Booth` -> Emery/Riley denied. Confirm Avery work `75`m + `115`m = `190`m; zero notifications. |
| **`SS-SM-07`** | Stock `3` Choc, `1` Butter; assign `2` Choc, `1` Butter; `weOweEnabled=false` rejects `3` Choc sale. Enable `weOweEnabled=true` + verify offline-ready print sheets (`data:` QR). Sale 1: `1` Choc immediate (`2500`¢, `Cash`) -> `chocPhys=2, rem=1`. Sale 2 (Quinn, name only): `1` immediate + `2` We Owe Choc (`7500`¢, `Other`) -> `chocPhys=1, rem=0, openWeOwe=2`. Sale 3 (Sam): `1` Butter (`2000`¢, `Other`: `"$10 cash + $10 Venmo"`) -> `butterPhys=0`. Reserve `1` Choc (`chocPhys=1, soldInPossession=1, sellable=0, covered=1, uncovered=1`). `EQUAL` pool `12000`¢ -> Avery/Blake `6000`¢ each. Cash: `calcExpected=2500`¢, `manualAdj=+1000`¢, `adjExpected=3500`¢, `actual=3400`¢, `discrepancy=-100`¢ (with explanation). Finalize (`returns=0,0`) -> `6000`¢ approved each. Fulfill `1` We Owe `KERNEL_STOCK` (`chocPhys=0, soldInPossession=0, rem=1`), then `1` `EXTERNAL_COUNCIL` (`CLOSED`). |
| **`SS-SM-08`** | **A:** Morning `30000`¢ `Cash` + Afternoon `10000`¢ `Venmo <ID>` = one `40000`¢ pool (`10000`¢ × 4 Scouts); renaming method to `Venmo (Unit) <ID>` preserves historical `Venmo <ID>` on afternoon sale. **B:** `10000`¢ `EQUAL` across 3 Scouts -> `3333`¢ each + `1`¢ unassigned; finalize without cent assignment blocked (`409`); assign `1`¢ to Blake -> `3333`¢, `3334`¢, `3333`¢. |
| **`SS-SM-09`** | Standalone finalized `10000`¢ event (`3333`¢, `3334`¢, `3333`¢). Reopen -> credits `SUSPENDED` & removed from approved totals; **zero stock moved (`REOPEN-02`)**. Reassign `1`¢ from Blake to Avery & re-finalize -> `3334`¢, `3333`¢, `3333`¢ (`APPROVED`), prior `SUPERSEDED` version still shows Blake's `3334`¢. |
| **`SS-SM-10`** | Butter: unfulfilled Order=`10`; receive `8`, issue `2` (`withScout=2, sellable=6, totalOwned=8`), assign `4` (`unassigned=2`), `onOrder=3`. Both Council Needs visible: **`Physical stock = 4` (`10 - 6`)** and **`After assignments = 8` (`10 - 2`)**. Fulfill `1` `KERNEL_STOCK` (`demand=9, sellable=5, unassigned=1`) -> needs stay **`4` and `8`**. Fulfill `1` `EXTERNAL_COUNCIL` (`demand=8`) -> needs become **`3` and `7`** (`onOrder` stays `3`). |
| **`SS-SM-11`** | Cancel future event before `startAt` releases `1` Butter + Avery signup; no reschedule action exists; replacement event copies nothing; cancel after `startAt` rejected (`409`); deactivating `Dirty Campaign` (`kernel=2, withScout=1, openWeOwe=1, onOrder=2`) alters zero balances; `-1` gift adjustment sets `kernel=1` with zero financial effects. |

---

## 9. Pixel-Perfect Visual & Accessibility Proof Gate

Every retained `origin/main` route and dialog must pass an automated **0-layout-shift visual and computed-style parity gate** against the Phase 0 `origin/main` React+MUI baseline rendered in the identical pinned Playwright Chromium build (`chromium-1260`):

1. **Build-Time MUI SVG Icon Extraction (`scripts/extract_mui_icons.mjs`):** Before retiring `@mui/icons-material`, render all `54` imported Material icons via `react-dom/server` `renderToStaticMarkup` into `src/utils/mui_icons.json` (`24x24` SVG paths) so Jinja2 `icon()` macros and TS islands render pixel-identical icons.
2. **DOM Bounding-Box & Computed-Style Oracle (`scripts/extract_dom_oracle.mjs`):** Freezes `page.clock` (`2026-10-15T14:00:00Z`), disables animations/carets, waits for `document.fonts.ready`, and compares `getBoundingClientRect()` (`<= 0.5px` tolerance) + `getComputedStyle()` (`fontSize`, `fontWeight`, `lineHeight`, `padding`, `gap`, `borderRadius`, `boxShadow`, `color`, `backgroundColor`) on every landmark, card, heading, button, input, and table cell before image diffing.
3. **Pixel & Layout Diff (`@playwright/test` `toHaveScreenshot` + `odiff-bin`):** Enforces `odiff --fail-on-layout-change --antialiasing` across `4` UI states (`loading`, `empty`, `populated`, `error` + open dialogs) and `6` viewports (`360x800`, `390x844`, `820x1180`, `1024x768`, `1366x768`, `1440x900`). Intentional domain-change regions (retired `SharedCampaign` nav link, unified `/accept-invite` copy, and the joined-campaign `CONSUME_SCOUT_CUSTODY` toggle on `OrderEditorPage`) must be explicitly declared in the diff manifest—never hidden behind global pixel-threshold loosening. New Unit & Show & Sell screens must compose the identical `.kw-*` CSS classes and pass `@axe-core/playwright` WCAG 2.1 AAA + `scripts/contrast_check.py`.
4. **E2E Locator Continuity (`tests/e2e/`):** Preserve all `353` accessible `get_by_role`/`get_by_label`/`get_by_text` locators (`<dialog>`, `[role="alert"]`, `[role="progressbar"]` on `hx-indicator`, `popstate` support in `index.html`) and all `26` existing `data-testid` attributes verbatim; refactor only the `30` `.Mui*` page-object CSS selectors to semantic locators and point the `21` `/graphql` helper calls at `/api/v1/*` & `/api/public/*`.

---

## 10. Seven-Phase Implementation Roadmap & Arbiter Review Contract

Ship sequentially on `feat/htmx-apigw-floci` (cut from `origin/main` `f3c8a771`; never push directly to `main` or `dev`). Pause after each phase for arbiter review with command logs and artifact paths attached:

1. **Phase 0 — Visual Baseline Capture, MUI SVG Extraction & Floci Harness:** Extract `54` MUI SVG icons + `data-testid` manifest; capture Phase 0 React+MUI golden PNGs, DOM oracles, and `axe-core` baselines across retained routes; bring up `tofu/application/environments/floci/` (`http://localhost:4566`) with `apigateway` REST v1 module.
2. **Phase 1 — Storage Consolidation, `*Cents` Migration, `SharedCampaign` Retirement & Core Python Port:** Retire `shared_campaigns`; add `units` and `unit_campaign_ledger` tables + IAM roles + `ephemeral-recover-common.sh` imports; implement `src/domain/money.py`, `src/storage/uow.py`, `src/utils/http_router.py`, `memory_cache.py`, and Jinja2 auto-escape AST guard; port existing Account, Payment, Profile, Share, Invite (atomic), Catalog (`*Cents` + stable `productId`), Campaign, Order (`*Cents`), Public Order, and Admin operations to Python REST v1 handlers; prove Tier 1 + Tier 2 security tests on Floci.
3. **Phase 2 — Design System CSS, Static S3 Shell, Auth Bridge & Core Screen Migration to htmx:** Implement `kw-ui.css` over `variables.css` (`DESIGN.md` AAA contrast), `<kw-auth-form>` Bearer bridge, `<kw-qr-uploader>`, `<kw-qr-payment>`, and `<kw-account-purge-stepper>`; migrate all retained `origin/main` screens to Jinja2 + htmx; pass **§9 Pixel-Parity Gate** and all retained `tests/e2e/test_smoke_*.py` happy paths on Floci.
4. **Phase 3 — Units, Co-Admin Invites, Shared Unit Payment Methods/QR & Unit Campaigns:** Implement `src/domain/units.py`, `unit_operations.py`, two-prefix S3 Unit QR verification, sole-admin deletion preflight, `/units`, `/units/:unitId`, `/join`, unified `/accept-invite`; pass Floci live security probes + `SS-SM-01`, `SS-SM-02`, and payment half of `SS-SM-03`.
5. **Phase 4 — Inventory, Council Needs, Scout Custody & Door-to-Door Order Fulfillment:** Implement `src/domain/inventory.py`, `src/domain/orders.py`, `inventory_operations.py`, `unitCampaignId-orderSortKey-index`, Inventory/Custody & Fulfillment htmx tabs, and `CONSUME_SCOUT_CUSTODY` on `OrderEditorPage`; pass Floci concurrency/security tests + `SS-SM-03`, `SS-SM-04`, and `SS-SM-10`.
6. **Phase 5 — Show & Sells, Embedded Slots, Signups/ICS, Booth Sales Desk, We Owe & Finalization/Reopen:** Implement `src/domain/show_and_sell.py`, `show_and_sell_operations.py`, `<kw-sales-desk>`, `<kw-finalization-form>`, `<kw-print-sheets>` (offline `data:` QR), `<kw-ics-button>` (`buildSignupIcs.ts`), `REOPEN-02` deferred stock rule, and single-item `FinalizationSnapshot` + earlier-event auto-reduction; pass Floci races (`SS-API-01..06`) + `SS-SM-05..09` and `SS-SM-11`.
7. **Phase 6 — Cohesive Browser Reporting Island, Server-Report Retirement & AppSync/React Cleanup:** Deliver `/api/v1/datasets/*`, `<kw-report-viewer>` pure-TS report builders + CSV/SheetJS `.xlsx` reconciliation, `test_browser_only_reporting.py`, and `test_smoke_browser_reports.py`; delete `campaign_reporting.py`/`unit-reporting`, `tofu/application/modules/appsync/`, `aws_iam_role.appsync_service`, and `react`/`@mui/*`/`@emotion/*`/`@apollo/client`/`graphql`; drop `'unsafe-inline'` from `style-src` in `frontend/index.html`; pass full Tier 1 + Tier 2 + Tier 3 + Pixel-Parity suite end-to-end against Floci.

### 10.1 Mandatory Arbiter Gate Commands (Every Phase)

```bash
uv run ruff check src/ tests/ scripts/
uv run ruff format --check src/ tests/ scripts/
uv run mypy src/
uv run xenon --max-average A --max-absolute B --exclude '*payment_methods.py,*logging.py' src/
uv run pytest tests/unit --cov=src --cov-fail-under=100 -v
npm --prefix frontend run lint
npm --prefix frontend run typecheck
npm --prefix frontend run test -- --coverage
npx cspell "**" --config cspell.json
uv run pytest tests/live_api/ tests/e2e/ -v --no-cov   # against local Floci (http://localhost:4566)
```

*Repository comment & hygiene bar:* Zero comments, Python documentation strings, or TS/JS JSDoc explaining *what* code does (only concise *why*/constraint notes and required tool directives); zero `TODO`/`FIXME`/`XXX` or commented-out code; use `KernelWorx` (brand) or `kernelworx` (resource prefix), never mixed lowercase `w`.
