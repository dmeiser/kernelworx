from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.money import MAX_PRICE_CENTS, parse_request_cents
    from src.utils import unit_auth
    from src.utils.auth import normalize_permissions
    from src.utils.dynamodb import batch_get_chunked, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.ids import ensure_account_id, ensure_catalog_id
    from src.utils.logging import get_logger
    from src.utils.memory_cache import catalog_cache
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain.money import MAX_PRICE_CENTS, parse_request_cents
        from utils import unit_auth
        from utils.auth import normalize_permissions
        from utils.dynamodb import batch_get_chunked, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import Router, json_response
        from utils.ids import ensure_account_id, ensure_catalog_id
        from utils.logging import get_logger
        from utils.memory_cache import catalog_cache
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain.money import MAX_PRICE_CENTS, parse_request_cents
        from ..utils import unit_auth
        from ..utils.auth import normalize_permissions
        from ..utils.dynamodb import batch_get_chunked, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import Router, json_response
        from ..utils.ids import ensure_account_id, ensure_catalog_id
        from ..utils.logging import get_logger
        from ..utils.memory_cache import catalog_cache
        from ..utils.pagination import query_all_items

from .ui_catalogs import register_ui_routes

MANAGED_CACHE_KEY = "managed:all"
MANAGED_CACHE_CONTROL = "private, max-age=300, stale-while-revalidate=600"
NO_STORE = "no-store"

logger = get_logger(__name__)
router = Router()


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _caller_id(req: HttpRequest) -> str:
    raw = req.caller_account_id or req.caller_sub
    if not raw:
        raise AppError(ErrorCode.UNAUTHORIZED, "Unauthorized")
    return cast(str, ensure_account_id(raw))


def _body(req: HttpRequest) -> dict[str, Any]:
    body = req.json_body
    if not isinstance(body, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Request body must be a JSON object")
    return body


def _db_catalog_id(raw: str) -> str:
    cid = ensure_catalog_id(raw)
    if not cid:
        raise AppError(ErrorCode.INVALID_INPUT, "catalogId is required")
    return cid


def _is_public_or_managed(item: Mapping[str, Any]) -> bool:
    return item.get("isPublic") is True or item.get("catalogType") == "ADMIN_MANAGED"


def _can_read_catalog(item: Mapping[str, Any], caller_id: str) -> bool:
    return item.get("ownerAccountId") == caller_id or _is_public_or_managed(item)


def _catalog_name(body: Mapping[str, Any], default: str | None = None) -> str:
    name = body.get("catalogName", default)
    if not isinstance(name, str) or not name.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Catalog name is required")
    return name.strip()


def _products_list(body: Mapping[str, Any]) -> list[Any]:
    products = body.get("products")
    if not isinstance(products, list) or not products:
        raise AppError(ErrorCode.INVALID_INPUT, "products must be a non-empty array")
    return products


def _product_price_cents(raw: Mapping[str, Any]) -> int:
    if "price" in raw:
        raise AppError(ErrorCode.INVALID_INPUT, "price is not accepted; send integer priceCents")
    return parse_request_cents(raw.get("priceCents"), allow_zero=True, max_cents=MAX_PRICE_CENTS)


def _product_name(raw: Mapping[str, Any]) -> str:
    name = raw.get("productName")
    if not isinstance(name, str) or not name.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "Product name is required")
    return name.strip()


def _product_sort_order(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, "Product sortOrder must be an integer")
    return value


def _product_description(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, "Product description must be a string")
    return value.strip() or None


def _product_entry(product_id: str, raw: Mapping[str, Any]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "productId": product_id,
        "productName": _product_name(raw),
        "priceCents": _product_price_cents(raw),
        "sortOrder": _product_sort_order(raw.get("sortOrder", 0)),
    }
    description = _product_description(raw.get("description"))
    if description is not None:
        entry["description"] = description
    return entry


def _build_new_product(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each product must be an object")
    return _product_entry(f"PRODUCT#{uuid.uuid4()}", raw)


def _existing_product_ids(item: Mapping[str, Any]) -> set[str]:
    products = item.get("products")
    if not isinstance(products, list):
        return set()
    return {p["productId"] for p in products if isinstance(p, dict) and isinstance(p.get("productId"), str)}


def _resolve_product_id(raw: Mapping[str, Any], existing_ids: set[str], seen_ids: set[str]) -> str:
    if "productId" not in raw:
        return f"PRODUCT#{uuid.uuid4()}"
    pid = raw["productId"]
    if not isinstance(pid, str) or pid not in existing_ids:
        raise AppError(ErrorCode.INVALID_INPUT, "productId is unknown for this catalog")
    if pid in seen_ids:
        raise AppError(ErrorCode.INVALID_INPUT, f"Duplicate productId: {pid}")
    seen_ids.add(pid)
    return pid


def _build_updated_product(
    raw: Any,
    existing_ids: set[str],
    seen_ids: set[str],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each product must be an object")
    pid = _resolve_product_id(raw, existing_ids, seen_ids)
    return _product_entry(pid, raw)


def _project_catalog(item: Mapping[str, Any], *, include_owner: bool) -> dict[str, Any]:
    view = {key: value for key, value in item.items() if key != "isPublicStr"}
    if not include_owner:
        view.pop("ownerAccountId", None)
    return view


def _catalog_for_write(db_id: str, req: HttpRequest, caller_id: str, *, allow_admin_delete: bool) -> dict[str, Any]:
    item = tables.catalogs.get_item(Key={"catalogId": db_id}, ConsistentRead=True).get("Item")
    if not item:
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    if item.get("catalogType") == "ADMIN_MANAGED":
        if not req.is_admin:
            raise AppError(ErrorCode.FORBIDDEN, "Admin access required")
        if not req.has_mfa:
            raise AppError(ErrorCode.MFA_REQUIRED, "MFA required")
        return dict(item)
    if item.get("ownerAccountId") != caller_id:
        if allow_admin_delete and req.is_admin:
            if not req.has_mfa:
                raise AppError(ErrorCode.MFA_REQUIRED, "MFA required")
            return dict(item)
        if _is_public_or_managed(item):
            raise AppError(ErrorCode.FORBIDDEN, "You do not own this catalog")
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    return dict(item)


def _invalidate_catalog_cache(db_id: str) -> None:
    catalog_cache.invalidate(f"public:{db_id}")
    catalog_cache.invalidate(MANAGED_CACHE_KEY)


def _valid_shared_profile_id(share: Mapping[str, Any]) -> str | None:
    perms = normalize_permissions(share.get("permissions", []))
    pid = share.get("profileId")
    owner = share.get("ownerAccountId")
    if not perms or not pid or not owner:
        return None
    if not any(p in ("READ", "WRITE") for p in perms):
        return None
    resp = tables.profiles.get_item(Key={"ownerAccountId": owner, "profileId": pid}, ConsistentRead=True)
    return str(pid) if "Item" in resp else None


def _accessible_profile_ids(caller_id: str) -> set[str]:
    owned = query_all_items(
        tables.profiles,
        {
            "KeyConditionExpression": "ownerAccountId = :owner",
            "ExpressionAttributeValues": {":owner": caller_id},
            "ProjectionExpression": "profileId",
        },
    )
    ids = {str(row["profileId"]) for row in owned}
    shares = query_all_items(
        tables.shares,
        {
            "IndexName": "targetAccountId-index",
            "KeyConditionExpression": "targetAccountId = :target",
            "ExpressionAttributeValues": {":target": caller_id},
        },
    )
    for share in shares:
        shared_pid = _valid_shared_profile_id(share)
        if shared_pid:
            ids.add(shared_pid)
    return ids


def _catalog_in_use(db_id: str) -> bool:
    camp = tables.campaigns.query(
        IndexName="catalogId-index",
        KeyConditionExpression="catalogId = :cid",
        ExpressionAttributeValues={":cid": db_id},
        Limit=1,
    )
    if camp.get("Items"):
        return True
    unit = tables.units.query(
        IndexName="catalogId-index",
        KeyConditionExpression="catalogId = :cid",
        ExpressionAttributeValues={":cid": db_id},
        Limit=1,
    )
    return bool(unit.get("Items"))


def confirm_catalog_items(
    candidate_ids: Sequence[str],
    *,
    predicate: Callable[[dict[str, Any]], bool],
) -> list[dict[str, Any]]:
    unique_ids = list(dict.fromkeys(cid for cid in candidate_ids if cid))
    if not unique_ids:
        return []
    by_id: dict[str, dict[str, Any]] = {}

    def _collect(item: dict[str, Any]) -> None:
        cid = item.get("catalogId")
        if isinstance(cid, str) and cid:
            by_id[cid] = item

    batch_get_chunked(
        tables.catalogs.table_name,
        [{"catalogId": cid} for cid in unique_ids],
        _collect,
        consistent_read=True,
    )
    return [by_id[cid] for cid in unique_ids if cid in by_id and predicate(by_id[cid])]


def _is_active_public_managed(item: Mapping[str, Any]) -> bool:
    return item.get("catalogType") == "ADMIN_MANAGED" and item.get("isPublic") is True and not item.get("isDeleted")


def fetch_managed_catalogs_fresh() -> list[dict[str, Any]]:
    rows = query_all_items(
        tables.catalogs,
        {
            "IndexName": "isPublic-createdAt-index",
            "KeyConditionExpression": "isPublicStr = :isPublicStr",
            "FilterExpression": "catalogType = :managed AND (attribute_not_exists(isDeleted) OR isDeleted = :false)",
            "ExpressionAttributeValues": {":isPublicStr": "true", ":managed": "ADMIN_MANAGED", ":false": False},
            "ProjectionExpression": "catalogId",
        },
    )
    candidate_ids = [str(row["catalogId"]) for row in rows if row.get("catalogId")]
    confirmed = confirm_catalog_items(candidate_ids, predicate=_is_active_public_managed)
    return [_project_catalog(row, include_owner=False) for row in confirmed]


# Spec §7.2 mandates browser caching here; http_router merges Vary: Authorization, HX-Request, HX-Target,
# while admin-operations writes via its own no-store /api/{ui,v1}/admin/catalogs routes.
@router.route("GET", "/api/v1/catalogs/managed", cache_control=MANAGED_CACHE_CONTROL)
def list_managed_catalogs(req: HttpRequest) -> HttpResponse:
    _caller_id(req)
    cached = catalog_cache.get(MANAGED_CACHE_KEY)
    if cached is not None:
        return json_response(cached, cache_control=MANAGED_CACHE_CONTROL)
    items = fetch_managed_catalogs_fresh()
    catalog_cache.set(MANAGED_CACHE_KEY, items)
    return json_response(items, cache_control=MANAGED_CACHE_CONTROL)


@router.route("GET", "/api/v1/catalogs/mine", cache_control=NO_STORE)
def list_my_catalogs(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    rows = query_all_items(
        tables.catalogs,
        {
            "IndexName": "ownerAccountId-index",
            "KeyConditionExpression": "ownerAccountId = :owner",
            "FilterExpression": "attribute_not_exists(isDeleted) OR isDeleted = :false",
            "ExpressionAttributeValues": {":owner": caller_id, ":false": False},
            "ProjectionExpression": "catalogId",
        },
    )
    candidate_ids = [str(row["catalogId"]) for row in rows if row.get("catalogId")]
    confirmed = confirm_catalog_items(
        candidate_ids,
        predicate=lambda item: item.get("ownerAccountId") == caller_id and not item.get("isDeleted"),
    )
    items = [_project_catalog(row, include_owner=True) for row in confirmed]
    return json_response(items, cache_control=NO_STORE)


def _unit_campaign_catalog_ids(caller_id: str) -> set[str]:
    uc_ids: list[str] = []
    for unit_meta, _ in unit_auth.list_caller_unit_grants(caller_id):
        unit_pk = str(unit_meta["unitId"])
        rows = query_all_items(
            tables.units,
            {
                "KeyConditionExpression": Key("pk").eq(unit_pk) & Key("sk").begins_with("CAMPAIGN#"),
                "ProjectionExpression": "unitCampaignId",
                "ConsistentRead": True,
            },
        )
        uc_ids.extend(str(row["unitCampaignId"]) for row in rows if row.get("unitCampaignId"))
    unique_uc_ids = list(dict.fromkeys(uc_ids))
    catalog_ids: set[str] = set()

    def _on_uc(item: dict[str, Any]) -> None:
        if item.get("catalogId"):
            catalog_ids.add(str(item["catalogId"]))

    batch_get_chunked(
        tables.units.table_name,
        [{"pk": uc_id, "sk": "METADATA"} for uc_id in unique_uc_ids],
        _on_uc,
        consistent_read=True,
    )
    return catalog_ids


@router.route("GET", "/api/v1/catalogs/in-use", cache_control=NO_STORE)
def list_in_use_catalogs(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    profile_ids = _accessible_profile_ids(caller_id)
    catalog_ids: set[str] = set()
    for pid in profile_ids:
        campaigns = query_all_items(
            tables.campaigns,
            {
                "KeyConditionExpression": "profileId = :pid",
                "ExpressionAttributeValues": {":pid": pid},
                "ProjectionExpression": "catalogId",
            },
        )
        for campaign in campaigns:
            if campaign.get("catalogId"):
                catalog_ids.add(str(campaign["catalogId"]))
    catalog_ids.update(_unit_campaign_catalog_ids(caller_id))
    return json_response(sorted(catalog_ids), cache_control=NO_STORE)


@router.route("GET", "/api/v1/catalogs/{catalogId}", cache_control=NO_STORE)
def get_catalog(req: HttpRequest) -> HttpResponse:
    db_id = _db_catalog_id(req.path_params["catalogId"])
    cache_key = f"public:{db_id}"
    cached = catalog_cache.get(cache_key)
    if cached is not None:
        return json_response(cached, cache_control=MANAGED_CACHE_CONTROL)
    item = tables.catalogs.get_item(Key={"catalogId": db_id}, ConsistentRead=True).get("Item")
    caller_id = _caller_id(req)
    if not item or not _can_read_catalog(item, caller_id):
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    if _is_public_or_managed(item) and not item.get("isDeleted"):
        public_view = _project_catalog(item, include_owner=False)
        catalog_cache.set(cache_key, public_view)
        return json_response(public_view, cache_control=MANAGED_CACHE_CONTROL)
    include_owner = item.get("ownerAccountId") == caller_id and item.get("catalogType") != "ADMIN_MANAGED"
    return json_response(_project_catalog(item, include_owner=include_owner), cache_control=NO_STORE)


@router.route("POST", "/api/v1/catalogs")
def create_catalog(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    body = _body(req)
    name = _catalog_name(body)
    raw_products = _products_list(body)
    now = _now_iso()
    item: dict[str, Any] = {
        "catalogId": f"CATALOG#{uuid.uuid4()}",
        "catalogName": name,
        "catalogType": "USER_CREATED",
        "ownerAccountId": caller_id,
        "isPublic": False,
        "isPublicStr": "false",
        "products": [_build_new_product(p) for p in raw_products],
        "isDeleted": False,
        "createdAt": now,
        "updatedAt": now,
    }
    tables.catalogs.put_item(Item=item)
    return json_response(_project_catalog(item, include_owner=True), status_code=201)


def _apply_catalog_public_flag(existing: Mapping[str, Any], body: Mapping[str, Any], updated: dict[str, Any]) -> None:
    if existing.get("catalogType") != "ADMIN_MANAGED" or "isPublic" not in body:
        return
    is_public = body["isPublic"]
    if not isinstance(is_public, bool):
        raise AppError(ErrorCode.INVALID_INPUT, "isPublic must be a boolean")
    updated["isPublic"] = is_public
    updated["isPublicStr"] = "true" if is_public else "false"


def _put_catalog_update(updated: Mapping[str, Any]) -> None:
    try:
        tables.catalogs.put_item(
            Item=updated,
            ConditionExpression="attribute_exists(catalogId) AND (attribute_not_exists(isDeleted) OR isDeleted = :false)",
            ExpressionAttributeValues={":false": False},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise AppError(ErrorCode.CONFLICT, "Catalog is deleted or was modified concurrently") from None
        raise


@router.route("PUT", "/api/v1/catalogs/{catalogId}", cache_control=NO_STORE)
def update_catalog(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    db_id = _db_catalog_id(req.path_params["catalogId"])
    existing = _catalog_for_write(db_id, req, caller_id, allow_admin_delete=False)
    if existing.get("isDeleted"):
        raise AppError(ErrorCode.CONFLICT, "Catalog is deleted")
    body = _body(req)
    raw_products = _products_list(body)
    existing_ids = _existing_product_ids(existing)
    seen_ids: set[str] = set()
    updated = {
        **existing,
        "catalogName": _catalog_name(body, existing.get("catalogName")),
        "products": [_build_updated_product(p, existing_ids, seen_ids) for p in raw_products],
        "updatedAt": _now_iso(),
    }
    _apply_catalog_public_flag(existing, body, updated)
    _put_catalog_update(updated)
    _invalidate_catalog_cache(db_id)
    if existing.get("catalogType") == "ADMIN_MANAGED":
        logger.info("Admin catalog updated", catalog_id=db_id, actor_sub=req.caller_sub)
    include_owner = updated.get("ownerAccountId") == caller_id and updated.get("catalogType") != "ADMIN_MANAGED"
    return json_response(_project_catalog(updated, include_owner=include_owner), cache_control=NO_STORE)


@router.route("DELETE", "/api/v1/catalogs/{catalogId}", cache_control=NO_STORE)
def delete_catalog(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    db_id = _db_catalog_id(req.path_params["catalogId"])
    existing = _catalog_for_write(db_id, req, caller_id, allow_admin_delete=True)
    if _catalog_in_use(db_id):
        raise AppError(ErrorCode.CONFLICT, "Catalog is in use by a campaign or Unit Campaign")
    tables.catalogs.update_item(
        Key={"catalogId": db_id},
        UpdateExpression="SET isDeleted = :t, updatedAt = :now",
        ExpressionAttributeValues={":t": True, ":now": _now_iso()},
    )
    _invalidate_catalog_cache(db_id)
    if existing.get("catalogType") == "ADMIN_MANAGED" or existing.get("ownerAccountId") != caller_id:
        logger.info("Privileged catalog deleted", catalog_id=db_id, actor_sub=req.caller_sub)
    return json_response({"deleted": True}, cache_control=NO_STORE)


register_ui_routes(router)
lambda_handler = router.as_lambda_handler()
