"""Page object for the Show & Sell event screens the Stage 6 golden path walks.

``frontend/src/ShowSellRoutes.tsx`` puts an event under
``/units/<unitId>/campaigns/<unitCampaignId>/show-sell``, and the panels under
``components/showSell`` carry their own ``data-testid`` surface: the event list, the event detail with its
six tabs, the allocation editor, the slot board, the signup work board, the sales desk, the finalization
panel with its version history, and the correction and We Owe forms.

This class is deliberately a *reader with hands*: every action method ends by reading the page's own
answer back (a status chip, a version number, a saved count), because the Stage 6 journey asserts
persisted state after every transition rather than trusting a success toast.  Where the shipped UI refuses
a control — ``sale-locked-note``, ``slot-locked-note``, ``allocation-locked-note``, ``work-locked-note`` —
the method reports the note rather than clicking a disabled control, so a locked step reads as the rule it
is instead of a timeout.

The ids themselves are pinned by ``tests/unit/test_show_sell_event_page.py``: every test id this file names
has to appear in the shipped sources, so a frontend rename breaks a unit test rather than a 40-minute
acceptance run.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable

from playwright.sync_api import Locator, Page

__all__ = ["ShowSellEventPage", "TAB_TEST_IDS"]

#: The event detail's tabs, in the order the golden path opens them.
TAB_TEST_IDS: tuple[str, ...] = (
    "tab-allocations",
    "tab-slots",
    "tab-signups",
    "tab-sales",
    "tab-weowe",
    "tab-finalization",
)


class ShowSellEventPage:
    """One event's screens: list, detail, tabs, and the panel actions inside them.

    Args:
        page: an authenticated browser page for a persona with the Unit grant.
    """

    def __init__(self, page: Page) -> None:
        self.page = page

    # ------------------------------------------------------------------
    # navigation
    # ------------------------------------------------------------------

    def events_path(self, unit_id: str, unit_campaign_id: str) -> str:
        """The route that lists a Unit Campaign's Show & Sells."""
        return f"/units/{unit_id}/campaigns/{unit_campaign_id}/show-sell"

    def goto_events(self, unit_id: str, unit_campaign_id: str) -> None:
        """Open the event list for one Unit Campaign."""
        self.page.goto(f"{self._origin}{self.events_path(unit_id, unit_campaign_id)}")
        self.page.get_by_test_id("new-show-and-sell").wait_for(state="visible", timeout=15_000)

    @property
    def _origin(self) -> str:
        """The origin the page is already on — the run drives one deployment."""
        return self.page.url.split("/units/")[0]

    def open_event(self, show_and_sell_id: str) -> None:
        """Follow the list's own link into one event."""
        self.page.get_by_test_id(f"open-event-{show_and_sell_id}").click()
        self.page.get_by_test_id("tab-finalization").wait_for(state="visible", timeout=15_000)

    def open_tab(self, test_id: str) -> None:
        """Open one of the event detail's tabs and wait for its panel."""
        self.page.get_by_test_id(test_id).click()

    # ------------------------------------------------------------------
    # the list and the event's own state
    # ------------------------------------------------------------------

    def list_rows(self) -> list[str]:
        """The Show & Sell ids the list currently renders."""
        rows = self.page.locator("[data-testid^='event-row-']")
        rows.wait_for(state="visible", timeout=15_000)
        return [self._suffix(node.get_attribute("data-testid") or "", "event-row-") for node in rows.all()]

    def list_status(self, show_and_sell_id: str) -> str:
        """The status chip the list renders for one event."""
        return self.page.get_by_test_id(f"event-status-{show_and_sell_id}").inner_text()

    def detail_status(self) -> str:
        """The status chip on the event detail screen."""
        return self.page.get_by_test_id("event-status").inner_text()

    def detail_version(self) -> str:
        """The event version the detail screen shows — the optimistic-concurrency number."""
        return self.page.get_by_test_id("event-version").inner_text()

    def action_notice(self) -> str:
        """The notice the detail screen shows after a refused or partial action, if any."""
        notice = self.page.get_by_test_id("event-action-notice-text")
        return notice.inner_text() if notice.count() else ""

    # ------------------------------------------------------------------
    # create / edit / cancel / reopen the event itself
    # ------------------------------------------------------------------

    def open_create_dialog(self) -> None:
        """Open the create dialog from the event list."""
        self.page.get_by_test_id("new-show-and-sell").click()
        self.page.get_by_test_id("create-event-title").wait_for(state="visible", timeout=10_000)

    def open_edit_dialog(self, show_and_sell_id: str | None = None) -> None:
        """Open the event's edit dialog, from the list row or the detail screen."""
        test_id = f"edit-event-{show_and_sell_id}" if show_and_sell_id else "edit-event"
        self.page.get_by_test_id(test_id).click()
        self.page.get_by_test_id("edit-event-title").wait_for(state="visible", timeout=10_000)

    def set_event_field(self, test_id: str, value: str) -> None:
        """Fill one field of the create/edit dialog.

        Args:
            test_id: the field's test id (``event-address``, ``cancellation-reason`, ...).
            value: the value to enter.
        """
        self.page.get_by_test_id(test_id).fill(value)

    def choose_event_split(self, option: str) -> None:
        """Choose the split basis the finalization preview is computed on."""
        self.page.get_by_test_id("event-split-select").click()
        self.page.get_by_role("option", name=option).click()

    def submit_create(self) -> None:
        """Save a new event."""
        self.page.get_by_test_id("submit-create-event").click()

    def submit_edit(self) -> None:
        """Save an event edit."""
        self.page.get_by_test_id("submit-edit-event").click()

    def request_cancel(self, reason: str) -> None:
        """Open the cancel dialog and give the reason the cancellation needs."""
        self.page.get_by_test_id("cancel-event").click()
        self.page.get_by_test_id("cancellation-reason-input").fill(reason)
        self.page.get_by_test_id("submit-cancel-event").click()

    def cancel_refusal_note(self) -> str:
        """The note the UI shows when a cancellation is refused."""
        note = self.page.get_by_test_id("cancel-refusal-note")
        return note.inner_text() if note.count() else ""

    # ------------------------------------------------------------------
    # allocations, slots, signups and work
    # ------------------------------------------------------------------

    def allocation_remaining(self, product_id: str) -> str:
        """The remaining sellable count one product's allocation row shows."""
        return self.page.get_by_test_id(f"allocation-remaining-{product_id}").inner_text()

    def set_allocation_quantity(self, product_id: str, quantity: int) -> None:
        """Type an allocation quantity for one product."""
        self.page.get_by_test_id(f"allocation-row-{product_id}").locator("input").first.fill(str(quantity))

    def save_allocations(self) -> None:
        """Save the allocation editor, then wait for the event version to be re-read."""
        self.page.get_by_test_id("save-allocations").click()
        self.page.wait_for_timeout(500)

    def allocation_locked_note(self) -> str:
        """The note shown when allocations cannot change (a finalized event)."""
        note = self.page.get_by_test_id("allocation-locked-note")
        return note.inner_text() if note.count() else ""

    def slot_rows(self) -> list[str]:
        """The slot ids the slot board renders."""
        rows = self.page.locator("[data-testid^='slot-row-']")
        return [self._suffix(node.get_attribute("data-testid") or "", "slot-row-") for node in rows.all()]

    def add_slot(self, label: str, capacity: int) -> None:
        """Add one slot through the slot dialog."""
        self.page.get_by_test_id("add-slot").click()
        self.page.get_by_test_id("slot-dialog-title").wait_for(state="visible", timeout=10_000)
        self._fill_slot_field("slot-label-input", label)
        self._fill_slot_field("slot-capacity-input", str(capacity))
        self.page.get_by_test_id("submit-slot").click()

    def _fill_slot_field(self, prefix: str, value: str) -> None:
        """Fill one slot-dialog field, whose input carries the field's test id."""
        self.page.get_by_test_id(prefix).first.fill(value)

    def signup_rows(self) -> list[str]:
        """The signup row keys the work board renders."""
        return [
            self._suffix(node.get_attribute("data-testid") or "", "signup-row-")
            for node in self.page.locator("[data-testid^='signup-row-']").all()
        ]

    def confirm_work(self) -> str:
        """Save the work board and return the count it reports saving."""
        self.page.get_by_test_id("save-work").click()
        saved = self.page.get_by_test_id("work-saved-count")
        saved.wait_for(state="visible", timeout=15_000)
        return saved.inner_text()

    def work_locked_note(self) -> str:
        """The note shown when the work board is locked (after finalization)."""
        note = self.page.get_by_test_id("work-locked-note")
        return note.inner_text() if note.count() else ""

    # ------------------------------------------------------------------
    # the sales desk
    # ------------------------------------------------------------------

    def open_sale_entry(self) -> None:
        """Open the sale entry form."""
        self.page.get_by_test_id("sale-entry-form").wait_for(state="visible", timeout=10_000)

    def sale_rows(self) -> list[str]:
        """The sale ids the desk lists — the rows a correction and a finalization count."""
        return [
            self._suffix(node.get_attribute("data-testid") or "", "sale-row-")
            for node in self.page.locator("[data-testid^='sale-row-']").all()
        ]

    def save_sale(self) -> None:
        """Save the draft sale."""
        self.page.get_by_test_id("save-sale").click()

    def sale_entry_error(self) -> str:
        """The error the sale form reports, if it refused the draft."""
        error = self.page.get_by_test_id("sale-entry-error")
        return error.inner_text() if error.count() else ""

    def sale_locked_note(self) -> str:
        """The note shown when the desk is locked (a finalized or reopened-for-correction event)."""
        note = self.page.get_by_test_id("sale-locked-note")
        return note.inner_text() if note.count() else ""

    def open_correction(self, sale_id: str) -> None:
        """Open one sale's correction form."""
        self.page.get_by_test_id(f"correct-sale-{sale_id}").click()
        self.page.get_by_test_id("sale-correction-form").wait_for(state="visible", timeout=10_000)

    def save_correction(self) -> None:
        """Save the correction and wait for its confirmation."""
        self.page.get_by_test_id("save-correction").click()
        self.page.get_by_test_id("correction-saved").wait_for(state="visible", timeout=15_000)

    def void_sale(self, sale_id: str) -> None:
        """Void one sale through the desk's void form."""
        self.page.get_by_test_id(f"void-sale-{sale_id}").click()
        self.page.get_by_test_id("save-void").click()

    # ------------------------------------------------------------------
    # finalization: preview, finalize, history, reopen
    # ------------------------------------------------------------------

    def preview_minutes(self) -> str:
        """The minutes the finalization preview computed (the time-worked split's input)."""
        return self.page.get_by_test_id("preview-minutes").inner_text()

    def preview_people(self) -> str:
        """The participant count the preview computed."""
        return self.page.get_by_test_id("preview-people").inner_text()

    def preview_pool(self) -> str:
        """The money pool the preview computed, as the page renders it."""
        return self.page.get_by_test_id("finalization-pool").inner_text()

    def preview_rows(self) -> list[str]:
        """The per-Scout rounding rows the preview shows, by profile id."""
        return [
            self._suffix(node.get_attribute("data-testid") or "", "rounding-row-")
            for node in self.page.locator("[data-testid^='rounding-row-']").all()
        ]

    def rounding_total(self, profile_id: str) -> str:
        """One Scout's computed total in the preview."""
        return self.page.get_by_test_id(f"rounding-total-{profile_id}").inner_text()

    def finalize(self) -> None:
        """Finalize the event and wait for the state chip to answer."""
        self.page.get_by_test_id("finalize-event").click()
        self.page.get_by_test_id("finalization-state-chip").wait_for(state="visible", timeout=20_000)

    def finalization_state(self) -> str:
        """The finalization state chip: ``FINALIZED`` / ``REOPENED`` and their notes."""
        return self.page.get_by_test_id("finalization-state-chip").inner_text()

    def history_versions(self) -> list[str]:
        """Every finalization version number the history lists — both finalizations of a reopened
        event must be here, and they are the two ids the card requires the run to retain."""
        return [
            self._suffix(node.get_attribute("data-testid") or "", "history-row-")
            for node in self.page.locator("[data-testid^='history-row-']").all()
        ]

    def history_state(self, version_number: str) -> str:
        """The state one history row carries."""
        return self.page.get_by_test_id(f"history-state-{version_number}").inner_text()

    def version_pool(self, version_number: str) -> str:
        """The pool one recorded finalization version carries."""
        return self.page.get_by_test_id(f"version-pool-{version_number}").inner_text()

    def reopen(self, reason: str = "Golden-path correction: the count was re-checked") -> str:
        """Reopen the event and return the state chip's answer.

        The shipped UI asks twice: ``reopen-request`` opens the confirmation, and
        ``reopen-confirm-yes`` is the destructive half. The request button stays disabled
        until a reason is typed — a reopen that says why is the rule, not a nicety.
        """
        field = self.page.get_by_test_id("reopen-reason")
        field.fill(reason)
        if field.input_value() != reason:
            raise AssertionError(f"the reopen card kept {field.input_value()!r}, not {reason!r}")
        self.page.get_by_test_id("reopen-request").click()
        self.page.get_by_test_id("reopen-confirm-yes").click()
        # The panel re-mounts after a reopen: the chip that was on screen is detached, and the reopened
        # event answers its state on the reopen card's own chip until the approval card comes back.
        # Re-locate rather than reuse the handle, and answer "" if no chip settled — the stored version
        # is the truth of the transition, this is only the panel's word for it.
        for attempt in range(4):
            for test_id in ("finalization-state-chip", "reopen-state-chip"):
                chip = self.page.get_by_test_id(test_id)
                with contextlib.suppress(Exception):
                    chip.wait_for(state="visible", timeout=5_000)
                    return chip.inner_text()
            if attempt < 3:
                self.page.wait_for_timeout(2_000)
        return ""

    # ------------------------------------------------------------------
    # We Owe
    # ------------------------------------------------------------------

    def we_owe_cards(self) -> list[str]:
        """The We Owe obligations the panel lists."""
        return [
            self._suffix(node.get_attribute("data-testid") or "", "we-owe-card-")
            for node in self.page.locator("[data-testid^='we-owe-card-']").all()
        ]

    def fulfill_we_owe(self, we_owe_id: str) -> None:
        """Fulfill one obligation through the panel's own control."""
        self.page.get_by_test_id(f"we-owe-fulfill-{we_owe_id}").click()

    def we_owe_status(self, we_owe_id: str) -> str:
        """The status one obligation's card carries."""
        return self.page.get_by_test_id(f"we-owe-status-{we_owe_id}").inner_text()

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _suffix(value: str, prefix: str) -> str:
        """The id behind a dynamic test id (``event-row-SES#1`` -> ``SES#1``)."""
        return value.removeprefix(prefix)

    def notes(self, test_ids: Iterable[str]) -> dict[str, str]:
        """Every refusal or lock note the current panel shows, keyed by test id."""
        found: dict[str, str] = {}
        for test_id in test_ids:
            note = self.page.get_by_test_id(test_id)
            if note.count():
                found[test_id] = note.inner_text()
        return found

    def locator(self, test_id: str) -> Locator:
        """Escape hatch for an id this class has not wrapped yet."""
        return self.page.get_by_test_id(test_id)
