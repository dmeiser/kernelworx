from __future__ import annotations

import hashlib
import os
from typing import Any, Dict, List, Mapping, Optional, Tuple

import pytest

from src.handlers.show_and_sell_operations import (
    CORRECT_SALE_FIELD,
    CREATE_SALE_FIELD,
    FULFILL_WE_OWE_FIELD,
    SET_WE_OWE_RESERVATION_FIELD,
    SHOW_AND_SELL_SALES_FIELD,
    VOID_SALE_FIELD,
    WE_OWE_OBLIGATION_FIELD,
    WE_OWE_OBLIGATIONS_FIELD,
)
from src.handlers.unit_operations import (
    CONFIRM_PAYMENT_QR_FIELD,
    CREATE_PAYMENT_METHOD_FIELD,
    DEACTIVATE_PAYMENT_METHOD_FIELD,
    DELETE_PAYMENT_QR_FIELD,
    PAYMENT_QR_DOWNLOAD_FIELD,
    REQUEST_PAYMENT_QR_FIELD,
    UNIT_PAYMENT_METHODS_FIELD,
    UPDATE_PAYMENT_METHOD_FIELD,
)
from src.utils import show_and_sell_models as ssm
from src.utils import show_and_sell_sale_models as sm
from src.utils import unit_payment_models as upm
from tests.unit.show_sell_fixtures import (
    PACK_3149,
    TROOP_7150,
    account_id,
    assert_is_error,
    dispatch_unit_event,
    grant_item,
    seed_show_sell_fixtures,
    unit_campaign_item,
)
from tests.unit.test_show_and_sell_sales import (
    ACTIVE_EVENT,
    CAMPAIGN,
    CATALOG_ID,
    PRODUCT,
    SALE_AT,
    _create,
    _line,
    _ok,
    _seed_event,
    _seed_stock,
)

ALEX = "Avery"
CASEY = "Devon"
MORGAN = "Taylor"
RILEY = "Riley"
REVOKED = "Blake"
GLOBAL_ADMIN_SUB = "77777777-7777-4777-8777-777777777777"

FOREIGN_UNIT = TROOP_7150
FOREIGN_CAMPAIGN = "SUC#7150-fall-desk"
FOREIGN_EVENT = "SSE#7150-fall-desk"

STAGE4_QUERY_FIELDS = (
    SHOW_AND_SELL_SALES_FIELD,
    WE_OWE_OBLIGATIONS_FIELD,
    WE_OWE_OBLIGATION_FIELD,
    UNIT_PAYMENT_METHODS_FIELD,
    PAYMENT_QR_DOWNLOAD_FIELD,
)

STAGE4_MUTATION_FIELDS = (
    CREATE_SALE_FIELD,
    CORRECT_SALE_FIELD,
    VOID_SALE_FIELD,
    SET_WE_OWE_RESERVATION_FIELD,
    FULFILL_WE_OWE_FIELD,
    CREATE_PAYMENT_METHOD_FIELD,
    UPDATE_PAYMENT_METHOD_FIELD,
    DEACTIVATE_PAYMENT_METHOD_FIELD,
    REQUEST_PAYMENT_QR_FIELD,
    CONFIRM_PAYMENT_QR_FIELD,
    DELETE_PAYMENT_QR_FIELD,
)

STAGE4_FIELDS: Tuple[str, ...] = STAGE4_QUERY_FIELDS + STAGE4_MUTATION_FIELDS

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _identity(name: str, *, groups: Optional[List[str]] = None) -> Dict[str, Any]:
    identity: Dict[str, Any] = {"sub": account_id(name)}
    if groups is not None:
        identity["claims"] = {"sub": account_id(name), "cognito:groups": groups}
    return identity


def _event(
    field: str,
    identity: Optional[Mapping[str, Any]],
    *,
    mutation: Optional[Dict[str, Any]] = None,
    arguments: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    block: Dict[str, Any] = dict(arguments) if arguments is not None else {"input": mutation}
    return {
        "arguments": block,
        "identity": identity,
        "requestContext": {"requestId": "stage4-auth-sweep"},
        "info": {"fieldName": field, "parentTypeName": "Query" if field in STAGE4_QUERY_FIELDS else "Mutation"},
    }


@pytest.fixture
def world(
    units_table: Any,
    unit_campaigns_table: Any,
    catalogs_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    inventory_table: Any,
    show_and_sells_table: Any,
) -> Dict[str, Any]:
    seed_show_sell_fixtures(
        units_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
    )
    units_table.put_item(Item=grant_item(PACK_3149, CASEY, created_by=ALEX))
    units_table.put_item(
        Item=unit_campaign_item(
            FOREIGN_CAMPAIGN,
            unit_id=FOREIGN_UNIT,
            campaign_name="Troop 7150 Fall Show & Sell",
            campaign_year=2026,
            catalog_id=CATALOG_ID,
            join_code="JOINTR7150FALL01",
            created_by="Riley",
        )
    )
    return {
        "units": units_table,
        "unit_campaigns": unit_campaigns_table,
        "catalogs": catalogs_table,
        "inventory": inventory_table,
        "show_and_sells": show_and_sells_table,
    }


def _state(world: Dict[str, Any]) -> List[Tuple[str, str, str, str]]:
    rows: List[Tuple[str, str, str, str]] = []
    for name in ("units", "inventory", "show_and_sells"):
        for row in world[name].scan()["Items"]:
            payload = str(sorted((key, str(value)) for key, value in row.items() if key not in ("pk", "sk")))
            rows.append((name, str(row["pk"]), str(row["sk"]), payload))
    return rows


def _arrange(world: Dict[str, Any]) -> Dict[str, str]:
    _seed_event(world["show_and_sells"], ACTIVE_EVENT, product_ids=[PRODUCT], we_owe_enabled=True)
    _seed_event(
        world["show_and_sells"],
        FOREIGN_EVENT,
        product_ids=[PRODUCT],
        we_owe_enabled=True,
        **{ssm.UNIT_ID_ATTRIBUTE: FOREIGN_UNIT, ssm.UNIT_CAMPAIGN_ID_ATTRIBUTE: FOREIGN_CAMPAIGN},
    )
    _seed_stock(world, product_id=PRODUCT, physical=6, allocated=4)
    venmo = _ok(
        dispatch_unit_event(
            _event(
                CREATE_PAYMENT_METHOD_FIELD,
                _identity("Avery"),
                mutation={"unitId": PACK_3149, "displayName": "Venmo", "idempotency": {"idempotencyKey": "auth-venmo"}},
            ),
            None,
        )
    )
    sale = _ok(
        _create(
            "Avery",
            lines=[_line(PRODUCT, immediate=1, we_owe=1)],
            buyerName="Quinn Buyer",
            otherDetails="Apple Pay; Kernel reimbursed the unit by Venmo",
            paymentMethodCode="OTHER",
            key="auth-sale",
        )
    )
    obligations = sm.sale_obligations(ACTIVE_EVENT, str(sale["sale"]["saleId"]))
    assert obligations, "the arranged sale is meant to owe a unit of stock"
    return {
        "paymentMethodId": str(venmo["paymentMethodId"]),
        "saleId": str(sale["sale"]["saleId"]),
        "weOweId": str(obligations[0][sm.WE_OWE_ID_ATTRIBUTE]),
    }


@pytest.fixture
def desk(world: Dict[str, Any]) -> Dict[str, Any]:
    ids = _arrange(world)
    return {"world": world, "ids": ids, "state": _state(world)}


def _arguments(field: str, ids: Mapping[str, str]) -> Dict[str, Any]:
    if field == SHOW_AND_SELL_SALES_FIELD:
        return {"showAndSellId": ACTIVE_EVENT}
    if field == WE_OWE_OBLIGATIONS_FIELD:
        return {"unitCampaignId": CAMPAIGN}
    if field == WE_OWE_OBLIGATION_FIELD:
        return {"weOweId": ids["weOweId"]}
    if field == UNIT_PAYMENT_METHODS_FIELD:
        return {"unitId": PACK_3149}
    if field == PAYMENT_QR_DOWNLOAD_FIELD:
        return {"unitId": PACK_3149, "paymentMethodId": ids["paymentMethodId"]}
    raise AssertionError(f"{field} is a mutation and takes an input block")


def _input(field: str, ids: Mapping[str, str], *, key: str, s3_key: Optional[str] = None) -> Dict[str, Any]:
    idem = {"idempotency": {"idempotencyKey": key}}
    if field == CREATE_SALE_FIELD:
        return {
            "showAndSellId": ACTIVE_EVENT,
            "saleAt": SALE_AT,
            "lineItems": [_line(PRODUCT, immediate=1)],
            "paymentMethodCode": "CASH",
            "version": {"expectedVersion": 2},
            **idem,
        }
    if field == CORRECT_SALE_FIELD:
        return {
            "showAndSellId": ACTIVE_EVENT,
            "saleId": ids["saleId"],
            "reason": "the buyer took one box back",
            "lineItems": [_line(PRODUCT, immediate=0, we_owe=1)],
            "saleVersion": {"expectedVersion": 1},
            "version": {"expectedVersion": 2},
            **idem,
        }
    if field == VOID_SALE_FIELD:
        return {
            "showAndSellId": ACTIVE_EVENT,
            "saleId": ids["saleId"],
            "reason": "the buyer changed their mind",
            "saleVersion": {"expectedVersion": 1},
            "version": {"expectedVersion": 2},
            **idem,
        }
    if field == SET_WE_OWE_RESERVATION_FIELD:
        return {"weOweId": ids["weOweId"], "targetReservedQty": 1, "version": {"expectedVersion": 1}, **idem}
    if field == FULFILL_WE_OWE_FIELD:
        return {
            "weOweId": ids["weOweId"],
            "quantity": 1,
            "source": "EXTERNAL_COUNCIL",
            "version": {"expectedVersion": 1},
            **idem,
        }
    if field == CREATE_PAYMENT_METHOD_FIELD:
        return {"unitId": PACK_3149, "displayName": "Zelle", **idem}
    if field == UPDATE_PAYMENT_METHOD_FIELD:
        return {
            "unitId": PACK_3149,
            "paymentMethodId": ids["paymentMethodId"],
            "displayName": "Venmo Quick",
            "version": {"expectedVersion": int(ids.get("paymentVersion", 1))},
            **idem,
        }
    if field == DEACTIVATE_PAYMENT_METHOD_FIELD:
        return {
            "unitId": PACK_3149,
            "paymentMethodId": ids["paymentMethodId"],
            "version": {"expectedVersion": int(ids.get("paymentVersion", 1))},
            **idem,
        }
    if field == REQUEST_PAYMENT_QR_FIELD:
        return {
            "unitId": PACK_3149,
            "paymentMethodId": ids["paymentMethodId"],
            "contentType": "image/png",
            "sha256": hashlib.sha256(PNG_BYTES).hexdigest(),
            **idem,
        }
    if field == CONFIRM_PAYMENT_QR_FIELD:
        return {
            "unitId": PACK_3149,
            "paymentMethodId": ids["paymentMethodId"],
            "s3Key": s3_key or "payment-qr-codes/unit/unit-pack-3149-aurora/venmo/upload.png",
            "version": {"expectedVersion": int(ids.get("paymentVersion", 1))},
            **idem,
        }
    if field == DELETE_PAYMENT_QR_FIELD:
        return {
            "unitId": PACK_3149,
            "paymentMethodId": ids["paymentMethodId"],
            "version": {"expectedVersion": int(ids.get("paymentVersion", 1))},
            **idem,
        }
    raise AssertionError(f"no input block for {field}")


def _call(
    field: str,
    identity: Optional[Mapping[str, Any]],
    ids: Mapping[str, str],
    *,
    key: str = "sweep",
    s3_key: Optional[str] = None,
) -> Any:
    if field in STAGE4_QUERY_FIELDS:
        return dispatch_unit_event(_event(field, identity, arguments=_arguments(field, ids)), None)
    return dispatch_unit_event(_event(field, identity, mutation=_input(field, ids, key=key, s3_key=s3_key)), None)


def _payment_key(payment_method_id: str) -> Dict[str, str]:
    return {"pk": f"UNIT#{PACK_3149}", "sk": f"{upm.PAYMENT_SK_PREFIX}#venmo"}


def _keys(s3_bucket: Any) -> List[str]:
    listed = s3_bucket.list_objects_v2(Bucket=os.environ["EXPORTS_BUCKET"])
    return [str(item["Key"]) for item in listed.get("Contents", [])]


def _upload_target(world: Dict[str, Any], ids: Mapping[str, str], s3_bucket: Any, *, tag: str) -> str:
    request = _ok(_call(REQUEST_PAYMENT_QR_FIELD, _identity("Avery"), ids, key=f"attach-{tag}-req"))
    upload_key = str(request["s3Key"])
    s3_bucket.put_object(Bucket=os.environ["EXPORTS_BUCKET"], Key=upload_key, Body=PNG_BYTES)
    return upload_key


def _attach_qr(world: Dict[str, Any], ids: Mapping[str, str], s3_bucket: Any, *, tag: str) -> str:
    upload_key = _upload_target(world, ids, s3_bucket, tag=tag)
    stored_version = int(
        world["units"].get_item(Key=_payment_key(ids["paymentMethodId"])).get("Item", {}).get("version", 1)
    )
    confirmed = _ok(
        dispatch_unit_event(
            _event(
                CONFIRM_PAYMENT_QR_FIELD,
                _identity("Avery"),
                mutation={
                    "unitId": PACK_3149,
                    "paymentMethodId": ids["paymentMethodId"],
                    "s3Key": upload_key,
                    "version": {"expectedVersion": stored_version},
                    "idempotency": {"idempotencyKey": f"attach-{tag}-confirm"},
                },
            ),
            None,
        )
    )
    attachment = str(confirmed["qrCodeS3Key"])
    assert attachment and attachment != upload_key, confirmed
    ids["paymentVersion"] = stored_version + 1
    return attachment


@pytest.mark.parametrize("field", STAGE4_FIELDS)
@pytest.mark.parametrize("admin", ["Avery", "Devon"])
def test_every_stage4_field_answers_a_units_admin(desk: Dict[str, Any], s3_bucket: Any, admin: str, field: str) -> None:
    world, ids = desk["world"], desk["ids"]
    s3_key: Optional[str] = None
    if field == CONFIRM_PAYMENT_QR_FIELD:
        s3_key = _upload_target(world, ids, s3_bucket, tag=f"confirm-{admin}")
    elif field in (PAYMENT_QR_DOWNLOAD_FIELD, DELETE_PAYMENT_QR_FIELD):
        _attach_qr(world, ids, s3_bucket, tag=f"{field}-{admin}")

    answer = _call(field, _identity(admin), ids, key=f"ok-{field}-{admin}", s3_key=s3_key)

    assert not (isinstance(answer, dict) and answer.get("__isError")), f"{field} refused its own Unit Admin: {answer}"


def test_the_qr_chain_runs_end_to_end_for_a_unit_admin(desk: Dict[str, Any], s3_bucket: Any) -> None:
    world, ids = desk["world"], desk["ids"]
    upload_key = _upload_target(world, ids, s3_bucket, tag="chain")
    stored_version = int(
        world["units"].get_item(Key=_payment_key(ids["paymentMethodId"])).get("Item", {}).get("version", 1)
    )

    confirmed = _ok(
        dispatch_unit_event(
            _event(
                CONFIRM_PAYMENT_QR_FIELD,
                _identity("Avery"),
                mutation={
                    "unitId": PACK_3149,
                    "paymentMethodId": ids["paymentMethodId"],
                    "s3Key": upload_key,
                    "version": {"expectedVersion": stored_version},
                    "idempotency": {"idempotencyKey": "qr-confirm"},
                },
            ),
            None,
        )
    )
    assert confirmed["paymentMethodId"] == ids["paymentMethodId"]
    attachment = str(confirmed["qrCodeS3Key"])
    assert attachment and attachment != upload_key, "the published object is the mutable POST key"
    ids["paymentVersion"] = stored_version + 1

    download = _ok(_call(PAYMENT_QR_DOWNLOAD_FIELD, _identity("Avery"), ids))
    assert download["downloadUrl"] and download["expiresAt"]

    _ok(_call(DELETE_PAYMENT_QR_FIELD, _identity("Avery"), ids, key="qr-delete"))
    history = _ok(
        dispatch_unit_event(
            _event(
                UNIT_PAYMENT_METHODS_FIELD,
                _identity("Avery"),
                arguments={"unitId": PACK_3149, "includeInactive": True},
            ),
            None,
        )
    )
    venmo = [method for method in history if method["paymentMethodId"] == ids["paymentMethodId"]]
    assert venmo and venmo[0]["qrCodeS3Key"] is None, "the delete left a reference behind"
    remaining = _keys(s3_bucket)
    assert upload_key not in remaining, "the delete left the upload target in the bucket"
    assert attachment not in remaining, "the delete left the published object in the bucket"


_NORMALIZED_NOT_FOUND_MESSAGES = {
    SHOW_AND_SELL_SALES_FIELD: "Show & Sell not found",
    CREATE_SALE_FIELD: "Show & Sell not found",
    CORRECT_SALE_FIELD: "Show & Sell not found",
    VOID_SALE_FIELD: "Show & Sell not found",
    WE_OWE_OBLIGATIONS_FIELD: "Unit Campaign not found",
    WE_OWE_OBLIGATION_FIELD: "We Owe obligation not found",
    SET_WE_OWE_RESERVATION_FIELD: "We Owe obligation not found",
    FULFILL_WE_OWE_FIELD: "We Owe obligation not found",
}


@pytest.mark.parametrize(
    "caller,label",
    [(MORGAN, "scout-parent"), (RILEY, "outsider-admin"), (REVOKED, "revoked-admin")],
    ids=["morgan-no-grant", "riley-read-only", "revoked-admin"],
)
@pytest.mark.parametrize("field", STAGE4_FIELDS)
def test_a_caller_without_a_grant_is_denied_every_stage4_field(
    desk: Dict[str, Any], field: str, caller: str, label: str
) -> None:
    world, ids, before = desk["world"], desk["ids"], desk["state"]

    denied = assert_is_error(_call(field, _identity(caller), ids, key=f"deny-{label}-{field}"), "NOT_FOUND")
    expected_message = _NORMALIZED_NOT_FOUND_MESSAGES.get(field, "Unit not found")
    assert denied["message"] == expected_message, denied["message"]
    for private in (ids["saleId"], ids["weOweId"], ACTIVE_EVENT):
        assert private not in denied["message"], f"{field} named a private id it refused to answer for"
    assert _state(world) == before, f"{label} was denied but the {field} write still landed"


@pytest.mark.parametrize("field", STAGE4_FIELDS)
def test_a_global_application_admin_without_a_grant_is_denied_every_stage4_field(
    desk: Dict[str, Any], field: str
) -> None:
    world, ids, before = desk["world"], desk["ids"], desk["state"]
    identity = {"sub": GLOBAL_ADMIN_SUB, "claims": {"sub": GLOBAL_ADMIN_SUB, "cognito:groups": ["ADMIN"]}}

    denied = assert_is_error(_call(field, identity, ids, key=f"deny-admin-{field}"), "NOT_FOUND")
    expected_message = _NORMALIZED_NOT_FOUND_MESSAGES.get(field, "Unit not found")
    assert denied["message"] == expected_message, denied["message"]
    assert _state(world) == before


@pytest.mark.parametrize(
    "shape",
    [None, {}, {"apiKeyId": "0f8e7c1a", "sourceIp": ["198.51.100.7"], "user": False}],
    ids=["no-identity", "empty-identity", "api-key"],
)
@pytest.mark.parametrize("field", STAGE4_FIELDS)
def test_a_session_less_or_api_key_caller_is_denied_every_stage4_field(
    desk: Dict[str, Any], field: str, shape: Any
) -> None:
    world, ids, before = desk["world"], desk["ids"], desk["state"]

    denied = assert_is_error(_call(field, shape, ids, key=f"deny-anon-{field}"), "UNAUTHORIZED")
    assert denied["message"] == "A signed-in account is required"
    assert _state(world) == before


CROSS_UNIT_FIELDS: Tuple[str, ...] = tuple(
    field
    for field in STAGE4_FIELDS
    if field not in (WE_OWE_OBLIGATION_FIELD, SET_WE_OWE_RESERVATION_FIELD, FULFILL_WE_OWE_FIELD)
)

EVENT_ADDRESSED_FIELDS: Tuple[str, ...] = (
    SHOW_AND_SELL_SALES_FIELD,
    CREATE_SALE_FIELD,
    CORRECT_SALE_FIELD,
    VOID_SALE_FIELD,
)


def _readdressed(field: str, ids: Mapping[str, str]) -> Dict[str, Any]:
    block: Dict[str, Any] = (
        dict(_arguments(field, ids)) if field in STAGE4_QUERY_FIELDS else _input(field, ids, key=f"cross-{field}")
    )
    if field in EVENT_ADDRESSED_FIELDS:
        block["showAndSellId"] = FOREIGN_EVENT
    elif field == WE_OWE_OBLIGATIONS_FIELD:
        block["unitCampaignId"] = FOREIGN_CAMPAIGN
    else:
        block["unitId"] = FOREIGN_UNIT
    return block


@pytest.mark.parametrize("field", CROSS_UNIT_FIELDS)
def test_a_pack_admin_reaching_another_units_desk_is_denied(desk: Dict[str, Any], field: str) -> None:
    world, ids, before = desk["world"], desk["ids"], desk["state"]
    block = _readdressed(field, ids)

    if field in STAGE4_QUERY_FIELDS:
        answer = dispatch_unit_event(_event(field, _identity(ALEX), arguments=block), None)
    else:
        answer = dispatch_unit_event(_event(field, _identity(ALEX), mutation=block), None)

    denied = assert_is_error(answer, "NOT_FOUND")
    assert denied["message"] in {"Unit not found", "Show & Sell not found", "Unit Campaign not found"}, denied[
        "message"
    ]
    for private in (FOREIGN_EVENT, FOREIGN_CAMPAIGN, FOREIGN_UNIT):
        assert private not in denied["message"], f"{field} confirmed the foreign row it refused to answer for"
    assert _state(world) == before, f"{field} was denied against another Unit but the write still landed"
