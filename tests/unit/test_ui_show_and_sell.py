# cspell:ignore doseq reswap retarget testid tojson
from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import boto3
import pytest
from bs4 import BeautifulSoup

from src.handlers import rest_show_and_sell, ui_show_and_sell
from src.handlers import show_sell_common as common
from src.utils import ui_helpers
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
ENC_UC = quote(UC_PK, safe="")
ENC_CAMP_1 = quote(CAMP_1, safe="")
ENC_CAMP_2 = quote(CAMP_2, safe="")
ENC_S1 = quote(SCOUT_1, safe="")
BARE_U = "u-ui-ss-1"
BARE_UC = "uc-ui-ss-1"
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
    ("GET", "/api/ui/show-and-sells/campaigns/{campaignId}/opportunities"),
    ("POST", "/api/ui/show-and-sells/campaigns/{campaignId}/opportunities/{showAndSellId}/slots/{slotId}/signup"),
    ("POST", "/api/ui/show-and-sells/campaigns/{campaignId}/opportunities/{showAndSellId}/slots/{slotId}/cancel"),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/shell"),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/slots"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/settings"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/cancel"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/bulk"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/delete"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/cancel"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/work"),
    ("GET", "/api/ui/show-and-sells/{showAndSellId}/work"),
    ("POST", "/api/ui/show-and-sells/{showAndSellId}/work"),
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
    query: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    event = {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": query or {},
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
    hx_target: str | None = None,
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
    if hx_target is not None:
        headers["hx-target"] = hx_target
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
                },
                {
                    "paymentMethodId": "pm-old",
                    "displayName": "Old Pay",
                    "normalizedName": "old pay",
                    "isActive": False,
                    "version": 1,
                },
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
    for sc, cid in ((SCOUT_1, CAMP_1), (SCOUT_2, CAMP_2)):
        _table("units").put_item(
            Item={
                "pk": UC_PK,
                "sk": f"MEMBER#{sc}",
                "unitCampaignId": UC_PK,
                "unitId": UNIT_PK,
                "profileId": sc,
                "campaignId": cid,
                "sellerName": "Alex Scout" if sc == SCOUT_1 else "Sam Scout",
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
    slots: list[dict[str, Any]] | None = None,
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
            "productIds": product_ids if product_ids is not None else [PROD_1, PROD_2],
            "slots": slots if slots is not None else [{"label": "Shift A", "startAt": s, "endAt": e, "capacity": 2}],
        },
    )
    assert st == 201, data
    return data["event"]


def _create_single_day_ui(date_str: str, start_time: str, end_time: str, **extra: Any) -> dict[str, Any]:
    form: dict[str, Any] = {
        "locationName": extra.pop("locationName", "Single Day Booth"),
        "date": date_str,
        "startTime": start_time,
        "endTime": end_time,
        "splitMethod": extra.pop("splitMethod", "EQUAL"),
        "idempotencyKey": extra.pop("idempotencyKey", f"idem-{uuid.uuid4()}"),
    }
    form.update(extra)
    resp = _ui("POST", f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}", form=form)
    assert resp["statusCode"] == 200, resp["body"]
    st, body = _api("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}")
    assert st == 200
    ev = next(e for e in body["events"] if e["locationName"] == form["locationName"])
    return ev


def _ev_version(enc_ev: str) -> int:
    st, body = _api("GET", f"/api/v1/show-and-sells/{enc_ev}")
    assert st == 200, body
    return int(body["event"]["version"])


def _assert_table_regions(html_body: str) -> None:
    soup = BeautifulSoup(html_body, "html.parser")
    for wrap in soup.select(".kw-table-wrap"):
        assert wrap.get("tabindex") == "0"
        assert wrap.get("role") == "region"
        assert wrap.get("aria-label")


def test_ui_and_rest_routes_registered_with_expected_security_metadata() -> None:
    ui_routes = [r for r in rest_show_and_sell.router.list_routes() if r.pattern.startswith("/api/ui/")]
    assert [(r.method, r.pattern) for r in ui_routes] == _EXPECTED_UI_ROUTES
    for spec in ui_routes:
        assert spec.auth == "cognito"
        assert spec.require_admin is False
        assert spec.require_mfa is False
        assert spec.cache_control == "no-store"

    v1 = [r for r in rest_show_and_sell.router.list_routes() if r.pattern.startswith("/api/v1/")]
    pairs = [(r.method, r.pattern) for r in v1]
    assert ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/cancel") not in pairs
    assert ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/cancel") not in _EXPECTED_UI_ROUTES
    for method, pattern in (
        ("POST", "/api/v1/show-and-sells/{showAndSellId}/slots/bulk"),
        ("POST", "/api/v1/show-and-sells/{showAndSellId}/slots"),
        ("DELETE", "/api/v1/show-and-sells/{showAndSellId}/slots/{slotId}"),
        ("POST", "/api/v1/show-and-sells/{showAndSellId}/work"),
        ("PUT", "/api/v1/show-and-sells/{showAndSellId}/slots"),
    ):
        assert (method, pattern) in pairs
        spec = next(r for r in v1 if (r.method, r.pattern) == (method, pattern))
        assert spec.auth == "cognito" and spec.require_mfa is False and spec.require_admin is False
        assert spec.cache_control == "no-store"
    bulk_idx = pairs.index(("POST", "/api/v1/show-and-sells/{showAndSellId}/slots/bulk"))
    del_idx = pairs.index(("DELETE", "/api/v1/show-and-sells/{showAndSellId}/slots/{slotId}"))
    assert bulk_idx < del_idx
    assert ("GET", "/api/ui/show-and-sells/{showAndSellId}/work") in _EXPECTED_UI_ROUTES
    assert not hasattr(ui_show_and_sell, "_ui_we_owe_cancel")


def test_new_rest_v1_routes_work_end_to_end() -> None:
    _seed_base()
    ev = _create_event(slots=[], product_ids=[])
    eid = ev["showAndSellId"]
    enc_ev = quote(eid, safe="")

    _, local_start = ui_helpers.split_iso_to_local_date_time(ev["startAt"], "America/Denver")
    _, local_end = ui_helpers.split_iso_to_local_date_time(ev["endAt"], "America/Denver")
    st_bulk, bulk = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev}/slots/bulk",
        body={
            "startTime": local_start,
            "endTime": local_end,
            "durationMinutes": 120,
            "capacity": 2,
            "remainderMode": "SHORT_FINAL",
        },
    )
    assert st_bulk == 200, bulk
    assert bulk["generatedCount"] >= 1
    first_slot = bulk["slots"][0]["slotId"]

    st_up, up = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev}/slots",
        body={"slotId": first_slot, "startTime": local_start, "endTime": local_end, "capacity": 3},
    )
    assert st_up == 200, up
    assert up["slot"]["capacity"] == 3

    st_del, _ = _api("DELETE", f"/api/v1/show-and-sells/{enc_ev}/slots/{quote(first_slot, safe='')}")
    assert st_del == 200

    # Work REST route on an ENDED event with a signed-up Scout.
    ps, pe = _past_window(hours_ago=6, duration=4)
    ev_end = _create_event(location="Ended REST Work", start_at=ps, end_at=pe)
    enc_end = quote(ev_end["showAndSellId"], safe="")
    sid_end = ev_end["slots"][0]["slotId"]
    assert (
        _api(
            "POST",
            f"/api/v1/show-and-sells/{enc_end}/slots/{quote(sid_end, safe='')}/signups",
            body={"profileId": SCOUT_1},
        )[0]
        == 201
    )
    st_w, w = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_end}/work",
        body={
            "expectedVersion": _ev_version(enc_end),
            "entries": [{"profileId": SCOUT_1, "slotId": sid_end, "actualMinutes": 45}],
            "idempotencyKey": "rest-work-1",
        },
    )
    assert st_w == 200 and w["confirmedCount"] == 1


def test_templates_have_no_unsafe_directives_or_inline_styles() -> None:
    files = sorted(TEMPLATES_DIR.glob("*.html"))
    assert len(files) == 12
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\|\s*safe\b|\{%[-+]?\s*autoescape\b", text, re.IGNORECASE), path
        assert 'style="' not in text, path
        assert "Show and Sell" not in text, path
        forbidden_brand = "Kernel" + "worx"
        for marker in ("TO" + "DO", "FIX" + "ME", "X" * 3, forbidden_brand):
            assert marker not in text, path
        for ta in BeautifulSoup(text, "html.parser").find_all("textarea"):
            parent_classes = ta.parent.get("class") or []
            assert "kw-input-box" in parent_classes and "kw-input-box--multiline" in parent_classes, path
    scan_files = (
        sorted((REPO_ROOT / "src" / "templates").rglob("*.html"))
        + sorted((REPO_ROOT / "src" / "handlers").rglob("*.py"))
        + sorted((REPO_ROOT / "frontend" / "src").rglob("*.ts"))
    )
    for path in scan_files:
        text = path.read_text(encoding="utf-8")
        for banned in ("Show and Sell", "Show-and-Sell", "S&S"):
            assert banned not in text, f"{path}: {banned}"
    ui_source = (REPO_ROOT / "src" / "handlers" / "ui_show_and_sell.py").read_text(encoding="utf-8")
    assert "rest_show_and_sell" not in ui_source


def test_p5_r2_ui_sec1_participant_only_and_origin_binding() -> None:
    _seed_base(joined_camp2=False)
    _table("units").put_item(
        Item={
            "pk": UNIT_PK,
            "sk": f"GRANT#ACCOUNT#{PARENT_SUB}",
            "unitId": UNIT_PK,
            "accountId": f"ACCOUNT#{PARENT_SUB}",
            "role": "UNIT_ADMIN",
        }
    )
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
    assert (
        _ui(
            "POST",
            f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities/{quote(ev_other['showAndSellId'], safe='')}/slots/{quote(ev_other['slots'][0]['slotId'], safe='')}/signup",
            sub=PARENT_SUB,
        )["statusCode"]
        == 404
    )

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


def test_opportunities_owner_read_unjoined_and_no_pii_leak() -> None:
    _seed_base(joined_camp2=False)
    ev = _create_event(location="Community Plaza")
    eid = ev["showAndSellId"]
    enc_ev = quote(eid, safe="")
    slot_id = ev["slots"][0]["slotId"]
    enc_slot = quote(slot_id, safe="")

    read_resp = _ui("GET", f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities", sub=READ_SUB)
    assert read_resp["statusCode"] == 403

    unjoined = _ui("GET", f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_2}/opportunities", sub=ADMIN_SUB)
    assert unjoined["statusCode"] == 200
    assert "Not joined to a Unit Campaign" in unjoined["body"]

    view = _ui("GET", f"/api/ui/show-and-sells/campaigns/{ENC_CAMP_1}/opportunities", sub=PARENT_SUB)
    assert view["statusCode"] == 200
    assert "Community Plaza" in view["body"]
    join_btn = BeautifulSoup(view["body"], "html.parser").select_one('button[hx-post$="/signup"]')
    assert join_btn is not None
    assert join_btn.get("hx-target-422") == "#kw-opp-error"
    assert join_btn.get("hx-target-error") == "#kw-opp-error"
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


def test_show_sells_hub_stub_route() -> None:
    spec = next(r for r in rest_show_and_sell.router.list_routes() if r.pattern == "/api/ui/show-and-sells/hub")
    assert spec.method == "GET" and spec.cache_control == "no-store"
    ui_patterns = [r.pattern for r in rest_show_and_sell.router.list_routes() if r.pattern.startswith("/api/ui/")]
    assert ui_patterns[0] == "/api/ui/show-and-sells/hub"
    for query, expected_flag in (
        (None, "false"),
        ({"past": "1"}, "true"),
        ({"past": "0"}, "false"),
        ({"past": "yes"}, "false"),
    ):
        resp = _ui("GET", "/api/ui/show-and-sells/hub", query=query)
        assert resp["statusCode"] == 200
        root = BeautifulSoup(resp["body"], "html.parser").select_one("#kw-show-sells-hub-stub")
        assert root is not None and root.get("data-include-past") == expected_flag
    assert _ui("GET", "/api/ui/show-and-sells/hub", sub="")["statusCode"] in (401, 403)


def test_unit_list_create_single_day_cards_edit_cancel_and_oob() -> None:
    _seed_base()
    resp = _ui("GET", f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}")
    assert resp["statusCode"] == 200
    soup = BeautifulSoup(resp["body"], "html.parser")
    dialog = soup.select_one("#kw-ss-create-dialog")
    assert dialog is not None
    assert dialog.select_one('input[name="date"][type="date"]') is not None
    assert dialog.select_one('input[name="startTime"][type="time"]') is not None
    assert dialog.select_one('input[name="endTime"][type="time"]') is not None
    assert dialog.select_one('select[name="splitMethod"]') is not None
    we_owe_cb = dialog.select_one('input[name="weOweEnabled"][type="checkbox"]')
    assert we_owe_cb is not None and not we_owe_cb.has_attr("checked")
    assert dialog.select_one('input[name="idempotencyKey"]') is not None
    assert "Show &amp; Sells run on a single day. Times are in the unit's timezone (America/Denver)." in resp["body"]
    open_btn = soup.select_one("[data-open-ss-create-dialog]")
    assert open_btn is not None and open_btn.get("data-post-url") == f"/api/ui/show-and-sells/unit-campaigns/{BARE_UC}"

    create_resp = _ui(
        "POST",
        f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
        form=[
            ("locationName", "<script>Booth</script>"),
            ("address", "42 Elm Ave"),
            ("date", "2027-07-04"),
            ("startTime", "10:00"),
            ("endTime", "14:00"),
            ("splitMethod", "TIME_WORKED"),
            ("weOweEnabled", "true"),
            ("idempotencyKey", "idem-ui-create-single-1"),
        ],
    )
    assert create_resp["statusCode"] == 200, create_resp["body"]
    assert "&lt;script&gt;Booth&lt;/script&gt;" in create_resp["body"]
    assert "<script>Booth</script>" not in create_resp["body"]
    create_soup = BeautifulSoup(create_resp["body"], "html.parser")
    oob_tablist = create_soup.select_one("#kw-uc-tablist")
    assert oob_tablist is not None and oob_tablist.get("hx-swap-oob") == "outerHTML"
    assert create_soup.select_one("#kw-uc-tab-we-owe") is not None
    assert "0 slots" in create_soup.get_text()
    assert "We Owe Enabled" in create_soup.get_text()
    assert "Scheduled" in create_soup.get_text()
    assert "10:00 AM" in create_soup.get_text() and "2:00 PM (MDT)" in create_soup.get_text()

    cards = create_soup.select(".kw-ss-event-card")
    assert len(cards) == 1
    ev_bare = cards[0].get("data-testid", "").removeprefix("ss-event-card-")
    open_a = cards[0].select_one('a[data-nav*="/show-sells/"]')
    assert open_a is not None
    expected_open = f"/units/{BARE_U}/campaigns/{BARE_UC}/show-sells/{ev_bare}/allocations"
    assert open_a.get("data-nav") == expected_open and open_a.get("href") == expected_open
    assert "%23" not in expected_open and "EVENT#" not in expected_open
    edit_btn = cards[0].select_one("[data-open-ss-edit-dialog]")
    assert edit_btn is not None
    for attr in (
        "data-post-url",
        "data-location-name",
        "data-date",
        "data-start-time",
        "data-end-time",
        "data-split-method",
        "data-expected-version",
        "data-original-start-at",
        "data-original-end-at",
    ):
        assert edit_btn.get(attr), attr
    assert cards[0].select_one("[data-open-ss-cancel-dialog]") is not None

    # Verify event created with zero slots and zero productIds via API.
    enc_ev = quote(f"EVENT#{ev_bare}", safe="")
    st_ev, ev_body = _api("GET", f"/api/v1/show-and-sells/{enc_ev}")
    assert st_ev == 200
    assert ev_body["event"]["slots"] == [] and ev_body["event"]["productIds"] == []
    assert ev_body["event"]["weOweEnabled"] is True

    # JSON create without weOweEnabled -> no OOB tablist.
    json_create = _ui(
        "POST",
        f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
        json_body={
            "locationName": "Park Kiosk",
            "date": "2027-07-05",
            "startTime": "09:00",
            "endTime": "12:00",
            "splitMethod": "EQUAL",
            "weOweEnabled": False,
        },
    )
    assert json_create["statusCode"] == 200
    assert 'id="kw-uc-tablist"' not in json_create["body"]

    # Edit settings with preserveOriginalWindow=1 preserves exact timestamps; then edit time window explicitly.
    st_before, ev_before = _api("GET", f"/api/v1/show-and-sells/{enc_ev}")
    orig_s, orig_e = ev_before["event"]["startAt"], ev_before["event"]["endAt"]
    edit_resp = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_bare}/settings",
        form={
            "expectedVersion": str(ev_before["event"]["version"]),
            "locationName": "Edited Hall",
            "address": "",
            "date": "2027-07-04",
            "startTime": "10:00",
            "endTime": "14:00",
            "splitMethod": "EQUAL",
            "preserveOriginalWindow": "1",
            "originalStartAt": orig_s,
            "originalEndAt": orig_e,
            "idempotencyKey": "idem-edit-1",
        },
    )
    assert edit_resp["statusCode"] == 200
    assert "Edited Hall" in edit_resp["body"]
    edit_uc = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_bare}/settings",
        form={
            "expectedVersion": str(_ev_version(enc_ev)),
            "locationName": "Edited Hall UC",
            "preserveOriginalWindow": "1",
        },
        hx_target="kw-uc-tab-panel",
    )
    assert edit_uc["statusCode"] == 200 and "0 slots" in edit_uc["body"] and "Edited Hall UC" in edit_uc["body"]
    _, ev_after = _api("GET", f"/api/v1/show-and-sells/{enc_ev}")
    assert ev_after["event"]["startAt"] == orig_s and ev_after["event"]["endAt"] == orig_e

    # Targeted slots tab hx-target -> settings renders slots tab and covers weOweEnabled field present branch.
    edit_slots_target = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_bare}/settings",
        form={
            "expectedVersion": str(ev_after["event"]["version"]),
            "locationName": "Edited Slots Hall",
            "date": "2027-07-04",
            "startTime": "11:00",
            "endTime": "15:00",
            "splitMethod": "TIME_WORKED",
            "weOweEnabled": "true",
            "preserveOriginalWindow": "0",
        },
        hx_target="#kw-ss-tab-panel",
    )
    assert edit_slots_target["statusCode"] == 200, edit_slots_target["body"]
    assert "Edited Slots Hall" in edit_slots_target["body"]

    # Legacy startAt/endAt ISO payload branch (no date key).
    edit_iso = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_bare}/settings",
        form={
            "expectedVersion": str(ev_after["event"]["version"] + 1),
            "locationName": "Edited Slots Hall",
            "startAt": ev_after["event"]["startAt"],
            "endAt": ev_after["event"]["endAt"],
        },
    )
    assert edit_iso["statusCode"] == 200

    # Cancel with non-blank reason -> Reason line on card; then cancel another without reason -> no Reason line.
    ver_now = _ev_version(enc_ev)
    can = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_bare}/cancel",
        form={"expectedVersion": str(ver_now), "reason": "Rain delay"},
        hx_target="#kw-uc-tab-panel",
    )
    assert can["statusCode"] == 200, can["body"]
    assert "Cancelled" in can["body"] and "Reason: Rain delay" in can["body"]
    assert "CANCELLED" in can["body"] or "Cancelled" in can["body"]

    park_ev = next(
        e
        for e in _api("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}")[1]["events"]
        if e["locationName"] == "Park Kiosk"
    )
    park_bare = park_ev["showAndSellId"].removeprefix("EVENT#")
    can2 = _ui(
        "POST",
        f"/api/ui/show-and-sells/{park_bare}/cancel",
        form={"expectedVersion": str(park_ev["version"]), "reason": "   "},
    )
    assert can2["statusCode"] == 200
    soup2 = BeautifulSoup(can2["body"], "html.parser")
    assert "Reason:" not in soup2.get_text()

    # Non-stale settings error (BOGUS split) re-raises.
    bad_set = _ui(
        "POST",
        f"/api/ui/show-and-sells/{park_bare}/settings",
        form={"expectedVersion": "1", "locationName": "X", "splitMethod": "BOGUS"},
    )
    assert bad_set["statusCode"] in (400, 409, 422)

    # Strict timezone validation: invalid IANA timezone and DST gap never fall back to UTC.
    _table("units").update_item(
        Key={"pk": UNIT_PK, "sk": "METADATA"},
        UpdateExpression="SET #tz = :t",
        ExpressionAttributeNames={"#tz": "timezone"},
        ExpressionAttributeValues={":t": ""},
    )
    bad_tz = _ui(
        "POST",
        f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
        form={"locationName": "TZ", "date": "2027-07-04", "startTime": "10:00", "endTime": "12:00"},
    )
    assert bad_tz["statusCode"] in (400, 422)
    _table("units").update_item(
        Key={"pk": UNIT_PK, "sk": "METADATA"},
        UpdateExpression="SET #tz = :t",
        ExpressionAttributeNames={"#tz": "timezone"},
        ExpressionAttributeValues={":t": "America/New_York"},
    )
    dst_gap = _ui(
        "POST",
        f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
        form={"locationName": "DST", "date": "2027-03-14", "startTime": "02:30", "endTime": "04:00"},
    )
    assert dst_gap["statusCode"] in (400, 422)
    assert _ui(
        "POST",
        f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
        form={"date": "2027-02-30", "startTime": "09:00", "endTime": "10:00", "locationName": "BadCal"},
    )["statusCode"] in (400, 422)
    assert _ui(
        "POST",
        f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
        form={"date": "2027-07-04", "locationName": "MissingTime"},
    )["statusCode"] in (400, 422)


def test_unit_list_fold1_preserve_and_stale_from_uc_panel() -> None:
    _seed_base()
    # 2026-11-01 01:30 EDT fold=0 is 05:30Z; fold=1 01:30 EST is 06:30Z.
    st, data = _api(
        "POST",
        f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}",
        body={
            "locationName": "Fold Hall",
            "startAt": "2026-11-01T06:30:00Z",
            "endAt": "2026-11-01T07:30:00Z",
            "productIds": [],
            "slots": [],
        },
    )
    assert st == 201, data
    ev = data["event"]
    bare = ev["showAndSellId"].removeprefix("EVENT#")
    enc_ev = quote(ev["showAndSellId"], safe="")

    lst = BeautifulSoup(_ui("GET", f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}")["body"], "html.parser")
    edit_b = lst.select_one("[data-open-ss-edit-dialog]")
    assert edit_b is not None and edit_b.get("data-original-start-at") == "2026-11-01T06:30:00Z"

    preserved = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare}/settings",
        form={
            "expectedVersion": str(ev["version"]),
            "locationName": "Fold Hall Kept",
            "date": "2026-11-01",
            "startTime": "01:30",
            "endTime": "02:30",
            "preserveOriginalWindow": "1",
            "originalStartAt": "2026-11-01T06:30:00Z",
            "originalEndAt": "2026-11-01T07:30:00Z",
        },
        hx_target="#kw-uc-tab-panel",
    )
    assert preserved["statusCode"] == 200
    _, after = _api("GET", f"/api/v1/show-and-sells/{enc_ev}")
    assert after["event"]["startAt"] == "2026-11-01T06:30:00Z"
    assert after["event"]["endAt"] == "2026-11-01T07:30:00Z"

    # Stale settings from UC list panel -> 409 warning rendered into #kw-ss-tab-panel retarget or UC list body.
    stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare}/settings",
        form={"expectedVersion": "1", "locationName": "Stale", "preserveOriginalWindow": "1"},
        hx_target="#kw-uc-tab-panel",
    )
    assert stale["statusCode"] == 409
    assert stale["headers"]["HX-Retarget"] == "#kw-uc-tab-panel"
    assert "updated elsewhere" in stale["body"] and "hx-swap-oob=" in stale["body"]

    stale_slots = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare}/slots",
        form={"expectedVersion": "1", "startTime": "01:30", "endTime": "02:00", "capacity": "2"},
        hx_target="#kw-uc-tab-panel",
    )
    assert stale_slots["statusCode"] == 409 and "updated elsewhere" in stale_slots["body"]


def test_event_shell_tenancy_scope_tabs_and_not_found() -> None:
    _seed_base()
    ev = _create_event()
    eid = ev["showAndSellId"]
    bare_ev = eid.removeprefix("EVENT#")
    enc_ev = quote(eid, safe="")

    shell = _ui(
        "GET",
        f"/api/ui/show-and-sells/{enc_ev}/shell",
        query={"tab": "sales", "unitId": BARE_U, "unitCampaignId": UC_PK},
    )
    assert shell["statusCode"] == 200
    assert f'data-kw-shell-key="ss|{UNIT_PK}|{UC_PK}|{eid}"' in shell["body"]
    soup = BeautifulSoup(shell["body"], "html.parser")
    expected_tabs = {
        "allocations": "Allocations",
        "slots": "Slots & Signups",
        "work": "Work Confirmation",
        "sales": "Sales Desk",
        "finalization": "Finalization & Reopen",
        "report": "Event Report",
    }
    rendered = {b.get("data-kw-tab"): b.get_text(strip=True) for b in soup.select('[role="tab"][data-kw-tab]')}
    assert rendered == expected_tabs
    assert soup.select_one("#kw-ss-tab-print") is None
    assert soup.select_one("#kw-ss-tab-sales").get("aria-selected") == "true"
    base_path = f"/units/{BARE_U}/campaigns/{BARE_UC}/show-sells/{bare_ev}"
    for key in expected_tabs:
        btn = soup.select_one(f"#kw-ss-tab-{key}")
        assert btn.get("data-nav") == f"{base_path}/{key}"
        assert "?" not in btn.get("data-nav") and "#" not in btn.get("data-nav")
    assert soup.select_one(".kw-page-header__back").get("data-nav") == f"/units/{BARE_U}/campaigns/{BARE_UC}/show-sells"
    print_btn = soup.select_one("[data-open-print-sheets-dialog]")
    assert print_btn is not None and print_btn.get_text(strip=True) == "Printable Sheets"
    assert print_btn.get("data-print-url") == f"/api/ui/show-and-sells/{bare_ev}/print"
    p_dialog = soup.select_one("#kw-print-sheets-dialog")
    assert p_dialog is not None and p_dialog.get("data-print-url") == f"/api/ui/show-and-sells/{bare_ev}/print"
    assert p_dialog.select_one("#kw-print-sheets-body") is not None
    assert p_dialog.select_one('[data-dialog-close="kw-print-sheets-dialog"]') is not None
    subtitle = soup.select_one(".kw-page-header__subtitle")
    assert subtitle is not None and "America/Denver" in subtitle.get_text() and "100 Main St" in subtitle.get_text()

    # Default and invalid tabs fall back to allocations.
    for tab_q in (None, "bogus", "print"):
        q = {"tab": tab_q} if tab_q is not None else {}
        s2 = BeautifulSoup(_ui("GET", f"/api/ui/show-and-sells/{enc_ev}/shell", query=q)["body"], "html.parser")
        assert s2.select_one("#kw-ss-tab-allocations").get("aria-selected") == "true"
        assert s2.select_one("#kw-ss-tab-panel").get("aria-labelledby") == "kw-ss-tab-allocations"

    # Scope mismatch on shell (wrong unitId or unitCampaignId) -> friendly 404 with headers and clean back link.
    for scope_q, expected_back in (
        ({"unitId": "u-other"}, "/units"),
        ({"unitId": BARE_U, "unitCampaignId": "uc-wrong"}, f"/units/{BARE_U}/campaigns/uc-wrong/show-sells"),
        ({"unitId": f"UNIT#{BARE_U}", "unitCampaignId": f"UC#{BARE_UC}"}, None),
    ):
        r = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/shell", query=scope_q)
        if expected_back is None:
            assert r["statusCode"] == 200
            continue
        assert r["statusCode"] == 404
        assert r["headers"]["X-KW-Swap-404"] == "1"
        assert r["headers"]["HX-Retarget"] == "#kw-main-content"
        assert r["headers"]["HX-Reswap"] == "innerHTML"
        assert r["headers"]["Cache-Control"] == "no-store"
        ns = BeautifulSoup(r["body"], "html.parser")
        assert "Show &amp; Sell Not Found" in r["body"]
        back = ns.select_one("a[data-nav]")
        assert back is not None and back.get("href") == expected_back and back.get("data-nav") == expected_back

    # Scope mismatch with valid unitId + unitCampaignId -> back link to that UC show-sells route.
    r2 = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/shell", query={"unitId": "u-other", "unitCampaignId": "uc-other"})
    assert r2["statusCode"] == 404
    assert (
        BeautifulSoup(r2["body"], "html.parser").select_one("a.kw-btn").get("href")
        == "/units/u-other/campaigns/uc-other/show-sells"
    )

    # Unsafe query param values never enter the back href (fall back to /units when mismatched -> 404).
    for bad_scope in ({"unitId": "u/bad", "unitCampaignId": "uc1"}, {"unitId": "u1", "unitCampaignId": "c?1"}):
        rb = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/shell", query=bad_scope)
        assert rb["statusCode"] == 404
        assert BeautifulSoup(rb["body"], "html.parser").select_one("a.kw-btn").get("href") == "/units"
    r_missing = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/shell", query={"unitId": "u-other", "unitCampaignId": ""})
    assert BeautifulSoup(r_missing["body"], "html.parser").select_one("a.kw-btn").get("href") == "/units"

    # Missing event -> friendly 404.
    missing_id = str(uuid.uuid4())
    r_missing_ev = _ui("GET", f"/api/ui/show-and-sells/{missing_id}/shell")
    assert r_missing_ev["statusCode"] == 404 and "Show &amp; Sell Not Found" in r_missing_ev["body"]
    # Non-NOT_FOUND error is not swallowed as 404 (unauthenticated caller).
    r_unauth = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/shell", sub="")
    assert r_unauth["statusCode"] in (401, 403)

    # Every event tab handler and event mutation enforces scope mismatch (404 AppError).
    tab_paths = ("slots", "work", "allocations", "sales", "finalization", "print")
    for tab in tab_paths:
        tr = _ui("GET", f"/api/ui/show-and-sells/{enc_ev}/{tab}", query={"unitId": "u-other"})
        assert tr["statusCode"] == 404, tab
    mut_cases = [
        ("POST", "settings", {"expectedVersion": "1"}),
        ("POST", "cancel", {"expectedVersion": "1"}),
        ("POST", "slots", {"startTime": "09:00", "endTime": "10:00", "capacity": "2", "expectedVersion": "1"}),
        (
            "POST",
            "slots/bulk",
            {"startTime": "09:00", "endTime": "10:00", "durationMinutes": "60", "expectedVersion": "1"},
        ),
        ("POST", f"slots/{quote(ev['slots'][0]['slotId'], safe='')}/delete", {"expectedVersion": "1"}),
        ("POST", f"slots/{quote(ev['slots'][0]['slotId'], safe='')}/signups", {"profileId": SCOUT_1}),
        ("POST", f"slots/{quote(ev['slots'][0]['slotId'], safe='')}/signups/{ENC_S1}/cancel", {}),
        ("POST", f"slots/{quote(ev['slots'][0]['slotId'], safe='')}/signups/{ENC_S1}/work", {"actualMinutes": "5"}),
        ("POST", "work", {"expectedVersion": "1", "entries": []}),
        ("POST", "allocations", {"expectedVersion": "1", "productId": PROD_1, "remainingQty": "1"}),
    ]
    for method, suffix, form in mut_cases:
        mr = _ui(method, f"/api/ui/show-and-sells/{enc_ev}/{suffix}", form=form, query={"unitCampaignId": "UC#wrong"})
        assert mr["statusCode"] == 404, suffix


def test_slots_dialog_bulk_delete_signups_and_stale() -> None:
    _seed_base()
    # 4-hour event window with a 1-hour initial slot so additional non-overlapping slots can be added.
    s_win, e_win = _future_window(hours=24, duration=4)
    s_dt = datetime.fromisoformat(s_win.replace("Z", "+00:00"))
    one_h_end = _iso(s_dt + timedelta(hours=1))
    two_h_start = _iso(s_dt + timedelta(hours=2))
    three_h_end = _iso(s_dt + timedelta(hours=3))
    ev = _create_event(
        start_at=s_win,
        end_at=e_win,
        slots=[{"label": "Shift A", "startAt": s_win, "endAt": one_h_end, "capacity": 2}],
    )
    _table("units").update_item(
        Key={"pk": UC_PK, "sk": "METADATA"},
        UpdateExpression="SET isActive = :f",
        ExpressionAttributeValues={":f": False},
    )
    enc_ev = quote(ev["showAndSellId"], safe="")
    slot_id = ev["slots"][0]["slotId"]
    slot_enc = quote(slot_id, safe="")

    s_html = _ui("GET", f"/api/ui/show-and-sells/{ev['showAndSellId']}/slots")
    assert s_html["statusCode"] == 200
    soup = BeautifulSoup(s_html["body"], "html.parser")
    slot_dialog = soup.select_one("#kw-ss-slot-dialog")
    assert slot_dialog is not None
    assert slot_dialog.select_one('input[name="label"]') is None
    assert slot_dialog.select_one('input[name="startTime"][type="time"]') is not None
    assert slot_dialog.select_one('input[name="endTime"][type="time"]') is not None
    assert slot_dialog.select_one('input[name="capacity"]') is not None
    assert slot_dialog.select_one('input[name="slotId"]') is not None

    gen_dialog = soup.select_one("#kw-generate-slots-dialog")
    assert gen_dialog is not None
    x_root = gen_dialog.select_one('[x-data="kwBulkSlotGenerator"]')
    assert x_root is not None and x_root.get("x-on:kw:init-bulk-slots.window") == "initFromDataset()"
    assert "initFromDataset()" in x_root.get("x-init", "")
    gen_btn = soup.select_one("[data-open-generate-slots-dialog]")
    assert (
        gen_btn is not None
        and gen_btn.get("data-post-url")
        == f"/api/ui/show-and-sells/{ev['showAndSellId'].removeprefix('EVENT#')}/slots/bulk"
    )
    assert gen_btn.get("data-existing-count") == "1" and gen_btn.get("data-existing-windows")
    assert gen_btn.get("data-expected-version") == str(ev["version"])
    assert soup.select_one("[data-open-ss-slot-dialog]") is not None

    # Admin signups allowed on inactive UC; already-signed-up Scout filtered out of select options.
    up1 = _ui(
        "POST", f"/api/ui/show-and-sells/{ev['showAndSellId']}/slots/{slot_enc}/signups", form={"profileId": SCOUT_1}
    )
    assert up1["statusCode"] == 200, up1["body"]
    su_soup = BeautifulSoup(up1["body"], "html.parser")
    select = su_soup.select_one('select[name="profileId"]')
    assert select is not None
    opts = [o.get("value") for o in select.find_all("option")]
    assert SCOUT_1 not in opts and SCOUT_2 in opts
    # Button label Sign Up Scout present when eligible members remain.
    assert "Sign Up Scout" in su_soup.get_text()

    # Second scout signs up too -> select no longer rendered (all active members signed up).
    up2 = _ui(
        "POST", f"/api/ui/show-and-sells/{ev['showAndSellId']}/slots/{slot_enc}/signups", form={"profileId": SCOUT_2}
    )
    assert up2["statusCode"] == 200
    assert BeautifulSoup(up2["body"], "html.parser").select_one('select[name="profileId"]') is None

    _table("units").update_item(
        Key={"pk": UC_PK, "sk": "METADATA"},
        UpdateExpression="SET isActive = :t",
        ExpressionAttributeValues={":t": True},
    )

    # Slot cannot be deleted while active signups exist -> non-stale 409 re-raised.
    del_blocked = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev['showAndSellId']}/slots/{slot_enc}/delete",
        form={"expectedVersion": str(_ev_version(enc_ev)), "idempotencyKey": "del-blocked"},
    )
    assert del_blocked["statusCode"] == 409 and "updated elsewhere" not in del_blocked["body"]

    # Cancel both signups -> can then delete; covers _ui_admin_cancel_signup.
    assert (
        _ui("POST", f"/api/ui/show-and-sells/{ev['showAndSellId']}/slots/{slot_enc}/signups/{ENC_S1}/cancel")[
            "statusCode"
        ]
        == 200
    )
    assert (
        _ui(
            "POST",
            f"/api/ui/show-and-sells/{ev['showAndSellId']}/slots/{slot_enc}/signups/{quote(SCOUT_2, safe='')}/cancel",
        )["statusCode"]
        == 200
    )

    # Upsert single slot via modal form: preserves legacy label when label omitted and renders time-only heading.
    _, s_hhmm = ui_helpers.split_iso_to_local_date_time(s_win, "America/Denver")
    _, e_1h_hhmm = ui_helpers.split_iso_to_local_date_time(one_h_end, "America/Denver")
    up_slot = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev['showAndSellId']}/slots",
        form={
            "slotId": slot_id,
            "startTime": s_hhmm,
            "endTime": e_1h_hhmm,
            "capacity": "3",
            "expectedVersion": str(_ev_version(enc_ev)),
        },
    )
    assert up_slot["statusCode"] == 200, up_slot["body"]
    assert "Shift A" in up_slot["body"]

    # Add a brand-new slot via time-only fields -> label stays None (heading is formatted window).
    _, s2_hhmm = ui_helpers.split_iso_to_local_date_time(two_h_start, "America/Denver")
    _, e2_hhmm = ui_helpers.split_iso_to_local_date_time(three_h_end, "America/Denver")
    add_new = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev['showAndSellId']}/slots",
        form={
            "startTime": s2_hhmm,
            "endTime": e2_hhmm,
            "capacity": "2",
            "expectedVersion": str(_ev_version(enc_ev)),
            "idempotencyKey": "add-slot-ui-1",
        },
    )
    assert add_new["statusCode"] == 200, add_new["body"]
    _, detail_after_add = _api("GET", f"/api/v1/show-and-sells/{enc_ev}")
    added_slot = next(s for s in detail_after_add["event"]["slots"] if s["capacity"] == 2)
    assert added_slot["label"] is None

    # Delete added slot cleanly (0 signups on it).
    del_added = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev['showAndSellId']}/slots/{quote(added_slot['slotId'], safe='')}/delete",
        form={"expectedVersion": str(_ev_version(enc_ev)), "idempotencyKey": "del-added-1"},
    )
    assert del_added["statusCode"] == 200

    # Fresh 4h event with no slots -> clean bulk generate with SHORT_FINAL and default capacity (omitted).
    s_b, e_b = "2027-08-10T15:00:00Z", "2027-08-10T19:00:00Z"
    ev_b = _create_event(location="Bulk Booth 2", start_at=s_b, end_at=e_b, slots=[])
    enc_ev_b = quote(ev_b["showAndSellId"], safe="")
    ls_b = ui_helpers.split_iso_to_local_date_time(ev_b["startAt"], "America/Denver")[1]
    le_b = ui_helpers.split_iso_to_local_date_time(ev_b["endAt"], "America/Denver")[1]
    bulk2 = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots/bulk",
        form={
            "startTime": ls_b,
            "endTime": le_b,
            "durationMinutes": "90",
            "expectedVersion": str(ev_b["version"]),
            "remainderMode": "SHORT_FINAL",
        },
    )
    assert bulk2["statusCode"] == 200, bulk2["body"]
    assert "Slots generated" in bulk2["body"]
    # Default capacity=2 branch when capacity omitted.
    _, bulk2_items = _api("GET", f"/api/v1/show-and-sells/{enc_ev_b}")
    assert all(s["capacity"] == 2 for s in bulk2_items["event"]["slots"])
    slots_now = BeautifulSoup(bulk2["body"], "html.parser").select("[data-testid^='ss-slot-']")
    assert len(slots_now) >= 2
    # Delete route on a generated slot with 0 signups succeeds.
    _, ev_b_now = _api("GET", f"/api/v1/show-and-sells/{enc_ev_b}")
    del_sid = ev_b_now["event"]["slots"][0]["slotId"]
    del_ok = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots/{quote(del_sid, safe='')}/delete",
        form={"expectedVersion": str(ev_b_now["event"]["version"]), "idempotencyKey": "del-ok-1"},
    )
    assert del_ok["statusCode"] == 200 and "Slot deleted" in del_ok["body"]
    # Delete nonexistent slot -> 404 (non-stale AppError re-raised).
    del_missing = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots/{quote('SLOT#00000000-0000-0000-0000-000000000000', safe='')}/delete",
        form={"expectedVersion": str(_ev_version(enc_ev_b))},
    )
    assert del_missing["statusCode"] == 404

    # Legacy slots list path on POST .../slots (JSON list and JSON string) + parse error branches.
    _, cur = _api("GET", f"/api/v1/show-and-sells/{enc_ev_b}")
    legacy_rows = [
        {"slotId": s["slotId"], "startAt": s["startAt"], "endAt": s["endAt"], "capacity": 2}
        for s in cur["event"]["slots"]
    ]
    leg_list = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots",
        json_body={"expectedVersion": cur["event"]["version"], "slots": legacy_rows},
    )
    assert leg_list["statusCode"] == 200 and "Slots updated" in leg_list["body"]
    ver_after_leg = _ev_version(enc_ev_b)
    leg_str = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots",
        form={"expectedVersion": str(ver_after_leg), "slots": json.dumps(legacy_rows)},
    )
    assert leg_str["statusCode"] == 200
    # Blank slots string falls into single-slot upsert branch and fails missing startTime/endTime (400/422).
    blank_slots = _ui(
        "POST",
        f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots",
        form={"expectedVersion": str(ver_after_leg), "slots": "   "},
    )
    assert blank_slots["statusCode"] in (400, 422)

    # Stale single-slot upsert, stale delete, stale bulk -> 409 with retarget.
    cur_ver = _ev_version(enc_ev_b)
    for path, form in (
        (
            f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots",
            {"startTime": ls_b, "endTime": le_b, "capacity": "2", "expectedVersion": "1"},
        ),
        (
            f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots/bulk",
            {"startTime": ls_b, "endTime": le_b, "durationMinutes": "60", "expectedVersion": "1"},
        ),
        (
            f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots/{quote(del_sid, safe='')}/delete",
            {"expectedVersion": "1"},
        ),
        (
            f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots",
            {"expectedVersion": "1", "slots": json.dumps(legacy_rows)},
        ),
    ):
        resp = _ui("POST", path, form=form)
        assert resp["statusCode"] == 409, (path, resp["body"])
        assert resp["headers"]["HX-Retarget"] == "#kw-ss-tab-panel"
        assert resp["headers"]["HX-Reswap"] == "innerHTML"
        assert "updated elsewhere" in resp["body"]
        assert BeautifulSoup(resp["body"], "html.parser").select_one(".kw-callout--warning") is not None

    # Non-stale bulk validation errors (below minimum 5 and above maximum 720) re-raise (not stale banner).
    for bad_dur in ("4", "9999"):
        bad_bulk = _ui(
            "POST",
            f"/api/ui/show-and-sells/{ev_b['showAndSellId']}/slots/bulk",
            form={"startTime": ls_b, "endTime": le_b, "durationMinutes": bad_dur, "expectedVersion": str(cur_ver)},
        )
        assert bad_bulk["statusCode"] in (400, 422) and "updated elsewhere" not in bad_bulk["body"], bad_dur


def test_tab_sections_passed_to_get_show_and_sell(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    ev = _create_event(location="Sections Booth")
    bare_ev = ev["showAndSellId"].removeprefix("EVENT#")
    captured: list[frozenset[str] | None] = []
    orig_get = ui_show_and_sell.get_show_and_sell

    def spy_get(req: HttpRequest, **kwargs: Any) -> Any:
        assert kwargs.get("verified_context") is not None
        captured.append(kwargs.get("sections"))
        return orig_get(req, **kwargs)

    monkeypatch.setattr(ui_show_and_sell, "get_show_and_sell", spy_get)
    for tab, expected in (
        ("slots", frozenset({"slots"})),
        ("work", frozenset({"slots"})),
        ("allocations", frozenset({"allocations"})),
        ("sales", frozenset({"sales"})),
        ("print", frozenset({"print"})),
        ("finalization", frozenset({"finalization"})),
    ):
        captured.clear()
        assert _ui("GET", f"/api/ui/show-and-sells/{bare_ev}/{tab}")["statusCode"] == 200
        assert captured == [expected]


def test_unlocked_statuses_on_slots_and_allocations() -> None:
    _seed_base()
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    cases = {
        "SCHEDULED": (_iso(now + timedelta(hours=24)), _iso(now + timedelta(hours=28))),
        "ACTIVE": (_iso(now - timedelta(hours=1)), _iso(now + timedelta(hours=3))),
        "ENDED": (_iso(now - timedelta(hours=8)), _iso(now - timedelta(hours=4))),
        "REOPENED": (_iso(now + timedelta(hours=48)), _iso(now + timedelta(hours=52))),
        "FINALIZED": (_iso(now + timedelta(hours=72)), _iso(now + timedelta(hours=76))),
        "CANCELLED": (_iso(now + timedelta(hours=96)), _iso(now + timedelta(hours=100))),
    }
    for expected_status, (s, e) in cases.items():
        ev = _create_event(location=f"Status {expected_status}", start_at=s, end_at=e)
        eid = ev["showAndSellId"]
        if expected_status != "SCHEDULED":
            _table("unit_campaign_ledger").update_item(
                Key={"pk": UC_PK, "sk": eid},
                UpdateExpression="SET #st = :st",
                ExpressionAttributeNames={"#st": "status"},
                ExpressionAttributeValues={":st": expected_status},
            )
        bare_ev = eid.removeprefix("EVENT#")
        sl = BeautifulSoup(_ui("GET", f"/api/ui/show-and-sells/{bare_ev}/slots")["body"], "html.parser")
        al = BeautifulSoup(_ui("GET", f"/api/ui/show-and-sells/{bare_ev}/allocations")["body"], "html.parser")
        unlocked = expected_status in {"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"}
        assert (sl.select_one("#kw-ss-slot-dialog") is not None) is unlocked, expected_status
        assert (sl.select_one("[data-open-generate-slots-dialog]") is not None) is unlocked, expected_status
        assert (al.select_one('button[type="submit"]') is not None) is unlocked, expected_status
        for inp in al.select('input[name="remainingQty"]'):
            assert inp.has_attr("disabled") is (not unlocked)
        can_cancel_btn = sl.select_one("[data-open-ss-cancel-dialog]")
        assert (can_cancel_btn is not None) is unlocked


def test_allocations_full_catalog_target_remaining_and_warnings() -> None:
    _seed_base()
    ev = _create_single_day_ui("2027-07-10", "09:00", "13:00", locationName="Alloc Booth 1")
    bare_ev = ev["showAndSellId"].removeprefix("EVENT#")
    enc_ev = f"EVENT#{bare_ev}"
    enc_ev_q = quote(enc_ev, safe="")

    g1 = _ui("GET", f"/api/ui/show-and-sells/{bare_ev}/allocations")
    assert g1["statusCode"] == 200
    soup = BeautifulSoup(g1["body"], "html.parser")
    assert len(soup.select('input[name="remainingQty"]')) == 2
    details = soup.select_one("details.kw-disclosure")
    assert details is not None and "Over-assignment help" in details.select_one("summary").get_text()
    assert soup.select_one('input[name="idempotencyKey"]') is not None
    assert soup.select_one('input[name="expectedVersion"]') is not None

    # Set target remainingQty 6 on PROD_1 and 2 on PROD_2 -> persists and renders remainingQty inputs.
    p1 = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/allocations",
        form=[
            ("expectedVersion", "1"),
            ("productId", PROD_1),
            ("remainingQty", "6"),
            ("productId", PROD_2),
            ("remainingQty", "2"),
            ("idempotencyKey", "alloc-ui-1"),
        ],
    )
    assert p1["statusCode"] == 200 and "Allocations updated" in p1["body"]
    remaining_inputs = BeautifulSoup(p1["body"], "html.parser").select('input[name="remainingQty"]')
    assert [i.get("value") for i in remaining_inputs] == ["6", "2"]

    # Legacy allocatedQty parallel array branch.
    p_legacy = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/allocations",
        form=[("expectedVersion", str(_ev_version(enc_ev_q))), ("productId", PROD_1), ("allocatedQty", "6")],
    )
    assert p_legacy["statusCode"] == 200

    # JSON allocations list branch (with remainingQty entries).
    p_json = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/allocations",
        json_body={"expectedVersion": _ev_version(enc_ev_q), "allocations": [{"productId": PROD_2, "remainingQty": 2}]},
    )
    assert p_json["statusCode"] == 200

    # Validation branches: non-dict list item, blank productId, bad qty.
    for bad_body in (
        {"allocations": [123], "expectedVersion": _ev_version(enc_ev_q)},
        {"productId": "  ", "remainingQty": "2", "expectedVersion": _ev_version(enc_ev_q)},
        {"productId": PROD_1, "remainingQty": "abc", "expectedVersion": _ev_version(enc_ev_q)},
        {"allocations": "{bad", "expectedVersion": _ev_version(enc_ev_q)},
        {"allocations": "{}", "expectedVersion": _ev_version(enc_ev_q)},
    ):
        r_bad = _ui("POST", f"/api/ui/show-and-sells/{bare_ev}/allocations", json_body=bad_body)
        assert r_bad["statusCode"] in (400, 422), (bad_body, r_bad["body"])

    # Non-stale 409 (concurrent over-assignment with overlapping second event) re-raises without stale warning.
    ev1_raw = _api("GET", f"/api/v1/show-and-sells/{enc_ev_q}")[1]["event"]
    ev2_s, ev2_e = ev1_raw["startAt"], ev1_raw["endAt"]
    ev_overlap = _create_event(location="Overlap Booth", start_at=ev2_s, end_at=ev2_e)
    bare_ov = ev_overlap["showAndSellId"].removeprefix("EVENT#")
    assert (
        _api(
            "PUT",
            f"/api/v1/show-and-sells/{quote(ev_overlap['showAndSellId'], safe='')}/allocations",
            body={
                "expectedVersion": _ev_version(quote(ev_overlap["showAndSellId"], safe="")),
                "allocations": [{"productId": PROD_2, "remainingQty": 7}],
            },
        )[0]
        == 200
    )
    # PROD_1 already has 6 remaining on ev1; allocating 8 on overlapping ev2 would make concurrent peak 14 > 10? Concurrent check is per-window overlap on same product -> 6+8=14 > 10.
    over = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ov}/allocations",
        form={
            "expectedVersion": str(_ev_version(quote(ev_overlap["showAndSellId"], safe=""))),
            "productId": PROD_1,
            "remainingQty": "8",
        },
    )
    assert over["statusCode"] == 409 and "updated elsewhere" not in over["body"]

    # Non-overlapping sequential warning on POST via _alloc_toast extra_warnings branch.
    s_late, e_late = _future_window(hours=72, duration=4)
    ev_late = _create_event(location="Later NonOverlap", start_at=s_late, end_at=e_late, slots=[])
    # Sequential warning from set_event_allocations when sum of sequential open allocations > sellable but concurrent peak <= sellable.
    # PROD_2 currently has 2 on ev1 and 7 on ev_overlap; raise to 10 on ev_late -> sequential total 19 > 10 while concurrent peak is 10 <= 10.
    bare_late = ev_late["showAndSellId"].removeprefix("EVENT#")
    seq_resp = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_late}/allocations",
        form={
            "expectedVersion": str(_ev_version(quote(ev_late["showAndSellId"], safe=""))),
            "productId": PROD_2,
            "remainingQty": "10",
        },
    )
    assert seq_resp["statusCode"] == 200, seq_resp["body"]
    seq_soup = BeautifulSoup(seq_resp["body"], "html.parser")
    seq_alerts = seq_soup.select('[data-testid="alloc-warning-SEQUENTIAL_OVER_ASSIGNMENT"]')
    assert len(seq_alerts) == 1
    g_late = _ui("GET", f"/api/ui/show-and-sells/{bare_late}/allocations")
    assert g_late["statusCode"] == 200
    late_soup = BeautifulSoup(g_late["body"], "html.parser")
    assert len(late_soup.select('[data-testid="alloc-warning-SEQUENTIAL_OVER_ASSIGNMENT"]')) == 1
    late_cells = [
        td.get_text(strip=True) for td in late_soup.select_one(f'tr[data-product-id="{PROD_2}"]').select("td")
    ]
    assert late_cells[2] == "19" and late_cells[3] == "9", late_cells

    # Persistent assignmentOverageQty warning re-derived on GET: drop kernelPhysicalQty below remainingQty on PROD_1.
    _table("unit_campaign_ledger").update_item(
        Key={"pk": UC_PK, "sk": f"BAL#{PROD_1}"},
        UpdateExpression="SET kernelPhysicalQty = :k",
        ExpressionAttributeValues={":k": 2},
    )
    g_over = _ui("GET", f"/api/ui/show-and-sells/{bare_ev}/allocations")
    alloc_soup = BeautifulSoup(g_over["body"], "html.parser")
    alert = alloc_soup.select_one('[data-testid="alloc-warning-SEQUENTIAL_OVER_ASSIGNMENT"]')
    assert alert is not None and alert.get("role") == "alert"

    # Stale allocations -> 409 stale banner.
    stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/allocations",
        form={"expectedVersion": "1", "productId": PROD_2, "remainingQty": "3"},
    )
    assert stale["statusCode"] == 409 and stale["headers"]["HX-Retarget"] == "#kw-ss-tab-panel"
    assert "updated elsewhere" in stale["body"]


def test_work_confirmation_tab_batch_and_stale() -> None:
    _seed_base()
    ps, pe = _past_window(hours_ago=8, duration=4)
    ev = _create_event(location="Work Booth", start_at=ps, end_at=pe)
    eid = ev["showAndSellId"]
    bare_ev = eid.removeprefix("EVENT#")
    enc_ev = quote(eid, safe="")
    slot_id = ev["slots"][0]["slotId"]
    assert (
        _api(
            "POST",
            f"/api/v1/show-and-sells/{enc_ev}/slots/{quote(slot_id, safe='')}/signups",
            body={"profileId": SCOUT_1},
        )[0]
        == 201
    )
    assert (
        _api(
            "POST",
            f"/api/v1/show-and-sells/{enc_ev}/slots/{quote(slot_id, safe='')}/signups",
            body={"profileId": SCOUT_2},
        )[0]
        == 201
    )

    w_get = _ui("GET", f"/api/ui/show-and-sells/{bare_ev}/work")
    assert w_get["statusCode"] == 200
    soup = BeautifulSoup(w_get["body"], "html.parser")
    form = soup.select_one("[data-work-minutes-form]")
    assert form is not None and form.get("data-testid") == "ss-work-form"
    mins_inputs = form.select("input[data-work-minutes-input]")
    assert len(mins_inputs) == 2 and all(i.get("max") == "240" for i in mins_inputs)
    assert "240 min max · Confirmed: 0 min" in form.get_text()
    bar = soup.select_one(".kw-work-total-bar [data-work-total-minutes]")
    assert bar is not None and bar.get_text(strip=True) == "Total Confirmed Minutes: 0"
    submit_btns = form.select('button[type="submit"]')
    assert len(submit_btns) == 1 and submit_btns[0].get_text(strip=True) == "Save Work Confirmation"

    # Batch save with parallel arrays (2 entries -> list values) and note/cap checks.
    saved = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/work",
        form=[
            ("expectedVersion", str(_ev_version(enc_ev))),
            ("profileId", SCOUT_1),
            ("slotId", slot_id),
            ("actualMinutes", "45"),
            ("profileId", SCOUT_2),
            ("slotId", slot_id),
            ("actualMinutes", "30"),
            ("idempotencyKey", "work-batch-1"),
        ],
    )
    assert saved["statusCode"] == 200 and "Work confirmation saved" in saved["body"]
    bar2 = BeautifulSoup(saved["body"], "html.parser").select_one("[data-work-total-minutes]")
    assert bar2 is not None and bar2.get_text(strip=True) == "Total Confirmed Minutes: 75"
    assert "45 min" in saved["body"] and "30 min" in saved["body"]

    # Single-row form encoding produces scalar strings (not lists) -> _as_raw_str_list str branch.
    single_saved = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/work",
        form={
            "expectedVersion": str(_ev_version(enc_ev)),
            "profileId": SCOUT_1,
            "slotId": slot_id,
            "actualMinutes": "50",
        },
    )
    assert single_saved["statusCode"] == 200 and "Total Confirmed Minutes: 80" in single_saved["body"]

    # JSON entries list and JSON string entries.
    j_saved = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/work",
        json_body={
            "expectedVersion": _ev_version(enc_ev),
            "entries": [{"profileId": SCOUT_2, "slotId": slot_id, "actualMinutes": 35}],
            "idempotencyKey": "work-json-1",
        },
    )
    assert j_saved["statusCode"] == 200 and "Total Confirmed Minutes: 85" in j_saved["body"]
    j_str = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/work",
        form={
            "expectedVersion": str(_ev_version(enc_ev)),
            "entries": json.dumps([{"profileId": SCOUT_2, "slotId": slot_id, "actualMinutes": 40}]),
        },
    )
    assert j_str["statusCode"] == 200 and "Total Confirmed Minutes: 90" in j_str["body"]

    # Stale batch work -> 409 with retarget/reswap and warning on work.html.
    w_stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/work",
        form={"expectedVersion": "1", "profileId": SCOUT_1, "slotId": slot_id, "actualMinutes": "10"},
    )
    assert w_stale["statusCode"] == 409
    assert w_stale["headers"]["HX-Retarget"] == "#kw-ss-tab-panel"
    assert w_stale["headers"]["HX-Reswap"] == "innerHTML"
    assert "updated elsewhere" in w_stale["body"]
    assert BeautifulSoup(w_stale["body"], "html.parser").select_one(".kw-work-total-bar") is not None

    # Non-stale validation error (minutes above duration) re-raises.
    w_bad = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/work",
        form={
            "expectedVersion": str(_ev_version(enc_ev)),
            "profileId": SCOUT_1,
            "slotId": slot_id,
            "actualMinutes": "999",
        },
    )
    assert w_bad["statusCode"] in (400, 422) and "updated elsewhere" not in w_bad["body"]

    # SCHEDULED event callout (with rows) and empty signup state.
    ev_sched = _create_event(
        location="Scheduled Work", start_at=_future_window(hours=48)[0], end_at=_future_window(hours=48, duration=4)[1]
    )
    bare_sched = ev_sched["showAndSellId"].removeprefix("EVENT#")
    sched_empty = _ui("GET", f"/api/ui/show-and-sells/{bare_sched}/work")
    assert "Work confirmation opens once the Show &amp; Sell starts." in sched_empty["body"]
    assert "No active Scout signups" in sched_empty["body"]
    sched_sid = ev_sched["slots"][0]["slotId"]
    assert (
        _api(
            "POST",
            f"/api/v1/show-and-sells/{bare_sched}/slots/{quote(sched_sid, safe='')}/signups",
            body={"profileId": SCOUT_1},
        )[0]
        == 201
    )
    sched_rows = BeautifulSoup(_ui("GET", f"/api/ui/show-and-sells/{bare_sched}/work")["body"], "html.parser")
    assert sched_rows.select_one("button[type='submit']").has_attr("disabled")
    assert sched_rows.select_one("input[data-work-minutes-input]").has_attr("disabled")

    # CANCELLED status (non-SCHEDULED, work_allowed=False) renders disabled controls without SCHEDULED callout.
    _table("unit_campaign_ledger").update_item(
        Key={"pk": UC_PK, "sk": ev_sched["showAndSellId"]},
        UpdateExpression="SET #st = :c",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":c": "CANCELLED"},
    )
    canc_work = BeautifulSoup(_ui("GET", f"/api/ui/show-and-sells/{bare_sched}/work")["body"], "html.parser")
    assert "Work confirmation opens once the Show" not in canc_work.get_text()
    assert canc_work.select_one("button[type='submit']").has_attr("disabled")


def test_sales_desk_config_caps_revisions_and_print_config() -> None:
    _seed_base()
    ps, pe = _past_window(hours_ago=8, duration=4)
    ev = _create_event(location="POS Booth", start_at=ps, end_at=pe, we_owe=True, split_method="TIME_WORKED")
    eid = ev["showAndSellId"]
    bare_ev = eid.removeprefix("EVENT#")
    enc_ev = quote(eid, safe="")
    assert (
        _api(
            "PUT",
            f"/api/v1/show-and-sells/{enc_ev}/allocations",
            body={
                "expectedVersion": 1,
                "allocations": [{"productId": PROD_1, "remainingQty": 8}, {"productId": PROD_2, "remainingQty": 3}],
            },
        )[0]
        == 200
    )

    sale_time = (datetime.fromisoformat(ps.replace("Z", "+00:00")) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    st1, s1 = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev}/sales",
        body={
            "expectedVersion": _ev_version(enc_ev),
            "saleAt": sale_time,
            "paymentMethod": "Other",
            "otherDetails": "Cash $15 + Venmo $15",
            "buyerName": "Jordan Buyer",
            "items": [{"productId": PROD_1, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert st1 == 201, s1
    st2, s2 = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev}/sales",
        body={
            "expectedVersion": _ev_version(enc_ev),
            "saleAt": sale_time,
            "paymentMethod": "Cash",
            "items": [{"productId": PROD_2, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert st2 == 201, s2
    sid2 = s2["sale"]["saleId"]
    # Update s2 to bump revision to 2 and give it buyer + other payment details; then also test Walk-up on a third sale.
    st_upd, upd = _api(
        "PUT",
        f"/api/v1/show-and-sells/{enc_ev}/sales/{quote(sid2, safe='')}",
        body={
            "expectedVersion": _ev_version(enc_ev),
            "reason": "Correction reason",
            "paymentMethod": "Cash",
            "buyerName": "Blake Buyer",
            "lineItems": [{"productId": PROD_2, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert st_upd == 200, upd
    assert upd["sale"]["revision"] == 2
    st3, s3 = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev}/sales",
        body={
            "expectedVersion": _ev_version(enc_ev),
            "paymentMethod": "Cash",
            "items": [{"productId": PROD_1, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert st3 == 201, s3

    resp = _ui("GET", f"/api/ui/show-and-sells/{bare_ev}/sales")
    assert resp["statusCode"] == 200
    soup = BeautifulSoup(resp["body"], "html.parser")
    assert soup.find("script") is None
    sd_cfg = json.loads(soup.select_one("kw-sales-desk")["data-config"])
    assert sd_cfg["weOweEnabled"] is True and sd_cfg["showAndSellId"] == eid
    p1_cfg = next(p for p in sd_cfg["products"] if p["productId"] == PROD_1)
    p2_cfg = next(p for p in sd_cfg["products"] if p["productId"] == PROD_2)
    assert p1_cfg["remainingAllocation"] == p1_cfg["remainingQty"] and p1_cfg["remainingAllocation"] < 8
    assert p2_cfg["remainingAllocation"] == 2
    assert [m["displayName"] for m in sd_cfg["paymentMethods"]] == ["Venmo Pack"]

    assert "Jordan Buyer" in soup.get_text() and "Blake Buyer" in soup.get_text()
    walk_rows = [r for r in soup.select("tr[data-testid^='ss-sale-row-']") if "Walk-up" in r.get_text()]
    assert len(walk_rows) == 1
    rev_chips = [c.get_text(strip=True) for c in soup.select(".kw-chip") if c.get_text(strip=True).startswith("Rev ")]
    assert "Rev 2" in rev_chips
    s2_row = next(r for r in soup.select("tr[data-testid^='ss-sale-row-']") if "Blake Buyer" in r.get_text())
    edit_btn = s2_row.select_one("button[data-edit-sale]")
    ep = json.loads(edit_btn["data-edit-sale"])
    assert ep["revision"] == 2 and edit_btn.get("data-show-and-sell-id") == eid
    assert s2_row.select_one("button[data-void-sale]") is not None
    sales_print_btn = soup.select_one("[data-testid='sales-open-print-sheets']")
    assert (
        sales_print_btn is not None
        and sales_print_btn.get("data-print-url") == f"/api/ui/show-and-sells/{bare_ev}/print"
    )

    # Print modal config before void: activeSales has all 3 active sales, built-in + custom PMs, unitTimezone, collapsed dateRange.
    pr = _ui("GET", f"/api/ui/show-and-sells/{bare_ev}/print")
    assert pr["statusCode"] == 200
    print_soup = BeautifulSoup(pr["body"], "html.parser")
    assert print_soup.find("script") is None
    print_cfg = json.loads(print_soup.select_one("kw-print-sheets")["data-config"])
    assert print_cfg["locationName"] == "POS Booth" and print_cfg["unitTimezone"] == "America/Denver"
    assert "–" in print_cfg["dateRange"]
    pm_names = [m["displayName"] for m in print_cfg["paymentMethods"]]
    assert {"Cash", "Check", "Other"}.issubset(set(pm_names))
    assert "Venmo Pack" in pm_names and "Old Pay" not in pm_names
    assert len(print_cfg["activeSales"]) == 3
    assert any(s.get("otherDetails") == "Cash $15 + Venmo $15" for s in print_cfg["activeSales"])
    assert any(s["buyerName"] == "Walk-up" for s in print_cfg["activeSales"])
    assert all("itemsSummary" in s and "totalCents" in s for s in print_cfg["activeSales"])
    assert any(p["allocatedQty"] == 8 for p in print_cfg["products"] if p["productName"] == "Butter Tin")

    # Void s3 -> excluded from activeSales on subsequent print fetch; can_void_sales active branch already tested above.
    st_v, _ = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev}/sales/{quote(s3['sale']['saleId'], safe='')}/void",
        body={"expectedVersion": _ev_version(enc_ev), "reason": "Duplicate"},
    )
    assert st_v == 200
    print_cfg2 = json.loads(
        BeautifulSoup(_ui("GET", f"/api/ui/show-and-sells/{bare_ev}/print")["body"], "html.parser").select_one(
            "kw-print-sheets"
        )["data-config"]
    )
    assert len(print_cfg2["activeSales"]) == 2


def test_finalization_config_snapshot_and_history(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    ps, pe = _past_window(hours_ago=8, duration=4)
    ev = _create_event(location="Fin Booth", start_at=ps, end_at=pe, we_owe=True, split_method="TIME_WORKED")
    eid = ev["showAndSellId"]
    bare_ev = eid.removeprefix("EVENT#")
    enc_ev = quote(eid, safe="")
    slot_id = ev["slots"][0]["slotId"]

    assert (
        _api(
            "PUT",
            f"/api/v1/show-and-sells/{enc_ev}/allocations",
            body={"expectedVersion": _ev_version(enc_ev), "allocations": [{"productId": PROD_1, "remainingQty": 5}]},
        )[0]
        == 200
    )
    assert (
        _api(
            "POST",
            f"/api/v1/show-and-sells/{enc_ev}/slots/{quote(slot_id, safe='')}/signups",
            body={"profileId": SCOUT_1},
        )[0]
        == 201
    )
    assert (
        _api(
            "POST",
            f"/api/v1/show-and-sells/{enc_ev}/slots/{quote(slot_id, safe='')}/signups",
            body={"profileId": SCOUT_2},
        )[0]
        == 201
    )
    # Confirm minutes via batch UI so confirmedMinutes and eligibleScouts populate (SCOUT_2 0 min filtered).
    wb = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/work",
        form=[
            ("expectedVersion", str(_ev_version(enc_ev))),
            ("profileId", SCOUT_1),
            ("slotId", slot_id),
            ("actualMinutes", "120"),
            ("profileId", SCOUT_2),
            ("slotId", slot_id),
            ("actualMinutes", "0"),
        ],
    )
    assert wb["statusCode"] == 200
    sale_time = (datetime.fromisoformat(ps.replace("Z", "+00:00")) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    st_s, s1 = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev}/sales",
        body={
            "expectedVersion": _ev_version(enc_ev),
            "saleAt": sale_time,
            "paymentMethod": "Cash",
            "buyerName": "We Owe Buyer",
            "items": [{"productId": PROD_1, "immediateQty": 1, "weOweQty": 1}],
        },
    )
    assert st_s == 201, s1

    fin_pre = _ui("GET", f"/api/ui/show-and-sells/{bare_ev}/finalization")
    assert fin_pre["statusCode"] == 200
    soup_f1 = BeautifulSoup(fin_pre["body"], "html.parser")
    assert soup_f1.find("script") is None
    cfg1 = json.loads(soup_f1.select_one("kw-finalization-form")["data-config"])
    for key in (
        "showAndSellId",
        "status",
        "effectiveStatus",
        "eventStatus",
        "unitTimezone",
        "openWeOweCents",
        "openWeOweCount",
        "unassignedCents",
        "confirmedMinutes",
        "eventVersion",
        "splitMethod",
        "wholePoolCents",
        "calculatedExpectedCashCents",
        "returnProducts",
        "eligibleScouts",
        "roundingDraftByProfileId",
        "isReopen",
    ):
        assert key in cfg1, key
    assert cfg1["effectiveStatus"] == "ENDED" and cfg1["unitTimezone"] == "America/Denver"
    assert cfg1["confirmedMinutes"] == 120 and cfg1["openWeOweCount"] == 1
    assert cfg1["isReopen"] is False
    assert "approvedSnapshot" not in cfg1 and "approvedFinalizationVersion" not in cfg1
    assert [s["profileId"] for s in cfg1["eligibleScouts"]] == [SCOUT_1]
    assert cfg1["returnProducts"][0]["expectedReturnQty"] == cfg1["returnProducts"][0]["actualReturnQty"]
    assert all("expectedReturnQty" in r and "actualReturnQty" in r for r in cfg1["returnProducts"])

    expected_ret = next(r["expectedReturnQty"] for r in cfg1["returnProducts"] if r["productId"] == PROD_1)
    st_f, f1 = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev}/finalize",
        body={
            "expectedVersion": _ev_version(enc_ev),
            "returnLines": [
                {"productId": PROD_1, "actualReturnQty": expected_ret - 1, "varianceReason": "Crushed tin"},
                {"productId": PROD_2, "actualReturnQty": 0},
            ],
            "actualCashCents": cfg1["calculatedExpectedCashCents"],
            "roundingAssignments": {SCOUT_1: 0},
        },
    )
    assert st_f == 200, f1
    fin_app = _ui("GET", f"/api/ui/show-and-sells/{bare_ev}/finalization")
    cfg2 = json.loads(BeautifulSoup(fin_app["body"], "html.parser").select_one("kw-finalization-form")["data-config"])
    assert cfg2["approvedFinalizationVersion"] == 1
    snap = cfg2["approvedSnapshot"]
    for key in (
        "versionNumber",
        "wholePoolCents",
        "splitMethod",
        "approvedAt",
        "cash",
        "returnLines",
        "credits",
        "warnings",
    ):
        assert key in snap, key
    assert "approvedBy" in snap or "approvedByAccountId" in snap
    assert len(snap["cash"]) == 7
    assert "APPROVED" in fin_app["body"]
    assert BeautifulSoup(fin_app["body"], "html.parser").select_one('[data-testid="ss-fin-row-v1"]') is not None

    # Seed a mix of mapping and non-mapping warnings on FINAL# to cover warnings filter both branches.
    fin_rows = _table("unit_campaign_ledger").query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
        ExpressionAttributeValues={":pk": UC_PK, ":prefix": f"FINAL#{eid}#"},
    )["Items"]
    _table("unit_campaign_ledger").update_item(
        Key={"pk": fin_rows[0]["pk"], "sk": fin_rows[0]["sk"]},
        UpdateExpression="SET warnings = :w",
        ExpressionAttributeValues={
            ":w": [{"code": "AUTOMATIC_ALLOCATION_REDUCTION", "message": "Reduced later booth by 1"}, "ignored-str"]
        },
    )
    fin_warn = _ui("GET", f"/api/ui/show-and-sells/{bare_ev}/finalization")
    soup_fw = BeautifulSoup(fin_warn["body"], "html.parser")
    warn_alerts = soup_fw.select('#kw-ss-fin-warnings div[role="alert"]')
    assert [el.get_text(strip=True) for el in warn_alerts] == ["Reduced later booth by 1"]
    assert "ignored-str" not in fin_warn["body"]

    # Reopen -> isReopen True, approvedSnapshot omitted, SUSPENDED + reason in history, restored draft dict.
    st_re, _ = _api(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev}/reopen",
        body={"expectedVersion": _ev_version(enc_ev), "reason": "Recount"},
    )
    assert st_re == 200
    fin_re = _ui("GET", f"/api/ui/show-and-sells/{bare_ev}/finalization")
    assert "SUSPENDED" in fin_re["body"] and "Recount" in fin_re["body"]
    cfg3 = json.loads(BeautifulSoup(fin_re["body"], "html.parser").select_one("kw-finalization-form")["data-config"])
    assert cfg3["isReopen"] is True and cfg3["status"] == "REOPENED" and cfg3["effectiveStatus"] == "REOPENED"
    assert "approvedSnapshot" not in cfg3 and isinstance(cfg3["roundingDraftByProfileId"], dict)
    re_ret = {r["productId"]: r for r in cfg3["returnProducts"]}
    assert re_ret[PROD_1]["varianceReason"] == "Crushed tin"
    assert "varianceReason" not in re_ret[PROD_2]

    # SCHEDULED / ACTIVE gate config exposes effectiveStatus so island renders status gate message.
    ev_s = _create_event(
        location="Fin Gate", start_at=_future_window(hours=30)[0], end_at=_future_window(hours=30, duration=4)[1]
    )
    cfg_g = json.loads(
        BeautifulSoup(
            _ui("GET", f"/api/ui/show-and-sells/{ev_s['showAndSellId'].removeprefix('EVENT#')}/finalization")["body"],
            "html.parser",
        ).select_one("kw-finalization-form")["data-config"]
    )
    assert cfg_g["effectiveStatus"] == "SCHEDULED"
    assert soup_f1.select_one("#kw-ss-fin-warnings") is None


def test_we_owe_ui_filter_sources_note_history_and_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    ps, pe = _past_window(hours_ago=8, duration=4)
    ev = _create_event(location="Store A", start_at=ps, end_at=pe, we_owe=True)
    eid = ev["showAndSellId"]
    enc_ev = quote(eid, safe="")
    assert (
        _api(
            "PUT",
            f"/api/v1/show-and-sells/{enc_ev}/allocations",
            body={"expectedVersion": _ev_version(enc_ev), "allocations": [{"productId": PROD_1, "remainingQty": 5}]},
        )[0]
        == 200
    )

    def _mk_ow(buyer: str, qty: int) -> str:
        st, s = _api(
            "POST",
            f"/api/v1/show-and-sells/{enc_ev}/sales",
            body={
                "expectedVersion": _ev_version(enc_ev),
                "paymentMethod": "Cash",
                "buyerName": buyer,
                "items": [{"productId": PROD_1, "immediateQty": 0, "weOweQty": qty}],
            },
        )
        assert st == 201, s
        return str(s["createdWeOwe"][0]["weOweId"])

    wid1 = _mk_ow("Buyer One", 2)
    wid2 = _mk_ow("Buyer Two", 3)

    base_wo = f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}/we-owe"
    g_all = _ui("GET", base_wo)
    assert g_all["statusCode"] == 200
    assert "Closed ·" not in g_all["body"]
    soup0 = BeautifulSoup(g_all["body"], "html.parser")
    assert "We Owe obligations" in soup0.get_text() or "We Owe Obligations" in soup0.get_text()
    assert "Store A" in soup0.get_text()
    assert "/cancel" not in g_all["body"] and ">Cancel</button>" not in g_all["body"]
    filter_form = soup0.select_one('[data-testid="we-owe-filter-form"]')
    assert (
        filter_form is not None
        and filter_form.get("hx-get") == f"/api/ui/show-and-sells/unit-campaigns/{BARE_UC}/we-owe"
    )
    sel = filter_form.select_one('select[name="status"]')
    assert [(o.get("value"), o.get_text(strip=True)) for o in sel.find_all("option")] == [
        ("ALL", "All"),
        ("OPEN", "Open"),
        ("CLOSED", "Closed"),
    ]

    # Unreserved OW defaults to COUNCIL_DIRECT; quantity = uncoveredQty.
    ff0 = soup0.select_one(f'[data-testid="we-owe-fulfill-{quote(wid1, safe="")}"]')
    assert ff0.select_one('option[value="COUNCIL_DIRECT"]').has_attr("selected")
    assert not ff0.select_one('option[value="RESERVED_KERNEL"]').has_attr("selected")
    assert ff0.select_one('option[value="RESERVED_KERNEL"]').get_text(strip=True) == "Reserved Kernel"
    assert ff0.select_one('option[value="COUNCIL_DIRECT"]').get_text(strip=True) == "Council Direct"
    assert ff0.select_one('input[name="note"]') is not None

    # Reserve 1 on wid1 -> RESERVED_KERNEL becomes default source; Total Value and Original rendered.
    r1 = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{quote(wid1, safe='')}/reserve",
        form={"expectedVersion": "1", "quantity": "1", "idempotencyKey": "wo-r1"},
    )
    assert r1["statusCode"] == 200 and "Stock reserved for We Owe" in r1["body"]
    soup1 = BeautifulSoup(r1["body"], "html.parser")
    ff1 = soup1.select_one(f'[data-testid="we-owe-fulfill-{quote(wid1, safe="")}"]')
    assert ff1.select_one('option[value="RESERVED_KERNEL"]').has_attr("selected")
    assert soup1.select_one('option[value="ALL"]').has_attr("selected")

    # Release 1 on wid1 -> release path covered via UI.
    rel = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{quote(wid1, safe='')}/release",
        form={"expectedVersion": "2", "quantity": "1"},
    )
    assert rel["statusCode"] == 200 and "Reserved stock released" in rel["body"]
    # Reserve again for RESERVED_KERNEL fulfill.
    assert (
        _ui(
            "POST",
            f"/api/ui/show-and-sells/we-owe/{quote(wid1, safe='')}/reserve",
            form={"expectedVersion": "3", "quantity": "1"},
        )["statusCode"]
        == 200
    )

    # Fulfill 1 from RESERVED_KERNEL with note -> fulfillment history rendered with source label + note; still OPEN.
    ful1 = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{quote(wid1, safe='')}/fulfill",
        form={
            "expectedVersion": "4",
            "quantity": "1",
            "source": "RESERVED_KERNEL",
            "note": "Delivered box",
            "filterStatus": "OPEN",
        },
    )
    assert ful1["statusCode"] == 200, ful1["body"]
    ful_soup = BeautifulSoup(ful1["body"], "html.parser")
    assert ful_soup.select_one('option[value="OPEN"]').has_attr("selected")  # filterStatus OPEN preserved
    hist = ful_soup.select_one(f'[data-testid="we-owe-history-{quote(wid1, safe="")}"]')
    assert hist is not None and "Reserved Kernel" in hist.get_text() and "Delivered box" in hist.get_text()
    # Only wid1? wid1 remaining is 1 (2 - 1 fulfilled) -> still OPEN, so wid1 appears in OPEN filter; wid2 also OPEN.
    assert "Buyer One" in ful_soup.get_text()

    # Fulfill remaining 1 of wid1 via COUNCIL_DIRECT -> CLOSED · Fulfilled chip (and FULFILLED status class).
    ful2 = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{quote(wid1, safe='')}/fulfill",
        form={"expectedVersion": "5", "quantity": "1", "source": "COUNCIL_DIRECT"},
    )
    assert ful2["statusCode"] == 200
    # ful2 re-renders with filterStatus from data absent & req.query_params absent -> ALL, wid1 now CLOSED.
    assert "Closed · Fulfilled" in ful2["body"]

    # Seed CLOSED - CANCELLED row directly on ledger for wid2 -> Closed · Cancelled chip and CLOSED filter.
    _table("unit_campaign_ledger").update_item(
        Key={"pk": UC_PK, "sk": wid2},
        UpdateExpression="SET #st = :cl, cancelledQty = :c, remainingQty = :z, closeReason = :cr",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":cl": "CLOSED", ":c": 3, ":z": 0, ":cr": "CANCELLED"},
    )
    seen_queries: list[dict[str, str]] = []
    orig_list_wo = ui_show_and_sell.list_we_owe

    def spy_list_wo(req: HttpRequest, **kwargs: Any) -> Any:
        seen_queries.append(dict(req.query_params))
        return orig_list_wo(req, **kwargs)

    monkeypatch.setattr(ui_show_and_sell, "list_we_owe", spy_list_wo)
    g_closed = _ui("GET", base_wo, query={"status": "CLOSED"})
    assert g_closed["statusCode"] == 200
    assert seen_queries[-1] == {"status": "CLOSED"}
    assert "Closed · Fulfilled" in g_closed["body"] and "Closed · Cancelled" in g_closed["body"]
    assert "Buyer One" in g_closed["body"] and "Buyer Two" in g_closed["body"]
    assert BeautifulSoup(g_closed["body"], "html.parser").select_one('option[value="CLOSED"]').has_attr("selected")

    g_open = _ui("GET", base_wo, query={"status": "OPEN"})
    assert "Buyer One" not in g_open["body"] and "Buyer Two" not in g_open["body"]
    # Invalid status query falls back to ALL without error.
    g_bogus = _ui("GET", base_wo, query={"status": "BOGUS"})
    assert g_bogus["statusCode"] == 200 and BeautifulSoup(g_bogus["body"], "html.parser").select_one(
        'option[value="ALL"]'
    ).has_attr("selected")

    # Fresh OPEN obligation to test stale conflicts on reserve/release/fulfill (WE_OWE_VERSION_STALE).
    wid3 = _mk_ow("Buyer Stale", 2)
    assert (
        _ui(
            "POST",
            f"/api/ui/show-and-sells/we-owe/{quote(wid3, safe='')}/reserve",
            form={"expectedVersion": "1", "quantity": "1"},
        )["statusCode"]
        == 200
    )
    for action, extra in (
        ("reserve", {}),
        ("release", {}),
        ("fulfill", {"source": "RESERVED_KERNEL", "note": "Stale note"}),
    ):
        for with_filter in (True, False):
            form = {"expectedVersion": "1", "quantity": "1", **extra}
            if with_filter:
                form["filterStatus"] = "OPEN"
            q = {} if with_filter else {"status": "OPEN"}
            resp = _ui("POST", f"/api/ui/show-and-sells/we-owe/{quote(wid3, safe='')}/{action}", form=form, query=q)
            assert resp["statusCode"] == 409, (action, resp["body"])
            assert resp["headers"]["HX-Retarget"] == "#kw-uc-tab-panel"
            assert resp["headers"]["HX-Reswap"] == "innerHTML"
            assert "updated elsewhere" in resp["body"]
            assert BeautifulSoup(resp["body"], "html.parser").select_one('option[value="OPEN"]').has_attr("selected")
            for f in BeautifulSoup(resp["body"], "html.parser").select("form"):
                if f.get("hx-post"):
                    assert f.get("hx-target-error") is not None

    # Non-stale 409 (release more than reserved) re-raises.
    non_stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/we-owe/{quote(wid3, safe='')}/release",
        form={"expectedVersion": "2", "quantity": "99"},
    )
    assert non_stale["statusCode"] == 409 and "updated elsewhere" not in non_stale["body"]


def test_stale_conflicts_event_mutation_routes() -> None:
    _seed_base()
    ev = _create_event(location="Stale Booth")
    eid = ev["showAndSellId"]
    bare_ev = eid.removeprefix("EVENT#")
    enc_ev = quote(eid, safe="")
    slot_id = ev["slots"][0]["slotId"]
    enc_slot = quote(slot_id, safe="")
    assert (
        _api("PATCH", f"/api/v1/show-and-sells/{enc_ev}", body={"expectedVersion": 1, "locationName": "Moved Once"})[0]
        == 200
    )

    # Settings, cancel, single-signup work, slot delete -> all stale with _run_event_mutation.
    for path, form in (
        (
            f"/api/ui/show-and-sells/{bare_ev}/settings",
            {"expectedVersion": "1", "locationName": "Stale", "splitMethod": "EQUAL", "preserveOriginalWindow": "0"},
        ),
        (f"/api/ui/show-and-sells/{bare_ev}/cancel", {"expectedVersion": "1", "reason": "Stale cancel"}),
        (f"/api/ui/show-and-sells/{bare_ev}/slots/{enc_slot}/delete", {"expectedVersion": "1"}),
    ):
        r = _ui("POST", path, form=form)
        assert r["statusCode"] == 409, (path, r["body"])
        assert r["headers"]["HX-Retarget"] == "#kw-ss-tab-panel"
        assert "updated elsewhere" in r["body"]

    # Cancel stale from UC target -> _render_after_event_mutation UC branch with status 409 headers.
    c_uc = _ui(
        "POST", f"/api/ui/show-and-sells/{bare_ev}/cancel", form={"expectedVersion": "1"}, hx_target="kw-uc-tab-panel"
    )
    assert c_uc["statusCode"] == 409 and "updated elsewhere" in c_uc["body"]
    assert c_uc["headers"]["HX-Retarget"] == "#kw-uc-tab-panel"

    # Single-signup work stale and non-stale.
    assert (
        _api("POST", f"/api/v1/show-and-sells/{enc_ev}/slots/{enc_slot}/signups", body={"profileId": SCOUT_1})[0] == 201
    )
    work_stale = _ui(
        "POST",
        f"/api/ui/show-and-sells/{bare_ev}/slots/{enc_slot}/signups/{ENC_S1}/work",
        form={"actualMinutes": "10", "expectedVersion": "99"},
    )
    assert work_stale["statusCode"] == 409 and "updated elsewhere" in work_stale["body"]
    work_ok_no_ver = _ui(
        "POST", f"/api/ui/show-and-sells/{bare_ev}/slots/{enc_slot}/signups/{ENC_S1}/work", form={"actualMinutes": "10"}
    )
    # SCHEDULED event disallows work -> non-stale 409 without stale warning (covers _ui_confirm_signup_work without expectedVersion).
    assert work_ok_no_ver["statusCode"] == 409 and "updated elsewhere" not in work_ok_no_ver["body"]

    # Tab sections spy / header fallback check and single work with expectedVersion on ENDED event.
    ps, pe = _past_window(hours_ago=5, duration=4)
    ev_end = _create_event(location="End Work OK", start_at=ps, end_at=pe)
    end_bare = ev_end["showAndSellId"].removeprefix("EVENT#")
    end_slot = ev_end["slots"][0]["slotId"]
    assert (
        _api(
            "POST",
            f"/api/v1/show-and-sells/{quote(ev_end['showAndSellId'], safe='')}/slots/{quote(end_slot, safe='')}/signups",
            body={"profileId": SCOUT_1},
        )[0]
        == 201
    )
    w1 = _ui(
        "POST",
        f"/api/ui/show-and-sells/{end_bare}/slots/{quote(end_slot, safe='')}/signups/{ENC_S1}/work",
        form={"actualMinutes": "30", "expectedVersion": "1"},
    )
    assert w1["statusCode"] == 200 and "Work minutes confirmed" in w1["body"]


def test_direct_auth_before_parse_on_mutating_routes() -> None:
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


def test_pure_helper_branch_sweep() -> None:
    assert ui_show_and_sell._active_ss_tab("bogus") == "allocations"
    assert ui_show_and_sell._active_ss_tab(None) == "allocations"
    assert ui_show_and_sell._active_ss_tab("work") == "work"
    assert ui_show_and_sell._status_class("UNKNOWN") == "default"
    assert ui_show_and_sell._status_class("OPEN") == "open"
    assert ui_show_and_sell._opt_text({"k": "  a  "}, "k") == "a"
    assert ui_show_and_sell._opt_text({"k": "   "}, "k") is None
    assert ui_show_and_sell._opt_text({"k": 12}, "k") is None
    assert ui_show_and_sell._as_raw_str_list([" a ", 2]) == [" a ", "2"]
    assert ui_show_and_sell._as_raw_str_list(" x ") == [" x "]
    assert ui_show_and_sell._as_raw_str_list(9) == []
    assert ui_show_and_sell._at(["a"], 0) == "a" and ui_show_and_sell._at(["a"], 1, "z") == "z"
    assert ui_show_and_sell._as_raw_str_list("") == [""]

    for raw, label, expected in (
        ([{"a": 1}], "x", [{"a": 1}]),
        ('[{"a": 1}]', "x", [{"a": 1}]),
        ("", "x", None),
        ("   ", "x", None),
        (None, "x", None),
        (42, "x", None),
    ):
        assert ui_show_and_sell._extract_dict_list(raw, label) == expected
    with pytest.raises(AppError):
        ui_show_and_sell._extract_dict_list("{bad", "x")
    with pytest.raises(AppError):
        ui_show_and_sell._extract_dict_list("{}", "x")
    with pytest.raises(AppError):
        ui_show_and_sell._extract_dict_list(["bad"], "x")

    p: dict[str, Any] = {}
    ui_show_and_sell._copy_opt_idempotency(p, {"idempotencyKey": " k "})
    assert p["idempotencyKey"] == "k"
    ui_show_and_sell._copy_opt_idempotency(p, {"idempotencyKey": " "})
    assert p["idempotencyKey"] == "k"

    ev_base = {
        "startAt": "2027-07-04T16:00:00Z",
        "endAt": "2027-07-04T20:00:00Z",
        "address": "5 Main St",
        "status": "SCHEDULED",
        "statusClass": "scheduled",
    }
    sub_addr = common.event_header_subtitle(ev_base, "America/Denver")
    sub_no_addr = common.event_header_subtitle({**ev_base, "address": "  "}, "America/Denver")
    assert sub_addr.endswith(" · 5 Main St") and "America/Denver" in sub_addr
    assert sub_no_addr.count(" · ") == 1
    enr = ui_show_and_sell._enrich_event_header({**ev_base}, "America/Denver")
    assert enr["friendlyStatus"] == "Scheduled" and enr["editStartTime"] == "10:00"

    # Pure helper sweeps for work entries, allocations, fulfillment labels, etc.
    assert ui_show_and_sell._json_work_entry({"actualMinutes": 0}) == {
        "profileId": "",
        "slotId": "",
        "actualMinutes": 0,
    }
    jwe = ui_show_and_sell._json_work_entry({"profileId": "P1", "slotId": "S1", "actualMinutes": 5})
    assert jwe == {"profileId": "P1", "slotId": "S1", "actualMinutes": 5}
    assert ui_show_and_sell._parse_work_entries({"profileId": "P1", "slotId": "S1", "actualMinutes": "7"}) == [
        {"profileId": "P1", "slotId": "S1", "actualMinutes": 7}
    ]
    assert (
        ui_show_and_sell._parse_work_entries(
            {"profileId": ["P1", "P2"], "slotId": ["S1"], "actualMinutes": ["7", "8"]}
        )[1]["slotId"]
        == ""
    )
    with pytest.raises(AppError):
        ui_show_and_sell._parse_work_entries({"profileId": "P1"})
    assert ui_show_and_sell._parse_work_entries({"profileId": 123}) == []
    with pytest.raises(AppError):
        ui_show_and_sell._parse_work_entries({"profileId": "P1", "actualMinutes": "bad"})

    assert (
        ui_show_and_sell._parse_alloc_pairs({"allocations": [{"productId": "P1", "remainingQty": 1}]})[0]["productId"]
        == "P1"
    )
    assert ui_show_and_sell._parse_alloc_pairs({"productId": " P1 ", "remainingQty": "3"}) == [
        {"productId": "P1", "remainingQty": 3}
    ]
    assert ui_show_and_sell._parse_alloc_pairs({"productId": "P1", "allocatedQty": "4"}) == [
        {"productId": "P1", "allocatedQty": 4}
    ]
    assert ui_show_and_sell._parse_alloc_pairs({}) == []

    assert ui_show_and_sell._slot_duration_minutes("2027-01-01T12:00:00Z", "2027-01-01T10:00:00Z") == 0
    assert ui_show_and_sell._slot_duration_minutes("2027-01-01T10:00:00Z", "2027-01-01T12:30:00Z") == 150
    slot_m = {"slotId": "SLOT#s", "startAt": "2027-01-01T10:00:00Z", "endAt": "2027-01-01T11:00:00Z"}
    work_rows_list = ui_show_and_sell._work_rows(
        {"slots": [slot_m]},
        [
            {"status": "ACTIVE", "profileId": "P1", "slotId": "SLOT#s", "actualMinutes": 5},
            {"status": "CANCELLED", "profileId": "P2", "slotId": "SLOT#s"},
            {"status": "ACTIVE", "profileId": "P3", "slotId": "SLOT#s", "sellerName": "Scout Three"},
        ],
        "UTC",
    )
    assert (
        len(work_rows_list) == 2 and work_rows_list[0]["sellerName"] == "P1" and work_rows_list[0]["actualMinutes"] == 5
    )
    assert work_rows_list[1]["sellerName"] == "Scout Three" and work_rows_list[1]["actualMinutes"] == 0

    assert (
        ui_show_and_sell._decorate_fulfillment({"source": "KERNEL_STOCK", "quantity": 1}, "UTC")["sourceLabel"]
        == "Reserved Kernel"
    )
    assert (
        ui_show_and_sell._decorate_fulfillment({"source": "OTHER", "quantity": 1, "fulfilledAt": None}, "UTC")[
            "sourceLabel"
        ]
        == "Council Direct"
    )
    d_ow = ui_show_and_sell._decorate_obligation(
        {"weOweId": "WE_OWE#1", "productId": "P1", "status": "CLOSED", "closeCategory": None}, {}, {}, "UTC"
    )
    assert (
        d_ow["statusLabel"] == "Closed · Cancelled" and d_ow["statusClass"] == "closed" and d_ow["productName"] == "P1"
    )
    assert ui_show_and_sell._we_owe_status_label({"status": "OPEN"}) == "Open"
    assert ui_show_and_sell._we_owe_selected_status("CLOSED") == "CLOSED"
    assert ui_show_and_sell._we_owe_selected_status(None) == "ALL"
    assert (
        ui_show_and_sell._we_owe_form_status(
            {},
            HttpRequest(
                method="GET",
                raw_path="/",
                path="/",
                path_params={},
                query_params={"status": "OPEN"},
                headers={},
                body_raw="",
                json_body=None,
                claims={},
                caller_sub=None,
                caller_account_id=None,
                is_admin=False,
                has_mfa=False,
                is_htmx=False,
                request_id="r",
            ),
        )
        == "OPEN"
    )

    # _decorate_sale_row / _sale_edit_payload defaults and buyer fallback.
    sale_min = {"saleId": "S1", "saleAt": "2027-01-01T10:00:00Z", "status": "ACTIVE", "lineItems": []}
    dec_s = ui_show_and_sell._decorate_sale_row(sale_min, "UTC")
    assert dec_s["buyerDisplayName"] == "Walk-up" and dec_s["editPayload"]["revision"] == 1
    assert ui_show_and_sell._str_or_empty(None) == "" and ui_show_and_sell._str_or_empty("x") == "x"

    # Sales desk product fallback fields and remainingAllocation cap on REOPENED and non-REOPENED.
    desk = ui_show_and_sell._sales_desk_products(
        [{"productId": "P1"}, {"productId": "P2", "productName": "P2 Name"}],
        [{"productId": "P1", "remainingQty": 3}],
        is_reopened=False,
    )
    assert desk[0]["remainingAllocation"] == 3 and desk[0]["productName"] == "P1"
    assert desk[1]["remainingQty"] == 0 and desk[1]["remainingAllocation"] == 0

    assert ui_show_and_sell._print_payment_methods(
        [{"displayName": "Cash"}, {"displayName": "Old", "isActive": False}, {"displayName": "V", "isActive": True}]
    ) == [
        {"displayName": "Cash", "qrCodeUrl": None},
        {"displayName": "V", "qrCodeUrl": None},
    ]
    pp = ui_show_and_sell._print_products(
        [{"productId": "P1", "priceCents": 100}, {"productId": "P2", "productName": "N", "priceCents": 200}], []
    )
    assert pp[0]["productName"] == "P1" and pp[0]["allocatedQty"] == 0

    assert ui_show_and_sell._prior_return_lines([]) == {}
    prl = ui_show_and_sell._prior_return_lines(
        [
            {
                "returnLines": [
                    {"productId": "P1", "actualReturnQty": None},
                    {"actualReturnQty": 2},
                    {"productId": "P2", "actualReturnQty": 4, "varianceReason": "Torn bag"},
                ]
            }
        ]
    )
    assert prl == {"P2": {"productId": "P2", "actualReturnQty": 4, "varianceReason": "Torn bag"}}
    rp = ui_show_and_sell._return_products([{"productId": "P1"}], [], [], [])
    assert rp[0]["productName"] == "P1" and rp[0]["actualReturnQty"] == 0 and "varianceReason" not in rp[0]

    assert ui_show_and_sell._eligible_scouts(
        [
            {"status": "CANCELLED", "profileId": "PC", "actualMinutes": 50},
            {"status": "ACTIVE", "profileId": "P1", "actualMinutes": 0},
            {"status": "ACTIVE", "profileId": "P2", "actualMinutes": 10, "sellerName": "B"},
            {"status": "ACTIVE", "profileId": "P3", "actualMinutes": 5},
        ]
    ) == [
        {"profileId": "P2", "displayName": "B", "actualMinutes": 10},
        {"profileId": "P3", "displayName": "P3", "actualMinutes": 5},
    ]
    assert ui_show_and_sell._find_approved_snapshot({}, [{"finalizationId": "F1"}]) is None
    assert (
        ui_show_and_sell._find_approved_snapshot({"approvedFinalizationId": "F9"}, [{"finalizationId": "F1"}]) is None
    )
    assert ui_show_and_sell._find_approved_snapshot(
        {"approvedFinalizationId": "F2"}, [{"finalizationId": "F1"}, {"finalizationId": "F2"}]
    ) == {"finalizationId": "F2"}

    # _build_finalization_config with missing approvedSnapshot and matching snapshot exercised via unit fixture.
    ev_ctx_min = {
        "showAndSellId": "EVENT#e1",
        "storedStatus": "ENDED",
        "effectiveStatus": "ENDED",
        "version": 3,
        "splitMethod": "EQUAL",
        "roundingDraftByProfileId": {},
        "approvedFinalizationId": "FIN#missing",
    }
    detail_min = {
        "unitTimezone": "UTC",
        "openWeOweCents": 0,
        "openWeOweCount": 0,
        "cashExpectedCents": 0,
        "products": [],
        "allocations": [],
        "sales": [],
        "signups": [],
        "splitPreview": {"unassignedCents": 0, "totalWorkedMinutes": 0, "wholePoolCents": 0},
    }
    cfg_m = ui_show_and_sell._build_finalization_config(ev_ctx_min, detail_min, [], [])
    assert "approvedSnapshot" not in cfg_m and cfg_m["isReopen"] is False

    # _decorate_finalization credit displayName fallback to profileId when missing in scout_names.
    df = ui_show_and_sell._decorate_finalization(
        {"status": "APPROVED", "credits": [{"profileId": "P9"}], "warnings": []}, {}, "UTC"
    )
    assert df["credits"][0]["displayName"] == "P9" and df["statusClass"] == "fulfilled"

    # Direct single-upsert payload optional slotId/eventDate branches.
    sp2 = ui_show_and_sell._single_slot_payload(
        {"startTime": "09:00", "endTime": "10:00", "capacity": "2", "expectedVersion": "1", "slotId": "SLOT#s1"}
    )
    assert sp2["slotId"] == "SLOT#s1"
    sp = ui_show_and_sell._single_slot_payload(
        {
            "startTime": "09:00",
            "endTime": "10:00",
            "capacity": "2",
            "expectedVersion": "1",
            "slotId": " ",
            "eventDate": "2027-01-01",
        }
    )
    assert "slotId" not in sp and sp["eventDate"] == "2027-01-01"

    assert ui_show_and_sell._we_owe_selected_status(123) == "ALL"


def test_patched_branches_for_ui_handlers(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.utils.http_router import json_response

    _seed_base()
    ev = _create_event(location="Mono Booth")
    bare_ev = ev["showAndSellId"].removeprefix("EVENT#")
    req = HttpRequest(
        method="POST",
        raw_path=f"/api/ui/show-and-sells/{bare_ev}/allocations",
        path=f"/api/ui/show-and-sells/{bare_ev}/allocations",
        path_params={"showAndSellId": ev["showAndSellId"]},
        query_params={},
        headers={"content-type": "application/json", "hx-target": "#kw-ss-tab-panel"},
        body_raw="",
        json_body={
            "expectedVersion": _ev_version(quote(ev["showAndSellId"], safe="")),
            "allocations": [{"productId": PROD_1, "remainingQty": 1}],
        },
        claims={"sub": ADMIN_SUB},
        caller_sub=ADMIN_SUB,
        caller_account_id=f"ACCOUNT#{ADMIN_SUB}",
        is_admin=False,
        has_mfa=False,
        is_htmx=True,
        request_id="req-mono-alloc",
    )

    def fake_alloc(req_inner: HttpRequest) -> Any:
        return json_response(
            {
                "warnings": [
                    {
                        "code": "SEQ",
                        "message": "Sequential over",
                        "productName": "Butter",
                        "available": 10,
                        "assigned": 12,
                        "overage": 2,
                    }
                ]
            }
        )

    monkeypatch.setattr(ui_show_and_sell, "set_event_allocations", fake_alloc)
    resp = ui_show_and_sell._ui_set_allocations(req)
    assert resp.status_code == 200
    assert "Allocations saved with sequential over-assignment warnings" in resp.body
    assert "Sequential over" in resp.body

    with pytest.raises(AppError) as cat_err:
        ui_show_and_sell._load_catalog("CATALOG#missing-catalog-xyz")
    assert cat_err.value.error_code == ErrorCode.NOT_FOUND

    def _raise_forbidden(_r: HttpRequest) -> Any:
        raise AppError(ErrorCode.FORBIDDEN, "Forbidden")

    monkeypatch.setattr(ui_show_and_sell, "_load_scoped_event_for_admin", _raise_forbidden)
    with pytest.raises(AppError) as sh_err:
        ui_show_and_sell._ui_event_shell(req)
    assert sh_err.value.error_code == ErrorCode.FORBIDDEN

    rem = ui_show_and_sell._effective_alloc_remaining(
        [{"productId": "P1", "allocatedQty": 5}],
        is_reopened=True,
        sales=[{"status": "ACTIVE", "lineItems": [{"productId": "P1", "immediateQty": 2}]}],
    )
    assert rem == {"P1": 3}
