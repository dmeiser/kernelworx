import re
import time
import uuid

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class SharedCampaignsPage(BasePage):
    PATH: str = "/shared-campaigns"
    CREATE_PATH: str = "/shared-campaigns/create"

    _CREATE_SHARED_CAMPAIGN_BTN: str = "Create Shared Campaign"
    _CREATE_FIRST_BTN: str = "Create Your First Shared Campaign"
    _DEACTIVATE_BTN: str = "Deactivate"
    _EDIT_BTN: str = "Edit"
    _COPY_LINK_BTN: str = "Copy link"
    _QR_CODE_BTN: str = "View QR code"

    _SELECT_CATALOG_LABEL: str = "Select Catalog"
    _CAMPAIGN_NAME_LABEL: str = "Campaign Name"
    _CAMPAIGN_YEAR_LABEL: str = "Campaign Year"
    _UNIT_TYPE_LABEL: str = "Unit Type"
    _UNIT_NUMBER_LABEL: str = "Unit Number"
    _CITY_LABEL: str = "City"
    _STATE_LABEL: str = "State"
    _SUBMIT_BTN: str = "Create Shared Campaign"

    _EDIT_DIALOG_TITLE: str = "Edit Campaign SharedCampaign"
    _SAVE_CHANGES_BTN: str = "Save Changes"

    _DEACTIVATE_CONFIRM_BTN: str = "Deactivate"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self) -> None:
        self.navigate(self.PATH)
        self.wait_for_loading()
        expect(self.page.get_by_role("heading", name="My Shared Campaigns")).to_be_visible(timeout=15_000)

    def goto_create(self) -> None:
        self.navigate(self.CREATE_PATH)
        self.wait_for_loading()

    def goto_short_link(self, code: str) -> None:
        self.navigate(f"/c/{code}")
        self.wait_for_loading()

    def _create_button(self) -> Locator:
        return self.get_by_role_button(self._CREATE_SHARED_CAMPAIGN_BTN)

    def _create_first_button(self) -> Locator:
        return self.get_by_role_button(self._CREATE_FIRST_BTN)

    def _campaign_row(self, code: str) -> Locator:
        return self.page.get_by_role("row").filter(has_text=code)

    def _edit_button_for_code(self, code: str) -> Locator:
        return self._campaign_row(code).locator('[aria-label="Edit"]')

    def _deactivate_button_for_code(self, code: str) -> Locator:
        return self._campaign_row(code).locator('[aria-label="Deactivate"]')

    def _catalog_select(self) -> Locator:
        return (
            self.page.locator("div.MuiFormControl-root")
            .filter(has_text=self._SELECT_CATALOG_LABEL)
            .get_by_role("combobox")
        )

    def _campaign_name_input(self) -> Locator:
        return self.page.get_by_label(self._CAMPAIGN_NAME_LABEL)

    def _campaign_year_input(self) -> Locator:
        return self.page.get_by_label(self._CAMPAIGN_YEAR_LABEL)

    def _unit_type_select(self) -> Locator:
        return (
            self.page.locator("div.MuiFormControl-root").filter(has_text=self._UNIT_TYPE_LABEL).get_by_role("combobox")
        )

    def _unit_number_input(self) -> Locator:
        return self.page.get_by_label(self._UNIT_NUMBER_LABEL)

    def _city_input(self) -> Locator:
        return self.page.get_by_label(self._CITY_LABEL)

    def _state_input(self) -> Locator:
        return self.page.locator("div.MuiFormControl-root").filter(has_text=self._STATE_LABEL).get_by_role("combobox")

    def _submit_button(self) -> Locator:
        return self.get_by_role_button(self._SUBMIT_BTN)

    def _description_input(self) -> Locator:
        return self.page.get_by_label("Description (For Your Reference)")

    def _save_changes_button(self) -> Locator:
        return self.get_by_role_button(self._SAVE_CHANGES_BTN)

    def has_shared_campaign(self, code: str) -> bool:
        return self._campaign_row(code).first.is_visible()

    def get_visible_codes(self, timeout: int = 10_000) -> list[str]:
        code_re = re.compile(r"^[A-Z0-9]+(-[A-Z0-9]+)+$")
        data_rows = self.page.get_by_role("row").filter(has=self.page.get_by_role("button", name="Copy link"))
        try:
            expect(data_rows.first).to_be_visible(timeout=timeout)
        except AssertionError:
            return []
        code_cells = data_rows.locator("td:first-child").filter(has_text=code_re)
        return code_cells.all_inner_texts()

    def get_code_by_campaign_name(self, campaign_name: str) -> str | None:
        row = self.page.get_by_role("row").filter(has_text=campaign_name)
        if row.count() == 0:
            return None
        code_cell = row.first.locator("td:first-child")
        if code_cell.count() == 0:
            return None
        return code_cell.first.inner_text().strip()

    def click_create(self) -> None:
        header_btn = self._create_button()
        empty_btn = self._create_first_button()
        expect(header_btn.or_(empty_btn).first).to_be_visible(timeout=15_000)
        if header_btn.is_visible() and header_btn.is_enabled():
            header_btn.click()
        elif empty_btn.is_visible():
            empty_btn.click()
        else:
            self.goto_create()
            return
        self.page.wait_for_url("**/shared-campaigns/create", timeout=10_000)
        self.wait_for_loading()

    def _select_first_option(self, combobox: Locator) -> None:
        combobox.click()
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=5_000)
        option = listbox.locator('[role="option"]:not([aria-disabled="true"])').first
        expect(option).to_be_visible(timeout=5_000)
        option.click()
        expect(listbox).to_be_hidden(timeout=5_000)

    def create_shared_campaign(
        self,
        catalog_name: str | None = None,
        campaign_name: str | None = None,
    ) -> str:
        name = campaign_name or f"E2E Shared {uuid.uuid4().hex[:8]}"

        self._catalog_select().click()
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=5_000)

        enabled_options = listbox.locator('[role="option"]:not([aria-disabled="true"])')
        expect(enabled_options).not_to_have_count(0, timeout=5_000)

        if catalog_name:
            option = listbox.get_by_role("option", name=catalog_name)
            if option.count() == 0:
                option = enabled_options.first
        else:
            option = enabled_options.first

        expect(option).to_be_visible(timeout=5_000)
        option.click()
        expect(listbox).to_be_hidden(timeout=5_000)

        self._campaign_name_input().fill(name)
        self._campaign_year_input().fill(str(2026))

        self._unit_type_select().click()
        unit_listbox = self.page.get_by_role("listbox")
        expect(unit_listbox).to_be_visible(timeout=5_000)
        unit_listbox.locator('[data-value="Pack"]').click()
        expect(unit_listbox).to_be_hidden(timeout=5_000)

        self._unit_number_input().fill("123")
        self._city_input().fill("Lexington")
        self._state_input().fill("KY")

        self._submit_button().click()
        self.page.wait_for_url("**/shared-campaigns", timeout=15_000)
        self.wait_for_loading()
        self._wait_for_created_campaign(name)
        return name

    def _wait_for_created_campaign(self, campaign_name: str, timeout: int = 30) -> None:
        row = self.page.get_by_role("row").filter(has_text=campaign_name)
        deadline = time.monotonic() + timeout
        while True:
            try:
                expect(row.first).to_be_visible(timeout=2_000)
                return
            except AssertionError:
                pass
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"Shared campaign {campaign_name!r} did not appear in the list within {timeout}s after creation."
                ) from None
            self.page.reload()
            self.wait_for_loading()
            time.sleep(1)

    def edit_description(self, code: str, new_description: str) -> None:
        self._edit_button_for_code(code).click()
        dialog = self.wait_for_dialog(self._EDIT_DIALOG_TITLE)

        desc_input = self._description_input()
        desc_input.clear()
        desc_input.fill(new_description)

        self._save_changes_button().click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()

    def deactivate_shared_campaign(self, code: str) -> None:
        self._deactivate_button_for_code(code).click()
        dialog = self.wait_for_dialog("Deactivate Shared Campaign?")
        dialog.get_by_role("button", name=self._DEACTIVATE_CONFIRM_BTN, exact=True).click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()

    def join_shared_campaign(self, code: str, profile_id: str | None = None) -> None:
        self.goto_short_link(code)

        profile_select = self.page.get_by_role("combobox", name="Select Profile")
        profile_select.click()
        profile_listbox = self.page.get_by_role("listbox")
        expect(profile_listbox).to_be_visible(timeout=5_000)

        enabled_options = profile_listbox.locator('[role="option"]:not([aria-disabled="true"])')
        expect(enabled_options).not_to_have_count(0, timeout=5_000)

        option = enabled_options.first
        if profile_id:
            candidate_ids = {profile_id}
            if not profile_id.startswith("PROFILE#"):
                candidate_ids.add(f"PROFILE#{profile_id}")
            for candidate in candidate_ids:
                candidate_option = profile_listbox.locator(f'[role="option"][data-value="{candidate}"]')
                if candidate_option.count() > 0:
                    option = candidate_option
                    break

        expect(option).to_be_visible(timeout=5_000)
        option.click()
        expect(profile_listbox).to_be_hidden(timeout=5_000)

        submit = self.get_by_role_button("Create Campaign")
        expect(submit).to_be_enabled(timeout=5_000)
        submit.click()

        self.page.wait_for_url("**/campaigns/**", timeout=15_000)
        self.wait_for_loading()
