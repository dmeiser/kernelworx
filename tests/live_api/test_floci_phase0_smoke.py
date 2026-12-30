from __future__ import annotations

import base64
import http.client
import json
import os
import re
import selectors
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import boto3
import pytest
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parents[2]
FLOCI_ENV_DIR = REPO_ROOT / "tofu" / "application" / "environments" / "floci"
FLOCI_ENDPOINT = "http://localhost:4566"
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _live_aws_base_url() -> str | None:
    raw = os.environ.get("TEST_API_ENDPOINT", "").strip()
    if not raw:
        return None
    host = (urlparse(raw).hostname or "").lower()
    if host in LOOPBACK_HOSTS:
        return None
    return raw.removesuffix("/api").rstrip("/")


@pytest.fixture(scope="module", autouse=True)
def _require_local_floci_probe() -> None:
    if _live_aws_base_url() is not None:
        pytest.skip("Floci probe /api/{public,v1}/health routes are only deployed in local Floci")


def _http(
    method: str, url: str, *, headers: dict[str, str] | None = None, timeout: float = 30.0
) -> tuple[int, dict[str, str], Any, str]:
    req = Request(url, method=method, headers=headers or {})
    resp_headers: dict[str, str] = {}
    try:
        with urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8")
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
    except HTTPError as exc:
        text = exc.read().decode("utf-8")
        status = exc.code
        resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
    try:
        return status, resp_headers, json.loads(text), text
    except json.JSONDecodeError:
        return status, resp_headers, None, text


def _decode_jwt_payload(token: str) -> dict[str, Any]:
    parts = token.split(".")
    assert len(parts) == 3
    payload = parts[1]
    padded = payload + "=" * (-len(payload) % 4)
    decoded: dict[str, Any] = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    return decoded


def _raw_http(port: int, method: str, target: str) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request(method, target)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, headers, body
    finally:
        conn.close()


def _tofu_outputs() -> dict[str, Any]:
    proc = subprocess.run(
        ["tofu", f"-chdir={FLOCI_ENV_DIR}", "output", "-json"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0:
        return {}
    raw = json.loads(proc.stdout)
    return {key: entry.get("value") for key, entry in raw.items() if isinstance(entry, dict)}


@pytest.fixture(scope="module")
def floci_stack() -> dict[str, str]:
    live_base = _live_aws_base_url()
    if live_base is not None:
        pool_id = os.environ.get("TEST_USER_POOL_ID")
        client_id = os.environ.get("TEST_USER_POOL_CLIENT_ID")
        if not pool_id or not client_id:
            pytest.fail(
                "TEST_USER_POOL_ID and TEST_USER_POOL_CLIENT_ID are required for non-loopback TEST_API_ENDPOINT"
            )
        return {
            "api_id": "",
            "user_pool_id": pool_id,
            "client_id": client_id,
            "base_url": live_base,
            "region": os.environ.get("TEST_REGION", "us-east-1"),
        }
    outputs = _tofu_outputs()
    api_id = os.environ.get("FLOCI_REST_API_ID") or outputs.get("rest_api_id")
    pool_id = os.environ.get("FLOCI_COGNITO_USER_POOL_ID") or outputs.get("cognito_user_pool_id")
    client_id = os.environ.get("FLOCI_COGNITO_CLIENT_ID") or outputs.get("cognito_client_id")
    if not api_id or not pool_id or not client_id:
        pytest.fail("Floci stack outputs missing; apply tofu/application/environments/floci first")
    return {
        "api_id": str(api_id),
        "user_pool_id": str(pool_id),
        "client_id": str(client_id),
        "base_url": f"{FLOCI_ENDPOINT}/restapis/{api_id}/v1/_user_request_",
        "region": "us-east-1",
    }


@pytest.fixture(scope="module")
def cognito_client() -> Any:
    if _live_aws_base_url() is not None:
        return boto3.client("cognito-idp", region_name=os.environ.get("TEST_REGION", "us-east-1"))
    return boto3.client(
        "cognito-idp",
        endpoint_url=FLOCI_ENDPOINT,
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )


@pytest.fixture(scope="module")
def smoke_tokens(floci_stack: dict[str, str], cognito_client: Any) -> Any:
    email = f"phase0-smoke-{uuid.uuid4().hex[:12]}@example.com"
    password = f"FlociProbe1!{uuid.uuid4().hex[:12]}aA"
    pool_id = floci_stack["user_pool_id"]
    created = cognito_client.admin_create_user(
        UserPoolId=pool_id,
        Username=email,
        UserAttributes=[
            {"Name": "email", "Value": email},
            {"Name": "email_verified", "Value": "true"},
        ],
        MessageAction="SUPPRESS",
    )
    sub = next(attr["Value"] for attr in created["User"]["Attributes"] if attr["Name"] == "sub")
    try:
        cognito_client.admin_set_user_password(
            UserPoolId=pool_id,
            Username=email,
            Password=password,
            Permanent=True,
        )
        auth = cognito_client.admin_initiate_auth(
            UserPoolId=pool_id,
            ClientId=floci_stack["client_id"],
            AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": password},
        )["AuthenticationResult"]
        yield {
            "sub": sub,
            "email": email,
            "id_token": auth["IdToken"],
            "access_token": auth["AccessToken"],
        }
    finally:
        try:
            cognito_client.admin_delete_user(UserPoolId=pool_id, Username=email)
        except ClientError:
            pass


@pytest.fixture(scope="module")
def local_server(floci_stack: dict[str, str], tmp_path_factory: pytest.TempPathFactory) -> Any:
    if _live_aws_base_url() is not None:
        pytest.skip("test_local_server_* checks only run against local Floci")
    static_dir = tmp_path_factory.mktemp("floci-static")
    (static_dir / "index.html").write_text(
        '<!doctype html><html><head><meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'self'; connect-src 'self'; img-src 'self' data:\">"
        "</head><body><p>floci-shell</p></body></html>",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env.update(
        {
            "FLOCI_REST_API_ID": floci_stack["api_id"],
            "FLOCI_STAGE": "v1",
            "FLOCI_PORT": "0",
            "FLOCI_HOST": "127.0.0.1",
            "FLOCI_STATIC_DIR": str(static_dir),
            "FLOCI_ENDPOINT_URL": FLOCI_ENDPOINT,
        }
    )
    proc = subprocess.Popen(
        ["node", str(REPO_ROOT / "scripts" / "floci_local_server.mjs")],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    stderr_lines: list[str] = []

    def drain_stderr() -> None:
        if proc.stderr is None:
            return
        for line in proc.stderr:
            stderr_lines.append(line)

    stderr_thread = threading.Thread(target=drain_stderr, daemon=True)
    stderr_thread.start()

    port = None
    try:
        assert proc.stdout is not None
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            deadline_lines = 0
            while port is None and deadline_lines < 20:
                deadline_lines += 1
                events = selector.select(timeout=1.0)
                if not events:
                    if proc.poll() is not None:
                        stderr_thread.join(timeout=2)
                        pytest.fail(f"floci_local_server exited early: {''.join(stderr_lines)}")
                    continue
                line = proc.stdout.readline()
                match = re.search(r"listening on http://[^:\s]+:(\d+)", line)
                if match:
                    port = int(match.group(1))
                    break
        if port is None:
            stderr_thread.join(timeout=1)
            pytest.fail(f"floci_local_server did not report listening port: {''.join(stderr_lines)}")
        yield port
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        stderr_thread.join(timeout=5)


def test_public_health_returns_200_with_ddb_s3_and_python314(floci_stack: dict[str, str]) -> None:
    status, _, body, raw = _http("GET", f"{floci_stack['base_url']}/api/public/health")
    assert status == 200, raw
    assert body["ok"] is True
    assert body["tier"] == "public"
    assert body["ddbOk"] is True
    assert body["s3Ok"] is True
    assert body["pythonVersion"].startswith("3.14")


def test_public_health_proxy_subpath_returns_200(floci_stack: dict[str, str]) -> None:
    status, _, body, raw = _http("GET", f"{floci_stack['base_url']}/api/public/health/ping")
    assert status == 200, raw
    assert body["ok"] is True and body["ddbOk"] is True and body["s3Ok"] is True


def test_v1_health_without_authorization_returns_401(floci_stack: dict[str, str]) -> None:
    status, _, _, _ = _http("GET", f"{floci_stack['base_url']}/api/v1/health")
    assert status == 401


def test_v1_health_with_invalid_bearer_returns_401(floci_stack: dict[str, str]) -> None:
    status, _, _, _ = _http(
        "GET", f"{floci_stack['base_url']}/api/v1/health", headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert status == 401


def test_v1_health_with_access_token_returns_401(floci_stack: dict[str, str], smoke_tokens: dict[str, str]) -> None:
    status, _, _, _ = _http(
        "GET",
        f"{floci_stack['base_url']}/api/v1/health",
        headers={"Authorization": f"Bearer {smoke_tokens['access_token']}"},
    )
    assert status == 401


def test_v1_health_with_cognito_id_token_returns_claims(
    floci_stack: dict[str, str], smoke_tokens: dict[str, str]
) -> None:
    decoded_claims = _decode_jwt_payload(smoke_tokens["id_token"])
    assert "mfa" in decoded_claims

    status, headers, body, raw = _http(
        "GET",
        f"{floci_stack['base_url']}/api/v1/health",
        headers={"Authorization": f"Bearer {smoke_tokens['id_token']}"},
    )
    assert status == 200, raw
    assert headers.get("cache-control") == "no-store"
    assert body["ok"] is True
    assert body["tier"] == "v1"
    assert body["sub"] == smoke_tokens["sub"]
    assert body["email"] == smoke_tokens["email"]
    assert isinstance(body["mfa"], bool)


def test_v1_health_proxy_subpath_with_id_token_returns_200(
    floci_stack: dict[str, str], smoke_tokens: dict[str, str]
) -> None:
    status, _, body, raw = _http(
        "GET",
        f"{floci_stack['base_url']}/api/v1/health/check",
        headers={"Authorization": f"Bearer {smoke_tokens['id_token']}"},
    )
    assert status == 200, raw
    assert body["ok"] is True and body["tier"] == "v1"


def test_local_server_proxies_api(local_server: int) -> None:
    status, _, body, raw = _http("GET", f"http://127.0.0.1:{local_server}/api/public/health")
    assert status == 200, raw
    assert body["ok"] is True and body["ddbOk"] is True and body["s3Ok"] is True


@pytest.mark.parametrize(
    "target",
    ["/api/../_floci/health", "/api/%2e%2e/_floci/health", "/api%2f_floci/health"],
)
def test_local_server_rejects_path_traversal(local_server: int, target: str) -> None:
    status, _, _ = _raw_http(local_server, "GET", target)
    assert status in (400, 404)


def test_local_server_injects_floci_origin_into_index_csp(local_server: int) -> None:
    status, headers, html = _raw_http(local_server, "GET", "/index.html")
    assert status == 200
    assert "text/html" in headers.get("content-type", "")
    match = re.search(r'<meta[^>]*http-equiv="Content-Security-Policy"[^>]*>', html)
    assert match is not None
    tag = match.group(0)
    content_match = re.search(r'content="([^"]*)"', tag)
    assert content_match is not None
    directives = {}
    for directive in content_match.group(1).split(";"):
        tokens = directive.strip().split()
        if tokens:
            directives[tokens[0]] = tokens[1:]
    for name in ("connect-src", "img-src", "form-action"):
        assert FLOCI_ENDPOINT in directives.get(name, []), (name, directives)
    assert "'self'" in directives.get("form-action", []), directives


def test_local_server_falls_back_to_spa_for_api_prefixed_route(local_server: int) -> None:
    status, headers, html = _raw_http(local_server, "GET", "/api-status")
    assert status == 200
    assert "text/html" in headers.get("content-type", "")
    assert "floci-shell" in html
