from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import boto3
import pytest
from bs4 import BeautifulSoup

from src.handlers import rest_datasets, ui_datasets
from src.storage import unit_ledger as ledger
from src.utils.jinja import render_template
from tests.unit.table_schemas import TABLE_NAMES

ADMIN_SUB = "ui-ds-admin"
UNIT_PK = "UNIT#u-ui-ds-1"
UC_PK = "UC#uc-ui-ds-1"
CAT_ID = "CATALOG#cat-ui-ds-1"
EID = "EVENT#ev-ui-ds-1"


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any) -> None:
    pass


def _table(key: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(TABLE_NAMES[key])


def _get(path: str, *, query: dict[str, str] | None = None, sub: str | None = ADMIN_SUB) -> dict[str, Any]:
    claims: dict[str, Any] = {}
    if sub is not None:
        claims = {"sub": sub, "token_use": "id", "mfa": False}
    event = {
        "httpMethod": "GET",
        "path": path,
        "queryStringParameters": query or {},
        "headers": {"hx-request": "true", "x-requested-with": "fetch"},
        "body": "",
        "requestContext": {"requestId": "req-ui-ds", "authorizer": {"claims": claims}},
    }
    return rest_datasets.lambda_handler(event, None)


def _seed_unit_and_event() -> None:
    _table("units").put_item(
        Item={
            "pk": UNIT_PK,
            "sk": "METADATA",
            "unitId": UNIT_PK,
            "displayName": "Pack 42 Denver",
            "timezone": "America/Denver",
        }
    )
    _table("units").put_item(
        Item={
            "pk": UNIT_PK,
            "sk": f"GRANT#ACCOUNT#{ADMIN_SUB}",
            "unitId": UNIT_PK,
            "accountId": f"ACCOUNT#{ADMIN_SUB}",
            "role": "UNIT_ADMIN",
        }
    )
    _table("units").put_item(
        Item={
            "pk": UC_PK,
            "sk": "METADATA",
            "unitId": UNIT_PK,
            "unitCampaignId": UC_PK,
            "catalogId": CAT_ID,
            "campaignName": "Fall Sale",
            "campaignYear": 2026,
            "isActive": True,
        }
    )
    _table("catalogs").put_item(Item={"catalogId": CAT_ID, "catalogName": "Fall Catalog", "products": []})
    _table("unit_campaign_ledger").put_item(
        Item={
            "pk": ledger.event_lookup_pk(EID),
            "sk": "POINTER",
            "showAndSellId": EID,
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
        }
    )
    _table("unit_campaign_ledger").put_item(
        Item={
            "pk": UC_PK,
            "sk": EID,
            "showAndSellId": EID,
            "unitId": UNIT_PK,
            "unitCampaignId": UC_PK,
            "locationName": "Booth A",
            "startAt": "2027-03-10T15:00:00Z",
            "endAt": "2027-03-10T19:00:00Z",
            "status": "SCHEDULED",
            "splitMethod": "EQUAL",
            "productIds": [],
        }
    )


def test_campaign_reports_stub_route_contract() -> None:
    specs = [s for s in rest_datasets.router.list_routes() if s.pattern == "/api/ui/datasets/campaign-reports"]
    assert len(specs) == 1
    spec = specs[0]
    assert spec.method == "GET"
    assert spec.auth == "cognito"
    assert spec.require_mfa is False and spec.require_admin is False
    assert spec.cache_control == "no-store"
    patterns = [s.pattern for s in rest_datasets.router.list_routes()]
    assert patterns.index("/api/ui/datasets/campaign-reports") < patterns.index(
        "/api/ui/datasets/unit-campaigns/{unitCampaignId}/reports"
    )


def test_campaign_reports_stub_renders() -> None:
    resp = _get("/api/ui/datasets/campaign-reports")
    assert resp["statusCode"] == 200
    assert resp["headers"]["Cache-Control"] == "no-store"
    assert resp["headers"]["Content-Type"].startswith("text/html")
    soup = BeautifulSoup(resp["body"], "html.parser")
    h1 = soup.select_one("h1")
    assert h1 is not None and h1.get_text(strip=True) == "Campaign Reports"
    assert "upcoming global Campaign Reports hub" in soup.get_text(" ", strip=True)
    units_link = soup.select_one("a[href='/units']")
    scouts_link = soup.select_one("a[href='/scouts']")
    assert units_link is not None and units_link.get("data-nav") == "/units"
    assert scouts_link is not None and scouts_link.get("data-nav") == "/scouts"
    assert soup.select("[style]") == []

    assert _get("/api/ui/datasets/campaign-reports", sub=None)["statusCode"] == 401


def test_unit_campaign_and_show_and_sell_report_ui_coverage() -> None:
    _seed_unit_and_event()
    uc_path = f"/api/ui/datasets/unit-campaigns/{quote(UC_PK, safe='')}/reports"
    resp_uc = _get(uc_path)
    assert resp_uc["statusCode"] == 200
    assert 'data-council-need-basis="PHYSICAL_STOCK"' in resp_uc["body"]

    _table("units").update_item(
        Key={"pk": UNIT_PK, "sk": "METADATA"},
        UpdateExpression="SET councilNeedBasis = :b",
        ExpressionAttributeValues={":b": "AFTER_ASSIGNMENTS"},
    )
    resp_bare = _get(f"/api/ui/datasets/unit-campaigns/{UC_PK.removeprefix('UC#')}/reports")
    assert resp_bare["statusCode"] == 200
    assert 'data-council-need-basis="AFTER_ASSIGNMENTS"' in resp_bare["body"]
    assert ui_datasets._council_basis({}) == "PHYSICAL_STOCK"
    assert ui_datasets._council_basis({"councilNeedBasis": ""}) == "PHYSICAL_STOCK"

    resp_ev = _get(f"/api/ui/datasets/show-and-sells/{EID.removeprefix('EVENT#')}/report")
    assert resp_ev["statusCode"] == 200
    assert 'data-mode="show-and-sell"' in resp_ev["body"]
    assert 'data-finalization-version=""' in resp_ev["body"]
    soup = BeautifulSoup(resp_ev["body"], "html.parser")
    for el in soup.select("[data-nav]"):
        nav = el.get("data-nav") or ""
        assert "#" not in nav and "%23" not in nav and "UNIT#" not in nav and "EVENT#" not in nav
    assert soup.select_one("[data-nav='/units/u-ui-ds-1']") is not None
    assert soup.select_one("[data-nav='/units/u-ui-ds-1/campaigns/uc-ui-ds-1/show-sells']") is not None
    header = soup.select_one("#kw-ss-shell-header")
    assert header is not None
    assert "Scheduled" in header.get_text(" ", strip=True)
    assert "SCHEDULED" not in header.get_text(" ", strip=True)
    assert "America/Denver" in header.get_text(" ", strip=True)
    assert "Split: EQUAL" not in header.get_text(" ", strip=True)

    resp_v2 = _get(f"/api/ui/datasets/show-and-sells/{EID.removeprefix('EVENT#')}/report", query={"version": "2"})
    assert resp_v2["statusCode"] == 200 and 'data-finalization-version="2"' in resp_v2["body"]
    for bad_ver in ("0", "-1", "abc", "2.5"):
        resp_bad = _get(
            f"/api/ui/datasets/show-and-sells/{EID.removeprefix('EVENT#')}/report", query={"version": bad_ver}
        )
        assert resp_bad["statusCode"] == 200 and 'data-finalization-version=""' in resp_bad["body"]

    mismatch = _get(
        f"/api/ui/datasets/show-and-sells/{EID.removeprefix('EVENT#')}/report",
        query={"unitId": "u-other"},
    )
    assert mismatch["statusCode"] == 404
    mismatch_uc = _get(
        f"/api/ui/datasets/show-and-sells/{EID.removeprefix('EVENT#')}/report",
        query={"unitCampaignId": "uc-other"},
    )
    assert mismatch_uc["statusCode"] == 404

    stranger = _get(uc_path, sub="someone-else")
    assert stranger["statusCode"] == 404


def test_stub_templates_have_no_inline_styles_or_unsafe_filters() -> None:
    for path in (
        "show_and_sell/hub_stub.html",
        "datasets/campaign_reports_stub.html",
    ):
        raw = Path(f"src/templates/{path}").read_text(encoding="utf-8")
        assert 'style="' not in raw and "| safe" not in raw

    html = render_template("show_and_sell/hub_stub.html", include_past=True)
    assert "Show &amp; Sells" in html
