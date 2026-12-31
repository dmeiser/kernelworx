#!/usr/bin/env python3
# cspell:ignore getuid signum Soopers Safeway
"""Single-command local Floci bring-up, frontend build, demo seed, and dev server."""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import FrameType
from typing import Any
from zoneinfo import ZoneInfo

import boto3
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.seed_e2e_floci import (  # noqa: E402
    UserSpec,
    _boto3_kwargs,
    _ensure_admin_group,
    _ensure_cognito_user,
    _table_names,
    _totp_code,
    _wait_for_next_totp_window,
    cleanup_dynamodb_users,
)

FLOCI_ENDPOINT = "http://localhost:4566"
REGION = "us-east-1"
CONTAINER_NAME = "floci"
FLOCI_IMAGE = "docker.io/floci/floci:latest"
HEALTH_PATH = "/_floci/health"
HEALTH_TIMEOUT_SECONDS = 60.0
HEALTH_POLL_SECONDS = 1.0

_FLOCI_CONTAINER_ENV = {
    "FLOCI_DOCKER_HOST_OVERRIDE": "127.0.0.1",
    "FLOCI_SERVICES_LAMBDA_DOCKER_NETWORK": "host",
    "FLOCI_SERVICES_LAMBDA_HONOUR_ARCHITECTURES": "false",
    "FLOCI_SECURITY_ALLOW_PRIVATE_JWT_TARGETS": "true",
}

_ROUTE_LAMBDA_KEYS = {
    "/api/v1/account": "account-operations",
    "/api/v1/admin": "admin-operations",
    "/api/v1/profiles": "profile-sharing-operations",
    "/api/v1/catalogs": "catalog-operations",
    "/api/v1/campaigns": "campaign-order-operations",
    "/api/v1/payments": "payment-operations",
    "/api/v1/units": "unit-operations",
    "/api/v1/inventory": "inventory-operations",
    "/api/v1/show-and-sells": "show-and-sell-operations",
    "/api/v1/datasets": "dataset-operations",
}

DEFAULT_PORT = 4173
LOCAL_TIMEZONE = "America/Denver"
LOCAL_PASSWORD = "LocalDev!Popcorn2026"
ALEX_EMAIL = "alex@local.test"
CASEY_EMAIL = "casey@local.test"
ADMIN_EMAIL = "admin@local.test"
TOTP_CACHE_FILE = Path("/tmp/kernelworx-local-floci-totp.json")
DEFAULT_EXPORTS_BUCKET = "kernelworx-exports-ue1-floci"

LOCAL_USER_SPECS = (
    UserSpec("parent", ALEX_EMAIL, LOCAL_PASSWORD, "LOCAL_ALEX_PASSWORD"),
    UserSpec("coparent", CASEY_EMAIL, LOCAL_PASSWORD, "LOCAL_CASEY_PASSWORD"),
    UserSpec("admin", ADMIN_EMAIL, LOCAL_PASSWORD, "LOCAL_ADMIN_PASSWORD", is_admin=True, with_totp=True),
)

LOCAL_USER_NAMES = {
    ALEX_EMAIL: ("Alex", "Rivera"),
    CASEY_EMAIL: ("Casey", "Morgan"),
    ADMIN_EMAIL: ("Jordan", "Taylor"),
}

_CATALOG_PRODUCTS = (
    ("Caramel Corn", 3000),
    ("Butter Popcorn", 2000),
    ("Chocolate Drizzle", 2500),
    ("White Cheddar", 1500),
)
_TOTP_REJECT_CODES = frozenset(
    {"CodeMismatchException", "ExpiredCodeException", "NotAuthorizedException", "EnableSoftwareTokenMFAException"}
)


class LocalApiError(RuntimeError):
    """HTTP failure from a Floci REST v1 request."""

    def __init__(self, method: str, path: str, status: int, body: Any, raw: str) -> None:
        self.method = method
        self.path = path
        self.status = status
        self.body = body
        self.raw = raw
        super().__init__(f"{method} {path} failed with HTTP {status}: {raw[:500]}")


@dataclass
class LocalIdentity:
    email: str
    username: str
    sub: str
    password: str
    id_token: str
    access_token: str
    totp_secret: str = ""


def _run_checked(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
    timeout: int = 1800,
) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Command failed to run: {' '.join(cmd)}: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Command exited {proc.returncode}: {' '.join(cmd)}\n{detail[-2000:]}")
    return proc


def _probe_http_status(url: str, timeout: float) -> int:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return int(getattr(resp, "status", 200))
    except urllib.error.HTTPError as exc:
        return int(exc.code)
    except urllib.error.URLError, OSError:
        return 0


def floci_is_healthy() -> bool:
    return _probe_http_status(f"{FLOCI_ENDPOINT}{HEALTH_PATH}", timeout=2.0) == 200


def _find_container_runtime() -> str | None:
    return os.environ.get("CONTAINER_RUNTIME") or shutil.which("podman") or shutil.which("docker")


def _container_runtime() -> str:
    runtime = _find_container_runtime()
    if not runtime:
        raise RuntimeError(
            "Floci is not running and neither podman nor docker was found. "
            "Install Podman/Docker or set CONTAINER_RUNTIME to a container runtime binary."
        )
    return runtime


def _docker_socket_mount() -> str:
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    podman_socket = Path(xdg_runtime) / "podman" / "podman.sock"
    if podman_socket.exists():
        return f"{podman_socket}:/var/run/docker.sock"
    return "/var/run/docker.sock:/var/run/docker.sock"


def _warn_if_reused_floci_misconfigured() -> None:
    runtime = _find_container_runtime()
    if not runtime:
        return
    try:
        inspect = subprocess.run(
            [runtime, "container", "inspect", CONTAINER_NAME],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if inspect.returncode != 0:
            return
        data = json.loads(inspect.stdout)
    except OSError, subprocess.TimeoutExpired, ValueError:
        return
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return

    info = data[0]
    host_config = info.get("HostConfig")
    network_mode = host_config.get("NetworkMode") if isinstance(host_config, dict) else None
    config = info.get("Config")
    raw_env = config.get("Env") if isinstance(config, dict) else None
    env_entries = {entry for entry in raw_env if isinstance(entry, str)} if isinstance(raw_env, list) else set()

    problems: list[str] = []
    if network_mode != "host":
        problems.append(f"NetworkMode={network_mode!r} (expected 'host')")
    for key, value in _FLOCI_CONTAINER_ENV.items():
        if f"{key}={value}" not in env_entries:
            problems.append(f"missing env {key}={value}")
    if problems:
        print(f"Warning: reused Floci container configuration issue: {', '.join(problems)}")
        print(f"Fix: {Path(runtime).name} rm -f floci && make local")


def ensure_floci_running() -> None:
    if floci_is_healthy():
        print(f"Reusing running Floci at {FLOCI_ENDPOINT}")
        _warn_if_reused_floci_misconfigured()
        return

    runtime = _container_runtime()
    inspect = subprocess.run(
        [runtime, "container", "inspect", CONTAINER_NAME],
        capture_output=True,
        text=True,
        check=False,
    )
    if inspect.returncode == 0:
        _run_checked([runtime, "start", CONTAINER_NAME])
    else:
        run_cmd = [runtime, "run", "-d", "--name", CONTAINER_NAME, "--network", "host"]
        if Path(runtime).name == "podman":
            run_cmd.extend(["--security-opt", "label=disable"])
        run_cmd.extend(["-v", _docker_socket_mount()])
        for key, value in _FLOCI_CONTAINER_ENV.items():
            run_cmd.extend(["-e", f"{key}={value}"])
        run_cmd.append(FLOCI_IMAGE)
        _run_checked(run_cmd)

    deadline = time.monotonic() + HEALTH_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if floci_is_healthy():
            return
        time.sleep(HEALTH_POLL_SECONDS)
    raise RuntimeError(f"Floci did not become healthy at {FLOCI_ENDPOINT}{HEALTH_PATH} within 60 seconds")


def _lambda_layer_current(repo_root: Path) -> bool:
    layer_dir = repo_root / ".build" / "lambda-layer"
    python_dir = layer_dir / "python"
    req_file = layer_dir / "requirements.txt"
    if not (python_dir.is_dir() and req_file.is_file()):
        return False
    try:
        if not any(p.name.endswith(".dist-info") for p in python_dir.iterdir()):
            return False
        if not (python_dir / "jinja2").is_dir():
            return False
        expected = req_file.read_text(encoding="utf-8")
    except OSError:
        return False

    try:
        proc = subprocess.run(
            ["uv", "export", "--no-dev", "--format", "requirements.txt", "--no-hashes"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    except OSError, subprocess.TimeoutExpired:
        return False
    if proc.returncode != 0:
        return False
    return expected == proc.stdout


def ensure_lambda_layer(*, skip_apply: bool = False) -> None:
    if _lambda_layer_current(REPO_ROOT):
        return
    print("Building Lambda dependency layer (scripts/build-lambda-layer.sh)...")
    _run_checked(["bash", str(REPO_ROOT / "scripts" / "build-lambda-layer.sh")], cwd=REPO_ROOT)
    if skip_apply:
        print("Note: Lambda layer was rebuilt; re-run `make local` without SKIP_APPLY=1 to deploy it to Floci.")


def load_tofu_stack(skip_apply: bool = False) -> dict[str, Any]:
    floci_dir = REPO_ROOT / "tofu" / "application" / "environments" / "floci"
    env = os.environ.copy()
    env.update(
        {
            "AWS_ACCESS_KEY_ID": "test",
            "AWS_SECRET_ACCESS_KEY": "test",
            "AWS_DEFAULT_REGION": REGION,
            "AWS_EC2_METADATA_DISABLED": "true",
        }
    )
    chdir = f"-chdir={floci_dir}"
    if not skip_apply:
        if not (floci_dir / ".terraform").is_dir():
            print("Initializing OpenTofu Floci stack...")
            _run_checked(["tofu", chdir, "init", "-input=false"], env=env)
        print("Applying OpenTofu Floci stack (this can take a few minutes)...")
        _run_checked(["tofu", chdir, "apply", "-auto-approve", "-input=false"], env=env)

    print("Reading OpenTofu Floci outputs...")
    out = _run_checked(["tofu", chdir, "output", "-json"], env=env)
    try:
        raw = json.loads(out.stdout)
    except ValueError as exc:
        raise RuntimeError("tofu output -json did not return valid JSON") from exc
    outputs = (
        {key: entry.get("value") for key, entry in raw.items() if isinstance(entry, dict) and "value" in entry}
        if isinstance(raw, dict)
        else {}
    )

    missing = [name for name in ("rest_api_id", "cognito_user_pool_id", "cognito_client_id") if not outputs.get(name)]
    if missing:
        raise RuntimeError(
            f"Missing required OpenTofu Floci outputs: {', '.join(missing)}. Apply the floci stack first."
        )

    tables = _table_names(outputs.get("table_names"))
    return {
        "rest_api_id": str(outputs["rest_api_id"]),
        "cognito_user_pool_id": str(outputs["cognito_user_pool_id"]),
        "cognito_client_id": str(outputs["cognito_client_id"]),
        "exports_bucket": str(outputs.get("exports_bucket") or DEFAULT_EXPORTS_BUCKET),
        "table_names": tables,
        # Convenience aliases matching seed_e2e_floci naming.
        "pool_id": str(outputs["cognito_user_pool_id"]),
        "client_id": str(outputs["cognito_client_id"]),
        "tables": tables,
    }


def _frontend_deps_current(frontend_dir: Path) -> bool:
    node_modules = frontend_dir / "node_modules"
    hidden_lock_path = node_modules / ".package-lock.json"
    package_json_path = frontend_dir / "package.json"
    package_lock_path = frontend_dir / "package-lock.json"
    if not (
        node_modules.is_dir()
        and hidden_lock_path.is_file()
        and package_json_path.is_file()
        and package_lock_path.is_file()
    ):
        return False

    try:
        package_json = json.loads(package_json_path.read_text(encoding="utf-8"))
        package_lock = json.loads(package_lock_path.read_text(encoding="utf-8"))
        hidden_lock = json.loads(hidden_lock_path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return False
    if not (isinstance(package_json, dict) and isinstance(package_lock, dict) and isinstance(hidden_lock, dict)):
        return False

    for section in ("dependencies", "devDependencies"):
        deps = package_json.get(section)
        if isinstance(deps, dict):
            for name in deps:
                if not (node_modules / name).is_dir():
                    return False

    lock_packages = package_lock.get("packages")
    installed_packages = hidden_lock.get("packages")
    if not (isinstance(lock_packages, dict) and isinstance(installed_packages, dict)):
        return False
    for pkg_key, meta in lock_packages.items():
        if pkg_key == "" or not isinstance(meta, dict) or meta.get("optional"):
            continue
        installed_meta = installed_packages.get(pkg_key)
        if not isinstance(installed_meta, dict) or installed_meta.get("version") != meta.get("version"):
            return False
    return True


def build_frontend(port: int, stack: dict[str, Any]) -> None:
    if not _frontend_deps_current(REPO_ROOT / "frontend"):
        print("Installing frontend dependencies (npm ci)...")
        _run_checked(["npm", "--prefix", "frontend", "ci"], cwd=REPO_ROOT)
    print("Building frontend for the local Floci environment...")
    env = os.environ.copy()
    origin = f"http://localhost:{port}"
    env.update(
        {
            "VITE_COGNITO_USER_POOL_ID": str(stack["cognito_user_pool_id"]),
            "VITE_COGNITO_USER_POOL_CLIENT_ID": str(stack["cognito_client_id"]),
            "VITE_COGNITO_ENDPOINT": "/__floci/cognito",
            "VITE_API_ENDPOINT": f"{origin}/api",
            "VITE_OAUTH_REDIRECT_SIGNIN": f"{origin}/",
            "VITE_OAUTH_REDIRECT_SIGNOUT": f"{origin}/",
        }
    )
    _run_checked(["npm", "--prefix", "frontend", "run", "build"], env=env, cwd=REPO_ROOT)


def _seg(value: Any) -> str:
    return urllib.parse.quote(str(value), safe="")


class RestClient:
    """Direct client for Floci's `_user_request_` API Gateway emulation endpoint."""

    def __init__(self, rest_api_id: str, port: int, *, timeout: float = 120.0) -> None:
        self.base_url = f"{FLOCI_ENDPOINT}/restapis/{rest_api_id}/v1/_user_request_"
        self.origin = f"http://localhost:{port}"
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        *,
        token: str,
        body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        expected_status: int | tuple[int, ...] = 200,
    ) -> Any:
        headers = {
            "Authorization": f"Bearer {token}",
            "Origin": self.origin,
            # http_router._check_csrf accepts HX-Request: true or X-Requested-With: fetch.
            "X-Requested-With": "XMLHttpRequest",
            "HX-Request": "true",
            "Content-Type": "application/json",
        }
        data: bytes | None = None
        if method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            headers["Idempotency-Key"] = idempotency_key or str(uuid.uuid4())
        if body is not None:
            data = json.dumps(body).encode("utf-8")

        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                status = int(getattr(resp, "status", 200))
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            status = int(exc.code)
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Unable to reach Floci REST endpoint for {method} {path}: {exc}") from exc

        parsed: Any = None
        if raw:
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
        allowed = (expected_status,) if isinstance(expected_status, int) else expected_status
        if status not in allowed:
            raise LocalApiError(method, path, status, parsed, raw)
        return parsed


def _read_totp_cache(path: Path | None = None) -> dict[str, str]:
    target = path or TOTP_CACHE_FILE
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if isinstance(v, str) and v}


def load_cached_secret(pool_id: str, path: Path | None = None) -> str:
    return _read_totp_cache(path).get(pool_id, "")


def save_cached_secret(pool_id: str, secret: str, path: Path | None = None) -> None:
    target = path or TOTP_CACHE_FILE
    data = _read_totp_cache(target)
    if secret:
        data[pool_id] = secret
    else:
        data.pop(pool_id, None)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data), encoding="utf-8")
    target.chmod(0o600)


def _password_auth(cognito: Any, pool_id: str, client_id: str, email: str, password: str) -> dict[str, Any]:
    return dict(
        cognito.admin_initiate_auth(
            UserPoolId=pool_id,
            ClientId=client_id,
            AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": password},
        )
    )


def _jwt_claims(token: str) -> dict[str, Any]:
    try:
        part = token.split(".")[1]
        padded = part + "=" * (-len(part) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except IndexError, ValueError, TypeError:
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _has_admin_mfa_claims(tokens: dict[str, Any]) -> bool:
    claims = _jwt_claims(str(tokens.get("IdToken") or ""))
    mfa = claims.get("mfa") is True or claims.get("mfa") == "true"
    groups = claims.get("cognito:groups") or []
    if isinstance(groups, str):
        groups = groups.replace(",", " ").split()
    return bool(mfa and "ADMIN" in groups)


def _respond_totp_tokens(
    cognito: Any,
    client_id: str,
    session: str,
    email: str,
    secret: str,
    *,
    attempts: int = 4,
) -> dict[str, Any] | None:
    for index in range(attempts):
        try:
            result = cognito.respond_to_auth_challenge(
                ChallengeName="SOFTWARE_TOKEN_MFA",
                ClientId=client_id,
                Session=session,
                ChallengeResponses={"USERNAME": email, "SOFTWARE_TOKEN_MFA_CODE": _totp_code(secret)},
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in _TOTP_REJECT_CODES:
                raise
            if index + 1 < attempts:
                time.sleep(1.1)
            continue
        tokens = result.get("AuthenticationResult")
        if tokens:
            return dict(tokens)
    return None


def _challenge_admin_tokens(
    cognito: Any, pool_id: str, client_id: str, email: str, password: str, secret: str
) -> dict[str, Any]:
    for _ in range(3):
        challenge = _password_auth(cognito, pool_id, client_id, email, password)
        if challenge.get("ChallengeName") != "SOFTWARE_TOKEN_MFA":
            tokens = challenge.get("AuthenticationResult")
            if tokens and _has_admin_mfa_claims(dict(tokens)):
                return dict(tokens)
            raise RuntimeError(f"Expected SOFTWARE_TOKEN_MFA challenge for {email}, got no MFA token")
        tokens = _respond_totp_tokens(cognito, client_id, str(challenge.get("Session") or ""), email, secret)
        if tokens and _has_admin_mfa_claims(tokens):
            return tokens
        time.sleep(1.1)
    raise RuntimeError(f"SOFTWARE_TOKEN_MFA challenge did not yield an mfa:true admin token for {email}")


def _enroll_admin_totp(cognito: Any, pool_id: str, username: str, access_token: str) -> str:
    secret = str(cognito.associate_software_token(AccessToken=access_token)["SecretCode"])
    verified = False
    for _ in range(4):
        result = cognito.verify_software_token(AccessToken=access_token, UserCode=_totp_code(secret))
        if result.get("Status") == "SUCCESS":
            verified = True
            break
        time.sleep(1.1)
    if not verified:
        raise RuntimeError(f"TOTP verification failed for {username}")
    cognito.admin_set_user_mfa_preference(
        UserPoolId=pool_id,
        Username=username,
        SoftwareTokenMfaSettings={"Enabled": True, "PreferredMfa": True},
    )
    save_cached_secret(pool_id, secret)
    _wait_for_next_totp_window()
    return secret


def _ensure_user_name_attributes(cognito: Any, pool_id: str, username: str, email: str) -> None:
    given, family = LOCAL_USER_NAMES[email]
    cognito.admin_update_user_attributes(
        UserPoolId=pool_id,
        Username=username,
        UserAttributes=[
            {"Name": "given_name", "Value": given},
            {"Name": "family_name", "Value": family},
            {"Name": "name", "Value": f"{given} {family}"},
        ],
    )


def _ensure_admin_identity(cognito: Any, pool_id: str, client_id: str, spec: UserSpec) -> LocalIdentity:
    for _ in range(2):
        username, sub = _ensure_cognito_user(cognito, pool_id, spec, spec.default_password)
        _ensure_user_name_attributes(cognito, pool_id, username, spec.email)
        _ensure_admin_group(cognito, pool_id, username)
        auth = _password_auth(cognito, pool_id, client_id, spec.email, spec.default_password)

        if auth.get("ChallengeName") == "SOFTWARE_TOKEN_MFA":
            cached = load_cached_secret(pool_id)
            tokens = None
            if cached:
                try:
                    tokens = _respond_totp_tokens(
                        cognito, client_id, str(auth.get("Session") or ""), spec.email, cached
                    )
                except ValueError:
                    tokens = None
            if tokens and _has_admin_mfa_claims(tokens):
                return LocalIdentity(
                    spec.email,
                    username,
                    sub,
                    spec.default_password,
                    str(tokens["IdToken"]),
                    str(tokens["AccessToken"]),
                    cached,
                )
            # Stale or unknown cached secret: recreate the local admin user deterministically.
            try:
                cognito.admin_delete_user(UserPoolId=pool_id, Username=username)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") != "UserNotFoundException":
                    raise
            save_cached_secret(pool_id, "")
            continue

        tokens = auth.get("AuthenticationResult")
        access_token = tokens.get("AccessToken") if isinstance(tokens, dict) else None
        if not access_token:
            break
        secret = _enroll_admin_totp(cognito, pool_id, username, str(access_token))
        tokens = _challenge_admin_tokens(cognito, pool_id, client_id, spec.email, spec.default_password, secret)
        return LocalIdentity(
            spec.email, username, sub, spec.default_password, str(tokens["IdToken"]), str(tokens["AccessToken"]), secret
        )

    raise RuntimeError(f"Unable to establish TOTP-backed admin credentials for {spec.email}")


def _ensure_simple_identity(cognito: Any, pool_id: str, client_id: str, spec: UserSpec) -> LocalIdentity:
    username, sub = _ensure_cognito_user(cognito, pool_id, spec, spec.default_password)
    _ensure_user_name_attributes(cognito, pool_id, username, spec.email)
    auth = _password_auth(cognito, pool_id, client_id, spec.email, spec.default_password)
    tokens = auth.get("AuthenticationResult")
    if not isinstance(tokens, dict) or not tokens.get("IdToken"):
        raise RuntimeError(f"Password sign-in failed for local account {spec.email}: {auth.get('ChallengeName')}")
    return LocalIdentity(
        spec.email, username, sub, spec.default_password, str(tokens["IdToken"]), str(tokens.get("AccessToken", ""))
    )


def _delete_local_cognito_users(cognito: Any, pool_id: str) -> None:
    for email in (ALEX_EMAIL, CASEY_EMAIL, ADMIN_EMAIL):
        try:
            cognito.admin_delete_user(UserPoolId=pool_id, Username=email)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in ("UserNotFoundException", "ResourceNotFoundException"):
                raise


def reset_local_data(
    cognito: Any,
    ddb: Any,
    s3: Any,
    stack: dict[str, Any],
) -> None:
    pool_id = str(stack["cognito_user_pool_id"])
    tables = stack.get("table_names") or stack.get("tables") or {}
    _delete_local_cognito_users(cognito, pool_id)
    cleanup_dynamodb_users(
        ddb,
        tables,
        [ALEX_EMAIL, CASEY_EMAIL, ADMIN_EMAIL],
        delete_accounts=True,
        s3_client=s3,
        exports_bucket=str(stack.get("exports_bucket") or ""),
    )
    save_cached_secret(pool_id, "")


def _bootstrap_account_profiles(client: RestClient, tokens: dict[str, str]) -> None:
    profiles = {
        ALEX_EMAIL: {"givenName": "Alex", "familyName": "Rivera"},
        CASEY_EMAIL: {"givenName": "Casey", "familyName": "Morgan"},
        ADMIN_EMAIL: {"givenName": "Jordan", "familyName": "Taylor"},
    }
    for email, names in profiles.items():
        client.request("GET", "/api/v1/account/me", token=tokens[email])
        client.request(
            "PATCH",
            "/api/v1/account/profile",
            token=tokens[email],
            body={
                **names,
                "city": "Denver",
                "state": "CO",
                "unitType": "Pack",
                "unitNumber": 3149,
            },
        )


def _already_populated(client: RestClient, alex_token: str) -> bool:
    units_body = client.request("GET", "/api/v1/units", token=alex_token)
    profiles_body = client.request("GET", "/api/v1/profiles", token=alex_token)
    units = units_body.get("units", []) if isinstance(units_body, dict) else []
    profiles = profiles_body.get("profiles", []) if isinstance(profiles_body, dict) else []
    has_unit = any(isinstance(u, dict) and u.get("displayName") == "Pack 3149" for u in units)
    has_profile = any(isinstance(p, dict) and p.get("sellerName") == "Avery Rivera" for p in profiles)
    return has_unit and has_profile


def _create_profile(client: RestClient, token: str, seller_name: str) -> str:
    body = client.request(
        "POST", "/api/v1/profiles", token=token, body={"sellerName": seller_name}, expected_status=201
    )
    return str(body["profileId"])


def _create_campaign(client: RestClient, token: str, profile_id: str, catalog_id: str) -> str:
    body = client.request(
        "POST",
        "/api/v1/campaigns",
        token=token,
        body={
            "profileId": profile_id,
            "catalogId": catalog_id,
            "campaignName": "Fall Popcorn",
            "campaignYear": 2026,
        },
        expected_status=201,
    )
    return str(body["campaignId"])


def _create_invite_and_redeem(
    client: RestClient,
    owner_token: str,
    profile_id: str,
    permissions: list[str],
    redeemer_token: str,
) -> None:
    invite = client.request(
        "POST",
        f"/api/v1/profiles/{_seg(profile_id)}/invites",
        token=owner_token,
        body={"permissions": permissions},
        expected_status=201,
    )
    client.request(
        "POST",
        "/api/v1/profiles/invites/redeem",
        token=redeemer_token,
        body={"inviteCode": invite["inviteCode"]},
        expected_status=201,
    )


def _create_order(
    client: RestClient,
    token: str,
    campaign_id: str,
    customer_name: str,
    items: list[tuple[str, int]],
    *,
    payment_method: str = "Cash",
    fulfillment_mode: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "customerName": customer_name,
        "orderDate": datetime.now(ZoneInfo(LOCAL_TIMEZONE)).date().isoformat(),
        "paymentMethod": payment_method,
        "lineItems": [{"productId": pid, "quantity": qty} for pid, qty in items],
    }
    if fulfillment_mode is not None:
        payload["fulfillmentMode"] = fulfillment_mode
    return dict(
        client.request(
            "POST",
            f"/api/v1/campaigns/{_seg(campaign_id)}/orders",
            token=token,
            body=payload,
            expected_status=201,
        )
    )


def _local_iso(day: date, hour: int, minute: int = 0) -> str:
    tz = ZoneInfo(LOCAL_TIMEZONE)
    local_dt = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
    return local_dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slot(label: str, start_at: str, end_at: str, capacity: int = 2) -> dict[str, Any]:
    return {"label": label, "startAt": start_at, "endAt": end_at, "capacity": capacity}


def _event_version(response: dict[str, Any], fallback: int) -> int:
    if "eventVersion" in response:
        return int(response["eventVersion"])
    event = response.get("event")
    if isinstance(event, dict) and event.get("version") is not None:
        return int(event["version"])
    return fallback + 1


def _create_show_sell_event(
    client: RestClient,
    token: str,
    uc_id: str,
    *,
    location_name: str,
    start_at: str,
    end_at: str,
    product_ids: list[str],
    slots: list[dict[str, Any]],
    we_owe_enabled: bool,
) -> tuple[str, int, dict[str, str]]:
    body = client.request(
        "POST",
        f"/api/v1/show-and-sells/unit-campaigns/{_seg(uc_id)}",
        token=token,
        body={
            "locationName": location_name,
            "startAt": start_at,
            "endAt": end_at,
            "timezone": LOCAL_TIMEZONE,
            "productIds": product_ids,
            "splitMethod": "EQUAL",
            "weOweEnabled": we_owe_enabled,
            "slots": slots,
            "idempotencyKey": str(uuid.uuid4()),
        },
        expected_status=201,
    )
    event = body["event"]
    event_id = str(event["showAndSellId"])
    slot_ids = {str(s["label"]): str(s["slotId"]) for s in event["slots"]}
    return event_id, int(event.get("version", 1)), slot_ids


def _set_allocations(
    client: RestClient,
    token: str,
    event_id: str,
    version: int,
    quantities: list[tuple[str, int]],
) -> int:
    body = client.request(
        "PUT",
        f"/api/v1/show-and-sells/{_seg(event_id)}/allocations",
        token=token,
        body={
            "expectedVersion": version,
            "allocations": [{"productId": pid, "allocatedQty": qty} for pid, qty in quantities],
        },
    )
    return _event_version(body, version)


def _signup_scout(
    client: RestClient,
    token: str,
    event_id: str,
    slot_id: str,
    profile_id: str,
    current_version: int,
) -> tuple[int, int]:
    body = client.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(event_id)}/slots/{_seg(slot_id)}/signups",
        token=token,
        body={"profileId": profile_id, "idempotencyKey": str(uuid.uuid4())},
        expected_status=201,
    )
    signup_version = int((body.get("signup") or {}).get("version", 1))
    return int(body.get("eventVersion", current_version + 1)), signup_version


def _confirm_work(
    client: RestClient,
    token: str,
    event_id: str,
    slot_id: str,
    profile_id: str,
    minutes: int,
    signup_version: int,
) -> None:
    client.request(
        "PUT",
        f"/api/v1/show-and-sells/{_seg(event_id)}/slots/{_seg(slot_id)}/signups/{_seg(profile_id)}/work",
        token=token,
        body={"actualMinutes": minutes, "expectedVersion": signup_version},
    )


def _record_booth_sale(
    client: RestClient,
    token: str,
    event_id: str,
    version: int,
    *,
    sale_at: str,
    payment_method: str,
    items: list[dict[str, int | str]],
    buyer_name: str | None = None,
) -> int:
    payload: dict[str, Any] = {
        "expectedVersion": version,
        "saleAt": sale_at,
        "paymentMethod": payment_method,
        "items": items,
        "idempotencyKey": str(uuid.uuid4()),
    }
    if buyer_name is not None:
        payload["buyerName"] = buyer_name
    body = client.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(event_id)}/sales",
        token=token,
        body=payload,
        expected_status=201,
    )
    return _event_version(body, version)


def _seed_inventory_and_custody(
    client: RestClient,
    alex_token: str,
    uc_id: str,
    product_ids: dict[str, str],
    avery_pid: str,
    jordan_pid: str,
    avery_cid: str,
) -> None:
    base = f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}"
    caramel = product_ids["Caramel Corn"]
    butter = product_ids["Butter Popcorn"]
    choc = product_ids["Chocolate Drizzle"]
    white = product_ids["White Cheddar"]
    versions: dict[str, int] = {}

    for pid, qty in ((caramel, 20), (butter, 20), (choc, 15), (white, 10)):
        body = client.request(
            "POST",
            f"{base}/receipts",
            token=alex_token,
            body={
                "productId": pid,
                "quantity": qty,
                "expectedVersion": 0,
                "idempotencyKey": str(uuid.uuid4()),
            },
            expected_status=201,
        )
        versions[pid] = int((body.get("balance") or {}).get("version", 1))

    for profile_id, pid, qty in ((avery_pid, butter, 4), (avery_pid, caramel, 2), (jordan_pid, butter, 2)):
        body = client.request(
            "POST",
            f"{base}/custody/issue",
            token=alex_token,
            body={
                "profileId": profile_id,
                "productId": pid,
                "quantity": qty,
                "expectedBalanceVersion": versions[pid],
                "idempotencyKey": str(uuid.uuid4()),
            },
            expected_status=201,
        )
        versions[pid] = int((body.get("balance") or {}).get("version", versions[pid] + 1))

    body = client.request(
        "PATCH",
        f"{base}/council-on-order",
        token=alex_token,
        body={
            "productId": butter,
            "quantityDelta": 10,
            "expectedVersion": versions[butter],
            "idempotencyKey": str(uuid.uuid4()),
        },
    )
    versions[butter] = int((body.get("balance") or {}).get("version", versions[butter] + 1))

    _create_order(
        client,
        alex_token,
        avery_cid,
        "Taylor Reed",
        [(butter, 2)],
        fulfillment_mode="CONSUME_SCOUT_CUSTODY",
    )


def _seed_show_and_sells(
    client: RestClient,
    alex_token: str,
    uc_id: str,
    product_ids: dict[str, str],
    profiles: dict[str, str],
) -> None:
    tz = ZoneInfo(LOCAL_TIMEZONE)
    today = datetime.now(tz).date()
    tomorrow = today + timedelta(days=1)
    yesterday = today - timedelta(days=1)
    caramel = product_ids["Caramel Corn"]
    butter = product_ids["Butter Popcorn"]
    choc = product_ids["Chocolate Drizzle"]
    now_utc = datetime.now(UTC).replace(second=0, microsecond=0)
    avery_pid = profiles["avery"]
    jordan_pid = profiles["jordan"]
    blake_pid = profiles["blake"]

    # Event 1: Yesterday 09:00-12:00 Denver -> FINALIZED (ENDED + finalize).
    fin_start, fin_end = _local_iso(yesterday, 9), _local_iso(yesterday, 12)
    fin_eid, version, fin_slots = _create_show_sell_event(
        client,
        alex_token,
        uc_id,
        location_name="Ace Hardware - Broadway",
        start_at=fin_start,
        end_at=fin_end,
        product_ids=[caramel, butter],
        slots=[_slot("Booth Shift", fin_start, fin_end)],
        we_owe_enabled=False,
    )
    version = _set_allocations(client, alex_token, fin_eid, version, [(caramel, 4), (butter, 4)])
    slot_id = fin_slots["Booth Shift"]

    version, avery_signup_ver = _signup_scout(client, alex_token, fin_eid, slot_id, avery_pid, version)
    version, blake_signup_ver = _signup_scout(client, alex_token, fin_eid, slot_id, blake_pid, version)

    _confirm_work(client, alex_token, fin_eid, slot_id, avery_pid, 120, avery_signup_ver)
    _confirm_work(client, alex_token, fin_eid, slot_id, blake_pid, 120, blake_signup_ver)

    version = _record_booth_sale(
        client,
        alex_token,
        fin_eid,
        version,
        sale_at=_local_iso(yesterday, 10),
        payment_method="Cash",
        items=[{"productId": caramel, "immediateQty": 2, "weOweQty": 0}],
    )
    version = _record_booth_sale(
        client,
        alex_token,
        fin_eid,
        version,
        sale_at=_local_iso(yesterday, 10, 30),
        payment_method="Venmo",
        items=[{"productId": butter, "immediateQty": 2, "weOweQty": 0}],
    )
    client.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(fin_eid)}/finalize",
        token=alex_token,
        body={
            "expectedVersion": version,
            "returnsByProductId": [
                {"productId": caramel, "actualReturnQty": 2},
                {"productId": butter, "actualReturnQty": 2},
            ],
            "actualCashCents": 6000,
            "idempotencyKey": str(uuid.uuid4()),
        },
    )

    # Event 2: Today (now-1h .. now+3h UTC) -> ACTIVE right now.
    # Non-overlap with Denver-local neighbors: earliest start is 23:00 yesterday Denver
    # (11h after Event 1's 12:00 end); latest end is 02:00 tomorrow Denver
    # (7h before Event 3's 09:00 start).
    start_at = (now_utc - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:00Z")
    midpoint = (now_utc + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:00Z")
    end_at = (now_utc + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:00Z")
    act_eid, version, act_slots = _create_show_sell_event(
        client,
        alex_token,
        uc_id,
        location_name="King Soopers - Cherry Creek",
        start_at=start_at,
        end_at=end_at,
        product_ids=[caramel, butter, choc],
        slots=[
            _slot("First Half", start_at, midpoint),
            _slot("Second Half", midpoint, end_at),
        ],
        we_owe_enabled=True,
    )
    version = _set_allocations(client, alex_token, act_eid, version, [(caramel, 6), (butter, 6), (choc, 4)])

    for slot_label, profile_id in (
        ("First Half", avery_pid),
        ("First Half", blake_pid),
        ("Second Half", jordan_pid),
    ):
        version, _ = _signup_scout(client, alex_token, act_eid, act_slots[slot_label], profile_id, version)

    version = _record_booth_sale(
        client,
        alex_token,
        act_eid,
        version,
        sale_at=(now_utc - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:00Z"),
        payment_method="Cash",
        items=[{"productId": caramel, "immediateQty": 1, "weOweQty": 0}],
    )
    _record_booth_sale(
        client,
        alex_token,
        act_eid,
        version,
        sale_at=(now_utc - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:00Z"),
        payment_method="Venmo",
        buyer_name="Quinn Harper",
        items=[{"productId": butter, "immediateQty": 1, "weOweQty": 1}],
    )

    # Event 3: Tomorrow 09:00-13:00 Denver -> SCHEDULED with open spots.
    up_start, up_end = _local_iso(tomorrow, 9), _local_iso(tomorrow, 13)
    up_eid, version, up_slots = _create_show_sell_event(
        client,
        alex_token,
        uc_id,
        location_name="Safeway - Highlands",
        start_at=up_start,
        end_at=up_end,
        product_ids=[caramel, butter],
        slots=[
            _slot("Morning", _local_iso(tomorrow, 9), _local_iso(tomorrow, 10, 30)),
            _slot("Midday", _local_iso(tomorrow, 10, 30), _local_iso(tomorrow, 12)),
            _slot("Closing", _local_iso(tomorrow, 12), _local_iso(tomorrow, 13)),
        ],
        we_owe_enabled=False,
    )
    version = _set_allocations(client, alex_token, up_eid, version, [(caramel, 4), (butter, 4)])
    _signup_scout(client, alex_token, up_eid, up_slots["Morning"], avery_pid, version)


def seed_full_demo_data(client: RestClient, tokens: dict[str, str]) -> None:
    alex_token = tokens[ALEX_EMAIL]
    casey_token = tokens[CASEY_EMAIL]
    admin_token = tokens[ADMIN_EMAIL]

    catalog = client.request(
        "POST",
        "/api/v1/admin/catalogs",
        token=admin_token,
        body={
            "catalogName": "2026 Council Popcorn Catalog",
            "isPublic": True,
            "products": [
                {"productName": name, "priceCents": price, "sortOrder": index}
                for index, (name, price) in enumerate(_CATALOG_PRODUCTS)
            ],
        },
        expected_status=201,
    )
    catalog_id = str(catalog["catalogId"])
    product_ids = {str(p["productName"]): str(p["productId"]) for p in catalog["products"]}
    if any(name not in product_ids for name, _ in _CATALOG_PRODUCTS):
        raise RuntimeError("Council Catalog response is missing expected products")

    client.request("POST", "/api/v1/payments/methods", token=alex_token, body={"name": "Venmo"}, expected_status=201)
    avery_pid = _create_profile(client, alex_token, "Avery Rivera")
    jordan_pid = _create_profile(client, alex_token, "Jordan Rivera")
    avery_cid = _create_campaign(client, alex_token, avery_pid, catalog_id)
    jordan_cid = _create_campaign(client, alex_token, jordan_pid, catalog_id)

    _create_invite_and_redeem(client, alex_token, avery_pid, ["READ", "WRITE"], casey_token)

    blake_pid = _create_profile(client, casey_token, "Blake Morgan")
    blake_cid = _create_campaign(client, casey_token, blake_pid, catalog_id)
    _create_invite_and_redeem(client, casey_token, blake_pid, ["READ"], alex_token)

    unit = client.request(
        "POST",
        "/api/v1/units",
        token=alex_token,
        body={
            "unitType": "Pack",
            "unitNumber": 3149,
            "city": "Denver",
            "state": "CO",
            "timezone": LOCAL_TIMEZONE,
            "splitDefault": "EQUAL",
            "idempotencyKey": str(uuid.uuid4()),
        },
        expected_status=201,
    )
    unit_id = str(unit["unitId"])
    client.request(
        "POST",
        f"/api/v1/units/{_seg(unit_id)}/payment-methods",
        token=alex_token,
        body={"displayName": "Venmo"},
        expected_status=201,
    )
    uc = client.request(
        "POST",
        f"/api/v1/units/{_seg(unit_id)}/campaigns",
        token=alex_token,
        body={
            "campaignName": "Fall 2026 Pack 3149",
            "campaignYear": 2026,
            "catalogId": catalog_id,
            "timezone": LOCAL_TIMEZONE,
        },
        expected_status=201,
    )
    uc_id = str(uc["unitCampaignId"])
    join_code = str(uc["joinCode"])

    for token, profile_id, campaign_id in (
        (alex_token, avery_pid, avery_cid),
        (alex_token, jordan_pid, jordan_cid),
        # /units/join requires WRITE on the Scout profile; Alex holds READ on Blake,
        # so Blake's owner joins Blake's campaign with the same returned joinCode.
        (casey_token, blake_pid, blake_cid),
    ):
        client.request(
            "POST",
            "/api/v1/units/join",
            token=token,
            body={"joinCode": join_code, "profileId": profile_id, "campaignId": campaign_id},
            expected_status=201,
        )

    # Create Scout orders after joining so every demo order carries unitCampaignId
    # and reconciles across Seller Report, Inventory & Council Needs, and Fulfillment.
    caramel = product_ids["Caramel Corn"]
    butter = product_ids["Butter Popcorn"]
    choc = product_ids["Chocolate Drizzle"]
    white = product_ids["White Cheddar"]
    _create_order(client, alex_token, avery_cid, "Morgan Lee", [(caramel, 2), (butter, 1)], payment_method="Cash")
    _create_order(client, alex_token, avery_cid, "Sam Patel", [(choc, 2)], payment_method="Venmo")
    _create_order(client, alex_token, avery_cid, "Riley Chen", [(white, 3)], payment_method="Cash")
    _create_order(client, alex_token, jordan_cid, "Dana Brooks", [(caramel, 1), (butter, 2)], payment_method="Cash")

    _seed_inventory_and_custody(client, alex_token, uc_id, product_ids, avery_pid, jordan_pid, avery_cid)
    _seed_show_and_sells(
        client,
        alex_token,
        uc_id,
        product_ids,
        {"avery": avery_pid, "jordan": jordan_pid, "blake": blake_pid},
    )


def seed_demo_data(stack: dict[str, Any], port: int, *, reset: bool = False) -> dict[str, str]:
    opts = _boto3_kwargs(FLOCI_ENDPOINT)
    cognito = boto3.client("cognito-idp", **opts)
    ddb = boto3.resource("dynamodb", **opts)
    s3 = boto3.client("s3", **opts)
    pool_id = str(stack["cognito_user_pool_id"])
    client_id = str(stack["cognito_client_id"])

    if reset:
        reset_local_data(cognito, ddb, s3, stack)

    identities = {
        ALEX_EMAIL: _ensure_simple_identity(cognito, pool_id, client_id, LOCAL_USER_SPECS[0]),
        CASEY_EMAIL: _ensure_simple_identity(cognito, pool_id, client_id, LOCAL_USER_SPECS[1]),
        ADMIN_EMAIL: _ensure_admin_identity(cognito, pool_id, client_id, LOCAL_USER_SPECS[2]),
    }
    tokens = {email: identity.id_token for email, identity in identities.items()}
    client = RestClient(str(stack["rest_api_id"]), port)
    _bootstrap_account_profiles(client, tokens)

    admin_secret = identities[ADMIN_EMAIL].totp_secret
    if not reset and _already_populated(client, tokens[ALEX_EMAIL]):
        print("Local demo data already populated (run RESET=1 make local to recreate).")
        return {"admin_totp_secret": admin_secret}

    seed_full_demo_data(client, tokens)
    print("Seeded local demo data (profiles, campaigns, orders, inventory, 3 Show & Sell events, and unit sharing).")
    return {"admin_totp_secret": admin_secret}


def print_banner(port: int, admin_totp_secret: str) -> None:
    code = _totp_code(admin_totp_secret) if admin_totp_secret else "n/a"
    print("\n" + "=" * 72)
    print("KernelWorx Local Floci Environment Ready")
    print("=" * 72)
    print(f"App URL:          http://localhost:{port}")
    print(f"Floci endpoint:   {FLOCI_ENDPOINT}")
    print(f"Alex (Parent):    {ALEX_EMAIL} / {LOCAL_PASSWORD} (no MFA)")
    print(f"Casey (Co-Parent): {CASEY_EMAIL} / {LOCAL_PASSWORD} (no MFA)")
    print(f"Admin (MFA):      {ADMIN_EMAIL} / {LOCAL_PASSWORD}")
    print(f"  Admin TOTP Base32 secret: {admin_totp_secret}")
    print(f"  Admin TOTP live 6-digit code: {code}")
    print("Tip: run `RESET=1 make local` to wipe and re-seed local demo data.")
    print("=" * 72 + "\n")


def ensure_port_available(port: int) -> None:
    try:
        with socket.create_connection(("localhost", port), timeout=1.0):
            pass
    except OSError:
        return
    raise RuntimeError(f"localhost:{port} is already accepting connections. Use `PORT=<other> make local` instead.")


def serve_frontend(port: int, rest_api_id: str) -> int:
    ensure_port_available(port)
    env = os.environ.copy()
    env.update(
        {
            "FLOCI_REST_API_ID": rest_api_id,
            "FLOCI_STATIC_DIR": str(REPO_ROOT / "frontend" / "dist"),
            "FLOCI_PORT": str(port),
            "FLOCI_ENDPOINT_URL": FLOCI_ENDPOINT,
        }
    )
    proc = subprocess.Popen(
        ["node", str(REPO_ROOT / "scripts" / "floci_local_server.mjs")],
        cwd=REPO_ROOT,
        env=env,
    )

    def _forward_signal(_signum: int, _frame: FrameType | None) -> None:
        if proc.poll() is None:
            proc.terminate()

    previous = {sig: signal.signal(sig, _forward_signal) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        proc.wait()
    except KeyboardInterrupt:
        _forward_signal(signal.SIGINT, None)
    finally:
        if proc.poll() is None:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return 0


def _diagnose_502(path: str) -> str:
    matches = [prefix for prefix in _ROUTE_LAMBDA_KEYS if path == prefix or path.startswith(f"{prefix}/")]
    lambda_key = _ROUTE_LAMBDA_KEYS[max(matches, key=len)] if matches else None

    if lambda_key is not None:
        try:
            logs = boto3.client("logs", **_boto3_kwargs(FLOCI_ENDPOINT))
            log_group = f"/aws/lambda/kernelworx-{lambda_key}-ue1-floci"
            streams_resp = logs.describe_log_streams(
                logGroupName=log_group, orderBy="LastEventTime", descending=True, limit=1
            )
            streams = streams_resp.get("logStreams") or []
            stream_name = streams[0].get("logStreamName") if streams and isinstance(streams[0], dict) else None
            if stream_name:
                events_resp = logs.get_log_events(
                    logGroupName=log_group, logStreamName=stream_name, startFromHead=False, limit=25
                )
                messages = [
                    str(event["message"]).strip()
                    for event in (events_resp.get("events") or [])
                    if isinstance(event, dict) and str(event.get("message") or "").strip()
                ]
                if messages:
                    return "\n".join(messages[-25:])
        except Exception:
            pass

    runtime = _find_container_runtime()
    if runtime:
        try:
            proc = subprocess.run(
                [runtime, "logs", "--tail", "25", CONTAINER_NAME],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
            lines = [line for line in combined.splitlines() if line.strip()]
            if lines:
                return "\n".join(lines[-25:])
        except Exception:
            pass
    return ""


def _parse_port(raw: str) -> int:
    try:
        port = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid port: {raw}") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("Port must be between 1 and 65535")
    return port


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Start Floci, apply OpenTofu, seed demo data, and serve KernelWorx locally."
    )
    parser.add_argument("--port", type=_parse_port, default=DEFAULT_PORT, help="Local HTTP port (default: 4173)")
    parser.add_argument("--reset", action="store_true", help="Wipe and re-create local demo users and data")
    parser.add_argument("--skip-apply", action="store_true", help="Skip tofu init/apply; still read tofu outputs")
    parser.add_argument("--no-serve", action="store_true", help="Seed and build without starting the local web server")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        ensure_floci_running()
        ensure_lambda_layer(skip_apply=args.skip_apply)
        stack = load_tofu_stack(skip_apply=args.skip_apply)
        build_frontend(args.port, stack)
        summary = seed_demo_data(stack, args.port, reset=args.reset)
        print_banner(args.port, summary.get("admin_totp_secret", ""))
        if args.no_serve:
            return 0
        return serve_frontend(args.port, str(stack["rest_api_id"]))
    except LocalApiError as exc:
        print(f"Local bring-up failed: {exc}", file=sys.stderr)
        if exc.status == 502:
            try:
                diagnostics = _diagnose_502(exc.path)
            except Exception:
                diagnostics = ""
            if diagnostics:
                print(diagnostics, file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Local bring-up failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
