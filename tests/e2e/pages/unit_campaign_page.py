"""Unit campaign page object — inventory ledger, custody, movements, fulfillment (UI only).

Covers the ``/units/:unitId/campaigns/:unitCampaignId`` detail page
(``UnitCampaignDetailPage.tsx``, Show & Sell slice 3) and the unit-campaign
creation dialog it is reached from.  The page renders seven MUI tabs — Stock,
Show & Sells, Scout Custody, Order Fulfillment, Scout Credits, Movement
History, and We Owe — behind a header carrying the campaign name/year, the
unit's display name, and the unit's council-need basis as a chip.  The active
tab is URL-persistent as a clean kebab-case path segment
(``/units/:unitId/campaigns/:unitCampaignId/:tab`` — zero query strings), so a
hard refresh reopens the same section; :attr:`UnitCampaignPage.TAB_QUERY` maps
each tab label to its canonical path segment.

Selector notes (mirroring :mod:`tests.e2e.pages.units_page`):

* Table rows are targeted by scoping to ``tbody tr`` filtered by text — the
  positions table is the only ``MuiTableContainer-root`` on the Stock tab (the
  only section that tab renders), so product-name filtering is unambiguous
  there.
* The positions table has TWO layouts: a compact default (Product, On Hand,
  Available, Assigned, With Scouts, Council Need) and the expanded
  twelve-metric view behind the ``Show all columns`` switch.  The ``_COL_*``
  indices address the EXPANDED layout, so every metric read expands the table
  first — see :meth:`UnitCampaignPage.ensure_all_columns`.
* A row's three ledger writes are ``Tooltip``-wrapped ``IconButton``s whose
  accessible names (``aria-label``) are exactly *Record Receipt*, *Adjust
  Stock*, and *Adjust On Order* in BOTH layouts, so the button lookups scoped
  to :meth:`position_row` need no layout argument.
* The batch writes share one dialog shape: the Stock tab's header *Receive
  Inventory* button and the custody *Issue Stock to Scout* dialog each carry
  one ``"Quantity to <verb> for {product}"`` field per catalog product (no
  Product select), an optional *Reason* field, and a single submit — see
  :meth:`UnitCampaignPage.receive_inventory_batch` and
  :meth:`UnitCampaignPage.issue_stock_batch`.
* Scout custody is a compact table (``table[aria-label="Scout custody
  balances"]``) with one ``<tr>`` per scout: the seller's display name, the
  total held, one ``"{productName}: {qty}"`` chip per held product, and the
  *Issue More* / *Return Stock* icon actions; the return flow is the *Return
  Stock* dialog (mutation ``ReturnStockFromScout``).
* Order cards are MUI ``Stack`` sections whose header is a ``Typography``
  with ``variant="subtitle1"`` (which renders as an ``<h6>``; the locator
  accepts ``h6`` or ``p`` for variant-mapping robustness); card contents are
  reached through ``xpath=ancestor::div[1]`` from the header — the same
  pattern as the invite and membership rows in ``units_page``.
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
    inventory ledger through seven MUI tabs, each URL-persistent as a clean
    kebab-case path segment (``/units/:unitId/campaigns/:unitCampaignId/:tab`` —
    zero query strings):

    * **Stock** (:attr:`TAB_STOCK`, the default) — the product positions table
      ONLY: every §4.1 metric plus BOTH council-need readings in the expanded
      twelve-column view, six columns in the compact default.
    * **Scout Custody** (:attr:`TAB_CUSTODY`) — the scout custody table rows
      (issue / return-to-unit-stock).  These moved OFF the positions tab, so
      every custody helper pins this tab first and every positions helper pins
      :attr:`TAB_STOCK` first.
    * **Show & Sells** (:attr:`TAB_SHOW_SELLS`), **Order Fulfillment**
      (:attr:`TAB_ORDERS`), **Scout Credits** (:attr:`TAB_CREDITS`), **Movement
      History** (:attr:`TAB_MOVEMENTS`), and **We Owe** (:attr:`TAB_WE_OWE`).

    :attr:`TAB_INVENTORY` is kept as an alias of :attr:`TAB_STOCK` so callers
    written against the retired "Inventory & Custody" label keep landing on
    the same tab.

    Usage::

        campaign = UnitCampaignPage(page)
        campaign.goto(unit_id, unit_campaign_id)
        campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
        campaign.record_receipt("Butter Popcorn", 2, "Opening receipt")
    """

    # Detail-page tab labels (UnitCampaignDetailPage.tsx), in on-screen order.
    TAB_STOCK: str = "Stock"
    TAB_SHOW_SELLS: str = "Show & Sells"
    TAB_CUSTODY: str = "Scout Custody"
    TAB_ORDERS: str = "Order Fulfillment"
    TAB_CREDITS: str = "Scout Credits"
    TAB_MOVEMENTS: str = "Movement History"
    TAB_WE_OWE: str = "We Owe"

    #: Alias of :attr:`TAB_STOCK` for callers written against the retired
    #: "Inventory & Custody" label — it lands on the same tab.
    TAB_INVENTORY: str = "Stock"

    #: Canonical kebab-case path segment per tab label — the page's URL
    #: persistence (``/units/:unitId/campaigns/:unitCampaignId/:tab``).  The
    #: retired camelCase spellings (``showSells``, ``weOwe``, ``inventory``) are
    #: accepted by the page as legacy aliases, but these kebab-case segments are
    #: the canonical clean-URL contract.
    TAB_QUERY: dict[str, str] = {
        TAB_STOCK: "stock",
        TAB_SHOW_SELLS: "show-sells",
        TAB_CUSTODY: "custody",
        TAB_ORDERS: "orders",
        TAB_CREDITS: "credits",
        TAB_MOVEMENTS: "movements",
        TAB_WE_OWE: "we-owe",
    }

    # Council-need basis chip labels (getCouncilNeedBasisLabel / inventoryMath).
    BASIS_PHYSICAL: str = "Physical Stock"
    BASIS_AFTER_ASSIGNMENTS: str = "After Assignments"

    # Empty-state copy (rendered when the corresponding list is empty).
    _EMPTY_POSITIONS: str = "No inventory positions yet. Receipts and adjustments create them."
    _EMPTY_CUSTODY: str = "No stock is in scouts' custody yet."
    _EMPTY_MOVEMENTS: str = "No movements recorded yet."
    _EMPTY_ORDERS: str = "No orders recorded for this campaign yet."

    # The Stock tab's compact/full toggle (InventoryPositionsSection.tsx).
    # Compact is the DEFAULT: Product + On Hand + Available + Assigned + With
    # Scouts + Council Need (primary) + Actions.  Checking the switch expands
    # the twelve metric columns the ``_COL_*`` indices below address.
    _ALL_COLUMNS_LABEL: str = "Show all columns"

    #: A header that exists ONLY in the expanded view — the oracle
    #: :meth:`ensure_all_columns` waits on.
    _FULL_VIEW_MARKER_COLUMN: str = "Sold in Possession"

    # Positions table column order in the EXPANDED twelve-metric view (Product
    # first, the twelve metrics, two council-need cells, Actions last).  Index
    # 13 is the actions cell; the need cells read "{label}: {qty}" (e.g.
    # "Physical Stock: 4").  These indices are meaningless in the compact
    # default view — call :meth:`ensure_all_columns` before reading one.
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
    # The Stock tab's header batch-receipt button and its dialog: one
    # "Quantity to receive for {product}" field per catalog product, submit
    # labelled with the dialog title (mutation RecordInventoryReceipts).
    _BATCH_RECEIPT_BTN: str = "Receive Inventory"
    _BATCH_RECEIPT_DIALOG_TITLE: str = "Receive Inventory"
    _BATCH_RECEIPT_QTY_TEMPLATE: str = "Quantity to receive for {product_name}"
    _ADJUST_BTN: str = "Adjust Stock"
    _ADJUST_DIALOG_TITLE: str = "Adjust Stock"
    _ON_ORDER_BTN: str = "Adjust On Order"
    _ON_ORDER_DIALOG_TITLE: str = "Adjust On Order"
    _QUANTITY_LABEL: str = "Quantity"
    _DELTA_LABEL: str = "Delta"
    _REASON_LABEL: str = "Reason"

    # Scout custody (ScoutCustodySection.tsx): a compact table (one row per
    # scout) whose actions are the *Issue More* / *Return Stock* icon buttons;
    # the return flow is the "Return Stock" dialog (mutation
    # ReturnStockFromScout).
    _ISSUE_BTN: str = "Issue Stock to Scout"
    _ISSUE_DIALOG_TITLE: str = "Issue Stock to Scout"
    _SCOUT_LABEL: str = "Scout"
    # The issue dialog carries one "Quantity to issue for {product}" field per
    # catalog product (no Product select); the mutation is
    # IssueStockBatchToScout.
    _BATCH_ISSUE_QTY_TEMPLATE: str = "Quantity to issue for {product_name}"
    _ISSUE_SUBMIT_BTN: str = "Issue Stock"
    _CUSTODY_TABLE_LABEL: str = "Scout custody balances"
    _RETURN_STOCK_ROW_BTN: str = "Return Stock"
    _RETURN_DIALOG_TITLE: str = "Return Stock"
    # The return dialog's per-product field template and its submit button.
    _RETURN_FIELD_TEMPLATE: str = "{product_name} to return"
    _RETURN_BTN: str = "Return to Unit stock"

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

        The unit id is URL-encoded as-is, but the unit campaign id is reduced
        to its BARE UUID segment (``rsplit("#", 1)[-1]``) — the canonical clean
        URL shape (``/units/:unitId/campaigns/:unitCampaignId``) in which the
        bare campaign UUID is the last segment and the page re-composes the
        ``UC#<unitId>#<campaignUuid>`` composite internally.  The URL therefore
        never carries the internal ``UC#`` prefix or its ``UC%23`` encoding.

        Args:
            unit_id: Raw unit identifier string.
            unit_campaign_id: Raw unit campaign identifier string — a bare UUID
                or a ``UC#`` composite; the bare UUID segment is used either way.
        """
        enc_unit = urllib.parse.quote(unit_id, safe="")
        bare_campaign = unit_campaign_id.rsplit("#", 1)[-1]
        enc_campaign = urllib.parse.quote(bare_campaign, safe="")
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
        url_unit_id, raw_campaign_id = match.group(1), match.group(2)
        if raw_campaign_id.startswith("UC#"):
            return raw_campaign_id
        return f"UC#{url_unit_id}#{raw_campaign_id}"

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
            label: One of the :attr:`TAB_*` constants.
        """
        tab = self.page.get_by_role("tab", name=label, exact=True)
        expect(tab).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true", timeout=_ROW_TIMEOUT_MS)
        self.wait_for_loading()

    def _ensure_tab(self, label: str) -> None:
        """Land on *label*'s tab, clicking only when it is not already selected.

        Every section reader pins its own tab first: the redesign moved the
        scout custody table onto a dedicated :attr:`TAB_CUSTODY` tab and made
        the active tab URL-persistent, so a helper reading a positions metric
        or a custody row can no longer assume the caller navigated there.

        The MUI ``aria-selected`` attribute is the oracle rather than the URL
        parameter (the parameter can lag a click), and skipping the click when
        the tab is already active keeps repeated metric reads off the
        re-render path.

        Args:
            label: One of the :attr:`TAB_*` constants.
        """
        tab = self.page.get_by_role("tab", name=label, exact=True).first
        if tab.is_visible() and tab.get_attribute("aria-selected") == "true":
            return
        self.switch_to_tab(label)

    def current_tab_param(self) -> str:
        """Return the active tab's clean PATH segment on the current URL.

        The detail page persists the active section as a path segment
        (``/units/:unitId/campaigns/:unitCampaignId/:tab`` — zero query strings),
        so this returns the segment after the campaign id; an absent segment
        means the default tab.  The clean-URL contract guarantees zero query
        strings on this route, so that is asserted too — a ``?tab=`` leak would
        be a regression to the retired query persistence.

        Returns:
            The active tab's path segment (e.g. ``"show-sells"``), or ``""``
            when the URL carries no tab segment.
        """
        parsed = urllib.parse.urlparse(self.page.url)
        assert not parsed.query, f"Campaign detail URL must carry zero query strings; got: {self.page.url}"
        segments = parsed.path.split("/")
        # /units/<unitId>/campaigns/<unitCampaignId>[/<tab>] — the tab is the
        # segment after the campaign id (index 5); absent on the default tab.
        if len(segments) >= 6 and segments[3] == "campaigns":
            return segments[5]
        return ""

    def ensure_all_columns(self) -> None:
        """Expand the positions table to all twelve metric columns.

        The Stock tab defaults to a six-column compact view, while the
        ``_COL_*`` indices address the EXPANDED twelve-metric layout — reading
        one against the compact table would silently read the wrong cell (or
        time out past the last column).  Every positions-metric reader calls
        this first, so ``td`` indices 1..12 are valid the moment it reads.

        Checking the switch is idempotent: an already-expanded table returns
        immediately once the first full-view-only header is visible.
        """
        # The Stock tab must be active FIRST: the toggle lives in the positions
        # section's own header, and switching back onto Stock remounts that
        # section with its compact default, so expanding before pinning the tab
        # would expand a table that is not on screen.
        self._ensure_tab(self.TAB_STOCK)
        header = self.page.get_by_role("columnheader", name=self._FULL_VIEW_MARKER_COLUMN, exact=True).first
        if header.is_visible():
            return
        switch = self.page.get_by_label(self._ALL_COLUMNS_LABEL, exact=True).first
        if not switch.is_visible():
            # No toggle rendered (an empty ledger has no table to expand);
            # the caller's row read fails loudly instead of hanging here.
            return
        if not switch.is_checked():
            # MUI's Switch hides its real <input>, so the clickable surface is
            # the wrapping FormControlLabel's text; activating that label
            # toggles the input natively.
            self.page.get_by_text(self._ALL_COLUMNS_LABEL, exact=True).first.click()
        expect(header).to_be_visible(timeout=_ROW_TIMEOUT_MS)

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
    # Positions table (Stock tab)
    # ------------------------------------------------------------------

    def position_row(self, product_name: str) -> Locator:
        """Return the positions-table row whose product cell is *product_name*.

        The positions table is the only table rendered on the Stock tab (the
        custody table is on its own tab), so filtering body rows by the exact
        product name is unambiguous.  The row is looked up after pinning
        :attr:`TAB_STOCK`, because the ledger writes and the custody helpers
        move between the two tabs.

        Args:
            product_name: Exact product name (case-sensitive).
        """
        self._ensure_tab(self.TAB_STOCK)
        return self.page.locator("tbody tr").filter(has=self.page.get_by_text(product_name, exact=True)).first

    def has_position(self, product_name: str) -> bool:
        """Return ``True`` when a position row for *product_name* is visible.

        Args:
            product_name: Exact product name (case-sensitive).
        """
        return self.position_row(product_name).is_visible()

    def has_empty_positions(self) -> bool:
        """Return ``True`` when the positions section renders its empty state."""
        self._ensure_tab(self.TAB_STOCK)
        empty = self.page.get_by_text(self._EMPTY_POSITIONS)
        return empty.first.is_visible()

    def position_metric(self, product_name: str, column: int) -> int:
        """Return the integer metric *column*'s cell on *product_name*'s row.

        The table is expanded first: *column* is a ``_COL_*`` index into the
        twelve-metric layout, which the compact default view does not render.
        :meth:`ensure_all_columns` pins :attr:`TAB_STOCK` as part of expanding.

        Args:
            product_name: Exact product name (case-sensitive).
            column: One of the ``_COL_*`` constants (e.g.
                :attr:`_COL_KERNEL_PHYSICAL`).

        Returns:
            The cell's integer value.
        """
        self.ensure_all_columns()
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
        self.ensure_all_columns()
        return self.position_row(product_name).locator("td").nth(column).inner_text().strip()

    def _assert_position_metric(self, product_name: str, column: int, expected: int) -> None:
        """Assert *product_name*'s *column* cell reads *expected* after a write.

        The refetch can re-render the section, and a custody write leaves the
        page on :attr:`TAB_CUSTODY`, so the tab is pinned and the expansion
        re-asserted (idempotently) before the cell is read.

        Args:
            product_name: Exact product name (case-sensitive).
            column: One of the ``_COL_*`` constants.
            expected: The value the cell must carry.
        """
        self.ensure_all_columns()
        expect(self.position_row(product_name).locator("td").nth(column)).to_have_text(
            str(expected), timeout=_ROW_TIMEOUT_MS
        )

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
        self.ensure_all_columns()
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
        self._assert_position_metric(product_name, self._COL_KERNEL_PHYSICAL, expected_physical)

    def receive_inventory_batch(self, items: dict[str, int], reason: str = "") -> None:
        """Record receipts for several products in one *Receive Inventory* dialog.

        The Stock tab's header button opens a dialog with one
        ``"Quantity to receive for {product}"`` field per catalog product;
        this fills one field per entry in *items* (the others stay blank),
        optionally fills the reason, and submits ONCE — the write is a single
        ``RecordInventoryReceipts`` mutation.  Expected post-write kernel
        balances are read on Stock BEFORE the dialog opens (``current + qty``
        per product; a product with no receipt yet reads 0) and each product's
        new balance is asserted back on Stock, so the page is left on
        :attr:`TAB_STOCK`.

        Args:
            items: Mapping of exact product name -> units received (each at
                least 1).
            reason: Optional free-text reason recorded with every movement.
        """
        self.ensure_all_columns()
        expected_physical = {
            product_name: self.position_metric(product_name, self._COL_KERNEL_PHYSICAL) + quantity
            for product_name, quantity in items.items()
        }
        self.get_by_role_button(self._BATCH_RECEIPT_BTN).click()
        dialog = self.wait_for_dialog(self._BATCH_RECEIPT_DIALOG_TITLE)
        for product_name, quantity in items.items():
            field = dialog.get_by_label(self._BATCH_RECEIPT_QTY_TEMPLATE.format(product_name=product_name), exact=True)
            field.fill(str(quantity))
        if reason:
            dialog.get_by_label(self._REASON_LABEL).fill(reason)
        submit = self._submit_dialog(self._BATCH_RECEIPT_DIALOG_TITLE, self._BATCH_RECEIPT_BTN)
        self._wait_write_settled(dialog, submit, "RecordInventoryReceipts")
        for product_name, expected in expected_physical.items():
            self._assert_position_metric(product_name, self._COL_KERNEL_PHYSICAL, expected)

    def adjust_stock(self, product_name: str, delta: int, reason: str) -> None:
        """Apply a signed stock adjustment through the *Adjust Stock* dialog.

        The delta is a non-zero signed whole number and the reason is REQUIRED
        (the dialog refuses a blank reason before submitting).

        Args:
            product_name: Exact product name on a visible position row.
            delta: Signed change to kernel physical stock (e.g. ``2`` or ``-1``).
            reason: Explanation recorded with the movement (must not be blank).
        """
        self.ensure_all_columns()
        row = self.position_row(product_name)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        expected_physical = self.position_metric(product_name, self._COL_KERNEL_PHYSICAL) + delta
        row.get_by_role("button", name=self._ADJUST_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._ADJUST_DIALOG_TITLE)
        dialog.get_by_label(self._DELTA_LABEL).fill(f"{delta:+d}")
        dialog.get_by_label(self._REASON_LABEL).fill(reason)
        submit = self._submit_dialog(self._ADJUST_DIALOG_TITLE, self._ADJUST_DIALOG_TITLE)
        self._wait_write_settled(dialog, submit, "AdjustInventory")
        self._assert_position_metric(product_name, self._COL_KERNEL_PHYSICAL, expected_physical)

    def adjust_on_order(self, product_name: str, delta: int, reason: str = "") -> None:
        """Adjust the council on-order quantity through the *Adjust On Order* dialog.

        The delta is a non-zero signed whole number; the reason is optional.

        Args:
            product_name: Exact product name on a visible position row.
            delta: Signed change to the council on-order quantity.
            reason: Optional free-text reason recorded with the movement.
        """
        self.ensure_all_columns()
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
        self._assert_position_metric(product_name, self._COL_COUNCIL_ON_ORDER, expected_on_order)

    # ------------------------------------------------------------------
    # Scout custody: issue / return-to-unit-stock (Scout Custody tab)
    # ------------------------------------------------------------------

    def custody_card(self, seller_name: str) -> Locator:
        """Return *seller_name*'s custody-table row locator.

        The Scout Custody tab renders one row per scout holding stock in
        ``table[aria-label="Scout custody balances"]``: cell 0 the seller's
        display name, cell 1 the *Total Held* integer, cell 2 the
        ``"{productName}: {qty}"`` chips, and cell 3 the *Issue More* /
        *Return Stock* icon actions.  The method name is kept so every
        existing caller keeps working; it now resolves the row, not a card
        stack.

        The table lives on :attr:`TAB_CUSTODY`, which this pins first: the
        ledger writes and the positions readers move between the two tabs.

        Args:
            seller_name: Seller profile name shown on the row.
        """
        self._ensure_tab(self.TAB_CUSTODY)
        rows = self.page.locator(f'table[aria-label="{self._CUSTODY_TABLE_LABEL}"] tbody tr')
        return rows.filter(has_text=seller_name).first

    def has_custody_card(self, seller_name: str) -> bool:
        """Return ``True`` when *seller_name*'s custody row is visible.

        Args:
            seller_name: Seller profile name shown on the row.
        """
        return self.custody_card(seller_name).is_visible()

    def has_empty_custody(self) -> bool:
        """Return ``True`` when the custody section renders its empty state."""
        self._ensure_tab(self.TAB_CUSTODY)
        empty = self.page.get_by_text(self._EMPTY_CUSTODY)
        return empty.first.is_visible()

    def custody_total(self, seller_name: str) -> int:
        """Return the *Total Held* quantity on *seller_name*'s custody row.

        Cell index 1 of the row carries the ``totalQty`` integer.

        Args:
            seller_name: Seller profile name shown on the row.

        Returns:
            The row's total custody quantity.
        """
        cell = self.custody_card(seller_name).locator("td").nth(1)
        return int(cell.inner_text().strip())

    def custody_product_qty(self, seller_name: str, product_name: str) -> int | None:
        """Return *seller_name*'s custody quantity for *product_name*, or None.

        Cell index 2 of the row carries one ``"{productName}: {qty}"`` chip per
        product the scout holds; this regex-matches *product_name*'s chip and
        returns its quantity.

        Args:
            seller_name: Seller profile name shown on the row.
            product_name: Product name prefix of the chip.

        Returns:
            The quantity, or ``None`` when the row holds no such product.
        """
        row = self.custody_card(seller_name)
        cell = row.locator("td").nth(2)
        if not cell.is_visible():
            return None
        match = re.search(re.escape(product_name) + r":\s*(\d+)", cell.inner_text())
        return int(match.group(1)) if match else None

    def issue_stock_batch(self, seller_name: str, items: dict[str, int], reason: str = "") -> None:
        """Issue several products' stock to one scout in a single dialog.

        The *Issue Stock to Scout* dialog carries one
        ``"Quantity to issue for {product}"`` field per catalog product (there
        is no Product select); this picks *seller_name* on the ACTIVE roster,
        fills one field per entry in *items* (the others stay blank),
        optionally fills the reason, and submits ONCE — the write is a single
        ``IssueStockBatchToScout`` mutation.

        The write crosses both inventory tabs: expected post-write kernel
        balances are read on Stock BEFORE the dialog opens (``current - qty``
        per product), the dialog is driven on :attr:`TAB_CUSTODY`, and each
        product's new balance is asserted back on :attr:`TAB_STOCK` — so this
        method leaves the page on :attr:`TAB_STOCK` and a caller that then
        reads a custody row must switch to :attr:`TAB_CUSTODY` (or call a
        custody helper, which pins it).

        Args:
            seller_name: Seller profile name on the roster (option label).
            items: Mapping of exact product name -> units issued (each at
                least 1).
            reason: Optional free-text reason recorded with every movement.
        """
        self.ensure_all_columns()
        expected_physical = {
            product_name: self.position_metric(product_name, self._COL_KERNEL_PHYSICAL) - quantity
            for product_name, quantity in items.items()
        }
        self._ensure_tab(self.TAB_CUSTODY)
        self.get_by_role_button(self._ISSUE_BTN).click()
        dialog = self.wait_for_dialog(self._ISSUE_DIALOG_TITLE)
        self._pick_select_option(self._SCOUT_LABEL, seller_name)
        for product_name, quantity in items.items():
            field = dialog.get_by_label(self._BATCH_ISSUE_QTY_TEMPLATE.format(product_name=product_name), exact=True)
            field.fill(str(quantity))
        if reason:
            dialog.get_by_label(self._REASON_LABEL).fill(reason)
        submit = self._submit_dialog(self._ISSUE_DIALOG_TITLE, self._ISSUE_SUBMIT_BTN)
        self._wait_write_settled(dialog, submit, "IssueStockBatchToScout")
        for product_name, expected in expected_physical.items():
            self._assert_position_metric(product_name, self._COL_KERNEL_PHYSICAL, expected)

    def issue_stock(self, seller_name: str, product_name: str, quantity: int, reason: str = "") -> None:
        """Issue one product's stock to a scout (single-item wrapper for the batch dialog).

        Delegates to :meth:`issue_stock_batch` with ``{product_name: quantity}``
        so the original public signature keeps working for every caller while
        the dialog itself is the batch one — a per-product
        ``"Quantity to issue for {product}"`` field, no Product select.  The
        tab-crossing contract of :meth:`issue_stock_batch` applies unchanged:
        the pre-write balance is read on Stock, the dialog is driven on
        :attr:`TAB_CUSTODY`, and the post-write balance is asserted back on
        :attr:`TAB_STOCK`, so this method leaves the page on
        :attr:`TAB_STOCK`.

        Args:
            seller_name: Seller profile name on the roster (option label).
            product_name: Exact product name (its dialog quantity field's
                label suffix).
            quantity: Units issued (at least 1).
            reason: Optional free-text reason recorded with the movement.
        """
        self.issue_stock_batch(seller_name, {product_name: quantity}, reason=reason)

    def return_to_unit_stock(self, seller_name: str, product_name: str, quantity: int, reason: str = "") -> None:
        """Return stock from a scout through the row's *Return Stock* dialog.

        Clicks *seller_name*'s row *Return Stock* action, fills the dialog's
        ``"{productName} to return"`` field (and an optional reason), clicks
        *Return to Unit stock* once, and waits for the refetched snapshot.  The
        dialog validates the whole batch before submitting — an over-custody or
        malformed quantity is refused locally.

        Like :meth:`issue_stock` this crosses both tabs (pre-write balance on
        :attr:`TAB_STOCK`, the row's dialog on :attr:`TAB_CUSTODY`, the
        post-write assertion back on :attr:`TAB_STOCK`), so it leaves the page
        on :attr:`TAB_STOCK`.

        Args:
            seller_name: Seller profile name shown on the custody row.
            product_name: Product name the scout holds in custody.
            quantity: Units returned (at least 1, at most the custody balance).
            reason: Optional free-text reason recorded with the movements.
        """
        expected_physical = self.position_metric(product_name, self._COL_KERNEL_PHYSICAL) + quantity
        self._ensure_tab(self.TAB_CUSTODY)
        card = self.custody_card(seller_name)
        expect(card).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        card.get_by_role("button", name=self._RETURN_STOCK_ROW_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._RETURN_DIALOG_TITLE)
        field = dialog.get_by_label(self._RETURN_FIELD_TEMPLATE.format(product_name=product_name), exact=True)
        expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        field.fill(str(quantity))
        if reason:
            dialog.get_by_label(self._REASON_LABEL).fill(reason)
        submit = self._submit_dialog(self._RETURN_DIALOG_TITLE, self._RETURN_BTN)
        self._wait_write_settled(dialog, submit, "ReturnStockFromScout")
        self._assert_position_metric(product_name, self._COL_KERNEL_PHYSICAL, expected_physical)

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
