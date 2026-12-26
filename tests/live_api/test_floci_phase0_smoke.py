from __future__ import annotations

import json
import os
import selectors
import subprocess
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import boto3
import pytest
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parents[2]
FLOCI_ENV_DIR = REPO_ROOT / "tofu" / "application" / "environments" / "floci"
FLOCI_ENDPOINT = "http://localhost:4566"


def _http(
    method: str, url: str, *, headers: dict[str, str] | None = None, timeout: float = 30.0
) -> tuple[int, Any, str]:
    req = Request(url, method=method, headers=headers or {})
    try:
        with urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8")
            status = resp.status
    except HTTPError as exc:
        text = exc.read().decode("utf-8")
        status = exc.code
    try:
        return status, json.loads(text), text
    except json.JSONDecodeError:
        return status, None, text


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
    outputs = _tofu_outputs()
    api_id = os.environ.get("FLOCI_REST_API_ID") or outputs.get("rest_api_id")
    pool_id = os.environ.get("FLOCI_USER_POOL_ID") or outputs.get("cognito_user_pool_id")
    client_id = os.environ.get("FLOCI_CLIENT_ID") or outputs.get("cognito_client_id")
    if not api_id or not pool_id or not client_id:
        pytest.fail("Floci stack outputs missing; apply tofu/application/environments/floci first")
    return {
        "api_id": str(api_id),
        "user_pool_id": str(pool_id),
        "client_id": str(client_id),
        "base_url": f"{FLOCI_ENDPOINT}/restapis/{api_id}/v1/_user_request_",
    }


@pytest.fixture(scope="module")
def cognito_client() -> Any:
    return boto3.client(
        "cognito-idp",
        endpoint_url=FLOCI_ENDPOINT,
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )


def test_public_health_returns_200_with_ddb_and_s3_ok(floci_stack: dict[str, str]) -> None:
    status, body, raw = _http("GET", f"{floci_stack['base_url']}/api/public/health")
    assert status == 200, raw
    assert body["ok"] is True
    assert body["tier"] == "public"
    assert body["ddbOk"] is True
    assert body["s3Ok"] is True
    assert body["pythonVersion"].startswith("3.14")


def test_v1_health_without_authorization_returns_401(floci_stack: dict[str, str]) -> None:
    status, _, _ = _http("GET", f"{floci_stack['base_url']}/api/v1/health")
    assert status == 401


def test_v1_health_with_cognito_id_token_returns_claims(floci_stack: dict[str, str], cognito_client: Any) -> None:
    email = f"phase0-smoke-{uuid.uuid4().hex[:12]}@example.com"
    password = f"FlociProbe!{uuid.uuid4().hex[:12]}aA"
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
        )
        id_token = auth["AuthenticationResult"]["IdToken"]
        status, body, raw = _http(
            "GET",
            f"{floci_stack['base_url']}/api/v1/health",
            headers={"Authorization": f"Bearer {id_token}"},
        )
        assert status == 200, raw
        assert body["ok"] is True
        assert body["tier"] == "v1"
        assert body["sub"] == sub
        assert body["email"] == email
    finally:
        try:
            cognito_client.admin_delete_user(UserPoolId=pool_id, Username=email)
        except ClientError:
            pass


def test_local_server_proxies_api_and_serves_spa_fallback(floci_stack: dict[str, str], tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<!doctype html><title>shell</title><p>floci-shell</p>", encoding="utf-8")
    env = dict(os.environ)
    env.update(
        {
            "FLOCI_REST_API_ID": floci_stack["api_id"],
            "STAGE": "v1",
            "PORT": "0",
            "HOST": "127.0.0.1",
            "STATIC_DIR": str(tmp_path),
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
    try:
        assert proc.stdout is not None
        selector = selectors.DefaultSelector()
        selector.register(proc.stdout, selectors.EVENT_READ)
        ready_port = None
        for _ in range(20):
            events = selector.select(timeout=1.0)
            if not events:
                if proc.poll() is not None:
                    pytest.fail(f"floci_local_server exited early: {proc.stderr.read() if proc.stderr else ''}")
                continue
            line = proc.stdout.readline()
            if line.startswith("listening on http://127.0.0.1:"):
                ready_port = int(line.strip().rsplit(":", 1)[1])
                break
        assert ready_port is not None and ready_port > 0
        origin = f"http://127.0.0.1:{ready_port}"

        status, body, raw = _http("GET", f"{origin}/api/public/health")
        assert status == 200, raw
        assert body["ok"] is True

        status, _, html = _http("GET", f"{origin}/scouts/nonexistent/spa/route")
        assert status == 200
        assert "floci-shell" in html
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
