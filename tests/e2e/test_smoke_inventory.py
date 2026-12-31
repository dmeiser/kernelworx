# cspell:ignore Broomfield kw
from __future__ import annotations

import json
import os
import re
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from boto3.dynamodb.conditions import Key
from playwright.sync_api import Page, Response, expect

from tests.e2e.floci_helpers import (
    CleanupTracker,
)
from tests.e2e.floci_helpers import (
    assert_uc_tab_path_and_no_history_cache as _assert_uc_tab_path_and_no_history_cache,
)
from tests.e2e.floci_helpers import browser_api_fetch as _browser_api_fetch
from tests.e2e.floci_helpers import ddb_table as _ddb_table
from tests.e2e.floci_helpers import run_axe_aaa as _run_axe_aaa
from tests.e2e.floci_helpers import seg as _seg
from tests.e2e.pages.inventory_page import UC_TABS, InventoryPage
from tests.e2e.pages.show_sell_page import ShowSellPage
from tests.e2e.pages.units_page import UnitsPage
from tests.e2e.ui_geometry import assert_buttons_have_spacing, assert_dialog_padding_clean

_BUTTER_PRICE_CENTS = 2000
_DENVER = ZoneInfo("America/Denver")
_BASE_TABS = ("stock", "show-sells", "custody", "orders", "credits", "movements")


def _bare(value: str) -> str:
    return str(value).split("#")[-1]


def _base_url() -> str:
    return os.environ.get("E2E_BASE_URL", "http://localhost:4173").rstrip("/")


def _api_post(
    page: Page,
    path: str,
    body: dict[str, Any],
    expected: tuple[int, ...] = (200, 201),
) -> dict[str, Any]:
    status, payload = _browser_api_fetch(page, "POST", path, body)
    assert status in expected, f"POST {path} failed ({status}): {payload}"
    assert isinstance(payload, dict), payload
    return payload


def _api_put(page: Page, path: str, body: dict[str, Any]) -> dict[str, Any]:
    status, payload = _browser_api_fetch(page, "PUT", path, body)
    assert status == 200, f"PUT {path} failed ({status}): {payload}"
    assert isinstance(payload, dict), payload
    return payload


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_input(dt_utc: datetime) -> str:
    return dt_utc.astimezone(_DENVER).strftime("%Y-%m-%dT%H:%M")


def _create_profile(page: Page, seller_name: str) -> dict[str, Any]:
    status, body = _browser_api_fetch(page, "POST", "/api/v1/profiles", {"sellerName": seller_name})
    assert status == 201, f"Profile creation failed ({status}): {body}"
    return dict(body)


def _create_butter_catalog(page: Page, run: str) -> tuple[str, str]:
    status, body = _browser_api_fetch(
        page,
        "POST",
        "/api/v1/catalogs",
        {
            "catalogName": f"E2E Phase4 Popcorn {run}",
            "products": [{"productName": "Butter", "priceCents": _BUTTER_PRICE_CENTS, "sortOrder": 1}],
        },
    )
    assert status == 201, f"Catalog creation failed ({status}): {body}"
    return str(body["catalogId"]), str(body["products"][0]["productId"])


def _create_unit_and_campaign(
    page: Page,
    city: str,
    catalog_id: str,
    campaign_name: str = "Fall 2026",
    campaign_year: int = 2026,
) -> tuple[str, str, str]:
    units = UnitsPage(page)
    units.goto_units()
    units.submit_create_unit("Pack", 3149, city, "CO")
    unit_id = units.open_unit_card(f"{city}, CO")
    uc_id = units.create_unit_campaign(campaign_name, campaign_year, catalog_id=catalog_id)
    units.open_unit_campaign(campaign_name, campaign_year)
    join_code = units.get_join_code()
    return unit_id, uc_id, join_code


def _join_scout(
    admin_page: Page,
    scout_page: Page,
    unit_id: str,
    uc_id: str,
    join_code: str,
    seller_name: str,
) -> tuple[str, str]:
    profile = _create_profile(scout_page, seller_name)
    profile_id = str(profile["profileId"])
    UnitsPage(scout_page).join_scout(join_code, profile_id=profile_id)
    status, body = _browser_api_fetch(
        admin_page,
        "GET",
        f"/api/v1/units/{_seg(unit_id)}/campaigns/{_seg(uc_id)}",
    )
    assert status == 200, f"Unit Campaign fetch failed ({status}): {body}"
    member = next(m for m in body["members"] if m["profileId"] == profile_id)
    return profile_id, str(member["campaignId"])


def _seed_open_allocation(
    uc_id: str,
    product_id: str,
    show_and_sell_id: str,
    remaining_qty: int,
) -> None:
    _ddb_table("unit_campaign_ledger").put_item(
        Item={
            "pk": uc_id if uc_id.startswith("UC#") else f"UC#{uc_id}",
            "sk": f"ALLOC#{product_id}#{show_and_sell_id}",
            "productId": product_id,
            "showAndSellId": show_and_sell_id,
            "status": "OPEN",
            "allocatedQty": remaining_qty,
            "soldQty": 0,
            "releasedQty": 0,
            "remainingQty": remaining_qty,
            "startAt": "2026-10-15T15:00:00Z",
            "endAt": "2026-10-15T18:00:00Z",
            "version": 1,
        }
    )


def _list_campaign_orders(page: Page, campaign_id: str) -> list[dict[str, Any]]:
    status, body = _browser_api_fetch(page, "GET", f"/api/v1/campaigns/{_seg(campaign_id)}/orders")
    assert status == 200, f"Order list failed ({status}): {body}"
    return list(body["orders"])


def _seed_unit_uc_api(
    page: Page,
    tracker: CleanupTracker,
    run: str,
    product_specs: list[tuple[str, int]],
) -> dict[str, Any]:
    cat = _api_post(
        page,
        "/api/v1/catalogs",
        {
            "catalogName": f"Phase8 Inv Catalog {run}",
            "products": [
                {"productName": name, "priceCents": cents, "sortOrder": idx + 1}
                for idx, (name, cents) in enumerate(product_specs)
            ],
        },
    )
    catalog_id = tracker.track_catalog(str(cat["catalogId"]))
    product_ids = {str(p["productName"]): str(p["productId"]) for p in cat["products"]}

    unit_num = (int(run[:6], 16) % 800_000) + 100_000
    unit = _api_post(
        page,
        "/api/v1/units",
        {
            "unitType": "Pack",
            "unitNumber": unit_num,
            "city": f"InvCity{run}",
            "state": "CO",
            "timezone": "America/Denver",
        },
    )
    unit_id = tracker.track_unit(str(unit["unitId"]))

    campaign_name = f"Phase8 Inv UC {run}"
    uc = _api_post(
        page,
        f"/api/v1/units/{_seg(unit_id)}/campaigns",
        {"campaignName": campaign_name, "campaignYear": 2026, "catalogId": catalog_id},
    )
    uc_id = tracker.track_unit_campaign(str(uc["unitCampaignId"]))
    return {
        "unit_id": unit_id,
        "uc_id": uc_id,
        "catalog_id": catalog_id,
        "product_ids": product_ids,
        "join_code": str(uc["joinCode"]),
        "campaign_name": campaign_name,
        "campaign_year": 2026,
    }


def _add_joined_scout_api(
    admin_page: Page,
    scout_page: Page,
    tracker: CleanupTracker,
    seed: dict[str, Any],
    seller_name: str,
) -> tuple[str, str]:
    prof = _api_post(scout_page, "/api/v1/profiles", {"sellerName": seller_name})
    profile_id = str(prof["profileId"])
    owner_acct = str(prof["ownerAccountId"]) if prof.get("ownerAccountId") else None
    tracker.track_profile(profile_id, owner_acct)
    joined = _api_post(
        scout_page,
        "/api/v1/units/join",
        {"joinCode": seed["join_code"], "profileId": profile_id},
    )
    return profile_id, str(joined["campaignId"])


def _balance_version(page: Page, uc_id: str, product_id: str) -> int:
    status, body = _browser_api_fetch(page, "GET", f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}")
    assert status == 200, body
    product = next(p for p in body["products"] if str(p["productId"]) == product_id)
    return int(product["version"])


def _close_dialog_via_cancel(page: Page, dialog_id: str) -> None:
    dialog = page.locator(f"#{dialog_id}")
    dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(dialog).to_be_hidden(timeout=10_000)


@pytest.mark.smoke
def test_ss_sm_03_inventory_receipt_trade_gift_audit(contributor_page: Page) -> None:
    run = uuid.uuid4().hex[:6]
    city = f"Wheat Ridge {run}"
    actor_email = os.environ["TEST_CONTRIBUTOR_EMAIL"]

    catalog_id, butter_id = _create_butter_catalog(contributor_page, run)
    unit_id, uc_id, _ = _create_unit_and_campaign(contributor_page, city, catalog_id)
    base_path = f"/units/{_seg(_bare(unit_id))}/campaigns/{_seg(_bare(uc_id))}"
    stock_path = f"{base_path}/stock"
    ful_path = f"{base_path}/orders"
    mov_path = f"{base_path}/movements"

    inv = InventoryPage(contributor_page)
    inv.goto_uc_campaign(unit_id, uc_id)
    _assert_uc_tab_path_and_no_history_cache(contributor_page, base_path)
    for key in _BASE_TABS:
        expect(inv.uc_tab(key)).to_be_visible(timeout=10_000)
        assert inv.uc_tab(key).get_attribute("data-nav") == f"{base_path}/{key}"
    expect(inv.we_owe_tab()).to_have_count(0)
    expect(inv.tab_button("Stock")).to_have_attribute("aria-selected", "true")

    inv.open_stock_tab()
    _assert_uc_tab_path_and_no_history_cache(contributor_page, stock_path)

    inv.record_receipt(butter_id, 2)
    assert inv.kernel_physical_qty(butter_id) == 2

    inv.record_adjustment(butter_id, 2, "Trade with Pack 7")
    assert inv.kernel_physical_qty(butter_id) == 4

    inv.record_adjustment(butter_id, -1, "Gift to troop")
    assert inv.kernel_physical_qty(butter_id) == 3
    assert inv.sellable_kernel_qty(butter_id) == 3
    assert inv.total_owned_qty(butter_id) == 3

    inv.open_movements_tab()
    _assert_uc_tab_path_and_no_history_cache(contributor_page, mov_path)
    movements = inv.get_movement_rows()
    assert len(movements) == 3
    assert movements[0]["movement"] == "Adjustment"
    assert movements[0]["product"] == "Butter"
    assert movements[0]["delta"] == "Physical -1"
    assert movements[0]["actor"] == actor_email
    assert movements[0]["reason"] == "Gift to troop"

    assert movements[1]["movement"] == "Adjustment"
    assert movements[1]["product"] == "Butter"
    assert movements[1]["delta"] == "Physical +2"
    assert movements[1]["actor"] == actor_email
    assert movements[1]["reason"] == "Trade with Pack 7"

    assert movements[2]["movement"] == "Receipt"
    assert movements[2]["product"] == "Butter"
    assert movements[2]["delta"] == "Physical +2"
    assert movements[2]["actor"] == actor_email
    delta_classes = inv.movement_delta_cell_classes()
    assert "kw-movement-delta--neg" in delta_classes[0]
    assert "kw-movement-delta--pos" in delta_classes[1]

    inv.open_fulfillment_tab()
    _assert_uc_tab_path_and_no_history_cache(contributor_page, ful_path)
    expect(
        inv.tab_panel().get_by_text("No individual Scout orders are linked to this Unit Campaign yet.", exact=True)
    ).to_be_visible(timeout=15_000)

    inv.open_stock_tab()
    _assert_uc_tab_path_and_no_history_cache(contributor_page, stock_path)

    # History stack top is now [base, stock, movements, orders, stock].
    contributor_page.go_back()
    inv.wait_for_fulfillment_loaded()
    expect(inv.tab_button("Order Fulfillment")).to_have_attribute("aria-selected", "true", timeout=10_000)
    _assert_uc_tab_path_and_no_history_cache(contributor_page, ful_path)

    contributor_page.go_back()
    inv.wait_for_tab_loaded("movements")
    expect(inv.uc_tab("movements")).to_have_attribute("aria-selected", "true", timeout=10_000)
    _assert_uc_tab_path_and_no_history_cache(contributor_page, mov_path)

    contributor_page.go_back()
    inv.wait_for_inventory_loaded()
    expect(inv.tab_button("Stock")).to_have_attribute("aria-selected", "true", timeout=10_000)
    _assert_uc_tab_path_and_no_history_cache(contributor_page, stock_path)

    contributor_page.go_forward()
    inv.wait_for_tab_loaded("movements")
    expect(inv.uc_tab("movements")).to_have_attribute("aria-selected", "true", timeout=10_000)
    _assert_uc_tab_path_and_no_history_cache(contributor_page, mov_path)

    contributor_page.go_forward()
    inv.wait_for_fulfillment_loaded()
    expect(inv.tab_button("Order Fulfillment")).to_have_attribute("aria-selected", "true", timeout=10_000)
    _assert_uc_tab_path_and_no_history_cache(contributor_page, ful_path)

    orders_status, orders_body = _browser_api_fetch(
        contributor_page,
        "GET",
        f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}/unit-orders",
    )
    assert orders_status == 200, orders_body
    assert orders_body["orders"] == []

    ledger_rows = _ddb_table("unit_campaign_ledger").query(
        KeyConditionExpression=Key("pk").eq(uc_id if uc_id.startswith("UC#") else f"UC#{uc_id}"),
        ConsistentRead=True,
    )["Items"]
    assert len(ledger_rows) == 4, ledger_rows
    assert sum(1 for row in ledger_rows if str(row["sk"]).startswith("BAL#")) == 1
    assert sum(1 for row in ledger_rows if str(row["sk"]).startswith("MOV#")) == 3
    assert all(not str(row["sk"]).startswith(("SALE#", "WE_OWE#", "CREDIT_SUMMARY#")) for row in ledger_rows)


@pytest.mark.smoke
def test_ss_sm_04_scout_custody_issue_sales_shortage_return(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    run = uuid.uuid4().hex[:6]
    city = f"Golden-{run}"

    catalog_id, butter_id = _create_butter_catalog(contributor_page, run)
    unit_id, uc_id, join_code = _create_unit_and_campaign(contributor_page, city, catalog_id)

    inv = InventoryPage(contributor_page)
    inv.goto_stock(unit_id, uc_id)
    inv.record_receipt(butter_id, 10)

    scout_pid, scout_cid = _join_scout(contributor_page, smoke_page, unit_id, uc_id, join_code, f"Avery-{run}")

    inv.issue_custody(butter_id, scout_pid, 4)
    assert inv.kernel_physical_qty(butter_id) == 6
    assert inv.with_scout_qty(butter_id) == 4
    assert inv.total_owned_qty(butter_id) == 10

    scout_inv = InventoryPage(smoke_page)
    scout_inv.goto_new_order(scout_pid, scout_cid)
    expect(scout_inv.custody_toggle()).to_be_visible(timeout=10_000)
    expect(scout_inv.custody_toggle()).to_be_checked()
    expect(scout_inv.custody_card()).to_contain_text("Butter: 4")
    scout_inv.create_door_to_door_order(
        customer_name="Custody Buyer One",
        product_id=butter_id,
        quantity=3,
        consume_scout_custody=True,
        expected_total_text="Total: $60.00",
    )
    expect(smoke_page.get_by_role("cell", name="Custody Buyer One", exact=True)).to_be_visible(timeout=10_000)
    expect(smoke_page.locator("#kw-orders-page")).to_contain_text("$60.00")

    orders_after_first = _list_campaign_orders(smoke_page, scout_cid)
    first_order = next(o for o in orders_after_first if o["customerName"] == "Custody Buyer One")
    assert first_order["totalAmountCents"] == 6000
    assert first_order["lineItems"][0]["quantity"] == 3
    assert first_order["lineItems"][0]["fulfilledQuantity"] == 3

    inv.goto_stock(unit_id, uc_id)
    assert inv.with_scout_qty(butter_id) == 1
    assert inv.kernel_physical_qty(butter_id) == 6

    scout_inv.goto_new_order(scout_pid, scout_cid)
    expect(scout_inv.custody_card()).to_contain_text("Butter: 1")
    scout_inv.create_door_to_door_order(
        customer_name="Custody Buyer Two",
        product_id=butter_id,
        quantity=2,
        consume_scout_custody=True,
        expected_total_text="Total: $40.00",
    )
    expect(smoke_page.get_by_role("cell", name="Custody Buyer Two", exact=True)).to_be_visible(timeout=10_000)
    expect(smoke_page.locator("#kw-orders-page")).to_contain_text("$40.00")

    orders_after_second = _list_campaign_orders(smoke_page, scout_cid)
    second_order = next(o for o in orders_after_second if o["customerName"] == "Custody Buyer Two")
    assert second_order["totalAmountCents"] == 4000
    assert second_order["lineItems"][0]["quantity"] == 2
    assert second_order["lineItems"][0]["fulfilledQuantity"] == 1
    total_cents = sum(int(o["totalAmountCents"]) for o in orders_after_second)
    total_fulfilled = sum(int(line["fulfilledQuantity"]) for o in orders_after_second for line in o["lineItems"])
    total_unfulfilled = sum(
        int(line["quantity"]) - int(line["fulfilledQuantity"]) for o in orders_after_second for line in o["lineItems"]
    )
    assert total_cents == 10_000
    assert total_fulfilled == 4
    assert total_unfulfilled == 1

    inv.goto_stock(unit_id, uc_id)
    assert inv.with_scout_qty(butter_id) == 0
    assert inv.kernel_physical_qty(butter_id) == 6

    inv.issue_custody(butter_id, scout_pid, 2)
    assert inv.kernel_physical_qty(butter_id) == 4
    assert inv.with_scout_qty(butter_id) == 2

    inv.return_custody(scout_pid, butter_id, quantity=1)
    assert inv.kernel_physical_qty(butter_id) == 5
    assert inv.with_scout_qty(butter_id) == 1
    assert inv.total_owned_qty(butter_id) == 6


@pytest.mark.smoke
def test_ss_sm_10_council_needs_side_by_side_and_order_fulfillment(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    run = uuid.uuid4().hex[:6]
    city = f"Broomfield-{run}"

    catalog_id, butter_id = _create_butter_catalog(contributor_page, run)
    unit_id, uc_id, join_code = _create_unit_and_campaign(contributor_page, city, catalog_id)
    scout_pid, scout_cid = _join_scout(contributor_page, smoke_page, unit_id, uc_id, join_code, f"Taylor-{run}")

    order_status, order_body = _browser_api_fetch(
        smoke_page,
        "POST",
        f"/api/v1/campaigns/{_seg(scout_cid)}/orders",
        {
            "customerName": "Hidden Buyer",
            "customerPhone": "3035550101",
            "paymentMethod": "Cash",
            "orderDate": "2026-10-01",
            "lineItems": [{"productId": butter_id, "quantity": 10}],
        },
    )
    assert order_status == 201, f"Order creation failed ({order_status}): {order_body}"
    order_id = str(order_body["orderId"])
    line_item_id = str(order_body["lineItems"][0]["lineItemId"])

    inv = InventoryPage(contributor_page)
    inv.goto_stock(unit_id, uc_id)
    inv.record_receipt(butter_id, 8)
    inv.issue_custody(butter_id, scout_pid, 2)
    _seed_open_allocation(uc_id, butter_id, "ss-1", 4)
    inv.adjust_council_on_order(butter_id, 3, "Initial Council on order delta")

    expect(inv.council_need_physical_locator(butter_id)).to_be_attached(timeout=15_000)
    expect(inv.council_need_after_assignments_locator(butter_id)).to_be_attached(timeout=15_000)
    assert inv.council_need_physical(butter_id) == 4
    assert inv.council_need_after_assignments(butter_id) == 8
    assert inv.council_on_order_qty(butter_id) == 3
    assert inv.with_scout_qty(butter_id) == 2
    assert inv.total_owned_qty(butter_id) == 8

    metrics = inv.get_position_metrics(butter_id)
    assert metrics["sellable"] == 6
    assert metrics["assigned_open"] == 4
    assert metrics["unassigned"] == 2
    assert metrics["unfulfilled_orders"] == 10

    inv.set_stock_expanded(True)
    expect(inv.page.get_by_test_id(f"kernel-physical-{_bare(butter_id)}")).to_be_visible()
    expect(inv.council_need_physical_locator(butter_id)).to_be_visible()

    inv.open_fulfillment_tab()
    dom_html = inv.tab_panel().inner_html()
    body_text = inv.tab_panel().inner_text()
    decoded_url = urllib.parse.unquote(contributor_page.url)
    for pii in ("Hidden Buyer", "3035550101", "303-555-0101", "(303) 555-0101"):
        assert pii not in dom_html
        assert pii not in body_text
    assert "totalAmountCents" not in dom_html and "totalAmountCents" not in body_text
    for prefix in ("ORDER#", "UC#", "UNIT#", "PROFILE#"):
        assert prefix not in body_text and prefix not in decoded_url
    assert inv.get_order_line_quantities(order_id, "Butter", product_id=butter_id) == {
        "ordered": 10,
        "fulfilled": 0,
        "remaining": 10,
    }

    inv.fulfill_order_line(order_id, line_item_id, source="KERNEL_STOCK", quantity=1)
    assert inv.get_order_line_quantities(order_id, "Butter", product_id=butter_id) == {
        "ordered": 10,
        "fulfilled": 1,
        "remaining": 9,
    }
    kernel_fulfillment_id = inv.find_fulfillment_id(order_id, source="KERNEL_STOCK")

    inv.open_stock_tab()
    assert inv.kernel_physical_qty(butter_id) == 5
    assert inv.council_need_physical(butter_id) == 4
    assert inv.council_need_after_assignments(butter_id) == 8
    assert inv.council_on_order_qty(butter_id) == 3

    inv.open_fulfillment_tab()
    inv.fulfill_order_line(order_id, line_item_id, source="COUNCIL_DIRECT", quantity=1)
    assert inv.get_order_line_quantities(order_id, "Butter", product_id=butter_id) == {
        "ordered": 10,
        "fulfilled": 2,
        "remaining": 8,
    }
    direct_fulfillment_id = inv.find_fulfillment_id(order_id, source="COUNCIL_DIRECT")
    expect(inv.fulfillment_row(order_id, direct_fulfillment_id)).to_contain_text("Council Direct")

    inv.open_stock_tab()
    assert inv.kernel_physical_qty(butter_id) == 5
    assert inv.council_need_physical(butter_id) == 3
    assert inv.council_need_after_assignments(butter_id) == 7
    assert inv.council_on_order_qty(butter_id) == 3

    inv.open_fulfillment_tab()
    inv.reverse_fulfillment(order_id, kernel_fulfillment_id, reason="Kernel return to unit stock")
    assert inv.get_order_line_quantities(order_id, "Butter", product_id=butter_id) == {
        "ordered": 10,
        "fulfilled": 1,
        "remaining": 9,
    }
    expect(contributor_page.get_by_test_id(f"reverse-btn-{kernel_fulfillment_id}")).to_have_count(0)
    expect(inv.order_article(order_id).get_by_text("Reversed", exact=True)).to_be_visible(timeout=10_000)

    inv.open_stock_tab()
    assert inv.kernel_physical_qty(butter_id) == 6
    assert inv.council_need_physical(butter_id) == 3
    assert inv.council_need_after_assignments(butter_id) == 7


@pytest.mark.smoke
def test_phase4_inventory_wcag_aaa_accessibility(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    run = uuid.uuid4().hex[:6]
    city = f"Boulder-{run}"

    catalog_id, butter_id = _create_butter_catalog(contributor_page, run)
    unit_id, uc_id, join_code = _create_unit_and_campaign(contributor_page, city, catalog_id)
    scout_pid, scout_cid = _join_scout(contributor_page, smoke_page, unit_id, uc_id, join_code, f"Morgan-{run}")

    inv = InventoryPage(contributor_page)
    inv.goto_stock(unit_id, uc_id)
    inv.record_receipt(butter_id, 8)
    inv.issue_custody(butter_id, scout_pid, 2)
    _seed_open_allocation(uc_id, butter_id, "ss-a11y", 3)
    inv.adjust_council_on_order(butter_id, 4)
    inv.record_adjustment(butter_id, -1, "Damaged box")

    order_status, order_body = _browser_api_fetch(
        smoke_page,
        "POST",
        f"/api/v1/campaigns/{_seg(scout_cid)}/orders",
        {
            "customerName": "Redacted Person",
            "customerPhone": "3035550199",
            "paymentMethod": "Cash",
            "orderDate": "2026-10-01",
            "lineItems": [{"productId": butter_id, "quantity": 5}],
        },
    )
    assert order_status == 201, f"Order creation failed ({order_status}): {order_body}"
    order_id = str(order_body["orderId"])
    line_item_id = str(order_body["lineItems"][0]["lineItemId"])

    inv.goto_uc_tab(unit_id, uc_id, "orders")
    inv.fulfill_order_line(order_id, line_item_id, source="KERNEL_STOCK", quantity=1)
    inv.fulfill_order_line(order_id, line_item_id, source="COUNCIL_DIRECT", quantity=1)

    failures: dict[str, list[dict[str, Any]]] = {}

    def _audit(label: str, target_page: Page, selector: str | None = None) -> None:
        violations = _run_axe_aaa(target_page, selector=selector)
        if violations:
            failures[label] = violations

    inv.goto_uc_campaign(unit_id, uc_id)
    _audit(f"/units/{unit_id}/campaigns/{uc_id} (default stock)", contributor_page)

    for tab_key in _BASE_TABS:
        inv.open_uc_tab(tab_key)
        expected_path = f"/units/{_bare(unit_id)}/campaigns/{_bare(uc_id)}/{tab_key}"
        _assert_uc_tab_path_and_no_history_cache(contributor_page, expected_path)
        _audit(f"{expected_path} ({tab_key})", contributor_page)

    inv.goto_uc_tab(unit_id, uc_id, "we-owe")
    _audit(f"/units/{unit_id}/campaigns/{uc_id}/we-owe", contributor_page)

    inv.goto_uc_tab(unit_id, uc_id, "stock")
    for kind in ("receipt", "adjust", "on-order"):
        dialog = inv.open_stock_dialog(kind, butter_id)
        dialog_id = dialog.get_attribute("id") or ""
        _audit(f"stock {kind} modal", contributor_page, selector=f"#{dialog_id}")
        _close_dialog_via_cancel(contributor_page, dialog_id)

    inv.goto_uc_tab(unit_id, uc_id, "custody")
    inv.open_custody_issue_dialog()
    _audit("custody issue modal", contributor_page, selector="#kw-issue-custody-dialog")
    _close_dialog_via_cancel(contributor_page, "kw-issue-custody-dialog")

    inv.goto_uc_tab(unit_id, uc_id, "orders")
    inv.open_fulfill_dialog(order_id, line_item_id)
    _audit("fulfill line modal", contributor_page, selector="#kw-fulfill-line-dialog")
    _close_dialog_via_cancel(contributor_page, "kw-fulfill-line-dialog")

    kernel_id = inv.find_fulfillment_id(order_id, source="KERNEL_STOCK")
    inv.open_reverse_dialog(order_id, kernel_id)
    _audit("reverse fulfillment modal", contributor_page, selector="#kw-reverse-fulfillment-dialog")
    _close_dialog_via_cancel(contributor_page, "kw-reverse-fulfillment-dialog")

    scout_inv = InventoryPage(smoke_page)
    scout_inv.goto_new_order(scout_pid, scout_cid)
    expect(scout_inv.custody_toggle()).to_be_visible(timeout=10_000)
    expect(scout_inv.custody_card()).to_contain_text("Butter: 2")
    _audit(
        "order editor (consume scout custody card)",
        smoke_page,
        selector='#kw-order-editor-page .kw-paper:has([data-testid="consume-scout-custody-toggle"])',
    )

    assert not failures, f"WCAG AAA axe violations detected: {json.dumps(failures, indent=2)}"


@pytest.mark.smoke
def test_phase8_uc_legacy_urls_replace_state_to_clean_tabs(contributor_page: Page) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        seed = _seed_unit_uc_api(contributor_page, tracker, run, [("Butter", _BUTTER_PRICE_CENTS)])
        unit_id, uc_id = _bare(seed["unit_id"]), _bare(seed["uc_id"])
        uc_base = f"/units/{unit_id}/campaigns/{uc_id}"

        query_cases = [
            ("tab=stock", f"{uc_base}/stock", "stock"),
            ("tab=inventory", f"{uc_base}/stock", "stock"),
            ("tab=fulfillment", f"{uc_base}/orders", "orders"),
            ("tab=custody", f"{uc_base}/custody", "custody"),
            ("tab=credits", f"{uc_base}/credits", "credits"),
            ("tab=movements", f"{uc_base}/movements", "movements"),
            ("tab=showSells", f"{uc_base}/show-sells", "show-sells"),
            ("tab=weOwe", f"{uc_base}/we-owe", "we-owe"),
        ]
        segment_cases = [
            (f"{uc_base}/inventory", f"{uc_base}/stock", "stock"),
            (f"{uc_base}/inventory?foo=bar", f"{uc_base}/stock", "stock"),
            (f"{uc_base}/fulfillment", f"{uc_base}/orders", "orders"),
            (f"{uc_base}/fulfillment?keep=1", f"{uc_base}/orders", "orders"),
            (f"/units/UNIT%23{unit_id}/campaigns/UC%23{uc_id}/inventory", f"{uc_base}/stock", "stock"),
        ]
        special_cases = [
            (f"{uc_base}/overview", f"/units/{unit_id}/campaigns", "unit-campaigns"),
            (f"{uc_base}?tab=overview", f"/units/{unit_id}/campaigns", "unit-campaigns"),
            (f"{uc_base}/reports", f"/campaign-reports/unit/{unit_id}/{uc_id}", "campaign-reports-hub"),
            (f"{uc_base}?tab=reports", f"/campaign-reports/unit/{unit_id}/{uc_id}", "campaign-reports-hub"),
        ]

        UnitsPage(contributor_page).goto_units()
        inv = InventoryPage(contributor_page)

        # Full browser loads for legacy ?tab= and segment URLs.
        for legacy, expected_path, tab_key in (
            (f"{uc_base}?tab=inventory", f"{uc_base}/stock", "stock"),
            (f"{uc_base}/inventory?foo=bar", f"{uc_base}/stock", "stock"),
        ):
            contributor_page.goto(f"{_base_url()}{legacy}", wait_until="domcontentloaded")
            contributor_page.wait_for_url(
                lambda u, target=expected_path: urllib.parse.urlsplit(u).path == target,
                timeout=15_000,
            )
            inv.wait_for_tab_loaded(tab_key)
            assert contributor_page.evaluate("() => window.location.search") == ""
            assert contributor_page.evaluate("() => window.location.hash") == ""
            inv.assert_clean_url(expected_path)

        def push_and_assert_clean_replace(legacy: str, expected_path: str, marker: str) -> None:
            history_len_after_push = contributor_page.evaluate(
                """(legacyPath) => {
                    window.history.pushState({ legacyProbe: true }, '', legacyPath);
                    const len = window.history.length;
                    window.dispatchEvent(new PopStateEvent('popstate'));
                    return len;
                }""",
                legacy,
            )
            contributor_page.wait_for_url(
                lambda u: urllib.parse.urlsplit(u).path == expected_path,
                timeout=15_000,
            )
            if marker in UC_TABS:
                inv.wait_for_tab_loaded(marker)
            elif marker == "unit-campaigns":
                expect(contributor_page.locator("#kw-unit-detail-root")).to_be_visible(timeout=15_000)
                expect(contributor_page.locator("#kw-unit-tab-campaigns")).to_have_attribute(
                    "aria-selected", "true", timeout=15_000
                )
                expect(contributor_page.locator("#kw-unit-campaigns-heading")).to_be_visible(timeout=15_000)
                UnitsPage(contributor_page).wait_for_settled()
            else:
                expect(contributor_page.locator("#kw-campaign-reports-hub")).to_be_visible(timeout=15_000)
                UnitsPage(contributor_page).wait_for_settled()

            parts = urllib.parse.urlsplit(contributor_page.url)
            assert parts.path == expected_path and parts.query == "" and parts.fragment == ""
            assert "%23" not in contributor_page.url.lower()
            assert contributor_page.evaluate("() => window.location.search") == ""
            assert contributor_page.evaluate("() => window.history.length") == history_len_after_push
            assert contributor_page.evaluate("() => Object.keys(window.history.state || {}).length") == 0

        for query, expected_path, tab_key in query_cases:
            push_and_assert_clean_replace(f"{uc_base}?{query}", expected_path, tab_key)
        for legacy, expected_path, tab_key in segment_cases:
            push_and_assert_clean_replace(legacy, expected_path, tab_key)
        for legacy, expected_path, marker in special_cases:
            push_and_assert_clean_replace(legacy, expected_path, marker)

        inv.goto_uc_tab(seed["unit_id"], seed["uc_id"], "stock")
        for tab_key in UC_TABS:
            tab_loc = inv.uc_tab(tab_key)
            if tab_loc.count() > 0:
                assert tab_loc.get_attribute("data-nav") == f"{uc_base}/{tab_key}"
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase8_stock_switch_modals_and_inline_errors(contributor_page: Page) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        seed = _seed_unit_uc_api(contributor_page, tracker, run, [("Butter", _BUTTER_PRICE_CENTS)])
        unit_id, uc_id = seed["unit_id"], seed["uc_id"]
        butter_id = seed["product_ids"]["Butter"]
        bare_butter = _bare(butter_id)

        inv = InventoryPage(contributor_page)
        inv.goto_stock(unit_id, uc_id)

        switch = inv.stock_show_all_switch()
        expect(switch).to_have_attribute("role", "switch")
        expect(switch).not_to_be_checked()
        expect(inv.stock_table()).not_to_have_class(re.compile(r"kw-stock-table--expanded"))
        expect(contributor_page.get_by_test_id(f"on-hand-{bare_butter}")).to_be_visible()
        expect(contributor_page.get_by_test_id(f"compact-council-need-{bare_butter}")).to_be_visible()
        expect(contributor_page.get_by_test_id(f"kernel-physical-{bare_butter}")).not_to_be_visible()

        inv.set_stock_expanded(True)
        expect(switch).to_be_checked()
        expect(contributor_page.get_by_test_id(f"kernel-physical-{bare_butter}")).to_be_visible()
        expect(contributor_page.get_by_test_id(f"council-on-order-{bare_butter}")).to_be_visible()
        expanded_violations = _run_axe_aaa(contributor_page, selector='section[aria-labelledby="kw-stock-heading"]')
        assert not expanded_violations, f"Axe AAA violations on expanded stock table: {expanded_violations}"

        inv.set_stock_expanded(False)
        expect(contributor_page.get_by_test_id(f"kernel-physical-{bare_butter}")).not_to_be_visible()

        inv.record_receipt(butter_id, 10, "Initial stock receipt")
        assert inv.kernel_physical_qty(butter_id) == 10
        assert inv.on_hand_qty(butter_id) == 10

        inv.record_adjustment(butter_id, 2, "Pack trade in")
        assert inv.kernel_physical_qty(butter_id) == 12

        inv.adjust_council_on_order(butter_id, 6, "Council order placed")
        assert inv.council_on_order_qty(butter_id) == 6

        on_order_dialog = inv.open_stock_dialog("on-order", butter_id)
        assert_dialog_padding_clean(contributor_page, on_order_dialog, "Council on-order dialog")
        expect(on_order_dialog.locator("[data-stock-dialog-current]")).to_have_text("6")
        expect(on_order_dialog.locator("#kw-stock-on-order-delta")).to_have_value("")
        on_order_dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(on_order_dialog).to_be_hidden(timeout=10_000)

        adjust_dialog = inv.open_stock_dialog("adjust", butter_id)
        assert_dialog_padding_clean(contributor_page, adjust_dialog, "Adjust stock dialog")
        adjust_dialog.locator("#kw-stock-adjust-delta").fill("0")
        adjust_dialog.locator("#kw-stock-adjust-reason").fill("Zero delta rejected probe")
        inv.submit_stock_dialog("adjust", butter_id, expect_status=422)
        expect(adjust_dialog.locator("#kw-stock-adjust-delta")).to_have_value("0")
        expect(adjust_dialog.locator("#kw-stock-adjust-reason")).to_have_value("Zero delta rejected probe")
        expect(inv.stock_error_slot("adjust").get_by_role("alert")).to_contain_text("quantityDelta")
        adjust_dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(adjust_dialog).to_be_hidden(timeout=10_000)
        assert inv.kernel_physical_qty(butter_id) == 12

        oo_dialog = inv.open_stock_dialog("on-order", butter_id)
        oo_dialog.locator("#kw-stock-on-order-delta").fill("-99")
        inv.submit_stock_dialog("on-order", butter_id, expect_status=409)
        expect(oo_dialog.locator("#kw-stock-on-order-delta")).to_have_value("-99")
        expect(inv.stock_error_slot("on-order").get_by_role("alert")).to_contain_text(
            "Council on order quantity cannot go below zero"
        )
        oo_dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(oo_dialog).to_be_hidden(timeout=10_000)
        assert inv.council_on_order_qty(butter_id) == 6
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase8_unassigned_stock_guard_custody_and_fulfill(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        seed = _seed_unit_uc_api(contributor_page, tracker, run, [("Butter", _BUTTER_PRICE_CENTS)])
        unit_id, uc_id = seed["unit_id"], seed["uc_id"]
        butter_id = seed["product_ids"]["Butter"]
        scout_pid, scout_cid = _add_joined_scout_api(contributor_page, smoke_page, tracker, seed, f"GuardScout-{run}")

        _api_post(
            contributor_page,
            f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}/receipts",
            {"productId": butter_id, "quantity": 10, "expectedVersion": 0},
        )
        _seed_open_allocation(uc_id, butter_id, f"guard-ss-{run}", 8)

        inv = InventoryPage(contributor_page)
        inv.goto_stock(unit_id, uc_id)
        assert_buttons_have_spacing(contributor_page, "Unit Campaign Stock tab")
        receipt_dialog = inv.open_stock_dialog("receipt", butter_id)
        assert_dialog_padding_clean(contributor_page, receipt_dialog, "Record receipt dialog")
        receipt_dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(receipt_dialog).to_be_hidden(timeout=10_000)
        metrics = inv.get_position_metrics(butter_id)
        assert metrics["kernel_physical"] == 10 and metrics["unassigned"] == 2 and metrics["assigned_open"] == 8

        inv.issue_custody(butter_id, scout_pid, 5, reason="Over unassigned probe", expect_status=409)
        issue_dialog = inv.issue_custody_dialog()
        assert_dialog_padding_clean(contributor_page, issue_dialog, "Issue custody dialog")
        expect(issue_dialog.locator("#kw-issue-custody-quantity")).to_have_value("5")
        expect(inv.issue_custody_error_slot().get_by_role("alert")).to_contain_text(
            "Insufficient unassigned Kernel stock"
        )
        _close_dialog_via_cancel(contributor_page, "kw-issue-custody-dialog")

        order_body = _api_post(
            smoke_page,
            f"/api/v1/campaigns/{_seg(scout_cid)}/orders",
            {
                "customerName": f"Guard Canary Buyer {run}",
                "customerPhone": "3035550166",
                "paymentMethod": "Cash",
                "orderDate": "2026-10-10",
                "lineItems": [{"productId": butter_id, "quantity": 10}],
            },
        )
        order_id = str(order_body["orderId"])
        line_id = str(order_body["lineItems"][0]["lineItemId"])

        inv.goto_uc_tab(unit_id, uc_id, "orders")
        inv.fulfill_order_line(order_id, line_id, source="KERNEL_STOCK", quantity=5, expect_status=409)
        assert_dialog_padding_clean(contributor_page, inv.fulfill_dialog(), "Fulfill order line dialog")
        expect(inv.fulfill_dialog().locator("#kw-fulfill-quantity")).to_have_value("5")
        expect(inv.fulfill_dialog_error().get_by_role("alert")).to_contain_text("Insufficient unassigned Kernel stock")
        _close_dialog_via_cancel(contributor_page, "kw-fulfill-line-dialog")

        panel_html = inv.tab_panel().inner_html()
        assert f"Guard Canary Buyer {run}" not in panel_html and "3035550166" not in panel_html

        inv.fulfill_order_line(order_id, line_id, source="KERNEL_STOCK", quantity=2)
        assert inv.get_order_line_quantities(order_id, "Butter", product_id=butter_id) == {
            "ordered": 10,
            "fulfilled": 2,
            "remaining": 8,
        }
        inv.goto_stock(unit_id, uc_id)
        after_metrics = inv.get_position_metrics(butter_id)
        assert after_metrics["kernel_physical"] == 8
        assert after_metrics["unassigned"] == 0
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase8_custody_batch_return_and_removed_scout_banner(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        seed = _seed_unit_uc_api(
            contributor_page,
            tracker,
            run,
            [("Caramel", 3000), ("Butter", _BUTTER_PRICE_CENTS)],
        )
        unit_id, uc_id = seed["unit_id"], seed["uc_id"]
        caramel_id = seed["product_ids"]["Caramel"]
        butter_id = seed["product_ids"]["Butter"]
        seller_name = f"CustodyScout-{run}"
        scout_pid, _ = _add_joined_scout_api(contributor_page, smoke_page, tracker, seed, seller_name)

        for pid in (caramel_id, butter_id):
            _api_post(
                contributor_page,
                f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}/receipts",
                {"productId": pid, "quantity": 20, "expectedVersion": 0},
            )

        inv = InventoryPage(contributor_page)
        inv.goto_stock(unit_id, uc_id)
        inv.issue_custody(caramel_id, scout_pid, 5)
        inv.issue_custody(butter_id, scout_pid, 3)
        card = inv.custody_scout_card(scout_pid)
        expect(card.locator("h3")).to_contain_text("8 in custody", timeout=15_000)
        expect(inv.custody_return_qty_input(scout_pid, caramel_id)).to_be_visible()

        inv.return_custody_batch(scout_pid, {caramel_id: 2, butter_id: 1}, reason="Booth batch return")
        expect(card.locator("h3")).to_contain_text("5 in custody", timeout=15_000)
        caramel_metrics = inv.get_position_metrics(caramel_id)
        butter_metrics = inv.get_position_metrics(butter_id)
        assert caramel_metrics["with_scout"] == 3 and caramel_metrics["kernel_physical"] == 17
        assert butter_metrics["with_scout"] == 2 and butter_metrics["kernel_physical"] == 18

        inv.return_custody_batch(scout_pid, {}, expect_status=422)
        expect(inv.custody_return_error_slot(scout_pid).get_by_role("alert")).to_contain_text(
            "Enter at least one return quantity"
        )

        units = UnitsPage(contributor_page)
        units.goto_unit(unit_id, tab="campaigns")
        units.remove_from_campaign_roster(seed["campaign_name"], seed["campaign_year"], seller_name)

        inv.goto_uc_tab(unit_id, uc_id, "custody")
        banner = inv.removed_custody_banner()
        expect(banner).to_be_visible(timeout=15_000)
        expect(banner).to_contain_text("Removed Scouts still hold stock:")
        expect(banner).to_contain_text(seller_name)
        anchor = banner.locator("a").first
        assert anchor.get_attribute("href") == f"#kw-custody-scout-{_bare(scout_pid)}"
        expect(card.get_by_text("Removed", exact=True)).to_be_visible()
        banner_violations = _run_axe_aaa(contributor_page)
        assert not banner_violations, f"Axe AAA violations on removed Scout custody view: {banner_violations}"

        inv.return_custody_batch(
            scout_pid,
            {caramel_id: 3, butter_id: 2},
            reason="Final return from removed Scout",
        )
        expect(inv.custody_scout_card(scout_pid)).to_have_count(0, timeout=15_000)
        expect(inv.removed_custody_banner()).to_have_count(0, timeout=15_000)
        assert inv.get_position_metrics(caramel_id)["kernel_physical"] == 20
        assert inv.get_position_metrics(butter_id)["kernel_physical"] == 20
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase8_fulfillment_reverse_reason_and_redaction(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        seed = _seed_unit_uc_api(contributor_page, tracker, run, [("Butter", _BUTTER_PRICE_CENTS)])
        unit_id, uc_id = seed["unit_id"], seed["uc_id"]
        butter_id = seed["product_ids"]["Butter"]
        scout_pid, scout_cid = _add_joined_scout_api(contributor_page, smoke_page, tracker, seed, f"FulfillScout-{run}")
        _api_post(
            contributor_page,
            f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}/receipts",
            {"productId": butter_id, "quantity": 10, "expectedVersion": 0},
        )

        buyer_name = f"Secret Buyer Name {run}"
        buyer_phone = "3035550191"
        order_body = _api_post(
            smoke_page,
            f"/api/v1/campaigns/{_seg(scout_cid)}/orders",
            {
                "customerName": buyer_name,
                "customerPhone": buyer_phone,
                "notes": f"Confidential note {run}",
                "paymentMethod": "Cash",
                "orderDate": "2026-10-12",
                "lineItems": [{"productId": butter_id, "quantity": 4}],
            },
        )
        order_id = str(order_body["orderId"])
        line_id = str(order_body["lineItems"][0]["lineItemId"])

        status, list_body = _browser_api_fetch(
            contributor_page, "GET", f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}/unit-orders"
        )
        assert status == 200, list_body
        api_order = next(o for o in list_body["orders"] if str(o["orderId"]) == order_id)
        for forbidden_key in ("customerName", "customerPhone", "totalAmountCents", "status"):
            assert forbidden_key not in api_order, f"{forbidden_key} leaked in unit order projection"

        inv = InventoryPage(contributor_page)
        inv.goto_uc_tab(unit_id, uc_id, "orders")
        heading = inv.order_article(order_id).locator("h3")
        expect(heading).to_contain_text(" · Ordered ")
        expect(heading).not_to_contain_text(buyer_name)

        inv.fulfill_order_line(order_id, line_id, source="KERNEL_STOCK", quantity=2)
        inv.fulfill_order_line(order_id, line_id, source="COUNCIL_DIRECT", quantity=1)

        panel_html = inv.tab_panel().inner_html()
        panel_text = inv.tab_panel().inner_text()
        for secret in (buyer_name, buyer_phone, f"Confidential note {run}", "totalAmountCents"):
            assert secret not in panel_html and secret not in panel_text
        for prefix in ("ORDER#", "UC#", "UNIT#", "PROFILE#"):
            assert prefix not in panel_text
            assert prefix not in urllib.parse.unquote(contributor_page.url)
        for encoded in ("ORDER%23", "UC%23", "UNIT%23", "PROFILE%23"):
            assert encoded.lower() not in panel_html.lower()

        ful_dialog = inv.open_fulfill_dialog(order_id, line_id)
        assert _fulfill_source_values(inv) == ["", "KERNEL_STOCK", "COUNCIL_DIRECT"]
        ful_dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(ful_dialog).to_be_hidden(timeout=10_000)

        fulfillment_id = inv.find_fulfillment_id(order_id, source="KERNEL_STOCK")
        prev_version = inv.order_fulfillment_version(order_id)
        rev_dialog = inv.open_reverse_dialog(order_id, fulfillment_id)
        reason_input = rev_dialog.locator("#kw-reverse-reason")
        assert reason_input.get_attribute("required") is not None
        assert reason_input.evaluate("el => el.checkValidity()") is False

        rev_dialog.locator("form").evaluate("form => { form.noValidate = true; }")
        _submit_empty_reason_reverse(inv)
        expect(reason_input).to_be_visible()
        expect(inv.reverse_dialog_error().get_by_role("alert")).to_contain_text("reason is required")
        assert inv.order_fulfillment_version(order_id) == prev_version
        rev_dialog.get_by_role("button", name="Cancel", exact=True).click()
        expect(rev_dialog).to_be_hidden(timeout=10_000)

        inv.reverse_fulfillment(order_id, fulfillment_id, reason="Customer declined delivery")
        expect(inv.order_article(order_id).get_by_text("Reversed", exact=True)).to_be_visible(timeout=10_000)
        inv.goto_stock(unit_id, uc_id)
        assert inv.kernel_physical_qty(butter_id) == 10
    finally:
        tracker.teardown()


def _fulfill_source_values(inv: InventoryPage) -> list[str]:
    return inv.fulfill_dialog().locator("#kw-fulfill-source option").evaluate_all("els => els.map(o => o.value)")


def _submit_empty_reason_reverse(inv: InventoryPage) -> Response:
    dialog = inv.reverse_dialog()
    with inv.page.expect_response(
        lambda r: (
            r.request.method == "POST" and urllib.parse.urlsplit(r.url).path.endswith("/reverse") and r.status != 401
        ),
        timeout=15_000,
    ) as resp_info:
        dialog.locator('form button[type="submit"]').first.click()
    assert resp_info.value.status == 422, f"Expected 422 empty reason, got {resp_info.value.status}"
    expect(dialog).to_be_visible(timeout=10_000)
    return resp_info.value


@pytest.mark.smoke
def test_phase8_movement_history_filters_buckets_and_load_more(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        seed = _seed_unit_uc_api(
            contributor_page,
            tracker,
            run,
            [("Butter", _BUTTER_PRICE_CENTS), ("Caramel", 3000)],
        )
        unit_id, uc_id = seed["unit_id"], seed["uc_id"]
        butter_id = seed["product_ids"]["Butter"]
        caramel_id = seed["product_ids"]["Caramel"]
        scout_pid, _ = _add_joined_scout_api(contributor_page, smoke_page, tracker, seed, f"MovScout-{run}")

        inv = InventoryPage(contributor_page)
        inv.goto_stock(unit_id, uc_id)
        inv.record_receipt(butter_id, 10, "Seed Butter stock")
        inv.record_receipt(caramel_id, 4)
        inv.record_adjustment(butter_id, -1, "Damaged sample")
        inv.adjust_council_on_order(butter_id, 4, "Order placed delta")
        inv.issue_custody(butter_id, scout_pid, 3)
        inv.return_custody_batch(scout_pid, {butter_id: 1}, reason="Booth return")

        inv.goto_uc_tab(unit_id, uc_id, "movements")
        rows = inv.get_movement_rows()
        assert len(rows) == 6, rows
        deltas = [row["delta"] for row in rows]
        for expected_delta in (
            "Physical +10",
            "Physical -1",
            "On Order +4",
            "Physical -3, Custody +3",
            "Physical +1, Custody -1",
        ):
            assert expected_delta in deltas, f"Missing {expected_delta!r} in {deltas}"
        assert rows[0]["delta"] == "Physical +1, Custody -1"
        m_status, m_payload = _browser_api_fetch(
            contributor_page,
            "GET",
            f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}/movements?limit=25",
        )
        assert m_status == 200, m_payload
        api_movements = m_payload["movements"]
        bucket_keys = ("physicalDelta", "soldInPossessionDelta", "councilOnOrderDelta", "custodyDelta")
        assert all(all(key in item for key in bucket_keys) for item in api_movements)
        custody_issue = next(m for m in api_movements if m["movementType"] == "CUSTODY_ISSUE")
        assert (
            int(custody_issue["physicalDelta"]) == -3
            and int(custody_issue["custodyDelta"]) == 3
            and int(custody_issue["soldInPossessionDelta"]) == 0
            and int(custody_issue["councilOnOrderDelta"]) == 0
        )
        coo_mov = next(m for m in api_movements if m["movementType"] == "COUNCIL_ON_ORDER_ADJUSTMENT")
        assert int(coo_mov["councilOnOrderDelta"]) == 4 and int(coo_mov["physicalDelta"]) == 0
        classes = inv.movement_delta_cell_classes()
        assert "kw-movement-delta--pos" in classes[0]
        assert "kw-movement-delta--neg" in classes[deltas.index("Physical -3, Custody +3")]

        expect(inv.movements_product_filter()).to_have_value("")
        expect(inv.movements_type_filter()).to_have_value("")
        inv.filter_movements(product_id=caramel_id)
        expect(inv.movements_product_filter()).to_have_value(caramel_id)
        caramel_rows = inv.get_movement_rows()
        assert len(caramel_rows) == 1 and caramel_rows[0]["product"] == "Caramel"

        inv.filter_movements(movement_type="ADJUSTMENT")
        expect(inv.movements_type_filter()).to_have_value("ADJUSTMENT")
        expect(inv.movement_rows_locator()).to_have_count(0)
        expect(inv.tab_panel().get_by_text("No inventory movements recorded yet.", exact=True)).to_be_visible()

        inv.filter_movements(product_id="")
        assert len(inv.get_movement_rows()) == 1
        inv.filter_movements(product_id=butter_id, movement_type="")
        assert all(row["product"] == "Butter" for row in inv.get_movement_rows())

        mov_violations = _run_axe_aaa(contributor_page)
        assert not mov_violations, f"Axe AAA violations on movement filters view: {mov_violations}"

        ver = _balance_version(contributor_page, uc_id, butter_id)
        for i in range(30):
            res = _api_post(
                contributor_page,
                f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}/receipts",
                {
                    "productId": butter_id,
                    "quantity": 1,
                    "expectedVersion": ver,
                    "reason": f"Pagination seed {i + 1}",
                },
            )
            ver = int(res["balance"]["version"])

        inv.goto_uc_tab(unit_id, uc_id, "movements")
        expect(inv.movement_rows_locator()).to_have_count(25, timeout=15_000)
        expect(inv.movement_load_more_button()).to_be_visible(timeout=10_000)
        inv.load_more_movements(36)
        expect(inv.movement_load_more_button()).to_have_count(0, timeout=10_000)
        movement_ids = inv.movement_rows_locator().evaluate_all(
            "els => els.map(el => el.getAttribute('data-movement-id') || '')"
        )
        assert len(movement_ids) == 36 and len(set(movement_ids)) == 36
        assert all(mid and "MOV#" not in mid for mid in movement_ids)
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase8_scout_credits_and_conditional_we_owe_oob(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        seed = _seed_unit_uc_api(contributor_page, tracker, run, [("Butter", _BUTTER_PRICE_CENTS)])
        unit_id, uc_id = seed["unit_id"], seed["uc_id"]
        butter_id = seed["product_ids"]["Butter"]
        seller_name = f"CreditScout-{run}"
        scout_pid, _ = _add_joined_scout_api(contributor_page, smoke_page, tracker, seed, seller_name)

        inv = InventoryPage(contributor_page)
        inv.goto_stock(unit_id, uc_id)
        expect(inv.we_owe_tab()).to_have_count(0)

        inv.open_credits_tab()
        expect(inv.credits_panel()).to_contain_text("No approved Show & Sell credits yet.")
        empty_credits_violations = _run_axe_aaa(contributor_page)
        assert not empty_credits_violations, f"Axe AAA on empty credits: {empty_credits_violations}"

        inv.goto_uc_tab(unit_id, uc_id, "show-sells")
        expect(inv.we_owe_tab()).to_have_count(0)
        yesterday = (datetime.now(_DENVER) - timedelta(days=1)).date()
        ev_start_local = datetime(yesterday.year, yesterday.month, yesterday.day, 9, 0, tzinfo=_DENVER)
        ev_end_local = datetime(yesterday.year, yesterday.month, yesterday.day, 12, 0, tzinfo=_DENVER)
        ev_start = ev_start_local.astimezone(UTC)
        location_name = f"Phase8 Credit Booth {run}"
        ss = ShowSellPage(contributor_page)
        event_id = ss.create_event(
            location_name=location_name,
            start_local=ev_start_local.strftime("%Y-%m-%dT%H:%M"),
            end_local=ev_end_local.strftime("%Y-%m-%dT%H:%M"),
            split_method="EQUAL",
            we_owe_enabled=True,
        )
        tracker.track_event(event_id)

        ev_new_status, ev_new_detail = _browser_api_fetch(
            contributor_page, "GET", f"/api/v1/show-and-sells/{_seg(event_id)}"
        )
        assert ev_new_status == 200, ev_new_detail
        _api_post(
            contributor_page,
            f"/api/v1/show-and-sells/{_seg(event_id)}/slots",
            {
                "startTime": "09:00",
                "endTime": "12:00",
                "capacity": 2,
                "label": "Credit Shift",
                "eventDate": yesterday.isoformat(),
                "expectedVersion": int(ev_new_detail["event"]["version"]),
            },
        )

        expect(inv.we_owe_tab()).to_be_visible(timeout=10_000)
        expect(inv.we_owe_tab()).to_contain_text("We Owe")
        expect(inv.uc_tab("show-sells")).to_have_attribute("aria-selected", "true")
        inv.assert_clean_url(f"/units/{_bare(unit_id)}/campaigns/{_bare(uc_id)}/show-sells")

        bal_ver = _balance_version(contributor_page, uc_id, butter_id)
        _api_post(
            contributor_page,
            f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}/receipts",
            {"productId": butter_id, "quantity": 10, "expectedVersion": bal_ver},
        )

        ev_status, ev_detail = _browser_api_fetch(contributor_page, "GET", f"/api/v1/show-and-sells/{_seg(event_id)}")
        assert ev_status == 200, ev_detail
        ev = ev_detail["event"]
        slot_id = str(ev["slots"][0]["slotId"])
        ev_base = f"/api/v1/show-and-sells/{_seg(event_id)}"
        _api_put(
            contributor_page,
            f"{ev_base}/allocations",
            {
                "expectedVersion": int(ev["version"]),
                "allocations": [{"productId": butter_id, "allocatedQty": 4}],
            },
        )
        _api_post(
            contributor_page,
            f"{ev_base}/slots/{_seg(slot_id)}/signups",
            {"profileId": scout_pid},
        )
        work_status, work_body = _browser_api_fetch(
            contributor_page,
            "PUT",
            f"{ev_base}/slots/{_seg(slot_id)}/signups/{_seg(scout_pid)}/work",
            {"actualMinutes": 60, "expectedVersion": 1},
        )
        assert work_status == 200, work_body

        ev2_status, ev2_detail = _browser_api_fetch(contributor_page, "GET", f"{ev_base}")
        assert ev2_status == 200
        sale = _api_post(
            contributor_page,
            f"{ev_base}/sales",
            {
                "expectedVersion": int(ev2_detail["event"]["version"]),
                "saleAt": _iso(ev_start + timedelta(hours=1)),
                "paymentMethod": "Cash",
                "items": [{"productId": butter_id, "immediateQty": 2, "weOweQty": 0}],
            },
        )
        ev3_status, ev3_detail = _browser_api_fetch(contributor_page, "GET", f"{ev_base}")
        assert ev3_status == 200
        sale_cents = int(sale["sale"]["totalCents"])
        assert sale_cents == 4000
        fin = _api_post(
            contributor_page,
            f"{ev_base}/finalize",
            {
                "expectedVersion": int(ev3_detail["event"]["version"]),
                "returnsByProductId": [{"productId": butter_id, "actualReturnQty": 2}],
                "actualCashCents": sale_cents,
                "discrepancyExplanation": "Phase 8 credit count matches",
                "roundingAssignments": {scout_pid: 0},
            },
        )
        assert int(fin["finalization"]["versionNumber"]) == 1, fin

        inv.goto_uc_tab(unit_id, uc_id, "credits")
        panel = inv.credits_panel()
        expect(panel).to_be_visible(timeout=15_000)
        scout_section = inv.scout_credit_section(scout_pid)
        expect(scout_section).to_be_visible(timeout=15_000)
        expect(scout_section).to_contain_text(seller_name)
        expect(scout_section).to_contain_text("$40.00")
        expect(scout_section).to_contain_text("1 credit event")
        event_items = scout_section.locator(".kw-credits-event-list li")
        expect(event_items).to_have_count(1)
        expect(event_items.first).to_contain_text(location_name)
        expect(event_items.first).to_contain_text("60 min")
        expect(inv.credits_footer()).to_have_text("Total approved Show & Sell credit: $40.00")

        credits_violations = _run_axe_aaa(contributor_page)
        assert not credits_violations, f"Axe AAA violations on Scout Credits tab: {credits_violations}"

        inv.open_we_owe_tab()
        expect(inv.we_owe_tab()).to_have_attribute("aria-selected", "true")
        expect(inv.tab_panel().locator("#kw-we-owe-heading")).to_be_visible(timeout=15_000)
        inv.assert_clean_url(f"/units/{_bare(unit_id)}/campaigns/{_bare(uc_id)}/we-owe")
        owe_violations = _run_axe_aaa(contributor_page)
        assert not owe_violations, f"Axe AAA violations on We Owe tab: {owe_violations}"
    finally:
        tracker.teardown()
