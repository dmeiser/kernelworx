from playwright.sync_api import Page, expect

from .base_page import BasePage


class HomePage(BasePage):
    PATH: str = "/home"

    _MY_SCOUTS_TILE: str = "My Scouts"
    _PAYMENT_METHODS_TILE: str = "Payment Methods"
    _CATALOGS_TILE: str = "Catalogs"
    _SHARED_CAMPAIGNS_TILE: str = "Shared Campaigns"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self) -> None:
        self.navigate(self.PATH)
        self.wait_for_loading()

    def is_visible(self) -> bool:
        heading = self.page.get_by_role("heading", name="Welcome back")
        return heading.first.is_visible()

    def get_welcome_text(self) -> str:
        heading = self.page.get_by_role("heading", name="Welcome back")
        expect(heading).to_be_visible(timeout=10_000)
        return heading.inner_text()

    def click_my_scouts(self) -> None:
        self.page.get_by_role("heading", name=self._MY_SCOUTS_TILE).first.click()
        self.wait_for_loading()

    def click_payment_methods(self) -> None:
        self.page.get_by_role("heading", name=self._PAYMENT_METHODS_TILE).first.click()
        self.wait_for_loading()

    def click_catalogs(self) -> None:
        self.page.get_by_role("heading", name=self._CATALOGS_TILE).first.click()
        self.wait_for_loading()

    def click_shared_campaigns(self) -> None:
        self.page.get_by_role("heading", name=self._SHARED_CAMPAIGNS_TILE).first.click()
        self.wait_for_loading()
