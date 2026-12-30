"""Smoke tests for order creation and list visibility.

Navigation strategy
-------------------
The simple creation/list tests navigate from:
  Dashboard → first profile → first campaign → orders page.
The full-form lifecycle test seeds its own two-product catalog/campaign so it
does not depend on the contents of an arbitrary existing campaign.

The owner account must have at least one campaign when these tests run.
Running ``tests/e2e/test_smoke_campaign.py`` first (which creates
*Smoke Test Campaign 2026*) satisfies this requirement in a freshly seeded env.

Product selection
-----------------
``_submit_order_first_product`` opens the product combobox and selects the
**first** available option, keeping the simple creation tests independent of
catalog contents.  ``test_full_form_order_lifecycle_with_money`` seeds a
dedicated two-product catalog and campaign so it can safely select and modify
multiple line items.

Payment method
--------------
The simple creation tests rely on the editor's default payment method.
``test_full_form_order_lifecycle_with_money`` creates a uniquely named custom
payment method, selects it for the order, verifies it persists on the edit
page, and deletes it in a ``finally`` block.

Test ordering
-------------
``test_order_appears_in_list`` relies on the order created by
``test_create_order``.  State is shared via the ``_module_state`` fixture
(module-scoped dict) so the second test can navigate directly to the campaign
that was used during creation — rather than guessing the ``first`` campaign
in the UI, which may be wrong if orphaned campaigns exist.
"""

import os
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any
from uuid import uuid4

import boto3
import pytest
from playwright.sync_api import Page, expect

from tests.e2e.floci_helpers import (
    CleanupTracker,
    boto3_endpoint_kwargs,
    browser_api_fetch,
    resolve_exports_bucket,
    run_axe_aaa,
    seg,
)
from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.inventory_page import InventoryPage
from tests.e2e.pages.order_page import OrderPage
from tests.e2e.pages.payment_page import PaymentPage
from tests.e2e.utils.money import assert_currency, parse_currency

_CUSTOMER_NAME: str = "Jane Smith"
_ORDER_QTY: str = "2"


# ---------------------------------------------------------------------------
# Module-scoped state fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def _module_state() -> dict[str, str]:
    """Mutable dict shared across all tests in this module.

    Keys populated at runtime:
    * ``"profile_id"``   – set by ``test_create_order``
    * ``"campaign_id"``  – set by ``test_create_order``
    * ``"customer_name"``– set by ``test_create_order``
    """
    return {}


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _extract_profile_and_campaign_ids(url: str) -> tuple[str, str]:
    """Parse *profile_id* and *campaign_id* from a campaign URL.

    Expected URL shape: ``/scouts/{profileId}/campaigns/{campaignId}[/...]``

    Args:
        url: Full browser URL string.

    Returns:
        Tuple of ``(profile_id, campaign_id)`` with URL-decoding applied.
    """
    match = re.search(r"/scouts/([^/]+)/campaigns/([^/?#]+)", url)
    assert match, f"Expected /scouts/{{id}}/campaigns/{{id}} URL, got: {url}"
    return urllib.parse.unquote(match.group(1)), urllib.parse.unquote(match.group(2))


def _navigate_to_orders(owner_page: Page, profile_name: str) -> tuple[OrderPage, str, str]:
    """Navigate from dashboard to the owned profile's first campaign orders page.

    Steps:
    1. Dashboard → click the owned seller profile (from ``ensure_owner_profile``).
    2. Campaigns list → click first campaign (seeding one if none exist).
    3. Extract profile_id / campaign_id from URL.
    4. Navigate directly to orders sub-page and return :class:`OrderPage`.

    Args:
        owner_page: Authenticated Playwright page for the owner.
        profile_name: Owned seller profile name (from ``ensure_owner_profile``).

    Returns:
        3-tuple ``(order_page, profile_id, campaign_id)`` where *order_page* is
        focused on the orders for the navigated campaign.
    """
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(profile_name)

    campaign_page = CampaignPage(owner_page)
    campaign_page.wait_for_loading()
    campaigns = campaign_page.get_campaign_names()
    if not campaigns:
        # No campaigns on the owned profile; seed one for orders smoke tests.
        profile_match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
        assert profile_match, f"Expected /scouts/{{id}}/campaigns URL, got: {owner_page.url}"
        seed_profile_id = urllib.parse.unquote(profile_match.group(1))
        seed_name = f"Order Seed Campaign {int(time.time())}"
        campaign_page.create_campaign_first_catalog(seed_name, seed_profile_id)
        # Poll with fresh navigations; campaign visibility can lag briefly.
        for _ in range(12):  # up to ~60s
            campaign_page.goto(seed_profile_id)
            campaigns = campaign_page.get_campaign_names()
            if campaigns:
                break
            owner_page.wait_for_timeout(5_000)
        assert campaigns, "Failed to seed campaign for order smoke tests"

    campaign_page.click_campaign(campaigns[0])

    profile_id, campaign_id = _extract_profile_and_campaign_ids(owner_page.url)
    order_page = OrderPage(owner_page)
    order_page.goto(profile_id, campaign_id)
    return order_page, profile_id, campaign_id


def _create_two_product_campaign(owner_page: Page, profile_name: str) -> tuple[OrderPage, str, str]:
    """Seed a dedicated two-product catalog and campaign for the owned profile.

    Creates a fresh catalog with two priced products, opens the catalog preview,
    creates a campaign from that catalog, and navigates to the campaign's orders
    page.  This guarantees the full-form order test has at least two distinct
    product options to select and modify.

    Args:
        owner_page: Authenticated Playwright page for the owner.
        profile_name: Owned seller profile name (from ``ensure_owner_profile``).

    Returns:
        3-tuple ``(order_page, profile_id, campaign_id)`` focused on the seeded
        campaign's orders page.
    """
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(profile_name)

    profile_match = re.search(r"/scouts/([^/]+)/campaigns", owner_page.url)
    assert profile_match, f"Expected /scouts/{{id}}/campaigns URL, got: {owner_page.url}"
    profile_id = urllib.parse.unquote(profile_match.group(1))

    catalog_name = f"Two Product Catalog {uuid4().hex[:8]}"
    products = [
        {"productName": "Caramel Popcorn", "price": 10.0},
        {"productName": "Cheese Popcorn", "price": 15.0},
    ]
    catalogs = CatalogsPage(owner_page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    catalogs.create_catalog(catalog_name, products)
    catalogs.view_catalog(catalog_name)

    owner_page.get_by_role("button", name="Create Campaign", exact=True).first.click()
    owner_page.wait_for_url("**/create-campaign**", timeout=10_000)
    OrderPage(owner_page).wait_for_loading()

    # Ensure the intended profile is selected (native select with PROFILE#id values).
    profile_select = owner_page.get_by_label("Select Profile", exact=True)
    expect(profile_select).to_be_visible(timeout=10_000)
    profile_values = profile_select.locator("option").evaluate_all("opts => opts.map(o => o.value)")
    bare_id = profile_id.split("#", 1)[-1]
    candidates = {profile_id, f"PROFILE#{bare_id}"}
    profile_value = next(
        (v for v in profile_values if v and (v in candidates or v.endswith(f"#{bare_id}"))),
        None,
    )
    assert profile_value, f"Profile option for {profile_id!r} not found; available values: {profile_values}"
    profile_select.select_option(value=profile_value)

    campaign_name = f"Two Product Campaign {uuid4().hex[:8]}"
    owner_page.get_by_label("Campaign Name").fill(campaign_name)
    owner_page.get_by_role("button", name="Create Campaign", exact=True).click()
    owner_page.wait_for_url("**/campaigns/**", timeout=15_000)
    OrderPage(owner_page).wait_for_loading()

    profile_id, campaign_id = _extract_profile_and_campaign_ids(owner_page.url)
    order_page = OrderPage(owner_page)
    order_page.goto(profile_id, campaign_id)
    return order_page, profile_id, campaign_id


def _submit_order_first_product(order_page: OrderPage, customer_name: str, qty: str) -> None:
    """Delegate to the public POM method that picks the first available product.

    Args:
        order_page: :class:`OrderPage` current on the orders list.
        customer_name: Customer full name to enter.
        qty: Quantity string for the single line item.
    """
    order_page.create_order_first_product(customer_name, int(qty))


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.slow
def test_create_order(
    owner_page: Page,
    _module_state: dict[str, str],
    ensure_owner_profile: str,
    ensure_owner_catalog: None,
) -> None:
    """Create an order for Jane Smith with 2 units of the first available product.

    Verifies that after submitting the order editor the app returns to the
    orders list and *Jane Smith* is visible as a table entry — confirming the
    order was persisted and the UI reflects it.

    Stores ``profile_id``, ``campaign_id``, and ``customer_name`` in
    ``_module_state`` for use by ``test_order_appears_in_list``.
    """
    order_page, profile_id, campaign_id = _navigate_to_orders(owner_page, ensure_owner_profile)
    _submit_order_first_product(order_page, _CUSTOMER_NAME, _ORDER_QTY)
    assert order_page.has_order(_CUSTOMER_NAME), f"'{_CUSTOMER_NAME}' must appear in the orders table after creation"
    _module_state["profile_id"] = profile_id
    _module_state["campaign_id"] = campaign_id
    _module_state["customer_name"] = _CUSTOMER_NAME


@pytest.mark.smoke
@pytest.mark.slow
def test_full_form_order_lifecycle_with_money(
    owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None
) -> None:
    """Create a full order with a custom payment method and verify money math end-to-end.

    Seeds a dedicated two-product catalog/campaign so the test is not coupled to
    an arbitrary existing campaign.  It creates a uniquely named custom payment
    method, selects it for the order, asserts per-row subtotals and the editor
    total, changes a quantity and verifies the subtotal/total update, submits,
    checks the orders-list total, confirms the payment method persists on the
    edit page, and verifies the campaign summary *Total Sales* tile.
    """
    payment_method_name = f"Custom Pay {uuid4().hex[:8]}"
    payment_page = PaymentPage(owner_page)
    payment_page.goto()

    try:
        payment_page.add_payment_method(payment_method_name)

        order_page, profile_id, campaign_id = _create_two_product_campaign(owner_page, ensure_owner_profile)

        # Capture baseline Total Sales so the assertion is isolated from prior orders.
        baseline_text = order_page.get_summary_total_sales()
        baseline_cents = int(parse_currency(baseline_text or "$0.00") * 100)

        customer_name = f"Full Form Customer {uuid4().hex[:8]}"
        phone = "5559876543"
        address = {
            "street": "123 Kernel Lane",
            "city": "Austin",
            "state": "TX",
            "zip": "78701",
        }
        notes = "Deliver to front porch. Leave behind the planter."

        order_page._new_order_button().click()
        order_page.wait_for_loading()

        order_page.fill_full_order_form(
            customer_name=customer_name,
            phone=phone,
            items=[
                {"product_name": "Caramel Popcorn", "quantity": 2},
                {"product_name": "Cheese Popcorn", "quantity": 3},
            ],
            address=address,
            payment_method=payment_method_name,
            notes=notes,
        )

        # Read displayed prices and assert initial subtotals/total match quantity * price.
        price_0_text = order_page.get_line_item_price(0)
        price_1_text = order_page.get_line_item_price(1)
        price_0_cents = int(parse_currency(price_0_text) * 100)
        price_1_cents = int(parse_currency(price_1_text) * 100)

        assert_currency(order_page.get_line_item_subtotal(0), price_0_cents * 2)
        assert_currency(order_page.get_line_item_subtotal(1), price_1_cents * 3)

        initial_total_cents = price_0_cents * 2 + price_1_cents * 3
        assert_currency(order_page.get_editor_total(), initial_total_cents)

        # Change an existing quantity and verify the subtotal/total update.
        order_page._set_line_item_quantity(1, "1")
        updated_subtotal_1_cents = price_1_cents * 1
        assert_currency(order_page.get_line_item_subtotal(1), updated_subtotal_1_cents)
        updated_total_cents = price_0_cents * 2 + updated_subtotal_1_cents
        assert_currency(order_page.get_editor_total(), updated_total_cents)

        # Submit and verify the orders list shows the expected total.
        order_page._create_order_button().click()
        owner_page.wait_for_url("**/orders", timeout=15_000)
        order_page.wait_for_loading()

        expect(owner_page.get_by_role("cell", name=customer_name).first).to_be_visible(timeout=10_000)
        list_total_text = order_page.get_list_total_for_customer(customer_name)
        assert_currency(list_total_text, updated_total_cents)

        # Verify the custom payment method persisted by opening the edit page.
        order_page.click_edit_order(customer_name)
        expect(owner_page.get_by_role("heading", name="Edit Order")).to_be_visible(timeout=10_000)
        persisted_payment = order_page.get_selected_payment_method()
        assert persisted_payment == payment_method_name, (
            f"Expected payment method '{payment_method_name}' to persist; got '{persisted_payment}'"
        )

        # Return to the orders page and verify the campaign summary reflects the order.
        order_page.goto(profile_id, campaign_id)
        summary_total_text = order_page.get_summary_total_sales()
        assert_currency(summary_total_text, baseline_cents + updated_total_cents)
    finally:
        payment_page.goto()
        if payment_page.has_payment_method(payment_method_name):
            payment_page.delete_payment_method(payment_method_name)


@pytest.mark.smoke
@pytest.mark.slow
def test_create_order_without_phone(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    """Create an order with a blank phone number and verify it is accepted."""
    order_page, _profile_id, _campaign_id = _navigate_to_orders(owner_page, ensure_owner_profile)
    customer_name = "No Phone Customer"
    order_page.create_order_first_product(customer_name, 1, phone=None)
    assert order_page.has_order(customer_name), (
        f"'{customer_name}' must appear in the orders table when no phone is provided"
    )


@pytest.mark.smoke
@pytest.mark.slow
def test_invalid_phone_preserves_form(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    """Submit with an invalid phone and verify the error appears without losing data."""
    order_page, _profile_id, _campaign_id = _navigate_to_orders(owner_page, ensure_owner_profile)
    customer_name = "Bad Phone Customer"
    order_page.submit_order_with_invalid_phone(customer_name, "123-invalid")

    assert "Phone number must be a valid 10-digit US number" in order_page.get_visible_alert_text()
    expect(owner_page.get_by_label("Customer Name")).to_have_value(customer_name)
    expect(owner_page).to_have_url(re.compile(r"/orders/new$"), timeout=10_000)


@pytest.mark.smoke
@pytest.mark.slow
def test_order_appears_in_list(owner_page: Page, _module_state: dict[str, str], ensure_owner_profile: str) -> None:
    """Verify the order created by test_create_order persists in the orders list.

    Navigates directly to the campaign stored in ``_module_state`` (set by
    ``test_create_order``) rather than guessing the first campaign in the UI,
    which guards against orphaned campaigns from previous runs giving false
    results.  Skips cleanly when ``_module_state`` keys are missing so the
    test suite does not fail when run in isolation.

    Uses a fresh ``owner_page`` fixture (new browser context) to confirm that
    the DynamoDB-backed order record survives a full page reload.
    """
    campaign_id = _module_state.get("campaign_id", "")
    profile_id = _module_state.get("profile_id", "")
    if not campaign_id or not profile_id:
        pytest.skip("campaign_id/profile_id not set — ensure test_create_order ran first")

    customer_name = _module_state.get("customer_name", _CUSTOMER_NAME)
    order_page = OrderPage(owner_page)
    order_page.goto(profile_id, campaign_id)

    cell = owner_page.get_by_role("cell", name=customer_name)
    expect(cell.first).to_be_visible(timeout=10_000)
    assert order_page.has_order(customer_name), (
        f"'{customer_name}' must be visible in the orders table on a fresh page load"
    )


@pytest.mark.smoke
@pytest.mark.slow
def test_edit_order(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    """Create an order, edit it via the edit button, and verify the updated name.

    Creates a fresh *Edit Target Customer* order, clicks the first (edit) icon
    button on that row, changes the customer name to *Edited Customer*, submits
    with the *Update Order* button, and asserts the new name appears in the
    orders list.

    Args:
        owner_page: Authenticated Playwright page for the owner.
        ensure_owner_profile: Session fixture ensuring at least one profile exists.
    """
    order_page, _profile_id, _campaign_id = _navigate_to_orders(owner_page, ensure_owner_profile)
    order_page.create_order_first_product("Edit Target Customer", 1)
    assert order_page.has_order("Edit Target Customer"), (
        "'Edit Target Customer' must appear before attempting to edit it"
    )

    order_page.click_edit_order("Edit Target Customer")
    owner_page.wait_for_url("**/orders/**/edit", timeout=10_000)

    heading = owner_page.get_by_role("heading", name="Edit Order")
    expect(heading.first).to_be_visible(timeout=10_000)

    owner_page.get_by_label("Customer Name").fill("Edited Customer")
    owner_page.get_by_role("button", name="Update Order").click()
    owner_page.wait_for_url("**/orders", timeout=15_000)
    order_page.wait_for_loading()

    assert order_page.has_order("Edited Customer"), "'Edited Customer' must appear in the orders table after editing"


@pytest.mark.smoke
@pytest.mark.slow
def test_delete_order(owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None) -> None:
    """Create an order, delete it via the delete button, and verify it disappears.

    Creates a fresh *Delete Target Customer* order, opens the MUI ``ConfirmDialog``
    before clicking the second (delete) icon button on that row,
    and asserts the customer name is no longer visible in the orders table.

    Args:
        owner_page: Authenticated Playwright page for the owner.
        ensure_owner_profile: Session fixture ensuring at least one profile exists.
    """
    order_page, _profile_id, _campaign_id = _navigate_to_orders(owner_page, ensure_owner_profile)
    order_page.create_order_first_product("Delete Target Customer", 1)
    assert order_page.has_order("Delete Target Customer"), (
        "'Delete Target Customer' must appear before attempting to delete it"
    )

    dialog = order_page.open_delete_order_dialog("Delete Target Customer")
    order_page.confirm_delete_order_dialog(dialog, expect_status=200)
    expect(dialog).to_be_hidden(timeout=15_000)

    cell = owner_page.get_by_role("cell", name="Delete Target Customer")
    expect(cell.first).to_be_hidden(timeout=10_000)
    assert not order_page.has_order("Delete Target Customer"), (
        "'Delete Target Customer' must not appear in the orders table after deletion"
    )


# ---------------------------------------------------------------------------
# Phase 8 order editor workflows
# ---------------------------------------------------------------------------

_QR_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "payment_qr.png"


def _post_json(
    page: Page,
    path: str,
    body: dict[str, Any],
    expected: tuple[int, ...] = (200, 201),
) -> dict[str, Any]:
    status, payload = browser_api_fetch(page, "POST", path, body)
    assert status in expected, f"POST {path} failed ({status}): {payload}"
    assert isinstance(payload, dict), payload
    return payload


def _seed_unit_and_joined_scout(
    page: Page,
    tracker: CleanupTracker,
    run: str,
    products: list[tuple[str, int]],
) -> dict[str, Any]:
    cat = _post_json(
        page,
        "/api/v1/catalogs",
        {
            "catalogName": f"Phase8 Order Catalog {run}",
            "products": [
                {"productName": name, "priceCents": cents, "sortOrder": idx + 1}
                for idx, (name, cents) in enumerate(products)
            ],
        },
    )
    catalog_id = tracker.track_catalog(str(cat["catalogId"]))
    by_name = {str(p["productName"]): str(p["productId"]) for p in cat["products"]}

    unit_num = (int(run[:6], 16) % 800_000) + 100_000
    unit = _post_json(
        page,
        "/api/v1/units",
        {
            "unitType": "Pack",
            "unitNumber": unit_num,
            "city": f"OrderCity{run}",
            "state": "CO",
            "timezone": "America/Denver",
        },
    )
    unit_id = tracker.track_unit(str(unit["unitId"]))

    uc = _post_json(
        page,
        f"/api/v1/units/{seg(unit_id)}/campaigns",
        {"campaignName": f"Phase8 Order UC {run}", "campaignYear": 2026, "catalogId": catalog_id},
    )
    uc_id = tracker.track_unit_campaign(str(uc["unitCampaignId"]))

    prof = _post_json(page, "/api/v1/profiles", {"sellerName": f"Order Scout {run}"})
    owner_acct = str(prof["ownerAccountId"]) if prof.get("ownerAccountId") else None
    profile_id = tracker.track_profile(str(prof["profileId"]), owner_acct)
    joined = _post_json(
        page,
        "/api/v1/units/join",
        {"joinCode": str(uc["joinCode"]), "profileId": profile_id},
    )
    return {
        "catalog_id": catalog_id,
        "unit_id": unit_id,
        "uc_id": uc_id,
        "profile_id": profile_id,
        "scout_cid": str(joined["campaignId"]),
        "product_ids": by_name,
    }


def _upload_profile_qr_method(page: Page, method_name: str) -> None:
    assert _QR_FIXTURE_PATH.is_file(), f"Missing QR fixture: {_QR_FIXTURE_PATH}"
    enc_name = urllib.parse.quote(method_name, safe="")
    create_status, create_body = browser_api_fetch(page, "POST", "/api/ui/payments/methods", {"name": method_name})
    assert create_status == 200, f"Payment method create failed ({create_status}): {create_body}"

    pre = _post_json(page, f"/api/v1/payments/methods/{enc_name}/qr-upload", {})
    s3_key = str(pre["s3Key"])
    bucket = os.environ.get("EXPORTS_BUCKET", "").strip() or resolve_exports_bucket()
    assert bucket, "Could not resolve exports bucket for QR fixture upload"
    region = os.getenv("AWS_REGION") or os.getenv("TEST_REGION") or "us-east-1"
    s3 = boto3.client("s3", region_name=region, **boto3_endpoint_kwargs())
    s3.put_object(Bucket=bucket, Key=s3_key, Body=_QR_FIXTURE_PATH.read_bytes(), ContentType="image/png")

    confirmed = _post_json(page, f"/api/v1/payments/methods/{enc_name}/qr-confirm", {"s3Key": s3_key})
    assert str(confirmed.get("qrCodeUrl") or "").startswith(("http://", "https://")), confirmed


@pytest.mark.smoke
def test_phase8_order_editor_custody_default_partial_address_and_qr_preview(owner_page: Page) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid4().hex[:6]
        seed = _seed_unit_and_joined_scout(owner_page, tracker, run, [("Butter", 2000)])
        butter_id = seed["product_ids"]["Butter"]
        uc_id, profile_id, scout_cid = seed["uc_id"], seed["profile_id"], seed["scout_cid"]

        rec = _post_json(
            owner_page,
            f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/receipts",
            {"productId": butter_id, "quantity": 5, "expectedVersion": 0},
        )
        issue_status, issue_body = browser_api_fetch(
            owner_page,
            "POST",
            f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/custody/issue",
            {
                "profileId": profile_id,
                "productId": butter_id,
                "quantity": 2,
                "expectedBalanceVersion": int(rec["balance"]["version"]),
                "expectedCustodyVersion": 0,
            },
        )
        assert issue_status == 201, f"Custody issue failed ({issue_status}): {issue_body}"

        pm_name = f"VenmoQR{run}"
        _upload_profile_qr_method(owner_page, pm_name)

        order_page = OrderPage(owner_page)
        order_page.goto_new_order(profile_id, scout_cid)

        toggle = order_page.custody_toggle()
        expect(toggle).to_be_checked(timeout=10_000)
        expect(order_page.custody_toggle_label()).to_have_text("Consume With Scout custody stock")
        expect(order_page.custody_card()).to_contain_text("Butter: 2")

        violations = run_axe_aaa(
            owner_page,
            selector='#kw-order-editor-page .kw-paper:has([data-testid="consume-scout-custody-toggle"])',
        )
        assert not violations, f"Axe AAA violations on custody editor card: {violations}"

        qr_dialog = order_page.open_payment_qr_preview(pm_name)
        order_page.payment_qr_image_matches_option_url(pm_name)
        order_page.wait_for_payment_qr_image_loaded()
        qr_violations = run_axe_aaa(owner_page, selector="#kw-order-payment-qr-dialog")
        assert not qr_violations, f"Axe AAA violations on order QR preview dialog: {qr_violations}"
        expect(qr_dialog).to_be_visible()
        order_page.close_payment_qr_preview()

        order_page.create_partial_address_order(
            customer_name="Partial Street Buyer",
            product_id=butter_id,
            quantity=1,
            address={"street": "77 Custody Way"},
            payment_method=pm_name,
            consume_scout_custody=True,
        )

        status, orders_body = browser_api_fetch(owner_page, "GET", f"/api/v1/campaigns/{seg(scout_cid)}/orders")
        assert status == 200, orders_body
        created = next(o for o in orders_body["orders"] if o["customerName"] == "Partial Street Buyer")
        assert created.get("customerAddress") == {"street": "77 Custody Way"}, created.get("customerAddress")
        assert int(created["lineItems"][0]["fulfilledQuantity"]) == 1

        inv_status, inv_body = browser_api_fetch(owner_page, "GET", f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}")
        assert inv_status == 200, inv_body
        butter_custody = next(row for row in inv_body["custodyBalances"] if str(row["productId"]) == butter_id)
        assert int(butter_custody["withScoutQty"]) == 1
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase8_order_editor_locked_lines_and_delete_blocked(owner_page: Page) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid4().hex[:6]
        seed = _seed_unit_and_joined_scout(
            owner_page,
            tracker,
            run,
            [("Caramel", 3000), ("Butter", 2000)],
        )
        caramel_id = seed["product_ids"]["Caramel"]
        butter_id = seed["product_ids"]["Butter"]
        unit_id, uc_id, profile_id, scout_cid = (
            seed["unit_id"],
            seed["uc_id"],
            seed["profile_id"],
            seed["scout_cid"],
        )

        for pid in (caramel_id, butter_id):
            _post_json(
                owner_page,
                f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/receipts",
                {"productId": pid, "quantity": 20, "expectedVersion": 0},
            )

        customer_name = f"Locked Buyer {run}"
        created = _post_json(
            owner_page,
            f"/api/v1/campaigns/{seg(scout_cid)}/orders",
            {
                "customerName": customer_name,
                "orderDate": "2026-10-15",
                "paymentMethod": "Cash",
                "lineItems": [
                    {"productId": caramel_id, "quantity": 3},
                    {"productId": butter_id, "quantity": 2},
                ],
            },
        )
        order_id = str(created["orderId"])
        line_by_product = {str(line["productId"]): str(line["lineItemId"]) for line in created["lineItems"]}
        caramel_lid = line_by_product[caramel_id]
        butter_lid = line_by_product[butter_id]

        inv = InventoryPage(owner_page)
        inv.goto_uc_tab(unit_id, uc_id, "orders")
        inv.fulfill_order_line(order_id, caramel_lid, source="KERNEL_STOCK", quantity=2)

        order_page = OrderPage(owner_page)
        order_page.goto_edit_order(profile_id, scout_cid, order_id)

        expect(order_page.locked_line_rows()).to_have_count(1)
        caramel_row = order_page.line_row_by_id(caramel_lid)
        expect(caramel_row).to_have_attribute("data-locked-line", "true")
        expect(order_page.line_product_select(caramel_lid)).to_be_disabled()
        companion = order_page.line_hidden_product_input(caramel_lid)
        expect(companion).to_have_count(1)
        expect(companion).to_be_attached()
        expect(companion).to_have_value(caramel_id)
        expect(order_page.line_quantity_input(caramel_lid)).to_have_value("3")
        expect(order_page.line_quantity_input(caramel_lid)).to_have_attribute("min", "2")
        expect(order_page.line_locked_caption(caramel_lid)).to_contain_text("2 fulfilled")
        expect(order_page.line_remove_button(caramel_lid)).to_be_disabled()

        butter_row = order_page.line_row_by_id(butter_lid)
        expect(butter_row).to_have_count(1)
        assert butter_row.get_attribute("data-locked-line") is None
        expect(order_page.line_product_select(butter_lid)).to_be_enabled()
        expect(order_page.line_hidden_product_input(butter_lid)).to_have_count(0)
        expect(order_page.line_remove_button(butter_lid)).to_be_enabled()

        del_status, del_body = browser_api_fetch(
            owner_page,
            "DELETE",
            f"/api/v1/campaigns/orders/{seg(order_id)}",
        )
        assert del_status == 409, f"Expected 409 blocking delete of fulfilled order, got {del_status}: {del_body}"
        assert "Cannot delete order" in str(del_body)

        order_page.goto(profile_id, scout_cid)
        dialog = order_page.open_delete_order_dialog(customer_name)
        order_page.confirm_delete_order_dialog(dialog, expect_status=409)
        dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(dialog).to_be_hidden(timeout=10_000)
        assert order_page.has_order(customer_name), "Order with fulfillments must survive blocked deletion"
    finally:
        tracker.teardown()
