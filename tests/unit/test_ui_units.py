# cspell:ignore collab crossorigin doseq referrerpolicy reswap retarget tabpanel labelledby hdrs rsoup bsoup dsoup asoup isoup msoup csoup tsoup psoup esoup eform ehidden fsoup bpsoup ejsoup oneclick datalist jsoup
from __future__ import annotations

import json
import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import quote, urlencode

import boto3
import pytest
from bs4 import BeautifulSoup

from src.handlers import rest_units, ui_units
from src.utils.errors import AppError, ErrorCode
from src.utils.http_router import HttpRequest
from tests.unit.test_rest_role_scopes import DynamoDbAndS3CallRecorder, assert_within_role_scope

OWNER_SUB = "owner-ui-1"
COLLAB_SUB = "collab-ui-2"
OTHER_SUB = "other-ui-3"
OWNER_ID = f"ACCOUNT#{OWNER_SUB}"
COLLAB_ID = f"ACCOUNT#{COLLAB_SUB}"
BUCKET = os.environ["EXPORTS_BUCKET"]
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"unit-ui-qr"
REPO_ROOT = Path(__file__).resolve().parents[2]
UNITS_TEMPLATES_DIR = REPO_ROOT / "src" / "templates" / "units"
ACCEPT_INVITE_PATH = REPO_ROOT / "src" / "templates" / "account" / "accept_invite.html"

_URL_ATTRS = (
    "href",
    "data-nav",
    "data-copy-path",
    "data-origin-path",
    "data-auto-redirect",
    "hx-get",
    "hx-post",
    "hx-delete",
    "hx-push-url",
    "data-refresh-url",
    "data-upload-url",
    "data-confirm-url",
)

_EXPECTED_UI_ROUTES = [
    ("GET", "/api/ui/units"),
    ("POST", "/api/ui/units"),
    ("POST", "/api/ui/units/invites/redeem"),
    ("GET", "/api/ui/units/join"),
    ("GET", "/api/ui/units/join/preview"),
    ("POST", "/api/ui/units/join"),
    ("GET", "/api/ui/units/{unitId}/shell"),
    ("GET", "/api/ui/units/{unitId}/tab/{tab}"),
    ("GET", "/api/ui/units/{unitId}"),
    ("POST", "/api/ui/units/{unitId}"),
    ("DELETE", "/api/ui/units/{unitId}/admins/{accountId}"),
    ("POST", "/api/ui/units/{unitId}/invites"),
    ("DELETE", "/api/ui/units/{unitId}/invites/{inviteCode}"),
    ("POST", "/api/ui/units/{unitId}/payment-methods"),
    ("POST", "/api/ui/units/{unitId}/payment-methods/{paymentMethodId}"),
    ("DELETE", "/api/ui/units/{unitId}/payment-methods/{paymentMethodId}/qr"),
    ("POST", "/api/ui/units/{unitId}/campaigns"),
    ("GET", "/api/ui/units/{unitId}/campaigns/{unitCampaignId}/shell"),
    ("GET", "/api/ui/units/{unitId}/campaigns/{unitCampaignId}/credits"),
    ("GET", "/api/ui/units/{unitId}/campaigns/{unitCampaignId}"),
    ("POST", "/api/ui/units/{unitId}/campaigns/{unitCampaignId}"),
    ("DELETE", "/api/ui/units/{unitId}/campaigns/{unitCampaignId}/members/{profileId}"),
]


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any, s3_bucket: Any) -> None:
    pass


def _table(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _accounts() -> Any:
    return _table("kernelworx-accounts-ue1-dev")


def _profiles() -> Any:
    return _table("kernelworx-profiles-v2-ue1-dev")


def _shares() -> Any:
    return _table("kernelworx-shares-ue1-dev")


def _campaigns() -> Any:
    return _table("kernelworx-campaigns-v2-ue1-dev")


def _catalogs() -> Any:
    return _table("kernelworx-catalogs-ue1-dev")


def _s3() -> Any:
    return boto3.client("s3", region_name="us-east-1")


def _enc(value: str) -> str:
    return quote(value, safe="")


def _bare(value: Any) -> str:
    text = str(value)
    return text.split("#", 1)[1] if "#" in text else text


def _ui_call(
    method: str,
    path: str,
    *,
    sub: str = OWNER_SUB,
    form: dict[str, str] | list[tuple[str, str]] | None = None,
    json_body: Any = None,
    query: dict[str, str] | None = None,
    htmx: bool = True,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    hdrs: dict[str, str] = {"X-Requested-With": "fetch"}
    if htmx:
        hdrs["HX-Request"] = "true"
    body = ""
    if json_body is not None:
        hdrs["Content-Type"] = "application/json"
        body = json.dumps(json_body)
    elif form is not None:
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        body = urlencode(form, doseq=True)
    if headers:
        hdrs.update({k.lower(): v for k, v in headers.items()})
    event = {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": query or {},
        "headers": hdrs,
        "body": body,
        "requestContext": {
            "requestId": "req-ui-unit",
            "authorizer": {"claims": {"sub": sub, "token_use": "id", "mfa": False}},
        },
    }
    return rest_units.lambda_handler(event, None)


def _v1_call(method: str, path: str, *, sub: str = OWNER_SUB, body: Any = None) -> tuple[int, dict[str, Any]]:
    resp = _ui_call(method, path, sub=sub, json_body=body, htmx=False)
    return resp["statusCode"], json.loads(resp["body"])


def _seed_account(sub: str, email: str, given: str = "", family: str = "") -> None:
    _accounts().put_item(
        Item={
            "accountId": f"ACCOUNT#{sub}",
            "email": email,
            "givenName": given,
            "familyName": family,
        }
    )


def _seed_catalog(
    cid: str,
    *,
    name: str,
    catalog_type: str = "ADMIN_MANAGED",
    is_public: bool = True,
    owner: str | None = None,
    is_deleted: bool = False,
) -> None:
    item: dict[str, Any] = {
        "catalogId": cid,
        "catalogName": name,
        "catalogType": catalog_type,
        "isPublic": is_public,
        "isPublicStr": "true" if is_public else "false",
        "isDeleted": is_deleted,
        "createdAt": "2026-01-01T00:00:00.000000Z",
    }
    if owner is not None:
        item["ownerAccountId"] = owner
    _catalogs().put_item(Item=item)


def _seed_profile(owner_sub: str, pid: str, name: str) -> None:
    _profiles().put_item(Item={"ownerAccountId": f"ACCOUNT#{owner_sub}", "profileId": pid, "sellerName": name})


def _seed_unit(
    sub: str = OWNER_SUB,
    *,
    unit_type: str = "Pack",
    unit_number: int = 42,
    city: str = "Denver",
    state: str = "CO",
    display_name: str | None = None,
    duplicate_confirmed: bool = False,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "unitType": unit_type,
        "unitNumber": unit_number,
        "city": city,
        "state": state,
    }
    if display_name is not None:
        body["displayName"] = display_name
    if duplicate_confirmed:
        body["duplicateConfirmed"] = True
    status, data = _v1_call("POST", "/api/v1/units", sub=sub, body=body)
    assert status == 201
    return data


def _upload_qr_for_unit_pm(uid: str, pm_id: str) -> None:
    enc_uid = _enc(uid)
    status, ticket = _v1_call(
        "POST",
        f"/api/v1/units/{enc_uid}/payment-methods/{_enc(pm_id)}/qr-upload",
        body={"contentType": "image/png"},
    )
    assert status == 200
    _s3().put_object(Bucket=BUCKET, Key=ticket["s3Key"], Body=PNG_BYTES, ContentType="image/png")
    status, _ = _v1_call(
        "POST",
        f"/api/v1/units/{enc_uid}/payment-methods/{_enc(pm_id)}/qr-confirm",
        body={"s3Key": ticket["s3Key"]},
    )
    assert status == 200


def _dummy_req(**overrides: Any) -> HttpRequest:
    base = HttpRequest(
        method="GET",
        path="/api/ui/units",
        raw_path="/api/ui/units",
        path_params={},
        query_params={},
        headers={},
        body_raw="",
        json_body=None,
        claims={},
        caller_sub=OWNER_SUB,
        caller_account_id=OWNER_ID,
        is_admin=False,
        has_mfa=False,
        is_htmx=True,
        request_id="req-dummy",
    )
    return replace(base, **overrides)


def _assert_clean_urls(body: str) -> None:
    assert "%23" not in body
    soup = BeautifulSoup(body, "html.parser")
    for tag in soup.find_all(True):
        for attr in _URL_ATTRS:
            val = tag.get(attr)
            if not val:
                continue
            assert isinstance(val, str)
            for prefix in ("UNIT#", "UC#", "PROFILE#", "CAMPAIGN#", "ACCOUNT#", "CATALOG#"):
                assert prefix not in val, (attr, val)
    for heading in soup.select("h1, h2, h3"):
        text = heading.get_text()
        for prefix in ("UNIT#", "UC#", "PROFILE#", "CAMPAIGN#", "ACCOUNT#"):
            assert prefix not in text


def _assert_table_wrappers_focusable(html_text: str) -> None:
    for wrap in BeautifulSoup(html_text, "html.parser").select(".kw-table-wrap"):
        assert wrap.get("tabindex") == "0"
        assert wrap.get("role") == "region"
        assert bool(wrap.get("aria-label", "").strip())


def test_ui_routes_static_precedence_and_security_headers() -> None:
    ui_specs = [spec for spec in rest_units.router.list_routes() if spec.pattern.startswith("/api/ui/units")]
    assert [(spec.method, spec.pattern) for spec in ui_specs] == _EXPECTED_UI_ROUTES
    for spec in ui_specs:
        assert spec.auth == "cognito"
        assert spec.require_mfa is False
        assert spec.cache_control == "no-store"

    patterns = [spec.pattern for spec in ui_specs]
    first_param_idx = patterns.index("/api/ui/units/{unitId}")
    for static_pattern in (
        "/api/ui/units/invites/redeem",
        "/api/ui/units/join",
        "/api/ui/units/join/preview",
    ):
        assert patterns.index(static_pattern) < first_param_idx
    assert patterns.index("/api/ui/units/{unitId}/shell") < first_param_idx
    assert patterns.index("/api/ui/units/{unitId}/tab/{tab}") < first_param_idx


def test_templates_security_and_expected_set() -> None:
    templates = sorted(p.name for p in UNITS_TEMPLATES_DIR.glob("*.html"))
    assert templates == [
        "_access_tab.html",
        "_campaigns_tab.html",
        "_duplicate_warning.html",
        "_join_invite_dialog.html",
        "_join_preview.html",
        "_payments_tab.html",
        "_settings_tab.html",
        "campaign_detail.html",
        "campaign_shell.html",
        "detail_shell.html",
        "index.html",
        "join.html",
        "not_found.html",
        "redeem_success.html",
        "scout_credits.html",
    ]
    for path in sorted(UNITS_TEMPLATES_DIR.glob("*.html")):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\|\s*safe\b", text, re.IGNORECASE), path
        assert not re.search(r"\{%[-+]?\s*autoescape\b", text, re.IGNORECASE), path
        assert not re.search(r'\bstyle\s*=\s*"', text, re.IGNORECASE), path
        assert "| urlencode" not in text, path
    accept_text = ACCEPT_INVITE_PATH.read_text(encoding="utf-8")
    assert "data-accept-invite-form" in accept_text


def test_unit_helpers_and_validation_branches() -> None:
    assert ui_units._format_short_date(None) == ""
    assert ui_units._format_short_date("2026-05-01T00:00:00Z") == "May 1, 2026"
    assert ui_units._parse_bool_field(True, "flag") is True
    assert ui_units._parse_bool_field("true", "flag") is True
    assert ui_units._parse_bool_field("false", "flag") is False
    for bad_bool in ("maybe", 123):
        with pytest.raises(AppError) as exc_info:
            ui_units._parse_bool_field(bad_bool, "flag")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT

    assert ui_units._active_unit_tab(None) == "settings"
    assert ui_units._active_unit_tab(" Access ") == "access"
    assert ui_units._active_unit_tab("bogus") == "settings"
    assert ui_units._active_uc_tab(None) == "stock"
    assert ui_units._active_uc_tab(" Credits ") == "credits"
    assert ui_units._active_uc_tab("movements") == "movements"
    assert ui_units._active_uc_tab("overview") == "stock"
    assert ui_units._active_uc_tab("inventory") == "stock"
    assert ui_units._active_uc_tab("bogus") == "stock"

    assert ui_units._non_blank_str(" key ") == " key "
    assert ui_units._non_blank_str("   ") is None
    assert ui_units._non_blank_str(123) is None
    assert ui_units._is_embedded({"embedded": True}) is True
    assert ui_units._is_embedded({"embedded": False}) is False
    assert ui_units._is_embedded({"embedded": " 1 "}) is True
    assert ui_units._is_embedded({"embedded": "0"}) is False
    assert ui_units._is_embedded({}) is False

    assert ui_units._is_duplicate_unit_conflict(
        AppError(ErrorCode.CONFLICT, "dup", details={"subcode": "DUPLICATE_UNIT_METADATA"})
    )
    assert not ui_units._is_duplicate_unit_conflict(AppError(ErrorCode.NOT_FOUND, "nf"))
    assert not ui_units._is_duplicate_unit_conflict(AppError(ErrorCode.CONFLICT, "other"))
    assert ui_units._is_version_mismatch(AppError(ErrorCode.CONFLICT, "v", details={"subcode": "VERSION_MISMATCH"}))
    assert not ui_units._is_version_mismatch(AppError(ErrorCode.NOT_FOUND, "nf"))
    assert not ui_units._is_version_mismatch(AppError(ErrorCode.CONFLICT, "other"))

    assert ui_units._is_unit_detail_context(_dummy_req(), {"context": "unit_campaigns"})
    assert ui_units._is_unit_detail_context(_dummy_req(query_params={"context": "unit_campaigns"}), {})
    assert ui_units._is_unit_detail_context(_dummy_req(headers={"hx-target": "kw-unit-tab-panel"}), {})
    assert not ui_units._is_unit_detail_context(_dummy_req(), {"context": "other"})

    assert ui_units._preserved_fields({"city": "Denver", "state": None}, ("city", "state", "missing")) == [
        ("city", "Denver")
    ]
    assert ui_units._redeem_code({"code": "XYZ"}) == "XYZ"
    assert ui_units._redeem_code({"inviteCode": "  ", "code": "FALLBACK"}) == "FALLBACK"
    assert ui_units._redeem_code({"inviteCode": "ABC"}) == "ABC"
    assert ui_units._invite_create_payload({}) == {}
    assert ui_units._invite_create_payload({"expiresInDays": "  "}) == {}
    assert ui_units._invite_create_payload({"expiresInDays": "5"}) == {"expiresInDays": 5}
    assert ui_units._invite_create_payload({"expiresInDays": 6}) == {"expiresInDays": 6}
    assert ui_units._payment_method_create_payload({"name": "Zelle"}) == {"displayName": "Zelle"}
    assert ui_units._payment_method_create_payload({"displayName": "Venmo"}) == {"displayName": "Venmo"}
    assert ui_units._payment_method_update_payload({"expectedVersion": "1"}) == {"expectedVersion": 1}
    assert ui_units._payment_method_update_payload(
        {"expectedVersion": "2", "displayName": "Cash App", "isActive": "true"}
    ) == {"expectedVersion": 2, "displayName": "Cash App", "isActive": True}
    assert ui_units._unit_campaign_create_payload(
        {"campaignName": "Fall", "campaignYear": "2026", "catalogId": "CATALOG#c1"}
    ) == {"campaignName": "Fall", "campaignYear": 2026, "catalogId": "CATALOG#c1"}

    assert ui_units._unit_campaign_update_payload({"expectedVersion": "2"}) == {"expectedVersion": 2}
    assert ui_units._unit_campaign_update_payload(
        {"campaignName": "X"}, query_params={"expectedVersion": "3", "idempotencyKey": "qp-idem"}
    ) == {"expectedVersion": 3, "campaignName": "X", "idempotencyKey": "qp-idem"}
    assert ui_units._unit_campaign_update_payload(
        {
            "expectedVersion": 4,
            "campaignYear": "2027",
            "isActive": "false",
            "idempotencyKey": "body-idem",
        },
        query_params={"idempotencyKey": "qp-idem"},
    ) == {
        "expectedVersion": 4,
        "campaignYear": 2027,
        "isActive": False,
        "idempotencyKey": "body-idem",
    }
    assert ui_units._unit_campaign_update_payload({"expectedVersion": 5, "idempotencyKey": "  "}, query_params={}) == {
        "expectedVersion": 5
    }

    assert ui_units._member_removal_payload({"expectedVersion": "1"}) == {"expectedVersion": 1}
    assert ui_units._member_removal_payload({"expectedVersion": "2", "idempotencyKey": "rm-1"}) == {
        "expectedVersion": 2,
        "idempotencyKey": "rm-1",
    }
    assert ui_units._member_removal_payload({"expectedVersion": 2, "idempotencyKey": " "}) == {"expectedVersion": 2}

    assert ui_units._unit_update_payload({"expectedVersion": "1"}) == {
        "expectedVersion": 1,
        "duplicateConfirmed": False,
    }
    assert ui_units._unit_update_payload(
        {"expectedVersion": "1", "unitNumber": "3", "unitId": "UNIT#u1", "state": 123}
    ) == {
        "expectedVersion": 1,
        "duplicateConfirmed": False,
        "unitNumber": 3,
        "unitId": "UNIT#u1",
        "state": 123,
    }
    assert (
        ui_units._unit_create_payload(
            {"unitType": "Pack", "unitNumber": 1, "city": "Denver", "state": 123, "displayName": "Bad\nName"}
        )["displayName"]
        == "Bad\nName"
    )
    assert (
        ui_units._unit_create_payload(
            {"unitType": "Pack", "unitNumber": 1, "city": "Denver", "state": 123, "displayName": 99}
        )["displayName"]
        == 99
    )
    assert ui_units._join_payload({"joinCode": "ABCD2345", "profileId": "PROFILE#p1", "campaignId": 123}) == {
        "joinCode": "ABCD2345",
        "profileId": "PROFILE#p1",
        "campaignId": 123,
    }
    assert ui_units._join_payload({"joinCode": "ABCD2345", "profileId": "p1", "campaignId": "   "}) == {
        "joinCode": "ABCD2345",
        "profileId": "p1",
    }
    assert ui_units._join_payload({"joinCode": "ABCD2345", "profileId": "p1", "campaignId": None}) == {
        "joinCode": "ABCD2345",
        "profileId": "p1",
    }
    assert ui_units._join_payload({"joinCode": "ABCD2345", "profileId": "p1"}) == {
        "joinCode": "ABCD2345",
        "profileId": "p1",
    }
    assert (
        ui_units._join_payload({"joinCode": "ABCD2345", "profileId": "p1", "idempotencyKey": "join-idem"})[
            "idempotencyKey"
        ]
        == "join-idem"
    )
    assert "idempotencyKey" not in ui_units._join_payload(
        {"joinCode": "ABCD2345", "profileId": "p1", "idempotencyKey": " "}
    )


def test_list_accessible_catalogs_filtering_and_sorting() -> None:
    with patch.object(
        ui_units,
        "query_all_items",
        side_effect=[
            [
                {"catalogId": "CATALOG#pub-1", "catalogName": "Zoo", "catalogType": "ADMIN_MANAGED"},
                {"catalogId": "CATALOG#own-pub", "catalogName": "Shared Own", "catalogType": "USER_CREATED"},
                {"catalogId": "CATALOG#del-1", "catalogName": "Deleted Cat", "isDeleted": True},
                {"catalogName": "No ID"},
            ],
            [
                {"catalogId": "CATALOG#own-pub", "catalogName": "Shared Own", "catalogType": "USER_CREATED"},
                {"catalogId": "CATALOG#own-1", "catalogName": "Alpha Own", "catalogType": "USER_CREATED"},
            ],
        ],
    ):
        rows = ui_units._list_accessible_catalogs(OWNER_ID)
    assert [r["catalogId"] for r in rows] == ["CATALOG#pub-1", "CATALOG#own-1", "CATALOG#own-pub"]


def test_units_index_create_duplicate_warning_and_xss() -> None:
    empty = _ui_call("GET", "/api/ui/units")
    assert empty["statusCode"] == 200
    assert empty["headers"]["Cache-Control"] == "no-store"
    assert "No Units Yet" in empty["body"]
    assert 'name="idempotencyKey"' in empty["body"]
    assert 'hx-target-404="#kw-create-unit-error"' in empty["body"]
    soup = BeautifulSoup(empty["body"], "html.parser")
    redeem_btn = soup.select_one('button[data-nav="/accept-invite/unit"]')
    assert redeem_btn is not None
    assert "Redeem Unit Invite" in redeem_btn.get_text()
    assert "kw-btn--outlined" in redeem_btn.get("class", [])
    assert redeem_btn.select_one("svg") is not None
    type_select = soup.select_one('select[name="unitType"]')
    assert type_select is not None and type_select.has_attr("required")
    first_opt = type_select.select_one("option")
    assert first_opt is not None
    assert first_opt.get_text() == "Select unit type…"
    assert first_opt.get("value") == "" and first_opt.has_attr("disabled") and first_opt.has_attr("selected")
    tz_input = soup.select_one("#kw-create-unit-timezone")
    assert tz_input is not None and tz_input.has_attr("data-auto-timezone")
    state_options = [o.get("value") for o in soup.select("#kw-create-unit-state option")]
    assert len(state_options) == 59 and "PR" in state_options and "AE" in state_options

    bad_num = _ui_call(
        "POST",
        "/api/ui/units",
        form={"unitType": "Pack", "unitNumber": "abc", "city": "Denver", "state": "CO"},
    )
    assert bad_num["statusCode"] == 422
    assert 'role="alert"' in bad_num["body"]

    created = _ui_call(
        "POST",
        "/api/ui/units",
        form={
            "unitType": "Pack",
            "unitNumber": "42",
            "city": "Denver",
            "state": "co",
            "displayName": "<script>alert(1)</script>",
            "timezone": "America/Denver",
            "splitDefault": "EQUAL",
            "councilNeedBasis": "PHYSICAL_STOCK",
        },
    )
    assert created["statusCode"] == 200
    assert "Unit created" in created["body"]
    assert "<script>alert(1)</script>" not in created["body"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in created["body"]
    assert 'data-testid="unit-card"' in created["body"]
    assert "1 Unit Admin" in created["body"]
    _assert_clean_urls(created["body"])

    dup = _ui_call(
        "POST",
        "/api/ui/units",
        form={
            "unitType": "Pack",
            "unitNumber": "42",
            "city": "Denver",
            "state": "CO",
            "displayName": "",
            "idempotencyKey": "dup-idem-1",
        },
    )
    assert dup["statusCode"] == 409
    assert "kw-unit-callout--warning" in dup["body"]
    assert "Create Separate Unit Anyway" in dup["body"]
    assert 'name="duplicateConfirmed" value="true"' in dup["body"]

    confirmed = _ui_call(
        "POST",
        "/api/ui/units",
        form={
            "unitType": "Pack",
            "unitNumber": "42",
            "city": "Denver",
            "state": "CO",
            "duplicateConfirmed": "true",
        },
    )
    assert confirmed["statusCode"] == 200
    assert "Unit created" in confirmed["body"]

    with patch.object(rest_units, "create_unit", side_effect=AppError(ErrorCode.CONFLICT, "other conflict")):
        other_conflict = _ui_call(
            "POST",
            "/api/ui/units",
            form={"unitType": "Pack", "unitNumber": "99", "city": "Denver", "state": "CO"},
        )
    assert other_conflict["statusCode"] == 409
    assert "other conflict" in other_conflict["body"]
    assert "Create Separate Unit Anyway" not in other_conflict["body"]


def test_unit_detail_shell_tabs_settings_and_not_found() -> None:
    unit1 = _seed_unit(display_name="Pack 42 Alpha")
    bare_uid = _bare(unit1["unitId"])
    enc_uid = _enc(unit1["unitId"])
    _seed_unit(unit_number=77, city="Boulder", display_name="Pack 77 Boulder")

    with patch.object(ui_units, "_load_unit_tab_context", side_effect=AssertionError("shell must be lightweight")):
        shell = _ui_call("GET", f"/api/ui/units/{enc_uid}/shell")
    assert shell["statusCode"] == 200
    assert shell["headers"]["Cache-Control"] == "no-store"
    soup = BeautifulSoup(shell["body"], "html.parser")
    root = soup.select_one("#kw-unit-detail-root")
    assert root is not None
    assert root["data-kw-shell-key"] == f"unit|{bare_uid}"
    assert root["data-refresh-url"] == f"/api/ui/units/{bare_uid}/tab/payments"
    assert soup.select_one("#kw-unit-detail-header h1") is not None
    tabs = soup.select('[role="tab"][data-kw-tab]')
    assert [t["data-kw-tab"] for t in tabs] == ["settings", "access", "payments", "campaigns"]
    for tab_el, key in zip(tabs, ("settings", "access", "payments", "campaigns"), strict=True):
        assert tab_el["data-nav"] == f"/units/{bare_uid}/{key}"
        for attr in ("hx-get", "hx-target", "hx-swap", "hx-push-url"):
            assert not tab_el.has_attr(attr)
        assert tab_el["aria-controls"] == "kw-unit-tab-panel"
        is_sel = key == "settings"
        assert tab_el["aria-selected"] == ("true" if is_sel else "false")
        assert ("kw-tab--active" in (tab_el.get("class") or [])) is is_sel
    panel = soup.select_one("#kw-unit-tab-panel")
    assert panel is not None and panel.has_attr("data-kw-unit-panel")
    assert panel.contents == []
    assert panel.select_one("form") is None
    _assert_clean_urls(shell["body"])

    for query, expected_tab in (
        ({"tab": "access"}, "access"),
        ({"tab": "payments"}, "payments"),
        ({"tab": "campaigns"}, "campaigns"),
        ({"tab": "nope"}, "settings"),
    ):
        resp = _ui_call("GET", f"/api/ui/units/{enc_uid}/shell", query=query)
        assert resp["statusCode"] == 200
        rsoup = BeautifulSoup(resp["body"], "html.parser")
        refresh_panel = rsoup.select_one("#kw-unit-tab-panel")
        assert refresh_panel["aria-labelledby"] == f"kw-unit-tab-{expected_tab}"
        assert refresh_panel.contents == []
        assert rsoup.select_one("#kw-unit-detail-root")["data-refresh-url"] == f"/api/ui/units/{bare_uid}/tab/payments"

    full_default = _ui_call("GET", f"/api/ui/units/{enc_uid}")
    assert full_default["statusCode"] == 200
    full_soup = BeautifulSoup(full_default["body"], "html.parser")
    panel = full_soup.select_one("#kw-unit-tab-panel")
    form = panel.select_one("form")
    assert form is not None and form["hx-post"] == f"/api/ui/units/{bare_uid}"
    assert form["hx-target"] == "#kw-unit-tab-panel"
    display_input = panel.select_one('input[name="displayName"]')
    assert display_input is not None and not display_input.has_attr("required")
    assert 'Leave blank to reset to "Pack 42".' in panel.get_text()
    assert "Schedules for this unit's campaigns are interpreted in this timezone." in panel.get_text()
    assert len(panel.select("#kw-unit-settings-state option")) == 59
    assert panel.select_one("[hx-swap-oob]") is None
    assert full_soup.select_one("#kw-unit-detail-root")["data-refresh-url"] == (
        f"/api/ui/units/{bare_uid}/tab/payments"
    )

    full_payments = _ui_call("GET", f"/api/ui/units/{enc_uid}", query={"tab": "payments"})
    assert full_payments["statusCode"] == 200
    assert BeautifulSoup(full_payments["body"], "html.parser").select_one("#kw-unit-tab-panel form") is not None

    for tab_name in ("settings", "access", "payments", "campaigns"):
        resp = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/{tab_name}")
        assert resp["statusCode"] == 200
        assert BeautifulSoup(resp["body"], "html.parser").select_one("#kw-unit-detail-root") is None
        _assert_clean_urls(resp["body"])

    full_access = _ui_call("GET", f"/api/ui/units/{enc_uid}", query={"tab": "access"})
    assert full_access["statusCode"] == 200
    assert BeautifulSoup(full_access["body"], "html.parser").select_one("#kw-unit-admins-heading") is not None

    bad_tab = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/unknown")
    assert bad_tab["statusCode"] == 404
    assert bad_tab["headers"]["Content-Type"].startswith("text/html")
    assert bad_tab["headers"]["X-KW-Swap-404"] == "1"
    assert bad_tab["headers"]["HX-Retarget"] == "#kw-main-content"
    assert bad_tab["headers"]["HX-Reswap"] == "innerHTML"
    bsoup = BeautifulSoup(bad_tab["body"], "html.parser")
    assert bsoup.select_one(".kw-unit-not-found") is not None
    assert "Unit Not Found" in bsoup.get_text()
    back_btn = bsoup.select_one('button[data-nav="/units"]')
    assert back_btn is not None and "Back to Units" in back_btn.get_text()

    for path in (f"/api/ui/units/{enc_uid}/shell", f"/api/ui/units/{enc_uid}/tab/settings", f"/api/ui/units/{enc_uid}"):
        missing = _ui_call("GET", path, sub=OTHER_SUB)
        assert missing["statusCode"] == 404
        assert missing["headers"]["X-KW-Swap-404"] == "1"
        assert missing["headers"]["HX-Retarget"] == "#kw-main-content"
        assert missing["headers"]["HX-Reswap"] == "innerHTML"
        assert BeautifulSoup(missing["body"], "html.parser").select_one(".kw-unit-not-found") is not None
    for path in (f"/api/ui/units/{enc_uid}/tab/settings", f"/api/ui/units/{enc_uid}"):
        with patch.object(rest_units, "get_unit", side_effect=AppError(ErrorCode.FORBIDDEN, "forbidden")):
            denied = _ui_call("GET", path)
        assert denied["statusCode"] == 403
    with patch.object(ui_units.unit_auth, "verify_unit_admin", side_effect=AppError(ErrorCode.FORBIDDEN, "forbidden")):
        shell_denied = _ui_call("GET", f"/api/ui/units/{enc_uid}/shell")
    assert shell_denied["statusCode"] == 403

    unit2 = _seed_unit(display_name="Pack 42 Duplicate", duplicate_confirmed=True)
    assert unit2["unitId"] != unit1["unitId"]
    dup_settings = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/settings")
    assert dup_settings["statusCode"] == 200
    dsoup = BeautifulSoup(dup_settings["body"], "html.parser")
    assert dsoup.select_one(".kw-callout--warning") is not None
    assert "Another Unit shares the same type, unit number, city, and state." in dsoup.get_text()

    with patch.object(
        ui_units,
        "query_all_items",
        side_effect=[
            [
                {"catalogId": "CATALOG#pub-1", "catalogName": "Official Catalog", "catalogType": "ADMIN_MANAGED"},
                {"catalogId": "CATALOG#del-1", "catalogName": "Deleted Cat", "isDeleted": True},
            ],
            [],
        ],
    ):
        _seed_catalog("CATALOG#pub-1", name="Official Catalog")
        cats_tab = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/campaigns")
    assert cats_tab["statusCode"] == 200
    option_values = [
        o.get("value") for o in BeautifulSoup(cats_tab["body"], "html.parser").select("#kw-create-uc-catalog option")
    ]
    assert option_values == ["pub-1"]


def test_unit_settings_update_duplicate_and_version_mismatch() -> None:
    unit1 = _seed_unit(display_name="Pack 42 Alpha")
    bare_uid = _bare(unit1["unitId"])
    enc_uid = _enc(unit1["unitId"])
    _seed_unit(unit_number=77, city="Boulder", display_name="Pack 77 Boulder")

    updated = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}",
        form={
            "expectedVersion": "1",
            "unitType": "Pack",
            "unitNumber": "42",
            "city": "Denver",
            "state": "CO",
            "displayName": "Pack 42 Updated",
            "timezone": "America/Denver",
            "splitDefault": "TIME_WORKED",
            "councilNeedBasis": "AFTER_ASSIGNMENTS",
        },
    )
    assert updated["statusCode"] == 200
    assert "Unit updated" in updated["body"]
    assert BeautifulSoup(updated["body"], "html.parser").select_one("#kw-unit-detail-root") is None
    assert "Pack 42 Updated" in updated["body"]
    oob = BeautifulSoup(updated["body"], "html.parser").select_one('#kw-unit-detail-header[hx-swap-oob="outerHTML"]')
    assert oob is not None and "Pack 42 Updated" in oob.get_text()

    blank_name = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}",
        form={"expectedVersion": "2", "displayName": ""},
    )
    assert blank_name["statusCode"] == 200
    assert "Pack 42" in BeautifulSoup(blank_name["body"], "html.parser").select_one("h1").get_text()

    dup_edit = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}",
        form={"expectedVersion": "3", "unitNumber": "77", "city": "Boulder", "state": "CO"},
    )
    assert dup_edit["statusCode"] == 409
    assert "Save Changes Anyway" in dup_edit["body"]
    dsoup = BeautifulSoup(dup_edit["body"], "html.parser")
    confirm_form = dsoup.select_one("form")
    assert confirm_form is not None
    assert confirm_form["hx-post"] == f"/api/ui/units/{bare_uid}"
    assert confirm_form["hx-target"] == "#kw-unit-tab-panel"

    stale_edit = _ui_call("POST", f"/api/ui/units/{enc_uid}", form={"expectedVersion": "1", "displayName": "Stale"})
    assert stale_edit["statusCode"] == 409
    assert stale_edit["headers"]["HX-Retarget"] == "#kw-unit-tab-panel"
    assert stale_edit["headers"]["HX-Reswap"] == "innerHTML"
    assert "This Unit was updated elsewhere" in stale_edit["body"]

    with patch.object(rest_units, "update_unit", side_effect=AppError(ErrorCode.CONFLICT, "other conflict")):
        other_unit_conflict = _ui_call(
            "POST", f"/api/ui/units/{enc_uid}", form={"expectedVersion": "4", "displayName": "X"}
        )
    assert other_unit_conflict["statusCode"] == 409
    assert "This Unit was updated elsewhere" not in other_unit_conflict["body"]

    for method, path, form, query in (
        ("POST", f"/api/ui/units/{enc_uid}", {"expectedVersion": "bad"}, None),
        ("DELETE", f"/api/ui/units/{enc_uid}/admins/{_enc(COLLAB_ID)}", None, None),
        ("POST", f"/api/ui/units/{enc_uid}/invites", {"expiresInDays": "bad"}, None),
        ("DELETE", f"/api/ui/units/{enc_uid}/invites/INVALID1", None, None),
        ("POST", f"/api/ui/units/{enc_uid}/payment-methods", {"displayName": "Cash"}, None),
        ("POST", f"/api/ui/units/{enc_uid}/payment-methods/pm1", {"expectedVersion": "bad", "isActive": "maybe"}, None),
        ("DELETE", f"/api/ui/units/{enc_uid}/payment-methods/pm1/qr", None, {"expectedVersion": "bad"}),
        ("POST", f"/api/ui/units/{enc_uid}/campaigns", {"campaignYear": "bad"}, None),
        ("POST", f"/api/ui/units/{enc_uid}/campaigns/UC%231", {"expectedVersion": "bad", "isActive": "maybe"}, None),
        ("DELETE", f"/api/ui/units/{enc_uid}/campaigns/UC%231/members/PROFILE%23s1", None, None),
    ):
        resp = _ui_call(method, path, sub=OTHER_SUB, form=form, query=query)
        assert resp["statusCode"] == 404, (method, path)


def test_access_tab_self_revocation_invites_cap_and_redeem() -> None:
    _seed_account(OWNER_SUB, "owner@example.com", "Ada", "Lovelace")
    _seed_account(COLLAB_SUB, "collab@example.com")
    unit = _seed_unit(display_name="Pack 42 Access")
    enc_uid = _enc(unit["unitId"])
    bare_uid = _bare(unit["unitId"])

    access = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/access")
    assert access["statusCode"] == 200
    asoup = BeautifulSoup(access["body"], "html.parser")
    sole_revoke = asoup.select_one("button[disabled]")
    assert sole_revoke is not None and "Revoke" in sole_revoke.get_text()
    assert (
        "You are the only unit admin, so access cannot be removed. Create an invite so another admin can take over first."
        in access["body"]
    )
    days_input = asoup.select_one('input[name="expiresInDays"]')
    assert days_input is not None
    assert days_input["value"] == "7" and days_input["min"] == "1" and days_input["max"] == "14"
    assert asoup.select_one('button[hx-delete*="/admins/"]') is None

    inv_created = _ui_call("POST", f"/api/ui/units/{enc_uid}/invites", form={})
    assert inv_created["statusCode"] == 200
    assert "Unit Admin invite created" in inv_created["body"]
    isoup = BeautifulSoup(inv_created["body"], "html.parser")
    code_el = isoup.select_one("[data-testid='unit-invite-code']")
    assert code_el is not None
    invite_code = code_el.get_text(strip=True)
    assert isoup.select_one(f"button[data-copy-value='{invite_code}']") is not None
    copy_link = isoup.select_one(f"button[data-copy-path='/accept-invite/unit/{invite_code}']")
    assert copy_link is not None and "Copy Link" in copy_link.get_text()
    assert "Copy Code" in isoup.get_text()

    bad_redeem = _ui_call(
        "POST", "/api/ui/units/invites/redeem", sub=COLLAB_SUB, form={"inviteCode": "NOTFOUND12345678"}
    )
    assert bad_redeem["statusCode"] == 422
    assert 'role="alert"' in bad_redeem["body"]

    with patch.object(
        rest_units, "redeem_unit_invite", side_effect=AppError(ErrorCode.RATE_LIMIT_EXCEEDED, "Too many attempts")
    ):
        throttled = _ui_call("POST", "/api/ui/units/invites/redeem", sub=COLLAB_SUB, form={"code": "THROTTLE12345678"})
    assert throttled["statusCode"] == 429

    with patch.object(
        rest_units,
        "redeem_unit_invite",
        side_effect=AppError(ErrorCode.ALREADY_EXISTS, "You are already a Unit Admin for this unit"),
    ):
        already_conflict = _ui_call(
            "POST", "/api/ui/units/invites/redeem", sub=COLLAB_SUB, form={"inviteCode": invite_code}
        )
    assert already_conflict["statusCode"] == 409
    assert "You are already a Unit Admin for this unit" in already_conflict["body"]

    redeemed = _ui_call("POST", "/api/ui/units/invites/redeem", sub=COLLAB_SUB, form={"inviteCode": invite_code})
    assert redeemed["statusCode"] == 200
    assert "Successfully accepted! You are now a Unit Admin." in redeemed["body"]
    rsoup = BeautifulSoup(redeemed["body"], "html.parser")
    redirect_host = rsoup.select_one("[data-auto-redirect]")
    assert redirect_host is not None
    assert redirect_host["data-auto-redirect"] == f"/units/{bare_uid}"
    assert redirect_host["data-redirect-after-ms"] == "2000"
    open_link = rsoup.select_one("a.kw-unit-callout__link")
    assert (
        open_link is not None
        and open_link["href"] == f"/units/{bare_uid}"
        and open_link["data-nav"] == f"/units/{bare_uid}"
    )
    _assert_clean_urls(redeemed["body"])

    # A third admin without an account row covers missing email/name fallbacks.
    inv2 = _ui_call("POST", f"/api/ui/units/{enc_uid}/invites", form={"expiresInDays": "5"})
    assert inv2["statusCode"] == 200
    inv2_code = BeautifulSoup(inv2["body"], "html.parser").select_one("[data-testid='unit-invite-code']")
    assert inv2_code is not None
    code2 = inv2_code.get_text(strip=True)
    redeemed2 = _ui_call("POST", "/api/ui/units/invites/redeem", sub=OTHER_SUB, form={"inviteCode": code2})
    assert redeemed2["statusCode"] == 200

    multi = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/access")
    msoup = BeautifulSoup(multi["body"], "html.parser")
    admin_revokes = msoup.select('button[hx-delete*="/admins/"]')
    assert len(admin_revokes) == 3
    assert all(b.get_text(strip=True) == "Revoke" for b in admin_revokes)
    assert msoup.select_one(f'button[hx-delete="/api/ui/units/{bare_uid}/admins/{_bare(OWNER_ID)}"]') is not None
    _assert_clean_urls(multi["body"])

    revoked_non_self = _ui_call("DELETE", f"/api/ui/units/{enc_uid}/admins/{_bare(OTHER_SUB)}")
    assert revoked_non_self["statusCode"] == 200
    assert "Unit Admin removed" in revoked_non_self["body"]
    assert BeautifulSoup(revoked_non_self["body"], "html.parser").select_one("#kw-unit-admins-heading") is not None

    self_revoke = _ui_call("DELETE", f"/api/ui/units/{enc_uid}/admins/{_enc(OWNER_ID)}")
    assert self_revoke["statusCode"] == 200
    assert self_revoke["body"] == ""
    assert self_revoke["headers"]["HX-Reswap"] == "none"
    assert "You removed your Unit Admin access." in self_revoke["headers"]["HX-Trigger"]
    assert "/units" in self_revoke["headers"]["HX-Trigger"]
    assert '"replace": true' in self_revoke["headers"]["HX-Trigger"]

    # Re-grant owner via fresh invite so 20-invite cap checks can run on an admin.
    _seed_account(OWNER_SUB, "owner@example.com")
    unit_ownerless_inv = _ui_call("POST", f"/api/ui/units/{enc_uid}/invites", sub=COLLAB_SUB, form={})
    assert unit_ownerless_inv["statusCode"] == 200
    re_code_el = BeautifulSoup(unit_ownerless_inv["body"], "html.parser").select_one("[data-testid='unit-invite-code']")
    assert re_code_el is not None
    rejoin = _ui_call(
        "POST",
        "/api/ui/units/invites/redeem",
        sub=OWNER_SUB,
        form={"inviteCode": re_code_el.get_text(strip=True)},
    )
    assert rejoin["statusCode"] == 200

    fake_invites = [{"inviteCode": f"CODE{i:012d}", "expiresAt": "2027-01-01"} for i in range(20)]
    with patch.object(
        rest_units, "list_unit_invites", return_value=rest_units.json_response({"invites": fake_invites})
    ):
        capped = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/access")
    assert capped["statusCode"] == 200
    csoup = BeautifulSoup(capped["body"], "html.parser")
    create_inv_btn = csoup.select_one("form[hx-post$='/invites'] button[type='submit']")
    assert create_inv_btn is not None and create_inv_btn.has_attr("disabled")
    assert "Maximum of 20 active invites reached. Revoke an existing invite to create a new one." in capped["body"]

    real_invite = _ui_call("POST", f"/api/ui/units/{enc_uid}/invites", sub=COLLAB_SUB, form={})
    real_code_el = BeautifulSoup(real_invite["body"], "html.parser").select_one("[data-testid='unit-invite-code']")
    assert real_code_el is not None
    real_code = real_code_el.get_text(strip=True)
    with (
        patch.object(
            rest_units,
            "get_unit",
            return_value=rest_units.json_response(
                {"unitId": unit["unitId"], "activeInviteCount": 20, "paymentMethods": []}
            ),
        ),
        patch.object(rest_units, "list_unit_invites", return_value=rest_units.json_response({"invites": []})),
    ):
        capped_meta = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/access", sub=COLLAB_SUB)
    assert capped_meta["statusCode"] == 200
    assert "Maximum of 20 active invites reached." in capped_meta["body"]

    revoked_inv = _ui_call("DELETE", f"/api/ui/units/{enc_uid}/invites/{real_code}", sub=COLLAB_SUB)
    assert revoked_inv["statusCode"] == 200
    assert "Invite revoked" in revoked_inv["body"]


def test_payments_tab_qr_preview_deactivate_inactive_qr_and_conflicts() -> None:
    unit = _seed_unit()
    enc_uid = _enc(unit["unitId"])

    added = _ui_call("POST", f"/api/ui/units/{enc_uid}/payment-methods", form={"displayName": "Venmo"})
    assert added["statusCode"] == 200
    assert "Payment method added" in added["body"]
    assert "Venmo" in added["body"]
    soup = BeautifulSoup(added["body"], "html.parser")
    assert soup.select_one("#kw-unit-detail-root") is None
    uploader = soup.select_one("kw-qr-uploader")
    assert uploader is not None
    _, pm_data = _v1_call("GET", f"/api/v1/units/{enc_uid}/payment-methods")
    custom_pm = next(pm for pm in pm_data["paymentMethods"] if not pm["isBuiltIn"])
    pm_id = custom_pm["paymentMethodId"]
    bare_uid = _bare(unit["unitId"])
    assert uploader["data-method-name"] == "Venmo"
    assert uploader["data-upload-url"] == f"/api/v1/units/{bare_uid}/payment-methods/{pm_id}/qr-upload"
    assert uploader["data-confirm-url"] == f"/api/v1/units/{bare_uid}/payment-methods/{pm_id}/qr-confirm"
    assert uploader["data-refresh-event"] == "kw:unit-detail-refresh"
    assert uploader["data-send-sha256"] == "true"
    _assert_clean_urls(added["body"])

    bad_active = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}",
        form={"expectedVersion": "1", "isActive": "invalid"},
    )
    assert bad_active["statusCode"] == 422

    renamed = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}",
        form={"expectedVersion": "1", "displayName": "Venmo Pack"},
    )
    assert renamed["statusCode"] == 200
    assert "Payment method updated" in renamed["body"] and "Venmo Pack" in renamed["body"]

    _upload_qr_for_unit_pm(unit["unitId"], pm_id)
    _, pm_after_qr = _v1_call("GET", f"/api/v1/units/{enc_uid}/payment-methods")
    pm_version = next(p for p in pm_after_qr["paymentMethods"] if p.get("paymentMethodId") == pm_id)["version"]
    active_tab = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/payments")
    asoup = BeautifulSoup(active_tab["body"], "html.parser")
    thumb_btn = asoup.select_one(f'button[data-dialog-open="kw-unit-qr-preview-dialog-{pm_id}"].kw-unit-qr-thumb-btn')
    assert thumb_btn is not None and thumb_btn.select_one("img.kw-qr-img") is not None
    assert any(
        b.get_text(strip=True) == "Preview QR"
        for b in asoup.select(f'button[data-dialog-open="kw-unit-qr-preview-dialog-{pm_id}"]')
    )
    preview_dialog = asoup.select_one(f"#kw-unit-qr-preview-dialog-{pm_id}")
    assert preview_dialog is not None
    preview_img = preview_dialog.select_one("img.kw-qr-preview-img")
    assert preview_img is not None and preview_img["src"] and preview_dialog.select_one("button[data-dialog-close]")
    deactivate_dialog = asoup.select_one(f"#kw-unit-pm-deactivate-dialog-{pm_id}")
    assert deactivate_dialog is not None
    confirm_form = deactivate_dialog.select_one("form")
    assert confirm_form is not None and confirm_form["hx-target"] == "#kw-unit-tab-panel"
    hidden_inputs = {i.get("name"): i.get("value") for i in confirm_form.select("input[type=hidden]")}
    assert hidden_inputs == {"expectedVersion": str(pm_version), "isActive": "false"}

    deactivated = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}",
        form={"expectedVersion": str(pm_version), "isActive": "false"},
    )
    assert deactivated["statusCode"] == 200
    dsoup = BeautifulSoup(deactivated["body"], "html.parser")
    assert dsoup.select_one(f"#kw-unit-pm-deactivate-dialog-{pm_id}") is None
    reactivate_form = dsoup.select_one(f'form[hx-post="/api/ui/units/{bare_uid}/payment-methods/{pm_id}"]')
    assert reactivate_form is not None and "Reactivate" in reactivate_form.get_text()
    # Inactive custom methods still render signed QR thumbnails and preview dialogs.
    assert dsoup.select_one("img.kw-unit-qr-thumb") is not None
    assert dsoup.select_one(f"#kw-unit-qr-preview-dialog-{pm_id} img.kw-qr-preview-img") is not None

    reactivated = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}",
        json_body={"expectedVersion": pm_version + 1, "isActive": True},
    )
    assert reactivated["statusCode"] == 200
    assert "Deactivate" in reactivated["body"]
    current_pm_version = pm_version + 2

    stale_update = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}",
        form={"expectedVersion": "99", "displayName": "Venmo Updated"},
    )
    assert stale_update["statusCode"] == 409
    assert stale_update["headers"]["HX-Retarget"] == "#kw-unit-tab-panel"
    assert stale_update["headers"]["HX-Reswap"] == "innerHTML"
    assert "updated elsewhere" in stale_update["body"]

    conflict_update = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}",
        form={"expectedVersion": str(current_pm_version), "displayName": "Cash"},
    )
    assert conflict_update["statusCode"] == 422

    with patch.object(
        rest_units, "update_unit_payment_method", side_effect=AppError(ErrorCode.CONFLICT, "other pm conflict")
    ):
        other_pm = _ui_call(
            "POST",
            f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}",
            form={"expectedVersion": str(current_pm_version), "displayName": "Z"},
        )
    assert other_pm["statusCode"] == 409
    assert "updated elsewhere" not in other_pm["body"]

    stale_qr_delete = _ui_call(
        "DELETE", f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}/qr", query={"expectedVersion": "99"}
    )
    assert stale_qr_delete["statusCode"] == 409
    assert stale_qr_delete["headers"]["HX-Retarget"] == "#kw-unit-tab-panel"
    assert "updated elsewhere" in stale_qr_delete["body"]

    bad_qr_delete = _ui_call(
        "DELETE", f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}/qr", query={"expectedVersion": "abc"}
    )
    assert bad_qr_delete["statusCode"] == 422

    with patch.object(rest_units, "delete_unit_qr", side_effect=AppError(ErrorCode.CONFLICT, "other qr conflict")):
        other_qr = _ui_call(
            "DELETE", f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}/qr", query={"expectedVersion": "5"}
        )
    assert other_qr["statusCode"] == 409

    removed_qr = _ui_call("DELETE", f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}/qr")
    assert removed_qr["statusCode"] == 200
    assert "QR code removed" in removed_qr["body"]
    assert "Remove QR" not in removed_qr["body"]


def _join_collab_scout(join_code: str, pid: str, sub: str = COLLAB_SUB, **extra: str) -> dict[str, Any]:
    form = {"joinCode": join_code, "profileId": pid, **extra}
    resp = _ui_call("POST", "/api/ui/units/join", sub=sub, form=form)
    assert resp["statusCode"] == 200, resp["body"]
    return resp


def test_campaigns_tab_cards_join_invite_roster_and_uc_contexts(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_catalog("CATALOG#cat-1", name="Fall Popcorn")
    _seed_profile(COLLAB_SUB, "PROFILE#s1", "Scout One")
    _seed_profile(COLLAB_SUB, "PROFILE#s2", "Scout Two")
    unit = _seed_unit()
    enc_uid = _enc(unit["unitId"])
    bare_uid = _bare(unit["unitId"])

    empty_cats = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/campaigns")
    assert empty_cats["statusCode"] == 200
    assert "No Unit Campaigns yet" in empty_cats["body"]

    status, pm = _v1_call("POST", f"/api/v1/units/{enc_uid}/payment-methods", body={"displayName": "Venmo"})
    assert status == 201
    _upload_qr_for_unit_pm(unit["unitId"], pm["paymentMethodId"])

    created_uc = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/campaigns",
        form={"campaignName": "Fall Sale", "campaignYear": "2026", "catalogId": "CATALOG#cat-1"},
    )
    assert created_uc["statusCode"] == 200
    assert "Unit Campaign created" in created_uc["body"]
    csoup = BeautifulSoup(created_uc["body"], "html.parser")
    assert csoup.select_one("#kw-unit-detail-root") is None
    assert "Fall Sale (2026)" in csoup.get_text()
    assert "Fall Popcorn · 0 sellers" in csoup.get_text()

    _, uc_list = _v1_call("GET", f"/api/v1/units/{enc_uid}/campaigns")
    uc = uc_list["campaigns"][0]
    bare_uc = _bare(uc["unitCampaignId"])
    enc_uc_id = _enc(uc["unitCampaignId"])
    join_code = uc["joinCode"]

    create_dialog = csoup.select_one("#kw-create-uc-dialog")
    assert create_dialog is not None
    create_form = create_dialog.select_one("form")
    assert create_form is not None and create_form["hx-target"] == "#kw-unit-tab-panel"
    assert csoup.select_one(f"#kw-uc-edit-dialog-{bare_uc}") is not None
    open_btn = csoup.select_one(f'button[data-nav="/units/{bare_uid}/campaigns/{bare_uc}"]')
    assert open_btn is not None and "Open Campaign" in open_btn.get_text()
    invite_btn = csoup.select_one(f'button[data-dialog-open="kw-join-invite-dialog-{bare_uc}"]')
    assert (
        invite_btn is not None and invite_btn.select_one("svg") is not None and "Join Invite" in invite_btn.get_text()
    )

    invite_dialog = csoup.select_one(f"#kw-join-invite-dialog-{bare_uc}")
    assert invite_dialog is not None
    assert invite_dialog.select_one(".kw-callout--warning") is None
    jqr = invite_dialog.select_one("kw-join-qr")
    assert jqr is not None
    assert jqr["class"] == ["kw-join-qr"]
    assert jqr["data-join-path"] == f"/join/{join_code}"
    assert jqr["data-alt"] == "Join invite QR code for Fall Sale (2026)"
    invite_url = invite_dialog.select_one("[data-testid='join-invite-url']")
    assert invite_url is not None
    assert invite_url.get("data-origin-path") == f"/join/{join_code}"
    assert invite_url.get_text(strip=True) == f"/join/{join_code}"
    assert invite_dialog.select_one(f'button[data-copy-path="/join/{join_code}"]') is not None
    assert invite_dialog.select_one(f'button[data-copy-value="{join_code}"]') is not None
    _assert_clean_urls(created_uc["body"])

    # Roster removal from Unit Detail: expectedVersion and idempotencyKey forwarded, ACTIVE and REMOVED rows shown.
    _join_collab_scout(join_code, _bare("PROFILE#s1"), idempotencyKey="j1")
    uc_detail_active = _ui_call("GET", f"/api/ui/units/{bare_uid}/campaigns/{bare_uc}")["body"]
    active_rm_btn = BeautifulSoup(uc_detail_active, "html.parser").select_one('button[hx-delete*="expectedVersion=1"]')
    assert active_rm_btn is not None and _bare("PROFILE#s1") in active_rm_btn["hx-delete"]
    _assert_clean_urls(uc_detail_active)
    one_seller_tab = _ui_call("GET", f"/api/ui/units/{enc_uid}/tab/campaigns")
    assert "Fall Popcorn · 1 seller" in one_seller_tab["body"]

    with patch.object(
        rest_units,
        "remove_unit_campaign_member",
        side_effect=AppError(
            ErrorCode.CONFLICT,
            "Cannot remove membership while this Scout has active Show & Sell shift signups in this Unit Campaign.",
            details={"subcode": "ACTIVE_SHOW_AND_SELL_SIGNUPS"},
        ),
    ) as mock_rm:
        blocked = _ui_call(
            "DELETE",
            f"/api/ui/units/{bare_uid}/campaigns/{bare_uc}/members/{_bare('PROFILE#s1')}",
            query={"expectedVersion": "1", "context": "unit_campaigns", "idempotencyKey": "rm-idem-1"},
        )
    assert blocked["statusCode"] == 409
    assert "active Show & Sell shift signups" in BeautifulSoup(blocked["body"], "html.parser").get_text()
    assert BeautifulSoup(blocked["body"], "html.parser").select_one('div[role="alert"]') is not None
    sent_body = mock_rm.call_args.args[0].json_body
    assert sent_body == {"expectedVersion": 1, "idempotencyKey": "rm-idem-1"}
    _assert_table_wrappers_focusable(_ui_call("GET", f"/api/ui/units/{enc_uid}/tab/campaigns")["body"])

    # Non-CONFLICT AppError from Unit Detail removal propagates normally.
    with patch.object(
        rest_units, "remove_unit_campaign_member", side_effect=AppError(ErrorCode.NOT_FOUND, "no member")
    ):
        nf_rm = _ui_call(
            "DELETE",
            f"/api/ui/units/{bare_uid}/campaigns/{bare_uc}/members/{_bare('PROFILE#s1')}",
            query={"expectedVersion": "1", "context": "unit_campaigns"},
        )
    assert nf_rm["statusCode"] == 404

    removed = _ui_call(
        "DELETE",
        f"/api/ui/units/{bare_uid}/campaigns/{bare_uc}/members/{_bare('PROFILE#s1')}",
        query={"expectedVersion": "1", "context": "unit_campaigns"},
        headers={"HX-Target": "kw-unit-tab-panel"},
    )
    assert removed["statusCode"] == 200
    assert "Scout removed from roster" in removed["body"]
    assert "Removed" in removed["body"]
    assert BeautifulSoup(removed["body"], "html.parser").select_one("#kw-unit-detail-root") is None

    # Stale expectedVersion after prior removal returns a 409 inline conflict alert on unit detail.
    stale_rm = _ui_call(
        "DELETE",
        f"/api/ui/units/{bare_uid}/campaigns/{bare_uc}/members/{_bare('PROFILE#s1')}",
        query={"expectedVersion": "1", "context": "unit_campaigns"},
    )
    assert stale_rm["statusCode"] == 409
    assert 'role="alert"' in stale_rm["body"]

    # CONFLICT on Unit Campaign Detail context re-raises via router handling.
    with patch.object(
        rest_units, "remove_unit_campaign_member", side_effect=AppError(ErrorCode.CONFLICT, "uc detail conflict")
    ):
        uc_ctx_conflict = _ui_call(
            "DELETE",
            f"/api/ui/units/{bare_uid}/campaigns/{bare_uc}/members/{_bare('PROFILE#s1')}",
            query={"expectedVersion": "2"},
        )
    assert uc_ctx_conflict["statusCode"] == 409
    assert "uc detail conflict" in uc_ctx_conflict["body"]

    # Successful removal from Unit Campaign Detail returns campaign_detail partial with OOB header.
    _join_collab_scout(join_code, _bare("PROFILE#s2"), idempotencyKey="j2")
    removed_uc_detail = _ui_call(
        "DELETE",
        f"/api/ui/units/{bare_uid}/campaigns/{bare_uc}/members/{_bare('PROFILE#s2')}",
        query={"expectedVersion": "1"},
        headers={"HX-Target": "kw-uc-tab-panel"},
    )
    assert removed_uc_detail["statusCode"] == 200
    ruc_soup = BeautifulSoup(removed_uc_detail["body"], "html.parser")
    assert ruc_soup.select_one("#kw-uc-shell-header[hx-swap-oob='outerHTML']") is not None
    remove_btn_html = ruc_soup.select_one(f'button[hx-delete*="/members/{_bare("PROFILE#s1")}"]')
    assert remove_btn_html is None  # s1 was already removed earlier

    # Update UC from Unit Detail via context field, HX-Target header, and query expectedVersion.
    toggled = _ui_call(
        "POST",
        f"/api/ui/units/{bare_uid}/campaigns/{bare_uc}",
        form={"context": "unit_campaigns", "expectedVersion": "1", "isActive": "false"},
        headers={"HX-Target": "kw-unit-tab-panel"},
    )
    assert toggled["statusCode"] == 200
    assert BeautifulSoup(toggled["body"], "html.parser").select_one("#kw-unit-detail-root") is None
    tsoup = BeautifulSoup(toggled["body"], "html.parser")
    assert tsoup.select_one("#kw-uc-shell-header") is None
    assert "Inactive" in tsoup.get_text()
    assert tsoup.select_one(f"#kw-join-invite-dialog-{bare_uc} .kw-callout--warning") is not None
    assert "Activate" in tsoup.get_text()
    _assert_clean_urls(toggled["body"])

    # Unit Detail via HX-Target header only (no context form field) and expectedVersion from query.
    toggled_hdr = _ui_call(
        "POST",
        f"/api/ui/units/{bare_uid}/campaigns/{bare_uc}",
        form={"isActive": "true"},
        query={"expectedVersion": "2", "idempotencyKey": "uc-idem-1"},
        headers={"HX-Target": "kw-unit-tab-panel"},
    )
    assert toggled_hdr["statusCode"] == 200
    assert "Active" in toggled_hdr["body"]

    stale_uc_unit_detail = _ui_call(
        "POST",
        f"/api/ui/units/{bare_uid}/campaigns/{bare_uc}",
        form={"expectedVersion": "99", "campaignName": "Stale", "context": "unit_campaigns"},
    )
    assert stale_uc_unit_detail["statusCode"] == 409
    assert stale_uc_unit_detail["headers"]["HX-Retarget"] == "#kw-unit-tab-panel"
    assert "This Unit Campaign was updated elsewhere" in stale_uc_unit_detail["body"]

    # UC update from Unit Campaign Detail keeps _campaign_detail_html and UC retarget.
    uc_updated = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}",
        form={"expectedVersion": "3", "campaignName": "Fall Sale Revised", "campaignYear": "2027", "isActive": "false"},
    )
    assert uc_updated["statusCode"] == 200
    upd_soup = BeautifulSoup(uc_updated["body"], "html.parser")
    oob_header = upd_soup.select_one("#kw-uc-shell-header")
    assert oob_header is not None and oob_header.get("hx-swap-oob") == "outerHTML"
    assert "Fall Sale Revised 2027" in oob_header.get_text()

    stale_uc = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}",
        form={"expectedVersion": "99", "campaignName": "Stale"},
    )
    assert stale_uc["statusCode"] == 409
    assert stale_uc["headers"]["HX-Retarget"] == "#kw-uc-tab-panel"
    assert BeautifulSoup(stale_uc["body"], "html.parser").select_one("#kw-uc-shell-header") is not None

    with patch.object(rest_units, "update_unit_campaign", side_effect=AppError(ErrorCode.CONFLICT, "other uc")):
        other_uc_conflict = _ui_call(
            "POST",
            f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}",
            form={"expectedVersion": "4", "campaignName": "X"},
        )
    assert other_uc_conflict["statusCode"] == 409

    recorder = DynamoDbAndS3CallRecorder(monkeypatch)
    recorder.attach()
    scoped_detail = _ui_call("GET", f"/api/ui/units/{enc_uid}", query={"tab": "campaigns"})
    assert scoped_detail["statusCode"] == 200
    assert_within_role_scope("lambda_unit_ops_execution", recorder, allowed_s3_prefixes=("payment-qr-codes/units/",))


def test_unit_campaign_shell_tabs_clamping_and_clean_links() -> None:
    from src.utils.jinja import render_template

    _seed_catalog("CATALOG#cat-shell", name="Shell Popcorn")
    unit = _seed_unit(unit_number=88, city="Boulder", display_name="Pack 88 Boulder")
    enc_uid = _enc(unit["unitId"])
    status, uc = _v1_call(
        "POST",
        f"/api/v1/units/{enc_uid}/campaigns",
        body={"campaignName": "Fall Shell", "campaignYear": 2026, "catalogId": "CATALOG#cat-shell"},
    )
    assert status == 201
    enc_uc_id = _enc(uc["unitCampaignId"])
    bare_uid, bare_uc = _bare(unit["unitId"]), _bare(uc["unitCampaignId"])

    assert _ui_call("GET", f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/shell", sub=OTHER_SUB)["statusCode"] == 404

    expected_tabs = [
        ("stock", "Stock"),
        ("show-sells", "Show & Sells"),
        ("custody", "Scout Custody"),
        ("orders", "Order Fulfillment"),
        ("credits", "Scout Credits"),
        ("movements", "Movement History"),
    ]
    for query, expected_tab in (
        ({}, "stock"),
        ({"tab": "stock"}, "stock"),
        ({"tab": "show-sells"}, "show-sells"),
        ({"tab": "custody"}, "custody"),
        ({"tab": "orders"}, "orders"),
        ({"tab": "credits"}, "credits"),
        ({"tab": "movements"}, "movements"),
        ({"tab": "overview"}, "stock"),
        ({"tab": "bogus"}, "stock"),
        ({"tab": "we-owe"}, "we-owe"),
    ):
        resp = _ui_call("GET", f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/shell", query=query)
        assert resp["statusCode"] == 200
        assert resp["headers"]["Cache-Control"] == "no-store"
        soup = BeautifulSoup(resp["body"], "html.parser")
        shell_root = soup.select_one(".kw-unit-page")
        assert shell_root is not None
        assert shell_root["data-kw-shell-key"] == f"{unit['unitId']}|{uc['unitCampaignId']}"
        header = soup.select_one("#kw-uc-shell-header")
        assert header is not None and header.get("hx-swap-oob") is None
        crumb_links = header.select(".kw-breadcrumbs__link")
        assert [b.get_text(strip=True) for b in crumb_links] == ["Units", "Pack 88 Boulder"]
        assert crumb_links[0]["data-nav"] == "/units"
        assert crumb_links[1]["data-nav"] == f"/units/{bare_uid}"
        assert header.select_one(".kw-breadcrumbs__current").get_text(strip=True) == "Fall Shell 2026"
        h1 = header.select_one("h1.kw-page-header__title")
        assert h1 is not None and h1.get_text(strip=True) == "Fall Shell 2026"
        assert header.select_one(".kw-page-header__subtitle").get_text(strip=True) == "Pack 88 Boulder"
        back = header.select_one("button.kw-page-header__back")
        assert back is not None
        assert back["data-nav"] == f"/units/{bare_uid}/campaigns"
        assert back["aria-label"] == "Back to unit"
        assert back.get_text(strip=True) == "Back"

        actions = header.select(".kw-page-header__actions > *")
        assert len(actions) == 3
        assert "kw-badge-tag" in (actions[0].get("class") or [])
        assert "kw-chip" not in (actions[0].get("class") or [])
        assert actions[0].get_text(strip=True) == "Physical Stock"
        assert actions[1].get("data-dialog-open") == f"kw-join-invite-dialog-{bare_uc}"
        assert actions[1].get_text(strip=True) == "Join Invite"
        assert actions[1].select_one("svg") is not None
        assert actions[2].get("data-testid") == "open-unit-campaign-reports-button"
        assert actions[2].get("data-nav") == f"/campaign-reports/unit/{bare_uid}/{bare_uc}"
        assert actions[2].get_text(strip=True) == "Open Reports"

        dialog = soup.select_one(f"dialog#kw-join-invite-dialog-{bare_uc}")
        assert dialog is not None
        assert dialog.select_one("kw-join-qr")["data-join-path"] == f"/join/{uc['joinCode']}"
        assert f"/join/{uc['joinCode']}" in dialog.get_text()

        tablist = soup.select_one("#kw-uc-tablist")
        assert tablist is not None and "kw-tabs-scrollable" in tablist.get("class")
        assert tablist.get("hx-swap-oob") is None
        tabs = tablist.select("button[role='tab']")
        want_tabs = list(expected_tabs)
        if expected_tab == "we-owe":
            want_tabs.append(("we-owe", "We Owe"))
        assert [t["data-kw-tab"] for t in tabs] == [k for k, _ in want_tabs]
        assert [t.get_text(strip=True) for t in tabs] == [label for _, label in want_tabs]
        assert [t["id"] for t in tabs] == [f"kw-uc-tab-{key}" for key, _ in want_tabs]
        for t, (key, _label) in zip(tabs, want_tabs, strict=True):
            assert t["data-nav"] == f"/units/{bare_uid}/campaigns/{bare_uc}/{key}"
            assert "hx-get" not in t and "hx-push-url" not in t
            assert t["aria-controls"] == "kw-uc-tab-panel"
            assert t.select_one("svg") is not None
        assert sum(1 for t in tabs if t["aria-selected"] == "true") == 1
        assert soup.select_one("#kw-uc-tab-panel") is not None
        panel = soup.select_one("#kw-uc-tab-panel")
        assert panel["aria-labelledby"] == f"kw-uc-tab-{expected_tab}"
        assert panel.has_attr("data-kw-unit-campaign-panel")
        _assert_clean_urls(resp["body"])

    for path in (f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}", "/api/ui/units/join"):
        html_resp = _ui_call("GET", path)
        assert html_resp["statusCode"] == 200
        _assert_table_wrappers_focusable(html_resp["body"])
        _assert_clean_urls(html_resp["body"])

    detail_html = render_template(
        "units/campaign_detail.html",
        unit={"unitId": unit["unitId"], "displayName": "Pack 88 Boulder"},
        campaign={
            "unitCampaignId": uc["unitCampaignId"],
            "campaignName": "Fall Shell",
            "campaignYear": 2026,
            "joinCode": uc["joinCode"],
            "isActive": True,
            "version": 1,
        },
        members=[
            {"profileId": "PROFILE#s1", "sellerName": "Scout One", "status": "ACTIVE", "joinedAt": "", "version": 2}
        ],
        builtin_payment_methods=[],
        active_custom_payment_methods=[{"displayName": "Venmo", "qrCodeUrl": "", "isActive": True}],
        campaign_error=None,
        format_date=lambda _v: "",
        include_oob_header=False,
    )
    assert len(BeautifulSoup(detail_html, "html.parser").select(".kw-table-wrap")) == 2
    _assert_clean_urls(detail_html)

    join_html = render_template(
        "units/join.html",
        memberships=[
            {
                "sellerName": "Scout One",
                "unitDisplayName": "Pack 88",
                "campaignName": "Fall Shell",
                "campaignYear": 2026,
                "status": "ACTIVE",
                "joinedAt": "",
            }
        ],
        initial_code="",
        preview=None,
        preview_error=None,
        joined_membership=None,
        format_date=lambda _v: "",
    )
    assert len(BeautifulSoup(join_html, "html.parser").select(".kw-table-wrap")) == 1

    status, _ = _v1_call(
        "PATCH",
        f"/api/v1/units/{enc_uid}/campaigns/{enc_uc_id}",
        body={"expectedVersion": 1, "isActive": False},
    )
    assert status == 200
    inactive_resp = _ui_call("GET", f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/shell")
    assert (
        "Inactive" in BeautifulSoup(inactive_resp["body"], "html.parser").select_one("#kw-uc-shell-header").get_text()
    )


def test_unit_campaign_shell_we_owe_tab_and_council_basis() -> None:
    from src.utils.dynamodb import tables

    _seed_catalog("CATALOG#cat-we-owe-shell", name="We Owe Shell Cat")
    unit = _seed_unit(unit_number=89, city="Boulder", display_name="Pack 89 Boulder")
    enc_uid = _enc(unit["unitId"])
    status, uc = _v1_call(
        "POST",
        f"/api/v1/units/{enc_uid}/campaigns",
        body={"campaignName": "We Owe Shell", "campaignYear": 2026, "catalogId": "CATALOG#cat-we-owe-shell"},
    )
    assert status == 201
    enc_uc_id = _enc(uc["unitCampaignId"])
    bare_uid, bare_uc = _bare(unit["unitId"]), _bare(uc["unitCampaignId"])

    plain = BeautifulSoup(
        _ui_call("GET", f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/shell")["body"], "html.parser"
    )
    assert plain.select_one("#kw-uc-tab-we-owe") is None
    assert len(plain.select("#kw-uc-tablist button[role='tab']")) == 6

    # AFTER_ASSIGNMENTS basis label on the soft badge tag.
    meta = tables.units.get_item(Key={"pk": unit["unitId"], "sk": "METADATA"})["Item"]
    meta["councilNeedBasis"] = "AFTER_ASSIGNMENTS"
    tables.units.put_item(Item=meta)
    resp_basis = _ui_call("GET", f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/shell", query={"tab": "stock"})
    bsoup = BeautifulSoup(resp_basis["body"], "html.parser")
    assert bsoup.select_one("#kw-uc-shell-header .kw-badge-tag").get_text(strip=True) == "After Assignments"
    assert bsoup.select_one("#kw-uc-shell-header .kw-page-header__actions .kw-chip") is None
    assert bsoup.select_one("#kw-uc-tab-we-owe") is None

    # Seed an event with weOweEnabled=True in the ledger so the 7th tab appears.
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": uc["unitCampaignId"],
            "sk": "EVENT#ss-we-owe-1",
            "showAndSellId": "EVENT#ss-we-owe-1",
            "weOweEnabled": True,
        }
    )
    resp_wo = _ui_call("GET", f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/shell", query={"tab": "show-sells"})
    we_owe_soup = BeautifulSoup(resp_wo["body"], "html.parser")
    tabs = we_owe_soup.select("#kw-uc-tablist button[role='tab']")
    assert len(tabs) == 7
    assert tabs[-1]["id"] == "kw-uc-tab-we-owe"
    assert tabs[-1]["data-kw-tab"] == "we-owe"
    assert tabs[-1].get_text(strip=True) == "We Owe"
    assert tabs[-1]["data-nav"] == f"/units/{bare_uid}/campaigns/{bare_uc}/we-owe"
    assert tabs[-1]["aria-selected"] == "false"
    _assert_clean_urls(resp_wo["body"])


def test_unit_campaign_scout_credits_populated_empty_and_auth() -> None:
    from src.utils.dynamodb import tables

    _seed_catalog("CATALOG#cat-credits-ui", name="Credits Cat")
    unit = _seed_unit(unit_number=90, city="Boulder", display_name="Pack 90 Credits")
    enc_uid = _enc(unit["unitId"])
    status, uc = _v1_call(
        "POST",
        f"/api/v1/units/{enc_uid}/campaigns",
        body={"campaignName": "Credits Sale", "campaignYear": 2026, "catalogId": "CATALOG#cat-credits-ui"},
    )
    assert status == 201
    uc_pk = uc["unitCampaignId"]
    enc_uc_id = _enc(uc_pk)
    credits_url = f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/credits"

    empty_resp = _ui_call("GET", credits_url)
    assert empty_resp["statusCode"] == 200
    assert empty_resp["headers"]["Cache-Control"] == "no-store"
    esoup = BeautifulSoup(empty_resp["body"], "html.parser")
    empty_p = esoup.select_one('[data-testid="scout-credits-panel"] > p.kw-text-muted')
    assert empty_p is not None and "No approved Show & Sell credits yet." in empty_p.get_text()
    assert esoup.select_one(".kw-credits-footer") is None
    assert esoup.select_one('[role="alert"], .kw-callout') is None
    assert "EVENT#" not in empty_resp["body"]
    _assert_clean_urls(empty_resp["body"])

    ledger_table = tables.unit_campaign_ledger
    p1, p2 = "PROFILE#credit-scout-a", "PROFILE#credit-scout-b"
    tables.units.put_item(
        Item={
            "pk": uc_pk,
            "sk": f"MEMBER#{p1}",
            "unitCampaignId": uc_pk,
            "profileId": p1,
            "sellerName": "Alice Scout",
        }
    )
    tables.units.put_item(
        Item={
            "pk": uc_pk,
            "sk": f"MEMBER#{p2}",
            "unitCampaignId": uc_pk,
            "profileId": p2,
            "sellerName": "Bob Scout",
        }
    )
    ledger_table.put_item(
        Item={
            "pk": uc_pk,
            "sk": "EVENT#ss-credit-1",
            "showAndSellId": "EVENT#ss-credit-1",
            "locationName": "Downtown Market",
            "startAt": "2026-10-10T14:00:00Z",
        }
    )
    ledger_table.put_item(
        Item={
            "pk": uc_pk,
            "sk": "EVENT#ss-credit-2",
            "showAndSellId": "EVENT#ss-credit-2",
            "locationName": "Library Kiosk",
            "startAt": "2026-10-11T15:00:00Z",
        }
    )
    ledger_table.put_item(
        Item={
            "pk": uc_pk,
            "sk": f"CREDIT_SUMMARY#{p1}",
            "profileId": p1,
            "campaignId": "CAMPAIGN#c-credits",
            "approvedAmountCents": 2500,
            "byShowAndSellId": {
                "EVENT#ss-credit-1": {"actualMinutes": 60, "amountCents": 1000},
                "EVENT#ss-credit-2": {"actualMinutes": 45, "amountCents": 1500},
            },
        }
    )
    ledger_table.put_item(
        Item={
            "pk": uc_pk,
            "sk": f"CREDIT_SUMMARY#{p2}",
            "profileId": p2,
            "campaignId": "CAMPAIGN#c-credits",
            "approvedAmountCents": 500,
            "byShowAndSellId": {
                "EVENT#ss-credit-1": {"actualMinutes": 30, "amountCents": 500},
            },
        }
    )

    full = _ui_call("GET", credits_url)
    assert full["statusCode"] == 200
    fsoup = BeautifulSoup(full["body"], "html.parser")
    heading_el = fsoup.select_one("section.kw-stack > h2#kw-scout-credits-heading")
    assert heading_el is not None and heading_el.get_text(strip=True) == "Scout Credits"
    cards = fsoup.select('[data-testid="scout-credits-panel"] section.kw-paper')
    assert len(cards) == 2
    # Sorted by sellerName casefold: Alice Scout, then Bob Scout.
    a_text = cards[0].select_one("h2").get_text(strip=True)
    assert a_text == "Alice Scout"
    assert cards[0].select_one("h2").get("id") == "kw-scout-credit-credit-scout-a"
    badges_a = [c.get_text(strip=True) for c in cards[0].select(".kw-badge-tag")]
    assert badges_a == ["$25.00", "2 credit events"]
    assert cards[0].select(".kw-chip") == []
    rows_a = [li.get_text(strip=True) for li in cards[0].select(".kw-credits-event-list li")]
    assert rows_a == [
        "Downtown Market (Oct 10, 2026) · 60 min · $10.00",
        "Library Kiosk (Oct 11, 2026) · 45 min · $15.00",
    ]
    assert cards[1].select_one("h2").get_text(strip=True) == "Bob Scout"
    badges_b = [c.get_text(strip=True) for c in cards[1].select(".kw-badge-tag")]
    assert badges_b == ["$5.00", "1 credit event"]
    rows_b = [li.get_text(strip=True) for li in cards[1].select(".kw-credits-event-list li")]
    assert rows_b == ["Downtown Market (Oct 10, 2026) · 30 min"]
    footer = fsoup.select_one(".kw-credits-footer")
    assert footer is not None and footer.get_text(strip=True) == "Total approved Show & Sell credit: $30.00"
    assert "EVENT#" not in full["body"]
    _assert_clean_urls(full["body"])

    # Cross-Unit / non-admin callers get 404 from get_unit_campaign_credits.
    other_unit = _seed_unit(unit_number=91, city="Boulder", display_name="Other Unit")
    cross = _ui_call("GET", f"/api/ui/units/{_enc(other_unit['unitId'])}/campaigns/{enc_uc_id}/credits")
    assert cross["statusCode"] == 404
    assert _ui_call("GET", credits_url, sub=OTHER_SUB)["statusCode"] == 404


def test_one_click_join_embedded_preview_and_idempotency() -> None:
    _seed_catalog("CATALOG#cat-join", name="Spring Popcorn")
    _seed_profile(OWNER_SUB, "PROFILE#own-1", "Owner Scout")
    _seed_profile(OWNER_SUB, "PROFILE#shared-1", "Shared Scout")
    _shares().put_item(
        Item={
            "profileId": "PROFILE#shared-1",
            "targetAccountId": COLLAB_ID,
            "ownerAccountId": OWNER_ID,
            "permissions": ["WRITE"],
        }
    )

    unit = _seed_unit(unit_number=64, display_name="Pack 64 Join")
    enc_uid = _enc(unit["unitId"])
    status, uc = _v1_call(
        "POST",
        f"/api/v1/units/{enc_uid}/campaigns",
        body={"campaignName": "Spring Sale", "campaignYear": 2027, "catalogId": "CATALOG#cat-join"},
    )
    assert status == 201
    join_code = uc["joinCode"]

    # Collaborator owns one shared profile and has one owned profile of their own.
    _seed_profile(COLLAB_SUB, "PROFILE#c-own", "Collab Scout")
    preview = _ui_call("GET", "/api/ui/units/join/preview", sub=COLLAB_SUB, query={"joinCode": join_code})
    assert preview["statusCode"] == 200
    psoup = BeautifulSoup(preview["body"], "html.parser")
    assert psoup.select_one('select[name="campaignId"]') is None
    assert "Scout Campaign (optional)" not in preview["body"]
    profile_select = psoup.select_one('select[name="profileId"]')
    assert profile_select is not None
    option_texts = [o.get_text(strip=True) for o in profile_select.select("option")]
    assert "Collab Scout (Owner)" in option_texts
    assert "Shared Scout (Shared)" in option_texts
    # First option is the Owner profile sorted by sellerName ("Collab Scout" < "Shared Scout").
    assert option_texts[0] == "Collab Scout (Owner)"
    form = psoup.select_one("form[data-join-submit-form]")
    assert form is not None
    assert form["hx-target"] == "#kw-main-content"
    join_btn = form.select_one('button[type="submit"]')
    assert join_btn is not None and join_btn.get_text(strip=True) == "Join Campaign"
    assert len(form.select('button[type="submit"]')) == 1
    hidden = {i.get("name"): i.get("value") for i in form.select('input[type="hidden"]')}
    assert hidden["joinCode"] == join_code
    assert hidden["idempotencyKey"] and len(hidden["idempotencyKey"]) >= 16
    assert "embedded" not in hidden
    # profileId option values use url_id (no PROFILE# prefix).
    assert all("#" not in o.get("value", "") for o in profile_select.select("option"))
    _assert_clean_urls(preview["body"])

    # Embedded preview targets the accept-invite slot and carries hidden embedded + idempotencyKey.
    emb_preview = _ui_call(
        "GET", "/api/ui/units/join/preview", sub=COLLAB_SUB, query={"code": join_code, "embedded": "true"}
    )
    esoup = BeautifulSoup(emb_preview["body"], "html.parser")
    eform = esoup.select_one("form[data-join-submit-form]")
    assert eform is not None and eform["hx-target"] == "#kw-accept-invite-join-slot"
    ehidden = {i.get("name"): i.get("value") for i in eform.select('input[type="hidden"]')}
    assert ehidden.get("embedded") == "1" and ehidden.get("idempotencyKey")

    # Full /join page: non-embedded has header and memberships; embedded omits both.
    full_page = _ui_call("GET", "/api/ui/units/join", sub=COLLAB_SUB, query={"code": join_code})
    assert full_page["statusCode"] == 200
    fsoup = BeautifulSoup(full_page["body"], "html.parser")
    assert fsoup.select_one(".kw-page-header-card") is not None
    assert fsoup.select_one("#kw-join-memberships-heading") is not None
    assert fsoup.select_one("#kw-join-preview form[data-join-submit-form]") is not None

    via_join_code = _ui_call("GET", "/api/ui/units/join", sub=COLLAB_SUB, query={"joinCode": join_code})
    assert BeautifulSoup(via_join_code["body"], "html.parser").select_one("#kw-join-preview form") is not None

    embedded_page = _ui_call("GET", "/api/ui/units/join", sub=COLLAB_SUB, query={"embedded": "1"})
    assert embedded_page["statusCode"] == 200
    bpsoup = BeautifulSoup(embedded_page["body"], "html.parser")
    assert bpsoup.select_one(".kw-page-header-card") is None
    assert bpsoup.select_one("#kw-join-memberships-heading") is None
    lookup_embedded = bpsoup.select_one('input[type="hidden"][name="embedded"]')
    assert lookup_embedded is not None and lookup_embedded.get("value") == "1"

    embedded_prefilled = _ui_call(
        "GET", "/api/ui/units/join", sub=COLLAB_SUB, query={"embedded": "1", "code": join_code}
    )
    assert (
        BeautifulSoup(embedded_prefilled["body"], "html.parser").select_one(
            'form[data-join-submit-form][hx-target="#kw-accept-invite-join-slot"]'
        )
        is not None
    )

    bad_initial = _ui_call("GET", "/api/ui/units/join", sub=COLLAB_SUB, query={"code": "bad!"})
    assert bad_initial["statusCode"] == 200
    assert 'role="alert"' in bad_initial["body"]
    with patch.object(rest_units, "get_join_preview", side_effect=AppError(ErrorCode.FORBIDDEN, "denied")):
        err_initial = _ui_call("GET", "/api/ui/units/join", sub=COLLAB_SUB, query={"code": join_code})
    assert err_initial["statusCode"] == 403

    preview_none = _ui_call("GET", "/api/ui/units/join/preview", sub=OTHER_SUB, query={"joinCode": join_code})
    assert preview_none["statusCode"] == 200
    assert "Go to My Scouts" in preview_none["body"]
    assert BeautifulSoup(preview_none["body"], "html.parser").select_one('select[name="profileId"]') is None
    preview_missing = _ui_call("GET", "/api/ui/units/join/preview", sub=COLLAB_SUB, query={"joinCode": "ZZZZ2345"})
    assert preview_missing["statusCode"] == 404
    preview_invalid = _ui_call("GET", "/api/ui/units/join/preview", sub=COLLAB_SUB, query={"joinCode": "bad!"})
    assert preview_invalid["statusCode"] == 422

    # One-Click POST without campaignId and with idempotencyKey; repeated same key replays cleanly.
    first_join = _ui_call(
        "POST",
        "/api/ui/units/join",
        sub=COLLAB_SUB,
        form={
            "joinCode": join_code,
            "profileId": _bare("PROFILE#c-own"),
            "idempotencyKey": "oneclick-idem-1",
        },
    )
    assert first_join["statusCode"] == 200
    assert "Successfully joined Spring Sale!" in first_join["body"]
    view_scouts = BeautifulSoup(first_join["body"], "html.parser").select_one('a[data-nav="/scouts"]')
    assert view_scouts is not None and view_scouts.get_text(strip=True) == "View My Scouts"
    assert "Current Memberships" in first_join["body"]
    assert BeautifulSoup(first_join["body"], "html.parser").select_one("form[data-join-submit-form]") is None

    replay_join = _ui_call(
        "POST",
        "/api/ui/units/join",
        sub=COLLAB_SUB,
        form={
            "joinCode": join_code,
            "profileId": _bare("PROFILE#c-own"),
            "idempotencyKey": "oneclick-idem-1",
        },
    )
    assert replay_join["statusCode"] == 200
    assert "Successfully joined Spring Sale!" in replay_join["body"]

    # Embedded POST via query param embedded=1 omits header/memberships and targets slot.
    emb_join = _ui_call(
        "POST",
        "/api/ui/units/join",
        sub=COLLAB_SUB,
        form={"joinCode": join_code, "profileId": _bare("PROFILE#shared-1"), "idempotencyKey": "oneclick-idem-2"},
        query={"embedded": "1"},
    )
    assert emb_join["statusCode"] == 200
    ejsoup = BeautifulSoup(emb_join["body"], "html.parser")
    assert ejsoup.select_one(".kw-page-header-card") is None
    assert ejsoup.select_one("#kw-join-memberships-heading") is None
    assert "Successfully joined Spring Sale!" in emb_join["body"]

    # Joining again with a new idempotency key and no campaignId raises conflict (already a member).
    conflict_again = _ui_call(
        "POST",
        "/api/ui/units/join",
        sub=COLLAB_SUB,
        form={"joinCode": join_code, "profileId": _bare("PROFILE#c-own"), "idempotencyKey": "oneclick-idem-3"},
    )
    assert conflict_again["statusCode"] == 409
    assert 'role="alert"' in conflict_again["body"]


def _assert_mobile_stack_tables(html_text: str, expected_row_labels: list[list[str]]) -> None:
    soup = BeautifulSoup(html_text, "html.parser")
    tables = soup.select("table.kw-table--stack-mobile")
    assert len(tables) == len(expected_row_labels)
    for table, expected in zip(tables, expected_row_labels, strict=True):
        for tr in table.select("tbody tr"):
            assert [td.get("data-label") for td in tr.select("td")] == expected


def test_units_templates_polish_contracts() -> None:
    from src.utils.jinja import render_template

    tz_values = [
        "America/New_York",
        "America/Chicago",
        "America/Denver",
        "America/Phoenix",
        "America/Los_Angeles",
        "America/Anchorage",
        "Pacific/Honolulu",
        "America/Puerto_Rico",
        "UTC",
    ]
    unit = {
        "unitId": "UNIT#u-polish",
        "unitType": "Pack",
        "unitNumber": 42,
        "city": "Boulder",
        "state": "CO",
        "displayName": "Pack 42 Polish",
        "timezone": "America/Denver",
        "version": 1,
        "activeInviteCount": 0,
        "splitDefault": "EQUAL",
        "councilNeedBasis": "PHYSICAL_STOCK",
        "duplicateMetadataWarning": False,
    }

    access_html = render_template(
        "units/_access_tab.html",
        unit=unit,
        admins=[
            {
                "accountId": "ACCOUNT#caller",
                "email": "ada@example.com",
                "givenName": "Ada",
                "familyName": "Lovelace",
                "role": "UNIT_ADMIN",
                "createdAt": "2026-01-01T00:00:00Z",
            },
            {
                "accountId": "ACCOUNT#other",
                "email": "other@example.com",
                "givenName": "",
                "familyName": "",
                "role": "CO_LEADER",
                "createdAt": "2026-01-02T00:00:00Z",
            },
        ],
        admin_count=2,
        invites=[
            {"inviteCode": "INV123", "expiresAt": "2026-02-01T00:00:00Z"},
        ],
        caller_account_id="ACCOUNT#caller",
        format_date=lambda v: str(v or "")[:10],
        new_invite_code=None,
    )
    asoup = BeautifulSoup(access_html, "html.parser")
    admin_rows = asoup.select("table")[0].select("tbody tr")
    first_cells = admin_rows[0].select("td")
    assert "Ada Lovelace" in first_cells[0].select_one(".kw-body2").get_text(" ", strip=True)
    assert "(You)" in first_cells[0].select_one(".kw-body2").get_text()
    assert first_cells[0].select_one("div.kw-caption.kw-text-muted").get_text(strip=True) == "ada@example.com"
    assert first_cells[1].select_one(".kw-chip").get_text(strip=True) == "Unit Admin"
    second_cells = admin_rows[1].select("td")
    assert "other@example.com" in second_cells[0].select_one(".kw-body2").get_text()
    assert second_cells[1].select_one(".kw-chip").get_text(strip=True) == "Co Leader"
    for t in asoup.select("table"):
        for td in t.select("td"):
            assert td.get("data-label")
        assert all("kw-td--actions" in (td.get("class") or []) for td in t.select('td[data-label^="Action"]'))

    uc = {
        "unitCampaignId": "UC#uc-polish",
        "campaignName": "Fall Polish",
        "campaignYear": 2026,
        "isActive": True,
        "catalogName": "Popcorn",
        "activeSellerCount": 2,
        "joinCode": "AB12CD34",
        "version": 1,
        "members": [
            {
                "profileId": "PROFILE#p1",
                "sellerName": "Scout One",
                "status": "ACTIVE",
                "joinedAt": "2026-01-01",
                "version": 1,
            },
            {
                "profileId": "PROFILE#p2",
                "sellerName": "Scout Two",
                "status": "REMOVED",
                "joinedAt": "2026-01-02",
                "version": 2,
            },
        ],
    }
    camps_html = render_template(
        "units/_campaigns_tab.html",
        unit=unit,
        campaigns=[uc],
        campaign_error=None,
        default_campaign_year=2026,
        catalogs=[],
        format_date=lambda v: str(v or ""),
    )
    csoup = BeautifulSoup(camps_html, "html.parser")
    action_bar = csoup.select_one(".kw-unit-actions.kw-row--sm")
    direct_btns = [c for c in action_bar.children if getattr(c, "name", None) == "button"]
    assert direct_btns[0].get_text(strip=True) == "Open Campaign"
    assert direct_btns[0]["class"] == ["kw-btn", "kw-btn--primary", "kw-btn--sm"]
    roster_rows = csoup.select("table.kw-table--stack-mobile")[0].select("tbody tr")
    assert roster_rows[0].select("td")[1].select_one(".kw-chip").get_text(strip=True) == "Active"
    assert roster_rows[1].select("td")[1].select_one(".kw-chip").get_text(strip=True) == "Removed"
    invite_box = csoup.select_one("div.kw-invite-url-box")
    assert invite_box is not None and invite_box.select_one("[data-testid='join-invite-url']") is not None
    copy_btn = invite_box.find_next_sibling("button")
    assert copy_btn is not None and copy_btn.get("data-copy-path") == "/join/AB12CD34"

    pm_html = render_template(
        "units/_payments_tab.html",
        unit=unit,
        builtin_payment_methods=[{"displayName": "Cash"}, {"displayName": "Check"}],
        custom_payment_methods=[
            {"paymentMethodId": "pm1", "displayName": "Venmo", "isActive": True, "qrCodeUrl": "", "version": 1}
        ],
        payment_error=None,
    )
    psoup = BeautifulSoup(pm_html, "html.parser")
    builtin_chips = psoup.select(".kw-unit-actions .kw-chip")
    assert len(builtin_chips) == 2
    assert all("kw-chip--default" in (c.get("class") or []) for c in builtin_chips)
    assert psoup.select_one('td[data-label="QR Code"]').get_text(strip=True) == "Not uploaded"
    pm_row = psoup.select_one("table.kw-table--stack-mobile tbody tr")
    assert [td.get("data-label") for td in pm_row.select("td")] == ["Method", "Status", "QR Code", "Actions"]
    assert "kw-td--actions" in (pm_row.select("td")[-1].get("class") or [])

    for tpl, tz_selector in (
        ("units/index.html", "#kw-create-unit-timezone"),
        ("units/_settings_tab.html", "#kw-unit-settings-timezone"),
    ):
        extra = (
            {
                "units": [],
                "idempotency_key": "idem",
            }
            if tpl == "units/index.html"
            else {"settings_error": None, "include_oob_header": False}
        )
        t_html = render_template(
            tpl,
            unit=unit,
            unit_types=["Pack"],
            us_states=["CO"],
            split_defaults=[("EQUAL", "Equal")],
            council_need_bases=[("PHYSICAL_STOCK", "Physical")],
            default_timezone="America/Denver",
            **extra,
        )
        tsoup = BeautifulSoup(t_html, "html.parser")
        tz_input = tsoup.select_one(tz_selector)
        assert tz_input is not None and tz_input.name == "select"
        assert "kw-select" in (tz_input.get("class") or [])
        assert tz_input.has_attr("required") and not tz_input.has_attr("list")
        assert tsoup.select_one("datalist#kw-us-timezones") is None
        opts = tz_input.select("option")
        assert [o.get("value") for o in opts] == tz_values
        assert [o.get_text() for o in opts] == [
            "Eastern Time (America/New_York)",
            "Central Time (America/Chicago)",
            "Mountain Time (America/Denver)",
            "Arizona, no DST (America/Phoenix)",
            "Pacific Time (America/Los_Angeles)",
            "Alaska Time (America/Anchorage)",
            "Hawaii Time (Pacific/Honolulu)",
            "Atlantic / Puerto Rico (America/Puerto_Rico)",
            "UTC",
        ]
        selected = [o.get("value") for o in opts if o.has_attr("selected")]
        assert selected == ["America/Denver"]
        if tz_selector == "#kw-create-unit-timezone":
            assert tz_input.has_attr("data-auto-timezone")
        else:
            assert not tz_input.has_attr("data-auto-timezone")

        custom_tz = "Europe/Berlin"
        custom_html = render_template(
            tpl,
            unit={**unit, "timezone": custom_tz},
            unit_types=["Pack"],
            us_states=["CO"],
            split_defaults=[("EQUAL", "Equal")],
            council_need_bases=[("PHYSICAL_STOCK", "Physical")],
            default_timezone=custom_tz,
            **extra,
        )
        csoup = BeautifulSoup(custom_html, "html.parser")
        c_opts = csoup.select_one(tz_selector).select("option")
        assert [o.get("value") for o in c_opts] == [*tz_values, custom_tz]
        assert [o.get("value") for o in c_opts if o.has_attr("selected")] == [custom_tz]

    join_html = render_template(
        "units/join.html",
        embedded=False,
        joined_membership=None,
        initial_code="",
        preview=None,
        preview_error=None,
        memberships=[
            {
                "sellerName": "S1",
                "unitDisplayName": "Pack 42",
                "campaignName": "Fall Polish",
                "campaignYear": 2026,
                "status": "ACTIVE",
                "joinedAt": "2026-01-01",
            },
            {
                "sellerName": "S2",
                "unitDisplayName": "Pack 42",
                "campaignName": "Fall Polish",
                "campaignYear": 2026,
                "status": "REMOVED",
                "joinedAt": "2026-01-02",
            },
        ],
        format_date=lambda v: v or "",
    )
    jsoup = BeautifulSoup(join_html, "html.parser")
    assert "kw-field--compact" in (
        jsoup.select_one("#kw-join-code-input").find_parent("div", class_="kw-field").get("class") or []
    )
    assert jsoup.select_one("#kw-join-code-input")["placeholder"] == "e.g. AB12CD34"
    join_table = jsoup.select_one("table")
    assert "kw-table--stack-mobile" in (join_table.get("class") or [])
    assert join_table.select("th")[-1].get("class") is None or "kw-col-hide-sm" not in (
        join_table.select("th")[-1].get("class") or []
    )
    assert all("kw-col-hide-sm" not in (td.get("class") or []) for td in join_table.select("td"))
    for tr, expected_status in zip(join_table.select("tbody tr"), ("Active", "Removed"), strict=True):
        assert [td.get("data-label") for td in tr.select("td")] == [
            "Scout",
            "Unit",
            "Unit Campaign",
            "Status",
            "Joined",
        ]
        assert tr.select("td")[3].select_one(".kw-chip").get_text(strip=True) == expected_status

    shell_html = render_template(
        "units/detail_shell.html",
        unit=unit,
        active_tab="settings",
        active_tab_template="units/_settings_tab.html",
        render_initial_tab=False,
    )
    back_btn = BeautifulSoup(shell_html, "html.parser").select_one("button.kw-page-header__back")
    assert back_btn is not None and back_btn.get_text(strip=True) == "Back"


def test_join_preview_decoration_and_template_branches() -> None:
    from src.utils.jinja import render_template

    assert render_template("units/_join_preview.html", preview=None, preview_error=None, embedded=False).strip() == ""
    assert "hasSelectableProfiles" not in ui_units._decorate_join_preview({"eligibleProfiles": []})
    assert ui_units._decorate_join_preview({})["eligibleProfiles"] == []

    base_preview: dict[str, Any] = {
        "unitDisplayName": "Pack 42",
        "campaignName": "Fall 2026",
        "campaignYear": 2026,
        "unitType": "Pack",
        "unitNumber": 42,
        "city": "Denver",
        "state": "CO",
        "catalogName": "Popcorn",
        "joinCode": "ABCD2345",
    }
    mixed_preview = ui_units._decorate_join_preview(
        {
            **base_preview,
            "eligibleProfiles": [
                {
                    "profileId": "PROFILE#missing",
                    "sellerName": "Missing Scout",
                    "isOwner": False,
                    "matchingCampaigns": [],
                    "existingMembership": {
                        "campaignId": "CAMPAIGN#gone",
                        "status": "REMOVED",
                        "version": 2,
                        "campaignExists": False,
                        "catalogMatches": False,
                    },
                },
                {
                    "profileId": "PROFILE#mismatch",
                    "sellerName": "Mismatch Scout",
                    "isOwner": True,
                    "matchingCampaigns": [],
                    "existingMembership": {
                        "campaignId": "CAMPAIGN#changed",
                        "status": "REMOVED",
                        "version": 2,
                        "campaignExists": True,
                        "catalogMatches": False,
                    },
                },
                {
                    "profileId": "PROFILE#rejoin",
                    "sellerName": "Rejoin Scout",
                    "isOwner": True,
                    "matchingCampaigns": [
                        {"campaignId": "CAMPAIGN#orig", "campaignName": "Orig", "campaignYear": 2026}
                    ],
                    "existingMembership": {
                        "campaignId": "CAMPAIGN#orig",
                        "status": "REMOVED",
                        "version": 2,
                        "campaignExists": True,
                        "catalogMatches": True,
                        "campaignAvailable": True,
                    },
                },
                {
                    "profileId": "PROFILE#active",
                    "sellerName": "Active Scout",
                    "isOwner": False,
                    "matchingCampaigns": [{"campaignId": "CAMPAIGN#act", "campaignName": "Act", "campaignYear": 2026}],
                    "existingMembership": {
                        "campaignId": "CAMPAIGN#act",
                        "status": "ACTIVE",
                        "version": 1,
                        "campaignExists": True,
                        "catalogMatches": True,
                        "campaignAvailable": True,
                    },
                },
                {
                    "profileId": "PROFILE#elsewhere",
                    "sellerName": "Elsewhere Scout",
                    "isOwner": True,
                    "matchingCampaigns": [],
                    "existingMembership": {
                        "campaignId": "CAMPAIGN#taken",
                        "status": "REMOVED",
                        "version": 2,
                        "campaignExists": True,
                        "catalogMatches": True,
                        "campaignAvailable": False,
                    },
                },
                {
                    "profileId": "PROFILE#active-unmatched",
                    "sellerName": "Unmatched Active Scout",
                    "isOwner": False,
                    "matchingCampaigns": [],
                    "existingMembership": {
                        "campaignId": "CAMPAIGN#unmatched",
                        "status": "ACTIVE",
                        "version": 1,
                    },
                },
                {
                    "profileId": "PROFILE#other",
                    "sellerName": "Other Status Scout",
                    "isOwner": True,
                    "existingMembership": {
                        "campaignId": "CAMPAIGN#other",
                        "status": "PENDING",
                        "version": 1,
                    },
                },
                {
                    "profileId": "PROFILE#ok",
                    "sellerName": "Ok Scout",
                    "isOwner": True,
                    "matchingCampaigns": [],
                    "existingMembership": None,
                },
            ],
        }
    )
    by_pid = {ep["profileId"]: ep for ep in mixed_preview["eligibleProfiles"]}
    assert by_pid["PROFILE#missing"]["joinMode"] == "BLOCKED"
    assert by_pid["PROFILE#mismatch"]["joinMode"] == "BLOCKED"
    assert by_pid["PROFILE#elsewhere"]["membershipStatus"] == "REMOVED_ELSEWHERE"
    assert "joined to another Unit Campaign" in by_pid["PROFILE#elsewhere"]["statusLabel"]
    assert by_pid["PROFILE#rejoin"]["joinMode"] == "REJOIN"
    assert by_pid["PROFILE#rejoin"]["isRejoin"] is True
    assert by_pid["PROFILE#active"]["lockedCampaignId"] == "CAMPAIGN#act"
    assert by_pid["PROFILE#active-unmatched"]["lockedCampaignId"] == ""
    assert by_pid["PROFILE#other"]["statusLabel"] == ""
    assert by_pid["PROFILE#ok"]["joinMode"] == "NEW"
    assert "hasSelectableProfiles" not in mixed_preview

    mixed_html = render_template(
        "units/_join_preview.html",
        preview=mixed_preview,
        preview_error=None,
        embedded=False,
        idempotency_key="test-idem",
    )
    assert 'name="campaignId"' not in mixed_html
    assert "Ok Scout (Owner)" in mixed_html
    assert "Active Scout (Shared) (Already joined)" in mixed_html
    assert "(Previously joined — will reactivate)" in mixed_html
    assert 'value="test-idem"' in mixed_html
    # lockedCampaignId/label data attributes should not emit prefixed IDs into URLs (options use url_id).
    _assert_clean_urls(mixed_html)

    # Missing optional keys on existingMembership fall back to defaults (campaignExists/catalogMatches/campaignAvailable).
    defaults_case = ui_units._decorate_join_preview(
        {
            **base_preview,
            "eligibleProfiles": [
                {
                    "profileId": "PROFILE#default-mem",
                    "sellerName": "Default Mem",
                    "matchingCampaigns": [{"campaignId": "CAMPAIGN#dm"}],
                    "existingMembership": {"campaignId": "CAMPAIGN#dm", "status": "REMOVED"},
                }
            ],
        }
    )
    assert defaults_case["eligibleProfiles"][0]["joinMode"] == "REJOIN"
