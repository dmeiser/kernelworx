"""Smoke tests for scout-unit onboarding (Show & Sell SS-SM-01 / SS-SM-02).

Walkthrough coverage (docs/specs/show_sell/SHOW_AND_SELL_SMOKE_TEST_PLAN.md):

* SS-SM-01 — standalone Units and equal Unit Admins: unit creation with the
  required metadata, the display-name edit, the 16-character single-use admin
  invite, cross-role redemption and denial, revoked-invite refusal,
  cross-tenant access denial, the sole-admin revocation guard, the
  duplicate-geography warning, and same-number/different-city creation.
* SS-SM-02 — Unit Campaign and scout roster: the campaign join code, the unit
  card's campaign actions (View Latest Campaign / View All Campaigns), and a
  membership join/removal round trip (the plan's five-profile roster is
  adapted to the fixed e2e personas; see the join test docstring).

Persona mapping
---------------
The plan's actors map onto the fixed e2e role fixtures: Alex -> ``owner_page``,
Casey -> ``contributor_page``, Morgan -> ``readonly_page``.  ``owner_page``
and ``contributor_page`` wrap the same Playwright page, so **do not request
both in the same test**; each test uses one role at a time and cross-role
state travels through ``_module_state`` (file order is required — see
tests/e2e/pytest.ini).

Units have no delete operation, so units, invites, and campaigns created here
are run-scoped (unique suffixes) and are left to the suite's cleanup harness.
"""

import re
import time
from uuid import uuid4

import pytest
from playwright.sync_api import Browser, Page, expect

from tests.e2e.pages.units_page import UnitsPage
from tests.e2e.utils.auth import login_as_readonly

# ---------------------------------------------------------------------------
# Module-scoped state fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def _module_state() -> dict[str, str]:
    """Mutable dict shared across all tests in this module.

    Keys populated at runtime:
    * ``"unit_display_name"`` — set by ``test_create_unit``
    * ``"unit_id"``           — set by ``test_create_unit``
    * ``"unit_type"`` / ``"unit_number"`` / ``"city"`` / ``"state"``
      — set by ``test_create_unit``, reused by the geography tests
    * ``"invite_code"``       — set by ``test_create_unit_invite``
    * ``"join_code"``         — set by ``test_create_unit_campaign_and_join_code``
    """
    return {}


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _unique_unit_number() -> int:
    """Return a run-scoped positive unit number (six hex digits of entropy)."""
    return int(uuid4().hex[:6], 16) % 900_000 + 100_000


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


# ---------------------------------------------------------------------------
# Tests — SS-SM-01 (standalone units, invites, geography, isolation)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_units_page_loads(owner_page: Page) -> None:
    """The /units page renders with its create and redeem header actions."""
    units = UnitsPage(owner_page)
    units.goto()
    # "Create Unit" also renders in the empty-state prompt, so the locator can
    # match the header button and the empty-state button.
    expect(units.get_by_role_button("Create Unit").first).to_be_visible(timeout=15_000)
    expect(units.get_by_role_button("Redeem Unit Invite")).to_be_visible(timeout=15_000)


@pytest.mark.smoke
def test_create_unit(owner_page: Page, _module_state: dict[str, str]) -> None:
    """Alex creates a Pack unit; the row shows identity, location, and one admin.

    SS-SM-01 step 1: a stable unit id is issued and Alex is the initial (and
    sole) Unit Admin.
    """
    suffix = uuid4().hex[:8]
    display_name = f"Smoke Pack {suffix}"
    unit_number = _unique_unit_number()
    units = UnitsPage(owner_page)
    units.goto()
    assert units.create_unit("Pack", unit_number, "Denver", "CO", display_name), (
        "A unique unit must create cleanly (no duplicate-metadata warning)"
    )
    assert units.has_unit(display_name), f"Unit '{display_name}' must appear in the list"
    identity = f"Pack {unit_number} · Denver, CO"
    assert units.count_unit_rows(identity) == 1, "The unit's identity line must render exactly once"
    row = units.unit_row(display_name)
    expect(row.get_by_text("1 admin", exact=True).first).to_be_visible(timeout=10_000)
    units.open_unit(display_name)
    match = re.search(r"/units/([^/]+)", owner_page.url)
    assert match, f"Expected a /units/{{unitId}} URL after Unit Settings; got: {owner_page.url}"
    _module_state["unit_display_name"] = display_name
    _module_state["unit_id"] = match.group(1)
    _module_state["unit_type"] = "Pack"
    _module_state["unit_number"] = str(unit_number)
    _module_state["city"] = "Denver"
    _module_state["state"] = "CO"


@pytest.mark.smoke
def test_edit_unit_display_name(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-01 step 2: editing the display name leaves identity and grants intact.

    The unit id, the sole-admin grant, and the geography all survive the edit.
    """
    unit_id = _require(_module_state, "unit_id")
    old_name = _require(_module_state, "unit_display_name")
    new_name = f"Smoke Pack Edited {uuid4().hex[:8]}"
    units = UnitsPage(owner_page)
    units.goto_unit(unit_id)
    units.save_settings(display_name=new_name)
    # Identity and the sole-admin grant survive the edit.
    units.switch_to_tab(UnitsPage.TAB_ACCESS)
    assert units.has_sole_admin_note(), "The owner remains the sole unit admin after the edit"
    identity = (
        f"{_module_state['unit_type']} {_module_state['unit_number']}"
        f" · {_module_state['city']}, {_module_state['state']}"
    )
    expect(units.page.get_by_text(identity).first).to_be_visible(timeout=10_000)
    # The list reflects the new display name.
    units.goto()
    assert units.has_unit(new_name), f"Renamed unit '{new_name}' must appear in the list"
    assert not units.has_unit(old_name), f"Old display name '{old_name}' must not linger"
    _module_state["unit_display_name"] = new_name


@pytest.mark.smoke
def test_create_unit_invite(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-01 step 3: the admin invite is a 16-character code with an expiry.

    There is no READ/WRITE selection on a unit invite — it always grants the
    full Unit Admin role.
    """
    unit_id = _require(_module_state, "unit_id")
    units = UnitsPage(owner_page)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_ACCESS)
    code = units.create_invite(14)
    assert len(code) == 16, f"Unit invite codes are 16 characters; got {len(code)}: {code!r}"
    assert "expires" in units.invite_row(code).inner_text(), "The invite row must render its expiry caption"
    _module_state["invite_code"] = code


@pytest.mark.smoke
def test_contributor_redeems_unit_invite(contributor_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-01 step 4: Casey redeems the code and becomes a full Unit Admin.

    The code is consumed by this redemption, and the caller lands on the unit's
    page; the unit's admin count advances by exactly one.
    """
    code = _require(_module_state, "invite_code")
    display_name = _require(_module_state, "unit_display_name")
    units = UnitsPage(contributor_page)
    units.redeem_unit_invite(code)
    alert = contributor_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=15_000)
    text = alert.inner_text().lower()
    assert "successfully accepted" in text, f"Redemption success message expected; got: {alert.inner_text()!r}"
    assert "unit admin" in text, "The success message must confirm the Unit Admin grant"
    # The page redirects to the unit after the success message.
    contributor_page.wait_for_url("**/units/**", timeout=15_000)
    # The unit now appears in Casey's list, with the admin count bumped.
    # myUnits reads the eventually consistent accountId-unitId-index GSI, so
    # reload /units briefly if the new grant has not projected yet.
    deadline = time.monotonic() + 15.0
    while True:
        units.goto()
        if units.has_unit(display_name) or time.monotonic() >= deadline:
            break
        contributor_page.wait_for_timeout(500)
    assert units.has_unit(display_name), "The redeemed unit must appear in the contributor's list"
    row = units.unit_row(display_name)
    expect(row.get_by_text("2 admins", exact=True).first).to_be_visible(timeout=10_000)


@pytest.mark.smoke
def test_readonly_cannot_redeem_consumed_invite(readonly_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-01 step 5: the code is single-use; Morgan receives no grant.

    Morgan's redemption attempt fails because Casey already consumed the code.
    """
    code = _require(_module_state, "invite_code")
    display_name = _require(_module_state, "unit_display_name")
    units = UnitsPage(readonly_page)
    units.redeem_unit_invite(code)
    assert units.has_error_alert(), "A consumed invite must surface an error alert"
    assert not units.has_success_alert("successfully accepted"), "A consumed invite must not report success"
    units.goto()
    assert not units.has_unit(display_name), "A failed redemption must not grant access"


@pytest.mark.smoke
def test_revoked_invite_cannot_be_redeemed(owner_page: Page, browser: Browser, _module_state: dict[str, str]) -> None:
    """SS-SM-01 step 6: an unused invite the admin revokes cannot be redeemed.

    Alex creates a fresh invite and revokes it while unused; Morgan (in an
    isolated browser context, since one role per test) is refused redemption.
    """
    unit_id = _require(_module_state, "unit_id")
    units = UnitsPage(owner_page)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_ACCESS)
    fresh = units.create_invite(14)
    units.revoke_invite(fresh)
    context = browser.new_context(ignore_https_errors=True)
    readonly_pg = context.new_page()
    try:
        login_as_readonly(readonly_pg)
        readonly_units = UnitsPage(readonly_pg)
        readonly_units.redeem_unit_invite(fresh)
        assert readonly_units.has_error_alert(), "A revoked invite must not redeem"
    finally:
        context.close()


@pytest.mark.smoke
def test_cross_tenant_unit_access_denied(readonly_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-01 step 7: a non-member gets no data and no existence leak.

    Direct navigation to a foreign unit renders the not-found state (which does
    not distinguish "no such unit" from "no access"), and the unit never
    appears in the caller's list.
    """
    unit_id = _require(_module_state, "unit_id")
    display_name = _require(_module_state, "unit_display_name")
    units = UnitsPage(readonly_page)
    units.goto_unit(unit_id)
    assert units.has_unit_not_found(), "Direct access to a foreign unit must render the not-found state"
    units.goto()
    assert not units.has_unit(display_name), "A foreign unit must not appear in the caller's list"


@pytest.mark.smoke
def test_sole_admin_cannot_revoke_own_grant(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-01 step 10: a unit must retain at least one grant.

    A freshly created unit has exactly one admin; its only Revoke action is
    disabled and the sole-admin guidance explains why.
    """
    display_name = f"Smoke Troop {uuid4().hex[:8]}"
    units = UnitsPage(owner_page)
    units.goto()
    assert units.create_unit("Troop", _unique_unit_number(), "Boulder", "CO", display_name), (
        "A unique Troop unit must create cleanly"
    )
    units.open_unit(display_name)
    units.switch_to_tab(UnitsPage.TAB_ACCESS)
    assert units.has_sole_admin_note(), "The sole-admin guidance must render"
    buttons = units.revoke_buttons()
    assert buttons.count() == 1, "With no invites, the only Revoke action is the grant's"
    assert buttons.first.is_disabled(), "The sole admin's grant must not be revocable"


@pytest.mark.smoke
def test_duplicate_unit_metadata_warns(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-01 step 11: duplicate geography warns but does not merge.

    Re-creating the first unit's exact type/number/city/state keeps the dialog
    open with a warning; the second unit still exists with a different id, so
    both rows remain after a list reload.
    """
    unit_type = _require(_module_state, "unit_type")
    unit_number = _require(_module_state, "unit_number")
    city = _require(_module_state, "city")
    state = _require(_module_state, "state")
    display_name = f"Smoke Duplicate {uuid4().hex[:8]}"
    units = UnitsPage(owner_page)
    units.goto()
    assert not units.create_unit(unit_type, int(unit_number), city, state, display_name), (
        "Duplicate type/number/city/state must keep the dialog open with a warning"
    )
    assert units.has_duplicate_warning(), "The duplicate-metadata warning must be visible"
    dialog = units.page.get_by_role("dialog")
    dialog.get_by_role("button", name="Close", exact=True).click()
    expect(dialog).to_be_hidden(timeout=5_000)
    # The closed dialog does not refetch the list; reload to observe both rows.
    units.goto()
    identity = f"{unit_type} {unit_number} · {city}, {state}"
    assert units.count_unit_rows(identity) == 2, "No automatic merge: the duplicate and the original must both remain"


@pytest.mark.smoke
def test_same_number_different_city_creates_cleanly(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-01 step 12: geography distinguishes same-number units.

    The same unit number in a different city creates without a duplicate
    warning — the warning is scoped to the full geography identity.
    """
    unit_type = _require(_module_state, "unit_type")
    unit_number = _require(_module_state, "unit_number")
    display_name = f"Smoke Same Number {uuid4().hex[:8]}"
    units = UnitsPage(owner_page)
    units.goto()
    assert units.create_unit(unit_type, int(unit_number), "Boulder", "CO", display_name), (
        "The same number in a different city must create without a duplicate warning"
    )
    identity = f"{unit_type} {unit_number} · Boulder, CO"
    assert units.count_unit_rows(identity) == 1, "The new geography's row must render exactly once"


# ---------------------------------------------------------------------------
# Tests — SS-SM-02 (unit campaign and scout roster)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_create_unit_campaign_and_join_code(
    owner_page: Page, ensure_owner_catalog: None, _module_state: dict[str, str]
) -> None:
    """SS-SM-02 steps 1-2: the unit campaign exposes a shareable join code.

    The campaign references the unit's id and renders an Active chip with an
    empty roster; the join code is a campaign credential, not a profile share.
    The unit card's campaign actions are exercised on the same unit and
    campaign: with a campaign on the unit the card features it, so *View
    Latest Campaign* lands on that campaign's detail page and *View All
    Campaigns* lands on the unit's Campaigns tab.
    """
    unit_id = _require(_module_state, "unit_id")
    display_name = _require(_module_state, "unit_display_name")
    campaign_name = f"Smoke Fall Campaign {uuid4().hex[:8]}"
    units = UnitsPage(owner_page)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    units.create_unit_campaign(campaign_name, 2026)
    assert units.has_campaign(campaign_name), f"Campaign '{campaign_name}' must render on the Campaigns tab"
    codes = units.get_join_codes()
    assert len(codes) == 1, "The unit must expose exactly one join code for its campaign"
    code = codes[0]
    assert code.strip(), "The join code must be non-empty"
    row = units.campaign_row(campaign_name)
    expect(row.get_by_text("Active", exact=True).first).to_be_visible(timeout=10_000)
    assert "0 sellers" in row.inner_text(), "A fresh campaign's roster must read 0 sellers"
    _module_state["join_code"] = code

    # The card's campaign actions, exercised on the unit and campaign this
    # test just created (no extra resources, so cleanup is unchanged).
    units.goto()
    units.open_latest_campaign(display_name)
    match = re.search(r"/units/([^/]+)/campaigns/([^/]+)", owner_page.url)
    assert match, f"View Latest Campaign must land on the campaign's detail page; got: {owner_page.url}"
    assert match.group(1) == unit_id, f"The campaign URL must name the unit; got: {owner_page.url}"
    expect(owner_page.get_by_text(campaign_name).first).to_be_visible(timeout=10_000)

    units.goto()
    units.open_all_campaigns(display_name)
    assert "/campaigns/" not in owner_page.url, (
        f"View All Campaigns must land on the Campaigns tab, not a campaign; got: {owner_page.url}"
    )
    assert units.has_campaign(campaign_name), "The Campaigns tab must render the unit's campaign"


@pytest.mark.smoke
@pytest.mark.slow
def test_join_unit_campaign_membership_and_removal(
    owner_page: Page, ensure_owner_profile: str, _module_state: dict[str, str]
) -> None:
    """SS-SM-02 steps 4 and 8 (adapted): join via the code, then remove the membership.

    The plan's roster flow has Morgan join five scout campaigns through the
    join code; the e2e environment fixes three personas, so this exercises the
    same contract with the owner joining with their own profile through the
    join code, then removing the membership from the unit's Campaigns tab.
    Removal blocks new signups only — it is not a historical cascade.
    """
    unit_id = _require(_module_state, "unit_id")
    join_code = _require(_module_state, "join_code")
    seller_name = ensure_owner_profile

    # Join through the join code (the page auto-looks-up the prefilled code).
    # No seller-campaign setup is needed beforehand — the server provisions
    # or selects the profile's joinable campaign inside the join (locked to
    # the unit campaign's catalog), so the one-click flow has nothing to pick.
    units = UnitsPage(owner_page)
    units.goto_join(join_code)
    expect(units.page.get_by_text("Status: Active").first).to_be_visible(timeout=15_000)
    units.select_profile(seller_name)
    units.join_campaign()
    alert = owner_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=15_000)
    assert "successfully joined" in alert.inner_text().lower(), (
        f"Join success message expected; got: {alert.inner_text()!r}"
    )

    # The membership now renders on the unit's Campaigns tab.
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    assert units.wait_for_membership(seller_name), "The joined membership must render on the campaign row"

    # The unit admin removes the membership.
    units.remove_membership(seller_name)
    assert units.wait_for_membership_removed(seller_name), "The membership must no longer be removable after removal"
