import os

from playwright.sync_api import Locator, Page, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .base_page import BasePage


class LoginPage(BasePage):
    PATH: str = "/login"

    _EMAIL_SEL: str = 'input[type="email"]'
    _PASSWORD_SEL: str = 'input[type="password"]'
    _SUBMIT_NAME: str = "Sign In"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self) -> None:
        self.navigate(self.PATH)
        expect(self._email_input()).to_be_visible()

    def _email_input(self) -> Locator:
        return self.page.locator(self._EMAIL_SEL)

    def _password_input(self) -> Locator:
        return self.page.locator(self._PASSWORD_SEL)

    def _submit_button(self) -> Locator:
        return self.get_by_role_button(self._SUBMIT_NAME)

    def login(self, email: str, password: str) -> None:
        self._email_input().fill(email)
        self._password_input().fill(password)
        self._submit_button().click()

    def answer_totp_challenge(self, secret: str | None = None) -> bool:
        mfa_input = self.page.locator('input[autocomplete="one-time-code"]')
        try:
            mfa_input.wait_for(state="visible", timeout=5_000)
        except PlaywrightTimeoutError:
            return False
        totp_secret = secret or os.environ.get("TEST_OWNER_TOTP_SECRET")
        if not totp_secret:
            raise EnvironmentError(
                "The login flow presented an MFA challenge but TEST_OWNER_TOTP_SECRET is not set. "
                "Re-run scripts/create-test-users.sh to provision a fresh TOTP device and refresh .env."
            )
        from tests.e2e.utils.totp import generate_totp

        mfa_input.fill(generate_totp(totp_secret))
        self.page.get_by_role("button", name="Verify").click()
        return True

    def wait_for_redirect(self, destination: str = "/home", timeout: int = 15_000) -> None:
        self.wait_for_url_contains(destination, timeout=timeout)

    def is_logged_in(self) -> bool:
        return self.PATH not in self.page.url

    def get_error_message(self) -> str:
        return self.get_visible_alert_text()
