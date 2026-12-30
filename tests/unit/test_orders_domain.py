from __future__ import annotations

import ast
import copy
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from src.domain import orders
from src.utils.errors import AppError, ErrorCode

REPO_ROOT = Path(__file__).resolve().parents[2]
ORDERS_PATH = REPO_ROOT / "src" / "domain" / "orders.py"


def test_orders_module_has_zero_boto_imports_and_modes() -> None:
    tree = ast.parse(ORDERS_PATH.read_text(encoding="utf-8"), filename=str(ORDERS_PATH))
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
            "import sys; import src.domain.orders; assert 'boto3' not in sys.modules and 'botocore' not in sys.modules",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    assert orders.FULFILLMENT_MODES == frozenset({"NONE", "STANDARD", "CONSUME_SCOUT_CUSTODY"})
    assert orders.validate_fulfillment_mode(None) == "STANDARD"
    assert orders.validate_fulfillment_mode("NONE") == "NONE"
    assert orders.validate_fulfillment_mode("STANDARD") == "STANDARD"
    assert orders.validate_fulfillment_mode("CONSUME_SCOUT_CUSTODY") == "CONSUME_SCOUT_CUSTODY"
    for bad in ("OTHER", 123, True, ""):
        with pytest.raises(AppError) as exc:
            orders.validate_fulfillment_mode(bad)
        assert exc.value.error_code == ErrorCode.INVALID_INPUT


def test_plan_scout_custody_consumption_ss_sm_04_and_duplicates() -> None:
    seq = iter(["id-1", "id-2", "id-3", "id-4", "id-5", "id-6"])
    lines: list[dict[str, Any]] = [
        {"lineItemId": "l1", "productId": "PRODUCT#butter", "quantity": 3},
        {"lineItemId": "l2", "productId": "PRODUCT#butter", "quantity": 2},
        {"lineItemId": "l3", "productId": "PRODUCT#butter", "quantity": 1},
        {"lineItemId": "l4", "productId": "PRODUCT#choc", "quantity": 2},
    ]
    original_lines = copy.deepcopy(lines)
    custody = {"PRODUCT#butter": 4, "PRODUCT#choc": -2}

    plan = orders.plan_scout_custody_consumption(
        lines,
        custody,
        actor_account_id="ACCOUNT#parent",
        actor_label="Parent",
        created_at="2026-10-10T12:00:00Z",
        id_factory=lambda: next(seq),
    )

    assert lines == original_lines
    assert custody == {"PRODUCT#butter": 4, "PRODUCT#choc": -2}
    assert [line["fulfilledQuantity"] for line in plan.updated_lines] == [3, 1, 0, 0]
    assert plan.custody_decrements == {"PRODUCT#butter": 4}
    assert plan.fulfillment_version == 1
    assert plan.any_shortage is True
    assert len(plan.new_fulfillments) == 2
    assert plan.new_fulfillments[0] == {
        "fulfillmentId": "id-1",
        "recordType": "FULFILLMENT",
        "lineItemId": "l1",
        "productId": "PRODUCT#butter",
        "quantity": 3,
        "source": "SCOUT_CUSTODY",
        "movementId": "id-2",
        "actorAccountId": "ACCOUNT#parent",
        "actorLabel": "Parent",
        "createdAt": "2026-10-10T12:00:00Z",
        "reason": "Door-to-door Scout custody sale",
    }
    assert plan.new_fulfillments[1]["fulfillmentId"] == "id-3"
    assert plan.new_fulfillments[1]["movementId"] == "id-4"
    assert plan.new_fulfillments[1]["quantity"] == 1

    zero_plan = orders.plan_scout_custody_consumption(
        [{"lineItemId": "l1", "productId": "PRODUCT#butter", "quantity": Decimal("2")}],
        {},
        actor_account_id="ACCOUNT#parent",
        actor_label="Parent",
        created_at="2026-10-10T12:00:00Z",
        id_factory=lambda: (_ for _ in ()).throw(AssertionError("should not allocate ids")),
    )
    assert zero_plan.new_fulfillments == []
    assert zero_plan.fulfillment_version == 0
    assert zero_plan.any_shortage is True

    full_plan = orders.plan_scout_custody_consumption(
        [{"lineItemId": "l1", "productId": "PRODUCT#butter", "quantity": 2}],
        {"PRODUCT#butter": 5},
        actor_account_id="ACCOUNT#parent",
        actor_label="Parent",
        created_at="2026-10-10T12:00:00Z",
        id_factory=lambda: next(seq),
    )
    assert full_plan.any_shortage is False
    assert full_plan.custody_decrements == {"PRODUCT#butter": 2}
    assert full_plan.new_fulfillments[0]["fulfillmentId"] == "id-5"
    assert full_plan.new_fulfillments[0]["movementId"] == "id-6"


def test_plan_line_fulfillment_and_errors() -> None:
    order: dict[str, Any] = {
        "orderId": "ORDER#1",
        "fulfillmentVersion": Decimal("2"),
        "lineItems": [
            {
                "lineItemId": "l1",
                "productId": "PRODUCT#butter",
                "quantity": Decimal("5"),
                "fulfilledQuantity": Decimal("2"),
            },
            {"lineItemId": "l2", "productId": "PRODUCT#choc", "quantity": 3, "fulfilledQuantity": 0},
        ],
        "fulfillments": [{"fulfillmentId": "f0", "recordType": "FULFILLMENT", "quantity": 2}],
    }
    snapshot = copy.deepcopy(order)

    plan = orders.plan_line_fulfillment(
        order,
        line_item_id="l1",
        source="KERNEL_STOCK",
        quantity=3,
        actor_account_id="ACCOUNT#admin",
        actor_label="Alex",
        created_at="2026-10-10T15:00:00Z",
        reason="  Delivered from stock  ",
        fulfillment_id="f1",
        movement_id="m1",
    )
    assert order == snapshot
    assert plan.updated_lines[0]["fulfilledQuantity"] == 5
    assert plan.next_fulfillment_version == 3
    assert plan.product_id == "PRODUCT#butter"
    assert plan.quantity == 3
    assert plan.source == "KERNEL_STOCK"
    assert len(plan.updated_fulfillments) == 2
    assert plan.new_fulfillment["reason"] == "Delivered from stock"

    with pytest.raises(AppError) as missing_exc:
        orders.plan_line_fulfillment(
            {"lineItems": "invalid"},
            line_item_id="l-missing",
            source="EXTERNAL_COUNCIL",
            quantity=1,
            actor_account_id="ACCOUNT#admin",
            actor_label="Alex",
            created_at="2026-10-10T15:00:00Z",
            reason="",
            fulfillment_id="f2",
            movement_id="m2",
        )
    assert missing_exc.value.error_code == ErrorCode.NOT_FOUND

    with pytest.raises(AppError) as over_exc:
        orders.plan_line_fulfillment(
            order,
            line_item_id="l1",
            source="KERNEL_STOCK",
            quantity=4,
            actor_account_id="ACCOUNT#admin",
            actor_label="Alex",
            created_at="2026-10-10T15:00:00Z",
            reason="",
            fulfillment_id="f2",
            movement_id="m2",
        )
    assert over_exc.value.error_code == ErrorCode.CONFLICT
    assert over_exc.value.details == {"subcode": "OVER_FULFILLMENT"}

    with pytest.raises(AppError) as custody_src_exc:
        orders.plan_line_fulfillment(
            order,
            line_item_id="l1",
            source="SCOUT_CUSTODY",
            quantity=1,
            actor_account_id="ACCOUNT#admin",
            actor_label="Alex",
            created_at="2026-10-10T15:00:00Z",
            reason="",
            fulfillment_id="f3",
            movement_id="m3",
        )
    assert custody_src_exc.value.error_code == ErrorCode.INVALID_INPUT

    council_plan = orders.plan_line_fulfillment(
        order,
        line_item_id="l1",
        source="EXTERNAL_COUNCIL",
        quantity=1,
        actor_account_id="ACCOUNT#admin",
        actor_label="Alex",
        created_at="2026-10-10T15:00:00Z",
        reason="",
        fulfillment_id="f4",
        movement_id="m4",
    )
    assert council_plan.source == "COUNCIL_DIRECT"
    assert council_plan.new_fulfillment["source"] == "COUNCIL_DIRECT"


def test_plan_line_fulfillment_enforces_embedded_limit_and_keeps_reversal_headroom() -> None:
    existing = [
        {
            "fulfillmentId": f"f-{i}",
            "recordType": "FULFILLMENT",
            "lineItemId": "l1",
            "productId": "PRODUCT#butter",
            "quantity": 1,
            "source": "EXTERNAL_COUNCIL",
        }
        for i in range(orders.MAX_EMBEDDED_FULFILLMENTS)
    ]
    order: dict[str, Any] = {
        "orderId": "ORDER#cap",
        "fulfillmentVersion": orders.MAX_EMBEDDED_FULFILLMENTS,
        "lineItems": [
            {
                "lineItemId": "l1",
                "productId": "PRODUCT#butter",
                "quantity": orders.MAX_EMBEDDED_FULFILLMENTS + 5,
                "fulfilledQuantity": orders.MAX_EMBEDDED_FULFILLMENTS,
            }
        ],
        "fulfillments": existing,
    }
    with pytest.raises(AppError) as cap_exc:
        orders.plan_line_fulfillment(
            order,
            line_item_id="l1",
            source="EXTERNAL_COUNCIL",
            quantity=1,
            actor_account_id="ACCOUNT#admin",
            actor_label="Alex",
            created_at="2026-10-10T15:00:00Z",
            reason="",
            fulfillment_id="f-overflow",
            movement_id="m-overflow",
        )
    assert cap_exc.value.error_code == ErrorCode.CONFLICT
    assert cap_exc.value.details == {"subcode": "FULFILLMENT_HISTORY_LIMIT"}

    # Reversals remain allowed even when the fulfillment cap has been reached.
    rev = orders.plan_fulfillment_reversal(
        order,
        target_fulfillment_id="f-0",
        actor_account_id="ACCOUNT#admin",
        actor_label="Alex",
        created_at="2026-10-10T16:00:00Z",
        reason="undo",
        reversal_id="r-0",
        movement_id="m-r-0",
    )
    assert rev.updated_lines[0]["fulfilledQuantity"] == orders.MAX_EMBEDDED_FULFILLMENTS - 1


def test_plan_fulfillment_reversal_and_errors() -> None:
    order: dict[str, Any] = {
        "orderId": "ORDER#1",
        "fulfillmentVersion": 3,
        "lineItems": [{"lineItemId": "l1", "productId": "PRODUCT#butter", "quantity": 5, "fulfilledQuantity": 4}],
        "fulfillments": [
            {
                "fulfillmentId": "f1",
                "recordType": "FULFILLMENT",
                "lineItemId": "l1",
                "productId": "PRODUCT#butter",
                "quantity": 3,
                "source": "KERNEL_STOCK",
            },
            {
                "fulfillmentId": "f-done",
                "recordType": "FULFILLMENT",
                "lineItemId": "l1",
                "productId": "PRODUCT#butter",
                "quantity": 1,
                "source": "EXTERNAL_COUNCIL",
            },
            {
                "fulfillmentId": "r-done",
                "recordType": "REVERSAL",
                "reversalOfFulfillmentId": "f-done",
                "lineItemId": "l1",
                "productId": "PRODUCT#butter",
                "quantity": 1,
                "source": "EXTERNAL_COUNCIL",
            },
        ],
    }
    snapshot = copy.deepcopy(order)

    plan = orders.plan_fulfillment_reversal(
        order,
        target_fulfillment_id="f1",
        actor_account_id="ACCOUNT#admin",
        actor_label="Alex",
        created_at="2026-10-10T16:00:00Z",
        reason="  Wrong order  ",
        reversal_id="r1",
        movement_id="m-rev-1",
    )
    assert order == snapshot
    assert plan.updated_lines[0]["fulfilledQuantity"] == 1
    assert plan.next_fulfillment_version == 4
    assert plan.product_id == "PRODUCT#butter"
    assert plan.quantity == 3
    assert plan.stock_restore_source == "KERNEL_STOCK"
    assert plan.reversal_record == {
        "fulfillmentId": "r1",
        "recordType": "REVERSAL",
        "reversalOfFulfillmentId": "f1",
        "lineItemId": "l1",
        "productId": "PRODUCT#butter",
        "quantity": 3,
        "source": "KERNEL_STOCK",
        "movementId": "m-rev-1",
        "actorAccountId": "ACCOUNT#admin",
        "actorLabel": "Alex",
        "createdAt": "2026-10-10T16:00:00Z",
        "reason": "Wrong order",
    }

    for blank_reason in ("", "   ", None):
        with pytest.raises(AppError) as blank_exc:
            orders.plan_fulfillment_reversal(
                order,
                target_fulfillment_id="f1",
                actor_account_id="a",
                actor_label="A",
                created_at="2026-10-10T16:00:00Z",
                reason=blank_reason,  # type: ignore[arg-type]
                reversal_id="r2",
                movement_id="m2",
            )
        assert blank_exc.value.error_code == ErrorCode.INVALID_INPUT

    with pytest.raises(AppError) as missing_target:
        orders.plan_fulfillment_reversal(
            order,
            target_fulfillment_id="nope",
            actor_account_id="a",
            actor_label="A",
            created_at="2026-10-10T16:00:00Z",
            reason="Correction",
            reversal_id="r2",
            movement_id="m2",
        )
    assert missing_target.value.error_code == ErrorCode.NOT_FOUND

    with pytest.raises(AppError) as rev_of_rev:
        orders.plan_fulfillment_reversal(
            order,
            target_fulfillment_id="r-done",
            actor_account_id="a",
            actor_label="A",
            created_at="2026-10-10T16:00:00Z",
            reason="Correction",
            reversal_id="r2",
            movement_id="m2",
        )
    assert rev_of_rev.value.error_code == ErrorCode.CONFLICT
    assert rev_of_rev.value.details == {"subcode": "INVALID_REVERSAL_TARGET"}

    with pytest.raises(AppError) as already_rev:
        orders.plan_fulfillment_reversal(
            order,
            target_fulfillment_id="f-done",
            actor_account_id="a",
            actor_label="A",
            created_at="2026-10-10T16:00:00Z",
            reason="Correction",
            reversal_id="r2",
            movement_id="m2",
        )
    assert already_rev.value.error_code == ErrorCode.CONFLICT
    assert already_rev.value.details == {"subcode": "ALREADY_REVERSED"}

    missing_line_order = {**order, "lineItems": [{"lineItemId": "l-other"}]}
    with pytest.raises(AppError) as missing_line:
        orders.plan_fulfillment_reversal(
            missing_line_order,
            target_fulfillment_id="f1",
            actor_account_id="a",
            actor_label="A",
            created_at="2026-10-10T16:00:00Z",
            reason="Correction",
            reversal_id="r2",
            movement_id="m2",
        )
    assert missing_line.value.error_code == ErrorCode.CONFLICT
    assert missing_line.value.details == {"subcode": "FULFILLMENT_LINE_MISSING"}

    low_fulfilled_order = {
        **order,
        "lineItems": [{"lineItemId": "l1", "productId": "PRODUCT#butter", "quantity": 5, "fulfilledQuantity": 2}],
    }
    with pytest.raises(AppError) as low_exc:
        orders.plan_fulfillment_reversal(
            low_fulfilled_order,
            target_fulfillment_id="f1",
            actor_account_id="a",
            actor_label="A",
            created_at="2026-10-10T16:00:00Z",
            reason="Correction",
            reversal_id="r2",
            movement_id="m2",
        )
    assert low_exc.value.error_code == ErrorCode.CONFLICT
    assert low_exc.value.details == {"subcode": "INSUFFICIENT_FULFILLED_QUANTITY"}


def test_project_unit_order_redacted_allowlist() -> None:
    raw_order: dict[str, Any] = {
        "orderId": "ORDER#1",
        "campaignId": "CAMPAIGN#1",
        "profileId": "PROFILE#1",
        "sellerName": "",
        "unitId": "UNIT#u1",
        "unitCampaignId": "UC#uc1",
        "orderDate": "2026-10-10",
        "status": "OPEN",
        "fulfillmentVersion": Decimal("2"),
        "totalAmountCents": Decimal("6000"),
        "customerName": "Secret Buyer",
        "customerPhone": "+15551234567",
        "customerEmail": "buyer@example.com",
        "customerAddress": {"street": "123 Main"},
        "notes": "Leave on porch",
        "receiptToken": "secret-token",
        "lineItems": [
            {
                "lineItemId": "l1",
                "productId": "PRODUCT#butter",
                "productName": "Butter",
                "quantity": Decimal("3"),
                "fulfilledQuantity": Decimal("5"),
                "customerName": "Nested Secret",
                "pricePerUnitCents": 2000,
                "subtotalCents": 6000,
            }
        ],
        "fulfillments": [
            {
                "fulfillmentId": "f1",
                "recordType": "FULFILLMENT",
                "lineItemId": "l1",
                "productId": "PRODUCT#butter",
                "quantity": Decimal("3"),
                "source": "SCOUT_CUSTODY",
                "movementId": "m1",
                "actorAccountId": "ACCOUNT#1",
                "actorLabel": "Parent",
                "createdAt": "2026-10-10T12:00:00Z",
                "reason": "Custody sale",
                "notes": "secret-note",
            },
            {
                "fulfillmentId": "r1",
                "recordType": "REVERSAL",
                "reversalOfFulfillmentId": "f1",
                "lineItemId": "l1",
                "productId": "PRODUCT#butter",
                "quantity": 3,
                "source": "SCOUT_CUSTODY",
                "movementId": "m2",
                "actorAccountId": "ACCOUNT#1",
                "actorLabel": "Parent",
                "createdAt": "2026-10-10T13:00:00Z",
                "reason": "Undo",
            },
        ],
    }

    projected = orders.project_unit_order_redacted(raw_order, seller_name_fallback="Avery")
    assert set(projected.keys()) == {
        "orderId",
        "profileId",
        "campaignId",
        "sellerName",
        "unitId",
        "unitCampaignId",
        "orderDate",
        "fulfillmentVersion",
        "lineItems",
        "fulfillments",
    }
    assert projected["sellerName"] == "Avery"
    assert projected["unitId"] == "UNIT#u1"
    assert projected["unitCampaignId"] == "UC#uc1"
    assert projected["fulfillmentVersion"] == 2
    assert "status" not in projected
    assert "totalAmountCents" not in projected
    assert projected["lineItems"] == [
        {
            "lineItemId": "l1",
            "productId": "PRODUCT#butter",
            "productName": "Butter",
            "quantity": 3,
            "fulfilledQuantity": 5,
            "remainingQuantity": 0,
        }
    ]
    assert set(projected["fulfillments"][0].keys()) == {
        "fulfillmentId",
        "recordType",
        "lineItemId",
        "productId",
        "quantity",
        "source",
        "movementId",
        "actorAccountId",
        "actorLabel",
        "createdAt",
        "reason",
    }
    assert projected["fulfillments"][0]["quantity"] == 3
    assert projected["fulfillments"][1]["reversalOfFulfillmentId"] == "f1"

    rendered = str(projected)
    for forbidden in (
        "customerName",
        "customerPhone",
        "customerEmail",
        "customerAddress",
        "notes",
        "receiptToken",
        "Secret Buyer",
        "Nested Secret",
        "secret-note",
        "secret-token",
    ):
        assert forbidden not in rendered

    # Explicit non-int/bool coverage for _as_int default handling and non-mapping line filtering.
    coerced = orders.project_unit_order_redacted(
        {"lineItems": ["ignored", {"quantity": True, "fulfilledQuantity": Decimal("1.5")}], "sellerName": "Blake"}
    )
    assert coerced["sellerName"] == "Blake"
    assert coerced["lineItems"][0]["quantity"] == 0
    assert coerced["lineItems"][0]["fulfilledQuantity"] == 0
