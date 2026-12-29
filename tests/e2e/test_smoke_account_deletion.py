"""Smoke tests for the account-deletion flow (FLOW-ADMIN-06).

Account deletion permanently removes the user and all associated data.  Both
tests are not gated: they run in every frontend-proof run, so the flow can never
ship unproven again (the first deployed proof reported this flow SKIP because
a ``RUN_ACCOUNT_DELETION`` opt-in gate kept both tests skipped while the
strict summary gate let SKIPs pass — the gate is closed two ways: these tests
now always run, and ``scripts/emit_frontend_proof_summary.py`` fails its
``--strict`` mode on a SKIP/NO-RUN verdict for FLOW-ADMIN-06 specifically).

Safety model — identical to the password-change lane
(``test_smoke_pass_change.py``, FLOW-AUTH-06):

* the happy path deletes a per-run THROWAWAY Cognito user it creates itself
  (``admin_create_user`` + ``MessageAction="SUPPRESS"`` — no welcome email,
  no daily-quota burn — then a permanent known password), so the shared
  TEST_OWNER/CONTRIBUTOR/READONLY identities are never mutated and a
  mid-test failure cannot lock anyone out;
* the throwaway email is deliberately named ``smoke+del-...`` so it lands
  inside the conftest ``email ^= "smoke+"`` sweep as a second safety net if a
  crash leaks the user between create and delete;
* deletion of the throwaway user is retried in a ``finally`` block;
* the discoverability test opens the confirmation dialog and CANCELS it —
  no data is removed there, on any identity.

Environment contract: ``TEST_USER_POOL_ID`` must be set; a missing pool id or
a failed ``admin_create_user`` FAILS the test with the precise upstream error
instead of degrading into a generic skip — an external blocker must be proven,
not hidden.

The client-side per-entity deletion cascade (``useAccountDeletion``: discover
profiles -> delete each seller profile via DELETE_SELLER_PROFILE -> delete the
account via DELETE_MY_ACCOUNT last) and the dialog's preflight contract
(profile preview + typed DELETE confirmation) are the contracts under proof;
catalogs are never deleted (#521).
"""

import os
import random
import re
import string

import boto3
import pytest
from botocore.exceptions import ClientError
from playwright.sync_api import Browser, BrowserContext, Page, expect

from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.user_settings_page import UserSettingsPage
from tests.e2e.utils.auth import login
from tests.e2e.utils.proof_evidence import capture_evidence

# Satisfies the pool policy (minimum_length=15, upper/lower/number/symbol in
# tofu/application/modules/cognito). The password is only used for the initial
# sign-in — the deletion flow never changes it — so the client-side
# PASSWORD_REGEX (usePasswordChange) does not apply.
_INITIAL_PASSWORD = "E2eDelPw!2026xy"


def _random_suffix() -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=8))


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
        # tests/unit/test_smoke_pass_change_provisioning.py now guards it
        # for both throwaway-user helpers.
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
def test_account_deletion_ui_is_discoverable(owner_page: Page) -> None:
    """Open account settings and verify the *Delete My Account* flow is present.

    Opens the confirmation dialog and cancels it so no data is actually removed.
    """
    settings = UserSettingsPage(owner_page)
    settings.goto()

    delete_button = owner_page.get_by_role("button", name="Delete My Account")
    if not delete_button.is_visible():
        pytest.fail("Account deletion UI not discoverable")

    delete_button.click()
    dialog = owner_page.get_by_role("dialog")
    expect(dialog).to_be_visible(timeout=10_000)
    expect(dialog.get_by_text("Confirm Account Deletion")).to_be_visible()
    capture_evidence(owner_page, "FLOW-ADMIN-06", "delete-account-dialog-discoverable")

    # Cancel the destructive action; this test verifies UI reachability and cancel safety.
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden(timeout=10_000)


@pytest.mark.smoke
def test_account_deletion_happy_path(browser: Browser) -> None:
    """End-to-end happy path for stepped account deletion, on a throwaway user.

    Signs in as a per-run disposable Cognito user, creates one seller profile
    so the client-side per-entity cascade has real work to do, then drives the
    stepped deletion through the real UI and verifies:

    - the profile is previewed in the confirmation dialog (preflight),
    - deletion progresses to completion ("Account Deleted"),
    - the user is signed out and redirected away from the app,
    - the Cognito user is actually gone (UserNotFoundException).
    """
    user_pool_id = os.environ.get("TEST_USER_POOL_ID")
    assert user_pool_id, "TEST_USER_POOL_ID must be set (see tests/e2e/README.md prerequisites)"
    region = os.environ.get("TEST_REGION", "us-east-1")
    cognito = boto3.client("cognito-idp", region_name=region)

    suffix = _random_suffix()
    email = f"smoke+del-{suffix}@example-test.invalid"
    _create_throwaway_user(cognito, user_pool_id, email, _INITIAL_PASSWORD)

    context: BrowserContext = browser.new_context(ignore_https_errors=True)
    page: Page = context.new_page()

    try:
        # 1. Log in as the disposable test user.
        login(page, email, _INITIAL_PASSWORD)
        assert "/home" in page.url, f"Initial sign-in must land on /home; got {page.url}"

        # 2. Create a seller profile so the stepped profile cascade runs.
        dashboard = DashboardPage(page)
        dashboard.goto()
        scout_name = f"DelScout {suffix}"
        dashboard.create_scout(scout_name)

        # 3. Navigate to account settings and open the delete dialog.
        settings = UserSettingsPage(page)
        settings.goto()
        delete_btn = page.get_by_role("button", name="Delete My Account")
        expect(delete_btn).to_be_visible(timeout=10_000)
        delete_btn.click()

        confirm_dialog = page.get_by_role("dialog")
        expect(confirm_dialog).to_be_visible(timeout=10_000)
        expect(confirm_dialog.get_by_text("Confirm Account Deletion")).to_be_visible()

        # 4. Preflight contract: the discovered profile is previewed.
        expect(confirm_dialog.get_by_text(scout_name)).to_be_visible(timeout=10_000)
        capture_evidence(page, "FLOW-ADMIN-06", "delete-dialog-profile-preview")

        # 5. Type DELETE to confirm and start the cascade.
        confirm_input = confirm_dialog.get_by_placeholder("Type DELETE to confirm")
        confirm_input.fill("DELETE")
        confirm_action_btn = confirm_dialog.get_by_role("button", name="Delete Account")
        expect(confirm_action_btn).to_be_enabled()
        confirm_action_btn.click()

        # 6. Stepped deletion progresses to completion.
        expect(confirm_dialog.get_by_text("Account Deleted")).to_be_visible(timeout=30_000)
        capture_evidence(page, "FLOW-ADMIN-06", "deletion-completed")

        # 7. Sign-out and redirect to the app root (handleAccountDeleted: logout + navigate('/')).
        page.wait_for_url(re.compile(r"(https?://[^/]+/?$|/login)"), timeout=15_000)
        capture_evidence(page, "FLOW-ADMIN-06", "signed-out-after-deletion")

        # 8. The Cognito user is actually gone — a precise check, not a generic
        #    exception catch: any other failure mode must surface as-is.
        try:
            cognito.admin_get_user(UserPoolId=user_pool_id, Username=email)
            pytest.fail("The deletion flow must remove the Cognito user; it is still present")
        except ClientError as exc:
            assert exc.response["Error"]["Code"] == "UserNotFoundException", (
                f"Expected UserNotFoundException after account deletion; got: {exc}"
            )
    finally:
        context.close()
        _delete_throwaway_user(cognito, user_pool_id, email)
