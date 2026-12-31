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

_CARAMEL_CENTS = 3000
_BUTTER_CENTS = 2000
_FORMULA_PAYLOAD = "=SUM(A1:A2)"
_NEUTRALIZED_FORMULA = "'=SUM(A1:A2)"
_UNIT_TABS = ("Show & Sells", "Sellers", "Inventory & Council Needs", "We Owe")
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


def _assert_single_table_exports_match_screen(viewer: Any, page: Page, tmp_path: Path, label: str) -> list[list[str]]:
    title, screen_rows = _screen_table_rows(viewer)
    csv_btn = viewer.locator('[data-report-export="csv"]')
    xlsx_btn = viewer.locator('[data-report-export="xlsx"]')
    with page.expect_download(timeout=20_000) as csv_info:
        csv_btn.click()
    csv_download = csv_info.value
    assert csv_download.suggested_filename.endswith(".csv"), csv_download.suggested_filename
    csv_path = tmp_path / f"{label}.csv"
    csv_download.save_as(csv_path)

    with page.expect_download(timeout=20_000) as xlsx_info:
        xlsx_btn.click()
    xlsx_download = xlsx_info.value
    assert xlsx_download.suggested_filename.endswith(".xlsx"), xlsx_download.suggested_filename
    xlsx_path = tmp_path / f"{label}.xlsx"
    xlsx_download.save_as(xlsx_path)

    expected = _export_expected_rows(screen_rows)
    csv_rows = _pad_rows(_read_csv_rows(csv_path), len(screen_rows[0]))
    assert csv_rows == expected, f"{label} ({title}) CSV mismatch:\nCSV={csv_rows}\nEXPECTED={expected}"

    sheets = _read_xlsx_workbook(xlsx_path)
    assert len(sheets) == 1, f"Expected single worksheet, got {[name for name, _ in sheets]}"
    xlsx_rows = _pad_rows(sheets[0][1], len(screen_rows[0]))
    assert xlsx_rows == expected, f"{label} ({title}) XLSX mismatch:\nXLSX={xlsx_rows}\nEXPECTED={expected}"

    # No formula elements may exist anywhere in the exported workbook.
    with zipfile.ZipFile(xlsx_path) as archive:
        for member in archive.namelist():
            if member.startswith("xl/worksheets/") and member.endswith(".xml"):
                root = ET.fromstring(archive.read(member))
                formulas = [el for el in root.iter() if el.tag.endswith("}f") or el.tag == "f"]
                assert not formulas, f"Formula cells present in {member}: {[el.text for el in formulas]}"
    return screen_rows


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


def _mount_html_fragment(page: Page, fragment_html: str) -> None:
    page.evaluate(
        """(html) => {
            const tpl = document.createElement('template');
            tpl.innerHTML = html;
            for (const oob of Array.from(tpl.content.querySelectorAll('[hx-swap-oob]'))) {
                const existing = oob.id ? document.getElementById(oob.id) : null;
                if (existing) {
                    existing.replaceWith(oob);
                } else {
                    oob.remove();
                }
            }
            const main = document.getElementById('kw-main-content');
            if (!main) throw new Error('Missing #kw-main-content container');
            main.replaceChildren(tpl.content);
        }""",
        fragment_html,
    )


@pytest.mark.smoke
def test_unit_campaign_reports_reconcile_and_aaa(
    owner_page: Page,
    contributor_page: Page,
    tmp_path: Path,
) -> None:
    tracker = CleanupTracker()
    guards = _PageGuards(owner_page)
    scout_guards = _PageGuards(contributor_page)
    viewer = owner_page.locator("kw-report-viewer")
    try:
        sc = _seed_report_scenario(owner_page, contributor_page, tracker)
        scout_guards.assert_strict_csp_and_clean()

        bare_u = sc.unit_id.split("#")[-1]
        bare_uc = sc.uc_id.split("#")[-1]
        canonical_reports_path = f"/campaign-reports/unit/{bare_u}/{bare_uc}"
        owner_page.goto(
            f"{_base_url()}/units/{bare_u}/campaigns/{bare_uc}/reports",
            wait_until="domcontentloaded",
        )
        owner_page.wait_for_url(
            lambda u: urllib.parse.urlsplit(u).path == canonical_reports_path,
            timeout=15_000,
        )
        expect(owner_page.locator("#kw-campaign-reports-stub")).to_be_visible(timeout=15_000)
        parts = urllib.parse.urlsplit(owner_page.url)
        assert parts.query == "" and parts.fragment == ""
        assert "%23" not in owner_page.url.lower() and "UNIT#" not in owner_page.url and "UC#" not in owner_page.url

        status, fragment = browser_api_fetch(
            owner_page,
            "GET",
            f"/api/ui/datasets/unit-campaigns/{seg(sc.uc_id)}/reports",
        )
        assert status == 200 and isinstance(fragment, str) and "kw-report-viewer" in fragment
        _mount_html_fragment(owner_page, fragment)
        _wait_viewer_table(viewer)

        subtab_buttons = viewer.locator(".kw-report-subtab")
        expect(subtab_buttons).to_have_count(4)
        for idx, name in enumerate(_UNIT_TABS):
            expect(subtab_buttons.nth(idx)).to_have_text(name)

        captured: dict[str, list[list[str]]] = {}
        for tab_name in _UNIT_TABS:
            btn = viewer.get_by_role("button", name=tab_name, exact=True)
            btn.click()
            expect(btn).to_have_attribute("aria-pressed", "true")
            expect(viewer.locator(".kw-report-subtab--active")).to_have_text(tab_name)
            captured[tab_name] = _assert_single_table_exports_match_screen(viewer, owner_page, tmp_path, tab_name)
            _assert_numeric_and_currency_totals(captured[tab_name])

        # Inventory & Council Needs column structure and distinct values.
        inv_headers = captured["Inventory & Council Needs"][0]
        phys_idx = inv_headers.index("Council Need (Physical Stock)")
        after_idx = inv_headers.index("Council Need (After Assignments)")
        assert after_idx == phys_idx + 1, f"Council need columns not side-by-side: {inv_headers}"
        with_idx = inv_headers.index("With Scouts")
        coo_idx = inv_headers.index("Council On Order")
        assert with_idx != coo_idx and abs(with_idx - coo_idx) > 1
        caramel_row = _find_row_containing(captured["Inventory & Council Needs"], "Caramel", col=0)
        assert caramel_row[with_idx] == "3", f"Expected 3 With Scouts on Caramel: {caramel_row}"
        assert caramel_row[coo_idx] == "8", f"Expected 8 Council On Order on Caramel: {caramel_row}"

        # SCOPE-1: spelled-out Approved Show & Sell Credits header/footer (no "S&S" abbreviation).
        seller_report_rows = captured["Sellers"]
        assert "Approved Show & Sell Credits" in seller_report_rows[0], seller_report_rows[0]
        assert seller_report_rows[-1][0] == "Total (Door-to-Door + Approved Show & Sell Credits)", seller_report_rows[
            -1
        ]
        assert all("S&S" not in cell for row in seller_report_rows for cell in row), seller_report_rows

        # Formula injection neutralization on Sellers (sellerName) and We Owe (buyerName).
        seller_screen = _find_row_containing(captured["Sellers"], _FORMULA_PAYLOAD, col=0)
        assert seller_screen[0] == _FORMULA_PAYLOAD
        owe_buyer_col = captured["We Owe"][0].index("Buyer")
        owe_screen = _find_row_containing(captured["We Owe"], _FORMULA_PAYLOAD, col=owe_buyer_col)
        assert owe_screen[owe_buyer_col] == _FORMULA_PAYLOAD

        # Re-read exported CSVs to assert neutralized literal bytes on disk.
        for label, needle in (("Sellers", _NEUTRALIZED_FORMULA), ("We Owe", _NEUTRALIZED_FORMULA)):
            raw_csv = (tmp_path / f"{label}.csv").read_text(encoding="utf-8")
            assert needle in raw_csv, f"Neutralized formula missing in {label}.csv"
            csv_rows = _read_csv_rows(tmp_path / f"{label}.csv")
            assert _FORMULA_PAYLOAD not in [c for r in csv_rows for c in r], f"Unneutralized cell in {label}.csv"
            assert needle in [c for r in csv_rows for c in r]

        violations = run_axe_aaa(owner_page, "kw-report-viewer")
        assert not violations, f"Axe WCAG AAA violations on Unit Campaign reports: {violations}"
        guards.assert_strict_csp_and_clean()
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
        assert labels == ["Live / Current", "v2 (APPROVED)", "v1 (SUPERSEDED)"], labels

        # v1 (SUPERSEDED) snapshot: historical rounding credits and cash metrics.
        with owner_page.expect_response(
            lambda r: "finalizationVersion=1" in r.url and f"/show-and-sells/{seg(sc.event_id)}" in r.url,
            timeout=20_000,
        ):
            select.select_option(value="1")
        expect(select).to_have_value("1")
        _wait_viewer_table(viewer)
        expect(viewer).to_contain_text(_fmt_usd(sc.scout1_v1_credit_cents))
        assert _summary_metric_value(viewer, "Event Status / Version") == "SUPERSEDED / v1"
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
        assert _summary_metric_value(viewer, "Event Status / Version") == "APPROVED / v2"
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
        assert "/ v" in _summary_metric_value(viewer, "Event Status / Version")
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
        assert _summary_metric_value(viewer, "Event Status / Version") == "SUPERSEDED / v1"
        header = owner_page.locator("#kw-ss-shell-header")
        expect(header).to_contain_text("Finalized")
        expect(header).to_contain_text("America/Denver")
        header_text = header.inner_text()
        assert "FINALIZED" not in header_text, header_text
        assert "Split:" not in header_text, header_text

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

        # Scout-specific credits, custody, and shifts tables from buildScoutCampaignReport.
        sections = viewer.locator("section.kw-report-table-section")
        expect(sections).to_have_count(3)
        titles = [sections.nth(i).locator("h6").inner_text().strip() for i in range(3)]
        assert titles == ["Show & Sell Credits", "Custody", "My Show & Sell Shifts"], titles

        credits_text = sections.nth(0).inner_text()
        assert sc.event_location in credits_text, f"Expected hydrated event location in {credits_text}"
        assert "EVENT#" not in credits_text, credits_text
        assert _fmt_usd(sc.scout1_v2_credit_cents) in credits_text, (
            f"Expected Scout 1 approved credit {_fmt_usd(sc.scout1_v2_credit_cents)} in {credits_text}"
        )
        assert _fmt_usd(sc.scout2_v2_credit_cents) not in credits_text

        custody_rows = sections.nth(1).locator("tbody tr")
        expect(custody_rows).to_have_count(1)
        custody_cells = [c.inner_text().strip() for c in custody_rows.first.locator("td").all()]
        assert custody_cells == ["Caramel", "3"], custody_cells

        shifts_rows = sections.nth(2).locator("tbody tr")
        expect(shifts_rows).to_have_count(1)
        shift_cells = [c.inner_text().strip() for c in shifts_rows.first.locator("td").all()]
        assert shift_cells[-2] == "ACTIVE" and shift_cells[-1] == "50", shift_cells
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
        expect(sections).to_have_count(3)
        titles = [sections.nth(i).locator("h6").inner_text().strip() for i in range(3)]
        assert titles == ["Show & Sell Credits", "Custody", "My Show & Sell Shifts"], titles

        credits_section = sections.nth(0)
        expect(credits_section.locator("tbody tr")).to_have_count(0)
        assert "$0.00" in credits_section.inner_text()

        custody_rows = sections.nth(1).locator("tbody tr")
        expect(custody_rows).to_have_count(1)
        custody_cells = [c.inner_text().strip() for c in custody_rows.first.locator("td").all()]
        assert custody_cells == ["Caramel", "2"], custody_cells

        shifts_rows = sections.nth(2).locator("tbody tr")
        expect(shifts_rows).to_have_count(1)
        shift_cells = [c.inner_text().strip() for c in shifts_rows.first.locator("td").all()]
        assert location in shift_cells[0] and shift_cells[-2] == "ACTIVE", shift_cells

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
