"""Session fixtures for the live HTTPS security-contract suite.

The suite runs against a DEPLOYED stack (dev/prod or an ephemeral PR
environment) and never a local mock, so it needs real credentials and a real
endpoint. When that configuration is absent the fixtures skip cleanly;
``LIVE_API_REQUIRED=1`` turns the same gap into a hard failure so CI can gate
on a missing environment instead of silently passing an untested suite.
"""

from __future__ import annotations

import os
import time
import warnings
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlparse

import dotenv
import pytest

from tests.live_api.client import CognitoSession, LiveGraphQLClient, sign_in_cognito

# Every variable the suite needs from the deployed-stack environment. The
# endpoint itself comes from TEST_APPSYNC_ENDPOINT or E2E_BASE_URL and is
# checked separately (either one satisfies it).
_REQUIRED_ENV_VARS = (
    "TEST_OWNER_EMAIL",
    "TEST_OWNER_PASSWORD",
    "TEST_CONTRIBUTOR_EMAIL",
    "TEST_CONTRIBUTOR_PASSWORD",
    "TEST_READONLY_EMAIL",
    "TEST_READONLY_PASSWORD",
    "TEST_USER_POOL_ID",
    "TEST_REGION",
    "TEST_APPSYNC_API_KEY",
)

# Cleanup mutations, one per tracked resource kind. The vocabulary mirrors
# tests/integration/setup/resourceTracker.ts and the AppSync schema
# (tofu/application/schema/schema.graphql).
_DELETE_ORDER = """mutation DeleteOrder($orderId: ID!) {
  deleteOrder(orderId: $orderId)
}"""
_DELETE_CAMPAIGN = """mutation DeleteCampaign($campaignId: ID!) {
  deleteCampaign(campaignId: $campaignId)
}"""
_DELETE_PROFILE_INVITE = """mutation DeleteProfileInvite($profileId: ID!, $inviteCode: ID!) {
  deleteProfileInvite(profileId: $profileId, inviteCode: $inviteCode)
}"""
_REVOKE_SHARE = """mutation RevokeShare($input: RevokeShareInput!) {
  revokeShare(input: $input)
}"""
_DELETE_PAYMENT_METHOD = """mutation DeletePaymentMethod($name: String!) {
  deletePaymentMethod(name: $name)
}"""
_DELETE_CATALOG = """mutation DeleteCatalog($catalogId: ID!) {
  deleteCatalog(catalogId: $catalogId)
}"""
_DELETE_PROFILE = """mutation DeleteSellerProfile($profileId: ID!) {
  deleteSellerProfile(profileId: $profileId)
}"""


def _resolve_endpoint() -> str:
    """The deployed AppSync GraphQL endpoint, or "" when the env names none."""
    explicit = os.getenv("TEST_APPSYNC_ENDPOINT", "")
    if explicit:
        return explicit
    base_url = os.getenv("E2E_BASE_URL", "")
    return f"{base_url.rstrip('/')}/graphql" if base_url else ""


def _environment_from_base_url(base_url: str) -> str:
    """The deployment environment derived from a stack URL's hostname.

    Mirrors the e2e suite's URL parser
    (``tests/e2e/test_smoke_show_sell_schedule_and_ics.py``) with one guard:
    a multi-part hostname's first label is only accepted when it is a known
    environment label (``dev``/``prod``) or an ephemeral PR prefix
    (``pr-<n>``). The AppSync endpoint hostname
    (``<api-id>.appsync-api.<region>.amazonaws.com``) and every other
    non-environment host fall back to ``dev``.
    """
    if not base_url:
        return "dev"
    try:
        parsed = urlparse(base_url)
        hostname = (parsed.hostname or "").lower()
    except ValueError:
        return "dev"
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return "dev"
    if hostname in ("kernelworx.app", "www.kernelworx.app"):
        return "prod"
    parts = hostname.split(".")
    if len(parts) >= 3 and (parts[0] in ("dev", "prod") or parts[0].startswith("pr-")):
        return parts[0]
    return "dev"


def resolve_table_name(env_var: str, table_type: str) -> str:
    """Resolve one DynamoDB table name: the exported override, else the convention.

    The ``*_TABLE_NAME`` env var (exported by ``scripts/ephemeral-env.sh`` for
    PR stacks) wins when set; otherwise the name resolves from the naming
    convention ``kernelworx-{table_type}-{region_abbrev}-{environment}``
    (e.g. ``kernelworx-units-ue1-dev``), with the region from ``TEST_REGION``
    (``us-east-1`` abbreviates to ``ue1``, any other region is used raw) and
    the environment from ``TEST_ENVIRONMENT`` when set, else derived from the
    stack URL's hostname — ``TEST_APPSYNC_ENDPOINT`` first, then
    ``E2E_BASE_URL``.

    Args:
        env_var: The override env var name (e.g. ``UNITS_TABLE_NAME``).
        table_type: The table's type token (e.g. ``unit-campaign-ledger``).

    Returns:
        The resolved table name (never empty).
    """
    override = os.getenv(env_var, "")
    if override:
        return override
    region = os.getenv("TEST_REGION", "") or "us-east-1"
    region_abbrev = "ue1" if region == "us-east-1" else region
    endpoint = os.getenv("TEST_APPSYNC_ENDPOINT", "") or os.getenv("E2E_BASE_URL", "")
    environment = os.getenv("TEST_ENVIRONMENT", "") or _environment_from_base_url(endpoint)
    return f"kernelworx-{table_type}-{region_abbrev}-{environment}"


def _authenticated_client(endpoint: str, mode: str, session: CognitoSession) -> LiveGraphQLClient:
    """Build the client for a Cognito session, labelled with the caller's *mode*."""
    return LiveGraphQLClient(
        endpoint=endpoint,
        mode=mode,
        id_token=session.id_token,
        access_token=session.access_token,
        sub=session.sub,
        account_id=session.account_id,
        email=session.email,
    )


@pytest.fixture(scope="session")
def live_clients() -> dict[str, LiveGraphQLClient]:
    """One client per auth posture: owner, contributor, readonly, api_key, anonymous.

    The owner admin user has a provisioned TOTP device (#336), so
    TEST_OWNER_TOTP_SECRET is passed for that sign-in; the other users have
    no MFA device and sign in with password alone.
    """
    dotenv.load_dotenv()
    endpoint = _resolve_endpoint()
    missing = [name for name in _REQUIRED_ENV_VARS if not os.getenv(name)]
    if not endpoint:
        missing.append("TEST_APPSYNC_ENDPOINT or E2E_BASE_URL")
    if missing:
        # Name the missing variables only — never their values.
        reason = "live API suite needs deployed-stack configuration; missing: " + ", ".join(missing)
        if os.getenv("LIVE_API_REQUIRED") == "1":
            pytest.fail(reason)
        pytest.skip(f"{reason} (set LIVE_API_REQUIRED=1 to fail instead of skipping)")

    region = os.environ["TEST_REGION"]
    user_pool_id = os.environ["TEST_USER_POOL_ID"]
    # An explicit client id keeps sign-in on the tofu-managed KernelWorx-Web
    # client; without it, resolve_web_client_id falls back to a name lookup,
    # which can match an unmanaged client lacking ALLOW_USER_PASSWORD_AUTH
    # (deploy run 51890889062). Optional by design: single-client pools and
    # local runs still resolve by name.
    client_id = os.getenv("TEST_USER_POOL_CLIENT_ID") or None
    owner = sign_in_cognito(
        os.environ["TEST_OWNER_EMAIL"],
        os.environ["TEST_OWNER_PASSWORD"],
        region=region,
        user_pool_id=user_pool_id,
        client_id=client_id,
        totp_secret=os.getenv("TEST_OWNER_TOTP_SECRET"),
    )
    contributor = sign_in_cognito(
        os.environ["TEST_CONTRIBUTOR_EMAIL"],
        os.environ["TEST_CONTRIBUTOR_PASSWORD"],
        region=region,
        user_pool_id=user_pool_id,
        client_id=client_id,
    )
    readonly = sign_in_cognito(
        os.environ["TEST_READONLY_EMAIL"],
        os.environ["TEST_READONLY_PASSWORD"],
        region=region,
        user_pool_id=user_pool_id,
        client_id=client_id,
    )
    return {
        "owner": _authenticated_client(endpoint, "owner", owner),
        "contributor": _authenticated_client(endpoint, "contributor", contributor),
        "readonly": _authenticated_client(endpoint, "readonly", readonly),
        # API-key mode sends x-api-key and never a session (apolloClient.ts's
        # createApiKeyClient): attaching a session would change which auth
        # mode AppSync resolves and prove nothing about the anonymous path.
        "api_key": LiveGraphQLClient(endpoint=endpoint, mode="api_key", api_key=os.environ["TEST_APPSYNC_API_KEY"]),
        "anonymous": LiveGraphQLClient(endpoint=endpoint, mode="anonymous"),
    }


class ResourceTracker:
    """Best-effort reverse-order cleanup for the resources one test created.

    Mirrors ``tests/integration/setup/resourceTracker.ts``: children are
    deleted before parents (a profile delete cascades to its campaigns,
    orders, shares, and invites, so profiles go last), each deletion is
    isolated so one failure does not strand the rest, and failures surface as
    warnings — or hard failures under ``LIVE_API_FAIL_ON_CLEANUP_ERROR=1`` —
    instead of masking the test's own outcome.
    """

    def __init__(self) -> None:
        self._orders: list[tuple[LiveGraphQLClient, str]] = []
        self._campaigns: list[tuple[LiveGraphQLClient, str]] = []
        self._invites: list[tuple[LiveGraphQLClient, str, str]] = []
        self._shares: list[tuple[LiveGraphQLClient, str, str]] = []
        self._payment_methods: list[tuple[LiveGraphQLClient, str]] = []
        self._catalogs: list[tuple[LiveGraphQLClient, str]] = []
        self._profiles: list[tuple[LiveGraphQLClient, str]] = []

    def track_order(self, client: LiveGraphQLClient, order_id: str) -> None:
        self._orders.append((client, order_id))

    def track_campaign(self, client: LiveGraphQLClient, campaign_id: str) -> None:
        self._campaigns.append((client, campaign_id))

    def track_invite(self, client: LiveGraphQLClient, profile_id: str, invite_code: str) -> None:
        self._invites.append((client, profile_id, invite_code))

    def track_share(self, client: LiveGraphQLClient, profile_id: str, target_account_id: str) -> None:
        self._shares.append((client, profile_id, target_account_id))

    def track_payment_method(self, client: LiveGraphQLClient, name: str) -> None:
        self._payment_methods.append((client, name))

    def track_catalog(self, client: LiveGraphQLClient, catalog_id: str) -> None:
        self._catalogs.append((client, catalog_id))

    def track_profile(self, client: LiveGraphQLClient, profile_id: str) -> None:
        self._profiles.append((client, profile_id))

    def cleanup(self) -> list[str]:
        """Delete every tracked resource and return one failure string per failure.

        Order: orders, campaigns, invites, shares, payment
        methods, catalogs, then profiles last. Each list is drained newest
        first, so a resource created after its dependency is removed before
        it.
        """
        failures: list[str] = []
        for client, order_id in reversed(self._orders):
            self._delete(client, _DELETE_ORDER, {"orderId": order_id}, f"order {order_id}", failures)
        for client, campaign_id in reversed(self._campaigns):
            self._delete(client, _DELETE_CAMPAIGN, {"campaignId": campaign_id}, f"campaign {campaign_id}", failures)
        for client, profile_id, invite_code in reversed(self._invites):
            self._delete(
                client,
                _DELETE_PROFILE_INVITE,
                {"profileId": profile_id, "inviteCode": invite_code},
                f"invite {invite_code} on profile {profile_id}",
                failures,
            )
        for client, profile_id, target_account_id in reversed(self._shares):
            self._delete(
                client,
                _REVOKE_SHARE,
                {"input": {"profileId": profile_id, "targetAccountId": target_account_id}},
                f"share of profile {profile_id} with {target_account_id}",
                failures,
            )
        for client, name in reversed(self._payment_methods):
            self._delete(client, _DELETE_PAYMENT_METHOD, {"name": name}, f"payment method {name}", failures)
        for client, catalog_id in reversed(self._catalogs):
            self._delete_catalog(client, catalog_id, failures)
        for client, profile_id in reversed(self._profiles):
            self._delete(client, _DELETE_PROFILE, {"profileId": profile_id}, f"profile {profile_id}", failures)
        return failures

    def _delete_catalog(self, client: LiveGraphQLClient, catalog_id: str, failures: list[str]) -> None:
        """Delete a catalog, retrying transient CatalogInUse errors from GSI lag.

        deleteCampaign confirms removal only on the base campaigns table, while
        deleteCatalog's check_catalog_usage_fn queries the eventually-consistent
        catalogId-index GSI, so an immediate delete can transiently report the
        just-deleted campaign as still referencing the catalog.
        """
        label = f"catalog {catalog_id}"
        max_attempts = 15
        try:
            for attempt in range(max_attempts):
                result = client.execute(_DELETE_CATALOG, {"catalogId": catalog_id})
                if result.is_ok:
                    return
                in_use = "CatalogInUse" in result.error_codes or any(
                    "using it" in msg.lower() for msg in result.error_messages
                )
                if not in_use or attempt == max_attempts - 1:
                    raise RuntimeError(f"HTTP {result.status_code}, errors: {result.errors}")
                time.sleep(0.5)
        except Exception as error:
            failures.append(f"{label}: {error}")

    def _delete(
        self,
        client: LiveGraphQLClient,
        mutation: str,
        variables: dict[str, Any],
        label: str,
        failures: list[str],
    ) -> None:
        """Run one cleanup mutation, recording (not raising) any failure."""
        try:
            result = client.execute(mutation, variables)
            if not result.is_ok:
                raise RuntimeError(f"HTTP {result.status_code}, errors: {result.errors}")
        except Exception as error:
            failures.append(f"{label}: {error}")


@pytest.fixture
def resource_tracker() -> Iterator[ResourceTracker]:
    """Track resources created by one test; clean them up in reverse order after it."""
    tracker = ResourceTracker()
    try:
        yield tracker
    finally:
        failures = tracker.cleanup()
        if failures:
            detail = "; ".join(failures)
            if os.getenv("LIVE_API_FAIL_ON_CLEANUP_ERROR") == "1":
                pytest.fail(f"resource cleanup failed: {detail}")
            warnings.warn(f"resource cleanup failed: {detail}", stacklevel=1)
