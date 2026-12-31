# cspell:ignore RESCHEDULABLE badp badptr dnon drep effx egap inact inuse linv movs nobal noncash noslot
# cspell:ignore nouid oldpay pids ucid wbvm wcanc wmax wmiss
from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import boto3
import pytest

from src.domain import inventory as inv_d
from src.domain import show_and_sell as ss
from src.handlers import show_sell_common as common
from src.handlers import show_sell_events_ops as events_ops
from src.handlers import show_sell_signups_ops as signups_ops
from src.storage.uow import TransactUnitOfWork
from src.utils.errors import AppError, ErrorCode
from src.utils.http_router import HttpRequest, HttpResponse
from tests.unit.table_schemas import TABLE_NAMES

ADMIN_SUB = "w2-admin-1"
OTHER_ADMIN_SUB = "w2-admin-2"
PARENT_A_SUB = "w2-parent-a"
PARENT_B_SUB = "w2-parent-b"
STRANGER_SUB = "w2-stranger"
READER_SUB = "w2-reader"
WRITER_SUB = "w2-writer"

UNIT_1 = "UNIT#w2-u1"
UNIT_2 = "UNIT#w2-u2"
UC_1 = "UC#w2-uc1"
UC_2 = "UC#w2-uc2"
CAT_1 = "CATALOG#w2-cat"
CARAMEL = "PRODUCT#caramel"
BUTTER = "PRODUCT#butter"
CHOC = "PRODUCT#choc"

A_PID = "PROFILE#a"
B_PID = "PROFILE#b"
C_PID = "PROFILE#c"
D_PID = "PROFILE#d"
A_CID = "CAMPAIGN#ca"
B_CID = "CAMPAIGN#cb"
C_CID = "CAMPAIGN#cc"
D_CID = "CAMPAIGN#cd"

TZ_DENVER = "America/Denver"


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(common, "now_utc", lambda: datetime(2026, 10, 10, 10, 0, tzinfo=UTC))


def _set_now(monkeypatch: pytest.MonkeyPatch, iso: str) -> None:
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(UTC)
    monkeypatch.setattr(common, "now_utc", lambda: dt)


def _tbl(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _units() -> Any:
    return _tbl(TABLE_NAMES["units"])


def _ledger() -> Any:
    return _tbl(TABLE_NAMES["unit_campaign_ledger"])


def _profiles() -> Any:
    return _tbl(TABLE_NAMES["profiles"])


def _campaigns() -> Any:
    return _tbl(TABLE_NAMES["campaigns"])


def _shares() -> Any:
    return _tbl(TABLE_NAMES["shares"])


def _catalogs() -> Any:
    return _tbl(TABLE_NAMES["catalogs"])


def _req(
    method: str,
    path: str = "/",
    *,
    sub: str | None = ADMIN_SUB,
    path_params: dict[str, str] | None = None,
    query_params: dict[str, str] | None = None,
    body: Any = None,
    email: str | None = None,
) -> HttpRequest:
    claims: dict[str, Any] = {"sub": sub or "anon", "token_use": "id", "mfa": False}
    if email is not None:
        claims["email"] = email
    clean_body = (
        json.loads(json.dumps(body, default=lambda o: int(o) if isinstance(o, Decimal) else str(o)))
        if body is not None
        else None
    )
    return HttpRequest(
        method=method,
        path=path,
        raw_path=path,
        path_params=path_params or {},
        query_params=query_params or {},
        headers={"content-type": "application/json"},
        body_raw="" if clean_body is None else json.dumps(clean_body),
        json_body=clean_body,
        claims=claims,
        caller_sub=sub,
        caller_account_id=f"ACCOUNT#{sub}" if sub is not None else None,
        is_admin=False,
        has_mfa=False,
        is_htmx=False,
        request_id="req-w2",
    )


def _ev_req(
    eid: str,
    body: Any = None,
    *,
    method: str = "POST",
    sub: str | None = ADMIN_SUB,
    extra: dict[str, str] | None = None,
    query: dict[str, str] | None = None,
) -> HttpRequest:
    pp = {"showAndSellId": eid}
    if extra:
        pp.update(extra)
    return _req(method, path_params=pp, body=body, sub=sub, query_params=query)


def _payload(resp: HttpResponse) -> dict[str, Any]:
    data = json.loads(resp.body)
    assert isinstance(data, dict)
    return data


def _expect_error(exc_info: pytest.ExceptionInfo[AppError], code: str, subcode: str | None = None) -> None:
    assert exc_info.value.error_code == code
    if subcode is not None:
        assert exc_info.value.details.get("subcode") == subcode


def _seed_stock(uc_pk: str, product_id: str, physical: int, *, sold: int = 0, version: int = 1) -> None:
    _ledger().put_item(
        Item={
            "pk": uc_pk,
            "sk": f"BAL#{product_id}",
            "productId": product_id,
            "kernelPhysicalQty": physical,
            "soldInPossessionQty": sold,
            "councilOnOrderQty": 0,
            "version": version,
        }
    )


def _seed_member(
    uc_pk: str, unit_pk: str, pid: str, cid: str, owner_sub: str, name: str | None, *, status: str = "ACTIVE"
) -> None:
    item: dict[str, Any] = {
        "pk": uc_pk,
        "sk": f"MEMBER#{pid}",
        "unitCampaignId": uc_pk,
        "unitId": unit_pk,
        "profileId": pid,
        "profileOwnerAccountId": f"ACCOUNT#{owner_sub}",
        "campaignId": cid,
        "status": status,
        "version": 1,
    }
    if name is not None:
        item["sellerName"] = name
    _units().put_item(Item=item)


def _seed_base(*, uc_active: bool = True, unit_tz: str | None = TZ_DENVER) -> None:
    meta1: dict[str, Any] = {
        "pk": UNIT_1,
        "sk": "METADATA",
        "unitId": UNIT_1,
        "displayName": "Pack 3149",
        "splitDefault": "EQUAL",
        "paymentMethods": [
            {
                "paymentMethodId": "pm-venmo",
                "displayName": "Venmo Pack",
                "normalizedName": "venmo pack",
                "isActive": True,
            },
        ],
    }
    if unit_tz is not None:
        meta1["timezone"] = unit_tz
    _units().put_item(Item=meta1)
    for unit_pk, sub in ((UNIT_1, ADMIN_SUB), (UNIT_2, OTHER_ADMIN_SUB)):
        _units().put_item(
            Item={
                "pk": unit_pk,
                "sk": f"GRANT#ACCOUNT#{sub}",
                "unitId": unit_pk,
                "accountId": f"ACCOUNT#{sub}",
                "role": "UNIT_ADMIN",
            }
        )
    _units().put_item(Item={"pk": UNIT_1, "sk": "METADATA2", "unitId": UNIT_1})
    _units().put_item(
        Item={
            "pk": UNIT_2,
            "sk": "METADATA",
            "unitId": UNIT_2,
            "displayName": "Troop 7150",
            "timezone": "America/New_York",
            "splitDefault": "EQUAL",
            "paymentMethods": [],
        }
    )
    _units().put_item(
        Item={
            "pk": UC_1,
            "sk": "METADATA",
            "unitCampaignId": UC_1,
            "unitId": UNIT_1,
            "catalogId": CAT_1,
            "isActive": uc_active,
            "version": 1,
        }
    )
    _units().put_item(
        Item={
            "pk": UC_2,
            "sk": "METADATA",
            "unitCampaignId": UC_2,
            "unitId": UNIT_2,
            "catalogId": CAT_1,
            "isActive": True,
            "version": 1,
        }
    )
    _catalogs().put_item(
        Item={
            "catalogId": CAT_1,
            "products": [
                {"productId": CARAMEL, "productName": "Caramel", "priceCents": 3000},
                {"productId": BUTTER, "productName": "Butter", "priceCents": 2000},
                {"productId": CHOC, "productName": "Chocolate", "priceCents": 2500},
            ],
        }
    )
    for pid, cid, sub, name in (
        (A_PID, A_CID, PARENT_A_SUB, "Avery"),
        (B_PID, B_CID, PARENT_B_SUB, "Blake"),
        (C_PID, C_CID, "w2-parent-c", "Charlie"),
    ):
        _profiles().put_item(Item={"ownerAccountId": f"ACCOUNT#{sub}", "profileId": pid, "sellerName": name})
        _campaigns().put_item(Item={"profileId": pid, "campaignId": cid, "catalogId": CAT_1, "campaignName": "Fall"})
        _seed_member(UC_1, UNIT_1, pid, cid, sub, name)
    _seed_member(UC_1, UNIT_1, D_PID, D_CID, "w2-parent-d", "Dee", status="INACTIVE")
    _profiles().put_item(Item={"ownerAccountId": "ACCOUNT#w2-parent-d", "profileId": D_PID, "sellerName": "Dee"})
    _campaigns().put_item(Item={"profileId": D_PID, "campaignId": D_CID, "catalogId": CAT_1, "campaignName": "Fall"})
    _shares().put_item(
        Item={
            "profileId": A_PID,
            "targetAccountId": f"ACCOUNT#{READER_SUB}",
            "ownerAccountId": f"ACCOUNT#{PARENT_A_SUB}",
            "permissions": ["READ"],
        }
    )
    _shares().put_item(
        Item={
            "profileId": A_PID,
            "targetAccountId": f"ACCOUNT#{WRITER_SUB}",
            "ownerAccountId": f"ACCOUNT#{PARENT_A_SUB}",
            "permissions": ["WRITE"],
        }
    )


def _create_event(
    *,
    uc_pk: str = UC_1,
    sub: str = ADMIN_SUB,
    start: str = "2026-10-10T15:00:00Z",
    end: str = "2026-10-10T18:00:00Z",
    slots: list[dict[str, Any]] | None = None,
    products: list[str] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"locationName": "Grocery Booth"}
    if not (extra and "eventDate" in extra):
        body["startAt"], body["endAt"] = start, end
    if slots is not None:
        body["slots"] = slots
    if products is not None:
        body["productIds"] = products
    if extra:
        body.update(extra)
    resp = events_ops.create_show_and_sell(_req("POST", path_params={"unitCampaignId": uc_pk}, body=body, sub=sub))
    assert resp.status_code == 201
    return _payload(resp)["event"]


def _ev_item(eid: str, uc_pk: str = UC_1) -> dict[str, Any]:
    item = _ledger().get_item(Key={"pk": uc_pk, "sk": eid})["Item"]
    return item


def _ledger_item(pk: str, sk: str) -> dict[str, Any] | None:
    item = _ledger().get_item(Key={"pk": pk, "sk": sk}).get("Item")
    return dict(item) if isinstance(item, dict) else None


def _slot_dict(sid: str, start: str, end: str, *, cap: int = 4, label: str | None = "Shift") -> dict[str, Any]:
    return {"slotId": sid, "label": label, "startAt": start, "endAt": end, "capacity": cap}


def _set_ev(eid: str, **fields: Any) -> None:
    item = dict(_ev_item(eid))
    item.update(fields)
    _ledger().put_item(Item=item)


def _add_slot_signup_direct(
    eid: str, slot_id: str, pid: str, slot_start: str, *, status: str = "ACTIVE", mins: int = 0, cid: str = A_CID
) -> dict[str, Any]:
    signup = {
        "pk": UC_1,
        "sk": f"SIGNUP#{eid}#{slot_id}#{pid}",
        "showAndSellId": eid,
        "slotId": slot_id,
        "scoutProfileId": pid,
        "campaignId": cid,
        "status": status,
        "actualMinutes": mins,
        "version": 1,
        "createdAt": "2026-10-01T00:00:00Z",
        "updatedAt": "2026-10-01T00:00:00Z",
    }
    _ledger().put_item(Item=signup)
    commit_sk = f"COMMIT#{slot_start}#{eid}#{slot_id}"
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{pid}",
            "sk": commit_sk,
            "scoutProfileId": pid,
            "unitId": UNIT_1,
            "unitCampaignId": UC_1,
            "showAndSellId": eid,
            "slotId": slot_id,
            "startAt": slot_start,
            "endAt": slot_start,
            "status": status,
            "updatedAt": "2026-10-01T00:00:00Z",
        }
    )
    return signup


def test_create_single_day_zero_slots_products_and_timezone_rules() -> None:
    _seed_base()
    ev = _create_event(
        extra={"eventDate": "2026-10-12", "startTime": "09:30", "endTime": "17:15", "unitTimezone": "America/Denver"},
    )
    assert ev["slots"] == [] and ev["productIds"] == [] and ev["weOweEnabled"] is False
    assert ev["startAt"] == "2026-10-12T15:30:00Z" and ev["endAt"] == "2026-10-12T23:15:00Z"
    assert ev["status"] == "SCHEDULED"

    # Omitted slots/productIds/weOweEnabled default cleanly without unitTimezone override.
    ev2 = _create_event(start="2026-11-02T16:00:00Z", end="2026-11-02T20:00:00Z")
    assert ev2["startAt"] == "2026-11-02T16:00:00Z"

    # Explicit None values for slots/productIds/weOweEnabled hit _or_default None branch.
    ev3 = _create_event(extra={"slots": None, "productIds": None, "weOweEnabled": None, "address": "1 Main St"})
    assert ev3["slots"] == [] and ev3["productIds"] == [] and ev3["address"] == "1 Main St"

    # Invalid unitTimezone never falls back to UTC.
    for bad_tz in ("", "Mars/Olympus", 123):
        with pytest.raises(AppError) as exc:
            _create_event(extra={"unitTimezone": bad_tz})
        _expect_error(exc, ErrorCode.INVALID_INPUT)

    # Nonexistent spring-forward local wall time rejected.
    with pytest.raises(AppError) as exc_dst:
        _create_event(extra={"eventDate": "2026-03-08", "startTime": "02:30", "endTime": "04:00"})
    _expect_error(exc_dst, ErrorCode.INVALID_INPUT)

    # Partial local times / bad HH:MM rejected.
    with pytest.raises(AppError) as exc_missing_t:
        _create_event(extra={"eventDate": "2026-10-12", "startTime": "09:00"})
    _expect_error(exc_missing_t, ErrorCode.INVALID_INPUT)
    with pytest.raises(AppError) as exc_bad_t:
        _create_event(extra={"eventDate": "2026-10-12", "startTime": "9am", "endTime": "10:00"})
    _expect_error(exc_bad_t, ErrorCode.INVALID_INPUT)
    with pytest.raises(AppError) as exc_bad_d:
        _create_event(extra={"eventDate": "2026-02-30", "startTime": "09:00", "endTime": "10:00"})
    _expect_error(exc_bad_d, ErrorCode.INVALID_INPUT)

    # Missing unit timezone and omitted unitTimezone rejects instead of UTC fallback.
    _seed_base(unit_tz=None)
    with pytest.raises(AppError) as exc_no_tz:
        _create_event(extra={"eventDate": "2026-10-12", "startTime": "09:00", "endTime": "10:00"})
    _expect_error(exc_no_tz, ErrorCode.INVALID_INPUT)

    # Inactive UC cannot create.
    _seed_base(uc_active=False)
    with pytest.raises(AppError) as exc_inact:
        _create_event()
    _expect_error(exc_inact, ErrorCode.CONFLICT, "UNIT_CAMPAIGN_INACTIVE")

    _seed_base()
    assert _create_event()["status"] == "SCHEDULED"

    # Create idempotency replay + key conflict.
    idem_body = {
        "locationName": "Idem Booth",
        "startAt": "2026-10-10T15:00:00Z",
        "endAt": "2026-10-10T18:00:00Z",
        "idempotencyKey": "create-idem-1",
    }
    r1 = events_ops.create_show_and_sell(_req("POST", path_params={"unitCampaignId": UC_1}, body=idem_body))
    r2 = events_ops.create_show_and_sell(_req("POST", path_params={"unitCampaignId": UC_1}, body=idem_body))
    assert r1.status_code == 201 and r2.status_code == 201
    assert _payload(r1)["event"]["showAndSellId"] == _payload(r2)["event"]["showAndSellId"]
    with pytest.raises(AppError) as exc_idem_c:
        events_ops.create_show_and_sell(
            _req("POST", path_params={"unitCampaignId": UC_1}, body={**idem_body, "locationName": "Other"})
        )
    _expect_error(exc_idem_c, ErrorCode.INVALID_INPUT, "IDEMPOTENCY_CONFLICT")


def test_get_detail_enrichment_and_sections_and_list() -> None:
    _seed_base()
    ev = _create_event(
        slots=[_slot_dict("SLOT#s1", "2026-10-10T15:00:00Z", "2026-10-10T17:00:00Z")],
        products=[CARAMEL],
        extra={"weOweEnabled": True, "roundingDraftByProfileId": {"x": "1"}},
    )
    eid = ev["showAndSellId"]
    _seed_stock(UC_1, CARAMEL, 10)
    _seed_stock(UC_1, BUTTER, 5, sold=2)
    _seed_stock(UC_1, CHOC, 8)

    # Direct PUT of allocations for this event (within remaining time window).
    r_alloc = signups_ops.set_event_allocations(
        _ev_req(eid, {"expectedVersion": 1, "allocations": [{"productId": CARAMEL, "remainingQty": 4}]}, method="PUT")
    )
    assert r_alloc.status_code == 200

    # Add an active sale with otherDetails & walk-up (no buyerName) + a VOIDED sale, plus an OPEN we-owe row.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{eid}#SALE#s-active",
            "saleId": "SALE#s-active",
            "showAndSellId": eid,
            "unitCampaignId": UC_1,
            "saleAt": "2026-10-10T16:00:00Z",
            "status": "ACTIVE",
            "totalCents": 6000,
            "paymentMethodSnapshot": {
                "methodCode": ss.BUILTIN_CASH_METHOD_CODE,
                "displayName": "Cash",
                "otherDetails": "Large bills",
            },
            "lineItems": [{"productId": CARAMEL, "immediateQty": 2, "weOweQty": 0, "lineItemId": "l1"}],
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{eid}#SALE#s-void",
            "saleId": "SALE#s-void",
            "showAndSellId": eid,
            "unitCampaignId": UC_1,
            "saleAt": "2026-10-10T16:05:00Z",
            "status": "VOIDED",
            "totalCents": 2000,
            "paymentMethodSnapshot": {"methodCode": "pm-venmo", "displayName": "Venmo Pack"},
            "lineItems": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 0}],
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": "WE_OWE#w1",
            "weOweId": "WE_OWE#w1",
            "saleId": "SALE#s-active",
            "lineItemId": "l1",
            "productId": CARAMEL,
            "showAndSellId": eid,
            "unitCampaignId": UC_1,
            "status": "OPEN",
            "remainingQty": 3,
            "reservedQty": 1,
            "unitPriceCentsSnapshot": 3000,
            "version": 1,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": "WE_OWE#w2",
            "weOweId": "WE_OWE#w2",
            "saleId": "SALE#s-active",
            "lineItemId": "l1",
            "productId": CARAMEL,
            "showAndSellId": eid,
            "unitCampaignId": UC_1,
            "status": "CLOSED",
            "remainingQty": 0,
            "reservedQty": 0,
            "unitPriceCentsSnapshot": 3000,
            "version": 1,
        }
    )
    # Historical alloc on non-catalog product to exercise _default_prod and non-catalog alloc branch.
    _seed_stock(UC_1, "PRODUCT#legacy", 10)
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"ALLOC#PRODUCT#legacy#{eid}",
            "productId": "PRODUCT#legacy",
            "showAndSellId": eid,
            "startAt": ev["startAt"],
            "endAt": ev["endAt"],
            "status": "OPEN",
            "allocatedQty": 2,
            "soldQty": 1,
            "releasedQty": 0,
            "remainingQty": 1,
            "version": 1,
        }
    )
    # Mis-pointed alloc row at matching batch key (showAndSellId mismatch) filtered out of allocations.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"ALLOC#{CHOC}#{eid}",
            "productId": CHOC,
            "showAndSellId": "EVENT#wrong",
            "startAt": ev["startAt"],
            "endAt": ev["endAt"],
            "status": "OPEN",
            "allocatedQty": 99,
            "soldQty": 0,
            "releasedQty": 0,
            "remainingQty": 99,
            "version": 1,
        }
    )
    # Member with no sellerName and no profile row (uses pid fallback in roster & hydrate query fallback).
    _seed_member(UC_1, UNIT_1, "PROFILE#ghost", "CAMPAIGN#ghost", "w2-ghost-sub", None)
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SIGNUP#{eid}#SLOT#s1#PROFILE#sp1",
            "showAndSellId": eid,
            "slotId": "SLOT#s1",
            "profileId": "PROFILE#legacy-pid",
            "status": "ACTIVE",
            "actualMinutes": 30,
            "version": 1,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SIGNUP#{eid}#SLOT#s1#PROFILE#sp2",
            "showAndSellId": eid,
            "slotId": "SLOT#s1",
            "scoutProfileId": A_PID,
            "status": "CANCELLED",
            "actualMinutes": 99,
            "version": 1,
        }
    )
    _ledger().put_item(Item={"pk": UC_1, "sk": "BAL#", "kernelPhysicalQty": 5, "soldInPossessionQty": 1, "version": 1})

    detail_resp = events_ops.get_show_and_sell(_ev_req(eid, method="GET"))
    d = _payload(detail_resp)
    assert d["effectiveStatus"] == "SCHEDULED" and d["friendlyStatus"] == "Scheduled"
    assert d["unitTimezone"] == TZ_DENVER and d["canCancel"] is True and d["canReschedule"] is True
    assert d["openWeOweCount"] == 1 and d["openWeOweCents"] == 9000
    assert d["weOwe"][0]["weOweId"] == "WE_OWE#w1"
    pids = [p["productId"] for p in d["products"]]
    assert set(pids[:3]) == {CARAMEL, BUTTER, CHOC} and "PRODUCT#legacy" in pids
    caramel = next(p for p in d["products"] if p["productId"] == CARAMEL)
    assert caramel["remainingQty"] == 4 and caramel["allocatedQty"] == 4
    assert (
        "allocatedQty" in caramel
        and "remainingQty" in caramel
        and "soldQty" in caramel
        and "sellableKernelQty" in caramel
        and "assignedOpenQty" in caramel
    )
    assert d["overAssignmentWarnings"] == []
    active_sales = d["activeSales"]
    assert len(active_sales) == 1
    assert active_sales[0]["buyerName"] == "Walk-up" and active_sales[0]["otherDetails"] == "Large bills"
    assert active_sales[0]["paymentDisplayName"] == "Cash" and active_sales[0]["itemsSummary"].startswith("2x ")
    assert d["cashExpectedCents"] == 6000
    assert (
        common._print_sale_summary(
            [
                "junk",
                {"productId": "PRODUCT#unknown", "immediateQty": 2, "weOweQty": 1},
                {"productId": CARAMEL, "immediateQty": 1},
            ],
            {CARAMEL: {"productName": "Caramel"}},
        )
        == "2x + 1 We Owe PRODUCT#unknown, 1x Caramel"
    )

    # Clean detail without over-assignment & with member names hydrated.
    clean_ev = _create_event(products=[], slots=[])
    d2 = _payload(events_ops.get_show_and_sell(_ev_req(clean_ev["showAndSellId"], method="GET")))
    assert d2["overAssignmentWarnings"] == [] and d2["allocations"] == []

    # Persistent over-assignment warning: event open remainingQty > sellable Kernel stock.
    ev_over = _create_event(products=[BUTTER])
    _set_alloc_raw(UC_1, BUTTER, ev_over["showAndSellId"], 10, 0, 0, "OPEN")
    # BUTTER sellable is 3 (5 physical - 2 sold); set 10 -> overage 7.
    d_over = _payload(events_ops.get_show_and_sell(_ev_req(ev_over["showAndSellId"], method="GET")))
    b_row = next(p for p in d_over["products"] if p["productId"] == BUTTER)
    assert b_row["assignedOpenQty"] == 10 and b_row["assignmentOverageQty"] == 7
    assert len(d_over["overAssignmentWarnings"]) == 1
    assert (
        d_over["overAssignmentWarnings"][0]["productName"] == "Butter"
        and d_over["overAssignmentWarnings"][0]["overage"] == 7
    )

    # Persistent warning with non-catalog product (productName fallback) and negative sellable stock.
    ev_neg = _create_event(products=[])
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": "BAL#PRODUCT#gone",
            "productId": "PRODUCT#gone",
            "kernelPhysicalQty": 0,
            "soldInPossessionQty": 4,
            "version": 1,
        }
    )
    _set_alloc_raw(UC_1, "PRODUCT#gone", ev_neg["showAndSellId"], 2, 0, 0, "OPEN")
    d_neg = _payload(events_ops.get_show_and_sell(_ev_req(ev_neg["showAndSellId"], method="GET")))
    gone_warn = next(w for w in d_neg["overAssignmentWarnings"] if w["productId"] == "PRODUCT#gone")
    assert gone_warn["available"] == 0 and gone_warn["productName"] == "PRODUCT#gone"

    # Narrow sections matrix (verified_context passed).
    ctx = common.load_event_for_admin(f"ACCOUNT#{ADMIN_SUB}", ev["showAndSellId"])
    for secs in (
        frozenset(),
        frozenset({"slots"}),
        frozenset({"sales"}),
        frozenset({"print"}),
        frozenset({"finalization"}),
        frozenset({"weOwe"}),
    ):
        part = _payload(
            events_ops.get_show_and_sell(
                _ev_req(ev["showAndSellId"], method="GET"), verified_context=ctx, sections=secs
            )
        )
        if "slots" not in secs and "finalization" not in secs:
            assert part["signups"] == []
    slots_only = _payload(
        events_ops.get_show_and_sell(
            _ev_req(ev["showAndSellId"], method="GET"), verified_context=ctx, sections=frozenset({"slots"})
        )
    )
    assert slots_only["allocations"] == [] and slots_only["sales"] == [] and slots_only["weOwe"] == []
    sales_only = _payload(
        events_ops.get_show_and_sell(
            _ev_req(ev["showAndSellId"], method="GET"), verified_context=ctx, sections=frozenset({"sales"})
        )
    )
    assert sales_only["signups"] == []

    # canReschedule False on REOPENED, CANCELLED, latestFinalizationId; canCancel True on REOPENED, False on FINALIZED/CANCELLED.
    _set_ev(eid, status="REOPENED", latestFinalizationId="FINAL#x")
    d_ro = _payload(events_ops.get_show_and_sell(_ev_req(eid, method="GET"), verified_context=None))
    assert d_ro["canReschedule"] is False and d_ro["canCancel"] is True
    assert d_ro["effectiveStatus"] == "REOPENED"

    # REOPENED with allocations section loads sales.
    ro_alloc = _payload(events_ops.get_show_and_sell(_ev_req(eid, method="GET"), sections=frozenset({"allocations"})))
    assert isinstance(ro_alloc["sales"], list)

    _set_ev(eid, status="FINALIZED")
    assert _payload(events_ops.get_show_and_sell(_ev_req(eid, method="GET")))["canCancel"] is False
    _set_ev(eid, status="CANCELLED")
    assert _payload(events_ops.get_show_and_sell(_ev_req(eid, method="GET")))["canCancel"] is False

    # list_show_and_sells both verified_uc branches.
    lst1 = _payload(events_ops.list_show_and_sells(_req("GET", path_params={"unitCampaignId": UC_1})))
    lst2 = _payload(
        events_ops.list_show_and_sells(
            _req("GET"), verified_uc=(common.get_unit_item(UNIT_1, "METADATA"), common.get_unit_item(UC_1, "METADATA"))
        )
    )
    assert lst1["unitCampaignId"] == UC_1 and lst2["unitId"] == UNIT_1 and len(lst1["events"]) > 0

    # Unauthorized caller rejected.
    with pytest.raises(AppError) as exc_u:
        events_ops.get_show_and_sell(_ev_req(eid, method="GET", sub=None))
    _expect_error(exc_u, ErrorCode.UNAUTHORIZED)


def _set_alloc_raw(
    uc_pk: str,
    pid: str,
    eid: str,
    alloc: int,
    sold: int,
    rel: int,
    status: str,
    *,
    version: int = 1,
    start: str = "2026-10-10T15:00:00Z",
    end: str = "2026-10-10T18:00:00Z",
    rem_override: int | None = None,
) -> None:
    rem = alloc - sold - rel if rem_override is None else rem_override
    _ledger().put_item(
        Item={
            "pk": uc_pk,
            "sk": f"ALLOC#{pid}#{eid}",
            "productId": pid,
            "showAndSellId": eid,
            "startAt": start,
            "endAt": end,
            "status": status,
            "allocatedQty": alloc,
            "soldQty": sold,
            "releasedQty": rel,
            "remainingQty": rem,
            "version": version,
        }
    )


def test_common_pure_helpers_and_formatters_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    assert common.as_list({"a": [1]}, "a") == [1] and common.as_list({"a": "x"}, "a") == []
    assert common.as_list({}, "a") == []
    assert common.as_dict({"a": {"k": 1}}, "a") == {"k": 1} and common.as_dict({"a": 5}, "a") == {}
    with pytest.raises(AppError) as e:
        common.require_dict_body([1])
    _expect_error(e, ErrorCode.INVALID_INPUT)

    with pytest.raises(AppError) as e_unauth:
        common.require_caller_id(_req("GET", sub=None))
    _expect_error(e_unauth, ErrorCode.UNAUTHORIZED)
    assert common.actor_label(_req("GET", email="  boss@example.com ")) == "boss@example.com"
    assert common.actor_label(_req("GET", email="   ")) == f"ACCOUNT#{ADMIN_SUB}"
    assert common.actor_label(_req("GET", email=None)) == f"ACCOUNT#{ADMIN_SUB}"

    assert common.normalize_event_id("abc") == "EVENT#abc"
    for fn in (
        common.normalize_event_id,
        common.normalize_we_owe_id,
        common.normalize_slot_id_param,
        common.normalize_sale_id_param,
        common.normalize_campaign_id_param,
    ):
        with pytest.raises(AppError):
            fn("")
        with pytest.raises(AppError):
            fn("bad/slash")

    assert common.normalize_profile_id("abc") == "PROFILE#abc"
    with pytest.raises(AppError) as e_pid:
        common.normalize_profile_id(None, error_code=ErrorCode.NOT_FOUND)
    _expect_error(e_pid, ErrorCode.NOT_FOUND)
    assert common.signup_profile_id({"scoutProfileId": "P1", "profileId": "P2"}) == "P1"
    assert common.signup_profile_id({"profileId": "P2"}) == "P2"
    assert common.signup_profile_id({}) == ""

    now = datetime(2026, 10, 10, 16, 0, tzinfo=UTC)
    ev_m = {
        "status": "SCHEDULED",
        "startAt": "2026-10-10T15:00:00Z",
        "endAt": "2026-10-10T18:00:00Z",
        "showAndSellId": "EVENT#e",
        "unitId": UNIT_1,
        "unitCampaignId": UC_1,
    }
    assert common.effective_status(ev_m, now) == "ACTIVE"
    assert common.effective_status(ev_m) in {"SCHEDULED", "ENDED"}

    # Route scope assertion branches.
    common.assert_event_matches_route_scope(ev_m, None, None)
    common.assert_event_matches_route_scope(ev_m, "", "   ")
    common.assert_event_matches_route_scope(ev_m, "w2-u1", "UC#w2-uc1")
    common.assert_event_matches_route_scope(ev_m, UNIT_1, UC_1)
    common.assert_event_matches_route_scope(ev_m, None, UC_1)
    common.assert_event_matches_route_scope(ev_m, UNIT_1, None)
    for uid, ucid in ((UNIT_2, None), (None, UC_2)):
        with pytest.raises(AppError) as e_scope:
            common.assert_event_matches_route_scope(ev_m, uid, ucid)
        _expect_error(e_scope, ErrorCode.NOT_FOUND)
    common.assert_event_matches_route_scope(ev_m, 123, None)  # type: ignore[arg-type]
    with pytest.raises(AppError):
        common.assert_event_matches_route_scope(ev_m, UNIT_1, UC_2)

    # Formatters with optional fields present and absent.
    s_fmt1 = common.format_slot(_slot_dict("SLOT#s1", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z", label=None))
    assert s_fmt1["label"] is None and s_fmt1["isFull"] is False
    s_fmt2 = common.format_slot({"slotId": "SLOT#s2", "startAt": "s", "endAt": "e", "capacity": 1, "activeCount": 1})
    assert s_fmt2["label"] is None and s_fmt2["isFull"] is True and s_fmt2["label"] != ""

    ev_full = {
        **ev_m,
        "version": 2,
        "roundingDraftByProfileId": {"p": 5},
        "address": "A",
        "cancellationReason": "R",
        "latestFinalizationId": "F",
        "approvedFinalizationId": "AF",
    }
    fe = common.format_event(ev_full, now)
    assert fe["roundingDraftByProfileId"] == {"p": 5} and fe["cancellationReason"] == "R" and fe["version"] == 2
    fe_min = common.format_event(ev_m, now)
    assert "address" not in fe_min and fe_min["roundingDraftByProfileId"] == {}

    al_fmt = common.format_allocation({"productId": CARAMEL, "showAndSellId": "EVENT#1", "startAt": "s", "endAt": "e"})
    assert al_fmt["productName"] == CARAMEL and "sellableKernelQty" not in al_fmt
    al_fmt2 = common.format_allocation(
        {"productId": CARAMEL, "showAndSellId": "EVENT#1", "startAt": "s", "endAt": "e"},
        product_name="Caramel",
        sellable_kernel_qty=9,
    )
    assert al_fmt2["sellableKernelQty"] == 9

    sg_min = common.format_signup({"showAndSellId": "E", "slotId": "S", "scoutProfileId": "P"})
    assert sg_min["confirmedAt"] is None and sg_min["confirmedByAccountId"] is None and sg_min["sellerName"] == "P"
    sg_full = common.format_signup(
        {
            "showAndSellId": "E",
            "slotId": "S",
            "profileId": "P2",
            "status": "ACTIVE",
            "confirmedAt": "t",
            "confirmedByAccountId": "A",
            "version": 3,
        },
        seller_name="Sam",
    )
    assert (
        sg_full["confirmedAt"] == "t"
        and sg_full["confirmedByAccountId"] == "A"
        and sg_full["sellerName"] == "Sam"
        and sg_full["profileId"] == "P2"
    )

    sale_fmt = common.format_sale(
        {
            "saleId": "SL",
            "showAndSellId": "E",
            "unitCampaignId": UC_1,
            "saleAt": "t",
            "lineItems": [],
            "buyerName": "B",
            "voidReason": None,
        }
    )
    assert sale_fmt["buyerName"] == "B" and "voidReason" not in sale_fmt
    ow_fmt = common.format_we_owe(
        {
            "weOweId": "W",
            "unitCampaignId": UC_1,
            "showAndSellId": "E",
            "saleId": "S",
            "lineItemId": "L",
            "productId": "P",
            "remainingQty": 1,
            "reservedQty": 5,
            "closeReason": "done",
        }
    )
    assert ow_fmt["uncoveredQty"] == 0 and ow_fmt["closeReason"] == "done"
    ow_min = common.format_we_owe(
        {
            "weOweId": "W",
            "unitCampaignId": UC_1,
            "showAndSellId": "E",
            "saleId": "S",
            "lineItemId": "L",
            "productId": "P",
        }
    )
    assert "closeReason" not in ow_min

    fin_fmt = common.format_finalization({"pk": "x", "sk": "y", "versionNumber": 1})
    assert fin_fmt == {"versionNumber": 1, "totalConfirmedMinutes": 0}
    prev = ss.compute_event_split_preview(1000, "EQUAL", {"p": 10})
    sp_fmt = common.format_split_preview(prev)
    assert sp_fmt["wholePoolCents"] == 1000

    # Payment method & sale normalization helpers.
    methods = [
        {"paymentMethodId": "pm1", "displayName": "Venmo", "isActive": True},
        {"paymentMethodId": "pm2", "displayName": "OldPay", "isActive": False},
        {"paymentMethodId": "pm3", "displayName": "Cash", "isActive": True},
        {"paymentMethodId": "pm4", "displayName": "cash", "isActive": False},
    ]
    assert common._resolve_pm_code(123, methods, None) == 123
    assert common._resolve_pm_code("cash", methods, None) == ss.BUILTIN_CASH_METHOD_CODE
    assert common._resolve_pm_code("CHECK", methods, None) == ss.BUILTIN_CHECK_METHOD_CODE
    assert common._resolve_pm_code("Other", methods, None) == ss.BUILTIN_OTHER_METHOD_CODE
    assert common._resolve_pm_code("pm1", methods, None) == "pm1"
    assert common._resolve_pm_code("venmo", methods, None) == "pm1"
    assert common._resolve_pm_code("oldpay", methods, None) == "pm2"
    assert common._resolve_pm_code("missing-pm", methods, None) == "missing-pm"
    assert common._resolve_pm_code("custom-name", [], None) == "custom-name"
    ex_snap = {"paymentMethodSnapshot": {"methodCode": "pm9", "displayName": "Snap Pay"}}
    assert common._resolve_pm_code("pm9", methods, ex_snap) == "pm9"
    assert common._resolve_pm_code("snap pay", methods, ex_snap) == "pm9"
    assert common._existing_snap_code(ex_snap, "other", "other") is None
    assert common._existing_snap_code(None, "other", "other") is None
    assert common._existing_snap_code({"paymentMethodSnapshot": {}}, "x", "x") is None
    assert common._match_pm("nope", "nope", []) is None

    norm1 = common.normalize_sale_payload({"items": [{"productId": "P"}]}, methods)
    assert "lineItems" in norm1 and "items" not in norm1
    norm2 = common.normalize_sale_payload({"lineItems": [], "items": []}, methods)
    assert norm2["lineItems"] == [] and "items" in norm2
    norm3 = common.normalize_sale_payload(
        {"lineItems": "bad"}, methods, existing_sale={"lineItems": [{"productId": "P", "lineItemId": "L1"}]}
    )
    assert norm3["lineItems"] == "bad"
    existing_s = {"lineItems": [{"productId": "P", "lineItemId": "L1"}, {"productId": "P", "lineItemId": "L2"}]}
    norm4 = common.normalize_sale_payload(
        {"lineItems": ["bad", {"productId": "P", "lineItemId": "KEEP"}, {"productId": "P"}, {"productId": "P"}]},
        methods,
        existing_sale=existing_s,
    )
    assert norm4["lineItems"][1]["lineItemId"] == "KEEP"
    assert norm4["lineItems"][2]["lineItemId"] in {"L1", "L2"}
    assert norm4["lineItems"][3]["lineItemId"] in {"L1", "L2"}
    assert common._fill_line_id({"productId": "Q"}, {}) == {"productId": "Q"}
    norm5 = common.normalize_sale_payload({"paymentMethod": "venmo", "lineItems": []}, methods)
    assert norm5["paymentMethodId"] == "pm1" and "paymentMethod" not in norm5
    assert common.normalize_sale_payload({}, methods, existing_sale=None)["lineItems"] is None

    # Balance upsert & _bal_update_cond branches (in-memory UoW only).
    uow = TransactUnitOfWork()
    b0 = inv_d.ProductBalance(product_id=CARAMEL)
    item_new = common.append_balance_upsert(uow, UC_1, b0, phys_delta=5, sold_delta=0, now="2026-01-01T00:00:00Z")
    assert item_new["version"] == 1 and uow.item_count == 1
    b1 = inv_d.ProductBalance(product_id=CARAMEL, kernel_physical_qty=10, sold_in_possession_qty=2, version=3)
    item_upd = common.append_balance_upsert(uow, UC_1, b1, phys_delta=2, sold_delta=1, now="2026-01-01T00:00:00Z")
    assert item_upd["version"] == 4 and item_upd["kernelPhysicalQty"] == 12
    common.append_balance_upsert(uow, UC_1, b1, phys_delta=-2, sold_delta=0, now="2026-01-01T00:00:00Z")
    for pd, sd in ((-20, 0), (0, -5), (1, 20)):
        with pytest.raises(AppError) as e_bal:
            common.append_balance_upsert(uow, UC_1, b1, phys_delta=pd, sold_delta=sd, now="2026-01-01T00:00:00Z")
        _expect_error(e_bal, ErrorCode.CONFLICT, "INSUFFICIENT_SELLABLE_STOCK")

    # ledger helpers & versioned puts on in-memory UoW.
    uow2 = TransactUnitOfWork()
    common.ledger_put(uow2, {"pk": "a", "sk": "b", "version": 1}, cond="attribute_not_exists(pk)")
    common.ledger_update(
        uow2, "a", "b", "SET version = :v", cond="version = :ev", names={"#n": "x"}, vals={":v": 2, ":ev": 1}
    )
    common.ledger_delete(uow2, "a", "b")
    common.ledger_delete(uow2, "a", "b", cond="version = :v", names={"#a": "x"}, vals={":v": 1})
    common.put_versioned_item(uow2, {"pk": "c", "sk": "d", "version": 1}, None)
    common.put_versioned_item(uow2, {"pk": "c", "sk": "d", "version": 2}, {"version": 1})
    common.append_scout_guard_bump(uow2, A_PID, None, "2026-01-01T00:00:00Z")
    assert uow2.item_count == 7

    # check_op_preconditions branches.
    common.check_op_preconditions(
        common.EventOp({}, {}, {"version": 2}, "uc", "e", {}, 2, "SCHEDULED", (None, None), None)
    )
    for op_bad in (
        common.EventOp({}, {}, {"version": 3}, "uc", "e", {}, 2, "SCHEDULED", (None, None), None),
        common.EventOp({}, {}, {"version": 2}, "uc", "e", {}, 2, "ENDED", (None, None), None),
    ):
        with pytest.raises(AppError):
            common.check_op_preconditions(op_bad, allowed=frozenset({"SCHEDULED"}))

    # require_status_in fail.
    with pytest.raises(AppError) as e_st:
        common.require_status_in("CANCELLED", frozenset({"ACTIVE"}), "nope", "SUB")
    _expect_error(e_st, ErrorCode.CONFLICT, "SUB")


def test_common_db_authz_lookup_and_sales_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    caller = f"ACCOUNT#{ADMIN_SUB}"
    assert common.is_unit_admin(caller, UNIT_1) is True
    assert common.is_unit_admin(caller, UNIT_2) is False
    assert common.is_unit_admin(caller, UNIT_2) is False

    assert common.is_unit_admin(f"ACCOUNT#{STRANGER_SUB}", UNIT_1) is False

    def _raise_forbidden(*a: Any, **k: Any) -> Any:
        raise AppError(ErrorCode.FORBIDDEN, "denied")

    monkeypatch.setattr(common.unit_auth, "verify_unit_admin", _raise_forbidden)
    with pytest.raises(AppError):
        common.is_unit_admin(caller, UNIT_1)
    monkeypatch.setattr(common.unit_auth, "verify_unit_campaign_admin", _raise_forbidden)
    with pytest.raises(AppError):
        common.require_uc_admin(caller, UC_1)
    with pytest.raises(AppError):
        common.load_event_for_admin(caller, "EVENT#nonexistent")
    monkeypatch.undo()
    monkeypatch.setattr(common, "now_utc", lambda: datetime(2026, 10, 10, 10, 0, tzinfo=UTC))

    ev = _create_event(
        products=[CARAMEL], slots=[_slot_dict("SLOT#s1", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z")]
    )
    eid = ev["showAndSellId"]
    meta, uc, loaded = common.load_event_context(eid)
    assert loaded["showAndSellId"] == eid and meta["unitId"] == UNIT_1 and uc["unitCampaignId"] == UC_1

    # _uc_admin_uniform NOT_FOUND -> uniform event not found (stranger).
    with pytest.raises(AppError) as e_nf:
        common.load_event_for_admin(f"ACCOUNT#{STRANGER_SUB}", eid)
    _expect_error(e_nf, ErrorCode.NOT_FOUND)
    # verify_unit_campaign_admin FORBIDDEN -> propagates through _uc_admin_uniform raise branch.
    monkeypatch.setattr(common.unit_auth, "verify_unit_campaign_admin", _raise_forbidden)
    with pytest.raises(AppError) as e_fb:
        common.load_event_for_admin(caller, eid)
    _expect_error(e_fb, ErrorCode.FORBIDDEN)
    monkeypatch.undo()
    monkeypatch.setattr(common, "now_utc", lambda: datetime(2026, 10, 10, 10, 0, tzinfo=UTC))

    # Pointer missing / missing unitCampaignId / missing items branches.
    with pytest.raises(AppError):
        common.load_event_context("EVENT#missing-ptr")
    _ledger().put_item(Item={"pk": "EVENT_LOOKUP#EVENT#badptr", "sk": "POINTER"})
    with pytest.raises(AppError):
        common.load_event_context("EVENT#badptr")

    orig_lookup = common._lookup_ptr
    monkeypatch.setattr(common, "_lookup_ptr", lambda *a: ("EVENT#e", {"unitCampaignId": UC_1, "unitId": ""}))
    with pytest.raises(AppError) as e_nouid:
        common.load_event_context("EVENT#e")
    _expect_error(e_nouid, ErrorCode.NOT_FOUND)
    monkeypatch.setattr(
        common, "_lookup_ptr", lambda *a: ("EVENT#missing-ev", {"unitCampaignId": UC_1, "unitId": UNIT_1})
    )
    with pytest.raises(AppError):
        common.load_event_context("EVENT#missing-ev")
    monkeypatch.setattr(common, "_lookup_ptr", orig_lookup)

    # Binding mismatch (event unitId tampered).
    raw_ev = _ev_item(eid)
    tampered = {**raw_ev, "unitId": UNIT_2}
    _ledger().put_item(Item=tampered)
    with pytest.raises(AppError):
        common.load_event_context(eid)
    _ledger().put_item(Item={k: v for k, v in raw_ev.items() if k != "unitId"})
    with pytest.raises(AppError):
        common.load_event_context(eid)
    _ledger().put_item(Item=raw_ev)

    # UC METADATA missing branch in load_event_context.
    uc_meta_bak = _units().get_item(Key={"pk": UC_1, "sk": "METADATA"})["Item"]
    _units().delete_item(Key={"pk": UC_1, "sk": "METADATA"})
    with pytest.raises(AppError):
        common.load_event_context(eid)
    _units().put_item(Item=uc_meta_bak)

    # We Owe admin lookup happy + binding mismatch + missing item.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": "WE_OWE#wo1",
            "weOweId": "WE_OWE#wo1",
            "unitId": UNIT_1,
            "unitCampaignId": UC_1,
            "showAndSellId": eid,
            "productId": CARAMEL,
            "status": "OPEN",
            "remainingQty": 1,
            "reservedQty": 0,
            "unitPriceCentsSnapshot": 3000,
            "lineItemId": "L",
            "saleId": "S",
        }
    )
    _ledger().put_item(
        Item={"pk": ledger_we_lookup_pk("WE_OWE#wo1"), "sk": "POINTER", "unitId": UNIT_1, "unitCampaignId": UC_1}
    )
    _, _, wo_item = common.load_we_owe_for_admin(caller, "WE_OWE#wo1")
    assert wo_item["weOweId"] == "WE_OWE#wo1"
    _ledger().delete_item(Key={"pk": UC_1, "sk": "WE_OWE#wo1"})
    with pytest.raises(AppError):
        common.load_we_owe_for_admin(caller, "WE_OWE#wo1")

    # load_event_allocations_batch empty & non-empty; historical ids variants.
    assert common.load_event_allocations_batch(UC_1, eid, []) == []
    _set_alloc_raw(UC_1, CARAMEL, eid, 3, 1, 0, "OPEN")
    _set_alloc_raw(UC_1, BUTTER, eid, 0, 0, 0, "RELEASED")
    _ledger().put_item(
        Item={"pk": UC_1, "sk": f"ALLOC#{CHOC}#{eid}", "productId": None, "showAndSellId": eid, "allocatedQty": 5}
    )
    hist = common.event_historical_product_ids(
        UC_1,
        eid,
        allocs=[
            {"productId": CARAMEL, "allocatedQty": 2},
            {"productId": BUTTER, "allocatedQty": 0},
            {"allocatedQty": 3},
        ],
        sales=[{"lineItems": [{"productId": CHOC}, "bad", {"x": 1}]}],
        finals=[{"returnLines": [{"productId": "PRODUCT#fin"}, {}]}],
    )
    assert hist == {CARAMEL, CHOC, "PRODUCT#fin"}
    hist2 = common.event_historical_product_ids(UC_1, eid)
    assert CARAMEL in hist2 and BUTTER not in hist2

    # sold_immediate_by_product exclude & statuses.
    sales_seq = [
        {"saleId": "S1", "status": "ACTIVE", "lineItems": [{"productId": CARAMEL, "immediateQty": 2}]},
        {"saleId": "S2", "lineItems": [{"productId": CARAMEL, "immediateQty": 3}, {"immediateQty": 9}]},
        {"saleId": "S3", "status": "VOIDED", "lineItems": [{"productId": CARAMEL, "immediateQty": 9}]},
    ]
    assert common.sold_immediate_by_product(sales_seq) == {CARAMEL: 5}
    assert common.sold_immediate_by_product(sales_seq, exclude_sale_id="S2") == {CARAMEL: 2}
    _seed_stock(UC_1, CARAMEL, 5, sold=1)
    assert common.sellable_by_product(UC_1)[CARAMEL] == 4

    # format_ss_movement & put_ss_movement direct.
    uow = TransactUnitOfWork()
    mov_item = common.put_ss_movement(
        uow,
        UC_1,
        "EVENT_ASSIGN",
        CARAMEL,
        3,
        _req("POST", email="admin@example.com"),
        "r",
        "2026-10-10T10:00:00Z",
        event_id=eid,
        sale_id="S",
        we_owe_id="W",
    )
    fmt_mov = common.format_ss_movement(mov_item)
    assert fmt_mov["productId"] == CARAMEL

    # begin_event_op & check_idempotency & commit_tx resource_scope branches (with idem key).
    op1 = common.begin_event_op(_ev_req(eid, {"expectedVersion": 1}), "testOp", allowed=None)
    assert op1.expected_version == 1 and op1.replay is None and op1.idem_pair == (None, None)
    uow_c = TransactUnitOfWork()
    res_c = common.commit_tx(uow_c, _ev_req(eid, {}), "testNoIdem", UC_1, {}, {"ok": True}, idem_pair=(None, None))
    assert res_c == {"ok": True}
    res_cs = common.commit_tx_with_status(
        uow_c, _ev_req(eid, {}), "testNoIdem2", UC_1, {}, {"ok": 2}, resource_scope="custom"
    )
    assert res_cs[0] == {"ok": 2}
    with pytest.raises(AppError):
        common.begin_event_op(_ev_req(eid, {"expectedVersion": 99}), "testOp", allowed=None)
    with pytest.raises(AppError):
        common.begin_event_op(_ev_req(eid, {"expectedVersion": 1}), "testOp", allowed=frozenset({"ENDED"}))

    # begin_sale_op branches (expectedRevision present/absent, replay).
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{eid}#SALE#s1",
            "saleId": "SALE#s1",
            "showAndSellId": eid,
            "unitCampaignId": UC_1,
            "status": "ACTIVE",
            "saleAt": "t",
            "revision": 1,
            "lineItems": [],
            "totalCents": 0,
            "paymentMethodSnapshot": {},
        }
    )
    sop1, sid1 = common.begin_sale_op(_ev_req(eid, {"expectedVersion": 1}, extra={"saleId": "SALE#s1"}), "editSale")
    assert sid1 == "SALE#s1" and sop1.replay is None
    sop2, _ = common.begin_sale_op(
        _ev_req(eid, {"expectedVersion": 999, "expectedRevision": 1}, extra={"saleId": "SALE#s1"}), "editSale"
    )
    assert sop2.expected_version == 999
    # Idem replay for begin_event_op: pre-seed an idempotency record via a committed tx then call begin_event_op.
    key = "ev-idem-key-1"
    idem_body = {"expectedVersion": 1, "idempotencyKey": key, "locationName": "New"}
    common.commit_tx(
        TransactUnitOfWork(),
        _ev_req(eid, idem_body),
        "updateShowAndSell",
        UC_1,
        idem_body,
        {"saved": True},
        resource_scope=eid,
        idem_pair=common.check_idempotency(
            _ev_req(eid, idem_body), "updateShowAndSell", UC_1, idem_body, resource_scope=eid
        ),
    )
    op_re = common.begin_event_op(_ev_req(eid, idem_body), "updateShowAndSell", allowed=None, idempotent=True)
    assert op_re.replay == {"saved": True}
    sop_k, _ = common.begin_sale_op(
        _ev_req(
            eid,
            {"expectedVersion": 1, "idempotencyKey": "sale-k-only", "expectedRevision": 1},
            extra={"saleId": "SALE#s1"},
        ),
        "editSale",
    )
    assert sop_k.replay is None and sop_k.idem_pair[0] == "sale-k-only"


def ledger_we_lookup_pk(wid: str) -> str:
    from src.storage import unit_ledger as ledger_mod

    return ledger_mod.we_owe_lookup_pk(wid)


def test_update_event_patch_and_window_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    ev = _create_event(products=[CARAMEL, BUTTER], extra={"address": "Old Addr"})
    eid = ev["showAndSellId"]
    enc = eid

    # Partial startAt/endAt -> 400.
    for partial in ({"startAt": "2026-10-10T16:00:00Z"}, {"endAt": "2026-10-10T19:00:00Z"}):
        with pytest.raises(AppError) as e_p:
            events_ops.update_show_and_sell(_ev_req(enc, {"expectedVersion": 1, **partial}, method="PATCH"))
        _expect_error(e_p, ErrorCode.INVALID_INPUT)

    # endAt <= startAt -> 400; invalid ISO -> 400.
    with pytest.raises(AppError) as e_inv:
        events_ops.update_show_and_sell(
            _ev_req(
                enc,
                {"expectedVersion": 1, "startAt": "2026-10-10T20:00:00Z", "endAt": "2026-10-10T19:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(e_inv, ErrorCode.INVALID_INPUT)
    with pytest.raises(AppError) as e_bad_iso:
        events_ops.update_show_and_sell(
            _ev_req(enc, {"expectedVersion": 1, "startAt": "nope", "endAt": "2026-10-10T19:00:00Z"}, method="PATCH")
        )
    _expect_error(e_bad_iso, ErrorCode.INVALID_INPUT)

    # Unchanged canonical pair (different string formatting) + no other fields -> no-op (version stays 1, no write).
    noop = events_ops.update_show_and_sell(
        _ev_req(
            enc,
            {"expectedVersion": 1, "startAt": "2026-10-10T15:00:00+00:00", "endAt": "2026-10-10T18:00:00.000Z"},
            method="PATCH",
        )
    )
    assert noop.status_code == 200 and _payload(noop)["event"]["version"] == 1

    # Unchanged canonical pair + other patch fields -> applies patch fields without touching window.
    r_mix = events_ops.update_show_and_sell(
        _ev_req(
            enc,
            {
                "expectedVersion": 1,
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T18:00:00Z",
                "locationName": "New Booth",
                "address": None,
            },
            method="PATCH",
        )
    )
    ev_mix = _payload(r_mix)["event"]
    assert ev_mix["version"] == 2 and ev_mix["locationName"] == "New Booth" and "address" not in ev_mix

    # Pure patch with address set & splitMethod & weOweEnabled & productIds.
    r_p2 = events_ops.update_show_and_sell(
        _ev_req(
            enc,
            {
                "expectedVersion": 2,
                "address": "55 Elm",
                "splitMethod": "TIME_WORKED",
                "productIds": [CARAMEL, CHOC],
                "weOweEnabled": True,
            },
            method="PATCH",
        )
    )
    ev_p2 = _payload(r_p2)["event"]
    assert ev_p2["version"] == 3 and ev_p2["address"] == "55 Elm" and ev_p2["productIds"] == [CARAMEL, CHOC]

    # productIds removal not in use -> ok; removal in use (allocated) -> 409 PRODUCT_IN_USE.
    _set_alloc_raw(UC_1, CHOC, eid, 2, 0, 0, "OPEN")
    with pytest.raises(AppError) as e_inuse:
        events_ops.update_show_and_sell(_ev_req(enc, {"expectedVersion": 3, "productIds": [CARAMEL]}, method="PATCH"))
    _expect_error(e_inuse, ErrorCode.CONFLICT, "PRODUCT_IN_USE")
    r_keep = events_ops.update_show_and_sell(
        _ev_req(enc, {"expectedVersion": 3, "productIds": [CARAMEL, CHOC]}, method="PATCH")
    )
    assert r_keep.status_code == 200

    # weOweEnabled=False while We Owe usage exists -> 409 WE_OWE_IN_USE (both sale and obligation variants).
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{eid}#SALE#wo",
            "saleId": "SALE#wo",
            "showAndSellId": eid,
            "unitCampaignId": UC_1,
            "status": "ACTIVE",
            "saleAt": "t",
            "lineItems": [{"productId": CARAMEL, "weOweQty": 1}],
            "paymentMethodSnapshot": {},
        }
    )
    with pytest.raises(AppError) as e_wou:
        events_ops.update_show_and_sell(_ev_req(enc, {"expectedVersion": 4, "weOweEnabled": False}, method="PATCH"))
    _expect_error(e_wou, ErrorCode.CONFLICT, "WE_OWE_IN_USE")

    # Patch on CANCELLED event -> 409 EVENT_NOT_EDITABLE (version checked first, so set matching version).
    _set_ev(eid, status="CANCELLED", version=10)
    with pytest.raises(AppError) as e_not_ed:
        events_ops.update_show_and_sell(_ev_req(enc, {"expectedVersion": 10, "locationName": "X"}, method="PATCH"))
    _expect_error(e_not_ed, ErrorCode.CONFLICT, "EVENT_NOT_EDITABLE")

    # Local eventDate/startTime/endTime update reschedule path.
    ev_l = _create_event()
    eid_l = ev_l["showAndSellId"]
    r_loc = events_ops.update_show_and_sell(
        _ev_req(
            eid_l,
            {"expectedVersion": 1, "eventDate": "2026-10-12", "startTime": "10:00", "endTime": "13:00"},
            method="PATCH",
        )
    )
    ev_l2 = _payload(r_loc)["event"]
    assert ev_l2["startAt"] == "2026-10-12T16:00:00Z" and ev_l2["endAt"] == "2026-10-12T19:00:00Z"

    # Local pair endTime <= startTime -> 400.
    with pytest.raises(AppError) as e_linv:
        events_ops.update_show_and_sell(
            _ev_req(
                eid_l,
                {"expectedVersion": 2, "eventDate": "2026-10-12", "startTime": "12:00", "endTime": "11:00"},
                method="PATCH",
            )
        )
    _expect_error(e_linv, ErrorCode.INVALID_INPUT)

    # Invalid unitTimezone on local update -> 400.
    with pytest.raises(AppError) as e_ltz:
        events_ops.update_show_and_sell(
            _ev_req(
                eid_l,
                {
                    "expectedVersion": 2,
                    "eventDate": "2026-10-12",
                    "startTime": "12:00",
                    "endTime": "13:00",
                    "unitTimezone": "Invalid/TZ",
                },
                method="PATCH",
            )
        )
    _expect_error(e_ltz, ErrorCode.INVALID_INPUT)

    # Replay on update_show_and_sell idempotencyKey.
    r_id1 = events_ops.update_show_and_sell(
        _ev_req(
            eid_l, {"expectedVersion": 2, "locationName": "IdemLoc", "idempotencyKey": "upd-idem-1"}, method="PATCH"
        )
    )
    r_id2 = events_ops.update_show_and_sell(
        _ev_req(
            eid_l, {"expectedVersion": 2, "locationName": "IdemLoc", "idempotencyKey": "upd-idem-1"}, method="PATCH"
        )
    )
    assert _payload(r_id1)["event"]["version"] == _payload(r_id2)["event"]["version"] == 3


def test_reschedule_same_day_verbatim_and_cross_day_commit_move() -> None:
    _seed_base()
    # Same-day time-only edit with verbatim non-canonical slot startAt string + fold=1 string.
    ev = _create_event(
        start="2026-11-01T07:00:00Z",
        end="2026-11-01T10:00:00Z",
        slots=[_slot_dict("SLOT#fold1", "2026-11-01T07:30:00Z", "2026-11-01T08:30:00Z", label=None)],
    )
    eid = ev["showAndSellId"]
    # Store a slot string with explicit offset so verbatim preservation is distinguishable from re-serialization.
    item = _ev_item(eid)
    item["slots"][0]["startAt"] = "2026-11-01T07:30:00.000Z"
    _ledger().put_item(Item=item)
    r_same = events_ops.update_show_and_sell(
        _ev_req(
            eid,
            {"expectedVersion": 1, "startAt": "2026-11-01T07:00:00Z", "endAt": "2026-11-01T11:00:00Z"},
            method="PATCH",
        )
    )
    ev_same = _payload(r_same)["event"]
    assert ev_same["slots"][0]["startAt"] == "2026-11-01T07:30:00.000Z"
    assert ev_same["version"] == 2

    # Same-day shrink below slot start -> 409 SLOT_OUTSIDE_EVENT_WINDOW.
    with pytest.raises(AppError) as e_out:
        events_ops.update_show_and_sell(
            _ev_req(
                eid,
                {"expectedVersion": 2, "startAt": "2026-11-01T08:45:00Z", "endAt": "2026-11-01T11:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(e_out, ErrorCode.CONFLICT, "SLOT_OUTSIDE_EVENT_WINDOW")

    # Cross-day move with active signup on slot + stale extra commit SK -> stale commits DELETED, moved COMMIT# Put, GUARD bumped, ALLOC window bumped.
    _seed_stock(UC_1, CARAMEL, 20)
    ev2 = _create_event(
        start="2026-10-10T15:00:00Z",
        end="2026-10-10T18:00:00Z",
        products=[CARAMEL],
        slots=[
            _slot_dict("SLOT#s1", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z"),
            _slot_dict("SLOT#s2", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z"),
        ],
    )
    eid2 = ev2["showAndSellId"]
    signups_ops.create_slot_signup(_ev_req(eid2, {"profileId": A_PID}, extra={"slotId": "SLOT#s1"}))
    signups_ops.create_slot_signup(_ev_req(eid2, {"profileId": B_PID}, extra={"slotId": "SLOT#s2"}))
    # B holds s2 only (unchanged time) -> plan for B is None (slot_ops empty).
    old_commit_sk = ledger_scout_sk("2026-10-10T15:00:00Z", eid2, "SLOT#s1")
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", old_commit_sk) is not None
    # Extra ACTIVE commit row for same scout+slot at another startAt (stale SK) and a CANCELLED commit row (ignored).
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{A_PID}",
            "sk": ledger_scout_sk("2026-10-10T15:30:00Z", eid2, "SLOT#s1"),
            "scoutProfileId": A_PID,
            "unitId": UNIT_1,
            "unitCampaignId": UC_1,
            "showAndSellId": eid2,
            "slotId": "SLOT#s1",
            "startAt": "2026-10-10T15:30:00Z",
            "endAt": "2026-10-10T16:00:00Z",
            "status": "ACTIVE",
        }
    )
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{A_PID}",
            "sk": ledger_scout_sk("2026-10-10T14:00:00Z", eid2, "SLOT#s1"),
            "scoutProfileId": A_PID,
            "unitId": UNIT_1,
            "unitCampaignId": UC_1,
            "showAndSellId": eid2,
            "slotId": "SLOT#s1",
            "startAt": "2026-10-10T14:00:00Z",
            "endAt": "2026-10-10T15:00:00Z",
            "status": "CANCELLED",
        }
    )
    guard_before = _ledger_item(f"SCOUT_COMMIT#{A_PID}", "GUARD")
    assert guard_before is not None
    # Add OPEN allocation on CARAMEL so ALLOC# window updates + BAL# delta-0 CAS run.
    signups_ops.set_event_allocations(
        _ev_req(eid2, {"expectedVersion": 3, "allocations": [{"productId": CARAMEL, "remainingQty": 5}]}, method="PUT")
    )

    new_s = "2026-10-11T15:00:00Z"
    new_e = "2026-10-11T19:00:00Z"
    r_move = events_ops.update_show_and_sell(
        _ev_req(
            eid2,
            {"expectedVersion": 4, "startAt": new_s, "endAt": new_e, "locationName": "Moved Booth"},
            method="PATCH",
        )
    )
    assert r_move.status_code == 200
    ev_moved = _payload(r_move)["event"]
    assert ev_moved["startAt"] == new_s and ev_moved["endAt"] == new_e and ev_moved["locationName"] == "Moved Booth"
    # Event version: 1 create -> 2 signup A -> 3 signup B -> 4 alloc -> 5 reschedule.
    assert ev_moved["version"] == 5
    slots_m = {s["slotId"]: s for s in ev_moved["slots"]}
    assert (
        slots_m["SLOT#s1"]["startAt"] == "2026-10-11T15:00:00Z"
        and slots_m["SLOT#s1"]["endAt"] == "2026-10-11T16:00:00Z"
    )
    # Stale COMMIT# rows DELETED from DynamoDB (physical delete, not CANCELLED status).
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", old_commit_sk) is None
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", ledger_scout_sk("2026-10-10T15:30:00Z", eid2, "SLOT#s1")) is None
    # B's slot also shifted to Oct 11 (cross-day shifts all slot local dates); old B commit deleted, new B commit active.
    assert _ledger_item(f"SCOUT_COMMIT#{B_PID}", ledger_scout_sk("2026-10-10T16:00:00Z", eid2, "SLOT#s2")) is None
    assert (
        _ledger_item(f"SCOUT_COMMIT#{B_PID}", ledger_scout_sk("2026-10-11T16:00:00Z", eid2, "SLOT#s2"))["status"]
        == "ACTIVE"
    )
    # A's moved commit present at new SK.
    new_commit = _ledger_item(f"SCOUT_COMMIT#{A_PID}", ledger_scout_sk("2026-10-11T15:00:00Z", eid2, "SLOT#s1"))
    assert new_commit is not None and new_commit["status"] == "ACTIVE" and new_commit["endAt"] == "2026-10-11T16:00:00Z"
    guard_after = _ledger_item(f"SCOUT_COMMIT#{A_PID}", "GUARD")
    assert guard_after["version"] == guard_before["version"] + 1
    alloc_row = _ledger_item(UC_1, f"ALLOC#{CARAMEL}#{eid2}")
    assert alloc_row["startAt"] == new_s and alloc_row["endAt"] == new_e
    # BAL# physical & sold unchanged (delta-0 CAS check only).
    bal = _ledger_item(UC_1, f"BAL#{CARAMEL}")
    assert bal["kernelPhysicalQty"] == 20 and bal["version"] == 1

    # Cross-day duration < max actualMinutes from signup -> 409 SLOT_DURATION_BELOW_ACTUAL_MINUTES (past move skips future guard).
    ev_d = _create_event(
        start="2026-09-01T15:00:00Z",
        end="2026-09-01T19:00:00Z",
        slots=[_slot_dict("SLOT#d", "2026-09-01T15:00:00Z", "2026-09-01T15:30:00Z")],
    )
    eid_d = ev_d["showAndSellId"]
    _add_slot_signup_direct(eid_d, "SLOT#d", A_PID, "2026-09-01T15:00:00Z", mins=40)
    with pytest.raises(AppError) as e_dur:
        events_ops.update_show_and_sell(
            _ev_req(
                eid_d,
                {"expectedVersion": 1, "startAt": "2026-09-03T15:00:00Z", "endAt": "2026-09-03T19:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(e_dur, ErrorCode.CONFLICT, "SLOT_DURATION_BELOW_ACTUAL_MINUTES")


def ledger_scout_sk(start_at: str, eid: str, slot_id: str) -> str:
    from src.storage import unit_ledger as ledger_mod

    return ledger_mod.scout_commit_sk(start_at, eid, slot_id)


def test_reschedule_preconditions_and_dst_and_overlaps(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()

    def _mk(start: str = "2026-10-12T15:00:00Z", end: str = "2026-10-12T18:00:00Z") -> str:
        return _create_event(start=start, end=end)["showAndSellId"]

    def _try_move(eid: str, ver: int, ns: str, ne: str) -> AppError:
        with pytest.raises(AppError) as exc:
            events_ops.update_show_and_sell(
                _ev_req(eid, {"expectedVersion": ver, "startAt": ns, "endAt": ne}, method="PATCH")
            )
        return exc.value

    # FINALIZED stored status.
    e_fin = _mk()
    _set_ev(e_fin, status="FINALIZED")
    assert (
        _try_move(e_fin, 1, "2026-10-13T15:00:00Z", "2026-10-13T18:00:00Z").details["subcode"]
        == "EVENT_NOT_RESCHEDULABLE"
    )

    # CANCELLED stored status.
    e_can = _mk()
    _set_ev(e_can, status="CANCELLED")
    with pytest.raises(AppError) as ec:
        events_ops.update_show_and_sell(
            _ev_req(
                e_can,
                {"expectedVersion": 1, "startAt": "2026-10-13T15:00:00Z", "endAt": "2026-10-13T18:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(ec, ErrorCode.CONFLICT, "EVENT_NOT_RESCHEDULABLE")

    # REOPENED stored status.
    e_ro = _mk()
    _set_ev(e_ro, status="REOPENED")
    with pytest.raises(AppError) as er:
        events_ops.update_show_and_sell(
            _ev_req(
                e_ro,
                {"expectedVersion": 1, "startAt": "2026-10-13T15:00:00Z", "endAt": "2026-10-13T18:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(er, ErrorCode.CONFLICT, "EVENT_NOT_RESCHEDULABLE")

    # eff_status in blocked set while stored status SCHEDULED (monkeypatch effective_status to cover or-branch).
    e_eff = _mk()
    orig_eff = common.effective_status
    monkeypatch.setattr(common, "effective_status", lambda ev, now=None: "REOPENED")
    with pytest.raises(AppError) as e_effx:
        events_ops.update_show_and_sell(
            _ev_req(
                e_eff,
                {"expectedVersion": 1, "startAt": "2026-10-13T15:00:00Z", "endAt": "2026-10-13T18:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(e_effx, ErrorCode.CONFLICT, "EVENT_NOT_RESCHEDULABLE")
    monkeypatch.setattr(common, "effective_status", orig_eff)

    # latestFinalizationId set on non-REOPENED event.
    e_lf = _mk()
    _set_ev(e_lf, latestFinalizationId="FINAL#prev")
    with pytest.raises(AppError) as elf:
        events_ops.update_show_and_sell(
            _ev_req(
                e_lf,
                {"expectedVersion": 1, "startAt": "2026-10-13T15:00:00Z", "endAt": "2026-10-13T18:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(elf, ErrorCode.CONFLICT, "EVENT_FINALIZED_BEFORE")

    # Active sale -> 409 ACTIVE_SALES_EXIST; sale missing status defaults ACTIVE -> also blocks.
    e_sale = _mk()
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{e_sale}#SALE#1",
            "saleId": "SALE#1",
            "showAndSellId": e_sale,
            "unitCampaignId": UC_1,
            "saleAt": "t",
            "lineItems": [],
        }
    )
    with pytest.raises(AppError) as es:
        events_ops.update_show_and_sell(
            _ev_req(
                e_sale,
                {"expectedVersion": 1, "startAt": "2026-10-13T15:00:00Z", "endAt": "2026-10-13T18:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(es, ErrorCode.CONFLICT, "ACTIVE_SALES_EXIST")
    # Only VOIDED sale -> passes sales guard (proceeds to reschedule success).
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{e_sale}#SALE#1",
            "saleId": "SALE#1",
            "showAndSellId": e_sale,
            "unitCampaignId": UC_1,
            "status": "VOIDED",
            "saleAt": "t",
            "lineItems": [],
        }
    )
    assert (
        events_ops.update_show_and_sell(
            _ev_req(
                e_sale,
                {"expectedVersion": 1, "startAt": "2026-10-13T15:00:00Z", "endAt": "2026-10-13T18:00:00Z"},
                method="PATCH",
            )
        ).status_code
        == 200
    )

    # OPEN We Owe on this event -> 409; CLOSED We Owe or OPEN on other event -> passes.
    e_ow = _mk()
    _ledger().put_item(Item={"pk": UC_1, "sk": "WE_OWE#ow-ok-other", "showAndSellId": "EVENT#other", "status": "OPEN"})
    _ledger().put_item(Item={"pk": UC_1, "sk": "WE_OWE#ow-closed", "showAndSellId": e_ow, "status": "CLOSED"})
    assert (
        events_ops.update_show_and_sell(
            _ev_req(
                e_ow,
                {"expectedVersion": 1, "startAt": "2026-10-13T15:00:00Z", "endAt": "2026-10-13T18:00:00Z"},
                method="PATCH",
            )
        ).status_code
        == 200
    )
    _ledger().put_item(Item={"pk": UC_1, "sk": "WE_OWE#ow-open", "showAndSellId": e_ow, "status": "OPEN"})
    with pytest.raises(AppError) as eow:
        events_ops.update_show_and_sell(
            _ev_req(
                e_ow,
                {"expectedVersion": 2, "startAt": "2026-10-14T15:00:00Z", "endAt": "2026-10-14T18:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(eow, ErrorCode.CONFLICT, "OPEN_WE_OWE_EXIST")

    # Future move (new_start > now): active signup with actualMinutes > 0 blocks; active with confirmedAt blocks; CANCELLED signup with minutes ignored; past move skips check.
    e_fw = _create_event(
        start="2026-09-01T15:00:00Z",
        end="2026-09-01T18:00:00Z",
        slots=[_slot_dict("SLOT#fw", "2026-09-01T15:00:00Z", "2026-09-01T16:00:00Z")],
    )["showAndSellId"]
    _add_slot_signup_direct(e_fw, "SLOT#fw", A_PID, "2026-09-01T15:00:00Z", status="CANCELLED", mins=30)
    # Move into future with only CANCELLED work signup -> succeeds (covers _has_future_work_signup non-ACTIVE skip and no future work).
    assert (
        events_ops.update_show_and_sell(
            _ev_req(
                e_fw,
                {"expectedVersion": 1, "startAt": "2026-11-01T15:00:00Z", "endAt": "2026-11-01T18:00:00Z"},
                method="PATCH",
            )
        ).status_code
        == 200
    )
    # Now ACTIVE signup with actualMinutes > 0 blocks future move.
    _add_slot_signup_direct(e_fw, "SLOT#fw", B_PID, "2026-11-01T15:00:00Z", mins=10)
    with pytest.raises(AppError) as efw1:
        events_ops.update_show_and_sell(
            _ev_req(
                e_fw,
                {"expectedVersion": 2, "startAt": "2026-11-02T15:00:00Z", "endAt": "2026-11-02T18:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(efw1, ErrorCode.CONFLICT, "SIGNUP_WORK_RECORDED")
    # ACTIVE signup with minutes=0 but confirmedAt set blocks future move.
    from src.storage import unit_ledger as ledger_mod

    rows = ledger_mod.query_ledger_prefix(UC_1, f"SIGNUP#{e_fw}#")
    for r in rows:
        if r.get("scoutProfileId") == B_PID:
            r["actualMinutes"] = 0
            r["confirmedAt"] = "2026-11-01T15:05:00Z"
            _ledger().put_item(Item=r)
    with pytest.raises(AppError) as efw2:
        events_ops.update_show_and_sell(
            _ev_req(
                e_fw,
                {"expectedVersion": 2, "startAt": "2026-11-02T15:00:00Z", "endAt": "2026-11-02T18:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(efw2, ErrorCode.CONFLICT, "SIGNUP_WORK_RECORDED")
    # Move within past (new_start <= now) with work minutes -> allowed (clock is 2026-10-10; move to Oct 1 past? start was Nov 1 after prev move -> new_s Nov 3 2025 past).
    with monkeypatch.context() as m:
        m.setattr(common, "now_utc", lambda: datetime(2026, 11, 5, 0, 0, tzinfo=UTC))
        # Set ACTIVE signup mins=0 confirmedAt=None for clean success past move.
        for r in ledger_mod.query_ledger_prefix(UC_1, f"SIGNUP#{e_fw}#"):
            r["actualMinutes"] = 0
            r.pop("confirmedAt", None)
            _ledger().put_item(Item=r)
        r_past = events_ops.update_show_and_sell(
            _ev_req(
                e_fw,
                {"expectedVersion": 2, "startAt": "2026-11-03T15:00:00Z", "endAt": "2026-11-03T18:00:00Z"},
                method="PATCH",
            )
        )
        assert r_past.status_code == 200

    # DST spring-forward nonexistent shifted slot wall time -> 400 INVALID_INPUT.
    e_gap = _create_event(
        start="2026-03-07T07:00:00Z",
        end="2026-03-07T20:00:00Z",
        slots=[_slot_dict("SLOT#gap", "2026-03-07T09:30:00Z", "2026-03-07T10:00:00Z")],
    )["showAndSellId"]
    with pytest.raises(AppError) as egap:
        events_ops.update_show_and_sell(
            _ev_req(
                e_gap,
                {"expectedVersion": 1, "startAt": "2026-03-08T07:00:00Z", "endAt": "2026-03-08T20:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(egap, ErrorCode.INVALID_INPUT)

    # Collapsed fall-back wall window on cross-day shift -> 409 SLOT_WINDOW_COLLAPSED.
    e_col = _create_event(
        start="2026-11-01T06:00:00Z",
        end="2026-11-01T10:00:00Z",
        slots=[_slot_dict("SLOT#col", "2026-11-01T07:30:00Z", "2026-11-01T08:15:00Z")],
    )["showAndSellId"]
    with pytest.raises(AppError) as ecol:
        events_ops.update_show_and_sell(
            _ev_req(
                e_col,
                {"expectedVersion": 1, "startAt": "2026-11-03T14:00:00Z", "endAt": "2026-11-03T20:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(ecol, ErrorCode.CONFLICT, "SLOT_WINDOW_COLLAPSED")

    # Fold-separated UTC slots become wall-overlapping under fold=0 -> 409 SLOT_OVERLAP.
    e_ov = _create_event(
        start="2026-11-01T06:00:00Z",
        end="2026-11-01T10:00:00Z",
        slots=[
            _slot_dict("SLOT#a", "2026-11-01T07:00:00Z", "2026-11-01T07:30:00Z"),
            _slot_dict("SLOT#b", "2026-11-01T08:10:00Z", "2026-11-01T08:40:00Z"),
        ],
    )["showAndSellId"]
    with pytest.raises(AppError) as eov:
        events_ops.update_show_and_sell(
            _ev_req(
                e_ov,
                {"expectedVersion": 1, "startAt": "2026-11-02T07:00:00Z", "endAt": "2026-11-02T20:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(eov, ErrorCode.CONFLICT, "SLOT_OVERLAP")

    # Cross-Unit SCOUT_COMMIT# overlap -> 409 SCOUT_SCHEDULE_CONFLICT on reschedule.
    e_cu = _create_event(
        start="2026-10-10T15:00:00Z",
        end="2026-10-10T18:00:00Z",
        slots=[_slot_dict("SLOT#cu", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z")],
    )["showAndSellId"]
    _add_slot_signup_direct(e_cu, "SLOT#cu", A_PID, "2026-10-10T15:00:00Z")
    # External ACTIVE commit in UNIT_2 at target moved time 2026-10-11T16:00:00Z..17:00:00Z.
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{A_PID}",
            "sk": ledger_scout_sk("2026-10-11T16:00:00Z", "EVENT#ext-other", "SLOT#x"),
            "showAndSellId": "EVENT#ext-other",
            "unitId": UNIT_2,
            "startAt": "2026-10-11T16:00:00Z",
            "endAt": "2026-10-11T17:00:00Z",
            "status": "ACTIVE",
        }
    )
    # Shift only slot time on same event? Use cross-day move +1 day +1h: old slot 15:00-16:00 -> target day 16:00-17:00? Cross-day shifts wall clock so 15:00->15:00 next day; place external commit at 2026-10-11T15:00:00Z..15:30:00Z.
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{A_PID}",
            "sk": ledger_scout_sk("2026-10-11T15:00:00Z", "EVENT#ext-other", "SLOT#x"),
            "showAndSellId": "EVENT#ext-other",
            "unitId": UNIT_2,
            "startAt": "2026-10-11T15:00:00Z",
            "endAt": "2026-10-11T15:30:00Z",
            "status": "ACTIVE",
        }
    )
    with pytest.raises(AppError) as ecu:
        events_ops.update_show_and_sell(
            _ev_req(
                e_cu,
                {"expectedVersion": 1, "startAt": "2026-10-11T15:00:00Z", "endAt": "2026-10-11T18:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(ecu, ErrorCode.CONFLICT, "SCOUT_SCHEDULE_CONFLICT")
    # External CANCELLED commit or same-event commit does not block.
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{A_PID}",
            "sk": ledger_scout_sk("2026-10-11T15:00:00Z", "EVENT#ext-other", "SLOT#x"),
            "showAndSellId": "EVENT#ext-other",
            "unitId": UNIT_2,
            "startAt": "2026-10-11T15:00:00Z",
            "endAt": "2026-10-11T15:30:00Z",
            "status": "CANCELLED",
        }
    )
    assert (
        events_ops.update_show_and_sell(
            _ev_req(
                e_cu,
                {"expectedVersion": 1, "startAt": "2026-10-11T15:00:00Z", "endAt": "2026-10-11T18:00:00Z"},
                method="PATCH",
            )
        ).status_code
        == 200
    )


def test_reschedule_sweep_line_allocation_guard_and_no_bal_branch() -> None:
    _seed_base()
    _seed_stock(UC_1, CARAMEL, 10)
    ev1 = _create_event(products=[CARAMEL], start="2026-10-10T15:00:00Z", end="2026-10-10T18:00:00Z")
    e1 = ev1["showAndSellId"]
    ev2 = _create_event(products=[CARAMEL], start="2026-10-11T15:00:00Z", end="2026-10-11T18:00:00Z")
    e2 = ev2["showAndSellId"]
    _set_alloc_raw(UC_1, CARAMEL, e1, 6, 0, 0, "OPEN", start="2026-10-10T15:00:00Z", end="2026-10-10T18:00:00Z")
    _set_alloc_raw(UC_1, CARAMEL, e2, 6, 0, 0, "OPEN", start="2026-10-11T15:00:00Z", end="2026-10-11T18:00:00Z")
    # Another non-OPEN alloc on other event + alloc missing productId to cover comprehension filters.
    _set_alloc_raw(UC_1, BUTTER, e2, 9, 0, 0, "RELEASED", start="2026-10-11T15:00:00Z", end="2026-10-11T18:00:00Z")
    _ledger().put_item(Item={"pk": UC_1, "sk": "ALLOC#no-pid", "status": "OPEN", "remainingQty": 100})

    # Move E1 to Oct 11 same window -> overlaps E2 OPEN alloc 6 + 6 = 12 > 10 sellable -> 409 CONCURRENT_OVER_ASSIGNMENT.
    with pytest.raises(AppError) as esw:
        events_ops.update_show_and_sell(
            _ev_req(
                e1,
                {"expectedVersion": 1, "startAt": "2026-10-11T15:00:00Z", "endAt": "2026-10-11T18:00:00Z"},
                method="PATCH",
            )
        )
    _expect_error(esw, ErrorCode.CONFLICT, "CONCURRENT_OVER_ASSIGNMENT")

    # Move E2 out to non-overlapping later window on Oct 11 (20:00Z-22:00Z) -> sequential ok, then E1 moves fine.
    assert (
        events_ops.update_show_and_sell(
            _ev_req(
                e2,
                {"expectedVersion": 1, "startAt": "2026-10-11T20:00:00Z", "endAt": "2026-10-11T22:00:00Z"},
                method="PATCH",
            )
        ).status_code
        == 200
    )
    assert (
        events_ops.update_show_and_sell(
            _ev_req(
                e1,
                {"expectedVersion": 1, "startAt": "2026-10-11T15:00:00Z", "endAt": "2026-10-11T18:00:00Z"},
                method="PATCH",
            )
        ).status_code
        == 200
    )

    # OPEN alloc with remainingQty=0 on product without BAL row -> bal_item is None branch in _append_reschedule_alloc_writes.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"ALLOC#PRODUCT#nobal#{e1}",
            "productId": "PRODUCT#nobal",
            "showAndSellId": e1,
            "status": "OPEN",
            "allocatedQty": 0,
            "remainingQty": 0,
            "soldQty": 0,
            "releasedQty": 0,
            "startAt": "2026-10-11T15:00:00Z",
            "endAt": "2026-10-11T18:00:00Z",
            "version": 1,
        }
    )
    r_nb = events_ops.update_show_and_sell(
        _ev_req(
            e1,
            {"expectedVersion": 2, "startAt": "2026-10-11T15:30:00Z", "endAt": "2026-10-11T18:30:00Z"},
            method="PATCH",
        )
    )
    assert r_nb.status_code == 200


def _mov_rows(uc_pk: str, eid: str) -> list[dict[str, Any]]:
    from src.storage import unit_ledger as ledger_mod

    return [r for r in ledger_mod.query_ledger_prefix(uc_pk, "MOV#") if r.get("showAndSellId") == eid]


def test_cancel_unlocked_variants_cascade_and_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _set_now(monkeypatch, "2026-10-10T16:00:00Z")
    # SCHEDULED event after startAt passed (eff ACTIVE) -> still cancellable; no reason -> cancellationReason omitted.
    ev = _create_event(
        products=[CARAMEL],
        slots=[_slot_dict("SLOT#s1", "2026-10-10T15:00:00Z", "2026-10-10T17:00:00Z")],
        extra={"roundingDraftByProfileId": {"PROFILE#a": 25}},
    )
    eid = ev["showAndSellId"]
    _seed_stock(UC_1, CARAMEL, 20)
    signups_ops.create_slot_signup(_ev_req(eid, {"profileId": A_PID}, extra={"slotId": "SLOT#s1"}))
    signups_ops.create_slot_signup(_ev_req(eid, {"profileId": B_PID}, extra={"slotId": "SLOT#s1"}))
    signups_ops.confirm_signup_work(
        _ev_req(eid, {"actualMinutes": 45}, method="PUT", extra={"slotId": "SLOT#s1", "profileId": A_PID})
    )
    # Re-signup row for C has non-ACTIVE status (CANCELLED) to skip in active_signups loop.
    _add_slot_signup_direct(eid, "SLOT#s1", C_PID, "2026-10-10T15:00:00Z", status="CANCELLED", mins=15)
    # Also a SIGNUP# row with no profile id to cover signup_profile_id falsy branch in _signup_pids.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SIGNUP#{eid}#SLOT#s1#no-pid",
            "showAndSellId": eid,
            "slotId": "SLOT#s1",
            "status": "ACTIVE",
            "actualMinutes": 5,
            "version": 1,
        }
    )
    _set_alloc_raw(UC_1, CARAMEL, eid, 5, 0, 0, "OPEN")
    _set_alloc_raw(UC_1, BUTTER, eid, 3, 0, 0, "OPEN", rem_override=0)
    _set_alloc_raw(UC_1, CHOC, eid, 2, 0, 2, "RELEASED")
    # Other-event commit on A's SCOUT partition must survive.
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{A_PID}",
            "sk": ledger_scout_sk("2026-10-10T15:00:00Z", "EVENT#other-ev", "SLOT#z"),
            "showAndSellId": "EVENT#other-ev",
            "slotId": "SLOT#z",
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T16:00:00Z",
            "status": "ACTIVE",
        }
    )
    guard_before = _ledger_item(f"SCOUT_COMMIT#{A_PID}", "GUARD")["version"]
    # Set event activeCount consistent with 4 active signups? Cancel resets slots activeCount anyway.
    _set_ev(eid, roundingDraftByProfileId={"PROFILE#a": 25})

    # Cancel with omitted expectedVersion? Cancel requires expectedVersion -> omit -> 400.
    with pytest.raises(AppError) as e_no_v:
        events_ops.cancel_show_and_sell(_ev_req(eid, {}, method="POST"))
    _expect_error(e_no_v, ErrorCode.INVALID_INPUT)

    # Version mismatch checked before status -> 409 VERSION_MISMATCH.
    _set_ev(eid, status="SCHEDULED")
    with pytest.raises(AppError) as e_vm:
        events_ops.cancel_show_and_sell(_ev_req(eid, {"expectedVersion": 999}, method="POST"))
    _expect_error(e_vm, ErrorCode.CONFLICT, "VERSION_MISMATCH")

    cur_ver = _ev_item(eid)["version"]
    r = events_ops.cancel_show_and_sell(
        _ev_req(eid, {"expectedVersion": cur_ver, "idempotencyKey": "cancel-idem-1"}, method="POST")
    )
    assert r.status_code == 200
    body = _payload(r)
    assert body["event"]["status"] == "CANCELLED" and "cancellationReason" not in body["event"]
    assert (
        body["event"]["roundingDraftByProfileId"] == {}
        and body["releasedAllocations"] == 2
        and body["cancelledSignups"] == 3
    )
    # Idempotency replay returns identical result without re-checking status.
    r_rep = events_ops.cancel_show_and_sell(
        _ev_req(eid, {"expectedVersion": cur_ver, "idempotencyKey": "cancel-idem-1"}, method="POST")
    )
    assert _payload(r_rep) == body

    # DB cascade checks.
    al1 = _ledger_item(UC_1, f"ALLOC#{CARAMEL}#{eid}")
    assert al1["status"] == "RELEASED" and al1["remainingQty"] == 0 and al1["releasedQty"] == 5
    al2 = _ledger_item(UC_1, f"ALLOC#{BUTTER}#{eid}")
    assert al2["status"] == "RELEASED" and al2["remainingQty"] == 0
    al3 = _ledger_item(UC_1, f"ALLOC#{CHOC}#{eid}")
    assert al3["status"] == "RELEASED"
    movs = _mov_rows(UC_1, eid)
    rel_movs = [m for m in movs if m["movementType"] == "EVENT_RELEASE"]
    assert len(rel_movs) == 1 and rel_movs[0]["quantityDelta"] == -5 and rel_movs[0]["reason"] == "Event cancelled"
    # COMMIT# deleted for A and B for this event, but other event COMMIT# survives.
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", ledger_scout_sk("2026-10-10T15:00:00Z", eid, "SLOT#s1")) is None
    assert _ledger_item(f"SCOUT_COMMIT#{B_PID}", ledger_scout_sk("2026-10-10T15:00:00Z", eid, "SLOT#s1")) is None
    assert (
        _ledger_item(f"SCOUT_COMMIT#{A_PID}", ledger_scout_sk("2026-10-10T15:00:00Z", "EVENT#other-ev", "SLOT#z"))
        is not None
    )
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", "GUARD")["version"] == guard_before + 1
    # SIGNUP# A reset fields.
    sa = _ledger_item(UC_1, f"SIGNUP#{eid}#SLOT#s1#{A_PID}")
    assert (
        sa["status"] == "CANCELLED"
        and sa["actualMinutes"] == 0
        and sa["confirmedAt"] is None
        and sa["confirmedByAccountId"] is None
    )
    assert all(s["activeCount"] == 0 for s in _ev_item(eid)["slots"])

    # REOPENED / ACTIVE / ENDED / blank reason with reason string tests + guards.
    for st in ("ACTIVE", "ENDED", "REOPENED"):
        e_x = _create_event()["showAndSellId"]
        _set_ev(e_x, status=st)
        rr = events_ops.cancel_show_and_sell(_ev_req(e_x, {"expectedVersion": 1, "reason": "   "}, method="POST"))
        assert rr.status_code == 200 and "cancellationReason" not in _payload(rr)["event"]

    # FINALIZED and CANCELLED terminal statuses -> 409.
    for st in ("FINALIZED", "CANCELLED"):
        e_t = _create_event()["showAndSellId"]
        _set_ev(e_t, status=st)
        with pytest.raises(AppError) as e_tg:
            events_ops.cancel_show_and_sell(_ev_req(e_t, {"expectedVersion": 1}, method="POST"))
        _expect_error(e_tg, ErrorCode.CONFLICT, "EVENT_NOT_CANCELLABLE")

    # Reason too long -> 400.
    e_long = _create_event()["showAndSellId"]
    with pytest.raises(AppError) as e_rl:
        events_ops.cancel_show_and_sell(_ev_req(e_long, {"expectedVersion": 1, "reason": "x" * 501}, method="POST"))
    _expect_error(e_rl, ErrorCode.INVALID_INPUT)

    # Financial guards: active sale, OPEN we-owe, net return variance nonzero; and cancelling prior return variance across two FINAL# rows.
    e_fin = _create_event()["showAndSellId"]
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{e_fin}#SALE#act",
            "saleId": "SALE#act",
            "showAndSellId": e_fin,
            "unitCampaignId": UC_1,
            "saleAt": "t",
            "lineItems": [],
        }
    )
    with pytest.raises(AppError) as e_fs:
        events_ops.cancel_show_and_sell(_ev_req(e_fin, {"expectedVersion": 1}, method="POST"))
    _expect_error(e_fs, ErrorCode.CONFLICT, "ACTIVE_SALES_EXIST")

    e_fow = _create_event()["showAndSellId"]
    _ledger().put_item(Item={"pk": UC_1, "sk": "WE_OWE#cancel-open", "showAndSellId": e_fow, "status": "OPEN"})
    with pytest.raises(AppError) as e_fo:
        events_ops.cancel_show_and_sell(_ev_req(e_fow, {"expectedVersion": 1}, method="POST"))
    _expect_error(e_fo, ErrorCode.CONFLICT, "OPEN_WE_OWE_EXIST")

    e_var = _create_event()["showAndSellId"]
    from src.storage import unit_ledger as ledger_mod

    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": ledger_mod.finalization_sk(e_var, 1),
            "returnLines": [{"productId": CARAMEL, "actualReturnQty": 5, "expectedReturnQty": 4}],
        }
    )
    with pytest.raises(AppError) as e_v1:
        events_ops.cancel_show_and_sell(_ev_req(e_var, {"expectedVersion": 1}, method="POST"))
    _expect_error(e_v1, ErrorCode.CONFLICT, "RETURN_VARIANCE_NONZERO")
    # Add offsetting return variance in second snapshot -> net zero passes, and valid reason stored on MOV# and event.
    _set_alloc_raw(UC_1, BUTTER, e_var, 2, 0, 0, "OPEN")
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": ledger_mod.finalization_sk(e_var, 2),
            "returnLines": [{"productId": CARAMEL, "actualReturnQty": 3, "expectedReturnQty": 4}],
        }
    )
    r_ok = events_ops.cancel_show_and_sell(
        _ev_req(e_var, {"expectedVersion": 1, "reason": "Storm warning"}, method="POST")
    )
    assert _payload(r_ok)["event"]["cancellationReason"] == "Storm warning"
    assert any(m["movementType"] == "EVENT_RELEASE" and m["reason"] == "Storm warning" for m in _mov_rows(UC_1, e_var))


def test_upsert_and_delete_slot_handlers(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _set_now(monkeypatch, "2026-10-10T16:00:00Z")
    # Event Oct 10 local 09:00-12:00 (15:00Z-18:00Z).
    ev = _create_event(slots=[_slot_dict("SLOT#s1", "2026-10-10T15:00:00Z", "2026-10-10T17:00:00Z", label="Morning")])
    eid = ev["showAndSellId"]

    # Upsert new slot via local startTime/endTime (defaults label None, cap 2, generated slotId).
    r_new = events_ops.upsert_show_and_sell_slot(_ev_req(eid, {"startTime": "09:00", "endTime": "10:00"}))
    assert r_new.status_code == 200
    b_new = _payload(r_new)
    sid_new = b_new["slotId"]
    assert sid_new.startswith("SLOT#") and b_new["slot"]["label"] is None and b_new["slot"]["capacity"] == 2
    assert b_new["slot"]["startAt"] == "2026-10-10T15:00:00Z" and b_new["slot"]["endAt"] == "2026-10-10T16:00:00Z"
    assert b_new["event"]["version"] == 2

    # Label-only update on existing slot by unprefixed slotId (window omitted -> keeps existing).
    r_lbl = events_ops.upsert_show_and_sell_slot(
        _ev_req(eid, {"slotId": sid_new, "label": "Early", "capacity": 5, "expectedVersion": 2})
    )
    b_lbl = _payload(r_lbl)
    assert (
        b_lbl["slot"]["label"] == "Early"
        and b_lbl["slot"]["capacity"] == 5
        and b_lbl["slot"]["startAt"] == "2026-10-10T15:00:00Z"
    )

    # Blank slotId "" creates new slot with label; explicit label on existing; ISO startAt/endAt with idempotencyKey + replay.
    body_iso = {
        "slotId": "   ",
        "label": "BlankIdNew",
        "startAt": "2026-10-10T16:00:00Z",
        "endAt": "2026-10-10T16:30:00Z",
        "idempotencyKey": "up-slot-k1",
    }
    r_i1 = events_ops.upsert_show_and_sell_slot(_ev_req(eid, body_iso))
    r_i2 = events_ops.upsert_show_and_sell_slot(_ev_req(eid, body_iso))
    assert _payload(r_i1) == _payload(r_i2) and _ev_item(eid)["version"] == 4

    # Local window with explicit eventDate & explicit unitTimezone=UTC.
    r_utc = events_ops.upsert_show_and_sell_slot(
        _ev_req(eid, {"eventDate": "2026-10-10", "startTime": "16:30", "endTime": "17:00", "unitTimezone": "UTC"})
    )
    assert _payload(r_utc)["slot"]["startAt"] == "2026-10-10T16:30:00Z"
    with pytest.raises(AppError) as e_bad_tz:
        events_ops.upsert_show_and_sell_slot(
            _ev_req(eid, {"startTime": "16:30", "endTime": "17:00", "unitTimezone": "Bad/Zone"})
        )
    _expect_error(e_bad_tz, ErrorCode.INVALID_INPUT)

    # New slot with no window -> 400; non-str slotId -> 400; bad expectedVersion string -> 400; stale expectedVersion -> 409.
    for bad_b, code in (
        ({"label": "NoWindow"}, ErrorCode.INVALID_INPUT),
        ({"slotId": 123, "startAt": "2026-10-10T16:00:00Z", "endAt": "2026-10-10T17:00:00Z"}, ErrorCode.INVALID_INPUT),
        (
            {"startAt": "2026-10-10T16:00:00Z", "endAt": "2026-10-10T17:00:00Z", "expectedVersion": "xyz"},
            ErrorCode.INVALID_INPUT,
        ),
        (
            {"startAt": "2026-10-10T16:00:00Z", "endAt": "2026-10-10T17:00:00Z", "expectedVersion": -1},
            ErrorCode.INVALID_INPUT,
        ),
        (
            {"startAt": "2026-10-10T16:00:00Z", "endAt": "2026-10-10T17:00:00Z", "expectedVersion": 999},
            ErrorCode.CONFLICT,
        ),
        ({"startAt": "2026-10-10T14:00:00Z", "endAt": "2026-10-10T15:00:00Z"}, ErrorCode.INVALID_INPUT),
    ):
        with pytest.raises(AppError) as e_b:
            events_ops.upsert_show_and_sell_slot(_ev_req(eid, bad_b))
        _expect_error(e_b, code)

    # Signups & duration floor & capacity floor.
    ev2 = _create_event(
        slots=[
            _slot_dict("SLOT#a", "2026-10-10T15:00:00Z", "2026-10-10T17:00:00Z", cap=3),
            _slot_dict("SLOT#b", "2026-10-10T17:00:00Z", "2026-10-10T18:00:00Z", cap=3),
        ]
    )
    eid2 = ev2["showAndSellId"]
    signups_ops.create_slot_signup(_ev_req(eid2, {"profileId": A_PID}, extra={"slotId": "SLOT#a"}))
    # Give A actualMinutes=90 on 2h slot.
    signups_ops.confirm_signup_work(
        _ev_req(eid2, {"actualMinutes": 90}, method="PUT", extra={"slotId": "SLOT#a", "profileId": A_PID})
    )
    # CANCELLED signup with huge actualMinutes on SLOT#b does not constrain its duration.
    _add_slot_signup_direct(eid2, "SLOT#b", B_PID, "2026-10-10T17:00:00Z", status="CANCELLED", mins=999)
    with pytest.raises(AppError) as e_shrink:
        events_ops.upsert_show_and_sell_slot(
            _ev_req(eid2, {"slotId": "SLOT#a", "startAt": "2026-10-10T15:00:00Z", "endAt": "2026-10-10T16:00:00Z"})
        )
    _expect_error(e_shrink, ErrorCode.CONFLICT, "SLOT_DURATION_BELOW_ACTUAL_MINUTES")
    with pytest.raises(AppError) as e_cap:
        events_ops.upsert_show_and_sell_slot(_ev_req(eid2, {"slotId": "SLOT#a", "capacity": 0}))
    _expect_error(e_cap, ErrorCode.INVALID_INPUT)
    # Capacity below activeCount (1 active signup, capacity must be >=1 -> capacity 1 ok, 0 fails).
    r_eq_dur = events_ops.upsert_show_and_sell_slot(
        _ev_req(eid2, {"slotId": "SLOT#a", "endAt": "2026-10-10T16:30:00Z", "startAt": "2026-10-10T15:00:00Z"})
    )
    assert r_eq_dur.status_code == 200
    # EndAt changed only above -> COMMIT# row endAt updated in place at same startAt SK.
    sk_commit_a = ledger_scout_sk("2026-10-10T15:00:00Z", eid2, "SLOT#a")
    ca = _ledger_item(f"SCOUT_COMMIT#{A_PID}", sk_commit_a)
    assert ca is not None and ca["endAt"] == "2026-10-10T16:30:00Z"

    # Shift startAt too -> stale COMMIT# deleted and new SK put (A on SLOT#a).
    r_shift_start = events_ops.upsert_show_and_sell_slot(
        _ev_req(eid2, {"slotId": "SLOT#a", "startAt": "2026-10-10T15:15:00Z", "endAt": "2026-10-10T16:45:00Z"})
    )
    assert r_shift_start.status_code == 200
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", sk_commit_a) is None
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", ledger_scout_sk("2026-10-10T15:15:00Z", eid2, "SLOT#a")) is not None

    # Unprefixed slotId in signup row for _assert_slot_duration_floor strip_prefix branch (direct helper call).
    with pytest.raises(AppError) as e_unp:
        events_ops._assert_slot_duration_floor(
            [ss.SlotSpec("SLOT#s9", None, "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z", 2)],
            [{"status": "ACTIVE", "slotId": "s9", "actualMinutes": 61}],
        )
    _expect_error(e_unp, ErrorCode.CONFLICT, "SLOT_DURATION_BELOW_ACTUAL_MINUTES")

    # Intra-scout overlap with sibling slot on upsert: A also holds SLOT#b (17:00-18:00), move A's SLOT#a to 16:00-17:30 overlapping SLOT#b.
    signups_ops.create_slot_signup(_ev_req(eid2, {"profileId": A_PID}, extra={"slotId": "SLOT#b"}))
    with pytest.raises(AppError) as e_sib:
        events_ops.upsert_show_and_sell_slot(
            _ev_req(eid2, {"slotId": "SLOT#a", "startAt": "2026-10-10T15:30:00Z", "endAt": "2026-10-10T17:30:00Z"})
        )
    _expect_error(e_sib, ErrorCode.CONFLICT, "SCOUT_SCHEDULE_CONFLICT")

    # > 20 slots -> 400.
    ev_many = _create_event(
        slots=[_slot_dict(f"SLOT#m{i}", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z") for i in range(20)]
    )
    with pytest.raises(AppError) as e_max:
        events_ops.upsert_show_and_sell_slot(
            _ev_req(ev_many["showAndSellId"], {"startTime": "11:00", "endTime": "11:30"})
        )
    _expect_error(e_max, ErrorCode.INVALID_INPUT)

    # Status gates: REOPENED & ACTIVE & ENDED allowed; FINALIZED & CANCELLED -> 409.
    for st in ("ACTIVE", "REOPENED"):
        e_s = _create_event()["showAndSellId"]
        _set_ev(e_s, status=st)
        assert (
            events_ops.upsert_show_and_sell_slot(_ev_req(e_s, {"startTime": "10:00", "endTime": "10:30"})).status_code
            == 200
        )
    for st in ("FINALIZED", "CANCELLED"):
        e_f = _create_event()["showAndSellId"]
        _set_ev(e_f, status=st)
        with pytest.raises(AppError) as e_fs:
            events_ops.upsert_show_and_sell_slot(_ev_req(e_f, {"startTime": "10:00", "endTime": "10:30"}))
        _expect_error(e_fs, ErrorCode.CONFLICT, "EVENT_STATUS_DISALLOWS_SLOTS")

    # DELETE slot: happy via body expectedVersion, happy via query param expectedVersion & None json body, 409 with active signup, 404 missing, 400 bad query ver, 409 version mismatch, idem replay.
    with pytest.raises(AppError) as e_d1:
        events_ops.delete_show_and_sell_slot(
            _ev_req(eid2, {"expectedVersion": _ev_item(eid2)["version"]}, method="DELETE", extra={"slotId": "SLOT#s1"})
        )
    _expect_error(e_d1, ErrorCode.NOT_FOUND)
    # Delete SLOT#s1 on eid (first event has SLOT#s1).
    v_cur = _ev_item(eid)["version"]
    r_dok = events_ops.delete_show_and_sell_slot(
        _ev_req(eid, None, method="DELETE", extra={"slotId": "SLOT#s1"}, query={"expectedVersion": str(v_cur)})
    )
    assert r_dok.status_code == 200 and "SLOT#s1" not in [s["slotId"] for s in _payload(r_dok)["event"]["slots"]]

    # Delete with non-dict json_body and no expectedVersion -> defaults current version.
    r_dnon = events_ops.delete_show_and_sell_slot(
        _ev_req(eid, [1, 2], method="DELETE", extra={"slotId": sid_new}, query={"expectedVersion": "  "})
    )
    assert r_dnon.status_code == 200

    # Delete slot with CANCELLED signup only and activeCount=0 -> allowed.
    ev_del = _create_event(
        slots=[
            _slot_dict("SLOT#cs", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z"),
            _slot_dict("SLOT#as", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z", cap=2),
        ]
    )
    eid_del = ev_del["showAndSellId"]
    _add_slot_signup_direct(eid_del, "SLOT#cs", A_PID, "2026-10-10T15:00:00Z", status="CANCELLED")
    assert (
        events_ops.delete_show_and_sell_slot(
            _ev_req(
                eid_del,
                {"expectedVersion": 1, "idempotencyKey": "del-k1"},
                method="DELETE",
                extra={"slotId": "SLOT#cs"},
            )
        ).status_code
        == 200
    )
    # Replay delete with same idem key & body (slot already gone -> replay before slot lookup? slot lookup is after replay -> 200).
    r_drep = events_ops.delete_show_and_sell_slot(
        _ev_req(
            eid_del, {"expectedVersion": 1, "idempotencyKey": "del-k1"}, method="DELETE", extra={"slotId": "SLOT#cs"}
        )
    )
    assert r_drep.status_code == 200

    # Active signup -> 409; activeCount>0 with no ACTIVE signup -> 409.
    signups_ops.create_slot_signup(_ev_req(eid_del, {"profileId": B_PID}, extra={"slotId": "SLOT#as"}))
    with pytest.raises(AppError) as e_da:
        events_ops.delete_show_and_sell_slot(_ev_req(eid_del, {}, method="DELETE", extra={"slotId": "SLOT#as"}))
    _expect_error(e_da, ErrorCode.CONFLICT, "SLOT_HAS_ACTIVE_SIGNUPS")
    ev_ac = _create_event(slots=[_slot_dict("SLOT#cnt", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z")])
    eid_ac = ev_ac["showAndSellId"]
    it_ac = _ev_item(eid_ac)
    it_ac["slots"][0]["activeCount"] = 2
    _ledger().put_item(Item=it_ac)
    with pytest.raises(AppError) as e_dac:
        events_ops.delete_show_and_sell_slot(_ev_req(eid_ac, {}, method="DELETE", extra={"slotId": "SLOT#cnt"}))
    _expect_error(e_dac, ErrorCode.CONFLICT, "SLOT_HAS_ACTIVE_SIGNUPS")

    for extra_p, q, code in (
        ({"slotId": "SLOT#nope"}, {}, ErrorCode.NOT_FOUND),
        ({"slotId": "bad/id"}, {}, ErrorCode.NOT_FOUND),
        ({"slotId": "SLOT#as"}, {"expectedVersion": "bad-int"}, ErrorCode.INVALID_INPUT),
        ({"slotId": "SLOT#as"}, {"expectedVersion": "-1"}, ErrorCode.INVALID_INPUT),
        ({"slotId": "SLOT#as"}, {"expectedVersion": "999"}, ErrorCode.CONFLICT),
    ):
        with pytest.raises(AppError) as e_dx:
            events_ops.delete_show_and_sell_slot(_ev_req(eid_del, None, method="DELETE", extra=extra_p, query=q))
        _expect_error(e_dx, code)
    # FINALIZED gate on delete.
    _set_ev(eid_del, status="FINALIZED")
    with pytest.raises(AppError) as e_df:
        events_ops.delete_show_and_sell_slot(_ev_req(eid_del, {}, method="DELETE", extra={"slotId": "SLOT#as"}))
    _expect_error(e_df, ErrorCode.CONFLICT, "EVENT_STATUS_DISALLOWS_SLOTS")


def test_bulk_generate_and_bulk_replace_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    ev = _create_event()
    eid = ev["showAndSellId"]
    # Defaults window (event start/end local 09:00-12:00), duration 60, cap default 2, remainder SKIP -> 3 slots.
    r1 = events_ops.bulk_generate_show_and_sell_slots(_ev_req(eid, {"durationMinutes": 60}))
    b1 = _payload(r1)
    assert b1["generatedCount"] == 3 and b1["event"]["version"] == 2 and len(b1["event"]["slots"]) == 3
    assert (
        b1["generatedSlots"][0]["startAt"] == "2026-10-10T15:00:00Z"
        and b1["generatedSlots"][0]["capacity"] == 2
        and b1["generatedSlots"][0]["label"] is None
    )

    # Custom window + SHORT_FINAL + explicit capacity.
    r2 = events_ops.bulk_generate_show_and_sell_slots(
        _ev_req(
            eid,
            {
                "windowStartTime": "09:15",
                "windowEndTime": "11:00",
                "durationMinutes": 45,
                "remainderMode": "SHORT_FINAL",
                "capacity": 4,
                "expectedVersion": 2,
            },
        )
    )
    assert _payload(r2)["generatedCount"] == 3

    # startTime/endTime alias + blank windowStartTime falling back to default.
    r3 = events_ops.bulk_generate_show_and_sell_slots(
        _ev_req(eid, {"windowStartTime": "", "startTime": "09:00", "endTime": "09:30", "durationMinutes": 30})
    )
    assert (
        _payload(r3)["generatedCount"] == 1
    )  # 09:00-09:30 not overlapping existing exact windows (existing had 09:00-10:00 so distinct window key!)

    # 0 generated -> 409 NO_SLOTS_GENERATED (duplicate windows deduped to 0 while total <= 20).
    ev_dup = _create_event(
        slots=[
            _slot_dict("SLOT#d1", "2026-10-10T15:00:00Z", "2026-10-10T15:30:00Z"),
            _slot_dict("SLOT#d2", "2026-10-10T15:30:00Z", "2026-10-10T16:00:00Z"),
        ]
    )
    with pytest.raises(AppError) as e_dup:
        events_ops.bulk_generate_show_and_sell_slots(
            _ev_req(
                ev_dup["showAndSellId"], {"windowStartTime": "09:00", "windowEndTime": "10:00", "durationMinutes": 30}
            )
        )
    _expect_error(e_dup, ErrorCode.CONFLICT, "NO_SLOTS_GENERATED")

    # > 20 total -> 400 INVALID_INPUT from domain.
    ev_full = _create_event(
        slots=[_slot_dict(f"SLOT#x{i}", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z") for i in range(18)]
    )
    with pytest.raises(AppError) as e_over:
        events_ops.bulk_generate_show_and_sell_slots(
            _ev_req(
                ev_full["showAndSellId"], {"windowStartTime": "10:00", "windowEndTime": "12:00", "durationMinutes": 30}
            )
        )
    _expect_error(e_over, ErrorCode.INVALID_INPUT)

    # Domain validation errors -> 400: missing duration, tiny duration, bool duration, bad remainder, cap 0, cap 101, window outside event, window end<=start, bad unitTimezone, non-HH:MM window.
    for bad_b in (
        {},
        {"durationMinutes": 2},
        {"durationMinutes": True},
        {"durationMinutes": 30, "remainderMode": "DROP"},
        {"durationMinutes": 30, "capacity": 0},
        {"durationMinutes": 30, "capacity": 101},
        {"durationMinutes": 30, "windowStartTime": "08:00", "windowEndTime": "09:00"},
        {"durationMinutes": 30, "windowStartTime": "10:00", "windowEndTime": "09:00"},
        {"durationMinutes": 30, "unitTimezone": "Bad/TZ"},
        {"durationMinutes": 30, "windowStartTime": "9am"},
    ):
        with pytest.raises(AppError) as e_bv:
            events_ops.bulk_generate_show_and_sell_slots(_ev_req(eid, bad_b))
        _expect_error(e_bv, ErrorCode.INVALID_INPUT)

    # Spring-forward nonexistent bulk window -> 400.
    # Domain checks bulk window within event window: 2026-03-08 02:00 not on event date (Mar 7 local) -> windowEndTime after -> could fail bounds or DST; test direct domain on Mar 8 event:
    ev_sf8 = _create_event(start="2026-03-08T07:00:00Z", end="2026-03-08T20:00:00Z")
    with pytest.raises(AppError) as e_sf8:
        events_ops.bulk_generate_show_and_sell_slots(
            _ev_req(
                ev_sf8["showAndSellId"], {"windowStartTime": "02:00", "windowEndTime": "04:00", "durationMinutes": 30}
            )
        )
    _expect_error(e_sf8, ErrorCode.INVALID_INPUT)

    # Idempotency replay + version mismatch + FINALIZED status -> 409.
    body_id = {"durationMinutes": 30, "idempotencyKey": "bulk-k1"}
    r_b1 = events_ops.bulk_generate_show_and_sell_slots(_ev_req(eid, body_id))
    r_b2 = events_ops.bulk_generate_show_and_sell_slots(_ev_req(eid, body_id))
    assert _payload(r_b1) == _payload(r_b2)
    with pytest.raises(AppError) as e_bvm:
        events_ops.bulk_generate_show_and_sell_slots(_ev_req(eid, {"durationMinutes": 30, "expectedVersion": 999}))
    _expect_error(e_bvm, ErrorCode.CONFLICT, "VERSION_MISMATCH")
    _set_ev(eid, status="CANCELLED")
    with pytest.raises(AppError) as e_bc:
        events_ops.bulk_generate_show_and_sell_slots(_ev_req(eid, {"durationMinutes": 30}))
    _expect_error(e_bc, ErrorCode.CONFLICT, "EVENT_STATUS_DISALLOWS_SLOTS")

    # Bulk replace update_show_and_sell_slots across unlocked statuses, label-only, multi-scout shift, slot omitted -> [], duration floor, active signup delete refusal, replay.
    _set_now(monkeypatch, "2026-10-10T10:00:00Z")
    ev_u = _create_event(
        slots=[
            _slot_dict("SLOT#u1", "2026-10-10T15:00:00Z", "2026-10-10T15:30:00Z"),
            _slot_dict("SLOT#u2", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z"),
            _slot_dict("SLOT#u3", "2026-10-10T17:00:00Z", "2026-10-10T17:30:00Z"),
        ]
    )
    eid_u = ev_u["showAndSellId"]
    signups_ops.create_slot_signup(_ev_req(eid_u, {"profileId": A_PID}, extra={"slotId": "SLOT#u1"}))
    signups_ops.create_slot_signup(_ev_req(eid_u, {"profileId": A_PID}, extra={"slotId": "SLOT#u2"}))
    signups_ops.create_slot_signup(_ev_req(eid_u, {"profileId": B_PID}, extra={"slotId": "SLOT#u3"}))
    # A holds u1 (shifting) and u2 (unchanged); B holds u3 (unchanged only -> _scout_shift_entries if shifted False branch).
    slots_now = _ev_item(eid_u)["slots"]
    new_list = [dict(s) for s in slots_now]
    new_list[0]["startAt"] = "2026-10-10T15:15:00Z"
    new_list[0]["endAt"] = "2026-10-10T15:45:00Z"
    new_list[1]["label"] = "Relabeled U2"
    r_rep_ok = events_ops.update_show_and_sell_slots(
        _ev_req(eid_u, {"expectedVersion": 4, "slots": new_list, "idempotencyKey": "rep-k1"}, method="PUT")
    )
    assert r_rep_ok.status_code == 200 and _payload(r_rep_ok)["event"]["version"] == 5
    # A's u1 commit moved, u2 commit unchanged at original SK.
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", ledger_scout_sk("2026-10-10T15:15:00Z", eid_u, "SLOT#u1")) is not None
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", ledger_scout_sk("2026-10-10T15:00:00Z", eid_u, "SLOT#u1")) is None
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", ledger_scout_sk("2026-10-10T16:00:00Z", eid_u, "SLOT#u2")) is not None
    # Replay -> same response version 5.
    r_rep2 = events_ops.update_show_and_sell_slots(
        _ev_req(eid_u, {"expectedVersion": 4, "slots": new_list, "idempotencyKey": "rep-k1"}, method="PUT")
    )
    assert _payload(r_rep2)["event"]["version"] == 5

    # Label-only bulk update with no time changes -> changed empty -> no shift plans.
    lbl_only = [{**s, "label": "L"} for s in _ev_item(eid_u)["slots"]]
    assert (
        events_ops.update_show_and_sell_slots(
            _ev_req(eid_u, {"expectedVersion": 5, "slots": lbl_only}, method="PUT")
        ).status_code
        == 200
    )

    # Remove active slot -> 409 SLOT_HAS_ACTIVE_SIGNUPS.
    with pytest.raises(AppError) as e_rm:
        events_ops.update_show_and_sell_slots(_ev_req(eid_u, {"expectedVersion": 6, "slots": []}, method="PUT"))
    _expect_error(e_rm, ErrorCode.CONFLICT, "SLOT_HAS_ACTIVE_SIGNUPS")

    # Unlocked status check: REOPENED allowed, FINALIZED 409, invalid slots non-list 400, omitted slots with empty event -> 200 [].
    e_act = _create_event()["showAndSellId"]
    _set_ev(e_act, status="ACTIVE")
    assert (
        events_ops.update_show_and_sell_slots(_ev_req(e_act, {"expectedVersion": 1}, method="PUT")).status_code == 200
    )
    _set_ev(e_act, status="FINALIZED")
    with pytest.raises(AppError) as e_uf:
        events_ops.update_show_and_sell_slots(_ev_req(e_act, {"expectedVersion": 2, "slots": []}, method="PUT"))
    _expect_error(e_uf, ErrorCode.CONFLICT, "EVENT_STATUS_DISALLOWS_SLOTS")
    with pytest.raises(AppError) as e_ub:
        events_ops.update_show_and_sell_slots(_ev_req(eid_u, {"expectedVersion": 6, "slots": "bad"}, method="PUT"))
    _expect_error(e_ub, ErrorCode.INVALID_INPUT)


def test_slot_shift_internal_helpers_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    sp = ss.SlotSpec("SLOT#s1", "L", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z", 4, 1)
    # _needs_slot_shift truth table.
    assert events_ops._needs_slot_shift(("k",), False, False) is True
    assert events_ops._needs_slot_shift((), True, False) is True
    assert events_ops._needs_slot_shift((), False, True) is True
    assert events_ops._needs_slot_shift((), False, False) is False

    # _plan_slot_shift / _make_slot_shift_op branches: same SK same endAt no stale -> None; same SK diff endAt -> needs_end_update; no same -> needs_put; stale SKs present.
    sk_target = ledger_scout_sk("2026-10-10T15:00:00Z", "EVENT#e1", "SLOT#s1")
    base_c = {
        "status": "ACTIVE",
        "showAndSellId": "EVENT#e1",
        "slotId": "SLOT#s1",
        "sk": sk_target,
        "startAt": "2026-10-10T15:00:00Z",
        "endAt": "2026-10-10T16:00:00Z",
    }
    assert events_ops._plan_slot_shift([base_c], "EVENT#e1", sp) is None
    op_end = events_ops._plan_slot_shift([{**base_c, "endAt": "2026-10-10T15:50:00Z"}], "EVENT#e1", sp)
    assert op_end is not None and op_end.needs_end_update and not op_end.needs_put
    op_put = events_ops._plan_slot_shift([], "EVENT#e1", sp)
    assert op_put is not None and op_put.needs_put and op_put.same_start_sk is None
    stale_c = {**base_c, "sk": "COMMIT#other-sk"}
    op_both = events_ops._plan_slot_shift([base_c, stale_c], "EVENT#e1", sp)
    assert op_both is not None and op_both.stale_sks == ("COMMIT#other-sk",)
    op_stale_only = events_ops._make_slot_shift_op(sp, ("COMMIT#stale",), base_c, sk_target)
    assert op_stale_only is not None and not op_stale_only.needs_end_update and not op_stale_only.needs_put

    # _apply_slot_shift_op: all branches including needs_end_update=True with same_start_sk=None and needs_put False with stale deletes only.
    ev_m = {"showAndSellId": "EVENT#e1", "unitId": UNIT_1, "unitCampaignId": UC_1}
    uow = TransactUnitOfWork()
    events_ops._apply_slot_shift_op(
        uow,
        f"SCOUT_COMMIT#{A_PID}",
        A_PID,
        ev_m,
        events_ops._SlotShiftOp(sp, ("old-sk",), None, True, False),
        "2026-10-10T10:00:00Z",
    )
    assert uow.item_count == 1  # only delete (needs_end_update True but same_start_sk None; needs_put False)
    events_ops._apply_slot_shift_op(
        uow,
        f"SCOUT_COMMIT#{A_PID}",
        A_PID,
        ev_m,
        events_ops._SlotShiftOp(sp, (), sk_target, True, False),
        "2026-10-10T10:00:00Z",
    )
    assert uow.item_count == 2
    events_ops._apply_slot_shift_op(
        uow,
        f"SCOUT_COMMIT#{A_PID}",
        A_PID,
        ev_m,
        events_ops._SlotShiftOp(sp, (), None, False, True),
        "2026-10-10T10:00:00Z",
    )
    assert uow.item_count == 3

    # _active_commits_for_slot filters status/showAndSellId/slotId.
    assert (
        len(
            events_ops._active_commits_for_slot(
                [
                    base_c,
                    {**base_c, "status": "CANCELLED"},
                    {**base_c, "showAndSellId": "EVENT#other"},
                    {**base_c, "slotId": "SLOT#other"},
                ],
                "EVENT#e1",
                "SLOT#s1",
            )
        )
        == 1
    )
    assert events_ops._same_start_commit([], sk_target) is None
    assert events_ops._is_external_active_commit(base_c, "EVENT#e1") is False
    assert events_ops._is_external_active_commit(base_c, "EVENT#other") is True
    assert events_ops._is_external_active_commit({**base_c, "status": "CANCELLED"}, "EVENT#other") is False

    # _changed_slot_ids branches: old None, old start differs, old end differs, unchanged.
    old_map = {
        "SLOT#same": {"startAt": sp.start_at, "endAt": sp.end_at},
        "SLOT#s1": {"startAt": "2026-10-10T14:00:00Z", "endAt": sp.end_at},
    }
    ch = events_ops._changed_slot_ids(old_map, {"SLOT#new": sp, "SLOT#s1": sp, "SLOT#same": sp})
    assert ch == {"SLOT#s1"}
    ch2 = events_ops._changed_slot_ids(
        {"SLOT#s1": {"startAt": sp.start_at, "endAt": "2026-10-10T15:30:00Z"}}, {"SLOT#s1": sp}
    )
    assert ch2 == {"SLOT#s1"}

    # _scout_shift_entries with scout having shifted slots and scout with none.
    monkeypatch.setattr(
        events_ops, "_active_slots_by_profile", lambda uc, e: {A_PID: ["SLOT#1", "SLOT#2"], B_PID: ["SLOT#3"]}
    )
    entries = events_ops._scout_shift_entries(UC_1, "EVENT#e1", {"SLOT#2"})
    assert entries == [(A_PID, ["SLOT#1", "SLOT#2"], ["SLOT#2"])]
    assert events_ops._plan_and_check_all_shifts(UC_1, "EVENT#e1", {}, set()) == []

    # _scout_commit_and_guard_rows with missing sk key, non-GUARD, and GUARD row present/absent.
    monkeypatch.setattr(
        events_ops, "query_all_items", lambda *a, **k: [{"pk": "x"}, {"sk": "GUARD", "version": 2}, {"sk": "COMMIT#1"}]
    )
    commits, guard = events_ops._scout_commit_and_guard_rows("SCOUT_COMMIT#p")
    assert commits == [{"sk": "COMMIT#1"}] and guard == {"sk": "GUARD", "version": 2}
    monkeypatch.setattr(events_ops, "query_all_items", lambda *a, **k: [{"sk": "COMMIT#1"}])
    _, guard_none = events_ops._scout_commit_and_guard_rows("SCOUT_COMMIT#p")
    assert guard_none is None

    # _assert_no_overlap with non-overlapping others then overlapping second entry -> loop iterates & raises; non-overlapping all -> passes.
    events_ops._assert_no_overlap(sp, [("2026-10-10T10:00:00Z", "2026-10-10T11:00:00Z")], A_PID)
    with pytest.raises(AppError) as e_no:
        events_ops._assert_no_overlap(
            sp,
            [("2026-10-10T10:00:00Z", "2026-10-10T11:00:00Z"), ("2026-10-10T15:30:00Z", "2026-10-10T16:30:00Z")],
            A_PID,
        )
    _expect_error(e_no, ErrorCode.CONFLICT, "SCOUT_SCHEDULE_CONFLICT")

    # _check_overlaps intra-event siblings overlap detection.
    sib = ss.SlotSpec("SLOT#2", None, "2026-10-10T15:30:00Z", "2026-10-10T16:30:00Z", 2)
    with pytest.raises(AppError) as e_intra:
        events_ops._check_overlaps(A_PID, "EVENT#e1", [], [sp, sib])
    _expect_error(e_intra, ErrorCode.CONFLICT, "SCOUT_SCHEDULE_CONFLICT")


_REAL_NOW_UTC = common.now_utc


def test_leftover_common_and_events_ops_micro_branches() -> None:
    assert isinstance(_REAL_NOW_UTC(), datetime)
    b1 = inv_d.ProductBalance(product_id=CARAMEL, kernel_physical_qty=10, sold_in_possession_qty=2, version=3)
    common.append_balance_upsert(TransactUnitOfWork(), UC_1, b1, phys_delta=0, sold_delta=0, now="2026-10-10T10:00:00Z")

    # _prep_slots branches: non-list, Mapping slotId None, Mapping slotId set, non-Mapping.
    prepped = events_ops._prep_slots([{"slotId": None, "startAt": "s"}, {"slotId": "SLOT#k", "startAt": "s"}, "raw"])
    assert prepped[0]["slotId"].startswith("SLOT#") and prepped[1]["slotId"] == "SLOT#k" and prepped[2] == "raw"
    assert events_ops._prep_slots("not-a-list") == "not-a-list"

    # _sale_uses_we_owe & _ow_row_used & _has_we_owe_usage branch combinations.
    _seed_base()
    assert events_ops._sale_uses_we_owe({"status": "VOIDED", "lineItems": [{"weOweQty": 2}]}) is False
    assert events_ops._sale_uses_we_owe({"lineItems": [{"weOweQty": 2}]}) is True
    assert events_ops._sale_uses_we_owe({"lineItems": [{"weOweQty": 0}]}) is False
    assert events_ops._ow_row_used({"showAndSellId": "EVENT#other", "status": "OPEN"}, "EVENT#mine") is False
    assert events_ops._ow_row_used({"showAndSellId": "EVENT#mine", "status": "OPEN"}, "EVENT#mine") is True
    assert (
        events_ops._ow_row_used({"showAndSellId": "EVENT#mine", "status": "CLOSED", "fulfilledQty": 2}, "EVENT#mine")
        is True
    )
    assert (
        events_ops._ow_row_used({"showAndSellId": "EVENT#mine", "status": "CLOSED", "fulfilledQty": 0}, "EVENT#mine")
        is False
    )

    eid = _create_event()["showAndSellId"]
    _ledger().put_item(
        Item={"pk": UC_1, "sk": "WE_OWE#only-closed-0", "showAndSellId": eid, "status": "CLOSED", "fulfilledQty": 0}
    )
    assert events_ops._has_we_owe_usage(UC_1, eid) is False
    _ledger().put_item(
        Item={"pk": UC_1, "sk": "WE_OWE#only-closed-0", "showAndSellId": eid, "status": "CLOSED", "fulfilledQty": 3}
    )
    assert events_ops._has_we_owe_usage(UC_1, eid) is True

    # weOweEnabled=False patch with only OPEN WE_OWE row (no sales) -> 409 WE_OWE_IN_USE via or second branch.
    eid2 = _create_event(extra={"weOweEnabled": True})["showAndSellId"]
    _ledger().put_item(Item={"pk": UC_1, "sk": "WE_OWE#wo-dis", "showAndSellId": eid2, "status": "OPEN"})
    with pytest.raises(AppError) as e_wo:
        events_ops.update_show_and_sell(_ev_req(eid2, {"expectedVersion": 1, "weOweEnabled": False}, method="PATCH"))
    _expect_error(e_wo, ErrorCode.CONFLICT, "WE_OWE_IN_USE")

    # Active sale with non-cash payment snapshot and buyerName and NO otherDetails -> _print_active_sale_row if False branch.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{eid}#SALE#noncash",
            "saleId": "SALE#noncash",
            "showAndSellId": eid,
            "unitCampaignId": UC_1,
            "saleAt": "2026-10-10T16:00:00Z",
            "status": "ACTIVE",
            "buyerName": "Pat",
            "totalCents": 500,
            "paymentMethodSnapshot": {"methodCode": "pm-venmo", "displayName": "Venmo"},
            "lineItems": [{"productId": "PRODUCT#nameless", "immediateQty": 1}],
        }
    )
    d = _payload(events_ops.get_show_and_sell(_ev_req(eid, method="GET"), sections=frozenset({"print"})))
    sale_row = next(s for s in d["activeSales"] if s.get("buyerName") == "Pat")
    assert "otherDetails" not in sale_row and sale_row["paymentDisplayName"] == "Venmo"
    # Direct _print_active_sale_row with missing product & missing productNameSnapshot -> pid fallback in summary.
    r_direct = common._print_active_sale_row(
        {
            "saleAt": "t",
            "lineItems": [
                {"productId": "P9", "immediateQty": 1},
                {"productId": "P10", "immediateQty": 1, "weOweQty": 2},
                {"productId": "P11", "immediateQty": 0, "weOweQty": 3},
            ],
            "totalCents": 100,
        },
        {},
    )
    assert (
        r_direct["itemsSummary"] == "1x P9, 1x + 2 We Owe P10, 3x (We Owe) P11" and r_direct["buyerName"] == "Walk-up"
    )

    # _plan_scout_slot_ops branches (spec None, op None, op appended).
    spec_c = ss.SlotSpec("SLOT#c", None, "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z", 2)
    spec_u = ss.SlotSpec("SLOT#u", None, "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z", 2)
    unchanged_commit = {
        "status": "ACTIVE",
        "showAndSellId": "EVENT#e",
        "slotId": "SLOT#u",
        "sk": ledger_scout_sk("2026-10-10T16:00:00Z", "EVENT#e", "SLOT#u"),
        "startAt": spec_u.start_at,
        "endAt": spec_u.end_at,
    }
    ops = events_ops._plan_scout_slot_ops(
        [unchanged_commit], "EVENT#e", ["SLOT#absent", "SLOT#u", "SLOT#c"], {"SLOT#u": spec_u, "SLOT#c": spec_c}
    )
    assert len(ops) == 1 and ops[0].spec.slot_id == "SLOT#c"
    assert events_ops._plan_scout_slot_ops([], "EVENT#e", [], {}) == ()

    # _build_scout_shift_plan returns None when slot_ops empty (shifted sid absent from new_slots).
    monkey_empty = pytest.MonkeyPatch()
    monkey_empty.setattr(events_ops, "_scout_commit_and_guard_rows", lambda cpk: ([], None))
    assert events_ops._build_scout_shift_plan(A_PID, ["SLOT#absent"], ["SLOT#absent"], "EVENT#e", {}) is None
    monkey_empty.undo()

    # _plan_and_check_all_shifts loop with plan None then plan not None -> covers 1045->1043 partial branch.
    mp2 = pytest.MonkeyPatch()
    mp2.setattr(
        events_ops,
        "_scout_shift_entries",
        lambda *a: [(A_PID, ["SLOT#missing"], ["SLOT#missing"]), (B_PID, ["SLOT#c"], ["SLOT#c"])],
    )
    mp2.setattr(events_ops, "_scout_commit_and_guard_rows", lambda cpk: ([], None))
    plans_out = events_ops._plan_and_check_all_shifts(UC_1, "EVENT#e", {"SLOT#c": spec_c}, {"SLOT#missing", "SLOT#c"})
    assert len(plans_out) == 1 and plans_out[0].profile_id == B_PID
    mp2.undo()


def _join_campaign_to_uc(cid: str, pid: str, uc_pk: str = UC_1, unit_pk: str = UNIT_1) -> None:
    _units().put_item(
        Item={
            "pk": f"CAMPAIGN_JOIN#{cid}",
            "sk": "GUARD",
            "campaignId": cid,
            "profileId": pid,
            "unitId": unit_pk,
            "activeUnitCampaignId": uc_pk,
        }
    )


def test_list_campaign_opportunities_paths() -> None:
    _seed_base()
    _join_campaign_to_uc(A_CID, A_PID)
    ev = _create_event(
        start="2026-10-10T15:00:00Z",
        end="2026-10-10T18:00:00Z",
        extra={"address": "Corner Store"},
        slots=[_slot_dict("SLOT#o1", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z")],
    )
    eid = ev["showAndSellId"]
    # Cancelled event hidden from opportunities; past ENDED event hidden unless scout has active signup.
    ev_c = _create_event(start="2026-10-11T15:00:00Z", end="2026-10-11T18:00:00Z")
    _set_ev(ev_c["showAndSellId"], status="CANCELLED")
    ev_end = _create_event(
        start="2026-10-09T15:00:00Z",
        end="2026-10-09T18:00:00Z",
        slots=[_slot_dict("SLOT#op", "2026-10-09T15:00:00Z", "2026-10-09T16:00:00Z")],
    )
    # ENDED by clock (Oct 9 < Oct 10) with NO signup -> invisible; ENDED event with ACTIVE signup -> visible via bool(my_by_slot).
    ev_end_signed = _create_event(
        start="2026-10-08T15:00:00Z",
        end="2026-10-08T18:00:00Z",
        slots=[_slot_dict("SLOT#os", "2026-10-08T15:00:00Z", "2026-10-08T16:00:00Z")],
    )
    signups_ops.create_slot_signup(
        _ev_req(ev_end_signed["showAndSellId"], {"profileId": A_PID}, extra={"slotId": "SLOT#os"})
    )
    # Event with no address -> address None in projection.
    _create_event(start="2026-10-12T15:00:00Z", end="2026-10-12T18:00:00Z")

    # Scout A has an ACTIVE COMMIT# row pointing to a CANCELLED SIGNUP# row (covers _my_signups_by_event status filter False)
    # and an ACTIVE COMMIT# row in another UC (filtered out by unitCampaignId == uc_pk), and non-ACTIVE COMMIT# (filtered by status).
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{A_PID}",
            "sk": "COMMIT#2026-10-09T15:00:00Z#stale",
            "unitCampaignId": UC_1,
            "showAndSellId": ev_end["showAndSellId"],
            "slotId": "SLOT#op",
            "status": "ACTIVE",
            "startAt": "2026-10-09T15:00:00Z",
            "endAt": "2026-10-09T16:00:00Z",
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SIGNUP#{ev_end['showAndSellId']}#SLOT#op#{A_PID}",
            "showAndSellId": ev_end["showAndSellId"],
            "slotId": "SLOT#op",
            "scoutProfileId": A_PID,
            "status": "CANCELLED",
            "actualMinutes": 0,
            "version": 1,
        }
    )
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{A_PID}",
            "sk": ledger_scout_sk("2026-10-10T15:00:00Z", "EVENT#other-uc", "SLOT#other"),
            "unitCampaignId": UC_2,
            "showAndSellId": "EVENT#other-uc",
            "slotId": "SLOT#other",
            "status": "ACTIVE",
        }
    )
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{A_PID}",
            "sk": ledger_scout_sk("2026-10-10T15:00:00Z", "EVENT#canc-c", "SLOT#canc"),
            "unitCampaignId": UC_1,
            "showAndSellId": "EVENT#canc-c",
            "slotId": "SLOT#canc",
            "status": "CANCELLED",
        }
    )

    # Participant owner fetch by campaignId (verified_campaign None, _load_campaign_by_id + _require_profile_write WRITE/OWNER).
    r_own = signups_ops.list_campaign_opportunities(_req("GET", path_params={"campaignId": A_CID}, sub=PARENT_A_SUB))
    b_own = _payload(r_own)
    assert b_own["joined"] is True and b_own["unitCampaignId"] == UC_1 and b_own["timezone"] == TZ_DENVER
    ev_ids = [e["showAndSellId"] for e in b_own["events"]]
    assert (
        ev["showAndSellId"] in ev_ids
        and ev_c["showAndSellId"] not in ev_ids
        and ev_end["showAndSellId"] not in ev_ids
        and ev_end_signed["showAndSellId"] in ev_ids
    )
    ev_row = next(e for e in b_own["events"] if e["showAndSellId"] == eid)
    assert ev_row["address"] == "Corner Store" and ev_row["slots"][0]["mySignup"] is None
    # READ share -> _require_profile_write READ branch -> 403 FORBIDDEN.
    with pytest.raises(AppError) as e_read:
        signups_ops.list_campaign_opportunities(_req("GET", path_params={"campaignId": A_CID}, sub=READER_SUB))
    _expect_error(e_read, ErrorCode.FORBIDDEN)
    # WRITE share passes.
    assert (
        signups_ops.list_campaign_opportunities(
            _req("GET", path_params={"campaignId": A_CID}, sub=WRITER_SUB)
        ).status_code
        == 200
    )
    # Stranger -> level NONE -> 404.
    with pytest.raises(AppError) as e_st:
        signups_ops.list_campaign_opportunities(_req("GET", path_params={"campaignId": A_CID}, sub=STRANGER_SUB))
    _expect_error(e_st, ErrorCode.NOT_FOUND)

    # verified_campaign supplied bypasses load; joined=False path for unjoined campaign D (err is not None branch).
    r_not_joined = signups_ops.list_campaign_opportunities(
        _req("GET", path_params={"campaignId": D_CID}, sub="w2-parent-d"),
        verified_campaign=(D_CID, _campaigns().get_item(Key={"profileId": D_PID, "campaignId": D_CID})["Item"]),
    )
    assert (
        _payload(r_not_joined)["joined"] is False
        and _payload(r_not_joined)["unitTimezone" if "unitTimezone" in _payload(r_not_joined) else "unitCampaignId"]
        is None
    )

    # origin err None but unitCampaignId missing -> second branch of or condition.
    mp = pytest.MonkeyPatch()
    mp.setattr(signups_ops.unit_auth, "resolve_active_unit_origin_status", lambda *a, **k: ({}, None))
    r_oj = signups_ops.list_campaign_opportunities(_req("GET", path_params={"campaignId": A_CID}, sub=PARENT_A_SUB))
    assert _payload(r_oj)["joined"] is False
    mp.undo()

    # unit_meta None -> `common.get_unit_item(...) or {}` fallback (monkeypatch common.get_unit_item only for METADATA of UNIT_1).
    mp2 = pytest.MonkeyPatch()
    orig_get = common.get_unit_item
    mp2.setattr(
        common, "get_unit_item", lambda pk, sk: None if (pk == UNIT_1 and sk == "METADATA") else orig_get(pk, sk)
    )
    r_no_meta = signups_ops.list_campaign_opportunities(
        _req("GET", path_params={"campaignId": A_CID}, sub=PARENT_A_SUB)
    )
    assert _payload(r_no_meta)["joined"] is True and _payload(r_no_meta)["unitDisplayName"] == ""
    mp2.undo()

    # _load_campaign_by_id: items empty, missing profileId in GSI row, fresh row missing.
    with pytest.raises(AppError) as e_cnf:
        signups_ops._load_campaign_by_id("CAMPAIGN#does-not-exist")
    _expect_error(e_cnf, ErrorCode.NOT_FOUND)
    _campaigns().put_item(Item={"profileId": "PROFILE#x", "campaignId": "CAMPAIGN#x"})
    # Force GSI query return item without profileId via monkeypatch query.
    mp3 = pytest.MonkeyPatch()
    mp3.setattr(signups_ops.tables.campaigns, "query", lambda **k: {"Items": [{"campaignId": "CAMPAIGN#x"}]})
    with pytest.raises(AppError):
        signups_ops._load_campaign_by_id("CAMPAIGN#x")
    mp3.setattr(signups_ops.tables.campaigns, "get_item", lambda **k: {"Item": None})
    mp3.setattr(
        signups_ops.tables.campaigns,
        "query",
        lambda **k: {"Items": [{"profileId": "PROFILE#x", "campaignId": "CAMPAIGN#x"}]},
    )
    with pytest.raises(AppError):
        signups_ops._load_campaign_by_id("CAMPAIGN#x")
    mp3.undo()

    # _is_visible_opp direct extra branches & _opp_slot isFull True.
    assert signups_ops._is_visible_opp("CANCELLED", {}) is False
    assert signups_ops._is_visible_opp("ENDED", {"s": {}}) is True
    assert (
        signups_ops._opp_slot(
            {"slotId": "s", "startAt": "a", "endAt": "b", "capacity": 1, "activeCount": 1},
            {"status": "ACTIVE", "actualMinutes": 10},
        )["isFull"]
        is True
    )


def _signup(
    eid: str,
    sid: str,
    pid: str,
    *,
    sub: str = ADMIN_SUB,
    extra: dict[str, Any] | None = None,
    participant_only: bool = False,
    expected_uc_pk: str | None = None,
) -> HttpResponse:
    body: dict[str, Any] = {"profileId": pid}
    if extra:
        body.update(extra)
    return signups_ops.create_slot_signup(
        _ev_req(eid, body, extra={"slotId": sid}, sub=sub),
        participant_only=participant_only,
        expected_uc_pk=expected_uc_pk,
    )


def _cancel_signup(
    eid: str,
    sid: str,
    pid: str,
    *,
    sub: str = ADMIN_SUB,
    participant_only: bool = False,
    expected_uc_pk: str | None = None,
) -> HttpResponse:
    return signups_ops.cancel_slot_signup(
        _ev_req(eid, None, method="DELETE", sub=sub, extra={"slotId": sid, "profileId": pid}),
        participant_only=participant_only,
        expected_uc_pk=expected_uc_pk,
    )


def test_admin_and_participant_signups_and_cancel_commit_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    ev = _create_event(slots=[_slot_dict("SLOT#s1", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z", cap=1)])
    eid = ev["showAndSellId"]

    # Admin signup on SCHEDULED -> 201; idempotency key with replay -> second call 201 replay without bumping count/version.
    r1 = _signup(eid, "SLOT#s1", A_PID, extra={"idempotencyKey": "su-k1"})
    assert r1.status_code == 201
    b1 = _payload(r1)
    assert b1["signup"]["status"] == "ACTIVE" and b1["eventVersion"] == 2
    r_rep = _signup(eid, "SLOT#s1", A_PID, extra={"idempotencyKey": "su-k1"})
    assert r_rep.status_code == 201 and _payload(r_rep) == b1
    assert _ev_item(eid)["version"] == 2 and _ev_item(eid)["slots"][0]["activeCount"] == 1

    # Duplicate active signup -> 409 ALREADY_SIGNED_UP; slot full for B -> 409 SLOT_FULL; unknown slot -> 404.
    with pytest.raises(AppError) as e_dup_su:
        _signup(eid, "SLOT#s1", A_PID)
    _expect_error(e_dup_su, ErrorCode.CONFLICT, "ALREADY_SIGNED_UP")
    with pytest.raises(AppError) as e_full:
        _signup(eid, "SLOT#s1", B_PID)
    _expect_error(e_full, ErrorCode.CONFLICT, "SLOT_FULL")
    with pytest.raises(AppError) as e_noslot:
        _signup(eid, "SLOT#missing", B_PID)
    _expect_error(e_noslot, ErrorCode.NOT_FOUND)

    # Cancel with wrong slotId (not on event) -> 404 Slot not found; missing signup -> 404 Active signup not found; bad profileId -> 404.
    with pytest.raises(AppError) as e_cs_nf:
        _cancel_signup(eid, "SLOT#not-there", A_PID)
    _expect_error(e_cs_nf, ErrorCode.NOT_FOUND)
    with pytest.raises(AppError) as e_cs_nos:
        _cancel_signup(eid, "SLOT#s1", B_PID)
    _expect_error(e_cs_nos, ErrorCode.NOT_FOUND)
    with pytest.raises(AppError) as e_cs_badp:
        _cancel_signup(eid, "SLOT#s1", "bad/id")
    _expect_error(e_cs_badp, ErrorCode.NOT_FOUND)
    with pytest.raises(AppError) as e_cs_uc:
        _cancel_signup(eid, "SLOT#s1", A_PID, expected_uc_pk=UC_2)
    _expect_error(e_cs_uc, ErrorCode.NOT_FOUND)

    # Confirm A's work first so cancel resets non-zero actualMinutes/confirmedAt/confirmedByAccountId.
    _set_now(monkeypatch, "2026-10-10T15:30:00Z")
    wc = signups_ops.confirm_signup_work(
        _ev_req(eid, {"actualMinutes": 20}, method="PUT", extra={"slotId": "SLOT#s1", "profileId": A_PID})
    )
    assert _payload(wc)["signup"]["actualMinutes"] == 20
    guard_v_before = _ledger_item(f"SCOUT_COMMIT#{A_PID}", "GUARD")["version"]
    rc = _cancel_signup(eid, "SLOT#s1", A_PID, expected_uc_pk=UC_1)
    assert rc.status_code == 200
    cb = _payload(rc)["signup"]
    assert (
        cb["status"] == "CANCELLED"
        and cb["actualMinutes"] == 0
        and cb["confirmedAt"] is None
        and cb["confirmedByAccountId"] is None
    )
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", ledger_scout_sk("2026-10-10T15:00:00Z", eid, "SLOT#s1")) is None
    su_row = _ledger_item(UC_1, f"SIGNUP#{eid}#SLOT#s1#{A_PID}")
    assert (
        su_row["actualMinutes"] == 0
        and su_row.get("confirmedAt") is None
        and su_row.get("confirmedByAccountId") is None
    )
    assert _ledger_item(f"SCOUT_COMMIT#{A_PID}", "GUARD")["version"] == guard_v_before + 1
    assert _ev_item(eid)["slots"][0]["activeCount"] == 0

    # Re-signup on CANCELLED existing row -> succeeds with version+1 and recreated COMMIT# at target SK.
    _set_now(monkeypatch, "2026-10-10T10:00:00Z")
    r_re = _signup(eid, "SLOT#s1", A_PID)
    assert r_re.status_code == 201 and _payload(r_re)["signup"]["version"] == cb["version"] + 1

    # Participant signup & cancel flows: participant_only=True on ACTIVE event disallows signup -> 409.
    ev_part = _create_event(
        start="2026-10-10T20:00:00Z",
        end="2026-10-10T23:00:00Z",
        slots=[
            _slot_dict("SLOT#p1", "2026-10-10T20:00:00Z", "2026-10-10T21:00:00Z", cap=3),
            _slot_dict("SLOT#p2", "2026-10-10T21:00:00Z", "2026-10-10T22:00:00Z", cap=3),
        ],
    )
    eid_p = ev_part["showAndSellId"]
    # Owner participant signup on SCHEDULED event with expected_uc_pk match -> 201.
    rp = _signup(eid_p, "SLOT#p1", A_PID, sub=PARENT_A_SUB, participant_only=True, expected_uc_pk=UC_1)
    assert rp.status_code == 201
    # Participant signup on ACTIVE event: future slot p2 succeeds (201) and can be self-cancelled (200); started slot p1 -> 409 SLOT_ALREADY_STARTED.
    _set_now(monkeypatch, "2026-10-10T20:30:00Z")
    rp_future = _signup(eid_p, "SLOT#p2", B_PID, sub=PARENT_B_SUB, participant_only=True)
    assert rp_future.status_code == 201
    assert _cancel_signup(eid_p, "SLOT#p2", B_PID, sub=PARENT_B_SUB, participant_only=True).status_code == 200
    with pytest.raises(AppError) as e_pa:
        _signup(eid_p, "SLOT#p1", B_PID, sub=PARENT_B_SUB, participant_only=True)
    _expect_error(e_pa, ErrorCode.CONFLICT, "SLOT_ALREADY_STARTED")
    # Participant cancel before start allowed: move clock back, cancel A's p1 signup.
    _set_now(monkeypatch, "2026-10-10T10:00:00Z")
    assert _cancel_signup(eid_p, "SLOT#p1", A_PID, sub=PARENT_A_SUB, participant_only=True).status_code == 200
    # Participant cancel after start -> 409 EVENT_ALREADY_STARTED; READ share -> 403; non-member owner -> 404; inactive member -> 403.
    _signup(eid_p, "SLOT#p1", A_PID, sub=PARENT_A_SUB)
    _set_now(monkeypatch, "2026-10-10T20:30:00Z")
    with pytest.raises(AppError) as e_pc_after:
        _cancel_signup(eid_p, "SLOT#p1", A_PID, sub=PARENT_A_SUB, participant_only=True)
    _expect_error(e_pc_after, ErrorCode.CONFLICT, "EVENT_ALREADY_STARTED")
    _set_now(monkeypatch, "2026-10-10T10:00:00Z")
    with pytest.raises(AppError) as e_pc_read:
        _cancel_signup(eid_p, "SLOT#p1", A_PID, sub=READER_SUB, participant_only=True)
    _expect_error(e_pc_read, ErrorCode.FORBIDDEN)

    # Profile owned by PARENT_B_SUB without MEMBER row? B is a member; create profile-only member X without MEMBER row.
    _profiles().put_item(
        Item={"ownerAccountId": "ACCOUNT#w2-loner", "profileId": "PROFILE#loner", "sellerName": "Loner"}
    )
    _units().delete_item(Key={"pk": UC_1, "sk": f"MEMBER#{D_PID}"})
    # D's member row deleted -> _require_member_write member is None branch via participant signup for D.
    with pytest.raises(AppError) as e_mem_nf:
        _signup(eid_p, "SLOT#p2", D_PID, sub="w2-parent-d", participant_only=True)
    _expect_error(e_mem_nf, ErrorCode.NOT_FOUND)
    # Admin signup for D with no member row -> _enforce_admin_signup_member 409 SCOUT_NOT_ACTIVE (member None branch).
    with pytest.raises(AppError) as e_adm_nm:
        _signup(eid_p, "SLOT#p2", D_PID)
    _expect_error(e_adm_nm, ErrorCode.CONFLICT, "SCOUT_NOT_ACTIVE")
    # Re-add D as INACTIVE member -> participant signup -> 403; admin signup -> 409 SCOUT_NOT_ACTIVE (status != ACTIVE branch).
    _seed_member(UC_1, UNIT_1, D_PID, D_CID, "w2-parent-d", "Dee", status="INACTIVE")
    with pytest.raises(AppError) as e_d_inp:
        _signup(eid_p, "SLOT#p2", D_PID, sub="w2-parent-d", participant_only=True)
    _expect_error(e_d_inp, ErrorCode.FORBIDDEN)
    with pytest.raises(AppError) as e_d_ina:
        _signup(eid_p, "SLOT#p2", D_PID)
    _expect_error(e_d_ina, ErrorCode.CONFLICT, "SCOUT_NOT_ACTIVE")

    # Unit admin with participant_only=True is treated as participant (not owner of A -> 404 NONE level).
    with pytest.raises(AppError) as e_po:
        _signup(eid_p, "SLOT#p2", A_PID, sub=ADMIN_SUB, participant_only=True)
    _expect_error(e_po, ErrorCode.NOT_FOUND)

    # Admin cancel status gates: REOPENED ok, FINALIZED/CANCELLED -> 409 EVENT_STATUS_DISALLOWS_CANCEL.
    _set_now(monkeypatch, "2026-10-10T10:00:00Z")
    for st in ("FINALIZED", "CANCELLED"):
        _set_ev(eid_p, status=st)
        with pytest.raises(AppError) as e_canc_st:
            _cancel_signup(eid_p, "SLOT#p1", A_PID)
        _expect_error(e_canc_st, ErrorCode.CONFLICT, "EVENT_STATUS_DISALLOWS_CANCEL")

    # Admin signup allowed on ACTIVE, ENDED, REOPENED; disallowed on FINALIZED/CANCELLED.
    for st, ss_iso, se_iso in (
        ("ACTIVE", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z"),
        ("ENDED", "2026-10-10T17:00:00Z", "2026-10-10T18:00:00Z"),
        ("REOPENED", "2026-10-10T19:00:00Z", "2026-10-10T20:00:00Z"),
    ):
        ev_st = _create_event(start=ss_iso, end=se_iso, slots=[_slot_dict("SLOT#st", ss_iso, se_iso)])["showAndSellId"]
        _set_ev(ev_st, status=st)
        assert _signup(ev_st, "SLOT#st", C_PID).status_code == 201
        _set_ev(ev_st, status="FINALIZED")
        with pytest.raises(AppError) as e_su_st:
            _signup(ev_st, "SLOT#st", B_PID)
        _expect_error(e_su_st, ErrorCode.CONFLICT, "EVENT_STATUS_DISALLOWS_SIGNUP")


def test_admin_signup_inactive_uc_and_cross_unit_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base(uc_active=True)
    ev = _create_event(
        slots=[
            _slot_dict("SLOT#s1", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z", cap=3),
            _slot_dict("SLOT#s2", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z", cap=3),
        ]
    )
    eid = ev["showAndSellId"]
    ev2 = _create_event(slots=[_slot_dict("SLOT#t1", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z")])["showAndSellId"]
    ev3 = _create_event(slots=[_slot_dict("SLOT#ov", "2026-10-10T15:30:00Z", "2026-10-10T16:30:00Z")])["showAndSellId"]
    _units().update_item(
        Key={"pk": UC_1, "sk": "METADATA"},
        UpdateExpression="SET isActive = :f",
        ExpressionAttributeValues={":f": False},
    )
    # Admin signup succeeds on inactive UC.
    assert _signup(eid, "SLOT#s1", A_PID).status_code == 201
    # Participant signup on inactive UC -> 409 UNIT_CAMPAIGN_INACTIVE.
    with pytest.raises(AppError) as e_part_in:
        _signup(eid, "SLOT#s2", A_PID, sub=PARENT_A_SUB, participant_only=True)
    _expect_error(e_part_in, ErrorCode.CONFLICT, "UNIT_CAMPAIGN_INACTIVE")
    with pytest.raises(AppError) as e_same_u:
        _signup(ev3, "SLOT#ov", A_PID)
    assert e_same_u.value.error_code == ErrorCode.CONFLICT and "conflictEventId" in e_same_u.value.details

    # B has an external ACTIVE commit in UNIT_2 overlapping ev2 SLOT#t1 (16:00-17:00).
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{B_PID}",
            "sk": ledger_scout_sk("2026-10-10T16:00:00Z", "EVENT#in-other-unit", "SLOT#oth"),
            "unitId": UNIT_2,
            "unitCampaignId": UC_2,
            "showAndSellId": "EVENT#in-other-unit",
            "slotId": "SLOT#oth",
            "startAt": "2026-10-10T16:00:00Z",
            "endAt": "2026-10-10T17:00:00Z",
            "status": "ACTIVE",
        }
    )
    with pytest.raises(AppError) as e_xu:
        _signup(ev2, "SLOT#t1", B_PID)
    assert e_xu.value.error_code == ErrorCode.CONFLICT and "conflictEventId" not in e_xu.value.details

    # Non-overlapping ACTIVE commit and CANCELLED overlapping commit on B -> signup on ev2 succeeds (loop exhausts without raise).
    _ledger().delete_item(
        Key={
            "pk": f"SCOUT_COMMIT#{B_PID}",
            "sk": ledger_scout_sk("2026-10-10T16:00:00Z", "EVENT#in-other-unit", "SLOT#oth"),
        }
    )
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{B_PID}",
            "sk": ledger_scout_sk("2026-10-10T16:00:00Z", "EVENT#canc-b", "SLOT#cb"),
            "unitId": UNIT_1,
            "startAt": "2026-10-10T16:00:00Z",
            "endAt": "2026-10-10T17:00:00Z",
            "status": "CANCELLED",
        }
    )
    _ledger().put_item(
        Item={
            "pk": f"SCOUT_COMMIT#{B_PID}",
            "sk": ledger_scout_sk("2026-10-10T18:00:00Z", "EVENT#later-b", "SLOT#lb"),
            "unitId": UNIT_1,
            "startAt": "2026-10-10T18:00:00Z",
            "endAt": "2026-10-10T19:00:00Z",
            "status": "ACTIVE",
        }
    )
    assert _signup(ev2, "SLOT#t1", B_PID).status_code == 201


def test_single_and_batch_work_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    ev = _create_event(
        slots=[
            _slot_dict("SLOT#w1", "2026-10-10T15:00:00Z", "2026-10-10T16:00:00Z"),
            _slot_dict("SLOT#w2", "2026-10-10T16:00:00Z", "2026-10-10T17:00:00Z"),
        ]
    )
    eid = ev["showAndSellId"]
    _signup(eid, "SLOT#w1", A_PID)
    _signup(eid, "SLOT#w1", B_PID)
    _signup(eid, "SLOT#w2", A_PID)

    # Single confirm before event starts (eff SCHEDULED) -> 409 EVENT_STATUS_DISALLOWS_WORK.
    with pytest.raises(AppError) as e_sch_w:
        signups_ops.confirm_signup_work(
            _ev_req(eid, {"actualMinutes": 30}, method="PUT", extra={"slotId": "SLOT#w1", "profileId": A_PID})
        )
    _expect_error(e_sch_w, ErrorCode.CONFLICT, "EVENT_STATUS_DISALLOWS_WORK")

    _set_now(monkeypatch, "2026-10-10T16:30:00Z")
    # Single confirm without expectedVersion -> 200 stamps actualMinutes, confirmedAt, confirmedByAccountId.
    r_single = signups_ops.confirm_signup_work(
        _ev_req(eid, {"actualMinutes": 45}, method="PUT", extra={"slotId": "SLOT#w1", "profileId": A_PID})
    )
    b_single = _payload(r_single)["signup"]
    assert (
        b_single["actualMinutes"] == 45
        and b_single["confirmedAt"] is not None
        and b_single["confirmedByAccountId"] == f"ACCOUNT#{ADMIN_SUB}"
        and b_single["version"] == 2
    )
    assert _ledger_item(UC_1, f"SIGNUP#{eid}#SLOT#w1#{A_PID}")["confirmedAt"] is not None

    # Single confirm expectedVersion present matching & mismatching, > duration 400, missing signup 404, cancelled signup 404.
    r_sv = signups_ops.confirm_signup_work(
        _ev_req(
            eid,
            {"actualMinutes": 50, "expectedVersion": 2},
            method="PUT",
            extra={"slotId": "SLOT#w1", "profileId": A_PID},
        )
    )
    assert _payload(r_sv)["signup"]["version"] == 3
    with pytest.raises(AppError) as e_svm:
        signups_ops.confirm_signup_work(
            _ev_req(
                eid,
                {"actualMinutes": 10, "expectedVersion": 99},
                method="PUT",
                extra={"slotId": "SLOT#w1", "profileId": A_PID},
            )
        )
    _expect_error(e_svm, ErrorCode.CONFLICT)
    with pytest.raises(AppError) as e_wmax:
        signups_ops.confirm_signup_work(
            _ev_req(eid, {"actualMinutes": 61}, method="PUT", extra={"slotId": "SLOT#w1", "profileId": A_PID})
        )
    _expect_error(e_wmax, ErrorCode.INVALID_INPUT)
    with pytest.raises(AppError) as e_wmiss:
        signups_ops.confirm_signup_work(
            _ev_req(eid, {"actualMinutes": 10}, method="PUT", extra={"slotId": "SLOT#w1", "profileId": D_PID})
        )
    _expect_error(e_wmiss, ErrorCode.NOT_FOUND)
    _cancel_signup(eid, "SLOT#w2", A_PID)
    with pytest.raises(AppError) as e_wcanc:
        signups_ops.confirm_signup_work(
            _ev_req(eid, {"actualMinutes": 10}, method="PUT", extra={"slotId": "SLOT#w2", "profileId": A_PID})
        )
    _expect_error(e_wcanc, ErrorCode.NOT_FOUND)

    # Batch work confirmation on ACTIVE: multi-entry, confirmedAt & confirmedBy stamped, single event version bump, idempotency replay.
    ev_b = _create_event(
        start="2026-10-10T20:00:00Z",
        end="2026-10-10T23:00:00Z",
        slots=[
            _slot_dict("SLOT#b1", "2026-10-10T20:00:00Z", "2026-10-10T21:00:00Z"),
            _slot_dict("SLOT#b2", "2026-10-10T21:00:00Z", "2026-10-10T22:00:00Z"),
        ],
    )
    _set_now(monkeypatch, "2026-10-10T20:30:00Z")
    eid_b = ev_b["showAndSellId"]
    _signup(eid_b, "SLOT#b1", A_PID)
    _signup(eid_b, "SLOT#b1", B_PID)
    _signup(eid_b, "SLOT#b2", A_PID)
    ver_before = _ev_item(eid_b)["version"]
    batch_body = {
        "expectedVersion": ver_before,
        "idempotencyKey": "work-batch-k1",
        "entries": [
            {"slotId": "SLOT#b1", "profileId": A_PID, "actualMinutes": 55},
            {"slotId": "SLOT#b1", "profileId": B_PID, "actualMinutes": 30},
            {"slotId": "SLOT#b2", "scoutProfileId": A_PID, "actualMinutes": 15},
        ],
    }
    rb1 = signups_ops.confirm_show_and_sell_work(_ev_req(eid_b, batch_body))
    assert rb1.status_code == 200
    bb1 = _payload(rb1)
    assert (
        bb1["confirmedCount"] == 3
        and bb1["eventVersion"] == ver_before + 1
        and bb1["event"]["version"] == ver_before + 1
    )
    assert all(
        s["confirmedAt"] is not None and s["confirmedByAccountId"] == f"ACCOUNT#{ADMIN_SUB}" for s in bb1["signups"]
    )
    sa = _ledger_item(UC_1, f"SIGNUP#{eid_b}#SLOT#b2#{A_PID}")
    assert sa["actualMinutes"] == 15 and sa["confirmedByAccountId"] == f"ACCOUNT#{ADMIN_SUB}"
    # Idempotency replay -> exact same payload, no extra version bump.
    rb2 = signups_ops.confirm_show_and_sell_work(_ev_req(eid_b, batch_body))
    assert _payload(rb2) == bb1 and _ev_item(eid_b)["version"] == ver_before + 1
    # No expectedVersion (defaults current) & no idempotencyKey with workEntries alias and empty list [] -> 200 confirmedCount 0 & version bump.
    rb3 = signups_ops.confirm_show_and_sell_work(_ev_req(eid_b, {"workEntries": []}))
    assert _payload(rb3)["confirmedCount"] == 0 and _payload(rb3)["eventVersion"] == ver_before + 2
    # Omitted entries key entirely -> raw_entries None -> 400 INVALID_INPUT.
    with pytest.raises(AppError) as e_no_ent:
        signups_ops.confirm_show_and_sell_work(_ev_req(eid_b, {}))
    _expect_error(e_no_ent, ErrorCode.INVALID_INPUT)

    # Validation errors through batch handler.
    entries_bad_cases = [
        ({"entries": "bad"}, ErrorCode.INVALID_INPUT),
        (
            {"entries": [{"slotId": "SLOT#b1", "profileId": "PROFILE#z1", "actualMinutes": 1}] * 99},
            ErrorCode.INVALID_INPUT,
        ),
        ({"entries": ["bad"]}, ErrorCode.INVALID_INPUT),
        ({"entries": [{"profileId": A_PID, "actualMinutes": 10}]}, ErrorCode.INVALID_INPUT),
        (
            {
                "entries": [
                    {"slotId": "SLOT#b1", "profileId": A_PID, "actualMinutes": 10},
                    {"slotId": "b1", "profileId": A_PID, "actualMinutes": 5},
                ]
            },
            ErrorCode.INVALID_INPUT,
        ),
        ({"entries": [{"slotId": "SLOT#unknown", "profileId": A_PID, "actualMinutes": 10}]}, ErrorCode.INVALID_INPUT),
        (
            {"entries": [{"slotId": "SLOT#b2", "profileId": B_PID, "actualMinutes": 10}]},
            ErrorCode.CONFLICT,
        ),  # B not signed up on b2 -> SIGNUP_NOT_FOUND
        ({"entries": [{"slotId": "SLOT#b1", "profileId": A_PID, "actualMinutes": 61}]}, ErrorCode.INVALID_INPUT),
        ({"entries": [{"slotId": "SLOT#b1", "profileId": A_PID, "actualMinutes": -1}]}, ErrorCode.INVALID_INPUT),
        ({"entries": [{"slotId": "SLOT#b1", "profileId": A_PID, "actualMinutes": "20"}]}, ErrorCode.INVALID_INPUT),
    ]
    for payload_b, code in entries_bad_cases:
        with pytest.raises(AppError) as e_wv:
            signups_ops.confirm_show_and_sell_work(_ev_req(eid_b, payload_b))
        _expect_error(e_wv, code)

    # Cancelled signup in batch -> 409 SIGNUP_NOT_ACTIVE.
    _cancel_signup(eid_b, "SLOT#b1", B_PID)
    with pytest.raises(AppError) as e_wna:
        signups_ops.confirm_show_and_sell_work(
            _ev_req(eid_b, {"entries": [{"slotId": "SLOT#b1", "profileId": B_PID, "actualMinutes": 10}]})
        )
    _expect_error(e_wna, ErrorCode.CONFLICT, "SIGNUP_NOT_ACTIVE")

    # Stale event expectedVersion on batch -> 409 VERSION_MISMATCH.
    with pytest.raises(AppError) as e_wbvm:
        signups_ops.confirm_show_and_sell_work(_ev_req(eid_b, {"entries": [], "expectedVersion": 999}))
    _expect_error(e_wbvm, ErrorCode.CONFLICT, "VERSION_MISMATCH")

    # Status gate: SCHEDULED & FINALIZED rejected with 409 EVENT_STATUS_DISALLOWS_WORK; ENDED and REOPENED allowed.
    _set_now(monkeypatch, "2026-10-10T10:00:00Z")
    ev_ws = _create_event()["showAndSellId"]
    with pytest.raises(AppError) as e_wsg:
        signups_ops.confirm_show_and_sell_work(_ev_req(ev_ws, {"entries": []}))
    _expect_error(e_wsg, ErrorCode.CONFLICT, "EVENT_STATUS_DISALLOWS_WORK")
    _set_ev(ev_ws, status="FINALIZED")
    with pytest.raises(AppError) as e_wfg:
        signups_ops.confirm_show_and_sell_work(_ev_req(ev_ws, {"entries": []}))
    _expect_error(e_wfg, ErrorCode.CONFLICT, "EVENT_STATUS_DISALLOWS_WORK")
    for st in ("ENDED", "REOPENED"):
        _set_ev(ev_ws, status=st)
        assert signups_ops.confirm_show_and_sell_work(_ev_req(ev_ws, {"entries": []})).status_code == 200

    # UoW item cap (90 signup updates + 1 event bump = 91 items > 90 cap) raises 409 OPERATION_TOO_LARGE atomically with no partial writes.
    ev_big = _create_event(
        start="2026-10-10T23:00:00Z",
        end="2026-10-11T04:00:00Z",
        slots=[_slot_dict("SLOT#big", "2026-10-10T23:00:00Z", "2026-10-11T04:00:00Z")],
    )
    eid_big = ev_big["showAndSellId"]
    big_entries = []
    for i in range(90):
        pid = f"PROFILE#bulk-{i:03d}"
        _add_slot_signup_direct(eid_big, "SLOT#big", pid, "2026-10-10T23:00:00Z")
        big_entries.append({"slotId": "SLOT#big", "profileId": pid, "actualMinutes": 10})
    _set_now(monkeypatch, "2026-10-10T23:30:00Z")
    with pytest.raises(AppError) as e_cap_tx:
        signups_ops.confirm_show_and_sell_work(_ev_req(eid_big, {"entries": big_entries}))
    _expect_error(e_cap_tx, ErrorCode.CONFLICT, "OPERATION_TOO_LARGE")
    assert _ev_item(eid_big)["version"] == 1  # unchanged (atomic failure before commit)


def _set_alloc(eid: str, allocs: Any, *, ver: int, extra: dict[str, Any] | None = None) -> HttpResponse:
    body: dict[str, Any] = {"expectedVersion": ver, "allocations": allocs}
    if extra:
        body.update(extra)
    return signups_ops.set_event_allocations(_ev_req(eid, body, method="PUT"))


def test_full_catalog_remaining_qty_allocations_and_movements() -> None:
    _seed_base()
    _seed_stock(UC_1, CARAMEL, 20)
    _seed_stock(UC_1, BUTTER, 10)
    # Event starts with only CARAMEL in productIds.
    ev = _create_event(products=[CARAMEL])
    eid = ev["showAndSellId"]
    # Seed ALLOC_GUARD#BUTTER row so _prefetch_balances_and_guards hits guard branch in _store_bal_or_guard.
    _ledger().put_item(Item={"pk": UC_1, "sk": f"ALLOC_GUARD#{BUTTER}", "productId": BUTTER, "version": 1})

    # Fresh remainingQty increase on CARAMEL (6) and BUTTER (4, not initially in productIds -> auto-union!).
    r1 = _set_alloc(
        eid,
        [{"productId": CARAMEL, "remainingQty": 6}, {"productId": BUTTER, "remainingQty": 4, "allocatedQty": 999}],
        ver=1,
        extra={"idempotencyKey": "alloc-k1"},
    )
    assert r1.status_code == 200
    b1 = _payload(r1)
    assert b1["event"]["productIds"] == [CARAMEL, BUTTER] and b1["event"]["version"] == 2
    assert b1["warnings"] == [] and b1["overAssignmentWarnings"] == []
    by_p1 = {a["productId"]: a for a in b1["allocations"]}
    assert by_p1[CARAMEL]["allocatedQty"] == 6 and by_p1[CARAMEL]["remainingQty"] == 6
    assert by_p1[BUTTER]["remainingQty"] == 4  # remainingQty takes precedence over allocatedQty 999
    a_c = _ledger_item(UC_1, f"ALLOC#{CARAMEL}#{eid}")
    assert a_c["version"] == 1 and a_c["status"] == "OPEN"

    # MOV rows: two EVENT_ASSIGN positive deltas (+6, +4), both with showAndSellId.
    movs1 = _mov_rows(UC_1, eid)
    assert len(movs1) == 2 and all(m["movementType"] == "EVENT_ASSIGN" for m in movs1)
    assert sorted(m["quantityDelta"] for m in movs1) == [4, 6]

    # Idempotency replay on set_event_allocations -> exact same payload, no version/MOV change.
    r1_rep = _set_alloc(
        eid,
        [{"productId": CARAMEL, "remainingQty": 6}, {"productId": BUTTER, "remainingQty": 4, "allocatedQty": 999}],
        ver=1,
        extra={"idempotencyKey": "alloc-k1"},
    )
    assert _payload(r1_rep) == b1 and _ev_item(eid)["version"] == 2 and len(_mov_rows(UC_1, eid)) == 2

    # Idempotent remainingQty target equal to current -> NO alloc version bump and NO new MOV# rows (event version still bumps once).
    assert _set_alloc(eid, [{"productId": CARAMEL, "remainingQty": 6}], ver=2).status_code == 200
    a_c_noop = _ledger_item(UC_1, f"ALLOC#{CARAMEL}#{eid}")
    assert a_c_noop["version"] == 1 and len(_mov_rows(UC_1, eid)) == 2 and _ev_item(eid)["version"] == 3

    # Increase CARAMEL to 10 -> allocatedQty +4 (6->10), releasedQty unchanged, EVENT_ASSIGN +4.
    assert _set_alloc(eid, [{"productId": CARAMEL, "remainingQty": 10}], ver=3).status_code == 200
    a_c_inc = _ledger_item(UC_1, f"ALLOC#{CARAMEL}#{eid}")
    assert a_c_inc["allocatedQty"] == 10 and a_c_inc["remainingQty"] == 10 and a_c_inc["releasedQty"] == 0

    # Decrease CARAMEL to 4 -> allocatedQty stays 10, releasedQty +6, remainingQty 4, EVENT_RELEASE -6.
    assert _set_alloc(eid, [{"productId": CARAMEL, "remainingQty": 4}], ver=4).status_code == 200
    a_c_dec = _ledger_item(UC_1, f"ALLOC#{CARAMEL}#{eid}")
    assert (
        a_c_dec["allocatedQty"] == 10
        and a_c_dec["releasedQty"] == 6
        and a_c_dec["remainingQty"] == 4
        and a_c_dec["status"] == "OPEN"
    )
    rel_m = [m for m in _mov_rows(UC_1, eid) if m["movementType"] == "EVENT_RELEASE"]
    assert len(rel_m) == 1 and rel_m[0]["quantityDelta"] == -6

    # Decrease CARAMEL to 0 -> status RELEASED, releasedQty 10, remainingQty 0, EVENT_RELEASE -4.
    _set_alloc(eid, [{"productId": CARAMEL, "remainingQty": 0}], ver=5)
    a_c_zero = _ledger_item(UC_1, f"ALLOC#{CARAMEL}#{eid}")
    assert (
        a_c_zero["status"] == "RELEASED"
        and a_c_zero["releasedQty"] == 10
        and a_c_zero["remainingQty"] == 0
        and a_c_zero["allocatedQty"] == 10
    )

    # Idempotent target 0 on RELEASED row -> no-op, ALLOC# version unchanged (still 4), no new MOV.
    _set_alloc(eid, [{"productId": CARAMEL, "remainingQty": 0}], ver=6)
    assert _ledger_item(UC_1, f"ALLOC#{CARAMEL}#{eid}")["version"] == a_c_zero["version"]
    mov_count_before_reopen = len(_mov_rows(UC_1, eid))

    # Reopen from RELEASED with target 5 -> status OPEN, allocatedQty 15 (10+5), releasedQty 10 preserved -> alloc-rel = 5 rem invariant.
    _set_alloc(eid, [{"productId": CARAMEL, "remainingQty": 5}], ver=7)
    a_c_re = _ledger_item(UC_1, f"ALLOC#{CARAMEL}#{eid}")
    assert (
        a_c_re["status"] == "OPEN"
        and a_c_re["allocatedQty"] == 15
        and a_c_re["releasedQty"] == 10
        and a_c_re["remainingQty"] == 5
    )
    assert len(_mov_rows(UC_1, eid)) == mov_count_before_reopen + 1

    # Fresh target 0 with NO existing ALLOC# row -> synthetic zero response row and NO DB row written.
    ev_z = _create_event(products=[CARAMEL, BUTTER, CHOC])["showAndSellId"]
    r_z = _set_alloc(ev_z, [{"productId": CHOC, "remainingQty": 0}], ver=1)
    z_row = _payload(r_z)["allocations"][0]
    assert z_row["allocatedQty"] == 0 and z_row["remainingQty"] == 0 and z_row["soldQty"] == 0
    assert _ledger_item(UC_1, f"ALLOC#{CHOC}#{ev_z}") is None

    # Legacy allocatedQty fallback (remainingQty omitted): fresh, no-op, below-sold 409, stale window non-noop with delta 0 MOV skip.
    _seed_stock(UC_1, BUTTER, 10)
    r_leg = _set_alloc(eid, [{"productId": BUTTER, "allocatedQty": 8}], ver=8)
    b_leg = _payload(r_leg)["allocations"][0]
    assert b_leg["allocatedQty"] == 8 and b_leg["remainingQty"] == 8
    # Exact legacy repeat -> _is_noop_alloc True -> no ALLOC version bump.
    leg_ver = _ledger_item(UC_1, f"ALLOC#{BUTTER}#{eid}")["version"]
    assert _set_alloc(eid, [{"productId": BUTTER, "allocatedQty": 8}], ver=9).status_code == 200
    assert _ledger_item(UC_1, f"ALLOC#{BUTTER}#{eid}")["version"] == leg_ver
    # Craft legacy stale-window row with allocatedQty=5, remainingQty=5, sold=0 -> _is_noop_alloc False (startAt mismatch) but delta rem 0 -> no MOV.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"ALLOC#{BUTTER}#{eid}",
            "productId": BUTTER,
            "showAndSellId": eid,
            "startAt": "2020-01-01T00:00:00Z",
            "endAt": "2020-01-01T01:00:00Z",
            "status": "OPEN",
            "allocatedQty": 5,
            "soldQty": 0,
            "releasedQty": 0,
            "remainingQty": 5,
            "version": 3,
        }
    )
    mv_before = len(_mov_rows(UC_1, eid))
    _set_alloc(eid, [{"productId": BUTTER, "allocatedQty": 5}], ver=10)
    assert (
        len(_mov_rows(UC_1, eid)) == mv_before
        and _ledger_item(UC_1, f"ALLOC#{BUTTER}#{eid}")["startAt"] == _ev_item(eid)["startAt"]
    )
    # Legacy decrease (qty 5 -> 2, delta negative) -> EVENT_RELEASE MOV with negative delta.
    _set_alloc(eid, [{"productId": BUTTER, "allocatedQty": 2}], ver=11)
    assert _ledger_item(UC_1, f"ALLOC#{BUTTER}#{eid}")["allocatedQty"] == 2

    # Validation errors on allocations: non-list, empty list, non-dict entry, unknown pid, duplicate pid, negative remainingQty/allocatedQty, missing both.
    bad_alloc_bodies = [
        "bad",
        [],
        ["bad"],
        [{"productId": "PRODUCT#nope", "remainingQty": 1}],
        [{"productId": CARAMEL, "remainingQty": 1}, {"productId": CARAMEL, "remainingQty": 2}],
        [{"productId": CARAMEL, "remainingQty": -1}],
        [{"productId": CARAMEL, "allocatedQty": -1}],
        [{"productId": CARAMEL}],
    ]
    cur_v = _ev_item(eid)["version"]
    for raw_a in bad_alloc_bodies:
        with pytest.raises(AppError) as e_av:
            _set_alloc(eid, raw_a, ver=cur_v)
        _expect_error(e_av, ErrorCode.INVALID_INPUT)
    # Direct _parse_alloc_entry middle-or branch (pid in valid, allowed_product_ids excludes pid).
    with pytest.raises(AppError) as e_mid_or:
        signups_ops._parse_alloc_entry({"productId": CARAMEL, "remainingQty": 1}, {CARAMEL: {}}, [], set())
    _expect_error(e_mid_or, ErrorCode.INVALID_INPUT)
    assert (
        signups_ops._mov_for_delta(0) is None
        and signups_ops._mov_for_delta(3) == ("EVENT_ASSIGN", 3)
        and signups_ops._mov_for_delta(-3) == ("EVENT_RELEASE", -3)
    )
    assert signups_ops._open_rem(None) == 0 and signups_ops._open_rem({"status": "RELEASED", "remainingQty": 9}) == 0

    # Status gates: REOPENED/ACTIVE/ENDED allowed, FINALIZED/CANCELLED -> 409 EVENT_STATUS_DISALLOWS_ALLOCATION.
    for st in ("FINALIZED", "CANCELLED"):
        e_t = _create_event()["showAndSellId"]
        _set_ev(e_t, status=st)
        with pytest.raises(AppError) as e_ag:
            _set_alloc(e_t, [{"productId": CARAMEL, "remainingQty": 1}], ver=1)
        _expect_error(e_ag, ErrorCode.CONFLICT, "EVENT_STATUS_DISALLOWS_ALLOCATION")
    for st in ("ACTIVE", "ENDED", "REOPENED"):
        e_ok_st = _create_event()["showAndSellId"]
        _set_ev(e_ok_st, status=st)
        assert _set_alloc(e_ok_st, [{"productId": CARAMEL, "remainingQty": 1}], ver=1).status_code == 200

    # Version mismatch on set_event_allocations -> 409 VERSION_MISMATCH.
    with pytest.raises(AppError) as e_avm:
        _set_alloc(eid, [{"productId": CARAMEL, "remainingQty": 1}], ver=999)
    _expect_error(e_avm, ErrorCode.CONFLICT, "VERSION_MISMATCH")


def test_alloc_sweep_line_sequential_warnings_and_seeded_sold() -> None:
    _seed_base()
    _seed_stock(UC_1, CARAMEL, 5)
    _seed_stock(UC_1, BUTTER, 2, sold=1)  # sellable = 1
    _seed_stock(UC_1, CHOC, 4, sold=6)  # negative sellable (-2)

    # Non-overlapping sequential over-assignment: other event OPEN alloc 4 on CARAMEL in non-overlapping window, ours 4 -> concurrent peak 4 <= 5 ok, sequential total 8 > 5 -> warning.
    ev_other = _create_event(start="2026-10-10T20:00:00Z", end="2026-10-10T21:00:00Z")["showAndSellId"]
    _set_alloc_raw(UC_1, CARAMEL, ev_other, 4, 0, 0, "OPEN", start="2026-10-10T20:00:00Z", end="2026-10-10T21:00:00Z")
    # Non-OPEN alloc on other event for same product and OPEN alloc missing productId to cover _other_open_windows filter branches.

    ev_mine = _create_event(start="2026-10-10T15:00:00Z", end="2026-10-10T18:00:00Z")["showAndSellId"]
    r_seq = _set_alloc(ev_mine, [{"productId": CARAMEL, "remainingQty": 4}], ver=1)
    b_seq = _payload(r_seq)
    assert (
        len(b_seq["warnings"]) == 1
        and b_seq["warnings"][0]["code"] == "SEQUENTIAL_OVER_ASSIGNMENT"
        and b_seq["warnings"][0]["overage"] == 3
    )
    assert (
        len(b_seq["overAssignmentWarnings"]) == 1
        and b_seq["overAssignmentWarnings"][0]["assigned"] == 8
        and b_seq["overAssignmentWarnings"][0]["overage"] == 3
    )
    # GET load_event_detail preserves UC-wide assignedOpenQty=8, overage=3, own remainingQty=4, and 1 warning.
    d_seq = _payload(events_ops.get_show_and_sell(_ev_req(ev_mine, method="GET")))
    c_seq = next(p for p in d_seq["products"] if p["productId"] == CARAMEL)
    assert c_seq["assignedOpenQty"] == 8 and c_seq["assignmentOverageQty"] == 3 and c_seq["remainingQty"] == 4
    assert len(d_seq["overAssignmentWarnings"]) == 1 and d_seq["overAssignmentWarnings"][0]["overage"] == 3

    # Re-check exact 6 + 6 > 10 with no-op PUT and RELEASED sibling ignored.
    _seed_stock(UC_1, BUTTER, 10)
    ev_m = _create_event(start="2026-10-11T15:00:00Z", end="2026-10-11T17:00:00Z")["showAndSellId"]
    ev_a = _create_event(start="2026-10-11T19:00:00Z", end="2026-10-11T21:00:00Z")["showAndSellId"]
    ev_rel = _create_event(start="2026-10-11T22:00:00Z", end="2026-10-11T23:00:00Z")["showAndSellId"]
    _set_alloc_raw(UC_1, BUTTER, ev_rel, 5, 0, 5, "RELEASED", start="2026-10-11T22:00:00Z", end="2026-10-11T23:00:00Z")
    assert _set_alloc(ev_m, [{"productId": BUTTER, "remainingQty": 6}], ver=1).status_code == 200
    r_a = _payload(_set_alloc(ev_a, [{"productId": BUTTER, "remainingQty": 6}], ver=1))
    assert (
        len(r_a["overAssignmentWarnings"]) == 1
        and r_a["overAssignmentWarnings"][0]["assigned"] == 12
        and r_a["overAssignmentWarnings"][0]["overage"] == 2
    )
    d_a = _payload(events_ops.get_show_and_sell(_ev_req(ev_a, method="GET")))
    b_a = next(p for p in d_a["products"] if p["productId"] == BUTTER)
    assert b_a["assignedOpenQty"] == 12 and b_a["assignmentOverageQty"] == 2 and b_a["remainingQty"] == 6
    butter_warns = [w for w in d_a["overAssignmentWarnings"] if w["productId"] == BUTTER]
    assert len(butter_warns) == 1 and butter_warns[0]["overage"] == 2
    # No-op PUT preserves UC-wide over-assignment warning.
    r_noop = _payload(_set_alloc(ev_a, [{"productId": BUTTER, "remainingQty": 6}], ver=2))
    assert len(r_noop["overAssignmentWarnings"]) == 1 and r_noop["overAssignmentWarnings"][0]["overage"] == 2

    # Concurrent overlap exceeding sellable: third event overlapping ours with CARAMEL rem 2 -> peak 4+2=6 > sellable 5 -> 409 CONCURRENT_OVER_ASSIGNMENT.
    ev_conc = _create_event(start="2026-10-10T16:00:00Z", end="2026-10-10T17:00:00Z")["showAndSellId"]
    _set_alloc_raw(UC_1, CARAMEL, ev_conc, 2, 0, 0, "OPEN", start="2026-10-10T16:00:00Z", end="2026-10-10T17:00:00Z")
    # Already existing row with rem 4 and concurrent peak 4+2=6 > 5 -> _check_alloc_win raises 409 (plan is delta 0 no-op? plan None skips check!)
    # Use a fresh event overlapping 16:00-17:00 with target rem 4 to force non-noop check with concurrent peak 6 > 5.
    ev_conc2 = _create_event(start="2026-10-10T16:00:00Z", end="2026-10-10T17:00:00Z")["showAndSellId"]
    with pytest.raises(AppError) as e_conc2:
        _set_alloc(ev_conc2, [{"productId": CARAMEL, "remainingQty": 4}], ver=1)
    _expect_error(e_conc2, ErrorCode.CONFLICT, "CONCURRENT_OVER_ASSIGNMENT")
    # Also assert the earlier non-noop branch: move ev_conc2 alloc to target 5? Not needed — e_conc2 covers 738.

    # bal_item is None branch in _write_alloc_guards: existing OPEN alloc on product with NO BAL row -> decrease to remainingQty 0 writes & skips BAL CAS.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"ALLOC#PRODUCT#nobal#{ev_mine}",
            "productId": "PRODUCT#nobal",
            "showAndSellId": ev_mine,
            "status": "OPEN",
            "allocatedQty": 3,
            "remainingQty": 3,
            "soldQty": 0,
            "releasedQty": 0,
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:00:00Z",
            "version": 1,
        }
    )
    # productId "PRODUCT#nobal" not in catalog -> set_event_allocations validates pid in prods! So seed product into catalog without BAL row instead.
    cat_item = _catalogs().get_item(Key={"catalogId": CAT_1})["Item"]
    cat_item["products"].append({"productId": "PRODUCT#nobal", "productName": "NoBalance", "priceCents": 1000})
    _catalogs().put_item(Item=cat_item)
    r_nb = _set_alloc(ev_mine, [{"productId": "PRODUCT#nobal", "remainingQty": 0}], ver=2)
    assert r_nb.status_code == 200 and _payload(r_nb)["allocations"][0]["status"] == "RELEASED"

    # Seeded sold on REOPENED / ACTIVE / ENDED with new product pid not in by_pid + legacy floor check below seeded sold.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{ev_mine}#SALE#seed",
            "saleId": "SALE#seed",
            "showAndSellId": ev_mine,
            "unitCampaignId": UC_1,
            "status": "ACTIVE",
            "saleAt": "t",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 2}, {"productId": CARAMEL, "immediateQty": 1}],
        }
    )
    # Also VOIDED sale ignored by common.sold_immediate_by_product.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{ev_mine}#SALE#void",
            "saleId": "SALE#void",
            "showAndSellId": ev_mine,
            "unitCampaignId": UC_1,
            "status": "VOIDED",
            "saleAt": "t",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 50}],
        }
    )
    # ev_mine already has CARAMEL ALLOC# row so CARAMEL is in by_pid -> use CHOC (new product not in by_pid) for _seeded_sold query, or delete CARAMEL alloc row.
    _ledger().delete_item(Key={"pk": UC_1, "sk": f"ALLOC#{CARAMEL}#{ev_mine}"})
    _set_ev(ev_mine, status="REOPENED")
    _seed_stock(UC_1, CARAMEL, 10)
    r_seed = _set_alloc(ev_mine, [{"productId": CARAMEL, "allocatedQty": 5}], ver=_ev_item(ev_mine)["version"])
    assert (
        _payload(r_seed)["allocations"][0]["soldQty"] == 3 and _payload(r_seed)["allocations"][0]["remainingQty"] == 2
    )

    # Legacy allocatedQty below sold on new product -> ALLOCATION_BELOW_SOLD 409.
    _seed_stock(UC_1, CHOC, 10, sold=2)
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SALE#{ev_mine}#SALE#choc",
            "saleId": "SALE#choc",
            "showAndSellId": ev_mine,
            "unitCampaignId": UC_1,
            "status": "ACTIVE",
            "saleAt": "t",
            "lineItems": [{"productId": CHOC, "immediateQty": 2}],
        }
    )
    with pytest.raises(AppError) as e_floor:
        _set_alloc(ev_mine, [{"productId": CHOC, "allocatedQty": 1}], ver=_ev_item(ev_mine)["version"])
    _expect_error(e_floor, ErrorCode.CONFLICT, "ALLOCATION_BELOW_SOLD")

    # All pids already in by_pid on ACTIVE/ENDED/REOPENED -> _seeded_sold_for_entries returns {} early (second if True branch).
    r_all_existing = _set_alloc(ev_mine, [{"productId": CARAMEL, "remainingQty": 2}], ver=_ev_item(ev_mine)["version"])
    assert r_all_existing.status_code == 200 and _payload(r_all_existing)["allocations"][0]["soldQty"] == 3
