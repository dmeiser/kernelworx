"""Page object — Show & Sell scheduling surfaces (Show & Sell slices 3B/3C).

Covers the three surfaces the Show & Sell smoke suite drives, mirroring the
multi-surface pattern of :mod:`tests.e2e.pages.units_page`:

* The unit campaign's *Show & Sells* tab (``ShowAndSellsSection.tsx``) — one
  card per scheduled event, with the *Create Show & Sell*, *Edit*, and
  *Cancel Event* dialogs.
* The event schedule page
  ``/units/:unitId/campaigns/:unitCampaignId/show-sells/:showAndSellId``
  (``ShowAndSellDetailPage.tsx``) — the *Allocations*, *Slots & Signups*, and
  *Work Confirmation* tabs.
* The parent Show & Sells hub ``/show-sells`` and its detail view
  ``/show-sells/:showAndSellId`` (``ScoutOpportunitiesPage.tsx``) — compact
  event summary cards (an available-slots summary chip plus per-kid signup
  chips) that drill into a detail view rendering every slot with per-kid
  sign-up, cancellation, the ``.ics`` calendar download, and the landscape
  booth PDF (the detail view's *Download Booth PDF* action plus the
  ``/show-sells/:showAndSellId/booth-sheet`` deep-link card the calendar
  invite lands on).

Selector notes:

* Event cards, slot cards, signup rows, and work rows are MUI ``Stack``
  sections whose header is a ``Typography`` with ``variant="subtitle1"`` or
  ``"subtitle2"`` — MUI renders both as ``<h6>`` — so the locators accept
  ``h6`` or ``p`` for variant-mapping robustness (the same pattern as
  :mod:`tests.e2e.pages.unit_campaign_page`).  The ancestor depth differs per
  component: the campaign-tab event card's header is a direct child of the
  card Stack (``ancestor::div[1]``), while the event page's slot cards nest
  their header one Stack deeper (``ancestor::div[2]``).  The Show & Sells
  detail view's slot cards are MUI ``Card`` components, located by the nearest
  ``MuiCard-root`` ancestor above the slot's window text.
* Opportunity cards are MUI ``Card`` components (``div.MuiCard-root``),
  targeted by location-name filtering.
* The single-day model: the create and edit dialogs' *Date* + *Start*/*End*
  time inputs and the slot dialogs' time-only *Start*/*End* inputs are filled
  with wall-clock strings in the UNIT's timezone (``tests.e2e.utils.unit_time``
  converts the ISO instants under test), so the submitted windows are exactly
  the requested instants regardless of the browser's timezone.  A slot's
  readable identity on its card and on the Show & Sells detail view is its
  window text (:meth:`ShowAndSellPage.slot_window_text`), never a label — the
  dialogs collect none.
* Every MUI ``Alert`` carries ``role="alert"`` and its severity classes carry
  the severity (``MuiAlert-standardWarning``); the over-assignment warning
  panel pairs each warning with an accessible *Over-assignment help* toggle
  (``aria-expanded`` / ``aria-controls="allocation-warning-help"``) that opens
  a ``role="region"`` explanation by click or keyboard activation.
"""

import re
import urllib.parse
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Locator, Page, expect

from tests.e2e.utils.unit_time import (
    DEFAULT_UNIT_TIMEZONE,
    format_window,
    local_date,
    local_time,
    require_single_day,
    require_slot_on_event_date,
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


class ShowAndSellPage(BasePage):
    """Page object for the Show & Sell scheduling surfaces.

    One class serves the campaign's *Show & Sells* tab, the event schedule
    page's three tabs, and the parent Show & Sells hub (``/show-sells``) with
    its detail view (``/show-sells/:showAndSellId``) — the surfaces share the
    event/slot/signup vocabulary but not their routes, so each navigation
    helper takes the ids its route needs.

    Usage::

        page = ShowAndSellPage(browser_page)
        page.goto_campaign(unit_id, unit_campaign_id)
        page.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
        page.create_event("Library on Main", start_iso, end_iso)
        event_id = page.open_event("Library on Main")
        page.switch_to_tab(ShowAndSellPage.TAB_SLOTS)
        page.add_slot(slot_start_iso, slot_end_iso, 2, start_iso)
    """

    # Campaign-detail tab label hosting the events list (UnitCampaignDetailPage.tsx).
    TAB_SHOW_SELLS: str = "Show & Sells"

    # Event-page tab labels (ShowAndSellDetailPage.tsx); Allocations is the
    # default tab.
    TAB_ALLOCATIONS: str = "Allocations"
    TAB_SLOTS: str = "Slots & Signups"
    TAB_WORK: str = "Work Confirmation"

    # Event dialogs (ShowAndSellsSection.tsx).  The edit dialog carries the
    # event's window as prefilled Date/Start/End inputs, so an unlocked event
    # can be rescheduled (its slots shift onto the new date).
    _CREATE_BTN: str = "Create Show & Sell"
    _CREATE_DIALOG_TITLE: str = "Create Show & Sell"
    _EDIT_BTN: str = "Edit"
    _EDIT_DIALOG_TITLE: str = "Edit Show & Sell"
    _EDIT_SUBMIT_BTN: str = "Save Changes"
    _OPEN_EVENT_BTN: str = "Open Event"
    _CANCEL_EVENT_BTN: str = "Cancel Event"
    _CANCEL_DIALOG_TITLE: str = "Cancel Show & Sell"
    _LOCATION_LABEL: str = "Location Name"
    _ADDRESS_LABEL: str = "Address"
    _DATE_LABEL: str = "Date"
    _START_LABEL: str = "Start"
    _END_LABEL: str = "End"
    _REASON_LABEL: str = "Reason"
    _STATUS_SCHEDULED: str = "Scheduled"
    _STATUS_CANCELLED: str = "Cancelled"
    _EVENTS_EMPTY: str = "No Show & Sells scheduled yet."

    # Allocations tab (EventAllocationsSection.tsx).  Column order: Product,
    # Sellable Kernel Stock, Current Allocation, Target Quantity.
    _TABLE_LABEL: str = "Show & Sell inventory allocations"
    _COL_SELLABLE: int = 1
    _COL_CURRENT: int = 2
    _TARGET_LABEL_TEMPLATE: str = "Target Quantity for {product}"
    _SAVE_ALLOCATIONS_BTN: str = "Save Allocations"
    _HELP_BTN: str = "Over-assignment help"
    _HELP_REGION_ID: str = "allocation-warning-help"
    _HELP_SEQUENTIAL_TEXT: str = "Stock is assigned in sequence"
    _HELP_CONCURRENT_TEXT: str = "blocked concurrently"
    _HELP_PRIORITY_TEXT: str = "earlier event keeps priority"
    _WARNING_ALERT_SELECTOR: str = "[class*='MuiAlert-standardWarning'], [class*='MuiAlert-filledWarning']"

    # Slots & Signups tab (EventSlotsAndSignupsSection.tsx).  The slot dialog
    # collects no label: time-only Start/End on the event's date plus Capacity.
    # Signup dialog: a Scout select.
    _ADD_SLOT_BTN: str = "Add Slot"
    _ADD_SLOT_DIALOG_TITLE: str = "Add Slot"
    _EDIT_SLOT_BTN: str = "Edit Slot"
    _EDIT_SLOT_DIALOG_TITLE: str = "Edit Slot"
    _DELETE_SLOT_BTN: str = "Delete Slot"
    _SAVE_SLOT_BTN: str = "Save Slot"
    _CAPACITY_LABEL: str = "Capacity"
    _SIGNUP_SCOUT_BTN: str = "Sign Up Scout"
    _SIGNUP_DIALOG_TITLE: str = "Sign Up Scout"
    _SCOUT_LABEL: str = "Scout"
    _SIGNUP_SUBMIT_BTN: str = "Sign Up"
    _CANCEL_SIGNUP_BTN: str = "Cancel Signup"
    _NO_SIGNUPS: str = "No signups yet."
    _SLOTS_EMPTY: str = "No slots configured yet."

    # Generate Slots dialog (EventSlotsAndSignupsSection.tsx): the bulk slot
    # creator.  Start/End arrive prefilled from the event's own wall clock, so
    # the caller only sets the Slot Length select and Capacity per Slot; the
    # opt-in shorter-final-slot toggle renders only when the window leaves a
    # remainder, and the submit button reads "Create N Slots" once the plan is
    # valid ("Create Slots" while it is not).
    _GENERATE_SLOTS_BTN: str = "Generate Slots"
    _GENERATE_SLOTS_DIALOG_TITLE: str = "Generate Slots"
    _SLOT_LENGTH_LABEL: str = "Slot Length"
    _CAPACITY_PER_SLOT_LABEL: str = "Capacity per Slot"
    _INCLUDE_REMAINDER_LABEL: str = "Include shorter final slot"
    _CREATE_SLOTS_BTN_PATTERN: str = r"Create \d+ Slots"

    # Work Confirmation tab (EventWorkSection.tsx).  Work confirmation is
    # gated: a SCHEDULED event shows the info notice and disables the inputs.
    _SAVE_WORK_BTN: str = "Save Work Confirmation"
    _WORK_MINUTES_TEMPLATE: str = "Minutes for {scout} ({slot})"
    _WORK_TOTAL_PREFIX: str = "Total Confirmed Minutes:"
    _SCHEDULED_WORK_NOTICE: str = "Work confirmation opens once the Show & Sell starts."
    _INFO_ALERT_SELECTOR: str = "[class*='MuiAlert-standardInfo'], [class*='MuiAlert-filledInfo']"

    # Show & Sells hub (ScoutOpportunitiesPage.tsx): the /show-sells list and
    # its /show-sells/:showAndSellId detail view.
    _PAGE_TITLE: str = "Show & Sells"
    _INCLUDE_PAST_LABEL: str = "Include past Show & Sells"
    _SIGNED_UP_CHIP: str = "Signed Up"
    _FULL_CHIP: str = "Full"
    _DOWNLOAD_BTN: str = "Download Calendar (.ics)"
    _DOWNLOAD_BOOTH_PDF_BTN: str = "Download Booth PDF"
    _SIGN_UP_BTN: str = "Sign Up"
    _CANCEL_SIGNUP_BTN_OPPORTUNITY: str = "Cancel Signup"
    _NO_OPPORTUNITIES: str = "No Show & Sell opportunities available right now."
    _VIEW_SLOTS_BTN: str = "View Slots"
    _BACK_TO_SELLS_BTN: str = "Back to Show & Sells"

    # Unit-admin hub actions (ScoutOpportunitiesPage.tsx): the header's
    # *Schedule Show & Sell* button (only for a unit admin with >=1 active
    # unit campaign) and the *Manage Event* card action (only on events
    # belonging to an administered unit — it navigates to the event's
    # unit-campaign schedule page).  The sidebar nav label is the drawer's
    # Show & Sells entry (AppLayout.tsx), gated on the caller's
    # myShowAndSellAccess; the dialog's *Unit Campaign* select renders only
    # when the caller administers more than one active unit campaign.
    _HUB_SCHEDULE_BTN: str = "Schedule Show & Sell"
    _HUB_MANAGE_EVENT_BTN: str = "Manage Event"
    _HUB_NAV_LABEL: str = "Show & Sells"
    _HUB_CAMPAIGN_SELECT_LABEL: str = "Unit Campaign"

    # Booth-sheet deep link (``/show-sells/:showAndSellId/booth-sheet``):
    # the highlighted landscape-PDF card the calendar invite lands on; the
    # page fires a one-shot auto-download of the PDF on load.
    _BOOTH_SHEET_BANNER_ID: str = "booth-sheet-banner"
    _BOOTH_SHEET_HEADING: str = "Booth Sales Sheet (Landscape PDF)"

    def __init__(self, page: Page, unit_timezone: str = DEFAULT_UNIT_TIMEZONE) -> None:
        """Store the Playwright Page instance and the unit's timezone.

        Args:
            page: Active Playwright :class:`~playwright.sync_api.Page`.
            unit_timezone: The IANA timezone the unit's Show & Sell surfaces
                render in and the dialogs' wall-clock inputs resolve against.
                Every e2e unit is seeded with :data:`DEFAULT_UNIT_TIMEZONE`;
                pass the zone explicitly for a unit seeded with another.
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
            show_and_sell_id: The event's id (as returned by :meth:`open_event`).
        """
        enc_unit = urllib.parse.quote(unit_id, safe="")
        bare_campaign = unit_campaign_id.rsplit("#", 1)[-1]
        enc_campaign = urllib.parse.quote(bare_campaign, safe="")
        enc_event = urllib.parse.quote(show_and_sell_id, safe="")
        self.navigate(f"/units/{enc_unit}/campaigns/{enc_campaign}/show-sells/{enc_event}")
        self.wait_for_loading()

    def goto_show_sells(self) -> None:
        """Navigate to the parent ``/show-sells`` hub and wait for content.

        The hub lists every Show & Sell the caller's profiles can see as
        compact summary cards (an available-slots chip plus per-kid signup
        chips); each card drills into ``/show-sells/:showAndSellId``.
        """
        self.navigate("/show-sells")
        self.wait_for_loading()

    def goto_opportunities(self, campaign_id: str = "") -> None:
        """Deprecated alias for :meth:`goto_show_sells`.

        The per-campaign ``/campaigns/:campaignId/opportunities`` route is
        retired; the parent ``/show-sells`` hub shows every Show & Sell the
        caller's profiles can see, so *campaign_id* no longer selects anything
        (it is accepted for call-site continuity and ignored).

        Args:
            campaign_id: Vestigial — the hub is campaign-agnostic.
        """
        del campaign_id
        self.goto_show_sells()

    def switch_to_tab(self, label: str) -> None:
        """Click the detail-page tab named *label* and wait for the section.

        Args:
            label: One of :attr:`TAB_SHOW_SELLS` (the campaign page) or the
                event page's :attr:`TAB_ALLOCATIONS`, :attr:`TAB_SLOTS`, or
                :attr:`TAB_WORK`.
        """
        tab = self.page.get_by_role("tab", name=label, exact=True)
        expect(tab).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        tab.click()
        self.wait_for_loading()

    def has_page_title(self, title: str) -> bool:
        """Return ``True`` when the page renders the *title* heading.

        Args:
            title: Page header text (e.g. :attr:`_PAGE_TITLE`).
        """
        heading = self.page.get_by_role("heading", name=title)
        return heading.first.is_visible()

    # ------------------------------------------------------------------
    # Campaign tab: event cards and dialogs
    # ------------------------------------------------------------------

    def event_card(self, location_name: str) -> Locator:
        """Return the event card for *location_name* on the Show & Sells tab.

        The card's header (the location name) is a direct child of the card
        Stack, so the Stack is the header's first ancestor div.  The header
        match is anchored to the whole location name so a longer name that
        merely starts with *location_name* cannot win it.

        Args:
            location_name: The event's location name.
        """
        heading = self.page.locator("h6, p").filter(has_text=re.compile(rf"^\s*{re.escape(location_name)}\s*$")).first
        return heading.locator("xpath=ancestor::div[1]")

    def has_events_empty(self) -> bool:
        """Return ``True`` when the events list renders its empty state."""
        return self.page.get_by_text(self._EVENTS_EMPTY).first.is_visible()

    def create_event(self, location_name: str, start_at: str, end_at: str) -> None:
        """Create an event through the *Create Show & Sell* dialog.

        The start/end instants are ISO UTC strings; the dialog is
        single-date — one *Date* input plus *Start*/*End* time inputs — so
        each instant's wall-clock rendering in the UNIT's timezone (never the
        browser's) is filled in, and the submitted window is exactly the
        requested instants.

        Args:
            location_name: The event's location name (required).
            start_at: ISO UTC instant for the window start.
            end_at: ISO UTC instant for the window end (must run forward).
                Both must fall on the same calendar date in the unit's
                timezone — the dialog cannot express a multi-day window.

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
        submit = dialog.get_by_role("button", name=self._CREATE_BTN, exact=True)
        submit.click()
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.wait_for_loading()
        expect(self.event_card(location_name)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    def open_edit_dialog(self, location_name: str) -> Locator:
        """Open the event card's *Edit Show & Sell* dialog and return it.

        The dialog carries the event's window as prefilled *Date*/*Start*/*End*
        inputs (wall clock in the unit's timezone); :meth:`reschedule_event`
        drives the full reschedule submission.

        Args:
            location_name: The event's location name.

        Returns:
            Locator for the visible *Edit Show & Sell* dialog.
        """
        card = self.event_card(location_name)
        expect(card).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        card.get_by_role("button", name=self._EDIT_BTN, exact=True).click()
        return self.wait_for_dialog(self._EDIT_DIALOG_TITLE)

    def reschedule_event(self, location_name: str, start_at: str, end_at: str, rename_to: str = "") -> None:
        """Reschedule an event through the *Edit Show & Sell* dialog.

        The edit dialog carries the event's window as prefilled *Date*/*Start*/*End*
        inputs; the new window is entered as wall-clock strings in the UNIT's
        timezone — the same single-date resolution as :meth:`create_event` — so
        the submitted window is exactly the requested instants, and the backend
        shifts every slot onto the new date preserving its wall clock.

        Args:
            location_name: The event's current location name.
            start_at: ISO UTC instant for the new window start.
            end_at: ISO UTC instant for the new window end (must run forward).
                Both must fall on the same calendar date in the unit's
                timezone.
            rename_to: Optional new location name submitted alongside the
                reschedule; blank leaves the name untouched.

        Raises:
            ValueError: When the window crosses a calendar date in the unit's
                timezone.
        """
        require_single_day(start_at, end_at, self.unit_timezone)
        card = self.event_card(location_name)
        expect(card).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        card.get_by_role("button", name=self._EDIT_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._EDIT_DIALOG_TITLE)
        if rename_to:
            dialog.get_by_label(self._LOCATION_LABEL).fill(rename_to)
        dialog.get_by_label(self._DATE_LABEL).fill(local_date(start_at, self.unit_timezone))
        dialog.get_by_label(self._START_LABEL).fill(local_time(start_at, self.unit_timezone))
        dialog.get_by_label(self._END_LABEL).fill(local_time(end_at, self.unit_timezone))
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
        self.page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        rescheduled_name = rename_to or location_name
        expect(self.event_card(rescheduled_name)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
        expect(self.event_card(rescheduled_name).locator("p").first).to_have_text(
            format_window(start_at, end_at, self.unit_timezone), timeout=_SETTLE_TIMEOUT_MS
        )

    def cancel_event(self, location_name: str, reason: str = "") -> None:
        """Cancel an event through the *Cancel Show & Sell* dialog.

        The reason is OPTIONAL: a non-empty *reason* is filled into the
        dialog's *Reason* input; a blank one (the default) submits the
        cancellation without recording any.

        Args:
            location_name: The event's location name.
            reason: The cancellation reason; blank leaves it empty (optional).
        """
        card = self.event_card(location_name)
        expect(card).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        card.get_by_role("button", name=self._CANCEL_EVENT_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._CANCEL_DIALOG_TITLE)
        if reason:
            dialog.get_by_label(self._REASON_LABEL).fill(reason)
        submit = dialog.get_by_role("button", name=self._CANCEL_EVENT_BTN, exact=True)
        with self.page.expect_response(
            _graphql_response_for("query UnitCampaignShowAndSells"), timeout=_SETTLE_TIMEOUT_MS
        ) as list_info:
            with self.page.expect_response(
                _graphql_response_for("mutation CancelShowAndSell"), timeout=_SETTLE_TIMEOUT_MS
            ) as mutation_info:
                submit.click()
            payload = mutation_info.value.json()
            errors = payload.get("errors") or []
            assert not errors, f"CancelShowAndSell failed: {errors}"
        payload = list_info.value.json()
        errors = payload.get("errors") or []
        assert not errors, f"UnitCampaignShowAndSells refetch failed: {errors}"
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        expect(self.event_card(location_name)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    def open_event(self, location_name: str) -> str:
        """Open the event card's schedule page and return the decoded event id.

        Args:
            location_name: The event's location name.

        Returns:
            The decoded ``showAndSellId`` from the schedule-page URL.
        """
        card = self.event_card(location_name)
        expect(card).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        card.get_by_role("button", name=self._OPEN_EVENT_BTN, exact=True).click()
        self.wait_for_url_contains("/show-sells/")
        self.wait_for_loading()
        return self._decode_event_id(self.page.url)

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
    # Event page: allocations tab
    # ------------------------------------------------------------------

    def allocation_table(self) -> Locator:
        """Return the event's inventory-allocations table."""
        return self.page.get_by_role("table", name=self._TABLE_LABEL)

    def allocation_row(self, product_name: str) -> Locator:
        """Return the allocations-table row whose product cell is *product_name*.

        Args:
            product_name: Exact product name (case-sensitive).
        """
        return (
            self.allocation_table()
            .locator("tbody tr")
            .filter(has=self.page.get_by_text(product_name, exact=True))
            .first
        )

    def allocation_cell_text(self, product_name: str, column: int) -> str:
        """Return the stripped text of one cell on the product's allocation row.

        Args:
            product_name: Exact product name (case-sensitive).
            column: Zero-based cell index (Product 0, Sellable 1, Current 2).

        Returns:
            The cell's text.
        """
        return self.allocation_row(product_name).locator("td").nth(column).inner_text().strip()

    def sellable_quantity(self, product_name: str) -> int:
        """Return the product's *Sellable Kernel Stock* cell as an integer.

        Args:
            product_name: Exact product name (case-sensitive).

        Returns:
            The sellable quantity.
        """
        return int(self.allocation_cell_text(product_name, self._COL_SELLABLE))

    def current_allocation(self, product_name: str) -> str:
        """Return the product's *Current Allocation* cell text.

        The cell reads ``"{remaining} remaining, {sold} sold ({STATUS})"`` for
        an allocation and ``"No allocation"`` when the event holds none.

        Args:
            product_name: Exact product name (case-sensitive).

        Returns:
            The cell's text.
        """
        return self.allocation_cell_text(product_name, self._COL_CURRENT)

    def set_target_quantity(self, product_name: str, quantity: int) -> None:
        """Fill the row's *Target Quantity for <product>* input.

        Args:
            product_name: Exact product name (case-sensitive).
            quantity: The target quantity to assign.
        """
        label = self._TARGET_LABEL_TEMPLATE.format(product=product_name)
        field = self.page.get_by_label(label, exact=True)
        expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        field.fill(str(quantity))

    def save_allocations(self) -> None:
        """Click *Save Allocations* and await the write's GraphQL response."""
        self._await_write(self.get_by_role_button(self._SAVE_ALLOCATIONS_BTN).click, "AssignShowAndSellInventory")

    def has_warning_alert(self) -> bool:
        """Return ``True`` when a warning-severity alert is visible.

        MUI Alert severity classes carry the severity (``warning`` renders
        ``MuiAlert-standardWarning`` or ``MuiAlert-filledWarning``).
        """
        alert = self.page.locator(self._WARNING_ALERT_SELECTOR).first
        return alert.is_visible()

    def warning_alert_text(self) -> str:
        """Return the visible warning alert's text, or ``""`` when none is visible.

        The over-assignment panel reads ``"Over-assignment warnings"`` plus
        one ``"{product}: sellable {n}, total assigned {n}, overage {n}"``
        line per affected product.
        """
        alert = self.page.locator(self._WARNING_ALERT_SELECTOR).first
        return alert.inner_text() if alert.is_visible() else ""

    def over_assignment_help_button(self) -> Locator:
        """Return the *Over-assignment help* toggle button.

        The button carries ``aria-expanded`` and
        ``aria-controls="allocation-warning-help"``; it activates by click or
        by keyboard (Enter while focused).
        """
        return self.page.get_by_role("button", name=self._HELP_BTN, exact=True)

    def help_region(self) -> Locator:
        """Return the toggle's controlled explanation region.

        The region (``id="allocation-warning-help"``, ``role="region"``) sits
        inside the warning alert's Collapse and is hidden while collapsed.
        """
        return self.page.locator(f"#{self._HELP_REGION_ID}")

    def open_help_by_keyboard(self) -> None:
        """Focus the help toggle and activate it with the Enter key."""
        button = self.over_assignment_help_button()
        button.focus()
        self.page.keyboard.press("Enter")

    def toggle_help_by_click(self) -> None:
        """Click the help toggle (the touch/mouse activation path)."""
        self.over_assignment_help_button().click()

    # ------------------------------------------------------------------
    # Event page: slots & signups tab
    # ------------------------------------------------------------------

    def slot_window_text(self, start_at: str, end_at: str) -> str:
        """The readable identity text a slot card renders for a window.

        The Python mirror of the frontend's ``formatWindowInTimezone``: a
        same-day window collapses its date ("Mar 1, 2026, 9:00 AM – 11:30 AM"),
        a window crossing days keeps both endpoints.  This is the text the
        slot card's header shows — the dialogs collect no label.

        Args:
            start_at: ISO UTC instant for the slot window start.
            end_at: ISO UTC instant for the slot window end.

        Returns:
            The window text to hand to :meth:`slot_card` or
            :meth:`opportunity_slot_row`.
        """
        return format_window(start_at, end_at, self.unit_timezone)

    def slot_card(self, slot_identity: str) -> Locator:
        """Return the slot card for *slot_identity* on the Slots & Signups tab.

        The slot's readable identity is its start–end window text rendered in
        the unit's timezone (see :meth:`slot_window_text`) — the dialogs
        collect no label.  Matching exact text (rather than a substring)
        prevents a full-event slot (e.g. late-night runs where
        ``single_day_active_window`` clamps the event to ``23:59``) from
        colliding with the page header's ``"{window} · {timezone}"``
        subtitle.  The slot card nests its header one Stack deeper than the
        campaign-tab event card, so the card Stack is the header's second
        ancestor div.

        Args:
            slot_identity: The slot's window text (its header text).
        """
        heading = self.page.locator("h6, p").filter(has_text=re.compile(rf"^\s*{re.escape(slot_identity)}\s*$")).first
        return heading.locator("xpath=ancestor::div[2]")

    def has_slots_empty(self) -> bool:
        """Return ``True`` when the slots list renders its empty state."""
        return self.page.get_by_text(self._SLOTS_EMPTY).first.is_visible()

    def slots_empty_state(self) -> Locator:
        """Return the slots list's empty-state text locator.

        Locator form of :meth:`has_slots_empty` for Playwright's
        ``expect(...)`` (which accepts only Page/Locator/APIResponse and
        raises ``ValueError: Unsupported type: <class 'bool'>`` for a bool):
        the empty state is then asserted with a settle timeout instead of a
        one-shot read.
        """
        return self.page.get_by_text(self._SLOTS_EMPTY).first

    def add_slot(self, start_at: str, end_at: str, capacity: int, event_start_at: str) -> None:
        """Create a slot through the *Add Slot* dialog.

        The dialog collects no label: time-only *Start*/*End* inputs (the
        unit's wall clock) that inherit the event's date, plus capacity.  The
        new card is keyed by its window identity text.

        Args:
            start_at: ISO UTC instant for the slot window start.
            end_at: ISO UTC instant for the slot window end.
            capacity: Positive whole number of participants (1-100).
            event_start_at: The owning event's ISO UTC start instant — the
                slot's stored window lands on that event date.

        Raises:
            ValueError: When the slot window does not fall entirely on the
                event's date in the unit's timezone.
        """
        require_slot_on_event_date(start_at, end_at, event_start_at, self.unit_timezone)
        self.get_by_role_button(self._ADD_SLOT_BTN).click()
        dialog = self.wait_for_dialog(self._ADD_SLOT_DIALOG_TITLE)
        dialog.get_by_label(self._START_LABEL).fill(local_time(start_at, self.unit_timezone))
        dialog.get_by_label(self._END_LABEL).fill(local_time(end_at, self.unit_timezone))
        dialog.get_by_label(self._CAPACITY_LABEL).fill(str(capacity))
        submit = dialog.get_by_role("button", name=self._SAVE_SLOT_BTN, exact=True)
        submit.click()
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.wait_for_loading()
        expect(self.slot_card(self.slot_window_text(start_at, end_at))).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    def generate_slots(self, slot_length_label: str, capacity: int, *, include_remainder: bool = False) -> None:
        """Bulk-create slots through the *Generate Slots* dialog.

        The dialog prefills *Start*/*End* from the event's own wall clock (in
        the unit's timezone), so untouched inputs generate slots tiling the
        event's FULL window in whole ``slot_length_label`` steps.  The caller
        only sets the *Slot Length* select and *Capacity per Slot*; the opt-in
        *Include shorter final slot* toggle (rendered only when the window
        leaves a remainder) appends a trailing partial slot.  Every planned
        slot is created in ONE ``CreateShowAndSellSlots`` mutation under the
        event's expected version, then the dataset refetches.

        Args:
            slot_length_label: The *Slot Length* option label to pick (e.g.
                ``"2 hours"`` — one of the dialog's ``MenuItem`` labels).
            capacity: Per-slot capacity (1-100), filled into *Capacity per Slot*.
            include_remainder: When ``True``, opt in to the shorter final slot
                (only meaningful when the window leaves a remainder; the toggle
                is clicked only when it renders).
        """
        self.get_by_role_button(self._GENERATE_SLOTS_BTN).click()
        dialog = self.wait_for_dialog(self._GENERATE_SLOTS_DIALOG_TITLE)
        self._pick_select_option(self._SLOT_LENGTH_LABEL, slot_length_label)
        dialog.get_by_label(self._CAPACITY_PER_SLOT_LABEL).fill(str(capacity))
        if include_remainder:
            toggle = dialog.get_by_text(self._INCLUDE_REMAINDER_LABEL).first
            expect(toggle).to_be_visible(timeout=_ROW_TIMEOUT_MS)
            toggle.click()
        # The submit button carries the planned count ("Create N Slots") only
        # while the live preview validates the plan, so asserting it enabled
        # also proves the plan is valid before the write fires.
        submit = dialog.get_by_role("button", name=re.compile(self._CREATE_SLOTS_BTN_PATTERN))
        expect(submit).to_be_enabled(timeout=_ROW_TIMEOUT_MS)
        self._await_write(submit.click, "CreateShowAndSellSlots")
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.wait_for_loading()

    def edit_slot(self, slot_identity: str, start_at: str, end_at: str, capacity: int, event_start_at: str) -> None:
        """Edit a slot through the *Edit Slot* dialog (fields arrive prefilled).

        The dialog's input type decides the fill format: a new slot has
        time-only *Start*/*End* inputs that inherit the event's date (the new
        window must fall on it — the same check as :meth:`add_slot`), while a
        legacy slot whose stored window does not fall on the event's date
        keeps full ``datetime-local`` inputs, which take the whole wall-clock
        date+time value.  The updated card is keyed by its NEW window identity
        text.

        Args:
            slot_identity: The slot's window text identifying the card.
            start_at: ISO UTC instant for the new slot window start.
            end_at: ISO UTC instant for the new slot window end.
            capacity: Positive whole number of participants (1-100).
            event_start_at: The owning event's ISO UTC start instant.

        Raises:
            ValueError: When the time-only dialog's new window does not fall
                entirely on the event's date.
        """
        card = self.slot_card(slot_identity)
        expect(card).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        card.get_by_role("button", name=self._EDIT_SLOT_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._EDIT_SLOT_DIALOG_TITLE)
        start_field = dialog.get_by_label(self._START_LABEL)
        if start_field.get_attribute("type") == "datetime-local":
            start_value = f"{local_date(start_at, self.unit_timezone)}T{local_time(start_at, self.unit_timezone)}"
            end_value = f"{local_date(end_at, self.unit_timezone)}T{local_time(end_at, self.unit_timezone)}"
        else:
            require_slot_on_event_date(start_at, end_at, event_start_at, self.unit_timezone)
            start_value = local_time(start_at, self.unit_timezone)
            end_value = local_time(end_at, self.unit_timezone)
        start_field.fill(start_value)
        dialog.get_by_label(self._END_LABEL).fill(end_value)
        dialog.get_by_label(self._CAPACITY_LABEL).fill(str(capacity))
        submit = dialog.get_by_role("button", name=self._SAVE_SLOT_BTN, exact=True)
        submit.click()
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.wait_for_loading()
        expect(self.slot_card(self.slot_window_text(start_at, end_at))).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    def delete_slot(self, slot_identity: str) -> None:
        """Delete a slot (no confirmation dialog) and wait for the refetch.

        The button is disabled while the slot carries active signups.

        Args:
            slot_identity: The slot's window text (see :meth:`slot_window_text`).
        """
        card = self.slot_card(slot_identity)
        button = card.get_by_role("button", name=self._DELETE_SLOT_BTN, exact=True)
        expect(button).to_be_enabled(timeout=_ROW_TIMEOUT_MS)
        button.click()
        self.wait_for_loading()

    def signup_scout(self, slot_identity: str, seller_name: str) -> None:
        """Sign up a roster scout for a slot through the *Sign Up Scout* dialog.

        Args:
            slot_identity: The slot's window text (see :meth:`slot_window_text`).
            seller_name: The roster scout's seller name (select option label).
        """
        card = self.slot_card(slot_identity)
        expect(card).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        card.get_by_role("button", name=self._SIGNUP_SCOUT_BTN, exact=True).click()
        dialog = self.wait_for_dialog(self._SIGNUP_DIALOG_TITLE)
        self._pick_select_option(self._SCOUT_LABEL, seller_name)
        submit = dialog.get_by_role("button", name=self._SIGNUP_SUBMIT_BTN, exact=True)
        submit.click()
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.wait_for_loading()

    def cancel_signup(self, slot_identity: str, seller_name: str) -> None:
        """Cancel *seller_name*'s signup on a slot card.

        Args:
            slot_identity: The slot's window text (see :meth:`slot_window_text`).
            seller_name: The signed-up scout's seller name.
        """
        card = self.slot_card(slot_identity)
        row = card.locator("p").filter(has_text=seller_name).first.locator("xpath=ancestor::div[1]")
        button = row.get_by_role("button", name=self._CANCEL_SIGNUP_BTN, exact=True)
        expect(button).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        button.click()
        self.wait_for_loading()

    def has_no_signups(self, slot_identity: str) -> bool:
        """Return ``True`` when the slot card renders its empty signup state.

        Args:
            slot_identity: The slot's window text (see :meth:`slot_window_text`).
        """
        return self.slot_card(slot_identity).get_by_text(self._NO_SIGNUPS).first.is_visible()

    # ------------------------------------------------------------------
    # Event page: work confirmation tab (exercised by the live suite; the
    # smoke suite only pins the SCHEDULED gate)
    # ------------------------------------------------------------------

    def work_row(self, scout_name: str) -> Locator:
        """Return the work-confirmation row for *scout_name*.

        Args:
            scout_name: The scout's display name on the row.
        """
        heading = self.page.locator("h6, p").filter(has_text=scout_name).first
        return heading.locator("xpath=ancestor::div[1]")

    def confirm_work(self, scout_name: str, slot_label: str, minutes: int) -> None:
        """Fill a scout's minutes field and save the work confirmation.

        Args:
            scout_name: The scout's display name on the work row.
            slot_label: The signup's slot label (the field's label carries it).
            minutes: Whole minutes within 0..the slot's duration.
        """
        label = self._WORK_MINUTES_TEMPLATE.format(scout=scout_name, slot=slot_label)
        field = self.page.get_by_label(label)
        expect(field).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        field.fill(str(minutes))
        self._await_write(self.get_by_role_button(self._SAVE_WORK_BTN).click, "ConfirmShowAndSellWork")
        expect(self.get_by_role_button(self._SAVE_WORK_BTN)).to_be_enabled(timeout=_SETTLE_TIMEOUT_MS)

    def work_total_minutes(self) -> int:
        """Return the section's *Total Confirmed Minutes* reading.

        Returns:
            The total confirmed minutes across the visible work rows.
        """
        text = self.page.get_by_text(self._WORK_TOTAL_PREFIX).first.inner_text()
        match = re.search(r"(\d+)\s*$", text)
        assert match, f"Work total text {text!r} does not carry a number"
        return int(match.group(1))

    def scheduled_work_notice(self) -> str:
        """Return the SCHEDULED info-alert text, or ``""`` when none is visible.

        A scheduled event shows *"Work confirmation opens once the Show & Sell
        starts."* and disables the minutes inputs.
        """
        alert = self.page.locator(self._INFO_ALERT_SELECTOR).first
        return alert.inner_text() if alert.is_visible() else ""

    # ------------------------------------------------------------------
    # Show & Sells hub (parent side): /show-sells list + detail view
    # ------------------------------------------------------------------

    def opportunity_card(self, location_name: str) -> Locator:
        """Return the hub's summary card for *location_name* (the list view).

        The card is the compact ``EventSummaryCard``: the location header, the
        effective-status chip, the available-slots summary chip ("N slots open"
        / "Full" / "No slots yet"), the unit + window lines, the per-kid signup
        chips ("Scout: N slots"), and the *View Slots* action.

        Args:
            location_name: The event's location name (the card's header).
        """
        return self.page.locator("div.MuiCard-root").filter(has_text=location_name).first

    def has_no_opportunities(self) -> bool:
        """Return ``True`` when the hub renders its empty state."""
        return self.page.get_by_text(self._NO_OPPORTUNITIES).first.is_visible()

    def open_opportunity(self, location_name: str) -> str:
        """Drill into *location_name*'s detail view and return its event id.

        Clicks the summary card's *View Slots* action (the card body is also
        clickable); the route becomes ``/show-sells/:showAndSellId`` and the
        detail view renders every slot with its per-kid signup rows.

        Args:
            location_name: The event's location name (the summary card's header).

        Returns:
            The decoded ``showAndSellId`` from the detail-page URL.
        """
        card = self.opportunity_card(location_name)
        expect(card).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        card.get_by_role("button", name=self._VIEW_SLOTS_BTN, exact=True).first.click()
        self.wait_for_url_contains("/show-sells/")
        self.wait_for_loading()
        return self._decode_event_id(self.page.url)

    def back_to_show_sells(self) -> None:
        """Return to the ``/show-sells`` hub from a detail view.

        Clicks the detail header's *Back to Show & Sells* action; the hub's
        summary cards re-render (refetched) with their available-slots and
        per-kid signup chips.
        """
        back = self.page.get_by_role("button", name=self._BACK_TO_SELLS_BTN, exact=True).first
        expect(back).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        back.click()
        self.wait_for_loading()

    def opportunity_slot_row(self, location_name: str, slot_identity: str) -> Locator:
        """Return the detail view's slot card for *slot_identity*.

        On ``/show-sells/:showAndSellId`` every slot is a ``Card`` whose header
        row (``SlotTimeRow``) carries the window text, the ``{active} /
        {capacity}`` chip, and a ``Full`` chip when saturated; below it sits one
        row per eligible kid (``Signed Up`` + *Download Calendar (.ics)* +
        *Cancel Signup*, or the *Sign Up* button).  The slot's readable identity
        is its window text (the dialogs collect no label), matched exactly so it
        cannot collide with the page header's event-window subtitle.  The card
        is the nearest ``MuiCard-root`` ancestor above the matched window text.
        ``location_name`` is retained for call-site continuity — the detail view
        already scopes to one event.

        Args:
            location_name: The event's location name (detail view header).
            slot_identity: The slot's window text (see
                :meth:`ShowAndSellPage.slot_window_text`).
        """
        heading = self.page.locator("h6, p").filter(has_text=re.compile(rf"^\s*{re.escape(slot_identity)}\s*$")).first
        return heading.locator("xpath=ancestor::div[contains(@class,'MuiCard-root')][1]")

    def sign_up_slot(self, location_name: str, slot_identity: str) -> None:
        """Sign the caller's scout up for a slot from the detail view.

        Clicks the slot card's *Sign Up* button (the row of the eligible kid who
        has not signed up yet) and waits for the refetch.

        Args:
            location_name: The event's location name.
            slot_identity: The slot's window text.
        """
        card = self.opportunity_slot_row(location_name, slot_identity)
        button = card.get_by_role("button", name=self._SIGN_UP_BTN, exact=True).first
        expect(button).to_be_enabled(timeout=_ROW_TIMEOUT_MS)
        button.click()
        self.wait_for_loading()

    def cancel_signup_on_opportunities(self, location_name: str, slot_identity: str) -> None:
        """Cancel the caller's scout signup on a slot from the detail view.

        Clicks the slot card's *Cancel Signup* button and waits for the refetch.

        Args:
            location_name: The event's location name.
            slot_identity: The slot's window text.
        """
        card = self.opportunity_slot_row(location_name, slot_identity)
        button = card.get_by_role("button", name=self._CANCEL_SIGNUP_BTN_OPPORTUNITY, exact=True).first
        expect(button).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        button.click()
        self.wait_for_loading()

    def download_signup_ics(self, location_name: str, slot_identity: str) -> tuple[str, str]:
        """Download the signed-up slot's calendar file and read it back.

        Args:
            location_name: The event's location name.
            slot_identity: The signed-up slot's window text.

        Returns:
            Tuple of the browser-suggested filename and the ``.ics`` text.
        """
        card = self.opportunity_slot_row(location_name, slot_identity)
        button = card.get_by_role("button", name=self._DOWNLOAD_BTN, exact=True).first
        expect(button).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        with self.page.expect_download() as download_info:
            button.click()
        download = download_info.value
        # read_bytes preserves the RFC 5545 CRLF line endings (read_text
        # normalizes them to LF), which the ICS parser splits on.
        text = Path(download.path()).read_bytes().decode("utf-8")
        return download.suggested_filename, text

    def download_booth_pdf_from_opportunity(self) -> tuple[str, bytes]:
        """Download the detail view's landscape booth PDF and read it back.

        Clicks the ``/show-sells/:showAndSellId`` detail view's *Download
        Booth PDF* action (the event-level export beside the calendar
        download) and reads the downloaded file's bytes.

        Returns:
            Tuple of the browser-suggested filename and the PDF bytes (a
            real PDF starts with ``%PDF-``).
        """
        button = self.page.get_by_role("button", name=self._DOWNLOAD_BOOTH_PDF_BTN, exact=True).first
        expect(button).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        with self.page.expect_download(timeout=_DOWNLOAD_TIMEOUT_MS) as download_info:
            button.click()
        download = download_info.value
        return download.suggested_filename, Path(download.path()).read_bytes()

    def goto_booth_sheet(self, show_and_sell_id: str) -> None:
        """Navigate to the event's booth-sheet deep link and await its banner.

        ``/show-sells/:showAndSellId/booth-sheet`` — the URL the calendar
        invite carries — renders the highlighted *Booth Sales Sheet
        (Landscape PDF)* card and fires a one-shot auto-download of the PDF
        on load; Playwright accepts the unhandled download without blocking
        the navigation, so no download waiter is armed here.

        Args:
            show_and_sell_id: The event's id (bare, as decoded from the
                detail-view URL).
        """
        enc_event = urllib.parse.quote(show_and_sell_id, safe="")
        self.navigate(f"/show-sells/{enc_event}/booth-sheet")
        banner = self.page.get_by_test_id(self._BOOTH_SHEET_BANNER_ID)
        expect(banner).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    def toggle_include_past(self) -> None:
        """Toggle the *Include past Show & Sells* switch and await the refetch.

        The FormControlLabel's label text toggles the wrapped switch; the hub
        refetches with the widened window.
        """
        self.page.get_by_text(self._INCLUDE_PAST_LABEL).first.click()
        self.wait_for_loading()

    def has_hub_schedule_button(self) -> bool:
        """Return ``True`` when the hub header carries the *Schedule Show & Sell* button.

        The button renders only for a unit admin with at least one active
        unit campaign (the conditional-hub contract); a parent who has not
        joined a scout campaign never sees it.
        """
        button = self.get_by_role_button(self._HUB_SCHEDULE_BTN).first
        return button.is_visible()

    def has_hub_manage_event_button(self) -> bool:
        """Return ``True`` when a hub event card carries the *Manage Event* button.

        The action renders only on events belonging to a unit the caller
        administers; it navigates to the event's unit-campaign schedule page.
        """
        button = self.get_by_role_button(self._HUB_MANAGE_EVENT_BTN).first
        return button.is_visible()

    def sidebar_has_show_and_sells(self) -> bool:
        """Return ``True`` when the left navigation drawer carries *Show & Sells*.

        The nav item renders only when the caller's ``myShowAndSellAccess``
        grants unit-admin or joined-scout-campaign access (the conditional
        sidebar contract); the locator is scoped to the drawer so the hub's
        own *Show & Sells* page heading cannot satisfy it.
        """
        nav = self.page.locator("nav, .MuiDrawer-root")
        return nav.get_by_text(self._HUB_NAV_LABEL, exact=True).first.is_visible()

    def schedule_event_from_hub(
        self, location_name: str, start_at: str, end_at: str, *, campaign_label: str | None = None
    ) -> str:
        """Schedule an event from the hub header's *Schedule Show & Sell* action.

        The unit-admin path: the header button opens the shared *Create Show
        & Sell* dialog (the same dialog the campaign tab uses).  When the
        caller administers more than one active unit campaign the dialog
        shows a *Unit Campaign* select — *campaign_label* picks this run's
        campaign (a substring of the option label); with a single target the
        select does not render and the sole target is used.  The window is
        filled as wall-clock strings in the UNIT's timezone (the same
        single-date resolution as :meth:`create_event`), so the submitted
        window is exactly the requested instants.

        Args:
            location_name: The new event's location name.
            start_at: ISO UTC instant for the window start.
            end_at: ISO UTC instant for the window end (must run forward).
                Both must fall on the same calendar date in the unit's
                timezone.
            campaign_label: Option-label substring selecting the target unit
                campaign when the dialog's *Unit Campaign* select is visible;
                ``None`` leaves the dialog's default (first) target.

        Returns:
            The new event's ``showAndSellId`` from the ``CreateShowAndSell``
            mutation response — callers tracking the event for teardown need
            it (the event's ``EVENT_LOOKUP#`` pointer row is its own
            partition, swept only for tracked ids).

        Raises:
            ValueError: When the window crosses a calendar date in the unit's
                timezone.
        """
        require_single_day(start_at, end_at, self.unit_timezone)
        schedule = self.get_by_role_button(self._HUB_SCHEDULE_BTN).first
        expect(schedule).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        schedule.click()
        dialog = self.wait_for_dialog(self._CREATE_DIALOG_TITLE)
        if campaign_label is not None:
            campaign_select = self.page.get_by_role("combobox", name=self._HUB_CAMPAIGN_SELECT_LABEL)
            if campaign_select.is_visible():
                self._pick_select_option(self._HUB_CAMPAIGN_SELECT_LABEL, campaign_label)
        dialog.get_by_label(self._LOCATION_LABEL).fill(location_name)
        dialog.get_by_label(self._DATE_LABEL).fill(local_date(start_at, self.unit_timezone))
        dialog.get_by_label(self._START_LABEL).fill(local_time(start_at, self.unit_timezone))
        dialog.get_by_label(self._END_LABEL).fill(local_time(end_at, self.unit_timezone))
        submit = dialog.get_by_role("button", name=self._CREATE_BTN, exact=True)
        with self.page.expect_response(
            _graphql_response_for("mutation CreateShowAndSell"), timeout=_SETTLE_TIMEOUT_MS
        ) as mutation_info:
            submit.click()
        payload = mutation_info.value.json()
        errors = payload.get("errors") or []
        assert not errors, f"CreateShowAndSell failed: {errors}"
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.wait_for_loading()
        event = (payload.get("data") or {}).get("createShowAndSell") or {}
        event_id = str(event.get("showAndSellId", ""))
        assert event_id, f"CreateShowAndSell response carries no showAndSellId: {payload!r}"
        return event_id

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------

    def _await_write(self, trigger: Callable[[], None], operation: str) -> None:
        """Run *trigger* and wait for *operation*'s response, then the refetch.

        Both ``expect_response`` waiters are armed BEFORE the context-manager
        block opens, so the mutation response and the dataset refetch that
        follows it can never be missed.  The GraphQL-error assertion runs
        between the two exits: on a mutation error the assert fires while the
        outer ``with`` is still open, and Playwright cancels the refetch
        waiter instead of hanging until its timeout.
        """
        with self.page.expect_response(
            _graphql_response_for("query ShowAndSellDataset"), timeout=_SETTLE_TIMEOUT_MS
        ) as dataset_info:
            with self.page.expect_response(
                _graphql_response_for(f"mutation {operation}"), timeout=_SETTLE_TIMEOUT_MS
            ) as mutation_info:
                trigger()
            payload = mutation_info.value.json()
            errors = payload.get("errors") or []
            assert not errors, f"{operation} failed: {errors}"
        payload = dataset_info.value.json()
        errors = payload.get("errors") or []
        assert not errors, f"ShowAndSellDataset refetch failed: {errors}"
        self.page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")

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
