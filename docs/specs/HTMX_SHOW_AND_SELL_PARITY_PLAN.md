# KernelWorx HTMX Show & Sell Parity & Clean-URL Specification (Phases 7–10)
<!-- cspell:ignore tablist autoescape odiff pixelmatch jsqr sheetjs vcalendar vevent vtimezone tzid dtstart dtend crlf worktrees -->

**Status:** Approved Arbiter Handoff Specification  
**Branch:** `feat/htmx-apigw-floci` (local fast-forward only; never push unasked; `main` and `dev` untouched)  
**Companion Base Spec:** `docs/specs/HTMX_APIGW_MIGRATION_PLAN.md` (Phases 0–6 baseline)  
**Reference Product Capabilities Audited:** `origin/dev` (`80f21e01`, PRs `#1247`–`#1262`) + Clean-URL, Multi-Kid Parent Show & Sells, Quiet Report Empty States, and Bulk Slot Generation requirements — **ported idiomatically to HTMX + Jinja2 SSR + `@alpinejs/csp` + native HTML5 `<dialog>` + minimal TypeScript Web Component islands + API Gateway REST v1 + Floci**.

---

## 1. Architectural Mandate & Non-Negotiable Guardrails

1. **Idiomatic HTMX Port — Never Cargo-Cult React/MUI/Apollo:**
   * Render server-driven HTML partials (`/api/ui/*`) via auto-escaped Jinja2 templates, declarative `hx-get`/`hx-post`/`hx-patch`/`hx-delete` swaps, out-of-band (`hx-swap-oob`) shell updates, native HTML5 `<dialog class="kw-dialog">` modals, `@alpinejs/csp` for lightweight local toggles (e.g. `"Show all columns"` table class toggle, modal field population, bulk-slot live preview), and the four existing TypeScript Web Component islands (`auth-island.ts`, `pos-island.ts`, `report-island.ts`, `media-admin-island.ts`) strictly where offline/canvas/SheetJS/complex live math warrants client state.
   * Preserve strict CSP (`style-src 'self'`; **zero** inline `style="..."` attributes, **zero** Jinja2 `| safe` outside `src/utils/mui_icons.py`), WCAG 2.1 AAA contrast (`>= 7:1` normal text, `>= 4.5:1` large text), and **100% browser-only reporting, CSV/XLSX, printable sheets, and `.ics` generation**.
2. **Clean Slash-Based URLs & Zero Internal Prefix Exposure:**
   * **Zero query strings for navigation, tabs, modes, or invite/join codes** in browser URLs (`?tab=`, `?mode=`, `?code=`, `?unitId=`, `?unitCampaignId=`, `?includePast=`, `?finalizationVersion=` are forbidden as canonical browser URLs). Every tab, mode, filter route, and code uses clean slash path segments.
   * **Zero DynamoDB internal entity prefixes in browser URLs or user-facing labels:** `UNIT#`, `UC#`, `EVENT#`, `CAMPAIGN#`, `PROFILE#`, `CATALOG#`, `ACCOUNT#`, `ORDER#`, `WE_OWE#`, and `PM#` (raw or `%23`-encoded) must never appear in `window.location`, `href`, `data-nav`, `HX-Push-Url`, `HX-Location`, QR payloads, copied invite links, or visible UI headings.
   * **Silent Legacy URL Normalization:** `frontend/src/shell/router.ts` must normalize any incoming prefixed segment (`UNIT%23<uuid>` -> `<uuid>`) and any legacy query-string link (`/join?code=ABCD1234` -> `/join/ABCD1234`, `/accept-invite?mode=unit&code=...` -> `/accept-invite/unit/...`, `?tab=...` -> `/<tab>`) via `window.history.replaceState` before rendering so existing printed QR codes and bookmarks continue working seamlessly.
   * **CloudFront `/l*` Reservation:** Never introduce any browser route starting with lowercase `/l` (`/login` and `/logout` remain reserved for Cognito).
3. **Frozen Phase 0 Visual Parity & Cost Locks:**
   * `git diff 3f6c7de2..HEAD -- tests/visual/baselines` must stay **`0` lines**.
   * `frontend/src/styles/kw-ui.css` lines `1..6050` remain frozen; append new `.kw-*` rules strictly after line `6050`.
   * Any intentional domain-driven UI addition on a Phase 0 baseline route (`account/shell.html` sidebar, `/scouts`, `/accept-invite`) must be explicitly declared with tight selector and signed-delta `reflowRules` in `tests/visual/diff_manifest.json` so **`node scripts/run_floci_visual_parity.mjs` stays `456 / 456` green (`tolerancePx: 0.5`)**.
   * Preserve all $10/mo cost & IAM guardrails (`cache_cluster_enabled = false`, `0` Regional WAF, 5-behavior CloudFront Free plan, per-domain least-privilege Lambda IAM roles with `DynamoDbCallRecorder` + `python-hcl2` role-scope tests, zero `dynamodb:Scan` on non-admin roles).

---

## 2. Clean Browser URL Map & Shell Navigation

### 2.1 Canonical Prefix-Free Slash Routes

Register a Jinja2 `url_id` filter (`strip_prefix(str(value))`) in `src/utils/jinja.py` and a matching `stripIdPrefix(segment)` helper in `frontend/src/shell/router.ts`. All `/api/ui/*` and `/api/v1/*` handlers continue accepting bare UUIDs and normalizing internally via `src/utils/ids.py` (`ensure_unit_id`, `ensure_unit_campaign_id`, `ensure_event_id`, `ensure_profile_id`, `ensure_campaign_id`, `ensure_catalog_id`).

| Surface | Canonical Clean Browser URLs (All IDs = Bare UUIDs) | Legacy Redirects (`replaceState`) |
| --- | --- | --- |
| **Units List** | `/units` | — |
| **Unit Detail (4 Tabs)** | `/units/:unitId` (renders `settings` tab), `/units/:unitId/settings`, `/units/:unitId/access`, `/units/:unitId/payments`, `/units/:unitId/campaigns` | `/units/:unitId?tab=<tab>` -> `/units/:unitId/<tab>` |
| **Unit Campaign Detail (7 Workflow Tabs)** | `/units/:unitId/campaigns/:unitCampaignId` (renders `stock` tab), `.../stock`, `.../show-sells`, `.../custody`, `.../orders`, `.../credits`, `.../movements`, `.../we-owe` *(conditional opt-in tab)* | `?tab=stock\|inventory` & `.../inventory` -> `.../stock`; `?tab=showSells` -> `.../show-sells`; `?tab=orders` & `.../fulfillment` -> `.../orders`; `?tab=weOwe` -> `.../we-owe`; `.../overview` -> `/units/:unitId/campaigns`; `.../reports` -> `/campaign-reports/unit/:unitId/:unitCampaignId` |
| **Show & Sell Event Detail (6 Tabs + Print Modal)** | `/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId` (renders `allocations` tab), `.../allocations`, `.../slots`, `.../work`, `.../sales`, `.../finalization`, `.../report`, `.../report/v/:version` | `?tab=<tab>` -> `.../<tab>`; `.../print` -> `.../sales` with `#kw-print-sheets-dialog` auto-opened |
| **Parent Multi-Kid Show & Sells Hub** | `/show-sells` (upcoming & active), `/show-sells/past` (includes past events), `/show-sells/:showAndSellId` (event slots & multi-kid signup/cancel/ICS) | `/campaigns/:campaignId/opportunities` -> `/show-sells` |
| **Global Campaign Reports Hub** | `/campaign-reports` (smart default), `/campaign-reports/unit`, `/campaign-reports/unit/:unitId`, `/campaign-reports/unit/:unitId/:unitCampaignId`, `/campaign-reports/unit/:unitId/:unitCampaignId/:reportTab` (`show-sell` \| `seller` \| `inventory` \| `we-owe`), `/campaign-reports/scout`, `/campaign-reports/scout/:profileId`, `/campaign-reports/scout/:profileId/:campaignId` | `/campaign-reports?mode=scout` -> `/campaign-reports/scout`; `/campaign-reports?unitId=<u>&unitCampaignId=<uc>` -> `/campaign-reports/unit/<u>/<uc>` |
| **One-Click Unit Campaign Join** | `/join`, `/join/:code` | `/join?code=<code>` -> `/join/<code>` |
| **Unified 3-Mode Accept Invite** | `/accept-invite` (defaults to `profile`), `/accept-invite/profile`, `/accept-invite/profile/:code`, `/accept-invite/unit`, `/accept-invite/unit/:code`, `/accept-invite/unit-campaign`, `/accept-invite/unit-campaign/:code` | `/accept-invite?mode=<m>&code=<c>` -> `/accept-invite/<m>/<c>` |

### 2.2 Authenticated Sidebar (`src/templates/account/shell.html`) & Visual Parity Manifest

1. **Sidebar Structure:**
   * **Top Group (4 items — 0px shift vs. Phase 0):** `Home` (`/home`, `Home`), `My Scouts` (`/scouts`, `Person`), `Catalogs` (`/catalogs`, `Inventory`), `Payment Methods` (`/payment-methods`, `Payment`).
   * **Divider 1**
   * **Middle Group (4 items):** `Units` (`/units`, `Groups`), **`Show & Sells`** (`/show-sells`, `Storefront`), **`Campaign Reports`** (`/campaign-reports`, `Assessment`), `Accept Invite` (`/accept-invite`, `CardGiftcard`). *(Removes the misleading `"Unit Campaigns"` -> `/join` sidebar link.)*
   * **Divider 2**
   * **Bottom Group:** `Settings` (`/settings`, `Settings`, active on both `/settings` and `/account/settings`) + conditional Divider + `Admin Console` (`/admin`, `AdminPanelSettings`).
2. **SVG Icon Registry (`src/utils/mui_icons.json`):** Add validated 24×24 Material SVG paths for `Groups`, `Group`, `GroupAdd`, `Storefront`, `Event`, `AddBox`, `Tune`, `LocalShipping`, `History`, `Assignment`, `ReceiptLong`, `Star`, and `Redeem`.
3. **Explicit `tests/visual/diff_manifest.json` Declarations:**
   * Update `retired_shared_campaign_nav` with `role=button:Show & Sells` / `role=link:Show & Sells` and tight `y`-axis `reflowRules` (`+49.14px` ± `0.6px` at viewports `>= 900px`: `1024x768`, `1366x768`, `1440x900`) for `Accept Invite`, `Settings`, and admin-only `Admin Console`.
   * Add `scouts_join_unit_campaign_cta` on `routes: ["/scouts"]` for the new `"Join a Unit Campaign"` header button (`GroupAdd` icon, `data-nav="/join"`) and the resulting horizontal/mobile header button reflow.
   * Expand `unified_accept_invite_copy` on `routes: ["/accept-invite"]` for the 3-mode invite tab strip and vertical reflow of `Invite Code` + `Accept Invite`.

---

## 3. Units, 4-Tab Unit Detail, One-Click Join & 3-Mode Accept Invite (Phase 7)

### 3.1 `/units` & Create Unit Dialog
1. Add outlined **`"Redeem Unit Invite"`** header action (`Redeem` icon, `data-nav="/accept-invite/unit"`) next to `"Create Unit"`.
2. In Create Unit `<dialog>`:
   * Auto-detect browser IANA timezone (`Intl.DateTimeFormat().resolvedOptions().timeZone || 'America/Denver'`) on dialog open when untouched.
   * Start `Unit Type` unselected (`""`, `"Select unit type…"` placeholder) to force explicit choice (`Pack`, `Troop`, `Crew`, `Ship`, `Post`, `Club`, `District`, `Council`, `Other`, while backend accepts any trimmed `1..40`-char non-control string); widen `src/domain/units.py` state validation to include US territories/military mail codes (`PR`, `GU`, `VI`, `AS`, `MP`, `AE`, `AP`, `AA`) alongside 50 states + `DC`.
   * Retain duplicate-metadata detection on normalized `unitType#unitNumber#city#state` and surface a persistent warning callout on `UnitSettings` whenever `duplicateMetadataWarning` is true (`metadataKey-createdAt-index` has `> 1` unit).

### 3.2 4-Tab `UnitDetailPage` (`/units/:unitId/:tab`)
Use an in-place HTMX shell (`data-kw-shell-key="unit|<unitUuid>"`, `#kw-unit-tab-panel`) with friendly `"Unit Not Found"` empty state (`"Back to Units"` button) on `404`:
1. **`Settings` (`/units/:unitId/settings`, default):**
   * Make `Display Name` optional; submitting a blank `Display Name` resets `displayName` to `"{unitType} {unitNumber}"` (`src/domain/units.py`).
   * Add timezone helper caption: `"Schedules for this unit's campaigns are interpreted in this timezone."`
2. **`Unit Admins & Invites` (`/units/:unitId/access`):**
   * **Enable self-revocation:** Render an active `"Revoke"` button on **every** admin row (including the signed-in caller) whenever `adminCount > 1` (self-revocation redirects via `HX-Location` / `data-nav` to `/units`); when `adminCount <= 1`, render a disabled `"Revoke"` button with caption `"You are the only unit admin, so access cannot be removed. Create an invite so another admin can take over first."`
   * On each pending invite row, provide both **`Copy Code`** and **`Copy Link`** (`{origin}/accept-invite/unit/{inviteCode}`).
   * Proactively disable the Create Invite form when `activeInviteCount >= 20` with explanatory text; default invite expiry to `7` days (`1..14` allowed).
   * If an existing Unit Admin submits a valid invite code for a Unit they already administer, return `409 ALREADY_EXISTS` (`"You are already a Unit Admin for this unit"`) **without consuming the invite**.
3. **`Payment Methods` (`/units/:unitId/payments`):**
   * Sign `qrCodeUrl` for **both active and inactive** custom payment methods in Unit Admin views so admins can preview/replace/remove QRs while a method is deactivated.
   * Include QR preview `<dialog>` and confirmation `<dialog>` on custom method deactivation.
4. **`Campaigns` (`/units/:unitId/campaigns`):**
   * Each campaign card displays `{campaignName} ({campaignYear})`, `Active`/`Inactive` chip, **`{catalogName} · {activeSellerCount} seller(s)`**, inline `Edit` `<dialog>`, `Activate`/`Deactivate` toggle, `Open Campaign` (`data-nav="/units/{unitUuid}/campaigns/{ucUuid}"`), monospace `Join code` + `Copy Code`, **`Join Invite` `<dialog>` button (`QrCode2` icon)**, and the **Seller Roster** table (`Remove` button + `Removed` status chip).
   * **`Join Invite` `<dialog>`:** Renders an inactive-campaign warning callout when `!isActive`, a **220×220 scannable QR image** generated client-side (`qrcode` in `media-admin-island.ts`, `alt="Join invite QR code for {campaignName} ({campaignYear})"`) encoding **`{origin}/join/{joinCode}`**, visible monospace `Join code` + `Copy Code`, and visible monospace `Invite link` + `Copy Link`.
   * **Active Show & Sell Shift Guard on Roster Removal:** `remove_unit_campaign_member` (`src/handlers/unit_campaign_ops.py`) must require client `expectedVersion` (and optional `idempotencyKey`) and call `unit_auth.assert_no_active_unit_campaign_signups(unit_campaign_id, profile_id)`, refusing removal with `409 CONFLICT` (*"Cannot remove membership while this Scout has active Show & Sell shift signups in this Unit Campaign. Cancel their upcoming shifts first."*) whenever the Scout holds an `ACTIVE` `SCOUT_COMMIT#` / `SIGNUP#` on a non-`CANCELLED`, non-`FINALIZED` event in that Unit Campaign whose slot `endAt > now`.

### 3.3 One-Click Unit Campaign Join (`/join` & `/join/:code`) & IAM Scope Update
1. **UI (`src/templates/units/join.html` & `_join_preview.html`):**
   * **Remove `<select name="campaignId">` (`"Scout Campaign (optional)"`) completely.**
   * After code lookup (or auto-lookup on `/join/:code`), display what the user is joining (`Unit`, `Unit Campaign`, `Year`, `Catalog`), a single **`Scout Profile`** `<select>` listing writable profiles as `"{sellerName} (Owner)"` / `"{sellerName} (Shared)"` (or an empty state with a keyboard-focusable `"Go to My Scouts"` link to `/scouts`), and one **`"Join Campaign"`** submit button (with payload-scoped `idempotencyKey` rotated on code/profile change).
   * On success, render `"Successfully joined {campaignName}!"` with a `"View My Scouts"` link (`data-nav="/scouts"`) and disable duplicate submit for that `(joinCode, profileId)` selection.
2. **Backend Deterministic Auto-Select / Auto-Provision (`src/handlers/unit_campaign_ops.py`):**
   * Keep explicit `campaignId` handling backward-compatible for REST v1 callers that pass `campaignId`; when `campaignId` is omitted:
     1. If membership for `(unitCampaignId, profileId)` is already `ACTIVE` (on a non-replay `idempotencyKey`), raise `409 CONFLICT` (`"This profile is already a member of this unit campaign"`).
     2. If membership exists with `status == "REMOVED"`, reactivate its immutable bound `campaignId` (verifying campaign exists, `isActive != False`, `catalogId == uc.catalogId`, and `CAMPAIGN_JOIN#<cid>/GUARD` is free).
     3. Otherwise, strongly-consistently query `tables.campaigns` for `profileId`, filter to `isActive != False` and `catalogId == uc.catalogId`, sort **oldest-first** by `(createdAt, campaignId)`, and select the first campaign whose `CAMPAIGN_JOIN#<cid>/GUARD` (`ConsistentRead=True`) is free.
     4. Only if zero existing campaigns qualify, provision a new `CAMPAIGN#<uuid>` (`campaignName = uc.campaignName`, `campaignYear = uc.campaignYear`, `catalogId = uc.catalogId`) **AND atomically update `tables.profiles` (`SET latestCampaignId = :cid, updatedAt = :now`) inside the same `TransactWriteItems`**.
3. **Scoped IAM Addition (`tofu/application/modules/iam/main.tf` + `tests/unit/test_unit_ops_role_scope.py`):**
   * Grant `lambda_unit_ops_dynamodb`:
     * `dynamodb:UpdateItem` on `var.dynamodb_table_arns["profiles"]` (base table ARN only, no index write) for `latestCampaignId` stamping.
     * Read-only `dynamodb:GetItem` and `dynamodb:Query` on `var.dynamodb_table_arns["unit_campaign_ledger"]` for `assert_no_active_unit_campaign_signups`.
   * Update `test_unit_ops_role_scope.py` to exercise both paths against the HCL policy.

### 3.4 Unified 3-Mode `/accept-invite` (`/accept-invite/:mode[/:code]`)
* Retire the blind 2-leg `X-KW-Invite-Not-Found` fallback in `frontend/src/shell/formInteractions.ts` (which misreported 10-char profile typos as 16-char unit validation errors and burned hourly unit throttle quota).
* Render an accessible 3-way segmented mode bar (`aria-label="Invite type"`) switching via clean slash URLs:
  1. **`Scout Share Invite`** (`/accept-invite` or `/accept-invite/profile[/:code]`): posts to `POST /api/ui/profiles/invites/redeem`, shows granted permissions, and auto-redirects to `/scouts` after `2000ms`.
  2. **`Unit Admin Invite`** (`/accept-invite/unit[/:code]`): posts to `POST /api/ui/units/invites/redeem`, shows `"Successfully accepted! You are now a Unit Admin."`, and **auto-redirects to `/units/{unitUuid}` after `2000ms`**.
  3. **`Unit Campaign Invite`** (`/accept-invite/unit-campaign[/:code]`): embeds the shared One-Click Join partial directly inside `/accept-invite`, pre-filling and auto-looking-up `:code` when present.

---

## 4. 7-Tab Unit Campaign Shell, Compact Stock Table, Custody, Fulfillment & Movements (Phase 8)

### 4.1 7-Tab Unit Campaign Detail Shell (`/units/:unitId/campaigns/:unitCampaignId/:tab`)
1. **Header (`src/templates/units/campaign_shell.html`):**
   * Breadcrumbs: `Units` (`/units`) -> `{unitDisplayName}` (`/units/{unitUuid}`) -> `{campaignName} {campaignYear}`.
   * `page_header`: Title `"{campaignName} {campaignYear}"`, subtitle `"{unitDisplayName}"`, `Back` button (`label="Back"`, `aria-label="Back to unit"`, `back_href="/units/{unitUuid}/campaigns"`).
   * Header actions:
     1. Outlined **`Council Need Basis` chip** (`"Physical Stock"` or `"After Assignments"`).
     2. Outlined **`Join Invite`** button (`QrCode2` icon) opening the scannable QR `<dialog>`.
     3. Outlined **`Open Reports`** button (`data-testid="open-unit-campaign-reports-button"`, `data-nav="/campaign-reports/unit/{unitUuid}/{ucUuid}"`).
2. **Scrollable 7-Tab Bar (`.kw-tabs-scrollable`, Leading Icons, Workflow Order):**
   1. **`Stock`** (`Inventory` icon, `.../stock`, default on bare `/units/:unitId/campaigns/:unitCampaignId`)
   2. **`Show & Sells`** (`Event` icon, `.../show-sells`)
   3. **`Scout Custody`** (`People` icon, `.../custody`)
   4. **`Order Fulfillment`** (`Assignment` icon, `.../orders`)
   5. **`Scout Credits`** (`Star` icon, `.../credits`)
   6. **`Movement History`** (`History` icon, `.../movements`)
   7. **`We Owe`** (`ReceiptLong` icon, `.../we-owe` — **opt-in conditional tab**: rendered **only** when `active_tab == "we-owe"` OR at least one event in the Unit Campaign has `weOweEnabled == True` OR any `WE_OWE#` obligation / `soldInPossessionQty > 0` / `uncoveredWeOweQty > 0` exists; when an event enables `weOweEnabled`, emit an `hx-swap-oob` update on `#kw-uc-tablist` so the `We Owe` tab appears immediately without a full reload).

### 4.2 Compact Stock Table with `"Show all columns"` Switch & Modal Action `<dialog>`s (`.../stock`)
1. **Retire the 15-card stacked inline forms in `src/templates/inventory/panel.html`** in favor of `src/templates/inventory/stock.html`:
   * Right-aligned **`"Show all columns"` switch** (`@alpinejs/csp` `x-data="kwStockTable"` toggling `.kw-stock-table--expanded` — zero inline styles, zero server round-trip):
     * **Compact Default (7 columns):** `Product` (**sticky left** with opaque container background & `border-collapse: separate; border-spacing: 0`), `On Hand` (`kernelPhysicalQty`), `Available` (**`unassignedKernelQty`**), `Assigned` (`assignedOpenQty`), `With Scouts` (`withScoutQty`), highlighted **`Council Need`** (`"{primaryLabel}: {primaryQty}"`), and `Actions` (`nowrap`).
     * **Expanded View (14 columns):** `Product` (sticky left), `Kernel Physical`, `Sold in Possession`, `Sellable`, `Assigned`, `Unassigned`, `Assignment Overage`, `With Scout`, `Total Unit-Owned`, `Council On Order`, `Unfulfilled Demand`, `Council Need ({primaryLabel})`, `Council Need ({secondaryLabel})`, `Actions`.
   * **3 Compact Icon Action Buttons per Catalog Row** (hidden with `"Removed from catalog"` badge when `inCatalog == False`):
     1. `Record Receipt` (`AddBox` icon, `aria-label="Record Receipt"`) -> opens shared `<dialog id="kw-stock-receipt-dialog">` (`Quantity` positive int, optional multiline `Reason`).
     2. `Adjust Stock` (`Tune` icon, `aria-label="Adjust Stock"`) -> opens `<dialog id="kw-stock-adjust-dialog">` (`Delta` non-zero signed int, **required** multiline `Reason`, `expectedVersion`).
     3. `Adjust On Order` (`LocalShipping` icon, `aria-label="Adjust On Order"`) -> opens `<dialog id="kw-stock-on-order-dialog">` (`Delta` **non-zero signed int `quantityDelta`**, optional multiline `Reason`, `expectedVersion`).
   * **Modal Error & OCC Discipline:** Dialog HTMX forms target an inline `#kw-stock-dialog-error` container on `422`/`409` (`hx-target-error`) so validation and conflict messages display inside the open modal without wiping user input; on `200`, the response swaps `#kw-uc-tab-panel` and closes the modal.
2. **Council On-Order Signed Delta (`PATCH /api/v1/inventory/unit-campaigns/{id}/council-on-order`):**
   * Accept **`quantityDelta: int`** (non-zero signed integer; reject `0` with `400 INVALID_INPUT`, reject `current + quantityDelta < 0` with `409 CONFLICT`), writing `COUNCIL_ON_ORDER_ADJUSTMENT` with `councilOnOrderDelta = quantityDelta`.

### 4.3 Critical Show & Sell Allocation Guard (`unassigned_kernel_qty`) Across All Non-Booth Draws
Enforce **`quantity <= unassigned_kernel_qty`** (`max(0, sellable_kernel_qty - assigned_open_qty)`) across **all three** non-event Kernel stock consumers, failing with `409 CONFLICT` whenever a draw would consume stock allocated to open Show & Sell events:
1. `issue_custody` (`src/handlers/rest_inventory.py`)
2. `fulfill_unit_order` when `source == "KERNEL_STOCK"` (`src/handlers/inventory_fulfillment_ops.py`)
3. `set_we_owe_reservation` (`reserve`, `src/handlers/show_sell_sales_ops.py`)

### 4.4 Dedicated `Scout Custody` Tab & Atomic Multi-Product Batch Return (`.../custody`)
1. Top-level **`"Issue Stock to Scout"`** primary button opening `<dialog id="kw-issue-custody-dialog">` (`Scout` select of `ACTIVE` roster members, `Product` select, `Quantity`, optional multiline `Reason`; allowed for active roster members even if `unitCampaign.isActive` is false).
2. Group non-zero custody balances **by Scout card** (`"{sellerName} · {totalQty} in custody"`, preserving `REMOVED` badge when `memberStatus == "REMOVED"`).
3. Inside each Scout card, render an **atomic multi-product batch return form**:
   * One return quantity input per product held by that Scout (blank = 0/skip, max = `withScoutQty`), a shared optional multiline **`Reason`** field, and **`"Return to Unit stock"`** submit button.
   * Backend `POST /api/v1/inventory/unit-campaigns/{id}/custody/return` (and UI `POST /api/ui/inventory/unit-campaigns/{id}/custody/return`) accepts `items: [{ productId, quantity, expectedCustodyVersion? }, ...]` (up to `29` products in a single atomic `TransactWriteItems`, while keeping single-product `{ productId, quantity }` backward-compatible).

### 4.5 Dedicated `Order Fulfillment` Tab, Redaction Fix, Reversal Reason Modal & `OrderEditorPage` Locks
1. **Unit-Order Redaction Fix (`src/domain/orders.py::project_unit_order_redacted`):**
   * Remove **`totalAmountCents`** and **`status`** from `project_unit_order_redacted`; project strictly `{ orderId, profileId, campaignId, sellerName, unitId, unitCampaignId, orderDate, fulfillmentVersion, lineItems, fulfillments }` (zero buyer PII, zero payment status, zero financial totals). Support optional `campaignId` query filter on `GET .../unit-orders`.
2. **Manual Fulfillment Sources & Modals (`src/templates/inventory/fulfillment.html`):**
   * Restrict manual post-creation fulfillment to **`KERNEL_STOCK` (`"Kernel Stock"`)** and **`COUNCIL_DIRECT` (`"Council Direct"`)** (accept legacy `"EXTERNAL_COUNCIL"` alias in API input, normalizing to `"COUNCIL_DIRECT"`; **remove manual `SCOUT_CUSTODY` from post-creation fulfillment** — Scout custody draws happen exclusively at order creation).
   * Order card heading renders `"{sellerName} · Ordered {formattedDate}"` (never raw `ORDER#<uuid>`).
   * `"Fulfill"` button opens `<dialog id="kw-fulfill-line-dialog">` (`Stock Source` starting blank + `Quantity`).
   * `"Reverse"` button opens `<dialog id="kw-reverse-fulfillment-dialog">` with a **REQUIRED multiline `Reason`** (enforced on both REST v1 and HTMX UI; blank reason -> `400`/`422 INVALID_INPUT`). Render friendly labels (`"Kernel Stock"`, `"Council Direct"`, `"Scout Custody"`; `"Fulfillment"`, `"Reversal"` with signed `-qty`).
3. **Scout `OrderEditorPage` Parity (`src/templates/campaigns/order_editor.html` + `rest_campaigns_orders.py`):**
   * **Custody Toggle Default & Graceful Backend Handling:** When `not is_editing and custody_available`, render `"Consume With Scout custody stock"` **checked (`true`) by default** (preserving 0-diff Phase 0 baselines on unjoined `camp-1`). On `create_order`, accept `fulfillmentMode` in `{"NONE", "STANDARD", "CONSUME_SCOUT_CUSTODY"}`, gracefully consume `0` without `409` if unjoined or holding `0` custody, include an in-transaction `condition_check` on `CAMPAIGN_JOIN#<cid>/GUARD` when joined, support optional `idempotencyKey`, allow partial customer addresses, and block deleting any order where `bool(order.get("fulfillments"))` is non-empty (preserving reversed audit trails).
   * **Edit-Mode Fulfilled Line Locks:** On lines where `fulfilledQuantity > 0` or `lineItemId` appears in `order.fulfillments`, disable the Product `<select>` (emitting a companion `<input type="hidden" name="productId">` so HTML form submission preserves the product), disable the `"Remove product"` button (updating `syncLineItemRemoveButtons` in `formInteractions.ts` to respect `data-locked-line="true"`), clamp Quantity `min` to `max(1, fulfilledQuantity)`, and render `"{{ line.fulfilledQuantity }} fulfilled"` caption below the Product select.
   * **Payment QR Preview in Order Editor:** Include signed `qrCodeUrl` on profile payment methods loaded for `OrderEditorPage`; when the selected method has a `qrCodeUrl`, show an accessible `"View QR code"` icon button opening a `<dialog>` preview so the Scout can show their QR at the door.

### 4.6 Dedicated `Scout Credits` Tab (`.../credits`) & `Movement History` Tab (`.../movements`)
1. **`Scout Credits` (`src/templates/units/scout_credits.html` + `GET /api/v1/units/{unitId}/campaigns/{unitCampaignId}/credits` + `GET /api/ui/units/{unitId}/campaigns/{unitCampaignId}/credits`):**
   * Render one card per Scout with approved Show & Sell credits (`sellerName`, total `formatCents(approvedAmountCents)` chip, `{N} credit event(s)` chip, per-event rows showing **`{eventLocationName} ({formattedEventDate}) · {actualMinutes} min · {amount}`** — never raw `EVENT#<uuid>` — and campaign footer `"Total approved Show & Sell credit: $X.XX"`).
2. **`Movement History` (`src/templates/inventory/movements.html`):**
   * Persist and project **4 signed bucket deltas** on `MOV#` items (`physicalDelta`, `soldInPossessionDelta`, `councilOnOrderDelta`, `custodyDelta`, back-computing from `movementType` + `quantityDelta` for legacy single-delta rows) and format combined deltas (`"Physical -4, Custody +4"`, `"On Order +12"`, `"In Possession +1"`, `"No stock changes"`).
   * Format `Timestamp` with **both local date and time** in `unitTimezone`.
   * Support backend filters (`productId`, `movementType`, `profileId`, `startAt`, `endAt` `<= 366` days, paginating DynamoDB until `limit` matches are collected) and HTMX `Product` + `Movement Type` filter `<select>` controls swapping `#kw-movements-table-wrap`.

---

## 5. Show & Sell Full Lifecycle, Rescheduling, Bulk Slots, POS, Print & Finalize (Phase 9)

### 5.1 Single-Day Event Creation (0 Initial Slots/Products), Event Cards & `zoneTime` DST Rules
1. **Single-Day Create `<dialog>` (`src/templates/show_and_sell/unit_list.html`):**
   * Ask only for `Location Name`, optional `Address`, single **`Date` (`type="date"`)**, **`Start` (`type="time"`)**, **`End` (`type="time"`)** with helper `"Show & Sells run on a single day. Times are in the unit's timezone (<unitTimezone>)."`, `Default Split Method` (`EQUAL` / `TIME_WORKED`), and opt-in **`Enable We Owe`** checkbox (default unchecked `false`).
   * Create events with **`slots: []` (`MIN_SLOTS = 0`) and `productIds: []`** (slots and allocations are configured post-create; `event.productIds` unions automatically whenever allocations or sales touch any catalog product).
2. **Event List Cards (`unit_list.html`):**
   * Render friendly Title-Case effective-status chips (`Scheduled`, `Active`, `Ended`, `Finalized`, `Reopened`, `Cancelled`), collapsed same-day window (`Mar 1, 2026, 9:00 AM – 5:00 PM (MST)`), pluralized slot count chip (`0 slots` / `1 slot` / `N slots`), `"We Owe Enabled"` chip when true, **`Reason: <cancellationReason>`** when cancelled with a non-blank reason (omitted when blank), and inline **`Open Event`**, **`Edit`** (unlocked events), and **`Cancel Event`** (unlocked events) actions.
3. **Strict `zoneTime` & DST Handling (`frontend/src/lib/timezone.ts` + `src/utils/ui_helpers.py` + `src/domain/show_and_sell.py`):**
   * Never silently fall back an invalid/empty `unitTimezone` to `UTC` on write conversion (reject with `INVALID_INPUT`).
   * Reject nonexistent DST spring-forward wall times; resolve ambiguous DST fall-back wall times deterministically to the first occurrence (`fold=0`); detect stored `fold=1` or multi-day legacy windows (`wallInstantRoundTrips`) so Edit dialogs preserve untouched endpoints verbatim; collapse same-day dates in `formatWindowInTimezone`.

### 5.2 Atomic Event Rescheduling (`PATCH /api/v1/show-and-sells/{showAndSellId}` + Edit `<dialog>`)
Lift the immutability block on `startAt`/`endAt` and implement atomic rescheduling:
1. `startAt` and `endAt` must be omitted together or supplied together (unchanged canonical pair = no-op).
2. **Preconditions (`409 CONFLICT` on breach):**
   * Event must not be `FINALIZED`, `CANCELLED`, `REOPENED`, or have `latestFinalizationId` set.
   * Zero active (non-`VOIDED`) sales and zero `OPEN` We Owe obligations.
   * If moving `new_start > now`, zero active signups may have `actualMinutes > 0` or `confirmedAt` set.
3. **Slot & Allocation Shift Rules:**
   * `date_shift = new_start_local.date() - old_start_local.date()` in `unitTimezone`.
   * Same-day window edit (`date_shift == 0`): preserve every stored slot verbatim (including `fold=1`), verifying `[slot.startAt, slot.endAt] ⊆ [new_start, new_end]` (`409 CONFLICT`).
   * Cross-day move (`date_shift != 0`): shift each slot's local date by `date_shift` (`fold=0`), rejecting spring-forward nonexistent times (`400`/`422`) or collapsed fall-back windows (`409`), verifying new slot duration `>= signup.actualMinutes` (`409`), verifying zero cross-Unit `SCOUT_COMMIT#` overlaps and zero intra-event moved-slot overlaps (`409`), and verifying every `OPEN` allocation on `[new_start, new_end]` against `sellable_kernel_qty` sweep-line (`409`).
4. **Single `<= 100`-Item `TransactWriteItems`:** Update `EVENT#`, move `COMMIT#` rows, bump `SCOUT_COMMIT#<pid>/GUARD`s, update `OPEN` `ALLOC#` windows (`version + 1`), and delta-0 CAS check `BAL#` versions.

### 5.3 Unlocked Event Cancellation with Optional Reason (`POST .../cancel` + Cancel `<dialog>`)
1. Allow cancelling **any unlocked event (`SCHEDULED`, `ACTIVE`, `ENDED`, `REOPENED`)**, even after `startAt` has passed (`FINALIZED` must reopen first; `CANCELLED` is terminal).
2. Make `reason` **OPTIONAL** (blank/omitted -> `None`, max `300`–`500` chars when provided; helper `"Optional — leave blank if you don't need a note."`).
3. **Financial Safety Guards (`409 CONFLICT`):** Refuse cancellation if any active (non-`VOIDED`) sale exists, any `OPEN` We Owe obligation exists, or net stock return variance across prior `FINAL#` snapshots is non-zero.
4. **Single `<= 100`-Item Atomic Cascade:** Release `OPEN` `ALLOC#` rows (writing `EVENT_RELEASE` `MOV#` rows), set `SIGNUP#` rows `CANCELLED` (resetting `actualMinutes = 0, confirmedAt = None, confirmedByAccountId = None`), **delete** `COMMIT#` rows + bump `SCOUT_COMMIT#<pid>/GUARD` per Scout, clear `roundingDraftByProfileId = {}`, and set `EVENT#` `status = "CANCELLED"`.

### 5.4 Event Detail Shell, Unlocked Time-Only Slots & Atomic Bulk Slot Generator
1. **Event Detail Shell (`src/templates/show_and_sell/event_shell.html`):**
   * **Verify route tenancy:** `_ui_event_shell` (and tab handlers when `unitId`/`unitCampaignId` are supplied) must verify `event.unitId == ensure_unit_id(unitId)` and `event.unitCampaignId == ensure_unit_campaign_id(unitCampaignId)` (returning `404` / `"Show & Sell Not Found"` on mismatch).
   * Header displays friendly Title-Case status chip, subtitle **`"<collapsed event window> · <unitTimezone>[ · <address>]"`**, and **`"Printable Sheets"`** button opening `<dialog id="kw-print-sheets-dialog">`.
   * 6 clean slash tabs (default **`allocations`**): `Allocations` (`.../allocations`), `Slots & Signups` (`.../slots`), `Work Confirmation` (`.../work`), `Sales Desk` (`.../sales`), `Finalization & Reopen` (`.../finalization`), `Event Report` (`.../report`).
2. **Unlocked Time-Only Slots (`.../slots`):**
   * Allow slot create/edit/delete on **`SCHEDULED`, `ACTIVE`, `ENDED`, and `REOPENED`** (`MIN_SLOTS = 0`; shrinking a slot's duration below any active signup's `actualMinutes` fails `409 CONFLICT`).
   * Make `label` **OPTIONAL** (`None` when omitted/blank); remove the redundant `Label` field from Add/Edit Slot `<dialog>`s and use single-day **`type="time"` `Start` and `End`** inputs inheriting the event's date in `unitTimezone` (rendering the formatted window `9:00 AM – 11:00 AM` as the slot heading while preserving any legacy `label`).
   * Support single-slot upsert (`POST /api/v1/show-and-sells/{id}/slots`) and delete (`DELETE /api/v1/show-and-sells/{id}/slots/{slotId}`) alongside bulk replace.
   * Filter already-signed-up Scouts out of each slot's `"Sign Up Scout"` `<select>`, allow admin signups regardless of `uc.isActive`, and delete `COMMIT#` + reset `actualMinutes = 0` on signup cancel.
3. **Atomic Bulk Slot Generator (`"Generate Slots"` `<dialog>` + `POST .../slots/bulk`):**
   * Next to `"Add Slot"`, provide **`"Generate Slots"`** opening `<dialog id="kw-generate-slots-dialog">` (`@alpinejs/csp` `x-data="kwBulkSlotGenerator"`):
     * Window `Start` (`type="time"`, default event start) to `End` (`type="time"`, default event end).
     * Slot Duration selector: presets **`30 min`**, **`1 hr`**, **`1.5 hr`**, **`2 hr`**, **`3 hr`**, or **`Custom (minutes)`** + **`Capacity`** (`1..100` Scouts per slot, default `2`).
     * Remainder handling when `(end - start)` is not an exact multiple of duration: explicit radio/select (`Skip remainder` vs `Create shorter final slot`), plus **live preview list** of exact generated slots (`9:00 AM – 11:00 AM (cap 2)`, ...) and total slot count check (`existing + generated <= 20`, skipping or flagging identical windows).
     * Commits all generated slots atomically in **one `TransactWriteItems` & single event version bump** (`POST /api/v1/show-and-sells/{id}/slots/bulk` + `POST /api/ui/show-and-sells/{id}/slots/bulk`).

### 5.5 Dedicated `Work Confirmation` Tab (`.../work`) & Full-Catalog `Allocations` Tab (`.../allocations`)
1. **`Work Confirmation` (`src/templates/show_and_sell/work.html` + `POST .../work`):**
   * Batch endpoint `POST /api/v1/show-and-sells/{id}/work` (`confirmShowAndSellWork`, up to `98` changed entries atomically with `expectedVersion` & `idempotencyKey`, bumping event version and stamping `confirmedAt` + `confirmedByAccountId`).
   * Shows `"Work confirmation opens once the Show & Sell starts."` callout when `SCHEDULED`; displays Scout name, formatted slot window, `"<duration> min max · Confirmed: <actualMinutes> min"`, `max="<duration>"` on inputs, live `"Total Confirmed Minutes: <sum>"`, and single `"Save Work Confirmation"` submit.
2. **`Allocations` (`src/templates/show_and_sell/allocations.html` + `POST .../allocations`):**
   * Editable on **`SCHEDULED`, `ACTIVE`, `ENDED`, and `REOPENED`** across **all catalog products** (auto-adding newly allocated products to `event.productIds`).
   * Input is target **`remainingQty`** (changed products, idempotent): increases increment `allocatedQty` + write `EVENT_ASSIGN` `MOV#`; decreases increment `releasedQty` (transitioning `status = "RELEASED"` when `target == 0`) + write `EVENT_RELEASE` `MOV#`.
   * Re-derive sequential over-assignment warnings on **every `GET` render** from `assignmentOverageQty > 0` so warnings persist across tab switches/reloads, and include an accessible keyboard/touch **`"Over-assignment help"`** disclosure (`<details class="kw-disclosure">` or `aria-expanded` toggle).

### 5.6 Booth Sales Desk, We Owe Integrity, Printable Sheets Modal & Finalization Parity
1. **Booth Sales Desk (`<kw-sales-desk>` + `src/handlers/show_sell_sales_ops.py`):**
   * **Immediate Stock Allocation Cap:** Even when `weOweEnabled == True`, pre-finalized (`ACTIVE`/`ENDED`) `immediateQty` increases **must never exceed the event's open `ALLOC#.remainingQty`** (nor `sellableKernelQty`); unallocated units must be entered as `weOweQty`.
   * **Sale Correction & Void Audit:** Require non-blank **`Correction Reason`** on sale edits (appending `{ revision, reason, editedByAccountId, editedAt, ... }` to `priorRevisions`), require non-blank **`Void Reason`** (empty default input — remove pre-filled `"Voided from Sales Desk"`), default `saleAt` server-side when omitted (`now` clamped to `[startAt, endAt]` on create; stored `saleAt` on edit), and display **`Buyer` (`Walk-up` fallback)** + **`Rev N` chip** (`revision > 1`) in the Recorded Sales table.
2. **We Owe Section (`src/templates/show_and_sell/we_owe.html`):**
   * Remove standalone We Owe `Cancel` action that left sale totals/pools out of sync (We Owe reductions/cancellations flow exclusively through Sale Correction or Sale Void).
   * Add HTMX `Obligation Status` filter (`All` / `Open` / `Closed`), Event `locationName`, `Original` qty, `Total Value`, `Closed · Fulfilled` / `Closed · Cancelled` chips, optional `Note` on Fulfill (`RESERVED_KERNEL` / `COUNCIL_DIRECT`), and Fulfillment History rows. Enforce `unassigned_kernel_qty` on We Owe `Reserve`.
3. **Printable Sheets `<dialog>` Modal (`<kw-print-sheets>` in `report-island.ts`):**
   * Render inside `<dialog id="kw-print-sheets-dialog">` openable from `event_shell.html` header (and Sales Desk header) with two tabs:
     1. **`Sales Sheet`:** Offline Catalog Price & Tally table **PLUS** all active recorded sales (buyer, payment method, `otherDetails`, line items, subtotals) and running `Total: $X.XX`.
     2. **`Payment Help Sheet`:** **All** active unit payment methods (built-in `Cash`, `Check`, `Other` + active custom methods with offline `data:` QR images) and `Generated` timestamp formatted in **`unitTimezone`** with short timezone name.
4. **Finalization, Return Variance Reasons, Later-Event Auto-Reduction & Full Snapshot View (`.../finalization`):**
   * **Status Gate:** Allow `finalize_show_and_sell` **only in `ENDED` and `REOPENED`** (`409 CONFLICT` if `SCHEDULED` or `ACTIVE`; UI shows `"Finalization opens once the Show & Sell ends."` while `SCHEDULED`/`ACTIVE`).
   * **Return Reconciliation Table:** Display `Expected Return`, `Actual Return`, live **`Variance`**, and a **REQUIRED `Variance Reason`** input whenever `variance != 0` (validated server-side and persisted in `FINAL#.returnLines` and `EVENT_RETURN_VARIANCE` movements).
   * **Later-Event Auto-Reduction:** Only auto-reduce `OPEN` allocations on **later-starting** events (`other.startAt >= finalized_event.startAt`), incrementing `releasedQty` (preserving `allocatedQty`) and setting `status = "RELEASED"` when `remainingQty == 0`.
   * **Summary Tiles, Rounding & Snapshot History:** Show all 5 summary tiles (`Whole-Event Pool`, `Split Method`, `Confirmed Minutes`, `Calculated Expected Cash`, `Open We Owe`); hide Rounding Cents column when `unassignedCents == 0`; validate `save_rounding_draft` server-side (`actualMinutes > 0`, `sum <= unassignedCents`, idempotent) and restore `roundingDraftByProfileId` on `reopen_show_and_sell`; render the complete **Approved Snapshot card** (actor/timestamp, pool, 5-line cash reconciliation with adjustment/discrepancy reasons, return lines with variances/reasons, 5-column credit table with minutes/base/rounding/total, warnings) + modal Reopen `<dialog>` + full multi-version **Finalization History**.

---

## 6. Multi-Kid Parent Show & Sells Hub, Global `/campaign-reports` & Proof Gates (Phase 10)

### 6.1 Multi-Kid Parent `Show & Sells` Hub (`/show-sells`, `/show-sells/past`, `/show-sells/:showAndSellId`)
1. **Why & UX Flow:** Parents often manage multiple Scouts across one or more Units. Instead of burying Show & Sell behind a single Scout's `/scouts/:profileId/campaigns/:campaignId/orders` header button and flattening every slot onto one page:
   * Remove the `"Show & Sell Opportunities"` button from `src/templates/campaigns/shell.html` (and silently redirect `/campaigns/:campaignId/opportunities` -> `/show-sells`).
   * **`/show-sells` (and `/show-sells/past` via `"Include past Show & Sells"` switch):** Aggregates Show & Sell events across **all** accessible Scout profiles (`OWNER`, `WRITE`, and `READ` shares) linked to any Unit Campaign. Default `/show-sells` shows non-`CANCELLED` `SCHEDULED`/`ACTIVE` events; `/show-sells/past` includes `ENDED`, `FINALIZED`, and `REOPENED` events.
   * Each event card displays Location, Unit & Unit Campaign name, collapsed `unitTimezone` window, friendly status chip, **slot availability summary** (`"4 slots open"` or `"Full"`), and **Scout signup chips** (`"Avery · 2 shifts"`, `"Blake · 1 shift"`).
   * **`/show-sells/:showAndSellId` (Drill-In Event Slots Page):** Displays event details (location, address, timezone window) and each slot card (`9:00 AM – 10:30 AM · 1 of 2 open`):
     * Lists every signed-up accessible Scout on that slot (`Avery`, `"Confirmed: 75 min"` chip when `actualMinutes > 0`, `<kw-ics-button>` `Download .ics` available to **`OWNER`, `WRITE`, and `READ` shares**, and inline HTMX `Cancel` button when caller has `OWNER`/`WRITE` and self-service window is open).
     * For unsigned eligible `OWNER`/`WRITE` Scouts (active membership in that event's Unit Campaign, self-service window open, `activeCount < capacity`), renders a compact inline signup control right on the slot row (one-click `"Sign Up {ScoutName}"` button if 1 eligible Scout, or `<select name="profileId">` + `"Sign Up"` button if `>= 2` eligible Scouts), swapping the updated event slots container in-place.
2. **Coherent Self-Service Window (`_require_self_service_window`) & `.ics` Enrichment:**
   * Non-admin `OWNER`/`WRITE` self-service signup **and** cancel are permitted whenever `effectiveStatus in {"SCHEDULED", "ACTIVE"}` **AND `slot.startAt > now`** (plus cancelling an orphaned signup whose slot was deleted); `READ` shares receive `403 FORBIDDEN` on write mutations only, never on read or client `.ics` export.
   * Update `frontend/src/lib/buildSignupIcs.ts` to include `METHOD:PUBLISH`, `DESCRIPTION` (`Unit: <unitDisplayName>\nCampaign: <campaignName>[\nSlot: <slotWindowOrLabel>]`), and slugified `show-and-sell-<location-slug>-YYYY-MM-DD.ics` filenames.

### 6.2 Cross-Partition Historical Credit & Orphan Custody Recovery (`rest_datasets.py`)
* Update `get_scout_campaign_dataset` (`src/handlers/rest_datasets.py`) to query `profileId-sk-index` on `unit_campaign_ledger` across **all** partitions (`lambda_dataset_execution` already holds `Query` on `unit_campaign_ledger/index/*`) and merge historical `CREDIT_SUMMARY#` and non-zero `CUSTODY#` items for `(profileId, campaignId)` even if the Scout was later removed or unlinked from the Unit Campaign.
* Also expose a strictly PII-free Scout report orders endpoint (or projection on `/api/v1/datasets/scout-campaigns/{campaignId}/dataset`) returning `{ orderId, orderDate, totalAmountCents, lineItems }` with zero customer name/phone/email/address for `/campaign-reports/scout/...`.

### 6.3 Global `/campaign-reports` Hub, Quiet Empty States & Full `<kw-report-viewer>` Parity
1. **Global `/campaign-reports` Dual-Mode Hub (`src/templates/datasets/campaign_reports.html` + `ui_datasets.py`):**
   * Top-level mode tabs (`aria-label="Report Mode Tabs"`): **`Unit Reports`** (`data-testid="report-mode-tab-unit"`, `/campaign-reports/unit/...`) and **`My Scout Report`** (`data-testid="report-mode-tab-scout"`, `/campaign-reports/scout/...`).
   * **Smart Default on `/campaign-reports`:** If caller administers `>= 1` Unit, resolve to `/campaign-reports/unit/{firstUnitUuid}/{firstUcUuid}` (or `/campaign-reports/unit/{firstUnitUuid}` if 0 unit campaigns); if caller administers `0` Units, resolve directly to `/campaign-reports/scout/{firstProfileUuid}/{firstCampaignUuid}` (or `/campaign-reports/scout`) so non-admin parents land directly on their Scout's report.
   * Selector dropdowns (`Unit` + `Unit Campaign` in Unit mode; `Seller Profile` [owned + `READ`/`WRITE` shared] + `Campaign` in Scout mode) navigate cleanly to the corresponding slash route.
2. **Quiet Empty States (No Missing-Data Alert Banners):**
   * Across `/campaign-reports` (`Unit Reports` and `My Scout Report`) and `<kw-report-viewer>`, keep all report section headings visible and **never render blue `kw-callout--info` / `role="alert"` banners for empty tables or unjoined campaigns**; render quiet muted `<p class="kw-report-empty-note">` captions (`#595959`, WCAG AAA `>= 7:1` on `#ffffff`) beneath the section heading instead.
3. **Full Report Builder & Export Parity (`frontend/src/lib/reportBuilders.ts`, `frontend/src/islands/report-island.ts`):**
   * **Report Header:** `${campaignName} ${campaignYear}`, `Generated at: <unitTimezone timestamp>` (`data-testid="report-generated-at"` / `scout-report-generated-at`), and **`Refresh`** button preserving the active sub-tab.
   * **Unit Report Tab 1 — `Show & Sell` (`data-testid="unit-report-tab-show-sell"`):** Summary chips (`Total Pool`, `Total Sales`, `Confirmed Minutes`); 9 screen columns (`Location`, `Status` [`effectiveStatus`], `Sales`, `Pool`, `Expected Cash`, `Actual Cash`, `Discrepancy`, `Confirmed Min`, `Payment Methods` breakdown); 13-col CSV (`data-testid="download-show-sell-csv"`); 2-sheet XLSX (`Show & Sell Summary` + `Event Totals`, `data-testid="download-show-sell-xlsx"`).
   * **Unit Report Tab 2 — `Seller Report` (`data-testid="unit-report-tab-seller"`):** Summary chips (`Individual Sales`, `Show & Sell Approved`, `Grand Total`); **2 tables**: `Seller summaries` (`Seller`, `Orders`, `Qty`, `Individual Sales`, `Show & Sell Approved`, `Combined Total`; CSV adds `Campaign` & `Product Quantities`) **+** `Order details` (`Order Date`, `Seller`, `Product`, `Qty`, `Fulfilled`, `Unit Price`, `Subtotal`) + `Download Order Details CSV` (`data-testid="download-order-details-csv"`) + 3-sheet XLSX (`Seller Summary`, `Order Details`, `Seller Totals`).
   * **Unit Report Tab 3 — `Inventory & Council Needs` (`data-testid="unit-report-tab-inventory"`):** `Primary Basis` chip (`data-testid="council-need-basis-chip"`); **2 tables**: 13-col `Product inventory and council needs` (including `Total Unit-Owned` and `Uncovered We Owe`, matching server `compute_inventory_position`, 18-col CSV) **+** `Scout custody` (`Scout`, `Campaign`, `Product`, `In Custody`) + 2-sheet XLSX (`Inventory & Council`, `Scout Custody`).
   * **Unit Report Tab 4 — Opt-In `We Owe` (`data-testid="unit-report-tab-we-owe"`):** Shown **only** when `weOweObligations.length > 0 || events.some(e => e.weOweEnabled)`; includes `We Owe Status` filter (`All` / `Open` / `Closed`) recomputing 5 summary chips (`Open`, `Closed`, `Total Remaining`, `Total Uncovered`, `Total Value`), 10 PII-minimized display columns (**omit buyer `Phone` & `Email`**; CSV/XLSX adds `We-Owe` ID & `Close Reason`), and 2-sheet XLSX (`We-Owe Obligations`, `We-Owe Totals`).
   * **Scout Report Mode (`data-mode="scout-report"` on `/campaign-reports/scout/...`):** Summary chips (`Individual Sales`, `Approved Show & Sell Credits`, `Combined Total`), quiet muted note when unjoined, **Individual Sales Summary**, **Approved Show & Sell Credits** (unit-timezone dates), **Pending Show & Sell Hours** (`actualMinutes > 0` on non-finalized/non-cancelled events), **Scout Custody** (including recovered orphan custody), **My Show & Sell Shifts** (formatted `Slot` window in unit timezone + per-row `Download .ics` button for `OWNER`/`WRITE`/`READ`), plus `Download CSV` (`data-testid="download-scout-csv"`) and **5-sheet `Download XLSX`** (`data-testid="download-scout-xlsx"`). *(Leave `/scouts/:profileId/campaigns/:campaignId/reports` untouched for customer door-to-door order exports so Phase 0 `scouts-reports` visual parity remains 100% locked.)*

---

## 7. Four-Phase Execution Sequence & Mandatory Arbiter Gates

Execute in four sequential phases on `feat/htmx-apigw-floci` (parallel worker worktrees encouraged within each phase; fast-forward integrate locally; **never push unasked**; pause for Arbiter sign-off at the end of each phase):

1. **Phase 7 — Clean Slash URLs, Shell Navigation, 4-Tab Unit Detail, One-Click Unit Join (`latestCampaignId` + IAM) & 3-Mode `/accept-invite`:**
   * Deliver §2 (`url_id` / `stripIdPrefix`, slash routes, legacy `replaceState` redirects, sidebar + `mui_icons.json` + `diff_manifest.json` rules) and §3 (`/units` `"Redeem Unit Invite"`, Create Unit timezone/state updates, 4-tab `/units/:unitId/:tab`, admin self-revoke + `Copy Link`, inactive QR signing, `Join Invite` scannable QR `<dialog>`, `assert_no_active_unit_campaign_signups` removal guard, One-Click `/join[/:code]` with deterministic campaign reuse/provisioning + `profiles.latestCampaignId` transaction write + IAM/role-scope test, and 3-mode `/accept-invite/:mode[/:code]`).
2. **Phase 8 — 7-Tab Unit Campaign Shell, Compact Stock Table + Action Modals, Allocation Guards, Custody Batch Return, Order Fulfillment & Filtered 4-Bucket Movements:**
   * Deliver §4 (7-tab `campaign_shell.html` with conditional `We Owe` & `Open Reports`, compact/14-col Stock table with sticky `Product` + `"Show all columns"` switch + 3 modal `<dialog>`s + signed-delta Council On-Order, `unassigned_kernel_qty` guard across Custody/Fulfillment/We Owe Reserve, grouped `Scout Custody` tab + Issue modal + atomic 29-product batch return, `Order Fulfillment` redaction fix + `KERNEL_STOCK`/`COUNCIL_DIRECT` modal Fulfill + required-reason Reverse modal, `OrderEditorPage` default-on custody toggle + fulfilled-line locks + QR preview `<dialog>`, `Scout Credits` tab, and `Movement History` tab with 4-bucket deltas + Product/Type HTMX filters).
3. **Phase 9 — Show & Sell Single-Day Lifecycle, Rescheduling, Unlocked Cancel, Bulk Slot Generator, Work Tab, POS/We Owe, Printable Sheets Modal & Finalization Parity:**
   * Deliver §5 (single-day date + time-only event creation with `0` initial slots/products, friendly event cards, strict `zoneTime` DST handling, atomic event rescheduling, unlocked event cancellation with optional reason & financial guards, route tenancy check, unlocked time-only slot management without redundant `Label` input, atomic `"Generate Slots"` bulk-creation `<dialog>` & endpoint, dedicated batch `Work Confirmation` tab, full-catalog target-`remainingQty` `Allocations` with `MOV#` rows & persistent warnings/help disclosure, Sales Desk `immediateQty <= remainingAllocation` cap + required Correction/Void reasons + Buyer/`Rev N` display, We Owe status filter & history, 2-tab `Printable Sheets` `<dialog>` with recorded sales + built-in methods + `unitTimezone` timestamp, and `ENDED`/`REOPENED`-only Finalization with required Return Variance Reasons, later-event-only auto-reduction, and full Approved Snapshot + History).
4. **Phase 10 — Multi-Kid Parent `/show-sells` Hub, Global `/campaign-reports` Hub, Historical Recovery & Geometry/Actionability E2E Proof:**
   * Deliver §6 (`/show-sells`, `/show-sells/past`, `/show-sells/:showAndSellId` multi-kid slot signup/cancel/ICS, removal of `campaigns/shell.html` header button + `/campaigns/:id/opportunities` redirect, `_require_self_service_window` on `ACTIVE` future slots, cross-partition `profileId-sk-index` credit/custody recovery, global `/campaign-reports/...` dual-mode hub with quiet muted empty states, complete Unit & 5-sheet Scout report builders/exports) **plus** Playwright UI geometry & actionability proof (`ui_geometry.py` non-overlap + centre-point hit-test assertions at desktop `1440x900` and mobile `390x844`, clean-URL prefix/query-string assertions across every flow, and updated `SS-SM-01..11` E2E suites).

### 7.1 Mandatory Verification Gates (Every Phase Checkpoint)

1. Python lint, format, types, complexity & **100.00% line + branch unit coverage** (`ruff check`, `ruff format --check`, `mypy src/`, `xenon`, `pytest tests/unit --cov=src --cov-fail-under=100`, including `test_rest_security_closure.py`, all `test_*_role_scope.py` HCL guards, and `test_browser_only_reporting.py`).
2. Frontend lint (`0` complexity disables), typecheck, **100% island/builder coverage**, root guards (`npm run test:guards`), and full-repo `cspell` (`0` issues).
3. OpenTofu `fmt -check`, `validate`, `tflint` across all 6 directories, and Podman KICS (`0` Critical/High/Medium).
4. **456-job Phase 0 Visual Parity Gate (`node scripts/run_floci_visual_parity.mjs`):** `456 / 456` passed (`tolerancePx: 0.5`, `axeRegressions: 0`, `git diff 3f6c7de2..HEAD -- tests/visual/baselines` = `0` lines).
5. **Live Floci HTTP Security & Concurrency Suite (`tests/live_api/`):** 100% route-manifest `@security_contract` closure + concurrency races green against local Floci (`http://localhost:4566`).
6. **Playwright Chromium E2E & WCAG 2.1 AAA + Geometry/Clean-URL Suite (`tests/e2e/`):** All smoke, `SS-SM-01..11`, geometry/actionability, Axe AAA (`color-contrast-enhanced`), and clean-URL (zero `#`/`%23`, zero `?tab=`/`?mode=`/`?code=`) assertions green against local Floci.
