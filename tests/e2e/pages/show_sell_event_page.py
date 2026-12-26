from __future__ import annotations

import contextlib
from collections.abc import Iterable

from playwright.sync_api import Locator, Page

__all__ = ["ShowSellEventPage", "TAB_TEST_IDS"]

TAB_TEST_IDS: tuple[str, ...] = (
    "tab-allocations",
    "tab-slots",
    "tab-signups",
    "tab-sales",
    "tab-weowe",
    "tab-finalization",
)


class ShowSellEventPage:
    def __init__(self, page: Page) -> None:
        self.page = page

    def events_path(self, unit_id: str, unit_campaign_id: str) -> str:
        return f"/units/{unit_id}/campaigns/{unit_campaign_id}/show-sell"

    def goto_events(self, unit_id: str, unit_campaign_id: str) -> None:
        self.page.goto(f"{self._origin}{self.events_path(unit_id, unit_campaign_id)}")
        self.page.get_by_test_id("new-show-and-sell").wait_for(state="visible", timeout=15_000)

    @property
    def _origin(self) -> str:
        return self.page.url.split("/units/")[0]

    def open_event(self, show_and_sell_id: str) -> None:
        self.page.get_by_test_id(f"open-event-{show_and_sell_id}").click()
        self.page.get_by_test_id("tab-finalization").wait_for(state="visible", timeout=15_000)

    def open_tab(self, test_id: str) -> None:
        self.page.get_by_test_id(test_id).click()

    def list_rows(self) -> list[str]:
        rows = self.page.locator("[data-testid^='event-row-']")
        rows.wait_for(state="visible", timeout=15_000)
        return [self._suffix(node.get_attribute("data-testid") or "", "event-row-") for node in rows.all()]

    def list_status(self, show_and_sell_id: str) -> str:
        return self.page.get_by_test_id(f"event-status-{show_and_sell_id}").inner_text()

    def detail_status(self) -> str:
        return self.page.get_by_test_id("event-status").inner_text()

    def detail_version(self) -> str:
        return self.page.get_by_test_id("event-version").inner_text()

    def action_notice(self) -> str:
        notice = self.page.get_by_test_id("event-action-notice-text")
        return notice.inner_text() if notice.count() else ""

    def open_create_dialog(self) -> None:
        self.page.get_by_test_id("new-show-and-sell").click()
        self.page.get_by_test_id("create-event-title").wait_for(state="visible", timeout=10_000)

    def open_edit_dialog(self, show_and_sell_id: str | None = None) -> None:
        test_id = f"edit-event-{show_and_sell_id}" if show_and_sell_id else "edit-event"
        self.page.get_by_test_id(test_id).click()
        self.page.get_by_test_id("edit-event-title").wait_for(state="visible", timeout=10_000)

    def set_event_field(self, test_id: str, value: str) -> None:
        self.page.get_by_test_id(test_id).fill(value)

    def choose_event_split(self, option: str) -> None:
        self.page.get_by_test_id("event-split-select").click()
        self.page.get_by_role("option", name=option).click()

    def submit_create(self) -> None:
        self.page.get_by_test_id("submit-create-event").click()

    def submit_edit(self) -> None:
        self.page.get_by_test_id("submit-edit-event").click()

    def request_cancel(self, reason: str) -> None:
        self.page.get_by_test_id("cancel-event").click()
        self.page.get_by_test_id("cancellation-reason-input").fill(reason)
        self.page.get_by_test_id("submit-cancel-event").click()

    def cancel_refusal_note(self) -> str:
        note = self.page.get_by_test_id("cancel-refusal-note")
        return note.inner_text() if note.count() else ""

    def allocation_remaining(self, product_id: str) -> str:
        return self.page.get_by_test_id(f"allocation-remaining-{product_id}").inner_text()

    def set_allocation_quantity(self, product_id: str, quantity: int) -> None:
        self.page.get_by_test_id(f"allocation-row-{product_id}").locator("input").first.fill(str(quantity))

    def save_allocations(self) -> None:
        self.page.get_by_test_id("save-allocations").click()
        self.page.wait_for_timeout(500)

    def allocation_locked_note(self) -> str:
        note = self.page.get_by_test_id("allocation-locked-note")
        return note.inner_text() if note.count() else ""

    def slot_rows(self) -> list[str]:
        rows = self.page.locator("[data-testid^='slot-row-']")
        return [self._suffix(node.get_attribute("data-testid") or "", "slot-row-") for node in rows.all()]

    def add_slot(self, label: str, capacity: int) -> None:
        self.page.get_by_test_id("add-slot").click()
        self.page.get_by_test_id("slot-dialog-title").wait_for(state="visible", timeout=10_000)
        self._fill_slot_field("slot-label-input", label)
        self._fill_slot_field("slot-capacity-input", str(capacity))
        self.page.get_by_test_id("submit-slot").click()

    def _fill_slot_field(self, prefix: str, value: str) -> None:
        self.page.get_by_test_id(prefix).first.fill(value)

    def signup_rows(self) -> list[str]:
        return [
            self._suffix(node.get_attribute("data-testid") or "", "signup-row-")
            for node in self.page.locator("[data-testid^='signup-row-']").all()
        ]

    def confirm_work(self) -> str:
        self.page.get_by_test_id("save-work").click()
        saved = self.page.get_by_test_id("work-saved-count")
        saved.wait_for(state="visible", timeout=15_000)
        return saved.inner_text()

    def work_locked_note(self) -> str:
        note = self.page.get_by_test_id("work-locked-note")
        return note.inner_text() if note.count() else ""

    def open_sale_entry(self) -> None:
        self.page.get_by_test_id("sale-entry-form").wait_for(state="visible", timeout=10_000)

    def sale_rows(self) -> list[str]:
        return [
            self._suffix(node.get_attribute("data-testid") or "", "sale-row-")
            for node in self.page.locator("[data-testid^='sale-row-']").all()
        ]

    def save_sale(self) -> None:
        self.page.get_by_test_id("save-sale").click()

    def sale_entry_error(self) -> str:
        error = self.page.get_by_test_id("sale-entry-error")
        return error.inner_text() if error.count() else ""

    def sale_locked_note(self) -> str:
        note = self.page.get_by_test_id("sale-locked-note")
        return note.inner_text() if note.count() else ""

    def open_correction(self, sale_id: str) -> None:
        self.page.get_by_test_id(f"correct-sale-{sale_id}").click()
        self.page.get_by_test_id("sale-correction-form").wait_for(state="visible", timeout=10_000)

    def save_correction(self) -> None:
        self.page.get_by_test_id("save-correction").click()
        self.page.get_by_test_id("correction-saved").wait_for(state="visible", timeout=15_000)

    def void_sale(self, sale_id: str) -> None:
        self.page.get_by_test_id(f"void-sale-{sale_id}").click()
        self.page.get_by_test_id("save-void").click()

    def preview_minutes(self) -> str:
        return self.page.get_by_test_id("preview-minutes").inner_text()

    def preview_people(self) -> str:
        return self.page.get_by_test_id("preview-people").inner_text()

    def preview_pool(self) -> str:
        return self.page.get_by_test_id("finalization-pool").inner_text()

    def preview_rows(self) -> list[str]:
        return [
            self._suffix(node.get_attribute("data-testid") or "", "rounding-row-")
            for node in self.page.locator("[data-testid^='rounding-row-']").all()
        ]

    def rounding_total(self, profile_id: str) -> str:
        return self.page.get_by_test_id(f"rounding-total-{profile_id}").inner_text()

    def finalize(self) -> None:
        self.page.get_by_test_id("finalize-event").click()
        self.page.get_by_test_id("finalization-state-chip").wait_for(state="visible", timeout=20_000)

    def finalization_state(self) -> str:
        return self.page.get_by_test_id("finalization-state-chip").inner_text()

    def history_versions(self) -> list[str]:
        return [
            self._suffix(node.get_attribute("data-testid") or "", "history-row-")
            for node in self.page.locator("[data-testid^='history-row-']").all()
        ]

    def history_state(self, version_number: str) -> str:
        return self.page.get_by_test_id(f"history-state-{version_number}").inner_text()

    def version_pool(self, version_number: str) -> str:
        return self.page.get_by_test_id(f"version-pool-{version_number}").inner_text()

    def reopen(self, reason: str = "Golden-path correction: the count was re-checked") -> str:
        field = self.page.get_by_test_id("reopen-reason")
        field.fill(reason)
        if field.input_value() != reason:
            raise AssertionError(f"the reopen card kept {field.input_value()!r}, not {reason!r}")
        self.page.get_by_test_id("reopen-request").click()
        self.page.get_by_test_id("reopen-confirm-yes").click()
        for attempt in range(4):
            for test_id in ("finalization-state-chip", "reopen-state-chip"):
                chip = self.page.get_by_test_id(test_id)
                with contextlib.suppress(Exception):
                    chip.wait_for(state="visible", timeout=5_000)
                    return chip.inner_text()
            if attempt < 3:
                self.page.wait_for_timeout(2_000)
        return ""

    def we_owe_cards(self) -> list[str]:
        return [
            self._suffix(node.get_attribute("data-testid") or "", "we-owe-card-")
            for node in self.page.locator("[data-testid^='we-owe-card-']").all()
        ]

    def fulfill_we_owe(self, we_owe_id: str) -> None:
        self.page.get_by_test_id(f"we-owe-fulfill-{we_owe_id}").click()

    def we_owe_status(self, we_owe_id: str) -> str:
        return self.page.get_by_test_id(f"we-owe-status-{we_owe_id}").inner_text()

    @staticmethod
    def _suffix(value: str, prefix: str) -> str:
        return value.removeprefix(prefix)

    def notes(self, test_ids: Iterable[str]) -> dict[str, str]:
        found: dict[str, str] = {}
        for test_id in test_ids:
            note = self.page.get_by_test_id(test_id)
            if note.count():
                found[test_id] = note.inner_text()
        return found

    def locator(self, test_id: str) -> Locator:
        return self.page.get_by_test_id(test_id)
