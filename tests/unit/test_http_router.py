import base64
import json
from decimal import Decimal
from typing import Any

import pytest
from botocore.exceptions import ClientError

from src.utils.errors import AppError, ErrorCode
from src.utils.http_router import (
    HttpRequest,
    HttpResponse,
    Router,
    html_response,
    json_response,
    no_content_response,
)


def _event(
    method: str = "GET",
    path: str = "/api/v1/items",
    *,
    stage: str | None = "v1",
    headers: dict[str, str] | None = None,
    query: dict[str, str] | None = None,
    body: Any = None,
    is_base64: bool = False,
    claims: dict[str, Any] | None = None,
    include_authorizer: bool = True,
    request_id: str = "req-1",
) -> dict[str, Any]:
    request_context: dict[str, Any] = {"requestId": request_id}
    if stage is not None:
        request_context["stage"] = stage
    if include_authorizer and claims is not None:
        request_context["authorizer"] = {"claims": claims}
    raw_body = json.dumps(body) if isinstance(body, (dict, list)) else body
    return {
        "httpMethod": method,
        "path": path,
        "headers": headers,
        "queryStringParameters": query,
        "body": raw_body,
        "isBase64Encoded": is_base64,
        "requestContext": request_context,
    }


def _claims(
    sub: str | None = "user-1",
    *,
    token_use: str | None = "id",
    groups: Any = None,
    mfa: Any = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {}
    if sub is not None:
        data["sub"] = sub
    if token_use is not None:
        data["token_use"] = token_use
    if groups is not None:
        data["cognito:groups"] = groups
    if mfa is not None:
        data["mfa"] = mfa
    return data


class TestResponsesAndSerialization:
    def test_json_response_serializes_decimal_and_rejects_unknown(self) -> None:
        res = json_response(
            {"whole": Decimal("10.00"), "frac": Decimal("1.25")},
            cache_control="private, max-age=60",
            vary="Accept-Encoding",
        )
        assert res.status_code == 200
        assert json.loads(res.body) == {"whole": 10, "frac": 1.25}
        assert res.headers["Cache-Control"] == "private, max-age=60"
        assert res.headers["Vary"] == "Accept-Encoding"
        assert res.headers["X-Content-Type-Options"] == "nosniff"
        custom = json_response({}, headers={"X-Content-Type-Options": "custom"})
        assert custom.headers["X-Content-Type-Options"] == "custom"
        assert html_response("<p>ok</p>").headers["X-Content-Type-Options"] == "nosniff"
        with pytest.raises(TypeError):
            json_response({"bad": object()})

    def test_html_and_no_content_responses(self) -> None:
        html = html_response("<p>ok</p>", headers={"X-Test": "1"})
        assert html.status_code == 200
        assert html.headers["Content-Type"] == "text/html; charset=utf-8"
        assert html.headers["X-Test"] == "1"
        empty = no_content_response(headers={"X-Empty": "yes"})
        assert empty.status_code == 204
        assert empty.body == ""
        assert empty.headers == {"X-Empty": "yes"}
        assert AppError(ErrorCode.CONFLICT, "nope", {"subcode": "X"}).to_dict() == {
            "errorCode": "CONFLICT",
            "message": "nope",
            "subcode": "X",
        }


class TestRoutingAndParams:
    def test_stage_strip_root_and_path_params(self) -> None:
        router = Router()

        @router.route("GET", "/", auth="public")
        def root(req: HttpRequest) -> HttpResponse:
            return json_response({"path": req.path, "raw": req.raw_path})

        @router.route("GET", "/api/v1/items/{itemId}", auth="public", cache_control="private, max-age=30", vary="X-A")
        def get_item(req: HttpRequest) -> HttpResponse:
            return json_response(
                {"itemId": req.path_params["itemId"], "q": req.query_params},
                headers={"Vary": "x-a, X-B, ,"},
            )

        assert len(router.list_routes()) == 2
        handler = router.as_lambda_handler()

        root_res = handler(_event(path="/v1", stage="v1"))
        assert root_res["statusCode"] == 200
        assert json.loads(root_res["body"]) == {"path": "/", "raw": "/v1"}

        no_stage = handler(_event(path="/api/v1/items/abc%20123", stage=None, query={"k": "v", "skip": None}))  # type: ignore[dict-item]
        assert no_stage["statusCode"] == 200
        assert json.loads(no_stage["body"]) == {"itemId": "abc 123", "q": {"k": "v"}}
        assert no_stage["headers"]["Cache-Control"] == "private, max-age=30"
        assert no_stage["headers"]["Vary"] == "HX-Request, HX-Target, X-A, X-B"

        non_matching_stage = handler(_event(path="/api/v1/items/1", stage="prod"))
        assert non_matching_stage["statusCode"] == 200

        stripped_stage = handler(_event(path="/v1/api/v1/items/1", stage="v1"))
        assert stripped_stage["statusCode"] == 200

    def test_invalid_path_params_and_double_slash(self) -> None:
        router = Router()

        @router.route("GET", "/api/ui/items/{itemId}", auth="public", ui_validation_status=400)
        def get_item(req: HttpRequest) -> HttpResponse:
            return json_response({"id": req.path_params["itemId"]})

        @router.route("GET", "/api/ui/items/{itemId}/sub", auth="public", ui_validation_status=400)
        def get_item_sub(req: HttpRequest) -> HttpResponse:
            return json_response({"id": req.path_params["itemId"]})

        slash = router.dispatch(_event(path="/api/ui/items/a%2Fb", headers={"HX-Request": "true"}))
        assert slash["statusCode"] == 400
        backslash = router.dispatch(_event(path="/api/ui/items/a%5Cb"))
        assert backslash["statusCode"] == 400
        null_byte = router.dispatch(_event(path="/api/ui/items/a%00b"))
        assert null_byte["statusCode"] == 400
        dot = router.dispatch(_event(path="/api/ui/items/%2E"))
        assert dot["statusCode"] == 400
        double_dot = router.dispatch(_event(path="/api/ui/items/%2E%2E"))
        assert double_dot["statusCode"] == 400
        empty_seg = router.dispatch(_event(path="/api/ui/items//sub"))
        assert empty_seg["statusCode"] == 404

    def test_404_and_405_allow(self) -> None:
        router = Router()

        @router.route("POST", "/api/v1/items", auth="public")
        def post_one(req: HttpRequest) -> HttpResponse:
            return no_content_response()

        @router.route("POST", "/api/v1/items", auth="public")
        def post_dup(req: HttpRequest) -> HttpResponse:
            return no_content_response()

        @router.route("GET", "/api/v1/items", auth="public")
        def get_one(req: HttpRequest) -> HttpResponse:
            return no_content_response()

        not_found = router.dispatch(_event(method="GET", path="/api/v1/missing"))
        assert not_found["statusCode"] == 404
        assert not_found["headers"]["Cache-Control"] == "no-store"

        method_not_allowed = router.dispatch(_event(method="DELETE", path="/api/v1/items", request_id="req-405"))
        assert method_not_allowed["statusCode"] == 405
        assert method_not_allowed["headers"]["Allow"] == "GET, POST"
        mna_body = json.loads(method_not_allowed["body"])
        assert mna_body["error"] == {
            "code": "METHOD_NOT_ALLOWED",
            "message": "Method not allowed",
            "details": {},
            "requestId": "req-405",
        }
        assert mna_body["requestId"] == "req-405"


class TestSecurityGatesAndBodies:
    def test_origin_verify(self, monkeypatch: pytest.MonkeyPatch) -> None:
        router = Router()

        @router.route("GET", "/api/v1/ping", auth="public")
        def ping(req: HttpRequest) -> HttpResponse:
            return json_response({"ok": True})

        monkeypatch.setenv("ORIGIN_VERIFY_SECRET", "s3cr3t")
        denied = router.dispatch(_event(path="/api/v1/ping", headers={"X-Origin-Verify": "wrong"}))
        assert denied["statusCode"] == 403
        non_ascii = router.dispatch(_event(path="/api/v1/ping", headers={"X-Origin-Verify": "café"}))
        assert non_ascii["statusCode"] == 403
        allowed = router.dispatch(_event(path="/api/v1/ping", headers={"x-origin-verify": "s3cr3t"}))
        assert allowed["statusCode"] == 200

    def test_cognito_claims_and_admin_mfa_gates(self) -> None:
        router = Router()

        @router.route("GET", "/api/v1/me")
        def me(req: HttpRequest) -> HttpResponse:
            return json_response(
                {
                    "sub": req.caller_sub,
                    "accountId": req.caller_account_id,
                    "isAdmin": req.is_admin,
                    "hasMfa": req.has_mfa,
                }
            )

        @router.route("GET", "/api/v1/mfa", require_mfa=True)
        def mfa_only(req: HttpRequest) -> HttpResponse:
            return json_response({"ok": True})

        @router.route("GET", "/api/v1/admin", require_admin=True)
        def admin_only(req: HttpRequest) -> HttpResponse:
            return json_response({"ok": True})

        assert router.dispatch(_event(path="/api/v1/me", include_authorizer=False))["statusCode"] == 401
        assert router.dispatch({"httpMethod": "GET", "path": "/api/v1/me"})["statusCode"] == 401
        assert router.dispatch(_event(path="/api/v1/me", claims={"sub": ""}))["statusCode"] == 401
        assert router.dispatch(_event(path="/api/v1/me", claims=_claims(token_use="access")))["statusCode"] == 401
        assert router.dispatch(_event(path="/api/v1/me", claims=_claims(token_use=None)))["statusCode"] == 401

        no_groups = router.dispatch(_event(path="/api/v1/me", claims=_claims(token_use="id", groups=123, mfa="true")))
        assert no_groups["statusCode"] == 200
        assert json.loads(no_groups["body"]) == {
            "sub": "user-1",
            "accountId": "ACCOUNT#user-1",
            "isAdmin": False,
            "hasMfa": True,
        }
        assert no_groups["headers"]["Vary"] == "Authorization, HX-Request, HX-Target"

        str_admin = router.dispatch(_event(path="/api/v1/admin", claims=_claims(groups="[ADMIN, Other]", mfa="true")))
        assert str_admin["statusCode"] == 200

        numeric_mfa = router.dispatch(_event(path="/api/v1/mfa", claims=_claims(mfa=1)))
        assert numeric_mfa["statusCode"] == 403

        list_admin_no_mfa = router.dispatch(_event(path="/api/v1/admin", claims=_claims(groups=["ADMIN"], mfa=False)))
        assert list_admin_no_mfa["statusCode"] == 403
        assert list_admin_no_mfa["headers"]["HX-Trigger"] == '{"kw:mfa-required": true}'
        assert json.loads(list_admin_no_mfa["body"])["errorCode"] == ErrorCode.MFA_REQUIRED

        non_admin = router.dispatch(_event(path="/api/v1/admin", claims=_claims(groups=["USER"], mfa=True)))
        assert non_admin["statusCode"] == 403
        assert json.loads(non_admin["body"])["errorCode"] == ErrorCode.FORBIDDEN

        mfa_ok = router.dispatch(_event(path="/api/v1/mfa", claims=_claims(mfa=True)))
        assert mfa_ok["statusCode"] == 200

    def test_csrf_and_body_parsing(self) -> None:
        router = Router()

        @router.route("POST", "/api/v1/echo")
        def echo(req: HttpRequest) -> HttpResponse:
            return json_response({"json": req.json_body, "raw": req.body_raw})

        @router.route("POST", "/api/ui/echo")
        def ui_echo(req: HttpRequest) -> HttpResponse:
            return json_response({"json": req.json_body})

        missing_csrf = router.dispatch(_event(method="POST", path="/api/v1/echo", claims=_claims(), body={"a": 1}))
        assert missing_csrf["statusCode"] == 403

        encoded = base64.b64encode(b'{"a":1}').decode("ascii")
        via_fetch = router.dispatch(
            _event(
                method="POST",
                path="/api/v1/echo",
                claims=_claims(),
                headers={"X-Requested-With": "fetch", "Content-Type": "application/json"},
                body=encoded,
                is_base64=True,
            )
        )
        assert via_fetch["statusCode"] == 200
        assert json.loads(via_fetch["body"]) == {"json": {"a": 1}, "raw": '{"a":1}'}

        non_json = router.dispatch(
            _event(
                method="POST",
                path="/api/v1/echo",
                claims=_claims(),
                headers={"HX-Request": "true", "Content-Type": "text/plain"},
                body="hello",
            )
        )
        assert non_json["statusCode"] == 200
        assert json.loads(non_json["body"]) == {"json": None, "raw": "hello"}

        empty_body = router.dispatch(
            _event(method="POST", path="/api/v1/echo", claims=_claims(), headers={"HX-Request": "true"}, body="")
        )
        assert empty_body["statusCode"] == 200
        assert json.loads(empty_body["body"]) == {"json": None, "raw": ""}

        bad_b64 = router.dispatch(
            _event(
                method="POST",
                path="/api/v1/echo",
                claims=_claims(),
                headers={"HX-Request": "true"},
                body="!!!",
                is_base64=True,
            )
        )
        assert bad_b64["statusCode"] == 400

        bad_json_api = router.dispatch(
            _event(method="POST", path="/api/v1/echo", claims=_claims(), headers={"HX-Request": "true"}, body="{bad")
        )
        assert bad_json_api["statusCode"] == 400

        bad_json_ui = router.dispatch(
            _event(method="POST", path="/api/ui/echo", claims=_claims(), headers={"HX-Request": "true"}, body="{bad")
        )
        assert bad_json_ui["statusCode"] == 422
        assert bad_json_ui["headers"]["Content-Type"] == "text/html; charset=utf-8"
        assert 'role="alert"' in bad_json_ui["body"]
        assert "kw-callout--error" in bad_json_ui["body"]

    def test_error_mapping_and_unhandled_exception(self) -> None:
        router = Router()

        @router.route("GET", "/api/v1/err/{code}", auth="public")
        def fail_v1(req: HttpRequest) -> HttpResponse:
            raise AppError(req.path_params["code"], "msg", {"k": "v"})

        @router.route("GET", "/api/ui/err/{code}", auth="public")
        def fail_ui(req: HttpRequest) -> HttpResponse:
            raise AppError(req.path_params["code"], "msg")

        @router.route("GET", "/api/v1/boom", auth="public")
        def boom(req: HttpRequest) -> HttpResponse:
            raise RuntimeError("secret-db-password")

        @router.route("GET", "/api/v1/custom-cc", auth="public")
        def custom_cc(req: HttpRequest) -> HttpResponse:
            return json_response({"ok": True}, headers={"cache-control": "public, max-age=10"})

        expected = [
            (ErrorCode.UNAUTHORIZED, 401),
            (ErrorCode.MFA_REQUIRED, 403),
            (ErrorCode.FORBIDDEN, 403),
            (ErrorCode.INSUFFICIENT_PERMISSIONS, 403),
            (ErrorCode.NOT_FOUND, 404),
            (ErrorCode.INVALID_INPUT, 400),
            (ErrorCode.INVALID_PHONE, 400),
            (ErrorCode.INVALID_ADDRESS, 400),
            (ErrorCode.INVITE_EXPIRED, 400),
            (ErrorCode.INVITE_ALREADY_USED, 400),
            (ErrorCode.CAMPAIGN_READ_ONLY, 400),
            (ErrorCode.CONFLICT, 409),
            (ErrorCode.ALREADY_EXISTS, 409),
            (ErrorCode.RATE_LIMIT_EXCEEDED, 429),
            (ErrorCode.PUBLIC_ORDER_LIMIT_EXCEEDED, 429),
            (ErrorCode.RESOURCE_BUSY, 503),
            (ErrorCode.INTERNAL_ERROR, 500),
            (ErrorCode.DATABASE_ERROR, 500),
            ("UNKNOWN_CODE", 500),
        ]
        for code, status in expected:
            res = router.dispatch(_event(path=f"/api/v1/err/{code}"))
            assert res["statusCode"] == status
            payload = json.loads(res["body"])
            assert payload["error"] == {"code": code, "message": "msg", "details": {"k": "v"}, "requestId": "req-1"}
            assert payload["errorCode"] == code
            assert payload["requestId"] == "req-1"

        ui_res = router.dispatch(_event(path=f"/api/ui/err/{ErrorCode.INVALID_INPUT}", headers={"HX-Request": "true"}))
        assert ui_res["statusCode"] == 422
        assert ui_res["headers"]["Content-Type"] == "text/html; charset=utf-8"
        assert ui_res["headers"]["Cache-Control"] == "no-store"
        assert 'role="alert"' in ui_res["body"]
        assert "kw-callout--error" in ui_res["body"]
        assert "msg" in ui_res["body"]
        assert "<svg " in ui_res["body"]

        @router.route("GET", "/api/ui/xss", auth="public")
        def fail_ui_xss(req: HttpRequest) -> HttpResponse:
            raise AppError(ErrorCode.INVALID_INPUT, "<script>alert(1)</script>")

        ui_xss = router.dispatch(_event(path="/api/ui/xss", headers={"HX-Request": "true"}))
        assert ui_xss["statusCode"] == 422
        assert "<script>" not in ui_xss["body"]
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in ui_xss["body"]

        ui_non_htmx = router.dispatch(_event(path=f"/api/ui/err/{ErrorCode.INVALID_INPUT}"))
        assert ui_non_htmx["statusCode"] == 400
        assert ui_non_htmx["headers"]["Content-Type"] == "application/json"
        assert json.loads(ui_non_htmx["body"])["errorCode"] == ErrorCode.INVALID_INPUT

        api_htmx = router.dispatch(
            _event(path=f"/api/v1/err/{ErrorCode.INVALID_INPUT}", headers={"HX-Request": "true"})
        )
        assert api_htmx["statusCode"] == 400
        assert api_htmx["headers"]["Content-Type"] == "application/json"
        assert json.loads(api_htmx["body"])["errorCode"] == ErrorCode.INVALID_INPUT

        ui_conflict = router.dispatch(_event(path=f"/api/ui/err/{ErrorCode.CONFLICT}", headers={"HX-Request": "true"}))
        assert ui_conflict["statusCode"] == 409
        assert ui_conflict["headers"]["Content-Type"] == "text/html; charset=utf-8"
        assert ui_conflict["headers"]["Cache-Control"] == "no-store"
        assert 'role="alert"' in ui_conflict["body"]
        assert "kw-callout__body" in ui_conflict["body"]
        assert "msg" in ui_conflict["body"]

        ui_rate_limit = router.dispatch(
            _event(path=f"/api/ui/err/{ErrorCode.PUBLIC_ORDER_LIMIT_EXCEEDED}", headers={"HX-Request": "true"})
        )
        assert ui_rate_limit["statusCode"] == 429
        assert ui_rate_limit["headers"]["Content-Type"] == "text/html; charset=utf-8"
        assert 'role="alert"' in ui_rate_limit["body"]

        boom_res = router.dispatch(_event(path="/api/v1/boom"))
        assert boom_res["statusCode"] == 500
        assert "secret-db-password" not in boom_res["body"]

        @router.route("GET", "/api/v1/cached-auth", cache_control="private, max-age=300")
        def cached_auth(req: HttpRequest) -> HttpResponse:
            return json_response({"ok": True})

        @router.route("GET", "/api/v1/cached-boom", auth="public", cache_control="private, max-age=300")
        def cached_boom(req: HttpRequest) -> HttpResponse:
            raise RuntimeError("boom")

        cc_res = router.dispatch(_event(path="/api/v1/custom-cc"))
        assert cc_res["headers"]["cache-control"] == "public, max-age=10"
        assert "Cache-Control" not in cc_res["headers"]

        unauth_cached = router.dispatch(_event(path="/api/v1/cached-auth", include_authorizer=False))
        assert unauth_cached["statusCode"] == 401
        assert unauth_cached["headers"]["Cache-Control"] == "no-store"

        boom_cached = router.dispatch(_event(path="/api/v1/cached-boom"))
        assert boom_cached["statusCode"] == 500
        assert boom_cached["headers"]["Cache-Control"] == "no-store"

    def test_transient_client_error_returns_503_and_other_client_error_returns_500(self) -> None:
        router = Router()

        @router.route("GET", "/api/v1/ddb/{code}", auth="public")
        def ddb_fail(req: HttpRequest) -> HttpResponse:
            raise ClientError({"Error": {"Code": req.path_params["code"], "Message": "ddb"}}, "Query")

        for transient_code in (
            "ProvisionedThroughputExceededException",
            "ThrottlingException",
            "TooManyRequestsException",
            "RequestLimitExceeded",
            "TransactionConflictException",
        ):
            res = router.dispatch(_event(path=f"/api/v1/ddb/{transient_code}"))
            assert res["statusCode"] == 503
            assert json.loads(res["body"])["errorCode"] == ErrorCode.RESOURCE_BUSY

        non_transient = router.dispatch(_event(path="/api/v1/ddb/ValidationException"))
        assert non_transient["statusCode"] == 500
        assert json.loads(non_transient["body"])["errorCode"] == ErrorCode.INTERNAL_ERROR
