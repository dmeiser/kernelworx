from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class UserSettingsPage(BasePage):
    PATH: str = "/account/settings"

    _EDIT_PROFILE_BTN: str = "Edit Profile"
    _DIALOG_TITLE: str = "Edit Profile Information"
    _FIRST_NAME_LABEL: str = "First Name"
    _LAST_NAME_LABEL: str = "Last Name"
    _CITY_LABEL: str = "City"
    _STATE_LABEL: str = "State"
    _SAVE_CHANGES_BTN: str = "Save Changes"
    _DETAIL_ROW_SEL: str = "li"
    _DETAIL_VALUE_SEL: str = ".MuiListItemText-secondary"

    _CURRENT_PASSWORD_LABEL: str = "Current Password"
    _NEW_PASSWORD_LABEL: str = "New Password"
    _CONFIRM_PASSWORD_LABEL: str = "Confirm New Password"
    _CHANGE_PASSWORD_BTN: str = "Change Password"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self) -> None:
        self.navigate(self.PATH)
        self.wait_for_loading()

    def _edit_profile_button(self) -> Locator:
        return self.get_by_role_button(self._EDIT_PROFILE_BTN)

    def _first_name_input(self) -> Locator:
        return self.page.get_by_label(self._FIRST_NAME_LABEL)

    def _last_name_input(self) -> Locator:
        return self.page.get_by_label(self._LAST_NAME_LABEL)

    def _city_input(self) -> Locator:
        return self.page.get_by_label(self._CITY_LABEL)

    def _state_input(self) -> Locator:
        return self.page.get_by_label(self._STATE_LABEL)

    def _save_changes_button(self) -> Locator:
        return self.get_by_role_button(self._SAVE_CHANGES_BTN)

    def _detail_row(self, label: str) -> Locator:
        return self.page.locator(self._DETAIL_ROW_SEL).filter(has_text=label).first

    def _detail_value(self, label: str) -> Locator:
        return self._detail_row(label).locator(self._DETAIL_VALUE_SEL)

    def get_given_name(self) -> str:
        value = self._detail_value(self._FIRST_NAME_LABEL)
        expect(value).to_be_visible(timeout=10_000)
        return value.inner_text()

    def get_city(self) -> str:
        value = self._detail_value(self._CITY_LABEL)
        expect(value).to_be_visible(timeout=10_000)
        return value.inner_text()

    def edit_given_name_and_city(self, given_name: str, city: str) -> None:
        self._edit_profile_button().click()
        dialog = self.wait_for_dialog(self._DIALOG_TITLE)
        self._first_name_input().fill(given_name)
        self._city_input().fill(city)
        self._save_changes_button().click()
        expect(dialog).to_be_hidden(timeout=10_000)
        self.wait_for_loading()

    def _current_password_input(self) -> Locator:
        return self.page.get_by_role("textbox", name=self._CURRENT_PASSWORD_LABEL, exact=True)

    def _new_password_input(self) -> Locator:
        return self.page.get_by_role("textbox", name=self._NEW_PASSWORD_LABEL, exact=True)

    def _confirm_password_input(self) -> Locator:
        return self.page.get_by_role("textbox", name=self._CONFIRM_PASSWORD_LABEL, exact=True)

    def _change_password_button(self) -> Locator:
        return self.get_by_role_button(self._CHANGE_PASSWORD_BTN)

    def change_password(self, current_password: str, new_password: str) -> None:
        self._current_password_input().fill(current_password)
        self._new_password_input().fill(new_password)
        self._confirm_password_input().fill(new_password)
        self._change_password_button().click()
        self.wait_for_loading()

    def password_change_succeeded(self) -> bool:
        alert = self.page.get_by_role("alert").filter(has_text="Password changed successfully")
        try:
            expect(alert.first).to_be_visible(timeout=10_000)
            return True
        except AssertionError:
            return False
