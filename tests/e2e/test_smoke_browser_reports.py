"""Smoke tests for the browser reports surface (unit reports + scout report).

Story coverage (the reports contract the Units/Scout reports reorg ships —
the unit reports live under ``/units/:unitId/reports/:unitCampaignId`` and
the scout report under ``/scouts/:profileId/campaigns/:campaignId/reports``):

* SS-SM-10 — the Inventory & Council Needs tab lists every product position
  with BOTH council-need readings visible; the unit's basis chip names the
  primary reading, switching the unit's ``councilNeedBasis`` to *After
  Assignments* re-labels the chip and moves the ``(Primary)`` annotation, a
  *Kernel Stock* fulfillment draws the stock down (demand falls, both need
  readings re-derive), and a *Council Direct* fulfillment leaves the kernel
  balance and the on-order counter alone.  The Inventory CSV/XLSX exports
  then reconcile cell-for-cell with the rendered screen values.
* Seller & Scout exports — the Seller Report tab reconciles one scout's
  $20.00 individual order with its $30.00 Show & Sell approved credit into
  the $50.00 grand total across the chips, the summary table, and the
  CSV/XLSX exports; the formula-payload seller name comes back from every
  export neutralized (leading apostrophe) and never as a live formula.  The
  Scout Campaign report renders the same $30.00 credit participant-safe
  (ZERO finalization identifiers anywhere) beside the customer's own order
  row, and its six-sheet workbook (Orders + the five participant-safe
  sheets) carries the same money.

Persona mapping
---------------
Alex -> ``owner_page`` (unit admin, scout-profile owner, and the scout
persona itself — every scout-facing surface here is driven by the admin's
own account, the same pattern as the sales and scheduling suites).

Interpretation notes
--------------------
* Seeding runs through the app's own GraphQL-backed browser surfaces (the
  reference suites' convention — the e2e suite has no direct GraphQL
  client); the ledger writes for the ENDED credit event's slot/signups are
  the one direct-DynamoDB exception, copied from the sales suite's
  ``_seed_slots_and_signups``.
* The report test ids, table aria-labels, and chip labels are the contract
  pinned by the reports components; the suite asserts the contract's
  shapes, so a runtime pass needs the reports wiring deployed.
* Units, unit campaigns, scout profiles, seller campaigns, and catalogs
  have no delete operation reachable from the browser boundary, so
  everything created here is run-scoped (unique suffixes) and torn down by
  a per-test zero-Scan cleaner: base-table Queries (``pk = :pk``,
  paginated) plus DeleteItems on the units and unit-campaign-ledger
  tables, the scout orders swept from the orders table by campaignId, and
  the unit's payment QR objects swept from the exports bucket.  Cleanup failures warn, or hard-fail under
  ``E2E_FAIL_ON_CLEANUP_ERROR`` — the same contract as conftest's global
  cleanup.  The scout profiles, seller campaigns, and the catalog stay
  run-scoped for the global harness, exactly as the sales suite leaves
  them.
"""

# cspell:ignore addinivalue

import os
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import boto3
import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import _handle_cleanup_error
from tests.e2e.pages.browser_reports_page import BrowserReportsPage, parse_csv_rows, parse_xlsx_sheets
from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.order_page import OrderPage
from tests.e2e.pages.show_and_sell_page import ShowAndSellPage
from tests.e2e.pages.show_and_sell_sales_page import ShowAndSellSalesPage
from tests.e2e.pages.unit_campaign_page import UnitCampaignPage
from tests.e2e.pages.units_page import UnitsPage
from tests.e2e.utils.unit_time import day_wall_instant

# Register the module's `e2e` marker with the active pytest config at import
# time (collection), before the decorators below evaluate.  The e2e suite's
# effective config (tests/e2e/pytest.ini) runs --strict-markers and registers
# only `smoke`/`slow`; outside a pytest run `pytest.mark._config` is None and
# this block is inert, so importing the module for linting stays safe.
_cfg = getattr(pytest.mark, "_config", None)
if _cfg is not None:
    _cfg.addinivalue_line("markers", "e2e: end-to-end browser test")

# The seeded catalog sells the same two products in both stories: Butter at
# $20.00 (2000 cents — story 1's order is 10 of them, story 2's is one) and
# Caramel at $30.00 (3000 cents — the credit event's sale product).
_CATALOG_PRODUCTS: list[dict[str, object]] = [
    {"productName": "Butter", "price": 20.0},
    {"productName": "Caramel", "price": 30.0},
]

# The partition-key prefixes the data model writes — the same vocabulary the
# sales suite's cleaner sweeps (see its module docstring).
_UNIT_PK = "UNIT#"
_JOIN_CODE_PK = "JOIN#"
_CAMPAIGN_JOIN_PK = "CAMPAIGN_JOIN#"
_EVENT_PK = "EVENT_LOOKUP#"
_SCOUT_COMMIT_PK = "SCOUT_COMMIT#"
_PROFILE_PREFIX = "PROFILE#"
_CAMPAIGN_PREFIX = "CAMPAIGN#"

# The DynamoDB tables the zero-Scan teardown queries, keyed by the env var
# that overrides the resolved name.  Without an override each resolves from
# the kernelworx-{type}-{region_abbrev}-{environment} convention.
_TABLE_ENV_VARS: dict[str, str] = {
    "units": "UNITS_TABLE_NAME",
    "unit-campaign-ledger": "UNIT_CAMPAIGN_LEDGER_TABLE_NAME",
    "orders": "ORDERS_TABLE_NAME",
}

# The unit payment QR uploads land under this S3 prefix (src/domain/units.py);
# these stories upload no QR, but the cleaner mirrors the sales suite's sweep.
_QR_PREFIX_TEMPLATE: str = "payment-qr-codes/units/{unit_id}/"

# The spreadsheet formula payload every export must neutralize: a leading
# apostrophe (the exporter's formula-trigger escape), never a live formula.
_FORMULA_PAYLOAD: str = "=CMD|' /C calc'!A0"
_FORMULA_TRIGGERS: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r", "\n")

# The screen header -> export header map for the Inventory & Council table:
# the screen's short display names (the unit's primary need column carries a
# `` (Primary)`` annotation the parity check strips) against the builder's
# long export names.
_INVENTORY_SCREEN_TO_EXPORT: dict[str, str] = {
    "Product": "Product",
    "Physical": "Kernel Physical",
    "Sellable": "Sellable Kernel",
    "Assigned": "Assigned Open",
    "Unassigned": "Unassigned Kernel",
    "With Scout": "With Scout",
    "Total Unit-Owned": "Total Unit Owned Undelivered",
    "On Order": "Council On Order",
    "Unfulfilled Demand": "Unfulfilled Individual",
    "Actual Demand": "Actual Council Demand",
    "Physical Stock Need": "Physical Stock Council Need",
    "After Assignments Need": "After Assignments Council Need",
}

# One run id per module invocation; each test's resources carry a per-test
# suffix off it, so the two stories never collide even within one run.
RUN_ID: str = uuid4().hex[:8]

_ROW_TIMEOUT_MS: int = 10_000
_SETTLE_TIMEOUT_MS: int = 15_000

# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _prefixed(identifier: str, prefix: str) -> str:
    """The database-prefixed spelling of a browser-URL id (``PROFILE#<uuid>``).

    The ids that arrive from the browser URLs are bare; the database rows
    carry the entity prefix.  The signup rows seeded for the credit events
    carry the prefixed spelling (the ``_signup_key`` contract), and tracking
    the prefixed form lets the cleaner's bare/prefixed partition-key sweep
    cover both spellings.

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

    A bare hostname (``localhost``) or an unparseable URL falls back to
    ``dev``; the bare ``kernelworx.app``/``www.kernelworx.app`` hosts are
    ``prod``; a multi-part hostname's first label is the environment.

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
    from ``kernelworx-{type}-{region_abbrev}-{environment}`` with the region
    from ``TEST_REGION`` and the environment from the ``E2E_BASE_URL``
    hostname.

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


#: The unit's IANA timezone — seeded on each unit's Settings tab so the
#: create dialog's wall-clock inputs and the schedule renderings resolve
#: against it (the page objects default to the same zone).
_UNIT_TIMEZONE: str = "America/New_York"


def _base_instant() -> datetime:
    """The shared instant every past event window in this test offsets from.

    Anchored to yesterday 23:00 in the unit's timezone rather than "now":
    the single-day create dialog can only express windows that fall on one
    calendar date, and a now-relative offset of −13h..−9h could straddle
    midnight in the unit's zone depending on when the suite runs.  Anchoring
    keeps every derived past window on yesterday in the unit's zone —
    ENDED, whole-minute, and deterministic in any browser timezone.  (The one
    future-window test anchors to tomorrow 10:00 directly — a now-relative
    +24h..+27h offset crosses midnight.)

    Returns:
        The anchored UTC instant, seconds and microseconds zeroed.
    """
    return datetime.fromisoformat(day_wall_instant(_UNIT_TIMEZONE, -1, "23:00").replace("Z", "+00:00"))


def _iso(moment: datetime) -> str:
    """A UTC instant as the canonical Zulu timestamp string.

    Args:
        moment: The instant to format.

    Returns:
        The ``%Y-%m-%dT%H:%M:%SZ`` rendering.
    """
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _unique_unit_number() -> int:
    """A five-digit unit number unlikely to collide with existing units.

    The unit's type/number/city/state metadata must stay unique across the
    shared dev stack; a random five-digit number keeps two runs of this
    module from colliding (the create dialog warns on a duplicate).

    Returns:
        An integer in [100000, 999999].
    """
    return int(uuid4().hex[:6], 16) % 900_000 + 100_000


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
    and selects the intended profile in the create-campaign page's picker.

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
    match = re.search(r"/scouts/([^/]+)/campaigns/([^/?#]+)", owner_page.url)
    assert match, f"Expected a /scouts/{{id}}/campaigns/{{id}} URL; got: {owner_page.url}"
    return urllib.parse.unquote(match.group(2))


def _join_with_code(units: UnitsPage, owner_page: Page, join_code: str, seller_name: str) -> None:
    """Join *seller_name* through a unit campaign's join code (one click).

    Navigates to the join page (auto-looks-up the prefilled code), selects the
    seller profile, and clicks *Join Campaign*; asserts the success alert.
    The seller campaign is not a client decision anymore — the server
    provisions or selects the profile's seller campaign inside the join — so
    the seeded campaign is picked up automatically when it is the profile's
    joinable campaign on the unit campaign's catalog.  The membership is what
    makes the scout an ACTIVE roster member and ties the seller campaign to
    the unit campaign.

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
    assert "successfully joined" in alert.inner_text().lower(), f"Join success expected; got: {alert.inner_text()!r}"


def _seed_slots_and_signups(
    cleaner: "_BrowserReportsCleaner",
    unit_campaign_id: str,
    event_id: str,
    slot_id: str,
    label: str,
    start_at: str,
    end_at: str,
    scouts: list[tuple[str, str]],
) -> None:
    """Seed one slot and its ACTIVE signups straight into the ledger.

    Slot upsert and scout signup both require a SCHEDULED effective status,
    which a past-window (ENDED) event can never hold — so the credit event's
    slot map (written onto the event row) and its signup rows (the exact
    shape ``_signup_row`` builds) land via direct DynamoDB writes, and the
    real ``confirmShowAndSellWork`` mutation — allowed on ENDED — supplies
    the confirmed minutes the payout rules read.  The signup rows carry the
    database-prefixed profile/campaign spellings (the ``_signup_key``
    contract), and the slot spans the event's whole window so the
    confirmable minutes cover every scout's entry.

    Args:
        cleaner: The per-test cleaner (its ledger table is the write target).
        unit_campaign_id: The unit campaign's ``UC#``-prefixed ledger partition.
        event_id: The event's bare identifier (the ``EVENT#`` sort key suffix).
        slot_id: The slot's identifier (unique within the event).
        label: The slot's display label.
        start_at: ISO UTC instant the slot opens (the event's window start).
        end_at: ISO UTC instant the slot closes (the event's window end).
        scouts: ``(prefixed profile id, prefixed campaign id)`` pairs.
    """
    table = cleaner.ledger_table()
    now = _iso(datetime.now(timezone.utc))
    slot: dict[str, Any] = {
        "slotId": slot_id,
        "label": label,
        "startAt": start_at,
        "endAt": end_at,
        "capacity": len(scouts),
        "activeCount": len(scouts),
        "version": 1,
    }
    table.update_item(
        Key={"pk": unit_campaign_id, "sk": f"EVENT#{event_id}"},
        UpdateExpression="SET slots = :slots",
        ExpressionAttributeValues={":slots": [slot]},
    )
    for profile_id, campaign_id in scouts:
        table.put_item(
            Item={
                "pk": unit_campaign_id,
                "sk": f"SIGNUP#{event_id}#{slot_id}#{profile_id}",
                "status": "ACTIVE",
                "actualMinutes": 0,
                "version": 1,
                "campaignId": campaign_id,
                "profileId": profile_id,
                "showAndSellId": event_id,
                "slotId": slot_id,
                "unitCampaignId": unit_campaign_id,
                "createdAt": now,
                "updatedAt": now,
            }
        )


class _BrowserReportsCleaner:
    """Zero-Scan teardown for the reports surface (no delete mutations exist).

    Mirrors the sales suite's cleaner: for every tracked partition key, a
    base-table Query (``pk = :pk``, paginated) on BOTH the units table and
    the unit-campaign-ledger table plus a DeleteItem per item found.  The
    sale rows ride the ledger partition (``SALE#`` sort keys), so the ledger
    sweep covers them.  Scout orders are swept from the orders table by
    campaignId, and the unit's uploaded payment QR objects are swept from
    the exports bucket under ``payment-qr-codes/units/{unitId}/`` (a missing
    bucket means nothing was uploaded and counts as clean).  One cleaner
    instance per test, torn down in that test's ``finally`` block.
    """

    def __init__(self) -> None:
        """Initialize the empty tracked-id sets and lazy client caches."""
        self._units: set[str] = set()
        self._unit_campaigns: set[str] = set()  # UC#-prefixed ids, swept as-is
        self._join_codes: set[str] = set()
        self._scout_campaigns: set[str] = set()  # CAMPAIGN#-prefixed, swept
        self._scout_profiles: set[str] = set()  # PROFILE#-prefixed, swept
        self._events: set[str] = set()  # EVENT_LOOKUP# tracked
        self._qr_units: set[str] = set()  # units whose QR uploads need an S3 sweep
        self._ddb: Any = None
        self._s3: Any = None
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

    def track_event(self, show_and_sell_id: str) -> None:
        """Track an event's ``EVENT_LOOKUP#`` locator partition.

        Args:
            show_and_sell_id: The event's bare identifier.
        """
        self._events.add(show_and_sell_id)

    def track_qr_upload(self, unit_id: str) -> None:
        """Mark *unit_id* for the exports-bucket payment-QR sweep.

        Args:
            unit_id: The unit's bare identifier.
        """
        self._qr_units.add(unit_id)

    def ledger_table(self) -> Any:
        """The unit-campaign-ledger table object (the seeding write target).

        Returns:
            The resolved boto3 table object.
        """
        return self._table("unit-campaign-ledger")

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

    def _purge_qr_prefix(self, unit_id: str) -> list[str]:
        """Delete every object (versions included) under the unit's QR prefix.

        The bucket resolves from ``EXPORTS_BUCKET`` or the
        ``kernelworx-exports-{region_abbrev}-{environment}`` convention; a
        missing bucket means nothing was uploaded and counts as clean.

        Args:
            unit_id: The unit's bare identifier.

        Returns:
            Failure strings (empty when the sweep completed cleanly).
        """
        bucket = os.getenv("EXPORTS_BUCKET", "") or (
            f"kernelworx-exports-{_region_abbrev(os.environ.get('TEST_REGION', '') or 'us-east-1')}"
            f"-{_environment_from_base_url(os.getenv('E2E_BASE_URL', ''))}"
        )
        prefix = _QR_PREFIX_TEMPLATE.format(unit_id=unit_id)
        if self._s3 is None:
            self._s3 = boto3.client("s3", region_name=os.environ.get("TEST_REGION", "us-east-1"))
        try:
            token: str | None = None
            while True:
                kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
                if token is not None:
                    kwargs["NextKeyContinuationToken"] = token  # type: ignore[call-arg]
                response = self._s3.list_object_versions(**kwargs)
                for version in response.get("Versions", []):
                    self._s3.delete_object(Bucket=bucket, Key=version["Key"], VersionId=version["VersionId"])
                for marker in response.get("DeleteMarkers", []):
                    self._s3.delete_object(Bucket=bucket, Key=marker["Key"], VersionId=marker["VersionId"])
                token = response.get("NextKeyContinuationToken")
                if not token:
                    break
            return []
        except Exception as error:  # noqa: BLE001
            if "NoSuchBucket" in str(error):
                return []
            return [f"purge S3 {prefix}: {error}"]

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

        Sweeps the unit/ledger/join/membership/locator partitions, the scout
        orders, and finally the QR uploads.

        Returns:
            Every failure collected across the sweeps (empty on a clean run).
        """
        failures: list[str] = []
        for unit_id in self._units:
            for pk in self._pk_candidates(_UNIT_PK, unit_id):
                failures.extend(self._purge_partition(pk))
        for unit_campaign_id in self._unit_campaigns:
            failures.extend(self._purge_partition(unit_campaign_id))
        for join_code in self._join_codes:
            for pk in self._pk_candidates(_JOIN_CODE_PK, join_code):
                failures.extend(self._purge_partition(pk))
        for campaign_id in self._scout_campaigns:
            failures.extend(self._purge_scout_orders(campaign_id))
            for pk in self._pk_candidates(_CAMPAIGN_JOIN_PK, campaign_id):
                failures.extend(self._purge_partition(pk))
        for show_and_sell_id in self._events:
            for pk in self._pk_candidates(_EVENT_PK, show_and_sell_id):
                failures.extend(self._purge_partition(pk))
        for profile_id in self._scout_profiles:
            for pk in self._pk_candidates(_SCOUT_COMMIT_PK, profile_id):
                failures.extend(self._purge_partition(pk))
        for unit_id in self._qr_units:
            failures.extend(self._purge_qr_prefix(unit_id))
        return failures


def _create_scout_stack(
    owner_page: Page,
    cleaner: _BrowserReportsCleaner,
    catalog_name: str,
    join_code: str,
    scout_name: str,
    campaign_name: str,
) -> dict[str, str]:
    """Create one scout's profile, seller campaign, and unit-campaign membership.

    The scout joins through the unit campaign's join code, so the seeded
    signups' seller-name lookups resolve and the roster is consistent.  The
    returned entry carries both the bare id spellings the order pages take
    and the database-prefixed spellings the ledger seeding writes.

    Args:
        owner_page: Authenticated Playwright page for the owner.
        cleaner: The per-test cleaner (tracks the profile/campaign partitions).
        catalog_name: The seeded catalog the seller campaign sells from.
        join_code: The unit campaign's join code.
        scout_name: The scout profile's display name (story 2's is the
            formula payload the exports must neutralize).
        campaign_name: The scout's seller campaign name.

    Returns:
        Dict with ``name``, ``profile_id``/``campaign_id`` (bare), and
        ``prefixed_profile_id``/``prefixed_campaign_id``.
    """
    profile_id = _create_scout_profile(owner_page, scout_name)
    campaign_id = _create_seller_campaign(owner_page, profile_id, scout_name, campaign_name, catalog_name)
    cleaner.track_scout_profile(profile_id)
    cleaner.track_scout_campaign(campaign_id)
    units = UnitsPage(owner_page)
    _join_with_code(units, owner_page, join_code, scout_name)
    return {
        "name": scout_name,
        "profile_id": profile_id,
        "campaign_id": campaign_id,
        "prefixed_profile_id": _prefixed(profile_id, _PROFILE_PREFIX),
        "prefixed_campaign_id": _prefixed(campaign_id, _CAMPAIGN_PREFIX),
    }


def _assert_chip(page: Page, label: str) -> None:
    """Assert the page renders the *label* chip and wait for the report to settle.

    Args:
        page: The Playwright page carrying the report surface.
        label: The chip's full label text (exact match).
    """
    expect(page.get_by_text(label, exact=True).first).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)


def _strip_primary_annotation(header: str) -> str:
    """The screen header with its ``(Primary)`` basis annotation stripped.

    The inventory display headers annotate the unit's primary council-need
    reading with `` (Primary)``; the export carries the bare name, so the
    parity check compares stripped names.

    Args:
        header: A screen header cell's text.

    Returns:
        The header without the annotation (unchanged when absent).
    """
    return header.replace(" (Primary)", "")


def _cents(text: str) -> int:
    """A formatted-money cell's text as integer cents.

    Strips the currency symbol and thousands separators, then scales by 100
    and rounds — the money cells are ``formatCents`` renderings (``$20.00``,
    ``$1,234.56``, ``-$5.00``), never raw floats.

    Args:
        text: The cell's money text.

    Returns:
        The value in integer cents.
    """
    return int(round(float(text.replace("$", "").replace(",", "")) * 100))


def _assert_no_live_formulas(cells: list[str], origin: str) -> None:
    """No export cell may carry an unescaped spreadsheet formula.

    The exporter prefixes a leading apostrophe to any cell that would
    otherwise read as a formula, so a neutralized cell starts with ``'``.
    Since that prefix occupies position 0, a cell whose first character is
    a formula trigger (``=``, ``+``, ``-``, ``@``, tab, CR, LF) reached the
    export unescaped — a live formula — which is the failure this guards.

    Args:
        cells: Every cell text of one export (rows flattened).
        origin: The export's name for the failure messages.
    """
    for cell in cells:
        assert not (cell and cell[0] in _FORMULA_TRIGGERS), f"Live formula cell in {origin}: {cell!r}"


def _assert_inventory_parity(
    screen_headers: list[str],
    screen_rows: list[list[str]],
    export_rows: list[list[str]],
    origin: str,
) -> None:
    """Every screen cell matches the export cell for the same product and column.

    The screen's headers are the short display names (the unit's primary
    need column carries the ``(Primary)`` annotation); the export carries
    the builder's long names — :data:`_INVENTORY_SCREEN_TO_EXPORT` maps
    them.  Rows pair by product name (screen column 0, export column 1);
    every mapped screen column must equal its export column's cell text
    verbatim — both sides render the same quantities as plain integers.

    Args:
        screen_headers: The inventory table's header cells (annotations intact).
        screen_rows: The inventory table's data rows (cells stripped).
        export_rows: The export's rows, header row first.
        origin: The export's name for the failure messages.
    """
    export_headers = export_rows[0]
    export_index = {header: position for position, header in enumerate(export_headers)}
    by_product = {row[1]: row for row in export_rows[1:]}
    assert len(by_product) == len(screen_rows), f"{origin} and the screen disagree on product count"
    for cells in screen_rows:
        product = cells[0]
        export_row = by_product.get(product)
        assert export_row is not None, f"{product!r} is on the screen but missing from {origin}"
        assert len(export_row) == len(export_headers), f"{origin}'s {product!r} row is narrower than its header"
        for header, screen_value in zip((_strip_primary_annotation(h) for h in screen_headers), cells, strict=True):
            export_header = _INVENTORY_SCREEN_TO_EXPORT[header]
            assert export_header in export_index, f"{origin} lacks the {export_header!r} column"
            export_value = export_row[export_index[export_header]]
            assert screen_value == export_value, (
                f"{product!r} {header!r}: screen {screen_value!r} != {origin} {export_value!r}"
            )


def _open_inventory_tab(reports: BrowserReportsPage, unit_id: str, unit_campaign_id: str) -> None:
    """Revisit the reports route and open the Inventory & Council Needs tab.

    The unit settings route and the fulfillment route are different pages,
    and the reports page always lands on its Show & Sell tab, so a basis
    switch or a fulfillment only reaches the report by revisiting the route
    (its dataset queries are network-only) and re-selecting the tab.

    Args:
        reports: The BrowserReportsPage wrapping the owner's browser page.
        unit_id: The unit's bare identifier (the route's ``unitId`` param).
        unit_campaign_id: The unit campaign's ``UC#``-prefixed id (the
            route's bare-UUID ``unitCampaignId`` segment; the page object
            strips the prefix).
    """
    reports.goto(unit_id, unit_campaign_id)
    reports.switch_to_unit_tab(BrowserReportsPage.TAB_INVENTORY)


# ---------------------------------------------------------------------------
# Tests — SS-SM-10: inventory & council needs, basis switch, exports
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.e2e
def test_ss_sm_10_inventory_list_council_needs_and_exports(owner_page: Page, tmp_path: Path) -> None:
    """SS-SM-10: the inventory tab lists both need readings; exports reconcile.

    Seeds the story's stack (catalog, unit, unit campaign, one scout) and
    its positions: 8 Butter received, 2 issued to the scout's custody, 3
    Council on-order, a 10-Butter individual order under the scout's
    campaign (the formula customer name rides the order row but never
    surfaces — the unit's order projection redacts it), 4 Butter assigned
    to a future event, and a past market event whose 2-Caramel allocation
    backs a 2-Caramel immediate sale.

    On the reports page the Inventory & Council Needs tab reads *Primary
    Basis: Physical Stock* with the Butter row at Physical 6 / Sellable 6 /
    Assigned 4 / Unassigned 2 / With Scout 2 / Total Unit-Owned 8 / On
    Order 3 / Unfulfilled Demand 10 / Physical Stock Need 4 / After
    Assignments Need 8 — both need readings visible.  Switching the unit's
    councilNeedBasis to *After Assignments* (the settings route is a
    different page, so the revisit IS the refresh) moves the chip and the
    ``(Primary)`` annotation.  A Kernel Stock fulfillment draws the stock
    down (demand 9, sellable 5, unassigned 1; the needs hold at 4/8); a
    Council Direct fulfillment drops demand to 8 (needs 3/7) while the
    kernel balance and the on-order counter stay put.  The Inventory CSV
    and XLSX exports then reconcile cell-for-cell with the screen.
    """
    suffix = f"{RUN_ID}-1"
    catalog_name = f"Smoke Reports Inventory {suffix}"
    unit_display_name = f"Smoke Reports Desk {suffix}"
    unit_number = _unique_unit_number()

    cleaner = _BrowserReportsCleaner()
    try:
        catalogs = CatalogsPage(owner_page)
        catalogs.goto()
        catalogs.switch_to_my_catalogs()
        created = catalogs.create_catalog(catalog_name, _CATALOG_PRODUCTS)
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

        # Pin the unit's timezone: the create dialog's wall-clock inputs and
        # the schedule renderings resolve against it (the page objects default
        # to the same zone), so the anchored windows below land exactly as
        # requested.
        units.switch_to_tab(UnitsPage.TAB_SETTINGS)
        owner_page.get_by_label("Timezone").fill(_UNIT_TIMEZONE)
        units.save_settings()

        campaign_name = f"Reports Season 2026 {suffix}"
        campaign = UnitCampaignPage(owner_page)
        units.goto_unit(unit_id)
        units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
        codes_before = set(units.get_join_codes())
        unit_campaign_id = campaign.create_in_unit(unit_id, campaign_name, 2026, catalog_name)
        units.goto_unit(unit_id)
        units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
        join_code = (set(units.get_join_codes()) - codes_before).pop()

        scout = _create_scout_stack(
            owner_page,
            cleaner,
            catalog_name,
            join_code,
            f"Inventory Scout 1 {suffix}",
            f"Inventory Campaign 1 {suffix}",
        )
        cleaner.track_unit(unit_id)
        cleaner.track_unit_campaign(unit_campaign_id)
        cleaner.track_join_code(join_code)

        base = _base_instant()
        sales = ShowAndSellSalesPage(owner_page)
        sched = ShowAndSellPage(owner_page)

        # Create the individual order before issuing scout custody to avoid
        # default CONSUME_SCOUT_CUSTODY auto-consumption: all 10 Butter stay
        # unfulfilled demand and all 2 issued Butter stay in scout custody.
        # The formula customer name rides the order row; the unit's order
        # projection redacts it, so it never surfaces on any report screen.
        orders = OrderPage(owner_page)
        orders.goto(scout["profile_id"], scout["campaign_id"])
        orders.create_order(_FORMULA_PAYLOAD, [{"product_name": "Butter", "quantity": 10}])

        # The stock positions: 8 Butter received, 2 issued to the scout's
        # custody, 3 Council on-order, and 2 Caramel so the Show & Sell
        # sale has stock and allocation cover.
        campaign.goto(unit_id, unit_campaign_id)
        # The Stock tab hosts the ledger writes; issue_stock crosses over to the
        # Scout Custody tab for its dialog and back to Stock for the kernel
        # balance it asserts, so the surrounding receipts stay put.
        campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
        campaign.record_receipt("Butter", 8)
        campaign.issue_stock(scout["name"], "Butter", 2)
        campaign.adjust_on_order("Butter", 3)
        campaign.record_receipt("Caramel", 2)

        # The future event assigns 4 of the 6 sellable Butter boxes.  Its
        # window anchors to tomorrow 10:00–13:00 in the unit's timezone —
        # SCHEDULED and single-day (a now-relative +24h..+27h offset would
        # cross midnight).
        sales.goto_campaign(unit_id, unit_campaign_id)
        sales.switch_to_tab(ShowAndSellSalesPage.TAB_SHOW_SELLS)
        future_id = sales.create_event(
            f"Council Future Booth {suffix}",
            day_wall_instant(_UNIT_TIMEZONE, 1, "10:00"),
            day_wall_instant(_UNIT_TIMEZONE, 1, "13:00"),
            split_method="EQUAL",
        )
        cleaner.track_event(future_id)
        sales.goto_event(unit_id, unit_campaign_id, future_id)
        sched.switch_to_tab(ShowAndSellPage.TAB_ALLOCATIONS)
        sched.set_target_quantity("Butter", 4)
        sched.save_allocations()

        # The market event: a past window, 2 Caramel allocated, and a
        # 2-Caramel immediate sale.
        sales.goto_campaign(unit_id, unit_campaign_id)
        sales.switch_to_tab(ShowAndSellSalesPage.TAB_SHOW_SELLS)
        market_id = sales.create_event(
            f"Sales Market {suffix}",
            _iso(base - timedelta(hours=11)),
            _iso(base - timedelta(hours=9)),
            split_method="EQUAL",
        )
        cleaner.track_event(market_id)
        sales.goto_event(unit_id, unit_campaign_id, market_id)
        sched.switch_to_tab(ShowAndSellPage.TAB_ALLOCATIONS)
        sched.set_target_quantity("Caramel", 2)
        sched.save_allocations()
        sales.switch_to_tab(ShowAndSellSalesPage.TAB_SALES_DESK)
        sales.save_individual_sale({"Caramel": 2}, "Other", other_details="Check expected next week")
        row = sales.sale_card_with_payment("Other · $60.00").inner_text()
        assert "Walk-up" in row, f"Sale card must carry the Walk-up buyer: {row!r}"
        assert "· Other · $60.00" in row, f"Sale card must carry the Other snapshot and total: {row!r}"
        assert "Caramel × 2" in row, f"Sale card must carry the product line: {row!r}"

        # ---- the reports surface ----
        reports = BrowserReportsPage(owner_page)
        reports.goto(unit_id, unit_campaign_id)

        # The Show & Sell tab (the page's default): both events listed; the
        # market event carries its one sale.
        future_row = reports.display_row("Show & Sell events", f"Council Future Booth {suffix}")
        assert future_row[2] == "0", f"The future event has no sales yet: {future_row!r}"
        market_row = reports.display_row("Show & Sell events", f"Sales Market {suffix}")
        assert market_row[2] == "1", f"The market event's row must carry its sale: {market_row!r}"
        _assert_chip(owner_page, "Total Sales: 1")

        # The Seller Report tab: the scout's 10-Butter order is the unit's
        # only individual sales; no Show & Sell credit is approved yet.
        reports.switch_to_unit_tab(BrowserReportsPage.TAB_SELLER)
        _assert_chip(owner_page, "Individual Sales: $200.00")
        _assert_chip(owner_page, "Show & Sell Approved: $0.00")
        _assert_chip(owner_page, "Grand Total: $200.00")

        # The Inventory & Council Needs tab (Physical Stock basis): both need
        # readings visible, the Butter position exactly as seeded.
        reports.switch_to_unit_tab(BrowserReportsPage.TAB_INVENTORY)
        _assert_chip(owner_page, "Primary Basis: Physical Stock")
        screen_headers = reports.display_headers("Product inventory and council needs")
        butter = reports.display_row("Product inventory and council needs", "Butter")
        butter_values = {_strip_primary_annotation(h): v for h, v in zip(screen_headers, butter, strict=True)}
        expected = {
            "Physical": "6",
            "Sellable": "6",
            "Assigned": "4",
            "Unassigned": "2",
            "With Scout": "2",
            "Total Unit-Owned": "8",
            "On Order": "3",
            "Unfulfilled Demand": "10",
            "Physical Stock Need": "4",
            "After Assignments Need": "8",
        }
        for header, value in expected.items():
            assert butter_values[header] == value, (
                f"Butter's {header!r} reads {butter_values[header]!r}; expected {value!r}"
            )

        # The basis switch lives on the unit's Settings tab — a different
        # route — so the reports revisit IS the refresh (the dataset queries
        # are network-only).  The chip re-labels and the (Primary) annotation
        # moves to the After Assignments reading; both values stay visible.
        units.goto_unit(unit_id)
        units.switch_to_tab(UnitsPage.TAB_SETTINGS)
        units._pick_combobox_option("Council Need Basis", "After Assignments")
        units.save_settings()
        _open_inventory_tab(reports, unit_id, unit_campaign_id)
        _assert_chip(owner_page, "Primary Basis: After Assignments")
        screen_headers = reports.display_headers("Product inventory and council needs")
        assert screen_headers[-2] == "Physical Stock Need", f"Physical reading lost its annotation: {screen_headers!r}"
        assert screen_headers[-1] == "After Assignments Need (Primary)", f"Annotation must move: {screen_headers!r}"
        butter = reports.display_row("Product inventory and council needs", "Butter")
        assert butter[-2] == "4", f"Physical Stock Need must hold at 4: {butter!r}"
        assert butter[-1] == "8", f"After Assignments Need must hold at 8: {butter!r}"

        # The Kernel Stock fulfillment draws the stock down: demand 9,
        # sellable 5, unassigned 1; both need readings hold at 4/8.
        campaign.goto(unit_id, unit_campaign_id)
        campaign.switch_to_tab(UnitCampaignPage.TAB_ORDERS)
        campaign.fulfill_line(scout["name"], "Butter", UnitCampaignPage._SOURCE_KERNEL, 1)
        _open_inventory_tab(reports, unit_id, unit_campaign_id)
        screen_headers = reports.display_headers("Product inventory and council needs")
        butter = reports.display_row("Product inventory and council needs", "Butter")
        butter_values = {_strip_primary_annotation(h): v for h, v in zip(screen_headers, butter, strict=True)}
        assert butter_values["Unfulfilled Demand"] == "9", f"Demand must fall to 9: {butter_values!r}"
        assert butter_values["Sellable"] == "5", f"Sellable must fall to 5: {butter_values!r}"
        assert butter_values["Unassigned"] == "1", f"Unassigned must fall to 1: {butter_values!r}"
        assert butter_values["Physical Stock Need"] == "4", f"Physical Stock Need must hold at 4: {butter_values!r}"
        assert butter_values["After Assignments Need"] == "8", (
            f"After Assignments Need must hold at 8: {butter_values!r}"
        )

        # The Council Direct fulfillment leaves the kernel balance and the
        # on-order counter alone: demand 8, needs 3/7, On Order still 3.
        campaign.goto(unit_id, unit_campaign_id)
        campaign.switch_to_tab(UnitCampaignPage.TAB_ORDERS)
        campaign.fulfill_line(scout["name"], "Butter", UnitCampaignPage._SOURCE_COUNCIL, 1)
        _open_inventory_tab(reports, unit_id, unit_campaign_id)
        screen_headers = reports.display_headers("Product inventory and council needs")
        butter = reports.display_row("Product inventory and council needs", "Butter")
        butter_values = {_strip_primary_annotation(h): v for h, v in zip(screen_headers, butter, strict=True)}
        assert butter_values["Unfulfilled Demand"] == "8", f"Demand must fall to 8: {butter_values!r}"
        assert butter_values["Physical Stock Need"] == "3", f"Physical Stock Need must drop to 3: {butter_values!r}"
        assert butter_values["After Assignments Need"] == "7", (
            f"After Assignments Need must drop to 7: {butter_values!r}"
        )
        assert butter_values["On Order"] == "3", f"Council Direct must not touch on-order: {butter_values!r}"

        # The Refresh button refetches without a route change; the values hold.
        reports.refresh()
        screen_headers = reports.display_headers("Product inventory and council needs")
        butter = reports.display_row("Product inventory and council needs", "Butter")
        butter_values = {_strip_primary_annotation(h): v for h, v in zip(screen_headers, butter, strict=True)}
        assert butter_values["Unfulfilled Demand"] == "8", f"Refresh must not move demand: {butter_values!r}"
        assert butter_values["Physical"] == "5", f"Refresh must not move the kernel balance: {butter_values!r}"
        assert butter_values["Sellable"] == "5", f"Refresh must not move sellable: {butter_values!r}"
        assert butter_values["On Order"] == "3", f"Refresh must not move on-order: {butter_values!r}"

        # The exports reconcile cell-for-cell with the screen: the CSV and
        # the two-sheet workbook both pair by product and match every mapped
        # column's text verbatim.
        screen_headers = reports.display_headers("Product inventory and council needs")
        screen_rows = reports.display_rows("Product inventory and council needs")
        csv_path = reports.download_inventory_csv(tmp_path / "inventory.csv")
        _assert_inventory_parity(screen_headers, screen_rows, parse_csv_rows(csv_path), "the inventory CSV")
        xlsx_path = reports.download_inventory_xlsx(tmp_path / "inventory.xlsx")
        sheets = parse_xlsx_sheets(xlsx_path)
        assert set(sheets) == {"Inventory & Council", "Scout Custody"}, f"Workbook sheets wrong: {sorted(sheets)!r}"
        _assert_inventory_parity(screen_headers, screen_rows, sheets["Inventory & Council"], "the inventory XLSX")
    finally:
        failures = cleaner.cleanup()
        if failures:
            _handle_cleanup_error(
                "Browser reports smoke resource cleanup failed",
                RuntimeError("; ".join(failures)),
            )


# ---------------------------------------------------------------------------
# Tests — Seller & Scout exports: $50.00 reconciliation, formula neutralization
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.e2e
def test_seller_and_scout_browser_reports_csv_xlsx_and_formula_neutralization(
    owner_page: Page,
    tmp_path: Path,
) -> None:
    """Seller & Scout exports: the $50.00 reconciliation and the formula payload.

    Seeds a formula-named scout (the payload rides the profile name AND the
    order's customer name), one $20.00 individual Butter order, and a
    past-window Show & Sell whose 1-Caramel allocation backs a $30.00 cash
    sale; the confirmed scout's EQUAL-split credit finalizes to $30.00 (the
    return draft pre-fills 0 since the allocation sold clean).

    On the unit's Reports tab the Seller Report tab reconciles $20.00 +
    $30.00 into the $50.00 grand total across the chips, the summary table,
    the order-details table, and both CSV/XLSX exports — and the formula
    name comes back from every export neutralized (a leading apostrophe,
    never a live formula).  The Scout Campaign report (My Scouts -> [Scout]
    -> [Campaign] -> Reports) renders the same $30.00 credit
    participant-safe — beside the customer's own order row in the Customer
    orders table — with ZERO finalization identifiers on screen or in the
    six-sheet workbook, whose summary and Orders sheets carry the same
    money.
    """
    suffix = f"{RUN_ID}-2"
    catalog_name = f"Smoke Reports Seller {suffix}"
    unit_display_name = f"Smoke Reports Seller Desk {suffix}"
    unit_number = _unique_unit_number()

    cleaner = _BrowserReportsCleaner()
    try:
        catalogs = CatalogsPage(owner_page)
        catalogs.goto()
        catalogs.switch_to_my_catalogs()
        created = catalogs.create_catalog(catalog_name, _CATALOG_PRODUCTS)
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

        # Pin the unit's timezone: the create dialog's wall-clock inputs and
        # the schedule renderings resolve against it (the page objects default
        # to the same zone), so the anchored windows below land exactly as
        # requested.
        units.switch_to_tab(UnitsPage.TAB_SETTINGS)
        owner_page.get_by_label("Timezone").fill(_UNIT_TIMEZONE)
        units.save_settings()

        campaign_name = f"Reports Seller Season 2026 {suffix}"
        campaign = UnitCampaignPage(owner_page)
        units.goto_unit(unit_id)
        units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
        codes_before = set(units.get_join_codes())
        unit_campaign_id = campaign.create_in_unit(unit_id, campaign_name, 2026, catalog_name)
        units.goto_unit(unit_id)
        units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
        join_code = (set(units.get_join_codes()) - codes_before).pop()

        scout = _create_scout_stack(
            owner_page,
            cleaner,
            catalog_name,
            join_code,
            _FORMULA_PAYLOAD,
            f"Reports Seller Campaign {suffix}",
        )
        cleaner.track_unit(unit_id)
        cleaner.track_unit_campaign(unit_campaign_id)
        cleaner.track_join_code(join_code)

        base = _base_instant()
        sales = ShowAndSellSalesPage(owner_page)
        sched = ShowAndSellPage(owner_page)

        # The credit event's stock and the scout's individual order.
        campaign.goto(unit_id, unit_campaign_id)
        campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
        campaign.record_receipt("Caramel", 1)
        orders = OrderPage(owner_page)
        orders.goto(scout["profile_id"], scout["campaign_id"])
        orders.create_order(_FORMULA_PAYLOAD, [{"product_name": "Butter", "quantity": 1}])

        # The credit event: past window, EQUAL split.
        sales.goto_campaign(unit_id, unit_campaign_id)
        sales.switch_to_tab(ShowAndSellSalesPage.TAB_SHOW_SELLS)
        credit_id = sales.create_event(
            f"Credit Market {suffix}",
            _iso(base - timedelta(hours=13)),
            _iso(base - timedelta(hours=11)),
            split_method="EQUAL",
        )
        cleaner.track_event(credit_id)

        # The allocation covers the sale exactly: 1 Caramel.
        sales.goto_event(unit_id, unit_campaign_id, credit_id)
        sched.switch_to_tab(ShowAndSellPage.TAB_ALLOCATIONS)
        sched.set_target_quantity("Caramel", 1)
        sched.save_allocations()

        # The ENDED event's slot and signups seed straight into the ledger (the
        # signup flow requires SCHEDULED); the confirmed scout (30 minutes) is
        # the payout's eligible set.
        slot_id = f"slot-{uuid4().hex[:8]}"
        _seed_slots_and_signups(
            cleaner,
            unit_campaign_id,
            credit_id,
            slot_id,
            "Credit Shift",
            _iso(base - timedelta(hours=13)),
            _iso(base - timedelta(hours=11)),
            [(scout["prefixed_profile_id"], scout["prefixed_campaign_id"])],
        )
        sales.goto_event(unit_id, unit_campaign_id, credit_id)
        sched.switch_to_tab(ShowAndSellPage.TAB_WORK)
        sched.confirm_work(scout["name"], "Credit Shift", 30)

        # The sale: 1 immediate Caramel cash sale ($30.00) — a nameless
        # Walk-up sale through the individual grid — fills the pool.
        sales.switch_to_tab(ShowAndSellSalesPage.TAB_SALES_DESK)
        sales.save_individual_sale({"Caramel": 1}, "Cash")
        row = sales.sale_card_with_payment("Cash · $30.00").inner_text()
        assert "Walk-up" in row, f"Sale card must carry the Walk-up buyer: {row!r}"
        assert "· Cash · $30.00" in row, f"Sale card must carry the cash snapshot and total: {row!r}"
        assert "Caramel × 1" in row, f"Sale card must carry the product line: {row!r}"

        # Finalization: the return draft pre-fills the expected 0 (the
        # allocation sold clean) and the cash form pre-fills the $30.00, so
        # the defaults finalize cleanly.
        sales.switch_to_tab(ShowAndSellSalesPage.TAB_FINALIZATION)
        sales.finalize()
        history = sales.finalization_history_text()
        assert "Version 1" in history and "APPROVED" in history, f"Snapshot history missing: {history!r}"

        # Scout Credits: the $30 pool over one confirmed scout is $30.00.
        sales.goto_campaign(unit_id, unit_campaign_id)
        sales.switch_to_tab(ShowAndSellSalesPage.TAB_SCOUT_CREDIT)
        credit_card = sales.credit_card_text(scout["name"])
        assert "$30.00" in credit_card, f"Credit card must carry the credit: {credit_card!r}"

        # ---- the Seller Report tab ----
        reports = BrowserReportsPage(owner_page)
        reports.goto(unit_id, unit_campaign_id)
        reports.switch_to_unit_tab(BrowserReportsPage.TAB_SELLER)
        _assert_chip(owner_page, "Individual Sales: $20.00")
        _assert_chip(owner_page, "Show & Sell Approved: $30.00")
        _assert_chip(owner_page, "Grand Total: $50.00")

        summary_row = reports.display_row("Seller summaries", _FORMULA_PAYLOAD)
        assert summary_row[3] == "$20.00", f"Summary row's individual sales wrong: {summary_row!r}"
        assert summary_row[4] == "$30.00", f"Summary row's approved credit wrong: {summary_row!r}"
        assert summary_row[5] == "$50.00", f"Summary row's combined total wrong: {summary_row!r}"
        assert _cents(summary_row[3]) + _cents(summary_row[4]) == _cents(summary_row[5]), "Screen cents must reconcile"

        detail_row = reports.display_row("Order details", _FORMULA_PAYLOAD, column=1)
        assert detail_row[2] == "Butter", f"Order detail row must carry the product: {detail_row!r}"
        assert detail_row[6] == "$20.00", f"Order detail row's subtotal wrong: {detail_row!r}"

        # The Seller exports: the summary CSV and the three-sheet workbook
        # carry the same reconciled money, and the formula name comes back
        # neutralized — a leading apostrophe, never a live formula.
        csv_path = reports.download_seller_csv(tmp_path / "seller-summary.csv")
        csv_rows = parse_csv_rows(csv_path)
        expected_summary_headers = [
            "Scout",
            "Campaign",
            "Individual Orders",
            "Individual Quantity",
            "Individual Sales",
            "Show & Sell Approved",
            "Combined Total",
            "Product Quantities",
        ]
        assert csv_rows[0] == expected_summary_headers, f"CSV headers wrong: {csv_rows[0]!r}"
        csv_summary = csv_rows[1]
        assert csv_summary[0] == f"'{_FORMULA_PAYLOAD}", f"CSV's scout cell must be neutralized: {csv_summary[0]!r}"
        assert csv_summary[4] == "$20.00", f"CSV's individual sales wrong: {csv_summary!r}"
        assert csv_summary[5] == "$30.00", f"CSV's approved credit wrong: {csv_summary!r}"
        assert csv_summary[6] == "$50.00", f"CSV's combined total wrong: {csv_summary!r}"
        assert _cents(csv_summary[4]) + _cents(csv_summary[5]) == _cents(csv_summary[6]), "CSV cents must reconcile"
        _assert_no_live_formulas([cell for row in csv_rows for cell in row], "the seller summary CSV")

        xlsx_path = reports.download_seller_xlsx(tmp_path / "seller-report.xlsx")
        sheets = parse_xlsx_sheets(xlsx_path)
        assert set(sheets) == {"Seller Summary", "Order Details", "Seller Totals"}, (
            f"Weird workbook sheets: {sorted(sheets)!r}"
        )
        workbook_summary = sheets["Seller Summary"]
        assert workbook_summary == csv_rows, f"The summary sheet must match the CSV: {workbook_summary!r}"
        workbook_scout_cell = workbook_summary[1][0]
        assert workbook_scout_cell == f"'{_FORMULA_PAYLOAD}", (
            f"Workbook scout cell not neutralized: {workbook_scout_cell!r}"
        )
        totals = sheets["Seller Totals"]
        assert totals[1] == ["Individual Sales", "$20.00"], f"Totals sheet wrong: {totals!r}"
        assert totals[2] == ["Show & Sell Approved", "$30.00"], f"Totals sheet wrong: {totals!r}"
        assert totals[3] == ["Grand Total", "$50.00"], f"Totals sheet wrong: {totals!r}"
        assert _cents(totals[1][1]) + _cents(totals[2][1]) == _cents(totals[3][1]), "Totals cents must reconcile"
        workbook_cells = [cell for sheet_rows in sheets.values() for row in sheet_rows for cell in row]
        _assert_no_live_formulas(workbook_cells, "the seller workbook")

        # ---- the Scout Campaign report (My Scouts -> [Scout] -> [Campaign] -> Reports) ----
        reports.goto_scout_report(scout["profile_id"], scout["campaign_id"])
        _assert_chip(owner_page, "Individual Sales: $20.00")
        _assert_chip(owner_page, "Approved Show & Sell Credits: $30.00")
        _assert_chip(owner_page, "Combined Total: $50.00")

        # The parent-facing report shows who ordered what: the customer's
        # own order row in the Customer orders table (name, Butter
        # quantity, total).
        order_row = reports.display_row("Customer orders", _FORMULA_PAYLOAD)
        assert order_row[3] == "1", f"Customer order row must carry the Butter quantity: {order_row!r}"
        assert order_row[4] == "$20.00", f"Customer order row's total wrong: {order_row!r}"

        credit_row = reports.display_row("Approved credits", f"Credit Market {suffix}")
        assert credit_row[2] == "$30.00", f"Credit row must carry the credit amount: {credit_row!r}"
        assert credit_row[3] == "30", f"Credit row must carry the confirmed minutes: {credit_row!r}"

        # Participant-safe: no finalization identifier anywhere on screen.
        assert "finalization" not in owner_page.locator("body").inner_text().lower(), (
            "The scout report leaks a finalization id"
        )

        scout_xlsx_path = reports.download_scout_xlsx(tmp_path / "scout-report.xlsx")
        scout_sheets = parse_xlsx_sheets(scout_xlsx_path)
        assert set(scout_sheets) == {
            "Orders",
            "Scout Campaign Summary",
            "Approved Credits",
            "Pending Show & Sell",
            "Custody Scopes",
            "Commitments",
        }, f"Scout workbook sheets wrong: {sorted(scout_sheets)!r}"

        scout_summary = scout_sheets["Scout Campaign Summary"]
        summary_values = {row[0]: row[1] for row in scout_summary[1:]}
        scout_seller_cell = summary_values["Seller"]
        assert scout_seller_cell == f"'{_FORMULA_PAYLOAD}", (
            f"Scout summary seller cell not neutralized: {scout_seller_cell!r}"
        )
        individual = summary_values["Individual Sales"]
        approved = summary_values["Approved Credits"]
        combined = summary_values["Combined Total"]
        assert individual == "$20.00", f"Scout summary individual sales wrong: {summary_values!r}"
        assert approved == "$30.00", f"Scout summary approved credits wrong: {summary_values!r}"
        assert combined == "$50.00", f"Scout summary combined total wrong: {summary_values!r}"
        assert _cents(individual) + _cents(approved) == _cents(combined), "Scout summary cents must reconcile"

        credit_sheet = scout_sheets["Approved Credits"]
        assert credit_sheet[0] == ["Show & Sell Event", "Date", "Credit", "Minutes"], (
            f"Credit sheet headers wrong: {credit_sheet[0]!r}"
        )
        assert credit_sheet[1][2] == "$30.00", f"Credit sheet must carry the credit amount: {credit_sheet!r}"

        # The Orders sheet carries the customer's own order: the neutralized
        # name, the Butter quantity, and the $20.00 total.
        orders_sheet = scout_sheets["Orders"]
        assert orders_sheet[0] == ["Name", "Phone", "Address", "Butter", "Total"], (
            f"Orders sheet headers wrong: {orders_sheet[0]!r}"
        )
        orders_by_name = {row[0]: row for row in orders_sheet[1:] if row}
        orders_row = orders_by_name.get(f"'{_FORMULA_PAYLOAD}")
        assert orders_row is not None, f"Orders sheet's neutralized customer row missing: {orders_sheet!r}"
        assert orders_row[3] == "1", f"Orders sheet must carry the Butter quantity: {orders_row!r}"
        assert orders_row[4] == "$20.00", f"Orders sheet must carry the order total: {orders_row!r}"

        # Participant-safe workbook: no cell anywhere carries a finalization
        # identifier, and no cell is a live formula.
        all_cells = [cell for sheet_rows in scout_sheets.values() for row in sheet_rows for cell in row]
        assert not any("finalization" in cell.lower() for cell in all_cells), "Scout workbook leaks a finalization id"
        _assert_no_live_formulas(all_cells, "the scout workbook")

        # ---- the legacy /campaign-reports redirects (FLOW-REPORTS) ----
        # The four legacy bookmark routes still resolve instead of 404ing, and
        # each lands on its canonical target with NO surviving query string.
        # Reuses the seeded unit/campaign ids (zero extra resources): the
        # unit-reports route carries the campaign's BARE UUID, so the redirected
        # URL must not carry a UC%23 composite either.
        enc_unit = urllib.parse.quote(unit_id, safe="")
        bare_campaign = unit_campaign_id.rsplit("#", 1)[-1]
        enc_bare_campaign = urllib.parse.quote(bare_campaign, safe="")
        unit_reports_path = f"/units/{enc_unit}/reports/{enc_bare_campaign}"
        legacy_unit_reports_path = f"/campaign-reports/unit/{enc_unit}/{enc_bare_campaign}"
        legacy_redirects = [
            # /campaign-reports/unit/:unitId/:unitCampaignId -> bare-UUID reports path
            (legacy_unit_reports_path, unit_reports_path),
            # /campaign-reports/scout -> the scouts list
            ("/campaign-reports/scout", "/scouts"),
            # /campaign-reports/:mode + ?mode=scout (the query wins the precedence) -> scouts list
            ("/campaign-reports/unit?mode=scout", "/scouts"),
            # bare /campaign-reports -> the units list
            ("/campaign-reports", "/units"),
        ]
        for legacy_path, canonical_path in legacy_redirects:
            reports.navigate(legacy_path)
            owner_page.wait_for_url(f"**{canonical_path}", timeout=10_000)
            assert "?" not in owner_page.url, f"Legacy {legacy_path!r} redirect kept a query string: {owner_page.url!r}"
    finally:
        failures = cleaner.cleanup()
        if failures:
            _handle_cleanup_error(
                "Browser reports smoke resource cleanup failed",
                RuntimeError("; ".join(failures)),
            )
