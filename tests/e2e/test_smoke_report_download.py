import csv
import re
import urllib.parse
from datetime import datetime
from pathlib import Path

import pytest
from playwright.sync_api import Page

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.order_page import OrderPage
from tests.e2e.pages.reports_page import ReportsPage


def _get_profile_id_from_url(url: str) -> str:
    match = re.search(r"/scouts/([^/]+)", url)
    assert match, f"Could not extract profile_id from URL: {url}"
    return urllib.parse.unquote(match.group(1))


def _get_campaign_id_from_url(url: str) -> str:
    match = re.search(r"/scouts/[^/]+/campaigns/([^/?#]+)", url)
    assert match, f"Could not extract campaign_id from URL: {url}"
    return urllib.parse.unquote(match.group(1))


def _ensure_campaign_has_orders(page: Page, profile_id: str, campaign_id: str) -> None:
    order_page = OrderPage(page)
    order_page.goto(profile_id, campaign_id)
    no_orders_message = page.get_by_text("No orders yet")
    if no_orders_message.is_visible():
        customer = f"Report Smoke {datetime.now().strftime('%Y%m%d%H%M%S')}"
        order_page.create_order_first_product(customer, qty=1)


@pytest.mark.smoke
def test_campaign_reports_download_buttons(
    owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None
) -> None:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(ensure_owner_profile)
    owner_page.wait_for_url("**/campaigns**", timeout=10_000)
    profile_id = _get_profile_id_from_url(owner_page.url)
    campaign_page = CampaignPage(owner_page)

    campaign_names = campaign_page.get_campaign_names()
    if not campaign_names:
        campaign_name = f"Reports Download Test {datetime.now().strftime('%Y%m%d%H%M%S')}"
        campaign_page.create_campaign_first_catalog(campaign_name, profile_id)
        campaign_names = campaign_page.get_campaign_names()
    assert campaign_names, "Need at least one campaign to test reports download"

    campaign_page.click_campaign(campaign_names[0])
    campaign_id = _get_campaign_id_from_url(owner_page.url)

    reports = ReportsPage(owner_page)
    reports.goto(profile_id, campaign_id)

    if not reports.download_csv_button_is_visible():
        _ensure_campaign_has_orders(owner_page, profile_id, campaign_id)
        reports.goto(profile_id, campaign_id)

    assert "/reports" in owner_page.url, f"Expected /reports in URL; got: {owner_page.url}"
    assert reports.heading_is_visible(), "Expected h5 containing 'Reports' to be visible on the reports tab"
    assert reports.table_heading_is_visible(), "Expected 'All Orders' heading to be visible on the reports tab"
    assert reports.download_csv_button_is_visible(), "Expected CSV download button to be visible"
    assert reports.download_xlsx_button_is_visible(), "Expected XLSX download button to be visible"
    assert reports.download_csv_button_is_enabled(), "Expected CSV download button to be enabled"
    assert reports.download_xlsx_button_is_enabled(), "Expected XLSX download button to be enabled"

    with owner_page.expect_download() as download_info:
        reports.click_download_csv()
    download = download_info.value
    assert download.suggested_filename.endswith(".csv"), f"Expected CSV download; got: {download.suggested_filename}"


@pytest.mark.smoke
def test_campaign_reports_csv_content_matches_table(
    owner_page: Page, ensure_owner_profile: str, ensure_owner_catalog: None, tmp_path: Path
) -> None:
    dashboard = DashboardPage(owner_page)
    dashboard.goto()
    dashboard.wait_for_profiles_loaded()
    dashboard.click_profile(ensure_owner_profile)
    owner_page.wait_for_url("**/campaigns**", timeout=10_000)
    profile_id = _get_profile_id_from_url(owner_page.url)
    campaign_page = CampaignPage(owner_page)

    campaign_names = campaign_page.get_campaign_names()
    if not campaign_names:
        campaign_name = f"Reports CSV Test {datetime.now().strftime('%Y%m%d%H%M%S')}"
        campaign_page.create_campaign_first_catalog(campaign_name, profile_id)
        campaign_names = campaign_page.get_campaign_names()
    assert campaign_names, "Need at least one campaign to test reports CSV"

    campaign_page.click_campaign(campaign_names[0])
    campaign_id = _get_campaign_id_from_url(owner_page.url)

    reports = ReportsPage(owner_page)
    reports.goto(profile_id, campaign_id)

    if not reports.download_csv_button_is_visible():
        _ensure_campaign_has_orders(owner_page, profile_id, campaign_id)
        reports.goto(profile_id, campaign_id)

    table_headers = reports.get_table_headers()
    table_rows = reports.get_table_rows()
    assert table_rows, "Expected at least one order row in the report table"

    csv_path = tmp_path / "report.csv"
    reports.download_csv_to(csv_path)
    with csv_path.open(encoding="utf-8") as f:
        reader = csv.reader(f)
        csv_rows = list(reader)

    assert len(csv_rows) >= 2, "Expected header plus data rows in CSV"
    csv_headers = [h.strip() for h in csv_rows[0]]
    assert csv_headers == table_headers, (
        f"CSV headers do not match table headers:\nCSV: {csv_headers}\nTable: {table_headers}"
    )

    def _normalize_table_cell(column: str, value: str) -> str:
        text = value.strip()
        if text in ("", "-", "—", "–"):
            return ""
        if column == "Address":
            return re.sub(r"\s+", " ", text.replace("\n", ", ")).strip()
        if column == "Total":
            return f"{float(text.replace('$', '').replace(',', '')):.2f}"
        return text

    def _normalize_csv_cell(column: str, value: str) -> str:
        text = value.strip()
        if text == "":
            return ""
        if column == "Total":
            return f"{float(text):.2f}"
        return text

    comparable_table = []
    for row in table_rows:
        comparable_table.append({h: _normalize_table_cell(h, c) for h, c in zip(table_headers, row)})

    comparable_csv = []
    for row in csv_rows[1:]:
        comparable_csv.append({h: _normalize_csv_cell(h, c) for h, c in zip(csv_headers, row)})

    assert comparable_csv == comparable_table, (
        f"CSV rows do not match table rows:\nCSV: {comparable_csv}\nTable: {comparable_table}"
    )
