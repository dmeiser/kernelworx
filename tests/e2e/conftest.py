# cspell:ignore appbar
"""pytest configuration and fixtures for e2e smoke tests.

Test users are pre-created in the dev Cognito User Pool via
scripts/create-test-users.sh. Credentials are loaded from the .env file at the
repository root.

Cleanup policy
--------------
After the full test suite completes, all DynamoDB records created by test users
are deleted by ``global_cleanup`` — via the TypeScript integration cleanup on
AWS environments, or via partition-key Python queries against loopback Floci.
Persistent Cognito test users and Account records are intentionally preserved so
the same accounts can be reused across multiple runs; throwaway ``smoke+``
signup users are deleted in any confirmation state.

Fixture hierarchy
-----------------
pytest-playwright already provides:
  page            (function scope) – fresh BrowserContext + Page per test
  browser         (session scope)  – single browser process for the session
  playwright      (session scope)  – Playwright API entry point

This conftest adds:
  owner_page           (function scope) – authenticated Page for the owner role
  contributor_page     (function scope) – authenticated Page for the contributor role
  readonly_page        (function scope) – authenticated Page for the read-only role
  ensure_owner_profile (session scope)  – guarantee owner has an owned seller profile
  ensure_owner_catalog (session scope)  – guarantee owner can access at least one catalog
  ensure_managed_catalog (session scope) – guarantee an ADMIN_MANAGED catalog exists
    global_cleanup     (session scope, autouse) – post-suite TypeScript cleanup
"""

import datetime
import json
import os
import re
import subprocess
import time
import urllib.parse
import warnings
from collections.abc import Generator
from pathlib import Path
from typing import Any

import boto3
import pluggy
import pytest
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError
from dotenv import load_dotenv
from playwright.sync_api import Browser, BrowserContext, Page, expect

from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.share_page import SharePage
from tests.e2e.utils.auth import login, login_as_contributor, login_as_owner, login_as_readonly
from tests.e2e.utils.public_orders import setup_public_orders

# ---------------------------------------------------------------------------
# Environment setup
# ---------------------------------------------------------------------------

# Load .env from repo root (three directories above this conftest.py:
#   /repo/tests/e2e/conftest.py  →  /repo/.env)
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
load_dotenv(dotenv_path=_REPO_ROOT / ".env")

# ---------------------------------------------------------------------------
# Browser console capture
#
# The ephemeral e2e runs have no Playwright trace/video artifacts, so a page
# that fails to render gives no browser-side evidence. These helpers collect
# console messages and uncaught page errors for the lifetime of a page and
# dump them into the pytest output only when the test that used the page
# failed.
# ---------------------------------------------------------------------------


def _attach_console_log(page: Page, sink: list[str]) -> None:
    """Record console messages and uncaught errors on *page* into *sink*."""
    page.on("console", lambda msg: sink.append(f"[console:{msg.type}] {msg.text}"))
    page.on("pageerror", lambda exc: sink.append(f"[pageerror] {exc}"))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pluggy.Result[pytest.TestReport], None]:
    """Attach the call-phase report to the item so fixtures can see failures."""
    # The makereport hook's result IS the TestReport (pytest uses the wrapper
    # chain's outcome object for it), hence the report in the Result type.
    outcome: pluggy.Result[pytest.TestReport] = yield
    report = outcome.get_result()
    setattr(item, f"rep_{report.when}", report)


def _dump_console_log_on_failure(request: pytest.FixtureRequest, sink: list[str]) -> None:
    """Print the captured browser log when the test using this fixture failed."""
    report = getattr(request.node, "rep_call", None)
    if report is not None and report.failed and sink:
        print("\n--- browser console (captured on failure) ---")
        for line in sink[-100:]:
            print(line)
        print("--- end browser console ---")


#: Seller name used when ``ensure_owner_profile`` must create a profile from scratch.
_OWNER_ENSURE_PROFILE_NAME: str = "Test Scout"


def _handle_cleanup_error(message: str, exc: Exception) -> None:
    """Warn or fail on cleanup errors based on ``E2E_FAIL_ON_CLEANUP_ERROR``.

    When set to truthy values (1/true/yes), cleanup errors raise to fail the run.
    Otherwise, errors are downgraded to warnings to keep local dev ergonomics.
    """
    strict = os.getenv("E2E_FAIL_ON_CLEANUP_ERROR", "").lower() in ("1", "true", "yes")
    formatted = f"{message}: {exc}"
    if strict:
        raise RuntimeError(formatted) from exc
    warnings.warn(formatted, stacklevel=2)


_LOOPBACK_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
_KNOWN_USER_EMAIL_ENV_KEYS: tuple[str, ...] = (
    "TEST_OWNER_EMAIL",
    "TEST_CONTRIBUTOR_EMAIL",
    "TEST_READONLY_EMAIL",
    "TEST_SMOKE_EMAIL",
)


def _is_loopback_endpoint(url: str | None) -> bool:
    if not url:
        return False
    candidate = url if "://" in url else f"http://{url}"
    hostname = (urllib.parse.urlparse(candidate).hostname or "").lower()
    return hostname in _LOOPBACK_HOSTS


def _loopback_aws_endpoint() -> str | None:
    endpoint = os.getenv("AWS_ENDPOINT_URL", "").strip()
    return endpoint if _is_loopback_endpoint(endpoint) else None


def _boto3_endpoint_kwargs() -> dict[str, str]:
    endpoint = _loopback_aws_endpoint()
    if not endpoint:
        return {}
    return {
        "endpoint_url": endpoint,
        "aws_access_key_id": "test",
        "aws_secret_access_key": "test",
    }


def _aws_cli_endpoint_args() -> list[str]:
    endpoint = _loopback_aws_endpoint()
    return ["--endpoint-url", endpoint] if endpoint else []


def _aws_cli_env() -> dict[str, str] | None:
    if not _loopback_aws_endpoint():
        return None
    env = dict(os.environ)
    env.setdefault("AWS_ACCESS_KEY_ID", "test")
    env.setdefault("AWS_SECRET_ACCESS_KEY", "test")
    return env


def _cleanup_table_name(logical_name: str) -> str:
    dashed = logical_name.replace("_", "-")
    explicit = os.getenv(f"{logical_name.upper()}_TABLE_NAME", "").strip()
    if explicit:
        return explicit
    catalogs_table = os.getenv("CATALOGS_TABLE_NAME", "").strip()
    if "-catalogs-" in catalogs_table:
        return catalogs_table.replace("-catalogs-", f"-{dashed}-", 1)
    return f"kernelworx-{dashed}-ue1-floci"


def _query_partition(table: Any, **query_kwargs: Any) -> Generator[dict[str, Any], None, None]:
    last_key: dict[str, Any] | None = None
    while True:
        if last_key is not None:
            query_kwargs["ExclusiveStartKey"] = last_key
        response = table.query(**query_kwargs)
        yield from response.get("Items", [])
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return


def _delete_s3_prefix(s3_client: Any, bucket: str, prefix: str) -> None:
    token: str | None = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        try:
            resp = s3_client.list_objects_v2(**kwargs)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "NoSuchBucket":
                return
            raise
        for obj in resp.get("Contents", []):
            s3_client.delete_object(Bucket=bucket, Key=obj["Key"])
        if not resp.get("IsTruncated"):
            return
        token = resp.get("NextContinuationToken")
        if not token:
            return


def _delete_unit_campaign_tree(uc_id: str, fallback_join_code: str, units: Any, ledger: Any) -> None:
    join_codes: set[str] = {fallback_join_code} if fallback_join_code else set()
    uc_meta = units.get_item(Key={"pk": uc_id, "sk": "METADATA"}).get("Item")
    if uc_meta and uc_meta.get("joinCode"):
        join_codes.add(str(uc_meta["joinCode"]))
    for join_code in join_codes:
        units.delete_item(Key={"pk": f"JOIN#{join_code}", "sk": "POINTER"})
    for uc_item in _query_partition(units, KeyConditionExpression=Key("pk").eq(uc_id)):
        if str(uc_item["sk"]).startswith("MEMBER#") and uc_item.get("campaignId"):
            units.delete_item(Key={"pk": f"CAMPAIGN_JOIN#{uc_item['campaignId']}", "sk": "GUARD"})
        units.delete_item(Key={"pk": uc_item["pk"], "sk": uc_item["sk"]})
    for row in _query_partition(ledger, KeyConditionExpression=Key("pk").eq(uc_id)):
        ledger.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})


def _delete_unit_tree(unit_id: str, units: Any, ledger: Any, s3_client: Any, exports_bucket: str) -> None:
    for item in _query_partition(units, KeyConditionExpression=Key("pk").eq(unit_id)):
        sk = str(item["sk"])
        if sk.startswith("INVITE#") and item.get("inviteCode"):
            units.delete_item(Key={"pk": f"INVITE#{item['inviteCode']}", "sk": "POINTER"})
        elif sk.startswith("CAMPAIGN#") and item.get("unitCampaignId"):
            _delete_unit_campaign_tree(str(item["unitCampaignId"]), str(item.get("joinCode") or ""), units, ledger)
        units.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
    if s3_client is not None and exports_bucket:
        _delete_s3_prefix(s3_client, exports_bucket, f"payment-qr-codes/units/{unit_id.removeprefix('UNIT#')}/")


def _delete_profile_unit_dependents(profile_id: str, units: Any, ledger: Any) -> None:
    for member in _query_partition(
        units,
        IndexName="profileId-unitCampaignId-index",
        KeyConditionExpression=Key("profileId").eq(profile_id),
    ):
        if member.get("campaignId"):
            units.delete_item(Key={"pk": f"CAMPAIGN_JOIN#{member['campaignId']}", "sk": "GUARD"})
        units.delete_item(Key={"pk": member["pk"], "sk": member["sk"]})
    for row in _query_partition(
        ledger,
        IndexName="profileId-sk-index",
        KeyConditionExpression=Key("profileId").eq(profile_id),
    ):
        ledger.delete_item(Key={"pk": row["pk"], "sk": row["sk"]})


def _delete_profile_dependents(
    profile_id: str,
    shares: Any,
    invites: Any,
    campaigns: Any,
    orders: Any,
    units: Any,
) -> None:
    for share in _query_partition(shares, KeyConditionExpression=Key("profileId").eq(profile_id)):
        shares.delete_item(Key={"profileId": share["profileId"], "targetAccountId": share["targetAccountId"]})

    for invite in _query_partition(
        invites,
        IndexName="profileId-index",
        KeyConditionExpression=Key("profileId").eq(profile_id),
    ):
        invites.delete_item(Key={"inviteCode": invite["inviteCode"]})

    for campaign in _query_partition(campaigns, KeyConditionExpression=Key("profileId").eq(profile_id)):
        campaign_id = campaign["campaignId"]
        units.delete_item(Key={"pk": f"CAMPAIGN_JOIN#{campaign_id}", "sk": "GUARD"})
        for order in _query_partition(orders, KeyConditionExpression=Key("campaignId").eq(campaign_id)):
            orders.delete_item(Key={"campaignId": order["campaignId"], "orderId": order["orderId"]})
        campaigns.delete_item(Key={"profileId": campaign["profileId"], "campaignId": campaign_id})


def _revoke_shared_unit_admin_grant(units: Any, unit_id: str, account_id: str) -> None:
    client = units.meta.client
    try:
        client.transact_write_items(
            TransactItems=[
                {
                    "Delete": {
                        "TableName": units.name,
                        "Key": {"pk": {"S": unit_id}, "sk": {"S": f"GRANT#{account_id}"}},
                        "ConditionExpression": "attribute_exists(pk)",
                    }
                },
                {
                    "Update": {
                        "TableName": units.name,
                        "Key": {"pk": {"S": unit_id}, "sk": {"S": "METADATA"}},
                        "UpdateExpression": "SET adminCount = adminCount - :one, version = version + :one",
                        "ConditionExpression": "adminCount > :one",
                        "ExpressionAttributeValues": {":one": {"N": "1"}},
                    }
                },
            ]
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        grant = units.get_item(Key={"pk": unit_id, "sk": f"GRANT#{account_id}"}, ConsistentRead=True).get("Item")
        if grant is not None:
            raise RuntimeError(f"Could not revoke admin grant for {account_id} on shared unit {unit_id}") from exc


def _cleanup_aws_table_name(logical_name: str) -> str:
    explicit = os.getenv(f"{logical_name.upper()}_TABLE_NAME", "").strip()
    if explicit:
        return explicit
    region = os.getenv("AWS_REGION") or os.getenv("TEST_REGION") or "us-east-1"
    region_abbrev = "".join(part[0] for part in region.split("-") if part)
    base_url = os.getenv("E2E_BASE_URL", "https://dev.kernelworx.app")
    host = (urllib.parse.urlparse(base_url).hostname or "").lower()
    if host in ("kernelworx.app", "www.kernelworx.app"):
        environment = "prod"
    elif not host or host == "localhost" or host.endswith(".localhost"):
        environment = "dev"
    else:
        environment = host.split(".")[0]
    dashed = logical_name.replace("_", "-")
    return f"kernelworx-{dashed}-{region_abbrev}-{environment}"


def _cleanup_units_for_accounts(
    account_ids: set[str],
    units: Any,
    ledger: Any,
    throttles: Any,
    s3_client: Any,
    exports_bucket: str,
) -> None:
    utc_hour = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H")
    unit_ids: set[str] = set()
    for account_id in account_ids:
        for grant in _query_partition(
            units,
            IndexName="accountId-unitId-index",
            KeyConditionExpression=Key("accountId").eq(account_id),
        ):
            if grant.get("unitId"):
                unit_ids.add(str(grant["unitId"]))
    for unit_id in unit_ids:
        meta = units.get_item(Key={"pk": unit_id, "sk": "METADATA"}).get("Item") or {}
        if meta.get("createdByAccountId") in account_ids:
            _delete_unit_tree(unit_id, units, ledger, s3_client, exports_bucket)
        else:
            for account_id in account_ids:
                _revoke_shared_unit_admin_grant(units, unit_id, account_id)
    for account_id in account_ids:
        throttles.delete_item(Key={"key": f"UNIT_INVITE_REDEMPTION#{account_id}#WINDOW#{utc_hour}"})


def _resolve_cleanup_account_ids(accounts: Any) -> set[str]:
    emails = [email for key in _KNOWN_USER_EMAIL_ENV_KEYS if (email := os.getenv(key, "").strip())]
    account_ids: set[str] = set()
    for email in emails:
        for item in _query_partition(
            accounts,
            IndexName="email-index",
            KeyConditionExpression=Key("email").eq(email),
        ):
            if item.get("accountId"):
                account_ids.add(item["accountId"])
    return account_ids


def _run_units_python_cleanup() -> None:
    region = os.getenv("AWS_REGION") or os.getenv("TEST_REGION") or "us-east-1"
    endpoint_kwargs = _boto3_endpoint_kwargs()
    dynamodb = boto3.resource("dynamodb", region_name=region, **endpoint_kwargs)
    accounts = dynamodb.Table(_cleanup_aws_table_name("accounts"))
    profiles = dynamodb.Table(_cleanup_aws_table_name("profiles"))
    units = dynamodb.Table(_cleanup_aws_table_name("units"))
    ledger = dynamodb.Table(_cleanup_aws_table_name("unit_campaign_ledger"))
    throttles = dynamodb.Table(_cleanup_aws_table_name("public_order_throttles"))
    exports_bucket = os.getenv("EXPORTS_BUCKET", "").strip()
    s3_client = boto3.client("s3", region_name=region, **endpoint_kwargs) if exports_bucket else None
    try:
        account_ids = _resolve_cleanup_account_ids(accounts)
        _cleanup_units_for_accounts(account_ids, units, ledger, throttles, s3_client, exports_bucket)
        for account_id in account_ids:
            for profile in _query_partition(profiles, KeyConditionExpression=Key("ownerAccountId").eq(account_id)):
                _delete_profile_unit_dependents(profile["profileId"], units, ledger)
    except Exception as exc:
        _handle_cleanup_error("Unit cleanup failed", exc)


def _run_floci_python_cleanup() -> None:
    # Floci cleanup must stay O(partition size): scans over shared local tables
    # are slow and can touch records owned by other local suites.
    region = os.getenv("AWS_REGION") or os.getenv("TEST_REGION") or "us-east-1"
    endpoint_kwargs = _boto3_endpoint_kwargs()
    dynamodb = boto3.resource("dynamodb", region_name=region, **endpoint_kwargs)
    accounts = dynamodb.Table(_cleanup_table_name("accounts"))
    profiles = dynamodb.Table(_cleanup_table_name("profiles"))
    campaigns = dynamodb.Table(_cleanup_table_name("campaigns"))
    catalogs = dynamodb.Table(_cleanup_table_name("catalogs"))
    orders = dynamodb.Table(_cleanup_table_name("orders"))
    shares = dynamodb.Table(_cleanup_table_name("shares"))
    invites = dynamodb.Table(_cleanup_table_name("invites"))
    units = dynamodb.Table(_cleanup_table_name("units"))
    ledger = dynamodb.Table(_cleanup_table_name("unit_campaign_ledger"))
    throttles = dynamodb.Table(_cleanup_table_name("public_order_throttles"))
    exports_bucket = os.getenv("EXPORTS_BUCKET", "").strip()
    s3_client = boto3.client("s3", region_name=region, **endpoint_kwargs) if exports_bucket else None

    account_ids = _resolve_cleanup_account_ids(accounts)
    _cleanup_units_for_accounts(account_ids, units, ledger, throttles, s3_client, exports_bucket)

    for account_id in account_ids:
        for share in _query_partition(
            shares,
            IndexName="targetAccountId-index",
            KeyConditionExpression=Key("targetAccountId").eq(account_id),
        ):
            shares.delete_item(Key={"profileId": share["profileId"], "targetAccountId": share["targetAccountId"]})

        account_item = accounts.get_item(Key={"accountId": account_id}).get("Item")
        if account_item is not None:
            prefs = dict(account_item.get("preferences") or {})
            prefs["paymentMethods"] = []
            accounts.update_item(
                Key={"accountId": account_id},
                UpdateExpression="SET preferences = :prefs",
                ExpressionAttributeValues={":prefs": prefs},
            )

        for profile in _query_partition(profiles, KeyConditionExpression=Key("ownerAccountId").eq(account_id)):
            _delete_profile_unit_dependents(profile["profileId"], units, ledger)
            _delete_profile_dependents(profile["profileId"], shares, invites, campaigns, orders, units)
            profiles.delete_item(Key={"ownerAccountId": profile["ownerAccountId"], "profileId": profile["profileId"]})

    for flag in ("true", "false"):
        for item in _query_partition(
            catalogs,
            IndexName="isPublic-createdAt-index",
            KeyConditionExpression=Key("isPublicStr").eq(flag),
        ):
            catalog_id = str(item.get("catalogId", ""))
            catalog_name = str(item.get("catalogName", ""))
            owner_id = str(item.get("ownerAccountId", ""))
            if catalog_id and (
                owner_id in account_ids
                or catalog_id.startswith("CATALOG#e2e-managed-smoke-")
                or catalog_name.startswith("E2E ")
            ):
                catalogs.delete_item(Key={"catalogId": catalog_id})


def _run_data_cleanup() -> None:
    if _loopback_aws_endpoint():
        _run_floci_python_cleanup()
    else:
        _run_units_python_cleanup()
        _run_typescript_cleanup()


def _run_typescript_cleanup() -> None:
    """Run canonical TypeScript cleanup from ``tests/integration``.

    Raises:
        RuntimeError: If the cleanup command fails.
    """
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
    """Delete smoke+ Cognito users regardless of confirmation state.

    Confirmed ``smoke+`` users are deleted too: throwaway signup users are
    not reliably UNCONFIRMED (an opted-in native signup may be completed
    out-of-band, and interrupted runs leave users behind), so leaving
    only-UNCONFIRMED filtering in place would leak a CONFIRMED user (plus
    its Account row) per run.

    Uses the AWS CLI instead of boto3 so credentials obtained via ``aws login``
    (e.g., AWS IAM Identity Center / SSO plugins) are picked up through the
    standard CLI provider chain.

    Individual delete failures are collected and reported at the end so one
    throttled or already-deleted user does not abort the entire cleanup pass.
    """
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
            "--no-cli-pager",
        ]
        if region:
            cmd.extend(["--region", region])
        cmd.extend(_aws_cli_endpoint_args())
        if next_token:
            cmd.extend(["--starting-token", next_token])
        result = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=120, env=_aws_cli_env())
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
                "--no-cli-pager",
            ]
            if region:
                delete_cmd.extend(["--region", region])
            delete_cmd.extend(_aws_cli_endpoint_args())
            del_result = subprocess.run(
                delete_cmd, check=False, capture_output=True, text=True, timeout=120, env=_aws_cli_env()
            )
            if del_result.returncode != 0:
                stderr = del_result.stderr
                # An already-deleted user between list and delete is benign in
                # concurrent runs; report every other failure at the end.
                if stderr and "UserNotFoundException" in stderr:
                    continue
                failures.append(f"admin-delete-user failed for {user['Username']}: {stderr}")
            # Small delay to avoid Cognito API throttling on rapid deletes.
            time.sleep(0.2)

        next_token = page.get("PaginationToken")
        if not next_token:
            break

    if failures:
        raise RuntimeError("aws admin-delete-user encountered failures:\n" + "\n".join(failures))


# ---------------------------------------------------------------------------
# Authenticated page fixtures
# Each fixture depends on pytest-playwright's function-scoped ``page``
# fixture, which provides a clean BrowserContext per test (cleared cookies,
# storage, etc.) — no explicit logout is needed between tests.
# ---------------------------------------------------------------------------


def _base_url() -> str:
    return os.getenv("E2E_BASE_URL", "https://localhost:5173").rstrip("/")


@pytest.fixture(scope="session")
def _owner_storage_state(browser: Browser) -> dict[str, Any]:
    context: BrowserContext = browser.new_context(ignore_https_errors=True)
    try:
        page: Page = context.new_page()
        login_as_owner(page)
        return {"state": dict(context.storage_state())}
    finally:
        context.close()


def _new_owner_context(browser: Browser, state_box: dict[str, Any]) -> tuple[BrowserContext, Page]:
    context: BrowserContext = browser.new_context(storage_state=state_box["state"], ignore_https_errors=True)
    page: Page = context.new_page()
    page.goto(f"{_base_url()}/home")
    appbar = page.locator("header.kw-appbar")
    login_form = page.locator('kw-auth-form[data-mode="login"]')
    expect(appbar.or_(login_form)).to_be_visible(timeout=15_000)
    if "/login" in page.url:
        login_as_owner(page)
        state_box["state"] = dict(context.storage_state())
    return context, page


@pytest.fixture(scope="session")
def ensure_owner_profile(browser: Browser, _owner_storage_state: dict[str, Any]) -> Generator[str, None, None]:
    """Ensure the owner test user has at least one **owned** seller profile.

    Checks only the *Scouts I Own* section of the ``/scouts`` dashboard —
    profiles shared with the owner (possibly READ-only, e.g. transferred by
    ``test_smoke_admin_user_data.py``) do not count, because campaign/order
    tests need edit permission on the profile.

    If the owner has no owned profile, this fixture clicks *Create Scout*,
    fills the *Scout Name* field with :data:`_OWNER_ENSURE_PROFILE_NAME`, and
    submits the dialog.  This prevents every campaign/order/sharing test from
    failing on an environment where the owner only sees shared profiles.

    Scope
    -----
    ``session`` — the check and optional creation run only once per pytest
    session.  The created profile persists in DynamoDB and is reused on
    subsequent runs until ``global_cleanup`` (or manual deletion) removes it.

    autouse
    -------
    ``False`` — tests opt in by declaring ``ensure_owner_profile`` as a
    parameter.  Only tests that actually need a profile need this fixture.

    Yields:
        The seller name of a verified-owned profile on the owner dashboard.
    """
    context, page = _new_owner_context(browser, _owner_storage_state)
    try:
        dashboard = DashboardPage(page)
        dashboard.goto()
        dashboard.wait_for_loading()

        # Wait for the dashboard to finish loading, including brief
        # eventual-consistency retries when the empty state is visible.
        try:
            dashboard.wait_for_profiles_loaded(timeout=10_000)
        except Exception:  # noqa: BLE001 – no profiles yet; handled below
            pass

        names = dashboard.get_owned_profile_names()
        if not names:
            # No owned profiles — create one via the UI.
            dashboard._create_scout_button().click()
            dialog = page.get_by_role("dialog")
            dialog.get_by_label("Scout Name").fill(_OWNER_ENSURE_PROFILE_NAME)
            dialog.get_by_role("button", name="Create Scout", exact=True).click()
            expect(dialog).to_be_hidden(timeout=15_000)
            dashboard.wait_for_loading()
            # Poll until the new profile appears in the owned section; the
            # LIST_MY_PROFILES query can lag briefly behind the mutation.
            for _ in range(10):
                names = dashboard.get_owned_profile_names()
                if names:
                    break
                page.wait_for_timeout(1_000)
            assert names, "Profile creation failed — no owned profile visible after Create Scout"

        yield names[0]
    finally:
        context.close()


#: Catalog name used when ``ensure_owner_catalog`` must create a catalog from scratch.
_OWNER_ENSURE_CATALOG_NAME: str = "Smoke Test Catalog"


@pytest.fixture(scope="session")
def ensure_owner_catalog(browser: Browser, _owner_storage_state: dict[str, Any]) -> Generator[None, None, None]:
    """Ensure at least one catalog is accessible to the owner test user.

    Navigates to ``/catalogs`` as the owner and checks both the *My Catalogs*
    and *Managed Catalogs* tabs — an existing managed public catalog is
    sufficient.  When neither tab lists a catalog (e.g. production after a
    full cleanup), creates a default private catalog named
    :data:`_OWNER_ENSURE_CATALOG_NAME` with a single product so
    campaign-creation tests have a catalog to select.

    Scope
    -----
    ``session`` — the check and optional creation run only once per pytest
    session.

    autouse
    -------
    ``False`` — tests opt in by declaring ``ensure_owner_catalog`` as a
    parameter.  Only tests that create campaigns need this fixture.

    Yields:
        ``None``
    """
    context, page = _new_owner_context(browser, _owner_storage_state)
    try:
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
        context.close()


@pytest.fixture(scope="session")
def ensure_managed_catalog() -> Generator[None, None, None]:
    """Ensure at least one ``ADMIN_MANAGED`` catalog exists in DynamoDB.

    Fresh ephemeral per-PR environments start with no managed catalogs, which
    causes the Managed Catalogs tab to render an empty state.  This fixture
    inserts a minimal ``ADMIN_MANAGED`` catalog directly into DynamoDB only
    in non-production/non-dev tables.

    Ephemeral stacks are REUSED across runs of the same PR, so an existing
    managed catalog is REPAIRED, not skipped: its product list is overwritten
    with the canonical one. A skip-if-exists left a fixture bug (a string
    price) in place forever on a reused stack, making every order placed
    against the campaign fail server-side while the fixture looked healthy.

    Environment protection
    ----------------------
    The fixture reads ``CATALOGS_TABLE_NAME`` and skips insertion when the
    table name contains ``-prod`` or ends with ``-dev``.  This protects shared
    persistent environments even if the variable is misconfigured.

    Scope
    -----
    ``session`` — the check, repair, and optional insertion run only once per
    pytest session.

    autouse
    -------
    ``False`` — tests opt in by declaring ``ensure_managed_catalog`` as a
    parameter.

    Yields:
        ``None``
    """
    table_name = os.getenv("CATALOGS_TABLE_NAME", "kernelworx-catalogs-ue1-dev")
    if "-prod" in table_name or table_name.endswith("-dev"):
        yield
        return

    # Integer cents: the Phase 1 money path requires integer priceCents and
    # rejects legacy float/decimal "price" attributes on order creation.
    canonical_products = [
        {
            "productId": "PRODUCT#e2e-managed-1",
            "productName": "E2E Managed Popcorn",
            "priceCents": 1500,
            "sortOrder": 1,
        }
    ]

    try:
        region = os.getenv("AWS_REGION", "us-east-1")
        dynamodb = boto3.resource("dynamodb", region_name=region, **_boto3_endpoint_kwargs())
        table = dynamodb.Table(table_name)

        response = table.query(
            IndexName="isPublic-createdAt-index",
            KeyConditionExpression=Key("isPublicStr").eq("true"),
            FilterExpression=Attr("catalogType").eq("ADMIN_MANAGED")
            & (Attr("isDeleted").not_exists() | Attr("isDeleted").eq(False)),
            ProjectionExpression="catalogId",
        )
        existing_ids = [item["catalogId"] for item in response.get("Items", [])]

        # Repair reused stacks: overwrite the product list on every existing
        # managed catalog so a stale row from an earlier run (or an earlier
        # fixture version) can never shape what this run orders against.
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
def ensure_readonly_share(browser: Browser, _owner_storage_state: dict[str, Any]) -> Generator[None, None, None]:
    """Ensure the readonly user has a READ share to at least one owner profile.

    If the readonly user already has a share (detected via the share table on
    the owner's profile management page), the fixture is a no-op.  Otherwise
    it:

    1. Logs in as the owner, navigates to the first profile's ``/manage`` page.
    2. Generates a READ invite code.
    3. Logs in as the readonly user and accepts that invite.

    On teardown the share is revoked (if it still exists) so the environment
    is clean for the next run.

    autouse
    -------
    ``False`` — opt in by declaring ``ensure_readonly_share`` as a parameter.

    Yields:
        ``None``
    """
    readonly_email: str = os.getenv("TEST_READONLY_EMAIL", "")

    owner_context, owner_page_ = _new_owner_context(browser, _owner_storage_state)
    readonly_context: BrowserContext = browser.new_context(ignore_https_errors=True)
    readonly_page_: Page = readonly_context.new_page()

    profile_id_for_teardown: str = ""

    try:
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
            except Exception:  # noqa: BLE001
                pass
        owner_context.close()
        readonly_context.close()


@pytest.fixture(scope="session")
def public_orders_setup(
    browser: Browser, ensure_owner_catalog: None, _owner_storage_state: dict[str, Any]
) -> dict[str, str]:
    """Public-order fixture data: a dedicated profile, campaign and share URL.

    Scope
    -----
    ``session`` — the profile, campaign, QR payment method and enablement are
    created once per run and shared by every suite that needs a live share URL
    (``test_smoke_public_orders`` and the ``test_smoke_auth_boundary``
    extension). The enable-time acknowledgements are therefore accepted exactly
    once per run, which is what lets the acknowledgement UI be asserted at all
    (it renders its "must accept" state only while the stored acknowledgement
    version lags the current constant).

    autouse
    -------
    ``False`` — opt in by declaring ``public_orders_setup`` as a parameter.

    Returns:
        The dict described by
        :func:`tests.e2e.utils.public_orders.setup_public_orders`.
    """
    probe_context, _probe_page = _new_owner_context(browser, _owner_storage_state)
    probe_context.close()
    return setup_public_orders(browser, storage_state=_owner_storage_state["state"])


@pytest.fixture(scope="function")
def owner_page(
    browser: Browser, _owner_storage_state: dict[str, Any], request: pytest.FixtureRequest
) -> Generator[Page, None, None]:
    """Yield a browser Page already logged in as the owner test user."""
    context, page = _new_owner_context(browser, _owner_storage_state)
    console_log: list[str] = []
    _attach_console_log(page, console_log)
    try:
        yield page
    finally:
        _dump_console_log_on_failure(request, console_log)
        context.close()


@pytest.fixture(scope="function")
def contributor_page(page: Page, request: pytest.FixtureRequest) -> Generator[Page, None, None]:
    """Yield a browser Page already logged in as the contributor test user."""
    console_log: list[str] = []
    _attach_console_log(page, console_log)
    try:
        login_as_contributor(page)
        yield page
    finally:
        _dump_console_log_on_failure(request, console_log)


@pytest.fixture(scope="function")
def readonly_page(browser: Browser, request: pytest.FixtureRequest) -> Generator[Page, None, None]:
    """Yield a browser Page already logged in as the read-only test user."""
    # Isolated context so readonly_page can coexist with contributor_page in a single test.
    context: BrowserContext = browser.new_context(ignore_https_errors=True)
    page: Page = context.new_page()
    console_log: list[str] = []
    _attach_console_log(page, console_log)
    try:
        login_as_readonly(page)
        yield page
    finally:
        _dump_console_log_on_failure(request, console_log)
        context.close()


@pytest.fixture(scope="function")
def smoke_page(browser: Browser, request: pytest.FixtureRequest) -> Generator[Page, None, None]:
    email = os.environ.get("TEST_SMOKE_EMAIL", "").strip()
    password = os.environ.get("TEST_SMOKE_PASSWORD", "").strip()
    if not email or not password:
        pytest.skip("TEST_SMOKE_EMAIL/TEST_SMOKE_PASSWORD are not configured for this environment")
    # Isolated context so smoke_page can coexist with contributor_page in a single test.
    context: BrowserContext = browser.new_context(ignore_https_errors=True)
    page: Page = context.new_page()
    console_log: list[str] = []
    _attach_console_log(page, console_log)
    try:
        login(page, email, password)
        yield page
    finally:
        _dump_console_log_on_failure(request, console_log)
        context.close()


# ---------------------------------------------------------------------------
# Global post-suite cleanup
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def global_setup() -> Generator[None, None, None]:
    """Session-scoped autouse fixture that runs data cleanup BEFORE tests.

    This ensures each run starts from a clean state even if the previous
    run's post-suite cleanup failed (e.g., due to expired AWS credentials).
    """
    try:
        _run_data_cleanup()
    except Exception as exc:  # noqa: BLE001
        _handle_cleanup_error(
            "E2E pre-suite cleanup failed (AWS credentials or cleanup runtime may be unavailable)",
            exc,
        )

    user_pool_id = os.getenv("TEST_USER_POOL_ID")
    if user_pool_id:
        try:
            _cleanup_unconfirmed_smoke_users(user_pool_id)
        except Exception as exc:  # noqa: BLE001
            _handle_cleanup_error(
                "E2E pre-suite signup cleanup failed (AWS credentials may be unavailable)",
                exc,
            )

    yield  # all tests run after this point


@pytest.fixture(scope="session", autouse=True)
def global_cleanup() -> Generator[None, None, None]:
    """Session-scoped autouse fixture that runs data cleanup after tests.

    Uses TypeScript integration cleanup on AWS and partition-key Python cleanup
    when ``AWS_ENDPOINT_URL`` points at loopback Floci.
    """
    yield  # ← all tests run here

    try:
        _run_data_cleanup()
    except Exception as exc:  # noqa: BLE001
        _handle_cleanup_error(
            "E2E post-suite cleanup failed (AWS credentials or cleanup runtime may be unavailable)",
            exc,
        )

    user_pool_id = os.getenv("TEST_USER_POOL_ID")
    if user_pool_id:
        try:
            _cleanup_unconfirmed_smoke_users(user_pool_id)
        except Exception as exc:  # noqa: BLE001
            _handle_cleanup_error(
                "E2E post-suite signup cleanup failed (AWS credentials may be unavailable)",
                exc,
            )
