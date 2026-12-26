import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

import pytest
from playwright.sync_api import Browser, BrowserContext, Error, Page

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.public_order_page import PublicOrderPage
from tests.e2e.pages.share_page import SharePage
from tests.e2e.utils.auth import login_as_owner


def _base_url() -> str:
    return os.getenv("E2E_BASE_URL", "https://localhost:5173").rstrip("/")


@pytest.fixture(scope="module")
def _auth_boundary_state() -> dict[str, str]:
    return {}


@pytest.mark.smoke
def test_unauthenticated_redirect_to_login(page: Page) -> None:
    page.goto(f"{_base_url()}/scouts")
    page.wait_for_url("**/login", timeout=10_000)
    assert "/login" in page.url, f"Unauthenticated access to /scouts must redirect to /login; current URL: {page.url}"


@pytest.mark.smoke
def test_owner_profile_id_for_boundary(
    owner_page: Page, _auth_boundary_state: dict[str, str], ensure_owner_profile: str
) -> None:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()

    try:
        dashboard.wait_for_profiles_loaded()
    except AssertionError, Error:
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
    profile_id = _auth_boundary_state.get("profile_id", "")
    if not profile_id:
        pytest.skip("profile_id not set — ensure test_owner_profile_id_for_boundary ran first")

    contributor_email = os.environ.get("TEST_CONTRIBUTOR_EMAIL", "")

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


@pytest.mark.smoke
@pytest.mark.parametrize(
    "path",
    [
        "/home",
        "/catalogs",
        "/payment-methods",
        "/scouts/PROFILE%23boundary-probe/campaigns/CAMPAIGN%23boundary-probe/settings",
    ],
)
def test_protected_routes_still_redirect(page: Page, path: str) -> None:
    page.goto(f"{_base_url()}{path}")
    page.wait_for_url("**/login**", timeout=10_000)
    assert "/login" in page.url, f"Unauthenticated access to {path} must redirect to /login; current URL: {page.url}"


@pytest.mark.smoke
def test_anonymous_public_order_route_stays_accessible(page: Page, public_orders_setup: dict[str, str]) -> None:
    offer = PublicOrderPage(page)
    offer.goto_share_url(public_orders_setup["share_url"])

    assert "/login" not in page.url, f"The public order route must not redirect; current URL: {page.url}"
    assert not offer.is_unavailable(), f"Valid share URL must render the offer at {page.url}"
    assert offer.seller_name() == public_orders_setup["seller_name"], (
        f"Anonymous offer must show the seller name; got {offer.seller_name()!r}"
    )


def _graphql_with_api_key(query: str, endpoint: str, api_key: str) -> dict[str, object]:
    request = urllib.request.Request(
        endpoint,
        data=json.dumps({"query": query}).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-api-key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read().decode("utf-8"))


@pytest.mark.smoke
@pytest.mark.parametrize(
    ("query", "field"),
    [
        ('{ getProfile(profileId: "PROFILE#boundary-probe") { sellerName } }', "getProfile"),
        ("{ listMyProfiles(limit: 1) { profiles { profileId } } }", "listMyProfiles"),
    ],
)
def test_public_api_key_cannot_reach_cognito_only_fields(query: str, field: str) -> None:
    endpoint = os.environ.get("TEST_APPSYNC_ENDPOINT", "")
    api_key = os.environ.get("TEST_APPSYNC_API_KEY", "")
    if not endpoint or not api_key:
        pytest.skip(
            "TEST_APPSYNC_ENDPOINT / TEST_APPSYNC_API_KEY are exported by the ephemeral stack "
            "(scripts/ephemeral-env.sh) and by the deploy smoke job; a stack whose state carries no "
            "appsync_api_key output leaves them empty"
        )

    body = _graphql_with_api_key(query, endpoint, api_key)

    errors = body.get("errors") or []
    assert errors, f"An API-key caller must not reach {field}"
    assert any("Unauthorized" in str(error.get("errorType", "")) for error in errors if isinstance(error, dict)), (
        f"{field} must be refused at the auth layer; got: {errors}"
    )
    data = body.get("data") or {}
    assert data.get(field) is None, f"{field} must return no value to an API-key caller; got: {data.get(field)!r}"
