# cspell:ignore cust kw PRODID rels securitypolicyviolation tzid Unneutralized
from __future__ import annotations

import csv
import io
import os
import re
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.floci_helpers import (
    CleanupTracker,
    browser_account_id,
    browser_api_fetch,
    run_axe_aaa,
    seg,
)
from tests.e2e.ui_geometry import assert_clean_url

_CARAMEL_CENTS = 3000
_BUTTER_CENTS = 2000
_FORMULA_PAYLOAD = "=SUM(A1:A2)"
_NEUTRALIZED_FORMULA = "'=SUM(A1:A2)"
_UNIT_SUBTAB_TESTIDS = {
    "show-sell": "unit-report-tab-show-sell",
    "seller": "unit-report-tab-seller",
    "inventory": "unit-report-tab-inventory",
    "we-owe": "unit-report-tab-we-owe",
}
_UNIT_SUBTAB_LABELS = ["Show & Sell", "Seller Report", "Inventory & Council Needs", "We Owe"]
_SCOUT_TABLE_TITLES = [
    "Individual Sales Summary",
    "Approved Show & Sell Credits",
    "Pending Show & Sell Hours",
    "Scout Custody",
    "My Show & Sell Shifts",
]
_SCOUT_XLSX_SHEETS = [
    "Individual Sales",
    "Approved Credits",
    "Pending Hours",
    "Scout Custody",
    "Show & Sell Shifts",
]
_FORMULA_LEADERS = ("=", "+", "-", "@", "\t", "\r", "\n")
_CURRENCY_RE = re.compile(r"^-\$[0-9,]+\.[0-9]{2}$|^\$[0-9,]+\.[0-9]{2}$")


@dataclass
class SeededReportScenario:
    unit_id: str
    uc_id: str
    catalog_id: str
    caramel_id: str
    butter_id: str
    scout1_profile_id: str
    scout2_profile_id: str
    scout1_seller_name: str
    scout2_seller_name: str
    scout1_campaign_id: str
    scout2_campaign_id: str
    event_id: str
    event_location: str
    slot_id: str
    pool_cents: int
    scout1_v1_credit_cents: int
    scout2_v1_credit_cents: int
    scout1_v2_credit_cents: int
    scout2_v2_credit_cents: int
    actual_cash_cents: int
    scout1_d2d_total_cents: int


class _PageGuards:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        page.add_init_script(
            """
            window.__kwCspViolations = [];
            window.addEventListener('securitypolicyviolation', (event) => {
                window.__kwCspViolations.push({
                    directive: event.violatedDirective,
                    blockedURI: event.blockedURI,
                    sample: event.sample || '',
                });
            });
            """
        )

        def _on_console(msg: Any) -> None:
            if msg.type == "error":
                self.console_errors.append(str(msg.text))

        def _on_page_error(exc: Any) -> None:
            self.page_errors.append(str(exc))

        page.on("console", _on_console)
        page.on("pageerror", _on_page_error)

    def assert_strict_csp_and_clean(self) -> None:
        meta = self.page.locator('meta[http-equiv="Content-Security-Policy"]').first
        assert meta.count() == 1, "CSP meta tag missing"
        content = meta.get_attribute("content") or ""
        assert "style-src 'self'" in content, f"Missing style-src 'self' in CSP: {content}"
        assert "'unsafe-inline'" not in content, f"Unsafe-inline present in CSP: {content}"
        violations = self.page.evaluate("() => window.__kwCspViolations || []")
        assert not violations, f"CSP violations observed: {violations}"
        assert not self.page_errors, f"Uncaught page errors: {self.page_errors}"
        assert not self.console_errors, f"Browser console errors: {self.console_errors}"


def _base_url() -> str:
    return os.getenv("E2E_BASE_URL", "https://localhost:5173").rstrip("/")


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fmt_usd(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return f"{sign}${whole:,}.{frac:02d}"


def _currency_cents(text: str) -> int | None:
    s = text.strip()
    if not _CURRENCY_RE.match(s):
        return None
    neg = s.startswith("-")
    raw = s.lstrip("-").lstrip("$").replace(",", "")
    whole, frac = raw.split(".")
    value = int(whole) * 100 + int(frac)
    return -value if neg else value


def _sanitize_export_cell(text: str) -> str:
    if _CURRENCY_RE.match(text):
        return text
    if text and (text[0] in _FORMULA_LEADERS or (text[:1].isspace() and text.lstrip()[:1] in _FORMULA_LEADERS)):
        return f"'{text}"
    return text


def _export_expected_rows(screen_rows: list[list[str]]) -> list[list[str]]:
    return [[_sanitize_export_cell(cell) for cell in row] for row in screen_rows]


def _read_csv_rows(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def _xlsx_column_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha())
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx - 1


def _xlsx_cell_text(cell: ET.Element, shared_strings: list[str]) -> str:
    tag_type = cell.attrib.get("t", "n")
    if tag_type == "inlineStr":
        return "".join(el.text or "" for el in cell.iter() if el.tag.endswith("}t") or el.tag == "t")
    v_text = ""
    for child in cell:
        if child.tag.endswith("}v") or child.tag == "v":
            v_text = child.text or ""
            break
    if tag_type == "s":
        return shared_strings[int(v_text)] if v_text else ""
    if tag_type in ("str", "e"):
        return v_text
    if not v_text:
        return ""
    dec = Decimal(v_text)
    return str(int(dec)) if dec == dec.to_integral_value() else format(dec.normalize(), "f")


def _read_xlsx_workbook(path: Path) -> list[tuple[str, list[list[str]]]]:
    sheets: list[tuple[str, list[list[str]]]] = []
    with zipfile.ZipFile(path) as archive:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            ss_root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for si in ss_root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    shared.append("".join(el.text or "" for el in si.iter() if el.tag.endswith("}t") or el.tag == "t"))
        rel_targets: dict[str, str] = {}
        rel_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        for rel in rel_root:
            rel_id = rel.attrib.get("Id", "")
            target = rel.attrib.get("Target", "")
            if target.startswith("/"):
                rel_targets[rel_id] = target.lstrip("/")
            else:
                rel_targets[rel_id] = f"xl/{target.lstrip('./')}"

        wb_root = ET.fromstring(archive.read("xl/workbook.xml"))
        rel_ids: dict[str, str] = {}
        for sheet in wb_root.iter():
            local = sheet.tag.rsplit("}", 1)[-1]
            if local != "sheet":
                continue
            for attr_key, attr_val in sheet.attrib.items():
                if attr_key == "id" or attr_key.endswith("}id"):
                    rel_ids[sheet.attrib["name"]] = attr_val
        for sheet in wb_root.iter():
            if not (sheet.tag.endswith("}sheet") or sheet.tag == "sheet"):
                continue
            name = sheet.attrib["name"]
            target = rel_targets[rel_ids[name]]
            if not target.startswith("xl/"):
                target = f"xl/{target}"
            ws_root = ET.fromstring(archive.read(target))
            rows: list[list[str]] = []
            for row_el in ws_root.iter():
                if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                    continue
                values: dict[int, str] = {}
                for cell in row_el:
                    if not (cell.tag.endswith("}c") or cell.tag == "c"):
                        continue
                    ref = cell.attrib.get("r", "")
                    col_idx = _xlsx_column_index(ref) if ref else len(values)
                    values[col_idx] = _xlsx_cell_text(cell, shared)
                width = max(values.keys(), default=-1) + 1
                rows.append([values.get(i, "") for i in range(width)])
            sheets.append((name, rows))
    return sheets


def _pad_rows(rows: list[list[str]], width: int) -> list[list[str]]:
    return [(row + [""] * width)[:width] for row in rows]


def _screen_table_rows(viewer: Locator, table_index: int = 0) -> tuple[str, list[list[str]]]:
    section = viewer.locator("section.kw-report-table-section").nth(table_index)
    title = section.locator("h6.kw-h6").inner_text().strip()
    table = section.locator("table.kw-table")
    headers = [cell.inner_text() for cell in table.locator("thead th").all()]
    body_rows = [[cell.inner_text() for cell in row.locator("td").all()] for row in table.locator("tbody tr").all()]
    footer_rows = [[cell.inner_text() for cell in row.locator("td").all()] for row in table.locator("tfoot tr").all()]
    return title, [headers, *body_rows, *footer_rows]


def _assert_numeric_and_currency_totals(rows: list[list[str]]) -> None:
    headers, body, footer = rows[0], rows[1:-1], rows[-1]
    assert footer and footer[0].startswith("Total"), f"Expected Total footer in {headers}: {footer}"
    for col in range(1, len(headers)):
        body_vals = [r[col].strip() for r in body]
        foot_val = footer[col].strip()
        foot_cents = _currency_cents(foot_val)
        if foot_cents is not None and body_vals and all(_currency_cents(v) is not None for v in body_vals):
            assert foot_cents == sum(_currency_cents(v) or 0 for v in body_vals), (
                f"Currency footer mismatch in {headers[col]}: {foot_cents} != sum({body_vals})"
            )
        elif re.fullmatch(r"-?\d+", foot_val or "") and body_vals and all(re.fullmatch(r"-?\d+", v) for v in body_vals):
            assert int(foot_val) == sum(int(v) for v in body_vals), (
                f"Integer footer mismatch in {headers[col]}: {foot_val} != sum({body_vals})"
            )


def _assert_no_xlsx_formulas(path: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        for member in archive.namelist():
            if member.startswith("xl/worksheets/") and member.endswith(".xml"):
                root = ET.fromstring(archive.read(member))
                formulas = [el for el in root.iter() if el.tag.endswith("}f") or el.tag == "f"]
                assert not formulas, f"Formula cells present in {member}: {[el.text for el in formulas]}"


def _download_table_csv(
    viewer: Locator,
    page: Page,
    tmp_path: Path,
    test_id: str,
    expected_filename: str,
    label: str,
) -> tuple[Path, list[list[str]]]:
    with page.expect_download(timeout=20_000) as info:
        viewer.get_by_test_id(test_id).click()
    download = info.value
    assert download.suggested_filename == expected_filename, (
        f"{label}: expected filename {expected_filename!r}, got {download.suggested_filename!r}"
    )
    path = tmp_path / f"{label}-{test_id}.csv"
    download.save_as(path)
    return path, _read_csv_rows(path)


def _download_table_xlsx(
    viewer: Locator,
    page: Page,
    tmp_path: Path,
    test_id: str,
    expected_filename: str,
    label: str,
) -> tuple[Path, list[tuple[str, list[list[str]]]]]:
    with page.expect_download(timeout=20_000) as info:
        viewer.get_by_test_id(test_id).click()
    download = info.value
    assert download.suggested_filename == expected_filename, (
        f"{label}: expected filename {expected_filename!r}, got {download.suggested_filename!r}"
    )
    path = tmp_path / f"{label}-{test_id}.xlsx"
    download.save_as(path)
    return path, _read_xlsx_workbook(path)


def _summary_chips(viewer: Locator) -> dict[str, str]:
    labels = [t.strip() for t in viewer.locator(".kw-report-chip__label").all_inner_texts()]
    values = [t.strip() for t in viewer.locator(".kw-report-chip__value").all_inner_texts()]
    assert len(labels) == len(values), f"Chip label/value count mismatch: {labels} vs {values}"
    return dict(zip(labels, values))


def _totals_sheet_rows(chips: dict[str, str]) -> list[list[str]]:
    return [["Metric", "Value"], *[[k, v] for k, v in chips.items()]]


def _assert_quiet_viewer(viewer: Locator) -> None:
    expect(viewer.locator(".kw-callout--info")).to_have_count(0)
    expect(viewer.locator('[role="alert"]')).to_have_count(0)
    expect(viewer.locator('[data-testid="reports-retry"]')).to_have_count(0)


def _assert_table_no_pii_headers(rows: list[list[str]]) -> None:
    headers = rows[0]
    assert "Phone" not in headers and "Email" not in headers, f"PII headers found in report table: {headers}"


def _assert_csv_matches_prefix(
    csv_rows: list[list[str]],
    screen_rows: list[list[str]],
    expected_headers: list[str],
    label: str,
) -> None:
    assert csv_rows[0] == expected_headers, f"{label} CSV headers mismatch: {csv_rows[0]} != {expected_headers}"
    assert len(csv_rows) == len(screen_rows), f"{label} CSV row count mismatch: {len(csv_rows)} != {len(screen_rows)}"
    sanitized = _export_expected_rows(screen_rows)
    for idx, (csv_row, screen_row) in enumerate(zip(csv_rows[1:], sanitized[1:]), start=1):
        assert csv_row[: len(screen_row)] == screen_row, (
            f"{label} CSV row {idx} prefix mismatch:\nCSV={csv_row}\nSCREEN={screen_row}"
        )


def _assert_no_violations_aaa(page: Page, selector: str, label: str) -> None:
    violations = run_axe_aaa(page, selector)
    assert not violations, f"Axe WCAG AAA violations on {label} ({selector}): {violations}"


def _find_row_containing(rows: list[list[str]], value: str, col: int | None = None) -> list[str]:
    for row in rows[1:]:
        if col is not None and col < len(row) and row[col] == value:
            return row
        if col is None and value in row:
            return row
    raise AssertionError(f"Row with {value!r} (col={col}) not found in {rows}")


def _post_ok(page: Page, path: str, body: dict[str, Any], expected: tuple[int, ...] = (201,)) -> dict[str, Any]:
    status, payload = browser_api_fetch(page, "POST", path, body)
    assert status in expected, f"POST {path} failed ({status}): {payload}"
    assert isinstance(payload, dict), payload
    return payload


def _put_ok(page: Page, path: str, body: dict[str, Any]) -> dict[str, Any]:
    status, payload = browser_api_fetch(page, "PUT", path, body)
    assert status == 200, f"PUT {path} failed ({status}): {payload}"
    assert isinstance(payload, dict), payload
    return payload


def _patch_ok(page: Page, path: str, body: dict[str, Any]) -> dict[str, Any]:
    status, payload = browser_api_fetch(page, "PATCH", path, body)
    assert status == 200, f"PATCH {path} failed ({status}): {payload}"
    assert isinstance(payload, dict), payload
    return payload


def _api_event_version(page: Page, event_id: str) -> int:
    status, payload = browser_api_fetch(page, "GET", f"/api/v1/show-and-sells/{seg(event_id)}")
    assert status == 200, f"GET event failed ({status}): {payload}"
    return int(payload["event"]["version"])


def _seed_report_scenario(
    admin_page: Page,
    scout_page: Page,
    tracker: CleanupTracker,
    run: str | None = None,
) -> SeededReportScenario:
    run = run or uuid.uuid4().hex[:6]
    cat = _post_ok(
        admin_page,
        "/api/v1/catalogs",
        {
            "catalogName": f"E2E Phase6 Catalog {run}",
            "products": [
                {"productName": "Caramel", "priceCents": _CARAMEL_CENTS, "sortOrder": 1},
                {"productName": "Butter", "priceCents": _BUTTER_CENTS, "sortOrder": 2},
            ],
        },
    )
    catalog_id = tracker.track_catalog(str(cat["catalogId"]))
    by_name = {str(p["productName"]): str(p["productId"]) for p in cat["products"]}
    caramel_id, butter_id = by_name["Caramel"], by_name["Butter"]

    unit_num = (int(run[:6], 16) % 800_000) + 100_000
    unit = _post_ok(
        admin_page,
        "/api/v1/units",
        {
            "unitType": "Pack",
            "unitNumber": unit_num,
            "city": f"ReportCity{run}",
            "state": "CO",
            "timezone": "America/Denver",
        },
    )
    unit_id = tracker.track_unit(str(unit["unitId"]))

    uc = _post_ok(
        admin_page,
        f"/api/v1/units/{seg(unit_id)}/campaigns",
        {"campaignName": f"Report UC {run}", "campaignYear": 2026, "catalogId": catalog_id},
    )
    uc_id = tracker.track_unit_campaign(str(uc["unitCampaignId"]))
    join_code = str(uc["joinCode"])

    scout_owner_id = browser_account_id(scout_page)
    scout1_name = _FORMULA_PAYLOAD
    scout2_name = f"Scout Beta {run}"
    prof1 = _post_ok(scout_page, "/api/v1/profiles", {"sellerName": scout1_name})
    pid1 = tracker.track_profile(str(prof1["profileId"]), scout_owner_id)
    prof2 = _post_ok(scout_page, "/api/v1/profiles", {"sellerName": scout2_name})
    pid2 = tracker.track_profile(str(prof2["profileId"]), scout_owner_id)

    join1 = _post_ok(scout_page, "/api/v1/units/join", {"joinCode": join_code, "profileId": pid1}, expected=(200, 201))
    join2 = _post_ok(scout_page, "/api/v1/units/join", {"joinCode": join_code, "profileId": pid2}, expected=(200, 201))
    cid1, cid2 = str(join1["campaignId"]), str(join2["campaignId"])

    # Inventory: receipts, council on-order, and custody issue.
    rec_c = _post_ok(
        admin_page,
        f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/receipts",
        {"productId": caramel_id, "quantity": 20, "expectedVersion": 0},
    )
    _post_ok(
        admin_page,
        f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/receipts",
        {"productId": butter_id, "quantity": 10, "expectedVersion": 0},
    )
    caramel_ver = int(rec_c["balance"]["version"])
    coo = _patch_ok(
        admin_page,
        f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/council-on-order",
        {"productId": caramel_id, "quantityDelta": 8, "expectedVersion": caramel_ver},
    )
    caramel_ver = int(coo["balance"]["version"])
    status_cust, cust_body = browser_api_fetch(
        admin_page,
        "POST",
        f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/custody/issue",
        {
            "profileId": pid1,
            "productId": caramel_id,
            "quantity": 3,
            "expectedBalanceVersion": caramel_ver,
            "expectedCustodyVersion": 0,
        },
    )
    assert status_cust == 201, f"Custody issue failed ({status_cust}): {cust_body}"

    # Door-to-door Scout orders (Scout 1 carries formula-injection customerName).
    scout1_d2d = _post_ok(
        scout_page,
        f"/api/v1/campaigns/{seg(cid1)}/orders",
        {
            "customerName": _FORMULA_PAYLOAD,
            "orderDate": "2026-10-15",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": caramel_id, "quantity": 4}],
        },
    )
    scout1_d2d_total = int(scout1_d2d.get("totalAmountCents") or _CARAMEL_CENTS * 4)
    _post_ok(
        scout_page,
        f"/api/v1/campaigns/{seg(cid2)}/orders",
        {
            "customerName": f"Regular Door Buyer {run}",
            "orderDate": "2026-10-16",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": butter_id, "quantity": 2}],
        },
    )

    # Show & Sell event with immediate + We Owe sales, signups/work, v1 -> reopen -> v2.
    denver_tz = ZoneInfo("America/Denver")
    yesterday = (datetime.now(denver_tz) - timedelta(days=1)).date()
    window_start = datetime(yesterday.year, yesterday.month, yesterday.day, 9, 0, tzinfo=denver_tz).astimezone(UTC)
    window_end = datetime(yesterday.year, yesterday.month, yesterday.day, 12, 0, tzinfo=denver_tz).astimezone(UTC)
    base = window_end
    start_iso = _iso(window_start)
    end_iso = _iso(window_end)
    location = f"Phase 6 Booth {run}"
    ev = _post_ok(
        admin_page,
        f"/api/v1/show-and-sells/unit-campaigns/{seg(uc_id)}",
        {
            "locationName": location,
            "startAt": start_iso,
            "endAt": end_iso,
            "address": "500 Report Ave, Denver, CO",
            "splitMethod": "TIME_WORKED",
            "weOweEnabled": True,
            "productIds": [caramel_id, butter_id],
            "slots": [{"label": "Shift 1", "startAt": start_iso, "endAt": end_iso, "capacity": 5}],
        },
    )
    event = ev["event"]
    eid = tracker.track_event(str(event["showAndSellId"]))
    slot_id = str(event["slots"][0]["slotId"])
    ev_base = f"/api/v1/show-and-sells/{seg(eid)}"

    _put_ok(
        admin_page,
        f"{ev_base}/allocations",
        {
            "expectedVersion": _api_event_version(admin_page, eid),
            "allocations": [
                {"productId": caramel_id, "allocatedQty": 6},
                {"productId": butter_id, "allocatedQty": 5},
            ],
        },
    )
    for pid in (pid1, pid2):
        _post_ok(admin_page, f"{ev_base}/slots/{seg(slot_id)}/signups", {"profileId": pid})
    for pid, mins in ((pid1, 50), (pid2, 40)):
        status, payload = browser_api_fetch(
            admin_page,
            "PUT",
            f"{ev_base}/slots/{seg(slot_id)}/signups/{seg(pid)}/work",
            {"actualMinutes": mins, "expectedVersion": 1},
        )
        assert status == 200, f"Work confirm failed ({status}): {payload}"

    sale1 = _post_ok(
        admin_page,
        f"{ev_base}/sales",
        {
            "expectedVersion": _api_event_version(admin_page, eid),
            "saleAt": _iso(base - timedelta(hours=2)),
            "paymentMethod": "Cash",
            "buyerName": f"Immediate Booth Buyer {run}",
            "items": [
                {"productId": caramel_id, "immediateQty": 1, "weOweQty": 0},
                {"productId": butter_id, "immediateQty": 1, "weOweQty": 0},
            ],
        },
    )
    sale2 = _post_ok(
        admin_page,
        f"{ev_base}/sales",
        {
            "expectedVersion": _api_event_version(admin_page, eid),
            "saleAt": _iso(base - timedelta(hours=2)),
            "paymentMethod": "Cash",
            "buyerName": _FORMULA_PAYLOAD,
            "buyerPhone": "3035550177",
            "buyerEmail": "we-owe-buyer@example.com",
            "items": [{"productId": butter_id, "immediateQty": 0, "weOweQty": 1}],
        },
    )
    for owe in sale2.get("createdWeOwe") or []:
        tracker.track_we_owe(str(owe["weOweId"]))

    pool_cents = int(sale1["sale"]["totalCents"]) + int(sale2["sale"]["totalCents"])
    total_minutes = 90
    b1 = (pool_cents * 50) // total_minutes
    b2 = (pool_cents * 40) // total_minutes
    unassigned = pool_cents - b1 - b2
    assert unassigned == 1, f"Expected 1 unassigned rounding cent, got {unassigned} (pool={pool_cents})"

    returns = [
        {"productId": caramel_id, "actualReturnQty": 5},
        {"productId": butter_id, "actualReturnQty": 5, "varianceReason": "Extra Butter box returned"},
    ]
    actual_cash_cents = 6000
    fin1 = _post_ok(
        admin_page,
        f"{ev_base}/finalize",
        {
            "expectedVersion": _api_event_version(admin_page, eid),
            "returnLines": returns,
            "actualCashCents": actual_cash_cents,
            "discrepancyExplanation": "Phase 6 E2E cash count",
            "roundingAssignments": {pid1: unassigned},
        },
        expected=(200,),
    )
    assert int(fin1["finalization"]["versionNumber"]) == 1, fin1

    reopen_status, reopen_body = browser_api_fetch(
        admin_page,
        "POST",
        f"{ev_base}/reopen",
        {
            "expectedVersion": _api_event_version(admin_page, eid),
            "reason": "Adjust rounding cent assignment for E2E",
        },
    )
    assert reopen_status == 200, f"Reopen failed ({reopen_status}): {reopen_body}"

    fin2 = _post_ok(
        admin_page,
        f"{ev_base}/finalize",
        {
            "expectedVersion": _api_event_version(admin_page, eid),
            "returnLines": returns,
            "actualCashCents": actual_cash_cents,
            "discrepancyExplanation": "Phase 6 E2E cash count",
            "roundingAssignments": {pid2: unassigned},
        },
        expected=(200,),
    )
    assert int(fin2["finalization"]["versionNumber"]) == 2, fin2

    return SeededReportScenario(
        unit_id=unit_id,
        uc_id=uc_id,
        catalog_id=catalog_id,
        caramel_id=caramel_id,
        butter_id=butter_id,
        scout1_profile_id=pid1,
        scout2_profile_id=pid2,
        scout1_seller_name=scout1_name,
        scout2_seller_name=scout2_name,
        scout1_campaign_id=cid1,
        scout2_campaign_id=cid2,
        event_id=eid,
        event_location=location,
        slot_id=slot_id,
        pool_cents=pool_cents,
        scout1_v1_credit_cents=b1 + unassigned,
        scout2_v1_credit_cents=b2,
        scout1_v2_credit_cents=b1,
        scout2_v2_credit_cents=b2 + unassigned,
        actual_cash_cents=actual_cash_cents,
        scout1_d2d_total_cents=scout1_d2d_total,
    )


def _wait_viewer_table(viewer: Locator) -> None:
    expect(viewer.locator(".kw-reports-loading")).to_have_count(0, timeout=20_000)
    expect(viewer.locator("table.kw-table").first).to_be_visible(timeout=20_000)


def _summary_metric_value(viewer: Locator, label: str) -> str:
    for metric in viewer.locator(".kw-report-metric").all():
        if metric.locator(".kw-report-metric__label").inner_text().strip() == label:
            return metric.locator(".kw-report-metric__value").inner_text().strip()
    raise AssertionError(f"Summary metric {label!r} not found")


def _spa_push(page: Page, path: str) -> None:
    page.evaluate(
        """(p) => {
            window.history.pushState({}, '', p);
            window.dispatchEvent(new PopStateEvent('popstate'));
        }""",
        path,
    )


def _wait_unit_report_ready(viewer: Locator) -> None:
    expect(viewer.locator(".kw-reports-loading")).to_have_count(0, timeout=20_000)
    expect(viewer.get_by_test_id("report-generated-at")).to_be_visible(timeout=20_000)
    expect(viewer.get_by_test_id("unit-report-tab-show-sell")).to_be_visible(timeout=20_000)


def _wait_scout_report_ready(viewer: Locator) -> None:
    expect(viewer.locator(".kw-reports-loading")).to_have_count(0, timeout=20_000)
    expect(viewer.get_by_test_id("scout-report-generated-at")).to_be_visible(timeout=20_000)
    expect(viewer.get_by_test_id("download-scout-xlsx")).to_be_visible(timeout=20_000)


@pytest.mark.smoke
def test_unit_campaign_reports_reconcile_and_aaa(
    owner_page: Page,
    contributor_page: Page,
    tmp_path: Path,
) -> None:
    tracker = CleanupTracker()
    guards = _PageGuards(owner_page)
    scout_guards = _PageGuards(contributor_page)
    try:
        run = uuid.uuid4().hex[:6]
        sc = _seed_report_scenario(owner_page, contributor_page, tracker, run=run)
        bare_u = sc.unit_id.split("#")[-1]
        bare_uc = sc.uc_id.split("#")[-1]
        hub = owner_page.locator("#kw-campaign-reports-hub")

        # 1. Smart default on /campaign-reports replaces URL to /campaign-reports/unit/... without redirect loop on Back.
        owner_page.goto(f"{_base_url()}/units", wait_until="domcontentloaded")
        expect(owner_page.locator("#kw-units-page")).to_be_visible(timeout=15_000)
        history_len = owner_page.evaluate("() => window.history.length")
        _spa_push(owner_page, "/campaign-reports")
        owner_page.wait_for_url(
            lambda u: urllib.parse.urlsplit(u).path.startswith("/campaign-reports/unit/"),
            timeout=15_000,
        )
        expect(hub).to_be_visible(timeout=15_000)
        expect(hub).to_have_attribute("data-mode", "unit", timeout=15_000)
        assert owner_page.evaluate("() => window.history.length") == history_len + 1
        smart_parts = urllib.parse.urlsplit(owner_page.url)
        assert smart_parts.query == "" and smart_parts.fragment == ""
        assert "%23" not in owner_page.url.lower() and "#" not in smart_parts.path
        smart_segments = smart_parts.path.split("/")
        assert len(smart_segments) == 5 and smart_segments[:3] == ["", "campaign-reports", "unit"]
        default_viewer = owner_page.locator('kw-report-viewer[data-mode="unit-campaign"]')
        _wait_unit_report_ready(default_viewer)
        assert smart_segments[3] == str(default_viewer.get_attribute("data-unit-id")).split("#")[-1]
        assert smart_segments[4] == str(default_viewer.get_attribute("data-unit-campaign-id")).split("#")[-1]

        owner_page.go_back()
        owner_page.wait_for_url(lambda u: urllib.parse.urlsplit(u).path == "/units", timeout=15_000)
        expect(owner_page.locator("#kw-units-page")).to_be_visible(timeout=15_000)
        owner_page.wait_for_timeout(600)
        assert urllib.parse.urlsplit(owner_page.url).path == "/units", (
            f"Back after smart default redirected unexpectedly: {owner_page.url!r}"
        )

        # 2. Legacy UC /reports URL canonicalizes cleanly to the global Unit Reports hub.
        owner_page.goto(
            f"{_base_url()}/units/{bare_u}/campaigns/{bare_uc}/reports",
            wait_until="domcontentloaded",
        )
        canonical_reports_path = f"/campaign-reports/unit/{bare_u}/{bare_uc}"
        owner_page.wait_for_url(
            lambda u: urllib.parse.urlsplit(u).path == canonical_reports_path,
            timeout=15_000,
        )
        expect(hub).to_be_visible(timeout=15_000)
        expect(hub).to_have_attribute("data-mode", "unit")
        assert_clean_url(owner_page, "Unit Reports canonical hub URL")
        assert "UNIT#" not in owner_page.url and "UC#" not in owner_page.url

        viewer = owner_page.locator('kw-report-viewer[data-mode="unit-campaign"]')
        expect(viewer).to_have_count(1)
        _wait_unit_report_ready(viewer)
        assert "2026 2026" not in hub.inner_text(), hub.inner_text()
        assert "2026 2026" not in viewer.inner_text(), viewer.inner_text()
        tz_abbr = datetime.now(ZoneInfo("America/Denver")).strftime("%Z")
        gen_at = viewer.get_by_test_id("report-generated-at").inner_text().strip()
        assert gen_at.startswith("Generated at: ") and tz_abbr in gen_at, gen_at
        expect(hub.get_by_test_id("report-mode-tab-unit")).to_have_attribute("aria-selected", "true")

        subtab_buttons = viewer.locator(".kw-report-subtab")
        expect(subtab_buttons).to_have_count(4)
        assert subtab_buttons.all_inner_texts() == _UNIT_SUBTAB_LABELS
        for key, test_id in _UNIT_SUBTAB_TESTIDS.items():
            btn = viewer.get_by_test_id(test_id)
            expect(btn).to_be_visible()
            if key == "show-sell":
                expect(btn).to_have_attribute("aria-pressed", "true")

        # Tab 1: Show & Sell summary chips, 9-col screen table, 13-col CSV, 2-sheet XLSX.
        expect(viewer.locator(".kw-report-subtab--active")).to_have_text("Show & Sell")
        chips_ss = _summary_chips(viewer)
        assert set(chips_ss) == {"Approved Pool", "Recorded Sales", "Confirmed Minutes"}
        assert chips_ss["Approved Pool"] == _fmt_usd(sc.pool_cents), chips_ss
        assert int(chips_ss["Recorded Sales"]) >= 1, chips_ss
        assert chips_ss["Confirmed Minutes"] == "90", chips_ss

        ss_headers = [
            "Location",
            "Status",
            "Sale Count",
            "Pool",
            "Expected Cash",
            "Actual Cash",
            "Discrepancy",
            "Confirmed Min",
            "Payment Methods",
        ]
        title_ss, ss_screen = _screen_table_rows(viewer, 0)
        assert title_ss == "Show & Sell" and ss_screen[0] == ss_headers, ss_screen
        assert len(ss_screen) == 2, ss_screen
        assert ss_screen[1][0] == sc.event_location and ss_screen[1][1] == "Finalized", ss_screen[1]
        assert ss_screen[1][7] == "90", ss_screen[1]
        _assert_table_no_pii_headers(ss_screen)

        ss_csv_headers = [
            *ss_headers,
            "Start",
            "End",
            "Split Method",
            "Manual Adjustment",
        ]
        _, ss_csv = _download_table_csv(
            viewer, owner_page, tmp_path, "download-show-sell-csv", "unit-show-sell.csv", "unit_ss"
        )
        assert all(len(r) == 13 for r in ss_csv), ss_csv
        _assert_csv_matches_prefix(ss_csv, ss_screen, ss_csv_headers, "Show & Sell")
        assert ss_csv[1][11] == "TIME_WORKED", ss_csv[1]

        _, ss_sheets = _download_table_xlsx(
            viewer, owner_page, tmp_path, "download-show-sell-xlsx", "unit-show-sell.xlsx", "unit_ss"
        )
        assert [name for name, _ in ss_sheets] == ["Show & Sell Summary", "Event Totals"], ss_sheets
        assert _pad_rows(ss_sheets[0][1], 9) == _pad_rows(_export_expected_rows(ss_screen), 9)
        ss_totals_expected = _totals_sheet_rows(chips_ss)
        assert _pad_rows(ss_sheets[1][1], 2) == _pad_rows(ss_totals_expected, 2), ss_sheets[1]
        _assert_no_xlsx_formulas(tmp_path / "unit_ss-download-show-sell-xlsx.xlsx")
        _assert_quiet_viewer(viewer)
        _assert_no_violations_aaa(owner_page, "#kw-campaign-reports-hub", "Unit report Show & Sell tab")

        # Tab 2: Seller Report with 2 tables, 2 CSV downloads, and 3-sheet XLSX.
        seller_tab = viewer.get_by_test_id("unit-report-tab-seller")
        seller_tab.click()
        expect(seller_tab).to_have_attribute("aria-pressed", "true")
        expect(viewer.locator(".kw-report-subtab--active")).to_have_text("Seller Report")
        chips_seller = _summary_chips(viewer)
        assert set(chips_seller) == {"Individual Sales", "Show & Sell Approved", "Grand Total"}
        assert chips_seller["Show & Sell Approved"] == _fmt_usd(sc.pool_cents), chips_seller
        seller_ind_cents = _currency_cents(chips_seller["Individual Sales"])
        seller_ss_cents = _currency_cents(chips_seller["Show & Sell Approved"])
        seller_grand_cents = _currency_cents(chips_seller["Grand Total"])
        assert seller_ind_cents is not None and seller_ss_cents is not None and seller_grand_cents is not None
        assert seller_ind_cents + seller_ss_cents == seller_grand_cents

        summary_headers = [
            "Seller",
            "Orders",
            "Qty",
            "Individual Sales",
            "Show & Sell Approved",
            "Combined Total",
        ]
        details_headers = ["Order", "Order Date", "Seller", "Product", "Qty", "Fulfilled Qty", "Unit Price", "Subtotal"]
        title_sum, sum_screen = _screen_table_rows(viewer, 0)
        title_det, det_screen = _screen_table_rows(viewer, 1)
        assert title_sum == "Seller summaries" and sum_screen[0] == summary_headers
        assert title_det == "Order details" and det_screen[0] == details_headers
        _assert_table_no_pii_headers(sum_screen)
        _assert_table_no_pii_headers(det_screen)
        seller_formula_row = _find_row_containing(sum_screen, _FORMULA_PAYLOAD, col=0)
        assert seller_formula_row[0] == _FORMULA_PAYLOAD

        seller_csv_headers = [*summary_headers, "Campaign", "Product Quantities"]
        seller_csv_path, seller_csv = _download_table_csv(
            viewer, owner_page, tmp_path, "download-seller-csv", "seller-report.csv", "unit_seller"
        )
        assert all(len(r) == 8 for r in seller_csv), seller_csv
        _assert_csv_matches_prefix(seller_csv, sum_screen, seller_csv_headers, "Seller summaries")
        raw_seller_csv = seller_csv_path.read_text(encoding="utf-8")
        assert _NEUTRALIZED_FORMULA in raw_seller_csv
        assert _NEUTRALIZED_FORMULA in [c for r in seller_csv for c in r]
        assert _FORMULA_PAYLOAD not in [c for r in seller_csv for c in r]

        _, details_csv = _download_table_csv(
            viewer, owner_page, tmp_path, "download-order-details-csv", "order-details.csv", "unit_details"
        )
        assert _pad_rows(details_csv, 8) == _pad_rows(_export_expected_rows(det_screen), 8), details_csv

        _, seller_sheets = _download_table_xlsx(
            viewer, owner_page, tmp_path, "download-seller-xlsx", "seller-report.xlsx", "unit_seller"
        )
        assert [name for name, _ in seller_sheets] == ["Seller Summary", "Order Details", "Seller Totals"]
        assert _pad_rows(seller_sheets[0][1], 6) == _pad_rows(_export_expected_rows(sum_screen), 6)
        assert _pad_rows(seller_sheets[1][1], 8) == _pad_rows(_export_expected_rows(det_screen), 8)
        assert _pad_rows(seller_sheets[2][1], 2) == _pad_rows(_totals_sheet_rows(chips_seller), 2)
        assert _NEUTRALIZED_FORMULA in [c for r in seller_sheets[0][1] for c in r]
        seller_xlsx_path = tmp_path / "unit_seller-download-seller-xlsx.xlsx"
        _assert_no_xlsx_formulas(seller_xlsx_path)
        _assert_quiet_viewer(viewer)
        _assert_no_violations_aaa(owner_page, "#kw-campaign-reports-hub", "Unit report Seller Report tab")

        # Tab 3: Inventory & Council Needs + Scout custody tables and exports.
        inv_tab = viewer.get_by_test_id("unit-report-tab-inventory")
        inv_tab.click()
        expect(inv_tab).to_have_attribute("aria-pressed", "true")
        expect(viewer.locator(".kw-report-subtab--active")).to_have_text("Inventory & Council Needs")
        basis_chip = viewer.get_by_test_id("council-need-basis-chip")
        expect(basis_chip).to_be_visible()
        assert basis_chip.inner_text().strip() in (
            "Primary Basis: Physical Stock",
            "Primary Basis: After Assignments",
        )

        inv_headers_expected = [
            "Product",
            "Kernel Physical",
            "Sold In Possession",
            "Sellable Kernel",
            "Assigned Open",
            "Unassigned Kernel",
            "With Scouts",
            "Total Unit-Owned",
            "Unfulfilled Orders",
            "Uncovered We Owe",
            "Actual Demand",
            "Council Need (Physical Stock) (Primary)"
            if basis_chip.inner_text().strip() == "Primary Basis: Physical Stock"
            else "Council Need (Physical Stock)",
            "Council Need (After Assignments) (Primary)"
            if basis_chip.inner_text().strip() == "Primary Basis: After Assignments"
            else "Council Need (After Assignments)",
            "Council On Order",
        ]
        title_inv, inv_screen = _screen_table_rows(viewer, 0)
        title_cust, cust_screen = _screen_table_rows(viewer, 1)
        assert title_inv == "Product inventory and council needs" and inv_screen[0] == inv_headers_expected
        assert title_cust == "Scout custody" and cust_screen[0] == ["Scout", "Campaign", "Product", "In Custody"]
        _assert_table_no_pii_headers(inv_screen)
        _assert_table_no_pii_headers(cust_screen)
        phys_idx = next(i for i, h in enumerate(inv_headers_expected) if h.startswith("Council Need (Physical Stock)"))
        after_idx = next(
            i for i, h in enumerate(inv_headers_expected) if h.startswith("Council Need (After Assignments)")
        )
        assert after_idx == phys_idx + 1
        with_idx = inv_headers_expected.index("With Scouts")
        coo_idx = inv_headers_expected.index("Council On Order")
        assert with_idx != coo_idx and abs(with_idx - coo_idx) > 1
        caramel_row = _find_row_containing(inv_screen, "Caramel", col=0)
        assert caramel_row[with_idx] == "3", caramel_row
        assert caramel_row[coo_idx] == "8", caramel_row

        inv_csv_headers = [
            *inv_headers_expected,
            "Assignment Overage",
            "Primary Basis",
            "Stock Difference",
            "Notes",
        ]
        _, inv_csv = _download_table_csv(
            viewer, owner_page, tmp_path, "download-inventory-csv", "inventory-and-council.csv", "unit_inv"
        )
        assert all(len(r) == 18 for r in inv_csv), inv_csv
        _assert_csv_matches_prefix(inv_csv, inv_screen, inv_csv_headers, "Inventory & Council")
        assert inv_csv[1][15] in ("PHYSICAL_STOCK", "AFTER_ASSIGNMENTS"), inv_csv[1]

        _, inv_sheets = _download_table_xlsx(
            viewer, owner_page, tmp_path, "download-inventory-xlsx", "inventory-and-council.xlsx", "unit_inv"
        )
        assert [name for name, _ in inv_sheets] == ["Inventory & Council", "Scout Custody"]
        assert _pad_rows(inv_sheets[0][1], 14) == _pad_rows(_export_expected_rows(inv_screen), 14)
        assert _pad_rows(inv_sheets[1][1], 4) == _pad_rows(_export_expected_rows(cust_screen), 4)
        _assert_no_xlsx_formulas(tmp_path / "unit_inv-download-inventory-xlsx.xlsx")
        _assert_quiet_viewer(viewer)
        _assert_no_violations_aaa(owner_page, "#kw-campaign-reports-hub", "Unit report Inventory tab")

        # Refresh reloads dataset while preserving the active sub-tab.
        with owner_page.expect_response(
            lambda r: (
                r.request.method == "GET"
                and f"/api/v1/datasets/unit-campaigns/{seg(sc.uc_id)}/dataset" in urllib.parse.urlsplit(r.url).path
                and r.status == 200
            ),
            timeout=20_000,
        ):
            viewer.get_by_test_id("report-refresh-btn").click()
        expect(viewer.locator(".kw-reports-loading")).to_have_count(0, timeout=20_000)
        expect(viewer.get_by_test_id("unit-report-tab-inventory")).to_have_attribute("aria-pressed", "true")
        expect(viewer.locator(".kw-report-subtab--active")).to_have_text("Inventory & Council Needs")
        expect(viewer.get_by_test_id("report-generated-at")).to_be_visible()

        # Tab 4: We Owe opt-in visible here, status filter recomputes chips, zero Phone/Email columns.
        owe_tab = viewer.get_by_test_id("unit-report-tab-we-owe")
        owe_tab.click()
        expect(owe_tab).to_have_attribute("aria-pressed", "true")
        expect(viewer.locator(".kw-report-subtab--active")).to_have_text("We Owe")
        owe_filter = viewer.get_by_test_id("we-owe-status-filter")
        expect(owe_filter).to_be_visible()
        assert owe_filter.locator("option").all_inner_texts() == ["All", "Open", "Closed"]
        expect(owe_filter).to_have_value("All")

        chips_owe_all = _summary_chips(viewer)
        assert list(chips_owe_all) == ["Open", "Closed", "Total Remaining", "Total Uncovered", "Total Value"]
        assert chips_owe_all["Open"] == "1" and chips_owe_all["Closed"] == "0", chips_owe_all
        assert chips_owe_all["Total Remaining"] == "1" and chips_owe_all["Total Uncovered"] == "1"
        assert chips_owe_all["Total Value"] == _fmt_usd(_BUTTER_CENTS), chips_owe_all

        owe_headers = [
            "Event",
            "Buyer",
            "Product",
            "Original",
            "Fulfilled",
            "Remaining",
            "Reserved",
            "Uncovered",
            "Status",
            "Total",
        ]
        title_owe, owe_screen = _screen_table_rows(viewer, 0)
        assert title_owe == "We Owe" and owe_screen[0] == owe_headers
        _assert_table_no_pii_headers(owe_screen)
        owe_buyer_col = owe_headers.index("Buyer")
        owe_formula_row = _find_row_containing(owe_screen, _FORMULA_PAYLOAD, col=owe_buyer_col)
        assert owe_formula_row[owe_buyer_col] == _FORMULA_PAYLOAD

        owe_filter.select_option(value="Open")
        expect(owe_filter).to_have_value("Open")
        chips_owe_open = _summary_chips(viewer)
        assert chips_owe_open["Open"] == "1" and chips_owe_open["Closed"] == "0", chips_owe_open

        owe_filter.select_option(value="Closed")
        expect(owe_filter).to_have_value("Closed")
        chips_owe_closed = _summary_chips(viewer)
        assert chips_owe_closed["Open"] == "0" and chips_owe_closed["Closed"] == "0", chips_owe_closed
        assert chips_owe_closed["Total Remaining"] == "0", chips_owe_closed
        empty_section = viewer.locator("section.kw-report-table-section").nth(0)
        expect(empty_section.locator("p.kw-report-empty-note")).to_have_text("No We Owe obligations match this filter.")
        expect(empty_section.locator("table.kw-table")).to_have_count(0)
        _assert_quiet_viewer(viewer)

        owe_filter.select_option(value="All")
        expect(owe_filter).to_have_value("All")
        _, owe_screen = _screen_table_rows(viewer, 0)
        owe_csv_headers = [*owe_headers, "We-Owe ID", "Close Reason"]
        owe_csv_path, owe_csv = _download_table_csv(
            viewer, owner_page, tmp_path, "download-we-owe-csv", "we-owe.csv", "unit_owe"
        )
        assert all(len(r) == 12 for r in owe_csv), owe_csv
        _assert_csv_matches_prefix(owe_csv, owe_screen, owe_csv_headers, "We Owe")
        raw_owe_csv = owe_csv_path.read_text(encoding="utf-8")
        assert _NEUTRALIZED_FORMULA in raw_owe_csv
        assert _FORMULA_PAYLOAD not in [c for r in owe_csv for c in r]

        _, owe_sheets = _download_table_xlsx(
            viewer, owner_page, tmp_path, "download-we-owe-xlsx", "we-owe.xlsx", "unit_owe"
        )
        assert [name for name, _ in owe_sheets] == ["We-Owe Obligations", "We-Owe Totals"]
        assert _pad_rows(owe_sheets[0][1], 10) == _pad_rows(_export_expected_rows(owe_screen), 10)
        assert _pad_rows(owe_sheets[1][1], 2) == _pad_rows(_totals_sheet_rows(chips_owe_all), 2)
        assert _NEUTRALIZED_FORMULA in [c for r in owe_sheets[0][1] for c in r]
        _assert_no_xlsx_formulas(tmp_path / "unit_owe-download-we-owe-xlsx.xlsx")
        _assert_quiet_viewer(viewer)
        _assert_no_violations_aaa(owner_page, "#kw-campaign-reports-hub", "Unit report We Owe tab")

        # Opt-in We Owe tab hidden when weOweEnabled=False and no We Owe rows; quiet empty states across tabs.
        uc_clean_body = _post_ok(
            owner_page,
            f"/api/v1/units/{seg(sc.unit_id)}/campaigns",
            {"campaignName": f"Clean UC {run}", "campaignYear": 2026, "catalogId": sc.catalog_id},
        )
        uc_clean = tracker.track_unit_campaign(str(uc_clean_body["unitCampaignId"]))
        bare_uc_clean = uc_clean.split("#")[-1]
        owner_page.goto(
            f"{_base_url()}/campaign-reports/unit/{bare_u}/{bare_uc_clean}",
            wait_until="domcontentloaded",
        )
        owner_page.wait_for_url(
            lambda u: urllib.parse.urlsplit(u).path == f"/campaign-reports/unit/{bare_u}/{bare_uc_clean}",
            timeout=15_000,
        )
        expect(hub).to_have_attribute("data-mode", "unit", timeout=15_000)
        assert_clean_url(owner_page, "Clean Unit Reports hub URL")
        _wait_unit_report_ready(viewer)
        expect(viewer.get_by_test_id("unit-report-tab-we-owe")).to_have_count(0)
        assert viewer.locator(".kw-report-subtab").all_inner_texts() == _UNIT_SUBTAB_LABELS[:3]
        expect(viewer.get_by_test_id("unit-report-tab-show-sell")).to_have_attribute("aria-pressed", "true")
        ss_empty_section = viewer.locator("section.kw-report-table-section").nth(0)
        expect(ss_empty_section.locator("h6.kw-h6")).to_have_text("Show & Sell")
        expect(ss_empty_section.locator("p.kw-report-empty-note")).to_have_text("No Show & Sell events recorded yet.")
        expect(ss_empty_section.locator("table.kw-table")).to_have_count(0)
        _assert_quiet_viewer(viewer)
        _assert_no_violations_aaa(owner_page, "#kw-campaign-reports-hub", "Quiet empty Unit report Show & Sell")

        clean_seller_tab = viewer.get_by_test_id("unit-report-tab-seller")
        clean_seller_tab.click()
        expect(clean_seller_tab).to_have_attribute("aria-pressed", "true")
        for idx, expected_title in ((0, "Seller summaries"), (1, "Order details")):
            section = viewer.locator("section.kw-report-table-section").nth(idx)
            expect(section.locator("h6.kw-h6")).to_have_text(expected_title)
            expect(section.locator("p.kw-report-empty-note")).to_be_visible()
            expect(section.locator("table.kw-table")).to_have_count(0)
        _assert_quiet_viewer(viewer)
        _assert_no_violations_aaa(owner_page, "#kw-campaign-reports-hub", "Quiet empty Unit report Seller tab")

        guards.assert_strict_csp_and_clean()
        scout_guards.assert_strict_csp_and_clean()
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_show_and_sell_event_report_snapshots_and_aaa(
    owner_page: Page,
    contributor_page: Page,
    tmp_path: Path,
) -> None:
    tracker = CleanupTracker()
    guards = _PageGuards(owner_page)
    viewer = owner_page.locator("kw-report-viewer")
    try:
        sc = _seed_report_scenario(owner_page, contributor_page, tracker)

        owner_page.goto(
            f"{_base_url()}/units/{seg(sc.unit_id.split('#')[-1])}/campaigns/{seg(sc.uc_id.split('#')[-1])}/show-sells/{seg(sc.event_id.split('#')[-1])}/report",
            wait_until="domcontentloaded",
        )
        _wait_viewer_table(viewer)
        expect(viewer.locator(".kw-report-select-label")).to_contain_text("Snapshot Version")

        select = viewer.locator("[data-snapshot-select]")
        expect(select).to_be_visible()
        labels = [opt.inner_text().strip() for opt in select.locator("option").all()]
        assert labels == ["Live / Current", "v2 (Approved)", "v1 (Superseded)"], labels

        # v1 (SUPERSEDED) snapshot: historical rounding credits and cash metrics.
        with owner_page.expect_response(
            lambda r: "finalizationVersion=1" in r.url and f"/show-and-sells/{seg(sc.event_id)}" in r.url,
            timeout=20_000,
        ):
            select.select_option(value="1")
        expect(select).to_have_value("1")
        _wait_viewer_table(viewer)
        expect(viewer).to_contain_text(_fmt_usd(sc.scout1_v1_credit_cents))
        assert _summary_metric_value(viewer, "Event Status") == "Superseded (Snapshot v1)"
        _assert_show_sell_tables_and_exports(viewer, owner_page, tmp_path, "ss_v1", 3)
        _assert_snapshot_buyer_names(viewer)
        credits_v1 = _screen_table_rows(viewer, 0)[1][1:-1]
        credit_col_v1 = _screen_table_rows(viewer, 0)[1][0].index("Credit")
        v1_credits = {row[0]: row[credit_col_v1] for row in credits_v1}

        # v2 (APPROVED) snapshot: adjusted rounding credits differ by exact 1 cent.
        with owner_page.expect_response(
            lambda r: "finalizationVersion=2" in r.url and f"/show-and-sells/{seg(sc.event_id)}" in r.url,
            timeout=20_000,
        ):
            select.select_option(value="2")
        expect(select).to_have_value("2")
        _wait_viewer_table(viewer)
        assert _summary_metric_value(viewer, "Event Status") == "Approved (Snapshot v2)"
        assert _summary_metric_value(viewer, "Whole Pool") == _fmt_usd(sc.pool_cents)
        assert _summary_metric_value(viewer, "Actual Cash") == _fmt_usd(sc.actual_cash_cents)

        credits_table_v2 = _screen_table_rows(viewer, 0)[1]
        credit_col_v2 = credits_table_v2[0].index("Credit")
        v2_credits = {row[0]: row[credit_col_v2] for row in credits_table_v2[1:-1]}
        assert sorted(v1_credits.values()) == sorted(
            [_fmt_usd(sc.scout1_v1_credit_cents), _fmt_usd(sc.scout2_v1_credit_cents)]
        )
        assert sorted(v2_credits.values()) == sorted(
            [_fmt_usd(sc.scout1_v2_credit_cents), _fmt_usd(sc.scout2_v2_credit_cents)]
        )
        _assert_snapshot_buyer_names(viewer)
        # Integer-cent delta between v1 and v2 Scout credits is exactly -1 cent / +1 cent.
        assert sc.scout1_v2_credit_cents - sc.scout1_v1_credit_cents == -1
        assert sc.scout2_v2_credit_cents - sc.scout2_v1_credit_cents == 1

        _assert_show_sell_tables_and_exports(viewer, owner_page, tmp_path, "ss_v2", 3)

        status_v2, ds_v2 = browser_api_fetch(
            owner_page,
            "GET",
            f"/api/v1/datasets/show-and-sells/{seg(sc.event_id)}/dataset?finalizationVersion=2",
        )
        assert status_v2 == 200, ds_v2
        cash = ds_v2["selectedFinalization"]["cash"]
        calc_cents = int(cash["calculatedExpectedCashCents"])
        adj_cents = int(cash["manualAdjustmentCents"])
        exp_cash_cents = int(cash["adjustedExpectedCashCents"])
        act_cash_cents = int(cash["actualCashCents"])
        assert adj_cents + calc_cents == exp_cash_cents
        assert _summary_metric_value(viewer, "Calculated Expected Cash") == _fmt_usd(calc_cents)
        assert _summary_metric_value(viewer, "Manual Adjustment") == _fmt_usd(adj_cents)
        assert _summary_metric_value(viewer, "Adjusted Expected Cash") == _fmt_usd(exp_cash_cents)
        assert act_cash_cents == sc.actual_cash_cents
        assert _summary_metric_value(viewer, "Discrepancy") == _fmt_usd(act_cash_cents - exp_cash_cents)

        # Live / Current renders cleanly and downloads match too.
        with owner_page.expect_response(
            lambda r: "finalizationVersion=" not in r.url and "/dataset" in r.url,
            timeout=20_000,
        ):
            select.select_option(value="")
        _wait_viewer_table(viewer)
        assert "Snapshot v" in _summary_metric_value(viewer, "Event Status")
        returns_title, return_rows = _screen_table_rows(viewer, 1)
        assert returns_title == "Return Lines", returns_title
        products = [row[0].strip() for row in return_rows[1:-1]]
        assert products and all(p and not p.startswith("PRODUCT#") for p in products), return_rows
        assert "Caramel" in products and "Butter" in products, products
        assert sc.caramel_id not in products and sc.butter_id not in products, products
        _assert_show_sell_tables_and_exports(viewer, owner_page, tmp_path, "ss_live", 3)

        # Switch back to v2 for deterministic AAA verification.
        with owner_page.expect_response(
            lambda r: "finalizationVersion=2" in r.url and f"/show-and-sells/{seg(sc.event_id)}" in r.url,
            timeout=20_000,
        ):
            select.select_option(value="2")
        _wait_viewer_table(viewer)
        violations = run_axe_aaa(owner_page, "kw-report-viewer")
        assert not violations, f"Axe WCAG AAA violations on Show & Sell report: {violations}"

        # Direct navigation to /report/v/1 loads snapshot v1 and retains Title-Case header + Denver window.
        with owner_page.expect_response(
            lambda r: "finalizationVersion=1" in r.url and f"/show-and-sells/{seg(sc.event_id)}" in r.url,
            timeout=20_000,
        ):
            owner_page.goto(
                f"{_base_url()}/units/{seg(sc.unit_id.split('#')[-1])}/campaigns/{seg(sc.uc_id.split('#')[-1])}/show-sells/{seg(sc.event_id.split('#')[-1])}/report/v/1",
                wait_until="domcontentloaded",
            )
        _wait_viewer_table(viewer)
        expect(viewer.locator("[data-snapshot-select]")).to_have_value("1")
        assert _summary_metric_value(viewer, "Event Status") == "Superseded (Snapshot v1)"
        header = owner_page.locator("#kw-ss-shell-header")
        expect(header).to_contain_text("Finalized")
        expect(header).to_contain_text("America/Denver")
        header_text = header.inner_text()
        assert "FINALIZED" not in header_text, header_text
        assert "Split:" not in header_text, header_text

        # Empty show-and-sell report keeps headings with quiet muted notes and header-only exports.
        denver_tz = ZoneInfo("America/Denver")
        future_day = (datetime.now(denver_tz) + timedelta(days=2)).date()
        empty_start = datetime(future_day.year, future_day.month, future_day.day, 10, 0, tzinfo=denver_tz)
        empty_end = empty_start + timedelta(hours=2)
        empty_ev = _post_ok(
            owner_page,
            f"/api/v1/show-and-sells/unit-campaigns/{seg(sc.uc_id)}",
            {
                "locationName": f"Empty Report Booth {sc.event_id.split('#')[-1][:6]}",
                "startAt": _iso(empty_start.astimezone(UTC)),
                "endAt": _iso(empty_end.astimezone(UTC)),
                "splitMethod": "EQUAL",
                "weOweEnabled": False,
                "productIds": [],
                "slots": [],
            },
        )
        empty_eid = tracker.track_event(str(empty_ev["event"]["showAndSellId"]))
        owner_page.goto(
            f"{_base_url()}/units/{sc.unit_id.split('#')[-1]}/campaigns/{sc.uc_id.split('#')[-1]}"
            f"/show-sells/{empty_eid.split('#')[-1]}/report",
            wait_until="domcontentloaded",
        )
        expect(viewer.locator(".kw-reports-loading")).to_have_count(0, timeout=20_000)
        expect(viewer.locator("p.kw-report-empty-note")).to_have_count(3, timeout=20_000)
        empty_sections = viewer.locator("section.kw-report-table-section")
        expect(empty_sections).to_have_count(3)
        for idx, expected_title in enumerate(("Scout Credits", "Return Lines", "Active Sales")):
            expect(empty_sections.nth(idx).locator("h6.kw-h6")).to_have_text(expected_title)
        expect(viewer.locator("table.kw-table")).to_have_count(0)
        _assert_quiet_viewer(viewer)
        _assert_no_violations_aaa(owner_page, "kw-report-viewer", "Quiet empty Show & Sell report")

        with owner_page.expect_download(timeout=20_000) as empty_csv_info:
            viewer.locator('[data-report-export="csv"]').click()
        empty_csv_path = tmp_path / "ss_empty-all.csv"
        empty_csv_info.value.save_as(empty_csv_path)
        empty_blocks = [
            b for b in re.split(r"\r?\n\s*\r?\n", empty_csv_path.read_text(encoding="utf-8-sig")) if b.strip()
        ]
        assert len(empty_blocks) == 3, empty_blocks

        with owner_page.expect_download(timeout=20_000) as empty_xlsx_info:
            viewer.locator('[data-report-export="xlsx"]').click()
        empty_xlsx_path = tmp_path / "ss_empty-all.xlsx"
        empty_xlsx_info.value.save_as(empty_xlsx_path)
        empty_sheets = _read_xlsx_workbook(empty_xlsx_path)
        assert [name for name, _ in empty_sheets] == ["Scout Credits", "Return Lines", "Active Sales"]
        assert all(len(rows) == 2 and rows[1][0] == "Total" for _, rows in empty_sheets), empty_sheets
        _assert_no_xlsx_formulas(empty_xlsx_path)

        guards.assert_strict_csp_and_clean()

        # Mismatched unitId scope on UI report endpoint returns 404 (after console-error guard).
        bad_status, _ = browser_api_fetch(
            owner_page,
            "GET",
            f"/api/ui/datasets/show-and-sells/{seg(sc.event_id)}/report?unitId=u-other",
        )
        assert bad_status == 404, f"Expected 404 for mismatched unitId, got {bad_status}"
    finally:
        tracker.teardown()


def _assert_snapshot_buyer_names(viewer: Locator) -> None:
    title, sales_rows = _screen_table_rows(viewer, 2)
    assert title == "Active Sales", title
    buyer_col = sales_rows[0].index("Buyer")
    body = sales_rows[1:-1]
    assert body, f"Expected Active Sales rows, got {sales_rows}"
    buyers = [row[buyer_col].strip() for row in body]
    assert all(b and b != "-" for b in buyers), f"Snapshot Active Sales missing buyerName: {sales_rows}"
    assert any("Immediate Booth Buyer" in b for b in buyers), buyers


def _assert_show_sell_tables_and_exports(
    viewer: Locator, page: Page, tmp_path: Path, label: str, expected_tables: int
) -> None:
    screen_tables = [
        _screen_table_rows(viewer, idx)[1] for idx in range(viewer.locator("section.kw-report-table-section").count())
    ]
    assert len(screen_tables) == expected_tables, f"Expected {expected_tables} tables, got {len(screen_tables)}"
    for rows in screen_tables:
        _assert_numeric_and_currency_totals(rows)

    with page.expect_download(timeout=20_000) as csv_info:
        viewer.locator('[data-report-export="csv"]').click()
    csv_path = tmp_path / f"{label}-all.csv"
    csv_info.value.save_as(csv_path)
    csv_text = csv_path.read_text(encoding="utf-8-sig")
    blocks = [block for block in re.split(r"\r?\n\s*\r?\n", csv_text) if block.strip()]
    assert len(blocks) == expected_tables, f"Expected {expected_tables} CSV blocks, got {len(blocks)}"
    for idx, block in enumerate(blocks):
        parsed = _pad_rows(list(csv.reader(io.StringIO(block))), len(screen_tables[idx][0]))
        assert parsed == _export_expected_rows(screen_tables[idx]), (
            f"{label} CSV block {idx} mismatch:\nPARSED={parsed}\nSCREEN={screen_tables[idx]}"
        )

    with page.expect_download(timeout=20_000) as xlsx_info:
        viewer.locator('[data-report-export="xlsx"]').click()
    xlsx_path = tmp_path / f"{label}-all.xlsx"
    xlsx_info.value.save_as(xlsx_path)
    sheets = _read_xlsx_workbook(xlsx_path)
    assert [name for name, _ in sheets] == ["Scout Credits", "Return Lines", "Active Sales"], [
        name for name, _ in sheets
    ]
    assert len(sheets) == expected_tables
    for idx, (_, rows) in enumerate(sheets):
        padded = _pad_rows(rows, len(screen_tables[idx][0]))
        assert padded == _export_expected_rows(screen_tables[idx]), (
            f"{label} XLSX sheet {idx} mismatch:\nXLSX={padded}\nSCREEN={screen_tables[idx]}"
        )


@pytest.mark.smoke
def test_scout_campaign_reports_and_ics_and_aaa(
    owner_page: Page,
    contributor_page: Page,
    tmp_path: Path,
) -> None:
    tracker = CleanupTracker()
    guards = _PageGuards(contributor_page)
    viewer = contributor_page.locator("kw-report-viewer")
    try:
        sc = _seed_report_scenario(owner_page, contributor_page, tracker)
        contributor_page.goto(
            f"{_base_url()}/scouts/{seg(sc.scout1_profile_id.split('#')[-1])}/campaigns/{seg(sc.scout1_campaign_id.split('#')[-1])}/reports",
            wait_until="domcontentloaded",
        )
        _wait_viewer_table(viewer)
        expect(viewer).to_contain_text("Show & Sell, Custody & Shifts")

        # Own door-to-door order is visible on screen.
        all_orders = viewer.locator("table.kw-table").first
        expect(all_orders).to_contain_text(_FORMULA_PAYLOAD)
        expect(all_orders).to_contain_text(_fmt_usd(sc.scout1_d2d_total_cents))

        # Scout-specific credits, pending hours, custody, and shifts tables from buildScoutReportTables.
        sections = viewer.locator("section.kw-report-table-section")
        expect(sections).to_have_count(4)
        titles = [sections.nth(i).locator("h6").inner_text().strip() for i in range(4)]
        assert titles == [
            "Approved Show & Sell Credits",
            "Pending Show & Sell Hours",
            "Scout Custody",
            "My Show & Sell Shifts",
        ], titles

        credits_text = sections.nth(0).inner_text()
        assert sc.event_location in credits_text, f"Expected hydrated event location in {credits_text}"
        assert "EVENT#" not in credits_text, credits_text
        assert _fmt_usd(sc.scout1_v2_credit_cents) in credits_text, (
            f"Expected Scout 1 approved credit {_fmt_usd(sc.scout1_v2_credit_cents)} in {credits_text}"
        )
        assert _fmt_usd(sc.scout2_v2_credit_cents) not in credits_text

        custody_rows = sections.nth(2).locator("tbody tr")
        expect(custody_rows).to_have_count(1)
        custody_cells = [c.inner_text().strip() for c in custody_rows.first.locator("td").all()]
        assert custody_cells == ["Caramel", "3"], custody_cells

        shifts_rows = sections.nth(3).locator("tbody tr")
        expect(shifts_rows).to_have_count(1)
        shift_cells = [c.inner_text().strip() for c in shifts_rows.first.locator("td").all()]
        assert shift_cells[-3] == "Active" and shift_cells[-2] == "50", shift_cells
        assert sc.event_location in shift_cells[0]

        # Zero admin / other-Scout / cash leaks in the rendered report viewer.
        viewer_text = viewer.inner_text()
        for forbidden in (
            sc.scout2_seller_name,
            sc.scout2_profile_id,
            sc.scout2_profile_id.removeprefix("PROFILE#"),
            "Immediate Booth Buyer",
            "Whole Pool",
            "Actual Cash",
            "Discrepancy",
            "Manual Adjustment",
            "enteredByAccountId",
            "confirmedByAccountId",
        ):
            assert forbidden not in viewer_text, f"Forbidden content {forbidden!r} leaked into Scout report"

        # Download Shifts (.ics) produces a valid VCALENDAR file.
        ics_btn = viewer.locator("button[data-shifts-ics]")
        expect(ics_btn).to_have_text("Download Shifts (.ics)")
        expect(ics_btn).to_be_visible()
        with contributor_page.expect_download(timeout=20_000) as ics_info:
            ics_btn.click()
        ics_download = ics_info.value
        assert ics_download.suggested_filename.endswith(".ics"), ics_download.suggested_filename
        ics_path = tmp_path / ics_download.suggested_filename
        ics_download.save_as(ics_path)
        ics_text = ics_path.read_text(encoding="utf-8")
        unfolded = ics_text.replace("\r\n ", "").replace("\r\n", "\n")
        assert "BEGIN:VCALENDAR" in unfolded and "END:VCALENDAR" in unfolded
        assert unfolded.count("BEGIN:VEVENT") == 1 and "END:VEVENT" in unfolded
        assert "PRODID:" in unfolded and "UID:" in unfolded and "DTSTART" in unfolded and "DTEND" in unfolded
        assert "TZID=America/Denver" in unfolded

        violations = run_axe_aaa(contributor_page, "kw-report-viewer")
        assert not violations, f"Axe WCAG AAA violations on Scout campaign reports: {violations}"
        guards.assert_strict_csp_and_clean()

        # Verify joined Scout Campaign Summary includes Show & Sell credits, Combined Total, and Custody.
        contributor_page.goto(
            f"{_base_url()}/scouts/{seg(sc.scout1_profile_id.split('#')[-1])}/campaigns/{seg(sc.scout1_campaign_id.split('#')[-1])}/summary",
            wait_until="domcontentloaded",
        )
        summary_page = contributor_page.locator("#kw-campaign-summary-page")
        expect(summary_page).to_be_visible(timeout=15_000)
        expect(summary_page).to_contain_text("Individual Sales")
        expect(summary_page).to_contain_text("Show & Sell Credits")
        expect(summary_page).to_contain_text("Combined Total")
        expect(summary_page).to_contain_text(_fmt_usd(sc.scout1_v2_credit_cents))
        expect(summary_page).to_contain_text(_fmt_usd(sc.scout1_d2d_total_cents + sc.scout1_v2_credit_cents))
        expect(summary_page).to_contain_text("Inventory in Custody")
        expect(summary_page).to_contain_text("Caramel")
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_scout_campaign_reports_pre_final_show_and_sell(
    owner_page: Page,
    contributor_page: Page,
    tmp_path: Path,
) -> None:
    tracker = CleanupTracker()
    guards = _PageGuards(contributor_page)
    viewer = contributor_page.locator("kw-report-viewer")
    try:
        run = uuid.uuid4().hex[:6]
        cat = _post_ok(
            owner_page,
            "/api/v1/catalogs",
            {
                "catalogName": f"Pre-Final Catalog {run}",
                "products": [{"productName": "Caramel", "priceCents": _CARAMEL_CENTS, "sortOrder": 1}],
            },
        )
        catalog_id = tracker.track_catalog(str(cat["catalogId"]))
        caramel_id = str(cat["products"][0]["productId"])

        unit_num = (int(run[:6], 16) % 800_000) + 100_000
        unit = _post_ok(
            owner_page,
            "/api/v1/units",
            {
                "unitType": "Pack",
                "unitNumber": unit_num,
                "city": f"PreFinalCity{run}",
                "state": "CO",
                "timezone": "America/Denver",
            },
        )
        unit_id = tracker.track_unit(str(unit["unitId"]))
        uc = _post_ok(
            owner_page,
            f"/api/v1/units/{seg(unit_id)}/campaigns",
            {"campaignName": f"Pre-Final UC {run}", "campaignYear": 2026, "catalogId": catalog_id},
        )
        uc_id = tracker.track_unit_campaign(str(uc["unitCampaignId"]))

        scout_owner_id = browser_account_id(contributor_page)
        prof = _post_ok(contributor_page, "/api/v1/profiles", {"sellerName": f"Pre-Final Scout {run}"})
        pid = tracker.track_profile(str(prof["profileId"]), scout_owner_id)
        join = _post_ok(
            contributor_page,
            "/api/v1/units/join",
            {"joinCode": str(uc["joinCode"]), "profileId": pid},
            expected=(200, 201),
        )
        cid = str(join["campaignId"])

        rec = _post_ok(
            owner_page,
            f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/receipts",
            {"productId": caramel_id, "quantity": 10, "expectedVersion": 0},
        )
        _post_ok(
            owner_page,
            f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/custody/issue",
            {
                "profileId": pid,
                "productId": caramel_id,
                "quantity": 2,
                "expectedBalanceVersion": int(rec["balance"]["version"]),
                "expectedCustodyVersion": 0,
            },
        )

        base = datetime.now(UTC).replace(second=0, microsecond=0)
        start_iso = _iso(base + timedelta(hours=24))
        end_iso = _iso(base + timedelta(hours=28))
        location = f"Pre-Final Booth {run}"
        ev = _post_ok(
            owner_page,
            f"/api/v1/show-and-sells/unit-campaigns/{seg(uc_id)}",
            {
                "locationName": location,
                "startAt": start_iso,
                "endAt": end_iso,
                "address": "500 Pre-Final Ave, Denver, CO",
                "splitMethod": "TIME_WORKED",
                "weOweEnabled": False,
                "productIds": [caramel_id],
                "slots": [{"label": "Shift 1", "startAt": start_iso, "endAt": end_iso, "capacity": 5}],
            },
        )
        event = ev["event"]
        eid = tracker.track_event(str(event["showAndSellId"]))
        slot_id = str(event["slots"][0]["slotId"])
        _post_ok(owner_page, f"/api/v1/show-and-sells/{seg(eid)}/slots/{seg(slot_id)}/signups", {"profileId": pid})

        # No Show & Sell has been finalized: dataset, tables, and ICS must render cleanly.
        contributor_page.goto(
            f"{_base_url()}/scouts/{seg(pid.split('#')[-1])}/campaigns/{seg(cid.split('#')[-1])}/reports",
            wait_until="domcontentloaded",
        )
        _wait_viewer_table(viewer)
        expect(viewer).to_contain_text("Show & Sell, Custody & Shifts")
        expect(viewer).not_to_contain_text("Unable to load Show & Sell credits and shifts.")

        sections = viewer.locator("section.kw-report-table-section")
        expect(sections).to_have_count(4)
        titles = [sections.nth(i).locator("h6").inner_text().strip() for i in range(4)]
        assert titles == [
            "Approved Show & Sell Credits",
            "Pending Show & Sell Hours",
            "Scout Custody",
            "My Show & Sell Shifts",
        ], titles

        credits_section = sections.nth(0)
        expect(credits_section.locator("p.kw-report-empty-note")).to_have_count(1)
        expect(sections.nth(1).locator("p.kw-report-empty-note")).to_have_count(1)

        custody_rows = sections.nth(2).locator("tbody tr")
        expect(custody_rows).to_have_count(1)
        custody_cells = [c.inner_text().strip() for c in custody_rows.first.locator("td").all()]
        assert custody_cells == ["Caramel", "2"], custody_cells

        shifts_rows = sections.nth(3).locator("tbody tr")
        expect(shifts_rows).to_have_count(1)
        shift_cells = [c.inner_text().strip() for c in shifts_rows.first.locator("td").all()]
        assert location in shift_cells[0] and shift_cells[-3] == "Active", shift_cells

        ics_btn = viewer.locator("button[data-shifts-ics]")
        expect(ics_btn).to_be_visible()
        with contributor_page.expect_download(timeout=20_000) as ics_info:
            ics_btn.click()
        ics_download = ics_info.value
        assert ics_download.suggested_filename.endswith(".ics"), ics_download.suggested_filename
        ics_path = tmp_path / ics_download.suggested_filename
        ics_download.save_as(ics_path)
        unfolded = ics_path.read_text(encoding="utf-8").replace("\r\n ", "").replace("\r\n", "\n")
        assert "BEGIN:VCALENDAR" in unfolded and unfolded.count("BEGIN:VEVENT") == 1, unfolded

        expect(viewer).not_to_contain_text("Unable to load Show & Sell credits and shifts.")
        guards.assert_strict_csp_and_clean()
    finally:
        tracker.teardown()


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\u202f", " ").replace("\xa0", " ")).strip()


@pytest.mark.smoke
def test_scout_report_mode_hub_reconcile_and_aaa(
    owner_page: Page,
    smoke_page: Page,
    tmp_path: Path,
) -> None:
    tracker = CleanupTracker()
    guards = _PageGuards(smoke_page)
    try:
        run = uuid.uuid4().hex[:6]
        sc = _seed_report_scenario(owner_page, smoke_page, tracker, run=run)
        smoke_account_id = browser_account_id(smoke_page)
        bare_pid1 = sc.scout1_profile_id.split("#")[-1]
        bare_cid1 = sc.scout1_campaign_id.split("#")[-1]

        # Non-finalized ENDED event with confirmed 45 min so Pending Show & Sell Hours has a row.
        denver_tz = ZoneInfo("America/Denver")
        yesterday = (datetime.now(denver_tz) - timedelta(days=1)).date()
        pm_start = datetime(yesterday.year, yesterday.month, yesterday.day, 14, 0, tzinfo=denver_tz).astimezone(UTC)
        pm_end = datetime(yesterday.year, yesterday.month, yesterday.day, 16, 0, tzinfo=denver_tz).astimezone(UTC)
        pm_location = f"PM Pending Booth {run}"
        pm_ev = _post_ok(
            owner_page,
            f"/api/v1/show-and-sells/unit-campaigns/{seg(sc.uc_id)}",
            {
                "locationName": pm_location,
                "startAt": _iso(pm_start),
                "endAt": _iso(pm_end),
                "splitMethod": "EQUAL",
                "weOweEnabled": False,
                "productIds": [sc.caramel_id],
                "slots": [{"label": "PM Shift", "startAt": _iso(pm_start), "endAt": _iso(pm_end), "capacity": 2}],
            },
        )
        pm_eid = tracker.track_event(str(pm_ev["event"]["showAndSellId"]))
        pm_slot_id = str(pm_ev["event"]["slots"][0]["slotId"])
        _post_ok(
            owner_page,
            f"/api/v1/show-and-sells/{seg(pm_eid)}/slots/{seg(pm_slot_id)}/signups",
            {"profileId": sc.scout1_profile_id},
        )
        work_status, work_body = browser_api_fetch(
            owner_page,
            "PUT",
            f"/api/v1/show-and-sells/{seg(pm_eid)}/slots/{seg(pm_slot_id)}/signups/{seg(sc.scout1_profile_id)}/work",
            {"actualMinutes": 45, "expectedVersion": 1},
        )
        assert work_status == 200, f"PM work confirm failed ({work_status}): {work_body}"

        # 1. Smart default on /campaign-reports for a non-unit-admin parent -> clean /campaign-reports/scout...
        smoke_page.goto(f"{_base_url()}/campaign-reports", wait_until="domcontentloaded")
        smoke_page.wait_for_url(
            lambda u: urllib.parse.urlsplit(u).path.startswith("/campaign-reports/scout"),
            timeout=15_000,
        )
        scout_hub = smoke_page.locator('#kw-campaign-reports-hub[data-mode="scout"]')
        expect(scout_hub).to_be_visible(timeout=15_000)
        assert_clean_url(smoke_page, "Non-admin smart default Scout Reports URL")
        expect(smoke_page.get_by_test_id("report-mode-tab-scout")).to_have_attribute("aria-selected", "true")

        # 2. Explicit Scout Report mode on /campaign-reports/scout/:p/:c.
        scout_path = f"/campaign-reports/scout/{bare_pid1}/{bare_cid1}"
        smoke_page.goto(f"{_base_url()}{scout_path}", wait_until="domcontentloaded")
        smoke_page.wait_for_url(lambda u: urllib.parse.urlsplit(u).path == scout_path, timeout=15_000)
        assert_clean_url(smoke_page, "Scout Report clean path")
        expect(scout_hub).to_be_visible(timeout=15_000)
        expect(smoke_page.get_by_test_id("report-profile-select")).to_be_visible()

        viewer = smoke_page.locator('kw-report-viewer[data-mode="scout-report"]')
        _wait_scout_report_ready(viewer)
        tz_abbr = datetime.now(denver_tz).strftime("%Z")
        gen_at = viewer.get_by_test_id("scout-report-generated-at").inner_text().strip()
        assert gen_at.startswith("Generated at: ") and tz_abbr in gen_at, gen_at

        chips = _summary_chips(viewer)
        assert chips == {
            "Individual Sales": _fmt_usd(sc.scout1_d2d_total_cents),
            "Approved Show & Sell Credits": _fmt_usd(sc.scout1_v2_credit_cents),
            "Combined Total": _fmt_usd(sc.scout1_d2d_total_cents + sc.scout1_v2_credit_cents),
        }, chips

        sections = viewer.locator("section.kw-report-table-section")
        expect(sections).to_have_count(5)
        titles = [sections.nth(i).locator("h6.kw-h6").inner_text().strip() for i in range(5)]
        assert titles == _SCOUT_TABLE_TITLES, titles

        _, ind_screen = _screen_table_rows(viewer, 0)
        assert ind_screen[0] == ["Product", "Orders", "Qty", "Sales Total"]
        assert ind_screen[1:] == [["Caramel", "1", "4", _fmt_usd(sc.scout1_d2d_total_cents)]], ind_screen
        assert "Customer" not in ind_screen[0] and "Phone" not in ind_screen[0] and "Email" not in ind_screen[0]
        assert _FORMULA_PAYLOAD not in sections.nth(0).inner_text()

        _, credits_screen = _screen_table_rows(viewer, 1)
        assert credits_screen[0] == ["Event", "Date", "Confirmed Min", "Credit"]
        assert len(credits_screen) == 2, credits_screen
        assert credits_screen[1][0] == sc.event_location and credits_screen[1][2:] == [
            "50",
            _fmt_usd(sc.scout1_v2_credit_cents),
        ], credits_screen
        credits_date_norm = _normalize_ws(credits_screen[1][1])
        morning_date_label = f"{pm_start.astimezone(denver_tz).strftime('%b')} {yesterday.day}, {yesterday.year}"
        assert (
            morning_date_label in credits_date_norm and "9:00 AM" in credits_date_norm and tz_abbr in credits_date_norm
        ), credits_date_norm

        _, pending_screen = _screen_table_rows(viewer, 2)
        assert pending_screen[0] == ["Event", "Date", "Status", "Confirmed Min"]
        assert len(pending_screen) == 2 and pending_screen[1][0] == pm_location, pending_screen
        assert pending_screen[1][2:] == ["Active", "45"], pending_screen[1]
        assert "2:00 PM" in _normalize_ws(pending_screen[1][1]), pending_screen[1]

        _, custody_screen = _screen_table_rows(viewer, 3)
        assert custody_screen == [["Product", "In Custody"], ["Caramel", "3"]], custody_screen

        _, shifts_screen = _screen_table_rows(viewer, 4)
        assert shifts_screen[0] == ["Event", "Shift", "Status", "Confirmed Min", "Calendar"], shifts_screen[0]
        assert len(shifts_screen) == 3, shifts_screen

        viewer_text = viewer.inner_text()
        assert _FORMULA_PAYLOAD not in viewer_text
        assert sc.scout2_seller_name not in viewer_text and sc.scout2_profile_id not in viewer_text
        _assert_quiet_viewer(viewer)

        # Per-row kw-ics-button .ics download with METHOD:PUBLISH, DESCRIPTION, and slug filename.
        ics_host = sections.nth(4).locator("kw-ics-button").first
        ics_location = ics_host.get_attribute("data-location") or ""
        ics_start_at = ics_host.get_attribute("data-start-at") or ""
        ics_tz = ics_host.get_attribute("data-timezone") or "America/Denver"
        expected_slug = re.sub(r"[^a-z0-9]+", "-", ics_location.lower()).strip("-") or "event"
        expected_ymd = (
            datetime.fromisoformat(ics_start_at.replace("Z", "+00:00"))
            .astimezone(ZoneInfo(ics_tz))
            .strftime("%Y-%m-%d")
        )
        with smoke_page.expect_download(timeout=20_000) as row_ics_info:
            ics_host.locator("button[data-ics-download]").click()
        row_ics_dl = row_ics_info.value
        assert row_ics_dl.suggested_filename == f"show-and-sell-{expected_slug}-{expected_ymd}.ics", (
            row_ics_dl.suggested_filename
        )
        row_ics_path = tmp_path / "scout_row_shift.ics"
        row_ics_dl.save_as(row_ics_path)
        row_ics_unfolded = row_ics_path.read_text(encoding="utf-8").replace("\r\n ", "")
        assert "METHOD:PUBLISH" in row_ics_unfolded and "BEGIN:VEVENT" in row_ics_unfolded
        row_desc = [line for line in row_ics_unfolded.splitlines() if line.startswith("DESCRIPTION:")]
        assert len(row_desc) == 1, row_ics_unfolded
        assert "Unit:" in row_desc[0] and "Campaign:" in row_desc[0] and "Slot:" in row_desc[0], row_desc[0]

        # download-scout-csv (5 blocks) and 5-sheet download-scout-xlsx reconcile with screen.
        with smoke_page.expect_download(timeout=20_000) as scout_csv_info:
            viewer.get_by_test_id("download-scout-csv").click()
        scout_csv_dl = scout_csv_info.value
        assert scout_csv_dl.suggested_filename.startswith("scout-") and scout_csv_dl.suggested_filename.endswith(
            "-report.csv"
        ), scout_csv_dl.suggested_filename
        scout_csv_path = tmp_path / "scout_report.csv"
        scout_csv_dl.save_as(scout_csv_path)
        raw_scout_csv = scout_csv_path.read_text(encoding="utf-8-sig")
        assert _FORMULA_PAYLOAD not in raw_scout_csv
        raw_blocks = [b for b in re.split(r"\r?\n\s*\r?\n", raw_scout_csv) if b.strip()]
        assert len(raw_blocks) == 5, f"Expected 5 CSV blocks, got {len(raw_blocks)}"
        expected_screens = [ind_screen, credits_screen, pending_screen, custody_screen, shifts_screen]
        expected_widths = [4, 4, 4, 2, 4]
        for idx, (block, exp_screen, width) in enumerate(zip(raw_blocks, expected_screens, expected_widths)):
            trimmed_screen = [row[:width] for row in exp_screen]
            parsed = _pad_rows(list(csv.reader(io.StringIO(block))), width)
            expected_rows = _pad_rows(_export_expected_rows(trimmed_screen), width)
            assert parsed == expected_rows, (
                f"Scout CSV block {idx} mismatch:\nPARSED={parsed}\nEXPECTED={expected_rows}"
            )

        with smoke_page.expect_download(timeout=20_000) as scout_xlsx_info:
            viewer.get_by_test_id("download-scout-xlsx").click()
        scout_xlsx_dl = scout_xlsx_info.value
        assert scout_xlsx_dl.suggested_filename.startswith("scout-") and scout_xlsx_dl.suggested_filename.endswith(
            "-report.xlsx"
        ), scout_xlsx_dl.suggested_filename
        scout_xlsx_path = tmp_path / "scout_report.xlsx"
        scout_xlsx_dl.save_as(scout_xlsx_path)
        sheets = _read_xlsx_workbook(scout_xlsx_path)
        assert [name for name, _ in sheets] == _SCOUT_XLSX_SHEETS, [name for name, _ in sheets]
        for idx, (width, exp_screen) in enumerate(zip(expected_widths, expected_screens)):
            trimmed_screen = [row[:width] for row in exp_screen]
            actual_rows = _pad_rows(sheets[idx][1], width)
            expected_rows = _pad_rows(_export_expected_rows(trimmed_screen), width)
            assert actual_rows == expected_rows, (
                f"Scout XLSX sheet {idx} mismatch:\nACTUAL={actual_rows}\nEXPECTED={expected_rows}"
            )
            assert _FORMULA_PAYLOAD not in [c for r in sheets[idx][1] for c in r]
        _assert_no_xlsx_formulas(scout_xlsx_path)

        _assert_no_violations_aaa(smoke_page, "#kw-campaign-reports-hub", "Scout Report mode before removal")

        # 3. Approved credits + orphan custody recovered AFTER Scout removal from the Unit Campaign.
        detail_status, detail_body = browser_api_fetch(
            owner_page, "GET", f"/api/v1/units/{seg(sc.unit_id)}/campaigns/{seg(sc.uc_id)}"
        )
        assert detail_status == 200, detail_body
        member = next(
            m
            for m in detail_body["members"]
            if str(m["profileId"]).split("#")[-1] == bare_pid1 and m.get("status") == "ACTIVE"
        )
        del_status, del_body = browser_api_fetch(
            owner_page,
            "DELETE",
            f"/api/v1/units/{seg(sc.unit_id)}/campaigns/{seg(sc.uc_id)}/members/{seg(sc.scout1_profile_id)}",
            {"expectedVersion": int(member["version"])},
        )
        assert del_status == 200, f"Member removal failed ({del_status}): {del_body}"

        smoke_page.goto(f"{_base_url()}{scout_path}", wait_until="domcontentloaded")
        _wait_scout_report_ready(viewer)
        post_chips = _summary_chips(viewer)
        assert post_chips["Approved Show & Sell Credits"] == _fmt_usd(sc.scout1_v2_credit_cents), post_chips
        post_credits_text = sections.nth(1).inner_text()
        assert sc.event_location in post_credits_text and _fmt_usd(sc.scout1_v2_credit_cents) in post_credits_text
        post_custody_cells = [
            [c.inner_text().strip() for c in row.locator("td").all()]
            for row in sections.nth(3).locator("tbody tr").all()
        ]
        assert post_custody_cells == [["Caramel", "3"]], post_custody_cells
        _assert_quiet_viewer(viewer)
        _assert_no_violations_aaa(smoke_page, "#kw-campaign-reports-hub", "Scout Report mode after removal")

        # 4. Quiet unjoined note for a campaign not linked to any Unit campaign (zero info/alert banners).
        solo_cat = _post_ok(
            smoke_page,
            "/api/v1/catalogs",
            {
                "catalogName": f"Solo Scout Catalog {run}",
                "products": [{"productName": "Caramel", "priceCents": _CARAMEL_CENTS, "sortOrder": 1}],
            },
        )
        solo_cat_id = tracker.track_catalog(str(solo_cat["catalogId"]))
        unjoined_prof = _post_ok(smoke_page, "/api/v1/profiles", {"sellerName": f"Unjoined Scout {run}"})
        unjoined_pid = tracker.track_profile(str(unjoined_prof["profileId"]), smoke_account_id)
        unjoined_camp = _post_ok(
            smoke_page,
            "/api/v1/campaigns",
            {
                "profileId": unjoined_pid,
                "campaignName": f"Standalone Camp {run}",
                "campaignYear": 2026,
                "catalogId": solo_cat_id,
            },
        )
        unjoined_cid = str(unjoined_camp["campaignId"])
        unjoined_path = f"/campaign-reports/scout/{unjoined_pid.split('#')[-1]}/{unjoined_cid.split('#')[-1]}"
        smoke_page.goto(f"{_base_url()}{unjoined_path}", wait_until="domcontentloaded")
        smoke_page.wait_for_url(lambda u: urllib.parse.urlsplit(u).path == unjoined_path, timeout=15_000)
        assert_clean_url(smoke_page, "Unjoined Scout Report clean URL")
        _wait_scout_report_ready(viewer)
        unjoined_note = viewer.locator("p.kw-report-empty-note").filter(
            has_text="This campaign is not linked to a Unit campaign."
        )
        expect(unjoined_note).to_have_count(1)
        expect(unjoined_note).to_have_text(
            "This campaign is not linked to a Unit campaign. Show & Sell credits, custody, and shifts appear once linked."
        )
        unjoined_sections = viewer.locator("section.kw-report-table-section")
        expect(unjoined_sections).to_have_count(5)
        expected_empty_notes = (
            "No individual orders recorded yet.",
            "No approved Show & Sell credits yet.",
            "No pending Show & Sell hours.",
            "No products currently held in custody.",
            "No Show & Sell shifts signed up yet.",
        )
        for idx, expected_title in enumerate(_SCOUT_TABLE_TITLES):
            expect(unjoined_sections.nth(idx).locator("h6.kw-h6")).to_have_text(expected_title)
            expect(unjoined_sections.nth(idx).locator("p.kw-report-empty-note")).to_have_text(expected_empty_notes[idx])
        expect(viewer.locator("table.kw-table")).to_have_count(0)
        assert _summary_chips(viewer) == {
            "Individual Sales": "$0.00",
            "Approved Show & Sell Credits": "$0.00",
            "Combined Total": "$0.00",
        }
        _assert_quiet_viewer(viewer)
        _assert_no_violations_aaa(smoke_page, "#kw-campaign-reports-hub", "Unjoined Scout Report quiet state")

        guards.assert_strict_csp_and_clean()
    finally:
        tracker.teardown()
