import pytest
from playwright.sync_api import Page

from tests.e2e.pages.public_pages import PublicPages


@pytest.mark.smoke
def test_landing_page_loads(page: Page) -> None:
    public = PublicPages(page)
    public.goto_landing()
    assert public.landing_is_visible(), "Landing page hero heading must be visible"
    public.expect_landing_primary_cta()


@pytest.mark.smoke
def test_privacy_policy_page_loads(page: Page) -> None:
    public = PublicPages(page)
    public.goto_privacy()
    assert public.privacy_is_visible(), "Privacy Policy heading must be visible"


@pytest.mark.smoke
def test_story_page_loads(page: Page) -> None:
    public = PublicPages(page)
    public.goto_story()
    assert public.story_is_visible(), "Story page heading must be visible"


@pytest.mark.smoke
def test_public_pages_header_navigation(page: Page) -> None:
    public = PublicPages(page)
    public.goto_landing()
    page.get_by_role("banner").get_by_role("link", name="Our story").first.click()
    page.wait_for_url("**/story", timeout=10_000)
    assert public.story_is_visible(), "Story page must be reachable from the landing header"
