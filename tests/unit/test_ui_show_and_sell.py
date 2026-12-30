# cspell:ignore doseq reswap retarget testid tojson
from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import boto3
import pytest
from bs4 import BeautifulSoup

from src.handlers import rest_show_and_sell, ui_show_and_sell
from src.utils.errors import AppError, ErrorCode
from src.utils.http_router import HttpRequest
from tests.unit.table_schemas import TABLE_NAMES

ADMIN_SUB = "ui-ss-admin"
PARENT_SUB = "ui-ss-parent"
READ_SUB = "ui-ss-reader"
OUTSIDER_SUB = "ui-ss-outsider"
UNIT_PK = "UNIT#u-ui-ss-1"
UC_PK = "UC#uc-ui-ss-1"
CAT_ID = "CATALOG#cat-ui-ss-1"
PROD_1 = "PRODUCT#butter"
PROD_2 = "PRODUCT#caramel"
SCOUT_1 = "PROFILE#scout-1"
SCOUT_2 = "PROFILE#scout-2"
CAMP_1 = "CAMPAIGN#camp-1"
CAMP_2 = "CAMPAIGN#camp-2"
ENC_UNIT = quote(UNIT_PK, safe="")
ENC_UC = quote(UC_PK, safe="")
ENC_CAMP_1 = quote(CAMP_1, safe="")
ENC_CAMP_2 = quote(CAMP_2, safe="")
ENC_S1 = quote(SCOUT_1, safe="")
REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "src" / "templates" / "show_and_sell"

_EXPECTED_UI_ROUTES = [
    ("GET", "/api/ui/show-and-sells/hub"),
    ("GET", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}"),
    ("POST", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}"),
    ("GET", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}/we-owe"),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/reserve"),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/release"),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/fulfill"),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/cancel"),
    ("GET", "/api/ui/show-and-sells/campaigns/{campaignId}/opportunities"),
    ("POST", "/api/ui/show-and-sells/campaigns/{campaignId}/opportunities/{showAndSellId}/slots/{slotId}/signup"),
    ("POST", "/api/ui/show-and-sells/campaigns/{campaignId}/opportunities/{showAndSellId}/slots/{slotId}/cancel"),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/shell"),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/slots"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/settings"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/cancel"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/cancel"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/work"),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/allocations"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/allocations"),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/sales"),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/print"),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/finalization"),
]


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any) -> None:
    pass


def _table(key: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(TABLE_NAMES[key])


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _future_window(hours: int = 24, duration: int = 4) -> tuple[str, str]:
    base = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(hours=hours)
    return _iso(base), _iso(base + timedelta(hours=duration))


def _past_window(hours_ago: int = 6, duration: int = 4) -> tuple[str, str]:
    base = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=hours_ago)
    return _iso(base), _iso(base + timedelta(hours=duration))


def _api(
    method: str,
    path: str,
    *,
    sub: str = ADMIN_SUB,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    event = {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": {},
        "headers": {"content-type": "application/json", "x-requested-with": "fetch"},
        "body": json.dumps(body) if body is not None else "",
        "requestContext": {
            "requestId": "req-ui-ss-api",
            "authorizer": {"claims": {"sub": sub, "email": f"{sub}@example.com", "token_use": "id", "mfa": False}},
        },
    }
    resp = rest_show_and_sell.lambda_handler(event, None)
    return resp["statusCode"], json.loads(resp["body"])


def _ui(
    method: str,
    path: str,
    *,
    sub: str = ADMIN_SUB,
    form: dict[str, Any] | list[tuple[str, str]] | None = None,
    json_body: dict[str, Any] | None = None,
    query: dict[str, str] | None = None,
) -> dict[str, Any]:
    if json_body is not None:
        headers = {"content-type": "application/json", "hx-request": "true", "x-requested-with": "fetch"}
        body = json.dumps(json_body)
    else:
        headers = {
            "content-type": "application/x-www-form-urlencoded",
            "hx-request": "true",
            "x-requested-with": "fetch",
        }
        body = urlencode(form or {}, doseq=True)
    event = {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": query or {},
        "headers": headers,
        "body": body,
        "requestContext": {
            "requestId": "req-ui-ss",
            "authorizer": {"claims": {"sub": sub, "email": f"{sub}@example.com", "token_use": "id", "mfa": False}},
        },
    }
    return rest_show_and_sell.lambda_handler(event, None)


def _seed_base(*, is_active: bool = True, joined_camp2: bool = False) -> None:
    _table("units").put_item(
        Item={
            "pk": UNIT_PK,
            "sk": "METADATA",
            "unitId": UNIT_PK,
            "displayName": "Pack 42 Denver",
            "timezone": "America/Denver",
            "splitDefault": "EQUAL",
            "paymentMethods": [
                {
                    "paymentMethodId": "pm-venmo",
                    "displayName": "Venmo Pack",
                    "normalizedName": "venmo pack",
                    "isActive": True,
                    "version": 1,
                }
            ],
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
            "isActive": is_active,
        }
    )
    _table("catalogs").put_item(
        Item={
            "catalogId": CAT_ID,
            "catalogName": "Popcorn 2026",
            "products": [
                {"productId": PROD_1, "productName": "Butter Tin", "priceCents": 1500},
                {"productId": PROD_2, "productName": "Caramel Corn", "priceCents": 2000},
            ],
        }
    )
    _table("profiles").put_item(
        Item={"ownerAccountId": f"ACCOUNT#{PARENT_SUB}", "profileId": SCOUT_1, "sellerName": "Alex Scout"}
    )
    _table("profiles").put_item(
        Item={"ownerAccountId": f"ACCOUNT#{ADMIN_SUB}", "profileId": SCOUT_2, "sellerName": "Sam Scout"}
    )
    _table("shares").put_item(
        Item={
            "profileId": SCOUT_1,
            "targetAccountId": f"ACCOUNT#{READ_SUB}",
            "ownerAccountId": f"ACCOUNT#{PARENT_SUB}",
            "permissions": ["READ"],
        }
    )
    _table("campaigns").put_item(
        Item={
            "profileId": SCOUT_1,
            "campaignId": CAMP_1,
            "campaignName": "Fall",
            "campaignYear": 2026,
            "catalogId": CAT_ID,
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
        }
    )
    _table("campaigns").put_item(
        Item={
            "profileId": SCOUT_2,
            "campaignId": CAMP_2,
            "campaignName": "Fall 2",
            "campaignYear": 2026,
            "catalogId": CAT_ID,
            **({"unitCampaignId": UC_PK, "unitId": UNIT_PK} if joined_camp2 else {}),
        }
    )
    _table("units").put_item(
        Item={
            "pk": f"CAMPAIGN_JOIN#{CAMP_1}",
            "sk": "GUARD",
            "campaignId": CAMP_1,
            "profileId": SCOUT_1,
            "activeUnitCampaignId": UC_PK,
            "unitId": UNIT_PK,
        }
    )
    _table("units").put_item(
        Item={
            "pk": UC_PK,
            "sk": f"MEMBER#{SCOUT_1}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": SCOUT_1,
            "campaignId": CAMP_1,
            "sellerName": "Alex Scout",
            "status": "ACTIVE",
        }
    )
    _table("units").put_item(
        Item={
            "pk": UC_PK,
            "sk": f"MEMBER#{SCOUT_2}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": SCOUT_2,
            "campaignId": CAMP_2,
            "sellerName": "Sam Scout",
            "status": "ACTIVE",
        }
    )
    for pid, qty in ((PROD_1, 10), (PROD_2, 10)):
        _table("unit_campaign_ledger").put_item(
            Item={
                "pk": UC_PK,
                "sk": f"BAL#{pid}",
                "productId": pid,
                "kernelPhysicalQty": qty,
                "soldInPossessionQty": 0,
                "councilOnOrderQty": 0,
                "version": 1,
            }
        )


def _create_event(
    *,
    location: str = "Main Street Market",
    start_at: str | None = None,
    end_at: str | None = None,
    we_owe: bool = False,
    split_method: str = "EQUAL",
    product_ids: list[str] | None = None,
) -> dict[str, Any]:
    s, e = (start_at, end_at) if start_at and end_at else _future_window()
    st, data = _api(
        "POST",
        f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}",
        body={
            "locationName": location,
            "address": "100 Main St",
            "startAt": s,
            "endAt": e,
            "splitMethod": split_method,
            "weOweEnabled": we_owe,
            "productIds": product_ids or [PROD_1, PROD_2],
            "slots": [{"label": "Shift A", "startAt": s, "endAt": e, "capacity": 2}],
        },
    )
    assert st == 201, data
    return data["event"]


def _assert_table_regions(html_body: str) -> None:
    soup = BeautifulSoup(html_body, "html.parser")
    for wrap in soup.select(".kw-table-wrap"):
        assert wrap.get("tabindex") == "0"
        assert wrap.get("role") == "region"
        assert wrap.get("aria-label")


def test_ui_routes_registered_with_expected_security_metadata() -> None:
    ui_routes = [r for r in rest_show_and_sell.router.list_routes() if r.pattern.startswith("/api/ui/")]
    assert [(r.method, r.pattern) for r in ui_routes] == _EXPECTED_UI_ROUTES
    for spec in ui_routes:
        assert spec.auth == "cognito"
        assert spec.require_admin is False
        assert spec.require_mfa is False
        assert spec.cache_control == "no-store"


def test_templates_have_no_unsafe_directives_or_inline_styles() -> None:
    files = sorted(TEMPLATES_DIR.glob("*.html"))
    assert len(files) == 10
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\|\s*safe\b|\{%[-+]?\s*autoescape\b", text, re.IGNORECASE), path
        assert 'style="' not in text, path
        assert "Show and Sell" not in text, path
        forbidden_brand = "Kernel" + "worx"
        for marker in ("TO" + "DO", "FIX" + "ME", "X" * 3, forbidden_brand):
            assert marker not in text, path
    scan_files = (
        sorted((REPO_ROOT / "src" / "templates").rglob("*.html"))
        + sorted((REPO_ROOT / "src" / "handlers").rglob("*.py"))
        + sorted((REPO_ROOT / "frontend" / "src").rglob("*.ts"))
    )
    assert scan_files
    for path in scan_files:
        text = path.read_text(encoding="utf-8")
        for banned in ("Show and Sell", "Show-and-Sell", "S&S"):
            assert banned not in text, f"{path}: {banned}"
    ui_source = (REPO_ROOT / "src" / "handlers" / "ui_show_and_sell.py").read_text(encoding="utf-8")
    assert "rest_show_and_sell" not in ui_source
    assert not hasattr(rest_show_and_sell, "_load_campaign_by_id")
    assert not hasattr(rest_show_and_sell, "_require_profile_write")


def test_p5_r2_ui_slot_editors_hx_target_error_and_opportunities_shell() -> None:
    _seed_base()
    ev = _create_event()
    eid = ev["showAndSellId"]
    enc_ev = quote(eid, safe="")
    slot_id = ev["slots"][0]["slotId"]
    enc_slot = quote(slot_id, safe="")

    # Unit list slot editor DOM contract + hx-target-error + Show & Sell aria-label
    ul_resp = _ui("GET", f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}")
    assert ul_resp["statusCode"] == 200
    ul_soup = BeautifulSoup(ul_resp["body"], "html.parser")
    create_form = ul_soup.select_one('[data-testid="ss-create-form"]')
    assert create_form is not None and create_form.get("hx-target-error") == "#kw-ss-create-error"
    editor = create_form.select_one('[data-ss-slots-editor][data-max-slots="20"][data-min-slots="1"]')
    assert editor is not None
    assert editor.select_one("[data-ss-slots-list] [data-ss-slot-row]") is not None
    assert editor.select_one("[data-ss-remove-slot]") is not None
    assert editor.select_one("[data-ss-remove-slot]").has_attr("disabled")
    assert editor.select_one("[data-ss-add-slot]") is not None
    slot_template = editor.select_one("template[data-ss-slot-template]")
    assert slot_template is not None and "data-ss-slot-row" in str(slot_template)

    # Sign up scout so slot has activeCount > 0 -> data-has-signups="true" and remove disabled
    assert (
        _api("POST", f"/api/v1/show-and-sells/{enc_ev}/slots/{enc_slot}/signups", body={"profileId": SCOUT_1})[0] == 201
    )
    sl_resp = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/slots")
    assert sl_resp["statusCode"] == 200
    sl_soup = BeautifulSoup(sl_resp["body"], "html.parser")
    sl_editor = sl_soup.select_one('[data-testid="ss-slot-editor-form"] [data-ss-slots-editor]')
    assert sl_editor is not None
    row = sl_editor.select_one("[data-ss-slots-list] [data-ss-slot-row]")
    assert row is not None and row.get("data-has-signups") == "true"
    assert row.select_one("[data-ss-remove-slot]").has_attr("disabled")
    start_inp = row.select_one('input[name="slotStartAt"]')
    end_inp = row.select_one('input[name="slotEndAt"]')
    assert start_inp is not None and start_inp.get("type") == "datetime-local"
    assert end_inp is not None and end_inp.get("type") == "datetime-local"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", str(start_inp.get("value")))
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", str(end_inp.get("value")))
    assert "Start (America/Denver)" in sl_editor.get_text()
    assert sl_editor.select_one("template[data-ss-slot-template]") is not None
    assert sl_editor.select_one("[data-ss-add-slot]") is not None

    # Allocations form has hx-target-error
    al_resp = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/allocations")
    al_soup = BeautifulSoup(al_resp["body"], "html.parser")
    al_form = al_soup.select_one('[data-testid="ss-allocations-form"]')
    assert al_form is not None and al_form.get("hx-target-error") == "#kw-ss-alloc-error"

    # Opportunities page has kw-unit-page and back_href to orders
    opp_resp = _ui("GET", f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities", sub=PARENT_SUB)
    opp_soup = BeautifulSoup(opp_resp["body"], "html.parser")
    opp_root = opp_soup.select_one('[data-testid="ss-opportunities-page"]')
    assert opp_root is not None and "kw-unit-page" in (opp_root.get("class") or [])
    back_btn = opp_soup.select_one(".kw-page-header__back")
    assert back_btn is not None
    assert back_btn.get("data-nav") == "/scouts/scout-1/campaigns/camp-1/orders"


def test_p5_r2_ui_sec1_participant_only_and_origin_binding() -> None:
    _seed_base(joined_camp2=False)
    # Also grant PARENT_SUB UNIT_ADMIN so we prove participant_only=True still blocks ACTIVE event signup/cancel!
    _table("units").put_item(
        Item={
            "pk": UNIT_PK,
            "sk": f"GRANT#ACCOUNT#{PARENT_SUB}",
            "unitId": UNIT_PK,
            "accountId": f"ACCOUNT#{PARENT_SUB}",
            "role": "UNIT_ADMIN",
        }
    )
    # Second unit & event to test cross-UC origin mismatch
    unit2 = "UNIT#u-other"
    uc2 = "UC#uc-other"
    _table("units").put_item(
        Item={"pk": unit2, "sk": "METADATA", "unitId": unit2, "displayName": "Other", "timezone": "UTC"}
    )
    _table("units").put_item(
        Item={
            "pk": unit2,
            "sk": f"GRANT#ACCOUNT#{PARENT_SUB}",
            "unitId": unit2,
            "accountId": f"ACCOUNT#{PARENT_SUB}",
            "role": "UNIT_ADMIN",
        }
    )
    _table("units").put_item(
        Item={
            "pk": uc2,
            "sk": "METADATA",
            "unitId": unit2,
            "unitCampaignId": uc2,
            "catalogId": CAT_ID,
            "campaignName": "Other",
            "campaignYear": 2026,
            "isActive": True,
        }
    )
    s_f, e_f = _future_window(hours=24, duration=4)
    st, ev_other_data = _api(
        "POST",
        f"/api/v1/show-and-sells/unit-campaigns/{quote(uc2, safe='')}",
        sub=PARENT_SUB,
        body={
            "locationName": "Other Booth",
            "startAt": s_f,
            "endAt": e_f,
            "productIds": [PROD_1],
            "slots": [{"label": "Shift", "startAt": s_f, "endAt": e_f, "capacity": 2}],
        },
    )
    assert st == 201
    ev_other = ev_other_data["event"]

    # Unjoined campaign on signup/cancel -> 404
    ev_fut = _create_event(location="Future Booth")
    enc_ev_fut = quote(ev_fut["showAndSellId"], safe="")
    enc_slot_fut = quote(ev_fut["slots"][0]["slotId"], safe="")
    assert (
        _ui(
            "POST",
            f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_2}/opportunities/{enc_ev_fut}/slots/{enc_slot_fut}/signup",
            sub=ADMIN_SUB,
        )["statusCode"]
        == 404
    )
    assert (
        _ui(
            "POST",
            f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_2}/opportunities/{enc_ev_fut}/slots/{enc_slot_fut}/cancel",
            sub=ADMIN_SUB,
        )["statusCode"]
        == 404
    )

    # Cross-UC mismatch ({campaignId} UC != {showAndSellId} UC) -> 404 even for Unit Admin
    assert (
        _ui(
            "POST",
            f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities/{quote(ev_other['showAndSellId'], safe='')}/slots/{quote(ev_other['slots'][0]['slotId'], safe='')}/signup",
            sub=PARENT_SUB,
        )["statusCode"]
        == 404
    )

    # ACTIVE event: parent who is also Unit Admin is blocked by participant_only=True
    p_start, p_end = _past_window(hours_ago=1, duration=4)
    ev_act = _create_event(location="Active Booth", start_at=p_start, end_at=p_end)
    enc_act = quote(ev_act["showAndSellId"], safe="")
    enc_act_slot = quote(ev_act["slots"][0]["slotId"], safe="")
    blocked = _ui(
        "POST",
        f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities/{enc_act}/slots/{enc_act_slot}/signup",
        sub=PARENT_SUB,
    )
    assert blocked["statusCode"] == 409

    # Even if admin signed them up directly, opp cancel route is blocked once ACTIVE
    assert (
        _api("POST", f"/api/v1/show-and-sells/{enc_act}/slots/{enc_act_slot}/signups", body={"profileId": SCOUT_1})[0]
        == 201
    )
    blocked_cancel = _ui(
        "POST",
        f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities/{enc_act}/slots/{enc_act_slot}/cancel",
        sub=PARENT_SUB,
    )
    assert blocked_cancel["statusCode"] == 409


def test_p5_r2_ui_stale_conflicts_on_all_9_versioned_routes() -> None:
    _seed_base()
    p_start, p_end = _past_window(hours_ago=6, duration=4)
    ev_fut = _create_event(location="Future Stale")
    enc_fut = quote(ev_fut["showAndSellId"], safe="")
    ev_end = _create_event(location="Ended Stale", start_at=p_start, end_at=p_end, we_owe=True)
    enc_end = quote(ev_end["showAndSellId"], safe="")
    slot_end = ev_end["slots"][0]["slotId"]
    enc_slot_end = quote(slot_end, safe="")

    # Advance ev_fut to version 2 so expectedVersion=1 is stale on slots/settings/cancel/allocations
    assert (
        _api(
            "PATCH",
            f"/api/v1/show-and-sells/{enc_fut}",
            body={"expectedVersion": 1, "locationName": "Future Moved"},
        )[0]
        == 200
    )

    for path, form in (
        (
            f"/api/ui/show-and-sells/{enc_fut}/slots",
            [
                ("expectedVersion", "1"),
                ("slotId", ev_fut["slots"][0]["slotId"]),
                ("slotLabel", "Shift A"),
                ("slotStartAt", ev_fut["startAt"]),
                ("slotEndAt", ev_fut["endAt"]),
                ("slotCapacity", "2"),
            ],
        ),
        (
            f"/api/ui/show-and-sells/{enc_fut}/settings",
            {"expectedVersion": "1", "locationName": "Stale", "splitMethod": "EQUAL"},
        ),
        (
            f"/api/ui/show-and-sells/{enc_fut}/cancel",
            {"expectedVersion": "1", "reason": "Stale cancel"},
        ),
    ):
        resp = _ui("POST", path, form=form)
        assert resp["statusCode"] == 409, path
        assert resp["headers"]["HX-Retarget"] == "#kw-ss-tab-panel"
        assert resp["headers"]["HX-Reswap"] == "innerHTML"
        assert "updated elsewhere" in resp["body"]
        assert "hx-swap-oob=" in resp["body"]
        assert BeautifulSoup(resp["body"], "html.parser").select_one(".kw-callout--warning") is not None

    # Allocations stale conflict
    al_stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_fut}/allocations",
        form=[("expectedVersion", "1"), ("productId", PROD_1), ("allocatedQty", "2")],
    )
    assert al_stale["statusCode"] == 409
    assert al_stale["headers"]["HX-Retarget"] == "#kw-ss-tab-panel"
    assert al_stale["headers"]["HX-Reswap"] == "innerHTML"
    assert "updated elsewhere" in al_stale["body"]
    assert BeautifulSoup(al_stale["body"], "html.parser").select_one(".kw-callout--warning") is not None

    # Non-stale error on settings route re-raises (not swallowed as stale banner)
    non_stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_end}/settings",
        form={"expectedVersion": "1", "locationName": "Bad", "splitMethod": "BOGUS"},
    )
    assert non_stale["statusCode"] == 422

    # Non-stale 409 on allocations (ALLOCATION_BELOW_SOLD after sale) re-raises
    assert (
        _api(
            "PUT",
            f"/api/v1/show-and-sells/{enc_end}/allocations",
            body={"expectedVersion": 1, "allocations": [{"productId": PROD_1, "allocatedQty": 2}]},
        )[0]
        == 200
    )
    sale_time = (datetime.fromisoformat(p_start.replace("Z", "+00:00")) + timedelta(hours=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    st, sale_data = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_end}/sales",
        body={
            "expectedVersion": 2,
            "saleAt": sale_time,
            "paymentMethod": "Cash",
            "buyerName": "Stale Buyer",
            "items": [{"productId": PROD_1, "immediateQty": 1, "weOweQty": 2}],
        },
    )
    assert st == 201
    below_sold = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_end}/allocations",
        form=[("expectedVersion", "3"), ("productId", PROD_1), ("allocatedQty", "0")],
    )
    assert below_sold["statusCode"] == 409
    assert "updated elsewhere" not in below_sold["body"]

    # Confirm work stale conflict
    assert (
        _api("POST", f"/api/v1/show-and-sells/{enc_end}/slots/{enc_slot_end}/signups", body={"profileId": SCOUT_1})[0]
        == 201
    )
    assert (
        _api(
            "PUT",
            f"/api/v1/show-and-sells/{enc_end}/slots/{enc_slot_end}/signups/{ENC_S1}/work",
            body={"actualMinutes": 30, "expectedVersion": 1},
        )[0]
        == 200
    )
    work_stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_end}/slots/{enc_slot_end}/signups/{ENC_S1}/work",
        form={"actualMinutes": "60", "expectedVersion": "1"},
    )
    assert work_stale["statusCode"] == 409
    assert work_stale["headers"]["HX-Retarget"] == "#kw-ss-tab-panel"
    assert work_stale["headers"]["HX-Reswap"] == "innerHTML"
    assert "updated elsewhere" in work_stale["body"]

    # Non-stale 409 on confirm_work (e.g. scheduled event) re-raises
    assert (
        _api(
            "POST",
            f"/api/v1/show-and-sells/{enc_fut}/slots/{quote(ev_fut['slots'][0]['slotId'], safe='')}/signups",
            body={"profileId": SCOUT_1},
        )[0]
        == 201
    )
    work_non_stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_fut}/slots/{quote(ev_fut['slots'][0]['slotId'], safe='')}/signups/{ENC_S1}/work",
        form={"actualMinutes": "10", "expectedVersion": "1"},
    )
    assert work_non_stale["statusCode"] == 409
    assert "updated elsewhere" not in work_non_stale["body"]

    # We Owe stale conflict on all 4 actions + non-stale 409 re-raise
    wid = quote(sale_data["createdWeOwe"][0]["weOweId"], safe="")
    assert (
        _api("POST", f"/api/v1/show-and-sells/we-owe/{wid}/reserve", body={"expectedVersion": 1, "quantity": 1})[0]
        == 200
    )
    for action in ("reserve", "release", "fulfill", "cancel"):
        form = {"expectedVersion": "1", "quantity": "1"}
        if action == "fulfill":
            form["source"] = "KERNEL_STOCK"
        resp = _ui("POST", f"/api/ui/show-and-sells/we-owe/{wid}/{action}", form=form)
        assert resp["statusCode"] == 409, action
        assert resp["headers"]["HX-Retarget"] == "#kw-uc-tab-panel"
        assert resp["headers"]["HX-Reswap"] == "innerHTML"
        assert "updated elsewhere" in resp["body"]
        assert "hx-swap-oob=" in resp["body"]
        ow_soup = BeautifulSoup(resp["body"], "html.parser")
        assert ow_soup.select_one(".kw-callout--warning") is not None
        for f in ow_soup.select("form"):
            assert f.get("hx-target-error") is not None

    # Non-stale 409 on We Owe (release more than reserved) re-raises
    ow_non_stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{wid}/release",
        form={"expectedVersion": "2", "quantity": "99"},
    )
    assert ow_non_stale["statusCode"] == 409
    assert "updated elsewhere" not in ow_non_stale["body"]


def test_p5_r2_ui_tab_sections_passed_to_get_show_and_sell(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    ev = _create_event(location="Sections Booth")
    enc_ev = quote(ev["showAndSellId"], safe="")
    captured: list[frozenset[str] | None] = []
    orig_get = ui_show_and_sell.get_show_and_sell

    def spy_get(req: HttpRequest, **kwargs: Any) -> Any:
        assert kwargs.get("verified_context") is not None
        captured.append(kwargs.get("sections"))
        return orig_get(req, **kwargs)

    monkeypatch.setattr(ui_show_and_sell, "get_show_and_sell", spy_get)
    for tab, expected in (
        ("slots", frozenset({"slots"})),
        ("allocations", frozenset({"allocations"})),
        ("sales", frozenset({"sales"})),
        ("print", frozenset({"print"})),
        ("finalization", frozenset({"finalization"})),
    ):
        captured.clear()
        assert _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/{tab}")["statusCode"] == 200
        assert captured == [expected]


def test_unit_list_and_create_event_flow() -> None:
    _seed_base()
    # Empty list
    resp = _ui("GET", f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}")
    assert resp["statusCode"] == 200
    assert resp["headers"]["Cache-Control"] == "no-store"
    assert "No Show &amp; Sell events yet" in resp["body"]
    assert 'id="kw-uc-shell-header"' in resp["body"]
    assert 'hx-swap-oob="outerHTML"' in resp["body"]
    assert 'id="kw-uc-tablist"' not in resp["body"]

    # Create via form with local datetime (America/Denver)
    create_resp = _ui(
        "POST",
        f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
        form=[
            ("locationName", "<script>Booth</script>"),
            ("address", "42 Elm Ave"),
            ("startAt", "2027-07-04T10:00"),
            ("endAt", "2027-07-04T14:00"),
            ("splitMethod", "EQUAL"),
            ("weOweEnabled", "true"),
            ("productIds", PROD_1),
            ("slotLabel", "Morning"),
            ("slotStartAt", "2027-07-04T10:00"),
            ("slotEndAt", "2027-07-04T14:00"),
            ("slotCapacity", "3"),
            ("idempotencyKey", "idem-ui-create-1"),
        ],
    )
    assert create_resp["statusCode"] == 200
    assert "&lt;script&gt;Booth&lt;/script&gt;" in create_resp["body"]
    assert "<script>Booth</script>" not in create_resp["body"]
    assert "Show &amp; Sell event created" in create_resp["body"]
    _assert_table_regions(create_resp["body"])

    # weOweEnabled=True emits an OOB replacement of #kw-uc-tablist with the We Owe tab.
    create_soup = BeautifulSoup(create_resp["body"], "html.parser")
    oob_tablist = create_soup.select_one("#kw-uc-tablist")
    assert oob_tablist is not None
    assert oob_tablist.get("hx-swap-oob") == "outerHTML"
    oob_tabs = oob_tablist.select('button[role="tab"][data-kw-tab]')
    assert [t["data-kw-tab"] for t in oob_tabs] == [
        "stock",
        "show-sells",
        "custody",
        "orders",
        "credits",
        "movements",
        "we-owe",
    ]
    selected_oob = [t for t in oob_tabs if t["aria-selected"] == "true"]
    assert len(selected_oob) == 1 and selected_oob[0]["data-kw-tab"] == "show-sells"
    we_owe_tab = create_soup.select_one("#kw-uc-tab-we-owe")
    assert we_owe_tab is not None
    assert we_owe_tab["data-nav"] == "/units/u-ui-ss-1/campaigns/uc-ui-ss-1/we-owe"
    assert "%23" not in create_resp["body"]

    list_soup = BeautifulSoup(create_resp["body"], "html.parser")
    manage_links = list_soup.select("a[data-nav][href*='/show-sells/']")
    assert len(manage_links) == 1
    manage_url = manage_links[0].get("href")
    assert manage_links[0].get("data-nav") == manage_url
    assert manage_url is not None
    assert manage_url.startswith("/units/u-ui-ss-1/campaigns/uc-ui-ss-1/show-sells/")
    assert "#" not in manage_url and "%23" not in manage_url and "EVENT#" not in manage_url

    # Create via JSON body (list slots branch)
    s, e = _future_window(hours=96)
    json_create = _ui(
        "POST",
        f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
        json_body={
            "locationName": "Park Kiosk",
            "startAt": s,
            "endAt": e,
            "splitMethod": "TIME_WORKED",
            "weOweEnabled": False,
            "productIds": [PROD_1],
            "slots": [{"label": "Shift 1", "startAt": s, "endAt": e, "capacity": 2}],
        },
    )
    assert json_create["statusCode"] == 200
    assert "Park Kiosk" in json_create["body"]
    # weOweEnabled=False does not emit an OOB tablist (and never leaks UUID-prefixed URLs).
    assert 'id="kw-uc-tablist"' not in json_create["body"]
    assert 'id="kw-uc-tab-we-owe"' not in json_create["body"]


def test_unit_list_inactive_uc_and_create_validation_errors() -> None:
    _seed_base(is_active=False)
    resp = _ui("GET", f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}")
    assert resp["statusCode"] == 200
    assert "inactive" in resp["body"].lower()

    # Auth runs before parsing invalid datetime/slots
    denied = _ui(
        "POST",
        f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
        sub=OUTSIDER_SUB,
        form={"startAt": "", "slots": "not-json"},
    )
    assert denied["statusCode"] == 404

    # Validation helper branches
    assert ui_show_and_sell._status_class("UNKNOWN") == "default"
    assert ui_show_and_sell._active_ss_tab("bogus") == "slots"
    assert ui_show_and_sell._zone("Invalid/Zone") == UTC
    assert ui_show_and_sell._as_str_list(123) == []
    assert ui_show_and_sell._as_str_list("one") == ["one"]
    assert ui_show_and_sell._as_raw_str_list(["", "two"]) == ["", "two"]
    assert ui_show_and_sell._as_raw_str_list(" one ") == [" one "]
    assert ui_show_and_sell._as_raw_str_list(123) == []
    assert ui_show_and_sell._has_present_field({}, "expectedVersion") is False
    assert ui_show_and_sell._has_present_field({"expectedVersion": None}, "expectedVersion") is False
    assert ui_show_and_sell._has_present_field({"expectedVersion": "   "}, "expectedVersion") is False
    assert ui_show_and_sell._has_present_field({"expectedVersion": 2}, "expectedVersion") is True
    assert ui_show_and_sell._to_utc_iso("2027-07-04T10:00:30", "America/Denver", "startAt") == "2027-07-04T16:00:30Z"
    assert ui_show_and_sell._to_utc_iso("2027-07-04T10:00Z", "America/Denver", "startAt") == "2027-07-04T10:00:00Z"
    assert ui_show_and_sell._to_utc_iso("2027-07-04T10:00-06:00", "America/Denver", "startAt") == "2027-07-04T16:00:00Z"
    # ARCH-3: date-only strings without "T" and nonexistent DST spring-forward times raise INVALID_INPUT.
    for bad_ts in ("not-a-date", "2027-07-04", "2026-03-08T02:30"):
        with pytest.raises(AppError) as bad_ts_exc:
            ui_show_and_sell._to_utc_iso(bad_ts, "America/New_York", "startAt")
        assert bad_ts_exc.value.error_code == ErrorCode.INVALID_INPUT
    assert ui_show_and_sell._to_local_input("2027-07-04T16:00:00Z", "America/Denver") == "2027-07-04T10:00"
    assert ui_show_and_sell._to_local_input("2027-07-04T16:00:00", "America/Denver") == "2027-07-04T10:00"
    assert ui_show_and_sell._to_local_input("not-a-date", "America/Denver") == ""
    assert not hasattr(ui_show_and_sell, "_has_tz_offset")
    with pytest.raises(AppError) as exc_invalid_cal:
        ui_show_and_sell._to_utc_iso("2027-02-30T10:00", "America/Denver", "startAt")
    assert exc_invalid_cal.value.error_code == ErrorCode.INVALID_INPUT
    assert "not a valid date/time" in exc_invalid_cal.value.message
    with pytest.raises(AppError) as exc_missing:
        ui_show_and_sell._to_utc_iso("", "UTC", "startAt")
    assert exc_missing.value.error_code == ErrorCode.INVALID_INPUT
    with pytest.raises(AppError):
        ui_show_and_sell._parse_json_list("{bad", "slots")
    with pytest.raises(AppError):
        ui_show_and_sell._parse_json_list("{}", "slots")
    with pytest.raises(AppError) as exc_non_obj_slot:
        ui_show_and_sell._parse_slots({"slots": json.dumps(["bad"])}, "UTC", assign_id=False)
    assert exc_non_obj_slot.value.error_code == ErrorCode.INVALID_INPUT
    with pytest.raises(AppError) as exc_non_obj_alloc:
        ui_show_and_sell._parse_alloc_pairs({"allocations": [123]})
    assert exc_non_obj_alloc.value.error_code == ErrorCode.INVALID_INPUT
    with pytest.raises(AppError) as exc_missing_qty:
        ui_show_and_sell._parse_alloc_pairs({"productId": [PROD_1, PROD_2], "allocatedQty": ["3"]})
    assert exc_missing_qty.value.error_code == ErrorCode.INVALID_INPUT
    with pytest.raises(AppError):
        ui_show_and_sell._load_catalog("CATALOG#missing")
    # JSON string slots/allocations parsing (converts naive local & offset timestamps via Unit TZ)
    assert ui_show_and_sell._parse_slots({"slots": json.dumps([{"label": "A"}])}, "UTC", assign_id=False) == [
        {"label": "A"}
    ]
    assert ui_show_and_sell._parse_slots(
        {
            "slots": json.dumps(
                [{"label": "A", "startAt": "2027-07-04T10:00", "endAt": "2027-07-04T12:00-06:00", "capacity": 2}]
            )
        },
        "America/Denver",
        assign_id=False,
    ) == [{"label": "A", "startAt": "2027-07-04T16:00:00Z", "endAt": "2027-07-04T18:00:00Z", "capacity": 2}]
    assert ui_show_and_sell._parse_alloc_pairs(
        {"allocations": json.dumps([{"productId": PROD_1, "allocatedQty": 2}])}
    ) == [{"productId": PROD_1, "allocatedQty": 2}]
    assert ui_show_and_sell._parse_alloc_pairs({"allocations": [{"productId": PROD_1, "allocatedQty": 3}]}) == [
        {"productId": PROD_1, "allocatedQty": 3}
    ]
    # Parallel array preservation (#22): blank positions never shift later rows.
    with pytest.raises(AppError) as exc_blank_label:
        ui_show_and_sell._parse_slots(
            {
                "slotLabel": ["Shift A", "   "],
                "slotStartAt": ["2027-07-04T10:00Z", "2027-07-04T12:00Z"],
                "slotEndAt": ["2027-07-04T12:00Z", "2027-07-04T14:00Z"],
                "slotCapacity": ["2", "3"],
                "slotId": ["", "SLOT#existing"],
            },
            "UTC",
            assign_id=False,
        )
    assert exc_blank_label.value.error_code == ErrorCode.INVALID_INPUT
    assert exc_blank_label.value.message == "Slot label is required"
    parsed_slots = ui_show_and_sell._parse_slots(
        {
            "slotLabel": [" New ", " Existing "],
            "slotStartAt": ["2027-07-04T10:00Z", "2027-07-04T12:00Z"],
            "slotEndAt": ["2027-07-04T12:00Z", "2027-07-04T14:00Z"],
            "slotCapacity": [" 2 ", " 4 "],
            "slotId": ["", " SLOT#existing "],
        },
        "UTC",
        assign_id=False,
    )
    assert "slotId" not in parsed_slots[0]
    assert parsed_slots[0]["label"] == "New"
    assert parsed_slots[0]["capacity"] == 2
    assert parsed_slots[1]["slotId"] == "SLOT#existing"
    assert parsed_slots[1]["label"] == "Existing"
    assert parsed_slots[1]["capacity"] == 4
    with pytest.raises(AppError) as exc_blank_pid:
        ui_show_and_sell._parse_alloc_pairs({"productId": ["  ", PROD_1], "allocatedQty": ["1", "2"]})
    assert exc_blank_pid.value.error_code == ErrorCode.INVALID_INPUT
    assert exc_blank_pid.value.message == "productId is required"
    with pytest.raises(AppError) as exc_blank_qty:
        ui_show_and_sell._parse_alloc_pairs({"productId": [PROD_1, PROD_2], "allocatedQty": ["", "5"]})
    assert exc_blank_qty.value.error_code == ErrorCode.INVALID_INPUT
    assert ui_show_and_sell._parse_alloc_pairs({"productId": [f" {PROD_1} "], "allocatedQty": [" 7 "]}) == [
        {"productId": PROD_1, "allocatedQty": 7}
    ]


def test_event_shell_slots_settings_signups_work_and_cancel() -> None:
    _seed_base()
    ev = _create_event()
    eid = ev["showAndSellId"]
    enc_ev = quote(eid, safe="")
    slot_id = ev["slots"][0]["slotId"]
    enc_slot = quote(slot_id, safe="")

    # Shell
    shell = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/shell", query={"tab": "sales"})
    assert shell["statusCode"] == 200
    assert f'data-kw-shell-key="ss|{UNIT_PK}|{UC_PK}|{eid}"' in shell["body"]
    assert 'aria-labelledby="kw-ss-tab-sales"' in shell["body"]
    assert "data-kw-show-sell-panel" in shell["body"]
    for tab in ("slots", "allocations", "sales", "print", "finalization"):
        assert f'id="kw-ss-tab-{tab}"' in shell["body"]

    shell_soup = BeautifulSoup(shell["body"], "html.parser")
    ev_bare = eid.removeprefix("EVENT#")
    expected_base = f"/units/u-ui-ss-1/campaigns/uc-ui-ss-1/show-sells/{ev_bare}"
    for tab in ("slots", "allocations", "sales", "print", "finalization", "report"):
        tab_btn = shell_soup.select_one(f"#kw-ss-tab-{tab}")
        assert tab_btn is not None and tab_btn.get("data-nav") == f"{expected_base}/{tab}"
    back = shell_soup.select_one(".kw-page-header__back")
    assert back is not None and back.get("data-nav") == "/units/u-ui-ss-1/campaigns/uc-ui-ss-1/show-sells"
    for el in shell_soup.select("[data-nav]"):
        assert "#" not in (el.get("data-nav") or "") and "%23" not in (el.get("data-nav") or "")

    # Slots initial GET
    slots_resp = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/slots")
    assert slots_resp["statusCode"] == 200
    assert 'id="kw-ss-shell-header"' in slots_resp["body"]
    assert 'hx-swap-oob="outerHTML"' in slots_resp["body"]
    assert "0 / 2" in slots_resp["body"]
    assert "ss-settings-form" in slots_resp["body"]
    assert "ss-cancel-form" in slots_resp["body"]
    # Settings form has NO startAt/endAt inputs; slot editor label enforces non-whitespace pattern.
    soup = BeautifulSoup(slots_resp["body"], "html.parser")
    settings_form = soup.select_one('[data-testid="ss-settings-form"]')
    assert settings_form is not None
    assert settings_form.select_one('[name="startAt"]') is None
    assert settings_form.select_one('[name="endAt"]') is None
    assert settings_form.get("hx-target-error") == "#kw-ss-settings-error"
    slot_editor = soup.select_one('[data-testid="ss-slot-editor-form"]')
    assert slot_editor is not None
    assert slot_editor.get("hx-target-error") == "#kw-ss-slots-editor-error"
    label_input = slot_editor.select_one('input[name="slotLabel"]')
    assert label_input is not None and label_input.get("pattern") == r".*\S.*"
    cancel_form = soup.select_one('[data-testid="ss-cancel-form"]')
    assert cancel_form is not None and cancel_form.get("hx-target-error") == "#kw-ss-cancel-error"

    # Admin signup on SCHEDULED event: work minutes cell is plain text (not editable), Add Scout is shown.
    signup_resp = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_ev}/slots/{enc_slot}/signups",
        form={"profileId": SCOUT_1, "idempotencyKey": "idem-su-1"},
    )
    assert signup_resp["statusCode"] == 200
    assert "Alex Scout" in signup_resp["body"]
    assert "1 / 2" in signup_resp["body"]
    assert "<kw-ics-button" in signup_resp["body"]
    su_soup = BeautifulSoup(signup_resp["body"], "html.parser")
    assert su_soup.select_one('input[name="actualMinutes"]') is None
    assert "0m" in su_soup.select_one("tbody tr").get_text()
    add_scout_form = su_soup.select_one('form[hx-post$="/signups"]')
    assert add_scout_form is not None
    assert add_scout_form.get("hx-target-422") is not None
    assert add_scout_form.get("hx-target-error") is not None
    cancel_su_btn = su_soup.select_one('button[hx-post$="/cancel"]')
    assert cancel_su_btn is not None
    assert cancel_su_btn.get("hx-target-422") is not None
    assert cancel_su_btn.get("hx-target-error") is not None
    _assert_table_regions(signup_resp["body"])

    # Inactive Unit Campaign hides Add Scout form even on SCHEDULED event (#25).
    _table("units").update_item(
        Key={"pk": UC_PK, "sk": "METADATA"},
        UpdateExpression="SET isActive = :f",
        ExpressionAttributeValues={":f": False},
    )
    inactive_slots = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/slots")
    assert inactive_slots["statusCode"] == 200
    assert BeautifulSoup(inactive_slots["body"], "html.parser").select_one('form[hx-post$="/signups"]') is None
    _table("units").update_item(
        Key={"pk": UC_PK, "sk": "METADATA"},
        UpdateExpression="SET isActive = :t",
        ExpressionAttributeValues={":t": True},
    )

    # Confirm work on a SCHEDULED event returns conflict (no minutes allowed yet) -> test on active event below
    # Update settings (reschedule excluded)
    set_resp = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_ev}/settings",
        form={
            "expectedVersion": "2",
            "locationName": "Updated Market",
            "address": "200 Oak St",
            "splitMethod": "TIME_WORKED",
            "weOweEnabled": "true",
            "startAt": "2030-01-01T00:00:00Z",
        },
    )
    assert set_resp["statusCode"] == 200
    assert "Updated Market" in set_resp["body"]

    # Update slots (preserve existing slot + add blank slotId new slot)
    s_new, e_new = ev["startAt"], ev["endAt"]
    up_slots = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_ev}/slots",
        form=[
            ("expectedVersion", "3"),
            ("slotId", slot_id),
            ("slotLabel", "Shift A Updated"),
            ("slotStartAt", s_new),
            ("slotEndAt", e_new),
            ("slotCapacity", "3"),
            ("slotId", ""),
            ("slotLabel", "Shift B"),
            ("slotStartAt", s_new),
            ("slotEndAt", e_new),
            ("slotCapacity", "2"),
        ],
    )
    assert up_slots["statusCode"] == 200
    assert "Shift A Updated" in up_slots["body"]
    assert "Shift B" in up_slots["body"]

    # Admin cancel signup
    can_su = _ui("POST", f"/api/ui/show-and-sells/{enc_ev}/slots/{enc_slot}/signups/{ENC_S1}/cancel")
    assert can_su["statusCode"] == 200
    assert "Signup cancelled" in can_su["body"]

    # Cancel event -> settings switches to read-only summary (#24).
    can_ev = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_ev}/cancel",
        form={"expectedVersion": "5", "reason": "Rain delay", "idempotencyKey": "idem-can-1"},
    )
    assert can_ev["statusCode"] == 200
    assert "CANCELLED" in can_ev["body"]
    assert "ss-cancel-form" not in can_ev["body"]
    can_soup = BeautifulSoup(can_ev["body"], "html.parser")
    assert can_soup.select_one('[data-testid="ss-settings-form"]') is None
    assert "Updated Market" in can_ev["body"]
    assert "Time Worked" in can_ev["body"]
    assert "Yes" in can_ev["body"]


def test_allocations_warning_sales_print_work_and_finalization() -> None:
    _seed_base()
    # Event 1 in the past (ENDED) for sales, work confirmation, print, and finalization
    p_start, p_end = _past_window(hours_ago=8, duration=4)
    ev1 = _create_event(location="Ended Booth", start_at=p_start, end_at=p_end, we_owe=True, split_method="TIME_WORKED")
    eid1 = ev1["showAndSellId"]
    enc_ev1 = quote(eid1, safe="")
    slot1 = ev1["slots"][0]["slotId"]
    enc_slot1 = quote(slot1, safe="")

    # Event 2 in the future (non-overlapping) to trigger SEQUENTIAL_OVER_ASSIGNMENT warning
    f_start, f_end = _future_window(hours=48, duration=4)
    ev2 = _create_event(location="Future Booth", start_at=f_start, end_at=f_end)
    eid2 = ev2["showAndSellId"]
    enc_ev2 = quote(eid2, safe="")

    # Allocations GET & POST on ev1 (no warning)
    alloc_get = _ui("GET", f"/api/ui/show-and-sells/{enc_ev1}/allocations")
    assert alloc_get["statusCode"] == 200
    assert 'hx-swap-oob="outerHTML"' in alloc_get["body"]
    _assert_table_regions(alloc_get["body"])

    alloc_ok = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_ev1}/allocations",
        form=[("expectedVersion", "1"), ("productId", PROD_1), ("allocatedQty", "8")],
    )
    assert alloc_ok["statusCode"] == 200
    assert "Allocations updated" in alloc_ok["body"]

    # Allocations POST on ev2 -> SEQUENTIAL_OVER_ASSIGNMENT warning (8 + 5 > 10)
    alloc_warn = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_ev2}/allocations",
        form=[("expectedVersion", "1"), ("productId", PROD_1), ("allocatedQty", "5")],
    )
    assert alloc_warn["statusCode"] == 200
    assert 'role="alert"' in alloc_warn["body"]
    assert "SEQUENTIAL_OVER_ASSIGNMENT" in alloc_warn["body"]
    assert "available 10, assigned 13, overage 3" in alloc_warn["body"]

    # Print tab on 0-sale event
    print_zero = _ui("GET", f"/api/ui/show-and-sells/{enc_ev1}/print")
    assert print_zero["statusCode"] == 200
    assert "<kw-print-sheets" in print_zero["body"]
    soup_p = BeautifulSoup(print_zero["body"], "html.parser")
    assert soup_p.find("script") is None
    print_cfg = json.loads(soup_p.select_one("kw-print-sheets")["data-config"])
    assert print_cfg["locationName"] == "Ended Booth"
    assert print_cfg["paymentMethods"] == [{"displayName": "Venmo Pack", "qrCodeUrl": None}]
    assert any(p["productName"] == "Butter Tin" and p["allocatedQty"] == 8 for p in print_cfg["products"])

    # Admin signups + confirm work (with and without expectedVersion)
    assert (
        _api("POST", f"/api/v1/show-and-sells/{enc_ev1}/slots/{enc_slot1}/signups", body={"profileId": SCOUT_1})[0]
        == 201
    )
    assert (
        _api("POST", f"/api/v1/show-and-sells/{enc_ev1}/slots/{enc_slot1}/signups", body={"profileId": SCOUT_2})[0]
        == 201
    )
    w1 = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_ev1}/slots/{enc_slot1}/signups/{ENC_S1}/work",
        form={"actualMinutes": "120", "expectedVersion": "1"},
    )
    assert w1["statusCode"] == 200
    assert "Work minutes confirmed" in w1["body"]
    work_form = BeautifulSoup(w1["body"], "html.parser").select_one('form[hx-post$="/work"]')
    assert work_form is not None and work_form.get("hx-target-error") is not None
    # Integer JSON expectedVersion is forwarded (#28): wrong version returns 409 conflict.
    w1_stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_ev1}/slots/{enc_slot1}/signups/{ENC_S1}/work",
        json_body={"actualMinutes": 125, "expectedVersion": 99},
    )
    assert w1_stale["statusCode"] == 409
    w1_json_ok = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_ev1}/slots/{enc_slot1}/signups/{ENC_S1}/work",
        json_body={"actualMinutes": 120, "expectedVersion": 2},
    )
    assert w1_json_ok["statusCode"] == 200
    # Second scout stays at 0 minutes to cover eligible_scouts filter; also confirm with omitted expectedVersion
    w2 = _ui(
        "POST",
        f"/api/ui/show-and-sells/{enc_ev1}/slots/{enc_slot1}/signups/{quote(SCOUT_2, safe='')}/work",
        form={"actualMinutes": "0"},
    )
    assert w2["statusCode"] == 200

    # Record active sale (Other + We Owe) and a voided sale
    sale_time = (datetime.fromisoformat(p_start.replace("Z", "+00:00")) + timedelta(hours=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    st, s1 = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev1}/sales",
        body={
            "expectedVersion": 4,
            "saleAt": sale_time,
            "paymentMethod": "Other",
            "otherDetails": "Cash $15 + Venmo $15",
            "buyerName": "Jordan Buyer",
            "items": [{"productId": PROD_1, "immediateQty": 1, "weOweQty": 1}],
        },
    )
    assert st == 201, s1
    st, s2 = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev1}/sales",
        body={
            "expectedVersion": 5,
            "saleAt": sale_time,
            "paymentMethod": "Cash",
            "items": [{"productId": PROD_2, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert st == 201, s2
    st, _ = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev1}/sales/{quote(s2['sale']['saleId'], safe='')}/void",
        body={"expectedVersion": 6, "reason": "Duplicate"},
    )
    assert st == 200

    # Sales tab
    sales_resp = _ui("GET", f"/api/ui/show-and-sells/{enc_ev1}/sales")
    assert sales_resp["statusCode"] == 200
    assert "<kw-sales-desk" in sales_resp["body"]
    assert "Cash $15 + Venmo $15" in sales_resp["body"]
    assert "Other" in sales_resp["body"]
    assert "VOIDED" in sales_resp["body"]
    assert "data-void-sale" in sales_resp["body"]
    soup_s = BeautifulSoup(sales_resp["body"], "html.parser")
    assert soup_s.find("script") is None
    sd_cfg = json.loads(soup_s.select_one("kw-sales-desk")["data-config"])
    assert sd_cfg["weOweEnabled"] is True
    assert sd_cfg["showAndSellId"] == eid1
    assert any(p.get("remainingQty") == 7 for p in sd_cfg["products"])
    # Sale Edit button + JSON payload matches Shared Contract #1 (#16) and carries revision (PRIN-1).
    actions_div = soup_s.select_one(".kw-sales-desk__actions")
    assert actions_div is not None
    edit_btn = actions_div.select_one("button[data-edit-sale]")
    void_btn = actions_div.select_one("button[data-void-sale]")
    assert edit_btn is not None and void_btn is not None
    assert void_btn.get("data-expected-revision") == "1"
    edit_payload = json.loads(edit_btn["data-edit-sale"])
    assert edit_payload == {
        "saleId": s1["sale"]["saleId"],
        "saleAt": sale_time,
        "revision": 1,
        "paymentMethod": "Other",
        "otherDetails": "Cash $15 + Venmo $15",
        "buyerName": "Jordan Buyer",
        "buyerPhone": "",
        "buyerEmail": "",
        "items": [{"productId": PROD_1, "immediateQty": 1, "weOweQty": 1}],
    }
    _assert_table_regions(sales_resp["body"])

    # Finalization tab before finalize
    fin_pre = _ui("GET", f"/api/ui/show-and-sells/{enc_ev1}/finalization")
    assert fin_pre["statusCode"] == 200
    assert "<kw-finalization-form" in fin_pre["body"]
    soup_f1 = BeautifulSoup(fin_pre["body"], "html.parser")
    assert soup_f1.find("script") is None
    fin_cfg1 = json.loads(soup_f1.select_one("kw-finalization-form")["data-config"])
    assert fin_cfg1["isReopen"] is False
    assert "approvedFinalizationVersion" not in fin_cfg1
    assert [s["profileId"] for s in fin_cfg1["eligibleScouts"]] == [SCOUT_1]

    # Finalize, then verify finalization tab with APPROVED snapshot, then reopen and verify SUSPENDED + prefill
    st, _ = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev1}/finalize",
        body={
            "expectedVersion": 7,
            "returnsByProductId": {PROD_1: 7},
            "actualCashCents": 0,
            "roundingAssignments": {SCOUT_1: 0},
        },
    )
    assert st == 200
    fin_app = _ui("GET", f"/api/ui/show-and-sells/{enc_ev1}/finalization")
    assert fin_app["statusCode"] == 200
    soup_f2 = BeautifulSoup(fin_app["body"], "html.parser")
    assert soup_f2.find("script") is None
    fin_cfg2 = json.loads(soup_f2.select_one("kw-finalization-form")["data-config"])
    assert fin_cfg2["approvedFinalizationVersion"] == 1
    assert fin_cfg2["returnProducts"][0]["actualReturnQty"] == 7
    assert "APPROVED" in fin_app["body"]
    assert soup_f2.select_one("#kw-ss-fin-warnings") is None
    _assert_table_regions(fin_app["body"])

    # Persistent finalization warnings render in #kw-ss-fin-warnings and history Notes (#19).
    fin_rows = _table("unit_campaign_ledger").query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
        ExpressionAttributeValues={":pk": UC_PK, ":prefix": f"FINAL#{eid1}#"},
    )["Items"]
    assert fin_rows
    _table("unit_campaign_ledger").update_item(
        Key={"pk": fin_rows[0]["pk"], "sk": fin_rows[0]["sk"]},
        UpdateExpression="SET warnings = :w",
        ExpressionAttributeValues={
            ":w": [
                {"code": "AUTOMATIC_ALLOCATION_REDUCTION", "message": "Reduced later booth by 1"},
                {"code": "CODE_ONLY_WARNING"},
                "ignored-non-mapping",
            ]
        },
    )
    fin_warn = _ui("GET", f"/api/ui/show-and-sells/{enc_ev1}/finalization")
    assert fin_warn["statusCode"] == 200
    soup_fw = BeautifulSoup(fin_warn["body"], "html.parser")
    warn_alerts = soup_fw.select('#kw-ss-fin-warnings div[role="alert"].kw-callout.kw-callout--warning')
    assert [el.get_text(strip=True) for el in warn_alerts] == [
        "Reduced later booth by 1",
        "CODE_ONLY_WARNING",
    ]
    assert "ignored-non-mapping" not in fin_warn["body"]
    hist_row_text = soup_fw.select_one('[data-testid="ss-fin-row-v1"]').get_text()
    assert "Reduced later booth by 1" in hist_row_text
    assert "CODE_ONLY_WARNING" in hist_row_text

    # Test We Owe reserve / release / fulfill UI flows while FINALIZED (before reopen blocks We Owe mutations).
    ow_list = _ui("GET", f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}/we-owe")
    assert ow_list["statusCode"] == 200
    assert "Jordan Buyer" in ow_list["body"]
    assert 'id="kw-uc-shell-header"' in ow_list["body"]
    assert 'hx-swap-oob="outerHTML"' in ow_list["body"]
    _assert_table_regions(ow_list["body"])

    ow_items = _api("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}/we-owe")[1]["obligations"]
    wid = quote(ow_items[0]["weOweId"], safe="")
    # Unreserved We Owe defaults fulfill source to EXTERNAL_COUNCIL and qty to uncoveredQty (#31, #3).
    ow_soup0 = BeautifulSoup(ow_list["body"], "html.parser")
    fulfill_form0 = ow_soup0.select_one(f'[data-testid="we-owe-fulfill-{ow_items[0]["weOweId"]}"]')
    assert fulfill_form0.select_one('option[value="EXTERNAL_COUNCIL"]').has_attr("selected")
    assert not fulfill_form0.select_one('option[value="KERNEL_STOCK"]').has_attr("selected")
    assert fulfill_form0.select_one('input[name="quantity"]')["value"] == "1"

    r1 = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{wid}/reserve",
        form={"expectedVersion": "1", "quantity": "1", "idempotencyKey": "idem-res-1"},
    )
    assert r1["statusCode"] == 200 and "Stock reserved for We Owe" in r1["body"]
    # Reserved We Owe defaults fulfill source to KERNEL_STOCK and qty to reservedQty; cancel falls back to 1.
    ow_soup1 = BeautifulSoup(r1["body"], "html.parser")
    fulfill_form1 = ow_soup1.select_one(f'[data-testid="we-owe-fulfill-{ow_items[0]["weOweId"]}"]')
    assert fulfill_form1.select_one('option[value="KERNEL_STOCK"]').has_attr("selected")
    assert not fulfill_form1.select_one('option[value="EXTERNAL_COUNCIL"]').has_attr("selected")
    assert fulfill_form1.select_one('input[name="quantity"]')["value"] == "1"
    cancel_form1 = ow_soup1.select_one(f'[data-testid="we-owe-cancel-{ow_items[0]["weOweId"]}"]')
    assert cancel_form1.select_one('input[name="quantity"]')["value"] == "1"
    r2 = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{wid}/release",
        form={"expectedVersion": "2", "quantity": "1"},
    )
    assert r2["statusCode"] == 200 and "Reserved stock released" in r2["body"]
    r3 = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{wid}/fulfill",
        form={"expectedVersion": "3", "quantity": "1", "source": "EXTERNAL_COUNCIL", "reason": "Council pickup"},
    )
    assert r3["statusCode"] == 200 and "We Owe fulfilled" in r3["body"]

    # Reopen
    st, _ = _api("POST", f"/api/v1/show-and-sells/{enc_ev1}/reopen", body={"expectedVersion": 8, "reason": "Recount"})
    assert st == 200
    fin_re = _ui("GET", f"/api/ui/show-and-sells/{enc_ev1}/finalization")
    assert fin_re["statusCode"] == 200
    assert "SUSPENDED" in fin_re["body"]
    assert "Recount" in fin_re["body"]
    soup_f3 = BeautifulSoup(fin_re["body"], "html.parser")
    assert soup_f3.find("script") is None
    fin_cfg3 = json.loads(soup_f3.select_one("kw-finalization-form")["data-config"])
    assert fin_cfg3["isReopen"] is True
    assert "approvedFinalizationVersion" not in fin_cfg3

    # FUNC-2: We Owe mutations are blocked with 409 EVENT_REOPENED while event is REOPENED.
    reopen_ow_resp = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{wid}/reserve",
        form={"expectedVersion": "4", "quantity": "1"},
    )
    assert reopen_ow_resp["statusCode"] == 409 and "reopened" in reopen_ow_resp["body"].lower()

    # Cancel a second We Owe obligation created from a second sale
    st, s3 = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev1}/sales",
        body={
            "expectedVersion": 9,
            "saleAt": sale_time,
            "paymentMethod": "Cash",
            "buyerName": "Taylor Cancel",
            "items": [{"productId": PROD_1, "immediateQty": 0, "weOweQty": 1}],
        },
    )
    assert st == 201, s3
    # Re-finalize ev1 so the reopened We Owe sale produces a We Owe obligation to cancel
    st, _ = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev1}/finalize",
        body={
            "expectedVersion": 10,
            "returnsByProductId": {PROD_1: 7},
            "actualCashCents": 1500,
            "roundingAssignments": {SCOUT_1: 0},
        },
    )
    assert st == 200
    ow_after = _api("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}/we-owe")[1]["obligations"]
    open_ow = [item for item in ow_after if item["status"] == "OPEN"]
    wid2 = quote(open_ow[0]["weOweId"], safe="")
    r4 = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{wid2}/cancel",
        form={"expectedVersion": "1", "quantity": "1", "reason": "Refunded"},
    )
    assert r4["statusCode"] == 200 and "We Owe cancelled" in r4["body"]
    assert "CLOSED" in r4["body"]


def test_opportunities_owner_read_unjoined_and_no_pii_leak() -> None:
    _seed_base(joined_camp2=False)
    ev = _create_event(location="Community Plaza")
    eid = ev["showAndSellId"]
    enc_ev = quote(eid, safe="")
    slot_id = ev["slots"][0]["slotId"]
    enc_slot = quote(slot_id, safe="")

    # READ share -> 403
    read_resp = _ui("GET", f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities", sub=READ_SUB)
    assert read_resp["statusCode"] == 403

    # Unjoined campaign -> friendly empty state
    unjoined = _ui("GET", f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_2}/opportunities", sub=ADMIN_SUB)
    assert unjoined["statusCode"] == 200
    assert "Not joined to a Unit Campaign" in unjoined["body"]

    # Owner views opportunities and joins
    view = _ui("GET", f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities", sub=PARENT_SUB)
    assert view["statusCode"] == 200
    assert "Community Plaza" in view["body"]
    assert "Join" in view["body"]
    join_btn = BeautifulSoup(view["body"], "html.parser").select_one('button[hx-post$="/signup"]')
    assert join_btn is not None
    assert join_btn.get("hx-target-422") == "#kw-opp-error"
    assert join_btn.get("hx-target-error") == "#kw-opp-error"
    # Zero admin/other-scout PII
    assert "Sam Scout" not in view["body"]
    assert "buyerName" not in view["body"]
    assert "cashExpected" not in view["body"]

    joined = _ui(
        "POST",
        f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities/{enc_ev}/slots/{enc_slot}/signup",
        sub=PARENT_SUB,
        form={"idempotencyKey": "idem-opp-1"},
    )
    assert joined["statusCode"] == 200
    assert "Signed up for shift" in joined["body"]
    assert "<kw-ics-button" in joined["body"]
    assert "Leave" in joined["body"]
    leave_btn = BeautifulSoup(joined["body"], "html.parser").select_one('button[hx-post$="/cancel"]')
    assert leave_btn is not None
    assert leave_btn.get("hx-target-422") == "#kw-opp-error"
    assert leave_btn.get("hx-target-error") == "#kw-opp-error"

    left = _ui(
        "POST",
        f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities/{enc_ev}/slots/{enc_slot}/cancel",
        sub=PARENT_SUB,
    )
    assert left["statusCode"] == 200
    assert "Shift signup cancelled" in left["body"]


def test_direct_auth_before_parse_on_mutating_routes() -> None:
    # Unauthenticated request fails before form parsing
    bad_req = HttpRequest(
        method="POST",
        raw_path="/api/ui/show-and-sells/we-owe/WE_OWE%23x/reserve",
        path="/api/ui/show-and-sells/we-owe/WE_OWE#x/reserve",
        path_params={"weOweId": "WE_OWE#x"},
        query_params={},
        headers={"content-type": "application/x-www-form-urlencoded"},
        body_raw="quantity=not-an-int&expectedVersion=not-an-int",
        json_body=None,
        claims={},
        caller_sub=None,
        caller_account_id=None,
        is_admin=False,
        has_mfa=False,
        is_htmx=True,
        request_id="req-auth-first",
    )
    with pytest.raises(AppError) as exc:
        ui_show_and_sell._ui_we_owe_reserve(bad_req)
    assert exc.value.error_code == ErrorCode.UNAUTHORIZED
    assert ui_show_and_sell._approved_final_version({}, [{"finalizationId": "F#1", "versionNumber": 1}]) is None
    assert ui_show_and_sell._eligible_scouts([{"status": "CANCELLED", "profileId": SCOUT_1, "actualMinutes": 60}]) == []


def test_slots_and_opportunities_render_without_optional_address() -> None:
    from src.utils import jinja as jinja_utils

    slots_html = jinja_utils.render_template(
        "show_and_sell/slots.html",
        unit={"unitId": UNIT_PK, "displayName": "Pack 42", "timezone": "America/Denver"},
        campaign={"unitCampaignId": UC_PK, "campaignName": "Fall", "campaignYear": 2026, "isActive": True},
        event={
            "showAndSellId": "EVENT#no-addr",
            "locationName": "Park Booth",
            "status": "ACTIVE",
            "statusClass": "active",
            "splitMethod": "EQUAL",
            "weOweEnabled": False,
            "version": 1,
        },
        timezone="America/Denver",
        slots=[
            {
                "slotId": "SLOT#1",
                "label": "Morning",
                "startAt": "2026-10-01T15:00:00Z",
                "endAt": "2026-10-01T17:00:00Z",
                "capacity": 2,
                "activeCount": 1,
                "isFull": False,
                "dateRange": "Oct 1",
                "errorId": "kw-slot-error-1",
                "signups": [{"profileId": SCOUT_1, "sellerName": "Avery", "actualMinutes": 0, "version": 1}],
            }
        ],
        active_roster=[{"profileId": SCOUT_1, "sellerName": "Avery"}],
        can_edit_slots=False,
        can_cancel_event=False,
        can_manage_signups=True,
        can_edit_work=True,
        can_edit_settings=True,
        can_add_scouts=True,
        new_idempotency_key=lambda: "idem-1",
    )
    assert 'data-address=""' in slots_html

    opp_html = jinja_utils.render_template(
        "show_and_sell/opportunities.html",
        joined=True,
        profile_id=SCOUT_1,
        campaign_id=CAMP_1,
        unit_display_name="Pack 42",
        timezone="America/Denver",
        events=[
            {
                "showAndSellId": "EVENT#no-addr",
                "locationName": "Park Booth",
                "status": "SCHEDULED",
                "statusClass": "scheduled",
                "dateRange": "Oct 1",
                "slots": [
                    {
                        "slotId": "SLOT#1",
                        "label": "Morning",
                        "startAt": "2026-10-01T15:00:00Z",
                        "endAt": "2026-10-01T17:00:00Z",
                        "capacity": 2,
                        "activeCount": 1,
                        "isFull": False,
                        "mySignup": True,
                        "dateRange": "Oct 1",
                    }
                ],
            }
        ],
        new_idempotency_key=lambda: "idem-2",
    )
    assert 'data-address=""' in opp_html


def test_p5_r3_arch2_reopened_remaining_and_perf2_inactive_pm() -> None:
    # PERF-2: inactive custom payment methods excluded from sales desk options.
    options = ui_show_and_sell._custom_payment_options(
        [
            {"displayName": "Cash", "isBuiltIn": True, "isActive": True},
            {"displayName": "Venmo", "isBuiltIn": False, "isActive": True, "qrCodeUrl": "https://x/q.png"},
            {"displayName": "Old PayPal", "isBuiltIn": False, "isActive": False, "qrCodeUrl": None},
        ]
    )
    assert options == [{"displayName": "Venmo", "qrCodeUrl": "https://x/q.png", "isActive": True}]

    # ARCH-2: on REOPENED events, effective remaining = max(0, allocatedQty - activeSoldImmediateQty).
    sales = [
        {"status": "ACTIVE", "lineItems": [{"productId": PROD_1, "immediateQty": 3}]},
        {"status": "VOIDED", "lineItems": [{"productId": PROD_1, "immediateQty": 5}]},
    ]
    allocs = [{"productId": PROD_1, "allocatedQty": 4, "soldQty": 1, "remainingQty": 3, "sellableKernelQty": 10}]
    products = [{"productId": PROD_1, "productName": "Caramel", "priceCents": 2000}]
    desk = ui_show_and_sell._sales_desk_products(products, allocs, is_reopened=True, sales=sales)
    assert desk[0]["remainingQty"] == 1
    rows = ui_show_and_sell._build_alloc_rows(UC_PK, products, allocs, status="REOPENED", sales=sales)
    assert rows[0]["soldQty"] == 3 and rows[0]["remainingQty"] == 1


def test_p6_1a_finalized_alloc_rows_and_report_tab(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    prods = [{"productId": PROD_1, "productName": "Caramel"}]
    allocs = [{"productId": PROD_1, "allocatedQty": 5, "soldQty": 1, "remainingQty": 4, "sellableKernelQty": 9}]
    monkeypatch.setattr(ui_show_and_sell.common, "sellable_by_product", lambda _uc: {PROD_1: 9})

    fin_rows = ui_show_and_sell._build_alloc_rows(
        UC_PK,
        prods,
        allocs,
        status="FINALIZED",
        finalizations=[
            {
                "returnLines": [
                    "not-a-mapping",
                    {"immediateSoldQty": 99},
                    {"productId": PROD_1, "immediateSoldQty": 3},
                ]
            }
        ],
    )
    assert fin_rows[0]["soldQty"] == 3 and fin_rows[0]["remainingQty"] == 2

    no_fin = ui_show_and_sell._build_alloc_rows(UC_PK, prods, allocs, status="FINALIZED", finalizations=[])
    assert no_fin[0]["soldQty"] == 1 and no_fin[0]["remainingQty"] == 4
    other_status = ui_show_and_sell._build_alloc_rows(UC_PK, prods, allocs, status="SCHEDULED")
    assert other_status[0]["soldQty"] == 1
    null_imm = ui_show_and_sell._alloc_sold_by_product(
        "FINALIZED", [], [{"returnLines": [{"productId": PROD_1, "immediateSoldQty": None}]}]
    )
    assert null_imm == {PROD_1: 0}

    ev = _create_event()
    eid = ev["showAndSellId"]
    shell = _ui("GET", f"/api/ui/show-and-sells/{quote(eid, safe='')}/shell", query={"tab": "report"})
    assert shell["statusCode"] == 200
    assert 'id="kw-ss-tab-report"' in shell["body"]
    assert 'data-kw-tab="report"' in shell["body"]
    assert 'aria-labelledby="kw-ss-tab-report"' in shell["body"]
    assert "Event Report" in shell["body"]


def test_show_sells_hub_stub_route() -> None:
    spec = next(r for r in rest_show_and_sell.router.list_routes() if r.pattern == "/api/ui/show-and-sells/hub")
    assert spec.method == "GET"
    assert spec.auth == "cognito"
    assert spec.require_mfa is False and spec.require_admin is False
    assert spec.cache_control == "no-store"
    ui_patterns = [r.pattern for r in rest_show_and_sell.router.list_routes() if r.pattern.startswith("/api/ui/")]
    assert ui_patterns[0] == "/api/ui/show-and-sells/hub"
    assert ui_patterns.index("/api/ui/show-and-sells/hub") < next(
        i for i, p in enumerate(ui_patterns) if "{showAndSellId}" in p
    )

    for query, expected_flag in (
        (None, "false"),
        ({"past": "1"}, "true"),
        ({"past": "0"}, "false"),
        ({"past": "yes"}, "false"),
    ):
        resp = _ui("GET", "/api/ui/show-and-sells/hub", query=query)
        assert resp["statusCode"] == 200
        assert resp["headers"]["Cache-Control"] == "no-store"
        assert resp["headers"]["Content-Type"].startswith("text/html")
        soup = BeautifulSoup(resp["body"], "html.parser")
        h1 = soup.select_one("h1")
        assert h1 is not None and h1.get_text(strip=True) == "Show & Sells"
        root = soup.select_one("#kw-show-sells-hub-stub")
        assert root is not None and root.get("data-include-past") == expected_flag
        assert "multi-kid" in root.get_text(" ", strip=True)
        units_link = soup.select_one("a[href='/units']")
        scouts_link = soup.select_one("a[href='/scouts']")
        assert units_link is not None and units_link.get("data-nav") == "/units"
        assert scouts_link is not None and scouts_link.get("data-nav") == "/scouts"
        assert soup.select("[style]") == []

    no_auth = _ui("GET", "/api/ui/show-and-sells/hub", sub="")
    assert no_auth["statusCode"] in (401, 403)
