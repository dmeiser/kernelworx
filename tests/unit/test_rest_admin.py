from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

import boto3
import pytest
from botocore.exceptions import ClientError

from src.handlers import admin_account_purge as purge_mod
from src.handlers import admin_operations as admin_ops
from src.handlers import rest_admin as rest
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

ADMIN_SUB = "admin-sub-1"
TARGET_SUB = "target-sub-9"

ADMIN_CLAIMS = {"sub": ADMIN_SUB, "cognito:groups": ["ADMIN"], "mfa": True, "token_use": "id"}


@pytest.fixture(autouse=True)
def _moto_and_s3_stubs(dynamodb_table: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("USER_POOL_ID", "test-pool-id")
    monkeypatch.setattr("src.handlers.delete_profile_cascade.s3_client", MagicMock())
    monkeypatch.setattr("src.utils.payment_methods.s3_client", MagicMock())


def _event(
    method: str,
    path: str,
    *,
    body: Any = None,
    query: dict[str, str] | None = None,
    claims: dict[str, Any] | None = None,
    csrf: bool = True,
) -> dict[str, Any]:
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if csrf:
        headers["X-Requested-With"] = "fetch"
    claims_value = ADMIN_CLAIMS if claims is None else claims
    event: dict[str, Any] = {
        "httpMethod": method,
        "path": path,
        "headers": headers,
        "requestContext": {
            "requestId": "req-admin-1",
            "authorizer": {"claims": claims_value} if claims_value else {},
        },
    }
    if body is not None:
        event["body"] = json.dumps(body)
    if query is not None:
        event["queryStringParameters"] = query
    return event


def _call(method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    return rest.lambda_handler(_event(method, path, **kwargs), None)


def _table(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


class TestAdminRouteSecurity:
    def test_all_routes_require_admin_mfa_and_no_store(self) -> None:
        specs = rest.router.list_routes()
        v1_specs = [s for s in specs if s.pattern.startswith("/api/v1/admin/")]
        assert len(v1_specs) == 14
        assert len(specs) == 23
        for spec in specs:
            assert spec.auth == "cognito"
            assert spec.require_admin is True
            assert spec.require_mfa is True
            assert spec.cache_control == "no-store"
            assert spec.pattern.startswith(("/api/v1/admin/", "/api/ui/admin/"))

    def test_anonymous_is_401(self) -> None:
        resp = _call("GET", "/api/v1/admin/users", claims={})
        assert resp["statusCode"] == 401

    def test_non_admin_is_403(self) -> None:
        resp = _call(
            "GET",
            "/api/v1/admin/users",
            claims={"sub": ADMIN_SUB, "token_use": "id", "cognito:groups": ["USER"], "mfa": True},
        )
        assert resp["statusCode"] == 403
        assert json.loads(resp["body"])["errorCode"] == ErrorCode.FORBIDDEN

    def test_admin_without_mfa_is_mfa_required(self) -> None:
        resp = _call(
            "GET",
            "/api/v1/admin/users",
            claims={"sub": ADMIN_SUB, "token_use": "id", "cognito:groups": ["ADMIN"]},
        )
        assert resp["statusCode"] == 403
        assert json.loads(resp["body"])["errorCode"] == ErrorCode.MFA_REQUIRED

    def test_mutating_request_without_csrf_header_is_403(self) -> None:
        resp = _call("POST", "/api/v1/admin/catalogs", body={"catalogName": "x", "products": []}, csrf=False)
        assert resp["statusCode"] == 403
        assert json.loads(resp["body"])["message"] == "Missing CSRF header"

    def test_unknown_admin_path_is_404(self) -> None:
        assert _call("GET", "/api/v1/admin/nope")["statusCode"] == 404

    def test_admin_operations_lambda_handler_routes_http_events(self) -> None:
        with patch.object(rest, "lambda_handler", return_value={"statusCode": 200, "body": "{}"}) as m:
            result = admin_ops.lambda_handler(_event("GET", "/api/v1/admin/users"), None)
            assert result == {"statusCode": 200, "body": "{}"}
            m.assert_called_once()

    def test_admin_operations_http_dispatch_is_outside_appsync_wrapper(self) -> None:
        with patch.object(rest, "lambda_handler", side_effect=RuntimeError("http boom")):
            with pytest.raises(RuntimeError, match="http boom"):
                admin_ops.lambda_handler(_event("GET", "/api/v1/admin/users"), None)


class TestLegacyResultUnwrapAndErrors:
    def test_unwrap_non_error_results(self) -> None:
        assert rest._unwrap_legacy_result({"a": 1}) == {"a": 1}
        assert rest._unwrap_legacy_result([1, 2]) == [1, 2]
        assert rest._unwrap_legacy_result({"__isError": False}) == {"__isError": False}

    def test_unwrap_error_defaults_missing_code_and_message(self) -> None:
        with pytest.raises(AppError) as exc:
            rest._unwrap_legacy_result({"__isError": True, "errorCode": 123, "message": None})
        assert exc.value.error_code == ErrorCode.INTERNAL_ERROR
        assert exc.value.message == "Admin operation failed"

    @pytest.mark.parametrize(
        ("code", "status"),
        [
            (ErrorCode.INVALID_INPUT, 400),
            (ErrorCode.FORBIDDEN, 403),
            (ErrorCode.NOT_FOUND, 404),
            (ErrorCode.CONFLICT, 409),
            (ErrorCode.RESOURCE_BUSY, 503),
            (ErrorCode.INTERNAL_ERROR, 500),
        ],
    )
    def test_legacy_is_error_maps_to_http_status(self, code: str, status: int) -> None:
        with patch.object(
            rest, "admin_get_user_profiles", return_value={"__isError": True, "errorCode": code, "message": "bad"}
        ):
            resp = _call("GET", "/api/v1/admin/users/target/profiles")
        assert resp["statusCode"] == status
        body = json.loads(resp["body"])
        assert body["errorCode"] == code and body["message"] == "bad"

    def test_admin_operations_missed_helpers_covered(self) -> None:
        assert admin_ops._throttling_error_code(ValueError("plain")) == ""
        err = ClientError({"Error": {"Code": "ValidationException"}}, "Query")
        with pytest.raises(AppError) as exc:
            admin_ops._raise_gather_failures("load things", MagicMock(), [err])
        assert exc.value.error_code == ErrorCode.INTERNAL_ERROR
        throttle_err = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "Query")
        with pytest.raises(AppError) as exc2:
            admin_ops._raise_gather_failures("load things", MagicMock(), [throttle_err])
        assert exc2.value.error_code == ErrorCode.RESOURCE_BUSY

    def test_admin_operations_appsync_dispatch_unchanged(self) -> None:
        result = admin_ops.lambda_handler({"arguments": {}, "info": {"fieldName": "nope"}}, None)
        assert result["__isError"] is True and result["errorCode"] == ErrorCode.INVALID_INPUT


class TestAdminReadAndStepRoutes:
    def test_list_users_forwards_limit_and_next_token(self) -> None:
        with patch.object(rest, "admin_list_users", return_value={"users": [{"id": 1}], "nextToken": "tok"}) as m:
            resp = _call("GET", "/api/v1/admin/users", query={"limit": "15", "nextToken": "tok"})
        assert resp["statusCode"] == 200
        assert json.loads(resp["body"])["nextToken"] == "tok"
        event_arg = m.call_args[0][0]
        assert event_arg["arguments"] == {"limit": 15, "nextToken": "tok"}
        assert event_arg["identity"] == {"sub": ADMIN_SUB, "claims": ADMIN_CLAIMS}
        assert event_arg["info"] == {"fieldName": "adminListUsers"}

    def test_stringified_apigw_claims_work_end_to_end_on_legacy_routes(self) -> None:
        stringified_claims = {
            "sub": ADMIN_SUB,
            "token_use": "id",
            "cognito:groups": "[ADMIN, Other]",
            "mfa": "true",
        }
        _table("kernelworx-profiles-v2-ue1-dev").put_item(
            Item={"ownerAccountId": "ACCOUNT#target", "profileId": "PROFILE#p1", "sellerName": "P1"}
        )
        _table("kernelworx-catalogs-ue1-dev").put_item(
            Item={
                "catalogId": "CATALOG#c1",
                "ownerAccountId": "ACCOUNT#target",
                "catalogName": "Cat",
                "isPublic": True,
                "isPublicStr": "true",
            }
        )
        _table("kernelworx-campaigns-v2-ue1-dev").put_item(
            Item={
                "profileId": "PROFILE#p1",
                "campaignId": "CAMPAIGN#cmp1",
                "catalogId": "CATALOG#c1",
                "campaignName": "Fall",
                "publicOrders": [{"orderId": "o1"}],
                "publicOrderCount": 1,
            }
        )
        profiles_resp = _call("GET", "/api/v1/admin/users/target/profiles", claims=stringified_claims)
        assert profiles_resp["statusCode"] == 200
        assert len(json.loads(profiles_resp["body"])) == 1

        catalogs_resp = _call("GET", "/api/v1/admin/users/target/catalogs", claims=stringified_claims)
        assert catalogs_resp["statusCode"] == 200
        catalogs = json.loads(catalogs_resp["body"])
        assert len(catalogs) == 1
        assert "isPublicStr" not in catalogs[0]

        campaigns_resp = _call("GET", "/api/v1/admin/users/target/campaigns", claims=stringified_claims)
        assert campaigns_resp["statusCode"] == 200
        campaigns = json.loads(campaigns_resp["body"])
        assert len(campaigns) == 1
        assert "publicOrders" not in campaigns[0]
        assert "publicOrderCount" not in campaigns[0]
        assert "isPublicStr" not in campaigns[0]["catalog"]

        non_admin_resp = _call(
            "GET",
            "/api/v1/admin/users/target/profiles",
            claims={"sub": ADMIN_SUB, "token_use": "id", "cognito:groups": "ADMIN_EXTRA", "mfa": "true"},
        )
        assert non_admin_resp["statusCode"] == 403

    def test_list_users_without_query_params(self) -> None:
        with patch.object(rest, "admin_list_users", return_value={"users": [], "nextToken": None}) as m:
            assert _call("GET", "/api/v1/admin/users")["statusCode"] == 200
        assert m.call_args[0][0]["arguments"] == {}

    def test_list_users_bad_limit_is_400(self) -> None:
        resp = _call("GET", "/api/v1/admin/users", query={"limit": "abc"})
        assert resp["statusCode"] == 400
        assert json.loads(resp["body"])["errorCode"] == ErrorCode.INVALID_INPUT

    def test_search_users_registered_before_account_param_and_forwards_q(self) -> None:
        with patch.object(rest, "admin_search_user", return_value=[{"accountId": "ACCOUNT#1"}]) as m:
            resp = _call("GET", "/api/v1/admin/users/search", query={"q": "alice"})
        assert resp["statusCode"] == 200
        assert m.call_args[0][0]["arguments"] == {"query": "alice"}

    def test_search_users_missing_q_is_400(self) -> None:
        resp = _call("GET", "/api/v1/admin/users/search")
        assert resp["statusCode"] == 400

    def test_account_scoped_reads_against_moto(self) -> None:
        _table("kernelworx-profiles-v2-ue1-dev").put_item(
            Item={"ownerAccountId": "ACCOUNT#target", "profileId": "PROFILE#p1", "sellerName": "P1"}
        )
        _table("kernelworx-catalogs-ue1-dev").put_item(
            Item={"catalogId": "CATALOG#c1", "ownerAccountId": "ACCOUNT#target", "catalogName": "Cat", "isPublic": True}
        )
        for kind in ("profiles", "catalogs", "campaigns"):
            with patch.object(rest, f"admin_get_user_{kind}", wraps=_legacy_real(kind)) as spy:
                resp = _call("GET", f"/api/v1/admin/users/target/{kind}")
                assert resp["statusCode"] == 200
                spy.assert_called_once()

    def test_account_scoped_reads_argument_forwarding(self) -> None:
        for kind in ("profiles", "catalogs", "campaigns"):
            with patch.object(rest, f"admin_get_user_{kind}", return_value=[]) as m:
                assert _call("GET", f"/api/v1/admin/users/acc-7/{kind}")["statusCode"] == 200
                assert m.call_args[0][0]["arguments"] == {"accountId": "acc-7"}

    def test_profile_shares_and_delete_share_against_moto(self) -> None:
        shares_tbl = _table("kernelworx-shares-ue1-dev")
        shares_tbl.put_item(
            Item={"profileId": "PROFILE#p1", "targetAccountId": "ACCOUNT#other", "permissions": {"READ"}}
        )
        resp = _call("GET", "/api/v1/admin/profiles/p1/shares")
        assert resp["statusCode"] == 200
        assert json.loads(resp["body"])[0]["permissions"] == ["READ"]

        deleted = _call("DELETE", "/api/v1/admin/profiles/p1/shares/other")
        assert deleted["statusCode"] == 200
        assert json.loads(deleted["body"]) is True
        assert (
            shares_tbl.get_item(Key={"profileId": "PROFILE#p1", "targetAccountId": "ACCOUNT#other"}).get("Item") is None
        )

        with patch.object(rest, "admin_get_profile_shares", return_value=[]) as m:
            _call("GET", "/api/v1/admin/profiles/px/shares")
            assert m.call_args[0][0]["arguments"] == {"profileId": "px"}

    def test_delete_share_arguments_forwarded(self) -> None:
        with patch.object(rest, "admin_delete_share", return_value=True) as m:
            assert _call("DELETE", "/api/v1/admin/profiles/px/shares/acc")["statusCode"] == 200
            assert m.call_args[0][0]["arguments"] == {"profileId": "px", "targetAccountId": "acc"}

    def test_reset_password_body_handling(self) -> None:
        with patch.object(rest, "admin_reset_user_password", return_value=True) as m:
            assert _call("POST", "/api/v1/admin/users/reset-password", body={"email": "a@b.com"})["statusCode"] == 200
            assert m.call_args[0][0]["arguments"] == {"email": "a@b.com"}
        with patch.object(rest, "admin_reset_user_password", return_value=True) as m:
            _call("POST", "/api/v1/admin/users/reset-password", body={"email": 123})
            assert m.call_args[0][0]["arguments"] == {"email": ""}
        assert _call("POST", "/api/v1/admin/users/reset-password", body=["bad"])["statusCode"] == 400
        assert _call("POST", "/api/v1/admin/users/reset-password", body={"email": " "})["statusCode"] == 400

    @pytest.mark.parametrize(
        ("slug", "attr", "field"),
        [
            ("delete-orders", "admin_delete_user_orders", "adminDeleteUserOrders"),
            ("delete-campaigns", "admin_delete_user_campaigns", "adminDeleteUserCampaigns"),
            ("delete-shares", "admin_delete_user_shares", "adminDeleteUserShares"),
            ("delete-profiles", "admin_delete_user_profiles", "adminDeleteUserProfiles"),
        ],
    )
    def test_deletion_stepper_endpoints(self, slug: str, attr: str, field: str) -> None:
        with patch.object(rest, attr, return_value=3) as m:
            resp = _call("POST", f"/api/v1/admin/users/acct-1/{slug}", body={})
            assert resp["statusCode"] == 200
            assert json.loads(resp["body"]) == 3
            event_arg = m.call_args[0][0]
            assert event_arg["arguments"] == {"accountId": "acct-1"}
            assert event_arg["info"]["fieldName"] == field

    def test_purge_endpoint_arguments_and_validation(self) -> None:
        with patch.object(rest, "admin_purge_user_account", return_value=True) as m:
            resp = _call("POST", "/api/v1/admin/users/acct-1/purge", body={"profileIds": ["p1", "p2"]})
            assert resp["statusCode"] == 200
            assert m.call_args[0][0]["arguments"] == {"accountId": "acct-1", "profileIds": ["p1", "p2"]}
        with patch.object(rest, "admin_purge_user_account", return_value=True) as m:
            _call("POST", "/api/v1/admin/users/acct-1/purge", body={})
            assert m.call_args[0][0]["arguments"]["profileIds"] is None
        assert _call("POST", "/api/v1/admin/users/acct-1/purge", body="bad")["statusCode"] == 400
        assert _call("POST", "/api/v1/admin/users/acct-1/purge", body={"profileIds": "bad"})["statusCode"] == 400


def _legacy_real(kind: str) -> Any:
    from src.handlers import admin_user_reads

    return getattr(admin_user_reads, f"admin_get_user_{kind}")


class TestManagedCatalogCreate:
    def test_create_catalog_with_cents_and_zero_price(self) -> None:
        body = {
            "catalogName": "  Spring Cookies  ",
            "products": [
                {"productName": "Free Sample", "priceCents": 0, "description": "Sample"},
                {"productName": "Caramel", "priceCents": 300, "sortOrder": 4},
                {"productName": "Plain", "priceCents": 150, "description": "   "},
            ],
        }
        resp = _call("POST", "/api/v1/admin/catalogs", body=body)
        assert resp["statusCode"] == 201
        item = json.loads(resp["body"])
        assert item["catalogName"] == "Spring Cookies"
        assert item["catalogType"] == "ADMIN_MANAGED"
        assert item["isPublic"] is True
        assert "isPublicStr" not in item
        assert item["isDeleted"] is False
        assert item["createdAt"].endswith("Z")
        assert item["updatedAt"].endswith("Z")
        assert item["ownerAccountId"] == f"ACCOUNT#{ADMIN_SUB}"
        products = item["products"]
        assert products[0]["priceCents"] == 0
        assert products[0]["description"] == "Sample"
        assert products[1]["sortOrder"] == 4 and "description" not in products[1]
        assert "price" not in products[1]
        assert all(p["productId"].startswith("PRODUCT#") for p in products)
        stored = tables.catalogs.get_item(Key={"catalogId": item["catalogId"]})["Item"]
        assert int(stored["products"][1]["priceCents"]) == 300
        assert stored["isPublicStr"] == "true"
        assert stored["isDeleted"] is False

    def test_create_catalog_explicit_is_public_false(self) -> None:
        resp = _call(
            "POST",
            "/api/v1/admin/catalogs",
            body={"catalogName": "Priv", "isPublic": False, "products": [{"productName": "P", "priceCents": 100}]},
        )
        assert resp["statusCode"] == 201
        item = json.loads(resp["body"])
        assert item["isPublic"] is False
        assert "isPublicStr" not in item
        stored = tables.catalogs.get_item(Key={"catalogId": item["catalogId"]})["Item"]
        assert stored["isPublicStr"] == "false"

        max_resp = _call(
            "POST",
            "/api/v1/admin/catalogs",
            body={"catalogName": "Max", "products": [{"productName": "P", "priceCents": 99_999_999}]},
        )
        assert max_resp["statusCode"] == 201
        assert json.loads(max_resp["body"])["products"][0]["priceCents"] == 99_999_999

    def test_user_campaigns_strips_internal_fields_from_nested_catalog(self) -> None:
        mock_campaigns = [
            {"campaignId": "CAMPAIGN#1", "catalog": {"catalogId": "CATALOG#1", "isPublicStr": "true"}},
            {"campaignId": "CAMPAIGN#2", "catalog": {"catalogId": "CATALOG#2"}},
            {"campaignId": "CAMPAIGN#3", "catalog": None},
        ]
        with patch.object(rest, "admin_get_user_campaigns", return_value=mock_campaigns):
            resp = _call("GET", "/api/v1/admin/users/target/campaigns")
        assert resp["statusCode"] == 200
        data = json.loads(resp["body"])
        assert data[0]["catalog"] == {"catalogId": "CATALOG#1"}
        assert data[1]["catalog"] == {"catalogId": "CATALOG#2"}
        assert data[2]["catalog"] is None

    @pytest.mark.parametrize(
        "body",
        [
            {"catalogName": "C", "products": [{"productName": "P", "price": 1.5, "priceCents": 150}]},
            {"catalogName": "C", "products": [{"productName": "P", "price": "1.50"}]},
            {"catalogName": "C", "products": [{"productName": "P", "priceCents": 1.5}]},
            {"catalogName": "C", "products": [{"productName": "P", "priceCents": 10.0}]},
            {"catalogName": "C", "products": [{"productName": "P", "priceCents": -1}]},
            {"catalogName": "C", "products": [{"productName": "P", "priceCents": 100_000_000}]},
            {"catalogName": "C", "products": [{"productName": "P", "priceCents": True}]},
            {"catalogName": "C", "products": [{"productName": "P"}]},
            {"catalogName": "C", "products": [{"productName": " ", "priceCents": 10}]},
            {"catalogName": "C", "products": [{"productName": 9, "priceCents": 10}]},
            {"catalogName": "C", "products": [{"productName": "P", "priceCents": 10, "sortOrder": True}]},
            {"catalogName": "C", "products": [{"productName": "P", "priceCents": 10, "sortOrder": "1"}]},
            {"catalogName": "C", "products": [{"productName": "P", "priceCents": 10, "description": 4}]},
            {"catalogName": "C", "products": ["not-dict"]},
            {"catalogName": "C", "products": []},
            {"catalogName": "C", "products": "bad"},
            {"catalogName": "   ", "products": [{"productName": "P", "priceCents": 10}]},
            {"products": [{"productName": "P", "priceCents": 10}]},
            {"catalogName": 5, "products": [{"productName": "P", "priceCents": 10}]},
            {"catalogName": "C", "isPublic": "true", "products": [{"productName": "P", "priceCents": 10}]},
            [1, 2],
        ],
    )
    def test_create_catalog_rejects_invalid_inputs(self, body: Any) -> None:
        resp = _call("POST", "/api/v1/admin/catalogs", body=body)
        assert resp["statusCode"] == 400
        assert json.loads(resp["body"])["errorCode"] == ErrorCode.INVALID_INPUT


def _seed_target_account(sub: str = TARGET_SUB) -> None:
    _table("kernelworx-accounts-ue1-dev").put_item(Item={"accountId": f"ACCOUNT#{sub}", "email": "t@example.com"})


def _seed_unit_grant(unit_id: str, sub: str = TARGET_SUB, admin_count: int | None = 2) -> None:
    units = _table("kernelworx-units-ue1-dev")
    meta: dict[str, Any] = {"pk": f"UNIT#{unit_id}", "sk": "METADATA", "unitId": unit_id}
    if admin_count is not None:
        meta["adminCount"] = admin_count
    units.put_item(Item=meta)
    units.put_item(
        Item={
            "pk": f"UNIT#{unit_id}",
            "sk": f"GRANT#ACCOUNT#{sub}",
            "unitId": unit_id,
            "accountId": f"ACCOUNT#{sub}",
            "role": "UNIT_ADMIN",
        }
    )


def _purge_http(sub: str = TARGET_SUB, profile_ids: list[str] | None = None) -> dict[str, Any]:
    return _call(
        "POST",
        f"/api/v1/admin/users/{sub}/purge",
        body={"profileIds": [] if profile_ids is None else profile_ids},
    )


def _mock_cognito_for_target(sub: str = TARGET_SUB) -> MagicMock:
    mock_cognito = MagicMock()
    mock_cognito.list_users.return_value = {
        "Users": [{"Username": sub, "Attributes": [{"Name": "email", "Value": "t@example.com"}]}]
    }
    mock_cognito.admin_delete_user.return_value = {}
    return mock_cognito


class TestSoleUnitAdminPurgeGuard:
    def test_sole_unit_admin_blocks_purge_before_any_write(self) -> None:
        _seed_target_account()
        _seed_unit_grant("u1", admin_count=1)
        mock_cognito = _mock_cognito_for_target()
        with patch.object(purge_mod, "get_cognito_client", return_value=mock_cognito):
            result = purge_mod.admin_purge_user_account(
                {
                    "identity": {"sub": ADMIN_SUB, "claims": ADMIN_CLAIMS},
                    "arguments": {"accountId": TARGET_SUB, "profileIds": []},
                },
                None,
            )
        assert result["__isError"] is True
        assert result["errorCode"] == ErrorCode.CONFLICT
        assert "sole Unit Admin" in result["message"]
        mock_cognito.admin_delete_user.assert_not_called()
        units = _table("kernelworx-units-ue1-dev")
        assert units.get_item(Key={"pk": "UNIT#u1", "sk": "GRANT#ACCOUNT#target-sub-9"}).get("Item") is not None
        assert int(units.get_item(Key={"pk": "UNIT#u1", "sk": "METADATA"})["Item"]["adminCount"]) == 1
        assert (
            _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{TARGET_SUB}"}).get("Item")
            is not None
        )

    def test_sole_unit_admin_default_admin_count_via_http_returns_409(self) -> None:
        _seed_target_account()
        _seed_unit_grant("u1", admin_count=None)
        mock_cognito = _mock_cognito_for_target()
        with patch.object(purge_mod, "get_cognito_client", return_value=mock_cognito):
            resp = _purge_http()
        assert resp["statusCode"] == 409
        body = json.loads(resp["body"])
        assert body["errorCode"] == ErrorCode.CONFLICT
        assert body["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"
        mock_cognito.admin_delete_user.assert_not_called()

    def test_multi_admin_grant_revoked_and_count_decremented(self) -> None:
        _seed_target_account()
        _seed_unit_grant("u1", admin_count=3)
        _seed_unit_grant("u2", admin_count=2)
        units = _table("kernelworx-units-ue1-dev")
        units.put_item(
            Item={
                "pk": "UNIT#u1",
                "sk": "GRANT#ACCOUNT#someone-else",
                "unitId": "u1",
                "accountId": "ACCOUNT#someone-else",
            }
        )
        mock_cognito = _mock_cognito_for_target()
        with patch.object(purge_mod, "get_cognito_client", return_value=mock_cognito):
            resp = _purge_http()
        assert resp["statusCode"] == 200
        assert json.loads(resp["body"]) is True
        mock_cognito.admin_delete_user.assert_called_once()
        assert units.get_item(Key={"pk": "UNIT#u1", "sk": "GRANT#ACCOUNT#target-sub-9"}).get("Item") is None
        assert units.get_item(Key={"pk": "UNIT#u2", "sk": "GRANT#ACCOUNT#target-sub-9"}).get("Item") is None
        assert int(units.get_item(Key={"pk": "UNIT#u1", "sk": "METADATA"})["Item"]["adminCount"]) == 2
        assert int(units.get_item(Key={"pk": "UNIT#u2", "sk": "METADATA"})["Item"]["adminCount"]) == 1
        assert units.get_item(Key={"pk": "UNIT#u1", "sk": "GRANT#ACCOUNT#someone-else"}).get("Item") is not None
        assert (
            _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{TARGET_SUB}"}).get("Item")
            is None
        )

    def test_mixed_units_sole_admin_checked_before_any_write(self) -> None:
        _seed_target_account()
        _seed_unit_grant("u-many", admin_count=3)
        _seed_unit_grant("u-sole", admin_count=1)
        mock_cognito = _mock_cognito_for_target()
        with patch.object(purge_mod, "get_cognito_client", return_value=mock_cognito):
            resp = _purge_http()
        assert resp["statusCode"] == 409
        units = _table("kernelworx-units-ue1-dev")
        assert units.get_item(Key={"pk": "UNIT#u-many", "sk": "GRANT#ACCOUNT#target-sub-9"}).get("Item") is not None
        assert int(units.get_item(Key={"pk": "UNIT#u-many", "sk": "METADATA"})["Item"]["adminCount"]) == 3
        mock_cognito.admin_delete_user.assert_not_called()

    def test_orphan_grant_without_metadata_is_skipped(self) -> None:
        _seed_target_account()
        units = _table("kernelworx-units-ue1-dev")
        units.put_item(
            Item={
                "pk": "UNIT#ghost",
                "sk": f"GRANT#ACCOUNT#{TARGET_SUB}",
                "unitId": "ghost",
                "accountId": f"ACCOUNT#{TARGET_SUB}",
            }
        )
        mock_cognito = _mock_cognito_for_target()
        with patch.object(purge_mod, "get_cognito_client", return_value=mock_cognito):
            resp = _purge_http()
        assert resp["statusCode"] == 200

    def test_purge_with_empty_profile_ids_refuses_remaining_owned_profile(self) -> None:
        _seed_target_account()
        _seed_unit_grant("u1", admin_count=2)
        _table("kernelworx-profiles-v2-ue1-dev").put_item(
            Item={"ownerAccountId": f"ACCOUNT#{TARGET_SUB}", "profileId": "PROFILE#leftover", "sellerName": "Leftover"}
        )
        mock_cognito = _mock_cognito_for_target()
        with patch.object(purge_mod, "get_cognito_client", return_value=mock_cognito):
            resp = _purge_http(profile_ids=[])
        assert resp["statusCode"] == 409
        assert json.loads(resp["body"])["errorCode"] == ErrorCode.CONFLICT
        mock_cognito.admin_delete_user.assert_not_called()
        assert (
            _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{TARGET_SUB}"}).get("Item")
            is not None
        )
        units = _table("kernelworx-units-ue1-dev")
        assert units.get_item(Key={"pk": "UNIT#u1", "sk": f"GRANT#ACCOUNT#{TARGET_SUB}"}).get("Item") is not None
        assert int(units.get_item(Key={"pk": "UNIT#u1", "sk": "METADATA"})["Item"]["adminCount"]) == 2

    def test_purge_with_empty_profile_ids_refuses_active_membership_and_custody(self) -> None:
        _seed_target_account()
        _seed_unit_grant("u1", admin_count=2)
        _table("kernelworx-profiles-v2-ue1-dev").put_item(
            Item={"ownerAccountId": f"ACCOUNT#{TARGET_SUB}", "profileId": "PROFILE#p1", "sellerName": "Scout"}
        )
        units = _table("kernelworx-units-ue1-dev")
        units.put_item(
            Item={
                "pk": "UNIT#u1",
                "sk": "SCOUT#PROFILE#p1",
                "profileId": "PROFILE#p1",
                "unitCampaignId": "UC#1",
                "status": "ACTIVE",
            }
        )
        mock_cognito = _mock_cognito_for_target()
        with patch.object(purge_mod, "get_cognito_client", return_value=mock_cognito):
            resp_membership = _purge_http(profile_ids=[])
        assert resp_membership["statusCode"] == 409
        assert "active Unit Campaign membership" in json.loads(resp_membership["body"])["message"]
        mock_cognito.admin_delete_user.assert_not_called()
        assert units.get_item(Key={"pk": "UNIT#u1", "sk": f"GRANT#ACCOUNT#{TARGET_SUB}"}).get("Item") is not None

        units.delete_item(Key={"pk": "UNIT#u1", "sk": "SCOUT#PROFILE#p1"})
        _table("kernelworx-unit-campaign-ledger-ue1-dev").put_item(
            Item={"pk": "UC#1", "sk": "CUSTODY#p1#1", "profileId": "PROFILE#p1", "withScoutQty": 2}
        )
        with patch.object(purge_mod, "get_cognito_client", return_value=mock_cognito):
            resp_custody = _purge_http(profile_ids=[])
        assert resp_custody["statusCode"] == 409
        assert "custody inventory balance" in json.loads(resp_custody["body"])["message"]
        mock_cognito.admin_delete_user.assert_not_called()
        assert (
            _table("kernelworx-accounts-ue1-dev").get_item(Key={"accountId": f"ACCOUNT#{TARGET_SUB}"}).get("Item")
            is not None
        )
        assert units.get_item(Key={"pk": "UNIT#u1", "sk": f"GRANT#ACCOUNT#{TARGET_SUB}"}).get("Item") is not None
        assert int(units.get_item(Key={"pk": "UNIT#u1", "sk": "METADATA"})["Item"]["adminCount"]) == 2
