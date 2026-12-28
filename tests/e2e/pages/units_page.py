# cspell:ignore hx kw
import pathlib
import re
import time
import urllib.parse

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class UnitsPage(BasePage):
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

    def goto_units(self) -> None:
        self.navigate("/units")
        expect(self.page.locator("#kw-units-page")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_unit(self, unit_id: str, *, expect_loaded: bool = True) -> None:
        encoded = urllib.parse.quote(unit_id, safe="")
        self.navigate(f"/units/{encoded}")
        if expect_loaded:
            expect(self.page.locator("#kw-unit-detail-root")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_unit_campaign(self, unit_id: str, unit_campaign_id: str) -> None:
        uid = urllib.parse.quote(unit_id, safe="")
        uc_id = urllib.parse.quote(unit_campaign_id, safe="")
        self.navigate(f"/units/{uid}/campaigns/{uc_id}")
        expect(self.page.locator('[data-testid="unit-campaign-join-code"]')).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_join(self, code: str = "") -> None:
        path = f"/join?code={urllib.parse.quote(code, safe='')}" if code else "/join"
        self.navigate(path)
        expect(self.page.locator("#kw-join-page")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_accept_invite(self) -> None:
        self.navigate("/accept-invite")
        expect(self.page.get_by_label("Invite Code")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def open_create_unit_dialog(self) -> Locator:
        self.page.get_by_role("button", name="Create Unit", exact=True).first.click()
        dialog = self.page.locator("#kw-create-unit-dialog")
        expect(dialog).to_be_visible(timeout=10_000)
        return dialog

    def fill_create_unit_form(
        self,
        dialog: Locator,
        *,
        unit_type: str,
        unit_number: int,
        city: str,
        state: str,
        display_name: str = "",
    ) -> None:
        dialog.get_by_label("Unit Type").select_option(value=unit_type)
        dialog.get_by_label("Unit Number").fill(str(unit_number))
        dialog.get_by_label("City").fill(city)
        dialog.get_by_label("State").select_option(value=state)
        if display_name:
            dialog.get_by_label("Display Name (optional)").fill(display_name)

    def submit_create_unit(
        self,
        unit_type: str,
        unit_number: int,
        city: str,
        state: str,
        *,
        display_name: str = "",
        expect_duplicate: bool = False,
    ) -> Locator | None:
        dialog = self.open_create_unit_dialog()
        self.fill_create_unit_form(
            dialog,
            unit_type=unit_type,
            unit_number=unit_number,
            city=city,
            state=state,
            display_name=display_name,
        )
        dialog.get_by_role("button", name="Create Unit", exact=True).click()
        error_alert = self.page.locator('#kw-create-unit-error [role="alert"]')
        if expect_duplicate:
            expect(error_alert).to_be_visible(timeout=15_000)
            self.wait_for_settled()
            return error_alert
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_settled()
        expect(error_alert).to_have_count(0)
        return None

    def close_create_unit_dialog(self) -> None:
        dialog = self.page.locator("#kw-create-unit-dialog")
        dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_settled()

    def duplicate_confirm_button(self) -> Locator:
        return self.page.locator("#kw-create-unit-error").get_by_role(
            "button", name="Create Separate Unit Anyway", exact=True
        )

    def confirm_duplicate_unit_creation(self) -> None:
        self.duplicate_confirm_button().click()
        expect(self.page.locator("#kw-create-unit-dialog")).to_be_hidden(timeout=15_000)
        self.wait_for_settled()

    def unit_cards(self, filter_text: str | None = None) -> Locator:
        cards = self.page.locator('[data-testid="unit-card"]')
        return cards.filter(has_text=filter_text) if filter_text else cards

    def get_unit_ids(self, filter_text: str | None = None) -> list[str]:
        cards = self.unit_cards(filter_text)
        nav_targets = cards.evaluate_all("els => els.map(el => el.getAttribute('data-nav') || '')")
        return [urllib.parse.unquote(target.removeprefix("/units/")) for target in nav_targets if target]

    def open_unit_card(self, filter_text: str) -> str:
        card = self.unit_cards(filter_text).first
        expect(card).to_be_visible(timeout=15_000)
        data_nav = card.get_attribute("data-nav") or ""
        unit_id = urllib.parse.unquote(data_nav.removeprefix("/units/"))
        card.get_by_role("button", name="Open Unit", exact=True).click()
        expect(self.page.locator("#kw-unit-detail-root")).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        return unit_id

    def admin_section(self) -> Locator:
        return self.page.locator('section[aria-labelledby="kw-unit-admins-heading"]')

    def invites_section(self) -> Locator:
        return self.page.locator('section[aria-labelledby="kw-unit-invites-heading"]')

    def payment_methods_section(self) -> Locator:
        return self.page.locator('section[aria-labelledby="kw-unit-payment-methods-heading"]')

    def campaigns_section(self) -> Locator:
        return self.page.locator('section[aria-labelledby="kw-unit-campaigns-heading"]')

    def admin_row(self, email: str) -> Locator:
        return self.admin_section().get_by_role("row").filter(has_text=email)

    def create_admin_invite(self, expires_in_days: int = 14) -> str:
        section = self.invites_section()
        section.get_by_label("Expires In (days)").fill(str(expires_in_days))
        section.get_by_role("button", name="Create Invite", exact=True).click()
        code_el = section.locator('[data-testid="unit-invite-code"]').first
        expect(section.get_by_role("alert").filter(has_text="New Unit Admin invite code:")).to_be_visible(
            timeout=15_000
        )
        expect(code_el).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        alert_text = section.get_by_role("alert").filter(has_text="New Unit Admin invite code:").inner_text()
        match = re.search(r"New Unit Admin invite code:\s*([A-Z0-9]{16})", alert_text)
        assert match, f"Expected 16-character invite code in alert: {alert_text!r}"
        return match.group(1)

    def payment_method_row(self, name: str) -> Locator:
        return (
            self.payment_methods_section()
            .get_by_role("row")
            .filter(has=self.page.get_by_role("cell", name=name, exact=True))
        )

    def add_payment_method(self, name: str, *, expect_error: bool = False) -> Locator | None:
        section = self.payment_methods_section()
        # Scope to the inline add form so closed rename dialogs with the same label do not collide.
        section.locator("form.kw-unit-inline-form").get_by_label("Payment Method Name").fill(name)
        section.get_by_role("button", name="Add Payment Method", exact=True).click()
        error_alert = self.page.locator('#kw-unit-payment-error [role="alert"]')
        if expect_error:
            expect(error_alert).to_be_visible(timeout=15_000)
            self.wait_for_settled()
            return error_alert
        expect(self.payment_method_row(name).first).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        return None

    def wait_for_image_loaded(self, img: Locator, timeout: int = 15_000) -> None:
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            if bool(img.evaluate("el => el.complete && el.naturalWidth > 0")):
                return
            self.page.wait_for_timeout(100)
        raise AssertionError("Image failed to finish loading with naturalWidth > 0 before timeout")

    def upload_payment_method_qr(self, name: str, file_path: str | pathlib.Path) -> None:
        self.payment_method_row(name).get_by_role("button", name="Upload QR", exact=True).click()
        dialog = self.wait_for_dialog(f"Upload QR Code for {name}", timeout=10_000)
        dialog.get_by_label("Select QR code image").set_input_files(str(file_path))
        expect(dialog.get_by_alt_text("QR code preview")).to_be_visible(timeout=10_000)
        dialog.get_by_role("button", name="Upload", exact=True).click()
        expect(dialog).to_be_hidden(timeout=20_000)
        self.wait_for_settled()
        img = self.payment_method_row(name).get_by_alt_text(f"QR code for {name}")
        expect(img).to_be_visible(timeout=20_000)
        self.wait_for_image_loaded(img, timeout=15_000)

    def create_unit_campaign(
        self,
        campaign_name: str,
        campaign_year: int,
        *,
        catalog_id: str | None = None,
    ) -> str:
        section = self.campaigns_section()
        section.get_by_role("button", name="Create Unit Campaign", exact=True).click()
        dialog = self.page.locator("#kw-create-uc-dialog")
        expect(dialog).to_be_visible(timeout=10_000)
        dialog.get_by_label("Campaign Name").fill(campaign_name)
        dialog.get_by_label("Campaign Year").fill(str(campaign_year))
        catalog_select = dialog.get_by_label("Product Catalog")
        if catalog_id:
            catalog_select.select_option(value=catalog_id)
        else:
            values = catalog_select.locator("option").evaluate_all("opts => opts.map(o => o.value).filter(Boolean)")
            assert values, "No product catalog options available for Unit Campaign creation"
            catalog_select.select_option(value=values[0])
        dialog.get_by_role("button", name="Create Unit Campaign", exact=True).click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_settled()
        heading = f"{campaign_name} ({campaign_year})"
        card = (
            self.campaigns_section()
            .locator("article.kw-unit-card")
            .filter(has=self.page.get_by_role("heading", name=heading, exact=True))
        )
        expect(card.first).to_be_visible(timeout=15_000)
        data_nav = card.first.get_attribute("data-nav") or ""
        return urllib.parse.unquote(data_nav.rsplit("/campaigns/", 1)[-1])

    def open_unit_campaign(self, campaign_name: str, campaign_year: int) -> str:
        heading = f"{campaign_name} ({campaign_year})"
        card = (
            self.campaigns_section()
            .locator("article.kw-unit-card")
            .filter(has=self.page.get_by_role("heading", name=heading, exact=True))
        )
        expect(card.first).to_be_visible(timeout=15_000)
        card.first.get_by_role("button", name="Manage", exact=True).click()
        expect(self.page.locator('[data-testid="unit-campaign-join-code"]')).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        match = re.search(r"/campaigns/([^/?#]+)", self.page.url)
        assert match, f"Expected /units/.../campaigns/{{id}} URL, got: {self.page.url}"
        return urllib.parse.unquote(match.group(1))

    def get_join_code(self) -> str:
        code_el = self.page.locator('[data-testid="unit-campaign-join-code"]')
        expect(code_el).to_be_visible(timeout=15_000)
        return code_el.inner_text().strip()

    def roster_section(self) -> Locator:
        return self.page.locator('section[aria-labelledby="kw-uc-roster-heading"]')

    def roster_row(self, seller_name: str) -> Locator:
        return (
            self.roster_section()
            .get_by_role("row")
            .filter(has=self.page.get_by_role("cell", name=seller_name, exact=True))
        )

    def remove_from_roster(self, seller_name: str) -> None:
        row = self.roster_row(seller_name)
        row.get_by_role("button", name="Remove from Roster", exact=True).click()
        expect(row.get_by_text("REMOVED", exact=True)).to_be_visible(timeout=15_000)
        expect(row.get_by_role("button", name="Remove from Roster", exact=True)).to_have_count(0)
        self.wait_for_settled()

    def memberships_section(self) -> Locator:
        return self.page.locator('section[aria-labelledby="kw-join-memberships-heading"]')

    def campaign_payment_methods_section(self) -> Locator:
        return self.page.locator('section[aria-labelledby="kw-uc-payments-heading"]')

    def lookup_join_code(self, join_code: str) -> None:
        self.page.get_by_label("Join Code").fill(join_code)
        self.page.get_by_role("button", name="Look Up Campaign", exact=True).click()
        expect(self.page.locator("#kw-join-preview-heading")).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def join_scout(
        self,
        join_code: str,
        *,
        seller_name: str | None = None,
        profile_id: str | None = None,
    ) -> None:
        self.goto_join()
        self.lookup_join_code(join_code)
        select = self.page.get_by_label("Scout Profile")
        if profile_id is not None:
            select.select_option(value=profile_id)
        elif seller_name is not None:
            select.select_option(label=seller_name)
        self.page.get_by_role("button", name="Join Unit Campaign", exact=True).click()
        expect(self.page.locator('#kw-join-page [role="alert"]').filter(has_text="Joined ")).to_be_visible(
            timeout=15_000
        )
        self.wait_for_settled()

    def accept_unit_invite(self, invite_code: str) -> Locator:
        self.goto_accept_invite()
        self.page.get_by_label("Invite Code").fill(invite_code)
        self.page.get_by_role("main").get_by_role("button", name="Accept Invite", exact=True).click()
        result_alert = self.page.locator('#kw-accept-invite-result [role="alert"]')
        expect(result_alert).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        return result_alert
