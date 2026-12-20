import re
import urllib.parse

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class CampaignSettingsPage(BasePage):
    _SETTINGS_SUFFIX: str = "/settings"
    _CAMPAIGN_NAME_LABEL: str = "Campaign Name"
    _START_DATE_LABEL: str = "Start Date"
    _END_DATE_LABEL: str = "End Date (Optional)"
    _CATALOG_LABEL: str = "Product Catalog"
    _ACTIVE_LABEL: str = "Campaign is Active"
    _SAVE_BTN: str = "Save Changes"
    _DELETE_BTN: str = "Delete Campaign"
    _DELETE_DIALOG_TITLE: str = "Delete Campaign?"
    _CONFIRM_DELETE_BTN: str = "Delete Permanently"
    _SHARED_CONFIRM_TITLE: str = "Confirm Changes to Shared Campaign"
    _SAVE_ANYWAY_BTN: str = "Save Anyway"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self, profile_id: str, campaign_id: str) -> None:
        enc_profile = urllib.parse.quote(profile_id, safe="")
        enc_campaign = urllib.parse.quote(campaign_id, safe="")
        self.navigate(f"/scouts/{enc_profile}/campaigns/{enc_campaign}{self._SETTINGS_SUFFIX}")
        self.wait_for_loading()

    def _campaign_name_input(self) -> Locator:
        return self.page.get_by_label(self._CAMPAIGN_NAME_LABEL)

    def _start_date_input(self) -> Locator:
        return self.page.get_by_label(self._START_DATE_LABEL)

    def _end_date_input(self) -> Locator:
        return self.page.get_by_label(self._END_DATE_LABEL)

    def _catalog_select(self) -> Locator:
        return self.page.locator('.MuiFormControl-root:has(label:has-text("Product Catalog")) [role="combobox"]')

    def _active_switch(self) -> Locator:
        return self.page.get_by_label(self._ACTIVE_LABEL)

    def get_campaign_name(self) -> str:
        return self._campaign_name_input().input_value()

    def get_start_date(self) -> str:
        return self._start_date_input().input_value()

    def get_end_date(self) -> str:
        return self._end_date_input().input_value()

    def get_selected_catalog_name(self) -> str:
        select = self._catalog_select()
        for _ in range(15):
            text = select.inner_text()
            if text and text.strip().replace("\u200b", ""):
                return text
            self.page.wait_for_timeout(200)
        return select.inner_text()

    def get_is_active(self) -> bool:
        return bool(self._active_switch().is_checked())

    def set_campaign_name(self, new_name: str) -> None:
        name_input = self._campaign_name_input()
        name_input.clear()
        name_input.fill(new_name)

    def edit_campaign_name(self, new_name: str) -> None:
        self.set_campaign_name(new_name)
        self.click_save()

    def set_start_date(self, value: str) -> None:
        date_input = self._start_date_input()
        date_input.clear()
        date_input.fill(value)

    def set_end_date(self, value: str) -> None:
        date_input = self._end_date_input()
        date_input.clear()
        date_input.fill(value)

    def select_catalog_by_name(self, name: str, timeout: int = 10_000) -> None:
        self._catalog_select().click()
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=5_000)

        exact_option = listbox.get_by_role("option", name=name, exact=True)
        substring_options = listbox.locator('[role="option"]').filter(has_text=re.compile(re.escape(name)))
        try:
            expect(exact_option.or_(substring_options)).to_be_visible(timeout=timeout)
        except AssertionError as exc:
            raise AssertionError(f"Catalog option '{name}' not found in dropdown") from exc

        option = exact_option if exact_option.count() > 0 else substring_options.first
        option.click()
        expect(listbox).to_be_hidden(timeout=5_000)

    def toggle_active(self) -> None:
        switch = self._active_switch()
        if switch.is_checked():
            switch.uncheck()
        else:
            switch.check()

    def _wait_for_save_mutation(self) -> None:
        saving_button = self.page.get_by_role("button", name="Saving...", exact=True)
        save_button = self.get_by_role_button(self._SAVE_BTN)
        expect(saving_button.or_(save_button)).to_be_visible(timeout=5_000)
        expect(save_button).to_be_visible(timeout=15_000)
        self.wait_for_loading()

    def click_save(self) -> None:
        self.get_by_role_button(self._SAVE_BTN).click()

        saving_button = self.page.get_by_role("button", name="Saving...", exact=True)
        dialog = self.page.get_by_role("dialog")
        expect(saving_button.or_(dialog)).to_be_visible(timeout=5_000)
        if dialog.is_visible():
            return

        self._wait_for_save_mutation()

    def confirm_shared_campaign_changes(self) -> None:
        dialog = self.wait_for_dialog(self._SHARED_CONFIRM_TITLE)
        dialog.get_by_role("button", name=self._SAVE_ANYWAY_BTN, exact=True).click()
        self._wait_for_save_mutation()

    def delete_campaign(self) -> None:
        self.get_by_role_button(self._DELETE_BTN).click()
        dialog = self.wait_for_dialog(self._DELETE_DIALOG_TITLE)
        dialog.get_by_role("button", name=self._CONFIRM_DELETE_BTN).click()
        self.page.wait_for_url("**/campaigns", timeout=20_000)
        self.wait_for_loading()
