# cspell:ignore beforeend doseq reswap retarget
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, quote, urlencode, urlparse

import boto3
import pytest
from bs4 import BeautifulSoup

from src.domain import inventory as inv_d
from src.handlers import rest_inventory, ui_inventory
from src.utils.errors import AppError, ErrorCode

OWNER_SUB = "owner-ui-inv-1"
UNIT_PK = "UNIT#u-ui-inv-1"
UC_PK = "UC#uc-ui-inv-1"
UC_BARE = "uc-ui-inv-1"
CATALOG_ID = "CATALOG#cat-ui-inv-1"
BUTTER = "PROD#butter"
CARAMEL = "PROD#caramel"
SCOUT_1 = "PROFILE#scout-1"
SCOUT_2 = "PROFILE#scout-2"
SCOUT_1_BARE = "scout-1"
SCOUT_2_BARE = "scout-2"
CAMP_1 = "CAMPAIGN#camp-1"
CAMP_2 = "CAMPAIGN#camp-2"
ORDER_1 = "ORDER#camp-1#ui-o1"
ORDER_1_BARE = "ui-o1"
BASE_UI = f"/api/ui/inventory/unit-campaigns/{quote(UC_BARE, safe='')}"
ENC_UC = quote(UC_PK, safe="")
ENC_O1 = quote(ORDER_1, safe="")
REPO_ROOT = Path(__file__).resolve().parents[2]
INVENTORY_TEMPLATES_DIR = REPO_ROOT / "src" / "templates" / "inventory"

_EXPECTED_UI_ROUTES = [
    ("GET", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/stock"),
    ("GET", "/api/ui/inventory/unit-campaigns/{unitCampaignId}/custody"),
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
    form: dict[str, Any] | None = None,
    json_body: Any = None,
    query: dict[str, str] | None = None,
    sub: str = OWNER_SUB,
    content_type: str | None = None,
) -> dict[str, Any]:
    if json_body is not None:
        body = json.dumps(json_body)
        ct = content_type or "application/json"
    else:
        body = urlencode(form or {}, doseq=True)
        ct = content_type or "application/x-www-form-urlencoded"
    event = {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": query or {},
        "headers": {"content-type": ct, "hx-request": "true", "x-requested-with": "fetch"},
        "body": body,
        "requestContext": {
            "requestId": "req-ui-inv",
            "authorizer": {"claims": {"sub": sub, "email": "admin@example.com", "token_use": "id", "mfa": False}},
        },
    }
    return rest_inventory.lambda_handler(event, None)


def _seed_base(
    *,
    is_active: bool = True,
    basis: str = "PHYSICAL_STOCK",
    include_products: bool = True,
    timezone: str | None = None,
) -> None:
    unit_meta: dict[str, Any] = {
        "pk": UNIT_PK,
        "sk": "METADATA",
        "unitId": UNIT_PK,
        "displayName": "Pack 42 Denver",
        "councilNeedBasis": basis,
    }
    if timezone is not None:
        unit_meta["timezone"] = timezone
    _units().put_item(Item=unit_meta)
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
    products: list[Any] = [
        {"productId": BUTTER, "productName": "Butter", "priceCents": 2000, "sortOrder": 0},
        {"productId": CARAMEL, "productName": "Caramel", "priceCents": 1500, "sortOrder": 1},
    ]
    _catalogs().put_item(
        Item={
            "catalogId": CATALOG_ID,
            "catalogName": "Fall Popcorn",
            "products": products if include_products else [],
        }
    )


def _seed_order(
    *,
    order_id: str = ORDER_1,
    campaign_id: str = CAMP_1,
    sort_ts: str = "2026-10-01T00:00:00.000000Z",
    fulfilled: int = 0,
    line_qty: int = 3,
    fulfillments: list[dict[str, Any]] | None = None,
    fv: int = 0,
    profile_id: str = SCOUT_1,
) -> None:
    _orders().put_item(
        Item={
            "campaignId": campaign_id,
            "orderId": order_id,
            "profileId": profile_id,
            "unitId": UNIT_PK,
            "unitCampaignId": UC_PK,
            "orderSortKey": f"{sort_ts}#{order_id}",
            "orderDate": sort_ts[:10],
            "status": "CONFIRMED",
            "customerName": "Confidential Buyer",
            "customerPhone": "3035550111",
            "customerEmail": "confidential@example.com",
            "customerAddress": {"street": "1 Private Way"},
            "notes": "Private note",
            "receiptToken": "private-receipt-token",
            "fulfillmentVersion": fv,
            "fulfillments": fulfillments if fulfillments is not None else [],
            "totalAmountCents": 6000,
            "lineItems": [
                {
                    "lineItemId": "line-1",
                    "productId": BUTTER,
                    "productName": "Butter",
                    "quantity": line_qty,
                    "fulfilledQuantity": fulfilled,
                }
            ],
        }
    )


def _seed_custody(profile_id: str, product_id: str, qty: int, version: int = 1) -> None:
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"CUSTODY#{profile_id}#{product_id}",
            "profileId": profile_id,
            "campaignId": CAMP_1,
            "productId": product_id,
            "withScoutQty": qty,
            "version": version,
        }
    )


def _seed_bal(product_id: str, qty: int, version: int = 1, council_qty: int = 0) -> None:
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"BAL#{product_id}",
            "productId": product_id,
            "kernelPhysicalQty": qty,
            "soldInPossessionQty": 0,
            "councilOnOrderQty": council_qty,
            "version": version,
        }
    )


def _seed_mov(
    movement_id: str,
    occurred_at: str,
    *,
    movement_type: str = "RECEIPT",
    product_id: str = BUTTER,
    quantity_delta: int = 5,
    reason: str = "",
    profile_id: str | None = None,
) -> None:
    row: dict[str, Any] = {
        "pk": UC_PK,
        "sk": f"MOV#{occurred_at}#{movement_id}",
        "movementId": movement_id,
        "unitCampaignId": UC_PK,
        "movementType": movement_type,
        "productId": product_id,
        "quantityDelta": quantity_delta,
        "occurredAt": occurred_at,
        "actorAccountId": f"ACCOUNT#{OWNER_SUB}",
        "actorLabel": "admin@example.com",
        "reason": reason,
    }
    if profile_id is not None:
        row["scoutProfileId"] = profile_id
    _ledger().put_item(Item=row)


def _assert_clean_urls_and_hygiene(html: str) -> None:
    for bad in ("UC%23", "ORDER%23", "PROFILE%23", "style="):
        assert bad not in html, f"Found {bad} in rendered HTML"


def test_ui_routes_registered_with_auth_and_no_store() -> None:
    routes = [r for r in rest_inventory.router.list_routes() if r.pattern.startswith("/api/ui/inventory")]
    assert [(r.method, r.pattern) for r in routes] == _EXPECTED_UI_ROUTES
    for spec in routes:
        assert spec.auth == "cognito"
        assert spec.require_mfa is False
        assert spec.cache_control == "no-store"


def test_templates_hygiene_and_safety() -> None:
    templates = sorted(INVENTORY_TEMPLATES_DIR.glob("*.html"))
    assert [path.name for path in templates] == [
        "_movements.html",
        "custody.html",
        "fulfillment.html",
        "movements.html",
        "stock.html",
    ]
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
    ui_inventory._copy_optional_int(payload, {"expectedCustodyVersion": 5}, "expectedCustodyVersion")
    assert payload == {"expectedCustodyVersion": 5}

    ui_inventory._copy_optional_text(payload, {"reason": None}, "reason")
    ui_inventory._copy_optional_text(payload, {"reason": 123}, "reason")
    ui_inventory._copy_optional_text(payload, {"reason": "  "}, "reason")
    assert "reason" not in payload
    ui_inventory._copy_optional_text(payload, {"reason": "  note  "}, "reason")
    assert payload["reason"] == "note"

    assert ui_inventory._format_short_date(None) == ""
    assert ui_inventory._format_short_date("2026-10-01") == "Oct 1, 2026"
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

    # _reversal_target_id / _reversed_fulfillment_ids branches.
    assert ui_inventory._reversal_target_id("not-mapping") is None
    assert ui_inventory._reversal_target_id({"recordType": "FULFILLMENT"}) is None
    assert ui_inventory._reversal_target_id({"recordType": "REVERSAL", "reversalOfFulfillmentId": "f1"}) == "f1"
    assert ui_inventory._reversal_target_id({"recordType": "REVERSAL", "reversalOfFulfillmentId": ""}) is None
    assert ui_inventory._reversed_fulfillment_ids(
        {"fulfillments": [{"recordType": "REVERSAL", "reversalOfFulfillmentId": "f1"}, {"recordType": "REVERSAL"}]}
    ) == {"f1"}

    # Fulfillment decoration fallbacks and label variants.
    assert ui_inventory._resolve_fulfillment_product_name("l1", "p1", {"l1": "Line"}, {}, {"p1": "Cat"}) == "Line"
    assert ui_inventory._resolve_fulfillment_product_name("l2", "p1", {}, {"p1": "ByProd"}, {"p1": "Cat"}) == "ByProd"
    assert ui_inventory._resolve_fulfillment_product_name("l2", "p1", {}, {}, {"p1": "Cat"}) == "Cat"
    assert ui_inventory._resolve_fulfillment_product_name("l2", "p2", {}, {}, {}) == "p2"
    deco = ui_inventory._decorate_single_fulfillment(
        {"recordType": "REVERSAL", "source": "SCOUT_CUSTODY", "quantity": 4, "productId": "p9"},
        {},
        {},
        {"p9": "Prod Nine"},
    )
    assert deco["sourceLabel"] == "Scout Custody"
    assert deco["recordTypeLabel"] == "Reversal"
    assert deco["signedQuantity"] == "-4"
    assert deco["productName"] == "Prod Nine"
    deco_unknown = ui_inventory._decorate_single_fulfillment(
        {"recordType": "FULFILLMENT", "source": "CUSTOM_SRC", "quantity": None, "productId": "p9"},
        {},
        {},
        {},
    )
    assert deco_unknown["sourceLabel"] == "CUSTOM_SRC"
    assert deco_unknown["recordTypeLabel"] == "Fulfillment"
    assert deco_unknown["signedQuantity"] == "0"

    lines_deco = ui_inventory._decorate_line_items(
        {
            "lineItems": [
                {"lineItemId": "l1", "productId": "p1"},
                {"lineItemId": "l2", "productId": "p2", "productName": "Given"},
            ]
        },
        {"p1": "Fallback"},
    )
    assert lines_deco[0]["productName"] == "Fallback" and lines_deco[1]["productName"] == "Given"
    assert ui_inventory._fulfillment_product_names(lines_deco)[0]["l1"] == "Fallback"
    assert (
        ui_inventory._fulfillment_product_names([{"lineItemId": "l", "productId": "px", "productName": ""}])[0]["l"]
        == "px"
    )
    bare_order = ui_inventory._decorate_order({"orderId": "ORDER#c#1"}, {})
    assert bare_order["sellerDisplay"] == "Scout"
    assert bare_order["fulfillmentStatus"] == "Unfulfilled"

    # Overlay / ordering helpers.
    assert ui_inventory._overlay_order([{"orderId": ORDER_1}], None) == [{"orderId": ORDER_1}]
    assert ui_inventory._overlay_order([{"orderId": ORDER_1}], {}) == [{"orderId": ORDER_1}]
    assert ui_inventory._overlay_order([{"orderId": ORDER_1}], {"orderId": "ORDER#camp-1#ui-o2"}) == [
        {"orderId": "ORDER#camp-1#ui-o2"},
        {"orderId": ORDER_1},
    ]
    assert ui_inventory._overlay_order(
        [{"orderId": ORDER_1, "fulfillmentVersion": 0}], {"orderId": ORDER_1, "fulfillmentVersion": 1}
    ) == [{"orderId": ORDER_1, "fulfillmentVersion": 1}]
    page_tail = {"orderId": "ORDER#c#2", "orderDate": "2026-10-05"}
    older = {"orderId": "ORDER#c#1", "orderDate": "2026-10-01"}
    newer = {"orderId": "ORDER#c#3", "orderDate": "2026-10-09"}
    assert ui_inventory._overlay_order([page_tail], older, next_token="tok") == [page_tail]
    assert ui_inventory._overlay_order([page_tail], older, next_token=None) == [older, page_tail]
    assert ui_inventory._overlay_order([page_tail], newer, next_token="tok") == [newer, page_tail]
    assert ui_inventory._overlay_order([], older, next_token="tok") == [older]
    assert ui_inventory._is_older_than_page_tail([], older, "tok") is False
    assert ui_inventory._is_older_than_page_tail([page_tail], older, None) is False

    # Sort tuple variants.
    assert ui_inventory._order_sort_tuple(
        {"orderSortKey": "2026-10-02T01:00:00.000000Z#ORDER#1", "orderDate": "2026-10-01", "orderId": "ORDER#1"}
    ) == ("2026-10-02T01:00:00.000000Z#ORDER#1", "ORDER#1")
    assert ui_inventory._order_sort_tuple({"orderSortKey": "   ", "orderDate": "2026-10-01", "orderId": "ORDER#2"}) == (
        "2026-10-01T00:00:00.000000Z",
        "ORDER#2",
    )
    offset_tuple = ui_inventory._order_sort_tuple({"orderDate": "2026-10-01T08:00:00-06:00", "orderId": "ORDER#3"})
    assert offset_tuple == ("2026-10-01T14:00:00.000000Z", "ORDER#3")
    assert ui_inventory._order_sort_tuple({"orderDate": "not-a-date", "orderId": "ORDER#5"}) == (
        "not-a-date",
        "ORDER#5",
    )

    # Batch form parser branches.
    assert ui_inventory._blank_value(None) is True
    assert ui_inventory._blank_value("  ") is True
    assert ui_inventory._blank_value(5) is False
    assert ui_inventory._blank_value("2") is False
    assert ui_inventory._as_list(["a"]) == ["a"]
    assert ui_inventory._as_list("a") == ["a"]
    assert ui_inventory._as_list(None) == []
    assert ui_inventory._at_index([1], 0) == 1
    assert ui_inventory._at_index([1], 1) is None

    batch = ui_inventory._custody_return_payload(
        {
            "profileId": SCOUT_1,
            "productId": [BUTTER, CARAMEL, "PROD#skip-blank", "PROD#skip-zero", "PROD#partial"],
            "quantity": ["2", "0", "", None, "1"],
            "expectedBalanceVersion": ["4", "", "", "", "7"],
            "expectedCustodyVersion": ["3", "", "", "", ""],
        }
    )
    assert batch["items"] == [
        {"productId": BUTTER, "quantity": 2, "expectedBalanceVersion": 4, "expectedCustodyVersion": 3},
        {"productId": "PROD#partial", "quantity": 1, "expectedBalanceVersion": 7},
    ]
    # No expected versions at all.
    batch_no_ver = ui_inventory._custody_return_payload({"profileId": SCOUT_1, "productId": BUTTER, "quantity": "1"})
    assert batch_no_ver == {
        "profileId": SCOUT_1,
        "items": [{"productId": BUTTER, "quantity": 1}],
    }
    # Partial version fields on item.
    batch_mixed = ui_inventory._custody_return_payload(
        {"profileId": SCOUT_1, "productId": BUTTER, "quantity": "1", "expectedCustodyVersion": "2"}
    )
    assert batch_mixed["items"] == [{"productId": BUTTER, "quantity": 1, "expectedCustodyVersion": 2}]

    with pytest.raises(AppError) as exc_info:
        ui_inventory._custody_return_payload({"profileId": SCOUT_1, "productId": BUTTER, "quantity": "0"})
    assert exc_info.value.error_code == ErrorCode.INVALID_INPUT

    # _product_name_map_from_uc with blank productName fallback.
    with patch.object(
        rest_inventory,
        "_load_catalog",
        return_value={"products": [{"productId": "P1", "productName": ""}, {"productId": "P2", "productName": "Two"}]},
    ):
        names = ui_inventory._product_name_map_from_uc({"catalogId": CATALOG_ID})
    assert names == {"P1": "P1", "P2": "Two"}

    # Removed custody holder predicate combos.
    holders = ui_inventory._removed_custody_holders(
        [
            {"memberStatus": "REMOVED", "totalQty": 3, "profileId": "r1"},
            {"memberStatus": "ACTIVE", "totalQty": 3, "profileId": "a1"},
            {"memberStatus": "REMOVED", "totalQty": 0, "profileId": "r0"},
        ]
    )
    assert [h["profileId"] for h in holders] == ["r1"]

    # Movement delta classes and timestamp fallback.
    assert ui_inventory._movement_delta_class(3) == "kw-movement-delta--pos"
    assert ui_inventory._movement_delta_class(-3) == "kw-movement-delta--neg"
    assert ui_inventory._movement_delta_class(0) == "kw-movement-delta--zero"
    dm = ui_inventory._decorate_movement(
        {
            "quantityDelta": 0,
            "physicalDelta": 0,
            "soldInPossessionDelta": 0,
            "councilOnOrderDelta": 0,
            "custodyDelta": 0,
        },
        "UTC",
    )
    assert dm["occurredAtDisplay"] == ""
    assert dm["deltaText"] == "No stock changes"
    dm_bad_ts = ui_inventory._decorate_movement(
        {
            "occurredAt": "bad-timestamp",
            "quantityDelta": -1,
            "physicalDelta": -1,
            "soldInPossessionDelta": 0,
            "councilOnOrderDelta": 0,
            "custodyDelta": 0,
        },
        "UTC",
    )
    assert dm_bad_ts["occurredAtDisplay"] == "bad-timestamp"
    assert dm_bad_ts["deltaClass"] == "kw-movement-delta--neg"
    assert dm["displayReason"] == ""

    fmt = ui_inventory._format_movement_note
    assert fmt(None) == ""
    assert fmt(123) == ""
    assert fmt("   ") == ""
    assert fmt("SHOW_AND_SELL_SALE SALE#sale-1") == "Booth sale recorded"
    assert fmt("SHOW_AND_SELL_SALE_CORRECTION SALE#sale-1") == "Booth sale corrected"
    assert fmt("SHOW_AND_SELL_SALE_VOID SALE#sale-1") == "Booth sale voided"
    assert fmt("Sale SALE#abc123 correction") == "Sale correction"
    assert fmt("Re-finalize EVENT#ev-99") == "Re-finalize"
    assert fmt("Reserved for WE_OWE#w-1") == "Reserved for"
    assert fmt("FULFILLMENT#ful-1") == ""
    assert fmt("  Custom scout note  ") == "  Custom scout note  "


def test_stock_tab_compact_expanded_modals_and_council_bases() -> None:
    _seed_base(basis="AFTER_ASSIGNMENTS", is_active=False)
    _seed_bal(BUTTER, 10, version=2, council_qty=6)
    _seed_custody("PROFILE#ghost", "PRODUCT#removed", 2, version=1)
    _seed_custody(SCOUT_2, BUTTER, 1, version=1)
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"ALLOC#{BUTTER}#EVENT#e1",
            "productId": BUTTER,
            "status": "OPEN",
            "remainingQty": 4,
            "version": 1,
        }
    )

    resp = _ui_call("GET", f"{BASE_UI}/stock")
    assert resp["statusCode"] == 200
    body = resp["body"]
    _assert_clean_urls_and_hygiene(body)
    assert "This Unit Campaign is inactive" in body

    soup = BeautifulSoup(body, "html.parser")
    section = soup.select_one('section[x-data="kwStockTable"]')
    assert section is not None
    assert soup.select_one(".kw-stock-toolbar") is not None
    switch = soup.select_one('input[x-model="expanded"]')
    assert switch is not None and switch.get("role") == "switch"
    assert "Show all columns" in soup.get_text()
    table = soup.select_one("table.kw-stock-table")
    assert table is not None
    assert table.get("x-bind:class") == "{ 'kw-stock-table--expanded': expanded }"

    compact_headers = [th.get_text(strip=True) for th in table.select("th.kw-stock-col-compact")]
    assert compact_headers == ["Product", "On Hand", "Available", "Assigned", "With Scouts", "Council Need", "Actions"]
    detail_headers = [th.get_text(strip=True) for th in table.select("th.kw-stock-col-detail")]
    assert detail_headers == [
        "Product",
        "Kernel Physical",
        "Sold in Possession",
        "Sellable",
        "Assigned",
        "Unassigned",
        "Assignment Overage",
        "With Scout",
        "Total Unit-Owned",
        "Council On Order",
        "Unfulfilled Demand",
        "Council Need (After Assignments)",
        "Council Need (Physical Stock)",
        "Actions",
    ]
    for th in table.select("th.kw-stock-col-sticky"):
        assert "kw-stock-col-sticky" in th.get("class", [])

    butter_row = table.select_one(f'tr[data-product-id="{BUTTER}"]')
    assert butter_row is not None
    assert "After Assignments:" in butter_row.select_one(".kw-stock-need-cell").get_text()
    # Available = unassignedKernelQty = 6.
    assert butter_row.select("td.kw-stock-col-compact")[2].get_text(strip=True) == "6"

    receipt_btn = butter_row.select_one('button[aria-label="Record Receipt"]')
    adjust_btn = butter_row.select_one('button[aria-label="Adjust Stock"]')
    order_btn = butter_row.select_one('button[aria-label="Adjust On Order"]')
    assert receipt_btn["data-open-stock-dialog"] == "kw-stock-receipt-dialog"
    assert adjust_btn["data-open-stock-dialog"] == "kw-stock-adjust-dialog"
    assert order_btn["data-open-stock-dialog"] == "kw-stock-on-order-dialog"
    assert order_btn["data-current-on-order"] == "6"
    for btn in (receipt_btn, adjust_btn, order_btn):
        assert btn["data-product-id"] == BUTTER
        assert btn["data-version"] == "2"
        assert btn["data-product-name"] == "Butter"
        assert btn.select_one("svg") is not None

    removed_row = table.select_one('tr[data-product-id="PRODUCT#removed"]')
    assert removed_row is not None
    assert "Removed from catalog" in removed_row.get_text()
    assert removed_row.select_one("button[data-open-stock-dialog]") is None
    assert "kw-table--stack-mobile" in (table.get("class") or [])
    for td in table.select("td"):
        assert td.get("data-label")
    action_tds = [td for td in table.select("td") if td.get("data-label") == "Actions"]
    assert len(action_tds) == 2 * len(table.select("tbody tr"))
    assert all("kw-td--actions" in (td.get("class") or []) for td in action_tds)
    assert all(
        "kw-stock-col-compact" in (td.get("class") or []) or "kw-stock-col-detail" in (td.get("class") or [])
        for td in table.select("td")
    )

    for did, err_id, post_suffix in (
        ("kw-stock-receipt-dialog", "kw-stock-dialog-error-receipt", "/receipts"),
        ("kw-stock-adjust-dialog", "kw-stock-dialog-error-adjust", "/adjustments"),
        ("kw-stock-on-order-dialog", "kw-stock-dialog-error-on-order", "/council-on-order"),
    ):
        dlg = soup.select_one(f"dialog#{did}.kw-dialog")
        assert dlg is not None
        form = dlg.select_one("form")
        assert form["hx-post"] == f"/api/ui/inventory/unit-campaigns/{UC_BARE}{post_suffix}"
        assert form["hx-target"] == "#kw-uc-tab-panel"
        assert form["hx-swap"] == "innerHTML"
        for attr in ("hx-target-409", "hx-target-422", "hx-target-error"):
            assert form[attr] == f"#{err_id}"
        err_div = dlg.select_one(f"div#{err_id}[data-dialog-error]")
        assert err_div is not None
        for hidden in ("productId", "expectedVersion", "idempotencyKey"):
            inp = dlg.select_one(f'input[type="hidden"][name="{hidden}"]')
            assert inp is not None
        assert dlg.select_one("[data-stock-dialog-product]") is not None
    assert soup.select_one('#kw-stock-adjust-dialog textarea[name="reason"]').has_attr("required")
    assert not soup.select_one('#kw-stock-receipt-dialog textarea[name="reason"]').has_attr("required")
    assert not soup.select_one('#kw-stock-on-order-dialog textarea[name="reason"]').has_attr("required")
    assert soup.select_one("#kw-stock-on-order-dialog [data-stock-dialog-current]") is not None
    assert soup.select_one('#kw-stock-receipt-dialog input[name="quantity"]')["min"] == "1"
    assert soup.select_one('#kw-stock-adjust-dialog input[name="quantityDelta"]') is not None

    # Physical stock basis swaps primary/secondary labels.
    _units().update_item(
        Key={"pk": UNIT_PK, "sk": "METADATA"},
        UpdateExpression="SET councilNeedBasis = :b",
        ExpressionAttributeValues={":b": "PHYSICAL_STOCK"},
    )
    resp_phys = _ui_call("GET", f"{BASE_UI}/stock")
    soup_phys = BeautifulSoup(resp_phys["body"], "html.parser")
    detail_phys = [th.get_text(strip=True) for th in soup_phys.select("th.kw-stock-col-detail")]
    assert "Council Need (Physical Stock)" in detail_phys and "Council Need (After Assignments)" in detail_phys

    # Empty catalog products state.
    _catalogs().update_item(
        Key={"catalogId": CATALOG_ID},
        UpdateExpression="SET products = :p",
        ExpressionAttributeValues={":p": []},
    )
    _ledger().delete_item(Key={"pk": UC_PK, "sk": "CUSTODY#PROFILE#ghost#PRODUCT#removed"})
    _ledger().delete_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_2}#{BUTTER}"})
    _ledger().delete_item(Key={"pk": UC_PK, "sk": f"BAL#{BUTTER}"})
    _ledger().delete_item(Key={"pk": UC_PK, "sk": f"ALLOC#{BUTTER}#EVENT#e1"})
    resp_empty = _ui_call("GET", f"{BASE_UI}/stock")
    assert resp_empty["statusCode"] == 200
    assert "No catalog products found" in resp_empty["body"]

    # Legacy panel route retired.
    legacy = _ui_call("GET", f"{BASE_UI}/panel")
    assert legacy["statusCode"] in (404, 405)


def test_stock_modal_mutations_success_inline_errors_and_ooc() -> None:
    _seed_base(basis="PHYSICAL_STOCK")
    # Receipt 201-equivalent UI 200.
    rcpt = _ui_call(
        "POST",
        f"{BASE_UI}/receipts",
        form={"productId": BUTTER, "quantity": "10", "expectedVersion": "0", "reason": "Opening"},
    )
    assert rcpt["statusCode"] == 200
    assert "Receipt recorded" in rcpt["body"]
    assert "HX-Retarget" not in rcpt["headers"]
    assert "data-kw-unit-campaign-panel" in rcpt["body"]

    # VERSION_MISMATCH inside modal -> 409 validation_alert (no retarget), input preserved via modal staying open.
    stale_rcpt = _ui_call(
        "POST",
        f"{BASE_UI}/receipts",
        form={"productId": BUTTER, "quantity": "1", "expectedVersion": "0"},
    )
    assert stale_rcpt["statusCode"] == 409
    assert "HX-Retarget" not in stale_rcpt["headers"]
    assert "kw-callout--error" in stale_rcpt["body"]
    assert "kw-stock-table" not in stale_rcpt["body"]

    # Non-version CONFLICT (adjustment exceeding sellable) -> 409 inline alert.
    short_adj = _ui_call(
        "POST",
        f"{BASE_UI}/adjustments",
        form={"productId": BUTTER, "quantityDelta": "-99", "reason": "Too much", "expectedVersion": "1"},
    )
    assert short_adj["statusCode"] == 409
    assert "Insufficient sellable Kernel stock" in short_adj["body"]

    # INVALID_INPUT blank adjustment reason -> 422 inline alert.
    blank_reason = _ui_call(
        "POST",
        f"{BASE_UI}/adjustments",
        form={"productId": BUTTER, "quantityDelta": "-1", "reason": "  ", "expectedVersion": "1"},
    )
    assert blank_reason["statusCode"] == 422
    assert "kw-callout--error" in blank_reason["body"]

    # Non-integer quantityDelta parse error inside payload lambda -> 422 inline alert.
    bad_int = _ui_call(
        "POST",
        f"{BASE_UI}/adjustments",
        form={"productId": BUTTER, "quantityDelta": "abc", "reason": "r", "expectedVersion": "1"},
    )
    assert bad_int["statusCode"] == 422

    # Valid adjustment and signed council-on-order delta (positive & negative, 409 below zero, 422 zero delta).
    adj = _ui_call(
        "POST",
        f"{BASE_UI}/adjustments",
        form={"productId": BUTTER, "quantityDelta": "-2", "reason": "Gift", "expectedVersion": "1"},
    )
    assert adj["statusCode"] == 200 and "Inventory adjustment recorded" in adj["body"]

    coo = _ui_call(
        "POST",
        f"{BASE_UI}/council-on-order",
        form={"productId": BUTTER, "quantityDelta": "5", "expectedVersion": "2"},
    )
    assert coo["statusCode"] == 200 and "Council on order updated" in coo["body"]
    coo_dec = _ui_call(
        "POST",
        f"{BASE_UI}/council-on-order",
        form={"productId": BUTTER, "quantityDelta": "-2", "expectedVersion": "3"},
    )
    assert coo_dec["statusCode"] == 200
    coo_below = _ui_call(
        "POST",
        f"{BASE_UI}/council-on-order",
        form={"productId": BUTTER, "quantityDelta": "-10", "expectedVersion": "4"},
    )
    assert coo_below["statusCode"] == 409
    coo_zero = _ui_call(
        "POST",
        f"{BASE_UI}/council-on-order",
        form={"productId": BUTTER, "quantityDelta": "0", "expectedVersion": "4"},
    )
    assert coo_zero["statusCode"] == 422

    # Non-handled AppError (unknown product -> INVALID_INPUT is handled; NOT_FOUND re-raises -> 404).
    missing_catalog = patch.object(
        rest_inventory, "_load_catalog", side_effect=AppError(ErrorCode.NOT_FOUND, "Catalog gone")
    )
    with missing_catalog:
        nf = _ui_call(
            "POST",
            f"{BASE_UI}/receipts",
            form={"productId": BUTTER, "quantity": "1", "expectedVersion": "1"},
        )
    assert nf["statusCode"] == 404


def test_custody_tab_issue_dialog_grouping_banner_and_batch_returns() -> None:
    _seed_base(is_active=False)
    _seed_bal(BUTTER, 10, version=2)
    _seed_bal(CARAMEL, 5, version=1)
    _seed_custody(SCOUT_1, BUTTER, 3, version=2)
    _seed_custody(SCOUT_1, CARAMEL, 2, version=1)
    _seed_custody(SCOUT_2, BUTTER, 4, version=3)
    _seed_custody(SCOUT_2, "PRODUCT#removed", 1, version=1)

    page = _ui_call("GET", f"{BASE_UI}/custody")
    assert page["statusCode"] == 200
    body = page["body"]
    _assert_clean_urls_and_hygiene(body)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    soup = BeautifulSoup(body, "html.parser")

    issue_trigger = soup.select_one("button[data-open-custody-issue-dialog]")
    assert issue_trigger is not None and "Issue Stock to Scout" in issue_trigger.get_text()

    dlg = soup.select_one("dialog#kw-issue-custody-dialog.kw-dialog")
    assert dlg is not None
    form = dlg.select_one("form")
    for attr in ("hx-target-422", "hx-target-409", "hx-target-error"):
        target = form[attr].lstrip("#")
        assert dlg.select_one(f'[id="{target}"][data-dialog-error]') is not None
    scout_opts = [o["value"] for o in dlg.select('select[name="profileId"] option')]
    assert SCOUT_1 in scout_opts and SCOUT_2 not in scout_opts
    prod_opts = dlg.select('select[name="productId"] option[data-version]')
    assert {o["value"] for o in prod_opts} == {BUTTER, CARAMEL}
    assert all(o["data-version"] for o in prod_opts)
    assert dlg.select_one('input[type="hidden"][name="expectedBalanceVersion"]') is not None
    assert dlg.select_one('input[type="hidden"][name="idempotencyKey"]') is not None
    assert dlg.select_one('input[name="quantity"]')["min"] == "1"
    assert not dlg.select_one('textarea[name="reason"]').has_attr("required")

    # Amber banner with anchor to removed scout card.
    banner = soup.select_one(".kw-alert-amber")
    assert banner is not None
    anchor = banner.select_one("a")
    assert anchor["href"] == f"#kw-custody-scout-{SCOUT_2_BARE}"

    cards = soup.select("article.kw-custody-scout-card")
    assert len(cards) == 2
    first_heading = cards[0].select_one("h3").get_text(strip=True)
    assert first_heading.endswith("· 5 in custody")
    removed_card = soup.select_one(f"#kw-custody-scout-{SCOUT_2_BARE}")
    assert removed_card is not None
    assert removed_card.select_one(".kw-chip").get_text(strip=True) == "Removed"
    assert "Blake Scout · 5 in custody" in removed_card.get_text()

    return_form = removed_card.select_one("form")
    assert return_form["hx-post"] == f"/api/ui/inventory/unit-campaigns/{UC_BARE}/custody/return"
    assert return_form.select_one('input[type="hidden"][name="profileId"]')["value"] == SCOUT_2
    for attr in ("hx-target-422", "hx-target-409", "hx-target-error"):
        err_sel = return_form[attr].lstrip("#")
        assert removed_card.select_one(f"#{err_sel}") is not None
    qty_inputs = return_form.select('input[name="quantity"]')
    assert len(qty_inputs) == 2
    for qi in qty_inputs:
        assert qi["min"] == "1" and not qi.has_attr("required")
        assert not qi.get("value")
        assert "kw-custody-qty-input" in (qi.get("class") or [])
    assert return_form.select_one('input[name="productId"]') is not None
    assert return_form.select_one('input[name="expectedBalanceVersion"]') is not None
    assert return_form.select_one('input[name="expectedCustodyVersion"]') is not None
    reason_input = return_form.select_one('input[type="text"][name="reason"]')
    assert reason_input is not None and reason_input.get("placeholder") == "Optional note"
    assert reason_input["maxlength"] == "500"
    assert return_form.select_one('textarea[name="reason"]') is None
    reason_box = reason_input.find_parent("div", class_="kw-input-box")
    assert reason_box is not None and "kw-input-box--multiline" not in (reason_box.get("class") or [])
    table_el = return_form.select_one("table")
    assert "kw-table--stack-mobile" in (table_el.get("class") or [])
    expected_custody_labels = ["Product", "With Scout", "Return Quantity"]
    assert all(
        [td.get("data-label") for td in tr.select("td")] == expected_custody_labels
        for tr in table_el.select("tbody tr")
    )
    assert "Return to Unit stock" in return_form.select_one('button[type="submit"]').get_text()

    # Atomic multi-product form return from SCOUT_1 card (BUTTER qty 2, CARAMEL blank skipped).
    form_multi = [
        ("profileId", SCOUT_1),
        ("productId", BUTTER),
        ("quantity", "2"),
        ("expectedBalanceVersion", "2"),
        ("expectedCustodyVersion", "2"),
        ("productId", CARAMEL),
        ("quantity", ""),
        ("expectedBalanceVersion", "1"),
        ("expectedCustodyVersion", "1"),
        ("reason", "Scout returned butter"),
    ]
    resp_ret = _ui_form_pairs(f"{BASE_UI}/custody/return", form_multi)
    assert resp_ret["statusCode"] == 200
    assert "Scout custody returned" in resp_ret["body"]
    assert _ledger().get_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}"})["Item"]["withScoutQty"] == 1
    assert _ledger().get_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_1}#{CARAMEL}"})["Item"]["withScoutQty"] == 2

    # All blank/zero quantities on batch form -> 422 validation alert with exact message.
    blank_resp = _ui_form_pairs(
        f"{BASE_UI}/custody/return", [("profileId", SCOUT_2), ("productId", BUTTER), ("quantity", "")]
    )
    assert blank_resp["statusCode"] == 422
    assert "Enter at least one return quantity" in blank_resp["body"]

    # Single-product JSON form and batch JSON forwarded cleanly; stale version -> 409 inline; insufficient -> 409.
    butter_ver = int(_ledger().get_item(Key={"pk": UC_PK, "sk": f"BAL#{BUTTER}"})["Item"]["version"])
    single_json = _ui_call(
        "POST",
        f"{BASE_UI}/custody/return",
        json_body={"profileId": SCOUT_2, "productId": BUTTER, "quantity": 1, "expectedBalanceVersion": butter_ver},
    )
    assert single_json["statusCode"] == 200
    batch_json = _ui_call(
        "POST",
        f"{BASE_UI}/custody/return",
        json_body={
            "profileId": SCOUT_2,
            "items": [{"productId": "PRODUCT#removed", "quantity": 1}],
        },
    )
    assert batch_json["statusCode"] == 200

    # Custody issue modal success + 422 inline + 409 inline.
    issue_ok = _ui_call(
        "POST",
        f"{BASE_UI}/custody/issue",
        form={"profileId": SCOUT_1, "productId": CARAMEL, "quantity": "1", "expectedBalanceVersion": "1"},
    )
    assert issue_ok["statusCode"] == 200
    assert "Scout custody issued" in issue_ok["body"]
    assert "kw-custody-scout-card" in issue_ok["body"]

    issue_bad_scout = _ui_call(
        "POST",
        f"{BASE_UI}/custody/issue",
        form={"profileId": SCOUT_2, "productId": CARAMEL, "quantity": "1", "expectedBalanceVersion": "2"},
    )
    assert issue_bad_scout["statusCode"] == 409
    assert "Cannot issue custody to a removed Scout" in issue_bad_scout["body"]

    issue_bad_int = _ui_call(
        "POST",
        f"{BASE_UI}/custody/issue",
        form={"profileId": SCOUT_1, "productId": CARAMEL, "quantity": "abc", "expectedBalanceVersion": "2"},
    )
    assert issue_bad_int["statusCode"] == 422

    # After removing all REMOVED scout custody, amber banner disappears.
    _ledger().delete_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_2}#{BUTTER}"})
    _ledger().delete_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_2}#PRODUCT#removed"})
    page_clean = _ui_call("GET", f"{BASE_UI}/custody")
    assert BeautifulSoup(page_clean["body"], "html.parser").select_one(".kw-alert-amber") is None

    # Custody empty state.
    _ledger().delete_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}"})
    _ledger().delete_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_1}#{CARAMEL}"})
    page_empty = _ui_call("GET", f"{BASE_UI}/custody")
    assert "No Scouts currently hold" in page_empty["body"]


def test_fulfillment_tab_redaction_modals_clean_urls_and_actions() -> None:
    _seed_base()
    empty = _ui_call("GET", f"{BASE_UI}/fulfillment")
    assert empty["statusCode"] == 200
    assert "No individual Scout orders" in empty["body"]
    assert BeautifulSoup(empty["body"], "html.parser").select_one("#kw-fulfill-line-dialog") is not None

    fulfillments = [
        {
            "fulfillmentId": "ful-ks-1",
            "recordType": "FULFILLMENT",
            "lineItemId": "line-1",
            "productId": BUTTER,
            "quantity": 1,
            "source": "KERNEL_STOCK",
            "movementId": "m-ks-1",
            "actorAccountId": f"ACCOUNT#{OWNER_SUB}",
            "actorLabel": "admin@example.com",
            "createdAt": "2026-10-01T00:30:00Z",
            "reason": "",
        },
        {
            "fulfillmentId": "ful-sc-1",
            "recordType": "FULFILLMENT",
            "lineItemId": "line-1",
            "productId": BUTTER,
            "quantity": 1,
            "source": "SCOUT_CUSTODY",
            "movementId": "m-sc-1",
            "actorAccountId": f"ACCOUNT#{OWNER_SUB}",
            "actorLabel": "admin@example.com",
            "createdAt": "2026-10-01T01:00:00Z",
            "reason": "",
        },
        {
            "fulfillmentId": "ful-cd-1",
            "recordType": "FULFILLMENT",
            "lineItemId": "line-1",
            "productId": BUTTER,
            "quantity": 1,
            "source": "COUNCIL_DIRECT",
            "movementId": "m-cd-1",
            "actorAccountId": f"ACCOUNT#{OWNER_SUB}",
            "actorLabel": "admin@example.com",
            "createdAt": "2026-10-01T02:00:00Z",
            "reason": "",
        },
        {
            "fulfillmentId": "rev-sc-1",
            "recordType": "REVERSAL",
            "reversalOfFulfillmentId": "ful-sc-1",
            "lineItemId": "line-1",
            "productId": BUTTER,
            "quantity": 1,
            "source": "SCOUT_CUSTODY",
            "movementId": "m-rev-1",
            "actorAccountId": f"ACCOUNT#{OWNER_SUB}",
            "actorLabel": "admin@example.com",
            "createdAt": "2026-10-01T03:00:00Z",
            "reason": "Undone",
        },
    ]
    _seed_order(fv=3, fulfilled=2, fulfillments=fulfillments)
    page = _ui_call("GET", f"{BASE_UI}/fulfillment")
    assert page["statusCode"] == 200
    body = page["body"]
    _assert_clean_urls_and_hygiene(body)
    for pii in (
        "Confidential Buyer",
        "3035550111",
        "confidential@example.com",
        "1 Private Way",
        "Private note",
        "private-receipt-token",
        "totalAmountCents",
    ):
        assert pii not in body

    soup = BeautifulSoup(body, "html.parser")
    heading_el = soup.select_one("h3")
    heading = heading_el.get_text(strip=True)
    assert heading.startswith("Avery ") and "Ordered Oct 1, 2026" in heading and ORDER_1 not in heading
    assert heading.endswith("· Order #1")
    header_row = heading_el.find_parent("div", class_="kw-unit-table-meta")
    assert header_row is not None and "kw-unit-table-meta--inline" in (header_row.get("class") or [])
    assert header_row.select_one(".kw-chip") is not None
    order_card = heading_el.find_parent("article")
    assert "kw-order-fulfillment-card" in (order_card.get("class") or [])
    assert "Version " not in order_card.get_text(" ", strip=True)
    assert order_card.select_one(".kw-fulfillment-history") is not None
    history_heading = order_card.select_one(".kw-fulfillment-history h4")
    assert history_heading is not None
    assert history_heading.get_text(strip=True) == f"Fulfillment History — {heading.split('· ')[-1]}"
    tables = order_card.select("table")
    assert len(tables) == 2
    for t in tables:
        assert "kw-table--stack-mobile" in (t.get("class") or [])
        for td in t.select("td"):
            assert td.get("data-label")
    for t, expected_labels in zip(
        tables,
        (
            ["Product", "Ordered", "Fulfilled", "Remaining", "Action"],
            ["Product", "Type", "Source", "Quantity", "Actor", "Date", "Action"],
        ),
        strict=True,
    ):
        for tr in t.select("tbody tr"):
            assert [td.get("data-label") for td in tr.select("td")] == expected_labels
        action_cells = t.select("td.kw-td--actions")
        assert action_cells and all(td["data-label"] == "Action" for td in action_cells)

    hist_text = soup.get_text()
    assert "Kernel Stock" in hist_text
    assert "Council Direct" in hist_text and "Scout Custody" in hist_text
    assert "Reversal" in hist_text and "-1" in hist_text
    assert soup.select_one('tr[data-fulfillment-id="ful-sc-1"]') is not None
    # Already-reversed fulfillment shows Reversed chip instead of Reverse button.
    rev_row = soup.select_one('tr[data-fulfillment-id="ful-sc-1"]')
    assert rev_row.select_one("button[data-open-reverse-dialog]") is None
    assert "Reversed" in rev_row.get_text()

    reverse_btns = soup.select("button[data-open-reverse-dialog]")
    assert reverse_btns and all("data-summary" in b.attrs and "data-expected-version" in b.attrs for b in reverse_btns)

    # Dialog contracts.
    f_dlg = soup.select_one("dialog#kw-fulfill-line-dialog.kw-dialog")
    f_form = f_dlg.select_one("form")
    for attr in ("hx-target-409", "hx-target-422", "hx-target-error"):
        err_target = f_dlg.select_one(f_form[attr])
        assert err_target is not None and err_target.has_attr("data-dialog-error")
    src_sel = f_dlg.select('select[name="source"] option')
    assert [o["value"] for o in src_sel] == ["", "KERNEL_STOCK", "COUNCIL_DIRECT"]
    assert [o.get_text() for o in src_sel] == ["Select stock source…", "Kernel Stock", "Council Direct"]
    assert f_dlg.select_one("[data-fulfill-dialog-summary]") is not None
    for name in ("lineItemId", "expectedFulfillmentVersion", "idempotencyKey"):
        assert f_dlg.select_one(f'input[type="hidden"][name="{name}"]') is not None

    r_dlg = soup.select_one("dialog#kw-reverse-fulfillment-dialog.kw-dialog")
    r_form = r_dlg.select_one("form")
    for attr in ("hx-target-409", "hx-target-422", "hx-target-error"):
        err_target = r_dlg.select_one(r_form[attr])
        assert err_target is not None and err_target.has_attr("data-dialog-error")
    assert r_dlg.select_one('textarea[name="reason"]').has_attr("required")
    assert r_dlg.select_one("[data-reverse-dialog-summary]") is not None
    assert r_dlg.select_one('input[type="hidden"][name="expectedFulfillmentVersion"]') is not None
    assert r_dlg.select_one('input[type="hidden"][name="idempotencyKey"]') is not None

    # Fulfill via clean data-post-url (bare order suffix from url_id) -> 200 with overlay order on stale GSI.
    _seed_bal(BUTTER, 5, version=1)
    ful_btn = soup.select_one("button[data-open-fulfill-dialog]")
    assert ful_btn is not None
    assert ful_btn["data-line-item-id"] == "line-1"
    assert ful_btn["data-expected-version"] == "3"
    assert ful_btn["data-remaining"] == "1"
    assert ful_btn["data-summary"]
    assert "%23" not in ful_btn["data-post-url"]
    assert ful_btn["data-post-url"] == f"/api/ui/inventory/unit-campaigns/{UC_BARE}/orders/{ORDER_1_BARE}/fulfill"
    post_ful = _ui_call(
        "POST",
        ful_btn["data-post-url"],
        form={
            "lineItemId": ful_btn["data-line-item-id"],
            "source": "COUNCIL_DIRECT",
            "quantity": ful_btn["data-remaining"],
            "expectedFulfillmentVersion": ful_btn["data-expected-version"],
        },
    )
    assert post_ful["statusCode"] == 200
    assert "Order line fulfilled" in post_ful["body"]
    _assert_clean_urls_and_hygiene(post_ful["body"])

    # Stale fulfillment version -> 409 inline validation alert (modal stays open).
    stale_ful = _ui_call(
        "POST",
        ful_btn["data-post-url"],
        form={"lineItemId": "line-1", "source": "KERNEL_STOCK", "quantity": "1", "expectedFulfillmentVersion": "3"},
    )
    assert stale_ful["statusCode"] == 409
    assert "kw-callout--error" in stale_ful["body"] and "kw-callout--warning" not in stale_ful["body"]

    # Invalid manual source SCOUT_CUSTODY -> 422 inline.
    bad_source = _ui_call(
        "POST",
        ful_btn["data-post-url"],
        form={"lineItemId": "line-1", "source": "SCOUT_CUSTODY", "quantity": "1", "expectedFulfillmentVersion": "4"},
    )
    assert bad_source["statusCode"] == 422

    # Missing order -> 404 (NOT_FOUND re-raised through router).
    nf_ful = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{UC_BARE}/orders/ORDER%23camp-1%23missing/fulfill",
        form={"lineItemId": "line-1", "source": "KERNEL_STOCK", "quantity": "1", "expectedFulfillmentVersion": "0"},
    )
    assert nf_ful["statusCode"] == 404

    # Reverse via clean Reverse button data-post-url: blank reason -> 422, valid -> 200, already reversed -> 409.
    post_soup = BeautifulSoup(post_ful["body"], "html.parser")
    rev_buttons = post_soup.select("button[data-open-reverse-dialog]")
    assert rev_buttons
    rev_btn = rev_buttons[-1]
    rev_url = rev_btn["data-post-url"]
    assert "%23" not in rev_url
    blank_rev = _ui_call(
        "POST", rev_url, form={"expectedFulfillmentVersion": rev_btn["data-expected-version"], "reason": "  "}
    )
    assert blank_rev["statusCode"] == 422
    ok_rev = _ui_call(
        "POST",
        rev_url,
        form={"expectedFulfillmentVersion": rev_btn["data-expected-version"], "reason": "Buyer cancelled"},
    )
    assert ok_rev["statusCode"] == 200
    assert "Fulfillment reversed" in ok_rev["body"] and "Reversed" in ok_rev["body"]
    dup_rev = _ui_call(
        "POST",
        rev_url,
        form={"expectedFulfillmentVersion": str(int(rev_btn["data-expected-version"]) + 1), "reason": "Again"},
    )
    assert dup_rev["statusCode"] == 409 and "already been reversed" in dup_rev["body"]

    # PERF-2: override_order prepends fresh mutated order when GSI list is empty.
    fresh_fv = _orders().get_item(Key={"campaignId": CAMP_1, "orderId": ORDER_1})["Item"]["fulfillmentVersion"]
    with patch.object(
        rest_inventory, "list_unit_orders", return_value=rest_inventory.json_response({"orders": [], "nextToken": None})
    ):
        overlay_ful = _ui_call(
            "POST",
            ful_btn["data-post-url"],
            form={
                "lineItemId": "line-1",
                "source": "KERNEL_STOCK",
                "quantity": "1",
                "expectedFulfillmentVersion": str(fresh_fv),
            },
        )
    assert overlay_ful["statusCode"] == 200
    assert "Butter" in overlay_ful["body"]


def _ui_form_pairs(path: str, pairs: list[tuple[str, str]], sub: str = OWNER_SUB) -> dict[str, Any]:
    event = {
        "httpMethod": "POST",
        "path": path,
        "queryStringParameters": {},
        "headers": {
            "content-type": "application/x-www-form-urlencoded",
            "hx-request": "true",
            "x-requested-with": "fetch",
        },
        "body": urlencode(pairs),
        "requestContext": {
            "requestId": "req-pairs",
            "authorizer": {"claims": {"sub": sub, "email": "admin@example.com", "token_use": "id", "mfa": False}},
        },
    }
    return rest_inventory.lambda_handler(event, None)


def test_fulfillment_load_more_pagination() -> None:
    _seed_base()
    _seed_order(order_id="ORDER#camp-1#ui-o1", sort_ts="2026-10-01T00:00:00.000000Z")
    _seed_order(order_id="ORDER#camp-1#ui-o2", sort_ts="2026-10-02T00:00:00.000000Z")

    f1 = _ui_call("GET", f"{BASE_UI}/fulfillment", query={"limit": "1"})
    assert f1["statusCode"] == 200
    soup = BeautifulSoup(f1["body"], "html.parser")
    load_btn = soup.select_one("#kw-orders-load-more button")
    assert load_btn is not None and "Load More" in load_btn.get_text()
    assert load_btn["hx-target"] == "#kw-orders-list" and load_btn["hx-swap"] == "beforeend"
    for attr in ("hx-target-404", "hx-target-422", "hx-target-error"):
        assert load_btn[attr] == "#kw-fulfillment-error"
    assert load_btn["hx-disabled-elt"] == "this"

    f2 = _ui_call(
        "GET", f"{BASE_UI}/fulfillment", query={"limit": "1", "nextToken": f1_token(f1["body"]), "append": "1"}
    )
    assert f2["statusCode"] == 200
    assert "kw-orders-load-more" in f2["body"] and "hx-swap-oob=" in f2["body"]
    assert "<article" in f2["body"] and "data-kw-unit-campaign-panel" not in f2["body"]
    # Page 2 is ui-o1 (descending orderSortKey) and error IDs use orderId hex, not loop index.
    assert ui_inventory._order_error_id("ORDER#camp-1#ui-o1") in f2["body"]


def f1_token(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    hx_get = soup.select_one("#kw-orders-load-more button")["hx-get"]
    parsed = parse_qs(urlparse(hx_get).query)
    return parsed["nextToken"][0]


def test_movements_tab_filters_partials_deltas_and_load_more() -> None:
    _seed_base(timezone="America/Denver")
    for idx in range(5):
        _seed_mov(
            f"mv-{idx}",
            f"2026-10-01T1{idx}:00:00.000000Z",
            movement_type="RECEIPT" if idx % 2 == 0 else "CUSTODY_ISSUE",
            product_id=BUTTER if idx < 4 else CARAMEL,
            quantity_delta=5 if idx % 2 == 0 else -2,
            reason="Restock <b>note</b>" if idx == 4 else "",
            profile_id=SCOUT_1 if idx % 2 else None,
        )
    # Seed zero-delta movement for --zero class.
    _seed_mov(
        "mv-zero", "2026-10-01T16:00:00.000000Z", movement_type="ORDER_FULFILLMENT_COUNCIL_DIRECT", quantity_delta=0
    )
    _seed_mov(
        "mv-sale",
        "2026-10-01T17:00:00.000000Z",
        movement_type="SHOW_AND_SELL_SALE",
        quantity_delta=-1,
        reason="SHOW_AND_SELL_SALE SALE#sale-xyz",
    )

    # Initial tab renders movements.html with both filter selects + table wrap.
    tab = _ui_call("GET", f"{BASE_UI}/movements")
    assert tab["statusCode"] == 200
    _assert_clean_urls_and_hygiene(tab["body"])
    soup = BeautifulSoup(tab["body"], "html.parser")
    assert soup.select_one("select[name='productId']") is not None
    type_sel = soup.select_one("select[name='movementType']")
    assert type_sel is not None
    assert len(type_sel.select("option")) == len(inv_d.MOVEMENT_TYPES) + 1
    prod_sel = soup.select_one("select[name='productId']")
    for sel in (prod_sel, type_sel):
        assert sel["hx-get"] == f"/api/ui/inventory/unit-campaigns/{UC_BARE}/movements?partial=table"
        assert sel["hx-target"] == "#kw-movements-table-wrap"
        assert sel["hx-swap"] in ("outerHTML", "innerHTML")
        for sid in ("kw-movements-product-filter", "kw-movements-type-filter"):
            assert sid in sel["hx-include"]
    assert soup.select_one("#kw-movements-table-wrap") is not None
    assert soup.select_one("#kw-inventory-error") is not None
    assert "kw-movement-delta--pos" in tab["body"] and "kw-movement-delta--neg" in tab["body"]
    assert "kw-movement-delta--zero" in tab["body"]
    assert inv_d.format_movement_deltas(-2, 0, 0, 2) in tab["body"]
    assert "&lt;b&gt;note&lt;/b&gt;" in tab["body"] and "<b>note</b>" not in tab["body"]
    assert "Oct 1, 2026" in tab["body"] and ("MDT" in tab["body"] or "MST" in tab["body"])
    mov_table = soup.select_one("table.kw-table--stack-mobile")
    assert mov_table is not None
    expected_mov_labels = ["Timestamp", "Product", "Movement Type", "Deltas", "Actor", "Note"]
    assert all(
        [td.get("data-label") for td in tr.select("td")] == expected_mov_labels for tr in mov_table.select("tbody tr")
    )
    sale_row = soup.select_one('tr[data-movement-id="mv-sale"]')
    assert sale_row.select("td")[-1].get_text(strip=True) == "Booth sale recorded"
    assert "SALE#sale-xyz" not in tab["body"]
    zero_row = soup.select_one('tr[data-movement-id="mv-zero"]')
    assert zero_row.select("td")[-1].get_text(strip=True) == "—"

    # Partial table with active filters returns ONLY #kw-movements-table-wrap, preserving filters in Load More URL.
    part = _ui_call(
        "GET",
        f"{BASE_UI}/movements",
        query={"partial": "table", "limit": "1", "productId": BUTTER, "movementType": "RECEIPT"},
    )
    assert part["statusCode"] == 200
    part_soup = BeautifulSoup(part["body"], "html.parser")
    assert part_soup.select_one("select") is None
    wrap = part_soup.select_one("#kw-movements-table-wrap")
    assert wrap is not None
    lm_btn = part_soup.select_one("#kw-movements-load-more button")
    assert lm_btn is not None
    lm_qs = parse_qs(urlparse(lm_btn["hx-get"]).query)
    assert lm_qs["productId"] == [BUTTER] and lm_qs["movementType"] == ["RECEIPT"] and lm_qs["append"] == ["1"]

    # Append=1 fragment has <tr> rows and OOB load-more without table or wrap.
    app = _ui_call(
        "GET",
        f"{BASE_UI}/movements",
        query={
            "append": "1",
            "limit": "1",
            "nextToken": lm_qs["nextToken"][0],
            "productId": BUTTER,
            "movementType": "RECEIPT",
        },
    )
    assert app["statusCode"] == 200
    assert "<tr" in app["body"] and "<table" not in app["body"]
    assert "kw-movements-load-more" in app["body"] and 'hx-swap-oob="outerHTML"' in app["body"]

    # No movements -> empty state on table fragment; bad filter -> 400/422 propagated.
    empty = _ui_call("GET", f"{BASE_UI}/movements", query={"partial": "table", "movementType": "WE_OWE_CANCEL"})
    assert "No inventory movements recorded yet" in empty["body"]
    bad_filter = _ui_call("GET", f"{BASE_UI}/movements", query={"partial": "table", "movementType": "NOPE"})
    assert bad_filter["statusCode"] in (400, 422)


def test_movement_labels_and_template_hx_targets() -> None:
    assert set(ui_inventory._MOVEMENT_LABELS.keys()) == inv_d.MOVEMENT_TYPES
    _seed_base()
    for path in ("/stock", "/custody", "/fulfillment", "/movements"):
        resp = _ui_call("GET", f"{BASE_UI}{path}")
        assert resp["statusCode"] == 200
        for form in BeautifulSoup(resp["body"], "html.parser").select("form"):
            assert form.get("hx-target-error"), (path, form)


def test_ui_auth_before_parse_and_perf_single_verification() -> None:
    _seed_base()
    _seed_order()
    for path in (
        f"{BASE_UI}/receipts",
        f"{BASE_UI}/adjustments",
        f"{BASE_UI}/council-on-order",
        f"{BASE_UI}/custody/issue",
        f"{BASE_UI}/custody/return",
        f"{BASE_UI}/orders/{ENC_O1}/fulfill",
        f"{BASE_UI}/orders/{ENC_O1}/fulfillments/f1/reverse",
    ):
        event = {
            "httpMethod": "POST",
            "path": path,
            "queryStringParameters": {},
            "headers": {"content-type": "application/x-www-form-urlencoded", "hx-request": "true"},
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

    for path in (f"{BASE_UI}/stock", f"{BASE_UI}/custody", f"{BASE_UI}/movements", f"{BASE_UI}/fulfillment"):
        assert _ui_call("GET", path, sub="intruder-sub")["statusCode"] == 404

    with patch.object(
        ui_inventory.unit_auth,
        "verify_unit_campaign_admin",
        wraps=ui_inventory.unit_auth.verify_unit_campaign_admin,
    ) as mock_verify:
        receipt_resp = _ui_call(
            "POST",
            f"{BASE_UI}/receipts",
            form={"productId": BUTTER, "quantity": "10", "expectedVersion": "0"},
        )
    assert receipt_resp["statusCode"] == 200
    assert mock_verify.call_count == 1
    assert BeautifulSoup(receipt_resp["body"], "html.parser").select_one(f'tr[data-product-id="{BUTTER}"]') is not None

    # Custody issue duplicate idempotency replay through UI returns refreshed custody.html cleanly.
    issue_form = {
        "profileId": SCOUT_1,
        "productId": BUTTER,
        "quantity": "2",
        "expectedBalanceVersion": "1",
        "idempotencyKey": "ui-issue-replay-1",
    }
    first_issue = _ui_call("POST", f"{BASE_UI}/custody/issue", form=issue_form)
    dup_issue = _ui_call("POST", f"{BASE_UI}/custody/issue", form=issue_form)
    assert first_issue["statusCode"] == 200 and dup_issue["statusCode"] == 200
    assert _ledger().get_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}"})["Item"]["withScoutQty"] == 2
