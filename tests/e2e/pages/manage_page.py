import urllib.parse

from playwright.sync_api import Locator, Page, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .base_page import BasePage
from .dashboard_page import DashboardPage


class ManagePage(BasePage):
    _MANAGE_SUFFIX: str = "/manage"
    _SELLER_NAME_LABEL: str = "Seller Name"
    _SAVE_BTN: str = "Save Changes"
    _DELETE_SCOUT_BTN: str = "Delete Scout"
    _DELETE_PERM_BTN: str = "Delete Permanently"
    _DELETE_DIALOG_TITLE: str = "Delete Seller Profile?"
    _TRANSFER_BTN: str = "Transfer Ownership"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self, profile_id: str) -> None:
        encoded = urllib.parse.quote(profile_id, safe="")
        self.navigate(f"/scouts/{encoded}{self._MANAGE_SUFFIX}")
        self.wait_for_loading()

    def _seller_name_input(self) -> Locator:
        return self.page.get_by_label(self._SELLER_NAME_LABEL)

    def get_seller_name(self) -> str:
        return self._seller_name_input().input_value()

    def transfer_ownership_button_is_visible(self, timeout: int = 10_000) -> bool:
        btn = self.page.get_by_role("button", name=self._TRANSFER_BTN, exact=True).first
        try:
            btn.wait_for(state="visible", timeout=timeout)
        except PlaywrightTimeoutError:
            return False
        return btn.is_enabled()

    def edit_seller_name(self, new_name: str) -> None:
        name_input = self._seller_name_input()
        name_input.clear()
        name_input.fill(new_name)
        self.get_by_role_button(self._SAVE_BTN).click()
        self.wait_for_loading()
        expect(self.page.get_by_role("heading", name=f"Scout Management: {new_name}")).to_be_visible(timeout=15_000)

    def delete_profile(self) -> None:
        self.get_by_role_button(self._DELETE_SCOUT_BTN).click()
        dialog = self.wait_for_dialog(self._DELETE_DIALOG_TITLE)
        dialog.get_by_role("button", name=self._DELETE_PERM_BTN, exact=True).click()
        self.page.wait_for_url("**/scouts", timeout=20_000)
        self.wait_for_loading()

    def click_transfer_ownership(self) -> None:
        self.page.get_by_role("button", name=self._TRANSFER_BTN, exact=True).first.click()
        self.wait_for_loading()

    def transfer_ownership(self, target_email: str) -> None:
        row = self.page.get_by_role("row").filter(has_text=target_email)
        expect(row.first).to_be_visible(timeout=15_000)
        row.get_by_role("button", name=self._TRANSFER_BTN, exact=True).click()
        dialog = self.wait_for_dialog("Transfer Ownership?")
        dialog.get_by_role("button", name="Transfer", exact=True).click()
        self.page.wait_for_url("**/scouts", timeout=20_000)
        self.wait_for_loading()

    def is_profile_on_dashboard(self, profile_name: str) -> bool:
        dashboard = DashboardPage(self.page)
        dashboard.goto()
        dashboard.wait_for_profiles_loaded()
        return profile_name in dashboard.get_profile_names()
