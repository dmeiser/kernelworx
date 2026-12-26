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

_s3_client: Any = None


def _response(
    status_code: int,
    payload: dict[str, Any],
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    return {
        "statusCode": status_code,
        "headers": headers,
        "body": json.dumps(payload),
        "isBase64Encoded": False,
    }


def _nonempty_str(value: Any) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def _http_method(event: dict[str, Any]) -> str:
    direct = _nonempty_str(event.get("httpMethod"))
    if direct is not None:
        return direct.upper()
    request_context = event.get("requestContext")
    http_ctx = request_context.get("http") if isinstance(request_context, dict) else None
    nested = _nonempty_str(http_ctx.get("method")) if isinstance(http_ctx, dict) else None
    return nested.upper() if nested is not None else ""


def _strip_stage(path: str, event: dict[str, Any]) -> str:
    request_context = event.get("requestContext")
    stage = _nonempty_str(request_context.get("stage")) if isinstance(request_context, dict) else None
    if stage is None:
        return path
    prefix = f"/{stage}/"
    if path.startswith(prefix):
        return "/" + path[len(prefix) :]
    return path


def _route_path(event: dict[str, Any]) -> str:
    raw = _nonempty_str(event.get("path")) or _nonempty_str(event.get("rawPath")) or "/"
    trimmed = raw.rstrip("/")
    path = trimmed if trimmed else "/"
    return _strip_stage(path, event)


def _claims(event: dict[str, Any]) -> dict[str, Any] | None:
    request_context = event.get("requestContext")
    authorizer = request_context.get("authorizer") if isinstance(request_context, dict) else None
    claims = authorizer.get("claims") if isinstance(authorizer, dict) else None
    return claims if isinstance(claims, dict) and claims else None


def _s3() -> Any:
    global _s3_client
    if _s3_client is None:
        _s3_client = get_s3_client()
    return _s3_client


def _check_ddb() -> bool:
    try:
        tables.accounts.get_item(Key={"accountId": "HEALTH#PROBE"})
    except Exception:
        return False
    return True


def _check_s3() -> bool:
    try:
        _s3().head_bucket(Bucket=os.environ["EXPORTS_BUCKET"])
    except Exception:
        return False
    return True


def _public_health() -> dict[str, Any]:
    ddb_ok = _check_ddb()
    s3_ok = _check_s3()
    if not ddb_ok or not s3_ok:
        return _response(503, {"ok": False, "ddbOk": ddb_ok, "s3Ok": s3_ok})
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


def _v1_health(event: dict[str, Any]) -> dict[str, Any]:
    claims = _claims(event)
    no_store = {"Cache-Control": "no-store"}
    if claims is None or claims.get("token_use") != "id":
        return _response(401, {"ok": False, "error": "UNAUTHORIZED"}, no_store)
    mfa: bool | None = claims["mfa"] in (True, "true") if "mfa" in claims else None
    return _response(
        200,
        {
            "ok": True,
            "tier": "v1",
            "sub": claims.get("sub"),
            "email": claims.get("email"),
            "mfa": mfa,
        },
        no_store,
    )


def _is_health_route(path: str, base: str) -> bool:
    return path == base or path.startswith(f"{base}/")


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    if _http_method(event) != "GET":
        return _response(404, {"ok": False, "error": "NOT_FOUND"})
    path = _route_path(event)
    if _is_health_route(path, "/api/public/health"):
        return _public_health()
    if _is_health_route(path, "/api/v1/health"):
        return _v1_health(event)
    return _response(404, {"ok": False, "error": "NOT_FOUND"})
