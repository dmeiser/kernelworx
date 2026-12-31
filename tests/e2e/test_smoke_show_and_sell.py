# cspell:ignore Arvada kw Littleton Loveland referrerpolicy
from __future__ import annotations

import json
import os
import re
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from boto3.dynamodb.conditions import Key
from playwright.sync_api import Page, expect

from tests.e2e.floci_helpers import CleanupTracker, browser_api_fetch, ddb_table, run_axe_aaa, seg
from tests.e2e.pages.inventory_page import InventoryPage
from tests.e2e.pages.show_sell_page import ShowSellPage
from tests.e2e.pages.units_page import UnitsPage
from tests.e2e.ui_geometry import assert_buttons_have_spacing, assert_clean_url, assert_dialog_padding_clean

_DENVER = ZoneInfo("America/Denver")
_CARAMEL_PRICE_CENTS = 3000
_BUTTER_PRICE_CENTS = 2000
_CHOCOLATE_PRICE_CENTS = 2500
_QR_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "payment_qr.png"


def _denver_at(days_from_today: int, hour: int, minute: int = 0) -> datetime:
    target = (datetime.now(_DENVER) + timedelta(days=days_from_today)).date()
    local_dt = datetime(target.year, target.month, target.day, hour, minute, tzinfo=_DENVER)
    return local_dt.astimezone(UTC)


def _denver_full_day_bounds() -> tuple[datetime, datetime]:
    today = datetime.now(_DENVER).date()
    start_local = datetime(today.year, today.month, today.day, 0, 0, 0, tzinfo=_DENVER)
    end_local = datetime(today.year, today.month, today.day, 23, 59, 59, tzinfo=_DENVER)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def _fmt_local(dt_utc: datetime) -> str:
    return dt_utc.astimezone(_DENVER).strftime("%Y-%m-%dT%H:%M")


def _date_local(dt_utc: datetime) -> str:
    return dt_utc.astimezone(_DENVER).strftime("%Y-%m-%d")


def _time_local(dt_utc: datetime) -> str:
    return dt_utc.astimezone(_DENVER).strftime("%H:%M")


def _fmt_iso(dt_utc: datetime) -> str:
    return dt_utc.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _base_url() -> str:
    return os.getenv("E2E_BASE_URL", "https://localhost:5173").rstrip("/")


def _slugify_location(location_name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", location_name.lower()).strip("-") or "event"


def _create_catalog(page: Page, tracker: CleanupTracker, run: str) -> tuple[str, dict[str, str]]:
    status, body = browser_api_fetch(
        page,
        "POST",
        "/api/v1/catalogs",
        {
            "catalogName": f"E2E Phase5 Popcorn {run}",
            "products": [
                {"productName": "Caramel", "priceCents": _CARAMEL_PRICE_CENTS, "sortOrder": 1},
                {"productName": "Butter", "priceCents": _BUTTER_PRICE_CENTS, "sortOrder": 2},
                {"productName": "Chocolate", "priceCents": _CHOCOLATE_PRICE_CENTS, "sortOrder": 3},
            ],
        },
    )
    assert status == 201, f"Catalog creation failed ({status}): {body}"
    catalog_id = tracker.track_catalog(str(body["catalogId"]))
    product_ids = {str(p["productName"]): str(p["productId"]) for p in body["products"]}
    return catalog_id, product_ids


def _create_denver_unit(page: Page, tracker: CleanupTracker, city: str) -> str:
    status, body = browser_api_fetch(
        page,
        "POST",
        "/api/v1/units",
        {
            "unitType": "Pack",
            "unitNumber": 3150,
            "city": city,
            "state": "CO",
            "timezone": "America/Denver",
        },
    )
    assert status == 201, f"Unit creation failed ({status}): {body}"
    return tracker.track_unit(str(body["unitId"]))


def _create_unit_campaign(
    page: Page,
    tracker: CleanupTracker,
    unit_id: str,
    catalog_id: str,
    name: str,
    year: int = 2026,
) -> tuple[str, str]:
    status, body = browser_api_fetch(
        page,
        "POST",
        f"/api/v1/units/{seg(unit_id)}/campaigns",
        {"campaignName": name, "campaignYear": year, "catalogId": catalog_id},
    )
    assert status == 201, f"Unit Campaign creation failed ({status}): {body}"
    uc_id = tracker.track_unit_campaign(str(body["unitCampaignId"]))
    return uc_id, str(body["joinCode"])


def _create_profile(page: Page, tracker: CleanupTracker, seller_name: str) -> str:
    status, body = browser_api_fetch(page, "POST", "/api/v1/profiles", {"sellerName": seller_name})
    assert status == 201, f"Profile creation failed ({status}): {body}"
    profile_id = str(body["profileId"])
    owner_id = str(body["ownerAccountId"]) if body.get("ownerAccountId") else None
    return tracker.track_profile(profile_id, owner_id)


def _join_scout(
    admin_page: Page,
    scout_page: Page,
    tracker: CleanupTracker,
    unit_id: str,
    uc_id: str,
    join_code: str,
    seller_name: str,
) -> tuple[str, str]:
    profile_id = _create_profile(scout_page, tracker, seller_name)
    status, body = browser_api_fetch(
        scout_page,
        "POST",
        "/api/v1/units/join",
        {"joinCode": join_code, "profileId": profile_id},
    )
    assert status in (200, 201), f"Join failed ({status}): {body}"
    d_status, d_body = browser_api_fetch(
        admin_page,
        "GET",
        f"/api/v1/units/{seg(unit_id)}/campaigns/{seg(uc_id)}",
    )
    assert d_status == 200, f"Unit Campaign fetch failed ({d_status}): {d_body}"
    member = next(m for m in d_body["members"] if m["profileId"] == profile_id)
    return profile_id, str(member["campaignId"])


def _get_event_detail(page: Page, event_id: str) -> dict[str, Any]:
    status, body = browser_api_fetch(page, "GET", f"/api/v1/show-and-sells/{seg(event_id)}")
    assert status == 200, f"Event fetch failed ({status}): {body}"
    return dict(body)


def _patch_event_api(page: Page, event_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    detail = _get_event_detail(page, event_id)
    status, body = browser_api_fetch(
        page,
        "PATCH",
        f"/api/v1/show-and-sells/{seg(event_id)}",
        {"expectedVersion": int(detail["event"]["version"]), **updates},
    )
    assert status == 200, f"Event patch failed ({status}): {body}"
    return dict(body)


def _create_event_api(
    page: Page,
    tracker: CleanupTracker,
    uc_id: str,
    *,
    location_name: str,
    start_utc: datetime,
    end_utc: datetime,
    product_ids: list[str],
    slots: list[dict[str, Any]],
    split_method: str = "EQUAL",
    we_owe_enabled: bool = False,
    address: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "locationName": location_name,
        "startAt": _fmt_iso(start_utc),
        "endAt": _fmt_iso(end_utc),
        "splitMethod": split_method,
        "weOweEnabled": we_owe_enabled,
        "productIds": product_ids,
        "slots": slots,
    }
    if address is not None:
        payload["address"] = address
    status, body = browser_api_fetch(
        page,
        "POST",
        f"/api/v1/show-and-sells/unit-campaigns/{seg(uc_id)}",
        payload,
    )
    assert status == 201, f"Event creation failed ({status}): {body}"
    event = dict(body["event"])
    tracker.track_event(str(event["showAndSellId"]))
    return event


def _slot_by_label(event: dict[str, Any], label: str) -> dict[str, Any]:
    return next(dict(s) for s in event["slots"] if s["label"] == label)


def _assert_valid_ics(ics_bytes: bytes, *, expected_tz: str = "America/Denver") -> str:
    text = ics_bytes.decode("utf-8")
    assert "BEGIN:VCALENDAR" in text
    assert "END:VCALENDAR" in text
    assert "BEGIN:VEVENT" in text
    assert "END:VEVENT" in text
    assert f"TZID={expected_tz}" in text
    return text


def _ledger_items(uc_id: str) -> list[dict[str, Any]]:
    return list(
        ddb_table("unit_campaign_ledger").query(
            KeyConditionExpression=Key("pk").eq(uc_id),
            ConsistentRead=True,
        )["Items"]
    )


def _balance_snapshot(uc_id: str) -> dict[str, dict[str, Any]]:
    return {
        str(row["sk"]): {
            "kernelPhysicalQty": row.get("kernelPhysicalQty"),
            "soldInPossessionQty": row.get("soldInPossessionQty"),
            "councilOnOrderQty": row.get("councilOnOrderQty"),
            "version": row.get("version"),
        }
        for row in _ledger_items(uc_id)
        if str(row["sk"]).startswith("BAL#")
    }


def _credit_summary_by_campaign(uc_id: str, campaign_id: str) -> dict[str, Any] | None:
    resp = ddb_table("unit_campaign_ledger").get_item(
        Key={"pk": uc_id, "sk": f"CREDIT_SUMMARY#{campaign_id}"},
        ConsistentRead=True,
    )
    item = resp.get("Item")
    return dict(item) if item else None


def _list_we_owe(page: Page, uc_id: str) -> list[dict[str, Any]]:
    status, body = browser_api_fetch(page, "GET", f"/api/v1/show-and-sells/unit-campaigns/{seg(uc_id)}/we-owe")
    assert status == 200, f"We Owe list failed ({status}): {body}"
    return list(body["obligations"])


def _seed_stock(inv: InventoryPage, unit_id: str, uc_id: str, receipts: dict[str, int]) -> None:
    inv.goto_inventory(unit_id, uc_id)
    for product_id, qty in receipts.items():
        inv.record_receipt(product_id, qty)


@pytest.mark.smoke
def test_ss_sm_05_allocations_sequential_warning_time_worked_and_auto_reduction(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        caramel_id = products["Caramel"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Arvada-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"SM05 {run}")

        names = [f"Avery-{run}", f"Blake-{run}", f"Charlie-{run}", f"Devon-{run}"]
        avery_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, names[0])
        blake_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, names[1])
        charlie_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, names[2])
        devon_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, names[3])

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {caramel_id: 4})
        assert inv.kernel_physical_qty(caramel_id) == 4

        morning_start, morning_end = _denver_at(-1, 9), _denver_at(-1, 12)
        afternoon_start, afternoon_end = _denver_at(-1, 14), _denver_at(-1, 17)
        overlap_start, overlap_end = _denver_at(-1, 10), _denver_at(-1, 11)

        ss = ShowSellPage(contributor_page)
        ss.goto_show_sells(unit_id, uc_id)
        morning_id = tracker.track_event(
            ss.create_event(
                location_name=f"Morning Booth {run}",
                start_local=_fmt_local(morning_start),
                end_local=_fmt_local(morning_end),
                split_method="TIME_WORKED",
            )
        )
        expect(ss.event_card(morning_id)).to_contain_text("0 slots")
        afternoon_id = tracker.track_event(
            ss.create_event(
                location_name=f"Afternoon Booth {run}",
                start_local=_fmt_local(afternoon_start),
                end_local=_fmt_local(afternoon_end),
                split_method="TIME_WORKED",
            )
        )
        overlap_id = tracker.track_event(
            ss.create_event(
                location_name=f"Overlap Booth {run}",
                start_local=_fmt_local(overlap_start),
                end_local=_fmt_local(overlap_end),
            )
        )

        # Target remaining 3 on Morning -> allocated 3, remaining 3 (physical stays 4, assigned open 3).
        ss.open_event_by_id(morning_id)
        ss.set_allocations({caramel_id: 3})
        inv.goto_inventory(unit_id, uc_id)
        assert inv.get_position_metrics(caramel_id)["kernel_physical"] == 4
        assert inv.get_position_metrics(caramel_id)["assigned_open"] == 3

        # Non-overlapping Afternoon target remaining 3 -> sequential total 6 > available 4, overage by 2.
        ss.goto_event(unit_id, uc_id, afternoon_id, tab="allocations")
        ss.set_allocations({caramel_id: 3})
        warn = ss.allocation_warning("SEQUENTIAL_OVER_ASSIGNMENT")
        expect(warn).to_be_visible(timeout=10_000)
        expect(warn).to_contain_text("assigned 6")
        expect(warn).to_contain_text("available 4")
        expect(warn).to_contain_text("by 2")

        # Overlapping Overlap window target remaining 3 -> concurrent peak 6 > sellable 4 -> 409 CONFLICT.
        ss.goto_event(unit_id, uc_id, overlap_id, tab="allocations")
        ss.set_allocations({caramel_id: 3}, expect_status=409)
        expect(ss.allocation_error()).to_be_visible(timeout=10_000)

        # Morning Cash sale: 2 Caramel ($60.00).
        ss.goto_event(unit_id, uc_id, morning_id, tab="sales")
        ss.record_sale(items={caramel_id: (2, 0)}, payment_method="Cash")
        inv.goto_inventory(unit_id, uc_id)
        assert inv.kernel_physical_qty(caramel_id) == 2

        morning_detail = _get_event_detail(contributor_page, morning_id)
        morning_alloc = next(a for a in morning_detail["allocations"] if a["productId"] == caramel_id)
        assert int(morning_alloc["remainingQty"]) == 1
        afternoon_detail = _get_event_detail(contributor_page, afternoon_id)
        afternoon_alloc = next(a for a in afternoon_detail["allocations"] if a["productId"] == caramel_id)
        assert int(afternoon_alloc["remainingQty"]) == 3

        # Slot creation via time-only dialog, then admin signups + Work Confirmation batch save.
        ss.goto_event(unit_id, uc_id, morning_id, tab="slots")
        morning_slot_id = ss.add_slot("09:00", "12:00", capacity=4)
        for pid in (avery_pid, blake_pid, charlie_pid, devon_pid):
            ss.admin_add_scout(morning_slot_id, pid)
        ss.open_work_tab()
        ss.confirm_batch_work_minutes(
            {
                (avery_pid, morning_slot_id): 180,
                (blake_pid, morning_slot_id): 60,
                (charlie_pid, morning_slot_id): 60,
                (devon_pid, morning_slot_id): 60,
            },
            expected_total=360,
        )

        # TIME_WORKED preview: $60.00 -> Avery $30.00, others $10.00 each.
        ss.open_finalization_tab()
        assert ss.scout_final_share_text(avery_pid) == "$30.00"
        assert ss.scout_final_share_text(blake_pid) == "$10.00"
        assert ss.scout_final_share_text(charlie_pid) == "$10.00"
        assert ss.scout_final_share_text(devon_pid) == "$10.00"
        expect(ss.summary_tiles()).to_have_count(5)

        # Finalize Morning (expected return 1, actual return 1 -> variance 0; cash=$60.00).
        ss.set_returns({caramel_id: 1})
        ss.set_cash_reconciliation(actual_cash="60.00")
        fin_resp = ss.finalize_event()
        fin_data = fin_resp.json()
        assert any(w.get("code") == "AUTOMATIC_ALLOCATION_REDUCTION" for w in fin_data.get("warnings", []))
        expect(ss.fin_history_row(1)).to_contain_text("Approved")
        expect(ss.approved_snapshot_card()).to_be_visible(timeout=15_000)

        inv.goto_inventory(unit_id, uc_id)
        metrics = inv.get_position_metrics(caramel_id)
        assert metrics["kernel_physical"] == 2
        assert metrics["assigned_open"] == 2
        assert metrics["unassigned"] == 0
        assert metrics["overage"] == 0

        # Auto-reduction decrements remainingQty (3 -> 2) while preserving allocatedQty.
        afternoon_after = _get_event_detail(contributor_page, afternoon_id)
        aft_alloc_after = next(a for a in afternoon_after["allocations"] if a["productId"] == caramel_id)
        assert int(aft_alloc_after["allocatedQty"]) == 3
        assert int(aft_alloc_after["remainingQty"]) == 2

        # Phase 9 time-only single-slot dialog renders type="time" inputs on event date.
        ss.goto_event(unit_id, uc_id, afternoon_id, tab="slots")
        ss.add_slot("14:00", "15:30", capacity=4)
        ss.add_slot("15:30", "17:00", capacity=2)
        expect(ss.slot_cards()).to_have_count(2)
        slot_form = ss.slot_dialog_form()
        ss.slot_cards().first.get_by_role("button", name="Edit Slot", exact=True).click()
        expect(ss.slot_dialog()).to_be_visible(timeout=10_000)
        start_input = slot_form.locator('input[name="startTime"]')
        end_input = slot_form.locator('input[name="endTime"]')
        expect(start_input).to_have_attribute("type", "time")
        expect(end_input).to_have_attribute("type", "time")
        assert start_input.input_value() == "14:00"
        assert end_input.input_value() == "15:30"
        expect(slot_form.locator('input[name="label"]')).to_have_count(0)
        slot_form.get_by_role("button", name="Cancel", exact=True).click()
        expect(ss.slot_dialog()).to_be_hidden(timeout=10_000)
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_ss_sm_06_slots_capacity_adjacent_ics_and_work_confirmation(
    contributor_page: Page,
    smoke_page: Page,
    owner_page: Page,
    readonly_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Littleton-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"SM06 {run}")

        avery_name = f"Avery-{run}"
        blake_name = f"Blake-{run}"
        charlie_name = f"Charlie-{run}"
        avery_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, avery_name)
        blake_pid, _ = _join_scout(contributor_page, owner_page, tracker, unit_id, uc_id, join_code, blake_name)
        charlie_pid, _ = _join_scout(contributor_page, owner_page, tracker, unit_id, uc_id, join_code, charlie_name)
        emery_pid = _create_profile(smoke_page, tracker, f"Emery-{run}")
        riley_pid = _create_profile(readonly_page, tracker, f"Riley-{run}")

        # Future event tomorrow 09:00-12:30 (America/Denver), deterministic single-day window.
        future_start = _denver_at(1, 9, 0)
        future_end = _denver_at(1, 12, 30)
        future_event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Community Park {run}",
            start_utc=future_start,
            end_utc=future_end,
            product_ids=[butter_id],
            slots=[
                {
                    "label": "First Sales",
                    "startAt": _fmt_iso(future_start),
                    "endAt": _fmt_iso(future_start + timedelta(minutes=90)),
                    "capacity": 1,
                },
                {
                    "label": "Midday",
                    "startAt": _fmt_iso(future_start + timedelta(minutes=90)),
                    "endAt": _fmt_iso(future_end),
                    "capacity": 1,
                },
                {
                    "label": "Full Booth",
                    "startAt": _fmt_iso(future_start),
                    "endAt": _fmt_iso(future_start + timedelta(minutes=180)),
                    "capacity": 1,
                },
            ],
        )
        future_id = str(future_event["showAndSellId"])
        first_sales_id = str(_slot_by_label(future_event, "First Sales")["slotId"])
        midday_id = str(_slot_by_label(future_event, "Midday")["slotId"])
        full_booth_id = str(_slot_by_label(future_event, "Full Booth")["slotId"])

        # Avery uses /show-sells hub -> /show-sells/:id drill-in, 1-Scout quick signup, and .ics download.
        avery_ss = ShowSellPage(smoke_page)
        avery_ss.goto_hub()
        expect(avery_ss.hub_event_card(future_id)).to_be_visible(timeout=15_000)
        expect(avery_ss.hub_event_availability(future_id)).to_have_text("3 slots open", timeout=10_000)
        card_text = avery_ss.hub_event_card(future_id).inner_text()
        for forbidden in (blake_name, charlie_name, "Finalization", "Manual Cash", "We Owe", "Audit"):
            assert forbidden not in card_text

        avery_ss.open_hub_event(future_id)
        assert_clean_url(smoke_page, "SS-SM-06 hub drill-in")
        avery_ss.hub_quick_signup(first_sales_id, expect_name=avery_name)
        expect(avery_ss.hub_scout_row(first_sales_id, avery_pid)).to_contain_text(avery_name, timeout=10_000)
        ics_name, ics_bytes = avery_ss.download_ics_from_hub_slot(first_sales_id, avery_pid)
        assert ics_name == f"show-and-sell-community-park-{run}-{_date_local(future_start)}.ics"
        ics_text = _assert_valid_ics(ics_bytes, expected_tz="America/Denver").replace("\r\n ", "")
        assert "First Sales" in ics_text and "METHOD:PUBLISH" in ics_text

        # Blake blocked on full First Sales slot (hub slot row shows Full with no signup controls; API returns 409).
        blake_ss = ShowSellPage(owner_page)
        blake_ss.goto_hub_detail(future_id)
        expect(blake_ss.hub_slot_card(first_sales_id)).to_contain_text("Full")
        expect(blake_ss.hub_signup_form(first_sales_id)).to_have_count(0)
        expect(blake_ss.hub_signup_btn(first_sales_id)).to_have_count(0)
        blake_status, _ = browser_api_fetch(
            owner_page,
            "POST",
            f"/api/v1/show-and-sells/{seg(future_id)}/slots/{seg(first_sales_id)}/signups",
            {"profileId": blake_pid},
        )
        assert blake_status == 409

        # Avery joins adjacent Midday slot (10:30-12:30) from /show-sells/:id.
        avery_ss.goto_hub_detail(future_id)
        avery_ss.hub_quick_signup(midday_id, expect_name=avery_name)
        expect(avery_ss.hub_scout_row(midday_id, avery_pid)).to_be_visible(timeout=10_000)

        # Avery blocked on overlapping Full Booth slot (09:00-12:00).
        overlap_status, overlap_body = browser_api_fetch(
            smoke_page,
            "POST",
            f"/api/v1/show-and-sells/{seg(future_id)}/slots/{seg(full_booth_id)}/signups",
            {"profileId": avery_pid},
        )
        assert overlap_status == 409, overlap_body

        # Charlie takes Full Booth.
        charlie_status, charlie_body = browser_api_fetch(
            owner_page,
            "POST",
            f"/api/v1/show-and-sells/{seg(future_id)}/slots/{seg(full_booth_id)}/signups",
            {"profileId": charlie_pid},
        )
        assert charlie_status == 201, charlie_body

        # All 3 future slots now full: Avery's hub card shows Full and 2-shift chip;
        # Charlie belongs to owner_page (blake_ss), so verify Charlie's 1-shift chip there.
        avery_ss.goto_hub()
        expect(avery_ss.hub_event_availability(future_id)).to_have_text("Full", timeout=10_000)
        expect(avery_ss.hub_event_card(future_id)).to_contain_text(f"{avery_name} · 2 shifts", timeout=10_000)
        expect(avery_ss.hub_event_card(future_id)).not_to_contain_text(charlie_name)
        assert_clean_url(smoke_page, "SS-SM-06 /show-sells card")

        blake_ss.goto_hub()
        expect(blake_ss.hub_event_availability(future_id)).to_have_text("Full", timeout=10_000)
        expect(blake_ss.hub_event_card(future_id)).to_contain_text(f"{charlie_name} · 1 shift", timeout=10_000)
        assert_clean_url(owner_page, "SS-SM-06 /show-sells owner card")

        # Unjoined Emery and non-member Riley denied.
        emery_status, _ = browser_api_fetch(
            smoke_page,
            "POST",
            f"/api/v1/show-and-sells/{seg(future_id)}/slots/{seg(midday_id)}/signups",
            {"profileId": emery_pid},
        )
        assert emery_status in (403, 404, 409)
        riley_status, _ = browser_api_fetch(
            readonly_page,
            "POST",
            f"/api/v1/show-and-sells/{seg(future_id)}/slots/{seg(midday_id)}/signups",
            {"profileId": riley_pid},
        )
        assert riley_status in (403, 404)

        # Work minutes require ACTIVE/ENDED/REOPENED: verify SCHEDULED rejects work edit with 409,
        # then confirm Avery's 75m + 115m = 190m via the batch Work Confirmation tab on a past ENDED window.
        sched_work_status, _ = browser_api_fetch(
            contributor_page,
            "PUT",
            f"/api/v1/show-and-sells/{seg(future_id)}/slots/{seg(first_sales_id)}/signups/{seg(avery_pid)}/work",
            {"actualMinutes": 75},
        )
        assert sched_work_status == 409

        past_start = _denver_at(-1, 9, 0)
        past_end = _denver_at(-1, 13, 0)
        past_event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Past Work Booth {run}",
            start_utc=past_start,
            end_utc=past_end,
            product_ids=[butter_id],
            slots=[
                {
                    "label": "First Sales",
                    "startAt": _fmt_iso(past_start),
                    "endAt": _fmt_iso(past_start + timedelta(minutes=90)),
                    "capacity": 1,
                },
                {
                    "label": "Midday",
                    "startAt": _fmt_iso(past_start + timedelta(minutes=90)),
                    "endAt": _fmt_iso(past_end),
                    "capacity": 1,
                },
            ],
        )
        past_id = str(past_event["showAndSellId"])
        past_first_slot = str(_slot_by_label(past_event, "First Sales")["slotId"])
        past_mid_slot = str(_slot_by_label(past_event, "Midday")["slotId"])

        admin_ss = ShowSellPage(contributor_page)
        admin_ss.goto_event(unit_id, uc_id, past_id, tab="slots")
        admin_ss.admin_add_scout(past_first_slot, avery_pid)
        admin_ss.admin_add_scout(past_mid_slot, avery_pid)
        admin_ss.open_work_tab()
        admin_ss.confirm_batch_work_minutes(
            {(avery_pid, past_first_slot): 75, (avery_pid, past_mid_slot): 115},
            expected_total=190,
        )

        detail = _get_event_detail(contributor_page, past_id)
        avery_minutes = sum(
            int(s["actualMinutes"])
            for s in detail["signups"]
            if s["profileId"] == avery_pid and s["status"] == "ACTIVE"
        )
        assert avery_minutes == 190
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_ss_sm_07_we_owe_offline_print_sheets_cash_discrepancy_and_fulfillment(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        choc_id = products["Chocolate"]
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Longmont-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"SM07 {run}")

        avery_name = f"Avery-{run}"
        blake_name = f"Blake-{run}"
        avery_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, avery_name)
        blake_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, blake_name)

        # Upload a real QR fixture so <kw-print-sheets> embeds an offline data:image/png URL.
        units_ui = UnitsPage(contributor_page)
        units_ui.goto_unit(unit_id)
        units_ui.add_payment_method(f"Venmo {run}")
        units_ui.upload_payment_method_qr(f"Venmo {run}", _QR_FIXTURE_PATH)

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {choc_id: 3, butter_id: 1})

        ev_start, ev_end = _denver_at(-1, 9), _denver_at(-1, 12)
        event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"We Owe Booth {run}",
            start_utc=ev_start,
            end_utc=ev_end,
            product_ids=[choc_id, butter_id],
            slots=[
                {
                    "label": "Main Shift",
                    "startAt": _fmt_iso(ev_start),
                    "endAt": _fmt_iso(ev_end),
                    "capacity": 2,
                }
            ],
            split_method="EQUAL",
            we_owe_enabled=False,
        )
        event_id = str(event["showAndSellId"])
        slot_id = str(event["slots"][0]["slotId"])

        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, event_id, tab="allocations")
        ss.set_allocations({choc_id: 2, butter_id: 1})

        # With weOweEnabled=false, We Owe inputs are hidden and 3 Choc immediate sale is rejected client & server side.
        ss.open_sales_tab()
        expect(ss.we_owe_qty_inputs()).to_have_count(0)
        ss.set_sale_quantities({choc_id: (3, 0)})
        ss.sales_desk().get_by_role("button", name="Record Sale", exact=True).click()
        expect(ss.sales_desk_error()).to_contain_text("exceeds remaining allocation (2)", timeout=10_000)
        expect(ss.sale_rows()).to_have_count(0)
        api_sale_status, _ = browser_api_fetch(
            contributor_page,
            "POST",
            f"/api/v1/show-and-sells/{seg(event_id)}/sales",
            {
                "expectedVersion": int(_get_event_detail(contributor_page, event_id)["event"]["version"]),
                "paymentMethod": "Cash",
                "items": [{"productId": choc_id, "immediateQty": 3, "weOweQty": 0}],
            },
        )
        assert api_sale_status == 409

        # Enable weOweEnabled via PATCH and verify offline print sheets modal on 0-sale event.
        _patch_event_api(contributor_page, event_id, {"weOweEnabled": True})
        ss.goto_event(unit_id, uc_id, event_id, tab="sales")
        expect(ss.we_owe_qty_inputs()).to_have_count(3)
        ss.open_print_sheets_modal()
        ss.assert_offline_print_qr_images(min_count=1)
        sales_panel = ss.print_sheets().locator("#kw-print-panel-sales")
        expect(sales_panel).to_contain_text("Chocolate")
        expect(sales_panel).to_contain_text("$25.00")
        expect(sales_panel).to_contain_text("Butter")
        expect(sales_panel).to_contain_text("$20.00")
        expect(sales_panel.locator("[data-print-sales-total]")).to_have_text("Total: $0.00")
        ss.switch_print_tab("payment")
        pay_panel = ss.print_sheets().locator("#kw-print-panel-payment")
        expect(pay_panel).to_contain_text(f"Venmo {run}")
        expect(pay_panel.locator("[data-print-timestamp]")).to_contain_text("Generated ")
        ss.close_print_sheets_modal()

        # Sale 1: 1 Choc immediate ($25.00, Cash).
        ss.record_sale(items={choc_id: (1, 0)}, payment_method="Cash")
        # Sale 2: Quinn (name only), 1 immediate + 2 We Owe Choc ($75.00, Other).
        ss.record_sale(
            items={choc_id: (1, 2)},
            payment_method="Other",
            other_details="Check pending",
            buyer_name="Quinn",
        )
        # Sale 3: Sam, 1 Butter ($20.00, Other: "$10 cash + $10 Venmo").
        ss.record_sale(
            items={butter_id: (1, 0)},
            payment_method="Other",
            other_details="$10 cash + $10 Venmo",
            buyer_name="Sam",
        )

        inv.goto_inventory(unit_id, uc_id)
        assert inv.kernel_physical_qty(choc_id) == 1
        assert inv.kernel_physical_qty(butter_id) == 0

        # Reserve 1 Choc on We Owe tab.
        obligations = _list_we_owe(contributor_page, uc_id)
        assert len(obligations) == 1
        we_owe_id = tracker.track_we_owe(str(obligations[0]["weOweId"]))
        ss.goto_we_owe(unit_id, uc_id)
        ss.reserve_we_owe(we_owe_id, 1)
        expect(ss.we_owe_row(we_owe_id).locator("td").nth(6)).to_have_text("1")
        metrics = ss.we_owe_metrics(we_owe_id)
        assert metrics == {"original": 2, "remaining": 2, "reserved": 1, "total_value": "$50.00"}
        assert int(_list_we_owe(contributor_page, uc_id)[0]["uncoveredQty"]) == 1

        inv.goto_inventory(unit_id, uc_id)
        choc_metrics = inv.get_position_metrics(choc_id)
        assert choc_metrics["kernel_physical"] == 1
        assert choc_metrics["sold_in_possession"] == 1
        assert choc_metrics["sellable"] == 0

        # Confirm work minutes for Avery & Blake (60m each) -> EQUAL pool $120.00 -> $60.00 each.
        ss.goto_event(unit_id, uc_id, event_id, tab="slots")
        ss.admin_add_scout(slot_id, avery_pid)
        ss.admin_add_scout(slot_id, blake_pid)
        ss.open_work_tab()
        ss.confirm_batch_work_minutes({(avery_pid, slot_id): 60, (blake_pid, slot_id): 60}, expected_total=120)

        ss.open_finalization_tab()
        assert ss.scout_final_share_text(avery_pid) == "$60.00"
        assert ss.scout_final_share_text(blake_pid) == "$60.00"

        # Cash reconciliation: calc=$25.00, manualAdj=+$10.00, adjExpected=$35.00, actual=$34.00, disc=-$1.00.
        ss.set_returns({choc_id: 0, butter_id: 0})
        ss.set_cash_reconciliation(
            manual_adjustment="10.00",
            adjustment_reason="Starter cash counted",
            actual_cash="34.00",
            discrepancy_reason="Short by one dollar coin",
        )
        assert ss.adjusted_expected_cash_text() == "$35.00"
        assert ss.cash_discrepancy_text() == "-$1.00"
        ss.finalize_event()
        expect(ss.fin_history_row(1)).to_contain_text("Approved")
        expect(ss.fin_history_row(1)).to_contain_text("$60.00")

        # Phase 9 We Owe fulfillment sources: RESERVED_KERNEL and COUNCIL_DIRECT.
        ss.goto_we_owe(unit_id, uc_id)
        ss.fulfill_we_owe(we_owe_id, source="RESERVED_KERNEL", quantity=1)
        expect(ss.we_owe_row(we_owe_id).locator("td").nth(5)).to_have_text("1")
        inv.goto_inventory(unit_id, uc_id)
        choc_after_kernel = inv.get_position_metrics(choc_id)
        assert choc_after_kernel["kernel_physical"] == 0
        assert choc_after_kernel["sold_in_possession"] == 0

        ss.goto_we_owe(unit_id, uc_id)
        ss.fulfill_we_owe(we_owe_id, source="COUNCIL_DIRECT", quantity=1)
        expect(ss.we_owe_status_chip(we_owe_id)).to_have_text("Closed · Fulfilled")
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_ss_sm_08_whole_event_pool_payment_snapshot_and_rounding_block(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        caramel_id = products["Caramel"]
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Thornton-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"SM08 {run}")

        names = [f"Avery-{run}", f"Blake-{run}", f"Charlie-{run}", f"Devon-{run}"]
        profile_ids = [
            _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, n)[0] for n in names
        ]

        # Part A: custom payment method snapshot survives rename.
        orig_pm_name = f"Venmo {run}"
        renamed_pm_name = f"Venmo (Unit) {run}"
        pm_status, pm_body = browser_api_fetch(
            contributor_page,
            "POST",
            f"/api/v1/units/{seg(unit_id)}/payment-methods",
            {"displayName": orig_pm_name},
        )
        assert pm_status == 201, pm_body
        pm_id = str(pm_body["paymentMethodId"])
        pm_version = int(pm_body["version"])

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {caramel_id: 10, butter_id: 10})

        start_a, end_a = _denver_at(-1, 9), _denver_at(-1, 13)
        event_a = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Pool Snapshot Booth {run}",
            start_utc=start_a,
            end_utc=end_a,
            product_ids=[caramel_id, butter_id],
            slots=[
                {
                    "label": "Morning",
                    "startAt": _fmt_iso(start_a),
                    "endAt": _fmt_iso(start_a + timedelta(hours=2)),
                    "capacity": 2,
                },
                {
                    "label": "Afternoon",
                    "startAt": _fmt_iso(start_a + timedelta(hours=2)),
                    "endAt": _fmt_iso(end_a),
                    "capacity": 2,
                },
            ],
            split_method="EQUAL",
        )
        event_a_id = str(event_a["showAndSellId"])
        morning_slot_a = str(_slot_by_label(event_a, "Morning")["slotId"])
        afternoon_slot_a = str(_slot_by_label(event_a, "Afternoon")["slotId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, event_a_id, tab="allocations")
        ss.set_allocations({caramel_id: 10, butter_id: 5})

        ss.open_sales_tab()
        ss.record_sale(items={caramel_id: (10, 0)}, payment_method="Cash")
        aft_sale_resp = ss.record_sale(items={butter_id: (5, 0)}, payment_method=orig_pm_name)
        aft_sale_id = str(aft_sale_resp.json()["sale"]["saleId"])

        # Rename unit payment method -> historical sale preserves original displayName.
        ren_status, ren_body = browser_api_fetch(
            contributor_page,
            "PATCH",
            f"/api/v1/units/{seg(unit_id)}/payment-methods/{seg(pm_id)}",
            {"displayName": renamed_pm_name, "expectedVersion": pm_version},
        )
        assert ren_status == 200, ren_body

        ss.goto_event(unit_id, uc_id, event_a_id, tab="sales")
        expect(ss.sale_row(aft_sale_id)).to_contain_text(orig_pm_name)
        expect(ss.sale_row(aft_sale_id)).not_to_contain_text(renamed_pm_name)

        ss.open_slots_tab()
        ss.admin_add_scout(morning_slot_a, profile_ids[0])
        ss.admin_add_scout(morning_slot_a, profile_ids[1])
        ss.admin_add_scout(afternoon_slot_a, profile_ids[2])
        ss.admin_add_scout(afternoon_slot_a, profile_ids[3])
        ss.open_work_tab()
        ss.confirm_batch_work_minutes(
            {
                (profile_ids[0], morning_slot_a): 60,
                (profile_ids[1], morning_slot_a): 60,
                (profile_ids[2], afternoon_slot_a): 60,
                (profile_ids[3], afternoon_slot_a): 60,
            },
            expected_total=240,
        )

        ss.open_finalization_tab()
        for pid in profile_ids:
            assert ss.scout_final_share_text(pid) == "$100.00"
        # Pool divides evenly into cents -> Rounding Cents column is hidden.
        expect(ss.finalization_form().locator("th").filter(has_text="Rounding Cents")).to_be_hidden()
        ss.set_returns({caramel_id: 0, butter_id: 0})
        ss.set_cash_reconciliation(actual_cash="300.00")
        ss.finalize_event()
        expect(ss.fin_history_row(1)).to_contain_text("Approved")

        # Part B: $100 EQUAL across 3 Scouts -> $33.33 each + 1 cent unassigned blocks finalize.
        start_b, end_b = _denver_at(-1, 14), _denver_at(-1, 17)
        event_b = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Rounding Booth {run}",
            start_utc=start_b,
            end_utc=end_b,
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Rounding Shift",
                    "startAt": _fmt_iso(start_b),
                    "endAt": _fmt_iso(end_b),
                    "capacity": 3,
                }
            ],
            split_method="EQUAL",
        )
        event_b_id = str(event_b["showAndSellId"])
        rounding_slot = str(event_b["slots"][0]["slotId"])
        ss.goto_event(unit_id, uc_id, event_b_id, tab="allocations")
        ss.set_allocations({butter_id: 5})
        ss.open_sales_tab()
        ss.record_sale(items={butter_id: (5, 0)}, payment_method="Cash")

        ss.open_slots_tab()
        for idx in range(3):
            ss.admin_add_scout(rounding_slot, profile_ids[idx])
        ss.open_work_tab()
        ss.confirm_batch_work_minutes(
            {(profile_ids[idx], rounding_slot): 60 for idx in range(3)},
            expected_total=180,
        )

        ss.open_finalization_tab()
        assert "1" in ss.unassigned_cents_text()
        expect(ss.finalize_button()).to_be_disabled()
        expect(ss.finalization_form().locator("th").filter(has_text="Rounding Cents")).to_be_visible()
        ss.set_rounding_cents({profile_ids[1]: 1})
        expect(ss.finalize_button()).to_be_enabled()
        assert ss.scout_final_share_text(profile_ids[0]) == "$33.33"
        assert ss.scout_final_share_text(profile_ids[1]) == "$33.34"
        assert ss.scout_final_share_text(profile_ids[2]) == "$33.33"
        ss.set_returns({butter_id: 0})
        ss.set_cash_reconciliation(actual_cash="100.00")
        ss.finalize_event()
        expect(ss.fin_history_row(1)).to_contain_text("$33.34")
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_ss_sm_09_reopen_02_deferred_stock_and_superseded_history(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Westminster-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"SM09 {run}")

        names = [f"Avery-{run}", f"Blake-{run}", f"Charlie-{run}"]
        joined = [_join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, n) for n in names]
        (avery_pid, avery_cid), (blake_pid, blake_cid), (charlie_pid, _) = joined

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {butter_id: 5})

        start_at, end_at = _denver_at(-1, 9), _denver_at(-1, 12)
        event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Reopen Booth {run}",
            start_utc=start_at,
            end_utc=end_at,
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Reopen Shift",
                    "startAt": _fmt_iso(start_at),
                    "endAt": _fmt_iso(end_at),
                    "capacity": 3,
                }
            ],
            split_method="EQUAL",
        )
        event_id = str(event["showAndSellId"])
        shift_slot = str(event["slots"][0]["slotId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, event_id, tab="allocations")
        ss.set_allocations({butter_id: 5})
        ss.open_sales_tab()
        ss.record_sale(items={butter_id: (5, 0)}, payment_method="Cash")

        ss.open_slots_tab()
        for pid, _cid in joined:
            ss.admin_add_scout(shift_slot, pid)
        ss.open_work_tab()
        ss.confirm_batch_work_minutes({(pid, shift_slot): 60 for pid, _ in joined}, expected_total=180)

        ss.open_finalization_tab()
        ss.set_returns({butter_id: 0})
        ss.set_cash_reconciliation(actual_cash="100.00")
        ss.set_rounding_cents({blake_pid: 1})
        ss.finalize_event()
        expect(ss.fin_history_row(1)).to_contain_text("Approved")
        expect(ss.approved_snapshot_card()).to_contain_text("Approved Snapshot")
        assert _credit_summary_by_campaign(uc_id, blake_cid)["approvedAmountCents"] == 3334  # type: ignore[index]

        bal_before_reopen = _balance_snapshot(uc_id)
        ss.reopen_event("Correct rounding cent recipient")
        expect(ss.fin_history_row(1)).to_contain_text("SUSPENDED")
        assert _balance_snapshot(uc_id) == bal_before_reopen
        blake_summary = _credit_summary_by_campaign(uc_id, blake_cid)
        assert blake_summary is None or int(blake_summary.get("approvedAmountCents", 0)) == 0

        # Reassign 1 cent from Blake to Avery and re-finalize.
        ss.set_rounding_cents({avery_pid: 1, blake_pid: 0, charlie_pid: 0})
        ss.set_returns({butter_id: 0})
        ss.set_cash_reconciliation(actual_cash="100.00")
        ss.finalize_event()
        expect(ss.fin_history_row(2)).to_contain_text("Approved")
        expect(ss.fin_history_row(2)).to_contain_text(f"{names[0]}: $33.34")
        expect(ss.fin_history_row(1)).to_contain_text("Superseded")
        expect(ss.fin_history_row(1)).to_contain_text(f"{names[1]}: $33.34")
        assert _credit_summary_by_campaign(uc_id, avery_cid)["approvedAmountCents"] == 3334  # type: ignore[index]
        assert _credit_summary_by_campaign(uc_id, blake_cid)["approvedAmountCents"] == 3333  # type: ignore[index]
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_ss_sm_11_cancel_future_event_no_reschedule_and_dirty_campaign_deactivation(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Centennial-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"SM11 {run}")
        avery_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, f"Avery-{run}")

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {butter_id: 3})

        # Future event: allocate 1 Butter + Avery signup, then cancel before startAt with optional reason.
        future_start, future_end = _denver_at(1, 9), _denver_at(1, 12)
        future_event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Rainout Booth {run}",
            start_utc=future_start,
            end_utc=future_end,
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Morning Shift",
                    "startAt": _fmt_iso(future_start),
                    "endAt": _fmt_iso(future_end),
                    "capacity": 2,
                }
            ],
            we_owe_enabled=True,
        )
        future_id = str(future_event["showAndSellId"])
        future_slot_id = str(future_event["slots"][0]["slotId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, future_id, tab="allocations")
        ss.set_allocations({butter_id: 1})
        ss.open_slots_tab()
        ss.admin_add_scout(future_slot_id, avery_pid)

        # Phase 9 reschedule is unlocked via Edit dialog / paired PATCH; unpaired startAt-only PATCH still fails 400.
        expect(ss.page.get_by_test_id("ss-edit-event-btn")).to_be_visible()
        expect(ss.event_tab_panel().get_by_role("button", name="Reschedule")).to_have_count(0)
        patch_status, _ = browser_api_fetch(
            contributor_page,
            "PATCH",
            f"/api/v1/show-and-sells/{seg(future_id)}",
            {
                "expectedVersion": _get_event_detail(contributor_page, future_id)["event"]["version"],
                "startAt": _fmt_iso(_denver_at(2, 9)),
            },
        )
        assert patch_status == 400

        ss.cancel_event("Weather cancellation", from_event_settings=True)
        expect(ss.event_status_chip()).to_have_text("Cancelled")
        cancelled_detail = _get_event_detail(contributor_page, future_id)
        assert all(s["status"] == "CANCELLED" for s in cancelled_detail["signups"])
        assert all(a["remainingQty"] == 0 for a in cancelled_detail["allocations"])

        ss.goto_show_sells(unit_id, uc_id)
        expect(ss.event_card(future_id)).to_contain_text("Reason: Weather cancellation")
        expect(ss.event_card(future_id).locator("button[data-open-ss-cancel-dialog]")).to_have_count(0)

        # Replacement event via Phase 9 UI create copies nothing (0 slots, 0 products, 0 allocations).
        repl_start, repl_end = _denver_at(2, 9), _denver_at(2, 12)
        replacement_id = tracker.track_event(
            ss.create_event(
                location_name=f"Replacement Booth {run}",
                start_local=_fmt_local(repl_start),
                end_local=_fmt_local(repl_end),
            )
        )
        repl_detail = _get_event_detail(contributor_page, replacement_id)
        assert repl_detail["allocations"] == []
        assert repl_detail["signups"] == []
        assert repl_detail["event"]["slots"] == []
        assert repl_detail["event"]["weOweEnabled"] is False
        expect(ss.event_card(replacement_id)).to_contain_text("0 slots")

        # Phase 9 unlocked cancel works even after startAt (ACTIVE effective window, SCHEDULED stored status).
        day_start, day_end = _denver_full_day_bounds()
        started_event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Started Booth {run}",
            start_utc=day_start,
            end_utc=day_end,
            product_ids=[butter_id],
            slots=[],
        )
        started_id = str(started_event["showAndSellId"])
        ss.goto_event(unit_id, uc_id, started_id, tab="slots")
        expect(ss.page.get_by_test_id("ss-cancel-event-btn")).to_be_visible()
        ss.cancel_event("Started window cancel allowed", from_event_settings=True)
        expect(ss.event_status_chip()).to_have_text("Cancelled")

        # Dirty Campaign deactivation preserves all balances; -1 gift adjustment sets kernel=1 with zero financial effects.
        dirty_uc_id, dirty_join_code = _create_unit_campaign(
            contributor_page, tracker, unit_id, catalog_id, f"Dirty Campaign {run}"
        )
        dirty_scout_pid, _ = _join_scout(
            contributor_page, smoke_page, tracker, unit_id, dirty_uc_id, dirty_join_code, f"Jordan-{run}"
        )
        inv.goto_inventory(unit_id, dirty_uc_id)
        inv.record_receipt(butter_id, 3)
        inv.issue_custody(butter_id, dirty_scout_pid, 1)
        inv.adjust_council_on_order(butter_id, 2)

        dirty_ev = _create_event_api(
            contributor_page,
            tracker,
            dirty_uc_id,
            location_name=f"Dirty We Owe {run}",
            start_utc=_denver_at(-1, 9),
            end_utc=_denver_at(-1, 12),
            product_ids=[butter_id],
            slots=[],
            we_owe_enabled=True,
        )
        dirty_ev_id = str(dirty_ev["showAndSellId"])
        ss.goto_event(unit_id, dirty_uc_id, dirty_ev_id, tab="allocations")
        ss.set_allocations({butter_id: 1})
        ss.open_sales_tab()
        ss.record_sale(
            items={butter_id: (0, 1)},
            payment_method="Cash",
            buyer_name="Dirty Buyer",
        )
        dirty_ow_list = _list_we_owe(contributor_page, dirty_uc_id)
        assert len(dirty_ow_list) == 1
        tracker.track_we_owe(str(dirty_ow_list[0]["weOweId"]))

        inv.goto_inventory(unit_id, dirty_uc_id)
        before_deactivate = inv.get_position_metrics(butter_id)
        assert before_deactivate["kernel_physical"] == 2
        assert before_deactivate["with_scout"] == 1
        assert before_deactivate["council_on_order"] == 2
        assert len(_list_we_owe(contributor_page, dirty_uc_id)) == 1

        units = UnitsPage(contributor_page)
        units.goto_unit(unit_id, tab="campaigns")
        dirty_card = units.unit_campaign_card(f"Dirty Campaign {run}", 2026).first
        expect(dirty_card).to_be_visible(timeout=15_000)
        dirty_card.get_by_role("button", name="Deactivate", exact=True).click()
        expect(dirty_card.get_by_text("Inactive", exact=True)).to_be_visible(timeout=15_000)
        units.wait_for_settled()

        inv.goto_stock(unit_id, dirty_uc_id)
        expect(contributor_page.locator("#kw-uc-shell-header")).to_contain_text("Inactive", timeout=15_000)
        after_deactivate = inv.get_position_metrics(butter_id)
        assert after_deactivate["kernel_physical"] == 2
        assert after_deactivate["with_scout"] == 1
        assert after_deactivate["council_on_order"] == 2
        assert len(_list_we_owe(contributor_page, dirty_uc_id)) == 1

        finals_before = sum(1 for r in _ledger_items(dirty_uc_id) if str(r["sk"]).startswith("FINAL#"))
        credits_before = sum(1 for r in _ledger_items(dirty_uc_id) if str(r["sk"]).startswith("CREDIT_SUMMARY#"))
        sales_before = sum(1 for r in _ledger_items(dirty_uc_id) if str(r["sk"]).startswith("SALE#"))
        inv.record_adjustment(butter_id, -1, "Gift to troop")
        assert inv.kernel_physical_qty(butter_id) == 1
        assert sum(1 for r in _ledger_items(dirty_uc_id) if str(r["sk"]).startswith("FINAL#")) == finals_before
        assert (
            sum(1 for r in _ledger_items(dirty_uc_id) if str(r["sk"]).startswith("CREDIT_SUMMARY#")) == credits_before
        )
        assert sum(1 for r in _ledger_items(dirty_uc_id) if str(r["sk"]).startswith("SALE#")) == sales_before
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase9_single_day_create_bulk_slots_reschedule_cancel_and_urls(
    contributor_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, _products = _create_catalog(contributor_page, tracker, run)
        unit_id = _create_denver_unit(contributor_page, tracker, f"Boulder-{run}")
        uc_id, _join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"P9 Create {run}")
        u_bare, uc_bare = unit_id.split("#")[-1], uc_id.split("#")[-1]

        ss = ShowSellPage(contributor_page)
        ss.goto_show_sells(unit_id, uc_id)
        trigger = ss.uc_tab_panel().get_by_test_id("open-ss-create-dialog")
        expect(trigger).to_have_attribute("data-open-ss-create-dialog", "kw-ss-create-dialog")
        expect(trigger).to_have_attribute("data-post-url", f"/api/ui/show-and-sells/unit-campaigns/{uc_bare}")
        expect(trigger).to_have_text("Create Show & Sell")

        # Create dialog contract: single-day date/time inputs, default unchecked We Owe, hidden idempotencyKey.
        assert_buttons_have_spacing(contributor_page, "Show & Sells tab header")
        create_form = ss.open_create_dialog()
        assert_dialog_padding_clean(contributor_page, ss.create_dialog(), "Create Show & Sell dialog")
        expect(create_form.locator('input[name="date"]')).to_have_attribute("type", "date")
        expect(create_form.locator('input[name="startTime"]')).to_have_attribute("type", "time")
        expect(create_form.locator('input[name="endTime"]')).to_have_attribute("type", "time")
        expect(create_form.locator('select[name="splitMethod"]')).to_be_visible()
        expect(create_form.locator('input[name="weOweEnabled"]')).not_to_be_checked()
        assert create_form.locator('input[name="idempotencyKey"]').input_value().strip() != ""
        expect(create_form.locator('input[name="productIds"]')).to_have_count(0)
        create_form.get_by_role("button", name="Cancel", exact=True).click()
        expect(ss.create_dialog()).to_be_hidden(timeout=10_000)

        start_dt, end_dt = _denver_at(1, 9), _denver_at(1, 12)
        event_id = ss.create_event(
            location_name=f"Create Dialog Booth {run}",
            start_local=_fmt_local(start_dt),
            end_local=_fmt_local(end_dt),
            split_method="EQUAL",
            we_owe_enabled=True,
        )
        tracker.track_event(event_id)
        ev_bare = event_id.split("#")[-1]
        card = ss.event_card(event_id)
        expect(card).to_contain_text("0 slots")
        expect(card.locator(".kw-status-chip")).to_have_text("Scheduled")
        expect(card).to_contain_text("We Owe Enabled")
        expect(ss.page.locator("#kw-uc-tab-we-owe")).to_be_visible(timeout=10_000)

        # Open Event navigates to clean /allocations default URL with 6 tabs and no legacy Print tab.
        ss.open_event_by_id(event_id)
        split_url = urllib.parse.urlsplit(contributor_page.url)
        assert split_url.path == f"/units/{u_bare}/campaigns/{uc_bare}/show-sells/{ev_bare}/allocations"
        assert split_url.query == ""
        tabs = contributor_page.locator('[role="tablist"][aria-label="Show & Sell tabs"] [role="tab"]')
        expect(tabs).to_have_count(6)
        assert tabs.all_inner_texts() == [
            "Allocations",
            "Slots & Signups",
            "Work Confirmation",
            "Sales Desk",
            "Finalization & Reopen",
            "Event Report",
        ]
        expect(contributor_page.locator("#kw-ss-tab-print")).to_have_count(0)
        expect(contributor_page.locator("#kw-ss-tab-allocations")).to_have_attribute("aria-selected", "true")

        # Event bare root without /allocations still defaults to allocations tab.
        ss.navigate(f"/units/{u_bare}/campaigns/{uc_bare}/show-sells/{ev_bare}")
        expect(ss.page.locator("#kw-ss-tab-allocations")).to_have_attribute("aria-selected", "true", timeout=15_000)
        expect(ss.page.locator("#kw-ss-alloc-heading")).to_be_visible(timeout=15_000)

        # Legacy /print URL canonicalizes to /sales and auto-opens the Printable Sheets modal.
        ss.navigate(f"/units/{u_bare}/campaigns/{uc_bare}/show-sells/{ev_bare}/print")
        expect(contributor_page).to_have_url(re.compile(r".*/sales$"), timeout=15_000)
        expect(ss.print_sheets_dialog()).to_be_visible(timeout=15_000)
        expect(ss.print_sheets()).to_be_visible(timeout=15_000)
        assert_dialog_padding_clean(contributor_page, ss.print_sheets_dialog(), "Printable Sheets dialog")
        expect(contributor_page.locator("#kw-ss-tab-sales")).to_have_attribute("aria-selected", "true")
        ss.close_print_sheets_modal()

        # Mismatched unitId and unitCampaignId render "Show & Sell Not Found".
        for wrong_unit, wrong_uc in ((uuid.uuid4().hex, uc_bare), (u_bare, uuid.uuid4().hex)):
            ss.navigate(f"/units/{wrong_unit}/campaigns/{wrong_uc}/show-sells/{ev_bare}/allocations")
            expect(contributor_page.locator(".kw-unit-not-found")).to_contain_text(
                "Show & Sell Not Found", timeout=15_000
            )
            expect(contributor_page.get_by_role("link", name="Back to Show & Sells", exact=True)).to_be_visible(
                timeout=10_000
            )

        # Atomic Bulk Slot Generator: SKIP vs SHORT_FINAL live preview and single version bump on create.
        ss.goto_event(unit_id, uc_id, event_id, tab="slots")
        expect(ss.slot_cards()).to_have_count(0)
        bulk_form = ss.open_generate_slots_dialog()
        assert_dialog_padding_clean(contributor_page, ss.generate_slots_dialog(), "Generate Slots dialog")
        presets = bulk_form.locator("#kw-bulk-duration option").evaluate_all("els => els.map(el => el.value)")
        assert presets == ["30", "60", "90", "120", "180", "custom"]
        ss.fill_bulk_slot_generator(
            start_time="09:00",
            end_time="10:50",
            duration_preset="30",
            capacity=2,
            remainder_mode="SKIP",
        )
        preview = bulk_form.get_by_test_id("ss-bulk-slot-preview")
        expect(preview.locator("li")).to_have_count(3, timeout=10_000)
        expect(preview).to_contain_text("3 new slot(s), 3 total")

        ss.fill_bulk_slot_generator(remainder_mode="SHORT_FINAL")
        expect(preview.locator("li")).to_have_count(4, timeout=10_000)
        expect(preview.locator("li").last).to_have_text("10:30 AM – 10:50 AM (cap 2)")
        expect(preview).to_contain_text("4 new slot(s), 4 total")

        ver_before = int(_get_event_detail(contributor_page, event_id)["event"]["version"])
        ss.generate_bulk_slots()
        expect(ss.slot_cards()).to_have_count(4, timeout=10_000)
        after_bulk_detail = _get_event_detail(contributor_page, event_id)
        assert int(after_bulk_detail["event"]["version"]) == ver_before + 1
        assert len(after_bulk_detail["event"]["slots"]) == 4
        expect(ss.slot_cards().first.locator("h3")).to_have_text("9:00 AM – 9:30 AM")

        # Identical existing windows are skipped in preview and disable submit.
        bulk_form_after = ss.open_generate_slots_dialog()
        ss.fill_bulk_slot_generator(
            start_time="09:00",
            end_time="10:50",
            duration_preset="30",
            capacity=2,
            remainder_mode="SHORT_FINAL",
        )
        preview_after = bulk_form_after.get_by_test_id("ss-bulk-slot-preview")
        expect(preview_after.locator("li")).to_have_count(0, timeout=10_000)
        expect(bulk_form_after.get_by_role("button", name="Generate Slots", exact=True)).to_be_disabled()
        bulk_form_after.get_by_role("button", name="Cancel", exact=True).click()
        expect(ss.generate_slots_dialog()).to_be_hidden(timeout=10_000)

        # Unlocked time-only single-slot add / edit / delete.
        added_slot_id = ss.add_slot("11:00", "11:45", capacity=3)
        expect(ss.slot_card(added_slot_id).locator("h3")).to_have_text("11:00 AM – 11:45 AM")
        expect(ss.slot_card(added_slot_id)).to_contain_text("0 / 3")
        ss.edit_slot(added_slot_id, end_time="11:30", capacity=5)
        expect(ss.slot_card(added_slot_id).locator("h3")).to_have_text("11:00 AM – 11:30 AM")
        expect(ss.slot_card(added_slot_id)).to_contain_text("0 / 5")
        ss.delete_slot(added_slot_id)
        expect(ss.slot_cards()).to_have_count(4)

        # Atomic cross-day reschedule via unit list card Edit dialog shifts slot dates by date_shift.
        ss.goto_show_sells(unit_id, uc_id)
        new_date = _date_local(_denver_at(2, 0))
        ss.edit_event(
            event_id=event_id,
            location_name=f"Rescheduled Booth {run}",
            date=new_date,
            start_time="08:30",
            end_time="11:30",
            split_method="TIME_WORKED",
        )
        ss.goto_show_sells(unit_id, uc_id)
        moved_card = ss.event_card(event_id)
        expect(moved_card.locator("h3")).to_have_text(f"Rescheduled Booth {run}")
        res_detail = _get_event_detail(contributor_page, event_id)
        assert str(res_detail["event"]["startAt"]) == _fmt_iso(_denver_at(2, 8, 30))
        assert str(res_detail["event"]["endAt"]) == _fmt_iso(_denver_at(2, 11, 30))
        assert len(res_detail["event"]["slots"]) == 4
        for slot in res_detail["event"]["slots"]:
            slot_start_utc = datetime.fromisoformat(str(slot["startAt"]).replace("Z", "+00:00"))
            assert slot_start_utc.astimezone(_DENVER).date().isoformat() == new_date

        # Edit dialog Cancel close button discards unsaved field edits.
        edit_form = ss.open_edit_event_dialog(event_id=event_id)
        assert_dialog_padding_clean(contributor_page, ss.edit_event_dialog(), "Edit Show & Sell dialog")
        edit_form.locator('input[name="locationName"]').fill("Should Not Persist")
        edit_form.get_by_role("button", name="Cancel", exact=True).click()
        expect(ss.edit_event_dialog()).to_be_hidden(timeout=10_000)
        expect(moved_card.locator("h3")).to_have_text(f"Rescheduled Booth {run}")

        # Cancel dialog Keep Event closes without cancelling; blank reason omits Reason paragraph on card.
        cancel_form = ss.open_cancel_event_dialog(event_id=event_id)
        assert_dialog_padding_clean(contributor_page, ss.cancel_event_dialog(), "Cancel Show & Sell dialog")
        expect(ss.cancel_event_dialog().locator("strong[data-ss-cancel-title]")).to_have_text(
            f"Rescheduled Booth {run}"
        )
        expect(cancel_form.locator('textarea[name="reason"]')).to_have_value("")
        cancel_form.get_by_role("button", name="Keep Event", exact=True).click()
        expect(ss.cancel_event_dialog()).to_be_hidden(timeout=10_000)
        expect(moved_card.locator(".kw-status-chip")).to_have_text("Scheduled")

        ss.cancel_event("", event_id=event_id)
        ss.goto_show_sells(unit_id, uc_id)
        cancelled_card = ss.event_card(event_id)
        expect(cancelled_card.locator(".kw-status-chip")).to_have_text("Cancelled")
        expect(cancelled_card).not_to_contain_text("Reason:")
        final_detail = _get_event_detail(contributor_page, event_id)
        assert str(final_detail["event"]["status"]) == "CANCELLED"
        assert not final_detail["event"].get("cancellationReason")
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase9_work_confirmation_and_persistent_alloc_warning(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        caramel_id = products["Caramel"]
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Golden-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"P9 Work {run}")

        avery_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, f"Avery-{run}")
        blake_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, f"Blake-{run}")

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {caramel_id: 6, butter_id: 10})

        # SCHEDULED work gate shows callout and disables batch inputs + submit.
        sched_event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Scheduled Work Gate {run}",
            start_utc=_denver_at(1, 9),
            end_utc=_denver_at(1, 12),
            product_ids=[caramel_id],
            slots=[
                {
                    "label": "Gate Shift",
                    "startAt": _fmt_iso(_denver_at(1, 9)),
                    "endAt": _fmt_iso(_denver_at(1, 10, 30)),
                    "capacity": 4,
                }
            ],
        )
        sched_id = str(sched_event["showAndSellId"])
        sched_slot_id = str(sched_event["slots"][0]["slotId"])

        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, sched_id, tab="slots")
        ss.admin_add_scout(sched_slot_id, avery_pid)
        ss.admin_add_scout(sched_slot_id, blake_pid)
        ss.open_work_tab()
        expect(ss.event_tab_panel()).to_contain_text("Work confirmation opens once the Show & Sell starts.")
        expect(ss.work_minutes_input(avery_pid, sched_slot_id)).to_be_disabled()
        expect(ss.work_form().get_by_role("button", name="Save Work Confirmation", exact=True)).to_be_disabled()

        # ENDED past event allows batch work confirmation with max cap and live total before save.
        past_event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Past Work Batch {run}",
            start_utc=_denver_at(-1, 9),
            end_utc=_denver_at(-1, 12),
            product_ids=[caramel_id],
            slots=[
                {
                    "label": "Batch Shift",
                    "startAt": _fmt_iso(_denver_at(-1, 9)),
                    "endAt": _fmt_iso(_denver_at(-1, 10, 30)),
                    "capacity": 4,
                }
            ],
        )
        past_id = str(past_event["showAndSellId"])
        past_slot_id = str(past_event["slots"][0]["slotId"])
        for pid in (avery_pid, blake_pid):
            status, body = browser_api_fetch(
                contributor_page,
                "POST",
                f"/api/v1/show-and-sells/{seg(past_id)}/slots/{seg(past_slot_id)}/signups",
                {"profileId": pid},
            )
            assert status == 201, body

        ss.goto_event(unit_id, uc_id, past_id, tab="work")
        expect(ss.work_form()).to_be_visible(timeout=15_000)
        avery_inp = ss.work_minutes_input(avery_pid, past_slot_id)
        blake_inp = ss.work_minutes_input(blake_pid, past_slot_id)
        expect(avery_inp).to_have_attribute("max", "90")
        expect(blake_inp).to_have_attribute("max", "90")
        expect(avery_inp).to_be_enabled()

        avery_inp.fill("45")
        blake_inp.fill("30")
        expect(ss.work_total_minutes()).to_have_text("Total Confirmed Minutes: 75")
        ss.confirm_batch_work_minutes(
            {(avery_pid, past_slot_id): 45, (blake_pid, past_slot_id): 30},
            expected_total=75,
        )
        expect(ss.work_total_minutes()).to_have_text("Total Confirmed Minutes: 75", timeout=15_000)

        saved_detail = _get_event_detail(contributor_page, past_id)
        by_pair = {
            (str(s["profileId"]), str(s["slotId"])): int(s["actualMinutes"])
            for s in saved_detail["signups"]
            if s["status"] == "ACTIVE"
        }
        assert by_pair[(avery_pid, past_slot_id)] == 45
        assert by_pair[(blake_pid, past_slot_id)] == 30

        ss.confirm_batch_work_minutes({(blake_pid, past_slot_id): 40}, expected_total=85)
        expect(ss.work_total_minutes()).to_have_text("Total Confirmed Minutes: 85", timeout=15_000)

        # Allocations: target remainingQty across full catalog + persistent SEQUENTIAL_OVER_ASSIGNMENT on reload.
        ss.open_allocations_tab()
        expect(ss.allocation_row(products["Butter"])).to_be_visible()
        ss.set_allocations({caramel_id: 5})
        expect(ss.page.get_by_test_id("alloc-warning-SEQUENTIAL_OVER_ASSIGNMENT")).to_have_count(0)

        # Drop kernel physical below this event's remainingQty -> assignmentOverageQty > 0 on GET renders.
        inv.goto_inventory(unit_id, uc_id)
        inv.record_adjustment(caramel_id, -4, "Physical count correction")
        ss.goto_event(unit_id, uc_id, past_id, tab="allocations")
        warn = ss.allocation_warning("SEQUENTIAL_OVER_ASSIGNMENT")
        expect(warn).to_be_visible(timeout=10_000)
        expect(warn).to_contain_text("assigned 5")
        expect(warn).to_contain_text("available 2")

        contributor_page.reload()
        expect(ss.allocations_form()).to_be_visible(timeout=15_000)
        expect(ss.allocation_warning("SEQUENTIAL_OVER_ASSIGNMENT")).to_be_visible(timeout=10_000)
        expect(ss.allocation_warning("SEQUENTIAL_OVER_ASSIGNMENT")).to_have_attribute("role", "alert")

        # Keyboard-accessible <details> Over-assignment help toggles open/closed with Enter key.
        details = ss.over_assignment_help()
        summary = details.locator("summary")
        expect(summary).to_have_text("Over-assignment help")
        help_body = details.locator("p")
        expect(help_body).to_be_hidden()
        summary.focus()
        contributor_page.keyboard.press("Enter")
        expect(help_body).to_be_visible(timeout=10_000)
        contributor_page.keyboard.press("Enter")
        expect(help_body).to_be_hidden(timeout=10_000)

        # Two non-overlapping events (Butter sellable = 10, Morning 6 + Afternoon 6): POST renders
        # 1 Butter warning (no duplicate) and GET reload preserves Assigned Open = 12, Overage = 2.
        morning_ev = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Morning Butter {run}",
            start_utc=_denver_at(2, 9),
            end_utc=_denver_at(2, 12),
            product_ids=[butter_id],
            slots=[],
        )
        afternoon_ev = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Afternoon Butter {run}",
            start_utc=_denver_at(3, 9),
            end_utc=_denver_at(3, 12),
            product_ids=[butter_id],
            slots=[],
        )
        ss.goto_event(unit_id, uc_id, str(morning_ev["showAndSellId"]), tab="allocations")
        ss.set_allocations({butter_id: 6})
        ss.goto_event(unit_id, uc_id, str(afternoon_ev["showAndSellId"]), tab="allocations")
        ss.set_allocations({butter_id: 6})
        butter_warnings = ss.page.get_by_test_id("alloc-warning-SEQUENTIAL_OVER_ASSIGNMENT").filter(has_text="Butter")
        expect(butter_warnings).to_have_count(1, timeout=10_000)
        expect(butter_warnings).to_contain_text("assigned 12")
        expect(butter_warnings).to_contain_text("available 10")
        expect(butter_warnings).to_have_attribute("role", "alert")
        expect(ss.allocation_row(butter_id).locator("td").nth(2)).to_have_text("12")
        expect(ss.allocation_row(butter_id).locator("td").nth(3)).to_have_text("2")

        contributor_page.reload()
        expect(ss.allocations_form()).to_be_visible(timeout=15_000)
        butter_warnings = ss.page.get_by_test_id("alloc-warning-SEQUENTIAL_OVER_ASSIGNMENT").filter(has_text="Butter")
        expect(butter_warnings).to_have_count(1, timeout=10_000)
        expect(butter_warnings).to_contain_text("assigned 12")
        expect(butter_warnings).to_contain_text("available 10")
        expect(ss.allocation_row(butter_id).locator("td").nth(2)).to_have_text("12")
        expect(ss.allocation_row(butter_id).locator("td").nth(3)).to_have_text("2")
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase9_sales_desk_caps_corrections_and_print_modal(
    contributor_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        caramel_id = products["Caramel"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Lakewood-{run}")
        uc_id, _join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"P9 POS {run}")

        units_ui = UnitsPage(contributor_page)
        units_ui.goto_unit(unit_id)
        units_ui.add_payment_method(f"Venmo {run}")
        units_ui.upload_payment_method_qr(f"Venmo {run}", _QR_FIXTURE_PATH)

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {caramel_id: 4})

        ev = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"POS Cap Booth {run}",
            start_utc=_denver_at(-1, 9),
            end_utc=_denver_at(-1, 12),
            product_ids=[caramel_id],
            slots=[],
            we_owe_enabled=True,
        )
        event_id = str(ev["showAndSellId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, event_id, tab="allocations")
        ss.set_allocations({caramel_id: 2})
        ss.open_sales_tab()

        # Immediate allocation cap enforced in UI even with weOweEnabled=True.
        expect(ss.we_owe_qty_inputs()).to_have_count(3)
        expect(ss.sales_desk().locator("[data-allocation-cap-hint]")).to_contain_text(
            "Immediate quantities cannot exceed remaining allocation"
        )
        ss.set_sale_quantities({caramel_id: (3, 0)})
        ss.sales_desk().get_by_role("button", name="Record Sale", exact=True).click()
        expect(ss.sales_desk_error()).to_contain_text("exceeds remaining allocation (2)", timeout=10_000)
        expect(ss.sale_rows()).to_have_count(0)

        # Walk-up buyer fallback on unnamed immediate sale.
        sale_a_resp = ss.record_sale(items={caramel_id: (1, 0)}, payment_method="Cash")
        sale_a_id = str(sale_a_resp.json()["sale"]["saleId"])
        expect(ss.sale_row(sale_a_id)).to_contain_text("Walk-up")

        # Sale edit requires non-blank Correction Reason and bumps to Rev 2 chip.
        sale_b_resp = ss.record_sale(items={caramel_id: (1, 0)}, payment_method="Cash", buyer_name="Original Buyer")
        sale_b_id = str(sale_b_resp.json()["sale"]["saleId"])
        ss.open_edit_sale(sale_b_id)
        corr_inp = ss.sales_desk().get_by_test_id("ss-sale-correction-reason")
        expect(corr_inp).to_be_visible()
        expect(corr_inp).to_have_value("")
        ss.sales_desk().get_by_role("button", name="Update Sale", exact=True).click()
        expect(ss.sales_desk_error()).to_contain_text("Enter a correction reason to update this sale.")
        expect(ss.sales_desk().locator("[data-edit-banner]")).to_be_visible()

        ss.edit_sale(
            sale_b_id,
            buyer_name="Edited Buyer",
            correction_reason="Corrected buyer name at booth",
        )
        expect(ss.sale_row(sale_b_id)).to_contain_text("Edited Buyer", timeout=15_000)
        expect(ss.sale_row(sale_b_id).locator(".kw-chip__label")).to_have_text("Rev 2")
        expect(ss.sale_row(sale_b_id)).to_contain_text("Active")

        # Void requires non-blank reason (default empty); blank submit shows error without voiding.
        void_box = ss.open_void_sale(sale_b_id)
        expect(void_box.locator("#kw-sd-void-reason")).to_have_value("")
        void_box.get_by_role("button", name="Confirm Void", exact=True).click()
        expect(ss.sales_desk_error()).to_contain_text("Enter a reason for voiding this sale.")
        expect(ss.sale_row(sale_b_id)).not_to_contain_text("Voided")

        ss.void_sale(sale_b_id, reason="Duplicate booth sale entry")
        expect(ss.sale_row(sale_b_id)).to_contain_text("Voided", timeout=15_000)

        # Single Printable Sheets button lives in the event shell header (no duplicate in Sales Desk).
        expect(ss.event_tab_panel().get_by_test_id("sales-open-print-sheets")).to_have_count(0)
        for _ in (0,):
            ss.open_print_sheets_modal()
            dialog = ss.print_sheets_dialog()
            expect(dialog).to_have_class(re.compile(r".*kw-dialog--wide.*"))
            expect(ss.print_sheets().locator("#kw-print-tab-sales")).to_have_text("Sales Sheet")
            expect(ss.print_sheets().locator("#kw-print-tab-payment")).to_have_text("Payment Help Sheet")
            ss.switch_print_tab("sales")
            sales_panel = ss.print_sheets().locator("#kw-print-panel-sales")
            expect(sales_panel).to_contain_text("Active Recorded Sales")
            expect(sales_panel).to_contain_text("Walk-up")
            expect(sales_panel).not_to_contain_text("Edited Buyer")
            expect(sales_panel.locator("[data-print-sales-total]")).to_have_text("Total: $30.00")

            ss.switch_print_tab("payment")
            expect(ss.print_sheets().locator("#kw-print-tab-payment")).to_have_attribute("aria-selected", "true")
            pay_panel = ss.print_sheets().locator("#kw-print-panel-payment")
            for method in ("Cash", "Check", "Other", f"Venmo {run}"):
                expect(pay_panel.locator(".kw-print-qr-card", has_text=method).first).to_be_visible()
            ss.assert_offline_print_qr_images(min_count=1)
            expect(ss.print_qr_images()).to_have_count(1)
            timestamp_text = pay_panel.locator("[data-print-timestamp]").inner_text().strip()
            assert timestamp_text.startswith("Generated ")
            assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", timestamp_text), timestamp_text
            ss.close_print_sheets_modal()
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase9_we_owe_filter_sources_and_fulfillment_history(
    contributor_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        choc_id = products["Chocolate"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Loveland-{run}")
        uc_id, _join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"P9 WeOwe {run}")

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {choc_id: 6})

        ev = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"We Owe Filter Booth {run}",
            start_utc=_denver_at(-1, 9),
            end_utc=_denver_at(-1, 12),
            product_ids=[choc_id],
            slots=[],
            we_owe_enabled=True,
        )
        event_id = str(ev["showAndSellId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, event_id, tab="allocations")
        ss.set_allocations({choc_id: 4})
        ss.open_sales_tab()
        ss.record_sale(
            items={choc_id: (1, 2)},
            payment_method="Cash",
            buyer_name=f"Buyer One {run}",
        )
        ss.record_sale(
            items={choc_id: (0, 1)},
            payment_method="Cash",
            buyer_name=f"Buyer Two {run}",
        )

        obligations = _list_we_owe(contributor_page, uc_id)
        assert len(obligations) == 2
        ow_by_buyer = {str(o["buyerName"]): str(o["weOweId"]) for o in obligations}
        wo1 = tracker.track_we_owe(ow_by_buyer[f"Buyer One {run}"])
        wo2 = tracker.track_we_owe(ow_by_buyer[f"Buyer Two {run}"])
        wid1_enc = urllib.parse.quote(wo1, safe="/")

        ss.goto_we_owe(unit_id, uc_id)
        headers = ss.uc_tab_panel().locator("table thead th").all_inner_texts()
        assert [h.strip() for h in headers] == [
            "Buyer",
            "Event",
            "Product",
            "Status",
            "Original",
            "Remaining",
            "Reserved",
            "Total Value",
            "Actions & History",
        ]
        expect(ss.we_owe_row(wo1)).to_contain_text(f"We Owe Filter Booth {run}")
        assert ss.we_owe_metrics(wo1)["total_value"] == "$50.00"

        # Status filter All / Open / Closed round-trips through GET we-owe.
        ss.filter_we_owe("CLOSED")
        expect(ss.page.locator('tr[data-testid^="we-owe-row-"]')).to_have_count(0)
        ss.filter_we_owe("OPEN")
        expect(ss.we_owe_row(wo1)).to_be_visible()
        expect(ss.we_owe_row(wo2)).to_be_visible()
        ss.filter_we_owe("ALL")
        expect(ss.we_owe_row(wo1)).to_be_visible()

        # Reserve and Release update Reserved column and preserve hidden filterStatus.
        ss.filter_we_owe("OPEN")
        ss.reserve_we_owe(wo1, 1)
        expect(ss.we_owe_row(wo1).locator("td").nth(6)).to_have_text("1")
        ss.release_we_owe(wo1, 1)
        expect(ss.we_owe_row(wo1).locator("td").nth(6)).to_have_text("0")
        ss.reserve_we_owe(wo1, 1)
        expect(ss.we_owe_row(wo1).locator("td").nth(6)).to_have_text("1")

        # RESERVED_KERNEL fulfill with note -> history entry, stays OPEN under OPEN filter.
        ss.fulfill_we_owe(wo1, source="RESERVED_KERNEL", quantity=1, note="Delivered from reserved stock")
        expect(ss.we_owe_row(wo1).locator("td").nth(5)).to_have_text("1")
        expect(ss.we_owe_history(wo1)).to_contain_text("Reserved Kernel")
        expect(ss.we_owe_history(wo1)).to_contain_text("Delivered from reserved stock")
        expect(ss.we_owe_filter_form().locator('select[name="status"]')).to_have_value("OPEN")

        # COUNCIL_DIRECT fulfill closes second obligation -> disappears under OPEN filter, appears under CLOSED.
        ss.fulfill_we_owe(wo2, source="COUNCIL_DIRECT", quantity=1, note="Council direct fulfillment")
        expect(ss.we_owe_row(wo2)).to_have_count(0, timeout=10_000)

        ss.filter_we_owe("CLOSED")
        expect(ss.we_owe_row(wo1)).to_have_count(0)
        expect(ss.we_owe_row(wo2)).to_be_visible()
        expect(ss.we_owe_status_chip(wo2)).to_have_text("Closed · Fulfilled")
        expect(ss.we_owe_history(wo2)).to_contain_text("Council Direct")
        expect(ss.we_owe_history(wo2)).to_contain_text("Council direct fulfillment")

        # Zero Cancel buttons anywhere on We Owe rows/forms.
        ss.filter_we_owe("ALL")
        expect(contributor_page.locator(f'[data-testid="we-owe-reserve-{wid1_enc}"]')).to_be_visible()
        expect(contributor_page.locator('form[data-testid^="we-owe-cancel-"]')).to_have_count(0)
        expect(ss.we_owe_row(wo1).get_by_role("button", name="Cancel", exact=True)).to_have_count(0)
        expect(ss.we_owe_row(wo2).get_by_role("button", name="Cancel", exact=True)).to_have_count(0)
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase9_finalization_gates_variance_snapshot_and_reopen_modal(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Castle Rock-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"P9 Fin {run}")
        avery_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, f"Avery-{run}")

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {butter_id: 5})

        tile_labels = [
            "Whole-Event Pool",
            "Split Method",
            "Confirmed Minutes",
            "Calculated Expected Cash",
            "Open We Owe",
        ]

        # SCHEDULED gate shows info callout + 5 summary tiles and blocks finalize with 409.
        sched_ev = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Scheduled Fin Gate {run}",
            start_utc=_denver_at(1, 9),
            end_utc=_denver_at(1, 12),
            product_ids=[butter_id],
            slots=[],
        )
        sched_id = str(sched_ev["showAndSellId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, sched_id, tab="finalization")
        expect(ss.finalization_form()).to_contain_text("Finalization opens once the Show & Sell ends.")
        expect(ss.summary_tiles()).to_have_count(5)
        for label in tile_labels:
            expect(ss.finalization_form().locator(f'[data-fin-tile="{label}"]')).to_be_visible()
        expect(ss.finalize_button()).to_have_count(0)
        fin_status, _ = browser_api_fetch(
            contributor_page,
            "POST",
            f"/api/v1/show-and-sells/{seg(sched_id)}/finalize",
            {"expectedVersion": int(sched_ev["version"]), "actualCashCents": 0},
        )
        assert fin_status == 409

        # ACTIVE gate (deterministic full-day Denver window) also shows the info callout.
        day_start, day_end = _denver_full_day_bounds()
        active_ev = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Active Fin Gate {run}",
            start_utc=day_start,
            end_utc=day_end,
            product_ids=[butter_id],
            slots=[],
        )
        active_id = str(active_ev["showAndSellId"])
        ss.goto_event(unit_id, uc_id, active_id, tab="finalization")
        expect(ss.finalization_form()).to_contain_text("Finalization opens once the Show & Sell ends.")
        expect(ss.summary_tiles()).to_have_count(5)

        # ENDED event: return variance reason required on variance != 0 and persisted in snapshot returnLines.
        ev_start, ev_end = _denver_at(-1, 9), _denver_at(-1, 12)
        ended_ev = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Variance Booth {run}",
            start_utc=ev_start,
            end_utc=ev_end,
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Variance Shift",
                    "startAt": _fmt_iso(ev_start),
                    "endAt": _fmt_iso(_denver_at(-1, 11)),
                    "capacity": 2,
                }
            ],
        )
        ended_id = str(ended_ev["showAndSellId"])
        ended_slot_id = str(ended_ev["slots"][0]["slotId"])

        ss.goto_event(unit_id, uc_id, ended_id, tab="allocations")
        ss.set_allocations({butter_id: 3})
        ss.open_sales_tab()
        ss.record_sale(items={butter_id: (1, 0)}, payment_method="Cash")

        status_su, body_su = browser_api_fetch(
            contributor_page,
            "POST",
            f"/api/v1/show-and-sells/{seg(ended_id)}/slots/{seg(ended_slot_id)}/signups",
            {"profileId": avery_pid},
        )
        assert status_su == 201, body_su

        ss.open_work_tab()
        ss.confirm_batch_work_minutes({(avery_pid, ended_slot_id): 60}, expected_total=60)
        ss.open_finalization_tab()
        expect(ss.summary_tiles()).to_have_count(5)
        for label in tile_labels:
            expect(ss.finalization_form().locator(f'[data-fin-tile="{label}"]')).to_be_visible()
        # Pool $20.00 to single scout -> unassignedCents == 0 -> Rounding Cents hidden.
        expect(ss.finalization_form().locator("th").filter(has_text="Rounding Cents")).to_be_hidden()

        # Expected return = 3 allocated - 1 sold = 2; actual return 1 -> variance -1.
        ss.set_returns({butter_id: 1})
        fin_form = ss.finalization_form()
        expect(fin_form.locator(f'[data-variance-for="{butter_id}"]')).to_have_text("-1")
        variance_inp = ss.variance_reason_input(butter_id)
        expect(variance_inp).to_be_visible()
        assert variance_inp.evaluate("el => el.required") is True

        ss.finalize_button().click()
        expect(ss.finalization_error()).to_contain_text("Enter a variance reason for Butter", timeout=10_000)

        ss.set_variance_reason(butter_id, "One box crushed at booth")
        ss.set_cash_reconciliation(actual_cash="20.00")
        ss.finalize_event()
        expect(ss.approved_snapshot_card()).to_be_visible(timeout=15_000)
        expect(ss.approved_snapshot_card()).to_contain_text("Approved Snapshot")
        expect(ss.approved_snapshot_card()).to_contain_text("One box crushed at booth")
        expect(ss.fin_history_row(1)).to_contain_text("Approved")

        snap_detail = _get_event_detail(contributor_page, ended_id)
        return_lines = snap_detail["finalizations"][0]["returnLines"]
        assert any(
            rl["productId"] == butter_id and rl.get("varianceReason") == "One box crushed at booth"
            for rl in return_lines
        )

        # Approved Snapshot card + #kw-reopen-dialog modal reopen.
        ss.open_reopen_dialog()
        assert_dialog_padding_clean(
            contributor_page, contributor_page.locator("#kw-reopen-dialog"), "Reopen Event dialog"
        )
        expect(contributor_page.locator("#kw-reopen-reason")).to_be_visible()
        ss.reopen_event("Review return variance record")
        expect(ss.fin_history_row(1)).to_contain_text("SUSPENDED")
        expect(ss.approved_snapshot_card()).to_have_count(0)
        expect(ss.finalize_button()).to_be_visible(timeout=15_000)

        ss.set_returns({butter_id: 1})
        ss.set_variance_reason(butter_id, "One box crushed at booth (confirmed)")
        ss.set_cash_reconciliation(actual_cash="20.00")
        ss.finalize_event()
        expect(ss.fin_history_row(2)).to_contain_text("Approved")
        expect(ss.fin_history_row(1)).to_contain_text("Superseded")
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase5_show_and_sell_wcag_aaa_accessibility(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Parker-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"AAA {run}")
        avery_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, f"Avery-{run}")

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {butter_id: 5})

        ev_start, ev_end = _denver_at(-1, 9), _denver_at(-1, 12)
        event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Accessibility Booth {run}",
            start_utc=ev_start,
            end_utc=ev_end,
            product_ids=[butter_id],
            slots=[
                {
                    "label": "AAA Shift",
                    "startAt": _fmt_iso(ev_start),
                    "endAt": _fmt_iso(ev_end),
                    "capacity": 2,
                }
            ],
            we_owe_enabled=True,
        )
        event_id = str(event["showAndSellId"])
        slot_id = str(event["slots"][0]["slotId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, event_id, tab="allocations")
        ss.set_allocations({butter_id: 2})
        ss.open_slots_tab()
        ss.admin_add_scout(slot_id, avery_pid)
        ss.open_work_tab()
        ss.confirm_batch_work_minutes({(avery_pid, slot_id): 60}, expected_total=60)
        ss.open_sales_tab()
        sale_resp = ss.record_sale(items={butter_id: (1, 1)}, payment_method="Cash", buyer_name="AAA Buyer")
        sale_id = str(sale_resp.json()["sale"]["saleId"])
        for ow in _list_we_owe(contributor_page, uc_id):
            tracker.track_we_owe(str(ow["weOweId"]))

        failures: dict[str, list[dict[str, Any]]] = {}

        def _audit(label: str, target_page: Page, selector: str | None = None) -> None:
            violations = run_axe_aaa(target_page, selector)
            if violations:
                failures[label] = violations

        ss.goto_show_sells(unit_id, uc_id)
        _audit("unit campaign: show & sells tab", contributor_page)

        ss.open_create_dialog()
        _audit("unit campaign: create dialog", contributor_page, "#kw-ss-create-dialog")
        ss.create_form().get_by_role("button", name="Cancel", exact=True).click()
        expect(ss.create_dialog()).to_be_hidden(timeout=10_000)

        ss.open_edit_event_dialog(event_id=event_id)
        _audit("unit campaign: edit dialog", contributor_page, "#kw-ss-edit-dialog")
        ss.edit_event_form().get_by_role("button", name="Cancel", exact=True).click()
        expect(ss.edit_event_dialog()).to_be_hidden(timeout=10_000)

        ss.open_cancel_event_dialog(event_id=event_id)
        _audit("unit campaign: cancel dialog", contributor_page, "#kw-ss-cancel-dialog")
        ss.cancel_form().get_by_role("button", name="Keep Event", exact=True).click()
        expect(ss.cancel_event_dialog()).to_be_hidden(timeout=10_000)

        ss.open_we_owe_tab()
        _audit("unit campaign: we owe tab", contributor_page)

        ss.goto_event(unit_id, uc_id, event_id, tab="slots")
        _audit("event shell: slots tab", contributor_page)

        ss.slot_dialog_form()
        ss.page.get_by_test_id("ss-add-slot-btn").click()
        expect(ss.slot_dialog()).to_be_visible(timeout=10_000)
        _audit("event shell: slot dialog", contributor_page, "#kw-ss-slot-dialog")
        ss.slot_dialog_form().get_by_role("button", name="Cancel", exact=True).click()
        expect(ss.slot_dialog()).to_be_hidden(timeout=10_000)

        ss.open_generate_slots_dialog()
        _audit("event shell: bulk generate slots dialog", contributor_page, "#kw-generate-slots-dialog")
        ss.generate_slots_form().get_by_role("button", name="Cancel", exact=True).click()
        expect(ss.generate_slots_dialog()).to_be_hidden(timeout=10_000)

        ss.open_allocations_tab()
        _audit("event shell: allocations tab", contributor_page)

        ss.open_work_tab()
        _audit("event shell: work confirmation tab", contributor_page)

        ss.open_sales_tab()
        _audit("event shell: sales tab", contributor_page)

        ss.open_edit_sale(sale_id)
        _audit("event shell: sales tab (edit banner + correction reason)", contributor_page)
        ss.edit_sale(sale_id, buyer_name="AAA Buyer Updated", correction_reason="AAA correction reason")
        expect(ss.sale_row(sale_id)).to_contain_text("AAA Buyer Updated", timeout=15_000)
        expect(ss.sale_row(sale_id).locator(".kw-chip__label")).to_have_text("Rev 2")

        void_box = ss.open_void_sale(sale_id)
        _audit("event shell: sales tab (void confirm)", contributor_page)
        void_box.locator("#kw-sd-void-reason").fill("Void via Enter key")
        with contributor_page.expect_response(
            lambda r: r.request.method == "POST" and "/void" in r.url and r.status != 401,
            timeout=15_000,
        ) as void_resp:
            void_box.locator("#kw-sd-void-reason").press("Enter")
        assert void_resp.value.status == 200, void_resp.value.text()
        expect(ss.sale_row(sale_id)).to_contain_text("Voided", timeout=15_000)
        ss.wait_for_settled()

        # Record a clean sale so we can finalize and audit the Approved Snapshot + reopen dialog.
        ss.record_sale(items={butter_id: (1, 0)}, payment_method="Cash", buyer_name="AAA Final Sale")

        ss.open_print_sheets_modal()
        ss.wait_for_print_qr_ready()
        _audit("event shell: print sheets modal (sales tab)", contributor_page, "#kw-print-sheets-dialog")
        ss.switch_print_tab("payment")
        _audit("event shell: print sheets modal (payment tab)", contributor_page, "#kw-print-sheets-dialog")
        ss.close_print_sheets_modal()

        ss.open_finalization_tab()
        _audit("event shell: finalization tab", contributor_page)

        ss.set_returns({butter_id: 1})
        ss.set_cash_reconciliation(actual_cash="20.00")
        ss.finalize_event()
        expect(ss.approved_snapshot_card()).to_be_visible(timeout=15_000)
        _audit("event shell: finalization tab (approved snapshot)", contributor_page)
        ss.open_reopen_dialog()
        _audit("event shell: reopen dialog", contributor_page, "#kw-reopen-dialog")
        contributor_page.locator("#kw-reopen-dialog button[data-close-reopen-dialog]").click()
        expect(contributor_page.locator("#kw-reopen-dialog")).to_be_hidden(timeout=10_000)

        scout_ss = ShowSellPage(smoke_page)
        scout_ss.goto_hub()
        assert_clean_url(smoke_page, "AAA /show-sells")
        _audit("parent /show-sells hub", smoke_page, "#kw-show-sells-hub")

        scout_ss.toggle_include_past(True)
        assert_clean_url(smoke_page, "AAA /show-sells/past")
        _audit("parent /show-sells/past hub", smoke_page, "#kw-show-sells-hub")

        scout_ss.goto_hub_detail(event_id)
        assert_clean_url(smoke_page, "AAA /show-sells/:id detail")
        _audit("parent /show-sells/:id drill-in", smoke_page, "#kw-hub-event-detail")

        assert not failures, f"WCAG 2.1 AAA axe violations detected: {json.dumps(failures, indent=2)}"
    finally:
        tracker.teardown()


@pytest.mark.smoke
def test_phase10_multi_kid_parent_hub_signups_switches_and_clean_urls(
    contributor_page: Page,
    smoke_page: Page,
    owner_page: Page,
    readonly_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Arvada-{run}")
        uc_name = f"Hub UC {run}"
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, uc_name)

        kid1_name = f"Avery {run}"
        kid2_name = f"Blake {run}"
        kid1_pid, kid1_cid = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, kid1_name)
        kid2_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, kid2_name)
        _create_profile(owner_page, tracker, f"Outsider {run}")

        past_start, past_end = _denver_at(-1, 9), _denver_at(-1, 11)
        past_ev = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Past Hub Booth {run}",
            start_utc=past_start,
            end_utc=past_end,
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Past Shift",
                    "startAt": _fmt_iso(past_start),
                    "endAt": _fmt_iso(past_end),
                    "capacity": 2,
                }
            ],
        )
        past_id = str(past_ev["showAndSellId"])

        location_name = f"Main Street & Co. {run}"
        future_start, future_end = _denver_at(1, 9), _denver_at(1, 12)
        future_ev = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=location_name,
            start_utc=future_start,
            end_utc=future_end,
            address="123 Main St, Arvada, CO",
            product_ids=[butter_id],
            slots=[
                {
                    "label": "First Half",
                    "startAt": _fmt_iso(future_start),
                    "endAt": _fmt_iso(future_start + timedelta(hours=1)),
                    "capacity": 2,
                },
                {
                    "label": "Second Half",
                    "startAt": _fmt_iso(future_start + timedelta(hours=1)),
                    "endAt": _fmt_iso(future_start + timedelta(hours=2)),
                    "capacity": 1,
                },
                {
                    "label": "Third Half",
                    "startAt": _fmt_iso(future_start + timedelta(hours=2)),
                    "endAt": _fmt_iso(future_end),
                    "capacity": 1,
                },
            ],
        )
        future_id = str(future_ev["showAndSellId"])
        first_slot = str(_slot_by_label(future_ev, "First Half")["slotId"])
        second_slot = str(_slot_by_label(future_ev, "Second Half")["slotId"])
        future_url = f"/show-sells/{future_id.split('#')[-1]}"

        # 1. Retired Show & Sell Opportunities button absent on Scout campaign orders page.
        smoke_ss = ShowSellPage(smoke_page)
        smoke_ss.navigate(f"/scouts/{kid1_pid.split('#')[-1]}/campaigns/{kid1_cid.split('#')[-1]}/orders")
        expect(smoke_page.locator("#kw-orders-page")).to_be_visible(timeout=15_000)
        expect(smoke_page.locator("#kw-campaign-shell")).to_be_visible(timeout=15_000)
        smoke_ss.wait_for_settled()
        assert smoke_page.get_by_test_id("show-sell-opportunities-link").count() == 0
        assert smoke_page.get_by_role("link", name="Show & Sell Opportunities", exact=True).count() == 0
        assert smoke_page.get_by_role("button", name="Show & Sell Opportunities", exact=True).count() == 0
        assert_clean_url(smoke_page, "Scout campaign orders page")

        # 2. Legacy /campaigns/:id/opportunities silently replaceState-redirects to /show-sells with clean URL.
        smoke_page.goto(
            f"{_base_url()}/campaigns/{kid1_cid.split('#')[-1]}/opportunities?mode=scout#shifts",
            wait_until="domcontentloaded",
        )
        smoke_page.wait_for_url(lambda u: urllib.parse.urlsplit(u).path == "/show-sells", timeout=15_000)
        expect(smoke_ss.hub_root()).to_be_visible(timeout=15_000)
        smoke_ss.wait_for_settled()
        assert_clean_url(smoke_page, "Legacy bare opportunities redirect")

        history_len_after_push = smoke_page.evaluate(
            """(legacyPath) => {
                window.history.pushState({ legacyProbe: true }, '', legacyPath);
                const len = window.history.length;
                window.dispatchEvent(new PopStateEvent('popstate'));
                return len;
            }""",
            f"/campaigns/CAMPAIGN%23{kid1_cid.split('#')[-1]}/opportunities?tab=all#frag",
        )
        smoke_page.wait_for_url(lambda u: urllib.parse.urlsplit(u).path == "/show-sells", timeout=15_000)
        expect(smoke_ss.hub_root()).to_be_visible(timeout=15_000)
        smoke_ss.wait_for_settled()
        assert_clean_url(smoke_page, "Legacy CAMPAIGN%23 opportunities redirect")
        assert smoke_page.evaluate("() => window.history.length") == history_len_after_push
        assert smoke_page.evaluate("() => Object.keys(window.history.state || {}).length") == 0

        # 3. Hub slot availability, include-past switch clean navigation, and card drill-in.
        smoke_ss.goto_hub()
        expect(smoke_ss.hub_event_availability(future_id)).to_have_text("3 slots open", timeout=10_000)
        expect(smoke_ss.hub_event_card(past_id)).to_have_count(0)
        expect(smoke_ss.hub_include_past_switch()).not_to_be_checked()
        assert_clean_url(smoke_page, "Default /show-sells hub")

        smoke_ss.toggle_include_past(True)
        expect(smoke_ss.hub_event_card(past_id)).to_be_visible(timeout=15_000)
        expect(smoke_ss.hub_event_card(future_id)).to_be_visible(timeout=15_000)
        assert_clean_url(smoke_page, "/show-sells/past after switch on")

        smoke_ss.toggle_include_past(False)
        expect(smoke_ss.hub_event_card(past_id)).to_have_count(0)
        assert_clean_url(smoke_page, "/show-sells after switch off")

        smoke_ss.open_hub_event(future_id)
        assert smoke_page.url.endswith(future_url) or urllib.parse.urlsplit(smoke_page.url).path == future_url
        assert_clean_url(smoke_page, "Hub card View Shifts drill-in")

        # 4. 2-Scout <select> form signup, 1-Scout quick button signup, and 2-shift / 1-shift chips.
        form_first = smoke_ss.hub_signup_form(first_slot)
        expect(form_first).to_be_visible(timeout=15_000)
        assert form_first.locator('select[name="profileId"] option').all_inner_texts() == [kid1_name, kid2_name]
        smoke_ss.hub_signup_from_form(first_slot, kid1_pid)
        expect(smoke_ss.hub_scout_row(first_slot, kid1_pid)).to_contain_text(kid1_name, timeout=10_000)

        smoke_ss.hub_quick_signup(first_slot, expect_name=kid2_name)
        expect(smoke_ss.hub_scout_row(first_slot, kid2_pid)).to_be_visible(timeout=10_000)
        expect(smoke_ss.hub_slot_card(first_slot).locator("h2")).to_contain_text("Full")
        expect(smoke_ss.hub_signup_form(first_slot)).to_have_count(0)
        expect(smoke_ss.hub_signup_btn(first_slot)).to_have_count(0)

        smoke_ss.hub_signup_from_form(second_slot, kid1_pid)
        expect(smoke_ss.hub_scout_row(second_slot, kid1_pid)).to_be_visible(timeout=10_000)

        smoke_ss.goto_hub()
        expect(smoke_ss.hub_event_card(future_id)).to_contain_text(f"{kid1_name} · 2 shifts", timeout=10_000)
        expect(smoke_ss.hub_event_card(future_id)).to_contain_text(f"{kid2_name} · 1 shift", timeout=10_000)
        expect(smoke_ss.hub_event_availability(future_id)).to_have_text("1 slot open", timeout=10_000)
        assert_clean_url(smoke_page, "Multi-kid chips hub")

        # Inline cancel removes the scout row in place and restores slot availability.
        smoke_ss.goto_hub_detail(future_id)
        smoke_ss.hub_cancel_signup(first_slot, kid2_pid)
        expect(smoke_ss.hub_scout_row(first_slot, kid2_pid)).to_have_count(0, timeout=10_000)
        expect(smoke_ss.hub_scout_row(first_slot, kid1_pid)).to_be_visible()
        expect(smoke_ss.hub_slot_card(first_slot).locator("h2")).to_contain_text("1 of 2 open")
        assert_clean_url(smoke_page, "Hub detail after inline cancel")

        # 5. ACTIVE effective event with future slot supports self-service signup and inline cancel.
        now_utc = datetime.now(UTC).replace(second=0, microsecond=0)
        active_ev = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Active Hub Booth {run}",
            start_utc=now_utc - timedelta(hours=1),
            end_utc=now_utc + timedelta(hours=6),
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Active Future Shift",
                    "startAt": _fmt_iso(now_utc + timedelta(hours=1)),
                    "endAt": _fmt_iso(now_utc + timedelta(hours=2)),
                    "capacity": 3,
                }
            ],
        )
        active_id = str(active_ev["showAndSellId"])
        active_slot = str(_slot_by_label(active_ev, "Active Future Shift")["slotId"])
        smoke_ss.goto_hub()
        expect(smoke_ss.hub_event_card(active_id).locator(".kw-status-chip")).to_have_text("Active", timeout=10_000)
        smoke_ss.goto_hub_detail(active_id)
        expect(smoke_ss.hub_signup_form(active_slot)).to_be_visible(timeout=15_000)
        smoke_ss.hub_signup_from_form(active_slot, kid2_pid)
        expect(smoke_ss.hub_scout_row(active_slot, kid2_pid)).to_be_visible(timeout=10_000)
        smoke_ss.hub_cancel_signup(active_slot, kid2_pid)
        expect(smoke_ss.hub_scout_row(active_slot, kid2_pid)).to_have_count(0, timeout=10_000)
        expect(smoke_ss.hub_signup_form(active_slot)).to_be_visible(timeout=10_000)
        assert_clean_url(smoke_page, "ACTIVE future-slot self-service hub detail")

        # 6. READ share on kid1 sees ICS download only (zero Cancel/Sign Up write controls) and 403 writes.
        readonly_email = os.environ["TEST_READONLY_EMAIL"]
        share_status, share_body = browser_api_fetch(
            smoke_page,
            "POST",
            f"/api/v1/profiles/{seg(kid1_pid)}/shares",
            {"targetAccountEmail": readonly_email, "permissions": ["READ"]},
        )
        assert share_status == 201, f"READ share creation failed ({share_status}): {share_body}"

        ro_ss = ShowSellPage(readonly_page)
        ro_ss.goto_hub()
        expect(ro_ss.hub_event_card(future_id)).to_be_visible(timeout=15_000)
        ro_ss.goto_hub_detail(future_id)
        ro_row = ro_ss.hub_scout_row(first_slot, kid1_pid)
        expect(ro_row).to_contain_text(kid1_name, timeout=10_000)
        expect(ro_row.locator("kw-ics-button button[data-ics-download]")).to_contain_text("Download .ics")
        assert ro_row.get_by_role("button", name="Cancel Shift", exact=True).count() == 0
        assert ro_ss.hub_detail_root().get_by_role("button", name="Cancel Shift", exact=True).count() == 0
        assert ro_ss.hub_detail_root().get_by_role("button", name=re.compile(r"^Sign Up")).count() == 0
        assert ro_ss.hub_detail_root().locator('form[data-testid^="hub-signup-form-"]').count() == 0
        assert ro_ss.hub_detail_root().locator('button[data-testid^="hub-signup-btn-"]').count() == 0

        ics_filename, ics_bytes = ro_ss.download_ics_from_hub_slot(first_slot, kid1_pid)
        expected_slug = _slugify_location(location_name)
        assert ics_filename == f"show-and-sell-{expected_slug}-{_date_local(future_start)}.ics"
        ics_text = _assert_valid_ics(ics_bytes, expected_tz="America/Denver")
        unfolded = ics_text.replace("\r\n ", "")
        assert "METHOD:PUBLISH" in unfolded
        desc_lines = [line for line in unfolded.splitlines() if line.startswith("DESCRIPTION:")]
        assert len(desc_lines) == 1, f"Expected one DESCRIPTION line in ICS: {unfolded}"
        desc = desc_lines[0]
        assert "Unit: " in desc and f"Campaign: {uc_name}" in desc and "Slot:" in desc, desc

        ro_write_status, _ = browser_api_fetch(
            readonly_page,
            "POST",
            f"/api/ui/show-and-sells/hub/{seg(future_id)}/slots/{seg(first_slot)}/signup",
            {"profileId": kid1_pid},
        )
        assert ro_write_status == 403, f"READ share signup must return 403, got {ro_write_status}"
        ro_cancel_status, _ = browser_api_fetch(
            readonly_page,
            "POST",
            f"/api/ui/show-and-sells/hub/{seg(future_id)}/slots/{seg(first_slot)}/cancel",
            {"profileId": kid1_pid},
        )
        assert ro_cancel_status == 403, f"READ share cancel must return 403, got {ro_cancel_status}"

        # 7. Unrelated outsider and unknown event get a uniform 404 'Show & Sell Not Found' with clean URL.
        out_ss = ShowSellPage(owner_page)
        out_ss.navigate(future_url)
        expect(owner_page.locator(".kw-unit-not-found")).to_contain_text("Show & Sell Not Found", timeout=15_000)
        expect(out_ss.hub_detail_root()).to_have_count(0)
        expect(owner_page.get_by_role("link", name="Back to Show & Sells", exact=True)).to_be_visible(timeout=10_000)
        assert_clean_url(owner_page, "Outsider hub 404 page")

        real_404_status, real_404_body = browser_api_fetch(
            owner_page, "GET", f"/api/ui/show-and-sells/hub/{seg(future_id)}"
        )
        missing_404_status, missing_404_body = browser_api_fetch(
            owner_page, "GET", f"/api/ui/show-and-sells/hub/{seg(f'EVENT#{uuid.uuid4()}')}"
        )
        assert real_404_status == missing_404_status == 404
        assert "Show &amp; Sell Not Found" in str(real_404_body) and "Show &amp; Sell Not Found" in str(
            missing_404_body
        )
    finally:
        tracker.teardown()
