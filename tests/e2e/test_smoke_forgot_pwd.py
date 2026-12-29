"""Smoke test for the forgot-password REQUEST flow.

Proves the request half of the reset flow in a real browser: an existing
account's email, *Send Reset Code*, and the code-sent confirmation state
(the anti-enumeration success alert naming the account, plus the
confirmation-code step the page switches to). This replaces the render-only
placeholder that was skipped pending #117.

Deliberate scope limits (do not extend without a maintainer decision):

* The reset COMPLETION (code entry + new password) stays out of scope — it
  needs an inbox this harness cannot read (#117). Never claim completion.
* No email is read or required; the assertion is the UI state only.
* Quota note: each run consumes ONE Cognito confirmation email to the owner
  address (Cognito's default sender is daily-quota limited — the same reason
  native signup is gated behind RUN_NATIVE_SIGNUP). One per suite run is
  acceptable; keep any further email-burning tests opt-in.
"""

import os

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages.base_page import BasePage
from tests.e2e.utils.proof_evidence import capture_evidence


@pytest.mark.smoke
def test_forgot_password_code_request_reaches_confirmation(page: Page) -> None:
    """The request reaches the code-sent confirmation state for an existing account."""
    owner_email = os.environ.get("TEST_OWNER_EMAIL")
    assert owner_email, "TEST_OWNER_EMAIL must be set (see tests/e2e/README.md prerequisites)"

    base = BasePage(page)
    base.navigate("/forgot-password")
    base.wait_for_url_contains("/forgot-password")

    # The request form renders: heading, email field, enabled submit.
    expect(page.get_by_role("heading", name="Reset Password")).to_be_visible(timeout=10_000)
    email_input = page.get_by_label("Email")
    expect(email_input).to_be_visible()
    expect(email_input).to_be_editable()
    send_button = page.get_by_role("button", name="Send Reset Code")
    expect(send_button).to_be_enabled()

    email_input.fill(owner_email)
    send_button.click()

    # The real code-sent state: the anti-enumeration success alert naming the
    # account, then the confirmation step (code field + reset form). Proof the
    # request was accepted and the flow advanced — nothing more. A quota or
    # API failure surfaces as the error alert instead, failing this test
    # loudly (no fabricated pass).
    success = page.get_by_role("alert").filter(has_text="a reset code has been sent").first
    expect(success).to_be_visible(timeout=30_000)
    assert owner_email in success.inner_text(), (
        f"The confirmation alert must name the requested account; got: {success.inner_text()!r}"
    )
    expect(page.get_by_label("Confirmation Code")).to_be_visible(timeout=10_000)
    expect(page.get_by_role("button", name="Reset Password")).to_be_visible(timeout=10_000)

    capture_evidence(page, "FLOW-AUTH-05", "forgot-password-code-request-confirmation")
