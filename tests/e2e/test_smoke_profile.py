import os
import re
import urllib.parse
from uuid import uuid4

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect

from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.manage_page import ManagePage
from tests.e2e.pages.share_page import SharePage
from tests.e2e.utils.auth import login_as_contributor, login_as_readonly


@pytest.mark.smoke
def test_profile_visible_after_login(owner_page: Page, ensure_owner_profile: str) -> None:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()

    expect(dashboard._profile_headings().first).to_be_visible(timeout=10_000)

    names = dashboard.get_profile_names()
    assert names, "Owner dashboard must show at least one seller-profile card after login"
    assert ensure_owner_profile in names, (
        f"Expected profile '{ensure_owner_profile}' to appear on dashboard; found: {names}"
    )


@pytest.mark.smoke
def test_create_profile_via_ui(owner_page: Page) -> None:
    profile_name = f"UI Create Test {uuid4().hex[:12]}"

    dashboard = DashboardPage(owner_page)
    dashboard.goto()

    dashboard._create_scout_button().click()
    dialog = owner_page.get_by_role("dialog")
    owner_page.get_by_label("Scout Name").fill(profile_name)
    owner_page.get_by_role("button", name="Create Scout").click()
    expect(dialog).to_be_hidden(timeout=15_000)

    dashboard.wait_for_loading()
    dashboard.wait_for_profiles_loaded()

    names = dashboard.get_profile_names()
    assert profile_name in names, (
        f"Newly created profile '{profile_name}' was not found on the dashboard; visible names: {names}"
    )


@pytest.mark.smoke
def test_delete_profile(owner_page: Page) -> None:
    profile_name = f"Delete Me {uuid4().hex[:12]}"

    dashboard = DashboardPage(owner_page)
    dashboard.goto()

    dashboard._create_scout_button().click()
    dialog = owner_page.get_by_role("dialog")
    owner_page.get_by_label("Scout Name").fill(profile_name)
    owner_page.get_by_role("button", name="Create Scout").click()
    expect(dialog).to_be_hidden(timeout=15_000)
    dashboard.wait_for_loading()
    dashboard.wait_for_profiles_loaded()

    names_after_create = dashboard.get_profile_names()
    assert profile_name in names_after_create, (
        f"'{profile_name}' not on dashboard after creation; visible: {names_after_create}"
    )

    dashboard.click_profile(profile_name)
    match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
    assert match, f"Expected /scouts/{{id}}/campaigns after profile click; got: {owner_page.url}"
    profile_id = urllib.parse.unquote(match.group(1))

    manage = ManagePage(owner_page)
    manage.goto(profile_id)
    manage.delete_profile()

    names_after_delete: list[str] = []
    for _ in range(12):
        dashboard.goto()
        dashboard.wait_for_loading()
        dashboard.wait_for_profiles_loaded()
        names_after_delete = dashboard.get_profile_names()
        if profile_name not in names_after_delete:
            break
        owner_page.wait_for_timeout(5_000)

    assert profile_name not in names_after_delete, (
        f"'{profile_name}' still visible on dashboard after deletion; visible: {names_after_delete}"
    )


@pytest.mark.smoke
def test_transfer_ownership_ui(
    owner_page: Page,
    browser: Browser,
    ensure_owner_profile: str,
) -> None:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()

    dashboard.click_profile(ensure_owner_profile)
    match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
    assert match, f"Expected /scouts/{{id}}/campaigns after profile click; got: {owner_page.url}"
    profile_id = urllib.parse.unquote(match.group(1))

    owner_share = SharePage(owner_page)
    owner_share.goto(profile_id)
    owner_share.create_invite("READ")
    invite_code = owner_share.get_invite_link()
    assert invite_code, "Failed to generate a READ invite code for the test profile"

    readonly_context: BrowserContext = browser.new_context(ignore_https_errors=True)
    try:
        readonly_pg: Page = readonly_context.new_page()
        login_as_readonly(readonly_pg)
        readonly_share = SharePage(readonly_pg)
        readonly_share.accept_invite(invite_code)
    finally:
        readonly_context.close()

    manage = ManagePage(owner_page)
    manage.goto(profile_id)
    assert manage.transfer_ownership_button_is_visible(), (
        "Transfer Ownership button not found after creating a share on the profile"
    )

    manage.click_transfer_ownership()

    assert "/manage" in owner_page.url, (
        f"Expected to stay on manage page after dismissing confirm; got: {owner_page.url}"
    )


@pytest.mark.smoke
def test_rename_profile(owner_page: Page) -> None:
    profile_name = f"Rename Me {uuid4().hex[:12]}"
    new_name = f"Renamed {uuid4().hex[:12]}"

    dashboard = DashboardPage(owner_page)
    dashboard.goto()

    dashboard._create_scout_button().click()
    dialog = owner_page.get_by_role("dialog")
    owner_page.get_by_label("Scout Name").fill(profile_name)
    owner_page.get_by_role("button", name="Create Scout").click()
    expect(dialog).to_be_hidden(timeout=15_000)
    dashboard.wait_for_loading()
    dashboard.wait_for_profiles_loaded()

    names_after_create = dashboard.get_profile_names()
    assert profile_name in names_after_create, (
        f"'{profile_name}' not on dashboard after creation; visible: {names_after_create}"
    )

    dashboard.click_profile(profile_name)
    match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
    assert match, f"Expected /scouts/{{id}}/campaigns after profile click; got: {owner_page.url}"
    profile_id = urllib.parse.unquote(match.group(1))

    manage = ManagePage(owner_page)
    manage.goto(profile_id)
    manage.edit_seller_name(new_name)

    expect(owner_page.get_by_role("heading", name=f"Scout Management: {new_name}")).to_be_visible(timeout=10_000)

    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    names_after_rename = dashboard.get_profile_names()
    assert new_name in names_after_rename, (
        f"Renamed profile '{new_name}' not found on dashboard; visible: {names_after_rename}"
    )
    assert profile_name not in names_after_rename, (
        f"Old profile name '{profile_name}' still visible on dashboard; visible: {names_after_rename}"
    )


@pytest.mark.smoke
def test_complete_ownership_transfer(
    owner_page: Page,
    browser: Browser,
) -> None:
    profile_name = f"Transfer Me {uuid4().hex[:12]}"
    contributor_email = os.environ["TEST_CONTRIBUTOR_EMAIL"]

    dashboard = DashboardPage(owner_page)
    dashboard.goto()

    dashboard._create_scout_button().click()
    dialog = owner_page.get_by_role("dialog")
    owner_page.get_by_label("Scout Name").fill(profile_name)
    owner_page.get_by_role("button", name="Create Scout").click()
    expect(dialog).to_be_hidden(timeout=15_000)
    dashboard.wait_for_loading()
    dashboard.wait_for_profiles_loaded()

    names_after_create = dashboard.get_profile_names()
    assert profile_name in names_after_create, (
        f"'{profile_name}' not on dashboard after creation; visible: {names_after_create}"
    )

    dashboard.click_profile(profile_name)
    match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
    assert match, f"Expected /scouts/{{id}}/campaigns after profile click; got: {owner_page.url}"
    profile_id = urllib.parse.unquote(match.group(1))

    share = SharePage(owner_page)
    share.goto(profile_id)
    share.create_invite("WRITE")
    invite_code = share.get_invite_link()
    assert invite_code, "Failed to generate a WRITE invite code for the contributor"

    contributor_context: BrowserContext = browser.new_context(ignore_https_errors=True)
    try:
        contributor_pg: Page = contributor_context.new_page()
        login_as_contributor(contributor_pg)
        contributor_share = SharePage(contributor_pg)
        contributor_share.accept_invite(invite_code)

        manage = ManagePage(owner_page)
        manage.goto(profile_id)
        manage.transfer_ownership(contributor_email)

        owner_dashboard = DashboardPage(owner_page)
        owner_dashboard.goto()
        owner_dashboard.wait_for_profiles_loaded()
        owner_names = owner_dashboard.get_profile_names()
        assert profile_name not in owner_names, (
            f"Owner still sees '{profile_name}' after transfer; visible: {owner_names}"
        )

        contributor_dashboard = DashboardPage(contributor_pg)
        contributor_dashboard.goto()
        contributor_dashboard.wait_for_profiles_loaded()
        contributor_names = contributor_dashboard.get_profile_names()
        assert profile_name in contributor_names, (
            f"Contributor does not see '{profile_name}' after transfer; visible: {contributor_names}"
        )

        card = contributor_dashboard._profile_card_for(profile_name)
        expect(card.get_by_text("Owner")).to_be_visible(timeout=10_000)
        expect(card.get_by_role("button", name="Manage Scout", exact=True)).to_be_visible(timeout=10_000)
    finally:
        contributor_context.close()
