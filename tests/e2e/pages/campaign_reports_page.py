from pathlib import Path

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage


class CampaignReportsPage(BasePage):
    PATH: str = "/campaign-reports"

    _SHARED_CAMPAIGN_LABEL: str = "Shared Campaign"
    _GENERATE_REPORT_BTN: str = "Generate Report"

    _UNIT_SUMMARY_BTN: str = "Unit Summary"
    _SELLER_REPORT_BTN: str = "Seller Report"
    _ORDER_DETAILS_BTN: str = "Order Details"

    _UNIT_OVERVIEW_HEADING: str = "Unit Overview"
    _TOP_SELLERS_HEADING: str = "Top Sellers"
    _SELLER_REPORT_HEADING: str = "Seller Report"
    _ALL_ORDERS_HEADING: str = "All Orders"
    _EXPORT_TO_EXCEL_BTN: str = "Export to Excel"

    def __init__(self, page: Page) -> None:
        super().__init__(page)

    def goto(self) -> None:
        self.navigate(self.PATH)
        self.wait_for_loading()

    def _shared_campaign_select(self) -> Locator:
        return self.page.get_by_role("combobox", name=self._SHARED_CAMPAIGN_LABEL, exact=True)

    def _generate_report_button(self) -> Locator:
        return self.get_by_role_button(self._GENERATE_REPORT_BTN)

    def _unit_summary_button(self) -> Locator:
        return self.get_by_role_button(self._UNIT_SUMMARY_BTN)

    def _seller_report_button(self) -> Locator:
        return self.get_by_role_button(self._SELLER_REPORT_BTN)

    def _order_details_button(self) -> Locator:
        return self.get_by_role_button(self._ORDER_DETAILS_BTN)

    def _report_header(self) -> Locator:
        return self.page.locator("div.MuiPaper-root").filter(has=self.page.locator("h5")).first

    def _section_heading(self, text: str) -> Locator:
        return self.page.locator("h6", has_text=text)

    def _data_table(self) -> Locator:
        return self.page.locator("table").first

    def is_visible(self) -> bool:
        return self.page.get_by_text("Shared Campaign Reports").first.is_visible()

    def can_generate_report(self) -> bool:
        btn = self._generate_report_button()
        return bool(btn.is_visible() and btn.is_enabled())

    def report_header_is_visible(self) -> bool:
        return bool(self._report_header().is_visible())

    def unit_summary_is_visible(self) -> bool:
        overview = self._section_heading(self._UNIT_OVERVIEW_HEADING)
        top_sellers = self._section_heading(self._TOP_SELLERS_HEADING)
        cards_visible = (
            self.page.get_by_text("Total Sellers").first.is_visible()
            and self.page.get_by_text("Total Orders").first.is_visible()
            and self.page.get_by_text("Total Sales").first.is_visible()
        )
        return bool(overview.first.is_visible() and top_sellers.first.is_visible() and cards_visible)

    def seller_report_is_visible(self) -> bool:
        heading = self._section_heading(self._SELLER_REPORT_HEADING)
        return bool(heading.first.is_visible() and self._data_table().is_visible())

    def order_details_is_visible(self) -> bool:
        heading = self._section_heading(self._ALL_ORDERS_HEADING)
        return bool(heading.first.is_visible() and self._data_table().is_visible())

    def get_rollup_value(self, label: str) -> str:
        label_el = self.page.get_by_text(label, exact=True)
        if not label_el.is_visible():
            return ""
        return label_el.locator("xpath=../h4").inner_text()

    def get_top_sellers_row_count(self) -> int:
        section = self.page.locator("div.MuiPaper-root").filter(
            has=self.page.get_by_role("heading", name=self._TOP_SELLERS_HEADING)
        )
        if not section.is_visible():
            return 0
        rows = section.locator("table tbody tr")
        return rows.count()

    def get_active_table_row_count(self) -> int:
        table = self._data_table()
        if not table.is_visible():
            return 0
        return table.locator("tbody tr").count()

    def get_active_table_cell_texts(self, column_header: str) -> list[str]:
        table = self._data_table()
        if not table.is_visible():
            return []
        headers = table.locator("thead th").all_inner_texts()
        try:
            col_index = headers.index(column_header)
        except ValueError:
            return []
        cells = table.locator(f"tbody tr td:nth-child({col_index + 1})")
        return cells.all_inner_texts()

    def select_campaign_by_code(self, code: str) -> None:
        self._shared_campaign_select().click()
        listbox = self.page.get_by_role("listbox")
        expect(listbox).to_be_visible(timeout=5_000)
        option = listbox.locator(f'[role="option"][data-value="{code}"]')
        expect(option).to_be_visible(timeout=5_000)
        option.click()
        expect(listbox).to_be_hidden(timeout=5_000)
        self.wait_for_loading()

    def generate_report(self) -> None:
        self._generate_report_button().click()
        self.wait_for_loading()

    def switch_to_unit_summary(self) -> None:
        self._unit_summary_button().click()
        self.wait_for_loading()

    def switch_to_seller_report(self) -> None:
        self._seller_report_button().click()
        self.wait_for_loading()

    def switch_to_order_details(self) -> None:
        self._order_details_button().click()
        self.wait_for_loading()

    def export_seller_report(self) -> None:
        section = self.page.locator("div.MuiPaper-root").filter(
            has=self.page.get_by_role("heading", name=self._SELLER_REPORT_HEADING)
        )
        section.get_by_role("button", name=self._EXPORT_TO_EXCEL_BTN, exact=True).click()

    def export_order_details(self) -> None:
        section = self.page.locator("div.MuiPaper-root").filter(
            has=self.page.get_by_role("heading", name=self._ALL_ORDERS_HEADING)
        )
        section.get_by_role("button", name=self._EXPORT_TO_EXCEL_BTN, exact=True).click()

    def _export_section_download(self, section_heading: str, dest: str | Path) -> Path:
        path = Path(dest)
        path.parent.mkdir(parents=True, exist_ok=True)
        section = self.page.locator("div.MuiPaper-root").filter(
            has=self.page.get_by_role("heading", name=section_heading)
        )
        button = section.get_by_role("button", name=self._EXPORT_TO_EXCEL_BTN, exact=True)
        with self.page.expect_download() as download_info:
            button.click()
        download = download_info.value
        download.save_as(str(path))
        return path

    def download_seller_report_to(self, path: str | Path) -> Path:
        return self._export_section_download(self._SELLER_REPORT_HEADING, path)

    def download_order_details_to(self, path: str | Path) -> Path:
        return self._export_section_download(self._ALL_ORDERS_HEADING, path)
