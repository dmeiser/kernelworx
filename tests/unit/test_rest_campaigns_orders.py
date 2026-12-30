from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import boto3
import botocore.client
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from src.handlers import rest_campaigns_orders as mod
from src.utils.dynamodb import reset_dynamodb_resource
from src.utils.errors import AppError
from src.utils.http_router import HttpRequest

OWNER_ACCOUNT = "ACCOUNT#user-1"
OWNER_SUB = "user-1"
WRITER_ACCOUNT = "ACCOUNT#writer-sub"
WRITER_SUB = "writer-sub"
READER_ACCOUNT = "ACCOUNT#reader-sub"
READER_SUB = "reader-sub"
STRANGER_SUB = "stranger-sub"

CAMPAIGNS_TABLE = "kernelworx-campaigns-v2-ue1-dev"
ORDERS_TABLE = "kernelworx-orders-v2-ue1-dev"
CATALOGS_TABLE = "kernelworx-catalogs-ue1-dev"
PROFILES_TABLE = "kernelworx-profiles-v2-ue1-dev"
SHARES_TABLE = "kernelworx-shares-ue1-dev"
UNITS_TABLE = "kernelworx-units-ue1-dev"


@pytest.fixture
def ddb(aws_credentials: None) -> Iterator[Any]:
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="us-east-1")
        from tests.unit.table_schemas import get_all_table_schemas

        for schema in get_all_table_schemas():
            resource.create_table(**schema).wait_until_exists()
        reset_dynamodb_resource()
        yield resource
        reset_dynamodb_resource()


def _call(
    method: str,
    path: str,
    body: Any = None,
    *,
    sub: str | None = OWNER_SUB,
    query: dict[str, str] | None = None,
) -> tuple[int, Any]:
    claims: dict[str, Any] = {}
    if sub is not None:
        claims = {"sub": sub, "token_use": "id", "mfa": True}
    event = {
        "httpMethod": method,
        "path": path,
        "headers": {"content-type": "application/json", "x-requested-with": "fetch"},
        "queryStringParameters": query or {},
        "requestContext": {"authorizer": {"claims": claims}, "requestId": "req-1"},
        "body": json.dumps(body) if body is not None else "",
    }
    resp = mod.lambda_handler(event, None)
    text = resp.get("body", "")
    parsed = json.loads(text) if text else None
    return resp["statusCode"], parsed


def _http_req(
    *,
    caller: str | None = OWNER_ACCOUNT,
    sub: str | None = OWNER_SUB,
    path_params: dict[str, str] | None = None,
    body: Any = None,
) -> HttpRequest:
    return HttpRequest(
        method="GET",
        path="/api/v1/campaigns/by-profile/PROFILE%23p1",
        raw_path="/api/v1/campaigns/by-profile/PROFILE%23p1",
        path_params=path_params or {"profileId": "PROFILE#p1"},
        query_params={},
        headers={},
        body_raw=json.dumps(body) if body is not None else "",
        json_body=body,
        claims={},
        caller_sub=sub,
        caller_account_id=caller,
        is_admin=False,
        has_mfa=True,
        is_htmx=False,
        request_id="req-direct",
    )


def _seed_profile(ddb: Any, owner: str, profile_id: str, **extra: Any) -> None:
    item = {"ownerAccountId": owner, "profileId": profile_id, "sellerName": "Scout"}
    item.update(extra)
    ddb.Table(PROFILES_TABLE).put_item(Item=item)


def _seed_share(
    ddb: Any,
    profile_id: str,
    target_account_id: str,
    owner_account_id: str,
    permissions: list[str],
) -> None:
    ddb.Table(SHARES_TABLE).put_item(
        Item={
            "profileId": profile_id,
            "targetAccountId": target_account_id,
            "ownerAccountId": owner_account_id,
            "permissions": permissions,
        }
    )


def _seed_collaborators(ddb: Any, owner: str, profile_id: str) -> None:
    _seed_profile(ddb, owner, profile_id)
    _seed_share(ddb, profile_id, WRITER_ACCOUNT, owner, ["WRITE"])
    _seed_share(ddb, profile_id, READER_ACCOUNT, owner, ["READ"])


def _seed_catalog(
    ddb: Any,
    catalog_id: str,
    *,
    owner: str = OWNER_ACCOUNT,
    is_public: bool = True,
    catalog_type: str = "USER_CREATED",
    is_deleted: bool = False,
    products: Any = None,
) -> None:
    if products is None:
        products = [
            {"productId": "PRODUCT#p1", "productName": "Thin Mints", "priceCents": 500},
            {"productId": "PRODUCT#p2", "productName": "Caramel Corn", "priceCents": 650},
        ]
    ddb.Table(CATALOGS_TABLE).put_item(
        Item={
            "catalogId": catalog_id,
            "catalogName": "Catalog",
            "catalogType": catalog_type,
            "ownerAccountId": owner,
            "isPublic": is_public,
            "isPublicStr": "true" if is_public else "false",
            "products": products,
            "isDeleted": is_deleted,
            "createdAt": "2026-01-01T00:00:00.000000Z",
            "updatedAt": "2026-01-01T00:00:00.000000Z",
        }
    )


def _seed_campaign(
    ddb: Any,
    profile_id: str,
    campaign_id: str,
    *,
    catalog_id: str | None = "CATALOG#cat-1",
    is_active: Any = True,
    created_at: str = "2026-02-01T00:00:00.000000Z",
    **extra: Any,
) -> None:
    item: dict[str, Any] = {
        "profileId": profile_id,
        "campaignId": campaign_id,
        "campaignName": "Cookies",
        "campaignYear": 2026,
        "isActive": is_active,
        "totalOrders": 0,
        "totalRevenueCents": 0,
        "createdAt": created_at,
        "updatedAt": created_at,
    }
    if catalog_id is not None:
        item["catalogId"] = catalog_id
    item.update(extra)
    ddb.Table(CAMPAIGNS_TABLE).put_item(Item=item)


def _get_profile(ddb: Any, owner: str, profile_id: str) -> dict[str, Any]:
    return ddb.Table(PROFILES_TABLE).get_item(Key={"ownerAccountId": owner, "profileId": profile_id}).get("Item", {})


def _get_campaign_row(ddb: Any, profile_id: str, campaign_id: str) -> dict[str, Any]:
    return ddb.Table(CAMPAIGNS_TABLE).get_item(Key={"profileId": profile_id, "campaignId": campaign_id}).get("Item", {})


def test_route_registration_order_static_first() -> None:
    patterns = [spec.pattern for spec in mod.router.list_routes()]

    def idx(method: str, pattern: str) -> int:
        for i, spec in enumerate(mod.router.list_routes()):
            if spec.method == method and spec.pattern == pattern:
                return i
        raise AssertionError(pattern)

    assert idx("GET", "/api/v1/campaigns/orders/{orderId}") < idx("GET", "/api/v1/campaigns/{campaignId}/orders")
    assert idx("PATCH", "/api/v1/campaigns/orders/{orderId}") < idx("GET", "/api/v1/campaigns/{campaignId}/orders")
    assert "/api/v1/campaigns/by-profile/{profileId}" in patterns


def test_list_campaigns_by_profile_authz_and_pagination(ddb: Any) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    for i in range(3):
        _seed_campaign(
            ddb,
            "PROFILE#p1",
            f"CAMPAIGN#c{i}",
            created_at=f"2026-02-0{i + 1}T00:00:00.000000Z",
            publicOrders={"enabled": True, "token": "secret-tok"},
            publicOrderCount=5,
        )
    ddb.Table(CAMPAIGNS_TABLE).put_item(
        Item={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#legacy", "createdAt": "2025-01-01T00:00:00Z"}
    )

    for sub in (OWNER_SUB, WRITER_SUB, READER_SUB):
        status, data = _call("GET", "/api/v1/campaigns/by-profile/PROFILE#p1", sub=sub)
        assert status == 200
        assert len(data["campaigns"]) == 4
        assert data["nextToken"] is None
        legacy = next(c for c in data["campaigns"] if c["campaignId"] == "CAMPAIGN#legacy")
        assert legacy["totalOrders"] == 0 and legacy["totalRevenueCents"] == 0
        for row in data["campaigns"]:
            assert "publicOrders" not in row and "publicOrderCount" not in row

    status_p1, page1 = _call("GET", "/api/v1/campaigns/by-profile/PROFILE#p1", query={"limit": "2"})
    assert status_p1 == 200 and len(page1["campaigns"]) == 2 and page1["nextToken"]

    status_p2, page2 = _call(
        "GET",
        "/api/v1/campaigns/by-profile/PROFILE#p1",
        query={"limit": "2", "nextToken": page1["nextToken"]},
    )
    assert status_p2 == 200 and len(page2["campaigns"]) == 2 and page2["nextToken"] is None
    ids = {c["campaignId"] for c in page1["campaigns"]} | {c["campaignId"] for c in page2["campaigns"]}
    assert len(ids) == 4

    bare_pid = _call("GET", "/api/v1/campaigns/by-profile/p1")
    assert bare_pid[0] == 200

    for bad_query in ({"limit": "0"}, {"limit": "101"}, {"limit": "abc"}, {"nextToken": "@@not-b64@@"}):
        assert _call("GET", "/api/v1/campaigns/by-profile/PROFILE#p1", query=bad_query)[0] == 400
    non_dict_tok = base64.urlsafe_b64encode(b"[1,2]").decode()
    assert _call("GET", "/api/v1/campaigns/by-profile/PROFILE#p1", query={"nextToken": non_dict_tok})[0] == 400
    bad_utf8_tok = base64.urlsafe_b64encode(b"\xff").decode()
    assert _call("GET", "/api/v1/campaigns/by-profile/PROFILE#p1", query={"nextToken": bad_utf8_tok})[0] == 400

    def _b64(obj: Any) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode()

    for bad_payload in (
        {"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1", "extra": "x"},
        {"profileId": "PROFILE#p1"},
        {"profileId": 123, "campaignId": "CAMPAIGN#c1"},
        {"profileId": "PROFILE#p1", "campaignId": 456},
        {"profileId": "PROFILE#p1", "campaignId": ""},
        {"profileId": "PROFILE#other", "campaignId": "CAMPAIGN#c1"},
        {"profileId": "", "campaignId": "CAMPAIGN#c1"},
        {"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1", "orderId": "ORDER#c1#o1"},
    ):
        assert _call("GET", "/api/v1/campaigns/by-profile/PROFILE#p1", query={"nextToken": _b64(bad_payload)})[0] == 400

    campaign_tok = page1["nextToken"]
    assert _call("GET", "/api/v1/campaigns/CAMPAIGN#c0/orders", query={"nextToken": campaign_tok})[0] == 400

    assert _call("GET", "/api/v1/campaigns/by-profile/PROFILE#p1", sub=STRANGER_SUB)[0] == 404
    assert _call("GET", "/api/v1/campaigns/by-profile/PROFILE#missing")[0] == 404

    direct = mod.list_campaigns_by_profile(_http_req(caller=None, sub=OWNER_SUB))
    assert direct.status_code == 200
    with pytest.raises(AppError) as exc_info:
        mod.list_campaigns_by_profile(_http_req(caller=None, sub=None))
    assert exc_info.value.error_code == "UNAUTHORIZED"
    assert mod._encode_token({}) is None


def test_create_campaign_success_and_profile_pointer(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_share(ddb, "PROFILE#p1", WRITER_ACCOUNT, OWNER_ACCOUNT, ["WRITE"])
    _seed_catalog(ddb, "CATALOG#pub", is_public=True)
    _seed_catalog(ddb, "CATALOG#adm", is_public=False, catalog_type="ADMIN_MANAGED")
    _seed_catalog(ddb, "CATALOG#own-priv", owner=OWNER_ACCOUNT, is_public=False)

    base_body = {
        "profileId": "PROFILE#p1",
        "campaignName": "Spring Sale",
        "campaignYear": 2026,
        "startDate": "2026-03-01",
        "endDate": "2026-04-01",
        "unitType": "Troop",
        "unitNumber": 42,
        "city": "Denver",
        "state": "CO",
    }
    for cat_id in ("CATALOG#pub", "CATALOG#adm", "CATALOG#own-priv"):
        payload = {**base_body, "catalogId": cat_id}
        status, data = _call("POST", "/api/v1/campaigns", payload)
        assert status == 201, data
        assert data["catalogId"] == cat_id
        assert data["campaignId"].startswith("CAMPAIGN#")
        assert data["isActive"] is True and data["totalOrders"] == 0 and data["totalRevenueCents"] == 0
        assert data["unitId"] is None and data["unitCampaignId"] is None
        profile = _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
        assert profile["latestCampaignId"] == data["campaignId"]

    shared_status, shared_data = _call(
        "POST",
        "/api/v1/campaigns",
        {**base_body, "profileId": "p1", "catalogId": "CATALOG#pub"},
        sub=WRITER_SUB,
    )
    assert shared_status == 201
    assert _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")["latestCampaignId"] == shared_data["campaignId"]

    minimal = _call(
        "POST",
        "/api/v1/campaigns",
        {"profileId": "PROFILE#p1", "campaignName": "Min", "campaignYear": "2027", "catalogId": "CATALOG#pub"},
    )
    assert minimal[0] == 201
    assert minimal[1]["startDate"] is None and minimal[1]["unitType"] is None
    assert minimal[1]["unitNumber"] is None and "publicOrders" not in minimal[1]
    assert (
        _call(
            "POST",
            "/api/v1/campaigns",
            {
                **base_body,
                "catalogId": "CATALOG#pub",
                "unitType": None,
                "unitNumber": None,
                "city": None,
                "state": None,
            },
        )[0]
        == 201
    )
    for partial_unit in (
        {**base_body, "catalogId": "CATALOG#pub", "unitType": None, "unitNumber": None},
        {**base_body, "catalogId": "CATALOG#pub", "unitType": None},
        {**base_body, "catalogId": "CATALOG#pub", "unitType": "", "city": "Denver", "unitNumber": None, "state": None},
        {**base_body, "catalogId": "CATALOG#pub", "unitType": "   ", "state": "CO", "unitNumber": None, "city": None},
    ):
        assert _call("POST", "/api/v1/campaigns", partial_unit)[0] == 400, partial_unit

    for bad in (
        {**base_body, "profileId": "PROFILE#p1", "catalogId": "CATALOG#missing"},
        {"profileId": "PROFILE#p1", "campaignYear": 2026, "catalogId": "CATALOG#pub"},
        {"profileId": "PROFILE#p1", "campaignName": " ", "campaignYear": 2026, "catalogId": "CATALOG#pub"},
        {"profileId": "PROFILE#p1", "campaignName": "X", "campaignYear": True, "catalogId": "CATALOG#pub"},
        {"profileId": "PROFILE#p1", "campaignName": "X", "campaignYear": 2026.5, "catalogId": "CATALOG#pub"},
        {"profileId": "PROFILE#p1", "campaignName": "X", "campaignYear": "abc", "catalogId": "CATALOG#pub"},
        {"profileId": "PROFILE#p1", "campaignName": "X", "campaignYear": None, "catalogId": "CATALOG#pub"},
        {**base_body, "catalogId": "CATALOG#pub", "startDate": 123},
        {**base_body, "endDate": 123},
        {**base_body, "unitType": 42},
        {**base_body, "city": True},
        {**base_body, "state": ["CO"]},
        {**base_body, "unitNumber": True},
        {**base_body, "unitNumber": 2.5},
        {**base_body, "unitNumber": "42"},
        {**base_body, "unitNumber": 0},
        {**base_body, "unitNumber": -3},
    ):
        assert _call("POST", "/api/v1/campaigns", bad)[0] == 400, bad

    _seed_catalog(ddb, "CATALOG#priv-other", owner="ACCOUNT#other", is_public=False)
    _seed_catalog(ddb, "CATALOG#del-cat", is_deleted=True)
    assert _call("POST", "/api/v1/campaigns", {**base_body, "catalogId": "CATALOG#priv-other"})[0] == 400
    assert _call("POST", "/api/v1/campaigns", {**base_body, "catalogId": "CATALOG#del-cat"})[0] == 400

    _seed_profile(ddb, "ACCOUNT#other-owner", "PROFILE#other-p")
    assert (
        _call("POST", "/api/v1/campaigns", {**base_body, "profileId": "PROFILE#other-p", "catalogId": "CATALOG#pub"})[0]
        == 404
    )
    assert (
        _call("POST", "/api/v1/campaigns", {**base_body, "profileId": "PROFILE#missing", "catalogId": "CATALOG#pub"})[0]
        == 404
    )
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#read-only")
    _seed_share(ddb, "PROFILE#read-only", READER_ACCOUNT, OWNER_ACCOUNT, ["READ"])
    assert (
        _call(
            "POST",
            "/api/v1/campaigns",
            {**base_body, "profileId": "PROFILE#read-only", "catalogId": "CATALOG#pub"},
            sub=READER_SUB,
        )[0]
        == 403
    )
    assert _call("POST", "/api/v1/campaigns", [1])[0] == 400


def test_get_and_patch_campaign_and_latest_pointer_refresh(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_catalog(ddb, "CATALOG#cat-2")
    _seed_campaign(
        ddb, "PROFILE#p1", "CAMPAIGN#c1", created_at="2026-01-01T00:00:00Z", totalOrders="bad", totalRevenueCents=None
    )
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c2", created_at="2026-03-01T00:00:00Z", isActive=False)
    ddb.Table(PROFILES_TABLE).update_item(
        Key={"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#p1"},
        UpdateExpression="SET latestCampaignId = :c",
        ExpressionAttributeValues={":c": "CAMPAIGN#c1"},
    )

    for sub in (OWNER_SUB, WRITER_SUB, READER_SUB):
        code, data = _call("GET", "/api/v1/campaigns/CAMPAIGN#c1", sub=sub)
        assert code == 200 and data["totalOrders"] == 0 and data["totalRevenueCents"] == 0
    assert _call("GET", "/api/v1/campaigns/CAMPAIGN#c1", sub=STRANGER_SUB)[0] == 404
    assert _call("GET", "/api/v1/campaigns/CAMPAIGN#nope")[0] == 404

    monkeypatch.setattr(mod.tables.campaigns, "get_item", lambda **kw: {})
    assert _call("GET", "/api/v1/campaigns/CAMPAIGN#c1")[0] == 404
    monkeypatch.undo()

    patched, data = _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c2", {"isActive": True})
    assert patched == 200 and data["isActive"] is True
    assert _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")["latestCampaignId"] == "CAMPAIGN#c2"

    code2, data2 = _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c2", {"isActive": True})
    assert code2 == 200 and data2["isActive"] is True

    _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c2", {"isActive": False})
    assert _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")["latestCampaignId"] == "CAMPAIGN#c1"

    _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"isActive": False})
    profile_now = _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    assert "latestCampaignId" not in profile_now

    full_patch = {
        "campaignName": "Renamed",
        "campaignYear": 2027,
        "catalogId": "cat-2",
        "startDate": "2027-01-01",
        "endDate": "2027-05-01",
        "unitType": "Pack",
        "unitNumber": 99,
        "city": "Boulder",
        "state": "CO",
    }
    code_full, data_full = _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", full_patch)
    assert code_full == 200
    assert data_full["campaignName"] == "Renamed" and data_full["campaignYear"] == 2027
    assert data_full["catalogId"] == "CATALOG#cat-2" and data_full["unitType"] == "Pack"
    assert data_full["state"] == "CO"
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"state": None})[0] == 400

    for field in ("campaignName", "campaignYear", "isActive", "catalogId"):
        assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {field: None})[0] == 400
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"isActive": "no"})[0] == 400
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"campaignName": ""})[0] == 400
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"catalogId": "CATALOG#missing"})[0] == 400
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {})[0] == 400
    empty_err = _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {})[1]
    assert empty_err["message"] == "At least one field must be provided"
    for bad_optional in (
        {"startDate": 123},
        {"endDate": False},
        {"unitType": 1.5},
        {"city": {"name": "x"}},
        {"state": 9},
        {"unitNumber": True},
        {"unitNumber": 1.0},
        {"unitNumber": "8"},
        {"unitNumber": 0},
        {"unitNumber": -2},
    ):
        assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", bad_optional)[0] == 400, bad_optional
    ok_optional = _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"unitNumber": 8, "city": "Denver", "state": "CO"})
    assert ok_optional[0] == 200 and ok_optional[1]["unitNumber"] == 8 and ok_optional[1]["city"] == "Denver"
    assert "publicOrders" not in ok_optional[1] and "publicOrderCount" not in ok_optional[1]
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"endDate": None})[0] == 200
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"unitType": None, "state": None})[0] == 400
    assert (
        _call(
            "PATCH",
            "/api/v1/campaigns/CAMPAIGN#c1",
            {"unitType": None, "unitNumber": None, "city": None, "state": None},
        )[0]
        == 200
    )
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"city": "Denver"})[0] == 400
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"unitNumber": 8})[0] == 400
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"state": "CO"})[0] == 400
    same_cat = _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"catalogId": "cat-2"})
    assert same_cat[0] == 200 and same_cat[1]["catalogId"] == "CATALOG#cat-2"

    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"campaignName": "W"}, sub=WRITER_SUB)[0] == 200
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"campaignName": "R"}, sub=READER_SUB)[0] == 403
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"campaignName": "S"}, sub=STRANGER_SUB)[0] == 404
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#missing", {"campaignName": "S"})[0] == 404


def test_delete_campaign_guards_and_cleanup(ddb: Any) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#joined", created_at="2026-06-01T00:00:00Z")
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#joined", "sk": "GUARD", "activeUnitCampaignId": "uc-1"}
    )
    code_join, body_join = _call("DELETE", "/api/v1/campaigns/CAMPAIGN#joined")
    assert code_join == 409 and body_join["errorCode"] == "CONFLICT"
    assert _get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#joined")

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#uc-order")
    _seed_order_row(ddb, "CAMPAIGN#uc-order", "ORDER#uc1", unit_campaign_id="uc-1")
    assert _call("DELETE", "/api/v1/campaigns/CAMPAIGN#uc-order")[0] == 409

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#fulfilled")
    _seed_order_row(
        ddb,
        "CAMPAIGN#fulfilled",
        "ORDER#f1",
        line_items=[{"productId": "PRODUCT#p1", "quantity": 2, "fulfilledQuantity": 1}],
    )
    assert _call("DELETE", "/api/v1/campaigns/CAMPAIGN#fulfilled")[0] == 409

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#newer-ok", created_at="2026-05-01T00:00:00Z")
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#newer-ok", "sk": "GUARD", "activeUnitCampaignId": None}
    )
    _seed_order_row(
        ddb,
        "CAMPAIGN#newer-ok",
        "ORDER#ok1",
        line_items=[{"productId": "PRODUCT#p1", "quantity": 2, "fulfilledQuantity": 0}, "weird-line"],
    )
    _seed_order_row(ddb, "CAMPAIGN#newer-ok", "ORDER#ok2", line_items=None)
    ddb.Table(PROFILES_TABLE).update_item(
        Key={"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#p1"},
        UpdateExpression="SET latestCampaignId = :c",
        ExpressionAttributeValues={":c": "CAMPAIGN#newer-ok"},
    )

    code_del, body_del = _call("DELETE", "/api/v1/campaigns/CAMPAIGN#newer-ok")
    assert code_del == 200 and body_del == {"deleted": True}
    assert not _get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#newer-ok")
    remaining_orders = ddb.Table(ORDERS_TABLE).query(
        KeyConditionExpression="campaignId = :c",
        ExpressionAttributeValues={":c": "CAMPAIGN#newer-ok"},
    )["Items"]
    assert remaining_orders == []
    assert _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")["latestCampaignId"] != "CAMPAIGN#newer-ok"

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#last-active", created_at="2020-01-01T00:00:00Z")
    for cid in ("CAMPAIGN#joined", "CAMPAIGN#uc-order", "CAMPAIGN#fulfilled"):
        _call("PATCH", f"/api/v1/campaigns/{cid}", {"isActive": False})
    assert _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")["latestCampaignId"] == "CAMPAIGN#last-active"
    _call("DELETE", "/api/v1/campaigns/CAMPAIGN#last-active")
    assert "latestCampaignId" not in _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")

    assert _call("DELETE", "/api/v1/campaigns/CAMPAIGN#fulfilled", sub=READER_SUB)[0] == 403
    assert _call("DELETE", "/api/v1/campaigns/CAMPAIGN#fulfilled", sub=STRANGER_SUB)[0] == 404
    assert _call("DELETE", "/api/v1/campaigns/CAMPAIGN#none")[0] == 404


def _seed_order_row(
    ddb: Any,
    campaign_id: str,
    order_id: str,
    *,
    profile_id: str = "PROFILE#p1",
    line_items: Any = None,
    unit_campaign_id: Any = None,
    total_cents: int | None = 1000,
    **extra: Any,
) -> dict[str, Any]:
    if line_items is None:
        line_items = [{"productId": "PRODUCT#p1", "quantity": 2, "fulfilledQuantity": 0, "lineItemId": "LI#1"}]
    item: dict[str, Any] = {
        "campaignId": campaign_id,
        "orderId": order_id,
        "profileId": profile_id,
        "customerName": "Buyer",
        "orderDate": "2026-04-01",
        "paymentMethod": "Cash",
        "lineItems": line_items,
        "createdAt": "2026-04-01T00:00:00Z",
        "updatedAt": "2026-04-01T00:00:00Z",
    }
    if total_cents is not None:
        item["totalAmountCents"] = total_cents
    if unit_campaign_id is not None:
        item["unitCampaignId"] = unit_campaign_id
    item.update(extra)
    ddb.Table(ORDERS_TABLE).put_item(Item=item)
    return item


def test_public_settings_get_owner_gate_and_shape(ddb: Any) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(
        ddb,
        "PROFILE#p1",
        "CAMPAIGN#ps1",
        publicOrders={
            "enabled": True,
            "token": "tok-abc",
            "allowedPaymentMethods": ["Cash"],
            "acknowledgedAt": "2026-01-01T00:00:00Z",
            "ackVersion": 1,
        },
        publicOrderCount=7,
    )
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#ps2", is_active=False)
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#ps3", publicOrders="not-a-map")

    code, data = _call("GET", "/api/v1/campaigns/CAMPAIGN#ps1/public-settings")
    assert code == 200
    assert data == {
        "enabled": True,
        "campaignId": "CAMPAIGN#ps1",
        "campaignName": "Cookies",
        "campaignState": "OK",
        "allowedPaymentMethods": ["Cash"],
        "shareToken": "tok-abc",
        "publicOrderCount": 7,
        "acknowledgedAt": "2026-01-01T00:00:00Z",
        "ackVersion": 1,
    }

    _, data2 = _call("GET", "/api/v1/campaigns/CAMPAIGN#ps2/public-settings")
    assert data2["enabled"] is False and data2["campaignState"] == "INACTIVE"
    assert data2["allowedPaymentMethods"] == [] and data2["shareToken"] is None and data2["ackVersion"] is None

    _, data3 = _call("GET", "/api/v1/campaigns/CAMPAIGN#ps3/public-settings")
    assert data3["allowedPaymentMethods"] == []

    ddb.Table(CAMPAIGNS_TABLE).update_item(
        Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#ps3"},
        UpdateExpression="SET publicOrders = :po, ackCheck = :a",
        ExpressionAttributeValues={":po": {"enabled": False, "ackVersion": True, "token": ""}, ":a": True},
    )
    _, data4 = _call("GET", "/api/v1/campaigns/CAMPAIGN#ps3/public-settings")
    assert data4["ackVersion"] is None and data4["shareToken"] is None

    for sub in (WRITER_SUB, READER_SUB):
        assert _call("GET", "/api/v1/campaigns/CAMPAIGN#ps1/public-settings", sub=sub)[0] == 403
    assert _call("GET", "/api/v1/campaigns/CAMPAIGN#ps1/public-settings", sub=STRANGER_SUB)[0] == 404
    assert _call("GET", "/api/v1/campaigns/CAMPAIGN#none/public-settings")[0] == 404


def test_public_settings_put_enable_disable_ack_and_rotate(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_catalog(ddb, "CATALOG#cat-del", is_deleted=True)
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#s1")

    empty = _call("GET", "/api/v1/campaigns/CAMPAIGN#s1/public-settings")[1]
    assert empty["enabled"] is False and empty["allowedPaymentMethods"] == []

    url = "/api/v1/campaigns/CAMPAIGN#s1/public-settings"
    assert _call("PUT", url, {"enabled": True, "acknowledgementsAccepted": True})[0] == 400
    assert _call("PUT", url, {"enabled": True, "allowedPaymentMethods": [], "acknowledgementsAccepted": True})[0] == 400
    assert (
        _call("PUT", url, {"enabled": True, "allowedPaymentMethods": None, "acknowledgementsAccepted": True})[0] == 400
    )
    assert (
        _call("PUT", url, {"enabled": True, "allowedPaymentMethods": [" "], "acknowledgementsAccepted": True})[0] == 400
    )
    assert (
        _call("PUT", url, {"enabled": True, "allowedPaymentMethods": [123], "acknowledgementsAccepted": True})[0] == 400
    )
    assert (
        _call("PUT", url, {"enabled": True, "allowedPaymentMethods": ["x" * 101], "acknowledgementsAccepted": True})[0]
        == 400
    )
    assert (
        _call("PUT", url, {"enabled": True, "allowedPaymentMethods": ["Cash"] * 26, "acknowledgementsAccepted": True})[
            0
        ]
        == 400
    )

    first = _call(
        "PUT",
        url,
        {"enabled": True, "allowedPaymentMethods": ["Cash", "Check"], "acknowledgementsAccepted": True},
    )
    assert first[0] == 200
    body_first = first[1]
    assert body_first["enabled"] is True and body_first["ackVersion"] == 1
    assert body_first["shareToken"] and body_first["acknowledgedAt"]
    assert body_first["campaignState"] == "OK"

    token_1 = body_first["shareToken"]
    reenable_same = _call("PUT", url, {"enabled": True})
    assert reenable_same[0] == 200 and reenable_same[1]["shareToken"] == token_1

    disabled = _call("PUT", url, {"enabled": False})
    assert disabled[0] == 200 and disabled[1]["enabled"] is False and disabled[1]["shareToken"] == token_1

    rotated_off = _call("PUT", url, {"enabled": False, "rotateToken": True})
    assert rotated_off[0] == 200
    token_2 = rotated_off[1]["shareToken"]
    assert token_2 and token_2 != token_1

    kept_methods = _call("PUT", url, {"enabled": True})
    assert kept_methods[0] == 200 and kept_methods[1]["allowedPaymentMethods"] == ["Cash", "Check"]

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#s2")
    url2 = "/api/v1/campaigns/CAMPAIGN#s2/public-settings"
    assert _call("PUT", url2, {"enabled": True, "allowedPaymentMethods": ["Cash"]})[0] == 400
    no_token_rotate = _call("PUT", url2, {"enabled": False, "rotateToken": True})
    assert no_token_rotate[0] == 200 and no_token_rotate[1]["shareToken"]

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#s3", is_active=False)
    assert (
        _call(
            "PUT",
            "/api/v1/campaigns/CAMPAIGN#s3/public-settings",
            {"enabled": True, "allowedPaymentMethods": ["Cash"], "acknowledgementsAccepted": True},
        )[0]
        == 400
    )
    assert (
        _call("PUT", "/api/v1/campaigns/CAMPAIGN#s3/public-settings", {"enabled": False, "rotateToken": True})[0] == 200
    )

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#s4", catalog_id=None)
    assert (
        _call(
            "PUT", "/api/v1/campaigns/CAMPAIGN#s4/public-settings", {"enabled": True, "allowedPaymentMethods": ["Cash"]}
        )[0]
        == 400
    )

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#s5", catalog_id="CATALOG#cat-del")
    assert (
        _call(
            "PUT", "/api/v1/campaigns/CAMPAIGN#s5/public-settings", {"enabled": True, "allowedPaymentMethods": ["Cash"]}
        )[0]
        == 400
    )

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#s6", catalog_id="CATALOG#never-seen")
    assert (
        _call(
            "PUT", "/api/v1/campaigns/CAMPAIGN#s6/public-settings", {"enabled": True, "allowedPaymentMethods": ["Cash"]}
        )[0]
        == 400
    )

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#s7", publicOrders={"enabled": False, "ackVersion": "old"})
    assert (
        _call(
            "PUT",
            "/api/v1/campaigns/CAMPAIGN#s7/public-settings",
            {"enabled": True, "allowedPaymentMethods": ["Cash"], "acknowledgementsAccepted": False},
        )[0]
        == 400
    )

    _seed_campaign(
        ddb, "PROFILE#p1", "CAMPAIGN#s8", publicOrders={"enabled": False, "ackVersion": True, "token": "existing-tok"}
    )
    assert (
        _call(
            "PUT",
            "/api/v1/campaigns/CAMPAIGN#s8/public-settings",
            {"enabled": True, "allowedPaymentMethods": ["Cash"], "acknowledgementsAccepted": True},
        )[0]
        == 200
    )

    assert _call("PUT", url, {"enabled": "not-bool-true", "allowedPaymentMethods": "Cash"})[0] == 400
    assert _call("PUT", url, {"enabled": False, "allowedPaymentMethods": "Cash"})[0] == 400
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#never-tok")
    nt = _call("PUT", "/api/v1/campaigns/CAMPAIGN#never-tok/public-settings", {"enabled": False, "rotateToken": False})
    assert nt[0] == 200 and nt[1]["shareToken"] is None
    with pytest.raises(AppError):
        mod._profile_owner_key("PROFILE#definitely-missing")


def _valid_order_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customerName": "Ada Lovelace",
        "orderDate": "2026-05-01",
        "paymentMethod": "Cash",
        "customerPhone": "(555) 123-4567",
        "customerAddress": {"street": "1 Main St", "city": "Denver", "state": "CO", "zipCode": "80202"},
        "notes": "Leave at door",
        "lineItems": [
            {"productId": "PRODUCT#p1", "quantity": 2},
            {"productId": "PRODUCT#p2", "quantity": 1},
        ],
    }
    body.update(overrides)
    return body


def _seed_unit_membership(
    ddb: Any,
    uc_id: str,
    campaign_id: str,
    *,
    profile_id: str = "PROFILE#p1",
    meta_unit_id: str | None = None,
    is_active: bool = True,
    status: str = "ACTIVE",
) -> None:
    meta: dict[str, Any] = {"pk": uc_id, "sk": "METADATA", "isActive": is_active}
    if meta_unit_id is not None:
        meta["unitId"] = meta_unit_id
    ddb.Table(UNITS_TABLE).put_item(Item=meta)
    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": uc_id,
            "sk": f"MEMBER#{profile_id}",
            "profileId": profile_id,
            "campaignId": campaign_id,
            "status": status,
        }
    )


def test_create_order_cents_unit_stamp_and_counters(ddb: Any) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1")
    orders_url = "/api/v1/campaigns/CAMPAIGN#c1/orders"

    status, order = _call("POST", orders_url, _valid_order_body(), sub=WRITER_SUB)
    assert status == 201
    bare_cid = "CAMPAIGN#c1".split("#", 1)[1]
    assert order["orderId"].startswith(f"ORDER#{bare_cid}#")
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z#ORDER#", order["orderSortKey"])
    assert order["totalAmountCents"] == 2 * 500 + 1 * 650
    assert "totalAmount" not in order
    li0 = order["lineItems"][0]
    assert set(li0.keys()) == {
        "lineItemId",
        "productId",
        "productName",
        "quantity",
        "pricePerUnitCents",
        "subtotalCents",
        "fulfilledQuantity",
    }
    assert li0["pricePerUnitCents"] == 500 and li0["subtotalCents"] == 1000 and li0["fulfilledQuantity"] == 0
    assert order["customerPhone"] == "+15551234567"
    assert "unitCampaignId" not in order

    row_c1 = _get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#c1")
    assert int(row_c1["totalOrders"]) == 1 and int(row_c1["totalRevenueCents"]) == 1650

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#u1")
    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": "CAMPAIGN_JOIN#CAMPAIGN#u1",
            "sk": "GUARD",
            "activeUnitCampaignId": "UC#uc-1",
            "unitId": "UNIT#from-guard",
        }
    )
    _seed_unit_membership(ddb, "UC#uc-1", "CAMPAIGN#u1")
    u1_order = _call("POST", "/api/v1/campaigns/CAMPAIGN#u1/orders", _valid_order_body(customerPhone="1-800-555-1234"))[
        1
    ]
    assert u1_order["unitCampaignId"] == "UC#uc-1" and u1_order["unitId"] == "UNIT#from-guard"
    assert u1_order["customerPhone"] == "+18005551234" and u1_order["fulfillments"] == []

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#u2")
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#u2", "sk": "GUARD", "activeUnitCampaignId": "UC#uc-2"}
    )
    _seed_unit_membership(ddb, "UC#uc-2", "CAMPAIGN#u2", meta_unit_id="UNIT#from-meta")
    u2_order = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#u2/orders",
        _valid_order_body(customerPhone=None, customerAddress=None, notes=None),
    )[1]
    assert u2_order["unitId"] == "UNIT#from-meta" and u2_order["unitCampaignId"] == "UC#uc-2"
    assert "customerPhone" not in u2_order and "customerAddress" not in u2_order and "notes" not in u2_order

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#u3", unitId="UNIT#from-camp")
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#u3", "sk": "GUARD", "activeUnitCampaignId": "UC#uc-3"}
    )
    _seed_unit_membership(ddb, "UC#uc-3", "CAMPAIGN#u3")
    u3_order = _call("POST", "/api/v1/campaigns/CAMPAIGN#u3/orders", _valid_order_body(customerPhone="   "))[1]
    assert u3_order["unitId"] == "UNIT#from-camp" and u3_order["unitCampaignId"] == "UC#uc-3"

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#u5", unitId="from-camp-bare")
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#u5", "sk": "GUARD", "activeUnitCampaignId": "UC#uc-5"}
    )
    _seed_unit_membership(ddb, "UC#uc-5", "CAMPAIGN#u5")
    u5_order = _call("POST", "/api/v1/campaigns/CAMPAIGN#u5/orders", _valid_order_body())[1]
    assert u5_order["unitCampaignId"] == "UC#uc-5" and u5_order["unitId"] == "UNIT#from-camp-bare"

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#u6")
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#u6", "sk": "GUARD", "activeUnitCampaignId": "UC#uc-6"}
    )
    _seed_unit_membership(ddb, "UC#uc-6", "CAMPAIGN#u6")
    u6_order = _call("POST", "/api/v1/campaigns/CAMPAIGN#u6/orders", _valid_order_body())[1]
    assert u6_order["unitCampaignId"] == "UC#uc-6" and u6_order["unitId"] is None

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#u4")
    ddb.Table(UNITS_TABLE).put_item(Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#u4", "sk": "GUARD", "activeUnitCampaignId": ""})
    u4_order = _call("POST", "/api/v1/campaigns/CAMPAIGN#u4/orders", _valid_order_body())[1]
    assert "unitCampaignId" not in u4_order

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#u-inactive")
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#u-inactive", "sk": "GUARD", "activeUnitCampaignId": "UC#inactive"}
    )
    _seed_unit_membership(ddb, "UC#inactive", "CAMPAIGN#u-inactive", meta_unit_id="UNIT#off", is_active=False)
    inactive_code, inactive_order = _call("POST", "/api/v1/campaigns/CAMPAIGN#u-inactive/orders", _valid_order_body())
    assert inactive_code == 201 and "unitCampaignId" not in inactive_order and "unitId" not in inactive_order

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#u-removed")
    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#u-removed", "sk": "GUARD", "activeUnitCampaignId": "UC#removed"}
    )
    _seed_unit_membership(ddb, "UC#removed", "CAMPAIGN#u-removed", meta_unit_id="UNIT#rem", status="REMOVED")
    removed_code, removed_order = _call("POST", "/api/v1/campaigns/CAMPAIGN#u-removed/orders", _valid_order_body())
    assert removed_code == 201 and "unitCampaignId" not in removed_order and "unitId" not in removed_order

    for extra_field in sorted(mod.FORBIDDEN_PRICE_FIELDS):
        assert _call("POST", orders_url, _valid_order_body(**{extra_field: 1}))[0] == 400
        bad_li = _valid_order_body()
        bad_li["lineItems"] = [{"productId": "PRODUCT#p1", "quantity": 1, extra_field: 1}]
        assert _call("POST", orders_url, bad_li)[0] == 400

    for bad in (
        _valid_order_body(lineItems=[]),
        _valid_order_body(lineItems="none"),
        _valid_order_body(lineItems=["not-dict"]),
        _valid_order_body(lineItems=[{"productId": "PRODUCT#unknown", "quantity": 1}]),
        _valid_order_body(lineItems=[{"productId": 123, "quantity": 1}]),
        _valid_order_body(lineItems=[{"productId": "PRODUCT#p1", "quantity": 0}]),
        _valid_order_body(lineItems=[{"productId": "PRODUCT#p1", "quantity": -1}]),
        _valid_order_body(lineItems=[{"productId": "PRODUCT#p1", "quantity": True}]),
        _valid_order_body(lineItems=[{"productId": "PRODUCT#p1", "quantity": 1.5}]),
        _valid_order_body(customerName=" "),
        _valid_order_body(orderDate=""),
        _valid_order_body(customerPhone="12345"),
        _valid_order_body(customerPhone="1" * 65),
        _valid_order_body(customerPhone=5551234567),
        _valid_order_body(customerPhone=True),
        _valid_order_body(notes=123),
        _valid_order_body(notes=False),
        _valid_order_body(customerAddress="not-dict"),
        _valid_order_body(customerAddress={"street": 12, "city": "D", "state": "CO", "zipCode": "80202"}),
        _valid_order_body(customerAddress={"street": "1 A", "city": "D", "state": "CO", "zipCode": 80202}),
        _valid_order_body(customerAddress={"street": "1 A", "city": "D", "state": "CO", "zipCode": 80202}),
        _valid_order_body(customerAddress={"street": "1 A", "city": "D", "state": "CO", "zipCode": "802"}),
        _valid_order_body(customerAddress={"street": "1 A", "city": "D", "state": "CO", "zipCode": "abc80202"}),
        _valid_order_body(
            customerAddress={"street": "1 A", "city": "D", "state": "CO", "zipCode": "\uff18\uff10\uff12\uff10\uff12"}
        ),
        _valid_order_body(customerAddress={"street": "1 A", "city": "D", "state": "CO", "zipCode": "12345--6789"}),
    ):
        assert _call("POST", orders_url, bad)[0] == 400, bad

    from src.handlers import rest_public_orders

    assert rest_public_orders.ASCII_ZIP_RE is mod.ASCII_ZIP_RE
    for valid_zip in ("12345-6789", "123456789", "12345 6789"):
        assert (
            _call(
                "POST",
                orders_url,
                _valid_order_body(customerAddress={"street": "1 A", "city": "D", "state": "CO", "zipCode": valid_zip}),
            )[0]
            == 201
        )
    clean_addr = _call(
        "POST",
        orders_url,
        _valid_order_body(
            customerAddress={"street": " 1 Main ", "city": " D ", "state": " CO ", "zipCode": " 80202 ", "junk": 1}
        ),
    )
    assert clean_addr[0] == 201
    assert clean_addr[1]["customerAddress"] == {
        "street": "1 Main",
        "city": "D",
        "state": "CO",
        "zipCode": "80202",
    }

    for partial_in, partial_out in (
        ({"street": " 1 Main "}, {"street": "1 Main"}),
        ({"city": " Denver "}, {"city": "Denver"}),
        ({"state": " CO "}, {"state": "CO"}),
        ({"zipCode": " 80202 "}, {"zipCode": "80202"}),
        ({"zipCode": " 80202-1234 "}, {"zipCode": "80202-1234"}),
        ({"street": " ", "city": None, "zipCode": "80202"}, {"zipCode": "80202"}),
    ):
        p_code, p_data = _call("POST", orders_url, _valid_order_body(customerAddress=partial_in))
        assert p_code == 201 and p_data["customerAddress"] == partial_out

    for blank_addr in ({}, {"street": " ", "city": "", "state": None}):
        b_code, b_data = _call("POST", orders_url, _valid_order_body(customerAddress=blank_addr))
        assert b_code == 201 and "customerAddress" not in b_data
    assert _call("POST", orders_url, _valid_order_body(customerAddress={"zipCode": "12"}))[0] == 400

    assert _call("POST", orders_url, _valid_order_body(), sub=READER_SUB)[0] == 403
    assert _call("POST", orders_url, _valid_order_body(), sub=STRANGER_SUB)[0] == 404
    assert _call("POST", "/api/v1/campaigns/CAMPAIGN#missing/orders", _valid_order_body())[0] == 404

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#nocat", catalog_id=None)
    assert _call("POST", "/api/v1/campaigns/CAMPAIGN#nocat/orders", _valid_order_body())[0] == 400

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#gonecat", catalog_id="CATALOG#not-there")
    assert _call("POST", "/api/v1/campaigns/CAMPAIGN#gonecat/orders", _valid_order_body())[0] == 400

    _seed_catalog(ddb, "CATALOG#noprod-list", products="bad")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#badcatprod", catalog_id="CATALOG#noprod-list")
    assert _call("POST", "/api/v1/campaigns/CAMPAIGN#badcatprod/orders", _valid_order_body())[0] == 400

    _seed_catalog(
        ddb, "CATALOG#mixedprod", products=[123, {"priceCents": 100}, {"productId": "PRODUCT#only", "priceCents": 200}]
    )
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#mixedcat", catalog_id="CATALOG#mixedprod")
    assert (
        _call(
            "POST",
            "/api/v1/campaigns/CAMPAIGN#mixedcat/orders",
            _valid_order_body(lineItems=[{"productId": "PRODUCT#only", "quantity": 1}]),
        )[0]
        == 201
    )


def test_order_get_list_and_static_precedence(ddb: Any) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1")
    url = "/api/v1/campaigns/CAMPAIGN#c1/orders"
    created_ids = []
    for i in range(3):
        body = _valid_order_body(customerName=f"Buyer {i}")
        code, data = _call("POST", url, body)
        assert code == 201
        created_ids.append(data["orderId"])

    oid = created_ids[0]
    for sub in (OWNER_SUB, WRITER_SUB, READER_SUB):
        code, got = _call("GET", f"/api/v1/campaigns/orders/{oid}", sub=sub)
        assert code == 200 and got["orderId"] == oid
    assert _call("GET", f"/api/v1/campaigns/orders/{oid}", sub=STRANGER_SUB)[0] == 404
    assert _call("GET", "/api/v1/campaigns/orders/ORDER#c1#none")[0] == 404

    code_l, page1 = _call("GET", url, query={"limit": "2"})
    assert code_l == 200 and len(page1["orders"]) == 2 and page1["nextToken"]
    code_l2, page2 = _call("GET", url, query={"limit": "2", "nextToken": page1["nextToken"]})
    assert code_l2 == 200 and len(page2["orders"]) == 1 and page2["nextToken"] is None
    assert _call("GET", url, query={"limit": "0"})[0] == 400
    assert _call("GET", url, sub=READER_SUB)[0] == 200
    assert _call("GET", url, sub=STRANGER_SUB)[0] == 404
    assert _call("GET", "/api/v1/campaigns/CAMPAIGN#missing/orders")[0] == 404

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(mod.tables.orders, "get_item", lambda **kw: {})
    assert _call("GET", f"/api/v1/campaigns/orders/{oid}")[0] == 404
    monkeypatch.undo()

    direct = mod.get_order(_http_req(caller=None, sub=OWNER_SUB, path_params={"orderId": oid}))
    assert direct.status_code == 200


def test_update_order_status_fields_and_line_preservation(ddb: Any) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1", totalOrders=3, totalRevenueCents=5000)
    camp_oid = "ORDER#c1#pub1"
    existing_lines = [
        {
            "lineItemId": "LI#1",
            "productId": "PRODUCT#p1",
            "productName": "Thin Mints",
            "quantity": 5,
            "pricePerUnitCents": 500,
            "subtotalCents": 2500,
            "fulfilledQuantity": 2,
        },
        {
            "lineItemId": "LI#2",
            "productId": "PRODUCT#p1",
            "productName": "Thin Mints",
            "quantity": 3,
            "pricePerUnitCents": 500,
            "subtotalCents": 1500,
            "fulfilledQuantity": 0,
        },
        "corrupt-line",
    ]
    _seed_order_row(
        ddb,
        "CAMPAIGN#c1",
        camp_oid,
        line_items=existing_lines,
        total_cents=4000,
        orderSource="PUBLIC",
        status="NEW",
    )
    url = f"/api/v1/campaigns/orders/{camp_oid}"

    assert _call("PATCH", url, {"paymentMethod": None})[0] == 400
    assert _call("PATCH", url, {"status": None})[0] == 400
    assert _call("PATCH", url, {"status": "NEW"})[0] == 400
    assert _call("PATCH", url, {"totalAmount": 1})[0] == 400
    assert _call("PATCH", url, {"totalAmountCents": 1})[0] == 400

    ok_status = _call("PATCH", url, {"status": "CONFIRMED"}, sub=WRITER_SUB)
    assert ok_status[0] == 200
    assert ok_status[1]["status"] == "CONFIRMED"
    assert ok_status[1]["confirmedBy"] == WRITER_ACCOUNT and ok_status[1]["confirmedAt"]

    assert _call("PATCH", url, {"status": "CONFIRMED"})[0] == 400

    _seed_order_row(ddb, "CAMPAIGN#c1", "ORDER#c1#priv1", status="NEW")
    assert _call("PATCH", "/api/v1/campaigns/orders/ORDER#c1#priv1", {"status": "CONFIRMED"})[0] == 400

    names_cond: dict[str, str] = {}
    vals_cond: dict[str, Any] = {}
    cond = mod._order_update_condition({"status": "CONFIRMED"}, names_cond, vals_cond)
    assert "(attribute_not_exists(#status) OR #status <> :confirmed)" in cond
    assert names_cond["#status"] == "status"
    assert vals_cond[":confirmed"] == "CONFIRMED"

    text_patch = {
        "customerName": "Grace Hopper",
        "orderDate": "2026-06-01",
        "customerPhone": "555-999-0000",
        "customerAddress": {"street": "9 Navy Way", "city": "Arlington", "state": "VA", "zipCode": "22202"},
        "paymentMethod": "Check",
        "notes": "Updated note",
    }
    code_t, data_t = _call("PATCH", url, text_patch)
    assert code_t == 200
    assert data_t["customerName"] == "Grace Hopper" and data_t["customerPhone"] == "+15559990000"
    assert data_t["paymentMethod"] == "Check" and data_t["notes"] == "Updated note"
    assert data_t["lineItems"] == existing_lines
    assert data_t.get("fulfillmentVersion", 0) == 0

    assert _call("PATCH", url, {"customerPhone": ""})[1]["customerPhone"] is None
    assert _call("PATCH", url, {"customerPhone": None})[0] == 200
    assert _call("PATCH", url, {"customerPhone": "12"})[0] == 400
    assert _call("PATCH", url, {"customerName": " "})[0] == 400
    assert _call("PATCH", url, {"paymentMethod": "  "})[0] == 400
    assert _call("PATCH", url, {"paymentMethod": 42})[0] == 400
    assert _call("PATCH", url, {"notes": 99})[0] == 400
    assert _call("PATCH", url, {"notes": None})[0] == 200
    assert _call("PATCH", url, {"notes": "fresh note"})[1]["notes"] == "fresh note"
    assert _call("PATCH", url, {"customerPhone": 5559990000})[0] == 400
    assert _call("PATCH", url, {})[0] == 400
    assert _call("PATCH", url, {"nonMutable": "x"})[1]["message"] == "At least one field must be provided"
    assert _call("PATCH", url, {"orderDate": ""})[0] == 400
    partial_patch_code, partial_patch_data = _call("PATCH", url, {"customerAddress": {"street": "x"}})
    assert partial_patch_code == 200 and partial_patch_data["customerAddress"] == {"street": "x"}
    assert _call("PATCH", url, {"customerAddress": {"zipCode": "abc"}})[0] == 400
    assert _call("PATCH", url, {"customerAddress": {"city": 9}})[0] == 400
    assert _call("PATCH", url, {"customerAddress": "bad"})[0] == 400
    blank_cleared_code, blank_cleared = _call("PATCH", url, {"customerAddress": {"street": " ", "zipCode": ""}})
    assert blank_cleared_code == 200 and "customerAddress" not in blank_cleared
    _call("PATCH", url, {"customerAddress": {"city": "Denver"}})
    cleared_addr_code, cleared_addr = _call("PATCH", url, {"customerAddress": None})
    assert cleared_addr_code == 200
    assert "customerAddress" not in cleared_addr
    assert (
        "customerAddress"
        not in ddb.Table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": camp_oid})["Item"]
    )

    _seed_catalog(ddb, "CATALOG#cat-1")
    ddb.Table(CATALOGS_TABLE).update_item(
        Key={"catalogId": "CATALOG#cat-1"},
        UpdateExpression="SET products = :p",
        ExpressionAttributeValues={
            ":p": [
                {"productId": "PRODUCT#p1", "productName": "Thin Mints New", "priceCents": 600},
                {"productId": "PRODUCT#p2", "productName": "Caramel Corn", "priceCents": 700},
            ]
        },
    )

    new_lines = [
        {"lineItemId": "LI#1", "productId": "PRODUCT#p1", "quantity": 4},
        {"lineItemId": "LI#2", "productId": "PRODUCT#p1", "quantity": 1},
        {"productId": "PRODUCT#p2", "quantity": 3},
        {"productId": "PRODUCT#p1", "quantity": 1},
    ]
    code_l, updated_l = _call("PATCH", url, {"lineItems": new_lines})
    assert code_l == 200
    out_lines = updated_l["lineItems"]
    assert out_lines[0]["lineItemId"] == "LI#1" and out_lines[0]["fulfilledQuantity"] == 2
    assert out_lines[0]["pricePerUnitCents"] == 600 and out_lines[0]["subtotalCents"] == 2400
    assert out_lines[1]["lineItemId"] == "LI#2" and out_lines[1]["fulfilledQuantity"] == 0
    assert out_lines[2]["productName"] == "Caramel Corn" and out_lines[2]["subtotalCents"] == 2100
    assert out_lines[3]["fulfilledQuantity"] == 0 and len(out_lines[3]["lineItemId"]) > 10
    assert updated_l["fulfillmentVersion"] == 1
    assert (
        mod._to_int(Decimal("2")) == 2
        and mod._to_int(Decimal("1.5")) is None
        and mod._to_int(Decimal("NaN")) is None
        and mod._to_int("5") is None
    )
    expected_total = 4 * 600 + 1 * 600 + 3 * 700 + 1 * 600
    assert updated_l["totalAmountCents"] == expected_total
    row_camp = _get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#c1")
    assert int(row_camp["totalRevenueCents"]) == 5000 - 4000 + expected_total

    assert (
        _call("PATCH", url, {"lineItems": [{"lineItemId": "LI#1", "productId": "PRODUCT#p1", "quantity": 1}]})[0] == 409
    )
    assert (
        _call("PATCH", url, {"lineItems": [{"lineItemId": "LI#1", "productId": "PRODUCT#p1", "quantity": True}]})[0]
        == 400
    )
    assert (
        _call("PATCH", url, {"lineItems": [{"lineItemId": "LI#1", "productId": "PRODUCT#p1", "quantity": "2"}]})[0]
        == 400
    )
    assert (
        _call("PATCH", url, {"lineItems": [{"lineItemId": "LI#1", "productId": "PRODUCT#p1", "quantity": 0}]})[0] == 409
    )

    _seed_order_row(
        ddb,
        "CAMPAIGN#c1",
        "ORDER#c1#retired",
        line_items=[
            {
                "lineItemId": "LI#ret",
                "productId": "PRODUCT#retired",
                "productName": "Old Popcorn",
                "quantity": 2,
                "pricePerUnitCents": 1500,
                "subtotalCents": 3000,
                "fulfilledQuantity": 0,
            }
        ],
        total_cents=3000,
    )
    retired_url = "/api/v1/campaigns/orders/ORDER#c1#retired"
    ret_code, ret_data = _call(
        "PATCH",
        retired_url,
        {"lineItems": [{"lineItemId": "LI#ret", "productId": "PRODUCT#retired", "quantity": 3}]},
    )
    assert ret_code == 200
    assert ret_data["lineItems"][0]["pricePerUnitCents"] == 1500
    assert ret_data["lineItems"][0]["subtotalCents"] == 4500
    assert (
        _call(
            "PATCH",
            retired_url,
            {"lineItems": [{"lineItemId": "LI#ret", "productId": "PRODUCT#unknown", "quantity": 1}]},
        )[0]
        == 400
    )
    assert _call("PATCH", retired_url, {"lineItems": [{"productId": "PRODUCT#unknown", "quantity": 1}]})[0] == 400
    for bad_lid in ("", "   ", 123, True):
        assert (
            _call("PATCH", url, {"lineItems": [{"lineItemId": bad_lid, "productId": "PRODUCT#p1", "quantity": 3}]})[0]
            == 400
        )
    assert (
        _call(
            "PATCH",
            url,
            {
                "lineItems": [
                    {"lineItemId": "LI#2", "productId": "PRODUCT#p1", "quantity": 1},
                    {"lineItemId": "LI#2", "productId": "PRODUCT#p1", "quantity": 2},
                ]
            },
        )[0]
        == 400
    )
    assert (
        _call("PATCH", url, {"lineItems": [{"lineItemId": "LI#unknown", "productId": "PRODUCT#p1", "quantity": 1}]})[0]
        == 400
    )
    code_pre, pre_res = _call(
        "PATCH",
        url,
        {
            "lineItems": [
                {"productId": "PRODUCT#p1", "quantity": 5},
                {"lineItemId": "LI#1", "productId": "PRODUCT#p1", "quantity": 5},
            ]
        },
    )
    assert code_pre == 200
    assert pre_res["lineItems"][1]["lineItemId"] == "LI#1"
    assert pre_res["lineItems"][0]["lineItemId"] != "LI#1"
    prod_change_fulfilled = _call(
        "PATCH",
        url,
        {"lineItems": [{"lineItemId": "LI#1", "productId": "PRODUCT#p2", "quantity": 5}]},
    )
    assert prod_change_fulfilled[0] == 409
    assert prod_change_fulfilled[1]["message"] == "Cannot change productId on a line item with fulfilled quantity"
    prod_change_unfulfilled = _call(
        "PATCH",
        url,
        {
            "lineItems": [
                {"lineItemId": "LI#2", "productId": "PRODUCT#p2", "quantity": 2},
                {"lineItemId": "LI#1", "productId": "PRODUCT#p1", "quantity": 5},
            ]
        },
    )
    assert prod_change_unfulfilled[0] == 200 and prod_change_unfulfilled[1]["lineItems"][0]["productId"] == "PRODUCT#p2"

    _seed_order_row(
        ddb,
        "CAMPAIGN#c1",
        "ORDER#c1#no-li-id",
        line_items=[{"productId": "PRODUCT#p1", "quantity": 2, "fulfilledQuantity": 0}],
    )
    no_lid_upd = _call(
        "PATCH",
        "/api/v1/campaigns/orders/ORDER#c1#no-li-id",
        {"lineItems": [{"productId": "PRODUCT#p1", "quantity": 3}]},
    )
    assert no_lid_upd[0] == 200 and len(no_lid_upd[1]["lineItems"][0]["lineItemId"]) > 10
    assert _call("PATCH", url, {"lineItems": [{"productId": "PRODUCT#p2", "quantity": 1}]})[0] == 409
    assert _call("PATCH", url, {"lineItems": []})[0] == 400
    assert _call("PATCH", url, {"lineItems": [{"productId": "PRODUCT#nope", "quantity": 1}]})[0] == 400

    _seed_order_row(ddb, "CAMPAIGN#c1", "ORDER#c1#no-key", total_cents=None)
    missing_total_upd = _call(
        "PATCH", "/api/v1/campaigns/orders/ORDER#c1#no-key", {"lineItems": [{"productId": "PRODUCT#p2", "quantity": 1}]}
    )
    assert missing_total_upd[0] == 409
    _seed_order_row(ddb, "CAMPAIGN#c1", "ORDER#c1#zero-total", total_cents=700)
    ok_zero_delta = _call(
        "PATCH",
        "/api/v1/campaigns/orders/ORDER#c1#zero-total",
        {"lineItems": [{"productId": "PRODUCT#p2", "quantity": 1}]},
    )
    assert ok_zero_delta[0] == 200

    assert _call("PATCH", url, {"lineItems": [{"productId": "PRODUCT#p2", "quantity": 1}]}, sub=READER_SUB)[0] == 403
    assert _call("PATCH", url, {"lineItems": [{"productId": "PRODUCT#p2", "quantity": 1}]}, sub=STRANGER_SUB)[0] == 404
    assert _call("PATCH", "/api/v1/campaigns/orders/ORDER#none", {})[0] == 404

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c-del")
    _seed_order_row(ddb, "CAMPAIGN#c-del", "ORDER#c-del#o1")
    ddb.Table(CAMPAIGNS_TABLE).delete_item(Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c-del"})
    assert (
        _call(
            "PATCH",
            "/api/v1/campaigns/orders/ORDER#c-del#o1",
            {"lineItems": [{"productId": "PRODUCT#p1", "quantity": 1}]},
        )[0]
        == 404
    )


def test_delete_order_guards_and_counters(ddb: Any) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1", totalOrders=2, totalRevenueCents=2000)

    _seed_order_row(
        ddb, "CAMPAIGN#c1", "ORDER#c1#ok", total_cents=1500, line_items=[{"productId": "PRODUCT#p1", "quantity": 1}]
    )
    code, body = _call("DELETE", "/api/v1/campaigns/orders/ORDER#c1#ok", sub=WRITER_SUB)
    assert code == 200 and body == {"deleted": True}
    row_c = _get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#c1")
    assert int(row_c["totalOrders"]) == 1 and int(row_c["totalRevenueCents"]) == 500

    _seed_order_row(ddb, "CAMPAIGN#c1", "ORDER#c1#uc", unit_campaign_id="uc-1")
    assert _call("DELETE", "/api/v1/campaigns/orders/ORDER#c1#uc")[0] == 409

    _seed_order_row(
        ddb, "CAMPAIGN#c1", "ORDER#c1#ful", line_items=[{"productId": "PRODUCT#p1", "fulfilledQuantity": 3}]
    )
    assert _call("DELETE", "/api/v1/campaigns/orders/ORDER#c1#ful")[0] == 409

    _seed_order_row(ddb, "CAMPAIGN#c1", "ORDER#c1#no-list", line_items="not-list")
    assert _call("DELETE", "/api/v1/campaigns/orders/ORDER#c1#no-list")[0] == 200

    _seed_order_row(ddb, "CAMPAIGN#c1", "ORDER#c1#auth")
    assert _call("DELETE", "/api/v1/campaigns/orders/ORDER#c1#auth", sub=READER_SUB)[0] == 403
    assert _call("DELETE", "/api/v1/campaigns/orders/ORDER#c1#auth", sub=STRANGER_SUB)[0] == 404
    assert _call("DELETE", "/api/v1/campaigns/orders/ORDER#missing")[0] == 404


def test_strict_iam_scope_no_scan_and_write_tables(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1", is_public=True, catalog_type="ADMIN_MANAGED")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1")

    calls: list[tuple[str, str]] = []
    orig = botocore.client.BaseClient._make_api_call

    def _recording(self: Any, operation_name: str, api_params: dict[str, Any]) -> Any:
        table_name = api_params.get("TableName", "") if isinstance(api_params, dict) else ""
        if operation_name in ("BatchWriteItem", "BatchGetItem") and isinstance(api_params, dict):
            req_items = api_params.get("RequestItems", {})
            for tbl_name in req_items:
                calls.append((operation_name, tbl_name))
        else:
            calls.append((operation_name, table_name))
        if operation_name == "TransactWriteItems" and isinstance(api_params, dict):
            for entry in api_params.get("TransactItems", []):
                for action in ("Put", "Update", "Delete", "ConditionCheck"):
                    if action in entry:
                        calls.append((f"Transact:{action}", entry[action]["TableName"]))
        return orig(self, operation_name, api_params)

    monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", _recording)

    from src.handlers import rest_catalogs

    def _call_cat(method: str, path: str, body: Any = None) -> dict[str, Any]:
        return rest_catalogs.lambda_handler(
            {
                "httpMethod": method,
                "path": path,
                "headers": {"content-type": "application/json", "x-requested-with": "fetch"},
                "requestContext": {"authorizer": {"claims": {"sub": OWNER_SUB, "token_use": "id", "mfa": True}}},
                "body": json.dumps(body) if body is not None else "",
            },
            None,
        )

    _call_cat("GET", "/api/v1/catalogs/managed")
    _call_cat("GET", "/api/v1/catalogs/mine")
    _call_cat("GET", "/api/v1/catalogs/in-use")
    _call_cat("GET", "/api/v1/catalogs/CATALOG#cat-1")
    post_resp = _call_cat(
        "POST", "/api/v1/catalogs", {"catalogName": "C2", "products": [{"productName": "P", "priceCents": 100}]}
    )
    cat_id = json.loads(post_resp["body"])["catalogId"]
    _call_cat("PUT", f"/api/v1/catalogs/{cat_id}", {"products": [{"productName": "P2", "priceCents": 200}]})
    _call_cat("DELETE", f"/api/v1/catalogs/{cat_id}")

    cat_allowed_read_tables = {
        "kernelworx-accounts-ue1-dev",
        "kernelworx-profiles-v2-ue1-dev",
        "kernelworx-shares-ue1-dev",
        "kernelworx-campaigns-v2-ue1-dev",
        "kernelworx-orders-v2-ue1-dev",
        "kernelworx-catalogs-ue1-dev",
        "kernelworx-units-ue1-dev",
    }
    cat_writes = []
    for op, tbl in calls:
        assert op != "Scan"
        if op in ("GetItem", "Query", "BatchGetItem"):
            assert tbl in cat_allowed_read_tables, (op, tbl)
        else:
            cat_writes.append((op, tbl))
    assert all(op in ("PutItem", "UpdateItem") and tbl == "kernelworx-catalogs-ue1-dev" for op, tbl in cat_writes)

    calls.clear()
    cid = _seed_and_return_campaign_id(ddb)
    _call("POST", f"/api/v1/campaigns/{cid}/orders", _valid_order_body())
    _, ord_data = _call("GET", f"/api/v1/campaigns/{cid}/orders")
    oid = ord_data["orders"][0]["orderId"]
    _call("PATCH", f"/api/v1/campaigns/orders/{oid}", {"lineItems": [{"productId": "PRODUCT#p1", "quantity": 2}]})
    _call("DELETE", f"/api/v1/campaigns/orders/{oid}")
    _call("POST", f"/api/v1/campaigns/{cid}/orders", _valid_order_body())
    _call("PATCH", f"/api/v1/campaigns/{cid}", {"isActive": False})
    _call("DELETE", f"/api/v1/campaigns/{cid}")
    _call("PUT", f"/api/v1/campaigns/{cid}/public-settings", {"enabled": False})

    camp_read_tables = {
        "kernelworx-campaigns-v2-ue1-dev",
        "kernelworx-orders-v2-ue1-dev",
        "kernelworx-profiles-v2-ue1-dev",
        "kernelworx-shares-ue1-dev",
        "kernelworx-catalogs-ue1-dev",
        "kernelworx-accounts-ue1-dev",
        "kernelworx-units-ue1-dev",
        "kernelworx-unit-campaign-ledger-ue1-dev",
    }
    camp_write_tables = {
        "kernelworx-campaigns-v2-ue1-dev",
        "kernelworx-orders-v2-ue1-dev",
        "kernelworx-profiles-v2-ue1-dev",
    }
    for op, tbl in calls:
        assert op != "Scan"
        if op in ("GetItem", "Query", "BatchGetItem"):
            assert tbl in camp_read_tables, (op, tbl)
        elif op == "BatchWriteItem":
            assert tbl == ORDERS_TABLE
        elif op.startswith("Transact:"):
            assert tbl in camp_write_tables, (op, tbl)
        elif op == "TransactWriteItems":
            assert tbl == ""
        else:
            assert op in ("PutItem", "UpdateItem", "DeleteItem") and tbl in camp_write_tables, (op, tbl)


def _seed_and_return_campaign_id(ddb: Any) -> str:
    resp = _call(
        "POST",
        "/api/v1/campaigns",
        {"profileId": "PROFILE#p1", "campaignName": "Scope", "campaignYear": 2026, "catalogId": "CATALOG#cat-1"},
    )
    return str(resp[1]["campaignId"])


def test_create_order_payment_method_required_non_blank(ddb: Any) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1")
    url = "/api/v1/campaigns/CAMPAIGN#c1/orders"

    missing = _valid_order_body()
    missing.pop("paymentMethod")
    bad_bodies = [
        missing,
        _valid_order_body(paymentMethod=""),
        _valid_order_body(paymentMethod="   "),
        _valid_order_body(paymentMethod=None),
        _valid_order_body(paymentMethod=123),
        _valid_order_body(paymentMethod=True),
        _valid_order_body(paymentMethod=["Cash"]),
    ]
    for body in bad_bodies:
        status, data = _call("POST", url, body)
        assert status == 400, body
        assert data["errorCode"] == "INVALID_INPUT"
        assert data["message"] == "paymentMethod is required"

    ok_status, ok_data = _call("POST", url, _valid_order_body(paymentMethod="  Check  "))
    assert ok_status == 201 and ok_data["paymentMethod"] == "Check"


@pytest.mark.parametrize("action", ["create", "update", "delete"])
def test_order_counter_updates_do_not_upsert_deleted_campaign(
    ddb: Any, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    _seed_collaborators(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    cid = f"CAMPAIGN#race-{action}"
    oid = f"ORDER#race-{action}#o1"
    _seed_campaign(ddb, "PROFILE#p1", cid, totalOrders=2, totalRevenueCents=2000)
    if action != "create":
        _seed_order_row(ddb, cid, oid, total_cents=1000)

    orig_commit = mod.TransactUnitOfWork.commit

    def _commit_after_campaign_delete(self: Any, **kwargs: Any) -> Any:
        ddb.Table(CAMPAIGNS_TABLE).delete_item(Key={"profileId": "PROFILE#p1", "campaignId": cid})
        return orig_commit(self, **kwargs)

    monkeypatch.setattr(mod.TransactUnitOfWork, "commit", _commit_after_campaign_delete)

    if action == "create":
        status, body = _call("POST", f"/api/v1/campaigns/{cid}/orders", _valid_order_body())
    elif action == "update":
        status, body = _call(
            "PATCH", f"/api/v1/campaigns/orders/{oid}", {"lineItems": [{"productId": "PRODUCT#p1", "quantity": 3}]}
        )
    else:
        status, body = _call("DELETE", f"/api/v1/campaigns/orders/{oid}")

    assert status == 409, body
    assert body["errorCode"] == "CONFLICT"
    assert _get_campaign_row(ddb, "PROFILE#p1", cid) == {}
    remaining_orders = ddb.Table(ORDERS_TABLE).query(
        KeyConditionExpression="campaignId = :c", ExpressionAttributeValues={":c": cid}
    )["Items"]
    if action == "create":
        assert remaining_orders == []
    else:
        assert len(remaining_orders) == 1 and int(remaining_orders[0]["totalAmountCents"]) == 1000


def test_create_campaign_profile_delete_race_does_not_create_ghost_profile(
    ddb: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")

    orig_commit = mod.TransactUnitOfWork.commit

    def _commit_after_profile_delete(self: Any, **kwargs: Any) -> Any:
        ddb.Table(PROFILES_TABLE).delete_item(Key={"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#p1"})
        return orig_commit(self, **kwargs)

    monkeypatch.setattr(mod.TransactUnitOfWork, "commit", _commit_after_profile_delete)
    status, body = _call(
        "POST",
        "/api/v1/campaigns",
        {"profileId": "PROFILE#p1", "campaignName": "Race", "campaignYear": 2026, "catalogId": "CATALOG#cat-1"},
    )
    assert status == 409 and body["errorCode"] == "CONFLICT"
    assert _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1") == {}
    camps = ddb.Table(CAMPAIGNS_TABLE).query(
        KeyConditionExpression="profileId = :p", ExpressionAttributeValues={":p": "PROFILE#p1"}
    )["Items"]
    assert camps == []


@pytest.mark.parametrize("mode", ["set", "remove"])
def test_refresh_latest_campaign_profile_delete_race_blocks_ghost_upsert(
    ddb: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1", latestCampaignId="CAMPAIGN#c1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1", is_active=True, created_at="2026-01-01T00:00:00Z")
    if mode == "set":
        _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c2", is_active=True, created_at="2026-03-01T00:00:00Z")

    orig_update_item = mod.tables.profiles.update_item
    seen_conditions: list[Any] = []

    def _delete_then_update(**kwargs: Any) -> Any:
        seen_conditions.append(kwargs.get("ConditionExpression"))
        ddb.Table(PROFILES_TABLE).delete_item(Key={"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#p1"})
        return orig_update_item(**kwargs)

    monkeypatch.setattr(mod.tables.profiles, "update_item", _delete_then_update)
    status, body = _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"isActive": False})
    assert status == 409 and body["errorCode"] == "CONFLICT"
    assert _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1") == {}
    assert seen_conditions == ["attribute_exists(profileId)"]


def test_profile_owner_resolution_stale_gsi_and_missing_profile(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")

    orig_query = mod.tables.profiles.query
    calls = {"count": 0}

    def _stale_first_gsi(**kwargs: Any) -> dict[str, Any]:
        if kwargs.get("IndexName") == "profileId-index":
            calls["count"] += 1
            if calls["count"] == 1:
                return {"Items": [{"ownerAccountId": "ACCOUNT#stale-owner", "profileId": "PROFILE#p1"}]}
        return orig_query(**kwargs)

    monkeypatch.setattr(mod.tables.profiles, "query", _stale_first_gsi)
    status, data = _call(
        "POST",
        "/api/v1/campaigns",
        {"profileId": "PROFILE#p1", "campaignName": "StaleGSI", "campaignYear": 2026, "catalogId": "CATALOG#cat-1"},
    )
    assert status == 201
    assert _get_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")["latestCampaignId"] == data["campaignId"]
    assert _get_profile(ddb, "ACCOUNT#stale-owner", "PROFILE#p1") == {}

    assert mod._consistent_profile(None, "PROFILE#p1") is None
    assert mod._consistent_profile("", "PROFILE#p1") is None

    monkeypatch.setattr(mod, "_profile_owner_key", lambda pid: "ACCOUNT#ghost-owner")
    with pytest.raises(AppError) as exc:
        mod._verified_profile_owner("PROFILE#p1")
    assert exc.value.error_code == "NOT_FOUND"


def test_profile_latest_campaign_update_non_conditional_client_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(**kwargs: Any) -> Any:
        raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "UpdateItem")

    monkeypatch.setattr(mod.tables.profiles, "update_item", _boom)
    with pytest.raises(ClientError):
        mod._update_profile_latest_campaign(
            {"ownerAccountId": OWNER_ACCOUNT, "profileId": "PROFILE#p1"}, "REMOVE latestCampaignId"
        )


def test_delete_campaign_custody_checks_and_delete_verification(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    ledger_table = ddb.Table("kernelworx-unit-campaign-ledger-ue1-dev")

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#cust-cid")
    ledger_table.put_item(
        Item={
            "pk": "UC#other",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#cust-cid",
            "withScoutQty": 2,
        }
    )
    code1, body1 = _call("DELETE", "/api/v1/campaigns/CAMPAIGN#cust-cid")
    assert code1 == 409 and body1["message"] == "Cannot delete campaign with Scout custody inventory balance"
    assert body1["error"]["details"]["subcode"] == "SCOUT_CUSTODY_NONZERO"

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#cust-nocid")
    ledger_table.put_item(
        Item={
            "pk": "UC#other",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p2",
            "profileId": "PROFILE#p1",
            "withScoutQty": 1,
        }
    )
    assert _call("DELETE", "/api/v1/campaigns/CAMPAIGN#cust-nocid")[0] == 409

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#cust-uc", unitCampaignId="uc-linked")
    ledger_table.put_item(
        Item={
            "pk": "UC#uc-linked",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p3",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#different",
            "withScoutQty": 4,
        }
    )
    assert _call("DELETE", "/api/v1/campaigns/CAMPAIGN#cust-uc")[0] == 409

    ledger_table.delete_item(Key={"pk": "UC#other", "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1"})
    ledger_table.delete_item(Key={"pk": "UC#other", "sk": "CUSTODY#PROFILE#p1#PRODUCT#p2"})
    ledger_table.delete_item(Key={"pk": "UC#uc-linked", "sk": "CUSTODY#PROFILE#p1#PRODUCT#p3"})

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#cust-ok")
    ledger_table.put_item(
        Item={
            "pk": "UC#other",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#zero",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#cust-ok",
            "withScoutQty": 0,
        }
    )
    ledger_table.put_item(
        Item={
            "pk": "UC#unrelated",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#other",
            "profileId": "PROFILE#p1",
            "campaignId": "CAMPAIGN#different",
            "withScoutQty": 5,
        }
    )
    ledger_table.put_item(
        Item={
            "pk": "UC#other",
            "sk": "ALLOC#PROFILE#p1#PRODUCT#non_custody",
            "profileId": "PROFILE#p1",
            "withScoutQty": 9,
        }
    )
    ok_del, ok_body = _call("DELETE", "/api/v1/campaigns/CAMPAIGN#cust-ok")
    assert ok_del == 200 and ok_body == {"deleted": True}

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#cust-stale")
    seen_ledger_gets: list[dict[str, Any]] = []
    orig_ledger_get = mod.tables.unit_campaign_ledger.get_item

    def _stale_zero_get(**kwargs: Any) -> dict[str, Any]:
        seen_ledger_gets.append(dict(kwargs))
        return {"Item": {**kwargs["Key"], "withScoutQty": 0}}

    with (
        pytest.MonkeyPatch.context() as mp,
    ):
        mp.setattr(
            "src.storage.unit_ledger.query_all_items",
            lambda table, kwargs: (
                [
                    {
                        "pk": "UC#stale",
                        "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1",
                        "profileId": "PROFILE#p1",
                        "campaignId": "CAMPAIGN#cust-stale",
                        "withScoutQty": 3,
                    }
                ]
                if table is mod.tables.unit_campaign_ledger
                else []
            ),
        )
        mp.setattr("src.storage.unit_ledger.tables.unit_campaign_ledger.get_item", _stale_zero_get)
        stale_code, stale_body = _call("DELETE", "/api/v1/campaigns/CAMPAIGN#cust-stale")
    assert stale_code == 200 and stale_body == {"deleted": True}
    assert seen_ledger_gets == [
        {"Key": {"pk": "UC#stale", "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1"}, "ConsistentRead": True}
    ]

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#cust-gone")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "src.storage.unit_ledger.query_all_items",
            lambda table, kwargs: (
                [
                    {
                        "pk": "UC#gone",
                        "sk": "CUSTODY#PROFILE#p1#PRODUCT#p2",
                        "profileId": "PROFILE#p1",
                        "campaignId": "CAMPAIGN#cust-gone",
                        "withScoutQty": 2,
                    }
                ]
                if table is mod.tables.unit_campaign_ledger
                else []
            ),
        )
        mp.setattr("src.storage.unit_ledger.tables.unit_campaign_ledger.get_item", lambda **_kwargs: {})
        gone_code, gone_body = _call("DELETE", "/api/v1/campaigns/CAMPAIGN#cust-gone")
    assert gone_code == 200 and gone_body == {"deleted": True}
    assert orig_ledger_get is not None

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#del-spies")
    _seed_order_row(ddb, "CAMPAIGN#del-spies", "ORDER#del-spies#1")
    order_verify_calls: list[Any] = []
    camp_verify_calls: list[Any] = []
    monkeypatch.setattr(mod, "_verify_order_keys_deleted", lambda rows: order_verify_calls.append(rows))
    monkeypatch.setattr(mod, "_verify_campaign_deleted", lambda pid, cid: camp_verify_calls.append((pid, cid)))
    assert _call("DELETE", "/api/v1/campaigns/CAMPAIGN#del-spies")[0] == 200
    assert len(order_verify_calls) == 1 and len(order_verify_calls[0]) == 1
    assert camp_verify_calls == [("PROFILE#p1", "CAMPAIGN#del-spies")]


def test_order_views_strip_receipt_token_and_order_token_binding(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1", publicOrders={"token": "po-tok"}, publicOrderCount=9)
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c2")
    _seed_order_row(ddb, "CAMPAIGN#c1", "ORDER#c1#r1", receiptToken="top-secret-receipt")
    _seed_order_row(ddb, "CAMPAIGN#c2", "ORDER#c2#r2")

    _, got = _call("GET", "/api/v1/campaigns/orders/ORDER#c1#r1")
    assert "receiptToken" not in got

    _, listed = _call("GET", "/api/v1/campaigns/CAMPAIGN#c1/orders")
    assert "receiptToken" not in listed["orders"][0]

    _, camp = _call("GET", "/api/v1/campaigns/CAMPAIGN#c1")
    assert "publicOrders" not in camp and "publicOrderCount" not in camp
    patched, payload_data = _call("PATCH", "/api/v1/campaigns/CAMPAIGN#c1", {"campaignName": "No public blob"})
    assert patched == 200 and "publicOrders" not in payload_data and "publicOrderCount" not in payload_data

    c1_page = _call("GET", "/api/v1/campaigns/CAMPAIGN#c1/orders", query={"limit": "1"})
    assert c1_page[1]["nextToken"] is None
    _seed_order_row(ddb, "CAMPAIGN#c1", "ORDER#c1#r3")
    page1 = _call("GET", "/api/v1/campaigns/CAMPAIGN#c1/orders", query={"limit": "1"})[1]
    tok = page1["nextToken"]
    assert tok
    assert _call("GET", "/api/v1/campaigns/CAMPAIGN#c2/orders", query={"nextToken": tok})[0] == 400

    def _b64(obj: Any) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode()

    bad_orders_tokens = [
        {"campaignId": "CAMPAIGN#c1", "orderId": ""},
        {"campaignId": "CAMPAIGN#c1", "orderId": 99},
        {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#c1#r1", "profileId": "PROFILE#p1"},
        {"campaignId": "", "orderId": "ORDER#c1#r1"},
    ]
    for payload in bad_orders_tokens:
        assert _call("GET", "/api/v1/campaigns/CAMPAIGN#c1/orders", query={"nextToken": _b64(payload)})[0] == 400


def test_public_settings_paused_campaign_with_enabled_blob_can_rotate_and_edit_methods(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(
        ddb,
        "PROFILE#p1",
        "CAMPAIGN#paused-enabled",
        is_active=False,
        publicOrders={
            "enabled": True,
            "token": "keep-tok",
            "allowedPaymentMethods": ["Cash"],
            "ackVersion": 1,
        },
    )
    url = "/api/v1/campaigns/CAMPAIGN#paused-enabled/public-settings"
    methods_update = _call("PUT", url, {"enabled": True, "allowedPaymentMethods": ["Check"]})
    assert methods_update[0] == 200 and methods_update[1]["allowedPaymentMethods"] == ["Check"]
    rotated = _call("PUT", url, {"enabled": True, "rotateToken": True})
    assert rotated[0] == 200 and rotated[1]["shareToken"] != "keep-tok"


@pytest.mark.parametrize(
    "raw_date,expected_stored,expected_prefix",
    [
        (" 2026-05-01 ", "2026-05-01", "2026-05-01T00:00:00.000000Z"),
        ("2026-05-01T10:30:00Z", "2026-05-01T10:30:00Z", "2026-05-01T10:30:00.000000Z"),
        ("2026-05-01T10:30:00+02:00", "2026-05-01T10:30:00+02:00", "2026-05-01T08:30:00.000000Z"),
        ("2026-05-01T08:30:00.123-05:00", "2026-05-01T08:30:00.123-05:00", "2026-05-01T13:30:00.123000Z"),
        ("2026-05-01T08:30:00-0500", "2026-05-01T08:30:00-0500", "2026-05-01T13:30:00.000000Z"),
        ("2026-05-01T08:30:00", "2026-05-01T08:30:00", "2026-05-01T08:30:00.000000Z"),
    ],
)
def test_order_date_normalization_and_sort_key(
    ddb: Any, raw_date: str, expected_stored: str, expected_prefix: str
) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1")
    orders_url = "/api/v1/campaigns/CAMPAIGN#c1/orders"

    code, created = _call("POST", orders_url, _valid_order_body(orderDate=raw_date))
    assert code == 201
    assert created["orderDate"] == expected_stored
    assert created["orderSortKey"] == f"{expected_prefix}#{created['orderId']}"

    patch_code, patched = _call(
        "PATCH",
        f"/api/v1/campaigns/orders/{created['orderId']}",
        {"orderDate": "2026-06-02T03:04:05+02:00"},
    )
    assert patch_code == 200
    assert patched["orderDate"] == "2026-06-02T03:04:05+02:00"
    assert patched["orderSortKey"] == f"2026-06-02T01:04:05.000000Z#{created['orderId']}"


def test_order_date_invalid_values_rejected(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1")
    orders_url = "/api/v1/campaigns/CAMPAIGN#c1/orders"
    _, created = _call("POST", orders_url, _valid_order_body())
    patch_url = f"/api/v1/campaigns/orders/{created['orderId']}"

    for bad_date in (
        "",
        "   ",
        None,
        123,
        True,
        "2026-02-30",
        "2026-13-01",
        "2026-13-01T10:00:00Z",
        "not-a-date",
        "2026-05-01 10:00:00",
        "2026-05-01T25:00:00Z",
        "2026-05-01T10:00",
        "2026/05/01",
    ):
        post_code, post_body = _call("POST", orders_url, _valid_order_body(orderDate=bad_date))
        assert post_code == 400 and post_body["message"] == "orderDate must be a valid ISO-8601 date"
        patch_code, patch_body = _call("PATCH", patch_url, {"orderDate": bad_date})
        assert patch_code == 400 and patch_body["message"] == "orderDate must be a valid ISO-8601 date"

    assert _call("PATCH", patch_url, {"lineItems": ["not-a-dict"]})[0] == 400
    assert (
        _call("PATCH", patch_url, {"lineItems": [{"lineItemId": None, "productId": "PRODUCT#p1", "quantity": 1}]})[0]
        == 200
    )


def test_update_campaign_remove_fields_and_catalog_join_guard(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_catalog(ddb, "CATALOG#cat-2")
    _seed_campaign(
        ddb,
        "PROFILE#p1",
        "CAMPAIGN#c-clear",
        startDate="2026-03-01",
        endDate="2026-04-01",
        unitType="Troop",
        unitNumber=7,
        city="Denver",
        state="CO",
    )
    url = "/api/v1/campaigns/CAMPAIGN#c-clear"

    code_only, data_only = _call("PATCH", url, {"startDate": None})
    assert code_only == 200
    assert "startDate" not in data_only and "startDate" not in _get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#c-clear")
    assert data_only["endDate"] == "2026-04-01" and data_only["updatedAt"]

    all_clear = {f: None for f in ("startDate", "endDate", "unitType", "unitNumber", "city", "state")}
    code_all, data_all = _call("PATCH", url, all_clear)
    assert code_all == 200
    for field in all_clear:
        assert field not in data_all and field not in _get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#c-clear")

    assert _call("PATCH", url, {"city": "Boulder", "state": "CO"})[0] == 400
    code_mix, data_mix = _call("PATCH", url, {"startDate": "   ", "endDate": "2026-04-01", "campaignName": "Mixed"})
    assert (
        code_mix == 200
        and "startDate" not in data_mix
        and data_mix["endDate"] == "2026-04-01"
        and data_mix["campaignName"] == "Mixed"
    )
    _call("PATCH", url, {"unitType": "Pack", "unitNumber": 5, "city": "Boulder", "state": "CO"})
    blank_clear = _call("PATCH", url, {"unitType": "", "unitNumber": None, "city": "   ", "state": ""})
    assert blank_clear[0] == 200
    for field in ("unitType", "unitNumber", "city", "state"):
        assert field not in blank_clear[1] and field not in _get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#c-clear")

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#c-clear", "sk": "GUARD", "activeUnitCampaignId": "uc-1"}
    )
    joined_code, joined_body = _call("PATCH", url, {"catalogId": "CATALOG#cat-2"})
    assert joined_code == 409 and joined_body["errorCode"] == "CONFLICT"
    assert joined_body["message"] == "Cannot change catalogId while campaign is joined to a Unit Campaign"
    assert _call("PATCH", url, {"catalogId": "CATALOG#cat-1"})[0] == 200

    ddb.Table(UNITS_TABLE).put_item(
        Item={"pk": "CAMPAIGN_JOIN#CAMPAIGN#c-clear", "sk": "GUARD", "activeUnitCampaignId": None}
    )
    assert _call("PATCH", url, {"catalogId": "CATALOG#cat-2"})[0] == 200

    # _delete_campaign_impl must query orders with ConsistentRead=True.
    seen_order_queries: list[dict[str, Any]] = []
    orig_query_all = mod.query_all_items

    def _recording_query_all(table: Any, kwargs: dict[str, Any]) -> list[dict[str, Any]]:
        if table is mod.tables.orders:
            seen_order_queries.append(dict(kwargs))
        return orig_query_all(table, kwargs)

    monkeypatch.setattr(mod, "query_all_items", _recording_query_all)
    assert _call("DELETE", url)[0] == 200
    assert seen_order_queries and seen_order_queries[0].get("ConsistentRead") is True


def test_update_campaign_condition_failure_mapping(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c-cond", startDate="2026-03-01")
    url = "/api/v1/campaigns/CAMPAIGN#c-cond"

    orig_update = mod.tables.campaigns.update_item
    seen_kwargs: list[dict[str, Any]] = []

    def _delete_then_update(**kwargs: Any) -> Any:
        seen_kwargs.append(kwargs)
        ddb.Table(CAMPAIGNS_TABLE).delete_item(Key={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c-cond"})
        return orig_update(**kwargs)

    monkeypatch.setattr(mod.tables.campaigns, "update_item", _delete_then_update)
    code_race, body_race = _call("PATCH", url, {"startDate": None})
    assert code_race == 404 and body_race["errorCode"] == "NOT_FOUND" and body_race["message"] == "Campaign not found"
    assert seen_kwargs[0]["ConditionExpression"] == "attribute_exists(campaignId)"

    def _throttled(**kwargs: Any) -> Any:
        raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "UpdateItem")

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c-cond", startDate="2026-03-01")
    monkeypatch.setattr(mod.tables.campaigns, "update_item", _throttled)
    with pytest.raises(ClientError):
        mod.update_campaign(_http_req(path_params={"campaignId": "CAMPAIGN#c-cond"}, body={"campaignName": "X"}))


@pytest.mark.parametrize("mutation", ["total", "version"])
@pytest.mark.parametrize("action", ["update", "delete"])
def test_order_optimistic_conditions_block_concurrent_changes(
    ddb: Any, monkeypatch: pytest.MonkeyPatch, action: str, mutation: str
) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1", totalOrders=1, totalRevenueCents=1000)
    oid = "ORDER#c1#race"
    _seed_order_row(ddb, "CAMPAIGN#c1", oid, total_cents=1000, fulfillmentVersion=2)
    order_url = f"/api/v1/campaigns/orders/{oid}"
    orig_commit = mod.TransactUnitOfWork.commit

    def _mutate_then_commit(self: Any, **kwargs: Any) -> Any:
        attr = "totalAmountCents" if mutation == "total" else "fulfillmentVersion"
        ddb.Table(ORDERS_TABLE).update_item(
            Key={"campaignId": "CAMPAIGN#c1", "orderId": oid},
            UpdateExpression=f"SET {attr} = :v",
            ExpressionAttributeValues={":v": 777},
        )
        return orig_commit(self, **kwargs)

    monkeypatch.setattr(mod.TransactUnitOfWork, "commit", _mutate_then_commit)
    if action == "update":
        code, body = _call("PATCH", order_url, {"notes": "changed"})
    else:
        code, body = _call("DELETE", order_url)
    assert code == 409 and body["errorCode"] == "CONFLICT"
    row = ddb.Table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": oid})["Item"]
    assert int(row["totalAmountCents"]) == (777 if mutation == "total" else 1000)
    assert row.get("notes") != "changed"


def test_order_optimistic_condition_matching_version(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1", totalOrders=1, totalRevenueCents=1000)
    _seed_order_row(ddb, "CAMPAIGN#c1", "ORDER#c1#fv", total_cents=1000, fulfillmentVersion=3)
    ok = _call("PATCH", "/api/v1/campaigns/orders/ORDER#c1#fv", {"notes": "with fv"})
    assert ok[0] == 200 and ok[1]["notes"] == "with fv"

    deleted = _call("DELETE", "/api/v1/campaigns/orders/ORDER#c1#fv")
    assert deleted[0] == 200


def test_delete_order_race_unit_campaign_blocks_delete(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1", totalOrders=1, totalRevenueCents=1000)
    oid = "ORDER#c1#uc-race"
    _seed_order_row(ddb, "CAMPAIGN#c1", oid, total_cents=1000)
    orig_commit = mod.TransactUnitOfWork.commit

    def _link_then_commit(self: Any, **kwargs: Any) -> Any:
        ddb.Table(ORDERS_TABLE).update_item(
            Key={"campaignId": "CAMPAIGN#c1", "orderId": oid},
            UpdateExpression="SET unitCampaignId = :u",
            ExpressionAttributeValues={":u": "uc-race"},
        )
        return orig_commit(self, **kwargs)

    monkeypatch.setattr(mod.TransactUnitOfWork, "commit", _link_then_commit)
    code, body = _call("DELETE", f"/api/v1/campaigns/orders/{oid}")
    assert code == 409 and body["errorCode"] == "CONFLICT"
    assert ddb.Table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": oid}).get("Item")
    assert int(_get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#c1")["totalRevenueCents"]) == 1000


def test_campaign_date_unit_and_shared_immutability_validation(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")

    base = {
        "profileId": "PROFILE#p1",
        "campaignName": "Dates",
        "campaignYear": 2026,
        "catalogId": "CATALOG#cat-1",
    }
    assert _call("POST", "/api/v1/campaigns", {**base, "startDate": "2026-05-10", "endDate": "2026-05-01"})[0] == 400
    assert (
        _call("POST", "/api/v1/campaigns", {**base, "startDate": "2026-05-10T00:00:00Z", "endDate": "2026-05-10"})[0]
        == 201
    )
    assert _call("POST", "/api/v1/campaigns", {**base, "unitType": "Pack"})[0] == 400

    _seed_campaign(
        ddb,
        "PROFILE#p1",
        "CAMPAIGN#unit-decimal",
        startDate="2026-04-01",
        endDate="2026-05-01",
        unitType="Troop",
        unitNumber=Decimal(42),
        city="Denver",
        state="CO",
    )
    url = "/api/v1/campaigns/CAMPAIGN#unit-decimal"
    assert _call("PATCH", url, {"endDate": "2026-03-01"})[0] == 400
    assert _call("PATCH", url, {"city": "Boulder"})[0] == 200
    assert _call("PATCH", url, {"city": None})[0] == 400
    assert _call("PATCH", url, {"state": None})[0] == 400

    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#no-unit")
    assert _call("PATCH", "/api/v1/campaigns/CAMPAIGN#no-unit", {"unitType": "Troop"})[0] == 400

    _seed_campaign(
        ddb,
        "PROFILE#p1",
        "CAMPAIGN#shared-lock",
        sharedCampaignCode="CODE-1",
        unitType="Pack",
        unitNumber=Decimal(10),
        city="Austin",
        state="TX",
    )
    shared_url = "/api/v1/campaigns/CAMPAIGN#shared-lock"
    for field, val in (("unitType", "Troop"), ("unitNumber", 11), ("city", "Dallas"), ("state", "OK")):
        code, body = _call("PATCH", shared_url, {field: val})
        assert code == 400 and body["errorCode"] == "INVALID_INPUT"
    assert _call("PATCH", shared_url, {"campaignName": "Still Editable"})[0] == 200


LEDGER_TABLE = "kernelworx-unit-campaign-ledger-ue1-dev"


def _call_with_claims(
    method: str,
    path: str,
    body: Any = None,
    *,
    sub: str = OWNER_SUB,
    email: Any = None,
) -> tuple[int, Any]:
    claims: dict[str, Any] = {"sub": sub, "token_use": "id", "mfa": True}
    if email is not None:
        claims["email"] = email
    event = {
        "httpMethod": method,
        "path": path,
        "headers": {"content-type": "application/json", "x-requested-with": "fetch"},
        "queryStringParameters": {},
        "requestContext": {"authorizer": {"claims": claims}, "requestId": "req-custody"},
        "body": json.dumps(body) if body is not None else "",
    }
    resp = mod.lambda_handler(event, None)
    text = resp.get("body", "")
    return resp["statusCode"], (json.loads(text) if text else None)


def _seed_joined_campaign_with_custody(
    ddb: Any,
    campaign_id: str,
    uc_id: str,
    custody: dict[str, tuple[int, int]] | None = None,
    *,
    catalog_id: str = "CATALOG#cat-1",
    is_active: bool = True,
    member_status: str = "ACTIVE",
) -> None:
    _seed_campaign(ddb, "PROFILE#p1", campaign_id, catalog_id=catalog_id)
    ddb.Table(UNITS_TABLE).put_item(
        Item={
            "pk": f"CAMPAIGN_JOIN#{campaign_id}",
            "sk": "GUARD",
            "activeUnitCampaignId": uc_id,
            "unitId": "UNIT#u1",
        }
    )
    _seed_unit_membership(
        ddb,
        uc_id,
        campaign_id,
        meta_unit_id="UNIT#u1",
        is_active=is_active,
        status=member_status,
    )
    ledger = ddb.Table(LEDGER_TABLE)
    for product_id, (qty, version) in (custody or {}).items():
        ledger.put_item(
            Item={
                "pk": uc_id,
                "sk": f"CUSTODY#PROFILE#p1#{product_id}",
                "unitCampaignId": uc_id,
                "profileId": "PROFILE#p1",
                "productId": product_id,
                "withScoutQty": qty,
                "version": version,
            }
        )


def _list_ledger_movements(ddb: Any, uc_id: str) -> list[dict[str, Any]]:
    resp = ddb.Table(LEDGER_TABLE).query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
        ExpressionAttributeValues={":pk": uc_id, ":prefix": "MOV#"},
    )
    return list(resp.get("Items") or [])


def test_create_order_consume_scout_custody_full_partial_zero_and_duplicates(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1", sellerName="  Ada Scout  ")
    _seed_share(ddb, "PROFILE#p1", WRITER_ACCOUNT, OWNER_ACCOUNT, ["WRITE"])
    _seed_catalog(ddb, "CATALOG#cat-1")
    ledger = ddb.Table(LEDGER_TABLE)

    _seed_joined_campaign_with_custody(
        ddb, "CAMPAIGN#cust-full", "UC#full", {"PRODUCT#p1": (5, 2), "PRODUCT#p2": (3, 1)}
    )
    code, order = _call_with_claims(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#cust-full/orders",
        _valid_order_body(
            fulfillmentMode="CONSUME_SCOUT_CUSTODY",
            lineItems=[
                {"productId": "PRODUCT#p1", "quantity": 2},
                {"productId": "PRODUCT#p2", "quantity": 1},
            ],
        ),
        email="  parent@example.com  ",
    )
    assert code == 201
    assert order["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert order["fulfillmentVersion"] == 1
    assert order["unitCampaignId"] == "UC#full"
    assert order["unitId"] == "UNIT#u1"
    assert [li["fulfilledQuantity"] for li in order["lineItems"]] == [2, 1]
    assert len(order["fulfillments"]) == 2
    assert all(f["source"] == "SCOUT_CUSTODY" for f in order["fulfillments"])
    assert all("actorLabel" not in f and "actorAccountId" not in f for f in order["fulfillments"])

    stored_full = ddb.Table(ORDERS_TABLE).get_item(
        Key={"campaignId": "CAMPAIGN#cust-full", "orderId": order["orderId"]}
    )["Item"]
    assert all(f["actorLabel"] == "Ada Scout" for f in stored_full["fulfillments"])
    assert all(f["actorAccountId"] == OWNER_ACCOUNT for f in stored_full["fulfillments"])

    p1_custody = ledger.get_item(Key={"pk": "UC#full", "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1"})["Item"]
    p2_custody = ledger.get_item(Key={"pk": "UC#full", "sk": "CUSTODY#PROFILE#p1#PRODUCT#p2"})["Item"]
    assert int(p1_custody["withScoutQty"]) == 3 and int(p1_custody["version"]) == 3
    assert int(p2_custody["withScoutQty"]) == 2 and int(p2_custody["version"]) == 2
    movements = _list_ledger_movements(ddb, "UC#full")
    assert len(movements) == 2
    movements_by_id = {m["movementId"]: m for m in movements}
    for rec in stored_full["fulfillments"]:
        mov = movements_by_id[rec["movementId"]]
        assert mov["movementType"] == "SCOUT_CUSTODY_ORDER_FULFILLMENT"
        assert mov["orderId"] == order["orderId"]
        assert mov["lineItemId"] == rec["lineItemId"]
        assert mov["fulfillmentId"] == rec["fulfillmentId"]
        assert mov["source"] == "SCOUT_CUSTODY"
        assert "profileId" not in mov
        assert mov["scoutProfileId"] == "PROFILE#p1"
        assert mov["productId"] == rec["productId"]
        assert int(mov["quantityDelta"]) == -int(rec["quantity"])
        assert mov["actorAccountId"] == OWNER_ACCOUNT
        assert mov["actorLabel"] == "Ada Scout"
        assert mov["reason"] == rec["reason"]
        assert mov["sk"] == f"MOV#{order['createdAt']}#{rec['movementId']}"

    gsi_rows = ledger.query(
        IndexName="profileId-sk-index",
        KeyConditionExpression="profileId = :pid",
        ExpressionAttributeValues={":pid": "PROFILE#p1"},
    )["Items"]
    assert all(not str(row["sk"]).startswith("MOV#") for row in gsi_rows)

    _seed_joined_campaign_with_custody(ddb, "CAMPAIGN#cust-part", "UC#part", {"PRODUCT#p1": (2, 4)})
    p_code, p_order = _call_with_claims(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#cust-part/orders",
        _valid_order_body(
            fulfillmentMode="CONSUME_SCOUT_CUSTODY",
            lineItems=[
                {"productId": "PRODUCT#p1", "quantity": 1},
                {"productId": "PRODUCT#p1", "quantity": 3},
                {"productId": "PRODUCT#p2", "quantity": 2},
            ],
        ),
        sub=WRITER_SUB,
        email="collab@example.com",
    )
    assert p_code == 201
    assert p_order["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert p_order["fulfillmentVersion"] == 1
    assert [li["fulfilledQuantity"] for li in p_order["lineItems"]] == [1, 1, 0]
    assert len(p_order["fulfillments"]) == 2
    assert all("actorLabel" not in f and "actorAccountId" not in f for f in p_order["fulfillments"])
    stored_part = ddb.Table(ORDERS_TABLE).get_item(
        Key={"campaignId": "CAMPAIGN#cust-part", "orderId": p_order["orderId"]}
    )["Item"]
    assert all(f["actorLabel"] == "Ada Scout" for f in stored_part["fulfillments"])
    assert all(f["actorAccountId"] == WRITER_ACCOUNT for f in stored_part["fulfillments"])
    p1_part = ledger.get_item(Key={"pk": "UC#part", "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1"})["Item"]
    assert int(p1_part["withScoutQty"]) == 0 and int(p1_part["version"]) == 5
    part_movements = _list_ledger_movements(ddb, "UC#part")
    assert len(part_movements) == 2
    assert sorted(int(m["quantityDelta"]) for m in part_movements) == [-1, -1]
    assert all(m["actorLabel"] == "Ada Scout" and "profileId" not in m for m in part_movements)

    assert mod._scout_actor_label("   ") == "Scout"
    assert mod._scout_actor_label(None) == "Scout"
    assert mod._scout_actor_label("Ada Scout") == "Ada Scout"

    # Legacy share without ownerAccountId resolves profile via profileId-index (and returns NONE if missing).
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#legacy-share", sellerName="Legacy Scout")
    ddb.Table("kernelworx-shares-ue1-dev").put_item(
        Item={
            "profileId": "PROFILE#legacy-share",
            "targetAccountId": WRITER_ACCOUNT,
            "permissions": ["WRITE"],
        }
    )
    assert mod._profile_with_role(WRITER_ACCOUNT, "PROFILE#legacy-share")[0] == "WRITE"
    ddb.Table("kernelworx-shares-ue1-dev").put_item(
        Item={
            "profileId": "PROFILE#legacy-missing",
            "targetAccountId": WRITER_ACCOUNT,
            "permissions": ["WRITE"],
        }
    )
    assert mod._profile_with_role(WRITER_ACCOUNT, "PROFILE#legacy-missing") == ("NONE", None)

    _seed_joined_campaign_with_custody(ddb, "CAMPAIGN#cust-zero", "UC#zero", {"PRODUCT#p1": (0, 1)})
    z_code, z_order = _call_with_claims(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#cust-zero/orders",
        _valid_order_body(
            fulfillmentMode="CONSUME_SCOUT_CUSTODY",
            lineItems=[
                {"productId": "PRODUCT#p1", "quantity": 2},
                {"productId": "PRODUCT#p2", "quantity": 1},
            ],
        ),
        email=None,
    )
    assert z_code == 201
    assert z_order["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert z_order["fulfillmentVersion"] == 0
    assert z_order["fulfillments"] == []
    assert [li["fulfilledQuantity"] for li in z_order["lineItems"]] == [0, 0]
    assert _list_ledger_movements(ddb, "UC#zero") == []

    std_code, std_order = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#cust-full/orders",
        _valid_order_body(fulfillmentMode="STANDARD", lineItems=[{"productId": "PRODUCT#p1", "quantity": 1}]),
    )
    assert std_code == 201
    assert "fulfillmentMode" not in std_order
    assert std_order["lineItems"][0]["fulfilledQuantity"] == 0
    assert len(_list_ledger_movements(ddb, "UC#full")) == 2


def test_order_view_strips_actor_fields_without_mutation(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#pii")
    fulfillments = [
        {
            "fulfillmentId": "f-1",
            "recordType": "FULFILLMENT",
            "quantity": 1,
            "actorAccountId": "ACCOUNT#admin-1",
            "actorLabel": "admin@example.com",
        },
        {
            "fulfillmentId": "r-1",
            "recordType": "REVERSAL",
            "quantity": 1,
            "actorAccountId": "ACCOUNT#admin-1",
            "actorLabel": "admin@example.com",
        },
        "legacy-entry",
    ]
    _seed_order_row(ddb, "CAMPAIGN#pii", "ORDER#pii#1", fulfillments=fulfillments)

    raw_order = {"orderId": "ORDER#raw#1", "receiptToken": "tok", "fulfillments": fulfillments}
    sanitized = mod._order_view(raw_order)
    assert "receiptToken" not in sanitized
    assert sanitized["fulfillments"] == [
        {"fulfillmentId": "f-1", "recordType": "FULFILLMENT", "quantity": 1},
        {"fulfillmentId": "r-1", "recordType": "REVERSAL", "quantity": 1},
        "legacy-entry",
    ]
    assert raw_order["fulfillments"][0]["actorLabel"] == "admin@example.com"
    assert raw_order["fulfillments"][0]["actorAccountId"] == "ACCOUNT#admin-1"

    for status_code, payload in (
        _call("GET", "/api/v1/campaigns/orders/ORDER#pii#1"),
        _call("PATCH", "/api/v1/campaigns/orders/ORDER#pii#1", {"notes": "Checked"}),
    ):
        assert status_code == 200
        assert "actorLabel" not in json.dumps(payload)
        assert "ACCOUNT#admin-1" not in json.dumps(payload)

    list_code, listed = _call("GET", "/api/v1/campaigns/CAMPAIGN#pii/orders")
    assert list_code == 200
    assert "actorLabel" not in json.dumps(listed)
    assert "ACCOUNT#admin-1" not in json.dumps(listed)


def test_order_line_item_and_custody_product_limits_and_single_query(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1", sellerName="Sam Scout")
    products = [{"productId": f"PRODUCT#p{i}", "productName": f"Item {i}", "priceCents": 100} for i in range(25)]
    _seed_catalog(ddb, "CATALOG#cat-many", products=products)
    _seed_joined_campaign_with_custody(
        ddb,
        "CAMPAIGN#limits",
        "UC#limits",
        {f"PRODUCT#p{i}": (2, 1) for i in range(24)},
        catalog_id="CATALOG#cat-many",
    )
    ddb.Table(LEDGER_TABLE).put_item(
        Item={
            "pk": "UC#limits",
            "sk": "CUSTODY#PROFILE#p1#PRODUCT#p23",
            "unitCampaignId": "UC#limits",
            "profileId": "PROFILE#p1",
            "withScoutQty": 2,
            "version": 1,
        }
    )

    too_many_lines = [{"productId": "PRODUCT#p0", "quantity": 1} for _ in range(51)]
    code_51, body_51 = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#limits/orders",
        _valid_order_body(lineItems=too_many_lines),
    )
    assert code_51 == 400 and body_51["errorCode"] == "INVALID_INPUT"
    assert body_51["message"] == "Order cannot exceed 50 line items"

    _seed_order_row(ddb, "CAMPAIGN#limits", "ORDER#limits#edit")
    patch_51, patch_body_51 = _call(
        "PATCH",
        "/api/v1/campaigns/orders/ORDER#limits#edit",
        {"lineItems": too_many_lines},
    )
    assert patch_51 == 400 and patch_body_51["errorCode"] == "INVALID_INPUT"
    assert patch_body_51["message"] == "Order cannot exceed 50 line items"

    twenty_five_products = [{"productId": f"PRODUCT#p{i}", "quantity": 1} for i in range(25)]
    custody_25_code, custody_25_body = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#limits/orders",
        _valid_order_body(fulfillmentMode="CONSUME_SCOUT_CUSTODY", lineItems=twenty_five_products),
    )
    assert custody_25_code == 400 and custody_25_body["errorCode"] == "INVALID_INPUT"
    assert custody_25_body["message"] == "Scout custody orders cannot exceed 24 distinct products"

    std_25_code, _ = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#limits/orders",
        _valid_order_body(fulfillmentMode="STANDARD", lineItems=twenty_five_products),
    )
    assert std_25_code == 201

    ledger_calls: list[tuple[str, Any]] = []
    orig = botocore.client.BaseClient._make_api_call

    def _recording(self: Any, operation_name: str, api_params: dict[str, Any]) -> Any:
        if isinstance(api_params, dict) and api_params.get("TableName") == LEDGER_TABLE:
            ledger_calls.append((operation_name, api_params.get("ConsistentRead")))
        return orig(self, operation_name, api_params)

    monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", _recording)
    twenty_four_distinct_25_lines = [{"productId": f"PRODUCT#p{i}", "quantity": 1} for i in range(24)] + [
        {"productId": "PRODUCT#p0", "quantity": 1}
    ]
    ok_24_code, ok_24_order = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#limits/orders",
        _valid_order_body(fulfillmentMode="CONSUME_SCOUT_CUSTODY", lineItems=twenty_four_distinct_25_lines),
    )
    assert ok_24_code == 201
    assert sum(int(li["fulfilledQuantity"]) for li in ok_24_order["lineItems"]) == 25
    assert ledger_calls == [("Query", True)]


def test_create_order_consume_scout_custody_errors_conflict_and_iam_scope(
    ddb: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.unit.test_rest_role_scopes import DynamoDbAndS3CallRecorder, assert_within_role_scope

    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#unjoined")

    bad_mode_code, _ = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#unjoined/orders",
        _valid_order_body(fulfillmentMode="INVALID_MODE"),
    )
    assert bad_mode_code == 400

    for cid in ("CAMPAIGN#unjoined", "CAMPAIGN#uc-off", "CAMPAIGN#mem-rem"):
        if cid == "CAMPAIGN#uc-off":
            _seed_joined_campaign_with_custody(ddb, cid, "UC#off", {"PRODUCT#p1": (3, 1)}, is_active=False)
        elif cid == "CAMPAIGN#mem-rem":
            _seed_joined_campaign_with_custody(ddb, cid, "UC#rem", {"PRODUCT#p1": (3, 1)}, member_status="REMOVED")
        code_g, body_g = _call(
            "POST",
            f"/api/v1/campaigns/{cid}/orders",
            _valid_order_body(fulfillmentMode="CONSUME_SCOUT_CUSTODY"),
        )
        assert code_g == 201
        assert body_g["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
        assert body_g["fulfillmentVersion"] == 0
        assert body_g["fulfillments"] == []
        assert [li["fulfilledQuantity"] for li in body_g["lineItems"]] == [0, 0]
        assert "unitCampaignId" not in body_g

    assert _list_ledger_movements(ddb, "UC#off") == []
    assert _list_ledger_movements(ddb, "UC#rem") == []

    _seed_joined_campaign_with_custody(ddb, "CAMPAIGN#cust-race", "UC#race", {"PRODUCT#p1": (3, 1)})
    orig_commit = mod.TransactUnitOfWork.commit

    def _bump_custody_then_commit(self: Any, **kwargs: Any) -> Any:
        ddb.Table(LEDGER_TABLE).update_item(
            Key={"pk": "UC#race", "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1"},
            UpdateExpression="SET version = :v, withScoutQty = :q",
            ExpressionAttributeValues={":v": 2, ":q": 1},
        )
        return orig_commit(self, **kwargs)

    monkeypatch.setattr(mod.TransactUnitOfWork, "commit", _bump_custody_then_commit)
    race_code, race_body = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#cust-race/orders",
        _valid_order_body(
            fulfillmentMode="CONSUME_SCOUT_CUSTODY",
            lineItems=[{"productId": "PRODUCT#p1", "quantity": 2}],
        ),
    )
    assert race_code == 409
    assert race_body["errorCode"] == "CONFLICT"
    assert race_body["error"]["details"]["subcode"] == "CUSTODY_CHANGED"
    assert _list_ledger_movements(ddb, "UC#race") == []
    assert int(_get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#cust-race")["totalOrders"]) == 0
    race_orders = ddb.Table(ORDERS_TABLE).query(
        KeyConditionExpression="campaignId = :c",
        ExpressionAttributeValues={":c": "CAMPAIGN#cust-race"},
    )["Items"]
    assert race_orders == []
    monkeypatch.setattr(mod.TransactUnitOfWork, "commit", orig_commit)

    _seed_joined_campaign_with_custody(ddb, "CAMPAIGN#cust-scope", "UC#scope", {"PRODUCT#p1": (4, 0)})
    recorder = DynamoDbAndS3CallRecorder(monkeypatch)
    recorder.attach()
    scope_code, _ = _call_with_claims(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#cust-scope/orders",
        _valid_order_body(
            fulfillmentMode="CONSUME_SCOUT_CUSTODY",
            lineItems=[{"productId": "PRODUCT#p1", "quantity": 2}],
        ),
        email="owner@example.com",
    )
    assert scope_code == 201
    assert_within_role_scope("lambda_campaign_execution", recorder)
    unit_actions = [action for action, resource in recorder.dynamodb_checks if resource.endswith(f"/{UNITS_TABLE}")]
    assert "dynamodb:ConditionCheckItem" in unit_actions
    unit_writes = [
        a
        for a in unit_actions
        if a
        not in {
            "dynamodb:GetItem",
            "dynamodb:BatchGetItem",
            "dynamodb:Query",
            "dynamodb:ConditionCheckItem",
            "dynamodb:TransactWriteItems",
        }
    ]
    assert unit_writes == []
    account_calls = [table for _, table in recorder.dynamodb_calls if table == "kernelworx-accounts-ue1-dev"]
    assert account_calls == []

    # Ensure CONSUME_SCOUT_CUSTODY reuses the profile loaded during auth without querying for sellerName.
    for sub, expected_profile_calls in ((OWNER_SUB, ["GetItem"]), (WRITER_SUB, ["GetItem", "GetItem"])):
        if sub == WRITER_SUB:
            ddb.Table("kernelworx-shares-ue1-dev").put_item(
                Item={
                    "profileId": "PROFILE#p1",
                    "targetAccountId": WRITER_ACCOUNT,
                    "ownerAccountId": OWNER_ACCOUNT,
                    "permissions": ["WRITE"],
                }
            )
        recorder.dynamodb_calls.clear()
        recorder.dynamodb_checks.clear()
        perf_code, _ = _call_with_claims(
            "POST",
            "/api/v1/campaigns/CAMPAIGN#cust-scope/orders",
            _valid_order_body(
                fulfillmentMode="CONSUME_SCOUT_CUSTODY",
                lineItems=[{"productId": "PRODUCT#p1", "quantity": 1}],
            ),
            sub=sub,
            email="caller@example.com",
        )
        assert perf_code == 201
        profile_calls = [op for op, table in recorder.dynamodb_calls if table == "kernelworx-profiles-v2-ue1-dev"]
        assert profile_calls == expected_profile_calls


def test_create_order_join_guard_condition_check_and_stale_guard(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#std-unjoined")
    _seed_joined_campaign_with_custody(ddb, "CAMPAIGN#std-joined", "UC#std-j", {"PRODUCT#p1": (5, 1)})

    cond_calls: list[tuple[Any, ...]] = []
    orig_cond = mod.TransactUnitOfWork.condition_check

    def _spy_cond(self: Any, table_name: Any, key: Any, condition: Any, **kwargs: Any) -> Any:
        cond_calls.append((table_name, key, condition, kwargs))
        return orig_cond(self, table_name, key, condition, **kwargs)

    monkeypatch.setattr(mod.TransactUnitOfWork, "condition_check", _spy_cond)

    code_unjoined, unjoined = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#std-unjoined/orders",
        _valid_order_body(fulfillmentMode="NONE"),
    )
    assert code_unjoined == 201 and "fulfillmentMode" not in unjoined and "unitCampaignId" not in unjoined
    assert cond_calls == []

    code_std, std_order = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#std-joined/orders",
        _valid_order_body(fulfillmentMode="STANDARD"),
    )
    assert code_std == 201 and std_order["unitCampaignId"] == "UC#std-j"
    assert len(cond_calls) == 1
    tbl_name, key_arg, cond_expr, kwargs_arg = cond_calls[0]
    assert tbl_name == mod.tables.units.table_name
    assert key_arg == {"pk": "CAMPAIGN_JOIN#CAMPAIGN#std-joined", "sk": "GUARD"}
    assert cond_expr == "activeUnitCampaignId = :uc_id"
    assert kwargs_arg["expression_attribute_values"] == {":uc_id": "UC#std-j"}

    cond_calls.clear()
    code_consume, consume_order = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#std-joined/orders",
        _valid_order_body(
            fulfillmentMode="CONSUME_SCOUT_CUSTODY",
            lineItems=[{"productId": "PRODUCT#p1", "quantity": 1}],
        ),
    )
    assert code_consume == 201 and consume_order["lineItems"][0]["fulfilledQuantity"] == 1
    assert len(cond_calls) == 1 and cond_calls[0][2] == "activeUnitCampaignId = :uc_id"

    monkeypatch.setattr(
        mod,
        "resolve_active_unit_origin_status",
        lambda *a, **kw: ({"unitCampaignId": "UC#stale-other"}, None),
    )
    stale_code, stale_body = _call(
        "POST",
        "/api/v1/campaigns/CAMPAIGN#std-joined/orders",
        _valid_order_body(fulfillmentMode="STANDARD"),
    )
    assert stale_code == 409 and stale_body["errorCode"] == "CONFLICT"
    assert int(_get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#std-joined")["totalOrders"]) == 2


def test_create_order_idempotency_key_replay_conflict_validation_and_custody(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#idem")
    url = "/api/v1/campaigns/CAMPAIGN#idem/orders"

    body = _valid_order_body(idempotencyKey="  idem-create-1  ")
    c1, o1 = _call("POST", url, body)
    c2, o2 = _call("POST", url, body)
    assert c1 == 201 and c2 == 201 and o1["orderId"] == o2["orderId"] and o1 == o2
    camp_row = _get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#idem")
    assert int(camp_row["totalOrders"]) == 1 and int(camp_row["totalRevenueCents"]) == 1650
    assert (
        len(
            ddb.Table(ORDERS_TABLE).query(
                KeyConditionExpression="campaignId = :c", ExpressionAttributeValues={":c": "CAMPAIGN#idem"}
            )["Items"]
        )
        == 1
    )

    conflict_code, conflict_body = _call(
        "POST", url, _valid_order_body(idempotencyKey="idem-create-1", notes="changed")
    )
    assert conflict_code == 400 and conflict_body["errorCode"] == "INVALID_INPUT"
    assert conflict_body["error"]["details"]["subcode"] == "IDEMPOTENCY_CONFLICT"

    for bad_key in ("", "   ", "a" * 129, "bad#key", "bad/key", "bad\\key", 123, True, "bad\nkey"):
        bad_code, bad_body = _call("POST", url, _valid_order_body(idempotencyKey=bad_key))
        assert bad_code == 400 and bad_body["errorCode"] == "INVALID_INPUT", bad_key

    _seed_joined_campaign_with_custody(ddb, "CAMPAIGN#idem-stock", "UC#idem-stock", {"PRODUCT#p1": (5, 1)})
    stock_body = _valid_order_body(
        fulfillmentMode="CONSUME_SCOUT_CUSTODY",
        idempotencyKey="stock-idem-1",
        lineItems=[{"productId": "PRODUCT#p1", "quantity": 2}],
    )
    stock_url = "/api/v1/campaigns/CAMPAIGN#idem-stock/orders"
    cc1, co1 = _call("POST", stock_url, stock_body)
    cc2, co2 = _call("POST", stock_url, stock_body)
    assert cc1 == 201 and cc2 == 201 and co1["orderId"] == co2["orderId"]
    assert co1["lineItems"][0]["fulfilledQuantity"] == 2
    ledger_row = ddb.Table(LEDGER_TABLE).get_item(Key={"pk": "UC#idem-stock", "sk": "CUSTODY#PROFILE#p1#PRODUCT#p1"})[
        "Item"
    ]
    assert int(ledger_row["withScoutQty"]) == 3
    assert int(_get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#idem-stock")["totalOrders"]) == 1
    assert _list_ledger_movements(ddb, "UC#idem-stock") != []


def test_update_order_reversed_and_fulfillment_history_locked_lines(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1", totalOrders=1, totalRevenueCents=6000)
    oid = "ORDER#c1#rev-lock"
    existing = [
        {
            "lineItemId": "LI#FUL",
            "productId": "PRODUCT#p1",
            "productName": "Thin Mints",
            "quantity": 5,
            "pricePerUnitCents": 500,
            "subtotalCents": 2500,
            "fulfilledQuantity": 2,
        },
        {
            "lineItemId": "LI#REV",
            "productId": "PRODUCT#p2",
            "productName": "Caramel Corn",
            "quantity": 3,
            "pricePerUnitCents": 650,
            "subtotalCents": 1950,
            "fulfilledQuantity": 0,
        },
        {
            "lineItemId": "LI#FREE",
            "productId": "PRODUCT#p1",
            "productName": "Thin Mints",
            "quantity": 1,
            "pricePerUnitCents": 500,
            "subtotalCents": 500,
            "fulfilledQuantity": 0,
        },
    ]
    fulfillments = [
        {"lineItemId": "LI#REV", "recordType": "FULFILLMENT", "quantity": 3},
        {"lineItemId": "LI#REV", "recordType": "REVERSAL", "quantity": 3},
        "corrupt-fulfillment",
        {"lineItemId": ""},
        {},
    ]
    _seed_order_row(ddb, "CAMPAIGN#c1", oid, line_items=existing, fulfillments=fulfillments, total_cents=6000)
    url = f"/api/v1/campaigns/orders/{oid}"

    assert mod._fulfillment_locked_ids({"fulfillments": "not-a-list"}) == set()
    assert mod._fulfillment_locked_ids({}) == set()

    change_rev = _call(
        "PATCH",
        url,
        {
            "lineItems": [
                {"lineItemId": "LI#FUL", "productId": "PRODUCT#p1", "quantity": 5},
                {"lineItemId": "LI#REV", "productId": "PRODUCT#p1", "quantity": 3},
            ]
        },
    )
    assert change_rev[0] == 409
    assert change_rev[1]["message"] == "Cannot change productId on a line item with fulfilled quantity"

    drop_rev = _call(
        "PATCH",
        url,
        {
            "lineItems": [
                {"lineItemId": "LI#FUL", "productId": "PRODUCT#p1", "quantity": 5},
            ]
        },
    )
    assert drop_rev[0] == 409 and drop_rev[1]["message"] == "Cannot drop a line item with fulfilled quantity"

    keep_rev = _call(
        "PATCH",
        url,
        {
            "lineItems": [
                {"lineItemId": "LI#REV", "productId": "PRODUCT#p2", "quantity": 4},
                {"lineItemId": "LI#FUL", "productId": "PRODUCT#p1", "quantity": 2},
            ]
        },
    )
    assert keep_rev[0] == 200, keep_rev[1]
    lines_out = keep_rev[1]["lineItems"]
    assert (
        lines_out[0]["lineItemId"] == "LI#REV"
        and lines_out[0]["quantity"] == 4
        and lines_out[0]["fulfilledQuantity"] == 0
    )
    assert lines_out[1]["lineItemId"] == "LI#FUL" and lines_out[1]["fulfilledQuantity"] == 2

    prod_map = mod._catalog_products_map({"catalogId": "CATALOG#cat-1"})
    built, _ = mod._build_updated_lines([{"productId": "PRODUCT#p1", "quantity": 3}], prod_map, existing[:1])
    assert built[0]["fulfilledQuantity"] == 2

    del_blocked = _call("DELETE", url)
    assert del_blocked[0] == 409
    assert ddb.Table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": oid}).get("Item")

    vals: dict[str, Any] = {}
    remove_fields = ["customerAddress"]
    mod._patch_customer_address({"customerAddress": None}, vals, remove_fields)
    assert vals == {} and remove_fields == ["customerAddress"]
    mod._patch_customer_address({}, vals, remove_fields)
    assert remove_fields == ["customerAddress"]


def test_delete_order_fulfillment_history_condition_and_race(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_campaign(ddb, "PROFILE#p1", "CAMPAIGN#c1", totalOrders=3, totalRevenueCents=3000)
    oid_hist = "ORDER#c1#hist-only"
    _seed_order_row(
        ddb,
        "CAMPAIGN#c1",
        oid_hist,
        line_items=[{"lineItemId": "LI#1", "productId": "PRODUCT#p1", "quantity": 1, "fulfilledQuantity": 0}],
        fulfillments=[{"lineItemId": "LI#1", "recordType": "REVERSAL"}],
    )
    assert mod._order_blocks_delete(mod._load_order(oid_hist)) is True
    assert _call("DELETE", f"/api/v1/campaigns/orders/{oid_hist}")[0] == 409
    assert _call("DELETE", "/api/v1/campaigns/CAMPAIGN#c1")[0] == 409

    oid_race = "ORDER#c1#ful-race"
    _seed_order_row(ddb, "CAMPAIGN#c1", oid_race)
    orig_commit = mod.TransactUnitOfWork.commit

    def _fulfill_then_commit(self: Any, **kwargs: Any) -> Any:
        ddb.Table(ORDERS_TABLE).update_item(
            Key={"campaignId": "CAMPAIGN#c1", "orderId": oid_race},
            UpdateExpression="SET fulfillments = :f",
            ExpressionAttributeValues={":f": [{"lineItemId": "LI#1"}]},
        )
        return orig_commit(self, **kwargs)

    monkeypatch.setattr(mod.TransactUnitOfWork, "commit", _fulfill_then_commit)
    code_r, body_r = _call("DELETE", f"/api/v1/campaigns/orders/{oid_race}")
    assert code_r == 409 and body_r["errorCode"] == "CONFLICT"
    assert ddb.Table(ORDERS_TABLE).get_item(Key={"campaignId": "CAMPAIGN#c1", "orderId": oid_race}).get("Item")


def test_create_order_idempotent_replay_skips_catalog_unit_and_custody_reads(
    ddb: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_catalog(ddb, "CATALOG#cat-1")
    _seed_joined_campaign_with_custody(ddb, "CAMPAIGN#idem-skip", "UC#idem-skip", {"PRODUCT#p1": (5, 1)})
    url = "/api/v1/campaigns/CAMPAIGN#idem-skip/orders"
    body = _valid_order_body(
        fulfillmentMode="CONSUME_SCOUT_CUSTODY",
        idempotencyKey="skip-reads-key-1",
        lineItems=[{"productId": "PRODUCT#p1", "quantity": 2}],
    )

    orig_catalog = mod._catalog_products_map
    orig_unit_status = mod.resolve_active_unit_origin_status
    orig_custody = mod._load_scout_custody
    orig_ledger_query = mod.query_ledger_prefix
    counts = {"catalog": 0, "unit_status": 0, "custody": 0, "ledger_query": 0}

    def _count_catalog(campaign: Any) -> Any:
        counts["catalog"] += 1
        return orig_catalog(campaign)

    def _count_unit_status(db_cid: str, campaign: Any) -> Any:
        counts["unit_status"] += 1
        return orig_unit_status(db_cid, campaign)

    def _count_custody(uc_id: str, db_pid: str) -> Any:
        counts["custody"] += 1
        return orig_custody(uc_id, db_pid)

    def _count_ledger_query(*args: Any, **kwargs: Any) -> Any:
        counts["ledger_query"] += 1
        return orig_ledger_query(*args, **kwargs)

    monkeypatch.setattr(mod, "_catalog_products_map", _count_catalog)
    monkeypatch.setattr(mod, "resolve_active_unit_origin_status", _count_unit_status)
    monkeypatch.setattr(mod, "_load_scout_custody", _count_custody)
    monkeypatch.setattr(mod, "query_ledger_prefix", _count_ledger_query)

    c1, o1 = _call("POST", url, body)
    assert c1 == 201
    assert counts == {"catalog": 1, "unit_status": 1, "custody": 1, "ledger_query": 1}

    def _forbid(name: str) -> Any:
        def _blocked(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError(f"{name} must not run on an idempotent replay")

        return _blocked

    monkeypatch.setattr(mod, "_catalog_products_map", _forbid("catalog read"))
    monkeypatch.setattr(mod, "resolve_active_unit_origin_status", _forbid("unit origin read"))
    monkeypatch.setattr(mod, "_load_scout_custody", _forbid("custody read"))
    monkeypatch.setattr(mod, "query_ledger_prefix", _forbid("ledger query"))

    c2, o2 = _call("POST", url, body)
    assert c2 == 201 and o2 == o1
    camp_row = _get_campaign_row(ddb, "PROFILE#p1", "CAMPAIGN#idem-skip")
    assert int(camp_row["totalOrders"]) == 1
