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
* SS-SM-03 step 4 — a BATCH receipt (two products recorded in one *Receive
  Inventory* dialog) with a reason lands in both positions' Kernel Physical /
  Sellable / Unassigned metrics.
* SS-SM-03 step 5 — a ``+2`` stock adjustment with a reason (trade with
  Troop 7150; money settled outside the app) raises the position and creates
  no order and no custody.
* SS-SM-03 step 6 — a ``-1`` stock adjustment with a reason (gift to an
  outgoing volunteer) lowers the position.
* SS-SM-03 step 7 — the movement history shows the receipt and both
  adjustments with product, change, actor, reason, and timestamp.
* SS-SM-03 step 8 — the second Unit Admin records a receipt on the same
  campaign; the movement is attributed to a different actor, and no financial
  side effects exist anywhere in the flow (every money movement in these
  steps happened outside the app and is recorded only as an adjustment
  reason).

Persona mapping
---------------
Alex -> ``owner_page``, Casey -> ``contributor_page``.  The two role fixtures
wrap the same Playwright page, so no test requests both; cross-role state
travels through ``_module_state`` (file order is required — see
tests/e2e/pytest.ini).

Units have no delete operation and payment methods can only be deactivated,
so everything created here is run-scoped (unique suffixes) and is left to the
suite's cleanup harness.
"""

import pathlib
import re
from uuid import uuid4

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.unit_campaign_page import UnitCampaignPage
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
    * ``"stock_product"``                     — the seeded catalog's first
      product name (``"Butter Popcorn"``)
    * ``"stock_second_product"``              — the seeded catalog's second
      product name (``"Caramel Corn"``)
    * ``"stock_campaign_name"``               — the seeded unit campaign's name
    * ``"unit_campaign_id"``                  — set by
      ``test_seed_stock_catalog_and_campaign``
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


# ---------------------------------------------------------------------------
# Tests — SS-SM-03 steps 4-8 (unit stock ledger)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_seed_stock_catalog_and_campaign(owner_page: Page, _module_state: dict[str, str]) -> None:
    """Seed the catalog and unit campaign the stock-ledger tests record against.

    The catalog carries two products (``Butter Popcorn`` @ 20.0 and
    ``Caramel Corn`` @ 25.0): the opening receipt records BOTH in one batch
    dialog, while the adjustment / history / second-admin tests keep asserting
    on the deterministic first product.  The unit campaign is created against
    that KNOWN catalog (the unit campaign dialog's catalog picker takes the
    first option otherwise, which would couple the test to an arbitrary
    existing catalog).
    """
    unit_id = _require(_module_state, "unit_id")
    catalog_name = f"Smoke Stock {uuid4().hex[:8]}"
    catalogs = CatalogsPage(owner_page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    created = catalogs.create_catalog(
        catalog_name,
        [
            {"productName": "Butter Popcorn", "price": 20.0},
            {"productName": "Caramel Corn", "price": 25.0},
        ],
    )
    assert created == catalog_name, f"Catalog creation returned {created!r}; expected {catalog_name!r}"
    campaign_name = f"Stock Admin {uuid4().hex[:8]}"
    campaign_page = UnitCampaignPage(owner_page)
    unit_campaign_id = campaign_page.create_in_unit(unit_id, campaign_name, 2026, catalog_name)
    _module_state["stock_product"] = "Butter Popcorn"
    _module_state["stock_second_product"] = "Caramel Corn"
    _module_state["stock_campaign_name"] = campaign_name
    _module_state["unit_campaign_id"] = unit_campaign_id


@pytest.mark.smoke
def test_record_opening_receipt(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-03 step 4: a batch receipt of 2 + 3 lands in every kernel-stock metric.

    ONE *Receive Inventory* dialog records 2 Butter Popcorn and 3 Caramel Corn
    in a single write; the reason is carried on both movements so step 7 can
    assert the history shows the Butter one.  After the write settles, the
    Butter position's Kernel Physical, Sellable, and Unassigned cells all read
    2 and the Caramel position's Kernel Physical reads 3.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    product = _require(_module_state, "stock_product")
    second_product = _require(_module_state, "stock_second_product")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    campaign.receive_inventory_batch({product: 2, second_product: 3}, "Stock Admin opening receipt")
    assert campaign.position_metric(product, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 2
    assert campaign.position_metric(product, UnitCampaignPage._COL_SELLABLE) == 2
    assert campaign.position_metric(product, UnitCampaignPage._COL_UNASSIGNED) == 2
    assert campaign.position_metric(second_product, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 3


@pytest.mark.smoke
def test_adjust_stock_up_and_down(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-03 steps 5-6: signed stock adjustments move the position only.

    ``+2`` (trade with Troop 7150; money settled outside the app) raises
    Kernel Physical to 4; ``-1`` (gift to an outgoing volunteer) brings it
    back to 3.  Neither adjustment creates an order or puts stock in
    custody — the money movements happened outside the app and are recorded
    only as adjustment reasons.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    product = _require(_module_state, "stock_product")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    campaign.adjust_stock(product, 2, "Trade with Troop 7150; money settled outside app")
    assert campaign.position_metric(product, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 4
    campaign.switch_to_tab(UnitCampaignPage.TAB_ORDERS)
    assert campaign.has_empty_orders(), "A stock adjustment must not create an order"
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    assert campaign.has_empty_custody(), "A stock adjustment must not put stock in custody"
    campaign.adjust_stock(product, -1, "Gift to outgoing volunteer")
    assert campaign.position_metric(product, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 3


@pytest.mark.smoke
def test_movement_history_records_receipts_and_adjustments(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-03 step 7: the ledger's movement history shows all three writes.

    A Receipt row (Physical +2, carrying the opening receipt's reason) and
    two Stock Adjustment rows (Physical +2 and Physical -1), each with the
    product, the recording account, a timestamp, and the recorded reason.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    product = _require(_module_state, "stock_product")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_MOVEMENTS)
    campaign.select_movement_product(product)
    rows = campaign.movement_rows()
    assert len(rows) == 3, f"Expected exactly 3 movements for {product!r}; got {len(rows)}"
    by_type: dict[str, list[tuple[str, str]]] = {}
    for row in rows:
        cells = campaign.movement_cells(row)
        assert len(cells) == 6, f"Movement row must carry all 6 cells; got {cells}"
        timestamp, movement_type, row_product, change, reason, actor = cells
        assert timestamp, "Movement rows must carry a timestamp"
        assert row_product == product, f"Movement row product {row_product!r} != {product!r}"
        assert actor, "Movement rows must name the recording account"
        by_type.setdefault(movement_type, []).append((change, reason))
    assert by_type.get(UnitCampaignPage._MOVEMENT_TYPE_RECEIPT) == [("Physical +2", "Stock Admin opening receipt")], (
        f"Receipt movement missing or wrong: {by_type.get(UnitCampaignPage._MOVEMENT_TYPE_RECEIPT)}"
    )
    adjustments = by_type.get(UnitCampaignPage._MOVEMENT_TYPE_ADJUSTMENT, [])
    assert ("Physical +2", "Trade with Troop 7150; money settled outside app") in adjustments
    assert ("Physical -1", "Gift to outgoing volunteer") in adjustments


@pytest.mark.smoke
def test_second_admin_records_receipt_with_distinct_actor(
    contributor_page: Page, _module_state: dict[str, str]
) -> None:
    """SS-SM-03 step 8: a second Unit Admin's receipt is attributed to them.

    Casey (who redeemed the unit invite in step 3) records a receipt of 1 on
    the same campaign through the detail page; the movement history then
    shows two Receipt rows whose Actor cells differ — each write is
    attributed to the account that made it.
    """
    unit_id = _require(_module_state, "unit_id")
    unit_campaign_id = _require(_module_state, "unit_campaign_id")
    product = _require(_module_state, "stock_product")
    campaign = UnitCampaignPage(contributor_page)
    campaign.goto(unit_id, unit_campaign_id)
    campaign.switch_to_tab(UnitCampaignPage.TAB_INVENTORY)
    campaign.record_receipt(product, 1)
    campaign.switch_to_tab(UnitCampaignPage.TAB_MOVEMENTS)
    campaign.select_movement_product(product)
    campaign.select_movement_type(UnitCampaignPage._MOVEMENT_TYPE_RECEIPT)
    rows = campaign.movement_rows()
    assert len(rows) == 2, f"Expected 2 receipt movements for {product!r}; got {len(rows)}"
    actors = {campaign.movement_cells(row)[UnitCampaignPage._MOVEMENT_COL_ACTOR] for row in rows}
    assert len(actors) == 2, f"Receipt movements must be attributed to distinct actors; got {actors}"
    changes = {campaign.movement_cells(row)[UnitCampaignPage._MOVEMENT_COL_CHANGE] for row in rows}
    assert changes == {"Physical +1", "Physical +2"}, f"Unexpected receipt deltas: {changes}"
