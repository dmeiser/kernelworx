import urllib.parse

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class SharePage(BasePage):
    _MANAGE_SUFFIX: str = "/manage"
    _ACCEPT_PATH: str = "/accept-invite"

    _GENERATE_INVITE_BTN: str = "Generate New Invite"
    _INVITE_CODE_LABEL: str = "Invite Code"
    _ACCEPT_BTN: str = "Accept Invite"
    _REVOKE_TITLE: str = "Revoke access"

    _NEW_CODE_PREFIX: str = "New Invite Code:"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self, profile_id: str) -> None:
        encoded = urllib.parse.quote(profile_id, safe="")
        self.navigate(f"/scouts/{encoded}{self._MANAGE_SUFFIX}")
        self.wait_for_loading()

    def goto_accept(self) -> None:
        self.navigate(self._ACCEPT_PATH)
        expect(self._invite_code_input()).to_be_visible()

    def _generate_invite_button(self) -> Locator:
        return self.get_by_role_button(self._GENERATE_INVITE_BTN)

    def _invite_code_input(self) -> Locator:
        return self.page.get_by_label(self._INVITE_CODE_LABEL)

    def _accept_button(self) -> Locator:
        return self.page.get_by_role("main").get_by_role("button", name=self._ACCEPT_BTN, exact=True)

    def _new_invite_alert(self) -> Locator:
        return self.page.get_by_role("alert").filter(has_text=self._NEW_CODE_PREFIX)

    def _revoke_button_for(self, email: str) -> Locator:
        row = self.page.get_by_role("row").filter(has_text=email)
        return row.locator(f'[title="{self._REVOKE_TITLE}"]')

    def create_invite(self, permission_level: str = "READ") -> None:
        self._ensure_permission_checked(permission_level)
        self._generate_invite_button().click()
        expect(self._new_invite_alert()).to_be_visible(timeout=10_000)

    def _ensure_permission_checked(self, permission_level: str) -> None:
        label_text = (
            "Read (view campaigns and orders)" if permission_level == "READ" else "Write (edit campaigns and orders)"
        )
        checkbox = self.page.get_by_label(label_text, exact=False)
        if not checkbox.is_checked():
            checkbox.check()

    def get_invite_link(self) -> str:
        alert = self._new_invite_alert()
        if not alert.is_visible():
            return ""
        raw = alert.inner_text()
        return self._parse_invite_code(raw)

    @staticmethod
    def _parse_invite_code(alert_text: str) -> str:
        prefix = "New Invite Code:"
        if prefix not in alert_text:
            return ""
        after_prefix = alert_text.split(prefix, 1)[1].strip()
        return after_prefix.split()[0] if after_prefix.split() else ""

    def accept_invite(self, invite_code: str) -> None:
        self.goto_accept()
        self._invite_code_input().fill(invite_code)
        self._accept_button().click()
        expect(self.page.get_by_role("alert")).to_be_visible(timeout=15_000)

    def revoke_access(self, email: str) -> None:
        self._revoke_button_for(email).click()
        dialog = self.wait_for_dialog("Revoke Access?")
        dialog.get_by_role("button", name="Revoke", exact=True).click()
        self.wait_for_loading()
        cell = self.page.get_by_role("cell", name=email)
        if cell.first.is_visible():
            expect(cell.first).to_be_hidden(timeout=10_000)

    def has_shared_access(self, email: str) -> bool:
        cell = self.page.get_by_role("cell", name=email)
        return cell.first.is_visible()
