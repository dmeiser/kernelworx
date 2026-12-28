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
removes everything afterwards.

Status legend (mirrored in ``tests/e2e/proof_registry.py`` and
``docs/FRONTEND_HAPPY_PATH_PROOF.md``): regression guards for the reported
overlaps. Green proves the geometry is clean; red on unfixed dev is the
executable proof that the screenshot defects were real.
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

FLOW_OVERLAP_INVENTORY = "FLOW-OVERLAP"
FLOW_OVERLAP_EVENT = "FLOW-SS-12"
FLOW_OVERLAP_HEADER = "FLOW-SS-13"

#: The three inventory row actions whose overlap the screenshots reported.
INVENTORY_ACTIONS = ("Record Receipt", "Adjust Stock", "Adjust On Order")

#: The en dash the production window formatter uses between start and end.
_WINDOW_DASH = "–"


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
    """Return the position row's three action buttons as named locators."""
    campaign_page = UnitCampaignPage(page)
    campaign_page.goto(seeded.unit_id, seeded.unit_campaign_id)
    campaign_page.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    row = campaign_page.position_row(seeded.product_name)
    expect(row).to_be_visible(timeout=15_000)
    return [(action, row.get_by_role("button", name=action, exact=True)) for action in INVENTORY_ACTIONS]


@pytest.mark.smoke
def test_proof_inventory_row_actions_no_overlap_desktop(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The three inventory row buttons never paint on top of each other (desktop)."""
    seeded = _require_seeded(_module_state)
    expect_no_pairwise_overlap(_inventory_action_pair(seeded, owner_page))
    capture_evidence(owner_page, FLOW_OVERLAP_INVENTORY, "inventory-no-overlap-desktop")


@pytest.mark.smoke
def test_proof_inventory_row_actions_no_overlap_mobile(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The same buttons never overlap on a phone viewport (390x844)."""
    seeded = _require_seeded(_module_state)
    use_mobile_viewport(owner_page)
    expect_no_pairwise_overlap(_inventory_action_pair(seeded, owner_page))
    capture_evidence(owner_page, FLOW_OVERLAP_INVENTORY, "inventory-no-overlap-mobile")


# ---------------------------------------------------------------------------
# Show & Sell event card — datetime line vs chips/actions (desktop + mobile)
# ---------------------------------------------------------------------------


def _event_card_pairs(page: Page, seeded: SeededUnitCampaign, location: str) -> list[tuple[str, Locator]]:
    """Return the event card's datetime line vs every chip and its Open action."""
    ss = ShowAndSellPage(page)
    ss.goto_campaign(seeded.unit_id, seeded.unit_campaign_id)
    ss.switch_to_tab(ShowAndSellPage.TAB_SHOW_SELLS)
    card = ss.event_card(location)
    expect(card).to_be_visible(timeout=15_000)

    window = card.locator("p").filter(has_text=_WINDOW_DASH).first
    expect(window).to_be_visible(timeout=10_000)
    pairs: list[tuple[str, Locator]] = [("event window line", window)]

    chips = card.locator(".MuiChip-root")
    for index in range(chips.count()):
        pairs.append((f"event card chip #{index}", chips.nth(index)))
    pairs.append(("Open Event action", card.get_by_role("button", name="Open Event", exact=True)))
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


# ---------------------------------------------------------------------------
# Show & Sell event page header — window subtitle vs status/action (desktop + mobile)
# ---------------------------------------------------------------------------


def _event_header_pairs(page: Page, seeded: SeededUnitCampaign, event_id: str) -> list[tuple[str, Locator]]:
    """Return the event header's window subtitle vs the status chip and action."""
    ss = ShowAndSellPage(page)
    ss.goto_event(seeded.unit_id, seeded.unit_campaign_id, event_id)

    # The header subtitle is the only text node pairing the window with the
    # unit timezone ("… – … · America/Denver"); the card's window line has no
    # timezone suffix, so this regex cannot match the wrong element.
    subtitle = page.get_by_text(re.compile(r"\d{1,2}:\d{2}.*" + _WINDOW_DASH + r".*·")).first
    expect(subtitle).to_be_visible(timeout=15_000)
    pairs: list[tuple[str, Locator]] = [("event header window subtitle", subtitle)]
    pairs.append(("event header status chip", page.get_by_text("ACTIVE", exact=True).first))
    pairs.append(("Printable Sheets action", page.get_by_role("button", name="Printable Sheets", exact=True)))
    return pairs


@pytest.mark.smoke
def test_proof_event_header_window_no_overlap_desktop(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The event page header's datetime subtitle collides with nothing (desktop)."""
    seeded = _require_seeded(_module_state)
    event_id = str(_module_state["event_id"]) if _module_state.get("event_id") else ""
    assert event_id, "Module not seeded: 'event_id' missing (file order broken?)"
    expect_no_pairwise_overlap(_event_header_pairs(owner_page, seeded, event_id))
    capture_evidence(owner_page, FLOW_OVERLAP_HEADER, "event-header-no-overlap-desktop")


@pytest.mark.smoke
def test_proof_event_header_window_no_overlap_mobile(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The same header geometry holds on a phone viewport (390x844)."""
    seeded = _require_seeded(_module_state)
    event_id = str(_module_state["event_id"]) if _module_state.get("event_id") else ""
    assert event_id, "Module not seeded: 'event_id' missing (file order broken?)"
    use_mobile_viewport(owner_page)
    expect_no_pairwise_overlap(_event_header_pairs(owner_page, seeded, event_id))
    capture_evidence(owner_page, FLOW_OVERLAP_HEADER, "event-header-no-overlap-mobile")
