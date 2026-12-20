import json
import time
import urllib.parse
from collections.abc import Callable

from playwright.sync_api import Locator, expect

from .base_page import BasePage

UNAVAILABLE_TITLE = "This order link is not available."

NOINDEX_CONTENT = "noindex"

ACK_PAYMENT_TEXT = (
    "KernelWorx does not collect payment. You are responsible for verifying "
    "that the buyer has actually paid before fulfilling the order."
)
ACK_DISCLOSURE_TEXT = (
    "Buyers will see the QR image you uploaded for any enabled payment method. "
    "Public buyers' name, contact details, and email become visible to people "
    "you share this profile with and appear in unit reports/exports."
)


def _graphql_response_for(operation: str) -> Callable:

    def matches(response) -> bool:
        if "/graphql" not in response.url:
            return False
        body = response.request.post_data or ""
        return operation in body

    return matches


class PublicOrderSettingsPage(BasePage):
    _SETTINGS_SUFFIX: str = "/settings"

    def goto(self, profile_id: str, campaign_id: str) -> None:
        enc_profile = urllib.parse.quote(profile_id, safe="")
        enc_campaign = urllib.parse.quote(campaign_id, safe="")
        self.navigate(f"/scouts/{enc_profile}/campaigns/{enc_campaign}{self._SETTINGS_SUFFIX}")
        self.wait_for_loading()
        expect(self.section_heading()).to_be_visible(timeout=20_000)

    def section_heading(self) -> Locator:
        return self.page.get_by_role("heading", name="Public Orders")

    def share_heading(self) -> Locator:
        return self.page.get_by_role("heading", name="Share Link for")

    def _form_group_after_heading(self, heading: str) -> Locator:
        return self.page.locator("h6", has_text=heading).locator(
            'xpath=following-sibling::*[contains(@class,"MuiFormGroup-root")][1]'
        )

    def ack_checkboxes(self) -> list[Locator]:
        return self._form_group_after_heading("Acknowledgements").get_by_role("checkbox").all()

    def check_ack(self, index: int) -> None:
        self.ack_checkboxes()[index].check()

    def ack_texts(self) -> list[str]:
        group = self._form_group_after_heading("Acknowledgements")
        return [label.inner_text() for label in group.locator("label.MuiFormControlLabel-root").all()]

    def method_checkbox(self, name: str) -> Locator:
        return self._form_group_after_heading("Allowed Payment Methods").get_by_role("checkbox", name=name, exact=True)

    def set_method(self, name: str, checked: bool) -> None:
        box = self.method_checkbox(name)
        if box.is_checked() != checked:
            box.click()

    def method_names(self) -> list[str]:
        group = self._form_group_after_heading("Allowed Payment Methods")
        return [label.inner_text() for label in group.locator("label.MuiFormControlLabel-root").all()]

    def _button(self, name: str) -> Locator:
        return self.page.get_by_role("button", name=name, exact=True)

    def enable_button(self) -> Locator:
        return self._button("Enable")

    def disable_button(self) -> Locator:
        return self._button("Disable")

    def save_button(self) -> Locator:
        return self._button("Save")

    def rotate_button(self) -> Locator:
        return self._button("Rotate Share Token")

    def _await_mutation(self, trigger: Callable[[], None], operation: str) -> None:
        with self.page.expect_response(_graphql_response_for(operation), timeout=30_000) as info:
            trigger()
        payload = info.value.json()
        errors = payload.get("errors") or []
        assert not errors, f"{operation} failed: {errors}"
        self.wait_for_loading()

    def enable(self) -> None:
        self._await_mutation(self.enable_button().click, "updateCampaignPublicOrderSettings")

    def disable(self) -> None:
        self._await_mutation(self.disable_button().click, "updateCampaignPublicOrderSettings")
        expect(self.disable_button()).to_be_disabled(timeout=20_000)

    def save(self) -> None:
        self._await_mutation(self.save_button().click, "updateCampaignPublicOrderSettings")

    def rotate_token(self) -> None:
        self._await_mutation(self.rotate_button().click, "updateCampaignPublicOrderSettings")

    def is_enabled(self) -> bool:
        return self.disable_button().is_enabled()

    def enable_is_enabled(self) -> bool:
        return self.enable_button().is_enabled()

    def cap_notice_text(self) -> str:
        return self.page.locator("h6", has_text="Order Capacity").locator("xpath=following-sibling::*[1]").inner_text()

    def share_url(self) -> str:
        field = self.page.get_by_test_id("share-url")
        if field.count() == 0:
            return ""
        return field.inner_text().strip()

    def share_qr(self) -> Locator:
        return self.page.get_by_test_id("share-qr")

    def copy_share_url(self) -> str:
        self.page.get_by_role("button", name="Copy Link").click()
        expect(self.page.get_by_test_id("copy-copied")).to_be_visible(timeout=10_000)
        self.page.wait_for_timeout(200)
        return str(self.page.evaluate("() => navigator.clipboard.readText()"))

    def grant_clipboard_permissions(self) -> None:
        parsed = urllib.parse.urlparse(self.page.url)
        self.page.context.grant_permissions(
            ["clipboard-read", "clipboard-write"],
            origin=f"{parsed.scheme}://{parsed.netloc}",
        )

    def open_fullscreen_qr(self) -> None:
        self.page.get_by_role("button", name="Fullscreen QR").click()

    def fullscreen_qr(self) -> Locator:
        return self.page.get_by_test_id("fullscreen-share-qr")

    def close_fullscreen_qr(self) -> None:
        self.page.keyboard.press("Escape")
        expect(self.fullscreen_qr()).to_be_hidden(timeout=10_000)

    def wait_for_share_url_differs_from(self, previous: str, timeout: int = 20_000) -> str:
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            current = self.share_url()
            if current and current != previous:
                return current
            self.page.wait_for_timeout(500)
        raise AssertionError(f"Share URL did not change from {previous!r} within {timeout}ms")


class PublicOrderPage(BasePage):
    def goto_share_url(self, share_url: str) -> None:
        self.page.goto(share_url)
        self.wait_for_loading()

    def is_unavailable(self) -> bool:
        return self.page.get_by_text(UNAVAILABLE_TITLE).is_visible()

    def seller_name(self) -> str:
        return self.page.locator("h4").first.inner_text()

    def campaign_name(self) -> str:
        return self.page.locator("h4 ~ p").first.inner_text()

    def product_names(self) -> list[str]:
        return [row.locator("p").first.inner_text() for row in self.page.locator("[data-testid^='product-row-']").all()]

    def product_row_count(self) -> int:
        return self.page.locator("[data-testid^='product-row-']").count()

    def set_quantity(self, product_name: str, quantity: int) -> None:
        self.page.get_by_label(f"Quantity for {product_name}").fill(str(quantity))

    def estimated_total(self) -> str:
        return self.page.get_by_test_id("order-total").inner_text()

    def payment_method_names(self) -> list[str]:
        return self.page.locator("[data-testid^='payment-label-']").all_inner_texts()

    def select_payment_method(self, name: str) -> None:
        self.page.get_by_test_id(f"payment-label-{name}").click()

    def payment_qr_image(self, name: str) -> Locator:
        return self.page.get_by_alt_text(f"Payment QR code for {name}")

    def decoded_payment_link(self) -> Locator:
        return self.page.get_by_test_id("decoded-payment-link")

    def qr_no_link_hint(self) -> Locator:
        return self.page.get_by_test_id("qr-no-link-hint")

    def no_qr_alert(self) -> Locator:
        return self.page.get_by_test_id("payment-no-qr")

    def fill_contact(
        self,
        first_name: str,
        last_name: str,
        phone: str = "",
        email: str = "",
    ) -> None:
        self.page.get_by_label("First name").fill(first_name)
        self.page.get_by_label("Last name").fill(last_name)
        if phone:
            self.page.get_by_label("Phone", exact=True).fill(phone)
        if email:
            self.page.get_by_label("Email (optional)").fill(email)

    def first_name_value(self) -> str:
        return self.page.get_by_label("First name").input_value()

    def submit(self) -> None:
        self.page.get_by_test_id("submit-order").click()

    def no_email_dialog_is_visible(self) -> bool:
        return self.page.get_by_text("You will not receive a confirmation email.").is_visible()

    def no_email_go_back(self) -> None:
        self.page.get_by_test_id("no-email-go-back").click()

    def no_email_continue(self) -> None:
        self.page.get_by_test_id("no-email-continue").click()

    def success_is_visible(self) -> bool:
        return self.page.get_by_test_id("public-order-success").is_visible()

    def order_reference(self) -> str:
        return self.page.get_by_test_id("order-reference").inner_text()

    def receipt_link_href(self) -> str:
        link = self.page.get_by_test_id("receipt-link")
        if link.count() == 0:
            return ""
        return link.get_attribute("href") or ""

    def confirmation_copy(self) -> str:
        return self.page.get_by_test_id("public-order-success").locator(".MuiAlert-message p").inner_text()

    def robots_meta_content(self) -> str:
        return str(self.page.evaluate("() => document.querySelector('meta[name=\"robots\"]')?.content ?? ''"))


class PublicReceiptPage(BasePage):
    def goto_receipt_url(self, receipt_url: str) -> None:
        self.page.goto(receipt_url)
        self.wait_for_loading()

    def is_unavailable(self) -> bool:
        return self.page.get_by_text(UNAVAILABLE_TITLE).is_visible()

    def status_chip_text(self) -> str:
        return self.page.get_by_test_id("receipt-status-chip").inner_text()

    def line_item_count(self) -> int:
        return self.page.locator("table tbody tr").count()

    def total_label(self) -> str:
        return self.page.locator("p", has_text="Total (").first.inner_text()

    def robots_meta_content(self) -> str:
        return str(self.page.evaluate("() => document.querySelector('meta[name=\"robots\"]')?.content ?? ''"))


def parse_graphql_payload(response) -> dict:
    try:
        return json.loads(response.text())
    except ValueError, TypeError:
        return {"raw": response.text()}
