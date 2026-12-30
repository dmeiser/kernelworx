from __future__ import annotations

import ast
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from src.domain import show_and_sell as ss
from src.utils.errors import AppError, ErrorCode

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "src" / "domain" / "show_and_sell.py"

CARAMEL = "PRODUCT#caramel"
BUTTER = "PRODUCT#butter"
CHOC = "PRODUCT#chocolate"
CATALOG: dict[str, dict[str, Any]] = {
    CARAMEL: {"productId": CARAMEL, "productName": "Caramel", "priceCents": 3000},
    BUTTER: {"productId": BUTTER, "productName": "Butter", "priceCents": 2000},
    CHOC: {"productId": CHOC, "productName": "Chocolate", "priceCents": 2500},
}
PAYMENT_METHODS: list[dict[str, Any]] = [
    {"paymentMethodId": "pm-venmo", "displayName": "Venmo Pack", "isActive": True},
    {"paymentMethodId": "pm-old", "displayName": "Legacy Pay", "isActive": False},
]


def test_module_has_zero_boto_imports_and_constants() -> None:
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"), filename=str(MODULE_PATH))
    forbidden = {"boto3", "botocore"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not (set(node.module.split(".")) & forbidden)

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import src.domain.show_and_sell; "
            "assert 'boto3' not in sys.modules and 'botocore' not in sys.modules",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    assert ss.SPLIT_METHODS == ("EQUAL", "TIME_WORKED")
    assert ss.MAX_SLOTS_PER_EVENT == 20
    assert ss.MIN_SLOTS_PER_EVENT == 0
    assert ss.MAX_SLOT_CAPACITY == 100
    assert ss.MAX_SALE_LINE_ITEMS == 15
    assert ss.MAX_EVENT_PRODUCTS == 25
    assert ss.MAX_SALE_PRIOR_REVISIONS == 20
    assert ss.MAX_LOCATION_NAME_LENGTH == 200
    assert ss.MAX_ADDRESS_LENGTH == 500
    assert ss.MAX_OTHER_DETAILS_LENGTH == 250
    assert ss.MAX_BUYER_NAME_LENGTH == 200
    assert ss.MAX_REASON_LENGTH == 500
    for field in (
        "price",
        "pricePerUnit",
        "priceCents",
        "pricePerUnitCents",
        "subtotal",
        "subtotalCents",
        "totalAmount",
        "totalAmountCents",
        "unitPriceCents",
        "unitPriceCentsSnapshot",
        "totalCents",
    ):
        assert field in ss.FORBIDDEN_SALE_PRICE_FIELDS


def test_timestamps_intervals_and_effective_status() -> None:
    naive = datetime(2026, 10, 10, 15, 0, 0)
    assert ss.format_iso_utc(naive) == "2026-10-10T15:00:00Z"
    assert ss.format_iso_utc(datetime(2026, 10, 10, 15, 0, 0, 123000, tzinfo=UTC)) == "2026-10-10T15:00:00.123000Z"
    assert ss.parse_iso_utc("2026-10-10T09:00:00-06:00") == datetime(2026, 10, 10, 15, 0, tzinfo=UTC)
    assert ss.parse_iso_utc("2026-10-10T15:00:00") == datetime(2026, 10, 10, 15, 0, tzinfo=UTC)
    assert ss.parse_iso_utc("2026-10-10T15:00:00Z") == datetime(2026, 10, 10, 15, 0, tzinfo=UTC)

    for bad_ts in (123, "2026-10-10", "2026-10-10T-invalid"):
        with pytest.raises(AppError) as exc:
            ss.parse_iso_utc(bad_ts)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    # SS-SM-06 adjacent slots do not overlap; overlapping slots do.
    assert (
        ss.intervals_overlap(
            "2026-10-10T15:00:00Z", "2026-10-10T16:30:00Z", "2026-10-10T16:30:00Z", "2026-10-10T18:30:00Z"
        )
        is False
    )
    assert (
        ss.intervals_overlap(
            datetime(2026, 10, 10, 15, 0, tzinfo=UTC),
            datetime(2026, 10, 10, 16, 30, tzinfo=UTC),
            datetime(2026, 10, 10, 15, 0),
            datetime(2026, 10, 10, 18, 0),
        )
        is True
    )
    with pytest.raises(AppError):
        ss.intervals_overlap(
            "2026-10-10T16:00:00Z", "2026-10-10T15:00:00Z", "2026-10-10T15:00:00Z", "2026-10-10T17:00:00Z"
        )

    start = "2026-10-10T15:00:00Z"
    end = "2026-10-10T18:00:00Z"
    assert ss.resolve_effective_event_status("FINALIZED", start, end, "2026-10-10T16:00:00Z") == "FINALIZED"
    assert ss.resolve_effective_event_status("REOPENED", start, end, "2026-10-10T16:00:00Z") == "REOPENED"
    assert ss.resolve_effective_event_status("CANCELLED", start, end, "2026-10-10T16:00:00Z") == "CANCELLED"
    assert ss.resolve_effective_event_status("SCHEDULED", start, end, "2026-10-10T14:59:59Z") == "SCHEDULED"
    assert ss.resolve_effective_event_status("SCHEDULED", start, end, start) == "ACTIVE"
    assert ss.resolve_effective_event_status("SCHEDULED", start, end, end) == "ENDED"
    assert ss.resolve_effective_event_status("ACTIVE", start, end, "2026-10-10T16:00:00Z") == "ACTIVE"
    assert ss.resolve_effective_event_status("ACTIVE", start, end, end) == "ENDED"
    assert ss.resolve_effective_event_status("ENDED", start, end, "2026-10-10T16:00:00Z") == "ENDED"
    with pytest.raises(AppError) as bad_status:
        ss.resolve_effective_event_status("UNKNOWN", start, end, start)
    assert bad_status.value.error_code == ErrorCode.INVALID_INPUT


def test_event_create_patch_cancel_and_slots() -> None:
    created = ss.validate_event_create(
        {
            "locationName": "  Grocery Booth  ",
            "address": "   ",
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:30:00Z",
            "productIds": [CARAMEL, BUTTER],
            "slots": [
                {
                    "slotId": "first",
                    "label": "First Sales",
                    "startAt": "2026-10-10T15:00:00Z",
                    "endAt": "2026-10-10T16:30:00Z",
                    "capacity": 1,
                },
                {
                    "slotId": "SLOT#mid",
                    "label": "Midday",
                    "startAt": "2026-10-10T16:30:00Z",
                    "endAt": "2026-10-10T18:30:00Z",
                    "capacity": 2,
                },
            ],
        },
        default_split_method="TIME_WORKED",
        valid_product_ids=CATALOG.keys(),
    )
    assert created.location_name == "Grocery Booth"
    assert created.address is None
    assert created.split_method == "TIME_WORKED"
    assert created.we_owe_enabled is False
    assert created.slots[0].to_dict() == {
        "slotId": "SLOT#first",
        "label": "First Sales",
        "startAt": "2026-10-10T15:00:00Z",
        "endAt": "2026-10-10T16:30:00Z",
        "capacity": 1,
        "activeCount": 0,
    }

    # Invalid create inputs.
    for bad_payload in (
        "not-a-dict",
        {"locationName": "A\x00B", "startAt": "2026-10-10T15:00:00Z", "endAt": "2026-10-10T18:00:00Z"},
        {"locationName": "", "startAt": "2026-10-10T15:00:00Z", "endAt": "2026-10-10T18:00:00Z"},
        {
            "locationName": "X",
            "address": "a" * (ss.MAX_ADDRESS_LENGTH + 1),
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:00:00Z",
        },
        {
            "locationName": "X",
            "address": 123,
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:00:00Z",
        },
        {
            "locationName": "X",
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:00:00Z",
            "splitMethod": "INVALID",
        },
        {
            "locationName": "X",
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:00:00Z",
            "weOweEnabled": "yes",
        },
        {
            "locationName": "X",
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:00:00Z",
            "productIds": "not-list",
        },
        {
            "locationName": "X",
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:00:00Z",
            "productIds": ["PRODUCT#unknown"],
        },
        {
            "locationName": "X",
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:00:00Z",
            "productIds": [CARAMEL, CARAMEL],
        },
    ):
        with pytest.raises(AppError) as exc:
            ss.validate_event_create(bad_payload, valid_product_ids=CATALOG.keys())  # type: ignore[arg-type]
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    # Patch checks.
    patched = ss.validate_event_patch(
        {
            "locationName": "Updated Booth",
            "address": "123 Main St",
            "splitMethod": "EQUAL",
            "weOweEnabled": True,
            "productIds": [CARAMEL],
        },
        valid_product_ids=CATALOG.keys(),
    )
    assert patched == {
        "locationName": "Updated Booth",
        "address": "123 Main St",
        "splitMethod": "EQUAL",
        "weOweEnabled": True,
        "productIds": [CARAMEL],
    }
    assert ss.validate_event_patch({"weOweEnabled": False}, has_we_owe_usage=False) == {"weOweEnabled": False}
    with pytest.raises(AppError) as we_owe_err:
        ss.validate_event_patch({"weOweEnabled": False}, has_we_owe_usage=True)
    assert we_owe_err.value.error_code == ErrorCode.CONFLICT
    assert we_owe_err.value.details == {"subcode": "WE_OWE_IN_USE"}

    for bad_patch in ({}, {"startAt": "2026-10-10T15:00:00Z"}, {"endAt": "2026-10-10T18:00:00Z"}):
        with pytest.raises(AppError) as exc:
            ss.validate_event_patch(bad_patch)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    # Cancel rules (SS-SM-11).
    assert (
        ss.validate_event_cancel("SCHEDULED", "2026-10-10T15:00:00Z", "2026-10-10T14:59:59Z", "  Weather  ")
        == "Weather"
    )
    with pytest.raises(AppError) as status_cancel:
        ss.validate_event_cancel("ACTIVE", "2026-10-10T15:00:00Z", "2026-10-10T14:00:00Z", "Rain")
    assert status_cancel.value.error_code == ErrorCode.CONFLICT
    assert status_cancel.value.details == {"subcode": "EVENT_NOT_CANCELLABLE"}
    with pytest.raises(AppError) as started_cancel:
        ss.validate_event_cancel("SCHEDULED", "2026-10-10T15:00:00Z", "2026-10-10T15:00:00Z", "Rain")
    assert started_cancel.value.error_code == ErrorCode.CONFLICT
    assert started_cancel.value.details == {"subcode": "EVENT_ALREADY_STARTED"}
    with pytest.raises(AppError) as blank_reason:
        ss.validate_event_cancel("SCHEDULED", "2026-10-10T15:00:00Z", "2026-10-10T14:00:00Z", "   ")
    assert blank_reason.value.error_code == ErrorCode.INVALID_INPUT

    # Slot update constraints.
    existing = [
        {"slotId": "SLOT#a", "activeCount": 2},
        {"slotId": "SLOT#b", "activeCount": 0},
    ]
    updated_slots = ss.validate_slots(
        [
            {
                "slotId": "a",
                "label": "Morning",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:30:00Z",
                "capacity": 2,
            }
        ],
        "2026-10-10T15:00:00Z",
        "2026-10-10T18:00:00Z",
        existing_slots=existing,
    )
    assert updated_slots[0].active_count == 2

    with pytest.raises(AppError) as below_active:
        ss.validate_slots(
            [
                {
                    "slotId": "SLOT#a",
                    "label": "Morning",
                    "startAt": "2026-10-10T15:00:00Z",
                    "endAt": "2026-10-10T16:30:00Z",
                    "capacity": 1,
                }
            ],
            "2026-10-10T15:00:00Z",
            "2026-10-10T18:00:00Z",
            existing_slots=existing,
        )
    assert below_active.value.details["subcode"] == "CAPACITY_BELOW_ACTIVE_COUNT"

    with pytest.raises(AppError) as delete_active:
        ss.validate_slots(
            [
                {
                    "slotId": "SLOT#b",
                    "label": "Afternoon",
                    "startAt": "2026-10-10T16:30:00Z",
                    "endAt": "2026-10-10T18:00:00Z",
                    "capacity": 1,
                }
            ],
            "2026-10-10T15:00:00Z",
            "2026-10-10T18:00:00Z",
            existing_slots=existing,
        )
    assert delete_active.value.details["subcode"] == "SLOT_HAS_ACTIVE_SIGNUPS"

    assert ss.validate_slots([], "2026-10-10T15:00:00Z", "2026-10-10T18:00:00Z") == ()
    with pytest.raises(AppError):
        ss.validate_slots(
            [_slot_row("s", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z")] * 21,
            "2026-10-10T15:00:00Z",
            "2026-10-10T18:00:00Z",
        )
    with pytest.raises(AppError):
        ss.validate_event_create(
            {
                "locationName": "Booth",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T18:00:00Z",
                "productIds": [f"PRODUCT#p{i}" for i in range(26)],
            }
        )
    empty_created = ss.validate_event_create(
        {"locationName": "Booth", "startAt": "2026-10-10T15:00:00Z", "endAt": "2026-10-10T18:00:00Z"}
    )
    assert empty_created.slots == () and empty_created.product_ids == ()

    for bad_slots in (
        "not-list",
        [
            {
                "slotId": 123,
                "label": "Bad",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": 1,
            }
        ],
        [
            {
                "slotId": "bad/id",
                "label": "Bad",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": 1,
            }
        ],
        [
            {
                "slotId": "out",
                "label": "Outside",
                "startAt": "2026-10-10T14:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": 1,
            }
        ],
        [
            {
                "slotId": "dup",
                "label": "One",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": 1,
            },
            {
                "slotId": "SLOT#dup",
                "label": "Two",
                "startAt": "2026-10-10T16:00:00Z",
                "endAt": "2026-10-10T17:00:00Z",
                "capacity": 1,
            },
        ],
        [
            {
                "slotId": "cap",
                "label": "Zero",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": True,
            }
        ],
        [
            {
                "slotId": "cap2",
                "label": "Over",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": 101,
            }
        ],
    ):
        with pytest.raises(AppError) as bad_slot_exc:
            ss.validate_slots(bad_slots, "2026-10-10T15:00:00Z", "2026-10-10T18:00:00Z")
        assert bad_slot_exc.value.error_code == ErrorCode.INVALID_INPUT


def test_validate_work_minutes() -> None:
    assert ss.validate_work_minutes(0, "2026-10-10T15:00:00Z", "2026-10-10T16:30:00Z", "ACTIVE") == 0
    assert ss.validate_work_minutes(75, "2026-10-10T15:00:00Z", "2026-10-10T16:30:00Z", "ENDED") == 75
    assert ss.validate_work_minutes(115, "2026-10-10T16:30:00Z", "2026-10-10T18:30:00Z", "REOPENED") == 115

    with pytest.raises(AppError) as status_err:
        ss.validate_work_minutes(30, "2026-10-10T15:00:00Z", "2026-10-10T16:30:00Z", "SCHEDULED")
    assert status_err.value.error_code == ErrorCode.CONFLICT
    assert status_err.value.details == {"subcode": "EVENT_STATUS_DISALLOWS_WORK"}

    for bad_mins in (-1, 91, True):
        with pytest.raises(AppError) as exc:
            ss.validate_work_minutes(bad_mins, "2026-10-10T15:00:00Z", "2026-10-10T16:30:00Z", "ACTIVE")
        assert exc.value.error_code == ErrorCode.INVALID_INPUT


def test_validate_and_price_sale_ss_sm_07_and_correction_rules() -> None:
    start = "2026-10-10T15:00:00Z"
    end = "2026-10-10T18:00:00Z"

    # SS-SM-07: weOweEnabled=False blocks weOweQty > 0 and immediateQty > remaining_allocation.
    with pytest.raises(AppError) as disabled_we_owe:
        ss.validate_and_price_sale(
            {
                "saleAt": "2026-10-10T15:30:00Z",
                "methodCode": "builtin:cash",
                "lineItems": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 1}],
                "buyerName": "Quinn",
            },
            effective_status="ACTIVE",
            event_start_at=start,
            event_end_at=end,
            we_owe_enabled=False,
            catalog_products=CATALOG,
            unit_payment_methods=PAYMENT_METHODS,
        )
    assert disabled_we_owe.value.details["subcode"] == "WE_OWE_DISABLED"

    with pytest.raises(AppError) as over_alloc:
        ss.validate_and_price_sale(
            {
                "saleAt": "2026-10-10T15:30:00Z",
                "methodCode": "builtin:cash",
                "lineItems": [{"productId": CHOC, "immediateQty": 3, "weOweQty": 0}],
            },
            effective_status="ACTIVE",
            event_start_at=start,
            event_end_at=end,
            we_owe_enabled=False,
            catalog_products=CATALOG,
            unit_payment_methods=PAYMENT_METHODS,
            remaining_allocations={CHOC: 2},
        )
    assert over_alloc.value.details["subcode"] == "EXCEEDS_REMAINING_ALLOCATION"

    # SS-SM-07 Sale 2 (Quinn, name only, Other): 1 immediate + 2 We Owe Choc = 7500 cents.
    sale2 = ss.validate_and_price_sale(
        {
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethodId": "builtin:other",
            "otherDetails": "Cash + check",
            "buyerName": "Quinn",
            "buyerEmail": "quinn@example.com",
            "buyerPhone": "303-555-0199",
            "lineItems": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 2}],
        },
        effective_status="ACTIVE",
        event_start_at=start,
        event_end_at=end,
        we_owe_enabled=True,
        catalog_products=CATALOG,
        unit_payment_methods=PAYMENT_METHODS,
        line_id_factory=lambda idx: f"gen-{idx}",
    )
    assert sale2.total_cents == 7500
    assert sale2.has_we_owe is True
    assert sale2.buyer_name == "Quinn"
    assert sale2.buyer_phone == "+13035550199"
    assert sale2.buyer_email == "quinn@example.com"
    assert sale2.payment_method_snapshot.to_dict() == {
        "methodCode": "builtin:other",
        "displayName": "Other",
        "otherDetails": "Cash + check",
    }
    assert sale2.line_items[0].to_dict() == {
        "lineItemId": "gen-0",
        "productId": CHOC,
        "productNameSnapshot": "Chocolate",
        "unitPriceCentsSnapshot": 2500,
        "immediateQty": 1,
        "weOweQty": 2,
        "subtotalCents": 7500,
    }

    # Immediate-only Cash sale with no buyer and default line id + correction retaining deactivated method.
    sale_cash = ss.validate_and_price_sale(
        {
            "saleAt": "2026-10-10T16:00:00Z",
            "methodCode": "builtin:cash",
            "lineItems": [{"productId": BUTTER, "immediateQty": 1, "weOweQty": 0}],
        },
        effective_status="ENDED",
        event_start_at=start,
        event_end_at=end,
        we_owe_enabled=False,
        catalog_products=CATALOG,
        unit_payment_methods=PAYMENT_METHODS,
        remaining_allocations={BUTTER: 1},
    )
    assert sale_cash.total_cents == 2000
    assert sale_cash.payment_method_snapshot.to_dict() == {"methodCode": "builtin:cash", "displayName": "Cash"}
    assert sale_cash.line_items[0].line_item_id == "line-1"

    retained = ss.validate_and_price_sale(
        {
            "saleAt": "2026-10-10T16:00:00Z",
            "methodCode": "pm-old",
            "lineItems": [{"lineItemId": "l1", "productId": CHOC, "immediateQty": 0, "weOweQty": 1}],
            "buyerName": "Quinn",
        },
        effective_status="REOPENED",
        event_start_at=start,
        event_end_at=end,
        we_owe_enabled=True,
        catalog_products=CATALOG,
        unit_payment_methods=PAYMENT_METHODS,
        existing_sale={"paymentMethodSnapshot": {"methodCode": "pm-old", "displayName": "Venmo Old"}},
        fulfilled_we_owe_by_line={"l1": 1},
    )
    assert retained.payment_method_snapshot.display_name == "Venmo Old"

    # Active custom method works for new sales.
    custom = ss.validate_and_price_sale(
        {
            "saleAt": "2026-10-10T16:00:00Z",
            "methodCode": "pm-venmo",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        },
        effective_status="ACTIVE",
        event_start_at=start,
        event_end_at=end,
        we_owe_enabled=True,
        catalog_products=CATALOG,
        unit_payment_methods=PAYMENT_METHODS,
    )
    assert custom.payment_method_snapshot.display_name == "Venmo Pack"

    # Conflicts: disallowed status, inactive custom method, weOwe reduced below fulfilled (including removed line).
    with pytest.raises(AppError) as bad_status:
        ss.validate_and_price_sale(
            {"saleAt": start, "methodCode": "builtin:cash", "lineItems": []},
            effective_status="SCHEDULED",
            event_start_at=start,
            event_end_at=end,
            we_owe_enabled=True,
            catalog_products=CATALOG,
            unit_payment_methods=PAYMENT_METHODS,
        )
    assert bad_status.value.details["subcode"] == "EVENT_STATUS_DISALLOWS_SALE"

    with pytest.raises(AppError) as inactive_pm:
        ss.validate_and_price_sale(
            {
                "saleAt": start,
                "methodCode": "pm-old",
                "lineItems": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
            },
            effective_status="ACTIVE",
            event_start_at=start,
            event_end_at=end,
            we_owe_enabled=True,
            catalog_products=CATALOG,
            unit_payment_methods=PAYMENT_METHODS,
        )
    assert inactive_pm.value.details["subcode"] == "PAYMENT_METHOD_INACTIVE"

    with pytest.raises(AppError) as below_fulfilled:
        ss.validate_and_price_sale(
            {
                "saleAt": start,
                "methodCode": "builtin:cash",
                "lineItems": [{"lineItemId": "l2", "productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
            },
            effective_status="REOPENED",
            event_start_at=start,
            event_end_at=end,
            we_owe_enabled=True,
            catalog_products=CATALOG,
            unit_payment_methods=PAYMENT_METHODS,
            fulfilled_we_owe_by_line={"l1": 1},
        )
    assert below_fulfilled.value.details["subcode"] == "WE_OWE_BELOW_FULFILLED"

    # Validation errors: forbidden price fields (body & line), out-of-window saleAt, bad email, unknown pm/product.
    for bad_sale in (
        {"saleAt": start, "methodCode": "builtin:cash", "totalCents": 100, "lineItems": []},
        {
            "saleAt": start,
            "methodCode": "builtin:cash",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0, "priceCents": 1}],
        },
        {
            "saleAt": "2026-10-10T14:59:59Z",
            "methodCode": "builtin:cash",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        },
        {"saleAt": start, "methodCode": "builtin:cash", "lineItems": "bad"},
        {"saleAt": start, "methodCode": "builtin:cash", "lineItems": []},
        {
            "saleAt": start,
            "methodCode": "builtin:cash",
            "lineItems": [{"productId": "PRODUCT#nope", "immediateQty": 1, "weOweQty": 0}],
        },
        {
            "saleAt": start,
            "methodCode": "builtin:cash",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 0, "weOweQty": 0}],
        },
        {
            "saleAt": start,
            "methodCode": "builtin:cash",
            "lineItems": [
                {"lineItemId": "dup", "productId": CARAMEL, "immediateQty": 1, "weOweQty": 0},
                {"lineItemId": "dup", "productId": BUTTER, "immediateQty": 1, "weOweQty": 0},
            ],
        },
        {
            "saleAt": start,
            "methodCode": "pm-missing",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        },
        {
            "saleAt": start,
            "methodCode": "builtin:other",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        },
        {
            "saleAt": start,
            "methodCode": "builtin:cash",
            "buyerEmail": "bad email",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        },
        {
            "saleAt": start,
            "methodCode": "builtin:cash",
            "buyerEmail": "nodot@domain",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        },
        {
            "saleAt": start,
            "methodCode": "builtin:cash",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 0, "weOweQty": 1}],
        },
    ):
        with pytest.raises(AppError) as bad_exc:
            ss.validate_and_price_sale(
                bad_sale,
                effective_status="ACTIVE",
                event_start_at=start,
                event_end_at=end,
                we_owe_enabled=True,
                catalog_products=CATALOG,
                unit_payment_methods=PAYMENT_METHODS,
            )
        assert bad_exc.value.error_code == ErrorCode.INVALID_INPUT


def test_we_owe_transitions_ss_sm_07_and_guards() -> None:
    ob: dict[str, Any] = {
        "status": "OPEN",
        "fulfilledQty": 0,
        "cancelledQty": 0,
        "remainingQty": 2,
        "reservedQty": 0,
        "version": 1,
    }
    res = ss.plan_we_owe_reserve(ob, 1, sellable_kernel_qty=1)
    assert (res.reserved_qty, res.kernel_physical_delta, res.sold_in_possession_delta, res.next_version) == (1, 0, 1, 2)

    ob_reserved = {**ob, "reservedQty": res.reserved_qty, "version": res.next_version}
    rel = ss.plan_we_owe_release(ob_reserved, 1)
    assert (rel.reserved_qty, rel.kernel_physical_delta, rel.sold_in_possession_delta) == (0, 0, -1)

    ful_k = ss.plan_we_owe_fulfill(ob_reserved, 1, "KERNEL_STOCK")
    assert (ful_k.fulfilled_qty, ful_k.remaining_qty, ful_k.reserved_qty, ful_k.status, ful_k.close_reason) == (
        1,
        1,
        0,
        "OPEN",
        None,
    )
    assert (ful_k.kernel_physical_delta, ful_k.sold_in_possession_delta) == (-1, -1)

    ob_after_k = {
        **ob_reserved,
        "fulfilledQty": ful_k.fulfilled_qty,
        "remainingQty": ful_k.remaining_qty,
        "reservedQty": ful_k.reserved_qty,
        "version": ful_k.next_version,
    }
    ful_ext = ss.plan_we_owe_fulfill(ob_after_k, 1, "EXTERNAL_COUNCIL")
    assert (ful_ext.fulfilled_qty, ful_ext.remaining_qty, ful_ext.status, ful_ext.close_reason) == (
        2,
        0,
        "CLOSED",
        "FULFILLED",
    )
    assert (ful_ext.kernel_physical_delta, ful_ext.sold_in_possession_delta) == (0, 0)

    cancelled = ss.plan_we_owe_cancel(ob, 2)
    assert (cancelled.cancelled_qty, cancelled.remaining_qty, cancelled.status, cancelled.close_reason) == (
        2,
        0,
        "CLOSED",
        "CANCELLED",
    )
    mixed_cancel = ss.plan_we_owe_cancel(ob_after_k, 1)
    assert (mixed_cancel.status, mixed_cancel.close_reason) == ("CLOSED", "FULFILLED")

    with pytest.raises(AppError) as closed_err:
        ss.plan_we_owe_cancel({**ob, "status": "CLOSED"}, 1)
    assert closed_err.value.details["subcode"] == "WE_OWE_CLOSED"
    with pytest.raises(AppError) as bad_source:
        ss.plan_we_owe_fulfill(ob_reserved, 1, "SCOUT_CUSTODY")
    assert bad_source.value.error_code == ErrorCode.INVALID_INPUT
    with pytest.raises(AppError) as res_uncovered:
        ss.plan_we_owe_reserve(ob_reserved, 2, sellable_kernel_qty=5)
    assert res_uncovered.value.details["subcode"] == "EXCEEDS_UNCOVERED_WE_OWE"
    with pytest.raises(AppError) as res_stock:
        ss.plan_we_owe_reserve(ob, 1, sellable_kernel_qty=0)
    assert res_stock.value.details["subcode"] == "INSUFFICIENT_SELLABLE_STOCK"
    with pytest.raises(AppError) as rel_err:
        ss.plan_we_owe_release(ob_reserved, 2)
    assert rel_err.value.details["subcode"] == "EXCEEDS_RESERVED_WE_OWE"
    with pytest.raises(AppError) as k_err:
        ss.plan_we_owe_fulfill(ob_reserved, 2, "KERNEL_STOCK")
    assert k_err.value.details["subcode"] == "INSUFFICIENT_RESERVED_WE_OWE"
    with pytest.raises(AppError) as ext_err:
        ss.plan_we_owe_fulfill(ob_reserved, 2, "EXTERNAL_COUNCIL")
    assert ext_err.value.details["subcode"] == "EXCEEDS_UNCOVERED_WE_OWE"
    with pytest.raises(AppError) as can_err:
        ss.plan_we_owe_cancel(ob_reserved, 2)
    assert can_err.value.details["subcode"] == "EXCEEDS_UNCOVERED_WE_OWE"


def test_finalization_cash_splits_reopen_02_and_snapshot() -> None:
    # SS-SM-07 cash reconciliation & pool.
    sales = [
        {
            "saleId": "s1",
            "status": "ACTIVE",
            "totalCents": 2500,
            "paymentMethodSnapshot": {"methodCode": "builtin:cash"},
        },
        {
            "saleId": "s2",
            "status": "ACTIVE",
            "totalCents": 7500,
            "paymentMethodSnapshot": {"methodCode": "builtin:other"},
        },
        {
            "saleId": "s3",
            "status": "ACTIVE",
            "totalCents": 2000,
            "paymentMethodSnapshot": {"methodCode": "builtin:other"},
        },
        {
            "saleId": "s4",
            "status": "VOIDED",
            "totalCents": 9999,
            "paymentMethodSnapshot": {"methodCode": "builtin:cash"},
        },
    ]
    assert ss.compute_whole_event_pool_cents(sales) == 12000
    cash = ss.compute_cash_reconciliation(sales, 1000, "Starting change", 3400, "Short $1")
    assert cash.to_dict() == {
        "calculatedExpectedCashCents": 2500,
        "manualAdjustmentCents": 1000,
        "adjustmentReason": "Starting change",
        "adjustedExpectedCashCents": 3500,
        "actualCashCents": 3400,
        "discrepancyCents": -100,
        "discrepancyExplanation": "Short $1",
    }
    even_cash = ss.compute_cash_reconciliation(sales, 0, None, 2500, "")
    assert even_cash.discrepancy_cents == 0 and even_cash.adjustment_reason is None
    with pytest.raises(AppError):
        ss.compute_cash_reconciliation(sales, 100, "   ", 2600, None)
    with pytest.raises(AppError):
        ss.compute_cash_reconciliation(sales, 0, None, 2400, None)

    # SS-SM-05 TIME_WORKED split: 6000 cents across Avery 180m, Blake/Charlie/Devon 60m.
    tw = ss.compute_event_split_preview(
        6000,
        "TIME_WORKED",
        {"PROFILE#avery": 180, "PROFILE#blake": 60, "PROFILE#charlie": 60, "PROFILE#devon": 60, "PROFILE#zero": 0},
        require_resolved=True,
    )
    assert tw.total_worked_minutes == 360
    assert tw.eligible_scout_ids == ("PROFILE#avery", "PROFILE#blake", "PROFILE#charlie", "PROFILE#devon")
    assert tw.final_shares_by_profile == {
        "PROFILE#avery": 3000,
        "PROFILE#blake": 1000,
        "PROFILE#charlie": 1000,
        "PROFILE#devon": 1000,
        "PROFILE#zero": 0,
    }

    # SS-SM-08B & SS-SM-09: EQUAL 10000 cents across 3 Scouts + 0-minute Scout gets 0.
    unassigned = ss.compute_event_split_preview(
        10000,
        "EQUAL",
        {"PROFILE#avery": 60, "PROFILE#blake": 60, "PROFILE#charlie": 60, "PROFILE#zero": 0},
    )
    assert unassigned.unassigned_cents == 1
    assert unassigned.base_shares_by_profile["PROFILE#zero"] == 0
    with pytest.raises(AppError) as block_err:
        ss.compute_event_split_preview(
            10000,
            "EQUAL",
            {"PROFILE#avery": 60, "PROFILE#blake": 60, "PROFILE#charlie": 60},
            require_resolved=True,
        )
    assert block_err.value.error_code == ErrorCode.CONFLICT
    assert block_err.value.details == {"subcode": "UNASSIGNED_ROUNDING_CENTS", "unassignedCents": 1}

    with pytest.raises(AppError) as wrong_round:
        ss.compute_event_split_preview(
            10000,
            "EQUAL",
            {"PROFILE#avery": 60, "PROFILE#blake": 60, "PROFILE#charlie": 60},
            rounding_assignments={"PROFILE#blake": 2},
        )
    assert wrong_round.value.details == {"subcode": "UNASSIGNED_ROUNDING_CENTS", "unassignedCents": 1}

    with pytest.raises(AppError) as ineligible_round:
        ss.compute_event_split_preview(
            10000,
            "EQUAL",
            {"PROFILE#avery": 60, "PROFILE#blake": 60, "PROFILE#charlie": 60, "PROFILE#zero": 0},
            rounding_assignments={"PROFILE#zero": 1},
        )
    assert ineligible_round.value.error_code == ErrorCode.INVALID_INPUT

    v1_split = ss.compute_event_split_preview(
        10000,
        "EQUAL",
        {"PROFILE#avery": 60, "PROFILE#blake": 60, "PROFILE#charlie": 60},
        rounding_assignments={"PROFILE#blake": 1},
        require_resolved=True,
    )
    assert v1_split.final_shares_by_profile == {"PROFILE#avery": 3333, "PROFILE#blake": 3334, "PROFILE#charlie": 3333}

    # First finalization & REOPEN-02 re-finalization stock delta formula.
    first_deltas = ss.compute_finalization_stock_deltas({CARAMEL: 3}, {CARAMEL: 2}, {CARAMEL: 1})
    assert first_deltas == (ss.FinalizationStockDelta(CARAMEL, 3, 2, 1, 1, 0, 0),)
    re_final_deltas = ss.compute_finalization_stock_deltas(
        {CARAMEL: 3, BUTTER: 1},
        {CARAMEL: 3, BUTTER: 0},
        {CARAMEL: 0, BUTTER: 0},
        prior_snapshot_return_lines=[{"productId": CARAMEL, "allocatedQty": 3, "actualReturnQty": 1}],
    )
    assert re_final_deltas == (
        ss.FinalizationStockDelta(BUTTER, 1, 0, 1, 0, -1, -1),
        ss.FinalizationStockDelta(CARAMEL, 3, 3, 0, 0, 0, -1),
    )

    with pytest.raises(AppError) as snap_err:
        ss.build_finalization_snapshot(
            finalization_id="FINAL#EVENT#ss-1#000001",
            show_and_sell_id="EVENT#ss-1",
            unit_campaign_id="UC#uc-1",
            version_number=1,
            source_event_version=4,
            split_preview=unassigned,
            cash=even_cash,
            stock_deltas=first_deltas,
            active_sales=[sales[0]],
            work_entries=[],
            approved_by_account_id="ACCOUNT#admin",
            approved_at="2026-10-10T20:00:00Z",
        )
    assert snap_err.value.error_code == ErrorCode.CONFLICT
    assert snap_err.value.details == {"subcode": "UNASSIGNED_ROUNDING_CENTS", "unassignedCents": 1}

    snapshot = ss.build_finalization_snapshot(
        finalization_id="FINAL#EVENT#ss-1#000001",
        show_and_sell_id="EVENT#ss-1",
        unit_campaign_id="UC#uc-1",
        version_number=1,
        source_event_version=4,
        split_preview=v1_split,
        cash=even_cash,
        stock_deltas=first_deltas,
        active_sales=[sales[0]],
        work_entries=[
            {"profileId": "PROFILE#avery", "actualMinutes": 60},
            {"profileId": "PROFILE#blake", "actualMinutes": 60},
            {"profileId": "PROFILE#charlie", "actualMinutes": 60},
        ],
        approved_by_account_id="ACCOUNT#admin",
        approved_at="2026-10-10T20:00:00Z",
        product_names={CARAMEL: "Caramel"},
        warnings=[{"code": "SEQUENTIAL_OVER_ASSIGNMENT"}],
    )
    assert snapshot["status"] == "APPROVED"
    assert snapshot["versionNumber"] == 1
    assert snapshot["previousFinalizationId"] is None
    assert snapshot["returnLines"][0]["productName"] == "Caramel"
    assert snapshot["credits"] == [
        {
            "profileId": "PROFILE#avery",
            "campaignId": "",
            "actualMinutes": 60,
            "baseAmountCents": 3333,
            "amountCents": 3333,
        },
        {
            "profileId": "PROFILE#blake",
            "campaignId": "",
            "actualMinutes": 60,
            "baseAmountCents": 3333,
            "amountCents": 3334,
        },
        {
            "profileId": "PROFILE#charlie",
            "campaignId": "",
            "actualMinutes": 60,
            "baseAmountCents": 3333,
            "amountCents": 3333,
        },
    ]
    assert "pk" not in snapshot["saleSnapshots"][0]
    assert "sk" not in snapshot["saleSnapshots"][0]
    assert "priorRevisions" not in snapshot["saleSnapshots"][0]
    assert snapshot["saleSnapshots"][0]["buyerName"] == str(sales[0].get("buyerName") or "")
    assert snapshot["saleSnapshots"][0]["status"] == "ACTIVE"
    named_snap = ss._project_sale_snapshot({**sales[0], "buyerName": "Casey"})
    assert named_snap["buyerName"] == "Casey"
    assert named_snap["status"] == "ACTIVE"
    assert ss._project_sale_snapshot({k: v for k, v in sales[0].items() if k != "buyerName"})["buyerName"] == ""
    assert all(w["campaignId"] == "" for w in snapshot["workSnapshots"])

    # SEC-8: unknown line-item key rejected; FUNC-3: duplicate productId in one sale rejected.
    with pytest.raises(AppError) as unk_exc:
        ss.validate_and_price_sale(
            {
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethodId": ss.BUILTIN_CASH_METHOD_CODE,
                "lineItems": [{"productId": CARAMEL, "immediateQty": 1, "extraBogusKey": "x"}],
            },
            effective_status="ACTIVE",
            event_start_at="2026-10-10T15:00:00Z",
            event_end_at="2026-10-10T18:00:00Z",
            we_owe_enabled=False,
            catalog_products=CATALOG,
            unit_payment_methods=PAYMENT_METHODS,
        )
    assert unk_exc.value.error_code == ErrorCode.INVALID_INPUT

    with pytest.raises(AppError) as dup_exc:
        ss.validate_and_price_sale(
            {
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethodId": ss.BUILTIN_CASH_METHOD_CODE,
                "lineItems": [
                    {"productId": CARAMEL, "immediateQty": 1},
                    {"productId": CARAMEL, "immediateQty": 2},
                ],
            },
            effective_status="ACTIVE",
            event_start_at="2026-10-10T15:00:00Z",
            event_end_at="2026-10-10T18:00:00Z",
            we_owe_enabled=False,
            catalog_products=CATALOG,
            unit_payment_methods=PAYMENT_METHODS,
        )
    assert dup_exc.value.error_code == ErrorCode.INVALID_INPUT

    # FUNC-2: re-finalization uses max(allocated, sold) on both sides.
    re_deltas = ss.compute_finalization_stock_deltas(
        {CARAMEL: 1},
        {CARAMEL: 2},
        {CARAMEL: 0},
        [{"productId": CARAMEL, "allocatedQty": 1, "immediateSoldQty": 1, "actualReturnQty": 0}],
    )
    assert re_deltas[0].balance_delta == -1


TZ_DENVER = "America/Denver"


def _slot_row(
    slot_id: str,
    start_at: str,
    end_at: str,
    *,
    label: Any = "Shift",
    capacity: int = 4,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "slotId": slot_id,
        "startAt": start_at,
        "endAt": end_at,
        "capacity": capacity,
    }
    if label is not None:
        row["label"] = label
    return row


def test_optional_slot_label_and_optional_cancel_reason() -> None:
    slots = ss.validate_slots(
        [
            _slot_row("s1", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z", label=None),
            _slot_row("s2", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z", label="   "),
            _slot_row("s3", "2026-10-10T17:00:00Z", "2026-10-10T18:00:00Z", label="  Booth  "),
        ],
        "2026-10-10T15:00:00Z",
        "2026-10-10T18:00:00Z",
    )
    assert [s.label for s in slots] == [None, None, "Booth"]
    assert slots[0].to_dict()["label"] is None
    with pytest.raises(AppError):
        ss.validate_slots(
            [_slot_row("s4", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z", label="x" * 101)],
            "2026-10-10T15:00:00Z",
            "2026-10-10T18:00:00Z",
        )

    assert ss.validate_optional_cancel_reason(None) is None
    assert ss.validate_optional_cancel_reason("   ") is None
    assert ss.validate_optional_cancel_reason("  Weather  ") == "Weather"
    assert ss.validate_optional_cancel_reason("x" * 500) == "x" * 500
    for bad in ("x" * 501, 123, "bad\x00reason"):
        with pytest.raises(AppError) as exc:
            ss.validate_optional_cancel_reason(bad)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT


def test_generate_bulk_slots_happy_remainder_and_dedup() -> None:
    start, end = "2026-10-10T15:00:00Z", "2026-10-10T19:00:00Z"
    generated = ss.generate_bulk_slots(
        start,
        end,
        window_start_time="09:00",
        window_end_time="10:15",
        duration_minutes=60,
        capacity=2,
        remainder_mode="SHORT_FINAL",
        tz_name=TZ_DENVER,
    )
    assert [(s.start_at, s.end_at) for s in generated] == [
        ("2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z"),
        ("2026-10-10T16:00:00Z", "2026-10-10T16:15:00Z"),
    ]
    assert all(s.label is None and s.capacity == 2 and s.slot_id.startswith("SLOT#") for s in generated)
    assert generated[0].slot_id != generated[1].slot_id

    skip = ss.generate_bulk_slots(
        start,
        end,
        window_start_time=" 09:00 ",
        window_end_time="10:15",
        duration_minutes=60,
        capacity=3,
        remainder_mode="SKIP",
        tz_name=TZ_DENVER,
    )
    assert len(skip) == 1 and skip[0].end_at == "2026-10-10T16:00:00Z"

    exact = ss.generate_bulk_slots(
        start,
        end,
        window_start_time="09:00",
        window_end_time="10:00",
        duration_minutes=60,
        capacity=1,
        remainder_mode="SHORT_FINAL",
        tz_name=TZ_DENVER,
    )
    assert len(exact) == 1

    # Identical window in existing_slots (non-canonical offset string) is skipped.
    deduped = ss.generate_bulk_slots(
        start,
        end,
        window_start_time="09:00",
        window_end_time="10:15",
        duration_minutes=60,
        capacity=2,
        remainder_mode="SKIP",
        tz_name=TZ_DENVER,
        existing_slots=[{"startAt": "2026-10-10T09:00:00-06:00", "endAt": "2026-10-10T10:00:00-06:00"}],
    )
    assert deduped == ()


def test_generate_bulk_slots_validation_errors() -> None:
    start, end = "2026-10-10T15:00:00Z", "2026-10-10T19:00:00Z"
    base: dict[str, Any] = {
        "window_start_time": "09:00",
        "window_end_time": "11:00",
        "duration_minutes": 30,
        "capacity": 2,
        "remainder_mode": "SKIP",
        "tz_name": TZ_DENVER,
    }
    overrides = [
        {"duration_minutes": 4},
        {"duration_minutes": 1441},
        {"duration_minutes": True},
        {"capacity": 0},
        {"capacity": 101},
        {"remainder_mode": "BOGUS"},
        {"remainder_mode": None},
        {"window_start_time": "10:00", "window_end_time": "10:00"},
        {"window_start_time": "10:30", "window_end_time": "10:00"},
        {"window_start_time": "24:00"},
        {"window_start_time": "9:00"},
        {"window_start_time": None},
        {"window_end_time": "bad"},
        {"window_start_time": "08:00"},  # before event start (09:00 MDT)
        {"window_start_time": "11:00", "window_end_time": "13:15"},  # end 13:15 inside? beyond 13:00 end
        {"window_start_time": "12:30", "window_end_time": "13:30"},  # end after event end (13:00 MDT)
        {"tz_name": "Not/AZone"},
        {"tz_name": ""},
    ]
    for patch in overrides:
        with pytest.raises(AppError) as exc:
            ss.generate_bulk_slots(start, end, **{**base, **patch})
        assert exc.value.error_code == ErrorCode.INVALID_INPUT, patch

    # Max slot count: 19 existing + 2 generated > 20.
    existing = [{"startAt": "2026-10-09T15:00:00Z", "endAt": "2026-10-09T16:00:00Z"} for _ in range(19)]
    with pytest.raises(AppError) as cap_exc:
        ss.generate_bulk_slots(start, end, **{**base, "window_end_time": "10:00", "existing_slots": existing})
    assert cap_exc.value.error_code == ErrorCode.INVALID_INPUT


def test_generate_bulk_slots_spring_forward_gap_rejected() -> None:
    with pytest.raises(AppError) as exc:
        ss.generate_bulk_slots(
            "2026-03-08T14:00:00Z",
            "2026-03-08T21:00:00Z",
            window_start_time="02:30",
            window_end_time="04:00",
            duration_minutes=30,
            capacity=2,
            remainder_mode="SKIP",
            tz_name=TZ_DENVER,
        )
    assert exc.value.error_code == ErrorCode.INVALID_INPUT


def test_plan_reschedule_slots_same_day_verbatim_and_containment() -> None:
    stored = [
        _slot_row("SLOT#fold1", "2026-11-01T07:30:00Z", "2026-11-01T08:30:00Z", label=None),
        _slot_row("SLOT#b", "2026-11-01T08:30:00Z", "2026-11-01T09:00:00Z", label="Late"),
    ]
    out = ss.plan_reschedule_slots(
        stored,
        old_start_at="2026-11-01T07:00:00Z",
        old_end_at="2026-11-01T10:00:00Z",
        new_start_at="2026-11-01T07:30:00Z",
        new_end_at="2026-11-01T09:30:00Z",
        tz_name=TZ_DENVER,
    )
    # Local start date is still 2026-11-01 -> date_shift == 0 preserves strings verbatim incl. fold=1.
    assert out[0].start_at == "2026-11-01T07:30:00Z" and out[0].end_at == "2026-11-01T08:30:00Z"
    assert out[0].label is None and out[1].label == "Late" and out[1].active_count == 0

    # New window starts later in UTC but same local date -> outside containment.
    with pytest.raises(AppError) as outside:
        ss.plan_reschedule_slots(
            stored,
            old_start_at="2026-11-01T07:00:00Z",
            old_end_at="2026-11-01T10:00:00Z",
            new_start_at="2026-11-01T07:45:00Z",
            new_end_at="2026-11-01T09:30:00Z",
            tz_name=TZ_DENVER,
        )
    assert outside.value.error_code == ErrorCode.CONFLICT
    assert outside.value.details["subcode"] == "SLOT_OUTSIDE_EVENT_WINDOW"

    with pytest.raises(AppError) as collapsed_stored:
        ss.plan_reschedule_slots(
            [_slot_row("s1", "2026-11-01T07:30:00Z", "2026-11-01T07:30:00Z")],
            old_start_at="2026-11-01T07:00:00Z",
            old_end_at="2026-11-01T10:00:00Z",
            new_start_at="2026-11-01T07:00:00Z",
            new_end_at="2026-11-01T10:00:00Z",
            tz_name=TZ_DENVER,
        )
    assert collapsed_stored.value.details["subcode"] == "SLOT_WINDOW_COLLAPSED"

    with pytest.raises(AppError):
        ss.plan_reschedule_slots(
            [],
            old_start_at="bad",
            old_end_at="2026-11-01T10:00:00Z",
            new_start_at="2026-11-01T07:00:00Z",
            new_end_at="2026-11-01T10:00:00Z",
            tz_name=TZ_DENVER,
        )
    with pytest.raises(AppError):
        ss.plan_reschedule_slots(
            [],
            old_start_at="2026-11-01T07:00:00Z",
            old_end_at="2026-11-01T10:00:00Z",
            new_start_at="2026-11-01T11:00:00Z",
            new_end_at="2026-11-01T10:00:00Z",
            tz_name=TZ_DENVER,
        )
    with pytest.raises(AppError):
        ss.plan_reschedule_slots(
            [],
            old_start_at="2026-11-01T07:00:00Z",
            old_end_at="2026-11-01T10:00:00Z",
            new_start_at="2026-11-01T07:00:00Z",
            new_end_at="2026-11-01T10:00:00Z",
            tz_name="",
        )


def test_plan_reschedule_slots_cross_day_rules() -> None:
    # Ordinary +1 day shift (local 10:00-11:00 MDT).
    slots = [_slot_row("SLOT#a", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z", label="A")]
    shifted = ss.plan_reschedule_slots(
        slots,
        old_start_at="2026-10-10T15:00:00Z",
        old_end_at="2026-10-10T20:00:00Z",
        new_start_at="2026-10-11T15:00:00Z",
        new_end_at="2026-10-11T20:00:00Z",
        tz_name=TZ_DENVER,
    )
    assert shifted[0].start_at == "2026-10-11T16:00:00Z" and shifted[0].end_at == "2026-10-11T17:00:00Z"

    # max_actual_minutes_by_slot lookup variants: full SLOT# key, raw key, missing -> 0, empty dict.
    assert (
        ss.plan_reschedule_slots(
            slots,
            old_start_at="2026-10-10T15:00:00Z",
            old_end_at="2026-10-10T20:00:00Z",
            new_start_at="2026-10-11T15:00:00Z",
            new_end_at="2026-10-11T20:00:00Z",
            tz_name=TZ_DENVER,
            max_actual_minutes_by_slot={"SLOT#a": 60, "SLOT#b": 0},
        )[0].start_at
        == "2026-10-11T16:00:00Z"
    )
    assert ss.plan_reschedule_slots(
        [_slot_row("SLOT#b", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z")],
        old_start_at="2026-10-10T15:00:00Z",
        old_end_at="2026-10-10T20:00:00Z",
        new_start_at="2026-10-11T15:00:00Z",
        new_end_at="2026-10-11T20:00:00Z",
        tz_name=TZ_DENVER,
        max_actual_minutes_by_slot={"b": 45},
    )
    with pytest.raises(AppError) as below_min:
        ss.plan_reschedule_slots(
            slots,
            old_start_at="2026-10-10T15:00:00Z",
            old_end_at="2026-10-10T20:00:00Z",
            new_start_at="2026-10-11T15:00:00Z",
            new_end_at="2026-10-11T20:00:00Z",
            tz_name=TZ_DENVER,
            max_actual_minutes_by_slot={"SLOT#a": 90},
        )
    assert below_min.value.error_code == ErrorCode.CONFLICT
    assert below_min.value.details["subcode"] == "SLOT_DURATION_BELOW_ACTUAL_MINUTES"

    # Cross-day shifted slot outside new event window -> 409 CONFLICT.
    with pytest.raises(AppError) as out_err:
        ss.plan_reschedule_slots(
            slots,
            old_start_at="2026-10-10T15:00:00Z",
            old_end_at="2026-10-10T20:00:00Z",
            new_start_at="2026-10-11T15:00:00Z",
            new_end_at="2026-10-11T16:30:00Z",
            tz_name=TZ_DENVER,
        )
    assert out_err.value.details["subcode"] == "SLOT_OUTSIDE_EVENT_WINDOW"

    # Spring-forward nonexistent shifted time -> 400 INVALID_INPUT.
    gap_slot = [_slot_row("g", "2026-03-07T09:30:00Z", "2026-03-07T10:00:00Z")]  # 02:30 local MST
    with pytest.raises(AppError) as gap_exc:
        ss.plan_reschedule_slots(
            gap_slot,
            old_start_at="2026-03-07T14:00:00Z",
            old_end_at="2026-03-07T20:00:00Z",
            new_start_at="2026-03-08T14:00:00Z",
            new_end_at="2026-03-08T20:00:00Z",
            tz_name=TZ_DENVER,
        )
    assert gap_exc.value.error_code == ErrorCode.INVALID_INPUT

    # Collapsed fall-back window (wall 01:30 -> 01:15 across fold boundary) -> 409 CONFLICT.
    with pytest.raises(AppError) as coll:
        ss.plan_reschedule_slots(
            [_slot_row("c", "2026-11-01T07:30:00Z", "2026-11-01T08:15:00Z")],
            old_start_at="2026-11-01T06:00:00Z",
            old_end_at="2026-11-01T10:00:00Z",
            new_start_at="2026-11-03T14:00:00Z",
            new_end_at="2026-11-03T20:00:00Z",
            tz_name=TZ_DENVER,
        )
    assert coll.value.error_code == ErrorCode.CONFLICT
    assert coll.value.details["subcode"] == "SLOT_WINDOW_COLLAPSED"

    # Fold-separated non-overlapping UTC slots become wall-overlapping under fold=0 -> 409 CONFLICT.
    fold_a = _slot_row("a", "2026-11-01T07:00:00Z", "2026-11-01T07:30:00Z")  # local 01:00-01:30 fold0
    fold_b = _slot_row("b", "2026-11-01T08:10:00Z", "2026-11-01T08:40:00Z")  # local 01:10-01:40 fold1
    with pytest.raises(AppError) as overlap:
        ss.plan_reschedule_slots(
            [fold_a, fold_b],
            old_start_at="2026-11-01T06:00:00Z",
            old_end_at="2026-11-01T10:00:00Z",
            new_start_at="2026-11-02T07:00:00Z",
            new_end_at="2026-11-02T20:00:00Z",
            tz_name=TZ_DENVER,
        )
    assert overlap.value.error_code == ErrorCode.CONFLICT
    assert overlap.value.details["subcode"] == "SLOT_OVERLAP"

    # Two non-overlapping cross-day shifted slots pass intra-event overlap check.
    two_ok = ss.plan_reschedule_slots(
        [
            _slot_row("s1", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z"),
            _slot_row("s2", "2026-10-10T17:00:00Z", "2026-10-10T18:00:00Z"),
        ],
        old_start_at="2026-10-10T15:00:00Z",
        old_end_at="2026-10-10T20:00:00Z",
        new_start_at="2026-10-11T15:00:00Z",
        new_end_at="2026-10-11T20:00:00Z",
        tz_name=TZ_DENVER,
    )
    assert len(two_ok) == 2


def test_compute_net_prior_return_variance() -> None:
    finals = [
        {
            "sk": "FINAL#1",
            "returnLines": [
                {"productId": "P1", "expectedReturnQty": 10, "actualReturnQty": 8},
                {"productId": "P2", "expectedReturnQty": 5, "actualReturnQty": 5},
            ],
        },
        {
            "sk": "FINAL#2",
            "returnLines": [
                {"productId": "P1", "expectedReturnQty": 9, "actualReturnQty": 9},
                {"productId": "P3", "expectedReturnQty": 2, "actualReturnQty": 4},
            ],
        },
        {"sk": "FINAL#3"},
        {"returnLines": []},
    ]
    assert ss.compute_net_prior_return_variance(finals) == {"P1": -2, "P2": 0, "P3": 2}
    assert ss.compute_net_prior_return_variance([]) == {}


def test_validate_batch_work_entries() -> None:
    slots_by_id = {
        "SLOT#s1": {"startAt": "2026-10-10T15:00:00Z", "endAt": "2026-10-10T16:30:00Z"},
        "s2": {"startAt": "2026-10-10T16:30:00Z", "endAt": "2026-10-10T17:00:00Z"},
    }
    signups = {
        ("PROFILE#p1", "SLOT#s1"): {"status": "ACTIVE"},
        "PROFILE#p2#SLOT#s2": {"status": "ACTIVE"},
        ("PROFILE#p3", "SLOT#s1"): {"status": "CANCELLED"},
    }
    out = ss.validate_batch_work_entries(
        [
            {"profileId": "PROFILE#p1", "slotId": "s1", "actualMinutes": 90},
            {"scoutProfileId": "PROFILE#p2", "slotId": "SLOT#s2", "actualMinutes": 0},
        ],
        signups_by_key=signups,
        slots_by_id=slots_by_id,
    )
    assert out == (
        {"profileId": "PROFILE#p1", "slotId": "SLOT#s1", "actualMinutes": 90},
        {"profileId": "PROFILE#p2", "slotId": "SLOT#s2", "actualMinutes": 0},
    )
    # Default status ACTIVE when omitted; tuple key match works.
    assert ss.validate_batch_work_entries(
        [{"profileId": "PROFILE#p2", "slotId": "s2", "actualMinutes": 10}],
        signups_by_key={("PROFILE#p2", "SLOT#s2"): {"status": "ACTIVE"}},
        slots_by_id=slots_by_id,
    )
    assert ss.validate_batch_work_entries([], signups_by_key=signups, slots_by_id=slots_by_id) == ()

    bad_calls = [
        ("not-list", {}, {}),
        (b"bytes", {}, {}),
        ([1], {}, {}),  # non-mapping entry
    ]
    for entries, sg, sl in bad_calls:
        with pytest.raises(AppError):
            ss.validate_batch_work_entries(entries, signups_by_key=sg, slots_by_id=sl)

    for entries, sg, sl, code in [
        (
            [{"profileId": "PROFILE#p1", "slotId": "s1", "actualMinutes": 1}] * 2,
            signups,
            slots_by_id,
            ErrorCode.INVALID_INPUT,
        ),
        ([{"profileId": "P", "slotId": "nope", "actualMinutes": 1}], signups, slots_by_id, ErrorCode.INVALID_INPUT),
        ([{"profileId": "MISSING", "slotId": "s1", "actualMinutes": 1}], signups, slots_by_id, ErrorCode.CONFLICT),
        ([{"profileId": "PROFILE#p3", "slotId": "s1", "actualMinutes": 1}], signups, slots_by_id, ErrorCode.CONFLICT),
        (
            [{"profileId": "PROFILE#p1", "slotId": "s1", "actualMinutes": 91}],
            signups,
            slots_by_id,
            ErrorCode.INVALID_INPUT,
        ),
        (
            [{"profileId": "PROFILE#p1", "slotId": "s1", "actualMinutes": -1}],
            signups,
            slots_by_id,
            ErrorCode.INVALID_INPUT,
        ),
        (
            [{"profileId": "PROFILE#p1", "slotId": "s1", "actualMinutes": True}],
            signups,
            slots_by_id,
            ErrorCode.INVALID_INPUT,
        ),
        ([{"slotId": "s1", "actualMinutes": 10}], signups, slots_by_id, ErrorCode.INVALID_INPUT),  # no profile id
    ]:
        with pytest.raises(AppError) as exc:
            ss.validate_batch_work_entries(entries, signups_by_key=sg, slots_by_id=sl)
        assert exc.value.error_code == code

    with pytest.raises(AppError):
        ss.validate_batch_work_entries(
            [{"profileId": "PROFILE#p1", "slotId": "s1", "actualMinutes": 1}] * 2,
            signups_by_key=signups,
            slots_by_id=slots_by_id,
            max_entries=2,  # passes length check, fails duplicate check
        )
    for bad_max in (0, 99):
        with pytest.raises(AppError):
            ss.validate_batch_work_entries([], signups_by_key=signups, slots_by_id=slots_by_id, max_entries=bad_max)
    with pytest.raises(AppError):
        ss.validate_batch_work_entries([{}, {}], signups_by_key=signups, slots_by_id=slots_by_id, max_entries=1)
    # Inverted slot interval in slots_by_id fails interval validation.
    with pytest.raises(AppError):
        ss.validate_batch_work_entries(
            [{"profileId": "PROFILE#p1", "slotId": "s1", "actualMinutes": 1}],
            signups_by_key=signups,
            slots_by_id={"SLOT#s1": {"startAt": "2026-10-10T17:00:00Z", "endAt": "2026-10-10T16:00:00Z"}},
        )


def test_we_owe_normalization_and_plan_v2_and_plan_fulfill_compat() -> None:
    for raw, expected in (
        ("RESERVED_KERNEL", "RESERVED_KERNEL"),
        ("KERNEL_STOCK", "RESERVED_KERNEL"),
        ("COUNCIL_DIRECT", "COUNCIL_DIRECT"),
        ("EXTERNAL_COUNCIL", "COUNCIL_DIRECT"),
    ):
        assert ss.normalize_we_owe_fulfillment_source(raw) == expected
    for bad in ("SCOUT_CUSTODY", "", None, 123, ["KERNEL_STOCK"]):
        with pytest.raises(AppError) as exc:
            ss.normalize_we_owe_fulfillment_source(bad)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    ob = {"status": "OPEN", "fulfilledQty": 0, "cancelledQty": 0, "remainingQty": 4, "reservedQty": 2, "version": 1}
    v2_k = ss.plan_we_owe_fulfill_v2(ob, 1, "RESERVED_KERNEL")
    assert v2_k.source == "RESERVED_KERNEL" and v2_k.kernel_physical_delta == -1
    v2_c = ss.plan_we_owe_fulfill_v2(ob, 1, "COUNCIL_DIRECT")
    assert v2_c.source == "COUNCIL_DIRECT" and v2_c.kernel_physical_delta == 0
    assert ss.plan_we_owe_fulfill_v2(ob, 1, "KERNEL_STOCK").source == "RESERVED_KERNEL"
    # Legacy plan_we_owe_fulfill unchanged for Wave 1 callers.
    assert ss.plan_we_owe_fulfill(ob, 1, "KERNEL_STOCK").source == "KERNEL_STOCK"
    assert ss.plan_we_owe_fulfill(ob, 1, "EXTERNAL_COUNCIL").source == "EXTERNAL_COUNCIL"


def test_sale_revision_reason_and_default_sale_at() -> None:
    assert ss.validate_required_reason("  Typo fix ", label="Correction Reason") == "Typo fix"
    for bad in (None, "", "   ", "x" * 501, 42):
        with pytest.raises(AppError):
            ss.validate_required_reason(bad)

    sale = {
        "saleId": "SALE#1",
        "revision": 3,
        "saleAt": "2026-10-10T16:00:00Z",
        "totalCents": 5000,
        "paymentMethodSnapshot": {"methodCode": "builtin:cash"},
        "lineItems": [{"productId": "P1", "immediateQty": 2}],
        "buyerName": "Pat",
    }
    rev = ss.build_sale_revision_entry(
        sale, reason="  Qty fix ", edited_by="ACCOUNT#admin", edited_at="2026-10-10T17:00:00Z"
    )
    assert rev["revision"] == 3 and rev["reason"] == "Qty fix"
    assert rev["editedByAccountId"] == "ACCOUNT#admin" and rev["editedAt"] == "2026-10-10T17:00:00Z"
    rev["lineItems"][0]["immediateQty"] = 99
    assert sale["lineItems"][0]["immediateQty"] == 2
    rev_default = ss.build_sale_revision_entry(
        {"saleId": "SALE#2"}, reason="Void", edited_by="ACCOUNT#admin", edited_at="2026-10-10T17:00:00+00:00"
    )
    assert rev_default["revision"] == 1 and rev_default["editedAt"] == "2026-10-10T17:00:00Z"
    assert (
        ss.build_sale_revision_entry({"revision": 0}, reason="r", edited_by="A", edited_at="2026-10-10T17:00:00Z")[
            "revision"
        ]
        == 1
    )
    for bad_kwargs in (
        {"reason": "  ", "edited_by": "A", "edited_at": "2026-10-10T17:00:00Z"},
        {"reason": "ok", "edited_by": "", "edited_at": "2026-10-10T17:00:00Z"},
        {"reason": "ok", "edited_by": "A", "edited_at": "bad"},
    ):
        with pytest.raises(AppError):
            ss.build_sale_revision_entry(sale, **bad_kwargs)

    kw = {"event_start_at": "2026-10-10T15:00:00Z", "event_end_at": "2026-10-10T18:00:00Z"}
    assert ss.resolve_default_sale_at("2026-10-10T16:05:00-00:00", **kw, now_iso="2026-10-10T19:00:00Z") == (
        "2026-10-10T16:05:00Z"
    )
    assert ss.resolve_default_sale_at(
        "   ", **kw, now_iso="2026-10-10T19:00:00Z", existing_sale_at="2026-10-10T15:30:00Z"
    ) == ("2026-10-10T15:30:00Z")
    assert ss.resolve_default_sale_at(
        None, **kw, now_iso="2026-10-10T19:00:00Z", existing_sale_at="2026-10-10T15:30:00Z"
    ) == ("2026-10-10T15:30:00Z")
    # Clamps now to [startAt, endAt] on create when saleAt omitted.
    assert ss.resolve_default_sale_at(None, **kw, now_iso="2026-10-10T14:00:00Z") == "2026-10-10T15:00:00Z"
    assert ss.resolve_default_sale_at(None, **kw, now_iso="2026-10-10T19:00:00Z") == "2026-10-10T18:00:00Z"
    assert ss.resolve_default_sale_at(None, **kw, now_iso="2026-10-10T16:30:00Z") == "2026-10-10T16:30:00Z"


def test_validate_return_line_variance_reasons_and_rounding_draft() -> None:
    out = ss.validate_return_line_variance_reasons(
        [
            {"productId": "P1", "expectedReturnQty": 5, "actualReturnQty": 5},
            {"productId": "P2", "expectedReturnQty": 5, "actualReturnQty": 5, "varianceReason": " ok "},
            {"productId": "P3", "expectedReturnQty": 5, "actualReturnQty": 4, "varianceReason": " damaged "},
        ]
    )
    assert [r["varianceReason"] for r in out] == [None, "ok", "damaged"]

    for bad in (
        "not-list",
        b"bad",
        ["not-mapping"],
        [{"expectedReturnQty": 5, "actualReturnQty": 4}],
        [{"expectedReturnQty": 5, "actualReturnQty": 4, "varianceReason": "  "}],
        [{"expectedReturnQty": 5, "actualReturnQty": 4, "varianceReason": None}],
        [{"expectedReturnQty": 5, "actualReturnQty": 5, "varianceReason": "x" * 501}],
    ):
        with pytest.raises(AppError) as exc:
            ss.validate_return_line_variance_reasons(bad)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    eligible = ("PROFILE#a", "PROFILE#b")
    assert ss.validate_rounding_draft_strict(None, eligible_scouts=eligible, unassigned_cents=0) == {}
    assert ss.validate_rounding_draft_strict(
        {"PROFILE#a": 2, "PROFILE#b": 0}, eligible_scouts=eligible, unassigned_cents=2
    ) == {"PROFILE#a": 2, "PROFILE#b": 0}
    with pytest.raises(AppError):
        ss.validate_rounding_draft_strict("bad", eligible_scouts=eligible, unassigned_cents=2)
    with pytest.raises(AppError):
        ss.validate_rounding_draft_strict({}, eligible_scouts=eligible, unassigned_cents=-1)
    with pytest.raises(AppError) as ineligible_exc:
        ss.validate_rounding_draft_strict({"PROFILE#c": 0}, eligible_scouts=eligible, unassigned_cents=2)
    assert ineligible_exc.value.error_code == ErrorCode.INVALID_INPUT
    for bad_cents in (-1, True, 1.5):
        with pytest.raises(AppError):
            ss.validate_rounding_draft_strict({"PROFILE#a": bad_cents}, eligible_scouts=eligible, unassigned_cents=5)
    with pytest.raises(AppError) as over_sum:
        ss.validate_rounding_draft_strict({"PROFILE#a": 2}, eligible_scouts=eligible, unassigned_cents=1)
    assert over_sum.value.error_code == ErrorCode.CONFLICT
    assert over_sum.value.details == {"subcode": "UNASSIGNED_ROUNDING_CENTS", "unassignedCents": 1}
