# cspell:ignore appbar
from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlencode

import boto3
from bs4 import BeautifulSoup

from src.handlers import rest_account, ui_account


def _apigw_event(
    method: str,
    path: str,
    *,
    sub: str = "user-123-456",
    email: str | None = "scout@example.com",
    groups: list[str] | None = None,
    mfa: bool = False,
    hx: bool = True,
    body: str | None = None,
    content_type: str = "application/x-www-form-urlencoded",
    query: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers: dict[str, str] = {"Content-Type": content_type}
    if hx:
        headers["HX-Request"] = "true"
    else:
        headers["X-Requested-With"] = "fetch"
    claims: dict[str, Any] = {"sub": sub, "token_use": "id", "mfa": mfa}
    if email is not None:
        claims["email"] = email
    if groups is not None:
        claims["cognito:groups"] = groups
    return {
        "httpMethod": method,
        "path": path,
        "headers": headers,
        "queryStringParameters": query or {},
        "body": body,
        "requestContext": {"requestId": "req-ui-1", "authorizer": {"claims": claims}},
    }


def _accounts_table() -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-accounts-ue1-dev")


def test_ui_account_routes_registered() -> None:
    keys = {(spec.method, spec.pattern) for spec in rest_account.router.list_routes()}
    expected = {
        ("GET", "/api/ui/account/shell"),
        ("GET", "/api/ui/account/home"),
        ("GET", "/api/ui/account/settings"),
        ("POST", "/api/ui/account/profile"),
        ("POST", "/api/ui/account/preferences"),
        ("GET", "/api/ui/account/security"),
        ("GET", "/api/ui/account/accept-invite"),
    }
    assert expected.issubset(keys)
    assert ("GET", "/api/ui/account/units-placeholder") not in keys


def test_shell_html_non_admin_and_admin_order_and_elements(dynamodb_table: Any) -> None:
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "ada@example.com",
            "givenName": "Ada",
            "familyName": "Lovelace",
            "preferences": {},
        }
    )
    resp = rest_account.lambda_handler(_apigw_event("GET", "/api/ui/account/shell"), None)
    assert resp["statusCode"] == 200
    assert resp["headers"]["Content-Type"] == "text/html; charset=utf-8"
    assert resp["headers"]["Cache-Control"] == "no-store"

    soup = BeautifulSoup(resp["body"], "html.parser")
    assert soup.select_one("header.kw-appbar") is not None
    assert soup.select_one("button[aria-label='open drawer']") is not None
    assert soup.select_one("button[data-nav='/home']") is not None
    assert soup.select_one("#kw-main-content") is not None
    assert soup.select_one("#kw-toast-region") is None

    drawer = soup.select_one(".kw-drawer")
    assert drawer is not None
    assert drawer.get("aria-label") is None
    assert drawer.get("x-bind:aria-hidden") is None
    hamburger = soup.select_one("button[aria-label='open drawer']")
    assert hamburger is not None
    assert "kw-icon-btn" in (hamburger.get("class") or [])
    assert "kw-btn" not in (hamburger.get("class") or [])
    nav_items = [el.get_text(" ", strip=True) for el in soup.select(".kw-drawer .kw-nav-list .kw-nav-item")]
    assert nav_items == [
        "Home",
        "My Scouts",
        "Catalogs",
        "Payment Methods",
        "Units",
        "Show & Sells",
        "Campaign Reports",
        "Accept Invite",
        "Settings",
    ]
    nav_buttons = soup.select(".kw-drawer .kw-nav-list .kw-nav-item[data-nav]")
    assert [b.get("data-nav") for b in nav_buttons[:8]] == [
        "/home",
        "/scouts",
        "/catalogs",
        "/payment-methods",
        "/units",
        "/show-sells",
        "/campaign-reports",
        "/accept-invite",
    ]
    assert soup.select(".kw-drawer .kw-nav-divider") and len(soup.select(".kw-drawer .kw-nav-divider")) == 2
    assert soup.select_one(".kw-drawer button[data-nav='/join']") is None
    assert soup.select(".kw-drawer button[data-nav][hx-get]") == []
    assert soup.select_one("button.kw-brand-btn[data-nav='/home'][hx-get]") is None
    assert "Admin Console" not in resp["body"]
    signout_footer = soup.select_one(".kw-nav-footer .kw-nav-signout")
    assert signout_footer is not None
    assert "Ada Lovelace" in signout_footer.get_text(" ", strip=True)

    admin_resp = rest_account.lambda_handler(
        _apigw_event("GET", "/api/ui/account/shell", groups=["ADMIN"], mfa=True),
        None,
    )
    assert admin_resp["statusCode"] == 200
    admin_soup = BeautifulSoup(admin_resp["body"], "html.parser")
    admin_items = [el.get_text(" ", strip=True) for el in admin_soup.select(".kw-drawer .kw-nav-list .kw-nav-item")]
    assert admin_items == [*nav_items, "Admin Console"]
    assert admin_soup.select_one("button[data-nav='/admin']") is not None
    assert len(admin_soup.select(".kw-drawer .kw-nav-divider")) == 3


def test_shell_escapes_xss_in_display_name(dynamodb_table: Any) -> None:
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#xss-user",
            "email": "xss@example.com",
            "givenName": "<script>alert(1)</script>",
            "preferences": {},
        }
    )
    resp = rest_account.lambda_handler(_apigw_event("GET", "/api/ui/account/shell", sub="xss-user"), None)
    assert resp["statusCode"] == 200
    assert "<script>alert(1)</script>" not in resp["body"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in resp["body"]


def test_home_renders_welcome_news_and_quick_actions(dynamodb_table: Any) -> None:
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "ada@example.com",
            "givenName": "Ada",
            "familyName": "Lovelace",
            "preferences": {},
        }
    )
    resp = rest_account.lambda_handler(_apigw_event("GET", "/api/ui/account/home"), None)
    assert resp["statusCode"] == 200
    assert resp["headers"]["Cache-Control"] == "no-store"
    soup = BeautifulSoup(resp["body"], "html.parser")
    h1 = soup.select_one("h1")
    assert h1 is not None and h1.get_text(strip=True) == "Welcome back, Ada"
    assert "News & Updates" in soup.get_text(" ", strip=True)
    assert soup.select_one(".kw-card.kw-card--home-news") is not None
    assert soup.select_one(".kw-card.kw-card--home-news h2.kw-gutter-bottom") is not None
    assert soup.select_one("section h2.kw-gutter-bottom") is not None
    assert soup.select(".kw-card-action .kw-paper") == []
    tiles = soup.select(".kw-quick-actions .kw-quick-action-item .kw-card button[data-nav]")
    assert len(tiles) == 4
    assert all(tile.get("hx-get") is None for tile in tiles)
    titles = [tile.select_one("h2").get_text(strip=True) for tile in tiles if tile.select_one("h2")]
    assert titles == ["My Scouts", "Payment Methods", "Catalogs", "Units"]
    assert "Manage your scouting units and campaigns." in tiles[3].get_text(" ", strip=True)

    fallback_resp = rest_account.lambda_handler(
        _apigw_event("GET", "/api/ui/account/home", sub="no-name-user", email=None),
        None,
    )
    assert fallback_resp["statusCode"] == 200
    fallback_h1 = BeautifulSoup(fallback_resp["body"], "html.parser").select_one("h1")
    assert fallback_h1 is not None and fallback_h1.get_text(strip=True) == "Welcome back"

    email_fallback = rest_account.lambda_handler(
        _apigw_event("GET", "/api/ui/account/home", sub="email-only", email="scout@example.com"),
        None,
    )
    assert "Welcome back, scout@example.com" in email_fallback["body"]


def test_settings_profile_and_preferences_roundtrip(dynamodb_table: Any) -> None:
    _accounts_table().put_item(
        Item={
            "accountId": "ACCOUNT#user-123-456",
            "email": "ada@example.com",
            "givenName": "Ada",
            "familyName": "Lovelace",
            "city": "Austin",
            "state": "TX",
            "unitType": "Pack",
            "unitNumber": 42,
            "createdAt": "2026-01-15T12:00:00.000000Z",
            "updatedAt": "2026-02-20T12:00:00.000000Z",
            "preferences": {
                "theme": "light",
                "showReadOnlyProfiles": True,
                "paymentMethods": [{"name": "Venmo", "qrCodeUrl": None}],
            },
        }
    )

    resp = rest_account.lambda_handler(_apigw_event("GET", "/api/ui/account/settings", groups=["ADMIN"]), None)
    assert resp["statusCode"] == 200
    assert resp["headers"]["Cache-Control"] == "no-store"
    soup = BeautifulSoup(resp["body"], "html.parser")
    for text in (
        "Email Address",
        "First Name",
        "Last Name",
        "City",
        "State",
        "Scouting Unit",
        "Account Type",
        "Account Created",
        "Last Updated",
        "Account ID",
    ):
        assert text in resp["body"]
    assert "Show read-only profiles" not in resp["body"]
    assert soup.select_one("input#kw-pref-readonly") is None
    assert soup.select_one("ul.kw-account-info-list") is not None
    assert len(soup.select("ul.kw-account-info-list li.kw-account-info-item")) == 10
    assert soup.select_one(".kw-account-info-action button[data-dialog-open='kw-change-email-dialog']") is not None
    assert soup.select_one(".kw-account-info-mono") is not None
    assert soup.select_one('span.kw-mono.kw-account-info-mono[data-visual-mask="account-id-value"]') is not None
    assert soup.select_one("button[data-dialog-open='kw-change-email-dialog']") is not None
    assert "Change" in [b.get_text(strip=True) for b in soup.select("button")]
    assert soup.select_one("h6.kw-danger-heading") is not None
    assert soup.select_one("dialog.kw-dialog#kw-edit-profile-dialog") is not None
    assert soup.select_one("kw-account-purge-stepper[data-mode='self']") is not None
    assert soup.select_one("kw-security-settings") is not None
    assert soup.select_one("input#kw-profile-state[maxlength='2']") is not None
    assert soup.select_one("button[aria-label='Back to settings']") is not None
    unit_type_options = [opt.get_text(strip=True) for opt in soup.select("select#kw-profile-unit-type option")]
    for expected_ut in ("District", "Council", "Other"):
        assert expected_ut in unit_type_options
    assert "Admin" in resp["body"]
    assert "January 15, 2026" in resp["body"]

    form_body = urlencode(
        {
            "givenName": "Grace",
            "familyName": "Hopper",
            "city": "Arlington",
            "state": "VA",
            "unitType": "Troop",
            "unitNumber": "99",
        }
    )
    prof_resp = rest_account.lambda_handler(
        _apigw_event("POST", "/api/ui/account/profile", body=form_body),
        None,
    )
    assert prof_resp["statusCode"] == 200
    assert json.loads(prof_resp["headers"]["HX-Trigger"]) == {"kw:shell-refresh": True}
    assert "Profile updated successfully" in prof_resp["body"]
    assert "hx-swap-oob" in prof_resp["body"]
    assert "Grace" in prof_resp["body"]
    assert "Arlington" in prof_resp["body"]

    cleared_prof = rest_account.lambda_handler(
        _apigw_event("POST", "/api/ui/account/profile", body=urlencode({"unitNumber": ""})),
        None,
    )
    assert cleared_prof["statusCode"] == 200
    assert "unitNumber" not in _accounts_table().get_item(Key={"accountId": "ACCOUNT#user-123-456"})["Item"]

    bad_prof = rest_account.lambda_handler(
        _apigw_event("POST", "/api/ui/account/profile", body=json.dumps({}), content_type="application/json"),
        None,
    )
    assert bad_prof["statusCode"] == 422
    assert 'role="alert"' in bad_prof["body"]

    unchecked_resp = rest_account.lambda_handler(
        _apigw_event("POST", "/api/ui/account/preferences", body=urlencode({"showReadOnlyProfilesPresent": "1"})),
        None,
    )
    assert unchecked_resp["statusCode"] == 200
    assert "Preferences updated successfully" in unchecked_resp["body"]
    stored = _accounts_table().get_item(Key={"accountId": "ACCOUNT#user-123-456"})["Item"]
    assert stored["preferences"]["showReadOnlyProfiles"] is False
    assert stored["preferences"]["theme"] == "light"
    assert stored["preferences"]["paymentMethods"] == [{"name": "Venmo", "qrCodeUrl": None}]

    checked_resp = rest_account.lambda_handler(
        _apigw_event(
            "POST",
            "/api/ui/account/preferences",
            body=json.dumps({"showReadOnlyProfiles": True}),
            content_type="application/json",
        ),
        None,
    )
    assert checked_resp["statusCode"] == 200
    stored_after = _accounts_table().get_item(Key={"accountId": "ACCOUNT#user-123-456"})["Item"]
    assert stored_after["preferences"]["showReadOnlyProfiles"] is True
    assert stored_after["preferences"]["paymentMethods"] == [{"name": "Venmo", "qrCodeUrl": None}]

    rejected_pm = rest_account.lambda_handler(
        _apigw_event(
            "POST",
            "/api/ui/account/preferences",
            body=json.dumps({"paymentMethods": []}),
            content_type="application/json",
        ),
        None,
    )
    assert rejected_pm["statusCode"] == 422


def test_account_helper_edge_branches() -> None:
    assert ui_account._read_show_read_only({}) is True
    assert ui_account._read_show_read_only({"preferences": "not-a-dict"}) is True
    assert ui_account._read_show_read_only({"preferences": {"showReadOnlyProfiles": False}}) is False
    assert ui_account._is_truthy(True) is True
    assert ui_account._is_truthy(False) is False
    assert ui_account._is_truthy("yes") is True
    assert ui_account._is_truthy("no") is False
    assert ui_account._merge_ui_preferences(None, {"theme": "dark"}) == {"theme": "dark"}
    assert ui_account._merge_ui_preferences({"preferences": "bad"}, {"theme": "dark"}) == {"theme": "dark"}


def test_security_accept_invite_and_units_placeholder(dynamodb_table: Any) -> None:
    sec_resp = rest_account.lambda_handler(_apigw_event("GET", "/api/ui/account/security"), None)
    assert sec_resp["statusCode"] == 200
    assert sec_resp["headers"]["Cache-Control"] == "no-store"
    sec_soup = BeautifulSoup(sec_resp["body"], "html.parser")
    assert sec_soup.select_one("button[data-nav='/account/settings']") is not None
    for nav_path in ("/account/settings", "/scouts", "/payment-methods"):
        quick_btn = sec_soup.select_one(f"button[data-nav='{nav_path}']")
        assert quick_btn is not None and "kw-btn--align-left" in (quick_btn.get("class") or [])
    sponsor_link = sec_soup.select_one("a[href='https://github.com/sponsors/dmeiser']")
    assert sponsor_link is not None and "kw-btn--align-left" in (sponsor_link.get("class") or [])
    assert "<kw-security-settings>" not in sec_resp["body"]
    sec_text = sec_soup.get_text(" ", strip=True)
    for heading in ("Quick Actions", "Data & Privacy", "About KernelWorx", "Support KernelWorx", "Sign Out"):
        assert heading in sec_text
    assert "Version: 0.0.0" in sec_text
    assert sec_soup.select_one("button[data-action='signout']") is not None
    signout_heading = sec_soup.select_one("h6.kw-danger-heading")
    assert signout_heading is not None and signout_heading.get_text(strip=True) == "Sign Out"
    signout_btn = sec_soup.select_one("button[data-action='signout']")
    assert signout_btn is not None and "kw-btn--outlined-danger" in (signout_btn.get("class") or [])
    assert "Admin Console" not in sec_resp["body"]

    sec_admin = rest_account.lambda_handler(
        _apigw_event("GET", "/api/ui/account/security", groups=["ADMIN"]),
        None,
    )
    assert "Admin Console" in sec_admin["body"]
    admin_btn = BeautifulSoup(sec_admin["body"], "html.parser").select_one("button[data-nav='/admin']")
    assert admin_btn is not None and "kw-btn--align-left" in (admin_btn.get("class") or [])

    invite_resp = rest_account.lambda_handler(_apigw_event("GET", "/api/ui/account/accept-invite"), None)
    assert invite_resp["statusCode"] == 200
    assert invite_resp["headers"]["Cache-Control"] == "no-store"
    invite_soup = BeautifulSoup(invite_resp["body"], "html.parser")
    form = invite_soup.select_one("form[data-accept-invite-form]")
    assert form is not None and form.get("hx-post") == "/api/ui/profiles/invites/redeem"
    assert form.get("hx-target") == "#kw-accept-invite-result"
    assert "Profile share" in invite_resp["body"]
    assert "16-character Unit Admin" in invite_resp["body"]
    assert "Enter the invite code you received to gain access to a Scout Profile" in invite_resp["body"]
    invite_input = invite_soup.select_one("input[name='inviteCode']")
    assert invite_input is not None and invite_input.get("data-enable-submit-min") == "1"
    assert invite_soup.select_one("label.kw-label--floating[for='kw-invite-code']") is not None
    assert invite_soup.select_one("label[for='kw-invite-code']").get_text(strip=True) == "Invite Code"
    invite_submit = invite_soup.select_one("button[type='submit']")
    assert invite_submit is not None
    assert invite_submit.get_text(strip=True) == "Accept Invite"
    assert invite_submit.has_attr("disabled")
    assert invite_soup.select_one(".kw-card.kw-card--elevated") is None
    assert invite_soup.select_one("#kw-accept-invite-join-slot") is None

    tablist = invite_soup.select_one("[role='tablist'][aria-label='Invite type']")
    assert tablist is not None and "kw-segmented-bar" in (tablist.get("class") or [])
    tabs = tablist.select("button.kw-segmented-btn")
    assert [t.get_text(strip=True) for t in tabs] == [
        "Scout Share Invite",
        "Unit Admin Invite",
        "Unit Campaign Invite",
    ]
    assert [t.get("data-nav") for t in tabs] == [
        "/accept-invite/profile",
        "/accept-invite/unit",
        "/accept-invite/unit-campaign",
    ]
    assert [t.get("aria-selected") for t in tabs] == ["true", "false", "false"]
    assert "kw-segmented-btn--active" in (tabs[0].get("class") or [])

    units_resp = rest_account.lambda_handler(_apigw_event("GET", "/api/ui/account/units-placeholder"), None)
    assert units_resp["statusCode"] == 404


def test_accept_invite_modes_codes_and_fallback(dynamodb_table: Any) -> None:
    def render(query: dict[str, str] | None = None, groups: list[str] | None = None) -> BeautifulSoup:
        resp = rest_account.lambda_handler(
            _apigw_event("GET", "/api/ui/account/accept-invite", query=query, groups=groups), None
        )
        assert resp["statusCode"] == 200 and resp["headers"]["Cache-Control"] == "no-store"
        return BeautifulSoup(resp["body"], "html.parser")

    prefilled = render({"mode": "profile", "code": "  P123  "})
    p_input = prefilled.select_one("form[data-accept-invite-form] input[name='inviteCode']")
    assert p_input is not None and p_input.get("value") == "P123"
    assert prefilled.select_one("button[type='submit']").has_attr("disabled") is False
    assert prefilled.select_one("form").get("hx-post") == "/api/ui/profiles/invites/redeem"

    for query, expected_code in (({"mode": "bogus", "code": "Z9"}, "Z9"), ({"mode": "UNIT"}, "")):
        fallback = render(query)
        assert fallback.select_one("form").get("hx-post") == "/api/ui/profiles/invites/redeem"
        assert fallback.select_one("input[name='inviteCode']").get("value") == expected_code
        assert fallback.select_one("button[type='submit']").has_attr("disabled") is (not expected_code)
        tabs = fallback.select(".kw-segmented-btn")
        assert tabs[0].get("aria-selected") == "true"

    blank_mode = render({"mode": ""})
    assert blank_mode.select_one("form").get("hx-post") == "/api/ui/profiles/invites/redeem"
    assert blank_mode.select_one("input[name='inviteCode']").get("value") == ""
    assert blank_mode.select_one("button[type='submit']").has_attr("disabled") is True

    unit_mode = render({"mode": "unit"})
    u_form = unit_mode.select_one("form[data-accept-invite-form]")
    assert u_form is not None and u_form.get("hx-post") == "/api/ui/units/invites/redeem"
    assert unit_mode.select_one("label[for='kw-invite-code']").get_text(strip=True) == "Unit Admin Invite Code"
    assert "16-character Unit Admin" in unit_mode.get_text(" ", strip=True)
    assert unit_mode.select_one("button[type='submit']").has_attr("disabled") is True
    assert unit_mode.select(".kw-segmented-btn")[1].get("aria-selected") == "true"
    assert "kw-segmented-btn--active" in (unit_mode.select(".kw-segmented-btn")[1].get("class") or [])

    unit_prefilled = render({"mode": "unit", "code": " U16ABCDEF12345 "})
    assert unit_prefilled.select_one("input[name='inviteCode']").get("value") == "U16ABCDEF12345"
    assert unit_prefilled.select_one("button[type='submit']").has_attr("disabled") is False

    uc_mode = render({"mode": "unit-campaign"})
    slot = uc_mode.select_one("#kw-accept-invite-join-slot")
    assert slot is not None
    assert slot.get("hx-get") == "/api/ui/units/join?embedded=1"
    assert slot.get("hx-trigger") == "load" and slot.get("hx-swap") == "innerHTML"
    assert uc_mode.select_one("form[data-accept-invite-form]") is None
    assert uc_mode.select(".kw-segmented-btn")[2].get("aria-selected") == "true"

    uc_prefilled = render({"mode": "unit-campaign", "code": "JC 99"})
    uc_slot = uc_prefilled.select_one("#kw-accept-invite-join-slot")
    assert uc_slot.get("hx-get") == "/api/ui/units/join?embedded=1&code=JC%2099"

    long_code = "X" * 100
    long_profile = render({"mode": "profile", "code": f"  {long_code}  "})
    assert long_profile.select_one("input[name='inviteCode']").get("value") == "X" * 64
    long_uc = render({"mode": "unit-campaign", "code": long_code})
    assert long_uc.select_one("#kw-accept-invite-join-slot").get("hx-get") == (
        f"/api/ui/units/join?embedded=1&code={'X' * 64}"
    )

    admin_page = render({"mode": "unit"}, groups=["ADMIN"])
    assert admin_page.select_one(".kw-segmented-btn") is not None
