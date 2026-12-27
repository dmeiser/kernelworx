"""Campaign settings page object — edit name and delete campaign."""

import time
import urllib.parse

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class CampaignSettingsPage(BasePage):
    """Page object for ``/scouts/{profileId}/campaigns/{campaignId}/settings``.

    Provides helpers for editing the campaign name, dates, catalog, active
    state, and deleting a campaign via the confirmation dialog.
    """

    _SETTINGS_SUFFIX: str = "/settings"
    _CAMPAIGN_NAME_LABEL: str = "Campaign Name"
    _START_DATE_LABEL: str = "Start Date"
    _END_DATE_LABEL: str = "End Date (Optional)"
    _CATALOG_LABEL: str = "Product Catalog"
    _ACTIVE_LABEL: str = "Campaign is Active"
    _SAVE_BTN: str = "Save Changes"
    _DELETE_BTN: str = "Delete Campaign"
    _DELETE_DIALOG_TITLE: str = "Delete Campaign?"
    _CONFIRM_DELETE_BTN: str = "Delete Permanently"

    def __init__(self, page: Page) -> None:
        """Store the Playwright Page instance.

        Args:
            page: Active Playwright :class:`~playwright.sync_api.Page`.
        """
        super().__init__(page)

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def goto(self, profile_id: str, campaign_id: str) -> None:
        """Navigate to the settings tab for the given campaign.

        Args:
            profile_id: Raw profile identifier string.
            campaign_id: Raw campaign identifier string.
        """
        enc_profile = urllib.parse.quote(profile_id, safe="")
        enc_campaign = urllib.parse.quote(campaign_id, safe="")
        self.navigate(f"/scouts/{enc_profile}/campaigns/{enc_campaign}{self._SETTINGS_SUFFIX}")
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # Locator factories
    # ------------------------------------------------------------------

    def _campaign_name_input(self) -> Locator:
        """Return locator for the *Campaign Name* text field."""
        return self.page.get_by_label(self._CAMPAIGN_NAME_LABEL)

    def _start_date_input(self) -> Locator:
        """Return locator for the *Start Date* date field."""
        return self.page.get_by_label(self._START_DATE_LABEL)

    def _end_date_input(self) -> Locator:
        """Return locator for the *End Date (Optional)* date field."""
        return self.page.get_by_label(self._END_DATE_LABEL)

    def _catalog_select(self) -> Locator:
        """Return locator for the native *Product Catalog* ``<select>``."""
        return self.page.get_by_label(self._CATALOG_LABEL, exact=True)

    def _active_switch(self) -> Locator:
        """Return locator for the *Campaign is Active* switch."""
        return self.page.get_by_label(self._ACTIVE_LABEL)

    # ------------------------------------------------------------------
    # State queries
    # ------------------------------------------------------------------

    def get_campaign_name(self) -> str:
        """Return the current value of the Campaign Name input field.

        Returns:
            Current text in the campaign name text field.
        """
        return self._campaign_name_input().input_value()

    def get_start_date(self) -> str:
        """Return the current value of the Start Date field.

        Returns:
            ISO date string (yyyy-mm-dd) or empty string.
        """
        return self._start_date_input().input_value()

    def get_end_date(self) -> str:
        """Return the current value of the End Date field.

        Returns:
            ISO date string (yyyy-mm-dd) or empty string.
        """
        return self._end_date_input().input_value()

    def get_selected_catalog_name(self) -> str:
        """Return the visible label of the selected catalog option.

        Returns:
            Catalog name displayed in the Product Catalog select, including
            any type suffix such as ``" (Official)"``.
        """
        select = self._catalog_select()
        selected = select.locator("option:checked").first
        if selected.count() == 0:
            return ""
        return selected.inner_text().strip()

    def get_is_active(self) -> bool:
        """Return ``True`` when the campaign active switch is checked.

        Returns:
            Current checked state of the *Campaign is Active* switch.
        """
        return bool(self._active_switch().is_checked())

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def set_campaign_name(self, new_name: str) -> None:
        """Replace the text in the Campaign Name field without saving.

        Args:
            new_name: Replacement campaign name text.
        """
        name_input = self._campaign_name_input()
        name_input.clear()
        name_input.fill(new_name)

    def edit_campaign_name(self, new_name: str) -> None:
        """Replace the campaign name and save.

        Clears the current value, fills in *new_name*, then clicks Save Changes.
        Waits for loading spinners to clear before returning.

        Args:
            new_name: Replacement campaign name text.
        """
        self.set_campaign_name(new_name)
        self.click_save()

    def set_start_date(self, value: str) -> None:
        """Set the Start Date field to *value*.

        Args:
            value: ISO date string (yyyy-mm-dd).
        """
        date_input = self._start_date_input()
        date_input.clear()
        date_input.fill(value)

    def set_end_date(self, value: str) -> None:
        """Set the End Date field to *value*.

        Args:
            value: ISO date string (yyyy-mm-dd) or empty string.
        """
        date_input = self._end_date_input()
        date_input.clear()
        date_input.fill(value)

    def select_catalog_by_name(self, name: str, timeout: int = 10_000) -> None:
        """Select the matching catalog by label in the native Product Catalog select.

        Accepts either the exact option label or its admin-managed
        `` (Official)`` suffix variant.

        Args:
            name: Catalog name to select.
            timeout: Maximum wait in milliseconds for the option to appear.

        Raises:
            AssertionError: When no matching catalog option exists.
        """
        select = self._catalog_select()
        expect(select).to_be_visible(timeout=10_000)
        deadline = time.monotonic() + timeout / 1000.0
        value: str | None = None
        labels: list[str] = []
        while time.monotonic() < deadline:
            options = select.locator("option").evaluate_all(
                "opts => opts.map(o => ({value: o.value, label: o.textContent.trim()}))"
            )
            labels = [entry["label"] for entry in options]
            match = next(
                (
                    entry["value"]
                    for entry in options
                    if entry["label"] == name or entry["label"] == f"{name} (Official)"
                ),
                None,
            )
            if match is not None:
                value = match
                break
            self.page.wait_for_timeout(200)
        if value is None:
            raise AssertionError(f"Catalog option '{name}' not found in select; options: {labels}")
        select.select_option(value=value)

    def toggle_active(self) -> None:
        """Toggle the *Campaign is Active* switch to the opposite state."""
        switch = self._active_switch()
        if switch.is_checked():
            switch.uncheck()
        else:
            switch.check()

    def click_save(self) -> None:
        """Click *Save Changes* and wait for the HTMX PATCH response to land."""
        with self.page.expect_response(
            lambda response: "/api/ui/campaigns/" in response.url and response.request.method in ("PATCH", "PUT"),
            timeout=20_000,
        ) as info:
            self.get_by_role_button(self._SAVE_BTN).click()
        assert 200 <= info.value.status < 400, f"Campaign save failed with HTTP {info.value.status}"
        expect(self._campaign_name_input()).to_be_visible(timeout=10_000)
        self.wait_for_loading()

    def delete_campaign(self) -> None:
        """Open the delete dialog and confirm deletion.

        Clicks the *Delete Campaign* button to open the confirmation dialog,
        then clicks *Delete Permanently* to confirm.  Waits until the browser
        navigates back to the campaigns list URL before returning.
        """
        self.get_by_role_button(self._DELETE_BTN).click()
        dialog = self.wait_for_dialog(self._DELETE_DIALOG_TITLE)
        dialog.get_by_role("button", name=self._CONFIRM_DELETE_BTN).click()
        # After deletion the app navigates back to the campaigns list.
        self.page.wait_for_url("**/campaigns", timeout=20_000)
        self.wait_for_loading()
