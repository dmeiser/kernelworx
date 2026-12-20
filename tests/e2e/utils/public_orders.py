import os
import re
import time
import urllib.parse
import uuid
from pathlib import Path

from playwright.sync_api import Browser, BrowserContext, Page, expect

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.payment_page import PaymentPage
from tests.e2e.pages.public_order_page import PublicOrderSettingsPage
from tests.e2e.utils.auth import login_as_owner

QR_PAYMENT_METHOD: str = "Smoke QR Pay"

PLAIN_PAYMENT_METHOD: str = "Cash"

NEVER_ALLOWED_METHOD: str = "Check"

_QR_FIXTURE: Path = Path(__file__).resolve().parent.parent / "fixtures" / "payment_qr.png"


def base_url() -> str:
    return os.getenv("E2E_BASE_URL", "https://localhost:5173").rstrip("/")


def is_site_origin() -> bool:
    host = urllib.parse.urlparse(base_url()).hostname or ""
    return host not in ("localhost", "127.0.0.1", "::1", "")


def unique_suffix() -> str:
    return f"{int(time.time())}-{uuid.uuid4().hex[:6]}"


def profile_id_from_url(url: str) -> str:
    match = re.search(r"/scouts/([^/?#]+)", url)
    assert match, f"Could not extract profile_id from URL: {url}"
    return urllib.parse.unquote(match.group(1))


def campaign_id_from_url(url: str) -> str:
    match = re.search(r"/scouts/[^/]+/campaigns/([^/?#]+)", url)
    assert match, f"Could not extract campaign_id from URL: {url}"
    return urllib.parse.unquote(match.group(1))


def create_owned_profile(page: Page, seller_name: str) -> str:
    dashboard = DashboardPage(page)
    dashboard.goto()
    dashboard._create_scout_button().click()
    dialog = page.get_by_role("dialog")
    page.get_by_label("Scout Name").fill(seller_name)
    page.get_by_role("button", name="Create Scout").click()
    expect(dialog).to_be_hidden(timeout=20_000)
    dashboard.wait_for_loading()

    for _ in range(15):
        if seller_name in dashboard.get_owned_profile_names():
            break
        page.wait_for_timeout(1_000)
    else:
        raise AssertionError(f"Profile {seller_name!r} did not appear in 'Scouts I Own' after creation")

    dashboard.click_profile(seller_name)
    return profile_id_from_url(page.url)


def create_active_campaign(page: Page, profile_id: str, campaign_name: str) -> str:
    campaign_page = CampaignPage(page)
    campaign_page.goto(profile_id)
    campaign_page.create_campaign_first_catalog(campaign_name, profile_id)
    campaign_page.click_campaign(campaign_name)
    return campaign_id_from_url(page.url)


def ensure_qr_payment_method(page: Page, method_name: str) -> None:
    payments = PaymentPage(page)
    payments.goto()
    if not payments.has_payment_method(method_name):
        payments.add_payment_method(method_name)
    if not payments.has_qr_code(method_name):
        payments.upload_qr_code(method_name, str(_QR_FIXTURE))
        assert payments.has_qr_code(method_name), f"QR upload did not stick for {method_name!r}"


def enable_public_orders(
    page: Page,
    profile_id: str,
    campaign_id: str,
    methods: list[str],
) -> str:
    settings = PublicOrderSettingsPage(page)
    settings.goto(profile_id, campaign_id)
    existing = settings.share_url()
    if existing and settings.is_enabled():
        return existing

    for index in range(len(settings.ack_checkboxes())):
        settings.check_ack(index)
    for name in methods:
        settings.set_method(name, True)

    settings.enable()

    deadline = time.monotonic() + 20
    share_url = settings.share_url()
    while not share_url and time.monotonic() < deadline:
        page.wait_for_timeout(500)
        share_url = settings.share_url()
    assert share_url, f"Share URL missing after enabling public orders on {campaign_id}"
    return share_url


def setup_public_orders(browser: Browser) -> dict[str, str]:
    suffix = unique_suffix()
    seller_name = f"PO Smoke {suffix}"
    campaign_name = f"PO Campaign {suffix}"

    context: BrowserContext = browser.new_context(ignore_https_errors=True)
    try:
        page: Page = context.new_page()
        login_as_owner(page)

        profile_id = create_owned_profile(page, seller_name)
        campaign_id = create_active_campaign(page, profile_id, campaign_name)
        ensure_qr_payment_method(page, QR_PAYMENT_METHOD)
        share_url = enable_public_orders(page, profile_id, campaign_id, [QR_PAYMENT_METHOD, PLAIN_PAYMENT_METHOD])
    finally:
        context.close()

    token = share_url.rstrip("/").rsplit("/", 1)[-1]
    return {
        "profile_id": profile_id,
        "seller_name": seller_name,
        "campaign_id": campaign_id,
        "campaign_name": campaign_name,
        "share_url": share_url,
        "share_token": token,
        "qr_method": QR_PAYMENT_METHOD,
        "plain_method": PLAIN_PAYMENT_METHOD,
        "never_allowed_method": NEVER_ALLOWED_METHOD,
    }
