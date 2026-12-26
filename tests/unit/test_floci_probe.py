from __future__ import annotations

import json
import sys
from unittest.mock import MagicMock

import pytest

from src.handlers import floci_probe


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


class TestPublicHealth:
    @pytest.mark.parametrize(
        "path",
        ["/api/public/health", "/api/public/health/", "/v1/api/public/health", "/v1/api/public/health/"],
    )
    def test_get_public_health_checks_ddb_and_s3(self, fake_tables: MagicMock, fake_s3: MagicMock, path: str) -> None:
        result = floci_probe.lambda_handler({"httpMethod": "GET", "path": path}, None)

        assert result["statusCode"] == 200
        assert result["isBase64Encoded"] is False
        assert result["headers"]["Content-Type"] == "application/json"
        body = json.loads(result["body"])
        assert body == {
            "ok": True,
            "tier": "public",
            "ddbOk": True,
            "s3Ok": True,
            "pythonVersion": sys.version.split()[0],
        }
        fake_tables.accounts.get_item.assert_called_once_with(Key={"accountId": "HEALTH#PROBE"})
        fake_s3.head_bucket.assert_called_once_with(Bucket="exports-test-bucket")

    def test_http_method_from_v2_context(self, fake_tables: MagicMock, fake_s3: MagicMock) -> None:
        event = {"requestContext": {"http": {"method": "get"}}, "rawPath": "/api/public/health"}
        result = floci_probe.lambda_handler(event, None)
        assert result["statusCode"] == 200


class TestV1Health:
    def test_authenticated_claims_returned(self) -> None:
        event = {
            "httpMethod": "GET",
            "path": "/api/v1/health",
            "requestContext": {"authorizer": {"claims": {"sub": "user-123", "email": "a@b.test"}}},
        }
        result = floci_probe.lambda_handler(event, None)
        assert result["statusCode"] == 200
        assert json.loads(result["body"]) == {"ok": True, "tier": "v1", "sub": "user-123", "email": "a@b.test"}

    def test_claims_without_email_or_sub(self) -> None:
        event = {
            "httpMethod": "GET",
            "path": "/v1/api/v1/health",
            "requestContext": {"authorizer": {"claims": {"sub": "user-9"}}},
        }
        result = floci_probe.lambda_handler(event, None)
        assert json.loads(result["body"]) == {"ok": True, "tier": "v1", "sub": "user-9", "email": None}

    @pytest.mark.parametrize(
        "request_context",
        [
            {},
            {"authorizer": None},
            {"authorizer": {}},
            {"authorizer": {"claims": None}},
            {"authorizer": {"claims": {}}},
            {"authorizer": {"claims": "bad"}},
        ],
    )
    def test_missing_claims_return_401(self, request_context: dict) -> None:
        event = {"httpMethod": "GET", "path": "/api/v1/health", "requestContext": request_context}
        result = floci_probe.lambda_handler(event, None)
        assert result["statusCode"] == 401
        assert json.loads(result["body"])["ok"] is False


class TestFallbacks:
    @pytest.mark.parametrize(
        "event",
        [
            {"httpMethod": "POST", "path": "/api/public/health"},
            {"httpMethod": "GET", "path": "/api/unknown"},
            {"httpMethod": "GET", "path": "/api/public/health/extra"},
            {"httpMethod": "GET", "path": "/api"},
            {"httpMethod": "GET"},
            {"httpMethod": "GET", "path": ""},
            {"httpMethod": "GET", "path": 123, "rawPath": None},
            {},
        ],
    )
    def test_unknown_route_or_method_returns_404(self, event: dict) -> None:
        result = floci_probe.lambda_handler(event, None)
        assert result["statusCode"] == 404
        assert json.loads(result["body"]) == {"ok": False, "error": "NOT_FOUND"}

    def test_route_path_empty_returns_root(self) -> None:
        assert floci_probe._route_path({"path": "/"}) == "/"
