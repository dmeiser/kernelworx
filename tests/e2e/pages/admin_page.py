from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class AdminPage(BasePage):
    PATH: str = "/admin"

    _USERS_TAB: str = "Users"
    _CATALOGS_TAB: str = "Catalogs"
    _SYSTEM_INFO_TAB: str = "System Info"

    _NEW_CATALOG_BTN: str = "New Catalog"
    _EDIT_CATALOG_BTN: str = "Edit catalog"
    _DELETE_CATALOG_BTN: str = "Delete catalog"

    _SEARCH_FIELD_LABEL: str = "Search User"
    _SEARCH_BTN: str = "Search"

    _CATALOG_NAME_LABEL: str = "Catalog Name"
    _ADD_PRODUCT_BTN: str = "Add Product"
    _SAVE_CATALOG_BTN: str = "Save Catalog"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self) -> None:
        self.navigate(self.PATH)
        self.wait_for_loading()

    def _users_tab(self) -> Locator:
        return self.page.get_by_role("tab", name=self._USERS_TAB, exact=True)

    def _catalogs_tab(self) -> Locator:
        return self.page.get_by_role("tab", name=self._CATALOGS_TAB, exact=True)

    def _system_info_tab(self) -> Locator:
        return self.page.get_by_role("tab", name=self._SYSTEM_INFO_TAB, exact=True)

    def _new_catalog_button(self) -> Locator:
        return self.get_by_role_button(self._NEW_CATALOG_BTN)

    def _search_field(self) -> Locator:
        return self.page.get_by_label(self._SEARCH_FIELD_LABEL)

    def _search_button(self) -> Locator:
        return self.get_by_role_button(self._SEARCH_BTN)

    def _catalog_card(self, name: str) -> Locator:
        return self.page.locator("div.MuiPaper-root.MuiPaper-outlined").filter(
            has=self.page.get_by_text(name, exact=True)
        )

    def _catalog_name_input(self) -> Locator:
        return self.page.get_by_label(self._CATALOG_NAME_LABEL)

    def _add_product_button(self) -> Locator:
        return self.get_by_role_button(self._ADD_PRODUCT_BTN)

    def _save_catalog_button(self) -> Locator:
        return self.get_by_role_button(self._SAVE_CATALOG_BTN)

    def _product_name_input(self, index: int = 0) -> Locator:
        return self.page.get_by_label("Product Name").nth(index)

    def _product_price_input(self, index: int = 0) -> Locator:
        return self.page.get_by_label("Price").nth(index)

    def is_visible(self) -> bool:
        return self.page.get_by_text("Admin Console").first.is_visible()

    def has_catalog(self, name: str) -> bool:
        return self._catalog_card(name).first.is_visible()

    def switch_to_users(self) -> None:
        self._users_tab().click()
        self.wait_for_loading()

    def switch_to_catalogs(self) -> None:
        self._catalogs_tab().click()
        self.wait_for_loading()

    def switch_to_system_info(self) -> None:
        self._system_info_tab().click()
        self.wait_for_loading()

    def search_user(self, query: str) -> None:
        self._search_field().fill(query)
        self._search_button().click()
        self.wait_for_loading()

    def create_managed_catalog(self, name: str) -> None:
        self._new_catalog_button().click()
        dialog = self.wait_for_dialog("Create Catalog")

        self._catalog_name_input().fill(name)
        self._product_name_input(0).fill("E2E Admin Popcorn")
        self._product_price_input(0).fill("30")

        self._save_catalog_button().click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()

    def delete_managed_catalog(self, name: str) -> None:
        card = self._catalog_card(name)
        card.locator('[aria-label="Delete catalog"]').click()
        dialog = self.wait_for_dialog("Delete Catalog")
        dialog.get_by_role("button", name="Delete", exact=True).click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()
