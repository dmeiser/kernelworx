# cspell:ignore hx kw tablist tabpanel testid
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable

from playwright.sync_api import Locator, Page, Response, expect

from .base_page import BasePage
from .units_page import assert_clean_page_url

UC_TABS: dict[str, str] = {
    "stock": "Stock",
    "show-sells": "Show & Sells",
    "custody": "Scout Custody",
    "orders": "Order Fulfillment",
    "credits": "Scout Credits",
    "movements": "Movement History",
    "we-owe": "We Owe",
}

_UC_PANEL_MARKERS: dict[str, str] = {
    "stock": "#kw-stock-heading",
    "show-sells": "#kw-ss-events-heading",
    "custody": "#kw-custody-heading",
    "orders": "#kw-fulfillment-heading",
    "credits": '[data-testid="scout-credits-panel"]',
    "movements": "#kw-movements-heading",
    "we-owe": "#kw-we-owe-heading",
}

_STOCK_DIALOG_IDS: dict[str, str] = {
    "receipt": "kw-stock-receipt-dialog",
    "adjust": "kw-stock-adjust-dialog",
    "on-order": "kw-stock-on-order-dialog",
}

_STOCK_DIALOG_LABELS: dict[str, str] = {
    "receipt": "Record Receipt",
    "adjust": "Adjust Stock",
    "on-order": "Adjust On Order",
}

_STOCK_ERROR_IDS: dict[str, str] = {
    "receipt": "kw-stock-dialog-error-receipt",
    "adjust": "kw-stock-dialog-error-adjust",
    "on-order": "kw-stock-dialog-error-on-order",
}


def _css_attr_value(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _bare_id(value: str) -> str:
    return str(value).split("#")[-1]


def _quote_bare(value: str) -> str:
    return urllib.parse.quote(_bare_id(value), safe="")


class InventoryPage(BasePage):
    def __init__(self, page: Page) -> None:
        super().__init__(page)

    # ------------------------------------------------------------------
    # 7-tab UC shell and clean URLs
    # ------------------------------------------------------------------

    def tablist(self) -> Locator:
        return self.page.locator("#kw-uc-tablist")

    def uc_tab(self, tab_key: str) -> Locator:
        return self.page.locator(f"#kw-uc-tab-{tab_key}")

    def tab_button(self, label: str) -> Locator:
        return self.tablist().get_by_role("tab", name=label, exact=True)

    def tab_panel(self) -> Locator:
        return self.page.locator("#kw-uc-tab-panel")

    def shell_header(self) -> Locator:
        return self.page.locator("#kw-uc-shell-header")

    def we_owe_tab(self) -> Locator:
        return self.uc_tab("we-owe")

    def open_reports_button(self) -> Locator:
        return self.page.locator('[data-testid="open-unit-campaign-reports-button"]')

    def join_invite_header_button(self) -> Locator:
        return self.shell_header().locator('button[data-dialog-open^="kw-join-invite-dialog-"]')

    def assert_clean_url(self, expected_path: str | None = None) -> None:
        assert_clean_page_url(self.page, expected_path)

    def _uc_base_path(self, unit_id: str, unit_campaign_id: str) -> str:
        return f"/units/{_quote_bare(unit_id)}/campaigns/{_quote_bare(unit_campaign_id)}"

    def _uc_tab_path(self, unit_id: str, unit_campaign_id: str, tab_key: str) -> str:
        return f"{self._uc_base_path(unit_id, unit_campaign_id)}/{tab_key}"

    def wait_for_tab_loaded(self, tab_key: str) -> None:
        assert tab_key in UC_TABS, f"Unknown UC tab: {tab_key!r}"
        expect(self.shell_header()).to_be_visible(timeout=15_000)
        expect(self.tablist()).to_be_visible(timeout=15_000)
        expect(self.uc_tab(tab_key)).to_have_attribute("aria-selected", "true", timeout=15_000)
        expect(self.tab_panel().locator(_UC_PANEL_MARKERS[tab_key]).first).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_uc_campaign(self, unit_id: str, unit_campaign_id: str) -> None:
        path = self._uc_base_path(unit_id, unit_campaign_id)
        self.navigate(path)
        self.wait_for_tab_loaded("stock")
        self.assert_clean_url(path)

    def goto_uc_tab(self, unit_id: str, unit_campaign_id: str, tab_key: str) -> None:
        assert tab_key in UC_TABS, f"Unknown UC tab: {tab_key!r}"
        path = self._uc_tab_path(unit_id, unit_campaign_id, tab_key)
        self.navigate(path)
        self.wait_for_tab_loaded(tab_key)
        self.assert_clean_url(path)

    def open_uc_tab(self, tab_key: str) -> None:
        assert tab_key in UC_TABS, f"Unknown UC tab: {tab_key!r}"
        tab = self.uc_tab(tab_key)
        expect(tab).to_be_visible(timeout=15_000)
        expected_path = tab.get_attribute("data-nav") or ""
        assert expected_path, f"UC tab {tab_key!r} missing data-nav attribute"
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true", timeout=10_000)
        self.page.wait_for_url(lambda u: urllib.parse.urlsplit(u).path == expected_path, timeout=15_000)
        self.wait_for_tab_loaded(tab_key)
        self.assert_clean_url(expected_path)

    def _ensure_tab(self, tab_key: str) -> None:
        marker = self.tab_panel().locator(_UC_PANEL_MARKERS[tab_key]).first
        selected = self.uc_tab(tab_key).get_attribute("aria-selected") == "true"
        if marker.is_visible() and selected:
            self.wait_for_settled()
        else:
            self.open_uc_tab(tab_key)

    def goto_stock(self, unit_id: str, unit_campaign_id: str) -> None:
        self.goto_uc_tab(unit_id, unit_campaign_id, "stock")

    def goto_inventory(self, unit_id: str, unit_campaign_id: str) -> None:
        self.goto_stock(unit_id, unit_campaign_id)

    def goto_fulfillment(self, unit_id: str, unit_campaign_id: str) -> None:
        self.goto_uc_tab(unit_id, unit_campaign_id, "orders")

    def wait_for_inventory_loaded(self) -> None:
        self.wait_for_tab_loaded("stock")

    def wait_for_fulfillment_loaded(self) -> None:
        self.wait_for_tab_loaded("orders")

    def open_stock_tab(self) -> None:
        self.open_uc_tab("stock")

    def open_inventory_tab(self) -> None:
        self.open_stock_tab()

    def open_show_sells_tab(self) -> None:
        self.open_uc_tab("show-sells")

    def open_custody_tab(self) -> None:
        self.open_uc_tab("custody")

    def open_fulfillment_tab(self) -> None:
        self.open_uc_tab("orders")

    def open_orders_tab(self) -> None:
        self.open_uc_tab("orders")

    def open_credits_tab(self) -> None:
        self.open_uc_tab("credits")

    def open_movements_tab(self) -> None:
        self.open_uc_tab("movements")

    def open_we_owe_tab(self) -> None:
        self.open_uc_tab("we-owe")

    # ------------------------------------------------------------------
    # Stock table, compact/expanded switch, and stock modals
    # ------------------------------------------------------------------

    def stock_section(self) -> Locator:
        return self.tab_panel().locator('section[aria-labelledby="kw-stock-heading"]')

    def stock_table(self) -> Locator:
        return self.stock_section().locator("table.kw-stock-table")

    def stock_show_all_switch(self) -> Locator:
        return self.page.locator("#kw-stock-show-all")

    def set_stock_expanded(self, expanded: bool) -> None:
        switch = self.stock_show_all_switch()
        expect(switch).to_be_visible(timeout=10_000)
        if expanded:
            switch.check()
            expect(self.stock_table()).to_have_class(re.compile(r"kw-stock-table--expanded"), timeout=10_000)
        else:
            switch.uncheck()
            expect(self.stock_table()).not_to_have_class(re.compile(r"kw-stock-table--expanded"), timeout=10_000)

    def position_row(self, product_id: str) -> Locator:
        return self.stock_table().locator(f"tbody tr[data-product-id={_css_attr_value(product_id)}]")

    def stock_trigger(self, kind: str, product_id: str) -> Locator:
        dialog_id = _STOCK_DIALOG_IDS[kind]
        return self.position_row(product_id).locator(f'button[data-open-stock-dialog="{dialog_id}"]').first

    def _visible_stock_action(self, kind: str, product_id: str) -> Locator:
        label = _STOCK_DIALOG_LABELS[kind]
        return self.position_row(product_id).locator(f'button[aria-label="{label}"]:visible').first

    def product_balance_version(self, product_id: str) -> int:
        trigger = self.stock_trigger("receipt", product_id)
        expect(trigger).to_be_attached(timeout=15_000)
        raw = trigger.get_attribute("data-version")
        assert raw is not None and raw.isdigit(), f"Expected numeric data-version on stock trigger, got {raw!r}"
        return int(raw)

    def stock_dialog(self, kind: str) -> Locator:
        return self.page.locator(f"#{_STOCK_DIALOG_IDS[kind]}")

    def stock_error_slot(self, kind: str) -> Locator:
        return self.page.locator(f"#{_STOCK_ERROR_IDS[kind]}")

    def open_stock_dialog(self, kind: str, product_id: str) -> Locator:
        assert kind in _STOCK_DIALOG_IDS, f"Unknown stock dialog kind: {kind!r}"
        self._ensure_tab("stock")
        expect(self.position_row(product_id)).to_be_attached(timeout=15_000)
        self._visible_stock_action(kind, product_id).click()
        dialog = self.stock_dialog(kind)
        expect(dialog).to_be_visible(timeout=10_000)
        return dialog

    def _is_post_path(self, response: Response, path_ending: str) -> bool:
        path = urllib.parse.urlsplit(response.url).path
        return response.request.method == "POST" and path.endswith(path_ending) and response.status != 401

    def _is_get_path(self, response: Response, path_ending: str) -> bool:
        path = urllib.parse.urlsplit(response.url).path
        return response.request.method == "GET" and path.endswith(path_ending) and response.status != 401

    def submit_stock_dialog(
        self,
        kind: str,
        product_id: str,
        *,
        expect_status: int = 200,
        prev_version: int | None = None,
    ) -> Response:
        dialog = self.stock_dialog(kind)
        path_endings = {"receipt": "/receipts", "adjust": "/adjustments", "on-order": "/council-on-order"}
        submit_btn = dialog.locator('form button[type="submit"]').first
        with self.page.expect_response(
            lambda r: self._is_post_path(r, path_endings[kind]),
            timeout=15_000,
        ) as resp_info:
            submit_btn.click()
        response = resp_info.value
        assert response.status == expect_status, (
            f"Expected {expect_status} for {kind} modal, got {response.status}: {response.text()}"
        )
        if expect_status == 200:
            expect(dialog).to_be_hidden(timeout=15_000)
            if prev_version is not None:
                expect(self.stock_trigger("receipt", product_id)).to_have_attribute(
                    "data-version", str(prev_version + 1), timeout=15_000
                )
        else:
            expect(dialog).to_be_visible(timeout=10_000)
            expect(self.stock_error_slot(kind).get_by_role("alert")).to_be_visible(timeout=10_000)
        self.wait_for_settled()
        return response

    def record_receipt(
        self,
        product_id: str,
        quantity: int,
        reason: str = "",
        *,
        expect_status: int = 200,
    ) -> Response:
        dialog = self.open_stock_dialog("receipt", product_id)
        prev_version = self.product_balance_version(product_id)
        dialog.locator("#kw-stock-receipt-quantity").fill(str(quantity))
        if reason:
            dialog.locator("#kw-stock-receipt-reason").fill(reason)
        return self.submit_stock_dialog("receipt", product_id, expect_status=expect_status, prev_version=prev_version)

    def record_adjustment(
        self,
        product_id: str,
        quantity_delta: int,
        reason: str,
        *,
        expect_status: int = 200,
    ) -> Response:
        dialog = self.open_stock_dialog("adjust", product_id)
        prev_version = self.product_balance_version(product_id)
        dialog.locator("#kw-stock-adjust-delta").fill(str(quantity_delta))
        dialog.locator("#kw-stock-adjust-reason").fill(reason)
        return self.submit_stock_dialog("adjust", product_id, expect_status=expect_status, prev_version=prev_version)

    def adjust_council_on_order(
        self,
        product_id: str,
        quantity_delta: int,
        reason: str = "",
        *,
        expect_status: int = 200,
    ) -> Response:
        dialog = self.open_stock_dialog("on-order", product_id)
        prev_version = self.product_balance_version(product_id)
        dialog.locator("#kw-stock-on-order-delta").fill(str(quantity_delta))
        if reason:
            dialog.locator("#kw-stock-on-order-reason").fill(reason)
        return self.submit_stock_dialog("on-order", product_id, expect_status=expect_status, prev_version=prev_version)

    def update_council_on_order(
        self,
        product_id: str,
        quantity_delta: int,
        reason: str = "",
    ) -> None:
        self.adjust_council_on_order(product_id, quantity_delta, reason)

    def _read_testid_int(self, test_id: str) -> int:
        locator = self.page.get_by_test_id(test_id)
        expect(locator).to_be_attached(timeout=15_000)
        text = (locator.text_content() or "").strip()
        assert text.lstrip("-").isdigit(), f"Expected integer in {test_id}, got {text!r}"
        return int(text)

    def kernel_physical_qty(self, product_id: str) -> int:
        self._ensure_tab("stock")
        return self._read_testid_int(f"kernel-physical-{_bare_id(product_id)}")

    def council_on_order_qty(self, product_id: str) -> int:
        self._ensure_tab("stock")
        return self._read_testid_int(f"council-on-order-{_bare_id(product_id)}")

    def on_hand_qty(self, product_id: str) -> int:
        self._ensure_tab("stock")
        return self._read_testid_int(f"on-hand-{_bare_id(product_id)}")

    def get_position_metrics(self, product_id: str) -> dict[str, int]:
        self._ensure_tab("stock")
        row = self.position_row(product_id)
        expect(row).to_be_attached(timeout=15_000)
        cells = row.locator("td").evaluate_all("els => els.map(el => (el.textContent || '').trim())")
        assert len(cells) == 21, f"Expected 21 stock cells (7 compact + 14 detail), got {len(cells)}: {cells}"
        return {
            "kernel_physical": int(cells[8]),
            "sold_in_possession": int(cells[9]),
            "sellable": int(cells[10]),
            "assigned_open": int(cells[11]),
            "unassigned": int(cells[12]),
            "overage": int(cells[13]),
            "with_scout": int(cells[14]),
            "total_owned": int(cells[15]),
            "council_on_order": int(cells[16]),
            "unfulfilled_orders": int(cells[17]),
        }

    def with_scout_qty(self, product_id: str) -> int:
        return self.get_position_metrics(product_id)["with_scout"]

    def total_owned_qty(self, product_id: str) -> int:
        return self.get_position_metrics(product_id)["total_owned"]

    def sellable_kernel_qty(self, product_id: str) -> int:
        return self.get_position_metrics(product_id)["sellable"]

    def primary_basis_is_physical(self) -> bool:
        self._ensure_tab("stock")
        chip = self.stock_section().locator(".kw-chip").filter(has_text="Primary basis:").first
        text = chip.inner_text().strip()
        if "Physical Stock" in text:
            return True
        assert "After Assignments" in text, f"Unexpected primary basis chip text: {text!r}"
        return False

    def _need_locator(self, product_id: str, *, physical: bool) -> Locator:
        self._ensure_tab("stock")
        cells = self.position_row(product_id).locator("td.kw-stock-col-detail.kw-stock-need-cell")
        physical_first = self.primary_basis_is_physical()
        index = 0 if (physical == physical_first) else 1
        return cells.nth(index)

    def council_need_physical_locator(self, product_id: str) -> Locator:
        return self._need_locator(product_id, physical=True)

    def council_need_after_assignments_locator(self, product_id: str) -> Locator:
        return self._need_locator(product_id, physical=False)

    def _read_locator_int(self, locator: Locator) -> int:
        expect(locator).to_be_attached(timeout=15_000)
        text = (locator.text_content() or "").strip()
        assert text.lstrip("-").isdigit(), f"Expected integer cell text, got {text!r}"
        return int(text)

    def council_need_physical(self, product_id: str) -> int:
        return self._read_locator_int(self.council_need_physical_locator(product_id))

    def council_need_after_assignments(self, product_id: str) -> int:
        return self._read_locator_int(self.council_need_after_assignments_locator(product_id))

    # ------------------------------------------------------------------
    # Scout Custody issue and Scout-grouped batch return
    # ------------------------------------------------------------------

    def custody_section(self) -> Locator:
        return self.tab_panel().locator('section[aria-labelledby="kw-custody-heading"]')

    def removed_custody_banner(self) -> Locator:
        return self.custody_section().locator(".kw-alert-amber")

    def custody_scout_card(self, profile_id: str) -> Locator:
        return self.tab_panel().locator(f"#kw-custody-scout-{_bare_id(profile_id)}")

    def issue_custody_dialog(self) -> Locator:
        return self.page.locator("#kw-issue-custody-dialog")

    def issue_custody_error_slot(self) -> Locator:
        return self.page.locator("#kw-custody-issue-error")

    def _select_by_id_value(self, select: Locator, value: str) -> None:
        options = select.locator("option").evaluate_all("opts => opts.map(o => o.value)")
        bare = _bare_id(value)
        chosen = (
            value
            if value in options
            else next((opt for opt in options if _bare_id(str(opt)) == bare and str(opt)), None)
        )
        assert chosen is not None, f"Option for {value!r} not found among {options}"
        select.select_option(value=str(chosen))

    def open_custody_issue_dialog(self) -> Locator:
        self._ensure_tab("custody")
        trigger = self.custody_section().locator("[data-open-custody-issue-dialog]")
        expect(trigger).to_be_visible(timeout=15_000)
        trigger.click()
        dialog = self.issue_custody_dialog()
        expect(dialog).to_be_visible(timeout=10_000)
        return dialog

    def issue_custody(
        self,
        product_id: str,
        profile_id: str,
        quantity: int,
        reason: str = "",
        *,
        expect_status: int = 200,
    ) -> Response:
        dialog = self.open_custody_issue_dialog()
        scout_select = dialog.locator("#kw-issue-custody-scout")
        prod_select = dialog.locator("#kw-issue-custody-product")
        self._select_by_id_value(scout_select, profile_id)
        self._select_by_id_value(prod_select, product_id)
        chosen_product = prod_select.input_value()
        option_version = prod_select.locator(f"option[value={_css_attr_value(chosen_product)}]").get_attribute(
            "data-version"
        )
        expect(dialog.locator('input[name="expectedBalanceVersion"]')).to_have_value(
            option_version or "", timeout=5_000
        )
        dialog.locator("#kw-issue-custody-quantity").fill(str(quantity))
        if reason:
            dialog.locator("#kw-issue-custody-reason").fill(reason)
        with self.page.expect_response(
            lambda r: self._is_post_path(r, "/custody/issue"),
            timeout=15_000,
        ) as resp_info:
            dialog.locator('form button[type="submit"]').first.click()
        response = resp_info.value
        assert response.status == expect_status, (
            f"Expected {expect_status} for custody issue, got {response.status}: {response.text()}"
        )
        if expect_status == 200:
            expect(dialog).to_be_hidden(timeout=15_000)
        else:
            expect(dialog).to_be_visible(timeout=10_000)
            expect(self.issue_custody_error_slot().get_by_role("alert")).to_be_visible(timeout=10_000)
        self.wait_for_settled()
        return response

    def custody_return_qty_input(self, profile_id: str, product_id: str) -> Locator:
        return self.page.locator(f"#kw-return-qty-{_bare_id(profile_id)}-{_bare_id(product_id)}")

    def custody_return_reason_input(self, profile_id: str) -> Locator:
        return self.page.locator(f"#kw-return-reason-{_bare_id(profile_id)}")

    def custody_return_button(self, profile_id: str) -> Locator:
        return self.tab_panel().get_by_test_id(f"custody-return-btn-{_bare_id(profile_id)}")

    def custody_return_error_slot(self, profile_id: str) -> Locator:
        return self.page.locator(f"#kw-custody-return-error-{_bare_id(profile_id)}")

    def return_custody_batch(
        self,
        profile_id: str,
        quantities: dict[str, int],
        reason: str = "",
        *,
        expect_status: int = 200,
    ) -> Response:
        self._ensure_tab("custody")
        card = self.custody_scout_card(profile_id)
        expect(card).to_be_visible(timeout=15_000)
        heading_text = card.locator("h3").inner_text().strip()
        match = re.search(r"·\s*(\d+)\s+in custody", heading_text)
        assert match, f"Expected Scout custody count heading, got {heading_text!r}"
        before_total = int(match.group(1))
        for product_id, qty in quantities.items():
            self.custody_return_qty_input(profile_id, product_id).fill(str(qty))
        if reason:
            self.custody_return_reason_input(profile_id).fill(reason)
        with self.page.expect_response(
            lambda r: self._is_post_path(r, "/custody/return"),
            timeout=15_000,
        ) as resp_info:
            self.custody_return_button(profile_id).click()
        response = resp_info.value
        assert response.status == expect_status, (
            f"Expected {expect_status} for custody return, got {response.status}: {response.text()}"
        )
        if expect_status == 200:
            remaining = before_total - sum(quantities.values())
            if remaining > 0:
                expect(self.custody_scout_card(profile_id).locator("h3")).to_contain_text(
                    f"· {remaining} in custody", timeout=15_000
                )
            else:
                expect(self.custody_scout_card(profile_id)).to_have_count(0, timeout=15_000)
        else:
            expect(self.custody_return_error_slot(profile_id).get_by_role("alert")).to_be_visible(timeout=10_000)
            expect(self.custody_scout_card(profile_id)).to_be_visible(timeout=10_000)
        self.wait_for_settled()
        return response

    def return_custody(self, profile_id: str, product_id: str, quantity: int = 1) -> None:
        self.return_custody_batch(profile_id, {product_id: quantity})

    # ------------------------------------------------------------------
    # Movement History filters, signed bucket deltas, Load More
    # ------------------------------------------------------------------

    def movements_section(self) -> Locator:
        return self.tab_panel().locator('section[aria-labelledby="kw-movements-heading"]')

    def movements_product_filter(self) -> Locator:
        return self.page.locator("#kw-movements-product-filter")

    def movements_type_filter(self) -> Locator:
        return self.page.locator("#kw-movements-type-filter")

    def movements_table_wrap(self) -> Locator:
        return self.page.locator("#kw-movements-table-wrap")

    def movement_rows_locator(self) -> Locator:
        return self.page.locator("#kw-movements-tbody tr[data-movement-id]")

    def _wait_movements_partial(self, action: Callable[[], None]) -> None:
        with self.page.expect_response(
            lambda r: self._is_get_path(r, "/movements") and "partial=table" in r.url,
            timeout=15_000,
        ) as resp_info:
            action()
        assert resp_info.value.status == 200, f"Movement filter failed: {resp_info.value.text()}"
        self.wait_for_settled()
        self.assert_clean_url()

    def filter_movements(
        self,
        *,
        product_id: str | None = None,
        movement_type: str | None = None,
    ) -> None:
        self._ensure_tab("movements")
        if product_id is not None:
            self._wait_movements_partial(lambda: self.movements_product_filter().select_option(value=product_id))
        if movement_type is not None:
            self._wait_movements_partial(lambda: self.movements_type_filter().select_option(value=movement_type))

    def get_movement_rows(self) -> list[dict[str, str]]:
        self._ensure_tab("movements")
        rows = self.movement_rows_locator()
        count = rows.count()
        result: list[dict[str, str]] = []
        for idx in range(count):
            cells = [cell.strip() for cell in rows.nth(idx).locator("td").all_inner_texts()]
            assert len(cells) == 6, f"Expected 6 movement cells, got {cells}"
            result.append(
                {
                    "date": cells[0],
                    "product": cells[1],
                    "movement": cells[2],
                    "delta": cells[3],
                    "actor": cells[4],
                    "reason": cells[5],
                }
            )
        return result

    def movement_delta_cell_classes(self) -> list[str]:
        self._ensure_tab("movements")
        return (
            self.movement_rows_locator()
            .locator("td:nth-child(4)")
            .evaluate_all("els => els.map(el => el.className || '')")
        )

    def movement_load_more_button(self) -> Locator:
        return self.page.locator("#kw-movements-load-more").get_by_role("button", name="Load More", exact=True)

    def load_more_movements(self, expected_total: int) -> None:
        self._ensure_tab("movements")
        btn = self.movement_load_more_button()
        expect(btn).to_be_visible(timeout=15_000)
        with self.page.expect_response(
            lambda r: self._is_get_path(r, "/movements") and "append=1" in r.url,
            timeout=15_000,
        ) as resp_info:
            btn.click()
        assert resp_info.value.status == 200, f"Load More failed: {resp_info.value.text()}"
        expect(self.movement_rows_locator()).to_have_count(expected_total, timeout=15_000)
        self.wait_for_settled()
        self.assert_clean_url()

    # ------------------------------------------------------------------
    # Scout Credits panel
    # ------------------------------------------------------------------

    def credits_panel(self) -> Locator:
        return self.tab_panel().get_by_test_id("scout-credits-panel")

    def scout_credit_section(self, profile_id: str) -> Locator:
        return self.credits_panel().locator(f'section[aria-labelledby="kw-scout-credit-{_bare_id(profile_id)}"]')

    def credits_footer(self) -> Locator:
        return self.credits_panel().locator(".kw-credits-footer")

    # ------------------------------------------------------------------
    # Order Fulfillment and Reverse modals
    # ------------------------------------------------------------------

    def fulfillment_section(self) -> Locator:
        return self.tab_panel().locator('section[aria-labelledby="kw-fulfillment-heading"]')

    def order_article(self, order_id: str) -> Locator:
        bare = _bare_id(order_id)
        return (
            self.tab_panel()
            .locator(
                f"article[data-order-id={_css_attr_value(order_id)}], "
                f"article[data-order-id$={_css_attr_value('#' + bare)}], "
                f"article[data-order-id={_css_attr_value(bare)}]"
            )
            .first
        )

    def order_fulfillment_version(self, order_id: str) -> int:
        article = self.order_article(order_id)
        expect(article).to_be_visible(timeout=15_000)
        raw = article.locator("button[data-expected-version]").first.get_attribute("data-expected-version")
        assert raw is not None and raw.isdigit(), (
            f"Expected numeric data-expected-version on order {order_id}, got: {raw!r}"
        )
        return int(raw)

    def get_order_line_quantities(
        self,
        order_id: str,
        product_name: str,
        *,
        product_id: str | None = None,
    ) -> dict[str, int]:
        article = self.order_article(order_id)
        if product_id is not None:
            row = article.locator("table").first.locator(f"tbody tr[data-product-id={_css_attr_value(product_id)}]")
        else:
            row = (
                article.locator("table")
                .first.locator("tbody tr")
                .filter(has=self.page.get_by_role("cell", name=product_name, exact=True))
            )
        expect(row).to_be_visible(timeout=15_000)
        cells = [cell.strip() for cell in row.locator("td").all_inner_texts()]
        return {
            "ordered": int(cells[1]),
            "fulfilled": int(cells[2]),
            "remaining": int(cells[3]),
        }

    def fulfill_dialog(self) -> Locator:
        return self.page.locator("#kw-fulfill-line-dialog")

    def fulfill_dialog_error(self) -> Locator:
        return self.page.locator("#kw-fulfill-dialog-error")

    def reverse_dialog(self) -> Locator:
        return self.page.locator("#kw-reverse-fulfillment-dialog")

    def reverse_dialog_error(self) -> Locator:
        return self.page.locator("#kw-reverse-dialog-error")

    def fulfill_button(self, order_id: str, line_item_id: str) -> Locator:
        return self.tab_panel().get_by_test_id(f"fulfill-btn-{_bare_id(order_id)}-{_bare_id(line_item_id)}")

    def open_fulfill_dialog(self, order_id: str, line_item_id: str) -> Locator:
        btn = self.fulfill_button(order_id, line_item_id)
        expect(btn).to_be_visible(timeout=15_000)
        btn.click()
        dialog = self.fulfill_dialog()
        expect(dialog).to_be_visible(timeout=10_000)
        return dialog

    def submit_fulfill_dialog(
        self,
        order_id: str,
        *,
        prev_version: int,
        expect_status: int = 200,
    ) -> Response:
        dialog = self.fulfill_dialog()
        with self.page.expect_response(
            lambda r: (
                r.request.method == "POST"
                and urllib.parse.urlsplit(r.url).path.endswith("/fulfill")
                and r.status != 401
            ),
            timeout=15_000,
        ) as resp_info:
            dialog.locator('form button[type="submit"]').first.click()
        response = resp_info.value
        assert response.status == expect_status, (
            f"Expected {expect_status} for fulfill, got {response.status}: {response.text()}"
        )
        if expect_status == 200:
            expect(dialog).to_be_hidden(timeout=15_000)
            expect(self.order_article(order_id).locator("button[data-expected-version]").first).to_have_attribute(
                "data-expected-version", str(prev_version + 1), timeout=15_000
            )
        else:
            expect(dialog).to_be_visible(timeout=10_000)
            expect(self.fulfill_dialog_error().get_by_role("alert")).to_be_visible(timeout=10_000)
        self.wait_for_settled()
        return response

    def fulfill_order_line(
        self,
        order_id: str,
        line_item_id: str,
        *,
        source: str,
        quantity: int = 1,
        reason: str = "",
        expect_status: int = 200,
    ) -> Response:
        assert source in ("KERNEL_STOCK", "COUNCIL_DIRECT"), (
            f"Manual order fulfillment modal sources must be KERNEL_STOCK or COUNCIL_DIRECT, got {source!r}"
        )
        self._ensure_tab("orders")
        prev_version = self.order_fulfillment_version(order_id)
        dialog = self.open_fulfill_dialog(order_id, line_item_id)
        dialog.locator("#kw-fulfill-source").select_option(value=source)
        dialog.locator("#kw-fulfill-quantity").fill(str(quantity))
        if reason:
            dialog.locator("#kw-fulfill-reason").fill(reason)
        return self.submit_fulfill_dialog(order_id, prev_version=prev_version, expect_status=expect_status)

    def fulfillment_row(self, order_id: str, fulfillment_id: str) -> Locator:
        return self.order_article(order_id).locator(f"tr[data-fulfillment-id={_css_attr_value(fulfillment_id)}]")

    def find_fulfillment_id(self, order_id: str, *, source: str) -> str:
        article = self.order_article(order_id)
        history_rows = article.locator(
            f'tbody tr[data-fulfillment-id][data-record-type="FULFILLMENT"][data-source={_css_attr_value(source)}]'
        )
        count = history_rows.count()
        for idx in range(count):
            row = history_rows.nth(idx)
            if row.locator('button[data-testid^="reverse-btn-"]').count() > 0:
                attr_id = row.get_attribute("data-fulfillment-id")
                assert attr_id, f"Missing data-fulfillment-id attribute on row for {order_id}"
                return attr_id
        raise AssertionError(f"No reversible FULFILLMENT row with source={source!r} found for {order_id}")

    def open_reverse_dialog(self, order_id: str, fulfillment_id: str) -> Locator:
        btn = self.fulfillment_row(order_id, fulfillment_id).get_by_test_id(f"reverse-btn-{fulfillment_id}")
        expect(btn).to_be_visible(timeout=15_000)
        btn.click()
        dialog = self.reverse_dialog()
        expect(dialog).to_be_visible(timeout=10_000)
        return dialog

    def reverse_fulfillment(
        self,
        order_id: str,
        fulfillment_id: str,
        reason: str = "Reversing fulfillment in E2E",
        *,
        expect_status: int = 200,
    ) -> Response:
        self._ensure_tab("orders")
        prev_version = self.order_fulfillment_version(order_id)
        dialog = self.open_reverse_dialog(order_id, fulfillment_id)
        if reason:
            dialog.locator("#kw-reverse-reason").fill(reason)
        with self.page.expect_response(
            lambda r: (
                r.request.method == "POST"
                and urllib.parse.urlsplit(r.url).path.endswith("/reverse")
                and r.status != 401
            ),
            timeout=15_000,
        ) as resp_info:
            dialog.locator('form button[type="submit"]').first.click()
        response = resp_info.value
        assert response.status == expect_status, (
            f"Expected {expect_status} for reverse, got {response.status}: {response.text()}"
        )
        if expect_status == 200:
            expect(dialog).to_be_hidden(timeout=15_000)
            expect(self.page.get_by_test_id(f"reverse-btn-{fulfillment_id}")).to_have_count(0, timeout=15_000)
            expect(self.order_article(order_id).locator("button[data-expected-version]").first).to_have_attribute(
                "data-expected-version", str(prev_version + 1), timeout=15_000
            )
            self.wait_for_settled()
        else:
            expect(dialog).to_be_visible(timeout=10_000)
            expect(self.reverse_dialog_error().get_by_role("alert")).to_be_visible(timeout=10_000)
        return response

    # ------------------------------------------------------------------
    # Scout order editor custody helpers
    # ------------------------------------------------------------------

    def goto_new_order(self, profile_id: str, campaign_id: str) -> None:
        self.navigate(f"/scouts/{_quote_bare(profile_id)}/campaigns/{_quote_bare(campaign_id)}/orders/new")
        expect(self.page.locator("#kw-order-editor-page")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def custody_toggle(self) -> Locator:
        return self.page.get_by_test_id("consume-scout-custody-toggle")

    def custody_card(self) -> Locator:
        return self.page.locator('#kw-order-editor-page .kw-paper:has([data-testid="consume-scout-custody-toggle"])')

    def create_door_to_door_order(
        self,
        *,
        customer_name: str,
        product_id: str,
        quantity: int,
        phone: str = "",
        consume_scout_custody: bool = True,
        expected_total_text: str | None = None,
    ) -> None:
        editor = self.page.locator("#kw-order-editor-page")
        editor.get_by_label("Customer Name").fill(customer_name)
        if phone:
            editor.get_by_label("Phone Number").fill(phone)
        row = editor.locator("tr[data-line-item-row]").first
        row.locator('select[name="productId"]').select_option(value=product_id)
        row.locator('input[name="quantity"]').fill(str(quantity))
        if expected_total_text is not None:
            expect(editor.locator("h6", has_text="Total:")).to_have_text(expected_total_text, timeout=10_000)
        toggle = self.custody_toggle()
        expect(toggle).to_be_visible(timeout=10_000)
        if consume_scout_custody:
            toggle.check()
        else:
            toggle.uncheck()
        editor.get_by_role("button", name="Create Order", exact=True).click()
        expect(self.page.locator("#kw-orders-page")).to_be_visible(timeout=15_000)
        self.wait_for_settled()
