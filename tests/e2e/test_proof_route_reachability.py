"""Route-reachability proof: every shipped route renders for its auth class.

This file is the *reachability* layer of the frontend proof matrix
(``docs/FRONTEND_HAPPY_PATH_PROOF.md``): for every route in
``tests/e2e/proof_registry.py`` it asserts, in a real browser, that

1. the route renders its signature element (no blank shell);
2. no ``ErrorBoundary``/``RouteErrorBoundary`` fallback replaced the page
   ("Something went wrong" / "This page failed to load");
3. an authenticated route did NOT silently bounce to ``/login`` (the session
   survived) and a public route stayed public;
4. the ``*`` catch-all redirects to ``/``.

Every test captures a named full-page screenshot into the proof artifacts
(``tests/e2e/utils/proof_evidence.py``), so even a PASSing route leaves visual
evidence behind — the artifact the proof matrix cites.

Honest depth label: this proves *reachability and rendering*, not business
outcomes. Business depth for each route lives in the flow rows of the matrix
(e.g. ``/o/:campaignId/:token`` is proven end-to-end by
``test_smoke_public_orders.py``, which is why this file does not re-seed the
public-order world). Unit-parameterized routes (``/units/:unitId``,
show-sell detail, opportunities) are reached and asserted by the seeded proof
files ``test_proof_controls_actionable.py`` / ``test_proof_layout_no_overlap.py``
instead of being seeded a third time here.
"""

from __future__ import annotations

import os
import re
import time
import uuid

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.admin_page import AdminPage
from tests.e2e.pages.base_page import BasePage
from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.login_page import LoginPage
from tests.e2e.pages.public_pages import PublicPages
from tests.e2e.utils.auth import _base_url  # noqa: PLC0415 — helper reuse, not re-implementation
from tests.e2e.utils.proof_evidence import capture_evidence

FLOW = "FLOW-PROOF-ROUTES"

#: Text rendered by ErrorBoundary / RouteErrorBoundary fallbacks.
_ERROR_BOUNDARY_MARKERS = ("Something went wrong", "This page failed to load")

#: Flow id used for the catch-all redirect test.
_FLOW_CATCH_ALL = "FLOW-PROOF-ROUTES"


def _assert_no_error_boundary(page: Page, name: str) -> None:
    """Assert neither error-boundary fallback replaced the page content."""
    for marker in _ERROR_BOUNDARY_MARKERS:
        assert page.get_by_text(marker).count() == 0, (
            f"'{name}' rendered an error-boundary fallback ({marker!r} present) — "
            "the route is reachable but its content failed"
        )


def _assert_not_bounced_to_login(page: Page, name: str) -> None:
    """Assert an authenticated navigation was not silently redirected to /login."""
    assert "/login" not in page.url, f"'{name}' bounced to /login — the session did not survive the navigation"


def _goto_and_check(page: Page, path: str, name: str) -> None:
    """Navigate, settle, and run the two generic route-health assertions."""
    base = BasePage(page)
    base.navigate(path)
    base.wait_for_loading()
    _assert_not_bounced_to_login(page, name)
    _assert_no_error_boundary(page, name)


def _expect_heading(page: Page, pattern: str, name: str) -> None:
    """Assert a page heading matching *pattern* is visible."""
    expect(page.get_by_role("heading", name=re.compile(pattern)).first).to_be_visible(timeout=15_000)
    _assert_no_error_boundary(page, name)


# ---------------------------------------------------------------------------
# Public routes
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_public_landing_renders(page: Page) -> None:
    """/ renders the landing hero and primary CTA."""
    public = PublicPages(page)
    public.goto_landing()
    assert public.landing_is_visible(), "Landing hero must render"
    public.expect_landing_primary_cta()
    _assert_no_error_boundary(page, "landing /")
    capture_evidence(page, FLOW, "landing")


@pytest.mark.smoke
def test_proof_public_login_renders(page: Page) -> None:
    """/login renders the credential form (email, password, Sign In)."""
    login = LoginPage(page)
    login.goto()
    expect(page.locator('input[type="email"]').first).to_be_visible(timeout=10_000)
    expect(page.locator('input[type="password"]').first).to_be_visible(timeout=10_000)
    expect(page.get_by_role("button", name="Sign In", exact=True)).to_be_visible(timeout=10_000)
    _assert_no_error_boundary(page, "login /login")
    capture_evidence(page, FLOW, "login")


@pytest.mark.smoke
def test_proof_public_signup_renders(page: Page) -> None:
    """/signup renders the account-creation form."""
    base = BasePage(page)
    base.navigate("/signup")
    base.wait_for_url_contains("/signup")
    expect(page.locator('input[type="email"]').first).to_be_visible(timeout=10_000)
    expect(page.get_by_role("button", name="Create Account")).to_be_visible(timeout=10_000)
    _assert_no_error_boundary(page, "signup /signup")
    capture_evidence(page, FLOW, "signup")


@pytest.mark.smoke
def test_proof_public_forgot_password_renders(page: Page) -> None:
    """/forgot-password renders its reset form heading (render-only).

    The deep reset flow stays BLOCKED per #117 (no email-free reset strategy);
    the existing skipped ``test_smoke_forgot_pwd.py`` is left untouched. This
    test proves only that the route renders instead of hitting the 404
    catch-all — a strictly weaker, reachability-class claim.
    """
    base = BasePage(page)
    base.navigate("/forgot-password")
    base.wait_for_url_contains("/forgot-password")
    _expect_heading(page, r"Reset Password", "forgot-password /forgot-password")
    capture_evidence(page, FLOW, "forgot-password")


@pytest.mark.smoke
def test_proof_public_privacy_and_story_render(page: Page) -> None:
    """/privacy and /story render their public content."""
    public = PublicPages(page)
    public.goto_privacy()
    assert public.privacy_is_visible(), "Privacy policy must render"
    _assert_no_error_boundary(page, "privacy /privacy")
    capture_evidence(page, FLOW, "privacy")
    public.goto_story()
    assert public.story_is_visible(), "Story page must render"
    _assert_no_error_boundary(page, "story /story")
    capture_evidence(page, FLOW, "story")


@pytest.mark.smoke
def test_proof_unknown_route_redirects_home(page: Page) -> None:
    """The ``*`` catch-all redirects an unknown path to / (landing renders)."""
    base = BasePage(page)
    base.navigate("/definitely-not-a-real-route")
    page.wait_for_url(re.compile(r"/$"), timeout=10_000)
    public = PublicPages(page)
    assert public.landing_is_visible(), "Catch-all must land on the rendered marketing page"
    capture_evidence(page, _FLOW_CATCH_ALL, "catch-all-redirect")


# ---------------------------------------------------------------------------
# Authenticated static routes (owner session via RoleAuthCache replay)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_home_renders(owner_page: Page) -> None:
    """/home renders the personalized dashboard header."""
    _goto_and_check(owner_page, "/home", "home")
    _expect_heading(owner_page, r"Welcome back", "home")
    capture_evidence(owner_page, FLOW, "home")


@pytest.mark.smoke
def test_proof_scouts_dashboard_renders(owner_page: Page) -> None:
    """/scouts renders the owned-profiles dashboard."""
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_loading()
    _assert_not_bounced_to_login(owner_page, "scouts /scouts")
    _assert_no_error_boundary(owner_page, "scouts /scouts")
    expect(owner_page.get_by_text("Scouts I Own").first).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW, "scouts")


@pytest.mark.smoke
def test_proof_catalogs_render(owner_page: Page) -> None:
    """/catalogs renders with the My Catalogs / Managed tabs."""
    catalogs = CatalogsPage(owner_page)
    catalogs.goto()
    _assert_not_bounced_to_login(owner_page, "catalogs /catalogs")
    _assert_no_error_boundary(owner_page, "catalogs /catalogs")
    catalogs.switch_to_my_catalogs()
    capture_evidence(owner_page, FLOW, "catalogs")


@pytest.mark.smoke
def test_proof_settings_render(owner_page: Page) -> None:
    """/settings renders the Account Settings header."""
    _goto_and_check(owner_page, "/settings", "settings")
    _expect_heading(owner_page, r"Account Settings", "settings")
    capture_evidence(owner_page, FLOW, "settings")


@pytest.mark.smoke
def test_proof_user_settings_render(owner_page: Page) -> None:
    """/account/settings renders the User Settings header."""
    _goto_and_check(owner_page, "/account/settings", "account settings")
    _expect_heading(owner_page, r"User Settings", "account settings")
    capture_evidence(owner_page, FLOW, "account-settings")


@pytest.mark.smoke
def test_proof_payment_methods_render(owner_page: Page) -> None:
    """/payment-methods renders the Payment Methods header."""
    _goto_and_check(owner_page, "/payment-methods", "payment methods")
    _expect_heading(owner_page, r"Payment Methods", "payment methods")
    capture_evidence(owner_page, FLOW, "payment-methods")


@pytest.mark.smoke
def test_proof_units_render(owner_page: Page) -> None:
    """/units renders with its Create Unit and Redeem Unit Invite actions."""
    _goto_and_check(owner_page, "/units", "units")
    expect(owner_page.get_by_role("button", name="Create Unit").first).to_be_visible(timeout=15_000)
    expect(owner_page.get_by_role("button", name="Redeem Unit Invite")).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW, "units")


@pytest.mark.smoke
def test_proof_campaign_reports_render(owner_page: Page) -> None:
    """/campaign-reports renders a headed report surface (any populated or empty state)."""
    _goto_and_check(owner_page, "/campaign-reports", "campaign reports")
    expect(owner_page.get_by_role("heading").first).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW, "campaign-reports")


@pytest.mark.smoke
def test_proof_create_campaign_render(owner_page: Page) -> None:
    """/create-campaign renders the Create New Campaign form header."""
    _goto_and_check(owner_page, "/create-campaign", "create campaign")
    _expect_heading(owner_page, r"Create New Campaign", "create campaign")
    capture_evidence(owner_page, FLOW, "create-campaign")


@pytest.mark.smoke
def test_proof_join_render(owner_page: Page) -> None:
    """/join renders the Join a Unit Campaign form with its Look Up action."""
    _goto_and_check(owner_page, "/join", "join")
    _expect_heading(owner_page, r"Join a Unit Campaign", "join")
    expect(owner_page.get_by_role("button", name="Look Up")).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW, "join")


@pytest.mark.smoke
def test_proof_accept_invite_render(owner_page: Page) -> None:
    """/accept-invite renders the invite-code form (both invite kinds' toggle)."""
    _goto_and_check(owner_page, "/accept-invite", "accept invite")
    expect(owner_page.get_by_label("Invite Code")).to_be_visible(timeout=15_000)
    expect(owner_page.get_by_role("button", name="Scout Share Invite")).to_be_visible(timeout=15_000)
    expect(owner_page.get_by_role("button", name="Unit Admin Invite")).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW, "accept-invite")


@pytest.mark.smoke
def test_proof_show_sells_render(owner_page: Page) -> None:
    """/show-sells renders the parent Show & Sells hub with its Include-past filter.

    Render-only reachability: the hub lists the account's Show & Sell events
    (or its empty state) behind the *Include past Show & Sells* filter.  The
    seeded multi-kid signup depth lives in FLOW-SS-04
    (``test_smoke_show_sell_schedule_and_ics.py``), not here.
    """
    _goto_and_check(owner_page, "/show-sells", "show sells")
    _expect_heading(owner_page, r"Show & Sells", "show sells /show-sells")
    expect(owner_page.get_by_text("Include past Show & Sells").first).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW, "show-sells")


@pytest.mark.smoke
def test_proof_admin_render(owner_page: Page) -> None:
    """/admin renders for the admin owner with its Users/Catalogs/System tabs."""
    base = BasePage(owner_page)
    base.navigate("/admin")
    base.wait_for_loading()
    _assert_not_bounced_to_login(owner_page, "admin")
    _assert_no_error_boundary(owner_page, "admin")
    expect(owner_page.get_by_role("tab", name="Users").first).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW, "admin")


@pytest.mark.smoke
def test_proof_admin_user_data_render(owner_page: Page) -> None:
    """/admin/user-data/:accountId renders for the owner's own account via admin search."""
    owner_email = os.environ.get("TEST_OWNER_EMAIL", "")
    assert owner_email, "TEST_OWNER_EMAIL must be set for the admin user-data reachability proof"
    admin = AdminPage(owner_page)
    admin.goto()
    _assert_not_bounced_to_login(owner_page, "admin user-data")
    _assert_no_error_boundary(owner_page, "admin user-data")
    admin.switch_to_users()
    admin.search_user(owner_email)
    cell = owner_page.get_by_role("cell", name=owner_email).first
    expect(cell).to_be_visible(timeout=15_000)
    cell.click()
    owner_page.wait_for_url(re.compile(r"/admin/user-data/"), timeout=15_000)
    BasePage(owner_page).wait_for_loading()
    _assert_no_error_boundary(owner_page, "admin user-data")
    expect(owner_page.get_by_text("User Data Management").first).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW, "admin-user-data")


@pytest.mark.smoke
def test_proof_scout_campaigns_route_render(owner_page: Page, ensure_owner_profile: str) -> None:
    """/scouts/:profileId/campaigns renders the campaign list with its New Campaign action."""
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_loading()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(ensure_owner_profile)
    owner_page.wait_for_url(re.compile(r"/scouts/[^/]+/campaigns"), timeout=15_000)
    _assert_not_bounced_to_login(owner_page, "scout campaigns")
    _assert_no_error_boundary(owner_page, "scout campaigns")
    campaign_page = CampaignPage(owner_page)
    campaign_page.wait_for_loading()
    assert campaign_page.new_campaign_button_is_available(), (
        "The campaign list must render with the New Campaign action"
    )
    capture_evidence(owner_page, FLOW, "scout-campaigns")


@pytest.mark.smoke
def test_proof_catalog_preview_route_render(owner_page: Page) -> None:
    """/catalogs/:catalogId/preview renders the catalog preview for a fresh catalog."""
    catalogs = CatalogsPage(owner_page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    catalog_name = f"Proof Preview {uuid.uuid4().hex[:8]}"
    catalogs.create_catalog(
        catalog_name,
        [{"productName": "Proof Preview Product", "price": 5.0}],
    )
    time.sleep(1)  # let the list refetch settle before opening the preview
    catalogs.view_catalog(catalog_name)
    owner_page.wait_for_url(re.compile(r"/catalogs/[^/]+/preview"), timeout=15_000)
    _assert_not_bounced_to_login(owner_page, "catalog preview")
    _assert_no_error_boundary(owner_page, "catalog preview")
    expect(owner_page.get_by_text(catalog_name).first).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW, "catalog-preview")


@pytest.mark.smoke
def test_proof_base_url_configured() -> None:
    """The proof run has a configured base URL (fail fast, not at first navigation)."""
    assert _base_url(), "E2E_BASE_URL must be configured for the proof suite"
