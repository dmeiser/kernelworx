from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

from .inventory_fulfillment_ops import (
    _member_seller_name as _member_seller_name,
)
from .inventory_fulfillment_ops import (
    fulfill_unit_order as fulfill_unit_order,
)
from .inventory_fulfillment_ops import (
    list_unit_orders as list_unit_orders,
)
from .inventory_fulfillment_ops import (
    reverse_unit_order_fulfillment as reverse_unit_order_fulfillment,
)

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.handlers.ui_inventory import register_ui_routes
    from src.storage import unit_ledger as ledger
    from src.storage.uow import TransactUnitOfWork, expected_version_condition
    from src.utils import ids, unit_auth
    from src.utils.dynamodb import batch_get_chunked, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.logging import get_logger
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from handlers.ui_inventory import register_ui_routes
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils import ids, unit_auth
        from utils.dynamodb import batch_get_chunked, tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.logging import get_logger
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..handlers.ui_inventory import register_ui_routes
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils import ids, unit_auth
        from ..utils.dynamodb import batch_get_chunked, tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.logging import get_logger
        from ..utils.pagination import query_all_items

logger = get_logger(__name__)
router = Router()

_DEFAULT_PAGE_LIMIT = 50
_MAX_PAGE_LIMIT = 100
_UNIT_ORDERS_GSI = "unitCampaignId-orderSortKey-index"
_PROFILE_ID_GSI = "profileId-index"
_FORBIDDEN_ID_CHARS: frozenset[str] = frozenset({"#", "/", "\\"})

# Re-exported shared ledger helpers for callers and unit tests.
_as_int = ledger.as_int
_build_movement_item = ledger.build_movement_item
_format_movement = ledger.format_movement


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) <= 0x1F or ord(ch) == 0x7F for ch in value)


def _has_forbidden_id_chars(value: str) -> bool:
    return any(ch in _FORBIDDEN_ID_CHARS for ch in value)


def _require_dict_body(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Request body must be a JSON object")
    return raw


def _require_non_blank_str(raw: Any, label: str) -> str:
    if not isinstance(raw, str) or _has_control_chars(raw) or not raw.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is required")
    return raw.strip()


def _require_profile_id(raw: Any) -> str:
    cleaned = _require_non_blank_str(raw, "profileId")
    normalized = ids.ensure_profile_id(cleaned)
    suffix = ids.strip_prefix(normalized)
    if not normalized or not suffix or _has_forbidden_id_chars(suffix):
        raise AppError(ErrorCode.INVALID_INPUT, "profileId is invalid")
    return normalized


def _optional_expected_version(raw: Any, label: str) -> int | None:
    if raw is None:
        return None
    return inv_d.validate_expected_version(raw, label=label)


def _actor_label(req: HttpRequest) -> str:
    # Read identity from Cognito claims directly so this role needs zero accounts-table access.
    email = req.claims.get("email")
    if isinstance(email, str) and email.strip():
        return email.strip()
    return str(req.caller_account_id)


def _normalize_uc_pk(raw_unit_campaign_id: str) -> str:
    normalized = ids.ensure_unit_campaign_id(raw_unit_campaign_id.strip())
    if not normalized or not ids.strip_prefix(normalized):
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")
    return normalized


def _require_unit_campaign_admin(
    caller_account_id: str,
    raw_unit_campaign_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    unit_campaign_pk = _normalize_uc_pk(raw_unit_campaign_id)
    unit_campaign = tables.units.get_item(
        Key={"pk": unit_campaign_pk, "sk": "METADATA"},
        ConsistentRead=True,
    ).get("Item")
    if not isinstance(unit_campaign, Mapping) or not unit_campaign.get("unitId"):
        raise AppError(ErrorCode.NOT_FOUND, "Unit Campaign not found")
    unit_meta, _ = unit_auth.verify_unit_admin(caller_account_id, str(unit_campaign["unitId"]))
    return unit_meta, dict(unit_campaign)


def _resolve_uc_admin(
    req: HttpRequest,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if verified_uc is not None:
        return verified_uc
    assert req.caller_account_id is not None
    return _require_unit_campaign_admin(req.caller_account_id, req.path_params["unitCampaignId"])


def _load_catalog(catalog_id: str) -> dict[str, Any]:
    item = tables.catalogs.get_item(Key={"catalogId": catalog_id}, ConsistentRead=True).get("Item")
    if not isinstance(item, Mapping):
        raise AppError(ErrorCode.NOT_FOUND, "Catalog not found")
    return dict(item)


def _catalog_products_map(catalog: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    products_map: dict[str, dict[str, Any]] = {}
    for entry in catalog.get("products") or []:
        if isinstance(entry, Mapping) and entry.get("productId"):
            product_id = str(entry["productId"])
            products_map[product_id] = dict(entry)
    return products_map


def _require_catalog_product(catalog_id: str, raw_product_id: Any) -> dict[str, Any]:
    product_id = _require_non_blank_str(raw_product_id, "productId")
    catalog = _load_catalog(catalog_id)
    product = _catalog_products_map(catalog).get(product_id)
    if product is None:
        raise AppError(ErrorCode.INVALID_INPUT, "Unknown productId for this Unit Campaign catalog")
    return product


def _parse_limit(req: HttpRequest) -> int:
    raw = req.query_params.get("limit")
    if raw is None or raw == "":
        return _DEFAULT_PAGE_LIMIT
    try:
        limit = int(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "limit must be an integer") from None
    if not 1 <= limit <= _MAX_PAGE_LIMIT:
        raise AppError(ErrorCode.INVALID_INPUT, f"limit must be between 1 and {_MAX_PAGE_LIMIT}")
    return limit


def _encode_cursor(key: Mapping[str, Any] | None) -> str | None:
    if not key:
        return None
    return base64.urlsafe_b64encode(json.dumps(dict(key)).encode("utf-8")).decode("ascii")


def _all_non_empty_str_values(decoded: Mapping[Any, Any], expected_keys: set[str]) -> bool:
    return set(decoded.keys()) == expected_keys and all(
        isinstance(decoded[key], str) and bool(decoded[key]) and not _has_control_chars(decoded[key])
        for key in expected_keys
    )


def _parse_base64_json(token: str) -> Any:
    try:
        return json.loads(base64.urlsafe_b64decode(token.encode("utf-8")).decode("utf-8"))
    except ValueError, binascii.Error, UnicodeDecodeError:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken") from None


def _decode_cursor_dict(token: str | None, expected_keys: set[str]) -> dict[str, str] | None:
    if not token:
        return None
    decoded = _parse_base64_json(token)
    if not isinstance(decoded, dict) or not _all_non_empty_str_values(decoded, expected_keys):
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    return {str(key): str(decoded[key]) for key in expected_keys}


def _decode_movement_cursor(token: str | None, unit_campaign_pk: str) -> dict[str, str] | None:
    decoded = _decode_cursor_dict(token, {"pk", "sk"})
    if decoded is None:
        return None
    if decoded["pk"] != unit_campaign_pk or not decoded["sk"].startswith("MOV#") or len(decoded["sk"]) <= 4:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    return decoded


def _format_balance(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "productId": str(item["productId"]),
        "kernelPhysicalQty": ledger.as_int(item.get("kernelPhysicalQty")),
        "soldInPossessionQty": ledger.as_int(item.get("soldInPossessionQty")),
        "councilOnOrderQty": ledger.as_int(item.get("councilOnOrderQty")),
        "version": ledger.as_int(item.get("version")),
        "updatedAt": str(item.get("updatedAt", "")),
    }


def _format_custody(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "profileId": str(item["profileId"]),
        "campaignId": str(item.get("campaignId", "")),
        "productId": str(item["productId"]),
        "withScoutQty": ledger.as_int(item.get("withScoutQty")),
        "version": ledger.as_int(item.get("version")),
        "updatedAt": str(item.get("updatedAt", "")),
    }


def _load_uc_members(unit_campaign_pk: str) -> list[dict[str, Any]]:
    return query_all_items(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(unit_campaign_pk) & Key("sk").begins_with("MEMBER#"),
            "ConsistentRead": True,
        },
    )


def _load_member_item(unit_campaign_pk: str, profile_id: str) -> dict[str, Any]:
    item = tables.units.get_item(
        Key={"pk": unit_campaign_pk, "sk": f"MEMBER#{profile_id}"},
        ConsistentRead=True,
    ).get("Item")
    if not isinstance(item, Mapping):
        raise AppError(ErrorCode.NOT_FOUND, "Scout membership not found")
    return dict(item)


def _collect_profile_ids(raw_members: Sequence[Mapping[str, Any]], extra_profile_ids: Sequence[str]) -> set[str]:
    profile_ids = {str(member["profileId"]) for member in raw_members if member.get("profileId")}
    profile_ids.update(pid for pid in extra_profile_ids if pid)
    return profile_ids


def _profile_lookup_keys(raw_members: Sequence[Mapping[str, Any]], profile_ids: set[str]) -> list[dict[str, str]]:
    keys: list[dict[str, str]] = []
    for member in raw_members:
        pid = str(member.get("profileId", ""))
        owner_id = str(member.get("profileOwnerAccountId", ""))
        if pid in profile_ids and owner_id:
            keys.append({"ownerAccountId": owner_id, "profileId": pid})
    return keys


def _batch_hydrate_profiles(keys: list[dict[str, str]]) -> dict[str, str]:
    hydrated: dict[str, str] = {}

    def _on_profile(item: dict[str, Any]) -> None:
        if item.get("profileId") and item.get("sellerName"):
            hydrated[str(item["profileId"])] = str(item["sellerName"])

    batch_get_chunked(tables.profiles.table_name, keys, _on_profile, consistent_read=True)
    return hydrated


def _query_profile_seller_name(profile_id: str) -> str:
    items = (
        tables.profiles.query(
            IndexName=_PROFILE_ID_GSI,
            KeyConditionExpression=Key("profileId").eq(profile_id),
            Limit=1,
        ).get("Items")
        or []
    )
    return str(items[0]["sellerName"]) if items and items[0].get("sellerName") else ""


def _hydrate_live_seller_names(
    raw_members: Sequence[Mapping[str, Any]],
    extra_profile_ids: Sequence[str] = (),
) -> dict[str, str]:
    profile_ids = _collect_profile_ids(raw_members, extra_profile_ids)
    if not profile_ids:
        return {}
    hydrated = _batch_hydrate_profiles(_profile_lookup_keys(raw_members, profile_ids))
    for pid in sorted(profile_ids - hydrated.keys()):
        name = _query_profile_seller_name(pid)
        if name:
            hydrated[pid] = name
    return hydrated


def _add_order_line_unfulfilled(totals: dict[str, int], line: Any) -> None:
    if not isinstance(line, Mapping) or not line.get("productId"):
        return
    remaining = max(0, ledger.as_int(line.get("quantity")) - ledger.as_int(line.get("fulfilledQuantity")))
    if remaining > 0:
        product_id = str(line["productId"])
        totals[product_id] = totals.get(product_id, 0) + remaining


def _aggregate_unfulfilled_orders(orders: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for order in orders:
        for line in order.get("lineItems") or []:
            _add_order_line_unfulfilled(totals, line)
    return totals


def _ordered_product_ids(
    catalog_products: Mapping[str, Mapping[str, Any]],
    extra_ids: Sequence[str],
) -> list[str]:
    ordered = sorted(
        catalog_products.keys(),
        key=lambda pid: (
            ledger.as_int(catalog_products[pid].get("sortOrder")),
            str(catalog_products[pid].get("productName", "")).casefold(),
            pid,
        ),
    )
    seen = set(ordered)
    extras = sorted({pid for pid in extra_ids if pid not in seen})
    return [*ordered, *extras]


def _member_sort_key(member: Mapping[str, Any]) -> tuple[int, str, str]:
    status_rank = 0 if member["status"] == "ACTIVE" else 1
    return status_rank, str(member["sellerName"]).casefold(), str(member["profileId"])


def _format_members_list(
    raw_members: Sequence[Mapping[str, Any]],
    live_names: Mapping[str, str],
) -> list[dict[str, Any]]:
    members = [
        {
            "profileId": str(row["profileId"]),
            "campaignId": str(row.get("campaignId", "")),
            "sellerName": live_names.get(str(row["profileId"])) or str(row.get("sellerName") or row["profileId"]),
            "status": str(row.get("status", "ACTIVE")),
            "version": ledger.as_int(row.get("version"), 1),
            "joinedAt": str(row.get("joinedAt", "")),
        }
        for row in raw_members
        if row.get("profileId")
    ]
    members.sort(key=_member_sort_key)
    return members


def _format_custody_item(
    row: Mapping[str, Any],
    qty: int,
    members_by_pid: Mapping[str, Mapping[str, Any]],
    live_names: Mapping[str, str],
    product_names: Mapping[str, str],
) -> dict[str, Any]:
    profile_id = str(row["profileId"])
    product_id = str(row["productId"])
    member = members_by_pid.get(profile_id, {})
    seller_name = live_names.get(profile_id) or str(member.get("sellerName") or profile_id)
    return {
        "profileId": profile_id,
        "campaignId": str(row.get("campaignId", "")),
        "sellerName": seller_name,
        "memberStatus": str(member.get("status", "REMOVED")),
        "productId": product_id,
        "productName": product_names.get(product_id, product_id),
        "withScoutQty": qty,
        "version": ledger.as_int(row.get("version")),
    }


def _format_custody_list(
    custody_rows: Sequence[Mapping[str, Any]],
    members_by_pid: Mapping[str, Mapping[str, Any]],
    live_names: Mapping[str, str],
    product_names: Mapping[str, str],
) -> list[dict[str, Any]]:
    items = [
        _format_custody_item(row, qty, members_by_pid, live_names, product_names)
        for row in custody_rows
        if (qty := ledger.as_int(row.get("withScoutQty"))) > 0
    ]
    items.sort(
        key=lambda item: (
            0 if item["memberStatus"] == "ACTIVE" else 1,
            str(item["sellerName"]).casefold(),
            str(item["productName"]).casefold(),
        )
    )
    return items


def _sum_custody_by_product(custody_rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for row in custody_rows:
        product_id = str(row["productId"])
        totals[product_id] = totals.get(product_id, 0) + max(0, ledger.as_int(row.get("withScoutQty")))
    return totals


def _build_product_positions(
    catalog_products: Mapping[str, Mapping[str, Any]],
    product_ids: Sequence[str],
    product_names: Mapping[str, str],
    balances: Mapping[str, inv_d.ProductBalance],
    assigned_open: Mapping[str, int],
    with_scout_by_product: Mapping[str, int],
    unfulfilled_orders: Mapping[str, int],
    we_owe_remaining: Mapping[str, int],
    we_owe_reserved: Mapping[str, int],
) -> list[dict[str, Any]]:
    return [
        {
            **inv_d.compute_product_position(
                product_id=pid,
                product_name=product_names[pid],
                price_cents=ledger.as_int(catalog_products.get(pid, {}).get("priceCents")),
                balance=balances.get(pid),
                assigned_open_qty=assigned_open.get(pid, 0),
                with_scout_qty=with_scout_by_product.get(pid, 0),
                unfulfilled_individual_order_qty=unfulfilled_orders.get(pid, 0),
                open_we_owe_remaining_qty=we_owe_remaining.get(pid, 0),
                open_we_owe_reserved_qty=we_owe_reserved.get(pid, 0),
            ).to_dict(),
            "inCatalog": pid in catalog_products,
        }
        for pid in product_ids
    ]


def _product_name_lookup(
    catalog_products: Mapping[str, Mapping[str, Any]],
    product_ids: Sequence[str],
) -> dict[str, str]:
    return {pid: str(catalog_products.get(pid, {}).get("productName") or pid) for pid in product_ids}


def get_unit_campaign_inventory(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    unit_meta, unit_campaign = _resolve_uc_admin(req, verified_uc)
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    catalog = _load_catalog(str(unit_campaign["catalogId"]))
    catalog_products = _catalog_products_map(catalog)
    ledger_rows = [
        *ledger.query_ledger_prefix(unit_campaign_pk, "BAL#"),
        *ledger.query_ledger_prefix(unit_campaign_pk, "CUSTODY#"),
        *ledger.query_ledger_prefix(unit_campaign_pk, "ALLOC#"),
        *ledger.query_ledger_prefix(unit_campaign_pk, "WE_OWE#"),
    ]
    orders = query_all_items(
        tables.orders,
        {
            "IndexName": _UNIT_ORDERS_GSI,
            "KeyConditionExpression": Key("unitCampaignId").eq(unit_campaign_pk),
            "ProjectionExpression": "lineItems",
        },
    )
    raw_members = _load_uc_members(unit_campaign_pk)
    balances, custody_rows, assigned_open, we_owe_remaining, we_owe_reserved = ledger.partition_ledger_rows(ledger_rows)
    custody_profile_ids = [str(row["profileId"]) for row in custody_rows if row.get("profileId")]
    live_names = _hydrate_live_seller_names(raw_members, custody_profile_ids)
    members = _format_members_list(raw_members, live_names)
    members_by_pid = {member["profileId"]: member for member in members}
    unfulfilled_orders = _aggregate_unfulfilled_orders(orders)
    with_scout_by_product = _sum_custody_by_product(custody_rows)
    extra_product_ids = [
        *balances.keys(),
        *with_scout_by_product.keys(),
        *unfulfilled_orders.keys(),
        *assigned_open.keys(),
        *we_owe_remaining.keys(),
    ]
    product_ids = _ordered_product_ids(catalog_products, extra_product_ids)
    product_names = _product_name_lookup(catalog_products, product_ids)
    products = _build_product_positions(
        catalog_products,
        product_ids,
        product_names,
        balances,
        assigned_open,
        with_scout_by_product,
        unfulfilled_orders,
        we_owe_remaining,
        we_owe_reserved,
    )
    council_need_basis = str(unit_meta.get("councilNeedBasis", "PHYSICAL_STOCK"))
    return json_response(
        {
            "unit": {
                "unitId": str(unit_meta["unitId"]),
                "displayName": str(unit_meta.get("displayName", "")),
                "councilNeedBasis": council_need_basis,
            },
            "unitCampaign": {
                "unitCampaignId": unit_campaign_pk,
                "unitId": str(unit_campaign["unitId"]),
                "campaignName": str(unit_campaign.get("campaignName", "")),
                "campaignYear": ledger.as_int(unit_campaign.get("campaignYear")),
                "catalogId": str(unit_campaign["catalogId"]),
                "catalogName": str(catalog.get("catalogName", "")),
                "isActive": unit_campaign.get("isActive", True) is not False,
                "version": ledger.as_int(unit_campaign.get("version"), 1),
            },
            "councilNeedBasis": council_need_basis,
            "products": products,
            "custodyBalances": _format_custody_list(custody_rows, members_by_pid, live_names, product_names),
            "members": members,
        }
    )


def record_receipt(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    quantity = inv_d.validate_positive_qty(body.get("quantity"), label="quantity")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    expected_version = inv_d.validate_expected_version(body.get("expectedVersion"), default=0)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    replay = ledger.check_idempotency_replay(
        req.caller_account_id, "recordReceipt", unit_campaign_pk, idempotency_key, body
    )
    if replay is not None:
        return json_response(replay, status_code=201)
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    ledger.assert_version_matches(balance.version, expected_version)
    now = ledger.utc_now_iso()
    uow = TransactUnitOfWork()
    if expected_version == 0:
        balance_item = ledger.append_balance_put(
            uow, unit_campaign_pk, product_id, kernel_physical_qty=quantity, council_on_order_qty=0, now=now
        )
    else:
        balance_item = ledger.append_balance_delta_update(
            uow, unit_campaign_pk, balance, quantity_delta=quantity, now=now
        )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="RECEIPT",
        product_id=product_id,
        quantity_delta=quantity,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="recordReceipt",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={"balance": _format_balance(balance_item), "movement": ledger.format_movement(movement_item)},
    )
    return json_response(result, status_code=201)


def _write_balance_adjustment(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    balance: inv_d.ProductBalance,
    *,
    product_id: str,
    quantity_delta: int,
    expected_version: int,
    now: str,
) -> dict[str, Any]:
    if expected_version == 0:
        return ledger.append_balance_put(
            uow, unit_campaign_pk, product_id, kernel_physical_qty=quantity_delta, council_on_order_qty=0, now=now
        )
    return ledger.append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=quantity_delta, now=now)


def _log_negative_adjustment(
    req: HttpRequest,
    unit_campaign_pk: str,
    movement_id: str,
    product_id: str,
    quantity_delta: int,
) -> None:
    if quantity_delta < 0:
        logger.info(
            "INVENTORY_NEGATIVE_ADJUSTMENT",
            actor_sub=req.caller_sub,
            unitCampaignId=unit_campaign_pk,
            movementId=movement_id,
            productId=product_id,
            quantityDelta=quantity_delta,
        )


def record_adjustment(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    quantity_delta = inv_d.validate_non_zero_delta(body.get("quantityDelta"), label="quantityDelta")
    reason = inv_d.validate_reason(body.get("reason"), required=True)
    expected_version = inv_d.validate_expected_version(body.get("expectedVersion"), default=0)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    replay = ledger.check_idempotency_replay(
        req.caller_account_id, "recordAdjustment", unit_campaign_pk, idempotency_key, body
    )
    if replay is not None:
        return json_response(replay, status_code=201)
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    ledger.assert_version_matches(balance.version, expected_version)
    if quantity_delta < 0:
        ledger.assert_sellable_available(balance, -quantity_delta)
    now = ledger.utc_now_iso()
    uow = TransactUnitOfWork()
    balance_item = _write_balance_adjustment(
        uow,
        unit_campaign_pk,
        balance,
        product_id=product_id,
        quantity_delta=quantity_delta,
        expected_version=expected_version,
        now=now,
    )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="ADJUSTMENT",
        product_id=product_id,
        quantity_delta=quantity_delta,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="recordAdjustment",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={"balance": _format_balance(balance_item), "movement": ledger.format_movement(movement_item)},
    )
    _log_negative_adjustment(req, unit_campaign_pk, str(movement_item["movementId"]), product_id, quantity_delta)
    return json_response(result, status_code=201)


def _append_council_on_order_write(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    balance: inv_d.ProductBalance,
    *,
    expected_version: int,
    new_qty: int,
    now: str,
) -> dict[str, Any]:
    if expected_version == 0:
        return ledger.append_balance_put(
            uow, unit_campaign_pk, balance.product_id, kernel_physical_qty=0, council_on_order_qty=new_qty, now=now
        )
    cond_expr, cond_vals = expected_version_condition(expected_version)
    uow.update(
        tables.unit_campaign_ledger.table_name,
        {"pk": unit_campaign_pk, "sk": ledger.balance_sk(balance.product_id)},
        "SET councilOnOrderQty = :qty, version = version + :one, updatedAt = :now",
        condition_expression=cond_expr,
        expression_attribute_values={**cond_vals, ":qty": new_qty, ":one": 1, ":now": now},
    )
    return {
        "productId": balance.product_id,
        "kernelPhysicalQty": balance.kernel_physical_qty,
        "soldInPossessionQty": balance.sold_in_possession_qty,
        "councilOnOrderQty": new_qty,
        "version": expected_version + 1,
        "updatedAt": now,
    }


def update_council_on_order(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    new_qty = inv_d.validate_non_negative_qty(body.get("councilOnOrderQty"), label="councilOnOrderQty")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    expected_version = inv_d.validate_expected_version(body.get("expectedVersion"), default=0)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    replay = ledger.check_idempotency_replay(
        req.caller_account_id, "updateCouncilOnOrder", unit_campaign_pk, idempotency_key, body
    )
    if replay is not None:
        return json_response(replay)
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    ledger.assert_version_matches(balance.version, expected_version)
    now = ledger.utc_now_iso()
    uow = TransactUnitOfWork()
    balance_item = _append_council_on_order_write(
        uow, unit_campaign_pk, balance, expected_version=expected_version, new_qty=new_qty, now=now
    )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="COUNCIL_ON_ORDER_UPDATED",
        product_id=product_id,
        quantity_delta=new_qty - balance.council_on_order_qty,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
        new_council_on_order_qty=new_qty,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="updateCouncilOnOrder",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={"balance": _format_balance(balance_item), "movement": ledger.format_movement(movement_item)},
    )
    return json_response(result)


def _validate_active_issue_member(
    unit_campaign: Mapping[str, Any],
    unit_campaign_pk: str,
    profile_id: str,
) -> dict[str, Any]:
    if unit_campaign.get("isActive", True) is False:
        raise AppError(
            ErrorCode.CONFLICT,
            "Unit Campaign is inactive",
            details={"subcode": "UNIT_CAMPAIGN_INACTIVE"},
        )
    member = _load_member_item(unit_campaign_pk, profile_id)
    if member.get("status") != "ACTIVE":
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot issue custody to a removed Scout",
            details={"subcode": "SCOUT_NOT_ACTIVE"},
        )
    return member


def _write_custody_issue_item(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    custody: Mapping[str, Any] | None,
    profile_id: str,
    campaign_id: str,
    product_id: str,
    *,
    quantity: int,
    now: str,
) -> dict[str, Any]:
    if custody is None:
        return ledger.append_custody_put(
            uow, unit_campaign_pk, profile_id, campaign_id, product_id, quantity=quantity, now=now
        )
    return ledger.append_custody_delta_update(uow, unit_campaign_pk, custody, quantity_delta=quantity, now=now)


def _write_return_balance_item(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    balance: inv_d.ProductBalance,
    *,
    expected_balance_version: int,
    quantity: int,
    now: str,
) -> dict[str, Any]:
    if expected_balance_version == 0:
        return ledger.append_balance_put(
            uow, unit_campaign_pk, balance.product_id, kernel_physical_qty=quantity, council_on_order_qty=0, now=now
        )
    return ledger.append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=quantity, now=now)


def issue_custody(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    profile_id = _require_profile_id(body.get("profileId"))
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    quantity = inv_d.validate_positive_qty(body.get("quantity"), label="quantity")
    expected_balance_version = inv_d.validate_expected_version(
        body.get("expectedBalanceVersion"), label="expectedBalanceVersion", default=0
    )
    explicit_custody_version = _optional_expected_version(body.get("expectedCustodyVersion"), "expectedCustodyVersion")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    replay = ledger.check_idempotency_replay(
        req.caller_account_id, "issueCustody", unit_campaign_pk, idempotency_key, body
    )
    if replay is not None:
        return json_response(replay, status_code=201)
    member = _validate_active_issue_member(unit_campaign, unit_campaign_pk, profile_id)
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    custody = ledger.get_ledger_item(unit_campaign_pk, ledger.custody_sk(profile_id, product_id))
    actual_custody_version = ledger.custody_item_version(custody)
    expected_custody_version = actual_custody_version if explicit_custody_version is None else explicit_custody_version
    ledger.assert_version_matches(balance.version, expected_balance_version)
    ledger.assert_version_matches(actual_custody_version, expected_custody_version)
    ledger.assert_sellable_available(balance, quantity)
    now = ledger.utc_now_iso()
    uow = TransactUnitOfWork()
    balance_item = ledger.append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=-quantity, now=now)
    custody_item = _write_custody_issue_item(
        uow,
        unit_campaign_pk,
        custody,
        profile_id,
        str(member["campaignId"]),
        product_id,
        quantity=quantity,
        now=now,
    )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="CUSTODY_ISSUE",
        product_id=product_id,
        quantity_delta=-quantity,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
        profile_id=profile_id,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="issueCustody",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={
            "balance": _format_balance(balance_item),
            "custody": _format_custody(custody_item),
            "movement": ledger.format_movement(movement_item),
        },
    )
    return json_response(result, status_code=201)


def return_custody(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    profile_id = _require_profile_id(body.get("profileId"))
    product_id = _require_non_blank_str(body.get("productId"), "productId")
    quantity = inv_d.validate_positive_qty(body.get("quantity"), label="quantity")
    expected_balance_version = inv_d.validate_expected_version(
        body.get("expectedBalanceVersion"), label="expectedBalanceVersion", default=0
    )
    expected_custody_version = inv_d.validate_expected_version(
        body.get("expectedCustodyVersion"), label="expectedCustodyVersion", default=0
    )
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    replay = ledger.check_idempotency_replay(
        req.caller_account_id, "returnCustody", unit_campaign_pk, idempotency_key, body
    )
    if replay is not None:
        return json_response(replay, status_code=201)
    # Allow returning custody for both ACTIVE and REMOVED members, never non-members.
    _load_member_item(unit_campaign_pk, profile_id)
    custody = ledger.load_custody_for_return(unit_campaign_pk, profile_id, product_id, quantity)
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    ledger.assert_version_matches(balance.version, expected_balance_version)
    ledger.assert_version_matches(ledger.as_int(custody.get("version")), expected_custody_version)
    now = ledger.utc_now_iso()
    uow = TransactUnitOfWork()
    custody_item = ledger.append_custody_delta_update(uow, unit_campaign_pk, custody, quantity_delta=-quantity, now=now)
    balance_item = _write_return_balance_item(
        uow,
        unit_campaign_pk,
        balance,
        expected_balance_version=expected_balance_version,
        quantity=quantity,
        now=now,
    )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="CUSTODY_RETURN",
        product_id=product_id,
        quantity_delta=quantity,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
        profile_id=profile_id,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="returnCustody",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={
            "balance": _format_balance(balance_item),
            "custody": _format_custody(custody_item),
            "movement": ledger.format_movement(movement_item),
        },
    )
    return json_response(result, status_code=201)


def list_movements(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    limit = _parse_limit(req)
    start_key = _decode_movement_cursor(req.query_params.get("nextToken"), unit_campaign_pk)
    query_kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(unit_campaign_pk) & Key("sk").begins_with("MOV#"),
        "ScanIndexForward": False,
        "ConsistentRead": True,
        "Limit": limit,
    }
    if start_key is not None:
        query_kwargs["ExclusiveStartKey"] = start_key
    response = tables.unit_campaign_ledger.query(**query_kwargs)
    return json_response(
        {
            "movements": [ledger.format_movement(row) for row in response.get("Items") or []],
            "nextToken": _encode_cursor(response.get("LastEvaluatedKey")),
        }
    )


_ROUTE_TABLE = (
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}", get_unit_campaign_inventory),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/receipts", record_receipt),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/adjustments", record_adjustment),
    ("PATCH", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/council-on-order", update_council_on_order),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/custody/issue", issue_custody),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/custody/return", return_custody),
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/movements", list_movements),
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/unit-orders", list_unit_orders),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfill", fulfill_unit_order),
    (
        "POST",
        "/api/v1/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfillments/{fulfillmentId}/reverse",
        reverse_unit_order_fulfillment,
    ),
)

for _method, _pattern, _handler in _ROUTE_TABLE:
    router.route(_method, _pattern, auth="cognito", require_mfa=False, cache_control="no-store")(_handler)

register_ui_routes(router)

lambda_handler = router.as_lambda_handler()
