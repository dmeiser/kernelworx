# cspell:ignore doseq borderless
from __future__ import annotations

import json
import re
import urllib.parse
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from src.handlers import admin_operations, rest_admin, ui_admin
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode
from src.utils.http_router import HttpRequest
from src.utils.memory_cache import catalog_cache

ADMIN_SUB = "admin-sub-1"
ADMIN_CLAIMS = {"sub": ADMIN_SUB, "cognito:groups": ["ADMIN"], "mfa": True, "token_use": "id"}
NON_ADMIN_CLAIMS = {"sub": ADMIN_SUB, "cognito:groups": ["USER"], "mfa": True, "token_use": "id"}
NO_MFA_CLAIMS = {"sub": ADMIN_SUB, "cognito:groups": ["ADMIN"], "token_use": "id"}

EXPECTED_UI_ROUTES = {
    ("GET", "/api/ui/admin/shell"),
    ("GET", "/api/ui/admin/users/search"),
    ("POST", "/api/ui/admin/users/{accountId}/reset-password"),
    ("GET", "/api/ui/admin/catalogs"),
    ("POST", "/api/ui/admin/catalogs"),
    ("PUT", "/api/ui/admin/catalogs/{catalogId}"),
    ("GET", "/api/ui/admin/system-info"),
    ("GET", "/api/ui/admin/users/{accountId}/shell"),
    ("GET", "/api/ui/admin/users/{accountId}/tab/{tabName}"),
}


def _event(
    method: str,
    path: str,
    *,
    body: Any = None,
    raw_body: str | None = None,
    content_type: str = "application/json",
    query: dict[str, str] | None = None,
    claims: dict[str, Any] | None = ADMIN_CLAIMS,
    htmx: bool = True,
    csrf: bool = True,
    stage: str | None = None,
    with_rc: bool = True,
) -> dict[str, Any]:
    headers: dict[str, str] = {"Content-Type": content_type}
    if csrf:
        headers["X-Requested-With"] = "fetch"
    if htmx:
        headers["HX-Request"] = "true"
    if raw_body is None and body is not None:
        raw_body = json.dumps(body)
    event: dict[str, Any] = {"httpMethod": method, "path": path, "headers": headers}
    if with_rc:
        rc: dict[str, Any] = {
            "requestId": "req-ui-1",
            "authorizer": {"claims": claims} if claims is not None else {},
        }
        if stage is not None:
            rc["stage"] = stage
        event["requestContext"] = rc
    if raw_body is not None:
        event["body"] = raw_body
    if query is not None:
        event["queryStringParameters"] = query
    return event


def _call(method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    return rest_admin.lambda_handler(_event(method, path, **kwargs), None)


def _form_call(method: str, path: str, form: Any, **kwargs: Any) -> dict[str, Any]:
    encoded = urllib.parse.urlencode(form, doseq=True)
    return _call(method, path, raw_body=encoded, content_type="application/x-www-form-urlencoded", **kwargs)


def _plain_text(body: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()


@pytest.fixture(autouse=True)
def _clean_caches(dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("USER_POOL_ID", "test-pool-id")
    catalog_cache.clear()
    yield
    catalog_cache.clear()


class TestUiRouteRegistrationAndSecurity:
    def test_route_specs_exact_and_flags(self) -> None:
        specs = [s for s in rest_admin.router.list_routes() if s.pattern.startswith("/api/ui/admin/")]
        assert len(specs) == 9
        assert {(s.method, s.pattern) for s in specs} == EXPECTED_UI_ROUTES
        for spec in specs:
            assert spec.auth == "cognito"
            assert spec.require_admin is True
            assert spec.require_mfa is True
            assert spec.cache_control == "no-store"

    def test_phase1_router_untouched_and_v1_still_dispatches(self) -> None:
        specs = [s for s in rest_admin.router.list_routes() if s.pattern.startswith("/api/v1/admin/")]
        assert len(specs) == 14
        with patch.object(rest_admin, "admin_list_users", return_value={"users": []}) as m:
            resp = _call("GET", "/api/v1/admin/users", htmx=False)
        assert resp["statusCode"] == 200
        assert json.loads(resp["body"]) == {"users": []}
        assert m.call_count == 1

    @pytest.mark.parametrize(
        "path",
        [
            "/api/ui/admin/shell",
            "/api/ui/admin/users/search",
            "/api/ui/admin/catalogs",
            "/api/ui/admin/system-info",
            "/api/ui/admin/users/ACCOUNT%23u1/shell",
            "/api/ui/admin/users/ACCOUNT%23u1/tab/profiles",
        ],
    )
    def test_get_routes_auth_enforcement(self, path: str) -> None:
        assert _call("GET", path, claims={}, htmx=False)["statusCode"] == 401
        assert _call("GET", path, claims=NON_ADMIN_CLAIMS, htmx=False)["statusCode"] == 403
        no_mfa = _call("GET", path, claims=NO_MFA_CLAIMS, htmx=False)
        assert no_mfa["statusCode"] == 403
        assert json.loads(no_mfa["body"])["errorCode"] == ErrorCode.MFA_REQUIRED

    def test_post_routes_auth_and_csrf_enforcement(self) -> None:
        post_paths = [
            ("/api/ui/admin/users/ACCOUNT%23u1/reset-password", {"email": "a@b.com"}),
            ("/api/ui/admin/catalogs", {"catalogName": "X", "products": [{"productName": "P", "priceCents": 100}]}),
        ]
        for path, body in post_paths:
            assert _call("POST", path, body=body, csrf=False, htmx=False)["statusCode"] == 403
            assert _call("POST", path, body=body, claims=NON_ADMIN_CLAIMS, htmx=False)["statusCode"] == 403
            assert _call("POST", path, body=body, claims=NO_MFA_CLAIMS, htmx=False)["statusCode"] == 403
            assert _call("POST", path, body=body, claims={}, htmx=False)["statusCode"] == 401

    def test_all_ui_responses_no_store_and_html(self) -> None:
        responses = [
            _call("GET", "/api/ui/admin/shell"),
            _call("GET", "/api/ui/admin/users/search"),
            _call("GET", "/api/ui/admin/catalogs"),
            _call("GET", "/api/ui/admin/system-info"),
            _call("GET", "/api/ui/admin/users/acc1/shell"),
            _call("GET", "/api/ui/admin/users/acc1/tab/profiles"),
        ]
        for resp in responses:
            assert resp["statusCode"] == 200, resp["body"]
            assert resp["headers"]["Cache-Control"] == "no-store"
            assert resp["headers"]["Content-Type"].startswith("text/html")
            assert "Vary" in resp["headers"]

    def test_admin_operations_lambda_delegates_ui_http_events(self) -> None:
        resp = admin_operations.lambda_handler(_event("GET", "/api/ui/admin/shell"), None)
        assert resp["statusCode"] == 200
        assert "Admin Console" in resp["body"]

    def test_lambda_handler_stage_and_context_variants(self) -> None:
        staged = _call("GET", "/api/ui/admin/shell", stage="v1")
        assert staged["statusCode"] == 200

        staged_v1 = _call("GET", "/api/v1/admin/shell", stage="v1", htmx=False)
        assert staged_v1["statusCode"] == 404

        no_stage_key = _call("GET", "/api/ui/admin/shell", htmx=False)
        assert no_stage_key["statusCode"] == 200

        ev = _event("GET", "/api/ui/admin/shell", with_rc=False)
        direct = rest_admin.lambda_handler(ev, None)
        assert direct["statusCode"] == 401

        ui_v1 = rest_admin.lambda_handler(_event("GET", "/v1/api/ui/admin/system-info", stage="v1"), None)
        assert ui_v1["statusCode"] == 200


class TestAdminShellAndSearchUi:
    def test_shell_structure(self) -> None:
        body = _call("GET", "/api/ui/admin/shell")["body"]
        assert "Admin Console" in body
        assert (
            "<strong>Administrator Access:</strong> You have elevated privileges. Use this console responsibly." in body
        )
        assert 'role="tablist"' in body
        assert body.count('role="tab"') == 3
        assert 'id="kw-admin-tab-panel" class="kw-paper kw-paper--padded kw-paper--padded-fixed"' in body
        assert 'class="kw-admin-page-header"' in body
        assert 'class="kw-admin-tabpanel"' in body
        assert 'hx-get="/api/ui/admin/users/search"' in body
        assert 'hx-get="/api/ui/admin/catalogs"' in body
        assert 'hx-get="/api/ui/admin/system-info"' in body
        assert 'hx-target="#kw-admin-tab-panel"' in body
        assert "Search User" in body
        assert 'name="q"' in body
        assert 'hx-post="/api/ui/admin/users/' not in body

    def test_search_without_q_and_blank_q(self) -> None:
        no_q = _call("GET", "/api/ui/admin/users/search")
        assert "Search User" in no_q["body"]
        assert "kw-admin-search-results" in no_q["body"]

        with patch.object(rest_admin, "admin_search_user") as m:
            blank = _call("GET", "/api/ui/admin/users/search", query={"q": "   "})
        m.assert_not_called()
        assert blank["statusCode"] == 200
        assert "Search for a user by email, name, or account ID" in blank["body"]

    def test_search_results_render_table_actions_and_xss_escape(self) -> None:
        users = [
            {
                "accountId": "ACCOUNT#u1",
                "email": "alex@example.com",
                "displayName": "Alex <b>Scout</b>",
                "status": "CONFIRMED",
                "enabled": True,
                "isAdmin": True,
                "createdAt": "2026-01-05T10:00:00Z",
            },
            {
                "accountId": "ACCOUNT#u2",
                "email": "casey@example.com",
                "displayName": None,
                "status": "UNCONFIRMED",
                "enabled": True,
                "isAdmin": False,
                "createdAt": None,
            },
            {
                "accountId": "acc3",
                "email": "sam@example.com",
                "displayName": "Sam",
                "status": "FORCE_CHANGE_PASSWORD",
                "enabled": False,
                "isAdmin": False,
                "createdAt": "bad-date",
            },
            {
                "accountId": "acc4",
                "email": "jo@example.com",
                "status": "OTHER",
                "enabled": True,
            },
        ]
        with patch.object(rest_admin, "admin_search_user", return_value=users) as m:
            resp = _call("GET", "/api/ui/admin/users/search", query={"q": " scout "})
        assert resp["statusCode"] == 200
        body = resp["body"]
        assert m.call_args[0][0]["arguments"] == {"query": "scout"}
        assert m.call_args[0][0]["info"]["fieldName"] == "adminSearchUser"
        assert m.call_args[0][0]["identity"]["claims"]["mfa"] is True
        assert m.call_args[0][0]["identity"]["claims"]["cognito:groups"] == ["ADMIN"]
        assert "alex@example.com" in body
        assert "Alex &lt;b&gt;Scout&lt;/b&gt;" in body
        assert "Alex <b>Scout</b>" not in body
        assert 'data-nav="/admin/user-data/ACCOUNT%23u1"' in body
        assert 'hx-post="/api/ui/admin/users/ACCOUNT%23u1/reset-password"' in body
        assert "hx-vals" not in body
        assert 'id="kw-admin-user-action-error"' in body
        assert 'aria-label="Reset password for alex@example.com"' in body
        assert "kw-icon-btn kw-icon-btn--xs" in body
        assert "kw-table-wrap--borderless" in body
        assert 'aria-label="Delete user alex@example.com"' in body
        assert (
            '<kw-account-purge-stepper data-mode="admin" data-account-id="ACCOUNT#u1" data-email="alex@example.com">'
            in body
        )
        assert "Catalogs are preserved" in body or "Catalogs were preserved" in body
        assert "Active" in body
        assert "Unconfirmed" in body
        assert "Disabled" in body
        assert "Password Reset" in body or "OTHER" in body
        assert "Admin" in body and "User" in body
        assert "1/5/2026" in body
        assert "—" in body
        assert "Found 4 users matching" in _plain_text(body)
        assert (
            body.index("alex@example.com")
            < body.index("casey@example.com")
            < body.index("jo@example.com")
            < body.index("sam@example.com")
        )

    def test_search_single_and_empty_results(self) -> None:
        single = [
            {"accountId": "u1", "email": "only@example.com", "status": "CONFIRMED", "enabled": True, "isAdmin": False}
        ]
        with patch.object(rest_admin, "admin_search_user", return_value=single):
            resp = _call("GET", "/api/ui/admin/users/search", query={"q": "only"})
        assert resp["statusCode"] == 200
        assert "only@example.com" in resp["body"]
        assert "Found 1 users matching &#34;only&#34;" in _plain_text(resp["body"])

        with patch.object(rest_admin, "admin_search_user", return_value=[]):
            empty = _call("GET", "/api/ui/admin/users/search", query={"q": "nobody"})
        assert empty["statusCode"] == 200
        assert "No user found matching" in empty["body"]
        assert "nobody" in empty["body"]

    def test_search_real_legacy_short_query_returns_validation_alert(self) -> None:
        htmx_resp = _call("GET", "/api/ui/admin/users/search", query={"q": "ab"})
        assert htmx_resp["statusCode"] == 422
        assert "kw-callout--error" in htmx_resp["body"]

        json_resp = _call("GET", "/api/ui/admin/users/search", query={"q": "ab"}, htmx=False)
        assert json_resp["statusCode"] == 400
        assert json.loads(json_resp["body"])["errorCode"] == ErrorCode.INVALID_INPUT

    def test_search_prefers_dynamodb_created_at_over_cognito(self) -> None:
        tables.accounts.put_item(
            Item={"accountId": "ACCOUNT#u-seeded", "email": "seed@example.com", "createdAt": "2026-08-01T10:00:00Z"}
        )
        users = [
            {
                "accountId": "ACCOUNT#u-seeded",
                "email": "seed@example.com",
                "displayName": "Seeded User",
                "status": "CONFIRMED",
                "enabled": True,
                "isAdmin": False,
                "createdAt": "2026-12-25T10:00:00Z",
            }
        ]
        with patch.object(rest_admin, "admin_search_user", return_value=users):
            resp = _call("GET", "/api/ui/admin/users/search", query={"q": "seed"})
        assert resp["statusCode"] == 200
        assert "8/1/2026" in resp["body"]
        assert "12/25/2026" not in resp["body"]

    def test_admin_shell_amr_tripwire_banner_conditional(self) -> None:
        without_amr = _call("GET", "/api/ui/admin/shell")
        assert without_amr["statusCode"] == 200
        assert 'data-testid="amr-tripwire-banner"' not in without_amr["body"]

        amr_claims = {**ADMIN_CLAIMS, "amr": ["pwd"]}
        with_amr = _call("GET", "/api/ui/admin/shell", claims=amr_claims)
        assert with_amr["statusCode"] == 200
        assert 'data-testid="amr-tripwire-banner"' in with_amr["body"]

    def test_reset_password_body_form_query_and_lookup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        tables.accounts.put_item(Item={"accountId": "ACCOUNT#u1", "email": "body@example.com"})
        with patch.object(rest_admin, "admin_reset_user_password", return_value=True) as m:
            r1 = _call("POST", "/api/ui/admin/users/ACCOUNT%23u1/reset-password", body={"email": "body@example.com"})
        assert r1["statusCode"] == 200
        assert r1["headers"]["Cache-Control"] == "no-store"
        assert 'hx-swap-oob="innerHTML"' in r1["body"]
        assert "Password reset email sent to body@example.com" in r1["body"]
        assert m.call_args[0][0]["arguments"] == {"email": "body@example.com"}
        assert m.call_args[0][0]["info"]["fieldName"] == "adminResetUserPassword"

        mismatch = _call("POST", "/api/ui/admin/users/ACCOUNT%23u1/reset-password", body={"email": "other@example.com"})
        assert mismatch["statusCode"] == 422

        tables.accounts.put_item(Item={"accountId": "ACCOUNT#u2", "email": "form@example.com"})
        tables.accounts.put_item(Item={"accountId": "ACCOUNT#u3", "email": "query@example.com"})
        with patch.object(rest_admin, "admin_reset_user_password", return_value=True):
            r2 = _form_call(
                "POST",
                "/api/ui/admin/users/u2/reset-password",
                {"email": "form@example.com"},
            )
            assert r2["statusCode"] == 200 and "form@example.com" in r2["body"]

            r3 = _call(
                "POST",
                "/api/ui/admin/users/u3/reset-password",
                query={"email": "query@example.com"},
                raw_body="",
            )
            assert r3["statusCode"] == 200 and "query@example.com" in r3["body"]

        tables.accounts.put_item(Item={"accountId": "ACCOUNT#acc9", "email": "lookup@example.com"})
        with patch.object(rest_admin, "admin_reset_user_password", return_value=True):
            r4 = _call("POST", "/api/ui/admin/users/acc9/reset-password", raw_body="")
        assert r4["statusCode"] == 200 and "lookup@example.com" in r4["body"]

        monkeypatch.setenv("USER_POOL_ID", "us-east-1_pool")
        with (
            patch.object(ui_admin, "get_cognito_client", return_value=object()),
            patch.object(
                ui_admin,
                "_search_user_by_sub",
                return_value={"Attributes": [{"Name": "email", "Value": "cognito@example.com"}]},
            ),
            patch.object(rest_admin, "admin_reset_user_password", return_value=True),
        ):
            r5 = _call("POST", "/api/ui/admin/users/cog-only/reset-password", raw_body="")
        assert r5["statusCode"] == 200 and "cognito@example.com" in r5["body"]

        monkeypatch.delenv("USER_POOL_ID", raising=False)
        tables.accounts.put_item(Item={"accountId": "ACCOUNT#no-email"})
        missing = _call("POST", "/api/ui/admin/users/no-email/reset-password", raw_body="")
        assert missing["statusCode"] == 404

        missing_row = _call("POST", "/api/ui/admin/users/missing-row/reset-password", raw_body="", htmx=False)
        assert missing_row["statusCode"] == 404
        assert json.loads(missing_row["body"])["errorCode"] == ErrorCode.NOT_FOUND

        monkeypatch.setenv("USER_POOL_ID", "us-east-1_pool")
        with (
            patch.object(ui_admin, "get_cognito_client", return_value=object()),
            patch.object(ui_admin, "_search_user_by_sub", return_value=None),
        ):
            assert ui_admin._lookup_cognito_email("cog-miss") == ""
        with (
            patch.object(ui_admin, "get_cognito_client", return_value=object()),
            patch.object(ui_admin, "_search_user_by_sub", return_value={"Attributes": [{"Name": "sub", "Value": "x"}]}),
        ):
            assert ui_admin._lookup_cognito_email("cog-no-email") == ""


class TestManagedCatalogsUi:
    def test_get_catalogs_uncached_gsi_and_template_locators(self) -> None:
        rows = [
            {
                "catalogId": "CATALOG#m1",
                "catalogName": "Public Popcorn",
                "catalogType": "ADMIN_MANAGED",
                "isPublic": True,
                "isPublicStr": "true",
                "isDeleted": False,
                "createdAt": "2026-01-01T00:00:00Z",
                "products": [{"productId": "P1", "productName": "A", "priceCents": 100, "sortOrder": 0}],
            },
            {
                "catalogId": "CATALOG#m2",
                "catalogType": "ADMIN_MANAGED",
                "isPublic": False,
                "isPublicStr": "false",
                "isDeleted": False,
                "createdAt": "2026-01-02T00:00:00Z",
            },
            {
                "catalogId": "CATALOG#deleted",
                "catalogName": "Deleted Managed",
                "catalogType": "ADMIN_MANAGED",
                "isPublic": True,
                "isPublicStr": "true",
                "isDeleted": True,
                "createdAt": "2026-01-03T00:00:00Z",
            },
            {
                "catalogId": "CATALOG#usercat",
                "catalogName": "User Owned Public",
                "catalogType": "USER_CREATED",
                "isPublic": True,
                "isPublicStr": "true",
                "createdAt": "2026-01-04T00:00:00Z",
            },
        ]
        for item in rows:
            tables.catalogs.put_item(Item=item)
        catalog_cache.set("managed:all", [{"catalogId": "CATALOG#stale", "catalogName": "Stale Cached Name"}])

        resp = _call("GET", "/api/ui/admin/catalogs")
        assert resp["statusCode"] == 200
        assert resp["headers"]["Cache-Control"] == "no-store"
        body = resp["body"]
        assert "Public Popcorn" in body
        assert "1 products" in body
        assert "Unnamed Catalog" in body
        assert "0 products" in body
        assert "Deleted Managed" not in body
        assert "User Owned Public" not in body
        assert "Stale Cached Name" not in body
        assert "Shared Product Catalogs" in body
        assert "New Catalog" in body
        assert '<dialog id="kw-new-catalog-dialog" class="kw-dialog"' in body
        assert 'hx-post="/api/ui/admin/catalogs"' in body
        for text in (
            "Catalog Name",
            "Product Name",
            "Price",
            "Add Product",
            "Save Catalog",
            "Cancel",
            "Create Catalog",
        ):
            assert text in body
        assert 'aria-label="Edit catalog"' in body
        assert 'data-dialog-open="kw-admin-edit-catalog-' in body
        assert 'hx-put="/api/ui/admin/catalogs/CATALOG%23m1"' in body
        assert 'aria-label="Delete catalog"' in body
        assert 'hx-delete="/api/v1/catalogs/CATALOG%23m1"' in body
        assert "Managed" in body

    def test_get_catalogs_empty(self) -> None:
        resp = _call("GET", "/api/ui/admin/catalogs")
        assert resp["statusCode"] == 200
        assert "No managed catalogs found. Create your first global catalog!" in resp["body"]

    def test_create_catalog_json_price_cents_and_audit_and_read_after_write(self) -> None:
        payload = {
            "catalogName": "  Managed JSON  ",
            "isPublic": False,
            "products": [
                {"productName": "Butter", "priceCents": 1500, "description": "  Salted  "},
                {"productName": "Caramel", "priceCents": "250"},
            ],
        }
        with patch.object(ui_admin, "logger") as log_mock:
            resp = _call("POST", "/api/ui/admin/catalogs", body=payload)
        assert resp["statusCode"] == 200
        assert resp["headers"]["Cache-Control"] == "no-store"
        assert "Managed JSON" in resp["body"]
        assert "Catalog created successfully" in resp["body"]
        assert 'hx-swap-oob="outerHTML"' in resp["body"]
        assert 'hx-swap-oob="innerHTML"' in resp["body"]
        assert json.loads(resp["headers"]["HX-Trigger"]) == {"kw:admin-catalogs-changed": True}

        info_calls = log_mock.info.call_args_list
        assert info_calls
        assert info_calls[0][1]["actor_sub"] == ADMIN_SUB
        assert str(info_calls[0][1]["catalog_id"]).startswith("CATALOG#")

        stored = [item for item in tables.catalogs.scan().get("Items", []) if item["catalogName"] == "Managed JSON"]
        assert len(stored) == 1
        item = stored[0]
        assert item["catalogType"] == "ADMIN_MANAGED"
        assert item["isPublic"] is False
        assert item["isPublicStr"] == "false"
        assert item["isDeleted"] is False
        assert str(item["ownerAccountId"]).startswith("ACCOUNT#")
        products = item["products"]
        assert products[0]["priceCents"] == 1500
        assert products[0]["description"] == "Salted"
        assert products[1]["priceCents"] == 250
        assert "description" not in products[1]
        assert "isPublicStr" not in rest_admin._strip_catalog_internal_fields(item)

    def test_create_catalog_json_defaults_public_true_and_blank_description(self) -> None:
        payload = {
            "catalogName": "Public Default",
            "isPublic": [],
            "products": [{"productName": "Popcorn", "price": "30", "description": "   "}],
        }
        resp = _call("POST", "/api/ui/admin/catalogs", body=payload)
        assert resp["statusCode"] == 200
        assert "Public Default" in resp["body"]
        item = next(i for i in tables.catalogs.scan()["Items"] if i["catalogName"] == "Public Default")
        assert item["isPublic"] is True
        assert item["isPublicStr"] == "true"
        assert item["products"][0]["priceCents"] == 3000
        assert "description" not in item["products"][0]

        none_flag = _call(
            "POST",
            "/api/ui/admin/catalogs",
            body={"catalogName": "Null Flag", "isPublic": None, "products": [{"productName": "P", "priceCents": 100}]},
        )
        assert none_flag["statusCode"] == 200

    def test_create_catalog_form_dollars_and_price_cents_strings(self) -> None:
        form = [
            ("catalogName", "Form Managed"),
            ("isPublic", "false"),
            ("isPublic", "true"),
            ("productName", "Large Tin"),
            ("productName", "Small Tin"),
            ("price", "$30.00"),
            ("price", "1,250.00"),
        ]
        resp = _form_call("POST", "/api/ui/admin/catalogs", form)
        assert resp["statusCode"] == 200, resp["body"]
        item = next(i for i in tables.catalogs.scan()["Items"] if i["catalogName"] == "Form Managed")
        assert item["isPublic"] is True and item["isPublicStr"] == "true"
        assert [p["priceCents"] for p in item["products"]] == [3000, 125_000]

        cents_form = [
            ("catalogName", "Form Cents"),
            ("isPublic", "false"),
            ("productName", "One"),
            ("priceCents", " 450 "),
        ]
        r2 = _form_call("POST", "/api/ui/admin/catalogs", cents_form)
        assert r2["statusCode"] == 200
        item2 = next(i for i in tables.catalogs.scan()["Items"] if i["catalogName"] == "Form Cents")
        assert item2["isPublic"] is False and item2["isPublicStr"] == "false"
        assert item2["products"][0]["priceCents"] == 450

    def test_update_catalog_ui_preserves_ids_invalidates_cache_and_guards_errors(self) -> None:
        tables.catalogs.put_item(
            Item={
                "catalogId": "CATALOG#upd1",
                "catalogName": "Original Managed",
                "catalogType": "ADMIN_MANAGED",
                "isPublic": True,
                "isPublicStr": "true",
                "isDeleted": False,
                "createdAt": "2026-01-01T00:00:00Z",
                "products": [
                    {"productId": "PRODUCT#keep", "productName": "Old", "priceCents": 500, "description": "Old desc"}
                ],
            }
        )
        tables.catalogs.put_item(
            Item={
                "catalogId": "CATALOG#user-owned",
                "catalogName": "Private",
                "catalogType": "USER_CREATED",
                "isPublic": False,
                "isPublicStr": "false",
                "isDeleted": False,
            }
        )
        tables.catalogs.put_item(
            Item={
                "catalogId": "CATALOG#del-managed",
                "catalogName": "Deleted",
                "catalogType": "ADMIN_MANAGED",
                "isPublic": True,
                "isPublicStr": "true",
                "isDeleted": True,
            }
        )
        catalog_cache.set("managed:all", [{"stale": True}])
        catalog_cache.set("public:CATALOG#upd1", {"stale": True})

        resp = _form_call(
            "PUT",
            "/api/ui/admin/catalogs/CATALOG%23upd1",
            [
                ("catalogName", "Updated Managed"),
                ("isPublic", "false"),
                ("productId", "PRODUCT#keep"),
                ("productId", ""),
                ("productName", "Kept Item"),
                ("productName", "Added Item"),
                ("description", "Fresh desc"),
                ("description", ""),
                ("price", "7.50"),
                ("price", "10.00"),
            ],
        )
        assert resp["statusCode"] == 200
        assert "Updated Managed" in resp["body"]
        assert "Catalog updated successfully" in resp["body"]
        assert catalog_cache.get("managed:all") is None
        assert catalog_cache.get("public:CATALOG#upd1") is None
        stored = tables.catalogs.get_item(Key={"catalogId": "CATALOG#upd1"})["Item"]
        assert stored["isPublic"] is False
        assert stored["products"][0]["productId"] == "PRODUCT#keep"
        assert stored["products"][0]["description"] == "Fresh desc"
        assert stored["products"][0]["priceCents"] == 750
        assert stored["products"][1]["productId"].startswith("PRODUCT#")
        assert "description" not in stored["products"][1]

        assert (
            _call("PUT", "/api/ui/admin/catalogs/missing", body={"products": [{"productName": "P", "priceCents": 1}]})[
                "statusCode"
            ]
            == 404
        )
        assert (
            _call(
                "PUT", "/api/ui/admin/catalogs/user-owned", body={"products": [{"productName": "P", "priceCents": 1}]}
            )["statusCode"]
            == 403
        )
        assert (
            _call(
                "PUT", "/api/ui/admin/catalogs/del-managed", body={"products": [{"productName": "P", "priceCents": 1}]}
            )["statusCode"]
            == 409
        )
        assert _call("PUT", "/api/ui/admin/catalogs/upd1", body={"products": []})["statusCode"] == 422
        assert (
            _call(
                "PUT",
                "/api/ui/admin/catalogs/upd1",
                body={"products": [{"productId": "PRODUCT#unknown", "productName": "X", "priceCents": 100}]},
            )["statusCode"]
            == 422
        )
        assert (
            _call(
                "PUT",
                "/api/ui/admin/catalogs/upd1",
                body={
                    "products": [
                        {"productId": "PRODUCT#keep", "productName": "A", "priceCents": 100},
                        {"productId": "PRODUCT#keep", "productName": "B", "priceCents": 200},
                    ]
                },
            )["statusCode"]
            == 422
        )

    def test_create_catalog_read_after_write_uncached_immediate(self) -> None:
        first = _call("GET", "/api/ui/admin/catalogs")
        assert "Immediate Verify" not in first["body"]
        created = _call(
            "POST",
            "/api/ui/admin/catalogs",
            body={"catalogName": "Immediate Verify", "products": [{"productName": "P", "priceCents": 500}]},
        )
        assert created["statusCode"] == 200
        assert "Immediate Verify" in created["body"]
        second = _call("GET", "/api/ui/admin/catalogs")
        assert "Immediate Verify" in second["body"]

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"catalogName": "   "},
            {"catalogName": 123, "products": [{"productName": "P", "priceCents": 100}]},
            {"catalogName": "X"},
            {"catalogName": "X", "products": []},
            {"catalogName": "X", "products": "bad"},
            {"catalogName": "X", "products": ["bad"]},
            {"catalogName": "X", "products": [{"productName": 123, "priceCents": 100}]},
            {"catalogName": "X", "products": [{"productName": "   ", "priceCents": 100}]},
            {"catalogName": "X", "products": [{"productName": "P"}]},
            {"catalogName": "X", "products": [{"productName": "P", "price": "abc"}]},
            {"catalogName": "X", "products": [{"productName": "P", "price": "30,00"}]},
            {"catalogName": "X", "products": [{"productName": "P", "price": "1,23.00"}]},
            {"catalogName": "X", "products": [{"productName": "P", "price": True}]},
            {"catalogName": "X", "products": [{"productName": "P", "price": "NaN"}]},
            {"catalogName": "X", "products": [{"productName": "P", "price": "-1"}]},
            {"catalogName": "X", "products": [{"productName": "P", "priceCents": "abc"}]},
            {"catalogName": "X", "products": [{"productName": "P", "priceCents": -5}]},
            {"catalogName": "X", "products": [{"productName": "P", "priceCents": True}]},
            {"catalogName": "X", "products": [{"productName": "P", "priceCents": 100, "description": 5}]},
            {"catalogName": "X", "isPublic": "maybe", "products": [{"productName": "P", "priceCents": 100}]},
            {"catalogName": "X", "isPublic": 123, "products": [{"productName": "P", "priceCents": 100}]},
        ],
    )
    def test_create_catalog_invalid_json_payloads(self, payload: dict[str, Any]) -> None:
        htmx_resp = _call("POST", "/api/ui/admin/catalogs", body=payload)
        assert htmx_resp["statusCode"] == 422
        assert "kw-callout--error" in htmx_resp["body"]
        json_resp = _call("POST", "/api/ui/admin/catalogs", body=payload, htmx=False)
        assert json_resp["statusCode"] == 400
        assert json.loads(json_resp["body"])["errorCode"] == ErrorCode.INVALID_INPUT

    def test_create_catalog_invalid_form_payloads(self) -> None:
        no_price = _form_call(
            "POST",
            "/api/ui/admin/catalogs",
            [("catalogName", "X"), ("productName", "A"), ("productName", "B"), ("price", "10")],
        )
        assert no_price["statusCode"] == 422

        bool_str_true = _call(
            "POST",
            "/api/ui/admin/catalogs",
            body={"catalogName": "On Bool", "isPublic": "on", "products": [{"productName": "P", "priceCents": 1}]},
        )
        assert bool_str_true["statusCode"] == 200

        string_true = _call(
            "POST",
            "/api/ui/admin/catalogs",
            body={"catalogName": "Str True", "isPublic": "TRUE", "products": [{"productName": "P", "priceCents": 1}]},
        )
        assert string_true["statusCode"] == 200


class TestSystemInfoUi:
    def test_system_info_default_and_env_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for key in ("APP_VERSION", "APPLICATION_VERSION", "ENVIRONMENT", "ENV", "AWS_EXECUTION_ENV", "API_TIER"):
            monkeypatch.delenv(key, raising=False)
        default_resp = _call("GET", "/api/ui/admin/system-info")
        body = default_resp["body"]
        for label in ("System Information", "Application Version", "Environment", "API Tier", "Storage Tables"):
            assert label in body
        assert "1.0.0" in body
        assert "unknown" in body
        assert "kernelworx-accounts" in body
        assert "Amazon API Gateway REST API" in body
        assert "Amazon S3 (Payment QR Codes)" in body
        assert "AWS AppSync" not in body and "Amazon API Gateway HTTP API" not in body
        assert "Amazon S3 (Reports" not in body

        monkeypatch.setenv("APPLICATION_VERSION", "2.2.0")
        monkeypatch.setenv("ENV", "floci")
        monkeypatch.setenv("API_TIER", "edge-tier")
        override = _call("GET", "/api/ui/admin/system-info")["body"]
        assert "2.2.0" in override and "floci" in override and "edge-tier" in override

        monkeypatch.setenv("APP_VERSION", "3.3.3")
        monkeypatch.setenv("ENVIRONMENT", "prod-like")
        monkeypatch.setenv("AWS_EXECUTION_ENV", "AWS_Lambda_python3.14")
        monkeypatch.setenv("API_TIER", "custom-tier")
        override2 = _call("GET", "/api/ui/admin/system-info")["body"]
        assert "3.3.3" in override2 and "prod-like" in override2 and "custom-tier" in override2

        for key in ("ACCOUNTS_TABLE_NAME", "PROFILES_TABLE_NAME", "CAMPAIGNS_TABLE_NAME", "CATALOGS_TABLE_NAME"):
            monkeypatch.delenv(key, raising=False)
        assert ui_admin._storage_tables_label() == "DynamoDB"
        monkeypatch.setenv("ACCOUNTS_TABLE_NAME", "acct-tbl")
        monkeypatch.setenv("PROFILES_TABLE_NAME", "")
        assert ui_admin._storage_tables_label() == "acct-tbl"


class TestUserDataUi:
    def _seed_user_data(self) -> None:
        tables.profiles.put_item(
            Item={
                "ownerAccountId": "ACCOUNT#target",
                "profileId": "PROFILE#p1",
                "sellerName": "Scout One",
                "createdAt": "2026-03-10T00:00:00Z",
            }
        )
        tables.profiles.put_item(
            Item={"ownerAccountId": "ACCOUNT#target", "profileId": "PROFILE#p2", "createdAt": "not-a-date"}
        )
        tables.profiles.put_item(
            Item={"ownerAccountId": "ACCOUNT#other", "profileId": "PROFILE#other", "sellerName": "Other Scout"}
        )
        tables.catalogs.put_item(
            Item={
                "catalogId": "CATALOG#uc1",
                "ownerAccountId": "ACCOUNT#target",
                "catalogName": "Scout Catalog",
                "catalogType": "USER_CREATED",
                "isPublic": False,
                "isPublicStr": "false",
                "products": [{"productId": "x", "productName": "P", "priceCents": 100}],
            }
        )
        tables.catalogs.put_item(
            Item={
                "catalogId": "CATALOG#uc2",
                "ownerAccountId": "ACCOUNT#target",
                "catalogName": "Managed Copy",
                "catalogType": "ADMIN_MANAGED",
                "isPublic": True,
            }
        )
        tables.campaigns.put_item(
            Item={
                "profileId": "PROFILE#p1",
                "campaignId": "CAMPAIGN#c1",
                "campaignName": "Fall Sale",
                "campaignYear": 2026,
                "catalogId": "CATALOG#uc1",
                "startDate": "2026-09-01T00:00:00Z",
                "endDate": "2026-10-01T00:00:00Z",
                "sharedCampaignCode": "SECRET-CODE",
            }
        )
        tables.campaigns.put_item(
            Item={
                "profileId": "PROFILE#p2",
                "campaignId": "CAMPAIGN#c2",
                "campaignYear": True,
            }
        )
        tables.campaigns.put_item(
            Item={
                "profileId": "PROFILE#p1",
                "campaignId": "CAMPAIGN#c3",
                "catalogId": "CATALOG#uc1",
                "campaignYear": None,
            }
        )

    def test_user_data_shell_defaults_profiles_and_omits_retired_elements(self) -> None:
        self._seed_user_data()
        resp = _call("GET", "/api/ui/admin/users/ACCOUNT%23target/shell")
        assert resp["statusCode"] == 200
        assert resp["headers"]["Cache-Control"] == "no-store"
        body = resp["body"]
        assert "User Data Management" in body
        assert "Account ID: ACCOUNT#target" in body
        assert "User Data: target" in body
        assert 'data-nav="/admin"' in body
        assert 'role="tablist"' in body
        assert body.count('role="tab"') == 4
        assert (
            'id="kw-user-data-tab-panel" role="tabpanel" class="kw-paper kw-paper--padded kw-paper--padded-fixed"'
            in body
        )
        assert 'hx-target="#kw-user-data-tab-panel"' in body
        assert "Shared Campaigns" not in body
        assert "Shared Code" not in body
        assert "Seller Profiles" in body
        assert "Scout One" in body
        assert "PROFILE#p1" in body
        assert "3/10/2026" in body
        assert "kw-body2 kw-mono" in body
        assert 'kw-row kw-row--right"><button type="button" class="kw-btn kw-btn--outlined kw-btn--sm"' in body
        assert ">Transfer</button>" in body
        assert "Transfer Profile Ownership" in body
        assert "New Owner Email" in body
        assert 'aria-label="Search new owner"' in body
        assert "Confirm Transfer" in body and "Cancel" in body

    def test_user_data_shell_empty_and_account_id_variants(self) -> None:
        empty = _call("GET", "/api/ui/admin/users/ACCOUNT%23none/shell")
        assert empty["statusCode"] == 200
        assert "No profiles found for this user." in empty["body"]

        raw_id = _call("GET", "/api/ui/admin/users/plain-id/shell")
        assert raw_id["statusCode"] == 200
        assert "Account ID: plain-id" in raw_id["body"]

    def test_user_data_shell_defer_and_profiles_counts_oob(self) -> None:
        self._seed_user_data()
        with (
            patch.object(rest_admin, "admin_get_user_profiles") as mp,
            patch.object(rest_admin, "admin_get_user_catalogs") as mc,
            patch.object(rest_admin, "admin_get_user_campaigns") as mca,
        ):
            deferred = _call("GET", "/api/ui/admin/users/ACCOUNT%23target/shell", query={"defer": "1"})
        assert deferred["statusCode"] == 200
        assert '<h6 class="kw-h6 kw-gutter-bottom">Seller Profiles</h6>' in deferred["body"]
        assert 'role="progressbar"' in deferred["body"]
        assert "Profiles (0)" in deferred["body"]
        assert "Catalogs (0)" in deferred["body"]
        assert "Campaigns (0)" in deferred["body"]
        assert 'id="user-data-tab-0-label"' in deferred["body"]
        mp.assert_not_called()
        mc.assert_not_called()
        mca.assert_not_called()

        tab_with_counts = _call("GET", "/api/ui/admin/users/ACCOUNT%23target/tab/profiles", query={"counts": "1"})
        assert tab_with_counts["statusCode"] == 200
        body = tab_with_counts["body"]
        assert 'id="user-data-tab-0-label" hx-swap-oob="innerHTML">Profiles (2)</span>' in body
        assert 'id="user-data-tab-1-label" hx-swap-oob="innerHTML">Catalogs (2)</span>' in body
        assert 'id="user-data-tab-2-label" hx-swap-oob="innerHTML">Campaigns (3)</span>' in body

    def test_user_data_tab_profiles(self) -> None:
        self._seed_user_data()
        resp = _call("GET", "/api/ui/admin/users/ACCOUNT%23target/tab/profiles")
        assert resp["statusCode"] == 200
        assert "Seller Profiles" in resp["body"]
        assert "Scout One" in resp["body"]
        assert "PROFILE#other" not in resp["body"]

    def test_user_data_tab_unknown_rejected(self) -> None:
        resp = _call("GET", "/api/ui/admin/users/acc1/tab/unknown", htmx=False)
        assert resp["statusCode"] == 404
        assert json.loads(resp["body"])["errorCode"] == ErrorCode.NOT_FOUND

        req = SimpleNamespace(path_params={"tabName": "bogus", "accountId": "acc1"})
        with pytest.raises(AppError) as exc:
            ui_admin._user_data_tab(req)  # type: ignore[arg-type]
        assert exc.value.error_code == ErrorCode.NOT_FOUND

    def test_user_data_tab_catalogs(self) -> None:
        self._seed_user_data()
        resp = _call("GET", "/api/ui/admin/users/ACCOUNT%23target/tab/catalogs")
        assert resp["statusCode"] == 200
        assert "Product Catalogs" in resp["body"]
        assert "Scout Catalog" in resp["body"]
        assert "Managed Copy" in resp["body"]
        assert "Managed" in resp["body"] and "User" in resp["body"]
        assert "Yes" in resp["body"] and "No" in resp["body"]

        empty = _call("GET", "/api/ui/admin/users/none/tab/catalogs")
        assert "No catalogs found for this user." in empty["body"]

    def test_user_data_tab_campaigns_filter_and_empty_states(self) -> None:
        self._seed_user_data()
        default_tab = _call("GET", "/api/ui/admin/users/ACCOUNT%23target/tab/campaigns")
        assert default_tab["statusCode"] == 200
        body = default_tab["body"]
        assert "Profile Campaigns" in body
        assert "Total campaigns loaded: 3" in _plain_text(body)
        assert "Fall Sale" in body
        assert "Secret" not in body and "SECRET-CODE" not in body
        assert "Shared Code" not in body
        assert "9/1/2026 - 10/1/2026" in _plain_text(body)
        assert "Unnamed" in body

        p2_tab = _call(
            "GET",
            "/api/ui/admin/users/ACCOUNT%23target/tab/campaigns",
            query={"profileId": "PROFILE#p2"},
        )
        assert "Fall Sale" not in p2_tab["body"]

        only_p1 = _call(
            "GET",
            "/api/ui/admin/users/ACCOUNT%23target/tab/campaigns",
            query={"profileId": "PROFILE#p1"},
        )
        assert "Fall Sale" in only_p1["body"]

        for row in list(tables.campaigns.scan()["Items"]):
            tables.campaigns.delete_item(Key={"profileId": row["profileId"], "campaignId": row["campaignId"]})
        no_camps = _call("GET", "/api/ui/admin/users/ACCOUNT%23target/tab/campaigns")
        assert "No campaigns found for this profile." in no_camps["body"]

        no_profiles = _call("GET", "/api/ui/admin/users/acc-empty/tab/campaigns")
        assert "No profiles to manage campaigns for." in no_profiles["body"]

    def test_user_data_tab_campaigns_unnamed_year_branches(self) -> None:
        tables.profiles.put_item(Item={"ownerAccountId": "ACCOUNT#y", "profileId": "PROFILE#py", "sellerName": "PY"})
        tables.campaigns.put_item(Item={"profileId": "PROFILE#py", "campaignId": "CAMPAIGN#cy1", "campaignYear": None})
        resp = _call("GET", "/api/ui/admin/users/ACCOUNT%23y/tab/campaigns")
        assert resp["statusCode"] == 200
        assert "—" in resp["body"]

    def test_user_data_tab_shares(self) -> None:
        self._seed_user_data()
        tables.shares.put_item(
            Item={
                "profileId": "PROFILE#p1",
                "targetAccountId": "ACCOUNT#friend1",
                "ownerAccountId": "ACCOUNT#target",
                "permissions": {"READ", "WRITE"},
                "createdAt": "2026-02-01T00:00:00Z",
            }
        )
        tables.shares.put_item(Item={"profileId": "PROFILE#p1", "targetAccountId": "ACCOUNT#ghost"})
        tables.accounts.put_item(
            Item={
                "accountId": "ACCOUNT#friend1",
                "email": "friend1@example.com",
                "givenName": "Fri",
                "familyName": "End",
            }
        )
        tables.accounts.put_item(Item={"accountId": "ACCOUNT#no-email", "givenName": "OnlyName"})
        tables.shares.put_item(
            Item={"profileId": "PROFILE#p2", "targetAccountId": "ACCOUNT#no-email", "permissions": []}
        )

        resp = _call("GET", "/api/ui/admin/users/ACCOUNT%23target/tab/shares")
        assert resp["statusCode"] == 200
        body = resp["body"]
        assert "Profile Shares" in body
        assert "Select a profile to view and manage who has access to it." in body
        assert '<div class="kw-body2">friend1@example.com</div>' in body
        assert "Fri End" in body
        assert "2/1/2026" in body
        assert "READ" in body and "WRITE" in body
        assert "Revoke" in body
        assert 'hx-delete="/api/v1/admin/profiles/PROFILE%23p1/shares/ACCOUNT%23friend1"' in body
        assert "ACCOUNT#ghost" in body

        p2 = _call("GET", "/api/ui/admin/users/ACCOUNT%23target/tab/shares", query={"profileId": "PROFILE#p2"})
        assert "OnlyName" in p2["body"]

        tables.shares.delete_item(Key={"profileId": "PROFILE#p2", "targetAccountId": "ACCOUNT#no-email"})
        empty_p2 = _call("GET", "/api/ui/admin/users/ACCOUNT%23target/tab/shares", query={"profileId": "PROFILE#p2"})
        assert "No shares found for this profile." in empty_p2["body"]

        no_profiles = _call("GET", "/api/ui/admin/users/acc-none/tab/shares")
        assert "No profiles to manage shares for." in no_profiles["body"]

        with patch.object(rest_admin, "admin_get_profile_shares", return_value=[]) as m:
            _call("GET", "/api/ui/admin/users/ACCOUNT%23target/tab/shares", query={"profileId": "PROFILE#p2"})
        assert m.call_args[0][0]["arguments"] == {"profileId": "PROFILE#p2"}
        assert m.call_args[0][0]["info"]["fieldName"] == "adminGetProfileShares"

    def test_share_and_account_edge_helpers(self) -> None:
        view = ui_admin._share_view({})
        assert view["email"] == "Unknown"
        assert view["permissions"] == []
        assert view["granted_display"] == "—"

        assert ui_admin._campaign_matches({"profileId": "P"}, "") is False
        assert ui_admin._shares_for_profile(MagicMock(), "") == []
        assert ui_admin._account_identity("") == ("Unknown", "")

    def test_legacy_reads_invoked_with_field_names(self) -> None:
        with (
            patch.object(rest_admin, "admin_get_user_profiles", return_value=[]) as mp,
            patch.object(rest_admin, "admin_get_user_catalogs", return_value=[]) as mc,
            patch.object(rest_admin, "admin_get_user_campaigns", return_value=[]) as mca,
        ):
            _call("GET", "/api/ui/admin/users/accX/shell")
            assert mp.call_args[0][0]["arguments"] == {"accountId": "accX"}
            assert mp.call_args[0][0]["info"]["fieldName"] == "adminGetUserProfiles"

            _call("GET", "/api/ui/admin/users/accX/tab/catalogs")
            assert mc.call_args[0][0]["arguments"] == {"accountId": "accX"}
            assert mc.call_args[0][0]["info"]["fieldName"] == "adminGetUserCatalogs"

            _call("GET", "/api/ui/admin/users/accX/tab/campaigns")
            assert mca.call_args[0][0]["arguments"] == {"accountId": "accX"}
            assert mca.call_args[0][0]["info"]["fieldName"] == "adminGetUserCampaigns"


class TestRestAdminCoverage:
    def test_unwrap_legacy_result_variants(self) -> None:
        ok = rest_admin._unwrap_legacy_result({"ok": 1})
        assert ok == {"ok": 1}
        assert rest_admin._unwrap_legacy_result("plain") == "plain"

        with pytest.raises(AppError) as e1:
            rest_admin._unwrap_legacy_result(
                {"__isError": True, "errorCode": "CONFLICT", "message": "Conflict msg", "details": {"a": 1}}
            )
        assert e1.value.error_code == "CONFLICT"
        assert e1.value.message == "Conflict msg"
        assert e1.value.details == {"a": 1}

        with pytest.raises(AppError) as e2:
            rest_admin._unwrap_legacy_result(
                {"__isError": True, "errorCode": 99, "message": 123, "details": "not-dict"}
            )
        assert e2.value.error_code == ErrorCode.INTERNAL_ERROR
        assert e2.value.message == "Admin operation failed"
        assert e2.value.details == {}

    def test_legacy_event_non_admin_branch(self) -> None:
        req = SimpleNamespace(
            claims={"sub": ADMIN_SUB},
            has_mfa=True,
            is_admin=False,
            caller_sub=ADMIN_SUB,
            request_id="req-x",
        )
        event = rest_admin._legacy_event(req, {"a": 1}, "fieldX")  # type: ignore[arg-type]
        assert event["identity"]["claims"]["cognito:groups"] == []

    def test_limit_arguments_branches(self) -> None:
        assert rest_admin._limit_arguments({}) == {}
        assert rest_admin._limit_arguments({"limit": "7", "nextToken": "tok"}) == {"limit": 7, "nextToken": "tok"}
        with pytest.raises(AppError):
            rest_admin._limit_arguments({"limit": "nope"})
        with pytest.raises(AppError):
            rest_admin._limit_arguments({"limit": None})  # type: ignore[dict-item]

    def test_body_and_catalog_product_validators(self) -> None:
        with pytest.raises(AppError):
            rest_admin._body_object(["x"])
        assert rest_admin._body_object({"a": 1}) == {"a": 1}

        assert rest_admin._product_description(None) is None
        assert rest_admin._product_description("  hi  ") == "hi"
        assert rest_admin._product_description("   ") is None
        with pytest.raises(AppError):
            rest_admin._product_description(5)

        with pytest.raises(AppError):
            rest_admin._product_name("  ")
        assert rest_admin._product_name("  P  ") == "P"

        with pytest.raises(AppError):
            rest_admin._product_sort_order(True)
        with pytest.raises(AppError):
            rest_admin._product_sort_order("2")
        assert rest_admin._product_sort_order(3) == 3

        with pytest.raises(AppError):
            rest_admin._catalog_products("not-list")
        with pytest.raises(AppError):
            rest_admin._catalog_products([])
        built = rest_admin._catalog_products(
            [
                {"productName": "A", "priceCents": 100},
                {"productName": "B", "priceCents": 200, "sortOrder": 4, "description": "d"},
            ]
        )
        assert built[0]["sortOrder"] == 0
        assert built[1]["sortOrder"] == 4
        assert built[1]["description"] == "d"

        with pytest.raises(AppError):
            rest_admin._catalog_product({"productName": "A", "price": 10, "priceCents": 100})

        with pytest.raises(AppError):
            rest_admin._catalog_is_public("true")
        assert rest_admin._catalog_is_public(True) is True

    def test_v1_search_profiles_catalogs_campaigns_shares(self) -> None:
        with patch.object(rest_admin, "admin_search_user", return_value=[]) as m:
            assert _call("GET", "/api/v1/admin/users/search", query={"q": "a"}, htmx=False)["statusCode"] == 200
            assert m.call_args[0][0]["arguments"] == {"query": "a"}
            assert _call("GET", "/api/v1/admin/users/search", htmx=False)["statusCode"] == 200
            assert m.call_args[0][0]["arguments"] == {"query": ""}

        with patch.object(rest_admin, "admin_list_users", return_value={"users": []}):
            listed = _call("GET", "/api/v1/admin/users", query={"limit": "15", "nextToken": "t"}, htmx=False)
            assert listed["statusCode"] == 200

        with patch.object(rest_admin, "admin_get_user_profiles", return_value=[{"profileId": "PROFILE#p"}]):
            prof = _call("GET", "/api/v1/admin/users/acc1/profiles", htmx=False)
            assert json.loads(prof["body"]) == [{"profileId": "PROFILE#p"}]

        mixed_catalogs = [{"catalogId": "C1", "isPublicStr": "true"}, "raw"]
        with patch.object(rest_admin, "admin_get_user_catalogs", return_value=mixed_catalogs):
            cat = _call("GET", "/api/v1/admin/users/acc1/catalogs", htmx=False)
            assert json.loads(cat["body"]) == [{"catalogId": "C1"}, "raw"]

        campaigns = [
            {"campaignId": "c1", "catalog": {"catalogId": "C1", "isPublicStr": "true"}},
            {"campaignId": "c2", "catalog": {"catalogId": "C2"}},
            {"campaignId": "c3", "catalog": None},
            "raw",
        ]
        with patch.object(rest_admin, "admin_get_user_campaigns", return_value=campaigns):
            camp = _call("GET", "/api/v1/admin/users/acc1/campaigns", htmx=False)
            parsed = json.loads(camp["body"])
            assert parsed[0]["catalog"] == {"catalogId": "C1"}
            assert parsed[1]["catalog"] == {"catalogId": "C2"}
            assert parsed[2]["catalog"] is None
            assert parsed[3] == "raw"

        with (
            patch.object(rest_admin, "admin_get_profile_shares", return_value=[{"shareId": "s1"}]) as mps,
            patch.object(rest_admin, "admin_delete_share", return_value=True) as mds,
        ):
            shares = _call("GET", "/api/v1/admin/profiles/PROFILE%23p1/shares", htmx=False)
            assert shares["statusCode"] == 200
            assert mps.call_args[0][0]["arguments"] == {"profileId": "PROFILE#p1"}

            deleted = _call(
                "DELETE", "/api/v1/admin/profiles/PROFILE%23p1/shares/ACCOUNT%23t1", raw_body="", htmx=False
            )
            assert deleted["statusCode"] == 200
            assert mds.call_args[0][0]["arguments"] == {
                "profileId": "PROFILE#p1",
                "targetAccountId": "ACCOUNT#t1",
            }

    def test_v1_password_reset_and_catalog_create(self) -> None:
        with patch.object(rest_admin, "admin_reset_user_password", return_value=True) as m:
            r1 = _call("POST", "/api/v1/admin/users/reset-password", body={"email": "a@b.com"}, htmx=False)
            assert r1["statusCode"] == 200
            assert m.call_args[0][0]["arguments"] == {"email": "a@b.com"}

            _call("POST", "/api/v1/admin/users/reset-password", body={"email": 5}, htmx=False)
            assert m.call_args[0][0]["arguments"] == {"email": ""}

        assert _call("POST", "/api/v1/admin/users/reset-password", body=["bad"], htmx=False)["statusCode"] == 400

        body1 = {
            "catalogName": "V1 Catalog",
            "products": [{"productName": "P", "priceCents": 1000}],
        }
        r2 = _call("POST", "/api/v1/admin/catalogs", body=body1, htmx=False)
        assert r2["statusCode"] == 201
        created1 = json.loads(r2["body"])
        assert created1["isPublic"] is True and "isPublicStr" not in created1

        body2 = {
            "catalogName": "V1 Private",
            "isPublic": False,
            "products": [{"productName": "Q", "priceCents": 0, "sortOrder": 2, "description": "note"}],
        }
        r3 = _call("POST", "/api/v1/admin/catalogs", body=body2, htmx=False)
        assert r3["statusCode"] == 201
        assert json.loads(r3["body"])["isPublic"] is False

        invalid_bodies = [
            ["not-dict"],
            {"catalogName": "", "products": [{"productName": "P", "priceCents": 1}]},
            {"catalogName": "X", "isPublic": "yes", "products": [{"productName": "P", "priceCents": 1}]},
            {"catalogName": "X", "products": []},
            {"catalogName": "X", "products": [{"productName": "P", "price": 1}]},
            {"catalogName": "X", "products": [{"productName": 1, "priceCents": 1}]},
            {"catalogName": "X", "products": [{"productName": "P", "priceCents": 1, "sortOrder": True}]},
            {"catalogName": "X", "products": [{"productName": "P", "priceCents": 1, "description": 9}]},
        ]
        for payload in invalid_bodies:
            assert _call("POST", "/api/v1/admin/catalogs", body=payload, htmx=False)["statusCode"] == 400

    @pytest.mark.parametrize(
        ("slug", "attr"),
        [
            ("delete-orders", "admin_delete_user_orders"),
            ("delete-campaigns", "admin_delete_user_campaigns"),
            ("delete-shares", "admin_delete_user_shares"),
            ("delete-profiles", "admin_delete_user_profiles"),
        ],
    )
    def test_v1_deletion_steps_and_purge(self, slug: str, attr: str) -> None:
        with patch.object(rest_admin, attr, return_value=2) as m:
            resp = _call("POST", f"/api/v1/admin/users/acct9/{slug}", raw_body="", htmx=False)
        assert resp["statusCode"] == 200
        assert json.loads(resp["body"]) == 2
        assert m.call_args[0][0]["arguments"] == {"accountId": "acct9"}

    def test_v1_purge_endpoint(self) -> None:
        with patch.object(rest_admin, "admin_purge_user_account", return_value=True) as m:
            resp = _call("POST", "/api/v1/admin/users/acct9/purge", body={"profileIds": ["p1"]}, htmx=False)
        assert resp["statusCode"] == 200
        assert m.call_args[0][0]["arguments"] == {"accountId": "acct9", "profileIds": ["p1"]}
        assert _call("POST", "/api/v1/admin/users/acct9/purge", body="bad", htmx=False)["statusCode"] == 400

    def test_http_router_error_paths_for_ui_routes(self) -> None:
        not_found = _call("GET", "/api/ui/admin/does-not-exist", htmx=False)
        assert not_found["statusCode"] == 404

        method_wrong = _call("DELETE", "/api/ui/admin/shell", raw_body="", htmx=False)
        assert method_wrong["statusCode"] == 405

        bad_json = _call("POST", "/api/ui/admin/catalogs", raw_body="{broken", htmx=False)
        assert bad_json["statusCode"] == 400


def test_request_dataclass_annotation_helper() -> None:
    req = HttpRequest(
        method="GET",
        path="/api/ui/admin/shell",
        raw_path="/api/ui/admin/shell",
        path_params={},
        query_params={},
        headers={},
        body_raw="",
        json_body=None,
        claims=ADMIN_CLAIMS,
        caller_sub=ADMIN_SUB,
        caller_account_id=f"ACCOUNT#{ADMIN_SUB}",
        is_admin=True,
        has_mfa=True,
        is_htmx=True,
        request_id="r1",
    )
    assert ui_admin._user_row_view({"accountId": None, "email": None, "createdAt": 123})["email"] == ""
    assert req.is_admin is True


def test_dollars_to_cents_quantize_overflow_raises_invalid_input() -> None:
    from src.domain.money import parse_dollars_to_cents

    with pytest.raises(AppError) as exc_info:
        parse_dollars_to_cents("1e50")
    assert exc_info.value.error_code == ErrorCode.INVALID_INPUT


def test_admin_round2_edge_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    from botocore.exceptions import ClientError

    from src.utils.http_router import HttpRequest

    req = HttpRequest(
        method="GET",
        path="/api/ui/admin/users/ACCOUNT%23u1/tab/campaigns",
        raw_path="/api/ui/admin/users/ACCOUNT%23u1/tab/campaigns",
        path_params={"accountId": "ACCOUNT#u1", "tabName": "campaigns"},
        query_params={"profileId": "PROFILE#foreign"},
        headers={},
        body_raw="",
        json_body=None,
        claims=ADMIN_CLAIMS,
        caller_sub=ADMIN_SUB,
        caller_account_id=f"ACCOUNT#{ADMIN_SUB}",
        is_admin=True,
        has_mfa=True,
        is_htmx=True,
        request_id="r-edge",
    )
    with pytest.raises(AppError) as exc_info:
        ui_admin._selected_profile_id(req, [{"profile_id": "PROFILE#owned", "seller_name": "Scout"}])
    assert exc_info.value.error_code == ErrorCode.NOT_FOUND

    assert ui_admin._is_active_managed({"catalogType": "USER_CREATED"}) is False
    assert ui_admin._existing_product_id_set({"products": "bad"}) == set()
    with pytest.raises(AppError) as empty_cid:
        ui_admin._load_managed_catalog_for_update("")
    assert empty_cid.value.error_code == ErrorCode.INVALID_INPUT

    tables.accounts.put_item(Item={"accountId": "ACCOUNT#no-created"})
    assert ui_admin._batch_account_created_at(["ACCOUNT#no-created"]) == {}

    tables.catalogs.put_item(
        Item={
            "catalogId": "CATALOG#race",
            "catalogName": "Race",
            "catalogType": "ADMIN_MANAGED",
            "isPublic": True,
            "isPublicStr": "true",
            "isDeleted": False,
            "products": [{"productId": "PRODUCT#p1", "productName": "Old", "priceCents": 100}],
        }
    )
    cond_err = ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
    with patch.object(tables.catalogs, "put_item", side_effect=cond_err):
        r_conflict = _call(
            "PUT",
            "/api/ui/admin/catalogs/CATALOG%23race",
            body={"products": [{"productName": "New", "priceCents": 200}]},
        )
    assert r_conflict["statusCode"] == 409

    other_err = ClientError({"Error": {"Code": "InternalServerError"}}, "PutItem")
    with patch.object(tables.catalogs, "put_item", side_effect=other_err):
        r_other = _call(
            "PUT",
            "/api/ui/admin/catalogs/CATALOG%23race",
            body={"products": [{"productName": "New", "priceCents": 200}]},
        )
    assert r_other["statusCode"] == 500
