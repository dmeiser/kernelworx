"""Browser reports page object — the two report surfaces of the reports reorg.

Covers the two report surfaces and the exports they pin:

* **Unit reports** (``/units/:unitId/reports[/:unitCampaignId]``) — the unit
  admin's three report tabs (``UnitReportsPanel.tsx`` via
  ``UnitReportsSection.tsx``): Show & Sell, Seller Report, and Inventory &
  Council Needs, each with its CSV/XLSX download buttons and the
  council-need basis chip.  The campaign segment is the unit campaign's
  bare UUID (the page re-composes the ``UC#`` composite internally), so
  the URL never carries ``UC%23``.
* **Scout report** (``/scouts/:profileId/campaigns/:campaignId/reports``) —
  the participant-safe Scout Campaign report (``ReportsPage.tsx``): the
  summary KPI cards and chips, the Customer Orders table (who ordered
  what), the Unit Show & Sell Breakdown tables (zero finalization
  identifiers), and the summary CSV / six-sheet workbook exports.

Every selector here is a ``data-testid`` or table ``aria-label`` pinned by
the reports contract — the suite asserts the contract's shapes.

The XLSX parsers are stdlib-only (``zipfile`` + ``xml.etree.ElementTree``):
the community ``xlsx`` writer emits ``t="str"`` cells (text in ``<v>``),
plain numeric cells (no ``t``), inline strings, and — when present — a
shared-strings table; :func:`parse_xlsx_sheets` handles all four shapes.
"""

import csv
import urllib.parse
import xml.etree.ElementTree as ElementTree
import zipfile
from pathlib import Path

from playwright.sync_api import Locator, Page, expect

from .base_page import BasePage

# cspell:ignore rels


class BrowserReportsPage(BasePage):
    """Page object for the unit-reports and scout-report routes.

    Drives the three unit report tabs, the council-need basis chip, the
    generation timestamp, and every pinned export button; :meth:`download`
    captures one export through ``page.expect_download()`` and saves it
    under the caller's path.  The unit surface is reached through
    :meth:`goto` (the route pins the unit + campaign selection as clean
    path segments) and the scout surface through :meth:`goto_scout_report`
    (the route pins the profile + campaign selection — no in-page pickers).
    """

    # Unit report tabs (UnitReportsPanel); the tab names double as the
    # ``unit-report-tab-<name>`` testid suffixes.
    TAB_SHOW_SELL: str = "show-sell"
    TAB_SELLER: str = "seller"
    TAB_INVENTORY: str = "inventory"

    # Council-need basis chip (Inventory & Council Needs tab).
    _BASIS_CHIP: str = "council-need-basis-chip"

    # Generation timestamp (the unit report header bar).
    _GENERATED_AT: str = "report-generated-at"

    # Export buttons (pinned test ids).
    _DL_SHOW_SELL_CSV: str = "download-show-sell-csv"
    _DL_SHOW_SELL_XLSX: str = "download-show-sell-xlsx"
    _DL_SELLER_CSV: str = "download-seller-csv"
    _DL_ORDER_DETAILS_CSV: str = "download-order-details-csv"
    _DL_SELLER_XLSX: str = "download-seller-xlsx"
    _DL_INVENTORY_CSV: str = "download-inventory-csv"
    _DL_INVENTORY_XLSX: str = "download-inventory-xlsx"
    _DL_SCOUT_CSV: str = "download-scout-csv"
    _DL_SCOUT_XLSX: str = "download-scout-xlsx"

    _ROW_TIMEOUT_MS: int = 10_000
    _SETTLE_TIMEOUT_MS: int = 15_000

    def __init__(self, page: Page) -> None:
        """Store the Playwright Page instance."""
        super().__init__(page)

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def goto(self, unit_id: str, unit_campaign_id: str = "") -> None:
        """Navigate to the unit-reports route and wait for the page to load.

        The selection rides clean path segments (zero query strings):
        ``/units/:unitId/reports/:unitCampaignId`` carries the unit
        campaign's BARE UUID in the last segment (the page re-composes the
        ``UC#`` composite internally, so the URL never carries ``UC%23``);
        with only ``unit_id`` the campaign-less ``/units/:unitId/reports``
        route is used and the page picks the campaign deterministically.
        Both ids are URL-encoded.

        Args:
            unit_id: The unit's id (the route's ``unitId`` param).
            unit_campaign_id: The unit campaign's id — bare UUID or ``UC#``
                composite; the bare UUID segment is used.
        """
        enc_unit = urllib.parse.quote(unit_id, safe="")
        path = f"/units/{enc_unit}/reports"
        if unit_campaign_id:
            bare_campaign = unit_campaign_id.rsplit("#", 1)[-1]
            enc_campaign = urllib.parse.quote(bare_campaign, safe="")
            path = f"{path}/{enc_campaign}"
        self.navigate(path)
        self.wait_for_loading()

    def goto_scout_report(self, profile_id: str, campaign_id: str) -> None:
        """Navigate to the scout campaign report and wait for the page to load.

        ``/scouts/:profileId/campaigns/:campaignId/reports`` — the route
        pins the seller profile + campaign selection as clean path segments
        (no in-page pickers).  Both ids may arrive in bare or
        ``PROFILE#``/``CAMPAIGN#``-prefixed spelling; the bare id is the URL
        segment.  Both are URL-encoded.

        Args:
            profile_id: The seller profile's id.
            campaign_id: The seller campaign's id.
        """
        enc_profile = urllib.parse.quote(profile_id.rsplit("#", 1)[-1], safe="")
        enc_campaign = urllib.parse.quote(campaign_id.rsplit("#", 1)[-1], safe="")
        self.navigate(f"/scouts/{enc_profile}/campaigns/{enc_campaign}/reports")
        self.wait_for_loading()

    def _click_testid(self, test_id: str) -> None:
        """Click the element carrying *test_id* and wait for the refetch.

        Args:
            test_id: The element's pinned ``data-testid``.
        """
        locator = self.page.locator(f'[data-testid="{test_id}"]')
        expect(locator).to_be_visible(timeout=self._ROW_TIMEOUT_MS)
        locator.click()
        self.wait_for_loading()

    def switch_to_unit_tab(self, tab: str) -> None:
        """Click one of the three unit report tabs.

        Args:
            tab: One of :attr:`TAB_SHOW_SELL`, :attr:`TAB_SELLER`,
                or :attr:`TAB_INVENTORY`.
        """
        self._click_testid(f"unit-report-tab-{tab}")

    def refresh(self) -> None:
        """Click the header bar's *Refresh* button and wait for the refetch."""
        self.get_by_role_button("Refresh").click()
        self.wait_for_loading()

    # ------------------------------------------------------------------
    # State queries
    # ------------------------------------------------------------------

    def basis_chip_text(self) -> str:
        """Return the council-need basis chip's label text.

        Returns:
            The chip's inner text (e.g. ``Primary Basis: Physical Stock``).
        """
        return self.page.locator(f'[data-testid="{self._BASIS_CHIP}"]').first.inner_text()

    def generated_at_text(self) -> str:
        """Return the unit report header's *Generated at* line.

        Returns:
            The header's inner text (``Generated at: <timestamp>``).
        """
        return self.page.locator(f'[data-testid="{self._GENERATED_AT}"]').first.inner_text()

    def display_table(self, aria_label: str) -> Locator:
        """Return the report table carrying the MUI *aria_label*.

        Args:
            aria_label: The table's accessible label (e.g. ``Seller summaries``).

        Returns:
            Locator for the ``<table>`` element.
        """
        return self.page.locator(f'table[aria-label="{aria_label}"]')

    def display_headers(self, aria_label: str) -> list[str]:
        """Return the table's header cells as text.

        Args:
            aria_label: The table's accessible label.

        Returns:
            The header row's cell texts in column order.
        """
        return self.display_table(aria_label).locator("thead tr th").all_inner_texts()

    def display_rows(self, aria_label: str) -> list[list[str]]:
        """Return every data row's cells as stripped text.

        Args:
            aria_label: The table's accessible label.

        Returns:
            One list per ``tbody`` row, cells stripped.
        """
        rows = self.display_table(aria_label).locator("tbody tr")
        return [[cell.strip() for cell in row.locator("td").all_inner_texts()] for row in rows.all()]

    def display_row(self, aria_label: str, key: str, column: int = 0) -> list[str]:
        """Return the data row whose *column* cell equals *key*.

        Args:
            aria_label: The table's accessible label.
            key: The cell text to match (exact, after stripping).
            column: Zero-based column index to match on.

        Returns:
            The row's stripped cell texts.

        Raises:
            AssertionError: When no row carries *key* in *column*.
        """
        for cells in self.display_rows(aria_label):
            if len(cells) > column and cells[column] == key:
                return cells
        raise AssertionError(f"No row in the {aria_label!r} table has {key!r} in column {column}")

    # ------------------------------------------------------------------
    # Downloads
    # ------------------------------------------------------------------

    def download(self, test_id: str, dest: str | Path) -> Path:
        """Click the export button carrying *test_id* and save the download.

        Args:
            test_id: The export button's pinned ``data-testid``.
            dest: Destination path for the downloaded file.

        Returns:
            The resolved destination path.
        """
        button = self.page.locator(f'[data-testid="{test_id}"]')
        expect(button).to_be_visible(timeout=self._ROW_TIMEOUT_MS)
        path = Path(dest)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.page.expect_download() as download_info:
            button.click()
        download = download_info.value
        download.save_as(str(path))
        return path

    def download_show_sell_csv(self, dest: str | Path) -> Path:
        """Download the Show & Sell tab's CSV export to *dest*."""
        return self.download(self._DL_SHOW_SELL_CSV, dest)

    def download_show_sell_xlsx(self, dest: str | Path) -> Path:
        """Download the Show & Sell tab's XLSX export to *dest*."""
        return self.download(self._DL_SHOW_SELL_XLSX, dest)

    def download_seller_csv(self, dest: str | Path) -> Path:
        """Download the Seller Report tab's summary CSV export to *dest*."""
        return self.download(self._DL_SELLER_CSV, dest)

    def download_order_details_csv(self, dest: str | Path) -> Path:
        """Download the Seller Report tab's order-details CSV export to *dest*."""
        return self.download(self._DL_ORDER_DETAILS_CSV, dest)

    def download_seller_xlsx(self, dest: str | Path) -> Path:
        """Download the Seller Report tab's XLSX export to *dest*."""
        return self.download(self._DL_SELLER_XLSX, dest)

    def download_inventory_csv(self, dest: str | Path) -> Path:
        """Download the Inventory & Council Needs tab's CSV export to *dest*."""
        return self.download(self._DL_INVENTORY_CSV, dest)

    def download_inventory_xlsx(self, dest: str | Path) -> Path:
        """Download the Inventory & Council Needs tab's XLSX export to *dest*."""
        return self.download(self._DL_INVENTORY_XLSX, dest)

    def download_scout_csv(self, dest: str | Path) -> Path:
        """Download the Scout Campaign report's summary CSV export to *dest*."""
        return self.download(self._DL_SCOUT_CSV, dest)

    def download_scout_xlsx(self, dest: str | Path) -> Path:
        """Download the Scout Campaign report's XLSX export to *dest*."""
        return self.download(self._DL_SCOUT_XLSX, dest)


# ---------------------------------------------------------------------------
# Export parsers (stdlib only — no openpyxl, no third-party deps)
# ---------------------------------------------------------------------------


def parse_csv_rows(path: str | Path) -> list[list[str]]:
    """Parse a downloaded report CSV into rows of cell text.

    The exporter quotes every cell and joins rows with newlines (no trailing
    newline), which the stdlib ``csv`` reader consumes as-is; the formula
    cells' leading apostrophe survives the round trip verbatim.

    Args:
        path: The downloaded ``.csv`` file's path.

    Returns:
        One list per row; the first row is the header row.
    """
    with Path(path).open(encoding="utf-8", newline="") as handle:
        return list(csv.reader(handle))


def _local_name(tag: str) -> str:
    """The tag's local name (namespace prefix stripped).

    Args:
        tag: An ElementTree tag, possibly namespace-qualified.

    Returns:
        The segment after the ``}``, or the tag unchanged.
    """
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _attribute(element: ElementTree.Element, name: str) -> str | None:
    """Return *element*'s attribute whose local name is *name*, if any.

    Local-name matching keeps the parser namespace-agnostic: the workbook's
    ``r:id`` lives in the officeDocument relationships namespace while the
    relationship members live in the package one, and neither URI is pinned
    here.

    Args:
        element: The XML element to inspect.
        name: The attribute's local name (e.g. ``r``, ``t``, ``Id``).

    Returns:
        The attribute value, or ``None`` when absent.
    """
    for key, value in element.attrib.items():
        if _local_name(key) == name:
            return value
    return None


def _child(element: ElementTree.Element, local_name: str) -> ElementTree.Element | None:
    """Return *element*'s first direct child with local name *local_name*.

    Args:
        element: The XML element to search.
        local_name: The child's local name (e.g. ``v``, ``is``).

    Returns:
        The child element, or ``None`` when absent.
    """
    for child in element:
        if _local_name(child.tag) == local_name:
            return child
    return None


def _descendant_text(element: ElementTree.Element, local_name: str) -> str:
    """Concatenate every descendant *local_name* element's text.

    Shared-string and inline-string cells may carry rich-text runs (several
    ``<t>`` elements per cell); the concatenation reassembles the cell.

    Args:
        element: The XML element whose descendants are collected.
        local_name: The descendant's local name (``t`` for text runs).

    Returns:
        The concatenated text (``""`` when nothing is found).
    """
    return "".join(node.text or "" for node in element.iter() if _local_name(node.tag) == local_name)


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    """The workbook's shared strings table (empty when the writer omits it).

    Args:
        archive: The open workbook archive.

    Returns:
        One entry per ``<si>`` element, its ``<t>`` runs concatenated.
    """
    member = "xl/sharedStrings.xml"
    if member not in archive.namelist():
        return []
    root = ElementTree.fromstring(archive.read(member))
    return [_descendant_text(item, "t") for item in root.iter() if _local_name(item.tag) == "si"]


def _sheet_members(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    """Each workbook sheet as ``(name, archive member)`` in workbook order.

    The sheet's ``r:id`` resolves through ``xl/_rels/workbook.xml.rels`` to
    the worksheet member (``worksheets/sheetN.xml`` relative to ``xl/``);
    an id with no relationship entry falls back to the ordinal member name.

    Args:
        archive: The open workbook archive.

    Returns:
        Tuples of the sheet's display name and its zip member path.
    """
    workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    sheets = [element for element in workbook.iter() if _local_name(element.tag) == "sheet"]
    relationships: dict[str, str] = {}
    rel_member = "xl/_rels/workbook.xml.rels"
    if rel_member in archive.namelist():
        rels_root = ElementTree.fromstring(archive.read(rel_member))
        for element in rels_root.iter():
            if _local_name(element.tag) == "Relationship":
                identifier = _attribute(element, "Id") or ""
                relationships[identifier] = _attribute(element, "Target") or ""
    members = set(archive.namelist())
    result: list[tuple[str, str]] = []
    for index, sheet in enumerate(sheets, start=1):
        name = _attribute(sheet, "name") or f"Sheet{index}"
        target = relationships.get(_attribute(sheet, "id") or "", "")
        candidate = target.lstrip("/")
        if candidate and not candidate.startswith("xl/"):
            candidate = f"xl/{candidate}"
        if not candidate or candidate not in members:
            candidate = f"xl/worksheets/sheet{index}.xml"
        result.append((name, candidate))
    return result


def _column_index(reference: str) -> int:
    """The zero-based column index a cell reference's letters encode.

    Args:
        reference: A cell reference like ``B3`` (letters optional trailing).

    Returns:
        The column index (``A`` -> 0, ``B`` -> 1, ``AA`` -> 26).
    """
    index = 0
    for character in reference:
        if character.isalpha():
            index = index * 26 + (ord(character.upper()) - ord("A") + 1)
        else:
            break
    return index - 1


def _cell_text(cell: ElementTree.Element, shared: list[str]) -> str:
    """One worksheet cell's text, resolving each cell-type shape.

    ``t="s"`` indexes the shared strings table, ``t="inlineStr"`` carries
    ``<is><t>`` runs, ``t="str"`` (the community xlsx writer's shape for
    every string cell) and plain numeric cells carry ``<v>``.  Numbers stay
    raw text — the reports' money cells are pre-formatted strings, so no
    numeric coercion belongs in the parser.

    Args:
        cell: The ``<c>`` element.
        shared: The workbook's shared strings table.

    Returns:
        The cell's text (``""`` for empty or unresolvable cells).
    """
    kind = _attribute(cell, "t") or ""
    if kind == "s":
        value = _child(cell, "v")
        if value is None or value.text is None:
            return ""
        try:
            index = int(value.text)
        except ValueError:
            return ""
        return shared[index] if 0 <= index < len(shared) else ""
    if kind == "inlineStr":
        runs = _child(cell, "is")
        return _descendant_text(runs, "t") if runs is not None else ""
    value = _child(cell, "v")
    return value.text if value is not None and value.text is not None else ""


def _worksheet_rows(archive: zipfile.ZipFile, member: str, shared: list[str]) -> list[list[str]]:
    """One worksheet's rows: every cell resolved, gaps filled with empty strings.

    Args:
        archive: The open workbook archive.
        member: The worksheet's zip member path.
        shared: The workbook's shared strings table.

    Returns:
        One list per ``<row>`` element, cells padded to the row's width.
    """
    root = ElementTree.fromstring(archive.read(member))
    rows: list[list[str]] = []
    for row in root.iter():
        if _local_name(row.tag) != "row":
            continue
        cells: dict[int, str] = {}
        next_column = 0
        for cell in row:
            if _local_name(cell.tag) != "c":
                continue
            reference = _attribute(cell, "r")
            column = _column_index(reference) if reference else next_column
            cells[column] = _cell_text(cell, shared)
            next_column = column + 1
        width = (max(cells) + 1) if cells else 0
        rows.append([cells.get(position, "") for position in range(width)])
    return rows


def parse_xlsx_sheets(path: str | Path) -> dict[str, list[list[str]]]:
    """Parse a downloaded report workbook into ``{sheet name: rows}``.

    Stdlib-only (``zipfile`` + ``xml.etree.ElementTree``): the sheet names
    come from ``xl/workbook.xml``, their members resolve through the package
    relationships, and every cell resolves through :func:`_cell_text` — the
    community xlsx writer emits ``t="str"`` text cells and plain numeric
    cells; shared strings and inline strings are handled when present.

    Args:
        path: The downloaded ``.xlsx`` file's path.

    Returns:
        Sheet name to its rows; the first row of each sheet is the header.
    """
    with zipfile.ZipFile(Path(path)) as archive:
        shared = _shared_strings(archive)
        sheets: dict[str, list[list[str]]] = {}
        for name, member in _sheet_members(archive):
            sheets[name] = _worksheet_rows(archive, member, shared)
    return sheets
