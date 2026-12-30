from __future__ import annotations

import ast
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from src.domain import inventory as inv
from src.utils.errors import AppError, ErrorCode

REPO_ROOT = Path(__file__).resolve().parents[2]
INVENTORY_PATH = REPO_ROOT / "src" / "domain" / "inventory.py"


def test_filter_later_open_allocations() -> None:
    allocations = [
        inv.AllocationWindow("EVENT#earlier", "PRODUCT#p1", "2026-10-09T15:00:00Z", "2026-10-09T17:00:00Z", 5),
        inv.AllocationWindow("EVENT#equal", "PRODUCT#p1", "2026-10-10T15:00:00Z", "2026-10-10T17:00:00Z", 3),
        inv.AllocationWindow("EVENT#later", "PRODUCT#p1", "2026-10-10T17:00:00Z", "2026-10-10T19:00:00Z", 2),
        inv.AllocationWindow(
            "EVENT#tz-equal", "PRODUCT#p1", "2026-10-10T09:00:00-06:00", "2026-10-10T12:00:00-06:00", 1
        ),
    ]
    kept = inv.filter_later_open_allocations(allocations, finalized_start_at="2026-10-10T15:00:00Z")
    assert [w.show_and_sell_id for w in kept] == ["EVENT#equal", "EVENT#later", "EVENT#tz-equal"]
    assert inv.filter_later_open_allocations([], finalized_start_at="2026-10-10T15:00:00Z") == []


def test_inventory_module_has_zero_boto_imports_and_constants() -> None:
    tree = ast.parse(INVENTORY_PATH.read_text(encoding="utf-8"), filename=str(INVENTORY_PATH))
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
            (
                "import sys; import src.domain.inventory; "
                "assert 'boto3' not in sys.modules and 'botocore' not in sys.modules"
            ),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    assert inv.MAX_REASON_LENGTH == 500
    assert inv.MAX_MOVEMENT_QTY == 1_000_000
    assert inv.MAX_COUNCIL_ON_ORDER_QTY == 1_000_000
    assert inv.MAX_IDEMPOTENCY_KEY_LENGTH == 128
    assert inv.MAX_CUSTODY_RETURN_BATCH_ITEMS == 29
    assert inv.FULFILLMENT_SOURCES == frozenset({"KERNEL_STOCK", "SCOUT_CUSTODY", "COUNCIL_DIRECT", "EXTERNAL_COUNCIL"})
    assert inv.MANUAL_FULFILLMENT_SOURCES == frozenset({"KERNEL_STOCK", "COUNCIL_DIRECT"})
    assert inv.MOVEMENT_TYPES == frozenset(
        {
            "RECEIPT",
            "ADJUSTMENT",
            "COUNCIL_ON_ORDER_UPDATED",
            "COUNCIL_ON_ORDER_ADJUSTMENT",
            "CUSTODY_ISSUE",
            "CUSTODY_RETURN",
            "SCOUT_CUSTODY_ORDER_FULFILLMENT",
            "ORDER_FULFILLMENT_KERNEL_STOCK",
            "ORDER_FULFILLMENT_SCOUT_CUSTODY",
            "ORDER_FULFILLMENT_COUNCIL_DIRECT",
            "ORDER_FULFILLMENT_EXTERNAL_COUNCIL",
            "ORDER_FULFILLMENT_REVERSAL",
            "EVENT_ASSIGN",
            "EVENT_RELEASE",
            "EVENT_RETURN_VARIANCE",
            "EVENT_ALLOCATION_RELEASE",
            "EVENT_AUTO_REDUCE",
            "SHOW_AND_SELL_FINALIZATION_VARIANCE",
            "SHOW_AND_SELL_SALE",
            "SHOW_AND_SELL_SALE_CORRECTION",
            "SHOW_AND_SELL_SALE_VOID",
            "WE_OWE_RESERVE",
            "WE_OWE_RELEASE",
            "WE_OWE_FULFILLMENT",
            "WE_OWE_EXTERNAL_FULFILLMENT",
            "WE_OWE_CANCEL",
        }
    )


def test_compute_product_position_defaults_and_ss_sm_10_oracles() -> None:
    default_pos = inv.compute_product_position(
        product_id="PRODUCT#butter",
        product_name="Butter",
        price_cents=2000,
    )
    assert default_pos.to_dict() == {
        "productId": "PRODUCT#butter",
        "productName": "Butter",
        "priceCents": 2000,
        "kernelPhysicalQty": 0,
        "soldInPossessionQty": 0,
        "councilOnOrderQty": 0,
        "version": 0,
        "sellableKernelQty": 0,
        "assignedOpenQty": 0,
        "unassignedKernelQty": 0,
        "assignmentOverageQty": 0,
        "withScoutQty": 0,
        "totalUnitOwnedUndeliveredQty": 0,
        "unfulfilledIndividualOrderQty": 0,
        "openWeOweRemainingQty": 0,
        "openWeOweReservedQty": 0,
        "actualCouncilDemandQty": 0,
        "physicalStockCouncilNeed": 0,
        "afterAssignmentsCouncilNeed": 0,
    }

    initial = inv.compute_product_position(
        product_id="PRODUCT#butter",
        product_name="Butter",
        price_cents=2000,
        balance=inv.ProductBalance("PRODUCT#butter", kernel_physical_qty=6, council_on_order_qty=3, version=2),
        assigned_open_qty=4,
        with_scout_qty=2,
        unfulfilled_individual_order_qty=10,
    )
    assert initial.sellable_kernel_qty == 6
    assert initial.unassigned_kernel_qty == 2
    assert initial.assignment_overage_qty == 0
    assert initial.total_unit_owned_undelivered_qty == 8
    assert initial.actual_council_demand_qty == 10
    assert initial.physical_stock_council_need == 4
    assert initial.after_assignments_council_need == 8

    after_kernel = inv.compute_product_position(
        product_id="PRODUCT#butter",
        product_name="Butter",
        price_cents=2000,
        balance=inv.ProductBalance("PRODUCT#butter", kernel_physical_qty=5, council_on_order_qty=99, version=3),
        assigned_open_qty=4,
        with_scout_qty=50,
        unfulfilled_individual_order_qty=9,
    )
    assert after_kernel.physical_stock_council_need == 4
    assert after_kernel.after_assignments_council_need == 8

    after_external = inv.compute_product_position(
        product_id="PRODUCT#butter",
        product_name="Butter",
        price_cents=2000,
        balance=inv.ProductBalance("PRODUCT#butter", kernel_physical_qty=5, council_on_order_qty=3, version=4),
        assigned_open_qty=4,
        with_scout_qty=2,
        unfulfilled_individual_order_qty=8,
    )
    assert after_external.physical_stock_council_need == 3
    assert after_external.after_assignments_council_need == 7

    with_we_owe = inv.compute_product_position(
        product_id="PRODUCT#choc",
        product_name="Chocolate",
        price_cents=2500,
        balance=inv.ProductBalance("PRODUCT#choc", kernel_physical_qty=2, sold_in_possession_qty=3, version=1),
        assigned_open_qty=2,
        unfulfilled_individual_order_qty=1,
        open_we_owe_remaining_qty=2,
        open_we_owe_reserved_qty=5,
    )
    assert with_we_owe.sellable_kernel_qty == -1
    assert with_we_owe.unassigned_kernel_qty == 0
    assert with_we_owe.assignment_overage_qty == 3
    assert with_we_owe.actual_council_demand_qty == 1
    assert with_we_owe.physical_stock_council_need == 2
    assert with_we_owe.after_assignments_council_need == 1


def test_evaluate_allocation_windows_ss_sm_05_and_boundaries() -> None:
    morning = inv.AllocationWindow("EVENT#m", "PRODUCT#c", "2026-10-10T09:00:00-06:00", "2026-10-10T12:00:00-06:00", 3)
    afternoon = inv.AllocationWindow("EVENT#a", "PRODUCT#c", "2026-10-10T19:00:00Z", "2026-10-10T22:00:00Z", 3)
    other_product = inv.AllocationWindow("EVENT#other", "PRODUCT#b", "2026-10-10T15:00:00Z", "2026-10-10T18:00:00Z", 99)
    same_event_old = inv.AllocationWindow("EVENT#a", "PRODUCT#c", "2026-10-10T19:00:00Z", "2026-10-10T22:00:00Z", 10)

    seq_res = inv.evaluate_allocation_windows(4, [morning, other_product, same_event_old], afternoon)
    assert seq_res == inv.AllocationCheckResult(
        concurrent_peak_qty=3,
        sequential_total_qty=6,
        exceeds_concurrent=False,
        sequential_warning_qty=2,
    )

    overlap = inv.AllocationWindow("EVENT#o", "PRODUCT#c", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z", 3)
    overlap_res = inv.evaluate_allocation_windows(4, [morning, afternoon], overlap)
    assert overlap_res == inv.AllocationCheckResult(
        concurrent_peak_qty=6,
        sequential_total_qty=9,
        exceeds_concurrent=True,
        sequential_warning_qty=5,
    )

    adjacent = inv.AllocationWindow("EVENT#adj", "PRODUCT#c", "2026-10-10T18:00:00", "2026-10-10T19:00:00", 1)
    adj_res = inv.evaluate_allocation_windows(4, [morning, afternoon], adjacent)
    assert adj_res == inv.AllocationCheckResult(
        concurrent_peak_qty=3,
        sequential_total_qty=7,
        exceeds_concurrent=False,
        sequential_warning_qty=3,
    )

    zero_win = inv.AllocationWindow("EVENT#z", "PRODUCT#c", "2026-10-10T15:00:00Z", "2026-10-10T18:00:00Z", 0)
    zero_res = inv.evaluate_allocation_windows(-5, [], zero_win)
    assert zero_res == inv.AllocationCheckResult(
        concurrent_peak_qty=0,
        sequential_total_qty=0,
        exceeds_concurrent=False,
        sequential_warning_qty=0,
    )

    for bad_window in (
        inv.AllocationWindow("EVENT#1", "PRODUCT#c", "not-a-date", "2026-10-10T18:00:00Z", 1),
        inv.AllocationWindow("EVENT#1", "PRODUCT#c", 123, "2026-10-10T18:00:00Z", 1),  # type: ignore[arg-type]
        inv.AllocationWindow("EVENT#1", "PRODUCT#c", "2026-10-10T18:00:00Z", "2026-10-10T18:00:00Z", 1),
        inv.AllocationWindow("EVENT#1", "PRODUCT#c", "2026-10-10T19:00:00Z", "2026-10-10T18:00:00Z", 1),
        inv.AllocationWindow("EVENT#1", "PRODUCT#c", "2026-10-10T15:00:00Z", "2026-10-10T18:00:00Z", -1),
        inv.AllocationWindow("EVENT#1", "PRODUCT#c", "2026-10-10T15:00:00Z", "2026-10-10T18:00:00Z", True),
    ):
        with pytest.raises(AppError) as exc:
            inv.evaluate_allocation_windows(4, [], bad_window)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT


def test_plan_allocation_auto_reduction(monkeypatch: pytest.MonkeyPatch) -> None:
    w_zero = inv.AllocationWindow("EVENT#0", "PRODUCT#c", "2026-10-10T08:00:00Z", "2026-10-10T09:00:00Z", 0)
    w_early = inv.AllocationWindow("EVENT#1", "PRODUCT#c", "2026-10-10T10:00:00Z", "2026-10-10T12:00:00Z", 2)
    w_adj = inv.AllocationWindow("EVENT#2", "PRODUCT#c", "2026-10-10T12:00:00Z", "2026-10-10T14:00:00Z", 3)
    w_later = inv.AllocationWindow("EVENT#3", "PRODUCT#c", "2026-10-10T15:00:00Z", "2026-10-10T17:00:00Z", 4)

    # Empty input and sequential/adjacent windows summing above stock short-circuit in O(n log n).
    orig_reduce = inv._reduce_sorted_allocations
    monkeypatch.setattr(
        inv,
        "_reduce_sorted_allocations",
        lambda *_args: (_ for _ in ()).throw(AssertionError("should short-circuit when peak <= available")),
    )
    assert inv.plan_allocation_auto_reduction(5, []) == ()
    assert inv.plan_allocation_auto_reduction(4, [w_zero, w_early, w_adj, w_later]) == ()
    monkeypatch.setattr(inv, "_reduce_sorted_allocations", orig_reduce)

    # Expired accepted intervals (a_end <= w_start) are pruned before clipping later overlapping windows.
    from datetime import UTC, datetime

    pruned = inv._prune_expired_accepted(
        [
            (datetime(2026, 10, 10, 8, 0, tzinfo=UTC), datetime(2026, 10, 10, 10, 0, tzinfo=UTC), 2),
            (datetime(2026, 10, 10, 9, 0, tzinfo=UTC), datetime(2026, 10, 10, 11, 0, tzinfo=UTC), 1),
        ],
        datetime(2026, 10, 10, 10, 0, tzinfo=UTC),
    )
    assert pruned == [(datetime(2026, 10, 10, 9, 0, tzinfo=UTC), datetime(2026, 10, 10, 11, 0, tzinfo=UTC), 1)]

    # Single window exceeding stock is clamped directly.
    assert inv.plan_allocation_auto_reduction(2, [w_adj]) == (inv.AutoReductionStep("EVENT#2", "PRODUCT#c", 3, 2, 1),)

    # Ascending (start_dt, end_dt, show_and_sell_id) order preserves earlier window and tie-breaks cleanly.
    tie_b = inv.AllocationWindow("EVENT#b", "PRODUCT#c", "2026-10-10T13:00:00Z", "2026-10-10T16:00:00Z", 2)
    tie_a = inv.AllocationWindow("EVENT#a", "PRODUCT#c", "2026-10-10T13:00:00Z", "2026-10-10T16:00:00Z", 3)
    shorter = inv.AllocationWindow("EVENT#z", "PRODUCT#c", "2026-10-10T13:00:00Z", "2026-10-10T15:00:00Z", 2)
    assert inv.plan_allocation_auto_reduction(4, [tie_b, tie_a, shorter]) == (
        inv.AutoReductionStep("EVENT#a", "PRODUCT#c", 3, 2, 1),
        inv.AutoReductionStep("EVENT#b", "PRODUCT#c", 2, 0, 2),
    )

    # Reduced-to-zero overlapping window does not block a later non-overlapping window.
    blocked_mid = inv.AllocationWindow("EVENT#mid", "PRODUCT#c", "2026-10-10T10:30:00Z", "2026-10-10T11:30:00Z", 3)
    w_adj_fits = inv.AllocationWindow("EVENT#2", "PRODUCT#c", "2026-10-10T12:00:00Z", "2026-10-10T14:00:00Z", 2)
    assert inv.plan_allocation_auto_reduction(2, [w_early, blocked_mid, w_adj_fits]) == (
        inv.AutoReductionStep("EVENT#mid", "PRODUCT#c", 3, 0, 3),
    )

    # Mid-interval sub-window overlap raises peak inside [w_start, w_end) beyond the value at w_start.
    sub_peak = inv._clipped_peak_on_window(
        [
            (datetime(2026, 10, 10, 10, 0, tzinfo=UTC), datetime(2026, 10, 10, 11, 0, tzinfo=UTC), 1),
            (datetime(2026, 10, 10, 11, 0, tzinfo=UTC), datetime(2026, 10, 10, 12, 0, tzinfo=UTC), 4),
            (datetime(2026, 10, 10, 13, 0, tzinfo=UTC), datetime(2026, 10, 10, 14, 0, tzinfo=UTC), 9),
        ],
        datetime(2026, 10, 10, 10, 0, tzinfo=UTC),
        datetime(2026, 10, 10, 12, 30, tzinfo=UTC),
    )
    assert sub_peak == 4

    outer = inv.AllocationWindow("EVENT#outer", "PRODUCT#c", "2026-10-10T10:00:00Z", "2026-10-10T14:00:00Z", 1)
    inner = inv.AllocationWindow("EVENT#inner", "PRODUCT#c", "2026-10-10T10:00:00Z", "2026-10-10T11:00:00Z", 2)
    late_sub = inv.AllocationWindow("EVENT#late", "PRODUCT#c", "2026-10-10T11:00:00Z", "2026-10-10T13:00:00Z", 2)
    wide_later = inv.AllocationWindow("EVENT#wide", "PRODUCT#c", "2026-10-10T10:30:00Z", "2026-10-10T13:30:00Z", 3)
    assert inv.plan_allocation_auto_reduction(5, [wide_later, late_sub, outer, inner]) == (
        inv.AutoReductionStep("EVENT#wide", "PRODUCT#c", 3, 2, 1),
    )

    # Negative sellable stock clamps to 0 and reduces all positive windows in ascending start order.
    assert inv.plan_allocation_auto_reduction(-2, [w_adj, w_early]) == (
        inv.AutoReductionStep("EVENT#1", "PRODUCT#c", 2, 0, 2),
        inv.AutoReductionStep("EVENT#2", "PRODUCT#c", 3, 0, 3),
    )

    # Mixed productIds are rejected even when the second product has remaining_qty == 0.
    other_zero = inv.AllocationWindow("EVENT#o", "PRODUCT#b", "2026-10-10T08:00:00Z", "2026-10-10T09:00:00Z", 0)
    with pytest.raises(AppError) as exc_info:
        inv.plan_allocation_auto_reduction(10, [w_early, other_zero])
    assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
    assert exc_info.value.message == "All allocations must belong to the same productId"


def test_inventory_validators() -> None:
    assert inv.validate_positive_qty(1) == 1
    assert inv.validate_positive_qty(inv.MAX_MOVEMENT_QTY) == inv.MAX_MOVEMENT_QTY
    for bad_pos in (0, -1, inv.MAX_MOVEMENT_QTY + 1, True, False, 1.0, "1", None, Decimal("1")):
        with pytest.raises(AppError) as exc:
            inv.validate_positive_qty(bad_pos)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    assert inv.validate_non_zero_delta(5) == 5
    assert inv.validate_non_zero_delta(-inv.MAX_MOVEMENT_QTY) == -inv.MAX_MOVEMENT_QTY
    for bad_delta in (0, inv.MAX_MOVEMENT_QTY + 1, -inv.MAX_MOVEMENT_QTY - 1, True, 1.5, "5"):
        with pytest.raises(AppError) as exc:
            inv.validate_non_zero_delta(bad_delta)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    assert inv.validate_non_negative_qty(0) == 0
    assert inv.validate_non_negative_qty(inv.MAX_COUNCIL_ON_ORDER_QTY) == inv.MAX_COUNCIL_ON_ORDER_QTY
    for bad_non_neg in (-1, inv.MAX_COUNCIL_ON_ORDER_QTY + 1, False, 0.0, "0"):
        with pytest.raises(AppError) as exc:
            inv.validate_non_negative_qty(bad_non_neg)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    assert inv.validate_reason(None, required=False) == ""
    assert inv.validate_reason("   ", required=False) == ""
    assert inv.validate_reason("  Volunteer gift  ", required=True) == "Volunteer gift"
    assert len(inv.validate_reason("x" * inv.MAX_REASON_LENGTH, required=True)) == inv.MAX_REASON_LENGTH
    for bad_reason, req in (
        (None, True),
        ("   ", True),
        (123, False),
        ("bad\nreason", False),
        ("bad\treason", False),
        ("bad\x00reason", False),
        ("bad\x7f reason", False),
        ("x" * (inv.MAX_REASON_LENGTH + 1), True),
    ):
        with pytest.raises(AppError) as exc:
            inv.validate_reason(bad_reason, required=req)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    for src in ("KERNEL_STOCK", "SCOUT_CUSTODY", "EXTERNAL_COUNCIL"):
        assert inv.validate_fulfillment_source(src) == src
    for bad_src in (None, 123, "kernel_stock", "OTHER"):
        with pytest.raises(AppError) as exc:
            inv.validate_fulfillment_source(bad_src)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    assert inv.validate_optional_idempotency_key(None) is None
    assert inv.validate_optional_idempotency_key("  idem-1  ") == "idem-1"
    for bad_key in (
        123,
        "",
        "   ",
        "bad\x00key",
        "bad#key",
        "bad/key",
        "bad\\key",
        "k" * (inv.MAX_IDEMPOTENCY_KEY_LENGTH + 1),
    ):
        with pytest.raises(AppError) as exc:
            inv.validate_optional_idempotency_key(bad_key)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT

    assert inv.validate_expected_version(None, default=0) == 0
    assert inv.validate_expected_version(0) == 0
    assert inv.validate_expected_version(7) == 7
    for bad_ver in (None, -1, True, False, 1.0, "1"):
        with pytest.raises(AppError) as exc:
            inv.validate_expected_version(bad_ver)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
    bad_any: Any = "bad"
    with pytest.raises(AppError) as exc:
        inv.validate_expected_version(bad_any, default=0)
    assert exc.value.error_code == ErrorCode.INVALID_INPUT


def test_validate_manual_fulfillment_source() -> None:
    assert inv.validate_manual_fulfillment_source("KERNEL_STOCK") == "KERNEL_STOCK"
    assert inv.validate_manual_fulfillment_source("COUNCIL_DIRECT") == "COUNCIL_DIRECT"
    assert inv.validate_manual_fulfillment_source("EXTERNAL_COUNCIL") == "COUNCIL_DIRECT"
    for bad in ("SCOUT_CUSTODY", "", "OTHER", None, 123, True, ["KERNEL_STOCK"]):
        with pytest.raises(AppError) as exc:
            inv.validate_manual_fulfillment_source(bad)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT


@pytest.mark.parametrize(
    ("movement_type", "quantity_delta", "source", "expected"),
    [
        ("RECEIPT", 5, None, (5, 0, 0, 0)),
        ("ADJUSTMENT", -5, None, (-5, 0, 0, 0)),
        ("ORDER_FULFILLMENT_KERNEL_STOCK", -5, None, (-5, 0, 0, 0)),
        ("SHOW_AND_SELL_SALE", -5, None, (-5, 0, 0, 0)),
        ("SHOW_AND_SELL_SALE_CORRECTION", 5, None, (5, 0, 0, 0)),
        ("SHOW_AND_SELL_SALE_VOID", 5, None, (5, 0, 0, 0)),
        ("SHOW_AND_SELL_FINALIZATION_VARIANCE", -5, None, (-5, 0, 0, 0)),
        ("WE_OWE_FULFILLMENT", -5, None, (-5, 0, 0, 0)),
        ("COUNCIL_ON_ORDER_UPDATED", 5, None, (0, 0, 5, 0)),
        ("COUNCIL_ON_ORDER_ADJUSTMENT", -5, None, (0, 0, -5, 0)),
        ("CUSTODY_ISSUE", 5, None, (5, 0, 0, -5)),
        ("CUSTODY_RETURN", -4, None, (-4, 0, 0, 4)),
        ("SCOUT_CUSTODY_ORDER_FULFILLMENT", 5, None, (0, 0, 0, 5)),
        ("ORDER_FULFILLMENT_SCOUT_CUSTODY", -5, None, (0, 0, 0, -5)),
        ("ORDER_FULFILLMENT_REVERSAL", -5, "KERNEL_STOCK", (-5, 0, 0, 0)),
        ("ORDER_FULFILLMENT_REVERSAL", -5, "SCOUT_CUSTODY", (0, 0, 0, -5)),
        ("ORDER_FULFILLMENT_REVERSAL", 5, "COUNCIL_DIRECT", (0, 0, 0, 0)),
        ("ORDER_FULFILLMENT_REVERSAL", 5, None, (0, 0, 0, 0)),
        ("WE_OWE_RESERVE", 5, None, (0, -5, 0, 0)),
        ("WE_OWE_RELEASE", -3, None, (0, 3, 0, 0)),
        ("ORDER_FULFILLMENT_COUNCIL_DIRECT", 5, None, (0, 0, 0, 0)),
        ("ORDER_FULFILLMENT_EXTERNAL_COUNCIL", 5, None, (0, 0, 0, 0)),
        ("WE_OWE_EXTERNAL_FULFILLMENT", 5, None, (0, 0, 0, 0)),
        ("WE_OWE_CANCEL", 5, None, (0, 0, 0, 0)),
        ("EVENT_ASSIGN", 5, None, (0, 0, 0, 0)),
        ("EVENT_RELEASE", -5, None, (0, 0, 0, 0)),
        ("EVENT_RETURN_VARIANCE", -2, None, (-2, 0, 0, 0)),
        ("EVENT_ALLOCATION_RELEASE", 5, None, (0, 0, 0, 0)),
        ("EVENT_AUTO_REDUCE", 5, None, (0, 0, 0, 0)),
        ("UNKNOWN_TYPE", 5, None, (0, 0, 0, 0)),
    ],
)
def test_derive_movement_bucket_deltas(
    movement_type: str, quantity_delta: int, source: str | None, expected: tuple[int, int, int, int]
) -> None:
    if movement_type != "UNKNOWN_TYPE":
        assert movement_type in inv.MOVEMENT_TYPES
    assert inv.derive_movement_bucket_deltas(movement_type, quantity_delta, source=source) == expected


def test_format_movement_deltas() -> None:
    assert inv.format_movement_deltas(0, 0, 0, 0) == "No stock changes"
    assert inv.format_movement_deltas(-4, 0, 0, 4) == "Physical -4, Custody +4"
    assert inv.format_movement_deltas(0, 0, 12, 0) == "On Order +12"
    assert inv.format_movement_deltas(0, 1, 0, 0) == "In Possession +1"
    assert inv.format_movement_deltas(1, -2, 3, -4) == ("Physical +1, In Possession -2, On Order +3, Custody -4")
