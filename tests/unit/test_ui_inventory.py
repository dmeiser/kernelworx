# cspell:ignore reswap retarget
from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import boto3
import pytest
from bs4 import BeautifulSoup

from src.handlers import rest_inventory, ui_inventory
from src.utils.errors import AppError, ErrorCode

OWNER_SUB = "owner-ui-inv-1"
UNIT_PK = "UNIT#u-ui-inv-1"
UC_PK = "UC#uc-ui-inv-1"
CATALOG_ID = "CATALOG#cat-ui-inv-1"
BUTTER = "PROD#butter"
SCOUT_1 = "PROFILE#scout-1"
SCOUT_2 = "PROFILE#scout-2"
CAMP_1 = "CAMPAIGN#camp-1"
CAMP_2 = "CAMPAIGN#camp-2"
ORDER_1 = "ORDER#camp-1#ui-o1"
ENC_UC = quote(UC_PK, safe="")
ENC_O1 = quote(ORDER_1, safe="")
REPO_ROOT = Path(__file__).resolve().parents[2]
INVENTORY_TEMPLATES_DIR = REPO_ROOT / "src" / "templates" / "inventory"

_EXPECTED_UI_ROUTES = [
    ("GET", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/panel"),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/receipts"),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/adjustments"),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/council-on-order"),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/custody/issue"),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/custody/return"),
    ("GET", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/movements"),
    ("GET", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/fulfillment"),
    ("POST", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfill"),
    (
        "POST",
        "/api/ui/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfillments/{fulfillmentId}/reverse",
    ),
]


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any) -> None:
    pass


def _table(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _units() -> Any:
    return _table("kernelworx-units-ue1-dev")


def _catalogs() -> Any:
    return _table("kernelworx-catalogs-ue1-dev")


def _ledger() -> Any:
    return _table("kernelworx-unit-campaign-ledger-ue1-dev")


def _orders() -> Any:
    return _table("kernelworx-orders-v2-ue1-dev")


def _ui_call(
    method: str,
    path: str,
    *,
    form: dict[str, str] | None = None,
    query: dict[str, str] | None = None,
) -> dict[str, Any]:
    event = {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": query or {},
        "headers": {
            "content-type": "application/x-www-form-urlencoded",
            "hx-request": "true",
            "x-requested-with": "fetch",
        },
        "body": urlencode(form or {}),
        "requestContext": {
            "requestId": "req-ui-inv",
            "authorizer": {"claims": {"sub": OWNER_SUB, "email": "admin@example.com", "token_use": "id", "mfa": False}},
        },
    }
    return rest_inventory.lambda_handler(event, None)


def _seed_base(*, is_active: bool = True, basis: str = "PHYSICAL_STOCK", include_products: bool = True) -> None:
    _units().put_item(
        Item={
            "pk": UNIT_PK,
            "sk": "METADATA",
            "unitId": UNIT_PK,
            "displayName": "Pack 42 Denver",
            "councilNeedBasis": basis,
        }
    )
    _units().put_item(
        Item={
            "pk": UNIT_PK,
            "sk": f"GRANT#ACCOUNT#{OWNER_SUB}",
            "unitId": UNIT_PK,
            "accountId": f"ACCOUNT#{OWNER_SUB}",
            "role": "UNIT_ADMIN",
        }
    )
    _units().put_item(
        Item={
            "pk": UC_PK,
            "sk": "METADATA",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "campaignName": "Fall 2026",
            "campaignYear": 2026,
            "catalogId": CATALOG_ID,
            "isActive": is_active,
            "version": 1,
        }
    )
    _units().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"MEMBER#{SCOUT_1}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": SCOUT_1,
            "campaignId": CAMP_1,
            "sellerName": "Avery <script>alert(1)</script>",
            "status": "ACTIVE",
            "joinedAt": "2026-09-01T00:00:00Z",
            "version": 1,
        }
    )
    _units().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"MEMBER#{SCOUT_2}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": SCOUT_2,
            "campaignId": CAMP_2,
            "sellerName": "Blake Scout",
            "status": "REMOVED",
            "joinedAt": "2026-09-02T00:00:00Z",
            "version": 2,
        }
    )
    _catalogs().put_item(
        Item={
            "catalogId": CATALOG_ID,
            "catalogName": "Fall Popcorn",
            "products": (
                [{"productId": BUTTER, "productName": "Butter", "priceCents": 2000, "sortOrder": 0}]
                if include_products
                else []
            ),
        }
    )


def _seed_order(*, order_id: str = ORDER_1, fulfilled: int = 0) -> None:
    _orders().put_item(
        Item={
            "campaignId": CAMP_1,
            "orderId": order_id,
            "profileId": SCOUT_1,
            "unitId": UNIT_PK,
            "unitCampaignId": UC_PK,
            "orderSortKey": f"2026-10-01T00:00:00.000000Z#{order_id}",
            "orderDate": "2026-10-01",
            "status": "CONFIRMED",
            "customerName": "Confidential Buyer",
            "customerPhone": "3035550111",
            "customerEmail": "confidential@example.com",
            "customerAddress": {"street": "1 Private Way"},
            "notes": "Private note",
            "receiptToken": "private-receipt-token",
            "fulfillmentVersion": 0,
            "fulfillments": [],
            "totalAmountCents": 6000,
            "lineItems": [
                {
                    "lineItemId": "line-1",
                    "productId": BUTTER,
                    "productName": "Butter",
                    "quantity": 3,
                    "fulfilledQuantity": fulfilled,
                }
            ],
        }
    )


def test_ui_routes_registered_with_auth_and_no_store() -> None:
    routes = [r for r in rest_inventory.router.list_routes() if r.pattern.startswith("/api/ui/inventory")]
    assert [(r.method, r.pattern) for r in routes] == _EXPECTED_UI_ROUTES
    for spec in routes:
        assert spec.auth == "cognito"
        assert spec.require_mfa is False
        assert spec.cache_control == "no-store"


def test_templates_hygiene_and_safety() -> None:
    templates = sorted(INVENTORY_TEMPLATES_DIR.glob("*.html"))
    assert [path.name for path in templates] == ["_movements.html", "fulfillment.html", "panel.html"]
    for path in templates:
        text = path.read_text(encoding="utf-8")
        assert "| safe" not in text
        assert "{% autoescape" not in text
        assert not re.search(r"\bstyle\s*=", text, re.IGNORECASE)
        for forbidden in ("TODO", "FIXME", "XXX", "Kernel" + "worx"):
            assert forbidden not in text


def test_ui_helper_edge_cases() -> None:
    payload: dict[str, Any] = {}
    ui_inventory._copy_optional_int(payload, {"expectedCustodyVersion": None}, "expectedCustodyVersion")
    ui_inventory._copy_optional_int(payload, {"expectedCustodyVersion": "   "}, "expectedCustodyVersion")
    assert payload == {}
    ui_inventory._copy_optional_int(payload, {"expectedCustodyVersion": "3"}, "expectedCustodyVersion")
    assert payload == {"expectedCustodyVersion": 3}
    assert "expectedCustodyVersion" not in ui_inventory._custody_issue_payload(
        {"profileId": SCOUT_1, "productId": BUTTER, "quantity": "1", "expectedBalanceVersion": "0"}
    )
    assert "expectedCustodyVersion" not in ui_inventory._custody_return_payload(
        {"profileId": SCOUT_1, "productId": BUTTER, "quantity": "1", "expectedBalanceVersion": "0"}
    )
    assert (
        ui_inventory._custody_return_payload(
            {
                "profileId": SCOUT_1,
                "productId": BUTTER,
                "quantity": "1",
                "expectedBalanceVersion": "0",
                "expectedCustodyVersion": "2",
            }
        )["expectedCustodyVersion"]
        == 2
    )
    assert ui_inventory._order_error_id("ORDER#a-b") != ui_inventory._order_error_id("ORDER-a#b")
    assert re.fullmatch(r"kw-order-error-[0-9a-f]+", ui_inventory._order_error_id("ORDER#camp-1#o/1"))
    assert ui_inventory._fulfillment_progress_status([{"quantity": 3, "fulfilledQuantity": 0}]) == (
        "Unfulfilled",
        "default",
    )
    assert ui_inventory._fulfillment_progress_status([{"quantity": 3, "fulfilledQuantity": 1}]) == (
        "Partially Fulfilled",
        "primary",
    )
    assert ui_inventory._fulfillment_progress_status([{"quantity": 3, "fulfilledQuantity": 3}]) == (
        "Fulfilled",
        "success",
    )
    assert ui_inventory._overlay_order([{"orderId": ORDER_1}], None) == [{"orderId": ORDER_1}]
    assert ui_inventory._overlay_order([{"orderId": ORDER_1}], {}) == [{"orderId": ORDER_1}]
    assert ui_inventory._overlay_order([{"orderId": ORDER_1}], {"orderId": "ORDER#camp-1#ui-o2"}) == [
        {"orderId": "ORDER#camp-1#ui-o2"},
        {"orderId": ORDER_1},
    ]
    assert ui_inventory._overlay_order(
        [{"orderId": ORDER_1, "fulfillmentVersion": 0}], {"orderId": ORDER_1, "fulfillmentVersion": 1}
    ) == [{"orderId": ORDER_1, "fulfillmentVersion": 1}]
    # Multi-page guard: do not prepend an older order when next_token is present.
    page_tail = {"orderId": "ORDER#c#2", "orderDate": "2026-10-05"}
    older = {"orderId": "ORDER#c#1", "orderDate": "2026-10-01"}
    newer = {"orderId": "ORDER#c#3", "orderDate": "2026-10-09"}
    assert ui_inventory._overlay_order([page_tail], older, next_token="tok") == [page_tail]
    assert ui_inventory._overlay_order([page_tail], older, next_token=None) == [older, page_tail]
    assert ui_inventory._overlay_order([page_tail], newer, next_token="tok") == [newer, page_tail]
    assert ui_inventory._overlay_order([], older, next_token="tok") == [older]


def test_order_sort_tuple_normalizes_sort_key_and_dates() -> None:
    assert ui_inventory._order_sort_tuple(
        {"orderSortKey": "2026-10-02T01:00:00.000000Z#ORDER#1", "orderDate": "2026-10-01", "orderId": "ORDER#1"}
    ) == ("2026-10-02T01:00:00.000000Z#ORDER#1", "ORDER#1")
    assert ui_inventory._order_sort_tuple({"orderSortKey": "   ", "orderDate": "2026-10-01", "orderId": "ORDER#2"}) == (
        "2026-10-01T00:00:00.000000Z",
        "ORDER#2",
    )
    offset_tuple = ui_inventory._order_sort_tuple({"orderDate": "2026-10-01T08:00:00-06:00", "orderId": "ORDER#3"})
    utc_earlier = ui_inventory._order_sort_tuple({"orderDate": "2026-10-01T12:00:00Z", "orderId": "ORDER#4"})
    assert offset_tuple == ("2026-10-01T14:00:00.000000Z", "ORDER#3")
    assert utc_earlier == ("2026-10-01T12:00:00.000000Z", "ORDER#4")
    assert offset_tuple > utc_earlier
    assert ui_inventory._order_sort_tuple({"orderDate": "not-a-date", "orderId": "ORDER#5"}) == (
        "not-a-date",
        "ORDER#5",
    )


def test_ui_panel_empty_inactive_and_both_need_bases() -> None:
    _seed_base(is_active=False, basis="AFTER_ASSIGNMENTS", include_products=False)
    resp = _ui_call("GET", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/panel")
    assert resp["statusCode"] == 200
    body = resp["body"]
    assert "data-kw-unit-campaign-panel" in body
    assert "This Unit Campaign is inactive" in body
    assert "No catalog products found" in body

    _catalogs().update_item(
        Key={"catalogId": CATALOG_ID},
        UpdateExpression="SET products = :p",
        ExpressionAttributeValues={
            ":p": [{"productId": BUTTER, "productName": "Butter", "priceCents": 2000, "sortOrder": 0}]
        },
    )
    resp = _ui_call("GET", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/panel")
    assert resp["statusCode"] == 200
    soup = BeautifulSoup(resp["body"], "html.parser")
    oob_header = soup.select_one("#kw-uc-shell-header")
    assert oob_header is not None and oob_header.get("hx-swap-oob") == "outerHTML"
    for form in soup.select("form"):
        assert form.get("hx-disabled-elt") == "find button[type='submit']"
    assert soup.select_one(f'[data-testid="council-need-physical-{BUTTER}"]') is not None
    assert soup.select_one(f'[data-testid="council-need-after-assignments-{BUTTER}"]') is not None
    assert soup.select_one(f'[data-testid="kernel-physical-{BUTTER}"]') is not None
    assert soup.select_one(f'[data-testid="with-scout-{BUTTER}"]') is not None
    assert soup.select_one(f'[data-testid="total-owned-{BUTTER}"]') is not None
    assert soup.select_one(f'[data-testid="council-on-order-{BUTTER}"]') is not None
    after_card = soup.select_one(f'[data-testid="council-need-after-assignments-{BUTTER}"]').parent
    assert "kw-unit-need-card--primary" in after_card.get("class", [])


def test_ui_panel_mutations_xss_escaping_and_conflicts() -> None:
    _seed_base(basis="PHYSICAL_STOCK")
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"CUSTODY#{SCOUT_2}#{BUTTER}",
            "profileId": SCOUT_2,
            "campaignId": CAMP_2,
            "productId": BUTTER,
            "withScoutQty": 1,
            "version": 1,
        }
    )

    resp = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/receipts",
        form={"productId": BUTTER, "quantity": "10", "expectedVersion": "0", "reason": "<b>Initial</b>"},
    )
    assert resp["statusCode"] == 200
    body = resp["body"]
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "&lt;b&gt;Initial&lt;/b&gt;" in body
    assert "Receipt recorded" in body
    assert "data-rotate-idempotency-on-edit" in body
    assert 'data-testid="custody-return-btn-PROFILE#scout-2-PROD#butter"' in body

    # VERSION_MISMATCH returns 409 with refreshed panel, OOB warning outside #kw-inventory-error, and headers.
    stale = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/receipts",
        form={"productId": BUTTER, "quantity": "1", "expectedVersion": "0"},
    )
    assert stale["statusCode"] == 409
    assert stale["headers"]["HX-Retarget"] == "#kw-uc-tab-panel"
    assert stale["headers"]["HX-Reswap"] == "innerHTML"
    assert "updated elsewhere" in stale["body"]
    stale_soup = BeautifulSoup(stale["body"], "html.parser")
    inv_err = stale_soup.select_one("#kw-inventory-error")
    assert inv_err is not None and inv_err.get_text(strip=True) == ""
    assert stale_soup.select_one(".kw-callout--warning") is not None

    # Non-version 409 (e.g., INSUFFICIENT_SELLABLE_STOCK) returns validation alert.
    short = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/adjustments",
        form={"productId": BUTTER, "quantityDelta": "-99", "reason": "Too big", "expectedVersion": "1"},
    )
    assert short["statusCode"] == 409
    assert "Insufficient sellable Kernel stock" in short["body"]

    # 422 validation alert on blank adjustment reason.
    bad = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/adjustments",
        form={"productId": BUTTER, "quantityDelta": "-1", "reason": "  ", "expectedVersion": "1"},
    )
    assert bad["statusCode"] == 422

    # Valid adjustment & council-on-order.
    adj = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/adjustments",
        form={"productId": BUTTER, "quantityDelta": "-2", "reason": "Gift", "expectedVersion": "1"},
    )
    assert adj["statusCode"] == 200
    coo = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/council-on-order",
        form={"productId": BUTTER, "councilOnOrderQty": "5", "expectedVersion": "2"},
    )
    assert coo["statusCode"] == 200

    # Issue custody twice without explicit expectedCustodyVersion (auto-resolves server version).
    issue1 = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        form={"profileId": SCOUT_1, "productId": BUTTER, "quantity": "2", "expectedBalanceVersion": "3"},
    )
    assert issue1["statusCode"] == 200
    issue2 = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        form={"profileId": SCOUT_1, "productId": BUTTER, "quantity": "1", "expectedBalanceVersion": "4"},
    )
    assert issue2["statusCode"] == 200
    # Issue with explicit custody version also works.
    issue3 = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        form={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": "1",
            "expectedBalanceVersion": "5",
            "expectedCustodyVersion": "2",
        },
    )
    assert issue3["statusCode"] == 200

    # Custody return.
    ret = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/custody/return",
        form={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": "1",
            "expectedBalanceVersion": "6",
            "expectedCustodyVersion": "3",
        },
    )
    assert ret["statusCode"] == 200
    assert "Scout custody returned" in ret["body"]

    # Movements pagination partial.
    m1 = _ui_call("GET", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/movements", query={"limit": "2"})
    assert m1["statusCode"] == 200
    assert "Load More" in m1["body"]
    soup = BeautifulSoup(m1["body"], "html.parser")
    hx_get = soup.select_one("button[hx-get]")["hx-get"]
    next_token = re.search(r"nextToken=([^&]+)", hx_get).group(1)
    from urllib.parse import unquote

    m2 = _ui_call(
        "GET",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"limit": "2", "nextToken": unquote(next_token), "append": "1"},
    )
    assert m2["statusCode"] == 200
    assert 'id="kw-movements-load-more"' in m2["body"]
    assert "hx-swap-oob=" in m2["body"]
    assert "<table" not in m2["body"]

    # Fulfillment append mode returns article cards + OOB load-more wrapper.
    _seed_order(order_id="ORDER#camp-1#o-1")
    _seed_order(order_id="ORDER#camp-1#o-2")
    f1 = _ui_call("GET", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/fulfillment", query={"limit": "1"})
    assert f1["statusCode"] == 200
    assert "Load More Orders" in f1["body"]
    f_soup = BeautifulSoup(f1["body"], "html.parser")
    f_token = re.search(r"nextToken=([^&]+)", f_soup.select_one("button[hx-get]")["hx-get"]).group(1)
    f2 = _ui_call(
        "GET",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/fulfillment",
        query={"limit": "1", "nextToken": unquote(f_token), "append": "1"},
    )
    assert f2["statusCode"] == 200
    assert 'id="kw-orders-load-more"' in f2["body"]
    assert "hx-swap-oob=" in f2["body"]
    assert "data-kw-unit-campaign-panel" not in f2["body"]


def test_ui_fulfillment_redaction_actions_and_conflicts() -> None:
    _seed_base()
    # Empty state.
    empty = _ui_call("GET", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/fulfillment")
    assert empty["statusCode"] == 200
    assert "No individual Scout orders" in empty["body"]

    _seed_order()
    # Seed enough stock.
    _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/receipts",
        form={"productId": BUTTER, "quantity": "5", "expectedVersion": "0"},
    )

    page = _ui_call("GET", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/fulfillment")
    assert page["statusCode"] == 200
    for pii in (
        "Confidential Buyer",
        "3035550111",
        "confidential@example.com",
        "1 Private Way",
        "Private note",
        "private-receipt-token",
    ):
        assert pii not in page["body"]
    assert f'data-testid="fulfill-form-{ORDER_1}-line-1"' in page["body"]

    # Fulfill partial quantity first so status chip derives from line progress, not order.status.
    partial = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        form={
            "lineItemId": "line-1",
            "source": "KERNEL_STOCK",
            "quantity": "1",
            "expectedFulfillmentVersion": "0",
        },
    )
    assert partial["statusCode"] == 200
    partial_soup = BeautifulSoup(partial["body"], "html.parser")
    assert "Partially Fulfilled" in partial_soup.select_one("article").get_text()
    for form in partial_soup.select("form"):
        assert form.get("hx-disabled-elt") == "find button[type='submit']"

    # Fulfill remaining quantity so card and line show Fulfilled chip.
    fulfilled = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        form={
            "lineItemId": "line-1",
            "source": "KERNEL_STOCK",
            "quantity": "2",
            "expectedFulfillmentVersion": "1",
        },
    )
    assert fulfilled["statusCode"] == 200
    assert "Order line fulfilled" in fulfilled["body"]
    soup = BeautifulSoup(fulfilled["body"], "html.parser")
    assert "Fulfilled" in soup.select_one("article").get_text()
    reverse_btn = soup.select_one('button[data-testid^="reverse-btn-"]')
    assert reverse_btn is not None
    fid = reverse_btn["data-testid"].removeprefix("reverse-btn-")

    # Stale fulfillment version triggers 409 refresh, keeps #kw-fulfillment-error empty, and reloads fresh order.
    stale_list = rest_inventory.json_response({"orders": [], "nextToken": "tok-1"})
    from unittest.mock import patch

    with patch.object(rest_inventory, "list_unit_orders", return_value=stale_list):
        stale = _ui_call(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fid}/reverse",
            form={"expectedFulfillmentVersion": "0"},
            query={"append": "1", "nextToken": "tok-1"},
        )
    assert stale["statusCode"] == 409
    assert stale["headers"]["HX-Retarget"] == "#kw-uc-tab-panel"
    assert stale["headers"]["HX-Reswap"] == "innerHTML"
    assert "updated elsewhere" in stale["body"]
    assert "data-kw-unit-campaign-panel" in stale["body"]
    assert "Version 2" in stale["body"]
    stale_soup = BeautifulSoup(stale["body"], "html.parser")
    fulfill_err = stale_soup.select_one("#kw-fulfillment-error")
    assert fulfill_err is not None and fulfill_err.get_text(strip=True) == ""
    assert stale_soup.select_one(".kw-callout--warning") is not None

    # Valid reverse.
    reversed_resp = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fid}/reverse",
        form={"expectedFulfillmentVersion": "2"},
    )
    assert reversed_resp["statusCode"] == 200
    assert "Fulfillment reversed" in reversed_resp["body"]
    assert "Reversed" in reversed_resp["body"]

    # Non-version 409 (ALREADY_REVERSED) re-raises as validation alert.
    already = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fid}/reverse",
        form={"expectedFulfillmentVersion": "3"},
    )
    assert already["statusCode"] == 409
    assert "already been reversed" in already["body"]

    # Verify ErrorCode.NOT_FOUND path raises properly.
    missing = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/ORDER%23missing/fulfill",
        form={"lineItemId": "line-1", "source": "KERNEL_STOCK", "quantity": "1", "expectedFulfillmentVersion": "0"},
    )
    assert missing["statusCode"] == 404
    assert ui_inventory._is_version_mismatch(AppError(ErrorCode.CONFLICT, "x", details={"subcode": "OTHER"})) is False


def test_ui_round2_auth_before_parse_replay_overlay_and_template_attrs() -> None:
    from unittest.mock import patch

    _seed_base(basis="PHYSICAL_STOCK")
    _seed_order()

    # SEC-2: unauthorized malformed POST returns 404, never 422.
    for path in (
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/receipts",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/adjustments",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/council-on-order",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/custody/return",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/f1/reverse",
    ):
        event = {
            "httpMethod": "POST",
            "path": path,
            "queryStringParameters": {},
            "headers": {
                "content-type": "application/x-www-form-urlencoded",
                "hx-request": "true",
                "x-requested-with": "fetch",
            },
            "body": urlencode({"quantity": "not-an-int", "expectedFulfillmentVersion": "bad"}),
            "requestContext": {
                "requestId": "req-unauth",
                "authorizer": {
                    "claims": {"sub": "intruder-sub", "email": "x@example.com", "token_use": "id", "mfa": False}
                },
            },
        }
        resp = rest_inventory.lambda_handler(event, None)
        assert resp["statusCode"] == 404, path

    # PERF-4: single UI mutation performs exactly one admin-verification pass.
    with patch.object(
        ui_inventory.unit_auth,
        "verify_unit_campaign_admin",
        wraps=ui_inventory.unit_auth.verify_unit_campaign_admin,
    ) as mock_verify:
        receipt_resp = _ui_call(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{ENC_UC}/receipts",
            form={"productId": BUTTER, "quantity": "10", "expectedVersion": "0"},
        )
    assert receipt_resp["statusCode"] == 200
    assert mock_verify.call_count == 1
    panel_soup = BeautifulSoup(receipt_resp["body"], "html.parser")
    assert panel_soup.select_one(f'tr[data-product-id="{BUTTER}"]') is not None

    # SEC-2: duplicate UI custody/issue without expectedCustodyVersion replays cleanly without double-deducting.
    issue_form = {
        "profileId": SCOUT_1,
        "productId": BUTTER,
        "quantity": "2",
        "expectedBalanceVersion": "1",
        "idempotencyKey": "ui-issue-replay-1",
    }
    first_issue = _ui_call("POST", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/custody/issue", form=issue_form)
    dup_issue = _ui_call("POST", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/custody/issue", form=issue_form)
    assert first_issue["statusCode"] == 200
    assert dup_issue["statusCode"] == 200
    bal = _ledger().get_item(Key={"pk": UC_PK, "sk": f"BAL#{BUTTER}"})["Item"]
    custody = _ledger().get_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}"})["Item"]
    assert bal["kernelPhysicalQty"] == 8
    assert custody["withScoutQty"] == 2

    # FUNC-4: Load More buttons on _movements.html and fulfillment.html include error targets + hx-disabled-elt.
    m_page = _ui_call("GET", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/movements", query={"limit": "1"})
    assert m_page["statusCode"] == 200
    m_btn = BeautifulSoup(m_page["body"], "html.parser").select_one("#kw-movements-load-more button")
    assert m_btn is not None
    assert m_btn["hx-target-404"] == "#kw-inventory-error"
    assert m_btn["hx-target-422"] == "#kw-inventory-error"
    assert m_btn["hx-target-error"] == "#kw-inventory-error"
    assert m_btn["hx-disabled-elt"] == "this"

    # FUNC-6: missing line productName falls back to catalog product name on fulfillment view.
    _orders().update_item(
        Key={"campaignId": CAMP_1, "orderId": ORDER_1},
        UpdateExpression="SET lineItems = :lines",
        ExpressionAttributeValues={
            ":lines": [{"lineItemId": "line-1", "productId": BUTTER, "quantity": 3, "fulfilledQuantity": 0}]
        },
    )
    f_page = _ui_call("GET", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/fulfillment")
    assert f_page["statusCode"] == 200
    assert "Butter" in f_page["body"]

    # PERF-2: stale GSI read after fulfill still renders mutated order (remainingQuantity=2, version=1).
    stale_list_resp = rest_inventory.json_response(
        {
            "orders": [
                {
                    "orderId": ORDER_1,
                    "campaignId": CAMP_1,
                    "profileId": SCOUT_1,
                    "sellerName": "Avery",
                    "orderDate": "2026-10-01",
                    "status": "CONFIRMED",
                    "fulfillmentVersion": 0,
                    "totalAmountCents": 6000,
                    "fulfillments": [],
                    "lineItems": [
                        {
                            "lineItemId": "line-1",
                            "productId": BUTTER,
                            "productName": "",
                            "quantity": 3,
                            "fulfilledQuantity": 0,
                            "remainingQuantity": 3,
                        }
                    ],
                }
            ],
            "nextToken": "tok-1",
        }
    )
    with patch.object(rest_inventory, "list_unit_orders", return_value=stale_list_resp):
        fulfilled = _ui_call(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
            form={
                "lineItemId": "line-1",
                "source": "KERNEL_STOCK",
                "quantity": "1",
                "expectedFulfillmentVersion": "0",
            },
        )
    assert fulfilled["statusCode"] == 200
    f_soup = BeautifulSoup(fulfilled["body"], "html.parser")
    article = f_soup.select_one("article")
    assert article is not None
    expected_order_err_id = ui_inventory._order_error_id(ORDER_1)
    assert article.select_one(f"#{expected_order_err_id}") is not None
    assert article.select_one(f'table tbody tr[data-product-id="{BUTTER}"]') is not None
    fulfill_form = article.select_one(f'form[data-testid="fulfill-form-{ORDER_1}-line-1"]')
    assert fulfill_form is not None
    assert fulfill_form["hx-target-404"] == f"#{expected_order_err_id}"
    assert fulfill_form["hx-target-409"] == f"#{expected_order_err_id}"
    assert fulfill_form["hx-target-422"] == f"#{expected_order_err_id}"
    assert fulfill_form.select_one('input[name="expectedFulfillmentVersion"]')["value"] == "1"
    assert "Version 1" in article.get_text()
    hist_row = article.select_one("tr[data-fulfillment-id]")
    assert hist_row is not None
    assert hist_row["data-source"] == "KERNEL_STOCK"
    assert hist_row["data-record-type"] == "FULFILLMENT"
    rev_form = hist_row.select_one("form")
    assert rev_form is not None
    assert rev_form["hx-target-404"] == f"#{expected_order_err_id}"
    assert rev_form["hx-target-409"] == f"#{expected_order_err_id}"
    assert rev_form["hx-target-422"] == f"#{expected_order_err_id}"
    f_btn = f_soup.select_one("#kw-orders-load-more button")
    assert f_btn is not None
    assert f_btn["hx-target-404"] == "#kw-fulfillment-error"
    assert f_btn["hx-target-422"] == "#kw-fulfillment-error"
    assert f_btn["hx-target-error"] == "#kw-fulfillment-error"
    assert f_btn["hx-disabled-elt"] == "this"

    # PERF-2: empty GSI lag response still renders mutated order via override_order prepend.
    empty_list_resp = rest_inventory.json_response({"orders": [], "nextToken": None})
    fid = hist_row["data-fulfillment-id"]
    with patch.object(rest_inventory, "list_unit_orders", return_value=empty_list_resp):
        reversed_resp = _ui_call(
            "POST",
            f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fid}/reverse",
            form={"expectedFulfillmentVersion": "1"},
        )
    assert reversed_resp["statusCode"] == 200
    assert ORDER_1 in reversed_resp["body"]
    assert "Version 2" in reversed_resp["body"]

    # OCR: append_mode uses orderId-based error IDs instead of loop.index to prevent page-2 collisions.
    page2_resp = rest_inventory.json_response(
        {
            "orders": [
                {
                    "orderId": "ORDER#camp-1#page2",
                    "campaignId": CAMP_1,
                    "profileId": SCOUT_1,
                    "sellerName": "Avery",
                    "orderDate": "2026-10-02",
                    "status": "CONFIRMED",
                    "fulfillmentVersion": 0,
                    "totalAmountCents": 2000,
                    "fulfillments": [],
                    "lineItems": [],
                }
            ],
            "nextToken": None,
        }
    )
    with patch.object(rest_inventory, "list_unit_orders", return_value=page2_resp):
        append_resp = _ui_call(
            "GET",
            f"/api/ui/inventory/unit-campaigns/{ENC_UC}/fulfillment",
            query={"append": "1", "nextToken": "tok-1"},
        )
    assert append_resp["statusCode"] == 200
    a_soup = BeautifulSoup(append_resp["body"], "html.parser")
    assert a_soup.select_one(f"#{ui_inventory._order_error_id('ORDER#camp-1#page2')}") is not None
    assert a_soup.select_one("#kw-order-error-1") is None


def test_movement_labels_cover_all_domain_types_and_hx_target_error() -> None:
    from src.domain import inventory as inv_d

    assert set(ui_inventory._MOVEMENT_LABELS.keys()) == inv_d.MOVEMENT_TYPES
    _seed_base(basis="PHYSICAL_STOCK")
    _seed_order()
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"CUSTODY#{SCOUT_2}#{BUTTER}",
            "profileId": SCOUT_2,
            "campaignId": CAMP_2,
            "productId": BUTTER,
            "withScoutQty": 1,
            "version": 1,
        }
    )
    panel = _ui_call("GET", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/panel")
    assert panel["statusCode"] == 200
    for form in BeautifulSoup(panel["body"], "html.parser").select("form"):
        assert form.get("hx-target-error"), form

    _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/receipts",
        form={"productId": BUTTER, "quantity": "3", "expectedVersion": "0"},
    )
    _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        form={
            "lineItemId": "line-1",
            "source": "KERNEL_STOCK",
            "quantity": "1",
            "expectedFulfillmentVersion": "0",
        },
    )
    fulfill = _ui_call("GET", f"/api/ui/inventory/unit-campaigns/{ENC_UC}/fulfillment")
    assert fulfill["statusCode"] == 200
    for form in BeautifulSoup(fulfill["body"], "html.parser").select("form"):
        assert form.get("hx-target-error"), form
