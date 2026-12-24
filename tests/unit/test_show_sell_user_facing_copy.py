from __future__ import annotations

import pytest

from src.handlers import show_and_sell_finalization, show_and_sell_preview
from src.utils import inventory_models as inv
from src.utils import show_and_sell_finalization_models as fm
from src.utils import show_and_sell_models as ssm
from src.utils import show_and_sell_sale_models as sm
from src.utils.errors import AppError


def test_preview_issue_messages_carry_no_spec_codes() -> None:
    unworked = show_and_sell_preview._preview_issues(ssm.STATUS_ENDED, 100, {}, {}, 0, 100)
    no_work = next(issue["message"] for issue in unworked if issue["code"] == "NO_CONFIRMED_WORK")
    assert no_work == "the pool has cents but no confirmed participant to award them to"

    unassigned = show_and_sell_preview._preview_issues(ssm.STATUS_ENDED, 100, {"p1": 99}, {}, 0, 1)
    leftover = next(issue["message"] for issue in unassigned if issue["code"] == "ROUNDING_CENTS_UNASSIGNED")
    assert leftover == "every leftover cent must be assigned before approval"


def test_approval_split_refusals_carry_no_spec_codes() -> None:
    event_row = {ssm.SPLIT_METHOD_ATTRIBUTE: ssm.SPLIT_METHOD_EQUAL}
    sale = {fm.TOTAL_CENTS_ATTRIBUTE: 100, fm.STATUS_ATTRIBUTE: fm.SALE_STATUS_ACTIVE}

    with pytest.raises(AppError) as no_work:
        show_and_sell_finalization._approved_shares(event_row, [sale], {}, {})
    assert no_work.value.message == "a pool with cents needs confirmed work before it can be split"

    with pytest.raises(AppError) as leftover:
        show_and_sell_finalization._approved_shares(event_row, [sale], {"p1": 60, "p2": 60, "p3": 60}, {})
    assert leftover.value.message == "every unassigned cent must be assigned before approval"


def test_cash_discrepancy_refusal_carries_no_spec_code() -> None:
    with pytest.raises(AppError) as exc:
        fm.cash_reconciliation(calculated_expected_cents=5000, actual_cash_cents=4700)
    assert exc.value.message == "a nonzero cash discrepancy must carry an explanation before approval"


def test_return_variance_refusals_carry_no_spec_codes() -> None:
    with pytest.raises(AppError) as variance:
        fm._validate_stock_adjustment_link(
            product_id="P1",
            variance=1,
            prior_variance=0,
            informational_variance=False,
            movement_id=None,
            line_reason=None,
        )
    assert variance.value.message == (
        "a return variance changes stock only through a linked stock-only adjustment with a reason"
    )

    with pytest.raises(AppError) as missing_reason:
        fm._validate_stock_adjustment_link(
            product_id="P1",
            variance=1,
            prior_variance=0,
            informational_variance=False,
            movement_id="MOV1",
            line_reason=None,
        )
    assert missing_reason.value.message == "reason is required with a stock-only adjustment"


def test_payment_snapshot_refusal_carries_no_spec_code() -> None:
    sale = {
        fm.SALE_ID_ATTRIBUTE: "S1",
        fm.SALE_AT_ATTRIBUTE: "2026-10-01T10:00:00Z",
        fm.ENTERED_BY_ATTRIBUTE: "A1",
        fm.LINE_ITEMS_ATTRIBUTE: [],
        fm.TOTAL_CENTS_ATTRIBUTE: 100,
        fm.PAYMENT_SNAPSHOT_ATTRIBUTE: {"methodCode": "CASH"},
        fm.REVISION_ATTRIBUTE: 1,
        fm.STATUS_ATTRIBUTE: fm.SALE_STATUS_ACTIVE,
    }
    with pytest.raises(AppError) as exc:
        fm._require_snapshot_sale_shape(sale)
    assert exc.value.message == (
        "the payment snapshot must carry its methodCode and displayName; a later rename never reaches this version"
    )


def test_credit_pool_refusal_carries_no_spec_code() -> None:
    with pytest.raises(AppError) as exc:
        fm.validate_credit_set({fm.WHOLE_POOL_CENTS_ATTRIBUTE: 100}, [])
    assert exc.value.message == "approved allocations must equal the whole-event pool exactly"


def test_we_owe_correction_refusal_carries_no_spec_code() -> None:
    row = {
        sm.ORIGINAL_QTY_ATTRIBUTE: 5,
        sm.FULFILLED_QTY_ATTRIBUTE: 3,
        sm.RESERVED_QTY_ATTRIBUTE: 2,
        sm.WE_OWE_ID_ATTRIBUTE: "W1",
    }
    with pytest.raises(AppError) as exc:
        sm.we_owe_correction_targets(row, 1)
    assert exc.value.message == (
        "This line already has 3 fulfilled; a correction or void cannot take back stock the buyer has."
    )


def test_inventory_movement_refusals_carry_no_spec_reference() -> None:
    with pytest.raises(AppError) as outside_delta:
        inv._movement_deltas(
            inv.SCOUT_SALE_CONSUME,
            kernel_physical_delta=1,
            sold_possession_delta=0,
            with_scout_delta=0,
            assigned_delta=0,
            council_on_order_delta=0,
        )
    assert outside_delta.value.message == (
        "movementType SCOUT_SALE_CONSUME movements carry no kernelPhysicalDelta; "
        "another movement type records that change"
    )

    with pytest.raises(AppError) as missing_links:
        inv._movement_links(
            inv.SCOUT_SALE_CONSUME,
            profile_id=None,
            show_and_sell_id=None,
            sale_id=None,
            order_id=None,
            we_owe_id=None,
            fulfillment_id=None,
            finalization_id=None,
        )
    assert missing_links.value.message == (
        "movementType SCOUT_SALE_CONSUME movements must name fulfillmentId, orderId, profileId; "
        "these links trace the movement to its source"
    )
