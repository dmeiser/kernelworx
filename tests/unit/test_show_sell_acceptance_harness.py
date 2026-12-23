from __future__ import annotations

import ast
import json
import os
import re
import shlex
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
E2E_DIR = REPO_ROOT / "tests" / "e2e"
SPEC = E2E_DIR / "test_smoke_show_sell.py"
GRAPHQL_MODULE = E2E_DIR / "utils" / "show_sell_graphql.py"

IDENTITY_VARS = (
    "TEST_QA_SHOW_SELL_ADMIN_EMAIL",
    "TEST_QA_SHOW_SELL_ADMIN_PASSWORD",
    "TEST_QA_SHOW_SELL_ADMIN2_EMAIL",
    "TEST_QA_SHOW_SELL_ADMIN2_PASSWORD",
    "TEST_QA_SHOW_SELL_SCOUT_EMAIL",
    "TEST_QA_SHOW_SELL_SCOUT_PASSWORD",
    "TEST_QA_SHOW_SELL_OUTSIDE_EMAIL",
    "TEST_QA_SHOW_SELL_OUTSIDE_PASSWORD",
)
PREVIEW_GROUP = "show-sell-preview"
SENTINEL_PASSWORD = "NotARealFixturePassword-7x"
SHELL_HOSTILE_PASSWORD = "Fixture!@#$%^&*-_+=7x'\"$(`x`)"
SECRETS_FILE_VAR = "QA_FIXTURE_SECRETS_FILE"


def _source(path: Path) -> str:
    assert path.is_file(), f"{path.relative_to(REPO_ROOT)} is missing"
    return path.read_text(encoding="utf-8")


def _tree(path: Path) -> ast.Module:
    return ast.parse(_source(path), filename=str(path))


def _function(tree: ast.Module, name: str) -> ast.FunctionDef:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} is not defined in this module")


def _call_names(node: ast.AST) -> list[str]:
    calls = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            parts: list[str] = []
            cursor: ast.expr = child.func
            while isinstance(cursor, ast.Attribute):
                parts.append(cursor.attr)
                cursor = cursor.value
            if isinstance(cursor, ast.Name):
                parts.append(cursor.id)
            calls.append(".".join(reversed(parts)))
    return calls


def test_identities_arrive_only_from_the_fixture_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.e2e.utils import show_sell_graphql as api

    for key in IDENTITY_VARS:
        monkeypatch.delenv(key, raising=False)
    for index, persona in enumerate(("admin", "admin2", "scout", "outside")):
        monkeypatch.setenv(IDENTITY_VARS[index * 2], f"qa-show-sell-{persona}@dev.kernelworx.app")
        monkeypatch.setenv(IDENTITY_VARS[index * 2 + 1], f"{SENTINEL_PASSWORD}-{persona}")

    identities = api.qa_identities()

    assert set(identities) == {"admin", "admin2", "scout", "outside"}
    assert identities["scout"]["email"] == "qa-show-sell-scout@dev.kernelworx.app"
    assert identities["outside"]["password"] == f"{SENTINEL_PASSWORD}-outside"


def test_missing_identity_names_keys_never_values(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.e2e.utils import show_sell_graphql as api

    for key in IDENTITY_VARS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TEST_QA_SHOW_SELL_ADMIN_EMAIL", "qa-show-sell-admin@dev.kernelworx.app")
    monkeypatch.setenv("TEST_QA_SHOW_SELL_ADMIN_PASSWORD", SENTINEL_PASSWORD)

    with pytest.raises(OSError) as raised:
        api.qa_identities()

    message = str(raised.value)
    assert "TEST_QA_SHOW_SELL_SCOUT_PASSWORD" in message, message
    assert "TEST_QA_SHOW_SELL_OUTSIDE_EMAIL" in message, message
    assert SENTINEL_PASSWORD not in message, "a configuration error echoed a password"


def test_client_id_and_urls_are_environment_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.e2e.utils import show_sell_graphql as api

    for key in (
        "TEST_USER_POOL_CLIENT_ID",
        "TEST_QA_SHOW_SELL_CLIENT_ID",
        "TEST_QA_SHOW_SELL_BASE_URL",
        "E2E_BASE_URL",
        "TEST_REGION",
        "AWS_REGION",
        "TEST_USER_POOL_ID",
    ):
        monkeypatch.delenv(key, raising=False)

    monkeypatch.setenv("TEST_USER_POOL_CLIENT_ID", "1example23client45id6789")
    monkeypatch.setenv("TEST_QA_SHOW_SELL_BASE_URL", "https://dev.kernelworx.app/")
    assert api.client_id() == "1example23client45id6789"
    assert api.base_url() == "https://dev.kernelworx.app"
    assert api.region() == "us-east-1"
    assert api.pool_id() == ""

    monkeypatch.delenv("TEST_QA_SHOW_SELL_CLIENT_ID", raising=False)
    monkeypatch.delenv("TEST_USER_POOL_CLIENT_ID", raising=False)
    monkeypatch.setenv("TEST_QA_SHOW_SELL_CLIENT_ID", "fallback-client")
    monkeypatch.setenv("E2E_BASE_URL", "https://dev.kernelworx.app")
    monkeypatch.setenv("TEST_REGION", "us-west-2")
    monkeypatch.setenv("TEST_USER_POOL_ID", "us-east-1_sDiuCOarb")
    assert api.client_id() == "fallback-client"
    assert api.base_url() == "https://dev.kernelworx.app"
    assert api.region() == "us-west-2"
    assert api.pool_id() == "us-east-1_sDiuCOarb"

    for key in (
        "TEST_USER_POOL_CLIENT_ID",
        "TEST_QA_SHOW_SELL_CLIENT_ID",
        "TEST_QA_SHOW_SELL_BASE_URL",
        "E2E_BASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(OSError):
        api.client_id()
    with pytest.raises(OSError):
        api.base_url()


def test_one_origin_drives_the_browser_and_the_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.e2e.utils import show_sell_graphql as api

    monkeypatch.delenv("TEST_QA_SHOW_SELL_BASE_URL", raising=False)
    monkeypatch.delenv("E2E_BASE_URL", raising=False)
    with pytest.raises(EnvironmentError) as raised:
        api.publish_base_url()
    for key in ("TEST_QA_SHOW_SELL_BASE_URL", "E2E_BASE_URL"):
        assert key in str(raised.value), f"the stopped run does not name {key}"

    monkeypatch.setenv("TEST_QA_SHOW_SELL_BASE_URL", "https://dev.kernelworx.app/")
    assert api.publish_base_url() == "https://dev.kernelworx.app"
    assert os.environ["E2E_BASE_URL"] == "https://dev.kernelworx.app"

    monkeypatch.setenv("E2E_BASE_URL", "https://localhost:5173")
    assert api.publish_base_url() == "https://dev.kernelworx.app"
    assert api.base_url() == os.environ["E2E_BASE_URL"], "the two halves aim at different deployments"

    monkeypatch.delenv("TEST_QA_SHOW_SELL_BASE_URL", raising=False)
    monkeypatch.setenv("E2E_BASE_URL", "https://pr-999.kernelworx.app")
    assert api.publish_base_url() == "https://pr-999.kernelworx.app"


def test_the_spec_publishes_the_origin_before_any_navigation() -> None:
    tree = _tree(SPEC)
    fixture = _function(tree, "target_origin")
    decorators = [ast.unparse(node) for node in fixture.decorator_list]
    assert any("autouse=True" in node for node in decorators), "the origin fixture is not autouse"
    assert any('scope="session"' in node or "scope='session'" in node for node in decorators), (
        "the origin fixture must be session-scoped so one run has one target"
    )
    assert "api.publish_base_url" in _call_names(fixture)
    literals = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)]
    hardcoded = [text for text in literals if "://" in text]
    assert not hardcoded, f"the spec hardcodes an origin instead of using the published one: {hardcoded}"


def test_failure_evidence_masks_live_fixture_codes() -> None:
    from tests.e2e.pages import show_sell_page as pages

    assert pages.CODE_MASK_SELECTORS, "no fixture-code surface is masked"
    assert all("data-testid" in selector for selector in pages.CODE_MASK_SELECTORS)

    page_body = ast.unparse(_function(_tree(E2E_DIR / "pages" / "show_sell_page.py"), "code_mask_locators"))
    assert "CODE_MASK_SELECTORS" in page_body, "the page object masks a different list than the failure path"

    failure_body = ast.unparse(_function(_tree(SPEC), "_record_failure"))
    assert "mask=code_mask_locators(page)" in failure_body, "the failure screenshot is taken unmasked"


def test_no_step_screenshot_can_omit_its_masks() -> None:
    tree = _tree(SPEC)
    shots = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_screenshot"
    ]
    assert len(shots) >= 11, f"the journey records {len(shots)} screenshots; 12 steps expect at least 11"
    for call in shots:
        step = call.args[1].value if len(call.args) > 1 and isinstance(call.args[1], ast.Constant) else "<unknown>"
        masks = [keyword for keyword in call.keywords if keyword.arg == "masks"]
        assert masks, f"the {step!r} screenshot at line {call.lineno} is taken with no masks"
        assert "code_mask_locators" in ast.unparse(masks[0].value), f"the {step!r} screenshot masks a different list"

    signature = _function(tree, "_screenshot").args
    assert not signature.defaults, "_screenshot masks has a default, so a call site can forget it silently"
    assert not any(default is not None for default in signature.kw_defaults), (
        "_screenshot masks has a default, so a call site can forget it silently"
    )

    direct = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "screenshot"
    ]
    assert direct, "no direct page.screenshot call found"
    for call in direct:
        assert any(keyword.arg == "mask" for keyword in call.keywords), (
            f"page.screenshot at line {call.lineno} has no mask"
        )


def test_code_bearing_steps_record_what_the_mask_matched() -> None:
    source = _source(SPEC)
    assert source.count('"maskedCodeElements"') >= 5, (
        "the invite, join, roster, and close steps each record the mask target count"
    )
    helper = _function(_tree(SPEC), "_masked_code_elements")
    assert "code_mask_locators" in ast.unparse(helper), "the count is taken from a different list than the mask"


def test_the_runbook_loads_the_fixture_file_as_json(tmp_path: Path) -> None:
    readme = _source(E2E_DIR / "README.md")
    for needle in (SECRETS_FILE_VAR, "~/.kernelworx/qa-fixture-secrets.json", "json.dump"):
        assert needle in readme, f"tests/e2e/README.md does not document {needle}"
    assert "set -a; ." not in readme, "the runbook still tells a reader to source the JSON file"

    adr = _source(REPO_ROOT / "docs" / "adr" / "0012-show-and-sell-catalog-boundary-and-qa-harness.md")
    assert SECRETS_FILE_VAR in adr, "ADR-0012 does not say where the fixture file lives"
    assert "json.dump" in adr, "ADR-0012 does not say the fixture file is JSON"
    agents = _source(REPO_ROOT / "AGENTS.md")
    assert "0012-show-and-sell-catalog-boundary-and-qa-harness.md" in agents

    block = _bash_block(readme, SECRETS_FILE_VAR).replace("uv run python", shlex.quote(sys.executable))
    secrets = tmp_path / "qa-fixture-secrets.json"
    secrets.write_text(
        json.dumps(
            {
                "TEST_QA_SHOW_SELL_BASE_URL": "https://dev.kernelworx.app",
                "TEST_QA_SHOW_SELL_ADMIN_EMAIL": "qa-show-sell-admin@dev.kernelworx.app",
                "TEST_QA_SHOW_SELL_ADMIN_PASSWORD": SENTINEL_PASSWORD,
                "TEST_QA_SHOW_SELL_SCOUT_PASSWORD": SHELL_HOSTILE_PASSWORD,
                "TEST_OWNER_PASSWORD": "not-a-fixture-key",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    env = {**os.environ, SECRETS_FILE_VAR: str(secrets)}

    loaded = subprocess.run(["bash", "-c", block], env=env, capture_output=True, text=True, check=False)
    assert loaded.returncode == 0, f"the documented loader stopped: {loaded.stderr}"
    assert loaded.stdout == "", f"the loader echoed something: {loaded.stdout!r}"

    probe = "\n".join(
        (
            block,
            'printf "email=%s\\n" "$TEST_QA_SHOW_SELL_ADMIN_EMAIL"',
            'printf "base=%s\\n" "$TEST_QA_SHOW_SELL_BASE_URL"',
            'printf "admin=%s\\n" "${TEST_QA_SHOW_SELL_ADMIN_PASSWORD:-unset}"',
            'printf "scout=%s\\n" "${TEST_QA_SHOW_SELL_SCOUT_PASSWORD:-unset}"',
            'printf "owner=%s\\n" "${TEST_OWNER_PASSWORD-unset}"',
            'printf "count=%s\\n" "$(env | grep -c \'^TEST_QA_SHOW_SELL_[A-Z0-9_]*=\')"',
        )
    )
    exported = subprocess.run(["bash", "-c", probe], env=env, capture_output=True, text=True, check=False)
    assert exported.returncode == 0, f"the exported values are unusable: {exported.stderr}"
    assert f"admin={SENTINEL_PASSWORD}" in exported.stdout, "the fixture password did not reach the environment"
    assert f"scout={SHELL_HOSTILE_PASSWORD}" in exported.stdout, (
        "a password with shell metacharacters was mangled, not exported"
    )
    assert "email=qa-show-sell-admin@dev.kernelworx.app" in exported.stdout
    assert "base=https://dev.kernelworx.app" in exported.stdout, (
        "the recipe leaves the run without the base URL it needs"
    )
    assert "owner=unset" in exported.stdout, "the loader exports keys the harness never reads"
    assert "count=4" in exported.stdout, "the loader exported the wrong number of fixture keys"

    sourced = subprocess.run(
        [
            "bash",
            "-c",
            f'set -a; . "{secrets}"; set +a; '
            """printf "count=%s\\n" "$(env | grep -c '^TEST_QA_SHOW_SELL_[A-Z0-9_]*=')\"""",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "count=0" in sourced.stdout, (
        "sourcing the fixture JSON now works, so this control and the runbook warning need re-reading"
    )


def _bash_block(source: str, marker: str) -> str:
    blocks = [block for block in re.findall(r"```bash\n(.*?)```", source, re.DOTALL) if marker in block]
    assert len(blocks) == 1, f"expected exactly one bash block naming {marker}, found {len(blocks)}"
    return blocks[0]


def test_harness_holds_no_aws_sdk_and_no_cognito_admin_actions() -> None:
    tree = _tree(GRAPHQL_MODULE)
    imported = {
        alias.name if isinstance(node, ast.Import) else node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in (node.names if isinstance(node, ast.Import) else [])
    }
    assert "boto3" not in imported, f"{GRAPHQL_MODULE.relative_to(REPO_ROOT)} imports boto3: {imported}"

    source = _source(GRAPHQL_MODULE)
    for forbidden in (
        "admin_create_user",
        "admin_set_user_password",
        "admin_resend_user_confirmation",
        "list_user_pool_clients",
    ):
        assert forbidden not in source, f"{GRAPHQL_MODULE.relative_to(REPO_ROOT)} calls {forbidden}"


def test_no_second_provisioning_entry_point() -> None:
    assert not (REPO_ROOT / "scripts" / "provision_show_sell_identities.py").exists(), (
        "the acceptance harness must consume the fixture, not provision its own identities"
    )
    offenders = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in sorted((REPO_ROOT / "scripts").glob("*"))
        if path.is_file() and "qa-show-sell" in path.read_text(encoding="utf-8", errors="ignore")
    ]
    allowed = {"scripts/qa_fixture.py"}
    assert not [path for path in offenders if path not in allowed], (
        f"more than one script provisions the QA fixture identities: {offenders}"
    )


def test_no_ci_path_holds_or_needs_a_fixture_credential() -> None:
    needles = ("qa-show-sell", "TEST_QA_SHOW_SELL", "test_smoke_show_sell", "qa_fixture")
    offenders: list[str] = []
    for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if any(needle in text for needle in needles):
            offenders.append(path.name)
    assert not offenders, f"workflows reference the QA fixture identities: {offenders}"


def test_spec_is_not_a_smoke_test() -> None:
    markers = _marker_names(_tree(SPEC))
    assert "smoke" not in markers, f"pytestmark is {markers}"
    assert "slow" in markers, f"pytestmark is {markers}"
    assert "pytest.mark.smoke" not in _source(SPEC)


def _marker_names(tree: ast.Module) -> list[str]:
    names: list[str] = []
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "pytestmark" for t in node.targets)):
            continue
        for attribute in ast.walk(node.value):
            if isinstance(attribute, ast.Attribute) and isinstance(attribute.value, ast.Attribute):
                if attribute.value.attr == "mark":
                    names.append(attribute.attr)
    return names


def test_trace_starts_after_login() -> None:
    tree = _tree(SPEC)
    session = _function(tree, "_persona_session")
    calls = _call_names(session)
    assert "login" in calls and "context.tracing.start" in calls, calls
    login_line = next(
        node.lineno for node in ast.walk(session) if isinstance(node, ast.Call) and _call_names(node) == ["login"]
    )
    tracing_line = next(
        node.lineno
        for node in ast.walk(session)
        if isinstance(node, ast.Call) and _call_names(node) == ["context.tracing.start"]
    )
    assert login_line < tracing_line, "tracing must start after login, not across it"


def test_artifact_hygiene_lives_outside_the_spec(tmp_path: Path) -> None:
    from tests.e2e.utils import show_sell_evidence as artifacts

    (tmp_path / "evidence.json").write_text('{"joinCode": "ABCDEFGHIJKL1234"}', encoding="utf-8")
    redactions = artifacts.redact_and_scan(tmp_path, passwords=[SENTINEL_PASSWORD], codes=["ABCDEFGHIJKL1234"])

    text = (tmp_path / "evidence.json").read_text(encoding="utf-8")
    assert redactions == 1
    assert "ABCDEFGHIJKL1234" not in text
    assert artifacts.REDACTION in text, text
    assert len(artifacts.REDACTION) == 16, "the placeholder must be the same length as a fixture code"


def test_a_password_in_any_artifact_fails_the_run(tmp_path: Path) -> None:
    from tests.e2e.utils import show_sell_evidence as artifacts

    (tmp_path / "notes.txt").write_text(f"join code ABCDEFGHIJKL1234, password {SENTINEL_PASSWORD}", encoding="utf-8")
    with pytest.raises(AssertionError, match="a password appears in notes.txt"):
        artifacts.redact_and_scan(tmp_path, passwords=[SENTINEL_PASSWORD], codes=["ABCDEFGHIJKL1234"])

    (tmp_path / "notes.txt").write_text("clean", encoding="utf-8")
    with zipfile.ZipFile(tmp_path / "trace.zip", "w") as writer:
        writer.writestr("network.txt", f"password={SENTINEL_PASSWORD}")
    with pytest.raises(AssertionError, match="a password appears in trace.zip:network.txt"):
        artifacts.redact_and_scan(tmp_path, passwords=[SENTINEL_PASSWORD], codes=["ABCDEFGHIJKL1234"])


def test_trace_zip_sanitizes_bearer_headers_and_removes_screencast_frames(tmp_path: Path) -> None:
    import json

    from tests.e2e.utils import show_sell_evidence as artifacts

    trace_path = tmp_path / "trace-owner.zip"
    bearer_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEifQ.signature123"
    raw_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyLTIifQ.rawsig456"
    proxy_token = "proxy-secret-token-789"
    inline_token = "inline-bearer-token-000"
    join_code = "ABCDEFGHIJKL1234"

    network_lines = "\n".join(
        [
            json.dumps(
                {
                    "type": "resource-snapshot",
                    "headers": [
                        {"name": "authorization", "value": f"Bearer {bearer_jwt}"},
                        {"value": raw_jwt, "name": "Authorization"},
                        {"name": "content-type", "value": "application/json"},
                    ],
                }
            ),
            json.dumps(
                {
                    "type": "resource-snapshot",
                    "headerMap": {"proxy-authorization": f"Bearer {proxy_token}"},
                    "note": f"joinCode={join_code}",
                }
            ),
        ]
    )
    trace_lines = "\n".join(
        [
            json.dumps({"type": "context-options", "title": "show-sell-owner"}),
            json.dumps({"type": "screencast-frame", "pageId": "page@1", "sha1": "page@1-100.jpeg"}),
            json.dumps({"type": "screencast-frame", "pageId": "page@1", "sha1": "custom-frame.png"}),
            json.dumps({"type": "screencast-frame", "pageId": "page@1", "file": "screencast/custom-100.jpeg"}),
            json.dumps({"type": "screenshot", "callId": "call@1", "file": "screenshots/call@1-after.png"}),
        ]
    )
    raw_http = (
        f"POST /graphql HTTP/1.1\r\n"
        f"Authorization: Bearer {inline_token}\r\n"
        f"Proxy-Authorization: {proxy_token}\r\n"
        f"Host: dev.kernelworx.app\r\n"
    )
    raw_jwt_http = f"POST /graphql HTTP/1.1\r\nAuthorization: {raw_jwt}\r\nHost: dev.kernelworx.app\r\n"
    escaped_raw_jwt = json.dumps(
        {"raw": f"POST /graphql HTTP/1.1\r\nAuthorization: {raw_jwt}\r\nHost: dev.kernelworx.app\r\n"}
    )

    with zipfile.ZipFile(trace_path, "w") as writer:
        writer.writestr("0-trace.network", network_lines + "\n")
        writer.writestr("0-trace.trace", trace_lines + "\n")
        writer.writestr("resources/page@1-100.jpeg", b"\xff\xd8\xff\xe0fake-jpeg")
        writer.writestr("resources/custom-frame.png", b"\x89PNG\r\n\x1a\nfake-png")
        writer.writestr("resources/page@1-orphan.webp", b"RIFFfake-webp")
        writer.writestr("screencast/custom-100.jpeg", b"\xff\xd8\xff\xe0v9-jpeg")
        writer.writestr("screencast/orphan-200.jpeg", b"\xff\xd8\xff\xe0v9-orphan-jpeg")
        writer.writestr("screenshots/call@1-after.png", b"\x89PNG\r\n\x1a\nv9-shot")
        writer.writestr("resources/request.txt", raw_http)
        writer.writestr("resources/raw-jwt.txt", raw_jwt_http)
        writer.writestr("resources/escaped-jwt.json", escaped_raw_jwt)

    redactions = artifacts.redact_and_scan(tmp_path, passwords=[SENTINEL_PASSWORD], codes=[join_code])
    assert redactions > 0

    with zipfile.ZipFile(trace_path) as reader:
        names = set(reader.namelist())
        assert "resources/page@1-100.jpeg" not in names
        assert "resources/custom-frame.png" not in names
        assert "resources/page@1-orphan.webp" not in names
        assert "screencast/custom-100.jpeg" not in names
        assert "screencast/orphan-200.jpeg" not in names
        assert "screenshots/call@1-after.png" not in names
        assert "0-trace.trace" in names
        assert "0-trace.network" in names

        net_text = reader.read("0-trace.network").decode("utf-8")
        trace_text = reader.read("0-trace.trace").decode("utf-8")
        http_text = reader.read("resources/request.txt").decode("utf-8")
        raw_jwt_text = reader.read("resources/raw-jwt.txt").decode("utf-8")
        escaped_text = reader.read("resources/escaped-jwt.json").decode("utf-8")

    # Byte-length invariant preserved for NDJSON/text members.
    assert len(net_text) == len(network_lines + "\n")
    assert len(http_text) == len(raw_http)
    assert len(raw_jwt_text) == len(raw_jwt_http)
    assert len(escaped_text) == len(escaped_raw_jwt)

    for secret in (bearer_jwt, raw_jwt, proxy_token, inline_token, join_code):
        assert secret not in net_text
        assert secret not in trace_text
        assert secret not in http_text
        assert secret not in raw_jwt_text
        assert secret not in escaped_text
    assert "application/json" in net_text
    assert "context-options" in trace_text
    assert "screencast-frame" not in trace_text
    assert '"screenshot"' not in trace_text
    assert "Bearer REDACTED" in net_text
    assert "Bearer REDACTED" in http_text
    assert "Proxy-Authorization: REDACTED" in http_text
    assert "Authorization: REDACTED" in raw_jwt_text
    assert "Authorization: REDACTED" in escaped_text

    # Idempotent: a second pass finds nothing new to redact.
    assert artifacts.redact_and_scan(tmp_path, passwords=[SENTINEL_PASSWORD], codes=[join_code]) == 0


def test_code_in_binary_artifact_fails_the_run(tmp_path: Path) -> None:
    from tests.e2e.utils import show_sell_evidence as artifacts

    join_code = "ABCDEFGHIJKL1234"
    (tmp_path / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + join_code.encode("utf-8"))
    with pytest.raises(AssertionError, match="a code appears in shot.png"):
        artifacts.redact_and_scan(tmp_path, passwords=[SENTINEL_PASSWORD], codes=[join_code])

    (tmp_path / "shot.png").unlink()
    trace_path = tmp_path / "trace.zip"
    with zipfile.ZipFile(trace_path, "w") as writer:
        writer.writestr("resources/other.png", b"\x89PNG\r\n\x1a\n" + join_code.encode("utf-8"))
    with pytest.raises(AssertionError, match="a code appears in trace.zip:resources/other.png"):
        artifacts.redact_and_scan(tmp_path, passwords=[SENTINEL_PASSWORD], codes=[join_code])


def test_scan_zip_rejects_unmasked_headers_and_screencast_frames(tmp_path: Path) -> None:
    import json

    from tests.e2e.utils import show_sell_evidence as artifacts

    bearer_zip = tmp_path / "bearer.zip"
    with zipfile.ZipFile(bearer_zip, "w") as writer:
        writer.writestr("0-trace.network", json.dumps({"headers": [{"name": "authorization", "value": "Bearer abc"}]}))
    with pytest.raises(AssertionError, match="unmasked authorization header"):
        artifacts.scan_zip(bearer_zip, [])

    crlf_raw_zip = tmp_path / "crlf-raw.zip"
    with zipfile.ZipFile(crlf_raw_zip, "w") as writer:
        writer.writestr(
            "resources/req.txt",
            "POST /graphql HTTP/1.1\r\nAuthorization: eyJhbGciOiJIUzI1NiJ9.payload.sig\r\nHost: dev.kernelworx.app\r\n",
        )
    with pytest.raises(AssertionError, match="unmasked authorization header"):
        artifacts.scan_zip(crlf_raw_zip, [])

    escaped_raw_zip = tmp_path / "escaped-raw.zip"
    with zipfile.ZipFile(escaped_raw_zip, "w") as writer:
        writer.writestr(
            "0-trace.network",
            json.dumps({"raw": "POST /graphql HTTP/1.1\r\nAuthorization: eyJhbGciOiJIUzI1NiJ9.payload.sig\r\n"}),
        )
    with pytest.raises(AssertionError, match="unmasked authorization header"):
        artifacts.scan_zip(escaped_raw_zip, [])

    frame_zip = tmp_path / "frame.zip"
    with zipfile.ZipFile(frame_zip, "w") as writer:
        writer.writestr("resources/page@1-100.jpeg", b"\xff\xd8\xff\xe0fake-jpeg")
    with pytest.raises(AssertionError, match="screencast frame"):
        artifacts.scan_zip(frame_zip, [])

    v9_screencast_zip = tmp_path / "v9-screencast.zip"
    with zipfile.ZipFile(v9_screencast_zip, "w") as writer:
        writer.writestr("screencast/custom-100.jpeg", b"\xff\xd8\xff\xe0v9-jpeg")
    with pytest.raises(AssertionError, match="screencast frame"):
        artifacts.scan_zip(v9_screencast_zip, [])

    v9_screenshot_zip = tmp_path / "v9-screenshot.zip"
    with zipfile.ZipFile(v9_screenshot_zip, "w") as writer:
        writer.writestr("screenshots/call@1-after.png", b"\x89PNG\r\n\x1a\nv9-shot")
    with pytest.raises(AssertionError, match="screencast frame"):
        artifacts.scan_zip(v9_screenshot_zip, [])

    event_zip = tmp_path / "event.zip"
    with zipfile.ZipFile(event_zip, "w") as writer:
        writer.writestr("0-trace.trace", json.dumps({"type": "screencast-frame", "sha1": "page@1-100.jpeg"}) + "\n")
    with pytest.raises(AssertionError, match="screencast-frame event"):
        artifacts.scan_zip(event_zip, [])

    v9_event_zip = tmp_path / "v9-event.zip"
    with zipfile.ZipFile(v9_event_zip, "w") as writer:
        writer.writestr("0-trace.trace", json.dumps({"type": "screenshot", "file": "screenshots/call@1.png"}) + "\n")
    with pytest.raises(AssertionError, match="screencast-frame event"):
        artifacts.scan_zip(v9_event_zip, [])


def test_stage6_journey_sanitizes_evidence_in_finally() -> None:
    tree = _tree(E2E_DIR / "show_sell_stage6_journey.py")
    run_journey = _function(tree, "run_journey")
    finally_calls = [
        node
        for stmt in ast.walk(run_journey)
        if isinstance(stmt, ast.Try)
        for handler_body in stmt.finalbody
        for node in ast.walk(handler_body)
        if isinstance(node, ast.Call) and _call_names(node)[:1] == ["evidence_artifacts.redact_and_scan"]
    ]
    assert finally_calls, "run_journey must call evidence_artifacts.redact_and_scan in its finally block"
    kw_names = {kw.arg for kw in finally_calls[0].keywords}
    assert {"passwords", "codes"} <= kw_names, f"missing expected kwargs: {kw_names}"


def test_password_inside_authorization_header_still_fails(tmp_path: Path) -> None:
    from tests.e2e.utils import show_sell_evidence as artifacts

    trace_path = tmp_path / "trace.zip"
    with zipfile.ZipFile(trace_path, "w") as writer:
        writer.writestr("0-trace.network", f"Authorization: Bearer {SENTINEL_PASSWORD}")
    with pytest.raises(AssertionError, match="a password appears in trace.zip:0-trace.network"):
        artifacts.redact_and_scan(tmp_path, passwords=[SENTINEL_PASSWORD], codes=[])


def test_tracing_disables_unmasked_screencast_screenshots() -> None:
    for path in (
        E2E_DIR / "test_smoke_show_sell.py",
        E2E_DIR / "test_smoke_show_sell_stage2.py",
        E2E_DIR / "show_sell_stage6_journey.py",
    ):
        tree = _tree(path)
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and _call_names(node) == ["context.tracing.start"]
        ]
        assert calls, f"no context.tracing.start call in {path.name}"
        for call in calls:
            screenshots = next((kw.value for kw in call.keywords if kw.arg == "screenshots"), None)
            assert isinstance(screenshots, ast.Constant) and screenshots.value is False, (
                f"{path.name}:{call.lineno} must pass screenshots=False to context.tracing.start"
            )


def test_account_id_normalization_matches_the_grant_rows() -> None:
    from tests.e2e.utils import show_sell_evidence as artifacts

    assert (
        artifacts.bare_account_id("ACCOUNT#11111111-2222-3333-4444-555555555555")
        == "11111111-2222-3333-4444-555555555555"
    )
    assert artifacts.bare_account_id("11111111-2222-3333-4444-555555555555") == "11111111-2222-3333-4444-555555555555"


def test_profile_id_normalization_spans_both_spellings() -> None:
    import ast

    page_object = E2E_DIR / "pages" / "show_sell_page.py"
    tree = _tree(page_object)
    function = _function(tree, "profile_key")
    source = ast.unparse(function).replace("'", '"')
    assert 'removeprefix("PROFILE#")' in source, source


def test_reveal_assertions_need_a_persona_with_no_group() -> None:
    spec_source = _source(SPEC)
    assert "outside" in spec_source, "the harness has no persona outside the preview group"
    assert PREVIEW_GROUP in spec_source, "the harness no longer names the group the reveal retired"

    helper = E2E_DIR / "pages" / "show_sell_page.py"
    tree = _tree(helper)
    gate = _function(tree, "route_opens")
    arguments = [arg.arg for arg in gate.args.args]
    assert "control_test_id" in arguments, (
        "route_opens must probe the opened route's own control: probing one route for another route's "
        "control reports an unopened route for an account that was admitted"
    )


def test_harness_never_prints_a_credential() -> None:
    tree = _tree(SPEC)
    offenders: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = ".".join(_call_names(node)[-1:])
        if name.split(".")[-1] not in {"print", "write_text", "write_bytes", "writestr", "info", "warning", "error"}:
            continue
        for arg in ast.walk(node):
            if isinstance(arg, ast.Constant) and arg.value == SENTINEL_PASSWORD:
                offenders.append(f"{name} at line {node.lineno}")
            if isinstance(arg, ast.Subscript) and isinstance(arg.value, ast.Subscript):
                inner = arg.value.slice
                if (
                    isinstance(arg.slice, ast.Constant)
                    and arg.slice.value == "password"
                    and isinstance(inner, ast.Constant)
                ):
                    offenders.append(f"{name} at line {node.lineno}")
    assert not offenders, f"the spec hands a credential to output: {offenders}"


def test_harness_reads_the_graphql_shape_the_schema_declares() -> None:
    source = _source(GRAPHQL_MODULE) + _source(SPEC)
    for operation in (
        "query { listMyProfiles(limit: 100) { profiles { profileId sellerName } } }",
        "query { myUnits(page: {limit: 50}) { items { unitId } } }",
        "query { myUnits(page: {limit: 50}) { items { unitId unitType unitNumber city state displayName } } }",
        "query { getMyAccount { accountId } }",
    ):
        assert operation in source, f"the harness no longer sends {operation!r}"

    schema = (REPO_ROOT / "tofu" / "application" / "schema" / "schema.graphql").read_text(encoding="utf-8")
    assert "limit:" in _arguments_of(schema, "listMyProfiles"), "listMyProfiles no longer takes limit"
    assert "page: PageInput" in _arguments_of(schema, "myUnits"), "myUnits no longer takes page: PageInput"
    assert "page: PageInput" in _arguments_of(schema, "unitAdmins"), "unitAdmins takes page: PageInput"
    assert "unitAdmins(unitId: $unitId, page: {limit: 50})" in _source(GRAPHQL_MODULE), (
        "the harness's grant read must send page: PageInput, the shape the schema declares"
    )
    assert "page: PageInput" not in _arguments_of(schema, "listMyProfiles"), (
        "listMyProfiles takes limit, not page: PageInput — a query that sends the wrong shape fails at runtime"
    )


def _arguments_of(schema: str, field: str) -> str:
    marker = f"  {field}("
    assert marker in schema, f"the schema declares no {field}"
    opening = schema.index(marker) + len(marker) - 1
    depth = 0
    for index in range(opening, len(schema)):
        if schema[index] == "(":
            depth += 1
        elif schema[index] == ")":
            depth -= 1
            if depth == 0:
                return schema[opening + 1 : index]
    raise AssertionError(f"unbalanced arguments for {field}")


def test_identity_variables_are_documented_where_they_are_needed() -> None:
    readme = (E2E_DIR / "README.md").read_text(encoding="utf-8")
    for var in IDENTITY_VARS:
        assert var in readme, f"tests/e2e/README.md does not document {var}"
    assert "TEST_USER_POOL_CLIENT_ID" in readme
    assert "qa_fixture.py" in readme, "the runbook must point at the one fixture script"
    for var in ("TEST_QA_SHOW_SELL_BASE_URL", "E2E_BASE_URL"):
        assert var in readme, f"tests/e2e/README.md does not document {var}"
    assert "target_origin" in readme, "the runbook must say what publishes the origin"
    assert "lands with WORK-201" in readme, "the fixture script is not in this tree yet"

    adr = (REPO_ROOT / "docs" / "adr" / "0012-show-and-sell-catalog-boundary-and-qa-harness.md").read_text(
        encoding="utf-8"
    )
    assert "show-sell-preview" in adr
    assert PREVIEW_GROUP in adr


def test_read_after_write_is_polled_with_a_deadline() -> None:
    page_tree = _tree(E2E_DIR / "pages" / "show_sell_page.py")
    for waiter in (
        "wait_for_roster_row",
        "wait_for_roster_removal",
        "wait_for_campaign_status",
        "wait_for_admin_grant_gone",
    ):
        body = ast.unparse(_function(page_tree, waiter))
        assert "expect(" in body or "reload(" in body, f"{waiter} reads once instead of polling"
        assert "AssertionError" in body, f"{waiter} gives up without naming what it saw"

    spec_tree = _tree(SPEC)
    for waiter in ("_profile_id_for", "_roster_after_removal", "_await_grants_without"):
        body = ast.unparse(_function(spec_tree, waiter))
        assert "time.monotonic()" in body, f"{waiter} has no bounded deadline"
        assert "AssertionError" in body, f"{waiter} gives up without naming what it saw"


def test_the_unit_tenant_key_varies_per_run() -> None:
    spec = _source(SPEC)
    assert '"unit_number": _unit_number(data_id)' in spec
    assert "UNIT_NUMBER = " not in spec, "a fixed Unit number collides with a previous run's Unit"
    assert "_unit_for_key(" in spec, "a re-run must reuse the Unit its own DATA_ID created"


def test_graphql_error_shape_is_available_to_the_harness() -> None:
    from tests.e2e.utils import show_sell_graphql as api

    error: Any = api.GraphQLError("no", ["FORBIDDEN"], {"errors": [{"message": "no"}]})
    assert error.codes == ["FORBIDDEN"]
    assert error.payload["errors"][0]["message"] == "no"


def test_error_codes_are_read_from_every_place_the_resolver_puts_them() -> None:
    from tests.e2e.utils import show_sell_graphql as api

    cases = [
        ({"extensions": {"code": "FORBIDDEN"}}, "FORBIDDEN"),
        ({"extensions": {"errorCode": "NOT_FOUND"}}, "NOT_FOUND"),
        ({"errorType": "INVALID_INPUT", "errorInfo": {"errorCode": "INVALID_INPUT"}}, "INVALID_INPUT"),
        ({"extensions": {"errorType": "UNAUTHORIZED"}}, "UNAUTHORIZED"),
        ({}, ""),
    ]
    for error, expected in cases:
        summaries = api.error_summaries({"errors": [{"message": "no", **error}]})
        assert summaries == [{"message": "no", "code": expected}], f"{error} read as {summaries}"
