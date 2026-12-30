# cspell:ignore disjointness DTSTART DTEND unshrunk
"""Smoke tests for the lane-1 remediation: action-label layout robustness,
shrunk datetime labels, and the §4.3 slot-gating correction.

Three deployed failures drove this module, each reproduced here against the
real browser:

* the unit campaign's **Stock** positions table crushed its Actions column,
  stacking *Record Receipt* / *Adjust Stock* / *Adjust On Order* on top of
  each other,
* the **Create Show & Sell** dialog's *Start*/*End* labels overlapped the
  ``datetime-local`` inputs' placeholder text,
* an **ACTIVE** event's **Slots & Signups** tab claimed "No slots configured
  yet" with no *Add Slot* control.

The third was the state-gating bug, not a styling one: the backend accepted
slot and signup writes only for ``SCHEDULED`` events (the old
``require_scheduled`` guard), while the rebuild plan (§4.3 of
``docs/SHOW_AND_SELL_REBUILD_PLAN.md``) blocks operational edits only for
``FINALIZED``/``CANCELLED`` — an ACTIVE event must accept slot creates,
deletes, signups, and sign-up cancels. The backend now enforces that rule
(``require_not_locked`` on the slot upsert/delete and signup paths), and
these tests drive the full lifecycle against a live ACTIVE event: create,
edit, and delete a slot and sign up / cancel a scout, then assert the
CANCELLED and FINALIZED events stay locked.

Layout assertions are geometric (bounding-box disjointness), not
screenshot-specific: the actions must stay on one non-overlapping line at
both a wide and a narrow viewport — in BOTH the positions table's compact
default view and its expanded twelve-metric view — and the shrunk labels
must clear the input boxes entirely. The FLOW-SS-12/13 surfaces (event
card, event detail header) were verified geometry-clean in a real browser
at desktop and phone viewports; the two tests at the end of this module
stretch them with a long location and the all-day single-day window so the
verification stands as a regression guard. The locked-event action matrix
is additionally pinned by the component tests
(``frontend/tests/components/showSell/EventSlotsAndSignupsSection.test.tsx``)
and the backend refusals by ``tests/unit/test_show_and_sell_schedule_ops.py``.

Seeding, teardown, and persona mapping mirror the schedule/ICS suite: the
owner account drives every persona (Alex -> ``owner_page``), everything
created is run-scoped and torn down by the module's zero-Scan cleaner
(Query/DeleteItem on the units and unit-campaign-ledger tables, scout orders
swept from the orders table), and the event windows are anchored to whole
hours in the unit's timezone — a per-test base of tomorrow 06:00, or the
single-day ACTIVE/all-day helpers — so the dialogs' minute-precision Date and
time inputs submit exactly the requested instants regardless of the browser's
timezone.
"""

# cspell:ignore DTSTART DTEND unshrunk disjointness

import os
import re
import urllib.parse
from collections.abc import Generator
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import boto3
import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.conftest import _handle_cleanup_error
from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.order_page import OrderPage
from tests.e2e.pages.show_and_sell_page import ShowAndSellPage
from tests.e2e.pages.show_and_sell_sales_page import ShowAndSellSalesPage
from tests.e2e.pages.unit_campaign_page import UnitCampaignPage
from tests.e2e.pages.units_page import UnitsPage
from tests.e2e.utils.mobile import use_mobile_viewport
from tests.e2e.utils.ui_geometry import expect_no_pairwise_overlap
from tests.e2e.utils.unit_time import (
    day_wall_instant,
    local_date,
    local_time,
    longest_single_day_window,
    single_day_active_window,
)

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

#: The narrow viewport the overlap proofs measure at (a tablet-width window:
#: wide enough for a real layout, narrow enough that the expanded
#: twelve-metric positions table must overflow and scroll).
_NARROW_VIEWPORT_WIDTH: int = 768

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
    unit's zone (or land in its past) depending on when the suite runs.
    Anchoring keeps every derived window (offsets +5h..+7h here) on tomorrow
    in the unit's zone — SCHEDULED, whole-minute, and deterministic in any
    browser timezone.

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
# Tests — lane-1 remediation: layout robustness + §4.3 slot gating
# ---------------------------------------------------------------------------

# The effective-status renderings shared by the campaign tab's event cards and
# the event page's header chip (ShowAndSellDetailPage.tsx renders STATUS_LABELS
# from ShowAndSellsSection.tsx — the chip-normalization follow-up aligned the
# two surfaces).
_STATUS_ACTIVE = "Active"
_STATUS_FINALIZED = "Finalized"

# A shrunk MUI label sits above its input; allow a small tolerance for
# border/underline geometry. The deployed bug's unshrunk label sat inside the
# input's box, on top of the placeholder text.
_LABEL_CLEARANCE_TOLERANCE_PX = 2.0


def _assert_boxes_disjoint(boxes: list[tuple[str, dict[str, float]]]) -> None:
    """Assert no two Playwright bounding boxes intersect.

    Args:
        boxes: ``(name, box)`` pairs; ``box`` is a ``bounding_box()`` result
            (``x``/``y``/``width``/``height``).
    """
    for index, (name_a, box_a) in enumerate(boxes):
        for name_b, box_b in boxes[index + 1 :]:
            overlaps_x = box_a["x"] < box_b["x"] + box_b["width"] and box_b["x"] < box_a["x"] + box_a["width"]
            overlaps_y = box_a["y"] < box_b["y"] + box_b["height"] and box_b["y"] < box_a["y"] + box_a["height"]
            assert not (overlaps_x and overlaps_y), f"{name_a!r} and {name_b!r} overlap: {box_a} vs {box_b}"


def _assert_label_clear_of_input(page: Page, dialog: Locator, label_text: str) -> None:
    """Assert the label above a date/time input clears its box.

    The deployed bug rendered the label on top of the input's placeholder
    text. With ``InputLabelProps.shrink`` the label floats above the input,
    so its box must end above the input's box (within tolerance).

    Args:
        page: The page hosting the dialog (the ``label[for=...]`` lookup).
        dialog: The open dialog.
        label_text: The input's label text (``Date`` / ``Start`` / ``End``).
    """
    input_field = dialog.get_by_label(label_text)
    input_id = input_field.get_attribute("id")
    assert input_id, f"No id on the {label_text!r} input; cannot resolve its label"
    label_box = page.locator(f'label[for="{input_id}"]').bounding_box()
    input_box = input_field.bounding_box()
    assert label_box is not None, f"The {label_text!r} label is not laid out"
    assert input_box is not None, f"The {label_text!r} input is not laid out"
    assert label_box["y"] + label_box["height"] <= input_box["y"] + _LABEL_CLEARANCE_TOLERANCE_PX, (
        f"The {label_text!r} label intersects the input: label {label_box}, input {input_box}"
    )


def _stable_action_boxes(row: Locator, names: tuple[str, ...], attempts: int = 6) -> list[tuple[str, dict[str, float]]]:
    """Measure the action buttons' boxes, re-measuring until the layout settles.

    A viewport resize (or a late data re-render) can shift the row between
    sequential ``bounding_box()`` calls; re-measuring until two consecutive
    readings agree within a pixel removes that transient from the assertion.
    A genuinely stable-but-wrong layout still fails the caller's checks.

    Args:
        row: The position row holding the buttons.
        names: The buttons' accessible names, in order.
        attempts: Maximum measurement rounds.

    Returns:
        The settled ``(name, box)`` pairs.
    """
    last: list[tuple[str, dict[str, float]]] | None = None
    for _ in range(attempts):
        boxes: list[tuple[str, dict[str, float]]] = []
        for name in names:
            box = row.get_by_role("button", name=name, exact=True).bounding_box()
            assert box is not None, f"The {name!r} button is not laid out"
            boxes.append((name, box))
        if last is not None and all(
            abs(previous["x"] - current["x"]) < 1 and abs(previous["y"] - current["y"]) < 1
            for (_, previous), (_, current) in zip(last, boxes)
        ):
            return boxes
        last = boxes
        row.page.wait_for_timeout(250)
    assert last is not None
    return last


def _assert_table_scrolls_horizontally(page: Page) -> None:
    """Assert the positions table overflows its container and scrolls sideways.

    The Stock tab renders one ``MuiTableContainer-root`` (it hosts
    ``InventoryPositionsSection`` alone), so the first match is the positions
    table.  Horizontal overflow is the mechanism that replaced the crushed
    Actions column: the twelve metric columns must widen the table past the
    viewport instead of compressing the action buttons into each other, so a
    regression that removes the scroll would resurface the original overlap.

    Args:
        page: The page hosting the positions table.
    """
    container = page.locator("div.MuiTableContainer-root").first
    expect(container).to_be_visible(timeout=_ROW_TIMEOUT_MS)
    metrics = container.evaluate("(node) => ({ scrollWidth: node.scrollWidth, clientWidth: node.clientWidth })")
    assert metrics["scrollWidth"] > metrics["clientWidth"], (
        "The expanded twelve-metric table must overflow and scroll horizontally "
        f"instead of crushing the Actions column; got {metrics}"
    )


@pytest.mark.smoke
def test_inventory_position_actions_never_overlap(
    owner_page: Page,
    _module_state: dict[str, str],
) -> None:
    """The positions table's Actions stay one non-overlapping line at any width.

    The deployed bug crushed the Actions column so *Record Receipt*,
    *Adjust Stock*, and *Adjust On Order* stacked on top of each other. The
    fix keeps the cell's content on one ``nowrap`` row (the table scrolls
    horizontally instead), so at both a wide and a narrow viewport the three
    buttons must be mutually disjoint and share one line.

    Both layouts are proven.  The compact DEFAULT view (six metric columns) is
    what a user lands on, and its three ``IconButton`` actions must stay
    disjoint at both widths.  The expanded twelve-metric view behind
    ``Show all columns`` is the wide-table case: the same three actions must
    stay on one line, and at the narrow viewport the table must overflow and
    scroll rather than compress the cell.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
    expect(campaign.position_row(_PRODUCT)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    action_names = ("Record Receipt", "Adjust Stock", "Adjust On Order")
    viewports = ((1440, 900), (_NARROW_VIEWPORT_WIDTH, 1024))

    for width, height in viewports:
        owner_page.set_viewport_size({"width": width, "height": height})
        row = campaign.position_row(_PRODUCT)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        boxes = _stable_action_boxes(row, action_names)
        _assert_boxes_disjoint(boxes)
        tops = [box["y"] for _, box in boxes]
        assert max(tops) - min(tops) < 4, f"The action buttons are not on one line at {width}px: tops {tops}"

    # The expanded twelve-metric view: same three actions, one line, and the
    # table scrolls horizontally instead of crushing the Actions cell.
    campaign.ensure_all_columns()
    expect(campaign.position_row(_PRODUCT)).to_be_visible(timeout=_ROW_TIMEOUT_MS)
    for width, height in viewports:
        owner_page.set_viewport_size({"width": width, "height": height})
        row = campaign.position_row(_PRODUCT)
        expect(row).to_be_visible(timeout=_ROW_TIMEOUT_MS)
        boxes = _stable_action_boxes(row, action_names)
        _assert_boxes_disjoint(boxes)
        tops = [box["y"] for _, box in boxes]
        assert max(tops) - min(tops) < 4, f"The expanded actions are not on one line at {width}px: tops {tops}"
        if width == _NARROW_VIEWPORT_WIDTH:
            _assert_table_scrolls_horizontally(owner_page)


@pytest.mark.smoke
def test_create_show_and_sell_date_labels_do_not_intersect(
    owner_page: Page,
    _module_state: dict[str, str],
) -> None:
    """The create dialog's Date/Start/End labels clear their date and time inputs.

    The deployed bug rendered the labels on top of the inputs' placeholder
    text. With ``InputLabelProps.shrink`` the labels float above the inputs,
    so each label's box must end above its input's box — before and after a
    value is typed.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    ss = ShowAndSellPage(owner_page)
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)

    ss.get_by_role_button(ShowAndSellPage._CREATE_BTN).click()
    dialog = ss.wait_for_dialog(ShowAndSellPage._CREATE_DIALOG_TITLE)
    _assert_label_clear_of_input(owner_page, dialog, "Date")
    _assert_label_clear_of_input(owner_page, dialog, "Start")
    _assert_label_clear_of_input(owner_page, dialog, "End")

    # Typing a value must not move the labels back over the inputs.
    base = _base_instant()
    start_at = _iso(base + timedelta(hours=2))
    end_at = _iso(base + timedelta(hours=5))
    dialog.get_by_label(ShowAndSellPage._LOCATION_LABEL).fill(f"Label Check {uuid4().hex[:6]}")
    dialog.get_by_label(ShowAndSellPage._DATE_LABEL).fill(local_date(start_at, _UNIT_TIMEZONE))
    dialog.get_by_label(ShowAndSellPage._START_LABEL).fill(local_time(start_at, _UNIT_TIMEZONE))
    dialog.get_by_label(ShowAndSellPage._END_LABEL).fill(local_time(end_at, _UNIT_TIMEZONE))
    _assert_label_clear_of_input(owner_page, dialog, "Date")
    _assert_label_clear_of_input(owner_page, dialog, "Start")
    _assert_label_clear_of_input(owner_page, dialog, "End")


@pytest.mark.smoke
def test_active_event_slot_management(
    owner_page: Page,
    _module_state: dict[str, str],
    _show_sell_cleaner: "_ShowAndSellResourceCleaner",
) -> None:
    """An ACTIVE event accepts the full slot lifecycle (§4.3), end to end.

    The deployed bug hid *Add Slot* entirely on an ACTIVE event ("No slots
    configured yet" with no control) because the backend refused slot writes
    outside ``SCHEDULED``. This test creates an event whose window already
    contains *now* (effective status ACTIVE), then drives the whole surface
    through real mutations: create a slot, edit it, sign a scout up, cancel
    the signup, and delete the slot. Each write is awaited on its GraphQL
    response so a server-side CONFLICT fails with the server's own message
    instead of a UI timeout.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    scout_name = _require(_module_state, "scout_name")
    suffix = _require(_module_state, "suffix")
    location = f"Active Event {suffix}"

    ss = ShowAndSellPage(owner_page)
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)

    # A single-day window that already contains now: the event is ACTIVE on
    # creation, and the single-date dialog can express it at any hour.
    event_start, event_end = single_day_active_window(_UNIT_TIMEZONE)
    ss.create_event(location, event_start, event_end)
    event_id = ss.open_event(location)
    _show_sell_cleaner.track_show_and_sell(event_id)

    # The status chip reads Active — the state the deployed bug locked out.
    expect(owner_page.get_by_text(_STATUS_ACTIVE, exact=True).first).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)

    # The screenshot bug: no Add Slot control at all. It must be there.
    add_button = ss.get_by_role_button(ShowAndSellPage._ADD_SLOT_BTN)
    expect(add_button).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    # Create the slot; the dialog's time labels must clear their inputs.
    # The dialog collects no label: time-only Start/End inherit the event's
    # date, and the card's identity is its window text.
    add_button.click()
    dialog = ss.wait_for_dialog(ShowAndSellPage._ADD_SLOT_DIALOG_TITLE)
    _assert_label_clear_of_input(owner_page, dialog, "Start")
    _assert_label_clear_of_input(owner_page, dialog, "End")
    expect(dialog.get_by_label("Label")).to_have_count(0)
    slot_start_dt = datetime.fromisoformat(event_start.replace("Z", "+00:00"))
    slot_end_dt = min(slot_start_dt + timedelta(hours=1), datetime.fromisoformat(event_end.replace("Z", "+00:00")))
    slot_start = _iso(slot_start_dt)
    slot_end = _iso(slot_end_dt)
    slot_identity = ss.slot_window_text(slot_start, slot_end)
    dialog.get_by_label(ShowAndSellPage._START_LABEL).fill(local_time(slot_start, _UNIT_TIMEZONE))
    dialog.get_by_label(ShowAndSellPage._END_LABEL).fill(local_time(slot_end, _UNIT_TIMEZONE))
    dialog.get_by_label(ShowAndSellPage._CAPACITY_LABEL).fill("2")
    submit = dialog.get_by_role("button", name=ShowAndSellPage._SAVE_SLOT_BTN, exact=True)
    ss._await_write(submit.click, "UpsertShowAndSellSlot")
    expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
    ss.wait_for_loading()
    card = ss.slot_card(slot_identity)
    expect(card).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    expect(card).to_contain_text("0 / 2", timeout=_SETTLE_TIMEOUT_MS)

    # Edit the slot: capacity 2 -> 3 (same window).
    card.get_by_role("button", name=ShowAndSellPage._EDIT_SLOT_BTN, exact=True).click()
    edit_dialog = ss.wait_for_dialog(ShowAndSellPage._EDIT_SLOT_DIALOG_TITLE)
    edit_dialog.get_by_label(ShowAndSellPage._CAPACITY_LABEL).fill("3")
    edit_submit = edit_dialog.get_by_role("button", name=ShowAndSellPage._SAVE_SLOT_BTN, exact=True)
    ss._await_write(edit_submit.click, "UpsertShowAndSellSlot")
    expect(edit_dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
    ss.wait_for_loading()
    expect(ss.slot_card(slot_identity)).to_contain_text("0 / 3", timeout=_SETTLE_TIMEOUT_MS)

    # Sign the scout up, then cancel the signup — both §4.3 operational edits.
    card = ss.slot_card(slot_identity)
    card.get_by_role("button", name=ShowAndSellPage._SIGNUP_SCOUT_BTN, exact=True).click()
    signup_dialog = ss.wait_for_dialog(ShowAndSellPage._SIGNUP_DIALOG_TITLE)
    ss._pick_select_option(ShowAndSellPage._SCOUT_LABEL, scout_name)
    signup_submit = signup_dialog.get_by_role("button", name=ShowAndSellPage._SIGNUP_SUBMIT_BTN, exact=True)
    ss._await_write(signup_submit.click, "SignupScoutForShowAndSellSlot")
    expect(signup_dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
    ss.wait_for_loading()
    expect(ss.slot_card(slot_identity)).to_contain_text("1 / 3", timeout=_SETTLE_TIMEOUT_MS)

    signup_row = (
        ss.slot_card(slot_identity).locator("p").filter(has_text=scout_name).first.locator("xpath=ancestor::div[1]")
    )
    cancel_button = signup_row.get_by_role("button", name=ShowAndSellPage._CANCEL_SIGNUP_BTN, exact=True)
    expect(cancel_button).to_be_visible(timeout=_ROW_TIMEOUT_MS)
    ss._await_write(cancel_button.click, "CancelShowAndSellSignup")
    ss.wait_for_loading()
    expect(ss.slot_card(slot_identity)).to_contain_text("0 / 3", timeout=_SETTLE_TIMEOUT_MS)

    # Delete the slot (activeCount is back to 0, so the guard allows it).
    delete_button = ss.slot_card(slot_identity).get_by_role("button", name=ShowAndSellPage._DELETE_SLOT_BTN, exact=True)
    ss._await_write(delete_button.click, "DeleteShowAndSellSlot")
    ss.wait_for_loading()
    expect(ss.slot_card(slot_identity)).to_have_count(0, timeout=_SETTLE_TIMEOUT_MS)
    # The empty state is a Locator assertion: expect() rejects the bool
    # has_slots_empty() helper outright (ValueError: Unsupported type).
    expect(ss.slots_empty_state()).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)


@pytest.mark.smoke
def test_unlabelled_slot_identity_survives_reload(
    owner_page: Page,
    _module_state: dict[str, str],
    _show_sell_cleaner: "_ShowAndSellResourceCleaner",
) -> None:
    """An unlabelled slot's identity is its window text — and it survives a reload.

    The dialogs collect no label: a slot card's header is its start–end
    window rendered in the unit's timezone, and the edit dialog's time-only
    inputs inherit the event's date.  This test creates such a slot on an
    ACTIVE event, edits its capacity through the dialog, reloads the whole
    page, and asserts the window identity still keys the card — the
    persisted start/end round-trip through ISO UTC in the unit's timezone —
    and that the reopened edit dialog re-derives its time-only values from
    the persisted window with no label anywhere in the dialog.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    suffix = _require(_module_state, "suffix")
    location = f"Reload Identity {suffix}"

    event_start, event_end = single_day_active_window(_UNIT_TIMEZONE)
    slot_start_dt = datetime.fromisoformat(event_start.replace("Z", "+00:00"))
    slot_end_dt = min(slot_start_dt + timedelta(hours=1), datetime.fromisoformat(event_end.replace("Z", "+00:00")))
    slot_start = _iso(slot_start_dt)
    slot_end = _iso(slot_end_dt)

    ss = ShowAndSellPage(owner_page)
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    ss.create_event(location, event_start, event_end)
    event_id = ss.open_event(location)
    _show_sell_cleaner.track_show_and_sell(event_id)

    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)
    add_button = ss.get_by_role_button(ShowAndSellPage._ADD_SLOT_BTN)
    add_button.click()
    dialog = ss.wait_for_dialog(ShowAndSellPage._ADD_SLOT_DIALOG_TITLE)
    expect(dialog.get_by_label("Label")).to_have_count(0)
    dialog.get_by_label(ShowAndSellPage._START_LABEL).fill(local_time(slot_start, _UNIT_TIMEZONE))
    dialog.get_by_label(ShowAndSellPage._END_LABEL).fill(local_time(slot_end, _UNIT_TIMEZONE))
    dialog.get_by_label(ShowAndSellPage._CAPACITY_LABEL).fill("2")
    dialog.get_by_role("button", name=ShowAndSellPage._SAVE_SLOT_BTN, exact=True).click()
    expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
    ss.wait_for_loading()

    slot_identity = ss.slot_window_text(slot_start, slot_end)
    card = ss.slot_card(slot_identity)
    expect(card).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    expect(card).to_contain_text("0 / 2", timeout=_SETTLE_TIMEOUT_MS)

    # Edit through the time-only dialog: same window, capacity 2 -> 3.
    card.get_by_role("button", name=ShowAndSellPage._EDIT_SLOT_BTN, exact=True).click()
    edit_dialog = ss.wait_for_dialog(ShowAndSellPage._EDIT_SLOT_DIALOG_TITLE)
    expect(edit_dialog.get_by_label("Label")).to_have_count(0)
    edit_dialog.get_by_label(ShowAndSellPage._CAPACITY_LABEL).fill("3")
    edit_dialog.get_by_role("button", name=ShowAndSellPage._SAVE_SLOT_BTN, exact=True).click()
    expect(edit_dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
    ss.wait_for_loading()
    expect(ss.slot_card(slot_identity)).to_contain_text("0 / 3", timeout=_SETTLE_TIMEOUT_MS)

    # A full page reload: the identity is derived from the persisted start/end,
    # not a stored label — the window text must key the card from scratch, and
    # the reopened edit dialog must re-derive its time-only values from the
    # persisted window on the event's date.
    owner_page.reload()
    ss.wait_for_loading()
    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)
    expect(ss.slot_card(slot_identity)).to_contain_text("0 / 3", timeout=_SETTLE_TIMEOUT_MS)
    ss.slot_card(slot_identity).get_by_role("button", name=ShowAndSellPage._EDIT_SLOT_BTN, exact=True).click()
    reopened = ss.wait_for_dialog(ShowAndSellPage._EDIT_SLOT_DIALOG_TITLE)
    expect(reopened.get_by_label("Label")).to_have_count(0)
    expect(reopened.get_by_label(ShowAndSellPage._START_LABEL)).to_have_value(local_time(slot_start, _UNIT_TIMEZONE))
    expect(reopened.get_by_label(ShowAndSellPage._END_LABEL)).to_have_value(local_time(slot_end, _UNIT_TIMEZONE))
    expect(reopened.get_by_label(ShowAndSellPage._CAPACITY_LABEL)).to_have_value("3")
    reopened.get_by_role("button", name="Cancel", exact=True).click()
    expect(reopened).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)


@pytest.mark.smoke
def test_cancelled_event_is_locked(
    owner_page: Page,
    _module_state: dict[str, str],
    _show_sell_cleaner: "_ShowAndSellResourceCleaner",
) -> None:
    """A CANCELLED event keeps its slots but offers no slot management (§4.3).

    The slot is added while the event is still SCHEDULED, then the event is
    cancelled. The slots tab must still render the slot card (history stays
    visible) but drop every action: no *Add Slot*, no *Edit*, no *Delete*, no
    *Sign Up*.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    suffix = _require(_module_state, "suffix")
    base = _base_instant()
    location = f"Cancelled Lock {suffix}"

    ss = ShowAndSellPage(owner_page)
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)

    # A future window: SCHEDULED, so the slot add is legal on any backend.
    event_start = _iso(base + timedelta(hours=5))
    event_end = _iso(base + timedelta(hours=7))
    ss.create_event(location, event_start, event_end)
    event_id = ss.open_event(location)
    _show_sell_cleaner.track_show_and_sell(event_id)

    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)
    slot_start = _iso(base + timedelta(hours=5))
    slot_end = _iso(base + timedelta(hours=6))
    ss.add_slot(slot_start, slot_end, 2, event_start)
    slot_identity = ss.slot_window_text(slot_start, slot_end)

    # Cancel the event from the campaign tab.
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    ss.cancel_event(location, "Remediation lock check")
    expect(ss.event_card(location)).to_contain_text(ShowAndSellPage._STATUS_CANCELLED, timeout=_SETTLE_TIMEOUT_MS)

    # Back on the event: the slot survives, every action is gone.
    ss.goto_event(unit_id, unit_campaign_id, event_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)
    expect(ss.get_by_role_button(ShowAndSellPage._ADD_SLOT_BTN)).to_have_count(0, timeout=_SETTLE_TIMEOUT_MS)
    card = ss.slot_card(slot_identity)
    expect(card).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    for button_name in (
        ShowAndSellPage._EDIT_SLOT_BTN,
        ShowAndSellPage._DELETE_SLOT_BTN,
        ShowAndSellPage._SIGNUP_SCOUT_BTN,
    ):
        expect(card.get_by_role("button", name=button_name, exact=True)).to_have_count(0, timeout=_SETTLE_TIMEOUT_MS)


@pytest.mark.smoke
def test_finalized_event_is_locked(
    owner_page: Page,
    _module_state: dict[str, str],
    _show_sell_cleaner: "_ShowAndSellResourceCleaner",
) -> None:
    """A FINALIZED event offers no slot management (§4.3).

    A zero-activity event with a past window finalizes in one click (no
    products were ever allocated or sold, so no returns are required and the
    cash pool is $0). After finalization the status chip reads Finalized and
    the Slots tab drops *Add Slot*; the per-slot-action matrix for locked
    events is pinned by the component tests, and the backend refusals by the
    unit tests.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    suffix = _require(_module_state, "suffix")
    location = f"Finalized Lock {suffix}"

    sales = ShowAndSellSalesPage(owner_page)
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SHOW_SELLS)
    # A past window: the event is ENDED, the only state finalization accepts.
    # Anchored to yesterday in the unit's timezone — a now-relative offset
    # could land in today or cross midnight, and the single-day dialog wants
    # whole calendar days.
    event_id = sales.create_event(
        location,
        day_wall_instant(_UNIT_TIMEZONE, -1, "08:00"),
        day_wall_instant(_UNIT_TIMEZONE, -1, "09:00"),
    )
    _show_sell_cleaner.track_show_and_sell(event_id)

    sales.switch_to_tab(ShowAndSellSalesPage.TAB_FINALIZATION)
    sales.finalize(expected_version=1)

    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SLOTS)
    expect(owner_page.get_by_text(_STATUS_FINALIZED, exact=True).first).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    expect(sales.get_by_role_button(ShowAndSellPage._ADD_SLOT_BTN)).to_have_count(0, timeout=_SETTLE_TIMEOUT_MS)


# ---------------------------------------------------------------------------
# Tests — long-text stress for the FLOW-SS-12/13 surfaces
# ---------------------------------------------------------------------------

# The proof suite's seed world uses a short location ("Proof Active Event
# <suffix>") and a 3-hour window; the reported defect class (datetime text
# colliding with chips/actions) is most likely to surface under long text,
# so these tests stretch both surfaces — a 94-character location (the
# backend caps location names at 120 characters, MAX_LOCATION_NAME_LEN, and
# the 8-character run suffix must fit under it) and the all-day single-day
# window — before measuring the same pairs the proof suite measures, at
# desktop and at the 390x844 phone viewport.
_LONG_LOCATION = "Community Center for the Arts, Sciences, and Historic Preservation Annual Fundraising Showcase"
_WINDOW_DASH = "–"


def _event_card_geometry_pairs(card: Locator) -> list[tuple[str, Locator]]:
    """The event card's window line vs every chip and its Open Event, Edit, and Cancel Event actions.

    Mirrors the proof suite's ``_event_card_pairs`` (kept local so this
    module stays self-contained): the window line is the only ``p`` pairing
    the two instants with the production en dash.

    Args:
        card: The event card locator.

    Returns:
        ``(label, locator)`` pairs for :func:`expect_no_pairwise_overlap`.
    """
    window = card.locator("p").filter(has_text=_WINDOW_DASH).first
    pairs: list[tuple[str, Locator]] = [("event card window line", window)]
    chips = card.locator(".MuiChip-root")
    for index in range(chips.count()):
        pairs.append((f"event card chip #{index}", chips.nth(index)))
    pairs.append(("Open Event action", card.get_by_role("button", name="Open Event", exact=True)))
    # The only caller measures an ACTIVE event (the all-day window contains
    # now), which both isEditable and isCancellable admit: Edit and Cancel
    # Event render beside Open Event and join the measured pairs.
    pairs.append(("Edit action", card.get_by_role("button", name="Edit", exact=True)))
    pairs.append(("Cancel Event action", card.get_by_role("button", name="Cancel Event", exact=True)))
    return pairs


@pytest.mark.smoke
def test_event_card_long_text_never_overlap(
    owner_page: Page,
    _module_state: dict[str, str],
    _show_sell_cleaner: "_ShowAndSellResourceCleaner",
) -> None:
    """A long location + all-day single-day window never overlap on the event card (FLOW-SS-12).

    The card stacks its lines in a vertical ``Stack`` and wraps its
    chip/action row (``flexWrap: 'wrap'``), so long text must push layout,
    never interleave: the window line, every chip, and the *Open Event*,
    *Edit*, and *Cancel Event* actions stay pairwise disjoint at both the
    desktop and the phone viewport.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    suffix = _require(_module_state, "suffix")
    location = f"{_LONG_LOCATION} {suffix}"

    ss = ShowAndSellPage(owner_page)
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    # An ACTIVE event carrying the all-day single-day window: the longest
    # window text the single-day model can render (today 00:00–23:59 in the
    # unit's timezone, which contains now at every hour but the last).
    start_at, end_at = longest_single_day_window(_UNIT_TIMEZONE)
    ss.create_event(location, start_at, end_at)
    event_id = ss.open_event(location)
    _show_sell_cleaner.track_show_and_sell(event_id)
    _module_state["long_event_id"] = event_id

    # open_event navigated to the event page; the card lives on the campaign
    # tab — go back before measuring it.
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    card = ss.event_card(location)
    expect(card).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    # Desktop first (the context default), then the phone viewport + UA.
    expect_no_pairwise_overlap(_event_card_geometry_pairs(card))
    use_mobile_viewport(owner_page)
    expect_no_pairwise_overlap(_event_card_geometry_pairs(card))


@pytest.mark.smoke
def test_event_header_long_text_never_overlap(
    owner_page: Page,
    _module_state: dict[str, str],
) -> None:
    """A long location + all-day single-day window never overlap on the event header (FLOW-SS-13).

    The header's ``PageHeader`` stacks the title/subtitle block and the
    action (status chip + *Printable Sheets*) as wrapping flex items, so the
    long window subtitle, the status chip, and the button stay pairwise
    disjoint at both viewports.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    event_id = _require(_module_state, "long_event_id")

    ss = ShowAndSellPage(owner_page)
    ss.goto_event(unit_id, unit_campaign_id, event_id)

    def pairs() -> list[tuple[str, Locator]]:
        subtitle = owner_page.get_by_text(re.compile(r"\d{1,2}:\d{2}.*" + _WINDOW_DASH + r".*·")).first
        expect(subtitle).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
        return [
            ("event header window subtitle", subtitle),
            ("event header status chip", owner_page.get_by_text(_STATUS_ACTIVE, exact=True).first),
            ("Printable Sheets action", owner_page.get_by_role("button", name="Printable Sheets", exact=True)),
        ]

    expect_no_pairwise_overlap(pairs())
    use_mobile_viewport(owner_page)
    expect_no_pairwise_overlap(pairs())
