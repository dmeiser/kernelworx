import time
import urllib.parse

from playwright.sync_api import Locator, Page, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .base_page import BasePage


class CampaignPage(BasePage):
    _CAMPAIGNS_SUFFIX: str = "/campaigns"

    _CAMPAIGN_NAME_LABEL: str = "Campaign Name"
    _PAGE_CATALOG_LABEL: str = "Select Catalog"
    _PAGE_PROFILE_LABEL: str = "Select Profile"
    _VIEW_ORDERS_BTN: str = "View Orders"
    _CREATE_CAMPAIGN_BTN: str = "Create Campaign"
    _NEW_CAMPAIGN_BTN: str = "New Campaign"

    _CAMPAIGN_HEADING_SEL: str = "div.MuiCard-root h3"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self, profile_id: str) -> None:
        encoded = urllib.parse.quote(profile_id, safe="")
        self.navigate(f"/scouts/{encoded}{self._CAMPAIGNS_SUFFIX}")
        self.wait_for_loading()

    def _new_campaign_button(self) -> Locator:
        return self.get_by_role_button(self._NEW_CAMPAIGN_BTN)

    def _campaign_name_input(self) -> Locator:
        return self.page.get_by_label(self._CAMPAIGN_NAME_LABEL)

    def _create_button(self) -> Locator:
        return self.get_by_role_button(self._CREATE_CAMPAIGN_BTN)

    def _campaign_headings(self) -> Locator:
        return self.page.locator(self._CAMPAIGN_HEADING_SEL)

    def _campaign_card_for(self, name: str) -> Locator:
        return self.page.locator("div.MuiCard-root").filter(has=self.page.locator("h3", has_text=name)).first

    def create_campaign_first_catalog(self, name: str, profile_id: str | None = None) -> None:
        self._create_campaign(name, profile_id=profile_id, catalog_name=None)

    def create_campaign_on_catalog(self, name: str, profile_id: str, catalog_name: str) -> None:
        self._create_campaign(name, profile_id=profile_id, catalog_name=catalog_name)

    def _create_campaign(self, name: str, *, profile_id: str | None, catalog_name: str | None) -> None:
        campaigns_url = self.page.url
        self._new_campaign_button().click()
        self.page.wait_for_url("**/create-campaign**", timeout=10_000)
        self.wait_for_loading()
        self._campaign_name_input().fill(name)

        profile_combobox = self.page.get_by_role("combobox", name=self._PAGE_PROFILE_LABEL)
        profile_combobox.click()
        profile_listbox = self.page.get_by_role("listbox")
        expect(profile_listbox).to_be_visible(timeout=5_000)

        loading_option = profile_listbox.locator('[role="option"]', has_text="Loading profiles...")
        enabled_options = profile_listbox.locator('[role="option"]:not([aria-disabled="true"])')
        if loading_option.count() > 0:
            expect(loading_option).to_have_count(0, timeout=5_000)
        expect(enabled_options.first).to_be_visible(timeout=5_000)

        if profile_id:
            candidate_ids = {profile_id}
            if not profile_id.startswith("PROFILE#"):
                candidate_ids.add(f"PROFILE#{profile_id}")

            value_selectors = ", ".join(f'[data-value="{candidate}"]' for candidate in candidate_ids)
            option = profile_listbox.locator(f'[role="option"]:not([aria-disabled="true"]):is({value_selectors})')
            try:
                expect(option).to_be_visible(timeout=5_000)
            except AssertionError as exc:
                available = [el.get_attribute("data-value") for el in enabled_options.all()]
                raise AssertionError(
                    f"Profile option for {profile_id!r} not found in create-campaign dropdown; "
                    f"available data-values: {available}"
                ) from exc
        else:
            option = enabled_options.first
            expect(option).to_be_visible(timeout=5_000)

        option.click()
        expect(profile_listbox).to_be_hidden(timeout=5_000)

        self.wait_for_loading()
        catalog_combobox = self.page.get_by_role("combobox", name=self._PAGE_CATALOG_LABEL)
        expect(catalog_combobox).to_be_visible(timeout=10_000)
        catalog_combobox.click()
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=5_000)

        self._select_catalog_option(listbox, catalog_name)
        self._create_button().click()
        self.page.wait_for_url("**/campaigns/**", timeout=15_000)
        self.page.goto(campaigns_url)
        self.wait_for_loading()
        deadline = time.monotonic() + 30
        while True:
            if self.has_campaign(name, timeout=1_000):
                break
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"Campaign {name!r} did not appear in the campaigns list within 30s after creation."
                )
            self.page.reload()
            self.wait_for_loading()
            time.sleep(1)

    def _select_catalog_option(self, listbox: Locator, catalog_name: str | None) -> None:
        loading_option = listbox.locator('[role="option"]', has_text="Loading catalogs...")
        enabled_options = listbox.locator('[role="option"]:not([aria-disabled="true"])')
        try:
            if loading_option.count() > 0:
                expect(loading_option).to_have_count(0, timeout=5_000)
            expect(enabled_options.first).to_be_visible(timeout=5_000)
        except AssertionError as exc:
            raise AssertionError(
                "No enabled catalog options found in dev environment. "
                "An admin must create at least one catalog before running e2e tests. "
                "See tests/e2e/README.md for prerequisites."
            ) from exc
        if catalog_name is None:
            enabled_options.first.click()
            return
        wanted = listbox.locator('[role="option"]:not([aria-disabled="true"])', has_text=catalog_name)
        try:
            expect(wanted.first).to_be_visible(timeout=5_000)
        except AssertionError as exc:
            available = [option.inner_text() for option in enabled_options.all()]
            raise AssertionError(
                f"Catalog option for {catalog_name!r} not found in the create-campaign dropdown; "
                f"available catalogs: {available}"
            ) from exc
        wanted.first.click()

    def click_campaign(self, name: str) -> None:
        card = self._campaign_card_for(name)
        expect(card).to_be_visible()
        card.get_by_role("button", name=self._VIEW_ORDERS_BTN, exact=True).click()
        self.page.wait_for_url("**/campaigns/**", timeout=10_000)
        self.wait_for_loading()

    def has_campaign(self, name: str, timeout: int = 10_000) -> bool:
        heading = self.page.locator(self._CAMPAIGN_HEADING_SEL, has_text=name)
        try:
            heading.first.wait_for(state="visible", timeout=timeout)
        except PlaywrightTimeoutError:
            return False
        return True

    def has_active_campaign(self, name: str, timeout: int = 10_000) -> bool:
        active_heading = self.page.get_by_role("heading", name="Active Campaigns").first
        try:
            active_heading.wait_for(state="visible", timeout=timeout)
        except PlaywrightTimeoutError:
            return False
        scope = active_heading.locator("xpath=..")
        heading = scope.locator(self._CAMPAIGN_HEADING_SEL, has_text=name)
        try:
            heading.first.wait_for(state="visible", timeout=timeout)
        except PlaywrightTimeoutError:
            return False
        return True

    def get_campaign_names(self) -> list[str]:
        return self._campaign_headings().all_inner_texts()

    def new_campaign_button_is_available(self, timeout: int = 10_000) -> bool:
        btn = self._new_campaign_button()
        try:
            expect(btn).to_be_visible(timeout=timeout)
            expect(btn).to_be_enabled(timeout=timeout)
        except AssertionError:
            return False
        return True

    def has_access_denied_alert(self) -> bool:
        alert = self.page.get_by_text("Profile not found or you don't have access to this profile.")
        return bool(alert.is_visible())
