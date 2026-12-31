"""Smoke tests for the Show & Sell sales, We Owe, and finalization surfaces.

Walkthrough coverage (the Slice 5 scenario contracts SS-SM-05b, SS-SM-07,
SS-SM-08, SS-SM-09 pinned by the live sales suite):

* SS-SM-05b — a past-window morning event sells under a TIME_WORKED split,
  confirms scout work, and finalizes: the pool splits by confirmed minutes
  ($60 over 180/60/60/60 minutes -> $30/$10/$10/$10), the cash drawer
  reconciles at its pre-filled defaults, and finalization automatically
  reduces the afternoon event's over-assigned allocation
  (AUTOMATIC_ALLOCATION_REDUCTION, 3 -> 2).  The stock outcome mirrors the
  live morning oracle exactly: receipt 4, allocation 3, a two-box immediate
  cash sale, and a +1 expected return settle to physical 2 / sellable 2.
* SS-SM-07 — Other-payment sales (a deferred payment and a split
  cash+Venmo payment) with a We Owe obligation that reserves kernel stock,
  fulfills from both sources, and closes; the Printable Sheets dialog
  (Sales Sheet totals plus the Payment Help Sheet's data-URL QR image, and
  the Download Booth PDF export beside Print Sheet); and the cash
  reconciliation's manual adjustment and discrepancy pair.
* SS-SM-08 — the whole-event pool rides a custom payment method's sale
  ($100 over three scouts -> 3333/3333/3333 with one unassigned cent that
  blocks finalization until the rounding draft assigns it), and the sale's
  payment-method snapshot stays immutable when the unit renames the method.
* SS-SM-09 — reopening supersedes the approved finalization (version 1
  SUSPENDED -> SUPERSEDED), suspends the scouts' credits to zero without
  moving stock, and a re-finalization that moves the rounding cent to a
  different scout lands as version 2 APPROVED.

Persona mapping
---------------
Alex -> ``owner_page`` (unit admin, scout-profile owner, and the scout
persona itself — every scout-facing surface here is driven by the admin's
own account, the same pattern as the scheduling suite).

Interpretation notes
--------------------
* The whole-event pool sums every active sale's full totalCents — the
  dataset's ``_pool_cents`` rule — so a pure we-owe sale contributes its
  full totalCents to wholePoolCents while deducting zero physical stock
  until We Owe fulfillment moves it.  Story 2's three sales (Nora Cash's
  $25, Quinn WeOwe's $75 sale carrying an owed share, Sam Split's $20)
  therefore total the $120.00 pool its two confirmed scouts split into
  $60.00 credit entries; Scout 1's card accumulates the story 1 entry
  ($30.00) alongside it.
* A suspended finalization's scouts vanish from the approved-credit summaries
  (or render at $0.00); story 4's suspension assertion accepts either shape.
* Scout credits are asserted by scout NAME, never by summary row order —
  the payout rules sort eligible scouts by profileId, and the seed order
  does not pin that order.

Units, unit campaigns, scout profiles, and campaigns have no delete
operation reachable from the browser boundary, so everything created here is
run-scoped (unique suffixes) and torn down by the module's zero-Scan
cleaner: a base-table Query (``pk = :pk``, paginated) plus a DeleteItem per
item found on both the units and the unit-campaign-ledger tables, the
``WE_OWE_LOOKUP#`` pointer partitions harvested from the ledger before the
ledger sweep, the scout orders swept from the orders table by campaignId,
and the unit's uploaded payment QR objects swept from the exports bucket.
Cleanup failures warn, or hard-fail under ``E2E_FAIL_ON_CLEANUP_ERROR`` —
the same contract as conftest's global cleanup.  The scout profiles, seller
campaigns, and the catalog stay run-scoped for the global harness, exactly
as the scheduling suite leaves them.
"""

# cspell:ignore addinivalue refinalizes

import os
import re
import urllib.parse
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import boto3
import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import _handle_cleanup_error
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

_CATALOG_PRODUCTS: list[dict[str, object]] = [
    {"productName": "Caramel", "price": 30.0},
    {"productName": "Butter", "price": 20.0},
    {"productName": "Chocolate", "price": 25.0},
]

# The partition-key prefixes the Show & Sell data model writes — the same
# vocabulary the live suite's cleaner sweeps (see its module docstring).
_UNIT_PK = "UNIT#"
_LEDGER_PK = "UC#"
_JOIN_CODE_PK = "JOIN#"
_CAMPAIGN_JOIN_PK = "CAMPAIGN_JOIN#"
_EVENT_PK = "EVENT_LOOKUP#"
_WE_OWE_LOOKUP_PK = "WE_OWE_LOOKUP#"
_SCOUT_COMMIT_PK = "SCOUT_COMMIT#"
_WE_OWE_SK_PREFIX = "WE_OWE#"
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

# The unit payment QR uploads land under this S3 prefix (src/domain/units.py).
_QR_PREFIX_TEMPLATE: str = "payment-qr-codes/units/{unit_id}/"
_QR_FIXTURE_PATH: Path = Path(__file__).resolve().parent / "fixtures" / "payment_qr.png"

_ROW_TIMEOUT_MS: int = 10_000
_DIALOG_TIMEOUT_MS: int = 10_000
_SETTLE_TIMEOUT_MS: int = 15_000

# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _require(state: dict[str, Any], key: str) -> Any:
    """Return ``state[key]``, skipping the test when an earlier test did not run.

    Args:
        state: The module-scoped state dict.
        key: Key expected to have been populated by an earlier test.

    Returns:
        The stored value.
    """
    value = state.get(key)
    if value is None:
        pytest.skip(f"{key} not set — ensure the earlier test in this module ran first")
    return value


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


#: The unit's IANA timezone — seeded on the unit's Settings tab so the
#: create dialog's wall-clock inputs and the schedule renderings resolve
#: against it (the page objects default to the same zone).
_UNIT_TIMEZONE: str = "America/New_York"


def _base_instant() -> datetime:
    """The shared instant every event/slot window in this test offsets from.

    Anchored to yesterday 23:00 in the unit's timezone rather than "now":
    every event in this module is a past-window (ENDED) story, and the
    single-day create dialog can only express windows that fall on one
    calendar date — a now-relative offset of −15h..−1h could straddle
    midnight in the unit's zone depending on when the suite runs.  Anchoring
    to yesterday's last whole hour keeps every derived window (−15h..−1h
    below) on yesterday in the unit's zone — ENDED, whole-minute, and
    deterministic in any browser timezone.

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

    Navigates to the join page (auto-looks-up the prefilled code), selects
    the seller profile, and clicks *Join Campaign*; asserts the success
    alert.  The seller campaign is not a client decision anymore — the server
    provisions or selects the profile's seller campaign inside the join.  The
    membership is what makes the scout an ACTIVE roster member and ties the
    seller campaign to the unit campaign.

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


def _rename_unit_payment_method(units: UnitsPage, owner_page: Page, old_name: str, new_name: str) -> None:
    """Rename a unit custom payment method through the *Edit Payment Method* dialog.

    The unit Payment Methods tab's card carries an *Edit* icon button whose
    accessible name is ``Edit {name}``; the dialog reuses the account-scope
    vocabulary (*Payment Method Name* field, *Update* submit).

    Args:
        units: The UnitsPage wrapping the owner's browser page.
        owner_page: Authenticated Playwright page for the owner.
        old_name: The method's current display name.
        new_name: The method's new display name.
    """
    card = units.page.locator("div.MuiCard-root").filter(has=units.page.get_by_text(old_name, exact=True)).first
    card.get_by_role("button", name=f"Edit {old_name}", exact=True).click()
    dialog = units.wait_for_dialog("Edit Payment Method")
    dialog.get_by_label("Payment Method Name").fill(new_name)
    dialog.get_by_role("button", name="Update", exact=True).click()
    expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)
    units.wait_for_loading()
    expect(units.page.get_by_text(new_name, exact=True).first).to_be_visible(timeout=_ROW_TIMEOUT_MS)


def _seed_slots_and_signups(
    cleaner: "_ShowAndSellSalesCleaner",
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
        cleaner: The module cleaner (its ledger table is the write target).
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


class _ShowAndSellSalesCleaner:
    """Zero-Scan teardown for the sales surface (no delete mutations exist).

    Mirrors the live suite's cleaner: for every tracked partition key, a
    base-table Query (``pk = :pk``, paginated) on BOTH the units table and
    the unit-campaign-ledger table plus a DeleteItem per item found.  The
    sale/We Owe rows ride the ledger partition (``SALE#``/``WE_OWE#`` sort
    keys), so the ledger sweep covers them — but the ``WE_OWE_LOOKUP#``
    pointer partitions are separate keys: they are harvested from the
    ledger's ``WE_OWE#`` sort keys BEFORE the ledger sweep deletes them,
    then swept themselves.  Scout orders are swept from the orders table by
    campaignId, and the unit's uploaded payment QR objects are swept from
    the exports bucket under ``payment-qr-codes/units/{unitId}/`` (a missing
    bucket means nothing was uploaded and counts as clean).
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

    def _harvest_we_owe_ids(self) -> tuple[list[str], list[str]]:
        """Collect the We Owe obligation ids from the tracked ledger partitions.

        The obligation rows (``WE_OWE#`` sort keys) live under the ledger
        partition; their ``WE_OWE_LOOKUP#`` pointer partitions are separate
        keys that only this harvest can discover.  The harvest runs BEFORE
        the ledger sweep deletes the rows it reads.

        Returns:
            Tuple of the harvested bare obligation ids and any query failures.
        """
        ids: list[str] = []
        failures: list[str] = []
        table = self._table("unit-campaign-ledger")
        for unit_campaign_id in self._unit_campaigns:
            try:
                key: dict[str, Any] | None = None
                while True:
                    kwargs: dict[str, Any] = {
                        "KeyConditionExpression": "pk = :pk",
                        "ExpressionAttributeValues": {":pk": unit_campaign_id},
                    }
                    if key is not None:
                        kwargs["ExclusiveStartKey"] = key
                    response = table.query(**kwargs)
                    for item in response.get("Items", []):
                        sk = str(item.get("sk", ""))
                        if sk.startswith(_WE_OWE_SK_PREFIX):
                            ids.append(sk.removeprefix(_WE_OWE_SK_PREFIX))
                    key = response.get("LastEvaluatedKey")
                    if key is None:
                        break
            except Exception as error:  # noqa: BLE001
                failures.append(f"harvest we-owe ids from {unit_campaign_id}: {error}")
        return ids, failures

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

        The We Owe pointer partitions are harvested first (they are only
        discoverable from the ledger rows the ledger sweep deletes), then
        the pointer partitions, the unit/ledger/join/membership/locator
        partitions, the scout orders, and finally the QR uploads.

        Returns:
            Every failure collected across the sweeps (empty on a clean run).
        """
        failures: list[str] = []
        we_owe_ids, harvest_failures = self._harvest_we_owe_ids()
        failures.extend(harvest_failures)
        for we_owe_id in we_owe_ids:
            for pk in self._pk_candidates(_WE_OWE_LOOKUP_PK, we_owe_id):
                failures.extend(self._purge_partition(pk))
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
    cleaner: _ShowAndSellSalesCleaner,
    catalog_name: str,
    join_code: str,
    suffix: str,
    index: int,
) -> dict[str, str]:
    """Create one scout's profile, seller campaign, and unit-campaign membership.

    The scout joins through the unit campaign's join code, so the seeded
    signups' seller-name lookups resolve and the roster is consistent.  The
    returned entry carries the database-prefixed id spellings the ledger
    seeding writes.

    Args:
        owner_page: Authenticated Playwright page for the owner.
        cleaner: The module cleaner (tracks the profile/campaign partitions).
        catalog_name: The seeded catalog the seller campaign sells from.
        join_code: The unit campaign's join code.
        suffix: The run-unique token in every name.
        index: The scout's number (1-7 across the module).

    Returns:
        Dict with ``name``, ``profile_id``, and ``campaign_id`` (prefixed).
    """
    name = f"Sales Scout {index} {suffix}"
    campaign_name = f"Sales Campaign {index} {suffix}"
    profile_id = _create_scout_profile(owner_page, name)
    campaign_id = _create_seller_campaign(owner_page, profile_id, name, campaign_name, catalog_name)
    cleaner.track_scout_profile(profile_id)
    cleaner.track_scout_campaign(campaign_id)
    units = UnitsPage(owner_page)
    _join_with_code(units, owner_page, join_code, name)
    return {
        "name": name,
        "profile_id": _prefixed(profile_id, _PROFILE_PREFIX),
        "campaign_id": _prefixed(campaign_id, _CAMPAIGN_PREFIX),
    }


@pytest.fixture(scope="module")
def _module_state() -> dict[str, Any]:
    """Mutable dict shared across all tests in this module.

    Keys populated at runtime:
    * ``"suffix"`` / ``"catalog_name"`` — the run-scoped catalog
    * ``"unit_id"`` / ``"unit_campaign_id"`` / ``"join_code"`` — the unit stack
    * ``"scouts"`` — list of scout entries (name, prefixed profile/campaign ids)
    * ``"morning_event_id"`` / ``"afternoon_event_id"`` — story 1's events
    * ``"owes_event_id"`` / ``"blocked_event_id"`` — story 2's events
    * ``"pool_event_id"`` / ``"pool_scouts"`` — story 3's event and its trio
      (scouts 5-7), which story 4 reopens
    """
    return {}


@pytest.fixture(scope="module")
def _show_sell_sales_cleaner() -> Generator[_ShowAndSellSalesCleaner, None, None]:
    """Track this module's sales resources; purge them zero-Scan at teardown.

    Yields:
        The cleaner the seeding and feature tests track resources into.
    """
    cleaner = _ShowAndSellSalesCleaner()
    yield cleaner
    failures = cleaner.cleanup()
    if failures:
        _handle_cleanup_error(
            "Show & Sell sales smoke resource cleanup failed",
            RuntimeError("; ".join(failures)),
        )


# ---------------------------------------------------------------------------
# Tests — SS-SM-05b: seeding, morning sale, TIME_WORKED credits, auto-reduction
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.e2e
def test_morning_sale_time_worked_finalize_and_afternoon_auto_reduction(
    owner_page: Page,
    _module_state: dict[str, Any],
    _show_sell_sales_cleaner: _ShowAndSellSalesCleaner,
) -> None:
    """SS-SM-05b: seed the stack, sell the morning event, finalize, reduce the afternoon.

    This test also seeds everything the later stories reuse: the catalog
    (Caramel $30, Butter $20, Chocolate $25), the unit, its campaign and
    join code, the Venmo custom payment method with its QR upload, and scouts
    1-4 (profile + seller campaign + membership).

    The morning event (window ``[base-6h, base-3h)`` — ENDED, so its slot and
    signups seed straight into the ledger) holds allocation 3; the afternoon
    event (``[base-3h, base-1h)``, sequential) allocates 3 more, over-assigning
    the 4 sellable boxes and warning ``Caramel: sellable 4, total assigned 6,
    overage 2``.  Four scouts confirm 180/60/60/60 minutes; the morning sale
    is a two-box immediate CASH sale — a nameless *Walk-up* buyer, 2 Caramel,
    $60, mirroring the live morning oracle's stock shape — recorded through
    the Sales Desk's *Tallied Totals* batch panel (``save_tallied_sales``);
    ``record_sale`` stays exercised by the subsequent named-buyer / We Owe /
    Other-payment tests.  Finalization settles the stock to physical 2 /
    sellable 2, splits the $60 pool by confirmed minutes into
    $30/$10/$10/$10 credits, and automatically reduces the afternoon's
    allocation from 3 to 2 with the AUTOMATIC_ALLOCATION_REDUCTION warning.
    """
    suffix = uuid4().hex[:8]
    catalog_name = f"Smoke Sales {suffix}"
    unit_display_name = f"Smoke Sales Desk {suffix}"
    unit_number = int(uuid4().hex[:6], 16) % 900_000 + 100_000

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

    # Pin the unit's timezone: the create dialog's wall-clock inputs and the
    # schedule renderings resolve against it (the page objects default to the
    # same zone), so the anchored windows below land exactly as requested.
    units.switch_to_tab(UnitsPage.TAB_SETTINGS)
    owner_page.get_by_label("Timezone").fill(_UNIT_TIMEZONE)
    units.save_settings()

    campaign_name = f"Sales Season 2026 {suffix}"
    campaign_page = UnitCampaignPage(owner_page)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    codes_before = set(units.get_join_codes())
    unit_campaign_id = campaign_page.create_in_unit(unit_id, campaign_name, 2026, catalog_name)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    join_code = (set(units.get_join_codes()) - codes_before).pop()

    # The Venmo custom method carries the QR upload the Payment Help Sheet
    # renders (story 2) and the rename the snapshot-immutability check needs
    # (story 3).
    units.switch_to_tab(UnitsPage.TAB_PAYMENTS)
    units.add_payment_method("Venmo")
    units.upload_qr_code("Venmo", str(_QR_FIXTURE_PATH))
    _show_sell_sales_cleaner.track_qr_upload(unit_id)

    scouts = [
        _create_scout_stack(owner_page, _show_sell_sales_cleaner, catalog_name, join_code, suffix, index)
        for index in range(1, 5)
    ]

    _show_sell_sales_cleaner.track_unit(unit_id)
    _show_sell_sales_cleaner.track_unit_campaign(unit_campaign_id)
    _show_sell_sales_cleaner.track_join_code(join_code)

    _module_state.update(
        {
            "suffix": suffix,
            "catalog_name": catalog_name,
            "unit_id": unit_id,
            "unit_campaign_id": unit_campaign_id,
            "join_code": join_code,
            "scouts": scouts,
        }
    )

    base = _base_instant()
    sales = ShowAndSellSalesPage(owner_page)
    sched = ShowAndSellPage(owner_page)
    campaign = UnitCampaignPage(owner_page)

    # Receipt: 4 Caramel boxes make the morning/afternoon stock pool.
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    campaign.record_receipt("Caramel", 4)
    assert campaign.position_metric("Caramel", UnitCampaignPage._COL_KERNEL_PHYSICAL) == 4

    # The morning event: TIME_WORKED split with We Owe enabled (the sale
    # carries we-owe quantity); the afternoon event follows it sequentially.
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SHOW_SELLS)
    morning_id = sales.create_event(
        f"Morning Market {suffix}",
        _iso(base - timedelta(hours=6)),
        _iso(base - timedelta(hours=3)),
        split_method="TIME_WORKED",
        we_owe_enabled=True,
    )
    _show_sell_sales_cleaner.track_event(morning_id)

    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SHOW_SELLS)
    afternoon_id = sales.create_event(
        f"Afternoon Fair {suffix}",
        _iso(base - timedelta(hours=3)),
        _iso(base - timedelta(hours=1)),
        split_method="EQUAL",
        we_owe_enabled=False,
    )
    _show_sell_sales_cleaner.track_event(afternoon_id)

    # Allocations: morning reserves 3 of the 4 sellable boxes cleanly; the
    # afternoon's 3 more over-assign the stock and raise the sequential
    # over-assignment warning.
    sales.goto_event(unit_id, unit_campaign_id, morning_id)
    sched.switch_to_tab(ShowAndSellPage.TAB_ALLOCATIONS)
    assert sched.sellable_quantity("Caramel") == 4
    sched.set_target_quantity("Caramel", 3)
    sched.save_allocations()
    expect(sched.allocation_row("Caramel")).to_contain_text("3 remaining, 0 sold (OPEN)", timeout=_SETTLE_TIMEOUT_MS)
    assert not sched.has_warning_alert(), "3 of 4 boxes assigned must not warn"

    sales.goto_event(unit_id, unit_campaign_id, afternoon_id)
    sched.switch_to_tab(ShowAndSellPage.TAB_ALLOCATIONS)
    sched.set_target_quantity("Caramel", 3)
    sched.save_allocations()
    alert = owner_page.locator(ShowAndSellPage._WARNING_ALERT_SELECTOR).first
    expect(alert).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
    assert "Caramel: sellable 4, total assigned 6, overage 2" in alert.inner_text()

    # The ENDED event's slot and signups seed straight into the ledger (the
    # signup flow requires SCHEDULED); the work confirmation mutation is
    # allowed on ENDED and supplies the minutes the payout rules read.
    slot_id = f"slot-{uuid4().hex[:8]}"
    _seed_slots_and_signups(
        _show_sell_sales_cleaner,
        unit_campaign_id,
        morning_id,
        slot_id,
        "Sales Shift",
        _iso(base - timedelta(hours=6)),
        _iso(base - timedelta(hours=3)),
        [(scout["profile_id"], scout["campaign_id"]) for scout in scouts],
    )

    sales.goto_event(unit_id, unit_campaign_id, morning_id)
    sched.switch_to_tab(ShowAndSellPage.TAB_WORK)
    for scout, minutes in zip(scouts, (180, 60, 60, 60), strict=True):
        sched.confirm_work(scout["name"], "Sales Shift", minutes)
    assert sched.work_total_minutes() == 360

    # The morning sale: a two-box immediate CASH Walk-up sale (2 Caramel,
    # $60) — the live morning oracle's stock shape: physical drops 4 -> 2 at
    # the sale itself and the morning allocation's sold quantity rises to 2.
    # The batch panel records it as the nameless Walk-up buyer; the Record
    # Sale dialog stays covered by the later named-buyer / We Owe / Other
    # -payment tests.
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SALES_DESK)
    # The rebuilt Sales Desk batch panel: the mode toggle and the tallied grid
    # render on every event open for sales — this ENDED morning event included
    # (ACTIVE / ENDED / REOPENED all show the panel).  Switching modes is a
    # pure client-side toggle, so it must not move a single number before the
    # sale below; the sale itself rides the Tallied Totals batch panel
    # (save_tallied_sales), whose "Caramel — Cash" grid cell carries the
    # quantity and whose single Save submits the Walk-up sale.
    expect(sales.get_by_role_button(sales._TALLIED_MODE_BTN).first).to_be_visible(timeout=_ROW_TIMEOUT_MS)
    expect(sales.get_by_role_button(sales._SPREADSHEET_MODE_BTN).first).to_be_visible(timeout=_ROW_TIMEOUT_MS)
    assert sales.has_tallied_sales_table(), "The Tallied Totals grid must render on the Sales Desk"
    sales.switch_sales_entry_mode(sales._SPREADSHEET_MODE_BTN)
    expect(sales.page.locator(f'table[aria-label="{ShowAndSellSalesPage._SPREADSHEET_TABLE_LABEL}"]')).to_be_visible(
        timeout=_ROW_TIMEOUT_MS
    )
    sales.switch_sales_entry_mode(sales._TALLIED_MODE_BTN)
    expect(sales.page.locator(f'table[aria-label="{ShowAndSellSalesPage._TALLIED_TABLE_LABEL}"]')).to_be_visible(
        timeout=_ROW_TIMEOUT_MS
    )
    sales.save_tallied_sales([("Caramel", "Cash", 2)])
    row = sales.sale_row_text("Walk-up")
    assert "· Cash · $60.00" in row, f"Sale row must carry the cash snapshot and total: {row!r}"
    assert "Caramel × 2" in row, f"Sale row must carry the product line: {row!r}"
    assert "owed" not in row, f"An immediate sale carries no owed suffix: {row!r}"

    # Finalization: the return draft pre-fills the expected +1 and the cash
    # form pre-fills the calculated $60, so the defaults finalize cleanly.
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_FINALIZATION)
    sales.finalize()
    history = sales.finalization_history_text()
    assert "Version 1" in history and "APPROVED" in history, f"Snapshot history missing: {history!r}"
    cash = sales.cash_summary_text()
    assert "Calculated Expected Cash: $60.00" in cash, f"Cash summary wrong: {cash!r}"
    assert "Actual Cash Counted: $60.00" in cash, f"Cash summary wrong: {cash!r}"
    assert "Cash Discrepancy: $0.00" in cash, f"Cash summary wrong: {cash!r}"

    # The settlement warning: the afternoon's over-assigned allocation is
    # automatically reduced from 3 to 2 (the morning settle frees the stock).
    warnings_text = sales.settlement_warnings_text()
    assert "AUTOMATIC_ALLOCATION_REDUCTION" in warnings_text, f"Missing reduction warning: {warnings_text!r}"
    assert "reduced from 3 to 2" in warnings_text, f"Reduction message wrong: {warnings_text!r}"
    assert afternoon_id in warnings_text, f"Warning must name the afternoon event: {warnings_text!r}"

    # The stock settles to the live morning oracle's outcome: physical 2
    # (receipt 4 minus the 2 sold boxes; the echoed +1 return releases the
    # morning allocation without moving stock) and sellable 2.
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    assert campaign.position_metric("Caramel", UnitCampaignPage._COL_KERNEL_PHYSICAL) == 2
    assert campaign.position_metric("Caramel", UnitCampaignPage._COL_SELLABLE) == 2

    # The afternoon's allocation row shows the reduced remaining quantity.
    sales.goto_event(unit_id, unit_campaign_id, afternoon_id)
    sched.switch_to_tab(ShowAndSellPage.TAB_ALLOCATIONS)
    expect(sched.allocation_row("Caramel")).to_contain_text("2 remaining, 0 sold (OPEN)", timeout=_SETTLE_TIMEOUT_MS)

    # Scout Credits: the $60 pool splits by confirmed minutes — scout 1
    # (180 min) earns $30.00, scouts 2-4 (60 min each) $10.00 apiece.
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SCOUT_CREDIT)
    assert "$30.00" in sales.credit_card_text(scouts[0]["name"])
    for scout in scouts[1:]:
        assert "$10.00" in sales.credit_card_text(scout["name"]), f"Scout {scout['name']} credit wrong"
    assert "$60.00" in sales.credits_total_text()

    _module_state.update({"morning_event_id": morning_id, "afternoon_event_id": afternoon_id})


# ---------------------------------------------------------------------------
# Tests — SS-SM-07: Other payments, printable sheets, We Owe, cash reconciliation
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.e2e
def test_sales_other_payments_printable_sheets_we_owe_and_cash_reconciliation(
    owner_page: Page,
    _module_state: dict[str, Any],
    _show_sell_sales_cleaner: _ShowAndSellSalesCleaner,
) -> None:
    """SS-SM-07: Other-payment sales, the printable sheets, and the cash pair.

    Continues story 1's stack.  A We-Owe-disabled event refuses We Owe
    quantity at the register — its sales desk announces the disablement and
    the sale dialog carries no *We Owe Qty* field at all — so a
    3-Chocolate we-owe sale is blocked before it can be entered.  The We Owe
    event then records the story's three sales: Nora Cash's $25 Cash
    immediate Chocolate, Quinn WeOwe's $75 Other sale (1 immediate + 2 owed
    Chocolate — the owed share opens the obligation), and Sam Split's $20
    Other immediate Butter (the split cash+Venmo payment).  The Printable
    Sheets dialog shows the Sales Sheet (per-sale buyer/payment/total rows,
    Quinn's owed share folded into the printed quantity, ``Total: $120.00``)
    and the Payment Help Sheet, whose built-in methods render as blank
    text-only rows while Venmo's QR embeds as a ``data:image`` URL; its
    *Download Booth PDF* action (beside *Print Sheet*) exports the landscape
    booth PDF as a real file.  One
    Chocolate is reserved against Quinn's obligation, the finalization
    reconciles the drawer with a +$10 adjustment (reason) and a $34 count
    (-$1 discrepancy, explained), and the $120 whole-event pool splits
    $60.00 to each of the two confirmed scouts — Scout 1's card accumulating
    story 1's $30.00 entry alongside it.  The obligation then fulfills 1 from
    Reserved Kernel Stock and 1 Council Direct, and the ledger's Closed
    filter shows it closed.
    """
    suffix = _require(_module_state, "suffix")
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    scouts = _require(_module_state, "scouts")

    base = _base_instant()
    sales = ShowAndSellSalesPage(owner_page)
    sched = ShowAndSellPage(owner_page)
    campaign = UnitCampaignPage(owner_page)

    # The story's stock: 4 Chocolate and 1 Butter join the unit ledger.
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    campaign.record_receipt("Chocolate", 4)
    campaign.record_receipt("Butter", 1)

    # The We-Owe-disabled probe: the sale dialog announces the disablement
    # and carries no We Owe Qty field, so a 3-Chocolate we-owe sale cannot
    # be entered at all.
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SHOW_SELLS)
    blocked_id = sales.create_event(
        f"Blocked Field {suffix}",
        _iso(base - timedelta(hours=13)),
        _iso(base - timedelta(hours=11)),
        split_method="EQUAL",
        we_owe_enabled=False,
    )
    _show_sell_sales_cleaner.track_event(blocked_id)
    sales.goto_event(unit_id, unit_campaign_id, blocked_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SALES_DESK)
    dialog = sales.open_record_sale()
    notice = sales.we_owe_disabled_notice(dialog)
    assert "We Owe is disabled for this Show & Sell" in notice, f"Sale dialog must announce the disablement: {notice!r}"
    assert not sales.has_we_owe_field(dialog, "Chocolate"), (
        "A disabled event's sale dialog must carry no We Owe Qty field"
    )
    dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(dialog).to_be_hidden(timeout=_DIALOG_TIMEOUT_MS)

    # The We Owe event: EQUAL split, past window, We Owe enabled.
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SHOW_SELLS)
    owes_id = sales.create_event(
        f"We Owe Market {suffix}",
        _iso(base - timedelta(hours=11)),
        _iso(base - timedelta(hours=9)),
        split_method="EQUAL",
        we_owe_enabled=True,
    )
    _show_sell_sales_cleaner.track_event(owes_id)

    # Allocations cover the story's immediate handoffs (2 Chocolate, 1 Butter),
    # leaving 2 unassigned Chocolate in kernel stock for the We Owe reserve.
    sales.goto_event(unit_id, unit_campaign_id, owes_id)
    sched.switch_to_tab(ShowAndSellPage.TAB_ALLOCATIONS)
    sched.set_target_quantity("Chocolate", 2)
    sched.set_target_quantity("Butter", 1)
    sched.save_allocations()

    # The ENDED event's slot and signups seed straight into the ledger; the
    # two confirmed scouts (30 minutes each) are the payout's eligible set.
    slot_id = f"slot-{uuid4().hex[:8]}"
    _seed_slots_and_signups(
        _show_sell_sales_cleaner,
        unit_campaign_id,
        owes_id,
        slot_id,
        "We Owe Shift",
        _iso(base - timedelta(hours=11)),
        _iso(base - timedelta(hours=9)),
        [(scout["profile_id"], scout["campaign_id"]) for scout in scouts[:2]],
    )
    sales.goto_event(unit_id, unit_campaign_id, owes_id)
    sched.switch_to_tab(ShowAndSellPage.TAB_WORK)
    for scout in scouts[:2]:
        sched.confirm_work(scout["name"], "We Owe Shift", 30)

    # The three sales: Cash, Other (deferred), and Other (split cash+Venmo).
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SALES_DESK)
    sales.record_sale({"Chocolate": (1, 0)}, buyer_name="Nora Cash", payment_label="Cash")
    sales.record_sale(
        {"Chocolate": (1, 2)},
        buyer_name="Quinn WeOwe",
        payment_label="Other",
        other_details="Apple Pay; Kernel reimbursed unit by Venmo",
    )
    sales.record_sale(
        {"Butter": (1, 0)},
        buyer_name="Sam Split",
        payment_label="Other",
        other_details="$10 cash + $10 Venmo",
    )
    nora = sales.sale_row_text("Nora Cash")
    assert "· Cash · $25.00" in nora, f"Nora's row must carry the cash snapshot and total: {nora!r}"
    assert "Chocolate × 1" in nora, f"Nora's row must carry the product line: {nora!r}"
    quinn = sales.sale_row_text("Quinn WeOwe")
    assert "· Other · $75.00" in quinn, f"Quinn's row must carry the Other snapshot and total: {quinn!r}"
    assert "Chocolate × 3 · 2 owed" in quinn, f"Quinn's row must carry the owed share: {quinn!r}"
    sam = sales.sale_row_text("Sam Split")
    assert "· Other · $20.00" in sam, f"Sam's row must carry the Other snapshot and total: {sam!r}"
    assert "Butter × 1" in sam, f"Sam's row must carry the product line: {sam!r}"

    # The Printable Sheets dialog: the Sales Sheet prints every sale's buyer,
    # payment snapshot, and total — Quinn's owed share rides in the printed
    # quantity — plus the $120 running total; the Payment Help Sheet lists
    # the unit's active methods, the built-ins as blank text-only rows and
    # Venmo with its data-URL QR image.
    sheets = sales.open_printable_sheets()
    sales.switch_sheet_tab(ShowAndSellSalesPage._SALES_SHEET_TAB_ID)
    sheet = sales.sales_sheet_text()
    assert "Nora Cash · Cash · $25.00" in sheet, f"Sales Sheet must print Nora's row: {sheet!r}"
    assert "Quinn WeOwe · Other · $75.00" in sheet, f"Sales Sheet must print Quinn's row: {sheet!r}"
    assert "Sam Split · Other · $20.00" in sheet, f"Sales Sheet must print Sam's row: {sheet!r}"
    assert "Chocolate × 3 · $75.00" in sheet, f"Sales Sheet must fold Quinn's owed share into the quantity: {sheet!r}"
    assert "Total: $120.00" in sheet, f"Sales Sheet total must sum the three sales: {sheet!r}"
    sales.switch_sheet_tab(ShowAndSellSalesPage._PAYMENT_HELP_TAB_ID)
    help_text = sheets.inner_text()
    for name in ("Cash", "Check", "Other", "Venmo"):
        assert name in help_text, f"Payment Help Sheet must list {name}: {help_text!r}"
    assert sales.payment_help_qr_src("Venmo").startswith("data:image"), "Venmo's QR must embed as a data-URL image"
    # The dialog's Download Booth PDF action (beside Print Sheet) exports
    # the landscape booth PDF once the QR images have resolved.
    pdf_name, pdf_bytes = sales.download_booth_pdf_from_dialog(sheets)
    assert pdf_name.endswith(".pdf"), f"Booth PDF filename must end in .pdf, got {pdf_name!r}"
    assert pdf_bytes.startswith(b"%PDF-"), "Booth PDF must start with the %PDF- magic bytes"
    assert len(pdf_bytes) > 500, f"Booth PDF looks truncated ({len(pdf_bytes)} bytes)"
    sales.close_printable_sheets()

    # The We Owe ledger: Quinn's owed share opened one obligation carrying
    # the buyer's snapshot — 2 owed Chocolate worth $50.00, all uncovered.
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_WE_OWE)
    obligation = sales.obligation_text("Quinn WeOwe")
    assert "Original: 2" in obligation, f"Obligation card missing its original chip: {obligation!r}"
    assert "Fulfilled: 0" in obligation, f"Obligation card missing its fulfilled chip: {obligation!r}"
    assert "Remaining: 2" in obligation, f"Obligation card missing its remaining chip: {obligation!r}"
    assert "Covered: 0" in obligation, f"Obligation card missing its covered chip: {obligation!r}"
    assert "Uncovered: 2" in obligation, f"Obligation card missing its uncovered chip: {obligation!r}"
    assert "$50.00" in obligation, f"Obligation card must carry the owed value: {obligation!r}"
    assert "Open" in obligation, f"Obligation card must read Open: {obligation!r}"

    # Reserving one Chocolate covers a unit of the obligation: the reserved
    # unit leaves sellable stock and lands in sold-in-possession.
    sales.reserve_stock("Quinn WeOwe", 1)
    reserved = sales.obligation_text("Quinn WeOwe")
    assert "Covered: 1" in reserved, f"Reservation must raise the covered chip: {reserved!r}"
    assert "Uncovered: 1" in reserved, f"Reservation must lower the uncovered chip: {reserved!r}"

    # The finalization workspace: the drawer reconciles against the $25 of
    # cash sales with a +$10 adjustment (reason required) and a $34 count —
    # a -$1 discrepancy that demands its explanation — and the $120 pool
    # splits $60.00 to each confirmed scout with no rounding cents left.
    sales.goto_event(unit_id, unit_campaign_id, owes_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_FINALIZATION)
    sales.fill_cash_form(
        adjustment="10.00",
        adjustment_reason="Deposit counted twice",
        cash_counted="34.00",
        explanation="Drawer short a ten-dollar bill",
    )
    sales.finalize()
    history = sales.finalization_history_text()
    assert "Version 1" in history and "APPROVED" in history, f"Snapshot history missing: {history!r}"
    cash = sales.cash_summary_text()
    assert "Calculated Expected Cash: $25.00" in cash, f"Cash summary wrong: {cash!r}"
    assert "Manual Adjustment: $10.00" in cash, f"Cash summary wrong: {cash!r}"
    assert "Adjusted Expected Cash: $35.00" in cash, f"Cash summary wrong: {cash!r}"
    assert "Actual Cash Counted: $34.00" in cash, f"Cash summary wrong: {cash!r}"
    assert "Cash Discrepancy: -$1.00" in cash, f"Cash summary wrong: {cash!r}"

    # Scout Credits: the $120 whole-event pool splits $60.00 to each of the
    # two confirmed scouts; Scout 1's card accumulates story 1's $30.00
    # entry alongside it.
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SCOUT_CREDIT)
    assert "$30.00" in sales.credit_card_text(scouts[0]["name"]), "Scout 1 must keep its story 1 credit entry"
    assert "$60.00" in sales.credit_card_text(scouts[0]["name"]), "Scout 1's story 2 credit entry is wrong"
    assert "$60.00" in sales.credit_card_text(scouts[1]["name"]), "Scout 2's story 2 credit entry is wrong"

    # The obligation fulfills from both sources: 1 from the reserved kernel
    # stock (the reserve is spent) and 1 Council Direct (stock untouched),
    # closing it; the ledger's Closed filter shows it closed.
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_WE_OWE)
    sales.fulfill_we_owe("Quinn WeOwe", 1, "Reserved Kernel Stock")
    first = sales.obligation_text("Quinn WeOwe")
    assert "Fulfilled: 1" in first, f"First fulfillment must land: {first!r}"
    assert "Remaining: 1" in first, f"First fulfillment must reduce the remainder: {first!r}"
    assert "Open" in first, f"A partially fulfilled obligation stays Open: {first!r}"
    sales.fulfill_we_owe("Quinn WeOwe", 1, "Council Direct")
    closed = sales.obligation_text("Quinn WeOwe")
    assert "Fulfilled: 2" in closed, f"Second fulfillment must land: {closed!r}"
    assert "Remaining: 0" in closed, f"Second fulfillment must close the remainder: {closed!r}"
    assert "Closed" in closed, f"A fully fulfilled obligation must read Closed: {closed!r}"

    sales.set_we_owe_filter("Closed")
    sales.wait_for_loading()
    filtered = sales.obligation_text("Quinn WeOwe")
    assert "Closed" in filtered, f"The Closed filter must show the obligation: {filtered!r}"

    _module_state.update({"owes_event_id": owes_id, "blocked_event_id": blocked_id})


# ---------------------------------------------------------------------------
# Tests — SS-SM-08: whole-event pool, payment snapshot, rounding-cent block
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.e2e
def test_whole_event_pool_payment_snapshot_and_rounding_cent_block(
    owner_page: Page,
    _module_state: dict[str, Any],
    _show_sell_sales_cleaner: _ShowAndSellSalesCleaner,
) -> None:
    """SS-SM-08: the $100 Venmo pool, the frozen snapshot, and the odd cent.

    Three fresh scouts (5-7, keeping this story's credit cards clean) join
    the unit campaign, the pool event allocates 4 Chocolate, and a single
    $100 Venmo sale (4 immediate Chocolate) fills the whole-event pool.
    Renaming the unit's Venmo method must not rewrite the sale's payment
    snapshot — the recorded row keeps reading *Venmo*.  The pool splits over
    three scouts as $33.33 base shares with one unassigned cent, which blocks
    finalization until a rounding draft assigns it; the draft (the cent to
    the trio's second scout) persists across a page reload, and the approved
    finalization lands $33.33/$33.34/$33.33 — the pool total to the cent.
    """
    suffix = _require(_module_state, "suffix")
    catalog_name = _require(_module_state, "catalog_name")
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    join_code = _require(_module_state, "join_code")

    base = _base_instant()
    sales = ShowAndSellSalesPage(owner_page)
    sched = ShowAndSellPage(owner_page)
    campaign = UnitCampaignPage(owner_page)
    units = UnitsPage(owner_page)

    # The trio: fresh scouts so this story's credit cards stay clean.
    pool_scouts = [
        _create_scout_stack(owner_page, _show_sell_sales_cleaner, catalog_name, join_code, suffix, index)
        for index in range(5, 8)
    ]

    # Top the Chocolate stock up to the sale's 4 boxes (story 2 left 1).
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    campaign.record_receipt("Chocolate", 3)

    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SHOW_SELLS)
    pool_id = sales.create_event(
        f"Pool Market {suffix}",
        _iso(base - timedelta(hours=15)),
        _iso(base - timedelta(hours=13)),
        split_method="EQUAL",
        we_owe_enabled=False,
    )
    _show_sell_sales_cleaner.track_event(pool_id)

    sales.goto_event(unit_id, unit_campaign_id, pool_id)
    sched.switch_to_tab(ShowAndSellPage.TAB_ALLOCATIONS)
    sched.set_target_quantity("Chocolate", 4)
    sched.save_allocations()

    # The ENDED event's slot and signups seed straight into the ledger; the
    # trio confirms 30 minutes each (the EQUAL split ignores minutes).
    slot_id = f"slot-{uuid4().hex[:8]}"
    _seed_slots_and_signups(
        _show_sell_sales_cleaner,
        unit_campaign_id,
        pool_id,
        slot_id,
        "Council Shift",
        _iso(base - timedelta(hours=15)),
        _iso(base - timedelta(hours=13)),
        [(scout["profile_id"], scout["campaign_id"]) for scout in pool_scouts],
    )
    sales.goto_event(unit_id, unit_campaign_id, pool_id)
    sched.switch_to_tab(ShowAndSellPage.TAB_WORK)
    for scout in pool_scouts:
        sched.confirm_work(scout["name"], "Council Shift", 30)

    # The sale: 4 immediate Chocolate under the unit's Venmo method.
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SALES_DESK)
    sales.record_sale({"Chocolate": (4, 0)}, buyer_name="Pool Shopper", payment_label="Venmo")
    row = sales.sale_row_text("Pool Shopper")
    assert "· Venmo · $100.00" in row, f"Sale row must carry the Venmo snapshot and total: {row!r}"
    assert "Chocolate × 4" in row, f"Sale row must carry the product line: {row!r}"

    # The snapshot is immutable: renaming the unit's method must not rewrite
    # the sale's history — the row keeps reading *Venmo*.
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_PAYMENTS)
    _rename_unit_payment_method(units, owner_page, "Venmo", "Venmo Renamed")
    sales.goto_event(unit_id, unit_campaign_id, pool_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SALES_DESK)
    renamed = sales.sale_row_text("Pool Shopper")
    assert "· Venmo · $100.00" in renamed, f"Renaming must not rewrite the payment snapshot: {renamed!r}"

    # The odd cent blocks the finalization until a rounding draft assigns
    # it; the draft rides the event row and survives a page reload.
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_FINALIZATION)
    sales.expect_finalize_blocked("unassigned cent")
    sales.set_rounding_cents(pool_scouts[1]["name"], 1)
    sales.save_rounding_draft()
    sales.goto_event(unit_id, unit_campaign_id, pool_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_FINALIZATION)
    assert sales.rounding_cents_value(pool_scouts[1]["name"]) == "1", "The rounding draft must persist across a reload"

    sales.finalize()
    history = sales.finalization_history_text()
    assert "Version 1" in history and "APPROVED" in history, f"Snapshot history missing: {history!r}"

    # Scout Credits: the $100 pool splits 3333/3333/3333 with the cent on
    # the trio's second scout — $33.33/$33.34/$33.33, the pool to the cent.
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SCOUT_CREDIT)
    assert "$33.33" in sales.credit_card_text(pool_scouts[0]["name"]), "Scout 5's base share is wrong"
    assert "$33.34" in sales.credit_card_text(pool_scouts[1]["name"]), "Scout 6 must absorb the unassigned cent"
    assert "$33.33" in sales.credit_card_text(pool_scouts[2]["name"]), "Scout 7's base share is wrong"

    _module_state.update({"pool_event_id": pool_id, "pool_scouts": pool_scouts})


# ---------------------------------------------------------------------------
# Tests — SS-SM-09: reopen suspends credits, preserves stock, re-finalizes
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.e2e
def test_reopen_suspends_credit_preserves_stock_and_refinalizes(
    owner_page: Page,
    _module_state: dict[str, Any],
    _show_sell_sales_cleaner: _ShowAndSellSalesCleaner,
) -> None:
    """SS-SM-09: the reopen supersedes version 1 and re-lands the cent elsewhere.

    Reopening story 3's pool event suspends its approved finalization: the
    trio's credits drop to zero (their cards vanish from the approved
    summaries or render at $0.00) while the Chocolate stock stays exactly
    where the sale left it — the reopen moves no inventory.  Moving the
    rounding cent to the trio's third scout and re-finalizing lands version
    2 APPROVED with version 1 preserved as SUPERSEDED, and the credits
    return as $33.33/$33.33/$33.34.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    pool_event_id = _require(_module_state, "pool_event_id")
    pool_scouts = _require(_module_state, "pool_scouts")

    sales = ShowAndSellSalesPage(owner_page)
    campaign = UnitCampaignPage(owner_page)

    # The stock the sale left behind: read it before the reopen.
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    physical_before = campaign.position_metric("Chocolate", UnitCampaignPage._COL_KERNEL_PHYSICAL)
    sellable_before = campaign.position_metric("Chocolate", UnitCampaignPage._COL_SELLABLE)

    sales.goto_event(unit_id, unit_campaign_id, pool_event_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_FINALIZATION)
    assert sales.has_reopen_button(), "A FINALIZED event must offer the Reopen action"
    sales.reopen("Council asked for a re-count")

    # The reopen moves no stock: both positions read back unchanged.
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    assert campaign.position_metric("Chocolate", UnitCampaignPage._COL_KERNEL_PHYSICAL) == physical_before
    assert campaign.position_metric("Chocolate", UnitCampaignPage._COL_SELLABLE) == sellable_before

    # The suspended credits: the trio's cards vanish or render at $0.00 —
    # either shape counts as suspended.
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SCOUT_CREDIT)
    for scout in pool_scouts:
        text = sales.credit_card_text_or_none(scout["name"])
        assert text is None or "$0.00" in text, f"{scout['name']}'s credits should suspend to zero: {text!r}"

    # Move the cent to the trio's third scout and re-finalize.
    sales.goto_event(unit_id, unit_campaign_id, pool_event_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_FINALIZATION)
    sales.set_rounding_cents(pool_scouts[1]["name"], 0)
    sales.set_rounding_cents(pool_scouts[2]["name"], 1)
    sales.save_rounding_draft()
    sales.finalize(expected_version=2)
    history = sales.finalization_history_text()
    assert "Version 1" in history and "SUPERSEDED" in history, f"Version 1 must be superseded: {history!r}"
    assert "Version 2" in history and "APPROVED" in history, f"Version 2 must be approved: {history!r}"

    # The credits return: the cent now rides the trio's third scout.
    sales.goto_campaign(unit_id, unit_campaign_id)
    sales.switch_to_tab(ShowAndSellSalesPage.TAB_SCOUT_CREDIT)
    assert "$33.33" in sales.credit_card_text(pool_scouts[0]["name"]), "Scout 5's base share is wrong"
    assert "$33.33" in sales.credit_card_text(pool_scouts[1]["name"]), "Scout 6's base share is wrong"
    assert "$33.34" in sales.credit_card_text(pool_scouts[2]["name"]), "Scout 7 must absorb the unassigned cent"
