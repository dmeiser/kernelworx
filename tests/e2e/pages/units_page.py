"""Units page object — scout unit list, detail tabs, invites, campaigns, payment methods (UI only)."""

import pathlib
import time
import urllib.parse
from collections.abc import Callable

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage

# Bounded waits (milliseconds / seconds) shared by the settle helpers below.
_ALERT_TIMEOUT_MS: int = 15_000
_DIALOG_TIMEOUT_MS: int = 10_000
_ROW_TIMEOUT_MS: int = 10_000
_UPLOAD_TIMEOUT_MS: int = 20_000
_MUTATION_TIMEOUT_MS: int = 15_000
_CREATE_SETTLE_TIMEOUT_S: float = 15.0
_SETTLE_TIMEOUT_S: float = 15.0
_REFETCH_TIMEOUT_S: float = 20.0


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


class UnitsPage(BasePage):
    """Page object for the ``/units`` route and its ``/units/:unitId`` detail page.

    The list page (``UnitsPage.tsx``) renders one ``div.MuiCard-root`` card per
    unit (``UnitCard.tsx``): an ``h3`` display name (or the ``"Type Number"``
    fallback), a ``body2`` identity line ``"{unitType} {unitNumber} · {city},
    {state}"``, an admin-count chip, an optional latest-campaign block, and a
    vertical stack of direct actions — *View Latest Campaign* (rendered only
    when the unit holds at least one campaign), *View All Campaigns*, and
    *Unit Settings*.  The detail page (``UnitDetailPage.tsx``) renders four
    MUI tabs — Settings, Unit Admins & Invites, Payment Methods, Campaigns —
    each a section component.

    Selector notes:

    * Cards are targeted by scoping to ``div.MuiCard-root`` filtered by the
      card's ``h3`` title (the same pattern as
      :mod:`tests.e2e.pages.payment_page`).
    * MUI ``Typography`` maps its variant to a tag: ``body1``/``body2``
      render a ``<p>`` (``body1`` is the variant-less default), ``subtitle1``
      / ``subtitle2`` an ``<h6>``, and ``caption`` a ``<span>``; the ``h1``-
      ``h6`` variants render their heading tag (``UnitCard``'s title pins
      ``component="h3"``).  The invite code and campaign header rows are
      therefore ``p``/``h6`` text nodes; row-level actions are reached
      through ``xpath=ancestor::div[1]`` from the row's action button.
    * MUI ``Alert`` severity classes carry the severity (``error`` ->
      ``MuiAlert-standardError``); every Alert has ``role="alert"``.
    * The payment-methods section reuses the account page's
      :class:`~tests.e2e.pages.payment_page.PaymentPage` dialogs and card, but
      the delete confirmation is a *Deactivate* ``ConfirmDialog``.
    """

    PATH: str = "/units"

    # Detail-page tab labels (UnitDetailPage.tsx).
    TAB_SETTINGS: str = "Settings"
    TAB_ACCESS: str = "Unit Admins & Invites"
    TAB_PAYMENTS: str = "Payment Methods"
    TAB_CAMPAIGNS: str = "Campaigns"

    # List page (UnitsPage.tsx -> UnitCard.tsx)
    _CREATE_BTN: str = "Create Unit"
    _REDEEM_INVITE_BTN: str = "Redeem Unit Invite"
    # The card's three direct actions; the latest-campaign one renders only
    # for a unit that holds at least one campaign.
    _VIEW_LATEST_CAMPAIGN_BTN: str = "View Latest Campaign"
    _VIEW_ALL_CAMPAIGNS_BTN: str = "View All Campaigns"
    _UNIT_SETTINGS_BTN: str = "Unit Settings"

    # Create dialog (CreateUnitDialog.tsx)
    _CREATE_DIALOG_TITLE: str = "Create Unit"
    _CREATE_SUBMIT_BTN: str = "Create Unit"
    _UNIT_TYPE_LABEL: str = "Unit Type"
    _UNIT_NUMBER_LABEL: str = "Unit Number"
    _CITY_LABEL: str = "City"
    _STATE_LABEL: str = "State"
    _DISPLAY_NAME_LABEL: str = "Display Name (optional)"
    _DUPLICATE_WARNING_FRAGMENT: str = "another Unit already shares the same type, number, city, and state"

    # Settings section (UnitSettingsSection.tsx)
    _SETTINGS_DISPLAY_NAME_LABEL: str = "Display Name"
    _SAVE_SETTINGS_BTN: str = "Save Settings"
    _SETTINGS_SUCCESS_TEXT: str = "Unit settings saved"

    # Access section (UnitAccessSection.tsx)
    _INVITE_DAYS_LABEL: str = "Days Until Invite Expires"
    _CREATE_INVITE_BTN: str = "Create Invite"
    _COPY_CODE_BTN: str = "Copy Code"
    _REVOKE_BTN: str = "Revoke"
    _SOLE_ADMIN_NOTE_FRAGMENT: str = "You are the only unit admin"

    # Campaigns section (UnitCampaignsSection.tsx)
    _CREATE_CAMPAIGN_BTN: str = "Create Unit Campaign"
    _CAMPAIGN_DIALOG_TITLE: str = "Create Unit Campaign"
    _CAMPAIGN_NAME_LABEL: str = "Campaign Name"
    _CAMPAIGN_YEAR_LABEL: str = "Campaign Year"
    _CAMPAIGN_SUBMIT_BTN: str = "Create Campaign"
    _CATALOG_LABEL: str = "Select Catalog"
    _CATALOG_LOADING_TEXT: str = "Loading catalogs..."
    _JOIN_CODE_PREFIX: str = "Join code:"
    _REMOVE_BTN: str = "Remove"

    # Payment methods (PaymentMethodsPanel.tsx / PaymentMethodCard.tsx)
    _ADD_METHOD_BTN: str = "Add Payment Method"
    _CREATE_METHOD_DIALOG_TITLE: str = "Create Payment Method"
    _METHOD_NAME_LABEL: str = "Payment Method Name"
    _METHOD_SUBMIT_BTN: str = "Create"
    _DEACTIVATE_DIALOG_TITLE: str = "Deactivate Payment Method"
    _DEACTIVATE_BTN: str = "Deactivate"
    _UPLOAD_QR_BTN_TEMPLATE: str = "Upload QR code for {name}"
    _UPLOAD_QR_DIALOG_TITLE_TEMPLATE: str = "Upload QR Code for {name}"
    _QR_FILE_INPUT_LABEL: str = "Select QR code image"
    _QR_UPLOAD_BTN: str = "Upload"
    _QR_PREVIEW_ALT: str = "QR code preview"
    _DELETE_QR_BTN_TEMPLATE: str = "Delete QR code for {name}"
    _VIEW_QR_BTN_TEMPLATE: str = "View QR code for {name}"
    _DELETE_METHOD_BTN_TEMPLATE: str = "Delete {name}"
    _BUILT_IN_CHIP: str = "Built-in"

    # Accept-invite page, unit mode (AcceptInvitePage.tsx)
    _INVITE_CODE_LABEL: str = "Invite Code"
    _ACCEPT_BTN: str = "Accept Invite"

    # Join page (JoinUnitCampaignPage.tsx / UnitCampaignJoinFlow.tsx)
    # One-click join: the page offers the join code, the Scout profile, and a
    # single Join Campaign action — the seller campaign is provisioned or
    # selected server-side, so there is no campaign picker or create path here.
    _PROFILE_LABEL: str = "Scout Profile"
    _JOIN_BTN: str = "Join Campaign"

    # Join-invite dialog (UnitCampaignsSection.tsx -> UnitCampaignJoinInviteDialog.tsx)
    _JOIN_INVITE_BTN: str = "Join Invite"
    _JOIN_INVITE_DIALOG_TITLE: str = "Join Invite"
    _JOIN_INVITE_QR_ALT_PREFIX: str = "Join invite QR code"
    _COPY_CODE_BTN: str = "Copy Code"
    _COPY_LINK_BTN: str = "Copy Link"
    _JOIN_INVITE_URL_FRAGMENT: str = "/join/"
    _JOIN_INVITE_INACTIVE_WARNING: str = "This campaign is inactive"

    # Detail-page not-found state (UnitDetailPage.tsx)
    _NOT_FOUND_TITLE: str = "Unit Not Found"

    def __init__(self, page: Page) -> None:
        """Store the Playwright Page instance.

        Args:
            page: Active Playwright :class:`~playwright.sync_api.Page`.
        """
        super().__init__(page)

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def goto(self) -> None:
        """Navigate to ``/units`` and wait for the ``MyUnits`` query to settle."""
        with self.page.expect_response(
            _graphql_response_for("query MyUnits"), timeout=_MUTATION_TIMEOUT_MS
        ) as list_info:
            self.navigate(self.PATH)
        list_payload = list_info.value.json()
        list_errors = list_payload.get("errors") or []
        assert not list_errors, f"MyUnits failed: {list_errors}"
        self.wait_for_loading()
        self.page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")

    def goto_unit(self, unit_id: str) -> None:
        """Navigate directly to the detail page of *unit_id*.

        The id is URL-encoded so identifiers containing ``#`` are transmitted
        correctly (the same pattern as :mod:`tests.e2e.pages.campaign_page`).

        Args:
            unit_id: Raw unit identifier string.
        """
        encoded = urllib.parse.quote(unit_id, safe="")
        self.navigate(f"/units/{encoded}")
        self.wait_for_loading()

    def goto_join(self, join_code: str) -> None:
        """Navigate to the canonical ``/join/<code>`` path (auto-looks-up on mount).

        The join code rides the path, not a query string: the page reads
        ``:code`` from ``/join/:code`` and pre-fills the workflow with it on
        mount (legacy ``/join?code=...`` links are silently redirected here).

        Args:
            join_code: The unit campaign join code.
        """
        self.navigate(f"/join/{join_code}")
        self.wait_for_loading()

    def goto_accept_unit_invite(self, invite_code: str) -> None:
        """Navigate to the canonical ``/accept-invite/unit/<code>`` path.

        The mode rides the path as ``:mode`` and the code as ``:code`` (zero
        query strings); the page pre-fills the invite code (legacy
        ``?mode=...&code=...`` links are redirected here).

        Args:
            invite_code: The 16-character unit invite code.
        """
        self.navigate(f"/accept-invite/unit/{invite_code}")
        self.wait_for_loading()

    def goto_accept_unit_campaign_invite(self, join_code: str) -> None:
        """Navigate to the canonical ``/accept-invite/unit-campaign/<code>`` path.

        The page renders the shared join workflow with *join_code* pre-filled
        from the ``:code`` path segment (zero query strings); the lookup runs
        on mount, so callers wait for the workflow's result (e.g.
        :meth:`wait_for_join_workflow_active`) rather than the invite form.

        Args:
            join_code: The unit campaign join code.
        """
        self.navigate(f"/accept-invite/unit-campaign/{join_code}")
        self.wait_for_loading()

    def wait_for_join_workflow_active(self) -> None:
        """Wait for the embedded join workflow to have looked up an active campaign."""
        expect(self.page.get_by_text("Status: Active").first).to_be_visible(timeout=_ALERT_TIMEOUT_MS)

    def join_workflow_heading(self) -> str:
        """Return the visible page heading text (the mode's title)."""
        return str(self.page.get_by_role("heading", level=1).first.inner_text())

    def open_unit(self, display_name: str) -> None:
        """Click the *Unit Settings* action on the card for *display_name*.

        Lands on the detail page's Settings tab (``/units/:unitId/settings``),
        which is what every caller of this helper expects: the unit id is the
        first ``/units/`` path segment either way, so the ``/units/([^/]+)``
        parse each caller runs off ``page.url`` is unchanged.

        Args:
            display_name: Exact display name shown on the unit card.
        """
        row = self.unit_row(display_name)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        row.get_by_role("button", name=self._UNIT_SETTINGS_BTN, exact=True).click()
        self.wait_for_url_contains("/units/")
        self.wait_for_loading()

    def open_all_campaigns(self, display_name: str) -> None:
        """Click *View All Campaigns* on the card for *display_name*.

        Lands on the unit's Campaigns tab (``/units/:unitId/campaigns``).

        Args:
            display_name: Exact display name shown on the unit card.
        """
        row = self.unit_row(display_name)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        row.get_by_role("button", name=self._VIEW_ALL_CAMPAIGNS_BTN, exact=True).click()
        self.wait_for_url_contains("/campaigns")
        self.wait_for_loading()

    def open_latest_campaign(self, display_name: str) -> None:
        """Click *View Latest Campaign* on the card for *display_name*.

        The action renders only for a unit that holds at least one campaign;
        it lands on that campaign's detail page
        (``/units/:unitId/campaigns/:unitCampaignId``).

        Args:
            display_name: Exact display name shown on the unit card.
        """
        row = self.unit_row(display_name)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        button = row.get_by_role("button", name=self._VIEW_LATEST_CAMPAIGN_BTN, exact=True)
        expect(button).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        button.click()
        self.wait_for_url_contains("/campaigns/")
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # List-page queries
    # ------------------------------------------------------------------

    def unit_row(self, display_name: str) -> Locator:
        """Return a locator for the unit card whose display name is *display_name*.

        The card's title is its ``h3``, so the card is matched through that
        heading rather than any text node: the identity line, the admin chip,
        and the latest-campaign block all carry text of their own, and only
        the title is the display name.

        Args:
            display_name: Exact display name (case-sensitive).
        """
        heading = self.page.get_by_role("heading", level=3, name=display_name, exact=True)
        return self.page.locator("div.MuiCard-root").filter(has=heading).first

    def has_unit(self, display_name: str) -> bool:
        """Return ``True`` when a card with *display_name* is visible.

        Args:
            display_name: Exact display name to search for.
        """
        return self.unit_row(display_name).is_visible()

    def count_unit_rows(self, identity: str) -> int:
        """Count unit cards whose identity line contains *identity*.

        The identity line is ``"{unitType} {unitNumber} · {city}, {state}"``,
        so this counts cards sharing one geography regardless of display name.

        Args:
            identity: Substring of the identity line to match.
        """
        rows = self.page.locator("div.MuiCard-root").filter(has=self.page.locator("p", has_text=identity))
        return rows.count()

    def has_duplicate_warning(self) -> bool:
        """Return ``True`` when the duplicate-metadata warning alert is visible.

        The warning renders inside the still-open Create Unit dialog when the
        server flags another unit sharing the same type/number/city/state.
        """
        warning = self.page.get_by_text(self._DUPLICATE_WARNING_FRAGMENT)
        return warning.first.is_visible()

    def has_unit_not_found(self) -> bool:
        """Return ``True`` when the detail page renders its not-found state.

        The state renders when ``GET_UNIT`` answers null — no such unit or no
        access to it — without disclosing which.
        """
        heading = self.page.get_by_role("heading", name=self._NOT_FOUND_TITLE)
        return heading.first.is_visible()

    # ------------------------------------------------------------------
    # Create Unit dialog
    # ------------------------------------------------------------------

    def create_unit(self, unit_type: str, unit_number: int, city: str, state: str, display_name: str = "") -> bool:
        """Create a unit through the *Create Unit* dialog.

        Waits for the ``CreateUnit`` mutation's GraphQL response: a clean
        create closes the dialog and refetches the list, the duplicate-
        metadata warning keeps the dialog open (the unit was still created
        server-side with a fresh id), and a mutation error fails the test
        with the server's message.

        Args:
            unit_type: One of the dialog's unit types (e.g. ``"Pack"``).
            unit_number: Positive whole unit number.
            city: City for the unit's geography.
            state: Two-letter uppercase state code.
            display_name: Optional display name; omitted fields stay empty.

        Returns:
            ``True`` for a clean create, ``False`` when the server warned about
            duplicate metadata (the dialog remains open).

        Raises:
            AssertionError: When the ``CreateUnit`` mutation answers with
                GraphQL errors.
        """
        identity = f"{unit_type} {unit_number} · {city}, {state}"
        before_count = self.count_unit_rows(identity)
        # UnitsPage renders "Create Unit" in both the page header and the
        # empty-state prompt, so the locator can match two buttons.
        self.get_by_role_button(self._CREATE_BTN).first.click()
        dialog = self.wait_for_dialog(self._CREATE_DIALOG_TITLE)
        self._pick_combobox_option(self._UNIT_TYPE_LABEL, unit_type)
        self.page.get_by_label(self._UNIT_NUMBER_LABEL).fill(str(unit_number))
        self.page.get_by_label(self._CITY_LABEL).fill(city)
        self.page.get_by_label(self._STATE_LABEL).fill(state)
        if display_name:
            self.page.get_by_label(self._DISPLAY_NAME_LABEL).fill(display_name)
        with self.page.expect_response(
            _graphql_response_for("query MyUnits"), timeout=_MUTATION_TIMEOUT_MS
        ) as list_info:
            with self.page.expect_response(
                _graphql_response_for("mutation CreateUnit"), timeout=_MUTATION_TIMEOUT_MS
            ) as response_info:
                dialog.get_by_role("button", name=self._CREATE_SUBMIT_BTN, exact=True).click()
            payload = response_info.value.json()
            errors = payload.get("errors") or []
            assert not errors, f"CreateUnit failed: {errors}"
        list_payload = list_info.value.json()
        list_errors = list_payload.get("errors") or []
        assert not list_errors, f"MyUnits failed: {list_errors}"
        result = (payload.get("data") or {}).get("createUnit") or {}
        if result.get("duplicateMetadataWarning"):
            expect(self.page.get_by_text(self._DUPLICATE_WARNING_FRAGMENT).first).to_be_visible(timeout=_ROW_TIMEOUT_MS)
            return False
        expect(dialog).to_be_hidden(timeout=_ROW_TIMEOUT_MS)
        matching_rows = self.page.locator("div.MuiCard-root").filter(has=self.page.locator("p", has_text=identity))
        expect(matching_rows).to_have_count(before_count + 1, timeout=_ROW_TIMEOUT_MS)
        return True

    def save_settings(self, display_name: str = "") -> None:
        """Save the Settings tab form after editing the display name.

        Only the display name is edited here; identity and location fields keep
        their pre-filled values so the save carries no other change.

        Args:
            display_name: New display name; ignored when empty.
        """
        if display_name:
            self.page.get_by_label(self._SETTINGS_DISPLAY_NAME_LABEL).fill(display_name)
        self.get_by_role_button(self._SAVE_SETTINGS_BTN).click()
        expect(self.page.get_by_text(self._SETTINGS_SUCCESS_TEXT).first).to_be_visible(timeout=_ALERT_TIMEOUT_MS)

    # ------------------------------------------------------------------
    # Tabs
    # ------------------------------------------------------------------

    def switch_to_tab(self, label: str) -> None:
        """Click the detail-page tab named *label* and wait for the section.

        Args:
            label: One of :attr:`TAB_SETTINGS`, :attr:`TAB_ACCESS`,
                :attr:`TAB_PAYMENTS`, or :attr:`TAB_CAMPAIGNS`.
        """
        tab = self.page.get_by_role("tab", name=label, exact=True)
        expect(tab).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        tab.click()
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # Access section: invites and grants
    # ------------------------------------------------------------------

    def create_invite(self, days: int) -> str:
        """Create a unit admin invite and return its code.

        Fills the expiry-days field, submits, and polls until a pending invite
        row that was not present before the click renders — a consumed-but-
        still-listed row from an earlier attempt cannot mask the new one.

        Args:
            days: Invite expiry in days (the form accepts 1-14).

        Returns:
            The new 16-character invite code.
        """
        before = self.get_invite_codes()
        self.page.get_by_label(self._INVITE_DAYS_LABEL).fill(str(days))
        self.get_by_role_button(self._CREATE_INVITE_BTN).click()
        self.wait_for_loading()
        deadline = time.monotonic() + _SETTLE_TIMEOUT_S
        while time.monotonic() < deadline:
            codes = self.get_invite_codes()
            fresh = next((code for code in codes if code not in before), None)
            if fresh is not None:
                return fresh
            self.page.wait_for_timeout(250)
        raise AssertionError("No new pending invite row appeared after Create Invite")

    def get_invite_codes(self) -> list[str]:
        """Return the codes of every pending invite, in DOM order.

        Each invite row carries a *Copy Code* button; the code itself is the
        row's variant-less ``Typography``, which MUI renders as a ``p`` (the
        default variant is ``body1``).  The row's ``span`` is the *expires*
        caption, so scoping to ``span`` would harvest expiry dates instead.

        Returns:
            List of invite code strings.
        """
        buttons = self.page.get_by_role("button", name=self._COPY_CODE_BTN, exact=True)
        codes: list[str] = []
        for index in range(buttons.count()):
            row = buttons.nth(index).locator("xpath=ancestor::div[1]")
            code = row.locator("p").first.inner_text().strip()
            if code:
                codes.append(code)
        return codes

    def invite_row(self, invite_code: str) -> Locator:
        """Return the pending-invite row containing *invite_code*.

        Args:
            invite_code: Exact invite code rendered on a pending row.
        """
        code = self.page.locator("p", has_text=invite_code).first
        return code.locator("xpath=ancestor::div[1]")

    def revoke_invite(self, invite_code: str) -> None:
        """Revoke the pending invite *invite_code* and wait for its row to clear.

        Args:
            invite_code: Code of the pending invite to revoke.
        """
        row = self.invite_row(invite_code)
        row.get_by_role("button", name=self._REVOKE_BTN, exact=True).click()
        self.wait_for_loading()
        deadline = time.monotonic() + _SETTLE_TIMEOUT_S
        while time.monotonic() < deadline:
            if invite_code not in self.get_invite_codes():
                return
            self.page.wait_for_timeout(250)
        raise AssertionError(f"Invite {invite_code} is still pending after revoke")

    def has_sole_admin_note(self) -> bool:
        """Return ``True`` when the sole-admin guidance caption is visible.

        The access section renders it while the caller is the unit's only admin,
        because a unit must keep at least one grant.
        """
        note = self.page.get_by_text(self._SOLE_ADMIN_NOTE_FRAGMENT)
        return note.first.is_visible()

    def revoke_buttons(self) -> Locator:
        """Return every *Revoke* button on the access section (grants and invites)."""
        return self.page.get_by_role("button", name=self._REVOKE_BTN, exact=True)

    # ------------------------------------------------------------------
    # Campaigns section
    # ------------------------------------------------------------------

    def create_unit_campaign(self, campaign_name: str, campaign_year: int) -> None:
        """Create a unit campaign through the *Create Unit Campaign* dialog.

        Fills the name and year, picks the first enabled catalog option, and
        submits; waits for the dialog to close and the refetched campaign row
        to render.

        Args:
            campaign_name: Human-readable campaign name.
            campaign_year: Campaign year (the field bounds 2020-2050).
        """
        self.get_by_role_button(self._CREATE_CAMPAIGN_BTN).click()
        dialog = self.wait_for_dialog(self._CAMPAIGN_DIALOG_TITLE)
        self.page.get_by_label(self._CAMPAIGN_NAME_LABEL).fill(campaign_name)
        self.page.get_by_label(self._CAMPAIGN_YEAR_LABEL).fill(str(campaign_year))
        self._pick_catalog_option()
        dialog.get_by_role("button", name=self._CAMPAIGN_SUBMIT_BTN, exact=True).click()
        expect(dialog).to_be_hidden(timeout=_UPLOAD_TIMEOUT_MS)
        self.wait_for_loading()
        expect(self.campaign_row(campaign_name)).to_be_visible(timeout=_ROW_TIMEOUT_MS)

    def _pick_catalog_option(self) -> None:
        """Click the first enabled option of the *Select Catalog* picker.

        Mirrors :meth:`CampaignPage.create_campaign_first_catalog`: the picker
        renders a loading placeholder first, so enabled options are only
        matched once the placeholder is gone.
        """
        combobox = self.page.get_by_role("combobox", name=self._CATALOG_LABEL)
        expect(combobox).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        combobox.click()
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=_DIALOG_TIMEOUT_MS)
        loading = listbox.locator('[role="option"]', has_text=self._CATALOG_LOADING_TEXT)
        enabled = listbox.locator('[role="option"]:not([aria-disabled="true"])')
        try:
            if loading.count() > 0:
                expect(loading).to_have_count(0, timeout=_DIALOG_TIMEOUT_MS)
            expect(enabled.first).to_be_visible(timeout=_DIALOG_TIMEOUT_MS)
        except AssertionError as exc:
            raise AssertionError(
                "No enabled catalog options found in the unit campaign dialog. "
                "An admin must create at least one catalog before running e2e tests. "
                "See tests/e2e/README.md for prerequisites."
            ) from exc
        enabled.first.click()

    def _pick_combobox_option(self, combobox_name: str, option_text: str) -> None:
        """Open the *combobox_name* select and click the option matching *option_text*.

        Args:
            combobox_name: Accessible name of the MUI Select combobox.
            option_text: Substring of the option label to click.
        """
        combobox = self.page.get_by_role("combobox", name=combobox_name)
        combobox.click()
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=_DIALOG_TIMEOUT_MS)
        option = listbox.locator('[role="option"]', has_text=option_text).first
        expect(option).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        option.click()
        expect(listbox).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)

    def campaign_row(self, campaign_name: str) -> Locator:
        """Return the full campaign row containing *campaign_name*.

        The row spans both stacked lines of a campaign — the header (name,
        Active/Inactive chip, catalog/seller caption, Edit/Deactivate/Open
        Campaign) and the join-code line (``Join code: ...``, Copy, Join
        Invite) — plus any membership rows below them. Scoping to the header
        div alone would hide the join-code line's actions (the Join Invite
        click-timeout class). The campaign header is a ``subtitle1``
        Typography (an ``h6``), so the match accepts ``h6`` or ``p``; the row
        is the header's grandparent div (header Stack -> outer Stack).

        Args:
            campaign_name: Substring of the campaign name.
        """
        heading = self.page.locator("h6, p", has_text=campaign_name).first
        return heading.locator("xpath=ancestor::div[2]")

    def has_campaign(self, campaign_name: str) -> bool:
        """Return ``True`` when a campaign row for *campaign_name* is visible.

        Args:
            campaign_name: Substring of the campaign name.
        """
        heading = self.page.locator("h6, p", has_text=campaign_name)
        return heading.first.is_visible()

    def get_join_codes(self) -> list[str]:
        """Return the join code of every campaign row, in DOM order.

        Each campaign row renders ``"Join code: {code}"``; the code is the text
        after that prefix.

        Returns:
            List of join code strings.
        """
        rows = self.page.locator("p").filter(has_text=self._JOIN_CODE_PREFIX)
        codes: list[str] = []
        for index in range(rows.count()):
            text = rows.nth(index).inner_text()
            code = text.split(self._JOIN_CODE_PREFIX, 1)[1].strip()
            if code:
                codes.append(code)
        return codes

    def has_membership(self, seller_name: str) -> bool:
        """Return ``True`` when a membership row for *seller_name* is rendered.

        Membership rows pair the seller name with a *Remove* action; the row is
        found through that button's ancestor stack.

        Args:
            seller_name: Seller profile name shown on the membership row.
        """
        buttons = self.page.get_by_role("button", name=self._REMOVE_BTN, exact=True)
        for index in range(buttons.count()):
            row = buttons.nth(index).locator("xpath=ancestor::div[1]")
            if seller_name in row.inner_text():
                return True
        return False

    def wait_for_membership(self, seller_name: str, timeout: int = 15_000) -> bool:
        """Poll until a membership row for *seller_name* renders.

        Args:
            seller_name: Seller profile name on the membership row.
            timeout: Maximum wait in milliseconds.

        Returns:
            ``True`` when the row appeared within *timeout*.
        """
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            if self.has_membership(seller_name):
                return True
            self.page.wait_for_timeout(250)
        return False

    def remove_membership(self, seller_name: str) -> None:
        """Click *Remove* on *seller_name*'s membership row and await the response.

        The mutation's GraphQL response is awaited and asserted error-free.
        The refetched DOM then replaces the row's *Remove* action with a
        *Removed* chip (or drops the row), which callers observe through
        :meth:`wait_for_membership_removed`.

        Args:
            seller_name: Seller profile name on the membership row.
        """
        buttons = self.page.get_by_role("button", name=self._REMOVE_BTN, exact=True)
        for index in range(buttons.count()):
            row = buttons.nth(index).locator("xpath=ancestor::div[1]")
            if seller_name in row.inner_text():
                with self.page.expect_response(
                    _graphql_response_for("mutation RemoveUnitCampaignMembership"), timeout=_MUTATION_TIMEOUT_MS
                ) as response_info:
                    buttons.nth(index).click()
                payload = response_info.value.json()
                errors = payload.get("errors") or []
                assert not errors, f"RemoveUnitCampaignMembership failed: {errors}"
                return
        raise AssertionError(f"No membership row for seller {seller_name!r}")

    def membership_remove_is_disabled(self, seller_name: str) -> bool:
        """Return ``True`` when *seller_name*'s membership is no longer removable.

        A row whose *Remove* button is disabled (status ``REMOVED``) or a row
        that is gone entirely both count as removed.

        Args:
            seller_name: Seller profile name on the membership row.
        """
        buttons = self.page.get_by_role("button", name=self._REMOVE_BTN, exact=True)
        for index in range(buttons.count()):
            row = buttons.nth(index).locator("xpath=ancestor::div[1]")
            if seller_name in row.inner_text():
                button = row.get_by_role("button", name=self._REMOVE_BTN, exact=True)
                return button.count() == 0 or button.first.is_disabled()
        return True

    def wait_for_membership_removed(self, seller_name: str, timeout: int = 15_000) -> bool:
        """Poll until *seller_name*'s membership is no longer removable.

        Args:
            seller_name: Seller profile name on the membership row.
            timeout: Maximum wait in milliseconds.

        Returns:
            ``True`` when the membership reached the removed state in time.
        """
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            if self.membership_remove_is_disabled(seller_name):
                return True
            self.page.wait_for_timeout(250)
        return False

    # ------------------------------------------------------------------
    # Payment methods section (PaymentMethodsPanel)
    # ------------------------------------------------------------------

    def _card_for(self, method_name: str) -> Locator:
        """Return the payment-method card whose name is exactly *method_name*.

        Args:
            method_name: Exact payment method name (case-sensitive).
        """
        return self.page.locator("div.MuiCard-root").filter(has=self.page.get_by_text(method_name, exact=True)).first

    def add_payment_method(self, method_name: str) -> None:
        """Click *Add Payment Method*, fill the dialog, and confirm.

        Waits for the dialog to close and the refetched list to render the new
        card before returning.

        Args:
            method_name: Name for the new payment method (e.g. ``"Venmo"``).
        """
        self.get_by_role_button(self._ADD_METHOD_BTN).click()
        dialog = self.wait_for_dialog(self._CREATE_METHOD_DIALOG_TITLE)
        self.page.get_by_label(self._METHOD_NAME_LABEL).fill(method_name)
        dialog.get_by_role("button", name=self._METHOD_SUBMIT_BTN, exact=True).click()
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.wait_for_loading()
        expect(self._card_for(method_name)).to_be_visible(timeout=_ROW_TIMEOUT_MS)

    def has_payment_method(self, method_name: str) -> bool:
        """Return ``True`` when a card with *method_name* is visible.

        Args:
            method_name: Payment method name to search for.
        """
        return self._card_for(method_name).is_visible()

    def is_built_in(self, method_name: str) -> bool:
        """Return ``True`` when *method_name*'s card carries the Built-in chip.

        Built-in rows (Cash, Check, Other on a unit) render the chip and no
        edit/delete actions.

        Args:
            method_name: Payment method name.
        """
        chip = self._card_for(method_name).get_by_text(self._BUILT_IN_CHIP, exact=True)
        return chip.count() > 0

    def upload_qr_code(self, method_name: str, file_path: str | pathlib.Path) -> None:
        """Upload a QR code image for the method matching *method_name*.

        Opens the upload dialog, selects *file_path*, waits for the preview to
        render, and submits; the section then runs the pre-signed S3 upload and
        the confirm step before refetching.

        Args:
            method_name: Exact name of the custom payment method.
            file_path: Path to a PNG image file.
        """
        card = self._card_for(method_name)
        card.get_by_role("button", name=self._UPLOAD_QR_BTN_TEMPLATE.format(name=method_name), exact=True).click()
        dialog = self.wait_for_dialog(self._UPLOAD_QR_DIALOG_TITLE_TEMPLATE.format(name=method_name))
        file_input = dialog.get_by_label(self._QR_FILE_INPUT_LABEL)
        file_input.set_input_files(file_path)
        preview = dialog.get_by_alt_text(self._QR_PREVIEW_ALT)
        expect(preview).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        dialog.get_by_role("button", name=self._QR_UPLOAD_BTN, exact=True).click()
        expect(dialog).to_be_hidden(timeout=_UPLOAD_TIMEOUT_MS)
        self.wait_for_loading()

    def has_qr_code(self, method_name: str) -> bool:
        """Return ``True`` when *method_name*'s card shows a QR code.

        A visible *View QR code* button indicates the method has an uploaded QR.

        Args:
            method_name: Exact payment method name.
        """
        button = self._card_for(method_name).get_by_role(
            "button", name=self._VIEW_QR_BTN_TEMPLATE.format(name=method_name), exact=True
        )
        try:
            expect(button.first).to_be_visible(timeout=_ROW_TIMEOUT_MS)
            return True
        except AssertionError:
            return False

    def delete_qr_code(self, method_name: str) -> None:
        """Delete the QR code associated with *method_name* (no confirmation).

        Args:
            method_name: Exact payment method name.
        """
        card = self._card_for(method_name)
        card.get_by_role("button", name=self._DELETE_QR_BTN_TEMPLATE.format(name=method_name), exact=True).click()
        self.wait_for_loading()

    def deactivate_payment_method(self, method_name: str) -> None:
        """Deactivate *method_name* through the *Deactivate Payment Method* dialog.

        The unit panel deletes with a *Deactivate* confirmation label; the
        method stays listed with an Inactive chip.

        Args:
            method_name: Exact payment method name.
        """
        card = self._card_for(method_name)
        card.get_by_role("button", name=self._DELETE_METHOD_BTN_TEMPLATE.format(name=method_name), exact=True).click()
        dialog = self.wait_for_dialog(self._DEACTIVATE_DIALOG_TITLE)
        dialog.get_by_role("button", name=self._DEACTIVATE_BTN, exact=True).click()
        expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # Join page (JoinUnitCampaignPage)
    # ------------------------------------------------------------------

    def select_profile(self, seller_name: str) -> None:
        """Select *seller_name* in the join page's *Scout Profile* picker.

        Args:
            seller_name: Seller profile name (option labels append ``(Owner)``
                or ``(Shared)``).
        """
        self._pick_combobox_option(self._PROFILE_LABEL, seller_name)

    def join_campaign(self) -> None:
        """Click *Join Campaign* and wait for the success alert.

        The button stays disabled until an active campaign is looked up and a
        Scout profile is selected. The seller campaign is not a client
        decision: the server provisions or selects it inside the join.
        """
        button = self.get_by_role_button(self._JOIN_BTN)
        expect(button).to_be_enabled(timeout=_ROW_TIMEOUT_MS)
        button.click()
        expect(self.page.get_by_role("alert").first).to_be_visible(timeout=_ALERT_TIMEOUT_MS)

    # ------------------------------------------------------------------
    # Join-invite dialog (unit admin side, UnitCampaignsSection.tsx)
    # ------------------------------------------------------------------

    def open_join_invite_dialog(self, campaign_name: str) -> Locator:
        """Open the join-invite presentation from a campaign row's *Join Invite* action.

        Args:
            campaign_name: Substring of the campaign row's name.

        Returns:
            The visible join-invite dialog.
        """
        row = self.campaign_row(campaign_name)
        row.get_by_role("button", name=self._JOIN_INVITE_BTN, exact=True).click()
        return self.wait_for_dialog(self._JOIN_INVITE_DIALOG_TITLE)

    def join_invite_qr_image(self) -> Locator:
        """Return the scannable QR image inside the join-invite dialog."""
        return self.page.locator(f'img[alt^="{self._JOIN_INVITE_QR_ALT_PREFIX}"]')

    def join_invite_dialog_text(self) -> str:
        """Return the inner text of the visible join-invite dialog."""
        return str(self.page.get_by_role("dialog").inner_text())

    def copy_join_code(self) -> None:
        """Click *Copy Code* inside the join-invite dialog."""
        self.page.get_by_role("dialog").get_by_role("button", name=self._COPY_CODE_BTN, exact=True).click()

    def copy_join_link(self) -> None:
        """Click *Copy Link* inside the join-invite dialog."""
        self.page.get_by_role("dialog").get_by_role("button", name=self._COPY_LINK_BTN, exact=True).click()

    def has_join_invite_inactive_warning(self) -> bool:
        """Return ``True`` when the open dialog warns that the campaign is inactive."""
        warning = self.page.get_by_role("dialog").get_by_text(self._JOIN_INVITE_INACTIVE_WARNING).first
        return warning.is_visible()

    # ------------------------------------------------------------------
    # Accept-invite page (unit mode)
    # ------------------------------------------------------------------

    def redeem_unit_invite(self, invite_code: str) -> None:
        """Redeem *invite_code* on the accept-invite page and await an alert.

        Navigates to ``/accept-invite/unit/<code>`` with the code pre-filled,
        submits, and waits for the resulting success or error alert.

        Args:
            invite_code: The 16-character unit invite code.
        """
        self.goto_accept_unit_invite(invite_code)
        self.page.get_by_label(self._INVITE_CODE_LABEL).fill(invite_code)
        self.page.get_by_role("main").get_by_role("button", name=self._ACCEPT_BTN, exact=True).click()
        expect(self.page.get_by_role("alert").first).to_be_visible(timeout=_ALERT_TIMEOUT_MS)

    # ------------------------------------------------------------------
    # Alert helpers
    # ------------------------------------------------------------------

    def has_success_alert(self, fragment: str) -> bool:
        """Return ``True`` when the first alert's text contains *fragment* (case-insensitive).

        Args:
            fragment: Substring expected in the alert text.
        """
        alert = self.page.get_by_role("alert").first
        return alert.is_visible() and fragment.lower() in alert.inner_text().lower()

    def has_error_alert(self) -> bool:
        """Return ``True`` when a MUI error-severity alert is visible.

        MUI Alert severity classes carry the severity (``error`` renders
        ``MuiAlert-standardError`` or ``MuiAlert-filledError``).
        """
        alert = self.page.locator("[class*='MuiAlert-standardError'], [class*='MuiAlert-filledError']").first
        return alert.is_visible()

    # ------------------------------------------------------------------
    # Shared wait helpers
    # ------------------------------------------------------------------

    def has_visible_spinner(self) -> bool:
        """Return ``True`` when any MUI progress spinner is currently visible."""
        spinner = self.page.locator(self._SPINNER)
        return any(element.is_visible() for element in spinner.all())
