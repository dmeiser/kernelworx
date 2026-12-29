"""Seed helpers for the frontend proof tests (units, unit campaigns, events).

The proof suites (``tests/e2e/test_proof_*.py``) need a small, deterministic
unit-campaign world of their own so their assertions cannot couple to another
lane's module state.  Each proof module builds ONE module-scoped fixture on
top of these functions; every entity gets a fresh unique suffix, and the
suite-wide TypeScript cleanup (``tests/e2e/conftest.py``'s ``global_cleanup``)
removes the data at run end — the same contract the unit-onboarding and
Show & Sell suites rely on.

Seeding is UI-driven (the same operations a real user performs), except for
the *active* event's window, which is created with a start instant in the
current minute so ``derive_effective_status`` reports ``ACTIVE`` immediately
without the test having to wait out a future start time.
"""

from __future__ import annotations

import re
import urllib.parse
import uuid
from dataclasses import dataclass

from playwright.sync_api import Page, expect

from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.show_and_sell_page import ShowAndSellPage
from tests.e2e.pages.unit_campaign_page import UnitCampaignPage
from tests.e2e.pages.units_page import UnitsPage
from tests.e2e.utils.unit_time import DEFAULT_UNIT_TIMEZONE, single_day_active_window

#: Product every seeded catalog carries (name is the UI-facing identity).
SEED_PRODUCT: str = "Proof Popcorn"

#: Dollar price the seeded catalog's product carries (the editor converts to cents).
SEED_PRODUCT_PRICE: float = 12.5

#: Unit geography used by every seeded unit (unique unit *numbers* keep units distinct).
SEED_CITY: str = "Denver"
SEED_STATE: str = "CO"
SEED_UNIT_TYPE: str = "Pack"


def unique_suffix() -> str:
    """Return a fresh 8-hex-char suffix for unique entity names."""
    return uuid.uuid4().hex[:8]


def unique_unit_number() -> int:
    """Return a 6-digit unit number unlikely to collide across runs."""
    return int(uuid.uuid4().hex[:6], 16) % 900_000 + 100_000


@dataclass(frozen=True)
class SeededUnitCampaign:
    """One seeded unit + unit campaign world for a proof module."""

    suffix: str
    catalog_name: str
    product_name: str
    unit_id: str
    unit_display_name: str
    unit_campaign_id: str
    unit_campaign_name: str
    join_code: str


def seed_catalog(page: Page, suffix: str) -> tuple[str, str]:
    """Create a private catalog carrying :data:`SEED_PRODUCT`.

    Args:
        page: An authenticated owner page.
        suffix: Unique suffix for the catalog name.

    Returns:
        ``(catalog_name, product_name)``.
    """
    catalog_name = f"Proof Catalog {suffix}"
    catalogs = CatalogsPage(page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    created = catalogs.create_catalog(catalog_name, [{"productName": SEED_PRODUCT, "price": SEED_PRODUCT_PRICE}])
    assert created == catalog_name, f"Catalog creation returned {created!r}; expected {catalog_name!r}"
    return catalog_name, SEED_PRODUCT


def seed_unit_and_campaign(page: Page, suffix: str, catalog_name: str) -> SeededUnitCampaign:
    """Create a unit and one unit campaign referencing *catalog_name*.

    Walks the real UI path: ``/units`` → *Create Unit* → unit detail →
    *Campaigns* tab → *Create Unit Campaign* (join code captured by diffing
    the codes before/after), then resolves the unit campaign id through the
    campaign row's *Open Campaign* navigation.

    Args:
        page: An authenticated owner page.
        suffix: Unique suffix for entity names.
        catalog_name: Catalog the unit campaign references.

    Returns:
        The populated :class:`SeededUnitCampaign`.
    """
    unit_display_name = f"Proof Unit {suffix}"
    unit_campaign_name = f"Proof Campaign 2026 {suffix}"

    units = UnitsPage(page)
    units.goto()
    assert units.create_unit(SEED_UNIT_TYPE, unique_unit_number(), SEED_CITY, SEED_STATE, unit_display_name), (
        "A unique unit must create cleanly (no duplicate-metadata warning)"
    )
    units.open_unit(unit_display_name)
    match = re.search(r"/units/([^/]+)", page.url)
    assert match, f"Expected a /units/{{unitId}} URL after View; got: {page.url}"
    unit_id = urllib.parse.unquote(match.group(1))

    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    codes_before = set(units.get_join_codes())

    campaign_page = UnitCampaignPage(page)
    unit_campaign_id = campaign_page.create_in_unit(unit_id, unit_campaign_name, 2026, catalog_name)

    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    new_codes = set(units.get_join_codes()) - codes_before
    assert len(new_codes) == 1, f"Expected exactly one new join code; got {sorted(new_codes)}"
    join_code = new_codes.pop()

    # Pin the unit's timezone so the proof world is deterministic in any
    # browser timezone: the event page's window renderings, the slot dialogs'
    # wall-clock inputs, and the calendar export's start/end timestamps all carry it.
    units.switch_to_tab(UnitsPage.TAB_SETTINGS)
    page.get_by_label("Timezone").fill(DEFAULT_UNIT_TIMEZONE)
    units.save_settings()

    return SeededUnitCampaign(
        suffix=suffix,
        catalog_name=catalog_name,
        product_name=SEED_PRODUCT,
        unit_id=unit_id,
        unit_display_name=unit_display_name,
        unit_campaign_id=unit_campaign_id,
        unit_campaign_name=unit_campaign_name,
        join_code=join_code,
    )


def record_seed_receipt(page: Page, seeded: SeededUnitCampaign, quantity: int = 10) -> None:
    """Record an opening receipt so the unit campaign has inventory positions.

    Positions (and therefore the *Record Receipt* / *Adjust Stock* / *Adjust
    On Order* action buttons) only render once stock exists; this seeds the
    minimal stock through the real receipt dialog.

    Args:
        page: An authenticated owner page.
        seeded: The seeded unit campaign world.
        quantity: Units received.
    """
    campaign_page = UnitCampaignPage(page)
    campaign_page.goto(seeded.unit_id, seeded.unit_campaign_id)
    campaign_page.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    campaign_page.record_receipt(seeded.product_name, quantity, "Proof seed receipt")


def seed_active_event(page: Page, seeded: SeededUnitCampaign, suffix: str = "") -> tuple[str, str]:
    """Create a Show & Sell event whose window is ACTIVE right now.

    ``derive_effective_status`` maps ``[start, end)`` to ACTIVE, and neither
    the dialog's client validation nor the server's ``validate_event_window``
    requires the start to be in the future — only ``start < end``.  The window
    therefore comes from :func:`~tests.e2e.utils.unit_time.single_day_active_window`:
    it opens 5 minutes in the PAST (clock-skew-proof: the server's ``now`` is
    guaranteed inside ``[start, end)``) and closes either 3 hours ahead or at
    the unit timezone's 23:59, whichever comes first — so the event is ACTIVE
    immediately with no waiting AND the window stays on one calendar date, the
    shape the single-day create dialog can express.

    Args:
        page: An authenticated owner page.
        seeded: The seeded unit campaign world.
        suffix: Optional unique location suffix.

    Returns:
        ``(event_id, location_name)`` — the identifier decoded from the event
        page URL plus the location name the event card renders under.
    """
    start_at, end_at = single_day_active_window(DEFAULT_UNIT_TIMEZONE)
    location = f"Proof Active Event {suffix or seeded.suffix}"
    ss = ShowAndSellPage(page)
    ss.goto_campaign(seeded.unit_id, seeded.unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    ss.create_event(location, start_at, end_at)
    event_id = ss.open_event(location)
    # The event page's header chip carries the friendly effective-status label
    # (Active), which is the state every ACTIVE-event assertion below depends on.
    expect(page.get_by_text("Active", exact=True).first).to_be_visible(timeout=10_000)
    return event_id, location
