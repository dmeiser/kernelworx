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
    assert ui_inventory._parse_int_field(7, "qty") == 7
    with pytest.raises(AppError):
        ui_inventory._parse_int_field(True, "qty")
    with pytest.raises(AppError):
        ui_inventory._parse_int_field("abc", "qty")
    with pytest.raises(AppError):
        ui_inventory._parse_int_field("   ", "qty")
    with pytest.raises(AppError):
        ui_inventory._parse_int_field(None, "qty")
    assert ui_inventory._parse_optional_int_field(None, "ver") is None
    assert ui_inventory._parse_optional_int_field("   ", "ver") is None
    assert ui_inventory._parse_optional_int_field("3", "ver") == 3
    assert ui_inventory._resolve_custody_version(UC_PK, None, BUTTER) == 0
    assert ui_inventory._resolve_custody_version(UC_PK, SCOUT_1, "  ") == 0
    assert ui_inventory._resolve_custody_version(UC_PK, SCOUT_1, BUTTER) == 0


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

    # VERSION_MISMATCH returns 409 with refreshed panel and HX-Retarget/HX-Reswap headers.
    stale = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/receipts",
        form={"productId": BUTTER, "quantity": "1", "expectedVersion": "0"},
    )
    assert stale["statusCode"] == 409
    assert stale["headers"]["HX-Retarget"] == "#kw-uc-tab-panel"
    assert stale["headers"]["HX-Reswap"] == "innerHTML"
    assert "updated elsewhere" in stale["body"]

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

    # Fulfill full quantity so line switches to Fulfilled chip.
    fulfilled = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        form={
            "lineItemId": "line-1",
            "source": "KERNEL_STOCK",
            "quantity": "3",
            "expectedFulfillmentVersion": "0",
        },
    )
    assert fulfilled["statusCode"] == 200
    assert "Order line fulfilled" in fulfilled["body"]
    soup = BeautifulSoup(fulfilled["body"], "html.parser")
    reverse_btn = soup.select_one('button[data-testid^="reverse-btn-"]')
    assert reverse_btn is not None
    fid = reverse_btn["data-testid"].removeprefix("reverse-btn-")

    # Stale fulfillment version triggers 409 refresh.
    stale = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fid}/reverse",
        form={"expectedFulfillmentVersion": "0"},
    )
    assert stale["statusCode"] == 409
    assert stale["headers"]["HX-Retarget"] == "#kw-uc-tab-panel"
    assert stale["headers"]["HX-Reswap"] == "innerHTML"
    assert "updated elsewhere" in stale["body"]

    # Valid reverse.
    reversed_resp = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fid}/reverse",
        form={"expectedFulfillmentVersion": "1"},
    )
    assert reversed_resp["statusCode"] == 200
    assert "Fulfillment reversed" in reversed_resp["body"]
    assert "Reversed" in reversed_resp["body"]

    # Non-version 409 (ALREADY_REVERSED) re-raises as validation alert.
    already = _ui_call(
        "POST",
        f"/api/ui/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fid}/reverse",
        form={"expectedFulfillmentVersion": "2"},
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
