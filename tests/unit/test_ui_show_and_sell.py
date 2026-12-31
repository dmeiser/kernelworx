# cspell:ignore doseq noslots olist orow reop reswap retarget testid tids tojson uiss
from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import boto3
import pytest
from bs4 import BeautifulSoup

from src.handlers import rest_show_and_sell, ui_show_and_sell
from src.handlers import show_sell_common as common
from src.utils import ui_helpers
from src.utils.errors import AppError, ErrorCode
from src.utils.http_router import HttpRequest
from src.utils.jinja import url_id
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
    ("GET", "/api/ui/show-and-sells/hub/{showAndSellId}"),
    ("POST", "/api/ui/show-and-sells/hub/{showAndSellId}/slots/{slotId}/signup"),
    ("POST", "/api/ui/show-and-sells/hub/{showAndSellId}/slots/{slotId}/cancel"),
    ("GET", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}"),
    ("POST", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}"),
    ("GET", "/api/ui/show-and-sells/unit-campaigns/{unitCampaignId}/we-owe"),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/reserve"),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/release"),
    ("POST", "/api/ui/show-and-sells/we-owe/{weOweId}/fulfill"),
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


_DENVER = ZoneInfo("America/Denver")


def _future_window(hours: int = 24, duration: int = 4) -> tuple[str, str]:
    days_ahead = max(1, hours // 24)
    rem = hours % 24
    start_hour = 9 + (4 if rem >= 4 else rem)
    target = (datetime.now(_DENVER) + timedelta(days=days_ahead)).date()
    start_local = datetime(target.year, target.month, target.day, start_hour, 0, tzinfo=_DENVER)
    return _iso(start_local), _iso(start_local + timedelta(hours=duration))


def _past_window(hours_ago: int = 6, duration: int = 4) -> tuple[str, str]:
    days_ago = max(1, (hours_ago + 23) // 24)
    target = (datetime.now(_DENVER) - timedelta(days=days_ago)).date()
    start_local = datetime(target.year, target.month, target.day, 9, 0, tzinfo=_DENVER)
    return _iso(start_local), _iso(start_local + timedelta(hours=duration))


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


SCOUT_3 = "PROFILE#scout-3"
SCOUT_4 = "PROFILE#scout-4"
HUB_NOW = datetime(2026, 3, 1, 14, 0, tzinfo=UTC)


def _hub_set_clock(monkeypatch: pytest.MonkeyPatch, iso: str = "2026-03-01T14:00:00Z") -> None:
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(UTC)
    monkeypatch.setattr(common, "now_utc", lambda: dt)


def _seed_hub_profiles(*, uc_active: bool = True) -> None:
    _seed_base(is_active=uc_active)
    units = _table("units")
    profiles = _table("profiles")
    shares = _table("shares")
    profiles.put_item(
        Item={"ownerAccountId": f"ACCOUNT#{PARENT_SUB}", "profileId": SCOUT_3, "sellerName": "Blake Scout"}
    )
    profiles.put_item(Item={"ownerAccountId": f"ACCOUNT#{ADMIN_SUB}", "profileId": SCOUT_4, "sellerName": "Zed Scout"})
    # WRITE share on SCOUT_2 (Sam) and READ share on SCOUT_4 (Zed) for PARENT_SUB.
    shares.put_item(
        Item={
            "profileId": SCOUT_2,
            "targetAccountId": f"ACCOUNT#{PARENT_SUB}",
            "ownerAccountId": f"ACCOUNT#{ADMIN_SUB}",
            "permissions": ["WRITE"],
        }
    )
    shares.put_item(
        Item={
            "profileId": SCOUT_4,
            "targetAccountId": f"ACCOUNT#{PARENT_SUB}",
            "ownerAccountId": f"ACCOUNT#{ADMIN_SUB}",
            "permissions": ["READ"],
        }
    )
    for pid, cid, name in (
        (SCOUT_3, CAMP_2, "Blake Scout"),
        (SCOUT_4, CAMP_2, "Zed Scout"),
    ):
        units.put_item(
            Item={
                "pk": UC_PK,
                "sk": f"MEMBER#{pid}",
                "unitCampaignId": UC_PK,
                "unitId": UNIT_PK,
                "profileId": pid,
                "campaignId": cid,
                "sellerName": name,
                "status": "ACTIVE",
            }
        )


def _hub_admin_signup(eid: str, slot_id: str, pid: str) -> dict[str, Any]:
    st, body = _api(
        "POST",
        f"/api/v1/show-and-sells/{quote(eid, safe='')}/slots/{quote(slot_id, safe='')}/signups",
        body={"profileId": pid},
    )
    assert st == 201, body
    return body


def _hub_urls(eid: str, slot_id: str | None = None, action: str | None = None) -> str:
    base = f"/api/ui/show-and-sells/hub/{url_id(eid)}"
    if slot_id is not None:
        base += f"/slots/{url_id(slot_id)}"
    if action is not None:
        base += f"/{action}"
    return base


def test_hub_retired_routes_and_templates_gone() -> None:
    for fn_name in (
        "_ui_opportunities",
        "_ui_opp_signup",
        "_ui_opp_cancel",
        "_ui_hub_stub",
        "_render_opportunities",
        "_require_opp_campaign_origin",
        "_decorate_opp_event",
        "_decorate_opp_slot",
    ):
        assert not hasattr(ui_show_and_sell, fn_name)
    assert not (TEMPLATES_DIR / "hub_stub.html").exists()
    assert not (TEMPLATES_DIR / "opportunities.html").exists()
    assert (TEMPLATES_DIR / "hub.html").exists()
    assert (TEMPLATES_DIR / "hub_detail.html").exists()
    assert len(list(TEMPLATES_DIR.glob("*.html"))) == 12
    # Retired opportunity API routes no longer resolve to UI handlers (405/404, never 200).
    assert (
        _ui("GET", "/api/ui/show-and-sells/campaigns/CAMPAIGN%23x/opportunities", sub=PARENT_SUB)["statusCode"] != 200
    )


def _put_hub_event(
    eid: str,
    *,
    uc_pk: str = UC_PK,
    unit_id: str = UNIT_PK,
    location: str = "Main Market",
    start_at: str = "2026-03-01T16:00:00Z",
    end_at: str = "2026-03-01T18:00:00Z",
    status: str = "SCHEDULED",
    slots: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    item = {
        "pk": uc_pk,
        "sk": eid,
        "showAndSellId": eid,
        "unitId": unit_id,
        "unitCampaignId": uc_pk,
        "locationName": location,
        "startAt": start_at,
        "endAt": end_at,
        "status": status,
        "splitMethod": "EQUAL",
        "weOweEnabled": False,
        "productIds": [],
        "slots": slots if slots is not None else [],
        "version": 1,
        "createdAt": start_at,
        "updatedAt": start_at,
    }
    _table("unit_campaign_ledger").put_item(Item=item)
    return item


def _hub_slot(
    sid: str,
    start: str,
    end: str,
    *,
    cap: int = 2,
    count: int = 0,
    label: str | None = None,
) -> dict[str, Any]:
    s: dict[str, Any] = {"slotId": sid, "startAt": start, "endAt": end, "capacity": cap, "activeCount": count}
    if label is not None:
        s["label"] = label
    return s


def _put_hub_signup(uc_pk: str, eid: str, sid: str, pid: str, *, status: str = "ACTIVE") -> None:
    _table("unit_campaign_ledger").put_item(
        Item={
            "pk": uc_pk,
            "sk": f"SIGNUP#{eid}#{sid}#{pid}",
            "showAndSellId": eid,
            "slotId": sid,
            "scoutProfileId": pid,
            "status": status,
            "actualMinutes": 0,
            "version": 1,
        }
    )


def test_hub_aggregation_past_switch_cards_and_sorting(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_hub_profiles()
    _hub_set_clock(monkeypatch, "2026-03-01T14:00:00Z")  # now = 07:00 MST

    # Second Unit & UC where SCOUT_1 is an ACTIVE member: cross-Unit / cross-UC aggregation.
    u2, uc2 = "UNIT#u-hub-2", "UC#uc-hub-2"
    units = _table("units")
    units.put_item(Item={"pk": u2, "sk": "METADATA", "unitId": u2, "displayName": "Troop 9", "timezone": "UTC"})
    units.put_item(
        Item={
            "pk": uc2,
            "sk": "METADATA",
            "unitId": u2,
            "unitCampaignId": uc2,
            "campaignName": "Spring",
            "isActive": True,
        }
    )
    units.put_item(
        Item={
            "pk": uc2,
            "sk": f"MEMBER#{SCOUT_1}",
            "profileId": SCOUT_1,
            "unitCampaignId": uc2,
            "status": "ACTIVE",
            "campaignId": CAMP_1,
        }
    )
    # A UC membership whose UC METADATA is missing -> skipped in hub aggregation (covers info is None branch).
    units.put_item(
        Item={
            "pk": "UC#missing-meta",
            "sk": f"MEMBER#{SCOUT_1}",
            "profileId": SCOUT_1,
            "unitCampaignId": "UC#missing-meta",
            "status": "ACTIVE",
        }
    )

    # ev-alpha: earliest startAt -> sorts first; 2 open slots out of 3 -> "2 slots open"; 3 scout chips sorted by name.
    alpha_slots = [
        _hub_slot("SLOT#al-1", "2026-03-01T16:00:00Z", "2026-03-01T17:00:00Z", cap=2, count=2),  # full
        _hub_slot("SLOT#al-2", "2026-03-01T17:00:00Z", "2026-03-01T18:00:00Z", cap=2, count=0),
        _hub_slot("SLOT#al-3", "2026-03-01T18:00:00Z", "2026-03-01T19:00:00Z", cap=2, count=1),
    ]
    _put_hub_event("EVENT#ev-alpha", location="Alpha Market", slots=alpha_slots)
    _put_hub_signup(UC_PK, "EVENT#ev-alpha", "SLOT#al-1", SCOUT_1)
    _put_hub_signup(
        UC_PK, "EVENT#ev-alpha", "SLOT#al-2", SCOUT_1
    )  # Alex 2 shifts (even though slot activeCount snapshot 2)
    _put_hub_signup(UC_PK, "EVENT#ev-alpha", "SLOT#al-3", SCOUT_3)  # Blake 1 shift
    _put_hub_signup(UC_PK, "EVENT#ev-alpha", "SLOT#al-1", SCOUT_3, status="CANCELLED")  # cancelled ignored
    _put_hub_signup(UC_PK, "EVENT#ev-alpha", "SLOT#al-3", SCOUT_4)  # READ share Zed included
    _put_hub_signup(UC_PK, "EVENT#ev-alpha", "SLOT#al-1", "PROFILE#not-accessible")  # stranger excluded

    # ev-beta: 1 open slot of 2 -> "1 slot open".
    _put_hub_event(
        "EVENT#ev-beta",
        location="Beta Market",
        start_at="2026-03-01T16:00:00Z",
        end_at="2026-03-01T19:00:00Z",
        slots=[
            _hub_slot("SLOT#b-1", "2026-03-01T16:00:00Z", "2026-03-01T17:00:00Z", cap=1, count=1),
            _hub_slot("SLOT#b-2", "2026-03-01T17:00:00Z", "2026-03-01T18:00:00Z", cap=1, count=0),
        ],
    )

    # ev-noslots: 0 slots -> "No slots yet".
    _put_hub_event("EVENT#ev-noslots", location="Gamma Booth", slots=[])

    # ev-full: all slots full -> "Full"; stored ACTIVE -> friendly Active.
    _put_hub_event(
        "EVENT#ev-full",
        location="Full Booth",
        status="ACTIVE",
        start_at="2026-03-01T11:00:00Z",
        end_at="2026-03-01T20:00:00Z",  # eff ACTIVE at now 14:00Z
        slots=[_hub_slot("SLOT#f-1", "2026-03-01T15:00:00Z", "2026-03-01T16:00:00Z", cap=1, count=1)],
    )

    # Past / terminal statuses: ENDED (clock-driven), FINALIZED, REOPENED only in past view; CANCELLED never shown.
    _put_hub_event(
        "EVENT#ev-ended", location="Ended Booth", start_at="2026-03-01T08:00:00Z", end_at="2026-03-01T10:00:00Z"
    )
    _put_hub_event(
        "EVENT#ev-fin",
        location="Final Booth",
        status="FINALIZED",
        start_at="2026-02-28T16:00:00Z",
        end_at="2026-02-28T18:00:00Z",
    )
    _put_hub_event(
        "EVENT#ev-reop",
        location="Reopen Booth",
        status="REOPENED",
        start_at="2026-02-28T19:00:00Z",
        end_at="2026-02-28T20:00:00Z",
    )
    _put_hub_event("EVENT#ev-canc", location="Cancelled Booth", status="CANCELLED")

    # Cross-Unit event in uc2 (location Delta, start 20:00Z -> sorts last).
    _put_hub_event(
        "EVENT#ev-uc2",
        uc_pk=uc2,
        unit_id=u2,
        location="Delta Booth",
        start_at="2026-03-01T20:00:00Z",
        end_at="2026-03-01T21:00:00Z",
    )

    resp = _ui("GET", "/api/ui/show-and-sells/hub", sub=PARENT_SUB)
    assert resp["statusCode"] == 200
    soup = BeautifulSoup(resp["body"], "html.parser")
    root = soup.select_one("#kw-show-sells-hub")
    assert root is not None and root.get("data-testid") == "ss-hub-page" and root.get("data-include-past") == "false"
    assert "Show & Sells" in root.get_text(" ", strip=True)
    switch = soup.select_one("#kw-hub-include-past")
    assert switch is not None and switch.get("role") == "switch"
    assert switch.get("data-testid") == "hub-include-past-switch"
    assert switch.get("data-nav-checked") == "/show-sells/past" and switch.get("data-nav-unchecked") == "/show-sells"
    assert switch.get("checked") is None
    label = soup.select_one('label[for="kw-hub-include-past"]')
    assert label is not None and "Include past Show & Sells" in label.get_text(" ", strip=True)
    assert "kw-hub-grid" in resp["body"] and "kw-hub-header" in resp["body"]

    cards = soup.select(".kw-ss-card")
    testids = [c.get("data-testid") for c in cards]
    # Chronological order by (startAt, locationName, showAndSellId): full (11:00) -> alpha (16:00 Alpha) -> beta (16:00 Beta) -> noslots -> uc2 (20:00).
    assert testids == [
        "hub-event-ev-full",
        "hub-event-ev-alpha",
        "hub-event-ev-beta",
        "hub-event-ev-noslots",
        "hub-event-ev-uc2",
    ]
    by_tid = {c["data-testid"]: c for c in cards}
    avail = {
        tid: c.select_one("[data-testid='hub-event-availability']").get_text(strip=True) for tid, c in by_tid.items()
    }
    assert avail == {
        "hub-event-ev-full": "Full",
        "hub-event-ev-alpha": "2 slots open",
        "hub-event-ev-beta": "1 slot open",
        "hub-event-ev-noslots": "No slots yet",
        "hub-event-ev-uc2": "No slots yet",
    }
    alpha_card = by_tid["hub-event-ev-alpha"]
    chips = alpha_card.select("[data-testid='hub-event-scout-chip']")
    assert [c.get_text(" ", strip=True) for c in chips] == [
        "Alex Scout · 2 shifts",
        "Blake Scout · 1 shift",
        "Zed Scout · 1 shift",
    ]
    assert alpha_card.select_one(".kw-status-chip").get_text(strip=True) == "Scheduled"
    assert all("kw-badge-tag" in (c.get("class") or []) for c in chips)
    assert all("kw-chip" not in (c.get("class") or []) for c in chips)
    header_card = soup.select_one("#kw-show-sells-hub > div.kw-card.kw-page-header-card")
    assert header_card is not None
    content = header_card.select_one(":scope > div.kw-card-content.kw-page-header-content")
    assert content is not None and content.select_one("h1") is not None
    assert content.select_one('label[for="kw-hub-include-past"]') is not None
    full_card = by_tid["hub-event-ev-full"]
    assert full_card.select_one(".kw-status-chip").get_text(strip=True) == "Active"
    assert full_card.select_one(".kw-status-chip").get("class") == ["kw-status-chip", "kw-status-chip--active"]
    uc2_card = by_tid["hub-event-ev-uc2"]
    assert "Troop 9" in uc2_card.get_text(" ", strip=True) and "Spring" in uc2_card.get_text(" ", strip=True)
    # Clean URL on View Shifts link/button: bare id, no EVENT# prefix, no query string.
    open_link = alpha_card.select_one('a[href^="/show-sells/"]')
    assert open_link is not None and open_link["href"] == "/show-sells/ev-alpha"
    assert open_link["data-nav"] == "/show-sells/ev-alpha"
    assert "EVENT#" not in str(cards) and "?tab=" not in resp["body"]

    # Past view includes ENDED/FINALIZED/REOPENED but still excludes CANCELLED; switch checked.
    past_resp = _ui("GET", "/api/ui/show-and-sells/hub", sub=PARENT_SUB, query={"past": "1"})
    assert past_resp["statusCode"] == 200
    past_soup = BeautifulSoup(past_resp["body"], "html.parser")
    assert past_soup.select_one("#kw-show-sells-hub").get("data-include-past") == "true"
    assert past_soup.select_one("#kw-hub-include-past").get("checked") is not None
    past_tids = {c["data-testid"] for c in past_soup.select(".kw-ss-card")}
    assert {
        "hub-event-ev-ended",
        "hub-event-ev-fin",
        "hub-event-ev-reop",
    }.issubset(past_tids)
    assert "hub-event-ev-canc" not in past_tids
    fin_card = past_soup.select_one("[data-testid='hub-event-ev-fin']")
    assert fin_card.select_one(".kw-status-chip").get_text(strip=True) == "Finalized"
    reop_card = past_soup.select_one("[data-testid='hub-event-ev-reop']")
    assert reop_card.select_one(".kw-status-chip").get_text(strip=True) == "Reopened"
    end_card = past_soup.select_one("[data-testid='hub-event-ev-ended']")
    assert end_card.select_one(".kw-status-chip").get_text(strip=True) == "Ended"

    for q in ({"past": "0"}, {"past": "yes"}):
        q_resp = _ui("GET", "/api/ui/show-and-sells/hub", sub=PARENT_SUB, query=q)
        assert 'data-include-past="false"' in q_resp["body"]

    # Quiet muted empty state for caller with no accessible profiles (no callout banner or role=alert).
    empty = _ui("GET", "/api/ui/show-and-sells/hub", sub=OUTSIDER_SUB)
    assert empty["statusCode"] == 200
    empty_soup = BeautifulSoup(empty["body"], "html.parser")
    assert empty_soup.select_one("p.kw-report-empty-note") is not None
    assert not empty_soup.select(".kw-callout--info") and not empty_soup.select("[role='alert']")
    assert empty_soup.select(".kw-ss-card") == []

    # Unauthenticated rejected.
    assert _ui("GET", "/api/ui/show-and-sells/hub", sub="")["statusCode"] in (401, 403)


def _make_active_event_with_four_slots() -> dict[str, Any]:
    # Event 13:00-20:00Z with clock 14:00Z -> eff ACTIVE; slots mix past, open, full.
    return _create_event(
        location="Secret Plaza Booth",
        start_at="2026-03-01T13:00:00Z",
        end_at="2026-03-01T20:00:00Z",
        product_ids=[],
        slots=[
            {
                "slotId": "SLOT#past-slot",
                "label": "Early",
                "startAt": "2026-03-01T13:00:00Z",
                "endAt": "2026-03-01T13:45:00Z",
                "capacity": 2,
            },
            {
                "slotId": "SLOT#full-slot",
                "label": "Morning Shift",
                "startAt": "2026-03-01T16:00:00Z",
                "endAt": "2026-03-01T17:30:00Z",
                "capacity": 3,
            },
            {
                "slotId": "SLOT#multi-slot",
                "startAt": "2026-03-01T17:00:00Z",
                "endAt": "2026-03-01T18:00:00Z",
                "capacity": 2,
            },
            {
                "slotId": "SLOT#one-slot",
                "label": "  ",
                "startAt": "2026-03-01T18:00:00Z",
                "endAt": "2026-03-01T19:00:00Z",
                "capacity": 3,
            },
            {
                "slotId": "SLOT#orphan-src",
                "startAt": "2026-03-01T19:15:00Z",
                "endAt": "2026-03-01T19:45:00Z",
                "capacity": 3,
            },
        ],
    )


def test_hub_detail_slots_ics_permissions_and_orphans(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_hub_profiles()
    _hub_set_clock(monkeypatch)
    ev = _make_active_event_with_four_slots()
    eid = ev["showAndSellId"]
    assert eid.startswith("EVENT#")

    # full-slot: Alex (OWNER), Sam (WRITE share), Zed (READ share) all signed up -> slot Full (3/3).
    for pid in (SCOUT_1, SCOUT_2, SCOUT_4):
        _hub_admin_signup(eid, "SLOT#full-slot", pid)
    _table("unit_campaign_ledger").update_item(
        Key={"pk": UC_PK, "sk": f"SIGNUP#{eid}#SLOT#full-slot#{SCOUT_1}"},
        UpdateExpression="SET actualMinutes = :m",
        ExpressionAttributeValues={":m": 75},
    )
    # one-slot: Alex + Blake signed up on cap 3 -> only Sam (WRITE) left as eligible -> 1-click button; 1 of 3 open.
    _hub_admin_signup(eid, "SLOT#one-slot", SCOUT_1)
    _hub_admin_signup(eid, "SLOT#one-slot", SCOUT_3)
    # past-slot: Sam signed up (activeCount 1) -> ICS shown, Cancel hidden (selfServiceOpen False).
    _hub_admin_signup(eid, "SLOT#past-slot", SCOUT_2)
    # Orphan source: Alex (OWNER) and Zed (READ) signed up on orphan-src, then slot removed from event.
    _hub_admin_signup(eid, "SLOT#orphan-src", SCOUT_1)
    _hub_admin_signup(eid, "SLOT#orphan-src", SCOUT_4)
    ledger_table = _table("unit_campaign_ledger")
    ev_row = dict(ledger_table.get_item(Key={"pk": UC_PK, "sk": eid})["Item"])
    remaining = [dict(s) for s in ev_row["slots"] if s["slotId"] != "SLOT#orphan-src"]
    ledger_table.put_item(Item={**ev_row, "slots": remaining})

    resp = _ui("GET", _hub_urls(eid), sub=PARENT_SUB)
    assert resp["statusCode"] == 200
    soup = BeautifulSoup(resp["body"], "html.parser")
    root = soup.select_one("#kw-hub-event-detail")
    assert root is not None and root.get("data-testid") == "ss-hub-detail-page"
    assert soup.select_one("kw-hub-header, .kw-hub-header") is not None
    assert soup.select_one("div.kw-breadcrumbs") is None
    back = soup.select_one('a[data-nav="/show-sells"]')
    assert back is not None and back["href"] == "/show-sells"
    assert back.get("aria-label") == "Back to Show & Sells"
    assert back.get("role", "link") == "link"
    title_row_el = soup.select_one(".kw-hub-detail__title-row")
    assert title_row_el is not None and back.find_parent("div") is title_row_el
    assert back.find_next_sibling("h1") is not None
    assert back.select_one("svg") is not None
    assert "Secret Plaza Booth" in soup.get_text(" ", strip=True)
    assert "Pack 42 Denver" in soup.get_text(" ", strip=True) and "Fall Sale" in soup.get_text(" ", strip=True)
    assert "100 Main St" in soup.get_text(" ", strip=True)
    status_chip = soup.select_one(".kw-status-chip")
    assert status_chip.get_text(strip=True) == "Active" and "kw-status-chip--active" in status_chip.get("class")
    err_slot = soup.select_one("#kw-hub-error")
    assert err_slot is not None and "kw-error-slot" in err_slot.get("class")

    # Slot headings: unified open-capacity label with (Full) suffix only when 0 open spots.
    slot_ids = {s["slotId"]: url_id(s["slotId"]) for s in ev["slots"] if s["slotId"] != "SLOT#orphan-src"}
    heads = {
        sid: soup.select_one(f'[data-testid="hub-slot-{bare}"] h2').get_text(strip=True)
        for sid, bare in slot_ids.items()
    }
    assert heads["SLOT#full-slot"].endswith("· 0 of 3 open (Full)")
    assert heads["SLOT#multi-slot"].endswith("· 2 of 2 open")
    assert heads["SLOT#one-slot"].endswith("· 1 of 3 open")
    assert heads["SLOT#past-slot"].endswith("· 1 of 2 open")
    title_row = soup.select_one(".kw-page-header__title-row")
    assert title_row is not None and title_row.select_one("h1") is not None
    assert title_row.select_one(".kw-status-chip") is not None

    # Legacy non-blank label rendered; blank/whitespace label omitted.
    full_card = soup.select_one(f'[data-testid="hub-slot-{slot_ids["SLOT#full-slot"]}"]')
    assert "Morning Shift" in full_card.get_text(" ", strip=True)
    one_card = soup.select_one(f'[data-testid="hub-slot-{slot_ids["SLOT#one-slot"]}"]')
    assert one_card.select_one(".kw-caption") is None
    assert one_card.select_one("kw-ics-button").get("data-slot-label") == ""

    # mySignups: Alex (75 min confirmed chip), Sam (0 min no chip), Zed (READ -> ICS yes, Cancel no); sorted by name.
    scout_rows = full_card.select(".kw-hub-scout-row")
    assert len(scout_rows) == 3
    assert [r.select_one(".kw-body1").get_text(strip=True) for r in scout_rows] == [
        "Alex Scout",
        "Sam Scout",
        "Zed Scout",
    ]
    for row, (pid, can_write, exp_min) in zip(
        scout_rows, ((SCOUT_1, True, 75), (SCOUT_2, True, 0), (SCOUT_4, False, 0)), strict=True
    ):
        identity_row = row.select_one("div.kw-row.kw-row--sm.kw-hub-scout-row__identity")
        assert identity_row is not None
        assert identity_row.select_one(".kw-body1") is not None
        actions_row = row.select_one("div.kw-row.kw-row--sm.kw-hub-scout-row__actions")
        assert actions_row is not None
        ics = row.select_one("kw-ics-button")
        assert ics is not None and ics.find_parent("div", class_="kw-row") is actions_row
        attrs = ics.attrs
        assert attrs["data-label"] == "Download .ics"
        assert attrs["data-show-and-sell-id"] == eid
        assert attrs["data-slot-id"] == "SLOT#full-slot"
        assert attrs["data-profile-id"] == pid
        assert attrs["data-summary"].startswith("Secret Plaza Booth - ")
        assert attrs["data-location"] == "Secret Plaza Booth"
        assert attrs["data-address"] == "100 Main St"
        assert attrs["data-start-at"] == "2026-03-01T16:00:00Z" and attrs["data-end-at"] == "2026-03-01T17:30:00Z"
        assert attrs["data-timezone"] == "America/Denver"
        assert attrs["data-unit-name"] == "Pack 42 Denver"
        assert attrs["data-campaign-name"] == "Fall Sale"
        assert attrs["data-slot-label"] == "Morning Shift"
        assert attrs["data-slot-window"] and attrs["data-slot-window"] in attrs["data-summary"]
        confirmed = row.select_one(".kw-status-chip--fulfilled")
        if exp_min > 0:
            assert confirmed is not None and confirmed.get_text(strip=True) == f"Confirmed: {exp_min} min"
        else:
            assert confirmed is None
        cancel_btns = row.select('button[hx-post$="/cancel"]')
        if can_write:
            assert len(cancel_btns) == 1
            cb = cancel_btns[0]
            assert cb["hx-post"] == _hub_urls(eid, "SLOT#full-slot", "cancel")
            assert json.loads(cb["hx-vals"]) == {"profileId": pid}
            assert cb["hx-target"] == "#kw-hub-event-detail" and cb["hx-swap"] == "outerHTML"
            for k in (
                "hx-target-400",
                "hx-target-403",
                "hx-target-404",
                "hx-target-409",
                "hx-target-422",
                "hx-target-error",
            ):
                assert cb[k] == "#kw-hub-error"
            assert cb["hx-disabled-elt"] == "this"
            assert cb.get_text(strip=True) == "Cancel Shift"
            assert "kw-btn--outlined-danger" in (cb.get("class") or [])
            assert "kw-btn--danger" not in (cb.get("class") or [])
            assert cb["aria-label"] == f"Cancel {row.select_one('.kw-body1').get_text(strip=True)}'s shift"
            assert cb.find_parent("div", class_="kw-row") is actions_row
        else:
            assert cancel_btns == []

    # multi-slot: 3 eligible OWNER/WRITE unsigned Scouts (Alex, Blake, Sam; Zed READ excluded) -> select form.
    multi_card = soup.select_one(f'[data-testid="hub-slot-{slot_ids["SLOT#multi-slot"]}"]')
    form = multi_card.select_one(f'form[data-testid="hub-signup-form-{slot_ids["SLOT#multi-slot"]}"]')
    assert form is not None
    assert form["hx-post"] == _hub_urls(eid, "SLOT#multi-slot", "signup")
    assert form["hx-target"] == "#kw-hub-event-detail" and form["hx-swap"] == "outerHTML"
    assert form["hx-disabled-elt"] == "find button[type='submit']"
    for k in ("hx-target-400", "hx-target-403", "hx-target-404", "hx-target-409", "hx-target-422", "hx-target-error"):
        assert form[k] == "#kw-hub-error"
    hidden = form.select_one('input[type="hidden"][name="idempotencyKey"]')
    assert hidden is not None and hidden["value"]
    uuid.UUID(hidden["value"])
    select_el = form.select_one("select.kw-select")
    assert select_el.get("name") == "profileId" and select_el.get("aria-label", "").startswith("Choose Scout for ")
    opts = {o["value"]: o.get_text(strip=True) for o in select_el.select("option")}
    assert opts == {SCOUT_1: "Alex Scout", SCOUT_3: "Blake Scout", SCOUT_2: "Sam Scout"}
    assert form.select_one('button[type="submit"]').get_text(strip=True) == "Sign Up"

    # one-slot: 1 eligible Scout -> single-click button with hx-vals JSON idempotencyKey; label blank -> data-slot-label "".
    one_btns = one_card.select(f'button[data-testid="hub-signup-btn-{slot_ids["SLOT#one-slot"]}"]')
    assert len(one_btns) == 1
    ob = one_btns[0]
    assert ob.get_text(strip=True) == "Sign Up Sam Scout"
    assert ob["hx-post"] == _hub_urls(eid, "SLOT#one-slot", "signup")
    vals = json.loads(ob["hx-vals"])
    assert vals["profileId"] == SCOUT_2
    uuid.UUID(vals["idempotencyKey"])
    assert ob["hx-disabled-elt"] == "this"

    # Past slot selfServiceOpen False -> signed-up Sam gets ICS but NO Cancel; NO signup control despite open spots.
    past_card = soup.select_one(f'[data-testid="hub-slot-{slot_ids["SLOT#past-slot"]}"]')
    assert past_card.select_one("kw-ics-button") is not None
    assert past_card.select_one('button[hx-post$="/cancel"]') is None
    assert past_card.select_one(f'[data-testid="hub-signup-btn-{slot_ids["SLOT#past-slot"]}"]') is None
    assert past_card.select_one(f'[data-testid="hub-signup-form-{slot_ids["SLOT#past-slot"]}"]') is None
    # Full slot also suppresses signup control even when open window (already asserted no eligible scouts anyway -> test slot full with remaining eligible? capacity 3 had 3 signups).

    # Orphan Previous Shift rows: 2 rows (Alex with Cancel since OWNER + open eff ACTIVE; Zed READ without Cancel).
    orphan_rows = soup.select('[data-testid^="hub-orphan-"]')
    assert len(orphan_rows) == 2
    alex_orphan = next(r for r in orphan_rows if "Alex Scout" in r.get_text())
    zed_orphan = next(r for r in orphan_rows if "Zed Scout" in r.get_text())
    assert "Previous Shift" in alex_orphan.get_text()
    assert len(alex_orphan.select('button[hx-post$="/cancel"]')) == 1
    alex_cancel = alex_orphan.select_one('button[hx-post$="/cancel"]')
    assert alex_cancel["hx-post"] == _hub_urls(eid, "SLOT#orphan-src", "cancel")
    assert alex_cancel.get_text(strip=True) == "Cancel Shift"
    assert alex_cancel["aria-label"] == "Cancel Alex Scout's shift"
    assert "kw-btn--outlined-danger" in (alex_cancel.get("class") or [])
    assert zed_orphan.select('button[hx-post$="/cancel"]') == []

    # READ share caller (READ_SUB) on SCOUT_1's event detail: 200, sees accessible Scout signups only (Alex), ICS yes, no Cancel.
    read_view = _ui("GET", _hub_urls(eid), sub=READ_SUB)
    assert read_view["statusCode"] == 200
    read_soup = BeautifulSoup(read_view["body"], "html.parser")
    assert read_soup.select("kw-ics-button")  # READ share gets ICS
    assert "Sam Scout" not in read_soup.get_text(" ", strip=True)
    assert not read_soup.select('button[hx-post$="/cancel"]')  # no write access anywhere


def test_hub_detail_empty_orphans_and_status_gates(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_hub_profiles()
    _hub_set_clock(monkeypatch, "2026-03-01T23:00:00Z")
    ev_sched = _create_event(
        location="Inactive UC Booth",
        start_at="2026-03-02T16:00:00Z",
        end_at="2026-03-02T18:00:00Z",
        product_ids=[],
        slots=[
            {"slotId": "SLOT#in-1", "startAt": "2026-03-02T16:00:00Z", "endAt": "2026-03-02T17:00:00Z", "capacity": 2}
        ],
    )
    ev_full_rem = _create_event(
        location="Full Rem Booth",
        start_at="2026-03-02T16:00:00Z",
        end_at="2026-03-02T18:00:00Z",
        product_ids=[],
        slots=[
            {"slotId": "SLOT#fr-1", "startAt": "2026-03-02T16:00:00Z", "endAt": "2026-03-02T17:00:00Z", "capacity": 1}
        ],
    )
    _hub_admin_signup(
        ev_full_rem["showAndSellId"], "SLOT#fr-1", SCOUT_2
    )  # Sam signed up -> cap 1 full, Alex still eligible
    r_fr = _ui("GET", _hub_urls(ev_full_rem["showAndSellId"]), sub=PARENT_SUB)
    assert r_fr["statusCode"] == 200
    s_fr = BeautifulSoup(r_fr["body"], "html.parser")
    assert s_fr.select_one('[data-testid="hub-slot-fr-1"] h2').get_text(strip=True).endswith("· 0 of 1 open (Full)")
    assert (
        s_fr.select_one('[data-testid^="hub-signup-btn-"]') is None
        and s_fr.select_one('[data-testid^="hub-signup-form-"]') is None
    )

    # UC isActive False -> signup controls suppressed even on future SCHEDULED slots with eligible scouts.
    _table("units").update_item(
        Key={"pk": UC_PK, "sk": "METADATA"},
        UpdateExpression="SET isActive = :f",
        ExpressionAttributeValues={":f": False},
    )
    r_in = _ui("GET", _hub_urls(ev_sched["showAndSellId"]), sub=PARENT_SUB)
    assert r_in["statusCode"] == 200
    s_in = BeautifulSoup(r_in["body"], "html.parser")
    assert s_in.select_one('[data-testid^="hub-signup-btn-"]') is None
    assert s_in.select_one('[data-testid^="hub-signup-form-"]') is None

    _table("units").update_item(
        Key={"pk": UC_PK, "sk": "METADATA"},
        UpdateExpression="SET isActive = :t",
        ExpressionAttributeValues={":t": True},
    )

    # ENDED event with orphan active signup -> orphan row shown WITHOUT Cancel (eff ENDED) and 0-slot empty note.
    ev_ended = _create_event(
        location="Ended Detail Booth",
        start_at="2026-03-01T01:00:00Z",
        end_at="2026-03-01T03:00:00Z",
        product_ids=[],
        slots=[],
    )
    eid_ended = ev_ended["showAndSellId"]
    _put_hub_signup(UC_PK, eid_ended, "SLOT#gone-slot", SCOUT_1)
    r_end = _ui("GET", _hub_urls(eid_ended), sub=PARENT_SUB)
    assert r_end["statusCode"] == 200
    s_end = BeautifulSoup(r_end["body"], "html.parser")
    assert s_end.select_one("p.kw-report-empty-note") is not None
    assert not s_end.select(".kw-callout--info") and not s_end.select("[role='alert']")
    orphan_rows = s_end.select('[data-testid^="hub-orphan-"]')
    assert len(orphan_rows) == 1 and "Previous Shift" in orphan_rows[0].get_text()
    assert orphan_rows[0].select('button[hx-post$="/cancel"]') == []

    # Event without address -> data-address="" and data-slot-label="" (label omitted).
    ev_no_addr = _create_event(
        location="No Address Booth",
        start_at="2026-03-02T16:00:00Z",
        end_at="2026-03-02T18:00:00Z",
        product_ids=[],
        slots=[
            {"slotId": "SLOT#na-1", "startAt": "2026-03-02T16:00:00Z", "endAt": "2026-03-02T17:00:00Z", "capacity": 1}
        ],
    )
    _table("unit_campaign_ledger").update_item(
        Key={"pk": UC_PK, "sk": ev_no_addr["showAndSellId"]},
        UpdateExpression="REMOVE address",
    )
    _hub_admin_signup(ev_no_addr["showAndSellId"], "SLOT#na-1", SCOUT_1)
    r_na = _ui("GET", _hub_urls(ev_no_addr["showAndSellId"]), sub=PARENT_SUB)
    ics_na = BeautifulSoup(r_na["body"], "html.parser").select_one("kw-ics-button")
    assert ics_na.get("data-address") == "" and ics_na.get("data-slot-label") == ""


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
    up2_soup = BeautifulSoup(up2["body"], "html.parser")
    assert up2_soup.select_one('select[name="profileId"]') is None
    slot_card = up2_soup.select_one('[data-testid^="ss-slot-"]')
    slot_tbl = slot_card.select_one("table")
    assert "kw-table--stack-mobile" in (slot_tbl.get("class") or [])
    assert [th.get_text(strip=True) for th in slot_tbl.select("th")] == [
        "Scout",
        "Confirmed Minutes",
        "Calendar",
        "Action",
    ]
    for tr in slot_tbl.select("tbody tr"):
        assert [td.get("data-label") for td in tr.select("td")] == [
            "Scout",
            "Confirmed Minutes",
            "Calendar",
            "Action",
        ]
        assert re.fullmatch(r"\d+ min", tr.select("td")[1].get_text(strip=True))
        ics_btn = tr.select_one("kw-ics-button")
        assert ics_btn["data-label"] == "Download .ics"
        td_action = tr.select("td")[-1]
        assert "kw-td--actions" in (td_action.get("class") or [])
        rm_btn = td_action.select_one("button")
        assert rm_btn.get_text(strip=True) == "Remove"
        assert "kw-btn--outlined-danger" in (rm_btn.get("class") or [])
        assert rm_btn["aria-label"].startswith("Remove ") and " from " in rm_btn["aria-label"]
    assert slot_card.select_one(".kw-slot-card__actions") is not None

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
        al_table = al.select_one("table")
        assert "kw-table--stack-mobile" in (al_table.get("class") or [])
        expected_alloc_labels = [
            "Product",
            "Sellable Kernel",
            "Assigned Open",
            "Overage",
            "Allocated",
            "Sold",
            "Current Remaining",
            "Target Remaining",
        ]
        assert all(
            [td.get("data-label") for td in tr.select("td")] == expected_alloc_labels
            for tr in al_table.select("tbody tr")
        )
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
    assert sales_print_btn is None
    header_print_btns = soup.select("[data-open-print-sheets-dialog]")
    assert len(header_print_btns) == 1 and "Printable Sheets" in header_print_btns[0].get_text(strip=True)
    sales_tbl = soup.select_one("table")
    assert "kw-table--stack-mobile" in (sales_tbl.get("class") or [])
    for tr in sales_tbl.select("tbody tr"):
        assert [td.get("data-label") for td in tr.select("td")] == [
            "Time",
            "Buyer",
            "Status",
            "Payment Method",
            "Items",
            "Total",
            "Action",
        ]
        assert "kw-td--actions" in (tr.select("td")[-1].get("class") or [])
        chip_txt = tr.select_one(".kw-status-chip").get_text(strip=True)
        assert chip_txt in ("Active", "Voided")
    active_row = next(r for r in soup.select("tr[data-testid^='ss-sale-row-']") if "Jordan Buyer" in r.get_text())
    items_text = " ".join(d.get_text(strip=True) for d in active_row.select('td[data-label="Items"] div'))
    assert re.search(r"\dx ", items_text) and "immediate" not in items_text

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
    fin_app_row = BeautifulSoup(fin_app["body"], "html.parser").select_one('[data-testid="ss-fin-row-v1"]')
    assert fin_app_row.select_one(".kw-status-chip").get_text(strip=True) == "Approved"
    assert [td.get("data-label") for td in fin_app_row.select("td")] == [
        "Version",
        "Status",
        "Whole Pool",
        "Cash Summary",
        "Scout Credits",
        "Notes",
    ]
    assert "kw-table--stack-mobile" in (fin_app_row.find_parent("table").get("class") or [])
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
    assert "Recount" in fin_re["body"]
    assert (
        BeautifulSoup(fin_re["body"], "html.parser").select_one("table tbody tr .kw-status-chip").get_text(strip=True)
        == "Suspended"
    )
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
    wo_soup = BeautifulSoup(g_closed["body"], "html.parser")
    wo_table = wo_soup.select_one("table")
    assert "kw-table--stack-mobile" in (wo_table.get("class") or [])
    expected_wo_labels = [
        "Buyer",
        "Event",
        "Product",
        "Status",
        "Original",
        "Remaining",
        "Reserved",
        "Total Value",
        "Actions & History",
    ]
    for tr in wo_table.select("tbody tr"):
        assert [td.get("data-label") for td in tr.select("td")] == expected_wo_labels
        assert "kw-td--actions" in (tr.select("td")[-1].get("class") or [])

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
    prods_map = {"P1": {"productName": "Caramel Corn"}, "P2": {"productName": "Butter Popcorn"}}
    labels = ui_show_and_sell._sale_item_labels(
        {
            "lineItems": [
                {"productId": "P1", "immediateQty": 1, "weOweQty": 0},
                {"productId": "P2", "immediateQty": 1, "weOweQty": 1},
                {"productId": "P2", "immediateQty": 0, "weOweQty": 2},
                "skip-non-mapping",
            ]
        },
        prods_map,
    )
    assert labels == ["1x Caramel Corn", "1x + 1 We Owe Butter Popcorn", "2x (We Owe) Butter Popcorn"]
    assert ui_show_and_sell._sale_item_labels({}, prods_map) == []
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


def _assert_uniform_hub_404(resp: dict[str, Any], leaked_terms: tuple[str, ...] = ()) -> None:
    assert resp["statusCode"] == 404
    body = resp["body"]
    assert (
        "Show &amp; Sell Not Found" in body or "Show & Sell Not Found" in BeautifulSoup(body, "html.parser").get_text()
    )
    assert 'data-nav="/show-sells"' in body and 'href="/show-sells"' in body
    assert resp["headers"].get("X-KW-Swap-404") == "1" or resp["headers"].get("x-kw-swap-404") == "1"
    for term in leaked_terms:
        assert term not in body


def test_hub_detail_uniform_404_and_metadata_leak_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_hub_profiles()
    _hub_set_clock(monkeypatch)
    ev = _create_event(location="Confidential Market")
    eid = ev["showAndSellId"]
    ev_missing = "EVENT#00000000-0000-0000-0000-000000000000"

    _assert_uniform_hub_404(_ui("GET", "/api/ui/show-and-sells/hub/EVENT%23", sub=PARENT_SUB))
    _assert_uniform_hub_404(_ui("GET", _hub_urls(ev_missing), sub=PARENT_SUB))

    # Caller with zero accessible profiles -> 404 with no metadata leak.
    _assert_uniform_hub_404(
        _ui("GET", _hub_urls(eid), sub=OUTSIDER_SUB),
        ("Confidential Market", "Pack 42 Denver", "Fall Sale", "100 Main St"),
    )

    # Accessible profile exists but its MEMBER row is REMOVED -> 404 when caller has no other active member profiles.
    _table("units").update_item(
        Key={"pk": UC_PK, "sk": f"MEMBER#{SCOUT_1}"},
        UpdateExpression="SET #st = :r",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":r": "REMOVED"},
    )
    _assert_uniform_hub_404(_ui("GET", _hub_urls(eid), sub=READ_SUB), ("Confidential Market",))
    # PARENT_SUB still has other active member profiles in UC -> detail still allowed (200); remove all 4 -> uniform 404.
    assert _ui("GET", _hub_urls(eid), sub=PARENT_SUB)["statusCode"] == 200
    for pid in (SCOUT_2, SCOUT_3, SCOUT_4):
        _table("units").update_item(
            Key={"pk": UC_PK, "sk": f"MEMBER#{pid}"},
            UpdateExpression="SET #st = :r",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":r": "REMOVED"},
        )
    _assert_uniform_hub_404(_ui("GET", _hub_urls(eid), sub=PARENT_SUB), ("Confidential Market", "Pack 42 Denver"))
    for pid in (SCOUT_1, SCOUT_2, SCOUT_3, SCOUT_4):
        _table("units").update_item(
            Key={"pk": UC_PK, "sk": f"MEMBER#{pid}"},
            UpdateExpression="SET #st = :a",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":a": "ACTIVE"},
        )

    # Cancelled event -> 404 even though Scout is an active member.
    ev_canc = _create_event(location="Cancelled Secret Booth")
    st_c, _ = _api(
        "POST", f"/api/v1/show-and-sells/{quote(ev_canc['showAndSellId'], safe='')}/cancel", body={"expectedVersion": 1}
    )
    assert st_c == 200
    _assert_uniform_hub_404(
        _ui("GET", _hub_urls(ev_canc["showAndSellId"]), sub=PARENT_SUB), ("Cancelled Secret Booth",)
    )

    # Non-NOT_FOUND AppError from load_event_context propagates (covers non-404 raise branches).
    def _raise_forbidden(raw_eid: str) -> Any:
        raise AppError(ErrorCode.FORBIDDEN, "cross boundary denied")

    monkeypatch.setattr(common, "load_event_context", _raise_forbidden)
    resp_forb = _ui("GET", _hub_urls(eid), sub=PARENT_SUB)
    assert resp_forb["statusCode"] == 403


def test_hub_signup_and_cancel_flows_and_error_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_hub_profiles()
    _hub_set_clock(monkeypatch, "2026-03-01T14:00:00Z")
    ev = _create_event(
        location="Hub Action Booth",
        start_at="2026-03-01T13:00:00Z",
        end_at="2026-03-01T20:00:00Z",
        product_ids=[],
        slots=[
            {
                "slotId": "SLOT#act-fut",
                "startAt": "2026-03-01T16:00:00Z",
                "endAt": "2026-03-01T17:00:00Z",
                "capacity": 4,
            },
            {
                "slotId": "SLOT#act-past",
                "startAt": "2026-03-01T13:00:00Z",
                "endAt": "2026-03-01T14:00:00Z",
                "capacity": 4,
            },
        ],
    )
    eid = ev["showAndSellId"]
    fut_bare = url_id("SLOT#act-fut")

    # Auth-before-parse on both endpoints: unauthenticated + malformed body -> 401/403, never 400/404.
    su_path = _hub_urls(eid, "SLOT#act-fut", "signup")
    can_path = _hub_urls(eid, "SLOT#act-fut", "cancel")
    assert _ui("POST", su_path, sub="", form={"profileId": "bad/id"})["statusCode"] in (401, 403)
    assert _ui("POST", can_path, sub="", form={"profileId": "bad/id"})["statusCode"] in (401, 403)

    # Form signup with idempotencyKey -> 200 + toast + detail swap container, activeCount 1.
    r_su1 = _ui("POST", su_path, sub=PARENT_SUB, form={"profileId": SCOUT_1, "idempotencyKey": "hub-su-idem-1"})
    assert r_su1["statusCode"] == 200 and "Signed up for shift" in r_su1["body"]
    assert 'id="kw-hub-event-detail"' in r_su1["body"]
    s_su1 = BeautifulSoup(r_su1["body"], "html.parser")
    assert s_su1.select_one(f'[data-testid="hub-slot-{fut_bare}"]') is not None

    # Replay same idempotencyKey -> 200 and no double activeCount increment.
    r_su_replay = _ui("POST", su_path, sub=PARENT_SUB, form={"profileId": SCOUT_1, "idempotencyKey": "hub-su-idem-1"})
    assert r_su_replay["statusCode"] == 200
    ledger_t = _table("unit_campaign_ledger")
    ev_after1 = ledger_t.get_item(Key={"pk": UC_PK, "sk": eid})["Item"]
    fut_slot_row = next(s for s in ev_after1["slots"] if s["slotId"] == "SLOT#act-fut")
    assert int(fut_slot_row["activeCount"]) == 1

    # JSON body signup with bare profileId and no idempotencyKey -> 200.
    r_su_json = _ui("POST", su_path, sub=PARENT_SUB, json_body={"profileId": SCOUT_3.removeprefix("PROFILE#")})
    assert r_su_json["statusCode"] == 200

    # Orphan cancel via hub POST: create orphan signup on a nonexistent slot id via ledger seed after real signup+cleanup? Use deleted-slot path:
    # Remove act-fut? Can't while actives exist. Use separate orphan signup row with matching COMMIT# row directly.
    orphan_sid = "SLOT#hub-orphan-del"
    _put_hub_signup(UC_PK, eid, orphan_sid, SCOUT_1)
    cpk = f"SCOUT_COMMIT#{SCOUT_1}"
    orphan_csk = f"COMMIT#2026-03-01T17:00:00Z#{eid}#{orphan_sid}"
    _table("unit_campaign_ledger").put_item(
        Item={
            "pk": cpk,
            "sk": orphan_csk,
            "showAndSellId": eid,
            "slotId": orphan_sid,
            "unitCampaignId": UC_PK,
            "startAt": "2026-03-01T17:00:00Z",
            "endAt": "2026-03-01T17:30:00Z",
            "status": "ACTIVE",
        }
    )
    r_oc = _ui(
        "POST",
        _hub_urls(eid, orphan_sid, "cancel"),
        sub=PARENT_SUB,
        form={"profileId": SCOUT_1},
    )
    assert r_oc["statusCode"] == 200 and "Shift signup cancelled" in r_oc["body"]
    assert ledger_t.get_item(Key={"pk": cpk, "sk": orphan_csk}).get("Item") is None
    su_orphan = ledger_t.get_item(Key={"pk": UC_PK, "sk": f"SIGNUP#{eid}#{orphan_sid}#{SCOUT_1}"})["Item"]
    assert su_orphan["status"] == "CANCELLED"

    # Cancel SCOUT_1 on future slot via form -> 200 + toast; activeCount decremented (Sam? Blake SCOUT_3 still active -> 1 left).
    r_can = _ui("POST", can_path, sub=PARENT_SUB, form={"profileId": SCOUT_1})
    assert r_can["statusCode"] == 200 and "Shift signup cancelled" in r_can["body"]
    ev_after_c = ledger_t.get_item(Key={"pk": UC_PK, "sk": eid})["Item"]
    fut_row2 = next(s for s in ev_after_c["slots"] if s["slotId"] == "SLOT#act-fut")
    assert int(fut_row2["activeCount"]) == 1
    su1_after = ledger_t.get_item(Key={"pk": UC_PK, "sk": f"SIGNUP#{eid}#SLOT#act-fut#{SCOUT_1}"})["Item"]
    assert su1_after["status"] == "CANCELLED"

    # Error matrix: READ share -> 403 on signup and cancel.
    assert _ui("POST", su_path, sub=READ_SUB, form={"profileId": SCOUT_1})["statusCode"] == 403
    # Give READ_SUB an active signup first via admin so cancel reaches READ check cleanly.
    _hub_admin_signup(eid, "SLOT#act-fut", SCOUT_1)
    assert _ui("POST", can_path, sub=READ_SUB, form={"profileId": SCOUT_1})["statusCode"] == 403
    # Cancel via JSON body for SCOUT_3 -> 200; cancel again -> 404 Active signup not found (already CANCELLED).
    assert _ui("POST", can_path, sub=PARENT_SUB, json_body={"profileId": SCOUT_3})["statusCode"] == 200
    assert _ui("POST", can_path, sub=PARENT_SUB, form={"profileId": SCOUT_3})["statusCode"] == 404

    # Non-member accessible profile -> uniform 404 "Show & Sell event not found" on signup & cancel.
    non_mem_pid = "PROFILE#non-mem-hub"
    _table("profiles").put_item(
        Item={"ownerAccountId": f"ACCOUNT#{PARENT_SUB}", "profileId": non_mem_pid, "sellerName": "NonMem"}
    )
    for action in ("signup", "cancel"):
        r_non_mem = _ui("POST", _hub_urls(eid, "SLOT#act-fut", action), sub=PARENT_SUB, form={"profileId": non_mem_pid})
        assert r_non_mem["statusCode"] == 404
        assert json.loads(r_non_mem["body"])["message"] == "Show & Sell event not found"

    # Profile with NONE access for caller -> 404 in pre-check.
    assert _ui("POST", su_path, sub=OUTSIDER_SUB, form={"profileId": SCOUT_1})["statusCode"] == 404
    assert _ui("POST", can_path, sub=OUTSIDER_SUB, form={"profileId": SCOUT_1})["statusCode"] == 404

    # Invalid profileId syntax: signup 422 INVALID_INPUT, cancel 404 NOT_FOUND; missing profileId same.
    assert _ui("POST", su_path, sub=PARENT_SUB, form={"profileId": "bad/id"})["statusCode"] == 422
    assert _ui("POST", can_path, sub=PARENT_SUB, form={"profileId": "bad/id"})["statusCode"] == 404
    assert _ui("POST", su_path, sub=PARENT_SUB, form={})["statusCode"] == 422
    assert _ui("POST", can_path, sub=PARENT_SUB, form={})["statusCode"] == 404

    # Malformed slotId rejected 404 before DB lookup on both signup and cancel.
    for action in ("signup", "cancel"):
        bad_slot_url = f"/api/ui/show-and-sells/hub/{quote(eid, safe='')}/slots/bad%23slot/{action}"
        r_bad_slot = _ui("POST", bad_slot_url, sub=PARENT_SUB, form={"profileId": SCOUT_1})
        assert r_bad_slot["statusCode"] == 404
        assert json.loads(r_bad_slot["body"])["message"] == "slotId is invalid"

    # Malformed idempotencyKey rejected 422 before DB lookup regardless of event existence.
    missing_eid = "EVENT#00000000-0000-0000-0000-000000000000"
    for probe_eid in (eid, missing_eid):
        r_bad_idem = _ui(
            "POST",
            _hub_urls(probe_eid, "SLOT#act-fut", "signup"),
            sub=PARENT_SUB,
            form={"profileId": SCOUT_1, "idempotencyKey": "bad#key"},
        )
        assert r_bad_idem["statusCode"] == 422
        assert "idempotencyKey contains invalid characters" in r_bad_idem["body"]

    # Missing event, invalid event syntax, missing slot -> 404 / 404 / 409 (signup slot None for non-admin).
    for action in ("signup", "cancel"):
        missing_url = _hub_urls(missing_eid, "SLOT#act-fut", action)
        r_miss = _ui("POST", missing_url, sub=PARENT_SUB, form={"profileId": SCOUT_1})
        assert r_miss["statusCode"] == 404
        assert json.loads(r_miss["body"])["message"] == "Show & Sell event not found"
        bad_id_url = f"/api/ui/show-and-sells/hub/EVENT%23/slots/{fut_bare}/{action}"
        assert _ui("POST", bad_id_url, sub=PARENT_SUB, form={"profileId": SCOUT_1})["statusCode"] == 404
    assert (
        _ui("POST", _hub_urls(eid, "SLOT#no-slot-xyz", "signup"), sub=PARENT_SUB, form={"profileId": SCOUT_1})[
            "statusCode"
        ]
        == 409
    )
    assert (
        _ui("POST", _hub_urls(eid, "SLOT#no-slot-xyz", "cancel"), sub=PARENT_SUB, form={"profileId": SCOUT_1})[
            "statusCode"
        ]
        == 404
    )

    # Past-started slot -> 409 SLOT_ALREADY_STARTED on signup; 409 EVENT_ALREADY_STARTED on cancel (existing or missing).
    st_ps_su = _ui("POST", _hub_urls(eid, "SLOT#act-past", "signup"), sub=PARENT_SUB, form={"profileId": SCOUT_1})
    assert st_ps_su["statusCode"] == 409 and "Signups close once the shift starts." in st_ps_su["body"]
    _hub_admin_signup(eid, "SLOT#act-past", SCOUT_3)
    st_ps_can = _ui("POST", _hub_urls(eid, "SLOT#act-past", "cancel"), sub=PARENT_SUB, form={"profileId": SCOUT_3})
    assert st_ps_can["statusCode"] == 409 and "before the shift starts." in st_ps_can["body"]


def test_hub_cancelled_event_post_404_and_non_404_propagation(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_hub_profiles()
    _hub_set_clock(monkeypatch, "2026-03-01T14:00:00Z")
    ev = _create_event(
        location="Cancel Later Booth",
        start_at="2026-03-01T16:00:00Z",
        end_at="2026-03-01T20:00:00Z",
        product_ids=[],
        slots=[
            {"slotId": "SLOT#cl-1", "startAt": "2026-03-01T16:00:00Z", "endAt": "2026-03-01T17:00:00Z", "capacity": 2}
        ],
    )
    eid = ev["showAndSellId"]
    _hub_admin_signup(eid, "SLOT#cl-1", SCOUT_1)
    # Cancel event as admin (allowed with active signup? Financial guards only block sales/weOwe, cascade cancels signups).
    st_ce, ce_body = _api(
        "POST",
        f"/api/v1/show-and-sells/{quote(eid, safe='')}/cancel",
        body={"expectedVersion": int(ev["version"]), "reason": "Weather"},
    )
    if st_ce != 200:
        # Direct status flip if OCC version drifted from admin signup.
        _table("unit_campaign_ledger").update_item(
            Key={"pk": UC_PK, "sk": eid},
            UpdateExpression="SET #st = :c",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":c": "CANCELLED"},
        )
    assert (
        _ui("POST", _hub_urls(eid, "SLOT#cl-1", "signup"), sub=PARENT_SUB, form={"profileId": SCOUT_1})["statusCode"]
        == 404
    )
    assert (
        _ui("POST", _hub_urls(eid, "SLOT#cl-1", "cancel"), sub=PARENT_SUB, form={"profileId": SCOUT_1})["statusCode"]
        == 404
    )

    # Phase 10 R2: Uniform 404 "Show & Sell event not found" across nonexistent, active cross-Unit,
    # and cancelled cross-Unit events for caller-owned non-member & READ-shared non-member profiles.
    non_mem_pid = "PROFILE#non-mem-uniform"
    _table("profiles").put_item(
        Item={"ownerAccountId": f"ACCOUNT#{PARENT_SUB}", "profileId": non_mem_pid, "sellerName": "NonMemUniform"}
    )
    _table("shares").put_item(
        Item={
            "ownerAccountId": f"ACCOUNT#{PARENT_SUB}",
            "profileId": non_mem_pid,
            "targetAccountId": f"ACCOUNT#{READ_SUB}",
            "permissions": ["READ"],
        }
    )
    active_ev = _create_event(
        location="Active Cross Unit",
        start_at="2026-03-01T16:00:00Z",
        end_at="2026-03-01T20:00:00Z",
        product_ids=[],
        slots=[
            {"slotId": "SLOT#ac-1", "startAt": "2026-03-01T16:00:00Z", "endAt": "2026-03-01T17:00:00Z", "capacity": 2}
        ],
    )
    missing_eid = "EVENT#00000000-0000-0000-0000-000000000000"
    for caller_sub in (PARENT_SUB, READ_SUB):
        for probe_eid in (missing_eid, active_ev["showAndSellId"], eid):
            for action in ("signup", "cancel"):
                resp = _ui(
                    "POST",
                    _hub_urls(probe_eid, "SLOT#cl-1", action),
                    sub=caller_sub,
                    form={"profileId": non_mem_pid},
                )
                assert resp["statusCode"] == 404
                assert json.loads(resp["body"])["message"] == "Show & Sell event not found"

    # Unowned profileId returns 404 before load_event_context is invoked.
    load_calls: list[str] = []

    def _spy_load(raw_eid: str) -> Any:
        load_calls.append(raw_eid)
        raise AssertionError("load_event_context must not be called for unowned profile")

    with monkeypatch.context() as mp:
        mp.setattr(common, "load_event_context", _spy_load)
        for action in ("signup", "cancel"):
            r_unowned = _ui("POST", _hub_urls(eid, "SLOT#cl-1", action), sub=OUTSIDER_SUB, form={"profileId": SCOUT_1})
            assert r_unowned["statusCode"] == 404
            assert json.loads(r_unowned["body"])["message"] == "Show & Sell event not found"
        r_bad_idem_pre = _ui(
            "POST",
            _hub_urls(eid, "SLOT#cl-1", "signup"),
            sub=PARENT_SUB,
            form={"profileId": SCOUT_1, "idempotencyKey": "bad#key"},
        )
        assert r_bad_idem_pre["statusCode"] == 422
    assert load_calls == []

    # Non-NOT_FOUND AppError in _require_hub_participant_access load_event_context propagates -> 403.
    def _raise_forbidden(raw_eid: str) -> Any:
        raise AppError(ErrorCode.FORBIDDEN, "boundary")

    monkeypatch.setattr(common, "load_event_context", _raise_forbidden)
    assert (
        _ui("POST", _hub_urls(eid, "SLOT#cl-1", "signup"), sub=PARENT_SUB, form={"profileId": SCOUT_1})["statusCode"]
        == 403
    )
    assert (
        _ui("POST", _hub_urls(eid, "SLOT#cl-1", "cancel"), sub=PARENT_SUB, form={"profileId": SCOUT_1})["statusCode"]
        == 403
    )


def test_hub_helper_defensive_branch_unit_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 3, 1, 14, 0, tzinfo=UTC)
    uiss = ui_show_and_sell
    assert uiss._parse_utc_iso(None) is None
    assert uiss._parse_utc_iso(99) is None
    assert uiss._parse_utc_iso("  ") is None
    assert uiss._parse_utc_iso("bad") is None
    naive_dt = uiss._parse_utc_iso("2026-03-01T15:00:00")
    assert naive_dt is not None and naive_dt.tzinfo == UTC
    aware_dt = uiss._parse_utc_iso("2026-03-01T15:00:00Z")
    assert aware_dt is not None and aware_dt.hour == 15
    assert uiss._instant_after(None, now) is False
    assert uiss._instant_after("2026-03-01T14:00:00Z", now) is False
    assert uiss._instant_after("2026-03-01T15:00:00Z", now) is True

    assert uiss._hub_tz_name({"timezone": "America/Denver"}) == "America/Denver"
    assert uiss._hub_tz_name({"timezone": ""}) == "UTC"
    assert uiss._hub_tz_name({}) == "UTC"

    monkeypatch.setattr(
        uiss.unit_auth,
        "list_caller_accessible_profiles",
        lambda cid: [
            ({"profileId": "P1", "sellerName": "Zed"}, "OWNER"),
            ({"profileId": "P2", "sellerName": ""}, "READ"),
            ({"profileId": "P3"}, "WRITE"),
            ({}, "OWNER"),
            ({"profileId": ""}, "READ"),
        ],
    )
    levels, names = uiss._hub_profile_directory("ACCOUNT#x")
    assert levels == {"P1": "OWNER", "P2": "READ", "P3": "WRITE"}
    assert names == {"P1": "Zed", "P2": "P2", "P3": "P3"}

    grouped = uiss._group_uc_profile_levels(
        [
            {"pk": "", "profileId": "P1"},
            {"pk": "UC#1", "profileId": "P-missing"},
            {"pk": "UC#1"},
            {"pk": "UC#1", "profileId": "P1"},
        ],
        {"P1": "OWNER"},
    )
    assert grouped == {"UC#1": {"P1": "OWNER"}}

    # _batch_units_by_pk callback skips items without pk.
    def _fake_batch(table_name: str, keys: Any, on_item: Any, **kw: Any) -> None:
        on_item({})
        on_item({"pk": "UC#k1", "sk": "METADATA", "v": 1})

    monkeypatch.setattr(uiss, "batch_get_chunked", _fake_batch)
    assert set(uiss._batch_units_by_pk([{"pk": "UC#k1", "sk": "METADATA"}])) == {"UC#k1"}

    assert uiss._uc_meta_unit_pk(None) == ""
    assert uiss._uc_meta_unit_pk({}) == ""
    assert uiss._uc_meta_unit_pk({"unitId": None}) == ""
    assert uiss._uc_meta_unit_pk({"unitId": "UNIT#1"}) == "UNIT#1"
    assert uiss._pair_uc_unit_meta("UC#1", {}, {}) is None
    assert uiss._pair_uc_unit_meta("UC#1", {"UC#1": {"unitId": "U1"}}, {}) is None
    assert uiss._pair_uc_unit_meta("UC#1", {"UC#1": {"unitId": "U1"}}, {"U1": {"displayName": "U"}}) is not None

    # _collect_hub_cards skips missing info rows.
    assert uiss._collect_hub_cards({"UC#1": {"P1": "OWNER"}}, {}, {}, False, now) == []

    # _hub_orphan_row with missing slotId and _hub_orphan_signups slotId fallback.
    scope = uiss._HubUcScope("UC#1", {}, {}, {"P1": "OWNER"}, {"P1": "Alex"}, now)
    orow = uiss._hub_orphan_row({"profileId": "P1"}, "SCHEDULED", scope)
    assert orow["slotId"] == "" and orow["canCancel"] is True
    olist = uiss._hub_orphan_signups([{"profileId": "P1"}], set(), "SCHEDULED", scope)
    assert len(olist) == 1


def test_event_shell_back_label_and_edit_dialog_date_row_layout() -> None:
    from src.utils.jinja import _default_env, render_template

    unit = {"unitId": "UNIT#u-1", "displayName": "Pack 1"}
    campaign = {"unitCampaignId": "UC#uc-1", "campaignName": "Fall", "campaignYear": 2026}
    event = {
        "showAndSellId": "EVENT#ev-1",
        "locationName": "Library",
        "statusClass": "active",
        "status": "ACTIVE",
        "friendlyStatus": "Active",
    }
    html = render_template(
        "show_and_sell/event_shell.html",
        unit=unit,
        campaign=campaign,
        event=event,
        active_tab="overview",
        tabs=[{"key": "overview", "label": "Overview", "nav_url": "/show-sells/ev-1"}],
        oob=False,
    )
    soup = BeautifulSoup(html, "html.parser")
    back = soup.select_one("#kw-ss-shell-header button.kw-page-header__back")
    assert back is not None and back.get_text(strip=True) == "Back"
    assert back.get("aria-label") == "Back to Show & Sell events"
    assert back.get("data-nav") == "/units/u-1/campaigns/uc-1/show-sells"

    module = _default_env.get_template("show_and_sell/event_shell.html").module
    dialogs_html = module.ss_event_dialogs("#panel", lambda: "idem-key", "America/Denver")
    form = BeautifulSoup(dialogs_html, "html.parser").select_one("#kw-ss-edit-dialog form")
    assert form is not None
    grid = form.select_one("div.kw-unit-form-grid")
    assert grid is not None
    grid_ids = [inp.get("id") for inp in grid.select("input")]
    assert grid_ids == ["kw-ss-edit-start-time", "kw-ss-edit-end-time"]
    date_input = form.select_one("#kw-ss-edit-date")
    date_field = date_input.find_parent("div", class_="kw-field")
    assert date_field is not None and date_field.find_parent("div", class_="kw-unit-form-grid") is None
    assert date_field.find_next_sibling("div", class_="kw-unit-form-grid") is grid
