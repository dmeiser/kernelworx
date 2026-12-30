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
``docs/FRONTEND_HAPPY_PATH_PROOF.md``): every test here is a REGRESSION
GUARD.  The remediation lanes have landed on
the integrated stack (80a03669 for the §4.3 slot gating and the
inventory-action overlap fix, 9671278f for the join-QR dialog and the
Accept Invite unit-campaign mode, 592803ad for
the share controls), so green proves the fixes hold and a red run is
regression evidence — the executable proof that a reported defect came back,
not a pending fix.

The accept-invite tests cover all three invite modes (the integrated parent
added the *Unit Campaign Invite* mode); the share-invite tests prove the
Write/Generate Invite controls the screenshots reported as broken.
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
    """Every inventory position row exposes all three action buttons, unobscured.

    The compact DEFAULT view is the surface proven here: six metric columns
    plus the Actions cell, whose three ledger writes are ``Tooltip``-wrapped
    ``IconButton``s named by ``aria-label`` — the same lookups work in the
    expanded twelve-metric view, which the compact proof does not need.

    The hard-refresh tab-persistence check rides along on the same navigation:
    the detail page keeps the active section in a clean path segment (``/show-
    sells`` — zero query strings), so a reload must reopen it rather than
    snapping back to the Stock default. The We Owe tab-hidden check (Option C)
    rides along too: the seeded campaign carries no We Owe-enabled event and no
    We Owe obligations, so the We Owe tab must not render at all.
    """
    seeded = _require(_module_state, "seeded")
    campaign_page = UnitCampaignPage(owner_page)
    campaign_page.goto(seeded.unit_id, seeded.unit_campaign_id)
    campaign_page.switch_to_tab(UnitCampaignPage.TAB_STOCK)

    row = campaign_page.position_row(seeded.product_name)
    expect(row).to_be_visible(timeout=15_000)
    for action in INVENTORY_ACTIONS:
        expect_actionable(owner_page, row.get_by_role("button", name=action, exact=True), name=f"{action} (desktop)")
    capture_evidence(owner_page, FLOW_CONTROLS, "inventory-actions-desktop")

    campaign_page.switch_to_tab(UnitCampaignPage.TAB_SHOW_SELLS)
    assert campaign_page.current_tab_param() == "show-sells", (
        f"Show & Sells must persist as the /show-sells path segment; the URL carried {campaign_page.current_tab_param()!r}"
    )
    assert UnitCampaignPage.TAB_QUERY[UnitCampaignPage.TAB_SHOW_SELLS] == "show-sells", (
        "TAB_QUERY has drifted from the page's tab-segment contract"
    )
    owner_page.reload()
    campaign_page.wait_for_loading()
    # The clean-URL contract: a reload preserves the slash path with ZERO query
    # strings and never leaks the composite ``UC#`` id (or its ``UC%23``
    # encoding) into the URL — the bare campaign UUID is the last segment.
    reloaded_url = owner_page.url
    assert "?" not in reloaded_url, f"Reload must keep the clean slash URL (zero query strings); got: {reloaded_url}"
    assert "UC%23" not in reloaded_url and "UC#" not in reloaded_url, (
        f"Reload must not leak the composite unit-campaign id; got: {reloaded_url}"
    )
    show_sells_tab = owner_page.get_by_role("tab", name=UnitCampaignPage.TAB_SHOW_SELLS, exact=True)
    expect(show_sells_tab).to_have_attribute("aria-selected", "true", timeout=15_000)
    # Option C: the We Owe tab is hidden by default — the seeded campaign has
    # no We Owe-enabled event and no We Owe obligations, so no We Owe tab
    # renders at all in the deployed browser.
    expect(owner_page.get_by_role("tab", name=UnitCampaignPage.TAB_WE_OWE, exact=True)).to_have_count(0)
    capture_evidence(owner_page, FLOW_CONTROLS, "tab-persistence-after-reload")


@pytest.mark.smoke
def test_proof_inventory_actions_actionable_mobile(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The same three icon buttons stay actionable on a phone viewport (390x844)."""
    seeded = _require(_module_state, "seeded")
    use_mobile_viewport(owner_page)
    campaign_page = UnitCampaignPage(owner_page)
    campaign_page.goto(seeded.unit_id, seeded.unit_campaign_id)
    campaign_page.switch_to_tab(UnitCampaignPage.TAB_STOCK)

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

    Regression guard for the reported missing control: ``isScheduled`` used to
    gate *Add Slot* to ``SCHEDULED`` events only; the §4.3 fix (80a03669,
    backend ``require_not_locked`` + UI) lifted the gate. The event seeded here
    is provably ACTIVE (its header chip renders the raw status), and a user
    mid-event must still be able to add slots.
    """
    seeded = _require(_module_state, "seeded")
    ss = ShowAndSellPage(owner_page)
    ss.goto_event(seeded.unit_id, seeded.unit_campaign_id, str(_module_state["event_id"]))
    ss.switch_to_tab(ShowAndSellPage.TAB_SLOTS)

    # The header chip carries the friendly effective-status label — Active is
    # a premise, not an assumption this test is making.
    expect(owner_page.get_by_text("Active", exact=True).first).to_be_visible(timeout=15_000)
    add_slot = owner_page.get_by_role("button", name="Add Slot", exact=True)
    expect_actionable(owner_page, add_slot, name="Add Slot (ACTIVE event)")

    # The dialog it opens is itself usable: title renders, the single-day
    # model's time-only fields are present and actionable, and there is no
    # Label field anymore (slot identity is the start–end window text).
    add_slot.click()
    dialog = owner_page.get_by_role("dialog")
    expect(dialog).to_be_visible(timeout=10_000)
    expect(dialog).to_contain_text("Add Slot", timeout=10_000)
    expect(dialog.get_by_label("Label")).to_have_count(0)
    expect_actionable(owner_page, dialog.get_by_label("Start"), name="Add Slot dialog: Start field")
    expect_actionable(owner_page, dialog.get_by_label("End"), name="Add Slot dialog: End field")
    expect_actionable(owner_page, dialog.get_by_label("Capacity"), name="Add Slot dialog: Capacity field")
    capture_evidence(owner_page, FLOW_SS_ADD_SLOT, "add-slot-active-event")


# ---------------------------------------------------------------------------
# Accept Invite — both invite kinds present and actionable (desktop + mobile)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_accept_invite_modes_actionable_desktop(owner_page: Page) -> None:
    """All three invite-mode toggles are actionable; unit and unit-campaign forms render."""
    base = BasePage(owner_page)
    base.navigate("/accept-invite")
    base.wait_for_loading()

    profile_toggle = owner_page.get_by_role("button", name="Scout Share Invite")
    unit_toggle = owner_page.get_by_role("button", name="Unit Admin Invite")
    campaign_toggle = owner_page.get_by_role("button", name="Unit Campaign Invite")
    expect_actionable(owner_page, profile_toggle, name="Scout Share Invite toggle")
    expect_actionable(owner_page, unit_toggle, name="Unit Admin Invite toggle")
    expect_actionable(owner_page, campaign_toggle, name="Unit Campaign Invite toggle")

    # Switching to unit mode swaps the form copy and keeps every control usable.
    unit_toggle.click()
    expect(owner_page.get_by_role("heading", name="Accept Unit Admin Invite").first).to_be_visible(timeout=10_000)
    code_input = owner_page.get_by_label("Invite Code")
    expect(code_input).to_be_visible(timeout=10_000)
    expect(code_input).to_be_editable()
    expect_actionable(owner_page, code_input, name="Unit invite code field")
    # The submit button is disabled until a code exists (the tested
    # isSubmitDisabled contract — an empty-code submit must never be one
    # click away). The proof is the transition: pin the disabled state, type
    # a code, then require the button actionable.
    unit_submit = owner_page.get_by_role("main").get_by_role("button", name="Accept Invite", exact=True)
    expect(unit_submit).to_be_disabled(timeout=5_000)
    code_input.fill("ABCDEFGH23456789")
    expect_actionable(owner_page, unit_submit, name="Accept Invite (unit mode)")
    capture_evidence(owner_page, FLOW_ACCEPT_INVITE, "accept-invite-unit-mode-desktop")

    # The third mode (the reported missing option) renders the shared join
    # workflow: join-code field + Look Up, both actionable. Toggling modes
    # carries the already-typed code into `/accept-invite/unit-campaign/:code`
    # so users do not lose their input when picking the right tab; clearing the
    # carried code then proves Look Up follows the same contract — disabled
    # until a code exists, then actionable.
    campaign_toggle.click()
    expect(owner_page.get_by_role("heading", name="Accept Unit Campaign Invite").first).to_be_visible(timeout=10_000)
    join_code_input = owner_page.get_by_label("Join Code").first
    expect_actionable(owner_page, join_code_input, name="Join Code field (unit-campaign mode)")
    expect(join_code_input).to_have_value("ABCDEFGH23456789", timeout=5_000)
    join_code_input.fill("")
    look_up = owner_page.get_by_role("main").get_by_role("button", name="Look Up", exact=True).first
    expect(look_up).to_be_disabled(timeout=5_000)
    join_code_input.fill("ABCDEFGH")
    expect_actionable(owner_page, look_up, name="Look Up (unit-campaign mode)")
    capture_evidence(owner_page, FLOW_ACCEPT_INVITE, "accept-invite-unit-campaign-mode-desktop")


@pytest.mark.smoke
def test_proof_accept_invite_modes_actionable_mobile(owner_page: Page) -> None:
    """The same toggles and mode forms stay actionable on a phone viewport."""
    use_mobile_viewport(owner_page)
    base = BasePage(owner_page)
    base.navigate("/accept-invite")
    base.wait_for_loading()

    unit_toggle = owner_page.get_by_role("button", name="Unit Admin Invite")
    campaign_toggle = owner_page.get_by_role("button", name="Unit Campaign Invite")
    expect_actionable(owner_page, unit_toggle, name="Unit Admin Invite toggle (mobile)")
    expect_actionable(owner_page, campaign_toggle, name="Unit Campaign Invite toggle (mobile)")
    unit_toggle.click()
    expect(owner_page.get_by_role("heading", name="Accept Unit Admin Invite").first).to_be_visible(timeout=10_000)
    # Same disabled→typed→actionable transition as the desktop proof: the
    # submit button must be disabled for an empty code and actionable once a
    # code exists.
    unit_submit = owner_page.get_by_role("main").get_by_role("button", name="Accept Invite", exact=True)
    expect(unit_submit).to_be_disabled(timeout=5_000)
    owner_page.get_by_label("Invite Code").fill("ABCDEFGH23456789")
    expect_actionable(owner_page, unit_submit, name="Accept Invite (unit mode, mobile)")
    capture_evidence(owner_page, FLOW_ACCEPT_INVITE, "accept-invite-unit-mode-mobile")

    campaign_toggle.click()
    expect(owner_page.get_by_role("heading", name="Accept Unit Campaign Invite").first).to_be_visible(timeout=10_000)
    expect_actionable(owner_page, owner_page.get_by_label("Join Code").first, name="Join Code field (mobile)")
    capture_evidence(owner_page, FLOW_ACCEPT_INVITE, "accept-invite-unit-campaign-mode-mobile")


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
# Unit join QR — the reported missing scan surface (Join Invite dialog, 9671278f)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_proof_unit_join_qr_present(owner_page: Page, _module_state: dict[str, object]) -> None:
    """The unit campaign's join code has a scannable QR representation.

    Regression guard for the reported missing QR: the Campaigns tab used to
    render the join code as copy-text plus a copy button only. The fix
    (9671278f) presents the QR behind the campaign row's *Join Invite*
    action, so the test proves that control actionable, then that the dialog
    carries an alt-identified PNG-data-URL QR next to the visible join code
    and the canonical ``/join/<code>`` URL the QR encodes. (QR payload round
    trip: proven in the frontend suite — a browser cannot decode a QR without
    extra dependencies.)
    """
    seeded = _require(_module_state, "seeded")
    units = UnitsPage(owner_page)
    units.goto_unit(seeded.unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)

    main = owner_page.get_by_role("main")
    expect(main.get_by_text(re.compile(rf"Join code:.*{re.escape(seeded.join_code)}")).first).to_be_visible(
        timeout=15_000
    )
    invite_button = main.get_by_role("button", name="Join Invite", exact=True).first
    expect_actionable(owner_page, invite_button, name="Join Invite action on the campaign row")
    capture_evidence(owner_page, FLOW_JOIN_QR, "campaign-row-join-invite-action")

    # Scope pin: the Join Invite action must live INSIDE the campaign row the
    # page object scopes to (the join-code line sits in a second stacked div
    # under the row root, not in the header div), because
    # open_join_invite_dialog clicks it through that row locator. A narrowed
    # scope fails here with a count error instead of an opaque click timeout.
    row_button = units.campaign_row(seeded.unit_campaign_name).get_by_role("button", name="Join Invite", exact=True)
    expect(row_button).to_have_count(1)

    dialog = units.open_join_invite_dialog(seeded.unit_campaign_name)
    qr = units.join_invite_qr_image().first
    expect(qr).to_be_visible(timeout=15_000)
    qr_src = qr.get_attribute("src") or ""
    assert qr_src.startswith("data:image/png;base64,"), (
        f"The join QR must render as a generated PNG data URL; got: {qr_src[:48]!r}"
    )
    dialog_text = units.join_invite_dialog_text()
    assert seeded.join_code in dialog_text, f"The dialog must show the visible join code; got: {dialog_text!r}"
    assert f"/join/{seeded.join_code}" in dialog_text, (
        f"The dialog must show the canonical invite URL; got: {dialog_text!r}"
    )
    capture_evidence(owner_page, FLOW_JOIN_QR, "join-invite-dialog-qr")

    dialog.get_by_role("button", name="Close", exact=True).click()
    expect(dialog).to_be_hidden(timeout=10_000)


# ---------------------------------------------------------------------------
# Join WITHOUT an existing seller campaign — one-click provision-or-select
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.slow
def test_proof_join_unit_campaign_without_seller_campaign(owner_page: Page, _module_state: dict[str, object]) -> None:
    """A profile with zero campaigns joins with ONE click (no campaign setup).

    Regression guard for the reported dead end: ``/join`` used to dead-end on
    *"This profile has no campaigns yet."* with Join disabled, then offered a
    create-campaign detour. The product correction (one-click join) removes
    the seller-campaign decision from the client entirely: the profile pick is
    the only selection, *Join Campaign* is the single action, and the server
    provisions or selects the seller campaign inside the join transaction
    (deterministic + idempotent, membership-write invariants untouched). The
    user's scenario — no pre-existing campaign — is still the actor here.
    """
    seeded = _require(_module_state, "seeded")
    fresh_name = f"Proof Joiner {uuid4().hex[:8]}"

    # A brand-new profile is the deterministic zero-campaign actor.
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.create_scout(fresh_name)

    # Join through the seeded campaign's code (auto-lookup on mount).
    units = UnitsPage(owner_page)
    units.goto_join(seeded.join_code)
    units.wait_for_join_workflow_active()
    units.select_profile(fresh_name)

    # The one-click contract: no campaign picker, no create-campaign prompt,
    # no campaign-management vocabulary — Join is the single action.
    expect(owner_page.get_by_label("Campaign")).to_have_count(0)
    expect(owner_page.get_by_role("button", name="Create Campaign")).to_have_count(0)
    expect(owner_page.get_by_text("no campaigns yet")).to_have_count(0)
    capture_evidence(owner_page, FLOW_JOIN_NO_CAMPAIGN, "one-click-join-state")

    join_button = units.get_by_role_button("Join Campaign")
    expect_actionable(owner_page, join_button, name="Join Campaign (one-click, zero-campaign profile)")
    capture_evidence(owner_page, FLOW_JOIN_NO_CAMPAIGN, "join-actionable")
    join_button.click()
    alert = owner_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=15_000)
    assert "successfully joined" in alert.inner_text().lower(), (
        f"Join success message expected; got: {alert.inner_text()!r}"
    )
    assert seeded.unit_campaign_name in alert.inner_text(), (
        f"Success alert must name the unit campaign; got: {alert.inner_text()!r}"
    )
    capture_evidence(owner_page, FLOW_JOIN_NO_CAMPAIGN, "join-success-one-click")

    # The membership renders on the unit's Campaigns tab.
    units.goto_unit(seeded.unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    assert units.wait_for_membership(fresh_name), (
        f"The joined membership '{fresh_name}' must render on the campaign row"
    )
