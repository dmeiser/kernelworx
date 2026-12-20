import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.base_page import BasePage


@pytest.mark.smoke
def test_settings_page_loads(owner_page: Page) -> None:
    base = BasePage(owner_page)
    base.navigate("/settings")
    base.wait_for_loading()

    assert "/settings" in owner_page.url, f"Expected URL to contain '/settings'; got: {owner_page.url}"

    heading = owner_page.get_by_role("heading").first
    expect(heading).to_be_visible(timeout=10_000)
