# cspell:ignore collab
from __future__ import annotations

import base64
import json
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import boto3
import pytest

from src.handlers import inventory_fulfillment_ops, rest_inventory
from src.storage import unit_ledger
from src.utils.errors import AppError, ErrorCode

OWNER_SUB = "owner-inv-1"
OTHER_SUB = "other-inv-2"
UNIT_PK = "UNIT#u-inv-1"
UC_PK = "UC#uc-inv-1"
CATALOG_ID = "CATALOG#cat-inv-1"
BUTTER = "PROD#butter"
CARAMEL = "PROD#caramel"
SCOUT_1 = "PROFILE#scout-1"
SCOUT_2 = "PROFILE#scout-2"
CAMP_1 = "CAMPAIGN#camp-1"
CAMP_2 = "CAMPAIGN#camp-2"
ORDER_1 = "ORDER#camp-1#o1"
ORDER_2 = "ORDER#camp-1#o2"
ENC_UC = quote(UC_PK, safe="")
ENC_O1 = quote(ORDER_1, safe="")
ENC_O2 = quote(ORDER_2, safe="")

_EXPECTED_V1_ROUTES = [
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}"),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/receipts"),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/adjustments"),
    ("PATCH", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/council-on-order"),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/custody/issue"),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/custody/return"),
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/movements"),
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/unit-orders"),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfill"),
    (
        "POST",
        "/api/v1/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfillments/{fulfillmentId}/reverse",
    ),
]


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any) -> None:
    pass


def _table(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _units() -> Any:
    return _table("kernelworx-units-ue1-dev")


def _catalogs() -> Any:
    return _table("kernelworx-catalogs-ue1-dev")


def _ledger() -> Any:
    return _table("kernelworx-unit-campaign-ledger-ue1-dev")


def _orders() -> Any:
    return _table("kernelworx-orders-v2-ue1-dev")


def _call(
    method: str,
    path: str,
    *,
    sub: str = OWNER_SUB,
    email: str | None = "admin@example.com",
    groups: list[str] | None = None,
    body: Any = None,
    query: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    claims: dict[str, Any] = {"sub": sub, "token_use": "id", "mfa": False}
    if email is not None:
        claims["email"] = email
    if groups is not None:
        claims["cognito:groups"] = groups
    event = {
        "httpMethod": method,
        "path": path,
        "queryStringParameters": query or {},
        "headers": {"content-type": "application/json", "x-requested-with": "fetch"},
        "body": json.dumps(body) if body is not None else "",
        "requestContext": {"requestId": "req-inv", "authorizer": {"claims": claims}},
    }
    resp = rest_inventory.lambda_handler(event, None)
    return resp["statusCode"], json.loads(resp["body"])


def _seed_base(*, is_active: bool = True, basis: str = "PHYSICAL_STOCK", include_catalog: bool = True) -> None:
    _units().put_item(
        Item={
            "pk": UNIT_PK,
            "sk": "METADATA",
            "unitId": UNIT_PK,
            "displayName": "Pack 42 Denver",
            "councilNeedBasis": basis,
        }
    )
    _units().put_item(
        Item={
            "pk": UNIT_PK,
            "sk": f"GRANT#ACCOUNT#{OWNER_SUB}",
            "unitId": UNIT_PK,
            "accountId": f"ACCOUNT#{OWNER_SUB}",
            "role": "UNIT_ADMIN",
        }
    )
    _units().put_item(
        Item={
            "pk": UC_PK,
            "sk": "METADATA",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "campaignName": "Fall 2026",
            "campaignYear": 2026,
            "catalogId": CATALOG_ID,
            "isActive": is_active,
            "version": 1,
        }
    )
    _units().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"MEMBER#{SCOUT_1}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": SCOUT_1,
            "campaignId": CAMP_1,
            "sellerName": "Avery Scout",
            "status": "ACTIVE",
            "joinedAt": "2026-09-01T00:00:00Z",
            "version": 1,
        }
    )
    _units().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"MEMBER#{SCOUT_2}",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
            "profileId": SCOUT_2,
            "campaignId": CAMP_2,
            "sellerName": "Blake Scout",
            "status": "REMOVED",
            "joinedAt": "2026-09-02T00:00:00Z",
            "version": 2,
        }
    )
    if include_catalog:
        _catalogs().put_item(
            Item={
                "catalogId": CATALOG_ID,
                "catalogName": "Fall Popcorn",
                "products": [
                    {"productId": BUTTER, "productName": "Butter", "priceCents": 2000, "sortOrder": 0},
                    {"productId": CARAMEL, "productName": "Caramel", "priceCents": 1500, "sortOrder": 1},
                    "invalid-entry",
                ],
            }
        )


def _seed_order(
    order_id: str = ORDER_1,
    *,
    campaign_id: str = CAMP_1,
    profile_id: str = SCOUT_1,
    uc_pk: str | None = UC_PK,
    sort_ts: str = "2026-10-01T00:00:00.000000Z",
    lines: list[dict[str, Any]] | None = None,
    fulfillments: list[dict[str, Any]] | None = None,
    fv: int = 0,
    seller_name: str = "",
) -> None:
    item: dict[str, Any] = {
        "campaignId": campaign_id,
        "orderId": order_id,
        "profileId": profile_id,
        "unitId": UNIT_PK,
        "orderSortKey": f"{sort_ts}#{order_id}",
        "orderDate": sort_ts[:10],
        "status": "CONFIRMED",
        "customerName": "Hidden Buyer",
        "customerPhone": "3035550199",
        "customerEmail": "hidden@example.com",
        "customerAddress": {"street": "42 Private Rd"},
        "notes": "Door code 1234",
        "receiptToken": "secret-token",
        "fulfillmentVersion": fv,
        "fulfillments": fulfillments if fulfillments is not None else [],
        "totalAmountCents": 20000,
        "lineItems": lines
        if lines is not None
        else [
            {
                "lineItemId": "line-1",
                "productId": BUTTER,
                "productName": "Butter",
                "quantity": 10,
                "fulfilledQuantity": 0,
            }
        ],
    }
    if uc_pk is not None:
        item["unitCampaignId"] = uc_pk
    if seller_name:
        item["sellerName"] = seller_name
    _orders().put_item(Item=item)


def _encode_token(payload: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")


def test_routes_registered_with_auth_and_no_store() -> None:
    routes = [r for r in rest_inventory.router.list_routes() if r.pattern.startswith("/api/v1/inventory")]
    assert [(r.method, r.pattern) for r in routes] == _EXPECTED_V1_ROUTES
    for spec in routes:
        assert spec.auth == "cognito"
        assert spec.require_mfa is False
        assert spec.cache_control == "no-store"


def test_helper_edge_cases() -> None:
    assert not hasattr(rest_inventory, "_member_seller_name")
    assert not hasattr(inventory_fulfillment_ops, "_member_seller_name")
    assert not hasattr(rest_inventory, "_as_int")
    assert not hasattr(rest_inventory, "_build_movement_item")
    assert not hasattr(rest_inventory, "_format_movement")
    assert unit_ledger.as_int(True, 7) == 7
    assert unit_ledger.as_int(5) == 5
    assert unit_ledger.as_int(Decimal("9")) == 9
    assert unit_ledger.as_int(Decimal("9.5"), 3) == 3
    assert unit_ledger.as_int("bad", 4) == 4
    assert unit_ledger.format_movement(
        {
            "movementId": "m1",
            "unitCampaignId": UC_PK,
            "movementType": "RECEIPT",
            "productId": BUTTER,
            "quantityDelta": 2,
            "actorAccountId": "ACCOUNT#a",
            "actorLabel": "a@example.com",
            "reason": "",
            "occurredAt": "2026-10-01T00:00:00Z",
        }
    ) == {
        "movementId": "m1",
        "unitCampaignId": UC_PK,
        "movementType": "RECEIPT",
        "productId": BUTTER,
        "quantityDelta": 2,
        "actorAccountId": "ACCOUNT#a",
        "actorLabel": "a@example.com",
        "reason": "",
        "occurredAt": "2026-10-01T00:00:00Z",
        "physicalDelta": 2,
        "soldInPossessionDelta": 0,
        "councilOnOrderDelta": 0,
        "custodyDelta": 0,
    }
    movement = unit_ledger.build_movement_item(
        unit_campaign_pk=UC_PK,
        movement_type="COUNCIL_ON_ORDER_UPDATED",
        product_id=BUTTER,
        quantity_delta=3,
        actor_account_id="ACCOUNT#a",
        actor_label="a@example.com",
        reason="Order placed",
        occurred_at="2026-10-01T00:00:00Z",
        movement_id="fixed-mov-id",
        new_council_on_order_qty=3,
    )
    assert movement["movementId"] == "fixed-mov-id"
    assert unit_ledger.format_movement(movement)["newCouncilOnOrderQty"] == 3
    with pytest.raises(AppError) as exc_info:
        rest_inventory._require_profile_id("PROFILE#")
    assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
    for bad_pid in ("PROFILE#a#b", "PROFILE#a/b", "PROFILE#a\\b", "PROFILE#a\x00b", "PROFILE#a\x7fb"):
        with pytest.raises(AppError) as exc_info:
            rest_inventory._require_profile_id(bad_pid)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
    for bad_text in ("   ", "bad\ntext", "bad\x00text", "bad\x7f text"):
        with pytest.raises(AppError) as exc_info:
            rest_inventory._require_non_blank_str(bad_text, "productId")
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT
    assert rest_inventory._optional_expected_version(None, "expectedBalanceVersion") is None
    assert rest_inventory._optional_expected_version(2, "expectedBalanceVersion") == 2
    assert rest_inventory._require_product_id("PROD#butter") == "PROD#butter"
    assert rest_inventory._require_product_id("PRODUCT#removed") == "PRODUCT#removed"
    assert rest_inventory._require_product_id("bare-prod") == "bare-prod"
    for bad_prod in (
        123,
        "",
        "   ",
        "PROD#",
        "#butter",
        "PROD#a#b",
        "PROD#a/b",
        "PROD#a\\b",
        " PROD#butter ",
        "PROD#butter ",
        " PROD#butter",
        "PROD#a\nb",
        "PROD#a\x00b",
        "PROD#" + "x" * 128,
    ):
        with pytest.raises(AppError) as exc_info:
            rest_inventory._require_product_id(bad_prod)
        assert exc_info.value.error_code == ErrorCode.INVALID_INPUT


def test_authz_and_actor_label_rules() -> None:
    _seed_base()
    status, _ = _call("GET", "/api/v1/inventory/unit-campaigns/UC%23")
    assert status == 404
    status, _ = _call("GET", "/api/v1/inventory/unit-campaigns/UC%23missing")
    assert status == 404
    _units().put_item(Item={"pk": "UC#no-unit", "sk": "METADATA", "unitCampaignId": "UC#no-unit"})
    status, _ = _call("GET", "/api/v1/inventory/unit-campaigns/UC%23no-unit")
    assert status == 404
    status, _ = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}", sub=OTHER_SUB)
    assert status == 404
    status, _ = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}", sub=OTHER_SUB, groups=["Admins"])
    assert status == 404

    status, data = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
        email="   ",
        body={"productId": BUTTER, "quantity": 1},
    )
    assert status == 201
    assert data["movement"]["actorLabel"] == f"ACCOUNT#{OWNER_SUB}"

    _units().delete_item(Key={"pk": UNIT_PK, "sk": f"GRANT#ACCOUNT#{OWNER_SUB}"})
    status, _ = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}")
    assert status == 404


def test_inventory_get_ss_sm_10_and_extras() -> None:
    _seed_base(basis="AFTER_ASSIGNMENTS")
    _seed_order(ORDER_1)
    _seed_order(
        ORDER_2,
        lines=[
            {"lineItemId": "l2", "productId": "", "quantity": 5, "fulfilledQuantity": 0},
            {"lineItemId": "l3", "productId": BUTTER, "quantity": 2, "fulfilledQuantity": 2},
        ],
    )
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"BAL#{BUTTER}",
            "productId": BUTTER,
            "kernelPhysicalQty": 6,
            "soldInPossessionQty": 0,
            "councilOnOrderQty": 3,
            "version": 2,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}",
            "profileId": SCOUT_1,
            "campaignId": CAMP_1,
            "productId": BUTTER,
            "withScoutQty": 2,
            "version": 1,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"CUSTODY#{SCOUT_2}#{CARAMEL}",
            "profileId": SCOUT_2,
            "campaignId": CAMP_2,
            "productId": CARAMEL,
            "withScoutQty": 0,
            "version": 1,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": "CUSTODY#PROFILE#ghost#PROD#extra",
            "profileId": "PROFILE#ghost",
            "campaignId": "CAMPAIGN#ghost",
            "productId": "PROD#extra",
            "withScoutQty": 1,
            "version": 1,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"ALLOC#{BUTTER}#EVENT#open",
            "productId": BUTTER,
            "status": "OPEN",
            "remainingQty": 4,
            "version": 1,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"ALLOC#{BUTTER}#EVENT#released",
            "productId": BUTTER,
            "status": "RELEASED",
            "remainingQty": 99,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": "WE_OWE#open",
            "productId": BUTTER,
            "status": "OPEN",
            "remainingQty": 3,
            "reservedQty": 3,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": "WE_OWE#closed",
            "productId": BUTTER,
            "status": "CLOSED",
            "remainingQty": 10,
            "reservedQty": 0,
        }
    )
    _ledger().put_item(Item={"pk": UC_PK, "sk": "OTHER#open", "productId": BUTTER, "status": "OPEN"})
    _ledger().put_item(Item={"pk": UC_PK, "sk": "MOV#2026-10-01#m0", "movementId": "m0"})
    _units().put_item(Item={"pk": UC_PK, "sk": "MEMBER#"})

    status, data = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}")
    assert status == 200
    assert data["councilNeedBasis"] == "AFTER_ASSIGNMENTS"
    by_pid = {p["productId"]: p for p in data["products"]}
    butter = by_pid[BUTTER]
    assert butter["kernelPhysicalQty"] == 6
    assert butter["withScoutQty"] == 2
    assert butter["totalUnitOwnedUndeliveredQty"] == 8
    assert butter["assignedOpenQty"] == 4
    assert butter["unassignedKernelQty"] == 2
    assert butter["councilOnOrderQty"] == 3
    assert butter["physicalStockCouncilNeed"] == 4
    assert butter["afterAssignmentsCouncilNeed"] == 8
    assert "PROD#extra" in by_pid
    assert len(data["custodyBalances"]) == 2
    ghost_row = next(c for c in data["custodyBalances"] if c["profileId"] == "PROFILE#ghost")
    assert ghost_row["memberStatus"] == "REMOVED"

    # Fulfill 1 KERNEL_STOCK -> demand=9, sellable=5, unassigned=1 -> needs stay 4 and 8.
    status, f1 = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={"lineItemId": "line-1", "source": "KERNEL_STOCK", "quantity": 1, "expectedFulfillmentVersion": 0},
    )
    assert status == 200
    status, after_kernel = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}")
    b2 = next(p for p in after_kernel["products"] if p["productId"] == BUTTER)
    assert b2["physicalStockCouncilNeed"] == 4
    assert b2["afterAssignmentsCouncilNeed"] == 8

    # Fulfill 1 EXTERNAL_COUNCIL -> demand=8 -> needs become 3 and 7, councilOnOrder stays 3.
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={
            "lineItemId": "line-1",
            "source": "EXTERNAL_COUNCIL",
            "quantity": 1,
            "expectedFulfillmentVersion": f1["order"]["fulfillmentVersion"],
        },
    )
    assert status == 200
    status, after_ext = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}")
    b3 = next(p for p in after_ext["products"] if p["productId"] == BUTTER)
    assert b3["physicalStockCouncilNeed"] == 3
    assert b3["afterAssignmentsCouncilNeed"] == 7
    assert b3["councilOnOrderQty"] == 3


def test_get_inventory_missing_catalog_returns_404() -> None:
    _seed_base(include_catalog=False)
    status, _ = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}")
    assert status == 404


def test_receipts_adjustments_council_on_order_and_idempotency() -> None:
    _seed_base(is_active=False)

    status, _ = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts", body="not-a-dict")
    assert status == 400
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
        body={"productId": "PROD#unknown", "quantity": 1},
    )
    assert status == 400

    receipt_body = {
        "productId": BUTTER,
        "quantity": 5,
        "reason": "Opening delivery",
        "expectedVersion": 0,
        "idempotencyKey": "rcpt-1",
    }
    status, r1 = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts", body=receipt_body)
    assert status == 201
    assert r1["balance"]["kernelPhysicalQty"] == 5
    assert r1["balance"]["version"] == 1
    assert r1["movement"]["actorLabel"] == "admin@example.com"

    # Idempotent replay succeeds even after balance version moved to 1.
    status, r1_replay = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts", body=receipt_body)
    assert status == 201
    assert r1_replay == r1

    # Payload mismatch with same idempotencyKey fails with 400.
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
        body={**receipt_body, "quantity": 6},
    )
    assert status == 400

    # Stale version conflict.
    status, conflict = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
        body={"productId": BUTTER, "quantity": 1, "expectedVersion": 0},
    )
    assert status == 409
    assert conflict["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    # Second receipt uses update branch.
    status, r2 = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
        body={"productId": BUTTER, "quantity": 3, "expectedVersion": 1},
    )
    assert status == 201
    assert r2["balance"]["kernelPhysicalQty"] == 8
    assert r2["balance"]["version"] == 2

    # Adjustment requires non-blank reason.
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/adjustments",
        body={"productId": BUTTER, "quantityDelta": -1, "reason": "   ", "expectedVersion": 2},
    )
    assert status == 400

    # Adjustment exceeding sellable stock fails.
    status, short = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/adjustments",
        body={"productId": BUTTER, "quantityDelta": -9, "reason": "Write-off", "expectedVersion": 2},
    )
    assert status == 409
    assert short["error"]["details"]["subcode"] == "INSUFFICIENT_SELLABLE_STOCK"

    # Positive adjustment on new product (expectedVersion=0 Put branch) + replay.
    adj_new = {
        "productId": CARAMEL,
        "quantityDelta": 4,
        "reason": "Volunteer donation",
        "expectedVersion": 0,
        "idempotencyKey": "adj-new-1",
    }
    status, a_new = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/adjustments", body=adj_new)
    assert status == 201
    assert a_new["balance"]["kernelPhysicalQty"] == 4
    status, a_new_replay = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/adjustments", body=adj_new)
    assert status == 201
    assert a_new_replay == a_new

    # Negative adjustment on existing product (Update branch).
    status, a_neg = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/adjustments",
        body={"productId": BUTTER, "quantityDelta": -2, "reason": "Volunteer gift", "expectedVersion": 2},
    )
    assert status == 201
    assert a_neg["balance"]["kernelPhysicalQty"] == 6
    assert a_neg["balance"]["version"] == 3

    # Council on order signed delta update (existing Update branch + idempotency replay).
    coo_body = {
        "productId": BUTTER,
        "quantityDelta": 10,
        "reason": "Council PO",
        "expectedVersion": 3,
        "idempotencyKey": "coo-1",
    }
    status, coo = _call("PATCH", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/council-on-order", body=coo_body)
    assert status == 200
    assert coo["balance"]["councilOnOrderQty"] == 10
    assert coo["movement"]["quantityDelta"] == 10
    assert coo["movement"]["councilOnOrderDelta"] == 10
    assert coo["movement"]["physicalDelta"] == 0
    assert coo["movement"]["movementType"] == "COUNCIL_ON_ORDER_ADJUSTMENT"
    assert coo["movement"]["newCouncilOnOrderQty"] == 10
    status, coo_replay = _call("PATCH", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/council-on-order", body=coo_body)
    assert status == 200
    assert coo_replay == coo

    # Negative signed delta reduces councilOnOrderQty.
    status, coo_neg = _call(
        "PATCH",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/council-on-order",
        body={"productId": BUTTER, "quantityDelta": -4, "expectedVersion": 4},
    )
    assert status == 200
    assert coo_neg["balance"]["councilOnOrderQty"] == 6
    assert coo_neg["movement"]["councilOnOrderDelta"] == -4
    assert coo_neg["movement"]["newCouncilOnOrderQty"] == 6

    # Zero delta or legacy field rejected with 400 INVALID_INPUT.
    for bad_body in (
        {"productId": BUTTER, "quantityDelta": 0, "expectedVersion": 5},
        {"productId": BUTTER, "councilOnOrderQty": 5, "expectedVersion": 5},
        {"productId": BUTTER, "quantityDelta": "3", "expectedVersion": 5},
    ):
        st_bad_coo, bad_coo = _call(
            "PATCH", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/council-on-order", body=bad_body
        )
        assert st_bad_coo == 400 and bad_coo["errorCode"] == ErrorCode.INVALID_INPUT

    # Negative result rejected with 409 CONFLICT INSUFFICIENT_COUNCIL_ON_ORDER.
    st_below, below = _call(
        "PATCH",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/council-on-order",
        body={"productId": BUTTER, "quantityDelta": -7, "expectedVersion": 5},
    )
    assert st_below == 409
    assert below["error"]["details"]["subcode"] == "INSUFFICIENT_COUNCIL_ON_ORDER"

    # Council on order Put branch for brand new balance row.
    _catalogs().update_item(
        Key={"catalogId": CATALOG_ID},
        UpdateExpression="SET products = list_append(products, :extra)",
        ExpressionAttributeValues={
            ":extra": [{"productId": "PROD#kettle", "productName": "Kettle", "priceCents": 1800}]
        },
    )
    status, coo_new = _call(
        "PATCH",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/council-on-order",
        body={"productId": "PROD#kettle", "quantityDelta": 7, "expectedVersion": 0},
    )
    assert status == 200
    assert coo_new["balance"]["councilOnOrderQty"] == 7
    assert coo_new["balance"]["kernelPhysicalQty"] == 0
    assert coo_new["balance"]["version"] == 1

    # Brand new balance with negative delta cannot go below zero (expectedVersion=0).
    st_new_neg, new_neg = _call(
        "PATCH",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/council-on-order",
        body={"productId": CARAMEL, "quantityDelta": -1, "expectedVersion": 1},
    )
    assert st_new_neg == 409
    assert new_neg["error"]["details"]["subcode"] == "INSUFFICIENT_COUNCIL_ON_ORDER"


def test_custody_issue_and_return_rules() -> None:
    _seed_base(is_active=True)
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
        body={"productId": BUTTER, "quantity": 6, "expectedVersion": 0},
    )
    assert status == 201

    # Missing member -> 404.
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={"profileId": "PROFILE#nobody", "productId": BUTTER, "quantity": 1, "expectedBalanceVersion": 1},
    )
    assert status == 404

    # Removed Scout cannot receive new custody.
    status, removed_err = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={"profileId": SCOUT_2, "productId": BUTTER, "quantity": 1, "expectedBalanceVersion": 1},
    )
    assert status == 409
    assert removed_err["error"]["details"]["subcode"] == "SCOUT_NOT_ACTIVE"

    # First issue creates CUSTODY# (Put branch) + idempotency replay.
    issue_body = {
        "profileId": SCOUT_1,
        "productId": BUTTER,
        "quantity": 3,
        "expectedBalanceVersion": 1,
        "expectedCustodyVersion": 0,
        "idempotencyKey": "issue-1",
    }
    status, i1 = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue", body=issue_body)
    assert status == 201
    assert i1["balance"]["kernelPhysicalQty"] == 3
    assert i1["custody"]["withScoutQty"] == 3
    status, i1_replay = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue", body=issue_body)
    assert status == 201
    assert i1_replay == i1

    # Second issue updates existing CUSTODY# (Update branch).
    status, i2 = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": 2,
            "expectedBalanceVersion": 2,
            "expectedCustodyVersion": 1,
        },
    )
    assert status == 201
    assert i2["balance"]["kernelPhysicalQty"] == 1
    assert i2["custody"]["withScoutQty"] == 5

    # Insufficient sellable stock.
    status, short = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": 2,
            "expectedBalanceVersion": 3,
            "expectedCustodyVersion": 2,
        },
    )
    assert status == 409
    assert short["error"]["details"]["subcode"] == "INSUFFICIENT_SELLABLE_STOCK"

    # Return more than held fails.
    status, custody_short = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": 9,
            "expectedBalanceVersion": 3,
            "expectedCustodyVersion": 2,
        },
    )
    assert status == 409
    assert custody_short["error"]["details"]["subcode"] == "INSUFFICIENT_CUSTODY_STOCK"

    # Deactivate UC: issue still allowed for ACTIVE members (removed Scouts still blocked), return still allowed.
    _units().update_item(
        Key={"pk": UC_PK, "sk": "METADATA"},
        UpdateExpression="SET isActive = :false",
        ExpressionAttributeValues={":false": False},
    )
    status, inactive_issue = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": 1,
            "expectedBalanceVersion": 3,
            "expectedCustodyVersion": 2,
        },
    )
    assert status == 201
    assert inactive_issue["balance"]["kernelPhysicalQty"] == 0
    assert inactive_issue["custody"]["withScoutQty"] == 6

    st_removed_inactive, removed_inactive = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={"profileId": SCOUT_2, "productId": BUTTER, "quantity": 1, "expectedBalanceVersion": 4},
    )
    assert st_removed_inactive == 409
    assert removed_inactive["error"]["details"]["subcode"] == "SCOUT_NOT_ACTIVE"

    return_body = {
        "profileId": SCOUT_1,
        "productId": BUTTER,
        "quantity": 2,
        "expectedBalanceVersion": 4,
        "expectedCustodyVersion": 3,
        "idempotencyKey": "ret-1",
    }
    status, ret = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return", body=return_body)
    assert status == 201
    assert ret["balance"]["kernelPhysicalQty"] == 2
    assert ret["custody"]["withScoutQty"] == 4
    assert ret["balances"] == [ret["balance"]]
    assert ret["custodies"] == [ret["custody"]]
    assert ret["movements"] == [ret["movement"]]
    status, ret_replay = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return", body=return_body)
    assert status == 201
    assert ret_replay == ret

    # Return for REMOVED Scout when BAL# row does not exist yet (Put branch).
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"CUSTODY#{SCOUT_2}#{CARAMEL}",
            "profileId": SCOUT_2,
            "campaignId": CAMP_2,
            "productId": CARAMEL,
            "withScoutQty": 2,
            "version": 1,
        }
    )
    status, ret_removed = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={
            "profileId": SCOUT_2,
            "productId": CARAMEL,
            "quantity": 1,
            "expectedBalanceVersion": 0,
            "expectedCustodyVersion": 1,
        },
    )
    assert status == 201
    assert ret_removed["balance"]["kernelPhysicalQty"] == 1
    assert ret_removed["balance"]["version"] == 1
    assert ret_removed["custody"]["withScoutQty"] == 1


def test_movements_and_unit_orders_pagination_and_redaction() -> None:
    _seed_base()
    _seed_order(ORDER_1, sort_ts="2026-10-01T00:00:00.000000Z")
    _seed_order(ORDER_2, sort_ts="2026-10-02T00:00:00.000000Z", seller_name="Stored Name")
    _units().put_item(Item={"pk": UC_PK, "sk": "MEMBER#no-profile"})
    for idx in range(3):
        _call(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
            body={"productId": BUTTER, "quantity": 1, "expectedVersion": idx},
        )

    # Limit validation.
    for bad_limit in ("abc", "0", "101"):
        status, _ = _call(
            "GET",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
            query={"limit": bad_limit},
        )
        assert status == 400

    # Tampered tokens rejected before touching DynamoDB.
    for bad_token in (
        "not-base64!!!",
        _encode_token(["not-a-dict"]),
        _encode_token({"pk": "UC#other", "sk": "MOV#1"}),
        _encode_token({"pk": UC_PK, "sk": "BAL#1"}),
        _encode_token({"pk": UC_PK, "sk": "MOV#"}),
        _encode_token({"pk": UC_PK, "sk": "MOV#1\x00"}),
        _encode_token({"pk": UC_PK, "sk": ""}),
    ):
        status, _ = _call(
            "GET",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
            query={"nextToken": bad_token},
        )
        assert status == 400

    status, p1 = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements", query={"limit": "2"})
    assert status == 200
    assert len(p1["movements"]) == 2
    assert p1["nextToken"]
    status, p2 = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"limit": "2", "nextToken": p1["nextToken"]},
    )
    assert status == 200
    assert len(p2["movements"]) == 1
    assert p2["nextToken"] is None

    # Unit orders pagination + strict PII redaction + cursor pinning.
    bad_order_token = _encode_token(
        {"unitCampaignId": "UC#other", "orderSortKey": "s", "campaignId": CAMP_1, "orderId": ORDER_1}
    )
    status, _ = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders",
        query={"nextToken": bad_order_token},
    )
    assert status == 400

    status, o1 = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders", query={"limit": "1"})
    assert status == 200
    assert len(o1["orders"]) == 1
    assert o1["orders"][0]["orderId"] == ORDER_2
    assert o1["orders"][0]["sellerName"] == "Stored Name"
    assert o1["nextToken"]
    status, o2 = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders",
        query={"limit": "1", "nextToken": o1["nextToken"]},
    )
    assert status == 200
    assert len(o2["orders"]) == 1
    assert o2["orders"][0]["orderId"] == ORDER_1
    assert o2["orders"][0]["sellerName"] == "Avery Scout"
    assert o2["nextToken"] is None

    combined = json.dumps([*o1["orders"], *o2["orders"]])
    for pii_field in ("customerName", "customerPhone", "customerEmail", "customerAddress", "notes", "receiptToken"):
        assert pii_field not in combined


def test_fulfill_and_reverse_all_sources_and_errors() -> None:
    _seed_base()
    _seed_order(ORDER_1)
    _seed_order(ORDER_2, uc_pk="UC#other")

    # Bad order ID / missing order / cross-UC order -> 404.
    for bad_oid in ("ORDER%23", "ORDER%23missing", ENC_O2):
        status, _ = _call(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{bad_oid}/fulfill",
            body={"lineItemId": "line-1", "source": "EXTERNAL_COUNCIL", "quantity": 1, "expectedFulfillmentVersion": 0},
        )
        assert status == 404

    # Stale GSI hit where base row disappeared -> 404.
    _orders().put_item(
        Item={
            "campaignId": CAMP_1,
            "orderId": "ORDER#camp-1#ghost",
            "unitCampaignId": UC_PK,
            "orderSortKey": "2026-10-03T00:00:00.000000Z#ORDER#camp-1#ghost",
        }
    )
    from unittest.mock import patch

    from src.utils.dynamodb import clear_all_overrides, override_table

    real_orders = _orders()
    orig_get_item = real_orders.get_item

    def _missing_base(**kwargs: Any) -> dict[str, Any]:
        if kwargs.get("Key", {}).get("orderId") == "ORDER#camp-1#ghost":
            return {}
        return orig_get_item(**kwargs)

    override_table("orders", real_orders)
    try:
        with patch.object(real_orders, "get_item", side_effect=_missing_base):
            status, _ = _call(
                "POST",
                f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/ORDER%23camp-1%23ghost/fulfill",
                body={
                    "lineItemId": "line-1",
                    "source": "EXTERNAL_COUNCIL",
                    "quantity": 1,
                    "expectedFulfillmentVersion": 0,
                },
            )
    finally:
        clear_all_overrides()
    assert status == 404

    # Fulfill KERNEL_STOCK without stock fails.
    status, err = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={"lineItemId": "line-1", "source": "KERNEL_STOCK", "quantity": 1, "expectedFulfillmentVersion": 0},
    )
    assert status == 409
    assert err["error"]["details"]["subcode"] == "INSUFFICIENT_SELLABLE_STOCK"

    # Manual SCOUT_CUSTODY fulfillment is rejected with 400 INVALID_INPUT.
    status, err = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={"lineItemId": "line-1", "source": "SCOUT_CUSTODY", "quantity": 1, "expectedFulfillmentVersion": 0},
    )
    assert status == 400 and err["errorCode"] == ErrorCode.INVALID_INPUT

    # Seed balance & custody, test explicit version mismatch.
    _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
        body={"productId": BUTTER, "quantity": 5, "expectedVersion": 0},
    )
    _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={"profileId": SCOUT_1, "productId": BUTTER, "quantity": 2, "expectedBalanceVersion": 1},
    )
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={
            "lineItemId": "line-1",
            "source": "KERNEL_STOCK",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
            "expectedBalanceVersion": 99,
        },
    )
    assert status == 409

    # Fulfill KERNEL_STOCK + idempotency replay.
    k_body = {
        "lineItemId": "line-1",
        "source": "KERNEL_STOCK",
        "quantity": 1,
        "expectedFulfillmentVersion": 0,
        "expectedBalanceVersion": 2,
        "idempotencyKey": "ful-k1",
    }
    status, fk = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill", body=k_body)
    assert status == 200
    assert fk["order"]["fulfillmentVersion"] == 1
    assert "totalAmountCents" not in fk["order"] and "status" not in fk["order"]
    status, fk_replay = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill", body=k_body)
    assert status == 200
    assert fk_replay == fk

    # Fulfill COUNCIL_DIRECT (no stock deduction, no stock version check needed).
    status, fs = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={
            "lineItemId": "line-1",
            "source": "COUNCIL_DIRECT",
            "quantity": 1,
            "expectedFulfillmentVersion": 1,
        },
    )
    assert status == 200
    assert fs["order"]["fulfillmentVersion"] == 2
    assert fs["fulfillment"]["source"] == "COUNCIL_DIRECT"

    # Fulfill EXTERNAL_COUNCIL normalizes to COUNCIL_DIRECT.
    status, fe = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={"lineItemId": "line-1", "source": "EXTERNAL_COUNCIL", "quantity": 1, "expectedFulfillmentVersion": 2},
    )
    assert status == 200
    assert fe["order"]["fulfillmentVersion"] == 3
    assert fe["fulfillment"]["source"] == "COUNCIL_DIRECT"
    direct_movements = [
        m for m in _ledger().scan()["Items"] if m.get("movementType") == "ORDER_FULFILLMENT_COUNCIL_DIRECT"
    ]
    assert len(direct_movements) == 2
    assert all(
        m["physicalDelta"] == 0 and m["councilOnOrderDelta"] == 0 and m["custodyDelta"] == 0 for m in direct_movements
    )

    # Reason is required on reversal (missing, blank, non-string all 400 INVALID_INPUT).
    rev_url = f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fs['fulfillment']['fulfillmentId']}/reverse"
    for bad_rev_body in (
        {"expectedFulfillmentVersion": 3},
        {"expectedFulfillmentVersion": 3, "reason": "  "},
        {"expectedFulfillmentVersion": 3, "reason": 5},
    ):
        st_bad_rev, bad_rev = _call("POST", rev_url, body=bad_rev_body)
        assert st_bad_rev == 400 and bad_rev["errorCode"] == ErrorCode.INVALID_INPUT

    # Reverse KERNEL_STOCK (Update branch) + idempotency replay + ALREADY_REVERSED + INVALID_REVERSAL_TARGET.
    rev_k_body = {
        "expectedFulfillmentVersion": 3,
        "expectedBalanceVersion": 3,
        "reason": "Customer request",
        "idempotencyKey": "rev-k1",
    }
    status, rk = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fk['fulfillment']['fulfillmentId']}/reverse",
        body=rev_k_body,
    )
    assert status == 200
    assert rk["order"]["fulfillmentVersion"] == 4
    status, rk_replay = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fk['fulfillment']['fulfillmentId']}/reverse",
        body=rev_k_body,
    )
    assert status == 200
    assert rk_replay == rk

    status, already = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fk['fulfillment']['fulfillmentId']}/reverse",
        body={"expectedFulfillmentVersion": 4, "reason": "Again"},
    )
    assert status == 409
    assert already["error"]["details"]["subcode"] == "ALREADY_REVERSED"

    status, bad_target = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{rk['reversal']['fulfillmentId']}/reverse",
        body={"expectedFulfillmentVersion": 4, "reason": "Wrong target"},
    )
    assert status == 409
    assert bad_target["error"]["details"]["subcode"] == "INVALID_REVERSAL_TARGET"

    # Reverse COUNCIL_DIRECT / EXTERNAL_COUNCIL (no stock write).
    status, rs = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fs['fulfillment']['fulfillmentId']}/reverse",
        body={"expectedFulfillmentVersion": 4, "reason": "Council correction"},
    )
    assert status == 200
    status, re = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fe['fulfillment']['fulfillmentId']}/reverse",
        body={"expectedFulfillmentVersion": rs["order"]["fulfillmentVersion"], "reason": "Council correction 2"},
    )
    assert status == 200
    assert re["order"]["fulfillmentVersion"] == 6

    # Reverse pre-existing SCOUT_CUSTODY fulfillment (consumed at order creation) restores custody bucket.
    _seed_order(
        "ORDER#camp-1#custody-pre",
        lines=[{"lineItemId": "l1", "productId": BUTTER, "quantity": 2, "fulfilledQuantity": 1}],
        fulfillments=[
            {
                "fulfillmentId": "f-sc-pre",
                "recordType": "FULFILLMENT",
                "lineItemId": "l1",
                "productId": BUTTER,
                "quantity": 1,
                "source": "SCOUT_CUSTODY",
                "movementId": "m-sc-pre",
                "actorAccountId": f"ACCOUNT#{OWNER_SUB}",
                "actorLabel": "admin@example.com",
                "createdAt": "2026-10-01T00:00:00Z",
                "reason": "",
            }
        ],
        fv=1,
    )
    custody_before = _ledger().get_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}"})["Item"]["withScoutQty"]
    st_rsc, rsc = _call(
        "POST",
        "/api/v1/inventory/unit-campaigns/UC%23uc-inv-1/orders/ORDER%23camp-1%23custody-pre/fulfillments/f-sc-pre/reverse",
        body={"expectedFulfillmentVersion": 1, "reason": "Return custody"},
    )
    assert st_rsc == 200
    custody_after_row = _ledger().get_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}"})["Item"]
    assert custody_after_row["withScoutQty"] == custody_before + 1
    sc_rev_mov = _ledger().get_item(
        Key={"pk": UC_PK, "sk": f"MOV#{rsc['reversal']['createdAt']}#{rsc['reversal']['movementId']}"}
    )["Item"]
    assert sc_rev_mov["physicalDelta"] == 0
    assert sc_rev_mov["custodyDelta"] == 1
    assert sc_rev_mov["reason"] == "Return custody"

    # Reverse Put branches when BAL# or CUSTODY# row was deleted prior to reversal.
    _ledger().delete_item(Key={"pk": UC_PK, "sk": f"BAL#{BUTTER}"})
    _ledger().delete_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}"})
    _seed_order(
        "ORDER#camp-1#orphan",
        fv=2,
        lines=[{"lineItemId": "l1", "productId": BUTTER, "quantity": 2, "fulfilledQuantity": 2}],
        fulfillments=[
            {
                "fulfillmentId": "f-k",
                "recordType": "FULFILLMENT",
                "lineItemId": "l1",
                "productId": BUTTER,
                "quantity": 1,
                "source": "KERNEL_STOCK",
                "movementId": "m-k",
                "actorAccountId": f"ACCOUNT#{OWNER_SUB}",
                "actorLabel": "admin@example.com",
                "createdAt": "2026-10-01T00:00:00Z",
                "reason": "",
            },
            {
                "fulfillmentId": "f-c",
                "recordType": "FULFILLMENT",
                "lineItemId": "l1",
                "productId": BUTTER,
                "quantity": 1,
                "source": "SCOUT_CUSTODY",
                "movementId": "m-c",
                "actorAccountId": f"ACCOUNT#{OWNER_SUB}",
                "actorLabel": "admin@example.com",
                "createdAt": "2026-10-01T00:00:00Z",
                "reason": "",
            },
        ],
    )
    status, rk_put = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/ORDER%23camp-1%23orphan/fulfillments/f-k/reverse",
        body={"expectedFulfillmentVersion": 2, "reason": "Restore stock"},
    )
    assert status == 200
    assert rk_put["order"]["fulfillmentVersion"] == 3
    rk_put_mov = _ledger().get_item(
        Key={"pk": UC_PK, "sk": f"MOV#{rk_put['reversal']['createdAt']}#{rk_put['reversal']['movementId']}"}
    )["Item"]
    assert rk_put_mov["physicalDelta"] == 1 and rk_put_mov["custodyDelta"] == 0
    status, rc_put = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/ORDER%23camp-1%23orphan/fulfillments/f-c/reverse",
        body={"expectedFulfillmentVersion": 3, "reason": "Restore custody"},
    )
    assert status == 200
    assert rc_put["order"]["fulfillmentVersion"] == 4
    assert _ledger().get_item(Key={"pk": UC_PK, "sk": f"BAL#{BUTTER}"})["Item"]["kernelPhysicalQty"] == 1
    assert _ledger().get_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}"})["Item"]["withScoutQty"] == 1


def test_idempotency_fingerprint_scopes_order_and_fulfillment_ids() -> None:
    _seed_base()
    _seed_order("ORDER#camp-1#o1")
    _seed_order("ORDER#camp-1#o2")
    status, f1 = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/ORDER%23camp-1%23o1/fulfill",
        body={
            "lineItemId": "line-1",
            "source": "EXTERNAL_COUNCIL",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
            "idempotencyKey": "shared-fulfill-key",
        },
    )
    assert status == 200
    # Reusing the same idempotency key on a different order must fail instead of silently replaying o1.
    status, mismatch = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/ORDER%23camp-1%23o2/fulfill",
        body={
            "lineItemId": "line-1",
            "source": "EXTERNAL_COUNCIL",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
            "idempotencyKey": "shared-fulfill-key",
        },
    )
    assert status == 400
    assert "Idempotency key reused" in mismatch["error"]["message"]

    status, f2 = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/ORDER%23camp-1%23o2/fulfill",
        body={
            "lineItemId": "line-1",
            "source": "EXTERNAL_COUNCIL",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
            "idempotencyKey": "o2-fulfill-key",
        },
    )
    assert status == 200
    fid1 = f1["fulfillment"]["fulfillmentId"]
    fid2 = f2["fulfillment"]["fulfillmentId"]
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/ORDER%23camp-1%23o1/fulfillments/{fid1}/reverse",
        body={"expectedFulfillmentVersion": 1, "reason": "Undo", "idempotencyKey": "shared-rev-key"},
    )
    assert status == 200
    status, rev_mismatch = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/ORDER%23camp-1%23o2/fulfillments/{fid2}/reverse",
        body={"expectedFulfillmentVersion": 1, "reason": "Undo", "idempotencyKey": "shared-rev-key"},
    )
    assert status == 400
    assert "Idempotency key reused" in rev_mismatch["error"]["message"]


def test_off_catalog_product_custody_return_and_in_catalog_flag() -> None:
    _seed_base()
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"CUSTODY#{SCOUT_1}#PRODUCT#removed",
            "profileId": SCOUT_1,
            "campaignId": CAMP_1,
            "productId": "PRODUCT#removed",
            "withScoutQty": 2,
            "version": 1,
        }
    )
    status, inv = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}")
    assert status == 200
    by_pid = {p["productId"]: p for p in inv["products"]}
    assert by_pid[BUTTER]["inCatalog"] is True
    assert by_pid["PRODUCT#removed"]["inCatalog"] is False

    status, returned = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={
            "profileId": SCOUT_1,
            "productId": "PRODUCT#removed",
            "quantity": 2,
            "expectedBalanceVersion": 0,
            "expectedCustodyVersion": 1,
        },
    )
    assert status == 201
    assert returned["custody"]["withScoutQty"] == 0
    assert returned["balance"]["kernelPhysicalQty"] == 2


def test_round2_security_audit_perf_sparse_gsi_and_live_names(capsys: pytest.CaptureFixture[str]) -> None:
    from unittest.mock import patch

    from boto3.dynamodb.conditions import Key

    _seed_base(is_active=True)
    profiles = _table("kernelworx-profiles-v2-ue1-dev")
    profiles.put_item(
        Item={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": SCOUT_1, "sellerName": "Renamed Avery"}
    )
    profiles.put_item(
        Item={"ownerAccountId": "ACCOUNT#other-owner", "profileId": SCOUT_2, "sellerName": "Renamed Blake"}
    )
    profiles.put_item(Item={"ownerAccountId": "ACCOUNT#blank", "profileId": "PROFILE#blank", "sellerName": ""})
    _units().update_item(
        Key={"pk": UC_PK, "sk": f"MEMBER#{SCOUT_1}"},
        UpdateExpression="SET profileOwnerAccountId = :owner",
        ExpressionAttributeValues={":owner": f"ACCOUNT#{OWNER_SUB}"},
    )
    _seed_order(ORDER_1, seller_name="Stale Order Name")
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"CUSTODY#{SCOUT_1}#{BUTTER}",
            "profileId": SCOUT_1,
            "campaignId": CAMP_1,
            "productId": BUTTER,
            "withScoutQty": 1,
            "version": 1,
        }
    )

    # ARCH-4: issue_custody rejects unknown/off-catalog products.
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
        body={"productId": BUTTER, "quantity": 6, "expectedVersion": 0},
    )
    assert status == 201
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={"profileId": SCOUT_1, "productId": "PROD#off-catalog", "quantity": 1, "expectedBalanceVersion": 1},
    )
    assert status == 400

    # SEC-1: return_custody rejects non-members with 404.
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={
            "profileId": "PROFILE#non-member",
            "productId": BUTTER,
            "quantity": 1,
            "expectedBalanceVersion": 1,
            "expectedCustodyVersion": 0,
        },
    )
    assert status == 404

    # SEC-2: issue_custody allows omitting expectedCustodyVersion and replays cleanly; stale explicit fails 409.
    issue_body = {
        "profileId": SCOUT_1,
        "productId": BUTTER,
        "quantity": 2,
        "expectedBalanceVersion": 1,
        "idempotencyKey": "issue-no-custody-ver",
    }
    status, issued1 = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue", body=issue_body)
    assert status == 201
    assert issued1["custody"]["withScoutQty"] == 3
    status, issued1_replay = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue", body=issue_body)
    assert status == 201
    assert issued1_replay == issued1
    status, stale_issue = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": 1,
            "expectedBalanceVersion": 2,
            "expectedCustodyVersion": 0,
        },
    )
    assert status == 409

    # ARCH-3: MOV# rows carry scoutProfileId, never profileId, so profileId-sk-index stays strictly sparse.
    mov_items = _ledger().query(KeyConditionExpression=Key("pk").eq(UC_PK) & Key("sk").begins_with("MOV#"))["Items"]
    issue_mov = next(item for item in mov_items if item["movementType"] == "CUSTODY_ISSUE")
    assert issue_mov["scoutProfileId"] == SCOUT_1
    assert "profileId" not in issue_mov
    assert issued1["movement"]["profileId"] == SCOUT_1
    gsi_items = _ledger().query(
        IndexName="profileId-sk-index",
        KeyConditionExpression=Key("profileId").eq(SCOUT_1),
    )["Items"]
    assert all(not item["sk"].startswith("MOV#") for item in gsi_items)

    # SEC-4: negative adjustment emits INVENTORY_NEGATIVE_ADJUSTMENT; positive does not.
    capsys.readouterr()
    status, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/adjustments",
        body={"productId": BUTTER, "quantityDelta": 1, "reason": "Found", "expectedVersion": 2},
    )
    assert status == 201
    assert "INVENTORY_NEGATIVE_ADJUSTMENT" not in capsys.readouterr().out

    status, neg_adj = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/adjustments",
        body={"productId": BUTTER, "quantityDelta": -1, "reason": "Damaged", "expectedVersion": 3},
    )
    assert status == 201
    neg_logs = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    neg_audit = next(entry for entry in neg_logs if entry.get("message") == "INVENTORY_NEGATIVE_ADJUSTMENT")
    assert neg_audit["actor_sub"] == OWNER_SUB
    assert neg_audit["unitCampaignId"] == UC_PK
    assert neg_audit["movementId"] == neg_adj["movement"]["movementId"]
    assert neg_audit["productId"] == BUTTER
    assert neg_audit["quantityDelta"] == -1

    # FUNC-6: live sellerName hydrated via batch_get_chunked (SCOUT_1) and profileId-index fallback (SCOUT_2).
    status, inv = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}")
    assert status == 200
    member_names = {m["profileId"]: m["sellerName"] for m in inv["members"]}
    assert member_names[SCOUT_1] == "Renamed Avery"
    assert member_names[SCOUT_2] == "Renamed Blake"
    assert inv["custodyBalances"][0]["sellerName"] == "Renamed Avery"
    assert inventory_fulfillment_ops._single_order_seller_names(UC_PK, "") == ({}, {})

    status, orders_page = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders")
    assert status == 200
    assert orders_page["orders"][0]["sellerName"] == "Renamed Avery"

    # PERF-1: bounded ledger prefix queries and orders GSI ProjectionExpression="lineItems".
    with (
        patch.object(
            rest_inventory.ledger, "query_ledger_prefix", wraps=rest_inventory.ledger.query_ledger_prefix
        ) as mock_prefix,
        patch.object(rest_inventory, "query_all_items", wraps=rest_inventory.query_all_items) as mock_query_all,
    ):
        status, _ = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}")
    assert status == 200
    assert [call.args[1] for call in mock_prefix.call_args_list] == ["BAL#", "CUSTODY#", "ALLOC#", "WE_OWE#"]
    order_query_call = next(
        call
        for call in mock_query_all.call_args_list
        if call.args[1].get("IndexName") == "unitCampaignId-orderSortKey-index"
    )
    assert order_query_call.args[1].get("ProjectionExpression") == "lineItems"

    # PRIN-1: body keys cannot overwrite path orderId / fulfillmentId in idempotency fingerprints.
    _seed_order(ORDER_2, seller_name="Stale Order 2")
    status, f1 = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={
            "orderId": ORDER_1,
            "lineItemId": "line-1",
            "source": "EXTERNAL_COUNCIL",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
            "idempotencyKey": "prin1-fulfill",
        },
    )
    assert status == 200
    assert f1["order"]["sellerName"] == "Renamed Avery"
    status, mismatch_o2 = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O2}/fulfill",
        body={
            "orderId": ORDER_1,
            "lineItemId": "line-1",
            "source": "EXTERNAL_COUNCIL",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
            "idempotencyKey": "prin1-fulfill",
        },
    )
    assert status == 400
    assert "Idempotency key reused" in mismatch_o2["error"]["message"]

    status, f2 = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O2}/fulfill",
        body={
            "lineItemId": "line-1",
            "source": "EXTERNAL_COUNCIL",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
            "idempotencyKey": "prin1-o2",
        },
    )
    assert status == 200
    fid1 = f1["fulfillment"]["fulfillmentId"]
    fid2 = f2["fulfillment"]["fulfillmentId"]
    capsys.readouterr()
    status, r1 = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fid1}/reverse",
        body={"fulfillmentId": fid1, "expectedFulfillmentVersion": 1, "reason": "Undo", "idempotencyKey": "prin1-rev"},
    )
    assert status == 200
    assert r1["order"]["sellerName"] == "Renamed Avery"
    rev_logs = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    rev_audit = next(entry for entry in rev_logs if entry.get("message") == "ORDER_FULFILLMENT_REVERSED")
    assert rev_audit["actor_sub"] == OWNER_SUB
    assert rev_audit["orderId"] == ORDER_1
    assert rev_audit["fulfillmentId"] == fid1
    assert rev_audit["reversalId"] == r1["reversal"]["fulfillmentId"]
    assert rev_audit["movementId"] == r1["reversal"]["movementId"]

    status, mismatch_rev = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O2}/fulfillments/{fid2}/reverse",
        body={"fulfillmentId": fid1, "expectedFulfillmentVersion": 1, "reason": "Undo", "idempotencyKey": "prin1-rev"},
    )
    assert status == 400
    assert "Idempotency key reused" in mismatch_rev["error"]["message"]

    # Order cursor rejects control chars too.
    bad_ctrl_token = _encode_token(
        {"unitCampaignId": UC_PK, "orderSortKey": "s\x01", "campaignId": CAMP_1, "orderId": ORDER_1}
    )
    status, _ = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders",
        query={"nextToken": bad_ctrl_token},
    )
    assert status == 400


def test_phase4_polish_security_versions_perf_and_line_condition(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import patch

    import botocore.client

    _seed_base(is_active=True)
    profiles = _table("kernelworx-profiles-v2-ue1-dev")
    profiles.put_item(
        Item={"ownerAccountId": f"ACCOUNT#{OWNER_SUB}", "profileId": SCOUT_1, "sellerName": "Scout One Live"}
    )
    profiles.put_item(
        Item={"ownerAccountId": "ACCOUNT#other-owner", "profileId": SCOUT_2, "sellerName": "Scout Two Live"}
    )
    _units().update_item(
        Key={"pk": UC_PK, "sk": f"MEMBER#{SCOUT_1}"},
        UpdateExpression="SET profileOwnerAccountId = :owner",
        ExpressionAttributeValues={":owner": f"ACCOUNT#{OWNER_SUB}"},
    )
    _units().update_item(
        Key={"pk": UC_PK, "sk": f"MEMBER#{SCOUT_2}"},
        UpdateExpression="SET profileOwnerAccountId = :owner",
        ExpressionAttributeValues={":owner": "ACCOUNT#other-owner"},
    )

    # SEC-1: missing UC and unauthorized existing UC share the unified 404 message.
    st_missing, body_missing = _call("GET", "/api/v1/inventory/unit-campaigns/UC%23nope")
    st_unauth, body_unauth = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}", sub=OTHER_SUB)
    assert st_missing == 404 and st_unauth == 404
    assert body_missing["message"] == body_unauth["message"] == "Unit Campaign not found"

    # PERF-1: empty list_unit_orders short-circuits before member or profile reads.
    with (
        patch.object(inventory_fulfillment_ops, "_load_uc_members") as mock_members,
        patch.object(inventory_fulfillment_ops.unit_auth, "hydrate_live_seller_names") as mock_hydrate,
    ):
        empty_st, empty_body = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders")
    assert empty_st == 200
    assert empty_body == {"orders": [], "nextToken": None}
    mock_members.assert_not_called()
    mock_hydrate.assert_not_called()

    # PERF-1: non-empty list_unit_orders hydrates ONLY profileIds on that page.
    _seed_order(ORDER_1, profile_id=SCOUT_1)
    with patch.object(
        inventory_fulfillment_ops.unit_auth,
        "hydrate_live_seller_names",
        wraps=inventory_fulfillment_ops.unit_auth.hydrate_live_seller_names,
    ) as mock_hydrate_page:
        page_st, page_body = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders")
    assert page_st == 200
    assert page_body["orders"][0]["sellerName"] == "Scout One Live"
    assert mock_hydrate_page.call_args.kwargs["profile_ids"] == [SCOUT_1]

    # SEC-5: bad productId rejected on receipt and custody return.
    for path in (
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
    ):
        st_bad, _ = _call(
            "POST",
            path,
            body={"profileId": SCOUT_1, "productId": "PROD#a#b", "quantity": 1, "expectedVersion": 0},
        )
        assert st_bad == 400

    # Seed balance and test PERF-2 single idempotency GetItem per commit_uow call.
    idem_gets: list[dict[str, Any]] = []
    orig_api_call = botocore.client.BaseClient._make_api_call

    def _recording_api_call(self: Any, op_name: str, params: Any) -> Any:
        raw_pk = params.get("Key", {}).get("pk") if isinstance(params, dict) else None
        if (
            op_name == "GetItem"
            and params.get("TableName") == "kernelworx-unit-campaign-ledger-ue1-dev"
            and isinstance(raw_pk, dict)
            and str(raw_pk.get("S", "")).startswith("IDEM#")
        ):
            idem_gets.append(params)
        return orig_api_call(self, op_name, params)

    monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", _recording_api_call)
    st_r, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/receipts",
        body={"productId": BUTTER, "quantity": 5, "expectedVersion": 0, "idempotencyKey": "perf2-rcpt"},
    )
    assert st_r == 201
    assert len(idem_gets) == 1
    monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", orig_api_call)

    # FUNC-3: missing custody row with explicit non-zero version raises VERSION_MISMATCH; 0/None raises INSUFFICIENT.
    st_miss_ver, body_miss_ver = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": 1,
            "expectedBalanceVersion": 1,
            "expectedCustodyVersion": 2,
        },
    )
    assert st_miss_ver == 409
    assert body_miss_ver["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    st_miss_zero, body_miss_zero = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": 1,
            "expectedBalanceVersion": 1,
            "expectedCustodyVersion": 0,
        },
    )
    assert st_miss_zero == 409
    assert body_miss_zero["error"]["details"]["subcode"] == "INSUFFICIENT_CUSTODY_STOCK"

    st_fulfill_bad_source, body_fulfill_bad_source = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={
            "lineItemId": "line-1",
            "source": "SCOUT_CUSTODY",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
            "expectedCustodyVersion": 3,
        },
    )
    assert st_fulfill_bad_source == 400
    assert body_fulfill_bad_source["errorCode"] == ErrorCode.INVALID_INPUT

    # CUSTODY_MISMATCH passes through untouched.
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"CUSTODY#{SCOUT_1}#{CARAMEL}",
            "profileId": SCOUT_2,
            "productId": CARAMEL,
            "withScoutQty": 2,
            "version": 1,
        }
    )
    with pytest.raises(AppError) as mismatch_exc:
        inventory_fulfillment_ops._load_and_verify_custody_for_debit(
            UC_PK, SCOUT_1, CARAMEL, 1, explicit_custody_version=1
        )
    assert mismatch_exc.value.details == {"subcode": "CUSTODY_MISMATCH"}

    # Issue custody (qty=2, version=1) and verify version check runs before qty check on return & fulfill.
    st_i, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={"profileId": SCOUT_1, "productId": BUTTER, "quantity": 2, "expectedBalanceVersion": 1},
    )
    assert st_i == 201
    st_ret_stale_bal, body_ret_stale_bal = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": 99,
            "expectedBalanceVersion": 0,
            "expectedCustodyVersion": 1,
        },
    )
    assert st_ret_stale_bal == 409
    assert body_ret_stale_bal["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    st_ret_stale_custody, body_ret_stale_custody = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={
            "profileId": SCOUT_1,
            "productId": BUTTER,
            "quantity": 99,
            "expectedBalanceVersion": 2,
            "expectedCustodyVersion": 9,
        },
    )
    assert st_ret_stale_custody == 409
    assert body_ret_stale_custody["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    st_ful_stale_custody, body_ful_stale_custody = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={
            "lineItemId": "line-1",
            "source": "COUNCIL_DIRECT",
            "quantity": 5,
            "expectedFulfillmentVersion": 99,
        },
    )
    assert st_ful_stale_custody == 409
    assert body_ful_stale_custody["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    # PRIN-1: return_custody allows omitting expectedCustodyVersion and replays cleanly.
    ret_omit = {
        "profileId": SCOUT_1,
        "productId": BUTTER,
        "quantity": 1,
        "expectedBalanceVersion": 2,
        "idempotencyKey": "ret-omit-ver",
    }
    st_ret_ok, ret_ok = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return", body=ret_omit)
    assert st_ret_ok == 201
    assert ret_ok["custody"]["withScoutQty"] == 1
    st_ret_rep, ret_rep = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return", body=ret_omit)
    assert st_ret_rep == 201
    assert ret_rep == ret_ok

    # SEC-4: losing concurrent idempotent replay emits neither INVENTORY_NEGATIVE_ADJUSTMENT nor ORDER_FULFILLMENT_REVERSED.
    capsys.readouterr()
    with patch.object(
        rest_inventory.ledger,
        "commit_uow",
        return_value={"balance": {}, "movement": {"movementId": "winner-mov-id"}},
    ):
        st_loss_adj, _ = _call(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/adjustments",
            body={
                "productId": BUTTER,
                "quantityDelta": -1,
                "reason": "Damaged",
                "expectedVersion": 3,
                "idempotencyKey": "adj-race",
            },
        )
    assert st_loss_adj == 201
    assert "INVENTORY_NEGATIVE_ADJUSTMENT" not in capsys.readouterr().out

    # ARCH-2: concurrent lineItems edit rejects fulfill_unit_order and reverse_unit_order_fulfillment.
    orig_commit = inventory_fulfillment_ops.TransactUnitOfWork.commit

    def _edit_lines_then_commit(self: Any, **kwargs: Any) -> Any:
        _orders().update_item(
            Key={"campaignId": CAMP_1, "orderId": ORDER_1},
            UpdateExpression="SET lineItems = :lines",
            ExpressionAttributeValues={
                ":lines": [
                    {
                        "lineItemId": "line-1",
                        "productId": BUTTER,
                        "productName": "Butter",
                        "quantity": 12,
                        "fulfilledQuantity": 0,
                    }
                ]
            },
        )
        return orig_commit(self, **kwargs)

    with patch.object(inventory_fulfillment_ops.TransactUnitOfWork, "commit", _edit_lines_then_commit):
        st_race_f, body_race_f = _call(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
            body={"lineItemId": "line-1", "source": "EXTERNAL_COUNCIL", "quantity": 1, "expectedFulfillmentVersion": 0},
        )
    assert st_race_f == 409
    assert body_race_f["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    # Fulfill cleanly, then test losing concurrent reversal log suppression and ARCH-2 on reverse.
    st_f_ok, f_ok = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={"lineItemId": "line-1", "source": "EXTERNAL_COUNCIL", "quantity": 1, "expectedFulfillmentVersion": 0},
    )
    assert st_f_ok == 200
    fid = f_ok["fulfillment"]["fulfillmentId"]

    capsys.readouterr()
    with patch.object(
        inventory_fulfillment_ops.ledger,
        "commit_uow",
        return_value={"order": {}, "reversal": {"movementId": "winner-rev-mov"}},
    ):
        st_loss_rev, _ = _call(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fid}/reverse",
            body={"expectedFulfillmentVersion": 1, "reason": "Race undo", "idempotencyKey": "rev-race"},
        )
    assert st_loss_rev == 200
    assert "ORDER_FULFILLMENT_REVERSED" not in capsys.readouterr().out

    def _edit_lines_on_rev(self: Any, **kwargs: Any) -> Any:
        _orders().update_item(
            Key={"campaignId": CAMP_1, "orderId": ORDER_1},
            UpdateExpression="SET lineItems = :lines",
            ExpressionAttributeValues={
                ":lines": [
                    {
                        "lineItemId": "line-1",
                        "productId": BUTTER,
                        "productName": "Butter",
                        "quantity": 15,
                        "fulfilledQuantity": 1,
                    }
                ]
            },
        )
        return orig_commit(self, **kwargs)

    with patch.object(inventory_fulfillment_ops.TransactUnitOfWork, "commit", _edit_lines_on_rev):
        st_race_r, body_race_r = _call(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfillments/{fid}/reverse",
            body={"expectedFulfillmentVersion": 1, "reason": "Concurrent line edit"},
        )
    assert st_race_r == 409
    assert body_race_r["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    # load_redacted_unit_order: found, NOT_FOUND -> None, non-NOT_FOUND re-raises.
    loaded = inventory_fulfillment_ops.load_redacted_unit_order(UC_PK, ORDER_1)
    assert loaded is not None and loaded["orderId"] == ORDER_1
    assert loaded["sellerName"] == "Scout One Live"
    assert inventory_fulfillment_ops.load_redacted_unit_order(UC_PK, "ORDER#missing") is None
    with (
        patch.object(
            inventory_fulfillment_ops,
            "_load_unit_order",
            side_effect=AppError(ErrorCode.RESOURCE_BUSY, "busy"),
        ),
        pytest.raises(AppError) as busy_exc,
    ):
        inventory_fulfillment_ops.load_redacted_unit_order(UC_PK, ORDER_1)
    assert busy_exc.value.error_code == ErrorCode.RESOURCE_BUSY


def _seed_custody_row(profile_id: str, product_id: str, qty: int, version: int = 1) -> None:
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"CUSTODY#{profile_id}#{product_id}",
            "profileId": profile_id,
            "campaignId": CAMP_1,
            "productId": product_id,
            "withScoutQty": qty,
            "version": version,
        }
    )


def _seed_bal_row(product_id: str, qty: int, version: int = 1, council_qty: int = 0) -> None:
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"BAL#{product_id}",
            "productId": product_id,
            "kernelPhysicalQty": qty,
            "soldInPossessionQty": 0,
            "councilOnOrderQty": council_qty,
            "version": version,
        }
    )


def _seed_alloc_row(product_id: str, event_id: str, qty: int, status: str = "OPEN", version: int = 1) -> None:
    _ledger().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"ALLOC#{product_id}#{event_id}",
            "productId": product_id,
            "status": status,
            "remainingQty": qty,
            "version": version,
        }
    )


def _seed_mov_row(
    movement_id: str,
    occurred_at: str,
    *,
    movement_type: str = "RECEIPT",
    product_id: str = BUTTER,
    quantity_delta: int = 1,
    profile_id: str | None = None,
) -> None:
    item: dict[str, Any] = {
        "pk": UC_PK,
        "sk": f"MOV#{occurred_at}#{movement_id}",
        "movementId": movement_id,
        "unitCampaignId": UC_PK,
        "movementType": movement_type,
        "productId": product_id,
        "quantityDelta": quantity_delta,
        "occurredAt": occurred_at,
        "actorAccountId": f"ACCOUNT#{OWNER_SUB}",
        "actorLabel": "admin@example.com",
        "reason": "",
    }
    if profile_id is not None:
        item["scoutProfileId"] = profile_id
    _ledger().put_item(Item=item)


def test_inventory_timezone_and_council_labels() -> None:
    _seed_base()
    _units().update_item(
        Key={"pk": UNIT_PK, "sk": "METADATA"},
        UpdateExpression="SET #tz = :tz",
        ExpressionAttributeNames={"#tz": "timezone"},
        ExpressionAttributeValues={":tz": "America/New_York"},
    )
    status, data = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}")
    assert status == 200
    assert data["unit"]["timezone"] == "America/New_York"


def test_issue_custody_unassigned_kernel_guard_and_alloc_conditions() -> None:
    from unittest.mock import patch

    _seed_base()
    _seed_bal_row(BUTTER, 10, version=1)
    _seed_alloc_row(BUTTER, "EVENT#e1", 8)
    _seed_alloc_row(BUTTER, "EVENT#released", 99, status="RELEASED")

    st_short, short = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
        body={"profileId": SCOUT_1, "productId": BUTTER, "quantity": 3, "expectedBalanceVersion": 1},
    )
    assert st_short == 409
    assert short["error"]["details"]["subcode"] == "INSUFFICIENT_UNASSIGNED_STOCK"

    with patch.object(
        rest_inventory.ledger,
        "append_open_alloc_condition_checks",
        wraps=rest_inventory.ledger.append_open_alloc_condition_checks,
    ) as mock_alloc_checks:
        st_ok, ok = _call(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/issue",
            body={"profileId": SCOUT_1, "productId": BUTTER, "quantity": 2, "expectedBalanceVersion": 1},
        )
    assert st_ok == 201
    assert ok["balance"]["kernelPhysicalQty"] == 8
    mock_alloc_checks.assert_called_once()
    assert len(mock_alloc_checks.call_args.args[2]) == 1


def test_fulfill_kernel_stock_unassigned_guard() -> None:
    from unittest.mock import patch

    _seed_base()
    _seed_order(ORDER_1)
    _seed_bal_row(BUTTER, 10, version=1)
    _seed_alloc_row(BUTTER, "EVENT#e1", 8)

    st_short, short = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
        body={"lineItemId": "line-1", "source": "KERNEL_STOCK", "quantity": 3, "expectedFulfillmentVersion": 0},
    )
    assert st_short == 409
    assert short["error"]["details"]["subcode"] == "INSUFFICIENT_UNASSIGNED_STOCK"

    with patch.object(
        inventory_fulfillment_ops.ledger,
        "append_open_alloc_condition_checks",
        wraps=inventory_fulfillment_ops.ledger.append_open_alloc_condition_checks,
    ) as mock_checks:
        st_ok, ok = _call(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/{ENC_O1}/fulfill",
            body={"lineItemId": "line-1", "source": "KERNEL_STOCK", "quantity": 2, "expectedFulfillmentVersion": 0},
        )
    assert st_ok == 200
    assert mock_checks.call_count == 1
    bal = _ledger().get_item(Key={"pk": UC_PK, "sk": f"BAL#{BUTTER}"})["Item"]
    assert bal["kernelPhysicalQty"] == 8


def test_custody_return_batch_atomicity_validation_and_replay() -> None:
    _seed_base()
    _seed_bal_row(BUTTER, 5, version=2)
    _seed_bal_row(CARAMEL, 4, version=3)
    _seed_custody_row(SCOUT_1, BUTTER, 5, version=1)
    _seed_custody_row(SCOUT_1, CARAMEL, 4, version=1)

    batch_body = {
        "profileId": SCOUT_1,
        "items": [
            {"productId": BUTTER, "quantity": 2, "expectedBalanceVersion": 2, "expectedCustodyVersion": 1},
            {"productId": CARAMEL, "quantity": 1, "expectedBalanceVersion": 3},
        ],
        "reason": "Batch return",
        "idempotencyKey": "batch-ret-1",
    }
    st, res = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return", body=batch_body)
    assert st == 201
    assert set(res) == {"balances", "custodies", "movements"}
    assert len(res["balances"]) == 2 and len(res["custodies"]) == 2 and len(res["movements"]) == 2
    assert res["balances"][0]["kernelPhysicalQty"] == 7
    assert res["custodies"][0]["withScoutQty"] == 3
    assert res["custodies"][1]["withScoutQty"] == 3

    st_rep, rep = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return", body=batch_body)
    assert st_rep == 201 and rep == res
    bal_butter = _ledger().get_item(Key={"pk": UC_PK, "sk": f"BAL#{BUTTER}"})["Item"]
    assert bal_butter["kernelPhysicalQty"] == 7

    # One UOW transaction with 3 writes per item -> verify 2 balances, 2 custodies, 2 new movements persisted.
    c_bal = _ledger().get_item(Key={"pk": UC_PK, "sk": f"BAL#{CARAMEL}"})["Item"]
    assert c_bal["kernelPhysicalQty"] == 5

    # Invalid batches -> 400 INVALID_INPUT.
    invalid_bodies = [
        {"profileId": SCOUT_1, "items": []},
        {"profileId": SCOUT_1, "items": [{"productId": BUTTER, "quantity": 1}] * 30},
        {"profileId": SCOUT_1, "items": "not-a-list"},
        {"profileId": SCOUT_1, "items": [{"productId": BUTTER, "quantity": 1}, "bad-entry"]},
        {
            "profileId": SCOUT_1,
            "items": [{"productId": BUTTER, "quantity": 1}, {"productId": BUTTER, "quantity": 1}],
        },
        {"profileId": SCOUT_1, "items": [{"productId": BUTTER, "quantity": 0}]},
        {"profileId": SCOUT_1, "items": [{"productId": BUTTER, "quantity": -1}]},
        {"profileId": SCOUT_1, "items": [{"productId": BUTTER, "quantity": True}]},
        {"profileId": SCOUT_1, "items": [{"productId": BUTTER, "quantity": 1, "expectedBalanceVersion": -1}]},
        {"profileId": SCOUT_1, "items": [{"productId": BUTTER, "quantity": 1, "expectedCustodyVersion": -1}]},
    ]
    for bad in invalid_bodies:
        st_bad, body_bad = _call("POST", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return", body=bad)
        assert st_bad == 400 and body_bad["errorCode"] == ErrorCode.INVALID_INPUT, bad

    # Non-member batch -> 404.
    st_nm, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={"profileId": "PROFILE#nobody", "items": [{"productId": BUTTER, "quantity": 1}]},
    )
    assert st_nm == 404

    # Second item version mismatch aborts the whole batch with zero partial writes.
    _seed_custody_row(SCOUT_2, BUTTER, 4, version=1)
    _seed_custody_row(SCOUT_2, CARAMEL, 4, version=1)
    st_atom, atom = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={
            "profileId": SCOUT_2,
            "items": [
                {"productId": BUTTER, "quantity": 2, "expectedBalanceVersion": 5, "expectedCustodyVersion": 1},
                {"productId": CARAMEL, "quantity": 1, "expectedBalanceVersion": 4, "expectedCustodyVersion": 99},
            ],
        },
    )
    assert st_atom == 409
    assert atom["error"]["details"]["subcode"] == "VERSION_MISMATCH"
    assert _ledger().get_item(Key={"pk": UC_PK, "sk": f"CUSTODY#{SCOUT_2}#{BUTTER}"})["Item"]["withScoutQty"] == 4
    assert _ledger().get_item(Key={"pk": UC_PK, "sk": f"BAL#{BUTTER}"})["Item"]["kernelPhysicalQty"] == 7

    # Batch Put branch for BAL# when balance row absent and expectedBalanceVersion omitted (defaults to 0).
    _seed_custody_row(SCOUT_2, "PRODUCT#brand-new", 3, version=1)
    st_put, put_res = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/custody/return",
        body={"profileId": SCOUT_2, "items": [{"productId": "PRODUCT#brand-new", "quantity": 3}]},
    )
    assert st_put == 201
    assert put_res["balances"][0]["kernelPhysicalQty"] == 3


def test_movements_filters_time_windows_and_lossless_pagination() -> None:
    _seed_base()
    # 12 movements across 12 hours; ADJUSTMENT on CARAMEL at odd hours 1,3,5,7,9,11; RECEIPT on BUTTER at even hours.
    for hour in range(12):
        ts = f"2026-10-01T{hour:02d}:00:00.000000Z"
        if hour % 2 == 0:
            _seed_mov_row(f"m{hour}", ts, movement_type="RECEIPT", product_id=BUTTER, quantity_delta=hour + 1)
        else:
            _seed_mov_row(
                f"m{hour}",
                ts,
                movement_type="ADJUSTMENT",
                product_id=CARAMEL,
                quantity_delta=hour + 1,
                profile_id=SCOUT_1 if hour < 6 else None,
            )
    _seed_mov_row(
        "council-direct",
        "2026-10-01T12:00:00.000000Z",
        movement_type="ORDER_FULFILLMENT_COUNCIL_DIRECT",
        quantity_delta=0,
    )

    # Blank filter params ignored.
    st_blank, blank_data = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"productId": "  ", "movementType": "", "profileId": " ", "startAt": "  ", "endAt": "", "limit": "100"},
    )
    assert st_blank == 200 and len(blank_data["movements"]) == 13

    # Product and type filters + lossless pagination stopping mid-DynamoDB-page.
    page1_st, page1 = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"movementType": "ADJUSTMENT", "limit": "2"},
    )
    assert page1_st == 200 and len(page1["movements"]) == 2
    assert all(m["movementType"] == "ADJUSTMENT" for m in page1["movements"])
    decoded_last_sk = json.loads(base64.urlsafe_b64decode(page1["nextToken"].encode("ascii")).decode("utf-8"))["sk"]
    assert decoded_last_sk.endswith(page1["movements"][-1]["movementId"])

    seen = list(page1["movements"])
    token = page1["nextToken"]
    for _ in range(10):
        st_next, next_page = _call(
            "GET",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
            query={"movementType": "ADJUSTMENT", "limit": "2", "nextToken": token},
        )
        assert st_next == 200
        seen.extend(next_page["movements"])
        token = next_page["nextToken"]
        if not token:
            break
    assert token is None
    assert len(seen) == 6
    assert len({m["movementId"] for m in seen}) == 6

    # productId + profileId filters.
    st_p, prof_data = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"profileId": SCOUT_1.replace("PROFILE#", ""), "limit": "50"},
    )
    assert st_p == 200 and len(prof_data["movements"]) == 3
    assert all(m.get("profileId") == SCOUT_1 for m in prof_data["movements"])
    st_prod, prod_data = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"productId": CARAMEL, "movementType": "RECEIPT"},
    )
    assert st_prod == 200 and prod_data["movements"] == []
    st_zero, zero_data = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"movementType": "ORDER_FULFILLMENT_COUNCIL_DIRECT"},
    )
    assert st_zero == 200 and zero_data["movements"][0]["quantityDelta"] == 0

    # Time range filters: startAt only, endAt only, both, offset tz, naive ISO.
    st_s, only_start = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"startAt": "2026-10-01T10:00:00Z", "limit": "100"},
    )
    assert st_s == 200 and len(only_start["movements"]) == 3
    st_e, only_end = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"endAt": "2026-10-01T01:00:00Z", "limit": "100"},
    )
    assert st_e == 200 and {m["movementId"] for m in only_end["movements"]} == {"m1", "m0"}
    st_b, both = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"startAt": "2026-10-01T02:00:00Z", "endAt": "2026-10-01T04:00:00Z", "limit": "100"},
    )
    assert st_b == 200 and {m["movementId"] for m in both["movements"]} == {"m4", "m3", "m2"}
    st_off, offset_data = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"startAt": "2026-10-01T06:00:00+04:00", "endAt": "2026-10-01T03:00:00", "limit": "100"},
    )
    assert st_off == 200 and {m["movementId"] for m in offset_data["movements"]} == {"m2", "m3"}

    # 366-day exact span accepted, >366 rejected, endAt < startAt rejected, invalid ISO rejected.
    st_366, _ = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements",
        query={"startAt": "2025-10-01T00:00:00Z", "endAt": "2026-10-02T00:00:00Z"},
    )
    assert st_366 == 200
    for bad_q in (
        {"startAt": "not-a-date"},
        {"endAt": "2026-13-40T99:00:00Z"},
        {"startAt": "2026-10-02T00:00:00Z", "endAt": "2026-10-01T00:00:00Z"},
        {"startAt": "2025-01-01T00:00:00Z", "endAt": "2026-01-03T00:00:00Z"},
        {"productId": "PROD#a#b"},
        {"movementType": "BOGUS_TYPE"},
        {"profileId": "PROFILE#a#b"},
    ):
        st_bad, _ = _call("GET", f"/api/v1/inventory/unit-campaigns/{ENC_UC}/movements", query=bad_q)
        assert st_bad == 400, bad_q


def test_unit_orders_campaign_filter_pagination_and_bare_order_urls() -> None:
    _seed_base()
    camp_3 = "CAMPAIGN#camp-3"
    for idx, cid in enumerate((CAMP_1, camp_3, CAMP_1, camp_3, CAMP_1, camp_3)):
        oid = f"ORDER#{cid.split('#')[1]}#order-{idx}"
        _seed_order(oid, campaign_id=cid, sort_ts=f"2026-10-0{idx + 1}T00:00:00.000000Z")

    # Bare campaignId normalized, limit 2 -> exact cursor on last returned matching order mid-GSI-page.
    st1, p1 = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders",
        query={"campaignId": "camp-3", "limit": "2"},
    )
    assert st1 == 200 and len(p1["orders"]) == 2
    assert all(o["campaignId"] == camp_3 for o in p1["orders"])
    decoded = json.loads(base64.urlsafe_b64decode(p1["nextToken"].encode("ascii")).decode("utf-8"))
    assert decoded["orderId"] == p1["orders"][-1]["orderId"]

    st2, p2 = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders",
        query={"campaignId": camp_3, "limit": "2", "nextToken": p1["nextToken"]},
    )
    assert st2 == 200 and len(p2["orders"]) == 1
    assert p2["nextToken"] is None
    all_camp3 = [o["orderId"] for o in [*p1["orders"], *p2["orders"]]]
    assert len(set(all_camp3)) == 3

    # Blank campaignId ignored.
    st_blank, blank_orders = _call(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders",
        query={"campaignId": "   "},
    )
    assert st_blank == 200 and len(blank_orders["orders"]) == 6

    for bad_cid in ("CAMPAIGN#", "CAMPAIGN#a#b"):
        st_bad, _ = _call(
            "GET",
            f"/api/v1/inventory/unit-campaigns/{ENC_UC}/unit-orders",
            query={"campaignId": bad_cid},
        )
        assert st_bad == 400, bad_cid

    # Bare order suffix URL (clean url_id) resolves to order; legacy 2-part id suffix also works.
    suffix_order = _orders().scan()["Items"][0]
    bare_suffix = str(suffix_order["orderId"]).rpartition("#")[2]
    uc_bare = UC_PK.split("#", 1)[1]
    st_suf, suf_res = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{uc_bare}/orders/{bare_suffix}/fulfill",
        body={"lineItemId": "line-1", "source": "COUNCIL_DIRECT", "quantity": 1, "expectedFulfillmentVersion": 0},
    )
    assert st_suf == 200
    assert suf_res["order"]["orderId"] == suffix_order["orderId"]

    _seed_order("ORDER#legacy-only")
    st_leg, _ = _call(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{ENC_UC}/orders/legacy-only/fulfill",
        body={"lineItemId": "line-1", "source": "COUNCIL_DIRECT", "quantity": 1, "expectedFulfillmentVersion": 0},
    )
    assert st_leg == 200

    # Suffix lookup negative branches.
    for args in (("no-such-suffix", UC_PK), ("bad#suffix", UC_PK), ("no-such-suffix", None)):
        with pytest.raises(AppError) as exc_info:
            inventory_fulfillment_ops._query_order_key(*args)
        assert exc_info.value.error_code == ErrorCode.NOT_FOUND


def test_reversal_with_zero_expected_version_condition_branch() -> None:
    _seed_base()
    _seed_order(
        "ORDER#camp-1#zero-fv",
        fv=0,
        lines=[{"lineItemId": "l1", "productId": BUTTER, "quantity": 1, "fulfilledQuantity": 1}],
        fulfillments=[
            {
                "fulfillmentId": "f-zero",
                "recordType": "FULFILLMENT",
                "lineItemId": "l1",
                "productId": BUTTER,
                "quantity": 1,
                "source": "COUNCIL_DIRECT",
                "movementId": "m-zero",
                "actorAccountId": f"ACCOUNT#{OWNER_SUB}",
                "actorLabel": "admin@example.com",
                "createdAt": "2026-10-01T00:00:00Z",
                "reason": "",
            }
        ],
    )
    st, res = _call(
        "POST",
        "/api/v1/inventory/unit-campaigns/UC%23uc-inv-1/orders/ORDER%23camp-1%23zero-fv/fulfillments/f-zero/reverse",
        body={"expectedFulfillmentVersion": 0, "reason": "Zero version reversal"},
    )
    assert st == 200 and res["order"]["fulfillmentVersion"] == 1


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        ({"given_name": " Alex ", "family_name": " Rivera ", "name": "Other Name", "email": "a@b.c"}, "Alex Rivera"),
        ({"given_name": "Alex", "email": "a@b.c"}, "Alex"),
        ({"family_name": "Rivera", "email": "a@b.c"}, "Rivera"),
        ({"given_name": " ", "family_name": None, "name": " Full Name ", "email": "a@b.c"}, "Full Name"),
        ({"name": "  ", "email": " email@example.com "}, "email@example.com"),
        ({"given_name": 123, "family_name": ["x"], "name": 456, "email": "   "}, "ACCOUNT#actor-acct"),
        ({}, "ACCOUNT#actor-acct"),
    ],
)
def test_inventory_actor_label_prefers_cognito_name_claims(claims: dict[str, Any], expected: str) -> None:
    from types import SimpleNamespace

    req = SimpleNamespace(claims=claims, caller_account_id="ACCOUNT#actor-acct")
    assert inventory_fulfillment_ops._actor_label(req) == expected  # type: ignore[arg-type]
