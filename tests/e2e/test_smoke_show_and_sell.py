# cspell:ignore Arvada kw Littleton referrerpolicy
from __future__ import annotations

import json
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

_DENVER = ZoneInfo("America/Denver")
_CARAMEL_PRICE_CENTS = 3000
_BUTTER_PRICE_CENTS = 2000
_CHOCOLATE_PRICE_CENTS = 2500
_QR_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "payment_qr.png"


def _utc_base() -> datetime:
    return datetime.now(UTC).replace(second=0, microsecond=0)


def _fmt_local(dt_utc: datetime) -> str:
    return dt_utc.astimezone(_DENVER).strftime("%Y-%m-%dT%H:%M")


def _fmt_iso(dt_utc: datetime) -> str:
    return dt_utc.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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
        base = _utc_base()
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

        ss = ShowSellPage(contributor_page)
        ss.goto_show_sells(unit_id, uc_id)
        morning_start, morning_end = base - timedelta(hours=4), base - timedelta(hours=1)
        morning_id = tracker.track_event(
            ss.create_event(
                location_name=f"Morning Booth {run}",
                start_local=_fmt_local(morning_start),
                end_local=_fmt_local(morning_end),
                slot_label="Morning Shift",
                slot_start_local=_fmt_local(morning_start),
                slot_end_local=_fmt_local(morning_end),
                slot_capacity=4,
                split_method="TIME_WORKED",
                product_ids=[caramel_id],
            )
        )
        afternoon_start, afternoon_end = base + timedelta(hours=1), base + timedelta(hours=4)
        afternoon_mid = base + timedelta(hours=2, minutes=30)
        afternoon_id = tracker.track_event(
            ss.create_event(
                location_name=f"Afternoon Booth {run}",
                start_local=_fmt_local(afternoon_start),
                end_local=_fmt_local(afternoon_end),
                slot_label="Afternoon Shift",
                slot_start_local=_fmt_local(afternoon_start),
                slot_end_local=_fmt_local(afternoon_mid),
                slot_capacity=4,
                extra_slots=[
                    {
                        "label": "Afternoon Shift 2",
                        "startLocal": _fmt_local(afternoon_mid),
                        "endLocal": _fmt_local(afternoon_end),
                        "capacity": 2,
                    }
                ],
                split_method="TIME_WORKED",
                product_ids=[caramel_id],
            )
        )
        overlap_start, overlap_end = base - timedelta(hours=3), base - timedelta(hours=2)
        overlap_id = tracker.track_event(
            ss.create_event(
                location_name=f"Overlap Booth {run}",
                start_local=_fmt_local(overlap_start),
                end_local=_fmt_local(overlap_end),
                slot_label="Overlap Shift",
                slot_start_local=_fmt_local(overlap_start),
                slot_end_local=_fmt_local(overlap_end),
                slot_capacity=2,
                product_ids=[caramel_id],
            )
        )

        # Assign 3 Caramel to Morning -> physical=4, assigned=3.
        ss.open_event_by_id(morning_id)
        ss.open_allocations_tab()
        ss.set_allocations({caramel_id: 3})
        inv.goto_inventory(unit_id, uc_id)
        assert inv.get_position_metrics(caramel_id)["kernel_physical"] == 4
        assert inv.get_position_metrics(caramel_id)["assigned_open"] == 3

        # Assign 3 Caramel to Afternoon -> SEQUENTIAL_OVER_ASSIGNMENT (available=4, assigned=6, overage=2).
        ss.goto_event(unit_id, uc_id, afternoon_id, tab="allocations")
        ss.set_allocations({caramel_id: 3})
        warn = ss.allocation_warning("SEQUENTIAL_OVER_ASSIGNMENT")
        expect(warn).to_be_visible(timeout=10_000)
        expect(warn).to_contain_text("available 4")
        expect(warn).to_contain_text("assigned 6")
        expect(warn).to_contain_text("overage 2")

        # Assign 3 Caramel to Overlap -> 409 CONFLICT.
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
        assert morning_alloc["remainingQty"] == 1
        afternoon_detail = _get_event_detail(contributor_page, afternoon_id)
        afternoon_alloc = next(a for a in afternoon_detail["allocations"] if a["productId"] == caramel_id)
        assert afternoon_alloc["remainingQty"] == 3

        # Work confirmation: Avery 180m, Blake/Charlie/Devon 60m each (360m total).
        ss.goto_event(unit_id, uc_id, morning_id, tab="slots")
        for pid, name, mins in (
            (avery_pid, names[0], 180),
            (blake_pid, names[1], 60),
            (charlie_pid, names[2], 60),
            (devon_pid, names[3], 60),
        ):
            ss.admin_add_scout("Morning Shift", pid)
            ss.confirm_work_minutes("Morning Shift", name, mins)

        # TIME_WORKED preview: $60.00 -> Avery $30.00, others $10.00 each.
        ss.open_finalization_tab()
        assert ss.scout_final_share_text(avery_pid) == "$30.00"
        assert ss.scout_final_share_text(blake_pid) == "$10.00"
        assert ss.scout_final_share_text(charlie_pid) == "$10.00"
        assert ss.scout_final_share_text(devon_pid) == "$10.00"

        # Finalize Morning (return=1, cash=$60.00) -> Afternoon auto-reduces 3 -> 2.
        ss.set_returns({caramel_id: 1})
        ss.set_cash_reconciliation(actual_cash="60.00")
        fin_resp = ss.finalize_event()
        fin_data = fin_resp.json()
        assert any(w.get("code") == "AUTOMATIC_ALLOCATION_REDUCTION" for w in fin_data.get("warnings", []))
        expect(ss.fin_history_row(1)).to_contain_text("APPROVED")

        inv.goto_inventory(unit_id, uc_id)
        metrics = inv.get_position_metrics(caramel_id)
        assert metrics["kernel_physical"] == 2
        assert metrics["assigned_open"] == 2
        assert metrics["unassigned"] == 0
        assert metrics["overage"] == 0

        afternoon_after = _get_event_detail(contributor_page, afternoon_id)
        aft_alloc_after = next(a for a in afternoon_after["allocations"] if a["productId"] == caramel_id)
        assert int(aft_alloc_after["allocatedQty"]) == 2
        assert int(aft_alloc_after["remainingQty"]) == 2

        # Verify Edit Slots renders Unit-timezone datetime-local inputs (YYYY-MM-DDTHH:MM) for both slots.
        ss.goto_event(unit_id, uc_id, afternoon_id, tab="slots")
        edit_form = ss.slot_editor_form()
        expect(ss.slot_editor_rows(edit_form)).to_have_count(2, timeout=10_000)
        start_input = edit_form.locator('input[name="slotStartAt"]').first
        end_input = edit_form.locator('input[name="slotEndAt"]').first
        expect(start_input).to_have_attribute("type", "datetime-local")
        expect(end_input).to_have_attribute("type", "datetime-local")
        assert start_input.input_value() == _fmt_local(afternoon_start)
        assert end_input.input_value() == _fmt_local(afternoon_mid)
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
        avery_pid, avery_cid = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, avery_name)
        blake_pid, blake_cid = _join_scout(contributor_page, owner_page, tracker, unit_id, uc_id, join_code, blake_name)
        charlie_pid, _ = _join_scout(contributor_page, owner_page, tracker, unit_id, uc_id, join_code, charlie_name)
        emery_pid = _create_profile(smoke_page, tracker, f"Emery-{run}")
        riley_pid = _create_profile(readonly_page, tracker, f"Riley-{run}")

        # Future event 09:00-12:30 (America/Denver), no address.
        tomorrow_start = (
            (_utc_base() + timedelta(days=1)).astimezone(_DENVER).replace(hour=9, minute=0, second=0, microsecond=0)
        )
        future_start = tomorrow_start.astimezone(UTC)
        future_end = future_start + timedelta(minutes=210)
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

        # Avery views Scout Opportunities, joins First Sales, downloads valid .ics.
        avery_ss = ShowSellPage(smoke_page)
        avery_ss.goto_opportunities(avery_cid)
        expect(avery_ss.opp_event_card(future_id)).to_be_visible(timeout=15_000)
        opp_text = avery_ss.opportunities_root().inner_text()
        for forbidden in (blake_name, charlie_name, "Finalization", "Manual Cash", "We Owe", "Audit"):
            assert forbidden not in opp_text

        avery_ss.opp_join_slot(first_sales_id)
        ics_bytes = avery_ss.download_ics_from_opportunity_slot(first_sales_id)
        ics_text = _assert_valid_ics(ics_bytes, expected_tz="America/Denver")
        assert "First Sales" in ics_text

        # Blake blocked on full First Sales slot (UI shows Full; API returns 409).
        blake_ss = ShowSellPage(owner_page)
        blake_ss.goto_opportunities(blake_cid)
        expect(blake_ss.opp_slot_card(first_sales_id)).to_contain_text("Full")
        blake_status, _ = browser_api_fetch(
            owner_page,
            "POST",
            f"/api/v1/show-and-sells/{seg(future_id)}/slots/{seg(first_sales_id)}/signups",
            {"profileId": blake_pid},
        )
        assert blake_status == 409

        # Avery joins adjacent Midday slot (10:30-12:30).
        avery_ss.goto_opportunities(avery_cid)
        avery_ss.opp_join_slot(midday_id)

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
        # then confirm Avery's 75m + 115m = 190m on an already-started ACTIVE window.
        sched_work_status, _ = browser_api_fetch(
            contributor_page,
            "PUT",
            f"/api/v1/show-and-sells/{seg(future_id)}/slots/{seg(first_sales_id)}/signups/{seg(avery_pid)}/work",
            {"actualMinutes": 75},
        )
        assert sched_work_status == 409

        base = _utc_base()
        active_start = base - timedelta(hours=2)
        active_end = base + timedelta(minutes=90)
        active_event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Active Work Booth {run}",
            start_utc=active_start,
            end_utc=active_end,
            product_ids=[butter_id],
            slots=[
                {
                    "label": "First Sales",
                    "startAt": _fmt_iso(active_start),
                    "endAt": _fmt_iso(active_start + timedelta(minutes=90)),
                    "capacity": 1,
                },
                {
                    "label": "Midday",
                    "startAt": _fmt_iso(active_start + timedelta(minutes=90)),
                    "endAt": _fmt_iso(active_end),
                    "capacity": 1,
                },
            ],
        )
        active_id = str(active_event["showAndSellId"])
        admin_ss = ShowSellPage(contributor_page)
        admin_ss.goto_event(unit_id, uc_id, active_id, tab="slots")
        admin_ss.admin_add_scout("First Sales", avery_pid)
        admin_ss.admin_add_scout("Midday", avery_pid)
        admin_ss.confirm_work_minutes("First Sales", avery_name, 75)
        admin_ss.confirm_work_minutes("Midday", avery_name, 115)

        detail = _get_event_detail(contributor_page, active_id)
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
        base = _utc_base()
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

        event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"We Owe Booth {run}",
            start_utc=base - timedelta(hours=2),
            end_utc=base + timedelta(hours=2),
            product_ids=[choc_id, butter_id],
            slots=[
                {
                    "label": "Main Shift",
                    "startAt": _fmt_iso(base - timedelta(hours=2)),
                    "endAt": _fmt_iso(base + timedelta(hours=2)),
                    "capacity": 2,
                }
            ],
            split_method="EQUAL",
            we_owe_enabled=False,
        )
        event_id = str(event["showAndSellId"])

        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, event_id, tab="allocations")
        ss.set_allocations({choc_id: 2, butter_id: 1})

        # With weOweEnabled=false, We Owe inputs are hidden and 3 Choc sale is rejected.
        ss.open_sales_tab()
        expect(ss.we_owe_qty_inputs()).to_have_count(0)
        ss.record_sale(items={choc_id: (3, 0)}, payment_method="Cash", expect_status=409)
        expect(ss.sales_desk_error()).to_be_visible(timeout=10_000)

        # Enable weOweEnabled=true via settings form and verify offline print sheets on 0-sale event.
        ss.open_slots_tab()
        ss.update_settings(we_owe_enabled=True)
        ss.open_print_tab()
        ss.assert_offline_print_qr_images(min_count=1)
        expect(ss.print_sheets()).to_contain_text("Chocolate")
        expect(ss.print_sheets()).to_contain_text("$25.00")
        expect(ss.print_sheets()).to_contain_text("Butter")
        expect(ss.print_sheets()).to_contain_text("$20.00")

        # Sale 1: 1 Choc immediate ($25.00, Cash).
        ss.open_sales_tab()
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
        assert ss.we_owe_metrics(we_owe_id)["reserved"] == 1
        assert ss.we_owe_metrics(we_owe_id)["uncovered"] == 1

        inv.goto_inventory(unit_id, uc_id)
        choc_metrics = inv.get_position_metrics(choc_id)
        assert choc_metrics["kernel_physical"] == 1
        assert choc_metrics["sold_in_possession"] == 1
        assert choc_metrics["sellable"] == 0

        # Confirm work minutes for Avery & Blake (60m each) -> EQUAL pool $120.00 -> $60.00 each.
        ss.goto_event(unit_id, uc_id, event_id, tab="slots")
        ss.admin_add_scout("Main Shift", avery_pid)
        ss.admin_add_scout("Main Shift", blake_pid)
        ss.confirm_work_minutes("Main Shift", avery_name, 60)
        ss.confirm_work_minutes("Main Shift", blake_name, 60)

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
        expect(ss.fin_history_row(1)).to_contain_text("APPROVED")
        expect(ss.fin_history_row(1)).to_contain_text("$60.00")

        # We Owe fulfill select options are KERNEL_STOCK and EXTERNAL_COUNCIL (distinct from manual order source).
        ss.goto_we_owe(unit_id, uc_id)
        ss.fulfill_we_owe(we_owe_id, source="KERNEL_STOCK", quantity=1)
        assert ss.we_owe_metrics(we_owe_id)["remaining"] == 1
        inv.goto_inventory(unit_id, uc_id)
        choc_after_kernel = inv.get_position_metrics(choc_id)
        assert choc_after_kernel["kernel_physical"] == 0
        assert choc_after_kernel["sold_in_possession"] == 0

        ss.goto_we_owe(unit_id, uc_id)
        ss.fulfill_we_owe(we_owe_id, source="EXTERNAL_COUNCIL", quantity=1)
        expect(ss.we_owe_row(we_owe_id)).to_contain_text("CLOSED")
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
        base = _utc_base()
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

        event_a = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Pool Snapshot Booth {run}",
            start_utc=base - timedelta(hours=3),
            end_utc=base + timedelta(hours=1),
            product_ids=[caramel_id, butter_id],
            slots=[
                {
                    "label": "Morning",
                    "startAt": _fmt_iso(base - timedelta(hours=3)),
                    "endAt": _fmt_iso(base - timedelta(hours=1)),
                    "capacity": 2,
                },
                {
                    "label": "Afternoon",
                    "startAt": _fmt_iso(base - timedelta(hours=1)),
                    "endAt": _fmt_iso(base + timedelta(hours=1)),
                    "capacity": 2,
                },
            ],
            split_method="EQUAL",
        )
        event_a_id = str(event_a["showAndSellId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, event_a_id, tab="allocations")
        ss.set_allocations({caramel_id: 10, butter_id: 5})

        ss.open_sales_tab()
        # Morning: 10 Caramel Cash = $300.00.
        ss.record_sale(items={caramel_id: (10, 0)}, payment_method="Cash")
        # Afternoon: 5 Butter custom Venmo = $100.00.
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
        ss.admin_add_scout("Morning", profile_ids[0])
        ss.admin_add_scout("Morning", profile_ids[1])
        ss.admin_add_scout("Afternoon", profile_ids[2])
        ss.admin_add_scout("Afternoon", profile_ids[3])
        ss.confirm_work_minutes("Morning", names[0], 60)
        ss.confirm_work_minutes("Morning", names[1], 60)
        ss.confirm_work_minutes("Afternoon", names[2], 60)
        ss.confirm_work_minutes("Afternoon", names[3], 60)

        ss.open_finalization_tab()
        for pid in profile_ids:
            assert ss.scout_final_share_text(pid) == "$100.00"
        ss.set_returns({caramel_id: 0, butter_id: 0})
        ss.set_cash_reconciliation(actual_cash="300.00")
        ss.finalize_event()
        expect(ss.fin_history_row(1)).to_contain_text("APPROVED")

        # Part B: $100 EQUAL across 3 Scouts -> $33.33 each + 1 cent unassigned blocks finalize.
        event_b = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Rounding Booth {run}",
            start_utc=base - timedelta(hours=8),
            end_utc=base - timedelta(hours=4),
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Rounding Shift",
                    "startAt": _fmt_iso(base - timedelta(hours=8)),
                    "endAt": _fmt_iso(base - timedelta(hours=4)),
                    "capacity": 3,
                }
            ],
            split_method="EQUAL",
        )
        event_b_id = str(event_b["showAndSellId"])
        ss.goto_event(unit_id, uc_id, event_b_id, tab="allocations")
        ss.set_allocations({butter_id: 5})
        ss.open_sales_tab()
        ss.record_sale(items={butter_id: (5, 0)}, payment_method="Cash")

        ss.open_slots_tab()
        for idx in range(3):
            ss.admin_add_scout("Rounding Shift", profile_ids[idx])
            ss.confirm_work_minutes("Rounding Shift", names[idx], 60)

        ss.open_finalization_tab()
        assert "1" in ss.unassigned_cents_text()
        expect(ss.finalize_button()).to_be_disabled()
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
        base = _utc_base()
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Westminster-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"SM09 {run}")

        names = [f"Avery-{run}", f"Blake-{run}", f"Charlie-{run}"]
        joined = [_join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, n) for n in names]
        (avery_pid, avery_cid), (blake_pid, blake_cid), (charlie_pid, _) = joined

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {butter_id: 5})

        event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Reopen Booth {run}",
            start_utc=base - timedelta(hours=2),
            end_utc=base + timedelta(hours=2),
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Reopen Shift",
                    "startAt": _fmt_iso(base - timedelta(hours=2)),
                    "endAt": _fmt_iso(base + timedelta(hours=2)),
                    "capacity": 3,
                }
            ],
            split_method="EQUAL",
        )
        event_id = str(event["showAndSellId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, event_id, tab="allocations")
        ss.set_allocations({butter_id: 5})
        ss.open_sales_tab()
        ss.record_sale(items={butter_id: (5, 0)}, payment_method="Cash")

        ss.open_slots_tab()
        for (pid, _), name in zip(joined, names, strict=True):
            ss.admin_add_scout("Reopen Shift", pid)
            ss.confirm_work_minutes("Reopen Shift", name, 60)

        ss.open_finalization_tab()
        ss.set_returns({butter_id: 0})
        ss.set_cash_reconciliation(actual_cash="100.00")
        ss.set_rounding_cents({blake_pid: 1})
        ss.finalize_event()
        expect(ss.fin_history_row(1)).to_contain_text("APPROVED")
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
        expect(ss.fin_history_row(2)).to_contain_text("APPROVED")
        expect(ss.fin_history_row(2)).to_contain_text(f"{names[0]}: $33.34")
        expect(ss.fin_history_row(1)).to_contain_text("SUPERSEDED")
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
        base = _utc_base()
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Centennial-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"SM11 {run}")
        avery_pid, _ = _join_scout(contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, f"Avery-{run}")

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {butter_id: 3})

        # Future event: allocate 1 Butter + Avery signup, then cancel before startAt.
        future_event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Rainout Booth {run}",
            start_utc=base + timedelta(days=1),
            end_utc=base + timedelta(days=1, hours=3),
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Morning Shift",
                    "startAt": _fmt_iso(base + timedelta(days=1)),
                    "endAt": _fmt_iso(base + timedelta(days=1, hours=3)),
                    "capacity": 2,
                }
            ],
            we_owe_enabled=True,
        )
        future_id = str(future_event["showAndSellId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, future_id, tab="allocations")
        ss.set_allocations({butter_id: 1})
        ss.open_slots_tab()
        ss.admin_add_scout("Morning Shift", avery_pid)

        # Verify zero reschedule control exists in UI and API rejects startAt/endAt patch.
        expect(ss.event_tab_panel().get_by_role("button", name="Reschedule")).to_have_count(0)
        expect(ss.settings_form().locator('input[name="startAt"], input[name="endAt"]')).to_have_count(0)
        patch_status, _ = browser_api_fetch(
            contributor_page,
            "PATCH",
            f"/api/v1/show-and-sells/{seg(future_id)}",
            {
                "expectedVersion": _get_event_detail(contributor_page, future_id)["event"]["version"],
                "startAt": _fmt_iso(base + timedelta(days=2)),
            },
        )
        assert patch_status == 400

        ss.cancel_event("Weather cancellation")
        assert ss.event_status_text() == "CANCELLED"
        cancelled_detail = _get_event_detail(contributor_page, future_id)
        assert all(s["status"] == "CANCELLED" for s in cancelled_detail["signups"])
        assert all(a["remainingQty"] == 0 for a in cancelled_detail["allocations"])

        # Replacement event copies nothing.
        ss.goto_show_sells(unit_id, uc_id)
        replacement_id = tracker.track_event(
            ss.create_event(
                location_name=f"Replacement Booth {run}",
                start_local=_fmt_local(base + timedelta(days=2)),
                end_local=_fmt_local(base + timedelta(days=2, hours=3)),
                slot_label="New Shift",
                slot_start_local=_fmt_local(base + timedelta(days=2)),
                slot_end_local=_fmt_local(base + timedelta(days=2, hours=3)),
                slot_capacity=2,
                product_ids=[butter_id],
            )
        )
        repl_detail = _get_event_detail(contributor_page, replacement_id)
        assert repl_detail["allocations"] == []
        assert repl_detail["signups"] == []
        assert repl_detail["event"]["weOweEnabled"] is False

        # Cancel after startAt hidden in UI and rejected 409 via API.
        started_event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Started Booth {run}",
            start_utc=base - timedelta(hours=1),
            end_utc=base + timedelta(hours=2),
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Live Shift",
                    "startAt": _fmt_iso(base - timedelta(hours=1)),
                    "endAt": _fmt_iso(base + timedelta(hours=2)),
                    "capacity": 2,
                }
            ],
        )
        started_id = str(started_event["showAndSellId"])
        ss.goto_event(unit_id, uc_id, started_id, tab="slots")
        expect(ss.cancel_form()).to_have_count(0)
        cancel_status, _ = browser_api_fetch(
            contributor_page,
            "POST",
            f"/api/v1/show-and-sells/{seg(started_id)}/cancel",
            {"expectedVersion": int(started_event["version"]), "reason": "Too late"},
        )
        assert cancel_status == 409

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
            start_utc=base - timedelta(hours=2),
            end_utc=base + timedelta(hours=2),
            product_ids=[butter_id],
            slots=[
                {
                    "label": "Dirty Shift",
                    "startAt": _fmt_iso(base - timedelta(hours=2)),
                    "endAt": _fmt_iso(base + timedelta(hours=2)),
                    "capacity": 1,
                }
            ],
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
def test_phase5_show_and_sell_wcag_aaa_accessibility(
    contributor_page: Page,
    smoke_page: Page,
) -> None:
    tracker = CleanupTracker()
    try:
        run = uuid.uuid4().hex[:6]
        base = _utc_base()
        catalog_id, products = _create_catalog(contributor_page, tracker, run)
        butter_id = products["Butter"]
        unit_id = _create_denver_unit(contributor_page, tracker, f"Parker-{run}")
        uc_id, join_code = _create_unit_campaign(contributor_page, tracker, unit_id, catalog_id, f"AAA {run}")
        avery_pid, avery_cid = _join_scout(
            contributor_page, smoke_page, tracker, unit_id, uc_id, join_code, f"Avery-{run}"
        )

        inv = InventoryPage(contributor_page)
        _seed_stock(inv, unit_id, uc_id, {butter_id: 5})

        event = _create_event_api(
            contributor_page,
            tracker,
            uc_id,
            location_name=f"Accessibility Booth {run}",
            start_utc=base - timedelta(hours=1),
            end_utc=base + timedelta(hours=3),
            product_ids=[butter_id],
            slots=[
                {
                    "label": "AAA Shift",
                    "startAt": _fmt_iso(base - timedelta(hours=1)),
                    "endAt": _fmt_iso(base + timedelta(hours=3)),
                    "capacity": 2,
                }
            ],
            we_owe_enabled=True,
        )
        event_id = str(event["showAndSellId"])
        ss = ShowSellPage(contributor_page)
        ss.goto_event(unit_id, uc_id, event_id, tab="allocations")
        ss.set_allocations({butter_id: 2})
        ss.open_slots_tab()
        ss.admin_add_scout("AAA Shift", avery_pid)
        ss.confirm_work_minutes("AAA Shift", f"Avery-{run}", 60)
        ss.open_sales_tab()
        sale_resp = ss.record_sale(items={butter_id: (1, 1)}, payment_method="Cash", buyer_name="AAA Buyer")
        sale_id = str(sale_resp.json()["sale"]["saleId"])
        for ow in _list_we_owe(contributor_page, uc_id):
            tracker.track_we_owe(str(ow["weOweId"]))

        failures: dict[str, list[dict[str, Any]]] = {}

        def _audit(label: str, target_page: Page) -> None:
            violations = run_axe_aaa(target_page)
            if violations:
                failures[label] = violations

        ss.goto_show_sells(unit_id, uc_id)
        _audit("unit campaign: show & sells tab", contributor_page)

        ss.open_we_owe_tab()
        _audit("unit campaign: we owe tab", contributor_page)

        ss.goto_event(unit_id, uc_id, event_id, tab="slots")
        _audit("event shell: slots tab", contributor_page)

        ss.open_allocations_tab()
        _audit("event shell: allocations tab", contributor_page)

        ss.open_sales_tab()
        _audit("event shell: sales tab", contributor_page)

        # Exercise inline Edit banner + WCAG AAA check + update sale row.
        ss.open_edit_sale(sale_id)
        _audit("event shell: sales tab (edit banner)", contributor_page)
        ss.sales_desk().locator("#kw-sd-buyer-name").fill("AAA Buyer Updated")
        with contributor_page.expect_response(
            lambda r: r.request.method == "PUT" and "/sales/" in r.url and r.status != 401,
            timeout=15_000,
        ) as edit_resp:
            ss.sales_desk().get_by_role("button", name="Update Sale", exact=True).click()
        assert edit_resp.value.status == 200, edit_resp.value.text()
        assert edit_resp.value.json()["sale"]["buyerName"] == "AAA Buyer Updated"
        assert edit_resp.value.json()["sale"]["revision"] == 2
        ss.wait_for_settled()
        updated_payload_raw = ss.sale_row(sale_id).locator("button[data-edit-sale]").get_attribute("data-edit-sale")
        assert updated_payload_raw is not None
        updated_payload = json.loads(updated_payload_raw)
        assert updated_payload["buyerName"] == "AAA Buyer Updated"
        assert updated_payload["revision"] == 2
        expect(ss.sale_row(sale_id)).not_to_contain_text("AAA Buyer Updated")

        # Exercise inline Void confirm sibling form + WCAG AAA check + Enter-to-void.
        void_box = ss.open_void_sale(sale_id)
        _audit("event shell: sales tab (void confirm)", contributor_page)
        void_reason = void_box.locator("#kw-sd-void-reason")
        void_reason.fill("Void via Enter key")
        with contributor_page.expect_response(
            lambda r: r.request.method == "POST" and "/void" in r.url and r.status != 401,
            timeout=15_000,
        ) as void_resp:
            void_reason.press("Enter")
        assert void_resp.value.status == 200, void_resp.value.text()
        ss.wait_for_settled()
        expect(ss.sale_row(sale_id)).to_contain_text("VOIDED", timeout=10_000)

        # Record a clean sale so we can finalize and audit the revealed reopen form.
        ss.record_sale(items={butter_id: (1, 0)}, payment_method="Cash", buyer_name="AAA Final Sale")

        ss.open_print_tab()
        ss.wait_for_print_qr_ready()
        _audit("event shell: print tab", contributor_page)

        ss.open_finalization_tab()
        _audit("event shell: finalization tab", contributor_page)

        ss.set_returns({butter_id: 1})
        ss.set_cash_reconciliation(actual_cash="20.00")
        ss.finalize_event()
        expect(ss.reopen_form()).to_be_visible(timeout=15_000)
        _audit("event shell: finalization tab (reopen form)", contributor_page)

        scout_ss = ShowSellPage(smoke_page)
        scout_ss.goto_opportunities(avery_cid)
        _audit("scout opportunities page", smoke_page)

        assert not failures, f"WCAG 2.1 AAA axe violations detected: {json.dumps(failures, indent=2)}"
    finally:
        tracker.teardown()
