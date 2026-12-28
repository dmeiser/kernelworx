"""Control-actionability proof for the reported frontend defect classes.

Every test here asserts, in a real browser at desktop AND phone viewports
where noted, that a control a user must operate is:

* **visible** — rendered, not collapsed behind a state gate;
* **enabled** — not disabled by dead state;
* **clickable** — the topmost element at the control's centre point IS the
  control (or one of its descendants), i.e. nothing overlaps or obscures it.

Those are exactly the checks the functional smoke suite never made: the
reported defects (overlapping inventory actions, missing *Add Slot* on ACTIVE
events, dead-end unit join, missing unit-join QR, absent Unit Campaign option
on Accept Invite, broken Write/Generate Invite controls) all render fine to
``is_visible()``/``inner_text()`` assertions while failing a human.

Seeding follows the suite's established ``_module_state`` convention (file
order required — see ``tests/e2e/pytest.ini``): the first test seeds one
unit-campaign world (catalog, unit, unit campaign, opening receipt, ACTIVE
Show & Sell event) through :mod:`tests.e2e.utils.proof_seed`; later tests read
it. Suite-wide TypeScript cleanup removes everything afterwards.

Status legend (mirrored in ``tests/e2e/proof_registry.py`` and
``docs/FRONTEND_HAPPY_PATH_PROOF.md``):

* ``test_proof_inventory_actions_actionable_*`` — regression guard, expected
  green once the inventory-action overlap fix lands; red until then is real
  evidence of the reported defect.
* ``test_proof_add_slot_actionable_on_active_event`` — EXPECTED RED on unfixed
  dev: ``isScheduled`` gates *Add Slot* to ``SCHEDULED`` events only.
* ``test_proof_unit_join_qr_present`` — EXPECTED RED on unfixed dev: the join
  code renders as copy-text only; no scannable QR exists anywhere in the unit
  surfaces.
* ``test_proof_join_unit_campaign_without_seller_campaign`` — EXPECTED RED on
  unfixed dev: ``/join`` dead-ends on *"This profile has no campaigns yet."*
  Cross-lane dependency: the join mutation must also accept a missing seller
  campaign for the full success path.
* ``test_proof_accept_invite_modes_actionable_*`` and
  ``test_proof_share_invite_controls_actionable_*`` — proof of the controls
  the screenshots reported as broken; green iff the controls work.
"""

from __future__ import annotations

import re
import urllib.parse
from uuid import uuid4

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.base_page import BasePage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.share_page import SharePage
from tests.e2e.pages.show_and_sell_page import ShowAndSellPage
from tests.e2e.pages.unit_campaign_page import UnitCampaignPage
from tests.e2e.pages.units_page import UnitsPage
from tests.e2e.utils.mobile import use_mobile_viewport
from tests.e2e.utils.proof_evidence import capture_evidence
from tests.e2e.utils.proof_seed import (
    SeededUnitCampaign,
    record_seed_receipt,
    seed_active_event,
    seed_catalog,
    seed_unit_and_campaign,
)
from tests.e2e.utils.ui_geometry import expect_actionable

FLOW_CONTROLS = "FLOW-CONTROLS"
FLOW_ACCEPT_INVITE = "FLOW-UNITS-16"
FLOW_JOIN_QR = "FLOW-UNITS-15"
FLOW_JOIN_NO_CAMPAIGN = "FLOW-UNITS-14"
FLOW_INVITE_UI = "FLOW-INVITE-UI"
FLOW_SS_ADD_SLOT = "FLOW-SS-11"

#: The three inventory row actions the reported overlap involves.
INVENTORY_ACTIONS = ("Record Receipt", "Adjust Stock", "Adjust On Order")

#: Selectors for a scannable QR representation of the join code. The fix lane
#: is free to render the QR however it likes PROVIDED the element carries a
#: "qr"/"join" marker in alt/aria-label/data-testid — an unlabelled QR is an
#: accessibility failure anyway, so refusing it is correct, not brittle.
QR_MARKER_SELECTOR = (
    "img[alt*='qr' i], img[alt*='join' i], "
    "canvas[aria-label*='qr' i], svg[aria-label*='qr' i], svg[aria-label*='join' i], "
    "[data-testid*='qr' i], [data-testid*='join-code' i]"
)


@pytest.fixture(scope="module")
def _module_state() -> dict[str, object]:
    """Mutable dict shared across this module's tests (file order required)."""
    return {}


def _require(state: dict[str, object], key: str) -> SeededUnitCampaign:
    """Return the seeded world, failing with a clear message when unseeded."""
    value = state.get(key)
    assert isinstance(value, SeededUnitCampaign), f"Module not seeded: '{key}' missing (file order broken?)"
    return value


def _profile_id_from_url(page: Page) -> str:
    """Extract the profile id from a ``/scouts/{id}/campaigns`` URL."""
    match = re.search(r"/scouts/([^/]+)/campaigns", page.url)
    assert match, f"Expected /scouts/{{id}}/campaigns URL; got: {page.url}"
    return urllib.parse.unquote(match.group(1))


# ---------------------------------------------------------------------------
# Seeding (must run first — file order)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_seed_unit_campaign_world(owner_page: Page, ensure_owner_catalog: None, _module_state: dict) -> None:
    """Seed the catalog, unit, unit campaign, opening receipt, and ACTIVE event."""
    suffix = uuid4().hex[:8]
    catalog_name, _product = seed_catalog(owner_page, suffix)
    seeded = seed_unit_and_campaign(owner_page, suffix, catalog_name)
    record_seed_receipt(owner_page, seeded)
    event_id, _location = seed_active_event(owner_page, seeded)
    _module_state["seeded"] = seeded
    _module_state["event_id"] = event_id
    capture_evidence(owner_page, FLOW_CONTROLS, "seeded-world")


# ---------------------------------------------------------------------------
# Inventory row actions — visible, enabled, unobscured (desktop + mobile)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_inventory_actions_actionable_desktop(owner_page: Page, _module_state: dict[str, object]) -> None:
    """Every inventory position row exposes all three action buttons, unobscured."""
    seeded = _require(_module_state, "seeded")
    campaign_page = UnitCampaignPage(owner_page)
    campaign_page.goto(seeded.unit_id, seeded.unit_campaign_id)
    campaign_page.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)

    row = campaign_page.position_row(seeded.product_name)
    expect(row).to_be_visible(timeout=15_000)
    for action in INVENTORY_ACTIONS:
        expect_actionable(owner_page, row.get_by_role("button", name=action, exact=True), name=f"{action} (desktop)")
    capture_evidence(owner_page, FLOW_CONTROLS, "inventory-actions-desktop")


@pytest.mark.smoke
def test_proof_inventory_actions_actionable_mobile(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The same three buttons stay actionable on a phone viewport (390x844)."""
    seeded = _require(_module_state, "seeded")
    use_mobile_viewport(owner_page)
    campaign_page = UnitCampaignPage(owner_page)
    campaign_page.goto(seeded.unit_id, seeded.unit_campaign_id)
    campaign_page.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)

    row = campaign_page.position_row(seeded.product_name)
    expect(row).to_be_visible(timeout=15_000)
    for action in INVENTORY_ACTIONS:
        expect_actionable(owner_page, row.get_by_role("button", name=action, exact=True), name=f"{action} (mobile)")
    capture_evidence(owner_page, FLOW_CONTROLS, "inventory-actions-mobile")


# ---------------------------------------------------------------------------
# Add Slot on an ACTIVE event — the reported missing control
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_add_slot_actionable_on_active_event(owner_page: Page, _module_state: dict[str, object]) -> None:
    """*Add Slot* is visible and actionable while the event is ACTIVE.

    EXPECTED RED until the fix lane lifts the ``isScheduled`` gate: the event
    seeded here is provably ACTIVE (its header chip renders the raw status),
    and a user mid-event must still be able to add slots.
    """
    seeded = _require(_module_state, "seeded")
    ss = ShowAndSellPage(owner_page)
    ss.goto_event(seeded.unit_id, seeded.unit_campaign_id, str(_module_state["event_id"]))
    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)

    # The header chip carries the raw effective status — ACTIVE is a premise,
    # not an assumption this test is making.
    expect(owner_page.get_by_text("ACTIVE", exact=True).first).to_be_visible(timeout=15_000)
    add_slot = owner_page.get_by_role("button", name="Add Slot", exact=True)
    expect_actionable(owner_page, add_slot, name="Add Slot (ACTIVE event)")

    # The dialog it opens is itself usable: title renders and closes cleanly.
    add_slot.click()
    dialog = owner_page.get_by_role("dialog")
    expect(dialog).to_be_visible(timeout=10_000)
    expect(dialog).to_contain_text("Add Slot", timeout=10_000)
    expect_actionable(owner_page, dialog.get_by_label("Label"), name="Add Slot dialog: Label field")
    capture_evidence(owner_page, FLOW_SS_ADD_SLOT, "add-slot-active-event")


# ---------------------------------------------------------------------------
# Accept Invite — both invite kinds present and actionable (desktop + mobile)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_accept_invite_modes_actionable_desktop(owner_page: Page) -> None:
    """Both invite-mode toggles are actionable and the unit-mode form works."""
    base = BasePage(owner_page)
    base.navigate("/accept-invite")
    base.wait_for_loading()

    profile_toggle = owner_page.get_by_role("button", name="Scout Share Invite")
    unit_toggle = owner_page.get_by_role("button", name="Unit Admin Invite")
    expect_actionable(owner_page, profile_toggle, name="Scout Share Invite toggle")
    expect_actionable(owner_page, unit_toggle, name="Unit Admin Invite toggle")

    # Switching to unit mode swaps the form copy and keeps every control usable.
    unit_toggle.click()
    expect(owner_page.get_by_role("heading", name="Accept Unit Admin Invite").first).to_be_visible(timeout=10_000)
    code_input = owner_page.get_by_label("Invite Code")
    expect(code_input).to_be_visible(timeout=10_000)
    expect(code_input).to_be_editable()
    expect_actionable(owner_page, code_input, name="Unit invite code field")
    expect_actionable(
        owner_page,
        owner_page.get_by_role("main").get_by_role("button", name="Accept Invite", exact=True),
        name="Accept Invite (unit mode)",
    )
    capture_evidence(owner_page, FLOW_ACCEPT_INVITE, "accept-invite-unit-mode-desktop")


@pytest.mark.smoke
def test_proof_accept_invite_modes_actionable_mobile(owner_page: Page) -> None:
    """The same toggles and unit-mode form stay actionable on a phone viewport."""
    use_mobile_viewport(owner_page)
    base = BasePage(owner_page)
    base.navigate("/accept-invite")
    base.wait_for_loading()

    unit_toggle = owner_page.get_by_role("button", name="Unit Admin Invite")
    expect_actionable(owner_page, unit_toggle, name="Unit Admin Invite toggle (mobile)")
    unit_toggle.click()
    expect(owner_page.get_by_role("heading", name="Accept Unit Admin Invite").first).to_be_visible(timeout=10_000)
    expect_actionable(
        owner_page,
        owner_page.get_by_role("main").get_by_role("button", name="Accept Invite", exact=True),
        name="Accept Invite (unit mode, mobile)",
    )
    capture_evidence(owner_page, FLOW_ACCEPT_INVITE, "accept-invite-unit-mode-mobile")


# ---------------------------------------------------------------------------
# Share invite controls — Write/Generate on the manage page (desktop + mobile)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_share_invite_controls_actionable_desktop(owner_page: Page, ensure_owner_profile: str) -> None:
    """Read/Write permission controls and *Generate New Invite* all work."""
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(ensure_owner_profile)
    profile_id = _profile_id_from_url(owner_page)

    share = SharePage(owner_page)
    share.goto(profile_id)

    read_box = owner_page.get_by_role("checkbox", name=re.compile(r"Read \(view"))
    write_box = owner_page.get_by_role("checkbox", name=re.compile(r"Write \(edit"))
    expect_actionable(owner_page, read_box, name="Read permission checkbox")
    expect_actionable(owner_page, write_box, name="Write permission checkbox")
    expect(read_box).to_be_checked(timeout=10_000)

    # Enabling Write keeps the button enabled (the disabled state fires only
    # when ZERO permissions are selected).
    write_box.click()
    expect(write_box).to_be_checked(timeout=10_000)

    generate = owner_page.get_by_role("button", name="Generate New Invite")
    expect_actionable(owner_page, generate, name="Generate New Invite button")
    generate.click()
    alert = owner_page.get_by_role("alert").filter(has_text="New Invite Code:")
    expect(alert).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW_INVITE_UI, "share-invite-controls-desktop")


@pytest.mark.smoke
def test_proof_share_invite_controls_actionable_mobile(owner_page: Page, ensure_owner_profile: str) -> None:
    """The same invite controls are clickable on a phone viewport."""
    use_mobile_viewport(owner_page)
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(ensure_owner_profile)
    profile_id = _profile_id_from_url(owner_page)

    share = SharePage(owner_page)
    share.goto(profile_id)

    generate = owner_page.get_by_role("button", name="Generate New Invite")
    expect_actionable(owner_page, generate, name="Generate New Invite button (mobile)")
    generate.click()
    alert = owner_page.get_by_role("alert").filter(has_text="New Invite Code:")
    expect(alert).to_be_visible(timeout=15_000)
    capture_evidence(owner_page, FLOW_INVITE_UI, "share-invite-controls-mobile")


# ---------------------------------------------------------------------------
# Unit join QR — the reported missing scan surface
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_unit_join_qr_present(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The unit campaign's join code has a scannable QR representation.

    EXPECTED RED until the fix lane adds one: today the Campaigns tab renders
    the join code as copy-text plus a copy button only. The assertion accepts
    any ``img``/``canvas``/``svg`` carrying a qr/join marker (alt, aria-label,
    or data-testid) inside the unit detail's main content.
    """
    seeded = _require(_module_state, "seeded")
    units = UnitsPage(owner_page)
    units.goto_unit(seeded.unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)

    main = owner_page.get_by_role("main")
    expect(main.get_by_text(re.compile(rf"Join code:.*{re.escape(seeded.join_code)}")).first).to_be_visible(
        timeout=15_000
    )
    expect(main.locator(QR_MARKER_SELECTOR).first).to_be_visible(timeout=10_000)
    capture_evidence(owner_page, FLOW_JOIN_QR, "unit-join-qr")


# ---------------------------------------------------------------------------
# Join WITHOUT an existing seller campaign — the reported dead end
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.slow
def test_proof_join_unit_campaign_without_seller_campaign(owner_page: Page, _module_state: dict[str, object]) -> None:
    """A profile with zero campaigns can still join a unit campaign by code.

    EXPECTED RED until the fix lands: ``/join`` currently requires a selected
    seller campaign and dead-ends on *"This profile has no campaigns yet."*
    for a fresh profile. The full success path additionally depends on the
    join mutation accepting a missing seller campaign (cross-lane).
    """
    seeded = _require(_module_state, "seeded")
    fresh_name = f"Proof Joiner {uuid4().hex[:8]}"

    # Create a brand-new profile with no campaigns through the real dialog.
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard._create_scout_button().click()  # noqa: SLF001 — established conftest idiom
    dialog = owner_page.get_by_role("dialog")
    owner_page.get_by_label("Scout Name").fill(fresh_name)
    owner_page.get_by_role("button", name="Create Scout").click()
    expect(dialog).to_be_hidden(timeout=15_000)
    dashboard.wait_for_profiles_loaded()

    # Join through the seeded campaign's code (auto-lookup on mount).
    units = UnitsPage(owner_page)
    units.goto_join(seeded.join_code)
    expect(owner_page.get_by_text("Status: Active").first).to_be_visible(timeout=15_000)
    units.select_profile(fresh_name)

    # The product contract: with an active unit campaign looked up and the
    # profile selected, Join is actionable even though the profile owns no
    # campaigns yet.
    join_button = owner_page.get_by_role("button", name="Join Campaign", exact=True)
    expect_actionable(owner_page, join_button, name="Join Campaign (profile without campaigns)")
    join_button.click()
    alert = owner_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=15_000)
    assert "successfully joined" in alert.inner_text().lower(), (
        f"Join success message expected; got: {alert.inner_text()!r}"
    )

    # The membership renders on the unit's Campaigns tab.
    units.goto_unit(seeded.unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    assert units.wait_for_membership(fresh_name), (
        f"The joined membership '{fresh_name}' must render on the campaign row"
    )
    capture_evidence(owner_page, FLOW_JOIN_NO_CAMPAIGN, "join-without-campaign")
