"""Page object for the Show & Sell sales and finalization surfaces.

Covers the sales side of the Show & Sell rebuild (smoke stories SS-SM-05b,
SS-SM-07, SS-SM-08, SS-SM-09):

* navigation to a unit campaign's *Show & Sells* and *Scout Credits* tabs
  and to one event's *Allocations*, *Slots & Signups*, *Work Confirmation*,
  *Sales Desk*, and *Finalization & Reopen* tabs;
* event creation and editing through the Create/Edit Show & Sell dialogs —
  the *Split Method* select the sales stories need beyond
  :mod:`tests.e2e.pages.show_and_sell_page`'s window inputs;
* the Sales Desk's Quick Entry panel — the Option C dual-mode sales surface
  whose *Record Sale* dialog is retired.  Neither mode is pre-selected on
  landing: two choice-card buttons (*Record Individual Sales* / *Record
  Tallied Totals*) render until one is clicked, and only the chosen mode's
  tables mount.  *Record Individual Sales* records ONE nameless Walk-up sale
  at a time through a single vertical product table (Quantity per product,
  paid by one method button or by real split legs with per-leg dollar
  amounts); *Record Tallied Totals* records Products Sold quantities plus
  Payments Collected dollar amounts saved as ONE atomic sale;
* the recorded-sales list (immutable payment-snapshot name and split-leg
  summaries, *Rev N* / *Voided* chips, totals);
* the *Printable Sheets* dialog (Sales Sheet / Payment Help Sheet tabs,
  the ``data:image`` QR image the Payment Help Sheet embeds, and the
  *Download Booth PDF* action beside *Print Sheet* that exports the
  landscape booth PDF);
* the Finalization & Reopen workspace (return reconciliation, the cash
  form, rounding-cents assignment, *Save Rounding Draft* / *Finalize Show
  & Sell*, the settlement-warnings alert, the *Reopen Show & Sell* dialog,
  and the version history);
* the unit campaign's Scout Credits summaries.

Every MUI ``Alert`` carries ``role="alert"``; dialogs are located by title
through :meth:`~tests.e2e.pages.base_page.BasePage.wait_for_dialog`.
"""

import re
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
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
    """Drives the sales-desk, finalization, and Scout Credits surfaces.

    The object spans two pages: the unit campaign detail page (its *Show &
    Sells* and *Scout Credits* tabs) and one event's schedule page (its
    *Sales Desk* and *Finalization & Reopen* tabs).  Allocation, slot, and
    work-confirmation flows live in :mod:`tests.e2e.pages.show_and_sell_page`.
    """

    # Campaign-page tabs (UnitCampaignDetailPage.tsx).
    TAB_SHOW_SELLS: str = "Show & Sells"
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
    _SPLIT_METHOD_LABELS: Mapping[str, str] = {
        "EQUAL": "Equal Split",
        "TIME_WORKED": "Split by Actual Time Worked",
    }

    # Sales desk (EventSalesSection.tsx + SalesDeskBatchPanel.tsx): the
    # Option C unified vertical panel.  The Record Sale dialog is retired —
    # every desk sale is a nameless Walk-up sale recorded through one of the
    # two modes, and buyer fields live on the Correct dialog alone.  Neither
    # mode is pre-selected on landing: the two choice-card buttons render
    # until one is clicked, and only the chosen mode's tables then mount.
    _INDIVIDUAL_MODE_BTN: str = "Record Individual Sales"
    _TALLIED_MODE_BTN: str = "Record Tallied Totals"
    _INDIVIDUAL_TABLE_LABEL: str = "Individual sale items"
    _TALLIED_PRODUCTS_TABLE_LABEL: str = "Tallied products sold"
    _TALLIED_PAYMENTS_TABLE_LABEL: str = "Tallied payments collected"
    _INDIVIDUAL_SUBMIT_BTN: str = "Save Sale"
    _TALLIED_SUBMIT_BTN: str = "Save Tallied Totals"
    # The individual table's quantity cell, keyed by product name.
    _INDIVIDUAL_QTY_TEMPLATE: str = "Qty for {product}"
    # Payment controls.  Single-payment mode offers one button per method
    # ("Cash" / "Check" / "Other" / a unit custom method's name); "Split
    # payment" (visible text "Split Payment") grows the leg editor and
    # "Single payment" (visible text "Single Payment") collapses it back.
    # Each leg pins 1-indexed accessible names, and "+ Add Payment" (aria
    # "Add payment") grows a further leg past the second.
    _SPLIT_PAYMENT_BTN: str = "Split payment"
    _SINGLE_PAYMENT_BTN: str = "Single payment"
    _ADD_PAYMENT_BTN: str = "Add payment"
    _LEG_METHOD_TEMPLATE: str = "Payment {leg} Method"
    _LEG_AMOUNT_TEMPLATE: str = "Payment {leg} Amount"
    _LEG_OTHER_TEMPLATE: str = "Payment {leg} Other Details"
    _OTHER_DETAILS_LABEL: str = "Other Payment Details"
    # The individual table's Clear action (rendered only while the draft
    # carries units) and the tallied tables' cell templates.
    _CLEAR_BTN: str = "Clear"
    _TALLIED_QTY_TEMPLATE: str = "Qty sold for {product}"
    _TALLIED_AMOUNT_TEMPLATE: str = "Amount for {method}"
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
                :attr:`TAB_SCOUT_CREDIT` or the event page's
                :attr:`TAB_ALLOCATIONS`, :attr:`TAB_SLOTS`, :attr:`TAB_WORK`,
                :attr:`TAB_SALES_DESK`, :attr:`TAB_FINALIZATION`.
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
    ) -> str:
        """Create an event and return its decoded ``showAndSellId``.

        Fills the *Create Show & Sell* dialog (location, the single *Date*
        input plus *Start*/*End* time inputs, and the optional *Split
        Method* select), submits it, then opens the new event card so the
        caller lands on the schedule page with the event id.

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

    def _select_option(self, container: Locator | Page, combobox_name: str, option_text: str) -> None:
        """Open the *combobox_name* select and click the option matching *option_text*.

        Args:
            container: Locator scope holding the combobox (a dialog, the
                page itself, or any locator that contains it).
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
    # Sales desk: Quick Entry panel (Record Individual Sales / Record
    # Tallied Totals) and recorded-sales list
    # ------------------------------------------------------------------

    def has_individual_sales_table(self) -> bool:
        """Return whether the *Record Individual Sales* table is rendered.

        The Quick Entry panel renders on the event's *Sales Desk* tab while
        the event is open for sales (ACTIVE / ENDED / REOPENED); the caller
        pins :attr:`TAB_SALES_DESK` first.  Under Option C NEITHER mode is
        pre-selected, so this is ``False`` right after the tab loads and only
        turns ``True`` once :meth:`switch_sales_entry_mode` picks *Record
        Individual Sales*.  The read never triggers a write.

        Returns:
            ``True`` when ``table[aria-label="Individual sale items"]`` is
            visible.
        """
        table = self.page.locator(f'table[aria-label="{self._INDIVIDUAL_TABLE_LABEL}"]')
        return table.first.is_visible()

    def has_tallied_sales_tables(self) -> bool:
        """Return whether BOTH *Record Tallied Totals* tables are rendered.

        The read never triggers a write; see :meth:`has_individual_sales_table`
        for when the panel renders — under Option C neither mode's tables are
        on the page until a choice card is clicked.

        Returns:
            ``True`` when ``table[aria-label="Tallied products sold"]`` AND
            ``table[aria-label="Tallied payments collected"]`` are visible.
        """
        products = self.page.locator(f'table[aria-label="{self._TALLIED_PRODUCTS_TABLE_LABEL}"]')
        payments = self.page.locator(f'table[aria-label="{self._TALLIED_PAYMENTS_TABLE_LABEL}"]')
        return products.first.is_visible() and payments.first.is_visible()

    def switch_sales_entry_mode(self, mode_label: str) -> None:
        """Pick (or re-pick) the Quick Entry panel's entry mode.

        The two choice cards carry their mode names as their exact accessible
        names (``aria-pressed`` tracks the selection), so this same click both
        selects a mode on landing and switches between modes afterwards.  The
        choice is a pure client-side re-render (no GraphQL write), so it never
        moves a number.

        Args:
            mode_label: ``"Record Individual Sales"`` or
                ``"Record Tallied Totals"``.
        """
        button = self.page.get_by_role("button", name=mode_label, exact=True).first
        expect(button).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        button.click()
        self._flush_render()

    def _capture_sale_writes(self, submit: Locator, expected_sale_count: int) -> None:
        """Click *submit* and verify the panel's GraphQL writes landed cleanly.

        A save fires *expected_sale_count* ``CreateShowAndSellSale``
        mutations — one for an individual sale, one for the single atomic
        tallied batch — then one ``ShowAndSellDataset`` refetch.  This helper
        listens for the sale mutations, clicks *submit* inside the refetch
        wait, then asserts the captured sale count and that no captured
        payload — mutation or refetch — carries GraphQL errors.

        Args:
            submit: The panel's save button.
            expected_sale_count: The ``CreateShowAndSellSale`` responses the
                save must produce.

        Raises:
            AssertionError: When the captured sale count disagrees, or any
                captured payload carries GraphQL errors.
        """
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
                submit.click()
            dataset_payload = dataset_info.value.json()
            errors = dataset_payload.get("errors") or []
            assert not errors, f"ShowAndSellDataset refetch failed: {errors}"
            assert len(sale_responses) == expected_sale_count, (
                f"expected {expected_sale_count} CreateShowAndSellSale response(s) — captured {len(sale_responses)}"
            )
            for sale_response in sale_responses:
                payload = sale_response.json()
                errors = payload.get("errors") or []
                assert not errors, f"CreateShowAndSellSale failed: {errors}"
        finally:
            self.page.remove_listener("response", on_sale_response)
        self._flush_render()

    def _assert_rejection_alert(self, message: str) -> None:
        """Assert the panel's refusal alert carrying *message* is visible.

        A refused save never fires a dataset refetch, so the caller must NOT
        await one on this path — the alert (the panel's error or its live
        validation warning) is the whole outcome.

        Args:
            message: Substring the alert must carry.
        """
        alert = self.page.get_by_role("alert").filter(has_text=message).first
        expect(alert).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    def _fill_labeled(self, label: str, value: str) -> None:
        """Fill the exact-labelled input *label* with *value* after waiting for it.

        Args:
            label: The input's exact accessible name (its pinned aria-label).
            value: The text to fill.
        """
        field = self.page.get_by_label(label, exact=True)
        expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        field.fill(value)

    def _reset_individual_draft(self) -> None:
        """Return the *Record Individual Sales* draft to a clean zero state.

        A refused save leaves the panel's draft behind — quantities, split
        legs, and Other details — so every call starts by unwinding it.  The
        *Single payment* button renders only in split mode, so clicking it
        (when present) collapses a prior split back to the single-leg layout
        both payment paths below assume.  *Clear* renders only while the
        draft carries units and zeroes the quantities; the trailing pass then
        blanks every input the product table still holds, catching stale text
        a refused save left in a cell.  A focused cell yields its ``0``
        placeholder — the raw value is empty and only a *blurred* cell renders
        ``0`` — so ``fill("")``, which focuses before it writes, reliably
        blanks the cell instead of snapping back to ``0`` (the focus-aware
        placeholder that also keeps Backspace from re-inserting a ``0``
        mid-edit).  An empty cell parses as zero
        (``parseDeskQuantity("") === 0``), so a blanked quantity or a lingering
        Other Details field is a clean reset.
        """
        single = self.page.get_by_role("button", name=self._SINGLE_PAYMENT_BTN, exact=True)
        if single.count() > 0:
            single.first.click()
            self._flush_render()
        clear = self.page.get_by_role("button", name=self._CLEAR_BTN, exact=True)
        if clear.count() > 0:
            clear.first.click()
            self._flush_render()
        table = self.page.locator(f'table[aria-label="{self._INDIVIDUAL_TABLE_LABEL}"]')
        fields = table.locator("input")
        for index in range(fields.count() - 1, -1, -1):
            fields.nth(index).fill("")

    def save_individual_sale(
        self,
        lines: Mapping[str, int],
        payment_label: str = "Cash",
        *,
        other_details: str = "",
        split_payments: Sequence[tuple[str, str, str]] | None = None,
        expect_error: str | None = None,
    ) -> None:
        """Record one Walk-up sale through the *Record Individual Sales* table.

        Picks *Record Individual Sales* unless its table is already rendered
        (under Option C neither mode is pre-selected, so the first call of a
        story clicks the choice card), resets any draft a prior refused save
        left behind (:meth:`_reset_individual_draft`), fills each
        ``Qty for {product}`` cell, then pays the sale and clicks *Save Sale*
        ONCE.  A successful save commits ONE ``CreateShowAndSellSale`` plus a
        single ``ShowAndSellDataset`` refetch — the helper captures both and
        asserts neither carries GraphQL errors — and resets the draft to zero
        quantities and Cash, so successive calls start clean.

        Payment is either a single method (``payment_label`` — ``"Cash"``,
        ``"Check"``, ``"Other"``, or a unit custom method's display name,
        with *other_details* for ``Other``) or, when *split_payments* is
        given, a real split: *Split payment* grows the leg editor, each leg's
        method / dollar amount / (``Other``) details are filled, and *Add
        payment* grows every leg past the second, so a 4+ leg spec grows each
        further leg the same way as a 3-leg spec.

        With *expect_error* the helper clicks save and asserts the panel's
        refusal alert carries the given text instead — no refetch is awaited,
        because a refused write produces none.  An all-zero *lines* mapping is
        allowed on that path: it is filled as given and proceeds to the save,
        whose refusal is the outcome under test.

        Args:
            lines: Product name -> immediate quantity for the sale; on the
                success path at least one quantity must be positive.
            payment_label: The single-payment option's label (ignored when
                *split_payments* is given).
            other_details: *Other Payment Details* text for an ``Other``
                single payment.
            split_payments: Two or more ``(method label, dollar amount text,
                Other details)`` legs; every leg carries a dollar amount such
                as ``"15.00"`` and details only on ``Other`` legs.
            expect_error: Substring the refusal alert must carry when the
                write is expected to fail.

        Raises:
            ValueError: On the success path only (``expect_error`` is None) —
                when no product quantity is positive, or when *split_payments*
                carries fewer than two legs.
            AssertionError: When a captured payload carries GraphQL errors.
        """
        if expect_error is None:
            if not any(quantity > 0 for quantity in lines.values()):
                raise ValueError("save_individual_sale needs at least one positive product quantity")
            if split_payments is not None and len(split_payments) < 2:
                raise ValueError("split_payments needs at least two legs — use payment_label for a single payment")
        if not self.has_individual_sales_table():
            self.switch_sales_entry_mode(self._INDIVIDUAL_MODE_BTN)
        table = self.page.locator(f'table[aria-label="{self._INDIVIDUAL_TABLE_LABEL}"]')
        expect(table).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        self._reset_individual_draft()
        for product, quantity in lines.items():
            self._fill_labeled(self._INDIVIDUAL_QTY_TEMPLATE.format(product=product), str(quantity))
        if split_payments is None:
            self.page.get_by_role("button", name=payment_label, exact=True).first.click()
            if payment_label == "Other":
                # The details field mounts with the method click, so _fill_labeled's
                # visibility wait is what makes this race-free.  Filling "" on the
                # blank path matters too: switching the leg's method away from Other
                # unmounts the field but keeps its text, so a later Other leg would
                # otherwise ride along with a prior sale's details.
                self._fill_labeled(self._OTHER_DETAILS_LABEL, other_details)
        else:
            self.page.get_by_role("button", name=self._SPLIT_PAYMENT_BTN, exact=True).click()
            for leg, (method_label, amount, leg_details) in enumerate(split_payments, start=1):
                if leg > 2:
                    self.page.get_by_role("button", name=self._ADD_PAYMENT_BTN, exact=True).click()
                    expect(
                        self.page.get_by_role("combobox", name=self._LEG_METHOD_TEMPLATE.format(leg=leg))
                    ).to_be_visible(timeout=_ROW_TIMEOUT_MS)
                self._select_option(self.page, self._LEG_METHOD_TEMPLATE.format(leg=leg), method_label)
                self._fill_labeled(self._LEG_AMOUNT_TEMPLATE.format(leg=leg), amount)
                if method_label == "Other":
                    self._fill_labeled(self._LEG_OTHER_TEMPLATE.format(leg=leg), leg_details)
        submit = self.page.get_by_role("button", name=self._INDIVIDUAL_SUBMIT_BTN, exact=True)
        if expect_error is not None:
            submit.click()
            self._assert_rejection_alert(expect_error)
            return
        self._capture_sale_writes(submit, 1)

    def save_tallied_totals(
        self,
        products: Mapping[str, int],
        payments: Mapping[str, str],
        *,
        other_details: str = "",
        expect_error: str | None = None,
    ) -> None:
        """Record one batch sale through the *Record Tallied Totals* tables.

        Picks *Record Tallied Totals* unless both tallied tables are already
        rendered (under Option C neither mode is pre-selected, so the first
        call of a story clicks the choice card), blanks every input in both
        tables (a prior refused save leaves quantities, dollar amounts, and
        Other details behind, and unlisted products or payments must never
        join the next batch), then fills each ``Qty sold for {product}`` cell
        and each ``Amount for {method}`` dollar cell — plus *Other Payment
        Details*, which the panel renders inline in the ``Other`` row only
        while that leg carries a positive amount — and clicks *Save Tallied
        Totals* ONCE.  The tallied save commits ONE atomic
        ``CreateShowAndSellSale`` carrying every positive product and payment
        leg, then a single ``ShowAndSellDataset`` refetch; the helper captures
        that one mutation and asserts no captured payload — sale mutation or
        refetch — carries GraphQL errors.  A successful save resets the
        tallied draft.

        With *expect_error* the helper clicks save and asserts the panel's
        refusal alert carries the given text instead — no refetch is awaited.
        Empty *products* or *payments* are allowed on that path: the cleared
        tables proceed to the save as given, whose refusal is the outcome
        under test.

        Args:
            products: Product name -> quantity sold; on the success path at
                least one quantity must be positive.
            payments: Method display label -> dollar amount text such as
                ``"60.00"``; on the success path at least one leg must be
                given.
            other_details: *Other Payment Details* text — required by the
                panel whenever the ``Other`` leg carries a positive amount; a
                blank value skips the fill.
            expect_error: Substring the refusal alert must carry when the
                batch is expected to fail.

        Raises:
            ValueError: On the success path only (``expect_error`` is None) —
                when no product quantity is positive or no payment leg is
                given.
            AssertionError: When a captured payload carries GraphQL errors.
        """
        if expect_error is None:
            if not any(quantity > 0 for quantity in products.values()) or not payments:
                raise ValueError("save_tallied_totals needs at least one positive product quantity and one payment leg")
        if not self.has_tallied_sales_tables():
            self.switch_sales_entry_mode(self._TALLIED_MODE_BTN)
        products_table = self.page.locator(f'table[aria-label="{self._TALLIED_PRODUCTS_TABLE_LABEL}"]')
        expect(products_table).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        payments_table = self.page.locator(f'table[aria-label="{self._TALLIED_PAYMENTS_TABLE_LABEL}"]')
        expect(payments_table).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        self._clear_tallied_cells(products_table, payments_table)
        for product, quantity in products.items():
            self._fill_labeled(self._TALLIED_QTY_TEMPLATE.format(product=product), str(quantity))
        for method_label, amount in payments.items():
            self._fill_labeled(self._TALLIED_AMOUNT_TEMPLATE.format(method=method_label), amount)
        if other_details:
            self._fill_labeled(self._OTHER_DETAILS_LABEL, other_details)
        submit = self.page.get_by_role("button", name=self._TALLIED_SUBMIT_BTN, exact=True)
        if expect_error is not None:
            submit.click()
            self._assert_rejection_alert(expect_error)
            return
        self._capture_sale_writes(submit, 1)

    def _clear_tallied_cells(self, products_table: Locator, payments_table: Locator) -> None:
        """Blank every input in both *Record Tallied Totals* tables.

        A refused save leaves the tallied draft behind — quantities, dollar
        amounts, and (while the ``Other`` leg still carries a positive
        amount) its *Other Payment Details* text — so the next save must
        start from a blank table or unlisted products and payments would join
        the batch.  A focused cell yields its ``0`` / ``0.00`` placeholder —
        the raw value is empty and only a *blurred* cell renders ``0.00`` — so
        ``fill("")``, which focuses before it writes, reliably blanks the cell
        instead of snapping back to the placeholder (the focus-aware
        placeholder that also keeps Backspace from re-inserting it).  Empty
        text parses as zero (``parseDeskQuantity("") === 0`` and
        ``parseDollarAmountToCents("") === 0``), so a blanked quantity or
        dollar cell is a clean reset.

        Each table's inputs are cleared backwards: the details field is the
        one conditionally rendered input and it sits after its row's amount
        cell, so a backwards pass always clears it before the amount that
        un-renders it goes blank — a forwards pass would blank the amount
        first and then time out on the detached details input.

        Args:
            products_table: The *Tallied products sold* table locator.
            payments_table: The *Tallied payments collected* table locator.
        """
        for table in (products_table, payments_table):
            fields = table.locator("input")
            for index in range(fields.count() - 1, -1, -1):
                fields.nth(index).fill("")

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
        per product (``{product} × {qty}``).

        Args:
            buyer_name: The buyer's display name on the row.
        """
        return self.sale_row(buyer_name).inner_text()

    def sale_card_with_payment(self, payment_fragment: str) -> Locator:
        """Return the recorded-sale card whose payment-summary line carries *payment_fragment*.

        Each sale's payment line (``{saleAt} · {payment summary} · {total}``)
        is unique within a story — a split sale's line reads
        ``Cash $15.00 + Check $10.00 · $25.00`` — so this pins one specific
        sale even when several nameless *Walk-up* cards render and their
        buyer headers cannot tell them apart.  The line is a direct child of
        the card root, so the returned locator covers the whole card (buyer
        header, payment line, other-details line, product lines, actions).

        Args:
            payment_fragment: Substring of the sale's payment-summary line.
        """
        line = self.page.locator("p").filter(has_text=payment_fragment).first
        expect(line).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
        return line.locator("xpath=ancestor::div[1]")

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

    # ------------------------------------------------------------------
    # Printable Sheets dialog
    # ------------------------------------------------------------------

    def open_printable_sheets(self) -> Locator:
        """Open the *Printable Sheets* dialog and return it.

        The Sales Desk header carries the page's only *Printable Sheets*
        button; ``.first`` is kept so the locator stays strict-mode-safe if a
        second one ever renders.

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
