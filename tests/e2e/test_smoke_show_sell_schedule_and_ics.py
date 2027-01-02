"""Smoke tests for the Show & Sell scheduling surface (SS-SM-05a, SS-SM-06, SS-SM-11).

Walkthrough coverage (docs/specs/show_sell/SHOW_AND_SELL_SMOKE_TEST_PLAN.md):

* SS-SM-05a — stock assigned to two sequential (non-overlapping) events
  over-assigns in total and raises the accessible over-assignment warning;
  the warning's *Over-assignment help* toggle opens its explanation region
  by keyboard focus + Enter (``aria-expanded`` true, ``role="region"``
  visible) and closes it by click — never a hover-only tooltip.
* SS-SM-06 — an event carries variable slot windows with capacities; the
  unit admin signs a roster scout up, the scout's opportunities page shows
  the signup and exports an .ics calendar file whose DTSTART/DTEND carry the
  unit's timezone wall clock (and whose URL + DESCRIPTION carry the
  booth-sheet deep link), a second signup fills the slot (``Full`` chip),
  cancelling it releases the seat, the detail view's *Download Booth PDF*
  action exports a real PDF, and the deep link lands on the booth-sheet
  route's highlighted landscape-PDF card.
* SS-SM-11 — an unlocked event reschedules: the edit dialog's prefilled
  Date/Start/End inputs move the window (+1 day, same wall-clock window, so
  the signed-up slot shifts onto the new date preserving its wall clock),
  and the cancellation reason is optional — cancelling with a blank reason
  flips the card to *Cancelled* (signup released, *Edit* / *Cancel Event*
  actions gone).

Persona mapping
---------------
Alex -> ``owner_page`` (unit admin, scout-profile owner, and the scout
persona itself — the scout-facing opportunities page is driven by the same
owner account, the same pattern as the custody suite, which never needs a
second login for the scout personas).

Units, unit campaigns, scout profiles, and campaigns have no delete
operation, so everything created here is run-scoped (unique suffixes) and
torn down by the module's zero-Scan cleaner: a base-table Query (``pk =
:pk``, paginated) plus a DeleteItem per item found on both the units and
the unit-campaign-ledger tables, scout orders swept from the orders table
by campaignId, and no Scan anywhere.  Cleanup failures warn, or hard-fail
under ``E2E_FAIL_ON_CLEANUP_ERROR`` — the same contract as conftest's
global cleanup.

The event windows are anchored to whole hours in the unit's timezone (one
per-test base of tomorrow 06:00), so the create/slot dialogs' minute-precision
Date and time inputs submit exactly the requested instants regardless of the
browser's timezone, and the calendar's wall-clock assertions compute the same
instants through ``zoneinfo``.
"""

# cspell:ignore VCALENDAR VEVENT DTSTART DTEND DTSTAMP PRODID CALSCALE YYYYMMDDTHHMMSS

import os
import re
import urllib.parse
from collections.abc import Generator
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import boto3
import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import _handle_cleanup_error
from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.order_page import OrderPage
from tests.e2e.pages.show_and_sell_page import ShowAndSellPage
from tests.e2e.pages.unit_campaign_page import UnitCampaignPage
from tests.e2e.pages.units_page import UnitsPage
from tests.e2e.utils.unit_time import day_wall_instant, local_date, local_time

_PRODUCT: str = "Caramel"
_PRODUCT_PRICE: float = 15.0
_UNIT_TIMEZONE: str = "America/New_York"

# The partition-key prefixes the Show & Sell data model writes — the same
# vocabulary the live suite's cleaner sweeps (see its module docstring).
_UNIT_PK = "UNIT#"
_LEDGER_PK = "UC#"
_JOIN_CODE_PK = "JOIN#"
_CAMPAIGN_JOIN_PK = "CAMPAIGN_JOIN#"
_EVENT_PK = "EVENT_LOOKUP#"
_SCOUT_COMMIT_PK = "SCOUT_COMMIT#"
_PROFILE_PREFIX = "PROFILE#"
_CAMPAIGN_PREFIX = "CAMPAIGN#"

# The DynamoDB tables the zero-Scan teardown queries, keyed by the env var
# that overrides the resolved name.  Without an override each resolves from
# the kernelworx-{type}-{region_abbrev}-{environment} convention (the same
# resolution .env.example documents for every E2E suite).
_TABLE_ENV_VARS: dict[str, str] = {
    "units": "UNITS_TABLE_NAME",
    "unit-campaign-ledger": "UNIT_CAMPAIGN_LEDGER_TABLE_NAME",
    "orders": "ORDERS_TABLE_NAME",
}

_ROW_TIMEOUT_MS: int = 10_000
_DIALOG_TIMEOUT_MS: int = 10_000
_SETTLE_TIMEOUT_MS: int = 15_000

# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _require(state: dict[str, str], key: str) -> str:
    """Return ``state[key]``, skipping the test when an earlier test did not run.

    Args:
        state: The module-scoped state dict.
        key: Key expected to have been populated by an earlier test.

    Returns:
        The stored value.
    """
    value = state.get(key, "")
    if not value:
        pytest.skip(f"{key} not set — ensure the earlier test in this module ran first")
    return value


def _prefixed(identifier: str, prefix: str) -> str:
    """The database-prefixed spelling of a browser-URL id (``PROFILE#<uuid>``).

    The ids that arrive from the browser URLs are bare; the database rows
    carry the entity prefix.  Tracking the prefixed form lets the cleaner's
    bare/prefixed partition-key sweep cover both spellings.

    Args:
        identifier: Bare or already-prefixed identifier.
        prefix: Entity prefix including its ``#`` (e.g. ``PROFILE#``).

    Returns:
        The identifier carrying exactly one *prefix*.
    """
    return f"{prefix}{identifier.rsplit('#', 1)[-1]}"


def _region_abbrev(region: str) -> str:
    """The table-name region abbreviation: the first letter of each region part.

    ``us-east-1`` abbreviates to ``ue1`` — the convention the integration
    cleanup harness applies to every KernelWorx table.

    Args:
        region: An AWS region identifier.

    Returns:
        The concatenated first letters (e.g. ``ue1``).
    """
    return "".join(part[0] for part in region.split("-") if part)


def _environment_from_base_url(base_url: str) -> str:
    """The deployment environment derived from the E2E base URL's hostname.

    Mirrors the integration suite's URL parser: a bare hostname
    (``localhost``) or an unparseable URL falls back to ``dev``; the bare
    ``kernelworx.app``/``www.kernelworx.app`` hosts are ``prod``; a
    multi-part hostname's first label (``dev.kernelworx.app`` -> ``dev``)
    is the environment.

    Args:
        base_url: The ``E2E_BASE_URL`` value (possibly empty).

    Returns:
        The environment label used in table names.
    """
    if not base_url:
        return "dev"
    try:
        parsed = urllib.parse.urlparse(base_url)
        hostname = (parsed.hostname or "").lower()
    except ValueError:
        return "dev"
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return "dev"
    if hostname in ("kernelworx.app", "www.kernelworx.app"):
        return "prod"
    parts = hostname.split(".")
    if len(parts) >= 3:
        return parts[0]
    return "dev"


def _table_name(env_var: str, table_type: str) -> str:
    """Resolve one DynamoDB table name: the override, else the naming convention.

    The ``*_TABLE_NAME`` env var wins when set; otherwise the name resolves
    from the convention ``kernelworx-{type}-{region_abbrev}-{environment}``
    (e.g. ``kernelworx-units-ue1-dev``), with the region from ``TEST_REGION``
    and the environment from the ``E2E_BASE_URL`` hostname.

    Args:
        env_var: The override env var name (e.g. ``UNITS_TABLE_NAME``).
        table_type: The table's type token (e.g. ``unit-campaign-ledger``).

    Returns:
        The resolved table name.
    """
    override = os.getenv(env_var, "")
    if override:
        return override
    region = os.getenv("TEST_REGION", "") or "us-east-1"
    environment = _environment_from_base_url(os.getenv("E2E_BASE_URL", ""))
    return f"kernelworx-{table_type}-{_region_abbrev(region)}-{environment}"


def _base_instant() -> datetime:
    """The shared instant every event/slot window in this test offsets from.

    Anchored to tomorrow 06:00 in the unit's timezone rather than "now": the
    single-day create dialog can only express windows that fall on one
    calendar date, and a now-relative offset could straddle midnight in the
    unit's zone depending on when the suite runs.  Anchoring keeps every
    derived window (the +1h..+6h offsets below) on tomorrow in the unit's
    zone — SCHEDULED, whole-minute, and deterministic in any browser
    timezone.

    Returns:
        The anchored UTC instant, seconds and microseconds zeroed.
    """
    return datetime.fromisoformat(day_wall_instant(_UNIT_TIMEZONE, 1, "06:00").replace("Z", "+00:00"))


def _iso(moment: datetime) -> str:
    """A UTC instant as the canonical Zulu timestamp string.

    Args:
        moment: The instant to format.

    Returns:
        The ``%Y-%m-%dT%H:%M:%SZ`` rendering.
    """
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _wall_clock(instant: str, time_zone: str) -> str:
    """The calendar's wall-clock stamp for *instant* in *time_zone*.

    Mirrors the ICS builder's timezone formatter: ``YYYYMMDDTHHMMSS`` in the
    zone's local time with zero-padded 24-hour components (midnight renders
    ``00``), so the assertion holds regardless of the browser's timezone.

    Args:
        instant: An ISO UTC instant.
        time_zone: The IANA timezone the calendar renders in.

    Returns:
        The ``YYYYMMDDTHHMMSS`` wall-clock string.
    """
    moment = datetime.fromisoformat(instant.replace("Z", "+00:00"))
    return moment.astimezone(ZoneInfo(time_zone)).strftime("%Y%m%dT%H%M%S")


def _unfolded_ics_lines(ics_text: str) -> list[str]:
    """Split an .ics document into unfolded content lines.

    RFC 5545 folds long property lines with CRLF followed by a leading space
    on the continuation; rejoining the continuations restores the original
    property lines so each can be asserted in full.

    Args:
        ics_text: The raw .ics document text.

    Returns:
        The unfolded, non-empty content lines.
    """
    lines: list[str] = []
    for raw in ics_text.split("\r\n"):
        if raw.startswith(" ") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _extract_profile_and_campaign_ids(url: str) -> tuple[str, str]:
    """Parse *profile_id* and *campaign_id* from a seller campaign URL.

    Expected URL shape: ``/scouts/{profileId}/campaigns/{campaignId}[/...]``.

    Args:
        url: Full browser URL string.

    Returns:
        Tuple of ``(profile_id, campaign_id)`` with URL-decoding applied.
    """
    match = re.search(r"/scouts/([^/]+)/campaigns/([^/?#]+)", url)
    assert match, f"Expected /scouts/{{id}}/campaigns/{{id}} URL, got: {url}"
    return urllib.parse.unquote(match.group(1)), urllib.parse.unquote(match.group(2))


def _create_scout_profile(owner_page: Page, name: str) -> str:
    """Create a scout profile through the dashboard and return its profile id.

    Clicks the dashboard's *Create Scout* button, fills the *Scout Name*
    dialog field, submits, then opens the new profile's page to capture its
    id from the URL.

    Args:
        owner_page: Authenticated Playwright page for the owner.
        name: The new scout's display name.

    Returns:
        The decoded profile id from the ``/scouts/{id}`` URL.
    """
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard._create_scout_button().click()
    dialog = owner_page.get_by_role("dialog")
    owner_page.get_by_label("Scout Name").fill(name)
    owner_page.get_by_role("button", name="Create Scout").click()
    expect(dialog).to_be_hidden(timeout=_SETTLE_TIMEOUT_MS)
    dashboard.wait_for_loading()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(name)
    match = re.search(r"/scouts/([^/]+)", owner_page.url)
    assert match, f"Expected a /scouts/{{id}} URL after clicking the profile; got: {owner_page.url}"
    return urllib.parse.unquote(match.group(1))


def _create_seller_campaign(
    owner_page: Page,
    profile_id: str,
    profile_name: str,
    campaign_name: str,
    catalog_name: str,
) -> str:
    """Create a seller campaign selling from the seeded catalog; return its id.

    Opens the KNOWN seeded catalog's preview (so the campaign's catalog is
    preselected and its products match the unit campaign's ledger products)
    and selects the intended profile in the create-campaign page's picker —
    the same seeding flow as the custody suite.

    Args:
        owner_page: Authenticated Playwright page for the owner.
        profile_id: The seller profile's id (for the picker's data-value).
        profile_name: The seller profile's display name (diagnostics only).
        campaign_name: The new seller campaign's name.
        catalog_name: The seeded catalog to sell from.

    Returns:
        The decoded seller-campaign id from the post-creation URL.
    """
    catalogs = CatalogsPage(owner_page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    catalogs.view_catalog(catalog_name)

    owner_page.get_by_role("button", name="Create Campaign", exact=True).first.click()
    owner_page.wait_for_url("**/create-campaign**", timeout=_SETTLE_TIMEOUT_MS)
    OrderPage(owner_page).wait_for_loading()

    # Ensure the intended profile is selected (dropdown uses PROFILE#id values).
    profile_combobox = owner_page.get_by_role("combobox", name="Select Profile")
    expect(profile_combobox).to_be_visible(timeout=10_000)
    profile_combobox.click()
    listbox = owner_page.get_by_role("listbox")
    expect(listbox).to_be_visible(timeout=5_000)
    loading_option = listbox.locator('[role="option"]', has_text="Loading profiles...")
    enabled_options = listbox.locator('[role="option"]:not([aria-disabled="true"])')
    if loading_option.count() > 0:
        expect(loading_option).to_have_count(0, timeout=10_000)
    expect(enabled_options.first).to_be_visible(timeout=10_000)
    candidate_ids = {profile_id}
    if not profile_id.startswith(_PROFILE_PREFIX):
        candidate_ids.add(f"{_PROFILE_PREFIX}{profile_id}")
    value_selectors = ", ".join(f'[data-value="{candidate}"]' for candidate in sorted(candidate_ids))
    option = listbox.locator(f'[role="option"]:not([aria-disabled="true"]):is({value_selectors})')
    try:
        expect(option).to_be_visible(timeout=10_000)
    except AssertionError as exc:
        available = [el.get_attribute("data-value") for el in enabled_options.all()]
        raise AssertionError(
            f"Profile option for {profile_id!r} not found in create-campaign dropdown; available data-values: {available}"
        ) from exc
    option.click()
    expect(listbox).to_be_hidden(timeout=5_000)

    owner_page.get_by_label("Campaign Name").fill(campaign_name)
    owner_page.get_by_role("button", name="Create Campaign", exact=True).click()
    owner_page.wait_for_url("**/campaigns/**", timeout=_SETTLE_TIMEOUT_MS)
    OrderPage(owner_page).wait_for_loading()
    _, campaign_id = _extract_profile_and_campaign_ids(owner_page.url)
    return campaign_id


def _join_with_code(units: UnitsPage, owner_page: Page, join_code: str, seller_name: str) -> None:
    """Join *seller_name* through a unit campaign's join code (one click).

    Navigates to the join page (auto-looks-up the prefilled code), selects the
    seller profile, and clicks *Join Campaign*; asserts the success alert.  The
    seller campaign is not a client decision anymore — the server provisions or
    selects the profile's seller campaign inside the join.  The membership is
    what makes the scout an ACTIVE roster member (the *Sign Up Scout* dialog's
    roster) and ties the seller campaign to the unit campaign (the
    opportunities page's membership guard).

    Args:
        units: The UnitsPage wrapping the owner's browser page.
        owner_page: Authenticated Playwright page for the owner.
        join_code: The unit campaign's join code.
        seller_name: The seller profile to join with.
    """
    units.goto_join(join_code)
    expect(units.page.get_by_text("Status: Active").first).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    units.select_profile(seller_name)
    units.join_campaign()
    alert = owner_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    assert "successfully joined" in alert.inner_text().lower(), (
        f"Join success message expected; got: {alert.inner_text()!r}"
    )


# ---------------------------------------------------------------------------
# Zero-Scan resource cleaner
# ---------------------------------------------------------------------------


class _ShowAndSellResourceCleaner:
    """Zero-Scan teardown for the Show & Sell surface (no delete mutations exist).

    Mirrors the live suite's cleaner: for every tracked partition key, a
    base-table Query (``pk = :pk``, paginated) on BOTH the units table and
    the unit-campaign-ledger table plus a DeleteItem per item found.  Each
    identifier is swept under its prefix and on both tables; a unit campaign
    id already carries its ``UC#`` prefix, so it is swept as-is — never
    double-prefixed.  Show & Sell rows ride the ledger: event
    allocations/signups key off ``EVENT_LOOKUP#``/``SCOUT_COMMIT#``
    partitions, scout campaigns' membership guards ride ``CAMPAIGN_JOIN#``,
    and scout orders are swept from the orders table by campaignId.

    Table names resolve from the ``*_TABLE_NAME`` overrides or the
    ``kernelworx-{type}-{region_abbrev}-{environment}`` convention; on a
    localhost E2E base URL the environment falls back to ``dev`` and the
    run-scoped ids simply match nothing there (the ephemeral stack's own
    rows are purged by its teardown).
    """

    def __init__(self) -> None:
        """Initialize the empty tracked-id sets and lazy table cache."""
        self._units: set[str] = set()
        self._unit_campaigns: set[str] = set()  # UC#-prefixed ids, swept as-is
        self._join_codes: set[str] = set()
        self._scout_campaigns: set[str] = set()  # CAMPAIGN#-prefixed, swept
        self._scout_profiles: set[str] = set()  # PROFILE#-prefixed, swept
        self._events: set[str] = set()  # EVENT_LOOKUP# tracked
        self._ddb: Any = None
        self._tables: dict[str, Any] = {}

    def track_unit(self, unit_id: str) -> None:
        """Track a unit's ``UNIT#`` partition for the teardown sweep.

        Args:
            unit_id: The unit's bare identifier.
        """
        self._units.add(unit_id)

    def track_unit_campaign(self, unit_campaign_id: str) -> None:
        """Track a unit campaign's ledger partition and its unit's partition.

        The id is ``UC#<unitId>#<uuid>``; tracking it tracks its unit's
        ``UNIT#`` partition too (the unit id is the id's second segment).

        Args:
            unit_campaign_id: The unit campaign's prefixed identifier.
        """
        self.track_unit(unit_campaign_id.split("#")[1])
        self._unit_campaigns.add(unit_campaign_id)

    def track_join_code(self, join_code: str) -> None:
        """Track a join code's ``JOIN#`` pointer partition.

        Args:
            join_code: The unit campaign's join code.
        """
        self._join_codes.add(join_code)

    def track_scout_profile(self, profile_id: str) -> None:
        """Track a scout profile's ``SCOUT_COMMIT#`` signup partitions.

        Args:
            profile_id: The profile id (bare or prefixed; normalized).
        """
        self._scout_profiles.add(_prefixed(profile_id, _PROFILE_PREFIX))

    def track_scout_campaign(self, campaign_id: str) -> None:
        """Track a scout campaign's membership guards and linked orders.

        Args:
            campaign_id: The seller campaign id (bare or prefixed; normalized).
        """
        self._scout_campaigns.add(_prefixed(campaign_id, _CAMPAIGN_PREFIX))

    def track_show_and_sell(self, show_and_sell_id: str) -> None:
        """Track an event's ``EVENT_LOOKUP#`` allocation/signup partitions.

        Args:
            show_and_sell_id: The event's bare identifier.
        """
        self._events.add(show_and_sell_id)

    def _table(self, table_type: str) -> Any:
        """Lazily resolve and cache the table object for *table_type*.

        Args:
            table_type: A key of :data:`_TABLE_ENV_VARS`.

        Returns:
            The resolved boto3 table object.
        """
        name = _table_name(_TABLE_ENV_VARS[table_type], table_type)
        if name not in self._tables:
            if self._ddb is None:
                self._ddb = boto3.resource("dynamodb", region_name=os.environ.get("TEST_REGION", "us-east-1"))
            self._tables[name] = self._ddb.Table(name)
        return self._tables[name]

    def _purge_partition(self, pk: str) -> list[str]:
        """Query *pk* on both unit tables (paginated) and DeleteItem every item found.

        Args:
            pk: The partition key to sweep.

        Returns:
            Failure strings (empty when the sweep completed cleanly).
        """
        failures: list[str] = []
        for table_type in ("units", "unit-campaign-ledger"):
            table = self._table(table_type)
            try:
                key: dict[str, Any] | None = None
                while True:
                    kwargs: dict[str, Any] = {
                        "KeyConditionExpression": "pk = :pk",
                        "ExpressionAttributeValues": {":pk": pk},
                    }
                    if key is not None:
                        kwargs["ExclusiveStartKey"] = key
                    response = table.query(**kwargs)
                    for item in response.get("Items", []):
                        table.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
                    key = response.get("LastEvaluatedKey")
                    if key is None:
                        break
            except Exception as error:  # noqa: BLE001
                failures.append(f"purge {pk}: {error}")
        return failures

    def _purge_scout_orders(self, campaign_id: str) -> list[str]:
        """Query the orders table by campaignId (paginated, zero Scan) and delete rows.

        Both the tracked spelling and the bare ``CAMPAIGN#`` spelling are
        swept; whatever exists is deleted.

        Args:
            campaign_id: The scout campaign's prefixed identifier.

        Returns:
            Failure strings (empty when the sweep completed cleanly).
        """
        failures: list[str] = []
        table = self._table("orders")
        bare = campaign_id.rsplit("#", 1)[-1]
        for candidate in frozenset({campaign_id, f"{_CAMPAIGN_PREFIX}{bare}"}):
            try:
                key: dict[str, Any] | None = None
                while True:
                    kwargs: dict[str, Any] = {
                        "KeyConditionExpression": "campaignId = :cid",
                        "ExpressionAttributeValues": {":cid": candidate},
                    }
                    if key is not None:
                        kwargs["ExclusiveStartKey"] = key
                    response = table.query(**kwargs)
                    for item in response.get("Items", []):
                        table.delete_item(Key={"campaignId": item["campaignId"], "orderId": item["orderId"]})
                    key = response.get("LastEvaluatedKey")
                    if key is None:
                        break
            except Exception as error:  # noqa: BLE001
                failures.append(f"purge orders {candidate}: {error}")
        return failures

    def _pk_candidates(self, prefix: str, identifier: str) -> frozenset[str]:
        """Every plausible partition-key spelling for one identifier.

        The data model pins the prefix but whether the identifier is stored
        bare or already carries one is not pinned here; both spellings are
        swept and whatever exists is deleted.  A bare identifier collapses
        the two candidates to one.

        Args:
            prefix: The partition-key prefix (e.g. ``EVENT_LOOKUP#``).
            identifier: The tracked identifier (bare or prefixed).

        Returns:
            The candidate partition keys.
        """
        bare = identifier.rsplit("#", 1)[-1]
        return frozenset({f"{prefix}{identifier}", f"{prefix}{bare}"})

    def cleanup(self) -> list[str]:
        """Sweep every tracked partition key; return failure strings.

        Returns:
            Every failure collected across the sweeps (empty on a clean run).
        """
        failures: list[str] = []
        # UNIT# prefixes: unit rows (and the unit campaigns riding them).
        for unit_id in self._units:
            for pk in self._pk_candidates(_UNIT_PK, unit_id):
                failures.extend(self._purge_partition(pk))
        # UC# ledger rows: the unit campaign id already carries UC#, so sweep
        # it as-is — never double-prefix.
        for unit_campaign_id in self._unit_campaigns:
            failures.extend(self._purge_partition(unit_campaign_id))
        # JOIN# join-code pointers.
        for join_code in self._join_codes:
            for pk in self._pk_candidates(_JOIN_CODE_PK, join_code):
                failures.extend(self._purge_partition(pk))
        # CAMPAIGN_JOIN# scout-campaign membership guards and linked orders.
        for campaign_id in self._scout_campaigns:
            failures.extend(self._purge_scout_orders(campaign_id))
            for pk in self._pk_candidates(_CAMPAIGN_JOIN_PK, campaign_id):
                failures.extend(self._purge_partition(pk))
        # EVENT_LOOKUP# event allocation/signup rows.
        for show_and_sell_id in self._events:
            for pk in self._pk_candidates(_EVENT_PK, show_and_sell_id):
                failures.extend(self._purge_partition(pk))
        # SCOUT_COMMIT# scout signup rows.
        for profile_id in self._scout_profiles:
            for pk in self._pk_candidates(_SCOUT_COMMIT_PK, profile_id):
                failures.extend(self._purge_partition(pk))
        return failures


# ---------------------------------------------------------------------------
# Module-scoped state fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def _module_state() -> dict[str, str]:
    """Mutable dict shared across all tests in this module.

    Keys populated at runtime:
    * ``"suffix"``                 — the run-unique token in every name
    * ``"catalog_name"``           — the seeded Caramel catalog
    * ``"unit_id"`` / ``"unit_display_name"`` — the seeded unit
    * ``"unit_campaign_id"``       — the seeded unit campaign
    * ``"join_code"``              — the unit campaign's join code
    * ``"scout_name"`` / ``"scout_profile_id"`` /
      ``"scout_campaign_id"`` / ``"scout_campaign_name"`` — the scout stack
    """
    return {}


@pytest.fixture(scope="module")
def _show_sell_cleaner() -> Generator[_ShowAndSellResourceCleaner, None, None]:
    """Track this module's Show & Sell resources; purge them zero-Scan at teardown.

    Yields:
        The cleaner the seeding and feature tests track resources into.
    """
    cleaner = _ShowAndSellResourceCleaner()
    yield cleaner
    failures = cleaner.cleanup()
    if failures:
        _handle_cleanup_error(
            "Show & Sell smoke resource cleanup failed",
            RuntimeError("; ".join(failures)),
        )


# ---------------------------------------------------------------------------
# Tests — seeding (catalog, unit, timezone, unit campaign, scout, join)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_seed_catalog_unit_and_campaign(
    owner_page: Page,
    _module_state: dict[str, str],
    _show_sell_cleaner: _ShowAndSellResourceCleaner,
) -> None:
    """Seed the Caramel catalog, the unit, its timezone, and the unit campaign.

    The catalog carries the single product every Show & Sell allocation in
    this module reserves against (``Caramel`` @ 15.0); the unit's timezone is
    set to ``America/New_York`` so the event/slot windows and the calendar
    export all render in one fixed zone; the unit campaign's join code is
    captured by diffing the Campaigns tab's codes before and after its
    creation.
    """
    suffix = uuid4().hex[:8]
    catalog_name = f"Smoke Caramel {suffix}"
    unit_display_name = f"Smoke Show Sell {suffix}"
    unit_number = int(uuid4().hex[:6], 16) % 900_000 + 100_000

    catalogs = CatalogsPage(owner_page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    created = catalogs.create_catalog(catalog_name, [{"productName": _PRODUCT, "price": _PRODUCT_PRICE}])
    assert created == catalog_name, f"Catalog creation returned {created!r}; expected {catalog_name!r}"

    units = UnitsPage(owner_page)
    units.goto()
    assert units.create_unit("Pack", unit_number, "Denver", "CO", unit_display_name), (
        "A unique unit must create cleanly (no duplicate-metadata warning)"
    )
    units.open_unit(unit_display_name)
    match = re.search(r"/units/([^/]+)", owner_page.url)
    assert match, f"Expected a /units/{{unitId}} URL after View; got: {owner_page.url}"
    unit_id = match.group(1)

    campaign_name = f"Show Sell 2026 {suffix}"
    campaign_page = UnitCampaignPage(owner_page)

    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    codes_before = set(units.get_join_codes())
    unit_campaign_id = campaign_page.create_in_unit(unit_id, campaign_name, 2026, catalog_name)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    codes_after = set(units.get_join_codes())
    join_code = (codes_after - codes_before).pop()

    # The unit's timezone is the schedule's interpretation zone: the event
    # page's window renderings and the calendar export's DTSTART/DTEND all
    # carry it.
    units.switch_to_tab(UnitsPage.TAB_SETTINGS)
    owner_page.get_by_label("Timezone").fill(_UNIT_TIMEZONE)
    units.save_settings()

    _show_sell_cleaner.track_unit(unit_id)
    _show_sell_cleaner.track_unit_campaign(unit_campaign_id)
    _show_sell_cleaner.track_join_code(join_code)

    _module_state["suffix"] = suffix
    _module_state["catalog_name"] = catalog_name
    _module_state["unit_id"] = unit_id
    _module_state["unit_display_name"] = unit_display_name
    _module_state["unit_campaign_id"] = unit_campaign_id
    _module_state["unit_campaign_name"] = campaign_name
    _module_state["join_code"] = join_code


@pytest.mark.smoke
def test_scout_joins_unit_campaign(
    owner_page: Page,
    _module_state: dict[str, str],
    _show_sell_cleaner: _ShowAndSellResourceCleaner,
) -> None:
    """Create the scout profile and seller campaign, then join the unit campaign.

    The scout's seller campaign sells from the seeded catalog, so its
    products match the unit campaign's ledger products; joining through the
    join code makes the scout an ACTIVE roster member — the roster the event
    page's *Sign Up Scout* dialog picks from — and ties the seller campaign
    to the unit campaign so the scout's opportunities page lists the unit's
    Show & Sell events.
    """
    suffix = _require(_module_state, "suffix")
    catalog_name = _require(_module_state, "catalog_name")
    scout_name = f"ShowSell Scout {suffix}"
    scout_campaign_name = f"ShowSell Campaign {suffix}"

    scout_profile_id = _create_scout_profile(owner_page, scout_name)
    scout_campaign_id = _create_seller_campaign(
        owner_page,
        scout_profile_id,
        scout_name,
        scout_campaign_name,
        catalog_name,
    )

    _show_sell_cleaner.track_scout_profile(scout_profile_id)
    _show_sell_cleaner.track_scout_campaign(scout_campaign_id)

    units = UnitsPage(owner_page)
    _join_with_code(
        units,
        owner_page,
        _require(_module_state, "join_code"),
        scout_name,
    )

    _module_state["scout_name"] = scout_name
    _module_state["scout_profile_id"] = scout_profile_id
    _module_state["scout_campaign_id"] = scout_campaign_id
    _module_state["scout_campaign_name"] = scout_campaign_name


# ---------------------------------------------------------------------------
# Tests — SS-SM-05a: sequential allocation over-assignment + accessible help
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_allocation_warning_and_help_toggle(
    owner_page: Page,
    _module_state: dict[str, str],
    _show_sell_cleaner: _ShowAndSellResourceCleaner,
) -> None:
    """SS-SM-05a: sequential events over-assign stock; the warning is accessible.

    A receipt of 4 Caramel makes 4 boxes sellable.  The morning event
    (window ``[base+2h, base+4h)``) reserves 3: its allocation cell reads
    ``3 remaining, 0 sold (OPEN)`` against sellable 4, and no warning fires
    (3 <= 4 — an allocation reserves stock, it does not consume it).  The
    afternoon event (``[base+4h, base+6h)``, adjacent — the windows run in
    sequence) reserves 3 more: the sequential total 6 exceeds the 4 sellable
    boxes, so the warning panel reads
    ``Caramel: sellable 4, total assigned 6, overage 2``.  Its
    *Over-assignment help* toggle opens the explanation region by keyboard
    (focus + Enter: ``aria-expanded`` true, ``role="region"`` visible, the
    sequence/concurrency/priority text) and closes it by click.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    suffix = _require(_module_state, "suffix")
    base = _base_instant()

    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    campaign.record_receipt(_PRODUCT, 4)
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_SELLABLE) == 4

    ss = ShowAndSellPage(owner_page)
    morning_name = f"Morning Market {suffix}"
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    ss.create_event(morning_name, _iso(base + timedelta(hours=2)), _iso(base + timedelta(hours=4)))
    morning_id = ss.open_event(morning_name)
    _show_sell_cleaner.track_show_and_sell(morning_id)

    # The fresh event holds no allocation yet; reserving 3 of the 4 sellable
    # boxes leaves the sellable balance alone and raises no warning.
    assert ss.sellable_quantity(_PRODUCT) == 4
    assert ss.current_allocation(_PRODUCT) == "No allocation"
    assert not ss.has_warning_alert(), "A fresh event with no allocation must not warn"
    ss.set_target_quantity(_PRODUCT, 3)
    ss.save_allocations()
    expect(ss.allocation_row(_PRODUCT)).to_contain_text("3 remaining, 0 sold (OPEN)", timeout=_SETTLE_TIMEOUT_MS)
    assert ss.sellable_quantity(_PRODUCT) == 4, "An allocation reserves; it does not consume sellable stock"
    assert not ss.has_warning_alert(), "3 of 4 boxes assigned must not warn"

    afternoon_name = f"Afternoon Market {suffix}"
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    ss.create_event(afternoon_name, _iso(base + timedelta(hours=4)), _iso(base + timedelta(hours=6)))
    afternoon_id = ss.open_event(afternoon_name)
    _show_sell_cleaner.track_show_and_sell(afternoon_id)

    # The sequential total (3 + 3) exceeds the 4 sellable boxes: the warning
    # panel names the product, the sellable stock, the assigned total, and
    # the overage — and its help toggle is keyboard- and click-accessible.
    assert ss.sellable_quantity(_PRODUCT) == 4
    ss.set_target_quantity(_PRODUCT, 3)
    ss.save_allocations()
    expect(ss.allocation_row(_PRODUCT)).to_contain_text("3 remaining, 0 sold (OPEN)", timeout=_SETTLE_TIMEOUT_MS)
    alert = owner_page.locator(ShowAndSellPage._WARNING_ALERT_SELECTOR).first
    expect(alert).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    assert "Caramel: sellable 4, total assigned 6, overage 2" in alert.inner_text()

    button = ss.over_assignment_help_button()
    expect(button).to_have_attribute("aria-expanded", "false")
    expect(ss.help_region()).to_be_hidden()
    ss.open_help_by_keyboard()
    expect(button).to_have_attribute("aria-expanded", "true")
    expect(ss.help_region()).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    region_text = ss.help_region().inner_text()
    assert "Stock is assigned in sequence" in region_text
    assert "blocked concurrently" in region_text
    assert "earlier event keeps priority" in region_text
    ss.toggle_help_by_click()
    expect(button).to_have_attribute("aria-expanded", "false")
    expect(ss.help_region()).to_be_hidden()


# ---------------------------------------------------------------------------
# Tests — SS-SM-06: variable slots, capacity, signup, and the .ics export
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_slots_capacity_and_signup_ics(
    owner_page: Page,
    _module_state: dict[str, str],
    _show_sell_cleaner: _ShowAndSellResourceCleaner,
) -> None:
    """SS-SM-06: bulk-generated slot windows, capacities, and the calendar export.

    One event carries two adjacent half-open slots — the morning window
    (``[base+1h, base+3h)``, capacity 2) and the afternoon window
    (``[base+3h, base+5h)``, capacity 1) — created in ONE bulk *Generate
    Slots* mutation (2-hour length, capacity 2), then narrowed by editing the
    afternoon slot's capacity down to 1.  The dialogs collect no label: each
    admin slot card and each detail-view slot card is keyed by its window
    text.  The unit admin signs the roster scout up for the morning slot (the
    card's count chip reads ``1 / 2``); the parent's ``/show-sells`` hub lists
    the event with its available-slots summary (``2 slots open``) and the
    scout's signup chip, and drilling into ``/show-sells/:showAndSellId``
    shows the morning slot ``Signed Up`` and its *Download Calendar (.ics)*
    button yields a VCALENDAR document whose DTSTART/DTEND carry the unit's
    ``America/New_York`` wall clock (computed here through ``zoneinfo`` so the
    assertion holds in any browser timezone) and whose SUMMARY carries the
    location with no slot parenthetical and whose DESCRIPTION carries no Slot
    line — an unlabelled slot renders neither.  The scout then fills the
    afternoon slot from the detail view (``1 / 1`` + ``Full``), cancels it
    (``0 / 1`` + the *Sign Up* button returns), returns to the hub, and the
    *Include past Show & Sells* toggle refetches the list without losing the
    scheduled event.

    The calendar export now carries the booth-sheet deep link (the unfolded
    URL property and the DESCRIPTION's Booth Sales Sheet (PDF) reference both
    name /show-sells/<event_id>/booth-sheet), the detail view's *Download
    Booth PDF* action yields a real PDF, and the deep link itself lands on
    the booth-sheet route's highlighted *Booth Sales Sheet (Landscape PDF)*
    card with its own enabled *Download Booth PDF* action (the page's one-shot
    auto-download rides along).

    The hub visit also proves the conditional unit-admin surfaces: the
    sidebar carries *Show & Sells*, the hub header offers *Schedule Show &
    Sell*, and the administered unit's event card offers *Manage Event* — and
    a second event scheduled straight from the hub renders in the list.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    scout_name = _require(_module_state, "scout_name")
    unit_campaign_name = _require(_module_state, "unit_campaign_name")
    unit_display_name = _require(_module_state, "unit_display_name")
    suffix = _require(_module_state, "suffix")
    base = _base_instant()

    location_name = f"Community Library {suffix}"
    event_start = _iso(base + timedelta(hours=1))
    event_end = _iso(base + timedelta(hours=5))
    ss = ShowAndSellPage(owner_page)
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    ss.create_event(location_name, event_start, event_end)
    event_id = ss.open_event(location_name)
    _show_sell_cleaner.track_show_and_sell(event_id)

    # Two adjacent half-open slots tile the event window; the bulk *Generate
    # Slots* dialog creates them in ONE CreateShowAndSellSlots mutation (2-hour
    # length, capacity 2), then the afternoon slot's capacity is edited down to
    # 1 so the scout's self-signup can fill it.  Neither slot carries a label —
    # the card/row identity is its window text.
    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)
    morning_start = _iso(base + timedelta(hours=1))
    morning_end = _iso(base + timedelta(hours=3))
    afternoon_start = _iso(base + timedelta(hours=3))
    afternoon_end = _iso(base + timedelta(hours=5))
    morning_identity = ss.slot_window_text(morning_start, morning_end)
    afternoon_identity = ss.slot_window_text(afternoon_start, afternoon_end)
    ss.generate_slots("2 hours", 2)
    ss.edit_slot(afternoon_identity, afternoon_start, afternoon_end, 1, event_start)
    expect(ss.slot_card(morning_identity)).to_contain_text("0 / 2", timeout=_SETTLE_TIMEOUT_MS)
    expect(ss.slot_card(afternoon_identity)).to_contain_text("0 / 1", timeout=_SETTLE_TIMEOUT_MS)

    ss.signup_scout(morning_identity, scout_name)
    expect(ss.slot_card(morning_identity)).to_contain_text("1 / 2", timeout=_SETTLE_TIMEOUT_MS)

    # The parent's /show-sells hub lists the event with its available-slots
    # summary (morning 1/2 + afternoon 0/1 both open → "2 slots open") and the
    # scout's signup chip ("{scout_name}: 1 slot" — the admin-made morning
    # signup).
    ss.goto_show_sells()
    assert ss.has_page_title(ShowAndSellPage._PAGE_TITLE)
    card = ss.opportunity_card(location_name)
    expect(card).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    expect(card).to_contain_text("2 slots open", timeout=_SETTLE_TIMEOUT_MS)
    expect(card).to_contain_text(f"{scout_name}: 1 slot", timeout=_SETTLE_TIMEOUT_MS)

    # The conditional hub surfaces (unit-admin contract): the owner is both a
    # unit admin and a scout-profile parent, so the sidebar carries Show &
    # Sells, the hub header offers Schedule Show & Sell, and the administered
    # unit's event card carries Manage Event.
    assert ss.sidebar_has_show_and_sells(), "The unit admin's sidebar must carry Show & Sells"
    assert ss.has_hub_schedule_button(), "A unit admin with an active campaign must see Schedule Show & Sell"
    assert ss.has_hub_manage_event_button(), "An administered unit's event must offer Manage Event"

    # Schedule a second event straight from the hub (the unit-admin path):
    # when the account runs more than one active unit campaign the dialog
    # shows a Unit Campaign select — pick this run's campaign.  The event
    # rides the run-scoped unit campaign (the UC# ledger partition sweep
    # removes its rows); the returned id keeps its EVENT_LOOKUP# pointer row
    # tracked for teardown.
    hub_event_name = f"Hub Market {suffix}"
    hub_event_id = ss.schedule_event_from_hub(
        hub_event_name,
        _iso(base + timedelta(hours=6)),
        _iso(base + timedelta(hours=8)),
        campaign_label=unit_campaign_name,
    )
    _show_sell_cleaner.track_show_and_sell(hub_event_id)
    expect(ss.opportunity_card(hub_event_name)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    # Drill into the event's detail view (/show-sells/:showAndSellId): the
    # admin-made morning signup shows as Signed Up, and the calendar file
    # carries the unit's timezone wall clock.
    detail_id = ss.open_opportunity(location_name)
    assert detail_id == event_id, f"Hub drill-down targeted {detail_id!r}, expected {event_id!r}"
    morning_row = ss.opportunity_slot_row(location_name, morning_identity)
    expect(morning_row).to_contain_text(ShowAndSellPage._SIGNED_UP_CHIP, timeout=_SETTLE_TIMEOUT_MS)

    filename, ics_text = ss.download_signup_ics(location_name, morning_identity)
    assert re.fullmatch(r"show-and-sell-[a-z0-9-]+-\d{4}-\d{2}-\d{2}\.ics", filename), (
        f"Unexpected calendar filename {filename!r}"
    )
    lines = _unfolded_ics_lines(ics_text)
    assert "BEGIN:VCALENDAR" in lines
    assert "VERSION:2.0" in lines
    assert "PRODID:-//KernelWorx//Show and Sell//EN" in lines
    assert "CALSCALE:GREGORIAN" in lines
    assert "METHOD:PUBLISH" in lines
    assert "BEGIN:VEVENT" in lines
    assert any(re.fullmatch(r"UID:show-and-sell-.+@kernelworx\.org", line) for line in lines)
    assert any(re.fullmatch(r"DTSTAMP:\d{8}T\d{6}Z", line) for line in lines)
    assert f"DTSTART;TZID={_UNIT_TIMEZONE}:{_wall_clock(morning_start, _UNIT_TIMEZONE)}" in lines
    assert f"DTEND;TZID={_UNIT_TIMEZONE}:{_wall_clock(morning_end, _UNIT_TIMEZONE)}" in lines
    # An unlabelled slot adds no parenthetical to the SUMMARY and no Slot
    # line to the DESCRIPTION — the location stands alone.
    assert f"SUMMARY:Show & Sell: {location_name}" in lines
    assert f"LOCATION:{location_name}" in lines
    description = next(line for line in lines if line.startswith("DESCRIPTION:"))
    assert f"Unit: {unit_display_name}" in description
    assert f"\\nCampaign: {unit_campaign_name}" in description
    assert "Slot:" not in description
    # The calendar carries the booth-sheet deep link: the unfolded URL
    # property and the DESCRIPTION's Booth Sales Sheet (PDF) reference both
    # point at /show-sells/<event_id>/booth-sheet.
    booth_path = f"/show-sells/{event_id}/booth-sheet"
    url_lines = [line for line in lines if line.startswith("URL:")]
    assert any(booth_path in line for line in url_lines), (
        f"The .ics must carry the booth-sheet URL {booth_path!r}; URL lines: {url_lines!r}"
    )
    assert "Booth Sales Sheet (PDF):" in description, (
        f"The .ics DESCRIPTION must reference the booth sheet PDF: {description!r}"
    )

    # The detail view's Download Booth PDF action exports a real PDF file.
    pdf_name, pdf_bytes = ss.download_booth_pdf_from_opportunity()
    assert pdf_name.endswith(".pdf"), f"Booth PDF filename must end in .pdf, got {pdf_name!r}"
    assert pdf_bytes.startswith(b"%PDF-"), "Booth PDF must start with the %PDF- magic bytes"
    assert len(pdf_bytes) > 500, f"Booth PDF looks truncated ({len(pdf_bytes)} bytes)"

    # The scout fills the afternoon slot (capacity 1) from the detail view: the
    # card reads 1 / 1 and carries the Full chip; cancelling it releases the
    # seat and the Sign Up button returns.
    ss.sign_up_slot(location_name, afternoon_identity)
    afternoon_row = ss.opportunity_slot_row(location_name, afternoon_identity)
    expect(afternoon_row).to_contain_text("1 / 1", timeout=_SETTLE_TIMEOUT_MS)
    expect(afternoon_row).to_contain_text(ShowAndSellPage._FULL_CHIP, timeout=_SETTLE_TIMEOUT_MS)

    ss.cancel_signup_on_opportunities(location_name, afternoon_identity)
    expect(afternoon_row).to_contain_text("0 / 1", timeout=_SETTLE_TIMEOUT_MS)
    expect(afternoon_row.get_by_role("button", name="Sign Up", exact=True)).to_be_enabled(timeout=_SETTLE_TIMEOUT_MS)

    # Back to the hub: the scheduled event survives, and the Include-past
    # toggle refetches the list without losing it.
    ss.back_to_show_sells()
    expect(ss.opportunity_card(location_name)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    ss.toggle_include_past()
    expect(ss.opportunity_card(location_name)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    # The calendar-invite deep link lands on the booth-sheet route: the
    # highlighted landscape-PDF card and its Download Booth PDF action
    # render enabled (the page's one-shot auto-download rides along —
    # Playwright accepts it without blocking the navigation).
    ss.goto_booth_sheet(event_id)
    banner = ss.page.get_by_test_id(ShowAndSellPage._BOOTH_SHEET_BANNER_ID)
    expect(banner).to_contain_text(ShowAndSellPage._BOOTH_SHEET_HEADING, timeout=_SETTLE_TIMEOUT_MS)
    booth_pdf_button = banner.get_by_role("button", name=ShowAndSellPage._DOWNLOAD_BOOTH_PDF_BTN, exact=True)
    expect(booth_pdf_button).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    expect(booth_pdf_button).to_be_enabled(timeout=_SETTLE_TIMEOUT_MS)


# ---------------------------------------------------------------------------
# Tests — SS-SM-11: reschedule + pre-start cancellation (optional reason)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_reschedule_and_pre_start_cancellation(
    owner_page: Page,
    _module_state: dict[str, str],
    _show_sell_cleaner: _ShowAndSellResourceCleaner,
) -> None:
    """SS-SM-11: an unlocked event reschedules, and cancels without a reason.

    The edit dialog carries the event's window as prefilled *Date*/*Start*/*End*
    inputs (wall clock in the unit's timezone), so the admin can rename AND
    reschedule the event in one pass: the window moves +1 day (same wall-clock
    window), the signed-up slot shifts onto the new date preserving its wall
    clock, and the renamed card renders the NEW window.  Cancelling afterwards
    with a BLANK reason (the dialog's reason is optional) flips the card to
    *Cancelled*, drops the *Edit* / *Cancel Event* actions, and releases the
    signup (the Slots tab falls back to ``No signups yet.``).

    The slot's window sits at ``[base+3h, base+4h)`` — inside this event's
    window and clear of the earlier tests' lingering scout commitments (the
    SS-SM-06 signup's slot window ends at ``base+3h`` — adjacent half-open
    windows do not overlap), and after the reschedule the shifted slot lands
    a full day later, so the signup's commitment-conflict check passes in any
    test ordering.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    scout_name = _require(_module_state, "scout_name")
    suffix = _require(_module_state, "suffix")
    base = _base_instant()

    location_name = f"Community Center {suffix}"
    renamed_name = f"Community Center Updated {suffix}"
    event_start = _iso(base + timedelta(hours=2))
    event_end = _iso(base + timedelta(hours=5))
    ss = ShowAndSellPage(owner_page)
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    ss.create_event(location_name, event_start, event_end)
    event_id = ss.open_event(location_name)
    _show_sell_cleaner.track_show_and_sell(event_id)

    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)
    slot_start = _iso(base + timedelta(hours=3))
    slot_end = _iso(base + timedelta(hours=4))
    ss.add_slot(slot_start, slot_end, 2, event_start)
    slot_identity = ss.slot_window_text(slot_start, slot_end)
    ss.signup_scout(slot_identity, scout_name)
    expect(ss.slot_card(slot_identity)).to_contain_text("1 / 2", timeout=_SETTLE_TIMEOUT_MS)

    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)

    # The edit dialog now carries the event's window as prefilled Date/Start/End
    # inputs — editable, in the unit's wall clock — the reschedule path.
    dialog = ss.open_edit_dialog(location_name)
    date_field = dialog.get_by_label("Date")
    start_field = dialog.get_by_label("Start")
    end_field = dialog.get_by_label("End")
    expect(date_field).to_have_value(local_date(event_start, _UNIT_TIMEZONE), timeout=_ROW_TIMEOUT_MS)
    expect(start_field).to_have_value(local_time(event_start, _UNIT_TIMEZONE), timeout=_ROW_TIMEOUT_MS)
    expect(end_field).to_have_value(local_time(event_end, _UNIT_TIMEZONE), timeout=_ROW_TIMEOUT_MS)
    expect(date_field).to_be_editable(timeout=_ROW_TIMEOUT_MS)
    expect(start_field).to_be_editable(timeout=_ROW_TIMEOUT_MS)
    expect(end_field).to_be_editable(timeout=_ROW_TIMEOUT_MS)
    # Discard this pass — the reschedule below reopens the dialog and submits
    # the rename and the new window together.
    dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)

    # Reschedule +1 day past the anchored event day (same wall-clock window):
    # the slot shifts onto the new date preserving its wall clock, and the
    # renamed card renders the NEW window.
    reschedule_base = datetime.fromisoformat(day_wall_instant(_UNIT_TIMEZONE, 2, "06:00").replace("Z", "+00:00"))
    new_start = _iso(reschedule_base + timedelta(hours=2))
    new_end = _iso(reschedule_base + timedelta(hours=5))
    ss.reschedule_event(location_name, new_start, new_end, rename_to=renamed_name)

    # The slot followed the event onto the new date, signup intact.
    ss.goto_event(unit_id, unit_campaign_id, event_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)
    shifted_identity = ss.slot_window_text(
        _iso(reschedule_base + timedelta(hours=3)), _iso(reschedule_base + timedelta(hours=4))
    )
    expect(ss.slot_card(shifted_identity)).to_contain_text("1 / 2", timeout=_SETTLE_TIMEOUT_MS)

    # Cancelling with a BLANK reason: the dialog accepts it (the reason is
    # optional), the chip flips to Cancelled, and the Edit and Cancel Event
    # actions leave the card.
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    ss.cancel_event(renamed_name)
    cancelled_card = ss.event_card(renamed_name)
    expect(cancelled_card).to_contain_text(ShowAndSellPage._STATUS_CANCELLED, timeout=_SETTLE_TIMEOUT_MS)
    expect(cancelled_card.get_by_role("button", name="Edit", exact=True)).to_have_count(0, timeout=_SETTLE_TIMEOUT_MS)
    expect(cancelled_card.get_by_role("button", name="Cancel Event", exact=True)).to_have_count(
        0, timeout=_SETTLE_TIMEOUT_MS
    )

    # The blank-reason cancellation also released the signup.
    ss.goto_event(unit_id, unit_campaign_id, event_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)
    expect(ss.slot_card(shifted_identity)).to_contain_text(ShowAndSellPage._NO_SIGNUPS, timeout=_SETTLE_TIMEOUT_MS)
