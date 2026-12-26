from __future__ import annotations

from typing import Any, Dict, List, cast

import pytest
from botocore.exceptions import ClientError

from src.handlers.unit_operations import (
    DEACTIVATE_PAYMENT_METHOD_FIELD,
)
from src.utils.dynamodb import get_dynamodb_client
from src.utils.errors import AppError, ErrorCode
from src.utils.sale_payment_models import (
    CUSTOM_METHOD_CODE_PREFIX,
    OTHER_DETAILS_MAX_CHARS,
    build_payment_method_snapshot,
    builtin_payment_method_snapshot,
    custom_method_id,
    expected_cash_cents,
    normalize_method_code,
    normalize_other_details,
    payment_method_condition_action,
    resolve_sale_payment,
    sale_payment_decision,
)
from src.utils.unit_payment_models import build_payment_item, payment_key
from tests.unit.show_sell_fixtures import account_id, dispatch_unit_event, grant_item, unit_item, unit_operation_event

AVERY = account_id("Avery")

PACK_ID = "unit-pack-3149-aurora"
TROOP_ID = "unit-troop-7150-boulder"

WISE_ID = "9f0d7c31-6b1e-4f0a-9e2c-2a7c4f1b8d30"
CASH_BOX_ID = "4b2a1c98-77e5-4d0f-9b31-6d5a0e8c2f14"
NO_SUCH_ID = "00000000-0000-4000-8000-000000000000"


def _seed_units(units_table: Any) -> None:
    for unit_id, label, number in ((PACK_ID, "Pack", 3149), (TROOP_ID, "Troop", 7150)):
        units_table.put_item(Item=unit_item(unit_id, label, number, "Aurora", "CO", created_by=AVERY, admin_count=1))
        units_table.put_item(Item=grant_item(unit_id, AVERY, created_by=AVERY))


def _method(
    units_table: Any, unit_id: str, *, payment_method_id: str, display_name: str, is_active: bool = True
) -> Dict[str, Any]:
    item = build_payment_item(
        payment_method_id=payment_method_id,
        unit_id=unit_id,
        display_name=display_name,
        created_by_account_id=AVERY,
        now_iso="2026-11-21T18:00:00+00:00",
        is_active=is_active,
    )
    units_table.put_item(Item=item)
    return item


def _decision(units_table: Any, unit_id: str, method_code: Any, **kwargs: Any) -> Dict[str, Any]:
    return sale_payment_decision(unit_id=unit_id, method_code=method_code, **kwargs)


def _retire_method(units_table: Any, *, unit_id: str = PACK_ID, payment_method_id: str = WISE_ID) -> None:
    payload = dispatch_unit_event(
        unit_operation_event(
            DEACTIVATE_PAYMENT_METHOD_FIELD,
            "Avery",
            input={
                "unitId": unit_id,
                "paymentMethodId": payment_method_id,
                "version": {"expectedVersion": 1},
                "idempotency": {"idempotencyKey": f"retire-{payment_method_id}"},
            },
        ),
        None,
    )
    assert not (isinstance(payload, dict) and payload.get("__isError")), payload


def _commit_sale(units_table: Any, decision: Dict[str, Any]) -> None:
    snapshot = decision["snapshot"]
    transact_items: List[Dict[str, Any]] = [
        {
            "Put": {
                "TableName": units_table.table_name,
                "Item": {
                    "pk": {"S": f"UNIT#{PACK_ID}"},
                    "sk": {"S": "SALE#sale-1"},
                    "paymentMethodSnapshot": {
                        "M": {
                            "methodCode": {"S": snapshot["methodCode"]},
                            "displayName": {"S": snapshot["displayName"]},
                            **(
                                {"otherDetails": {"NULL": True}}
                                if snapshot["otherDetails"] is None
                                else {"otherDetails": {"S": snapshot["otherDetails"]}}
                            ),
                        }
                    },
                },
            }
        }
    ]
    if decision["condition"] is not None:
        transact_items.insert(0, {"ConditionCheck": decision["condition"]})
    get_dynamodb_client().transact_write_items(TransactItems=cast(Any, transact_items))


def _sale_rows(units_table: Any) -> Any:
    return [row for row in units_table.scan()["Items"] if str(row["sk"]).startswith("SALE#")]


def test_a_sale_names_a_builtin_by_code_however_the_picker_caps_it() -> None:
    for sent, code in (("cash", "CASH"), ("CHECK", "CHECK"), (" Other ", "OTHER")):
        assert normalize_method_code(sent) == code

    assert builtin_payment_method_snapshot("CASH", None) == {
        "methodCode": "CASH",
        "displayName": "Cash",
        "otherDetails": None,
    }
    assert builtin_payment_method_snapshot("OTHER", "a card")["displayName"] == "Other"


def test_a_code_that_names_no_method_is_refused_before_anything_is_read() -> None:
    for bad in ("paypal", "cash app", "custom", "", "   ", None, 7):
        with pytest.raises(AppError) as raised:
            normalize_method_code(bad)
        assert raised.value.error_code == ErrorCode.INVALID_INPUT
        assert raised.value.details["subcode"] in {"PAYMENT_METHOD_REQUIRED", "UNKNOWN_PAYMENT_METHOD_CODE"}


def test_a_custom_code_keeps_the_id_it_was_given() -> None:
    code = normalize_method_code(f"  {CUSTOM_METHOD_CODE_PREFIX}{WISE_ID} ")
    assert code == f"{CUSTOM_METHOD_CODE_PREFIX}{WISE_ID}"
    assert custom_method_id(code) == WISE_ID
    assert custom_method_id("CASH") is None

    for bad in (f"{CUSTOM_METHOD_CODE_PREFIX}   ", f"{CUSTOM_METHOD_CODE_PREFIX}{'x' * 101}"):
        with pytest.raises(AppError) as raised:
            normalize_method_code(bad)
        assert raised.value.error_code == ErrorCode.INVALID_INPUT


def test_a_sale_selects_a_custom_method_in_its_own_unit(units_table: Any) -> None:
    _seed_units(units_table)
    _method(units_table, PACK_ID, payment_method_id=WISE_ID, display_name="Wise")

    resolved = resolve_sale_payment(PACK_ID, f"{CUSTOM_METHOD_CODE_PREFIX}{WISE_ID}")
    assert resolved is not None and resolved["paymentMethodId"] == WISE_ID
    assert resolve_sale_payment(TROOP_ID, f"{CUSTOM_METHOD_CODE_PREFIX}{WISE_ID}") is None
    assert resolve_sale_payment(PACK_ID, "CASH") is None
    assert resolve_sale_payment(PACK_ID, f"{CUSTOM_METHOD_CODE_PREFIX}{NO_SUCH_ID}") is None

    with pytest.raises(AppError) as raised:
        _decision(units_table, TROOP_ID, f"{CUSTOM_METHOD_CODE_PREFIX}{WISE_ID}")
    assert raised.value.error_code == ErrorCode.NOT_FOUND


def test_the_snapshot_takes_the_servers_name_not_the_callers(units_table: Any) -> None:
    _seed_units(units_table)
    stored = _method(units_table, PACK_ID, payment_method_id=WISE_ID, display_name="Wise")

    decision = _decision(units_table, PACK_ID, f"{CUSTOM_METHOD_CODE_PREFIX}{WISE_ID}")
    assert decision["snapshot"] == {"methodCode": f"CUSTOM:{WISE_ID}", "displayName": "Wise", "otherDetails": None}

    units_table.update_item(
        Key=payment_key(PACK_ID, "wise"),
        UpdateExpression="SET #name = :name, #version = #version + :one",
        ExpressionAttributeNames={"#name": "displayName", "#version": "version"},
        ExpressionAttributeValues={":name": "Wise Wallet", ":one": 1},
    )

    assert decision["snapshot"]["displayName"] == "Wise"
    assert build_payment_method_snapshot(stored, "a note")["displayName"] == "Wise"


def test_other_requires_an_explanation_and_no_other_method_carries_one() -> None:
    note = "cash plus a check; the balance at the next meeting"
    assert normalize_other_details("OTHER", f"  {note}  ") == note
    assert normalize_other_details("CASH", None) is None
    assert normalize_other_details("CASH", "   ") is None

    for missing in (None, "", "   ", 7):
        with pytest.raises(AppError) as raised:
            normalize_other_details("OTHER", missing)
        assert raised.value.error_code == ErrorCode.INVALID_INPUT

    with pytest.raises(AppError) as raised:
        normalize_other_details("OTHER", "x" * (OTHER_DETAILS_MAX_CHARS + 1))
    assert raised.value.error_code == ErrorCode.INVALID_INPUT
    assert f"at most {OTHER_DETAILS_MAX_CHARS}" in raised.value.message

    for sent in ("cash now, check later", 7):
        with pytest.raises(AppError) as raised:
            normalize_other_details("CASH", sent)
        assert raised.value.error_code == ErrorCode.INVALID_INPUT
        assert raised.value.details["subcode"] == "OTHER_DETAILS_NOT_ALLOWED"


def test_a_sale_for_other_carries_its_note_into_the_snapshot(units_table: Any) -> None:
    _seed_units(units_table)
    decision = _decision(units_table, PACK_ID, "OTHER", other_details="half cash, half a check")

    assert decision["snapshot"] == {
        "methodCode": "OTHER",
        "displayName": "Other",
        "otherDetails": "half cash, half a check",
    }
    assert decision["condition"] is None


def test_a_retired_method_refuses_a_new_sale(units_table: Any) -> None:
    _seed_units(units_table)
    _method(units_table, PACK_ID, payment_method_id=WISE_ID, display_name="Wise", is_active=False)

    with pytest.raises(AppError) as raised:
        _decision(units_table, PACK_ID, f"{CUSTOM_METHOD_CODE_PREFIX}{WISE_ID}")
    assert raised.value.error_code == ErrorCode.CONFLICT
    assert raised.value.details["subcode"] == "PAYMENT_METHOD_NOT_ACTIVE"
    assert raised.value.details["paymentMethodId"] == WISE_ID


def test_a_correction_may_keep_the_method_a_sale_was_made_under(units_table: Any) -> None:
    _seed_units(units_table)
    _method(units_table, PACK_ID, payment_method_id=WISE_ID, display_name="Wise", is_active=False)

    decision = _decision(units_table, PACK_ID, f"CUSTOM:{WISE_ID}", require_active=False)

    assert decision["snapshot"]["displayName"] == "Wise"
    assert decision["condition"] is not None


def test_the_condition_names_the_method_row_the_snapshot_read(units_table: Any) -> None:
    _seed_units(units_table)
    _method(units_table, PACK_ID, payment_method_id=WISE_ID, display_name="Wise")
    row = resolve_sale_payment(PACK_ID, f"CUSTOM:{WISE_ID}")
    assert row is not None

    condition = payment_method_condition_action(row)

    assert condition["TableName"] == units_table.table_name
    assert condition["Key"] == {"pk": {"S": f"UNIT#{PACK_ID}"}, "sk": {"S": "PAYMENT#wise"}}
    assert (
        condition["ConditionExpression"]
        == "#version = :expectedVersion AND #paymentMethodId = :paymentMethodId AND #isActive = :isActive"
    )
    assert condition["ExpressionAttributeNames"] == {
        "#version": "version",
        "#paymentMethodId": "paymentMethodId",
        "#isActive": "isActive",
    }
    assert condition["ExpressionAttributeValues"] == {
        ":expectedVersion": {"N": "1"},
        ":paymentMethodId": {"S": WISE_ID},
        ":isActive": {"BOOL": True},
    }


def test_a_renamed_method_frees_the_name_for_another_methods_sale(units_table: Any) -> None:
    _seed_units(units_table)
    _method(units_table, PACK_ID, payment_method_id=WISE_ID, display_name="Wise")
    decision = _decision(units_table, PACK_ID, f"CUSTOM:{WISE_ID}")
    assert decision["condition"] is not None
    assert decision["snapshot"]["displayName"] == "Wise"

    _method(units_table, PACK_ID, payment_method_id=CASH_BOX_ID, display_name="Wise")

    with pytest.raises(ClientError) as cancelled:
        _commit_sale(units_table, decision)
    reasons = cancelled.value.response["CancellationReasons"]
    assert [reason["Code"] for reason in reasons] == ["ConditionalCheckFailed", "None"]
    assert _sale_rows(units_table) == []


def test_a_deactivation_after_the_read_cancels_the_sale_transaction(units_table: Any) -> None:
    _seed_units(units_table)
    _method(units_table, PACK_ID, payment_method_id=WISE_ID, display_name="Wise")
    decision = _decision(units_table, PACK_ID, f"CUSTOM:{WISE_ID}")
    assert decision["condition"] is not None
    assert decision["snapshot"]["displayName"] == "Wise"

    _retire_method(units_table)

    with pytest.raises(ClientError) as cancelled:
        _commit_sale(units_table, decision)
    reasons = cancelled.value.response["CancellationReasons"]
    assert [reason["Code"] for reason in reasons] == ["ConditionalCheckFailed", "None"]
    assert _sale_rows(units_table) == []

    with pytest.raises(AppError) as late:
        _decision(units_table, PACK_ID, f"CUSTOM:{WISE_ID}")
    assert late.value.error_code == ErrorCode.CONFLICT


def test_the_sale_transaction_commits_while_the_method_stays_as_read(units_table: Any) -> None:
    _seed_units(units_table)
    _method(units_table, PACK_ID, payment_method_id=WISE_ID, display_name="Wise")
    decision = _decision(units_table, PACK_ID, f"CUSTOM:{WISE_ID}")

    _commit_sale(units_table, decision)

    sale = _sale_rows(units_table)[0]
    assert sale["paymentMethodSnapshot"] == {
        "methodCode": f"CUSTOM:{WISE_ID}",
        "displayName": "Wise",
        "otherDetails": None,
    }
    method = units_table.get_item(Key=payment_key(PACK_ID, "wise"))["Item"]
    assert (method["version"], method["isActive"]) == (1, True)


def test_a_sale_on_a_builtin_needs_no_condition_to_hold(units_table: Any) -> None:
    _seed_units(units_table)
    decision = _decision(units_table, PACK_ID, "OTHER", other_details="a twenty and a five")
    assert decision["condition"] is None

    _commit_sale(units_table, decision)

    assert _sale_rows(units_table)[0]["paymentMethodSnapshot"] == {
        "methodCode": "OTHER",
        "displayName": "Other",
        "otherDetails": "a twenty and a five",
    }


def test_expected_cash_never_reads_the_display_text(units_table: Any) -> None:
    _seed_units(units_table)
    _method(units_table, PACK_ID, payment_method_id=CASH_BOX_ID, display_name="Cash")

    named_cash = _decision(units_table, PACK_ID, f"CUSTOM:{CASH_BOX_ID}")["snapshot"]
    assert named_cash["displayName"] == "Cash"
    assert expected_cash_cents(named_cash, 12_000) == 0

    assert expected_cash_cents(builtin_payment_method_snapshot("CASH", None), 12_000) == 12_000
    assert expected_cash_cents(builtin_payment_method_snapshot("CASH", None), "4500") == 4500
    assert expected_cash_cents(builtin_payment_method_snapshot("CHECK", None), 12_000) == 0
    other = builtin_payment_method_snapshot("OTHER", "half cash, half check; expected cash adjusted")
    assert expected_cash_cents(other, 12_000) == 0
