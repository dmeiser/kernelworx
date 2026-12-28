# cspell:ignore borderless
from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlencode

import boto3
import pytest
from moto import mock_aws

from src.handlers import rest_catalogs as mod
from src.handlers import ui_catalogs as ui
from src.utils.dynamodb import reset_dynamodb_resource
from src.utils.http_router import HttpRequest, HttpResponse
from src.utils.memory_cache import catalog_cache
from tests.unit.table_schemas import get_all_table_schemas

OWNER_ACCOUNT = "ACCOUNT#user-1"
OWNER_SUB = "user-1"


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


def _seed_catalog(
    ddb: Any,
    catalog_id: str,
    *,
    name: str = "Popcorn",
    owner: str = OWNER_ACCOUNT,
    catalog_type: str = "USER_CREATED",
    is_public: bool = False,
    products: list[dict[str, Any]] | None = None,
) -> None:
    ddb.Table("kernelworx-catalogs-ue1-dev").put_item(
        Item={
            "catalogId": catalog_id,
            "catalogName": name,
            "catalogType": catalog_type,
            "ownerAccountId": owner,
            "isPublic": is_public,
            "isPublicStr": "true" if is_public else "false",
            "products": products
            if products is not None
            else [{"productId": "PRODUCT#p1", "productName": "Kettle Corn", "priceCents": 1250, "sortOrder": 0}],
            "isDeleted": False,
            "createdAt": "2026-01-15T10:00:00.000000Z",
            "updatedAt": "2026-01-15T10:00:00.000000Z",
        }
    )


def _call_ui(
    method: str,
    path: str,
    *,
    form: list[tuple[str, str]] | None = None,
    json_body: Any = None,
    query: dict[str, str] | None = None,
    sub: str = OWNER_SUB,
) -> tuple[int, str, dict[str, str]]:
    headers = {"hx-request": "true", "x-requested-with": "fetch"}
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


def test_ui_catalog_routes_are_no_store_and_no_mfa() -> None:
    ui_specs = [spec for spec in mod.router.list_routes() if spec.pattern.startswith("/api/ui/catalogs")]
    assert {spec.pattern for spec in ui_specs} == {
        "/api/ui/catalogs",
        "/api/ui/catalogs/{catalogId}/preview",
        "/api/ui/catalogs/{catalogId}",
    }
    for spec in ui_specs:
        assert spec.cache_control == "no-store"
        assert spec.require_mfa is False


def test_list_catalogs_tabs_in_use_empty_and_xss(ddb: Any) -> None:
    status_empty, body_empty, _ = _call_ui("GET", "/api/ui/catalogs")
    assert status_empty == 200
    assert "No catalogs yet. Create your first catalog!" in body_empty
    assert "My Catalogs" in body_empty
    assert "Managed Catalogs" in body_empty
    assert "New Catalog" in body_empty

    status_empty_m, body_empty_m, _ = _call_ui("GET", "/api/ui/catalogs", query={"tab": "managed"})
    assert status_empty_m == 200
    assert "No managed catalogs available." in body_empty_m

    # First call populated managed cache while no managed catalogs existed; clear it before seeding.
    catalog_cache.clear()
    _seed_catalog(ddb, "CATALOG#owned-1", name="Scout <script>alert(1)</script>")
    _seed_catalog(
        ddb,
        "CATALOG#managed-1",
        name="Official Trail",
        owner="ACCOUNT#admin",
        catalog_type="ADMIN_MANAGED",
        is_public=True,
    )
    _seed_catalog(
        ddb,
        "CATALOG#managed-unused",
        name="Unused Official",
        owner="ACCOUNT#admin",
        catalog_type="ADMIN_MANAGED",
        is_public=True,
    )
    ddb.Table("kernelworx-profiles-v2-ue1-dev").put_item(
        Item={"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#p1", "sellerName": "Scout"}
    )
    ddb.Table("kernelworx-campaigns-v2-ue1-dev").put_item(
        Item={
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#c1",
            "catalogId": "CATALOG#managed-1",
            "campaignName": "Fall",
            "campaignYear": 2026,
        }
    )

    status, html, headers = _call_ui("GET", "/api/ui/catalogs")
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html
    assert "Official Trail" in html
    assert "Unused Official" not in html
    assert "In Use" in html
    assert "CATALOG%23owned-1" in html
    assert "kw-table-wrap--borderless" in html
    assert "kw-callout--info-body2" in html
    assert "visible to all users.<strong> Private catalogs</strong>" in html
    assert "kw-icon-btn--xs" in html
    assert "kw-row--sm kw-row--right" in html
    assert '<p class="kw-body1 kw-cell-medium">' in html
    assert "/catalogs/owned-1/preview" in html

    status_m, html_m, _ = _call_ui("GET", "/api/ui/catalogs", query={"tab": "managed"})
    assert status_m == 200
    assert "Official Trail" in html_m
    assert "Unused Official" in html_m
    assert "Scout &lt;script&gt;" not in html_m


def test_preview_catalog_has_create_campaign_and_no_shared_button(ddb: Any) -> None:
    _seed_catalog(
        ddb,
        "CATALOG#cat-prev",
        name="Fall Snacks",
        catalog_type="ADMIN_MANAGED",
        is_public=True,
        products=[
            {
                "productId": "PRODUCT#p1",
                "productName": "Caramel Corn",
                "description": "Sweet",
                "priceCents": 1599,
                "sortOrder": 0,
            }
        ],
    )
    status, html, _ = _call_ui("GET", "/api/ui/catalogs/CATALOG%23cat-prev/preview")
    assert status == 200
    assert "Fall Snacks" in html
    assert "1 product<" in html
    assert "$15.99" in html
    assert "Admin-Managed" in html
    assert "kw-chip--outlined-primary-md" in html
    assert "Public" in html
    assert "kw-chip--filled-default-md" in html
    assert '<th class="kw-text-right">Price</th>' in html
    assert '<td class="kw-catalog-desc-cell">Sweet</td>' in html
    assert '<td class="kw-text-right">$15.99</td>' in html
    assert "Create Campaign" in html
    assert "kw-table-wrap--borderless" in html
    assert "kw-cell-medium" in html
    assert "Create Shared Campaign" not in html

    _seed_catalog(ddb, "CATALOG#cat-empty", name="Empty Cat", products=[])
    status_e, html_e, _ = _call_ui("GET", "/api/ui/catalogs/CATALOG%23cat-empty/preview")
    assert status_e == 200
    assert "No products in this catalog" in html_e
    assert "User-Created" in html_e
    assert "kw-chip--outlined-default-md" in html_e

    status_missing, body_missing, _ = _call_ui("GET", "/api/ui/catalogs/CATALOG%23missing/preview")
    assert status_missing == 404
    assert "Catalog not found" in body_missing


def test_create_update_delete_catalog_form_and_json(ddb: Any) -> None:
    status, html, _ = _call_ui(
        "POST",
        "/api/ui/catalogs",
        form=[
            ("catalogName", "My Form Catalog"),
            ("productName", "Caramel Tin"),
            ("description", "Crunchy"),
            ("price", "$12.50"),
            ("productName", "Cheese Tin"),
            ("description", ""),
            ("price", "0"),
        ],
    )
    assert status == 201
    assert "My Form Catalog" in html
    assert "Catalog created." in html

    rows = ddb.Table("kernelworx-catalogs-ue1-dev").scan()["Items"]
    created = next(r for r in rows if r["catalogName"] == "My Form Catalog")
    cid = created["catalogId"]
    p0_id = created["products"][0]["productId"]
    assert created["products"][0]["priceCents"] == 1250
    assert created["products"][1]["priceCents"] == 0

    status_u, html_u, _ = _call_ui(
        "PUT",
        f"/api/ui/catalogs/{cid.replace('#', '%23')}",
        form=[
            ("tab", "managed"),
            ("catalogName", "Renamed Catalog"),
            ("productId", p0_id),
            ("productName", "Updated Tin"),
            ("priceCents", "1500"),
        ],
    )
    assert status_u == 200
    assert "Catalog updated." in html_u
    assert "Managed Catalogs" in html_u

    status_j, html_j, _ = _call_ui(
        "POST",
        "/api/ui/catalogs",
        json_body={
            "catalogName": "JSON Catalog",
            "products": [
                {"productName": "P1", "price": "9.99"},
                {"productName": "P2", "priceCents": 500},
            ],
        },
    )
    assert status_j == 201
    assert "JSON Catalog" in html_j

    status_d, html_d, _ = _call_ui("DELETE", f"/api/ui/catalogs/{cid.replace('#', '%23')}")
    assert status_d == 200
    assert "Catalog deleted." in html_d


def test_catalog_price_and_payload_validation_errors(ddb: Any) -> None:
    for bad_price in ("", "abc", "-1.00", "1.234", "30,00", "1,23.00", "$$30.00", "NaN"):
        status, html, _ = _call_ui(
            "POST",
            "/api/ui/catalogs",
            form=[("catalogName", "Bad"), ("productName", "Item"), ("price", bad_price)],
        )
        assert status == 422
        assert 'role="alert"' in html

    for valid_price, expected_cents in (("$30.00", 3000), ("1,250.00", 125_000)):
        status_ok, _, _ = _call_ui(
            "POST",
            "/api/ui/catalogs",
            form=[("catalogName", f"Price {valid_price}"), ("productName", "Item"), ("price", valid_price)],
        )
        assert status_ok == 201
        created = next(
            r
            for r in ddb.Table("kernelworx-catalogs-ue1-dev").scan()["Items"]
            if r["catalogName"] == f"Price {valid_price}"
        )
        assert int(created["products"][0]["priceCents"]) == expected_cents

    for bad_json_price in ("30,00", "1,23.00", "$$30.00", "NaN"):
        status_bad_j, _, _ = _call_ui(
            "POST",
            "/api/ui/catalogs",
            json_body={"catalogName": "Bad JSON", "products": [{"productName": "Item", "price": bad_json_price}]},
        )
        assert status_bad_j == 422

    for bad_cents in ("", "nope"):
        status, _, _ = _call_ui(
            "POST",
            "/api/ui/catalogs",
            form=[("catalogName", "Bad"), ("productName", "Item"), ("priceCents", bad_cents)],
        )
        assert status == 422

    status_non_dict, _, _ = _call_ui(
        "POST",
        "/api/ui/catalogs",
        json_body={"catalogName": "Bad", "products": ["not-a-dict"]},
    )
    assert status_non_dict == 422

    status_no_price, _, _ = _call_ui(
        "POST",
        "/api/ui/catalogs",
        json_body={"catalogName": "Bad", "products": [{"productName": "No price"}]},
    )
    assert status_no_price == 422

    status_bad_products, _, _ = _call_ui(
        "POST",
        "/api/ui/catalogs",
        json_body={"catalogName": "Bad", "products": "not-a-list"},
    )
    assert status_bad_products == 422

    assert ui._parse_catalog_payload(
        HttpRequest(
            method="POST",
            path="/api/ui/catalogs",
            raw_path="/api/ui/catalogs",
            path_params={},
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
        )
    ) == {"catalogName": "", "products": []}


def test_catalog_editor_dialogs_render_md_width_and_action_alignment(ddb: Any) -> None:
    _seed_catalog(ddb, "CATALOG#cat-md", name="My MD Cat", products=[])
    assert not hasattr(ui, "_with_md_editor_dialogs")
    assert not hasattr(ui, "_EDITOR_DIALOG_CLASS_RE")
    status, html, _ = _call_ui("GET", "/api/ui/catalogs")
    assert status == 200
    assert '<dialog id="kw-catalog-dialog-new" class="kw-dialog kw-dialog--md" data-reset-on-close="true"' in html
    assert '<dialog id="kw-catalog-dialog-edit-1" class="kw-dialog kw-dialog--md" data-reset-on-close="true"' in html
    assert "kw-catalog-actions" in html

    status_c, html_c, _ = _call_ui(
        "POST",
        "/api/ui/catalogs",
        form=[("catalogName", "MD Two"), ("productName", "P"), ("price", "1.00")],
    )
    assert status_c == 201
    assert '<dialog id="kw-catalog-dialog-new" class="kw-dialog kw-dialog--md" data-reset-on-close="true"' in html_c


def test_ui_catalogs_bypasses_stale_empty_managed_cache(ddb: Any) -> None:
    catalog_cache.set(mod.MANAGED_CACHE_KEY, [])
    _seed_catalog(
        ddb,
        "CATALOG#fresh-managed",
        name="Fresh Official",
        owner="ACCOUNT#admin",
        catalog_type="ADMIN_MANAGED",
        is_public=True,
    )
    status, html, _ = _call_ui("GET", "/api/ui/catalogs", query={"tab": "managed"})
    assert status == 200
    assert "Fresh Official" in html


def test_catalogs_gsi_lag_confirm_merge(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_catalog(ddb, "CATALOG#lagged", name="Lagged Catalog")
    req = HttpRequest(
        method="GET",
        path="/api/ui/catalogs",
        raw_path="/api/ui/catalogs",
        path_params={},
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
        request_id="r-lag",
    )
    monkeypatch.setattr(mod, "list_my_catalogs", lambda _req: HttpResponse(status_code=200, body="[]"))
    ctx = ui._load_catalogs_context(req, "mine", ensure_owned_id="CATALOG#lagged")
    assert [c["catalogId"] for c in ctx["catalogs"]] == ["CATALOG#lagged"]

    monkeypatch.setattr(
        mod,
        "batch_get_chunked",
        lambda _tbl, _keys, on_item, **_kw: on_item({}),
    )
    assert mod.confirm_catalog_items(["CATALOG#missing"], predicate=lambda _item: True) == []
