from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.handlers import floci_probe


@pytest.fixture(autouse=True)
def reset_s3_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(floci_probe, "_s3_client", None)


@pytest.fixture
def fake_tables(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock_tables = MagicMock()
    mock_tables.accounts.get_item.return_value = {"Item": {"accountId": "HEALTH#PROBE"}}
    monkeypatch.setattr(floci_probe, "tables", mock_tables)
    return mock_tables


@pytest.fixture
def fake_s3(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    client = MagicMock()
    client.head_bucket.return_value = {}
    monkeypatch.setenv("EXPORTS_BUCKET", "exports-test-bucket")
    monkeypatch.setattr(floci_probe, "get_s3_client", MagicMock(return_value=client))
    return client


class TestS3Caching:
    def test_s3_client_built_once_lazily(self, fake_tables: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
        client = MagicMock()
        factory = MagicMock(return_value=client)
        monkeypatch.setenv("EXPORTS_BUCKET", "exports-test-bucket")
        monkeypatch.setattr(floci_probe, "get_s3_client", factory)
        assert factory.call_count == 0

        for _ in range(2):
            result = floci_probe.lambda_handler({"httpMethod": "GET", "path": "/api/public/health"}, None)
            assert result["statusCode"] == 200

        assert factory.call_count == 1
        assert floci_probe._s3_client is client

    def test_preexisting_cached_client_reused_without_factory(
        self, fake_tables: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MagicMock()
        factory = MagicMock()
        monkeypatch.setenv("EXPORTS_BUCKET", "exports-test-bucket")
        monkeypatch.setattr(floci_probe, "_s3_client", client)
        monkeypatch.setattr(floci_probe, "get_s3_client", factory)

        assert (
            floci_probe.lambda_handler({"httpMethod": "GET", "path": "/api/public/health"}, None)["statusCode"] == 200
        )
        factory.assert_not_called()


class TestPublicHealth:
    @pytest.mark.parametrize(
        ("event", "expected_path"),
        [
            ({"httpMethod": "GET", "path": "/api/public/health"}, "/api/public/health"),
            ({"httpMethod": "get", "path": "/api/public/health/"}, "/api/public/health"),
            ({"httpMethod": "GET", "path": "/api/public/health/ping"}, "/api/public/health/ping"),
            (
                {
                    "httpMethod": "GET",
                    "path": "/v1/api/public/health/ping",
                    "requestContext": {"stage": "v1"},
                },
                "/api/public/health/ping",
            ),
            (
                {"httpMethod": "GET", "path": "/v1/api/public/health", "requestContext": {"stage": "v1"}},
                "/api/public/health",
            ),
        ],
    )
    def test_get_public_health_routes(
        self, fake_tables: MagicMock, fake_s3: MagicMock, event: dict[str, Any], expected_path: str
    ) -> None:
        result = floci_probe.lambda_handler(event, None)
        assert result["statusCode"] == 200
        assert result["isBase64Encoded"] is False
        assert result["headers"]["Content-Type"] == "application/json"
        body = json.loads(result["body"])
        assert body["ok"] is True and body["ddbOk"] is True and body["s3Ok"] is True
        assert body["pythonVersion"]

    def test_http_method_from_v2_context(self, fake_tables: MagicMock, fake_s3: MagicMock) -> None:
        event = {"requestContext": {"http": {"method": "get"}}, "rawPath": "/api/public/health"}
        assert floci_probe.lambda_handler(event, None)["statusCode"] == 200

    def test_proxy_subpath_on_public_health_accepted(self, fake_tables: MagicMock, fake_s3: MagicMock) -> None:
        result = floci_probe.lambda_handler({"httpMethod": "GET", "path": "/api/public/health/a/b"}, None)
        assert result["statusCode"] == 200

    def test_ddb_failure_returns_503_with_flags(self, fake_s3: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_tables = MagicMock()
        mock_tables.accounts.get_item.side_effect = RuntimeError("ddb down")
        monkeypatch.setattr(floci_probe, "tables", mock_tables)
        result = floci_probe.lambda_handler({"httpMethod": "GET", "path": "/api/public/health"}, None)
        assert result["statusCode"] == 503
        assert json.loads(result["body"]) == {"ok": False, "ddbOk": False, "s3Ok": True}

    def test_s3_failure_returns_503_with_flags(self, fake_tables: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
        client = MagicMock()
        client.head_bucket.side_effect = RuntimeError("s3 down")
        monkeypatch.setenv("EXPORTS_BUCKET", "exports-test-bucket")
        monkeypatch.setattr(floci_probe, "get_s3_client", MagicMock(return_value=client))
        result = floci_probe.lambda_handler({"httpMethod": "GET", "path": "/api/public/health"}, None)
        assert result["statusCode"] == 503
        assert json.loads(result["body"]) == {"ok": False, "ddbOk": True, "s3Ok": False}

    def test_both_failures_and_missing_bucket_env_return_503(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_tables = MagicMock()
        mock_tables.accounts.get_item.side_effect = RuntimeError("ddb down")
        monkeypatch.setattr(floci_probe, "tables", mock_tables)
        monkeypatch.delenv("EXPORTS_BUCKET", raising=False)
        client = MagicMock()
        monkeypatch.setattr(floci_probe, "_s3_client", client)
        result = floci_probe.lambda_handler({"httpMethod": "GET", "path": "/api/public/health"}, None)
        assert result["statusCode"] == 503
        assert json.loads(result["body"]) == {"ok": False, "ddbOk": False, "s3Ok": False}
        client.head_bucket.assert_not_called()


class TestV1Health:
    @pytest.mark.parametrize(
        ("path", "stage"),
        [
            ("/api/v1/health", None),
            ("/api/v1/health/", None),
            ("/api/v1/health/check", None),
            ("/v1/api/v1/health", "v1"),
            ("/v1/api/v1/health/check", "v1"),
        ],
    )
    def test_id_token_claims_returned(self, path: str, stage: str | None) -> None:
        ctx: dict[str, Any] = {"authorizer": {"claims": {"sub": "user-123", "email": "a@b.test", "token_use": "id"}}}
        if stage is not None:
            ctx["stage"] = stage
        result = floci_probe.lambda_handler({"httpMethod": "GET", "path": path, "requestContext": ctx}, None)
        assert result["statusCode"] == 200
        assert result["headers"] == {"Content-Type": "application/json", "Cache-Control": "no-store"}
        assert json.loads(result["body"]) == {
            "ok": True,
            "tier": "v1",
            "sub": "user-123",
            "email": "a@b.test",
            "mfa": None,
        }

    @pytest.mark.parametrize(
        ("mfa_value", "expected"),
        [
            (True, True),
            ("true", True),
            (False, False),
            ("false", False),
            ("True", False),
            (None, False),
            ("ABSENT", None),
        ],
    )
    def test_mfa_claim_parsing(self, mfa_value: Any, expected: bool | None) -> None:
        claims = {"sub": "u", "token_use": "id", "mfa": mfa_value}
        if mfa_value == "ABSENT":
            del claims["mfa"]
        result = floci_probe.lambda_handler(
            {"httpMethod": "GET", "path": "/api/v1/health", "requestContext": {"authorizer": {"claims": claims}}},
            None,
        )
        assert result["statusCode"] == 200
        assert result["headers"]["Cache-Control"] == "no-store"
        assert json.loads(result["body"])["mfa"] is expected

    @pytest.mark.parametrize(
        "request_context",
        [
            {},
            None,
            "bad",
            {"authorizer": None},
            {"authorizer": {}},
            {"authorizer": "bad"},
            {"authorizer": {"claims": None}},
            {"authorizer": {"claims": {}}},
            {"authorizer": {"claims": "bad"}},
            {"authorizer": {"claims": {"sub": "u", "token_use": "access"}}},
            {"authorizer": {"claims": {"sub": "u"}}},
        ],
    )
    def test_missing_or_non_id_claims_return_401(self, request_context: Any) -> None:
        event = {"httpMethod": "GET", "path": "/api/v1/health", "requestContext": request_context}
        result = floci_probe.lambda_handler(event, None)
        assert result["statusCode"] == 401
        assert result["headers"] == {"Content-Type": "application/json", "Cache-Control": "no-store"}
        assert json.loads(result["body"])["ok"] is False

    def test_response_extra_headers_optional(self) -> None:
        plain = floci_probe._response(200, {"ok": True})
        assert plain["headers"] == {"Content-Type": "application/json"}
        custom = floci_probe._response(200, {"ok": True}, {"X-Test": "1", "Cache-Control": "no-store"})
        assert custom["headers"] == {
            "Content-Type": "application/json",
            "X-Test": "1",
            "Cache-Control": "no-store",
        }


class TestFallbacksAndSafety:
    @pytest.mark.parametrize(
        "event",
        [
            {"httpMethod": "POST", "path": "/api/public/health"},
            {"httpMethod": None, "path": "/api/public/health"},
            {"httpMethod": 123, "path": "/api/public/health"},
            {"httpMethod": "GET", "path": "/api/unknown"},
            {"httpMethod": "GET", "path": "/api/public/health-extra"},
            {"httpMethod": "GET", "path": "/api/v1/health-extra"},
            {"httpMethod": "GET", "path": "/api"},
            {"httpMethod": "GET"},
            {"httpMethod": "GET", "path": ""},
            {"httpMethod": "GET", "path": "/", "rawPath": "/"},
            {"httpMethod": "GET", "path": 123, "rawPath": None},
            {"httpMethod": None, "requestContext": None},
            {"httpMethod": None, "requestContext": {"http": "bad"}},
            {"httpMethod": None, "requestContext": {"http": {"method": 42}}},
            {"httpMethod": None, "requestContext": {"http": {}}},
            {},
        ],
    )
    def test_unknown_route_or_method_returns_404(self, event: dict[str, Any]) -> None:
        result = floci_probe.lambda_handler(event, None)
        assert result["statusCode"] == 404
        assert json.loads(result["body"]) == {"ok": False, "error": "NOT_FOUND"}

    def test_method_from_request_context_when_http_method_non_string(self) -> None:
        assert floci_probe._http_method({"httpMethod": 123, "requestContext": "bad"}) == ""
        assert floci_probe._http_method({"httpMethod": None, "requestContext": {"http": {"method": "GET"}}}) == "GET"

    def test_route_path_strips_only_one_stage_segment(self) -> None:
        assert floci_probe._route_path({"path": "/"}) == "/"
        assert (
            floci_probe._route_path({"path": "/v1/v1/api/public/health", "requestContext": {"stage": "v1"}})
            == "/v1/api/public/health"
        )
        assert (
            floci_probe._route_path({"path": "/api/public/health", "requestContext": {"stage": "v1"}})
            == "/api/public/health"
        )
        assert floci_probe._route_path({"path": "/v1/api/public/health", "requestContext": "bad"}) == (
            "/v1/api/public/health"
        )
        assert floci_probe._route_path({"path": "/v1/api/public/health", "requestContext": {"stage": ""}}) == (
            "/v1/api/public/health"
        )
