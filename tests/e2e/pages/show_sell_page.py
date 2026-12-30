# cspell:ignore hx kw novalidate referrerpolicy tablist tabpanel testid
from __future__ import annotations

import pathlib
import urllib.parse
from collections.abc import Mapping, Sequence
from typing import Any

from playwright.sync_api import Locator, Page, Response, expect

from .base_page import BasePage


def _css_attr_value(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class ShowSellPage(BasePage):
    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def _is_method_matching(self, response: Response, method: str, path_fragment: str) -> bool:
        # Skip transient 401 responses while htmxBridge refreshes the token and retries.
        return response.request.method == method and path_fragment in response.url and response.status != 401

    def _uc_path(self, unit_id: str, unit_campaign_id: str, suffix: str = "") -> str:
        uid = urllib.parse.quote(unit_id.split("#")[-1], safe="")
        uc_id = urllib.parse.quote(unit_campaign_id.split("#")[-1], safe="")
        return f"/units/{uid}/campaigns/{uc_id}{suffix}"

    def _event_path(self, unit_id: str, unit_campaign_id: str, event_id: str, tab: str = "slots") -> str:
        ev_enc = urllib.parse.quote(event_id.split("#")[-1], safe="")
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

    def create_form(self) -> Locator:
        return self.uc_tab_panel().get_by_test_id("ss-create-form")

    def slots_editor(self, container: Locator) -> Locator:
        return container.locator("[data-ss-slots-editor]")

    def slot_editor_rows(self, container: Locator) -> Locator:
        return self.slots_editor(container).locator("[data-ss-slots-list] [data-ss-slot-row]")

    def add_slot_row(self, container: Locator) -> Locator:
        editor = self.slots_editor(container)
        rows = editor.locator("[data-ss-slots-list] [data-ss-slot-row]")
        before = rows.count()
        editor.locator("[data-ss-add-slot]").click()
        expect(rows).to_have_count(before + 1, timeout=10_000)
        return rows.nth(before)

    def remove_slot_row(self, container: Locator, index: int) -> None:
        editor = self.slots_editor(container)
        rows = editor.locator("[data-ss-slots-list] [data-ss-slot-row]")
        before = rows.count()
        rows.nth(index).locator("[data-ss-remove-slot]").click()
        expect(rows).to_have_count(before - 1, timeout=10_000)

    def event_row(self, event_id: str) -> Locator:
        return self.uc_tab_panel().get_by_test_id(f"ss-event-row-{event_id}")

    def create_event(
        self,
        *,
        location_name: str,
        start_local: str,
        end_local: str,
        slot_label: str,
        slot_start_local: str,
        slot_end_local: str,
        slot_capacity: int = 2,
        extra_slots: Sequence[Mapping[str, Any]] | None = None,
        address: str = "",
        split_method: str = "EQUAL",
        we_owe_enabled: bool = False,
        product_ids: Sequence[str] | None = None,
    ) -> str:
        before_ids = set(self._visible_event_ids())
        form = self.create_form()
        expect(form).to_be_visible(timeout=15_000)
        form.locator('input[name="locationName"]').fill(location_name)
        if address:
            form.locator('input[name="address"]').fill(address)
        form.locator('input[name="startAt"]').fill(start_local)
        form.locator('input[name="endAt"]').fill(end_local)
        form.locator('select[name="splitMethod"]').select_option(value=split_method)
        we_owe_box = form.locator('input[name="weOweEnabled"]')
        if we_owe_enabled:
            we_owe_box.check()
        else:
            we_owe_box.uncheck()
        if product_ids is not None:
            wanted = set(product_ids)
            for box in form.locator('input[name="productIds"]').all():
                val = box.get_attribute("value") or ""
                if val in wanted:
                    box.check()
                else:
                    box.uncheck()
        form.locator('input[name="slotLabel"]').first.fill(slot_label)
        form.locator('input[name="slotStartAt"]').first.fill(slot_start_local)
        form.locator('input[name="slotEndAt"]').first.fill(slot_end_local)
        form.locator('input[name="slotCapacity"]').first.fill(str(slot_capacity))
        for extra in extra_slots or ():
            row = self.add_slot_row(form)
            row.locator('input[name="slotLabel"]').fill(str(extra["label"]))
            row.locator('input[name="slotStartAt"]').fill(str(extra["startLocal"]))
            row.locator('input[name="slotEndAt"]').fill(str(extra["endLocal"]))
            row.locator('input[name="slotCapacity"]').fill(str(extra.get("capacity", 2)))
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/api/ui/show-and-sells/unit-campaigns/"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Create Event", exact=True).click()
        assert resp_info.value.status == 200, (
            f"Expected 200 creating event, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        new_ids = [eid for eid in self._visible_event_ids() if eid not in before_ids]
        assert len(new_ids) == 1, f"Expected exactly 1 new event row for {location_name!r}, found {new_ids}"
        return new_ids[0]

    def _visible_event_ids(self) -> list[str]:
        rows = self.uc_tab_panel().locator('tbody tr[data-testid^="ss-event-row-"]')
        test_ids = rows.evaluate_all("els => els.map(el => el.getAttribute('data-testid') || '')")
        return [tid.removeprefix("ss-event-row-") for tid in test_ids if tid.startswith("ss-event-row-")]

    def open_event_by_id(self, event_id: str) -> None:
        row = self.event_row(event_id)
        expect(row).to_be_visible(timeout=15_000)
        row.get_by_role("link", name="Manage", exact=True).click()
        expect(self.event_shell_header()).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_event(self, unit_id: str, unit_campaign_id: str, event_id: str, tab: str = "slots") -> None:
        self.navigate(self._event_path(unit_id, unit_campaign_id, event_id, tab))
        expect(self.event_shell_header()).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def event_shell_header(self) -> Locator:
        return self.page.locator("#kw-ss-shell-header")

    def event_tab_panel(self) -> Locator:
        return self.page.locator("#kw-ss-tab-panel")

    def event_status_text(self) -> str:
        return self.event_shell_header().locator(".kw-status-chip").first.inner_text().strip()

    def _click_event_tab(self, tab_id: str, expected_locator: Locator) -> None:
        tab = self.page.locator(tab_id)
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true", timeout=10_000)
        expect(expected_locator).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def open_slots_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-slots", self.event_tab_panel().locator("#kw-ss-slots-heading"))

    def open_allocations_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-allocations", self.event_tab_panel().locator("#kw-ss-alloc-heading"))

    def open_sales_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-sales", self.event_tab_panel().locator("kw-sales-desk"))

    def open_print_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-print", self.event_tab_panel().locator("kw-print-sheets"))

    def open_finalization_tab(self) -> None:
        self._click_event_tab("#kw-ss-tab-finalization", self.event_tab_panel().locator("kw-finalization-form"))

    def slot_card(self, slot_id: str) -> Locator:
        return self.event_tab_panel().get_by_test_id(f"ss-slot-{slot_id}")

    def slot_card_by_label(self, label: str) -> Locator:
        return (
            self.event_tab_panel()
            .locator('article[data-testid^="ss-slot-"]')
            .filter(has=self.page.get_by_role("heading", name=label, exact=True))
        )

    def slot_editor_form(self) -> Locator:
        return self.event_tab_panel().get_by_test_id("ss-slot-editor-form")

    def update_existing_slots(self, edits: Sequence[Mapping[str, Any]]) -> Response:
        form = self.slot_editor_form()
        expect(form).to_be_visible(timeout=15_000)
        for idx, edit in enumerate(edits):
            if "label" in edit:
                form.locator('input[name="slotLabel"]').nth(idx).fill(str(edit["label"]))
            if "startAt" in edit:
                form.locator('input[name="slotStartAt"]').nth(idx).fill(str(edit["startAt"]))
            if "endAt" in edit:
                form.locator('input[name="slotEndAt"]').nth(idx).fill(str(edit["endAt"]))
            if "capacity" in edit:
                form.locator('input[name="slotCapacity"]').nth(idx).fill(str(edit["capacity"]))
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/slots") and "/signups" not in r.url,
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Save Slots", exact=True).click()
        self.wait_for_settled()
        return resp_info.value

    def admin_add_scout(self, slot_label: str, profile_id: str, *, expect_status: int = 200) -> Response:
        card = self.slot_card_by_label(slot_label)
        expect(card).to_be_visible(timeout=15_000)
        form = card.locator('form[hx-post$="/signups"]')
        form.locator('select[name="profileId"]').select_option(value=profile_id)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/signups"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Add Scout", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} adding scout, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def confirm_work_minutes(
        self,
        slot_label: str,
        seller_name: str,
        minutes: int,
        *,
        expect_status: int = 200,
    ) -> Response:
        card = self.slot_card_by_label(slot_label)
        expect(card).to_be_visible(timeout=15_000)
        inp = card.get_by_label(f"Actual minutes for {seller_name}", exact=True)
        expect(inp).to_be_visible(timeout=15_000)
        form = card.locator("form").filter(has=self.page.get_by_label(f"Actual minutes for {seller_name}", exact=True))
        inp.fill(str(minutes))
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/work"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Save", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} confirming work minutes, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def download_ics_from_slot(self, slot_label: str, seller_name: str) -> bytes:
        card = self.slot_card_by_label(slot_label)
        row = card.locator("tbody tr").filter(has=self.page.get_by_role("cell", name=seller_name, exact=True))
        btn = row.locator("kw-ics-button button[data-ics-download]")
        expect(btn).to_be_visible(timeout=15_000)
        with self.page.expect_download(timeout=15_000) as dl_info:
            btn.click()
        dl_path = dl_info.value.path()
        assert dl_path is not None, "Expected downloaded .ics file path"
        return pathlib.Path(dl_path).read_bytes()

    def settings_form(self) -> Locator:
        return self.event_tab_panel().get_by_test_id("ss-settings-form")

    def update_settings(
        self,
        *,
        location_name: str | None = None,
        address: str | None = None,
        split_method: str | None = None,
        we_owe_enabled: bool | None = None,
        expect_status: int = 200,
    ) -> Response:
        form = self.settings_form()
        expect(form).to_be_visible(timeout=15_000)
        if location_name is not None:
            form.locator('input[name="locationName"]').fill(location_name)
        if address is not None:
            form.locator('input[name="address"]').fill(address)
        if split_method is not None:
            form.locator('select[name="splitMethod"]').select_option(value=split_method)
        if we_owe_enabled is not None:
            box = form.locator('input[name="weOweEnabled"]')
            if we_owe_enabled:
                box.check()
            else:
                box.uncheck()
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/settings"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Save Settings", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} updating settings, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def cancel_form(self) -> Locator:
        return self.event_tab_panel().get_by_test_id("ss-cancel-form")

    def cancel_event(self, reason: str, *, expect_status: int = 200) -> Response:
        form = self.cancel_form()
        expect(form).to_be_visible(timeout=15_000)
        form.locator('input[name="reason"]').fill(reason)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/cancel"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Cancel Event", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} cancelling event, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def allocations_form(self) -> Locator:
        return self.event_tab_panel().get_by_test_id("ss-allocations-form")

    def allocation_row(self, product_id: str) -> Locator:
        return self.allocations_form().locator(f"tbody tr[data-product-id={_css_attr_value(product_id)}]")

    def get_allocation_row_metrics(self, product_id: str) -> dict[str, int]:
        row = self.allocation_row(product_id)
        expect(row).to_be_visible(timeout=15_000)
        cells = row.locator("td").all_inner_texts()
        allocated_val = row.locator('input[name="allocatedQty"]').input_value().strip()
        return {
            "sellable": int(cells[1].strip()),
            "allocated": int(allocated_val),
            "sold": int(cells[3].strip()),
            "remaining": int(cells[4].strip()),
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
            inp = self.allocation_row(product_id).locator('input[name="allocatedQty"]')
            inp.fill(str(qty))
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/allocations"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Save Allocations", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} saving allocations, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def allocation_warning(self, code: str = "SEQUENTIAL_OVER_ASSIGNMENT") -> Locator:
        return self.event_tab_panel().get_by_test_id(f"alloc-warning-{code}")

    def allocation_error(self) -> Locator:
        return self.event_tab_panel().locator('#kw-ss-alloc-error [role="alert"]')

    def sales_desk(self) -> Locator:
        return self.event_tab_panel().locator("kw-sales-desk")

    def sales_desk_error(self) -> Locator:
        return self.sales_desk().locator('[data-sales-desk-error] [role="alert"]')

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
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/sales") and "/void" not in r.url,
            timeout=15_000,
        ) as resp_info:
            desk.get_by_role("button", name="Record Sale", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} recording sale, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def sale_row(self, sale_id: str) -> Locator:
        return self.event_tab_panel().get_by_test_id(f"ss-sale-row-{sale_id}")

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

    def edit_sale(
        self,
        sale_id: str,
        *,
        items: Mapping[str, tuple[int, int]] | None = None,
        buyer_name: str | None = None,
        expect_status: int = 200,
    ) -> Response:
        self.open_edit_sale(sale_id)
        desk = self.sales_desk()
        if items is not None:
            self.set_sale_quantities(items)
        if buyer_name is not None:
            desk.locator("#kw-sd-buyer-name").fill(buyer_name)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "PUT", f"/sales/{urllib.parse.quote(sale_id, safe='')}"),
            timeout=15_000,
        ) as resp_info:
            desk.get_by_role("button", name="Update Sale", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} updating sale, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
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
        if reason:
            reason_input.fill(reason)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/void"),
            timeout=15_000,
        ) as resp_info:
            if submit_via_enter:
                reason_input.press("Enter")
            else:
                confirm_box.get_by_role("button", name="Confirm Void", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} voiding sale, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def print_sheets(self) -> Locator:
        return self.event_tab_panel().locator("kw-print-sheets")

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

    def finalization_form(self) -> Locator:
        return self.event_tab_panel().locator("kw-finalization-form")

    def finalization_error(self) -> Locator:
        return self.finalization_form().locator('[data-finalization-error] [role="alert"]')

    def finalization_warnings(self) -> Locator:
        return self.finalization_form().locator("[data-finalization-warnings]")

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
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/finalize"),
            timeout=15_000,
        ) as resp_info:
            btn.click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} finalizing event, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def fin_history_row(self, version_number: int) -> Locator:
        return self.event_tab_panel().get_by_test_id(f"ss-fin-row-v{version_number}")

    def reopen_form(self) -> Locator:
        return self.finalization_form().locator("form[data-reopen-form]")

    def reopen_event(self, reason: str, *, expect_status: int = 200) -> Response:
        form = self.reopen_form()
        expect(form).to_be_visible(timeout=15_000)
        form.locator("#kw-reopen-reason").fill(reason)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/reopen"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Reopen Event", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} reopening event, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def we_owe_row(self, we_owe_id: str) -> Locator:
        return self.uc_tab_panel().get_by_test_id(f"we-owe-row-{we_owe_id}")

    def we_owe_metrics(self, we_owe_id: str) -> dict[str, int]:
        row = self.we_owe_row(we_owe_id)
        expect(row).to_be_visible(timeout=15_000)
        cells = [cell.strip() for cell in row.locator("td").all_inner_texts()]
        return {
            "remaining": int(cells[3]),
            "reserved": int(cells[4]),
            "uncovered": int(cells[5]),
            "fulfilled": int(cells[6]),
            "sellable": int(cells[7]),
        }

    def reserve_we_owe(self, we_owe_id: str, quantity: int, *, expect_status: int = 200) -> Response:
        form = self.uc_tab_panel().get_by_test_id(f"we-owe-reserve-{we_owe_id}")
        form.locator('input[name="quantity"]').fill(str(quantity))
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/reserve"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Reserve", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} reserving We Owe, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def release_we_owe(self, we_owe_id: str, quantity: int, *, expect_status: int = 200) -> Response:
        form = self.uc_tab_panel().get_by_test_id(f"we-owe-release-{we_owe_id}")
        form.locator('input[name="quantity"]').fill(str(quantity))
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/release"),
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
        expect_status: int = 200,
    ) -> Response:
        form = self.uc_tab_panel().get_by_test_id(f"we-owe-fulfill-{we_owe_id}")
        form.locator('select[name="source"]').select_option(value=source)
        form.locator('input[name="quantity"]').fill(str(quantity))
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/fulfill"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Fulfill", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} fulfilling We Owe, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def cancel_we_owe(
        self,
        we_owe_id: str,
        *,
        quantity: int,
        reason: str = "",
        expect_status: int = 200,
    ) -> Response:
        form = self.uc_tab_panel().get_by_test_id(f"we-owe-cancel-{we_owe_id}")
        form.locator('input[name="quantity"]').fill(str(quantity))
        if reason:
            form.locator('input[name="reason"]').fill(reason)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/cancel"),
            timeout=15_000,
        ) as resp_info:
            form.get_by_role("button", name="Cancel", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} cancelling We Owe, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def goto_opportunities(self, campaign_id: str) -> None:
        cid = urllib.parse.quote(campaign_id.split("#")[-1], safe="")
        self.navigate(f"/campaigns/{cid}/opportunities")
        expect(self.opportunities_root()).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def opportunities_root(self) -> Locator:
        return self.page.get_by_test_id("ss-opportunities-page")

    def opp_event_card(self, event_id: str) -> Locator:
        return self.opportunities_root().get_by_test_id(f"opp-event-{event_id}")

    def opp_slot_card(self, slot_id: str) -> Locator:
        return self.opportunities_root().get_by_test_id(f"opp-slot-{slot_id}")

    def opp_join_slot(self, slot_id: str, *, expect_status: int = 200) -> Response:
        card = self.opp_slot_card(slot_id)
        expect(card).to_be_visible(timeout=15_000)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/signup"),
            timeout=15_000,
        ) as resp_info:
            card.get_by_role("button", name="Join", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} joining slot, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def opp_leave_slot(self, slot_id: str, *, expect_status: int = 200) -> Response:
        card = self.opp_slot_card(slot_id)
        expect(card).to_be_visible(timeout=15_000)
        with self.page.expect_response(
            lambda r: self._is_method_matching(r, "POST", "/cancel"),
            timeout=15_000,
        ) as resp_info:
            card.get_by_role("button", name="Leave", exact=True).click()
        assert resp_info.value.status == expect_status, (
            f"Expected {expect_status} leaving slot, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        self.wait_for_settled()
        return resp_info.value

    def download_ics_from_opportunity_slot(self, slot_id: str) -> bytes:
        card = self.opp_slot_card(slot_id)
        btn = card.locator("kw-ics-button button[data-ics-download]")
        expect(btn).to_be_visible(timeout=15_000)
        with self.page.expect_download(timeout=15_000) as dl_info:
            btn.click()
        dl_path = dl_info.value.path()
        assert dl_path is not None, "Expected downloaded .ics file path"
        return pathlib.Path(dl_path).read_bytes()
