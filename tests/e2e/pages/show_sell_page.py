# cspell:ignore hx kw novalidate referrerpolicy tablist tabpanel testid urlencode
from __future__ import annotations

import pathlib
import re
import urllib.parse
from collections.abc import Mapping
from typing import Any

from playwright.sync_api import Locator, Page, Response, expect

from .base_page import BasePage

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _css_attr_value(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _bare_id(value: str) -> str:
    return str(value).split("#")[-1]


def _we_owe_dom_id(we_owe_id: str) -> str:
    full_id = we_owe_id if str(we_owe_id).startswith("WE_OWE#") else f"WE_OWE#{we_owe_id}"
    return urllib.parse.quote(full_id, safe="/")


def _url_path(url: str) -> str:
    return urllib.parse.urlsplit(url).path


def _clock_12h(hhmm: str) -> str:
    hour_s, minute_s = hhmm[:5].split(":", 1)
    hour, minute = int(hour_s), int(minute_s)
    hour12 = hour % 12 or 12
    suffix = "AM" if hour < 12 else "PM"
    return f"{hour12}:{minute:02d} {suffix}"


def format_slot_window_label(start_time: str, end_time: str) -> str:
    return f"{_clock_12h(start_time)} – {_clock_12h(end_time)}"


class ShowSellPage(BasePage):
    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def _is_method_matching(self, response: Response, method: str, path_fragment: str) -> bool:
        # Skip transient 401 responses while htmxBridge refreshes the token and retries.
        return response.request.method == method and path_fragment in response.url and response.status != 401

    def _is_post_path_suffix(self, response: Response, suffix: str) -> bool:
        return self._is_method_matching(response, "POST", suffix) and _url_path(response.url).endswith(suffix)

    def _is_panel_refresh_get(self, response: Response, tab: str) -> bool:
        return (
            response.request.method == "GET"
            and "/api/ui/show-and-sells/" in response.url
            and _url_path(response.url).endswith(f"/{tab}")
            and response.status != 401
        )

    def _is_sale_action(self, response: Response, method: str, bare_sale_id: str, *, action: str) -> bool:
        parts = [urllib.parse.unquote(p) for p in _url_path(response.url).split("/") if p]
        if not self._is_method_matching(response, method, "/sales/") or "sales" not in parts:
            return False
        sale_seg = _bare_id(parts[-1] if not action else parts[-2])
        tail_ok = parts[-1] != "void" if not action else (action == "void" and parts[-1] == "void")
        return sale_seg == bare_sale_id and tail_ok

    def _uc_path(self, unit_id: str, unit_campaign_id: str, suffix: str = "") -> str:
        uid = urllib.parse.quote(_bare_id(unit_id), safe="")
        uc_id = urllib.parse.quote(_bare_id(unit_campaign_id), safe="")
        return f"/units/{uid}/campaigns/{uc_id}{suffix}"

    def _event_path(self, unit_id: str, unit_campaign_id: str, event_id: str, tab: str = "allocations") -> str:
        ev_enc = urllib.parse.quote(_bare_id(event_id), safe="")
        return self._uc_path(unit_id, unit_campaign_id, f"/show-sells/{ev_enc}/{tab}")

    def uc_tab_panel(self) -> Locator:
        return self.page.locator("#kw-uc-tab-panel")

    def open_show_sells_tab(self) -> None:
        tab = self.page.locator("#kw-uc-tab-show-sells")
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true", timeout=10_000)
        expect(self.uc_tab_panel().locator("#kw-ss-events-heading")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def open_we_owe_tab(self) -> None:
        tab = self.page.locator("#kw-uc-tab-we-owe")
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true", timeout=10_000)
        expect(self.uc_tab_panel().locator("#kw-we-owe-heading")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_show_sells(self, unit_id: str, unit_campaign_id: str) -> None:
        self.navigate(self._uc_path(unit_id, unit_campaign_id, "/show-sells"))
        expect(self.uc_tab_panel().locator("#kw-ss-events-heading")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_we_owe(self, unit_id: str, unit_campaign_id: str) -> None:
        self.navigate(self._uc_path(unit_id, unit_campaign_id, "/we-owe"))
        expect(self.uc_tab_panel().locator("#kw-we-owe-heading")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def create_dialog(self) -> Locator:
        return self.page.locator("#kw-ss-create-dialog")

    def create_form(self) -> Locator:
        return self.create_dialog().get_by_test_id("ss-create-form")

    def open_create_dialog(self) -> Locator:
        if not self.create_dialog().is_visible():
            btn = self.uc_tab_panel().get_by_test_id("open-ss-create-dialog")
            expect(btn).to_be_visible(timeout=15_000)
            btn.click()
        expect(self.create_dialog()).to_be_visible(timeout=10_000)
        form = self.create_form()
        expect(form).to_be_visible(timeout=10_000)
        return form

    def _resolve_create_dates(self, start_local: str, end_local: str, date: str | None) -> tuple[str, str, str]:
        if "T" in start_local and "T" in end_local:
            date_s, start_t = start_local.split("T", 1)
            end_date_s, end_t = end_local.split("T", 1)
            assert date_s == end_date_s, f"Create window must be single-day, got {start_local} .. {end_local}"
            return date_s, start_t, end_t
        assert date is not None, "date is required when start_local/end_local are HH:MM times"
        return date, start_local, end_local

    def create_event(
        self,
        *,
        location_name: str,
        start_local: str,
        end_local: str,
        date: str | None = None,
        address: str = "",
        split_method: str = "EQUAL",
        we_owe_enabled: bool = False,
    ) -> str:
        date_s, start_t, end_t = self._resolve_create_dates(start_local, end_local, date)
        before_ids = set(self._visible_event_ids())
        form = self.open_create_dialog()
        form.locator('input[name="locationName"]').fill(location_name)
        form.locator('input[name="address"]').fill(address)
        form.locator('input[name="date"]').fill(date_s)
        form.locator('input[name="startTime"]').fill(start_t)
        form.locator('input[name="endTime"]').fill(end_t)
        form.locator('select[name="splitMethod"]').select_option(value=split_method)
        we_owe_box = form.locator('input[name="weOweEnabled"]')
        if we_owe_enabled:
            we_owe_box.check()
        else:
            we_owe_box.uncheck()
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/api/ui/show-and-sells/unit-campaigns/"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Create Event", exact=True).click()
        assert resp_info.value.status == 200, (
            f"Expected 200 creating event, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        expect(self.create_dialog()).to_be_hidden(timeout=10_000)
        new_ids = [eid for eid in self._visible_event_ids() if eid not in before_ids]
        assert len(new_ids) == 1, f"Expected exactly 1 new event card for {location_name!r}, found {new_ids}"
        return f"EVENT#{new_ids[0]}"

    def event_cards(self) -> Locator:
        return self.uc_tab_panel().locator('article[data-testid^="ss-event-card-"]')

    def event_card(self, event_id: str) -> Locator:
        return self.uc_tab_panel().get_by_test_id(f"ss-event-card-{_bare_id(event_id)}")

    def _visible_event_ids(self) -> list[str]:
        cards = self.uc_tab_panel().locator('article[data-testid^="ss-event-card-"]')
        test_ids = cards.evaluate_all("els => els.map(el => el.getAttribute('data-testid') || '')")
        prefix = "ss-event-card-"
        return [tid[len(prefix) :] for tid in test_ids if tid.startswith(prefix)]

    def open_event_by_id(self, event_id: str) -> None:
        card = self.event_card(event_id)
        expect(card).to_be_visible(timeout=15_000)
        card.get_by_role("link", name="Open Event", exact=True).click()
        expect(self.page).to_have_url(re.compile(r".*/allocations$"), timeout=15_000)
        expect(self.event_shell_header()).to_be_visible(timeout=15_000)
        expect(self.event_tab_panel().locator("#kw-ss-alloc-heading")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_event(self, unit_id: str, unit_campaign_id: str, event_id: str, tab: str = "allocations") -> None:
        self.navigate(self._event_path(unit_id, unit_campaign_id, event_id, tab))
        expect(self.event_shell_header()).to_be_visible(timeout=15_000)
        expect(self.page.locator(f"#kw-ss-tab-{tab}")).to_have_attribute("aria-selected", "true", timeout=15_000)
        self.wait_for_settled()

    def event_shell_header(self) -> Locator:
        return self.page.locator("#kw-ss-shell-header")

    def event_tab_panel(self) -> Locator:
        return self.page.locator("#kw-ss-tab-panel")

    def event_status_chip(self) -> Locator:
        return self.event_shell_header().locator(".kw-status-chip").first

    def event_status_text(self) -> str:
        return self.event_status_chip().inner_text().strip()

    def _click_event_tab(self, tab_id: str, expected_locator: Locator) -> None:
        tab = self.page.locator(tab_id)
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true", timeout=10_000)
        expect(expected_locator).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def open_allocations_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-allocations", self.event_tab_panel().locator("#kw-ss-alloc-heading"))

    def open_slots_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-slots", self.event_tab_panel().locator("#kw-ss-slots-heading"))

    def open_work_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-work", self.event_tab_panel().locator("#kw-ss-work-heading"))

    def open_sales_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-sales", self.event_tab_panel().locator("kw-sales-desk"))

    def open_finalization_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-finalization", self.event_tab_panel().locator("#kw-ss-fin-heading"))

    def open_report_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-report", self.event_tab_panel().locator("#kw-show-and-sell-report-page"))

    def print_sheets_dialog(self) -> Locator:
        return self.page.locator("#kw-print-sheets-dialog")

    def print_sheets(self) -> Locator:
        return self.print_sheets_dialog().locator("kw-print-sheets")

    def open_print_sheets_modal(self, *, from_sales: bool = False) -> None:
        btn = (
            self.event_tab_panel().get_by_test_id("sales-open-print-sheets")
            if from_sales
            else self.event_shell_header().get_by_role("button", name="Printable Sheets", exact=True)
        )
        expect(btn).to_be_visible(timeout=15_000)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "GET", "/print") and _url_path(r.url).endswith("/print"),
            timeout=15_000,
        ):
            btn.click()
        dialog = self.print_sheets_dialog()
        expect(dialog).to_be_visible(timeout=10_000)
        expect(self.print_sheets()).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def switch_print_tab(self, tab: str) -> None:
        normalized = tab.strip().lower()
        key = "sales" if normalized in {"sales", "sales sheet"} else "payment"
        btn = self.print_dialog_tab_button(key)
        panel = self.print_sheets().locator(f"#kw-print-panel-{key}")
        btn.click()
        expect(btn).to_have_attribute("aria-selected", "true", timeout=10_000)
        expect(panel).to_be_visible(timeout=10_000)

    def print_dialog_tab_button(self, key: str) -> Locator:
        return self.print_sheets().locator(f"#kw-print-tab-{key}")

    def close_print_sheets_modal(self) -> None:
        dialog = self.print_sheets_dialog()
        expect(dialog).to_be_visible(timeout=10_000)
        dialog.locator('button[data-dialog-close="kw-print-sheets-dialog"]').last.click()
        expect(dialog).to_be_hidden(timeout=10_000)
        self.wait_for_settled()

    def wait_for_print_qr_ready(self, timeout: int = 20_000) -> None:
        expect(self.print_sheets()).to_have_attribute("data-qr-ready", "true", timeout=timeout)
        self.wait_for_settled()

    def print_qr_images(self) -> Locator:
        return self.print_sheets().locator("img.kw-print-qr-img")

    def assert_offline_print_qr_images(self, *, min_count: int = 1) -> None:
        self.wait_for_print_qr_ready()
        imgs = self.print_qr_images()
        count = imgs.count()
        assert count >= min_count, f"Expected at least {min_count} embedded QR image(s), found {count}"
        for idx in range(count):
            img = imgs.nth(idx)
            src = img.get_attribute("src") or ""
            assert src.startswith("data:image/"), f"Expected inline data:image/ URL, got {src[:60]!r}"
            referrer_policy = img.evaluate("el => el.referrerPolicy")
            assert referrer_policy == "no-referrer", f"Expected no-referrer policy, got {referrer_policy!r}"
            loaded = img.evaluate("el => el.complete && el.naturalWidth > 0")
            assert loaded, f"Embedded QR image {idx} failed to decode"

    def edit_event_dialog(self) -> Locator:
        return self.page.locator("#kw-ss-edit-dialog")

    def edit_event_form(self) -> Locator:
        return self.edit_event_dialog().get_by_test_id("ss-edit-form")

    def open_edit_event_dialog(self, *, event_id: str | None = None, from_event_settings: bool = False) -> Locator:
        if not self.edit_event_dialog().is_visible():
            if from_event_settings:
                btn = self.page.get_by_test_id("ss-edit-event-btn")
            else:
                card = self.event_card(event_id) if event_id is not None else self.event_cards().first
                btn = card.locator('button[data-open-ss-edit-dialog="kw-ss-edit-dialog"]')
            expect(btn).to_be_visible(timeout=15_000)
            btn.click()
        expect(self.edit_event_dialog()).to_be_visible(timeout=10_000)
        return self.edit_event_form()

    def edit_event(
        self,
        *,
        event_id: str | None = None,
        from_event_settings: bool = False,
        location_name: str | None = None,
        address: str | None = None,
        date: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        split_method: str | None = None,
        expect_status: int = 200,
    ) -> Response:
        form = self.open_edit_event_dialog(event_id=event_id, from_event_settings=from_event_settings)
        if location_name is not None:
            form.locator('input[name="locationName"]').fill(location_name)
        if address is not None:
            form.locator('input[name="address"]').fill(address)
        if date is not None:
            form.locator('input[name="date"]').fill(date)
        if start_time is not None:
            form.locator('input[name="startTime"]').fill(start_time)
        if end_time is not None:
            form.locator('input[name="endTime"]').fill(end_time)
        if split_method is not None:
            form.locator('select[name="splitMethod"]').select_option(value=split_method)
        if date is not None or start_time is not None or end_time is not None:
            expect(form.locator('input[name="preserveOriginalWindow"]')).to_have_value("0")
        with self.page.expect_response(
            lambda r: self._is_post_path_suffix(r, "/settings"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Save Changes", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} editing event, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        if expect_status == 200:
            expect(self.edit_event_dialog()).to_be_hidden(timeout=10_000)
        return resp_info.value

    def cancel_event_dialog(self) -> Locator:
        return self.page.locator("#kw-ss-cancel-dialog")

    def cancel_form(self) -> Locator:
        return self.cancel_event_dialog().get_by_test_id("ss-cancel-dialog-form")

    def open_cancel_event_dialog(self, *, event_id: str | None = None, from_event_settings: bool = False) -> Locator:
        if not self.cancel_event_dialog().is_visible():
            if from_event_settings:
                btn = self.page.get_by_test_id("ss-cancel-event-btn")
            else:
                card = self.event_card(event_id) if event_id is not None else self.event_cards().first
                btn = card.locator('button[data-open-ss-cancel-dialog="kw-ss-cancel-dialog"]')
            expect(btn).to_be_visible(timeout=15_000)
            btn.click()
        expect(self.cancel_event_dialog()).to_be_visible(timeout=10_000)
        return self.cancel_form()

    def cancel_event(
        self,
        reason: str | None = None,
        *,
        event_id: str | None = None,
        from_event_settings: bool = False,
        expect_status: int = 200,
    ) -> Response:
        form = self.open_cancel_event_dialog(event_id=event_id, from_event_settings=from_event_settings)
        form.locator('textarea[name="reason"]').fill(reason or "")
        with self.page.expect_response(
            lambda r: self._is_post_path_suffix(r, "/cancel") and "/signups/" not in r.url,
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Cancel Event", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} cancelling event, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        if expect_status == 200:
            expect(self.cancel_event_dialog()).to_be_hidden(timeout=10_000)
        return resp_info.value

    def slot_card(self, slot_id: str) -> Locator:
        return self.page.get_by_test_id(f"ss-slot-{_bare_id(slot_id)}")

    def slot_cards(self) -> Locator:
        return self.page.locator('article[data-testid^="ss-slot-"]')

    def _visible_slot_bare_ids(self) -> list[str]:
        test_ids = self.slot_cards().evaluate_all("els => els.map(el => el.getAttribute('data-testid') || '')")
        prefix = "ss-slot-"
        return [tid[len(prefix) :] for tid in test_ids if tid.startswith(prefix)]

    def slot_card_by_ref(self, slot_ref: str) -> Locator:
        if "SLOT#" in slot_ref or _UUID_RE.match(slot_ref):
            return self.slot_card(slot_ref)
        return self.page.locator('article[data-testid^="ss-slot-"]').filter(
            has=self.page.get_by_text(slot_ref, exact=True)
        )

    def slot_card_by_label(self, label: str) -> Locator:
        return self.slot_card_by_ref(label)

    def slot_dialog(self) -> Locator:
        return self.page.locator("#kw-ss-slot-dialog")

    def slot_dialog_form(self) -> Locator:
        return self.slot_dialog().get_by_test_id("ss-slot-dialog-form")

    def add_slot(
        self,
        start_time: str,
        end_time: str,
        capacity: int = 2,
        *,
        expect_status: int = 200,
    ) -> str:
        before_ids = set(self._visible_slot_bare_ids())
        btn = self.page.get_by_test_id("ss-add-slot-btn")
        expect(btn).to_be_visible(timeout=15_000)
        btn.click()
        expect(self.slot_dialog()).to_be_visible(timeout=10_000)
        form = self.slot_dialog_form()
        expect(form.locator('input[name="label"]')).to_have_count(0)
        form.locator('input[name="startTime"]').fill(start_time)
        form.locator('input[name="endTime"]').fill(end_time)
        form.locator('input[name="capacity"]').fill(str(capacity))
        with self.page.expect_response(
            lambda r: self._is_post_path_suffix(r, "/slots"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Save Slot", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} adding slot, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        if expect_status != 200:
            return ""
        expect(self.slot_dialog()).to_be_hidden(timeout=10_000)
        new_ids = [sid for sid in self._visible_slot_bare_ids() if sid not in before_ids]
        assert len(new_ids) == 1, f"Expected exactly 1 new slot card, found {new_ids}"
        return new_ids[0]

    def edit_slot(
        self,
        slot_id: str,
        *,
        start_time: str | None = None,
        end_time: str | None = None,
        capacity: int | None = None,
        expect_status: int = 200,
    ) -> Response:
        card = self.slot_card(slot_id)
        btn = card.get_by_role("button", name="Edit Slot", exact=True)
        expect(btn).to_be_visible(timeout=15_000)
        btn.click()
        expect(self.slot_dialog()).to_be_visible(timeout=10_000)
        form = self.slot_dialog_form()
        if start_time is not None:
            form.locator('input[name="startTime"]').fill(start_time)
        if end_time is not None:
            form.locator('input[name="endTime"]').fill(end_time)
        if capacity is not None:
            form.locator('input[name="capacity"]').fill(str(capacity))
        with self.page.expect_response(
            lambda r: self._is_post_path_suffix(r, "/slots"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Save Slot", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} editing slot, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        if expect_status == 200:
            expect(self.slot_dialog()).to_be_hidden(timeout=10_000)
        return resp_info.value

    def delete_slot(self, slot_id: str, *, expect_status: int = 200) -> Response:
        card = self.slot_card(slot_id)
        btn = card.get_by_test_id(f"ss-delete-slot-{_bare_id(slot_id)}")
        expect(btn).to_be_visible(timeout=15_000)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/delete") and _url_path(r.url).endswith("/delete"),
            timeout=15_000,
        ) as resp_info:
            btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} deleting slot, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        if expect_status == 200:
            expect(self.slot_card(slot_id)).to_have_count(0, timeout=10_000)
        return resp_info.value

    def generate_slots_dialog(self) -> Locator:
        return self.page.locator("#kw-generate-slots-dialog")

    def generate_slots_form(self) -> Locator:
        return self.generate_slots_dialog().get_by_test_id("ss-generate-slots-form")

    def open_generate_slots_dialog(self) -> Locator:
        if not self.generate_slots_dialog().is_visible():
            btn = self.page.get_by_test_id("ss-generate-slots-btn")
            expect(btn).to_be_visible(timeout=15_000)
            btn.click()
        expect(self.generate_slots_dialog()).to_be_visible(timeout=10_000)
        return self.generate_slots_form()

    def fill_bulk_slot_generator(
        self,
        *,
        start_time: str | None = None,
        end_time: str | None = None,
        duration_preset: str | None = None,
        custom_minutes: int | None = None,
        capacity: int | None = None,
        remainder_mode: str | None = None,
    ) -> Locator:
        form = self.generate_slots_form()
        if start_time is not None:
            form.locator('input[name="startTime"]').fill(start_time)
        if end_time is not None:
            form.locator('input[name="endTime"]').fill(end_time)
        if duration_preset is not None:
            form.locator("#kw-bulk-duration").select_option(value=duration_preset)
        if custom_minutes is not None:
            custom_input = form.locator("#kw-bulk-custom-minutes")
            expect(custom_input).to_be_visible(timeout=10_000)
            custom_input.fill(str(custom_minutes))
        if capacity is not None:
            form.locator('input[name="capacity"]').fill(str(capacity))
        if remainder_mode is not None:
            form.locator(f'input[name="remainderMode"][value="{remainder_mode}"]').check()
        return form

    def generate_bulk_slots(
        self,
        *,
        start_time: str | None = None,
        end_time: str | None = None,
        duration_preset: str | None = None,
        custom_minutes: int | None = None,
        capacity: int | None = None,
        remainder_mode: str | None = None,
        expect_status: int = 200,
    ) -> Response:
        form = self.open_generate_slots_dialog()
        self.fill_bulk_slot_generator(
            start_time=start_time,
            end_time=end_time,
            duration_preset=duration_preset,
            custom_minutes=custom_minutes,
            capacity=capacity,
            remainder_mode=remainder_mode,
        )
        submit_btn = form.get_by_role("button", name="Generate Slots", exact=True)
        expect(submit_btn).to_be_enabled(timeout=10_000)
        with self.page.expect_response(
            lambda r: self._is_post_path_suffix(r, "/slots/bulk"),
            timeout=15_000,
        ) as resp_info:
            submit_btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} generating slots, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        if expect_status == 200:
            expect(self.generate_slots_dialog()).to_be_hidden(timeout=10_000)
        return resp_info.value

    def admin_add_scout(self, slot_ref: str, profile_id: str, *, expect_status: int = 200) -> Response:
        card = self.slot_card_by_ref(slot_ref).first
        expect(card).to_be_visible(timeout=15_000)
        form = card.locator('form[hx-post$="/signups"]')
        form.locator('select[name="profileId"]').select_option(value=profile_id)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/signups"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Sign Up Scout", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} signing up scout, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def cancel_slot_signup(self, slot_ref: str, seller_name: str, *, expect_status: int = 200) -> Response:
        card = self.slot_card_by_ref(slot_ref).first
        expect(card).to_be_visible(timeout=15_000)
        row = card.locator("tbody tr").filter(has=self.page.get_by_role("cell", name=seller_name, exact=True))
        btn = row.get_by_role("button", name="Cancel", exact=True)
        expect(btn).to_be_visible(timeout=10_000)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/signups/") and _url_path(r.url).endswith("/cancel"),
            timeout=15_000,
        ) as resp_info:
            btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} cancelling signup, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def download_ics_from_slot(self, slot_ref: str, seller_name: str) -> bytes:
        card = self.slot_card_by_ref(slot_ref).first
        row = card.locator("tbody tr").filter(has=self.page.get_by_role("cell", name=seller_name, exact=True))
        btn = row.locator("kw-ics-button button[data-ics-download]")
        expect(btn).to_be_visible(timeout=15_000)
        with self.page.expect_download(timeout=15_000) as dl_info:
            btn.click()
        dl_path = dl_info.value.path()
        assert dl_path is not None, "Expected downloaded .ics file path"
        return pathlib.Path(dl_path).read_bytes()

    def work_form(self) -> Locator:
        return self.page.get_by_test_id("ss-work-form")

    def work_total_minutes(self) -> Locator:
        return self.work_form().locator("[data-work-total-minutes]")

    def work_row(self, profile_id: str, slot_id: str) -> Locator:
        return self.page.get_by_test_id(f"work-row-{_bare_id(profile_id)}-{_bare_id(slot_id)}")

    def work_minutes_input(self, profile_id: str, slot_id: str) -> Locator:
        return self.work_row(profile_id, slot_id).locator("input[data-work-minutes-input]")

    def confirm_batch_work_minutes(
        self,
        minutes_by_pair: Mapping[tuple[str, str], int],
        *,
        expected_total: int | None = None,
        expect_status: int = 200,
    ) -> Response:
        form = self.work_form()
        expect(form).to_be_visible(timeout=15_000)
        for (profile_id, slot_id), minutes in minutes_by_pair.items():
            inp = self.work_minutes_input(profile_id, slot_id)
            expect(inp).to_be_visible(timeout=10_000)
            inp.fill(str(minutes))
        if expected_total is not None:
            expect(self.work_total_minutes()).to_have_text(f"Total Confirmed Minutes: {expected_total}", timeout=10_000)
        with self.page.expect_response(
            lambda r: self._is_post_path_suffix(r, "/work"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Save Work Confirmation", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} confirming batch work minutes, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def allocations_form(self) -> Locator:
        return self.page.get_by_test_id("ss-allocations-form")

    def allocation_row(self, product_id: str) -> Locator:
        return self.allocations_form().locator(
            f'tr[data-product-id={_css_attr_value(product_id)}][data-testid="alloc-row-{_bare_id(product_id)}"]'
        )

    def allocation_remaining_input(self, product_id: str) -> Locator:
        return self.allocation_row(product_id).locator('input[name="remainingQty"]')

    def get_allocation_row_metrics(self, product_id: str) -> dict[str, int]:
        row = self.allocation_row(product_id)
        expect(row).to_be_visible(timeout=15_000)
        cells = row.locator("td").all_inner_texts()
        target_val = row.locator('input[name="remainingQty"]').input_value().strip()
        return {
            "sellable": int(cells[1].strip()),
            "assigned_open": int(cells[2].strip()),
            "overage": int(cells[3].strip()),
            "allocated": int(cells[4].strip()),
            "sold": int(cells[5].strip()),
            "remaining": int(cells[6].strip()),
            "target_remaining": int(target_val),
        }

    def set_allocations(
        self,
        quantities_by_product_id: Mapping[str, int],
        *,
        expect_status: int = 200,
    ) -> Response:
        form = self.allocations_form()
        expect(form).to_be_visible(timeout=15_000)
        for product_id, qty in quantities_by_product_id.items():
            self.allocation_remaining_input(product_id).fill(str(qty))
        with self.page.expect_response(
            lambda r: self._is_post_path_suffix(r, "/allocations"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Save Allocations", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} saving allocations, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def allocation_warning(self, code: str = "SEQUENTIAL_OVER_ASSIGNMENT") -> Locator:
        return self.page.get_by_test_id(f"alloc-warning-{code}").first

    def allocation_error(self) -> Locator:
        return self.page.locator('#kw-ss-alloc-error [role="alert"]').first

    def over_assignment_help(self) -> Locator:
        return self.page.locator("details.kw-disclosure").filter(has=self.page.get_by_text("Over-assignment help"))

    def sales_desk(self) -> Locator:
        return self.event_tab_panel().locator("kw-sales-desk")

    def sales_desk_error(self) -> Locator:
        return self.sales_desk().locator('[data-sales-desk-error] [role="alert"]').first

    def sales_desk_total(self) -> str:
        return self.sales_desk().locator("[data-sales-desk-total]").inner_text().strip()

    def we_owe_qty_inputs(self) -> Locator:
        return self.sales_desk().locator('input[data-qty-kind="we-owe"]')

    def set_sale_quantities(self, items: Mapping[str, tuple[int, int]]) -> None:
        desk = self.sales_desk()
        expect(desk).to_be_visible(timeout=15_000)
        for product_id, (immediate_qty, we_owe_qty) in items.items():
            imm_input = desk.locator(f'input[data-product-id={_css_attr_value(product_id)}][data-qty-kind="immediate"]')
            imm_input.fill(str(immediate_qty))
            ow_input = desk.locator(f'input[data-product-id={_css_attr_value(product_id)}][data-qty-kind="we-owe"]')
            if ow_input.count() > 0:
                ow_input.fill(str(we_owe_qty))

    def record_sale(
        self,
        *,
        items: Mapping[str, tuple[int, int]],
        payment_method: str = "Cash",
        other_details: str = "",
        buyer_name: str = "",
        buyer_phone: str = "",
        buyer_email: str = "",
        sale_at_local: str | None = None,
        expect_status: int = 201,
    ) -> Response:
        desk = self.sales_desk()
        expect(desk).to_be_visible(timeout=15_000)
        self.set_sale_quantities(items)
        desk.locator("#kw-sd-payment-method").select_option(value=payment_method)
        if payment_method == "Other" and other_details:
            desk.locator("#kw-sd-other-details").fill(other_details)
        if buyer_name:
            desk.locator("#kw-sd-buyer-name").fill(buyer_name)
        if buyer_phone:
            desk.locator("#kw-sd-buyer-phone").fill(buyer_phone)
        if buyer_email:
            desk.locator("#kw-sd-buyer-email").fill(buyer_email)
        if sale_at_local is not None:
            desk.locator("#kw-sd-sale-at").fill(sale_at_local)
        submit_btn = desk.get_by_role("button", name="Record Sale", exact=True)
        if expect_status < 400:
            with (
                self.page.expect_response(lambda r: self._is_panel_refresh_get(r, "sales"), timeout=20_000),
                self.page.expect_response(
                    lambda r: self._is_post_path_suffix(r, "/sales") and "/void" not in _url_path(r.url),
                    timeout=15_000,
                ) as resp_info,
            ):
                submit_btn.click()
            self.wait_for_settled()
        else:
            with self.page.expect_response(
                lambda r: self._is_post_path_suffix(r, "/sales") and "/void" not in _url_path(r.url),
                timeout=15_000,
            ) as resp_info:
                submit_btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} recording sale, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        return resp_info.value

    def sale_row(self, sale_id: str) -> Locator:
        return self.page.get_by_test_id(f"ss-sale-row-{_bare_id(sale_id)}")

    def sale_rows(self) -> Locator:
        return self.event_tab_panel().locator('tbody tr[data-testid^="ss-sale-row-"]')

    def open_edit_sale(self, sale_id: str) -> Locator:
        row = self.sale_row(sale_id)
        btn = row.locator("button[data-edit-sale]")
        expect(btn).to_be_visible(timeout=15_000)
        btn.click()
        banner = self.sales_desk().locator("[data-edit-banner]")
        expect(banner).to_be_visible(timeout=10_000)
        expect(self.sales_desk().get_by_role("button", name="Update Sale", exact=True)).to_be_visible(timeout=10_000)
        return banner

    def set_correction_reason(self, reason: str) -> None:
        inp = self.sales_desk().get_by_test_id("ss-sale-correction-reason")
        expect(inp).to_be_visible(timeout=10_000)
        inp.fill(reason)

    def edit_sale(
        self,
        sale_id: str,
        *,
        items: Mapping[str, tuple[int, int]] | None = None,
        buyer_name: str | None = None,
        correction_reason: str | None = None,
        expect_status: int = 200,
    ) -> Response:
        self.open_edit_sale(sale_id)
        desk = self.sales_desk()
        if items is not None:
            self.set_sale_quantities(items)
        if buyer_name is not None:
            desk.locator("#kw-sd-buyer-name").fill(buyer_name)
        if correction_reason is not None:
            self.set_correction_reason(correction_reason)

        bare_sale_id = _bare_id(sale_id)

        def update_matcher(r: Response) -> bool:
            return self._is_sale_action(r, "PUT", bare_sale_id, action="")

        submit_btn = desk.get_by_role("button", name="Update Sale", exact=True)
        if expect_status < 400:
            with (
                self.page.expect_response(lambda r: self._is_panel_refresh_get(r, "sales"), timeout=20_000),
                self.page.expect_response(update_matcher, timeout=15_000) as resp_info,
            ):
                submit_btn.click()
            self.wait_for_settled()
        else:
            with self.page.expect_response(update_matcher, timeout=15_000) as resp_info:
                submit_btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} updating sale, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        return resp_info.value

    def open_void_sale(self, sale_id: str) -> Locator:
        row = self.sale_row(sale_id)
        btn = row.locator("button[data-void-sale]")
        expect(btn).to_be_visible(timeout=15_000)
        btn.click()
        confirm_box = self.sales_desk().locator("form[data-void-confirm-box]")
        expect(confirm_box).to_be_visible(timeout=10_000)
        return confirm_box

    def void_sale(
        self,
        sale_id: str,
        *,
        reason: str = "",
        submit_via_enter: bool = False,
        expect_status: int = 200,
    ) -> Response:
        confirm_box = self.open_void_sale(sale_id)
        reason_input = confirm_box.locator("#kw-sd-void-reason")
        expect(reason_input).to_be_visible(timeout=10_000)
        reason_input.fill(reason)

        bare_sale_id = _bare_id(sale_id)

        def void_matcher(r: Response) -> bool:
            return self._is_sale_action(r, "POST", bare_sale_id, action="void")

        if expect_status < 400:
            with (
                self.page.expect_response(lambda r: self._is_panel_refresh_get(r, "sales"), timeout=20_000),
                self.page.expect_response(void_matcher, timeout=15_000) as resp_info,
            ):
                if submit_via_enter:
                    reason_input.press("Enter")
                else:
                    confirm_box.get_by_role("button", name="Confirm Void", exact=True).click()
            self.wait_for_settled()
        else:
            with self.page.expect_response(void_matcher, timeout=15_000) as resp_info:
                if submit_via_enter:
                    reason_input.press("Enter")
                else:
                    confirm_box.get_by_role("button", name="Confirm Void", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} voiding sale, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        return resp_info.value

    def finalization_form(self) -> Locator:
        return self.event_tab_panel().locator("kw-finalization-form")

    def finalization_error(self) -> Locator:
        return self.finalization_form().locator('[data-finalization-error] [role="alert"]').first

    def finalization_warnings(self) -> Locator:
        return self.finalization_form().locator("[data-finalization-warnings]")

    def summary_tiles(self) -> Locator:
        return self.finalization_form().locator(".kw-fin-tile")

    def variance_reason_input(self, product_id: str) -> Locator:
        return self.finalization_form().locator(f"[data-variance-reason-for={_css_attr_value(product_id)}]")

    def set_variance_reason(self, product_id: str, reason: str) -> None:
        inp = self.variance_reason_input(product_id)
        expect(inp).to_be_visible(timeout=10_000)
        inp.fill(reason)

    def set_returns(self, returns_by_product_id: Mapping[str, int]) -> None:
        fin = self.finalization_form()
        expect(fin).to_be_visible(timeout=15_000)
        for product_id, qty in returns_by_product_id.items():
            fin.locator(f"input[data-return-product-id={_css_attr_value(product_id)}]").fill(str(qty))

    def set_cash_reconciliation(
        self,
        *,
        manual_adjustment: str | None = None,
        adjustment_reason: str | None = None,
        actual_cash: str | None = None,
        discrepancy_reason: str | None = None,
    ) -> None:
        fin = self.finalization_form()
        if manual_adjustment is not None:
            fin.locator("#kw-fin-manual-adj").fill(manual_adjustment)
        if adjustment_reason is not None:
            fin.locator("#kw-fin-manual-adj-reason").fill(adjustment_reason)
        if actual_cash is not None:
            fin.locator("#kw-fin-actual-cash").fill(actual_cash)
        if discrepancy_reason is not None:
            fin.locator("#kw-fin-discrepancy-reason").fill(discrepancy_reason)

    def adjusted_expected_cash_text(self) -> str:
        return self.finalization_form().locator("[data-adjusted-expected-cash]").inner_text().strip()

    def cash_discrepancy_text(self) -> str:
        return self.finalization_form().locator("[data-cash-discrepancy]").inner_text().strip()

    def unassigned_cents_text(self) -> str:
        return self.finalization_form().locator("[data-unassigned-cents]").inner_text().strip()

    def set_rounding_cents(self, rounding_by_profile_id: Mapping[str, int]) -> None:
        fin = self.finalization_form()
        for profile_id, cents in rounding_by_profile_id.items():
            fin.locator(f"input[data-rounding-profile-id={_css_attr_value(profile_id)}]").fill(str(cents))

    def scout_final_share_text(self, profile_id: str) -> str:
        return (
            self.finalization_form()
            .locator(f"[data-scout-final-cents={_css_attr_value(profile_id)}]")
            .inner_text()
            .strip()
        )

    def finalize_button(self) -> Locator:
        return self.finalization_form().get_by_role("button", name="Finalize Event", exact=True)

    def finalize_event(self, *, expect_status: int = 200) -> Response:
        btn = self.finalize_button()
        expect(btn).to_be_enabled(timeout=10_000)
        if expect_status < 400:
            with (
                self.page.expect_response(lambda r: self._is_panel_refresh_get(r, "finalization"), timeout=20_000),
                self.page.expect_response(
                    lambda r: self._is_post_path_suffix(r, "/finalize"), timeout=15_000
                ) as resp_info,
            ):
                btn.click()
            self.wait_for_settled()
        else:
            with self.page.expect_response(
                lambda r: self._is_post_path_suffix(r, "/finalize"), timeout=15_000
            ) as resp_info:
                btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} finalizing event, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        return resp_info.value

    def fin_history_row(self, version_number: int) -> Locator:
        return self.page.get_by_test_id(f"ss-fin-row-v{version_number}")

    def approved_snapshot_card(self) -> Locator:
        return self.finalization_form().locator(".kw-snapshot-card")

    def open_reopen_dialog(self) -> Locator:
        dialog = self.page.locator("#kw-reopen-dialog")
        if not dialog.is_visible():
            btn = self.finalization_form().locator("button[data-open-reopen-dialog]")
            expect(btn).to_be_visible(timeout=15_000)
            btn.click()
        expect(dialog).to_be_visible(timeout=10_000)
        return dialog

    def reopen_form(self) -> Locator:
        return self.page.locator("#kw-reopen-dialog form[data-reopen-form]")

    def reopen_event(self, reason: str, *, expect_status: int = 200) -> Response:
        self.open_reopen_dialog()
        form = self.reopen_form()
        form.locator("#kw-reopen-reason").fill(reason)
        submit_btn = form.get_by_role("button", name="Confirm Reopen", exact=True)
        if expect_status < 400:
            with (
                self.page.expect_response(lambda r: self._is_panel_refresh_get(r, "finalization"), timeout=20_000),
                self.page.expect_response(
                    lambda r: self._is_post_path_suffix(r, "/reopen"), timeout=15_000
                ) as resp_info,
            ):
                submit_btn.click()
            self.wait_for_settled()
        else:
            with self.page.expect_response(
                lambda r: self._is_post_path_suffix(r, "/reopen"), timeout=15_000
            ) as resp_info:
                submit_btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} reopening event, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        return resp_info.value

    def we_owe_filter_form(self) -> Locator:
        return self.page.get_by_test_id("we-owe-filter-form")

    def filter_we_owe(self, status: str = "ALL") -> None:
        value = status.upper()
        form = self.we_owe_filter_form()
        expect(form).to_be_visible(timeout=15_000)
        form.locator('select[name="status"]').select_option(value=value)
        with self.page.expect_response(
            lambda r: (
                self._is_method_matching(r, "GET", "/we-owe")
                and _url_path(r.url).endswith("/we-owe")
                and f"status={value}" in r.url
            ),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Filter", exact=True).click()
        assert resp_info.value.status == 200, (
            f"Expected 200 filtering We Owe, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        expect(self.we_owe_filter_form().locator('select[name="status"]')).to_have_value(value, timeout=10_000)

    def we_owe_row(self, we_owe_id: str) -> Locator:
        return self.page.get_by_test_id(f"we-owe-row-{_we_owe_dom_id(we_owe_id)}")

    def we_owe_status_chip(self, we_owe_id: str) -> Locator:
        return self.we_owe_row(we_owe_id).locator(".kw-status-chip").first

    def we_owe_metrics(self, we_owe_id: str) -> dict[str, Any]:
        row = self.we_owe_row(we_owe_id)
        expect(row).to_be_visible(timeout=15_000)
        cells = [cell.strip() for cell in row.locator("td").all_inner_texts()]
        return {
            "original": int(cells[4]),
            "remaining": int(cells[5]),
            "reserved": int(cells[6]),
            "total_value": cells[7],
        }

    def _we_owe_form(self, action: str, we_owe_id: str) -> Locator:
        return self.page.get_by_test_id(f"we-owe-{action}-{_we_owe_dom_id(we_owe_id)}")

    def reserve_we_owe(self, we_owe_id: str, quantity: int, *, expect_status: int = 200) -> Response:
        form = self._we_owe_form("reserve", we_owe_id)
        expect(form).to_be_visible(timeout=15_000)
        form.locator('input[name="quantity"]').fill(str(quantity))
        with self.page.expect_response(
            lambda r: self._is_post_path_suffix(r, "/reserve"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Reserve", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} reserving We Owe, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def release_we_owe(self, we_owe_id: str, quantity: int, *, expect_status: int = 200) -> Response:
        form = self._we_owe_form("release", we_owe_id)
        expect(form).to_be_visible(timeout=15_000)
        form.locator('input[name="quantity"]').fill(str(quantity))
        with self.page.expect_response(
            lambda r: self._is_post_path_suffix(r, "/release"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Release", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} releasing We Owe, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def fulfill_we_owe(
        self,
        we_owe_id: str,
        *,
        source: str,
        quantity: int,
        note: str | None = None,
        expect_status: int = 200,
    ) -> Response:
        form = self._we_owe_form("fulfill", we_owe_id)
        expect(form).to_be_visible(timeout=15_000)
        form.locator('select[name="source"]').select_option(value=source)
        form.locator('input[name="quantity"]').fill(str(quantity))
        if note is not None:
            form.locator('input[name="note"]').fill(note)
        with self.page.expect_response(
            lambda r: self._is_post_path_suffix(r, "/fulfill"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Fulfill", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} fulfilling We Owe, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def we_owe_history(self, we_owe_id: str) -> Locator:
        return self.page.get_by_test_id(f"we-owe-history-{_we_owe_dom_id(we_owe_id)}")

    def hub_root(self) -> Locator:
        return self.page.locator("#kw-show-sells-hub")

    def hub_event_cards(self) -> Locator:
        return self.hub_root().locator('article[data-testid^="hub-event-"]')

    def hub_event_card(self, event_id: str) -> Locator:
        return self.hub_root().get_by_test_id(f"hub-event-{_bare_id(event_id)}")

    def hub_event_availability(self, event_id: str) -> Locator:
        return self.hub_event_card(event_id).get_by_test_id("hub-event-availability")

    def hub_include_past_switch(self) -> Locator:
        return self.page.get_by_test_id("hub-include-past-switch")

    def goto_hub(self, *, include_past: bool = False) -> None:
        path = "/show-sells/past" if include_past else "/show-sells"
        expected_flag = "true" if include_past else "false"
        self.navigate(path)
        expect(self.hub_root()).to_be_visible(timeout=15_000)
        expect(self.hub_root()).to_have_attribute("data-include-past", expected_flag, timeout=15_000)
        self.wait_for_settled()

    def toggle_include_past(self, include_past: bool) -> None:
        expected_path = "/show-sells/past" if include_past else "/show-sells"
        expected_flag = "true" if include_past else "false"
        switch = self.hub_include_past_switch()
        expect(switch).to_be_visible(timeout=10_000)
        if switch.is_checked() != include_past:
            switch.set_checked(include_past)
        self.page.wait_for_url(lambda u: _url_path(u) == expected_path, timeout=15_000)
        expect(self.hub_root()).to_have_attribute("data-include-past", expected_flag, timeout=15_000)
        if include_past:
            expect(self.hub_include_past_switch()).to_be_checked(timeout=10_000)
        else:
            expect(self.hub_include_past_switch()).not_to_be_checked(timeout=10_000)
        self.wait_for_settled()

    def open_hub_event(self, event_id: str) -> None:
        card = self.hub_event_card(event_id)
        expect(card).to_be_visible(timeout=15_000)
        expected_path = f"/show-sells/{_bare_id(event_id)}"
        card.get_by_role("link", name="View Shifts", exact=True).click()
        self.page.wait_for_url(lambda u: _url_path(u) == expected_path, timeout=15_000)
        expect(self.hub_detail_root()).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_hub_detail(self, event_id: str) -> None:
        eid = urllib.parse.quote(_bare_id(event_id), safe="")
        self.navigate(f"/show-sells/{eid}")
        expect(self.hub_detail_root()).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def hub_detail_root(self) -> Locator:
        return self.page.locator("#kw-hub-event-detail")

    def hub_slot_card(self, slot_id: str) -> Locator:
        return self.hub_detail_root().get_by_test_id(f"hub-slot-{_bare_id(slot_id)}")

    def hub_slot_cards(self) -> Locator:
        return self.hub_detail_root().locator('div.kw-slot-card[data-testid^="hub-slot-"]')

    def hub_signup_form(self, slot_id: str) -> Locator:
        return self.hub_slot_card(slot_id).get_by_test_id(f"hub-signup-form-{_bare_id(slot_id)}")

    def hub_signup_btn(self, slot_id: str) -> Locator:
        return self.hub_slot_card(slot_id).get_by_test_id(f"hub-signup-btn-{_bare_id(slot_id)}")

    def hub_scout_row(self, slot_id: str, profile_id: str) -> Locator:
        card = self.hub_slot_card(slot_id)
        ics_match = self.page.locator(f'kw-ics-button[data-profile-id$="{_bare_id(profile_id)}"]')
        return card.locator('div[data-testid^="hub-slot-scout-"]').filter(has=ics_match)

    def _is_hub_write_response(self, response: Response, action: str) -> bool:
        return self._is_method_matching(response, "POST", "/api/ui/show-and-sells/hub/") and _url_path(
            response.url
        ).endswith(f"/{action}")

    def hub_signup_from_form(self, slot_id: str, profile_id: str, *, expect_status: int = 200) -> Response:
        form = self.hub_signup_form(slot_id)
        expect(form).to_be_visible(timeout=15_000)
        form.locator('select[name="profileId"]').select_option(value=profile_id)
        btn = form.get_by_role("button", name="Sign Up", exact=True)
        with self.page.expect_response(
            lambda r: self._is_hub_write_response(r, "signup"),
            timeout=15_000,
        ) as resp_info:
            btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} hub form signup, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        if expect_status == 200:
            expect(self.hub_detail_root()).to_be_visible(timeout=15_000)
        return resp_info.value

    def hub_quick_signup(
        self,
        slot_id: str,
        *,
        expect_name: str | None = None,
        expect_status: int = 200,
    ) -> Response:
        btn = self.hub_signup_btn(slot_id)
        expect(btn).to_be_visible(timeout=15_000)
        if expect_name is not None:
            expect(btn).to_have_text(f"Sign Up {expect_name}", timeout=10_000)
        with self.page.expect_response(
            lambda r: self._is_hub_write_response(r, "signup"),
            timeout=15_000,
        ) as resp_info:
            btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} hub quick signup, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        if expect_status == 200:
            expect(self.hub_detail_root()).to_be_visible(timeout=15_000)
        return resp_info.value

    def hub_cancel_signup(self, slot_id: str, profile_id: str, *, expect_status: int = 200) -> Response:
        row = self.hub_scout_row(slot_id, profile_id)
        expect(row).to_be_visible(timeout=15_000)
        btn = row.get_by_role("button", name="Cancel", exact=True)
        with self.page.expect_response(
            lambda r: self._is_hub_write_response(r, "cancel"),
            timeout=15_000,
        ) as resp_info:
            btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} hub inline cancel, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        if expect_status == 200:
            expect(self.hub_detail_root()).to_be_visible(timeout=15_000)
        return resp_info.value

    def download_ics_from_hub_slot(self, slot_id: str, profile_id: str) -> tuple[str, bytes]:
        row = self.hub_scout_row(slot_id, profile_id)
        expect(row).to_be_visible(timeout=15_000)
        btn = row.locator("kw-ics-button button[data-ics-download]")
        expect(btn).to_be_visible(timeout=15_000)
        with self.page.expect_download(timeout=15_000) as dl_info:
            btn.click()
        dl = dl_info.value
        dl_path = dl.path()
        assert dl_path is not None, "Expected downloaded .ics file path"
        return dl.suggested_filename, pathlib.Path(dl_path).read_bytes()
