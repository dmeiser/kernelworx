# cspell:ignore kw testid
from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator, Page, expect

from tests.e2e.floci_helpers import (
    CleanupTracker,
    browser_account_id,
    browser_api_fetch,
    seg,
)
from tests.e2e.pages.base_page import BasePage
from tests.e2e.pages.inventory_page import InventoryPage
from tests.e2e.pages.show_sell_page import ShowSellPage
from tests.e2e.pages.units_page import UnitsPage
from tests.e2e.ui_geometry import assert_page_geometry_clean

_DENVER = ZoneInfo("America/Denver")
_QR_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "payment_qr.png"
_VIEWPORTS = [{"width": 1440, "height": 900}, {"width": 390, "height": 844}]
_VIEWPORT_IDS = ["desktop-1440x900", "mobile-390x844"]


def _base_url() -> str:
    return os.getenv("E2E_BASE_URL", "https://localhost:5173").rstrip("/")


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _denver_at(days_from_today: int, hour: int, minute: int = 0) -> datetime:
    target = (datetime.now(_DENVER) + timedelta(days=days_from_today)).date()
    local_dt = datetime(target.year, target.month, target.day, hour, minute, tzinfo=_DENVER)
    return local_dt.astimezone(UTC)


def _post_ok(page: Page, path: str, body: dict[str, Any], expected: tuple[int, ...] = (201,)) -> dict[str, Any]:
    status, payload = browser_api_fetch(page, "POST", path, body)
    assert status in expected, f"POST {path} failed ({status}): {payload}"
    assert isinstance(payload, dict), payload
    return payload


def _seed_unit_uc(
    page: Page,
    tracker: CleanupTracker,
    run: str,
    label: str,
) -> tuple[str, str, str, dict[str, str]]:
    cat = _post_ok(
        page,
        "/api/v1/catalogs",
        {
            "catalogName": f"Geometry {label} {run}",
            "products": [
                {"productName": "Caramel", "priceCents": 3000, "sortOrder": 1},
                {"productName": "Butter", "priceCents": 2000, "sortOrder": 2},
            ],
        },
    )
    catalog_id = tracker.track_catalog(str(cat["catalogId"]))
    products = {str(p["productName"]): str(p["productId"]) for p in cat["products"]}

    unit_num = 20_000 + (int(run, 16) % 60_000)
    unit = _post_ok(
        page,
        "/api/v1/units",
        {
            "unitType": "Pack",
            "unitNumber": unit_num,
            "city": f"Boulder {label} {run}",
            "state": "CO",
            "timezone": "America/Denver",
        },
    )
    unit_id = tracker.track_unit(str(unit["unitId"]))
    uc = _post_ok(
        page,
        f"/api/v1/units/{seg(unit_id)}/campaigns",
        {"campaignName": f"Geometry UC {label} {run}", "campaignYear": 2026, "catalogId": catalog_id},
    )
    uc_id = tracker.track_unit_campaign(str(uc["unitCampaignId"]))
    return unit_id, uc_id, str(uc["joinCode"]), products


def _create_event(
    page: Page,
    tracker: CleanupTracker,
    uc_id: str,
    *,
    location: str,
    start_utc: datetime,
    end_utc: datetime,
    slots: list[dict[str, Any]],
    product_ids: list[str],
    we_owe_enabled: bool = False,
) -> dict[str, Any]:
    payload = _post_ok(
        page,
        f"/api/v1/show-and-sells/unit-campaigns/{seg(uc_id)}",
        {
            "locationName": location,
            "startAt": _iso(start_utc),
            "endAt": _iso(end_utc),
            "splitMethod": "EQUAL",
            "weOweEnabled": we_owe_enabled,
            "productIds": product_ids,
            "slots": slots,
        },
    )
    event = dict(payload["event"])
    tracker.track_event(str(event["showAndSellId"]))
    return event


def _join_profile_on_page(page: Page, tracker: CleanupTracker, join_code: str, name: str) -> tuple[str, str]:
    owner_id = browser_account_id(page)
    prof = _post_ok(page, "/api/v1/profiles", {"sellerName": name})
    pid = tracker.track_profile(str(prof["profileId"]), owner_id)
    joined = _post_ok(page, "/api/v1/units/join", {"joinCode": join_code, "profileId": pid}, expected=(200, 201))
    return pid, str(joined["campaignId"])


def _dismiss_toasts(page: Page) -> None:
    close_buttons = page.locator("#kw-toast-region .kw-toast button[data-toast-close]")
    for _ in range(10):
        if close_buttons.count() == 0:
            break
        try:
            close_buttons.first.click(timeout=1_000)
        except PlaywrightError:
            continue
    expect(page.locator("#kw-toast-region .kw-toast")).to_have_count(0, timeout=10_000)


def _assert_dialog_fully_closed(page: Page, dialog: Locator) -> None:
    expect(dialog).to_be_hidden(timeout=10_000)
    expect(page.locator("dialog[open]")).to_have_count(0, timeout=10_000)
    BasePage(page).wait_for_settled()


@pytest.mark.smoke
@pytest.mark.parametrize("viewport", _VIEWPORTS, ids=_VIEWPORT_IDS)
def test_ui_geometry_unit_detail_four_tab_shell(
    owner_page: Page,
    viewport: dict[str, int],
) -> None:
    page = owner_page
    page.set_viewport_size(viewport)
    vp_label = f"{viewport['width']}x{viewport['height']}"
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        unit_id, _, _, _ = _seed_unit_uc(page, tracker, run, "UD")
        units = UnitsPage(page)

        units.goto_unit(unit_id, tab="settings")
        assert_page_geometry_clean(
            page,
            f"unit detail settings {vp_label}",
            key_locators=(page.locator("#kw-unit-tab-settings"), page.locator("#kw-unit-settings-type")),
        )

        units.open_unit_tab("campaigns")
        assert_page_geometry_clean(
            page,
            f"unit detail campaigns {vp_label}",
            key_locators=(
                page.locator("#kw-unit-tab-campaigns"),
                page.locator('#kw-unit-tab-panel button[data-dialog-open="kw-create-uc-dialog"]'),
            ),
        )

        units.open_unit_tab("payments")
        assert_page_geometry_clean(
            page,
            f"unit detail payments {vp_label}",
            key_locators=(page.locator("#kw-unit-tab-payments"), page.locator("#kw-unit-pm-new-name")),
        )

        units.open_unit_tab("access")
        assert_page_geometry_clean(
            page,
            f"unit detail access (admins & invites) {vp_label}",
            key_locators=(page.locator("#kw-unit-tab-access"), page.locator("#kw-unit-invite-days")),
        )
        assert page.url.startswith(f"{_base_url()}/units/")
    finally:
        tracker.teardown()


@pytest.mark.smoke
@pytest.mark.parametrize("viewport", _VIEWPORTS, ids=_VIEWPORT_IDS)
def test_ui_geometry_unit_campaign_shell_and_stock_modals(
    owner_page: Page,
    viewport: dict[str, int],
) -> None:
    page = owner_page
    page.set_viewport_size(viewport)
    vp_label = f"{viewport['width']}x{viewport['height']}"
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        unit_id, uc_id, _, products = _seed_unit_uc(page, tracker, run, "UC")
        caramel_id = products["Caramel"]
        _post_ok(
            page,
            f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/receipts",
            {"productId": caramel_id, "quantity": 12, "expectedVersion": 0},
        )
        _create_event(
            page,
            tracker,
            uc_id,
            location=f"UC Geometry Booth {run}",
            start_utc=_denver_at(1, 9),
            end_utc=_denver_at(1, 12),
            product_ids=[caramel_id],
            slots=[
                {
                    "label": "Morning",
                    "startAt": _iso(_denver_at(1, 9)),
                    "endAt": _iso(_denver_at(1, 11)),
                    "capacity": 2,
                }
            ],
            we_owe_enabled=True,
        )

        inv = InventoryPage(page)
        inv.goto_uc_tab(unit_id, uc_id, "stock")
        expect(page.locator('#kw-uc-tablist [role="tab"]')).to_have_count(7)
        assert_page_geometry_clean(
            page,
            f"UC stock tab {vp_label}",
            key_locators=(inv.uc_tab("stock"), inv.stock_trigger("receipt", caramel_id)),
        )

        tab_extra: dict[str, Locator] = {
            "custody": page.locator("button[data-open-custody-issue-dialog]").first,
            "orders": inv.uc_tab("orders"),
            "credits": inv.uc_tab("credits"),
            "movements": page.locator("#kw-movements-product-filter"),
            "we-owe": page.locator("#kw-we-owe-status"),
            "show-sells": page.get_by_test_id("open-ss-create-dialog"),
        }
        for tab in ("custody", "orders", "credits", "movements", "we-owe", "show-sells"):
            inv.open_uc_tab(tab)
            assert_page_geometry_clean(
                page,
                f"UC {tab} tab {vp_label}",
                key_locators=(inv.uc_tab(tab), tab_extra[tab]),
            )

        inv.open_uc_tab("stock")
        for kind, dialog_id in (
            ("receipt", "kw-stock-receipt-dialog"),
            ("adjust", "kw-stock-adjust-dialog"),
            ("on-order", "kw-stock-on-order-dialog"),
        ):
            dialog = inv.open_stock_dialog(kind, caramel_id)
            assert_page_geometry_clean(
                page,
                f"UC stock {kind} dialog {vp_label}",
                root_selector=f"#{dialog_id}",
                key_locators=(
                    dialog.locator('input[type="number"]').first,
                    dialog.get_by_role("button", name="Cancel", exact=True),
                ),
            )
            dialog.get_by_role("button", name="Cancel", exact=True).click()
            _assert_dialog_fully_closed(page, dialog)
    finally:
        tracker.teardown()


@pytest.mark.smoke
@pytest.mark.parametrize("viewport", _VIEWPORTS, ids=_VIEWPORT_IDS)
def test_ui_geometry_show_sell_event_shell_dialogs_and_finalization(
    owner_page: Page,
    viewport: dict[str, int],
) -> None:
    page = owner_page
    page.set_viewport_size(viewport)
    vp_label = f"{viewport['width']}x{viewport['height']}"
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        unit_id, uc_id, join_code, products = _seed_unit_uc(page, tracker, run, "SS")
        caramel_id, butter_id = products["Caramel"], products["Butter"]

        units = UnitsPage(page)
        units.goto_unit(unit_id)
        units.add_payment_method(f"Venmo {run}")
        units.upload_payment_method_qr(f"Venmo {run}", _QR_FIXTURE_PATH)

        _post_ok(
            page,
            f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/receipts",
            {"productId": caramel_id, "quantity": 10, "expectedVersion": 0},
        )
        _post_ok(
            page,
            f"/api/v1/inventory/unit-campaigns/{seg(uc_id)}/receipts",
            {"productId": butter_id, "quantity": 10, "expectedVersion": 0},
        )

        pid, _ = _join_profile_on_page(page, tracker, join_code, f"Geom Scout {run}")
        ev_start, ev_end = _denver_at(-1, 9), _denver_at(-1, 12)
        event = _create_event(
            page,
            tracker,
            uc_id,
            location=f"SS Geometry Booth {run}",
            start_utc=ev_start,
            end_utc=ev_end,
            product_ids=[caramel_id, butter_id],
            slots=[
                {
                    "label": "Slot One",
                    "startAt": _iso(ev_start),
                    "endAt": _iso(ev_start + timedelta(hours=2)),
                    "capacity": 4,
                },
                {
                    "label": "Slot Two",
                    "startAt": _iso(ev_start + timedelta(hours=2)),
                    "endAt": _iso(ev_end),
                    "capacity": 4,
                },
            ],
        )
        event_id = str(event["showAndSellId"])
        slot_id = str(event["slots"][0]["slotId"])
        _post_ok(page, f"/api/v1/show-and-sells/{seg(event_id)}/slots/{seg(slot_id)}/signups", {"profileId": pid})
        work_status, work_body = browser_api_fetch(
            page,
            "PUT",
            f"/api/v1/show-and-sells/{seg(event_id)}/slots/{seg(slot_id)}/signups/{seg(pid)}/work",
            {"actualMinutes": 60, "expectedVersion": 1},
        )
        assert work_status == 200, f"Work confirm failed ({work_status}): {work_body}"

        ss = ShowSellPage(page)
        ss.goto_event(unit_id, uc_id, event_id, tab="allocations")
        ss.set_allocations({caramel_id: 4, butter_id: 4})
        ss.open_sales_tab()
        ss.record_sale(items={caramel_id: (1, 0)}, payment_method="Cash")

        tab_controls: dict[str, Locator] = {
            "allocations": ss.allocations_form().locator('input[name="remainingQty"]').first,
            "slots": page.get_by_test_id("ss-generate-slots-btn"),
            "work": ss.work_minutes_input(pid, slot_id),
            "sales": ss.sales_desk().locator('input[data-qty-kind="immediate"]').first,
            "finalization": ss.finalization_form().locator("#kw-fin-actual-cash"),
            "report": ss.event_tab_panel().locator("[data-snapshot-select]"),
        }
        openers = {
            "allocations": ss.open_allocations_tab,
            "slots": ss.open_slots_tab,
            "work": ss.open_work_tab,
            "sales": ss.open_sales_tab,
            "finalization": ss.open_finalization_tab,
            "report": ss.open_report_tab,
        }
        for tab in ("allocations", "slots", "work", "sales", "finalization", "report"):
            openers[tab]()
            if tab == "report":
                expect(tab_controls[tab]).to_be_visible(timeout=20_000)
            _dismiss_toasts(page)
            assert_page_geometry_clean(
                page,
                f"SS {tab} tab {vp_label}",
                key_locators=(page.locator(f"#kw-ss-tab-{tab}"), tab_controls[tab]),
            )

        ss.goto_event(unit_id, uc_id, event_id, tab="slots")
        bulk_form = ss.open_generate_slots_dialog()
        bulk_dialog = ss.generate_slots_dialog()
        assert_page_geometry_clean(
            page,
            f"SS bulk slots dialog {vp_label}",
            root_selector="#kw-generate-slots-dialog",
            key_locators=(
                bulk_form.locator("#kw-bulk-start-time"),
                bulk_form.locator("#kw-bulk-duration"),
                bulk_form.get_by_role("button", name="Cancel", exact=True),
            ),
        )
        bulk_form.get_by_role("button", name="Cancel", exact=True).click()
        _assert_dialog_fully_closed(page, bulk_dialog)

        ss.goto_event(unit_id, uc_id, event_id, tab="sales")
        ss.open_print_sheets_modal()
        ss.wait_for_print_qr_ready()
        print_dialog = ss.print_sheets_dialog()
        assert_page_geometry_clean(
            page,
            f"SS printable sheets dialog {vp_label}",
            root_selector="#kw-print-sheets-dialog",
            key_locators=(
                ss.print_dialog_tab_button("sales"),
                ss.print_dialog_tab_button("payment"),
                print_dialog.locator('button[data-dialog-close="kw-print-sheets-dialog"]').last,
            ),
        )
        ss.close_print_sheets_modal()
        expect(page.locator("dialog[open]")).to_have_count(0, timeout=10_000)
    finally:
        tracker.teardown()


@pytest.mark.smoke
@pytest.mark.parametrize("viewport", _VIEWPORTS, ids=_VIEWPORT_IDS)
def test_ui_geometry_multi_kid_show_sell_hub_pages(
    owner_page: Page,
    viewport: dict[str, int],
) -> None:
    page = owner_page
    page.set_viewport_size(viewport)
    vp_label = f"{viewport['width']}x{viewport['height']}"
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        unit_id, uc_id, join_code, products = _seed_unit_uc(page, tracker, run, "Hub")
        caramel_id = products["Caramel"]
        _join_profile_on_page(page, tracker, join_code, f"Kid One {run}")
        _join_profile_on_page(page, tracker, join_code, f"Kid Two {run}")

        future_start, future_end = _denver_at(1, 9), _denver_at(1, 12)
        future_ev = _create_event(
            page,
            tracker,
            uc_id,
            location=f"Multi Kid Hub Booth {run}",
            start_utc=future_start,
            end_utc=future_end,
            product_ids=[caramel_id],
            slots=[
                {
                    "label": "Hub Shift A",
                    "startAt": _iso(future_start),
                    "endAt": _iso(future_start + timedelta(hours=2)),
                    "capacity": 3,
                }
            ],
        )
        future_id = str(future_ev["showAndSellId"])
        future_slot = str(future_ev["slots"][0]["slotId"])
        _create_event(
            page,
            tracker,
            uc_id,
            location=f"Multi Kid Past Booth {run}",
            start_utc=_denver_at(-1, 9),
            end_utc=_denver_at(-1, 11),
            product_ids=[caramel_id],
            slots=[
                {
                    "label": "Past Hub Shift",
                    "startAt": _iso(_denver_at(-1, 9)),
                    "endAt": _iso(_denver_at(-1, 11)),
                    "capacity": 2,
                }
            ],
        )

        ss = ShowSellPage(page)
        ss.goto_hub()
        assert_page_geometry_clean(
            page,
            f"/show-sells hub {vp_label}",
            key_locators=(
                ss.hub_include_past_switch(),
                ss.hub_event_card(future_id).get_by_role("link", name="View Shifts"),
            ),
        )

        ss.toggle_include_past(True)
        assert_page_geometry_clean(
            page,
            f"/show-sells/past hub {vp_label}",
            key_locators=(ss.hub_include_past_switch(),),
        )

        ss.toggle_include_past(False)
        ss.goto_hub_detail(future_id)
        form = ss.hub_signup_form(future_slot)
        expect(form).to_be_visible(timeout=15_000)
        assert_page_geometry_clean(
            page,
            f"/show-sells/:id drill-in {vp_label}",
            key_locators=(
                form.locator('select[name="profileId"]'),
                form.get_by_role("button", name="Sign Up", exact=True),
            ),
        )
    finally:
        tracker.teardown()


@pytest.mark.smoke
@pytest.mark.parametrize("viewport", _VIEWPORTS, ids=_VIEWPORT_IDS)
def test_ui_geometry_global_campaign_reports_unit_and_scout_modes(
    owner_page: Page,
    viewport: dict[str, int],
) -> None:
    page = owner_page
    page.set_viewport_size(viewport)
    vp_label = f"{viewport['width']}x{viewport['height']}"
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        unit_id, uc_id, join_code, products = _seed_unit_uc(page, tracker, run, "Rep")
        caramel_id = products["Caramel"]
        pid, cid = _join_profile_on_page(page, tracker, join_code, f"Report Scout {run}")

        _post_ok(
            page,
            f"/api/v1/campaigns/{seg(cid)}/orders",
            {
                "customerName": f"Geom Buyer {run}",
                "orderDate": datetime.now(_DENVER).date().isoformat(),
                "paymentMethod": "Cash",
                "lineItems": [{"productId": caramel_id, "quantity": 2}],
            },
        )

        ev_start, ev_end = _denver_at(-1, 10), _denver_at(-1, 12)
        event = _create_event(
            page,
            tracker,
            uc_id,
            location=f"Report Geometry Booth {run}",
            start_utc=ev_start,
            end_utc=ev_end,
            product_ids=[caramel_id],
            slots=[
                {
                    "label": "Report Shift",
                    "startAt": _iso(ev_start),
                    "endAt": _iso(ev_end),
                    "capacity": 2,
                }
            ],
        )
        eid = str(event["showAndSellId"])
        slot_id = str(event["slots"][0]["slotId"])
        _post_ok(page, f"/api/v1/show-and-sells/{seg(eid)}/slots/{seg(slot_id)}/signups", {"profileId": pid})
        work_status, work_body = browser_api_fetch(
            page,
            "PUT",
            f"/api/v1/show-and-sells/{seg(eid)}/slots/{seg(slot_id)}/signups/{seg(pid)}/work",
            {"actualMinutes": 45, "expectedVersion": 1},
        )
        assert work_status == 200, f"Work confirm failed ({work_status}): {work_body}"

        base_page = BasePage(page)
        u_bare, uc_bare = unit_id.split("#")[-1], uc_id.split("#")[-1]
        unit_path = f"/campaign-reports/unit/{u_bare}/{uc_bare}"
        page.goto(f"{_base_url()}{unit_path}", wait_until="domcontentloaded")
        expect(page.locator('#kw-campaign-reports-hub[data-mode="unit"]')).to_be_visible(timeout=15_000)
        unit_viewer = page.locator('kw-report-viewer[data-mode="unit-campaign"]')
        expect(unit_viewer.get_by_test_id("download-show-sell-csv")).to_be_visible(timeout=20_000)
        base_page.wait_for_settled()
        assert_page_geometry_clean(
            page,
            f"Global campaign reports Unit mode {vp_label}",
            key_locators=(
                page.get_by_test_id("report-unit-select"),
                page.get_by_test_id("unit-report-tab-show-sell"),
                page.get_by_test_id("download-show-sell-csv"),
            ),
        )

        seller_tab = unit_viewer.get_by_test_id("unit-report-tab-seller")
        seller_tab.click()
        expect(seller_tab).to_have_attribute("aria-pressed", "true")
        expect(unit_viewer.get_by_test_id("download-seller-csv")).to_be_visible()
        assert_page_geometry_clean(
            page,
            f"Global campaign reports Unit Seller tab {vp_label}",
            key_locators=(page.get_by_test_id("unit-report-tab-seller"), page.get_by_test_id("download-seller-csv")),
        )

        p_bare, c_bare = pid.split("#")[-1], cid.split("#")[-1]
        scout_path = f"/campaign-reports/scout/{p_bare}/{c_bare}"
        page.goto(f"{_base_url()}{scout_path}", wait_until="domcontentloaded")
        expect(page.locator('#kw-campaign-reports-hub[data-mode="scout"]')).to_be_visible(timeout=15_000)
        scout_viewer = page.locator('kw-report-viewer[data-mode="scout-report"]')
        expect(scout_viewer.get_by_test_id("scout-report-generated-at")).to_be_visible(timeout=20_000)
        expect(scout_viewer.get_by_test_id("download-scout-csv")).to_be_visible()
        base_page.wait_for_settled()
        assert_page_geometry_clean(
            page,
            f"Global campaign reports Scout mode {vp_label}",
            key_locators=(
                page.get_by_test_id("report-profile-select"),
                page.get_by_test_id("download-scout-csv"),
                scout_viewer.locator("kw-ics-button button[data-ics-download]").first,
            ),
        )
    finally:
        tracker.teardown()
