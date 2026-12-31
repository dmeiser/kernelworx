# cspell:ignore reop
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import boto3
import pytest
from boto3.dynamodb.conditions import Key

from src.domain import inventory as inv_d
from src.handlers import rest_show_and_sell
from src.handlers import show_sell_common as common
from src.handlers import show_sell_events_ops as events_ops
from src.handlers import show_sell_finalize_ops as finalize_ops
from src.handlers import show_sell_sales_ops as sales_ops
from src.handlers import show_sell_signups_ops as signups_ops
from src.storage import unit_ledger as ledger
from src.storage.uow import TransactUnitOfWork
from src.utils.errors import AppError, ErrorCode
from src.utils.http_router import HttpRequest
from tests.unit.table_schemas import TABLE_NAMES

ADMIN_SUB = "ss-admin-1"
OTHER_ADMIN_SUB = "ss-admin-2"
GLOBAL_ADMIN_SUB = "ss-global-admin"
STRANGER_SUB = "ss-stranger"
READ_COLLABORATOR_SUB = "ss-reader"
WRITE_COLLABORATOR_SUB = "ss-writer"
AVERY_SUB = "parent-avery"
BLAKE_SUB = "parent-blake"
CHARLIE_SUB = "parent-charlie"
DEVON_SUB = "parent-devon"
EMERY_SUB = "parent-emery"

UNIT_1 = "UNIT#u-ss-1"
UNIT_2 = "UNIT#u-ss-2"
UC_1 = "UC#uc-ss-1"
UC_2 = "UC#uc-ss-2"
CAT_1 = "CATALOG#cat-ss-1"
CARAMEL = "PRODUCT#caramel"
BUTTER = "PRODUCT#butter"
CHOC = "PRODUCT#chocolate"

AVERY_PID = "PROFILE#avery"
BLAKE_PID = "PROFILE#blake"
CHARLIE_PID = "PROFILE#charlie"
DEVON_PID = "PROFILE#devon"
EMERY_PID = "PROFILE#emery"
AVERY_CID = "CAMPAIGN#camp-avery"
BLAKE_CID = "CAMPAIGN#camp-blake"
CHARLIE_CID = "CAMPAIGN#camp-charlie"
DEVON_CID = "CAMPAIGN#camp-devon"
EMERY_CID = "CAMPAIGN#camp-emery"

ENC_UC1 = quote(UC_1, safe="")
ENC_UC2 = quote(UC_2, safe="")

_EXPECTED_ROUTES = [
    ("GET", "/api/v1/show-and-sells/unit-campaigns/{unitCampaignId}"),
    ("POST", "/api/v1/show-and-sells/unit-campaigns/{unitCampaignId}"),
    ("GET", "/api/v1/show-and-sells/campaigns/{campaignId}/opportunities"),
    ("GET", "/api/v1/show-and-sells/unit-campaigns/{unitCampaignId}/we-owe"),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/reserve"),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/release"),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/fulfill"),
    ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/cancel"),
    ("GET", "/api/v1/show-and-sells/{showAndSellId}"),
    ("PATCH", "/api/v1/show-and-sells/{showAndSellId}"),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/cancel"),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/slots"),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/slots/{slotId}/signups"),
    ("DELETE", "/api/v1/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}"),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/work"),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/allocations"),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/sales"),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/sales/{saleId}"),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/sales/{saleId}/void"),
    ("PUT", "/api/v1/show-and-sells/{showAndSellId}/rounding-draft"),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/finalize"),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/reopen"),
]

_EXPECTED_PHASE9_V1_ROUTES = [
    route for route in _EXPECTED_ROUTES if route != ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/cancel")
] + [
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/slots/bulk"),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/slots"),
    ("DELETE", "/api/v1/show-and-sells/{showAndSellId}/slots/{slotId}"),
    ("POST", "/api/v1/show-and-sells/{showAndSellId}/work"),
]


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any) -> None:
    pass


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


def _call(
    method: str,
    path: str,
    *,
    sub: str | None = ADMIN_SUB,
    email: str | None = None,
    groups: list[str] | None = None,
    body: Any = None,
    csrf: bool = True,
) -> tuple[int, dict[str, Any]]:
    claims: dict[str, Any] = {}
    if sub is not None:
        claims = {"sub": sub, "token_use": "id", "mfa": False}
        if email is not None:
            claims["email"] = email
        if groups is not None:
            claims["cognito:groups"] = groups
    headers = {"content-type": "application/json"}
    if csrf:
        headers["x-requested-with"] = "fetch"
    event = {
        "httpMethod": method,
        "path": path,
        "headers": headers,
        "queryStringParameters": {},
        "body": json.dumps(body) if body is not None else "",
        "requestContext": {"requestId": "req-ss", "authorizer": {"claims": claims}},
    }
    resp = rest_show_and_sell.lambda_handler(event, None)
    return resp["statusCode"], json.loads(resp["body"])


def _seed_stock(uc_pk: str, product_id: str, physical: int, *, sold: int = 0) -> None:
    _ledger().put_item(
        Item={
            "pk": uc_pk,
            "sk": f"BAL#{product_id}",
            "productId": product_id,
            "kernelPhysicalQty": physical,
            "soldInPossessionQty": sold,
            "councilOnOrderQty": 0,
            "version": 1,
        }
    )


def _seed_member(
    uc_pk: str, unit_pk: str, pid: str, cid: str, owner_sub: str, name: str, *, status: str = "ACTIVE"
) -> None:
    owner_acct = f"ACCOUNT#{owner_sub}"
    _profiles().put_item(Item={"ownerAccountId": owner_acct, "profileId": pid, "sellerName": name})
    _campaigns().put_item(Item={"profileId": pid, "campaignId": cid, "catalogId": CAT_1, "campaignName": "Fall"})
    _units().put_item(
        Item={
            "pk": uc_pk,
            "sk": f"MEMBER#{pid}",
            "unitCampaignId": uc_pk,
            "unitId": unit_pk,
            "profileId": pid,
            "profileOwnerAccountId": owner_acct,
            "campaignId": cid,
            "sellerName": name,
            "status": status,
            "version": 1,
        }
    )
    if status == "ACTIVE":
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


def _seed_base(*, split_default: str = "EQUAL", uc_active: bool = True, include_pm: bool = True) -> None:
    pms = (
        [
            {
                "paymentMethodId": "pm-venmo",
                "displayName": "Venmo Pack",
                "normalizedName": "venmo pack",
                "isActive": True,
                "version": 1,
            },
            {
                "paymentMethodId": "pm-old",
                "displayName": "Legacy Pay",
                "normalizedName": "legacy pay",
                "isActive": False,
                "version": 1,
            },
        ]
        if include_pm
        else []
    )
    _units().put_item(
        Item={
            "pk": UNIT_1,
            "sk": "METADATA",
            "unitId": UNIT_1,
            "displayName": "Pack 3149",
            "timezone": "America/Denver",
            "splitDefault": split_default,
            "paymentMethods": pms,
        }
    )
    _units().put_item(
        Item={
            "pk": UNIT_1,
            "sk": f"GRANT#ACCOUNT#{ADMIN_SUB}",
            "unitId": UNIT_1,
            "accountId": f"ACCOUNT#{ADMIN_SUB}",
            "role": "UNIT_ADMIN",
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
            "pk": UNIT_2,
            "sk": "METADATA",
            "unitId": UNIT_2,
            "displayName": "Troop 7150",
            "timezone": "America/Denver",
            "splitDefault": "EQUAL",
            "paymentMethods": [],
        }
    )
    _units().put_item(
        Item={
            "pk": UNIT_2,
            "sk": f"GRANT#ACCOUNT#{OTHER_ADMIN_SUB}",
            "unitId": UNIT_2,
            "accountId": f"ACCOUNT#{OTHER_ADMIN_SUB}",
            "role": "UNIT_ADMIN",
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
    _seed_member(UC_1, UNIT_1, AVERY_PID, AVERY_CID, AVERY_SUB, "Avery")
    _seed_member(UC_1, UNIT_1, BLAKE_PID, BLAKE_CID, BLAKE_SUB, "Blake")
    _seed_member(UC_1, UNIT_1, CHARLIE_PID, CHARLIE_CID, CHARLIE_SUB, "Charlie")
    _seed_member(UC_1, UNIT_1, DEVON_PID, DEVON_CID, DEVON_SUB, "Devon")
    _profiles().put_item(Item={"ownerAccountId": f"ACCOUNT#{EMERY_SUB}", "profileId": EMERY_PID, "sellerName": "Emery"})
    _campaigns().put_item(
        Item={"profileId": EMERY_PID, "campaignId": EMERY_CID, "catalogId": CAT_1, "campaignName": "Unjoined"}
    )
    _shares().put_item(
        Item={
            "profileId": AVERY_PID,
            "targetAccountId": f"ACCOUNT#{READ_COLLABORATOR_SUB}",
            "ownerAccountId": f"ACCOUNT#{AVERY_SUB}",
            "permissions": ["READ"],
        }
    )
    _shares().put_item(
        Item={
            "profileId": AVERY_PID,
            "targetAccountId": f"ACCOUNT#{WRITE_COLLABORATOR_SUB}",
            "ownerAccountId": f"ACCOUNT#{AVERY_SUB}",
            "permissions": ["WRITE"],
        }
    )


def _create_event(
    *,
    uc_enc: str = ENC_UC1,
    sub: str = ADMIN_SUB,
    location: str = "Grocery Booth",
    address: str | None = None,
    start: str = "2026-10-10T15:00:00Z",
    end: str = "2026-10-10T18:00:00Z",
    split_method: str | None = None,
    we_owe: bool = False,
    products: list[str] | None = None,
    slots: list[dict[str, Any]] | None = None,
    idem: str | None = None,
) -> tuple[int, dict[str, Any]]:
    body: dict[str, Any] = {
        "locationName": location,
        "startAt": start,
        "endAt": end,
        "weOweEnabled": we_owe,
        "productIds": products or [CARAMEL, BUTTER, CHOC],
        "slots": slots
        if slots is not None
        else [{"slotId": "SLOT#s1", "label": "Shift", "startAt": start, "endAt": end, "capacity": 4}],
    }
    if address is not None:
        body["address"] = address
    if split_method is not None:
        body["splitMethod"] = split_method
    if idem is not None:
        body["idempotencyKey"] = idem
    return _call("POST", f"/api/v1/show-and-sells/unit-campaigns/{uc_enc}", sub=sub, body=body)


def _set_clock(monkeypatch: pytest.MonkeyPatch, iso_dt: str) -> None:
    dt = datetime.fromisoformat(iso_dt.replace("Z", "+00:00")).astimezone(UTC)
    monkeypatch.setattr(common, "now_utc", lambda: dt)


def _get_bal(product_id: str) -> dict[str, Any]:
    return dict(_ledger().get_item(Key={"pk": UC_1, "sk": f"BAL#{product_id}"})["Item"])


def _get_credit(campaign_id: str) -> dict[str, Any]:
    item = _ledger().get_item(Key={"pk": UC_1, "sk": f"CREDIT_SUMMARY#{campaign_id}"}).get("Item")
    return dict(item) if item else {}


def _walk_keys(obj: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(obj, dict):
        for key, val in obj.items():
            found.add(key)
            found.update(_walk_keys(val))
    elif isinstance(obj, list):
        for entry in obj:
            found.update(_walk_keys(entry))
    return found


def test_route_table_contract_and_order() -> None:
    all_specs = rest_show_and_sell.router.list_routes()
    v1_specs = [s for s in all_specs if s.pattern.startswith("/api/v1/")]
    ui_specs = [s for s in all_specs if s.pattern.startswith("/api/ui/")]
    v1_keys = [(s.method, s.pattern) for s in v1_specs]
    retired_we_owe_cancel = ("POST", "/api/v1/show-and-sells/we-owe/{weOweId}/cancel")
    if retired_we_owe_cancel in v1_keys:
        assert len(all_specs) == 46 and len(ui_specs) == 24
        assert v1_keys == _EXPECTED_ROUTES
    else:
        assert len(all_specs) == 52 and len(ui_specs) == 27
        assert len(v1_keys) == 25 and set(v1_keys) == set(_EXPECTED_PHASE9_V1_ROUTES)
    for spec in all_specs:
        assert spec.auth == "cognito"
        assert spec.require_mfa is False
        assert spec.cache_control == "no-store"
    # Static prefixes must appear before /{showAndSellId}.
    dynamic_idx = next(i for i, s in enumerate(v1_specs) if s.pattern == "/api/v1/show-and-sells/{showAndSellId}")
    for i in range(dynamic_idx):
        assert not v1_specs[i].pattern.startswith("/api/v1/show-and-sells/{showAndSellId}")


def test_auth_authz_matrix_and_participant_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _set_clock(monkeypatch, "2026-10-10T14:00:00Z")
    st, ev_resp = _create_event(address="123 Main", we_owe=True)
    assert st == 201
    eid = ev_resp["event"]["showAndSellId"]
    enc_e = quote(eid, safe="")

    # Anonymous & missing CSRF.
    assert _call("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC1}", sub=None)[0] == 401
    assert _call("POST", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC1}", body={}, csrf=False)[0] == 403
    # Non-admin parent (SS-API-03), cross-Unit admin, global ADMIN without Unit grant (SS-API-04).
    for caller, groups in ((AVERY_SUB, None), (OTHER_ADMIN_SUB, None), (GLOBAL_ADMIN_SUB, ["ADMIN"])):
        assert _call("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC1}", sub=caller, groups=groups)[0] == 404
        assert _call("GET", f"/api/v1/show-and-sells/{enc_e}", sub=caller, groups=groups)[0] == 404
        assert (
            _call("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC1}/we-owe", sub=caller, groups=groups)[0] == 404
        )
        assert (
            _call(
                "POST",
                "/api/v1/show-and-sells/we-owe/WE_OWE%23none/reserve",
                sub=caller,
                groups=groups,
                body={"expectedVersion": 1, "quantity": 1},
            )[0]
            == 404
        )
    # Opportunities auth: READ -> 403, stranger -> 404, unjoined -> 200 joined=False, WRITE -> 200.
    enc_avery_c = quote(AVERY_CID, safe="")
    assert (
        _call("GET", f"/api/v1/show-and-sells/campaigns/{enc_avery_c}/opportunities", sub=READ_COLLABORATOR_SUB)[0]
        == 403
    )
    assert _call("GET", f"/api/v1/show-and-sells/campaigns/{enc_avery_c}/opportunities", sub=STRANGER_SUB)[0] == 404
    assert _call("GET", "/api/v1/show-and-sells/campaigns/CAMPAIGN%23missing/opportunities", sub=AVERY_SUB)[0] == 404
    st, unjoined = _call(
        "GET", f"/api/v1/show-and-sells/campaigns/{quote(EMERY_CID, safe='')}/opportunities", sub=EMERY_SUB
    )
    assert st == 200 and unjoined["joined"] is False and unjoined["events"] == []

    # Create a cancelled event + Blake signup + Avery signup to verify participant projection redaction.
    _, cancelled_ev = _create_event(location="Cancelled", start="2026-10-12T15:00:00Z", end="2026-10-12T18:00:00Z")
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{quote(cancelled_ev['event']['showAndSellId'], safe='')}/cancel",
            body={"expectedVersion": 1, "reason": "Rain"},
        )[0]
        == 200
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23s1/signups",
            sub=WRITE_COLLABORATOR_SUB,
            body={"profileId": AVERY_PID},
        )[0]
        == 201
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23s1/signups",
            sub=BLAKE_SUB,
            body={"profileId": BLAKE_PID},
        )[0]
        == 201
    )
    st, opportunities = _call("GET", f"/api/v1/show-and-sells/campaigns/{enc_avery_c}/opportunities", sub=AVERY_SUB)
    assert st == 200 and opportunities["joined"] is True and len(opportunities["events"]) == 1
    assert opportunities["events"][0]["slots"][0]["mySignup"] == {"status": "ACTIVE", "actualMinutes": 0}
    forbidden_keys = {
        "buyerName",
        "buyerPhone",
        "buyerEmail",
        "sales",
        "weOwe",
        "allocations",
        "finalizations",
        "cashExpectedCents",
        "splitPreview",
        "roundingDraftByProfileId",
        "enteredByAccountId",
        "createdByAccountId",
        "updatedByAccountId",
        "otherDetails",
        "signups",
        "activeRosterMembers",
    }
    assert _walk_keys(opportunities).isdisjoint(forbidden_keys)
    assert "Blake" not in json.dumps(opportunities)

    # Past ended event without mySignup is hidden; with mySignup stays visible.
    _set_clock(monkeypatch, "2026-10-11T00:00:00Z")
    _, avery_past = _call("GET", f"/api/v1/show-and-sells/campaigns/{enc_avery_c}/opportunities", sub=AVERY_SUB)
    _, charlie_past = _call(
        "GET", f"/api/v1/show-and-sells/campaigns/{quote(CHARLIE_CID, safe='')}/opportunities", sub=CHARLIE_SUB
    )
    assert len(avery_past["events"]) == 1 and charlie_past["events"] == []


def test_ss_sm_05_sequential_overlap_sale_work_finalize_auto_reduce(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base(split_default="TIME_WORKED")
    _seed_stock(UC_1, CARAMEL, 4)
    _set_clock(monkeypatch, "2026-10-10T08:00:00Z")

    _, m_resp = _create_event(
        location="Morning", start="2026-10-10T09:00:00Z", end="2026-10-10T12:00:00Z", products=[CARAMEL]
    )
    _, a_resp = _create_event(
        location="Afternoon", start="2026-10-10T13:00:00Z", end="2026-10-10T16:00:00Z", products=[CARAMEL]
    )
    _, o_resp = _create_event(
        location="Overlap", start="2026-10-10T10:00:00Z", end="2026-10-10T11:00:00Z", products=[CARAMEL]
    )
    m_id, a_id, o_id = (
        m_resp["event"]["showAndSellId"],
        a_resp["event"]["showAndSellId"],
        o_resp["event"]["showAndSellId"],
    )
    enc_m, enc_a, enc_o = quote(m_id, safe=""), quote(a_id, safe=""), quote(o_id, safe="")

    st, alloc_m = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_m}/allocations",
        body={"expectedVersion": 1, "allocations": [{"productId": CARAMEL, "allocatedQty": 3}]},
    )
    assert st == 200 and alloc_m["warnings"] == []
    st, alloc_a = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_a}/allocations",
        body={"expectedVersion": 1, "allocations": [{"productId": CARAMEL, "allocatedQty": 3}]},
    )
    assert st == 200 and alloc_a["warnings"][0]["code"] == "SEQUENTIAL_OVER_ASSIGNMENT"
    assert (
        alloc_a["warnings"][0]["available"],
        alloc_a["warnings"][0]["assigned"],
        alloc_a["warnings"][0]["overage"],
    ) == (4, 6, 2)
    st, err_o = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_o}/allocations",
        body={"expectedVersion": 1, "allocations": [{"productId": CARAMEL, "allocatedQty": 3}]},
    )
    assert st == 409 and err_o["error"]["details"]["subcode"] == "CONCURRENT_OVER_ASSIGNMENT"

    for pid in (AVERY_PID, BLAKE_PID, CHARLIE_PID, DEVON_PID):
        assert (
            _call("POST", f"/api/v1/show-and-sells/{enc_m}/slots/SLOT%23s1/signups", body={"profileId": pid})[0] == 201
        )
    _set_clock(monkeypatch, "2026-10-10T10:00:00Z")
    st, sale = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_m}/sales",
        email="admin@example.com",
        body={
            "expectedVersion": 6,
            "saleAt": "2026-10-10T10:00:00Z",
            "paymentMethod": "cash",
            "items": [{"productId": CARAMEL, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert st == 201 and sale["sale"]["totalCents"] == 6000
    assert _get_bal(CARAMEL)["kernelPhysicalQty"] == 2

    for pid, mins in ((AVERY_PID, 180), (BLAKE_PID, 60), (CHARLIE_PID, 60), (DEVON_PID, 60)):
        assert (
            _call(
                "PUT",
                f"/api/v1/show-and-sells/{enc_m}/slots/SLOT%23s1/signups/{quote(pid, safe='')}/work",
                body={"actualMinutes": mins, "expectedVersion": 1},
            )[0]
            == 200
        )
    st, detail = _call("GET", f"/api/v1/show-and-sells/{enc_m}")
    assert st == 200 and detail["splitPreview"]["baseSharesByProfileId"] == {
        AVERY_PID: 3000,
        BLAKE_PID: 1000,
        CHARLIE_PID: 1000,
        DEVON_PID: 1000,
    }
    assert detail["cashExpectedCents"] == 6000

    _set_clock(monkeypatch, "2026-10-10T12:30:00Z")
    st, fin = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_m}/finalize",
        body={
            "expectedVersion": 7,
            "returnsByProductId": [{"productId": CARAMEL, "actualReturnQty": 1}],
            "actualCashCents": 6000,
            "idempotencyKey": "fin-m-1",
        },
    )
    assert st == 200 and fin["warnings"][0]["code"] == "AUTOMATIC_ALLOCATION_REDUCTION"
    assert (fin["warnings"][0]["previousRemainingQty"], fin["warnings"][0]["newRemainingQty"]) == (3, 2)
    # Idempotent replay (SS-API-05).
    st_r, fin_r = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_m}/finalize",
        body={
            "expectedVersion": 7,
            "returnsByProductId": [{"productId": CARAMEL, "actualReturnQty": 1}],
            "actualCashCents": 6000,
            "idempotencyKey": "fin-m-1",
        },
    )
    assert st_r == 200 and fin_r == fin
    assert _ledger().get_item(Key={"pk": UC_1, "sk": f"ALLOC#{CARAMEL}#{a_id}"})["Item"]["remainingQty"] == 2
    assert _get_credit(AVERY_CID)["approvedAmountCents"] == 3000
    assert _get_credit(BLAKE_CID)["approvedAmountCents"] == 1000


def test_ss_sm_06_adjacent_slots_cross_unit_overlap_and_work(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_member(UC_2, UNIT_2, AVERY_PID, "CAMPAIGN#camp-avery-u2", AVERY_SUB, "Avery")
    _set_clock(monkeypatch, "2026-10-10T08:00:00Z")
    slots = [
        {"label": "First Sales", "startAt": "2026-10-10T15:00:00Z", "endAt": "2026-10-10T16:30:00Z", "capacity": 1},
        {
            "slotId": "SLOT#midday",
            "label": "Midday",
            "startAt": "2026-10-10T16:30:00Z",
            "endAt": "2026-10-10T18:30:00Z",
            "capacity": 1,
        },
        {
            "slotId": "SLOT#full",
            "label": "Full Booth",
            "startAt": "2026-10-10T15:00:00Z",
            "endAt": "2026-10-10T18:00:00Z",
            "capacity": 1,
        },
    ]
    st, ev = _create_event(start="2026-10-10T15:00:00Z", end="2026-10-10T18:30:00Z", slots=slots, idem="ev-06")
    assert st == 201 and "address" not in ev["event"]
    # Idempotent replay returns exact original event with generated slotId.
    assert _create_event(start="2026-10-10T15:00:00Z", end="2026-10-10T18:30:00Z", slots=slots, idem="ev-06")[1] == ev
    eid = ev["event"]["showAndSellId"]
    first_sid = ev["event"]["slots"][0]["slotId"]
    enc_e, enc_first = quote(eid, safe=""), quote(first_sid, safe="")

    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/{enc_first}/signups",
            sub=AVERY_SUB,
            body={"profileId": AVERY_PID, "idempotencyKey": "su-1"},
        )[0]
        == 201
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/{enc_first}/signups",
            sub=AVERY_SUB,
            body={"profileId": AVERY_PID, "idempotencyKey": "su-1"},
        )[0]
        == 201
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/{enc_first}/signups",
            sub=AVERY_SUB,
            body={"profileId": AVERY_PID},
        )[1]["error"]["details"]["subcode"]
        == "ALREADY_SIGNED_UP"
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/{enc_first}/signups",
            sub=BLAKE_SUB,
            body={"profileId": BLAKE_PID},
        )[1]["error"]["details"]["subcode"]
        == "SLOT_FULL"
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23midday/signups",
            sub=AVERY_SUB,
            body={"profileId": AVERY_PID},
        )[0]
        == 201
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23full/signups",
            sub=AVERY_SUB,
            body={"profileId": AVERY_PID},
        )[1]["error"]["details"]["subcode"]
        == "SCOUT_SCHEDULE_CONFLICT"
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23full/signups",
            sub=CHARLIE_SUB,
            body={"profileId": CHARLIE_PID},
        )[0]
        == 201
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23full/signups",
            sub=EMERY_SUB,
            body={"profileId": EMERY_PID},
        )[0]
        == 404
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23full/signups",
            sub=READ_COLLABORATOR_SUB,
            body={"profileId": AVERY_PID},
        )[0]
        == 403
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23full/signups", body={"profileId": EMERY_PID})[1][
            "error"
        ]["details"]["subcode"]
        == "SCOUT_NOT_ACTIVE"
    )

    # Cross-Unit overlap blocked on UNIT_2.
    _, ev2 = _create_event(
        uc_enc=ENC_UC2, sub=OTHER_ADMIN_SUB, start="2026-10-10T15:30:00Z", end="2026-10-10T17:00:00Z"
    )
    st, x_err = _call(
        "POST",
        f"/api/v1/show-and-sells/{quote(ev2['event']['showAndSellId'], safe='')}/slots/SLOT%23s1/signups",
        sub=OTHER_ADMIN_SUB,
        body={"profileId": AVERY_PID},
    )
    assert st == 409 and x_err["error"]["details"]["subcode"] == "SCOUT_SCHEDULE_CONFLICT"

    _set_clock(monkeypatch, "2026-10-10T16:00:00Z")
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23midday/signups",
            sub=DEVON_SUB,
            body={"profileId": DEVON_PID},
        )[0]
        == 409
    )
    assert (
        _call(
            "DELETE",
            f"/api/v1/show-and-sells/{enc_e}/slots/{enc_first}/signups/{quote(AVERY_PID, safe='')}",
            sub=AVERY_SUB,
        )[0]
        == 409
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/slots/{enc_first}/signups/{quote(AVERY_PID, safe='')}/work",
            body={"actualMinutes": 75},
        )[0]
        == 200
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23midday/signups/{quote(AVERY_PID, safe='')}/work",
            body={"actualMinutes": 115},
        )[0]
        == 200
    )
    assert _call("GET", f"/api/v1/show-and-sells/{enc_e}")[1]["splitPreview"]["totalWorkedMinutes"] == 190


def test_ss_sm_07_we_owe_lifecycle_and_cash_reconciliation(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(UC_1, CHOC, 3)
    _seed_stock(UC_1, BUTTER, 1)
    _set_clock(monkeypatch, "2026-10-10T14:00:00Z")
    _, ev = _create_event(we_owe=False, products=[CHOC, BUTTER])
    eid = ev["event"]["showAndSellId"]
    enc_e = quote(eid, safe="")
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/allocations",
            body={
                "expectedVersion": 1,
                "allocations": [{"productId": CHOC, "allocatedQty": 2}, {"productId": BUTTER, "allocatedQty": 1}],
            },
        )[0]
        == 200
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23s1/signups", body={"profileId": AVERY_PID})[0]
        == 201
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23s1/signups", body={"profileId": BLAKE_PID})[0]
        == 201
    )

    _set_clock(monkeypatch, "2026-10-10T16:00:00Z")
    # weOweEnabled=false rejects over_sale; client price fields rejected 400.
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales",
            body={
                "expectedVersion": 4,
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethod": "Cash",
                "items": [{"productId": CHOC, "immediateQty": 3, "weOweQty": 0}],
            },
        )[0]
        == 409
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales",
            body={
                "expectedVersion": 4,
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethod": "Cash",
                "totalCents": 1,
                "items": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 0}],
            },
        )[0]
        == 400
    )
    assert (
        _call("PATCH", f"/api/v1/show-and-sells/{enc_e}", body={"expectedVersion": 4, "weOweEnabled": True})[0] == 200
    )

    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales",
            body={
                "expectedVersion": 5,
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethod": "Cash",
                "lineItems": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 0}],
                "idempotencyKey": "s1",
            },
        )[0]
        == 201
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales",
            body={
                "expectedVersion": 5,
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethod": "Cash",
                "lineItems": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 0}],
                "idempotencyKey": "s1",
            },
        )[0]
        == 201
    )
    st, sale2 = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 6,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Other",
            "otherDetails": "Pending",
            "buyerName": "Quinn",
            "buyerPhone": "303-555-0101",
            "buyerEmail": "q@example.com",
            "items": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 2}],
        },
    )
    assert st == 201 and sale2["sale"]["totalCents"] == 7500
    wid = sale2["createdWeOwe"][0]["weOweId"]
    enc_w = quote(wid, safe="")
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales",
            body={
                "expectedVersion": 7,
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethod": "Other",
                "otherDetails": "$10 cash + $10 Venmo",
                "buyerName": "Sam",
                "items": [{"productId": BUTTER, "immediateQty": 1, "weOweQty": 0}],
            },
        )[0]
        == 201
    )

    # Disabling weOweEnabled is blocked once used (SS-SM-11).
    assert (
        _call("PATCH", f"/api/v1/show-and-sells/{enc_e}", body={"expectedVersion": 8, "weOweEnabled": False})[1][
            "error"
        ]["details"]["subcode"]
        == "WE_OWE_IN_USE"
    )
    st, res = _call(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{enc_w}/reserve",
        body={"expectedVersion": 1, "quantity": 1, "idempotencyKey": "wr-1"},
    )
    assert st == 200 and res["obligation"]["reservedQty"] == 1 and _get_bal(CHOC)["soldInPossessionQty"] == 1
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/we-owe/{enc_w}/reserve",
            body={"expectedVersion": 1, "quantity": 1, "idempotencyKey": "wr-1"},
        )[0]
        == 200
    )
    assert (
        _call("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC1}/we-owe")[1]["sellableKernelQtyByProduct"][CHOC]
        == 0
    )

    for pid in (AVERY_PID, BLAKE_PID):
        assert (
            _call(
                "PUT",
                f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23s1/signups/{quote(pid, safe='')}/work",
                body={"actualMinutes": 60},
            )[0]
            == 200
        )
    _set_clock(monkeypatch, "2026-10-10T18:30:00Z")
    st, fin = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/finalize",
        body={
            "expectedVersion": 8,
            "returnsByProductId": {CHOC: 0, BUTTER: 0},
            "manualCashAdjustmentCents": 1000,
            "manualCashAdjustmentReason": "Starting till",
            "actualCashCents": 3400,
            "cashDiscrepancyReason": "Short $1",
        },
    )
    assert st == 200
    assert fin["finalization"]["cash"] == {
        "calculatedExpectedCashCents": 2500,
        "manualAdjustmentCents": 1000,
        "adjustmentReason": "Starting till",
        "adjustedExpectedCashCents": 3500,
        "actualCashCents": 3400,
        "discrepancyCents": -100,
        "discrepancyExplanation": "Short $1",
    }
    assert (
        _get_credit(AVERY_CID)["approvedAmountCents"] == 6000 and _get_credit(BLAKE_CID)["approvedAmountCents"] == 6000
    )

    st, fk = _call(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{enc_w}/fulfill",
        body={"expectedVersion": 2, "quantity": 1, "source": "KERNEL_STOCK"},
    )
    assert (
        st == 200
        and fk["obligation"]["remainingQty"] == 1
        and _get_bal(CHOC)["kernelPhysicalQty"] == 0
        and _get_bal(CHOC)["soldInPossessionQty"] == 0
    )
    st, fe = _call(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{enc_w}/fulfill",
        body={"expectedVersion": 3, "quantity": 1, "source": "COUNCIL_DIRECT"},
    )
    assert (
        st == 200
        and fe["obligation"]["status"] == "CLOSED"
        and fe["obligation"]["closeReason"] == "FULFILLED"
        and fe["balance"] is None
    )


def test_ss_sm_08_09_reopen_02_deactivated_pm_and_rounding(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(UC_1, CARAMEL, 10)
    _seed_stock(UC_1, BUTTER, 10)
    _set_clock(monkeypatch, "2026-10-10T16:00:00Z")
    _, ev = _create_event(we_owe=True, products=[CARAMEL, BUTTER])
    eid = ev["event"]["showAndSellId"]
    enc_e = quote(eid, safe="")
    for pid in (AVERY_PID, BLAKE_PID, CHARLIE_PID):
        assert (
            _call("POST", f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23s1/signups", body={"profileId": pid})[0] == 201
        )
        assert (
            _call(
                "PUT",
                f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23s1/signups/{quote(pid, safe='')}/work",
                body={"actualMinutes": 60},
            )[0]
            == 200
        )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/allocations",
            body={"expectedVersion": 4, "allocations": [{"productId": BUTTER, "allocatedQty": 5}]},
        )[0]
        == 200
    )

    # Deactivated custom method blocked on new sale; active Venmo Pack allowed.
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales",
            body={
                "expectedVersion": 5,
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethod": "Legacy Pay",
                "items": [{"productId": BUTTER, "immediateQty": 1, "weOweQty": 0}],
            },
        )[1]["error"]["details"]["subcode"]
        == "PAYMENT_METHOD_INACTIVE"
    )
    _, sale_v = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 5,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Venmo Pack",
            "buyerName": "Buyer",
            "items": [{"productId": BUTTER, "immediateQty": 5, "weOweQty": 0}],
        },
    )
    sid_v = sale_v["sale"]["saleId"]
    enc_sv = quote(sid_v, safe="")
    # Rename & deactivate Venmo Pack on unit metadata; correction retains original snapshot.
    _units().update_item(
        Key={"pk": UNIT_1, "sk": "METADATA"},
        UpdateExpression="SET paymentMethods = :p",
        ExpressionAttributeValues={
            ":p": [
                {
                    "paymentMethodId": "pm-venmo",
                    "displayName": "Venmo (Unit)",
                    "normalizedName": "venmo (unit)",
                    "isActive": False,
                    "version": 2,
                }
            ]
        },
    )
    st, corr = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/sales/{enc_sv}",
        body={
            "expectedVersion": 6,
            "reason": "Correct payment snapshot",
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Venmo Pack",
            "items": [{"productId": BUTTER, "immediateQty": 5, "weOweQty": 0}],
            "idempotencyKey": "upd-1",
        },
    )
    assert (
        st == 200
        and corr["sale"]["paymentMethodSnapshot"]["displayName"] == "Venmo Pack"
        and corr["sale"]["revision"] == 2
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/sales/{enc_sv}",
            body={
                "expectedVersion": 6,
                "reason": "Correct payment snapshot",
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethod": "Venmo Pack",
                "items": [{"productId": BUTTER, "immediateQty": 5, "weOweQty": 0}],
                "idempotencyKey": "upd-1",
            },
        )[0]
        == 200
    )

    # Rounding block (10000 cents / 3 = 3333 each + 1 unassigned), save draft, finalize -> Blake 3334.
    _set_clock(monkeypatch, "2026-10-10T18:30:00Z")
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_e}/finalize", body={"expectedVersion": 7, "actualCashCents": 0})[1][
            "error"
        ]["details"]["subcode"]
        == "UNASSIGNED_ROUNDING_CENTS"
    )
    st, draft = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/rounding-draft",
        body={"expectedVersion": 7, "roundingAssignments": {BLAKE_PID: 1}},
    )
    assert st == 200 and draft["eventVersion"] == 8
    st, fin1 = _call(
        "POST", f"/api/v1/show-and-sells/{enc_e}/finalize", body={"expectedVersion": 8, "actualCashCents": 0}
    )
    assert (
        st == 200
        and _get_credit(BLAKE_CID)["approvedAmountCents"] == 3334
        and _get_credit(AVERY_CID)["approvedAmountCents"] == 3333
    )

    # REOPEN-02: zero stock movement, credits suspended, sales edits touch ONLY SALE# + EVENT#.
    stock_before = _get_bal(CARAMEL)["kernelPhysicalQty"]
    st, reopened = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/reopen",
        body={"expectedVersion": 9, "reason": "Reassign cent", "idempotencyKey": "ro-1"},
    )
    assert (
        st == 200
        and reopened["suspendedFinalization"]["status"] == "SUSPENDED"
        and _get_credit(BLAKE_CID)["approvedAmountCents"] == 0
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/reopen",
            body={"expectedVersion": 9, "reason": "Reassign cent", "idempotencyKey": "ro-1"},
        )[0]
        == 200
    )
    assert _get_bal(CARAMEL)["kernelPhysicalQty"] == stock_before

    # While REOPENED: create + edit + void sales mutate zero stock / zero WE_OWE#.
    st, r_sale = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 10,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "buyerName": "Reopen Buyer",
            "items": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 1}],
        },
    )
    assert st == 201 and r_sale["createdWeOwe"] == [] and _get_bal(CARAMEL)["kernelPhysicalQty"] == stock_before
    enc_rs = quote(r_sale["sale"]["saleId"], safe="")
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/sales/{enc_rs}",
            body={
                "expectedVersion": 11,
                "reason": "Adjust reopen sale",
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethod": "Cash",
                "buyerName": "Reopen Buyer",
                "items": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 2}],
            },
        )[0]
        == 200
    )
    st, r_void = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 12,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "items": [{"productId": BUTTER, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales/{quote(r_void['sale']['saleId'], safe='')}/void",
            body={"expectedVersion": 13, "reason": "Undo"},
        )[0]
        == 200
    )
    assert _get_bal(CARAMEL)["kernelPhysicalQty"] == stock_before

    # Re-finalize: reassign cent Blake -> Avery; reconcile newly created WE_OWE# + mark v1 SUPERSEDED.
    st, fin2 = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/finalize",
        body={"expectedVersion": 14, "actualCashCents": 9000, "roundingAssignments": {AVERY_PID: 1}},
    )
    assert st == 200 and fin2["finalization"]["versionNumber"] == 2
    # v1 returned 1; v2 sold 1 and returned 1 -> net delta -1 from stock_before.
    assert _get_bal(CARAMEL)["kernelPhysicalQty"] == stock_before - 1
    assert (
        _get_credit(AVERY_CID)["approvedAmountCents"] == 6334 and _get_credit(BLAKE_CID)["approvedAmountCents"] == 6333
    )
    v1_item = _ledger().get_item(Key={"pk": UC_1, "sk": fin1["finalization"]["finalizationId"]})["Item"]
    assert v1_item["status"] == "SUPERSEDED"
    assert any(c["profileId"] == BLAKE_PID and c["amountCents"] == 3334 for c in v1_item["credits"])
    # Sparse profileId-sk-index contains only CREDIT_SUMMARY#* (and CUSTODY#* when present).
    gsi = _ledger().query(IndexName="profileId-sk-index", KeyConditionExpression=Key("profileId").eq(AVERY_PID))[
        "Items"
    ]
    assert [row["sk"] for row in gsi] == [f"CREDIT_SUMMARY#{AVERY_CID}"]


def test_ss_sm_11_cancel_slots_shift_and_edge_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(UC_1, BUTTER, 5)
    _set_clock(monkeypatch, "2026-10-10T10:00:00Z")
    _, ev = _create_event(
        start="2026-10-10T15:00:00Z",
        end="2026-10-10T19:00:00Z",
        we_owe=True,
        address="Old Addr",
        slots=[
            {
                "slotId": "SLOT#a",
                "label": "A",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": 2,
            },
            {
                "slotId": "SLOT#b",
                "label": "B",
                "startAt": "2026-10-10T16:00:00Z",
                "endAt": "2026-10-10T17:00:00Z",
                "capacity": 2,
            },
        ],
    )
    eid = ev["event"]["showAndSellId"]
    enc_e = quote(eid, safe="")
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/allocations",
            body={"expectedVersion": 1, "allocations": [{"productId": BUTTER, "allocatedQty": 2}]},
        )[0]
        == 200
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23a/signups", body={"profileId": AVERY_PID})[0] == 201
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23b/signups", body={"profileId": AVERY_PID})[0] == 201
    )

    # Patch rejects startAt without endAt (pair required); clears address when blank.
    assert (
        _call(
            "PATCH", f"/api/v1/show-and-sells/{enc_e}", body={"expectedVersion": 4, "startAt": "2026-10-10T14:00:00Z"}
        )[0]
        == 400
    )
    st, patched = _call("PATCH", f"/api/v1/show-and-sells/{enc_e}", body={"expectedVersion": 4, "address": ""})
    assert st == 200 and "address" not in patched["event"]

    # Slot time shift: endAt-only shift, then startAt shift, plus internal overlap conflict.
    st, ov = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/slots",
        body={
            "expectedVersion": 5,
            "slots": [
                {
                    "slotId": "SLOT#a",
                    "label": "A",
                    "startAt": "2026-10-10T15:00:00Z",
                    "endAt": "2026-10-10T16:30:00Z",
                    "capacity": 2,
                },
                {
                    "slotId": "SLOT#b",
                    "label": "B",
                    "startAt": "2026-10-10T16:00:00Z",
                    "endAt": "2026-10-10T17:00:00Z",
                    "capacity": 2,
                },
            ],
        },
    )
    assert st == 409 and ov["error"]["details"]["subcode"] == "SCOUT_SCHEDULE_CONFLICT"
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/slots",
            body={
                "expectedVersion": 5,
                "slots": [
                    {
                        "slotId": "SLOT#a",
                        "label": "A",
                        "startAt": "2026-10-10T15:00:00Z",
                        "endAt": "2026-10-10T15:45:00Z",
                        "capacity": 2,
                    },
                    {
                        "slotId": "SLOT#b",
                        "label": "B",
                        "startAt": "2026-10-10T16:15:00Z",
                        "endAt": "2026-10-10T17:30:00Z",
                        "capacity": 2,
                    },
                ],
            },
        )[0]
        == 200
    )
    # Unchanged slot edit skips shift.
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/slots",
            body={
                "expectedVersion": 6,
                "slots": [
                    {
                        "slotId": "SLOT#a",
                        "label": "A2",
                        "startAt": "2026-10-10T15:00:00Z",
                        "endAt": "2026-10-10T15:45:00Z",
                        "capacity": 2,
                    },
                    {
                        "slotId": "SLOT#b",
                        "label": "B",
                        "startAt": "2026-10-10T16:15:00Z",
                        "endAt": "2026-10-10T17:30:00Z",
                        "capacity": 2,
                    },
                ],
            },
        )[0]
        == 200
    )

    # Cancel before start releases alloc + signup + COMMIT#; replay succeeds.
    st, can = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/cancel",
        body={"expectedVersion": 7, "reason": "Storm", "idempotencyKey": "c-1"},
    )
    assert st == 200 and can["releasedAllocations"] == 1 and can["cancelledSignups"] == 2
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/cancel",
            body={"expectedVersion": 7, "reason": "Storm", "idempotencyKey": "c-1"},
        )[0]
        == 200
    )
    assert "Item" not in _ledger().get_item(
        Key={"pk": f"SCOUT_COMMIT#{AVERY_PID}", "sk": f"COMMIT#2026-10-10T15:00:00Z#{eid}#SLOT#a"}
    )

    # Phase 9: unlocked cancel allowed after startAt with optional omitted/blank reason.
    _, ev2 = _create_event(start="2026-10-10T15:00:00Z", end="2026-10-10T18:00:00Z")
    _set_clock(monkeypatch, "2026-10-10T15:00:00Z")
    st_ev2_cancel, body_ev2_cancel = _call(
        "POST",
        f"/api/v1/show-and-sells/{quote(ev2['event']['showAndSellId'], safe='')}/cancel",
        body={"expectedVersion": 1, "reason": "   "},
    )
    assert st_ev2_cancel == 200 and body_ev2_cancel["event"]["status"] == "CANCELLED"
    assert "cancellationReason" not in body_ev2_cancel["event"]


def test_sales_we_owe_reconcile_void_and_misc_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(UC_1, CHOC, 6)
    _seed_stock(UC_1, BUTTER, 4)
    _set_clock(monkeypatch, "2026-10-10T16:00:00Z")
    _, ev = _create_event(we_owe=True, products=[CHOC, BUTTER])
    eid = ev["event"]["showAndSellId"]
    enc_e = quote(eid, safe="")
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/allocations",
            body={"expectedVersion": 1, "allocations": [{"productId": CHOC, "allocatedQty": 3}]},
        )[0]
        == 200
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/allocations",
            body={
                "expectedVersion": 2,
                "allocations": [{"productId": CHOC, "allocatedQty": 3}, {"productId": BUTTER, "allocatedQty": 0}],
            },
        )[0]
        == 200
    )
    assert (
        _call("PUT", f"/api/v1/show-and-sells/{enc_e}/allocations", body={"expectedVersion": 3, "allocations": "bad"})[
            0
        ]
        == 400
    )
    assert (
        _call(
            "PUT", f"/api/v1/show-and-sells/{enc_e}/allocations", body={"expectedVersion": 3, "allocations": ["bad"]}
        )[0]
        == 400
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/allocations",
            body={"expectedVersion": 3, "allocations": [{"productId": "NOPE", "allocatedQty": 1}]},
        )[0]
        == 400
    )

    # Create sale with We Owe + reserve + edit reducing We Owe clamps reservedQty & writes WE_OWE_RELEASE.
    _, s1 = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 3,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "pm-venmo",
            "buyerName": "Pat",
            "items": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 3}],
        },
    )
    sid1, wid1 = s1["sale"]["saleId"], s1["createdWeOwe"][0]["weOweId"]
    enc_s1, enc_w1 = quote(sid1, safe=""), quote(wid1, safe="")
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/allocations",
            body={"expectedVersion": 4, "allocations": [{"productId": CHOC, "allocatedQty": 0}]},
        )[1]["error"]["details"]["subcode"]
        == "ALLOCATION_BELOW_SOLD"
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/we-owe/{enc_w1}/reserve", body={"expectedVersion": 1, "qty": 3})[0]
        == 200
    )
    # Sale edit and void require a non-blank reason.
    edit_s1_body = {
        "expectedVersion": 4,
        "saleAt": "2026-10-10T16:00:00Z",
        "paymentMethod": "Cash",
        "buyerName": "Pat",
        "items": [
            {"productId": CHOC, "immediateQty": 1, "weOweQty": 1},
            {"productId": BUTTER, "immediateQty": 0, "weOweQty": 1},
        ],
    }
    assert _call("PUT", f"/api/v1/show-and-sells/{enc_e}/sales/{enc_s1}", body=edit_s1_body)[0] == 400
    assert (
        _call("PUT", f"/api/v1/show-and-sells/{enc_e}/sales/{enc_s1}", body={**edit_s1_body, "reason": "   "})[0] == 400
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/sales/{enc_s1}",
            body={**edit_s1_body, "reason": "Adjust We Owe quantities"},
        )[0]
        == 200
    )
    ow1_after = _ledger().get_item(Key={"pk": UC_1, "sk": wid1})["Item"]
    assert ow1_after["reservedQty"] == 1 and ow1_after["originalQty"] == 1 and ow1_after["version"] == 3
    assert (
        _call("POST", f"/api/v1/show-and-sells/we-owe/{enc_w1}/release", body={"expectedVersion": 3, "quantity": 1})[0]
        == 200
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/we-owe/{enc_w1}/reserve", body={"expectedVersion": 4, "quantity": 1})[0]
        == 200
    )
    # Void sale with reserved unfulfilled We Owe restores stock, releases reservation, preserves originalQty.
    st, v1 = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales/{enc_s1}/void",
        body={"expectedVersion": 5, "reason": "Cancel", "idempotencyKey": "v-1"},
    )
    assert st == 200 and v1["sale"]["status"] == "VOIDED"
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales/{enc_s1}/void",
            body={"expectedVersion": 5, "reason": "Cancel", "idempotencyKey": "v-1"},
        )[0]
        == 200
    )
    ow1_voided = _ledger().get_item(Key={"pk": UC_1, "sk": wid1})["Item"]
    assert (
        ow1_voided["status"] == "CLOSED"
        and ow1_voided["originalQty"] == 1
        and ow1_voided["cancelledQty"] == 1
        and ow1_voided["reservedQty"] == 0
    )

    # Sale with fulfilled We Owe cannot be voided; missing/already-voided checks.
    _, s2 = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 6,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "buyerName": "Kim",
            "items": [{"productId": CHOC, "immediateQty": 0, "weOweQty": 2}],
        },
    )
    enc_s2, enc_w2 = quote(s2["sale"]["saleId"], safe=""), quote(s2["createdWeOwe"][0]["weOweId"], safe="")
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/we-owe/{enc_w2}/fulfill",
            body={"expectedVersion": 1, "quantity": 1, "source": "COUNCIL_DIRECT"},
        )[0]
        == 200
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales/{enc_s2}/void",
            body={"expectedVersion": 7, "reason": "Void attempt"},
        )[1]["error"]["details"]["subcode"]
        == "WE_OWE_ALREADY_FULFILLED"
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/sales/{enc_s2}",
            body={
                "expectedVersion": 7,
                "reason": "Reduce We Owe",
                "saleAt": "2026-10-10T16:00:00Z",
                "paymentMethod": "Cash",
                "buyerName": "Kim",
                "items": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 0}],
            },
        )[1]["error"]["details"]["subcode"]
        == "WE_OWE_BELOW_FULFILLED"
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales/SALE%23missing/void",
            body={"expectedVersion": 7, "reason": "Missing sale"},
        )[0]
        == 404
    )

    # Rounding draft & finalize input validation branches + reopen/inactive guards.
    _set_clock(monkeypatch, "2026-10-10T18:30:00Z")
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/rounding-draft",
            body={"expectedVersion": 7, "roundingDraftByProfileId": {AVERY_PID: -1}},
        )[0]
        == 400
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/rounding-draft",
            body={"expectedVersion": 7, "roundingDraftByProfileId": "bad"},
        )[0]
        == 400
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/finalize",
            body={"expectedVersion": 7, "actualCashCents": 5000, "returnsByProductId": "bad"},
        )[0]
        == 400
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/finalize",
            body={"expectedVersion": 7, "actualCashCents": 5000, "returnsByProductId": [{"no": 1}]},
        )[0]
        == 400
    )
    st_var, body_var = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/finalize",
        body={
            "expectedVersion": 7,
            "actualCashCents": 5000,
            "returnLines": [{"productId": CHOC, "actualReturnQty": 0}],
        },
    )
    assert st_var == 400 and "varianceReason" in json.dumps(body_var)
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_e}/reopen", body={"expectedVersion": 7, "reason": "No"})[1][
            "error"
        ]["details"]["subcode"]
        == "EVENT_NOT_FINALIZED"
    )


def test_common_helpers_and_remaining_edge_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    # require_caller_id None path, require_dict_body non-dict, actor_label fallback, _norm_id errors.
    synth = HttpRequest("GET", "/", "/", {}, {}, {}, "", None, {}, None, None, False, False, False, "r1")
    with pytest.raises(AppError) as unauth:
        common.require_caller_id(synth)
    assert unauth.value.error_code == ErrorCode.UNAUTHORIZED
    assert (
        common.actor_label(
            HttpRequest("GET", "/", "/", {}, {}, {}, "", None, {}, "s", "ACCOUNT#s", False, False, False, "r1")
        )
        == "ACCOUNT#s"
    )
    with pytest.raises(AppError):
        common.require_dict_body(["not-dict"])
    with pytest.raises(AppError):
        common.normalize_event_id("EVENT#bad#id")
    with pytest.raises(AppError):
        common.normalize_profile_id(123)

    # is_unit_admin returns False for NOT_FOUND and re-raises unexpected errors.
    assert common.is_unit_admin(f"ACCOUNT#{STRANGER_SUB}", UNIT_1) is False
    monkeypatch.setattr(
        common.unit_auth,
        "verify_unit_admin",
        lambda _a, _u: (_ for _ in ()).throw(AppError(ErrorCode.RESOURCE_BUSY, "busy")),
    )
    with pytest.raises(AppError) as busy_exc:
        common.is_unit_admin(f"ACCOUNT#{ADMIN_SUB}", UNIT_1)
    assert busy_exc.value.error_code == ErrorCode.RESOURCE_BUSY
    monkeypatch.undo()

    # Uniform 404 on missing pointers, missing event/we-owe rows, missing catalog.
    for fn in (
        lambda: common.load_event_context("EVENT#missing"),
        lambda: common.load_event_for_admin(f"ACCOUNT#{ADMIN_SUB}", "EVENT#missing"),
        lambda: common.load_we_owe_for_admin(f"ACCOUNT#{ADMIN_SUB}", "WE_OWE#missing"),
        lambda: common.load_catalog_products("CATALOG#missing"),
    ):
        with pytest.raises(AppError) as nf:
            fn()
        assert nf.value.error_code == ErrorCode.NOT_FOUND

    # Stale/missing share ownerAccountId -> NONE.
    _shares().put_item(Item={"profileId": AVERY_PID, "targetAccountId": "ACCOUNT#no-owner", "permissions": ["WRITE"]})
    _shares().put_item(
        Item={
            "profileId": AVERY_PID,
            "targetAccountId": "ACCOUNT#gone-owner",
            "ownerAccountId": "ACCOUNT#missing",
            "permissions": ["WRITE"],
        }
    )
    assert common.check_profile_access_level("ACCOUNT#no-owner", AVERY_PID) == "NONE"
    assert common.check_profile_access_level("ACCOUNT#gone-owner", AVERY_PID) == "NONE"

    # Non-FOUND AppError propagation in _uc_admin_uniform.
    monkeypatch.setattr(
        common.unit_auth,
        "verify_unit_campaign_admin",
        lambda _a, _u: (_ for _ in ()).throw(AppError(ErrorCode.RESOURCE_BUSY, "busy")),
    )
    _ledger().put_item(
        Item={"pk": "EVENT_LOOKUP#EVENT#ghost", "sk": "POINTER", "unitId": UNIT_1, "unitCampaignId": UC_1}
    )
    with pytest.raises(AppError) as busy_uc:
        common.load_event_for_admin(f"ACCOUNT#{ADMIN_SUB}", "EVENT#ghost")
    assert busy_uc.value.error_code == ErrorCode.RESOURCE_BUSY
    monkeypatch.undo()
    with pytest.raises(AppError) as ghost_nf:
        common.load_event_for_admin(f"ACCOUNT#{ADMIN_SUB}", "EVENT#ghost")
    assert ghost_nf.value.error_code == ErrorCode.NOT_FOUND
    _ledger().put_item(
        Item={"pk": "WE_OWE_LOOKUP#WE_OWE#ghost", "sk": "POINTER", "unitId": UNIT_1, "unitCampaignId": UC_1}
    )
    with pytest.raises(AppError) as ghost_ow:
        common.load_we_owe_for_admin(f"ACCOUNT#{ADMIN_SUB}", "WE_OWE#ghost")
    assert ghost_ow.value.error_code == ErrorCode.NOT_FOUND

    # append_balance_upsert insufficient stock and version=0 put path + payment matcher edge paths.
    uow = TransactUnitOfWork()
    with pytest.raises(AppError):
        common.append_balance_upsert(
            uow,
            UC_1,
            inv_d.ProductBalance(CARAMEL, 1, 0, 0, 1),
            phys_delta=-2,
            sold_delta=0,
            now="2026-10-10T00:00:00Z",
        )
    created_bal = common.append_balance_upsert(
        uow, UC_1, inv_d.ProductBalance(CARAMEL, 0, 0, 0, 0), phys_delta=2, sold_delta=0, now="2026-10-10T00:00:00Z"
    )
    assert created_bal["version"] == 1
    assert (
        common.normalize_sale_payload(
            {"paymentMethod": 123, "items": [{"productId": CARAMEL}]},
            [],
            existing_sale={"lineItems": [{"productId": CARAMEL, "lineItemId": "ln-1"}]},
        )["paymentMethodId"]
        == 123
    )
    assert (
        common.normalize_sale_payload({"paymentMethod": "unknown", "lineItems": "not-list"}, [])["paymentMethodId"]
        == "unknown"
    )
    assert common.normalize_sale_payload(
        {"lineItems": ["str-line"]}, [], existing_sale={"lineItems": [{"productId": CARAMEL, "lineItemId": "ln-1"}]}
    )["lineItems"] == ["str-line"]
    assert common.normalize_sale_payload(
        {"lineItems": [{"productId": BUTTER}]},
        [],
        existing_sale={"lineItems": [{"productId": CARAMEL, "lineItemId": "ln-1"}]},
    )["lineItems"] == [{"productId": BUTTER}]
    assert (
        common.format_allocation({"productId": CARAMEL, "showAndSellId": "EVENT#1", "startAt": "s", "endAt": "e"})[
            "productName"
        ]
        == CARAMEL
    )
    assert events_ops._prep_slots("not-list") == "not-list"
    assert common.now_iso().endswith("Z")

    # Inactive UC rejects event creation and parent signup; cancel_slot_signup missing/admin checks; work missing/not-active.
    _units().update_item(
        Key={"pk": UC_1, "sk": "METADATA"},
        UpdateExpression="SET isActive = :f",
        ExpressionAttributeValues={":f": False},
    )
    assert _create_event()[1]["error"]["details"]["subcode"] == "UNIT_CAMPAIGN_INACTIVE"
    _units().update_item(
        Key={"pk": UC_1, "sk": "METADATA"}, UpdateExpression="SET isActive = :t", ExpressionAttributeValues={":t": True}
    )
    _, ev_c = _create_event(start="2026-10-10T15:00:00Z", end="2026-10-10T18:00:00Z")
    enc_ec = quote(ev_c["event"]["showAndSellId"], safe="")
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_ec}/slots/SLOT%23missing/signups", body={"profileId": AVERY_PID})[0]
        == 404
    )
    assert (
        _call("DELETE", f"/api/v1/show-and-sells/{enc_ec}/slots/SLOT%23s1/signups/{quote(AVERY_PID, safe='')}")[0]
        == 404
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_ec}/slots/SLOT%23s1/signups/{quote(AVERY_PID, safe='')}/work",
            body={"actualMinutes": 0},
        )[0]
        == 404
    )
    _units().update_item(
        Key={"pk": UC_1, "sk": "METADATA"},
        UpdateExpression="SET isActive = :f",
        ExpressionAttributeValues={":f": False},
    )
    # Non-admin parent signup blocked on inactive UC; admin signup allowed regardless of uc.isActive.
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_ec}/slots/SLOT%23s1/signups",
            sub=AVERY_SUB,
            body={"profileId": AVERY_PID},
        )[1]["error"]["details"]["subcode"]
        == "UNIT_CAMPAIGN_INACTIVE"
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_ec}/slots/SLOT%23s1/signups", body={"profileId": AVERY_PID})[0]
        == 201
    )
    _units().update_item(
        Key={"pk": UC_1, "sk": "METADATA"}, UpdateExpression="SET isActive = :t", ExpressionAttributeValues={":t": True}
    )

    # Re-signup after cancel reuses existing row and increments signup version; GUARD absent path on cancel_slot_signup.
    _ledger().delete_item(Key={"pk": f"SCOUT_COMMIT#{AVERY_PID}", "sk": "GUARD"})
    assert (
        _call("DELETE", f"/api/v1/show-and-sells/{enc_ec}/slots/SLOT%23s1/signups/{quote(AVERY_PID, safe='')}")[0]
        == 200
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_ec}/slots/SLOT%23s1/signups", body={"profileId": AVERY_PID})[1][
            "signup"
        ]["version"]
        == 3
    )

    # REOPEN-02 re-finalize closing removed We Owe + missing approved finalization + zero-qty alloc cancel.
    _set_clock(monkeypatch, "2026-10-10T16:00:00Z")
    _seed_stock(UC_1, CARAMEL, 3)
    _, ev_rf = _create_event(we_owe=True, products=[CARAMEL])
    enc_rf = quote(ev_rf["event"]["showAndSellId"], safe="")
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_rf}/allocations",
            body={"expectedVersion": 1, "allocations": [{"productId": CARAMEL, "allocatedQty": 2}]},
        )[0]
        == 200
    )
    _, s_rf = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_rf}/sales",
        body={
            "expectedVersion": 2,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "buyerName": "Jo",
            "items": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 2}],
        },
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_rf}/slots/SLOT%23s1/signups", body={"profileId": BLAKE_PID})[0]
        == 201
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_rf}/slots/SLOT%23s1/signups/{quote(BLAKE_PID, safe='')}/work",
            body={"actualMinutes": 60},
        )[0]
        == 200
    )
    # Reserve 1 on We Owe, finalize, reopen, void sale while REOPENED, re-finalize (closes We Owe & releases reserve).
    enc_wrf = quote(s_rf["createdWeOwe"][0]["weOweId"], safe="")
    assert (
        _call("POST", f"/api/v1/show-and-sells/we-owe/{enc_wrf}/reserve", body={"expectedVersion": 1, "quantity": 1})[0]
        == 200
    )
    # Exercise finalize with a CANCELLED signup, a 0-minute signup, and a signup without campaignId.
    ev_rf_id = ev_rf["event"]["showAndSellId"]
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SIGNUP#{ev_rf_id}#SLOT#s1#{CHARLIE_PID}",
            "showAndSellId": ev_rf_id,
            "slotId": "SLOT#s1",
            "scoutProfileId": CHARLIE_PID,
            "status": "CANCELLED",
            "actualMinutes": 0,
            "version": 1,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SIGNUP#{ev_rf_id}#SLOT#s1#{DEVON_PID}",
            "showAndSellId": ev_rf_id,
            "slotId": "SLOT#s1",
            "scoutProfileId": DEVON_PID,
            "status": "ACTIVE",
            "actualMinutes": 0,
            "version": 1,
        }
    )
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SIGNUP#{ev_rf_id}#SLOT#s1#{EMERY_PID}",
            "showAndSellId": ev_rf_id,
            "slotId": "SLOT#s1",
            "scoutProfileId": EMERY_PID,
            "status": "ACTIVE",
            "actualMinutes": 60,
            "version": 1,
        }
    )
    _set_clock(monkeypatch, "2026-10-10T18:30:00Z")
    _, f_rf = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_rf}/finalize",
        body={"expectedVersion": 4, "returnsByProductId": {CARAMEL: 1}, "actualCashCents": 9000},
    )
    finalize_ops._subtract_one_credit(
        TransactUnitOfWork(), UC_1, "EVENT#none", "CAMPAIGN#missing", None, "2026-10-10T00:00:00Z"
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_rf}/reopen", body={"expectedVersion": 5, "reason": "Fix"})[0] == 200
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_rf}/sales/{quote(s_rf['sale']['saleId'], safe='')}/void",
            body={"expectedVersion": 6, "reason": "Drop"},
        )[0]
        == 200
    )
    finalize_again_st, finalize_again_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_rf}/finalize",
        body={"expectedVersion": 7, "returnsByProductId": {CARAMEL: 2}, "actualCashCents": 0},
    )
    assert finalize_again_st == 200, finalize_again_body
    assert _ledger().get_item(Key={"pk": UC_1, "sk": s_rf["createdWeOwe"][0]["weOweId"]})["Item"]["status"] == "CLOSED"
    caramel_bal = _get_bal(CARAMEL)
    assert caramel_bal["kernelPhysicalQty"] == 3 and caramel_bal["soldInPossessionQty"] == 0

    # Missing approved finalization guard on reopen.
    _ledger().update_item(
        Key={"pk": UC_1, "sk": ev_rf_id},
        UpdateExpression="SET approvedFinalizationId = :m",
        ExpressionAttributeValues={":m": "FINAL#missing"},
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_rf}/reopen", body={"expectedVersion": 8, "reason": "Oops"})[1][
            "error"
        ]["details"]["subcode"]
        == "FINALIZATION_MISSING"
    )
    assert f_rf["finalization"]["versionNumber"] == 1
    assert sales_ops._load_sale_we_owe(UC_1, "SALE#none") == {}
    with pytest.raises(AppError) as low_ow:
        sales_ops._compute_reconciled_ow({"weOweId": "WE_OWE#1", "fulfilledQty": 2}, 1, preserve_original=False)
    assert low_ow.value.details["subcode"] == "WE_OWE_BELOW_FULFILLED"

    # Cover list_show_and_sells sale metrics (active + voided), get_show_and_sell with REMOVED member,
    # PATCH weOweEnabled=False with voided We Owe sale, and void_sale on already-CLOSED linked We Owe.
    _seed_member(UC_1, UNIT_1, "PROFILE#removed", "CAMPAIGN#removed", STRANGER_SUB, "Gone", status="REMOVED")
    assert _call("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC1}")[0] == 200
    _set_clock(monkeypatch, "2026-10-10T10:00:00Z")
    _, ev_m = _create_event(
        start="2026-10-12T15:00:00Z",
        end="2026-10-12T19:00:00Z",
        we_owe=True,
        products=[CHOC],
        slots=[
            {
                "slotId": "SLOT#x1",
                "label": "X1",
                "startAt": "2026-10-12T15:00:00Z",
                "endAt": "2026-10-12T16:00:00Z",
                "capacity": 2,
            },
            {
                "slotId": "SLOT#x2",
                "label": "X2",
                "startAt": "2026-10-12T17:00:00Z",
                "endAt": "2026-10-12T18:00:00Z",
                "capacity": 2,
            },
        ],
    )
    evm_id = ev_m["event"]["showAndSellId"]
    enc_em = quote(evm_id, safe="")
    # Allocate product with no BAL# row, then cancel after signup + orphaned signup + cancelled signup + unchanged scout.
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_em}/allocations",
            body={"expectedVersion": 1, "allocations": [{"productId": CHOC, "allocatedQty": 0}]},
        )[0]
        == 200
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_em}/slots/SLOT%23x1/signups", body={"profileId": CHARLIE_PID})[0]
        == 201
    )
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SIGNUP#{evm_id}#SLOT#x2#{DEVON_PID}",
            "showAndSellId": evm_id,
            "slotId": "SLOT#x2",
            "scoutProfileId": DEVON_PID,
            "status": "CANCELLED",
            "actualMinutes": 0,
            "version": 1,
        }
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_em}/slots",
            body={
                "expectedVersion": 3,
                "slots": [
                    {
                        "slotId": "SLOT#x1",
                        "label": "X1",
                        "startAt": "2026-10-12T15:00:00Z",
                        "endAt": "2026-10-12T16:00:00Z",
                        "capacity": 2,
                    },
                    {
                        "slotId": "SLOT#x2",
                        "label": "X2",
                        "startAt": "2026-10-12T17:15:00Z",
                        "endAt": "2026-10-12T18:15:00Z",
                        "capacity": 2,
                    },
                ],
            },
        )[0]
        == 200
    )
    assert (
        _call("PATCH", f"/api/v1/show-and-sells/{enc_em}", body={"expectedVersion": 4, "weOweEnabled": False})[0] == 200
    )
    assert _call("GET", f"/api/v1/show-and-sells/{enc_em}")[0] == 200
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"SIGNUP#{evm_id}#SLOT#orphan#{EMERY_PID}",
            "showAndSellId": evm_id,
            "slotId": "SLOT#orphan",
            "scoutProfileId": EMERY_PID,
            "status": "ACTIVE",
            "actualMinutes": 0,
            "version": 1,
        }
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_em}/cancel", body={"expectedVersion": 5, "reason": "Zero alloc"})[0]
        == 200
    )

    # Void sale whose linked We Owe was already closed via sale correction (fulfilledQty == 0).
    _set_clock(monkeypatch, "2026-10-13T16:00:00Z")
    _seed_stock(UC_1, CHOC, 2)
    _, ev_v = _create_event(start="2026-10-13T15:00:00Z", end="2026-10-13T18:00:00Z", we_owe=True, products=[CHOC])
    enc_ev = quote(ev_v["event"]["showAndSellId"], safe="")
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_ev}/allocations",
            body={"expectedVersion": 1, "allocations": [{"productId": CHOC, "allocatedQty": 2}]},
        )[0]
        == 200
    )
    _, s_v = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_ev}/sales",
        body={
            "expectedVersion": 2,
            "saleAt": "2026-10-13T16:00:00Z",
            "paymentMethod": "Cash",
            "buyerName": "Bo",
            "items": [{"productId": CHOC, "immediateQty": 0, "weOweQty": 1}],
        },
    )
    wid_v = s_v["createdWeOwe"][0]["weOweId"]
    uow_close_v = TransactUnitOfWork()
    sales_ops.reconcile_we_owe_line(
        uow_close_v,
        UC_1,
        ev_v["event"]["showAndSellId"],
        s_v["sale"]["saleId"],
        ledger.get_ledger_item(UC_1, wid_v),
        0,
        buyer_name="Bo",
        req=_req("PUT", "/"),
        reason="Close We Owe without voiding sale",
        now=common.now_iso(),
    )
    uow_close_v.commit()
    assert _ledger().get_item(Key={"pk": UC_1, "sk": wid_v})["Item"]["status"] == "CLOSED"
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_ev}/sales/{quote(s_v['sale']['saleId'], safe='')}/void",
            body={"expectedVersion": 3, "reason": "Done"},
        )[0]
        == 200
    )
    # Active sale metrics in list_show_and_sells.
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_ev}/sales",
            body={
                "expectedVersion": 4,
                "saleAt": "2026-10-13T16:00:00Z",
                "paymentMethod": "Cash",
                "items": [{"productId": CHOC, "immediateQty": 1, "weOweQty": 0}],
            },
        )[0]
        == 201
    )
    listed = _call("GET", f"/api/v1/show-and-sells/unit-campaigns/{ENC_UC1}")[1]
    assert any(e["saleCount"] == 1 for e in listed["events"])
    # Stale campaign GSI row missing from base table -> 404 on opportunities.
    orig_get_item = rest_show_and_sell.tables.campaigns.get_item
    monkeypatch.setattr(rest_show_and_sell.tables.campaigns, "get_item", lambda **_kw: {})
    assert (
        _call("GET", f"/api/v1/show-and-sells/campaigns/{quote(AVERY_CID, safe='')}/opportunities", sub=AVERY_SUB)[0]
        == 404
    )
    monkeypatch.setattr(rest_show_and_sell.tables.campaigns, "get_item", orig_get_item)


def _req(
    method: str,
    path: str,
    *,
    sub: str = ADMIN_SUB,
    path_params: dict[str, str] | None = None,
    body: Any = None,
) -> HttpRequest:
    return HttpRequest(
        method=method,
        path=path,
        raw_path=path,
        path_params=path_params or {},
        query_params={},
        headers={"content-type": "application/json", "x-requested-with": "fetch"},
        json_body=body,
        body_raw="" if body is None else json.dumps(body),
        claims={"sub": sub, "token_use": "id", "mfa": False},
        caller_sub=sub,
        caller_account_id=f"ACCOUNT#{sub}",
        is_admin=False,
        has_mfa=False,
        is_htmx=False,
        request_id="req-test",
    )


def test_p5_r2_sec_func_prin_perf_regressions(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.handlers import show_sell_signups_ops as signups_ops

    _seed_base()
    _seed_stock(UC_1, BUTTER, 10)
    _seed_stock(UC_1, CARAMEL, 5)
    _seed_stock(UC_1, CHOC, 10)
    _set_clock(monkeypatch, "2026-10-10T10:00:00Z")

    # ARCH-2: verified_uc / verified_context / verified_campaign + sections param.
    meta, uc = common.require_uc_admin(f"ACCOUNT#{ADMIN_SUB}", UC_1)
    assert events_ops.list_show_and_sells(_req("GET", "/"), verified_uc=(meta, uc)).status_code == 200
    assert sales_ops.list_we_owe(_req("GET", "/"), verified_uc=(meta, uc)).status_code == 200
    cid, camp = signups_ops._load_campaign_by_id(AVERY_CID)
    assert (
        signups_ops.list_campaign_opportunities(
            _req("GET", "/", sub=AVERY_SUB), verified_campaign=(cid, camp)
        ).status_code
        == 200
    )

    # Create event A (for FUNC-1 auto-reduce, FUNC-3, PRIN-1, SEC-1, SEC-2, PERF-1/2).
    st, ev_a = _create_event(
        start="2026-10-10T15:00:00Z",
        end="2026-10-10T18:00:00Z",
        products=[CARAMEL, BUTTER],
        we_owe=False,
        slots=[
            {
                "slotId": "SLOT#a1",
                "label": "A1",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:30:00Z",
                "capacity": 5,
            },
        ],
    )
    assert st == 201
    eid_a = ev_a["event"]["showAndSellId"]
    enc_a = quote(eid_a, safe="")
    _, ev_b = _create_event(
        start="2026-10-10T19:00:00Z",
        end="2026-10-10T21:00:00Z",
        products=[CARAMEL, BUTTER],
        we_owe=False,
        slots=[
            {
                "slotId": "SLOT#b1",
                "label": "B1",
                "startAt": "2026-10-10T19:00:00Z",
                "endAt": "2026-10-10T20:00:00Z",
                "capacity": 5,
            },
        ],
    )
    eid_b = ev_b["event"]["showAndSellId"]
    enc_b = quote(eid_b, safe="")

    # ARCH-2 + PERF-3: verified_context and narrow sections skip unused partitions.
    ev_ctx = common.load_event_for_admin(f"ACCOUNT#{ADMIN_SUB}", eid_a)
    slots_only = json.loads(
        events_ops.get_show_and_sell(
            _req("GET", "/", path_params={"showAndSellId": eid_a}),
            verified_context=ev_ctx,
            sections=frozenset({"slots"}),
        ).body
    )
    assert slots_only["sales"] == [] and slots_only["allocations"] == []
    sales_only = json.loads(
        events_ops.get_show_and_sell(
            _req("GET", "/", path_params={"showAndSellId": eid_a}),
            verified_context=ev_ctx,
            sections=frozenset({"sales"}),
        ).body
    )
    assert sales_only["signups"] == []

    # SEC-5: pointer binding mismatch returns uniform 404.
    orig_item = _ledger().get_item(Key={"pk": UC_1, "sk": eid_a})["Item"]
    _ledger().put_item(Item={**orig_item, "unitId": UNIT_2})
    assert _call("GET", f"/api/v1/show-and-sells/{enc_a}")[0] == 404
    _ledger().put_item(Item=orig_item)

    # SEC-1: participant_only=True, expected_uc_pk mismatch, pre-lookup syntax, REMOVED member 403 on cancel, no-guard cancel.
    with pytest.raises(AppError) as bad_uc_exc:
        signups_ops.create_slot_signup(
            _req(
                "POST",
                "/",
                sub=ADMIN_SUB,
                path_params={"showAndSellId": eid_a, "slotId": "SLOT#a1"},
                body={"profileId": AVERY_PID},
            ),
            participant_only=True,
            expected_uc_pk=UC_2,
        )
    assert bad_uc_exc.value.error_code == ErrorCode.NOT_FOUND
    with pytest.raises(AppError) as bad_cancel_uc:
        signups_ops.cancel_slot_signup(
            _req(
                "DELETE",
                "/",
                sub=ADMIN_SUB,
                path_params={"showAndSellId": eid_a, "slotId": "SLOT#a1", "profileId": AVERY_PID},
            ),
            participant_only=True,
            expected_uc_pk=UC_2,
        )
    assert bad_cancel_uc.value.error_code == ErrorCode.NOT_FOUND

    # Sign up Avery (creates GUARD), sign up Charlie, remove Charlie's membership -> cancel blocked with 403.
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_a}/slots/SLOT%23a1/signups",
            sub=AVERY_SUB,
            body={"profileId": AVERY_PID, "idempotencyKey": "su-scope-1"},
        )[0]
        == 201
    )
    # PRIN-1: idempotencyKey reused on distinct event raises 422 IDEMPOTENCY_CONFLICT.
    st_reuse, reuse_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_b}/slots/SLOT%23b1/signups",
        sub=AVERY_SUB,
        body={"profileId": AVERY_PID, "idempotencyKey": "su-scope-1"},
    )
    assert st_reuse == 400 and reuse_body["error"]["details"]["subcode"] == "IDEMPOTENCY_CONFLICT"
    # Delete Avery's GUARD row and cancel to exercise no-guard path cleanly, re-signup, then cancel WITH guard.
    _ledger().delete_item(Key={"pk": f"SCOUT_COMMIT#{AVERY_PID}", "sk": "GUARD"})
    assert (
        _call(
            "DELETE",
            f"/api/v1/show-and-sells/{enc_a}/slots/SLOT%23a1/signups/{quote(AVERY_PID, safe='')}",
            sub=AVERY_SUB,
        )[0]
        == 200
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_a}/slots/SLOT%23a1/signups",
            sub=AVERY_SUB,
            body={"profileId": AVERY_PID},
        )[0]
        == 201
    )
    uow_bg = TransactUnitOfWork()
    guard_bg = ledger.get_ledger_item(ledger.scout_commit_pk(AVERY_PID), "GUARD")
    common.append_scout_guard_bump(uow_bg, AVERY_PID, guard_bg, common.now_iso())
    assert uow_bg.item_count == 1
    # Inactive signup row in _my_signups_by_event is filtered out.
    assert (
        _call("GET", f"/api/v1/show-and-sells/campaigns/{quote(AVERY_CID, safe='')}/opportunities", sub=AVERY_SUB)[0]
        == 200
    )
    _ledger().update_item(
        Key={"pk": UC_1, "sk": f"SIGNUP#{eid_a}#SLOT#a1#{AVERY_PID}"},
        UpdateExpression="SET #s = :c",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":c": "CANCELLED"},
    )
    assert signups_ops._my_signups_by_event(UC_1, AVERY_PID) == {}
    _ledger().update_item(
        Key={"pk": UC_1, "sk": f"SIGNUP#{eid_a}#SLOT#a1#{AVERY_PID}"},
        UpdateExpression="SET #s = :a",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":a": "ACTIVE"},
    )

    # SEC-2: cross-unit overlap omits conflictEventId.
    _, ev_u2 = _create_event(
        uc_enc=ENC_UC2, sub=OTHER_ADMIN_SUB, start="2026-10-10T15:30:00Z", end="2026-10-10T17:00:00Z"
    )
    st_xo, xo_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{quote(ev_u2['event']['showAndSellId'], safe='')}/slots/SLOT%23s1/signups",
        sub=OTHER_ADMIN_SUB,
        body={"profileId": AVERY_PID},
    )
    assert st_xo == 409 and "conflictEventId" not in xo_body["error"]["details"]

    # SEC-1: REMOVED member gets 403 on cancel.
    _seed_member(UC_1, UNIT_1, DEVON_PID, DEVON_CID, DEVON_SUB, "Devon", status="REMOVED")
    assert (
        _call(
            "DELETE",
            f"/api/v1/show-and-sells/{enc_a}/slots/SLOT%23a1/signups/{quote(DEVON_PID, safe='')}",
            sub=DEVON_SUB,
        )[0]
        == 403
    )

    # Allocate 3 Caramel on BOTH ev_a and ev_b (sequential).
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_a}/allocations",
            body={"expectedVersion": 4, "allocations": [{"productId": CARAMEL, "allocatedQty": 3}]},
        )[0]
        == 200
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_b}/allocations",
            body={"expectedVersion": 1, "allocations": [{"productId": CARAMEL, "allocatedQty": 3}]},
        )[0]
        == 200
    )
    # FUNC-3: cannot remove allocated product in PATCH.
    st_rm, rm_body = _call(
        "PATCH", f"/api/v1/show-and-sells/{enc_a}", body={"expectedVersion": 5, "productIds": [BUTTER]}
    )
    assert st_rm == 409 and rm_body["error"]["details"]["subcode"] == "PRODUCT_IN_USE"
    # Removing an UNUSED product succeeds; keeping same productIds is a no-op.
    assert (
        _call("PATCH", f"/api/v1/show-and-sells/{enc_a}", body={"expectedVersion": 5, "productIds": [CARAMEL]})[0]
        == 200
    )
    assert (
        _call("PATCH", f"/api/v1/show-and-sells/{enc_a}", body={"expectedVersion": 6, "productIds": [CARAMEL]})[0]
        == 200
    )
    # Restore ev_a version expectation for subsequent calls below.
    _ledger().update_item(
        Key={"pk": UC_1, "sk": eid_a},
        UpdateExpression="SET version = :v",
        ExpressionAttributeValues={":v": 6},
    )
    # Phase 9: allocating a catalog product not yet in event["productIds"] auto-unions it into productIds.
    st_union, body_union = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_a}/allocations",
        body={"expectedVersion": 6, "allocations": [{"productId": CHOC, "allocatedQty": 0}]},
    )
    assert st_union == 200 and CHOC in body_union["event"]["productIds"]

    # FUNC-1: ev_a sells 2, returns 0 (variance -1 -> sellable 3 -> 2), auto-reduces ev_b from 3 to 2.
    _set_clock(monkeypatch, "2026-10-10T16:00:00Z")
    st_sa, sa = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_a}/sales",
        body={
            "expectedVersion": 7,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "items": [{"productId": CARAMEL, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert st_sa == 201
    # Test zero-variance auto-reduce guard check when balance is untouched and auto-reduce fires.
    assert _call("PUT", f"/api/v1/show-and-sells/{enc_a}/slots/SLOT%23a1/work", body={"actualMinutes": 0})[0] == 404
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_a}/slots/SLOT%23a1/signups/{quote(AVERY_PID, safe='')}/work",
            body={"actualMinutes": 60},
        )[0]
        == 200
    )
    # SEC-3: _parse_returns_map rejects invalid entries/duplicates/out-of-event products.
    for bad_ret in (
        {"": 1},
        {CHOC: 1},
        ["not-a-dict"],
        [{"productId": CARAMEL, "actualReturnQty": 0}, {"productId": CARAMEL, "actualReturnQty": 0}],
        [{"productId": "PROD#a#b", "actualReturnQty": 0}],
    ):
        with pytest.raises(AppError) as r_exc:
            finalize_ops._parse_returns_map(bad_ret, allowed_product_ids={CARAMEL})
        assert r_exc.value.error_code == ErrorCode.INVALID_INPUT

    # SEC-6: rounding draft validation rejects non-mapping and >200 entries.
    with pytest.raises(AppError):
        finalize_ops._parse_rounding_map("bad", "rounding")
    with pytest.raises(AppError):
        finalize_ops._parse_rounding_map({f"PROFILE#p{i}": 0 for i in range(201)}, "rounding")

    # PERF-2: finalizing ev_a with variance reason auto-reduces later ev_b remainingQty (3 -> 2).
    uow_zero = TransactUnitOfWork()
    finalize_ops._put_credit_summary(
        uow_zero, UC_1, eid_a, "FINAL#1", AVERY_PID, AVERY_CID, 0, 0, None, common.now_iso()
    )
    assert uow_zero.item_count == 0
    _set_clock(monkeypatch, "2026-10-10T18:30:00Z")
    fin_a_body = {
        "expectedVersion": 8,
        "returnLines": [{"productId": CARAMEL, "actualReturnQty": 0, "varianceReason": "Damaged in cooler"}],
        "actualCashCents": 6000,
        "idempotencyKey": "fin-a-1",
    }
    st_fa, fa = _call("POST", f"/api/v1/show-and-sells/{enc_a}/finalize", body=fin_a_body)
    assert st_fa == 200, fa
    # Confirm compact IDEM# replay hydrates full finalization.
    idem_item = _ledger().get_item(
        Key={"pk": f"IDEM#ACCOUNT#{ADMIN_SUB}#finalizeShowAndSell#{UC_1}#fin-a-1", "sk": "IDEM"}
    )["Item"]
    assert "finalization" not in idem_item["resultPayload"]
    st_fa_r, fa_r = _call("POST", f"/api/v1/show-and-sells/{enc_a}/finalize", body=fin_a_body)
    assert st_fa_r == 200 and fa_r["finalization"]["finalizationId"] == fa["finalization"]["finalizationId"]
    ev_b_alloc = _ledger().get_item(Key={"pk": UC_1, "sk": f"ALLOC#{CARAMEL}#{eid_b}"})["Item"]
    assert ev_b_alloc["allocatedQty"] == 3 and ev_b_alloc["remainingQty"] == 2 and ev_b_alloc["releasedQty"] == 1
    # Sell reduced allocation (2) on ev_b and return expected (allocated 3 - sold 2 = 1) -> balance_delta == 0.
    _set_clock(monkeypatch, "2026-10-10T19:30:00Z")
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_b}/sales",
            body={
                "expectedVersion": 2,
                "saleAt": "2026-10-10T19:30:00Z",
                "paymentMethod": "Cash",
                "items": [{"productId": CARAMEL, "immediateQty": 2, "weOweQty": 0}],
            },
        )[0]
        == 201
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_b}/slots/SLOT%23b1/signups",
            body={"profileId": AVERY_PID},
        )[0]
        == 201
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_b}/slots/SLOT%23b1/signups/{quote(AVERY_PID, safe='')}/work",
            body={"actualMinutes": 60},
        )[0]
        == 200
    )
    _set_clock(monkeypatch, "2026-10-10T21:30:00Z")
    st_fb, fb = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_b}/finalize",
        body={"expectedVersion": 4, "returnsByProductId": {CARAMEL: 1}, "actualCashCents": 6000},
    )
    assert st_fb == 200, fb
    assert fb["finalization"]["returnLines"][0]["balanceDelta"] == 0

    # Zero-variance auto-reduce guard test (ARCH-6).
    bal_item = _ledger().get_item(Key={"pk": UC_1, "sk": f"BAL#{BUTTER}"})["Item"]
    uow_g = TransactUnitOfWork()
    finalize_ops._guard_auto_reduce_balance(
        uow_g,
        UC_1,
        BUTTER,
        bal_item,
        None,
        common.ledger.balance_from_item(BUTTER, bal_item),
        balance_mutated=False,
        now=common.now_iso(),
    )
    uow_g.commit()
    uow_g2 = TransactUnitOfWork()
    finalize_ops._guard_auto_reduce_balance(
        uow_g2,
        UC_1,
        BUTTER,
        None,
        None,
        common.ledger.balance_from_item(BUTTER, None),
        balance_mutated=True,
        now=common.now_iso(),
    )

    # FUNC-2: REOPENED sales with weOweEnabled == False enforce allocatedQty cap (3 alloc - 2 sold = 1 remaining).
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_b}/reopen", body={"expectedVersion": 5, "reason": "Test cap"})[0]
        == 200
    )
    st_cap, cap_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_b}/sales",
        body={
            "expectedVersion": 6,
            "saleAt": "2026-10-10T19:30:00Z",
            "paymentMethod": "Cash",
            "items": [{"productId": CARAMEL, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert st_cap == 409 and cap_body["error"]["details"]["subcode"] == "EXCEEDS_REMAINING_ALLOCATION"

    # PRIN-1: STALE_SALE_REVISION & invalid expectedRevision + conditional-write race + WE_OWE_VERSION_STALE.
    _, ev_c = _create_event(
        start="2026-10-10T19:00:00Z", end="2026-10-10T22:00:00Z", we_owe=True, products=[BUTTER, CHOC]
    )
    eid_c = ev_c["event"]["showAndSellId"]
    enc_c = quote(eid_c, safe="")
    _, sc = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_c}/sales",
        body={
            "expectedVersion": 1,
            "saleAt": "2026-10-10T19:30:00Z",
            "paymentMethod": "Cash",
            "buyerName": "Sam",
            "buyerPhone": "555-111-2222",
            "buyerEmail": "sam@example.com",
            "items": [{"productId": BUTTER, "immediateQty": 0, "weOweQty": 2}],
        },
    )
    sid_c = sc["sale"]["saleId"]
    enc_sc = quote(sid_c, safe="")
    wid_c = sc["createdWeOwe"][0]["weOweId"]
    enc_wc = quote(wid_c, safe="")
    # Stale We Owe version emits WE_OWE_VERSION_STALE.
    st_ws, ws_body = _call(
        "POST", f"/api/v1/show-and-sells/we-owe/{enc_wc}/reserve", body={"expectedVersion": 99, "quantity": 1}
    )
    assert st_ws == 409 and ws_body["error"]["details"]["subcode"] == "WE_OWE_VERSION_STALE"
    # Invalid expectedRevision -> 400; wrong expectedRevision -> 409 STALE_SALE_REVISION.
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_c}/sales/{enc_sc}",
            body={
                "expectedVersion": 2,
                "expectedRevision": 0,
                "reason": "Revision check",
                "saleAt": "2026-10-10T19:30:00Z",
                "paymentMethod": "Cash",
                "buyerName": "Sam",
                "items": [{"productId": BUTTER, "immediateQty": 0, "weOweQty": 2}],
            },
        )[0]
        == 400
    )
    st_sr, sr_body = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_c}/sales/{enc_sc}",
        body={
            "expectedVersion": 2,
            "expectedRevision": 99,
            "reason": "Stale revision check",
            "saleAt": "2026-10-10T19:30:00Z",
            "paymentMethod": "Cash",
            "buyerName": "Sam",
            "items": [{"productId": BUTTER, "immediateQty": 0, "weOweQty": 2}],
        },
    )
    assert st_sr == 409 and sr_body["error"]["details"]["subcode"] == "STALE_SALE_REVISION"
    # FUNC-3: cannot change productId on lineItemId linked to WE_OWE#.
    lid_c = sc["sale"]["lineItems"][0]["lineItemId"]
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_c}/sales/{enc_sc}",
            body={
                "expectedVersion": 2,
                "expectedRevision": 1,
                "reason": "Product change check",
                "saleAt": "2026-10-10T19:30:00Z",
                "paymentMethod": "Cash",
                "buyerName": "Sam",
                "items": [{"lineItemId": lid_c, "productId": CHOC, "immediateQty": 0, "weOweQty": 2}],
            },
        )[0]
        == 400
    )
    # FUNC-3: updating buyerPhone and buyerEmail syncs them; clearing them REMOVEs them from WE_OWE#.
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_c}/sales/{enc_sc}",
            body={
                "expectedVersion": 2,
                "expectedRevision": 1,
                "reason": "Sync contact",
                "saleAt": "2026-10-10T19:30:00Z",
                "paymentMethod": "Cash",
                "buyerName": "Sam",
                "buyerPhone": "555-222-3333",
                "buyerEmail": "sam2@example.com",
                "items": [{"lineItemId": lid_c, "productId": BUTTER, "immediateQty": 0, "weOweQty": 2}],
            },
        )[0]
        == 200
    )
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_c}/sales/{enc_sc}",
            body={
                "expectedVersion": 3,
                "expectedRevision": 2,
                "reason": "Clear contact",
                "saleAt": "2026-10-10T19:30:00Z",
                "paymentMethod": "Cash",
                "buyerName": "Sam",
                "items": [{"lineItemId": lid_c, "productId": BUTTER, "immediateQty": 0, "weOweQty": 2}],
            },
        )[0]
        == 200
    )
    ow_synced = _ledger().get_item(Key={"pk": UC_1, "sk": wid_c})["Item"]
    assert "buyerPhone" not in ow_synced and "buyerEmail" not in ow_synced
    # Cover _reconcile_one_ow_entry match branch + _reconcile_reopened_ow existing key branch.
    assert (
        finalize_ops._reconcile_one_ow_entry(
            TransactUnitOfWork(),
            UC_1,
            eid_c,
            (sid_c, lid_c),
            ow_synced,
            {(sid_c, lid_c): ({"buyerName": "Sam", "buyerPhone": "555-111-2222"}, {"weOweQty": 2})},
            {sid_c},
            {sid_c: {"buyerName": "Sam"}},
            _req("POST", "/"),
            common.now_iso(),
        )
        == 0
    )
    assert (
        finalize_ops._reconcile_existing_ow(
            TransactUnitOfWork(),
            UC_1,
            eid_c,
            {(sid_c, lid_c): ow_synced},
            {(sid_c, lid_c): ({"buyerName": "Sam"}, {"weOweQty": 2})},
            {sid_c},
            {sid_c: {"buyerName": "Sam"}},
            _req("POST", "/"),
            common.now_iso(),
        )
        == {}
    )
    assert (
        finalize_ops._reconcile_reopened_ow(
            TransactUnitOfWork(),
            UNIT_1,
            UC_1,
            eid_c,
            [{"saleId": sid_c, "buyerName": "Sam", "lineItems": [{"lineItemId": lid_c, "weOweQty": 2}]}],
            _req("POST", "/"),
            common.now_iso(),
        )
        == {}
    )
    # Sale correction reconciliation closes an unfulfilled We Owe row atomically in a UoW.
    uow_wc = TransactUnitOfWork()
    rel_wc = sales_ops.reconcile_we_owe_line(
        uow_wc,
        UC_1,
        eid_c,
        sid_c,
        ow_synced,
        0,
        buyer_name="Sam",
        req=_req("PUT", "/"),
        reason="Correction close",
        now=common.now_iso(),
    )
    assert rel_wc == 0 and uow_wc.item_count == 1
    # FUNC-6: voided CLOSED WE_OWE# skipped on re-finalize; also cover _commit_sale_tx STALE_SALE_REVISION race.
    assert finalize_ops._is_voided_closed_ow({"status": "CLOSED", "fulfilledQty": 0}) is True
    assert (
        finalize_ops._reconcile_one_ow_entry(
            TransactUnitOfWork(),
            UC_1,
            eid_c,
            (sid_c, lid_c),
            {"status": "CLOSED", "fulfilledQty": 0},
            {},
            set(),
            {},
            _req("POST", "/"),
            common.now_iso(),
        )
        == 0
    )
    assert (
        finalize_ops._reconcile_one_ow_entry(
            TransactUnitOfWork(),
            UC_1,
            eid_c,
            (sid_c, lid_c),
            ow_synced,
            {},
            set(),
            {},
            _req("POST", "/"),
            common.now_iso(),
        )
        == 0
    )
    assert (
        finalize_ops._campaign_ids_for_reopen(UC_1, eid_c, {"credits": [{"profileId": "PROFILE#x", "campaignId": ""}]})
        == []
    )

    # Re-raise non-stale conflict + map stale conflict in _commit_sale_tx.
    def _boom_stale(*_a: Any, **_kw: Any) -> Any:
        raise AppError(ErrorCode.CONFLICT, "boom")

    op_stub = common.EventOp(meta, uc, ev_c["event"], UC_1, eid_c, {}, 2, "ACTIVE", (None, None), None)
    monkeypatch.setattr(common, "commit_tx", _boom_stale)
    with pytest.raises(AppError) as stale_exc:
        sales_ops._commit_sale_tx(
            TransactUnitOfWork(), _req("PUT", "/"), "updateSale", op_stub, sid_c, 99, {}, (None, None)
        )
    assert stale_exc.value.details["subcode"] == "STALE_SALE_REVISION"
    with pytest.raises(AppError) as passthrough_exc:
        sales_ops._commit_sale_tx(
            TransactUnitOfWork(), _req("PUT", "/"), "updateSale", op_stub, sid_c, 3, {}, (None, None)
        )
    assert passthrough_exc.value.message == "boom"


def test_p5_r3_sec1_read_share_non_member_uniform_404(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _set_clock(monkeypatch, "2026-10-10T10:00:00Z")
    _, ev = _create_event(
        start="2026-10-10T15:00:00Z",
        end="2026-10-10T18:00:00Z",
        slots=[
            {
                "slotId": "SLOT#s1",
                "label": "S1",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:30:00Z",
                "capacity": 3,
            }
        ],
    )
    eid = ev["event"]["showAndSellId"]
    enc_e = quote(eid, safe="")
    missing_enc = quote("EVENT#00000000-0000-0000-0000-000000000000", safe="")

    # Seed a non-member profile owned by STRANGER_SUB with READ share granted to READER_SUB.
    non_member_pid = "PROFILE#non-member-sec1"
    reader_sub = "sec1-reader-sub"
    _profiles().put_item(
        Item={"ownerAccountId": f"ACCOUNT#{STRANGER_SUB}", "profileId": non_member_pid, "sellerName": "NM"}
    )
    _shares().put_item(
        Item={
            "profileId": non_member_pid,
            "targetAccountId": f"ACCOUNT#{reader_sub}",
            "ownerAccountId": f"ACCOUNT#{STRANGER_SUB}",
            "permissions": ["READ"],
        }
    )
    # READ share on non-member returns identical 404 for existing cross-unit event and nonexistent event.
    st_exist, body_exist = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#s1', safe='')}/signups",
        sub=reader_sub,
        body={"profileId": non_member_pid},
    )
    st_miss, body_miss = _call(
        "POST",
        f"/api/v1/show-and-sells/{missing_enc}/slots/{quote('SLOT#s1', safe='')}/signups",
        sub=reader_sub,
        body={"profileId": non_member_pid},
    )
    assert st_exist == 404 and body_exist["message"] == "Show & Sell event not found"
    assert st_miss == 404 and body_miss["message"] == "Show & Sell event not found"

    # READ share on actual member profile returns 403.
    _shares().put_item(
        Item={
            "profileId": AVERY_PID,
            "targetAccountId": f"ACCOUNT#{reader_sub}",
            "ownerAccountId": f"ACCOUNT#{AVERY_SUB}",
            "permissions": ["READ"],
        }
    )
    st_mem, body_mem = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#s1', safe='')}/signups",
        sub=reader_sub,
        body={"profileId": AVERY_PID},
    )
    assert st_mem == 403 and body_mem["errorCode"] == "FORBIDDEN"

    # Caller with NONE access on the profile returns uniform 404.
    st_none, body_none = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#s1', safe='')}/signups",
        sub="nobody-sec1",
        body={"profileId": non_member_pid},
    )
    assert st_none == 404 and body_none["message"] == "Show & Sell event not found"


def test_p5_r3_func1_cancel_and_slot_shift_atomic_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.storage import uow as uow_mod

    _seed_base()
    _set_clock(monkeypatch, "2026-10-10T10:00:00Z")
    scout_profile_ids = [f"PROFILE#mb-{i}" for i in range(5)]
    for i, pid in enumerate(scout_profile_ids):
        _seed_member(UC_1, UNIT_1, pid, f"CAMPAIGN#mb-{i}", f"mb-owner-{i}", f"MB Scout {i}")

    # --- cancel_show_and_sell single atomic transaction: failure leaves zero side effects, retry succeeds ---
    _, ev_c = _create_event(
        start="2026-10-10T15:00:00Z",
        end="2026-10-10T19:00:00Z",
        slots=[
            {
                "slotId": "SLOT#c1",
                "label": "C1",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": 10,
            }
        ],
    )
    eid_c = ev_c["event"]["showAndSellId"]
    enc_c = quote(eid_c, safe="")
    for pid in scout_profile_ids:
        assert (
            _call(
                "POST",
                f"/api/v1/show-and-sells/{enc_c}/slots/{quote('SLOT#c1', safe='')}/signups",
                body={"profileId": pid},
            )[0]
            == 201
        )

    orig_commit = uow_mod.TransactUnitOfWork.commit
    fail_state = {"calls": 0, "fail_on": 1}

    def failing_commit(self: uow_mod.TransactUnitOfWork, *args: Any, **kwargs: Any) -> Any:
        fail_state["calls"] += 1
        if fail_state["calls"] == fail_state["fail_on"]:
            raise AppError(ErrorCode.CONFLICT, "Injected atomic failure", details={"subcode": "INJECTED"})
        return orig_commit(self, *args, **kwargs)

    monkeypatch.setattr(uow_mod.TransactUnitOfWork, "commit", failing_commit)
    st_fail, body_fail = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_c}/cancel",
        body={"expectedVersion": 6, "reason": "Rainout", "idempotencyKey": "mb-cancel-1"},
    )
    assert st_fail == 409 and body_fail["error"]["details"]["subcode"] == "INJECTED"
    # Single transaction aborts completely: EVENT# SCHEDULED, signups ACTIVE, COMMIT# rows intact, IDEM# absent.
    ev_row = _ledger().get_item(Key={"pk": UC_1, "sk": eid_c})["Item"]
    assert ev_row["status"] == "SCHEDULED" and int(ev_row["version"]) == 6
    idem_pk = f"IDEM#ACCOUNT#{ADMIN_SUB}#cancelShowAndSell#{UC_1}#mb-cancel-1"
    assert "Item" not in _ledger().get_item(Key={"pk": idem_pk, "sk": "IDEM"})
    for pid in scout_profile_ids:
        assert (
            _ledger().get_item(
                Key={
                    "pk": ledger.scout_commit_pk(pid),
                    "sk": ledger.scout_commit_sk("2026-10-10T15:00:00Z", eid_c, "SLOT#c1"),
                }
            )["Item"]["status"]
            == "ACTIVE"
        )

    # Retry commits the entire cascade atomically and physically deletes all COMMIT# rows.
    fail_state["fail_on"] = -1
    st_ok, res_ok = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_c}/cancel",
        body={"expectedVersion": 6, "reason": "Rainout", "idempotencyKey": "mb-cancel-1"},
    )
    assert st_ok == 200 and res_ok["event"]["status"] == "CANCELLED" and res_ok["deletedCommits"] == 5
    assert "Item" in _ledger().get_item(Key={"pk": idem_pk, "sk": "IDEM"})
    remaining_active = [
        r
        for r in _ledger().query(KeyConditionExpression=Key("pk").eq(UC_1) & Key("sk").begins_with(f"SIGNUP#{eid_c}#"))[
            "Items"
        ]
        if r.get("status") == "ACTIVE"
    ]
    assert remaining_active == []
    for pid in scout_profile_ids:
        assert "Item" not in _ledger().get_item(
            Key={
                "pk": ledger.scout_commit_pk(pid),
                "sk": ledger.scout_commit_sk("2026-10-10T15:00:00Z", eid_c, "SLOT#c1"),
            }
        )

    # --- update_show_and_sell_slots single atomic transaction: overlap guard + rollback + retry ---
    monkeypatch.setattr(uow_mod.TransactUnitOfWork, "commit", orig_commit)
    _, ev_s = _create_event(
        start="2026-10-12T15:00:00Z",
        end="2026-10-12T20:00:00Z",
        slots=[
            {
                "slotId": "SLOT#m1",
                "label": "M1",
                "startAt": "2026-10-12T15:00:00Z",
                "endAt": "2026-10-12T16:00:00Z",
                "capacity": 10,
            }
        ],
    )
    eid_s = ev_s["event"]["showAndSellId"]
    enc_s = quote(eid_s, safe="")
    for pid in scout_profile_ids[:4]:
        assert (
            _call(
                "POST",
                f"/api/v1/show-and-sells/{enc_s}/slots/{quote('SLOT#m1', safe='')}/signups",
                body={"profileId": pid},
            )[0]
            == 201
        )
    # Place an external active COMMIT# on the last scout at the target time -> overlap MUST abort BEFORE any batch commits.
    ext_pid = scout_profile_ids[3]
    ext_sk = ledger.scout_commit_sk("2026-10-12T17:00:00Z", "EVENT#ext-ov", "SLOT#ext")
    _ledger().put_item(
        Item={
            "pk": ledger.scout_commit_pk(ext_pid),
            "sk": ext_sk,
            "scoutProfileId": ext_pid,
            "unitId": UNIT_1,
            "unitCampaignId": UC_1,
            "showAndSellId": "EVENT#ext-ov",
            "slotId": "SLOT#ext",
            "startAt": "2026-10-12T17:00:00Z",
            "endAt": "2026-10-12T18:00:00Z",
            "status": "ACTIVE",
        }
    )
    st_ov, body_ov = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_s}/slots",
        body={
            "expectedVersion": 5,
            "slots": [
                {
                    "slotId": "SLOT#m1",
                    "label": "M1",
                    "startAt": "2026-10-12T17:00:00Z",
                    "endAt": "2026-10-12T18:00:00Z",
                    "capacity": 10,
                }
            ],
        },
    )
    assert st_ov == 409 and body_ov["error"]["details"]["subcode"] == "SCOUT_SCHEDULE_CONFLICT"
    # Verify scout 0's commit was NOT shifted before overlap detection aborted.
    s0_old_sk = ledger.scout_commit_sk("2026-10-12T15:00:00Z", eid_s, "SLOT#m1")
    assert (
        _ledger().get_item(Key={"pk": ledger.scout_commit_pk(scout_profile_ids[0]), "sk": s0_old_sk})["Item"]["status"]
        == "ACTIVE"
    )

    # Remove external conflict; seed a stale extra commit on scout 1 to verify stale cleanup + skip of already-shifted.
    _ledger().delete_item(Key={"pk": ledger.scout_commit_pk(ext_pid), "sk": ext_sk})
    stale_sk = ledger.scout_commit_sk("2026-10-12T15:30:00Z", eid_s, "SLOT#m1")
    _ledger().put_item(
        Item={
            "pk": ledger.scout_commit_pk(scout_profile_ids[1]),
            "sk": stale_sk,
            "scoutProfileId": scout_profile_ids[1],
            "unitId": UNIT_1,
            "unitCampaignId": UC_1,
            "showAndSellId": eid_s,
            "slotId": "SLOT#m1",
            "startAt": "2026-10-12T15:30:00Z",
            "endAt": "2026-10-12T16:30:00Z",
            "status": "ACTIVE",
        }
    )
    # Fail on the single transaction commit -> neither COMMIT# shifts nor EVENT#.slots persist.
    fail_state.update({"calls": 0, "fail_on": 1})
    monkeypatch.setattr(uow_mod.TransactUnitOfWork, "commit", failing_commit)
    st_sf, _ = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_s}/slots",
        body={
            "expectedVersion": 5,
            "slots": [
                {
                    "slotId": "SLOT#m1",
                    "label": "M1",
                    "startAt": "2026-10-12T17:00:00Z",
                    "endAt": "2026-10-12T18:00:00Z",
                    "capacity": 10,
                }
            ],
        },
    )
    assert st_sf == 409
    assert _ledger().get_item(Key={"pk": UC_1, "sk": eid_s})["Item"]["slots"][0]["startAt"] == "2026-10-12T15:00:00Z"
    assert "Item" in _ledger().get_item(Key={"pk": ledger.scout_commit_pk(scout_profile_ids[0]), "sk": s0_old_sk})
    assert "Item" in _ledger().get_item(Key={"pk": ledger.scout_commit_pk(scout_profile_ids[1]), "sk": stale_sk})

    # Retry succeeds atomically: shifts active commits, deletes stale commit on scout 1, bumps EVENT#.slots.
    fail_state["fail_on"] = -1
    st_sr, res_sr = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_s}/slots",
        body={
            "expectedVersion": 5,
            "slots": [
                {
                    "slotId": "SLOT#m1",
                    "label": "M1",
                    "startAt": "2026-10-12T17:00:00Z",
                    "endAt": "2026-10-12T18:00:00Z",
                    "capacity": 10,
                }
            ],
        },
    )
    assert st_sr == 200 and res_sr["event"]["slots"][0]["startAt"] == "2026-10-12T17:00:00Z"
    assert "Item" not in _ledger().get_item(Key={"pk": ledger.scout_commit_pk(scout_profile_ids[1]), "sk": stale_sk})

    # Direct same-startAt endAt update branch + non-mutating no-op scout skip branch.
    st_end, _ = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_s}/slots",
        body={
            "expectedVersion": 6,
            "slots": [
                {
                    "slotId": "SLOT#m1",
                    "label": "M1",
                    "startAt": "2026-10-12T17:00:00Z",
                    "endAt": "2026-10-12T18:30:00Z",
                    "capacity": 10,
                }
            ],
        },
    )
    assert st_end == 200
    assert (
        events_ops._plan_slot_shift(
            [
                {
                    "status": "ACTIVE",
                    "showAndSellId": eid_s,
                    "slotId": "SLOT#m1",
                    "sk": ledger.scout_commit_sk("2026-10-12T17:00:00Z", eid_s, "SLOT#m1"),
                    "startAt": "2026-10-12T17:00:00Z",
                    "endAt": "2026-10-12T18:30:00Z",
                }
            ],
            eid_s,
            events_ops.ss.SlotSpec("SLOT#m1", "M1", "2026-10-12T17:00:00Z", "2026-10-12T18:30:00Z", 10),
        )
        is None
    )


def test_p5_r3_func2_we_owe_reopened_guard_and_race(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(UC_1, CARAMEL, 5)
    _set_clock(monkeypatch, "2026-10-10T17:00:00Z")
    _, ev = _create_event(
        start="2026-10-10T15:00:00Z",
        end="2026-10-10T18:00:00Z",
        we_owe=True,
        slots=[
            {
                "slotId": "SLOT#w1",
                "label": "W1",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": 2,
            }
        ],
    )
    eid = ev["event"]["showAndSellId"]
    enc_e = quote(eid, safe="")
    _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#w1', safe='')}/signups",
        body={"profileId": AVERY_PID},
    )
    _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#w1', safe='')}/signups/{quote(AVERY_PID, safe='')}/work",
        body={"actualMinutes": 60},
    )
    _, sale = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 2,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "buyerName": "Guard Buyer",
            "items": [{"productId": CARAMEL, "immediateQty": 0, "weOweQty": 2}],
        },
    )
    wid = sale["createdWeOwe"][0]["weOweId"]
    enc_w = quote(wid, safe="")
    _set_clock(monkeypatch, "2026-10-10T18:30:00Z")
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_e}/finalize", body={"expectedVersion": 3, "actualCashCents": 6000})[
            0
        ]
        == 200
    )
    assert (
        _call("POST", f"/api/v1/show-and-sells/{enc_e}/reopen", body={"expectedVersion": 4, "reason": "Check"})[0]
        == 200
    )

    for action, extra in (
        ("reserve", {}),
        ("release", {}),
        ("fulfill", {"source": "COUNCIL_DIRECT"}),
    ):
        st, body = _call(
            "POST",
            f"/api/v1/show-and-sells/we-owe/{enc_w}/{action}",
            body={"expectedVersion": 1, "quantity": 1, **extra},
        )
        assert st == 409 and body["error"]["details"]["subcode"] == "EVENT_REOPENED"

    # Concurrent race fallback: commit_tx raises WE_OWE_VERSION_STALE after EVENT# flips to REOPENED -> EVENT_REOPENED.
    def _stale_conflict(*_a: Any, **_kw: Any) -> Any:
        raise AppError(ErrorCode.CONFLICT, "stale", details={"subcode": "WE_OWE_VERSION_STALE"})

    monkeypatch.setattr(common, "commit_tx", _stale_conflict)
    with pytest.raises(AppError) as race_exc:
        sales_ops._commit_we_owe_tx(
            TransactUnitOfWork(), _req("POST", "/"), "reserveWeOwe", UC_1, eid, {}, {}, wid, (None, None)
        )
    assert race_exc.value.details["subcode"] == "EVENT_REOPENED"

    # When EVENT# is NOT reopened, original WE_OWE_VERSION_STALE re-raises unchanged.
    _ledger().update_item(
        Key={"pk": UC_1, "sk": eid},
        UpdateExpression="SET #st = :f",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":f": "FINALIZED"},
    )
    with pytest.raises(AppError) as passthrough_exc:
        sales_ops._commit_we_owe_tx(
            TransactUnitOfWork(), _req("POST", "/"), "reserveWeOwe", UC_1, eid, {}, {}, wid, (None, None)
        )
    assert passthrough_exc.value.details["subcode"] == "WE_OWE_VERSION_STALE"

    # Non-stale conflict re-raises directly without extra EVENT# check.
    def _other_conflict(*_a: Any, **_kw: Any) -> Any:
        raise AppError(ErrorCode.CONFLICT, "other", details={"subcode": "OTHER"})

    monkeypatch.setattr(common, "commit_tx", _other_conflict)
    with pytest.raises(AppError) as other_exc:
        sales_ops._commit_we_owe_tx(
            TransactUnitOfWork(), _req("POST", "/"), "reserveWeOwe", UC_1, eid, {}, {}, wid, (None, None)
        )
    assert other_exc.value.details["subcode"] == "OTHER"


def test_p5_r3_func3_func4_func5_sec2_sec3_arch4_perf1_out_of_event(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _seed_stock(UC_1, BUTTER, 10)
    _seed_stock(UC_1, CARAMEL, 10)
    _set_clock(monkeypatch, "2026-10-10T17:00:00Z")

    # SEC-2 / SEC-3 / FUNC-4: duplicate normalized keys, duplicate stripped return keys, magnitude bounds, rounding fallback.
    with pytest.raises(AppError):
        finalize_ops._parse_rounding_map({AVERY_PID: 1, f" {AVERY_PID} ": 0}, "roundingAssignments")
    with pytest.raises(AppError):
        finalize_ops._parse_rounding_map({AVERY_PID: 10**12 + 1}, "roundingDraftByProfileId")
    with pytest.raises(AppError):
        finalize_ops._parse_returns_map({BUTTER: 1, f" {BUTTER} ": 2}, allowed_product_ids={BUTTER})
    with pytest.raises(AppError):
        finalize_ops._validate_optional_cents_bound(10**12 + 1, "actualCashCents")
    with pytest.raises(AppError):
        finalize_ops._validate_optional_cents_bound(-(10**12 + 1), "manualCashAdjustmentCents")
    assert finalize_ops._resolve_rounding({}, {"roundingDraftByProfileId": {AVERY_PID: 1}}, {AVERY_PID}, 0) is None
    assert finalize_ops._resolve_rounding({}, {"roundingDraftByProfileId": {AVERY_PID: 1}}, {AVERY_PID}, 2) is None
    assert finalize_ops._resolve_rounding({}, {"roundingDraftByProfileId": {AVERY_PID: 2}}, {AVERY_PID}, 2) == {
        AVERY_PID: 2
    }
    assert finalize_ops._resolve_rounding({"roundingAssignments": {AVERY_PID: 1}}, {}, {AVERY_PID}, 1) == {AVERY_PID: 1}

    # FUNC-3: preserve_original=True on voided-while-REOPENED WE_OWE# + skip no-op WE_OWE# update.
    ow_orig = {
        "pk": UC_1,
        "sk": "WE_OWE#orig-1",
        "weOweId": "WE_OWE#orig-1",
        "productId": CARAMEL,
        "originalQty": 3,
        "fulfilledQty": 0,
        "cancelledQty": 0,
        "remainingQty": 3,
        "reservedQty": 0,
        "status": "OPEN",
        "buyerName": "Keep Me",
        "version": 1,
    }
    uow_noop = TransactUnitOfWork()
    finalize_ops._reconcile_one_ow_entry(
        uow_noop,
        UC_1,
        "EVENT#x",
        ("SALE#1", "l1"),
        ow_orig,
        {("SALE#1", "l1"): ({"buyerName": "Keep Me"}, {"weOweQty": 3})},
        {"SALE#1"},
        {"SALE#1": {"buyerName": "Keep Me"}},
        _req("POST", "/"),
        common.now_iso(),
    )
    assert uow_noop.item_count == 0
    uow_preserve = TransactUnitOfWork()
    finalize_ops._reconcile_one_ow_entry(
        uow_preserve,
        UC_1,
        "EVENT#x",
        ("SALE#1", "l1"),
        ow_orig,
        {},
        set(),
        {},
        _req("POST", "/"),
        common.now_iso(),
    )
    assert uow_preserve.item_count == 1
    assert uow_preserve._items[0]["Update"]["ExpressionAttributeValues"][":orig"]["N"] == "3"

    # FUNC-5: a recreated ALLOC# row on ACTIVE event seeds soldQty from active SALE# immediate quantities.
    _, ev = _create_event(
        start="2026-10-10T15:00:00Z",
        end="2026-10-10T19:00:00Z",
        products=[BUTTER],
        we_owe=True,
        slots=[
            {
                "slotId": "SLOT#p1",
                "label": "P1",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": 2,
            }
        ],
    )
    eid = ev["event"]["showAndSellId"]
    enc_e = quote(eid, safe="")
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/allocations",
            body={"expectedVersion": 1, "allocations": [{"productId": BUTTER, "allocatedQty": 3}]},
        )[0]
        == 200
    )
    # Unallocated immediateQty on a product with no event allocation fails 409 EXCEEDS_REMAINING_ALLOCATION.
    st_bad_post, body_bad_post = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 2,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "items": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert st_bad_post == 409 and body_bad_post["error"]["details"]["subcode"] == "EXCEEDS_REMAINING_ALLOCATION"
    st_sale, sale_res = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 2,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "items": [{"productId": BUTTER, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert st_sale == 201
    enc_sale = quote(sale_res["sale"]["saleId"], safe="")
    st_bad_put, body_bad_put = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/sales/{enc_sale}",
        body={
            "expectedVersion": 3,
            "expectedRevision": 1,
            "reason": "Try unallocated product",
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "items": [{"productId": CARAMEL, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert st_bad_put == 409 and body_bad_put["error"]["details"]["subcode"] == "EXCEEDS_REMAINING_ALLOCATION"

    # Void a sale to verify FUNC-5 ignores voided sales when seeding soldQty.
    _, void_target = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 3,
            "saleAt": "2026-10-10T16:10:00Z",
            "paymentMethod": "Cash",
            "items": [{"productId": BUTTER, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/sales/{quote(void_target['sale']['saleId'], safe='')}/void",
            body={"expectedVersion": 4, "reason": "Mistake"},
        )[0]
        == 200
    )
    # Remove the ALLOC# row so the next PUT creates a fresh row and seeds soldQty from active SALE# rows.
    _ledger().delete_item(Key={"pk": UC_1, "sk": f"ALLOC#{BUTTER}#{eid}"})
    # Allocating 1 (< seeded sold 2) fails 409 ALLOCATION_BELOW_SOLD; allocating 5 seeds soldQty=2, remainingQty=3.
    st_low, low_body = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/allocations",
        body={"expectedVersion": 5, "allocations": [{"productId": BUTTER, "allocatedQty": 1}]},
    )
    assert st_low == 409 and low_body["error"]["details"]["subcode"] == "ALLOCATION_BELOW_SOLD"
    st_alloc, alloc_body = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/allocations",
        body={"expectedVersion": 5, "allocations": [{"productId": BUTTER, "allocatedQty": 5}]},
    )
    assert (
        st_alloc == 200
        and alloc_body["allocations"][0]["soldQty"] == 2
        and alloc_body["allocations"][0]["remainingQty"] == 3
    )
    # Re-updating existing ALLOC# skips _active_sold_by_product query (covered via branch check).
    assert (
        _call(
            "PUT",
            f"/api/v1/show-and-sells/{enc_e}/allocations",
            body={"expectedVersion": 6, "allocations": [{"productId": BUTTER, "allocatedQty": 5}]},
        )[0]
        == 200
    )

    # ARCH-4: explicit expectedRevision checked before stale expectedVersion on PUT/void sale.
    st_ed_rev, ed_rev_body = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/sales/{enc_sale}",
        body={
            "expectedVersion": 99,
            "expectedRevision": 2,
            "reason": "Stale revision",
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "items": [{"productId": BUTTER, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert st_ed_rev == 409 and ed_rev_body["error"]["details"]["subcode"] == "STALE_SALE_REVISION"
    st_vd_rev, vd_rev_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales/{enc_sale}/void",
        body={"expectedVersion": 99, "expectedRevision": 2, "reason": "Stale"},
    )
    assert st_vd_rev == 409 and vd_rev_body["error"]["details"]["subcode"] == "STALE_SALE_REVISION"
    # When expectedRevision matches, stale expectedVersion still returns VERSION_MISMATCH.
    st_ed_ver, ed_ver_body = _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/sales/{enc_sale}",
        body={
            "expectedVersion": 99,
            "expectedRevision": 1,
            "reason": "Stale event version",
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "items": [{"productId": BUTTER, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert st_ed_ver == 409 and ed_ver_body["error"]["details"]["subcode"] == "VERSION_MISMATCH"
    # ARCH-4: cancel_show_and_sell checks expectedVersion before EVENT_NOT_CANCELLABLE.
    st_cv, cv_body = _call(
        "POST", f"/api/v1/show-and-sells/{enc_e}/cancel", body={"expectedVersion": 99, "reason": "Late"}
    )
    assert st_cv == 409 and cv_body["error"]["details"]["subcode"] == "VERSION_MISMATCH"

    # PERF-1: reopen stores compact IDEM#.resultPayload and hydrates on replay + concurrent-winner replay.
    _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#p1', safe='')}/signups",
        body={"profileId": AVERY_PID},
    )
    _call(
        "PUT",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#p1', safe='')}/signups/{quote(AVERY_PID, safe='')}/work",
        body={"actualMinutes": 60},
    )
    _set_clock(monkeypatch, "2026-10-10T19:30:00Z")
    st_f1, f1 = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/finalize",
        body={
            "expectedVersion": 8,
            "returnsByProductId": {BUTTER: 3},
            "actualCashCents": 4000,
            "idempotencyKey": "fin-k1",
        },
    )
    assert st_f1 == 200, f1
    st_ro, ro = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/reopen",
        body={"expectedVersion": 9, "reason": "Compact check", "idempotencyKey": "ro-compact-1"},
    )
    assert st_ro == 200 and ro["suspendedFinalization"]["status"] == "SUSPENDED"
    ro_idem = _ledger().get_item(
        Key={"pk": f"IDEM#ACCOUNT#{ADMIN_SUB}#reopenShowAndSell#{UC_1}#ro-compact-1", "sk": "IDEM"}
    )["Item"]
    assert set(ro_idem["resultPayload"].keys()) == {"suspendedFinalizationId", "eventVersion"}
    st_ro2, ro2 = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/reopen",
        body={"expectedVersion": 9, "reason": "Compact check", "idempotencyKey": "ro-compact-1"},
    )
    assert (
        st_ro2 == 200 and ro2["event"]["status"] == "REOPENED" and ro2["suspendedFinalization"]["status"] == "SUSPENDED"
    )

    # PERF-1: get_show_and_sell sections pass () instead of None and load sales on allocations when REOPENED.
    captured_hist: list[tuple[Any, Any]] = []
    orig_hist = common.event_historical_product_ids

    def spy_hist(uc_pk: str, event_id: str, **kw: Any) -> set[str]:
        captured_hist.append((kw.get("sales"), kw.get("finals")))
        return orig_hist(uc_pk, event_id, **kw)

    monkeypatch.setattr(common, "event_historical_product_ids", spy_hist)
    ev_ctx = common.load_event_for_admin(f"ACCOUNT#{ADMIN_SUB}", eid)
    alloc_reopen = json.loads(
        events_ops.get_show_and_sell(
            _req("GET", "/", path_params={"showAndSellId": eid}),
            verified_context=ev_ctx,
            sections=frozenset({"allocations"}),
        ).body
    )
    assert len(alloc_reopen["sales"]) == 2 and alloc_reopen["weOwe"] == []
    print_sec = json.loads(
        events_ops.get_show_and_sell(
            _req("GET", "/", path_params={"showAndSellId": eid}),
            verified_context=ev_ctx,
            sections=frozenset({"print"}),
        ).body
    )
    assert print_sec["sales"] == [] and print_sec["signups"] == [] and print_sec["weOwe"] == []
    assert captured_hist[-1][0] == ()
    assert [f["finalizationId"] for f in captured_hist[-1][1]] == [
        f["finalizationId"] for f in print_sec["finalizations"]
    ]

    # PRIN-1/2: finalize_show_and_sell concurrent-winner replay hydrates winner's finalizationId via replayed flag.
    winner_fid = f1["finalization"]["finalizationId"]
    monkeypatch.setattr(
        common,
        "commit_tx_with_status",
        lambda *_a, **_kw: ({"finalizationId": winner_fid, "warnings": [{"code": "WIN"}]}, True),
    )
    st_win, win_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/finalize",
        body={
            "expectedVersion": 10,
            "returnsByProductId": {BUTTER: 3},
            "actualCashCents": 4000,
            "idempotencyKey": "fin-win",
        },
    )
    assert (
        st_win == 200
        and win_body["finalization"]["finalizationId"] == winner_fid
        and win_body["warnings"] == [{"code": "WIN"}]
    )

    # reopen_show_and_sell concurrent-winner replay hydrates winner's suspendedFinalizationId.
    _ledger().update_item(
        Key={"pk": UC_1, "sk": eid},
        UpdateExpression="SET #st = :f, approvedFinalizationId = :fid",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":f": "FINALIZED", ":fid": winner_fid},
    )
    monkeypatch.setattr(
        common,
        "commit_tx_with_status",
        lambda *_a, **_kw: ({"suspendedFinalizationId": "FINAL#winner-override", "eventVersion": 10}, True),
    )
    st_ro_win, ro_win_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/reopen",
        body={"expectedVersion": 10, "reason": "Race", "idempotencyKey": "ro-win"},
    )
    assert st_ro_win == 200 and ro_win_body["suspendedFinalization"] == {}


def test_p6_1a_prin1_arch1_prin3_dry1_polish(monkeypatch: pytest.MonkeyPatch) -> None:
    from decimal import Decimal

    # PRIN-1: commit_tx_with_status and commit_tx delegate cleanly without idempotency pair.
    payload, replayed = common.commit_tx_with_status(
        TransactUnitOfWork(), _req("POST", "/"), "noIdem", UC_1, {}, {"ok": 1}
    )
    assert payload == {"ok": 1} and replayed is False
    assert common.commit_tx(TransactUnitOfWork(), _req("POST", "/"), "noIdem2", UC_1, {}, {"ok": 2}) == {"ok": 2}

    # DRY-1: sold_immediate_by_product covers active filter, exclude id, malformed lines, Decimal qty.
    totals = common.sold_immediate_by_product(
        [
            {"saleId": "S0", "status": "VOIDED", "lineItems": [{"productId": CARAMEL, "immediateQty": 9}]},
            {"saleId": "S1", "lineItems": [{"productId": CARAMEL, "immediateQty": 4}]},
            {
                "saleId": "S2",
                "status": "ACTIVE",
                "lineItems": ["bad", {"productId": ""}, {"productId": CARAMEL, "immediateQty": Decimal("3")}],
            },
            {"saleId": "S3", "status": "ACTIVE", "lineItems": "not-a-list"},
        ],
        exclude_sale_id="S1",
    )
    assert totals == {CARAMEL: 3}

    # PRIN-3: missing event raises 404 NOT_FOUND rather than EVENT_REOPENED.
    with pytest.raises(AppError) as missing_exc:
        sales_ops._require_we_owe_event_not_reopened(UC_1, "EVENT#does-not-exist-p6")
    assert missing_exc.value.error_code == ErrorCode.NOT_FOUND

    # ARCH-1: active sale edited to weOweQty=0 closes with originalQty=0 and syncs buyer contact.
    ow_row = {
        "sk": "WE_OWE#p6-a1",
        "weOweId": "WE_OWE#p6-a1",
        "productId": CARAMEL,
        "originalQty": 2,
        "fulfilledQty": 0,
        "cancelledQty": 0,
        "remainingQty": 2,
        "reservedQty": 1,
        "status": "OPEN",
        "buyerName": "Old Buyer",
        "buyerPhone": "555-0000",
        "version": 1,
    }
    sid_c = "SALE#p6-a1"
    active_sales = {sid_c: {"buyerName": "New Buyer", "buyerPhone": "555-9999", "buyerEmail": "new@example.com"}}
    uow_active = TransactUnitOfWork()
    rel = finalize_ops._reconcile_one_ow_entry(
        uow_active,
        UC_1,
        "EVENT#p6",
        (sid_c, "li-1"),
        ow_row,
        {},
        {sid_c},
        active_sales,
        _req("POST", "/"),
        common.now_iso(),
    )
    assert rel >= 0 and uow_active.item_count >= 1
    upd_vals = next(i["Update"] for i in uow_active._items if "Update" in i)["ExpressionAttributeValues"]
    assert upd_vals[":orig"] == {"N": "0"} and upd_vals[":bp"] == {"S": "555-9999"}

    # Active sale edited to weOweQty=0 no-op branch when already closed with zero originalQty.
    closed_zero_ow = {
        **ow_row,
        "originalQty": 0,
        "remainingQty": 0,
        "reservedQty": 0,
        "status": "CLOSED",
        "buyerName": "Plain Buyer",
        "buyerPhone": None,
        "buyerEmail": None,
    }
    uow_noop_active = TransactUnitOfWork()
    assert (
        finalize_ops._reconcile_one_ow_entry(
            uow_noop_active,
            UC_1,
            "EVENT#p6",
            (sid_c, "li-1"),
            closed_zero_ow,
            {},
            {sid_c},
            {sid_c: {"buyerName": "Plain Buyer"}},
            _req("POST", "/"),
            common.now_iso(),
        )
        == 0
    )
    assert uow_noop_active.item_count == 0

    # Active sale reconcile with non-None buyerPhone/buyerEmail removal path (buyer contact cleared on sale).
    uow_clear = TransactUnitOfWork()
    finalize_ops._reconcile_one_ow_entry(
        uow_clear,
        UC_1,
        "EVENT#p6",
        (sid_c, "li-1"),
        ow_row,
        {},
        {sid_c},
        {sid_c: {"buyerName": "Plain Buyer", "buyerPhone": None, "buyerEmail": None}},
        _req("POST", "/"),
        common.now_iso(),
    )
    assert uow_clear.item_count >= 1


def test_we_owe_reserve_unassigned_guard_and_bucket_deltas() -> None:
    _seed_base()
    _seed_stock(UC_1, CHOC, 10)
    st_ev, ev = _create_event(we_owe=True, products=[CHOC])
    assert st_ev == 201
    enc_e = quote(ev["event"]["showAndSellId"], safe="")
    st_sale, sale = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/sales",
        body={
            "expectedVersion": 1,
            "saleAt": "2026-10-10T16:00:00Z",
            "paymentMethod": "Cash",
            "buyerName": "Guard Buyer",
            "items": [{"productId": CHOC, "immediateQty": 0, "weOweQty": 4}],
        },
    )
    assert st_sale == 201, sale
    wid = sale["createdWeOwe"][0]["weOweId"]
    enc_w = quote(wid, safe="")

    # Another open event allocation reserves 9 of the 10 sellable units, leaving 1 unassigned.
    _ledger().put_item(
        Item={
            "pk": UC_1,
            "sk": f"ALLOC#{CHOC}#EVENT#other-alloc",
            "productId": CHOC,
            "status": "OPEN",
            "remainingQty": 9,
            "version": 1,
        }
    )

    # Non-positive or non-integer quantities fail 400 cleanly BEFORE the allocation stock guard.
    for bad_qty in (0, -2, "abc", True):
        st_bad, body_bad = _call(
            "POST",
            f"/api/v1/show-and-sells/we-owe/{enc_w}/reserve",
            body={"expectedVersion": 1, "quantity": bad_qty},
        )
        assert st_bad == 400 and body_bad["errorCode"] == ErrorCode.INVALID_INPUT, bad_qty

    # Reserving 2 exceeds unassigned (1) even though sellable (10) and uncovered We Owe (4) suffice.
    st_short, short = _call(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{enc_w}/reserve",
        body={"expectedVersion": 1, "quantity": 2},
    )
    assert st_short == 409
    assert short["error"]["details"]["subcode"] == "INSUFFICIENT_UNASSIGNED_STOCK"

    # Reserving 1 within unassigned succeeds and writes explicit 4-bucket deltas on MOV#.
    st_ok, ok = _call(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{enc_w}/reserve",
        body={"expectedVersion": 1, "quantity": 1, "idempotencyKey": "reserve-unassigned-ok"},
    )
    assert st_ok == 200
    assert ok["movement"]["movementType"] == "WE_OWE_RESERVE"
    assert ok["movement"]["physicalDelta"] == 0
    assert ok["movement"]["soldInPossessionDelta"] == 1
    assert ok["movement"]["councilOnOrderDelta"] == 0
    assert ok["movement"]["custodyDelta"] == 0

    mov_rows = _ledger().query(KeyConditionExpression=Key("pk").eq(UC_1) & Key("sk").begins_with("MOV#"))["Items"]
    reserve_mov = next(m for m in mov_rows if m.get("movementType") == "WE_OWE_RESERVE")
    assert reserve_mov["physicalDelta"] == 0
    assert reserve_mov["soldInPossessionDelta"] == 1
    assert reserve_mov["councilOnOrderDelta"] == 0
    assert reserve_mov["custodyDelta"] == 0


def test_p10_self_service_window_helper_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 10, 10, 20, 30, tzinfo=UTC)
    monkeypatch.setattr(common, "now_utc", lambda: now)

    assert signups_ops._parse_utc_iso(None) is None
    assert signups_ops._parse_utc_iso(123) is None
    assert signups_ops._parse_utc_iso("   ") is None
    assert signups_ops._parse_utc_iso("not-an-iso-date") is None
    naive = signups_ops._parse_utc_iso("2026-10-10T21:00:00")
    assert naive is not None and naive.tzinfo == UTC
    offset = signups_ops._parse_utc_iso("2026-10-10T23:00:00+02:00")
    assert offset is not None and offset.hour == 21

    sched_ev = {"status": "SCHEDULED", "startAt": "2026-10-10T21:00:00Z", "endAt": "2026-10-10T23:00:00Z"}
    active_ev = {"status": "SCHEDULED", "startAt": "2026-10-10T20:00:00Z", "endAt": "2026-10-10T23:00:00Z"}
    ended_ev = {"status": "ACTIVE", "startAt": "2026-10-10T18:00:00Z", "endAt": "2026-10-10T19:00:00Z"}
    final_ev = {"status": "FINALIZED", "startAt": "2026-10-10T20:00:00Z", "endAt": "2026-10-10T23:00:00Z"}
    canc_ev = {"status": "CANCELLED", "startAt": "2026-10-10T20:00:00Z", "endAt": "2026-10-10T23:00:00Z"}
    reop_ev = {"status": "REOPENED", "startAt": "2026-10-10T18:00:00Z", "endAt": "2026-10-10T19:00:00Z"}

    future_slot = {"startAt": "2026-10-10T21:00:00Z"}
    past_slot = {"startAt": "2026-10-10T20:00:00Z"}
    equal_slot = {"startAt": "2026-10-10T20:30:00Z"}
    naive_future_slot = {"startAt": "2026-10-10T21:15:00"}
    bad_start_slot = {"startAt": "garbage"}
    missing_start_slot = {"startAt": None}

    assert signups_ops._slot_starts_after_now(None, now) is False
    assert signups_ops._slot_starts_after_now(bad_start_slot, now) is False
    assert signups_ops._slot_starts_after_now(missing_start_slot, now) is False
    assert signups_ops._slot_starts_after_now(future_slot, now) is True

    for admin_ev in (sched_ev, active_ev, ended_ev, reop_ev):
        signups_ops._require_self_service_window(admin_ev, past_slot, is_admin=True, action="signup")
        signups_ops._require_self_service_window(admin_ev, past_slot, is_admin=True, action="cancel")
    for bad_admin_ev, subcode in (
        (final_ev, "EVENT_STATUS_DISALLOWS_SIGNUP"),
        (canc_ev, "EVENT_STATUS_DISALLOWS_SIGNUP"),
    ):
        with pytest.raises(AppError) as exc_s:
            signups_ops._require_self_service_window(bad_admin_ev, future_slot, is_admin=True, action="signup")
        assert exc_s.value.error_code == ErrorCode.CONFLICT and exc_s.value.details["subcode"] == subcode
    with pytest.raises(AppError) as exc_ac:
        signups_ops._require_self_service_window(final_ev, None, is_admin=True, action="cancel")
    assert exc_ac.value.details["subcode"] == "EVENT_STATUS_DISALLOWS_CANCEL"
    assert exc_ac.value.message == "Signups cannot be cancelled in the current event status"

    # Non-admin signup: SCHEDULED and ACTIVE with future slot startAt pass; past/equal start rejected.
    signups_ops._require_self_service_window(sched_ev, future_slot, is_admin=False, action="signup")
    signups_ops._require_self_service_window(active_ev, future_slot, is_admin=False, action="signup")
    signups_ops._require_self_service_window(sched_ev, naive_future_slot, is_admin=False, action="signup")
    for closed_ev in (ended_ev, final_ev, canc_ev):
        with pytest.raises(AppError) as exc_cs:
            signups_ops._require_self_service_window(closed_ev, future_slot, is_admin=False, action="signup")
        assert exc_cs.value.details["subcode"] == "EVENT_STATUS_DISALLOWS_SIGNUP"
    for bad_slot in (past_slot, equal_slot, bad_start_slot, None):
        with pytest.raises(AppError) as exc_ps:
            signups_ops._require_self_service_window(active_ev, bad_slot, is_admin=False, action="signup")
        assert exc_ps.value.error_code == ErrorCode.CONFLICT
        assert exc_ps.value.details["subcode"] == "SLOT_ALREADY_STARTED"
        assert exc_ps.value.message == "Signups close once the shift starts."

    # Non-admin cancel: SCHEDULED/ACTIVE allowed with future slot or slot=None (orphan).
    signups_ops._require_self_service_window(sched_ev, future_slot, is_admin=False, action="cancel")
    signups_ops._require_self_service_window(active_ev, future_slot, is_admin=False, action="cancel")
    signups_ops._require_self_service_window(sched_ev, None, is_admin=False, action="cancel")
    signups_ops._require_self_service_window(active_ev, None, is_admin=False, action="cancel")
    for past_c_ev, slot_arg in (
        (sched_ev, past_slot),
        (active_ev, past_slot),
        (ended_ev, None),
        (ended_ev, future_slot),
    ):
        with pytest.raises(AppError) as exc_pc:
            signups_ops._require_self_service_window(past_c_ev, slot_arg, is_admin=False, action="cancel")
        assert exc_pc.value.details["subcode"] == "EVENT_ALREADY_STARTED"
        assert "before the shift starts" in str(exc_pc.value)

    # _append_cancel_event_bump clamps activeCount at 0 and skips slots update when idx is None.
    uow = TransactUnitOfWork()
    ev_row = {
        "unitCampaignId": UC_1,
        "showAndSellId": "EVENT#clamp-test",
        "version": 3,
        "slots": [{"slotId": "SLOT#c1", "activeCount": 0}],
    }
    slots_copy = [dict(s) for s in ev_row["slots"]]
    assert (
        signups_ops._append_cancel_event_bump(uow, ev_row, slots_copy, 0, "ACCOUNT#caller", "2026-10-10T20:30:00Z") == 4
    )
    assert slots_copy[0]["activeCount"] == 0
    uow2 = TransactUnitOfWork()
    assert signups_ops._append_cancel_event_bump(uow2, ev_row, [], None, "ACCOUNT#caller", "2026-10-10T20:30:00Z") == 4
    assert not signups_ops._is_matching_commit_row({"sk": ""}, "EVENT#clamp-test", "SLOT#c1")


def test_p10_participant_active_window_and_orphan_cancel_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_base()
    _set_clock(monkeypatch, "2026-10-10T10:00:00Z")
    _, created = _create_event(
        start="2026-10-10T15:00:00Z",
        end="2026-10-10T18:00:00Z",
        slots=[
            {
                "slotId": "SLOT#s1",
                "label": "S1",
                "startAt": "2026-10-10T15:00:00Z",
                "endAt": "2026-10-10T16:00:00Z",
                "capacity": 3,
            },
            {
                "slotId": "SLOT#s2",
                "label": "S2",
                "startAt": "2026-10-10T16:00:00Z",
                "endAt": "2026-10-10T17:00:00Z",
                "capacity": 3,
            },
        ],
    )
    eid = created["event"]["showAndSellId"]
    enc_e = quote(eid, safe="")
    s1_enc = quote("SLOT#s1", safe="")
    avery_enc = quote(AVERY_PID, safe="")

    # Non-admin cancel by READ share -> 403; unknown slot non-admin signup -> 409 SLOT_ALREADY_STARTED (slot None).
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/{s1_enc}/signups",
            sub=AVERY_SUB,
            body={"profileId": AVERY_PID},
        )[0]
        == 201
    )
    assert (
        _call(
            "DELETE",
            f"/api/v1/show-and-sells/{enc_e}/slots/{s1_enc}/signups/{avery_enc}",
            sub=READ_COLLABORATOR_SUB,
        )[0]
        == 403
    )
    st_late_su, late_su_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/slots/SLOT%23no-such-slot/signups",
        sub=AVERY_SUB,
        body={"profileId": AVERY_PID},
    )
    assert st_late_su == 409 and late_su_body["error"]["details"]["subcode"] == "SLOT_ALREADY_STARTED"

    # Move clock inside event window (eff ACTIVE) -> signup on future SLOT#s2 still allowed (201).
    _set_clock(monkeypatch, "2026-10-10T15:30:00Z")
    st_act_su, _ = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#s2', safe='')}/signups",
        sub=BLAKE_SUB,
        body={"profileId": BLAKE_PID},
    )
    assert st_act_su == 201

    # Simulate deleted slot s1 for Avery while keeping real COMMIT# row + extra matching/unrelated commit rows.
    ev_item = dict(_ledger().get_item(Key={"pk": UC_1, "sk": eid})["Item"])
    remaining_slots = [dict(s) for s in ev_item["slots"] if s["slotId"] != "SLOT#s1"]
    _ledger().put_item(Item={**ev_item, "slots": remaining_slots})
    _ledger().update_item(
        Key={"pk": UC_1, "sk": f"SIGNUP#{eid}#SLOT#s1#{AVERY_PID}"},
        UpdateExpression="SET actualMinutes = :m, confirmedAt = :c, confirmedByAccountId = :cb",
        ExpressionAttributeValues={":m": 25, ":c": "2026-10-10T15:40:00Z", ":cb": f"ACCOUNT#{ADMIN_SUB}"},
    )
    cpk = f"SCOUT_COMMIT#{AVERY_PID}"
    extra_commit_sk = f"COMMIT#2026-10-09T15:00:00Z#{eid}#SLOT#s1"
    _ledger().put_item(
        Item={
            "pk": cpk,
            "sk": extra_commit_sk,
            "showAndSellId": eid,
            "slotId": "SLOT#s1",
            "startAt": "2026-10-09T15:00:00Z",
            "endAt": "2026-10-09T16:00:00Z",
            "unitCampaignId": UC_1,
            "status": "ACTIVE",
        }
    )
    unrelated_commit_sk = "COMMIT#2026-10-11T15:00:00Z#EVENT#other#SLOT#z9"
    _ledger().put_item(
        Item={
            "pk": cpk,
            "sk": unrelated_commit_sk,
            "showAndSellId": "EVENT#other",
            "slotId": "SLOT#z9",
            "startAt": "2026-10-11T15:00:00Z",
            "endAt": "2026-10-11T16:00:00Z",
            "unitCampaignId": UC_1,
            "status": "ACTIVE",
        }
    )
    _ledger().put_item(
        Item={
            "pk": cpk,
            "sk": "COMMIT#legacy-no-ids",
            "startAt": "2026-10-11T17:00:00Z",
            "endAt": "2026-10-11T18:00:00Z",
            "status": "CANCELLED",
        }
    )
    guard_v_before = int(_ledger().get_item(Key={"pk": cpk, "sk": "GUARD"})["Item"]["version"])
    ev_ver_before = int(_ledger().get_item(Key={"pk": UC_1, "sk": eid})["Item"]["version"])

    # Participant orphan cancel (slot None) succeeds in ACTIVE event, leaves slots list alone, deletes matching COMMITs.
    st_oc, body_oc = _call(
        "DELETE",
        f"/api/v1/show-and-sells/{enc_e}/slots/{s1_enc}/signups/{avery_enc}",
        sub=AVERY_SUB,
    )
    assert st_oc == 200
    assert body_oc["signup"]["status"] == "CANCELLED"
    assert body_oc["signup"]["actualMinutes"] == 0
    assert body_oc["signup"]["confirmedAt"] is None
    assert body_oc["signup"]["confirmedByAccountId"] is None
    ev_after = _ledger().get_item(Key={"pk": UC_1, "sk": eid})["Item"]
    assert [s["slotId"] for s in ev_after["slots"]] == ["SLOT#s2"]
    assert int(ev_after["version"]) == ev_ver_before + 1
    su_row = _ledger().get_item(Key={"pk": UC_1, "sk": f"SIGNUP#{eid}#SLOT#s1#{AVERY_PID}"})["Item"]
    assert su_row["status"] == "CANCELLED" and su_row["actualMinutes"] == 0
    commit_sks = [
        item["sk"]
        for item in _ledger().query(KeyConditionExpression=Key("pk").eq(cpk) & Key("sk").begins_with("COMMIT#"))[
            "Items"
        ]
    ]
    assert extra_commit_sk not in commit_sks
    assert unrelated_commit_sk in commit_sks and "COMMIT#legacy-no-ids" in commit_sks
    assert int(_ledger().get_item(Key={"pk": cpk, "sk": "GUARD"})["Item"]["version"]) == guard_v_before + 1

    # Cancel again (SIGNUP# now CANCELLED) -> 404; delete row entirely -> 404 (existing is None orphan branch).
    assert (
        _call("DELETE", f"/api/v1/show-and-sells/{enc_e}/slots/{s1_enc}/signups/{avery_enc}", sub=AVERY_SUB)[0] == 404
    )
    _ledger().delete_item(Key={"pk": UC_1, "sk": f"SIGNUP#{eid}#SLOT#s1#{AVERY_PID}"})
    assert (
        _call("DELETE", f"/api/v1/show-and-sells/{enc_e}/slots/{s1_enc}/signups/{avery_enc}", sub=AVERY_SUB)[0] == 404
    )

    # Member status and admin/participant edge branches formerly covered by events_slots_work tail.
    # Remove DEVON's MEMBER row -> participant signup member is None -> 404; admin signup member None -> 409 SCOUT_NOT_ACTIVE.
    _units().delete_item(Key={"pk": UC_1, "sk": f"MEMBER#{DEVON_PID}"})
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#s2', safe='')}/signups",
            sub=DEVON_SUB,
            body={"profileId": DEVON_PID},
        )[0]
        == 404
    )
    st_adm_nm, adm_nm_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#s2', safe='')}/signups",
        sub=ADMIN_SUB,
        body={"profileId": DEVON_PID},
    )
    assert st_adm_nm == 409 and adm_nm_body["error"]["details"]["subcode"] == "SCOUT_NOT_ACTIVE"
    _seed_member(UC_1, UNIT_1, DEVON_PID, DEVON_CID, DEVON_SUB, "Devon", status="INACTIVE")
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#s2', safe='')}/signups",
            sub=DEVON_SUB,
            body={"profileId": DEVON_PID},
        )[0]
        == 403
    )
    st_adm_in, adm_in_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{enc_e}/slots/{quote('SLOT#s2', safe='')}/signups",
        sub=ADMIN_SUB,
        body={"profileId": DEVON_PID},
    )
    assert st_adm_in == 409 and adm_in_body["error"]["details"]["subcode"] == "SCOUT_NOT_ACTIVE"

    # Unit admin passing participant_only=True on someone else's profile -> 404 NONE level (direct handler call).
    req_po = _req(
        "POST",
        "/",
        sub=ADMIN_SUB,
        path_params={"showAndSellId": eid, "slotId": "SLOT#s2"},
        body={"profileId": BLAKE_PID},
    )
    with pytest.raises(AppError) as exc_po:
        signups_ops.create_slot_signup(req_po, participant_only=True)
    assert exc_po.value.error_code == ErrorCode.NOT_FOUND

    # Admin signup allowed on ENDED and REOPENED; disallowed on FINALIZED. Admin cancel disallowed on FINALIZED/CANCELLED.
    _, ev_ended = _create_event(start="2026-10-10T09:00:00Z", end="2026-10-10T10:30:00Z", location="Ended Booth")
    # Event create defaults slots from startAt..endAt when slots omitted; ensure ENDED via clock already past end (now 15:30).
    ended_eid = ev_ended["event"]["showAndSellId"]
    assert str(ev_ended["event"]["status"]) == "ENDED"
    ended_slot_sid = str(ev_ended["event"]["slots"][0]["slotId"])
    _ledger().update_item(
        Key={"pk": UC_1, "sk": ended_eid},
        UpdateExpression="SET #st = :s, startAt = :sa, endAt = :ea, slots = :sl",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={
            ":s": "ACTIVE",
            ":sa": "2026-10-10T08:00:00Z",
            ":ea": "2026-10-10T09:00:00Z",
            ":sl": [
                {**ev_ended["event"]["slots"][0], "startAt": "2026-10-10T08:00:00Z", "endAt": "2026-10-10T08:30:00Z"}
            ],
        },
    )
    st_e_adm_su, e_adm_su_body = _call(
        "POST",
        f"/api/v1/show-and-sells/{quote(ended_eid, safe='')}/slots/{quote(ended_slot_sid, safe='')}/signups",
        sub=ADMIN_SUB,
        body={"profileId": AVERY_PID},
    )
    assert st_e_adm_su == 201, e_adm_su_body
    _ledger().update_item(
        Key={"pk": UC_1, "sk": ended_eid},
        UpdateExpression="SET #st = :s",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":s": "REOPENED"},
    )
    assert (
        _call(
            "POST",
            f"/api/v1/show-and-sells/{quote(ended_eid, safe='')}/slots/{quote(ended_slot_sid, safe='')}/signups",
            sub=ADMIN_SUB,
            body={"profileId": CHARLIE_PID},
        )[0]
        == 201
    )
    for term_st, expected_sub in (
        ("FINALIZED", "EVENT_STATUS_DISALLOWS_SIGNUP"),
        ("CANCELLED", "EVENT_STATUS_DISALLOWS_SIGNUP"),
    ):
        _ledger().update_item(
            Key={"pk": UC_1, "sk": ended_eid},
            UpdateExpression="SET #st = :s",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":s": term_st},
        )
        st_ts, ts_body = _call(
            "POST",
            f"/api/v1/show-and-sells/{quote(ended_eid, safe='')}/slots/{quote(ended_slot_sid, safe='')}/signups",
            sub=ADMIN_SUB,
            body={"profileId": BLAKE_PID},
        )
        assert st_ts == 409 and ts_body["error"]["details"]["subcode"] == expected_sub
        st_tc, tc_body = _call(
            "DELETE",
            f"/api/v1/show-and-sells/{quote(ended_eid, safe='')}/slots/{quote(ended_slot_sid, safe='')}/signups/{quote(AVERY_PID, safe='')}",
            sub=ADMIN_SUB,
        )
        assert st_tc == 409 and tc_body["error"]["details"]["subcode"] == "EVENT_STATUS_DISALLOWS_CANCEL"
