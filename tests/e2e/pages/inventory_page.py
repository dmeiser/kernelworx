# cspell:ignore hx kw tablist tabpanel
import re
import time
import urllib.parse
from collections.abc import Callable

from playwright.sync_api import Locator, Page, Response, expect

from .base_page import BasePage


def _css_attr_value(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class InventoryPage(BasePage):
    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def wait_for_settled(self, timeout: int = 15_000) -> None:
        deadline = time.monotonic() + timeout / 1000
        quiet_ms = 0
        while time.monotonic() < deadline:
            busy = self.page.evaluate(
                """() => {
                    const isVisible = (el) => {
                        const style = window.getComputedStyle(el);
                        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
                            return false;
                        }
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    const spinners = Array.from(document.querySelectorAll('[role="progressbar"]')).filter(isVisible).length;
                    const htmxBusy = document.querySelectorAll('.htmx-request, .htmx-settling').length;
                    return spinners + htmxBusy;
                }"""
            )
            if busy == 0:
                quiet_ms += 100
                if quiet_ms >= 200:
                    return
            else:
                quiet_ms = 0
            self.page.wait_for_timeout(100)

    def tablist(self) -> Locator:
        return self.page.locator('[role="tablist"][aria-label="Unit campaign tabs"]')

    def tab_button(self, label: str) -> Locator:
        return self.tablist().get_by_role("tab", name=label, exact=True)

    def tab_panel(self) -> Locator:
        return self.page.locator("#kw-uc-tab-panel")

    def shell_header(self) -> Locator:
        return self.page.locator("#kw-uc-shell-header")

    def wait_for_overview_loaded(self) -> None:
        expect(self.shell_header()).to_be_visible(timeout=15_000)
        expect(self.tab_panel()).to_be_visible(timeout=15_000)
        expect(self.tab_panel().locator('[data-testid="unit-campaign-join-code"]')).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def wait_for_inventory_loaded(self) -> None:
        expect(self.tab_panel().locator("#kw-inventory-positions-heading")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def wait_for_fulfillment_loaded(self) -> None:
        expect(self.tab_panel().locator("#kw-fulfillment-heading")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def _uc_path(self, unit_id: str, unit_campaign_id: str, suffix: str = "") -> str:
        uid = urllib.parse.quote(unit_id, safe="")
        uc_id = urllib.parse.quote(unit_campaign_id, safe="")
        return f"/units/{uid}/campaigns/{uc_id}{suffix}"

    def goto_overview(self, unit_id: str, unit_campaign_id: str) -> None:
        self.navigate(self._uc_path(unit_id, unit_campaign_id))
        self.wait_for_overview_loaded()

    def goto_inventory(self, unit_id: str, unit_campaign_id: str) -> None:
        self.navigate(self._uc_path(unit_id, unit_campaign_id, "/inventory"))
        self.wait_for_inventory_loaded()

    def goto_fulfillment(self, unit_id: str, unit_campaign_id: str) -> None:
        self.navigate(self._uc_path(unit_id, unit_campaign_id, "/fulfillment"))
        self.wait_for_fulfillment_loaded()

    def open_overview_tab(self) -> None:
        tab = self.tab_button("Overview")
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true", timeout=10_000)
        self.wait_for_overview_loaded()

    def open_inventory_tab(self) -> None:
        tab = self.tab_button("Inventory & Custody")
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true", timeout=10_000)
        self.wait_for_inventory_loaded()

    def open_fulfillment_tab(self) -> None:
        tab = self.tab_button("Order Fulfillment")
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true", timeout=10_000)
        self.wait_for_fulfillment_loaded()

    def positions_section(self) -> Locator:
        return self.tab_panel().locator('section[aria-labelledby="kw-inventory-positions-heading"]')

    def product_section(self, product_id: str) -> Locator:
        return self.tab_panel().locator("section").filter(has=self.council_need_physical_locator(product_id))

    def custody_section(self) -> Locator:
        return self.tab_panel().locator('section[aria-labelledby="kw-custody-heading"]')

    def movements_section(self) -> Locator:
        return self.tab_panel().locator('section[aria-labelledby="kw-movements-heading"]')

    def product_version_locator(self, product_id: str) -> Locator:
        return self.product_section(product_id).locator(".kw-unit-table-meta .kw-caption")

    def product_version(self, product_id: str) -> int:
        text = self.product_version_locator(product_id).inner_text().strip()
        match = re.search(r"Version\s+(\d+)", text)
        assert match, f"Expected 'Version N' label for {product_id}, got: {text!r}"
        return int(match.group(1))

    def _is_post_matching(self, response: Response, path_suffix: str) -> bool:
        # Skip transient 401 responses while htmxBridge refreshes the token and retries.
        return response.request.method == "POST" and path_suffix in response.url and response.status != 401

    def _submit_product_mutation(
        self,
        product_id: str,
        expected_path_suffix: str,
        submit_action: Callable[[], None],
    ) -> None:
        prev_version = self.product_version(product_id)
        with self.page.expect_response(
            lambda r: self._is_post_matching(r, expected_path_suffix),
            timeout=15_000,
        ) as resp_info:
            submit_action()
        assert resp_info.value.status == 200, (
            f"Expected 200 for {expected_path_suffix}, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        expect(self.product_version_locator(product_id)).to_have_text(
            f"Version {prev_version + 1}",
            timeout=15_000,
        )
        self.wait_for_settled()

    def record_receipt(self, product_id: str, quantity: int, reason: str = "") -> None:
        form = self.product_section(product_id).locator('form[hx-post$="/receipts"]')
        form.get_by_label("Receipt Quantity").fill(str(quantity))
        if reason:
            form.get_by_label("Reason (optional)").fill(reason)
        self._submit_product_mutation(
            product_id,
            "/receipts",
            lambda: form.get_by_role("button", name="Record Receipt", exact=True).click(),
        )

    def record_adjustment(self, product_id: str, quantity_delta: int, reason: str) -> None:
        form = self.product_section(product_id).locator('form[hx-post$="/adjustments"]')
        form.get_by_label("Adjustment Delta").fill(str(quantity_delta))
        form.get_by_label("Adjustment Reason").fill(reason)
        self._submit_product_mutation(
            product_id,
            "/adjustments",
            lambda: form.get_by_role("button", name="Record Adjustment", exact=True).click(),
        )

    def update_council_on_order(self, product_id: str, council_on_order_qty: int, reason: str = "") -> None:
        form = self.product_section(product_id).locator('form[hx-post$="/council-on-order"]')
        form.get_by_label("Council On Order").fill(str(council_on_order_qty))
        if reason:
            form.get_by_label("Reason (optional)").fill(reason)
        self._submit_product_mutation(
            product_id,
            "/council-on-order",
            lambda: form.get_by_role("button", name="Update On Order", exact=True).click(),
        )

    def issue_custody(self, product_id: str, profile_id: str, quantity: int, reason: str = "") -> None:
        form = self.product_section(product_id).locator('form[hx-post$="/custody/issue"]')
        form.get_by_label("Scout").select_option(value=profile_id)
        form.get_by_label("Issue Quantity").fill(str(quantity))
        if reason:
            form.get_by_label("Reason (optional)").fill(reason)
        self._submit_product_mutation(
            product_id,
            "/custody/issue",
            lambda: form.get_by_role("button", name="Issue Custody", exact=True).click(),
        )

    def return_custody(self, profile_id: str, product_id: str, quantity: int = 1) -> None:
        btn = self.page.get_by_test_id(f"custody-return-btn-{profile_id}-{product_id}")
        expect(btn).to_be_visible(timeout=15_000)
        form = self.custody_section().locator("form").filter(has=btn)
        qty_input = form.locator('input[name="quantity"]')
        if quantity == 1:
            expect(qty_input).to_have_value("1")
        else:
            qty_input.fill(str(quantity))
        self._submit_product_mutation(product_id, "/custody/return", btn.click)

    def _read_testid_int(self, test_id: str) -> int:
        locator = self.page.get_by_test_id(test_id)
        expect(locator).to_be_visible(timeout=15_000)
        return int(locator.inner_text().strip())

    def kernel_physical_qty(self, product_id: str) -> int:
        return self._read_testid_int(f"kernel-physical-{product_id}")

    def with_scout_qty(self, product_id: str) -> int:
        return self._read_testid_int(f"with-scout-{product_id}")

    def total_owned_qty(self, product_id: str) -> int:
        return self._read_testid_int(f"total-owned-{product_id}")

    def council_on_order_qty(self, product_id: str) -> int:
        return self._read_testid_int(f"council-on-order-{product_id}")

    def council_need_physical_locator(self, product_id: str) -> Locator:
        return self.page.get_by_test_id(f"council-need-physical-{product_id}")

    def council_need_after_assignments_locator(self, product_id: str) -> Locator:
        return self.page.get_by_test_id(f"council-need-after-assignments-{product_id}")

    def council_need_physical(self, product_id: str) -> int:
        return self._read_testid_int(f"council-need-physical-{product_id}")

    def council_need_after_assignments(self, product_id: str) -> int:
        return self._read_testid_int(f"council-need-after-assignments-{product_id}")

    def position_row(self, product_id: str) -> Locator:
        by_data = self.positions_section().locator(f"tbody tr[data-product-id={_css_attr_value(product_id)}]")
        fallback = (
            self.positions_section()
            .locator("tbody tr")
            .filter(has=self.page.get_by_test_id(f"kernel-physical-{product_id}"))
        )
        return by_data.or_(fallback).first

    def get_position_metrics(self, product_id: str) -> dict[str, int]:
        row = self.position_row(product_id)
        expect(row).to_be_visible(timeout=15_000)
        cells = row.locator("td").all_inner_texts()
        return {
            "kernel_physical": int(cells[1].strip()),
            "sold_in_possession": int(cells[2].strip()),
            "sellable": int(cells[3].strip()),
            "assigned_open": int(cells[4].strip()),
            "unassigned": int(cells[5].strip()),
            "overage": int(cells[6].strip()),
            "with_scout": int(cells[7].strip()),
            "total_owned": int(cells[8].strip()),
            "council_on_order": int(cells[9].strip()),
            "unfulfilled_orders": int(cells[10].strip()),
            "open_we_owe": int(cells[11].strip()),
        }

    def sellable_kernel_qty(self, product_id: str) -> int:
        return self.get_position_metrics(product_id)["sellable"]

    def get_movement_rows(self) -> list[dict[str, str]]:
        rows = self.movements_section().locator("tbody tr")
        count = rows.count()
        result: list[dict[str, str]] = []
        for idx in range(count):
            cells = [cell.strip() for cell in rows.nth(idx).locator("td").all_inner_texts()]
            result.append(
                {
                    "date": cells[0],
                    "movement": cells[1],
                    "product": cells[2],
                    "delta": cells[3],
                    "actor": cells[4],
                    "reason": cells[5],
                }
            )
        return result

    def order_article(self, order_id: str) -> Locator:
        return (
            self.tab_panel().locator("article").filter(has=self.page.get_by_role("heading", name=order_id, exact=True))
        )

    def order_fulfillment_version(self, order_id: str) -> int:
        subtitle = self.order_article(order_id).locator(".kw-caption.kw-text-muted").first.inner_text().strip()
        match = re.search(r"Version\s+(\d+)", subtitle)
        assert match, f"Expected 'Version N' in order subtitle for {order_id}, got: {subtitle!r}"
        return int(match.group(1))

    def get_order_line_quantities(
        self,
        order_id: str,
        product_name: str,
        *,
        product_id: str | None = None,
    ) -> dict[str, int]:
        article = self.order_article(order_id)
        by_name = (
            article.locator("table")
            .first.locator("tbody tr")
            .filter(has=self.page.get_by_role("cell", name=product_name, exact=True))
        )
        if product_id is not None:
            by_data = article.locator("table").first.locator(f"tbody tr[data-product-id={_css_attr_value(product_id)}]")
            row = by_data.or_(by_name).first
        else:
            row = by_name
        expect(row).to_be_visible(timeout=15_000)
        cells = [cell.strip() for cell in row.locator("td").all_inner_texts()]
        return {
            "ordered": int(cells[1]),
            "fulfilled": int(cells[2]),
            "remaining": int(cells[3]),
        }

    def fulfill_order_line(
        self,
        order_id: str,
        line_item_id: str,
        *,
        source: str,
        quantity: int = 1,
        reason: str = "",
    ) -> None:
        form = self.page.get_by_test_id(f"fulfill-form-{order_id}-{line_item_id}")
        expect(form).to_be_visible(timeout=15_000)
        prev_version = self.order_fulfillment_version(order_id)
        form.locator('select[name="source"]').select_option(value=source)
        form.locator('input[name="quantity"]').fill(str(quantity))
        if reason:
            form.locator('input[name="reason"]').fill(reason)
        with self.page.expect_response(lambda r: self._is_post_matching(r, "/fulfill"), timeout=15_000) as resp_info:
            form.get_by_role("button", name="Fulfill", exact=True).click()
        assert resp_info.value.status == 200, (
            f"Expected 200 for fulfill, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        expect(self.order_article(order_id)).to_contain_text(f"Version {prev_version + 1}", timeout=15_000)
        self.wait_for_settled()

    def fulfillment_row(self, order_id: str, fulfillment_id: str) -> Locator:
        return self.order_article(order_id).locator(f"tbody tr[data-fulfillment-id={_css_attr_value(fulfillment_id)}]")

    def find_fulfillment_id(self, order_id: str, *, source: str) -> str:
        article = self.order_article(order_id)
        by_data = article.locator("tbody tr[data-fulfillment-id]")
        history_rows = by_data if by_data.count() > 0 else article.locator("table").nth(1).locator("tbody tr")
        count = history_rows.count()
        for idx in range(count):
            row = history_rows.nth(idx)
            cells = [cell.strip() for cell in row.locator("td").all_inner_texts()]
            btn = row.locator('button[data-testid^="reverse-btn-"]')
            if len(cells) >= 3 and cells[1] == "FULFILLMENT" and cells[2] == source and btn.count() > 0:
                attr_id = row.get_attribute("data-fulfillment-id")
                if attr_id:
                    return attr_id
                test_id = btn.first.get_attribute("data-testid") or ""
                return test_id.removeprefix("reverse-btn-")
        raise AssertionError(f"No reversible FULFILLMENT row with source={source!r} found for {order_id}")

    def reverse_fulfillment(self, order_id: str, fulfillment_id: str) -> None:
        by_row = self.fulfillment_row(order_id, fulfillment_id).get_by_test_id(f"reverse-btn-{fulfillment_id}")
        btn = by_row.or_(self.page.get_by_test_id(f"reverse-btn-{fulfillment_id}")).first
        expect(btn).to_be_visible(timeout=15_000)
        prev_version = self.order_fulfillment_version(order_id)
        with self.page.expect_response(lambda r: self._is_post_matching(r, "/reverse"), timeout=15_000) as resp_info:
            btn.click()
        assert resp_info.value.status == 200, (
            f"Expected 200 for reverse, got {resp_info.value.status}: {resp_info.value.text()}"
        )
        expect(self.page.get_by_test_id(f"reverse-btn-{fulfillment_id}")).to_have_count(0, timeout=15_000)
        expect(self.order_article(order_id)).to_contain_text(f"Version {prev_version + 1}", timeout=15_000)
        self.wait_for_settled()

    def goto_new_order(self, profile_id: str, campaign_id: str) -> None:
        pid = urllib.parse.quote(profile_id, safe="")
        cid = urllib.parse.quote(campaign_id, safe="")
        self.navigate(f"/scouts/{pid}/campaigns/{cid}/orders/new")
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
        consume_scout_custody: bool = False,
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
        if consume_scout_custody:
            toggle = self.custody_toggle()
            expect(toggle).to_be_visible(timeout=10_000)
            toggle.check()
        editor.get_by_role("button", name="Create Order", exact=True).click()
        expect(self.page.locator("#kw-orders-page")).to_be_visible(timeout=15_000)
        self.wait_for_settled()
