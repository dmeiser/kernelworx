"""Dashboard page object — seller profile list (Scouts page)."""

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class DashboardPage(BasePage):
    """Page object for the ``/scouts`` dashboard route.

    The Scouts page shows a grid of :class:`ProfileCard` components — one per
    seller profile (Scout) the authenticated account owns or has been shared
    access to.  After login the app lands on ``/home``; tests that need the
    dashboard should navigate here explicitly.

    Selector notes:

    * Profile names are rendered as ``<h3>`` elements (MUI ``Typography
      variant="h5" component="h3"``).  Profile cards are targeted by scoping
      to ``div.MuiCard-root`` filtered by exact seller name text.
    * The *Create Scout* button uses visible text; no ``data-testid``.
    * The *View All Campaigns* button on each card uses visible text.
    """

    PATH: str = "/scouts"

    # ------------------------------------------------------------------
    # Selector constants
    # ------------------------------------------------------------------

    # ProfileCard renders sellerName via Typography variant="h5" component="h3"
    _PROFILE_NAME_SEL: str = "div.MuiCard-root h3"  # scoped to cards to avoid dialog collisions

    _CREATE_SCOUT_TEXT: str = "Create Scout"
    _VIEW_CAMPAIGNS_TEXT: str = "View All Campaigns"

    # Section heading rendered above the grid of profiles owned by the account
    _OWNED_SECTION_HEADING: str = "Scouts I Own"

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
        """Navigate to ``/scouts`` and wait until the page is ready."""
        self.navigate(self.PATH)
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # Locator factories
    # ------------------------------------------------------------------

    def _create_scout_button(self) -> Locator:
        """Return locator for the *Create Scout* button."""
        return self.get_by_role_button(self._CREATE_SCOUT_TEXT)

    def _profile_headings(self) -> Locator:
        """Return locator matching all seller-name headings inside profile cards."""
        return self.page.locator(self._PROFILE_NAME_SEL)

    def _profile_card_for(self, name: str) -> Locator:
        """Return a locator for the profile card that contains *name*.

        Args:
            name: Seller name text (case-sensitive exact match).
        """
        return self.page.locator("div.MuiCard-root").filter(has=self.page.get_by_text(name, exact=True))

    # ------------------------------------------------------------------
    # State queries
    # ------------------------------------------------------------------

    def is_visible(self) -> bool:
        """Return ``True`` when the dashboard is the current page and ready.

        Checks both the URL and the presence of the *Create Scout* button to
        distinguish a fully loaded dashboard from a transient loading state.
        """
        url_matches = self.PATH in self.page.url
        button_visible = self._create_scout_button().is_visible()
        return url_matches and button_visible

    def get_profile_names(self) -> list[str]:
        """Return the text of all visible seller-profile name headings.

        Returns:
            List of seller name strings in DOM order.
        """
        return self._profile_headings().all_inner_texts()

    def get_owned_profile_names(self) -> list[str]:
        """Return seller names of profiles under the *Scouts I Own* section only.

        The dashboard splits profile cards into *Scouts I Own* (profiles owned
        by the authenticated account) and *Scouts Shared With Me*.  Shared
        profiles may be READ-only, so tests that create campaigns or orders
        must operate on an owned profile.  The section (including its heading)
        is not rendered at all when the account owns no profiles.

        Returns:
            List of owned seller name strings in DOM order; empty when the
            account owns no profiles.
        """
        heading = self.page.get_by_role("heading", name=self._OWNED_SECTION_HEADING, exact=True)
        section = heading.locator("xpath=..")  # the Box wrapping heading + profile grid
        return section.locator(self._PROFILE_NAME_SEL).all_inner_texts()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def click_profile(self, name: str) -> None:
        """Click on the profile card for *name* to navigate to its campaigns.

        Clicks the *View All Campaigns* button within the matching card so the
        action is deterministic even when a *View Latest Campaign* button is
        also present.

        Args:
            name: Exact seller name to match (case-sensitive).
        """
        card = self._profile_card_for(name).first  # take first matching card
        expect(card).to_be_visible()
        card.get_by_role("button", name=self._VIEW_CAMPAIGNS_TEXT, exact=True).click()
        self.wait_for_loading()

    def create_scout(self, name: str) -> None:
        """Create a seller profile through the dashboard's *Create Scout* dialog.

        The new profile has no campaigns, which makes it the deterministic
        zero-campaign actor for join flows that must exercise the one-click
        provision-or-select path.

        Args:
            name: Scout (seller profile) name to create.
        """
        self._create_scout_button().click()
        dialog = self.page.get_by_role("dialog")
        expect(dialog).to_be_visible(timeout=10_000)
        self.page.get_by_label("Scout Name").fill(name)
        dialog.get_by_role("button", name="Create Scout", exact=True).click()
        expect(dialog).to_be_hidden(timeout=15_000)
        self.wait_for_loading()
        self.wait_for_profiles_loaded()

    def wait_for_profiles_loaded(self, timeout: int = 15_000) -> None:
        """Block until the dashboard has finished loading profiles.

        The dashboard is considered loaded when either at least one profile
        card heading is visible, or the empty-state alert is visible (e.g.
        after deleting the last profile).  In shared dev environments the
        profile list query can have brief eventual-consistency delays, so we
        poll when the empty state is visible.
        """
        profile_heading = self._profile_headings().first
        empty_alert = self.page.get_by_text("No Scouts Yet")
        expect(profile_heading.or_(empty_alert)).to_be_visible(timeout=timeout)
        # If empty state appeared, give DynamoDB GSIs a few chances to catch up.
        # Reload the page each iteration so the LIST_MY_PROFILES query refetches.
        if empty_alert.is_visible():
            for _ in range(6):
                self.page.reload()
                self.wait_for_loading()
                if profile_heading.is_visible():
                    break
                self.page.wait_for_timeout(1_000)
