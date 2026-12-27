"""Smoke tests for authorization boundaries.

Verifies that:

* Unauthenticated users are redirected to ``/login`` when they navigate to a
  protected route.
* A contributor cannot access an owner's profile that has not been shared with
  them.
* The public order routes (``/o/<campaignId>/<token>``) stay reachable without a
  session while every protected route — including the campaign settings tab
  that carries the public-orders controls — still redirects (spec 10.5 item 12).
* Unauthenticated HTTP probes cannot reach private profile/account APIs
  (``/api/v1/profiles`` and ``/api/v1/account/me`` answer 401), while an unknown
  public offer path answers 404 without exposing private data.

Test ordering
-------------
``test_owner_profile_id_for_boundary`` runs before
``test_contributor_cannot_access_unshared_profile`` and populates
``_auth_boundary_state`` with the owner's first profile ID.  A test that
cannot find required state calls ``pytest.skip`` with a clear reason instead
of raising an ``AssertionError``.

Since this module is named ``test_smoke_auth_boundary``, it runs before the
sharing tests (``test_smoke_sharing``) in the default alphabetical collection
order.  At the start of each run the contributing user should therefore hold
no active share on the owner's profiles, making the boundary test reliable.
The ``pytest.skip`` guard in ``test_contributor_cannot_access_unshared_profile``
protects against stale share records from a previous run that ended before
``global_cleanup`` completed.

Two browser contexts
--------------------
``owner_page`` and ``contributor_page`` both wrap the same pytest-playwright
function-scoped ``page`` fixture, so they must **not** be requested in the
same test function.  The owner's profile ID is captured in a dedicated setup
test (``test_owner_profile_id_for_boundary``) and passed to the contributor
test via the module-scoped ``_auth_boundary_state`` dict.
"""

import os
import re
import urllib.error
import urllib.parse
import urllib.request

import pytest
from playwright.sync_api import Browser, BrowserContext, Page

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.public_order_page import PublicOrderPage
from tests.e2e.pages.share_page import SharePage
from tests.e2e.utils.auth import login_as_owner


def _base_url() -> str:
    """Return base URL from env at call time (after load_dotenv has run)."""
    return os.getenv("E2E_BASE_URL", "https://localhost:5173").rstrip("/")


# ---------------------------------------------------------------------------
# Module-scoped state fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def _auth_boundary_state() -> dict[str, str]:
    """Mutable dict shared across all tests in this module.

    Keys populated at runtime:

    * ``"profile_id"`` – set by ``test_owner_profile_id_for_boundary``
    """
    return {}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_unauthenticated_redirect_to_login(page: Page) -> None:
    """Unauthenticated access to a protected route must redirect to /login.

    Uses the plain ``page`` fixture (no login performed) and navigates
    directly to ``/scouts``.  The app's ``ProtectedRoute`` component must
    redirect to ``/login`` before rendering any protected content.
    """
    page.goto(f"{_base_url()}/scouts")
    page.wait_for_url("**/login**", timeout=10_000)
    assert "/login" in page.url, f"Unauthenticated access to /scouts must redirect to /login; current URL: {page.url}"


@pytest.mark.smoke
def test_owner_profile_id_for_boundary(
    owner_page: Page, _auth_boundary_state: dict[str, str], ensure_owner_profile: str
) -> None:
    """Capture the owner's first profile ID for use by the contributor boundary test.

    Navigates the owner to their dashboard, clicks the first visible profile
    card, extracts the profile ID from the resulting URL, and stores it in
    ``_auth_boundary_state``.

    Skips when the owner has no profiles (pristine environment without
    pre-seeded profile data — profiles are typically created during the
    campaign smoke tests which run later alphabetically).
    """
    dashboard = DashboardPage(owner_page)
    dashboard.goto()

    try:
        dashboard.wait_for_profiles_loaded()
    except Exception:  # noqa: BLE001
        pytest.skip("Owner has no visible profiles; cannot populate boundary test state")

    profiles = dashboard.get_profile_names()
    if not profiles:
        pytest.skip("Owner has no profiles — cannot set up authorization boundary test")

    dashboard.click_profile(profiles[0])

    match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
    if not match:
        pytest.skip(f"Could not extract profile_id from campaigns URL: {owner_page.url}")

    _auth_boundary_state["profile_id"] = urllib.parse.unquote(match.group(1))


@pytest.mark.smoke
def test_contributor_cannot_access_unshared_profile(
    contributor_page: Page,
    _auth_boundary_state: dict[str, str],
    browser: Browser,
) -> None:
    """Contributor sees an access-denied alert for an owner profile with no share.

    Navigates the contributor directly to the owner's campaigns URL.  The app
    renders an error alert ("Profile not found or you don't have access to this
    profile.") in-place — it does **not** redirect the user to another URL.

    Because the TypeScript global cleanup may be unavailable in this
    environment, the test first logs in as the owner and revokes any existing
    share for the contributor on the target profile.
    """
    profile_id = _auth_boundary_state.get("profile_id", "")
    if not profile_id:
        pytest.skip("profile_id not set — ensure test_owner_profile_id_for_boundary ran first")

    contributor_email = os.environ.get("TEST_CONTRIBUTOR_EMAIL", "")

    # Ensure the contributor has no share for this profile (cleanup fallback).
    owner_context: BrowserContext = browser.new_context(ignore_https_errors=True)
    try:
        owner_page: Page = owner_context.new_page()
        login_as_owner(owner_page)
        share_page = SharePage(owner_page)
        share_page.goto(profile_id)
        if share_page.has_shared_access(contributor_email):
            share_page.revoke_access(contributor_email)
    finally:
        owner_context.close()

    campaign_page = CampaignPage(contributor_page)
    campaign_page.goto(profile_id)

    assert campaign_page.has_access_denied_alert(), (
        "Contributor must see the access-denied alert when accessing an unshared profile; "
        "the 'New Campaign' page should display "
        "'Profile not found or you don't have access to this profile.'"
    )


# ---------------------------------------------------------------------------
# Public order routes vs. protected routes (spec 10.5 item 12)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.parametrize(
    "path",
    [
        "/home",
        "/catalogs",
        "/payment-methods",
        # The campaign settings tab carries the public-orders controls. It is a
        # protected route: the share token authorizes the buyer page, never
        # this one. The '#' is percent-encoded so it stays a path character
        # instead of starting a URL fragment.
        "/scouts/PROFILE%23boundary-probe/campaigns/CAMPAIGN%23boundary-probe/settings",
    ],
)
def test_protected_routes_still_redirect(page: Page, path: str) -> None:
    """Every protected route still redirects an anonymous visitor to ``/login``.

    Args:
        page: Unauthenticated Playwright page.
        path: Protected path to navigate to directly.
    """
    page.goto(f"{_base_url()}{path}")
    page.wait_for_url("**/login**", timeout=10_000)
    assert "/login" in page.url, f"Unauthenticated access to {path} must redirect to /login; current URL: {page.url}"


@pytest.mark.smoke
def test_anonymous_public_order_route_stays_accessible(page: Page, public_orders_setup: dict[str, str]) -> None:
    """``/o/<campaignId>/<token>`` stays reachable with no session at all.

    The token in the path is the whole authorization, so this route must not
    redirect, must not require a session, and must render the offer.
    """
    offer = PublicOrderPage(page)
    offer.goto_share_url(public_orders_setup["share_url"])

    assert "/login" not in page.url, f"The public order route must not redirect; current URL: {page.url}"
    assert not offer.is_unavailable(), f"Valid share URL must render the offer at {page.url}"
    assert offer.seller_name() == public_orders_setup["seller_name"], (
        f"Anonymous offer must show the seller name; got {offer.seller_name()!r}"
    )


# ---------------------------------------------------------------------------
# Unauthenticated REST reachability (spec 10.5 item 12, scripted half)
# ---------------------------------------------------------------------------


def _unauthenticated_get(path: str) -> tuple[int, str]:
    request = urllib.request.Request(f"{_base_url()}{path}", method="GET")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


@pytest.mark.smoke
@pytest.mark.parametrize("path", ["/api/v1/profiles", "/api/v1/account/me"])
def test_unauthenticated_rest_probes_return_401(path: str) -> None:
    """Private REST endpoints refuse an anonymous caller with HTTP 401."""
    status, body = _unauthenticated_get(path)
    assert status == 401, f"Anonymous GET {path} must return 401; got {status}: {body}"


@pytest.mark.smoke
def test_public_offer_origin_probe_returns_404_without_private_data() -> None:
    """An unknown public offer token yields 404 (not 401/500) and leaks no seller data."""
    status, body = _unauthenticated_get("/api/public/offers/origin-probe/none")
    assert status == 404, f"Unknown public offer must return 404; got {status}: {body}"
    assert '"sellerName":' not in body and '"campaignId":' not in body, (
        f"404 offer response must not expose offer fields: {body}"
    )
