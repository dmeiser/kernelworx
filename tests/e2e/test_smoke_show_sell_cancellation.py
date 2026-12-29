"""Cancellation proof for the Show & Sell surface (FLOW-SS-14).

The deployed defect — "I can't cancel a show and sell" — was a state-contract
gap: an event whose window already contained *now* (effective status ACTIVE)
offered no Cancel Event action (the card gated the button to SCHEDULED) and the
backend refused the write ("Only a scheduled Show & Sell event can be ...").
The replacement contract is one rule: an event may be cancelled while it is
unlocked — SCHEDULED, ACTIVE, ENDED, REOPENED — and is refused once FINALIZED
(reopen first) or CANCELLED (terminal).

This module proves the contract end to end in a real browser against the
deployed stack, using only the owner persona:

* an event created with a window that already contains *now* (ACTIVE) carries a
  visible, enabled *Cancel Event* action — the action the defect hid;
* cancelling it through the dialog flips the card's chip to *Cancelled*, removes
  both the *Edit* and *Cancel Event* actions, and releases the event's stock
  allocation (the row settles to "0 remaining" / RELEASED);
* after a full page reload the event still reads *Cancelled* — the state is
  persisted, not a client-side artifact — and the ledger row behind it says
  ``status = CANCELLED`` with the recorded reason;
* the cancelled event's schedule page is operationally locked: the allocations
  table's target inputs and *Save Allocations* are disabled, the Slots tab
  offers no *Add Slot*, the Sales tab explains the lock, and the Finalization
  tab refuses finalization.

The pre-start cancellation path stays covered by
``test_smoke_show_sell_schedule_and_ics.py::test_pre_start_cancellation_and_no_reschedule``;
this module owns the mid-event path and the cancellation state matrix's
browser-visible half.

Cleanup: this module seeds a catalog, a unit, its unit campaign, and one event
and tracks every resource in the module cleaner; teardown purges each tracked
partition from both the units table and the unit-campaign ledger (the ledger
writes are PutItem/UpdateItem only — the cascade never deletes a row).
"""

import os
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import boto3
import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import _handle_cleanup_error
from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.show_and_sell_page import ShowAndSellPage
from tests.e2e.pages.unit_campaign_page import UnitCampaignPage
from tests.e2e.pages.units_page import UnitsPage

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_PRODUCT = "Caramel"
_PRODUCT_PRICE = "15.00"

#: The status chip text for an event whose window contains *now*.
_STATUS_ACTIVE = "Active"

#: The region abbreviations every table name carries (see the repo's tofu
#: table-name conventions).
_REGION_ABBREV = {"us-east-1": "ue1", "us-west-2": "uw2", "eu-west-1": "euw1"}

#: The table-type -> resource-name map for the DynamoDB resource API.
_TABLE_NAMES = {
    "units": "units",
    "unit-campaign-ledger": "unitCampaignLedger",
    "catalogs": "catalogs",
    "campaigns": "campaigns",
    "profiles": "profiles",
    "orders": "orders",
    "shares": "shares",
    "preferences": "preferences",
    "invites": "invites",
    "products": "products",
}

#: The ledger's table type name.
_LEDGER_TABLE_TYPE = "unit-campaign-ledger"

#: The event page's allocations tab label.
_TAB_ALLOCATIONS = "Allocations"

#: The event page's slots tab label.
_TAB_SLOTS = "Slots"

#: The event page's sales tab label.
_TAB_SALES = "Sales"

#: The event page's finalization tab label.
_TAB_FINALIZATION = "Finalization"

#: The Finalization tab's refusal notice for a cancelled event.
_FINALIZATION_CANCELLED_NOTICE = "This Show & Sell was cancelled and cannot be finalized."

#: The Sales tab's lock notice for a cancelled event.
_SALES_LOCKED_NOTICE = "Sales are locked because this Show & Sell is Cancelled."

#: The event page settles within the default 30s action timeout plus this
#: grace; the campaign tab's refetch after the cancel write is the slowest
#: transition in the proof.
_SETTLE_TIMEOUT_MS = 30_000


# ---------------------------------------------------------------------------
# Environment resolution (mirrors the repo's e2e conventions)
# ---------------------------------------------------------------------------


def _environment_from_base_url(base_url: str) -> str:
    """Derive the deployment environment name from the E2E base URL.

    Mirrors the repo's e2e convention: a bare hostname (``localhost`` — the
    local-frontend-against-the-deployed-backend development flow) or an
    unparseable URL falls back to ``dev``; the bare ``kernelworx.app`` /
    ``www.kernelworx.app`` hosts are ``prod``; a multi-part hostname's first
    label (``dev.kernelworx.app`` -> ``dev``) is the environment.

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


def _table_name(table_type: str) -> str:
    """Return the fully qualified DynamoDB table name for *table_type*.

    Reads ``TEST_<TYPE>_TABLE`` when set, otherwise the standard deployed
    ``kernelworx-{table_type}-{abbrev}-{env}`` naming.
    """
    env_var = "TEST_" + table_type.upper().replace("-", "_") + "_TABLE"
    if os.environ.get(env_var):
        return os.environ[env_var]
    env = _environment_from_base_url(os.environ["E2E_BASE_URL"])
    abbrev = _REGION_ABBREV.get(os.environ.get("TEST_REGION", "us-east-1"), "ue1")
    return f"kernelworx-{table_type}-{abbrev}-{env}"


# ---------------------------------------------------------------------------
# DynamoDB cleanup
# ---------------------------------------------------------------------------


class _CancellationResourceCleaner:
    """Tracks this module's seeded resources and purges them zero-Scan at teardown.

    Every seeded record lands in one of four partition-key prefixes:
    ``UNIT#`` (unit rows), ``JOIN#`` (the unit campaign's join-code pointer),
    the unit-campaign's own ``UC#`` id (every ledger row the Show & Sell
    surface writes under it — the event row, its allocations, and its movement
    rows), and ``EVENT_LOOKUP#`` (the event's own partition). Sweeping those
    prefixes removes everything this module created; the sweep is idempotent
    and needs no Scan.
    """

    def __init__(self) -> None:
        self._units: set[str] = set()
        self._unit_campaigns: set[str] = set()
        self._join_codes: set[str] = set()
        self._events: set[str] = set()

    def track_unit(self, unit_id: str) -> None:
        self._units.add(unit_id)

    def track_unit_campaign(self, unit_campaign_id: str) -> None:
        self._unit_campaigns.add(unit_campaign_id)

    def track_join_code(self, join_code: str) -> None:
        self._join_codes.add(join_code)

    def track_show_and_sell(self, show_and_sell_id: str) -> None:
        self._events.add(show_and_sell_id)

    @staticmethod
    def _pk_candidates(prefix: str, identifier: str) -> frozenset[str]:
        """Return the partition-key spellings a record may live under."""
        bare = identifier.rsplit("#", 1)[-1]
        return frozenset({f"{prefix}{identifier}", f"{prefix}{bare}"})

    def _purge_partition(self, pk: str) -> list[str]:
        """Delete every item under *pk* from both tables the module writes."""
        failures: list[str] = []
        for table_type in ("units", _LEDGER_TABLE_TYPE):
            table = boto3.resource("dynamodb", region_name=os.environ.get("TEST_REGION", "us-east-1")).Table(
                _table_name(table_type)
            )
            try:
                key = None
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
            except Exception as exc:  # noqa: BLE001 — collect, never raise
                failures.append(f"{table_type} {pk}: {exc}")
        return failures

    def cleanup(self) -> list[str]:
        """Sweep every tracked partition key; return failure strings."""
        failures: list[str] = []
        for unit_id in self._units:
            for pk in self._pk_candidates("UNIT#", unit_id):
                failures.extend(self._purge_partition(pk))
        for unit_campaign_id in self._unit_campaigns:
            # The unit campaign id already carries UC#, so sweep it as-is.
            failures.extend(self._purge_partition(unit_campaign_id))
        for join_code in self._join_codes:
            for pk in self._pk_candidates("JOIN#", join_code):
                failures.extend(self._purge_partition(pk))
        for event_id in self._events:
            for pk in self._pk_candidates("EVENT_LOOKUP#", event_id):
                failures.extend(self._purge_partition(pk))
        return failures


def _require(state: dict[str, str], key: str) -> str:
    """Return ``state[key]`` or fail with the key that seeding never wrote."""
    if key not in state:
        pytest.fail(f"Module state key {key!r} was never populated; a seeding test must have failed first")
    return state[key]


@pytest.fixture(scope="module")
def _module_state() -> dict[str, str]:
    """Mutable dict shared across all tests in this module."""
    return {}


@pytest.fixture(scope="module")
def _cancellation_cleaner() -> Any:
    """Track this module's resources; purge them zero-Scan at teardown.

    Yields:
        The cleaner the seeding and proof tests track resources into.
    """
    cleaner = _CancellationResourceCleaner()
    yield cleaner
    failures = cleaner.cleanup()
    if failures:
        _handle_cleanup_error(
            "Show & Sell cancellation smoke resource cleanup failed",
            RuntimeError("; ".join(failures)),
        )


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------


def _base_instant() -> datetime:
    """Return the current instant truncated to whole minutes.

    Returns:
        A timezone-aware UTC datetime with zero seconds and microseconds.
    """
    now = datetime.now(timezone.utc)
    return now.replace(second=0, microsecond=0)


def _iso(moment: datetime) -> str:
    """Return *moment* as the ISO-8601 UTC string the API accepts."""
    return moment.isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Ledger reads (verification)
# ---------------------------------------------------------------------------


def _ledger_partition_items(unit_campaign_id: str) -> dict[str, dict[str, Any]]:
    """Return every ledger row under the unit campaign's partition, keyed by sort key.

    Args:
        unit_campaign_id: The unit campaign's id — the ledger's partition key
            for every Show & Sell row (the ``ledger_pk()`` spelling carries the
            ``UC#`` prefix as-is).

    Returns:
        The partition's items keyed by their ``sk`` values.
    """
    table = boto3.resource("dynamodb", region_name=os.environ.get("TEST_REGION", "us-east-1")).Table(
        _table_name(_LEDGER_TABLE_TYPE)
    )
    items: dict[str, dict[str, Any]] = {}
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
            items[str(item["sk"])] = item
        key = response.get("LastEvaluatedKey")
        if key is None:
            return items


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_seed_catalog_unit_and_campaign(
    owner_page: Page,
    _module_state: dict[str, str],
    _cancellation_cleaner: _CancellationResourceCleaner,
) -> None:
    """Seed the Caramel catalog, the unit, and its unit campaign.

    The catalog carries the single product every allocation in this module
    reserves against; the unit campaign hosts the Show & Sell tab.
    """
    suffix = uuid4().hex[:8]
    catalog_name = f"Smoke Caramel {suffix}"
    unit_display_name = f"Smoke Cancel {suffix}"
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

    _cancellation_cleaner.track_unit(unit_id)
    _cancellation_cleaner.track_unit_campaign(unit_campaign_id)
    _cancellation_cleaner.track_join_code(join_code)

    _module_state["suffix"] = suffix
    _module_state["catalog_name"] = catalog_name
    _module_state["unit_id"] = unit_id
    _module_state["unit_campaign_id"] = unit_campaign_id


@pytest.mark.smoke
def test_active_event_cancels_through_the_ui(
    owner_page: Page,
    _module_state: dict[str, str],
    _cancellation_cleaner: _CancellationResourceCleaner,
) -> None:
    """Create an ACTIVE event, cancel it through the dialog, and watch it lock.

    The event's window already contains *now* when it is created — effective
    status ACTIVE — so this is exactly the path the deployed defect refused.
    The proof asserts the action exists, the write lands, the card flips to
    *Cancelled* and loses both its actions, and the reserved stock releases.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    suffix = _require(_module_state, "suffix")

    base = _base_instant()
    location = f"Cancelled Fairgrounds {suffix}"
    reason = f"Smoke cancellation {suffix}"

    # Stock to reserve: a receipt of 4 Caramel makes 4 boxes sellable, so the
    # cancellation has an allocation release to prove.
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    campaign.record_receipt(_PRODUCT, 4)
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_SELLABLE) == 4, (
        "The receipt must leave 4 boxes sellable before the event reserves 2"
    )

    ss = ShowAndSellPage(owner_page)
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    # A window that already contains now: the event is ACTIVE on creation.
    ss.create_event(location, _iso(base - timedelta(hours=1)), _iso(base + timedelta(hours=3)))
    event_id = ss.open_event(location)
    _cancellation_cleaner.track_show_and_sell(event_id)

    # The defect: an ACTIVE event offered no Cancel Event action. It must —
    # enabled, on a card whose chip reads Active.
    card = ss.event_card(location)
    expect(card).to_contain_text(_STATUS_ACTIVE, timeout=_SETTLE_TIMEOUT_MS)
    cancel_button = card.get_by_role("button", name=ShowAndSellPage._CANCEL_EVENT_BTN, exact=True)
    expect(cancel_button).to_be_enabled(timeout=_SETTLE_TIMEOUT_MS)

    # Reserve stock for the event so the cancellation has a release to prove.
    ss.set_target_quantity(_PRODUCT, 2)
    ss.save_allocations()
    expect(ss.allocation_row(_PRODUCT)).to_contain_text("2 remaining", timeout=_SETTLE_TIMEOUT_MS)

    # Back to the campaign tab: cancel through the dialog.
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    ss.cancel_event(location, reason)

    # The card flips to Cancelled and loses both its actions.
    cancelled_card = ss.event_card(location)
    expect(cancelled_card).to_contain_text(ShowAndSellPage._STATUS_CANCELLED, timeout=_SETTLE_TIMEOUT_MS)
    expect(
        cancelled_card.get_by_role("button", name="Edit", exact=True),
    ).to_have_count(0, timeout=_SETTLE_TIMEOUT_MS)
    expect(
        cancelled_card.get_by_role("button", name=ShowAndSellPage._CANCEL_EVENT_BTN, exact=True),
    ).to_have_count(0, timeout=_SETTLE_TIMEOUT_MS)

    _module_state["event_id"] = event_id
    _module_state["location"] = location
    _module_state["reason"] = reason


@pytest.mark.smoke
def test_cancelled_event_persists_and_locks(
    owner_page: Page,
    _module_state: dict[str, str],
    _cancellation_cleaner: _CancellationResourceCleaner,
) -> None:
    """Assert the cancellation survived a reload, settled in the ledger, and locked the page.

    Three layers, in order: the campaign tab after a full page reload still
    reads *Cancelled* with no actions (the state is persisted, not a
    client-side artifact); the ledger row says ``status = CANCELLED`` with the
    recorded reason and the allocation row has settled to RELEASED / 0
    remaining; and the event page is operationally locked — allocation inputs
    and *Save Allocations* disabled, no *Add Slot* on the Slots tab, the Sales
    tab explaining the lock, and the Finalization tab refusing.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    event_id = _require(_module_state, "event_id")
    location = _require(_module_state, "location")
    reason = _require(_module_state, "reason")

    # --- Persistence across a full page reload ------------------------------
    ss = ShowAndSellPage(owner_page)
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    owner_page.reload()
    ss.wait_for_loading()
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    reloaded_card = ss.event_card(location)
    expect(reloaded_card).to_contain_text(ShowAndSellPage._STATUS_CANCELLED, timeout=_SETTLE_TIMEOUT_MS)
    expect(
        reloaded_card.get_by_role("button", name=ShowAndSellPage._CANCEL_EVENT_BTN, exact=True),
    ).to_have_count(0, timeout=_SETTLE_TIMEOUT_MS)

    # --- The ledger row behind the card ------------------------------------
    items = _ledger_partition_items(unit_campaign_id)
    event_key = f"EVENT#{event_id}"
    assert event_key in items, f"The event ledger row {event_key} is missing from the partition"
    event_row = items[event_key]
    assert event_row["status"] == "CANCELLED", f"The event row reads {event_row['status']!r}; expected CANCELLED"
    assert event_row.get("cancellationReason") == reason, (
        f"The event row's reason is {event_row.get('cancellationReason')!r}; expected {reason!r}"
    )
    alloc_rows = [
        item for sk, item in items.items() if sk.startswith("ALLOC#") and item.get("showAndSellId") == event_id
    ]
    assert alloc_rows, f"No allocation row exists for event {event_id}"
    alloc_row = alloc_rows[0]
    assert alloc_row["status"] == "RELEASED", f"The allocation row reads {alloc_row['status']!r}; expected RELEASED"
    assert int(alloc_row["remainingQty"]) == 0, (
        f"The allocation still holds {alloc_row['remainingQty']} units after the cancellation"
    )

    # --- The event page is operationally locked -----------------------------
    ss.goto_event(unit_id, event_id)
    expect(ss.status_chip()).to_have_text(ShowAndSellPage._STATUS_CANCELLED, timeout=_SETTLE_TIMEOUT_MS)

    # Allocations tab (the default): inputs disabled, Save disabled, the
    # released row visible.
    ss.switch_to_tab(_TAB_ALLOCATIONS)
    target_input = owner_page.get_by_label(ShowAndSellPage._TARGET_LABEL_TEMPLATE.format(product=_PRODUCT))
    expect(target_input).to_be_disabled(timeout=_SETTLE_TIMEOUT_MS)
    expect(
        ss.get_by_role_button(ShowAndSellPage._SAVE_ALLOCATIONS_BTN),
    ).to_be_disabled(timeout=_SETTLE_TIMEOUT_MS)
    expect(ss.allocation_row(_PRODUCT)).to_contain_text("0 remaining", timeout=_SETTLE_TIMEOUT_MS)

    # Slots tab: the locked section offers no Add Slot.
    ss.switch_to_tab(_TAB_SLOTS)
    expect(
        ss.get_by_role_button(ShowAndSellPage._ADD_SLOT_BTN),
    ).to_have_count(0, timeout=_SETTLE_TIMEOUT_MS)

    # Sales tab: the lock is explained, not hidden.
    ss.switch_to_tab(_TAB_SALES)
    expect(ss.page.get_by_text(_SALES_LOCKED_NOTICE)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)

    # Finalization tab: finalization is refused with a reason.
    ss.switch_to_tab(_TAB_FINALIZATION)
    expect(ss.page.get_by_text(_FINALIZATION_CANCELLED_NOTICE)).to_be_visible(timeout=_SETTLE_TIMEOUT_MS)
