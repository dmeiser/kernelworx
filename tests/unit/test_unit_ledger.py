from __future__ import annotations

from decimal import Decimal
from typing import Any

import boto3
import pytest
from boto3.dynamodb.conditions import Key

from src.domain import inventory as inv_d
from src.storage import unit_ledger as ledger
from src.storage.uow import TransactUnitOfWork
from src.utils.dynamodb import tables
from src.utils.errors import AppError, ErrorCode

UC_PK = "UC#ledger-1"
BUTTER = "PRODUCT#butter"
SCOUT_1 = "PROFILE#scout-1"
CAMP_1 = "CAMPAIGN#camp-1"


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any) -> None:
    pass


def _ddb_ledger() -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-unit-campaign-ledger-ue1-dev")


def test_scalar_and_key_helpers() -> None:
    assert ledger.as_int(True, 9) == 9
    assert ledger.as_int(False, 9) == 9
    assert ledger.as_int(5) == 5
    assert ledger.as_int(Decimal("12")) == 12
    assert ledger.as_int(Decimal("12.5"), 3) == 3
    assert ledger.as_int("not-int", 4) == 4
    assert ledger.utc_now_iso().endswith("Z")
    assert ledger.balance_sk(BUTTER) == f"BAL#{BUTTER}"
    assert ledger.custody_sk(SCOUT_1, BUTTER) == f"CUSTODY#{SCOUT_1}#{BUTTER}"
    assert ledger.movement_sk("2026-10-01T00:00:00Z", "m1") == "MOV#2026-10-01T00:00:00Z#m1"


def test_read_prefix_and_parse_product_id_helpers() -> None:
    assert ledger.get_ledger_item(UC_PK, ledger.balance_sk(BUTTER)) is None
    assert ledger.balance_from_item(BUTTER, None) == inv_d.ProductBalance(product_id=BUTTER)
    assert ledger.custody_item_version(None) == 0
    assert ledger.custody_item_version({"version": Decimal("3")}) == 3

    _ddb_ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": ledger.balance_sk(BUTTER),
            "kernelPhysicalQty": 5,
            "soldInPossessionQty": 1,
            "councilOnOrderQty": 2,
            "version": 4,
        }
    )
    _ddb_ledger().put_item(Item={"pk": UC_PK, "sk": "MOV#2026-10-01T00:00:00Z#m1", "movementId": "m1"})

    item = ledger.get_ledger_item(UC_PK, ledger.balance_sk(BUTTER))
    assert item is not None
    assert ledger.balance_from_item(BUTTER, item) == inv_d.ProductBalance(BUTTER, 5, 1, 2, 4)
    assert [row["sk"] for row in ledger.query_ledger_prefix(UC_PK, "BAL#")] == [ledger.balance_sk(BUTTER)]

    assert ledger.parse_product_id_from_sk(f"BAL#{BUTTER}", "BAL#") == BUTTER
    assert ledger.parse_product_id_from_sk("BAL#", "BAL#") == ""
    assert ledger.parse_product_id_from_sk(f"ALLOC#{BUTTER}#ss-1", "ALLOC#") == BUTTER
    assert ledger.parse_product_id_from_sk(f"ALLOC#{BUTTER}#EVENT#ss-1", "ALLOC#") == BUTTER
    assert ledger.parse_product_id_from_sk("ALLOC#plain#ss-1", "ALLOC#") == "plain"
    assert ledger.parse_product_id_from_sk("ALLOC#no-hash", "ALLOC#") == ""
    assert ledger.parse_product_id_from_sk(f"ALLOC#{BUTTER}#", "ALLOC#") == ""
    assert ledger.parse_product_id_from_sk("ALLOC##ss-1", "ALLOC#") == ""
    assert ledger.parse_product_id_from_sk(f"BAL#{BUTTER}", "ALLOC#") == ""
    assert ledger.parse_product_id_from_sk("CUSTODY#p#x", "CUSTODY#") == ""


def test_partition_ledger_rows_falls_back_to_sk_product_id() -> None:
    rows = [
        {"pk": UC_PK, "sk": f"BAL#{BUTTER}", "kernelPhysicalQty": 8, "version": 2},
        {"pk": UC_PK, "sk": f"ALLOC#{BUTTER}#ss-1", "status": "OPEN", "remainingQty": 3},
        {"pk": UC_PK, "sk": f"ALLOC#{BUTTER}#EVENT#ss-2", "status": "OPEN", "remainingQty": 2},
        {"pk": UC_PK, "sk": f"ALLOC#{BUTTER}#ss-3", "status": "RELEASED", "remainingQty": 99},
        {
            "pk": UC_PK,
            "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}",
            "productId": BUTTER,
            "profileId": SCOUT_1,
            "withScoutQty": 1,
        },
        {"pk": UC_PK, "sk": "WE_OWE#w1", "productId": BUTTER, "status": "OPEN", "remainingQty": 4, "reservedQty": 1},
        {"pk": UC_PK, "sk": "WE_OWE#w2", "productId": BUTTER, "status": "CLOSED", "remainingQty": 7, "reservedQty": 0},
        {"pk": UC_PK, "sk": "OTHER#1", "productId": BUTTER, "status": "OPEN"},
        {"pk": UC_PK, "sk": "MOV#2026-10-01#m1"},
    ]
    balances, custody_rows, assigned_open, we_owe_remaining, we_owe_reserved = ledger.partition_ledger_rows(rows)
    assert balances == {BUTTER: inv_d.ProductBalance(BUTTER, 8, 0, 0, 2)}
    assert len(custody_rows) == 1
    assert assigned_open == {BUTTER: 5}
    assert we_owe_remaining == {BUTTER: 4}
    assert we_owe_reserved == {BUTTER: 1}


def test_movement_item_uses_scout_profile_id_and_keeps_gsi_sparse() -> None:
    mov = ledger.build_movement_item(
        unit_campaign_pk=UC_PK,
        movement_type="CUSTODY_ISSUE",
        product_id=BUTTER,
        quantity_delta=-2,
        actor_account_id="ACCOUNT#a1",
        actor_label="admin@example.com",
        reason="Issued",
        occurred_at="2026-10-01T00:00:00.000000Z",
        movement_id="m-fixed",
        profile_id=SCOUT_1,
        order_id="",
        line_item_id=None,
        fulfillment_id="f-1",
        source="SCOUT_CUSTODY",
        new_council_on_order_qty=0,
    )
    assert mov["scoutProfileId"] == SCOUT_1
    assert "profileId" not in mov
    assert "orderId" not in mov
    assert "lineItemId" not in mov
    assert mov["fulfillmentId"] == "f-1"
    assert mov["source"] == "SCOUT_CUSTODY"
    assert mov["newCouncilOnOrderQty"] == 0

    _ddb_ledger().put_item(Item=mov)
    gsi_rows = _ddb_ledger().query(
        IndexName="profileId-sk-index",
        KeyConditionExpression=Key("profileId").eq(SCOUT_1),
    )["Items"]
    assert gsi_rows == []

    formatted = ledger.format_movement(mov)
    assert formatted["profileId"] == SCOUT_1
    assert formatted["fulfillmentId"] == "f-1"
    assert formatted["source"] == "SCOUT_CUSTODY"
    assert formatted["newCouncilOnOrderQty"] == 0
    assert "orderId" not in formatted

    legacy = {
        **{
            k: v
            for k, v in mov.items()
            if k not in {"scoutProfileId", "fulfillmentId", "source", "newCouncilOnOrderQty"}
        },
        "profileId": "PROFILE#legacy",
    }
    assert ledger.format_movement(legacy)["profileId"] == "PROFILE#legacy"

    bare = ledger.build_movement_item(
        unit_campaign_pk=UC_PK,
        movement_type="RECEIPT",
        product_id=BUTTER,
        quantity_delta=3,
        actor_account_id="ACCOUNT#a1",
        actor_label="admin@example.com",
        reason="",
        occurred_at="2026-10-02T00:00:00.000000Z",
        profile_id="",
    )
    assert "scoutProfileId" not in bare
    assert "profileId" not in bare
    assert "profileId" not in ledger.format_movement(bare)


def test_assertions_uow_idempotency_and_custody_key_mismatch() -> None:
    assert ledger.check_idempotency_replay("ACCOUNT#a", "op", UC_PK, None, {}) is None
    assert ledger.check_idempotency_replay("ACCOUNT#a", "op", UC_PK, "k1", {"x": 1}) is None

    uow = TransactUnitOfWork()
    bal_put = ledger.append_balance_put(
        uow, UC_PK, BUTTER, kernel_physical_qty=4, council_on_order_qty=1, now="2026-10-01T00:00:00Z"
    )
    custody_put = ledger.append_custody_put(uow, UC_PK, SCOUT_1, CAMP_1, BUTTER, quantity=2, now="2026-10-01T00:00:00Z")
    assert ledger.commit_uow(
        uow,
        actor_id="ACCOUNT#a",
        operation="op",
        unit_campaign_pk=UC_PK,
        idempotency_key="k1",
        payload={"x": 1},
        result_payload={"balance": bal_put, "custody": custody_put},
    ) == {"balance": bal_put, "custody": custody_put}
    assert ledger.check_idempotency_replay("ACCOUNT#a", "op", UC_PK, "k1", {"x": 1}) == {
        "balance": bal_put,
        "custody": custody_put,
    }

    balance = ledger.balance_from_item(BUTTER, ledger.get_ledger_item(UC_PK, ledger.balance_sk(BUTTER)))
    ledger.assert_version_matches(balance.version, 1)
    with pytest.raises(AppError) as ver_exc:
        ledger.assert_version_matches(balance.version, 2)
    assert ver_exc.value.error_code == ErrorCode.CONFLICT

    ledger.assert_sellable_available(balance, 4)
    with pytest.raises(AppError) as stock_exc:
        ledger.assert_sellable_available(balance, 5)
    assert stock_exc.value.details["subcode"] == "INSUFFICIENT_SELLABLE_STOCK"

    uow2 = TransactUnitOfWork()
    updated_bal = ledger.append_balance_delta_update(
        uow2, UC_PK, balance, quantity_delta=-1, now="2026-10-02T00:00:00Z"
    )
    custody = ledger.load_custody_for_return(UC_PK, SCOUT_1, BUTTER, 2)
    updated_custody = ledger.append_custody_delta_update(
        uow2, UC_PK, custody, quantity_delta=-1, now="2026-10-02T00:00:00Z"
    )
    ledger.commit_uow(
        uow2,
        actor_id="ACCOUNT#a",
        operation="op2",
        unit_campaign_pk=UC_PK,
        idempotency_key=None,
        payload={},
        result_payload={"balance": updated_bal, "custody": updated_custody},
    )
    assert updated_bal["kernelPhysicalQty"] == 3
    assert updated_custody["withScoutQty"] == 1

    uow3 = TransactUnitOfWork()
    bal2 = ledger.balance_from_item(BUTTER, ledger.get_ledger_item(UC_PK, ledger.balance_sk(BUTTER)))
    ledger.append_balance_delta_update(uow3, UC_PK, bal2, quantity_delta=2, now="2026-10-03T00:00:00Z")
    custody2 = ledger.load_custody_for_return(UC_PK, SCOUT_1, BUTTER, 1)
    ledger.append_custody_delta_update(uow3, UC_PK, custody2, quantity_delta=1, now="2026-10-03T00:00:00Z")
    uow3.commit()

    with pytest.raises(AppError) as missing_exc:
        ledger.load_custody_for_return(UC_PK, "PROFILE#nobody", BUTTER, 1)
    assert missing_exc.value.details["subcode"] == "INSUFFICIENT_CUSTODY_STOCK"

    with pytest.raises(AppError) as short_exc:
        ledger.load_custody_for_return(UC_PK, SCOUT_1, BUTTER, 99)
    assert short_exc.value.details["subcode"] == "INSUFFICIENT_CUSTODY_STOCK"

    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": UC_PK,
            "sk": ledger.custody_sk("PROFILE#bad", BUTTER),
            "profileId": "PROFILE#other",
            "productId": BUTTER,
            "withScoutQty": 5,
            "version": 1,
        }
    )
    with pytest.raises(AppError) as mismatch_exc:
        ledger.load_custody_for_return(UC_PK, "PROFILE#bad", BUTTER, 1)
    assert mismatch_exc.value.details["subcode"] == "CUSTODY_MISMATCH"
