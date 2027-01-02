# KernelWorx Frontend Happy-Path Proof Matrix
<!-- cspell:ignore junitxml uncollided refinalizes -->

**Status:** Audit complete; executable proof suite final and pinned by an expanded never-skip strict gate. Seven of the eight reported defects are fixed on the integrated stack (`80a03669`, `9671278f`, `592803ad`, `cf77fd55`), the FLOW-SS-12/13 surfaces were measured geometry-clean on a real-browser baseline (`cf77fd55`), and the Show & Sell cancellation defect (FLOW-SS-14) is fixed in the cancellation remediation lane (this tree). The remaining verification step is the first integrated **strict** proof run (`make test-e2e-proof` / the CI ephemeral E2E job).
**Scope:** Every authenticated/public route and every user-facing happy-path use case in the frontend, mapped to concrete automated tests, browser-level assertions, and evidence artifacts.
**Source of truth:** [`tests/e2e/proof_registry.py`](../tests/e2e/proof_registry.py) — this document's tables (Appendices A and B) are generated from the registry and the shipped router, never hand-maintained against them.

---

## 1. Why this document exists

Prior "the frontend works" claims rested on the 155-test smoke suite. Screenshots
and user reports then exposed defects that suite provably could not see: overlapping
inventory actions, overlapping Show & Sell datetime labels, no *Add Slot* on an
ACTIVE event, an impossible unit join without an existing campaign, no Unit
Campaign option on Accept Invite, broken Write/Generate Invite controls, a
missing unit-join QR, and a Show & Sell event that could not be cancelled once
it had started. Every one of them passed `is_visible()` / `inner_text()`
assertions while failing a human.

This audit therefore separates three claims that had been conflated:

1. **reachability/rendering** — the route renders for its auth class;
2. **business outcome** — the flow's data writes, reads, and state transitions
   are correct (the existing suite's strength);
3. **actionability/geometry** — the control a human must operate is visible,
   enabled, unobscured, and does not collide with its neighbors (the missing
   layer, now covered by `tests/e2e/test_proof_*.py`).

No item below is claimed "working" without one of those three labels backed by
an executable test and a named evidence artifact.

## 2. Classification & evidence conventions

### 2.1 Flow status vocabulary

| Status | Meaning |
|---|---|
| `proven` | An existing automated test asserts the flow's business outcome in a real browser. Depth (deep vs render-level) is recorded per flow in the registry notes and §7. |
| `new` | A test added by this audit lane (`tests/e2e/test_proof_*.py`). Executable now; its live red/green verdict is produced by the first integrated strict run (§9). |
| `optional` | Runs when its opt-in gate is open; its skip is recorded but never gated. FLOW-AUTH-09 (native signup, behind `RUN_NATIVE_SIGNUP` — it creates a real account) is the only one; the honest split of the old AUTH-04 keeps render+link gating in AUTH-04. |
| `blocked` | Cannot be proven end-to-end with the current harness; the reason is recorded in the registry notes and §9. |

### 2.2 Evidence artifacts (per run)

`scripts/run_frontend_proof.sh` (aka `make test-e2e-proof`) emits, under
`test-results/proof/` (override with `E2E_PROOF_OUT`):

| Artifact | Contents |
|---|---|
| `junit.xml` | Machine-readable per-test result (`--junitxml`). |
| `summary.md` / `summary.json` | **Per-flow PASS/FAIL/SKIP/NO-RUN table**, mapped through the registry by `scripts/emit_frontend_proof_summary.py`; unmatched testcases are listed as matrix gaps, never silently dropped. |
| `test-results/` | pytest-playwright artifacts: **screenshot for every test** (`--screenshot=on` — passing flows leave visual proof too), trace retained on failure, `--output` pinned here. **Video is off by default** (VP8 encoding on every passing test costs minutes per run): `E2E_PROOF_VIDEO=1` opts in to retain-on-failure. |
| `artifacts/` | Named per-flow full-page captures from `tests/e2e/utils/proof_evidence.py` (`FLOW-ID__label.png`) plus an append-only `evidence.jsonl` manifest (`flow`, `label`, `path`, `url`, `captured_at`, `url_redacted`). Captures **settle first** (pending spinners + MUI dialog opacity + two animation frames, capped), modals capture the viewport rather than a full page, and the fixed DevFooter is hidden for full-page shots so it cannot mask content. Manifest URLs are secret-redacted (bearer/token query params, `/o/`+`/r/` share/receipt path tokens, high-entropy segments). |
| `pytest.log` | Full run log. |

Every run starts from a **clean artifact root**: the previous run's `junit.xml`,
`summary.*`, `pytest.log`, `artifacts/`, and `test-results/` are removed first,
so evidence from an earlier run can never be mistaken for this run's.

### 2.3 Reproducible commands

```bash
# Full proof run (smoke-marked suite, evidence on):
make test-e2e-proof
# or with an explicit selection:
FRONTEND_PROOF_SELECT="-m smoke" bash scripts/run_frontend_proof.sh

# Proof-lane files only (fast gap verification once fixes land):
FRONTEND_PROOF_SELECT="tests/e2e/test_proof_route_reachability.py \
  tests/e2e/test_proof_controls_actionable.py \
  tests/e2e/test_proof_layout_no_overlap.py" bash scripts/run_frontend_proof.sh

# Keep failure videos (off by default — VP8 encoding costs minutes per run):
E2E_PROOF_VIDEO=1 make test-e2e-proof

# Registry/router drift guard (offline, CI unit job):
uv run pytest tests/unit/test_frontend_proof_registry.py -q
```

A **full** run enforces `--strict` (exit 2 on any FAIL/NO-RUN flow, any
Unmapped testcase, or any skipped testcase in a `NEVER_SKIP_FLOWS` flow — a
partial skip counts, see §5/§2.1): either the default selection or the
default spelled out explicitly (`FRONTEND_PROOF_SELECT="-m smoke"` — the
smoke-marked suite IS the matrix, so it stays strict). Any other explicit
selection — a file path, a `-k`/`-m` narrowing — is a **narrowed** run and
automatically passes `--no-strict` to the summarizer: flows outside the
selection are NO-RUN by construction, and the global gate would drown real
signal — the summary is still emitted for reference. A file-path selection
runs exactly the named files: the suite root is NOT prepended to it, so a
file-path selection can never silently union with the whole suite.

Prerequisites are unchanged from `tests/e2e/README.md` (`.env` with
`E2E_BASE_URL` + `TEST_*` credentials, provisioned test users, AWS credentials
for cleanup). The CI equivalent runs inside
`.github/workflows/ephemeral-test.yml`'s E2E job (smoke-marked); the new
`test_proof_*` files are smoke-marked and therefore included automatically.

### 2.4 New test infrastructure (this lane)

| File | Role |
|---|---|
| `tests/e2e/utils/ui_geometry.py` | Page-agnostic geometry assertions: `expect_no_overlap`, `expect_no_pairwise_overlap` (bounding-box interpenetration, tolerance 1px, failure messages embed both boxes), `expect_actionable` (visible + enabled + in-viewport + **centre-point hit-test** — the topmost element at the control's centre must be the control or its descendant, i.e. nothing overlaps or obscures it), `expect_no_horizontal_overflow`. |
| `tests/e2e/utils/proof_evidence.py` | Named per-flow screenshot capture + `evidence.jsonl` manifest (`E2E_PROOF_ARTIFACTS` root). Captures settle first (spinners + MUI dialog opacity + two RAFs, capped), modals capture the viewport, the fixed DevFooter is hidden for full-page shots and restored in a `finally`; manifest URLs are secret-redacted. Capture failures are logged, never raised — evidence must not mask assertions. |
| `tests/e2e/utils/proof_seed.py` | Deterministic seeding for the proof world (catalog → unit → unit campaign → opening receipt → **ACTIVE** Show & Sell event). The ACTIVE event exploits the product rule that neither client nor server validation requires a future start (`validate_event_window` only requires `start < end`), with the window opening 5 minutes in the past so server clock skew cannot demote it to SCHEDULED. |
| `tests/e2e/proof_registry.py` | The flow/route inventory (machine-readable twin of this doc). |
| `tests/e2e/test_proof_route_reachability.py` | 22 tests: every route renders for its auth class — signature element, no ErrorBoundary/RouteErrorBoundary fallback, no silent `/login` bounce, catch-all redirect — each with an always-on evidence screenshot. |
| `tests/e2e/test_proof_controls_actionable.py` | 10 tests: actionability proof for the reported control defects (inventory actions, Add Slot on ACTIVE, Accept Invite modes, Write/Generate Invite, unit-join QR, join-without-campaign), desktop + mobile where the defect class demands it. |
| `tests/e2e/test_proof_layout_no_overlap.py` | 9 tests: bounding-box non-overlap for the reported label/action collisions (inventory row actions, event-card datetime line vs chips/actions, event-header window subtitle vs chip/actions), desktop + mobile, plus long-text stress pairs for the event card and header (94-char location + all-day single-day window). |
| `tests/unit/test_frontend_proof_registry.py` | Offline drift guards: the registry's route inventory must match the `path="..."` declarations parsed out of `AuthedRoutes.tsx`, `App.tsx`, and `CampaignLayout.tsx` **in both directions**, plus registry-internal consistency (unique ids, valid statuses incl. `optional`, `new` ⇒ `test_proof_*` backing **or the six parent-authorized remediation smoke files — self-validating against staleness**, every flow mapped, every mapped node resolving under **exact matcher semantics** — no prefix absorption, every `Route.covered_by` token a real flow id and agreeing with `Flow.routes` in **both directions**, every real route except the catch-all claimed by a **non-reachability** flow, every mapped test smoke-marked) and **reverse closure: every `@pytest.mark.smoke` e2e test must be claimed by ≥1 flow**, so no smoke test can escape the matrix. Also asserts **Appendix A of this doc matches the registry row-for-row** (generated-appendix drift). |
| `scripts/run_frontend_proof.sh` + `scripts/emit_frontend_proof_summary.py` | The repeatable evidence command and the JUnit→per-flow summarizer. `--strict` (full runs) exits 2 on any FAIL/NO-RUN flow, any Unmapped testcase, **or any skipped testcase in a `NEVER_SKIP_FLOWS` flow — tally-based, so a partial skip (one pass + one skip, which aggregates PASS) also fails**; `--no-strict` (narrowed runs) skips the gate; a malformed registry mapping exits 1 before any flow is evaluated. |
| `Makefile` | `test-e2e-proof` target. |

## 3. Route inventory (48 routes)

Every route declared by the shipped router. The drift guard (§2.4) fails if a
route ships without a row here or a row outlives its route.

| Route | Auth | Proven by |
|---|---|---|
| `/` | public | FLOW-PUBLIC-01, reachability |
| `/login` | public | FLOW-AUTH-01/02/03, reachability |
| `/signup` | public | FLOW-AUTH-04 (render + confirmation link), FLOW-AUTH-09 (native signup submission, optional), reachability |
| `/forgot-password` | public | FLOW-AUTH-05 (code-request proof); reset completion **blocked** (§9-B3) |
| `/privacy` | public | FLOW-PUBLIC-02, reachability |
| `/story` | public | FLOW-PUBLIC-03, reachability |
| `/o/:campaignId/:token` | api-key token | FLOW-PUBLIC-ORDERS (21 live tests navigate it), reachability n/a |
| `/r/:campaignId/:orderSuffix/:receiptToken` | api-key token | FLOW-PUBLIC-ORDERS (receipt reopen/confirm tests) |
| `/home` | cognito | FLOW-HOME, reachability |
| `/scouts` | cognito | FLOW-PROFILES-01, reachability |
| `/scouts/:profileId/campaigns` | cognito | FLOW-CAMPAIGNS-01, reachability |
| `/scouts/:profileId/manage` | cognito | FLOW-SHARE-01, FLOW-SHARE-03, FLOW-INVITE-UI, FLOW-PROFILES-03/05 |
| `/scouts/:profileId/campaigns/:campaignId/*` | cognito | FLOW-CAMPAIGNS-03, FLOW-CAMPAIGN-TABS |
| `/settings` | cognito | FLOW-SETTINGS, reachability |
| `/account/settings` | cognito | FLOW-USER-SETTINGS, FLOW-AUTH-06 (password change), reachability |
| `/catalogs` | cognito | FLOW-CATALOGS-01, reachability |
| `/catalogs/:catalogId/preview` | cognito | FLOW-CATALOGS-09, reachability |
| `/campaign-reports` | cognito | FLOW-REPORTS (legacy bookmark redirect → `/units/:unitId/reports/:unitCampaignId`, or `/units`/`/scouts` from query-string spellings) |
| `/campaign-reports/scout` | cognito | FLOW-REPORTS (legacy redirect → `/scouts`) |
| `/campaign-reports/:mode` | cognito | FLOW-REPORTS (legacy redirect → `/units`) |
| `/campaign-reports/unit/:unitId/:unitCampaignId` | cognito | FLOW-REPORTS (legacy redirect → `/units/:unitId/reports/:unitCampaignId`) |
| `/payment-methods` | cognito | FLOW-PAYMENTS, reachability |
| `/units` | cognito | FLOW-UNITS-01, reachability |
| `/units/:unitId` | cognito | FLOW-UNITS-02/03/04/08/09/12/15, FLOW-INVENTORY-01, FLOW-PROOF-SEED, FLOW-SS-01, FLOW-UNIT-PAYMENTS (seeded) |
| `/units/:unitId/:tab` | cognito | FLOW-INVENTORY-01, FLOW-PROOF-SEED, FLOW-SS-01, FLOW-UNIT-PAYMENTS, FLOW-UNITS-03, FLOW-UNITS-04, FLOW-UNITS-09, FLOW-UNITS-12, FLOW-UNITS-15 (the tab-switching unit flows, seeded steps included) |
| `/units/:unitId/reports/:unitCampaignId` | cognito | FLOW-REPORTS, FLOW-SS-10 (the unit-scoped Reports tab — the retired CampaignReportsPage's unit mode; bare campaign UUID segment) |
| `/units/:unitId/campaigns/:unitCampaignId` | cognito | FLOW-CONTROLS, FLOW-OVERLAP, FLOW-PROOF-SEED, FLOW-INVENTORY-04..12, FLOW-SS-10, FLOW-SS-12, FLOW-SS-14, FLOW-UNIT-STOCK (seeded) |
| `/units/:unitId/campaigns/:unitCampaignId/:tab` | cognito | FLOW-CONTROLS, FLOW-INVENTORY-04..08, FLOW-INVENTORY-10..12, FLOW-OVERLAP, FLOW-PROOF-SEED, FLOW-SS-10, FLOW-SS-12, FLOW-SS-14, FLOW-UNIT-STOCK (the tab-switching unit-campaign flows, seeded steps included; FLOW-INVENTORY-09 operates on the unit Settings tab only) |
| `/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId` | cognito | FLOW-SS-03/04/05/06/07/08/09, FLOW-SS-11, FLOW-SS-13, FLOW-SS-14 |
| `/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab` | cognito | FLOW-SS-04, FLOW-SS-05, FLOW-SS-06, FLOW-SS-07, FLOW-SS-08, FLOW-SS-09, FLOW-SS-11, FLOW-SS-14 (the tab-switching event flows) |
| `/show-sells` | cognito | FLOW-PROOF-ROUTES, FLOW-SS-04 (parent hub — the retired `/campaigns/:campaignId/opportunities` route's successor) |
| `/show-sells/:showAndSellId` | cognito | FLOW-SS-04 |
| `/show-sells/:showAndSellId/booth-sheet` | cognito | FLOW-SS-04 (booth-sheet deep link — the calendar-invite landing route with the landscape PDF auto-download) |
| `/join` | cognito | FLOW-UNITS-13, FLOW-UNITS-14, reachability |
| `/join/:code` | cognito | FLOW-INVENTORY-03, FLOW-SS-02, FLOW-UNITS-13, FLOW-UNITS-14 |
| `/accept-invite` | cognito | FLOW-SHARE-01, FLOW-UNITS-05/06/07, FLOW-UNITS-16, reachability |
| `/accept-invite/:mode` | cognito | FLOW-UNITS-05, FLOW-UNITS-16 |
| `/accept-invite/:mode/:code` | cognito | FLOW-UNITS-05, FLOW-UNITS-16 |
| `/create-campaign` | cognito | FLOW-CAMPAIGNS-02, reachability |
| `/admin` | cognito+admin | FLOW-ADMIN, reachability |
| `/admin/user-data/:accountId` | cognito+admin | FLOW-ADMIN-05, reachability |
| nested `…/orders`, `…/orders/new`, `…/orders/:orderId/edit`, `…/summary`, `…/reports`, `…/settings` | cognito | FLOW-ORDERS-*, FLOW-CAMPAIGN-TABS |
| `*` (catch-all → `/`) | public | reachability (`test_proof_unknown_route_redirects_home`) |

Note on `/o/…` and `/r/…`: the reachability file deliberately does **not**
re-seed the public-order world (a `public_orders_setup` session fixture would
duplicate work the 21 existing deep tests already fund). Those routes are
proven by navigating them live inside `test_smoke_public_orders.py`; the
registry marks them `FLOW-PUBLIC-ORDERS` only.

A `reachability` token in the table above means
`test_proof_route_reachability.py` visits the route — it visits exactly the
22 routes `REACHABILITY_PROOF_ROUTES` lists (`tests/e2e/proof_registry.py`),
and the registry gives `FLOW-PROOF-ROUTES` no other claim. The manage page,
the wildcard campaign parent, the seeded unit/unit-campaign surfaces, the
show-sell detail routes (the event detail view and its booth-sheet deep
link), the legacy `/campaign-reports*` redirect family (they render no page
of their own — they redirect into `/units` and `/scouts`), and every
tab-segment/param variant (the `:tab`,
`:mode`, and `:code` routes — legacy query-string spellings redirect into
them) therefore carry business-depth claimants only (no `reachability`
token) — exactly the claimants the registry's `covered_by` data lists for
them.

## 4. GraphQL operation inventory (118 root operations)

Generated from `tofu/application/schema/schema.graphql` (42 Query + 76
Mutation root fields):

* **Security/API coverage: 118/118.** Every root operation maps to a security
  contract in `tests/unit/security_fidelity_manifest.py`, enforced offline by
  `test_security_contract_closure.py` + `test_security_fidelity_proof.py`
  (16 tests, passing) and at runtime by `tests/live_api/` (10 suite files,
  run in CI with `LIVE_API_REQUIRED=1`).
* **Frontend reference: 117/118.** Appendix B lists each operation's frontend
  callers. The single unreferenced operation is the `shareProfileDirect`
  mutation — a server-only surface with no browser happy path; it is proven at
  API level only (see §9-B5). This is an inventory fact, not a gap to paper
  over with a UI test for a UI that does not exist.
* **Browser coverage** is tracked per *flow* (Appendix A), because e2e tests
  drive the UI and the UI issues the operations — a per-operation e2e grep
  would misreport coverage (page objects issue operations whose names appear
  only in `js-resolvers/` and `src/handlers/`).

## 5. Happy-path flow matrix

105 flows across 19 domains (auth 9, profiles 5, sharing 6, campaigns 8,
orders 6, catalogs 9, payments 1, units 16, inventory 15, unit-payments 1,
show-sell 13, reports 2, public 4, public-orders 1, admin 3, settings 2, home
1, navigation 1, proof 2). **90 proven · 14 new · 1 optional · 0 blocked.**
The full generated table is Appendix A; the registry is authoritative (and a
unit guard asserts this doc's Appendix A matches it row-for-row).

The strict gate's never-skip set is the defect-proof contract: FLOW-CONTROLS,
FLOW-OVERLAP, FLOW-INVITE-UI, FLOW-SS-11/12/13/14, FLOW-UNITS-14/15/16 (the
reported defects), FLOW-PROOF-ROUTES (reachability), FLOW-PROOF-SEED (the
controls/overlap lanes' world seeding — a skipped seed empties every flow
built on it), FLOW-AUTH-04 (signup render+link — its gated
native-submission sibling's default skip once hid inside this row's
partial-skip PASS), FLOW-AUTH-05/06 (#117 placeholder replacements), and
FLOW-ADMIN-06 (the SKIP-passes-proof incident). A skip anywhere in those
flows — even a partial one (one pass + one skip, which aggregates PASS) —
fails a full strict run.

## 6. Defect-gap proof (the eight reported defects)

Each reported defect now has an executable, gap-specific assertion. The
fix lanes have landed on the integrated stack (`80a03669`, `9671278f`,
`592803ad`, `cf77fd55` — all ancestors of this tree) and the cancellation
remediation (FLOW-SS-14) lands with this lane's commit, so **every row's
expected verdict is GREEN once deployed**: a red is now a regression, and the
test (not the fix) is what to re-inspect first.

| # | Reported defect | Product area | Proof flow(s) | New test(s) | Expected verdict (integrated stack) |
|---|---|---|---|---|---|
| 1 | Overlapping inventory actions | `InventoryPositionsSection` row actions | FLOW-OVERLAP, FLOW-CONTROLS | `test_proof_inventory_row_actions_no_overlap_{desktop,mobile}`, `test_proof_inventory_actions_actionable_{desktop,mobile}` | **GREEN** — fixed in 80a03669; the remediation smoke adds geometric non-overlap evidence at wide+narrow viewports |
| 2 | Overlapping Show & Sell datetime labels | `ShowAndSellsSection` card + `ShowAndSellDetailPage` header | FLOW-SS-12, FLOW-SS-13 | `test_proof_event_card_datetime_no_overlap_{desktop,mobile}`, `test_proof_event_header_window_no_overlap_{desktop,mobile}`, long-text stress pairs `test_proof_event_{card,header}_long_text_never_overlap` | **GREEN** — the create-dialog labels were fixed in 80a03669 (`InputLabelProps shrink`, corroborated by `test_create_show_and_sell_date_labels_do_not_intersect`); the event-card and header surfaces were **measured geometry-clean on a real-browser baseline** (cf77fd55, 1280×720 + 390×844) and now carry standing regression coverage — this lane's geometry pairs + long-text stress pairs, plus the remediation smoke's long-text tests |
| 3 | No *Add Slot* on ACTIVE event | `EventSlotsAndSignupsSection` `isScheduled` gate | FLOW-SS-11 | `test_proof_add_slot_actionable_on_active_event` (seeds a provably ACTIVE event; asserts button actionable **and** its dialog's time-only Start/End/Capacity fields actionable, and the retired Label field absent — slot identity is the start–end window text) | **GREEN** — §4.3 gating fixed in 80a03669 (backend `require_not_locked` + UI); the remediation smoke adds the full ACTIVE lifecycle plus the CANCELLED/FINALIZED lock matrix |
| 4 | Impossible unit join without existing campaign | `JoinUnitCampaignPage` selection gate | FLOW-UNITS-14 | `test_proof_join_unit_campaign_without_seller_campaign` (zero-campaign profile → lookup → no campaign picker / no create-campaign prompt on the page → profile pick → single *Join Campaign* action → success alert naming the unit campaign → membership on the unit) | **GREEN** — product correction: the seller campaign is no longer a client decision; `joinUnitCampaign` provisions or selects the profile's seller campaign server-side (deterministic, idempotent, inside the membership transaction); the lane-2 smoke adds the functional counterpart |
| 5 | No Unit Campaign option on Accept Invite | `AcceptInvitePage` toggle group | FLOW-UNITS-16 | `test_proof_accept_invite_modes_actionable_{desktop,mobile}` (all three toggles actionable; unit-mode form usable; unit-campaign mode renders the shared join workflow — Join Code + Look Up actionable) | **GREEN** — fixed in integrated parent 9671278f (`/accept-invite/unit-campaign` path mode); the lane-2 smoke completes a real join through the page |
| 6 | Broken Write/Generate Invite controls | `ScoutManagementPage` permission checkboxes + disabled-state logic | FLOW-INVITE-UI | `test_proof_share_invite_controls_actionable_{desktop,mobile}` (Read checked by default, Write toggles checked, Generate actionable → click → `New Invite Code:` alert) | **GREEN** — 592803ad's Real-Chromium repro proved the toggle logic was never broken (the screenshot state was an unexplained empty-selection state); its fix adds inline error visibility, which this test does not depend on |
| 7 | Missing unit-join QR | `UnitCampaignsSection` join-code row (copy-text only today) | FLOW-UNITS-15 | `test_proof_unit_join_qr_present` (*Join Invite* action actionable → dialog carries an alt-identified QR as a PNG data URL, the visible join code, and the canonical `/join/:code` URL) | **GREEN** — fixed in integrated parent 9671278f (Join Invite dialog with QR); the lane-2 smoke adds the clipboard round-trip evidence |
| 8 | Can't cancel a Show & Sell (ACTIVE event offers no Cancel action; backend refuses post-start cancellation) | `ShowAndSellsSection` card gate (`isCancellable` SCHEDULED-only) + `validate_cancel_event` pre-start rule | FLOW-SS-14 | `test_smoke_show_sell_cancellation.py::test_active_event_cancels_through_the_ui` + `::test_cancelled_event_persists_and_locks` (seeds an event whose window already contains *now*; asserts the Cancel Event action exists on the ACTIVE card, cancels through the dialog, the card flips to Cancelled and loses both actions, the allocation releases, a full reload still reads Cancelled, the ledger row says CANCELLED with the recorded reason, and the event page's allocations/slots/sales/finalization surfaces lock) | **GREEN** — fixed in the cancellation remediation lane (this lane's commit): the contract widened to every unlocked status (SCHEDULED/ACTIVE/ENDED/REOPENED; FINALIZED reopens first, CANCELLED is terminal) across the domain rules, the cancel handler, the card gate, and the schema description; the cancellation smoke proves the ACTIVE path end to end against the deployed stack. The pre-start path stays covered by FLOW-SS-05 |

## 7. Shallow-test ledger (honest inventory)

Tests that assert page presence / key-element visibility only. They are
labelled so no future claim over-reads them; the new reachability +
actionability + geometry layers add browser evidence **on top**, and the deep
business assertions live in sibling flows as noted.

| Shallow test | Why it is shallow | Depth added by |
|---|---|---|
| `test_smoke_settings.py::test_settings_page_loads` | Renders `/settings` only | Reachability evidence; `/settings` has no write surface beyond FLOW-USER-SETTINGS |
| `test_smoke_home.py::test_home_page_loads` | Renders `/home` only | Quick-action navigation tests (deep) in same file; reachability |
| `test_smoke_admin.py::test_admin_page_loads`, `::test_admin_system_info_tab_loads` | Tab renders only | Users-search + managed-catalog CRUD tests (deep) in same file; reachability |
| `test_smoke_reports.py::test_campaign_reports_tab_loads` | Tab renders only | The campaign Reports tab (`/scouts/:profileId/campaigns/:campaignId/reports`) remains render-level proven; report **content** is proven deep by `test_smoke_browser_reports.py` (CSV/XLSX assertions) |
| `test_smoke_forgot_pwd.py::test_forgot_password_code_request_reaches_confirmation` | Request-half proof (new) | Code-sent confirmation state asserted in-browser; the placeholder it replaces was skipped render-only (#117). Reset COMPLETION stays blocked (§9-B3 — it needs an inbox the harness cannot read); the FLOW-AUTH-06 password change the old placeholder covered is now browser-proven by `test_smoke_pass_change.py` on a per-run throwaway user (§9-B3) |
| `test_smoke_catalogs.py::test_catalogs_page_loads`, `::test_managed_catalogs_tab_loads` | Renders only | CRUD/product tests (deep) in same file |
| `test_smoke_payment_methods.py::test_payment_methods_page_loads` | Renders only | add/delete/rename/QR tests (deep) in same file |
| `test_smoke_units_page_loads` (unit_onboarding) | Renders two header actions | Create/edit/invite/join tests (deep) in same file |
| `test_smoke_public_pages.py` (4 tests) | Render-level | That **is** the product contract for marketing pages; reachability adds evidence + no-bounce |
| `test_smoke_mobile.py` (7 tests) | Render-level by design | Full mobile order submission (deep) in same file; new mobile geometry/actionability variants in this lane |
| `test_smoke_campaign_tabs.py` (4 tests) | Tab renders only | Orders depth in FLOW-ORDERS, reports depth in FLOW-REPORTS |

## 8. Coverage totals

| Metric | Count |
|---|---|
| Routes inventoried / with a browser proof test | 48 / 48 |
| Flows in registry | 105 |
| — proven (existing deep/render browser tests) | 90 |
| — new (this lane's tests, incl. the parent-authorized FLOW-AUTH-05/06 placeholder replacements) | 14 |
| — optional (native signup, behind `RUN_NATIVE_SIGNUP`; skip recorded, never gated) | 1 |
| — blocked (reason recorded) | 0 — none at present; the #117 items are now proven (FLOW-AUTH-06) or scoped to the request half (FLOW-AUTH-05, §9-B3) |
| Flow→test mappings | 147 (unmapped testcases are flagged by the summarizer — and fail `--strict` — never dropped; the offline guard enforces the same rule via reverse closure) |
| Browser tests collected (`pytest tests/e2e`) | 218 (177 pre-existing/sibling-lane + 41 new) |
| New proof tests | 22 reachability + 10 controls + 9 overlap |
| Registry drift-guard assertions (offline) | 128, passing (incl. Appendix A drift + exact-matcher mutation guards) |
| Root GraphQL operations | 118 (118/118 live-API contract coverage, gate-enforced; 117/118 frontend-referenced) |
| Overlap/actionability viewports | desktop 1280×720 + phone 390×844 |

## 9. Blockers & items requiring the integrated live run

* **B1 — The full strict suite has not yet run in one place.** The audit
  worktree has no `.env`, no AWS credentials, and no deployed stack; the
  integrated stack has seen partial real-browser runs (cf77fd55: the
  FLOW-SS-12/13 surfaces measured geometry-clean at 1280×720 + 390×844; 7 of
  10 controls-lane tests passing after the `expect_actionable` repair), but
  the complete smoke-marked suite under the strict gate has not run
  end-to-end. What *was* executed offline: the registry + doc-appendix
  drift guards (incl. the reverse-closure rule and the exact-matcher
  mutation tests), the summarizer strict-gate mutation suite, the 16
  security-fidelity/closure guards, full
  `pytest --collect-only` (218 e2e tests, 0 errors), `ruff check`/`format`,
  and `shellcheck` on the runner. First strict verdicts come from
  `make test-e2e-proof` (local, against dev) or the CI ephemeral E2E job.
* **B2 — Expected-red is history; every §6 row is GREEN on the integrated
  tree.** The fix lanes landed (`80a03669`, `9671278f`, `592803ad`,
  `cf77fd55` — all ancestors of this tree), and cf77fd55's real-browser
  baseline measured the FLOW-SS-12/13 event-card and detail-header surfaces
  geometry-clean, so no surface is left where "red is evidence the defect
  was never remediated". A red anywhere in §6 now means the proof test
  drifted from the shipped UI or a fix regressed — re-inspect the test
  first, and treat a confirmed regression as a new defect to file.
* **B3 — Password change is PROVEN; the reset-completion round-trip is the
  only remaining #117 blocker.** FLOW-AUTH-06 (settings *Change Password*) now
  has a real browser proof on a per-run throwaway Cognito user
  (`admin_create_user` + `MessageActions=["SUPPRESS"]`, deleted in `finally`,
  `smoke+` conftest sweep as backstop): sign in → change → success alert → old
  password rejected at login → new password signs in. The legacy owner-based
  test was skipped under #117 because of identity risk (a failed revert could
  lock out the shared owner), not because the flow was defective; the
  throwaway design removes that risk, sends no email, and never touches
  TEST_OWNER/CONTRIBUTOR/READONLY. FLOW-AUTH-05's request half is browser-
  proven (code-sent confirmation state). Still blocked: the reset COMPLETION
  round-trip (code entry + new password) — it needs an inbox this harness
  cannot read. Do not "fix" that by inventing a mail harness inside the e2e
  lane. Quota note: the request test consumes one Cognito confirmation email
  per suite run; the password-change test consumes none (SUPPRESS).
* **B4 — Print/PDF fidelity is browser-level only.** Printable sales/payment
  sheets are asserted as in-browser content (PRINT-02/03 anchors inside
  FLOW-SS-07); the landscape booth PDF export is proven at file level only
  (the Download Booth PDF downloads in FLOW-SS-04/07 yield a non-trivial
  `%PDF-` file); actual print-media/PDF rendering is outside the Playwright
  harness.
* **B5 — `shareProfileDirect` has no browser happy path.** The mutation is
  reachable only via API (live-API contract covered); there is no UI that
  calls it, so no e2e flow can claim it. Recorded in Appendix B.
* **B6 — (RESOLVED) FLOW-UNITS-14 seller-campaign dependency.** The earlier
  claim that `JOIN_UNIT_CAMPAIGN` must be driven by a client-chosen seller
  campaign is gone: the product correction makes the join one click. The page
  shows what is being joined (unit, campaign, catalog), one Scout-profile
  pick, and a single *Join Campaign* action — no campaign picker, no
  create-campaign prompt, no campaign-management vocabulary. `campaignId`
  became optional on `JoinUnitCampaignInput`; when omitted, the handler
  deterministically provisions or selects the profile's seller campaign
  (reuse a removed membership's own joinable campaign, else the oldest
  ACTIVE campaign on the unit campaign's catalog whose join guard is free or
  bound to this same unit campaign, else provision a fresh campaign stamped
  into `profiles.latestCampaignId`) — all inside the join's own transaction,
  with the membership-write invariants untouched (active-member refusal,
  one-active-membership guard, idempotent replay). The proof test drives the
  one-click path with the zero-campaign actor, so the user's
  no-preexisting-campaign scenario is still what is proven.

---

## Appendix A — Flow matrix (generated from `tests/e2e/proof_registry.py`)

| Flow | Domain | Happy path | Status | Automated tests (node-id patterns) | Notes |
|---|---|---|---|---|---|
| `FLOW-AUTH-01` | auth | Sign in with valid credentials reaches the app | **proven** | `test_smoke_auth.py::test_login_success` | Full Cognito login incl. TOTP challenge answer (utils/totp.py); every authenticated test re-exercises it via RoleAuthCache. |
| `FLOW-AUTH-02` | auth | Invalid credentials are rejected without leaking account state | **proven** | `test_smoke_auth.py::test_login_invalid_credentials` |  |
| `FLOW-AUTH-03` | auth | Sign out clears the session | **proven** | `test_smoke_auth.py::test_logout` |  |
| `FLOW-AUTH-04` | auth | Signup page renders and a confirmed smoke user signs in from it | **proven** | `test_smoke_signup.py::test_signup_ui_renders`<br>`test_smoke_signup.py::test_signup_completes_after_backend_confirmation` | Render+link proof: the signup form renders without submitting to Cognito, and the pre-provisioned confirmed smoke user (TEST_SMOKE_*) signs in from the signup page's Sign In link. Native signup SUBMISSION is a separate opt-in flow (FLOW-AUTH-09): keeping the RUN_NATIVE_SIGNUP-gated test out of this row is what lets it PASS honestly — it used to ride here, and its default skip was invisible inside a partial-skip PASS. smoke+ users are purged by the conftest pre/post-suite cleanup. |
| `FLOW-AUTH-05` | auth | Forgot-password code request reaches the code-sent confirmation state | **new** | `test_smoke_forgot_pwd.py::test_forgot_password_code_request_reaches_confirmation` | Browser-proven REQUEST half (existing-account email → Send Reset Code → anti-enumeration success alert + confirmation step), replacing the render-only placeholder skipped pending #117. Completion (code + new password) stays blocked per #117 — needs an inbox; never claimed. One Cognito email per run (quota note in the test). |
| `FLOW-AUTH-06` | auth | Password change after sign-in | **new** | `test_smoke_pass_change.py::test_password_change_flow` | Browser-proven on a per-run throwaway Cognito user (admin_create_user + SUPPRESS, deleted in finally; smoke+ conftest sweep is the backstop): sign in → settings Change Password → success alert → old password rejected at login → new password signs in. Never touches shared TEST_* identities; no email sent or read. Replaces the owner-based test skipped under #117 (identity-risk, not flow-defect). |
| `FLOW-AUTH-07` | auth | TOTP MFA challenge on sign-in | **proven** | `test_smoke_auth.py::test_login_success` | Implicit-but-mandatory: the mapped test (and every authenticated test) logs in through utils/totp.py — LoginPage.answer_totp_challenge fails the run when the challenge is not answered; test users are TOTP-provisioned by scripts/create-test-users.sh / create-ephemeral-test-users.sh. |
| `FLOW-AUTH-08` | auth | Auth boundary: anonymous redirect + API-key cannot reach Cognito-only fields | **proven** | `test_smoke_auth_boundary.py::` | 6 tests incl. the parameterized public-API-key rejection matrix. |
| `FLOW-AUTH-09` | auth | Native signup submission reaches the Cognito verification prompt (opt-in) | **optional** | `test_smoke_signup.py::test_signup_shows_verification_prompt` | Opt-in by design: a native signup burns the account's 50-emails/day Cognito quota, so the test sits behind RUN_NATIVE_SIGNUP=1 and pytest.skip()s when the variable is unset. A SKIP of this flow is EXPECTED in a default proof run and never fails the strict gate (deliberately absent from NEVER_SKIP_FLOWS — the quota-exhaustion skip the test itself reports carries the same verdict). When opted in, a FAIL is real evidence; the throwaway user is admin-deleted in the test's finally. |
| `FLOW-PROFILES-01` | profiles | Owned profile visible after login | **proven** | `test_smoke_profile.py::test_profile_visible_after_login` |  |
| `FLOW-PROFILES-02` | profiles | Create profile via UI dialog | **proven** | `test_smoke_profile.py::test_create_profile_via_ui` |  |
| `FLOW-PROFILES-03` | profiles | Rename profile | **proven** | `test_smoke_profile.py::test_rename_profile` |  |
| `FLOW-PROFILES-04` | profiles | Delete profile | **proven** | `test_smoke_profile.py::test_delete_profile` |  |
| `FLOW-PROFILES-05` | profiles | Transfer profile ownership (UI + completion) | **proven** | `test_smoke_profile.py::test_transfer_ownership_ui`<br>`test_smoke_profile.py::test_complete_ownership_transfer` |  |
| `FLOW-SHARE-01` | sharing | Create READ invite and accept it | **proven** | `test_smoke_sharing.py::test_create_invite`<br>`test_smoke_sharing.py::test_accept_share` |  |
| `FLOW-SHARE-02` | sharing | Shared profile visible to contributor | **proven** | `test_smoke_sharing.py::test_shared_profile_visible_to_contributor` |  |
| `FLOW-SHARE-03` | sharing | Revoke share | **proven** | `test_smoke_sharing.py::test_revoke_share` |  |
| `FLOW-SHARE-04` | sharing | READ-only share cannot modify | **proven** | `test_smoke_sharing.py::test_readonly_share_cannot_modify` |  |
| `FLOW-SHARE-05` | sharing | WRITE share contributor can create order | **proven** | `test_smoke_sharing.py::test_write_share_contributor_can_create_order` |  |
| `FLOW-INVITE-UI` | sharing | Write/Generate Invite controls are visible, enabled, clickable | **new** | `test_proof_controls_actionable.py::test_proof_share_invite_controls_actionable_desktop`<br>`test_proof_controls_actionable.py::test_proof_share_invite_controls_actionable_mobile`<br>`test_smoke_sharing.py::test_invite_permission_controls_and_readonly_invite` | Geometry-level proof of the reported 'broken Write/Generate Invite controls' class; desktop + mobile. Share-lane regression test (592803ad) adds the full controls + create + delete lifecycle on the real UI. |
| `FLOW-CAMPAIGNS-01` | campaigns | Campaign list renders per profile | **proven** | `test_smoke_campaign.py::test_campaign_list_visible` |  |
| `FLOW-CAMPAIGNS-02` | campaigns | Create campaign with catalog | **proven** | `test_smoke_campaign.py::test_create_campaign`<br>`test_smoke_campaign.py::test_catalog_selected_in_campaign` |  |
| `FLOW-CAMPAIGNS-03` | campaigns | View campaign detail | **proven** | `test_smoke_campaign.py::test_view_campaign_detail` |  |
| `FLOW-CAMPAIGNS-04` | campaigns | Edit campaign (fields + dates) | **proven** | `test_smoke_campaign.py::test_edit_campaign`<br>`test_smoke_campaign.py::test_edit_campaign_dates` |  |
| `FLOW-CAMPAIGNS-05` | campaigns | Re-select campaign catalog | **proven** | `test_smoke_campaign.py::test_reselect_campaign_catalog` |  |
| `FLOW-CAMPAIGNS-06` | campaigns | Toggle campaign active | **proven** | `test_smoke_campaign.py::test_toggle_campaign_active` |  |
| `FLOW-CAMPAIGNS-07` | campaigns | Delete campaign | **proven** | `test_smoke_campaign.py::test_delete_campaign` |  |
| `FLOW-CAMPAIGN-TABS` | campaigns | Campaign tab surfaces (orders/summary/reports/settings) | **proven** | `test_smoke_campaign_tabs.py::` | Tab surfaces render-level; orders depth lives in FLOW-ORDERS, reports depth in FLOW-REPORTS. The nested tab routes are cited explicitly (not only via the wildcard parent) so every shipped route has a non-reachability claimant — the registry guard's two-way covered_by equality depends on it. |
| `FLOW-ORDERS-01` | orders | Create order (full form with money) | **proven** | `test_smoke_order.py::test_create_order`<br>`test_smoke_order.py::test_full_form_order_lifecycle_with_money` |  |
| `FLOW-ORDERS-02` | orders | Create order without phone | **proven** | `test_smoke_order.py::test_create_order_without_phone` |  |
| `FLOW-ORDERS-03` | orders | Invalid phone preserves form state | **proven** | `test_smoke_order.py::test_invalid_phone_preserves_form` |  |
| `FLOW-ORDERS-04` | orders | Order appears in list | **proven** | `test_smoke_order.py::test_order_appears_in_list` |  |
| `FLOW-ORDERS-05` | orders | Edit order | **proven** | `test_smoke_order.py::test_edit_order` |  |
| `FLOW-ORDERS-06` | orders | Delete order | **proven** | `test_smoke_order.py::test_delete_order` |  |
| `FLOW-CATALOGS-01` | catalogs | Catalogs page renders | **proven** | `test_smoke_catalogs.py::test_catalogs_page_loads` | Render-level; CRUD depth below. |
| `FLOW-CATALOGS-02` | catalogs | Create catalog | **proven** | `test_smoke_catalogs.py::test_create_catalog` |  |
| `FLOW-CATALOGS-03` | catalogs | Edit catalog | **proven** | `test_smoke_catalogs.py::test_edit_catalog` |  |
| `FLOW-CATALOGS-04` | catalogs | Delete catalog | **proven** | `test_smoke_catalogs.py::test_delete_catalog` |  |
| `FLOW-CATALOGS-05` | catalogs | Managed catalogs tab renders | **proven** | `test_smoke_catalogs.py::test_managed_catalogs_tab_loads` | Render-level; admin CRUD covered by FLOW-ADMIN-03. |
| `FLOW-CATALOGS-06` | catalogs | Create catalog with multiple products | **proven** | `test_smoke_catalogs.py::test_create_catalog_with_multiple_products` |  |
| `FLOW-CATALOGS-07` | catalogs | Edit catalog product | **proven** | `test_smoke_catalogs.py::test_edit_catalog_product` |  |
| `FLOW-CATALOGS-08` | catalogs | Remove catalog product | **proven** | `test_smoke_catalogs.py::test_remove_catalog_product` |  |
| `FLOW-CATALOGS-09` | catalogs | Catalog preview page | **proven** | `test_smoke_catalogs.py::test_catalog_preview_page` |  |
| `FLOW-PAYMENTS` | payments | Payment methods CRUD + QR upload | **proven** | `test_smoke_payment_methods.py::` | 6 tests: load, add, delete, rename, QR upload+delete, built-in read-only. |
| `FLOW-UNITS-01` | units | Units page renders create/redeem actions | **proven** | `test_smoke_unit_onboarding.py::test_units_page_loads` |  |
| `FLOW-UNITS-02` | units | Create unit (identity + sole admin) | **proven** | `test_smoke_unit_onboarding.py::test_create_unit` |  |
| `FLOW-UNITS-03` | units | Edit unit display name | **proven** | `test_smoke_unit_onboarding.py::test_edit_unit_display_name` |  |
| `FLOW-UNITS-04` | units | Create 16-char unit invite with expiry | **proven** | `test_smoke_unit_onboarding.py::test_create_unit_invite` |  |
| `FLOW-UNITS-05` | units | Redeem unit invite (contributor becomes admin) | **proven** | `test_smoke_unit_onboarding.py::test_contributor_redeems_unit_invite` |  |
| `FLOW-UNITS-06` | units | Consumed invite rejected | **proven** | `test_smoke_unit_onboarding.py::test_readonly_cannot_redeem_consumed_invite` |  |
| `FLOW-UNITS-07` | units | Revoked invite rejected | **proven** | `test_smoke_unit_onboarding.py::test_revoked_invite_cannot_be_redeemed` |  |
| `FLOW-UNITS-08` | units | Cross-tenant unit access denied | **proven** | `test_smoke_unit_onboarding.py::test_cross_tenant_unit_access_denied` |  |
| `FLOW-UNITS-09` | units | Sole admin cannot revoke own grant | **proven** | `test_smoke_unit_onboarding.py::test_sole_admin_cannot_revoke_own_grant` |  |
| `FLOW-UNITS-10` | units | Duplicate unit metadata warns | **proven** | `test_smoke_unit_onboarding.py::test_duplicate_unit_metadata_warns` |  |
| `FLOW-UNITS-11` | units | Same number + different city creates cleanly | **proven** | `test_smoke_unit_onboarding.py::test_same_number_different_city_creates_cleanly` |  |
| `FLOW-UNITS-12` | units | Unit campaign exposes join code | **proven** | `test_smoke_unit_onboarding.py::test_create_unit_campaign_and_join_code`<br>`test_smoke_unit_campaign_join.py::test_owner_creates_unit_and_campaign` |  |
| `FLOW-UNITS-13` | units | Join unit campaign via code + remove membership | **proven** | `test_smoke_unit_onboarding.py::test_join_unit_campaign_membership_and_removal`<br>`test_smoke_unit_campaign_join.py::test_membership_persists_after_hard_reload` |  |
| `FLOW-UNITS-14` | units | Join unit campaign WITHOUT an existing seller campaign (one-click provision-or-select) | **new** | `test_proof_controls_actionable.py::test_proof_join_unit_campaign_without_seller_campaign`<br>`test_smoke_unit_campaign_join.py::test_scout_without_campaign_joins_with_one_click` | Reported defect: /join dead-ended on 'This profile has no campaigns yet.' Product correction: the seller campaign is no longer a client decision — the join page shows the unit campaign, one Scout-profile pick, and a single Join Campaign action; joinUnitCampaign provisions or selects the profile's seller campaign server-side (deterministic, idempotent, inside the membership transaction). Tests drive the one-click path with zero-campaign actors; the page carries no campaign picker or create-campaign prompt. Lane-2 smoke adds the functional counterpart. |
| `FLOW-UNITS-15` | units | Unit join QR is present in the Join Invite presentation | **new** | `test_proof_controls_actionable.py::test_proof_unit_join_qr_present`<br>`test_smoke_unit_campaign_join.py::test_join_invite_dialog_shows_qr_code_and_copy_actions` | Reported defect: join code is copy-text only, no scannable QR. Fixed in integrated parent 9671278f: the row's Join Invite dialog presents an alt-identified QR (PNG data URL) plus the visible join code and the canonical /join/:code URL. Test proves the control actionable and the dialog content. Lane-2 smoke adds the clipboard round-trip evidence. |
| `FLOW-UNITS-16` | units | Accept Invite offers all three invite kinds with actionable mode forms | **new** | `test_proof_controls_actionable.py::test_proof_accept_invite_modes_actionable_desktop`<br>`test_proof_controls_actionable.py::test_proof_accept_invite_modes_actionable_mobile`<br>`test_smoke_unit_campaign_join.py::test_accept_unit_campaign_invite_from_accept_invite_page` | Reported defect: no Unit Campaign option on Accept Invite. Fixed in integrated parent 9671278f: third toggle (Unit Campaign Invite, /accept-invite/unit-campaign mode) renders the shared join workflow. Test asserts all three toggles + unit-mode form + unit-campaign-mode join UI actionable, desktop + mobile; the lane-2 smoke completes a real join through the page. |
| `FLOW-INVENTORY-01` | inventory | Seed catalog/unit/campaigns for inventory world | **proven** | `test_smoke_custody_and_fulfillment.py::test_seed_catalog_unit_and_campaigns` | Module seeding step. |
| `FLOW-INVENTORY-02` | inventory | Create scout profiles and campaigns | **proven** | `test_smoke_custody_and_fulfillment.py::test_create_scout_profiles_and_campaigns` |  |
| `FLOW-INVENTORY-03` | inventory | Scouts join unit campaigns | **proven** | `test_smoke_custody_and_fulfillment.py::test_scouts_join_unit_campaigns` |  |
| `FLOW-INVENTORY-04` | inventory | Receipt raises all kernel metrics | **proven** | `test_smoke_custody_and_fulfillment.py::test_receipt_raises_all_kernel_metrics` |  |
| `FLOW-INVENTORY-05` | inventory | Issue to scout moves stock to custody | **proven** | `test_smoke_custody_and_fulfillment.py::test_issue_to_scout_moves_stock_to_custody` |  |
| `FLOW-INVENTORY-06` | inventory | More issues and partial return | **proven** | `test_smoke_custody_and_fulfillment.py::test_more_issues_and_partial_return` |  |
| `FLOW-INVENTORY-07` | inventory | Order card is PII-redacted | **proven** | `test_smoke_custody_and_fulfillment.py::test_order_card_is_pii_redacted` |  |
| `FLOW-INVENTORY-08` | inventory | Council planning balances | **proven** | `test_smoke_custody_and_fulfillment.py::test_council_planning_balances` |  |
| `FLOW-INVENTORY-09` | inventory | Council need basis switch | **proven** | `test_smoke_custody_and_fulfillment.py::test_casey_switches_council_need_basis` |  |
| `FLOW-INVENTORY-10` | inventory | After-assignments basis for owner | **proven** | `test_smoke_custody_and_fulfillment.py::test_owner_sees_after_assignments_basis` |  |
| `FLOW-INVENTORY-11` | inventory | Fulfill from kernel stock draws the kernel | **proven** | `test_smoke_custody_and_fulfillment.py::test_fulfill_from_kernel_stock_draws_the_kernel` |  |
| `FLOW-INVENTORY-12` | inventory | Fulfill from council direct leaves kernel | **proven** | `test_smoke_custody_and_fulfillment.py::test_fulfill_from_council_direct_leaves_kernel` |  |
| `FLOW-UNIT-STOCK` | inventory | Opening receipt + adjustments + movement history + second admin | **proven** | `test_smoke_unit_payments_and_stock.py::test_record_opening_receipt`<br>`test_smoke_unit_payments_and_stock.py::test_adjust_stock_up_and_down`<br>`test_smoke_unit_payments_and_stock.py::test_movement_history_records_receipts_and_adjustments`<br>`test_smoke_unit_payments_and_stock.py::test_second_admin_records_receipt_with_distinct_actor` |  |
| `FLOW-CONTROLS` | inventory | Inventory row actions are visible/enabled/clickable (desktop + mobile) | **new** | `test_proof_controls_actionable.py::test_proof_inventory_actions_actionable_desktop`<br>`test_proof_controls_actionable.py::test_proof_inventory_actions_actionable_mobile` | Reported defect: overlapping inventory actions. Functional tests click the buttons but never proved they were unobscured/uncollided. Regression guard: green proves the fix holds; red is regression evidence. |
| `FLOW-OVERLAP` | inventory | Inventory action buttons do not overlap (desktop + mobile) | **new** | `test_proof_layout_no_overlap.py::test_proof_inventory_row_actions_no_overlap_desktop`<br>`test_proof_layout_no_overlap.py::test_proof_inventory_row_actions_no_overlap_mobile`<br>`test_smoke_ui_remediation.py::test_inventory_position_actions_never_overlap` | Bounding-box proof of the reported overlapping-inventory-actions screenshot. Remediation lane (80a03669) fixed InventoryPositionsSection; its smoke test adds geometric non-overlap evidence at wide + narrow viewports. |
| `FLOW-UNIT-PAYMENTS` | unit-payments | Unit payment methods: built-ins, named methods, QR, shared across admins | **proven** | `test_smoke_unit_payments_and_stock.py::test_create_unit_for_payments`<br>`test_smoke_unit_payments_and_stock.py::test_builtin_payment_methods_present`<br>`test_smoke_unit_payments_and_stock.py::test_add_named_methods_with_and_without_qr`<br>`test_smoke_unit_payments_and_stock.py::test_owner_invites_second_admin`<br>`test_smoke_unit_payments_and_stock.py::test_second_admin_sees_shared_methods`<br>`test_smoke_unit_payments_and_stock.py::test_seed_stock_catalog_and_campaign` |  |
| `FLOW-SS-01` | show-sell | Seed catalog/unit/campaign/timezone for Show & Sell | **proven** | `test_smoke_show_sell_schedule_and_ics.py::test_seed_catalog_unit_and_campaign`<br>`test_smoke_ui_remediation.py::test_seed_catalog_unit_and_campaign` | Module seeding step. |
| `FLOW-SS-02` | show-sell | Scout joins unit campaign (ACTIVE roster) | **proven** | `test_smoke_show_sell_schedule_and_ics.py::test_scout_joins_unit_campaign`<br>`test_smoke_ui_remediation.py::test_scout_joins_unit_campaign` |  |
| `FLOW-SS-03` | show-sell | Allocation warning + over-assignment help toggle | **proven** | `test_smoke_show_sell_schedule_and_ics.py::test_allocation_warning_and_help_toggle` |  |
| `FLOW-SS-04` | show-sell | Slots, capacity, signups, and ICS download | **proven** | `test_smoke_show_sell_schedule_and_ics.py::test_slots_capacity_and_signup_ics` | Also proves the /show-sells parent hub (the retired opportunities route's successor), now including the unit-admin scheduling surface — the *Schedule Show & Sell* header action and the *Manage Event* card action — alongside the participant signups, ICS parsing (the calendar carries the booth-sheet URL + Booth Sales Sheet (PDF) reference), the detail view's Download Booth PDF export, and the /show-sells/:showAndSellId/booth-sheet deep-link card. |
| `FLOW-SS-05` | show-sell | Reschedule event & pre-start cancellation | **proven** | `test_smoke_show_sell_schedule_and_ics.py::test_reschedule_and_pre_start_cancellation` |  |
| `FLOW-SS-06` | show-sell | Sale with time worked → finalize → auto reduction | **proven** | `test_smoke_show_sell_sales_and_finalize.py::test_morning_sale_time_worked_finalize_and_afternoon_auto_reduction` |  |
| `FLOW-SS-07` | show-sell | Other payments, printable sheets, and cash reconciliation | **proven** | `test_smoke_show_sell_sales_and_finalize.py::test_sales_other_payments_printable_sheets_and_cash_reconciliation` | Three nameless Walk-up sales recorded through the rebuilt Quick Entry grids — two as real split payments; printable-sheet content asserted in-browser (PRINT-02/03 anchors); the dialog's Download Booth PDF action exports the landscape PDF. |
| `FLOW-SS-08` | show-sell | Whole-event pool payment snapshot + rounding cent block | **proven** | `test_smoke_show_sell_sales_and_finalize.py::test_whole_event_pool_payment_snapshot_and_rounding_cent_block` |  |
| `FLOW-SS-09` | show-sell | Reopen suspends credit, preserves stock, refinalizes | **proven** | `test_smoke_show_sell_sales_and_finalize.py::test_reopen_suspends_credit_preserves_stock_and_refinalizes` |  |
| `FLOW-SS-10` | reports | Inventory list, council needs, and exports | **proven** | `test_smoke_browser_reports.py::test_ss_sm_10_inventory_list_council_needs_and_exports` | The inventory report surface lives under the unit's Reports tab (/units/:unitId/reports/:unitCampaignId — bare campaign UUID segment) since the CampaignReportsPage retirement; the unit-campaign rows stay cited as the surfaces the story's seeding drives. |
| `FLOW-SS-11` | show-sell | Add Slot is actionable on an ACTIVE event | **new** | `test_proof_controls_actionable.py::test_proof_add_slot_actionable_on_active_event`<br>`test_smoke_ui_remediation.py::test_active_event_slot_management`<br>`test_smoke_ui_remediation.py::test_unlabelled_slot_identity_survives_reload`<br>`test_smoke_ui_remediation.py::test_cancelled_event_is_locked`<br>`test_smoke_ui_remediation.py::test_finalized_event_is_locked` | Reported defect: no Add Slot on ACTIVE events (isScheduled gates the button to SCHEDULED). Test creates a now-ACTIVE event (minute-precision start) — no waiting. Remediation lane (80a03669) landed the §4.3 fix (backend require_not_locked + UI); its smoke module adds the full ACTIVE lifecycle plus the CANCELLED/FINALIZED lock matrix, and an unlabelled-slot identity check that survives a full page reload (the single-day model's time-only slot inputs and window-text identity). |
| `FLOW-SS-12` | show-sell | Event card datetime label does not overlap status/slot chips or actions | **new** | `test_proof_layout_no_overlap.py::test_proof_event_card_datetime_no_overlap_desktop`<br>`test_proof_layout_no_overlap.py::test_proof_event_card_datetime_no_overlap_mobile`<br>`test_proof_layout_no_overlap.py::test_proof_event_card_long_text_never_overlap`<br>`test_smoke_ui_remediation.py::test_create_show_and_sell_date_labels_do_not_intersect`<br>`test_smoke_ui_remediation.py::test_event_card_long_text_never_overlap` | Bounding-box proof of the reported overlapping Show & Sell datetime labels, desktop + mobile. The measured pairs now include the card's location heading and its Edit action, not just the window line and chips, and a long-text stress case (~110-character location, all-day single-day window) covers the surface where the defect class is most likely to reappear. Remediation (80a03669) shrank the create-dialog labels; the remediation module carries the sibling stress test. |
| `FLOW-SS-13` | show-sell | Event header window does not overlap status chip / Printable Sheets | **new** | `test_proof_layout_no_overlap.py::test_proof_event_header_window_no_overlap_desktop`<br>`test_proof_layout_no_overlap.py::test_proof_event_header_window_no_overlap_mobile`<br>`test_proof_layout_no_overlap.py::test_proof_event_header_long_text_never_overlap`<br>`test_smoke_ui_remediation.py::test_event_header_long_text_never_overlap` | Same defect class on the event page header, desktop + mobile. The measured pairs include the header's location title (the PageHeader h1); the header's action slot is the status chip + Printable Sheets only — there is no Edit action on this surface (Edit lives on the event card). A long-text stress case (long location + all-day single-day window) covers the surface where the defect class is most likely to reappear; the remediation module carries the sibling stress test. |
| `FLOW-SS-14` | show-sell | ACTIVE event cancellation, persistence, and operational lock | **new** | `test_smoke_show_sell_cancellation.py::test_seed_catalog_unit_and_campaign`<br>`test_smoke_show_sell_cancellation.py::test_active_event_cancels_through_the_ui`<br>`test_smoke_show_sell_cancellation.py::test_cancelled_event_persists_and_locks` | Reported defect: "I can't cancel a show and sell" — the ACTIVE card offered no Cancel Event action and the backend refused any post-start cancellation. The remediation widened the contract to every unlocked status (SCHEDULED/ACTIVE/ENDED/REOPENED; FINALIZED reopens first, CANCELLED is terminal) across the domain rules, the cancel handler, the card gate, and the schema description. This module proves the ACTIVE path end to end: cancel through the dialog, the card flips to Cancelled and loses both actions, the reserved allocation releases, a full reload still reads Cancelled, the ledger row says CANCELLED with the recorded reason, and the event page's allocations/slots/sales/finalization surfaces are operationally locked. The pre-start path stays covered by FLOW-SS-05. |
| `FLOW-REPORTS` | reports | Campaign reports tab + seller/scout browser reports (CSV/XLSX) | **proven** | `test_smoke_reports.py::test_campaign_reports_tab_loads`<br>`test_smoke_browser_reports.py::test_seller_and_scout_browser_reports_csv_xlsx_and_formula_neutralization` | Campaign reports tab is render-level; the browser-report builder test asserts file contents + formula neutralization. The unit reports surface moved under /units/:unitId/reports/:unitCampaignId (the retired CampaignReportsPage's unit mode); the four /campaign-reports* rows are legacy bookmark redirects into the two canonical routes — claimed here so every shipped redirect keeps a non-reachability claimant. |
| `FLOW-PUBLIC-01` | public | Landing page renders hero + CTA | **proven** | `test_smoke_public_pages.py::test_landing_page_loads` |  |
| `FLOW-PUBLIC-02` | public | Privacy policy renders | **proven** | `test_smoke_public_pages.py::test_privacy_policy_page_loads` |  |
| `FLOW-PUBLIC-03` | public | Story page renders | **proven** | `test_smoke_public_pages.py::test_story_page_loads` |  |
| `FLOW-PUBLIC-04` | public | Public header navigation | **proven** | `test_smoke_public_pages.py::test_public_pages_header_navigation` |  |
| `FLOW-PUBLIC-ORDERS` | public-orders | Public order offer → buy → receipt → confirm lifecycle | **proven** | `test_smoke_public_orders.py::` | 21 tests: offer render, method allowlist, QR presign+referrer guard+decode, token rotation, tamper handling, noindex/robots, console-token guard, buyer submit with/without email, receipt reopen, status chip + confirm, disable-kills-share, API-key reachability. |
| `FLOW-ADMIN` | admin | Admin surfaces: users search, managed catalogs, system info | **proven** | `test_smoke_admin.py::` | 5 tests; page-load tests are render-level, managed-catalog CRUD is deep. |
| `FLOW-ADMIN-05` | admin | Admin user-data tabs for a target account | **proven** | `test_smoke_admin_user_data.py::test_admin_user_data_tabs` |  |
| `FLOW-ADMIN-06` | admin | Account deletion: discoverable UI + happy path | **proven** | `test_smoke_account_deletion.py::` | Client-side cascade per #521; happy path deletes a per-run throwaway Cognito user (admin_create_user + SUPPRESS, smoke+ sweep backstop, finally cleanup) — never a shared TEST_* identity. Not gated: the first deployed proof shipped green with both tests SKIP behind a RUN_ACCOUNT_DELETION opt-in, so this flow is also in the summarizer's NEVER_SKIP_FLOWS — a SKIP/NO-RUN verdict now fails the strict gate. |
| `FLOW-SETTINGS` | settings | Settings page renders | **proven** | `test_smoke_settings.py::test_settings_page_loads` | Render-level. |
| `FLOW-USER-SETTINGS` | settings | Edit account info | **proven** | `test_smoke_user_settings.py::test_edit_account_info` |  |
| `FLOW-HOME` | home | Home page: quick actions + navigation | **proven** | `test_smoke_home.py::` | 4 tests; page-load is render-level, quick-action navigation is deep. |
| `FLOW-MOBILE` | navigation | Mobile viewport rendering + hamburger drawer | **proven** | `test_smoke_mobile.py::` | 7 render-level tests incl. a full mobile order submission; geometry proof added by FLOW-OVERLAP/FLOW-CONTROLS mobile variants. |
| `FLOW-PROOF-ROUTES` | proof | Every route renders for its auth class (no error boundary, no silent bounce) | **new** | `test_proof_route_reachability.py::` | Per-route browser evidence: signature element + no ErrorBoundary + no /login bounce + always-on screenshot. The routes listed are EXACTLY the ones test_proof_route_reachability.py visits (the 22 entries of REACHABILITY_PROOF_ROUTES, catch-all included) — a reachability claim for a route the file never visits would be a false proof, so the public-order /o/ and /r/ pair, the seeded unit-campaign surfaces, the nested campaign tabs, and the legacy /campaign-reports* redirects stay covered by their deep flows alone. Depth is reachability; business depth lives in the flow rows above. |
| `FLOW-PROOF-SEED` | proof | Proof-lane world seeding (unit campaign + receipt + ACTIVE event) | **new** | `test_proof_controls_actionable.py::test_proof_seed_unit_campaign_world`<br>`test_proof_layout_no_overlap.py::test_proof_seed_overlap_world` | Infrastructure seeding step for the controls/overlap lanes; its evidence screenshot is the seeded world. Cleaned by the suite-wide TypeScript cleanup. |

---

## Appendix B — Operation → frontend callers (generated from `schema.graphql`)

| Kind | Operation | Frontend callers | Live-API security contract |
|---|---|---|---|
| Query | `getProfile` | `lib/graphql.ts`, `lib/api-utils.test.ts`, `pages/ScoutManagementPage.tsx` +5 more | covered (fidelity gate) |
| Query | `listMyProfiles` | `lib/myProfiles.ts`, `lib/graphql.ts`, `lib/apollo.ts` +2 more | covered (fidelity gate) |
| Query | `getCampaignPublicOrderSettings` | `lib/graphql.ts`, `hooks/useCampaignPublicOrderSettings.ts` | covered (fidelity gate) |
| Query | `getCampaign` | `lib/graphql.ts`, `pages/OrderEditorPage.tsx`, `pages/CampaignSettingsPage.tsx` +6 more | covered (fidelity gate) |
| Query | `listCampaignsByProfile` | `lib/graphql.ts`, `lib/apollo.ts`, `pages/ScoutCampaignsPage.tsx` | covered (fidelity gate) |
| Query | `getCatalog` | `lib/graphql.ts`, `pages/CatalogPreviewPage.tsx` | covered (fidelity gate) |
| Query | `getOrder` | `lib/graphql.ts`, `lib/orderStatus.ts`, `pages/OrderEditorPage.tsx` +3 more | covered (fidelity gate) |
| Query | `listOrdersByCampaign` | `lib/graphql.ts`, `lib/reportingGraphql.ts`, `lib/apollo.ts` +5 more | covered (fidelity gate) |
| Query | `publicGetOrderOffer` | `lib/publicOrderGraphQL.ts`, `hooks/usePublicOrderOffer.ts`, `components/public/publicOrderTypes.ts` | covered (fidelity gate) |
| Query | `publicGetOrderReceipt` | `lib/publicOrderGraphQL.ts`, `lib/api-utils.test.ts`, `lib/publicApollo.ts` +1 more | covered (fidelity gate) |
| Query | `listSharesByProfile` | `lib/graphql.ts`, `pages/ScoutManagementPage.tsx` | covered (fidelity gate) |
| Query | `listInvitesByProfile` | `lib/graphql.ts`, `pages/ScoutManagementPage.tsx` | covered (fidelity gate) |
| Query | `paymentMethodsForProfile` | `lib/graphql.ts`, `pages/OrderEditorPage.tsx`, `pages/CampaignSummaryPage.tsx` | covered (fidelity gate) |
| Query | `unit` | `lib/reportExport.ts`, `lib/graphql.ts`, `lib/inventoryGraphql.ts` +69 more | covered (fidelity gate) |
| Query | `unitPaymentMethodQrDownloadUrl` | `lib/unitGraphql.ts`, `components/showSell/PrintableSheetsDialog.tsx` | covered (fidelity gate) |
| Query | `unitCampaignJoinInfo` | `lib/unitGraphql.ts`, `components/units/UnitCampaignJoinFlow.tsx` | covered (fidelity gate) |
| Query | `unitCampaignInventory` | `lib/inventoryGraphql.ts`, `pages/ShowAndSellDetailPage.tsx`, `pages/UnitCampaignDetailPage.tsx` | covered (fidelity gate) |
| Query | `inventoryMovements` | `lib/inventoryGraphql.ts`, `components/inventory/InventoryMovementsSection.tsx` | covered (fidelity gate) |
| Query | `unitScoutCampaignOrders` | `lib/inventoryGraphql.ts`, `lib/reports/loadUnitOrderLines.ts`, `components/inventory/OrderFulfillmentSection.tsx` | covered (fidelity gate) |
| Query | `unitCampaignShowAndSells` | `lib/showAndSellGraphql.ts`, `components/showSell/ShowAndSellsSection.tsx` | covered (fidelity gate) |
| Query | `showAndSellSchedule` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Query | `scoutCampaignOpportunities` | `lib/showAndSellGraphql.ts`, `pages/ScoutOpportunitiesPage.tsx` | covered (fidelity gate) |
| Query | `showAndSellDataset` | `lib/showAndSellGraphql.ts`, `pages/ShowAndSellDetailPage.tsx`, `components/showSell/PrintableSheetsDialog.tsx` +2 more | covered (fidelity gate) |
| Query | `unitCampaignCreditSummaries` | `lib/showAndSellGraphql.ts`, `components/showSell/ScoutCreditsSection.tsx` | covered (fidelity gate) |
| Query | `unitCampaignDataset` | `lib/reportingGraphql.ts`, `lib/reports/adaptGraphqlDatasets.ts`, `components/units/UnitReportsSection.tsx` | covered (fidelity gate) |
| Query | `unitCampaignOrderLines` | `lib/reportingGraphql.ts`, `components/units/UnitReportsSection.tsx` | covered (fidelity gate) |
| Query | `scoutCampaignDataset` | `lib/reportingGraphql.ts`, `lib/reports/buildScoutCampaignReport.ts`, `lib/reports/adaptGraphqlDatasets.ts` +2 more | covered (fidelity gate) |
| Query | `adminListUsers` | `lib/graphql.ts` | covered (fidelity gate) |
| Query | `adminSearchUser` | `lib/graphql.ts`, `pages/UserDataPage.tsx`, `pages/AdminPage.tsx` | covered (fidelity gate) |
| Query | `adminGetUserProfiles` | `lib/graphql.ts`, `pages/UserDataPage.tsx`, `pages/AdminPage.tsx` | covered (fidelity gate) |
| Query | `adminGetUserCatalogs` | `lib/graphql.ts`, `pages/UserDataPage.tsx` | covered (fidelity gate) |
| Query | `adminGetUserCampaigns` | `lib/graphql.ts`, `pages/UserDataPage.tsx` | covered (fidelity gate) |
| Query | `adminGetProfileShares` | `lib/graphql.ts`, `pages/UserDataPage.tsx` | covered (fidelity gate) |
| Query | `getMyAccount` | `lib/graphql.ts`, `contexts/AuthContext.tsx`, `pages/ScoutsPage.tsx` +1 more | covered (fidelity gate) |
| Query | `listCatalogsInUse` | `lib/graphql.ts`, `pages/CatalogsPage.tsx` | covered (fidelity gate) |
| Query | `listManagedCatalogs` | `lib/graphql.ts`, `hooks/useCatalogsData.ts`, `pages/AdminPage.tsx` +2 more | covered (fidelity gate) |
| Query | `listMyCatalogs` | `lib/graphql.ts`, `hooks/useCatalogsData.ts`, `pages/CampaignSettingsPage.tsx` +1 more | covered (fidelity gate) |
| Query | `listMyShares` | `lib/graphql.ts`, `lib/apollo.ts`, `lib/unitCampaignJoin.ts` +3 more | covered (fidelity gate) |
| Query | `myPaymentMethods` | `lib/graphql.ts`, `hooks/useCampaignPublicOrderSettings.ts`, `pages/PaymentMethodsPage.tsx` | covered (fidelity gate) |
| Query | `myUnits` | `lib/unitGraphql.ts`, `pages/UnitsPage.tsx` | covered (fidelity gate) |
| Query | `myShowAndSellAccess` | `lib/unitGraphql.ts`, `components/AppLayout.tsx` | covered (fidelity gate) |
| Query | `participantPaymentMethodQrDownloadUrl` | `lib/unitGraphql.ts`, `pages/ScoutOpportunitiesPage.tsx` | covered (fidelity gate) |
| Mutation | `updateMyAccount` | `lib/graphql.ts`, `pages/SignupPage.tsx`, `pages/UserSettingsPage.tsx` | covered (fidelity gate) |
| Mutation | `updateMyPreferences` | `lib/graphql.ts` | covered (fidelity gate) |
| Mutation | `createSellerProfile` | `lib/graphql.ts` | covered (fidelity gate) |
| Mutation | `updateSellerProfile` | `lib/graphql.ts` | covered (fidelity gate) |
| Mutation | `deleteSellerProfile` | `lib/graphql.ts` | covered (fidelity gate) |
| Mutation | `createCampaign` | `lib/graphql.ts`, `hooks/useCreateCampaignSubmit.ts`, `components/units/UnitCampaignsSection.tsx` | covered (fidelity gate) |
| Mutation | `updateCampaign` | `lib/graphql.ts`, `pages/CampaignSettingsPage.tsx`, `hooks/useCampaignPublicOrderSettings.ts` +1 more | covered (fidelity gate) |
| Mutation | `deleteCampaign` | `lib/graphql.ts`, `pages/CampaignSettingsPage.tsx` | covered (fidelity gate) |
| Mutation | `updateCampaignPublicOrderSettings` | `lib/graphql.ts`, `hooks/useCampaignPublicOrderSettings.ts` | covered (fidelity gate) |
| Mutation | `publicCreateOrder` | `lib/publicOrderSubmit.ts`, `lib/publicOrderGraphQL.ts`, `hooks/usePublicOrderForm.ts` | covered (fidelity gate) |
| Mutation | `createCatalog` | `lib/graphql.ts`, `pages/CatalogsPage.tsx`, `pages/CampaignSettingsPage.tsx` | covered (fidelity gate) |
| Mutation | `updateCatalog` | `lib/graphql.ts`, `pages/CatalogsPage.tsx`, `pages/AdminPage.tsx` +1 more | covered (fidelity gate) |
| Mutation | `deleteCatalog` | `lib/graphql.ts`, `pages/CatalogsPage.tsx`, `pages/AdminPage.tsx` | covered (fidelity gate) |
| Mutation | `createOrder` | `lib/graphql.ts`, `pages/OrderEditorPage.tsx` | covered (fidelity gate) |
| Mutation | `updateOrder` | `lib/graphql.ts`, `pages/OrderEditorPage.tsx`, `pages/OrdersPage.tsx` | covered (fidelity gate) |
| Mutation | `deleteOrder` | `lib/graphql.ts`, `pages/OrdersPage.tsx` | covered (fidelity gate) |
| Mutation | `createProfileInvite` | `lib/graphql.ts`, `lib/api-utils.test.ts`, `pages/ScoutManagementPage.tsx` | covered (fidelity gate) |
| Mutation | `deleteProfileInvite` | `lib/graphql.ts` | covered (fidelity gate) |
| Mutation | `redeemProfileInvite` | `lib/graphql.ts`, `pages/AcceptInvitePage.tsx` | covered (fidelity gate) |
| Mutation | `shareProfileDirect` | — none (server-only, §9-B5) | covered (fidelity gate) |
| Mutation | `revokeShare` | `lib/graphql.ts`, `pages/ScoutManagementPage.tsx`, `pages/UserDataPage.tsx` | covered (fidelity gate) |
| Mutation | `transferProfileOwnership` | `lib/graphql.ts` | covered (fidelity gate) |
| Mutation | `createPaymentMethod` | `lib/graphql.ts`, `pages/PaymentMethodsPage.tsx` | covered (fidelity gate) |
| Mutation | `updatePaymentMethod` | `lib/graphql.ts`, `pages/PaymentMethodsPage.tsx` | covered (fidelity gate) |
| Mutation | `deletePaymentMethod` | `lib/graphql.ts`, `pages/PaymentMethodsPage.tsx` | covered (fidelity gate) |
| Mutation | `requestPaymentMethodQRCodeUpload` | `lib/graphql.ts`, `pages/PaymentMethodsPage.tsx` | covered (fidelity gate) |
| Mutation | `confirmPaymentMethodQRCodeUpload` | `lib/graphql.ts` | covered (fidelity gate) |
| Mutation | `deletePaymentMethodQRCode` | `lib/graphql.ts` | covered (fidelity gate) |
| Mutation | `createUnit` | `lib/unitGraphql.ts`, `components/units/CreateUnitDialog.tsx`, `components/settings/AccountInfoSection.tsx` | covered (fidelity gate) |
| Mutation | `updateUnit` | `lib/unitGraphql.ts`, `components/units/UnitSettingsSection.tsx` | covered (fidelity gate) |
| Mutation | `createUnitInvite` | `lib/unitGraphql.ts` | covered (fidelity gate) |
| Mutation | `revokeUnitInvite` | `lib/unitGraphql.ts` | covered (fidelity gate) |
| Mutation | `redeemUnitInvite` | `lib/unitGraphql.ts`, `pages/AcceptInvitePage.tsx` | covered (fidelity gate) |
| Mutation | `revokeUnitAccessGrant` | `lib/unitGraphql.ts` | covered (fidelity gate) |
| Mutation | `upsertUnitPaymentMethod` | `lib/unitGraphql.ts` | covered (fidelity gate) |
| Mutation | `requestUnitPaymentMethodQrUpload` | `lib/unitGraphql.ts`, `lib/sha256.ts`, `components/units/UnitPaymentMethodsSection.tsx` | covered (fidelity gate) |
| Mutation | `confirmUnitPaymentMethodQrUpload` | `lib/unitGraphql.ts` | covered (fidelity gate) |
| Mutation | `deleteUnitPaymentMethodQrCode` | `lib/unitGraphql.ts` | covered (fidelity gate) |
| Mutation | `createUnitCampaign` | `lib/unitGraphql.ts` | covered (fidelity gate) |
| Mutation | `updateUnitCampaign` | `lib/unitGraphql.ts` | covered (fidelity gate) |
| Mutation | `joinUnitCampaign` | `lib/unitGraphql.ts`, `components/units/UnitCampaignJoinFlow.tsx` | covered (fidelity gate) |
| Mutation | `removeUnitCampaignMembership` | `lib/unitGraphql.ts` | covered (fidelity gate) |
| Mutation | `recordInventoryReceipt` | `lib/inventoryGraphql.ts` | covered (fidelity gate) |
| Mutation | `adjustInventory` | `lib/inventoryGraphql.ts`, `components/inventory/InventoryPositionsSection.tsx` | covered (fidelity gate) |
| Mutation | `adjustCouncilOnOrder` | `lib/inventoryGraphql.ts`, `components/inventory/InventoryPositionsSection.tsx` | covered (fidelity gate) |
| Mutation | `issueStockToScout` | `lib/inventoryGraphql.ts` | covered (fidelity gate) |
| Mutation | `returnStockFromScout` | `lib/inventoryGraphql.ts`, `lib/inventoryMath.ts` | covered (fidelity gate) |
| Mutation | `fulfillIndividualOrderLine` | `lib/inventoryGraphql.ts` | covered (fidelity gate) |
| Mutation | `reverseIndividualOrderFulfillment` | `lib/inventoryGraphql.ts` | covered (fidelity gate) |
| Mutation | `createShowAndSell` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `updateShowAndSell` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `cancelShowAndSell` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `assignShowAndSellInventory` | `lib/showAndSellGraphql.ts`, `components/showSell/EventAllocationsSection.tsx` | covered (fidelity gate) |
| Mutation | `upsertShowAndSellSlot` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `deleteShowAndSellSlot` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `signupScoutForShowAndSellSlot` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `cancelShowAndSellSignup` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `confirmShowAndSellWork` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `createShowAndSellSale` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `correctShowAndSellSale` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `voidShowAndSellSale` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `updateShowAndSellRoundingDraft` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `finalizeShowAndSell` | `lib/showAndSellGraphql.ts`, `components/showSell/EventFinalizationSection.tsx` | covered (fidelity gate) |
| Mutation | `reopenShowAndSell` | `lib/showAndSellGraphql.ts` | covered (fidelity gate) |
| Mutation | `adminResetUserPassword` | `lib/graphql.ts` | covered (fidelity gate) |
| Mutation | `adminPurgeUserAccount` | `lib/graphql.ts`, `pages/AdminPage.tsx` | covered (fidelity gate) |
| Mutation | `adminDeleteUserOrders` | `lib/graphql.ts`, `pages/AdminPage.tsx` | covered (fidelity gate) |
| Mutation | `adminDeleteUserCampaigns` | `lib/graphql.ts`, `pages/AdminPage.tsx` | covered (fidelity gate) |
| Mutation | `adminDeleteUserShares` | `lib/graphql.ts`, `pages/AdminPage.tsx` | covered (fidelity gate) |
| Mutation | `adminDeleteUserProfiles` | `lib/graphql.ts`, `pages/AdminPage.tsx` | covered (fidelity gate) |
| Mutation | `adminDeleteShare` | `lib/graphql.ts` | covered (fidelity gate) |
| Mutation | `createManagedCatalog` | `lib/graphql.ts`, `pages/AdminPage.tsx` | covered (fidelity gate) |
| Mutation | `createShowAndSellSlots` | `lib/showAndSellGraphql.ts`, `components/showSell/EventSlotsAndSignupsSection.tsx` | covered (fidelity gate) |
| Mutation | `deleteMyAccount` | `lib/graphql.ts`, `hooks/useAccountDeletion.ts` | covered (fidelity gate) |
| Mutation | `issueStockBatchToScout` | `lib/inventoryGraphql.ts` | covered (fidelity gate) |
| Mutation | `recordInventoryReceipts` | `lib/inventoryGraphql.ts` | covered (fidelity gate) |
