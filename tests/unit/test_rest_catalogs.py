from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from src.handlers import rest_catalogs as mod
from src.utils.dynamodb import reset_dynamodb_resource
from src.utils.errors import AppError
from src.utils.http_router import HttpRequest
from src.utils.memory_cache import catalog_cache
from tests.unit.table_schemas import get_all_table_schemas

OWNER_ACCOUNT = "ACCOUNT#user-1"
OTHER_ACCOUNT = "ACCOUNT#user-2"


@pytest.fixture
def ddb(aws_credentials: None) -> Iterator[Any]:
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="us-east-1")
        for schema in get_all_table_schemas():
            resource.create_table(**schema).wait_until_exists()
        reset_dynamodb_resource()
        catalog_cache.clear()
        yield resource
        catalog_cache.clear()
        reset_dynamodb_resource()


def _call(
    method: str,
    path: str,
    body: Any = None,
    *,
    sub: str | None = "user-1",
    query: dict[str, str] | None = None,
) -> tuple[int, Any, dict[str, str]]:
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
    return resp["statusCode"], parsed, resp["headers"]


def _http_req(
    method: str = "GET",
    *,
    body: Any = None,
    caller: str | None = OWNER_ACCOUNT,
    sub: str | None = "user-1",
    path_params: dict[str, str] | None = None,
    is_admin: bool = False,
    has_mfa: bool = True,
) -> HttpRequest:
    return HttpRequest(
        method=method,
        path="/api/v1/catalogs",
        raw_path="/api/v1/catalogs",
        path_params=path_params or {},
        query_params={},
        headers={},
        body_raw=json.dumps(body) if body is not None else "",
        json_body=body,
        claims={},
        caller_sub=sub,
        caller_account_id=caller,
        is_admin=is_admin,
        has_mfa=has_mfa,
        is_htmx=False,
        request_id="req-direct",
    )


def _seed_catalog(
    ddb: Any,
    catalog_id: str,
    *,
    owner: str = OWNER_ACCOUNT,
    is_public: bool = False,
    catalog_type: str = "USER_CREATED",
    is_deleted: bool = False,
    products: Any = None,
) -> None:
    if products is None:
        products = [{"productId": "PRODUCT#p1", "productName": "Cookie", "priceCents": 500}]
    ddb.Table("kernelworx-catalogs-ue1-dev").put_item(
        Item={
            "catalogId": catalog_id,
            "catalogName": f"Catalog {catalog_id}",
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


def _seed_profile(ddb: Any, owner: str, profile_id: str) -> None:
    ddb.Table("kernelworx-profiles-v2-ue1-dev").put_item(
        Item={"ownerAccountId": owner, "profileId": profile_id, "sellerName": "Scout"}
    )


def test_static_routes_registered_before_catalog_id() -> None:
    patterns = [spec.pattern for spec in mod.router.list_routes()]
    dynamic_idx = patterns.index("/api/v1/catalogs/{catalogId}")
    for static in ("/api/v1/catalogs/managed", "/api/v1/catalogs/mine", "/api/v1/catalogs/in-use"):
        assert patterns.index(static) < dynamic_idx


def test_managed_catalogs_cache_and_filtering(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_catalog(ddb, "CATALOG#managed-1", catalog_type="ADMIN_MANAGED", is_public=True)
    _seed_catalog(ddb, "CATALOG#user-pub", catalog_type="USER_CREATED", is_public=True)
    _seed_catalog(ddb, "CATALOG#managed-del", catalog_type="ADMIN_MANAGED", is_public=True, is_deleted=True)

    status, data, headers = _call("GET", "/api/v1/catalogs/managed")
    assert status == 200
    assert headers["Cache-Control"] == "private, max-age=300, stale-while-revalidate=600"
    assert [row["catalogId"] for row in data] == ["CATALOG#managed-1"]
    assert "isPublicStr" not in data[0] and "ownerAccountId" not in data[0]
    cached_managed = catalog_cache.get(mod.MANAGED_CACHE_KEY)
    assert "isPublicStr" not in cached_managed[0] and "ownerAccountId" not in cached_managed[0]

    def _fail_query(**kwargs: Any) -> dict[str, Any]:
        raise AssertionError("cache miss unexpected")

    monkeypatch.setattr(mod.tables.catalogs, "query", _fail_query)
    status2, data2, _ = _call("GET", "/api/v1/catalogs/managed")
    assert status2 == 200
    assert data2 == data


def test_managed_catalogs_empty_result_cached_and_fresh_bypasses(ddb: Any) -> None:
    status, data, _ = _call("GET", "/api/v1/catalogs/managed")
    assert status == 200
    assert data == []
    assert catalog_cache.get(mod.MANAGED_CACHE_KEY) == []

    _seed_catalog(ddb, "CATALOG#managed-late", catalog_type="ADMIN_MANAGED", is_public=True)
    status2, data2, _ = _call("GET", "/api/v1/catalogs/managed")
    assert status2 == 200
    assert data2 == []

    fresh = mod.fetch_managed_catalogs_fresh()
    assert [row["catalogId"] for row in fresh] == ["CATALOG#managed-late"]


def test_mine_catalogs_and_caller_id_branches(ddb: Any) -> None:
    _seed_catalog(ddb, "CATALOG#mine-1")
    _seed_catalog(ddb, "CATALOG#mine-del", is_deleted=True)
    _seed_catalog(ddb, "CATALOG#other", owner=OTHER_ACCOUNT)

    status, data, headers = _call("GET", "/api/v1/catalogs/mine")
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert [row["catalogId"] for row in data] == ["CATALOG#mine-1"]
    assert data[0]["ownerAccountId"] == OWNER_ACCOUNT and "isPublicStr" not in data[0]

    direct = mod.list_my_catalogs(_http_req(caller=None, sub="user-1"))
    assert direct.status_code == 200
    assert json.loads(direct.body)[0]["catalogId"] == "CATALOG#mine-1"

    with pytest.raises(AppError) as exc_info:
        mod.list_my_catalogs(_http_req(caller=None, sub=None))
    assert exc_info.value.error_code == "UNAUTHORIZED"

    status_unauth, _, _ = _call("GET", "/api/v1/catalogs/mine", sub=None)
    assert status_unauth == 401


def test_in_use_catalogs_owned_shared_and_stale_shares(ddb: Any) -> None:
    _seed_profile(ddb, OWNER_ACCOUNT, "PROFILE#p1")
    _seed_profile(ddb, "ACCOUNT#owner-b", "PROFILE#p2")
    _seed_profile(ddb, "ACCOUNT#owner-c", "PROFILE#p3")
    _seed_profile(ddb, "ACCOUNT#real-owner", "PROFILE#p7")

    shares = [
        {
            "profileId": "PROFILE#p2",
            "targetAccountId": OWNER_ACCOUNT,
            "ownerAccountId": "ACCOUNT#owner-b",
            "permissions": ["READ"],
        },
        {
            "profileId": "PROFILE#p3",
            "targetAccountId": OWNER_ACCOUNT,
            "ownerAccountId": "ACCOUNT#owner-c",
            "permissions": ["write"],
        },
        {
            "profileId": "PROFILE#p4",
            "targetAccountId": OWNER_ACCOUNT,
            "ownerAccountId": OWNER_ACCOUNT,
            "permissions": ["ADMIN"],
        },
        {
            "profileId": "PROFILE#p5",
            "targetAccountId": OWNER_ACCOUNT,
            "ownerAccountId": OWNER_ACCOUNT,
            "permissions": "READ",
        },
        {"profileId": "PROFILE#p6", "targetAccountId": OWNER_ACCOUNT, "permissions": ["READ"]},
        {
            "profileId": "PROFILE#p7",
            "targetAccountId": OWNER_ACCOUNT,
            "ownerAccountId": "ACCOUNT#stale",
            "permissions": ["READ"],
        },
    ]
    for item in shares:
        ddb.Table("kernelworx-shares-ue1-dev").put_item(Item=item)

    campaigns = [
        {"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1", "catalogId": "CATALOG#cat-a"},
        {"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c2", "catalogId": "CATALOG#cat-b"},
        {"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c3-no-cat"},
        {"profileId": "PROFILE#p2", "campaignId": "CAMPAIGN#c4", "catalogId": "CATALOG#cat-c"},
        {"profileId": "PROFILE#p2", "campaignId": "CAMPAIGN#c5", "catalogId": "CATALOG#cat-a"},
        {"profileId": "PROFILE#p4", "campaignId": "CAMPAIGN#c6", "catalogId": "CATALOG#cat-hidden"},
    ]
    for item in campaigns:
        ddb.Table("kernelworx-campaigns-v2-ue1-dev").put_item(Item=item)

    status, data, _ = _call("GET", "/api/v1/catalogs/in-use")
    assert status == 200
    assert data == ["CATALOG#cat-a", "CATALOG#cat-b", "CATALOG#cat-c"]

    # Verified Unit Campaigns include their catalogId; non-admin units and rows lacking catalogId are excluded.
    ddb.Table("kernelworx-units-ue1-dev").put_item(
        Item={"pk": "UNIT#u1", "sk": "METADATA", "unitId": "UNIT#u1", "displayName": "Pack 1"}
    )
    ddb.Table("kernelworx-units-ue1-dev").put_item(
        Item={
            "pk": "UNIT#u1",
            "sk": f"GRANT#{OWNER_ACCOUNT}",
            "unitId": "UNIT#u1",
            "accountId": OWNER_ACCOUNT,
            "role": "UNIT_ADMIN",
        }
    )
    ddb.Table("kernelworx-units-ue1-dev").put_item(
        Item={"pk": "UNIT#u1", "sk": "CAMPAIGN#UC#1", "unitCampaignId": "UC#1"}
    )
    ddb.Table("kernelworx-units-ue1-dev").put_item(
        Item={"pk": "UNIT#u1", "sk": "CAMPAIGN#UC#nocat", "unitCampaignId": "UC#nocat"}
    )
    ddb.Table("kernelworx-units-ue1-dev").put_item(
        Item={"pk": "UC#1", "sk": "METADATA", "unitCampaignId": "UC#1", "catalogId": "CATALOG#cat-unit"}
    )
    ddb.Table("kernelworx-units-ue1-dev").put_item(
        Item={"pk": "UC#nocat", "sk": "METADATA", "unitCampaignId": "UC#nocat"}
    )
    status_unit, data_unit, _ = _call("GET", "/api/v1/catalogs/in-use")
    assert status_unit == 200
    assert data_unit == ["CATALOG#cat-a", "CATALOG#cat-b", "CATALOG#cat-c", "CATALOG#cat-unit"]

    status_empty, data_empty, _ = _call("GET", "/api/v1/catalogs/in-use", sub="nobody-sub")
    assert status_empty == 200
    assert data_empty == []

    assert mod._valid_shared_profile_id({"ownerAccountId": "ACCOUNT#x"}) is None
    assert (
        mod._valid_shared_profile_id(
            {"profileId": "PROFILE#x", "ownerAccountId": "ACCOUNT#x", "permissions": [123, "NOPE"]}
        )
        is None
    )


def test_get_catalog_cache_visibility_and_soft_deleted(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_catalog(ddb, "CATALOG#pub", is_public=True)
    _seed_catalog(ddb, "CATALOG#pub-del", is_public=True, is_deleted=True)
    _seed_catalog(ddb, "CATALOG#adm-del", catalog_type="ADMIN_MANAGED", is_public=False, is_deleted=True)
    _seed_catalog(ddb, "CATALOG#priv", is_public=False)
    _seed_catalog(ddb, "CATALOG#private-del", is_public=False, is_deleted=True)

    status, data, headers = _call("GET", "/api/v1/catalogs/pub", sub="stranger")
    assert status == 200 and data["catalogId"] == "CATALOG#pub"
    assert headers["Cache-Control"] == mod.MANAGED_CACHE_CONTROL
    assert "ownerAccountId" not in data and "isPublicStr" not in data
    cached_pub = catalog_cache.get("public:CATALOG#pub")
    assert cached_pub is not None and "ownerAccountId" not in cached_pub and "isPublicStr" not in cached_pub

    status_owner, data_owner, headers_owner = _call("GET", "/api/v1/catalogs/pub")
    assert status_owner == 200 and "ownerAccountId" not in data_owner
    assert headers_owner["Cache-Control"] == mod.MANAGED_CACHE_CONTROL
    catalog_cache.clear()

    status, data, headers = _call("GET", "/api/v1/catalogs/pub", sub="stranger")
    assert status == 200 and "ownerAccountId" not in data

    monkeypatch.setattr(
        mod.tables.catalogs,
        "get_item",
        lambda **kw: (_ for _ in ()).throw(AssertionError("unexpected DB read")),
    )
    status_cached, data_cached, headers_cached = _call("GET", "/api/v1/catalogs/pub")
    assert status_cached == 200 and data_cached["catalogId"] == "CATALOG#pub"
    assert headers_cached["Cache-Control"] == mod.MANAGED_CACHE_CONTROL
    assert "ownerAccountId" not in data_cached and "isPublicStr" not in data_cached
    monkeypatch.undo()

    status_pd, data_pd, headers_pd = _call("GET", "/api/v1/catalogs/pub-del")
    assert status_pd == 200 and data_pd["catalogId"] == "CATALOG#pub-del"
    assert headers_pd["Cache-Control"] == mod.NO_STORE and data_pd["ownerAccountId"] == OWNER_ACCOUNT
    assert "isPublicStr" not in data_pd
    assert catalog_cache.get("public:CATALOG#pub-del") is None
    assert _call("GET", "/api/v1/catalogs/adm-del")[1]["catalogId"] == "CATALOG#adm-del"
    assert catalog_cache.get("public:CATALOG#adm-del") is None

    status_priv, data_priv, headers_priv = _call("GET", "/api/v1/catalogs/priv")
    assert status_priv == 200 and headers_priv["Cache-Control"] == mod.NO_STORE
    assert data_priv["ownerAccountId"] == OWNER_ACCOUNT and "isPublicStr" not in data_priv
    assert catalog_cache.get("public:CATALOG#priv") is None
    assert _call("GET", "/api/v1/catalogs/private-del", sub="stranger")[0] == 404
    assert _call("GET", "/api/v1/catalogs/missing")[0] == 404

    with pytest.raises(AppError):
        mod.get_catalog(_http_req(path_params={"catalogId": ""}))


def test_create_catalog_contract_and_validations(ddb: Any) -> None:
    body = {
        "catalogName": "  My Catalog  ",
        "isPublic": True,
        "products": [
            {"productName": "Thin Mints", "description": "Minty", "priceCents": 0},
            {"productName": "Caramel Corn", "priceCents": 650, "sortOrder": 5, "description": None},
        ],
    }
    status, data, _ = _call("POST", "/api/v1/catalogs", body)
    assert status == 201
    assert data["catalogName"] == "My Catalog"
    assert data["catalogType"] == "USER_CREATED"
    assert data["isPublic"] is False
    assert "isPublicStr" not in data
    assert data["isDeleted"] is False
    assert data["ownerAccountId"] == OWNER_ACCOUNT
    assert data["products"][0]["productId"].startswith("PRODUCT#")
    assert data["products"][0]["priceCents"] == 0
    assert data["products"][0]["sortOrder"] == 0
    assert data["products"][0]["description"] == "Minty"
    assert data["products"][1]["sortOrder"] == 5
    assert "description" not in data["products"][1]
    stored = ddb.Table("kernelworx-catalogs-ue1-dev").get_item(Key={"catalogId": data["catalogId"]})["Item"]
    assert stored["products"][0]["priceCents"] == 0 and stored["isPublicStr"] == "false"
    assert data["products"][0]["productId"] != data["products"][1]["productId"]

    bad_bodies = [
        {"products": [{"productName": "A", "priceCents": 100}]},
        {"catalogName": "   ", "products": [{"productName": "A", "priceCents": 100}]},
        {"catalogName": 123, "products": [{"productName": "A", "priceCents": 100}]},
        {"catalogName": "Ok", "products": []},
        {"catalogName": "Ok"},
        {"catalogName": "Ok", "products": "nope"},
        {"catalogName": "Ok", "products": ["not-dict"]},
        {"catalogName": "Ok", "products": [{"productName": " ", "priceCents": 100}]},
        {"catalogName": "Ok", "products": [{"productName": 7, "priceCents": 100}]},
        {"catalogName": "Ok", "products": [{"productName": "A", "priceCents": 100, "price": 1.0}]},
        {"catalogName": "Ok", "products": [{"productName": "A", "priceCents": 10.5}]},
        {"catalogName": "Ok", "products": [{"productName": "A", "priceCents": "100"}]},
        {"catalogName": "Ok", "products": [{"productName": "A", "priceCents": True}]},
        {"catalogName": "Ok", "products": [{"productName": "A", "priceCents": -1}]},
        {"catalogName": "Ok", "products": [{"productName": "A", "priceCents": 100_000_000}]},
    ]
    for bad in bad_bodies:
        code, payload, _ = _call("POST", "/api/v1/catalogs", bad)
        assert code == 400, bad
        assert payload["errorCode"] == "INVALID_INPUT"

    max_ok = _call(
        "POST", "/api/v1/catalogs", {"catalogName": "Max", "products": [{"productName": "A", "priceCents": 99_999_999}]}
    )
    assert max_ok[0] == 201 and max_ok[1]["products"][0]["priceCents"] == 99_999_999

    assert _call("POST", "/api/v1/catalogs", [1, 2])[0] == 400
    assert _call("POST", "/api/v1/catalogs", None)[0] == 400


def test_product_sort_order_and_description_validation(ddb: Any) -> None:
    multi_default = _call(
        "POST",
        "/api/v1/catalogs",
        {
            "catalogName": "Defaults",
            "products": [
                {"productName": "First", "priceCents": 100, "description": "  Crunchy  "},
                {"productName": "Second", "priceCents": 200},
                {"productName": "Third", "priceCents": 300, "description": "   ", "sortOrder": -2},
            ],
        },
    )
    assert multi_default[0] == 201
    prods = multi_default[1]["products"]
    assert prods[0]["sortOrder"] == 0 and prods[0]["description"] == "Crunchy"
    assert prods[1]["sortOrder"] == 0 and "description" not in prods[1]
    assert prods[2]["sortOrder"] == -2 and "description" not in prods[2]

    bad_sort_values: list[Any] = [True, False, "1", 1.5, None, [1]]
    for value in bad_sort_values:
        prod = {"productName": "P", "priceCents": 100, "sortOrder": value}
        code, payload, _ = _call("POST", "/api/v1/catalogs", {"catalogName": "C", "products": [prod]})
        assert code == 400 and payload["message"] == "Product sortOrder must be an integer"

    for value in (123, True, ["x"], {"a": 1}):
        prod = {"productName": "P", "priceCents": 100, "description": value}
        code, payload, _ = _call("POST", "/api/v1/catalogs", {"catalogName": "C", "products": [prod]})
        assert code == 400 and payload["message"] == "Product description must be a string"

    _seed_catalog(ddb, "CATALOG#upd-prod")
    pid = ddb.Table("kernelworx-catalogs-ue1-dev").get_item(Key={"catalogId": "CATALOG#upd-prod"})["Item"]["products"][
        0
    ]["productId"]
    ok_upd = _call(
        "PUT",
        "/api/v1/catalogs/upd-prod",
        {
            "products": [
                {"productId": pid, "productName": "P", "priceCents": 100, "sortOrder": 7, "description": " ok "}
            ]
        },
    )
    assert ok_upd[0] == 200
    assert ok_upd[1]["products"][0]["sortOrder"] == 7 and ok_upd[1]["products"][0]["description"] == "ok"

    omit_desc = _call(
        "PUT",
        "/api/v1/catalogs/upd-prod",
        {"products": [{"productId": pid, "productName": "P", "priceCents": 100, "description": None}]},
    )
    assert omit_desc[0] == 200 and "description" not in omit_desc[1]["products"][0]

    for bad_prod, msg in (
        ({"productName": "P", "priceCents": 100, "sortOrder": True}, "Product sortOrder must be an integer"),
        ({"productName": "P", "priceCents": 100, "description": 9}, "Product description must be a string"),
    ):
        code, payload, _ = _call("PUT", "/api/v1/catalogs/upd-prod", {"products": [bad_prod]})
        assert code == 400 and payload["message"] == msg


def test_update_catalog_product_id_rules_and_errors(ddb: Any) -> None:
    _seed_catalog(
        ddb,
        "CATALOG#mine",
        products=[
            "legacy-non-dict",
            {"productId": "PRODUCT#keep", "productName": "Old", "priceCents": 100},
            {"productName": "no-id"},
        ],
    )
    _seed_catalog(ddb, "CATALOG#pub-other", owner=OTHER_ACCOUNT, is_public=True)
    _seed_catalog(ddb, "CATALOG#priv-other", owner=OTHER_ACCOUNT, is_public=False)
    _seed_catalog(ddb, "CATALOG#mine-del", is_deleted=True)

    body = {
        "catalogName": "Updated",
        "products": [
            {"productId": "PRODUCT#keep", "productName": "Kept", "priceCents": 700, "description": "d"},
            {"productName": "Fresh", "priceCents": 50},
            {"productName": "AlsoFresh", "priceCents": 60},
        ],
    }
    catalog_cache.set("public:CATALOG#mine", {"stale": True})
    catalog_cache.set("managed:all", [{"stale": True}])
    status, updated, _ = _call("PUT", "/api/v1/catalogs/mine", body)
    assert status == 200
    assert updated["catalogName"] == "Updated"
    assert updated["products"][0]["productId"] == "PRODUCT#keep"
    assert updated["products"][0]["priceCents"] == 700
    assert updated["products"][1]["productId"].startswith("PRODUCT#")
    assert updated["products"][2]["productId"] != updated["products"][1]["productId"]
    assert catalog_cache.get("public:CATALOG#mine") is None
    assert catalog_cache.get("managed:all") is None

    kept_default = _call(
        "PUT", "/api/v1/catalogs/mine", {"products": [{"productName": "NoNameField", "priceCents": 1}]}
    )[1]
    assert kept_default["catalogName"] == "Updated"

    existing_pid = kept_default["products"][0]["productId"]
    bad_update_bodies = [
        {"products": [{"productId": "PRODUCT#unknown", "productName": "X", "priceCents": 1}]},
        {"products": [{"productId": 123, "productName": "X", "priceCents": 1}]},
        {"products": [{"productId": None, "productName": "X", "priceCents": 1}]},
        {
            "products": [
                {"productId": existing_pid, "productName": "A", "priceCents": 1},
                {"productId": existing_pid, "productName": "B", "priceCents": 2},
            ]
        },
        {"products": [{"productId": existing_pid, "productName": "A", "priceCents": 1, "price": 1}]},
        {"products": ["not-dict"]},
        {"products": [{"productId": existing_pid, "priceCents": 1}]},
        {"products": [{"productId": existing_pid, "productName": "A", "priceCents": 100_000_000}]},
        {"products": []},
    ]
    for bad in bad_update_bodies:
        assert _call("PUT", "/api/v1/catalogs/mine", bad)[0] == 400, bad

    _seed_catalog(ddb, "CATALOG#weird-products", products="not-a-list")
    assert (
        _call("PUT", "/api/v1/catalogs/weird-products", {"products": [{"productName": "N", "priceCents": 2}]})[0] == 200
    )

    assert _call("PUT", "/api/v1/catalogs/does-not-exist", body)[0] == 404
    assert _call("PUT", "/api/v1/catalogs/pub-other", body)[0] == 403
    assert _call("PUT", "/api/v1/catalogs/priv-other", body)[0] == 404
    assert _call("PUT", "/api/v1/catalogs/mine-del", body)[0] == 409


def test_delete_catalog_guards_soft_delete_and_errors(ddb: Any) -> None:
    _seed_catalog(ddb, "CATALOG#unused")
    _seed_catalog(ddb, "CATALOG#camp-used")
    _seed_catalog(ddb, "CATALOG#unit-used")
    _seed_catalog(ddb, "CATALOG#pub-other", owner=OTHER_ACCOUNT, is_public=True)
    _seed_catalog(ddb, "CATALOG#priv-other", owner=OTHER_ACCOUNT)

    ddb.Table("kernelworx-campaigns-v2-ue1-dev").put_item(
        Item={"profileId": "PROFILE#p1", "campaignId": "CAMPAIGN#c1", "catalogId": "CATALOG#camp-used"}
    )
    ddb.Table("kernelworx-units-ue1-dev").put_item(
        Item={"pk": "UC#uc1", "sk": "METADATA", "catalogId": "CATALOG#unit-used"}
    )

    assert _call("DELETE", "/api/v1/catalogs/camp-used")[0] == 409
    assert _call("DELETE", "/api/v1/catalogs/unit-used")[0] == 409

    catalog_cache.set("public:CATALOG#unused", {"x": 1})
    catalog_cache.set("managed:all", [{"x": 1}])
    status, data, _ = _call("DELETE", "/api/v1/catalogs/unused")
    assert status == 200 and data == {"deleted": True}
    assert catalog_cache.get("public:CATALOG#unused") is None
    assert catalog_cache.get("managed:all") is None
    row = ddb.Table("kernelworx-catalogs-ue1-dev").get_item(Key={"catalogId": "CATALOG#unused"})["Item"]
    assert row["isDeleted"] is True

    assert _call("DELETE", "/api/v1/catalogs/pub-other")[0] == 403
    assert _call("DELETE", "/api/v1/catalogs/priv-other")[0] == 404
    assert _call("DELETE", "/api/v1/catalogs/none")[0] == 404


def test_admin_managed_write_requires_admin_and_mfa_and_updates_is_public(ddb: Any) -> None:
    _seed_catalog(
        ddb,
        "CATALOG#adm-managed",
        owner=OWNER_ACCOUNT,
        catalog_type="ADMIN_MANAGED",
        is_public=False,
    )
    path_params = {"catalogId": "CATALOG#adm-managed"}
    body = {"catalogName": "Managed Renamed", "products": [{"productName": "Popcorn", "priceCents": 250}]}

    with pytest.raises(AppError) as non_admin_upd:
        mod.update_catalog(_http_req("PUT", body=body, path_params=path_params, is_admin=False, has_mfa=True))
    assert non_admin_upd.value.error_code == "FORBIDDEN"

    for is_admin, has_mfa, expected_code in (
        (False, True, "FORBIDDEN"),
        (True, False, "MFA_REQUIRED"),
    ):
        with pytest.raises(AppError) as exc_info:
            mod.delete_catalog(_http_req("DELETE", path_params=path_params, is_admin=is_admin, has_mfa=has_mfa))
        assert exc_info.value.error_code == expected_code

    with pytest.raises(AppError) as upd_mfa_exc:
        mod.update_catalog(_http_req("PUT", body=body, path_params=path_params, is_admin=True, has_mfa=False))
    assert upd_mfa_exc.value.error_code == "MFA_REQUIRED"

    for bad_flag in ("true", 1, None, [True]):
        with pytest.raises(AppError) as bad_flag_exc:
            mod.update_catalog(
                _http_req(
                    "PUT",
                    body={**body, "isPublic": bad_flag},
                    path_params=path_params,
                    is_admin=True,
                    has_mfa=True,
                )
            )
        assert bad_flag_exc.value.error_code == "INVALID_INPUT"

    for flag, expected_str in ((True, "true"), (False, "false")):
        ok = mod.update_catalog(
            _http_req(
                "PUT",
                body={**body, "isPublic": flag},
                path_params=path_params,
                is_admin=True,
                has_mfa=True,
            )
        )
        assert ok.status_code == 200
        payload = json.loads(ok.body)
        assert payload["isPublic"] is flag and "isPublicStr" not in payload
        assert "ownerAccountId" not in payload
        stored = ddb.Table("kernelworx-catalogs-ue1-dev").get_item(Key={"catalogId": "CATALOG#adm-managed"})["Item"]
        assert stored["isPublic"] is flag and stored["isPublicStr"] == expected_str

    delete_ok = mod.delete_catalog(_http_req("DELETE", path_params=path_params, is_admin=True, has_mfa=True))
    assert delete_ok.status_code == 200


def test_admin_user_catalog_delete_and_update_rules(ddb: Any) -> None:
    _seed_catalog(ddb, "CATALOG#user-pub-admin", owner=OTHER_ACCOUNT, is_public=True)
    _seed_catalog(ddb, "CATALOG#user-priv-admin", owner=OTHER_ACCOUNT, is_public=False)
    path_pub = {"catalogId": "CATALOG#user-pub-admin"}
    body = {"products": [{"productName": "N", "priceCents": 100}]}

    with pytest.raises(AppError) as admin_upd_user_cat:
        mod.update_catalog(_http_req("PUT", body=body, path_params=path_pub, is_admin=True, has_mfa=True))
    assert admin_upd_user_cat.value.error_code == "FORBIDDEN"

    with pytest.raises(AppError) as del_mfa_exc:
        mod.delete_catalog(_http_req("DELETE", path_params=path_pub, is_admin=True, has_mfa=False))
    assert del_mfa_exc.value.error_code == "MFA_REQUIRED"

    del_priv_as_admin = mod.delete_catalog(
        _http_req("DELETE", path_params={"catalogId": "CATALOG#user-priv-admin"}, is_admin=True, has_mfa=True)
    )
    assert del_priv_as_admin.status_code == 200

    del_pub_as_admin = mod.delete_catalog(_http_req("DELETE", path_params=path_pub, is_admin=True, has_mfa=True))
    assert del_pub_as_admin.status_code == 200

    _seed_catalog(ddb, "CATALOG#user-pub-mfa-del", owner=OTHER_ACCOUNT, is_public=True)
    with pytest.raises(AppError) as pub_del_mfa:
        mod.delete_catalog(
            _http_req("DELETE", path_params={"catalogId": "CATALOG#user-pub-mfa-del"}, is_admin=True, has_mfa=False)
        )
    assert pub_del_mfa.value.error_code == "MFA_REQUIRED"

    _seed_catalog(ddb, "CATALOG#user-pub-del", owner=OTHER_ACCOUNT, is_public=True)
    with pytest.raises(AppError) as non_admin_del:
        mod.delete_catalog(
            _http_req("DELETE", path_params={"catalogId": "CATALOG#user-pub-del"}, is_admin=False, has_mfa=True)
        )
    assert non_admin_del.value.error_code == "FORBIDDEN"


def test_update_catalog_conditional_write_failures(ddb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_catalog(ddb, "CATALOG#cond-fail")
    body = {"products": [{"productName": "P", "priceCents": 100}]}
    path_params = {"catalogId": "CATALOG#cond-fail"}

    def _raise_client(code: str) -> Any:
        def _put(**kwargs: Any) -> Any:
            raise ClientError({"Error": {"Code": code, "Message": "boom"}}, "PutItem")

        return _put

    monkeypatch.setattr(mod.tables.catalogs, "put_item", _raise_client("ConditionalCheckFailedException"))
    with pytest.raises(AppError) as exc_info:
        mod.update_catalog(_http_req("PUT", body=body, path_params=path_params))
    assert exc_info.value.error_code == "CONFLICT"

    monkeypatch.setattr(mod.tables.catalogs, "put_item", _raise_client("ProvisionedThroughputExceededException"))
    with pytest.raises(ClientError):
        mod.update_catalog(_http_req("PUT", body=body, path_params=path_params))


def _log_entries(captured_out: str, message: str) -> list[dict[str, Any]]:
    return [
        entry
        for line in captured_out.splitlines()
        if line.startswith("{")
        for entry in [json.loads(line)]
        if entry.get("message") == message
    ]


def test_soft_deleted_catalog_owner_visibility_and_ss_permissions(ddb: Any) -> None:
    _seed_catalog(ddb, "CATALOG#pub-del-2", is_public=True, is_deleted=True)
    _seed_catalog(ddb, "CATALOG#adm-del-2", catalog_type="ADMIN_MANAGED", is_public=False, is_deleted=True)

    status_owner, data_owner, _ = _call("GET", "/api/v1/catalogs/pub-del-2")
    assert status_owner == 200 and data_owner["ownerAccountId"] == OWNER_ACCOUNT
    status_stranger, data_stranger, _ = _call("GET", "/api/v1/catalogs/pub-del-2", sub="stranger")
    assert status_stranger == 200 and "ownerAccountId" not in data_stranger

    status_adm, data_adm, _ = _call("GET", "/api/v1/catalogs/adm-del-2")
    assert status_adm == 200 and "ownerAccountId" not in data_adm

    _seed_profile(ddb, "ACCOUNT#owner-ss", "PROFILE#p-ss")
    ddb.Table("kernelworx-shares-ue1-dev").put_item(
        Item={
            "profileId": "PROFILE#p-ss",
            "targetAccountId": OWNER_ACCOUNT,
            "ownerAccountId": "ACCOUNT#owner-ss",
            "permissions": {"write"},
        }
    )
    ddb.Table("kernelworx-campaigns-v2-ue1-dev").put_item(
        Item={"profileId": "PROFILE#p-ss", "campaignId": "CAMPAIGN#c-ss", "catalogId": "CATALOG#cat-ss"}
    )
    status_in_use, data_in_use, _ = _call("GET", "/api/v1/catalogs/in-use")
    assert status_in_use == 200 and "CATALOG#cat-ss" in data_in_use
    assert (
        mod._valid_shared_profile_id(
            {"profileId": "PROFILE#p-ss", "ownerAccountId": "ACCOUNT#owner-ss", "permissions": {"read"}}
        )
        == "PROFILE#p-ss"
    )


def test_admin_catalog_audit_logs_and_managed_update_without_flag(ddb: Any, capsys: pytest.CaptureFixture[str]) -> None:
    _seed_catalog(ddb, "CATALOG#adm-audit", owner=OWNER_ACCOUNT, catalog_type="ADMIN_MANAGED", is_public=True)
    _seed_catalog(ddb, "CATALOG#user-other", owner=OTHER_ACCOUNT)
    _seed_catalog(ddb, "CATALOG#user-mine", owner=OWNER_ACCOUNT)

    body = {"catalogName": "Managed Edit", "products": [{"productName": "Popcorn", "priceCents": 300}]}
    ok = mod.update_catalog(
        _http_req("PUT", body=body, path_params={"catalogId": "CATALOG#adm-audit"}, sub="admin-sub-7", is_admin=True)
    )
    assert ok.status_code == 200
    assert "ownerAccountId" not in json.loads(ok.body)
    entries = _log_entries(capsys.readouterr().out, "Admin catalog updated")
    assert len(entries) == 1
    assert entries[0]["catalog_id"] == "CATALOG#adm-audit" and entries[0]["actor_sub"] == "admin-sub-7"

    del_admin = mod.delete_catalog(
        _http_req("DELETE", path_params={"catalogId": "CATALOG#user-other"}, sub="admin-sub-7", is_admin=True)
    )
    assert del_admin.status_code == 200
    entries = _log_entries(capsys.readouterr().out, "Privileged catalog deleted")
    assert len(entries) == 1
    assert entries[0]["catalog_id"] == "CATALOG#user-other" and entries[0]["actor_sub"] == "admin-sub-7"

    mod.update_catalog(_http_req("PUT", body=body, path_params={"catalogId": "CATALOG#user-mine"}))
    mod.delete_catalog(_http_req("DELETE", path_params={"catalogId": "CATALOG#user-mine"}))
    plain_out = capsys.readouterr().out
    assert _log_entries(plain_out, "Admin catalog updated") == []
    assert _log_entries(plain_out, "Privileged catalog deleted") == []
