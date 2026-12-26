"""Smoke tests for unit-scoped payment methods (Show & Sell SS-SM-03, payments portion).

Walkthrough coverage (docs/specs/show_sell/SHOW_AND_SELL_SMOKE_TEST_PLAN.md):

* SS-SM-03 step 1 — a unit's payment methods page shows the built-in Cash,
  Check, and Other methods.
* SS-SM-03 step 2 — a named method (``Venmo <DATA_ID>``) with an uploaded QR
  and a second named method (``Zelle <DATA_ID>``) without a QR are both saved
  at Unit scope.
* SS-SM-03 step 3 — a second Unit Admin (Casey, redeemed through a fresh
  invite) sees the same shared unit methods and the Venmo QR, with no
  campaign/event allowlist between them.

Persona mapping
---------------
Alex -> ``owner_page``, Casey -> ``contributor_page``.  The two role fixtures
wrap the same Playwright page, so no test requests both; cross-role state
travels through ``_module_state`` (file order is required — see
tests/e2e/pytest.ini).

TODO(Slice 3): SS-SM-03 steps 4-8 are the stock-only adjustments — receipts,
``+2``/``-1`` stock adjustments with reasons, movement history, and the
absence of financial side effects.  The inventory UI does not exist yet, so
no stock tests are written here; they land with the inventory slice against
the same unit fixture pattern used below.

Units have no delete operation and payment methods can only be deactivated,
so everything created here is run-scoped (unique suffixes) and is left to the
suite's cleanup harness.
"""

import pathlib
import re
from uuid import uuid4

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.units_page import UnitsPage

# ---------------------------------------------------------------------------
# Module-scoped state fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def _module_state() -> dict[str, str]:
    """Mutable dict shared across all tests in this module.

    Keys populated at runtime:
    * ``"unit_display_name"`` / ``"unit_id"`` — set by
      ``test_create_unit_for_payments``
    * ``"venmo_name"`` / ``"zelle_name"``     — set by
      ``test_add_named_methods_with_and_without_qr``
    * ``"invite_code"``                       — set by
      ``test_owner_invites_second_admin``
    """
    return {}


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

_QR_FIXTURE_PATH: pathlib.Path = pathlib.Path(__file__).resolve().parent / "fixtures" / "payment_qr.png"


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


def _unique_method_name(base: str) -> str:
    """Return a unique payment method name by appending a short UUID suffix."""
    return f"{base} {uuid4().hex[:8]}"


# ---------------------------------------------------------------------------
# Tests — SS-SM-03 steps 1-3 (unit payment methods)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_create_unit_for_payments(owner_page: Page, _module_state: dict[str, str]) -> None:
    """Create the unit every payment-method test in this module operates on."""
    display_name = f"Smoke Payments Pack {uuid4().hex[:8]}"
    unit_number = int(uuid4().hex[:6], 16) % 900_000 + 100_000
    units = UnitsPage(owner_page)
    units.goto()
    assert units.create_unit("Pack", unit_number, "Denver", "CO", display_name), (
        "A unique unit must create cleanly (no duplicate-metadata warning)"
    )
    units.open_unit(display_name)
    match = re.search(r"/units/([^/]+)", owner_page.url)
    assert match, f"Expected a /units/{{unitId}} URL after View; got: {owner_page.url}"
    _module_state["unit_display_name"] = display_name
    _module_state["unit_id"] = match.group(1)


@pytest.mark.smoke
def test_builtin_payment_methods_present(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-03 step 1: built-in Cash, Check, and Other are present on the unit.

    Built-in rows carry the Built-in chip and render no edit/delete actions.
    """
    unit_id = _require(_module_state, "unit_id")
    units = UnitsPage(owner_page)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_PAYMENTS)
    for name in ("Cash", "Check", "Other"):
        assert units.has_payment_method(name), f"Built-in method '{name}' must be visible on the unit"
        assert units.is_built_in(name), f"Built-in method '{name}' must carry the Built-in chip"


@pytest.mark.smoke
def test_add_named_methods_with_and_without_qr(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-03 step 2: a named method with a QR and one without, both at Unit scope.

    ``Venmo <DATA_ID>`` gets the ``payment_qr.png`` fixture uploaded; ``Zelle
    <DATA_ID>`` is created without a QR.  Both save at unit scope.
    """
    if not _QR_FIXTURE_PATH.exists():
        pytest.skip(f"QR fixture not found: {_QR_FIXTURE_PATH}")
    unit_id = _require(_module_state, "unit_id")
    venmo_name = _unique_method_name("Venmo")
    zelle_name = _unique_method_name("Zelle")
    units = UnitsPage(owner_page)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_PAYMENTS)
    units.add_payment_method(venmo_name)
    assert units.has_payment_method(venmo_name), f"Custom method '{venmo_name}' must appear after creation"
    units.upload_qr_code(venmo_name, str(_QR_FIXTURE_PATH))
    assert units.has_qr_code(venmo_name), f"QR code must be visible for '{venmo_name}' after upload"
    units.add_payment_method(zelle_name)
    assert units.has_payment_method(zelle_name), f"Custom method '{zelle_name}' must appear after creation"
    assert not units.has_qr_code(zelle_name), f"'{zelle_name}' was created without a QR code"
    _module_state["venmo_name"] = venmo_name
    _module_state["zelle_name"] = zelle_name


@pytest.mark.smoke
def test_owner_invites_second_admin(owner_page: Page, _module_state: dict[str, str]) -> None:
    """Give Casey a grant on the payments unit so step 3 has a second admin to test.

    The invite is fresh (unique to this run) and redeemed by the next test.
    """
    unit_id = _require(_module_state, "unit_id")
    units = UnitsPage(owner_page)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_ACCESS)
    code = units.create_invite(14)
    assert len(code) == 16, f"Unit invite codes are 16 characters; got {len(code)}: {code!r}"
    _module_state["invite_code"] = code


@pytest.mark.smoke
def test_second_admin_sees_shared_methods(contributor_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-03 step 3: the same unit methods and QR appear for a second Unit Admin.

    Casey redeems the fresh invite, lands on the unit, and sees the built-ins
    plus Alex's Venmo (QR included) and Zelle — the unit's method list is
    shared across its admins with no campaign/event allowlist.
    """
    code = _require(_module_state, "invite_code")
    display_name = _require(_module_state, "unit_display_name")
    venmo_name = _require(_module_state, "venmo_name")
    zelle_name = _require(_module_state, "zelle_name")
    units = UnitsPage(contributor_page)
    units.redeem_unit_invite(code)
    alert = contributor_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=15_000)
    assert "successfully accepted" in alert.inner_text().lower()
    # The page redirects to the unit; confirm we landed on the right one and
    # open its payment methods tab.
    contributor_page.wait_for_url("**/units/**", timeout=15_000)
    expect(contributor_page.get_by_text(display_name).first).to_be_visible(timeout=10_000)
    units.switch_to_tab(UnitsPage.TAB_PAYMENTS)
    for name in ("Cash", "Check", "Other"):
        assert units.has_payment_method(name), f"Built-in method '{name}' must be shared with the second admin"
    assert units.has_payment_method(venmo_name), f"'{venmo_name}' must appear in the shared unit list"
    assert units.has_qr_code(venmo_name), "The Venmo QR must be visible to the second Unit Admin"
    assert units.has_payment_method(zelle_name), f"'{zelle_name}' must appear in the shared unit list"
