# cspell:ignore Broomfield kw worktrees
import json
import os
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import boto3
import pytest
from boto3.dynamodb.conditions import Key
from playwright.sync_api import Page, expect

from tests.e2e.pages.inventory_page import InventoryPage
from tests.e2e.pages.units_page import UnitsPage

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_AXE_TAGS = ["wcag2a", "wcag2aa", "wcag2aaa", "wcag21a", "wcag21aa", "wcag21aaa"]
_BUTTER_PRICE_CENTS = 2000


def _seg(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def _browser_id_token(page: Page) -> str:
    token = page.evaluate(
        """() => {
            const keys = Object.keys(window.localStorage);
            const lastAuthKey = keys.find(k => k.endsWith('.LastAuthUser'));
            if (!lastAuthKey) return '';
            const prefix = lastAuthKey.slice(0, -'.LastAuthUser'.length);
            const username = window.localStorage.getItem(lastAuthKey);
            return window.localStorage.getItem(`${prefix}.${username}.idToken`) || '';
        }"""
    )
    assert isinstance(token, str) and token, "Missing Cognito idToken in browser localStorage"
    return token


def _browser_api_fetch(
    page: Page,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    token = _browser_id_token(page)
    result = page.evaluate(
        """async ({ method, path, body, token }) => {
            const headers = {
                Authorization: `Bearer ${token}`,
                'X-Requested-With': 'fetch',
            };
            const init = { method, headers };
            if (body !== null) {
                headers['Content-Type'] = 'application/json';
                init.body = JSON.stringify(body);
            }
            const res = await fetch(path, init);
            const text = await res.text();
            let parsed = text;
            try {
                parsed = JSON.parse(text);
            } catch {
                // Return raw text for non-JSON responses.
            }
            return { status: res.status, body: parsed };
        }""",
        {"method": method, "path": path, "body": body, "token": token},
    )
    return int(result["status"]), result["body"]


def _is_loopback_endpoint(url: str) -> bool:
    if not url:
        return False
    candidate = url if "://" in url else f"http://{url}"
    return (urllib.parse.urlparse(candidate).hostname or "").lower() in _LOOPBACK_HOSTS


def _ddb_table(logical_name: str) -> Any:
    dashed = logical_name.replace("_", "-")
    table_name = os.getenv(f"{logical_name.upper()}_TABLE_NAME", "").strip()
    if not table_name:
        catalogs = os.getenv("CATALOGS_TABLE_NAME", "").strip()
        table_name = (
            catalogs.replace("-catalogs-", f"-{dashed}-", 1)
            if "-catalogs-" in catalogs
            else f"kernelworx-{dashed}-ue1-floci"
        )
    region = os.getenv("AWS_REGION") or os.getenv("TEST_REGION") or "us-east-1"
    endpoint = os.getenv("AWS_ENDPOINT_URL", "").strip()
    kwargs: dict[str, str] = {"region_name": region}
    if _is_loopback_endpoint(endpoint):
        kwargs.update(endpoint_url=endpoint, aws_access_key_id="test", aws_secret_access_key="test")
    return boto3.resource("dynamodb", **kwargs).Table(table_name)


def _load_axe_source() -> str:
    candidates = [_REPO_ROOT / "frontend" / "node_modules" / "axe-core" / "axe.min.js"]
    candidates.extend(sorted(_REPO_ROOT.parent.glob("*/frontend/node_modules/axe-core/axe.min.js")))
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8")
    raise AssertionError("axe-core/axe.min.js not found in repo or sibling worktrees")


def _run_axe_aaa(page: Page, selector: str | None = None) -> list[dict[str, Any]]:
    axe_source = _load_axe_source()
    # Evaluate directly instead of injecting a script tag because index.html enforces script-src 'self'.
    page.evaluate(axe_source)
    result = page.evaluate(
        """async ({ tags, selector }) => {
            const root = selector ? document.querySelector(selector) : document;
            if (!root) {
                throw new Error(`Axe target selector not found: ${selector}`);
            }
            const report = await window.axe.run(root, {
                runOnly: { type: 'tag', values: tags },
            });
            return report.violations.map((v) => ({
                id: v.id,
                impact: v.impact,
                help: v.help,
                nodes: v.nodes.slice(0, 5).map((n) => ({
                    target: n.target,
                    failureSummary: n.failureSummary,
                })),
            }));
        }""",
        {"tags": _AXE_TAGS, "selector": selector},
    )
    return list(result)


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
            "pk": uc_id,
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


@pytest.mark.smoke
def test_ss_sm_03_inventory_receipt_trade_gift_audit(contributor_page: Page) -> None:
    run = uuid.uuid4().hex[:6]
    city = f"Wheat Ridge {run}"
    actor_email = os.environ["TEST_CONTRIBUTOR_EMAIL"]

    catalog_id, butter_id = _create_butter_catalog(contributor_page, run)
    _, uc_id, _ = _create_unit_and_campaign(contributor_page, city, catalog_id)

    inv = InventoryPage(contributor_page)
    inv.open_inventory_tab()

    inv.record_receipt(butter_id, 2)
    assert inv.kernel_physical_qty(butter_id) == 2

    inv.record_adjustment(butter_id, 2, "Trade with Pack 7")
    assert inv.kernel_physical_qty(butter_id) == 4

    inv.record_adjustment(butter_id, -1, "Gift to troop")
    assert inv.kernel_physical_qty(butter_id) == 3
    assert inv.sellable_kernel_qty(butter_id) == 3
    assert inv.total_owned_qty(butter_id) == 3

    movements = inv.get_movement_rows()
    assert len(movements) == 3
    assert movements[0]["movement"] == "Adjustment"
    assert movements[0]["product"] == "Butter"
    assert movements[0]["delta"] == "-1"
    assert movements[0]["actor"] == actor_email
    assert movements[0]["reason"] == "Gift to troop"

    assert movements[1]["movement"] == "Adjustment"
    assert movements[1]["product"] == "Butter"
    assert movements[1]["delta"] == "+2"
    assert movements[1]["actor"] == actor_email
    assert movements[1]["reason"] == "Trade with Pack 7"

    assert movements[2]["movement"] == "Receipt"
    assert movements[2]["product"] == "Butter"
    assert movements[2]["delta"] == "+2"
    assert movements[2]["actor"] == actor_email

    inv.open_fulfillment_tab()
    expect(
        inv.tab_panel().get_by_text("No individual Scout orders are linked to this Unit Campaign yet.", exact=True)
    ).to_be_visible(timeout=15_000)

    orders_status, orders_body = _browser_api_fetch(
        contributor_page,
        "GET",
        f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}/unit-orders",
    )
    assert orders_status == 200, orders_body
    assert orders_body["orders"] == []

    ledger_rows = _ddb_table("unit_campaign_ledger").query(KeyConditionExpression=Key("pk").eq(uc_id))["Items"]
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
    inv.open_inventory_tab()
    inv.record_receipt(butter_id, 10)

    scout_pid, scout_cid = _join_scout(contributor_page, smoke_page, unit_id, uc_id, join_code, f"Avery-{run}")

    inv.goto_inventory(unit_id, uc_id)
    inv.issue_custody(butter_id, scout_pid, 4)
    assert inv.kernel_physical_qty(butter_id) == 6
    assert inv.with_scout_qty(butter_id) == 4
    assert inv.total_owned_qty(butter_id) == 10

    scout_inv = InventoryPage(smoke_page)
    scout_inv.goto_new_order(scout_pid, scout_cid)
    expect(scout_inv.custody_toggle()).to_be_visible(timeout=10_000)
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

    inv.goto_inventory(unit_id, uc_id)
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

    inv.goto_inventory(unit_id, uc_id)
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
    inv.goto_inventory(unit_id, uc_id)
    inv.record_receipt(butter_id, 8)
    inv.issue_custody(butter_id, scout_pid, 2)
    # Seed Phase 5 allocation row directly so Council Needs reflect the shared ledger contract.
    _seed_open_allocation(uc_id, butter_id, "ss-1", 4)
    inv.update_council_on_order(butter_id, 3)

    expect(inv.council_need_physical_locator(butter_id)).to_be_visible(timeout=15_000)
    expect(inv.council_need_after_assignments_locator(butter_id)).to_be_visible(timeout=15_000)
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

    inv.open_fulfillment_tab()
    dom_html = contributor_page.content()
    body_text = contributor_page.locator("body").inner_text()
    for pii in ("Hidden Buyer", "3035550101", "303-555-0101", "(303) 555-0101"):
        assert pii not in dom_html
        assert pii not in body_text
    assert inv.get_order_line_quantities(order_id, "Butter") == {"ordered": 10, "fulfilled": 0, "remaining": 10}

    inv.fulfill_order_line(order_id, line_item_id, source="KERNEL_STOCK", quantity=1)
    assert inv.get_order_line_quantities(order_id, "Butter") == {"ordered": 10, "fulfilled": 1, "remaining": 9}
    kernel_fulfillment_id = inv.find_fulfillment_id(order_id, source="KERNEL_STOCK")

    inv.open_inventory_tab()
    assert inv.kernel_physical_qty(butter_id) == 5
    assert inv.council_need_physical(butter_id) == 4
    assert inv.council_need_after_assignments(butter_id) == 8
    assert inv.council_on_order_qty(butter_id) == 3

    inv.open_fulfillment_tab()
    inv.fulfill_order_line(order_id, line_item_id, source="EXTERNAL_COUNCIL", quantity=1)
    assert inv.get_order_line_quantities(order_id, "Butter") == {"ordered": 10, "fulfilled": 2, "remaining": 8}

    inv.open_inventory_tab()
    assert inv.kernel_physical_qty(butter_id) == 5
    assert inv.council_need_physical(butter_id) == 3
    assert inv.council_need_after_assignments(butter_id) == 7
    assert inv.council_on_order_qty(butter_id) == 3

    inv.open_fulfillment_tab()
    inv.reverse_fulfillment(order_id, kernel_fulfillment_id)
    assert inv.get_order_line_quantities(order_id, "Butter") == {"ordered": 10, "fulfilled": 1, "remaining": 9}
    expect(contributor_page.get_by_test_id(f"reverse-btn-{kernel_fulfillment_id}")).to_have_count(0)
    expect(inv.order_article(order_id).get_by_text("Reversed", exact=True)).to_be_visible(timeout=10_000)

    inv.open_inventory_tab()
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
    inv.goto_inventory(unit_id, uc_id)
    inv.record_receipt(butter_id, 8)
    inv.issue_custody(butter_id, scout_pid, 2)
    _seed_open_allocation(uc_id, butter_id, "ss-a11y", 3)
    inv.update_council_on_order(butter_id, 4)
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

    inv.open_fulfillment_tab()
    inv.fulfill_order_line(order_id, line_item_id, source="KERNEL_STOCK", quantity=1)

    failures: dict[str, list[dict[str, Any]]] = {}

    def _audit(label: str, target_page: Page, selector: str | None = None) -> None:
        violations = _run_axe_aaa(target_page, selector=selector)
        if violations:
            failures[label] = violations

    inv.goto_overview(unit_id, uc_id)
    _audit(f"/units/{unit_id}/campaigns/{uc_id} (overview)", contributor_page)

    inv.open_inventory_tab()
    expect(inv.council_need_physical_locator(butter_id)).to_be_visible(timeout=15_000)
    expect(inv.council_need_after_assignments_locator(butter_id)).to_be_visible(timeout=15_000)
    _audit(f"/units/{unit_id}/campaigns/{uc_id}/inventory", contributor_page)

    inv.open_fulfillment_tab()
    expect(inv.order_article(order_id)).to_be_visible(timeout=15_000)
    _audit(f"/units/{unit_id}/campaigns/{uc_id}/fulfillment", contributor_page)

    scout_inv = InventoryPage(smoke_page)
    scout_inv.goto_new_order(scout_pid, scout_cid)
    expect(scout_inv.custody_toggle()).to_be_visible(timeout=10_000)
    expect(scout_inv.custody_card()).to_contain_text("Butter: 2")
    # Scope to the custody card because surrounding order-editor nodes retain frozen Phase 0 baseline styles.
    _audit(
        "order editor (consume scout custody card)",
        smoke_page,
        selector='#kw-order-editor-page .kw-paper:has([data-testid="consume-scout-custody-toggle"])',
    )

    assert not failures, f"WCAG AAA axe violations detected: {json.dumps(failures, indent=2)}"
