import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Page

from tests.e2e.pages.user_settings_page import UserSettingsPage
from tests.e2e.utils.auth import login


@pytest.mark.smoke
@pytest.mark.skip(reason="Disabled pending an email-free password-change test strategy; see #117")
def test_password_change_flow(owner_page: Page, browser: Browser) -> None:
    email = os.environ["TEST_OWNER_EMAIL"]
    original_password = os.environ["TEST_OWNER_PASSWORD"]
    new_password = f"{original_password}New1!"
    user_pool_id = os.environ["TEST_USER_POOL_ID"]
    region = os.environ.get("TEST_REGION", "us-east-1")

    def _reset_password(password: str) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as input_file:
            json.dump(
                {
                    "UserPoolId": user_pool_id,
                    "Username": email,
                    "Password": password,
                    "Permanent": True,
                },
                input_file,
            )
            input_path = input_file.name

        try:
            subprocess.run(
                [
                    "aws",
                    "cognito-idp",
                    "admin-set-user-password",
                    "--cli-input-json",
                    f"file://{input_path}",
                    "--region",
                    region,
                ],
                check=True,
                capture_output=True,
                text=True,
            )
        finally:
            Path(input_path).unlink(missing_ok=True)

    try:
        settings = UserSettingsPage(owner_page)
        settings.goto()
        settings.change_password(original_password, new_password)

        new_context: BrowserContext = browser.new_context(ignore_https_errors=True)
        verify_page: Page = new_context.new_page()
        try:
            login(verify_page, email, new_password)
            assert "/home" in verify_page.url, f"Expected redirect to /home with new password; got: {verify_page.url}"
        finally:
            try:
                settings = UserSettingsPage(verify_page)
                settings.goto()
                settings.change_password(new_password, original_password)
            except BaseException:
                pass
            new_context.close()

        final_context: BrowserContext = browser.new_context(ignore_https_errors=True)
        final_page: Page = final_context.new_page()
        try:
            login(final_page, email, original_password)
            assert "/home" in final_page.url, (
                f"Expected redirect to /home with original password; got: {final_page.url}"
            )
        finally:
            final_context.close()
    finally:
        _reset_password(original_password)
