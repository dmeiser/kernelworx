import os

from playwright.sync_api import Page

from tests.e2e.pages.login_page import LoginPage


def _require_env(key: str) -> str:
    value = os.environ.get(key)
    if not value:
        raise EnvironmentError(
            f"Required environment variable '{key}' is not set. "
            "Copy .env.example to .env and fill in test user credentials. "
            "See tests/e2e/README.md for setup instructions."
        )
    return value


def _base_url() -> str:
    return os.getenv("E2E_BASE_URL", "https://localhost:5173").rstrip("/")


def _answer_totp_challenge(page: Page) -> bool:
    return LoginPage(page).answer_totp_challenge()


def login(page: Page, email: str, password: str) -> None:
    login_page = LoginPage(page)
    login_page.goto()
    login_page.login(email, password)
    login_page.answer_totp_challenge()
    login_page.wait_for_redirect()


def login_as_owner(page: Page) -> None:
    email = _require_env("TEST_OWNER_EMAIL")
    password = _require_env("TEST_OWNER_PASSWORD")
    login(page, email, password)


def login_as_contributor(page: Page) -> None:
    email = _require_env("TEST_CONTRIBUTOR_EMAIL")
    password = _require_env("TEST_CONTRIBUTOR_PASSWORD")
    login(page, email, password)


def login_as_readonly(page: Page) -> None:
    email = _require_env("TEST_READONLY_EMAIL")
    password = _require_env("TEST_READONLY_PASSWORD")
    login(page, email, password)


def logout(page: Page) -> None:
    page.goto(f"{_base_url()}/home")
    page.locator("header").get_by_role("button", name="Sign out").click()
    page.wait_for_url("**/login", timeout=10_000)
