"""Smoke tests for scout custody and order fulfillment (Show & Sell SS-SM-04, SS-SM-10).

Walkthrough coverage (docs/specs/show_sell/SHOW_AND_SELL_SMOKE_TEST_PLAN.md):

* SS-SM-04 — a BATCH issue of two products moves stock from kernel stock into
  the scout's custody row (issue), and a partial return through the row's
  *Return Stock* dialog moves it back (return-to-unit-stock); the order view
  stays PII-redacted for the unit admin watching the fulfillment.
* SS-SM-10 — the council-need basis is a unit setting; switching it to
  *After Assignments* swaps the positions table's primary/secondary need
  readings, and fulfilling an order line from *Kernel Stock* draws the stock
  down while a *Council Direct* fulfillment leaves the kernel balance alone.

Persona mapping
---------------
Alex -> ``owner_page`` (unit admin + scout-profile owner), Casey ->
``contributor_page`` (second unit admin, settings toggle only — the two role
fixtures wrap different contexts, so no test requests both), Avery and
Council Seller -> scout profiles Alex creates on the dashboard, Morgan and
Taylor Door -> the walkthrough's unit-admin/customer personas (no separate
fixture; their roles are covered by Alex's admin view), Council Customer ->
the buyer name typed into the order form.

Deferred walkthrough steps
--------------------------
The walkthrough's SS-SM-04 sale-recording steps (2-4) and SS-SM-10's
"assign 4" step have no UI in this slice yet (no sale-recording or
event-assignment screens), so this suite exercises the UI-supported surface
and pins the custody-consumption contract (CONSUME_SCOUT_CUSTODY draws
``min(quantity, custody)``) plus the sale/assignment ledger behavior in the
live-API suite instead (``tests/live_api/test_live_inventory_and_fulfillment.py``).
Where the walkthrough's numbers assume sales/assignments, the constructed
state here reads the same formulas with ``assigned = 0``: the after-assignments
need equals the physical-stock need, and the physical-stock need readings
match the walkthrough exactly (4, 4, 3).

Units have no delete operation, so everything created here is run-scoped
(unique suffixes) and is left to the suite's cleanup harness.

Tab topology (post-redesign)
---------------------------
The campaign detail page keeps the active section in ``?tab=``.  The ledger
positions live on the **Stock** tab (default) and the scout custody table on
its own **Scout Custody** tab, so every custody issue/return crosses both:
:meth:`~tests.e2e.pages.unit_campaign_page.UnitCampaignPage.issue_stock_batch`
(and the single-product :meth:`~tests.e2e.pages.unit_campaign_page.UnitCampaignPage.issue_stock`
wrapper) and
:meth:`~tests.e2e.pages.unit_campaign_page.UnitCampaignPage.return_to_unit_stock`
read the kernel balances on Stock, drive the dialog on Custody, and assert the
new balances back on Stock.  The assertions below therefore name the tab they
read on explicitly at each crossing.
"""

import re
import urllib.parse
from uuid import uuid4

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.order_page import OrderPage
from tests.e2e.pages.unit_campaign_page import UnitCampaignPage
from tests.e2e.pages.units_page import UnitsPage

_PRODUCT: str = "Butter Popcorn"
_PRODUCT_PRICE: float = 20.0
# The catalog's second product: the batch receipt records both products in one
# dialog and the batch issue issues both to Avery; every single-product test
# below keeps asserting on _PRODUCT only.
_SECOND_PRODUCT: str = "Caramel Corn"
_SECOND_PRODUCT_PRICE: float = 25.0

# ---------------------------------------------------------------------------
# Module-scoped state fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def _module_state() -> dict[str, str]:
    """Mutable dict shared across all tests in this module.

    Keys populated at runtime:
    * ``"unit_id"`` / ``"unit_display_name"`` — the seeded unit
    * ``"catalog_name"``                     — the seeded Butter catalog
    * ``"door_campaign_id"``                 — the Door to Door unit campaign
    * ``"council_campaign_id"``              — the Council Planning unit campaign
    * ``"door_join_code"``                   — Door to Door's join code
    * ``"council_join_code"``                — Council Planning's join code
    * ``"invite_code"``                      — Casey's unit-admin invite
    * ``"avery_profile_id"`` / ``"avery_name"`` / ``"avery_campaign_id"``
    * ``"seller_profile_id"`` / ``"seller_name"`` / ``"seller_campaign_id"``
    * ``"customer_name"``                    — the order form's buyer name
    """
    return {}


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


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


def _extract_profile_and_campaign_ids(url: str) -> tuple[str, str]:
    """Parse *profile_id* and *campaign_id* from a seller campaign URL.

    Expected URL shape: ``/scouts/{profileId}/campaigns/{campaignId}[/...]``.

    Args:
        url: Full browser URL string.

    Returns:
        Tuple of ``(profile_id, campaign_id)`` with URL-decoding applied.
    """
    match = re.search(r"/scouts/([^/]+)/campaigns/([^/?#]+)", url)
    assert match, f"Expected /scouts/{{id}}/campaigns/{{id}} URL, got: {url}"
    return urllib.parse.unquote(match.group(1)), urllib.parse.unquote(match.group(2))


def _create_scout_profile(owner_page: Page, name: str) -> str:
    """Create a scout profile through the dashboard and return its profile id.

    Clicks the dashboard's *Create Scout* button, fills the *Scout Name*
    dialog field, submits, then opens the new profile's page to capture its
    id from the URL.

    Args:
        owner_page: Authenticated Playwright page for the owner.
        name: The new scout's display name.

    Returns:
        The decoded profile id (``PROFILE#...`` or the raw id).
    """
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard._create_scout_button().click()
    dialog = owner_page.get_by_role("dialog")
    owner_page.get_by_label("Scout Name").fill(name)
    owner_page.get_by_role("button", name="Create Scout").click()
    expect(dialog).to_be_hidden(timeout=15_000)
    dashboard.wait_for_loading()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(name)
    match = re.search(r"/scouts/([^/]+)", owner_page.url)
    assert match, f"Expected a /scouts/{{id}} URL after clicking the profile; got: {owner_page.url}"
    return urllib.parse.unquote(match.group(1))


def _create_seller_campaign(
    owner_page: Page,
    profile_id: str,
    profile_name: str,
    campaign_name: str,
    catalog_name: str,
) -> str:
    """Create a seller campaign selling from the seeded catalog; return its id.

    Mirrors ``test_smoke_order._create_two_product_campaign``'s seeding flow
    but opens the KNOWN seeded catalog's preview (so the campaign's catalog is
    preselected and its products match the unit campaigns' ledger products)
    and selects the intended profile in the create-campaign page's picker.

    Args:
        owner_page: Authenticated Playwright page for the owner.
        profile_id: The seller profile's id (for the picker's data-value).
        profile_name: The seller profile's display name (diagnostics only).
        campaign_name: The new seller campaign's name.
        catalog_name: The seeded catalog to sell from.

    Returns:
        The decoded seller-campaign id from the post-creation URL.
    """
    catalogs = CatalogsPage(owner_page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    catalogs.view_catalog(catalog_name)

    owner_page.get_by_role("button", name="Create Campaign", exact=True).first.click()
    owner_page.wait_for_url("**/create-campaign**", timeout=10_000)
    OrderPage(owner_page).wait_for_loading()

    # Ensure the intended profile is selected (dropdown uses PROFILE#id values).
    profile_combobox = owner_page.get_by_role("combobox", name="Select Profile")
    expect(profile_combobox).to_be_visible(timeout=10_000)
    profile_combobox.click()
    listbox = owner_page.get_by_role("listbox")
    expect(listbox).to_be_visible(timeout=5_000)
    loading_option = listbox.locator('[role="option"]', has_text="Loading profiles...")
    enabled_options = listbox.locator('[role="option"]:not([aria-disabled="true"])')
    if loading_option.count() > 0:
        expect(loading_option).to_have_count(0, timeout=10_000)
    expect(enabled_options.first).to_be_visible(timeout=10_000)
    candidate_ids = {profile_id}
    if not profile_id.startswith("PROFILE#"):
        candidate_ids.add(f"PROFILE#{profile_id}")
    value_selectors = ", ".join(f'[data-value="{candidate}"]' for candidate in sorted(candidate_ids))
    option = listbox.locator(f'[role="option"]:not([aria-disabled="true"]):is({value_selectors})')
    try:
        expect(option).to_be_visible(timeout=10_000)
    except AssertionError as exc:
        available = [el.get_attribute("data-value") for el in enabled_options.all()]
        raise AssertionError(
            f"Profile option for {profile_id!r} not found in create-campaign dropdown; available data-values: {available}"
        ) from exc
    option.click()
    expect(listbox).to_be_hidden(timeout=5_000)

    owner_page.get_by_label("Campaign Name").fill(campaign_name)
    owner_page.get_by_role("button", name="Create Campaign", exact=True).click()
    owner_page.wait_for_url("**/campaigns/**", timeout=15_000)
    OrderPage(owner_page).wait_for_loading()
    _, campaign_id = _extract_profile_and_campaign_ids(owner_page.url)
    return campaign_id


def _join_with_code(units: UnitsPage, owner_page: Page, join_code: str, seller_name: str) -> None:
    """Join *seller_name* through a unit campaign's join code (one click).

    Navigates to the join page (auto-looks-up the prefilled code), selects the
    seller profile, and clicks *Join Campaign*; asserts the success alert.  The
    seller campaign is not a client decision anymore — the server provisions or
    selects the profile's seller campaign inside the join.

    Args:
        units: The UnitsPage wrapping the owner's browser page.
        owner_page: Authenticated Playwright page for the owner.
        join_code: The unit campaign's join code.
        seller_name: The seller profile to join with.
    """
    units.goto_join(join_code)
    expect(units.page.get_by_text("Status: Active").first).to_be_visible(timeout=15_000)
    units.select_profile(seller_name)
    units.join_campaign()
    alert = owner_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=15_000)
    assert "successfully joined" in alert.inner_text().lower(), (
        f"Join success message expected; got: {alert.inner_text()!r}"
    )


# ---------------------------------------------------------------------------
# Tests — seeding (catalog, unit, campaigns, invites, scout profiles, joins)
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_seed_catalog_unit_and_campaigns(owner_page: Page, _module_state: dict[str, str]) -> None:
    """Seed the catalog, unit, two unit campaigns, and Casey's admin invite.

    The catalog carries two products (``Butter Popcorn`` @ 20.0 and
    ``Caramel Corn`` @ 25.0) shared by every campaign in this module, so all
    ledger products are identical across campaigns: the batch receipt records
    both on *Door to Door* and the batch issue hands both to Avery, while the
    Council Planning tests keep their single-product numbers.  Each unit
    campaign's join code is captured by diffing the Campaigns tab's codes
    before and after its creation.
    """
    suffix = uuid4().hex[:8]
    catalog_name = f"Smoke Butter {suffix}"
    unit_display_name = f"Smoke Custody {suffix}"
    unit_number = int(uuid4().hex[:6], 16) % 900_000 + 100_000

    catalogs = CatalogsPage(owner_page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    created = catalogs.create_catalog(
        catalog_name,
        [
            {"productName": _PRODUCT, "price": _PRODUCT_PRICE},
            {"productName": _SECOND_PRODUCT, "price": _SECOND_PRODUCT_PRICE},
        ],
    )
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

    door_name = f"Door to Door {suffix}"
    council_name = f"Council Planning {suffix}"
    campaign_page = UnitCampaignPage(owner_page)

    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    codes_before = set(units.get_join_codes())
    door_campaign_id = campaign_page.create_in_unit(unit_id, door_name, 2026, catalog_name)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    codes_after_door = set(units.get_join_codes())
    door_code = (codes_after_door - codes_before).pop()

    council_campaign_id = campaign_page.create_in_unit(unit_id, council_name, 2026, catalog_name)
    units.goto_unit(unit_id)
    units.switch_to_tab(UnitsPage.TAB_CAMPAIGNS)
    codes_after_council = set(units.get_join_codes())
    council_code = (codes_after_council - codes_after_door).pop()

    units.switch_to_tab(UnitsPage.TAB_ACCESS)
    invite_code = units.create_invite(14)
    assert len(invite_code) == 16, f"Unit invite codes are 16 characters; got {len(invite_code)}: {invite_code!r}"

    _module_state["unit_id"] = unit_id
    _module_state["unit_display_name"] = unit_display_name
    _module_state["catalog_name"] = catalog_name
    _module_state["door_campaign_id"] = door_campaign_id
    _module_state["council_campaign_id"] = council_campaign_id
    _module_state["door_join_code"] = door_code
    _module_state["council_join_code"] = council_code
    _module_state["invite_code"] = invite_code


@pytest.mark.smoke
def test_create_scout_profiles_and_campaigns(owner_page: Page, _module_state: dict[str, str]) -> None:
    """Create the two scout profiles and give each a campaign from the seeded catalog.

    Avery sells through *Door to Door*; Council Seller sells through *Council
    Planning* (and later receives Council Customer's order).  Both seller
    campaigns sell from the same catalog, so their products match the unit
    campaigns' ledger products exactly.
    """
    suffix = uuid4().hex[:8]
    catalog_name = _require(_module_state, "catalog_name")
    avery_name = f"Avery {suffix}"
    seller_name = f"Council Seller {suffix}"

    avery_profile_id = _create_scout_profile(owner_page, avery_name)
    avery_campaign_id = _create_seller_campaign(
        owner_page, avery_profile_id, avery_name, f"Avery Campaign {suffix}", catalog_name
    )
    seller_profile_id = _create_scout_profile(owner_page, seller_name)
    seller_campaign_id = _create_seller_campaign(
        owner_page, seller_profile_id, seller_name, f"Council Seller Campaign {suffix}", catalog_name
    )

    _module_state["avery_name"] = avery_name
    _module_state["avery_profile_id"] = avery_profile_id
    _module_state["avery_campaign_id"] = avery_campaign_id
    _module_state["avery_campaign_name"] = f"Avery Campaign {suffix}"
    _module_state["seller_name"] = seller_name
    _module_state["seller_profile_id"] = seller_profile_id
    _module_state["seller_campaign_id"] = seller_campaign_id
    _module_state["seller_campaign_name"] = f"Council Seller Campaign {suffix}"
    _module_state["customer_name"] = f"Council Customer {suffix}"


@pytest.mark.smoke
def test_scouts_join_unit_campaigns(owner_page: Page, _module_state: dict[str, str]) -> None:
    """Avery joins *Door to Door* and Council Seller joins *Council Planning*.

    Each scout brings their seeded seller campaign along through the join
    code; the memberships then let the scouts' orders reach the unit
    campaigns' fulfillment views and let the unit issue stock to them.
    """
    units = UnitsPage(owner_page)
    _join_with_code(
        units,
        owner_page,
        _require(_module_state, "door_join_code"),
        _require(_module_state, "avery_name"),
    )
    _join_with_code(
        units,
        owner_page,
        _require(_module_state, "council_join_code"),
        _require(_module_state, "seller_name"),
    )


# ---------------------------------------------------------------------------
# Tests — SS-SM-04: receipts, custody issue / return
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_receipt_raises_all_kernel_metrics(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-04: a batch receipt raises every kernel-stock metric on *Door to Door*.

    ONE *Receive Inventory* dialog records 10 Butter Popcorn and 6 Caramel Corn
    in a single write.  After it settles, the Butter position reads Kernel
    Physical 10, Sellable 10, Unassigned 10, and Total Unit-Owned 10 (kernel
    stock plus custody, which is still zero), and the Caramel position reads
    Kernel Physical 6.
    """
    unit_id = _require(_module_state, "unit_id")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, _require(_module_state, "door_campaign_id"))
    campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
    campaign.receive_inventory_batch({_PRODUCT: 10, _SECOND_PRODUCT: 6})
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 10
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_SELLABLE) == 10
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_UNASSIGNED) == 10
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_TOTAL_UNIT_OWNED) == 10
    assert campaign.position_metric(_SECOND_PRODUCT, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 6


@pytest.mark.smoke
def test_issue_to_scout_moves_stock_to_custody(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-04: a batch issue of 4 + 2 to Avery moves stock from kernel to custody.

    ONE *Issue Stock to Scout* dialog issues 4 Butter Popcorn and 2 Caramel
    Corn to Avery.  The Butter position drops to Kernel 6 / Unassigned 6 while
    With Scout reads 4 and Total Unit-Owned stays 10; the Caramel position
    drops to Kernel 4; Avery's custody row reads Total Held 6 (4 + 2) and
    lists 4 of the Butter; and the campaign's order list is still empty (no
    sales yet).
    """
    unit_id = _require(_module_state, "unit_id")
    avery_name = _require(_module_state, "avery_name")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, _require(_module_state, "door_campaign_id"))
    campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
    # issue_stock_batch reads the kernel balances on Stock, drives the dialog on
    # Scout Custody, and asserts the new balances back on Stock.
    campaign.issue_stock_batch(avery_name, {_PRODUCT: 4, _SECOND_PRODUCT: 2})
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 6
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_UNASSIGNED) == 6
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_WITH_SCOUT) == 4
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_TOTAL_UNIT_OWNED) == 10
    assert campaign.position_metric(_SECOND_PRODUCT, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 4
    # The custody card lives on its own tab, so this read crosses back over.
    campaign.switch_to_tab(UnitCampaignPage.TAB_CUSTODY)
    assert campaign.has_custody_card(avery_name), "Avery's custody row must render after the issue"
    assert campaign.custody_total(avery_name) == 6, "The custody row's Total Held must read 6"
    assert campaign.custody_product_qty(avery_name, _PRODUCT) == 4, "The row must list 4 of the product"
    campaign.switch_to_tab(UnitCampaignPage.TAB_ORDERS)
    assert campaign.has_empty_orders(), "Issuing stock must not create an order"


@pytest.mark.smoke
def test_more_issues_and_partial_return(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-04: two more issues then a partial return keep the totals intact.

    Issuing 2 more Butter to Avery moves its With Scout to 6 and Kernel to 4;
    returning 1 through the row's *Return Stock* dialog moves them back to 5 /
    5 while Total Unit-Owned stays 10 throughout — stock only changes hands,
    it is never created or destroyed by custody movements.  The row's Total
    Held also carries the 2 Caramel from the batch issue (8, then 7).
    """
    unit_id = _require(_module_state, "unit_id")
    avery_name = _require(_module_state, "avery_name")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, _require(_module_state, "door_campaign_id"))
    campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
    campaign.issue_stock(avery_name, _PRODUCT, 2)
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 4
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_WITH_SCOUT) == 6
    campaign.switch_to_tab(UnitCampaignPage.TAB_CUSTODY)
    assert campaign.custody_total(avery_name) == 8  # 6 Butter + 2 Caramel
    # return_to_unit_stock crosses Custody -> Stock the same way issue_stock does.
    campaign.return_to_unit_stock(avery_name, _PRODUCT, 1)
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 5
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_WITH_SCOUT) == 5
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_TOTAL_UNIT_OWNED) == 10
    campaign.switch_to_tab(UnitCampaignPage.TAB_CUSTODY)
    assert campaign.custody_total(avery_name) == 7  # 5 Butter + 2 Caramel


# ---------------------------------------------------------------------------
# Tests — SS-SM-10: PII-redacted order view, council balances, basis, fulfillment
# ---------------------------------------------------------------------------


@pytest.mark.smoke
def test_order_card_is_pii_redacted(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-10: Council Customer's order reaches the unit admin redacted.

    Council Customer orders 10 of the product on Council Seller's seller
    campaign; the order surfaces on *Council Planning*'s fulfillment view as
    a card headed by the SELLER's name, reading Ordered 10 / Fulfilled 0 /
    Remaining 10 — and the buyer's name never appears anywhere on the card
    (the unit-order projection drops customer name, phone, address, payment,
    and notes).
    """
    unit_id = _require(_module_state, "unit_id")
    seller_profile_id = _require(_module_state, "seller_profile_id")
    seller_campaign_id = _require(_module_state, "seller_campaign_id")
    seller_name = _require(_module_state, "seller_name")
    customer_name = _require(_module_state, "customer_name")

    order_page = OrderPage(owner_page)
    order_page.goto(seller_profile_id, seller_campaign_id)
    order_page.create_order(customer_name, [{"product_name": _PRODUCT, "quantity": 10}])

    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, _require(_module_state, "council_campaign_id"))
    campaign.switch_to_tab(UnitCampaignPage.TAB_ORDERS)
    expect(campaign.order_card(seller_name)).to_be_visible(timeout=15_000)
    assert campaign.order_line_metrics(seller_name, _PRODUCT) == (10, 0, 10)
    card_text = campaign.order_card_text(seller_name)
    assert customer_name not in card_text, f"Buyer name {customer_name!r} leaked onto the order card:\n{card_text}"


@pytest.mark.smoke
def test_council_planning_balances(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-10: *Council Planning*'s ledger after receipt, issue, and on-order.

    Receipt 8, issue 2 to Council Seller, and an on-order adjustment of +3
    leave Kernel 6 / Sellable 6 / Unassigned 6 / With Scout 2 / On Order 3
    against the 10-unit unfulfilled demand, so both council-need readings are
    4 (demand minus the 6 sellable units).
    """
    unit_id = _require(_module_state, "unit_id")
    seller_name = _require(_module_state, "seller_name")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, _require(_module_state, "council_campaign_id"))
    campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
    campaign.record_receipt(_PRODUCT, 8)
    # Crosses to Scout Custody for the issue dialog and back to Stock.
    campaign.issue_stock(seller_name, _PRODUCT, 2)
    campaign.adjust_on_order(_PRODUCT, 3)
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 6
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_SELLABLE) == 6
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_UNASSIGNED) == 6
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_WITH_SCOUT) == 2
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_COUNCIL_ON_ORDER) == 3
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_UNFULFILLED_DEMAND) == 10
    assert campaign.need_cell(_PRODUCT, UnitCampaignPage._COL_NEED_PRIMARY) == "Physical Stock: 4"
    assert campaign.need_cell(_PRODUCT, UnitCampaignPage._COL_NEED_SECONDARY) == "After Assignments: 4"


@pytest.mark.smoke
def test_casey_switches_council_need_basis(contributor_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-10: the council-need basis is a unit setting Casey can change.

    Casey redeems the fresh unit-admin invite, opens the unit's Settings tab,
    switches *Council Need Basis* to *After Assignments*, and saves — the
    success alert confirms the write.
    """
    code = _require(_module_state, "invite_code")
    units = UnitsPage(contributor_page)
    units.redeem_unit_invite(code)
    alert = contributor_page.get_by_role("alert").first
    expect(alert).to_be_visible(timeout=15_000)
    assert "successfully accepted" in alert.inner_text().lower()
    contributor_page.wait_for_url("**/units/**", timeout=15_000)
    units.switch_to_tab(UnitsPage.TAB_SETTINGS)
    units._pick_combobox_option("Council Need Basis", "After Assignments")
    units.get_by_role_button("Save Settings").click()
    expect(contributor_page.get_by_text("Unit settings saved").first).to_be_visible(timeout=15_000)


@pytest.mark.smoke
def test_owner_sees_after_assignments_basis(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-10: the unit's new basis swaps the positions table's need readings.

    Alex reopens *Council Planning*: the header chip reads *After Assignments*
    and the primary need cell is the after-assignments reading (4) with the
    physical-stock reading (4) secondary — the basis decides which reading the
    council sees first.
    """
    unit_id = _require(_module_state, "unit_id")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, _require(_module_state, "council_campaign_id"))
    campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
    assert campaign.has_basis_chip(UnitCampaignPage.BASIS_AFTER_ASSIGNMENTS)
    assert campaign.need_cell(_PRODUCT, UnitCampaignPage._COL_NEED_PRIMARY) == "After Assignments: 4"
    assert campaign.need_cell(_PRODUCT, UnitCampaignPage._COL_NEED_SECONDARY) == "Physical Stock: 4"


@pytest.mark.smoke
def test_fulfill_from_kernel_stock_draws_the_kernel(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-10: fulfilling from Kernel Stock draws one unit down.

    Fulfilling 1 of the 10 ordered units from *Kernel Stock* moves the line to
    Fulfilled 1 / Remaining 9, drops demand to 9, and draws the kernel balance
    to 5 (Sellable 5 / Unassigned 5); both need readings stay 4 (9 - 5).
    """
    unit_id = _require(_module_state, "unit_id")
    seller_name = _require(_module_state, "seller_name")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, _require(_module_state, "council_campaign_id"))
    campaign.switch_to_tab(UnitCampaignPage.TAB_ORDERS)
    campaign.fulfill_line(seller_name, _PRODUCT, UnitCampaignPage._SOURCE_KERNEL, 1)
    assert campaign.order_line_metrics(seller_name, _PRODUCT) == (10, 1, 9)
    campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 5
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_SELLABLE) == 5
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_UNASSIGNED) == 5
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_UNFULFILLED_DEMAND) == 9
    assert campaign.need_cell(_PRODUCT, UnitCampaignPage._COL_NEED_PRIMARY) == "After Assignments: 4"
    assert campaign.need_cell(_PRODUCT, UnitCampaignPage._COL_NEED_SECONDARY) == "Physical Stock: 4"


@pytest.mark.smoke
def test_fulfill_from_council_direct_leaves_kernel(owner_page: Page, _module_state: dict[str, str]) -> None:
    """SS-SM-10: fulfilling from Council Direct does not touch kernel stock.

    Fulfilling 1 more from *Council Direct* (the council ships it itself)
    moves the line to Fulfilled 2 / Remaining 8 and demand to 8, while the
    kernel balance stays at 5 — the need readings fall to 3 (8 - 5).
    """
    unit_id = _require(_module_state, "unit_id")
    seller_name = _require(_module_state, "seller_name")
    campaign = UnitCampaignPage(owner_page)
    campaign.goto(unit_id, _require(_module_state, "council_campaign_id"))
    campaign.switch_to_tab(UnitCampaignPage.TAB_ORDERS)
    campaign.fulfill_line(seller_name, _PRODUCT, UnitCampaignPage._SOURCE_COUNCIL, 1)
    assert campaign.order_line_metrics(seller_name, _PRODUCT) == (10, 2, 8)
    campaign.switch_to_tab(UnitCampaignPage.TAB_STOCK)
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_KERNEL_PHYSICAL) == 5
    assert campaign.position_metric(_PRODUCT, UnitCampaignPage._COL_UNFULFILLED_DEMAND) == 8
    assert campaign.need_cell(_PRODUCT, UnitCampaignPage._COL_NEED_PRIMARY) == "After Assignments: 3"
    assert campaign.need_cell(_PRODUCT, UnitCampaignPage._COL_NEED_SECONDARY) == "Physical Stock: 3"
