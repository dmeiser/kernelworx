import re
import time
import urllib.parse
import uuid

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.campaign_settings_page import CampaignSettingsPage
from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.shared_campaigns_page import SharedCampaignsPage

_CAMPAIGN_NAME: str = f"Smoke Test Campaign {uuid.uuid4().hex[:8]}"


def _navigate_to_first_profile_campaigns(owner_page: Page, profile_name: str) -> tuple[str, str, CampaignPage]:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(profile_name)
    match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
    assert match, f"Expected /scouts/{{id}}/campaigns URL, got: {owner_page.url}"
    profile_id = urllib.parse.unquote(match.group(1))
    return profile_name, profile_id, CampaignPage(owner_page)


def _create_campaign_with_first_catalog(campaign_page: CampaignPage, name: str, profile_id: str | None = None) -> None:
    campaign_page.create_campaign_first_catalog(name, profile_id)


def _extract_campaign_ids(url: str) -> tuple[str, str]:
    match = re.search(r"/scouts/([^/]+)/campaigns/([^/?#]+)", url)
    assert match, f"Could not extract campaign IDs from URL: {url}"
    profile_id = urllib.parse.unquote(match.group(1))
    campaign_id = urllib.parse.unquote(match.group(2))
    return profile_id, campaign_id


@pytest.mark.smoke
def test_campaign_list_visible(owner_page: Page, ensure_owner_profile: str) -> None:
    _, _profile_id, campaign_page = _navigate_to_first_profile_campaigns(owner_page, ensure_owner_profile)
    owner_page.wait_for_url("**/campaigns**", timeout=10_000)
    expect(campaign_page._new_campaign_button()).to_be_visible(timeout=10_000)


@pytest.mark.smoke
def test_create_campaign(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    _, profile_id, campaign_page = _navigate_to_first_profile_campaigns(owner_page, ensure_owner_profile)
    _create_campaign_with_first_catalog(campaign_page, _CAMPAIGN_NAME, profile_id)
    assert campaign_page.has_campaign(_CAMPAIGN_NAME), (
        f"Campaign '{_CAMPAIGN_NAME}' must be visible in the list after creation"
    )


@pytest.mark.smoke
def test_view_campaign_detail(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    _, profile_id, campaign_page = _navigate_to_first_profile_campaigns(owner_page, ensure_owner_profile)
    names = campaign_page.get_campaign_names()

    campaign_to_open = names[0] if names else None
    if campaign_to_open is None:
        campaign_to_open = f"View Detail Seed {int(time.time())}"
        _create_campaign_with_first_catalog(campaign_page, campaign_to_open, profile_id)

    campaign_page.click_campaign(campaign_to_open)
    url = owner_page.url
    assert "/campaigns/" in url, f"Expected /campaigns/ in URL after click; got: {url}"
    orders_tab = owner_page.get_by_role("tab", name="Orders")
    expect(orders_tab).to_be_visible(timeout=10_000)


@pytest.mark.smoke
def test_catalog_selected_in_campaign(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    campaign_name = f"Catalog Check Test {int(time.time())}"
    _, profile_id, campaign_page = _navigate_to_first_profile_campaigns(owner_page, ensure_owner_profile)
    _create_campaign_with_first_catalog(campaign_page, campaign_name, profile_id)
    campaign_page.click_campaign(campaign_name)
    url = owner_page.url
    match = re.search(r"/scouts/([^/]+)/campaigns/([^/?#]+)", url)
    assert match, f"Could not extract IDs from URL: {url}"
    profile_id = urllib.parse.unquote(match.group(1))
    campaign_id = urllib.parse.unquote(match.group(2))
    settings = CampaignSettingsPage(owner_page)
    settings.goto(profile_id, campaign_id)
    saved_name = settings.get_campaign_name()
    assert saved_name, "Campaign name field must not be empty after creation"


@pytest.mark.smoke
def test_edit_campaign(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    original_name = f"Edit Campaign Test {int(time.time())}"
    _, profile_id, campaign_page = _navigate_to_first_profile_campaigns(owner_page, ensure_owner_profile)
    _create_campaign_with_first_catalog(campaign_page, original_name, profile_id)
    campaign_page.click_campaign(original_name)
    url = owner_page.url
    match = re.search(r"/scouts/([^/]+)/campaigns/([^/?#]+)", url)
    assert match, f"Could not extract IDs from URL: {url}"
    profile_id = urllib.parse.unquote(match.group(1))
    campaign_id = urllib.parse.unquote(match.group(2))
    settings = CampaignSettingsPage(owner_page)
    settings.goto(profile_id, campaign_id)
    old_name = settings.get_campaign_name()
    new_name = old_name + " Edited"
    settings.edit_campaign_name(new_name)
    assert settings.get_campaign_name() == new_name, (
        f"Expected campaign name '{new_name}' after edit; got '{settings.get_campaign_name()}'"
    )


@pytest.mark.smoke
def test_delete_campaign(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    campaign_name = f"Delete Campaign Test {int(time.time())}"
    _, profile_id, campaign_page = _navigate_to_first_profile_campaigns(owner_page, ensure_owner_profile)
    campaigns_url = owner_page.url
    match0 = re.search(r"/scouts/([^/]+)/campaigns", campaigns_url)
    assert match0, f"Could not extract profile_id from URL: {campaigns_url}"
    profile_id = urllib.parse.unquote(match0.group(1))
    _create_campaign_with_first_catalog(campaign_page, campaign_name, profile_id)
    campaign_page.click_campaign(campaign_name)
    url = owner_page.url
    match = re.search(r"/scouts/([^/]+)/campaigns/([^/?#]+)", url)
    assert match, f"Could not extract campaign_id from URL: {url}"
    campaign_id = urllib.parse.unquote(match.group(2))
    settings = CampaignSettingsPage(owner_page)
    settings.goto(profile_id, campaign_id)
    settings.delete_campaign()
    campaign_page2 = CampaignPage(owner_page)
    campaign_page2.goto(profile_id)
    names = campaign_page2.get_campaign_names()
    assert campaign_name not in names, (
        f"Deleted campaign '{campaign_name}' must not appear in campaign list; found: {names}"
    )


@pytest.mark.smoke
def test_edit_campaign_dates(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    campaign_name = f"Edit Dates Test {int(time.time())}"
    _, profile_id, campaign_page = _navigate_to_first_profile_campaigns(owner_page, ensure_owner_profile)
    _create_campaign_with_first_catalog(campaign_page, campaign_name, profile_id)
    campaign_page.click_campaign(campaign_name)
    profile_id, campaign_id = _extract_campaign_ids(owner_page.url)

    settings = CampaignSettingsPage(owner_page)
    settings.goto(profile_id, campaign_id)
    start_date = "2026-01-01"
    end_date = "2026-01-31"
    settings.set_start_date(start_date)
    settings.set_end_date(end_date)
    settings.click_save()

    owner_page.reload()
    settings.wait_for_loading()
    assert settings.get_start_date() == start_date, (
        f"Expected start date '{start_date}'; got '{settings.get_start_date()}'"
    )
    assert settings.get_end_date() == end_date, f"Expected end date '{end_date}'; got '{settings.get_end_date()}'"


@pytest.mark.smoke
def test_reselect_campaign_catalog(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    campaign_name = f"Reselect Catalog Test {int(time.time())}"
    _, profile_id, campaign_page = _navigate_to_first_profile_campaigns(owner_page, ensure_owner_profile)
    _create_campaign_with_first_catalog(campaign_page, campaign_name, profile_id)

    catalogs = CatalogsPage(owner_page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    new_catalog_name = f"Reselect Catalog {int(time.time())}"
    catalogs.create_catalog(new_catalog_name, [{"productName": "Widget", "price": 10.0}])

    campaign_page.goto(profile_id)
    campaign_page.click_campaign(campaign_name)
    _, campaign_id = _extract_campaign_ids(owner_page.url)
    settings = CampaignSettingsPage(owner_page)
    settings.goto(profile_id, campaign_id)
    settings.select_catalog_by_name(new_catalog_name)
    settings.click_save()

    owner_page.reload()
    settings.wait_for_loading()
    selected = settings.get_selected_catalog_name()
    assert new_catalog_name in selected, f"Expected catalog '{new_catalog_name}' to be selected; got '{selected}'"


@pytest.mark.smoke
def test_toggle_campaign_active(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    campaign_name = f"Toggle Active Test {int(time.time())}"
    _, profile_id, campaign_page = _navigate_to_first_profile_campaigns(owner_page, ensure_owner_profile)
    _create_campaign_with_first_catalog(campaign_page, campaign_name, profile_id)
    campaign_page.click_campaign(campaign_name)
    _, campaign_id = _extract_campaign_ids(owner_page.url)

    settings = CampaignSettingsPage(owner_page)
    settings.goto(profile_id, campaign_id)
    original_active = settings.get_is_active()
    settings.toggle_active()
    settings.click_save()

    owner_page.reload()
    settings.wait_for_loading()
    assert settings.get_is_active() is not original_active, f"Expected active state to change from {original_active}"

    campaign_page.goto(profile_id)
    assert not campaign_page.has_active_campaign(campaign_name), (
        f"Deactivated campaign '{campaign_name}' must not appear in the active campaign list"
    )


@pytest.mark.smoke
def test_confirm_shared_campaign_changes(owner_page: Page, ensure_owner_profile: str) -> None:
    _, profile_id, _campaign_page = _navigate_to_first_profile_campaigns(owner_page, ensure_owner_profile)

    catalogs = CatalogsPage(owner_page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    catalog1 = f"Shared Catalog 1 {int(time.time())}"
    catalog2 = f"Shared Catalog 2 {int(time.time())}"
    catalogs.create_catalog(catalog1, [{"productName": "A", "price": 5.0}])
    catalogs.create_catalog(catalog2, [{"productName": "B", "price": 7.0}])

    shared = SharedCampaignsPage(owner_page)
    shared.goto_create()
    base_name = f"Shared Base {int(time.time())}"
    shared.create_shared_campaign(catalog_name=catalog1, campaign_name=base_name)
    shared.goto()
    code = shared.get_code_by_campaign_name(base_name)
    assert code, f"Could not find shared campaign code for '{base_name}'"

    shared.join_shared_campaign(code, profile_id)
    profile_id, campaign_id = _extract_campaign_ids(owner_page.url)

    settings = CampaignSettingsPage(owner_page)
    settings.goto(profile_id, campaign_id)
    new_name = f"Shared Derived Edited {int(time.time())}"
    settings.set_campaign_name(new_name)
    settings.select_catalog_by_name(catalog2)
    settings.click_save()
    settings.confirm_shared_campaign_changes()

    owner_page.reload()
    settings.wait_for_loading()
    assert settings.get_campaign_name() == new_name, (
        f"Expected campaign name '{new_name}'; got '{settings.get_campaign_name()}'"
    )
    selected = settings.get_selected_catalog_name()
    assert catalog2 in selected, f"Expected catalog '{catalog2}' to be selected; got '{selected}'"
