import os
import pathlib
import time

from playwright.sync_api import Locator, Page, expect


class BasePage:
    _SPINNER: str = "[role='progressbar']"

    def __init__(self, page: Page) -> None:
        self.page = page

    def navigate(self, path: str = "") -> None:
        base_url = os.getenv("E2E_BASE_URL", "https://localhost:5173").rstrip("/")
        self.page.goto(f"{base_url}/")
        if path:
            self.page.evaluate(
                """(path) => {
                    window.history.pushState(null, '', path);
                    window.dispatchEvent(new PopStateEvent('popstate'));
                }""",
                path,
            )

    def wait_for_url_contains(self, fragment: str, timeout: int = 10_000) -> None:
        self.page.wait_for_url(f"**{fragment}**", timeout=timeout)

    def wait_for_loading(self, timeout: int = 15_000) -> None:
        spinner = self.page.locator(self._SPINNER)
        deadline = time.monotonic() + timeout / 1000
        hidden_ms = 0
        while time.monotonic() < deadline:
            any_visible = any(element.is_visible() for element in spinner.all())
            if any_visible:
                hidden_ms = 0
            else:
                hidden_ms += 100
                if hidden_ms >= 300:
                    return
            self.page.wait_for_timeout(100)

    def wait_for_dialog(self, title: str, timeout: int = 5_000) -> Locator:
        dialog = self.page.get_by_role("dialog")
        expect(dialog).to_be_visible(timeout=timeout)
        expect(dialog.get_by_role("heading", name=title)).to_be_visible(timeout=timeout)
        return dialog

    def get_by_role_button(self, accessible_name: str) -> Locator:
        return self.page.get_by_role("button", name=accessible_name, exact=True)

    def get_visible_alert_text(self) -> str:
        alert = self.page.get_by_role("alert").first
        if alert.is_visible():
            return alert.inner_text()
        return ""

    def screenshot(self, name: str) -> None:
        pathlib.Path("test-results").mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=f"test-results/{name}.png")
