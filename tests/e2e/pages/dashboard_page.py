from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class DashboardPage(BasePage):
    PATH: str = "/scouts"

    _PROFILE_NAME_SEL: str = "div.MuiCard-root h3"

    _CREATE_SCOUT_TEXT: str = "Create Scout"
    _VIEW_CAMPAIGNS_TEXT: str = "View All Campaigns"

    _OWNED_SECTION_HEADING: str = "Scouts I Own"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self) -> None:
        self.navigate(self.PATH)
        self.wait_for_loading()

    def _create_scout_button(self) -> Locator:
        return self.get_by_role_button(self._CREATE_SCOUT_TEXT)

    def _profile_headings(self) -> Locator:
        return self.page.locator(self._PROFILE_NAME_SEL)

    def _profile_card_for(self, name: str) -> Locator:
        return self.page.locator("div.MuiCard-root").filter(has=self.page.get_by_text(name, exact=True))

    def is_visible(self) -> bool:
        url_matches = self.PATH in self.page.url
        button_visible = self._create_scout_button().is_visible()
        return url_matches and button_visible

    def get_profile_names(self) -> list[str]:
        return self._profile_headings().all_inner_texts()

    def get_owned_profile_names(self) -> list[str]:
        heading = self.page.get_by_role("heading", name=self._OWNED_SECTION_HEADING, exact=True)
        section = heading.locator("xpath=..")
        return section.locator(self._PROFILE_NAME_SEL).all_inner_texts()

    def click_profile(self, name: str) -> None:
        card = self._profile_card_for(name).first
        expect(card).to_be_visible()
        card.get_by_role("button", name=self._VIEW_CAMPAIGNS_TEXT, exact=True).click()
        self.wait_for_loading()

    def create_profile(self, name: str) -> None:
        self._create_scout_button().click()
        dialog = self.page.get_by_role("dialog")
        self.page.get_by_label("Scout Name").fill(name)
        self.page.get_by_role("button", name=self._CREATE_SCOUT_TEXT, exact=True).click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()

    def wait_for_profiles_loaded(self, timeout: int = 15_000) -> None:
        profile_heading = self._profile_headings().first
        empty_alert = self.page.get_by_text("No Scouts Yet")
        expect(profile_heading.or_(empty_alert)).to_be_visible(timeout=timeout)
        if empty_alert.is_visible():
            for _ in range(6):
                self.page.reload()
                self.wait_for_loading()
                if profile_heading.is_visible():
                    break
                self.page.wait_for_timeout(1_000)
