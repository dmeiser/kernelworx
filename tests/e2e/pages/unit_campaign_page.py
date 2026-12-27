"""Unit campaign page object — inventory ledger, custody, movements, fulfillment (UI only).

Covers the ``/units/:unitId/campaigns/:unitCampaignId`` detail page
(``UnitCampaignDetailPage.tsx``, Show & Sell slice 3) and the unit-campaign
creation dialog it is reached from.  The page renders three MUI tabs —
Inventory & Custody, Movement History, and Order Fulfillment — behind a header
carrying the campaign name/year, the unit's display name, and the unit's
council-need basis as a chip.

Selector notes (mirroring :mod:`tests.e2e.pages.units_page`):

* Table rows are targeted by scoping to ``tbody tr`` filtered by text — the
  positions table is the only ``MuiTableContainer-root`` on the Inventory &
  Custody tab, so product-name filtering is unambiguous there.
* Positions-table metrics are read through ``td`` indices in the fixed column
  order the component renders (``POSITION_METRIC_COLUMNS`` + Product/Actions).
* Custody and order cards are MUI ``Stack`` sections whose header is a
  ``Typography`` with ``variant="subtitle1"`` (which renders as an ``<h6>``;
  the locator accepts ``h6`` or ``p`` for variant-mapping robustness); card
  contents are reached through ``xpath=ancestor::div[1]`` from the header —
  the same pattern as the invite and membership rows in ``units_page``.
* MUI ``Select`` options render ``role="option"`` listbox entries; the
  combobox is reached by its associated label (``get_by_role("combobox",
  name=...)``).
* Every MUI ``Alert`` carries ``role="alert"``; mutation errors surface there.
"""

import re
import urllib.parse
from collections.abc import Callable

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage

# Bounded waits (milliseconds / seconds) shared by the settle helpers below.
_DIALOG_TIMEOUT_MS: int = 10_000
_ROW_TIMEOUT_MS: int = 10_000
_CREATE_SETTLE_TIMEOUT_MS: int = 15_000
_MUTATION_TIMEOUT_MS: int = 15_000
_REFETCH_TIMEOUT_S: float = 20.0

# URL shape of the campaign detail route, for capturing the two ids after
# navigation (both segments are percent-encoded in the URL).
_DETAIL_URL_PATTERN = re.compile(r"/units/([^/]+)/campaigns/([^/]+)")


def _graphql_response_for(operation: str) -> Callable:
    """Return a predicate matching a GraphQL response whose body names *operation*.

    Mirrors :mod:`tests.e2e.pages.public_order_page`'s predicate: the response
    must be a ``/graphql`` call whose request body carries *operation*.
    """

    def matches(response) -> bool:
        if "/graphql" not in response.url:
            return False
        body = response.request.post_data or ""
        return operation in body

    return matches


class UnitCampaignPage(BasePage):
    """Page object for one unit campaign's inventory & fulfillment detail page.

    The detail page (``UnitCampaignDetailPage.tsx``) renders the campaign's
    inventory ledger through three MUI tabs — Inventory & Custody, Movement
    History, and Order Fulfillment.  The Inventory & Custody tab hosts the
    product positions table (every §4.1 metric plus BOTH council-need
    readings) and the scout custody cards (issue / return-to-unit-stock);
    Movement History hosts the ledger's movement table behind product and
    type filters; Order Fulfillment hosts the PII-redacted order cards with
    their fulfill / reverse actions.

    Usage::

        campaign = UnitCampaignPage(page)
        campaign.goto(unit_id, unit_campaign_id)
        campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
        campaign.record_receipt("Butter Popcorn", 2, "Opening receipt")
    """

    # Detail-page tab labels (UnitCampaignDetailPage.tsx).
    TAB_INVENTORY: str = "Inventory & Custody"
    TAB_MOVEMENTS: str = "Movement History"
    TAB_ORDERS: str = "Order Fulfillment"

    # Council-need basis chip labels (getCouncilNeedBasisLabel / inventoryMath).
    BASIS_PHYSICAL: str = "Physical Stock"
    BASIS_AFTER_ASSIGNMENTS: str = "After Assignments"

    # Empty-state copy (rendered when the corresponding list is empty).
    _EMPTY_POSITIONS: str = "No inventory positions yet. Receipts and adjustments create them."
    _EMPTY_CUSTODY: str = "No stock is in scouts' custody yet."
    _EMPTY_MOVEMENTS: str = "No movements recorded yet."
    _EMPTY_ORDERS: str = "No orders recorded for this campaign yet."

    # Positions table column order (Product first, metrics, two council-need
    # cells, Actions last).  Index 13 is the actions cell; the need cells read
    # "{label}: {qty}" (e.g. "Physical Stock: 4").
    _COL_KERNEL_PHYSICAL: int = 1
    _COL_SOLD_IN_POSSESSION: int = 2
    _COL_SELLABLE: int = 3
    _COL_ASSIGNED: int = 4
    _COL_UNASSIGNED: int = 5
    _COL_ASSIGNMENT_OVERAGE: int = 6
    _COL_WITH_SCOUT: int = 7
    _COL_TOTAL_UNIT_OWNED: int = 8
    _COL_COUNCIL_ON_ORDER: int = 9
    _COL_UNFULFILLED_DEMAND: int = 10
    _COL_NEED_PRIMARY: int = 11
    _COL_NEED_SECONDARY: int = 12

    # Ledger-write buttons and dialogs (InventoryPositionsSection.tsx).  The
    # dialog submit button carries the dialog's own title.
    _RECEIPT_BTN: str = "Record Receipt"
    _ADJUST_BTN: str = "Adjust Stock"
    _ADJUST_DIALOG_TITLE: str = "Adjust Stock"
    _ON_ORDER_BTN: str = "Adjust On Order"
    _ON_ORDER_DIALOG_TITLE: str = "Adjust On Order"
    _QUANTITY_LABEL: str = "Quantity"
    _DELTA_LABEL: str = "Delta"
    _REASON_LABEL: str = "Reason"

    # Scout custody (ScoutCustodySection.tsx).
    _ISSUE_BTN: str = "Issue Stock to Scout"
    _ISSUE_DIALOG_TITLE: str = "Issue Stock to Scout"
    _SCOUT_LABEL: str = "Scout"
    _PRODUCT_LABEL: str = "Product"
    _ISSUE_SUBMIT_BTN: str = "Issue Stock"
    _RETURN_BTN: str = "Return to Unit stock"
    _RETURN_FIELD_TEMPLATE: str = "{product_name} to return"
    _IN_CUSTODY_SUFFIX: str = "in custody"

    # Movement history (InventoryMovementsSection.tsx).  Row cells: Timestamp,
    # Type, Product, Change, Reason, Actor.
    _MOVEMENT_PRODUCT_LABEL: str = "Product"
    _MOVEMENT_TYPE_LABEL: str = "Movement Type"
    _MOVEMENT_TYPE_RECEIPT: str = "Receipt"
    _MOVEMENT_TYPE_ADJUSTMENT: str = "Stock Adjustment"
    _MOVEMENT_TYPE_ON_ORDER: str = "Council On-Order Adjustment"
    _MOVEMENT_TYPE_ISSUE: str = "Scout Issue"
    _MOVEMENT_TYPE_RETURN: str = "Scout Return"
    _MOVEMENT_COL_TIMESTAMP: int = 0
    _MOVEMENT_COL_TYPE: int = 1
    _MOVEMENT_COL_PRODUCT: int = 2
    _MOVEMENT_COL_CHANGE: int = 3
    _MOVEMENT_COL_REASON: int = 4
    _MOVEMENT_COL_ACTOR: int = 5

    # Order fulfillment (OrderFulfillmentSection.tsx).  Order-card header:
    # "{sellerName} · Ordered {date}".  Line cells: Product, Ordered,
    # Fulfilled, Remaining, Actions.  Fulfillment cells: Source, Record Type,
    # Quantity, When, Actions.
    _ORDER_HEADER_MARK: str = "Ordered"
    _FULFILL_BTN: str = "Fulfill"
    _FULFILL_DIALOG_TITLE: str = "Fulfill Order Line"
    _SOURCE_LABEL: str = "Stock Source"
    _SOURCE_KERNEL: str = "Kernel Stock"
    _SOURCE_COUNCIL: str = "Council Direct"
    _FULFILL_SUBMIT_BTN: str = "Fulfill Line"
    _REVERSE_BTN: str = "Reverse"
    _REVERSE_DIALOG_TITLE: str = "Reverse Fulfillment"
    _REVERSE_SUBMIT_BTN: str = "Reverse Fulfillment"
    _RECORD_TYPE_FULFILLMENT: str = "Fulfillment"

    # Unit campaign creation dialog (UnitCampaignsSection.tsx) — hosted here
    # because the campaign must be created against a KNOWN catalog.
    _CREATE_CAMPAIGN_BTN: str = "Create Unit Campaign"
    _CAMPAIGN_DIALOG_TITLE: str = "Create Unit Campaign"
    _CAMPAIGN_NAME_LABEL: str = "Campaign Name"
    _CAMPAIGN_YEAR_LABEL: str = "Campaign Year"
    _CAMPAIGN_SUBMIT_BTN: str = "Create Campaign"
    _CATALOG_LABEL: str = "Select Catalog"
    _CATALOG_LOADING_TEXT: str = "Loading catalogs..."
    _OPEN_CAMPAIGN_BTN: str = "Open Campaign"
    _UNIT_CAMPAIGNS_TAB: str = "Campaigns"

    def __init__(self, page: Page) -> None:
        """Store the Playwright Page instance.

        Args:
            page: Active Playwright :class:`~playwright.sync_api.Page`.
        """
        super().__init__(page)

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def goto(self, unit_id: str, unit_campaign_id: str) -> None:
        """Navigate to the campaign detail page and wait for content to load.

        Both ids are URL-encoded so identifiers containing ``#`` are
        transmitted correctly (the same pattern as
        :mod:`tests.e2e.pages.units_page`).

        Args:
            unit_id: Raw unit identifier string.
            unit_campaign_id: Raw unit campaign identifier string.
        """
        enc_unit = urllib.parse.quote(unit_id, safe="")
        enc_campaign = urllib.parse.quote(unit_campaign_id, safe="")
        self.navigate(f"/units/{enc_unit}/campaigns/{enc_campaign}")
        self.wait_for_loading()

    def open_campaign_from_unit(self, unit_id: str, campaign_name: str) -> str:
        """Open *campaign_name*'s detail page from the unit and return its id.

        Navigates to the unit detail page, switches to its Campaigns tab, and
        clicks the row's *Open Campaign* button; the resulting URL carries both
        ids (percent-encoded).

        Args:
            unit_id: Raw unit identifier string.
            campaign_name: Substring of the campaign name to open.

        Returns:
            The decoded ``unitCampaignId`` from the detail-page URL.
        """
        enc_unit = urllib.parse.quote(unit_id, safe="")
        self.navigate(f"/units/{enc_unit}")
        self.wait_for_loading()
        tab = self.page.get_by_role("tab", name=self._UNIT_CAMPAIGNS_TAB, exact=True)
        expect(tab).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        tab.click()
        self.wait_for_loading()
        row = self._campaign_row(campaign_name)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        row.get_by_role("button", name=self._OPEN_CAMPAIGN_BTN, exact=True).click()
        self.wait_for_url_contains("/campaigns/")
        self.wait_for_loading()
        match = _DETAIL_URL_PATTERN.search(urllib.parse.unquote(self.page.url))
        assert match, f"Expected a /units/{{id}}/campaigns/{{id}} URL; got: {self.page.url}"
        return match.group(2)

    def _campaign_row(self, campaign_name: str) -> Locator:
        """Return the campaign row containing *campaign_name*.

        The row's header Stack carries the name, year, chips, and the Edit /
        Deactivate / Open Campaign actions; the header (a ``subtitle1``
        ``Typography``, rendered as an ``<h6>``) is the row's identifying
        text, and the Stack is its first ancestor div (the same pattern as
        ``units_page``'s membership rows).

        Args:
            campaign_name: Substring of the campaign name.
        """
        heading = self.page.locator("h6, p").filter(has_text=campaign_name).first
        return heading.locator("xpath=ancestor::div[1]")

    def switch_to_tab(self, label: str) -> None:
        """Click the detail-page tab named *label* and wait for the section.

        Args:
            label: One of :attr:`TAB_INVENTORY`, :attr:`TAB_MOVEMENTS`, or
                :attr:`TAB_ORDERS`.
        """
        tab = self.page.get_by_role("tab", name=label, exact=True)
        expect(tab).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        tab.click()
        self.wait_for_loading()

    def has_basis_chip(self, label: str) -> bool:
        """Return ``True`` when the header chip shows the council-need *label*.

        The chip's text is exactly the basis label; the positions table's need
        cells read ``"{label}: {qty}"`` and never match an exact lookup.

        Args:
            label: :attr:`BASIS_PHYSICAL` or :attr:`BASIS_AFTER_ASSIGNMENTS`.
        """
        chip = self.page.get_by_text(label, exact=True)
        return chip.first.is_visible()

    # ------------------------------------------------------------------
    # Positions table (Inventory & Custody tab)
    # ------------------------------------------------------------------

    def position_row(self, product_name: str) -> Locator:
        """Return the positions-table row whose product cell is *product_name*.

        The positions table is the only table rendered on the Inventory &
        Custody tab (custody cards are ``Stack`` sections), so filtering body
        rows by the exact product name is unambiguous.

        Args:
            product_name: Exact product name (case-sensitive).
        """
        return self.page.locator("tbody tr").filter(has=self.page.get_by_text(product_name, exact=True)).first

    def has_position(self, product_name: str) -> bool:
        """Return ``True`` when a position row for *product_name* is visible.

        Args:
            product_name: Exact product name (case-sensitive).
        """
        return self.position_row(product_name).is_visible()

    def has_empty_positions(self) -> bool:
        """Return ``True`` when the positions section renders its empty state."""
        empty = self.page.get_by_text(self._EMPTY_POSITIONS)
        return empty.first.is_visible()

    def position_metric(self, product_name: str, column: int) -> int:
        """Return the integer metric *column*'s cell on *product_name*'s row.

        Args:
            product_name: Exact product name (case-sensitive).
            column: One of the ``_COL_*`` constants (e.g.
                :attr:`_COL_KERNEL_PHYSICAL`).

        Returns:
            The cell's integer value.
        """
        cell = self.position_row(product_name).locator("td").nth(column)
        return int(cell.inner_text().strip())

    def need_cell(self, product_name: str, column: int) -> str:
        """Return a council-need cell's text, ``"{label}: {qty}"``.

        Args:
            product_name: Exact product name (case-sensitive).
            column: :attr:`_COL_NEED_PRIMARY` or :attr:`_COL_NEED_SECONDARY`.

        Returns:
            The cell's text, e.g. ``"Physical Stock: 4"``.
        """
        return self.position_row(product_name).locator("td").nth(column).inner_text().strip()

    # ------------------------------------------------------------------
    # Shared dialog / select helpers
    # ------------------------------------------------------------------

    def _pick_select_option(self, select_label: str, option_text: str) -> None:
        """Open the *select_label* combobox and click the option matching *option_text*.

        Mirrors :meth:`UnitsPage._pick_combobox_option`: the MUI Select renders
        a visible combobox whose listbox options are ``role="option"`` entries.

        Args:
            select_label: Accessible name of the MUI Select combobox.
            option_text: Substring of the option label to click.
        """
        combobox = self.page.get_by_role("combobox", name=select_label)
        expect(combobox).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        combobox.click()
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=_DIALOG_TIMEOUT_MS)
        option = listbox.locator('[role="option"]', has_text=option_text).first
        expect(option).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        option.click()
        expect(listbox).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)

    def _submit_dialog(self, dialog_title: str, submit_label: str) -> Locator:
        """Wait for the dialog titled *dialog_title* and return its submit button.

        Args:
            dialog_title: Exact accessible dialog title text.
            submit_label: The submit button's label inside the dialog.

        Returns:
            Locator for the dialog's submit button.
        """
        dialog = self.wait_for_dialog(dialog_title)
        button = dialog.get_by_role("button", name=submit_label, exact=True)
        expect(button).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        return button

    def _await_inventory_write(self, trigger: Callable[[], None], operation: str) -> None:
        """Run *trigger* and await its mutation and inventory refetch."""
        with self.page.expect_response(
            _graphql_response_for("query UnitCampaignInventory"), timeout=_MUTATION_TIMEOUT_MS
        ) as inv_info:
            with self.page.expect_response(
                _graphql_response_for(f"mutation {operation}"), timeout=_MUTATION_TIMEOUT_MS
            ) as response_info:
                trigger()
            payload = response_info.value.json()
            errors = payload.get("errors") or []
            assert not errors, f"{operation} failed: {errors}"
        inv_payload = inv_info.value.json()
        inv_errors = inv_payload.get("errors") or []
        assert not inv_errors, f"UnitCampaignInventory refetch failed: {inv_errors}"

    def _await_order_fulfillment_write(self, trigger: Callable[[], None], operation: str) -> None:
        """Run *trigger* and await its mutation plus both refetched queries."""
        with self.page.expect_response(
            _graphql_response_for("query UnitCampaignInventory"), timeout=_MUTATION_TIMEOUT_MS
        ) as inv_info:
            with self.page.expect_response(
                _graphql_response_for("query UnitScoutCampaignOrders"), timeout=_MUTATION_TIMEOUT_MS
            ) as orders_info:
                with self.page.expect_response(
                    _graphql_response_for(f"mutation {operation}"), timeout=_MUTATION_TIMEOUT_MS
                ) as response_info:
                    trigger()
                payload = response_info.value.json()
                errors = payload.get("errors") or []
                assert not errors, f"{operation} failed: {errors}"
        orders_payload = orders_info.value.json()
        orders_errors = orders_payload.get("errors") or []
        assert not orders_errors, f"UnitScoutCampaignOrders refetch failed: {orders_errors}"
        inv_payload = inv_info.value.json()
        inv_errors = inv_payload.get("errors") or []
        assert not inv_errors, f"UnitCampaignInventory refetch failed: {inv_errors}"

    def _wait_write_settled(
        self, dialog: Locator, submit: Locator, operation: str, *, include_orders: bool = False
    ) -> None:
        """Submit through *submit*, await the required refetches, then settle.

        Awaiting the mutation's GraphQL response first turns a server-side
        rejection into an immediate assertion failure carrying the server's
        message; the dialog close and the refetched snapshot then follow, so
        callers observe the post-write state.

        Args:
            dialog: The dialog whose submission is in flight.
            submit: The dialog's submit button locator.
            operation: The GraphQL mutation operation name.
            include_orders: Also await the order-fulfillment query refetch.
        """
        if include_orders:
            self._await_order_fulfillment_write(submit.click, operation)
        else:
            self._await_inventory_write(submit.click, operation)
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # Ledger writes: receipt / stock adjustment / on-order adjustment
    # ------------------------------------------------------------------

    def record_receipt(self, product_name: str, quantity: int, reason: str = "") -> None:
        """Record a stock receipt through the row's *Record Receipt* dialog.

        The quantity must be a positive whole number; the reason is optional.
        Waits for the dialog to close and the refetched positions to render.

        Args:
            product_name: Exact product name on a visible position row.
            quantity: Units received (at least 1).
            reason: Optional free-text reason recorded with the movement.
        """
        row = self.position_row(product_name)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        expected_physical = self.position_metric(product_name, self._COL_KERNEL_PHYSICAL) + quantity
        row.get_by_role("button", name=self._RECEIPT_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._RECEIPT_BTN)
        dialog.get_by_label(self._QUANTITY_LABEL).fill(str(quantity))
        if reason:
            dialog.get_by_label(self._REASON_LABEL).fill(reason)
        submit = self._submit_dialog(self._RECEIPT_BTN, self._RECEIPT_BTN)
        self._wait_write_settled(dialog, submit, "RecordInventoryReceipt")
        expect(self.position_row(product_name).locator("td").nth(self._COL_KERNEL_PHYSICAL)).to_have_text(
            str(expected_physical), timeout=_ROW_TIMEOUT_MS
        )

    def adjust_stock(self, product_name: str, delta: int, reason: str) -> None:
        """Apply a signed stock adjustment through the *Adjust Stock* dialog.

        The delta is a non-zero signed whole number and the reason is REQUIRED
        (the dialog refuses a blank reason before submitting).

        Args:
            product_name: Exact product name on a visible position row.
            delta: Signed change to kernel physical stock (e.g. ``2`` or ``-1``).
            reason: Explanation recorded with the movement (must not be blank).
        """
        row = self.position_row(product_name)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        expected_physical = self.position_metric(product_name, self._COL_KERNEL_PHYSICAL) + delta
        row.get_by_role("button", name=self._ADJUST_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._ADJUST_DIALOG_TITLE)
        dialog.get_by_label(self._DELTA_LABEL).fill(f"{delta:+d}")
        dialog.get_by_label(self._REASON_LABEL).fill(reason)
        submit = self._submit_dialog(self._ADJUST_DIALOG_TITLE, self._ADJUST_DIALOG_TITLE)
        self._wait_write_settled(dialog, submit, "AdjustInventory")
        expect(self.position_row(product_name).locator("td").nth(self._COL_KERNEL_PHYSICAL)).to_have_text(
            str(expected_physical), timeout=_ROW_TIMEOUT_MS
        )

    def adjust_on_order(self, product_name: str, delta: int, reason: str = "") -> None:
        """Adjust the council on-order quantity through the *Adjust On Order* dialog.

        The delta is a non-zero signed whole number; the reason is optional.

        Args:
            product_name: Exact product name on a visible position row.
            delta: Signed change to the council on-order quantity.
            reason: Optional free-text reason recorded with the movement.
        """
        row = self.position_row(product_name)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        expected_on_order = self.position_metric(product_name, self._COL_COUNCIL_ON_ORDER) + delta
        row.get_by_role("button", name=self._ON_ORDER_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._ON_ORDER_DIALOG_TITLE)
        dialog.get_by_label(self._DELTA_LABEL).fill(f"{delta:+d}")
        if reason:
            dialog.get_by_label(self._REASON_LABEL).fill(reason)
        submit = self._submit_dialog(self._ON_ORDER_DIALOG_TITLE, self._ON_ORDER_DIALOG_TITLE)
        self._wait_write_settled(dialog, submit, "AdjustCouncilOnOrder")
        expect(self.position_row(product_name).locator("td").nth(self._COL_COUNCIL_ON_ORDER)).to_have_text(
            str(expected_on_order), timeout=_ROW_TIMEOUT_MS
        )

    # ------------------------------------------------------------------
    # Scout custody: issue / return-to-unit-stock
    # ------------------------------------------------------------------

    def custody_card(self, seller_name: str) -> Locator:
        """Return the custody card stack for *seller_name*.

        Each card's header is a ``Typography`` (``subtitle1`` renders an
        ``<h6>``) reading ``"{sellerName} · {totalQty} in custody"``; the
        card's first ancestor div is the Stack carrying the header, the
        per-product rows, and the return form.

        Args:
            seller_name: Seller profile name shown on the card.
        """
        header = self.page.locator("h6, p").filter(has_text=seller_name).filter(has_text=self._IN_CUSTODY_SUFFIX).first
        return header.locator("xpath=ancestor::div[1]")

    def has_custody_card(self, seller_name: str) -> bool:
        """Return ``True`` when a custody card for *seller_name* is visible.

        Args:
            seller_name: Seller profile name shown on the card.
        """
        return self.custody_card(seller_name).is_visible()

    def has_empty_custody(self) -> bool:
        """Return ``True`` when the custody section renders its empty state."""
        empty = self.page.get_by_text(self._EMPTY_CUSTODY)
        return empty.first.is_visible()

    def custody_total(self, seller_name: str) -> int:
        """Return the stock total shown on *seller_name*'s custody card header.

        The header reads ``"{sellerName} · {totalQty} in custody"``; this parses
        the integer between the seller name and the suffix.

        Args:
            seller_name: Seller profile name shown on the card.

        Returns:
            The card's total custody quantity.
        """
        header = (
            self.page.locator("h6, p")
            .filter(has_text=seller_name)
            .filter(has_text=self._IN_CUSTODY_SUFFIX)
            .first.inner_text()
        )
        match = re.search(r"(\d+)\s*" + re.escape(self._IN_CUSTODY_SUFFIX), header)
        assert match, f"Custody header {header!r} does not carry a quantity"
        return int(match.group(1))

    def custody_product_qty(self, seller_name: str, product_name: str) -> int | None:
        """Return *seller_name*'s custody quantity for *product_name*, or None.

        Each custody card lists one ``"{productName}: {qty}"`` line per product
        the scout holds (a ``Typography`` body2 row).

        Args:
            seller_name: Seller profile name shown on the card.
            product_name: Product name substring on the card's line.

        Returns:
            The quantity, or ``None`` when the card holds no such product.
        """
        line = self.custody_card(seller_name).locator("p").filter(has_text=product_name).first
        if not line.is_visible():
            return None
        text = line.inner_text()
        match = re.search(r":\s*(\d+)\s*$", text)
        return int(match.group(1)) if match else None

    def issue_stock(self, seller_name: str, product_name: str, quantity: int, reason: str = "") -> None:
        """Issue stock to a scout through the *Issue Stock to Scout* dialog.

        Picks the ACTIVE roster member by seller name and the product by name,
        fills the positive whole-number quantity (and an optional reason), and
        submits; waits for the dialog to close and the snapshot to refetch.

        Args:
            seller_name: Seller profile name on the roster (option label).
            product_name: Product name on a visible position row (option label).
            quantity: Units issued (at least 1).
            reason: Optional free-text reason recorded with the movement.
        """
        expected_physical = self.position_metric(product_name, self._COL_KERNEL_PHYSICAL) - quantity
        self.get_by_role_button(self._ISSUE_BTN).click()
        dialog = self.wait_for_dialog(self._ISSUE_DIALOG_TITLE)
        self._pick_select_option(self._SCOUT_LABEL, seller_name)
        self._pick_select_option(self._PRODUCT_LABEL, product_name)
        dialog.get_by_label(self._QUANTITY_LABEL).fill(str(quantity))
        if reason:
            dialog.get_by_label(self._REASON_LABEL).fill(reason)
        submit = self._submit_dialog(self._ISSUE_DIALOG_TITLE, self._ISSUE_SUBMIT_BTN)
        self._wait_write_settled(dialog, submit, "IssueStockToScout")
        expect(self.position_row(product_name).locator("td").nth(self._COL_KERNEL_PHYSICAL)).to_have_text(
            str(expected_physical), timeout=_ROW_TIMEOUT_MS
        )

    def return_to_unit_stock(self, seller_name: str, product_name: str, quantity: int, reason: str = "") -> None:
        """Return stock from a scout through the card's inline return form.

        Fills *seller_name*'s ``"{productName} to return"`` field (and an
        optional reason), clicks *Return to Unit stock* once, and waits for the
        refetched snapshot.  The form validates the whole batch before
        submitting — an over-custody or malformed quantity is refused locally.

        Args:
            seller_name: Seller profile name shown on the custody card.
            product_name: Product name the scout holds in custody.
            quantity: Units returned (at least 1, at most the custody balance).
            reason: Optional free-text reason recorded with the movements.
        """
        card = self.custody_card(seller_name)
        expect(card).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        field = card.get_by_label(self._RETURN_FIELD_TEMPLATE.format(product_name=product_name))
        expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        field.fill(str(quantity))
        if reason:
            card.get_by_label(self._REASON_LABEL).fill(reason)
        # The inline form has no dialog; the mutation's GraphQL response is
        # awaited directly, then the refetched snapshot settles.
        button = card.get_by_role("button", name=self._RETURN_BTN, exact=True)
        expected_physical = self.position_metric(product_name, self._COL_KERNEL_PHYSICAL) + quantity
        self._await_inventory_write(button.click, "ReturnStockFromScout")
        self.wait_for_loading()
        expect(self.position_row(product_name).locator("td").nth(self._COL_KERNEL_PHYSICAL)).to_have_text(
            str(expected_physical), timeout=_ROW_TIMEOUT_MS
        )

    # ------------------------------------------------------------------
    # Alert helpers
    # ------------------------------------------------------------------

    def has_error_alert(self) -> bool:
        """Return ``True`` when a MUI error-severity alert is visible.

        MUI Alert severity classes carry the severity (``error`` renders
        ``MuiAlert-standardError`` or ``MuiAlert-filledError``).
        """
        alert = self.page.locator("[class*='MuiAlert-standardError'], [class*='MuiAlert-filledError']").first
        return alert.is_visible()

    def has_visible_spinner(self) -> bool:
        """Return ``True`` when any MUI progress spinner is currently visible."""
        spinner = self.page.locator(self._SPINNER)
        return any(element.is_visible() for element in spinner.all())

    # ------------------------------------------------------------------
    # Unit campaign creation (dialog hosted by the unit's Campaigns tab)
    # ------------------------------------------------------------------

    def create_in_unit(self, unit_id: str, campaign_name: str, campaign_year: int, catalog_name: str) -> str:
        """Create a unit campaign against a KNOWN catalog and return its id.

        Mirrors :meth:`UnitsPage.create_unit_campaign` but selects the catalog
        option by *catalog_name* instead of the first enabled option, so the
        campaign sells from the catalog the caller seeded.  After the dialog
        closes and the refetched row renders, the campaign's *Open Campaign*
        button yields the ``unitCampaignId`` from the detail-page URL.

        Args:
            unit_id: Raw unit identifier string (the caller must be its admin).
            campaign_name: Human-readable campaign name.
            campaign_year: Campaign year (the field bounds 2020-2050).
            catalog_name: Substring of the catalog option to select.

        Returns:
            The decoded ``unitCampaignId`` of the new campaign.
        """
        enc_unit = urllib.parse.quote(unit_id, safe="")
        self.navigate(f"/units/{enc_unit}")
        self.wait_for_loading()
        tab = self.page.get_by_role("tab", name=self._UNIT_CAMPAIGNS_TAB, exact=True)
        expect(tab).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        tab.click()
        self.wait_for_loading()
        self.get_by_role_button(self._CREATE_CAMPAIGN_BTN).click()
        dialog = self.wait_for_dialog(self._CAMPAIGN_DIALOG_TITLE)
        self.page.get_by_label(self._CAMPAIGN_NAME_LABEL).fill(campaign_name)
        self.page.get_by_label(self._CAMPAIGN_YEAR_LABEL).fill(str(campaign_year))
        self._pick_catalog_option(catalog_name)
        dialog.get_by_role("button", name=self._CAMPAIGN_SUBMIT_BTN, exact=True).click()
        expect(dialog).to_be_hidden(timeout=_CREATE_SETTLE_TIMEOUT_MS)
        self.wait_for_loading()
        expect(self._campaign_row(campaign_name)).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        return self.open_campaign_from_unit(unit_id, campaign_name)

    def _pick_catalog_option(self, catalog_name: str) -> None:
        """Click the *Select Catalog* option whose label contains *catalog_name*.

        Mirrors :meth:`UnitsPage._pick_catalog_option`'s loading-placeholder
        wait, then matches the intended catalog by name instead of taking the
        first enabled option.

        Args:
            catalog_name: Substring of the catalog option label to click.
        """
        combobox = self.page.get_by_role("combobox", name=self._CATALOG_LABEL)
        expect(combobox).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        combobox.click()
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=_DIALOG_TIMEOUT_MS)
        loading = listbox.locator('[role="option"]', has_text=self._CATALOG_LOADING_TEXT)
        try:
            if loading.count() > 0:
                expect(loading).to_have_count(0, timeout=_DIALOG_TIMEOUT_MS)
            option = listbox.locator('[role="option"]:not([aria-disabled="true"])', has_text=catalog_name).first
            expect(option).to_be_visible(timeout=_DIALOG_TIMEOUT_MS)
        except AssertionError as exc:
            raise AssertionError(
                f"No catalog option matching {catalog_name!r} found in the unit campaign dialog. "
                "The admin must create the catalog before running this test. "
                "See tests/e2e/README.md for prerequisites."
            ) from exc
        option.click()
        expect(listbox).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)

    # ------------------------------------------------------------------
    # Movement history (Movement History tab)
    # ------------------------------------------------------------------

    def movement_rows(self) -> list[Locator]:
        """Return every movement row, in DOM order (newest first).

        The movements table is the only table on this tab; its body rows are
        ``tbody tr`` elements.  The header row lives in ``thead`` and is
        excluded.

        Returns:
            List of row locators (one per recorded movement on the page).
        """
        return self.page.locator("tbody tr").all()

    def has_empty_movements(self) -> bool:
        """Return ``True`` when the movements list renders its empty state."""
        empty = self.page.get_by_text(self._EMPTY_MOVEMENTS)
        return empty.first.is_visible()

    def movement_cells(self, row: Locator) -> list[str]:
        """Return the stripped text of every cell on *row*.

        Cell order: Timestamp, Type, Product, Change, Reason, Actor (the
        Reason cell reads ``"—"`` when the movement recorded no reason).

        Args:
            row: A locator from :meth:`movement_rows`.

        Returns:
            List of cell texts.
        """
        return [cell.inner_text().strip() for cell in row.locator("td").all()]

    def select_movement_product(self, product_name: str) -> None:
        """Filter the movements table to *product_name* via the *Product* select.

        Args:
            product_name: Product name option label (``"All products"`` clears).
        """
        self._pick_select_option(self._MOVEMENT_PRODUCT_LABEL, product_name)
        self.wait_for_loading()

    def select_movement_type(self, type_label: str) -> None:
        """Filter the movements table to *type_label* via the *Movement Type* select.

        Args:
            type_label: One of the friendly type labels (``"Receipt"``,
                ``"Stock Adjustment"``, ``"Scout Issue"``, ``"Scout Return"``,
                ``"Order Kernel Fulfillment"``, ``"Order Council Fulfillment"``).
        """
        self._pick_select_option(self._MOVEMENT_TYPE_LABEL, type_label)
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # Order fulfillment (Order Fulfillment tab)
    # ------------------------------------------------------------------

    def order_card(self, seller_name: str) -> Locator:
        """Return the order card stack for *seller_name*.

        Each card's header is a ``Typography`` (``subtitle1`` renders an
        ``<h6>``) reading ``"{sellerName} · Ordered {date}"``; the card's
        first ancestor div is the Stack carrying the header, the line-item
        table, and the fulfillment table.

        Args:
            seller_name: Seller profile name shown on the card.
        """
        header = self.page.locator("h6, p").filter(has_text=seller_name).filter(has_text=self._ORDER_HEADER_MARK).first
        return header.locator("xpath=ancestor::div[1]")

    def has_order_card(self, seller_name: str) -> bool:
        """Return ``True`` when an order card for *seller_name* is visible.

        Args:
            seller_name: Seller profile name shown on the card.
        """
        return self.order_card(seller_name).is_visible()

    def has_empty_orders(self) -> bool:
        """Return ``True`` when the orders list renders its empty state."""
        empty = self.page.get_by_text(self._EMPTY_ORDERS)
        return empty.first.is_visible()

    def order_card_text(self, seller_name: str) -> str:
        """Return the inner text of *seller_name*'s order card.

        Used to assert the PII-redacted view carries the seller's name but no
        buyer-facing content (no customer name, phone, address, payment, or
        notes anywhere on the card).

        Args:
            seller_name: Seller profile name shown on the card.

        Returns:
            The card's full inner text.
        """
        return self.order_card(seller_name).inner_text()

    def order_line_row(self, seller_name: str, product_name: str) -> Locator:
        """Return *seller_name*'s order line row for *product_name*.

        The line table is the card's first ``MuiTableContainer-root``; its body
        rows carry Product, Ordered, Fulfilled, Remaining, and the Fulfill
        action (the fulfillment table has no product column).

        Args:
            seller_name: Seller profile name shown on the card.
            product_name: Product name substring on the line.

        Returns:
            Locator for the line's table row.
        """
        card = self.order_card(seller_name)
        lines = card.locator("div.MuiTableContainer-root").first
        return lines.locator("tbody tr").filter(has_text=product_name).first

    def order_line_metrics(self, seller_name: str, product_name: str) -> tuple[int, int, int]:
        """Return ``(ordered, fulfilled, remaining)`` for one order line.

        Args:
            seller_name: Seller profile name shown on the card.
            product_name: Product name substring on the line.

        Returns:
            The line's ordered / fulfilled / remaining quantities.
        """
        row = self.order_line_row(seller_name, product_name)
        cells = row.locator("td").all()
        return (int(cells[1].inner_text()), int(cells[2].inner_text()), int(cells[3].inner_text()))

    def fulfill_line(self, seller_name: str, product_name: str, source_label: str, quantity: int) -> None:
        """Fulfill one order line through the *Fulfill Order Line* dialog.

        Clicks the line's *Fulfill* button, picks the stock source (``Kernel
        Stock`` or ``Council Direct`` — the dialog never offers Scout Custody),
        fills the quantity, and submits; waits for the dialog to close and the
        orders query to refetch.

        Args:
            seller_name: Seller profile name shown on the order card.
            product_name: Product name substring on the line to fulfill.
            source_label: :attr:`_SOURCE_KERNEL` or :attr:`_SOURCE_COUNCIL`.
            quantity: Units to fulfill (1..the line's remaining quantity).
        """
        row = self.order_line_row(seller_name, product_name)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        _, before_fulfilled, _ = self.order_line_metrics(seller_name, product_name)
        expected_fulfilled = before_fulfilled + quantity
        row.get_by_role("button", name=self._FULFILL_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._FULFILL_DIALOG_TITLE)
        self._pick_select_option(self._SOURCE_LABEL, source_label)
        dialog.get_by_label(self._QUANTITY_LABEL).fill(str(quantity))
        submit = self._submit_dialog(self._FULFILL_DIALOG_TITLE, self._FULFILL_SUBMIT_BTN)
        self._wait_write_settled(dialog, submit, "FulfillIndividualOrderLine", include_orders=True)
        expect(self.order_line_row(seller_name, product_name).locator("td").nth(2)).to_have_text(
            str(expected_fulfilled), timeout=_ROW_TIMEOUT_MS
        )

    def fulfillment_rows(self, seller_name: str) -> list[Locator]:
        """Return *seller_name*'s order fulfillment rows, in DOM order.

        The fulfillment table is the card's second ``MuiTableContainer-root``;
        its body rows carry Source, Record Type, Quantity, When, and the
        Reverse action (disabled once the record is reversed).

        Args:
            seller_name: Seller profile name shown on the order card.

        Returns:
            List of fulfillment row locators.
        """
        card = self.order_card(seller_name)
        table = card.locator("div.MuiTableContainer-root").nth(1)
        return table.locator("tbody tr").all()

    def reverse_fulfillment(self, seller_name: str, source_label: str, reason: str) -> None:
        """Reverse a fulfillment through the *Reverse Fulfillment* dialog.

        Finds the fulfillment row whose Source cell is *source_label* and
        whose Record Type cell is ``"Fulfillment"`` with an enabled Reverse
        button (reversal records are skipped), fills the REQUIRED reason, and
        submits; waits for the dialog to close and the orders query to
        refetch.

        Args:
            seller_name: Seller profile name shown on the order card.
            source_label: Source label of the row to reverse (``"Kernel Stock"``
                or ``"Council Direct"``).
            reason: Explanation for the reversal (the dialog refuses blank).
        """
        before_rows = len(self.fulfillment_rows(seller_name))
        rows = self.fulfillment_rows(seller_name)
        target: Locator | None = None
        for row in rows:
            cells = [cell.inner_text().strip() for cell in row.locator("td").all()]
            if (
                len(cells) >= 2
                and cells[0] == source_label
                and cells[1] == self._RECORD_TYPE_FULFILLMENT
                and row.get_by_role("button", name=self._REVERSE_BTN, exact=True).is_enabled()
            ):
                target = row
                break
        assert target is not None, f"No active {source_label} fulfillment row on {seller_name}'s order card"
        target.get_by_role("button", name=self._REVERSE_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._REVERSE_DIALOG_TITLE)
        dialog.get_by_label(self._REASON_LABEL).fill(reason)
        submit = self._submit_dialog(self._REVERSE_DIALOG_TITLE, self._REVERSE_SUBMIT_BTN)
        self._wait_write_settled(dialog, submit, "ReverseIndividualOrderFulfillment", include_orders=True)
        expect(
            self.order_card(seller_name).locator("div.MuiTableContainer-root").nth(1).locator("tbody tr")
        ).to_have_count(before_rows + 1, timeout=_ROW_TIMEOUT_MS)
