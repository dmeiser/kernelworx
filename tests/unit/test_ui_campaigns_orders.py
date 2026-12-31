# cspell:ignore reswap
from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlencode

import boto3
import pytest
from bs4 import BeautifulSoup
from moto import mock_aws

from src.handlers import rest_campaigns_orders as mod
from src.handlers import ui_campaigns_orders as ui
from src.utils.dynamodb import reset_dynamodb_resource
from src.utils.errors import AppError, ErrorCode
from src.utils.http_router import HttpRequest
from src.utils.jinja import render_template
from src.utils.memory_cache import catalog_cache
from tests.unit.table_schemas import get_all_table_schemas

OWNER_ACCOUNT = "ACCOUNT#user-1"
OWNER_SUB = "user-1"
WRITER_ACCOUNT = "ACCOUNT#writer-1"
WRITER_SUB = "writer-1"
READER_ACCOUNT = "ACCOUNT#reader-1"
READER_SUB = "reader-1"
STRANGER_SUB = "stranger-1"


@pytest.fixture
def ddb(aws_credentials: None) -> Iterator[Any]:
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="us-east-1")
        for schema in get_all_table_schemas():
            resource.create_table(**schema).wait_until_exists()
        reset_dynamodb_resource()
        catalog_cache.clear()
        yield resource
        catalog_cache.clear()
        reset_dynamodb_resource()


def _seed_account(ddb: Any, account_id: str = OWNER_ACCOUNT, methods: list[dict[str, Any]] | None = None) -> None:
    ddb.Table("kernelworx-accounts-ue1-dev").put_item(
        Item={
            "accountId": account_id,
            "preferences": {
                "paymentMethods": methods
                if methods is not None
                else [{"name": "Venmo"}, {"name": "venmo"}, {"name": " "}, "bad-entry"]
            },
        }
    )


def _seed_profile(ddb: Any, owner: str = OWNER_ACCOUNT, profile_id: str = "PROFILE#p1", name: str = "Ada") -> None:
    ddb.Table("kernelworx-profiles-v2-ue1-dev").put_item(
        Item={"ownerAccountId": owner, "profileId": profile_id, "sellerName": name}
    )


def _seed_share(
    ddb: Any,
    profile_id: str,
    target_account: str,
    owner_account: str,
    permissions: list[str],
) -> None:
    ddb.Table("kernelworx-shares-ue1-dev").put_item(
        Item={
            "profileId": profile_id,
            "targetAccountId": target_account,
            "ownerAccountId": owner_account,
            "permissions": permissions,
        }
    )


def _seed_catalog(
    ddb: Any,
    catalog_id: str = "CATALOG#cat1",
    *,
    name: str = "Fall Catalog",
    owner: str = OWNER_ACCOUNT,
    catalog_type: str = "USER_CREATED",
    is_public: bool = False,
) -> None:
    ddb.Table("kernelworx-catalogs-ue1-dev").put_item(
        Item={
            "catalogId": catalog_id,
            "catalogName": name,
            "catalogType": catalog_type,
            "ownerAccountId": owner,
            "isPublic": is_public,
            "isPublicStr": "true" if is_public else "false",
            "products": [
                {"productId": "PRODUCT#p1", "productName": "Popcorn", "priceCents": 1000, "sortOrder": 0},
                {"productId": "PRODUCT#p2", "productName": "Caramel", "priceCents": 1500, "sortOrder": 1},
            ],
            "isDeleted": False,
            "createdAt": "2026-01-01T00:00:00.000000Z",
        }
    )


def _seed_campaign(
    ddb: Any,
    profile_id: str = "PROFILE#p1",
    campaign_id: str = "CAMPAIGN#c1",
    *,
    name: str = "Fall Sale",
    year: int = 2026,
    is_active: bool = True,
    catalog_id: str = "CATALOG#cat1",
    **extra: Any,
) -> None:
    ddb.Table("kernelworx-campaigns-v2-ue1-dev").put_item(
        Item={
            "profileId": profile_id,
            "campaignId": campaign_id,
            "campaignName": name,
            "campaignYear": year,
            "catalogId": catalog_id,
            "isActive": is_active,
            "totalOrders": 0,
            "totalRevenueCents": 0,
            **extra,
        }
    )


def _seed_order(
    ddb: Any,
    campaign_id: str = "CAMPAIGN#c1",
    order_id: str = "ORDER#c1#o1",
    profile_id: str = "PROFILE#p1",
    **extra: Any,
) -> None:
    ddb.Table("kernelworx-orders-v2-ue1-dev").put_item(
        Item={
            "campaignId": campaign_id,
            "orderId": order_id,
            "profileId": profile_id,
            "customerName": "Grace Hopper",
            "customerPhone": "+15551234567",
            "orderDate": "2026-09-10",
            "paymentMethod": "Cash",
            "lineItems": [
                {
                    "lineItemId": "li-1",
                    "productId": "PRODUCT#p1",
                    "productName": "Popcorn",
                    "quantity": 2,
                    "pricePerUnitCents": 1000,
                    "subtotalCents": 2000,
                    "fulfilledQuantity": 0,
                }
            ],
            "totalAmountCents": 2000,
            "fulfillmentVersion": 0,
            "fulfillments": [],
            **extra,
        }
    )


def _call_ui(
    method: str,
    path: str,
    *,
    form: list[tuple[str, str]] | None = None,
    json_body: Any = None,
    query: dict[str, str] | None = None,
    headers_extra: dict[str, str] | None = None,
    sub: str = OWNER_SUB,
) -> tuple[int, str, dict[str, str]]:
    headers = {"hx-request": "true", "x-requested-with": "fetch", **(headers_extra or {})}
    if json_body is not None:
        headers["content-type"] = "application/json"
        body = json.dumps(json_body)
    elif form is not None:
        headers["content-type"] = "application/x-www-form-urlencoded"
        body = urlencode(form)
    else:
        body = ""
    event = {
        "httpMethod": method,
        "path": path,
        "headers": headers,
        "queryStringParameters": query or {},
        "requestContext": {"authorizer": {"claims": {"sub": sub, "token_use": "id", "mfa": False}}, "requestId": "r1"},
        "body": body,
    }
    resp = mod.lambda_handler(event, None)
    return resp["statusCode"], resp.get("body", ""), resp["headers"]


def test_ui_campaign_routes_are_no_store_no_mfa_and_static_first() -> None:
    specs = [s for s in mod.router.list_routes() if s.pattern.startswith("/api/ui/campaigns")]
    for spec in specs:
        assert spec.cache_control == "no-store"
        assert spec.require_mfa is False
    patterns = [s.pattern for s in specs]
    assert patterns.index("/api/ui/campaigns/create") < patterns.index("/api/ui/campaigns/{campaignId}/shell")
    assert patterns.index("/api/ui/campaigns/by-profile/{profileId}") < patterns.index(
        "/api/ui/campaigns/{campaignId}/shell"
    )
    assert patterns.index("/api/ui/campaigns/orders/{orderId}/edit") < patterns.index(
        "/api/ui/campaigns/{campaignId}/orders"
    )
    assert ("GET", "/api/ui/campaigns/{campaignId}/catalog-options") in {(s.method, s.pattern) for s in specs}


def test_create_campaign_page_and_post_and_by_profile(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1", "Ada")
    _seed_profile(ddb, "ACCOUNT#other", "PROFILE#p2", "Shared Kid")
    _seed_share(ddb, "PROFILE#p2", OWNER_ACCOUNT, "ACCOUNT#other", ["WRITE"])
    _seed_share(ddb, "PROFILE#p3", OWNER_ACCOUNT, "ACCOUNT#other", ["READ"])
    _seed_share(ddb, "PROFILE#p4", OWNER_ACCOUNT, "", ["WRITE"])
    _seed_share(ddb, "PROFILE#p5", OWNER_ACCOUNT, "ACCOUNT#other", ["WRITE"])
    _seed_catalog(ddb, "CATALOG#cat1", name="Mine")
    _seed_catalog(
        ddb, "CATALOG#cat-m", name="Official", owner="ACCOUNT#admin", catalog_type="ADMIN_MANAGED", is_public=True
    )
    _seed_catalog(
        ddb, "CATALOG#cat-m-own", name="Own Official", owner=OWNER_ACCOUNT, catalog_type="ADMIN_MANAGED", is_public=True
    )

    status, html, _ = _call_ui(
        "GET",
        "/api/ui/campaigns/create",
        query={"profileId": "PROFILE#p1", "catalogId": "CATALOG#cat1"},
    )
    assert status == 200
    assert "kw-create-campaign-form" in html
    assert "kw-create-section" in html
    assert "kw-btn--min-120" in html
    assert html.count("kw-divider--full") == 5
    assert "Ada (Owner)" in html
    assert "Shared Kid (Shared)" in html
    assert "Official (Official)" in html
    for expected_ut in ("District", "Council", "Other"):
        assert f'<option value="{expected_ut}">{expected_ut}</option>' in html

    s_default, html_default, _ = _call_ui("GET", "/api/ui/campaigns/create")
    assert s_default == 200
    assert '<option value="PROFILE#p1" selected>' in html_default
    assert '<option value=""></option>' in html_default
    assert "disabled" in html_default

    s_empty_prof, html_empty_prof, _ = _call_ui("GET", "/api/ui/campaigns/create", sub=STRANGER_SUB)
    assert s_empty_prof == 200
    assert "No profiles available" not in html_empty_prof
    assert '<option value=""></option>' in html_empty_prof

    s_post, _, h_post = _call_ui(
        "POST",
        "/api/ui/campaigns",
        form=[
            ("profileId", "PROFILE#p1"),
            ("catalogId", "CATALOG#cat1"),
            ("campaignName", "Spring Sale"),
            ("campaignYear", "2026"),
            ("startDate", "2026-03-01"),
            ("unitType", "Pack"),
            ("unitNumber", "42"),
            ("city", "Austin"),
            ("state", "TX"),
        ],
    )
    assert s_post == 200
    assert "HX-Redirect" not in h_post
    nav_post = json.loads(h_post["HX-Trigger"])["kw:navigate"]
    assert nav_post["path"].startswith("/scouts/p1/campaigns/") and nav_post["path"].endswith("/orders")
    assert "#" not in nav_post["path"] and "%23" not in nav_post["path"] and "CAMPAIGN#" not in nav_post["path"]
    assert nav_post["toast"] == "Campaign created."
    assert nav_post["severity"] == "success"
    assert nav_post["replace"] is False
    assert nav_post["refreshShell"] is False

    s_post_min, _, _ = _call_ui(
        "POST",
        "/api/ui/campaigns",
        form=[
            ("profileId", "PROFILE#p1"),
            ("catalogId", "CATALOG#cat1"),
            ("campaignName", "Minimal Sale"),
            ("campaignYear", "2026"),
        ],
    )
    assert s_post_min == 200

    s_json, _, h_json = _call_ui(
        "POST",
        "/api/ui/campaigns",
        json_body={
            "profileId": "PROFILE#p1",
            "catalogId": "CATALOG#cat1",
            "campaignName": "JSON Sale",
            "campaignYear": 2026,
        },
    )
    assert s_json == 200 and "HX-Redirect" not in h_json
    assert json.loads(h_json["HX-Trigger"])["kw:navigate"]["toast"] == "Campaign created."

    s_bad_int, _, _ = _call_ui(
        "POST",
        "/api/ui/campaigns",
        form=[
            ("profileId", "PROFILE#p1"),
            ("catalogId", "CATALOG#cat1"),
            ("campaignName", "Bad"),
            ("campaignYear", "abc"),
        ],
    )
    assert s_bad_int == 422

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#inactive", name="Old Sale", year=2024, is_active=False)
    s_list, html_list, _ = _call_ui("GET", "/api/ui/campaigns/by-profile/PROFILE%23p1")
    assert s_list == 200
    assert "kw-card--elevated" not in html_list
    assert "kw-card kw-profile-card" in html_list
    assert "Active Campaigns" in html_list
    assert "Inactive Campaigns" in html_list
    assert "<span>Old Sale</span> <span>2024</span>" in html_list
    assert "kw-scout-campaigns-shell" not in html_list
    assert 'data-nav="/scouts/p1/campaigns/inactive/orders"' in html_list

    for template_name, ctx in (
        (
            "catalogs/table.html",
            {
                "catalogs": [
                    {
                        "previewId": "CATALOG#cat-1",
                        "catalogId": "CATALOG#cat-1",
                        "catalogName": "Cat",
                        "products": [],
                        "createdDisplay": "Jan 1, 2026",
                    }
                ],
                "in_use_ids": set(),
                "owned_ids": set(),
                "active_tab": "mine",
            },
        ),
        (
            "catalogs/preview.html",
            {"catalog": {"catalogId": "CATALOG#cat-1", "catalogName": "Cat", "products": []}, "product_count": 0},
        ),
    ):
        frag = render_template(template_name, **ctx)
        assert "cat-1" in frag
        for tag in BeautifulSoup(frag, "html.parser").select("[data-nav], [href]"):
            target = tag.get("data-nav") or tag.get("href")
            assert "#" not in target and "%23" not in target and "CATALOG#" not in target

    s_nf, html_nf, _ = _call_ui("GET", "/api/ui/campaigns/by-profile/PROFILE%23p1", sub=STRANGER_SUB)
    assert s_nf == 404
    assert "Profile not found or you don't have access to this profile." in html_nf

    def _boom(*_args: Any, **_kwargs: Any) -> str:
        raise AppError(ErrorCode.INVALID_INPUT, "bad id")

    monkeypatch.setattr(mod, "_require_profile_read", _boom)
    s_err, _, _ = _call_ui("GET", "/api/ui/campaigns/by-profile/PROFILE%23p1")
    assert s_err == 422


def test_shell_orders_editor_summary_and_reports(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_account(ddb)
    _seed_profile(ddb)
    _seed_share(ddb, "PROFILE#p1", READER_ACCOUNT, OWNER_ACCOUNT, ["READ"])
    _seed_share(ddb, "PROFILE#p1", WRITER_ACCOUNT, OWNER_ACCOUNT, ["WRITE"])
    _seed_catalog(ddb)
    _seed_campaign(ddb, startDate="2026-09-01", endDate="2026-10-01")
    _seed_campaign(ddb, campaign_id="CAMPAIGN#c-start", startDate="2026-09-01")
    _seed_campaign(ddb, campaign_id="CAMPAIGN#c-no-date")

    s_shell, html_shell, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/shell", query={"tab": "summary"})
    assert s_shell == 200
    assert "Scouts" in html_shell
    assert "Ada" in html_shell
    assert "Fall Sale 2026" in html_shell
    assert "Back to campaigns" in html_shell
    assert 'role="tablist"' in html_shell
    assert '<div id="kw-campaign-tab-panel"></div>' in html_shell
    assert "September 1, 2026 - October 1, 2026" in html_shell
    assert 'id="kw-campaign-shell-breadcrumb-current"' in html_shell
    assert 'id="kw-campaign-shell-header"' in html_shell
    assert "Settings" in html_shell
    assert 'data-nav="/scouts/p1/campaigns/c1/orders"' in html_shell
    for el in BeautifulSoup(html_shell, "html.parser").select("[data-nav], [href]"):
        target = el.get("data-nav") or el.get("href")
        assert "#" not in target and "%23" not in target

    _, html_reader_shell, _ = _call_ui(
        "GET", "/api/ui/campaigns/CAMPAIGN%23c-start/shell", query={"tab": "bogus"}, sub=READER_SUB
    )
    assert "Settings" not in html_reader_shell
    assert "September 1, 2026" in html_reader_shell

    _, html_nodate, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c-no-date/shell")
    assert "Fall Sale 2026" in html_nodate

    _seed_order(ddb, order_id="ORDER#c1#o1", orderSource="PUBLIC", status="NEW")
    _seed_order(ddb, order_id="ORDER#c1#o2", customerName="Ada Two", paymentMethod="OldMethod", lineItems="bad")
    _seed_order(
        ddb,
        order_id="ORDER#c1#o3",
        customerName="Bob",
        lineItems=[
            "bad-line",
            {"productId": "PRODUCT#p2", "productName": "Caramel", "quantity": 1, "subtotalCents": 1500},
        ],
        totalAmountCents=1500,
        status="CONFIRMED",
    )

    s_orders, html_orders, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/orders")
    assert s_orders == 200
    assert "New Order" in html_orders
    assert 'data-testid="order-status-chip"' in html_orders
    assert "kw-chip--warning-filled" in html_orders
    assert '<span class="kw-chip__label">New</span>' in html_orders
    assert 'data-testid="confirm-payment-button"' in html_orders
    assert 'id="kw-order-confirm-error-1"' in html_orders
    assert 'hx-target-409="#kw-order-confirm-error-1"' in html_orders
    assert 'id="kw-order-delete-error-1"' in html_orders
    assert 'hx-target-409="#kw-order-delete-error-1"' in html_orders
    assert "kw-icon-btn--xs" in html_orders
    assert "kw-chip--success" in html_orders
    assert "Payment confirmed" in html_orders
    assert "kw-orders-summary-panel" in html_orders
    assert "kw-stat-grid-4" in html_orders
    assert "kw-stat-icon--primary" in html_orders
    assert "kw-stat-icon--success" in html_orders
    assert "kw-stat-icon--info" in html_orders
    assert "kw-stat-icon--warning" not in html_orders
    assert '<span class="kw-chip"><span class="kw-chip__label">OldMethod</span></span>' in html_orders
    assert 'data-nav="/scouts/p1/campaigns/c1/orders/new"' in html_orders
    assert 'data-nav="/scouts/p1/campaigns/c1/orders/o1/edit"' in html_orders
    assert 'hx-patch="/api/ui/campaigns/orders/ORDER%23c1%23o1"' in html_orders
    assert 'hx-delete="/api/ui/campaigns/orders/ORDER%23c1%23o1"' in html_orders

    s_clean_edit, html_clean_edit, _ = _call_ui("GET", "/api/ui/campaigns/orders/o1/edit", query={"campaignId": "c1"})
    assert s_clean_edit == 200 and "Edit Order" in html_clean_edit
    assert 'hx-patch="/api/ui/campaigns/orders/ORDER%23c1%23o1"' in html_clean_edit
    assert 'data-nav="/scouts/p1/campaigns/c1/orders"' in html_clean_edit

    _, html_reader_orders, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/orders", sub=READER_SUB)
    assert "New Order" not in html_reader_orders

    monkeypatch.setattr(
        mod,
        "list_campaign_orders",
        lambda _req: (
            mod.json_response({"orders": [], "nextToken": "tok"})
            if "nextToken" not in _req.query_params
            else mod.json_response({"orders": []})
        ),
    )
    assert (
        ui._load_all_orders(
            HttpRequest(
                method="GET",
                path="/api/ui/campaigns/CAMPAIGN%23c1/orders",
                raw_path="/api/ui/campaigns/CAMPAIGN%23c1/orders",
                path_params={"campaignId": "CAMPAIGN#c1"},
                query_params={},
                headers={},
                body_raw="",
                json_body=None,
                claims={},
                caller_sub=OWNER_SUB,
                caller_account_id=OWNER_ACCOUNT,
                is_admin=False,
                has_mfa=False,
                is_htmx=True,
                request_id="r",
            ),
            "CAMPAIGN#c1",
        )
        == []
    )
    monkeypatch.undo()

    s_new, html_new, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/orders/new")
    assert s_new == 200
    assert "Create Order" in html_new
    assert "Venmo" in html_new
    assert '<select class="kw-select" name="productId" title="Product">' in html_new
    assert "kw-breadcrumbs--sm" in html_new
    assert "kw-order-address-row" in html_new
    assert 'data-enable-submit-min="1"' in html_new
    assert "kw-icon-btn--xs" in html_new
    assert "kw-icon-btn--edge-start" not in html_new

    s_edit, html_edit, _ = _call_ui("GET", "/api/ui/campaigns/orders/ORDER%23c1%23o1/edit")
    assert s_edit == 200
    assert "Edit Order" in html_edit
    assert "Update Order" in html_edit

    s_edit_empty, html_edit_empty, _ = _call_ui("GET", "/api/ui/campaigns/orders/ORDER%23c1%23o2/edit")
    assert s_edit_empty == 200
    assert "Edit Order" in html_edit_empty

    s_create_o, _, h_create_o = _call_ui(
        "POST",
        "/api/ui/campaigns/CAMPAIGN%23c1/orders",
        form=[
            ("customerName", "Alan Turing"),
            ("customerPhone", "555-222-3333"),
            ("street", "1 Main St"),
            ("city", "Austin"),
            ("state", "TX"),
            ("zipCode", "78701"),
            ("paymentMethod", "Cash"),
            ("productId", ""),
            ("quantity", "1"),
            ("lineItemId", ""),
            ("productId", "PRODUCT#p1"),
            ("quantity", "2"),
            ("lineItemId", ""),
            ("productId", "PRODUCT#p2"),
            ("quantity", "1"),
            ("lineItemId", "li-new"),
            ("notes", "Leave at porch"),
        ],
    )
    assert s_create_o == 200 and "HX-Redirect" not in h_create_o
    assert json.loads(h_create_o["HX-Trigger"])["kw:navigate"]["toast"] == "Order created."
    assert json.loads(h_create_o["HX-Trigger"])["kw:navigate"]["path"] == "/scouts/p1/campaigns/c1/orders"

    s_create_j, _, h_create_j = _call_ui(
        "POST",
        "/api/ui/campaigns/CAMPAIGN%23c1/orders",
        json_body={
            "customerName": "Json Buyer",
            "orderDate": "2026-09-12",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": "PRODUCT#p1", "quantity": 1}],
        },
    )
    assert s_create_j == 200 and "HX-Redirect" not in h_create_j
    assert json.loads(h_create_j["HX-Trigger"])["kw:navigate"]["toast"] == "Order created."

    s_confirm_form, html_confirm_form, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/orders/ORDER%23c1%23o1",
        form=[("status", "CONFIRMED")],
        sub=WRITER_SUB,
    )
    assert s_confirm_form == 200
    assert "Payment confirmed." in html_confirm_form

    _seed_order(ddb, order_id="ORDER#c1#o-json-confirm", orderSource="PUBLIC", status="NEW")
    s_confirm, html_confirm, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/orders/ORDER%23c1%23o-json-confirm",
        json_body={"status": "CONFIRMED"},
        sub=WRITER_SUB,
    )
    assert s_confirm == 200
    assert "Payment confirmed." in html_confirm

    s_patch_form, _, h_patch_form = _call_ui(
        "PATCH",
        "/api/ui/campaigns/orders/ORDER%23c1%23o1",
        form=[("customerName", "Grace Updated"), ("paymentMethod", "Check")],
    )
    assert s_patch_form == 200 and "HX-Redirect" not in h_patch_form
    assert json.loads(h_patch_form["HX-Trigger"])["kw:navigate"]["toast"] == "Order updated."
    assert json.loads(h_patch_form["HX-Trigger"])["kw:navigate"]["path"] == "/scouts/p1/campaigns/c1/orders"

    s_clear_addr, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/orders/ORDER%23c1%23o1",
        form=[
            ("customerName", "Grace Updated"),
            ("paymentMethod", "Check"),
            ("street", ""),
            ("city", ""),
            ("state", ""),
            ("zipCode", ""),
        ],
    )
    assert s_clear_addr == 200
    cleared_item = ddb.Table("kernelworx-orders-v2-ue1-dev").get_item(
        Key={"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#c1#o1"}
    )["Item"]
    assert "customerAddress" not in cleared_item

    s_del, html_del, _ = _call_ui("DELETE", "/api/ui/campaigns/orders/ORDER%23c1%23o1")
    assert s_del == 200
    assert "Order deleted." in html_del

    s_sum, html_sum, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/summary")
    assert s_sum == 200
    assert "Total Sales" in html_sum
    assert "Total Orders" in html_sum
    assert "kw-stat-grid-4" in html_sum
    assert "kw-payment-methods-grid" in html_sum
    assert "kw-top-products-metrics" in html_sum
    assert "kw-stat-icon--primary" in html_sum
    assert "kw-stat-icon--success" in html_sum
    assert "kw-stat-icon--info" in html_sum
    assert "kw-gutter-bottom" in html_sum
    assert "(inactive)" in html_sum
    assert "$30.00" in html_sum
    assert "$80.00" in html_sum

    s_rep, html_rep, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/reports")
    assert s_rep == 200
    assert "<h5" in html_rep and "Reports" in html_rep
    assert "<kw-report-viewer" in html_rep
    assert 'data-campaign-id="CAMPAIGN#c1"' in html_rep
    assert 'data-profile-id="PROFILE#p1"' in html_rep


def test_settings_public_settings_and_delete_campaign(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_account(ddb)
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb, sharedCampaignCode="SHARED-1")

    s_set, html_set, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/settings")
    assert s_set == 200
    assert "Shared Campaign" in html_set
    assert 'class="kw-btn kw-btn--text"' in html_set
    assert "kw-paper--danger kw-paper--padded" in html_set
    assert "Manage Scout" in html_set
    assert 'data-nav="/scouts/p1/manage"' in html_set
    assert 'hx-get="/api/ui/campaigns/CAMPAIGN%23c1/catalog-options"' in html_set
    assert 'hx-trigger="load"' in html_set
    assert 'hx-swap="outerHTML"' in html_set
    assert 'hx-get="/api/ui/campaigns/CAMPAIGN%23c1/public-settings"' in html_set
    assert 'hx-trigger="load"' in html_set
    assert 'id="kw-campaign-settings-form"' in html_set
    assert 'hx-target="this"' in html_set
    assert 'hx-select="#kw-campaign-settings-form"' in html_set
    assert 'hx-disinherit="hx-select"' in html_set
    assert 'id="kw-delete-campaign-error"' in html_set
    assert 'hx-target-422="#kw-delete-campaign-error"' in html_set
    assert 'hx-target-409="#kw-delete-campaign-error"' in html_set
    assert 'hx-target-404="#kw-delete-campaign-error"' in html_set

    _seed_share(ddb, "PROFILE#p1", READER_ACCOUNT, OWNER_ACCOUNT, ["READ"])
    _seed_share(ddb, "PROFILE#p1", "ACCOUNT#empty-perm", OWNER_ACCOUNT, [])
    assert mod._profile_role("ACCOUNT#empty-perm", "PROFILE#p1") == "NONE"
    with pytest.raises(AppError) as nf_exc:
        mod._load_campaign_with_role(STRANGER_SUB, "CAMPAIGN#c1")
    assert nf_exc.value.error_code == ErrorCode.NOT_FOUND
    assert _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/settings", sub=READER_SUB)[0] == 403
    assert _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/catalog-options", sub=READER_SUB)[0] == 403
    assert _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/catalog-options", sub=STRANGER_SUB)[0] == 404

    s_opts, html_opts, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/catalog-options")
    assert s_opts == 200
    assert '<select id="kw-cs-catalog"' in html_opts
    assert "Catalog" in html_opts

    s_pub, html_pub, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/public-settings")
    assert s_pub == 200
    assert 'class="kw-paper kw-paper--padded-fixed" id="kw-public-settings-section"' in html_pub
    assert "Acknowledgements" in html_pub
    assert "Allowed Payment Methods" in html_pub
    assert "Venmo" in html_pub
    assert "Share link not available." in html_pub

    s_en, html_en, _ = _call_ui(
        "PUT",
        "/api/ui/campaigns/CAMPAIGN%23c1/public-settings",
        form=[
            ("action", "enable"),
            ("paymentAckAccepted", "true"),
            ("disclosureAckAccepted", "true"),
            ("allowedPaymentMethods", "Cash"),
            ("allowedPaymentMethods", "Venmo"),
        ],
        headers_extra={"host": "app.example.com", "x-forwarded-proto": "https"},
    )
    assert s_en == 200
    assert "Public orders enabled." in html_en
    assert "Share link not available." in html_en
    assert "<kw-share-qr" not in html_en
    assert "app.example.com" not in html_en

    s_fwd, html_fwd, _ = _call_ui(
        "GET",
        "/api/ui/campaigns/CAMPAIGN%23c1/public-settings",
        headers_extra={"x-forwarded-host": "localhost:4173", "host": "localhost:4566", "x-forwarded-proto": "http"},
    )
    assert s_fwd == 200
    assert "http://localhost:4173/o/c1/" in html_fwd

    s_bad_proto, html_bad_proto, _ = _call_ui(
        "GET",
        "/api/ui/campaigns/CAMPAIGN%23c1/public-settings",
        headers_extra={"x-forwarded-host": "localhost:4173", "x-forwarded-proto": "javascript"},
    )
    assert s_bad_proto == 200
    assert "http://localhost:4173/o/c1/" in html_bad_proto

    s_bad_port, html_bad_port, _ = _call_ui(
        "GET",
        "/api/ui/campaigns/CAMPAIGN%23c1/public-settings",
        headers_extra={"x-forwarded-host": "localhost:99999", "x-forwarded-proto": "http"},
    )
    assert s_bad_port == 200
    assert "Share link not available." in html_bad_port
    assert "<kw-share-qr" not in html_bad_port
    assert "99999" not in html_bad_port

    monkeypatch.setenv("SITE_URL", "invalid-url")
    s_bad_site, html_bad_site, _ = _call_ui(
        "GET",
        "/api/ui/campaigns/CAMPAIGN%23c1/public-settings",
        headers_extra={"x-forwarded-host": "localhost:4173", "x-forwarded-proto": "http"},
    )
    assert s_bad_site == 200
    assert "Share link not available." in html_bad_site
    assert "<kw-share-qr" not in html_bad_site
    assert "invalid-url" not in html_bad_site

    monkeypatch.setenv("SITE_URL", "https://site.example.org/")
    s_site, html_site, _ = _call_ui(
        "GET",
        "/api/ui/campaigns/CAMPAIGN%23c1/public-settings",
        headers_extra={"x-forwarded-host": "localhost:4173", "x-forwarded-proto": "http"},
    )
    assert s_site == 200
    assert "https://site.example.org/o/c1/" in html_site
    monkeypatch.delenv("SITE_URL")

    s_rot, html_rot, _ = _call_ui(
        "PUT",
        "/api/ui/campaigns/CAMPAIGN%23c1/public-settings",
        form=[
            ("action", "rotate"),
            ("allowedPaymentMethods", "Cash"),
        ],
        headers_extra={"x-forwarded-host": "localhost:4173", "x-forwarded-proto": "http"},
    )
    assert s_rot == 200
    assert "Share token rotated." in html_rot
    assert "http://localhost:4173/o/c1/" in html_rot

    s_dis, html_dis, _ = _call_ui(
        "PUT",
        "/api/ui/campaigns/CAMPAIGN%23c1/public-settings",
        form=[("action", "disable"), ("allowedPaymentMethods", "Cash")],
    )
    assert s_dis == 200
    assert "Public orders disabled." in html_dis

    s_pj, html_pj, _ = _call_ui(
        "PUT",
        "/api/ui/campaigns/CAMPAIGN%23c1/public-settings",
        json_body={"enabled": False, "allowedPaymentMethods": ["Cash"]},
    )
    assert s_pj == 200 and "Public order settings saved." in html_pj

    _seed_campaign(ddb, campaign_id="CAMPAIGN#c2", name="Regular")
    s_up1, html_up1, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        form=[
            ("campaignName", "Regular Updated"),
            ("catalogId", "CATALOG#cat1"),
            ("isActive", "true"),
            ("unitType", "Troop"),
            ("unitNumber", "7"),
            ("city", "Austin"),
            ("state", "TX"),
        ],
    )
    assert s_up1 == 200 and "Campaign updated." in html_up1
    assert 'data-nav="/scouts/p1/campaigns"' in html_up1
    assert '<div id="kw-campaign-settings-error" hx-swap-oob="innerHTML"></div>' in html_up1
    assert (
        '<span id="kw-campaign-shell-breadcrumb-current" class="kw-breadcrumbs__current" '
        'aria-current="page" hx-swap-oob="outerHTML">Regular Updated 2026</span>'
    ) in html_up1
    assert (
        '<div id="kw-campaign-shell-header" class="kw-card kw-page-header-card" hx-swap-oob="outerHTML">'
    ) in html_up1
    assert '<h1 class="kw-h4 kw-page-header__title">Regular Updated 2026</h1>' in html_up1
    assert (
        '<h6 id="kw-public-settings-heading" class="kw-h6 kw-gutter-bottom" hx-swap-oob="outerHTML">'
        "Share Link for Regular Updated</h6>"
    ) in html_up1
    assert (
        '<p id="kw-delete-campaign-prompt" class="kw-body1" hx-swap-oob="outerHTML">'
        'Are you sure you want to delete "Regular Updated"?'
    ) in html_up1
    assert 'id="kw-public-settings-heading"' in html_pub
    assert 'id="kw-delete-campaign-prompt"' in html_set

    _seed_share(ddb, "PROFILE#p1", "ACCOUNT#writer-1", OWNER_ACCOUNT, ["READ", "WRITE"])
    s_writer_up, html_writer_up, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        sub="writer-1",
        form=[
            ("campaignName", "Writer <b>Name</b>"),
            ("catalogId", "CATALOG#cat1"),
            ("isActive", "true"),
            ("startDate", "2026-09-01"),
            ("endDate", "2026-10-01"),
        ],
    )
    assert s_writer_up == 200
    assert 'id="kw-public-settings-heading"' not in html_writer_up
    assert "Writer &lt;b&gt;Name&lt;/b&gt;" in html_writer_up
    assert '<p class="kw-body1 kw-page-header__subtitle">September 1, 2026 - October 1, 2026</p>' in html_writer_up

    s_up2, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        form=[("campaignName", "Cleared Unit"), ("catalogId", "CATALOG#cat1"), ("unitType", "")],
    )
    assert s_up2 == 200

    s_bad_unit, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        form=[("campaignName", "Bad Unit"), ("catalogId", "CATALOG#cat1"), ("unitType", "Troop")],
    )
    assert s_bad_unit == 422

    s_bad_dates, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        form=[
            ("campaignName", "Bad Dates"),
            ("catalogId", "CATALOG#cat1"),
            ("startDate", "2026-10-10"),
            ("endDate", "2026-10-01"),
        ],
    )
    assert s_bad_dates == 422

    s_up3, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c1",
        form=[("campaignName", "Shared Updated"), ("catalogId", "CATALOG#cat1")],
    )
    assert s_up3 == 200

    s_upj, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        json_body={"campaignName": "JSON Updated"},
    )
    assert s_upj == 200

    ddb.Table("kernelworx-campaigns-v2-ue1-dev").update_item(
        Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c2"},
        UpdateExpression="SET startDate = :s, endDate = :e",
        ExpressionAttributeValues={":s": "2026-09-01", ":e": "2026-10-01"},
    )
    s_patch_inv_end, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        json_body={"endDate": "2026-08-15"},
    )
    assert s_patch_inv_end == 422
    s_patch_inv_start, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        json_body={"startDate": "2026-11-01"},
    )
    assert s_patch_inv_start == 422
    s_patch_clear_start, html_clear_start, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        json_body={"startDate": None},
    )
    assert s_patch_clear_start == 200
    assert '<p class="kw-body1 kw-page-header__subtitle">October 1, 2026</p>' in html_clear_start
    s_patch_clear_end, html_clear_end, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        json_body={"endDate": None},
    )
    assert s_patch_clear_end == 200
    assert "kw-page-header__subtitle" not in html_clear_end

    ddb.Table("kernelworx-campaigns-v2-ue1-dev").update_item(
        Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c2"},
        UpdateExpression="SET startDate = :s, endDate = :e",
        ExpressionAttributeValues={":s": "2026-09-01T00:00:00.000Z", ":e": "2026-10-01T00:00:00.000Z"},
    )
    s_patch_same_day, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        json_body={"endDate": "2026-09-01"},
    )
    assert s_patch_same_day == 200
    s_patch_prev_day, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/CAMPAIGN%23c2",
        json_body={"endDate": "2026-08-31"},
    )
    assert s_patch_prev_day == 422

    s_create_inv_form, _, _ = _call_ui(
        "POST",
        "/api/ui/campaigns",
        form=[
            ("profileId", "PROFILE#p1"),
            ("catalogId", "CATALOG#cat1"),
            ("campaignName", "Bad Dates Form"),
            ("campaignYear", "2026"),
            ("startDate", "2026-10-10"),
            ("endDate", "2026-10-01"),
        ],
    )
    assert s_create_inv_form == 422
    s_create_unit_form, _, _ = _call_ui(
        "POST",
        "/api/ui/campaigns",
        form=[
            ("profileId", "PROFILE#p1"),
            ("catalogId", "CATALOG#cat1"),
            ("campaignName", "Bad Unit Form"),
            ("campaignYear", "2026"),
            ("unitType", "Pack"),
        ],
    )
    assert s_create_unit_form == 422
    s_create_inv_json, _, _ = _call_ui(
        "POST",
        "/api/ui/campaigns",
        json_body={
            "profileId": "PROFILE#p1",
            "catalogId": "CATALOG#cat1",
            "campaignName": "Bad Dates JSON",
            "campaignYear": 2026,
            "startDate": "2026-10-10",
            "endDate": "2026-10-01",
        },
    )
    assert s_create_inv_json == 422
    s_create_unit_json, _, _ = _call_ui(
        "POST",
        "/api/ui/campaigns",
        json_body={
            "profileId": "PROFILE#p1",
            "catalogId": "CATALOG#cat1",
            "campaignName": "Bad Unit JSON",
            "campaignYear": 2026,
            "unitType": "Pack",
            "unitNumber": True,
            "city": "Austin",
            "state": "TX",
        },
    )
    assert s_create_unit_json == 422

    s_del, _, h_del = _call_ui("DELETE", "/api/ui/campaigns/CAMPAIGN%23c2")
    assert s_del == 200
    assert "HX-Redirect" not in h_del
    assert h_del["HX-Reswap"] == "none"
    del_nav = json.loads(h_del["HX-Trigger"])["kw:navigate"]
    assert del_nav["path"] == "/scouts/p1/campaigns"
    assert del_nav["toast"] == "Campaign deleted."
    assert del_nav["replace"] is True


def test_phase1_cleanups_concurrent_confirm_and_single_normalize(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb)
    _seed_order(ddb, order_id="ORDER#c1#pub1", orderSource="PUBLIC", status="NEW")

    calls = 0
    orig_norm = mod._normalize_order_date

    def _counting_norm(val: Any) -> tuple[str, str]:
        nonlocal calls
        calls += 1
        return orig_norm(val)

    monkeypatch.setattr(mod, "_normalize_order_date", _counting_norm)
    status_c, _, _ = _call_ui(
        "POST",
        "/api/ui/campaigns/CAMPAIGN%23c1/orders",
        json_body={
            "customerName": "Counted",
            "orderDate": "2026-09-15",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": "PRODUCT#p1", "quantity": 1}],
        },
    )
    assert status_c == 200
    assert calls == 1

    orig_commit = mod.TransactUnitOfWork.commit

    def _race_commit(self: Any) -> None:
        ddb.Table("kernelworx-orders-v2-ue1-dev").update_item(
            Key={"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#c1#pub1"},
            UpdateExpression="SET #s = :c, confirmedBy = :cb",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":c": "CONFIRMED", ":cb": "ACCOUNT#other"},
        )
        orig_commit(self)

    monkeypatch.setattr(mod.TransactUnitOfWork, "commit", _race_commit)
    status_r, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/orders/ORDER%23c1%23pub1",
        json_body={"status": "CONFIRMED"},
    )
    assert status_r == 409

    row = ddb.Table("kernelworx-orders-v2-ue1-dev").get_item(
        Key={"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#c1#pub1"}
    )["Item"]
    assert row["confirmedBy"] == "ACCOUNT#other"


def test_load_profile_row_missing_raises(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "_profile_owner_key", lambda _pid: "ACCOUNT#missing")
    with pytest.raises(AppError) as exc_info:
        ui._load_profile_row("PROFILE#missing")
    assert exc_info.value.error_code == ErrorCode.NOT_FOUND


def test_edit_order_campaign_id_fallback_and_errors(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb)
    _seed_order(ddb, campaign_id="CAMPAIGN#c1", order_id="ORDER#c1#o-bare")

    s_ok, html_ok, _ = _call_ui(
        "GET",
        "/api/ui/campaigns/orders/o-bare/edit",
        query={"campaignId": "c1"},
    )
    assert s_ok == 200
    assert "Edit Order" in html_ok

    s_prefixed, html_prefixed, _ = _call_ui(
        "GET",
        "/api/ui/campaigns/orders/o-bare/edit",
        query={"campaignId": "CAMPAIGN#c1"},
    )
    assert s_prefixed == 200
    assert "Edit Order" in html_prefixed

    s_no_camp, _, _ = _call_ui("GET", "/api/ui/campaigns/orders/missing/edit")
    assert s_no_camp == 404

    s_bad_composite, _, _ = _call_ui(
        "GET",
        "/api/ui/campaigns/orders/ORDER%23missing/edit",
        query={"campaignId": "c1"},
    )
    assert s_bad_composite == 404

    def _invalid_order(_order_id: str) -> dict[str, Any]:
        raise AppError(ErrorCode.INVALID_INPUT, "bad order")

    monkeypatch.setattr(mod, "_load_order", _invalid_order)
    with pytest.raises(AppError) as exc_info:
        ui._load_order_for_edit("o-bare", "c1")
    assert exc_info.value.error_code == ErrorCode.INVALID_INPUT


def test_editor_preserves_legacy_options_settings_catalog_and_campaign_pagination(
    ddb: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_catalog(ddb, catalog_id="CATALOG#cat-shared", name="Shared Private", owner="ACCOUNT#other", is_public=False)
    _seed_campaign(ddb, catalogId="CATALOG#cat-shared")
    _seed_order(
        ddb,
        order_id="ORDER#c1#legacy",
        paymentMethod="OldVenmo",
        customerAddress={"street": "1 Main", "city": "Toronto", "state": "ON", "zipCode": "M5V"},
        lineItems=[
            {
                "lineItemId": "l1",
                "productId": "PRODUCT#retired",
                "productName": "Retired Tin",
                "quantity": 1,
                "pricePerUnitCents": 1500,
                "subtotalCents": 1500,
            },
        ],
    )
    assert ui._missing_order_products({"lineItems": ["not-a-mapping"]}, {}) == []

    s_edit, html_edit, _ = _call_ui("GET", "/api/ui/campaigns/orders/ORDER%23c1%23legacy/edit")
    assert s_edit == 200
    assert 'value="OldVenmo" selected' in html_edit
    assert 'value="PRODUCT#retired"' in html_edit
    assert "Retired Tin" in html_edit
    assert 'value="ON" selected' in html_edit

    s_settings, html_settings, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/settings")
    assert s_settings == 200
    assert 'value="CATALOG#cat-shared" selected' in html_settings
    assert 'hx-get="/api/ui/campaigns/CAMPAIGN%23c1/catalog-options"' in html_settings
    s_opts, html_opts, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/catalog-options")
    assert s_opts == 200
    assert 'value="CATALOG#cat-shared" selected' in html_opts
    assert "Shared Private" in html_opts

    pages = [
        {
            "campaigns": [
                {
                    "campaignId": "CAMPAIGN#a",
                    "campaignName": "Camp A",
                    "campaignYear": 2026,
                    "totalOrders": 0,
                    "totalRevenueCents": 0,
                    "isActive": True,
                }
            ],
            "nextToken": "tok-2",
        },
        {
            "campaigns": [
                {
                    "campaignId": "CAMPAIGN#b",
                    "campaignName": "Camp B",
                    "campaignYear": 2025,
                    "totalOrders": 1,
                    "totalRevenueCents": 1000,
                    "isActive": False,
                }
            ],
            "nextToken": None,
        },
    ]
    seen_tokens: list[str | None] = []

    def _fake_list_campaigns(req: HttpRequest, _pid: str) -> Any:
        seen_tokens.append(req.query_params.get("nextToken"))
        return mod.json_response(pages.pop(0))

    monkeypatch.setattr(mod, "_list_campaigns_by_profile_impl", _fake_list_campaigns)
    s_list, _, _ = _call_ui("GET", "/api/ui/campaigns/by-profile/PROFILE%23p1")
    assert s_list == 200
    assert seen_tokens == [None, "tok-2"]


def test_ui_campaign_json_patch_guards_and_fresh_managed_catalogs(ddb: Any) -> None:
    from decimal import Decimal

    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(
        ddb,
        campaign_id="CAMPAIGN#json-unit",
        unitType="Pack",
        unitNumber=Decimal(7),
        city="Denver",
        state="CO",
    )
    assert _call_ui("PATCH", "/api/ui/campaigns/CAMPAIGN%23json-unit", json_body={"city": "Boulder"})[0] == 200
    assert _call_ui("PATCH", "/api/ui/campaigns/CAMPAIGN%23json-unit", json_body={"city": None})[0] == 422
    _seed_campaign(ddb, campaign_id="CAMPAIGN#json-no-unit")
    assert _call_ui("PATCH", "/api/ui/campaigns/CAMPAIGN%23json-no-unit", json_body={"unitType": "Troop"})[0] == 422

    _seed_campaign(
        ddb,
        campaign_id="CAMPAIGN#json-shared",
        sharedCampaignCode="SHARED-JSON",
        unitType="Pack",
        unitNumber=Decimal(5),
        city="Austin",
        state="TX",
    )
    for field, val in (("unitType", "Troop"), ("unitNumber", 8), ("city", "Dallas"), ("state", "OK")):
        assert _call_ui("PATCH", "/api/ui/campaigns/CAMPAIGN%23json-shared", json_body={field: val})[0] == 422
    stored = ddb.Table("kernelworx-campaigns-v2-ue1-dev").get_item(
        Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#json-shared"}
    )["Item"]
    assert stored["city"] == "Austin"
    assert (
        _call_ui("PATCH", "/api/ui/campaigns/CAMPAIGN%23json-shared", json_body={"campaignName": "New Name"})[0] == 200
    )

    catalog_cache.set("managed:all", [])
    _seed_catalog(
        ddb,
        catalog_id="CATALOG#fresh-m",
        name="Fresh Managed",
        owner="ACCOUNT#admin",
        catalog_type="ADMIN_MANAGED",
        is_public=True,
    )
    s_create, html_create, _ = _call_ui("GET", "/api/ui/campaigns/create")
    assert s_create == 200 and "Fresh Managed" in html_create
    s_opts, html_opts, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23json-no-unit/catalog-options")
    assert s_opts == 200 and "Fresh Managed" in html_opts


def test_order_editor_custody_toggle_and_form_submission(ddb: Any) -> None:
    _seed_account(ddb)
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb, campaign_id="CAMPAIGN#unjoined")
    _seed_campaign(ddb, campaign_id="CAMPAIGN#joined")
    _seed_order(ddb, campaign_id="CAMPAIGN#joined", order_id="ORDER#joined#o1")

    units_table = ddb.Table("kernelworx-units-ue1-dev")
    units_table.put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#joined",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#ui-1",
            "unitId": "UNIT#u1",
        }
    )
    units_table.put_item(Item={"pk": "UC#ui-1", "sk": "METADATA", "unitId": "UNIT#u1", "isActive": True})
    units_table.put_item(
        Item={
            "pk": "UC#ui-1",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#joined",
            "status": "ACTIVE",
        }
    )

    s_unjoined, html_unjoined, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23unjoined/orders/new")
    assert s_unjoined == 200
    assert 'data-testid="consume-scout-custody-toggle"' not in html_unjoined
    assert "Consume With Scout custody stock" not in html_unjoined

    s_edit, html_edit, _ = _call_ui("GET", "/api/ui/campaigns/orders/ORDER%23joined%23o1/edit")
    assert s_edit == 200
    assert 'data-testid="consume-scout-custody-toggle"' not in html_edit
    assert "Consume With Scout custody stock" not in html_edit

    s_empty, html_empty, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23joined/orders/new")
    assert s_empty == 200
    assert 'data-testid="consume-scout-custody-toggle"' in html_empty
    assert "Consume With Scout custody stock" in html_empty
    empty_soup = BeautifulSoup(html_empty, "html.parser")
    toggle = empty_soup.find("input", id="kw-consume-scout-custody")
    assert toggle is not None and toggle.has_attr("checked")
    assert empty_soup.find("input", attrs={"name": "idempotencyKey"}) is not None
    assert "No stock currently in Scout custody" in html_empty

    ledger = ddb.Table("kernelworx-unit-campaign-ledger-ue1-dev")
    ledger.put_item(
        Item={
            "pk": "UC#ui-1",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1",
            "productId": "PRODUCT#p1",
            "withScoutQty": 4,
            "version": 1,
        }
    )
    ledger.put_item(
        Item={
            "pk": "UC#ui-1",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p2",
            "productId": "PRODUCT#p2",
            "withScoutQty": 0,
            "version": 1,
        }
    )
    ledger.put_item(
        Item={
            "pk": "UC#ui-1",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#mystery",
            "withScoutQty": 2,
            "version": 1,
        }
    )

    s_bal, html_bal, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23joined/orders/new")
    assert s_bal == 200
    assert 'data-testid="consume-scout-custody-toggle"' in html_bal
    assert "Popcorn: 4" in html_bal
    assert "PRODUCT#mystery: 2" in html_bal
    assert "Caramel:" not in html_bal
    assert "No stock currently in Scout custody" not in html_bal
    assert html_bal.index("Popcorn: 4") < html_bal.index("PRODUCT#mystery: 2")

    s_post_cb, _, h_post_cb = _call_ui(
        "POST",
        "/api/ui/campaigns/CAMPAIGN%23joined/orders",
        form=[
            ("customerName", "Custody Buyer"),
            ("paymentMethod", "Cash"),
            ("productId", "PRODUCT#p1"),
            ("quantity", "3"),
            ("consumeScoutCustody", "true"),
        ],
    )
    assert s_post_cb == 200
    assert json.loads(h_post_cb["HX-Trigger"])["kw:navigate"]["toast"] == "Order created."

    orders = ddb.Table("kernelworx-orders-v2-ue1-dev").query(
        KeyConditionExpression="campaignId = :c",
        ExpressionAttributeValues={":c": "CAMPAIGN#joined"},
    )["Items"]
    cb_order = next(o for o in orders if o["customerName"] == "Custody Buyer")
    assert cb_order["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert int(cb_order["lineItems"][0]["fulfilledQuantity"]) == 3

    s_post_mode, _, _ = _call_ui(
        "POST",
        "/api/ui/campaigns/CAMPAIGN%23joined/orders",
        form=[
            ("customerName", "Mode Buyer"),
            ("paymentMethod", "Cash"),
            ("productId", "PRODUCT#p1"),
            ("quantity", "2"),
            ("fulfillmentMode", "CONSUME_SCOUT_CUSTODY"),
        ],
    )
    assert s_post_mode == 200
    orders_after = ddb.Table("kernelworx-orders-v2-ue1-dev").query(
        KeyConditionExpression="campaignId = :c",
        ExpressionAttributeValues={":c": "CAMPAIGN#joined"},
    )["Items"]
    mode_order = next(o for o in orders_after if o["customerName"] == "Mode Buyer")
    assert mode_order["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert int(mode_order["lineItems"][0]["fulfilledQuantity"]) == 1

    s_patch, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/orders/ORDER%23joined%23o1",
        form=[
            ("customerName", "Grace Edited"),
            ("paymentMethod", "Cash"),
            ("consumeScoutCustody", "true"),
        ],
    )
    assert s_patch == 200
    edited = ddb.Table("kernelworx-orders-v2-ue1-dev").get_item(
        Key={"campaignId": "CAMPAIGN#joined", "orderId": "ORDER#joined#o1"}
    )["Item"]
    assert "fulfillmentMode" not in edited


def test_order_editor_hides_custody_card_when_uc_inactive_or_member_removed(ddb: Any) -> None:
    _seed_account(ddb)
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb, campaign_id="CAMPAIGN#inactive-uc")
    _seed_campaign(ddb, campaign_id="CAMPAIGN#removed-mem")
    units_table = ddb.Table("kernelworx-units-ue1-dev")
    ledger_table = ddb.Table("kernelworx-unit-campaign-ledger-ue1-dev")

    units_table.put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#inactive-uc",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#ui-off",
            "unitId": "UNIT#u1",
        }
    )
    units_table.put_item(Item={"pk": "UC#ui-off", "sk": "METADATA", "unitId": "UNIT#u1", "isActive": False})
    units_table.put_item(
        Item={
            "pk": "UC#ui-off",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#inactive-uc",
            "status": "ACTIVE",
        }
    )
    ledger_table.put_item(
        Item={
            "pk": "UC#ui-off",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1",
            "productId": "PRODUCT#p1",
            "withScoutQty": 4,
            "version": 1,
        }
    )

    s_off, html_off, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23inactive-uc/orders/new")
    assert s_off == 200
    assert 'data-testid="consume-scout-custody-toggle"' not in html_off
    assert "Consume With Scout custody stock" not in html_off

    units_table.put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#removed-mem",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#ui-rem",
            "unitId": "UNIT#u1",
        }
    )
    units_table.put_item(Item={"pk": "UC#ui-rem", "sk": "METADATA", "unitId": "UNIT#u1", "isActive": True})
    units_table.put_item(
        Item={
            "pk": "UC#ui-rem",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#removed-mem",
            "status": "REMOVED",
        }
    )
    ledger_table.put_item(
        Item={
            "pk": "UC#ui-rem",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1",
            "productId": "PRODUCT#p1",
            "withScoutQty": 4,
            "version": 1,
        }
    )

    s_rem, html_rem, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23removed-mem/orders/new")
    assert s_rem == 200
    assert 'data-testid="consume-scout-custody-toggle"' not in html_rem
    assert "Consume With Scout custody stock" not in html_rem


def test_edit_order_sanitizes_order_view_and_shell_opportunities_link(
    ddb: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_account(ddb)
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb, campaign_id="CAMPAIGN#unjoined")
    _seed_campaign(ddb, campaign_id="CAMPAIGN#joined")
    _seed_campaign(ddb, campaign_id="CAMPAIGN#inactive-uc")
    _seed_campaign(ddb, campaign_id="CAMPAIGN#removed-mem")
    _seed_order(
        ddb,
        campaign_id="CAMPAIGN#joined",
        order_id="ORDER#joined#sanitized",
        receiptToken="secret-receipt",
        fulfillments=[
            {
                "fulfillmentId": "f1",
                "recordType": "FULFILLMENT",
                "lineItemId": "li-1",
                "productId": "PRODUCT#p1",
                "quantity": 1,
                "source": "KERNEL_STOCK",
                "actorLabel": "admin@example.com",
                "actorAccountId": "ACCOUNT#admin",
            }
        ],
    )

    units_table = ddb.Table("kernelworx-units-ue1-dev")
    units_table.put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#joined",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#opp-active",
            "unitId": "UNIT#u1",
        }
    )
    units_table.put_item(Item={"pk": "UC#opp-active", "sk": "METADATA", "unitId": "UNIT#u1", "isActive": True})
    units_table.put_item(
        Item={
            "pk": "UC#opp-active",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#joined",
            "status": "ACTIVE",
        }
    )
    units_table.put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#inactive-uc",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#opp-off",
            "unitId": "UNIT#u1",
        }
    )
    units_table.put_item(Item={"pk": "UC#opp-off", "sk": "METADATA", "unitId": "UNIT#u1", "isActive": False})
    units_table.put_item(
        Item={
            "pk": "UC#opp-off",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#inactive-uc",
            "status": "ACTIVE",
        }
    )
    units_table.put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#removed-mem",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#opp-rem",
            "unitId": "UNIT#u1",
        }
    )
    units_table.put_item(Item={"pk": "UC#opp-rem", "sk": "METADATA", "unitId": "UNIT#u1", "isActive": True})
    units_table.put_item(
        Item={
            "pk": "UC#opp-rem",
            "sk": "MEMBER#PROFILE#p1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#removed-mem",
            "status": "REMOVED",
        }
    )

    # Ensure edit_order_ui passes sanitized _order_view(order) into _load_editor_context.
    captured_orders: list[Any] = []
    orig_load_editor = ui._load_editor_context

    def _spy_load_editor(campaign: Any, order: Any) -> dict[str, Any]:
        captured_orders.append(order)
        return orig_load_editor(campaign, order)

    monkeypatch.setattr(ui, "_load_editor_context", _spy_load_editor)
    s_edit, _, _ = _call_ui("GET", "/api/ui/campaigns/orders/ORDER%23joined%23sanitized/edit")
    assert s_edit == 200
    assert len(captured_orders) == 1
    assert "receiptToken" not in captured_orders[0]
    assert "actorLabel" not in captured_orders[0]["fulfillments"][0]
    assert "actorAccountId" not in captured_orders[0]["fulfillments"][0]

    # Retired per-campaign Opportunities link never renders on campaign shell for any role.
    _seed_share(ddb, "PROFILE#p1", WRITER_ACCOUNT, OWNER_ACCOUNT, ["WRITE"])
    _seed_share(ddb, "PROFILE#p1", READER_ACCOUNT, OWNER_ACCOUNT, ["READ"])
    for sub in (OWNER_SUB, WRITER_SUB, READER_SUB):
        s_shell, html_shell, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23joined/shell", sub=sub)
        assert s_shell == 200
        assert "show-sell-opportunities-link" not in html_shell
        assert "/opportunities" not in html_shell
        assert "Show &amp; Sell Opportunities" not in html_shell

    for cid in ("CAMPAIGN%23unjoined", "CAMPAIGN%23inactive-uc", "CAMPAIGN%23removed-mem"):
        s_other, html_other, _ = _call_ui("GET", f"/api/ui/campaigns/{cid}/shell")
        assert s_other == 200
        assert "show-sell-opportunities-link" not in html_other
        assert "/opportunities" not in html_other
        assert "Show &amp; Sell Opportunities" not in html_other


def test_campaign_reports_ui_unit_campaign_flags_and_standalone_byte_identity(ddb: Any) -> None:
    _seed_account(ddb)
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb)
    _seed_share(ddb, "PROFILE#p1", READER_ACCOUNT, OWNER_ACCOUNT, ["READ"])

    s0, html0, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/reports")
    assert s0 == 200
    expected_standalone = (
        '<div class="kw-stack kw-stack--lg" id="kw-campaign-reports-page">\n'
        '  <h5 class="kw-h5">Reports &amp; Exports</h5>\n'
        "  <kw-report-viewer\n"
        '    data-campaign-id="CAMPAIGN#c1"\n'
        '    data-profile-id="PROFILE#p1"\n'
        "  ></kw-report-viewer>\n"
        "</div>"
    )
    assert html0 == expected_standalone

    ddb.Table("kernelworx-campaigns-v2-ue1-dev").update_item(
        Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"},
        UpdateExpression="SET unitCampaignId = :uc, unitId = :u",
        ExpressionAttributeValues={":uc": "UC#uc-rep-1", ":u": "UNIT#unit-rep-1"},
    )
    s1, html1, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/reports")
    assert s1 == 200
    assert 'data-unit-campaign-id="UC#uc-rep-1"' in html1
    assert 'data-can-calendar="true"' in html1

    s2, html2, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/reports", sub=READER_SUB)
    assert s2 == 200
    assert 'data-unit-campaign-id="UC#uc-rep-1"' in html2
    assert 'data-can-calendar="false"' in html2

    # Standalone campaign with stale unitId must still short-circuit without calling calendar check.
    ddb.Table("kernelworx-campaigns-v2-ue1-dev").update_item(
        Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1"},
        UpdateExpression="REMOVE unitCampaignId",
    )
    called_calendar = False
    orig_can_calendar = ui._can_view_campaign_calendar

    def _spy_calendar(*args: Any, **kwargs: Any) -> bool:
        nonlocal called_calendar
        called_calendar = True
        return orig_can_calendar(*args, **kwargs)

    from unittest.mock import patch

    with patch.object(ui, "_can_view_campaign_calendar", side_effect=_spy_calendar):
        s3, html3, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23c1/reports")
    assert s3 == 200
    assert called_calendar is False
    assert "data-unit-campaign-id=" not in html3
    assert "data-can-calendar=" not in html3


def test_edit_order_locked_lines_html_and_form_submission(ddb: Any) -> None:
    _seed_account(ddb)
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb, campaign_id="CAMPAIGN#lock")

    lines = [
        {
            "lineItemId": "li-ful",
            "productId": "PRODUCT#p1",
            "productName": "Popcorn",
            "quantity": 3,
            "pricePerUnitCents": 1000,
            "subtotalCents": 3000,
            "fulfilledQuantity": 2,
        },
        {
            "lineItemId": "li-rev",
            "productId": "PRODUCT#p2",
            "productName": "Caramel",
            "quantity": 2,
            "pricePerUnitCents": 1500,
            "subtotalCents": 3000,
            "fulfilledQuantity": 0,
        },
        {
            "lineItemId": "li-free",
            "productId": "PRODUCT#p1",
            "productName": "Popcorn",
            "quantity": 1,
            "pricePerUnitCents": 1000,
            "subtotalCents": 1000,
            "fulfilledQuantity": 0,
        },
    ]
    _seed_order(
        ddb,
        campaign_id="CAMPAIGN#lock",
        order_id="ORDER#lock#1",
        lineItems=lines,
        fulfillments=[
            {"lineItemId": "li-ful", "recordType": "FULFILLMENT"},
            {"lineItemId": "li-rev", "recordType": "FULFILLMENT"},
            {"lineItemId": "li-rev", "recordType": "REVERSAL"},
        ],
    )

    assert ui._locked_line_ids(None) == set()
    assert ui._positive_fulfilled_line_id("bad-line") is None
    assert ui._positive_fulfilled_line_id({"lineItemId": "", "fulfilledQuantity": 3}) is None
    assert ui._positive_fulfilled_line_id({"lineItemId": "x", "fulfilledQuantity": 0}) is None
    assert ui._positive_fulfilled_line_id({"productId": "p", "fulfilledQuantity": 5}) is None
    assert ui._fulfillment_line_ids({"fulfillments": "not-list"}) == set()
    assert ui._fulfillment_line_ids({"fulfillments": ["bad", {"lineItemId": ""}, {}]}) == set()
    assert ui._locked_line_ids({"lineItems": "not-list", "fulfillments": None}) == set()

    s_edit, html_edit, _ = _call_ui("GET", "/api/ui/campaigns/orders/ORDER%23lock%231/edit")
    assert s_edit == 200
    assert 'style="' not in html_edit
    assert "Consume With Scout custody stock" not in html_edit
    soup = BeautifulSoup(html_edit, "html.parser")
    assert soup.find("input", attrs={"name": "idempotencyKey"}) is None
    rows = soup.select("tr[data-line-item-row]")
    assert len(rows) == 3

    r0, r1, r2 = rows
    assert r0.get("data-locked-line") == "true"
    sel0 = r0.find("select", attrs={"name": "productId"})
    assert sel0 is not None and sel0.has_attr("disabled")
    hid0 = r0.find("input", attrs={"name": "productId", "type": "hidden"})
    assert hid0 is not None and hid0.get("value") == "PRODUCT#p1"
    qty0 = r0.find("input", attrs={"name": "quantity"})
    assert qty0 is not None and qty0.get("min") == "2"
    cap0 = r0.select_one(".kw-line-locked-caption")
    assert cap0 is not None and cap0.get_text(strip=True) == "2 fulfilled"
    rm0 = r0.find("button", attrs={"data-remove-line-item": True})
    assert rm0 is not None and rm0.has_attr("disabled")

    assert r1.get("data-locked-line") == "true"
    sel1 = r1.find("select", attrs={"name": "productId"})
    assert sel1 is not None and sel1.has_attr("disabled")
    hid1 = r1.find("input", attrs={"name": "productId", "type": "hidden"})
    assert hid1 is not None and hid1.get("value") == "PRODUCT#p2"
    qty1 = r1.find("input", attrs={"name": "quantity"})
    assert qty1 is not None and qty1.get("min") == "1"
    cap1 = r1.select_one(".kw-line-locked-caption")
    assert cap1 is not None and cap1.get_text(strip=True) == "Fulfillment history locked"
    rm1 = r1.find("button", attrs={"data-remove-line-item": True})
    assert rm1 is not None and rm1.has_attr("disabled")

    assert r2.get("data-locked-line") is None
    sel2 = r2.find("select", attrs={"name": "productId"})
    assert sel2 is not None and not sel2.has_attr("disabled")
    assert r2.find("input", attrs={"name": "productId", "type": "hidden"}) is None
    qty2 = r2.find("input", attrs={"name": "quantity"})
    assert qty2 is not None and qty2.get("min") == "1"
    assert r2.select_one(".kw-line-locked-caption") is None
    rm2 = r2.find("button", attrs={"data-remove-line-item": True})
    assert rm2 is not None and not rm2.has_attr("disabled")

    s_patch, _, _ = _call_ui(
        "PATCH",
        "/api/ui/campaigns/orders/ORDER%23lock%231",
        form=[
            ("customerName", "Locked Buyer"),
            ("paymentMethod", "Cash"),
            ("lineItemId", "li-ful"),
            ("productId", "PRODUCT#p1"),
            ("quantity", "3"),
            ("lineItemId", "li-rev"),
            ("productId", "PRODUCT#p2"),
            ("quantity", "4"),
            ("lineItemId", "li-free"),
            ("productId", "PRODUCT#p2"),
            ("quantity", "2"),
        ],
    )
    assert s_patch == 200
    updated_row = ddb.Table("kernelworx-orders-v2-ue1-dev").get_item(
        Key={"campaignId": "CAMPAIGN#lock", "orderId": "ORDER#lock#1"}
    )["Item"]
    updated_lines = {li["lineItemId"]: li for li in updated_row["lineItems"]}
    assert updated_lines["li-rev"]["productId"] == "PRODUCT#p2" and int(updated_lines["li-rev"]["quantity"]) == 4
    assert updated_lines["li-free"]["productId"] == "PRODUCT#p2"
    assert int(updated_lines["li-ful"]["fulfilledQuantity"]) == 2


def test_order_editor_qr_preview_urls_button_dialog_and_sign_errors(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    valid_key = "payment-qr-codes/user-1/venmo.png"
    foreign_key = "payment-qr-codes/other-user/foreign.png"
    _seed_account(
        ddb,
        methods=[
            {"name": "Venmo", "qrCodeUrl": valid_key},
            {"name": "ForeignPay", "qrCodeUrl": foreign_key},
            {"name": "NoQrPay"},
            {"name": "BlankKeyPay", "qrCodeUrl": ""},
            {"name": "NonStrKeyPay", "qrCodeUrl": 123},
            "not-a-dict-entry",
            {"name": "   "},
        ],
    )
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb, campaign_id="CAMPAIGN#qr-camp")
    _seed_order(ddb, campaign_id="CAMPAIGN#qr-camp", order_id="ORDER#qr-camp#venmo", paymentMethod="Venmo")
    _seed_order(ddb, campaign_id="CAMPAIGN#qr-camp", order_id="ORDER#qr-camp#cash", paymentMethod="Cash")

    s_new, html_new, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23qr-camp/orders/new")
    assert s_new == 200 and 'style="' not in html_new
    soup_new = BeautifulSoup(html_new, "html.parser")
    row_wrap = soup_new.select_one(".kw-order-payment-row")
    assert row_wrap is not None
    btn = row_wrap.find("button", id="kw-order-payment-qr-btn")
    assert btn is not None and btn.has_attr("hidden")
    assert btn.has_attr("data-open-order-payment-qr") and btn.get("aria-label") == "View QR code"

    opt_cash = row_wrap.find("option", value="Cash")
    assert opt_cash is not None and not opt_cash.has_attr("data-qr-url")
    opt_venmo = row_wrap.find("option", value="Venmo")
    assert opt_venmo is not None
    venmo_url = opt_venmo.get("data-qr-url")
    assert isinstance(venmo_url, str) and venmo_url.startswith("https://") and "venmo.png" in venmo_url
    for method_name in ("ForeignPay", "NoQrPay", "BlankKeyPay", "NonStrKeyPay"):
        opt = row_wrap.find("option", value=method_name)
        assert opt is not None and not opt.has_attr("data-qr-url"), method_name

    dialog = soup_new.find("dialog", id="kw-order-payment-qr-dialog")
    assert dialog is not None and "kw-dialog" in (dialog.get("class") or [])
    assert dialog.get("role") == "dialog"
    assert dialog.get("aria-modal") == "true"
    assert dialog.get("aria-labelledby") == "kw-order-payment-qr-title"
    header = dialog.select_one(".kw-dialog__header")
    assert header is not None
    title = header.select_one("h2#kw-order-payment-qr-title.kw-dialog-title")
    assert title is not None and title.get_text(strip=True) == "QR Code"
    header_close = header.find("button", class_="kw-dialog__close")
    assert header_close is not None
    assert header_close.get("aria-label") == "Close"
    assert header_close.get("data-dialog-close") == "kw-order-payment-qr-dialog"
    assert header_close.find("svg") is not None
    body = dialog.select_one(".kw-dialog__body")
    assert body is not None
    img = body.select_one("#kw-order-payment-qr-img.kw-order-qr-preview-img")
    assert img is not None and not img.has_attr("src") and img.get("alt") == ""
    footer_close = dialog.select_one('.kw-dialog-actions button[data-dialog-close="kw-order-payment-qr-dialog"]')
    assert footer_close is not None and footer_close.get_text(strip=True) == "Close"
    assert len(dialog.select('[data-dialog-close="kw-order-payment-qr-dialog"]')) == 2

    idem_input = soup_new.find("input", attrs={"name": "idempotencyKey", "type": "hidden"})
    assert idem_input is not None and len(str(idem_input.get("value"))) == 36

    s_v, html_v, _ = _call_ui("GET", "/api/ui/campaigns/orders/ORDER%23qr-camp%23venmo/edit")
    assert s_v == 200
    btn_v = BeautifulSoup(html_v, "html.parser").find("button", id="kw-order-payment-qr-btn")
    assert btn_v is not None and not btn_v.has_attr("hidden")

    s_c, html_c, _ = _call_ui("GET", "/api/ui/campaigns/orders/ORDER%23qr-camp%23cash/edit")
    assert s_c == 200
    btn_c = BeautifulSoup(html_c, "html.parser").find("button", id="kw-order-payment-qr-btn")
    assert btn_c is not None and btn_c.has_attr("hidden")

    monkeypatch.delenv("EXPORTS_BUCKET")
    s_no_bucket, html_no_bucket, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23qr-camp/orders/new")
    assert s_no_bucket == 200
    soup_nb = BeautifulSoup(html_no_bucket, "html.parser")
    btn_nb = soup_nb.find("button", id="kw-order-payment-qr-btn")
    assert btn_nb is not None and btn_nb.has_attr("hidden")
    assert not soup_nb.select("option[data-qr-url]")

    monkeypatch.setattr(ui, "generate_presigned_get_url", lambda *a, **kw: "")
    assert ui._presign_qr_safe(OWNER_ACCOUNT, "Venmo", "k") is None
    monkeypatch.setattr(ui, "generate_presigned_get_url", lambda *a, **kw: None)
    assert ui._presign_qr_safe(OWNER_ACCOUNT, "Venmo", "k") is None

    def _raise(exc: Exception) -> Any:
        def _inner(*a: Any, **kw: Any) -> Any:
            raise exc

        return _inner

    monkeypatch.setattr(ui, "generate_presigned_get_url", _raise(AppError(ErrorCode.INTERNAL_ERROR, "boom")))
    with pytest.raises(AppError):
        ui._presign_qr_safe(OWNER_ACCOUNT, "Venmo", "k")
    monkeypatch.setattr(ui, "generate_presigned_get_url", _raise(AppError(ErrorCode.FORBIDDEN, "denied")))
    assert ui._presign_qr_safe(OWNER_ACCOUNT, "Venmo", "k") is None
    monkeypatch.setattr(ui, "generate_presigned_get_url", _raise(KeyError("k")))
    assert ui._presign_qr_safe(OWNER_ACCOUNT, "Venmo", "k") is None
    monkeypatch.setattr(ui, "generate_presigned_get_url", _raise(ValueError("v")))
    assert ui._presign_qr_safe(OWNER_ACCOUNT, "Venmo", "k") is None
    assert ui._presigned_method_qr(OWNER_ACCOUNT, "X", 123) is None
    assert ui._presigned_method_qr(OWNER_ACCOUNT, "X", None) is None


def test_order_editor_idempotency_form_roundtrip_and_payload_parsing(ddb: Any) -> None:
    _seed_account(ddb)
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb, campaign_id="CAMPAIGN#ui-idem")

    form_pairs = [
        ("customerName", "Idem Buyer"),
        ("paymentMethod", "Cash"),
        ("productId", "PRODUCT#p1"),
        ("quantity", "2"),
        ("idempotencyKey", "ui-idem-key-1"),
    ]
    url = "/api/ui/campaigns/CAMPAIGN%23ui-idem/orders"
    s1, _, _ = _call_ui("POST", url, form=form_pairs)
    s2, _, _ = _call_ui("POST", url, form=form_pairs)
    assert s1 == 200 and s2 == 200
    orders = ddb.Table("kernelworx-orders-v2-ue1-dev").query(
        KeyConditionExpression="campaignId = :c",
        ExpressionAttributeValues={":c": "CAMPAIGN#ui-idem"},
    )["Items"]
    assert len(orders) == 1 and orders[0]["customerName"] == "Idem Buyer"

    s_blank, _, _ = _call_ui(
        "POST",
        url,
        form=[*form_pairs[:-1], ("idempotencyKey", "   "), ("consumeScoutCustody", "")],
    )
    assert s_blank == 200
    assert len(orders_query_ids(ddb)) == 2

    req = HttpRequest(
        method="POST",
        path="/api/ui/campaigns/CAMPAIGN%23ui-idem/orders",
        raw_path="/api/ui/campaigns/CAMPAIGN%23ui-idem/orders",
        path_params={},
        query_params={},
        headers={"content-type": "application/x-www-form-urlencoded"},
        body_raw=urlencode({"customerName": "B", "paymentMethod": "Cash", "idempotencyKey": "key-x"}),
        json_body=None,
        claims={},
        caller_sub=OWNER_SUB,
        caller_account_id=OWNER_ACCOUNT,
        is_admin=False,
        has_mfa=True,
        is_htmx=True,
        request_id="req-idem",
    )
    assert "idempotencyKey" not in ui._parse_order_payload(req, include_date=False)
    assert ui._parse_order_payload(req, include_date=True)["idempotencyKey"] == "key-x"


def orders_query_ids(ddb: Any) -> list[Any]:
    return ddb.Table("kernelworx-orders-v2-ue1-dev").query(
        KeyConditionExpression="campaignId = :c",
        ExpressionAttributeValues={":c": "CAMPAIGN#ui-idem"},
    )["Items"]


def test_order_editor_template_has_no_inline_style_or_unsafe_filter() -> None:
    from pathlib import Path

    template_text = (Path(__file__).resolve().parents[2] / "src/templates/campaigns/order_editor.html").read_text(
        encoding="utf-8"
    )
    assert "| safe" not in template_text
    assert 'style="' not in template_text
    assert "style=" not in template_text


def test_campaign_summary_ui_unit_joined_includes_credits_and_custody(ddb: Any) -> None:
    _seed_account(ddb)
    _seed_profile(ddb)
    _seed_catalog(ddb)
    _seed_campaign(ddb, campaign_id="CAMPAIGN#sum-joined")
    _seed_order(ddb, campaign_id="CAMPAIGN#sum-joined", order_id="ORDER#sum-joined#o1", totalAmountCents=4000)

    ddb.Table("kernelworx-campaigns-v2-ue1-dev").update_item(
        Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#sum-joined"},
        UpdateExpression="SET unitCampaignId = :uc, unitId = :u",
        ExpressionAttributeValues={":uc": "UC#sum-uc", ":u": "UNIT#sum-u"},
    )
    ledger_tbl = ddb.Table("kernelworx-unit-campaign-ledger-ue1-dev")
    ledger_tbl.put_item(
        Item={
            "pk": "UC#sum-uc",
            "sk": "CREDIT_SUMMARY#CAMPAIGN#sum-joined",
            "approvedAmountCents": 5000,
        }
    )
    ledger_tbl.put_item(
        Item={
            "pk": "UC#sum-uc",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1",
            "productId": "PRODUCT#p1",
            "campaignId": "CAMPAIGN#sum-joined",
            "withScoutQty": 3,
        }
    )
    ledger_tbl.put_item(
        Item={
            "pk": "UC#sum-uc",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p2",
            "productId": "PRODUCT#p2",
            "campaignId": "CAMPAIGN#other",
            "withScoutQty": 9,
        }
    )
    ledger_tbl.put_item(
        Item={
            "pk": "UC#sum-uc",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p3",
            "productId": "PRODUCT#p3",
            "withScoutQty": 0,
        }
    )

    status, html, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23sum-joined/summary")
    assert status == 200
    assert "Individual Sales" in html
    assert "Show &amp; Sell Credits" in html
    assert "$50.00" in html
    assert "Combined Total" in html
    assert "$90.00" in html
    assert "Inventory in Custody" in html
    assert "Caramel Corn" in html or "Popcorn" in html
    assert ">3<" in html
    assert ">9<" not in html

    # Joined campaign with no credit summary and no custody renders quiet empty note.
    _seed_campaign(ddb, campaign_id="CAMPAIGN#sum-empty")
    ddb.Table("kernelworx-campaigns-v2-ue1-dev").update_item(
        Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#sum-empty"},
        UpdateExpression="SET unitCampaignId = :uc, unitId = :u",
        ExpressionAttributeValues={":uc": "UC#sum-empty", ":u": "UNIT#sum-u"},
    )
    status_empty, html_empty, _ = _call_ui("GET", "/api/ui/campaigns/CAMPAIGN%23sum-empty/summary")
    assert status_empty == 200
    assert "No products currently in custody" in html_empty
    assert "$0.00" in html_empty
