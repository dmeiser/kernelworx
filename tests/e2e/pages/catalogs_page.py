import re
import time
import urllib.parse
import uuid

from playwright.sync_api import Locator, Page, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .base_page import BasePage


class CatalogsPage(BasePage):
    PATH: str = "/catalogs"

    _MY_CATALOGS_TAB: str = "My Catalogs"
    _MANAGED_CATALOGS_TAB: str = "Managed Catalogs"

    _NEW_CATALOG_BTN: str = "New Catalog"

    _DIALOG_TITLE_CREATE: str = "Create Catalog"
    _DIALOG_TITLE_EDIT: str = "Edit Catalog"
    _CATALOG_NAME_LABEL: str = "Catalog Name"
    _PRODUCT_NAME_LABEL: str = "Product Name"
    _DESCRIPTION_LABEL: str = "Description (optional)"
    _PRICE_LABEL: str = "Price"
    _ADD_PRODUCT_BTN: str = "Add Product"
    _SAVE_CATALOG_BTN: str = "Save Catalog"

    _VIEW_BTN: str = "View"
    _CATALOG_NAME_HEADER: str = "Catalog Name"

    _ROW_POLL_MS: int = 2_000

    _PREVIEW_CATALOG_NAME_SEL: str = "h5"
    _CREATE_CAMPAIGN_BTN: str = "Create Campaign"
    _CREATE_SHARED_CAMPAIGN_BTN: str = "Create Shared Campaign"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self) -> None:
        self.navigate(self.PATH)
        self.wait_for_loading()

    def goto_preview(self, catalog_id: str) -> None:
        catalog_uuid = catalog_id.replace("CATALOG#", "")
        encoded = urllib.parse.quote(catalog_uuid, safe="")
        self.navigate(f"/catalogs/{encoded}/preview")
        self._wait_for_preview_ready()

    def _wait_for_preview_ready(self, timeout: int = 15_000) -> None:
        expect(self.page).to_have_url(re.compile(r"/catalogs/.+/preview"), timeout=timeout)
        expect(self.page.locator(self._PREVIEW_CATALOG_NAME_SEL).first).to_be_visible(timeout=timeout)
        self.wait_for_loading()

    def _new_catalog_button(self) -> Locator:
        return self.get_by_role_button(self._NEW_CATALOG_BTN)

    def _my_catalogs_tab(self) -> Locator:
        return self.page.get_by_role("tab", name=self._MY_CATALOGS_TAB, exact=True)

    def _managed_catalogs_tab(self) -> Locator:
        return self.page.get_by_role("tab", name=self._MANAGED_CATALOGS_TAB, exact=True)

    def _catalog_name_input(self) -> Locator:
        return self.page.get_by_label(self._CATALOG_NAME_LABEL)

    def _save_catalog_button(self) -> Locator:
        return self.get_by_role_button(self._SAVE_CATALOG_BTN)

    def _add_product_button(self) -> Locator:
        return self.get_by_role_button(self._ADD_PRODUCT_BTN)

    def _catalog_row(self, name: str) -> Locator:
        return self.page.get_by_role("row").filter(has=self.page.get_by_role("cell", name=name, exact=True))

    def _product_name_input(self, index: int = 0) -> Locator:
        return self.page.get_by_label(self._PRODUCT_NAME_LABEL).nth(index)

    def _product_description_input(self, index: int = 0) -> Locator:
        return self.page.get_by_label(self._DESCRIPTION_LABEL).nth(index)

    def _product_price_input(self, index: int = 0) -> Locator:
        return self.page.get_by_label(self._PRICE_LABEL).nth(index)

    def _remove_product_button(self, index: int = 0) -> Locator:
        return self.page.get_by_role("button", name=re.compile(r"Remove product \d+")).nth(index)

    def _edit_button_for(self, name: str) -> Locator:
        row = self._catalog_row(name)
        return row.locator('[aria-label^="Edit "]')

    def _delete_button_for(self, name: str) -> Locator:
        row = self._catalog_row(name)
        return row.locator('[aria-label^="Delete "]')

    def is_visible(self) -> bool:
        return bool(self._new_catalog_button().is_visible())

    def has_catalog(self, name: str, timeout: int = 10_000) -> bool:
        row = self._catalog_row(name)
        deadline = time.monotonic() + timeout / 1000
        while True:
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                return False
            try:
                row.first.wait_for(state="visible", timeout=min(remaining_ms, self._ROW_POLL_MS))
                return True
            except PlaywrightTimeoutError:
                if (deadline - time.monotonic()) * 1000 <= self._ROW_POLL_MS:
                    return False
                self.page.reload()
                self.wait_for_loading()

    def has_any_catalogs(self) -> bool:
        table_row = self.page.locator("table tbody tr").first
        empty_state = self.page.get_by_text(
            re.compile(r"No catalogs yet\. Create your first catalog!|No managed catalogs available\.")
        )
        expect(table_row.or_(empty_state)).to_be_visible(timeout=10_000)
        return self.page.locator("table tbody tr").count() > 0

    def switch_to_my_catalogs(self) -> None:
        self._my_catalogs_tab().click()
        self.wait_for_loading()

    def switch_to_managed_catalogs(self) -> None:
        self._managed_catalogs_tab().click()
        self.wait_for_loading()

    def create_catalog(self, name: str | None = None, products: list[dict[str, object]] | None = None) -> str:
        catalog_name = name or f"E2E Catalog {uuid.uuid4().hex[:8]}"
        self._new_catalog_button().click()
        dialog = self.wait_for_dialog(self._DIALOG_TITLE_CREATE)

        self._catalog_name_input().fill(catalog_name)

        product_list = products or [{"productName": "E2E Popcorn", "price": 25.0}]
        for index, product in enumerate(product_list):
            if index > 0:
                self._add_product_button().click()
                expect(self._product_name_input(index)).to_be_visible(timeout=5_000)
            self._product_name_input(index).fill(str(product["productName"]))
            self._product_price_input(index).fill(str(product["price"]))
            description = product.get("description")
            if description is not None:
                self._product_description_input(index).fill(str(description))

        self._save_catalog_button().click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()
        return catalog_name

    def edit_catalog_name(self, current_name: str, new_name: str) -> None:
        self._edit_button_for(current_name).click()
        dialog = self.wait_for_dialog(self._DIALOG_TITLE_EDIT)

        name_input = self._catalog_name_input()
        name_input.clear()
        name_input.fill(new_name)

        self._save_catalog_button().click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()

    def delete_catalog(self, name: str) -> None:
        self._delete_button_for(name).click()
        dialog = self.wait_for_dialog("Delete catalog?")
        dialog.get_by_role("button", name="Delete", exact=True).click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()
        expect(self._catalog_row(name).first).to_be_hidden(timeout=15_000)

    def edit_catalog_product(
        self,
        catalog_name: str,
        index: int,
        name: str,
        price: float,
        description: str | None = None,
    ) -> None:
        self._edit_button_for(catalog_name).click()
        dialog = self.wait_for_dialog(self._DIALOG_TITLE_EDIT)

        name_input = self._product_name_input(index)
        name_input.clear()
        name_input.fill(name)

        price_input = self._product_price_input(index)
        price_input.clear()
        price_input.fill(str(price))

        if description is not None:
            desc_input = self._product_description_input(index)
            desc_input.clear()
            desc_input.fill(description)

        self._save_catalog_button().click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()

    def remove_catalog_product(self, catalog_name: str, index: int) -> None:
        self._edit_button_for(catalog_name).click()
        dialog = self.wait_for_dialog(self._DIALOG_TITLE_EDIT)
        self._remove_product_button(index).click()
        self._save_catalog_button().click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()

    def view_catalog(self, name: str) -> None:
        row = self._catalog_row(name)
        row.get_by_role("button", name=self._VIEW_BTN, exact=True).click()
        self._wait_for_preview_ready()

    def get_preview_catalog_name(self) -> str:
        return self.page.locator(self._PREVIEW_CATALOG_NAME_SEL).first.inner_text()

    def get_preview_product_count_text(self) -> str:
        return self.page.get_by_text(re.compile(r"\d+ product")).first.inner_text()

    def get_preview_product_count(self) -> int:
        text = self.get_preview_product_count_text()
        match = re.search(r"\d+", text)
        return int(match.group()) if match else 0

    def get_preview_product_names(self) -> list[str]:
        name_cells = self.page.locator("table tbody tr td:first-child")
        expect(name_cells.first).to_be_visible(timeout=10_000)
        for _ in range(15):
            names = [t.strip() for t in name_cells.all_inner_texts() if t.strip()]
            if names:
                return names
            self.page.wait_for_timeout(200)
        return name_cells.all_inner_texts()

    def preview_has_product(self, name: str, price: float) -> bool:
        price_str = f"${float(price):.2f}"
        name_cells = self.page.locator("table tbody tr td:first-child")
        price_cells = self.page.locator("table tbody tr td:last-child")
        expect(name_cells.first).to_be_visible(timeout=10_000)
        for _ in range(15):
            names = [t.strip() for t in name_cells.all_inner_texts()]
            prices = [t.strip() for t in price_cells.all_inner_texts()]
            if any(n == name and p == price_str for n, p in zip(names, prices)):
                return True
            self.page.wait_for_timeout(200)
        return False

    def get_preview_create_campaign_button_visible(self) -> bool:
        return self.page.get_by_role("button", name=self._CREATE_CAMPAIGN_BTN, exact=True).first.is_visible()

    def get_preview_create_shared_campaign_button_visible(self) -> bool:
        return self.page.get_by_role("button", name=self._CREATE_SHARED_CAMPAIGN_BTN, exact=True).first.is_visible()
