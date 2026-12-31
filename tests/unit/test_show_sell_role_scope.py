from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import boto3
import pytest
from moto import mock_aws

from src.handlers import rest_show_and_sell, show_sell_events_ops, show_sell_signups_ops, unit_qr_ops
from src.handlers import show_sell_common as common
from src.utils.boto import reset_s3_client
from src.utils.dynamodb import reset_dynamodb_resource
from src.utils.http_router import HttpRequest
from src.utils.memory_cache import catalog_cache
from tests.unit.table_schemas import TABLE_NAMES, get_all_table_schemas
from tests.unit.test_rest_role_scopes import (
    EXPORTS_BUCKET,
    REGION,
    DynamoDbAndS3CallRecorder,
    _object_arn,
    _table_arn,
    assert_within_role_scope,
    load_role_statements,
)

ADMIN_SUB = "ss-scope-admin"
PARENT_SUB = "ss-scope-parent"
ADMIN_ACCOUNT = f"ACCOUNT#{ADMIN_SUB}"
PARENT_ACCOUNT = f"ACCOUNT#{PARENT_SUB}"
UNIT_PK = "UNIT#u-ss-scope"
UC_PK = "UC#uc-ss-scope"
CAT_ID = "CATALOG#cat-ss-scope"
CARAMEL = "PRODUCT#caramel"
CHOC = "PRODUCT#chocolate"
PROFILE_1 = "PROFILE#avery"
CAMP_1 = "CAMPAIGN#camp-avery"
ENC_UC = quote(UC_PK, safe="")
ENC_CAMP = quote(CAMP_1, safe="")
ENC_P1 = quote(PROFILE_1, safe="")
QR_KEY = f"payment-qr-codes/units/u-ss-scope/pm-venmo/attachments/{'a' * 64}-qr.png"


@pytest.fixture
def aws_env(aws_credentials: None) -> Iterator[tuple[Any, Any]]:
    catalog_cache.clear()
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name=REGION)
        for schema in get_all_table_schemas():
            ddb.create_table(**schema).wait_until_exists()
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(Bucket=os.environ["EXPORTS_BUCKET"])
        reset_dynamodb_resource()
        reset_s3_client()
        yield ddb, s3
        reset_s3_client()
        reset_dynamodb_resource()
        catalog_cache.clear()


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> DynamoDbAndS3CallRecorder:
    return DynamoDbAndS3CallRecorder(monkeypatch)


def _event(
    method: str,
    path: str,
    *,
    sub: str = ADMIN_SUB,
    body: Any = None,
    query: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "httpMethod": method,
        "path": path,
        "headers": {"content-type": "application/json", "x-requested-with": "fetch"},
        "queryStringParameters": dict(query or {}),
        "body": json.dumps(body) if body is not None else "",
        "requestContext": {
            "requestId": "req-ss-scope",
            "authorizer": {"claims": {"sub": sub, "email": f"{sub}@example.com", "token_use": "id", "mfa": False}},
        },
    }


def _invoke(method: str, path: str, *, sub: str = ADMIN_SUB, body: Any = None) -> tuple[int, dict[str, Any]]:
    resp = rest_show_and_sell.lambda_handler(_event(method, path, sub=sub, body=body), None)
    return resp["statusCode"], json.loads(resp["body"])


def _seed(ddb: Any, s3: Any) -> None:
    s3.put_object(Bucket=EXPORTS_BUCKET, Key=QR_KEY, Body=b"\x89PNG\r\n\x1a\nqr", ContentType="image/png")
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": UNIT_PK,
            "sk": "METADATA",
            "unitId": UNIT_PK,
            "displayName": "Pack 3149",
            "timezone": "America/Denver",
            "splitDefault": "EQUAL",
            "paymentMethods": [
                {
                    "paymentMethodId": "pm-venmo",
                    "displayName": "Venmo Pack",
                    "normalizedName": "venmo pack",
                    "isActive": True,
                    "qrCodeS3Key": QR_KEY,
                    "version": 1,
                }
            ],
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": UNIT_PK,
            "sk": f"GRANT#{ADMIN_ACCOUNT}",
            "unitId": UNIT_PK,
            "accountId": ADMIN_ACCOUNT,
            "role": "UNIT_ADMIN",
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": UC_PK,
            "sk": "METADATA",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "campaignName": "Fall 2026",
            "campaignYear": 2026,
            "catalogId": CAT_ID,
            "isActive": True,
            "version": 1,
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": UC_PK,
            "sk": f"MEMBER#{PROFILE_1}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": PROFILE_1,
            "profileOwnerAccountId": PARENT_ACCOUNT,
            "campaignId": CAMP_1,
            "sellerName": "Avery",
            "status": "ACTIVE",
            "version": 1,
        }
    )
    ddb.Table(TABLE_NAMES["units"]).put_item(
        Item={
            "pk": f"CAMPAIGN_JOIN#{CAMP_1}",
            "sk": "GUARD",
            "campaignId": CAMP_1,
            "profileId": PROFILE_1,
            "unitId": UNIT_PK,
            "activeUnitCampaignId": UC_PK,
        }
    )
    ddb.Table(TABLE_NAMES["profiles"]).put_item(
        Item={"ownerAccountId": PARENT_ACCOUNT, "profileId": PROFILE_1, "sellerName": "Avery Live"}
    )
    ddb.Table(TABLE_NAMES["campaigns"]).put_item(
        Item={"profileId": PROFILE_1, "campaignId": CAMP_1, "catalogId": CAT_ID, "campaignName": "Fall"}
    )
    ddb.Table(TABLE_NAMES["shares"]).put_item(
        Item={
            "profileId": PROFILE_1,
            "targetAccountId": "ACCOUNT#other",
            "ownerAccountId": PARENT_ACCOUNT,
            "permissions": ["READ"],
        }
    )
    ddb.Table(TABLE_NAMES["catalogs"]).put_item(
        Item={
            "catalogId": CAT_ID,
            "products": [
                {"productId": CARAMEL, "productName": "Caramel", "priceCents": 3000},
                {"productId": CHOC, "productName": "Chocolate", "priceCents": 2500},
            ],
        }
    )
    ddb.Table(TABLE_NAMES["unit_campaign_ledger"]).put_item(
        Item={
            "pk": UC_PK,
            "sk": f"BAL#{CARAMEL}",
            "productId": CARAMEL,
            "kernelPhysicalQty": 4,
            "soldInPossessionQty": 0,
            "councilOnOrderQty": 0,
            "version": 1,
        }
    )
    ddb.Table(TABLE_NAMES["unit_campaign_ledger"]).put_item(
        Item={
            "pk": UC_PK,
            "sk": f"BAL#{CHOC}",
            "productId": CHOC,
            "kernelPhysicalQty": 4,
            "soldInPossessionQty": 0,
            "councilOnOrderQty": 0,
            "version": 1,
        }
    )


def _attach_presign_recorder(
    monkeypatch: pytest.MonkeyPatch, s3: Any, recorder: DynamoDbAndS3CallRecorder
) -> list[str]:
    orig_presign = s3.generate_presigned_url
    keys: list[str] = []

    def recording_presign(ClientMethod: str, Params: dict[str, Any] | None = None, **kwargs: Any) -> str:
        if ClientMethod == "get_object" and isinstance(Params, dict) and isinstance(Params.get("Key"), str):
            bucket = str(Params.get("Bucket") or EXPORTS_BUCKET)
            key = Params["Key"]
            keys.append(key)
            recorder.s3_checks.append(("s3:GetObject", _object_arn(key, bucket)))
        return orig_presign(ClientMethod, Params=Params, **kwargs)

    monkeypatch.setattr(s3, "generate_presigned_url", recording_presign)
    monkeypatch.setattr(unit_qr_ops, "get_s3_client", lambda *_a, **_kw: s3)
    return keys


def test_show_sell_role_policy_delete_scope() -> None:
    statements = load_role_statements("lambda_show_sell_ops_execution")
    ledger_arn = _table_arn(TABLE_NAMES["unit_campaign_ledger"])
    units_arn = _table_arn(TABLE_NAMES["units"])
    assert any(stmt.allows("dynamodb:DeleteItem", ledger_arn) for stmt in statements)
    assert any(stmt.allows("dynamodb:TransactWriteItems", ledger_arn) for stmt in statements)
    for units_action in ("dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"):
        assert not any(stmt.allows(units_action, units_arn) for stmt in statements)
    for units_action in ("dynamodb:ConditionCheckItem", "dynamodb:TransactWriteItems"):
        assert any(stmt.allows(units_action, units_arn) for stmt in statements)


def test_role_scope_verifier_rejects_forbidden_show_sell_operations(recorder: DynamoDbAndS3CallRecorder) -> None:
    for bad_action, bad_resource in (
        ("dynamodb:GetItem", _table_arn(TABLE_NAMES["accounts"])),
        ("dynamodb:Query", _table_arn(TABLE_NAMES["orders"])),
        ("dynamodb:PutItem", _table_arn(TABLE_NAMES["units"])),
        ("dynamodb:UpdateItem", _table_arn(TABLE_NAMES["units"])),
        ("dynamodb:DeleteItem", _table_arn(TABLE_NAMES["units"])),
        ("s3:GetObject", _object_arn("reports/PROFILE#1/r.csv")),
    ):
        recorder.dynamodb_calls[:] = [("GetItem", TABLE_NAMES["unit_campaign_ledger"])]
        recorder.dynamodb_checks[:] = []
        recorder.s3_checks[:] = []
        if bad_action.startswith("s3:"):
            recorder.s3_checks.append((bad_action, bad_resource))
        else:
            recorder.dynamodb_checks.append((bad_action, bad_resource))
        with pytest.raises(AssertionError, match="denied"):
            assert_within_role_scope("lambda_show_sell_ops_execution", recorder)


def test_v1_routes_stay_within_lambda_show_sell_ops_execution(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ddb, s3 = aws_env
    _seed(ddb, s3)
    presigned_keys = _attach_presign_recorder(monkeypatch, s3, recorder)
    recorder.attach()
    clock = [datetime(2026, 10, 10, 14, 0, tzinfo=UTC)]
    monkeypatch.setattr(common, "now_utc", lambda: clock[0])

    st, created_1 = _invoke(
        "POST",
        f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}",
        body={
            "locationName": "Morning",
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:00:00Z",
            "weOweEnabled": True,
            "productIds": [CARAMEL, CHOC],
            "slots": [
                {
                    "slotId": "SLOT#s1",
                    "label": "Shift",
                    "startAt": "2026-10-10T15:00:00Z",
                    "endAt": "2026-10-10T18:00:00Z",
                    "capacity": 2,
                }
            ],
        },
    )
    assert st == 201
    eid1 = created_1["event"]["showAndSellId"]
    enc_e1 = quote(eid1, safe="")

    st, created_2 = _invoke(
        "POST",
        f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}",
        body={
            "locationName": "Cancel Me",
            "startAt": "2026-10-11T15:00:00Z",
            "endAt": "2026-10-11T18:00:00Z",
            "productIds": [CARAMEL],
            "slots": [
                {
                    "slotId": "SLOT#c1",
                    "label": "Shift",
                    "startAt": "2026-10-11T15:00:00Z",
                    "endAt": "2026-10-11T18:00:00Z",
                    "capacity": 1,
                }
            ],
        },
    )
    assert st == 201
    enc_e2 = quote(created_2["event"]["showAndSellId"], safe="")

    assert _invoke("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}")[0] == 200
    assert _invoke("GET", f"/api/v1/show-and-sells/campaigns/{ENC_CAMP}/opportunities", sub=PARENT_SUB)[0] == 200
    assert (
        _invoke(
            "PATCH", f"/api/v1/show-and-sells/{enc_e1}", body={"expectedVersion": 1, "locationName": "Morning Updated"}
        )[0]
        == 200
    )
    assert (
        _invoke(
            "POST",
            f"/api/v1/show-and-sells/{enc_e1}/slots/SLOT%23s1/signups",
            sub=PARENT_SUB,
            body={"profileId": PROFILE_1},
        )[0]
        == 201
    )
    assert (
        _invoke(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e1}/slots",
            body={
                "expectedVersion": 3,
                "slots": [
                    {
                        "slotId": "SLOT#s1",
                        "label": "Shift",
                        "startAt": "2026-10-10T15:30:00Z",
                        "endAt": "2026-10-10T18:00:00Z",
                        "capacity": 2,
                    }
                ],
            },
        )[0]
        == 200
    )
    assert (
        _invoke(
            "POST",
            f"/api/v1/show-and-sells/{enc_e2}/slots/SLOT%23c1/signups",
            sub=PARENT_SUB,
            body={"profileId": PROFILE_1},
        )[0]
        == 201
    )
    assert (
        _invoke("DELETE", f"/api/v1/show-and-sells/{enc_e2}/slots/SLOT%23c1/signups/{ENC_P1}", sub=PARENT_SUB)[0] == 200
    )
    assert (
        _invoke(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e2}/allocations",
            body={"expectedVersion": 3, "allocations": [{"productId": CARAMEL, "allocatedQty": 2}]},
        )[0]
        == 200
    )
    assert (
        _invoke("POST", f"/api/v1/show-and-sells/{enc_e2}/cancel", body={"expectedVersion": 4, "reason": "Rain"})[0]
        == 200
    )
    assert (
        _invoke(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e1}/allocations",
            body={
                "expectedVersion": 4,
                "allocations": [{"productId": CARAMEL, "allocatedQty": 2}, {"productId": CHOC, "allocatedQty": 2}],
            },
        )[0]
        == 200
    )

    # Move clock into ACTIVE window for work, sales, We Owe, finalize, reopen, re-finalize.
    clock[0] = datetime(2026, 10, 10, 16, 0, tzinfo=UTC)
    assert (
        _invoke(
            "PUT", f"/api/v1/show-and-sells/{enc_e1}/slots/SLOT%23s1/signups/{ENC_P1}/work", body={"actualMinutes": 60}
        )[0]
        == 200
    )
    st, sale_resp = _invoke(
        "POST",
        f"/api/v1/show-and-sells/{enc_e1}/sales",
        body={
            "expectedVersion": 5,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Venmo Pack",
            "items": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 2}],
            "buyerName": "Quinn",
        },
    )
    assert st == 201
    enc_s1 = quote(sale_resp["sale"]["saleId"], safe="")
    enc_w1 = quote(sale_resp["createdWeOwe"][0]["weOweId"], safe="")
    assert _invoke("GET", f"/api/v1/show-and-sells/{enc_e1}")[0] == 200
    assert _invoke("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}/we-owe")[0] == 200
    assert (
        _invoke("POST", f"/api/v1/show-and-sells/we-owe/{enc_w1}/reserve", body={"expectedVersion": 1, "quantity": 1})[
            0
        ]
        == 200
    )
    assert (
        _invoke("POST", f"/api/v1/show-and-sells/we-owe/{enc_w1}/release", body={"expectedVersion": 2, "quantity": 1})[
            0
        ]
        == 200
    )
    assert (
        _invoke("POST", f"/api/v1/show-and-sells/we-owe/{enc_w1}/reserve", body={"expectedVersion": 3, "quantity": 1})[
            0
        ]
        == 200
    )
    assert (
        _invoke(
            "POST",
            f"/api/v1/show-and-sells/we-owe/{enc_w1}/fulfill",
            body={"expectedVersion": 4, "quantity": 1, "source": "KERNEL_STOCK"},
        )[0]
        == 200
    )
    assert (
        _invoke(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e1}/sales/{enc_s1}",
            body={
                "expectedVersion": 6,
                "reason": "Scope correction",
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethod": "Cash",
                "items": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 2}],
                "buyerName": "Quinn",
            },
        )[0]
        == 200
    )
    st, sale_2 = _invoke(
        "POST",
        f"/api/v1/show-and-sells/{enc_e1}/sales",
        body={
            "expectedVersion": 7,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Check",
            "items": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert st == 201
    assert (
        _invoke(
            "POST",
            f"/api/v1/show-and-sells/{enc_e1}/sales/{quote(sale_2['sale']['saleId'], safe='')}/void",
            body={"expectedVersion": 8, "reason": "Mistake"},
        )[0]
        == 200
    )
    assert (
        _invoke(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e1}/rounding-draft",
            body={"expectedVersion": 9, "roundingAssignments": {PROFILE_1: 0}},
        )[0]
        == 200
    )
    clock[0] = datetime(2026, 10, 10, 18, 30, tzinfo=UTC)
    assert (
        _invoke(
            "POST",
            f"/api/v1/show-and-sells/{enc_e1}/finalize",
            body={
                "expectedVersion": 10,
                "returnsByProductId": {CARAMEL: 2, CHOC: 1},
                "actualCashCents": 7500,
                "roundingAssignments": {PROFILE_1: 0},
            },
        )[0]
        == 200
    )
    assert (
        _invoke("POST", f"/api/v1/show-and-sells/{enc_e1}/reopen", body={"expectedVersion": 11, "reason": "Audit"})[0]
        == 200
    )
    assert (
        _invoke(
            "POST",
            f"/api/v1/show-and-sells/{enc_e1}/finalize",
            body={
                "expectedVersion": 12,
                "returnsByProductId": {CARAMEL: 2, CHOC: 1},
                "actualCashCents": 7500,
                "roundingAssignments": {PROFILE_1: 0},
            },
        )[0]
        == 200
    )

    assert presigned_keys == [QR_KEY]
    assert all(table not in (TABLE_NAMES["accounts"], TABLE_NAMES["orders"]) for _, table in recorder.dynamodb_calls)
    unit_writes = [
        (act, res)
        for act, res in recorder.dynamodb_checks
        if res.startswith(_table_arn(TABLE_NAMES["units"]))
        and act in {"dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"}
    ]
    assert unit_writes == []
    ledger_deletes = [
        (act, res)
        for act, res in recorder.dynamodb_checks
        if res.startswith(_table_arn(TABLE_NAMES["unit_campaign_ledger"])) and act == "dynamodb:DeleteItem"
    ]
    assert ledger_deletes
    assert_within_role_scope("lambda_show_sell_ops_execution", recorder)


def _ui_invoke(
    method: str,
    path: str,
    *,
    sub: str = ADMIN_SUB,
    body: Any = None,
    query: dict[str, str] | None = None,
) -> int:
    ev = _event(method, path, sub=sub, body=body, query=query)
    ev["headers"]["hx-request"] = "true"
    resp = rest_show_and_sell.lambda_handler(ev, None)
    return int(resp["statusCode"])


def test_ui_routes_stay_within_lambda_show_sell_ops_execution(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ddb, s3 = aws_env
    _seed(ddb, s3)
    presigned_keys = _attach_presign_recorder(monkeypatch, s3, recorder)
    recorder.attach()
    clock = [datetime(2026, 10, 10, 14, 0, tzinfo=UTC)]
    monkeypatch.setattr(common, "now_utc", lambda: clock[0])

    # 1. GET unit list
    assert _ui_invoke("GET", f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}") == 200
    # 2. POST create event (main + cancel target — Phase 9 single-day 0-slot UI create)
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
            body={
                "locationName": "UI Scope Main",
                "date": "2026-10-10",
                "startTime": "09:00",
                "endTime": "12:00",
                "splitMethod": "EQUAL",
                "weOweEnabled": True,
            },
        )
        == 200
    )
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}",
            body={
                "locationName": "UI Scope Cancel",
                "date": "2026-10-11",
                "startTime": "09:00",
                "endTime": "12:00",
                "splitMethod": "EQUAL",
            },
        )
        == 200
    )
    listed = _invoke("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}")[1]["events"]
    eid1 = next(e["showAndSellId"] for e in listed if e["locationName"] == "UI Scope Main")
    eid2 = next(e["showAndSellId"] for e in listed if e["locationName"] == "UI Scope Cancel")
    enc_e1, enc_e2 = quote(eid1, safe=""), quote(eid2, safe="")

    # Seed initial slots via UI /slots (since Phase 9 UI create starts with 0 slots)
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/{enc_e1}/slots",
            body={
                "expectedVersion": 1,
                "slots": [
                    {
                        "slotId": "SLOT#ui1",
                        "label": "Shift",
                        "startAt": "2026-10-10T15:00:00Z",
                        "endAt": "2026-10-10T18:00:00Z",
                        "capacity": 2,
                    }
                ],
            },
        )
        == 200
    )
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/{enc_e2}/slots",
            body={
                "expectedVersion": 1,
                "slots": [
                    {
                        "slotId": "SLOT#uic1",
                        "label": "Shift",
                        "startAt": "2026-10-11T15:00:00Z",
                        "endAt": "2026-10-11T18:00:00Z",
                        "capacity": 1,
                    }
                ],
            },
        )
        == 200
    )

    # 3-7. Hub list (upcoming + past), detail, signup, cancel (participant)
    assert _ui_invoke("GET", "/api/ui/show-and-sells/hub", sub=PARENT_SUB) == 200
    assert _ui_invoke("GET", "/api/ui/show-and-sells/hub", sub=PARENT_SUB, query={"past": "1"}) == 200
    assert _ui_invoke("GET", f"/api/ui/show-and-sells/hub/{enc_e1}", sub=PARENT_SUB) == 200
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/hub/{enc_e1}/slots/SLOT%23ui1/signup",
            sub=PARENT_SUB,
            body={"profileId": PROFILE_1},
        )
        == 200
    )
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/hub/{enc_e1}/slots/SLOT%23ui1/cancel",
            sub=PARENT_SUB,
            body={"profileId": PROFILE_1},
        )
        == 200
    )
    # 8-14. Shell, slots GET, settings, slots PUT, admin signup, admin cancel signup, event cancel
    assert _ui_invoke("GET", f"/api/ui/show-and-sells/{enc_e1}/shell") == 200
    assert _ui_invoke("GET", f"/api/ui/show-and-sells/{enc_e1}/slots") == 200
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/{enc_e1}/settings",
            body={
                "expectedVersion": 4,
                "locationName": "UI Scope Main Updated",
                "splitMethod": "EQUAL",
                "weOweEnabled": True,
            },
        )
        == 200
    )
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/{enc_e1}/slots",
            body={
                "expectedVersion": 5,
                "slots": [
                    {
                        "slotId": "SLOT#ui1",
                        "label": "Shift",
                        "startAt": "2026-10-10T15:30:00Z",
                        "endAt": "2026-10-10T18:00:00Z",
                        "capacity": 2,
                    }
                ],
            },
        )
        == 200
    )
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/{enc_e1}/slots/SLOT%23ui1/signups",
            body={"profileId": PROFILE_1},
        )
        == 200
    )
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/{enc_e2}/slots/SLOT%23uic1/signups",
            body={"profileId": PROFILE_1},
        )
        == 200
    )
    assert _ui_invoke("POST", f"/api/ui/show-and-sells/{enc_e2}/slots/SLOT%23uic1/signups/{ENC_P1}/cancel") == 200
    assert (
        _ui_invoke("POST", f"/api/ui/show-and-sells/{enc_e2}/cancel", body={"expectedVersion": 4, "reason": "Rain"})
        == 200
    )
    # 15-16. Allocations GET & POST
    assert _ui_invoke("GET", f"/api/ui/show-and-sells/{enc_e1}/allocations") == 200
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/{enc_e1}/allocations",
            body={
                "expectedVersion": 7,
                "allocations": [{"productId": CARAMEL, "allocatedQty": 2}, {"productId": CHOC, "allocatedQty": 2}],
            },
        )
        == 200
    )
    # 17. Work confirmation (ACTIVE window)
    clock[0] = datetime(2026, 10, 10, 16, 0, tzinfo=UTC)
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/{enc_e1}/slots/SLOT%23ui1/signups/{ENC_P1}/work",
            body={"actualMinutes": 60, "expectedVersion": 3},
        )
        == 200
    )
    # Create a sale with We Owe via v1 API so We Owe & Sales/Print/Finalization UI tabs exercise full data
    st, sale_resp = _invoke(
        "POST",
        f"/api/v1/show-and-sells/{enc_e1}/sales",
        body={
            "expectedVersion": 8,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Venmo Pack",
            "items": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 2}],
            "buyerName": "Quinn",
        },
    )
    assert st == 201
    enc_w1 = quote(sale_resp["createdWeOwe"][0]["weOweId"], safe="")
    # 18-20. Sales, Print, Finalization GET
    assert _ui_invoke("GET", f"/api/ui/show-and-sells/{enc_e1}/sales") == 200
    assert _ui_invoke("GET", f"/api/ui/show-and-sells/{enc_e1}/print") == 200
    assert _ui_invoke("GET", f"/api/ui/show-and-sells/{enc_e1}/finalization") == 200
    # 21-24. We Owe GET, reserve, release, fulfill
    assert _ui_invoke("GET", f"/api/ui/show-and-sells/unit-campaigns/{ENC_UC}/we-owe") == 200
    assert (
        _ui_invoke(
            "POST", f"/api/ui/show-and-sells/we-owe/{enc_w1}/reserve", body={"expectedVersion": 1, "quantity": 1}
        )
        == 200
    )
    assert (
        _ui_invoke(
            "POST", f"/api/ui/show-and-sells/we-owe/{enc_w1}/release", body={"expectedVersion": 2, "quantity": 1}
        )
        == 200
    )
    assert (
        _ui_invoke(
            "POST",
            f"/api/ui/show-and-sells/we-owe/{enc_w1}/fulfill",
            body={"expectedVersion": 3, "quantity": 1, "source": "COUNCIL_DIRECT"},
        )
        == 200
    )

    assert QR_KEY in presigned_keys
    assert all(table not in (TABLE_NAMES["accounts"], TABLE_NAMES["orders"]) for _, table in recorder.dynamodb_calls)
    unit_writes = [
        (act, res)
        for act, res in recorder.dynamodb_checks
        if res.startswith(_table_arn(TABLE_NAMES["units"]))
        and act in {"dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"}
    ]
    assert unit_writes == []
    ledger_deletes = [
        (act, res)
        for act, res in recorder.dynamodb_checks
        if res.startswith(_table_arn(TABLE_NAMES["unit_campaign_ledger"])) and act == "dynamodb:DeleteItem"
    ]
    assert ledger_deletes
    assert_within_role_scope("lambda_show_sell_ops_execution", recorder)


def _op_req(method: str, path: str, *, path_params: dict[str, str], body: Any = None) -> HttpRequest:
    return HttpRequest(
        method=method,
        path=path,
        raw_path=path,
        path_params=path_params,
        query_params={},
        headers={"content-type": "application/json", "x-requested-with": "fetch"},
        body_raw="" if body is None else json.dumps(body),
        json_body=body,
        claims={"sub": ADMIN_SUB, "token_use": "id", "mfa": False},
        caller_sub=ADMIN_SUB,
        caller_account_id=ADMIN_ACCOUNT,
        is_admin=False,
        has_mfa=False,
        is_htmx=False,
        request_id="req-ss-scope",
    )


def test_phase9_handlers_stay_within_lambda_show_sell_ops_execution(
    aws_env: tuple[Any, Any],
    recorder: DynamoDbAndS3CallRecorder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ddb, s3 = aws_env
    _seed(ddb, s3)
    _attach_presign_recorder(monkeypatch, s3, recorder)
    recorder.attach()
    clock = [datetime(2026, 10, 10, 14, 0, tzinfo=UTC)]
    monkeypatch.setattr(common, "now_utc", lambda: clock[0])

    st, created = _invoke(
        "POST",
        f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}",
        body={
            "locationName": "Phase 9 Scope",
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T19:00:00Z",
            "weOweEnabled": True,
            "productIds": [CARAMEL],
            "slots": [],
        },
    )
    assert st == 201, created
    eid = str(created["event"]["showAndSellId"])
    enc_e = quote(eid, safe="")

    bulk_resp = show_sell_events_ops.bulk_generate_show_and_sell_slots(
        _op_req(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/bulk",
            path_params={"showAndSellId": eid},
            body={"expectedVersion": 1, "durationMinutes": 60, "capacity": 2},
        )
    )
    assert bulk_resp.status_code == 200, bulk_resp.body
    bulk_data = json.loads(bulk_resp.body)
    assert bulk_data["generatedCount"] == 4 and bulk_data["eventVersion"] == 2
    slot0 = bulk_data["event"]["slots"][0]
    slot0_id = str(slot0["slotId"])

    upsert_resp = show_sell_events_ops.upsert_show_and_sell_slot(
        _op_req(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots",
            path_params={"showAndSellId": eid},
            body={
                "expectedVersion": 2,
                "slotId": slot0_id,
                "startAt": slot0["startAt"],
                "endAt": slot0["endAt"],
                "capacity": 4,
            },
        )
    )
    assert upsert_resp.status_code == 200, upsert_resp.body
    assert json.loads(upsert_resp.body)["eventVersion"] == 3

    last_sid = str(bulk_data["event"]["slots"][-1]["slotId"])
    del_resp = show_sell_events_ops.delete_show_and_sell_slot(
        _op_req(
            "DELETE",
            f"/api/v1/show-and-sells/{enc_e}/slots/{quote(last_sid, safe='')}",
            path_params={"showAndSellId": eid, "slotId": last_sid},
            body={"expectedVersion": 3},
        )
    )
    assert del_resp.status_code == 200, del_resp.body

    su_st, su_body = _invoke(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote(slot0_id, safe='')}/signups",
        sub=PARENT_SUB,
        body={"profileId": PROFILE_1},
    )
    assert su_st == 201, su_body
    clock[0] = datetime(2026, 10, 10, 15, 30, tzinfo=UTC)
    work_resp = show_sell_signups_ops.confirm_show_and_sell_work(
        _op_req(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/work",
            path_params={"showAndSellId": eid},
            body={
                "expectedVersion": int(su_body["eventVersion"]),
                "entries": [{"profileId": PROFILE_1, "slotId": slot0_id, "actualMinutes": 45}],
            },
        )
    )
    assert work_resp.status_code == 200, work_resp.body
    work_data = json.loads(work_resp.body)
    assert work_data["confirmedCount"] == 1 and work_data["eventVersion"] == int(su_body["eventVersion"]) + 1

    # Unlocked cancel of an ACTIVE (already started) event with omitted reason deletes COMMIT# rows.
    cancel_st, cancel_body = _invoke(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/cancel",
        body={"expectedVersion": work_data["eventVersion"]},
    )
    assert cancel_st == 200, cancel_body
    assert cancel_body["deletedCommits"] == 1 and cancel_body["event"]["status"] == "CANCELLED"

    # Atomic cross-day reschedule on a clean future event.
    st_rs, rs_created = _invoke(
        "POST",
        f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC}",
        body={
            "locationName": "Reschedule Scope",
            "startAt": "2026-10-11T15:00:00Z",
            "endAt": "2026-10-11T17:00:00Z",
            "productIds": [CARAMEL],
        },
    )
    assert st_rs == 201, rs_created
    eid_rs = str(rs_created["event"]["showAndSellId"])
    patch_st, patch_body = _invoke(
        "PATCH",
        f"/api/v1/show-and-sells/{quote(eid_rs, safe='')}",
        body={
            "expectedVersion": 1,
            "startAt": "2026-10-12T15:00:00Z",
            "endAt": "2026-10-12T17:00:00Z",
        },
    )
    assert patch_st == 200 and patch_body["event"]["startAt"] == "2026-10-12T15:00:00Z", patch_body

    unit_writes = [
        (act, res)
        for act, res in recorder.dynamodb_checks
        if res.startswith(_table_arn(TABLE_NAMES["units"]))
        and act in {"dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"}
    ]
    assert unit_writes == []
    ledger_deletes = [
        (act, res)
        for act, res in recorder.dynamodb_checks
        if res.startswith(_table_arn(TABLE_NAMES["unit_campaign_ledger"])) and act == "dynamodb:DeleteItem"
    ]
    assert ledger_deletes
    assert_within_role_scope("lambda_show_sell_ops_execution", recorder)
