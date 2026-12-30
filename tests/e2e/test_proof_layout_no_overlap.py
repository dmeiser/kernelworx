"""Bounding-box overlap proof for the reported visual defect classes.

The user-facing screenshots that opened this audit showed two overlap
defects that no functional test could see, because ``is_visible()`` and
``inner_text()`` both pass on a control that is *painted on top of another
control*:

1. overlapping inventory actions (the *Record Receipt* / *Adjust Stock* /
   *Adjust On Order* row buttons);
2. overlapping Show & Sell datetime labels (the event card's window line and
   the event page header's window subtitle colliding with chips/actions).

Every test here measures real rendered bounding boxes (viewport coordinates)
and fails on any interpenetration beyond :data:`OVERLAP_TOLERANCE_PX`, at
desktop (1280x720 default) AND phone (390x844) viewports. Failure messages
carry both boxes, so a red test is self-explanatory evidence.

Seeding follows the suite's ``_module_state`` convention (file order required):
the first test seeds one unit-campaign world — catalog, unit, unit campaign,
opening receipt (so positions render), and an ACTIVE Show & Sell event (so the
event card and event-page header both exist). Suite-wide TypeScript cleanup
removes everything afterwards, including the long-text stress events the
FLOW-SS-12/13 stress tests create.

Status legend (mirrored in ``tests/e2e/proof_registry.py`` and
``docs/FRONTEND_HAPPY_PATH_PROOF.md``): regression guards for the reported
overlaps — the remediation lanes (80a03669, 9671278f) have landed, so green
proves the fixes hold and red is regression evidence, not a pending fix.

The measured pairs cover every element that shares a surface with the window
text: on the event card, the location heading and the Edit and Cancel Event
actions join the window line, chips, and Open Event; on the event page
header, the location title joins the window subtitle, status chip, and
Printable Sheets (the header's action slot has no Edit — Edit lives on the
card). The two stress tests re-measure the same extended pairs under a
~110-character location and the all-day single-day window ("12:00 AM –
11:59 PM"), the longest window text the single-day model can render, where
the defect class is most likely to reappear.
"""

from __future__ import annotations

import re
from uuid import uuid4

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.pages.show_and_sell_page import ShowAndSellPage
from tests.e2e.pages.unit_campaign_page import UnitCampaignPage
from tests.e2e.utils.mobile import use_mobile_viewport
from tests.e2e.utils.proof_evidence import capture_evidence
from tests.e2e.utils.proof_seed import (
    SeededUnitCampaign,
    record_seed_receipt,
    seed_active_event,
    seed_catalog,
    seed_unit_and_campaign,
)
from tests.e2e.utils.ui_geometry import expect_no_pairwise_overlap
from tests.e2e.utils.unit_time import DEFAULT_UNIT_TIMEZONE, longest_single_day_window

FLOW_OVERLAP_INVENTORY = "FLOW-OVERLAP"
FLOW_OVERLAP_EVENT = "FLOW-SS-12"
FLOW_OVERLAP_HEADER = "FLOW-SS-13"

#: The three inventory row actions whose overlap the screenshots reported.
INVENTORY_ACTIONS = ("Record Receipt", "Adjust Stock", "Adjust On Order")

#: The en dash the production window formatter uses between start and end.
_WINDOW_DASH = "–"

#: A ~110-character location for the stress cases (the backend caps location
#: names at 120 characters, MAX_LOCATION_NAME_LEN — the 8-character run suffix
#: must fit under it, exactly as the remediation lane's stress tests do).
_LONG_LOCATION = "Community Center for the Arts, Sciences, and Historic Preservation Annual Fundraising Showcase"


def _create_long_active_event(page: Page, ss: ShowAndSellPage, unit_id: str, unit_campaign_id: str) -> tuple[str, str]:
    """Create a long-location ACTIVE event carrying the all-day single-day window.

    The window opening in the past is the same clock-skew-proof trick the
    seed world uses: neither client nor server validation requires a future
    start, so the event is ACTIVE immediately and carries the Edit action.
    Under the single-day model the longest window text the card can render is
    today 00:00–23:59 in the unit's timezone, which contains now (ACTIVE) at
    every hour but the last — :func:`longest_single_day_window` raises loudly
    in that edge instead of creating a mis-shaped window.

    Returns:
        ``(event_id, location)`` — the id decoded from the event-page URL and
        the location name the card renders under.
    """
    start_at, end_at = longest_single_day_window(DEFAULT_UNIT_TIMEZONE)
    location = f"{_LONG_LOCATION} {uuid4().hex[:8]}"
    ss.goto_campaign(unit_id, unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    ss.create_event(location, start_at, end_at)
    event_id = ss.open_event(location)
    return event_id, location


@pytest.fixture(scope="module")
def _module_state() -> dict[str, object]:
    """Mutable dict shared across this module's tests (file order required)."""
    return {}


def _require_seeded(state: dict[str, object]) -> SeededUnitCampaign:
    """Return the seeded world, failing with a clear message when unseeded."""
    value = state.get("seeded")
    assert isinstance(value, SeededUnitCampaign), "Module not seeded: 'seeded' missing (file order broken?)"
    return value


# ---------------------------------------------------------------------------
# Seeding (must run first — file order)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_seed_overlap_world(owner_page: Page, ensure_owner_catalog: None, _module_state: dict) -> None:
    """Seed the inventory + Show & Sell world the overlap assertions measure."""
    suffix = uuid4().hex[:8]
    catalog_name, _product = seed_catalog(owner_page, suffix)
    seeded = seed_unit_and_campaign(owner_page, suffix, catalog_name)
    record_seed_receipt(owner_page, seeded)
    event_id, location = seed_active_event(owner_page, seeded)
    _module_state["seeded"] = seeded
    _module_state["event_id"] = event_id
    _module_state["location"] = location
    capture_evidence(owner_page, FLOW_OVERLAP_INVENTORY, "seeded-world")


# ---------------------------------------------------------------------------
# Inventory row actions — pairwise geometry (desktop + mobile)
# ---------------------------------------------------------------------------


def _inventory_action_pair(seeded: SeededUnitCampaign, page: Page) -> list[tuple[str, Locator]]:
    """Return the position row's three action buttons as named locators.

    Measured in the Stock tab's compact DEFAULT view — six metric columns plus
    the Actions cell — which is what a user sees on arrival and where the
    reported overlap lived.  The buttons are ``Tooltip``-wrapped
    ``IconButton``s whose ``aria-label`` is the action name, so the same
    lookups resolve in the expanded twelve-metric view too.
    """
    campaign_page = UnitCampaignPage(page)
    campaign_page.goto(seeded.unit_id, seeded.unit_campaign_id)
    campaign_page.switch_to_tab(UnitCampaignPage.TAB_STOCK)
    row = campaign_page.position_row(seeded.product_name)
    expect(row).to_be_visible(timeout=15_000)
    return [(action, row.get_by_role("button", name=action, exact=True)) for action in INVENTORY_ACTIONS]


@pytest.mark.smoke
def test_proof_inventory_row_actions_no_overlap_desktop(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The three inventory row icon buttons never paint on top of each other (desktop)."""
    seeded = _require_seeded(_module_state)
    expect_no_pairwise_overlap(_inventory_action_pair(seeded, owner_page))
    capture_evidence(owner_page, FLOW_OVERLAP_INVENTORY, "inventory-no-overlap-desktop")


@pytest.mark.smoke
def test_proof_inventory_row_actions_no_overlap_mobile(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The same icon buttons never overlap on a phone viewport (390x844)."""
    seeded = _require_seeded(_module_state)
    use_mobile_viewport(owner_page)
    expect_no_pairwise_overlap(_inventory_action_pair(seeded, owner_page))
    capture_evidence(owner_page, FLOW_OVERLAP_INVENTORY, "inventory-no-overlap-mobile")


# ---------------------------------------------------------------------------
# Show & Sell event card — datetime line vs chips/actions (desktop + mobile)
# ---------------------------------------------------------------------------


def _event_card_pairs(page: Page, seeded: SeededUnitCampaign, location: str) -> list[tuple[str, Locator]]:
    """Return every element sharing the event card surface as named locators.

    The pairs cover the location heading, the window line, every chip, and
    the card's actions (Open Event, Edit, Cancel Event) — the full set that
    stacks or wraps around the datetime text, so a collision with any
    neighbour fails.  The heading locator mirrors the page object's card
    anchor (the location name is the card's first line) so this module stays
    self-contained.
    """
    ss = ShowAndSellPage(page)
    ss.goto_campaign(seeded.unit_id, seeded.unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    card = ss.event_card(location)
    expect(card).to_be_visible(timeout=15_000)

    heading = card.locator("h6, p").filter(has_text=re.compile(rf"^\s*{re.escape(location)}\s*$")).first
    expect(heading).to_be_visible(timeout=10_000)
    window = card.locator("p").filter(has_text=_WINDOW_DASH).first
    expect(window).to_be_visible(timeout=10_000)
    pairs: list[tuple[str, Locator]] = [("event card location heading", heading), ("event card window line", window)]

    chips = card.locator(".MuiChip-root")
    for index in range(chips.count()):
        pairs.append((f"event card chip #{index}", chips.nth(index)))
    pairs.append(("Open Event action", card.get_by_role("button", name="Open Event", exact=True)))
    # isEditable excludes FINALIZED/CANCELLED only, and isCancellable admits
    # every unlocked status, so an ACTIVE event always carries both the Edit
    # and the Cancel Event actions next to Open Event.
    pairs.append(("Edit action", card.get_by_role("button", name="Edit", exact=True)))
    pairs.append(("Cancel Event action", card.get_by_role("button", name="Cancel Event", exact=True)))
    return pairs


@pytest.mark.smoke
def test_proof_event_card_datetime_no_overlap_desktop(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The event card's datetime label collides with nothing (desktop)."""
    seeded = _require_seeded(_module_state)
    location = str(_module_state["location"])
    expect_no_pairwise_overlap(_event_card_pairs(owner_page, seeded, location))
    capture_evidence(owner_page, FLOW_OVERLAP_EVENT, "event-card-no-overlap-desktop")


@pytest.mark.smoke
def test_proof_event_card_datetime_no_overlap_mobile(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The same card geometry holds on a phone viewport (390x844)."""
    seeded = _require_seeded(_module_state)
    location = str(_module_state["location"])
    use_mobile_viewport(owner_page)
    expect_no_pairwise_overlap(_event_card_pairs(owner_page, seeded, location))
    capture_evidence(owner_page, FLOW_OVERLAP_EVENT, "event-card-no-overlap-mobile")


@pytest.mark.smoke
def test_proof_event_card_long_text_never_overlap(owner_page: Page, _module_state: dict[str, object]) -> None:
    """A ~110-character location + all-day single-day window never overlap on the card.

    The stress surface for the reported defect class: the card stacks its
    lines and wraps its chip/action row, so long text must push the layout,
    never interleave. Measures the same extended pairs (location heading,
    window line, chips, Open Event, Edit, Cancel Event) at desktop and at
    390x844.
    """
    seeded = _require_seeded(_module_state)
    ss = ShowAndSellPage(owner_page)
    _event_id, location = _create_long_active_event(owner_page, ss, seeded.unit_id, seeded.unit_campaign_id)

    # _event_card_pairs re-navigates to the campaign tab, where the card lives.
    expect_no_pairwise_overlap(_event_card_pairs(owner_page, seeded, location))
    capture_evidence(owner_page, FLOW_OVERLAP_EVENT, "event-card-long-text-no-overlap-desktop")
    use_mobile_viewport(owner_page)
    expect_no_pairwise_overlap(_event_card_pairs(owner_page, seeded, location))
    capture_evidence(owner_page, FLOW_OVERLAP_EVENT, "event-card-long-text-no-overlap-mobile")


# ---------------------------------------------------------------------------
# Show & Sell event page header — window subtitle vs status/action (desktop + mobile)
# ---------------------------------------------------------------------------


def _event_header_pairs(
    page: Page, seeded: SeededUnitCampaign, event_id: str, location: str
) -> list[tuple[str, Locator]]:
    """Return every element sharing the event page header surface.

    The pairs cover the location title (the PageHeader h1), the window
    subtitle, the status chip, and the Printable Sheets action. The header's
    action slot has no Edit button (Edit lives on the event card), so the
    title is the header's only text neighbour of the location.
    """
    ss = ShowAndSellPage(page)
    ss.goto_event(seeded.unit_id, seeded.unit_campaign_id, event_id)

    title = page.get_by_role("heading", name=location, exact=True).first
    expect(title).to_be_visible(timeout=15_000)
    # The header subtitle is the only text node pairing the window with the
    # unit timezone ("… – … · America/Denver"); the card's window line has no
    # timezone suffix, so this regex cannot match the wrong element.
    subtitle = page.get_by_text(re.compile(r"\d{1,2}:\d{2}.*" + _WINDOW_DASH + r".*·")).first
    expect(subtitle).to_be_visible(timeout=15_000)
    pairs: list[tuple[str, Locator]] = [
        ("event header location title", title),
        ("event header window subtitle", subtitle),
    ]
    pairs.append(("event header status chip", page.get_by_text("Active", exact=True).first))
    pairs.append(("Printable Sheets action", page.get_by_role("button", name="Printable Sheets", exact=True)))
    return pairs


@pytest.mark.smoke
def test_proof_event_header_window_no_overlap_desktop(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The event page header's datetime subtitle collides with nothing (desktop)."""
    seeded = _require_seeded(_module_state)
    event_id = str(_module_state["event_id"]) if _module_state.get("event_id") else ""
    location = str(_module_state["location"])
    assert event_id, "Module not seeded: 'event_id' missing (file order broken?)"
    expect_no_pairwise_overlap(_event_header_pairs(owner_page, seeded, event_id, location))
    capture_evidence(owner_page, FLOW_OVERLAP_HEADER, "event-header-no-overlap-desktop")


@pytest.mark.smoke
def test_proof_event_header_window_no_overlap_mobile(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The same header geometry holds on a phone viewport (390x844)."""
    seeded = _require_seeded(_module_state)
    event_id = str(_module_state["event_id"]) if _module_state.get("event_id") else ""
    location = str(_module_state["location"])
    assert event_id, "Module not seeded: 'event_id' missing (file order broken?)"
    use_mobile_viewport(owner_page)
    expect_no_pairwise_overlap(_event_header_pairs(owner_page, seeded, event_id, location))
    capture_evidence(owner_page, FLOW_OVERLAP_HEADER, "event-header-no-overlap-mobile")


@pytest.mark.smoke
def test_proof_event_header_long_text_never_overlap(owner_page: Page, _module_state: dict[str, object]) -> None:
    """A ~110-character location + all-day single-day window never overlap on the header.

    The header's PageHeader stacks the title/subtitle block and the action
    (status chip + Printable Sheets) as wrapping flex items, so the long
    location title, the long window subtitle, the chip, and the button stay
    pairwise disjoint at both viewports. Self-contained: it creates its own
    long event rather than depending on the card stress test's state.
    """
    seeded = _require_seeded(_module_state)
    ss = ShowAndSellPage(owner_page)
    event_id, location = _create_long_active_event(owner_page, ss, seeded.unit_id, seeded.unit_campaign_id)
    # open_event left the page on the event header — the surface under test.

    expect_no_pairwise_overlap(_event_header_pairs(owner_page, seeded, event_id, location))
    capture_evidence(owner_page, FLOW_OVERLAP_HEADER, "event-header-long-text-no-overlap-desktop")
    use_mobile_viewport(owner_page)
    expect_no_pairwise_overlap(_event_header_pairs(owner_page, seeded, event_id, location))
    capture_evidence(owner_page, FLOW_OVERLAP_HEADER, "event-header-long-text-no-overlap-mobile")
