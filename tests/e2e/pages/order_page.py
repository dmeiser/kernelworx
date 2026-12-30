"""Order page object — SSR order list and order editor for a Scout campaign."""

import re
import time
import urllib.parse

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage
from .units_page import assert_clean_page_url


def _bare_last(value: str) -> str:
    return str(value).split("#")[-1]


class OrderPage(BasePage):
    """Page object for ``/scouts/{profileId}/campaigns/{campaignId}/orders`` and its editor.

    Selector notes:

    * Customer names appear in ``<td>`` cells in the orders table.
    * Order action buttons carry ``aria-label="Edit order for ..."`` and
      ``aria-label="Delete order for ..."``; deletes confirm in a native ``<dialog>``.
    * Order editor rows are ``tr[data-line-item-row]``; locked fulfilled rows carry
      ``data-locked-line="true"`` and a hidden companion ``productId`` input.
    """

    _ORDERS_SUFFIX: str = "/orders"
    _CAMPAIGNS_ROOT: str = "/scouts"

    # Button / heading text (from component source)
    _NEW_ORDER_BTN: str = "New Order"
    _CREATE_ORDER_BTN: str = "Create Order"

    # Form field labels (OrderEditorPage / CustomerInfoForm)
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
        """Store the Playwright Page instance.

        Args:
            page: Active Playwright :class:`~playwright.sync_api.Page`.
        """
        super().__init__(page)

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def goto(self, profile_id: str, campaign_id: str) -> None:
        """Navigate to the orders tab for *campaign_id* under *profile_id*.

        Both IDs are URL-encoded to handle ``PROFILE#uuid`` / ``CAMPAIGN#uuid``
        DynamoDB key patterns.

        Args:
            profile_id: Raw profile identifier string.
            campaign_id: Raw campaign identifier string.
        """
        enc_profile = urllib.parse.quote(_bare_last(profile_id), safe="")
        enc_campaign = urllib.parse.quote(_bare_last(campaign_id), safe="")
        path = f"{self._CAMPAIGNS_ROOT}/{enc_profile}/campaigns/{enc_campaign}{self._ORDERS_SUFFIX}"
        self.navigate(path)
        expect(self.page.locator("#kw-orders-page")).to_be_visible(timeout=15_000)
        self.wait_for_loading()
        assert_clean_page_url(self.page, path)

    def assert_clean_url(self, expected_path: str | None = None) -> None:
        assert_clean_page_url(self.page, expected_path)

    # ------------------------------------------------------------------
    # Locator factories
    # ------------------------------------------------------------------

    def _new_order_button(self) -> Locator:
        """Return locator for the *New Order* link/button in the page header."""
        return (
            self.page.get_by_role("link", name=self._NEW_ORDER_BTN, exact=True)
            .or_(self.get_by_role_button(self._NEW_ORDER_BTN))
            .first
        )

    def _customer_name_input(self) -> Locator:
        """Return locator for the *Customer Name* text field in the order form."""
        return self.page.get_by_label(self._CUSTOMER_NAME_LABEL)

    def _customer_phone_input(self) -> Locator:
        """Return locator for the *Phone Number* text field in the order form."""
        return self.page.get_by_label(self._CUSTOMER_PHONE_LABEL)

    def _street_address_input(self) -> Locator:
        """Return locator for the *Street Address* text field in the order form."""
        return self.page.get_by_label(self._STREET_ADDRESS_LABEL)

    def _city_input(self) -> Locator:
        """Return locator for the *City* text field in the order form."""
        return self.page.get_by_label(self._CITY_LABEL)

    def _state_input(self) -> Locator:
        """Return locator for the *State* autocomplete in the order form."""
        return self.page.get_by_label(self._STATE_LABEL)

    def _zip_code_input(self) -> Locator:
        """Return locator for the *Zip Code* text field in the order form."""
        return self.page.get_by_label(self._ZIP_CODE_LABEL)

    def _payment_method_select(self) -> Locator:
        """Return locator for the native *Payment Method* ``<select>``."""
        return self.page.get_by_label(self._PAYMENT_METHOD_LABEL, exact=True)

    def _pick_product(
        self,
        row: Locator,
        *,
        product_name: str | None = None,
        option_index: int = 0,
    ) -> None:
        """Select a product in a native product ``<select>`` within one table row."""
        select = row.locator('select[name="productId"]')
        expect(select).to_be_visible(timeout=10_000)
        options = select.locator("option").evaluate_all(
            "opts => opts.map(o => ({value: o.value, label: o.textContent.trim()}))"
        )
        non_empty = [entry for entry in options if entry["value"]]
        if product_name is not None:
            match = next((entry for entry in non_empty if entry["label"] == product_name), None)
            assert match is not None, (
                f"Product {product_name!r} not found; options: {[entry['label'] for entry in non_empty]}"
            )
            select.select_option(value=match["value"])
            return
        assert len(non_empty) > option_index, f"Product option index {option_index} unavailable; options: {non_empty}"
        select.select_option(value=non_empty[option_index]["value"])

    def _notes_input(self) -> Locator:
        """Return locator for the *Notes* multiline field in the order form."""
        return self.page.get_by_label(self._NOTES_LABEL)

    def _create_order_button(self) -> Locator:
        """Return locator for the *Create Order* submit button."""
        return self.get_by_role_button(self._CREATE_ORDER_BTN)

    def _add_product_button(self) -> Locator:
        """Return locator for the *Add Product* button in the line items table."""
        return self.get_by_role_button(self._ADD_PRODUCT_BTN)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def create_order_first_product(
        self,
        customer_name: str,
        qty: int = 2,
        *,
        phone: str | None = "5551234567",
    ) -> None:
        """Click *New Order*, pick the first available product, and submit.

        Encapsulates the full creation flow so test helpers do not need access
        to private locator methods.  Waits for the loading indicator to clear
        before returning.

        Args:
            customer_name: Customer full name to enter in the form.
            qty: Quantity for the single line item. Defaults to 2.
            phone: Phone number to enter, or ``None`` to leave the field blank.
        """
        self._new_order_button().click()
        self.wait_for_loading()
        self._customer_name_input().fill(customer_name)
        if phone is not None:
            self._customer_phone_input().fill(phone)
        product_row = self.page.locator("tr[data-line-item-row]").first
        self._pick_product(product_row)
        product_row.locator('input[name="quantity"]').fill(str(qty))
        self._create_order_button().click()
        # Wait for navigation from /orders/new back to the orders list.
        self.page.wait_for_url("**/orders", timeout=15_000)
        self.wait_for_loading()

    def submit_order_with_invalid_phone(self, customer_name: str, phone: str, qty: int = 2) -> None:
        """Fill the form with an invalid phone and submit without navigating away.

        Args:
            customer_name: Customer full name to enter in the form.
            phone: Invalid phone string to enter.
            qty: Quantity for the single line item. Defaults to 2.
        """
        self._new_order_button().click()
        self.wait_for_loading()
        self._customer_name_input().fill(customer_name)
        self._customer_phone_input().fill(phone)
        product_row = self.page.locator("tr[data-line-item-row]").first
        self._pick_product(product_row)
        product_row.locator('input[name="quantity"]').fill(str(qty))
        self._create_order_button().click()
        # The form should stay on the creation page and show a validation alert.
        expect(self.page.get_by_role("alert")).to_be_visible(timeout=10_000)
        expect(self.page).to_have_url(re.compile(r"/orders/new$"), timeout=10_000)

    def create_order(self, customer_name: str, items: list[dict[str, str | int]]) -> None:
        """Click *New Order*, fill the form, and submit.

        Waits for the page to navigate back to the orders list after a
        successful submission.

        Args:
            customer_name: Customer full name to enter in the form.
            items: Line items to add.  Each dict must have:

                * ``"product_name"`` – visible text of the product option.
                * ``"quantity"`` – integer or string quantity.

        Example::

            order_page.create_order(
                "Jane Smith",
                [{"product_name": "Trail's End Popcorn", "quantity": 2}],
            )
        """
        self._new_order_button().click()
        self.wait_for_loading()
        self._fill_order_form(customer_name, items)

    def _fill_order_form(self, customer_name: str, items: list[dict[str, str | int]]) -> None:
        """Fill the *Create Order* form and submit it.

        Separated from :meth:`create_order` to stay within the complexity budget.

        Args:
            customer_name: Customer name string.
            items: List of line-item dicts (see :meth:`create_order`).
        """
        self._customer_name_input().fill(customer_name)
        self._fill_line_items(items)
        self._create_order_button().click()
        self.wait_for_loading()

    def _fill_line_items(self, items: list[dict[str, str | int]]) -> None:
        """Fill every line item row in the order editor.

        Adds extra rows as needed using the *Add Product* button.

        Args:
            items: Ordered list of ``{"product_name": ..., "quantity": ...}`` dicts.
        """
        for index, item in enumerate(items):
            self._ensure_row_exists(index)
            self._fill_row(index, str(item["product_name"]), str(item["quantity"]))

    def _ensure_row_exists(self, index: int) -> None:
        """Click *Add Product* until line-item row *index* exists.

        Args:
            index: Zero-based row index.
        """
        rows = self.page.locator("tr[data-line-item-row]")
        while rows.count() <= index:
            before = rows.count()
            self._add_product_button().click()
            expect(rows).to_have_count(before + 1, timeout=10_000)

    def _fill_row(self, index: int, product_name: str, quantity: str) -> None:
        """Select a product and set the quantity for line-item row *index*.

        The row index is 1-based in the DOM table (skipping the header row).
        Uses the Select combobox in the row for product selection.

        Args:
            index: Zero-based row index in the line items.
            product_name: Visible option text in the product Select.
            quantity: Quantity as a string.
        """
        row = self.page.locator("tr[data-line-item-row]").nth(index)
        self._pick_product(row, product_name=product_name)
        row.locator('input[name="quantity"]').fill(quantity)

    def _fill_row_by_option_index(self, index: int, option_index: int, quantity: str) -> None:
        """Select the *option_index* product and set the quantity for row *index*.

        Useful when the test wants to read the displayed price from the row
        rather than hard-coding a product name.

        Args:
            index: Zero-based row index in the line items.
            option_index: Zero-based index in the opened product dropdown.
            quantity: Quantity as a string.
        """
        row = self.page.locator("tr[data-line-item-row]").nth(index)
        self._pick_product(row, option_index=option_index)
        row.locator('input[name="quantity"]').fill(quantity)

    def _set_line_item_quantity(self, index: int, quantity: str) -> None:
        """Update only the quantity for line-item row *index*.

        Leaves the selected product unchanged so tests can modify a quantity
        and assert that subtotal/total values recalculate.

        Args:
            index: Zero-based row index in the line items.
            quantity: New quantity as a string.
        """
        row = self.page.locator("tr[data-line-item-row]").nth(index)
        row.locator('input[name="quantity"]').fill(quantity)

    def click_edit_order(self, customer_name: str) -> None:
        """Click the edit action on the row containing *customer_name*.

        Waits for navigation to the order edit URL and for the page to finish
        loading before returning.

        Args:
            customer_name: Customer name used to locate the table row.
        """
        row = self.page.get_by_role("row").filter(has_text=customer_name).first
        expect(row).to_be_visible(timeout=10_000)
        row.get_by_role("button", name=f"Edit order for {customer_name}", exact=True).click()
        self.page.wait_for_url("**/orders/**/edit", timeout=10_000)
        expect(self.page.locator("#kw-order-editor-page")).to_be_visible(timeout=15_000)
        self.wait_for_loading()

    def _fill_address(self, address: dict[str, str]) -> None:
        """Fill the customer address fields when values are present.

        Args:
            address: Mapping with optional keys ``street``, ``city``,
                ``state``, and ``zip``.
        """
        if street := address.get("street"):
            self._street_address_input().fill(street)
        if city := address.get("city"):
            self._city_input().fill(city)
        if state := address.get("state"):
            self._state_input().select_option(state)
        if zip_code := address.get("zip"):
            self._zip_code_input().fill(zip_code)

    def _select_payment_method(self, payment_method: str) -> None:
        """Open the payment method dropdown and select *payment_method*.

        Waits for the option to appear so the helper tolerates the brief
        GraphQL load window for payment methods.

        Args:
            payment_method: Visible option text in the dropdown.
        """
        select = self._payment_method_select()
        expect(select).to_be_visible(timeout=10_000)
        select.select_option(label=payment_method)

    def fill_full_order_form(
        self,
        customer_name: str,
        phone: str | None,
        items: list[dict[str, str | int]],
        address: dict[str, str],
        payment_method: str,
        notes: str,
    ) -> None:
        """Fill the full order editor form without submitting.

        Args:
            customer_name: Customer full name.
            phone: Phone number, or ``None`` to leave blank.
            items: Line items to add (see :meth:`create_order`).
            address: Customer address with optional ``street``, ``city``,
                ``state``, and ``zip`` keys.
            payment_method: Visible payment method option.
            notes: Free-form order notes.
        """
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
        """Click *New Order*, fill the full form, and submit.

        Waits for navigation back to the orders list after a successful
        submission.

        Args:
            customer_name: Customer full name.
            items: Line items to add (see :meth:`create_order`).
            address: Customer address with optional ``street``, ``city``,
                ``state``, and ``zip`` keys.
            payment_method: Visible payment method option.
            notes: Free-form order notes.
            phone: Phone number; defaults to a valid 10-digit number. Pass
                ``None`` to leave the field blank.
        """
        self._new_order_button().click()
        self.wait_for_loading()
        self.fill_full_order_form(customer_name, phone, items, address, payment_method, notes)
        self._create_order_button().click()
        self.page.wait_for_url("**/orders", timeout=15_000)
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # State queries
    # ------------------------------------------------------------------

    def has_order(self, customer_name: str) -> bool:
        """Return ``True`` when *customer_name* appears in the orders table.

        Waits up to 10 seconds for the row to appear so that in-flight
        GraphQL refreshes after order creation have time to complete.

        Args:
            customer_name: Text to search for in any visible table cell.
        """
        cell = self.page.get_by_role("cell", name=customer_name)
        try:
            expect(cell.first).to_be_visible(timeout=10_000)
            return True
        except Exception:  # noqa: BLE001
            return False

    def get_order_total(self) -> str:
        """Return the order-total text shown at the bottom of the line items table.

        The ``OrderEditorPage`` renders a ``Typography variant="h6"`` with
        text ``"Total: $X.XX"`` at the bottom of the products section.

        Returns:
            Raw inner text of the total element (e.g. ``"Total: $12.50"``),
            or ``""`` when the element is not visible.
        """
        return self.get_editor_total()

    def get_editor_total(self) -> str:
        """Return the editor total text (``Total: $X.XX``) from the products card.

        Returns:
            Raw inner text of the total element, or ``""`` when it is not visible.
        """
        total_locator = self.page.locator("h6", has_text="Total:")
        if total_locator.first.is_visible():
            return total_locator.first.inner_text()
        return ""

    def get_line_item_price(self, index: int) -> str:
        """Return the per-row price cell text for line item *index*.

        Waits for the cell to leave the placeholder ``—`` state so callers can
        read the price after selecting a product.

        Args:
            index: Zero-based row index in the line items.

        Returns:
            Raw price text (e.g. ``"$12.50"``), or ``""`` if the row is missing.
        """
        row = self.page.locator("tr[data-line-item-row]").nth(index)
        price_cell = row.get_by_role("cell").nth(2)
        try:
            expect(price_cell).not_to_have_text("—", timeout=5_000)
        except Exception:  # noqa: BLE001
            return ""
        return price_cell.inner_text()

    def get_line_item_subtotal(self, index: int) -> str:
        """Return the per-row subtotal cell text for line item *index*.

        Args:
            index: Zero-based row index in the line items.

        Returns:
            Raw subtotal text (e.g. ``"$25.00"``), or ``""`` if the row is missing.
        """
        row = self.page.locator("tr[data-line-item-row]").nth(index)
        subtotal_cell = row.get_by_role("cell").nth(3)
        return subtotal_cell.inner_text()

    def get_list_total_for_customer(self, customer_name: str) -> str:
        """Return the *Total* cell text for the row containing *customer_name*.

        The total cell is identified as the right-aligned cell whose text starts
        with ``$``.

        Args:
            customer_name: Customer name used to locate the table row.

        Returns:
            Raw total text (e.g. ``"$25.00"``), or ``""`` when the row is missing.
        """
        row = self.page.get_by_role("row").filter(has_text=customer_name).first
        if not row.is_visible():
            return ""
        for cell in row.get_by_role("cell").all():
            text = cell.inner_text()
            if text.startswith("$"):
                return text
        return ""

    def get_summary_total_sales(self) -> str:
        """Return the *Total Sales* value from the campaign summary tiles.

        Returns:
            Raw currency text (e.g. ``"$25.00"``), or ``""`` when the tile is not visible.
        """
        tile = self.page.locator(".kw-paper, .kw-card").filter(has_text="Total Sales").first
        if not tile.is_visible():
            return ""
        return tile.locator(".kw-h4").first.inner_text()

    def get_selected_payment_method(self, timeout: int = 10_000) -> str:
        """Return the visible text of the selected *Payment Method* option.

        Waits for the select to have a non-empty value so callers that read the
        edit page immediately after navigation do not catch the loading state.

        Args:
            timeout: Maximum wait in milliseconds. Defaults to 10 000.

        Returns:
            Selected payment method name, or ``""`` when the select is not
            visible or no option is selected.
        """
        select = self._payment_method_select()
        if not select.is_visible():
            return ""

        deadline = time.monotonic() + (timeout / 1000.0)
        while True:
            selected = select.locator("option:checked").first
            text = selected.inner_text().strip() if selected.count() else ""
            if text:
                return text
            if time.monotonic() >= deadline:
                break
            self.page.wait_for_timeout(200)

        return ""

    # ------------------------------------------------------------------
    # Phase 8 order editor: custody toggle, locked lines, QR preview
    # ------------------------------------------------------------------

    def editor(self) -> Locator:
        return self.page.locator("#kw-order-editor-page")

    def goto_new_order(self, profile_id: str, campaign_id: str) -> None:
        pid = urllib.parse.quote(_bare_last(profile_id), safe="")
        cid = urllib.parse.quote(_bare_last(campaign_id), safe="")
        path = f"/scouts/{pid}/campaigns/{cid}/orders/new"
        self.navigate(path)
        expect(self.editor()).to_be_visible(timeout=15_000)
        expect(self.editor().get_by_role("heading", name="Create Order", exact=True)).to_be_visible(timeout=10_000)
        self.wait_for_loading()
        assert_clean_page_url(self.page, path)

    def goto_edit_order(self, profile_id: str, campaign_id: str, order_id: str) -> None:
        pid = urllib.parse.quote(_bare_last(profile_id), safe="")
        cid = urllib.parse.quote(_bare_last(campaign_id), safe="")
        oid = urllib.parse.quote(_bare_last(order_id), safe="")
        path = f"/scouts/{pid}/campaigns/{cid}/orders/{oid}/edit"
        self.navigate(path)
        expect(self.editor()).to_be_visible(timeout=15_000)
        expect(self.editor().get_by_role("heading", name="Edit Order", exact=True)).to_be_visible(timeout=10_000)
        self.wait_for_loading()
        assert_clean_page_url(self.page, path)

    def line_item_rows(self) -> Locator:
        return self.editor().locator("tr[data-line-item-row]")

    def locked_line_rows(self) -> Locator:
        return self.editor().locator('tr[data-locked-line="true"]')

    def line_row_by_id(self, line_item_id: str) -> Locator:
        lid = _bare_last(line_item_id)
        return self.line_item_rows().filter(
            has=self.page.locator(f'input[type="hidden"][name="lineItemId"][value="{lid}"]')
        )

    def line_product_select(self, line_item_id: str) -> Locator:
        return self.line_row_by_id(line_item_id).locator('select[name="productId"]')

    def line_hidden_product_input(self, line_item_id: str) -> Locator:
        return self.line_row_by_id(line_item_id).locator('input[type="hidden"][name="productId"]')

    def line_quantity_input(self, line_item_id: str) -> Locator:
        return self.line_row_by_id(line_item_id).locator('input[name="quantity"]')

    def line_remove_button(self, line_item_id: str) -> Locator:
        return self.line_row_by_id(line_item_id).locator("button[data-remove-line-item]")

    def line_locked_caption(self, line_item_id: str) -> Locator:
        return self.line_row_by_id(line_item_id).locator(".kw-line-locked-caption")

    def custody_toggle(self) -> Locator:
        return self.page.locator("#kw-consume-scout-custody")

    def custody_toggle_label(self) -> Locator:
        return self.editor().locator('label[for="kw-consume-scout-custody"]')

    def custody_card(self) -> Locator:
        return self.editor().locator(".kw-paper:has(#kw-consume-scout-custody)")

    def set_consume_scout_custody(self, enabled: bool) -> None:
        toggle = self.custody_toggle()
        expect(toggle).to_be_visible(timeout=10_000)
        if enabled:
            toggle.check()
        else:
            toggle.uncheck()

    def payment_qr_button(self) -> Locator:
        return self.page.locator("#kw-order-payment-qr-btn")

    def payment_qr_dialog(self) -> Locator:
        return self.page.locator("#kw-order-payment-qr-dialog")

    def payment_qr_title(self) -> Locator:
        return self.page.locator("#kw-order-payment-qr-title")

    def payment_qr_image(self) -> Locator:
        return self.page.locator("#kw-order-payment-qr-img")

    def select_payment_method_for_qr(self, method_name: str) -> None:
        select = self.page.locator("#kw-order-payment-method")
        expect(select).to_be_visible(timeout=10_000)
        select.select_option(value=method_name)
        expect(select).to_have_value(method_name)
        expect(self.payment_qr_button()).to_be_visible(timeout=10_000)
        assert self.payment_qr_button().get_attribute("aria-label") == "View QR code"

    def open_payment_qr_preview(self, method_name: str) -> Locator:
        self.select_payment_method_for_qr(method_name)
        self.payment_qr_button().click()
        dialog = self.payment_qr_dialog()
        expect(dialog).to_be_visible(timeout=10_000)
        expect(self.payment_qr_title()).to_have_text(f"{method_name} QR Code", timeout=10_000)
        return dialog

    def close_payment_qr_preview(self) -> None:
        dialog = self.payment_qr_dialog()
        dialog.locator('button.kw-dialog__close[data-dialog-close="kw-order-payment-qr-dialog"]').click()
        expect(dialog).to_be_hidden(timeout=10_000)

    def payment_qr_image_matches_option_url(self, method_name: str) -> str:
        expected = (
            self.page.locator(f'#kw-order-payment-method option[value="{method_name}"]').get_attribute("data-qr-url")
            or ""
        )
        assert expected, f"Payment method option {method_name!r} has no data-qr-url"
        src = self.payment_qr_image().get_attribute("src") or ""
        assert src == expected and src.startswith(("http://", "https://")), f"Unexpected QR image src {src!r}"
        assert self.payment_qr_image().get_attribute("alt") == f"{method_name} QR Code"
        return src

    def wait_for_payment_qr_image_loaded(self, timeout: int = 15_000) -> None:
        img = self.payment_qr_image()
        expect(img).to_be_visible(timeout=timeout)
        deadline = time.monotonic() + timeout / 1000.0
        while time.monotonic() < deadline:
            if bool(img.evaluate("el => el.complete && el.naturalWidth > 0")):
                return
            self.page.wait_for_timeout(100)
        raise AssertionError("Order payment QR preview image did not finish loading")

    def create_partial_address_order(
        self,
        *,
        customer_name: str,
        product_id: str,
        quantity: int,
        address: dict[str, str],
        payment_method: str | None = None,
        consume_scout_custody: bool | None = None,
    ) -> str:
        self._customer_name_input().fill(customer_name)
        self._fill_address(address)
        row = self.line_item_rows().first
        row.locator('select[name="productId"]').select_option(value=product_id)
        row.locator('input[name="quantity"]').fill(str(quantity))
        if payment_method is not None:
            self._select_payment_method(payment_method)
        if consume_scout_custody is not None:
            self.set_consume_scout_custody(consume_scout_custody)
        self._create_order_button().click()
        self.page.wait_for_url(
            lambda u: urllib.parse.urlsplit(u).path.endswith("/orders") and urllib.parse.urlsplit(u).query == "",
            timeout=15_000,
        )
        expect(self.page.locator("#kw-orders-page")).to_be_visible(timeout=15_000)
        self.wait_for_loading()
        assert_clean_page_url(self.page)
        return self.page.url

    def open_delete_order_dialog(self, customer_name: str) -> Locator:
        row = (
            self.page.get_by_role("row").filter(has=self.page.get_by_role("cell", name=customer_name, exact=True)).first
        )
        expect(row).to_be_visible(timeout=10_000)
        row.get_by_role("button", name=f"Delete order for {customer_name}", exact=True).click()
        dialog = self.page.locator('dialog[id^="kw-order-delete-"][open]')
        expect(dialog).to_be_visible(timeout=10_000)
        return dialog

    def confirm_delete_order_dialog(self, dialog: Locator, *, expect_status: int = 200) -> None:
        with self.page.expect_response(
            lambda r: r.request.method == "DELETE" and "/api/ui/campaigns/orders/" in r.url and r.status != 401,
            timeout=15_000,
        ) as resp_info:
            dialog.get_by_role("button", name="Delete", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} deleting order, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        if expect_status == 200:
            expect(dialog).to_be_hidden(timeout=15_000)
            self.wait_for_loading()
        else:
            expect(dialog).to_be_visible(timeout=10_000)
            expect(dialog.get_by_role("alert").first).to_be_visible(timeout=10_000)
