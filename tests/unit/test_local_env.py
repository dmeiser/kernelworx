# cspell:ignore signum Soopers Safeway
"""Pure unit tests for scripts/local_env.py (no network or live Floci calls)."""

from __future__ import annotations

import io
import json
import shutil
import signal
import stat
import subprocess
import urllib.error
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import unquote

import pytest
from botocore.exceptions import ClientError

from scripts import local_env as le


def _jwt(claims: dict[str, Any]) -> str:
    import base64

    header = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).decode().rstrip("=")
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"{header}.{payload}.sig"


def _cp(cmd: list[str], rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(cmd, rc, stdout=stdout, stderr=stderr)


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "TestOperation")


def _http_error(code: int, payload: Any) -> urllib.error.HTTPError:
    raw = json.dumps(payload).encode("utf-8") if not isinstance(payload, bytes) else payload
    return urllib.error.HTTPError("http://localhost:4566/test", code, "error", {}, io.BytesIO(raw))


class _FakeHttpResponse:
    def __init__(self, status: int = 200, body: Any = None) -> None:
        self.status = status
        self._raw = json.dumps(body if body is not None else {}).encode("utf-8")

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def read(self) -> bytes:
        return self._raw


@pytest.fixture
def stack() -> dict[str, Any]:
    return {
        "rest_api_id": "api123",
        "cognito_user_pool_id": "us-east-1_pool123",
        "cognito_client_id": "client123",
        "exports_bucket": "kernelworx-exports-ue1-floci",
        "table_names": {"accounts": "accounts-table"},
        "pool_id": "us-east-1_pool123",
        "client_id": "client123",
        "tables": {"accounts": "accounts-table"},
    }


# ---------------------------------------------------------------------------
# Makefile and CLI
# ---------------------------------------------------------------------------


def test_makefile_local_phony_help_and_dry_run() -> None:
    help_proc = subprocess.run(["make", "help"], cwd=le.REPO_ROOT, capture_output=True, text=True, check=True)
    assert "Local Development:" in help_proc.stdout
    assert "make local" in help_proc.stdout

    dry = subprocess.run(
        ["make", "-n", "local"],
        cwd=le.REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "uv run python scripts/local_env.py --port 4173" in dry.stdout

    flags = subprocess.run(
        ["make", "-n", "local", "PORT=5150", "RESET=1", "SKIP_APPLY=1", "NO_SERVE=1"],
        cwd=le.REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--port 5150" in flags.stdout
    assert "--reset" in flags.stdout
    assert "--skip-apply" in flags.stdout
    assert "--no-serve" in flags.stdout


def test_local_password_satisfies_cognito_policy() -> None:
    password = le.LOCAL_PASSWORD
    assert password == "LocalDev!Popcorn2026"
    assert len(password) >= 15
    assert any(c.islower() for c in password)
    assert any(c.isupper() for c in password)
    assert any(c.isdigit() for c in password)
    assert any(not c.isalnum() for c in password)
    for spec in le.LOCAL_USER_SPECS:
        assert spec.default_password == password


def test_cli_parser_defaults_and_flags() -> None:
    defaults = le.build_parser().parse_args([])
    assert (defaults.port, defaults.reset, defaults.skip_apply, defaults.no_serve) == (4173, False, False, False)

    parsed = le.build_parser().parse_args(["--port", "8080", "--reset", "--skip-apply", "--no-serve"])
    assert (parsed.port, parsed.reset, parsed.skip_apply, parsed.no_serve) == (8080, True, True, True)


@pytest.mark.parametrize("value", ["0", "65536", "-5", "not-a-port"])
def test_cli_parser_rejects_invalid_ports(value: str) -> None:
    with pytest.raises(SystemExit):
        le.build_parser().parse_args(["--port", value])


def test_main_runs_pipeline_and_serves(monkeypatch: pytest.MonkeyPatch, stack: dict[str, Any]) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(le, "ensure_floci_running", lambda: calls.append("floci"))
    monkeypatch.setattr(le, "ensure_lambda_layer", lambda skip_apply=False: calls.append(("layer", skip_apply)))
    monkeypatch.setattr(le, "load_tofu_stack", lambda skip_apply=False: calls.append(("tofu", skip_apply)) or stack)
    monkeypatch.setattr(le, "build_frontend", lambda port, s: calls.append(("build", port)))
    monkeypatch.setattr(
        le,
        "seed_demo_data",
        lambda s, port, reset=False: calls.append(("seed", port, reset)) or {"admin_totp_secret": "ABC"},
    )
    monkeypatch.setattr(le, "print_banner", lambda port, secret: calls.append(("banner", port, secret)))
    monkeypatch.setattr(le, "serve_frontend", lambda port, api_id: calls.append(("serve", port, api_id)) or 0)

    assert le.main(["--port", "4180", "--reset", "--skip-apply"]) == 0
    assert calls == [
        "floci",
        ("layer", True),
        ("tofu", True),
        ("build", 4180),
        ("seed", 4180, True),
        ("banner", 4180, "ABC"),
        ("serve", 4180, "api123"),
    ]


def test_main_no_serve_and_failure_paths(
    monkeypatch: pytest.MonkeyPatch, stack: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(le, "ensure_floci_running", lambda: None)
    monkeypatch.setattr(le, "ensure_lambda_layer", lambda skip_apply=False: None)
    monkeypatch.setattr(le, "load_tofu_stack", lambda skip_apply=False: stack)
    monkeypatch.setattr(le, "build_frontend", lambda port, s: None)
    monkeypatch.setattr(le, "seed_demo_data", lambda s, port, reset=False: {"admin_totp_secret": "SECRET"})
    monkeypatch.setattr(le, "print_banner", lambda port, secret: None)
    serve = MagicMock(return_value=0)
    monkeypatch.setattr(le, "serve_frontend", serve)

    assert le.main(["--no-serve"]) == 0
    serve.assert_not_called()

    monkeypatch.setattr(le, "ensure_floci_running", MagicMock(side_effect=RuntimeError("no container runtime")))
    assert le.main([]) == 1
    assert "no container runtime" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Step 1: Floci container lifecycle
# ---------------------------------------------------------------------------


def test_health_probe_uses_timeout_2_and_accepts_only_200(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, float]] = []

    def ok_open(url: str, timeout: float = 0) -> _FakeHttpResponse:
        seen.append((url, timeout))
        return _FakeHttpResponse(200)

    monkeypatch.setattr(urllib.request, "urlopen", ok_open)
    assert le.floci_is_healthy() is True
    assert seen == [("http://localhost:4566/_floci/health", 2.0)]

    def err_open(url: str, timeout: float = 0) -> Any:
        raise _http_error(503, {"status": "down"})

    monkeypatch.setattr(urllib.request, "urlopen", err_open)
    assert le.floci_is_healthy() is False

    def refused(url: str, timeout: float = 0) -> Any:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", refused)
    assert le.floci_is_healthy() is False


def test_ensure_floci_reuses_healthy_without_runtime_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(le, "floci_is_healthy", lambda: True)
    monkeypatch.setattr(le, "_find_container_runtime", lambda: None)
    run = MagicMock()
    monkeypatch.setattr(subprocess, "run", run)
    le.ensure_floci_running()
    run.assert_not_called()


def test_ensure_floci_reused_healthy_invokes_config_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(le, "floci_is_healthy", lambda: True)
    warn = MagicMock()
    monkeypatch.setattr(le, "_warn_if_reused_floci_misconfigured", warn)
    le.ensure_floci_running()
    warn.assert_called_once_with()


def test_ensure_floci_starts_existing_container(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(le, "floci_is_healthy", MagicMock(side_effect=[False, True]))
    monkeypatch.setenv("CONTAINER_RUNTIME", "/usr/bin/docker")
    calls: list[list[str]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return _cp(cmd, 0 if cmd[1] == "container" else 0)

    monkeypatch.setattr(subprocess, "run", run)
    le.ensure_floci_running()
    assert calls[0] == ["/usr/bin/docker", "container", "inspect", "floci"]
    assert calls[1] == ["/usr/bin/docker", "start", "floci"]
    assert len(calls) == 2


def test_ensure_floci_runs_new_podman_with_security_opt_and_podman_socket(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(le, "floci_is_healthy", MagicMock(side_effect=[False, True]))
    monkeypatch.setenv("CONTAINER_RUNTIME", "/usr/bin/podman")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    podman_sock = tmp_path / "podman" / "podman.sock"
    podman_sock.parent.mkdir(parents=True)
    podman_sock.touch()

    calls: list[list[str]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return _cp(cmd, 1 if cmd[1] == "container" else 0)

    monkeypatch.setattr(subprocess, "run", run)
    le.ensure_floci_running()

    cmd = calls[1]
    assert cmd[:6] == ["/usr/bin/podman", "run", "-d", "--name", "floci", "--network"]
    assert "host" in cmd
    assert "--security-opt" in cmd and "label=disable" in cmd
    assert f"{podman_sock}:/var/run/docker.sock" in cmd
    joined = " ".join(cmd)
    for env_flag in (
        "FLOCI_DOCKER_HOST_OVERRIDE=127.0.0.1",
        "FLOCI_SERVICES_LAMBDA_DOCKER_NETWORK=host",
        "FLOCI_SERVICES_LAMBDA_HONOUR_ARCHITECTURES=false",
        "FLOCI_SECURITY_ALLOW_PRIVATE_JWT_TARGETS=true",
    ):
        assert env_flag in joined
    assert cmd[-1] == "docker.io/floci/floci:latest"


def test_ensure_floci_runs_new_docker_without_security_opt_and_default_socket(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(le, "floci_is_healthy", MagicMock(side_effect=[False, True]))
    monkeypatch.delenv("CONTAINER_RUNTIME", raising=False)
    monkeypatch.setattr(le.shutil, "which", lambda name: "/usr/bin/docker" if name == "docker" else None)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    calls: list[list[str]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return _cp(cmd, 1 if cmd[1] == "container" else 0)

    monkeypatch.setattr(subprocess, "run", run)
    le.ensure_floci_running()

    cmd = calls[1]
    assert cmd[0] == "/usr/bin/docker"
    assert "--security-opt" not in cmd
    assert "label=disable" not in cmd
    assert "/var/run/docker.sock:/var/run/docker.sock" in cmd


def test_ensure_floci_missing_runtime_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(le, "floci_is_healthy", lambda: False)
    monkeypatch.delenv("CONTAINER_RUNTIME", raising=False)
    monkeypatch.setattr(le.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="CONTAINER_RUNTIME"):
        le.ensure_floci_running()


def test_ensure_floci_health_timeout_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter([100.0, 100.0, 101.0, 105.0])
    monkeypatch.setattr(le.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(le.time, "sleep", MagicMock())
    monkeypatch.setattr(le, "floci_is_healthy", lambda: False)
    monkeypatch.setattr(le, "HEALTH_TIMEOUT_SECONDS", 2.0)
    monkeypatch.setenv("CONTAINER_RUNTIME", "/usr/bin/docker")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: _cp(cmd, 0))

    with pytest.raises(RuntimeError, match="did not become healthy"):
        le.ensure_floci_running()


# ---------------------------------------------------------------------------
# Step 2: OpenTofu
# ---------------------------------------------------------------------------


def _make_floci_env_dir(tmp_path: Path) -> Path:
    env_dir = tmp_path / "tofu" / "application" / "environments" / "floci"
    env_dir.mkdir(parents=True)
    return env_dir


def test_tofu_init_apply_and_outputs_with_aws_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env_dir = _make_floci_env_dir(tmp_path)
    monkeypatch.setattr(le, "REPO_ROOT", tmp_path)
    raw_outputs = {
        "rest_api_id": {"value": "api-xyz"},
        "cognito_user_pool_id": {"value": "pool-1"},
        "cognito_client_id": {"value": "client-1"},
        "exports_bucket": {"value": "exports-local"},
        "table_names": {"value": {"accounts": "custom-accounts"}},
    }
    seen_cmds: list[list[str]] = []
    seen_envs: list[dict[str, str]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen_cmds.append(cmd)
        seen_envs.append(kwargs["env"])
        assert kwargs["check"] is False
        stdout = json.dumps(raw_outputs) if cmd[-1] == "-json" else ""
        return _cp(cmd, 0, stdout=stdout)

    monkeypatch.setattr(subprocess, "run", run)
    result = le.load_tofu_stack(skip_apply=False)

    assert [cmd[2] for cmd in seen_cmds] == ["init", "apply", "output"]
    assert seen_cmds[0] == ["tofu", f"-chdir={env_dir}", "init", "-input=false"]
    assert seen_cmds[1] == ["tofu", f"-chdir={env_dir}", "apply", "-auto-approve", "-input=false"]
    for env in seen_envs:
        assert env["AWS_ACCESS_KEY_ID"] == "test"
        assert env["AWS_SECRET_ACCESS_KEY"] == "test"
        assert env["AWS_DEFAULT_REGION"] == "us-east-1"
        assert env["AWS_EC2_METADATA_DISABLED"] == "true"
    assert result["rest_api_id"] == "api-xyz"
    assert result["cognito_user_pool_id"] == "pool-1"
    assert result["exports_bucket"] == "exports-local"
    assert result["table_names"]["accounts"] == "custom-accounts"
    assert "units" in result["table_names"]


def test_tofu_skips_init_when_initialized_and_skips_apply_when_requested(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env_dir = _make_floci_env_dir(tmp_path)
    (env_dir / ".terraform").mkdir()
    monkeypatch.setattr(le, "REPO_ROOT", tmp_path)
    cmds: list[str] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmds.append(cmd[2])
        return _cp(
            cmd,
            0,
            stdout=json.dumps(
                {
                    "rest_api_id": {"value": "a"},
                    "cognito_user_pool_id": {"value": "p"},
                    "cognito_client_id": {"value": "c"},
                }
            ),
        )

    monkeypatch.setattr(subprocess, "run", run)
    le.load_tofu_stack(skip_apply=False)
    assert cmds == ["apply", "output"]

    cmds.clear()
    le.load_tofu_stack(skip_apply=True)
    assert cmds == ["output"]


def test_tofu_missing_required_output_and_bad_json_fail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _make_floci_env_dir(tmp_path)
    monkeypatch.setattr(le, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: _cp(cmd, 0, stdout=json.dumps({"rest_api_id": {"value": "a"}})),
    )
    with pytest.raises(RuntimeError, match="cognito_user_pool_id"):
        le.load_tofu_stack(skip_apply=True)

    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: _cp(cmd, 0, stdout="not json"))
    with pytest.raises(RuntimeError, match="valid JSON"):
        le.load_tofu_stack(skip_apply=True)

    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: _cp(cmd, 1, stderr="tofu failed"))
    with pytest.raises(RuntimeError, match="tofu failed"):
        le.load_tofu_stack(skip_apply=True)


# ---------------------------------------------------------------------------
# Step 3: Frontend build
# ---------------------------------------------------------------------------


def test_build_frontend_runs_npm_ci_when_missing_and_sets_vite_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "frontend").mkdir()
    monkeypatch.setattr(le, "REPO_ROOT", tmp_path)
    monkeypatch.setenv("INHERITED_VAR", "preserved")
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((cmd, kwargs))
        return _cp(cmd, 0)

    monkeypatch.setattr(subprocess, "run", run)
    le.build_frontend(5123, {"cognito_user_pool_id": "pool-x", "cognito_client_id": "client-y"})

    assert [c[0] for c in calls] == [
        ["npm", "--prefix", "frontend", "ci"],
        ["npm", "--prefix", "frontend", "run", "build"],
    ]
    build_env = calls[1][1]["env"]
    assert build_env["INHERITED_VAR"] == "preserved"
    assert build_env["VITE_COGNITO_USER_POOL_ID"] == "pool-x"
    assert build_env["VITE_COGNITO_USER_POOL_CLIENT_ID"] == "client-y"
    assert build_env["VITE_COGNITO_ENDPOINT"] == "/__floci/cognito"
    assert build_env["VITE_API_ENDPOINT"] == "http://localhost:5123/api"
    assert build_env["VITE_OAUTH_REDIRECT_SIGNIN"] == "http://localhost:5123/"
    assert build_env["VITE_OAUTH_REDIRECT_SIGNOUT"] == "http://localhost:5123/"
    assert "127.0.0.1" not in build_env["VITE_API_ENDPOINT"]


def _populate_current_frontend_deps(tmp_path: Path) -> Path:
    frontend_dir = tmp_path / "frontend"
    node_modules = frontend_dir / "node_modules"
    (node_modules / "htmx.org").mkdir(parents=True)
    (node_modules / "jsqr").mkdir()

    package_json = {
        "dependencies": {"htmx.org": "^2.0.4"},
        "devDependencies": {"jsqr": "^1.4.0"},
    }
    installed_entries = {
        "node_modules/htmx.org": {"version": "2.0.4"},
        "node_modules/jsqr": {"version": "1.4.0"},
    }
    package_lock = {
        "lockfileVersion": 3,
        "packages": {
            "": {},
            **installed_entries,
            "node_modules/platform-optional-addon": {"version": "1.0.0", "optional": True},
        },
    }
    hidden_lock = {"lockfileVersion": 3, "packages": {"": {}, **installed_entries}}

    (frontend_dir / "package.json").write_text(json.dumps(package_json), encoding="utf-8")
    (frontend_dir / "package-lock.json").write_text(json.dumps(package_lock), encoding="utf-8")
    (node_modules / ".package-lock.json").write_text(json.dumps(hidden_lock), encoding="utf-8")
    return node_modules


def _run_build_frontend(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[list[str]]:
    monkeypatch.setattr(le, "REPO_ROOT", tmp_path)
    calls: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: calls.append(cmd) or _cp(cmd, 0))
    le.build_frontend(4173, {"cognito_user_pool_id": "p", "cognito_client_id": "c"})
    return calls


def test_build_frontend_skips_npm_ci_when_node_modules_exist(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _populate_current_frontend_deps(tmp_path)
    calls = _run_build_frontend(monkeypatch, tmp_path)
    assert calls == [["npm", "--prefix", "frontend", "run", "build"]]


def test_build_frontend_runs_npm_ci_when_hidden_lockfile_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    node_modules = _populate_current_frontend_deps(tmp_path)
    (node_modules / ".package-lock.json").unlink()
    assert _run_build_frontend(monkeypatch, tmp_path) == [
        ["npm", "--prefix", "frontend", "ci"],
        ["npm", "--prefix", "frontend", "run", "build"],
    ]


def test_build_frontend_runs_npm_ci_when_direct_dependency_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    node_modules = _populate_current_frontend_deps(tmp_path)
    (node_modules / "htmx.org").rmdir()
    assert _run_build_frontend(monkeypatch, tmp_path) == [
        ["npm", "--prefix", "frontend", "ci"],
        ["npm", "--prefix", "frontend", "run", "build"],
    ]


def test_build_frontend_runs_npm_ci_when_installed_version_differs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    node_modules = _populate_current_frontend_deps(tmp_path)
    hidden_lock_path = node_modules / ".package-lock.json"
    hidden_lock = json.loads(hidden_lock_path.read_text(encoding="utf-8"))
    hidden_lock["packages"]["node_modules/htmx.org"]["version"] = "1.9.0"
    hidden_lock_path.write_text(json.dumps(hidden_lock), encoding="utf-8")
    assert _run_build_frontend(monkeypatch, tmp_path) == [
        ["npm", "--prefix", "frontend", "ci"],
        ["npm", "--prefix", "frontend", "run", "build"],
    ]


def test_build_frontend_runs_npm_ci_when_hidden_lockfile_corrupt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    node_modules = _populate_current_frontend_deps(tmp_path)
    (node_modules / ".package-lock.json").write_text("{not-json", encoding="utf-8")
    assert _run_build_frontend(monkeypatch, tmp_path) == [
        ["npm", "--prefix", "frontend", "ci"],
        ["npm", "--prefix", "frontend", "run", "build"],
    ]


# ---------------------------------------------------------------------------
# TOTP cache and Cognito identity handling
# ---------------------------------------------------------------------------


def test_totp_cache_persists_per_pool_with_0600_permissions(tmp_path: Path) -> None:
    cache = tmp_path / "totp.json"
    le.save_cached_secret("pool-a", "SecretCodeAlpha", cache)
    assert stat.S_IMODE(cache.stat().st_mode) == 0o600
    assert le.load_cached_secret("pool-a", cache) == "SecretCodeAlpha"

    le.save_cached_secret("pool-b", "SecretCodeBeta", cache)
    assert le.load_cached_secret("pool-a", cache) == "SecretCodeAlpha"
    assert le.load_cached_secret("pool-b", cache) == "SecretCodeBeta"

    le.save_cached_secret("pool-a", "", cache)
    assert le.load_cached_secret("pool-a", cache) == ""
    assert le.load_cached_secret("pool-b", cache) == "SecretCodeBeta"
    assert stat.S_IMODE(cache.stat().st_mode) == 0o600


def test_totp_cache_corrupt_file_is_treated_as_empty(tmp_path: Path) -> None:
    cache = tmp_path / "broken.json"
    cache.write_text("{broken", encoding="utf-8")
    assert le.load_cached_secret("pool-a", cache) == ""


def test_admin_identity_fresh_enrolls_totp_and_mints_admin_mfa_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(le, "TOTP_CACHE_FILE", tmp_path / "totp.json")
    monkeypatch.setattr(le, "_wait_for_next_totp_window", lambda: None)
    monkeypatch.setattr(le.time, "sleep", lambda _s: None)
    secret = "JBSWY3DPEHPK3PXP"
    id_token = _jwt({"mfa": True, "cognito:groups": ["ADMIN"]})

    cognito = MagicMock()
    cognito.admin_get_user.side_effect = _client_error("UserNotFoundException")
    cognito.admin_create_user.return_value = {
        "User": {
            "Username": le.ADMIN_EMAIL,
            "Attributes": [{"Name": "sub", "Value": "admin-sub-1"}],
        }
    }
    cognito.associate_software_token.return_value = {"SecretCode": secret}
    cognito.verify_software_token.return_value = {"Status": "SUCCESS"}
    cognito.admin_initiate_auth.side_effect = [
        {"AuthenticationResult": {"AccessToken": "initial-at"}},
        {"ChallengeName": "SOFTWARE_TOKEN_MFA", "Session": "session-1"},
    ]
    cognito.respond_to_auth_challenge.return_value = {
        "AuthenticationResult": {"IdToken": id_token, "AccessToken": "final-at"}
    }

    identity = le._ensure_admin_identity(cognito, "pool-1", "client-1", le.LOCAL_USER_SPECS[2])

    assert identity.totp_secret == secret
    assert identity.id_token == id_token
    assert identity.sub == "admin-sub-1"
    cognito.admin_update_user_attributes.assert_called_once_with(
        UserPoolId="pool-1",
        Username=le.ADMIN_EMAIL,
        UserAttributes=[
            {"Name": "given_name", "Value": "Jordan"},
            {"Name": "family_name", "Value": "Taylor"},
            {"Name": "name", "Value": "Jordan Taylor"},
        ],
    )
    cognito.admin_add_user_to_group.assert_called_once_with(
        UserPoolId="pool-1", Username=le.ADMIN_EMAIL, GroupName="ADMIN"
    )
    cognito.admin_set_user_mfa_preference.assert_called_once()
    assert le.load_cached_secret("pool-1") == secret
    assert stat.S_IMODE((tmp_path / "totp.json").stat().st_mode) == 0o600


def test_admin_identity_reuses_cached_secret_on_challenge(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache = tmp_path / "totp.json"
    monkeypatch.setattr(le, "TOTP_CACHE_FILE", cache)
    le.save_cached_secret("pool-1", "JBSWY3DPEHPK3PXP")
    id_token = _jwt({"mfa": True, "cognito:groups": ["ADMIN"]})

    cognito = MagicMock()
    cognito.admin_get_user.return_value = {
        "Username": le.ADMIN_EMAIL,
        "UserAttributes": [{"Name": "sub", "Value": "existing-sub"}],
    }
    cognito.admin_initiate_auth.return_value = {"ChallengeName": "SOFTWARE_TOKEN_MFA", "Session": "s"}
    cognito.respond_to_auth_challenge.return_value = {
        "AuthenticationResult": {"IdToken": id_token, "AccessToken": "at"}
    }

    identity = le._ensure_admin_identity(cognito, "pool-1", "client-1", le.LOCAL_USER_SPECS[2])
    assert identity.sub == "existing-sub"
    assert identity.totp_secret == "JBSWY3DPEHPK3PXP"
    cognito.associate_software_token.assert_not_called()


def test_admin_identity_recovers_from_stale_cached_secret(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(le, "TOTP_CACHE_FILE", tmp_path / "totp.json")
    monkeypatch.setattr(le, "_wait_for_next_totp_window", lambda: None)
    monkeypatch.setattr(le.time, "sleep", lambda _s: None)
    le.save_cached_secret("pool-1", "JBSWY3DPEHPK3PXQ")
    fresh_secret = "JBSWY3DPEHPK3PXP"
    id_token = _jwt({"mfa": True, "cognito:groups": ["ADMIN"]})

    cognito = MagicMock()
    cognito.admin_get_user.side_effect = [
        {"Username": le.ADMIN_EMAIL, "UserAttributes": [{"Name": "sub", "Value": "old-sub"}]},
        _client_error("UserNotFoundException"),
    ]
    cognito.admin_create_user.return_value = {
        "User": {
            "Username": le.ADMIN_EMAIL,
            "Attributes": [{"Name": "sub", "Value": "new-sub"}],
        }
    }
    cognito.admin_initiate_auth.side_effect = [
        {"ChallengeName": "SOFTWARE_TOKEN_MFA", "Session": "old-session"},
        {"AuthenticationResult": {"AccessToken": "fresh-at"}},
        {"ChallengeName": "SOFTWARE_TOKEN_MFA", "Session": "new-session"},
    ]
    cognito.respond_to_auth_challenge.side_effect = [_client_error("CodeMismatchException")] * 4 + [
        {"AuthenticationResult": {"IdToken": id_token, "AccessToken": "new-at"}}
    ]
    cognito.associate_software_token.return_value = {"SecretCode": fresh_secret}
    cognito.verify_software_token.return_value = {"Status": "SUCCESS"}

    identity = le._ensure_admin_identity(cognito, "pool-1", "client-1", le.LOCAL_USER_SPECS[2])
    assert identity.sub == "new-sub"
    assert identity.totp_secret == fresh_secret
    cognito.admin_delete_user.assert_called_once()


# ---------------------------------------------------------------------------
# RestClient request contract
# ---------------------------------------------------------------------------


def test_rest_client_sends_expected_url_and_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[urllib.request.Request] = []

    def fake_open(req: urllib.request.Request, timeout: float = 0) -> _FakeHttpResponse:
        captured.append(req)
        assert timeout == 120.0
        return _FakeHttpResponse(201, {"ok": True})

    monkeypatch.setattr(urllib.request, "urlopen", fake_open)
    client = le.RestClient("rest-id", 4173)
    result = client.request(
        "POST",
        "/api/v1/units",
        token="id-token-1",
        body={"unitType": "Pack"},
        idempotency_key="idem-123",
        expected_status=201,
    )
    assert result == {"ok": True}

    req = captured[0]
    assert req.full_url == "http://localhost:4566/restapis/rest-id/v1/_user_request_/api/v1/units"
    headers = {k.lower(): v for k, v in req.header_items()}
    assert headers["authorization"] == "Bearer id-token-1"
    assert headers["origin"] == "http://localhost:4173"
    assert headers["x-requested-with"] == "XMLHttpRequest"
    assert headers["content-type"] == "application/json"
    assert headers["idempotency-key"] == "idem-123"
    assert json.loads(req.data) == {"unitType": "Pack"}


def test_rest_client_http_error_raises_typed_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_open(req: urllib.request.Request, timeout: float = 0) -> Any:
        raise _http_error(
            409, {"errorCode": "CONFLICT", "error": {"details": {"subcode": "EVENT_STATUS_DISALLOWS_SALE"}}}
        )

    monkeypatch.setattr(urllib.request, "urlopen", fail_open)
    client = le.RestClient("rest-id", 5000)
    with pytest.raises(le.LocalApiError) as exc_info:
        client.request("POST", "/api/v1/x", token="tok", body={})
    assert exc_info.value.status == 409
    assert client.origin == "http://localhost:5000"


# ---------------------------------------------------------------------------
# Stateful fake REST backend for full seed sequence
# ---------------------------------------------------------------------------


class _FakeRestClient:
    """In-memory stand-in implementing the exact response shapes of the v1 handlers."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.balance_versions: dict[str, int] = {}
        self.events: dict[str, dict[str, Any]] = {}
        self.units_present: list[dict[str, Any]] = []
        self.profiles_present: list[dict[str, Any]] = []
        self._counter = 0

    def _next_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}#{self._counter}"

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
        body = dict(body) if body is not None else None
        self.calls.append({"method": method, "path": path, "token": token, "body": body})
        key = f"{method} {path}"

        if method == "GET" and path == "/api/v1/account/me":
            return {"accountId": "ACCOUNT#me"}
        if method == "PATCH" and path == "/api/v1/account/profile":
            return {"accountId": "ACCOUNT#me", **(body or {})}
        if method == "GET" and path == "/api/v1/units":
            return {"units": self.units_present}
        if method == "GET" and path == "/api/v1/profiles":
            return {"profiles": self.profiles_present}
        if key == "POST /api/v1/admin/catalogs":
            assert body is not None
            return {
                "catalogId": "CATALOG#council",
                "isPublic": body["isPublic"],
                "products": [
                    {
                        "productId": f"PROD#{p['productName']}",
                        "productName": p["productName"],
                        "priceCents": p["priceCents"],
                    }
                    for p in body["products"]
                ],
            }
        if key == "POST /api/v1/payments/methods":
            return {"name": (body or {})["name"]}
        if key == "POST /api/v1/profiles":
            pid = self._next_id("PROFILE")
            self.profiles_present.append({"profileId": pid, "sellerName": (body or {})["sellerName"]})
            return {"profileId": pid}
        if key == "POST /api/v1/campaigns":
            return {"campaignId": self._next_id("CAMPAIGN"), "profileId": (body or {})["profileId"]}
        if method == "POST" and path.startswith("/api/v1/profiles/") and path.endswith("/invites"):
            return {"inviteCode": self._next_id("INVITE")}
        if key == "POST /api/v1/profiles/invites/redeem":
            return {"targetAccountId": "shared"}
        if method == "POST" and path.startswith("/api/v1/campaigns/") and path.endswith("/orders"):
            return {"orderId": self._next_id("ORDER"), **(body or {})}
        if key == "POST /api/v1/units":
            self.units_present.append({"unitId": "UNIT#pack", "displayName": "Pack 3149"})
            return {"unitId": "UNIT#pack"}
        if method == "POST" and path.endswith("/payment-methods"):
            return {"paymentMethodId": "pm-venmo"}
        if method == "POST" and path.endswith("/campaigns") and path.startswith("/api/v1/units/"):
            return {"unitCampaignId": "UC#pack", "joinCode": "JOIN3149"}
        if key == "POST /api/v1/units/join":
            return {"campaignId": (body or {}).get("campaignId"), "status": "ACTIVE"}

        if path.startswith("/api/v1/inventory/unit-campaigns/") and body is not None:
            pid = str(body["productId"])
            cur_ver = self.balance_versions.get(pid, 0)
            if path.endswith("/receipts") or path.endswith("/custody/issue"):
                balance_key = "expectedVersion" if path.endswith("/receipts") else "expectedBalanceVersion"
                assert body[balance_key] == cur_ver
                self.balance_versions[pid] = cur_ver + 1
                return {"balance": {"productId": pid, "version": cur_ver + 1}}
            if path.endswith("/council-on-order") and method == "PATCH":
                assert body["expectedVersion"] == cur_ver
                assert body["quantityDelta"] == 10
                self.balance_versions[pid] = cur_ver + 1
                return {"balance": {"productId": pid, "version": cur_ver + 1}}

        if key.startswith("POST /api/v1/show-and-sells/unit-campaigns/"):
            eid = self._next_id("EVENT")
            slots = [
                {"label": s["label"], "slotId": f"{eid}-SLOT-{i}", "startAt": s["startAt"], "endAt": s["endAt"]}
                for i, s in enumerate((body or {})["slots"])
            ]
            ev = {**(body or {}), "showAndSellId": eid, "version": 1, "slots": slots}
            self.events[eid] = ev
            return {"event": ev}

        if path.startswith("/api/v1/show-and-sells/") and not path.startswith("/api/v1/show-and-sells/unit-campaigns/"):
            parts = path.removeprefix("/api/v1/show-and-sells/").split("/")
            eid = unquote(parts[0])
            ev = self.events[eid]
            if path.endswith("/allocations") and method == "PUT":
                assert body is not None and body["expectedVersion"] == ev["version"]
                ev["version"] += 1
                return {"event": {"version": ev["version"]}, "allocations": body["allocations"]}
            if parts[-1] == "signups" and method == "POST":
                ev["version"] += 1
                return {"signup": {"version": 1, "profileId": (body or {})["profileId"]}, "eventVersion": ev["version"]}
            if parts[-1] == "work" and method == "PUT":
                assert body is not None and body["expectedVersion"] == 1
                return {"signup": {"version": 2}}
            if path.endswith("/sales") and method == "POST":
                assert body is not None and body["expectedVersion"] == ev["version"]
                ev["version"] += 1
                return {"sale": {"saleId": self._next_id("SALE")}, "eventVersion": ev["version"]}
            if path.endswith("/finalize") and method == "POST":
                assert body is not None and body["expectedVersion"] == ev["version"]
                ev["status"] = "FINALIZED"
                ev["version"] += 1
                return {"event": dict(ev), "eventVersion": ev["version"]}

        raise AssertionError(f"Unhandled fake REST call: {method} {path}")


def _fake_tokens() -> dict[str, str]:
    return {le.ALEX_EMAIL: "alex-id-token", le.CASEY_EMAIL: "casey-id-token", le.ADMIN_EMAIL: "admin-id-token"}


def _matching(calls: list[dict[str, Any]], method: str, fragment: str = "") -> list[dict[str, Any]]:
    return [c for c in calls if c["method"] == method and fragment in c["path"]]


def test_full_seed_sequence_payloads_and_flow() -> None:
    before = datetime.now(UTC).replace(second=0, microsecond=0)
    client = _FakeRestClient()
    tokens = _fake_tokens()
    le.seed_full_demo_data(client, tokens)  # type: ignore[arg-type]
    calls = client.calls
    assert calls

    # Admin public catalog with exact 4 products and prices.
    cat_calls = _matching(calls, "POST", "/api/v1/admin/catalogs")
    assert len(cat_calls) == 1
    cat = cat_calls[0]
    assert cat["token"] == "admin-id-token"
    assert cat["body"]["catalogName"] == "2026 Council Popcorn Catalog"
    assert cat["body"]["isPublic"] is True
    assert [(p["productName"], p["priceCents"]) for p in cat["body"]["products"]] == [
        ("Caramel Corn", 3000),
        ("Butter Popcorn", 2000),
        ("Chocolate Drizzle", 2500),
        ("White Cheddar", 1500),
    ]

    # Profiles and campaigns.
    prof_bodies = [c["body"] for c in _matching(calls, "POST", "/api/v1/profiles") if c["path"] == "/api/v1/profiles"]
    assert {p["sellerName"] for p in prof_bodies} == {"Avery Rivera", "Jordan Rivera", "Blake Morgan"}
    avery_pid = next(
        c["body"]["profileId"]
        for c in calls
        if c["method"] == "POST" and c["path"] == "/api/v1/campaigns" and c["token"] == "alex-id-token"
    )

    # Custom payment methods and unit structure.
    assert any(c["body"] == {"name": "Venmo"} for c in _matching(calls, "POST", "/api/v1/payments/methods"))
    unit_calls = _matching(calls, "POST", "/api/v1/units")
    unit_create = [c for c in unit_calls if c["path"] == "/api/v1/units"][0]
    assert unit_create["body"]["unitType"] == "Pack"
    assert unit_create["body"]["unitNumber"] == 3149
    assert unit_create["body"]["city"] == "Denver" and unit_create["body"]["state"] == "CO"
    assert unit_create["body"]["idempotencyKey"]

    assert any(
        c["path"] == "/api/v1/units/UNIT%23pack/payment-methods" and c["body"] == {"displayName": "Venmo"}
        for c in calls
    )

    uc_create = [c for c in calls if c["path"] == "/api/v1/units/UNIT%23pack/campaigns"][0]
    assert uc_create["body"]["campaignName"] == "Fall 2026 Pack 3149"
    assert uc_create["body"]["timezone"] == "America/Denver"

    joins = _matching(calls, "POST", "/api/v1/units/join")
    assert len(joins) == 3
    assert {j["body"]["joinCode"] for j in joins} == {"JOIN3149"}
    assert sum(1 for j in joins if j["token"] == "alex-id-token") == 2
    assert sum(1 for j in joins if j["token"] == "casey-id-token") == 1

    # Orders: 3 door-to-door on Avery, 1 on Jordan, 1 CONSUME_SCOUT_CUSTODY order (2 Butter).
    # All 3 joins must happen before the first order so every demo order carries unitCampaignId.
    order_calls = [c for c in calls if c["path"].endswith("/orders") and "/campaigns/" in c["path"]]
    last_join_idx = max(i for i, c in enumerate(calls) if c["method"] == "POST" and c["path"] == "/api/v1/units/join")
    first_order_idx = min(
        i for i, c in enumerate(calls) if c["path"].endswith("/orders") and "/campaigns/" in c["path"]
    )
    assert last_join_idx < first_order_idx
    assert len(order_calls) == 5
    custody_orders = [c for c in order_calls if c["body"].get("fulfillmentMode") == "CONSUME_SCOUT_CUSTODY"]
    assert len(custody_orders) == 1
    assert custody_orders[0]["body"]["lineItems"] == [{"productId": "PROD#Butter Popcorn", "quantity": 2}]
    regular_orders = [c for c in order_calls if "fulfillmentMode" not in c["body"]]
    avery_orders = [c for c in regular_orders if c["body"]["customerName"] in {"Morgan Lee", "Sam Patel", "Riley Chen"}]
    assert len(avery_orders) == 3
    assert {c["path"] for c in avery_orders} == {custody_orders[0]["path"]}
    jordan_orders = [c for c in regular_orders if c["body"]["customerName"] == "Dana Brooks"]
    assert len(jordan_orders) == 1 and jordan_orders[0]["path"] not in {custody_orders[0]["path"]}
    assert avery_pid

    # Shares via invite/redeem: READ+WRITE from Alex to Casey, READ from Casey to Alex.
    invite_bodies = [
        c["body"]["permissions"] for c in calls if c["path"].endswith("/invites") and c["method"] == "POST"
    ]
    assert invite_bodies == [["READ", "WRITE"], ["READ"]]
    redeems = _matching(calls, "POST", "/api/v1/profiles/invites/redeem")
    assert [r["token"] for r in redeems] == ["casey-id-token", "alex-id-token"]

    # Inventory receipts, custody issues, council on-order.
    receipts = _matching(calls, "POST", "/receipts")
    assert [r["body"]["quantity"] for r in receipts] == [20, 20, 15, 10]
    issues = _matching(calls, "POST", "/custody/issue")
    assert [i["body"]["quantity"] for i in issues] == [4, 2, 2]
    on_order = _matching(calls, "PATCH", "/council-on-order")[0]
    assert on_order["body"]["quantityDelta"] == 10 and on_order["body"]["expectedVersion"] == 3

    # Show & Sell events: yesterday Ace Hardware (FINALIZED), today King Soopers
    # (ACTIVE now, We Owe), tomorrow Safeway (SCHEDULED, open shifts).
    after = datetime.now(UTC).replace(second=0, microsecond=0)
    ss_creates = [c for c in calls if c["method"] == "POST" and "/api/v1/show-and-sells/unit-campaigns/" in c["path"]]
    assert len(ss_creates) == 3
    fin, act, up = ss_creates

    assert fin["body"]["locationName"] == "Ace Hardware - Broadway"
    assert fin["body"]["splitMethod"] == "EQUAL"
    assert fin["body"]["weOweEnabled"] is False
    assert [(s["label"], s["capacity"]) for s in fin["body"]["slots"]] == [("Booth Shift", 2)]

    assert act["body"]["locationName"] == "King Soopers - Cherry Creek"
    assert act["body"]["weOweEnabled"] is True
    assert [(s["label"], s["capacity"]) for s in act["body"]["slots"]] == [("First Half", 2), ("Second Half", 2)]
    assert act["body"]["slots"][0]["endAt"] == act["body"]["slots"][1]["startAt"]
    assert act["body"]["slots"][0]["startAt"] == act["body"]["startAt"]
    assert act["body"]["slots"][1]["endAt"] == act["body"]["endAt"]

    assert up["body"]["locationName"] == "Safeway - Highlands"
    assert up["body"]["weOweEnabled"] is False
    assert [(s["label"], s["capacity"]) for s in up["body"]["slots"]] == [
        ("Morning", 2),
        ("Midday", 2),
        ("Closing", 2),
    ]

    # Non-overlapping windows and expected effective statuses.
    def parse_ts(value: str) -> datetime:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    fin_s, fin_e = parse_ts(fin["body"]["startAt"]), parse_ts(fin["body"]["endAt"])
    act_s, act_e = parse_ts(act["body"]["startAt"]), parse_ts(act["body"]["endAt"])
    up_s, up_e = parse_ts(up["body"]["startAt"]), parse_ts(up["body"]["endAt"])
    assert fin_s < fin_e < act_s < act_e < up_s < up_e
    assert act_s <= before <= after < act_e

    # Signups per event slot label.
    def event_for(create_call: dict[str, Any]) -> dict[str, Any]:
        return next(e for e in client.events.values() if e["locationName"] == create_call["body"]["locationName"])

    def signup_labels_for(create_call: dict[str, Any]) -> list[tuple[str, str]]:
        ev = event_for(create_call)
        slot_labels = {s["slotId"]: s["label"] for s in ev["slots"]}
        result = []
        for c in calls:
            marker = f"/{le._seg(ev['showAndSellId'])}/"
            if c["method"] == "POST" and c["path"].endswith("/signups") and marker in c["path"]:
                slot_id = unquote(c["path"].split("/slots/")[1].split("/")[0])
                result.append((slot_labels[slot_id], c["body"]["profileId"]))
        return result

    avery_pid = next(p["profileId"] for p in client.profiles_present if p["sellerName"] == "Avery Rivera")
    blake_pid = next(p["profileId"] for p in client.profiles_present if p["sellerName"] == "Blake Morgan")
    jordan_pid = next(p["profileId"] for p in client.profiles_present if p["sellerName"] == "Jordan Rivera")
    assert signup_labels_for(fin) == [("Booth Shift", avery_pid), ("Booth Shift", blake_pid)]
    assert signup_labels_for(act) == [("First Half", avery_pid), ("First Half", blake_pid), ("Second Half", jordan_pid)]
    assert signup_labels_for(up) == [("Morning", avery_pid)]

    allocs = _matching(calls, "PUT", "/allocations")
    assert [[a["allocatedQty"] for a in a_call["body"]["allocations"]] for a_call in allocs] == [
        [4, 4],
        [6, 6, 4],
        [4, 4],
    ]

    works = [c for c in calls if c["path"].endswith("/work")]
    assert len(works) == 2 and all(w["body"]["actualMinutes"] == 120 for w in works)

    # 4 booth sales total, none on tomorrow's SCHEDULED event, no 409 skips.
    sales = [c for c in calls if c["path"].endswith("/sales")]
    assert len(sales) == 4
    fin_sales, act_sales = sales[:2], sales[2:]
    fin_path = f"/{le._seg(event_for(fin)['showAndSellId'])}/"
    act_path = f"/{le._seg(event_for(act)['showAndSellId'])}/"
    assert all(fin_path in s["path"] for s in fin_sales)
    assert all(act_path in s["path"] for s in act_sales)
    assert [s["body"]["paymentMethod"] for s in fin_sales] == ["Cash", "Venmo"]
    assert fin_sales[0]["body"]["items"] == [{"productId": "PROD#Caramel Corn", "immediateQty": 2, "weOweQty": 0}]
    assert fin_sales[1]["body"]["items"] == [{"productId": "PROD#Butter Popcorn", "immediateQty": 2, "weOweQty": 0}]

    assert [s["body"]["paymentMethod"] for s in act_sales] == ["Cash", "Venmo"]
    assert act_sales[0]["body"]["items"] == [{"productId": "PROD#Caramel Corn", "immediateQty": 1, "weOweQty": 0}]
    assert act_sales[1]["body"]["buyerName"] == "Quinn Harper"
    assert act_sales[1]["body"]["items"] == [{"productId": "PROD#Butter Popcorn", "immediateQty": 1, "weOweQty": 1}]
    assert act_s < parse_ts(act_sales[0]["body"]["saleAt"]) <= after
    assert act_s < parse_ts(act_sales[1]["body"]["saleAt"]) <= after

    finalizes = _matching(calls, "POST", "/finalize")
    assert len(finalizes) == 1
    finalize = finalizes[0]
    assert fin_path in finalize["path"]
    assert event_for(fin)["status"] == "FINALIZED"
    assert finalize["body"]["actualCashCents"] == 6000
    assert [r["actualReturnQty"] for r in finalize["body"]["returnsByProductId"]] == [2, 2]
    assert finalize["body"]["idempotencyKey"]


def test_record_booth_sale_returns_version_and_never_swallows_409() -> None:
    class OkClient:
        def request(self, *args: Any, **kwargs: Any) -> Any:
            return {"eventVersion": 8}

    assert (
        le._record_booth_sale(
            OkClient(),  # type: ignore[arg-type]
            "tok",
            "E",
            7,
            sale_at="2026-01-01T17:00:00Z",
            payment_method="Cash",
            items=[{"productId": "P", "immediateQty": 1, "weOweQty": 0}],
        )
        == 8
    )


@pytest.mark.parametrize("status", [400, 409, 500])
def test_record_booth_sale_propagates_api_errors(status: int) -> None:
    class FailingClient:
        def request(self, *args: Any, **kwargs: Any) -> Any:
            raise le.LocalApiError("POST", "/api/v1/show-and-sells/E/sales", status, {}, "rejected")

    with pytest.raises(le.LocalApiError) as exc_info:
        le._record_booth_sale(
            FailingClient(),  # type: ignore[arg-type]
            "tok",
            "E",
            1,
            sale_at="2026-01-01T17:00:00Z",
            payment_method="Cash",
            items=[{"productId": "P", "immediateQty": 1, "weOweQty": 0}],
        )
    assert exc_info.value.status == status


# ---------------------------------------------------------------------------
# seed_demo_data bootstrap, reset cleanup, and idempotency skip
# ---------------------------------------------------------------------------


def _patch_identities(monkeypatch: pytest.MonkeyPatch) -> None:
    def simple(cognito: Any, pool: str, client_id: str, spec: Any) -> le.LocalIdentity:
        return le.LocalIdentity(
            spec.email, spec.email, f"sub-{spec.label}", spec.default_password, f"id-{spec.label}", f"at-{spec.label}"
        )

    admin = le.LocalIdentity(
        le.ADMIN_EMAIL, le.ADMIN_EMAIL, "sub-admin", le.LOCAL_PASSWORD, "id-admin", "at-admin", "JBSWY3DPEHPK3PXP"
    )
    monkeypatch.setattr(le, "_ensure_simple_identity", simple)
    monkeypatch.setattr(le, "_ensure_admin_identity", lambda *args: admin)


def test_seed_demo_data_bootstraps_profiles_and_skips_duplicates(
    monkeypatch: pytest.MonkeyPatch, stack: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_cognito = MagicMock()
    fake_ddb, fake_s3 = MagicMock(), MagicMock()
    monkeypatch.setattr(le.boto3, "client", lambda service, **kw: fake_cognito if service == "cognito-idp" else fake_s3)
    monkeypatch.setattr(le.boto3, "resource", lambda service, **kw: fake_ddb)
    _patch_identities(monkeypatch)

    fake_rest = _FakeRestClient()
    fake_rest.units_present = [{"displayName": "Pack 3149"}]
    fake_rest.profiles_present = [{"sellerName": "Avery Rivera"}]
    monkeypatch.setattr(le, "RestClient", lambda api_id, port: fake_rest)
    full_seed = MagicMock()
    monkeypatch.setattr(le, "seed_full_demo_data", full_seed)

    result = le.seed_demo_data(stack, 4173, reset=False)
    assert result == {"admin_totp_secret": "JBSWY3DPEHPK3PXP"}
    full_seed.assert_not_called()
    assert "Local demo data already populated (run RESET=1 make local to recreate)." in capsys.readouterr().out

    patches = [c["body"] for c in fake_rest.calls if c["method"] == "PATCH" and c["path"] == "/api/v1/account/profile"]
    assert [(p["givenName"], p["familyName"]) for p in patches] == [
        ("Alex", "Rivera"),
        ("Casey", "Morgan"),
        ("Jordan", "Taylor"),
    ]
    assert all(p["city"] == "Denver" and p["state"] == "CO" and p["unitNumber"] == 3149 for p in patches)


def test_seed_demo_data_partial_existing_data_does_not_skip(
    monkeypatch: pytest.MonkeyPatch, stack: dict[str, Any]
) -> None:
    monkeypatch.setattr(le.boto3, "client", lambda service, **kw: MagicMock())
    monkeypatch.setattr(le.boto3, "resource", lambda service, **kw: MagicMock())
    _patch_identities(monkeypatch)

    fake_rest = _FakeRestClient()
    fake_rest.units_present = [{"displayName": "Pack 3149"}]
    fake_rest.profiles_present = []
    monkeypatch.setattr(le, "RestClient", lambda api_id, port: fake_rest)
    full_seed = MagicMock()
    monkeypatch.setattr(le, "seed_full_demo_data", full_seed)

    le.seed_demo_data(stack, 4173, reset=False)
    full_seed.assert_called_once()


def test_seed_demo_data_reset_cleans_users_dynamodb_s3_and_totp_cache(
    monkeypatch: pytest.MonkeyPatch, stack: dict[str, Any], tmp_path: Path
) -> None:
    cache = tmp_path / "totp.json"
    monkeypatch.setattr(le, "TOTP_CACHE_FILE", cache)
    le.save_cached_secret(stack["cognito_user_pool_id"], "OLDSECRET")
    le.save_cached_secret("other-pool", "retained-secret")

    fake_cognito = MagicMock()
    fake_cognito.admin_delete_user.side_effect = [
        _client_error("UserNotFoundException"),
        None,
        _client_error("UserNotFoundException"),
    ]
    fake_ddb, fake_s3 = MagicMock(), MagicMock()
    monkeypatch.setattr(le.boto3, "client", lambda service, **kw: fake_cognito if service == "cognito-idp" else fake_s3)
    monkeypatch.setattr(le.boto3, "resource", lambda service, **kw: fake_ddb)
    _patch_identities(monkeypatch)
    cleanup = MagicMock()
    monkeypatch.setattr(le, "cleanup_dynamodb_users", cleanup)

    fake_rest = _FakeRestClient()
    fake_rest.units_present = [{"displayName": "Pack 3149"}]
    fake_rest.profiles_present = [{"sellerName": "Avery Rivera"}]
    monkeypatch.setattr(le, "RestClient", lambda api_id, port: fake_rest)
    full_seed = MagicMock()
    monkeypatch.setattr(le, "seed_full_demo_data", full_seed)

    le.seed_demo_data(stack, 4173, reset=True)

    assert fake_cognito.admin_delete_user.call_count == 3
    cleanup.assert_called_once_with(
        fake_ddb,
        stack["table_names"],
        [le.ALEX_EMAIL, le.CASEY_EMAIL, le.ADMIN_EMAIL],
        delete_accounts=True,
        s3_client=fake_s3,
        exports_bucket=stack["exports_bucket"],
    )
    assert le.load_cached_secret(stack["cognito_user_pool_id"]) == ""
    assert le.load_cached_secret("other-pool") == "retained-secret"
    full_seed.assert_called_once()


def test_reset_local_data_propagates_unexpected_cognito_errors(stack: dict[str, Any]) -> None:
    cognito = MagicMock()
    cognito.admin_delete_user.side_effect = _client_error("AccessDeniedException")
    with pytest.raises(ClientError):
        le.reset_local_data(cognito, MagicMock(), MagicMock(), stack)


# ---------------------------------------------------------------------------
# Port probing, server process lifecycle, and banner
# ---------------------------------------------------------------------------


def test_ensure_port_available_handles_free_and_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    def free_conn(addr: tuple[str, int], timeout: float = 0) -> Any:
        raise OSError("connection refused")

    monkeypatch.setattr(le.socket, "create_connection", free_conn)
    le.ensure_port_available(4173)

    class BusySocket:
        def __enter__(self) -> BusySocket:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr(le.socket, "create_connection", lambda addr, timeout=0: BusySocket())
    with pytest.raises(RuntimeError, match="PORT=<other> make local"):
        le.ensure_port_available(4173)


def test_serve_frontend_launches_node_and_forwards_signals_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(le, "ensure_port_available", lambda port: None)
    proc = MagicMock()
    proc.poll.return_value = None
    proc.wait.return_value = -15
    popen = MagicMock(return_value=proc)
    monkeypatch.setattr(subprocess, "Popen", popen)

    handlers: dict[int, Any] = {}
    previous_sentinel = object()
    restored: list[Any] = []

    def fake_signal(signum: int, handler: Any) -> Any:
        handlers[signum] = handler
        if handler is previous_sentinel:
            restored.append(handler)
        return previous_sentinel

    monkeypatch.setattr(le.signal, "signal", fake_signal)

    def fake_wait() -> int:
        # Simulate SIGINT arriving while waiting on the foreground child.
        handlers[signal.SIGINT](signal.SIGINT, None)
        proc.poll.return_value = -15
        return -15

    proc.wait.side_effect = fake_wait
    assert le.serve_frontend(4173, "api-1") == 0
    proc.terminate.assert_called()
    assert len(restored) == 2

    cmd = popen.call_args[0][0]
    env = popen.call_args[1]["env"]
    assert cmd[0] == "node" and cmd[1].endswith("scripts/floci_local_server.mjs")
    assert env["FLOCI_REST_API_ID"] == "api-1"
    assert env["FLOCI_STATIC_DIR"] == str(le.REPO_ROOT / "frontend" / "dist")
    assert env["FLOCI_PORT"] == "4173"
    assert env["FLOCI_ENDPOINT_URL"] == "http://localhost:4566"


def test_serve_frontend_refuses_busy_port_before_popen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(le, "ensure_port_available", MagicMock(side_effect=RuntimeError("busy")))
    popen = MagicMock()
    monkeypatch.setattr(subprocess, "Popen", popen)
    with pytest.raises(RuntimeError, match="busy"):
        le.serve_frontend(4173, "api-1")
    popen.assert_not_called()


def test_print_banner_shows_urls_logins_totp_secret_and_live_code(capsys: pytest.CaptureFixture[str]) -> None:
    secret = "JBSWY3DPEHPK3PXP"
    le.print_banner(4173, secret)
    out = capsys.readouterr().out
    assert "http://localhost:4173" in out
    assert "http://localhost:4566" in out
    for email in (le.ALEX_EMAIL, le.CASEY_EMAIL, le.ADMIN_EMAIL):
        assert email in out
    assert le.LOCAL_PASSWORD in out
    assert secret in out
    assert le._totp_code(secret) in out
    assert "RESET=1 make local" in out


# ---------------------------------------------------------------------------
# Lambda layer freshness and auto-build
# ---------------------------------------------------------------------------


def _populate_layer(repo_root: Path, req_text: str = "jinja2==3.1.4\n") -> tuple[Path, Path]:
    layer_dir = repo_root / ".build" / "lambda-layer"
    python_dir = layer_dir / "python"
    python_dir.mkdir(parents=True)
    (python_dir / "jinja2").mkdir()
    (python_dir / "jinja2-3.1.4.dist-info").mkdir()
    req_file = layer_dir / "requirements.txt"
    req_file.write_text(req_text, encoding="utf-8")
    return python_dir, req_file


def test_lambda_layer_current_true_when_matching(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    req_text = "jinja2==3.1.4\nmarkupsafe==3.0.2\n"
    _populate_layer(tmp_path, req_text)
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((cmd, kwargs))
        return _cp(cmd, 0, stdout=req_text)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert le._lambda_layer_current(tmp_path) is True
    assert calls == [
        (
            ["uv", "export", "--no-dev", "--format", "requirements.txt", "--no-hashes"],
            {"cwd": tmp_path, "capture_output": True, "text": True, "check": False, "timeout": 60},
        )
    ]


def test_lambda_layer_current_false_when_python_dir_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _populate_layer(tmp_path)
    shutil.rmtree(tmp_path / ".build" / "lambda-layer" / "python")
    run = MagicMock()
    monkeypatch.setattr(subprocess, "run", run)
    assert le._lambda_layer_current(tmp_path) is False
    run.assert_not_called()


def test_lambda_layer_current_false_when_requirements_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _, req_file = _populate_layer(tmp_path)
    req_file.unlink()
    run = MagicMock()
    monkeypatch.setattr(subprocess, "run", run)
    assert le._lambda_layer_current(tmp_path) is False
    run.assert_not_called()


def test_lambda_layer_current_false_when_placeholder_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    python_dir, _ = _populate_layer(tmp_path)
    for child in python_dir.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
    (python_dir / ".placeholder").touch()
    monkeypatch.setattr(subprocess, "run", MagicMock())
    assert le._lambda_layer_current(tmp_path) is False


def test_lambda_layer_current_false_when_jinja2_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    python_dir, _ = _populate_layer(tmp_path)
    (python_dir / "jinja2").rmdir()
    assert le._lambda_layer_current(tmp_path) is False


def test_lambda_layer_current_false_when_requirements_differ(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _populate_layer(tmp_path, "jinja2==3.1.4\n")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: _cp(cmd, 0, stdout="jinja2==3.1.5\n"))
    assert le._lambda_layer_current(tmp_path) is False


@pytest.mark.parametrize(
    "outcome",
    ["nonzero", "os_error", "timeout"],
)
def test_lambda_layer_current_false_when_uv_export_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, outcome: str
) -> None:
    _populate_layer(tmp_path)

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if outcome == "nonzero":
            return _cp(cmd, 1, stderr="export failed")
        if outcome == "os_error":
            raise OSError("uv missing")
        raise subprocess.TimeoutExpired(cmd, 60)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert le._lambda_layer_current(tmp_path) is False


def test_lambda_layer_current_handles_oserror_on_filesystem(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _, req_file = _populate_layer(tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: _cp(cmd, 0, stdout=req_file.read_text()))

    original_iterdir = Path.iterdir

    def failing_iterdir(self: Path) -> Any:
        if self.name == "python":
            raise OSError("unreadable dir")
        return original_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", failing_iterdir)
    assert le._lambda_layer_current(tmp_path) is False

    monkeypatch.undo()
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: _cp(cmd, 0, stdout=req_file.read_text()))
    original_read_text = Path.read_text

    def failing_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == req_file:
            raise OSError("unreadable file")
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", failing_read_text)
    assert le._lambda_layer_current(tmp_path) is False


def test_ensure_lambda_layer_skips_when_current(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(le, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(le, "_lambda_layer_current", lambda root: True)
    checked = MagicMock()
    monkeypatch.setattr(le, "_run_checked", checked)
    le.ensure_lambda_layer(skip_apply=True)
    checked.assert_not_called()
    assert capsys.readouterr().out == ""


def test_ensure_lambda_layer_builds_when_stale(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(le, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(le, "_lambda_layer_current", lambda root: False)
    checked = MagicMock(return_value=_cp(["bash"]))
    monkeypatch.setattr(le, "_run_checked", checked)

    le.ensure_lambda_layer(skip_apply=False)
    checked.assert_called_once_with(["bash", str(tmp_path / "scripts" / "build-lambda-layer.sh")], cwd=tmp_path)
    out = capsys.readouterr().out
    assert "Building Lambda dependency layer (scripts/build-lambda-layer.sh)..." in out
    assert "SKIP_APPLY=1" not in out

    checked.reset_mock()
    le.ensure_lambda_layer(skip_apply=True)
    checked.assert_called_once_with(["bash", str(tmp_path / "scripts" / "build-lambda-layer.sh")], cwd=tmp_path)
    assert "SKIP_APPLY=1" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Reused Floci container configuration warning
# ---------------------------------------------------------------------------


def _inspect_json(network_mode: str = "host", env: list[str] | None = None) -> str:
    if env is None:
        env = [f"{k}={v}" for k, v in le._FLOCI_CONTAINER_ENV.items()]
    return json.dumps([{"HostConfig": {"NetworkMode": network_mode}, "Config": {"Env": env}}])


def test_warn_if_reused_floci_silent_when_config_matches(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CONTAINER_RUNTIME", "/usr/bin/podman")
    run = MagicMock(return_value=_cp(["podman"], 0, stdout=_inspect_json()))
    monkeypatch.setattr(subprocess, "run", run)
    le._warn_if_reused_floci_misconfigured()
    assert capsys.readouterr().out == ""
    assert run.call_args[0][0] == ["/usr/bin/podman", "container", "inspect", "floci"]
    assert run.call_args[1]["timeout"] == 10


@pytest.mark.parametrize(
    ("network_mode", "drop_env", "expected_fragment"),
    [
        ("bridge", None, "NetworkMode"),
        ("host", "FLOCI_DOCKER_HOST_OVERRIDE", "FLOCI_DOCKER_HOST_OVERRIDE"),
        ("host", "FLOCI_SERVICES_LAMBDA_DOCKER_NETWORK", "FLOCI_SERVICES_LAMBDA_DOCKER_NETWORK"),
        ("host", "FLOCI_SERVICES_LAMBDA_HONOUR_ARCHITECTURES", "FLOCI_SERVICES_LAMBDA_HONOUR_ARCHITECTURES"),
        ("host", "FLOCI_SECURITY_ALLOW_PRIVATE_JWT_TARGETS", "FLOCI_SECURITY_ALLOW_PRIVATE_JWT_TARGETS"),
    ],
)
def test_warn_if_reused_floci_warns_with_fix_command(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    network_mode: str,
    drop_env: str | None,
    expected_fragment: str,
) -> None:
    monkeypatch.setenv("CONTAINER_RUNTIME", "/usr/bin/docker")
    env = [f"{k}={v}" for k, v in le._FLOCI_CONTAINER_ENV.items() if k != drop_env]
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: _cp(cmd, 0, stdout=_inspect_json(network_mode=network_mode, env=env)),
    )
    le._warn_if_reused_floci_misconfigured()
    out = capsys.readouterr().out
    assert "Warning:" in out
    assert expected_fragment in out
    assert "docker rm -f floci && make local" in out


@pytest.mark.parametrize(
    "result",
    [
        "no_runtime",
        "nonzero",
        "invalid_json",
        "not_list",
        "empty_list",
        "os_error",
        "timeout",
    ],
)
def test_warn_if_reused_floci_silent_on_lookup_failures(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], result: str
) -> None:
    if result == "no_runtime":
        monkeypatch.delenv("CONTAINER_RUNTIME", raising=False)
        monkeypatch.setattr(le.shutil, "which", lambda name: None)
    else:
        monkeypatch.setenv("CONTAINER_RUNTIME", "/usr/bin/docker")

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if result == "nonzero":
            return _cp(cmd, 1, stderr="no such container")
        if result == "invalid_json":
            return _cp(cmd, 0, stdout="{not json")
        if result == "not_list":
            return _cp(cmd, 0, stdout="{}")
        if result == "empty_list":
            return _cp(cmd, 0, stdout="[]")
        if result == "os_error":
            raise OSError("exec failed")
        if result == "timeout":
            raise subprocess.TimeoutExpired(cmd, 10)
        raise AssertionError(f"unexpected subprocess call: {cmd}")

    run = MagicMock(side_effect=fake_run)
    monkeypatch.setattr(subprocess, "run", run)
    le._warn_if_reused_floci_misconfigured()
    assert capsys.readouterr().out == ""
    if result == "no_runtime":
        run.assert_not_called()


# ---------------------------------------------------------------------------
# HTTP 502 diagnostics
# ---------------------------------------------------------------------------


def test_route_lambda_keys_cover_expected_prefixes() -> None:
    assert le._ROUTE_LAMBDA_KEYS == {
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


@pytest.mark.parametrize(
    ("path", "lambda_key"),
    [
        ("/api/v1/account/me", "account-operations"),
        ("/api/v1/admin", "admin-operations"),
        ("/api/v1/profiles/p1/invites", "profile-sharing-operations"),
        ("/api/v1/catalogs", "catalog-operations"),
        ("/api/v1/campaigns/c1/orders", "campaign-order-operations"),
        ("/api/v1/payments/methods", "payment-operations"),
        ("/api/v1/units/u1", "unit-operations"),
        ("/api/v1/inventory/unit-campaigns/uc1", "inventory-operations"),
        ("/api/v1/show-and-sells/ss1", "show-and-sell-operations"),
        ("/api/v1/datasets/d1", "dataset-operations"),
    ],
)
def test_diagnose_502_returns_cloudwatch_messages(monkeypatch: pytest.MonkeyPatch, path: str, lambda_key: str) -> None:
    logs = MagicMock()
    logs.describe_log_streams.return_value = {"logStreams": [{"logStreamName": "stream-1"}]}
    logs.get_log_events.return_value = {
        "events": [
            {"message": "line 1"},
            {"message": ""},
            {"message": "   "},
            {"message": "ImportError: No module named jinja2"},
        ]
    }
    client_factory = MagicMock(return_value=logs)
    monkeypatch.setattr(le.boto3, "client", client_factory)
    container_run = MagicMock()
    monkeypatch.setattr(subprocess, "run", container_run)

    result = le._diagnose_502(path)
    assert result == "line 1\nImportError: No module named jinja2"
    client_factory.assert_called_once_with("logs", **le._boto3_kwargs(le.FLOCI_ENDPOINT))
    log_group = f"/aws/lambda/kernelworx-{lambda_key}-ue1-floci"
    logs.describe_log_streams.assert_called_once_with(
        logGroupName=log_group, orderBy="LastEventTime", descending=True, limit=1
    )
    logs.get_log_events.assert_called_once_with(
        logGroupName=log_group, logStreamName="stream-1", startFromHead=False, limit=25
    )
    container_run.assert_not_called()


def test_diagnose_502_limits_to_last_25_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    logs = MagicMock()
    logs.describe_log_streams.return_value = {"logStreams": [{"logStreamName": "stream-1"}]}
    logs.get_log_events.return_value = {"events": [{"message": f"msg-{i}"} for i in range(30)]}
    monkeypatch.setattr(le.boto3, "client", lambda *a, **kw: logs)
    result = le._diagnose_502("/api/v1/account")
    assert result.splitlines() == [f"msg-{i}" for i in range(5, 30)]


@pytest.mark.parametrize("scenario", ["no_streams", "no_events", "cw_raises", "unknown_route"])
def test_diagnose_502_falls_back_to_container_logs(monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    logs = MagicMock()
    if scenario == "no_streams":
        logs.describe_log_streams.return_value = {"logStreams": []}
    elif scenario == "no_events":
        logs.describe_log_streams.return_value = {"logStreams": [{"logStreamName": "s"}]}
        logs.get_log_events.return_value = {"events": [{"message": ""}]}
    elif scenario == "cw_raises":
        logs.describe_log_streams.side_effect = RuntimeError("logs unavailable")

    client_factory = MagicMock(return_value=logs)
    monkeypatch.setattr(le.boto3, "client", client_factory)
    monkeypatch.setattr(le, "_find_container_runtime", lambda: "/usr/bin/podman")
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        return _cp(cmd, 0, stdout="lambda stdout error\n\n", stderr="lambda stderr error\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    path = "/api/v1/unmatched" if scenario == "unknown_route" else "/api/v1/account/me"
    result = le._diagnose_502(path)
    assert result.splitlines() == ["lambda stdout error", "lambda stderr error"]
    assert seen == [["/usr/bin/podman", "logs", "--tail", "25", "floci"]]
    if scenario == "unknown_route":
        client_factory.assert_not_called()


def test_diagnose_502_never_crashes_when_all_sources_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(le.boto3, "client", MagicMock(side_effect=RuntimeError("no cw")))
    monkeypatch.setattr(le, "_find_container_runtime", lambda: "/usr/bin/docker")
    monkeypatch.setattr(
        subprocess,
        "run",
        MagicMock(side_effect=subprocess.TimeoutExpired(["docker", "logs"], 10)),
    )
    assert le._diagnose_502("/api/v1/account/me") == ""

    monkeypatch.setattr(le, "_find_container_runtime", lambda: None)
    monkeypatch.setattr(subprocess, "run", MagicMock(side_effect=OSError("no runtime")))
    assert le._diagnose_502("/api/v1/account/me") == ""


def test_main_502_prints_diagnostics_and_returns_1(
    monkeypatch: pytest.MonkeyPatch, stack: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(le, "ensure_floci_running", lambda: None)
    monkeypatch.setattr(le, "ensure_lambda_layer", lambda skip_apply=False: None)
    monkeypatch.setattr(le, "load_tofu_stack", lambda skip_apply=False: stack)
    monkeypatch.setattr(le, "build_frontend", lambda port, s: None)

    def fail_seed(s: dict[str, Any], port: int, reset: bool = False) -> dict[str, str]:
        raise le.LocalApiError("GET", "/api/v1/account/me", 502, {"message": "Bad Gateway"}, "Bad Gateway")

    monkeypatch.setattr(le, "seed_demo_data", fail_seed)
    diagnose = MagicMock(return_value="Traceback: missing jinja2")
    monkeypatch.setattr(le, "_diagnose_502", diagnose)

    assert le.main(["--no-serve"]) == 1
    diagnose.assert_called_once_with("/api/v1/account/me")
    err = capsys.readouterr().err
    assert "Local bring-up failed: GET /api/v1/account/me failed with HTTP 502" in err
    assert "Traceback: missing jinja2" in err


def test_main_non_502_local_api_error_skips_diagnostics(
    monkeypatch: pytest.MonkeyPatch, stack: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(le, "ensure_floci_running", lambda: None)
    monkeypatch.setattr(le, "ensure_lambda_layer", lambda skip_apply=False: None)
    monkeypatch.setattr(le, "load_tofu_stack", lambda skip_apply=False: stack)
    monkeypatch.setattr(le, "build_frontend", lambda port, s: None)

    def fail_seed(s: dict[str, Any], port: int, reset: bool = False) -> dict[str, str]:
        raise le.LocalApiError("POST", "/api/v1/orders", 409, {}, "conflict")

    monkeypatch.setattr(le, "seed_demo_data", fail_seed)
    diagnose = MagicMock(return_value="should not print")
    monkeypatch.setattr(le, "_diagnose_502", diagnose)

    assert le.main(["--no-serve"]) == 1
    diagnose.assert_not_called()
    err = capsys.readouterr().err
    assert "HTTP 409" in err
    assert "should not print" not in err


def test_main_502_survives_diagnostic_failure(
    monkeypatch: pytest.MonkeyPatch, stack: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(le, "ensure_floci_running", lambda: None)
    monkeypatch.setattr(le, "ensure_lambda_layer", lambda skip_apply=False: None)
    monkeypatch.setattr(le, "load_tofu_stack", lambda skip_apply=False: stack)
    monkeypatch.setattr(le, "build_frontend", lambda port, s: None)
    monkeypatch.setattr(
        le,
        "seed_demo_data",
        lambda *a, **kw: (_ for _ in ()).throw(le.LocalApiError("GET", "/api/v1/account/me", 502, {}, "bad")),
    )
    monkeypatch.setattr(le, "_diagnose_502", MagicMock(side_effect=RuntimeError("diag exploded")))

    assert le.main(["--no-serve"]) == 1
    err = capsys.readouterr().err
    assert "HTTP 502" in err
    assert "diag exploded" not in err


@pytest.mark.parametrize(
    ("spec_index", "given", "family"),
    [(0, "Alex", "Rivera"), (1, "Casey", "Morgan")],
)
def test_simple_identity_sets_name_attributes_before_password_auth(
    monkeypatch: pytest.MonkeyPatch, spec_index: int, given: str, family: str
) -> None:
    spec = le.LOCAL_USER_SPECS[spec_index]
    events: list[str] = []
    monkeypatch.setattr(le, "_ensure_cognito_user", lambda *a: (spec.email, "sub-local"))
    cognito = MagicMock()

    def _update_attrs(**kw: Any) -> None:
        events.append("update_attrs")
        assert kw == {
            "UserPoolId": "pool-1",
            "Username": spec.email,
            "UserAttributes": [
                {"Name": "given_name", "Value": given},
                {"Name": "family_name", "Value": family},
                {"Name": "name", "Value": f"{given} {family}"},
            ],
        }

    cognito.admin_update_user_attributes.side_effect = _update_attrs

    def _auth(*a: Any) -> dict[str, Any]:
        events.append("password_auth")
        return {"AuthenticationResult": {"IdToken": "id-tok", "AccessToken": "at-tok"}}

    monkeypatch.setattr(le, "_password_auth", _auth)
    identity = le._ensure_simple_identity(cognito, "pool-1", "client-1", spec)
    assert events == ["update_attrs", "password_auth"]
    assert identity.id_token == "id-tok"
    assert le.LOCAL_USER_NAMES[le.ADMIN_EMAIL] == ("Jordan", "Taylor")
