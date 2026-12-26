import re
import urllib.parse

import pytest
from playwright.sync_api import Page

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.reports_page import ReportsPage


def _get_profile_id_from_url(url: str) -> str:
    match = re.search(r"/scouts/([^/]+)", url)
    assert match, f"Could not extract profile_id from URL: {url}"
    return urllib.parse.unquote(match.group(1))


def _get_campaign_id_from_url(url: str) -> str:
    match = re.search(r"/scouts/[^/]+/campaigns/([^/?#]+)", url)
    assert match, f"Could not extract campaign_id from URL: {url}"
    return urllib.parse.unquote(match.group(1))


@pytest.mark.smoke
def test_campaign_reports_tab_loads(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(ensure_owner_profile)
    owner_page.wait_for_url("**/campaigns**", timeout=10_000)
    profile_id = _get_profile_id_from_url(owner_page.url)
    campaign_page = CampaignPage(owner_page)

    campaign_names = campaign_page.get_campaign_names()
    if not campaign_names:
        campaign_page.create_campaign_first_catalog("Reports Smoke Test Campaign", profile_id)
        campaign_names = campaign_page.get_campaign_names()
    assert campaign_names, "Need at least one campaign to test the reports tab"

    campaign_page.click_campaign(campaign_names[0])
    campaign_id = _get_campaign_id_from_url(owner_page.url)

    reports = ReportsPage(owner_page)
    reports.goto(profile_id, campaign_id)

    assert "/reports" in owner_page.url, f"Expected /reports in URL; got: {owner_page.url}"
    assert reports.heading_is_visible(), "Expected h5 containing 'Reports' to be visible on the reports tab"
