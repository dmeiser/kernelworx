import datetime
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
from collections.abc import Generator
from pathlib import Path
from typing import Any

import boto3
import pluggy
import pytest
from boto3.dynamodb.conditions import Attr, Key
from dotenv import load_dotenv
from playwright.sync_api import Browser, BrowserContext, Error, Page, expect

from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.share_page import SharePage
from tests.e2e.utils.auth import login_as_contributor, login_as_owner, login_as_readonly
from tests.e2e.utils.public_orders import setup_public_orders
from tests.e2e.utils.show_sell_lane_leases import LaneLeaseManager
from tests.e2e.utils.show_sell_lane_scheduler import (
    LaneSchedulerConfig,
)
from tests.e2e.utils.show_sell_lane_scheduler import (
    pytest_addoption as _scheduler_pytest_addoption,
)
from tests.e2e.utils.show_sell_lane_scheduler import (
    pytest_configure as _scheduler_pytest_configure,
)
from tests.e2e.utils.show_sell_session_cleanup import (
    CleanupAction,
    GlobalCleanupGate,
    run_global_cleanup,
)


def pytest_addoption(parser: pytest.Parser) -> None:
    _scheduler_pytest_addoption(parser)


def pytest_configure(config: pytest.Config) -> None:
    _scheduler_pytest_configure(config)


@pytest.fixture(scope="session")
def ss_lane_config(request: pytest.FixtureRequest) -> LaneSchedulerConfig:
    return getattr(request.config, "_ss_lane_config", LaneSchedulerConfig())


@pytest.fixture(scope="session")
def ss_lane_lease_manager(ss_lane_config: LaneSchedulerConfig) -> LaneLeaseManager | None:
    if not ss_lane_config.enabled:
        return None
    # Match lease pool capacity to provisioned pool lanes, not just active workers.
    return LaneLeaseManager(lane_count=ss_lane_config.pool_lane_count)


_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
load_dotenv(dotenv_path=_REPO_ROOT / ".env")


def _attach_console_log(page: Page, sink: list[str]) -> None:
    page.on("console", lambda msg: sink.append(f"[console:{msg.type}] {msg.text}"))
    page.on("pageerror", lambda exc: sink.append(f"[pageerror] {exc}"))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pluggy.Result[pytest.TestReport], None]:
    outcome: pluggy.Result[pytest.TestReport] = yield
    report = outcome.get_result()
    setattr(item, f"rep_{report.when}", report)


def _dump_console_log_on_failure(request: pytest.FixtureRequest, sink: list[str]) -> None:
    report = getattr(request.node, "rep_call", None)
    if report is not None and report.failed and sink:
        print("\n--- browser console (captured on failure) ---")
        for line in sink[-100:]:
            print(line)
        print("--- end browser console ---")


_VIDEO_DIR: Path = _REPO_ROOT / "test-results" / "video"

_VIDEO_SIZE: dict[str, int] = {"width": 1280, "height": 720}

_recorded_videos: list[Path] = []


def _new_context_args(pytestconfig: pytest.Config) -> dict[str, Any]:
    args: dict[str, Any] = {"ignore_https_errors": True}
    if pytestconfig.getoption("--video") in ("on", "retain-on-failure"):
        _VIDEO_DIR.mkdir(parents=True, exist_ok=True)
        args["record_video_dir"] = str(_VIDEO_DIR)
        args["record_video_size"] = dict(_VIDEO_SIZE)
    return args


def _close_recording(video_name: str, context: BrowserContext, page: Page) -> None:
    context.close()
    video = page.video
    if video is None:
        return
    try:
        source = Path(video.path())
    except Error:
        return
    target = _VIDEO_DIR / f"{video_name}.webm"
    target.parent.mkdir(parents=True, exist_ok=True)
    source.replace(target)
    _recorded_videos.append(target)


def _video_name_for(request: pytest.FixtureRequest) -> str:
    return re.sub(r"[^0-9A-Za-z_-]+", "-", request.node.name).strip("-") or "context"


def _collect_plugin_videos(pytestconfig: pytest.Config) -> None:
    output_dir = Path(pytestconfig.getoption("--output")).absolute()
    _VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    for folder in sorted(p for p in output_dir.iterdir() if p.is_dir()) if output_dir.is_dir() else []:
        for source in sorted(folder.glob("video*.webm")):
            suffix = "" if source.stem == "video" else f"-{source.stem.removeprefix('video-')}"
            target = _VIDEO_DIR / f"{folder.name}{suffix}.webm"
            shutil.copy2(source, target)
            _recorded_videos.append(target)


@pytest.fixture(scope="session", autouse=True)
def video_retention(pytestconfig: pytest.Config, request: pytest.FixtureRequest) -> Generator[None, None, None]:
    yield

    video_option = pytestconfig.getoption("--video")
    if video_option == "on":
        _collect_plugin_videos(pytestconfig)
    elif video_option == "retain-on-failure" and request.session.testsfailed == 0:
        for path in _recorded_videos:
            path.unlink(missing_ok=True)


_OWNER_ENSURE_PROFILE_NAME: str = "Test Scout"


def _run_typescript_cleanup() -> None:
    integration_dir = _REPO_ROOT / "tests" / "integration"
    result = subprocess.run(
        ["npm", "run", "cleanup"],
        cwd=integration_dir,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "TypeScript cleanup failed with exit code "
            f"{result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )


def _cleanup_unconfirmed_smoke_users(user_pool_id: str) -> None:
    region = os.getenv("TEST_REGION")
    next_token: str | None = None
    failures: list[str] = []
    while True:
        cmd = [
            "aws",
            "cognito-idp",
            "list-users",
            "--user-pool-id",
            user_pool_id,
            "--filter",
            'email ^= "smoke+"',
            "--max-items",
            "60",
            "--output",
            "json",
        ]
        if region:
            cmd.extend(["--region", region])
        if next_token:
            cmd.extend(["--starting-token", next_token])
        result = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "AWS_PAGER": ""},
        )
        if result.returncode != 0:
            raise RuntimeError(f"aws list-users failed: {result.stderr}")

        page = json.loads(result.stdout)
        for user in page.get("Users", []):
            delete_cmd = [
                "aws",
                "cognito-idp",
                "admin-delete-user",
                "--user-pool-id",
                user_pool_id,
                "--username",
                user["Username"],
                "--output",
                "json",
            ]
            if region:
                delete_cmd.extend(["--region", region])
            del_result = subprocess.run(
                delete_cmd,
                check=False,
                capture_output=True,
                text=True,
                timeout=120,
                env={**os.environ, "AWS_PAGER": ""},
            )
            if del_result.returncode != 0:
                stderr = del_result.stderr
                if stderr and "UserNotFoundException" in stderr:
                    continue
                failures.append(f"admin-delete-user failed for {user['Username']}: {stderr}")
            time.sleep(0.2)

        next_token = page.get("PaginationToken")
        if not next_token:
            break

    if failures:
        raise RuntimeError("aws admin-delete-user encountered failures:\n" + "\n".join(failures))


@pytest.fixture(scope="session")
def ensure_owner_profile(browser: Browser, pytestconfig: pytest.Config) -> Generator[str, None, None]:
    context: BrowserContext = browser.new_context(**_new_context_args(pytestconfig))
    page: Page = context.new_page()
    try:
        login_as_owner(page)
        dashboard = DashboardPage(page)
        dashboard.goto()
        dashboard.wait_for_loading()

        try:
            dashboard.wait_for_profiles_loaded(timeout=10_000)
        except Error, AssertionError:
            pass

        names = dashboard.get_owned_profile_names()
        if not names:
            dashboard._create_scout_button().click()
            dialog = page.get_by_role("dialog")
            page.get_by_label("Scout Name").fill(_OWNER_ENSURE_PROFILE_NAME)
            page.get_by_role("button", name="Create Scout").click()
            expect(dialog).to_be_hidden(timeout=15_000)
            dashboard.wait_for_loading()
            for _ in range(10):
                names = dashboard.get_owned_profile_names()
                if names:
                    break
                page.wait_for_timeout(1_000)
            assert names, "Profile creation failed — no owned profile visible after Create Scout"

        yield names[0]
    finally:
        _close_recording("ensure_owner_profile", context, page)


_OWNER_ENSURE_CATALOG_NAME: str = "Smoke Test Catalog"


@pytest.fixture(scope="session")
def ensure_owner_catalog(browser: Browser, pytestconfig: pytest.Config) -> Generator[None, None, None]:
    context: BrowserContext = browser.new_context(**_new_context_args(pytestconfig))
    page: Page = context.new_page()
    try:
        login_as_owner(page)
        catalogs = CatalogsPage(page)
        catalogs.goto()
        catalogs.switch_to_my_catalogs()
        any_accessible = catalogs.has_any_catalogs()
        if not any_accessible:
            catalogs.switch_to_managed_catalogs()
            any_accessible = catalogs.has_any_catalogs()

        if not any_accessible:
            catalogs.switch_to_my_catalogs()
            catalogs.create_catalog(
                _OWNER_ENSURE_CATALOG_NAME,
                [{"productName": "Smoke Test Popcorn", "price": 10.0}],
            )

        yield
    finally:
        _close_recording("ensure_owner_catalog", context, page)


@pytest.fixture(scope="session")
def ensure_managed_catalog() -> Generator[None, None, None]:
    table_name = os.getenv("CATALOGS_TABLE_NAME", "kernelworx-catalogs-ue1-dev")
    if "-prod" in table_name or table_name.endswith("-dev"):
        yield
        return

    canonical_products = [
        {
            "productId": "PRODUCT#e2e-managed-1",
            "productName": "E2E Managed Popcorn",
            "price": 15,
            "sortOrder": 1,
        }
    ]

    try:
        region = os.getenv("AWS_REGION", "us-east-1")
        dynamodb = boto3.resource("dynamodb", region_name=region)
        table = dynamodb.Table(table_name)

        response = table.query(
            IndexName="isPublic-createdAt-index",
            KeyConditionExpression=Key("isPublicStr").eq("true"),
            FilterExpression=Attr("catalogType").eq("ADMIN_MANAGED")
            & (Attr("isDeleted").not_exists() | Attr("isDeleted").eq(False)),
            ProjectionExpression="catalogId",
        )
        existing_ids = [item["catalogId"] for item in response.get("Items", [])]

        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        for catalog_id in existing_ids:
            table.update_item(
                Key={"catalogId": catalog_id},
                UpdateExpression="SET products = :products, updatedAt = :now",
                ExpressionAttributeValues={":products": canonical_products, ":now": now},
            )

        if not existing_ids:
            catalog_id = f"CATALOG#e2e-managed-smoke-{int(time.time())}"
            table.put_item(
                Item={
                    "catalogId": catalog_id,
                    "catalogName": "E2E Managed Smoke Catalog",
                    "catalogType": "ADMIN_MANAGED",
                    "isPublic": True,
                    "isPublicStr": "true",
                    "products": canonical_products,
                    "createdAt": now,
                    "updatedAt": now,
                }
            )
    except Exception as exc:
        raise RuntimeError(f"Failed to ensure ADMIN_MANAGED catalog exists in {table_name}: {exc}") from exc

    yield


@pytest.fixture(scope="session")
def ensure_readonly_share(browser: Browser, pytestconfig: pytest.Config) -> Generator[None, None, None]:
    readonly_email: str = os.getenv("TEST_READONLY_EMAIL", "")

    owner_context: BrowserContext = browser.new_context(**_new_context_args(pytestconfig))
    readonly_context: BrowserContext = browser.new_context(**_new_context_args(pytestconfig))
    owner_page_: Page = owner_context.new_page()
    readonly_page_: Page = readonly_context.new_page()

    profile_id_for_teardown: str = ""

    try:
        login_as_owner(owner_page_)
        dashboard = DashboardPage(owner_page_)
        dashboard.goto()
        dashboard.wait_for_loading()
        dashboard.wait_for_profiles_loaded()
        profiles = dashboard.get_profile_names()
        assert profiles, "Owner must have at least one profile before setting up readonly share"

        dashboard.click_profile(profiles[0])
        match = re.search(r"/scouts/([^/]+)/campaigns", owner_page_.url)
        assert match, f"Expected /scouts/{{id}}/campaigns URL after profile click; got: {owner_page_.url}"
        profile_id = urllib.parse.unquote(match.group(1))
        profile_id_for_teardown = profile_id

        share_page = SharePage(owner_page_)
        share_page.goto(profile_id)

        if not share_page.has_shared_access(readonly_email):
            share_page.create_invite("READ")
            invite_code = share_page.get_invite_link()
            assert invite_code, "Failed to generate READ invite code for readonly user"

            login_as_readonly(readonly_page_)
            readonly_share_page = SharePage(readonly_page_)
            readonly_share_page.accept_invite(invite_code)

        yield

    finally:
        if profile_id_for_teardown:
            try:
                share_page2 = SharePage(owner_page_)
                share_page2.goto(profile_id_for_teardown)
                if share_page2.has_shared_access(readonly_email):
                    share_page2.revoke_access(readonly_email)
            except Error, AssertionError:
                pass
        _close_recording("ensure_readonly_share_readonly", readonly_context, readonly_page_)
        _close_recording("ensure_readonly_share_owner", owner_context, owner_page_)


@pytest.fixture(scope="session")
def public_orders_setup(browser: Browser, ensure_owner_catalog: None) -> dict[str, str]:
    return setup_public_orders(browser)


@pytest.fixture(scope="function")
def owner_page(page: Page, request: pytest.FixtureRequest) -> Generator[Page, None, None]:
    console_log: list[str] = []
    _attach_console_log(page, console_log)
    try:
        login_as_owner(page)
        yield page
    finally:
        _dump_console_log_on_failure(request, console_log)


@pytest.fixture(scope="function")
def contributor_page(page: Page, request: pytest.FixtureRequest) -> Generator[Page, None, None]:
    console_log: list[str] = []
    _attach_console_log(page, console_log)
    try:
        login_as_contributor(page)
        yield page
    finally:
        _dump_console_log_on_failure(request, console_log)


@pytest.fixture(scope="function")
def readonly_page(page: Page, request: pytest.FixtureRequest) -> Generator[Page, None, None]:
    console_log: list[str] = []
    _attach_console_log(page, console_log)
    try:
        login_as_readonly(page)
        yield page
    finally:
        _dump_console_log_on_failure(request, console_log)


@pytest.fixture(scope="session")
def global_cleanup_gate(request: pytest.FixtureRequest) -> GlobalCleanupGate:
    return GlobalCleanupGate(request.session.items)


def _global_cleanup_actions(phase: str) -> tuple[CleanupAction, ...]:
    """The global cleanup steps for one phase, in the order they always ran.

    The signup sweep only exists when a user pool is configured — exactly the
    condition the pre-bypass fixtures checked inline. Every action's failure
    is routed through the shared strict-mode policy (``handle_cleanup_error``)
    rather than a narrow exception tuple: a cleanup error of any kind is a
    warning in a normal run and fatal in strict CI, as the policy intends.
    """
    actions: list[CleanupAction] = [
        CleanupAction(
            name="typescript-cleanup",
            message=f"E2E {phase}-suite TypeScript cleanup failed (AWS credentials or Node.js runtime may be unavailable)",
            run=_run_typescript_cleanup,
        )
    ]
    user_pool_id = os.getenv("TEST_USER_POOL_ID")
    if user_pool_id:
        actions.append(
            CleanupAction(
                name="signup-cleanup",
                message=f"E2E {phase}-suite signup cleanup failed (AWS credentials may be unavailable)",
                run=lambda: _cleanup_unconfirmed_smoke_users(user_pool_id),
            )
        )
    return tuple(actions)


@pytest.fixture(scope="session", autouse=True)
def global_setup(global_cleanup_gate: GlobalCleanupGate) -> Generator[None, None, None]:
    # A marked lane-aware suite opts out of the global sweep: it removes what
    # it wrote through its own scenario-scoped cleanup, and the global sweep
    # would delete other lanes' in-flight rows.
    if global_cleanup_gate.should_run_global_cleanup():
        run_global_cleanup(_global_cleanup_actions("pre"), gate=global_cleanup_gate)
    yield


@pytest.fixture(scope="session", autouse=True)
def global_cleanup(global_cleanup_gate: GlobalCleanupGate) -> Generator[None, None, None]:
    # Post-suite cleanup runs after the tests, as the legacy fixture did:
    # yield first, or the "post" sweep would run during setup and nothing
    # would clean the rows the tests wrote.
    yield
    if global_cleanup_gate.should_run_global_cleanup():
        run_global_cleanup(_global_cleanup_actions("post"), gate=global_cleanup_gate)
