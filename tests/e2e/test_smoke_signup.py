import os
import random
import re
import string
import subprocess

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.base_page import BasePage
from tests.e2e.utils.auth import login

_SIGNUP_PATH: str = "/signup"
_CREATE_ACCOUNT_BTN: str = "Create Account"
_AGE_LABEL: str = "I confirm that I am 13 years of age or older"


def _random_smoke_email() -> str:
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
    return f"smoke+{suffix}@example-test.invalid"


_SMOKE_PASSWORD = "SmokeT3st!2026"


_DAILY_EMAIL_LIMIT_RE = re.compile(r"Exceeded daily email limit", re.IGNORECASE)


def _submit_signup_and_wait_for_verification(page: Page, email: str, password: str) -> None:
    page.locator('input[type="email"]').first.fill(email)

    for pw_field in page.locator('input[type="password"]').all():
        pw_field.fill(password)

    age_checkbox = page.get_by_label(_AGE_LABEL, exact=False)
    if not age_checkbox.is_checked():
        age_checkbox.check()

    page.get_by_role("button", name=_CREATE_ACCOUNT_BTN).click()

    verification_text = page.get_by_text(re.compile("check your email", re.IGNORECASE)).or_(
        page.get_by_text(re.compile("verification", re.IGNORECASE))
    )
    error_alert = page.locator(".MuiAlert-standardError")
    expect(verification_text.first.or_(error_alert.first)).to_be_visible(timeout=20_000)
    if error_alert.first.is_visible():
        message = error_alert.first.inner_text()
        if _DAILY_EMAIL_LIMIT_RE.search(message):
            pytest.skip(f"Cognito daily email quota exhausted, native signup untestable: {message}")
        pytest.fail(f"SignUp failed unexpectedly: {message}")


def _cognito_cli(*args: str) -> None:
    cmd = ["aws", "cognito-idp", *args, "--output", "json"]
    region = os.environ.get("TEST_REGION")
    if region:
        cmd.extend(["--region", region])
    result = subprocess.run(
        cmd,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "AWS_PAGER": ""},
    )
    if result.returncode != 0:
        raise RuntimeError(f"aws cognito-idp {' '.join(args)} failed: {result.stderr}")


@pytest.mark.smoke
def test_signup_ui_renders(page: Page) -> None:
    base = BasePage(page)
    base.navigate(_SIGNUP_PATH)
    base.wait_for_loading()

    expect(page.locator('input[type="email"]').first).to_be_visible(timeout=10_000)
    expect(page.locator('input[type="password"]').first).to_be_visible(timeout=10_000)
    expect(page.get_by_label(_AGE_LABEL, exact=False)).to_be_visible(timeout=10_000)
    expect(page.get_by_role("button", name=_CREATE_ACCOUNT_BTN)).to_be_visible(timeout=10_000)


@pytest.mark.smoke
def test_signup_completes_after_backend_confirmation(page: Page) -> None:
    email = os.environ.get("TEST_SMOKE_EMAIL") or os.environ.get("TEST_OWNER_EMAIL")
    password = os.environ.get("TEST_SMOKE_PASSWORD") or os.environ.get("TEST_OWNER_PASSWORD")
    if not email or not password:
        pytest.fail("Neither TEST_SMOKE_EMAIL nor TEST_OWNER_EMAIL configured")

    base = BasePage(page)
    base.navigate(_SIGNUP_PATH)
    base.wait_for_loading()

    page.get_by_role("button", name="Sign In").click()
    page.wait_for_url("**/login", timeout=10_000)

    login(page, email, password)

    expect(page).to_have_url(re.compile(r"/(scouts|home)"), timeout=15_000)


@pytest.mark.smoke
@pytest.mark.slow
@pytest.mark.skipif(
    not os.environ.get("RUN_NATIVE_SIGNUP"),
    reason="Native signup burns Cognito daily email quota; set RUN_NATIVE_SIGNUP=1 to opt in",
)
def test_signup_shows_verification_prompt(page: Page) -> None:
    base = BasePage(page)
    base.navigate(_SIGNUP_PATH)
    base.wait_for_loading()

    email = _random_smoke_email()
    user_pool_id = os.environ.get("TEST_USER_POOL_ID")

    try:
        _submit_signup_and_wait_for_verification(page, email, _SMOKE_PASSWORD)
    finally:
        if user_pool_id:
            try:
                _cognito_cli(
                    "admin-delete-user",
                    "--user-pool-id",
                    user_pool_id,
                    "--username",
                    email,
                )
            except OSError, subprocess.SubprocessError, RuntimeError:
                pass
