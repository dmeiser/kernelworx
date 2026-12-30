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
    assert ledger.alloc_sk(BUTTER, "ss-1") == f"ALLOC#{BUTTER}#EVENT#ss-1"
    assert ledger.alloc_sk("butter", "EVENT#ss-1") == f"ALLOC#{BUTTER}#EVENT#ss-1"
    assert ledger.event_sk("ss-1") == "EVENT#ss-1"
    assert ledger.event_sk("EVENT#ss-1") == "EVENT#ss-1"
    assert ledger.event_lookup_pk("ss-1") == "EVENT_LOOKUP#EVENT#ss-1"
    assert ledger.signup_sk("ss-1", "slot-1", SCOUT_1) == f"SIGNUP#EVENT#ss-1#SLOT#slot-1#{SCOUT_1}"
    assert ledger.scout_commit_pk("scout-1") == f"SCOUT_COMMIT#{SCOUT_1}"
    assert ledger.scout_commit_sk("2026-10-10T09:00:00Z", "ss-1", "slot-1") == (
        "COMMIT#2026-10-10T09:00:00Z#EVENT#ss-1#SLOT#slot-1"
    )
    assert ledger.sale_sk("ss-1", "sale-1") == "SALE#EVENT#ss-1#SALE#sale-1"
    assert ledger.we_owe_sk("w1") == "WE_OWE#w1"
    assert ledger.we_owe_sk("WE_OWE#w1") == "WE_OWE#w1"
    assert ledger.we_owe_lookup_pk("w1") == "WE_OWE_LOOKUP#WE_OWE#w1"
    assert ledger.finalization_sk("ss-1", 1) == "FINAL#EVENT#ss-1#000001"
    assert ledger.finalization_sk("EVENT#ss-1", 42) == "FINAL#EVENT#ss-1#000042"
    assert ledger.credit_summary_sk("camp-1") == f"CREDIT_SUMMARY#{CAMP_1}"

    for bad_builder in (
        lambda: ledger.event_sk(""),
        lambda: ledger.event_sk("EVENT#"),
        lambda: ledger.event_sk("EVENT#EVENT#ss-1"),
        lambda: ledger.event_sk("a/b"),
        lambda: ledger.event_sk(123),  # type: ignore[arg-type]
        lambda: ledger.scout_commit_sk("bad#ts", "ss-1", "slot-1"),
        lambda: ledger.scout_commit_sk(123, "ss-1", "slot-1"),  # type: ignore[arg-type]
        lambda: ledger.finalization_sk("ss-1", 0),
        lambda: ledger.finalization_sk("ss-1", -1),
        lambda: ledger.finalization_sk("ss-1", True),
        lambda: ledger.finalization_sk("ss-1", "1"),  # type: ignore[arg-type]
    ):
        with pytest.raises(AppError) as bad_exc:
            bad_builder()
        assert bad_exc.value.error_code == ErrorCode.INVALID_INPUT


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
    assert ledger.parse_product_id_from_sk("ALLOC#EVENT#ss-1", "ALLOC#") == ""
    assert ledger.parse_product_id_from_sk(f"ALLOC#{BUTTER}#EVENT#", "ALLOC#") == ""
    assert ledger.parse_product_id_from_sk("ALLOC#PRODUCT##EVENT#ss-1", "ALLOC#") == ""
    assert ledger.parse_product_id_from_sk(f"ALLOC#{BUTTER}", "ALLOC#") == ""
    assert ledger.parse_product_id_from_sk("ALLOC#plain#EVENT#", "ALLOC#") == ""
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
    assert ledger.prepare_idempotency_check("ACCOUNT#a", "op", UC_PK, None, {}) is None
    assert (
        ck := ledger.prepare_idempotency_check("ACCOUNT#a", "op", UC_PK, "k1", {"x": 1})
    ) is not None and ck.replay is None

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
    replayed = ledger.prepare_idempotency_check("ACCOUNT#a", "op", UC_PK, "k1", {"x": 1})
    assert replayed is not None and replayed.replay == {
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
    custody = ledger.load_custody_for_debit(UC_PK, SCOUT_1, BUTTER, 2)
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
    custody2 = ledger.load_custody_for_debit(UC_PK, SCOUT_1, BUTTER, 1)
    ledger.append_custody_delta_update(uow3, UC_PK, custody2, quantity_delta=1, now="2026-10-03T00:00:00Z")
    uow3.commit()

    with pytest.raises(AppError) as missing_exc:
        ledger.load_custody_for_debit(UC_PK, "PROFILE#nobody", BUTTER, 1)
    assert missing_exc.value.details["subcode"] == "INSUFFICIENT_CUSTODY_STOCK"

    with pytest.raises(AppError) as short_exc:
        ledger.load_custody_for_debit(UC_PK, SCOUT_1, BUTTER, 99)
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
        ledger.load_custody_for_debit(UC_PK, "PROFILE#bad", BUTTER, 1)
    assert mismatch_exc.value.details["subcode"] == "CUSTODY_MISMATCH"


def test_prepare_idempotency_check_avoids_duplicate_get(monkeypatch: pytest.MonkeyPatch) -> None:
    get_calls: list[dict[str, Any]] = []
    orig_get = tables.unit_campaign_ledger.get_item

    def _recording_get(**kwargs: Any) -> Any:
        get_calls.append(kwargs)
        return orig_get(**kwargs)

    # Record client-level get_item calls since IdempotencyGuard uses the low-level client.
    client = ledger.IdempotencyGuard(tables.unit_campaign_ledger.table_name)._client()
    orig_client_get = client.get_item

    def _recording_client_get(**kwargs: Any) -> Any:
        get_calls.append(kwargs)
        return orig_client_get(**kwargs)

    monkeypatch.setattr(client, "get_item", _recording_client_get)
    assert ledger.prepare_idempotency_check("ACCOUNT#a", "op", UC_PK, None, {}) is None
    checked = ledger.prepare_idempotency_check("ACCOUNT#a", "op", UC_PK, "fast-1", {"x": 2})
    assert checked is not None
    assert checked.replay is None
    assert len(get_calls) == 1

    uow = TransactUnitOfWork()
    ledger.append_balance_put(uow, UC_PK, BUTTER, kernel_physical_qty=1, council_on_order_qty=0, now="2026-10-01Z")
    res = ledger.commit_uow(
        uow,
        actor_id="ACCOUNT#a",
        operation="op",
        unit_campaign_pk=UC_PK,
        idempotency_key="fast-1",
        payload={"x": 2},
        result_payload={"ok": True},
        idempotency_check=checked,
    )
    assert res == {"ok": True}
    assert len(get_calls) == 1


def test_confirm_positive_custody_for_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ledger.confirm_positive_custody_for_profile("") is False
    assert ledger.confirm_positive_custody_for_profile("PROFILE#") is False
    assert ledger.confirm_positive_custody_for_profile(SCOUT_1) is False

    # Stale GSI row reporting positive qty while base table is 0 -> False.
    stale_row = {"pk": UC_PK, "sk": ledger.custody_sk(SCOUT_1, BUTTER), "profileId": SCOUT_1, "withScoutQty": 3}
    zero_row = {
        "pk": UC_PK,
        "sk": ledger.custody_sk(SCOUT_1, "PRODUCT#zero"),
        "profileId": SCOUT_1,
        "withScoutQty": 0,
    }
    _ddb_ledger().put_item(Item={**stale_row, "withScoutQty": 0})
    monkeypatch.setattr(ledger, "query_all_items", lambda _t, _kw: [zero_row, stale_row])
    assert ledger.confirm_positive_custody_for_profile(SCOUT_1) is False

    # Missing base-table row -> False.
    _ddb_ledger().delete_item(Key={"pk": UC_PK, "sk": stale_row["sk"]})
    assert ledger.confirm_positive_custody_for_profile(SCOUT_1) is False

    # Legacy positive row without campaignId fails closed (blocks deletion) even when scoped by campaign_id.
    _ddb_ledger().put_item(Item=stale_row)
    assert ledger.confirm_positive_custody_for_profile("scout-1") is True
    assert ledger.confirm_positive_custody_for_profile(SCOUT_1, campaign_id=CAMP_1) is True

    # Live positive row with matching campaignId -> True; mismatched campaignId respects unit_campaign_id pk match.
    scoped_row = {**stale_row, "campaignId": CAMP_1}
    _ddb_ledger().put_item(Item=scoped_row)
    monkeypatch.setattr(ledger, "query_all_items", lambda _t, _kw: [scoped_row])
    assert ledger.confirm_positive_custody_for_profile(SCOUT_1, campaign_id="camp-1") is True
    assert ledger.confirm_positive_custody_for_profile(SCOUT_1, campaign_id="camp-other") is False
    assert (
        ledger.confirm_positive_custody_for_profile(SCOUT_1, campaign_id="camp-other", unit_campaign_id=UC_PK) is True
    )


def test_sec3_and_func7_key_builders_and_movement_fields() -> None:
    assert ledger.balance_sk("PROD#butter") == "BAL#PROD#butter"
    assert ledger.custody_sk("scout-1", "PROD#butter") == "CUSTODY#PROFILE#scout-1#PROD#butter"
    for bad_pid in ("", "   ", "PROD#", "PRODUCT#a#b", "PROD#a/b", "PROD#a\\b", "a\x00b", 123):
        with pytest.raises(AppError) as exc:
            ledger.balance_sk(bad_pid)  # type: ignore[arg-type]
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
    with pytest.raises(AppError) as profile_exc:
        ledger.custody_sk("PROFILE#a#b", BUTTER)
    assert profile_exc.value.error_code == ErrorCode.INVALID_INPUT

    mov = ledger.build_movement_item(
        unit_campaign_pk=UC_PK,
        movement_type="WE_OWE_CANCEL",
        product_id=BUTTER,
        quantity_delta=0,
        actor_account_id="ACCOUNT#a1",
        actor_label="admin@example.com",
        reason="Cancelled",
        occurred_at="2026-10-03T00:00:00.000000Z",
        show_and_sell_id="EVENT#e1",
        sale_id="SALE#s1",
        we_owe_id="WE_OWE#w1",
    )
    fmt = ledger.format_movement(mov)
    assert fmt["showAndSellId"] == "EVENT#e1"
    assert fmt["saleId"] == "SALE#s1"
    assert fmt["weOweId"] == "WE_OWE#w1"
    assert fmt["quantityDelta"] == 0
    assert (fmt["physicalDelta"], fmt["soldInPossessionDelta"], fmt["councilOnOrderDelta"], fmt["custodyDelta"]) == (
        0,
        0,
        0,
        0,
    )


def test_catalog_and_member_read_helpers() -> None:
    assert ledger.batch_get_ledger_items(UC_PK, []) == []
    tables.catalogs.put_item(
        Item={
            "catalogId": "CATALOG#ledger-cat",
            "products": [
                {"productId": BUTTER, "name": "Butter"},
                {"name": "No id"},
                "not-a-mapping",
            ],
        }
    )
    loaded = ledger.load_catalog("CATALOG#ledger-cat")
    assert ledger.catalog_products_map(loaded) == {BUTTER: {"productId": BUTTER, "name": "Butter"}}
    assert ledger.load_catalog_products("CATALOG#ledger-cat") == {BUTTER: {"productId": BUTTER, "name": "Butter"}}
    assert ledger.catalog_products_map({}) == {}

    with pytest.raises(AppError) as missing_cat:
        ledger.load_catalog("CATALOG#missing-ledger")
    assert missing_cat.value.error_code == ErrorCode.NOT_FOUND

    tables.units.put_item(Item={"pk": UC_PK, "sk": f"MEMBER#{SCOUT_1}", "profileId": SCOUT_1})
    tables.units.put_item(Item={"pk": UC_PK, "sk": "METADATA"})
    members = ledger.load_uc_members(UC_PK)
    assert [m["sk"] for m in members] == [f"MEMBER#{SCOUT_1}"]


def test_batch_get_and_append_guard_bump() -> None:
    uow_create = TransactUnitOfWork()
    ledger.append_guard_bump(uow_create, UC_PK, "GUARD#1", None, "2026-10-01T00:00:00Z", create_attrs={"kind": "guard"})
    uow_create.commit()
    first = ledger.get_ledger_item(UC_PK, "GUARD#1")
    assert first is not None and first["version"] == 1

    uow_update = TransactUnitOfWork()
    ledger.append_guard_bump(uow_update, UC_PK, "GUARD#1", first, "2026-10-02T00:00:00Z")
    uow_update.commit()
    second = ledger.get_ledger_item(UC_PK, "GUARD#1")
    assert second is not None and second["version"] == 2

    rows = ledger.batch_get_ledger_items(UC_PK, ["GUARD#1", "GUARD#missing"])
    assert [r["sk"] for r in rows] == ["GUARD#1"]


def test_load_open_allocations_and_assert_unassigned_available() -> None:
    for sk, attrs in (
        (ledger.alloc_sk(BUTTER, "ss-1"), {"status": "OPEN", "remainingQty": 4}),
        (ledger.alloc_sk(BUTTER, "ss-2"), {"status": "OPEN", "remainingQty": 3, "productId": BUTTER}),
        (ledger.alloc_sk(BUTTER, "ss-3"), {"status": "OPEN", "remainingQty": -2, "productId": BUTTER}),
        (ledger.alloc_sk(BUTTER, "ss-4"), {"status": "RELEASED", "remainingQty": 50, "productId": BUTTER}),
        (ledger.alloc_sk("PRODUCT#other", "ss-5"), {"status": "OPEN", "remainingQty": 20}),
    ):
        _ddb_ledger().put_item(Item={"pk": UC_PK, "sk": sk, "version": 1, **attrs})

    total, matched = ledger.load_open_allocations_for_product(UC_PK, BUTTER)
    assert total == 7
    assert len(matched) == 3
    assert all(row["status"] == "OPEN" for row in matched)
    assert ledger.load_open_allocations_for_product(UC_PK, "PRODUCT#none") == (0, [])

    balance = inv_d.ProductBalance(BUTTER, kernel_physical_qty=10, sold_in_possession_qty=2)
    ledger.assert_unassigned_available(balance, 3, 5)
    ledger.assert_unassigned_available(balance, -4, 8)

    with pytest.raises(AppError) as sellable_exc:
        ledger.assert_unassigned_available(balance, 0, 9)
    assert sellable_exc.value.details == {"subcode": "INSUFFICIENT_SELLABLE_STOCK"}

    with pytest.raises(AppError) as unassigned_exc:
        ledger.assert_unassigned_available(balance, 30, 1)
    assert unassigned_exc.value.error_code == ErrorCode.CONFLICT
    assert unassigned_exc.value.details == {"subcode": "INSUFFICIENT_UNASSIGNED_STOCK"}


def test_append_open_alloc_condition_checks() -> None:
    sk_a = ledger.alloc_sk(BUTTER, "ss-ca")
    sk_b = ledger.alloc_sk(BUTTER, "ss-cb")
    _ddb_ledger().put_item(Item={"pk": UC_PK, "sk": sk_a, "status": "OPEN", "remainingQty": 4, "version": 3})
    _ddb_ledger().put_item(Item={"pk": UC_PK, "sk": sk_b, "status": "OPEN", "remainingQty": 1, "version": Decimal("2")})
    _, rows = ledger.load_open_allocations_for_product(UC_PK, BUTTER)

    empty_uow = TransactUnitOfWork()
    ledger.append_open_alloc_condition_checks(empty_uow, UC_PK, [])
    ledger.append_open_alloc_condition_checks(empty_uow, UC_PK, rows)
    empty_uow.commit()

    _ddb_ledger().update_item(
        Key={"pk": UC_PK, "sk": sk_a},
        UpdateExpression="SET remainingQty = :r",
        ExpressionAttributeValues={":r": 5},
    )
    stale_uow = TransactUnitOfWork()
    ledger.append_open_alloc_condition_checks(stale_uow, UC_PK, rows)
    with pytest.raises(AppError) as conflict_exc:
        stale_uow.commit()
    assert conflict_exc.value.error_code == ErrorCode.CONFLICT


def test_movement_bucket_delta_overrides_and_legacy_fallback() -> None:
    derived_mov = ledger.build_movement_item(
        unit_campaign_pk=UC_PK,
        movement_type="CUSTODY_ISSUE",
        product_id=BUTTER,
        quantity_delta=-3,
        actor_account_id="ACCOUNT#a1",
        actor_label="admin",
        reason="",
        occurred_at="2026-10-04T00:00:00Z",
        movement_id="m-derived",
    )
    assert (derived_mov["physicalDelta"], derived_mov["custodyDelta"]) == (-3, 3)

    override_mov = ledger.build_movement_item(
        unit_campaign_pk=UC_PK,
        movement_type="CUSTODY_ISSUE",
        product_id=BUTTER,
        quantity_delta=-3,
        actor_account_id="ACCOUNT#a1",
        actor_label="admin",
        reason="",
        occurred_at="2026-10-04T00:00:00Z",
        movement_id="m-override",
        physical_delta=7,
        custody_delta=0,
    )
    assert (override_mov["physicalDelta"], override_mov["soldInPossessionDelta"]) == (7, 0)
    assert (override_mov["councilOnOrderDelta"], override_mov["custodyDelta"]) == (0, 0)
    assert ledger.format_movement(override_mov)["physicalDelta"] == 7

    legacy_rev = {
        "movementId": "m-leg-1",
        "unitCampaignId": UC_PK,
        "movementType": "ORDER_FULFILLMENT_REVERSAL",
        "productId": BUTTER,
        "quantityDelta": -2,
        "source": "KERNEL_STOCK",
    }
    legacy_fmt = ledger.format_movement(legacy_rev)
    assert (legacy_fmt["physicalDelta"], legacy_fmt["soldInPossessionDelta"]) == (-2, 0)
    assert (legacy_fmt["councilOnOrderDelta"], legacy_fmt["custodyDelta"]) == (0, 0)

    partial_legacy = {
        **legacy_rev,
        "movementType": "CUSTODY_ISSUE",
        "quantityDelta": 4,
        "source": "",
        "physicalDelta": 99,
        "soldInPossessionDelta": None,
    }
    partial_fmt = ledger.format_movement(partial_legacy)
    assert partial_fmt["physicalDelta"] == 99
    assert partial_fmt["soldInPossessionDelta"] == 0
    assert partial_fmt["custodyDelta"] == -4
