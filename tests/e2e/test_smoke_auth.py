import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.login_page import LoginPage
from tests.e2e.utils.auth import logout


@pytest.mark.smoke
def test_login_success(owner_page: Page) -> None:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_loading()
    assert dashboard.is_visible(), "Dashboard (/scouts) must be visible after navigating from /home"


@pytest.mark.smoke
def test_login_invalid_credentials(page: Page) -> None:
    login_page = LoginPage(page)
    login_page.goto()
    login_page.login("invalid@example-test.invalid", "WrongPassword123!")

    expect(page.get_by_role("alert").first).to_be_visible(timeout=15_000)
    error_text = login_page.get_error_message()
    assert error_text, "A non-empty error message must appear for invalid credentials"
    assert "/login" in page.url, "User must remain on /login after failing authentication"


@pytest.mark.smoke
def test_logout(owner_page: Page) -> None:
    logout(owner_page)
    assert "/login" in owner_page.url, "Browser must redirect to /login after the owner clicks 'Sign out'"
