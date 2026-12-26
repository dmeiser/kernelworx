from __future__ import annotations

import json
import os
import sys
from typing import Any

try:  # pragma: no cover
    from utils.boto import get_s3_client
    from utils.dynamodb import tables
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.boto import get_s3_client
    from ..utils.dynamodb import tables


def _response(status_code: int, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload),
        "isBase64Encoded": False,
    }


def _http_method(event: dict[str, Any]) -> str:
    method = event.get("httpMethod")
    if not isinstance(method, str):
        http_ctx = (event.get("requestContext") or {}).get("http") or {}
        method = str(http_ctx.get("method", ""))
    return method.upper()


def _route_path(event: dict[str, Any]) -> str:
    raw_path = event.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        raw_path = str(event.get("rawPath", ""))
    path = raw_path.rstrip("/")
    _, sep, suffix = path.partition("/api/")
    if sep:
        return f"/api/{suffix}".rstrip("/")
    return path or "/"


def _claims(event: dict[str, Any]) -> dict[str, Any] | None:
    authorizer = (event.get("requestContext") or {}).get("authorizer") or {}
    claims = authorizer.get("claims")
    return claims if isinstance(claims, dict) else None


def _public_health() -> dict[str, Any]:
    tables.accounts.get_item(Key={"accountId": "HEALTH#PROBE"})
    get_s3_client().head_bucket(Bucket=os.environ["EXPORTS_BUCKET"])
    return _response(
        200,
        {
            "ok": True,
            "tier": "public",
            "ddbOk": True,
            "s3Ok": True,
            "pythonVersion": sys.version.split()[0],
        },
    )


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    if _http_method(event) != "GET":
        return _response(404, {"ok": False, "error": "NOT_FOUND"})
    path = _route_path(event)
    if path == "/api/public/health":
        return _public_health()
    if path == "/api/v1/health":
        claims = _claims(event)
        if not claims:
            return _response(401, {"ok": False, "error": "UNAUTHORIZED"})
        return _response(200, {"ok": True, "tier": "v1", "sub": claims.get("sub"), "email": claims.get("email")})
    return _response(404, {"ok": False, "error": "NOT_FOUND"})
