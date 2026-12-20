import urllib.parse
from pathlib import Path

from playwright.sync_api import Locator, Page

from .base_page import BasePage


class ReportsPage(BasePage):
    _REPORTS_SUFFIX: str = "/reports"
    _HEADING_TEXT: str = "Reports & Exports"
    _TABLE_HEADING_TEXT: str = "All Orders"
    _DOWNLOAD_CSV_TEXT: str = "CSV"
    _DOWNLOAD_XLSX_TEXT: str = "XLSX"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self, profile_id: str, campaign_id: str) -> None:
        enc_profile = urllib.parse.quote(profile_id, safe="")
        enc_campaign = urllib.parse.quote(campaign_id, safe="")
        self.navigate(f"/scouts/{enc_profile}/campaigns/{enc_campaign}{self._REPORTS_SUFFIX}")
        self.wait_for_loading()

    def _download_csv_button(self) -> Locator:
        return self.page.get_by_role("button", name=self._DOWNLOAD_CSV_TEXT, exact=True)

    def _download_xlsx_button(self) -> Locator:
        return self.page.get_by_role("button", name=self._DOWNLOAD_XLSX_TEXT, exact=True)

    def heading_is_visible(self) -> bool:
        h5 = self.page.locator("h5", has_text="Reports")
        return bool(h5.first.is_visible())

    def table_heading_is_visible(self) -> bool:
        heading = self.page.locator("h6", has_text=self._TABLE_HEADING_TEXT)
        return bool(heading.first.is_visible())

    def table_is_visible(self) -> bool:
        table = self.page.locator("table")
        return bool(table.first.is_visible())

    def download_csv_button_is_visible(self) -> bool:
        return bool(self._download_csv_button().is_visible())

    def download_xlsx_button_is_visible(self) -> bool:
        return bool(self._download_xlsx_button().is_visible())

    def download_csv_button_is_enabled(self) -> bool:
        return bool(self._download_csv_button().is_enabled())

    def download_xlsx_button_is_enabled(self) -> bool:
        return bool(self._download_xlsx_button().is_enabled())

    def click_download_csv(self) -> None:
        self._download_csv_button().click()

    def click_download_xlsx(self) -> None:
        self._download_xlsx_button().click()

    def download_csv_to(self, path: str | Path) -> Path:
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self.page.expect_download() as download_info:
            self.click_download_csv()
        download = download_info.value
        download.save_as(str(dest))
        return dest

    def download_xlsx_to(self, path: str | Path) -> Path:
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self.page.expect_download() as download_info:
            self.click_download_xlsx()
        download = download_info.value
        download.save_as(str(dest))
        return dest

    def expand_order_table(self) -> None:
        button = self.page.get_by_role("button", name="Show Order Table")
        if button.is_visible():
            button.click()

    def get_table_headers(self) -> list[str]:
        self.expand_order_table()
        return [h.strip() for h in self.page.locator("table thead th").all_inner_texts()]

    def get_table_rows(self) -> list[list[str]]:
        self.expand_order_table()
        rows: list[list[str]] = []
        for row in self.page.locator("table tbody tr").all():
            rows.append(row.locator("td").all_inner_texts())
        return rows
