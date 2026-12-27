"""Campaign page object — campaign list and creation for a seller profile."""

import time
import urllib.parse

from playwright.sync_api import Locator, Page, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .base_page import BasePage


class CampaignPage(BasePage):
    """Page object for ``/scouts/{profileId}/campaigns``.

    Shows the list of sales campaigns for a seller profile and provides
    a *New Campaign* button that navigates to the ``/create-campaign`` page.

    Selector notes:

    * Campaign names are ``<h3>`` elements inside ``article.kw-card``, rendered
      as ``"{campaignName} {campaignYear}"``.
    * Campaign cards are scoped by ``.kw-card`` and heading text; selects are
      native ``<select>`` elements on the create page.
    """

    _CAMPAIGNS_SUFFIX: str = "/campaigns"

    # Page selectors
    _CAMPAIGN_NAME_LABEL: str = "Campaign Name"
    _PAGE_CATALOG_LABEL: str = "Select Catalog"
    _PAGE_PROFILE_LABEL: str = "Select Profile"
    _VIEW_ORDERS_BTN: str = "View Orders"
    _CREATE_CAMPAIGN_BTN: str = "Create Campaign"
    _NEW_CAMPAIGN_BTN: str = "New Campaign"

    _CAMPAIGN_HEADING_SEL: str = ".kw-card h3"

    def __init__(self, page: Page) -> None:
        """Store the Playwright Page instance.

        Args:
            page: Active Playwright :class:`~playwright.sync_api.Page`.
        """
        super().__init__(page)

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def goto(self, profile_id: str) -> None:
        """Navigate to the campaigns list for *profile_id*.

        The profile ID is URL-encoded so IDs containing ``#`` (e.g.
        ``PROFILE#uuid``) are transmitted correctly.

        Args:
            profile_id: Raw profile identifier string.
        """
        encoded = urllib.parse.quote(profile_id, safe="")
        self.navigate(f"/scouts/{encoded}{self._CAMPAIGNS_SUFFIX}")
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # Locator factories
    # ------------------------------------------------------------------

    def _new_campaign_button(self) -> Locator:
        """Return locator for the *New Campaign* control in the page header."""
        return (
            self.page.get_by_role("link", name=self._NEW_CAMPAIGN_BTN, exact=True)
            .or_(self.get_by_role_button(self._NEW_CAMPAIGN_BTN))
            .first
        )

    def _campaign_name_input(self) -> Locator:
        """Return locator for the *Campaign Name* text field."""
        return self.page.get_by_label(self._CAMPAIGN_NAME_LABEL)

    def _create_button(self) -> Locator:
        """Return locator for the *Create Campaign* submit button."""
        return self.get_by_role_button(self._CREATE_CAMPAIGN_BTN)

    def _campaign_headings(self) -> Locator:
        """Return locator matching all campaign-name ``<h3>`` headings."""
        return self.page.locator(self._CAMPAIGN_HEADING_SEL)

    def _campaign_card_for(self, name: str) -> Locator:
        """Return locator for the campaign card containing *name*.

        Args:
            name: Substring of the campaign name to match.
        """
        return self.page.locator(".kw-card").filter(has=self.page.locator("h3", has_text=name)).first

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def create_campaign_first_catalog(self, name: str, profile_id: str | None = None) -> None:
        """Open the *New Campaign* page, fill *name*, pick the first catalog, and submit.

        Encapsulates the full creation flow so test helpers do not need access
        to private locator methods.  After submission the app navigates to the
        campaign detail page; this method returns to the campaigns list and
        polls until the new campaign appears, restoring the helper's post-
        creation visibility guarantee for callers that read the list immediately.

        Args:
            name: Human-readable campaign name (e.g. ``"Fall 2025"``).
            profile_id: Optional profile ID to select in the create-campaign
                page. When omitted, the first enabled profile is selected.
        """
        campaigns_url = self.page.url
        self._new_campaign_button().click()
        self.page.wait_for_url("**/create-campaign**", timeout=10_000)
        self.wait_for_loading()
        self._campaign_name_input().fill(name)

        profile_select = self.page.get_by_label(self._PAGE_PROFILE_LABEL, exact=True)
        expect(profile_select).to_be_visible(timeout=10_000)
        profile_values = profile_select.locator("option").evaluate_all("opts => opts.map(o => o.value)")
        if profile_id:
            bare_id = profile_id.split("#", 1)[-1]
            candidates = {profile_id, f"PROFILE#{profile_id}"}
            profile_value = next(
                (v for v in profile_values if v and (v in candidates or v.endswith(f"#{bare_id}"))),
                None,
            )
        else:
            profile_value = next((v for v in profile_values if v), None)
        assert profile_value, (
            f"Profile option for {profile_id!r} not found in create-campaign select; available values: {profile_values}"
        )
        profile_select.select_option(value=profile_value)

        catalog_select = self.page.get_by_label(self._PAGE_CATALOG_LABEL, exact=True)
        expect(catalog_select).to_be_visible(timeout=10_000)
        catalog_values = [
            v for v in catalog_select.locator("option").evaluate_all("opts => opts.map(o => o.value)") if v
        ]
        if not catalog_values:
            raise AssertionError(
                "No catalog options found in create-campaign select. "
                "Ensure at least one catalog exists (see ensure_owner_catalog / ensure_managed_catalog)."
            )
        catalog_select.select_option(value=catalog_values[0])
        self._create_button().click()
        self.page.wait_for_url("**/campaigns/**", timeout=15_000)
        # Navigate back to the campaigns list and poll until the new campaign
        # appears, restoring the helper's post-creation visibility guarantee.
        self.page.goto(campaigns_url)
        self.wait_for_loading()
        deadline = time.monotonic() + 30
        while True:
            if self.has_campaign(name, timeout=1_000):
                break
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"Campaign {name!r} did not appear in the campaigns list within 30s after creation."
                )
            self.page.reload()
            self.wait_for_loading()
            time.sleep(1)

    def click_campaign(self, name: str) -> None:
        """Click on the campaign card whose heading contains *name*.

        Follows the *View Orders* link/button within the matching card so the
        action is deterministic even when the card itself is not clickable.

        Args:
            name: Substring of the campaign name to match.
        """
        card = self._campaign_card_for(name)
        expect(card).to_be_visible()
        card.get_by_role("link", name=self._VIEW_ORDERS_BTN, exact=True).or_(
            card.get_by_role("button", name=self._VIEW_ORDERS_BTN, exact=True)
        ).first.click()
        self.page.wait_for_url("**/campaigns/**", timeout=10_000)
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # State queries
    # ------------------------------------------------------------------

    def has_campaign(self, name: str, timeout: int = 10_000) -> bool:
        """Return ``True`` when a campaign heading containing *name* is visible.

        Polls briefly to tolerate list-query lag after creation.

        Args:
            name: Substring to search for in campaign card headings.
            timeout: Maximum wait in milliseconds. Defaults to 10 000.
        """
        heading = self.page.locator(self._CAMPAIGN_HEADING_SEL, has_text=name)
        try:
            heading.first.wait_for(state="visible", timeout=timeout)
        except PlaywrightTimeoutError:
            return False
        return True

    def has_active_campaign(self, name: str, timeout: int = 10_000) -> bool:
        """Return ``True`` when a campaign heading is visible in the *Active Campaigns* section.

        Args:
            name: Substring to search for in active campaign card headings.
            timeout: Maximum wait in milliseconds. Defaults to 10 000.
        """
        active_heading = self.page.get_by_role("heading", name="Active Campaigns").first
        # When there are no active campaigns the heading is not rendered. In that
        # case the campaign cannot be in the active list, so return False instead
        # of falling back to the whole page and matching the inactive section.
        try:
            active_heading.wait_for(state="visible", timeout=timeout)
        except PlaywrightTimeoutError:
            return False
        scope = active_heading.locator("xpath=..")
        heading = scope.locator(self._CAMPAIGN_HEADING_SEL, has_text=name)
        try:
            heading.first.wait_for(state="visible", timeout=timeout)
        except PlaywrightTimeoutError:
            return False
        return True

    def get_campaign_names(self) -> list[str]:
        """Return the inner text of all visible campaign headings.

        Returns:
            List of ``"{campaignName} {campaignYear}"`` strings, or an empty
            list when no campaigns are present.
        """
        return self._campaign_headings().all_inner_texts()

    def new_campaign_button_is_available(self, timeout: int = 10_000) -> bool:
        """Return ``True`` when the *New Campaign* button is visible and enabled.

        Waits briefly for the button to appear so callers do not fail when the
        page is still loading profile permissions.

        Returns ``False`` when the button is absent from the DOM, hidden, or
        disabled — any of which indicates the current user does not have write
        access to this campaigns list (e.g. they hold a READ-only share).

        Args:
            timeout: Maximum wait in milliseconds. Defaults to 10 000.

        Returns:
            ``True`` if the button is both visible and enabled; ``False`` otherwise.
        """
        btn = self._new_campaign_button()
        try:
            expect(btn).to_be_visible(timeout=timeout)
            expect(btn).to_be_enabled(timeout=timeout)
        except AssertionError:
            return False
        return True

    def has_access_denied_alert(self) -> bool:
        """Return ``True`` when the page shows the access-denied error alert.

        The campaigns page renders a ``role="alert"`` callout with the text
        "Profile not found or you don't have access to this profile." when the
        API returns an authorization error (no share or not the owner). The URL
        does **not** change in this state; the caller should not rely on a
        redirect.

        Returns:
            ``True`` if the error alert is currently visible; ``False`` otherwise.
        """
        alert = self.page.get_by_text("Profile not found or you don't have access to this profile.")
        return bool(alert.is_visible())
