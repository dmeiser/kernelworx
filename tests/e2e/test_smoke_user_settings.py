import time

import pytest
from playwright.sync_api import Page

from tests.e2e.pages.user_settings_page import UserSettingsPage


@pytest.mark.smoke
def test_edit_account_info(owner_page: Page) -> None:
    settings = UserSettingsPage(owner_page)
    settings.goto()

    timestamp = int(time.time())
    unique_given_name = f"Smoke {timestamp}"
    unique_city = f"Smoke City {timestamp}"

    settings.edit_given_name_and_city(unique_given_name, unique_city)

    assert settings.get_given_name() == unique_given_name, (
        f"Expected given name '{unique_given_name}' after edit; got '{settings.get_given_name()}'"
    )
    assert settings.get_city() == unique_city, f"Expected city '{unique_city}' after edit; got '{settings.get_city()}'"
