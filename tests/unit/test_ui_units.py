# cspell:ignore collab crossorigin doseq referrerpolicy reswap retarget
from __future__ import annotations

import json
import os
import re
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

_EXPECTED_UI_ROUTES = [
    ("GET", "/api/ui/units"),
    ("POST", "/api/ui/units"),
    ("POST", "/api/ui/units/invites/redeem"),
    ("GET", "/api/ui/units/join"),
    ("GET", "/api/ui/units/join/preview"),
    ("POST", "/api/ui/units/join"),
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


def _campaigns() -> Any:
    return _table("kernelworx-campaigns-v2-ue1-dev")


def _catalogs() -> Any:
    return _table("kernelworx-catalogs-ue1-dev")


def _s3() -> Any:
    return boto3.client("s3", region_name="us-east-1")


def _enc(value: str) -> str:
    return quote(value, safe="")


def _ui_call(
    method: str,
    path: str,
    *,
    sub: str = OWNER_SUB,
    form: dict[str, str] | list[tuple[str, str]] | None = None,
    json_body: Any = None,
    query: dict[str, str] | None = None,
    htmx: bool = True,
) -> dict[str, Any]:
    headers: dict[str, str] = {"X-Requested-With": "fetch"}
    if htmx:
        headers["HX-Request"] = "true"
    body = ""
    if json_body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(json_body)
    elif form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        body = urlencode(form, doseq=True)
    event = {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": query or {},
        "headers": headers,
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
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "unitType": unit_type,
        "unitNumber": unit_number,
        "city": city,
        "state": state,
    }
    if display_name is not None:
        body["displayName"] = display_name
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


def _dummy_req() -> HttpRequest:
    return HttpRequest(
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


def test_ui_routes_static_precedence_and_security_headers() -> None:
    ui_specs = [spec for spec in rest_units.router.list_routes() if spec.pattern.startswith("/api/ui/units")]
    assert [(spec.method, spec.pattern) for spec in ui_specs] == _EXPECTED_UI_ROUTES
    for spec in ui_specs:
        assert spec.auth == "cognito"
        assert spec.require_mfa is False
        assert spec.cache_control == "no-store"

    patterns = [spec.pattern for spec in ui_specs]
    first_param_idx = patterns.index("/api/ui/units/{unitId}")
    assert patterns.index("/api/ui/units/invites/redeem") < first_param_idx
    assert patterns.index("/api/ui/units/join") < first_param_idx
    assert patterns.index("/api/ui/units/join/preview") < first_param_idx


def test_templates_security_and_accept_invite_attribute() -> None:
    templates = sorted(UNITS_TEMPLATES_DIR.glob("*.html"))
    assert len(templates) == 9
    for path in templates:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\|\s*safe\b", text, re.IGNORECASE), path
        assert not re.search(r"\{%[-+]?\s*autoescape\b", text, re.IGNORECASE), path
        assert not re.search(r'\bstyle\s*=\s*"', text, re.IGNORECASE), path
    accept_text = ACCEPT_INVITE_PATH.read_text(encoding="utf-8")
    assert "data-accept-invite-form" in accept_text


def test_unit_helpers_and_validation_branches() -> None:
    assert ui_units._format_short_date(None) == ""
    assert ui_units._format_short_date("2026-05-01T00:00:00Z") == "May 1, 2026"
    assert ui_units._parse_bool_field(True, "flag") is True
    assert ui_units._parse_bool_field("false", "flag") is False
    for bad_bool in ("maybe", 123):
        with pytest.raises(AppError) as exc_info:
            ui_units._parse_bool_field(bad_bool, "flag")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
    assert ui_units._preserved_fields({"city": "Denver", "state": None}, ("city", "state", "missing")) == [
        ("city", "Denver")
    ]
    assert ui_units._redeem_code({"code": "XYZ"}) == "XYZ"
    assert ui_units._redeem_code({"inviteCode": "  ", "code": "FALLBACK"}) == "FALLBACK"
    assert ui_units._redeem_code({"inviteCode": "ABC"}) == "ABC"
    assert ui_units._invite_create_payload({}) == {}
    assert ui_units._invite_create_payload({"expiresInDays": "  "}) == {}
    assert ui_units._invite_create_payload({"expiresInDays": "5"}) == {"expiresInDays": 5}
    assert ui_units._payment_method_create_payload({"name": "Zelle"}) == {"displayName": "Zelle"}
    assert ui_units._payment_method_create_payload({"displayName": "Venmo"}) == {"displayName": "Venmo"}
    assert ui_units._unit_campaign_update_payload({"expectedVersion": "2"}) == {"expectedVersion": 2}
    assert ui_units._unit_update_payload({"expectedVersion": "1"}) == {
        "expectedVersion": 1,
        "duplicateConfirmed": False,
    }
    assert ui_units._unit_update_payload({"expectedVersion": "1", "unitId": "UNIT#u1", "state": 123}) == {
        "expectedVersion": 1,
        "duplicateConfirmed": False,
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
    assert ui_units._join_payload({"joinCode": "ABCD2345", "profileId": "PROFILE#p1", "campaignId": "   "}) == {
        "joinCode": "ABCD2345",
        "profileId": "PROFILE#p1",
    }
    assert ui_units._join_payload({"joinCode": "ABCD2345", "profileId": "PROFILE#p1"}) == {
        "joinCode": "ABCD2345",
        "profileId": "PROFILE#p1",
    }
    assert ui_units._payment_method_update_payload({"expectedVersion": "1"}) == {"expectedVersion": 1}


def test_units_index_create_duplicate_warning_and_xss() -> None:
    empty = _ui_call("GET", "/api/ui/units")
    assert empty["statusCode"] == 200
    assert empty["headers"]["Cache-Control"] == "no-store"
    assert "No Units Yet" in empty["body"]
    assert 'name="idempotencyKey"' in empty["body"]
    assert 'hx-target-404="#kw-create-unit-error"' in empty["body"]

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
    assert "kw-btn--unit-danger" in dup["body"]
    assert "hx-target-404=" in dup["body"]
    assert "A similar Unit already exists" in dup["body"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in dup["body"]
    assert "Create Separate Unit Anyway" in dup["body"]
    assert 'name="duplicateConfirmed" value="true"' in dup["body"]
    assert 'name="idempotencyKey"' in dup["body"]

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


def test_unit_detail_update_admins_invites_and_redeem() -> None:
    _seed_account(OWNER_SUB, "owner@example.com", "Ada", "Lovelace")
    _seed_account(COLLAB_SUB, "collab@example.com")
    _seed_catalog("CATALOG#pub-1", name="Official Catalog", catalog_type="ADMIN_MANAGED", is_public=True)
    _seed_catalog("CATALOG#own-1", name="Owner Catalog", catalog_type="USER_CREATED", is_public=False, owner=OWNER_ID)
    _seed_catalog("CATALOG#own-pub", name="Shared Own", catalog_type="USER_CREATED", is_public=True, owner=OWNER_ID)
    _seed_catalog("CATALOG#del-1", name="Deleted Cat", catalog_type="USER_CREATED", is_public=True, is_deleted=True)
    _seed_catalog(
        "CATALOG#other-1",
        name="Other Private",
        catalog_type="USER_CREATED",
        is_public=False,
        owner=COLLAB_ID,
    )

    unit1 = _seed_unit(display_name="Pack 42 Alpha")
    _seed_unit(unit_number=77, city="Boulder", display_name="Pack 77 Boulder")
    enc_uid = _enc(unit1["unitId"])

    assert _ui_call("GET", f"/api/ui/units/{enc_uid}", sub=OTHER_SUB)["statusCode"] == 404

    with patch.object(
        ui_units,
        "query_all_items",
        side_effect=[
            [
                {"catalogId": "CATALOG#pub-1", "catalogName": "Official Catalog", "catalogType": "ADMIN_MANAGED"},
                {"catalogId": "CATALOG#own-pub", "catalogName": "Shared Own", "catalogType": "USER_CREATED"},
                {"catalogId": "CATALOG#del-1", "catalogName": "Deleted Cat", "isDeleted": True},
                {"catalogName": "No ID"},
            ],
            [
                {"catalogId": "CATALOG#own-pub", "catalogName": "Shared Own", "catalogType": "USER_CREATED"},
                {"catalogId": "CATALOG#own-1", "catalogName": "Owner Catalog", "catalogType": "USER_CREATED"},
            ],
        ],
    ):
        detail = _ui_call("GET", f"/api/ui/units/{enc_uid}")
    assert detail["statusCode"] == 200
    soup = BeautifulSoup(detail["body"], "html.parser")
    root = soup.select_one("#kw-unit-detail-root")
    assert root is not None
    assert root["data-refresh-url"] == f"/api/ui/units/{enc_uid}"
    uc_dialog = soup.select_one("#kw-create-uc-dialog")
    assert uc_dialog is not None and uc_dialog.get("data-reset-on-close") == "true"
    for el in soup.select("[hx-target-409]"):
        assert el.get("hx-target-404") == el.get("hx-target-409")
    assert soup.select_one("button[hx-delete*='/admins/']") is None
    option_values = [opt["value"] for opt in soup.select("#kw-create-uc-catalog option")]
    assert option_values == ["CATALOG#pub-1", "CATALOG#own-1", "CATALOG#own-pub"]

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
    assert "Pack 42 Updated" in updated["body"]

    dup_edit = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}",
        form={
            "expectedVersion": "2",
            "unitType": "Pack",
            "unitNumber": "77",
            "city": "Boulder",
            "state": "CO",
            "displayName": "Pack 42 Updated",
        },
    )
    assert dup_edit["statusCode"] == 409
    assert "Save Changes Anyway" in dup_edit["body"]
    assert 'name="expectedVersion" value="2"' in dup_edit["body"]

    stale_edit = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}",
        form={"expectedVersion": "1", "displayName": "Stale"},
    )
    assert stale_edit["statusCode"] == 409
    assert stale_edit["headers"]["HX-Retarget"] == "#kw-main-content"
    assert stale_edit["headers"]["HX-Reswap"] == "innerHTML"
    assert "This Unit was updated elsewhere" in stale_edit["body"]
    assert "Save Changes Anyway" not in stale_edit["body"]

    with patch.object(rest_units, "update_unit", side_effect=AppError(ErrorCode.CONFLICT, "other conflict")):
        other_unit_conflict = _ui_call(
            "POST",
            f"/api/ui/units/{enc_uid}",
            form={"expectedVersion": "2", "displayName": "X"},
        )
    assert other_unit_conflict["statusCode"] == 409
    assert "This Unit was updated elsewhere" not in other_unit_conflict["body"]

    inv_resp = _ui_call("POST", f"/api/ui/units/{enc_uid}/invites", form={"expiresInDays": "7"})
    assert inv_resp["statusCode"] == 200
    assert "Unit Admin invite created" in inv_resp["body"]
    inv_soup = BeautifulSoup(inv_resp["body"], "html.parser")
    code_el = inv_soup.select_one("[data-testid='unit-invite-code']")
    assert code_el is not None
    invite_code = code_el.get_text(strip=True)
    assert inv_soup.select_one(f"button[data-copy-value='{invite_code}']") is not None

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
    assert "Too many attempts" in throttled["body"]

    redeemed = _ui_call("POST", "/api/ui/units/invites/redeem", sub=COLLAB_SUB, form={"inviteCode": invite_code})
    assert redeemed["statusCode"] == 200
    assert "kw-unit-callout--success" in redeemed["body"]
    assert "kw-unit-callout__link" in redeemed["body"]
    assert "Unit Admin invite accepted" in redeemed["body"]
    assert "You now manage" in redeemed["body"]

    with patch.object(
        rest_units,
        "redeem_unit_invite",
        return_value=rest_units.json_response(
            {"unitId": unit1["unitId"], "displayName": "Pack 42 Updated", "alreadyAdmin": True}
        ),
    ):
        already = _ui_call("POST", "/api/ui/units/invites/redeem", sub=COLLAB_SUB, form={"inviteCode": invite_code})
    assert already["statusCode"] == 200
    assert "You are already a Unit Admin" in already["body"]

    multi_detail = _ui_call("GET", f"/api/ui/units/{enc_uid}")
    multi_soup = BeautifulSoup(multi_detail["body"], "html.parser")
    assert multi_soup.select_one("button[aria-label='Remove collab@example.com']") is not None
    assert multi_soup.select_one("button[aria-label='Remove owner@example.com']") is None

    revoked_admin = _ui_call("DELETE", f"/api/ui/units/{enc_uid}/admins/{_enc(COLLAB_ID)}")
    assert revoked_admin["statusCode"] == 200
    assert "Unit Admin removed" in revoked_admin["body"]

    # FUNC-4: unit detail table scroll wrappers expose keyboard focus region attributes.
    _ui_call("POST", f"/api/ui/units/{enc_uid}/payment-methods", form={"displayName": "Zelle"})
    inv2 = _ui_call("POST", f"/api/ui/units/{enc_uid}/invites", form={})
    full_detail_wraps = BeautifulSoup(inv2["body"], "html.parser").select(".kw-table-wrap")
    assert len(full_detail_wraps) == 3
    for wrap in full_detail_wraps:
        assert wrap.get("tabindex") == "0"
        assert wrap.get("role") == "region"
        assert bool(wrap.get("aria-label", "").strip())

    # SEC-2: unauthorized malformed mutations return 404 before form coercion, never 422.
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

    inv2_code = BeautifulSoup(inv2["body"], "html.parser").select_one("[data-testid='unit-invite-code']")
    assert inv2_code is not None
    revoked_inv = _ui_call("DELETE", f"/api/ui/units/{enc_uid}/invites/{_enc(inv2_code.get_text(strip=True))}")
    assert revoked_inv["statusCode"] == 200
    assert "Invite revoked" in revoked_inv["body"]


def test_unit_payment_methods_qr_and_uploader_attrs() -> None:
    unit = _seed_unit()
    enc_uid = _enc(unit["unitId"])

    added = _ui_call("POST", f"/api/ui/units/{enc_uid}/payment-methods", form={"displayName": "Venmo"})
    assert added["statusCode"] == 200
    assert "Payment method added" in added["body"]
    assert "Venmo" in added["body"]

    _, pm_data = _v1_call("GET", f"/api/v1/units/{enc_uid}/payment-methods")
    custom_pm = next(pm for pm in pm_data["paymentMethods"] if not pm["isBuiltIn"])
    pm_id = custom_pm["paymentMethodId"]

    soup = BeautifulSoup(added["body"], "html.parser")
    uploader = soup.select_one("kw-qr-uploader")
    assert uploader is not None
    assert uploader["data-method-name"] == "Venmo"
    assert uploader["data-upload-url"] == f"/api/v1/units/{enc_uid}/payment-methods/{_enc(pm_id)}/qr-upload"
    assert uploader["data-confirm-url"] == f"/api/v1/units/{enc_uid}/payment-methods/{_enc(pm_id)}/qr-confirm"
    assert uploader["data-refresh-event"] == "kw:unit-detail-refresh"
    assert uploader["data-send-sha256"] == "true"

    bad_active = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{_enc(pm_id)}",
        form={"expectedVersion": "1", "isActive": "invalid"},
    )
    assert bad_active["statusCode"] == 422

    renamed = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{_enc(pm_id)}",
        form={"expectedVersion": "1", "displayName": "Venmo Pack"},
    )
    assert renamed["statusCode"] == 200
    assert "Payment method updated" in renamed["body"]
    assert "Venmo Pack" in renamed["body"]

    deactivated = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{_enc(pm_id)}",
        form={"expectedVersion": "2", "isActive": "false"},
    )
    assert deactivated["statusCode"] == 200
    assert "Reactivate" in deactivated["body"]

    reactivated = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{_enc(pm_id)}",
        json_body={"expectedVersion": 3, "isActive": True},
    )
    assert reactivated["statusCode"] == 200
    assert "Deactivate" in reactivated["body"]

    _upload_qr_for_unit_pm(unit["unitId"], pm_id)
    with_qr = _ui_call("GET", f"/api/ui/units/{enc_uid}")
    qr_soup = BeautifulSoup(with_qr["body"], "html.parser")
    img = qr_soup.select_one("img.kw-qr-img")
    assert img is not None
    assert img["width"] == "56"
    assert img["height"] == "56"
    assert img["loading"] == "lazy"
    assert img["decoding"] == "async"
    assert img["referrerpolicy"] == "no-referrer"
    assert img["crossorigin"] == "anonymous"
    assert "Remove QR" in with_qr["body"]

    removed_qr = _ui_call("DELETE", f"/api/ui/units/{enc_uid}/payment-methods/{_enc(pm_id)}/qr")
    assert removed_qr["statusCode"] == 200
    assert "QR code removed" in removed_qr["body"]
    assert "Remove QR" not in removed_qr["body"]


def test_unit_campaigns_join_roster_and_iam_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_catalog("CATALOG#cat-1", name="Fall Popcorn")
    _seed_profile(COLLAB_SUB, "PROFILE#s1", "Scout One")
    _seed_profile(COLLAB_SUB, "PROFILE#s2", "Scout Two")
    _campaigns().put_item(
        Item={
            "profileId": "PROFILE#s1",
            "campaignId": "CAMPAIGN#c-exist",
            "campaignName": "Existing Fall",
            "campaignYear": 2026,
            "catalogId": "CATALOG#cat-1",
        }
    )

    unit = _seed_unit()
    enc_uid = _enc(unit["unitId"])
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

    _, uc_list = _v1_call("GET", f"/api/v1/units/{enc_uid}/campaigns")
    uc = uc_list["campaigns"][0]
    enc_uc_id = _enc(uc["unitCampaignId"])
    join_code = uc["joinCode"]

    empty_join = _ui_call("GET", "/api/ui/units/join", sub=COLLAB_SUB)
    assert empty_join["statusCode"] == 200
    assert "None of your Scouts have joined" in empty_join["body"]

    prefilled_join = _ui_call("GET", "/api/ui/units/join", sub=COLLAB_SUB, query={"code": join_code})
    assert prefilled_join["statusCode"] == 200
    assert "Fall Sale" in prefilled_join["body"]
    assert "Existing Fall" in prefilled_join["body"]

    bad_initial = _ui_call("GET", "/api/ui/units/join", sub=COLLAB_SUB, query={"code": "bad!"})
    assert bad_initial["statusCode"] == 200
    assert 'role="alert"' in bad_initial["body"]

    with patch.object(rest_units, "get_join_preview", side_effect=AppError(ErrorCode.FORBIDDEN, "denied")):
        err_initial = _ui_call("GET", "/api/ui/units/join", sub=COLLAB_SUB, query={"code": join_code})
    assert err_initial["statusCode"] == 403

    preview_ok = _ui_call("GET", "/api/ui/units/join/preview", sub=COLLAB_SUB, query={"joinCode": join_code})
    assert preview_ok["statusCode"] == 200
    assert "Join Unit Campaign" in preview_ok["body"]

    preview_none = _ui_call("GET", "/api/ui/units/join/preview", sub=OTHER_SUB, query={"joinCode": join_code})
    assert preview_none["statusCode"] == 200
    assert "Go to My Scouts" in preview_none["body"]

    preview_missing = _ui_call("GET", "/api/ui/units/join/preview", sub=COLLAB_SUB, query={"joinCode": "ZZZZ2345"})
    assert preview_missing["statusCode"] == 404
    assert 'role="alert"' in preview_missing["body"]

    preview_invalid = _ui_call("GET", "/api/ui/units/join/preview", sub=COLLAB_SUB, query={"joinCode": "bad!"})
    assert preview_invalid["statusCode"] == 422

    joined_existing = _ui_call(
        "POST",
        "/api/ui/units/join",
        sub=COLLAB_SUB,
        form={"joinCode": join_code, "profileId": "PROFILE#s1", "campaignId": "CAMPAIGN#c-exist"},
    )
    assert joined_existing["statusCode"] == 200
    assert "Joined Unit Campaign" in joined_existing["body"]
    assert "Scout One" in joined_existing["body"]

    joined_new = _ui_call(
        "POST",
        "/api/ui/units/join",
        sub=COLLAB_SUB,
        form={"joinCode": join_code, "profileId": "PROFILE#s2", "campaignId": ""},
    )
    assert joined_new["statusCode"] == 200
    assert "Scout Two" in joined_new["body"]

    uc_detail = _ui_call("GET", f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}")
    assert uc_detail["statusCode"] == 200
    uc_soup = BeautifulSoup(uc_detail["body"], "html.parser")
    overview_oob = uc_soup.select_one("#kw-uc-shell-header")
    assert overview_oob is not None and overview_oob.get("hx-swap-oob") == "outerHTML"
    overview_oob.decompose()
    assert uc_soup.select_one("nav.kw-breadcrumbs") is None
    assert uc_soup.select_one(".kw-page-header-card") is None
    assert uc_soup.select_one("[hx-target='#kw-main-content']") is None
    assert len(uc_soup.select("[hx-target='#kw-uc-tab-panel']")) >= 3
    code_el = uc_soup.select_one("[data-testid='unit-campaign-join-code']")
    assert code_el is not None and code_el.get_text(strip=True) == join_code
    assert uc_soup.select_one(f"button[data-copy-value='{join_code}']") is not None
    img = uc_soup.select_one("img.kw-qr-img")
    assert img is not None
    assert img["width"] == "56"
    assert img["height"] == "56"
    assert img["loading"] == "lazy"
    assert img["decoding"] == "async"
    assert img["referrerpolicy"] == "no-referrer"
    assert img["crossorigin"] == "anonymous"
    for el in uc_soup.select("[hx-target-409]"):
        assert el.get("hx-target-404") == el.get("hx-target-409")

    removed = _ui_call(
        "DELETE",
        f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/members/{_enc('PROFILE#s1')}",
    )
    assert removed["statusCode"] == 200
    assert "Scout removed from roster" in removed["body"]
    assert "REMOVED" in removed["body"]

    uc_updated = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}",
        form={"expectedVersion": "1", "campaignName": "Fall Sale Revised", "campaignYear": "2027", "isActive": "false"},
    )
    assert uc_updated["statusCode"] == 200
    assert "Unit Campaign updated" in uc_updated["body"]
    assert "Fall Sale Revised" in uc_updated["body"]
    assert "Reactivate Campaign" in uc_updated["body"]
    upd_soup = BeautifulSoup(uc_updated["body"], "html.parser")
    oob_header = upd_soup.select_one("#kw-uc-shell-header")
    assert oob_header is not None
    assert oob_header.get("hx-swap-oob") == "outerHTML"
    assert oob_header.select_one("nav.kw-breadcrumbs") is not None
    assert "Fall Sale Revised 2027" in oob_header.select_one("nav.kw-breadcrumbs").get_text()
    assert "Fall Sale Revised (2027)" in oob_header.get_text()
    assert "Inactive" in oob_header.get_text()

    stale_uc = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}",
        form={"expectedVersion": "99", "campaignName": "Stale"},
    )
    assert stale_uc["statusCode"] == 409
    assert stale_uc["headers"]["HX-Retarget"] == "#kw-uc-tab-panel"
    assert stale_uc["headers"]["HX-Reswap"] == "innerHTML"
    assert "This Unit Campaign was updated elsewhere" in stale_uc["body"]
    stale_soup = BeautifulSoup(stale_uc["body"], "html.parser")
    stale_oob = stale_soup.select_one("#kw-uc-shell-header")
    assert stale_oob is not None and stale_oob.get("hx-swap-oob") == "outerHTML"

    with patch.object(rest_units, "update_unit_campaign", side_effect=AppError(ErrorCode.CONFLICT, "other uc")):
        other_uc_conflict = _ui_call(
            "POST",
            f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}",
            form={"expectedVersion": "2", "campaignName": "X"},
        )
    assert other_uc_conflict["statusCode"] == 409
    assert "This Unit Campaign was updated elsewhere" not in other_uc_conflict["body"]

    recorder = DynamoDbAndS3CallRecorder(monkeypatch)
    recorder.attach()
    scoped_detail = _ui_call("GET", f"/api/ui/units/{enc_uid}")
    assert scoped_detail["statusCode"] == 200
    assert_within_role_scope("lambda_unit_ops_execution", recorder, allowed_s3_prefixes=("payment-qr-codes/units/",))


def test_ui_payment_method_version_mismatch_refreshes_detail() -> None:
    unit = _seed_unit(unit_number=55, city="Golden", display_name="Pack 55 Golden")
    enc_uid = _enc(unit["unitId"])
    pm_resp = _ui_call("POST", f"/api/ui/units/{enc_uid}/payment-methods", form={"displayName": "Venmo"})
    assert pm_resp["statusCode"] == 200
    soup = BeautifulSoup(pm_resp["body"], "html.parser")
    rename_form = soup.select_one("dialog[id^='kw-unit-pm-rename-dialog-'] form")
    assert rename_form is not None
    pm_id = str(rename_form["hx-post"]).rsplit("/", 1)[-1]

    stale_update = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}",
        form={"expectedVersion": "99", "displayName": "Venmo Updated"},
    )
    assert stale_update["statusCode"] == 409
    assert stale_update["headers"]["HX-Retarget"] == "#kw-main-content"
    assert stale_update["headers"]["HX-Reswap"] == "innerHTML"
    assert "updated elsewhere" in stale_update["body"]

    conflict_update = _ui_call(
        "POST",
        f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}",
        form={"expectedVersion": "1", "displayName": "Cash"},
    )
    assert conflict_update["statusCode"] == 422

    stale_qr_delete = _ui_call(
        "DELETE",
        f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}/qr",
        query={"expectedVersion": "99"},
    )
    assert stale_qr_delete["statusCode"] == 409
    assert stale_qr_delete["headers"]["HX-Retarget"] == "#kw-main-content"
    assert stale_qr_delete["headers"]["HX-Reswap"] == "innerHTML"
    assert "updated elsewhere" in stale_qr_delete["body"]

    bad_qr_delete = _ui_call(
        "DELETE",
        f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}/qr",
        query={"expectedVersion": "abc"},
    )
    assert bad_qr_delete["statusCode"] == 422

    with patch.object(rest_units, "delete_unit_qr", side_effect=AppError(ErrorCode.CONFLICT, "other conflict")):
        other_qr_conflict = _ui_call(
            "DELETE",
            f"/api/ui/units/{enc_uid}/payment-methods/{pm_id}/qr",
            query={"expectedVersion": "1"},
        )
    assert other_qr_conflict["statusCode"] == 409


def test_join_preview_template_blocks_missing_and_mismatched_campaigns() -> None:
    from src.utils.jinja import render_template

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
                    "profileId": "PROFILE#other",
                    "sellerName": "Other Status Scout",
                    "matchingCampaigns": [],
                    "existingMembership": {
                        "campaignId": "CAMPAIGN#other",
                        "status": "PENDING",
                        "version": 1,
                    },
                },
                {
                    "profileId": "PROFILE#ok",
                    "sellerName": "Ok Scout",
                    "matchingCampaigns": [],
                    "existingMembership": None,
                },
            ],
        }
    )
    by_pid = {ep["profileId"]: ep for ep in mixed_preview["eligibleProfiles"]}
    assert by_pid["PROFILE#missing"]["joinMode"] == "BLOCKED"
    assert by_pid["PROFILE#mismatch"]["joinMode"] == "BLOCKED"
    assert by_pid["PROFILE#rejoin"]["joinMode"] == "REJOIN"
    assert by_pid["PROFILE#rejoin"]["isRejoin"] is True
    assert by_pid["PROFILE#rejoin"]["lockedCampaignId"] == "CAMPAIGN#orig"
    assert by_pid["PROFILE#active"]["joinMode"] == "ACTIVE"
    assert by_pid["PROFILE#active"]["lockedCampaignId"] == "CAMPAIGN#act"
    assert by_pid["PROFILE#other"]["statusLabel"] == ""
    assert by_pid["PROFILE#other"]["lockedCampaignId"] == ""
    assert by_pid["PROFILE#ok"]["joinMode"] == "NEW"
    assert mixed_preview["hasSelectableProfiles"] is True

    mixed_html = render_template("units/_join_preview.html", preview=mixed_preview, preview_error=None)
    assert "Original Scout Campaign" not in mixed_html
    assert 'data-membership-status="REMOVED_MISSING"' in mixed_html
    assert 'data-membership-status="REMOVED_MISMATCH"' in mixed_html
    assert 'data-membership-status="REMOVED"' in mixed_html
    assert 'data-membership-campaign-id="CAMPAIGN#orig"' in mixed_html
    assert "(Previously joined — will reactivate)" in mixed_html
    assert "(Already joined)" in mixed_html
    assert "(Original campaign deleted — cannot rejoin)" in mixed_html
    assert "(Original campaign changed catalog — cannot rejoin)" in mixed_html
    assert 'hx-target-404="#kw-join-error"' in mixed_html

    all_blocked_html = render_template(
        "units/_join_preview.html",
        preview=ui_units._decorate_join_preview(
            {
                **base_preview,
                "eligibleProfiles": [
                    {
                        "profileId": "PROFILE#mismatch",
                        "sellerName": "Mismatch Scout",
                        "matchingCampaigns": [],
                        "existingMembership": {
                            "campaignId": "CAMPAIGN#changed",
                            "status": "REMOVED",
                            "version": 2,
                            "campaignExists": True,
                            "catalogMatches": False,
                        },
                    }
                ],
            }
        ),
        preview_error=None,
    )
    assert "deleted, changed catalog, or joined another Unit Campaign" in all_blocked_html
    assert "<form" not in all_blocked_html

    elsewhere_html = render_template(
        "units/_join_preview.html",
        preview=ui_units._decorate_join_preview(
            {
                **base_preview,
                "eligibleProfiles": [
                    {
                        "profileId": "PROFILE#elsewhere",
                        "sellerName": "Elsewhere Scout",
                        "matchingCampaigns": [],
                        "existingMembership": {
                            "campaignId": "CAMPAIGN#taken",
                            "status": "REMOVED",
                            "version": 2,
                            "campaignExists": True,
                            "catalogMatches": True,
                            "campaignAvailable": False,
                        },
                    }
                ],
            }
        ),
        preview_error=None,
    )
    assert "joined another Unit Campaign" in elsewhere_html
    assert "<form" not in elsewhere_html

    mixed_elsewhere_html = render_template(
        "units/_join_preview.html",
        preview=ui_units._decorate_join_preview(
            {
                **base_preview,
                "eligibleProfiles": [
                    {
                        "profileId": "PROFILE#elsewhere",
                        "sellerName": "Elsewhere Scout",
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
                        "profileId": "PROFILE#ok",
                        "sellerName": "Ok Scout",
                        "matchingCampaigns": [],
                        "existingMembership": None,
                    },
                ],
            }
        ),
        preview_error=None,
    )
    assert 'data-membership-status="REMOVED_ELSEWHERE"' in mixed_elsewhere_html
    assert "(Original campaign joined to another Unit Campaign — cannot rejoin)" in mixed_elsewhere_html
    assert 'data-membership-campaign-id="CAMPAIGN#taken"' not in mixed_elsewhere_html


def test_unit_campaign_shell_tabs_clamping_and_auth(monkeypatch: pytest.MonkeyPatch) -> None:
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

    assert _ui_call("GET", f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/shell", sub=OTHER_SUB)["statusCode"] == 404

    # PERF-4: lightweight shell read performs zero Query calls on units, zero profiles calls, and zero S3 calls.
    shell_recorder = DynamoDbAndS3CallRecorder(monkeypatch)
    shell_recorder.attach()
    for query, expected_tab, expected_label in (
        ({}, "overview", "Overview"),
        ({"tab": "overview"}, "overview", "Overview"),
        ({"tab": "inventory"}, "inventory", "Inventory & Custody"),
        ({"tab": "fulfillment"}, "fulfillment", "Order Fulfillment"),
        ({"tab": "show-sells"}, "show-sells", "Show & Sells"),
        ({"tab": "we-owe"}, "we-owe", "We Owe"),
        ({"tab": "reports"}, "reports", "Reports"),
        ({"tab": "bogus"}, "overview", "Overview"),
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
        assert header.select_one("nav.kw-breadcrumbs") is not None
        assert "Fall Shell (2026)" in header.get_text()
        assert "Active" in header.get_text()
        tablist = soup.select_one("div[role='tablist'][aria-label='Unit campaign tabs'].kw-tabs")
        assert tablist is not None
        tabs = tablist.select("button[role='tab']")
        assert len(tabs) == 6
        expected_tabs = [
            (f"/units/{enc_uid}/campaigns/{enc_uc_id}", "overview", "Overview"),
            (f"/units/{enc_uid}/campaigns/{enc_uc_id}/inventory", "inventory", "Inventory & Custody"),
            (f"/units/{enc_uid}/campaigns/{enc_uc_id}/fulfillment", "fulfillment", "Order Fulfillment"),
            (f"/units/{enc_uid}/campaigns/{enc_uc_id}/show-sells", "show-sells", "Show & Sells"),
            (f"/units/{enc_uid}/campaigns/{enc_uc_id}/we-owe", "we-owe", "We Owe"),
            (f"/units/{enc_uid}/campaigns/{enc_uc_id}/reports", "reports", "Reports"),
        ]
        for tab_el, (nav_url, kw_tab, label) in zip(tabs, expected_tabs, strict=True):
            assert tab_el.get_text(strip=True) == label
            assert tab_el["id"] == f"kw-uc-tab-{kw_tab}"
            assert tab_el["data-nav"] == nav_url
            assert tab_el["data-kw-tab"] == kw_tab
            assert not tab_el.has_attr("hx-get")
            assert not tab_el.has_attr("hx-push-url")
            is_selected = label == expected_label
            assert tab_el["aria-selected"] == ("true" if is_selected else "false")
            classes = tab_el.get("class") or []
            assert ("kw-tab--active" in classes) is is_selected
        panel = soup.select_one("#kw-uc-tab-panel")
        assert panel is not None
        assert panel["role"] == "tabpanel"
        assert panel["aria-labelledby"] == f"kw-uc-tab-{expected_tab}"
        assert panel.has_attr("data-kw-unit-campaign-panel")

    assert all(
        not (op == "Query" and table == "kernelworx-units-ue1-dev") for op, table in shell_recorder.dynamodb_calls
    )
    assert all(table != "kernelworx-profiles-v2-ue1-dev" for _, table in shell_recorder.dynamodb_calls)
    assert shell_recorder.s3_checks == []

    # ARCH-5: verify table scroll wrappers expose keyboard focus region attributes.
    for path in (
        f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}",
        "/api/ui/units/join",
    ):
        html_resp = _ui_call("GET", path)
        assert html_resp["statusCode"] == 200
        for wrap in BeautifulSoup(html_resp["body"], "html.parser").select(".kw-table-wrap"):
            assert wrap.get("tabindex") == "0"
            assert wrap.get("role") == "region"
            assert bool(wrap.get("aria-label", "").strip())

    # Also verify non-empty campaign_detail.html and join.html wrappers via template rendering.
    from src.utils.jinja import render_template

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
        members=[{"profileId": "PROFILE#s1", "sellerName": "Scout One", "status": "ACTIVE", "joinedAt": ""}],
        builtin_payment_methods=[],
        active_custom_payment_methods=[{"displayName": "Venmo", "qrCodeUrl": ""}],
        campaign_error=None,
        format_date=lambda _v: "",
        include_oob_header=False,
    )
    detail_wraps = BeautifulSoup(detail_html, "html.parser").select(".kw-table-wrap")
    assert len(detail_wraps) == 2
    for wrap in detail_wraps:
        assert wrap.get("tabindex") == "0"
        assert wrap.get("role") == "region"
        assert bool(wrap.get("aria-label", "").strip())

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
    join_wraps = BeautifulSoup(join_html, "html.parser").select(".kw-table-wrap")
    assert len(join_wraps) == 1
    assert join_wraps[0].get("tabindex") == "0"
    assert join_wraps[0].get("role") == "region"
    assert bool(join_wraps[0].get("aria-label", "").strip())

    status, _ = _v1_call(
        "PATCH",
        f"/api/v1/units/{enc_uid}/campaigns/{enc_uc_id}",
        body={"expectedVersion": 1, "isActive": False},
    )
    assert status == 200
    inactive_resp = _ui_call("GET", f"/api/ui/units/{enc_uid}/campaigns/{enc_uc_id}/shell")
    assert inactive_resp["statusCode"] == 200
    inactive_header = BeautifulSoup(inactive_resp["body"], "html.parser").select_one("#kw-uc-shell-header")
    assert inactive_header is not None and "Inactive" in inactive_header.get_text()
