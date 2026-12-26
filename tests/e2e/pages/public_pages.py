from playwright.sync_api import Page, expect

from .base_page import BasePage


class PublicPages(BasePage):
    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto_landing(self) -> None:
        self.navigate("/")
        self.wait_for_loading()

    def goto_privacy(self) -> None:
        self.navigate("/privacy")
        self.wait_for_loading()

    def goto_story(self) -> None:
        self.navigate("/story")
        self.wait_for_loading()

    def landing_is_visible(self) -> bool:
        heading = self.page.get_by_role("heading", name="Use it on your own")
        expect(heading).to_be_visible(timeout=10_000)
        return True

    def privacy_is_visible(self) -> bool:
        heading = self.page.get_by_role("heading", name="Privacy Policy")
        expect(heading).to_be_visible(timeout=10_000)
        return True

    def story_is_visible(self) -> bool:
        heading = self.page.get_by_role("heading", name="The Story of KernelWorx")
        expect(heading).to_be_visible(timeout=10_000)
        return True

    def expect_landing_primary_cta(self) -> None:
        expect(self.page.get_by_role("button", name="Get started").first).to_be_visible(timeout=10_000)
