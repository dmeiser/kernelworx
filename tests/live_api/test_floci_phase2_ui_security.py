# cspell:ignore appbar collab creds hdrs rtok urlencode
from __future__ import annotations

import json
import re
import uuid
from urllib.parse import unquote, urlencode

from tests.live_api.test_floci_phase1_security import (
    PNG_1X1,
    LiveContext,
    LiveUser,
    _decode_jwt_payload,
    _eventually,
    _multipart_post_body,
    _raw_http,
    _seg,
    admin_mfa,
    clients,
    ctx,
    floci_stack,
    security_contract,
)

__all__ = ["admin_mfa", "clients", "ctx", "floci_stack"]

HTML_CONTENT_TYPE = "text/html; charset=utf-8"
XSS_PAYLOAD = "<script>alert(1)</script>"
XSS_ESCAPED = "&lt;script&gt;alert(1)&lt;/script&gt;"
CATALOG_ID_RE = re.compile(r"CATALOG(?:%23|#)[0-9a-f-]+", re.IGNORECASE)


def _form_request(
    ctx_obj: LiveContext,
    method: str,
    path: str,
    *,
    token: str | None = None,
    form: dict[str, str] | list[tuple[str, str]] | None = None,
    csrf: bool = True,
    htmx: bool = True,
    extra_headers: dict[str, str] | None = None,
):
    headers: dict[str, str] = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if htmx:
        headers["HX-Request"] = "true"
    elif csrf and method in ("POST", "PUT", "PATCH", "DELETE"):
        headers["X-Requested-With"] = "fetch"
    data: bytes | None = None
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urlencode(form).encode("utf-8")
    if extra_headers:
        headers.update(extra_headers)
    url = f"{ctx_obj.stack['base_url']}{path}"
    return _raw_http(method, url, headers=headers, data=data)


def _assert_html_ok(resp, status: int = 200) -> None:
    assert resp.status == status, f"Expected {status}, got {resp.status}: {resp.raw[:500]}"
    assert resp.headers.get("content-type", "").startswith("text/html"), resp.headers


def _assert_xss_escaped(raw_html: str) -> None:
    assert XSS_PAYLOAD not in raw_html
    assert XSS_ESCAPED in raw_html


def _assert_mfa_required_response(resp) -> None:
    assert resp.status == 403, resp.raw
    assert resp.body["errorCode"] == "MFA_REQUIRED", resp.raw
    trigger = json.loads(resp.headers.get("hx-trigger", "{}"))
    assert trigger == {"kw:mfa-required": True}, resp.headers


def test_ui_anonymous_and_wrong_token_use_return_401(ctx: LiveContext) -> None:
    user = ctx.make_user()
    paths = [
        "/api/ui/account/home",
        "/api/ui/account/settings",
        "/api/ui/account/security",
        "/api/ui/account/accept-invite",
        "/api/ui/account/units-placeholder",
        "/api/ui/account/shell",
        "/api/ui/payments",
        "/api/ui/profiles",
        "/api/ui/catalogs",
        "/api/ui/campaigns/create",
        "/api/ui/admin/shell",
        "/api/ui/admin/catalogs",
        "/api/ui/admin/system-info",
    ]
    for path in paths:
        anon = _form_request(ctx, "GET", path, csrf=False, htmx=True)
        assert anon.status == 401, f"Anonymous GET {path} returned {anon.status}: {anon.raw}"
        wrong_use = _form_request(ctx, "GET", path, token=user.access_token, csrf=False, htmx=True)
        assert wrong_use.status == 401, f"Access-token GET {path} returned {wrong_use.status}: {wrong_use.raw}"


def test_ui_csrf_guard_rejects_mutations_without_headers(ctx: LiveContext) -> None:
    user = ctx.make_user()
    pid = f"PROFILE#{uuid.uuid4()}"
    cid = f"CAMPAIGN#{uuid.uuid4()}"
    oid = f"ORDER#{uuid.uuid4()}#{uuid.uuid4()}"
    cases = [
        ("POST", "/api/ui/account/profile", {"givenName": "NoCsrf"}),
        ("POST", "/api/ui/account/preferences", {"showReadOnlyProfilesPresent": "true"}),
        ("POST", "/api/ui/payments/methods", {"name": f"NoCsrf{uuid.uuid4().hex[:6]}"}),
        ("POST", f"/api/ui/payments/methods/{_seg('Venmo')}", {"newName": "Blocked"}),
        ("DELETE", f"/api/ui/payments/methods/{_seg('Venmo')}", None),
        ("DELETE", f"/api/ui/payments/methods/{_seg('Venmo')}/qr", None),
        ("POST", "/api/ui/profiles", {"sellerName": "NoCsrf"}),
        ("POST", "/api/ui/profiles/invites/redeem", {"inviteCode": "ABCDEFGHIJKLMNOP"}),
        ("POST", f"/api/ui/profiles/{_seg(pid)}", {"sellerName": "NoCsrf"}),
        ("DELETE", f"/api/ui/profiles/{_seg(pid)}", None),
        ("POST", f"/api/ui/profiles/{_seg(pid)}/invites", {"permissions": "READ"}),
        ("DELETE", f"/api/ui/profiles/{_seg(pid)}/invites/ABCDEFGH", None),
        ("DELETE", f"/api/ui/profiles/{_seg(pid)}/shares/{user.sub}", None),
        ("POST", f"/api/ui/profiles/{_seg(pid)}/transfer", {"newOwnerAccountId": user.sub}),
        ("POST", "/api/ui/catalogs", {"catalogName": "NoCsrf", "productName": "P", "priceCents": "100"}),
        ("PUT", f"/api/ui/catalogs/{_seg('CATALOG#' + str(uuid.uuid4()))}", {"catalogName": "NoCsrf"}),
        ("DELETE", f"/api/ui/catalogs/{_seg('CATALOG#' + str(uuid.uuid4()))}", None),
        ("POST", "/api/ui/campaigns", {"profileId": pid, "catalogId": "CATALOG#x", "campaignName": "NoCsrf"}),
        ("PATCH", f"/api/ui/campaigns/{_seg(cid)}", {"campaignName": "NoCsrf"}),
        ("DELETE", f"/api/ui/campaigns/{_seg(cid)}", None),
        ("POST", f"/api/ui/campaigns/{_seg(cid)}/orders", {"customerName": "NoCsrf"}),
        ("PATCH", f"/api/ui/campaigns/orders/{_seg(oid)}", {"customerName": "NoCsrf"}),
        ("DELETE", f"/api/ui/campaigns/orders/{_seg(oid)}", None),
        ("PUT", f"/api/ui/campaigns/{_seg(cid)}/public-settings", {"action": "disable"}),
        ("POST", f"/api/ui/admin/users/{user.sub}/reset-password", {"email": user.email}),
        ("POST", "/api/ui/admin/catalogs", {"catalogName": "NoCsrf"}),
    ]
    for method, path, form in cases:
        resp = _form_request(ctx, method, path, token=user.id_token, form=form, csrf=False, htmx=False)
        assert resp.status == 403, f"{method} {path} returned {resp.status}: {resp.raw}"
        assert resp.body["message"] == "Missing CSRF header", resp.raw


def test_ui_htmx_validation_returns_422_html_alert(ctx: LiveContext) -> None:
    user = ctx.make_user()

    bad_profile = _form_request(ctx, "POST", "/api/ui/profiles", token=user.id_token, form={"sellerName": "   "})
    assert bad_profile.status == 422, bad_profile.raw
    assert bad_profile.headers.get("content-type") == HTML_CONTENT_TYPE, bad_profile.headers
    assert 'role="alert"' in bad_profile.raw

    bad_account = _form_request(ctx, "POST", "/api/ui/account/profile", token=user.id_token, form={})
    assert bad_account.status == 422, bad_account.raw
    assert bad_account.headers.get("content-type") == HTML_CONTENT_TYPE, bad_account.headers
    assert 'role="alert"' in bad_account.raw


@security_contract(
    "GET /api/ui/account/home",
    "GET /api/ui/account/settings",
    "POST /api/ui/account/profile",
    "POST /api/ui/account/preferences",
    "GET /api/ui/account/security",
    "GET /api/ui/account/accept-invite",
    "GET /api/ui/account/units-placeholder",
)
def test_ui_account_routes_shell_html_and_xss_escaping(ctx: LiveContext) -> None:
    user = ctx.make_user()

    shell = _form_request(ctx, "GET", "/api/ui/account/shell", token=user.id_token, htmx=True)
    _assert_html_ok(shell)
    assert '<header class="kw-appbar">' in shell.raw

    home = _form_request(ctx, "GET", "/api/ui/account/home", token=user.id_token)
    _assert_html_ok(home)

    settings = _form_request(ctx, "GET", "/api/ui/account/settings", token=user.id_token)
    _assert_html_ok(settings)

    profile_post = _form_request(
        ctx,
        "POST",
        "/api/ui/account/profile",
        token=user.id_token,
        form={
            "givenName": XSS_PAYLOAD,
            "familyName": "Scout",
            "city": "Denver",
            "state": "CO",
            "unitType": "Pack",
            "unitNumber": "3149",
        },
    )
    _assert_html_ok(profile_post)
    _assert_xss_escaped(profile_post.raw)
    assert "kw:shell-refresh" in profile_post.headers.get("hx-trigger", "")

    prefs_post = _form_request(
        ctx,
        "POST",
        "/api/ui/account/preferences",
        token=user.id_token,
        form={"showReadOnlyProfilesPresent": "true", "showReadOnlyProfiles": "false"},
    )
    _assert_html_ok(prefs_post)
    assert "Preferences updated successfully" in prefs_post.raw

    for path in (
        "/api/ui/account/security",
        "/api/ui/account/accept-invite",
        "/api/ui/account/units-placeholder",
    ):
        resp = _form_request(ctx, "GET", path, token=user.id_token)
        _assert_html_ok(resp)


@security_contract(
    "GET /api/ui/payments",
    "POST /api/ui/payments/methods",
    "POST /api/ui/payments/methods/{name}",
    "DELETE /api/ui/payments/methods/{name}",
    "DELETE /api/ui/payments/methods/{name}/qr",
)
def test_ui_payments_routes(ctx: LiveContext) -> None:
    user = ctx.make_user()

    listed = _form_request(ctx, "GET", "/api/ui/payments", token=user.id_token)
    _assert_html_ok(listed)
    assert "Cash" in listed.raw

    method_name = f"Venmo{uuid.uuid4().hex[:6]}"
    created = _form_request(ctx, "POST", "/api/ui/payments/methods", token=user.id_token, form={"name": method_name})
    _assert_html_ok(created)
    assert method_name in created.raw

    renamed_name = f"{method_name}R"
    renamed = _form_request(
        ctx,
        "POST",
        f"/api/ui/payments/methods/{_seg(method_name)}",
        token=user.id_token,
        form={"newName": renamed_name},
    )
    _assert_html_ok(renamed)
    assert renamed_name in renamed.raw

    qr_upload = ctx.request(
        "POST", f"/api/v1/payments/methods/{_seg(renamed_name)}/qr-upload", token=user.id_token, body={}
    )
    assert qr_upload.status == 200, qr_upload.raw
    s3_key = qr_upload.body["s3Key"]
    ctx.s3_keys.add(s3_key)
    multipart_data, content_type = _multipart_post_body(qr_upload.body["fields"], PNG_1X1)
    s3_post = _raw_http(
        "POST", qr_upload.body["uploadUrl"], headers={"Content-Type": content_type}, data=multipart_data
    )
    assert s3_post.status in (200, 201, 204), s3_post.raw
    confirmed = ctx.request(
        "POST",
        f"/api/v1/payments/methods/{_seg(renamed_name)}/qr-confirm",
        token=user.id_token,
        body={"s3Key": s3_key},
    )
    assert confirmed.status == 200, confirmed.raw

    del_qr = _form_request(ctx, "DELETE", f"/api/ui/payments/methods/{_seg(renamed_name)}/qr", token=user.id_token)
    _assert_html_ok(del_qr)
    assert "QR code deleted successfully" in del_qr.raw

    del_method = _form_request(ctx, "DELETE", f"/api/ui/payments/methods/{_seg(renamed_name)}", token=user.id_token)
    _assert_html_ok(del_method)
    assert renamed_name not in del_method.raw


@security_contract(
    "GET /api/ui/profiles",
    "POST /api/ui/profiles",
    "POST /api/ui/profiles/invites/redeem",
    "GET /api/ui/profiles/{profileId}/shell",
    "GET /api/ui/profiles/{profileId}/campaigns-shell",
    "GET /api/ui/profiles/{profileId}/manage",
    "POST /api/ui/profiles/{profileId}",
    "DELETE /api/ui/profiles/{profileId}",
    "POST /api/ui/profiles/{profileId}/invites",
    "DELETE /api/ui/profiles/{profileId}/invites/{inviteCode}",
    "DELETE /api/ui/profiles/{profileId}/shares/{targetAccountId}",
    "POST /api/ui/profiles/{profileId}/transfer",
)
def test_ui_profiles_routes_xss_and_cross_tenant_404(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    collab = ctx.make_user()
    outsider = ctx.make_user()

    created_html = _form_request(
        ctx,
        "POST",
        "/api/ui/profiles",
        token=owner.id_token,
        form={"sellerName": XSS_PAYLOAD, "unitType": "Pack", "unitNumber": "3149"},
    )
    _assert_html_ok(created_html)
    _assert_xss_escaped(created_html.raw)

    mine = ctx.request("GET", "/api/v1/profiles", token=owner.id_token)
    assert mine.status == 200 and len(mine.body["profiles"]) == 1
    pid = mine.body["profiles"][0]["profileId"]
    ctx.profile_ids.add(pid)

    listed = _form_request(ctx, "GET", "/api/ui/profiles", token=owner.id_token)
    _assert_html_ok(listed)
    _assert_xss_escaped(listed.raw)

    shell = _form_request(ctx, "GET", f"/api/ui/profiles/{_seg(pid)}/shell", token=owner.id_token)
    _assert_html_ok(shell)
    campaigns_shell = _form_request(ctx, "GET", f"/api/ui/profiles/{_seg(pid)}/campaigns-shell", token=owner.id_token)
    _assert_html_ok(campaigns_shell)
    manage = _form_request(ctx, "GET", f"/api/ui/profiles/{_seg(pid)}/manage", token=owner.id_token)
    _assert_html_ok(manage)

    updated = _form_request(
        ctx,
        "POST",
        f"/api/ui/profiles/{_seg(pid)}",
        token=owner.id_token,
        form={"sellerName": "Renamed UI Scout"},
    )
    _assert_html_ok(updated)
    assert "Renamed UI Scout" in updated.raw

    outsider_checks = [
        _form_request(ctx, "GET", f"/api/ui/profiles/{_seg(pid)}/shell", token=outsider.id_token),
        _form_request(ctx, "GET", f"/api/ui/profiles/{_seg(pid)}/campaigns-shell", token=outsider.id_token),
        _form_request(ctx, "GET", f"/api/ui/profiles/{_seg(pid)}/manage", token=outsider.id_token),
        _form_request(ctx, "POST", f"/api/ui/profiles/{_seg(pid)}", token=outsider.id_token, form={"sellerName": "X"}),
        _form_request(ctx, "DELETE", f"/api/ui/profiles/{_seg(pid)}", token=outsider.id_token),
        _form_request(
            ctx, "POST", f"/api/ui/profiles/{_seg(pid)}/invites", token=outsider.id_token, form={"permissions": "READ"}
        ),
        _form_request(
            ctx,
            "POST",
            f"/api/ui/profiles/{_seg(pid)}/transfer",
            token=outsider.id_token,
            form={"newOwnerAccountId": outsider.sub},
        ),
    ]
    for resp in outsider_checks:
        assert resp.status == 404, f"Expected cross-tenant 404, got {resp.status}: {resp.raw[:300]}"

    inv_a = _form_request(
        ctx,
        "POST",
        f"/api/ui/profiles/{_seg(pid)}/invites",
        token=owner.id_token,
        form=[("permissions", "READ"), ("permissions", "WRITE"), ("expiresInDays", "7")],
    )
    _assert_html_ok(inv_a)
    invites_v1 = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}/invites", token=owner.id_token)
    assert invites_v1.status == 200 and len(invites_v1.body) == 1
    code_a = invites_v1.body[0]["inviteCode"]
    ctx.invite_codes.add(code_a)

    redeemed = _form_request(
        ctx,
        "POST",
        "/api/ui/profiles/invites/redeem",
        token=collab.id_token,
        form={"inviteCode": code_a},
    )
    _assert_html_ok(redeemed)
    assert "Successfully accepted!" in redeemed.raw

    inv_b = _form_request(
        ctx,
        "POST",
        f"/api/ui/profiles/{_seg(pid)}/invites",
        token=owner.id_token,
        form=[("permissions", "READ"), ("expiresInDays", "7")],
    )
    _assert_html_ok(inv_b)
    invites_b = ctx.request("GET", f"/api/v1/profiles/{_seg(pid)}/invites", token=owner.id_token)
    code_b = invites_b.body[0]["inviteCode"]
    ctx.invite_codes.add(code_b)

    del_inv = _form_request(ctx, "DELETE", f"/api/ui/profiles/{_seg(pid)}/invites/{_seg(code_b)}", token=owner.id_token)
    _assert_html_ok(del_inv)
    assert "Invite deleted" in del_inv.raw

    revoked = _form_request(
        ctx,
        "DELETE",
        f"/api/ui/profiles/{_seg(pid)}/shares/{_seg(collab.sub)}",
        token=owner.id_token,
    )
    _assert_html_ok(revoked)
    assert "Access revoked" in revoked.raw

    ctx.share_profile(owner, pid, collab.email, ["READ"])
    transferred = _form_request(
        ctx,
        "POST",
        f"/api/ui/profiles/{_seg(pid)}/transfer",
        token=owner.id_token,
        form={"newOwnerAccountId": collab.account_id},
    )
    _assert_html_ok(transferred)
    assert "hx-redirect" not in transferred.headers
    assert json.loads(transferred.headers["hx-trigger"])["kw:navigate"]["path"] == "/scouts"

    deleted = _form_request(ctx, "DELETE", f"/api/ui/profiles/{_seg(pid)}", token=collab.id_token)
    _assert_html_ok(deleted)
    assert "hx-redirect" not in deleted.headers
    assert json.loads(deleted.headers["hx-trigger"])["kw:navigate"]["path"] == "/scouts"


@security_contract(
    "GET /api/ui/catalogs",
    "GET /api/ui/catalogs/{catalogId}/preview",
    "POST /api/ui/catalogs",
    "PUT /api/ui/catalogs/{catalogId}",
    "DELETE /api/ui/catalogs/{catalogId}",
)
def test_ui_catalogs_routes(ctx: LiveContext) -> None:
    owner = ctx.make_user()

    created = _form_request(
        ctx,
        "POST",
        "/api/ui/catalogs",
        token=owner.id_token,
        form=[
            ("catalogName", "UI Popcorn Catalog"),
            ("productName", "Caramel Tin"),
            ("priceCents", "3000"),
        ],
    )
    _assert_html_ok(created, status=201)
    assert "UI Popcorn Catalog" in created.raw

    mine = _eventually(
        lambda: ctx.request("GET", "/api/v1/catalogs/mine", token=owner.id_token),
        lambda r: r.status == 200 and len(r.body) == 1,
    )
    assert mine.status == 200 and len(mine.body) == 1
    cid = mine.body[0]["catalogId"]
    prod_id = mine.body[0]["products"][0]["productId"]
    ctx.catalog_ids.add(cid)

    listed_mine = _form_request(ctx, "GET", "/api/ui/catalogs?tab=mine", token=owner.id_token)
    _assert_html_ok(listed_mine)
    assert "UI Popcorn Catalog" in listed_mine.raw

    listed_managed = _form_request(ctx, "GET", "/api/ui/catalogs?tab=managed", token=owner.id_token)
    _assert_html_ok(listed_managed)

    preview = _form_request(ctx, "GET", f"/api/ui/catalogs/{_seg(cid)}/preview", token=owner.id_token)
    _assert_html_ok(preview)
    assert "Caramel Tin" in preview.raw

    updated = _form_request(
        ctx,
        "PUT",
        f"/api/ui/catalogs/{_seg(cid)}",
        token=owner.id_token,
        form=[
            ("catalogName", "UI Popcorn Catalog v2"),
            ("productId", prod_id),
            ("productName", "Caramel Tin XL"),
            ("priceCents", "3500"),
        ],
    )
    _assert_html_ok(updated)
    assert "Catalog updated." in updated.raw

    deleted = _form_request(ctx, "DELETE", f"/api/ui/catalogs/{_seg(cid)}", token=owner.id_token)
    _assert_html_ok(deleted)
    assert "Catalog deleted." in deleted.raw


@security_contract(
    "GET /api/ui/campaigns/create",
    "GET /api/ui/campaigns/by-profile/{profileId}",
    "POST /api/ui/campaigns",
    "GET /api/ui/campaigns/orders/{orderId}/edit",
    "PATCH /api/ui/campaigns/orders/{orderId}",
    "DELETE /api/ui/campaigns/orders/{orderId}",
    "GET /api/ui/campaigns/{campaignId}/shell",
    "GET /api/ui/campaigns/{campaignId}/orders",
    "GET /api/ui/campaigns/{campaignId}/orders/new",
    "POST /api/ui/campaigns/{campaignId}/orders",
    "GET /api/ui/campaigns/{campaignId}/summary",
    "GET /api/ui/campaigns/{campaignId}/reports",
    "GET /api/ui/campaigns/{campaignId}/settings",
    "GET /api/ui/campaigns/{campaignId}/catalog-options",
    "GET /api/ui/campaigns/{campaignId}/public-settings",
    "PUT /api/ui/campaigns/{campaignId}/public-settings",
    "PATCH /api/ui/campaigns/{campaignId}",
    "DELETE /api/ui/campaigns/{campaignId}",
)
def test_ui_campaigns_and_orders_routes_and_cross_tenant_404(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    reader = ctx.make_user()
    outsider = ctx.make_user()
    profile = ctx.create_profile(owner, sellerName="Campaign Scout")
    pid = profile["profileId"]
    ctx.share_profile(owner, pid, reader.email, ["READ"])
    catalog = ctx.create_catalog(owner, products=[{"productName": "Kettle Corn", "priceCents": 1500}])
    cat_id = catalog["catalogId"]
    prod_id = catalog["products"][0]["productId"]

    create_page = _form_request(ctx, "GET", "/api/ui/campaigns/create", token=owner.id_token)
    _assert_html_ok(create_page)

    created_camp = _form_request(
        ctx,
        "POST",
        "/api/ui/campaigns",
        token=owner.id_token,
        form={
            "profileId": pid,
            "catalogId": cat_id,
            "campaignName": "UI Fall Sale",
            "campaignYear": "2026",
        },
    )
    _assert_html_ok(created_camp)
    assert "hx-redirect" not in created_camp.headers
    assert json.loads(created_camp.headers["hx-trigger"])["kw:navigate"]["path"].startswith("/scouts/")

    camps = ctx.request("GET", f"/api/v1/campaigns/by-profile/{_seg(pid)}", token=owner.id_token)
    assert camps.status == 200 and len(camps.body["campaigns"]) == 1
    cid = camps.body["campaigns"][0]["campaignId"]
    ctx.campaign_keys.add((pid, cid))

    by_profile = _form_request(ctx, "GET", f"/api/ui/campaigns/by-profile/{_seg(pid)}", token=owner.id_token)
    _assert_html_ok(by_profile)
    assert "UI Fall Sale" in by_profile.raw

    shell = _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/shell", token=owner.id_token)
    _assert_html_ok(shell)

    new_order_page = _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/orders/new", token=owner.id_token)
    _assert_html_ok(new_order_page)

    created_order = _form_request(
        ctx,
        "POST",
        f"/api/ui/campaigns/{_seg(cid)}/orders",
        token=owner.id_token,
        form=[
            ("customerName", XSS_PAYLOAD),
            ("orderDate", "2026-12-26"),
            ("paymentMethod", "Cash"),
            ("productId", prod_id),
            ("quantity", "2"),
        ],
    )
    _assert_html_ok(created_order)
    assert "hx-redirect" not in created_order.headers
    assert json.loads(created_order.headers["hx-trigger"])["kw:navigate"]["path"].endswith("/orders")

    orders_v1 = ctx.request("GET", f"/api/v1/campaigns/{_seg(cid)}/orders", token=owner.id_token)
    assert orders_v1.status == 200 and len(orders_v1.body["orders"]) == 1
    oid = orders_v1.body["orders"][0]["orderId"]

    orders_ui = _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/orders", token=owner.id_token)
    _assert_html_ok(orders_ui)
    _assert_xss_escaped(orders_ui.raw)

    edit_page = _form_request(ctx, "GET", f"/api/ui/campaigns/orders/{_seg(oid)}/edit", token=owner.id_token)
    _assert_html_ok(edit_page)

    updated_order = _form_request(
        ctx,
        "PATCH",
        f"/api/ui/campaigns/orders/{_seg(oid)}",
        token=owner.id_token,
        form=[
            ("customerName", "Safe Buyer"),
            ("paymentMethod", "Cash"),
            ("productId", prod_id),
            ("quantity", "3"),
        ],
    )
    _assert_html_ok(updated_order)
    assert "hx-redirect" not in updated_order.headers
    assert json.loads(updated_order.headers["hx-trigger"])["kw:navigate"]["path"].endswith("/orders")

    summary = _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/summary", token=owner.id_token)
    _assert_html_ok(summary)
    reports = _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/reports", token=owner.id_token)
    _assert_html_ok(reports)
    settings = _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/settings", token=owner.id_token)
    _assert_html_ok(settings)
    catalog_opts = _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/catalog-options", token=owner.id_token)
    _assert_html_ok(catalog_opts)
    pub_get = _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/public-settings", token=owner.id_token)
    _assert_html_ok(pub_get)

    pub_put = _form_request(
        ctx,
        "PUT",
        f"/api/ui/campaigns/{_seg(cid)}/public-settings",
        token=owner.id_token,
        form=[
            ("action", "enable"),
            ("allowedPaymentMethods", "Cash"),
            ("paymentAckAccepted", "on"),
            ("disclosureAckAccepted", "on"),
        ],
    )
    _assert_html_ok(pub_put)
    assert "Public orders enabled." in pub_put.raw

    patched_camp = _form_request(
        ctx,
        "PATCH",
        f"/api/ui/campaigns/{_seg(cid)}",
        token=owner.id_token,
        form={"campaignName": "UI Fall Sale v2", "catalogId": cat_id, "isActive": "on"},
    )
    _assert_html_ok(patched_camp)
    assert "Campaign updated." in patched_camp.raw

    outsider_404s = [
        _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/shell", token=outsider.id_token),
        _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/orders", token=outsider.id_token),
        _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/summary", token=outsider.id_token),
        _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/reports", token=outsider.id_token),
        _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/settings", token=outsider.id_token),
        _form_request(ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/catalog-options", token=outsider.id_token),
        _form_request(ctx, "GET", f"/api/ui/campaigns/orders/{_seg(oid)}/edit", token=outsider.id_token),
        _form_request(
            ctx, "PATCH", f"/api/ui/campaigns/orders/{_seg(oid)}", token=outsider.id_token, form={"customerName": "X"}
        ),
        _form_request(ctx, "DELETE", f"/api/ui/campaigns/orders/{_seg(oid)}", token=outsider.id_token),
        _form_request(ctx, "DELETE", f"/api/ui/campaigns/{_seg(cid)}", token=outsider.id_token),
    ]
    for resp in outsider_404s:
        assert resp.status == 404, f"Expected cross-tenant 404, got {resp.status}: {resp.raw[:300]}"

    reader_catalog_opts = _form_request(
        ctx, "GET", f"/api/ui/campaigns/{_seg(cid)}/catalog-options", token=reader.id_token
    )
    assert reader_catalog_opts.status == 403, f"Expected read-only 403, got {reader_catalog_opts.status}"

    del_order = _form_request(ctx, "DELETE", f"/api/ui/campaigns/orders/{_seg(oid)}", token=owner.id_token)
    _assert_html_ok(del_order)
    assert "Order deleted." in del_order.raw

    del_camp = _form_request(ctx, "DELETE", f"/api/ui/campaigns/{_seg(cid)}", token=owner.id_token)
    _assert_html_ok(del_camp)
    assert "hx-redirect" not in del_camp.headers
    assert json.loads(del_camp.headers["hx-trigger"])["kw:navigate"]["path"].endswith("/campaigns")


@security_contract(
    "GET /api/ui/admin/shell",
    "GET /api/ui/admin/users/search",
    "POST /api/ui/admin/users/{accountId}/reset-password",
    "GET /api/ui/admin/catalogs",
    "POST /api/ui/admin/catalogs",
    "PUT /api/ui/admin/catalogs/{catalogId}",
    "GET /api/ui/admin/system-info",
    "GET /api/ui/admin/users/{accountId}/shell",
    "GET /api/ui/admin/users/{accountId}/tab/{tabName}",
)
def test_ui_admin_rbac_mfa_routes_and_read_after_write(ctx: LiveContext, admin_mfa: LiveUser) -> None:
    non_admin = ctx.make_user()
    admin_no_mfa = ctx.make_user(groups=("ADMIN",), totp=False)
    target = ctx.make_user()
    target_profile = ctx.create_profile(target, sellerName="Admin Target Scout")
    target_catalog = ctx.create_catalog(target, name="Admin Target Catalog")
    ctx.create_campaign(target, target_profile["profileId"], target_catalog["catalogId"], name="Admin Target Sale")
    ctx.share_profile(target, target_profile["profileId"], non_admin.email, ["READ"])

    admin_checks = [
        ("GET", "/api/ui/admin/shell", None),
        ("GET", f"/api/ui/admin/users/search?q={_seg(target.sub)}", None),
        ("POST", f"/api/ui/admin/users/{target.sub}/reset-password", {"email": target.email}),
        ("GET", "/api/ui/admin/catalogs", None),
        ("POST", "/api/ui/admin/catalogs", {"catalogName": "Blocked", "productName": "P", "priceCents": "100"}),
        (
            "PUT",
            f"/api/ui/admin/catalogs/{_seg(target_catalog['catalogId'])}",
            {"catalogName": "Blocked", "productName": "P", "priceCents": "100"},
        ),
        ("GET", "/api/ui/admin/system-info", None),
        ("GET", f"/api/ui/admin/users/{target.sub}/shell", None),
        ("GET", f"/api/ui/admin/users/{target.sub}/tab/profiles", None),
    ]
    for method, path, form in admin_checks:
        denied = _form_request(ctx, method, path, token=non_admin.id_token, form=form)
        assert denied.status == 403, f"Non-admin {method} {path} returned {denied.status}: {denied.raw}"
        assert denied.body["errorCode"] == "FORBIDDEN"

        mfa_gate = _form_request(ctx, method, path, token=admin_no_mfa.id_token, form=form)
        _assert_mfa_required_response(mfa_gate)

    assert _decode_jwt_payload(admin_mfa.id_token).get("mfa") is True

    shell = _form_request(ctx, "GET", "/api/ui/admin/shell", token=admin_mfa.id_token)
    _assert_html_ok(shell)

    search = _form_request(ctx, "GET", f"/api/ui/admin/users/search?q={_seg(target.sub)}", token=admin_mfa.id_token)
    _assert_html_ok(search)
    assert target.email in search.raw

    sys_info = _form_request(ctx, "GET", "/api/ui/admin/system-info", token=admin_mfa.id_token)
    _assert_html_ok(sys_info)

    user_shell = _form_request(ctx, "GET", f"/api/ui/admin/users/{target.sub}/shell", token=admin_mfa.id_token)
    _assert_html_ok(user_shell)

    for tab_name in ("profiles", "catalogs", "campaigns", "shares"):
        tab_resp = _form_request(
            ctx,
            "GET",
            f"/api/ui/admin/users/{target.sub}/tab/{tab_name}",
            token=admin_mfa.id_token,
        )
        _assert_html_ok(tab_resp)

    unique_name = f"UI Managed {uuid.uuid4().hex[:8]}"
    created_cat = _form_request(
        ctx,
        "POST",
        "/api/ui/admin/catalogs",
        token=admin_mfa.id_token,
        form=[
            ("catalogName", unique_name),
            ("isPublic", "true"),
            ("productName", "Managed Tin"),
            ("priceCents", "2500"),
        ],
    )
    _assert_html_ok(created_cat)
    assert created_cat.headers.get("cache-control") == "no-store"
    assert unique_name in created_cat.raw
    match = CATALOG_ID_RE.search(created_cat.raw)
    assert match is not None, created_cat.raw[:500]
    managed_id = unquote(match.group(0))
    ctx.catalog_ids.add(managed_id)

    updated_name = f"{unique_name} Updated"
    updated_cat = _form_request(
        ctx,
        "PUT",
        f"/api/ui/admin/catalogs/{_seg(managed_id)}",
        token=admin_mfa.id_token,
        form=[
            ("catalogName", updated_name),
            ("isPublic", "true"),
            ("productName", "Managed Tin Updated"),
            ("description", "Fresh description"),
            ("priceCents", "2600"),
        ],
    )
    _assert_html_ok(updated_cat)
    assert updated_name in updated_cat.raw

    cat_list = _form_request(ctx, "GET", "/api/ui/admin/catalogs", token=admin_mfa.id_token)
    _assert_html_ok(cat_list)
    assert cat_list.headers.get("cache-control") == "no-store"
    assert updated_name in cat_list.raw

    reset = _form_request(
        ctx,
        "POST",
        f"/api/ui/admin/users/{target.sub}/reset-password",
        token=admin_mfa.id_token,
        form={},
    )
    _assert_html_ok(reset)
    assert "Password reset email sent" in reset.raw


def test_public_offers_and_receipts_htmx_vs_json_content_negotiation(ctx: LiveContext) -> None:
    owner = ctx.make_user()
    catalog = ctx.create_catalog(owner, products=[{"productName": "Sea Salt", "priceCents": 600}])
    prod_id = catalog["products"][0]["productId"]
    profile = ctx.create_profile(owner, sellerName="Public UI Seller")
    campaign = ctx.create_campaign(owner, profile["profileId"], catalog["catalogId"], name="Public UI Sale")
    cid = campaign["campaignId"]
    bare_cid = cid.split("#", 1)[1]
    share_token = ctx.enable_public_orders(owner, cid)

    offer_json = _form_request(ctx, "GET", f"/api/public/offers/{_seg(cid)}/{share_token}", csrf=False, htmx=False)
    assert offer_json.status == 200, offer_json.raw
    assert offer_json.headers.get("content-type", "").startswith("application/json")
    assert offer_json.body["campaignId"] == bare_cid

    offer_html = _form_request(ctx, "GET", f"/api/public/offers/{_seg(cid)}/{share_token}", csrf=False, htmx=True)
    _assert_html_ok(offer_html)
    assert "Sea Salt" in offer_html.raw

    missing_json = _form_request(ctx, "GET", f"/api/public/offers/{_seg(cid)}/bad-token", csrf=False, htmx=False)
    assert missing_json.status == 404
    assert missing_json.headers.get("content-type", "").startswith("application/json")

    missing_html = _form_request(ctx, "GET", f"/api/public/offers/{_seg(cid)}/bad-token", csrf=False, htmx=True)
    _assert_html_ok(missing_html, status=404)

    order_json = ctx.request(
        "POST",
        f"/api/public/offers/{_seg(cid)}/{share_token}/orders",
        body={
            "acknowledgementsAccepted": True,
            "firstName": "Json",
            "lastName": "Buyer",
            "phone": "3035550199",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": prod_id, "quantity": 1}],
        },
        csrf=False,
    )
    assert order_json.status == 201, order_json.raw
    assert order_json.headers.get("content-type", "").startswith("application/json")
    _, _, order_suffix, receipt_token = order_json.body["receiptUrl"].strip("/").split("/")

    missing_contact_html = _form_request(
        ctx,
        "POST",
        f"/api/public/offers/{_seg(cid)}/{share_token}/orders",
        form={
            "acknowledgementsAccepted": "true",
            "firstName": "Htmx",
            "lastName": "Buyer",
            "paymentMethod": "Cash",
            f"qty_{prod_id}": "2",
        },
        csrf=False,
        htmx=True,
    )
    _assert_html_ok(missing_contact_html, status=422)
    assert "Please provide a phone number or a complete address" in missing_contact_html.raw

    order_html = _form_request(
        ctx,
        "POST",
        f"/api/public/offers/{_seg(cid)}/{share_token}/orders",
        form={
            "acknowledgementsAccepted": "true",
            "firstName": "Htmx",
            "lastName": "Buyer",
            "phone": "3035550199",
            "paymentMethod": "Cash",
            f"qty_{prod_id}": "2",
        },
        csrf=False,
        htmx=True,
    )
    _assert_html_ok(order_html, status=201)

    rec_json = _form_request(
        ctx,
        "GET",
        f"/api/public/receipts/{bare_cid}/{order_suffix}/{receipt_token}",
        csrf=False,
        htmx=False,
    )
    assert rec_json.status == 200, rec_json.raw
    assert rec_json.headers.get("content-type", "").startswith("application/json")
    assert rec_json.body["totalAmountCents"] == 600

    rec_html = _form_request(
        ctx,
        "GET",
        f"/api/public/receipts/{bare_cid}/{order_suffix}/{receipt_token}",
        csrf=False,
        htmx=True,
    )
    _assert_html_ok(rec_html)
    assert "Sea Salt" in rec_html.raw
