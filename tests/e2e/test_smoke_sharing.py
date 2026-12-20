import os
import re
import urllib.parse
from uuid import uuid4

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.order_page import OrderPage
from tests.e2e.pages.share_page import SharePage
from tests.e2e.utils.auth import login_as_contributor


@pytest.fixture(scope="module")
def _module_state() -> dict[str, str]:
    return {}


def _navigate_to_share_management(owner_page: Page, profile_name: str) -> tuple[SharePage, str]:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()

    dashboard.click_profile(profile_name)
    match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
    assert match, f"Expected /scouts/{{id}}/campaigns URL after profile click, got: {owner_page.url}"
    profile_id = urllib.parse.unquote(match.group(1))

    share_page = SharePage(owner_page)
    share_page.goto(profile_id)
    return share_page, profile_id


@pytest.mark.smoke
def test_create_invite(owner_page: Page, ensure_owner_profile: str, _module_state: dict[str, str]) -> None:
    share_page, profile_id = _navigate_to_share_management(owner_page, ensure_owner_profile)
    share_page.create_invite("WRITE")
    invite_code = share_page.get_invite_link()

    assert invite_code, "Invite code must be a non-empty string after generation"

    _module_state["invite_code"] = invite_code
    _module_state["profile_id"] = profile_id


@pytest.mark.smoke
def test_accept_share(contributor_page: Page, _module_state: dict[str, str]) -> None:
    invite_code = _module_state.get("invite_code", "")
    if not invite_code:
        pytest.skip("invite_code not set — ensure test_create_invite ran first")

    share_page = SharePage(contributor_page)
    share_page.accept_invite(invite_code)

    alert = contributor_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=15_000)
    alert_text = alert.inner_text().strip()
    assert alert_text, "A non-empty alert must appear after accepting the invite"
    assert "successfully accepted!" in alert_text.lower(), (
        f"Invite acceptance must show the success message from AcceptInvitePage; got alert text: '{alert_text}'"
    )
    assert "error" not in alert_text.lower() and "failed" not in alert_text.lower(), (
        f"Invite acceptance should not show an error; alert reads: '{alert_text}'"
    )

    contributor_page.wait_for_url("**/scouts", timeout=15_000)
    assert "/scouts" in contributor_page.url, (
        f"Expected redirect to /scouts after successful invite acceptance; got: {contributor_page.url}"
    )


@pytest.mark.smoke
def test_shared_profile_visible_to_contributor(contributor_page: Page, _module_state: dict[str, str]) -> None:
    profile_id = _module_state.get("profile_id", "")
    if not profile_id:
        pytest.skip("profile_id not set — ensure test_create_invite ran first")

    campaign_page = CampaignPage(contributor_page)
    campaign_page.goto(profile_id)

    contributor_page.wait_for_url("**/campaigns**", timeout=15_000)
    assert "/campaigns" in contributor_page.url, "Contributor must be able to load the shared profile's campaigns page"


@pytest.mark.smoke
def test_revoke_share(owner_page: Page, _module_state: dict[str, str]) -> None:
    profile_id = _module_state.get("profile_id", "")
    if not profile_id:
        pytest.skip("profile_id not set — ensure test_create_invite ran first")

    contributor_email = os.environ["TEST_CONTRIBUTOR_EMAIL"]

    share_page = SharePage(owner_page)
    share_page.goto(profile_id)

    has_access = False
    for _ in range(12):
        if share_page.has_shared_access(contributor_email):
            has_access = True
            break
        owner_page.wait_for_timeout(5_000)

    assert has_access, (
        f"Expected contributor '{contributor_email}' to appear in Current Access after accepting invite, "
        "but no share row was found. This indicates a failed share-accept flow."
    )

    share_page.revoke_access(contributor_email)

    assert not share_page.has_shared_access(contributor_email), (
        "Contributor must be removed from the shares table after revocation"
    )


@pytest.mark.smoke
def test_readonly_share_cannot_modify(readonly_page: Page, ensure_readonly_share: None) -> None:
    dashboard = DashboardPage(readonly_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()

    profiles = dashboard.get_profile_names()
    assert profiles, (
        "Readonly user must have at least one visible profile; ensure_readonly_share should have created the READ share"
    )

    dashboard.click_profile(profiles[0])

    match = re.search(r"/scouts/([^/]+)/campaigns", readonly_page.url)
    assert match, f"Expected /scouts/{{id}}/campaigns URL after profile click; got: {readonly_page.url}"

    campaign_page = CampaignPage(readonly_page)

    assert not campaign_page.new_campaign_button_is_available(), (
        "READ-only share must not grant campaign creation access: "
        "'New Campaign' button must be absent or disabled for a read-only user"
    )


@pytest.mark.smoke
@pytest.mark.slow
def test_write_share_contributor_can_create_order(
    owner_page: Page,
    browser: Browser,
    ensure_owner_profile: str,
    ensure_owner_catalog: None,
) -> None:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()

    dashboard.click_profile(ensure_owner_profile)
    match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
    assert match, f"Expected /scouts/{{id}}/campaigns after clicking profile; got: {owner_page.url}"
    profile_id = urllib.parse.unquote(match.group(1))

    campaign_page_owner = CampaignPage(owner_page)
    campaign_page_owner.goto(profile_id)
    campaign_page_owner.wait_for_loading()
    if not campaign_page_owner.get_campaign_names():
        campaign_page_owner.create_campaign_first_catalog(f"Share Seed Campaign {uuid4().hex[:10]}", profile_id)

    owner_campaigns: list[str] = []
    for _ in range(12):
        campaign_page_owner.goto(profile_id)
        campaign_page_owner.wait_for_loading()
        owner_campaigns = campaign_page_owner.get_campaign_names()
        if owner_campaigns:
            break
        owner_page.wait_for_timeout(5_000)
    assert owner_campaigns, "Shared profile must have at least one campaign before creating a WRITE invite"

    share_page = SharePage(owner_page)
    share_page.goto(profile_id)
    share_page.create_invite("WRITE")
    invite_code = share_page.get_invite_link()
    assert invite_code, "WRITE invite code must be non-empty"

    contributor_context: BrowserContext = browser.new_context(ignore_https_errors=True)
    contributor_pg: Page = contributor_context.new_page()
    try:
        login_as_contributor(contributor_pg)
        SharePage(contributor_pg).accept_invite(invite_code)

        campaign_page_contrib = CampaignPage(contributor_pg)
        campaigns: list[str] = []
        for _ in range(12):
            campaign_page_contrib.goto(profile_id)
            campaign_page_contrib.wait_for_loading()
            campaigns = campaign_page_contrib.get_campaign_names()
            if campaigns:
                break
            contributor_pg.wait_for_timeout(5_000)
        assert campaigns, "Shared profile must have at least one campaign"

        campaign_page_contrib.click_campaign(campaigns[0])
        url_match = re.search(r"/scouts/([^/]+)/campaigns/([^/?#]+)", contributor_pg.url)
        assert url_match, f"Expected /scouts/id/campaigns/id after clicking campaign; got: {contributor_pg.url}"
        camp_id = urllib.parse.unquote(url_match.group(2))

        order_page_contrib = OrderPage(contributor_pg)
        order_page_contrib.goto(profile_id, camp_id)
        order_page_contrib.create_order_first_product("Contributor Order Test", 1)
        assert order_page_contrib.has_order("Contributor Order Test"), (
            "Contributor with WRITE access must be able to create orders on the shared profile"
        )
    finally:
        contributor_context.close()

    contributor_email: str = os.environ["TEST_CONTRIBUTOR_EMAIL"]
    share_page.goto(profile_id)
    if share_page.has_shared_access(contributor_email):
        share_page.revoke_access(contributor_email)
