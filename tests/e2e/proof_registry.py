# cspell:ignore uncollided refinalizes
"""The frontend proof registry: machine-readable twin of docs/FRONTEND_HAPPY_PATH_PROOF.md.

Every authenticated/public route and every user-facing happy-path flow has one
:class:`Flow` entry here.  The registry is consumed by:

* ``scripts/emit_frontend_proof_summary.py`` — maps JUnit testcase results onto
  flows so the proof run emits per-flow PASS/FAIL evidence instead of a flat
  test list;
* ``tests/unit/test_frontend_proof_registry.py`` — the drift guard: it parses
  the real ``path="..."`` declarations out of ``frontend/src/AuthedRoutes.tsx``,
  ``frontend/src/App.tsx``, and ``frontend/src/pages/CampaignLayout.tsx`` and
  fails when the route inventory below diverges from the shipped router, so a
  new route can never land without a proof-matrix row.

Status vocabulary (same as the doc's legend):

* ``proven``   — an existing automated test asserts the flow's business
  outcome in a real browser (depth noted per flow);
* ``new``      — a test added by the proof lane (``tests/e2e/test_proof_*.py``);
  its live-run verification happens in the integrated environment;
* ``optional`` — runs only when explicitly opted in (an environment gate such
  as ``RUN_NATIVE_SIGNUP``); a SKIP in a default proof run is EXPECTED and
  must never fail the strict gate, so such flows stay out of the summarizer's
  ``NEVER_SKIP_FLOWS``;
* ``blocked``  — cannot be proven end-to-end with the current harness (the
  reason is recorded in ``notes``); partial coverage is called out per flow.

``tests`` entries are node-id matchers with exactly three accepted forms
(:func:`test_pattern_matches` is the single predicate, shared with the
summarizer and the offline drift guard, so the two can never diverge):

* ``file.py::test_name`` — the EXACT test function; a parameter suffix such
  as ``[chromium]`` is stripped from the node id before comparison, so a
  parametrized test matches its base name;
* ``file.py::`` — module wildcard: every test in that module;
* ``*`` — global wildcard: every test anywhere (:data:`GLOBAL_WILDCARD`).

Substrings and prefixes are NOT matchers.  ``...::test_create_unit`` claims
``test_create_unit`` only — never ``test_create_unit_invite``; the unanchored
substring matching this replaced let one flow silently absorb its neighbors'
results (the create_unit/create_order/catalog prefix class).  A flow is PASS
when no matched testcase failed, SKIP when all matched tests skipped, NO-RUN
when nothing matched.  A mix of passes and skips aggregates as PASS, so the
strict summary gate fails a never-skip flow on ANY skipped testcase
(tally-based), not just on an all-skipped SKIP verdict.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Lifecycle status of a flow's proof.
VALID_STATUSES: frozenset[str] = frozenset({"proven", "new", "optional", "blocked"})

#: The global wildcard pattern: every testcase in the run matches.
GLOBAL_WILDCARD: str = "*"


@dataclass(frozen=True)
class Flow:
    """One user-facing happy-path flow and its evidence mapping."""

    flow_id: str
    title: str
    domain: str
    routes: tuple[str, ...]
    tests: tuple[str, ...]
    status: str
    notes: str = ""


@dataclass(frozen=True)
class Route:
    """One shipped route and its proof coverage."""

    path: str
    auth: str  # "public" | "cognito" | "cognito+admin" | "api-key-token"
    covered_by: str  # flow ids (comma-separated) or "—"


# ---------------------------------------------------------------------------
# Route inventory — kept in lockstep with the router by the unit guard.
#
# ``covered_by`` is GENERATED DATA: the sorted, comma-separated ids of exactly
# the flows whose ``routes`` tuple cites the path.  The registry guard asserts
# that equality in BOTH directions, so a stale or bogus token (the old
# FLOW-INVENTORY / FLOW-UNIT-CAMPAIGN / FLOW-SS / FLOW-ORDERS class) fails CI
# instead of shipping a false coverage claim.  FLOW-PROOF-ROUTES appears only
# on the 22 routes REACHABILITY_PROOF_ROUTES lists — the ones the
# reachability file actually visits; every other route's claimants are the
# flows with real business-depth evidence for it.  The legacy
# /campaign-reports* redirects ship in the router, so they keep matrix rows
# (the drift guard parses every ``path="..."`` declaration, redirects
# included) with FLOW-REPORTS as their non-reachability claimant.
# ---------------------------------------------------------------------------

PUBLIC_ROUTES: tuple[Route, ...] = (
    Route("/", "public", "FLOW-MOBILE, FLOW-PROOF-ROUTES, FLOW-PUBLIC-01, FLOW-PUBLIC-04"),
    Route(
        "/login",
        "public",
        "FLOW-AUTH-01, FLOW-AUTH-02, FLOW-AUTH-03, FLOW-AUTH-07, FLOW-MOBILE, FLOW-PROOF-ROUTES",
    ),
    Route("/signup", "public", "FLOW-AUTH-04, FLOW-AUTH-09, FLOW-PROOF-ROUTES"),
    Route("/forgot-password", "public", "FLOW-AUTH-05, FLOW-PROOF-ROUTES"),
    Route("/privacy", "public", "FLOW-PROOF-ROUTES, FLOW-PUBLIC-02"),
    Route("/story", "public", "FLOW-PROOF-ROUTES, FLOW-PUBLIC-03"),
    # The public-order pair is proved live inside test_smoke_public_orders.py;
    # the reachability file deliberately does not re-seed that world (and so
    # claims neither route — see REACHABILITY_PROOF_ROUTES).
    Route("/o/:campaignId/:token", "api-key-token", "FLOW-AUTH-08, FLOW-PUBLIC-ORDERS"),
    Route("/r/:campaignId/:orderSuffix/:receiptToken", "api-key-token", "FLOW-PUBLIC-ORDERS"),
)

AUTHED_ROUTES: tuple[Route, ...] = (
    Route("/home", "cognito", "FLOW-AUTH-01, FLOW-HOME, FLOW-PROOF-ROUTES"),
    Route(
        "/scouts",
        "cognito",
        "FLOW-AUTH-08, FLOW-INVENTORY-02, FLOW-MOBILE, FLOW-PROFILES-01, FLOW-PROFILES-02, "
        "FLOW-PROFILES-04, FLOW-PROOF-ROUTES, FLOW-SHARE-02",
    ),
    Route(
        "/scouts/:profileId/campaigns",
        "cognito",
        "FLOW-CAMPAIGNS-01, FLOW-CAMPAIGNS-07, FLOW-PROOF-ROUTES, FLOW-SHARE-04, FLOW-SHARE-05",
    ),
    Route(
        "/scouts/:profileId/manage",
        "cognito",
        "FLOW-INVITE-UI, FLOW-PROFILES-03, FLOW-PROFILES-05, FLOW-SHARE-01, FLOW-SHARE-03",
    ),
    Route("/scouts/:profileId/campaigns/:campaignId/*", "cognito", "FLOW-CAMPAIGN-TABS, FLOW-CAMPAIGNS-03"),
    Route("/settings", "cognito", "FLOW-PROOF-ROUTES, FLOW-SETTINGS"),
    Route(
        "/account/settings",
        "cognito",
        "FLOW-ADMIN-06, FLOW-AUTH-06, FLOW-PROOF-ROUTES, FLOW-USER-SETTINGS",
    ),
    Route(
        "/catalogs",
        "cognito",
        "FLOW-CATALOGS-01, FLOW-CATALOGS-02, FLOW-CATALOGS-03, FLOW-CATALOGS-04, FLOW-CATALOGS-05, "
        "FLOW-CATALOGS-06, FLOW-CATALOGS-07, FLOW-CATALOGS-08, FLOW-PROOF-ROUTES",
    ),
    Route("/catalogs/:catalogId/preview", "cognito", "FLOW-CATALOGS-09, FLOW-PROOF-ROUTES"),
    Route("/campaign-reports", "cognito", "FLOW-REPORTS"),
    Route("/campaign-reports/scout", "cognito", "FLOW-REPORTS"),
    Route("/campaign-reports/:mode", "cognito", "FLOW-REPORTS"),
    Route("/campaign-reports/unit/:unitId/:unitCampaignId", "cognito", "FLOW-REPORTS"),
    Route("/payment-methods", "cognito", "FLOW-PAYMENTS, FLOW-PROOF-ROUTES"),
    Route(
        "/units",
        "cognito",
        "FLOW-PROOF-ROUTES, FLOW-UNITS-01, FLOW-UNITS-02, FLOW-UNITS-10, FLOW-UNITS-11",
    ),
    Route(
        "/units/:unitId",
        "cognito",
        "FLOW-INVENTORY-01, FLOW-PROOF-SEED, FLOW-SS-01, FLOW-UNIT-PAYMENTS, FLOW-UNITS-02, FLOW-UNITS-03, "
        "FLOW-UNITS-04, FLOW-UNITS-08, FLOW-UNITS-09, FLOW-UNITS-12, FLOW-UNITS-15",
    ),
    Route(
        "/units/:unitId/:tab",
        "cognito",
        "FLOW-INVENTORY-01, FLOW-PROOF-SEED, FLOW-SS-01, FLOW-UNIT-PAYMENTS, FLOW-UNITS-03, FLOW-UNITS-04, "
        "FLOW-UNITS-09, FLOW-UNITS-12, FLOW-UNITS-15",
    ),
    Route("/units/:unitId/reports/:unitCampaignId", "cognito", "FLOW-REPORTS, FLOW-SS-10"),
    Route(
        "/units/:unitId/campaigns/:unitCampaignId",
        "cognito",
        "FLOW-CONTROLS, FLOW-INVENTORY-04, FLOW-INVENTORY-05, FLOW-INVENTORY-06, FLOW-INVENTORY-07, "
        "FLOW-INVENTORY-08, FLOW-INVENTORY-09, FLOW-INVENTORY-10, FLOW-INVENTORY-11, FLOW-INVENTORY-12, "
        "FLOW-OVERLAP, FLOW-PROOF-SEED, FLOW-SS-10, FLOW-SS-12, FLOW-SS-14, FLOW-UNIT-STOCK",
    ),
    Route(
        "/units/:unitId/campaigns/:unitCampaignId/:tab",
        "cognito",
        "FLOW-CONTROLS, FLOW-INVENTORY-04, FLOW-INVENTORY-05, FLOW-INVENTORY-06, FLOW-INVENTORY-07, "
        "FLOW-INVENTORY-08, FLOW-INVENTORY-10, FLOW-INVENTORY-11, FLOW-INVENTORY-12, FLOW-OVERLAP, "
        "FLOW-PROOF-SEED, FLOW-SS-10, FLOW-SS-12, FLOW-SS-14, FLOW-UNIT-STOCK",
    ),
    Route(
        "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",
        "cognito",
        "FLOW-SS-03, FLOW-SS-04, FLOW-SS-05, FLOW-SS-06, FLOW-SS-07, FLOW-SS-08, FLOW-SS-09, FLOW-SS-11, "
        "FLOW-SS-13, FLOW-SS-14",
    ),
    Route(
        "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab",
        "cognito",
        "FLOW-SS-04, FLOW-SS-05, FLOW-SS-06, FLOW-SS-07, FLOW-SS-08, FLOW-SS-09, FLOW-SS-11, FLOW-SS-14",
    ),
    Route("/show-sells", "cognito", "FLOW-PROOF-ROUTES, FLOW-SS-04"),
    Route("/show-sells/:showAndSellId", "cognito", "FLOW-SS-04"),
    Route("/show-sells/:showAndSellId/booth-sheet", "cognito", "FLOW-SS-04"),
    Route(
        "/join",
        "cognito",
        "FLOW-INVENTORY-03, FLOW-PROOF-ROUTES, FLOW-SS-02, FLOW-UNITS-13, FLOW-UNITS-14",
    ),
    Route(
        "/join/:code",
        "cognito",
        "FLOW-INVENTORY-03, FLOW-SS-02, FLOW-UNITS-13, FLOW-UNITS-14",
    ),
    Route(
        "/accept-invite",
        "cognito",
        "FLOW-PROOF-ROUTES, FLOW-SHARE-01, FLOW-UNITS-05, FLOW-UNITS-06, FLOW-UNITS-07, FLOW-UNITS-16",
    ),
    Route("/accept-invite/:mode", "cognito", "FLOW-UNITS-05, FLOW-UNITS-16"),
    Route("/accept-invite/:mode/:code", "cognito", "FLOW-UNITS-05, FLOW-UNITS-16"),
    Route("/create-campaign", "cognito", "FLOW-CAMPAIGNS-02, FLOW-PROOF-ROUTES"),
    Route("/admin", "cognito+admin", "FLOW-ADMIN, FLOW-PROOF-ROUTES"),
    Route("/admin/user-data/:accountId", "cognito+admin", "FLOW-ADMIN-05, FLOW-PROOF-ROUTES"),
)

#: Nested CampaignLayout routes (relative ``path=`` declarations under
#: ``/scouts/:profileId/campaigns/:campaignId``), prefixed here for the matrix.
NESTED_CAMPAIGN_ROUTES: tuple[Route, ...] = (
    Route(
        "/scouts/:profileId/campaigns/:campaignId/orders",
        "cognito",
        "FLOW-CAMPAIGN-TABS, FLOW-ORDERS-04, FLOW-ORDERS-06",
    ),
    Route(
        "/scouts/:profileId/campaigns/:campaignId/orders/new",
        "cognito",
        "FLOW-ORDERS-01, FLOW-ORDERS-02, FLOW-ORDERS-03",
    ),
    Route("/scouts/:profileId/campaigns/:campaignId/orders/:orderId/edit", "cognito", "FLOW-ORDERS-05"),
    Route("/scouts/:profileId/campaigns/:campaignId/summary", "cognito", "FLOW-CAMPAIGN-TABS"),
    Route("/scouts/:profileId/campaigns/:campaignId/reports", "cognito", "FLOW-CAMPAIGN-TABS, FLOW-REPORTS"),
    Route(
        "/scouts/:profileId/campaigns/:campaignId/settings",
        "cognito",
        "FLOW-CAMPAIGNS-04, FLOW-CAMPAIGNS-05, FLOW-CAMPAIGNS-06, FLOW-CAMPAIGN-TABS",
    ),
)

#: The catch-all ``*`` route redirects to ``/`` (App.tsx and AuthedRoutes.tsx).
CATCH_ALL_ROUTE = Route("*", "public", "FLOW-PROOF-ROUTES")

ALL_ROUTES: tuple[Route, ...] = PUBLIC_ROUTES + AUTHED_ROUTES + NESTED_CAMPAIGN_ROUTES + (CATCH_ALL_ROUTE,)

#: The routes ``test_proof_route_reachability.py`` actually visits — the
#: complete inventory of that file's navigation targets (22 entries, the
#: catch-all included).  FLOW-PROOF-ROUTES claims ONLY these: a reachability
#: claim for a route the file never visits would be a false proof.  The
#: public-order /o/ and /r/ pair, the seeded unit-campaign surfaces, the
#: nested campaign tabs, and the legacy /campaign-reports* redirects (they
#: render no page of their own — they redirect into /units and /scouts) are
#: deliberately left to their deep flows — the registry guard requires every
#: real route except the catch-all to be claimed by at least one
#: NON-reachability flow.
REACHABILITY_PROOF_ROUTES: tuple[str, ...] = (
    "/",
    "/login",
    "/signup",
    "/forgot-password",
    "/privacy",
    "/story",
    "*",
    "/home",
    "/scouts",
    "/scouts/:profileId/campaigns",
    "/settings",
    "/account/settings",
    "/catalogs",
    "/catalogs/:catalogId/preview",
    "/payment-methods",
    "/units",
    "/show-sells",
    "/join",
    "/accept-invite",
    "/create-campaign",
    "/admin",
    "/admin/user-data/:accountId",
)


# ---------------------------------------------------------------------------
# Flow inventory — the proof matrix, one entry per happy path.
# ---------------------------------------------------------------------------

FLOWS: tuple[Flow, ...] = (
    # -- Auth & account lifecycle -----------------------------------------
    Flow(
        "FLOW-AUTH-01",
        "Sign in with valid credentials reaches the app",
        "auth",
        ("/login", "/home"),
        ("test_smoke_auth.py::test_login_success",),
        "proven",
        "Full Cognito login incl. TOTP challenge answer (utils/totp.py); every authenticated test re-exercises it via RoleAuthCache.",
    ),
    Flow(
        "FLOW-AUTH-02",
        "Invalid credentials are rejected without leaking account state",
        "auth",
        ("/login",),
        ("test_smoke_auth.py::test_login_invalid_credentials",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-AUTH-03",
        "Sign out clears the session",
        "auth",
        ("/login",),
        ("test_smoke_auth.py::test_logout",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-AUTH-04",
        "Signup page renders and a confirmed smoke user signs in from it",
        "auth",
        ("/signup",),
        (
            "test_smoke_signup.py::test_signup_ui_renders",
            "test_smoke_signup.py::test_signup_completes_after_backend_confirmation",
        ),
        "proven",
        "Render+link proof: the signup form renders without submitting to Cognito, and the pre-provisioned "
        "confirmed smoke user (TEST_SMOKE_*) signs in from the signup page's Sign In link. Native signup "
        "SUBMISSION is a separate opt-in flow (FLOW-AUTH-09): keeping the RUN_NATIVE_SIGNUP-gated test out of "
        "this row is what lets it PASS honestly — it used to ride here, and its default skip was invisible "
        "inside a partial-skip PASS. smoke+ users are purged by the conftest pre/post-suite cleanup.",
    ),
    Flow(
        "FLOW-AUTH-05",
        "Forgot-password code request reaches the code-sent confirmation state",
        "auth",
        ("/forgot-password",),
        ("test_smoke_forgot_pwd.py::test_forgot_password_code_request_reaches_confirmation",),
        "new",
        "Browser-proven REQUEST half (existing-account email → Send Reset Code → anti-enumeration success alert + confirmation step), replacing the render-only placeholder skipped pending #117. Completion (code + new password) stays blocked per #117 — needs an inbox; never claimed. One Cognito email per run (quota note in the test).",
    ),
    Flow(
        "FLOW-AUTH-06",
        "Password change after sign-in",
        "auth",
        ("/account/settings",),
        ("test_smoke_pass_change.py::test_password_change_flow",),
        "new",
        "Browser-proven on a per-run throwaway Cognito user (admin_create_user + SUPPRESS, deleted in finally; smoke+ conftest sweep is the backstop): sign in → settings Change Password → success alert → old password rejected at login → new password signs in. Never touches shared TEST_* identities; no email sent or read. Replaces the owner-based test skipped under #117 (identity-risk, not flow-defect).",
    ),
    Flow(
        "FLOW-AUTH-07",
        "TOTP MFA challenge on sign-in",
        "auth",
        ("/login",),
        ("test_smoke_auth.py::test_login_success",),
        "proven",
        "Implicit-but-mandatory: the mapped test (and every authenticated test) logs in through utils/totp.py — LoginPage.answer_totp_challenge fails the run when the challenge is not answered; test users are TOTP-provisioned by scripts/create-test-users.sh / create-ephemeral-test-users.sh.",
    ),
    Flow(
        "FLOW-AUTH-08",
        "Auth boundary: anonymous redirect + API-key cannot reach Cognito-only fields",
        "auth",
        ("/scouts", "/o/:campaignId/:token"),
        ("test_smoke_auth_boundary.py::",),
        "proven",
        "6 tests incl. the parameterized public-API-key rejection matrix.",
    ),
    Flow(
        "FLOW-AUTH-09",
        "Native signup submission reaches the Cognito verification prompt (opt-in)",
        "auth",
        ("/signup",),
        ("test_smoke_signup.py::test_signup_shows_verification_prompt",),
        "optional",
        "Opt-in by design: a native signup burns the account's 50-emails/day Cognito quota, so the test sits "
        "behind RUN_NATIVE_SIGNUP=1 and pytest.skip()s when the variable is unset. A SKIP of this flow is "
        "EXPECTED in a default proof run and never fails the strict gate (deliberately absent from "
        "NEVER_SKIP_FLOWS — the quota-exhaustion skip the test itself reports carries the same verdict). "
        "When opted in, a FAIL is real evidence; the throwaway user is admin-deleted in the test's finally.",
    ),
    # -- Scout profiles & sharing ------------------------------------------
    Flow(
        "FLOW-PROFILES-01",
        "Owned profile visible after login",
        "profiles",
        ("/scouts",),
        ("test_smoke_profile.py::test_profile_visible_after_login",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-PROFILES-02",
        "Create profile via UI dialog",
        "profiles",
        ("/scouts",),
        ("test_smoke_profile.py::test_create_profile_via_ui",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-PROFILES-03",
        "Rename profile",
        "profiles",
        ("/scouts/:profileId/manage",),
        ("test_smoke_profile.py::test_rename_profile",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-PROFILES-04",
        "Delete profile",
        "profiles",
        ("/scouts",),
        ("test_smoke_profile.py::test_delete_profile",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-PROFILES-05",
        "Transfer profile ownership (UI + completion)",
        "profiles",
        ("/scouts/:profileId/manage",),
        (
            "test_smoke_profile.py::test_transfer_ownership_ui",
            "test_smoke_profile.py::test_complete_ownership_transfer",
        ),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SHARE-01",
        "Create READ invite and accept it",
        "sharing",
        ("/scouts/:profileId/manage", "/accept-invite"),
        ("test_smoke_sharing.py::test_create_invite", "test_smoke_sharing.py::test_accept_share"),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SHARE-02",
        "Shared profile visible to contributor",
        "sharing",
        ("/scouts",),
        ("test_smoke_sharing.py::test_shared_profile_visible_to_contributor",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SHARE-03",
        "Revoke share",
        "sharing",
        ("/scouts/:profileId/manage",),
        ("test_smoke_sharing.py::test_revoke_share",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SHARE-04",
        "READ-only share cannot modify",
        "sharing",
        ("/scouts/:profileId/campaigns",),
        ("test_smoke_sharing.py::test_readonly_share_cannot_modify",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SHARE-05",
        "WRITE share contributor can create order",
        "sharing",
        ("/scouts/:profileId/campaigns",),
        ("test_smoke_sharing.py::test_write_share_contributor_can_create_order",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVITE-UI",
        "Write/Generate Invite controls are visible, enabled, clickable",
        "sharing",
        ("/scouts/:profileId/manage",),
        (
            "test_proof_controls_actionable.py::test_proof_share_invite_controls_actionable_desktop",
            "test_proof_controls_actionable.py::test_proof_share_invite_controls_actionable_mobile",
            "test_smoke_sharing.py::test_invite_permission_controls_and_readonly_invite",
        ),
        "new",
        "Geometry-level proof of the reported 'broken Write/Generate Invite controls' class; desktop + mobile. Share-lane regression test (592803ad) adds the full controls + create + delete lifecycle on the real UI.",
    ),
    # -- Campaigns ----------------------------------------------------------
    Flow(
        "FLOW-CAMPAIGNS-01",
        "Campaign list renders per profile",
        "campaigns",
        ("/scouts/:profileId/campaigns",),
        ("test_smoke_campaign.py::test_campaign_list_visible",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CAMPAIGNS-02",
        "Create campaign with catalog",
        "campaigns",
        ("/create-campaign",),
        ("test_smoke_campaign.py::test_create_campaign", "test_smoke_campaign.py::test_catalog_selected_in_campaign"),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CAMPAIGNS-03",
        "View campaign detail",
        "campaigns",
        ("/scouts/:profileId/campaigns/:campaignId/*",),
        ("test_smoke_campaign.py::test_view_campaign_detail",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CAMPAIGNS-04",
        "Edit campaign (fields + dates)",
        "campaigns",
        ("/scouts/:profileId/campaigns/:campaignId/settings",),
        ("test_smoke_campaign.py::test_edit_campaign", "test_smoke_campaign.py::test_edit_campaign_dates"),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CAMPAIGNS-05",
        "Re-select campaign catalog",
        "campaigns",
        ("/scouts/:profileId/campaigns/:campaignId/settings",),
        ("test_smoke_campaign.py::test_reselect_campaign_catalog",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CAMPAIGNS-06",
        "Toggle campaign active",
        "campaigns",
        ("/scouts/:profileId/campaigns/:campaignId/settings",),
        ("test_smoke_campaign.py::test_toggle_campaign_active",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CAMPAIGNS-07",
        "Delete campaign",
        "campaigns",
        ("/scouts/:profileId/campaigns",),
        ("test_smoke_campaign.py::test_delete_campaign",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CAMPAIGN-TABS",
        "Campaign tab surfaces (orders/summary/reports/settings)",
        "campaigns",
        (
            "/scouts/:profileId/campaigns/:campaignId/*",
            "/scouts/:profileId/campaigns/:campaignId/orders",
            "/scouts/:profileId/campaigns/:campaignId/summary",
            "/scouts/:profileId/campaigns/:campaignId/reports",
            "/scouts/:profileId/campaigns/:campaignId/settings",
        ),
        ("test_smoke_campaign_tabs.py::",),
        "proven",
        "Tab surfaces render-level; orders depth lives in FLOW-ORDERS, reports depth in FLOW-REPORTS. The "
        "nested tab routes are cited explicitly (not only via the wildcard parent) so every shipped route "
        "has a non-reachability claimant — the registry guard's two-way covered_by equality depends on it.",
    ),
    # -- Orders --------------------------------------------------------------
    Flow(
        "FLOW-ORDERS-01",
        "Create order (full form with money)",
        "orders",
        ("/scouts/:profileId/campaigns/:campaignId/orders/new",),
        ("test_smoke_order.py::test_create_order", "test_smoke_order.py::test_full_form_order_lifecycle_with_money"),
        "proven",
        "",
    ),
    Flow(
        "FLOW-ORDERS-02",
        "Create order without phone",
        "orders",
        ("/scouts/:profileId/campaigns/:campaignId/orders/new",),
        ("test_smoke_order.py::test_create_order_without_phone",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-ORDERS-03",
        "Invalid phone preserves form state",
        "orders",
        ("/scouts/:profileId/campaigns/:campaignId/orders/new",),
        ("test_smoke_order.py::test_invalid_phone_preserves_form",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-ORDERS-04",
        "Order appears in list",
        "orders",
        ("/scouts/:profileId/campaigns/:campaignId/orders",),
        ("test_smoke_order.py::test_order_appears_in_list",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-ORDERS-05",
        "Edit order",
        "orders",
        ("/scouts/:profileId/campaigns/:campaignId/orders/:orderId/edit",),
        ("test_smoke_order.py::test_edit_order",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-ORDERS-06",
        "Delete order",
        "orders",
        ("/scouts/:profileId/campaigns/:campaignId/orders",),
        ("test_smoke_order.py::test_delete_order",),
        "proven",
        "",
    ),
    # -- Catalogs & products ---------------------------------------------------
    Flow(
        "FLOW-CATALOGS-01",
        "Catalogs page renders",
        "catalogs",
        ("/catalogs",),
        ("test_smoke_catalogs.py::test_catalogs_page_loads",),
        "proven",
        "Render-level; CRUD depth below.",
    ),
    Flow(
        "FLOW-CATALOGS-02",
        "Create catalog",
        "catalogs",
        ("/catalogs",),
        ("test_smoke_catalogs.py::test_create_catalog",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CATALOGS-03",
        "Edit catalog",
        "catalogs",
        ("/catalogs",),
        ("test_smoke_catalogs.py::test_edit_catalog",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CATALOGS-04",
        "Delete catalog",
        "catalogs",
        ("/catalogs",),
        ("test_smoke_catalogs.py::test_delete_catalog",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CATALOGS-05",
        "Managed catalogs tab renders",
        "catalogs",
        ("/catalogs",),
        ("test_smoke_catalogs.py::test_managed_catalogs_tab_loads",),
        "proven",
        "Render-level; admin CRUD covered by FLOW-ADMIN-03.",
    ),
    Flow(
        "FLOW-CATALOGS-06",
        "Create catalog with multiple products",
        "catalogs",
        ("/catalogs",),
        ("test_smoke_catalogs.py::test_create_catalog_with_multiple_products",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CATALOGS-07",
        "Edit catalog product",
        "catalogs",
        ("/catalogs",),
        ("test_smoke_catalogs.py::test_edit_catalog_product",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CATALOGS-08",
        "Remove catalog product",
        "catalogs",
        ("/catalogs",),
        ("test_smoke_catalogs.py::test_remove_catalog_product",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CATALOGS-09",
        "Catalog preview page",
        "catalogs",
        ("/catalogs/:catalogId/preview",),
        ("test_smoke_catalogs.py::test_catalog_preview_page",),
        "proven",
        "",
    ),
    # -- Payment methods (seller scope) -----------------------------------------
    Flow(
        "FLOW-PAYMENTS",
        "Payment methods CRUD + QR upload",
        "payments",
        ("/payment-methods",),
        ("test_smoke_payment_methods.py::",),
        "proven",
        "6 tests: load, add, delete, rename, QR upload+delete, built-in read-only.",
    ),
    # -- Units, invites, campaigns, join ------------------------------------------
    Flow(
        "FLOW-UNITS-01",
        "Units page renders create/redeem actions",
        "units",
        ("/units",),
        ("test_smoke_unit_onboarding.py::test_units_page_loads",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-02",
        "Create unit (identity + sole admin)",
        "units",
        ("/units", "/units/:unitId"),
        ("test_smoke_unit_onboarding.py::test_create_unit",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-03",
        "Edit unit display name",
        "units",
        ("/units/:unitId", "/units/:unitId/:tab"),
        ("test_smoke_unit_onboarding.py::test_edit_unit_display_name",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-04",
        "Create 16-char unit invite with expiry",
        "units",
        ("/units/:unitId", "/units/:unitId/:tab"),
        ("test_smoke_unit_onboarding.py::test_create_unit_invite",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-05",
        "Redeem unit invite (contributor becomes admin)",
        "units",
        ("/accept-invite", "/accept-invite/:mode", "/accept-invite/:mode/:code"),
        ("test_smoke_unit_onboarding.py::test_contributor_redeems_unit_invite",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-06",
        "Consumed invite rejected",
        "units",
        ("/accept-invite",),
        ("test_smoke_unit_onboarding.py::test_readonly_cannot_redeem_consumed_invite",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-07",
        "Revoked invite rejected",
        "units",
        ("/accept-invite",),
        ("test_smoke_unit_onboarding.py::test_revoked_invite_cannot_be_redeemed",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-08",
        "Cross-tenant unit access denied",
        "units",
        ("/units/:unitId",),
        ("test_smoke_unit_onboarding.py::test_cross_tenant_unit_access_denied",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-09",
        "Sole admin cannot revoke own grant",
        "units",
        ("/units/:unitId", "/units/:unitId/:tab"),
        ("test_smoke_unit_onboarding.py::test_sole_admin_cannot_revoke_own_grant",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-10",
        "Duplicate unit metadata warns",
        "units",
        ("/units",),
        ("test_smoke_unit_onboarding.py::test_duplicate_unit_metadata_warns",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-11",
        "Same number + different city creates cleanly",
        "units",
        ("/units",),
        ("test_smoke_unit_onboarding.py::test_same_number_different_city_creates_cleanly",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-12",
        "Unit campaign exposes join code",
        "units",
        ("/units/:unitId", "/units/:unitId/:tab"),
        (
            "test_smoke_unit_onboarding.py::test_create_unit_campaign_and_join_code",
            "test_smoke_unit_campaign_join.py::test_owner_creates_unit_and_campaign",
        ),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-13",
        "Join unit campaign via code + remove membership",
        "units",
        ("/join", "/join/:code"),
        (
            "test_smoke_unit_onboarding.py::test_join_unit_campaign_membership_and_removal",
            "test_smoke_unit_campaign_join.py::test_membership_persists_after_hard_reload",
        ),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNITS-14",
        "Join unit campaign WITHOUT an existing seller campaign (one-click provision-or-select)",
        "units",
        ("/join", "/join/:code"),
        (
            "test_proof_controls_actionable.py::test_proof_join_unit_campaign_without_seller_campaign",
            "test_smoke_unit_campaign_join.py::test_scout_without_campaign_joins_with_one_click",
        ),
        "new",
        "Reported defect: /join dead-ended on 'This profile has no campaigns yet.' Product correction: the seller campaign is no longer a client decision — the join page shows the unit campaign, one Scout-profile pick, and a single Join Campaign action; joinUnitCampaign provisions or selects the profile's seller campaign server-side (deterministic, idempotent, inside the membership transaction). Tests drive the one-click path with zero-campaign actors; the page carries no campaign picker or create-campaign prompt. Lane-2 smoke adds the functional counterpart.",
    ),
    Flow(
        "FLOW-UNITS-15",
        "Unit join QR is present in the Join Invite presentation",
        "units",
        ("/units/:unitId", "/units/:unitId/:tab"),
        (
            "test_proof_controls_actionable.py::test_proof_unit_join_qr_present",
            "test_smoke_unit_campaign_join.py::test_join_invite_dialog_shows_qr_code_and_copy_actions",
        ),
        "new",
        "Reported defect: join code is copy-text only, no scannable QR. Fixed in integrated parent 9671278f: the row's Join Invite dialog presents an alt-identified QR (PNG data URL) plus the visible join code and the canonical /join/:code URL. Test proves the control actionable and the dialog content. Lane-2 smoke adds the clipboard round-trip evidence.",
    ),
    Flow(
        "FLOW-UNITS-16",
        "Accept Invite offers all three invite kinds with actionable mode forms",
        "units",
        ("/accept-invite", "/accept-invite/:mode", "/accept-invite/:mode/:code"),
        (
            "test_proof_controls_actionable.py::test_proof_accept_invite_modes_actionable_desktop",
            "test_proof_controls_actionable.py::test_proof_accept_invite_modes_actionable_mobile",
            "test_smoke_unit_campaign_join.py::test_accept_unit_campaign_invite_from_accept_invite_page",
        ),
        "new",
        "Reported defect: no Unit Campaign option on Accept Invite. Fixed in integrated parent 9671278f: third toggle (Unit Campaign Invite, /accept-invite/unit-campaign mode) renders the shared join workflow. Test asserts all three toggles + unit-mode form + unit-campaign-mode join UI actionable, desktop + mobile; the lane-2 smoke completes a real join through the page.",
    ),
    # -- Unit campaign detail: inventory, custody, fulfillment -----------------------
    Flow(
        "FLOW-INVENTORY-01",
        "Seed catalog/unit/campaigns for inventory world",
        "inventory",
        ("/units/:unitId", "/units/:unitId/:tab"),
        ("test_smoke_custody_and_fulfillment.py::test_seed_catalog_unit_and_campaigns",),
        "proven",
        "Module seeding step.",
    ),
    Flow(
        "FLOW-INVENTORY-02",
        "Create scout profiles and campaigns",
        "inventory",
        ("/scouts",),
        ("test_smoke_custody_and_fulfillment.py::test_create_scout_profiles_and_campaigns",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVENTORY-03",
        "Scouts join unit campaigns",
        "inventory",
        ("/join", "/join/:code"),
        ("test_smoke_custody_and_fulfillment.py::test_scouts_join_unit_campaigns",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVENTORY-04",
        "Receipt raises all kernel metrics",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        ("test_smoke_custody_and_fulfillment.py::test_receipt_raises_all_kernel_metrics",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVENTORY-05",
        "Issue to scout moves stock to custody",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        ("test_smoke_custody_and_fulfillment.py::test_issue_to_scout_moves_stock_to_custody",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVENTORY-06",
        "More issues and partial return",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        ("test_smoke_custody_and_fulfillment.py::test_more_issues_and_partial_return",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVENTORY-07",
        "Order card is PII-redacted",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        ("test_smoke_custody_and_fulfillment.py::test_order_card_is_pii_redacted",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVENTORY-08",
        "Council planning balances",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        ("test_smoke_custody_and_fulfillment.py::test_council_planning_balances",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVENTORY-09",
        "Council need basis switch",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId",),
        ("test_smoke_custody_and_fulfillment.py::test_casey_switches_council_need_basis",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVENTORY-10",
        "After-assignments basis for owner",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        ("test_smoke_custody_and_fulfillment.py::test_owner_sees_after_assignments_basis",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVENTORY-11",
        "Fulfill from kernel stock draws the kernel",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        ("test_smoke_custody_and_fulfillment.py::test_fulfill_from_kernel_stock_draws_the_kernel",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-INVENTORY-12",
        "Fulfill from council direct leaves kernel",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        ("test_smoke_custody_and_fulfillment.py::test_fulfill_from_council_direct_leaves_kernel",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-UNIT-STOCK",
        "Opening receipt + adjustments + movement history + second admin",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        (
            "test_smoke_unit_payments_and_stock.py::test_record_opening_receipt",
            "test_smoke_unit_payments_and_stock.py::test_adjust_stock_up_and_down",
            "test_smoke_unit_payments_and_stock.py::test_movement_history_records_receipts_and_adjustments",
            "test_smoke_unit_payments_and_stock.py::test_second_admin_records_receipt_with_distinct_actor",
        ),
        "proven",
        "",
    ),
    Flow(
        "FLOW-CONTROLS",
        "Inventory row actions are visible/enabled/clickable (desktop + mobile)",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        (
            "test_proof_controls_actionable.py::test_proof_inventory_actions_actionable_desktop",
            "test_proof_controls_actionable.py::test_proof_inventory_actions_actionable_mobile",
        ),
        "new",
        "Reported defect: overlapping inventory actions. Functional tests click the buttons but never proved they were unobscured/uncollided. Regression guard: green proves the fix holds; red is regression evidence.",
    ),
    Flow(
        "FLOW-OVERLAP",
        "Inventory action buttons do not overlap (desktop + mobile)",
        "inventory",
        ("/units/:unitId/campaigns/:unitCampaignId", "/units/:unitId/campaigns/:unitCampaignId/:tab"),
        (
            "test_proof_layout_no_overlap.py::test_proof_inventory_row_actions_no_overlap_desktop",
            "test_proof_layout_no_overlap.py::test_proof_inventory_row_actions_no_overlap_mobile",
            "test_smoke_ui_remediation.py::test_inventory_position_actions_never_overlap",
        ),
        "new",
        "Bounding-box proof of the reported overlapping-inventory-actions screenshot. Remediation lane (80a03669) fixed InventoryPositionsSection; its smoke test adds geometric non-overlap evidence at wide + narrow viewports.",
    ),
    # -- Unit payment methods ---------------------------------------------------------
    Flow(
        "FLOW-UNIT-PAYMENTS",
        "Unit payment methods: built-ins, named methods, QR, shared across admins",
        "unit-payments",
        ("/units/:unitId", "/units/:unitId/:tab"),
        (
            "test_smoke_unit_payments_and_stock.py::test_create_unit_for_payments",
            "test_smoke_unit_payments_and_stock.py::test_builtin_payment_methods_present",
            "test_smoke_unit_payments_and_stock.py::test_add_named_methods_with_and_without_qr",
            "test_smoke_unit_payments_and_stock.py::test_owner_invites_second_admin",
            "test_smoke_unit_payments_and_stock.py::test_second_admin_sees_shared_methods",
            "test_smoke_unit_payments_and_stock.py::test_seed_stock_catalog_and_campaign",
        ),
        "proven",
        "",
    ),
    # -- Show & Sell -------------------------------------------------------------------
    Flow(
        "FLOW-SS-01",
        "Seed catalog/unit/campaign/timezone for Show & Sell",
        "show-sell",
        ("/units/:unitId", "/units/:unitId/:tab"),
        (
            "test_smoke_show_sell_schedule_and_ics.py::test_seed_catalog_unit_and_campaign",
            "test_smoke_ui_remediation.py::test_seed_catalog_unit_and_campaign",
        ),
        "proven",
        "Module seeding step.",
    ),
    Flow(
        "FLOW-SS-02",
        "Scout joins unit campaign (ACTIVE roster)",
        "show-sell",
        ("/join", "/join/:code"),
        (
            "test_smoke_show_sell_schedule_and_ics.py::test_scout_joins_unit_campaign",
            "test_smoke_ui_remediation.py::test_scout_joins_unit_campaign",
        ),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SS-03",
        "Allocation warning + over-assignment help toggle",
        "show-sell",
        ("/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",),
        ("test_smoke_show_sell_schedule_and_ics.py::test_allocation_warning_and_help_toggle",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SS-04",
        "Slots, capacity, signups, and ICS download",
        "show-sell",
        (
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab",
            "/show-sells",
            "/show-sells/:showAndSellId",
            "/show-sells/:showAndSellId/booth-sheet",
        ),
        ("test_smoke_show_sell_schedule_and_ics.py::test_slots_capacity_and_signup_ics",),
        "proven",
        "Also proves the /show-sells parent hub (the retired opportunities route's successor), "
        "now including the unit-admin scheduling surface — the *Schedule Show & Sell* header "
        "action and the *Manage Event* card action — alongside the participant signups, ICS "
        "parsing (the calendar carries the booth-sheet URL + Booth Sales Sheet (PDF) "
        "reference), the detail view's Download Booth PDF export, and the "
        "/show-sells/:showAndSellId/booth-sheet deep-link card.",
    ),
    Flow(
        "FLOW-SS-05",
        "Reschedule event & pre-start cancellation",
        "show-sell",
        (
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab",
        ),
        ("test_smoke_show_sell_schedule_and_ics.py::test_reschedule_and_pre_start_cancellation",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SS-06",
        "Sale with time worked → finalize → auto reduction",
        "show-sell",
        (
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab",
        ),
        (
            "test_smoke_show_sell_sales_and_finalize.py::test_morning_sale_time_worked_finalize_and_afternoon_auto_reduction",
        ),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SS-07",
        "Other payments, printable sheets, and cash reconciliation",
        "show-sell",
        (
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab",
        ),
        (
            "test_smoke_show_sell_sales_and_finalize.py::test_sales_other_payments_printable_sheets_and_cash_reconciliation",
        ),
        "proven",
        "Three nameless Walk-up sales recorded through the rebuilt Quick Entry "
        "grids — two as real split payments; printable-sheet content asserted "
        "in-browser (PRINT-02/03 anchors); the dialog's Download Booth PDF "
        "action exports the landscape PDF.",
    ),
    Flow(
        "FLOW-SS-08",
        "Whole-event pool payment snapshot + rounding cent block",
        "show-sell",
        (
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab",
        ),
        ("test_smoke_show_sell_sales_and_finalize.py::test_whole_event_pool_payment_snapshot_and_rounding_cent_block",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SS-09",
        "Reopen suspends credit, preserves stock, refinalizes",
        "show-sell",
        (
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab",
        ),
        ("test_smoke_show_sell_sales_and_finalize.py::test_reopen_suspends_credit_preserves_stock_and_refinalizes",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-SS-10",
        "Inventory list, council needs, and exports",
        "reports",
        (
            "/units/:unitId/campaigns/:unitCampaignId",
            "/units/:unitId/campaigns/:unitCampaignId/:tab",
            "/units/:unitId/reports/:unitCampaignId",
        ),
        ("test_smoke_browser_reports.py::test_ss_sm_10_inventory_list_council_needs_and_exports",),
        "proven",
        "The inventory report surface lives under the unit's Reports tab "
        "(/units/:unitId/reports/:unitCampaignId — bare campaign UUID segment) since the "
        "CampaignReportsPage retirement; the unit-campaign rows stay cited as the surfaces "
        "the story's seeding drives.",
    ),
    Flow(
        "FLOW-SS-11",
        "Add Slot is actionable on an ACTIVE event",
        "show-sell",
        (
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab",
        ),
        (
            "test_proof_controls_actionable.py::test_proof_add_slot_actionable_on_active_event",
            "test_smoke_ui_remediation.py::test_active_event_slot_management",
            "test_smoke_ui_remediation.py::test_unlabelled_slot_identity_survives_reload",
            "test_smoke_ui_remediation.py::test_cancelled_event_is_locked",
            "test_smoke_ui_remediation.py::test_finalized_event_is_locked",
        ),
        "new",
        "Reported defect: no Add Slot on ACTIVE events (isScheduled gates the button to SCHEDULED). Test creates a now-ACTIVE event (minute-precision start) — no waiting. Remediation lane (80a03669) landed the §4.3 fix (backend require_not_locked + UI); its smoke module adds the full ACTIVE lifecycle plus the CANCELLED/FINALIZED lock matrix, and an unlabelled-slot identity check that survives a full page reload (the single-day model's time-only slot inputs and window-text identity).",
    ),
    Flow(
        "FLOW-SS-12",
        "Event card datetime label does not overlap status/slot chips or actions",
        "show-sell",
        (
            "/units/:unitId/campaigns/:unitCampaignId",
            "/units/:unitId/campaigns/:unitCampaignId/:tab",
        ),
        (
            "test_proof_layout_no_overlap.py::test_proof_event_card_datetime_no_overlap_desktop",
            "test_proof_layout_no_overlap.py::test_proof_event_card_datetime_no_overlap_mobile",
            "test_proof_layout_no_overlap.py::test_proof_event_card_long_text_never_overlap",
            "test_smoke_ui_remediation.py::test_create_show_and_sell_date_labels_do_not_intersect",
            "test_smoke_ui_remediation.py::test_event_card_long_text_never_overlap",
        ),
        "new",
        "Bounding-box proof of the reported overlapping Show & Sell datetime labels, desktop + mobile. The "
        "measured pairs now include the card's location heading and its Edit action, not just the window line "
        "and chips, and a long-text stress case (~110-character location, all-day single-day window) covers the surface "
        "where the defect class is most likely to reappear. Remediation (80a03669) shrank the create-dialog "
        "labels; the remediation module carries the sibling stress test.",
    ),
    Flow(
        "FLOW-SS-13",
        "Event header window does not overlap status chip / Printable Sheets",
        "show-sell",
        ("/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",),
        (
            "test_proof_layout_no_overlap.py::test_proof_event_header_window_no_overlap_desktop",
            "test_proof_layout_no_overlap.py::test_proof_event_header_window_no_overlap_mobile",
            "test_proof_layout_no_overlap.py::test_proof_event_header_long_text_never_overlap",
            "test_smoke_ui_remediation.py::test_event_header_long_text_never_overlap",
        ),
        "new",
        "Same defect class on the event page header, desktop + mobile. The measured pairs include the header's "
        "location title (the PageHeader h1); the header's action slot is the status chip + Printable Sheets "
        "only — there is no Edit action on this surface (Edit lives on the event card). A long-text stress "
        "case (long location + all-day single-day window) covers the surface where the defect class is most likely to "
        "reappear; the remediation module carries the sibling stress test.",
    ),
    Flow(
        "FLOW-SS-14",
        "ACTIVE event cancellation, persistence, and operational lock",
        "show-sell",
        (
            "/units/:unitId/campaigns/:unitCampaignId",
            "/units/:unitId/campaigns/:unitCampaignId/:tab",
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId",
            "/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId/:tab",
        ),
        (
            "test_smoke_show_sell_cancellation.py::test_seed_catalog_unit_and_campaign",
            "test_smoke_show_sell_cancellation.py::test_active_event_cancels_through_the_ui",
            "test_smoke_show_sell_cancellation.py::test_cancelled_event_persists_and_locks",
        ),
        "new",
        'Reported defect: "I can\'t cancel a show and sell" — the ACTIVE card offered no Cancel Event '
        "action and the backend refused any post-start cancellation. The remediation widened the contract "
        "to every unlocked status (SCHEDULED/ACTIVE/ENDED/REOPENED; FINALIZED reopens first, CANCELLED is "
        "terminal) across the domain rules, the cancel handler, the card gate, and the schema description. "
        "This module proves the ACTIVE path end to end: cancel through the dialog, the card flips to "
        "Cancelled and loses both actions, the reserved allocation releases, a full reload still reads "
        "Cancelled, the ledger row says CANCELLED with the recorded reason, and the event page's "
        "allocations/slots/sales/finalization surfaces are operationally locked. The pre-start path stays "
        "covered by FLOW-SS-05.",
    ),
    # -- Reports -------------------------------------------------------------------------
    Flow(
        "FLOW-REPORTS",
        "Campaign reports tab + seller/scout browser reports (CSV/XLSX)",
        "reports",
        (
            "/scouts/:profileId/campaigns/:campaignId/reports",
            "/units/:unitId/reports/:unitCampaignId",
            "/campaign-reports",
            "/campaign-reports/scout",
            "/campaign-reports/:mode",
            "/campaign-reports/unit/:unitId/:unitCampaignId",
        ),
        (
            "test_smoke_reports.py::test_campaign_reports_tab_loads",
            "test_smoke_browser_reports.py::test_seller_and_scout_browser_reports_csv_xlsx_and_formula_neutralization",
        ),
        "proven",
        "Campaign reports tab is render-level; the browser-report builder test asserts file contents + formula "
        "neutralization. The unit reports surface moved under /units/:unitId/reports/:unitCampaignId (the retired "
        "CampaignReportsPage's unit mode); the four /campaign-reports* rows are legacy bookmark redirects into the "
        "two canonical routes — claimed here so every shipped redirect keeps a non-reachability claimant.",
    ),
    # -- Public surfaces -------------------------------------------------------------------
    Flow(
        "FLOW-PUBLIC-01",
        "Landing page renders hero + CTA",
        "public",
        ("/",),
        ("test_smoke_public_pages.py::test_landing_page_loads",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-PUBLIC-02",
        "Privacy policy renders",
        "public",
        ("/privacy",),
        ("test_smoke_public_pages.py::test_privacy_policy_page_loads",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-PUBLIC-03",
        "Story page renders",
        "public",
        ("/story",),
        ("test_smoke_public_pages.py::test_story_page_loads",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-PUBLIC-04",
        "Public header navigation",
        "public",
        ("/",),
        ("test_smoke_public_pages.py::test_public_pages_header_navigation",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-PUBLIC-ORDERS",
        "Public order offer → buy → receipt → confirm lifecycle",
        "public-orders",
        ("/o/:campaignId/:token", "/r/:campaignId/:orderSuffix/:receiptToken"),
        ("test_smoke_public_orders.py::",),
        "proven",
        "21 tests: offer render, method allowlist, QR presign+referrer guard+decode, token rotation, tamper handling, noindex/robots, console-token guard, buyer submit with/without email, receipt reopen, status chip + confirm, disable-kills-share, API-key reachability.",
    ),
    # -- Admin -------------------------------------------------------------------------------
    Flow(
        "FLOW-ADMIN",
        "Admin surfaces: users search, managed catalogs, system info",
        "admin",
        ("/admin",),
        ("test_smoke_admin.py::",),
        "proven",
        "5 tests; page-load tests are render-level, managed-catalog CRUD is deep.",
    ),
    Flow(
        "FLOW-ADMIN-05",
        "Admin user-data tabs for a target account",
        "admin",
        ("/admin/user-data/:accountId",),
        ("test_smoke_admin_user_data.py::test_admin_user_data_tabs",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-ADMIN-06",
        "Account deletion: discoverable UI + happy path",
        "admin",
        ("/account/settings",),
        ("test_smoke_account_deletion.py::",),
        "proven",
        "Client-side cascade per #521; happy path deletes a per-run throwaway Cognito user "
        "(admin_create_user + SUPPRESS, smoke+ sweep backstop, finally cleanup) — never a "
        "shared TEST_* identity. Not gated: the first deployed proof shipped green with both "
        "tests SKIP behind a RUN_ACCOUNT_DELETION opt-in, so this flow is also in the "
        "summarizer's NEVER_SKIP_FLOWS — a SKIP/NO-RUN verdict now fails the strict gate.",
    ),
    # -- Settings / home ----------------------------------------------------------------------
    Flow(
        "FLOW-SETTINGS",
        "Settings page renders",
        "settings",
        ("/settings",),
        ("test_smoke_settings.py::test_settings_page_loads",),
        "proven",
        "Render-level.",
    ),
    Flow(
        "FLOW-USER-SETTINGS",
        "Edit account info",
        "settings",
        ("/account/settings",),
        ("test_smoke_user_settings.py::test_edit_account_info",),
        "proven",
        "",
    ),
    Flow(
        "FLOW-HOME",
        "Home page: quick actions + navigation",
        "home",
        ("/home",),
        ("test_smoke_home.py::",),
        "proven",
        "4 tests; page-load is render-level, quick-action navigation is deep.",
    ),
    # -- Mobile / navigation --------------------------------------------------------------------
    Flow(
        "FLOW-MOBILE",
        "Mobile viewport rendering + hamburger drawer",
        "navigation",
        ("/", "/scouts", "/login"),
        ("test_smoke_mobile.py::",),
        "proven",
        "7 render-level tests incl. a full mobile order submission; geometry proof added by FLOW-OVERLAP/FLOW-CONTROLS mobile variants.",
    ),
    # -- Proof infrastructure ---------------------------------------------------------------------
    Flow(
        "FLOW-PROOF-ROUTES",
        "Every route renders for its auth class (no error boundary, no silent bounce)",
        "proof",
        REACHABILITY_PROOF_ROUTES,
        ("test_proof_route_reachability.py::",),
        "new",
        "Per-route browser evidence: signature element + no ErrorBoundary + no /login bounce + always-on "
        "screenshot. The routes listed are EXACTLY the ones test_proof_route_reachability.py visits (the 22 "
        "entries of REACHABILITY_PROOF_ROUTES, catch-all included) — a reachability claim for a route the "
        "file never visits would be a false proof, so the public-order /o/ and /r/ pair, the seeded "
        "unit-campaign surfaces, the nested campaign tabs, and the legacy /campaign-reports* redirects stay "
        "covered by their deep flows alone. "
        "Depth is reachability; business depth lives in the flow rows above.",
    ),
    Flow(
        "FLOW-PROOF-SEED",
        "Proof-lane world seeding (unit campaign + receipt + ACTIVE event)",
        "proof",
        (
            "/units/:unitId",
            "/units/:unitId/:tab",
            "/units/:unitId/campaigns/:unitCampaignId",
            "/units/:unitId/campaigns/:unitCampaignId/:tab",
        ),
        (
            "test_proof_controls_actionable.py::test_proof_seed_unit_campaign_world",
            "test_proof_layout_no_overlap.py::test_proof_seed_overlap_world",
        ),
        "new",
        "Infrastructure seeding step for the controls/overlap lanes; its evidence screenshot is the seeded world. Cleaned by the suite-wide TypeScript cleanup.",
    ),
)


# ---------------------------------------------------------------------------
# Node-id matching — the single predicate shared by the summarizer, the
# offline drift guard, and (indirectly) the doc-sync guard.
# ---------------------------------------------------------------------------


def _node_base_name(node_id: str) -> tuple[str, str] | None:
    """Split a pytest node id into ``(module_path, base_test_name)``.

    Parameter suffixes (``test_x[chromium]``) are stripped from the name.
    Returns ``None`` when the id has no ``::`` boundary.
    """
    module, sep, name = node_id.partition("::")
    if not sep:
        return None
    return module, name.split("[", 1)[0]


def test_pattern_matches(pattern: str, node_id: str) -> bool:
    """True when *pattern* claims *node_id* under the registry's exact semantics.

    Accepted pattern forms (module docstring): ``file.py::test_name`` (exact
    test function; the node id's parameter suffix is stripped), ``file.py::``
    (module wildcard), and :data:`GLOBAL_WILDCARD`.

    The pattern's module part is the FILE BASENAME (the registry's convention:
    ``test_smoke_auth.py::test_login_success``), so it is compared against the
    node id's module path at a PATH BOUNDARY (``node_module == module`` or
    ``node_module.endswith("/" + module)``) — never as a substring, so
    ``test_smoke_auth.py`` can never claim ``test_smoke_auth_boundary.py``.
    The test-function part is compared exactly: ``test_create_unit`` claims
    only ``test_create_unit``, never ``test_create_unit_invite``.

    A malformed pattern never matches — :func:`validate_test_patterns` is the
    loud gate that fails the run instead, so a typo can never hide as a
    silent NO-RUN.
    """
    if pattern == GLOBAL_WILDCARD:
        return True
    module, sep, name = pattern.partition("::")
    if not sep or not module.endswith(".py") or "[" in name:
        return False
    split = _node_base_name(node_id)
    if split is None:
        return False
    node_module, base_name = split
    if not (node_module == module or node_module.endswith(f"/{module}")):
        return False
    if not name:
        return True  # module wildcard
    return base_name == name


def validate_test_patterns() -> list[str]:
    """Return human-readable problems with the registry's test mappings.

    An empty list means every mapping is a well-formed matcher.  The
    summarizer runs this before mapping anything (a malformed pattern would
    otherwise hide as a confusing NO-RUN flow), and the offline drift guard
    asserts emptiness, so malformed entries fail loudly in CI before any run.
    """
    problems: list[str] = []
    for flow in FLOWS:
        for pattern in flow.tests:
            if pattern == GLOBAL_WILDCARD:
                continue
            module, sep, name = pattern.partition("::")
            if not sep:
                problems.append(
                    f"{flow.flow_id}: {pattern!r} has no '::' boundary — write "
                    "'file.py::test_name' (exact), 'file.py::' (module wildcard), or '*'"
                )
            elif not module.endswith(".py"):
                problems.append(f"{flow.flow_id}: {pattern!r} — the module part does not end in '.py'")
            elif "[" in name or "]" in name:
                problems.append(f"{flow.flow_id}: {pattern!r} carries a parameter suffix — match the base test name")
    return problems


def flow_by_id(flow_id: str) -> Flow | None:
    """Return the :class:`Flow` with *flow_id*, or ``None``."""
    for flow in FLOWS:
        if flow.flow_id == flow_id:
            return flow
    return None
