"""Exhaustive unit tests for the pure inventory domain rules (``src.domain.inventory``).

No boto3 and no moto here on purpose: the module under test is pure Python,
so every rule is exercised directly -- happy paths, refusals, boundary
values, and the exact error codes the handlers surface. Branch coverage is
pinned to 100% by construction: every refuse/accept arc of every rule has a
test here.
"""

import base64
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import pytest

from src.domain import inventory
from src.utils.errors import AppError, ErrorCode

UC_ID = "11111111-2222-3333-4444-555555555555"
ACTOR = "ACCOUNT#actor-1"
NOW_ISO = "2026-01-15T10:30:00Z"


def _expect_app_error(error_code: str, call: Callable[[], Any]) -> AppError:
    """Run ``call()`` and assert it raises an AppError carrying ``error_code``."""
    with pytest.raises(AppError) as raised:
        call()
    assert raised.value.error_code == error_code
    return raised.value


def _position(**overrides: Any) -> dict[str, Any]:
    """A baseline position input; ``overrides`` replace individual fields."""
    base: dict[str, Any] = {
        "product_id": "P1",
        "product_name": "Kernels",
        "kernel_physical_qty": 10,
        "sold_in_possession_qty": 3,
        "council_on_order_qty": 2,
        "assigned_open_qty": 4,
        "with_scout_qty": 5,
        "unfulfilled_individual_qty": 6,
        "uncovered_we_owe_qty": 7,
        "version": 3,
        "updated_at": NOW_ISO,
    }
    base.update(overrides)
    return inventory.compute_inventory_position(**base)


class TestConstants:
    def test_receipt_and_reason_guard_rails(self) -> None:
        assert inventory.MAX_RECEIPT_QTY == 100_000
        assert inventory.MAX_REASON_LENGTH == 300
        assert inventory.MAX_RETURN_PRODUCTS == 29
        assert inventory.MAX_RECEIPT_PRODUCTS == 45
        assert inventory.MAX_ISSUE_PRODUCTS == 29

    def test_paging_guard_rails(self) -> None:
        assert inventory.DEFAULT_PAGE_LIMIT == 50
        assert inventory.MAX_PAGE_LIMIT == 100

    def test_movement_range_guard_rail(self) -> None:
        assert inventory.MAX_MOVEMENT_RANGE_DAYS == 366

    def test_fulfillment_sources_exclude_scout_custody(self) -> None:
        assert inventory.VALID_FULFILLMENT_SOURCES == frozenset({"KERNEL_STOCK", "COUNCIL_DIRECT"})
        assert "SCOUT_CUSTODY" not in inventory.VALID_FULFILLMENT_SOURCES

    def test_movement_type_vocabulary_is_the_full_schema_enum(self) -> None:
        assert inventory.VALID_MOVEMENT_TYPES == frozenset(
            {
                "RECEIPT",
                "ADJUSTMENT",
                "COUNCIL_ON_ORDER_ADJUSTMENT",
                "SCOUT_ISSUE",
                "SCOUT_RETURN",
                "ORDER_CUSTODY_FULFILLMENT",
                "ORDER_KERNEL_FULFILLMENT",
                "ORDER_COUNCIL_FULFILLMENT",
                "ORDER_FULFILLMENT_REVERSAL",
                "EVENT_ASSIGN",
                "EVENT_RELEASE",
                "EVENT_AUTO_REDUCE",
                "EVENT_SALE",
                "EVENT_SALE_CORRECTION",
                "EVENT_SALE_VOID",
                "EVENT_RETURN_VARIANCE",
                "WE_OWE_RESERVE",
                "WE_OWE_RELEASE",
                "WE_OWE_FULFILL",
            }
        )
        assert len(inventory.VALID_MOVEMENT_TYPES) == 19


class TestLedgerPk:
    def test_prefixes_a_bare_id(self) -> None:
        assert inventory.ledger_pk(UC_ID) == f"UC#{UC_ID}"

    def test_keeps_an_already_prefixed_id(self) -> None:
        assert inventory.ledger_pk(f"UC#{UC_ID}") == f"UC#{UC_ID}"

    def test_strips_surrounding_whitespace(self) -> None:
        assert inventory.ledger_pk(f"  {UC_ID}  ") == f"UC#{UC_ID}"
        assert inventory.ledger_pk(f" UC#{UC_ID} ") == f"UC#{UC_ID}"

    def test_rejects_blank(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.ledger_pk(""))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.ledger_pk("   \t "))


class TestCanonicalUtcIso:
    def test_naive_datetime_is_treated_as_utc(self) -> None:
        assert inventory.canonical_utc_iso(datetime(2026, 1, 15, 10, 30)) == "2026-01-15T10:30:00.000000Z"

    def test_aware_datetime_converts_to_utc(self) -> None:
        moment = datetime(2026, 1, 15, 10, 30, tzinfo=timezone(timedelta(hours=5)))
        assert inventory.canonical_utc_iso(moment) == "2026-01-15T05:30:00.000000Z"

    def test_utc_datetime_passes_through(self) -> None:
        moment = datetime(2026, 1, 15, 10, 30, tzinfo=timezone.utc)
        assert inventory.canonical_utc_iso(moment) == "2026-01-15T10:30:00.000000Z"

    def test_iso_string_with_z_suffix(self) -> None:
        assert inventory.canonical_utc_iso("2026-01-15T10:30:00Z") == "2026-01-15T10:30:00.000000Z"

    def test_iso_string_with_offset_converts(self) -> None:
        assert inventory.canonical_utc_iso("2026-01-15T10:30:00+05:00") == "2026-01-15T05:30:00.000000Z"

    def test_naive_iso_string_is_treated_as_utc(self) -> None:
        assert inventory.canonical_utc_iso("2026-01-15T10:30:00") == "2026-01-15T10:30:00.000000Z"

    def test_string_with_microseconds_and_whitespace(self) -> None:
        assert inventory.canonical_utc_iso(" 2026-01-15T10:30:00.123456Z ") == "2026-01-15T10:30:00.123456Z"

    def test_rejects_unparseable_strings(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.canonical_utc_iso("not-a-date"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.canonical_utc_iso(""))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.canonical_utc_iso("2026-13-45T99:99:99"))

    def test_rejects_other_types(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.canonical_utc_iso(123))  # type: ignore[arg-type]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.canonical_utc_iso(None))  # type: ignore[arg-type]


class TestComputeInventoryPosition:
    def test_derives_every_quantity(self) -> None:
        position = _position()
        assert position["sellableKernelQty"] == 7  # 10 physical - 3 sold-in-possession
        assert position["unassignedKernelQty"] == 3  # 7 sellable - 4 assigned
        assert position["assignmentOverageQty"] == 0
        assert position["totalUnitOwnedUndeliveredQty"] == 15  # 10 + 5 with scout
        assert position["actualCouncilDemandQty"] == 13  # 6 + 7
        assert position["physicalStockCouncilNeed"] == 6  # 13 demand - 7 sellable
        assert position["afterAssignmentsCouncilNeed"] == 10  # 13 demand - 3 unassigned
        assert position["version"] == 3
        assert position["updatedAt"] == NOW_ISO
        assert position["productId"] == "P1"
        assert position["productName"] == "Kernels"

    def test_assignments_beyond_sellable_report_an_overage(self) -> None:
        position = _position(assigned_open_qty=12, kernel_physical_qty=10, sold_in_possession_qty=0)
        assert position["sellableKernelQty"] == 10
        assert position["unassignedKernelQty"] == 0
        assert position["assignmentOverageQty"] == 2  # 12 assigned - 10 sellable

    def test_over_reserved_balance_clamps_at_zero(self) -> None:
        position = _position(kernel_physical_qty=2, sold_in_possession_qty=5, assigned_open_qty=0)
        assert position["sellableKernelQty"] == -3
        assert position["unassignedKernelQty"] == 0
        assert position["assignmentOverageQty"] == 3  # 0 assigned - (-3) sellable

    def test_demand_fully_covered_by_sellable_stock(self) -> None:
        position = _position(
            unfulfilled_individual_qty=1, uncovered_we_owe_qty=1, kernel_physical_qty=10, sold_in_possession_qty=0
        )
        assert position["actualCouncilDemandQty"] == 2
        assert position["physicalStockCouncilNeed"] == 0
        assert position["afterAssignmentsCouncilNeed"] == 0

    def test_defaults_for_version_and_timestamp(self) -> None:
        position = inventory.compute_inventory_position(
            product_id="P1",
            product_name="Kernels",
            kernel_physical_qty=0,
            sold_in_possession_qty=0,
            council_on_order_qty=0,
            assigned_open_qty=0,
            with_scout_qty=0,
            unfulfilled_individual_qty=0,
            uncovered_we_owe_qty=0,
        )
        assert position["version"] == 0
        assert position["updatedAt"] is None


class TestValidateReceiptQty:
    def test_accepts_the_whole_valid_range(self) -> None:
        assert inventory.validate_receipt_qty(1) == 1
        assert inventory.validate_receipt_qty(500) == 500
        assert inventory.validate_receipt_qty(inventory.MAX_RECEIPT_QTY) == inventory.MAX_RECEIPT_QTY

    def test_rejects_out_of_range(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_qty(0))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_qty(-1))
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_qty(inventory.MAX_RECEIPT_QTY + 1)
        )

    def test_rejects_non_int_and_bool(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_qty(True))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_qty(False))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_qty(1.5))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_qty("5"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_qty(None))


class TestOptionalReason:
    def test_none_and_blank_resolve_to_none(self) -> None:
        assert inventory.validate_optional_reason(None) is None
        assert inventory.validate_optional_reason("") is None
        assert inventory.validate_optional_reason("   \t ") is None

    def test_trims_and_keeps_text(self) -> None:
        assert inventory.validate_optional_reason("  damaged in transit  ") == "damaged in transit"

    def test_rejects_over_length(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_optional_reason("x" * (inventory.MAX_REASON_LENGTH + 1))
        )

    def test_accepts_exactly_the_maximum(self) -> None:
        assert (
            inventory.validate_optional_reason("x" * inventory.MAX_REASON_LENGTH) == "x" * inventory.MAX_REASON_LENGTH
        )

    def test_rejects_non_string(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_optional_reason(42))


class TestRequiredReason:
    def test_trims_and_keeps_text(self) -> None:
        assert inventory.validate_required_reason("  broke the mold  ") == "broke the mold"

    def test_rejects_none_blank_and_over_length(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_required_reason(None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_required_reason(""))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_required_reason("   "))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_required_reason("x" * 301))

    def test_rejects_non_string(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_required_reason(7))

    def test_custom_label_names_the_field(self) -> None:
        raised = _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_required_reason(None, "Adjustment reason")
        )
        assert "Adjustment reason" in raised.message


class TestValidateStockAdjustment:
    def test_accepts_a_well_formed_decrease(self) -> None:
        new_physical, reason = inventory.validate_stock_adjustment(
            current_physical=10, sold_in_possession=2, quantity_delta=-3, reason="  counted twice  "
        )
        assert new_physical == 7
        assert reason == "counted twice"

    def test_accepts_an_increase(self) -> None:
        new_physical, reason = inventory.validate_stock_adjustment(
            current_physical=0, sold_in_possession=0, quantity_delta=5, reason="received a donation"
        )
        assert new_physical == 5
        assert reason == "received a donation"

    def test_requires_a_reason(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_stock_adjustment(
                current_physical=10, sold_in_possession=0, quantity_delta=-1, reason=None
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_stock_adjustment(
                current_physical=10, sold_in_possession=0, quantity_delta=-1, reason="  "
            ),
        )

    def test_rejects_zero_and_non_int_deltas(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_stock_adjustment(
                current_physical=10, sold_in_possession=0, quantity_delta=0, reason="r"
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_stock_adjustment(
                current_physical=10, sold_in_possession=0, quantity_delta=True, reason="r"
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_stock_adjustment(
                current_physical=10, sold_in_possession=0, quantity_delta=1.5, reason="r"
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_stock_adjustment(
                current_physical=10, sold_in_possession=0, quantity_delta="-2", reason="r"
            ),
        )

    def test_conflicts_when_dropping_below_sold_in_possession(self) -> None:
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: inventory.validate_stock_adjustment(
                current_physical=5, sold_in_possession=3, quantity_delta=-3, reason="r"
            ),
        )

    def test_conflicts_when_driving_physical_stock_negative(self) -> None:
        # sold_in_possession below zero so the FIRST guard passes and the
        # negative-stock guard is the one that fires.
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: inventory.validate_stock_adjustment(
                current_physical=0, sold_in_possession=-5, quantity_delta=-3, reason="r"
            ),
        )

    def test_accepts_landing_exactly_on_the_floor(self) -> None:
        new_physical, _ = inventory.validate_stock_adjustment(
            current_physical=5, sold_in_possession=3, quantity_delta=-2, reason="r"
        )
        assert new_physical == 3


class TestValidateCouncilOnOrderAdjustment:
    def test_accepts_an_increase_with_optional_reason(self) -> None:
        new_on_order, reason = inventory.validate_council_on_order_adjustment(
            current_on_order=5, quantity_delta=3, reason="supplier confirmed"
        )
        assert new_on_order == 8
        assert reason == "supplier confirmed"

    def test_accepts_a_decrease_without_reason(self) -> None:
        new_on_order, reason = inventory.validate_council_on_order_adjustment(
            current_on_order=5, quantity_delta=-2, reason=None
        )
        assert new_on_order == 3
        assert reason is None

    def test_blank_reason_resolves_to_none(self) -> None:
        new_on_order, reason = inventory.validate_council_on_order_adjustment(
            current_on_order=1, quantity_delta=1, reason="   "
        )
        assert new_on_order == 2
        assert reason is None

    def test_conflicts_when_the_balance_would_go_negative(self) -> None:
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: inventory.validate_council_on_order_adjustment(current_on_order=2, quantity_delta=-5, reason=None),
        )

    def test_accepts_landing_exactly_on_zero(self) -> None:
        new_on_order, _ = inventory.validate_council_on_order_adjustment(
            current_on_order=2, quantity_delta=-2, reason=None
        )
        assert new_on_order == 0

    def test_rejects_zero_and_non_int_deltas(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_council_on_order_adjustment(current_on_order=2, quantity_delta=0, reason=None),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_council_on_order_adjustment(
                current_on_order=2, quantity_delta=False, reason=None
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_council_on_order_adjustment(current_on_order=2, quantity_delta=2.0, reason=None),
        )

    def test_rejects_over_length_reason(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_council_on_order_adjustment(
                current_on_order=2, quantity_delta=1, reason="x" * 301
            ),
        )


class TestValidateIssueToScout:
    def test_accepts_a_quantity_within_the_balance(self) -> None:
        assert inventory.validate_issue_to_scout(quantity=3, unassigned_kernel_qty=5) == 3

    def test_accepts_exhausting_the_balance_exactly(self) -> None:
        assert inventory.validate_issue_to_scout(quantity=5, unassigned_kernel_qty=5) == 5

    def test_conflicts_when_exceeding_the_balance(self) -> None:
        _expect_app_error(
            ErrorCode.CONFLICT, lambda: inventory.validate_issue_to_scout(quantity=6, unassigned_kernel_qty=5)
        )
        _expect_app_error(
            ErrorCode.CONFLICT, lambda: inventory.validate_issue_to_scout(quantity=1, unassigned_kernel_qty=0)
        )

    def test_rejects_below_one_and_non_ints(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_to_scout(quantity=0, unassigned_kernel_qty=5)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_to_scout(quantity=-2, unassigned_kernel_qty=5)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_to_scout(quantity=True, unassigned_kernel_qty=5)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_to_scout(quantity=2.5, unassigned_kernel_qty=5)
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_to_scout(quantity=None, unassigned_kernel_qty=5)
        )


def _return_item(product_id: str, quantity: int, **extra: Any) -> dict[str, Any]:
    """One return-batch entry, with optional extra fields."""
    item: dict[str, Any] = {"productId": product_id, "quantity": quantity}
    item.update(extra)
    return item


def _batch_item(product_id: Any, quantity: Any) -> dict[str, Any]:
    """One receipt/issue-batch entry: a product id and a quantity (both untyped on purpose)."""
    return {"productId": product_id, "quantity": quantity}


class TestValidateReturnBatch:
    def test_accepts_a_single_item_within_custody(self) -> None:
        assert inventory.validate_return_batch([_return_item("P1", 2)], {"P1": 5}) == [("P1", 2, None)]

    def test_accepts_a_multi_product_batch_and_trims_ids(self) -> None:
        items = [_return_item(" P1 ", 2), _return_item("P2", 1)]
        assert inventory.validate_return_batch(items, {"P1": 5, "P2": 1}) == [("P1", 2, None), ("P2", 1, None)]

    def test_carries_an_expected_custody_version(self) -> None:
        items = [_return_item("P1", 2, expectedCustodyVersion=4)]
        assert inventory.validate_return_batch(items, {"P1": 5}) == [("P1", 2, 4)]

    def test_accepts_a_zero_expected_version(self) -> None:
        items = [_return_item("P1", 1, expectedCustodyVersion=0)]
        assert inventory.validate_return_batch(items, {"P1": 5}) == [("P1", 1, 0)]

    def test_accepts_exactly_the_product_cap(self) -> None:
        items = [_return_item(f"P{i}", 1) for i in range(inventory.MAX_RETURN_PRODUCTS)]
        custody = {f"P{i}": 1 for i in range(inventory.MAX_RETURN_PRODUCTS)}
        assert len(inventory.validate_return_batch(items, custody)) == inventory.MAX_RETURN_PRODUCTS

    def test_rejects_more_than_the_product_cap(self) -> None:
        items = [_return_item(f"P{i}", 1) for i in range(inventory.MAX_RETURN_PRODUCTS + 1)]
        custody = {f"P{i}": 1 for i in range(inventory.MAX_RETURN_PRODUCTS + 1)}
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch(items, custody))

    def test_rejects_empty_and_non_list_batches(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch([], {}))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch("P1", {"P1": 5}))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch(None, {"P1": 5}))
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch({"productId": "P1"}, {"P1": 5})
        )

    def test_rejects_non_object_items(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch(["P1"], {"P1": 5}))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch([None], {"P1": 5}))

    def test_rejects_missing_blank_and_non_string_product_ids(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch([{"quantity": 1}], {"P1": 5})
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch([_return_item("  ", 1)], {"P1": 5})
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch([_return_item(5, 1)], {"P1": 5})
        )

    def test_rejects_bad_quantities(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch([_return_item("P1", 0)], {"P1": 5})
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch([_return_item("P1", -1)], {"P1": 5})
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch([_return_item("P1", True)], {"P1": 5})
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch([_return_item("P1", 1.5)], {"P1": 5})
        )

    def test_rejects_bad_expected_versions(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_return_batch([_return_item("P1", 1, expectedCustodyVersion=-1)], {"P1": 5}),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_return_batch([_return_item("P1", 1, expectedCustodyVersion=True)], {"P1": 5}),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_return_batch([_return_item("P1", 1, expectedCustodyVersion="3")], {"P1": 5}),
        )

    def test_one_entry_over_custody_rejects_the_entire_batch(self) -> None:
        items = [_return_item("P1", 2), _return_item("P2", 5)]
        _expect_app_error(ErrorCode.CONFLICT, lambda: inventory.validate_return_batch(items, {"P1": 5, "P2": 4}))

    def test_a_product_without_a_custody_row_conflicts(self) -> None:
        _expect_app_error(
            ErrorCode.CONFLICT, lambda: inventory.validate_return_batch([_return_item("P9", 1)], {"P1": 5})
        )

    def test_rejects_duplicate_products(self) -> None:
        items = [_return_item("P1", 1), _return_item("P1", 2)]
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_return_batch(items, {"P1": 5}))


class TestValidateReceiptBatch:
    def test_accepts_a_single_item(self) -> None:
        assert inventory.validate_receipt_batch([_batch_item("P1", 2)]) == [("P1", 2)]

    def test_accepts_a_multi_product_batch_and_trims_ids(self) -> None:
        items = [_batch_item(" P1 ", 2), _batch_item("P2", 1)]
        assert inventory.validate_receipt_batch(items) == [("P1", 2), ("P2", 1)]

    def test_accepts_the_quantity_range_boundaries(self) -> None:
        assert inventory.validate_receipt_batch(
            [_batch_item("P1", 1), _batch_item("P2", inventory.MAX_RECEIPT_QTY)]
        ) == [
            ("P1", 1),
            ("P2", inventory.MAX_RECEIPT_QTY),
        ]

    def test_accepts_exactly_the_product_cap(self) -> None:
        items = [_batch_item(f"P{i}", 1) for i in range(inventory.MAX_RECEIPT_PRODUCTS)]
        assert len(inventory.validate_receipt_batch(items)) == inventory.MAX_RECEIPT_PRODUCTS

    def test_rejects_more_than_the_product_cap(self) -> None:
        items = [_batch_item(f"P{i}", 1) for i in range(inventory.MAX_RECEIPT_PRODUCTS + 1)]
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch(items))
        assert f"limited to {inventory.MAX_RECEIPT_PRODUCTS} products" in error.message

    def test_rejects_empty_and_non_list_batches(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch([]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch("P1"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch(None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch({"productId": "P1"}))

    def test_rejects_non_object_items(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch(["P1"]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch([None]))

    def test_rejects_missing_blank_and_non_string_product_ids(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch([{"quantity": 1}]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch([_batch_item("  ", 1)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch([_batch_item(5, 1)]))

    def test_rejects_bad_quantities(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch([_batch_item("P1", 0)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch([_batch_item("P1", -1)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch([_batch_item("P1", True)]))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch([_batch_item("P1", 1.5)]))
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_receipt_batch([_batch_item("P1", inventory.MAX_RECEIPT_QTY + 1)]),
        )

    def test_rejects_duplicate_products(self) -> None:
        items = [_batch_item("P1", 1), _batch_item("P1", 2)]
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_receipt_batch(items))
        assert "Receipt batch contains duplicate product: P1" == error.message


class TestValidateIssueBatch:
    def test_accepts_a_single_item_within_balance(self) -> None:
        assert inventory.validate_issue_batch([_batch_item("P1", 2)], {"P1": 5}) == [("P1", 2)]

    def test_accepts_a_multi_product_batch_and_trims_ids(self) -> None:
        items = [_batch_item(" P1 ", 2), _batch_item("P2", 1)]
        assert inventory.validate_issue_batch(items, {"P1": 5, "P2": 1}) == [("P1", 2), ("P2", 1)]

    def test_accepts_a_quantity_exhausting_the_balance_exactly(self) -> None:
        assert inventory.validate_issue_batch([_batch_item("P1", 5)], {"P1": 5}) == [("P1", 5)]

    def test_accepts_exactly_the_product_cap(self) -> None:
        items = [_batch_item(f"P{i}", 1) for i in range(inventory.MAX_ISSUE_PRODUCTS)]
        balance = {f"P{i}": 1 for i in range(inventory.MAX_ISSUE_PRODUCTS)}
        assert len(inventory.validate_issue_batch(items, balance)) == inventory.MAX_ISSUE_PRODUCTS

    def test_rejects_more_than_the_product_cap(self) -> None:
        items = [_batch_item(f"P{i}", 1) for i in range(inventory.MAX_ISSUE_PRODUCTS + 1)]
        balance = {f"P{i}": 1 for i in range(inventory.MAX_ISSUE_PRODUCTS + 1)}
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch(items, balance))
        assert f"limited to {inventory.MAX_ISSUE_PRODUCTS} products" in error.message

    def test_rejects_empty_and_non_list_batches(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch([], {}))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch("P1", {}))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch(None, {}))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch({"productId": "P1"}, {}))

    def test_rejects_non_object_items(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch(["P1"], {"P1": 5}))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch([None], {"P1": 5}))

    def test_rejects_missing_blank_and_non_string_product_ids(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch([{"quantity": 1}], {"P1": 5}))
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch([_batch_item("  ", 1)], {"P1": 5})
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch([_batch_item(5, 1)], {"P1": 5})
        )

    def test_rejects_bad_quantities(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch([_batch_item("P1", 0)], {"P1": 5})
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch([_batch_item("P1", -1)], {"P1": 5})
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch([_batch_item("P1", True)], {"P1": 5})
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch([_batch_item("P1", 1.5)], {"P1": 5})
        )

    def test_one_line_over_balance_rejects_the_entire_batch(self) -> None:
        items = [_batch_item("P1", 2), _batch_item("P2", 5)]
        error = _expect_app_error(ErrorCode.CONFLICT, lambda: inventory.validate_issue_batch(items, {"P1": 5, "P2": 4}))
        assert error.message == "Issue quantity for product P2 exceeds the unassigned kernel balance"

    def test_a_product_without_a_balance_row_conflicts(self) -> None:
        _expect_app_error(ErrorCode.CONFLICT, lambda: inventory.validate_issue_batch([_batch_item("P9", 1)], {"P1": 5}))

    def test_rejects_duplicate_products(self) -> None:
        items = [_batch_item("P1", 1), _batch_item("P1", 2)]
        error = _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_issue_batch(items, {"P1": 5}))
        assert "Issue batch contains duplicate product: P1" == error.message


class TestValidateFulfillment:
    def test_accepts_a_kernel_stock_draw_within_the_balance(self) -> None:
        assert inventory.validate_fulfillment(
            quantity=2, remaining_qty=5, source="KERNEL_STOCK", unassigned_kernel_qty=10
        ) == (2, "KERNEL_STOCK")

    def test_accepts_kernel_stock_exhausting_the_balance_exactly(self) -> None:
        assert inventory.validate_fulfillment(
            quantity=3, remaining_qty=5, source="KERNEL_STOCK", unassigned_kernel_qty=3
        ) == (3, "KERNEL_STOCK")

    def test_council_direct_does_not_touch_the_kernel_balance(self) -> None:
        assert inventory.validate_fulfillment(
            quantity=5, remaining_qty=5, source="COUNCIL_DIRECT", unassigned_kernel_qty=0
        ) == (5, "COUNCIL_DIRECT")

    def test_conflicts_when_exceeding_the_remaining_quantity(self) -> None:
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: inventory.validate_fulfillment(
                quantity=6, remaining_qty=5, source="KERNEL_STOCK", unassigned_kernel_qty=10
            ),
        )

    def test_conflicts_when_a_kernel_draw_exceeds_the_unassigned_balance(self) -> None:
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: inventory.validate_fulfillment(
                quantity=3, remaining_qty=5, source="KERNEL_STOCK", unassigned_kernel_qty=2
            ),
        )

    def test_rejects_quantities_below_one(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment(
                quantity=0, remaining_qty=5, source="KERNEL_STOCK", unassigned_kernel_qty=10
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment(
                quantity=-1, remaining_qty=5, source="KERNEL_STOCK", unassigned_kernel_qty=10
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment(
                quantity=True, remaining_qty=5, source="KERNEL_STOCK", unassigned_kernel_qty=10
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment(
                quantity=1.5, remaining_qty=5, source="KERNEL_STOCK", unassigned_kernel_qty=10
            ),
        )

    def test_rejects_scout_custody_and_unknown_sources(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment(
                quantity=1, remaining_qty=5, source="SCOUT_CUSTODY", unassigned_kernel_qty=10
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment(
                quantity=1, remaining_qty=5, source="EXTERNAL_COUNCIL", unassigned_kernel_qty=10
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment(quantity=1, remaining_qty=5, source="", unassigned_kernel_qty=10),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment(quantity=1, remaining_qty=5, source=None, unassigned_kernel_qty=10),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment(quantity=1, remaining_qty=5, source=5, unassigned_kernel_qty=10),
        )


class TestValidateFulfillmentReversal:
    def _fulfillment(self, fulfillment_id: str, record_type: str = "FULFILLMENT") -> dict[str, Any]:
        return {"fulfillmentId": fulfillment_id, "recordType": record_type}

    def test_accepts_reversing_a_fulfillment(self) -> None:
        target = self._fulfillment("F1")
        found, reason = inventory.validate_fulfillment_reversal(
            fulfillments=[target], fulfillment_id="F1", reason="  buyer returned it  "
        )
        assert found is target
        assert reason == "buyer returned it"

    def test_not_found_when_the_id_is_absent(self) -> None:
        _expect_app_error(
            ErrorCode.NOT_FOUND,
            lambda: inventory.validate_fulfillment_reversal(
                fulfillments=[self._fulfillment("F1")], fulfillment_id="F9", reason="r"
            ),
        )

    def test_conflicts_when_the_target_is_not_a_fulfillment(self) -> None:
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: inventory.validate_fulfillment_reversal(
                fulfillments=[self._fulfillment("F1", "REVERSAL")], fulfillment_id="F1", reason="r"
            ),
        )

    def test_conflicts_when_already_reversed(self) -> None:
        entries = [
            self._fulfillment("F1"),
            {"fulfillmentId": "F2", "recordType": "REVERSAL", "reversalOfFulfillmentId": "F1"},
        ]
        _expect_app_error(
            ErrorCode.CONFLICT,
            lambda: inventory.validate_fulfillment_reversal(fulfillments=entries, fulfillment_id="F1", reason="r"),
        )

    def test_allows_reversing_a_different_fulfillment_after_one_was_reversed(self) -> None:
        entries = [
            self._fulfillment("F1"),
            self._fulfillment("F2"),
            {"fulfillmentId": "F3", "recordType": "REVERSAL", "reversalOfFulfillmentId": "F1"},
        ]
        found, _ = inventory.validate_fulfillment_reversal(fulfillments=entries, fulfillment_id="F2", reason="r")
        assert found["fulfillmentId"] == "F2"

    def test_requires_a_reason(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment_reversal(
                fulfillments=[self._fulfillment("F1")], fulfillment_id="F1", reason=None
            ),
        )
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_fulfillment_reversal(
                fulfillments=[self._fulfillment("F1")], fulfillment_id="F1", reason="  "
            ),
        )


class TestValidateMovementDateRange:
    def test_both_ends_absent(self) -> None:
        assert inventory.validate_movement_date_range(None, None) == (None, None)

    def test_only_one_end_present(self) -> None:
        assert inventory.validate_movement_date_range("2026-01-01T00:00:00Z", None) == (
            "2026-01-01T00:00:00.000000Z",
            None,
        )
        assert inventory.validate_movement_date_range(None, "2026-01-01T00:00:00Z") == (
            None,
            "2026-01-01T00:00:00.000000Z",
        )

    def test_canonicalizes_and_orders_a_valid_range(self) -> None:
        start, end = inventory.validate_movement_date_range(
            "2026-01-01T05:00:00+05:00", datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc)
        )
        assert start == "2026-01-01T00:00:00.000000Z"
        assert end == "2026-02-01T12:00:00.000000Z"

    def test_accepts_a_range_of_exactly_the_maximum_span(self) -> None:
        start_dt = datetime(2026, 1, 1, tzinfo=timezone.utc)
        end_dt = start_dt + timedelta(days=inventory.MAX_MOVEMENT_RANGE_DAYS)
        start, end = inventory.validate_movement_date_range(start_dt, end_dt)
        assert start == "2026-01-01T00:00:00.000000Z"
        assert end == (start_dt + timedelta(days=inventory.MAX_MOVEMENT_RANGE_DAYS)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    def test_conflicts_when_the_end_precedes_the_start(self) -> None:
        _expect_app_error(
            ErrorCode.INVALID_INPUT,
            lambda: inventory.validate_movement_date_range("2026-02-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )

    def test_rejects_a_range_beyond_the_maximum_span(self) -> None:
        start_dt = datetime(2026, 1, 1, tzinfo=timezone.utc)
        end_dt = start_dt + timedelta(days=inventory.MAX_MOVEMENT_RANGE_DAYS + 1)
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_movement_date_range(start_dt, end_dt))

    def test_rejects_unparseable_endpoints(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_movement_date_range("yesterday", None))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_movement_date_range(None, 12345))


class TestValidatePageLimit:
    def test_none_takes_the_default(self) -> None:
        assert inventory.validate_page_limit(None) == inventory.DEFAULT_PAGE_LIMIT

    def test_accepts_the_whole_valid_range(self) -> None:
        assert inventory.validate_page_limit(1) == 1
        assert inventory.validate_page_limit(50) == 50
        assert inventory.validate_page_limit(inventory.MAX_PAGE_LIMIT) == inventory.MAX_PAGE_LIMIT

    def test_rejects_out_of_range_and_non_ints(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_page_limit(0))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_page_limit(inventory.MAX_PAGE_LIMIT + 1))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_page_limit(True))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_page_limit(2.5))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.validate_page_limit("50"))


class TestCursors:
    def test_round_trips_a_key_for_its_tenant(self) -> None:
        last_key = {"PK": f"UC#{UC_ID}", "SK": "MOV#2026-01-15#m1"}
        token = inventory.encode_cursor(UC_ID, last_key)
        assert inventory.decode_cursor(UC_ID, token) == last_key

    def test_encodes_to_base64url_json_bound_to_the_tenant(self) -> None:
        token = inventory.encode_cursor(UC_ID, {"PK": "x"})
        payload = json.loads(base64.urlsafe_b64decode(token))
        assert payload == {"uc": UC_ID, "k": {"PK": "x"}}

    def test_none_token_means_the_first_page(self) -> None:
        assert inventory.decode_cursor(UC_ID, None) is None

    def test_rejects_non_string_tokens(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.decode_cursor(UC_ID, 123))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.decode_cursor(UC_ID, {"uc": UC_ID}))

    def test_rejects_garbage_and_non_ascii_tokens(self) -> None:
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.decode_cursor(UC_ID, "not base64!!"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.decode_cursor(UC_ID, "café!!"))

    def test_rejects_base64_that_is_not_json(self) -> None:
        token = base64.urlsafe_b64encode(b"hello").decode("ascii")
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.decode_cursor(UC_ID, token))

    def test_rejects_json_that_is_not_an_object(self) -> None:
        token = base64.urlsafe_b64encode(json.dumps([1, 2]).encode("utf-8"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.decode_cursor(UC_ID, token.decode("ascii")))

    def test_rejects_a_cursor_from_another_tenant(self) -> None:
        token = inventory.encode_cursor("OTHER-UC", {"PK": "x"})
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.decode_cursor(UC_ID, token))

    def test_rejects_a_payload_without_an_object_key(self) -> None:
        token = base64.urlsafe_b64encode(json.dumps({"uc": UC_ID, "k": "not-an-object"}).encode("utf-8"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.decode_cursor(UC_ID, token.decode("ascii")))

    def test_rejects_a_payload_missing_the_key_member(self) -> None:
        token = base64.urlsafe_b64encode(json.dumps({"uc": UC_ID}).encode("utf-8"))
        _expect_app_error(ErrorCode.INVALID_INPUT, lambda: inventory.decode_cursor(UC_ID, token.decode("ascii")))

    def test_accepts_an_empty_key_object(self) -> None:
        token = inventory.encode_cursor(UC_ID, {})
        assert inventory.decode_cursor(UC_ID, token) == {}
