import re
import time
import urllib.parse

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class OrderPage(BasePage):
    _ORDERS_SUFFIX: str = "/orders"
    _CAMPAIGNS_ROOT: str = "/scouts"

    _NEW_ORDER_BTN: str = "New Order"
    _CREATE_ORDER_BTN: str = "Create Order"

    _CUSTOMER_NAME_LABEL: str = "Customer Name"
    _CUSTOMER_PHONE_LABEL: str = "Phone Number"
    _STREET_ADDRESS_LABEL: str = "Street Address"
    _CITY_LABEL: str = "City"
    _STATE_LABEL: str = "State"
    _ZIP_CODE_LABEL: str = "Zip Code"
    _PAYMENT_METHOD_LABEL: str = "Payment Method"
    _NOTES_LABEL: str = "Notes"
    _ADD_PRODUCT_BTN: str = "Add Product"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self, profile_id: str, campaign_id: str) -> None:
        enc_profile = urllib.parse.quote(profile_id, safe="")
        enc_campaign = urllib.parse.quote(campaign_id, safe="")
        path = f"{self._CAMPAIGNS_ROOT}/{enc_profile}/campaigns/{enc_campaign}{self._ORDERS_SUFFIX}"
        self.navigate(path)
        self.wait_for_loading()

    def _new_order_button(self) -> Locator:
        return self.get_by_role_button(self._NEW_ORDER_BTN)

    def _customer_name_input(self) -> Locator:
        return self.page.get_by_label(self._CUSTOMER_NAME_LABEL)

    def _customer_phone_input(self) -> Locator:
        return self.page.get_by_label(self._CUSTOMER_PHONE_LABEL)

    def _street_address_input(self) -> Locator:
        return self.page.get_by_label(self._STREET_ADDRESS_LABEL)

    def _city_input(self) -> Locator:
        return self.page.get_by_label(self._CITY_LABEL)

    def _state_input(self) -> Locator:
        return self.page.get_by_label(self._STATE_LABEL)

    def _zip_code_input(self) -> Locator:
        return self.page.get_by_label(self._ZIP_CODE_LABEL)

    def _payment_method_select(self) -> Locator:
        return self.page.locator('.MuiFormControl-root:has(label:has-text("Payment Method")) [role="combobox"]')

    def _notes_input(self) -> Locator:
        return self.page.get_by_label(self._NOTES_LABEL)

    def _create_order_button(self) -> Locator:
        return self.get_by_role_button(self._CREATE_ORDER_BTN)

    def _add_product_button(self) -> Locator:
        return self.get_by_role_button(self._ADD_PRODUCT_BTN)

    def create_order_first_product(
        self,
        customer_name: str,
        qty: int = 2,
        *,
        phone: str | None = "5551234567",
    ) -> None:
        self._new_order_button().click()
        self.wait_for_loading()
        self._customer_name_input().fill(customer_name)
        if phone is not None:
            self._customer_phone_input().fill(phone)
        self._add_product_button().click()
        product_row = self.page.get_by_role("row").nth(1)
        product_row.get_by_role("combobox").click()
        self.page.get_by_role("option").first.click()
        product_row.locator('input[type="number"]').fill(str(qty))
        self._create_order_button().click()
        self.page.wait_for_url("**/orders", timeout=15_000)
        self.wait_for_loading()

    def submit_order_with_invalid_phone(self, customer_name: str, phone: str, qty: int = 2) -> None:
        self._new_order_button().click()
        self.wait_for_loading()
        self._customer_name_input().fill(customer_name)
        self._customer_phone_input().fill(phone)
        self._add_product_button().click()
        product_row = self.page.get_by_role("row").nth(1)
        product_row.get_by_role("combobox").click()
        self.page.get_by_role("option").first.click()
        product_row.locator('input[type="number"]').fill(str(qty))
        self._create_order_button().click()
        expect(self.page.get_by_role("alert")).to_be_visible(timeout=10_000)
        expect(self.page).to_have_url(re.compile(r"/orders/new$"), timeout=10_000)

    def create_order(self, customer_name: str, items: list[dict[str, str | int]]) -> None:
        self._new_order_button().click()
        self.wait_for_loading()
        self._fill_order_form(customer_name, items)

    def _fill_order_form(self, customer_name: str, items: list[dict[str, str | int]]) -> None:
        self._customer_name_input().fill(customer_name)
        self._fill_line_items(items)
        self._create_order_button().click()
        self.wait_for_loading()

    def _fill_line_items(self, items: list[dict[str, str | int]]) -> None:
        for index, item in enumerate(items):
            self._ensure_row_exists(index)
            self._fill_row(index, str(item["product_name"]), str(item["quantity"]))

    def _ensure_row_exists(self, index: int) -> None:
        rows = self.page.get_by_role("row").all()
        if index >= len(rows) - 1:
            self._add_product_button().click()

    def _fill_row(self, index: int, product_name: str, quantity: str) -> None:
        row = self.page.get_by_role("row").nth(index + 1)
        row.get_by_role("combobox").click()
        self.page.get_by_role("option", name=product_name).click()
        row.locator('input[type="number"]').fill(quantity)

    def _fill_row_by_option_index(self, index: int, option_index: int, quantity: str) -> None:
        row = self.page.get_by_role("row").nth(index + 1)
        row.get_by_role("combobox").click()
        self.page.get_by_role("option").nth(option_index).click()
        row.locator('input[type="number"]').fill(quantity)

    def _set_line_item_quantity(self, index: int, quantity: str) -> None:
        row = self.page.get_by_role("row").nth(index + 1)
        row.locator('input[type="number"]').fill(quantity)

    def click_edit_order(self, customer_name: str) -> None:
        row = self.page.get_by_role("row").filter(has_text=customer_name).first
        expect(row).to_be_visible(timeout=10_000)
        row.get_by_role("button").first.click()
        self.page.wait_for_url("**/orders/**/edit", timeout=10_000)
        self.wait_for_loading()

    def _fill_address(self, address: dict[str, str]) -> None:
        if street := address.get("street"):
            self._street_address_input().fill(street)
        if city := address.get("city"):
            self._city_input().fill(city)
        if state := address.get("state"):
            self._state_input().fill(state)
        if zip_code := address.get("zip"):
            self._zip_code_input().fill(zip_code)

    def _select_payment_method(self, payment_method: str) -> None:
        select = self._payment_method_select()
        expect(select).to_be_visible(timeout=10_000)
        select.click()
        option = self.page.get_by_role("option", name=payment_method)
        expect(option).to_be_visible(timeout=10_000)
        option.click()

    def fill_full_order_form(
        self,
        customer_name: str,
        phone: str | None,
        items: list[dict[str, str | int]],
        address: dict[str, str],
        payment_method: str,
        notes: str,
    ) -> None:
        self._customer_name_input().fill(customer_name)
        if phone is not None:
            self._customer_phone_input().fill(phone)
        self._fill_address(address)
        self._fill_line_items(items)
        self._select_payment_method(payment_method)
        self._notes_input().fill(notes)

    def create_full_order(
        self,
        customer_name: str,
        items: list[dict[str, str | int]],
        address: dict[str, str],
        payment_method: str,
        notes: str,
        *,
        phone: str | None = "5551234567",
    ) -> None:
        self._new_order_button().click()
        self.wait_for_loading()
        self.fill_full_order_form(customer_name, phone, items, address, payment_method, notes)
        self._create_order_button().click()
        self.page.wait_for_url("**/orders", timeout=15_000)
        self.wait_for_loading()

    def has_order(self, customer_name: str) -> bool:
        cell = self.page.get_by_role("cell", name=customer_name)
        try:
            expect(cell.first).to_be_visible(timeout=10_000)
            return True
        except Exception:  # noqa: BLE001
            return False

    def get_order_total(self) -> str:
        return self.get_editor_total()

    def get_editor_total(self) -> str:
        total_locator = self.page.locator("h6", has_text="Total:")
        if total_locator.first.is_visible():
            return total_locator.first.inner_text()
        return ""

    def get_line_item_price(self, index: int) -> str:
        row = self.page.get_by_role("row").nth(index + 1)
        price_cell = row.get_by_role("cell").nth(2)
        try:
            expect(price_cell).not_to_have_text("—", timeout=5_000)
        except Exception:  # noqa: BLE001
            return ""
        return price_cell.inner_text()

    def get_line_item_subtotal(self, index: int) -> str:
        row = self.page.get_by_role("row").nth(index + 1)
        subtotal_cell = row.get_by_role("cell").nth(3)
        return subtotal_cell.inner_text()

    def get_list_total_for_customer(self, customer_name: str) -> str:
        row = self.page.get_by_role("row").filter(has_text=customer_name).first
        if not row.is_visible():
            return ""
        for cell in row.get_by_role("cell").all():
            text = cell.inner_text()
            if text.startswith("$"):
                return text
        return ""

    def get_summary_total_sales(self) -> str:
        tile = self.page.locator("div.MuiPaper-root").filter(has_text="Total Sales").first
        if not tile.is_visible():
            return ""
        return tile.locator("h4").first.inner_text()

    def get_selected_payment_method(self, timeout: int = 10_000) -> str:
        select = self._payment_method_select()
        if not select.is_visible():
            return ""

        deadline = time.monotonic() + (timeout / 1000.0)
        while True:
            text = select.inner_text().strip("\u200b\u200c\u200d\ufeff")
            if text:
                return text

            hidden_input = select.locator("input[type='hidden']")
            if hidden_input.count() > 0:
                value = hidden_input.input_value().strip()
                if value:
                    return value

            aria = select.get_attribute("aria-valuetext") or ""
            if aria.strip():
                return aria.strip()

            if time.monotonic() > deadline:
                break
            self.page.wait_for_timeout(200)

        return ""
