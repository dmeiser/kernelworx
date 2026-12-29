# cspell:ignore pwchange
"""Smoke test for the password change flow (FLOW-AUTH-06).

The change is proven against a per-run THROWAWAY Cognito user — created with
``admin_create_user`` + ``MessageAction="SUPPRESS"`` (no welcome email, no
daily-quota burn) and a known initial password, then deleted in a ``finally``
block — so the shared TEST_OWNER/CONTRIBUTOR/READONLY identities are never
touched and a mid-test failure cannot lock anyone out. A leaked user (crash
between create and delete) is swept by the conftest's ``smoke+`` cleanup on
the next run; the throwaway email is deliberately named ``smoke+pwchange-...``
so it lands inside that sweep as a second safety net.

Browser-level proof asserted, in order:

1. the throwaway user signs in with the initial password;
2. the settings *Change Password* UI reports success (the real success alert);
3. the OLD password is rejected at login (error alert, stays on ``/login``);
4. the NEW password signs in and reaches ``/home``.

The legacy owner-based version of this test was skipped pending #117 because
it mutated a shared identity and relied on reverting the password afterwards.
The throwaway design removes both risks; no email is sent or read anywhere in
this flow. Password-reset COMPLETION (forgot-password code entry) remains a
separate blocked concern (#117, FLOW-AUTH-05's doc note) and is out of scope.
"""

import os
import random
import string

import boto3
import pytest
from botocore.exceptions import ClientError
from playwright.sync_api import Browser, expect

from tests.e2e.pages.login_page import LoginPage
from tests.e2e.pages.user_settings_page import UserSettingsPage
from tests.e2e.utils.auth import login
from tests.e2e.utils.proof_evidence import capture_evidence

# Both satisfy the pool policy (minimum_length=15, upper/lower/number/symbol
# in tofu/application/modules/cognito) and the client-side PASSWORD_REGEX in
# frontend/src/hooks/usePasswordChange.ts.
_INITIAL_PASSWORD = "E2eInitPw!2026x"
_NEW_PASSWORD = "E2eNewPw!2026xy"


def _create_throwaway_user(cognito, pool_id: str, email: str, password: str) -> None:
    """Provision a usable, known-password user with no email sent.

    Mirrors ``scripts/create-ephemeral-test-users.sh``'s provisioning
    sequence (admin-create-user with a suppressed message action, then a
    permanent password), which is the established way to create confirmed
    users without burning Cognito's daily email quota.
    """
    cognito.admin_create_user(
        UserPoolId=pool_id,
        Username=email,
        UserAttributes=[{"Name": "email", "Value": email}],
        TemporaryPassword=password,
        # Singular + string: Cognito's AdminCreateUser parameter is
        # ``MessageAction`` (scripts/create-ephemeral-test-users.sh passes
        # ``--message-action SUPPRESS``). The plural list form was rejected
        # by botocore's client-side param validation on the first live
        # ephemeral run (PR #1259, run 52427338150) before any network I/O;
        # tests/unit/test_smoke_pass_change_provisioning.py now guards it.
        MessageAction="SUPPRESS",
    )
    cognito.admin_set_user_password(UserPoolId=pool_id, Username=email, Password=password, Permanent=True)


def _delete_throwaway_user(cognito, pool_id: str, email: str) -> None:
    """Best-effort deletion; the conftest ``smoke+`` sweep is the backstop."""
    try:
        cognito.admin_delete_user(UserPoolId=pool_id, Username=email)
    except ClientError:
        # A leaked user matches the conftest `email ^= "smoke+"` cleanup
        # filter, so it cannot accumulate across runs.
        pass


@pytest.mark.smoke
def test_password_change_flow(browser: Browser) -> None:
    """The settings UI changes a throwaway user's password; old fails, new signs in."""
    pool_id = os.environ.get("TEST_USER_POOL_ID")
    assert pool_id, "TEST_USER_POOL_ID must be set (see tests/e2e/README.md prerequisites)"
    region = os.environ.get("TEST_REGION", "us-east-1")
    cognito = boto3.client("cognito-idp", region_name=region)

    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
    email = f"smoke+pwchange-{suffix}@example-test.invalid"
    _create_throwaway_user(cognito, pool_id, email, _INITIAL_PASSWORD)
    try:
        # (1) The isolated identity signs in with the initial password.
        context = browser.new_context(ignore_https_errors=True)
        page = context.new_page()
        login(page, email, _INITIAL_PASSWORD)
        assert "/home" in page.url, f"Initial sign-in must land on /home; got {page.url}"

        # (2) The settings UI changes the password.
        settings = UserSettingsPage(page)
        settings.goto()
        settings.change_password(_INITIAL_PASSWORD, _NEW_PASSWORD)
        assert settings.password_change_succeeded(), (
            "The Change Password UI must show its success alert. An error alert "
            "here means the flow is defective (usePasswordChange / Amplify "
            "updatePassword) — report it, do not relax this assertion."
        )
        capture_evidence(page, "FLOW-AUTH-06", "password-changed-success-alert")

        # (3) The OLD password no longer signs in.
        stale_context = browser.new_context(ignore_https_errors=True)
        stale_page = stale_context.new_page()
        login_page = LoginPage(stale_page)
        login_page.goto()
        login_page.login(email, _INITIAL_PASSWORD)
        expect(stale_page.get_by_role("alert").first).to_be_visible(timeout=15_000)
        assert login_page.get_error_message(), "The old password must be rejected with an error alert"
        assert "/login" in stale_page.url, "A rejected sign-in must stay on /login"
        stale_context.close()

        # (4) The NEW password signs in.
        fresh_context = browser.new_context(ignore_https_errors=True)
        fresh_page = fresh_context.new_page()
        login(fresh_page, email, _NEW_PASSWORD)
        assert "/home" in fresh_page.url, f"New-password sign-in must land on /home; got {fresh_page.url}"
        capture_evidence(fresh_page, "FLOW-AUTH-06", "new-password-signs-in")
        fresh_context.close()
        context.close()
    finally:
        _delete_throwaway_user(cognito, pool_id, email)
