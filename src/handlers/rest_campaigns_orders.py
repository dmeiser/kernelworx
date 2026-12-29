from __future__ import annotations

import base64
import json
import re
import secrets
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

if TYPE_CHECKING:  # pragma: no cover
    from src.domain.money import compute_line_subtotal_cents, parse_stored_cents
    from src.domain.orders import CustodyConsumptionPlan, plan_scout_custody_consumption, validate_fulfillment_mode
    from src.storage.unit_ledger import build_movement_item
    from src.storage.uow import TransactUnitOfWork
    from src.utils.auth import _is_profile_owner, _is_share_valid, normalize_permissions
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.ids import (
        ensure_account_id,
        ensure_campaign_id,
        ensure_catalog_id,
        ensure_order_id,
        ensure_profile_id,
        ensure_unit_campaign_id,
    )
    from src.utils.order_keys import build_order_id
    from src.utils.pagination import query_all_items
    from src.utils.unit_auth import has_active_campaign_join_guard, resolve_active_unit_origin_status
    from src.utils.validation import ASCII_ZIP_RE, normalize_optional_us_phone, validate_unit_number
else:  # pragma: no cover
    try:
        from domain.money import compute_line_subtotal_cents, parse_stored_cents
        from domain.orders import CustodyConsumptionPlan, plan_scout_custody_consumption, validate_fulfillment_mode
        from storage.unit_ledger import build_movement_item
        from storage.uow import TransactUnitOfWork
        from utils.auth import _is_profile_owner, _is_share_valid, normalize_permissions
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import Router, json_response
        from utils.ids import (
            ensure_account_id,
            ensure_campaign_id,
            ensure_catalog_id,
            ensure_order_id,
            ensure_profile_id,
            ensure_unit_campaign_id,
        )
        from utils.order_keys import build_order_id
        from utils.pagination import query_all_items
        from utils.unit_auth import has_active_campaign_join_guard, resolve_active_unit_origin_status
        from utils.validation import ASCII_ZIP_RE, normalize_optional_us_phone, validate_unit_number
    except ModuleNotFoundError:
        from ..domain.money import compute_line_subtotal_cents, parse_stored_cents
        from ..domain.orders import CustodyConsumptionPlan, plan_scout_custody_consumption, validate_fulfillment_mode
        from ..storage.unit_ledger import build_movement_item
        from ..storage.uow import TransactUnitOfWork
        from ..utils.auth import _is_profile_owner, _is_share_valid, normalize_permissions
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import Router, json_response
        from ..utils.ids import (
            ensure_account_id,
            ensure_campaign_id,
            ensure_catalog_id,
            ensure_order_id,
            ensure_profile_id,
            ensure_unit_campaign_id,
        )
        from ..utils.order_keys import build_order_id
        from ..utils.pagination import query_all_items
        from ..utils.unit_auth import has_active_campaign_join_guard, resolve_active_unit_origin_status
        from ..utils.validation import ASCII_ZIP_RE, normalize_optional_us_phone, validate_unit_number

from .campaign_operations import _verify_campaign_deleted, _verify_order_keys_deleted, delete_order_keys
from .ui_campaigns_orders import register_ui_routes

PUBLIC_ORDER_ACK_VERSION = 1
MAX_ALLOWED_PAYMENT_METHODS = 25
MAX_PAYMENT_METHOD_NAME_LENGTH = 100
MAX_ORDER_LINE_ITEMS = 50
MAX_CUSTODY_ORDER_PRODUCTS = 24
NO_STORE = "no-store"
_STRIPPED_FULFILLMENT_FIELDS = frozenset({"actorLabel", "actorAccountId"})

FORBIDDEN_PRICE_FIELDS = frozenset(
    {
        "price",
        "pricePerUnit",
        "priceCents",
        "pricePerUnitCents",
        "subtotal",
        "subtotalCents",
        "totalAmount",
        "totalAmountCents",
    }
)
NON_NULL_CAMPAIGN_FIELDS = ("campaignName", "campaignYear", "isActive", "catalogId")
UNIT_FIELDS = ("unitType", "unitNumber", "city", "state")
ADDRESS_REQUIRED_FIELDS = ("street", "city", "state", "zipCode")
ORDER_DATE_ONLY_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")
ORDER_DATETIME_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
ORDER_DATE_ERROR = "orderDate must be a valid ISO-8601 date"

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


def _non_blank_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is required")
    return value.strip()


def _optional_str(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a string")
    return value


def _optional_non_blank_str(value: Any, label: str) -> str | None:
    raw = _optional_str(value, label)
    if raw is None:
        return None
    return raw.strip() or None


def _norm_id(value: Any, normalizer: Callable[[str | None], str | None], label: str) -> str:
    return cast(str, normalizer(_non_blank_str(value, label)))


def _reject_explicit_nulls(body: Mapping[str, Any], fields: tuple[str, ...]) -> None:
    for field in fields:
        if field in body and body[field] is None:
            raise AppError(ErrorCode.INVALID_INPUT, f"{field} cannot be null")


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value():
        return int(value)
    return None


def _int_or_zero(value: Any) -> int:
    parsed = _to_int(value)
    return parsed if parsed is not None else 0


def _int_or_none(value: Any) -> int | None:
    return _to_int(value)


def _list_or_empty(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def _parse_limit(req: HttpRequest) -> int:
    raw = req.query_params.get("limit")
    if raw is None:
        return 50
    try:
        limit = int(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "limit must be an integer") from None
    if limit < 1 or limit > 100:
        raise AppError(ErrorCode.INVALID_INPUT, "limit must be between 1 and 100")
    return limit


def _decode_token(
    token: str | None, *, partition_key: str, partition_value: str, sort_key: str
) -> dict[str, str] | None:
    if not token:
        return None
    try:
        decoded = json.loads(base64.urlsafe_b64decode(token.encode("utf-8")).decode("utf-8"))
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken") from None
    if not isinstance(decoded, dict) or set(decoded.keys()) != {partition_key, sort_key}:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    for key in (partition_key, sort_key):
        value = decoded[key]
        if not isinstance(value, str) or not value:
            raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    if decoded[partition_key] != partition_value:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    return cast(dict[str, str], decoded)


def _encode_token(key: Mapping[str, Any] | None) -> str | None:
    if not key:
        return None
    return base64.urlsafe_b64encode(json.dumps(dict(key)).encode("utf-8")).decode("ascii")


def _profile_role(caller_id: str, db_profile_id: str) -> str:
    if _is_profile_owner(tables.profiles, caller_id, db_profile_id):
        return "OWNER"
    share = tables.shares.get_item(
        Key={"profileId": db_profile_id, "targetAccountId": caller_id},
        ConsistentRead=True,
    ).get("Item")
    if not isinstance(share, dict) or not _is_share_valid(share, tables.profiles, db_profile_id):
        return "NONE"
    permissions = normalize_permissions(share.get("permissions", []))
    if "WRITE" in permissions:
        return "WRITE"
    if "READ" in permissions:
        return "READ"
    return "NONE"


def _load_campaign_with_role(caller_id: str, raw_campaign_id: str) -> tuple[dict[str, Any], str]:
    campaign = _load_campaign(raw_campaign_id)
    db_pid = _norm_id(campaign.get("profileId"), ensure_profile_id, "profileId")
    role = _profile_role(caller_id, db_pid)
    if role == "NONE":
        raise AppError(ErrorCode.NOT_FOUND, "Profile not found")
    return campaign, role


def _require_profile_read(caller_id: str, profile_id: Any) -> str:
    db_pid = _norm_id(profile_id, ensure_profile_id, "profileId")
    if _profile_role(caller_id, db_pid) == "NONE":
        raise AppError(ErrorCode.NOT_FOUND, "Profile not found")
    return db_pid


def _require_profile_write(caller_id: str, profile_id: Any) -> str:
    db_pid = _norm_id(profile_id, ensure_profile_id, "profileId")
    role = _profile_role(caller_id, db_pid)
    if role == "NONE":
        raise AppError(ErrorCode.NOT_FOUND, "Profile not found")
    if role == "READ":
        raise AppError(ErrorCode.FORBIDDEN, "You do not have WRITE access to this profile")
    return db_pid


def _require_profile_owner(caller_id: str, db_profile_id: str) -> None:
    role = _profile_role(caller_id, db_profile_id)
    if role == "NONE":
        raise AppError(ErrorCode.NOT_FOUND, "Profile not found")
    if role != "OWNER":
        raise AppError(ErrorCode.FORBIDDEN, "Only the profile owner can manage public order settings")


def _profile_owner_key(db_profile_id: str) -> str:
    resp = tables.profiles.query(
        IndexName="profileId-index",
        KeyConditionExpression="profileId = :pid",
        ExpressionAttributeValues={":pid": db_profile_id},
        Limit=1,
    )
    items = resp.get("Items") or []
    if not items:
        raise AppError(ErrorCode.NOT_FOUND, "Profile not found")
    return str(items[0]["ownerAccountId"])


def _campaign_is_active(campaign: Mapping[str, Any]) -> bool:
    return campaign.get("isActive") is not False


def _campaign_totals_view(campaign: Mapping[str, Any]) -> dict[str, Any]:
    view = dict(campaign)
    view.pop("publicOrders", None)
    view.pop("publicOrderCount", None)
    view["totalOrders"] = _int_or_zero(campaign.get("totalOrders"))
    view["totalRevenueCents"] = _int_or_zero(campaign.get("totalRevenueCents"))
    return view


def _sanitize_fulfillment(entry: Any) -> Any:
    if not isinstance(entry, Mapping):
        return entry
    return {k: v for k, v in entry.items() if k not in _STRIPPED_FULFILLMENT_FIELDS}


def _order_view(order: Mapping[str, Any]) -> dict[str, Any]:
    view = dict(order)
    view.pop("receiptToken", None)
    fulfillments = view.get("fulfillments")
    if isinstance(fulfillments, list):
        view["fulfillments"] = [_sanitize_fulfillment(entry) for entry in fulfillments]
    return view


def _load_campaign(raw_campaign_id: str) -> dict[str, Any]:
    db_cid = _norm_id(raw_campaign_id, ensure_campaign_id, "campaignId")
    resp = tables.campaigns.query(
        IndexName="campaignId-index",
        KeyConditionExpression="campaignId = :cid",
        ExpressionAttributeValues={":cid": db_cid},
        Limit=1,
    )
    items = resp.get("Items") or []
    if not items:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    row = tables.campaigns.get_item(
        Key={"profileId": items[0]["profileId"], "campaignId": items[0]["campaignId"]},
        ConsistentRead=True,
    ).get("Item")
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
    return cast(dict[str, Any], row)


def _load_campaign_for_read(caller_id: str, raw_campaign_id: str) -> dict[str, Any]:
    campaign = _load_campaign(raw_campaign_id)
    _require_profile_read(caller_id, campaign.get("profileId"))
    return campaign


def _load_campaign_for_write(caller_id: str, raw_campaign_id: str) -> dict[str, Any]:
    campaign = _load_campaign(raw_campaign_id)
    _require_profile_write(caller_id, campaign.get("profileId"))
    return campaign


def _load_order(raw_order_id: str) -> dict[str, Any]:
    db_oid = _norm_id(raw_order_id, ensure_order_id, "orderId")
    resp = tables.orders.query(
        IndexName="orderId-index",
        KeyConditionExpression="orderId = :oid",
        ExpressionAttributeValues={":oid": db_oid},
        Limit=1,
    )
    items = resp.get("Items") or []
    if not items:
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    row = tables.orders.get_item(
        Key={"campaignId": items[0]["campaignId"], "orderId": items[0]["orderId"]},
        ConsistentRead=True,
    ).get("Item")
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    return cast(dict[str, Any], row)


def _catalog_readable(catalog: Mapping[str, Any], caller_id: str) -> bool:
    return (
        catalog.get("isPublic") is True
        or catalog.get("catalogType") == "ADMIN_MANAGED"
        or catalog.get("ownerAccountId") == caller_id
    )


def _require_readable_catalog(raw_catalog_id: Any, caller_id: str) -> str:
    db_cat = _norm_id(raw_catalog_id, ensure_catalog_id, "catalogId")
    item = tables.catalogs.get_item(Key={"catalogId": db_cat}, ConsistentRead=True).get("Item")
    if not item or item.get("isDeleted") or not _catalog_readable(item, caller_id):
        raise AppError(ErrorCode.INVALID_INPUT, "Catalog is missing, deleted, or not accessible")
    return db_cat


def _campaign_year(value: Any) -> int:
    if isinstance(value, bool) or isinstance(value, float):
        raise AppError(ErrorCode.INVALID_INPUT, "campaignYear must be an integer")
    try:
        return int(value)
    except TypeError, ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "campaignYear must be an integer") from None


def _consistent_profile(owner_account_id: str | None, db_profile_id: str) -> dict[str, Any] | None:
    if not owner_account_id:
        return None
    item = tables.profiles.get_item(
        Key={"ownerAccountId": owner_account_id, "profileId": db_profile_id},
        ConsistentRead=True,
    ).get("Item")
    return item if isinstance(item, dict) else None


def _verified_profile_owner(db_profile_id: str) -> str:
    # GSI projections can lag a transfer, so confirm the base row and re-resolve on a miss.
    owner_key = _profile_owner_key(db_profile_id)
    if _consistent_profile(owner_key, db_profile_id) is not None:
        return owner_key
    retry_owner = _profile_owner_key(db_profile_id)
    if _consistent_profile(retry_owner, db_profile_id) is not None:
        return retry_owner
    raise AppError(ErrorCode.NOT_FOUND, "Profile not found")


def _update_profile_latest_campaign(
    key: dict[str, str],
    update_expression: str,
    values: dict[str, Any] | None = None,
) -> None:
    kwargs: dict[str, Any] = {
        "Key": key,
        "UpdateExpression": update_expression,
        "ConditionExpression": "attribute_exists(profileId)",
    }
    if values is not None:
        kwargs["ExpressionAttributeValues"] = values
    try:
        tables.profiles.update_item(**kwargs)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise AppError(ErrorCode.CONFLICT, "Profile changed concurrently") from None
        raise


def _refresh_latest_campaign(db_profile_id: str) -> None:
    rows = query_all_items(
        tables.campaigns,
        {
            "KeyConditionExpression": "profileId = :pid",
            "ExpressionAttributeValues": {":pid": db_profile_id},
            "ConsistentRead": True,
        },
    )
    candidates = [r for r in rows if r.get("isActive") is not False]
    key = {"ownerAccountId": _verified_profile_owner(db_profile_id), "profileId": db_profile_id}
    if not candidates:
        _update_profile_latest_campaign(key, "REMOVE latestCampaignId")
        return
    newest = max(candidates, key=lambda r: (str(r.get("createdAt") or ""), str(r.get("campaignId") or "")))
    _update_profile_latest_campaign(key, "SET latestCampaignId = :lid", {":lid": newest["campaignId"]})


def _set_expression(values: Mapping[str, Any]) -> tuple[str, dict[str, str], dict[str, Any]]:
    names = {f"#k{i}": key for i, key in enumerate(values)}
    expr_values = {f":v{i}": values[key] for i, key in enumerate(values)}
    clauses = [f"#k{i} = :v{i}" for i in range(len(values))]
    return "SET " + ", ".join(clauses), names, expr_values


def _set_remove_expression(
    values: Mapping[str, Any], remove_fields: list[str]
) -> tuple[str, dict[str, str], dict[str, Any]]:
    expr, names, expr_values = _set_expression(values)
    if not remove_fields:
        return expr, names, expr_values
    remove_names = {f"#r{i}": field for i, field in enumerate(remove_fields)}
    return f"{expr} REMOVE {', '.join(remove_names)}", {**names, **remove_names}, expr_values


def _stored_public_orders(campaign: Mapping[str, Any]) -> dict[str, Any]:
    blob = campaign.get("publicOrders")
    return dict(blob) if isinstance(blob, dict) else {}


def _compose_public_settings(campaign: Mapping[str, Any]) -> dict[str, Any]:
    blob = _stored_public_orders(campaign)
    return {
        "enabled": blob.get("enabled") is True,
        "campaignId": campaign.get("campaignId"),
        "campaignName": campaign.get("campaignName"),
        "campaignState": "OK" if _campaign_is_active(campaign) else "INACTIVE",
        "allowedPaymentMethods": _list_or_empty(blob.get("allowedPaymentMethods")),
        "shareToken": blob.get("token") or None,
        "publicOrderCount": _int_or_zero(campaign.get("publicOrderCount")),
        "acknowledgedAt": blob.get("acknowledgedAt") or None,
        "ackVersion": _int_or_none(blob.get("ackVersion")),
    }


def _validate_method_name(name: Any) -> None:
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_PAYMENT_METHOD_NAME_LENGTH:
        raise AppError(ErrorCode.INVALID_INPUT, "allowedPaymentMethods entries must be non-empty strings")


def _validate_method_names(value: list[Any]) -> None:
    if len(value) > MAX_ALLOWED_PAYMENT_METHODS:
        raise AppError(ErrorCode.INVALID_INPUT, "allowedPaymentMethods exceeds maximum count")
    for name in value:
        _validate_method_name(name)


def _allowed_payment_methods(body: Mapping[str, Any], stored: Mapping[str, Any]) -> list[Any] | None:
    if "allowedPaymentMethods" not in body:
        existing = stored.get("allowedPaymentMethods")
        return list(existing) if isinstance(existing, list) else None
    value = body["allowedPaymentMethods"]
    if not isinstance(value, list):
        raise AppError(
            ErrorCode.INVALID_INPUT, "allowedPaymentMethods cannot be null; omit it to keep the current list"
        )
    _validate_method_names(value)
    return list(value)


def _ack_is_behind(stored: Mapping[str, Any]) -> bool:
    version = _int_or_none(stored.get("ackVersion"))
    return version is None or version < PUBLIC_ORDER_ACK_VERSION


def _check_ack_required(stored: Mapping[str, Any], body: Mapping[str, Any]) -> None:
    if _ack_is_behind(stored) and body.get("acknowledgementsAccepted") is not True:
        raise AppError(ErrorCode.INVALID_INPUT, "The public order acknowledgements must be accepted")


def _check_public_catalog(campaign: Mapping[str, Any]) -> None:
    cat_id = campaign.get("catalogId")
    if not cat_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Campaign has no catalog assigned")
    db_cat = cast(str, ensure_catalog_id(str(cat_id)))
    item = tables.catalogs.get_item(Key={"catalogId": db_cat}, ConsistentRead=True).get("Item")
    if not item or item.get("isDeleted") is True:
        raise AppError(ErrorCode.INVALID_INPUT, "The campaign catalog is missing or deleted")


def _validate_settings_enable(
    campaign: Mapping[str, Any],
    enabled: bool,
    methods: list[Any] | None,
    body: Mapping[str, Any],
    stored: Mapping[str, Any],
) -> None:
    if not enabled:
        return
    if not methods:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one payment method must be allowed to enable public orders")
    if not _campaign_is_active(campaign) and stored.get("enabled") is not True:
        raise AppError(ErrorCode.INVALID_INPUT, "Public orders can only be enabled on an active campaign")
    _check_public_catalog(campaign)
    _check_ack_required(stored, body)


def _resolve_public_token(enabled: bool, rotate: bool, stored: Mapping[str, Any]) -> tuple[str | None, bool]:
    token = stored.get("token") or None
    minted = False
    if rotate or (enabled and not token):
        minted = not token
        token = secrets.token_urlsafe(24)
    return token, minted


def _public_token_condition(minted: bool) -> tuple[str, dict[str, str] | None]:
    if minted:
        return "attribute_exists(campaignId) AND attribute_not_exists(publicOrders.#token)", {"#token": "token"}
    return "attribute_exists(campaignId)", None


def _check_no_price_fields(obj: Any) -> None:
    if not isinstance(obj, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Expected a JSON object")
    bad = sorted(FORBIDDEN_PRICE_FIELDS.intersection(obj.keys()))
    if bad:
        raise AppError(ErrorCode.INVALID_INPUT, f"Client price/total fields are not allowed: {', '.join(bad)}")


def _line_items_list(value: Any) -> list[Any]:
    if not isinstance(value, list) or not value:
        raise AppError(ErrorCode.INVALID_INPUT, "Order must have at least one line item")
    if len(value) > MAX_ORDER_LINE_ITEMS:
        raise AppError(ErrorCode.INVALID_INPUT, f"Order cannot exceed {MAX_ORDER_LINE_ITEMS} line items")
    return value


def _catalog_products_map(campaign: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    cat_id = campaign.get("catalogId")
    if not cat_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Catalog could not be loaded for this campaign")
    db_cat = cast(str, ensure_catalog_id(str(cat_id)))
    item = tables.catalogs.get_item(Key={"catalogId": db_cat}, ConsistentRead=True).get("Item")
    if not item:
        raise AppError(ErrorCode.INVALID_INPUT, "Catalog could not be loaded for this campaign")
    products = item.get("products")
    if not isinstance(products, list):
        return {}
    return {str(p["productId"]): p for p in products if isinstance(p, dict) and p.get("productId")}


def _product_for_line(raw_line: Mapping[str, Any], products_map: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    pid = raw_line.get("productId")
    if not isinstance(pid, str) or pid not in products_map:
        raise AppError(ErrorCode.INVALID_INPUT, f"Product {pid} not found in catalog")
    return products_map[pid]


def _order_quantity(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, "quantity must be an integer")
    if value < 1:
        raise AppError(ErrorCode.INVALID_INPUT, "quantity must be at least 1")
    return value


def _build_create_line(raw_line: Any, products_map: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    _check_no_price_fields(raw_line)
    prod = _product_for_line(raw_line, products_map)
    qty = _order_quantity(raw_line.get("quantity"))
    price_cents = parse_stored_cents(prod.get("priceCents"))
    return {
        "lineItemId": str(uuid.uuid4()),
        "productId": prod["productId"],
        "productName": prod.get("productName"),
        "quantity": qty,
        "pricePerUnitCents": price_cents,
        "subtotalCents": compute_line_subtotal_cents(price_cents, qty),
        "fulfilledQuantity": 0,
    }


def _build_create_lines(raw_items: Any, products_map: Mapping[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    items = _line_items_list(raw_items)
    lines = [_build_create_line(raw, products_map) for raw in items]
    return lines, sum(int(line["subtotalCents"]) for line in lines)


def _line_fulfilled(line: Any) -> int:
    if not isinstance(line, Mapping):
        return 0
    return _int_or_zero(line.get("fulfilledQuantity"))


def _validate_supplied_line_id(raw_line: Mapping[str, Any], seen_supplied_ids: set[str]) -> str | None:
    supplied = raw_line.get("lineItemId")
    if supplied is None:
        return None
    if not isinstance(supplied, str) or not supplied.strip():
        raise AppError(ErrorCode.INVALID_INPUT, "lineItemId must be a non-empty string")
    if supplied in seen_supplied_ids:
        raise AppError(ErrorCode.INVALID_INPUT, f"Duplicate lineItemId: {supplied}")
    seen_supplied_ids.add(supplied)
    return supplied


def _existing_index_by_id(existing: list[Any], line_id: str) -> int | None:
    for idx, ex in enumerate(existing):
        if isinstance(ex, Mapping) and ex.get("lineItemId") == line_id:
            return idx
    return None


def _find_line_index_by_product(existing: list[Any], matched: set[int], product_id: Any) -> int | None:
    for idx, ex in enumerate(existing):
        if idx not in matched and isinstance(ex, Mapping) and ex.get("productId") == product_id:
            return idx
    return None


def _reserve_explicit_line_indices(
    items: list[Any],
    existing: list[Any],
    matched: set[int],
) -> dict[int, int]:
    seen_supplied_ids: set[str] = set()
    explicit: dict[int, int] = {}
    for pos, raw_line in enumerate(items):
        if isinstance(raw_line, Mapping):
            supplied = _validate_supplied_line_id(raw_line, seen_supplied_ids)
            if supplied is not None:
                idx = _existing_index_by_id(existing, supplied)
                if idx is None:
                    raise AppError(ErrorCode.INVALID_INPUT, f"Unknown lineItemId: {supplied}")
                matched.add(idx)
                explicit[pos] = idx
    return explicit


def _pass2_line_index(
    pos: int,
    raw_line: Any,
    explicit: Mapping[int, int],
    existing: list[Any],
    matched: set[int],
) -> int | None:
    if pos in explicit:
        return explicit[pos]
    product_id = raw_line.get("productId") if isinstance(raw_line, Mapping) else None
    return _find_line_index_by_product(existing, matched, product_id)


def _product_for_updated_line(
    raw_line: Mapping[str, Any],
    products_map: Mapping[str, dict[str, Any]],
    existing_line: Any,
) -> dict[str, Any]:
    pid = raw_line.get("productId")
    if (
        isinstance(pid, str)
        and pid not in products_map
        and isinstance(existing_line, Mapping)
        and pid == existing_line.get("productId")
    ):
        return {
            "productId": pid,
            "productName": existing_line.get("productName"),
            "priceCents": parse_stored_cents(existing_line.get("pricePerUnitCents")),
        }
    return _product_for_line(raw_line, products_map)


def _build_updated_line(
    raw_line: Any,
    products_map: Mapping[str, dict[str, Any]],
    existing: list[Any],
    matched: set[int],
    idx: int | None,
) -> dict[str, Any]:
    _check_no_price_fields(raw_line)
    existing_line = existing[idx] if idx is not None else None
    prod = _product_for_updated_line(raw_line, products_map, existing_line)
    if idx is None:
        line_id = str(uuid.uuid4())
        fulfilled = 0
    else:
        ex = existing[idx]
        matched.add(idx)
        line_id = str(ex.get("lineItemId") or uuid.uuid4())
        fulfilled = _line_fulfilled(ex)
        if fulfilled > 0 and raw_line.get("productId") != ex.get("productId"):
            raise AppError(ErrorCode.CONFLICT, "Cannot change productId on a line item with fulfilled quantity")
    raw_qty = raw_line.get("quantity")
    if isinstance(raw_qty, bool) or not isinstance(raw_qty, int):
        raise AppError(ErrorCode.INVALID_INPUT, "quantity must be an integer")
    if raw_qty < fulfilled:
        raise AppError(ErrorCode.CONFLICT, "quantity cannot be reduced below fulfilledQuantity")
    qty = _order_quantity(raw_qty)
    price_cents = parse_stored_cents(prod.get("priceCents"))
    return {
        "lineItemId": line_id,
        "productId": prod["productId"],
        "productName": prod.get("productName"),
        "quantity": qty,
        "pricePerUnitCents": price_cents,
        "subtotalCents": compute_line_subtotal_cents(price_cents, qty),
        "fulfilledQuantity": fulfilled,
    }


def _check_dropped_fulfilled(existing: list[Any], matched: set[int]) -> None:
    for idx, ex in enumerate(existing):
        if idx not in matched and _line_fulfilled(ex) > 0:
            raise AppError(ErrorCode.CONFLICT, "Cannot drop a line item with fulfilled quantity")


def _build_updated_lines(
    raw_items: Any,
    products_map: Mapping[str, dict[str, Any]],
    existing: list[Any],
) -> tuple[list[dict[str, Any]], int]:
    items = _line_items_list(raw_items)
    matched: set[int] = set()
    explicit = _reserve_explicit_line_indices(items, existing, matched)
    lines = [
        _build_updated_line(
            raw, products_map, existing, matched, _pass2_line_index(pos, raw, explicit, existing, matched)
        )
        for pos, raw in enumerate(items)
    ]
    _check_dropped_fulfilled(existing, matched)
    return lines, sum(int(line["subtotalCents"]) for line in lines)


def _optional_phone(value: Any) -> str | None:
    return normalize_optional_us_phone(value, type_error="customerPhone must be a string")


def _validate_address(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Address is missing required fields")
    for field in ADDRESS_REQUIRED_FIELDS:
        field_value = value.get(field)
        if not isinstance(field_value, str) or not field_value.strip():
            raise AppError(ErrorCode.INVALID_INPUT, f"Address is missing required field {field}")
    if not ASCII_ZIP_RE.fullmatch(value["zipCode"].strip()):
        raise AppError(ErrorCode.INVALID_INPUT, "ZIP code must be 5 or 9 digits")
    return {field: value[field].strip() for field in ADDRESS_REQUIRED_FIELDS}


def _normalize_order_date(value: Any) -> tuple[str, str]:
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, ORDER_DATE_ERROR)
    text = value.strip()
    try:
        if ORDER_DATE_ONLY_PATTERN.fullmatch(text):
            dt = datetime.fromisoformat(text).replace(tzinfo=UTC)
        elif ORDER_DATETIME_PATTERN.fullmatch(text):
            parsed = datetime.fromisoformat(text)
            dt = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
        else:
            raise ValueError("unsupported orderDate format")
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, ORDER_DATE_ERROR) from None
    return text, dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _create_customer_fields(body: Mapping[str, Any], order_date: str) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "customerName": _non_blank_str(body.get("customerName"), "customerName"),
        "orderDate": order_date,
        "paymentMethod": _non_blank_str(body.get("paymentMethod"), "paymentMethod"),
    }
    phone = _optional_phone(body.get("customerPhone"))
    if phone is not None:
        fields["customerPhone"] = phone
    if body.get("customerAddress") is not None:
        fields["customerAddress"] = _validate_address(body["customerAddress"])
    if body.get("notes") is not None:
        fields["notes"] = _optional_str(body["notes"], "notes")
    return fields


def _apply_status_patch(
    body: Mapping[str, Any], order: Mapping[str, Any], caller_id: str, values: dict[str, Any]
) -> None:
    if "status" not in body:
        return
    if body["status"] != "CONFIRMED":
        raise AppError(ErrorCode.INVALID_INPUT, "Only CONFIRMED can be set on an order status")
    if order.get("orderSource") != "PUBLIC":
        raise AppError(ErrorCode.INVALID_INPUT, "status can only be set on public orders")
    if order.get("status") == "CONFIRMED":
        raise AppError(ErrorCode.INVALID_INPUT, "Order is already confirmed")
    values["status"] = "CONFIRMED"
    values["confirmedBy"] = cast(str, ensure_account_id(caller_id))
    values["confirmedAt"] = _now_iso()


def _patch_order_text_fields(
    body: Mapping[str, Any],
    values: dict[str, Any],
    remove_fields: list[str],
    order_id: str,
) -> None:
    if "customerName" in body:
        values["customerName"] = _non_blank_str(body["customerName"], "customerName")
    if "orderDate" in body:
        order_date, canonical_utc = _normalize_order_date(body["orderDate"])
        values["orderDate"] = order_date
        values["orderSortKey"] = f"{canonical_utc}#{order_id}"
    if "customerPhone" in body:
        values["customerPhone"] = _optional_phone(body["customerPhone"])
    if "customerAddress" in body:
        if body["customerAddress"] is None:
            remove_fields.append("customerAddress")
        else:
            values["customerAddress"] = _validate_address(body["customerAddress"])
    if "paymentMethod" in body:
        values["paymentMethod"] = _non_blank_str(body["paymentMethod"], "paymentMethod")
    if "notes" in body:
        values["notes"] = _optional_str(body["notes"], "notes")


def _order_patch_values(
    body: Mapping[str, Any],
    order: Mapping[str, Any],
    caller_id: str,
) -> tuple[dict[str, Any], list[str], int]:
    values: dict[str, Any] = {}
    remove_fields: list[str] = []
    _apply_status_patch(body, order, caller_id, values)
    _patch_order_text_fields(body, values, remove_fields, str(order["orderId"]))
    delta = 0
    if "lineItems" in body:
        campaign_row = tables.campaigns.get_item(
            Key={"profileId": order["profileId"], "campaignId": order["campaignId"]},
            ConsistentRead=True,
        ).get("Item")
        if not campaign_row:
            raise AppError(ErrorCode.NOT_FOUND, "Campaign not found")
        products_map = _catalog_products_map(campaign_row)
        existing = list(order.get("lineItems") or [])
        lines, total_cents = _build_updated_lines(body["lineItems"], products_map, existing)
        values["lineItems"] = lines
        values["totalAmountCents"] = total_cents
        delta = total_cents - parse_stored_cents(order.get("totalAmountCents"))
    if not values and not remove_fields:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one field must be provided")
    values["updatedAt"] = _now_iso()
    return values, remove_fields, delta


def _campaign_core_patch(body: Mapping[str, Any], caller_id: str, campaign: Mapping[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    if "campaignName" in body:
        values["campaignName"] = _non_blank_str(body["campaignName"], "campaignName")
    if "campaignYear" in body:
        values["campaignYear"] = _campaign_year(body["campaignYear"])
    if "isActive" in body:
        if not isinstance(body["isActive"], bool):
            raise AppError(ErrorCode.INVALID_INPUT, "isActive must be a boolean")
        values["isActive"] = body["isActive"]
    if "catalogId" in body:
        normalized_cat = _norm_id(body["catalogId"], ensure_catalog_id, "catalogId")
        if normalized_cat != campaign.get("catalogId"):
            _guard_catalog_change_not_joined(campaign)
            values["catalogId"] = _require_readable_catalog(body["catalogId"], caller_id)
        else:
            values["catalogId"] = normalized_cat
    return values


def _guard_catalog_change_not_joined(campaign: Mapping[str, Any]) -> None:
    if has_active_campaign_join_guard(str(campaign["campaignId"])):
        raise AppError(ErrorCode.CONFLICT, "Cannot change catalogId while campaign is joined to a Unit Campaign")


def _optional_unit_number(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppError(ErrorCode.INVALID_INPUT, "unitNumber must be a positive integer")
    return validate_unit_number(value, required=False)


def _date_prefix(value: str | None) -> str:
    return value.split("T", 1)[0].strip() if value else ""


def validate_campaign_dates(start_date: str | None, end_date: str | None) -> None:
    start = _date_prefix(start_date)
    end = _date_prefix(end_date)
    if start and end and end < start:
        raise AppError(ErrorCode.INVALID_INPUT, "End date cannot be before start date")


def _has_non_blank_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_valid_unit_number(value: Any) -> bool:
    parsed = _to_int(value)
    return parsed is not None and parsed >= 1


def _has_unit_detail(payload: Mapping[str, Any]) -> bool:
    unit_number = payload.get("unitNumber")
    has_number = unit_number is not None and unit_number != ""
    return has_number or _has_non_blank_str(payload.get("city")) or _has_non_blank_str(payload.get("state"))


def validate_unit_fields(payload: Mapping[str, Any]) -> None:
    if not _has_non_blank_str(payload.get("unitType")):
        if _has_unit_detail(payload):
            raise AppError(
                ErrorCode.INVALID_INPUT,
                "Unit type is required when unit number, city, or state is provided",
            )
        return
    if not (
        _is_valid_unit_number(payload.get("unitNumber"))
        and _has_non_blank_str(payload.get("city"))
        and _has_non_blank_str(payload.get("state"))
    ):
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "Unit number, city, and state are required when unit type is selected",
        )


def _guard_shared_campaign_unit_fields(campaign: Mapping[str, Any], body: Mapping[str, Any]) -> None:
    if campaign.get("sharedCampaignCode") and any(field in body for field in UNIT_FIELDS):
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "Unit information cannot be changed for campaigns created from a shared campaign link",
        )


def _validate_merged_campaign(
    campaign: Mapping[str, Any],
    values: Mapping[str, Any],
    remove_fields: list[str],
) -> dict[str, Any]:
    merged = {k: v for k, v in {**campaign, **values}.items() if k not in remove_fields}
    start_val = merged.get("startDate")
    end_val = merged.get("endDate")
    validate_campaign_dates(
        start_val if isinstance(start_val, str) else None,
        end_val if isinstance(end_val, str) else None,
    )
    validate_unit_fields(merged)
    return merged


def _campaign_optional_patch(body: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    values: dict[str, Any] = {}
    remove_fields: list[str] = []
    for field in ("startDate", "endDate", "unitType", "city", "state", "unitNumber"):
        if field not in body:
            continue
        parsed: Any = (
            _optional_unit_number(body[field]) if field == "unitNumber" else _optional_non_blank_str(body[field], field)
        )
        if parsed is None:
            remove_fields.append(field)
        else:
            values[field] = parsed
    return values, remove_fields


def _has_fulfilled_lines(order: Mapping[str, Any]) -> bool:
    lines = order.get("lineItems")
    if not isinstance(lines, list):
        return False
    return any(_line_fulfilled(line) > 0 for line in lines)


def _order_blocks_delete(order: Mapping[str, Any]) -> bool:
    return bool(order.get("unitCampaignId")) or _has_fulfilled_lines(order)


def _list_campaigns_by_profile_impl(req: HttpRequest, db_pid: str) -> HttpResponse:
    limit = _parse_limit(req)
    start_key = _decode_token(
        req.query_params.get("nextToken"),
        partition_key="profileId",
        partition_value=db_pid,
        sort_key="campaignId",
    )
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": "profileId = :pid",
        "ExpressionAttributeValues": {":pid": db_pid},
        "Limit": limit,
        "ScanIndexForward": False,
    }
    if start_key is not None:
        kwargs["ExclusiveStartKey"] = start_key
    resp = tables.campaigns.query(**kwargs)
    items = [_campaign_totals_view(row) for row in resp.get("Items", [])]
    return json_response({"campaigns": items, "nextToken": _encode_token(resp.get("LastEvaluatedKey"))})


@router.route("GET", "/api/v1/campaigns/by-profile/{profileId}", cache_control=NO_STORE)
def list_campaigns_by_profile(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    db_pid = _require_profile_read(caller_id, req.path_params["profileId"])
    return _list_campaigns_by_profile_impl(req, db_pid)


@router.route("POST", "/api/v1/campaigns")
def create_campaign(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    body = _body(req)
    db_pid = _require_profile_write(caller_id, body.get("profileId"))
    cat_id = _require_readable_catalog(body.get("catalogId"), caller_id)
    name = _non_blank_str(body.get("campaignName"), "campaignName")
    year = _campaign_year(body.get("campaignYear"))
    now = _now_iso()
    start_date = _optional_non_blank_str(body.get("startDate"), "startDate")
    end_date = _optional_non_blank_str(body.get("endDate"), "endDate")
    campaign_item = {
        "campaignId": f"CAMPAIGN#{uuid.uuid4()}",
        "profileId": db_pid,
        "campaignName": name,
        "campaignYear": year,
        "startDate": start_date,
        "endDate": end_date,
        "catalogId": cat_id,
        "unitType": _optional_non_blank_str(body.get("unitType"), "unitType"),
        "unitNumber": _optional_unit_number(body.get("unitNumber")),
        "city": _optional_non_blank_str(body.get("city"), "city"),
        "state": _optional_non_blank_str(body.get("state"), "state"),
        "isActive": True,
        "totalOrders": 0,
        "totalRevenueCents": 0,
        "unitId": None,
        "unitCampaignId": None,
        "createdAt": now,
        "updatedAt": now,
    }
    validate_campaign_dates(start_date, end_date)
    validate_unit_fields(campaign_item)
    owner_key = _verified_profile_owner(db_pid)
    uow = TransactUnitOfWork()
    uow.put(tables.campaigns.table_name, campaign_item, condition_expression="attribute_not_exists(campaignId)")
    uow.update(
        tables.profiles.table_name,
        {"ownerAccountId": owner_key, "profileId": db_pid},
        "SET latestCampaignId = :cid, updatedAt = :now",
        condition_expression="attribute_exists(profileId)",
        expression_attribute_values={":cid": campaign_item["campaignId"], ":now": now},
    )
    uow.commit()
    return json_response(_campaign_totals_view(campaign_item), status_code=201)


@router.route("GET", "/api/v1/campaigns/orders/{orderId}", cache_control=NO_STORE)
def get_order(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    order = _load_order(req.path_params["orderId"])
    _require_profile_read(caller_id, order.get("profileId"))
    return json_response(_order_view(order), cache_control=NO_STORE)


def _order_update_condition(
    values: Mapping[str, Any],
    names: dict[str, str],
    expr_vals: dict[str, Any],
) -> str:
    condition = (
        "attribute_exists(orderId) AND totalAmountCents = :expectedTotal "
        "AND (attribute_not_exists(fulfillmentVersion) OR fulfillmentVersion = :expectedFv)"
    )
    if values.get("status") == "CONFIRMED":
        names["#status"] = "status"
        expr_vals[":confirmed"] = "CONFIRMED"
        condition += " AND (attribute_not_exists(#status) OR #status <> :confirmed)"
    return condition


@router.route("PATCH", "/api/v1/campaigns/orders/{orderId}", cache_control=NO_STORE)
def update_order(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    order = _load_order(req.path_params["orderId"])
    _require_profile_write(caller_id, order.get("profileId"))
    body = _body(req)
    _check_no_price_fields(body)
    _reject_explicit_nulls(body, ("paymentMethod", "status"))
    values, remove_fields, delta = _order_patch_values(body, order, caller_id)
    expr, names, expr_vals = _set_remove_expression(values, remove_fields)
    expr_vals.update(
        {
            ":expectedTotal": parse_stored_cents(order.get("totalAmountCents")),
            ":expectedFv": _int_or_zero(order.get("fulfillmentVersion")),
        }
    )
    condition = _order_update_condition(values, names, expr_vals)
    uow = TransactUnitOfWork()
    uow.update(
        tables.orders.table_name,
        {"campaignId": order["campaignId"], "orderId": order["orderId"]},
        expr,
        condition_expression=condition,
        expression_attribute_names=names,
        expression_attribute_values=expr_vals,
    )
    uow.update(
        tables.campaigns.table_name,
        {"profileId": order["profileId"], "campaignId": order["campaignId"]},
        "ADD totalRevenueCents :delta",
        condition_expression="attribute_exists(campaignId)",
        expression_attribute_values={":delta": delta},
    )
    uow.commit()
    updated = {k: v for k, v in {**order, **values}.items() if k not in remove_fields}
    return json_response(_order_view(updated), cache_control=NO_STORE)


def _delete_order_impl(order: Mapping[str, Any]) -> HttpResponse:
    if _order_blocks_delete(order):
        raise AppError(ErrorCode.CONFLICT, "Cannot delete order with Unit or fulfilled line items")
    old_total = parse_stored_cents(order.get("totalAmountCents"))
    uow = TransactUnitOfWork()
    uow.delete(
        tables.orders.table_name,
        {"campaignId": order["campaignId"], "orderId": order["orderId"]},
        condition_expression=(
            "attribute_exists(orderId) AND totalAmountCents = :expectedTotal "
            "AND (attribute_not_exists(fulfillmentVersion) OR fulfillmentVersion = :expectedFv) "
            "AND (attribute_not_exists(unitCampaignId) OR attribute_type(unitCampaignId, :nullType))"
        ),
        expression_attribute_values={
            ":expectedTotal": old_total,
            ":expectedFv": _int_or_zero(order.get("fulfillmentVersion")),
            ":nullType": "NULL",
        },
    )
    uow.update(
        tables.campaigns.table_name,
        {"profileId": order["profileId"], "campaignId": order["campaignId"]},
        "ADD totalOrders :neg_one, totalRevenueCents :neg_rev",
        condition_expression="attribute_exists(campaignId)",
        expression_attribute_values={":neg_one": -1, ":neg_rev": -old_total},
    )
    uow.commit()
    return json_response({"deleted": True}, cache_control=NO_STORE)


@router.route("DELETE", "/api/v1/campaigns/orders/{orderId}", cache_control=NO_STORE)
def delete_order(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    order = _load_order(req.path_params["orderId"])
    _require_profile_write(caller_id, order.get("profileId"))
    return _delete_order_impl(order)


def _get_public_settings_impl(campaign: Mapping[str, Any]) -> HttpResponse:
    return json_response(_compose_public_settings(campaign), cache_control=NO_STORE)


@router.route("GET", "/api/v1/campaigns/{campaignId}/public-settings", cache_control=NO_STORE)
def get_public_settings(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    campaign = _load_campaign(req.path_params["campaignId"])
    _require_profile_owner(caller_id, str(campaign["profileId"]))
    return _get_public_settings_impl(campaign)


def _update_public_settings_impl(req: HttpRequest, campaign: Mapping[str, Any]) -> HttpResponse:
    body = _body(req)
    stored = _stored_public_orders(campaign)
    enabled = body.get("enabled") is True
    methods = _allowed_payment_methods(body, stored)
    _validate_settings_enable(campaign, enabled, methods, body, stored)
    token, minted = _resolve_public_token(enabled, body.get("rotateToken") is True, stored)
    blob = dict(stored)
    blob["enabled"] = enabled
    if methods is not None:
        blob["allowedPaymentMethods"] = methods
    if token:
        blob["token"] = token
    if enabled and body.get("acknowledgementsAccepted") is True:
        blob["acknowledgedAt"] = _now_iso()
        blob["ackVersion"] = PUBLIC_ORDER_ACK_VERSION
    condition, cond_names = _public_token_condition(minted)
    uow = TransactUnitOfWork()
    uow.update(
        tables.campaigns.table_name,
        {"profileId": campaign["profileId"], "campaignId": campaign["campaignId"]},
        "SET publicOrders = :po, updatedAt = :now",
        condition_expression=condition,
        expression_attribute_names=cond_names,
        expression_attribute_values={":po": blob, ":now": _now_iso()},
    )
    uow.commit()
    return json_response(_compose_public_settings({**campaign, "publicOrders": blob}), cache_control=NO_STORE)


@router.route("PUT", "/api/v1/campaigns/{campaignId}/public-settings", cache_control=NO_STORE)
def update_public_settings(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    campaign = _load_campaign(req.path_params["campaignId"])
    _require_profile_owner(caller_id, str(campaign["profileId"]))
    return _update_public_settings_impl(req, campaign)


def _list_campaign_orders_impl(req: HttpRequest, campaign: Mapping[str, Any]) -> HttpResponse:
    limit = _parse_limit(req)
    start_key = _decode_token(
        req.query_params.get("nextToken"),
        partition_key="campaignId",
        partition_value=campaign["campaignId"],
        sort_key="orderId",
    )
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": "campaignId = :cid",
        "ExpressionAttributeValues": {":cid": campaign["campaignId"]},
        "Limit": limit,
    }
    if start_key is not None:
        kwargs["ExclusiveStartKey"] = start_key
    resp = tables.orders.query(**kwargs)
    orders = [_order_view(row) for row in resp.get("Items", [])]
    return json_response({"orders": orders, "nextToken": _encode_token(resp.get("LastEvaluatedKey"))})


@router.route("GET", "/api/v1/campaigns/{campaignId}/orders", cache_control=NO_STORE)
def list_campaign_orders(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    campaign = _load_campaign_for_read(caller_id, req.path_params["campaignId"])
    return _list_campaign_orders_impl(req, campaign)


def _load_profile_for_label(caller_id: str, db_pid: str) -> dict[str, Any] | None:
    direct = _consistent_profile(caller_id, db_pid)
    if direct is not None:
        return direct
    items = tables.profiles.query(
        IndexName="profileId-index",
        KeyConditionExpression="profileId = :pid",
        ExpressionAttributeValues={":pid": db_pid},
        Limit=1,
    ).get("Items")
    if not items:
        return None
    owner_id = items[0].get("ownerAccountId")
    return _consistent_profile(str(owner_id) if owner_id else None, db_pid)


def _scout_actor_label(caller_id: str, db_pid: str) -> str:
    profile = _load_profile_for_label(caller_id, db_pid)
    raw_name = profile.get("sellerName") if profile is not None else None
    if isinstance(raw_name, str) and raw_name.strip():
        return raw_name.strip()
    return "Scout"


def _load_scout_custody(uc_id: str, db_pid: str) -> tuple[dict[str, int], dict[str, int]]:
    prefix = f"CUSTODY#{db_pid}#"
    items = query_all_items(
        tables.unit_campaign_ledger,
        {
            "KeyConditionExpression": Key("pk").eq(uc_id) & Key("sk").begins_with(prefix),
            "ConsistentRead": True,
        },
    )
    custody_by_product: dict[str, int] = {}
    versions_by_product: dict[str, int] = {}
    for item in items:
        product_id = str(item.get("productId") or str(item.get("sk", "")).removeprefix(prefix))
        custody_by_product[product_id] = max(0, _int_or_zero(item.get("withScoutQty")))
        versions_by_product[product_id] = _int_or_zero(item.get("version"))
    return custody_by_product, versions_by_product


def _attach_custody_ledger_writes(
    uow: TransactUnitOfWork,
    *,
    uc_id: str,
    db_pid: str,
    order_id: str,
    caller_id: str,
    actor_label: str,
    now: str,
    plan: CustodyConsumptionPlan,
    custody_versions: Mapping[str, int],
) -> None:
    ledger_table = tables.unit_campaign_ledger.table_name
    for product_id, qty_consumed in plan.custody_decrements.items():
        uow.update(
            ledger_table,
            {"pk": uc_id, "sk": f"CUSTODY#{db_pid}#{product_id}"},
            "SET withScoutQty = withScoutQty - :qty, version = version + :one, updatedAt = :now",
            condition_expression="version = :expected_ver AND withScoutQty >= :qty",
            expression_attribute_values={
                ":qty": qty_consumed,
                ":one": 1,
                ":now": now,
                ":expected_ver": custody_versions[product_id],
            },
        )
    for entry in plan.new_fulfillments:
        uow.put(
            ledger_table,
            build_movement_item(
                unit_campaign_pk=uc_id,
                movement_type="SCOUT_CUSTODY_ORDER_FULFILLMENT",
                product_id=str(entry["productId"]),
                quantity_delta=-int(entry["quantity"]),
                actor_account_id=caller_id,
                actor_label=actor_label,
                reason=str(entry["reason"]),
                occurred_at=now,
                movement_id=str(entry["movementId"]),
                profile_id=db_pid,
                order_id=order_id,
                line_item_id=str(entry["lineItemId"]),
                fulfillment_id=str(entry["fulfillmentId"]),
                source="SCOUT_CUSTODY",
            ),
            condition_expression="attribute_not_exists(pk)",
        )


def _validate_custody_product_limit(lines: Sequence[Mapping[str, Any]]) -> None:
    distinct_products = {str(line["productId"]) for line in lines}
    if len(distinct_products) > MAX_CUSTODY_ORDER_PRODUCTS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Scout custody orders cannot exceed {MAX_CUSTODY_ORDER_PRODUCTS} distinct products",
        )


def _require_custody_unit_campaign_id(unit_origin: Mapping[str, Any], origin_error: str | None) -> str:
    uc_id = unit_origin.get("unitCampaignId")
    if uc_id:
        return str(uc_id)
    subcode = origin_error or "NOT_JOINED_TO_UNIT_CAMPAIGN"
    message = (
        "Unit Campaign is inactive"
        if subcode == "UNIT_CAMPAIGN_INACTIVE"
        else "Scout custody fulfillment requires an active Unit Campaign membership"
    )
    raise AppError(ErrorCode.CONFLICT, message, details={"subcode": subcode})


def _apply_custody_consumption(
    uow: TransactUnitOfWork,
    *,
    caller_id: str,
    db_pid: str,
    order_id: str,
    lines: Sequence[Mapping[str, Any]],
    order_item: dict[str, Any],
    unit_origin: Mapping[str, Any],
    origin_error: str | None,
    now: str,
) -> bool:
    _validate_custody_product_limit(lines)
    uc_id_str = _require_custody_unit_campaign_id(unit_origin, origin_error)
    custody_by_product, custody_versions = _load_scout_custody(uc_id_str, db_pid)
    actor_label = _scout_actor_label(caller_id, db_pid)
    plan = plan_scout_custody_consumption(
        lines,
        custody_by_product,
        actor_account_id=caller_id,
        actor_label=actor_label,
        created_at=now,
        id_factory=lambda: str(uuid.uuid4()),
    )
    order_item["lineItems"] = plan.updated_lines
    order_item["fulfillments"] = plan.new_fulfillments
    order_item["fulfillmentVersion"] = plan.fulfillment_version
    order_item["fulfillmentMode"] = "CONSUME_SCOUT_CUSTODY"
    _attach_custody_ledger_writes(
        uow,
        uc_id=uc_id_str,
        db_pid=db_pid,
        order_id=order_id,
        caller_id=caller_id,
        actor_label=actor_label,
        now=now,
        plan=plan,
        custody_versions=custody_versions,
    )
    return bool(plan.custody_decrements)


@router.route("POST", "/api/v1/campaigns/{campaignId}/orders")
def create_order(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    campaign = _load_campaign_for_write(caller_id, req.path_params["campaignId"])
    body = _body(req)
    _check_no_price_fields(body)
    fulfillment_mode = validate_fulfillment_mode(body.get("fulfillmentMode"))
    order_date, canonical_utc = _normalize_order_date(body.get("orderDate"))
    customer_fields = _create_customer_fields(body, order_date)
    products_map = _catalog_products_map(campaign)
    lines, total_cents = _build_create_lines(body.get("lineItems"), products_map)
    db_cid = str(campaign["campaignId"])
    db_pid = str(campaign["profileId"])
    order_id = cast(str, build_order_id(db_cid, str(uuid.uuid4())))
    now = _now_iso()
    unit_origin, origin_error = resolve_active_unit_origin_status(db_cid, campaign)
    order_item: dict[str, Any] = {
        "orderId": order_id,
        "profileId": db_pid,
        "campaignId": db_cid,
        "lineItems": lines,
        "totalAmountCents": total_cents,
        "fulfillmentVersion": 0,
        "fulfillments": [],
        "orderSortKey": f"{canonical_utc}#{order_id}",
        "createdAt": now,
        "updatedAt": now,
        **customer_fields,
        **unit_origin,
    }
    uow = TransactUnitOfWork()
    has_custody_writes = False
    if fulfillment_mode == "CONSUME_SCOUT_CUSTODY":
        has_custody_writes = _apply_custody_consumption(
            uow,
            caller_id=caller_id,
            db_pid=db_pid,
            order_id=order_id,
            lines=lines,
            order_item=order_item,
            unit_origin=unit_origin,
            origin_error=origin_error,
            now=now,
        )
    uow.put(tables.orders.table_name, order_item, condition_expression="attribute_not_exists(orderId)")
    uow.update(
        tables.campaigns.table_name,
        {"profileId": db_pid, "campaignId": db_cid},
        "ADD totalOrders :one, totalRevenueCents :rev",
        condition_expression="attribute_exists(campaignId)",
        expression_attribute_values={":one": 1, ":rev": total_cents},
    )
    if has_custody_writes:
        uow.commit(
            conflict_subcode="CUSTODY_CHANGED",
            conflict_message="Scout custody balance changed concurrently — please retry",
        )
    else:
        uow.commit()
    return json_response(_order_view(order_item), status_code=201)


@router.route("GET", "/api/v1/campaigns/{campaignId}", cache_control=NO_STORE)
def get_campaign(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    campaign = _load_campaign_for_read(caller_id, req.path_params["campaignId"])
    return json_response(_campaign_totals_view(campaign), cache_control=NO_STORE)


def _update_campaign_impl(req: HttpRequest, caller_id: str, campaign: Mapping[str, Any]) -> HttpResponse:
    body = _body(req)
    _reject_explicit_nulls(body, NON_NULL_CAMPAIGN_FIELDS)
    _guard_shared_campaign_unit_fields(campaign, body)
    optional_values, remove_fields = _campaign_optional_patch(body)
    values = {**_campaign_core_patch(body, caller_id, campaign), **optional_values}
    if not values and not remove_fields:
        raise AppError(ErrorCode.INVALID_INPUT, "At least one field must be provided")
    values["updatedAt"] = _now_iso()
    updated = _validate_merged_campaign(campaign, values, remove_fields)
    expr, names, expr_vals = _set_remove_expression(values, remove_fields)
    try:
        tables.campaigns.update_item(
            Key={"profileId": campaign["profileId"], "campaignId": campaign["campaignId"]},
            UpdateExpression=expr,
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=expr_vals,
            ConditionExpression="attribute_exists(campaignId)",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise AppError(ErrorCode.NOT_FOUND, "Campaign not found") from None
        raise
    if "isActive" in values and values["isActive"] != campaign.get("isActive"):
        _refresh_latest_campaign(str(campaign["profileId"]))
    return json_response(_campaign_totals_view(updated), cache_control=NO_STORE)


@router.route("PATCH", "/api/v1/campaigns/{campaignId}", cache_control=NO_STORE)
def update_campaign(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    campaign = _load_campaign_for_write(caller_id, req.path_params["campaignId"])
    return _update_campaign_impl(req, caller_id, campaign)


def _custody_item_matches_campaign(item: Mapping[str, Any], db_cid: str, uc_pk: str | None) -> bool:
    item_cid = item.get("campaignId")
    if not item_cid or item_cid == db_cid:
        return True
    return bool(uc_pk and item.get("pk") == uc_pk)


def _confirm_positive_custody(item: Mapping[str, Any]) -> bool:
    fresh = tables.unit_campaign_ledger.get_item(
        Key={"pk": item["pk"], "sk": item["sk"]},
        ConsistentRead=True,
    ).get("Item")
    return isinstance(fresh, Mapping) and _int_or_zero(fresh.get("withScoutQty")) > 0


def _is_confirmed_campaign_custody(item: Mapping[str, Any], db_cid: str, uc_pk: str | None) -> bool:
    if int(item.get("withScoutQty", 0)) <= 0:
        return False
    if not _custody_item_matches_campaign(item, db_cid, uc_pk):
        return False
    return _confirm_positive_custody(item)


def _campaign_has_custody(campaign: Mapping[str, Any], db_cid: str) -> bool:
    ledger_items = query_all_items(
        tables.unit_campaign_ledger,
        {
            "IndexName": "profileId-sk-index",
            "KeyConditionExpression": Key("profileId").eq(str(campaign["profileId"]))
            & Key("sk").begins_with("CUSTODY#"),
        },
    )
    uc_pk = ensure_unit_campaign_id(str(campaign["unitCampaignId"])) if campaign.get("unitCampaignId") else None
    return any(_is_confirmed_campaign_custody(item, db_cid, uc_pk) for item in ledger_items)


def _delete_campaign_impl(campaign: Mapping[str, Any]) -> HttpResponse:
    db_cid = str(campaign["campaignId"])
    if has_active_campaign_join_guard(db_cid):
        raise AppError(ErrorCode.CONFLICT, "Cannot delete campaign joined to a Unit Campaign")
    if _campaign_has_custody(campaign, db_cid):
        raise AppError(ErrorCode.CONFLICT, "Cannot delete campaign with Scout custody inventory balance")
    orders = query_all_items(
        tables.orders,
        {
            "KeyConditionExpression": "campaignId = :cid",
            "ExpressionAttributeValues": {":cid": db_cid},
            "ConsistentRead": True,
        },
    )
    if any(_order_blocks_delete(order) for order in orders):
        raise AppError(ErrorCode.CONFLICT, "Cannot delete campaign with Unit or fulfilled orders")
    delete_order_keys(orders)
    _verify_order_keys_deleted(orders)
    tables.campaigns.delete_item(Key={"profileId": campaign["profileId"], "campaignId": db_cid})
    _verify_campaign_deleted(str(campaign["profileId"]), db_cid)
    _refresh_latest_campaign(str(campaign["profileId"]))
    return json_response({"deleted": True}, cache_control=NO_STORE)


@router.route("DELETE", "/api/v1/campaigns/{campaignId}", cache_control=NO_STORE)
def delete_campaign(req: HttpRequest) -> HttpResponse:
    caller_id = _caller_id(req)
    campaign = _load_campaign_for_write(caller_id, req.path_params["campaignId"])
    return _delete_campaign_impl(campaign)


register_ui_routes(router)
lambda_handler = router.as_lambda_handler()
