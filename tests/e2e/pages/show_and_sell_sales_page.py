"""Page object for the Show & Sell sales, finalization, and We Owe surfaces.

Covers the sales side of the Show & Sell rebuild (smoke stories SS-SM-05b,
SS-SM-07, SS-SM-08, SS-SM-09):

* navigation to a unit campaign's *Show & Sells*, *We Owe*, and *Scout
  Credits* tabs and to one event's *Allocations*, *Slots & Signups*, *Work
  Confirmation*, *Sales Desk*, and *Finalization & Reopen* tabs;
* event creation and editing through the Create/Edit Show & Sell dialogs —
  the *Split Method* select and the *We Owe Enabled* switch the sales
  stories need beyond :mod:`tests.e2e.pages.show_and_sell_page`'s window
  inputs;
* the Sales Desk's *Record Sale* dialog (payment-method selector carrying
  the built-ins Cash/Check/Other plus the unit's custom methods, *Other
  Payment Details*, buyer fields, per-product immediate/We Owe quantities)
  and the recorded-sales list (immutable payment-snapshot name, *Rev N* /
  *Voided* chips, totals);
* the Sales Desk's batch entry panel (the *Tallied Totals* / *Spreadsheet
  Entry* mode toggle and the tallied grid's per-product-per-method quantity
  cells with *Save Tallied Sales*) — a pure client-side surface that never
  touches the *Record Sale* dialog;
* the *Printable Sheets* dialog (Sales Sheet / Payment Help Sheet tabs,
  the ``data:image`` QR image the Payment Help Sheet embeds, and the
  *Download Booth PDF* action beside *Print Sheet* that exports the
  landscape booth PDF);
* the Finalization & Reopen workspace (return reconciliation, the cash
  form, rounding-cents assignment, *Save Rounding Draft* / *Finalize Show
  & Sell*, the settlement-warnings alert, the *Reopen Show & Sell* dialog,
  and the version history);
* the unit campaign's We Owe ledger (status filter, *Reserve Stock*,
  *Fulfill We Owe* dialogs) and its Scout Credits summaries.

Every MUI ``Alert`` carries ``role="alert"``; dialogs are located by title
through :meth:`~tests.e2e.pages.base_page.BasePage.wait_for_dialog`.
"""

import re
import urllib.parse
from collections.abc import Callable, Mapping
from pathlib import Path

from playwright.sync_api import Locator, Page, Response, expect

from tests.e2e.utils.unit_time import (
    DEFAULT_UNIT_TIMEZONE,
    local_date,
    local_time,
    require_single_day,
)

from .base_page import BasePage

_ROW_TIMEOUT_MS: int = 10_000
_DIALOG_TIMEOUT_MS: int = 10_000
_SETTLE_TIMEOUT_MS: int = 15_000
_DOWNLOAD_TIMEOUT_MS: int = 30_000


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


class ShowAndSellSalesPage(BasePage):
    """Drives the sales-desk, finalization, We Owe, and Scout Credits surfaces.

    The object spans two pages: the unit campaign detail page (its *Show &
    Sells*, *We Owe*, and *Scout Credits* tabs) and one event's schedule
    page (its *Sales Desk* and *Finalization & Reopen* tabs).  Allocation,
    slot, and work-confirmation flows live in :mod:`tests.e2e.pages.show_and_sell_page`.
    """

    # Campaign-page tabs (UnitCampaignDetailPage.tsx).
    TAB_SHOW_SELLS: str = "Show & Sells"
    TAB_WE_OWE: str = "We Owe"
    TAB_SCOUT_CREDIT: str = "Scout Credits"

    # Event-page tabs (ShowAndSellDetailPage.tsx).
    TAB_ALLOCATIONS: str = "Allocations"
    TAB_SLOTS: str = "Slots & Signups"
    TAB_WORK: str = "Work Confirmation"
    TAB_SALES_DESK: str = "Sales Desk"
    TAB_FINALIZATION: str = "Finalization & Reopen"

    # Create / edit event dialogs (ShowAndSellsSection.tsx).
    _CREATE_BTN: str = "Create Show & Sell"
    _CREATE_DIALOG_TITLE: str = "Create Show & Sell"
    _EDIT_BTN: str = "Edit"
    _EDIT_DIALOG_TITLE: str = "Edit Show & Sell"
    _EDIT_SUBMIT_BTN: str = "Save Changes"
    _OPEN_EVENT_BTN: str = "Open Event"
    _LOCATION_LABEL: str = "Location Name"
    _DATE_LABEL: str = "Date"
    _START_LABEL: str = "Start"
    _END_LABEL: str = "End"
    _SPLIT_LABEL: str = "Split Method"
    _WE_OWE_SWITCH_LABEL: str = "We Owe Enabled"
    _SPLIT_METHOD_LABELS: Mapping[str, str] = {
        "EQUAL": "Equal Split",
        "TIME_WORKED": "Split by Actual Time Worked",
    }

    # Sales desk (EventSalesSection.tsx).
    _RECORD_SALE_BTN: str = "Record Sale"
    _RECORD_DIALOG_TITLE: str = "Record Sale"
    _SAVE_SALE_BTN: str = "Save Sale"
    _CANCEL_DIALOG_BTN: str = "Cancel"
    _PAYMENT_LABEL: str = "Payment Method"
    _OTHER_DETAILS_LABEL: str = "Other Payment Details"
    _BUYER_NAME_LABEL: str = "Buyer Name"
    _IMMEDIATE_QTY_TEMPLATE: str = "Immediate Qty for {product}"
    _WE_OWE_QTY_TEMPLATE: str = "We Owe Qty for {product}"
    _WE_OWE_DISABLED_ALERT: str = "We Owe is disabled for this Show & Sell"
    _PRINTABLE_SHEETS_BTN: str = "Printable Sheets"
    _PRINTABLE_DIALOG_TITLE: str = "Printable Sheets"
    _SALES_SHEET_TAB_ID: str = "printable-sales-sheet"
    _PAYMENT_HELP_TAB_ID: str = "printable-payment-help-sheet"
    _SHEET_CLOSE_BTN: str = "Close"
    _SHEET_PRINT_BTN: str = "Print Sheet"
    _DOWNLOAD_BOOTH_PDF_BTN: str = "Download Booth PDF"
    _SHEET_TOTAL_PREFIX: str = "Total:"
    _QR_ALT_TEMPLATE: str = "{name} QR code"
    _REVISION_CHIP_TEMPLATE: str = "Rev {revision}"
    # Sales desk batch panel (SalesDeskBatchPanel.tsx): the mode toggle and
    # the two inline grids; the tallied grid's cells are labelled
    # "{product} — {method}" and one save submits one CreateShowAndSellSale
    # per payment column carrying units (the *Record Sale* dialog stays the
    # per-sale buyer/payment surface).
    _TALLIED_MODE_BTN: str = "Tallied Totals"
    _SPREADSHEET_MODE_BTN: str = "Spreadsheet Entry"
    _TALLIED_TABLE_LABEL: str = "Tallied sales entry"
    _SPREADSHEET_TABLE_LABEL: str = "Spreadsheet sales entry"
    _TALLIED_CELL_TEMPLATE: str = "{product} — {method}"
    _TALLIED_SUBMIT_BTN: str = "Save Tallied Sales"

    # Finalization & Reopen (EventFinalizationSection.tsx).
    _SAVE_ROUNDING_DRAFT_BTN: str = "Save Rounding Draft"
    _FINALIZE_BTN: str = "Finalize Show & Sell"
    _REOPEN_BTN: str = "Reopen Show & Sell"
    _REOPEN_DIALOG_TITLE: str = "Reopen Show & Sell"
    _REOPEN_REASON_LABEL: str = "Reopen Reason"
    _REOPEN_SUBMIT_BTN: str = "Reopen Event"
    _ADJUSTMENT_LABEL: str = "Manual Cash Adjustment ($)"
    _ADJUSTMENT_REASON_LABEL: str = "Adjustment Reason"
    _CASH_COUNTED_LABEL: str = "Actual Cash Counted ($)"
    _EXPLANATION_LABEL: str = "Discrepancy Explanation"
    _ACTUAL_RETURN_TEMPLATE: str = "Actual Return for {product}"
    _VARIANCE_REASON_TEMPLATE: str = "Variance Reason for {product}"
    _ROUNDING_TEMPLATE: str = "Rounding Cents for {scout}"
    _WARNINGS_ALERT_TITLE: str = "Finalization warnings"
    _HISTORY_TITLE: str = "Finalization History"
    _APPROVED_AT_PREFIX: str = "Approved at"
    _VERSION_PREFIX: str = "Version "
    _CASH_SUMMARY_ANCHOR: str = "Calculated Expected Cash:"
    _ERROR_ALERT_SELECTOR: str = "[class*='MuiAlert-standardError'], [class*='MuiAlert-filledError']"

    # We Owe ledger (WeOweSection.tsx).
    _FILTER_LABEL: str = "Obligation Status"
    _RESERVE_BTN: str = "Reserve Stock"
    _RESERVE_DIALOG_TITLE: str = "Reserve Stock"
    _RESERVED_QTY_LABEL: str = "Reserved Quantity"
    _RESERVE_SUBMIT_BTN: str = "Save Reservation"
    _FULFILL_BTN: str = "Fulfill"
    _FULFILL_DIALOG_TITLE: str = "Fulfill We Owe"
    _FULFILL_QTY_LABEL: str = "Fulfill Quantity"
    _STOCK_SOURCE_LABEL: str = "Stock Source"
    _NOTE_LABEL: str = "Note"
    _FULFILL_SUBMIT_BTN: str = "Deliver Stock"
    _WE_OWE_EMPTY: str = "No we-owe obligations yet."

    # Scout Credits (ScoutCreditsSection.tsx).
    _EMPTY_CREDITS: str = "No approved Show & Sell credits yet."
    _TOTAL_CREDIT_PREFIX: str = "Total approved Show & Sell credit:"

    def __init__(self, page: Page, unit_timezone: str = DEFAULT_UNIT_TIMEZONE) -> None:
        """Store the Playwright Page instance and the unit's timezone.

        Args:
            page: Active Playwright :class:`~playwright.sync_api.Page`.
            unit_timezone: The IANA timezone the unit's Show & Sell surfaces
                render in and the create dialog's wall-clock inputs resolve
                against (every e2e unit is seeded with
                :data:`~tests.e2e.utils.unit_time.DEFAULT_UNIT_TIMEZONE`).
        """
        self.unit_timezone = unit_timezone
        super().__init__(page)

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def goto_campaign(self, unit_id: str, unit_campaign_id: str) -> None:
        """Navigate to the unit campaign detail page and wait for content to load.

        The unit campaign id is reduced to its BARE UUID segment
        (``rsplit("#", 1)[-1]``) — the canonical clean URL shape
        (``/units/:unitId/campaigns/:unitCampaignId``); the page re-composes
        the ``UC#`` composite internally, so the URL never carries the prefix
        or its ``UC%23`` encoding.  The unit id is URL-encoded as-is.

        Args:
            unit_id: Raw unit identifier string.
            unit_campaign_id: Raw unit campaign identifier string — bare UUID
                or ``UC#`` composite; the bare UUID segment is used.
        """
        enc_unit = urllib.parse.quote(unit_id, safe="")
        bare_campaign = unit_campaign_id.rsplit("#", 1)[-1]
        enc_campaign = urllib.parse.quote(bare_campaign, safe="")
        self.navigate(f"/units/{enc_unit}/campaigns/{enc_campaign}")
        self.wait_for_loading()

    def goto_event(self, unit_id: str, unit_campaign_id: str, show_and_sell_id: str) -> None:
        """Navigate to one event's schedule page and wait for content to load.

        The unit campaign id is reduced to its BARE UUID segment (the same
        clean-URL normalization as :meth:`goto_campaign`).

        Args:
            unit_id: Raw unit identifier string.
            unit_campaign_id: Raw unit campaign identifier string — bare UUID
                or ``UC#`` composite; the bare UUID segment is used.
            show_and_sell_id: The event's id (as returned by :meth:`create_event`).
        """
        enc_unit = urllib.parse.quote(unit_id, safe="")
        bare_campaign = unit_campaign_id.rsplit("#", 1)[-1]
        enc_campaign = urllib.parse.quote(bare_campaign, safe="")
        enc_event = urllib.parse.quote(show_and_sell_id, safe="")
        self.navigate(f"/units/{enc_unit}/campaigns/{enc_campaign}/show-sells/{enc_event}")
        self.wait_for_loading()

    def switch_to_tab(self, label: str) -> None:
        """Click the detail-page tab named *label* and wait for the section.

        Args:
            label: One of the campaign page's :attr:`TAB_SHOW_SELLS`,
                :attr:`TAB_WE_OWE`, :attr:`TAB_SCOUT_CREDIT` or the event
                page's :attr:`TAB_ALLOCATIONS`, :attr:`TAB_SLOTS`,
                :attr:`TAB_WORK`, :attr:`TAB_SALES_DESK`,
                :attr:`TAB_FINALIZATION`.
        """
        tab = self.page.get_by_role("tab", name=label, exact=True)
        expect(tab).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        tab.click()
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # Event creation and editing
    # ------------------------------------------------------------------

    def create_event(
        self,
        location_name: str,
        start_at: str,
        end_at: str,
        split_method: str | None = None,
        we_owe_enabled: bool = False,
    ) -> str:
        """Create an event and return its decoded ``showAndSellId``.

        Fills the *Create Show & Sell* dialog (location, the single *Date*
        input plus *Start*/*End* time inputs, the optional *Split Method*
        select, and the *We Owe Enabled* switch), submits it, then opens the
        new event card so the caller lands on the schedule page with the
        event id.

        The start/end instants are ISO UTC strings; the dialog is single-day,
        so each instant's wall-clock rendering in the UNIT's timezone (never
        the browser's) is filled in and the submitted window is exactly the
        requested instants.

        Args:
            location_name: The event's location name (required).
            start_at: ISO UTC instant for the window start.
            end_at: ISO UTC instant for the window end (must run forward).
                Both must fall on the same calendar date in the unit's
                timezone — the dialog cannot express a multi-day window.
            split_method: ``"EQUAL"`` or ``"TIME_WORKED"``; ``None`` keeps
                the dialog's default.
            we_owe_enabled: Whether to flip the *We Owe Enabled* switch on.

        Returns:
            The decoded event identifier from the schedule-page URL.

        Raises:
            ValueError: When the window crosses a calendar date in the unit's
                timezone.
        """
        require_single_day(start_at, end_at, self.unit_timezone)
        self.get_by_role_button(self._CREATE_BTN).click()
        dialog = self.wait_for_dialog(self._CREATE_DIALOG_TITLE)
        dialog.get_by_label(self._LOCATION_LABEL).fill(location_name)
        dialog.get_by_label(self._DATE_LABEL).fill(local_date(start_at, self.unit_timezone))
        dialog.get_by_label(self._START_LABEL).fill(local_time(start_at, self.unit_timezone))
        dialog.get_by_label(self._END_LABEL).fill(local_time(end_at, self.unit_timezone))
        if split_method is not None:
            self._select_option(dialog, self._SPLIT_LABEL, self._SPLIT_METHOD_LABELS[split_method])
        self._set_we_owe_switch(dialog, we_owe_enabled)
        submit = dialog.get_by_role("button", name=self._CREATE_BTN, exact=True)
        submit.click()
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.wait_for_loading()
        card = self.event_card(location_name)
        expect(card).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
        card.get_by_role("button", name=self._OPEN_EVENT_BTN, exact=True).click()
        self.wait_for_url_contains("/show-sells/")
        self.wait_for_loading()
        return self._decode_event_id(self.page.url)

    def edit_event_we_owe(self, location_name: str, enabled: bool) -> None:
        """Flip an event's *We Owe Enabled* switch through the edit dialog.

        The edit dialog carries location, address, split method, and the
        we-owe flag; only the we-owe switch is touched here.

        Args:
            location_name: The event's location name.
            enabled: The switch's target state.
        """
        card = self.event_card(location_name)
        expect(card).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        card.get_by_role("button", name=self._EDIT_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._EDIT_DIALOG_TITLE)
        self._set_we_owe_switch(dialog, enabled)
        submit = dialog.get_by_role("button", name=self._EDIT_SUBMIT_BTN, exact=True)
        with self.page.expect_response(
            _graphql_response_for("query UnitCampaignShowAndSells"), timeout=_SETTLE_TIMEOUT_MS
        ) as list_info:
            with self.page.expect_response(
                _graphql_response_for("mutation UpdateShowAndSell"), timeout=_SETTLE_TIMEOUT_MS
            ) as mutation_info:
                submit.click()
            payload = mutation_info.value.json()
            errors = payload.get("errors") or []
            assert not errors, f"UpdateShowAndSell failed: {errors}"
        payload = list_info.value.json()
        errors = payload.get("errors") or []
        assert not errors, f"UnitCampaignShowAndSells refetch failed: {errors}"
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self._flush_render()

    def event_card(self, location_name: str) -> Locator:
        """Return the event card for *location_name* on the Show & Sells tab.

        Args:
            location_name: The event's location name.
        """
        heading = self.page.locator("h6, p").filter(has_text=location_name).first
        return heading.locator("xpath=ancestor::div[1]")

    # ------------------------------------------------------------------
    # Shared dialog helpers
    # ------------------------------------------------------------------

    def _flush_render(self) -> None:
        """Wait two animation frames so React commits refetched state."""
        self.page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")

    def _select_option(self, container: Locator, combobox_name: str, option_text: str) -> None:
        """Open the *combobox_name* select and click the option matching *option_text*.

        Args:
            container: Locator scope holding the combobox (usually a dialog).
            combobox_name: Accessible name of the MUI Select combobox.
            option_text: Exact option label to click.
        """
        combobox = container.get_by_role("combobox", name=combobox_name)
        expect(combobox).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        combobox.click()
        # MUI portals the listbox outside the dialog's DOM subtree, so the
        # wait must scope to the whole page.
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=_DIALOG_TIMEOUT_MS)
        option = listbox.locator('[role="option"]', has_text=option_text).first
        expect(option).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        option.click()
        expect(listbox).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)

    def _set_we_owe_switch(self, dialog: Locator, enabled: bool) -> None:
        """Drive the dialog's *We Owe Enabled* switch to *enabled*'s state.

        The MUI switch is a checkbox input under a ``FormControlLabel``, so
        the label locates it; the click fires only when the current checked
        state differs from the target, keeping the helper idempotent in both
        directions (the create dialog starts off, the edit dialog may start
        either way).
        """
        switch = dialog.get_by_label(self._WE_OWE_SWITCH_LABEL, exact=True)
        expect(switch).to_be_visible(timeout=_DIALOG_TIMEOUT_MS)
        if switch.is_checked() != enabled:
            switch.click()

    def _decode_event_id(self, url: str) -> str:
        """Decode the ``showAndSellId`` segment of a schedule-page URL.

        The raw URL percent-encodes ``#`` in the campaign segment, so cutting
        the segment before decoding keeps the id intact.

        Args:
            url: The full browser URL string.

        Returns:
            The decoded event identifier.
        """
        segment = url.split("/show-sells/", 1)[1].split("?")[0].split("#")[0]
        return urllib.parse.unquote(segment)

    # ------------------------------------------------------------------
    # Sales desk: Record Sale dialog and recorded-sales list
    # ------------------------------------------------------------------

    def open_record_sale(self) -> Locator:
        """Open the Sales Desk's *Record Sale* dialog and return it.

        Returns:
            Locator for the visible *Record Sale* dialog.
        """
        self.get_by_role_button(self._RECORD_SALE_BTN).click()
        return self.wait_for_dialog(self._RECORD_DIALOG_TITLE)

    def select_payment_method(self, dialog: Locator, option_label: str) -> None:
        """Choose the sale's payment method in the dialog's selector.

        The selector offers the built-ins (``Cash`` / ``Check`` / ``Other``)
        plus the unit's active custom methods by display name.

        Args:
            dialog: The open *Record Sale* dialog.
            option_label: The option's label (e.g. ``"Cash"`` or ``"Venmo"``).
        """
        self._select_option(dialog, self._PAYMENT_LABEL, option_label)

    def set_line_quantities(self, dialog: Locator, product: str, immediate: int, we_owe: int = 0) -> None:
        """Fill one product line's immediate and We Owe quantity inputs.

        The *We Owe Qty* input only renders while the event has We Owe
        enabled; a positive *we_owe* against a disabled event has no field
        to fill (the UI-level block the smoke story pins).

        Args:
            dialog: The open sale dialog.
            product: Exact product name (case-sensitive).
            immediate: Immediate quantity for the line.
            we_owe: We Owe quantity for the line (0 skips the field).
        """
        field = dialog.get_by_label(self._IMMEDIATE_QTY_TEMPLATE.format(product=product))
        expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        field.fill(str(immediate))
        if we_owe > 0:
            owed_field = dialog.get_by_label(self._WE_OWE_QTY_TEMPLATE.format(product=product))
            expect(owed_field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
            owed_field.fill(str(we_owe))

    def has_we_owe_field(self, dialog: Locator, product: str) -> bool:
        """Return whether the dialog carries *product*'s *We Owe Qty* input.

        Args:
            dialog: The open sale dialog.
            product: Exact product name (case-sensitive).
        """
        return dialog.get_by_label(self._WE_OWE_QTY_TEMPLATE.format(product=product)).count() > 0

    def submit_sale(self, dialog: Locator, expect_error: str | None = None) -> None:
        """Submit the sale dialog and settle on its outcome.

        A successful write closes the dialog; a validation or mutation error
        keeps it open with a dismissible error alert.

        Args:
            dialog: The open sale dialog.
            expect_error: Substring the dialog's error alert must carry
                when the write is expected to fail.
        """
        submit = dialog.get_by_role("button", name=self._SAVE_SALE_BTN, exact=True)
        if expect_error is not None:
            submit.click()
            alert = dialog.get_by_role("alert").first
            expect(alert).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
            expect(alert).to_contain_text(expect_error, timeout=_SETTLE_TIMEOUT_MS)
            expect(dialog).to_be_visible()
        else:
            with self.page.expect_response(
                _graphql_response_for("query ShowAndSellDataset"), timeout=_SETTLE_TIMEOUT_MS
            ) as dataset_info:
                with self.page.expect_response(
                    _graphql_response_for("mutation CreateShowAndSellSale"), timeout=_SETTLE_TIMEOUT_MS
                ) as mutation_info:
                    submit.click()
                payload = mutation_info.value.json()
                errors = payload.get("errors") or []
                assert not errors, f"CreateShowAndSellSale failed: {errors}"
            payload = dataset_info.value.json()
            errors = payload.get("errors") or []
            assert not errors, f"ShowAndSellDataset refetch failed: {errors}"
            expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
            self._flush_render()

    def record_sale(
        self,
        lines: Mapping[str, tuple[int, int]],
        buyer_name: str = "",
        payment_label: str = "Cash",
        other_details: str | None = None,
        expect_error: str | None = None,
    ) -> None:
        """Record one sale through the *Record Sale* dialog.

        Opens the dialog, chooses the payment method (filling *Other Payment
        Details* when the method is ``Other``), fills the buyer name and the
        per-product line quantities, and submits.

        Args:
            lines: Mapping of product name to ``(immediate_qty, we_owe_qty)``.
            buyer_name: The buyer's name; blank renders the row as *Walk-up*.
            payment_label: Payment option label (``"Cash"``, ``"Check"``,
                ``"Other"``, or a custom method's display name).
            other_details: *Other Payment Details* text (required for
                ``Other`` submissions).
            expect_error: Substring the dialog's error alert must carry
                when the write is expected to fail.
        """
        dialog = self.open_record_sale()
        self.select_payment_method(dialog, payment_label)
        if payment_label == "Other" and other_details is not None:
            dialog.get_by_label(self._OTHER_DETAILS_LABEL).fill(other_details)
        if buyer_name:
            dialog.get_by_label(self._BUYER_NAME_LABEL).fill(buyer_name)
        for product, (immediate, we_owe) in lines.items():
            self.set_line_quantities(dialog, product, immediate, we_owe)
        self.submit_sale(dialog, expect_error=expect_error)
        if expect_error is None and buyer_name:
            expect(self.sale_row(buyer_name)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    # ------------------------------------------------------------------
    # Sales desk batch panel: Tallied Totals / Spreadsheet Entry
    # ------------------------------------------------------------------

    def has_tallied_sales_table(self) -> bool:
        """Return whether the *Tallied Totals* grid is currently rendered.

        The batch panel (mode toggle + the active grid) renders on the event's
        *Sales Desk* tab while the event is open for sales (ACTIVE / ENDED /
        REOPENED); the caller pins :attr:`TAB_SALES_DESK` first.  The panel is
        a pure client-side surface, so this read never triggers a write.

        Returns:
            ``True`` when ``table[aria-label="Tallied sales entry"]`` is
            visible.
        """
        table = self.page.locator(f'table[aria-label="{self._TALLIED_TABLE_LABEL}"]')
        return table.first.is_visible()

    def switch_sales_entry_mode(self, mode_label: str) -> None:
        """Switch the batch panel between its two entry modes.

        The toggle buttons carry their mode names exactly; the switch is a
        pure client-side re-render (no GraphQL write), so it never moves a
        number.

        Args:
            mode_label: ``"Tallied Totals"`` or ``"Spreadsheet Entry"``.
        """
        button = self.page.get_by_role("button", name=mode_label, exact=True).first
        expect(button).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        button.click()
        self._flush_render()

    def save_tallied_sales(self, entries: list[tuple[str, str, int]], other_details: str = "") -> None:
        """Record a batch sale through the *Tallied Totals* grid.

        Fills one ``"{product} — {method}"`` cell per entry and clicks *Save
        Tallied Sales* ONCE.  The panel submits one ``CreateShowAndSellSale``
        mutation per payment column carrying a positive quantity, then a
        single ``ShowAndSellDataset`` refetch; this helper captures every
        sale mutation's response while awaiting the refetch and asserts the
        captured count matches the positive-quantity columns and that no
        captured payload — sale mutation or refetch — carries GraphQL
        errors.  The *Record Sale* dialog and its per-sale buyer fields are
        untouched: the batch panel always records the *Walk-up* buyer.

        Args:
            entries: ``(product_name, method_label, quantity)`` tuples, one
                per filled grid cell; at least one entry must carry a
                positive quantity.
            other_details: *Other Payment Details* text for built-in
                ``Other`` entries — the grid renders that required field
                only while a planned sale carries the ``Other`` method; a
                blank value skips the fill.

        Raises:
            ValueError: When no entry carries a positive quantity (an empty
                batch would otherwise stall on the submit timeout).
            AssertionError: When a captured ``CreateShowAndSellSale``
                response or the ``ShowAndSellDataset`` refetch carries
                GraphQL errors, or the captured sale-response count
                disagrees with the positive-quantity columns.
        """
        expected_methods = {method_label for _product, method_label, quantity in entries if quantity > 0}
        if not expected_methods:
            raise ValueError("save_tallied_sales needs at least one entry with a positive quantity")
        table = self.page.locator(f'table[aria-label="{self._TALLIED_TABLE_LABEL}"]')
        expect(table).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        for product, method_label, quantity in entries:
            field = self.page.get_by_label(
                self._TALLIED_CELL_TEMPLATE.format(product=product, method=method_label), exact=True
            )
            expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
            field.fill(str(quantity))
        if other_details:
            self.page.get_by_label(self._OTHER_DETAILS_LABEL, exact=True).fill(other_details)
        sale_responses: list[Response] = []
        is_sale_mutation = _graphql_response_for("mutation CreateShowAndSellSale")

        def on_sale_response(response) -> None:
            if is_sale_mutation(response):
                sale_responses.append(response)

        self.page.on("response", on_sale_response)
        try:
            with self.page.expect_response(
                _graphql_response_for("query ShowAndSellDataset"), timeout=_SETTLE_TIMEOUT_MS
            ) as dataset_info:
                self.page.get_by_role("button", name=self._TALLIED_SUBMIT_BTN, exact=True).click()
            dataset_payload = dataset_info.value.json()
            errors = dataset_payload.get("errors") or []
            assert not errors, f"ShowAndSellDataset refetch failed: {errors}"
            assert len(sale_responses) == len(expected_methods), (
                f"expected {len(expected_methods)} CreateShowAndSellSale response(s) — one per positive-quantity "
                f"payment column — captured {len(sale_responses)}"
            )
            for sale_response in sale_responses:
                payload = sale_response.json()
                errors = payload.get("errors") or []
                assert not errors, f"CreateShowAndSellSale failed: {errors}"
        finally:
            self.page.remove_listener("response", on_sale_response)
        self._flush_render()

    def sale_row(self, buyer_name: str) -> Locator:
        """Return the recorded-sale row carrying *buyer_name* (*Walk-up* included).

        The buyer name sits in the card's header Stack, so the full row —
        header chips, the payment/time/total line, and the product lines —
        is the header's second ancestor div (the card root).

        Args:
            buyer_name: The buyer's display name on the row.
        """
        heading = self.page.locator("h6, p").filter(has_text=buyer_name).first
        return heading.locator("xpath=ancestor::div[2]")

    def sale_row_text(self, buyer_name: str) -> str:
        """Return the recorded-sale row's full text.

        The row carries the buyer, the *Rev N* / *Voided* chips, the
        ``{saleAt} · {snapshot payment name} · {total}`` line, and one line
        per product (``{product} × {qty}`` plus ``· {n} owed`` for We Owe).

        Args:
            buyer_name: The buyer's display name on the row.
        """
        return self.sale_row(buyer_name).inner_text()

    def has_revision_chip(self, buyer_name: str) -> bool:
        """Return whether the sale row carries a *Rev N* chip.

        The word-boundary regex pins *Rev N* to its own token so a product
        line or buyer text that merely contains ``Rev`` cannot satisfy it.

        Args:
            buyer_name: The buyer's display name on the row.
        """
        text = self.sale_row_text(buyer_name)
        return re.search(r"\bRev \d+\b", text) is not None

    def has_voided_chip(self, buyer_name: str) -> bool:
        """Return whether the sale row carries the *Voided* chip.

        Args:
            buyer_name: The buyer's display name on the row.
        """
        return "Voided" in self.sale_row_text(buyer_name)

    def we_owe_disabled_notice(self, dialog: Locator) -> str:
        """Return the sale dialog's we-owe-disabled info notice, or ``""``.

        The notice (*"We Owe is disabled for this Show & Sell"*) renders
        inside the open *Record Sale* dialog while the event's we-owe flag
        is off; nothing renders when it is on.

        Args:
            dialog: The open *Record Sale* dialog.
        """
        alert = dialog.locator("[class*='MuiAlert-standardInfo'], [class*='MuiAlert-filledInfo']").filter(
            has_text=self._WE_OWE_DISABLED_ALERT
        )
        return alert.first.inner_text() if alert.first.is_visible() else ""

    # ------------------------------------------------------------------
    # Printable Sheets dialog
    # ------------------------------------------------------------------

    def open_printable_sheets(self) -> Locator:
        """Open the *Printable Sheets* dialog and return it.

        Two *Printable Sheets* buttons render on the Sales Desk tab, so the
        locator must take ``.first`` to avoid the strict-mode violation.

        Returns:
            Locator for the visible *Printable Sheets* dialog.
        """
        self.get_by_role_button(self._PRINTABLE_SHEETS_BTN).first.click()
        return self.wait_for_dialog(self._PRINTABLE_DIALOG_TITLE)

    def switch_sheet_tab(self, test_id: str) -> None:
        """Switch the sheets dialog to the tab carrying *test_id*.

        Args:
            test_id: ``printable-sales-sheet`` or
                ``printable-payment-help-sheet``.
        """
        tab = self.page.locator(f"[data-testid='{test_id}']")
        expect(tab).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        tab.click()

    def sales_sheet_text(self) -> str:
        """Return the Sales Sheet panel's text (sale rows plus the total).

        Each countable sale renders ``{buyer} · {payment name} · {total}``
        with its product lines; the panel ends with ``Total: {amount}``.
        """
        return self.page.locator("div.MuiDialogContent-root").inner_text()

    def payment_help_qr_src(self, method_name: str) -> str:
        """Return the Payment Help Sheet QR image's ``src`` for *method_name*.

        The QR image renders only for methods carrying an upload, with alt
        text ``{method_name} QR code`` and a ``data:image`` src.

        Args:
            method_name: The payment method's display name.
        """
        image = self.page.locator(f"img[alt='{self._QR_ALT_TEMPLATE.format(name=method_name)}']")
        expect(image).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
        return image.get_attribute("src") or ""

    def download_booth_pdf_from_dialog(self, dialog: Locator) -> tuple[str, bytes]:
        """Click the sheets dialog's *Download Booth PDF* action and read the file.

        The button (beside *Print Sheet*) carries the same QR-resolution
        gate — it stays disabled while the Payment Help Sheet's data-URL QR
        images are still resolving — so the helper waits for it to enable
        before clicking.

        Args:
            dialog: The open *Printable Sheets* dialog.

        Returns:
            Tuple of the browser-suggested filename and the PDF bytes (a
            real PDF starts with ``%PDF-``).
        """
        button = dialog.get_by_role("button", name=self._DOWNLOAD_BOOTH_PDF_BTN, exact=True)
        expect(button).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        expect(button).to_be_enabled(timeout=_SETTLE_TIMEOUT_MS)
        with self.page.expect_download(timeout=_DOWNLOAD_TIMEOUT_MS) as download_info:
            button.click()
        download = download_info.value
        return download.suggested_filename, Path(download.path()).read_bytes()

    def sheet_print_enabled(self) -> bool:
        """Return whether the dialog's *Print Sheet* button is enabled.

        Print stays disabled while the Payment Help Sheet's QR data URLs
        are still resolving.
        """
        return self.page.get_by_role("button", name=self._SHEET_PRINT_BTN, exact=True).is_enabled()

    def close_printable_sheets(self) -> None:
        """Close the sheets dialog through its *Close* button."""
        dialog = self.wait_for_dialog(self._PRINTABLE_DIALOG_TITLE)
        dialog.get_by_role("button", name=self._SHEET_CLOSE_BTN, exact=True).click()
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)

    # ------------------------------------------------------------------
    # Finalization & Reopen workspace
    # ------------------------------------------------------------------

    def fill_cash_form(
        self,
        adjustment: str | None = None,
        adjustment_reason: str | None = None,
        cash_counted: str | None = None,
        explanation: str | None = None,
    ) -> None:
        """Fill the cash-reconciliation form's fields that are provided.

        The form pre-fills *Actual Cash Counted ($)* with the calculated
        expected cash and *Manual Cash Adjustment ($)* with ``0.00``; a
        non-zero adjustment requires its reason and a non-zero discrepancy
        (counted − (calculated + adjustment)) requires the explanation.

        Args:
            adjustment: Signed dollar text for the manual adjustment.
            adjustment_reason: Required when the adjustment is non-zero.
            cash_counted: Dollar text for the counted cash.
            explanation: Required when the discrepancy is non-zero.
        """
        if adjustment is not None:
            self.page.get_by_label(self._ADJUSTMENT_LABEL).fill(adjustment)
        if adjustment_reason is not None:
            self.page.get_by_label(self._ADJUSTMENT_REASON_LABEL).fill(adjustment_reason)
        if cash_counted is not None:
            self.page.get_by_label(self._CASH_COUNTED_LABEL).fill(cash_counted)
        if explanation is not None:
            self.page.get_by_label(self._EXPLANATION_LABEL).fill(explanation)

    def set_return_actual(self, product: str, quantity: int) -> None:
        """Fill a return row's *Actual Return for <product>* input.

        Args:
            product: Exact product name (case-sensitive).
            quantity: The reconciled return quantity.
        """
        field = self.page.get_by_label(self._ACTUAL_RETURN_TEMPLATE.format(product=product))
        expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        field.fill(str(quantity))

    def set_variance_reason(self, product: str, reason: str) -> None:
        """Fill a return row's *Variance Reason for <product>* input.

        Required when the actual quantity differs from the expected.

        Args:
            product: Exact product name (case-sensitive).
            reason: The variance explanation.
        """
        field = self.page.get_by_label(self._VARIANCE_REASON_TEMPLATE.format(product=product))
        expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        field.fill(reason)

    def set_rounding_cents(self, scout_label: str, cents: int) -> None:
        """Fill one scout's *Rounding Cents for <scout>* input.

        Args:
            scout_label: The scout's display name (seller name) in the split
                preview table.
            cents: Whole cents to assign to the scout.
        """
        field = self.page.get_by_label(self._ROUNDING_TEMPLATE.format(scout=scout_label))
        expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        field.fill(str(cents))

    def rounding_cents_value(self, scout_label: str) -> str:
        """Return one scout's *Rounding Cents for <scout>* input value.

        The split preview's rounding inputs carry the event's persisted
        rounding draft; reading the input back verifies the draft survived
        a page reload.

        Args:
            scout_label: The scout's display name (seller name) in the split
                preview table.
        """
        field = self.page.get_by_label(self._ROUNDING_TEMPLATE.format(scout=scout_label))
        expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        return field.input_value()

    def save_rounding_draft(self) -> None:
        """Persist the rounding-cents draft through *Save Rounding Draft*.

        The draft rides the event row, so it survives a page reload.  The
        click waits for the mutation's GraphQL response and asserts the
        payload carries no errors before settling the spinner.
        """
        with self.page.expect_response(
            _graphql_response_for("query ShowAndSellDataset"), timeout=_SETTLE_TIMEOUT_MS
        ) as dataset_info:
            with self.page.expect_response(
                _graphql_response_for("mutation UpdateShowAndSellRoundingDraft"), timeout=_SETTLE_TIMEOUT_MS
            ) as mutation_info:
                self.get_by_role_button(self._SAVE_ROUNDING_DRAFT_BTN).click()
            response = mutation_info.value
            assert response.ok, f"UpdateShowAndSellRoundingDraft HTTP failed: {response.status}"
            payload = response.json()
            errors = payload.get("errors") or []
            assert not errors, f"UpdateShowAndSellRoundingDraft failed: {errors}"
        payload = dataset_info.value.json()
        errors = payload.get("errors") or []
        assert not errors, f"ShowAndSellDataset refetch failed: {errors}"
        self._flush_render()

    def finalize(self, expected_version: int = 1) -> None:
        """Click *Finalize Show & Sell* and wait for the approved snapshot.

        The button is deliberately not disabled for unassigned cents — the
        click validates the draft first and surfaces a dismissible error
        alert when the draft is incomplete.  The mutation's GraphQL response
        is awaited and asserted error-free before the snapshot view renders,
        so a rejected finalize fails with the server's error text instead of
        timing out on the snapshot.

        Args:
            expected_version: The version number the approved snapshot
                history entry must carry (``Version {n}`` plus its
                ``APPROVED`` chip).  The default keeps the plain
                first-finalization callers working.

        Raises:
            AssertionError: When the mutation errors or the approved
                snapshot (*Version {n}* / *APPROVED*) does not render within
                the settle timeout.
        """
        with self.page.expect_response(
            _graphql_response_for("query ShowAndSellDataset"), timeout=_SETTLE_TIMEOUT_MS
        ) as dataset_info:
            with self.page.expect_response(
                _graphql_response_for("mutation FinalizeShowAndSell"), timeout=_SETTLE_TIMEOUT_MS
            ) as mutation_info:
                self.get_by_role_button(self._FINALIZE_BTN).click()
            payload = mutation_info.value.json()
            errors = payload.get("errors") or []
            assert not errors, f"FinalizeShowAndSell failed: {errors}"
        payload = dataset_info.value.json()
        errors = payload.get("errors") or []
        assert not errors, f"ShowAndSellDataset refetch failed: {errors}"
        expect(self.page.get_by_text(f"{self._VERSION_PREFIX}{expected_version}", exact=True).first).to_be_visible(
            timeout=_SETTLE_TIMEOUT_MS
        )
        expect(self.page.get_by_text("APPROVED", exact=True).first).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    def expect_finalize_blocked(self, message: str) -> None:
        """Click *Finalize Show & Sell* and assert the draft-rejection alert.

        Args:
            message: Substring of the rejection the error alert must carry
                (e.g. the unassigned-cents message).
        """
        self.get_by_role_button(self._FINALIZE_BTN).click()
        alert = self.page.locator(self._ERROR_ALERT_SELECTOR).first
        expect(alert).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
        expect(alert).to_contain_text(message, timeout=_SETTLE_TIMEOUT_MS)

    def settlement_warnings_text(self) -> str:
        """Return the settlement-warnings alert's text.

        The alert (titled *"Finalization warnings"*) renders one line per
        warning as ``{code}: {message}`` — e.g. the
        ``AUTOMATIC_ALLOCATION_REDUCTION`` plan a finalization forces on
        later events' over-committed allocations.
        """
        alert = self.page.get_by_role("alert").filter(has_text=self._WARNINGS_ALERT_TITLE).first
        return alert.inner_text()

    def cash_summary_text(self) -> str:
        """Return the first cash-summary block's text.

        The block reads the five reconciliation lines: calculated expected
        cash, manual adjustment (with its reason), adjusted expected cash,
        actual counted cash, and cash discrepancy (with its explanation).
        """
        anchor = self.page.locator("p").filter(has_text=self._CASH_SUMMARY_ANCHOR).first
        return anchor.locator("xpath=ancestor::div[1]").inner_text()

    def reopen(self, reason: str) -> None:
        """Reopen a finalized event through the *Reopen Show & Sell* dialog.

        The dialog requires a *Reopen Reason* before submitting; the event
        returns to the REOPENED status and its reconciliation workspace
        reopens for a re-finalization.

        Args:
            reason: The reopen reason (required, non-blank).
        """
        self.get_by_role_button(self._REOPEN_BTN).click()
        dialog = self.wait_for_dialog(self._REOPEN_DIALOG_TITLE)
        dialog.get_by_label(self._REOPEN_REASON_LABEL).fill(reason)
        submit = dialog.get_by_role("button", name=self._REOPEN_SUBMIT_BTN, exact=True)
        with self.page.expect_response(
            _graphql_response_for("query ShowAndSellDataset"), timeout=_SETTLE_TIMEOUT_MS
        ) as dataset_info:
            with self.page.expect_response(
                _graphql_response_for("mutation ReopenShowAndSell"), timeout=_SETTLE_TIMEOUT_MS
            ) as mutation_info:
                submit.click()
            payload = mutation_info.value.json()
            errors = payload.get("errors") or []
            assert not errors, f"ReopenShowAndSell failed: {errors}"
        payload = dataset_info.value.json()
        errors = payload.get("errors") or []
        assert not errors, f"ShowAndSellDataset refetch failed: {errors}"
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        expect(self.get_by_role_button(self._FINALIZE_BTN)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    def has_reopen_button(self) -> bool:
        """Return whether the *Reopen Show & Sell* button is visible.

        The button renders only on the FINALIZED snapshot view; a REOPENED
        event shows the reconciliation workspace instead.
        """
        return self.get_by_role_button(self._REOPEN_BTN).is_visible()

    def finalization_history_text(self) -> str:
        """Return the *Finalization History* section's text.

        Each history version renders a ``Version {n}`` header with its
        status chip (``APPROVED`` / ``SUSPENDED`` / ``SUPERSEDED``), its
        approval metadata, cash summary, return lines, and credits.
        """
        heading = self.page.get_by_text(self._HISTORY_TITLE).first
        expect(heading).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
        return heading.locator("xpath=ancestor::div[1]").inner_text()

    # ------------------------------------------------------------------
    # We Owe ledger (unit campaign page)
    # ------------------------------------------------------------------

    def set_we_owe_filter(self, status: str) -> None:
        """Set the ledger's *Obligation Status* filter.

        Args:
            status: ``"All"``, ``"Open"``, or ``"Closed"``.
        """
        with self.page.expect_response(
            _graphql_response_for("query UnitCampaignWeOweObligations"), timeout=_SETTLE_TIMEOUT_MS
        ) as list_info:
            self._select_option(self.page, self._FILTER_LABEL, status)
        payload = list_info.value.json()
        errors = payload.get("errors") or []
        assert not errors, f"UnitCampaignWeOweObligations refetch failed: {errors}"
        self._flush_render()

    def obligation_card(self, buyer_name: str) -> Locator:
        """Return the We Owe obligation card carrying *buyer_name*.

        The card carries the buyer line, the product/location snapshot, the
        Original/Fulfilled/Remaining/Covered/Uncovered chips, the total,
        the status chip, the fulfillment history, and the Reserve/Fulfill
        actions while the obligation is open.  The buyer name sits in the
        card's buyer-line Stack, so the whole card is the buyer line's
        second ancestor div.

        Args:
            buyer_name: The obligation's buyer display name.
        """
        heading = self.page.locator("h6, p").filter(has_text=buyer_name).first
        return heading.locator("xpath=ancestor::div[2]")

    def obligation_text(self, buyer_name: str) -> str:
        """Return the obligation card's full text.

        Args:
            buyer_name: The obligation's buyer display name.
        """
        return self.obligation_card(buyer_name).inner_text()

    def has_we_owe_empty(self) -> bool:
        """Return whether the ledger renders its *No we-owe obligations yet.* state."""
        return self.page.get_by_text(self._WE_OWE_EMPTY).first.is_visible()

    def reserve_stock(self, buyer_name: str, quantity: int) -> None:
        """Reserve stock against an open obligation through the *Reserve Stock* dialog.

        Args:
            buyer_name: The obligation's buyer display name.
            quantity: Whole quantity within 0..the obligation's remaining
                quantity; the covered chip rises by the delta.
        """
        card = self.obligation_card(buyer_name)
        card.get_by_role("button", name=self._RESERVE_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._RESERVE_DIALOG_TITLE)
        dialog.get_by_label(self._RESERVED_QTY_LABEL).fill(str(quantity))
        submit = dialog.get_by_role("button", name=self._RESERVE_SUBMIT_BTN, exact=True)
        with self.page.expect_response(
            _graphql_response_for("query UnitCampaignInventory"), timeout=_SETTLE_TIMEOUT_MS
        ) as inventory_info:
            with self.page.expect_response(
                _graphql_response_for("query UnitCampaignWeOweObligations"), timeout=_SETTLE_TIMEOUT_MS
            ) as obligations_info:
                with self.page.expect_response(
                    _graphql_response_for("mutation SetWeOweReservation"), timeout=_SETTLE_TIMEOUT_MS
                ) as mutation_info:
                    submit.click()
                payload = mutation_info.value.json()
                errors = payload.get("errors") or []
                assert not errors, f"SetWeOweReservation failed: {errors}"
        inventory_payload = inventory_info.value.json()
        inventory_errors = inventory_payload.get("errors") or []
        assert not inventory_errors, f"UnitCampaignInventory refetch failed: {inventory_errors}"
        obligations_payload = obligations_info.value.json()
        obligation_errors = obligations_payload.get("errors") or []
        assert not obligation_errors, f"UnitCampaignWeOweObligations refetch failed: {obligation_errors}"
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        expect(self.obligation_card(buyer_name)).to_contain_text(f"Covered: {quantity}", timeout=_SETTLE_TIMEOUT_MS)

    def fulfill_we_owe(self, buyer_name: str, quantity: int, source_label: str, note: str | None = None) -> None:
        """Fulfill an open obligation through the *Fulfill We Owe* dialog.

        The stock source select offers *Reserved Kernel Stock* and *Council
        Direct*; the optional note rides the fulfillment history line.

        Args:
            buyer_name: The obligation's buyer display name.
            quantity: Whole quantity within 1..the remaining quantity.
            source_label: ``"Reserved Kernel Stock"`` or ``"Council Direct"``.
            note: Optional fulfillment note.
        """
        before_text = self.obligation_text(buyer_name)
        m = re.search(r"Remaining:\s*(\d+)", before_text)
        expected_remaining = int(m.group(1)) - quantity if m else None
        card = self.obligation_card(buyer_name)
        card.get_by_role("button", name=self._FULFILL_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._FULFILL_DIALOG_TITLE)
        dialog.get_by_label(self._FULFILL_QTY_LABEL).fill(str(quantity))
        self._select_option(dialog, self._STOCK_SOURCE_LABEL, source_label)
        if note is not None:
            dialog.get_by_label(self._NOTE_LABEL).fill(note)
        submit = dialog.get_by_role("button", name=self._FULFILL_SUBMIT_BTN, exact=True)
        with self.page.expect_response(
            _graphql_response_for("query UnitCampaignInventory"), timeout=_SETTLE_TIMEOUT_MS
        ) as inventory_info:
            with self.page.expect_response(
                _graphql_response_for("query UnitCampaignWeOweObligations"), timeout=_SETTLE_TIMEOUT_MS
            ) as obligations_info:
                with self.page.expect_response(
                    _graphql_response_for("mutation FulfillWeOwe"), timeout=_SETTLE_TIMEOUT_MS
                ) as mutation_info:
                    submit.click()
                payload = mutation_info.value.json()
                errors = payload.get("errors") or []
                assert not errors, f"FulfillWeOwe failed: {errors}"
        inventory_payload = inventory_info.value.json()
        inventory_errors = inventory_payload.get("errors") or []
        assert not inventory_errors, f"UnitCampaignInventory refetch failed: {inventory_errors}"
        obligations_payload = obligations_info.value.json()
        obligation_errors = obligations_payload.get("errors") or []
        assert not obligation_errors, f"UnitCampaignWeOweObligations refetch failed: {obligation_errors}"
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        if expected_remaining is not None:
            expect(self.obligation_card(buyer_name)).to_contain_text(
                f"Remaining: {expected_remaining}", timeout=_SETTLE_TIMEOUT_MS
            )

    # ------------------------------------------------------------------
    # Scout Credits (unit campaign page)
    # ------------------------------------------------------------------

    def credit_card(self, seller_name: str) -> Locator:
        """Return the scout's Scout Credits card.

        The card carries the seller name, the approved-amount chip, the
        credit-event-count chip, and one ``{event id} · {minutes} min ·
        {amount}`` line per approved finalization entry.  The seller name
        sits in the card's header Stack, so the whole card (entries
        included) is the header's second ancestor div.

        Args:
            seller_name: The scout's seller display name.
        """
        heading = self.page.locator("h6, p").filter(has_text=seller_name).first
        return heading.locator("xpath=ancestor::div[2]")

    def credit_card_text(self, seller_name: str) -> str:
        """Return the scout's Scout Credits card text.

        Args:
            seller_name: The scout's seller display name.
        """
        return self.credit_card(seller_name).inner_text()

    def credit_card_text_or_none(self, seller_name: str) -> str | None:
        """Return the scout's Scout Credits card text, or ``None`` when absent.

        A suspended finalization's scouts can vanish from the approved
        summaries or render at $0.00; callers accept either shape, so this
        read must not wait for a card that may not exist (``count`` never
        auto-waits).

        Args:
            seller_name: The scout's seller display name.
        """
        card = self.credit_card(seller_name)
        return card.inner_text() if card.count() > 0 else None

    def credits_total_text(self) -> str:
        """Return the section's total-approved-credit line.

        The line reads ``Total approved Show & Sell credit: {amount}``.
        """
        return self.page.get_by_text(self._TOTAL_CREDIT_PREFIX).first.inner_text()

    def has_empty_credits(self) -> bool:
        """Return whether the section renders its *No approved Show & Sell credits yet.* state."""
        return self.page.get_by_text(self._EMPTY_CREDITS).first.is_visible()
