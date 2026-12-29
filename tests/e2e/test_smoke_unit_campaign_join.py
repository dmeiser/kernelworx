"""Smoke tests for the unit-campaign join happy path (remediation lane 2).

Walkthrough coverage (the three user-reported gaps, end to end):

* ``/join`` dead end fixed — a Scout whose profile has no campaign on the
  unit campaign's catalog (including the reported zero-campaign case) sees an
  obvious *Create Campaign* path, creates the required seller campaign with
  the unit campaign's locked catalog, and completes the join. The backend
  invariants are untouched: the create runs the standard ``createCampaign``
  pipeline (owner/WRITE check) and the join carries the idempotency key the
  server replays.
* The unit admin's join-invite presentation shows a scannable QR encoding the
  canonical invite URL (``{origin}/join?code={joinCode}``), the visible join
  code, and working Copy Code / Copy Link actions. The QR *payload* itself is
  validated in the frontend suite (exact-string capture plus a real
  encode/decode round trip — tests/components/units/
  UnitCampaignJoinInviteDialog.test.tsx and tests/lib/
  unitCampaignJoinQrPayload.test.ts); the browser asserts the QR image, the
  canonical URL text, and the clipboard actions.
* ``/accept-invite?mode=unit-campaign&code=...`` accepts a Unit Campaign
  invite through the shared join workflow (the same component ``/join``
  renders) and completes a join.
* Membership persistence survives a hard page reload.

Persona mapping
---------------
The owner (Alex) plays unit admin and scout. Fresh run-scoped profiles give
deterministic zero-campaign actors for the create-then-join paths (fixed
personas may already own campaigns on unrelated catalogs). Each join test
uses its own fresh profile and, where it joins, its own unit campaign: the
join handler's CAMPAIGN_JOIN guard allows one active unit-campaign membership
per seller campaign, so a second join of the SAME seller campaign with a fresh
idempotency key fails with CONFLICT — only a replay of the SAME key returns
the original result. Tests must never reuse an already-joined profile+campaign
pair expecting success.

Units and campaigns have no delete operation, so entities created here are
run-scoped (unique suffixes) and are left to the suite's cleanup harness.
"""

import re
import urllib.parse
from uuid import uuid4

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.units_page import UnitsPage

# ---------------------------------------------------------------------------
# Module-scoped state fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def _join_state() -> dict[str, str]:
    """Mutable dict shared across all tests in this module.

    Keys populated at runtime:
    * ``"unit_id"``            — set by ``test_owner_creates_unit_and_campaign``
    * ``"unit_campaign_name"`` — the unit campaign's display name
    * ``"join_code"``          — the campaign's 8-character join code
    * ``"scout_profile"``      — the fresh zero-campaign profile name
    """
    return {}


def _unique_unit_number() -> int:
    """Return a run-scoped positive unit number (six hex digits of entropy)."""
    return int(uuid4().hex[:6], 16) % 900_000 + 100_000


def _require(state: dict[str, str], key: str) -> str:
    """Return ``state[key]``, skipping the test when an earlier test did not run."""
    value = state.get(key, "")
    if not value:
        pytest.skip(f"{key} not set — ensure the earlier test in this module ran first")
    return value


def _read_clipboard_until(page: Page, expected_suffix: str) -> str:
    """Return the clipboard text once it ends with *expected_suffix*.

    The copy actions are fire-and-forget ``navigator.clipboard.writeText``
    calls and the previous value lingers until the next write lands, so poll
    until the clipboard actually holds the freshly copied value.
    """
    value = ""
    for _ in range(15):
        value = str(page.evaluate("() => navigator.clipboard.readText()"))
        if value.endswith(expected_suffix):
            return value
        page.wait_for_timeout(100)
    return value


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_owner_creates_unit_and_campaign(
    owner_page: Page, ensure_owner_catalog: None, _join_state: dict[str, str]
) -> None:
    """The unit admin creates a unit and a unit campaign; the join code is exposed."""
    suffix = uuid4().hex[:8]
    display_name = f"Smoke Join Pack {suffix}"
    campaign_name = f"Smoke Join Campaign {suffix}"

    units = UnitsPage(owner_page)
    units.goto()
    assert units.create_unit("Pack", _unique_unit_number(), "Denver", "CO", display_name), (
        "A unique unit must create cleanly"
    )
    units.open_unit(display_name)
    match = re.search(r"/units/([^/]+)", owner_page.url)
    assert match, f"Expected a /units/{{unitId}} URL after View; got: {owner_page.url}"
    _join_state["unit_id"] = urllib.parse.unquote(match.group(1))

    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    units.create_unit_campaign(campaign_name, 2026)
    codes = units.get_join_codes()
    assert len(codes) == 1, "The unit must expose exactly one join code for its campaign"
    assert codes[0].strip(), "The join code must be non-empty"
    _join_state["unit_campaign_name"] = campaign_name
    _join_state["join_code"] = codes[0]


@pytest.mark.smoke
def test_join_invite_dialog_shows_qr_code_and_copy_actions(owner_page: Page, _join_state: dict[str, str]) -> None:
    """The Join Invite presentation carries a QR, the visible code, and copy actions.

    The QR image is the unit campaign's join QR (alt-identified); the dialog
    also shows the canonical ``/join?code=...`` URL that the QR encodes, and
    both copy actions write their exact values to the clipboard. The QR
    payload round trip itself is proven in the frontend suite (see module
    docstring) — the browser cannot decode a QR without extra dependencies.
    """
    unit_id = _require(_join_state, "unit_id")
    campaign_name = _require(_join_state, "unit_campaign_name")
    join_code = _require(_join_state, "join_code")

    units = UnitsPage(owner_page)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)

    dialog = units.open_join_invite_dialog(campaign_name)

    # The scannable QR renders as a generated PNG data URL.
    qr = units.join_invite_qr_image().first
    expect(qr).to_be_visible(timeout=15_000)
    qr_src = qr.get_attribute("src") or ""
    assert qr_src.startswith("data:image/png;base64,"), f"QR must render as a PNG data URL; got: {qr_src[:48]!r}"

    # The visible join code and the canonical invite URL the QR encodes.
    text = units.join_invite_dialog_text()
    assert join_code in text, f"The dialog must show the visible join code; got: {text!r}"
    assert f"/join?code={join_code}" in text, f"The dialog must show the canonical invite URL; got: {text!r}"

    # Copy Code / Copy Link write the exact values to the clipboard.
    owner_page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    units.copy_join_code()
    copied_code = _read_clipboard_until(owner_page, join_code)
    assert copied_code == join_code, f"Copy Code must copy the join code; got: {copied_code!r}"

    units.copy_join_link()
    copied_link = _read_clipboard_until(owner_page, f"/join?code={join_code}")
    assert copied_link.endswith(f"/join?code={join_code}"), (
        f"Copy Link must copy the canonical URL; got: {copied_link!r}"
    )

    dialog.get_by_role("button", name="Close", exact=True).click()
    expect(dialog).to_be_hidden(timeout=10_000)


@pytest.mark.smoke
def test_scout_without_campaign_creates_campaign_and_joins(
    owner_page: Page, ensure_owner_catalog: None, _join_state: dict[str, str]
) -> None:
    """The reported dead end: a zero-campaign profile can create and join.

    A fresh profile has no campaigns; the join page used to dead-end here
    ("This profile has no campaigns yet" + disabled Join). It now offers the
    *Create Campaign* path, defaults the new campaign to the unit campaign's
    name and year with the catalog locked, selects the created campaign
    automatically, and completes the join with its idempotency key.
    """
    join_code = _require(_join_state, "join_code")
    unit_campaign_name = _require(_join_state, "unit_campaign_name")
    suffix = uuid4().hex[:8]
    profile_name = f"Smoke Join Scout {suffix}"
    seller_campaign_name = f"Smoke Join Seller Campaign {suffix}"
    _join_state["scout_profile"] = profile_name

    # A fresh profile is the deterministic zero-campaign actor.
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.create_scout(profile_name)

    units = UnitsPage(owner_page)
    units.goto_join(join_code)
    expect(units.page.get_by_text("Status: Active").first).to_be_visible(timeout=15_000)
    units.select_profile(profile_name)

    # The dead-end state now shows the obvious create path, and Join stays disabled.
    expect(units.page.get_by_text("This profile has no campaigns yet").first).to_be_visible(timeout=15_000)
    assert units.create_join_campaign_prompt_visible(), "The no-campaigns state must offer the Create Campaign path"
    assert units.get_by_role_button("Join Campaign").is_disabled(), (
        "Join must stay disabled until a matching campaign exists"
    )

    dialog = units.open_create_join_campaign_dialog()
    assert units.create_join_campaign_default_name(dialog) == unit_campaign_name, (
        "The new campaign must default to the unit campaign's name"
    )
    assert units.locked_catalog_label_visible(dialog), "The catalog must be locked to the unit campaign's"

    # Rename (the field is editable) and submit; the dialog closes on creation.
    units.submit_create_join_campaign_dialog(dialog, campaign_name=seller_campaign_name)

    # The created campaign is selected automatically and unlocks the join.
    units.join_campaign()
    alert = owner_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=15_000)
    assert "successfully joined" in alert.inner_text().lower(), (
        f"Join success message expected; got: {alert.inner_text()!r}"
    )


@pytest.mark.smoke
def test_membership_persists_after_hard_reload(owner_page: Page, _join_state: dict[str, str]) -> None:
    """The joined membership survives a full page reload of the unit page."""
    unit_id = _require(_join_state, "unit_id")
    profile_name = _require(_join_state, "scout_profile")

    units = UnitsPage(owner_page)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    assert units.wait_for_membership(profile_name), "The joined membership must render after the join"

    # Hard reload: the membership must come back from the server, not client state.
    owner_page.reload()
    units.wait_for_loading()
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    assert units.wait_for_membership(profile_name), "The membership must persist across a hard reload"


@pytest.mark.smoke
def test_accept_unit_campaign_invite_from_accept_invite_page(owner_page: Page, ensure_owner_catalog: None) -> None:
    """The Accept Invite page accepts a Unit Campaign invite end to end.

    Self-contained: it creates its own unit campaign (a fresh unit with a
    unique suffix) and its own fresh Scout profile, then completes the
    create-then-join flow through ``/accept-invite?mode=unit-campaign&code=...``
    — the same shared workflow ``/join`` renders, including the
    create-campaign path for a profile with no campaigns.

    Why not reuse the profile from the /join test: the join handler's
    CAMPAIGN_JOIN guard conditions the membership write on
    ``attribute_not_exists(pk) OR activeUnitCampaignId = :empty``, so a second
    join of the SAME seller campaign with a fresh idempotency key fails with
    CONFLICT ("This seller campaign already has an active unit campaign
    membership"); only a replay of the SAME key returns the original result.
    A profile that has never joined is the honest actor for this page.
    """
    suffix = uuid4().hex[:8]
    unit_display = f"Smoke Join Pack B {suffix}"
    unit_campaign = f"Smoke Join Campaign B {suffix}"
    seller_campaign = f"Smoke Join Seller B {suffix}"
    profile_name = f"Smoke Join Scout B {suffix}"

    # Its own unit campaign, so this test never competes with another test's
    # membership binding on a shared campaign.
    units = UnitsPage(owner_page)
    units.goto()
    assert units.create_unit("Pack", _unique_unit_number(), "Denver", "CO", unit_display), (
        "A unique unit must create cleanly"
    )
    units.open_unit(unit_display)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    units.create_unit_campaign(unit_campaign, 2026)
    codes = units.get_join_codes()
    assert len(codes) == 1, "The new unit must expose exactly one join code"
    join_code = codes[0]

    # A fresh profile is the deterministic never-joined actor.
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.create_scout(profile_name)

    # The Accept Invite page in Unit Campaign mode pre-fills the code and
    # auto-looks it up on mount.
    units.goto_accept_unit_campaign_invite(join_code)
    expect(units.page.get_by_role("heading", name="Accept Unit Campaign Invite").first).to_be_visible(timeout=15_000)
    expect(units.page.get_by_label("Join Code").first).to_be_visible(timeout=10_000)
    expect(units.page.get_by_text("Status: Active").first).to_be_visible(timeout=15_000)
    # The invite-code form is replaced by the join workflow in this mode.
    expect(units.page.get_by_label("Invite Code")).to_have_count(0)

    units.select_profile(profile_name)
    # The fresh profile has no campaigns: the create path must be offered here too.
    expect(units.page.get_by_text("This profile has no campaigns yet").first).to_be_visible(timeout=15_000)
    assert units.create_join_campaign_prompt_visible(), (
        "The no-campaigns state must offer the Create Campaign path in accept-invite mode"
    )
    dialog = units.open_create_join_campaign_dialog()
    assert units.create_join_campaign_default_name(dialog) == unit_campaign, (
        "The new campaign must default to the unit campaign's name"
    )
    units.submit_create_join_campaign_dialog(dialog, campaign_name=seller_campaign)

    # The created campaign is selected automatically and the join completes.
    units.join_campaign()
    alert = owner_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=15_000)
    assert "successfully joined" in alert.inner_text().lower(), (
        f"Join success message expected; got: {alert.inner_text()!r}"
    )
