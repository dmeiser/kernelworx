from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import boto3
import pytest

from src.domain import show_and_sell as ss
from src.handlers import rest_show_and_sell, show_sell_finalize_ops, show_sell_sales_ops
from src.handlers import show_sell_common as common
from src.storage import unit_ledger as ledger
from src.storage.uow import TransactUnitOfWork
from src.utils.errors import AppError, ErrorCode
from src.utils.http_router import HttpRequest
from tests.unit.table_schemas import TABLE_NAMES

ADMIN_SUB = "p92b-admin"
UNIT_ID = "UNIT#u-p92b"
UC_PK = "UC#uc-p92b"
CAT_ID = "CATALOG#cat-p92b"
CARAMEL = "PRODUCT#caramel"
BUTTER = "PRODUCT#butter"
CHOC = "PRODUCT#choc"
ALMOND = "PRODUCT#almond"
PLAIN = "PRODUCT#plain"

AVERY = "PROFILE#avery"
BLAKE = "PROFILE#blake"
CHARLIE = "PROFILE#charlie"
DEVON = "PROFILE#devon"
EMERY = "PROFILE#emery"
CAMP_A = "CAMPAIGN#camp-a"
CAMP_B = "CAMPAIGN#camp-b"
CAMP_C = "CAMPAIGN#camp-c"
CAMP_D = "CAMPAIGN#camp-d"

START = "2026-10-10T15:00:00Z"
END = "2026-10-10T18:00:00Z"
NOW_ACTIVE = "2026-10-10T16:00:00Z"


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any) -> None:
    pass


def _tbl(name: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(name)


def _ledger_tbl() -> Any:
    return _tbl(TABLE_NAMES["unit_campaign_ledger"])


def _units_tbl() -> Any:
    return _tbl(TABLE_NAMES["units"])


def _set_clock(monkeypatch: pytest.MonkeyPatch, iso_dt: str) -> None:
    dt = datetime.fromisoformat(iso_dt.replace("Z", "+00:00")).astimezone(UTC)
    monkeypatch.setattr(common, "now_utc", lambda: dt)


def _seed_stock(pid: str, physical: int, *, sold: int = 0) -> None:
    _ledger_tbl().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"BAL#{pid}",
            "productId": pid,
            "kernelPhysicalQty": physical,
            "soldInPossessionQty": sold,
            "councilOnOrderQty": 0,
            "version": 1,
        }
    )


def _seed_member(pid: str, cid: str, name: str | None, *, status: str = "ACTIVE") -> None:
    item: dict[str, Any] = {
        "pk": UC_PK,
        "sk": f"MEMBER#{pid}",
        "unitCampaignId": UC_PK,
        "unitId": UNIT_ID,
        "profileId": pid,
        "profileOwnerAccountId": f"ACCOUNT#owner-{pid}",
        "campaignId": cid,
        "status": status,
        "version": 1,
    }
    if name is not None:
        item["sellerName"] = name
    _units_tbl().put_item(Item=item)


def _seed_base(split_default: str = "EQUAL") -> None:
    _units_tbl().put_item(
        Item={
            "pk": UNIT_ID,
            "sk": "METADATA",
            "unitId": UNIT_ID,
            "displayName": "Pack 900",
            "timezone": "America/Denver",
            "splitDefault": split_default,
            "paymentMethods": [
                {
                    "paymentMethodId": "pm-venmo",
                    "displayName": "Venmo Pack",
                    "normalizedName": "venmo pack",
                    "isActive": True,
                    "version": 1,
                }
            ],
        }
    )
    _units_tbl().put_item(
        Item={
            "pk": UNIT_ID,
            "sk": f"GRANT#ACCOUNT#{ADMIN_SUB}",
            "unitId": UNIT_ID,
            "accountId": f"ACCOUNT#{ADMIN_SUB}",
            "role": "UNIT_ADMIN",
        }
    )
    _units_tbl().put_item(
        Item={
            "pk": UC_PK,
            "sk": "METADATA",
            "unitCampaignId": UC_PK,
            "unitId": UNIT_ID,
            "catalogId": CAT_ID,
            "isActive": True,
            "version": 1,
        }
    )
    _tbl(TABLE_NAMES["catalogs"]).put_item(
        Item={
            "catalogId": CAT_ID,
            "products": [
                {"productId": CARAMEL, "productName": "Caramel", "priceCents": 3000},
                {"productId": BUTTER, "productName": "Butter", "priceCents": 2000},
                {"productId": CHOC, "productName": "Chocolate", "priceCents": 2500},
                {"productId": ALMOND, "productName": "Almond", "priceCents": 4000},
                {"productId": PLAIN, "priceCents": 1000},
            ],
        }
    )
    _seed_member(AVERY, CAMP_A, "Avery")
    _seed_member(BLAKE, CAMP_B, "Blake")
    _seed_member(CHARLIE, CAMP_C, "Charlie")
    _seed_member(DEVON, CAMP_D, None)


def _req(
    method: str,
    path: str,
    *,
    sub: str | None = ADMIN_SUB,
    path_params: dict[str, str] | None = None,
    query_params: dict[str, str] | None = None,
    body: Any = None,
    email: str | None = "admin@example.com",
) -> HttpRequest:
    claims: dict[str, Any] = {"sub": sub, "token_use": "id", "mfa": False} if sub else {}
    if email is not None:
        claims["email"] = email
    return HttpRequest(
        method=method,
        path=path,
        raw_path=path,
        path_params=path_params or {},
        query_params=query_params or {},
        headers={"content-type": "application/json", "x-requested-with": "fetch"},
        json_body=body,
        body_raw="" if body is None else json.dumps(body),
        claims=claims,
        caller_sub=sub,
        caller_account_id=f"ACCOUNT#{sub}" if sub else None,
        is_admin=False,
        has_mfa=False,
        is_htmx=False,
        request_id="req-p92b",
    )


def _call(
    method: str,
    path: str,
    *,
    body: Any = None,
    query: dict[str, str] | None = None,
    sub: str | None = ADMIN_SUB,
    email: str | None = "admin@example.com",
) -> tuple[int, dict[str, Any]]:
    claims: dict[str, Any] = {"sub": sub, "token_use": "id", "mfa": False} if sub else {}
    if email is not None:
        claims["email"] = email
    event = {
        "httpMethod": method,
        "path": path,
        "headers": {"content-type": "application/json", "x-requested-with": "fetch"},
        "queryStringParameters": query or {},
        "body": json.dumps(body) if body is not None else "",
        "requestContext": {"requestId": "req-p92b", "authorizer": {"claims": claims}},
    }
    resp = rest_show_and_sell.lambda_handler(event, None)
    return resp["statusCode"], json.loads(resp["body"])


def _ev_item(eid: str) -> dict[str, Any]:
    return dict(_ledger_tbl().get_item(Key={"pk": UC_PK, "sk": eid})["Item"])


def _ev_ver(eid: str) -> int:
    return int(_ev_item(eid)["version"])


def _get_item(sk: str) -> dict[str, Any] | None:
    got = _ledger_tbl().get_item(Key={"pk": UC_PK, "sk": sk}).get("Item")
    return dict(got) if got is not None else None


def _create_event(
    monkeypatch: pytest.MonkeyPatch,
    *,
    start: str = START,
    end: str = END,
    clock: str = NOW_ACTIVE,
    we_owe: bool = False,
    products: list[str] | None = None,
    split_method: str = "EQUAL",
    location: str = "Booth One",
) -> str:
    _set_clock(monkeypatch, clock)
    body: dict[str, Any] = {
        "locationName": location,
        "startAt": start,
        "endAt": end,
        "weOweEnabled": we_owe,
        "productIds": products if products is not None else [CARAMEL, BUTTER],
        "splitMethod": split_method,
        "slots": [{"slotId": "SLOT#s1", "label": "Shift", "startAt": start, "endAt": end, "capacity": 8}],
    }
    st, resp = _call("POST", f"/api/v1/show-and-sells/unit-campaigns/{quote(UC_PK, safe='')}", body=body)
    assert st == 201, resp
    return str(resp["event"]["showAndSellId"])


def _set_alloc(eid: str, entries: list[dict[str, Any]], *, expected_version: int | None = None) -> dict[str, Any]:
    ver = _ev_ver(eid) if expected_version is None else expected_version
    st, resp = _call(
        "PUT",
        f"/api/v1/show-and-sells/{quote(eid, safe='')}/allocations",
        body={"expectedVersion": ver, "allocations": entries},
    )
    assert st == 200, resp
    return resp


def _signup(eid: str, pid: str, minutes: int | None = None, *, slot_id: str = "SLOT#s1") -> str:
    st, resp = _call(
        "POST",
        f"/api/v1/show-and-sells/{quote(eid, safe='')}/slots/{quote(slot_id, safe='')}/signups",
        body={"profileId": pid},
    )
    assert st == 201, resp
    if minutes is not None:
        st_w, resp_w = _call(
            "PUT",
            f"/api/v1/show-and-sells/{quote(eid, safe='')}/slots/{quote(slot_id, safe='')}/signups/{quote(pid, safe='')}/work",
            body={"actualMinutes": minutes},
        )
        assert st_w == 200, resp_w
    return pid


def _create_sale(
    eid: str,
    lines: list[dict[str, Any]],
    *,
    payment: str = "Cash",
    body_extra: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    body: dict[str, Any] = {
        "expectedVersion": _ev_ver(eid),
        "paymentMethod": payment,
        "lineItems": lines,
    }
    if body_extra:
        body.update(body_extra)
    return _call("POST", f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales", body=body)


def _mov_items(eid: str | None = None, movement_type: str | None = None) -> list[dict[str, Any]]:
    rows = ledger.query_ledger_prefix(UC_PK, "MOV#")
    return [
        dict(r)
        for r in rows
        if (eid is None or r.get("showAndSellId") == eid)
        and (movement_type is None or r.get("movementType") == movement_type)
    ]


def test_create_sale_caps_with_we_owe_enabled_and_product_union(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CARAMEL, 20)
    _seed_stock(ALMOND, 20)
    _seed_stock(PLAIN, 20)
    eid = _create_event(monkeypatch, we_owe=True, products=[CARAMEL])
    _set_alloc(eid, [{"productId": CARAMEL, "allocatedQty": 3}])

    st_cap, cap_err = _create_sale(
        eid, [{"productId": CARAMEL, "immediateQty": 4, "weOweQty": 2}], body_extra={"buyerName": "Sam"}
    )
    assert st_cap == 409 and cap_err["error"]["code"] == ErrorCode.CONFLICT
    assert (
        "We Owe" in cap_err["error"]["message"]
        and cap_err["error"]["details"]["subcode"] == "EXCEEDS_REMAINING_ALLOCATION"
    )

    st_no_alloc, _ = _create_sale(eid, [{"productId": ALMOND, "immediateQty": 1, "weOweQty": 0}])
    assert st_no_alloc == 409

    st_ok, ok = _create_sale(
        eid,
        [
            {"productId": CARAMEL, "immediateQty": 2, "weOweQty": 1},
            {"productId": ALMOND, "immediateQty": 0, "weOweQty": 2},
            {"productId": PLAIN, "immediateQty": 0, "weOweQty": 1},
        ],
        body_extra={"buyerName": "Sam"},
    )
    assert st_ok == 201, ok
    assert ok["sale"]["saleAt"] == NOW_ACTIVE
    assert ok["productIds"] == [CARAMEL, ALMOND, PLAIN]
    assert _ev_item(eid)["productIds"] == [CARAMEL, ALMOND, PLAIN]
    assert ok["sale"]["lineItems"][1]["productNameSnapshot"] == "Almond"
    names = {ln["productId"]: ln["productNameSnapshot"] for ln in ok["sale"]["lineItems"]}
    assert names[PLAIN] == PLAIN

    # Omitted saleAt clamps to endAt when now is after window, and startAt when before.
    eid_ended = _create_event(
        monkeypatch, start=START, end=END, clock="2026-10-10T20:00:00Z", we_owe=True, products=[CARAMEL]
    )
    _set_alloc(eid_ended, [{"productId": CARAMEL, "allocatedQty": 5}])
    st_cl, clamp_hi = _create_sale(eid_ended, [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}])
    assert st_cl == 201 and clamp_hi["sale"]["saleAt"] == END
    st_exp, exp_res = _create_sale(
        eid_ended,
        [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        body_extra={"saleAt": "2026-10-10T16:30:00+00:00"},
    )
    assert st_exp == 201 and exp_res["sale"]["saleAt"] == "2026-10-10T16:30:00Z"

    eid_morn = _create_event(
        monkeypatch,
        start="2026-10-10T11:00:00Z",
        end="2026-10-10T12:00:00Z",
        clock="2026-10-10T10:00:00Z",
    )
    st_sch, _ = _create_sale(eid_morn, [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}])
    assert st_sch == 409


def test_sale_sellable_stock_cap_and_create_replay_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CARAMEL, 10)
    eid = _create_event(monkeypatch, we_owe=True, products=[CARAMEL])
    _set_alloc(eid, [{"productId": CARAMEL, "allocatedQty": 5}])
    # Reduce physical stock directly after allocation: alloc cap (5) allows 4, sellable stock (3) rejects.
    _seed_stock(CARAMEL, 3)
    st_sell, sell_err = _create_sale(eid, [{"productId": CARAMEL, "immediateQty": 4, "weOweQty": 0}])
    assert st_sell == 409 and sell_err["error"]["details"]["subcode"] == "INSUFFICIENT_SELLABLE_STOCK"

    body = {
        "expectedVersion": _ev_ver(eid),
        "paymentMethod": "Cash",
        "lineItems": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        "idempotencyKey": "create-1",
    }
    st1, r1 = _call("POST", f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales", body=body)
    st2, r2 = _call("POST", f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales", body=body)
    assert st1 == 201 and st2 == 201 and r1 == r2

    # Missing caller auth + non-dict body
    assert _call("POST", f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales", body=body, sub=None)[0] == 401
    assert _call("POST", f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales", body="bad")[0] == 400

    # Unknown catalog product is rejected even with auto-union allowed
    st_unknown, _ = _create_sale(
        eid, [{"productId": "PRODUCT#nope", "immediateQty": 0, "weOweQty": 1}], body_extra={"buyerName": "B"}
    )
    assert st_unknown == 400


def test_update_sale_reason_sale_at_prior_revisions_and_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CARAMEL, 20)
    _seed_stock(CHOC, 20)
    eid = _create_event(monkeypatch, we_owe=True, products=[CARAMEL])
    _set_alloc(eid, [{"productId": CARAMEL, "allocatedQty": 6}])
    _, s1 = _create_sale(
        eid, [{"productId": CARAMEL, "immediateQty": 2, "weOweQty": 0}], body_extra={"saleAt": "2026-10-10T15:30:00Z"}
    )
    sale_id = str(s1["sale"]["saleId"])
    lid = str(s1["sale"]["lineItems"][0]["lineItemId"])
    enc_e, enc_s = quote(eid, safe=""), quote(sale_id, safe="")
    path = f"/api/v1/show-and-sells/{enc_e}/sales/{enc_s}"

    for bad_reason in (None, "", "   ", 123, "x" * 501):
        body: dict[str, Any] = {
            "expectedVersion": _ev_ver(eid),
            "paymentMethod": "Cash",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 2, "weOweQty": 0}],
        }
        if bad_reason is not None:
            body["reason"] = bad_reason
        st_bad, err_bad = _call("PUT", path, body=body)
        assert st_bad == 400 and err_bad["error"]["code"] == ErrorCode.INVALID_INPUT

    st_keep, keep = _call(
        "PUT",
        path,
        body={
            "expectedVersion": _ev_ver(eid),
            "paymentMethod": "Cash",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 3, "weOweQty": 0}],
            "reason": "  Buyer added a bar  ",
        },
    )
    assert st_keep == 200 and keep["sale"]["saleAt"] == "2026-10-10T15:30:00Z"
    revs = keep["sale"]["priorRevisions"]
    assert len(revs) == 1 and revs[0]["reason"] == "Buyer added a bar"
    assert revs[0]["editedByAccountId"] == f"ACCOUNT#{ADMIN_SUB}" and revs[0]["revision"] == 1
    assert revs[0]["editedAt"] and "lineItems" in revs[0] and "paymentMethodSnapshot" in revs[0]
    assert keep["sale"]["lineItems"][0]["lineItemId"] == lid

    st_cap_up, cap_up_err = _call(
        "PUT",
        path,
        body={
            "expectedVersion": _ev_ver(eid),
            "reason": "Too many",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 7, "weOweQty": 0}],
        },
    )
    assert st_cap_up == 409 and cap_up_err["error"]["details"]["subcode"] == "EXCEEDS_REMAINING_ALLOCATION"
    assert cap_up_err["error"]["details"]["productId"] == CARAMEL

    st_alm_cap, _ = _call(
        "PUT",
        path,
        body={
            "expectedVersion": _ev_ver(eid),
            "reason": "Unallocated immediate",
            "paymentMethod": "Cash",
            "lineItems": [
                {"productId": CARAMEL, "immediateQty": 3, "weOweQty": 0},
                {"productId": ALMOND, "immediateQty": 1, "weOweQty": 0},
            ],
        },
    )
    assert st_alm_cap == 409

    # Auto-union a catalog product (CHOC) not in event.productIds via update_sale; reduce CARAMEL immediate to 2.
    st_ch, ch_ok = _call(
        "PUT",
        path,
        body={
            "expectedVersion": _ev_ver(eid),
            "reason": "Add chocolate we owe",
            "paymentMethod": "Cash",
            "saleAt": "2026-10-10T16:45:00Z",
            "lineItems": [
                {"lineItemId": lid, "productId": CARAMEL, "immediateQty": 2, "weOweQty": 0},
                {"productId": CHOC, "immediateQty": 0, "weOweQty": 1},
            ],
            "buyerName": "New Buyer",
        },
    )
    assert st_ch == 200 and ch_ok["productIds"] == [CARAMEL, CHOC]
    assert ch_ok["sale"]["saleAt"] == "2026-10-10T16:45:00Z"
    choc_lid = next(ln["lineItemId"] for ln in ch_ok["sale"]["lineItems"] if ln["productId"] == CHOC)

    # Changing productId on a line linked to We Owe is blocked (pass explicit lineItemId).
    st_imm, imm_err = _call(
        "PUT",
        path,
        body={
            "expectedVersion": _ev_ver(eid),
            "reason": "Swap product",
            "paymentMethod": "Cash",
            "buyerName": "New Buyer",
            "lineItems": [
                {"lineItemId": lid, "productId": CARAMEL, "immediateQty": 2, "weOweQty": 0},
                {"lineItemId": choc_lid, "productId": BUTTER, "immediateQty": 0, "weOweQty": 1},
            ],
        },
    )
    assert st_imm == 400 and "lineItemId" in imm_err["error"]["message"]

    base_body = {
        "expectedVersion": _ev_ver(eid),
        "reason": "Rev check",
        "paymentMethod": "Cash",
        "lineItems": [
            {"lineItemId": lid, "productId": CARAMEL, "immediateQty": 2, "weOweQty": 0},
            {"lineItemId": choc_lid, "productId": CHOC, "immediateQty": 0, "weOweQty": 1},
        ],
        "buyerName": "New Buyer",
    }
    for bad_rev in (True, "1", 0, -2):
        st_r, _ = _call("PUT", path, body={**base_body, "expectedRevision": bad_rev})
        assert st_r == 400
    assert _call("PUT", path, body={**base_body, "expectedRevision": 99})[0] == 409
    st_match, _ = _call("PUT", path, body={**base_body, "expectedRevision": 3})
    assert st_match == 200

    # Cap priorRevisions at MAX_SALE_PRIOR_REVISIONS (20) and drop CHOC line to close its OW.
    sk = f"SALE#{eid}#{sale_id}"
    item = _get_item(sk)
    assert item is not None
    item["priorRevisions"] = [{"revision": i, "reason": f"old-{i}"} for i in range(20)]
    _ledger_tbl().put_item(Item=item)
    st_cap20, cap20 = _call(
        "PUT",
        path,
        body={
            "expectedVersion": _ev_ver(eid),
            "expectedRevision": 4,
            "reason": "Capped",
            "paymentMethod": "Cash",
            "lineItems": [{"lineItemId": lid, "productId": CARAMEL, "immediateQty": 2, "weOweQty": 0}],
            "buyerName": "New Buyer",
        },
    )
    assert st_cap20 == 200 and len(cap20["sale"]["priorRevisions"]) == ss.MAX_SALE_PRIOR_REVISIONS
    assert cap20["sale"]["priorRevisions"][-1]["reason"] == "Capped"

    st_404, _ = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/sales/{quote('SALE#missing', safe='')}",
        body={"reason": "x", "expectedVersion": _ev_ver(eid)},
    )
    assert st_404 == 404


def _make_ow_sale(
    eid: str,
    *,
    product: str = CHOC,
    we_qty: int = 3,
    buyer: dict[str, Any] | None = None,
) -> tuple[str, str]:
    extra: dict[str, Any] = {"buyerName": "Buyer"}
    if buyer is not None:
        extra.update(buyer)
    st, body = _create_sale(
        eid,
        [{"productId": product, "immediateQty": 0, "weOweQty": we_qty}],
        payment="Other",
        body_extra={**extra, "otherDetails": "Unpaid"},
    )
    assert st == 201, body
    wid = str(body["createdWeOwe"][0]["weOweId"])
    return str(body["sale"]["saleId"]), wid


def _ow_ver(wid: str) -> int:
    row = _get_item(wid)
    assert row is not None
    return int(row["version"])


def _we_action(wid: str, action: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    return _call("POST", f"/api/v1/show-and-sells/we-owe/{quote(wid, safe='')}/{action}", body=body)


def test_fulfill_we_owe_v2_sources_notes_history_and_movements(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CHOC, 20)
    eid = _create_event(monkeypatch, we_owe=True, products=[CHOC])
    _, wid = _make_ow_sale(eid, we_qty=4)

    for bad_src in (None, "WRONG", "SCOUT_CUSTODY"):
        st_b, _ = _we_action(wid, "fulfill", {"expectedVersion": 1, "quantity": 1, "source": bad_src})
        assert st_b == 400
    for bad_note in ("x" * 501, 123, "bad\x00note"):
        st_n, _ = _we_action(
            wid, "fulfill", {"expectedVersion": 1, "quantity": 1, "source": "COUNCIL_DIRECT", "note": bad_note}
        )
        assert st_n == 400

    st_res, res = _we_action(wid, "reserve", {"expectedVersion": 1, "quantity": 1, "idempotencyKey": "res-1"})
    assert st_res == 200 and res["obligation"]["reservedQty"] == 1 and res["obligation"]["fulfillments"] == []
    st_replay, res_replay = _we_action(wid, "reserve", {"expectedVersion": 1, "quantity": 1, "idempotencyKey": "res-1"})
    assert st_replay == 200 and res_replay == res
    assert _we_action(wid, "reserve", {"expectedVersion": 2, "qty": 1})[0] == 200
    st_rel, rel = _we_action(wid, "release", {"expectedVersion": _ow_ver(wid), "quantity": 1})
    assert st_rel == 200 and rel["obligation"]["reservedQty"] == 1

    # Version mismatch guard
    st_vm, vm_err = _we_action(wid, "reserve", {"expectedVersion": 99, "quantity": 1})
    assert st_vm == 409 and vm_err["error"]["details"]["subcode"] == "WE_OWE_VERSION_STALE"

    st_ext, ext = _we_action(
        wid,
        "fulfill",
        {"expectedVersion": _ow_ver(wid), "quantity": 1, "source": "EXTERNAL_COUNCIL", "note": "  Council pickup  "},
    )
    assert st_ext == 200
    ext_entry = ext["obligation"]["fulfillments"][-1]
    assert set(ext_entry) == {
        "fulfillmentId",
        "source",
        "quantity",
        "note",
        "actorAccountId",
        "actorLabel",
        "fulfilledAt",
    }
    assert (
        ext_entry["source"] == "COUNCIL_DIRECT" and ext_entry["quantity"] == 1 and ext_entry["note"] == "Council pickup"
    )
    assert ext_entry["actorAccountId"] == f"ACCOUNT#{ADMIN_SUB}" and ext_entry["actorLabel"] == "admin@example.com"
    assert ext_entry["fulfilledAt"] == common.now_iso()
    assert ext["movement"]["movementType"] == "WE_OWE_EXTERNAL_FULFILLMENT"
    assert ext["movement"]["quantityDelta"] == 0 and ext["movement"]["physicalDelta"] == 0
    assert ext["movement"]["reason"] == "Council pickup"
    assert ext["balance"] is None

    # Canonical COUNCIL_DIRECT with no note via direct handler call without email claim.
    req = _req(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid}/fulfill",
        path_params={"weOweId": wid},
        body={"expectedVersion": _ow_ver(wid), "quantity": 1, "source": "COUNCIL_DIRECT"},
        email=None,
    )
    resp_cd = show_sell_sales_ops.fulfill_we_owe(req)
    cd = json.loads(resp_cd.body)
    assert resp_cd.status_code == 200 and cd["balance"] is None
    assert cd["obligation"]["fulfillments"][-1]["note"] is None
    assert cd["obligation"]["fulfillments"][-1]["actorLabel"] == f"ACCOUNT#{ADMIN_SUB}"

    # Exhaust unassigned stock via OPEN allocations on other events -> reserve 409 INSUFFICIENT_UNASSIGNED_STOCK.
    eid_o1 = _create_event(monkeypatch, we_owe=False, products=[CHOC], location="Other 1")
    eid_o2 = _create_event(
        monkeypatch,
        we_owe=False,
        products=[CHOC],
        location="Other 2",
        start="2026-10-11T15:00:00Z",
        end="2026-10-11T18:00:00Z",
    )
    _set_alloc(eid_o1, [{"productId": CHOC, "allocatedQty": 12}])
    _set_alloc(eid_o2, [{"productId": CHOC, "allocatedQty": 12}])
    st_unassigned, unassigned_err = _we_action(wid, "reserve", {"expectedVersion": _ow_ver(wid), "quantity": 1})
    assert st_unassigned == 409 and unassigned_err["error"]["details"]["subcode"] == "INSUFFICIENT_UNASSIGNED_STOCK"

    # Fulfill from reserved kernel stock bypasses unassigned reserve guard; movement WE_OWE_FULFILLMENT.
    st_k, k_body = _we_action(
        wid, "fulfill", {"expectedVersion": _ow_ver(wid), "quantity": 1, "source": "RESERVED_KERNEL"}
    )
    assert st_k == 200 and k_body["movement"]["movementType"] == "WE_OWE_FULFILLMENT"
    assert k_body["movement"]["quantityDelta"] == -1 and k_body["movement"]["physicalDelta"] == -1
    assert k_body["obligation"]["fulfillments"][-1]["source"] == "RESERVED_KERNEL"

    # Release OPEN allocations on other events (covers non-OPEN alloc filter branch) and free unassigned stock.
    _set_alloc(eid_o1, [{"productId": CHOC, "allocatedQty": 0}])
    _set_alloc(eid_o2, [{"productId": CHOC, "allocatedQty": 0}])
    assert _we_action(wid, "reserve", {"expectedVersion": _ow_ver(wid), "quantity": 1})[0] == 200
    # Legacy KERNEL_STOCK fulfill with reason (note omitted) closes the obligation.
    st_close, closed = _we_action(
        wid,
        "fulfill",
        {
            "expectedVersion": _ow_ver(wid),
            "quantity": int(_get_item(wid)["remainingQty"]),
            "source": "KERNEL_STOCK",
            "reason": "Final delivery",
        },
    )
    assert st_close == 200 and closed["obligation"]["status"] == "CLOSED"
    assert closed["obligation"]["closeReason"] == "FULFILLED"
    assert closed["obligation"]["fulfillments"][-1]["note"] is None

    # Standalone We Owe cancel route and handler are retired (404 on API route, attribute removed).
    _, wid2 = _make_ow_sale(eid, we_qty=2)
    st_c1, _ = _we_action(wid2, "cancel", {"expectedVersion": _ow_ver(wid2), "quantity": 1, "reason": "Refunded"})
    assert st_c1 == 404
    assert not hasattr(show_sell_sales_ops, "cancel_we_owe")


def test_we_owe_reopened_guard_and_commit_conflict_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CHOC, 10)
    eid = _create_event(monkeypatch, we_owe=True, products=[CHOC])
    _, wid = _make_ow_sale(eid, we_qty=2)
    enc_w = quote(wid, safe="")

    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": eid},
        UpdateExpression="SET #st = :r",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":r": "REOPENED"},
    )
    for action, extra in (
        ("reserve", {"quantity": 1}),
        ("release", {"quantity": 1}),
        ("fulfill", {"quantity": 1, "source": "COUNCIL_DIRECT"}),
    ):
        st, body = _call(
            "POST", f"/api/v1/show-and-sells/we-owe/{enc_w}/{action}", body={"expectedVersion": 1, **extra}
        )
        assert st == 409 and body["error"]["details"]["subcode"] == "EVENT_REOPENED"

    with pytest.raises(AppError) as nf_exc:
        show_sell_sales_ops._require_we_owe_event_not_reopened(UC_PK, "EVENT#missing-p92b")
    assert nf_exc.value.error_code == ErrorCode.NOT_FOUND
    with pytest.raises(AppError) as re_now_exc:
        show_sell_sales_ops._require_we_owe_event_not_reopened(UC_PK, eid)
    assert re_now_exc.value.details["subcode"] == "EVENT_REOPENED"
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": eid},
        UpdateExpression="SET #st = :a",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":a": "ACTIVE"},
    )
    assert show_sell_sales_ops._require_we_owe_event_not_reopened(UC_PK, eid) is None

    # Non-REOPENED event but commit race with WE_OWE_VERSION_STALE while event becomes REOPENED, or stays active.
    stale_calls: list[Any] = []

    def _raise_stale(*args: Any, **kwargs: Any) -> Any:
        stale_calls.append(1)
        raise AppError(ErrorCode.CONFLICT, "stale", details={"subcode": "WE_OWE_VERSION_STALE"})

    uow = TransactUnitOfWork()
    monkeypatch.setattr(common, "commit_tx", _raise_stale)
    with pytest.raises(AppError) as pass_exc:
        show_sell_sales_ops._commit_we_owe_tx(
            uow, _req("POST", "/"), "reserveWeOwe", UC_PK, eid, {}, {}, wid, (None, None)
        )
    assert pass_exc.value.details["subcode"] == "WE_OWE_VERSION_STALE"

    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": eid},
        UpdateExpression="SET #st = :r",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":r": "REOPENED"},
    )
    with pytest.raises(AppError) as re_exc:
        show_sell_sales_ops._commit_we_owe_tx(
            uow, _req("POST", "/"), "reserveWeOwe", UC_PK, eid, {}, {}, wid, (None, None)
        )
    assert re_exc.value.details["subcode"] == "EVENT_REOPENED"

    def _raise_other(*args: Any, **kwargs: Any) -> Any:
        raise AppError(ErrorCode.CONFLICT, "other", details={"subcode": "OTHER"})

    monkeypatch.setattr(common, "commit_tx", _raise_other)
    with pytest.raises(AppError) as o_exc:
        show_sell_sales_ops._commit_we_owe_tx(
            uow, _req("POST", "/"), "reserveWeOwe", UC_PK, eid, {}, {}, wid, (None, None)
        )
    assert o_exc.value.details["subcode"] == "OTHER"

    def _raise_internal(*args: Any, **kwargs: Any) -> Any:
        raise AppError(ErrorCode.INTERNAL_ERROR, "internal")

    monkeypatch.setattr(common, "commit_tx", _raise_internal)
    with pytest.raises(AppError) as i_exc:
        show_sell_sales_ops._commit_we_owe_tx(
            uow, _req("POST", "/"), "reserveWeOwe", UC_PK, eid, {}, {}, wid, (None, None)
        )
    assert i_exc.value.error_code == ErrorCode.INTERNAL_ERROR
    assert stale_calls == [1, 1]


def test_list_we_owe_filter_and_enrichment(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CHOC, 30)
    e1 = _create_event(monkeypatch, we_owe=True, products=[CHOC], location="Store A")
    e2 = _create_event(monkeypatch, we_owe=True, products=[CHOC], location="Store B")
    path = f"/api/v1/show-and-sells/unit-campaigns/{quote(UC_PK, safe='')}/we-owe"

    # OPEN obligation (originalQty present).
    _, wid_open = _make_ow_sale(e1, we_qty=4)
    # CLOSED - FULFILLED (fulfilled > 0, cancelled == 0).
    _, wid_f = _make_ow_sale(e1, we_qty=2)
    assert _we_action(wid_f, "fulfill", {"expectedVersion": 1, "quantity": 2, "source": "COUNCIL_DIRECT"})[0] == 200
    # CLOSED - CANCELLED (fulfilled == 0), seeded directly on the ledger row.
    _, wid_c = _make_ow_sale(e2, we_qty=2)
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": wid_c},
        UpdateExpression="SET #st = :cl, cancelledQty = :c, remainingQty = :z, closeReason = :cr",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":cl": "CLOSED", ":c": 2, ":z": 0, ":cr": "CANCELLED"},
    )
    # CLOSED with both fulfilled > 0 and cancelled > 0 -> CANCELLED per closeCategory rule.
    _, wid_mix = _make_ow_sale(e2, we_qty=3)
    assert _we_action(wid_mix, "fulfill", {"expectedVersion": 1, "quantity": 1, "source": "COUNCIL_DIRECT"})[0] == 200
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": wid_mix},
        UpdateExpression="SET #st = :cl, cancelledQty = :c, remainingQty = :z, closeReason = :cr",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":cl": "CLOSED", ":c": 2, ":z": 0, ":cr": "CANCELLED"},
    )
    # CLOSED with no fulfillments attribute at all + missing event -> fulfillments [] and locationName "".
    _ledger_tbl().put_item(
        Item={
            "pk": UC_PK,
            "sk": "WE_OWE#orphan",
            "weOweId": "WE_OWE#orphan",
            "unitCampaignId": UC_PK,
            "showAndSellId": "EVENT#missing-loc",
            "saleId": "SALE#orphan",
            "lineItemId": "l1",
            "productId": CHOC,
            "unitPriceCentsSnapshot": 100,
            "remainingQty": 1,
            "status": "OPEN",
            "version": 1,
        }
    )
    # Remove originalQty on wid_open to exercise derived originalQty; remove locationName on e1.
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": wid_open},
        UpdateExpression="REMOVE originalQty",
    )
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": e1},
        UpdateExpression="REMOVE locationName",
    )

    st_all, all_body = _call("GET", path)
    assert st_all == 200 and all_body["unitCampaignId"] == UC_PK
    obs = {o["weOweId"]: o for o in all_body["obligations"]}
    assert len(obs) == 5
    o_open = obs[wid_open]
    assert o_open["status"] == "OPEN" and o_open["closeCategory"] is None
    assert o_open["originalQty"] == 4 and o_open["totalValueCents"] == 4 * 2500
    assert o_open["locationName"] == "" and o_open["fulfillments"] == []
    assert obs[wid_f]["closeCategory"] == "FULFILLED" and obs[wid_f]["originalQty"] == 2
    assert obs[wid_c]["closeCategory"] == "CANCELLED"
    assert obs[wid_mix]["closeCategory"] == "CANCELLED"
    assert obs["WE_OWE#orphan"]["locationName"] == ""
    # Sorting: all OPEN come before CLOSED; ids sorted inside groups.
    ordered = all_body["obligations"]
    open_idx = [i for i, o in enumerate(ordered) if o["status"] == "OPEN"]
    closed_idx = [i for i, o in enumerate(ordered) if o["status"] == "CLOSED"]
    assert max(open_idx) < min(closed_idx)
    assert [o["weOweId"] for o in ordered if o["status"] == "OPEN"] == sorted(
        o["weOweId"] for o in ordered if o["status"] == "OPEN"
    )

    # Status query filters.
    st_open_f, open_body = _call("GET", path, query={"status": "OPEN"})
    assert st_open_f == 200 and {o["weOweId"] for o in open_body["obligations"]} == {wid_open, "WE_OWE#orphan"}
    st_closed_f, closed_body = _call("GET", path, query={"status": "CLOSED"})
    assert st_closed_f == 200 and {o["weOweId"] for o in closed_body["obligations"]} == {wid_f, wid_c, wid_mix}
    st_all_q, all_q = _call("GET", path, query={"status": "ALL"})
    assert st_all_q == 200 and len(all_q["obligations"]) == 5
    for bad in ("BOGUS", "", "open"):
        st_bad, bad_body = _call("GET", path, query={"status": bad})
        assert st_bad == 400 and bad_body["error"]["code"] == ErrorCode.INVALID_INPUT

    # verified_uc shortcut path (as ui_show_and_sell calls it).
    meta = dict(_units_tbl().get_item(Key={"pk": UC_PK, "sk": "METADATA"})["Item"])
    unit_meta = dict(_units_tbl().get_item(Key={"pk": UNIT_ID, "sk": "METADATA"})["Item"])
    req_v = _req("GET", path, path_params={"unitCampaignId": UC_PK}, query_params={"status": "OPEN"})
    resp_v = show_sell_sales_ops.list_we_owe(req_v, verified_uc=(unit_meta, meta))
    v_body = json.loads(resp_v.body)
    assert resp_v.status_code == 200 and len(v_body["obligations"]) == 2


def test_void_sale_reason_audit_and_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CHOC, 20)
    _seed_stock(BUTTER, 20)
    eid = _create_event(monkeypatch, we_owe=True, products=[CHOC, BUTTER])
    _set_alloc(eid, [{"productId": CHOC, "allocatedQty": 5}, {"productId": BUTTER, "allocatedQty": 5}])

    # Sale with two OW lines: one CLOSED, one OPEN reserved -> _void_linked_ow all branches.
    st, s1 = _create_sale(
        eid,
        [
            {"productId": CHOC, "immediateQty": 2, "weOweQty": 2},
            {"productId": BUTTER, "immediateQty": 0, "weOweQty": 2},
            {"productId": ALMOND, "immediateQty": 0, "weOweQty": 1},
        ],
        payment="Other",
        body_extra={
            "buyerName": "Buyer",
            "buyerPhone": "303-555-1234",
            "buyerEmail": "b@example.com",
            "otherDetails": "Split",
        },
    )
    assert st == 201
    sid1 = str(s1["sale"]["saleId"])
    ow_list = [o for o in s1["createdWeOwe"]]
    ow_choc = next(o for o in ow_list if o["productId"] == CHOC)["weOweId"]
    ow_butter = next(o for o in ow_list if o["productId"] == BUTTER)["weOweId"]
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": ow_butter},
        UpdateExpression="SET #st = :cl, cancelledQty = :c, remainingQty = :z",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":cl": "CLOSED", ":c": 2, ":z": 0},
    )
    assert _we_action(ow_choc, "reserve", {"expectedVersion": 1, "quantity": 1})[0] == 200

    path1 = f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid1, safe='')}/void"
    for bad_r in (None, "", "  ", 42):
        b: dict[str, Any] = {"expectedVersion": _ev_ver(eid)}
        if bad_r is not None:
            b["reason"] = bad_r
        st_br, _ = _call("POST", path1, body=b)
        assert st_br == 400

    ver_before_void = _ev_ver(eid)
    st_v1, v1 = _call(
        "POST",
        path1,
        body={"expectedVersion": ver_before_void, "reason": "  Customer returned goods  ", "idempotencyKey": "void-1"},
    )
    assert st_v1 == 200 and v1["sale"]["status"] == "VOIDED" and v1["sale"]["voidReason"] == "Customer returned goods"
    # Idempotent replay of void (op.replay not None branch).
    st_v1r, v1r = _call(
        "POST",
        path1,
        body={"expectedVersion": ver_before_void, "reason": "  Customer returned goods  ", "idempotencyKey": "void-1"},
    )
    assert st_v1r == 200 and v1r == v1

    # Void on already voided (no idem key) -> 409 SALE_ALREADY_VOIDED.
    st_v_again, v_again = _call("POST", path1, body={"expectedVersion": _ev_ver(eid), "reason": "Again"})
    assert st_v_again == 409 and v_again["error"]["details"]["subcode"] == "SALE_ALREADY_VOIDED"

    # Void sale with fulfilled We Owe -> 409 WE_OWE_ALREADY_FULFILLED.
    _, s2 = _create_sale(
        eid,
        [{"productId": BUTTER, "immediateQty": 0, "weOweQty": 2}],
        payment="Other",
        body_extra={"buyerName": "B2", "otherDetails": "Split"},
    )
    ow2 = s2["createdWeOwe"][0]["weOweId"]
    assert _we_action(ow2, "fulfill", {"expectedVersion": 1, "quantity": 1, "source": "COUNCIL_DIRECT"})[0] == 200
    sid2 = str(s2["sale"]["saleId"])
    path2 = f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid2, safe='')}/void"
    st_vf, vf = _call("POST", path2, body={"expectedVersion": _ev_ver(eid), "reason": "Nope"})
    assert st_vf == 409 and vf["error"]["details"]["subcode"] == "WE_OWE_ALREADY_FULFILLED"

    # Void with expectedRevision matching (covers deferred op check with allowed statuses) on REOPENED event.
    # First reopen event? Directly set status REOPENED to exercise REOPENED void & sale ops paths.
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": eid},
        UpdateExpression="SET #st = :r",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":r": "REOPENED"},
    )
    st_up_re, up_re = _call(
        "PUT",
        f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid2, safe='')}",
        body={
            "expectedVersion": _ev_ver(eid),
            "expectedRevision": 1,
            "reason": "Edit while reopened",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": BUTTER, "immediateQty": 0, "weOweQty": 2}],
            "buyerName": "B2",
        },
    )
    assert st_up_re == 200, up_re
    # update_sale idempotency replay via idempotencyKey
    up_idem_body = {
        "expectedVersion": _ev_ver(eid),
        "reason": "Edit idem",
        "paymentMethod": "Cash",
        "lineItems": [{"productId": BUTTER, "immediateQty": 0, "weOweQty": 2}],
        "buyerName": "B2",
        "idempotencyKey": "upd-re-1",
    }
    st_ui1, ui1 = _call(
        "PUT", f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid2, safe='')}", body=up_idem_body
    )
    st_ui2, ui2 = _call(
        "PUT", f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid2, safe='')}", body=up_idem_body
    )
    assert st_ui1 == 200 and st_ui2 == 200 and ui1 == ui2

    st_sv, s_v = _create_sale(eid, [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}])
    assert st_sv == 201, s_v
    path_sv = f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(str(s_v['sale']['saleId']), safe='')}/void"
    st_vr, vr = _call(
        "POST", path_sv, body={"expectedVersion": _ev_ver(eid), "expectedRevision": 1, "reason": "Void reopened"}
    )
    assert st_vr == 200 and vr["sale"]["status"] == "VOIDED"


def test_sale_commit_race_and_reconcile_unit_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CARAMEL, 30)
    eid = _create_event(monkeypatch, we_owe=True, products=[CARAMEL])
    _set_alloc(eid, [{"productId": CARAMEL, "allocatedQty": 10}])
    _, s1 = _create_sale(eid, [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 2}], body_extra={"buyerName": "B"})
    sid = str(s1["sale"]["saleId"])
    ev = _ev_item(eid)
    op_stub = common.EventOp(
        unit_meta={"unitId": UNIT_ID},
        unit_campaign={"unitCampaignId": UC_PK, "catalogId": CAT_ID},
        event=ev,
        uc_pk=UC_PK,
        event_id=eid,
        body={},
        expected_version=int(ev["version"]),
        eff_status="ACTIVE",
        idem_pair=(None, None),
        replay=None,
    )
    req = _req("PUT", "/")

    monkeypatch.setattr(common, "commit_tx", lambda *a, **k: {"ok": True})
    assert show_sell_sales_ops._commit_sale_tx(
        TransactUnitOfWork(), req, "updateSale", op_stub, sid, 1, {}, (None, None)
    ) == {"ok": True}

    def _conflict(*a: Any, **k: Any) -> Any:
        raise AppError(ErrorCode.CONFLICT, "race")

    monkeypatch.setattr(common, "commit_tx", _conflict)
    # fresh is None -> stale
    with pytest.raises(AppError) as e1:
        show_sell_sales_ops._commit_sale_tx(
            TransactUnitOfWork(), req, "updateSale", op_stub, "SALE#missing", 1, {}, (None, None)
        )
    assert e1.value.details["subcode"] == "STALE_SALE_REVISION"
    # revision mismatch -> stale
    with pytest.raises(AppError) as e2:
        show_sell_sales_ops._commit_sale_tx(TransactUnitOfWork(), req, "updateSale", op_stub, sid, 99, {}, (None, None))
    assert e2.value.details["subcode"] == "STALE_SALE_REVISION"
    # status != ACTIVE -> stale: mark VOIDED temporarily
    sale_sk = f"SALE#{eid}#{sid}"
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": sale_sk},
        UpdateExpression="SET #st = :v",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":v": "VOIDED"},
    )
    with pytest.raises(AppError) as e3:
        show_sell_sales_ops._commit_sale_tx(TransactUnitOfWork(), req, "updateSale", op_stub, sid, 1, {}, (None, None))
    assert e3.value.details["subcode"] == "STALE_SALE_REVISION"
    # Not stale (status ACTIVE, matching revision) -> original conflict re-raised.
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": sale_sk},
        UpdateExpression="SET #st = :a",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":a": "ACTIVE"},
    )
    with pytest.raises(AppError) as e4:
        show_sell_sales_ops._commit_sale_tx(TransactUnitOfWork(), req, "updateSale", op_stub, sid, 1, {}, (None, None))
    assert e4.value.message == "race"

    def _non_conflict(*a: Any, **k: Any) -> Any:
        raise AppError(ErrorCode.INVALID_INPUT, "bad-input")

    monkeypatch.setattr(common, "commit_tx", _non_conflict)
    with pytest.raises(AppError) as e5:
        show_sell_sales_ops._commit_sale_tx(TransactUnitOfWork(), req, "updateSale", op_stub, sid, 1, {}, (None, None))
    assert e5.value.error_code == ErrorCode.INVALID_INPUT

    # _assert_we_owe_version & _compute_reconciled_ow & reconcile_we_owe_line branches.
    with pytest.raises(AppError):
        show_sell_sales_ops._assert_we_owe_version({"version": 2}, 1)
    show_sell_sales_ops._assert_we_owe_version({"version": 2}, 2)

    ow = {
        "pk": UC_PK,
        "sk": "WE_OWE#u1",
        "weOweId": "WE_OWE#u1",
        "productId": CARAMEL,
        "originalQty": 5,
        "fulfilledQty": 2,
        "cancelledQty": 1,
        "remainingQty": 2,
        "reservedQty": 1,
        "version": 1,
    }
    with pytest.raises(AppError):
        show_sell_sales_ops._compute_reconciled_ow(ow, 1, preserve_original=False)
    # preserve_original=False partial -> OPEN; full -> CLOSED; preserve_original=True -> orig kept
    show_sell_sales_ops._compute_reconciled_ow(ow, 4, preserve_original=False)
    orig, can, rem, res, rel, st_r = show_sell_sales_ops._compute_reconciled_ow(ow, 3, preserve_original=False)
    assert st_r == "CLOSED" and (orig, can, rem, res, rel) == (3, 1, 0, 0, 1)
    p_orig, p_can, p_rem, p_res, p_rel, p_st = show_sell_sales_ops._compute_reconciled_ow(
        ow, 99, preserve_original=True
    )
    assert (p_orig, p_can, p_rem, p_res, p_rel, p_st) == (5, 3, 0, 0, 1, "CLOSED")

    # reconcile_we_owe_line with sync_buyer_contact=True and CLOSED + truthy phone/email -> no REMOVE clause.
    uow_c = TransactUnitOfWork()
    show_sell_sales_ops.reconcile_we_owe_line(
        uow_c,
        UC_PK,
        eid,
        sid,
        ow,
        3,
        buyer_name="Buyer Name",
        buyer_phone="555-0001",
        buyer_email="buyer@example.com",
        sync_buyer_contact=True,
        req=req,
        reason="Reconcile",
        now=common.now_iso(),
    )
    # reconcile_we_owe_line with sync_buyer_contact=False and released==0 -> no movement
    uow_nc = TransactUnitOfWork()
    show_sell_sales_ops.reconcile_we_owe_line(
        uow_nc,
        UC_PK,
        eid,
        sid,
        {**ow, "reservedQty": 0},
        4,
        buyer_name="",
        sync_buyer_contact=False,
        req=req,
        reason="Reconcile",
        now=common.now_iso(),
    )
    assert uow_nc.item_count >= 1

    # build_we_owe_item optional contact branches & _apply_one_product_stock direct call without alloc.
    line = {
        "lineItemId": "l9",
        "productId": CARAMEL,
        "weOweQty": 2,
        "productNameSnapshot": "Caramel",
        "unitPriceCentsSnapshot": 3000,
    }
    item_with_contact = show_sell_sales_ops.build_we_owe_item(
        UC_PK, UNIT_ID, eid, sid, line, {"buyerPhone": "1", "buyerEmail": None}, NOW_ACTIVE
    )
    assert item_with_contact["buyerPhone"] == "1" and "buyerEmail" not in item_with_contact
    item_no_contact = show_sell_sales_ops.build_we_owe_item(UC_PK, UNIT_ID, eid, sid, line, {}, NOW_ACTIVE)
    assert "buyerPhone" not in item_no_contact

    uow_stock = TransactUnitOfWork()
    show_sell_sales_ops._apply_one_product_stock(
        uow_stock, UC_PK, ev, sid, CARAMEL, 0, 0, {}, req, "SHOW_AND_SELL_SALE", common.now_iso()
    )
    assert uow_stock.item_count == 0
    uow_stock2 = TransactUnitOfWork()
    show_sell_sales_ops._apply_one_product_stock(
        uow_stock2, UC_PK, ev, sid, CARAMEL, 1, 0, {}, req, "SHOW_AND_SELL_SALE", common.now_iso()
    )
    assert uow_stock2.item_count >= 1  # balance + movement, no alloc update
    uow_stock3 = TransactUnitOfWork()
    show_sell_sales_ops._apply_live_stock(
        uow_stock3, UC_PK, ev, sid, {}, req, "SHOW_AND_SELL_SALE", {CARAMEL: 0}, {}, common.now_iso()
    )
    assert uow_stock3.item_count == 0

    # _assert_immediate_alloc_caps direct branches (non-pre-finalized, missing alloc key default 0, pass & fail).
    show_sell_sales_ops._assert_immediate_alloc_caps({}, None, [{"productId": CARAMEL, "immediateQty": 5}], "REOPENED")
    show_sell_sales_ops._assert_immediate_alloc_caps(
        {},
        {"lineItems": [{"productId": CARAMEL, "immediateQty": 0}]},
        [{"productId": CARAMEL, "immediateQty": 0}],
        "ACTIVE",
    )
    with pytest.raises(AppError):
        show_sell_sales_ops._assert_immediate_alloc_caps({}, None, [{"productId": CARAMEL, "immediateQty": 1}], "ENDED")


def test_reopened_sales_and_we_owe_immutability_and_misc(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CARAMEL, 20)
    _seed_stock(BUTTER, 20)
    eid = _create_event(monkeypatch, we_owe=False, products=[CARAMEL, BUTTER])
    _set_alloc(eid, [{"productId": CARAMEL, "allocatedQty": 8}])
    st_s, s1 = _create_sale(eid, [{"productId": CARAMEL, "immediateQty": 2, "weOweQty": 0}])
    assert st_s == 201
    sid1 = str(s1["sale"]["saleId"])
    _set_alloc(eid, [{"productId": CARAMEL, "allocatedQty": 8}, {"productId": BUTTER, "allocatedQty": 4}])
    st_sb, sb = _create_sale(eid, [{"productId": BUTTER, "immediateQty": 1, "weOweQty": 0}])
    assert st_sb == 201
    sid_b = str(sb["sale"]["saleId"])
    # Delete BUTTER ALLOC row so sold map has a productId absent from all_ev_allocs in _reopened_rem_caps.
    _ledger_tbl().delete_item(Key={"pk": UC_PK, "sk": ledger.alloc_sk(BUTTER, eid)})
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": eid},
        UpdateExpression="SET #st = :r",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":r": "REOPENED"},
    )
    # create_sale on REOPENED (weOweEnabled=False) -> _reopened_rem_caps with existing None, skips live stock.
    st_cr, cr = _create_sale(
        eid, [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}], body_extra={"saleAt": "2026-10-10T15:10:00Z"}
    )
    assert st_cr == 201, cr
    sid_new = str(cr["sale"]["saleId"])
    # update_sale on REOPENED -> _reopened_rem_caps with existing not None.
    st_ur, ur = _call(
        "PUT",
        f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid_new, safe='')}",
        body={
            "expectedVersion": _ev_ver(eid),
            "reason": "Reopened edit",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert st_ur == 200, ur
    assert _ev_item(eid)["status"] == "REOPENED"
    # Voided sale cannot be edited: void sid_b on REOPENED then try updating it.
    st_vb, vb = _call(
        "POST",
        f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid_b, safe='')}/void",
        body={"expectedVersion": _ev_ver(eid), "reason": "Close out"},
    )
    assert st_vb == 200, vb
    st_ev_up, _ = _call(
        "PUT",
        f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid_b, safe='')}",
        body={
            "expectedVersion": _ev_ver(eid),
            "reason": "Edit voided",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": CARAMEL, "immediateQty": 0, "weOweQty": 0}],
        },
    )
    assert st_ev_up == 409
    assert sid1 and s1


def test_update_sale_releases_clamped_reserved_we_owe(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CHOC, 20)
    eid = _create_event(monkeypatch, we_owe=True, products=[CHOC])
    st, s1 = _create_sale(
        eid, [{"productId": CHOC, "immediateQty": 0, "weOweQty": 3}], payment="Cash", body_extra={"buyerName": "B"}
    )
    assert st == 201, s1
    sid = str(s1["sale"]["saleId"])
    wid = str(s1["createdWeOwe"][0]["weOweId"])
    assert _we_action(wid, "reserve", {"expectedVersion": 1, "quantity": 2})[0] == 200
    st_u, u_body = _call(
        "PUT",
        f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid, safe='')}",
        body={
            "expectedVersion": _ev_ver(eid),
            "buyerName": "B",
            "reason": "Reduce we owe below reserved",
            "paymentMethod": "Cash",
            "lineItems": [{"productId": CHOC, "immediateQty": 0, "weOweQty": 1}],
        },
    )
    assert st_u == 200, u_body
    ow_after = _get_item(wid)
    assert ow_after is not None and ow_after["reservedQty"] == 1 and ow_after["remainingQty"] == 1


def _put_alloc(
    eid: str,
    pid: str,
    *,
    start: str,
    end: str,
    allocated: int,
    remaining: int | None = None,
    released: int = 0,
    status: str = "OPEN",
    sold: int = 0,
) -> None:
    _ledger_tbl().put_item(
        Item={
            "pk": UC_PK,
            "sk": ledger.alloc_sk(pid, eid),
            "productId": pid,
            "showAndSellId": eid,
            "startAt": start,
            "endAt": end,
            "status": status,
            "allocatedQty": allocated,
            "soldQty": sold,
            "releasedQty": released,
            "remainingQty": allocated if remaining is None else remaining,
            "version": 1,
            "updatedAt": common.now_iso(),
        }
    )


def _finalize_body(eid: str, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"expectedVersion": _ev_ver(eid), "actualCashCents": 0}
    body.update(extra)
    return body


def _fin_path(eid: str, suffix: str = "finalize") -> str:
    return f"/api/v1/show-and-sells/{quote(eid, safe='')}/{suffix}"


def test_finalize_status_gate_complete_snapshot_and_variance_movements(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CARAMEL, 20)
    _seed_stock(BUTTER, 20)

    e_sched = _create_event(
        monkeypatch,
        start="2026-10-10T20:00:00Z",
        end="2026-10-10T22:00:00Z",
        clock=NOW_ACTIVE,
        products=[CARAMEL],
    )
    st_sch, body_sch = _call("POST", _fin_path(e_sched), body=_finalize_body(e_sched))
    assert st_sch == 409 and body_sch["error"]["code"] == ErrorCode.CONFLICT
    assert body_sch["error"]["message"] == "Finalization opens once the Show & Sell ends."

    e_act = _create_event(
        monkeypatch,
        start="2026-10-10T09:00:00Z",
        end="2026-10-10T12:00:00Z",
        clock="2026-10-10T09:30:00Z",
        products=[CARAMEL],
    )
    st_act, body_act = _call("POST", _fin_path(e_act), body=_finalize_body(e_act))
    assert st_act == 409 and body_act["error"]["message"] == "Finalization opens once the Show & Sell ends."

    eid = _create_event(
        monkeypatch,
        start="2026-10-10T09:00:00Z",
        end="2026-10-10T12:00:00Z",
        clock="2026-10-10T09:30:00Z",
        products=[CARAMEL, BUTTER],
    )
    _set_alloc(eid, [{"productId": CARAMEL, "allocatedQty": 6}, {"productId": BUTTER, "allocatedQty": 2}])
    _signup(eid, AVERY, 60)
    _signup(eid, BLAKE, 60)
    _signup(eid, CHARLIE, 0)
    # EMERY has no MEMBER# row and no campaignId on signup -> displayName fallback and campaign map gaps.
    _ledger_tbl().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"SIGNUP#{eid}#SLOT#s1#{EMERY}",
            "showAndSellId": eid,
            "slotId": "SLOT#s1",
            "scoutProfileId": EMERY,
            "status": "ACTIVE",
            "actualMinutes": 45,
            "version": 1,
        }
    )
    # CANCELLED signup is ignored by _collect_work.
    _ledger_tbl().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"SIGNUP#{eid}#SLOT#s1#{DEVON}",
            "showAndSellId": eid,
            "slotId": "SLOT#s1",
            "scoutProfileId": DEVON,
            "campaignId": CAMP_D,
            "status": "CANCELLED",
            "actualMinutes": 99,
            "version": 1,
        }
    )
    # RELEASED alloc on another event (covers _partition_allocs elif False branch).
    e_other = _create_event(
        monkeypatch,
        start="2026-10-12T09:00:00Z",
        end="2026-10-12T12:00:00Z",
        clock="2026-10-10T09:30:00Z",
        products=[CARAMEL],
    )
    _put_alloc(
        e_other,
        CARAMEL,
        start="2026-10-12T09:00:00Z",
        end="2026-10-12T12:00:00Z",
        allocated=3,
        remaining=0,
        status="RELEASED",
    )

    st_sale, sale_body = _create_sale(
        eid, [{"productId": CARAMEL, "immediateQty": 1}, {"productId": BUTTER, "immediateQty": 1}]
    )
    assert st_sale == 201, sale_body

    _set_clock(monkeypatch, "2026-10-10T12:30:00Z")
    # Return variance without reason -> 400.
    st_miss, miss_err = _call(
        "POST",
        _fin_path(eid),
        body=_finalize_body(
            eid,
            returnLines=[
                {"productId": CARAMEL, "actualReturnQty": 4},
                {"productId": BUTTER, "actualReturnQty": 1},
            ],
            roundingAssignments={AVERY: 2},
        ),
    )
    assert st_miss == 400 and miss_err["error"]["code"] == ErrorCode.INVALID_INPUT

    fin_body = _finalize_body(
        eid,
        returnLines=[
            {"productId": CARAMEL, "actualReturnQty": 4, "varianceReason": "  One bar unaccounted  "},
            {"productId": BUTTER, "actualReturnQty": 1},
        ],
        actualCashCents=4900,
        manualCashAdjustmentCents=200,
        manualCashAdjustmentReason="Found extra",
        cashDiscrepancyReason="Short till",
        roundingAssignments={AVERY: 2},
        idempotencyKey="fin-e1",
    )
    st_fin, fin = _call("POST", _fin_path(eid), body=fin_body)
    assert st_fin == 200, fin
    f = fin["finalization"]
    assert f["status"] == "APPROVED" and f["approvedBy"] == "admin@example.com"
    assert f["approvedByAccountId"] == f"ACCOUNT#{ADMIN_SUB}" and f["approvedAt"] == common.now_iso()
    assert set(f["cash"]) == {
        "calculatedExpectedCashCents",
        "manualAdjustmentCents",
        "adjustmentReason",
        "adjustedExpectedCashCents",
        "actualCashCents",
        "discrepancyCents",
        "discrepancyExplanation",
    }
    assert f["cash"]["discrepancyCents"] == -300 and f["cash"]["discrepancyExplanation"] == "Short till"
    rl = {r["productId"]: r for r in f["returnLines"]}
    assert set(rl) == {CARAMEL, BUTTER}
    assert rl[CARAMEL]["varianceReason"] == "One bar unaccounted" and rl[CARAMEL]["varianceQty"] == -1
    assert "varianceReason" in rl[BUTTER] and rl[BUTTER]["varianceReason"] is None and rl[BUTTER]["varianceQty"] == 0

    credits = {c["profileId"]: c for c in f["credits"]}
    assert set(credits) == {AVERY, BLAKE, CHARLIE, EMERY}
    for c in f["credits"]:
        for key in ("profileId", "displayName", "actualMinutes", "baseAmountCents", "roundingCents", "amountCents"):
            assert key in c
    assert credits[AVERY]["displayName"] == "Avery" and credits[AVERY]["roundingCents"] == 2
    assert credits[AVERY]["amountCents"] == credits[AVERY]["baseAmountCents"] + 2
    assert credits[EMERY]["displayName"] == EMERY and credits[EMERY]["roundingCents"] == 0
    assert credits[CHARLIE]["actualMinutes"] == 0 and credits[CHARLIE]["roundingCents"] == 0
    assert f["warnings"] == fin["warnings"]

    db_fin = _get_item(str(f["finalizationId"]))
    assert (
        db_fin is not None and db_fin["approvedBy"] == "admin@example.com" and db_fin["returnLines"] == f["returnLines"]
    )
    assert db_fin["cash"] == f["cash"] and db_fin["credits"] == f["credits"]

    rv_movements = _mov_items(eid, "EVENT_RETURN_VARIANCE")
    assert len(rv_movements) == 1
    assert rv_movements[0]["productId"] == CARAMEL and rv_movements[0]["reason"] == "One bar unaccounted"
    assert int(rv_movements[0]["quantityDelta"]) == -1 and int(rv_movements[0]["physicalDelta"]) == -1
    assert _mov_items(eid, "SHOW_AND_SELL_FINALIZATION_VARIANCE") == []
    caramel_bal_v1 = _get_item(f"BAL#{CARAMEL}")
    caramel_mov_sum_v1 = sum(int(m["physicalDelta"]) for m in _mov_items() if m.get("productId") == CARAMEL)
    assert caramel_bal_v1 is not None and 20 + caramel_mov_sum_v1 == int(caramel_bal_v1["kernelPhysicalQty"])

    assert fin["event"]["status"] == "FINALIZED" and fin["event"]["roundingDraftByProfileId"] == {AVERY: 2}
    # FINALIZED event disallows rounding draft updates.
    st_rd_fin, _ = _call(
        "PUT", _fin_path(eid, "rounding-draft"), body={"expectedVersion": _ev_ver(eid), "roundingAssignments": {}}
    )
    assert st_rd_fin == 409

    # Idempotent finalize replay hydrates full snapshot from compact IDEM payload.
    st_rep, fin_rep = _call("POST", _fin_path(eid), body=fin_body)
    assert st_rep == 200 and fin_rep["finalization"]["finalizationId"] == f["finalizationId"]
    assert fin_rep["warnings"] == fin["warnings"]

    # Reopen + v2 unchanged actualReturnQty (pd == 0): 0 new variance MOV# rows, balance matches MOV# sum.
    st_re2, _ = _call("POST", _fin_path(eid, "reopen"), body={"expectedVersion": _ev_ver(eid), "reason": "Check v2"})
    assert st_re2 == 200
    st_v2, _ = _call(
        "POST",
        _fin_path(eid),
        body=_finalize_body(
            eid,
            returnLines=[
                {"productId": CARAMEL, "actualReturnQty": 4, "varianceReason": "One bar unaccounted"},
                {"productId": BUTTER, "actualReturnQty": 1},
            ],
            actualCashCents=4900,
            manualCashAdjustmentCents=200,
            manualCashAdjustmentReason="Found extra",
            cashDiscrepancyReason="Short till",
            roundingAssignments={AVERY: 2},
        ),
    )
    assert st_v2 == 200
    assert len(_mov_items(eid, "EVENT_RETURN_VARIANCE")) == 1
    assert _mov_items(eid, "SHOW_AND_SELL_FINALIZATION_VARIANCE") == []
    assert 20 + sum(int(m["physicalDelta"]) for m in _mov_items() if m.get("productId") == CARAMEL) == int(
        (_get_item(f"BAL#{CARAMEL}") or {})["kernelPhysicalQty"]
    )

    # Reopen + v3 restoring actualReturnQty == expectedReturnQty (pd == +1): 1 EVENT_RETURN_VARIANCE +1 with fallback reason.
    st_re3, _ = _call("POST", _fin_path(eid, "reopen"), body={"expectedVersion": _ev_ver(eid), "reason": "Found bar"})
    assert st_re3 == 200
    st_v3, _ = _call(
        "POST",
        _fin_path(eid),
        body=_finalize_body(
            eid,
            returnLines=[
                {"productId": CARAMEL, "actualReturnQty": 5},
                {"productId": BUTTER, "actualReturnQty": 1},
            ],
            actualCashCents=4900,
            manualCashAdjustmentCents=200,
            manualCashAdjustmentReason="Found extra",
            cashDiscrepancyReason="Short till",
            roundingAssignments={AVERY: 2},
        ),
    )
    assert st_v3 == 200
    rv_v3 = sorted(_mov_items(eid, "EVENT_RETURN_VARIANCE"), key=lambda m: int(m["quantityDelta"]))
    assert len(rv_v3) == 2
    assert int(rv_v3[0]["physicalDelta"]) == -1 and rv_v3[0]["reason"] == "One bar unaccounted"
    assert int(rv_v3[1]["physicalDelta"]) == 1 and "Return reconciliation adjustment" in rv_v3[1]["reason"]
    assert _mov_items(eid, "SHOW_AND_SELL_FINALIZATION_VARIANCE") == []
    assert 20 + sum(int(m["physicalDelta"]) for m in _mov_items() if m.get("productId") == CARAMEL) == int(
        (_get_item(f"BAL#{CARAMEL}") or {})["kernelPhysicalQty"]
    )


def test_finalize_parser_and_pure_helper_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    for bad in (True, False, "1", -1, None):
        with pytest.raises(AppError) as exc:
            show_sell_finalize_ops._require_non_neg_int(bad, "n")
        assert exc.value.error_code == ErrorCode.INVALID_INPUT
    assert show_sell_finalize_ops._require_non_neg_int(0, "n") == 0

    # _validate_optional_cents_bound all boolean arcs
    show_sell_finalize_ops._validate_optional_cents_bound(None, "l")
    show_sell_finalize_ops._validate_optional_cents_bound("bad", "l")
    show_sell_finalize_ops._validate_optional_cents_bound(True, "l")
    show_sell_finalize_ops._validate_optional_cents_bound(5, "l")
    for bad_c in (10**12 + 1, -(10**12 + 1)):
        with pytest.raises(AppError):
            show_sell_finalize_ops._validate_optional_cents_bound(bad_c, "l")

    with pytest.raises(AppError):
        show_sell_finalize_ops._parse_rounding_map("bad", "r")
    with pytest.raises(AppError):
        show_sell_finalize_ops._parse_rounding_map({f"PROFILE#p{i}": 0 for i in range(201)}, "r")
    with pytest.raises(AppError):
        show_sell_finalize_ops._parse_rounding_map({AVERY: 1, f" {AVERY} ": 0}, "r")
    for bad_v in (-1, True, "x", 10**12 + 1):
        with pytest.raises(AppError):
            show_sell_finalize_ops._parse_rounding_map({AVERY: bad_v}, "r")
    assert show_sell_finalize_ops._parse_rounding_map({AVERY: 0}, "r") == {AVERY: 0}

    # _parse_returns_map & legacy helpers
    allowed = {CARAMEL}
    assert show_sell_finalize_ops._parse_returns_map(None, allowed_product_ids=allowed) == {}
    assert show_sell_finalize_ops._parse_returns_map({CARAMEL: 2}, allowed_product_ids=allowed) == {CARAMEL: 2}
    assert show_sell_finalize_ops._parse_returns_map([{"productId": CARAMEL}], allowed_product_ids=allowed) == {
        CARAMEL: 0
    }
    for bad_ret in (
        "not-a-list-or-dict",
        {"": 1},
        {CHOC: 1},
        {CARAMEL: -1},
        {CARAMEL: 1, f" {CARAMEL} ": 2},
        ["bad"],
        [{"productId": 123, "actualReturnQty": 0}],
        [{"productId": "   ", "actualReturnQty": 0}],
        [{"productId": "PROD#a#b", "actualReturnQty": 0}],
        [
            {"productId": CARAMEL, "actualReturnQty": 0},
            {"productId": CARAMEL, "actualReturnQty": 0},
        ],
    ):
        with pytest.raises(AppError):
            show_sell_finalize_ops._parse_returns_map(bad_ret, allowed_product_ids=allowed)

    # _parse_return_lines_list & _prepare_return_lines branches
    for bad_rl in (
        {"productId": CARAMEL},
        ["bad"],
        [{"productId": "NOPE", "actualReturnQty": 0}],
        [
            {"productId": CARAMEL, "actualReturnQty": 0},
            {"productId": CARAMEL, "actualReturnQty": 1},
        ],
        [{"productId": CARAMEL, "actualReturnQty": -1}],
    ):
        with pytest.raises(AppError):
            show_sell_finalize_ops._parse_return_lines_list(bad_rl, allowed)

    alloc_map, sold_map, names = {CARAMEL: 5}, {CARAMEL: 1}, {CARAMEL: "Caramel"}
    # returnLines None (legacy path) with returnsByProductId variance == 0
    vl, dl = show_sell_finalize_ops._prepare_return_lines(
        {"returnsByProductId": {CARAMEL: 4}},
        allowed_product_ids=allowed,
        alloc_map=alloc_map,
        sold_map=sold_map,
        prior_return_lines=None,
        product_names=names,
    )
    assert vl[0]["varianceReason"] is None and len(dl) == 1
    # Legacy returnsByProductId with non-zero variance and no reason -> rejected by domain validator.
    with pytest.raises(AppError):
        show_sell_finalize_ops._prepare_return_lines(
            {"returnsByProductId": {CARAMEL: 3}},
            allowed_product_ids=allowed,
            alloc_map=alloc_map,
            sold_map=sold_map,
            prior_return_lines=None,
            product_names=names,
        )
    # returnLines explicit with varianceReason validated (non-str varianceReason rejected by domain validator)
    with pytest.raises(AppError):
        show_sell_finalize_ops._prepare_return_lines(
            {"returnLines": [{"productId": CARAMEL, "actualReturnQty": 3, "varianceReason": 123}]},
            allowed_product_ids=allowed,
            alloc_map=alloc_map,
            sold_map=sold_map,
            prior_return_lines=None,
            product_names=names,
        )
    # returnLines empty list (body returnLines [] is not None -> list path)
    vl_empty, dl_empty = show_sell_finalize_ops._prepare_return_lines(
        {"returnLines": []},
        allowed_product_ids=allowed,
        alloc_map={},
        sold_map={},
        prior_return_lines=None,
        product_names={},
    )
    assert vl_empty == [] and dl_empty == ()

    # _resolve_rounding & _prune_rounding_draft branches
    assert show_sell_finalize_ops._resolve_rounding({"roundingAssignments": {AVERY: 2}}, {}, {AVERY}, 2) == {AVERY: 2}
    assert show_sell_finalize_ops._resolve_rounding({}, {"roundingDraftByProfileId": {AVERY: 1}}, {AVERY}, 0) is None
    assert show_sell_finalize_ops._resolve_rounding({}, {}, {AVERY}, 2) is None  # pruned is None branch
    saved_mixed = {AVERY: 1, BLAKE: 0, CHARLIE: 5, "PROFILE#outsider": 4}
    # BLAKE 0 filtered (amt > 0 False), CHARLIE 5 in saved but not eligible (in eligible_ids False), outsider 4 not eligible
    assert (
        show_sell_finalize_ops._resolve_rounding({}, {"roundingDraftByProfileId": saved_mixed}, {AVERY, BLAKE}, 3)
        is None
    )
    assert show_sell_finalize_ops._resolve_rounding({}, {"roundingDraftByProfileId": saved_mixed}, {AVERY}, 1) == {
        AVERY: 1
    }
    assert show_sell_finalize_ops._prune_rounding_draft({BLAKE: 0}, {BLAKE}) is None

    # Small pure helpers
    assert show_sell_finalize_ops._nonempty_str("x") == "x" and show_sell_finalize_ops._nonempty_str("") is None
    assert show_sell_finalize_ops._nonempty_str(None) is None
    assert show_sell_finalize_ops._is_voided_closed_ow({"status": "CLOSED", "fulfilledQty": 0}) is True
    assert show_sell_finalize_ops._is_voided_closed_ow({"status": "OPEN", "fulfilledQty": 0}) is False
    assert show_sell_finalize_ops._is_voided_closed_ow({"status": "CLOSED", "fulfilledQty": 2}) is False

    ow_base = {"originalQty": 2, "remainingQty": 2, "reservedQty": 0, "status": "OPEN", "buyerName": "Old"}
    assert (
        show_sell_finalize_ops._ow_buyer_unchanged(ow_base, "", None, None) is True
    )  # buyer_name or old_name -> old_name
    assert show_sell_finalize_ops._ow_buyer_unchanged({**ow_base, "buyerPhone": "1"}, "Old", None, None) is False
    assert show_sell_finalize_ops._ow_buyer_unchanged(ow_base, "New", "555", "a@b.co") is False
    assert (
        show_sell_finalize_ops._ow_buyer_unchanged(
            {**ow_base, "buyerName": "New", "buyerPhone": "555", "buyerEmail": "a@b.co"}, "New", "555", "a@b.co"
        )
        is True
    )

    # _is_noop_ow_reconcile all short-circuit combinations
    assert show_sell_finalize_ops._is_noop_ow_reconcile(ow_base, 2, "Old", None, None) is True
    assert show_sell_finalize_ops._is_noop_ow_reconcile(ow_base, 3, "Old", None, None) is False
    assert show_sell_finalize_ops._is_noop_ow_reconcile({**ow_base, "status": "CLOSED"}, 2, "Old", None, None) is False
    assert show_sell_finalize_ops._is_noop_ow_reconcile(ow_base, 2, "Other", None, None) is False
    assert (
        show_sell_finalize_ops._is_noop_ow_reconcile(
            {**ow_base, "remainingQty": 0, "originalQty": 0, "status": "CLOSED"}, 0, "Old", None, None
        )
        is True
    )
    # is_closed = rem == 0 and res == 0: (rem==0, res!=0) -> False branch of second operand
    ow_closed_mixed = {**ow_base, "remainingQty": 0, "reservedQty": 1, "status": "OPEN", "originalQty": 0}
    show_sell_finalize_ops._is_noop_ow_reconcile(ow_closed_mixed, 0, "Old", None, None)

    # _sum_credit_cents with non-mapping entries; _extract_credit_campaign_ids with fallback & empty
    assert show_sell_finalize_ops._sum_credit_cents({"a": {"amountCents": 100}, "b": "skip"}) == 100
    assert show_sell_finalize_ops._extract_credit_campaign_ids(
        {
            "credits": [
                {"profileId": "P1", "campaignId": "C1"},
                {"profileId": "P2", "campaignId": ""},
                {"profileId": "P3", "campaignId": ""},
                {"campaignId": ""},
            ]
        },
        {"P2": "C2"},
    ) == ["C1", "C2"]
    assert show_sell_finalize_ops._collect_work(
        [
            {"status": "CANCELLED", "actualMinutes": 50},
            {"status": "ACTIVE", "scoutProfileId": AVERY, "slotId": "S", "actualMinutes": 0},
            {"status": "ACTIVE", "scoutProfileId": BLAKE, "slotId": "S", "actualMinutes": 30},
        ]
    ) == ([{"profileId": BLAKE, "slotId": "S", "actualMinutes": 30}], {AVERY: 0, BLAKE: 30}, {})


def test_save_rounding_draft_strict_idempotent_and_reopen_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(BUTTER, 20)
    eid = _create_event(monkeypatch, products=[BUTTER], split_method="EQUAL")
    _set_alloc(eid, [{"productId": BUTTER, "allocatedQty": 2}])
    _signup(eid, AVERY, 60)
    _signup(eid, BLAKE, 60)
    _signup(eid, CHARLIE, 60)
    _signup(eid, DEVON, 0)  # actualMinutes 0 -> not an eligible rounding recipient
    # Pool 2000 split among 3 eligible scouts -> unassigned_cents == 2.
    st_s, _ = _create_sale(eid, [{"productId": BUTTER, "immediateQty": 1}])
    assert st_s == 201
    rd_path = _fin_path(eid, "rounding-draft")

    st_exceed, ex_err = _call("PUT", rd_path, body={"expectedVersion": _ev_ver(eid), "roundingAssignments": {AVERY: 3}})
    assert st_exceed == 409 and ex_err["error"]["details"]["subcode"] == "UNASSIGNED_ROUNDING_CENTS"

    for bad_map in (
        {DEVON: 1},
        {"PROFILE#stranger": 1},
        "bad",
        {AVERY: -1},
        {AVERY: True},
        {AVERY: "5"},
        {AVERY: 10**12 + 1},
        {AVERY: 1, f" {AVERY} ": 0},
        {f"PROFILE#p{i}": 0 for i in range(201)},
    ):
        st_b, _ = _call("PUT", rd_path, body={"expectedVersion": _ev_ver(eid), "roundingAssignments": bad_map})
        assert st_b == 400, bad_map

    # Valid partial rounding draft via roundingAssignments (sum <= unassigned).
    st_v1, v1 = _call("PUT", rd_path, body={"expectedVersion": _ev_ver(eid), "roundingAssignments": {AVERY: 1}})
    assert st_v1 == 200 and v1["roundingDraftByProfileId"] == {AVERY: 1} and v1["version"] == v1["eventVersion"]
    # roundingDraftByProfileId key path: exact unassigned {AVERY: 2}
    st_v2, v2 = _call(
        "PUT",
        rd_path,
        body={"expectedVersion": v1["eventVersion"], "roundingDraftByProfileId": {AVERY: 2}},
    )
    assert st_v2 == 200 and v2["roundingDraftByProfileId"] == {AVERY: 2}

    # Idempotent save via idempotencyKey: replay returns original payload without bumping version again.
    idem_rd = {"expectedVersion": v2["eventVersion"], "roundingAssignments": {AVERY: 2}, "idempotencyKey": "rd-save-1"}
    st_i1, i1 = _call("PUT", rd_path, body=idem_rd)
    st_i2, i2 = _call("PUT", rd_path, body=idem_rd)
    assert st_i1 == 200 and st_i2 == 200 and i1 == i2 and _ev_ver(eid) == i1["eventVersion"]

    # Omitted map keys -> clears draft to {} (raw_map None branch).
    st_clear, clear = _call("PUT", rd_path, body={"expectedVersion": _ev_ver(eid)})
    assert st_clear == 200 and clear["roundingDraftByProfileId"] == {}
    # Restore draft {AVERY: 2} via roundingDraftByProfileId for saved-draft finalize fallback.
    st_v3, v3 = _call("PUT", rd_path, body={"expectedVersion": _ev_ver(eid), "roundingDraftByProfileId": {AVERY: 2}})
    assert st_v3 == 200 and v3["roundingDraftByProfileId"] == {AVERY: 2}

    # Move clock past END so event is ENDED and finalize WITHOUT roundingAssignments uses saved draft.
    _set_clock(monkeypatch, "2026-10-10T19:00:00Z")
    st_fin, fin = _call(
        "POST", _fin_path(eid), body=_finalize_body(eid, actualCashCents=2000, returnsByProductId={BUTTER: 1})
    )
    assert st_fin == 200, fin
    assert fin["event"]["roundingDraftByProfileId"] == {AVERY: 2}
    credit_by_id = {c["profileId"]: c for c in fin["finalization"]["credits"]}
    assert credit_by_id[AVERY]["roundingCents"] == 2 and credit_by_id[BLAKE]["roundingCents"] == 0
    # Credit summary for AVERY created (and CAMP_C for BLAKE); CHARLIE zero credit -> no summary row.
    assert _get_item(f"CREDIT_SUMMARY#{CAMP_A}") is not None
    assert _get_item(f"CREDIT_SUMMARY#{CAMP_D}") is None
    # _put_credit_summary boundary branches: amt==0, mins>0 and eid in prior_events paths
    uow_ps = TransactUnitOfWork()
    show_sell_finalize_ops._put_credit_summary(
        uow_ps, UC_PK, eid, "FINAL#x", DEVON, CAMP_D, 0, 30, None, common.now_iso()
    )
    assert uow_ps.item_count == 1
    uow_ps2 = TransactUnitOfWork()
    existing_ps = {"byShowAndSellId": {eid: {"amountCents": 5, "actualMinutes": 10}}, "version": 2}
    show_sell_finalize_ops._put_credit_summary(
        uow_ps2, UC_PK, eid, "FINAL#x", DEVON, CAMP_D, 0, 0, existing_ps, common.now_iso()
    )
    assert uow_ps2.item_count == 1
    # _sum_credit_cents non-mapping inside prior_events via _put_credit_summary
    uow_ps3 = TransactUnitOfWork()
    weird_prior = {"byShowAndSellId": {eid: {"amountCents": 10}, "other": "bad"}, "version": 1}
    show_sell_finalize_ops._put_credit_summary(
        uow_ps3, UC_PK, eid, "FINAL#y", DEVON, CAMP_D, 25, 10, weird_prior, common.now_iso()
    )
    assert uow_ps3.item_count == 1

    # Reopen validation: non-FINALIZED -> 409; blank reason -> 400.
    assert _call("POST", _fin_path(eid, "reopen"), body={"expectedVersion": _ev_ver(eid)})[0] == 400
    # On ENDED (pre-finalize reopen tested after re-finalize too): reopen requires FINALIZED.
    # Now reopen FINALIZED event with missing reason -> 400; with valid reason -> 200 restores draft.
    st_re_bad, _ = _call("POST", _fin_path(eid, "reopen"), body={"expectedVersion": _ev_ver(eid), "reason": " "})
    assert st_re_bad == 400
    reopen_body = {"expectedVersion": _ev_ver(eid), "reason": "Recount minutes", "idempotencyKey": "reopen-1"}
    st_re, re_body = _call("POST", _fin_path(eid, "reopen"), body=reopen_body)
    assert st_re == 200, re_body
    assert re_body["event"]["status"] == "REOPENED" and re_body["event"]["roundingDraftByProfileId"] == {AVERY: 2}
    assert re_body["suspendedFinalization"]["status"] == "SUSPENDED"
    assert _ev_item(eid)["roundingDraftByProfileId"] == {AVERY: 2} and "approvedFinalizationId" not in _ev_item(eid)
    # AVERY credit summary subtracted on reopen
    cred_summary_a = _get_item(f"CREDIT_SUMMARY#{CAMP_A}")
    assert cred_summary_a is not None and eid not in cred_summary_a["byShowAndSellId"]

    # Idempotent reopen replay
    st_re2, re_body2 = _call("POST", _fin_path(eid, "reopen"), body=reopen_body)
    assert st_re2 == 200 and re_body2 == re_body
    # Reopening REOPENED event without idem -> 409 EVENT_NOT_FINALIZED
    st_re3, re3 = _call("POST", _fin_path(eid, "reopen"), body={"expectedVersion": _ev_ver(eid), "reason": "Again"})
    assert st_re3 == 409 and re3["error"]["details"]["subcode"] == "EVENT_NOT_FINALIZED"


def test_finalize_later_event_only_auto_reduction_and_released_qty(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CARAMEL, 30)
    _seed_stock(BUTTER, 10)
    _seed_stock(CHOC, 10)
    eid = _create_event(
        monkeypatch,
        start="2026-10-10T09:00:00Z",
        end="2026-10-10T12:00:00Z",
        clock="2026-10-10T09:30:00Z",
        products=[CARAMEL],
    )
    _set_alloc(eid, [{"productId": CARAMEL, "allocatedQty": 2}])
    # Non-OPEN alloc on this event (skipped by _release_event_allocs OPEN check).
    _put_alloc(
        eid,
        CHOC,
        start="2026-10-10T09:00:00Z",
        end="2026-10-10T12:00:00Z",
        allocated=0,
        remaining=0,
        released=2,
        status="RELEASED",
    )
    # Candidate open allocations on other events:
    # Earlier start (< finalized startAt) must NOT be reduced even though its window overlaps.
    eid_earlier = "EVENT#p92b-earlier"
    _put_alloc(eid_earlier, CARAMEL, start="2026-10-10T08:00:00Z", end="2026-10-10T14:00:00Z", allocated=5)
    # Equal start (== finalized startAt) IS later -> reduced partially to 2 (stays OPEN).
    eid_eq = "EVENT#p92b-eq"
    _put_alloc(eid_eq, CARAMEL, start="2026-10-10T09:00:00Z", end="2026-10-10T13:00:00Z", allocated=4)
    # Later start -> reduced to 0 -> status RELEASED and releasedQty incremented from 1 to 5 (allocatedQty preserved 4).
    eid_later = "EVENT#p92b-later"
    _put_alloc(
        eid_later,
        CARAMEL,
        start="2026-10-10T10:00:00Z",
        end="2026-10-10T11:00:00Z",
        allocated=4,
        released=1,
    )
    # Open BUTTER allocation on later event with comfortable stock -> no reduction, pid not in deltas branch.
    _put_alloc(
        "EVENT#p92b-butter",
        BUTTER,
        start="2026-10-10T10:00:00Z",
        end="2026-10-10T11:00:00Z",
        allocated=2,
    )
    # Drop physical stock so sellable at finalization is 2 (pd == 0 so balance not mutated).
    _seed_stock(CARAMEL, 2)
    _set_clock(monkeypatch, "2026-10-10T12:30:00Z")

    st_fin, fin = _call(
        "POST",
        _fin_path(eid),
        body=_finalize_body(eid, returnsByProductId={CARAMEL: 2}, actualCashCents=0),
    )
    assert st_fin == 200, fin
    assert len(fin["warnings"]) == 2
    auto_w = [w for w in fin["warnings"] if w["code"] == "AUTOMATIC_ALLOCATION_REDUCTION"]
    assert {(w["showAndSellId"], w["newRemainingQty"]) for w in auto_w} == {(eid_eq, 2), (eid_later, 0)}

    earlier_row = _get_item(f"ALLOC#{CARAMEL}#{eid_earlier}")
    assert earlier_row is not None
    assert (
        earlier_row["status"],
        int(earlier_row["remainingQty"]),
        int(earlier_row["releasedQty"]),
        int(earlier_row["allocatedQty"]),
    ) == (
        "OPEN",
        5,
        0,
        5,
    )
    eq_row = _get_item(f"ALLOC#{CARAMEL}#{eid_eq}")
    assert eq_row is not None
    assert (eq_row["status"], int(eq_row["remainingQty"]), int(eq_row["releasedQty"]), int(eq_row["allocatedQty"])) == (
        "OPEN",
        2,
        2,
        4,
    )
    later_row = _get_item(f"ALLOC#{CARAMEL}#{eid_later}")
    assert later_row is not None
    assert (
        later_row["status"],
        int(later_row["remainingQty"]),
        int(later_row["releasedQty"]),
        int(later_row["allocatedQty"]),
    ) == (
        "RELEASED",
        0,
        5,
        4,
    )
    own_row = _get_item(f"ALLOC#{CARAMEL}#{eid}")
    assert own_row is not None and own_row["status"] == "RELEASED" and int(own_row["remainingQty"]) == 0
    assert fin["event"]["status"] == "FINALIZED"


def test_reopened_second_finalize_and_ow_reconcile(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CHOC, 30)
    _seed_stock(BUTTER, 20)
    eid = _create_event(monkeypatch, we_owe=True, products=[CHOC, BUTTER])
    _set_alloc(eid, [{"productId": CHOC, "allocatedQty": 6}, {"productId": BUTTER, "allocatedQty": 4}])
    _signup(eid, AVERY, 60)
    _signup(eid, BLAKE, 60)

    st1, s1 = _create_sale(
        eid,
        [
            {"productId": CHOC, "immediateQty": 0, "weOweQty": 2},
            {"productId": BUTTER, "immediateQty": 0, "weOweQty": 2},
        ],
        payment="Cash",
        body_extra={"buyerName": "Buyer1", "buyerPhone": "303-555-0001"},
    )
    assert st1 == 201, s1
    sid1 = str(s1["sale"]["saleId"])
    lid1_choc = str(s1["sale"]["lineItems"][0]["lineItemId"])
    ow1 = next(o["weOweId"] for o in s1["createdWeOwe"] if o["productId"] == CHOC)
    ow2 = next(o["weOweId"] for o in s1["createdWeOwe"] if o["productId"] == BUTTER)
    assert _we_action(ow1, "reserve", {"expectedVersion": 1, "quantity": 2})[0] == 200
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": ow2},
        UpdateExpression="SET #st = :cl, cancelledQty = :c, remainingQty = :z, closeReason = :cr",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":cl": "CLOSED", ":c": 2, ":z": 0, ":cr": "CANCELLED"},
    )

    st2, s2 = _create_sale(eid, [{"productId": CHOC, "immediateQty": 1}], payment="Cash")
    assert st2 == 201
    sid2 = str(s2["sale"]["saleId"])

    st4, s4 = _create_sale(
        eid, [{"productId": BUTTER, "immediateQty": 0, "weOweQty": 1}], payment="Cash", body_extra={"buyerName": "B4"}
    )
    assert st4 == 201
    sid4, ow4 = str(s4["sale"]["saleId"]), str(s4["createdWeOwe"][0]["weOweId"])

    st5, s5 = _create_sale(
        eid, [{"productId": CHOC, "immediateQty": 0, "weOweQty": 1}], payment="Cash", body_extra={"buyerName": "B5"}
    )
    assert st5 == 201
    sid5, ow5 = str(s5["sale"]["saleId"]), str(s5["createdWeOwe"][0]["weOweId"])
    _ledger_tbl().update_item(
        Key={"pk": UC_PK, "sk": ow5},
        UpdateExpression="SET #st = :cl, cancelledQty = :c, remainingQty = :z, closeReason = :cr",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":cl": "CLOSED", ":c": 1, ":z": 0, ":cr": "CANCELLED"},
    )

    st6, s6 = _create_sale(
        eid,
        [{"productId": BUTTER, "immediateQty": 0, "weOweQty": 1}],
        payment="Cash",
        body_extra={"buyerName": "Buyer6"},
    )
    assert st6 == 201
    ow6 = str(s6["createdWeOwe"][0]["weOweId"])

    _set_clock(monkeypatch, "2026-10-10T18:30:00Z")
    st_f1, f1 = _call(
        "POST",
        _fin_path(eid),
        body=_finalize_body(eid, returnsByProductId={CHOC: 5, BUTTER: 4}, actualCashCents=18000),
    )
    assert st_f1 == 200, f1
    fid1 = str(f1["finalization"]["finalizationId"])
    assert f1["finalization"]["versionNumber"] == 1

    st_re, re1 = _call(
        "POST", _fin_path(eid, "reopen"), body={"expectedVersion": _ev_ver(eid), "reason": "Reopen to fix"}
    )
    assert st_re == 200, re1
    assert _ev_item(eid)["latestFinalizationId"] == fid1 and _ev_item(eid)["status"] == "REOPENED"

    # Void S2 (no OW), S4 (OPEN OW stays OPEN on REOPENED void), S5 (OW already CLOSED).
    for sid_v in (sid2, sid4, sid5):
        st_v, vb = _call(
            "POST",
            f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid_v, safe='')}/void",
            body={"expectedVersion": _ev_ver(eid), "reason": "Void during reopen"},
        )
        assert st_v == 200, vb
    ow4_pre = _get_item(ow4)
    assert ow4_pre is not None and ow4_pre["status"] == "OPEN"

    # Update S1: reduce CHOC weOwe 2 -> 1, drop BUTTER line (removes OW2 from desired).
    st_u1, u1 = _call(
        "PUT",
        f"/api/v1/show-and-sells/{quote(eid, safe='')}/sales/{quote(sid1, safe='')}",
        body={
            "expectedVersion": _ev_ver(eid),
            "reason": "Trim We Owe while reopened",
            "paymentMethod": "Cash",
            "buyerName": "Buyer1",
            "lineItems": [{"lineItemId": lid1_choc, "productId": CHOC, "immediateQty": 0, "weOweQty": 1}],
        },
    )
    assert st_u1 == 200, u1

    # Create S3 while REOPENED with We Owe -> OW created later by _add_missing_desired_ow on re-finalize.
    st3, s3 = _create_sale(
        eid,
        [{"productId": BUTTER, "immediateQty": 0, "weOweQty": 1}],
        payment="Cash",
        body_extra={"buyerName": "Buyer3"},
    )
    assert st3 == 201 and s3["createdWeOwe"] == []
    sid3 = str(s3["sale"]["saleId"])

    st_f2, f2 = _call(
        "POST",
        _fin_path(eid),
        body=_finalize_body(
            eid,
            returnLines=[
                {"productId": CHOC, "actualReturnQty": 5, "varianceReason": "Recounted CHOC"},
                {"productId": BUTTER, "actualReturnQty": 4},
            ],
            actualCashCents=3500,
            cashDiscrepancyReason="Recounted till",
        ),
    )
    assert st_f2 == 200, f2
    f2_snap = f2["finalization"]
    assert f2_snap["versionNumber"] == 2 and f2_snap["previousFinalizationId"] == fid1
    fid1_row = _get_item(fid1)
    assert fid1_row is not None and fid1_row["status"] == "SUPERSEDED"
    fid2_row = _get_item(str(f2_snap["finalizationId"]))
    assert fid2_row is not None and fid2_row["status"] == "APPROVED"

    ow4_after = _get_item(ow4)
    assert ow4_after is not None and ow4_after["status"] == "CLOSED" and ow4_after["originalQty"] == 1
    ow5_after = _get_item(ow5)
    assert ow5_after is not None and int(ow5_after["cancelledQty"]) == 1
    ow1_after = _get_item(ow1)
    assert ow1_after is not None and int(ow1_after["originalQty"]) == 1 and int(ow1_after["reservedQty"]) == 1
    ow6_after = _get_item(ow6)
    assert ow6_after is not None and int(ow6_after["version"]) == 1  # no-op reconcile left version untouched
    s3_ows = [r for r in ledger.query_ledger_prefix(UC_PK, "WE_OWE#") if r.get("saleId") == sid3]
    assert len(s3_ows) == 1 and int(s3_ows[0]["originalQty"]) == 1
    assert _mov_items(eid, "EVENT_RETURN_VARIANCE") == []
    assert _mov_items(eid, "SHOW_AND_SELL_FINALIZATION_VARIANCE") == []
    assert (
        30 + sum(int(m["physicalDelta"]) for m in _mov_items() if m.get("productId") == CHOC)
        == int((_get_item(f"BAL#{CHOC}") or {})["kernelPhysicalQty"])
        == 29
    )
    assert f2["event"]["status"] == "FINALIZED"
    f2_rl = {r["productId"]: r for r in f2_snap["returnLines"]}
    assert f2_rl[CHOC]["varianceReason"] == "Recounted CHOC" and f2_rl[BUTTER]["varianceReason"] is None


def _event_op_stub(
    eid: str, *, eff: str, replay: dict[str, Any] | None = None, event_extra: dict[str, Any] | None = None
) -> common.EventOp:
    ev = _ev_item(eid)
    if event_extra is not None:
        ev = {**ev, **event_extra}
    return common.EventOp(
        unit_meta={"unitId": UNIT_ID},
        unit_campaign={"unitCampaignId": UC_PK, "catalogId": CAT_ID},
        event=ev,
        uc_pk=UC_PK,
        event_id=eid,
        body={},
        expected_version=int(ev["version"]),
        eff_status=eff,
        idem_pair=(None, None),
        replay=replay,
    )


def test_finalize_replay_and_remaining_unit_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CARAMEL, 20)
    eid = _create_event(
        monkeypatch,
        start="2026-10-10T09:00:00Z",
        end="2026-10-10T12:00:00Z",
        clock="2026-10-10T09:30:00Z",
        products=[CARAMEL],
    )
    _put_alloc(eid, CARAMEL, start="2026-10-10T09:00:00Z", end="2026-10-10T12:00:00Z", allocated=0, remaining=0)
    _set_clock(monkeypatch, "2026-10-10T12:30:00Z")

    # Finalize once normally so a FINAL# item exists.
    st_f, f1 = _call("POST", _fin_path(eid), body=_finalize_body(eid, returnsByProductId={CARAMEL: 0}))
    assert st_f == 200, f1
    fid = str(f1["finalization"]["finalizationId"])

    # _load_replay_finalization all branches.
    assert show_sell_finalize_ops._load_replay_finalization(UC_PK, "") == {}
    assert show_sell_finalize_ops._load_replay_finalization(UC_PK, "FINAL#missing-x") == {}
    assert show_sell_finalize_ops._load_replay_finalization(UC_PK, fid)["finalizationId"] == fid

    # _prior_suspended branches
    op_not_re = _event_op_stub(eid, eff="ENDED")
    assert show_sell_finalize_ops._prior_suspended(op_not_re) is None
    op_re_no_latest = _event_op_stub(eid, eff="REOPENED", event_extra={"latestFinalizationId": None})
    assert show_sell_finalize_ops._prior_suspended(op_re_no_latest) is None
    op_re_latest = _event_op_stub(eid, eff="REOPENED")
    assert show_sell_finalize_ops._prior_suspended(op_re_latest) is not None

    # _hydrate_finalize_replay / payload with op.replay None and or-fallbacks
    assert show_sell_finalize_ops._hydrate_finalize_replay(op_not_re)["finalization"] == {}
    op_re_play = _event_op_stub(eid, eff="ENDED", replay={"finalizationId": fid, "warnings": [{"code": "W"}]})
    assert show_sell_finalize_ops._hydrate_finalize_replay(op_re_play)["finalization"]["finalizationId"] == fid

    real_get = ledger.get_ledger_item
    monkeypatch.setattr(ledger, "get_ledger_item", lambda *_a, **_k: None)
    hyd_fb = show_sell_finalize_ops._hydrate_finalize_replay_payload(op_not_re, {})
    assert hyd_fb["finalization"] == {} and hyd_fb["event"]["showAndSellId"] == eid and hyd_fb["warnings"] == []
    hyd_re_fb = show_sell_finalize_ops._hydrate_reopen_replay(op_not_re, {})
    assert hyd_re_fb["event"]["showAndSellId"] == eid and hyd_re_fb["suspendedFinalization"] == {}
    monkeypatch.setattr(ledger, "get_ledger_item", real_get)
    hyd_re_ok = show_sell_finalize_ops._hydrate_reopen_replay(op_not_re, {"suspendedFinalizationId": fid})
    assert hyd_re_ok["suspendedFinalization"]["finalizationId"] == fid

    # Simulate commit_tx_with_status returning replayed=True on fresh finalize (with existing fid and missing fid).
    e2 = _create_event(
        monkeypatch,
        start="2026-10-10T13:00:00Z",
        end="2026-10-10T14:00:00Z",
        clock="2026-10-10T12:30:00Z",
        products=[CARAMEL],
    )
    _set_clock(monkeypatch, "2026-10-10T14:30:00Z")
    monkeypatch.setattr(
        common,
        "commit_tx_with_status",
        lambda *_a, **_k: ({"finalizationId": fid, "warnings": []}, True),
    )
    st_cr1, cr1 = _call("POST", _fin_path(e2), body=_finalize_body(e2, returnsByProductId={CARAMEL: 0}))
    assert st_cr1 == 200 and cr1["finalization"]["finalizationId"] == fid and cr1["warnings"] == []
    monkeypatch.setattr(
        common,
        "commit_tx_with_status",
        lambda *_a, **_k: ({"finalizationId": "FINAL#nope-commit", "versionNumber": 1}, True),
    )
    st_cr2, cr2 = _call("POST", _fin_path(e2), body=_finalize_body(e2, returnsByProductId={CARAMEL: 0}))
    assert st_cr2 == 200 and cr2["finalization"] == {} and cr2["warnings"] == []

    # _load_approved_finalization branches
    with pytest.raises(AppError) as m1:
        show_sell_finalize_ops._load_approved_finalization(UC_PK, {})
    assert m1.value.details["subcode"] == "FINALIZATION_MISSING"
    with pytest.raises(AppError) as m2:
        show_sell_finalize_ops._load_approved_finalization(UC_PK, {"approvedFinalizationId": "FINAL#none"})
    assert m2.value.details["subcode"] == "FINALIZATION_MISSING"
    got_id, got_fin = show_sell_finalize_ops._load_approved_finalization(UC_PK, {"approvedFinalizationId": fid})
    assert got_id == fid and got_fin["finalizationId"] == fid

    # Also reopen API with FINALIZED event lacking approvedFinalizationId -> 409 FINALIZATION_MISSING.
    # Reopen on e2 via normal flow first to check commit_tx_with_status replayed=True for reopen as well.
    # _subtract_one_credit existing None
    uow_sub = TransactUnitOfWork()
    show_sell_finalize_ops._subtract_one_credit(uow_sub, UC_PK, eid, CAMP_A, None, common.now_iso())
    assert uow_sub.item_count == 0

    # _prefetch_credit_summaries filters rows without campaignId
    real_bgi = ledger.batch_get_ledger_items
    monkeypatch.setattr(
        ledger, "batch_get_ledger_items", lambda *_a, **_k: [{"campaignId": "C1"}, {"sk": "CREDIT_SUMMARY#x"}]
    )
    assert show_sell_finalize_ops._prefetch_credit_summaries(UC_PK, ["C1"]) == {"C1": {"campaignId": "C1"}}
    monkeypatch.setattr(ledger, "batch_get_ledger_items", real_bgi)

    # _guard_auto_reduce_balance 3 combos (balance_mutated False/True, bal_item None/present)
    bal_row = _get_item(f"BAL#{CARAMEL}")
    assert bal_row is not None
    bal_obj = ledger.balance_from_item(CARAMEL, bal_row)
    for bm, b_item in ((False, bal_row), (False, None), (True, None), (True, bal_row)):
        uow_g = TransactUnitOfWork()
        show_sell_finalize_ops._guard_auto_reduce_balance(
            uow_g, UC_PK, CARAMEL, b_item, None, bal_obj, balance_mutated=bm, now=common.now_iso()
        )
        assert uow_g.item_count >= 1

    # _campaign_ids_for_reopen filters signup campaignId presence
    _ledger_tbl().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"SIGNUP#{eid}#SLOT#s1#{DEVON}",
            "showAndSellId": eid,
            "slotId": "SLOT#s1",
            "scoutProfileId": DEVON,
            "status": "ACTIVE",
            "actualMinutes": 30,
            "version": 1,
        }
    )
    _ledger_tbl().put_item(
        Item={
            "pk": UC_PK,
            "sk": f"SIGNUP#{eid}#SLOT#s1#{AVERY}",
            "showAndSellId": eid,
            "slotId": "SLOT#s1",
            "scoutProfileId": AVERY,
            "campaignId": CAMP_A,
            "status": "ACTIVE",
            "actualMinutes": 30,
            "version": 1,
        }
    )
    ids = show_sell_finalize_ops._campaign_ids_for_reopen(
        UC_PK, eid, {"credits": [{"profileId": DEVON, "campaignId": ""}, {"profileId": AVERY}]}
    )
    assert ids == [CAMP_A]


def test_final_tiny_branch_sweeps(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(CARAMEL, 20)
    eid = _create_event(
        monkeypatch,
        start="2026-10-10T09:00:00Z",
        end="2026-10-10T12:00:00Z",
        clock="2026-10-10T09:30:00Z",
        products=[CARAMEL],
    )
    st_f, f1 = _call(
        "POST",
        _fin_path(eid),
        body=_finalize_body(eid, returnsByProductId={CARAMEL: 0}),
    )
    # E was ACTIVE at 09:30 -> finalize gate 409; move clock past END first.
    assert st_f == 409
    _set_clock(monkeypatch, "2026-10-10T12:30:00Z")
    st_f, f1 = _call("POST", _fin_path(eid), body=_finalize_body(eid, returnsByProductId={CARAMEL: 0}))
    assert st_f == 200
    fid = str(f1["finalization"]["finalizationId"])

    # Reopen replayed=True path (line 1182).
    monkeypatch.setattr(
        common,
        "commit_tx_with_status",
        lambda *_a, **_k: ({"suspendedFinalizationId": fid, "eventVersion": _ev_ver(eid) + 1}, True),
    )
    st_rr, rr = _call("POST", _fin_path(eid, "reopen"), body={"expectedVersion": _ev_ver(eid), "reason": "Race reopen"})
    assert st_rr == 200 and rr["suspendedFinalization"]["finalizationId"] == fid

    # _reconcile_missing_ow active-sale already-closed originalQty=0 no-op branch (line 327).
    ow_zero = {
        "pk": UC_PK,
        "sk": "WE_OWE#zero-noop",
        "weOweId": "WE_OWE#zero-noop",
        "productId": CARAMEL,
        "originalQty": 0,
        "remainingQty": 0,
        "reservedQty": 0,
        "status": "CLOSED",
        "buyerName": "Same",
        "version": 1,
    }
    uow = TransactUnitOfWork()
    rel = show_sell_finalize_ops._reconcile_missing_ow(
        uow,
        UC_PK,
        eid,
        ("SALE#active-z", "l1"),
        ow_zero,
        {"SALE#active-z"},
        {"SALE#active-z": {"buyerName": "Same"}},
        _req("POST", "/"),
        common.now_iso(),
    )
    assert rel == 0 and uow.item_count == 0


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        ({"given_name": " Alex ", "family_name": " Rivera ", "name": "Other Name", "email": "a@b.c"}, "Alex Rivera"),
        ({"given_name": "Alex", "email": "a@b.c"}, "Alex"),
        ({"family_name": "Rivera", "email": "a@b.c"}, "Rivera"),
        ({"given_name": "", "family_name": " ", "name": " Full Name ", "email": "a@b.c"}, "Full Name"),
        ({"name": " ", "email": " email@example.com "}, "email@example.com"),
        ({"given_name": 42, "name": None, "email": ""}, "ACCOUNT#actor-acct"),
        ({}, "ACCOUNT#actor-acct"),
    ],
)
def test_show_sell_actor_label_prefers_cognito_name_claims(claims: dict[str, Any], expected: str) -> None:
    from types import SimpleNamespace

    req = SimpleNamespace(claims=claims, caller_account_id="ACCOUNT#actor-acct")
    assert common.actor_label(req) == expected  # type: ignore[arg-type]
