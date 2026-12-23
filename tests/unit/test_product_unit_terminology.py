"""Regression checks ensuring countable product quantities use 'unit'/'units' rather than 'Kernel'/'Kernels'."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict

import pytest

from src.handlers import inventory_operations as inv_ops
from src.utils import allocation_models as am
from src.utils import inventory_models as inv
from src.utils import show_and_sell_sale_models as sm
from src.utils.errors import AppError

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "tofu" / "application" / "schema" / "schema.graphql"

COUNTABLE_KERNEL_RE = re.compile(
    r"\b\d+\s+(?:unassigned\s+)?kernels?\b(?!\s+stock\b)"
    r"|\b(?:how many|positive number of|four|unassigned|we owe-reserved)\s+kernels?\b(?!\s+stock\b)"
    r"|\bkernels\s+(?:still owed|physically|fulfilled|ordered|already fulfilled)\b",
    re.IGNORECASE,
)


def _open_obligation(*, original: int = 5, reserved: int = 2) -> Dict[str, Any]:
    return {
        sm.WE_OWE_ID_ATTRIBUTE: "WEOWE#1",
        sm.LINE_ITEM_ID_ATTRIBUTE: "LINE#1",
        sm.STATUS_ATTRIBUTE: sm.WE_OWE_STATUS_OPEN,
        sm.ORIGINAL_QTY_ATTRIBUTE: original,
        sm.FULFILLED_QTY_ATTRIBUTE: 0,
        sm.CANCELLED_QTY_ATTRIBUTE: 0,
        sm.RESERVED_QTY_ATTRIBUTE: reserved,
    }


def test_inventory_balance_floor_message_uses_units() -> None:
    existing = {inv.KERNEL_PHYSICAL_QTY: 6, inv.SOLD_IN_POSSESSION_QTY: 4}
    with pytest.raises(AppError) as exc_info:
        inv_ops._require_balance_floor(existing, -3)
    assert exc_info.value.message == (
        "quantityDelta would take physical stock below the 4 units already reserved for We Owe"
    )
    assert "kernel" not in exc_info.value.message.lower()


def test_inventory_unassigned_stock_message_uses_units() -> None:
    balance = {inv.KERNEL_PHYSICAL_QTY: 3, inv.SOLD_IN_POSSESSION_QTY: 0}
    with pytest.raises(AppError) as exc_info:
        inv_ops._require_unassigned_stock(balance, [], 5)
    assert exc_info.value.message == "quantity exceeds the 3 unassigned units this campaign holds for that product"
    assert "kernel" not in exc_info.value.message.lower()


def test_custody_return_over_held_message_uses_units(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        inv,
        "read_scout_custody",
        lambda _uc, _prod, _prof: {
            inv.CAMPAIGN_ID_ATTRIBUTE: "CAMP#1",
            inv.WITH_SCOUT_QTY: 2,
        },
    )
    with pytest.raises(AppError) as exc_info:
        inv_ops._returned_custody("UNITCAMP#1", "CAMP#1", "PROF#1", [("PROD#1", 4)])
    assert exc_info.value.message == "quantity exceeds the 2 units that Scout holds of that product"
    assert "kernel" not in exc_info.value.message.lower()


def test_allocation_floor_message_uses_units() -> None:
    existing = {inv.SOLD_QTY: 3, inv.RELEASED_QTY: 1}
    target = am.AllocationTarget(product_id="PROD#1", quantity=2)
    with pytest.raises(AppError) as exc_info:
        am._target_against_floor(target, existing)
    assert "below the 4 units this event has already sold and released" in exc_info.value.message
    assert "kernel" not in exc_info.value.message.lower()


def test_allocation_conflict_and_sequential_messages_use_units() -> None:
    conflict = am.ConcurrentConflict(
        product_id="PROD#1",
        current_stock_qty=3,
        assigned_qty=5,
        overage_qty=2,
        at="2026-11-07T11:30:00+00:00",
    )
    msg = am.conflict_message(conflict)
    assert "5 units are committed to overlapping events" in msg
    assert "kernel" not in msg.lower()

    warning = am.sequential_warning(
        product_id="PROD#1",
        sellable_qty=3,
        allocations=[{inv.STATUS_ATTRIBUTE: inv.ALLOCATION_OPEN, inv.REMAINING_QTY: 5}],
    )
    assert warning is not None
    assert "PROD#1: 5 units are assigned to Show & Sells of this campaign" in warning["message"]
    assert "kernel" not in warning["message"].lower()


def test_we_owe_error_messages_use_units() -> None:
    with pytest.raises(AppError) as reserve_exc:
        sm.we_owe_reservation_targets(_open_obligation(original=5, reserved=1), 4, unassigned_qty=1)
    assert "Only 1 unassigned units are available for this product" in reserve_exc.value.message
    assert "kernel" not in reserve_exc.value.message.lower()

    with pytest.raises(AppError) as fulfill_exc:
        sm.we_owe_fulfillment_targets(_open_obligation(original=5, reserved=2), 3, sm.WE_OWE_SOURCE_KERNEL)
    assert "Only 2 units are reserved for this obligation" in fulfill_exc.value.message


def test_schema_descriptions_have_no_countable_kernel_nouns() -> None:
    schema_text = SCHEMA_PATH.read_text(encoding="utf-8")
    descriptions = re.findall(r'"""(.*?)"""', schema_text, flags=re.DOTALL)
    offending = [desc for desc in descriptions if COUNTABLE_KERNEL_RE.search(desc)]
    assert offending == []
