# cspell:ignore doseq collab borderless reswap
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode

import boto3
import pytest
from bs4 import BeautifulSoup

from src.handlers import rest_profiles, ui_profiles

_OWNER_SUB = "owner-1"
_OWNER_ID = f"ACCOUNT#{_OWNER_SUB}"


@pytest.fixture(autouse=True)
def _moto_tables(dynamodb_table: Any) -> None:
    pass


_EXPECTED_UI_ROUTES = {
    ("GET", "/api/ui/profiles"),
    ("POST", "/api/ui/profiles"),
    ("GET", "/api/ui/profiles/{profileId}/shell"),
    ("GET", "/api/ui/profiles/{profileId}/campaigns-shell"),
    ("GET", "/api/ui/profiles/{profileId}/manage"),
    ("POST", "/api/ui/profiles/{profileId}"),
    ("DELETE", "/api/ui/profiles/{profileId}"),
    ("POST", "/api/ui/profiles/{profileId}/invites"),
    ("DELETE", "/api/ui/profiles/{profileId}/invites/{inviteCode}"),
    ("POST", "/api/ui/profiles/invites/redeem"),
    ("DELETE", "/api/ui/profiles/{profileId}/shares/{targetAccountId}"),
    ("POST", "/api/ui/profiles/{profileId}/transfer"),
}


def _table(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _accounts() -> Any:
    return _table("kernelworx-accounts-ue1-dev")


def _profiles() -> Any:
    return _table("kernelworx-profiles-v2-ue1-dev")


def _campaigns() -> Any:
    return _table("kernelworx-campaigns-v2-ue1-dev")


def _shares() -> Any:
    return _table("kernelworx-shares-ue1-dev")


def _invites() -> Any:
    return _table("kernelworx-invites-ue1-dev")


def _event(
    method: str,
    path: str,
    *,
    sub: str = _OWNER_SUB,
    body: Any = None,
    form: bool = False,
    htmx: bool = True,
    query: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers: dict[str, str] = {"X-Requested-With": "fetch"}
    raw_body: str | None = None
    if body is not None and form:
        raw_body = urlencode(body, doseq=True)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        raw_body = json.dumps(body)
        headers["Content-Type"] = "application/json"
    if htmx:
        headers["HX-Request"] = "true"
    return {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": query or {},
        "headers": headers,
        "body": raw_body,
        "requestContext": {
            "requestId": "req-ui-1",
            "authorizer": {"claims": {"sub": sub, "token_use": "id", "mfa": False}},
        },
    }


def _dispatch(
    method: str,
    path: str,
    *,
    sub: str = _OWNER_SUB,
    body: Any = None,
    form: bool = False,
    htmx: bool = True,
    query: dict[str, str] | None = None,
) -> dict[str, Any]:
    return rest_profiles.lambda_handler(
        _event(method, path, sub=sub, body=body, form=form, htmx=htmx, query=query),
        None,
    )


def _create_owned_profile(name: str, *, sub: str = _OWNER_SUB) -> dict[str, Any]:
    resp = _dispatch("POST", "/api/v1/profiles", sub=sub, body={"sellerName": name})
    assert resp["statusCode"] == 201
    data: dict[str, Any] = json.loads(resp["body"])
    return data


def _put_share(profile_id: str, target_sub: str, permissions: list[str]) -> None:
    _shares().put_item(
        Item={
            "profileId": profile_id,
            "targetAccountId": f"ACCOUNT#{target_sub}",
            "shareId": f"SHARE#ACCOUNT#{target_sub}",
            "ownerAccountId": _OWNER_ID,
            "permissions": permissions,
            "createdAt": "2026-10-15T12:00:00.000000Z",
        }
    )


def test_ui_routes_registered_on_profile_router() -> None:
    specs = rest_profiles.router.list_routes()
    ui_specs = [spec for spec in specs if spec.pattern.startswith("/api/ui/profiles")]
    assert {(spec.method, spec.pattern) for spec in ui_specs} == _EXPECTED_UI_ROUTES
    assert len(ui_specs) == len(_EXPECTED_UI_ROUTES)
    for spec in ui_specs:
        assert spec.auth == "cognito"
        assert spec.require_mfa is False
        assert spec.cache_control == "no-store"
        assert spec.ui_validation_status == 422


def test_create_profile_validates_and_returns_refreshed_scouts_with_headers() -> None:
    bad = _dispatch("POST", "/api/ui/profiles", body={"sellerName": " "}, form=True)
    assert bad["statusCode"] == 422
    assert "kw-callout--error" in bad["body"]
    assert bad["headers"]["Content-Type"].startswith("text/html")
    assert bad["headers"]["Cache-Control"] == "no-store"

    created = _dispatch("POST", "/api/ui/profiles", body={"sellerName": "  Avery <b>Rivera</b>  "}, form=True)
    assert created["statusCode"] == 200
    assert "HX-Trigger" not in created["headers"]
    assert 'id="kw-toast-region"' in created["body"]
    assert "Scout created" in created["body"]
    assert "Avery &lt;b&gt;Rivera&lt;/b&gt;" in created["body"]
    assert "<b>Rivera</b>" not in created["body"]
    assert "Scouts I Own" in created["body"]
    assert "Create New Scout" in created["body"]
    assert 'class="kw-dialog"' in created["body"]
    assert 'for="create-scout-seller-name"' in created["body"]
    assert ">Scout Name</label>" in created["body"]
    assert 'name="sellerName"' in created["body"]
    assert 'data-dialog-open="create-profile-dialog"' in created["body"]
    assert 'class="kw-dialog-title kw-link"' in created["body"]
    assert 'data-enable-submit-min="1"' in created["body"]
    assert 'type="submit" class="kw-btn kw-btn--primary" disabled' in created["body"]
    assert "Show read-only" in created["body"]

    soup = BeautifulSoup(created["body"], "html.parser")
    hdr_btns = soup.select(".kw-scouts-header-btns > button")
    assert [b.get_text(strip=True) for b in hdr_btns] == [
        "Accept Invite",
        "Join a Unit Campaign",
        "Create Scout",
    ]
    join_btn = hdr_btns[1]
    assert join_btn.get("data-nav") == "/join"
    assert "kw-btn--outlined" in (join_btn.get("class") or [])
    assert join_btn.select_one("svg") is not None

    json_created = _dispatch("POST", "/api/ui/profiles", body={"sellerName": "JSON Scout"})
    assert json_created["statusCode"] == 200
    assert "JSON Scout" in json_created["body"]


def test_scouts_list_filters_shared_by_read_only_preference_and_paginates() -> None:
    with _profiles().batch_writer() as batch:
        for index in range(105):
            batch.put_item(
                Item={
                    "ownerAccountId": _OWNER_ID,
                    "profileId": f"PROFILE#bulk-{index:03d}",
                    "sellerName": f"Bulk Scout {index:03d}",
                }
            )
    _profiles().put_item(
        Item={
            "ownerAccountId": _OWNER_ID,
            "profileId": "PROFILE#owned-special",
            "sellerName": "Owned Special",
            "latestCampaignId": "CAMPAIGN#c-special",
        }
    )
    _campaigns().put_item(
        Item={
            "profileId": "PROFILE#owned-special",
            "campaignId": "CAMPAIGN#c-special",
            "campaignName": "Fall 2026",
            "campaignYear": 2026,
            "isActive": True,
        }
    )

    shared_specs = [
        ("PROFILE#shared-read", "Read Shared", ["READ"]),
        ("PROFILE#shared-write", "Write Shared", ["WRITE"]),
    ]
    for pid, name, perms in shared_specs:
        _profiles().put_item(Item={"ownerAccountId": "ACCOUNT#friend", "profileId": pid, "sellerName": name})
        _shares().put_item(
            Item={
                "profileId": pid,
                "targetAccountId": _OWNER_ID,
                "ownerAccountId": "ACCOUNT#friend",
                "permissions": perms,
            }
        )

    _accounts().put_item(Item={"accountId": _OWNER_ID, "preferences": {"showReadOnlyProfiles": False}})
    hidden_read_only = _dispatch("GET", "/api/ui/profiles")
    assert hidden_read_only["statusCode"] == 200
    body = hidden_read_only["body"]
    assert "Bulk Scout 104" in body
    assert "Owned Special" in body
    assert "Write Shared" in body
    assert "Read Shared" not in body
    assert "Scouts I Own" in body
    assert 'data-nav="/scouts/owned-special/campaigns/c-special/orders"' in body
    assert 'data-nav="/scouts/owned-special/campaigns"' in body
    soup = BeautifulSoup(body, "html.parser")
    card_paths = [b.get("data-nav", "") for b in soup.select(".kw-profile-card [data-nav]")]
    assert card_paths
    for nav in card_paths:
        assert "#" not in nav and "%23" not in nav and "PROFILE#" not in nav and "CAMPAIGN#" not in nav

    _accounts().put_item(Item={"accountId": _OWNER_ID, "preferences": {"showReadOnlyProfiles": True}})
    show_all = _dispatch("GET", "/api/ui/profiles")
    assert "Read Shared" in show_all["body"]
    assert "Scouts Shared With Me" in show_all["body"]
    assert "Write Shared" in show_all["body"]
    assert "Owner" in show_all["body"] and "Editor" in show_all["body"] and "Read-only" in show_all["body"]
    assert "Latest Campaign:" in show_all["body"]
    assert "View Latest Campaign" in show_all["body"]
    assert "kw-divider kw-divider--section" in show_all["body"]
    assert "kw-gutter-bottom" in show_all["body"]

    override_false = _dispatch("GET", "/api/ui/profiles", query={"showReadOnlyProfiles": "off"})
    assert "Read Shared" not in override_false["body"]
    for truthy in ("true", "1", "yes", "ON"):
        override_true = _dispatch("GET", "/api/ui/profiles", query={"showReadOnlyProfiles": truthy})
        assert "Read Shared" in override_true["body"]

    _accounts().put_item(Item={"accountId": _OWNER_ID, "preferences": '{"showReadOnlyProfiles": false}'})
    string_prefs = _dispatch("GET", "/api/ui/profiles")
    assert "Read Shared" not in string_prefs["body"]

    _accounts().put_item(Item={"accountId": _OWNER_ID, "preferences": "not-json"})
    bad_json_prefs = _dispatch("GET", "/api/ui/profiles")
    assert "Read Shared" in bad_json_prefs["body"]


def test_scouts_list_handles_missing_account_and_empty_state() -> None:
    empty = _dispatch("GET", "/api/ui/profiles", sub="brand-new-user")
    assert empty["statusCode"] == 200
    assert "No Scouts Yet" in empty["body"]
    assert "Scouts I Own" not in empty["body"]

    _accounts().put_item(Item={"accountId": "ACCOUNT#empty-prefs", "preferences": [1, 2]})
    assert ui_profiles._account_show_read_only("ACCOUNT#empty-prefs") is True
    _accounts().put_item(Item={"accountId": "ACCOUNT#list-prefs", "preferences": "[1]"})
    assert ui_profiles._account_show_read_only("ACCOUNT#list-prefs") is True
    assert ui_profiles._account_show_read_only("ACCOUNT#missing-prefs") is True
    _accounts().put_item(Item={"accountId": "ACCOUNT#false-str", "preferences": {"showReadOnlyProfiles": "false"}})
    assert ui_profiles._account_show_read_only("ACCOUNT#false-str") is False
    assert ui_profiles._preferences_map({"showReadOnlyProfiles": False}) == {"showReadOnlyProfiles": False}
    assert ui_profiles._preferences_map(42) == {}


def test_profile_shell_for_owner_and_shared_and_missing() -> None:
    profile = _create_owned_profile("Shell Scout")
    pid = profile["profileId"]
    encoded_pid = quote(pid, safe="")
    shell = _dispatch("GET", f"/api/ui/profiles/{encoded_pid}/shell")
    assert shell["statusCode"] == 200
    assert "Shell Scout" in shell["body"]
    assert ">Scouts</button>" in shell["body"]
    assert 'data-nav="/scouts"' in shell["body"]
    assert 'aria-label="Breadcrumb"' not in shell["body"]
    assert f'href="/scouts/{pid.removeprefix("PROFILE#")}/manage"' in shell["body"]
    assert "kw-campaign-tab-panel" in shell["body"]

    _put_share(pid, "collab-shell", ["READ"])
    shared_shell = _dispatch("GET", f"/api/ui/profiles/{encoded_pid}/shell", sub="collab-shell")
    assert shared_shell["statusCode"] == 200
    assert "Shell Scout" in shared_shell["body"]
    assert "Manage Scout" not in shared_shell["body"]

    missing = _dispatch("GET", f"/api/ui/profiles/{quote('PROFILE#nope', safe='')}/shell")
    assert missing["statusCode"] == 404


def test_manage_view_update_and_access_checks() -> None:
    profile = _create_owned_profile("Manage <i>Scout</i>")
    pid = profile["profileId"]
    base_path = f"/api/ui/profiles/{quote(pid, safe='')}"

    _accounts().put_item(
        Item={
            "accountId": "ACCOUNT#casey",
            "email": "casey.helper@example.com",
            "givenName": "Casey",
            "familyName": "Morgan",
        }
    )
    _put_share(pid, "casey", ["READ", "WRITE"])
    _shares().put_item(
        Item={
            "profileId": pid,
            "targetAccountId": "ACCOUNT#noname",
            "ownerAccountId": _OWNER_ID,
            "permissions": ["READ"],
        }
    )

    invite_resp = _dispatch(
        "POST",
        f"{base_path}/invites",
        body={"permissions": ["READ"], "expiresInDays": 3},
    )
    assert invite_resp["statusCode"] == 200

    manage = _dispatch("GET", f"{base_path}/manage")
    assert manage["statusCode"] == 200
    html = manage["body"]
    assert "Manage &lt;i&gt;Scout&lt;/i&gt;" in html
    assert "<i>Scout</i>" not in html
    assert "Scout Management:" in html
    assert 'for="manage-seller-name"' in html
    assert "Seller Name" in html and "Save Changes" in html
    assert 'class="kw-btn kw-btn--primary kw-btn--full" disabled' in html
    assert "kw-table-wrap--borderless" in html
    assert "kw-table--compact" in html
    assert "kw-manage-stack" in html
    assert "kw-icon-btn--xs" in html
    assert "kw-danger-heading" in html
    assert "kw-checkbox" in html
    assert "kw-gutter-bottom" in html
    assert "Invite Codes" in html and "Generate New Invite" in html
    assert "Read (view campaigns and orders)" in html
    assert "Write (edit campaigns and orders)" in html
    assert 'aria-label="Copy invite code"' in html and 'aria-label="Delete invite"' in html
    assert "Who Has Access" in html
    assert "casey.helper@example.com" in html and "Casey Morgan" in html
    assert "User noname..." in html
    assert 'title="Revoke access"' in html and 'title="Transfer ownership to this user"' in html
    assert "Danger Zone" in html and "Delete Scout" in html
    assert "Delete Seller Profile?" in html and "Delete Permanently" in html
    assert "Transfer Ownership?" in html and "Revoke Access?" in html
    assert 'hx-delete="/api/ui/profiles/PROFILE%23' in html
    assert '/shares/casey"' in html
    assert "style=" not in html
    for url_attr in re.findall(r'(?:href|hx-get|hx-post|hx-delete)="([^"]*)"', html):
        assert "#" not in url_attr

    renamed = _dispatch("POST", base_path, body={"sellerName": "  Renamed Scout  "}, form=True)
    assert renamed["statusCode"] == 200
    assert "Scout Management: Renamed Scout" in renamed["body"]
    assert "Scout updated" in renamed["body"]
    assert 'id="kw-toast-region"' in renamed["body"]
    assert 'id="kw-scout-manage"' in renamed["body"]

    meta_update = _dispatch(
        "POST",
        base_path,
        body={"sellerName": "Meta Scout", "unitType": "Troop", "unitNumber": "42"},
    )
    assert meta_update["statusCode"] == 200
    assert "Meta Scout" in meta_update["body"]

    invalid_update = _dispatch("POST", base_path, body={"sellerName": ""}, form=True)
    assert invalid_update["statusCode"] == 422
    assert 'role="alert"' in invalid_update["body"]

    _put_share(pid, "reader-only", ["READ"])
    reader_manage = _dispatch("GET", f"{base_path}/manage", sub="reader-only")
    assert reader_manage["statusCode"] == 403
    stranger_manage = _dispatch("GET", f"{base_path}/manage", sub="stranger")
    assert stranger_manage["statusCode"] == 404


def test_redeem_success_template_escapes_message() -> None:
    from src.utils.jinja import render_template

    html = render_template("profiles/redeem_success.html", message='<script>alert("x")</script>')
    assert "&lt;script&gt;" in html
    assert "<script>" not in html
    assert 'data-auto-redirect="/scouts"' in html
    assert 'data-redirect-after-ms="2000"' in html


def test_manage_empty_invites_and_shares() -> None:
    profile = _create_owned_profile("Bare Scout")
    pid = profile["profileId"]
    manage = _dispatch("GET", f"/api/ui/profiles/{quote(pid, safe='')}/manage")
    assert manage["statusCode"] == 200
    assert "No active invites. Create one to share your profile." in manage["body"]
    assert "Who Has Access" not in manage["body"]
    assert "New Invite Code:" not in manage["body"]


def test_invite_create_variants_and_delete() -> None:
    profile = _create_owned_profile("Invite Scout")
    pid = profile["profileId"]
    invites_path = f"/api/ui/profiles/{quote(pid, safe='')}/invites"

    multi_form = _dispatch(
        "POST",
        invites_path,
        body={"permissions": ["READ", "WRITE"]},
        form=True,
    )
    assert multi_form["statusCode"] == 200
    assert "New Invite Code:" in multi_form["body"]
    assert 'role="alert"' in multi_form["body"]
    assert "Invite created" in multi_form["body"]
    items = _invites().scan()["Items"]
    assert len(items) == 1
    first_code = items[0]["inviteCode"]
    assert sorted(items[0]["permissions"]) == ["READ", "WRITE"]
    assert "Delete Invite Code?" in multi_form["body"]
    assert f"/invites/{first_code}" in multi_form["body"]

    json_string_perm = _dispatch(
        "POST",
        invites_path,
        body={"permissions": "WRITE", "expiresInDays": "7"},
    )
    assert json_string_perm["statusCode"] == 200

    non_digit_days = _dispatch(
        "POST",
        invites_path,
        body={"permissions": ["READ"], "expiresInDays": "soon"},
    )
    assert non_digit_days["statusCode"] == 422

    missing_perm = _dispatch("POST", invites_path, body={})
    assert missing_perm["statusCode"] == 422
    numeric_perm = _dispatch("POST", invites_path, body={"permissions": 5})
    assert numeric_perm["statusCode"] == 422

    assert ui_profiles._expiry_days_value("14") == 14
    assert ui_profiles._expiry_days_value("bad") == "bad"
    assert ui_profiles._expiry_days_value(None) is None
    assert ui_profiles._format_numeric_date("") == ""
    assert ui_profiles._format_numeric_date("not-a-date") == ""
    assert ui_profiles._format_numeric_date("2026-10-15T12:00:00Z") == "10/15/2026"

    deleted = _dispatch("DELETE", f"{invites_path}/{first_code}")
    assert deleted["statusCode"] == 200
    assert "Invite deleted" in deleted["body"]
    assert 'id="kw-scout-manage"' in deleted["body"]
    assert _invites().get_item(Key={"inviteCode": first_code}).get("Item") is None

    missing_delete = _dispatch("DELETE", f"{invites_path}/NOPE-CODE")
    assert missing_delete["statusCode"] == 404


def test_redeem_invite_success_code_aliases_and_validation_alerts() -> None:
    profile = _create_owned_profile("Redeem Target")
    pid = profile["profileId"]

    def make_code(perms: list[str]) -> str:
        resp = _dispatch("POST", f"/api/v1/profiles/{quote(pid, safe='')}/invites", body={"permissions": perms})
        assert resp["statusCode"] == 201
        code: str = json.loads(resp["body"])["inviteCode"]
        return code

    code_one = make_code(["READ", "WRITE"])
    form_redeem = _dispatch(
        "POST",
        "/api/ui/profiles/invites/redeem",
        sub="redeemer-1",
        body={"inviteCode": code_one.lower()},
        form=True,
    )
    assert form_redeem["statusCode"] == 200
    assert 'role="alert"' in form_redeem["body"]
    assert form_redeem["body"].count('role="alert"') == 1
    assert 'class="kw-callout kw-callout--success"' in form_redeem["body"]
    assert 'href="/scouts"' in form_redeem["body"]
    assert 'data-auto-redirect="/scouts"' in form_redeem["body"]
    assert 'data-redirect-after-ms="2000"' in form_redeem["body"]
    assert "READ and WRITE" in form_redeem["body"]
    assert "HX-Trigger" not in form_redeem["headers"]

    code_two = make_code(["READ"])
    alias_redeem = _dispatch(
        "POST",
        "/api/ui/profiles/invites/redeem",
        sub="redeemer-2",
        body={"code": code_two},
    )
    assert alias_redeem["statusCode"] == 200
    assert "READ access" in alias_redeem["body"]

    code_three = make_code(["READ"])
    non_str_primary = _dispatch(
        "POST",
        "/api/ui/profiles/invites/redeem",
        sub="redeemer-3",
        body={"inviteCode": 123, "code": code_three},
    )
    assert non_str_primary["statusCode"] == 200

    code_four = make_code(["READ"])
    blank_primary = _dispatch(
        "POST",
        "/api/ui/profiles/invites/redeem",
        sub="redeemer-4",
        body={"inviteCode": "   ", "code": code_four},
        form=False,
    )
    assert blank_primary["statusCode"] == 200

    missing = _dispatch("POST", "/api/ui/profiles/invites/redeem", body={}, form=True)
    assert missing["statusCode"] == 422
    assert 'role="alert"' in missing["body"]
    assert "kw-callout--error" in missing["body"]

    invalid_code = _dispatch(
        "POST",
        "/api/ui/profiles/invites/redeem",
        sub="redeemer-9",
        body={"inviteCode": "NOT-A-REAL-CODE"},
        form=True,
    )
    assert invalid_code["statusCode"] == 422
    assert invalid_code["headers"]["X-KW-Invite-Not-Found"] == "true"
    assert 'role="alert"' in invalid_code["body"]
    assert "Invite not found or expired" in invalid_code["body"]

    _invites().put_item(
        Item={
            "inviteCode": "EXPIRED-CODE-1",
            "profileId": pid,
            "ownerAccountId": _OWNER_ID,
            "permissions": ["READ"],
            "createdAt": "2020-01-01T00:00:00Z",
            "expiresAt": 1000,
            "used": False,
        }
    )
    expired_resp = _dispatch(
        "POST",
        "/api/ui/profiles/invites/redeem",
        sub="redeemer-exp",
        body={"inviteCode": "expired-code-1"},
        form=True,
    )
    assert expired_resp["statusCode"] == 422
    assert expired_resp["headers"]["X-KW-Invite-Not-Found"] == "true"
    assert "Invite not found or expired" in expired_resp["body"]

    _invites().put_item(
        Item={
            "inviteCode": "USED-CODE-1",
            "profileId": pid,
            "ownerAccountId": _OWNER_ID,
            "permissions": ["READ"],
            "createdAt": "2026-01-01T00:00:00Z",
            "expiresAt": 4102444800,
            "used": True,
        }
    )
    used_resp = _dispatch(
        "POST",
        "/api/ui/profiles/invites/redeem",
        sub="redeemer-used",
        body={"inviteCode": "USED-CODE-1"},
        form=True,
    )
    assert used_resp["statusCode"] == 422
    assert used_resp["headers"]["X-KW-Invite-Not-Found"] == "true"

    from unittest.mock import patch

    from src.handlers import rest_profiles
    from src.utils.errors import AppError, ErrorCode

    for mocked_code, msg in (
        (ErrorCode.INVITE_EXPIRED, "Invite expired"),
        (ErrorCode.INVITE_ALREADY_USED, "Invite already used"),
    ):
        with patch.object(rest_profiles, "redeem_invite", side_effect=AppError(mocked_code, msg)):
            err_resp = _dispatch(
                "POST",
                "/api/ui/profiles/invites/redeem",
                sub="redeemer-mock-err",
                body={"inviteCode": "ANY-CODE"},
                form=False,
            )
        assert err_resp["statusCode"] == 422
        assert "X-KW-Invite-Not-Found" not in err_resp["headers"]

    with patch.object(rest_profiles, "redeem_invite", side_effect=AppError(ErrorCode.RESOURCE_BUSY, "try again")):
        busy = _dispatch(
            "POST",
            "/api/ui/profiles/invites/redeem",
            sub="redeemer-busy",
            body={"inviteCode": "ANY-CODE"},
            form=False,
        )
    assert busy["statusCode"] == 503


def test_campaigns_shell_and_invite_uses_expires_at_epoch() -> None:
    profile = _create_owned_profile("Camp Scout")
    pid = profile["profileId"]
    _dispatch("POST", f"/api/v1/profiles/{quote(pid, safe='')}/invites", body={"permissions": ["READ"]})
    invites_resp = _invites().scan()["Items"]
    invite_code = invites_resp[0]["inviteCode"]
    future_epoch = int(datetime(2099, 10, 29, 14, 0, tzinfo=UTC).timestamp())
    _invites().update_item(
        Key={"inviteCode": invite_code},
        UpdateExpression="SET expiresAt = :exp, expiresAtIso = :iso",
        ExpressionAttributeValues={":exp": future_epoch, ":iso": "2026-10-29T14:00:00Z"},
    )
    api_invites = _dispatch("GET", f"/api/v1/profiles/{quote(pid, safe='')}/invites")
    assert api_invites["statusCode"] == 200
    api_invite = json.loads(api_invites["body"])[0]
    assert "expiresAtIso" not in api_invite
    assert api_invite["expiresAt"].startswith("2099-10-29T14:00:00")

    manage_with_iso = _dispatch("GET", f"/api/ui/profiles/{quote(pid, safe='')}/manage")
    assert manage_with_iso["statusCode"] == 200
    assert "10/29/2026" in manage_with_iso["body"]

    _invites().update_item(
        Key={"inviteCode": invite_code},
        UpdateExpression="REMOVE expiresAtIso",
    )
    manage = _dispatch("GET", f"/api/ui/profiles/{quote(pid, safe='')}/manage")
    assert manage["statusCode"] == 200
    assert "10/29/2099" in manage["body"]

    owner_shell = _dispatch("GET", f"/api/ui/profiles/{quote(pid, safe='')}/campaigns-shell")
    assert owner_shell["statusCode"] == 200
    assert 'id="kw-scout-campaigns-shell"' in owner_shell["body"]
    assert 'id="kw-profile-campaigns-panel"' in owner_shell["body"]
    assert "data-kw-profile-campaigns-panel" in owner_shell["body"]
    assert "Profiles" in owner_shell["body"]
    assert "Back to profiles" in owner_shell["body"]
    assert "Sales Campaigns" in owner_shell["body"]
    assert "New Campaign" in owner_shell["body"]
    assert f'data-nav="/create-campaign?profileId={pid.removeprefix("PROFILE#")}"' in owner_shell["body"]

    _shares().put_item(
        Item={
            "profileId": pid,
            "ownerAccountId": _OWNER_ID,
            "targetAccountId": "ACCOUNT#reader",
            "permissions": ["READ"],
            "createdAt": "2026-01-01T00:00:00Z",
        }
    )
    reader_shell = _dispatch("GET", f"/api/ui/profiles/{quote(pid, safe='')}/campaigns-shell", sub="reader")
    assert reader_shell["statusCode"] == 200
    assert "New Campaign" not in reader_shell["body"]

    missing_shell = _dispatch("GET", f"/api/ui/profiles/{quote(pid, safe='')}/campaigns-shell", sub="stranger")
    assert missing_shell["statusCode"] == 404


def test_revoke_share_transfer_and_delete_profile_redirects(s3_bucket: Any) -> None:
    profile = _create_owned_profile("Transferable Scout")
    pid = profile["profileId"]
    _accounts().put_item(Item={"accountId": "ACCOUNT#new-owner", "email": "new.owner@example.com"})
    _put_share(pid, "revoke-me", ["READ"])
    _put_share(pid, "new-owner", ["WRITE"])

    manage = _dispatch("GET", f"/api/ui/profiles/{quote(pid, safe='')}/manage")
    assert manage["statusCode"] == 200
    assert "new.owner@example.com" in manage["body"]

    revoke_raw = _dispatch(
        "DELETE",
        f"/api/ui/profiles/{quote(pid, safe='')}/shares/{quote('ACCOUNT#revoke-me', safe='')}",
    )
    assert revoke_raw["statusCode"] == 200
    assert "Access revoked" in revoke_raw["body"]
    assert "revoke-me" not in revoke_raw["body"]

    revoke_stripped = _dispatch(
        "DELETE",
        f"/api/ui/profiles/{quote(pid, safe='')}/shares/revoke-me",
    )
    assert revoke_stripped["statusCode"] == 200

    bad_transfer = _dispatch(
        "POST",
        f"/api/ui/profiles/{quote(pid, safe='')}/transfer",
        body={"newOwnerAccountId": "   "},
        form=True,
    )
    assert bad_transfer["statusCode"] == 422

    transferred = _dispatch(
        "POST",
        f"/api/ui/profiles/{quote(pid, safe='')}/transfer",
        body={"newOwnerAccountId": "new-owner"},
        form=True,
    )
    assert transferred["statusCode"] == 200
    assert transferred["body"] == ""
    assert transferred["headers"]["HX-Reswap"] == "none"
    assert "HX-Redirect" not in transferred["headers"]
    assert json.loads(transferred["headers"]["HX-Trigger"]) == {
        "kw:navigate": {
            "path": "/scouts",
            "replace": True,
            "toast": "Ownership transferred",
            "severity": "success",
            "refreshShell": False,
        }
    }
    assert _profiles().get_item(Key={"ownerAccountId": "ACCOUNT#new-owner", "profileId": pid}).get("Item") is not None

    disposable = _create_owned_profile("Disposable Scout")
    disposable_id = disposable["profileId"]
    _campaigns().put_item(Item={"profileId": disposable_id, "campaignId": "CAMPAIGN#disp-c1"})
    deleted = _dispatch(
        "DELETE",
        f"/api/ui/profiles/{quote(disposable_id, safe='')}",
        body={},
    )
    assert deleted["statusCode"] == 200
    assert deleted["body"] == ""
    assert deleted["headers"]["HX-Reswap"] == "none"
    assert "HX-Redirect" not in deleted["headers"]
    assert json.loads(deleted["headers"]["HX-Trigger"]) == {
        "kw:navigate": {
            "path": "/scouts",
            "replace": True,
            "toast": "Scout deleted",
            "severity": "success",
            "refreshShell": False,
        }
    }
    assert _profiles().get_item(Key={"ownerAccountId": _OWNER_ID, "profileId": disposable_id}).get("Item") is None
