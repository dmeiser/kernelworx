import re
import time
import urllib.parse
import uuid

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect

from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.shared_campaigns_page import SharedCampaignsPage
from tests.e2e.utils.auth import login_as_owner


def _unique_campaign_name(base: str) -> str:
    prefix = f"E{uuid.uuid4().hex[:3].upper()}"
    return f"{prefix} {base} {int(time.time())}"


def _code_for_campaign_name(page: Page, campaign_name: str) -> str:
    row = page.get_by_role("row").filter(has_text=campaign_name)
    expect(row).to_be_visible(timeout=10_000)
    code = row.get_by_role("cell").filter(has_text=re.compile(r"^[A-Z0-9]+(-[A-Z0-9]+)+$")).inner_text()
    return code


def _navigate_to_shared_campaigns(owner_page: Page) -> SharedCampaignsPage:
    shared = SharedCampaignsPage(owner_page)
    shared.goto()
    return shared


def _extract_profile_id(owner_page: Page) -> str:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    names = dashboard.get_profile_names()
    assert names, "Owner must have at least one seller profile"
    dashboard.click_profile(names[0])
    match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
    assert match, f"Expected /scouts/{{id}}/campaigns URL; got: {owner_page.url}"
    return urllib.parse.unquote(match.group(1))


@pytest.mark.smoke
def test_shared_campaigns_list_loads(owner_page: Page) -> None:
    _navigate_to_shared_campaigns(owner_page)
    assert owner_page.get_by_text("My Shared Campaigns").first.is_visible(), (
        "Shared campaigns page header must be visible"
    )


@pytest.mark.smoke
def test_create_shared_campaign(owner_page: Page) -> None:
    shared = _navigate_to_shared_campaigns(owner_page)
    shared.click_create()

    campaign_name = _unique_campaign_name("Shared Create")
    shared.create_shared_campaign(campaign_name=campaign_name)
    assert "/shared-campaigns" in owner_page.url, (
        f"Expected redirect to /shared-campaigns after creation; got: {owner_page.url}"
    )
    expect(owner_page.get_by_role("row").filter(has_text=campaign_name)).to_be_visible(timeout=10_000)


@pytest.mark.smoke
def test_edit_shared_campaign(owner_page: Page) -> None:
    shared = _navigate_to_shared_campaigns(owner_page)
    shared.click_create()

    campaign_name = _unique_campaign_name("Shared Edit")
    shared.create_shared_campaign(campaign_name=campaign_name)
    code = _code_for_campaign_name(owner_page, campaign_name)

    new_description = f"Updated description {int(time.time())}"
    shared.edit_description(code, new_description)
    assert shared.has_shared_campaign(code), "Edited shared campaign must still be visible"


@pytest.mark.smoke
def test_deactivate_shared_campaign(owner_page: Page) -> None:
    shared = _navigate_to_shared_campaigns(owner_page)
    shared.click_create()

    campaign_name = _unique_campaign_name("Shared Deactivate")
    shared.create_shared_campaign(campaign_name=campaign_name)
    code = _code_for_campaign_name(owner_page, campaign_name)

    shared.deactivate_shared_campaign(code)
    expect(shared._campaign_row(code)).to_be_hidden(timeout=10_000)


@pytest.mark.smoke
def test_join_shared_campaign_creates_campaign(owner_page: Page, browser: Browser, ensure_owner_profile: str) -> None:
    shared = _navigate_to_shared_campaigns(owner_page)
    shared.click_create()
    campaign_name = _unique_campaign_name("Shared Join")
    shared.create_shared_campaign(campaign_name=campaign_name)
    code = _code_for_campaign_name(owner_page, campaign_name)

    join_context: BrowserContext = browser.new_context(ignore_https_errors=True)
    join_page: Page = join_context.new_page()
    try:
        login_as_owner(join_page)
        profile_id = _extract_profile_id(join_page)

        join_shared = SharedCampaignsPage(join_page)
        join_shared.join_shared_campaign(code, profile_id)
        assert "/campaigns/" in join_page.url, f"Expected campaign detail URL after joining; got: {join_page.url}"
    finally:
        join_context.close()
