# cspell:ignore hx kw
import pathlib
import re
import time
import urllib.parse

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage

UNIT_DETAIL_TABS: dict[str, str] = {
    "settings": "Settings",
    "access": "Unit Admins & Invites",
    "payments": "Payment Methods",
    "campaigns": "Campaigns",
}

_TAB_PANEL_MARKERS: dict[str, str] = {
    "settings": "#kw-unit-settings-heading",
    "access": "#kw-unit-admins-heading",
    "payments": "#kw-unit-payment-methods-heading",
    "campaigns": "#kw-unit-campaigns-heading",
}

ACCEPT_INVITE_MODE_LABELS: dict[str, str] = {
    "profile": "Scout Share Invite",
    "unit": "Unit Admin Invite",
    "unit-campaign": "Unit Campaign Invite",
}

UC_CAMPAIGN_TABS: dict[str, str] = {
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

_INTERNAL_ID_PREFIXES = ("UNIT#", "UC#", "EVENT#", "CAMPAIGN#", "ORDER#", "PROFILE#", "CATALOG#", "ACCOUNT#", "WE_OWE#")


def _bare_id(value: str) -> str:
    text = str(value)
    return text.split("#", 1)[1] if "#" in text else text


def _seg(value: str) -> str:
    return urllib.parse.quote(_bare_id(value), safe="")


def assert_clean_page_url(page: Page, expected_path: str | None = None) -> None:
    parts = urllib.parse.urlsplit(page.url)
    assert parts.fragment == "" and "#" not in page.url, f"Unexpected URL fragment in {page.url!r}"
    assert "%23" not in page.url.lower(), f"Encoded internal prefix found in {page.url!r}"
    assert parts.query == "", f"Unexpected query string in {page.url!r}"
    decoded_path = urllib.parse.unquote(parts.path)
    for prefix in _INTERNAL_ID_PREFIXES:
        assert prefix not in decoded_path, f"Internal prefix {prefix} leaked into {page.url!r}"
    if expected_path is not None:
        assert parts.path == expected_path, f"Expected path {expected_path!r}, got {parts.path!r}"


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
                    const spinners = Array.from(
                        document.querySelectorAll('[role="progressbar"], .kw-spinner')
                    ).filter(isVisible).length;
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

    def assert_clean_url(self, expected_path: str | None = None) -> None:
        assert_clean_page_url(self.page, expected_path)

    def goto_units(self) -> None:
        self.navigate("/units")
        expect(self.page.locator("#kw-units-page")).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        self.assert_clean_url("/units")

    def goto_unit(self, unit_id: str, *, tab: str = "settings", expect_loaded: bool = True) -> None:
        assert tab in UNIT_DETAIL_TABS, f"Unknown unit detail tab: {tab!r}"
        uid = _seg(unit_id)
        path = f"/units/{uid}/{tab}"
        self.navigate(path)
        if expect_loaded:
            expect(self.page.locator("#kw-unit-detail-root")).to_be_visible(timeout=15_000)
            expect(self.page.locator(f"#kw-unit-tab-{tab}")).to_have_attribute("aria-selected", "true", timeout=15_000)
            expect(self.page.locator(_TAB_PANEL_MARKERS[tab])).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        self.assert_clean_url(path)

    def open_unit_tab(self, tab: str) -> None:
        assert tab in UNIT_DETAIL_TABS, f"Unknown unit detail tab: {tab!r}"
        tab_loc = self.page.locator(f"#kw-unit-tab-{tab}")
        expect(tab_loc).to_be_visible(timeout=15_000)
        expect(tab_loc).to_have_text(UNIT_DETAIL_TABS[tab], timeout=10_000)
        tab_loc.click()
        expect(tab_loc).to_have_attribute("aria-selected", "true", timeout=10_000)
        expect(self.page.locator(_TAB_PANEL_MARKERS[tab])).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        self.assert_clean_url()

    def goto_unit_tab(self, unit_id: str, tab: str) -> None:
        self.goto_unit(unit_id, tab=tab)

    def uc_tab(self, tab_key: str) -> Locator:
        return self.page.locator(f"#kw-uc-tab-{tab_key}")

    def uc_tab_panel(self) -> Locator:
        return self.page.locator("#kw-uc-tab-panel")

    def _uc_base_path(self, unit_id: str, unit_campaign_id: str) -> str:
        return f"/units/{_seg(unit_id)}/campaigns/{_seg(unit_campaign_id)}"

    def wait_for_uc_tab_loaded(self, tab_key: str) -> None:
        assert tab_key in UC_CAMPAIGN_TABS, f"Unknown UC campaign tab: {tab_key!r}"
        expect(self.page.locator("#kw-uc-shell-header")).to_be_visible(timeout=15_000)
        expect(self.page.locator("#kw-uc-tablist")).to_be_visible(timeout=15_000)
        expect(self.uc_tab(tab_key)).to_have_attribute("aria-selected", "true", timeout=15_000)
        expect(self.uc_tab_panel().locator(_UC_PANEL_MARKERS[tab_key]).first).to_be_visible(timeout=15_000)
        self.wait_for_settled()

    def goto_unit_campaign(self, unit_id: str, unit_campaign_id: str, *, tab: str | None = None) -> None:
        assert tab is None or tab in UC_CAMPAIGN_TABS, f"Unknown UC campaign tab: {tab!r}"
        base = self._uc_base_path(unit_id, unit_campaign_id)
        path = f"{base}/{tab}" if tab else base
        active = tab or "stock"
        self.navigate(path)
        self.wait_for_uc_tab_loaded(active)
        self.assert_clean_url(path)

    def open_uc_tab(self, tab_key: str) -> None:
        assert tab_key in UC_CAMPAIGN_TABS, f"Unknown UC campaign tab: {tab_key!r}"
        tab_loc = self.uc_tab(tab_key)
        expect(tab_loc).to_be_visible(timeout=15_000)
        expected_path = tab_loc.get_attribute("data-nav") or ""
        assert expected_path, f"UC tab {tab_key!r} missing data-nav path"
        tab_loc.click()
        expect(tab_loc).to_have_attribute("aria-selected", "true", timeout=10_000)
        self.page.wait_for_url(lambda url: urllib.parse.urlsplit(url).path == expected_path, timeout=15_000)
        self.wait_for_uc_tab_loaded(tab_key)
        self.assert_clean_url(expected_path)

    def goto_join(self, code: str = "") -> None:
        cleaned = code.strip()
        path = f"/join/{urllib.parse.quote(cleaned, safe='')}" if cleaned else "/join"
        self.navigate(path)
        expect(self.page.locator("#kw-join-page")).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        self.assert_clean_url(path)

    def goto_accept_invite(self, mode: str = "profile", code: str = "") -> None:
        assert mode in ACCEPT_INVITE_MODE_LABELS, f"Unknown accept-invite mode: {mode!r}"
        if mode == "profile" and not code:
            path = "/accept-invite"
        else:
            path = f"/accept-invite/{mode}"
            if code:
                path = f"{path}/{urllib.parse.quote(code.strip(), safe='')}"
        self.navigate(path)
        expect(
            self.page.locator('[role="tablist"][aria-label="Invite type"]').get_by_role(
                "tab", name=ACCEPT_INVITE_MODE_LABELS[mode], exact=True
            )
        ).to_have_attribute("aria-selected", "true", timeout=15_000)
        if mode == "unit-campaign":
            expect(self.page.locator("#kw-accept-invite-join-slot #kw-join-code-input")).to_be_visible(timeout=15_000)
            self.wait_for_settled()
        else:
            expect(self.page.locator("#kw-invite-code")).to_be_visible(timeout=15_000)
            self.wait_for_settled()
        self.assert_clean_url(path)

    def open_accept_invite_tab(self, mode: str) -> None:
        assert mode in ACCEPT_INVITE_MODE_LABELS, f"Unknown accept-invite mode: {mode!r}"
        tablist = self.page.locator('[role="tablist"][aria-label="Invite type"]')
        tab = tablist.get_by_role("tab", name=ACCEPT_INVITE_MODE_LABELS[mode], exact=True)
        expect(tab).to_be_visible(timeout=10_000)
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true", timeout=10_000)
        expected_path = f"/accept-invite/{mode}"
        self.page.wait_for_url(lambda url: urllib.parse.urlsplit(url).path == expected_path, timeout=15_000)
        self.wait_for_settled()
        self.assert_clean_url(expected_path)

    def open_create_unit_dialog(self) -> Locator:
        self.page.locator("#kw-main-content").get_by_role("button", name="Create Unit", exact=True).first.click()
        dialog = self.page.locator("#kw-create-unit-dialog")
        expect(dialog).to_be_visible(timeout=10_000)
        unit_type_select = dialog.get_by_label("Unit Type")
        expect(unit_type_select).to_have_value("", timeout=5_000)
        expect(unit_type_select.locator('option[value=""]')).to_have_text(re.compile(r"^Select unit type"))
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
        assert unit_type.strip(), "Create Unit form must select an explicit unitType"
        unit_type_select = dialog.get_by_label("Unit Type")
        unit_type_select.select_option(value=unit_type)
        expect(unit_type_select).to_have_value(unit_type)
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
        expect(self.page.locator("#kw-units-page")).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        expect(error_alert).to_have_count(0)
        self.assert_clean_url("/units")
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
        expect(self.page.locator("#kw-units-page")).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        self.assert_clean_url("/units")

    def unit_cards(self, filter_text: str | None = None) -> Locator:
        cards = self.page.locator('[data-testid="unit-card"]')
        return cards.filter(has_text=filter_text) if filter_text else cards

    def get_unit_ids(self, filter_text: str | None = None) -> list[str]:
        cards = self.unit_cards(filter_text)
        nav_targets = cards.evaluate_all("els => els.map(el => el.getAttribute('data-nav') || '')")
        ids: list[str] = []
        for target in nav_targets:
            parts = urllib.parse.urlsplit(target)
            assert "%23" not in target and not parts.query and not parts.fragment
            ids.append(_bare_id(urllib.parse.unquote(parts.path.removeprefix("/units/"))))
        return ids

    def open_unit_card(self, filter_text: str) -> str:
        card = self.unit_cards(filter_text).first
        expect(card).to_be_visible(timeout=15_000)
        data_nav = card.get_attribute("data-nav") or ""
        expected_path = urllib.parse.urlsplit(data_nav).path
        assert expected_path.startswith("/units/") and "%23" not in data_nav
        unit_id = _bare_id(urllib.parse.unquote(expected_path.removeprefix("/units/")))
        card.get_by_role("button", name="Open Unit", exact=True).click()
        expect(self.page.locator("#kw-unit-detail-root")).to_be_visible(timeout=15_000)
        self.wait_for_settled()
        self.assert_clean_url(expected_path)
        return unit_id

    def settings_section(self) -> Locator:
        return self.page.locator('section[aria-labelledby="kw-unit-settings-heading"]')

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

    def revoke_admin(self, email: str, *, expect_self_redirect: bool = False) -> None:
        row = self.admin_row(email)
        expect(row).to_be_visible(timeout=10_000)
        button = row.locator("button", has_text="Revoke")
        expect(button).to_have_count(1)
        expect(button).to_be_enabled()
        if expect_self_redirect:
            button.click()
            self.page.wait_for_url(
                lambda url: urllib.parse.urlsplit(url).path == "/units",
                timeout=15_000,
            )
            expect(self.page.locator("#kw-units-page")).to_be_visible(timeout=15_000)
            self.wait_for_settled()
            self.assert_clean_url("/units")
            return
        button.click()
        self.wait_for_settled()

    def invite_expiry_input(self) -> Locator:
        return self.invites_section().get_by_label("Expires In (days)", exact=True)

    def pending_invite_row(self, invite_code: str) -> Locator:
        return self.invites_section().get_by_role("row").filter(has_text=invite_code)

    def create_admin_invite(self, expires_in_days: int | None = None) -> str:
        if not self.invites_section().is_visible():
            self.open_unit_tab("access")
        section = self.invites_section()
        expiry = self.invite_expiry_input()
        if expires_in_days is not None:
            expiry.fill(str(expires_in_days))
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
        if not self.payment_methods_section().is_visible():
            self.open_unit_tab("payments")
        section = self.payment_methods_section()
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
        dialog = self.page.locator("dialog[open]").filter(
            has=self.page.get_by_role("heading", name=f"Upload QR Code for {name}", exact=True)
        )
        expect(dialog).to_be_visible(timeout=10_000)
        dialog.get_by_label("Select QR code image").set_input_files(str(file_path))
        expect(dialog.get_by_alt_text("QR code preview")).to_be_visible(timeout=10_000)
        dialog.get_by_role("button", name="Upload", exact=True).click()
        expect(dialog).to_be_hidden(timeout=20_000)
        self.wait_for_settled()
        img = self.payment_method_row(name).get_by_alt_text(f"QR code for {name}")
        expect(img).to_be_visible(timeout=20_000)
        self.wait_for_image_loaded(img, timeout=15_000)

    @staticmethod
    def _unit_campaign_heading(campaign_name: str, campaign_year: int) -> str:
        year_str = str(campaign_year)
        return f"{campaign_name} ({year_str})" if campaign_year and year_str not in campaign_name else campaign_name

    def unit_campaign_card(self, campaign_name: str, campaign_year: int) -> Locator:
        heading = self._unit_campaign_heading(campaign_name, campaign_year)
        return (
            self.campaigns_section()
            .locator('article[data-testid="unit-campaign-card"]')
            .filter(has=self.page.get_by_role("heading", name=heading, exact=True))
        )

    def create_unit_campaign(
        self,
        campaign_name: str,
        campaign_year: int,
        *,
        catalog_id: str | None = None,
    ) -> str:
        if not self.campaigns_section().is_visible():
            self.open_unit_tab("campaigns")
        section = self.campaigns_section()
        section.get_by_role("button", name="Create Unit Campaign", exact=True).click()
        dialog = self.page.locator("#kw-create-uc-dialog")
        expect(dialog).to_be_visible(timeout=10_000)
        dialog.get_by_label("Campaign Name").fill(campaign_name)
        dialog.get_by_label("Campaign Year").fill(str(campaign_year))
        catalog_select = dialog.get_by_label("Product Catalog")
        if catalog_id:
            catalog_select.select_option(value=_bare_id(catalog_id))
        else:
            values = catalog_select.locator("option").evaluate_all("opts => opts.map(o => o.value).filter(Boolean)")
            assert values, "No product catalog options available for Unit Campaign creation"
            catalog_select.select_option(value=values[0])
        dialog.get_by_role("button", name="Create Unit Campaign", exact=True).click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_settled()
        card = self.unit_campaign_card(campaign_name, campaign_year)
        expect(card.first).to_be_visible(timeout=15_000)
        nav_target = card.first.get_by_role("button", name="Open Campaign", exact=True).get_attribute("data-nav") or ""
        assert "%23" not in nav_target and "#" not in nav_target
        match = re.fullmatch(r"/units/([^/?#]+)/campaigns/([^/?#]+)", nav_target)
        assert match, f"Expected prefix-free Open Campaign data-nav, got {nav_target!r}"
        return urllib.parse.unquote(match.group(2))

    def open_unit_campaign(self, campaign_name: str, campaign_year: int) -> str:
        if not self.campaigns_section().is_visible():
            self.open_unit_tab("campaigns")
        card = self.unit_campaign_card(campaign_name, campaign_year)
        expect(card.first).to_be_visible(timeout=15_000)
        card.first.get_by_role("button", name="Open Campaign", exact=True).click()
        self.wait_for_uc_tab_loaded("stock")
        self.assert_clean_url()
        match = re.search(r"/units/([^/?#]+)/campaigns/([^/?#]+)$", urllib.parse.urlsplit(self.page.url).path)
        assert match, f"Expected /units/.../campaigns/{{id}} URL, got: {self.page.url}"
        return urllib.parse.unquote(match.group(2))

    def open_uc_shell_join_invite_dialog(self) -> Locator:
        button = self.page.locator('#kw-uc-shell-header button[data-dialog-open^="kw-join-invite-dialog-"]')
        expect(button).to_be_visible(timeout=15_000)
        button.click()
        dialog = self.page.locator('dialog[id^="kw-join-invite-dialog-"][open]')
        expect(dialog).to_be_visible(timeout=10_000)
        return dialog

    def open_join_invite_dialog(self, campaign_name: str, campaign_year: int) -> Locator:
        if not self.campaigns_section().is_visible():
            self.open_unit_tab("campaigns")
        card = self.unit_campaign_card(campaign_name, campaign_year).first
        expect(card).to_be_visible(timeout=15_000)
        card.get_by_role("button", name="Join Invite", exact=True).click()
        dialog = self.page.get_by_role(
            "dialog",
            name=f"Join Invite — {self._unit_campaign_heading(campaign_name, campaign_year)}",
            exact=True,
        )
        expect(dialog).to_be_visible(timeout=10_000)
        return dialog

    def get_join_code(self) -> str:
        code_el = self.page.locator('[data-testid="unit-campaign-join-code"]').first
        if code_el.is_visible():
            return code_el.inner_text().strip()
        dialog = self.open_uc_shell_join_invite_dialog()
        join_path = dialog.locator("kw-join-qr").get_attribute("data-join-path") or ""
        assert join_path.startswith("/join/") and len(join_path) > len("/join/"), (
            f"Expected /join/<code> data-join-path in UC shell invite dialog, got {join_path!r}"
        )
        dialog.get_by_role("button", name="Close", exact=True).first.click()
        expect(dialog).to_be_hidden(timeout=10_000)
        self.wait_for_settled()
        return join_path.removeprefix("/join/").strip()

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
        button = row.get_by_role("button", name="Remove from Roster", exact=True)
        expect(button).to_be_visible(timeout=10_000)
        hx_delete = button.get_attribute("hx-delete") or ""
        assert "expectedVersion=" in hx_delete, f"Removal must pass expectedVersion: {hx_delete!r}"
        button.click()
        expect(row.get_by_text("Removed", exact=True)).to_be_visible(timeout=15_000)
        expect(row.get_by_role("button", name="Remove from Roster", exact=True)).to_have_count(0)
        self.wait_for_settled()

    def campaign_roster_row(self, campaign_name: str, campaign_year: int, seller_name: str) -> Locator:
        return (
            self.unit_campaign_card(campaign_name, campaign_year)
            .first.get_by_role("row")
            .filter(has=self.page.get_by_role("cell", name=seller_name, exact=True))
        )

    def remove_from_campaign_roster(self, campaign_name: str, campaign_year: int, seller_name: str) -> None:
        row = self.campaign_roster_row(campaign_name, campaign_year, seller_name)
        expect(row).to_be_visible(timeout=10_000)
        button = row.get_by_role("button", name="Remove", exact=True)
        hx_delete = button.get_attribute("hx-delete") or ""
        assert "expectedVersion=" in hx_delete and "context=unit_campaigns" in hx_delete, (
            f"Campaign roster removal must pass expectedVersion and context: {hx_delete!r}"
        )
        button.click()
        expect(row.get_by_text("Removed", exact=True)).to_be_visible(timeout=15_000)
        expect(row.get_by_role("button", name="Remove", exact=True)).to_have_count(0)
        self.wait_for_settled()

    def memberships_section(self) -> Locator:
        return self.page.locator('section[aria-labelledby="kw-join-memberships-heading"]')

    def campaign_payment_methods_section(self) -> Locator:
        return self.page.locator('section[aria-labelledby="kw-uc-payments-heading"]')

    def lookup_join_code(self, join_code: str, *, scope: Locator | None = None) -> None:
        root = scope or self.page
        root.get_by_label("Join Code", exact=True).fill(join_code)
        root.get_by_role("button", name="Look Up Campaign", exact=True).click()
        self.wait_for_settled()
        expect(root.locator("#kw-join-preview-heading")).to_be_visible(timeout=15_000)

    def select_join_profile(
        self,
        *,
        seller_name: str | None = None,
        profile_id: str | None = None,
        scope: Locator | None = None,
    ) -> str:
        root = scope or self.page
        expect(self.page.locator('select[name="campaignId"]')).to_have_count(0)
        select = root.get_by_label("Scout Profile", exact=True)
        expect(select).to_be_visible(timeout=10_000)
        if profile_id is not None:
            value = _bare_id(str(profile_id))
            select.select_option(value=value)
        elif seller_name is not None:
            options = select.locator("option")
            chosen = None
            for i in range(options.count()):
                label = (options.nth(i).inner_text() or "").strip()
                if label.startswith(f"{seller_name} (") and ("(Owner)" in label or "(Shared)" in label):
                    chosen = options.nth(i).get_attribute("value")
                    break
            assert chosen, f"No (Owner)/(Shared) profile option matched {seller_name!r}"
            select.select_option(value=chosen)
            value = chosen
        else:
            raise ValueError("Either seller_name or profile_id is required to select a Scout Profile")
        selected_label = (select.locator("option:checked").inner_text() or "").strip()
        assert "(Owner)" in selected_label or "(Shared)" in selected_label, (
            f"Selected profile option must include (Owner)/(Shared): {selected_label!r}"
        )
        return value

    def submit_join_and_verify(
        self,
        *,
        seller_name: str | None = None,
        profile_id: str | None = None,
        scope: Locator | None = None,
        expected_url_path: str | None = None,
    ) -> Locator:
        root = scope or self.page
        self.select_join_profile(seller_name=seller_name, profile_id=profile_id, scope=root)
        submit = root.locator("form[data-join-submit-form]").get_by_role("button", name="Join Campaign", exact=True)
        expect(submit).to_be_visible(timeout=10_000)
        submit.click()
        success = root.locator('[role="alert"]').filter(has_text="Successfully joined").first
        expect(success).to_be_visible(timeout=15_000)
        success_text = success.inner_text().strip()
        assert success_text.startswith("Successfully joined ") and success_text.endswith("!"), success_text
        view_scouts = root.get_by_role("link", name="View My Scouts", exact=True)
        expect(view_scouts).to_be_visible(timeout=10_000)
        assert view_scouts.get_attribute("data-nav") == "/scouts"
        expect(self.page.locator('select[name="campaignId"]')).to_have_count(0)
        self.wait_for_settled()
        self.assert_clean_url(expected_url_path)
        return success

    def join_scout(
        self,
        join_code: str,
        *,
        seller_name: str | None = None,
        profile_id: str | None = None,
    ) -> Locator:
        self.goto_join(join_code)
        expect(self.page.locator("#kw-join-preview-heading")).to_be_visible(timeout=15_000)
        return self.submit_join_and_verify(
            seller_name=seller_name,
            profile_id=profile_id,
            scope=self.page.locator("#kw-join-page"),
            expected_url_path=f"/join/{join_code}",
        )

    def _submit_accept_invite_code(self, code: str) -> Locator:
        self.page.locator("#kw-invite-code").fill(code)
        self.page.locator("#kw-main-content").get_by_role("button", name="Accept Invite", exact=True).click()
        result = self.page.locator("#kw-accept-invite-result").locator("[data-auto-redirect], [role='alert']").first
        expect(result).to_be_visible(timeout=15_000)
        return result

    def accept_unit_invite(self, invite_code: str) -> Locator:
        self.goto_accept_invite("unit")
        return self._submit_accept_invite_code(invite_code)

    def accept_unit_invite_with_auto_redirect(self, invite_code: str) -> str:
        result = self.accept_unit_invite(invite_code)
        target = result.get_attribute("data-auto-redirect") or ""
        assert re.fullmatch(r"/units/[^/?#]+", target), f"Expected clean unit redirect target, got {target!r}"
        assert result.get_attribute("data-redirect-after-ms") == "2000"
        expected_uuid = target.removeprefix("/units/")
        self.page.wait_for_url(
            lambda url: urllib.parse.urlsplit(url).path == target,
            timeout=15_000,
        )
        self.wait_for_settled()
        self.assert_clean_url(target)
        return expected_uuid

    def accept_profile_invite(self, invite_code: str) -> Locator:
        self.goto_accept_invite("profile")
        return self._submit_accept_invite_code(invite_code)
